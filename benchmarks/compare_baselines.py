#!/usr/bin/env python3
"""Compare Iris Memory with frozen external Graphify and OptMem baselines.

The workloads are synthetic and deliberately separate operational memory from
structural graph navigation. Unsupported capabilities are reported as such;
they are never converted into zero-latency successes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import random
import shlex
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from iris_memory import EventDraft, MemoryStore, __version__
from iris_memory.adapters import import_graphify
from iris_memory.context import estimate_tokens
from iris_memory.retrieval import HybridRetriever

EXACT_MARKER = "ZXQMARKER999999"
SCOPE_MARKER = "PRIVATE_SCOPE_MARKER"
EXPECTED_OPTMEM_COMMIT = "1fb164cf39028047781f72ac3bb1e5a691c1dcb0"
EXPECTED_GRAPHIFY_COMMIT = "4e7e6b1f7e0df10ed07d5f28f9189bbde42940f1"
EXPECTED_GRAPHIFY_VERSION = "0.9.33"
COMPARISON_SCHEMA = "iris-baseline-comparison-v3"
CONTEXT_BUDGET = 512
ESTIMATED_CHARS_PER_TOKEN = 3.5
OPTMEM_RECALL_FOOTER_RESERVE = 128
OPTMEM_LOG_RECORD_BYTES = 320
OPTMEM_PART_CHARS = (
    math.floor(CONTEXT_BUDGET * ESTIMATED_CHARS_PER_TOKEN)
    - OPTMEM_RECALL_FOOTER_RESERVE
)
SYNTHETIC_SEED = 0
STATISTICAL_BOOTSTRAP_SEED = 20_260_805
BOOTSTRAP_RESAMPLES = 5_000
IRIS_REPOSITORY = Path(__file__).resolve().parents[1]


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(fraction * len(ordered)) - 1)]


def _bootstrap_median_ci95(
    values: list[float],
    *,
    seed: int = STATISTICAL_BOOTSTRAP_SEED,
    resamples: int = BOOTSTRAP_RESAMPLES,
) -> dict[str, float] | None:
    """Deterministic percentile-bootstrap interval for the sample median."""

    if len(values) < 3:
        return None
    generator = random.Random(seed)
    size = len(values)
    medians = sorted(
        statistics.median(values[generator.randrange(size)] for _ in range(size))
        for _ in range(resamples)
    )
    return {
        "low": _percentile(medians, 0.025),
        "high": _percentile(medians, 0.975),
    }


def _timings(values: list[float]) -> dict[str, Any]:
    if not values:
        raise ValueError("at least one timing sample is required")
    interval = _bootstrap_median_ci95(values)
    return {
        "samples": len(values),
        "sample_count": len(values),
        "observations_ms": list(values),
        "median_ms": statistics.median(values),
        "median_ci95_ms": interval,
        "median_ci95_method": (
            "deterministic_nonparametric_percentile_bootstrap"
            if interval is not None
            else None
        ),
        "median_ci95_resamples": BOOTSTRAP_RESAMPLES if interval is not None else 0,
        "median_ci95_seed": STATISTICAL_BOOTSTRAP_SEED,
        "p95_ms": _percentile(values, 0.95),
        "min_ms": min(values),
        "max_ms": max(values),
    }


def _ingest_timings(values_seconds: list[float], item_count: int) -> dict[str, Any]:
    timings = _timings([value * 1_000 for value in values_seconds])
    median_seconds = timings["median_ms"] / 1_000
    return {
        # Keep the v2 fields, but define them as the repeated median rather
        # than a favorable single observation.
        "seconds": median_seconds,
        "items_per_second": item_count / median_seconds,
        **timings,
        "latency_measurement": (
            "median_and_p95_of_fresh_store_ingests"
            if len(values_seconds) > 1
            else "single_shot_fresh_store_ingest"
        ),
    }


def _alternating_ingest_orders(repeats: int) -> list[tuple[str, str]]:
    if repeats < 1:
        raise ValueError("ingest repeats must be at least one")
    return [
        ("iris_memory", "optmem")
        if index % 2 == 0
        else ("optmem", "iris_memory")
        for index in range(repeats)
    ]


def _estimated_context_tokens(output: str) -> int:
    """Use one character proxy consistently; this is not a model tokenizer."""

    return estimate_tokens(output)


def _public_raw_artifact(output: str) -> dict[str, str]:
    forbidden_prefixes = (str(Path.home()), tempfile.gettempdir() + os.sep)
    if any(prefix and prefix in output for prefix in forbidden_prefixes):
        raise ValueError("synthetic raw output leaked a machine-local path")
    return {
        "raw_output": output,
        "raw_output_sha256": hashlib.sha256(output.encode()).hexdigest(),
    }


def _within_budget(output: str, budget: int = CONTEXT_BUDGET) -> bool:
    return _estimated_context_tokens(output) <= budget


def _bounded_context_qualifies(
    output: str,
    *,
    expected_evidence: tuple[str, ...],
    task_correct: bool = True,
    budget: int = CONTEXT_BUDGET,
) -> bool:
    """Accept compact context only when it still contains correct evidence."""

    if not expected_evidence:
        raise ValueError("bounded context requires expected evidence")
    return (
        task_correct
        and all(marker in output for marker in expected_evidence)
        and _within_budget(output, budget)
    )


def _ingest_qualifies(event_ingest: dict[str, Any]) -> bool:
    """Require complete, query-ready persistence before comparing ingest cost."""

    requested = event_ingest.get("items")
    persisted = event_ingest.get("persisted_items")
    return (
        isinstance(requested, int)
        and not isinstance(requested, bool)
        and requested >= 0
        and isinstance(persisted, int)
        and not isinstance(persisted, bool)
        and persisted == requested
        and event_ingest.get("query_ready_after_ingest") is True
        and event_ingest.get("durable_ack") is True
    )


def _qualified_systems(
    systems: list[str], qualification: dict[str, bool]
) -> list[str]:
    return [system for system in systems if qualification.get(system) is True]


def _measurement_protocol(repeats: int) -> dict[str, Any]:
    if repeats < 1:
        raise ValueError("query repeats must be at least one")
    conclusion_eligible = repeats >= 3
    return {
        "minimum_repeats_for_conclusion": 3,
        "median_ci95_available": conclusion_eligible,
        "median_ci95_method": "deterministic_nonparametric_percentile_bootstrap",
        "statistical_seed": STATISTICAL_BOOTSTRAP_SEED,
        "bootstrap_resamples": BOOTSTRAP_RESAMPLES,
        "exploratory": not conclusion_eligible,
        "conclusion_eligible": conclusion_eligible,
        "winner_policy": (
            "resource winners are emitted only for conclusion-eligible runs"
        ),
    }


def _decision_eligibility(
    measurement_protocol: dict[str, Any], provenance: dict[str, Any]
) -> dict[str, Any]:
    reasons: list[str] = []
    if measurement_protocol.get("conclusion_eligible") is not True:
        reasons.append("insufficient_query_repeats_or_missing_median_ci95")
    iris = provenance.get("iris_memory", {})
    if iris.get("commit_reproduces_executed_source") is not True:
        reasons.append("iris_worktree_is_dirty")
    graphify = provenance.get("graphify", {})
    if graphify.get("dirty") is not False or not all(
        graphify.get(key)
        for key in (
            "commit",
            "tree_hash",
            "wrapper_sha256",
            "runtime_package_sha256",
            "runtime_environment_sha256",
        )
    ):
        reasons.append("graphify_provenance_is_not_clean_and_complete")
    optmem = provenance.get("optmem", {})
    if optmem.get("tracked_dirty") is not False or not all(
        optmem.get(key) for key in ("commit", "tree_hash", "memo_sha256")
    ):
        reasons.append("optmem_provenance_is_not_clean_and_complete")
    return {
        "eligible": not reasons,
        "reasons": reasons,
        "requires": [
            "at_least_three_query_samples_with_median_ci95",
            "clean_reproducible_iris_commit",
            "clean_verified_graphify_commit_tree_and_runtime",
            "clean_verified_optmem_commit_tree_and_executable",
        ],
    }


def _resource_winner(
    values: dict[str, float],
    qualification: dict[str, bool],
    *,
    higher_is_better: bool = False,
    conclusion_eligible: bool = True,
) -> str | None:
    if not conclusion_eligible:
        return None
    eligible = {
        system: value
        for system, value in values.items()
        if qualification.get(system) is True
    }
    if not eligible:
        return None
    select = max if higher_is_better else min
    best_value = select(eligible.values())
    winners = [system for system, value in eligible.items() if value == best_value]
    return winners[0] if len(winners) == 1 else None


def _legacy_exact_lane(exact_lane: dict[str, Any]) -> dict[str, Any]:
    return {
        **exact_lane,
        "deprecated": True,
        "alias_of": "exact_event_lookup_raw_output",
    }


def _workload_outputs(
    decision_grade: bool,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    observations = {
        "operational_agent_memory": "iris_memory",
        "codebase_structural_navigation": "graphify",
        "minimal_append_log_with_regex_recall": "optmem",
        "recommended_iris_stack": "iris_memory canonical ledger + graphify projection",
        "not_a_decision": not decision_grade,
    }
    return (observations if decision_grade else None), observations


def _gate_qualification(
    functional: dict[str, dict[str, bool]],
) -> dict[str, dict[str, Any]]:
    required = tuple(next(iter(functional.values())))
    if any(tuple(gates) != required for gates in functional.values()):
        raise ValueError("all systems must be evaluated against the same functional gates")
    return {
        system: {
            "passed": sum(gates.values()),
            "required": len(required),
            "coverage_percent": 100 * sum(gates.values()) / len(required),
            "qualified": all(gates.values()),
            "missing": [gate for gate, passed in gates.items() if not passed],
        }
        for system, gates in functional.items()
    }


def _directory_bytes(root: Path) -> int:
    return sum(path.stat().st_size for path in root.rglob("*") if path.is_file())


def _optmem_persisted_count(memory_root: Path) -> int | None:
    log_path = memory_root / "LOG.txt"
    if not log_path.is_file():
        return 0
    size = log_path.stat().st_size
    if size % OPTMEM_LOG_RECORD_BYTES:
        return None
    return size // OPTMEM_LOG_RECORD_BYTES


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run(
    command: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        env=env,
        text=True,
        capture_output=True,
        check=check,
        timeout=120,
    )


def _graphify_interpreter_command(executable: Path) -> list[str]:
    resolved = executable.resolve(strict=True)
    if resolved.suffix.casefold() == ".exe":
        for name in ("python.exe", "python3.exe"):
            interpreter = resolved.parent / name
            if interpreter.is_file():
                return [str(interpreter)]
        raise ValueError("cannot locate Python beside the Graphify Windows launcher")
    lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines:
        raise ValueError("Graphify console wrapper is empty")
    first_line = lines[0]
    if not first_line.startswith("#!"):
        raise ValueError("Graphify executable is not a Python console wrapper")
    interpreter = shlex.split(first_line[2:].strip())
    if not interpreter:
        raise ValueError("Graphify console wrapper has an empty shebang")
    return interpreter


def _graphify_import_metadata(executable: Path) -> dict[str, Any]:
    """Inspect Graphify with the exact interpreter named by its CLI wrapper."""

    interpreter = _graphify_interpreter_command(executable)
    probe = """
import importlib.metadata as metadata
import json
import platform
import graphify

distribution = metadata.distribution("graphifyy")
project_urls = distribution.metadata.get_all("Project-URL") or []
repository_url = None
for item in project_urls:
    label, separator, value = item.partition(",")
    if separator and label.strip().casefold() in {"repository", "source"}:
        repository_url = value.strip()
        break
installed = {}
for item in metadata.distributions():
    name = item.metadata.get("Name")
    if name:
        installed[name.casefold()] = item.version
print(json.dumps({
    "module_file": graphify.__file__,
    "direct_url": distribution.read_text("direct_url.json"),
    "repository_url": repository_url,
    "runtime_environment": {
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "distributions": dict(sorted(installed.items())),
    },
}))
"""
    output = _run([*interpreter, "-I", "-c", probe]).stdout
    try:
        result = json.loads(output)
    except json.JSONDecodeError as exc:
        raise ValueError("cannot inspect Graphify import provenance") from exc
    if not result.get("module_file"):
        raise ValueError("Graphify import probe did not return its module path")
    return result


def _git_toplevel(path: Path) -> Path | None:
    if not path.exists():
        return None
    start = path if path.is_dir() else path.parent
    result = _run(
        ["git", "rev-parse", "--show-toplevel"], cwd=start, check=False
    )
    return Path(result.stdout.strip()).resolve() if result.returncode == 0 else None


def _graphify_cache_candidate(repository_url: str | None) -> Path | None:
    if not repository_url:
        return None
    parsed = urlparse(repository_url)
    parts = [part for part in parsed.path.rstrip("/").split("/") if part]
    if parsed.hostname not in {"github.com", "www.github.com"} or len(parts) < 2:
        return None
    owner, repository = parts[-2], parts[-1].removesuffix(".git")
    return Path.home() / ".graphify" / "repos" / owner / repository


def _runtime_package_files(package_root: Path) -> list[Path]:
    return [
        path
        for path in sorted(package_root.rglob("*"))
        if path.is_file()
        and "__pycache__" not in path.relative_to(package_root).parts
        and "graphify-out" not in path.relative_to(package_root).parts
        and path.suffix not in {".pyc", ".pyo"}
    ]


def _package_manifest_sha256(package_root: Path) -> str:
    digest = hashlib.sha256()
    for path in _runtime_package_files(package_root):
        relative = path.relative_to(package_root).as_posix().encode()
        content = path.read_bytes()
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return digest.hexdigest()


def _graphify_checkout(executable: Path) -> dict[str, Any]:
    """Resolve and verify the clean source checkout behind a Graphify runtime."""

    interpreter_command = _graphify_interpreter_command(executable)
    metadata = _graphify_import_metadata(executable)
    module_root = Path(metadata["module_file"]).resolve().parent
    runtime_environment = metadata.get("runtime_environment")
    if (
        not isinstance(runtime_environment, dict)
        or not runtime_environment.get("python")
        or not isinstance(runtime_environment.get("distributions"), dict)
        or not runtime_environment["distributions"]
    ):
        raise ValueError("Graphify runtime environment manifest is missing")
    runtime_environment_json = json.dumps(
        runtime_environment, sort_keys=True, separators=(",", ":")
    )
    candidates: list[Path] = []
    direct_url_text = metadata.get("direct_url")
    if direct_url_text:
        try:
            direct_url = json.loads(direct_url_text).get("url")
        except json.JSONDecodeError as exc:
            raise ValueError("Graphify direct_url.json is invalid") from exc
        if direct_url and urlparse(direct_url).scheme == "file":
            candidates.append(
                Path(url2pathname(unquote(urlparse(direct_url).path)))
            )
    candidates.extend((module_root, executable.resolve().parent))
    cache_candidate = _graphify_cache_candidate(metadata.get("repository_url"))
    if cache_candidate is not None:
        candidates.append(cache_candidate)

    checked: set[Path] = set()
    for candidate in candidates:
        root = _git_toplevel(candidate)
        if root is None or root in checked:
            continue
        checked.add(root)
        commit = _run(["git", "rev-parse", "HEAD"], cwd=root).stdout.strip()
        if commit != EXPECTED_GRAPHIFY_COMMIT:
            continue
        status = _run(
            ["git", "status", "--porcelain=v1", "--untracked-files=all"],
            cwd=root,
        ).stdout
        if status:
            raise ValueError("Graphify checkout must be clean for decision-grade results")
        source_package = root / "graphify"
        runtime_files = _runtime_package_files(module_root)
        if not runtime_files or any(
            not (source_package / path.relative_to(module_root)).is_file()
            or (source_package / path.relative_to(module_root)).read_bytes()
            != path.read_bytes()
            for path in runtime_files
        ):
            raise ValueError(
                "Graphify imported package does not match the expected clean checkout"
            )
        return {
            "repo": root,
            "commit": commit,
            "tree_hash": _run(
                ["git", "rev-parse", "HEAD^{tree}"], cwd=root
            ).stdout.strip(),
            "dirty": False,
            "runtime_package_sha256": _package_manifest_sha256(module_root),
            "runtime_environment": runtime_environment,
            "runtime_environment_sha256": hashlib.sha256(
                runtime_environment_json.encode()
            ).hexdigest(),
            "repository_url": metadata.get("repository_url"),
            "interpreter_command": interpreter_command,
        }
    raise ValueError(
        "cannot resolve a clean Graphify checkout at the expected commit from "
        "the executable/import metadata"
    )


def _git_provenance(repo: Path) -> dict[str, Any]:
    commit = _run(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()
    status = _run(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"], cwd=repo
    ).stdout
    entries = [line for line in status.splitlines() if line]
    return {
        "commit": commit,
        "dirty": bool(entries),
        "dirty_entry_count": len(entries),
        "status_sha256": hashlib.sha256(status.encode()).hexdigest(),
        "commit_reproduces_executed_source": not entries,
    }


def _artifact_provenance(
    *,
    iris_repo: Path,
    graphify_bin: Path,
    optmem_commit: str,
    optmem_tree_hash: str,
    optmem_tracked_dirty: bool,
    optmem_memo_sha256: str,
    optmem_allowed_untracked_count: int,
    optmem_allowed_untracked_status_sha256: str,
    graphify_commit: str,
    graphify_tree_hash: str,
    graphify_dirty: bool,
    graphify_runtime_package_sha256: str,
    graphify_runtime_environment: dict[str, Any],
    graphify_runtime_environment_sha256: str,
    graphify_version: str,
) -> dict[str, Any]:
    resolved_graphify = graphify_bin.resolve(strict=True)
    wrapper_sha256 = _sha256_file(resolved_graphify)
    return {
        "fixture": {
            "seed": SYNTHETIC_SEED,
            "randomness_used": False,
            "generator": "deterministic sequential synthetic fixtures",
        },
        "statistical_resampling": {
            "seed": STATISTICAL_BOOTSTRAP_SEED,
            "randomness_used": True,
            "deterministic_from_seed": True,
            "method": "nonparametric_percentile_bootstrap_of_median",
            "resamples": BOOTSTRAP_RESAMPLES,
        },
        "iris_memory": {
            "version": __version__,
            **_git_provenance(iris_repo),
        },
        "optmem": {
            "commit": optmem_commit,
            "tree_hash": optmem_tree_hash,
            "tracked_dirty": optmem_tracked_dirty,
            "memo_sha256": optmem_memo_sha256,
            "allowed_untracked_count": optmem_allowed_untracked_count,
            "allowed_untracked_status_sha256": (
                optmem_allowed_untracked_status_sha256
            ),
        },
        "graphify": {
            "commit": graphify_commit,
            "tree_hash": graphify_tree_hash,
            "dirty": graphify_dirty,
            "version": graphify_version,
            "executable_filename": resolved_graphify.name,
            "wrapper_sha256": wrapper_sha256,
            "executable_sha256": wrapper_sha256,
            "runtime_package_sha256": graphify_runtime_package_sha256,
            "runtime_environment": graphify_runtime_environment,
            "runtime_environment_sha256": graphify_runtime_environment_sha256,
        },
        "context_measurement": {
            "estimator": "ceil(Unicode code points / 3.5)",
            "estimator_kind": "character_proxy",
            "tokenizer": None,
        },
    }


def _time_command(
    command: list[str],
    *,
    repeats: int,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> tuple[dict[str, float | int], str]:
    durations: list[float] = []
    output = ""
    for _ in range(repeats):
        started = time.perf_counter()
        result = _run(command, cwd=cwd, env=env)
        durations.append((time.perf_counter() - started) * 1_000)
        output = result.stdout
    return _timings(durations), output


def _iris_command(store: Path, *args: str) -> list[str]:
    return [
        sys.executable,
        "-m",
        "iris_memory.cli",
        "--store",
        str(store),
        *args,
    ]


def _make_graph(path: Path, node_count: int) -> None:
    nodes: list[dict[str, str]] = []
    for index in range(node_count):
        label = f"Component {index:06d}"
        if index == node_count - 3:
            label = "Gateway Anchor"
        elif index == node_count - 2:
            label = "Bridge Relay"
        elif index == node_count - 1:
            label = "Target Widget"
        nodes.append(
            {
                "id": f"node_{index:06d}",
                "label": label,
                "file_type": "code",
                "source_file": f"synthetic/component_{index:06d}.py",
                "source_location": "L1",
                "confidence": "EXTRACTED",
            }
        )
    links = [
        {
            "source": f"node_{index:06d}",
            "target": f"node_{index + 1:06d}",
            "relation": "calls",
            "confidence": "EXTRACTED",
            "source_file": f"synthetic/component_{index:06d}.py",
            "source_location": "L1",
        }
        for index in range(node_count - 1)
    ]
    path.write_text(
        json.dumps(
            {
                # Graphify persists an undirected graph and carries source/target
                # direction on each edge for rendering.
                "directed": False,
                "multigraph": False,
                "graph": {"built_at_commit": "synthetic"},
                "nodes": nodes,
                "links": links,
            },
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )


def _iris_drafts(event_count: int) -> list[EventDraft]:
    drafts = [
        EventDraft(
            f"Synthetic operational observation {index:06d}",
            project="alpha",
            kind="observation",
            source_uri=f"synthetic://event/{index}",
            observed_at="2026-01-01",
        )
        for index in range(event_count - 4)
    ]
    drafts.extend(
        (
            EventDraft(
                "Project Atlas storage state remote archive",
                project="alpha",
                kind="fact_evidence",
                observed_at="2026-01-02",
                valid_from="2026-01-01",
                valid_to="2026-08-05",
            ),
            EventDraft(
                SCOPE_MARKER,
                project="beta",
                kind="scope_probe",
                observed_at="2026-01-03",
            ),
            EventDraft(
                "Project Atlas storage state local ledger",
                project="alpha",
                kind="fact_evidence",
                observed_at="2026-08-05",
                valid_from="2026-08-05",
            ),
            EventDraft(
                f"Exact retrieval marker {EXACT_MARKER}",
                project="alpha",
                kind="exact_probe",
                source_uri="synthetic://exact-marker",
                observed_at="2026-08-05",
            ),
        )
    )
    return drafts


def _populate_iris(
    root: Path, event_count: int
) -> tuple[MemoryStore, str, float, dict[str, Any]]:
    store = MemoryStore.create(root)
    started = time.perf_counter()
    events = store.append_events(_iris_drafts(event_count))
    ingest_seconds = time.perf_counter() - started

    # Storage in the event-ingestion lane must not include the temporal facts
    # added below for a different capability test.
    with store._connect() as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    event_only = store.stats()

    store.add_fact(
        "Project Atlas",
        "storage state",
        "remote archive",
        project="alpha",
        source_event_id=events[-4].id,
        valid_from="2026-01-01",
    )
    store.add_fact(
        "Project Atlas",
        "storage state",
        "local ledger",
        project="alpha",
        source_event_id=events[-2].id,
        valid_from="2026-08-05",
    )
    return store, events[-1].id, ingest_seconds, event_only


def _write_optmem_import(path: Path, event_count: int) -> None:
    rows = [
        f"2026-01-01 Synthetic operational observation {index:06d}"
        for index in range(event_count - 4)
    ]
    rows.extend(
        [
            "2026-01-02 scope=alpha storage_state remote_archive valid_from=2026-01-01",
            f"2026-01-03 scope=beta {SCOPE_MARKER}",
            "2026-08-05 scope=alpha storage_state local_ledger valid_from=2026-08-05",
            f"2026-08-05 scope=alpha exact_marker {EXACT_MARKER}",
        ]
    )
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


def _optmem_checkout(repo: Path) -> dict[str, Any]:
    memo = repo / "memo"
    if not memo.is_file():
        raise ValueError(f"OptMem executable not found: {memo}")
    commit = _run(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()
    if commit != EXPECTED_OPTMEM_COMMIT:
        raise ValueError(
            f"OptMem commit mismatch: {commit}; expected {EXPECTED_OPTMEM_COMMIT}"
        )
    status = _run(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"], cwd=repo
    ).stdout
    status_lines = [line for line in status.splitlines() if line]
    tracked_changes = [line for line in status_lines if not line.startswith("?? ")]
    untracked = [line[3:] for line in status_lines if line.startswith("?? ")]
    disallowed_untracked = [
        path
        for path in untracked
        if path != "graphify-out" and not path.startswith("graphify-out/")
    ]
    if tracked_changes:
        raise ValueError("OptMem tracked checkout must be clean")
    if disallowed_untracked:
        raise ValueError("OptMem checkout has executable-relevant untracked files")
    allowed_untracked_status = "\n".join(
        line for line in status_lines if line.startswith("?? ")
    )
    return {
        "memo": memo,
        "commit": commit,
        "tree_hash": _run(
            ["git", "rev-parse", "HEAD^{tree}"], cwd=repo
        ).stdout.strip(),
        "tracked_dirty": False,
        "memo_sha256": _sha256_file(memo),
        "allowed_untracked_count": len(untracked),
        "allowed_untracked_status_sha256": hashlib.sha256(
            allowed_untracked_status.encode()
        ).hexdigest(),
    }


def _validate_optmem_repo(repo: Path) -> Path:
    return _optmem_checkout(repo)["memo"]


def _measure_iris_ingest(root: Path, event_count: int) -> float:
    store = MemoryStore.create(root)
    started = time.perf_counter()
    events = store.append_events(_iris_drafts(event_count))
    elapsed = time.perf_counter() - started
    persisted = store.stats()["events"]
    if len(events) != event_count or persisted != event_count:
        raise RuntimeError(
            f"Iris partial ingest: requested {event_count}, persisted {persisted}"
        )
    return elapsed


def _measure_optmem_ingest(
    repo: Path, memo: Path, root: Path, event_count: int
) -> float:
    root.mkdir(parents=True, exist_ok=True)
    memory_root = root / "memory"
    source = root / "import.txt"
    _write_optmem_import(source, event_count)
    env = dict(os.environ, MEMORY_DIR=str(memory_root))
    command = [sys.executable, "-I", str(memo)]
    _run([*command, "init"], cwd=repo, env=env)
    started = time.perf_counter()
    _run([*command, "import", str(source)], cwd=repo, env=env)
    elapsed = time.perf_counter() - started
    persisted = _optmem_persisted_count(memory_root)
    if persisted != event_count:
        raise RuntimeError(
            f"OptMem partial ingest: requested {event_count}, persisted {persisted}"
        )
    return elapsed


def _measure_ingest_trials(
    root: Path,
    *,
    event_count: int,
    repeats: int,
    optmem_repo: Path,
) -> tuple[dict[str, list[float]], list[tuple[str, str]]]:
    """Measure fresh stores in alternating order to balance order/cache bias."""

    memo = _validate_optmem_repo(optmem_repo)
    orders = _alternating_ingest_orders(repeats)
    samples: dict[str, list[float]] = {"iris_memory": [], "optmem": []}
    for trial, order in enumerate(orders):
        for system in order:
            trial_root = root / f"trial-{trial:03d}-{system}"
            if system == "iris_memory":
                elapsed = _measure_iris_ingest(trial_root, event_count)
            else:
                elapsed = _measure_optmem_ingest(
                    optmem_repo, memo, trial_root, event_count
                )
            samples[system].append(elapsed)
    return samples, orders


def _structural_two_hop_correct(output: str, *, node_count: int) -> bool:
    """Require exactly two cited edges, their endpoints and no third hop."""

    lines = output.splitlines()
    edge_lines = [
        line
        for line in lines
        if line.startswith("EDGE ") or '"type":"graph_edge"' in line
    ]
    expected_edges = (
        (
            "Gateway Anchor",
            "Bridge Relay",
            f"synthetic/component_{node_count - 3:06d}.py:L1",
            f"synthetic/component_{node_count - 2:06d}.py:L1",
        ),
        (
            "Bridge Relay",
            "Target Widget",
            f"synthetic/component_{node_count - 2:06d}.py:L1",
            f"synthetic/component_{node_count - 1:06d}.py:L1",
        ),
    )
    if len(edge_lines) != len(expected_edges):
        return False
    iris_format = all('"type":"graph_edge"' in line for line in edge_lines)
    graphify_format = all(line.startswith("EDGE ") for line in edge_lines)
    if not (iris_format or graphify_format):
        return False
    for left, right, source_location, target_location in expected_edges:
        matching = [
            line for line in edge_lines if left in line and right in line
        ]
        if len(matching) != 1 or source_location not in matching[0]:
            return False
        if iris_format and target_location not in matching[0]:
            return False
    if graphify_format:
        expected_nodes = (
            ("Gateway Anchor", node_count - 3),
            ("Bridge Relay", node_count - 2),
            ("Target Widget", node_count - 1),
        )
        for label, index in expected_nodes:
            source = f"src=synthetic/component_{index:06d}.py loc=L1"
            if not any(
                line.startswith(f"NODE {label} ") and source in line for line in lines
            ):
                return False
    if node_count >= 4:
        third_hop_endpoint = f"Component {node_count - 4:06d}"
        if third_hop_endpoint in output:
            return False
    return True


def _iris_results(
    root: Path,
    graph_path: Path,
    *,
    event_count: int,
    repeats: int,
    ingest_seconds_samples: list[float] | None = None,
) -> dict[str, Any]:
    store, exact_event_id, ingest_seconds, event_only = _populate_iris(
        root, event_count
    )
    ingest_timing = _ingest_timings(
        ingest_seconds_samples or [ingest_seconds], event_count
    )

    graph_started = time.perf_counter()
    graph_report = import_graphify(store, graph_path, project="code")
    graph_import_seconds = time.perf_counter() - graph_started

    with store._connect() as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before_redaction = store.stats()

    exact_timing, exact_output = _time_command(
        _iris_command(root, "search", EXACT_MARKER, "--project", "alpha", "--json"),
        repeats=repeats,
    )
    exact_hits = json.loads(exact_output)

    graph_timing, graph_output = _time_command(
        _iris_command(
            root,
            "context",
            "Target Widget",
            "--project",
            "code",
            "--budget",
            str(CONTEXT_BUDGET),
            "--graph-depth",
            "2",
        ),
        repeats=repeats,
    )

    historical = json.loads(
        _run(
            _iris_command(
                root,
                "search",
                "Project Atlas storage state",
                "--project",
                "alpha",
                "--as-of",
                "2026-06-01",
                "--json",
            )
        ).stdout
    )
    current = json.loads(
        _run(
            _iris_command(
                root,
                "search",
                "Project Atlas storage state",
                "--project",
                "alpha",
                "--as-of",
                "2026-08-06",
                "--json",
            )
        ).stdout
    )
    scope_hits = json.loads(
        _run(
            _iris_command(root, "search", SCOPE_MARKER, "--project", "alpha", "--json")
        ).stdout
    )
    context_output = _run(
        _iris_command(
            root,
            "context",
            EXACT_MARKER,
            "--project",
            "alpha",
            "--budget",
            str(CONTEXT_BUDGET),
        )
    ).stdout

    redact_started = time.perf_counter()
    store.redact_event(exact_event_id, reason="benchmark-retention-policy")
    redact_ms = (time.perf_counter() - redact_started) * 1_000
    redacted_hits = HybridRetriever(store).search(EXACT_MARKER, project="alpha")
    chain_valid, chain_errors = store.verify_chain()
    bounded_context_tokens = _estimated_context_tokens(context_output)
    bounded_context_correct = _bounded_context_qualifies(
        context_output,
        expected_evidence=(EXACT_MARKER,),
    )

    return {
        "version": __version__,
        "event_ingest": {
            "items": event_count,
            "persisted_items": event_only["events"],
            **ingest_timing,
            "mode": "atomic_batch",
            "ack_scope": "complete_batch",
            "durability": "one SQLite synchronous=FULL commit",
            "durable_ack": True,
            "all_or_none": True,
            "ledger_hashes_and_fts_ready": True,
            "query_ready_after_ingest": True,
        },
        "graph_import": {
            "source_nodes": graph_report.source_node_count,
            "source_edges": graph_report.edge_count,
            "seconds": graph_import_seconds,
            "items_per_second": (
                graph_report.source_node_count + graph_report.edge_count
            )
            / graph_import_seconds,
        },
        "storage": {
            "bytes": before_redaction["storage_bytes"],
            "event_store_bytes": event_only["storage_bytes"],
            "event_store_bytes_per_event": event_only["storage_bytes"] / event_count,
            "bytes_per_event_and_graph_node": before_redaction["storage_bytes"]
            / (before_redaction["events"] + before_redaction["graph_nodes"]),
        },
        "exact_retrieval": {
            "correct": any(EXACT_MARKER in hit["text"] for hit in exact_hits),
            "hit_count": len(exact_hits),
            "output_bytes": len(exact_output.encode()),
            "estimated_context_tokens": _estimated_context_tokens(exact_output),
            "latency_measurement": "median_and_p95_of_fresh_cli_queries",
            **_public_raw_artifact(exact_output),
            **exact_timing,
        },
        "temporal_retrieval": {
            "supported": True,
            "historical_correct": (
                any("remote archive" in hit["text"] for hit in historical)
                and not any("local ledger" in hit["text"] for hit in historical)
            ),
            "current_correct": (
                any("local ledger" in hit["text"] for hit in current)
                and not any("remote archive" in hit["text"] for hit in current)
            ),
        },
        "scope_isolation": {
            "supported": True,
            "cross_scope_leak": bool(scope_hits),
        },
        "graph_two_hop": {
            "supported": True,
            "correct": _structural_two_hop_correct(
                graph_output, node_count=graph_report.source_node_count
            ),
            "output_bytes": len(graph_output.encode()),
            "estimated_context_tokens": _estimated_context_tokens(graph_output),
            "latency_measurement": "median_and_p95_of_fresh_cli_queries",
            **_public_raw_artifact(graph_output),
            **graph_timing,
        },
        "bounded_context": {
            "supported": True,
            "budget_estimate": CONTEXT_BUDGET,
            "output_bytes": len(context_output.encode()),
            "estimated_context_tokens": bounded_context_tokens,
            "within_budget": _within_budget(context_output),
            "evidence_present": EXACT_MARKER in context_output,
            "correct": bounded_context_correct,
            "measurement": "single_shot_functional_probe",
            **_public_raw_artifact(context_output),
        },
        "audited_redaction": {
            "supported": True,
            "latency_ms": redact_ms,
            "single_shot_latency_ms": redact_ms,
            "latency_measurement": "single_shot_functional_probe",
            "payload_absent_from_retrieval": not redacted_hits,
            "chain_valid": chain_valid,
            "chain_errors": chain_errors,
        },
    }


def _optmem_results(
    repo: Path,
    root: Path,
    *,
    event_count: int,
    repeats: int,
    ingest_seconds_samples: list[float] | None = None,
) -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    identity = _optmem_checkout(repo)
    memo = identity["memo"]

    memory_root = root / "memory"
    source = root / "import.txt"
    _write_optmem_import(source, event_count)
    env = dict(os.environ, MEMORY_DIR=str(memory_root))
    command = [sys.executable, "-I", str(memo)]
    _run([*command, "init"], cwd=repo, env=env)
    _run(
        [*command, "config", f"PART_CHARS={OPTMEM_PART_CHARS}"],
        cwd=repo,
        env=env,
    )

    ingest_started = time.perf_counter()
    import_output = _run([*command, "import", str(source)], cwd=repo, env=env).stdout
    ingest_seconds = time.perf_counter() - ingest_started
    ingest_timing = _ingest_timings(
        ingest_seconds_samples or [ingest_seconds], event_count
    )

    wake = _run([*command, "wake"], cwd=repo, env=env, check=False)
    exact_timing, exact_output = _time_command(
        [*command, "recall", EXACT_MARKER],
        repeats=repeats,
        cwd=repo,
        env=env,
    )
    temporal_output = _run(
        [*command, "recall", "storage_state"], cwd=repo, env=env
    ).stdout
    scope_output = _run(
        [*command, "recall", SCOPE_MARKER], cwd=repo, env=env
    ).stdout
    bounded_output = _run(
        [*command, "recall", "Synthetic operational observation"],
        cwd=repo,
        env=env,
    ).stdout
    bounded_tokens = _estimated_context_tokens(bounded_output)
    persisted_items = _optmem_persisted_count(memory_root)
    bounded_context_correct = _bounded_context_qualifies(
        bounded_output,
        expected_evidence=("Synthetic operational observation",),
    )

    return {
        "commit": identity["commit"],
        "tree_hash": identity["tree_hash"],
        "tracked_dirty": identity["tracked_dirty"],
        "memo_sha256": identity["memo_sha256"],
        "allowed_untracked_count": identity["allowed_untracked_count"],
        "allowed_untracked_status_sha256": identity[
            "allowed_untracked_status_sha256"
        ],
        "event_ingest": {
            "items": event_count,
            "persisted_items": persisted_items,
            **ingest_timing,
            "mode": "bulk_import",
            "ack_scope": "complete_import_command",
            "durability": "one file flush and fsync",
            "durable_ack": True,
            "all_or_none": False,
            "bulk_import": True,
            "query_ready_after_ingest": True,
            "wake_ready_after_ingest": wake.returncode == 0 and "You are awake." in wake.stdout,
            "pending_compression_reported": "pending" in import_output.casefold()
            or "compress" in wake.stdout.casefold(),
        },
        "storage": {
            "bytes": _directory_bytes(memory_root),
            "bytes_per_event_without_completed_summaries": _directory_bytes(memory_root)
            / event_count,
        },
        "exact_retrieval": {
            "correct": EXACT_MARKER in exact_output,
            "output_bytes": len(exact_output.encode()),
            "estimated_context_tokens": _estimated_context_tokens(exact_output),
            "latency_measurement": "median_and_p95_of_fresh_cli_queries",
            **_public_raw_artifact(exact_output),
            **exact_timing,
        },
        "temporal_retrieval": {
            "supported": False,
            "returns_old_and_current_together": (
                "remote_archive" in temporal_output and "local_ledger" in temporal_output
            ),
        },
        "scope_isolation": {
            "supported": False,
            "unscoped_recall_returns_other_scope": SCOPE_MARKER in scope_output,
        },
        "graph_two_hop": {"supported": False},
        "bounded_context": {
            "supported": True,
            "mechanism": "recall PART_CHARS translated from the shared token estimate",
            "budget_estimate": CONTEXT_BUDGET,
            "part_chars": OPTMEM_PART_CHARS,
            "recall_footer_reserve_chars": OPTMEM_RECALL_FOOTER_RESERVE,
            "output_bytes": len(bounded_output.encode()),
            "exact_output_bytes": len(exact_output.encode()),
            "estimated_context_tokens": bounded_tokens,
            "within_budget": _within_budget(bounded_output),
            "evidence_present": "Synthetic operational observation" in bounded_output,
            "correct": bounded_context_correct,
            "measurement": "single_shot_functional_probe",
            "wake_ready": wake.returncode == 0,
            **_public_raw_artifact(bounded_output),
        },
        "audited_redaction": {
            "supported": False,
            "reason": "forget drops summaries; the raw append log is unchanged",
        },
    }


def _graphify_results(
    executable: Path,
    graph_path: Path,
    *,
    repeats: int,
) -> dict[str, Any]:
    if not executable.is_file():
        raise ValueError(f"Graphify executable not found: {executable}")
    identity = _graphify_checkout(executable)
    graphify_command = [
        *identity["interpreter_command"],
        "-I",
        "-m",
        "graphify",
    ]
    version_output = _run([*graphify_command, "--version"]).stdout.strip()
    if EXPECTED_GRAPHIFY_VERSION not in version_output:
        raise ValueError(
            f"Graphify version mismatch: {version_output}; expected {EXPECTED_GRAPHIFY_VERSION}"
        )
    timing, output = _time_command(
        [
            *graphify_command,
            "query",
            "Target Widget",
            "--graph",
            str(graph_path),
            "--budget",
            str(CONTEXT_BUDGET),
        ],
        repeats=repeats,
    )
    graph_document = json.loads(graph_path.read_text(encoding="utf-8"))
    node_count = len(graph_document["nodes"])
    context_tokens = _estimated_context_tokens(output)
    graph_correct = _structural_two_hop_correct(output, node_count=node_count)
    bounded_context_correct = _bounded_context_qualifies(
        output,
        expected_evidence=("Gateway Anchor", "Bridge Relay", "Target Widget"),
        task_correct=graph_correct,
    )
    return {
        "commit": identity["commit"],
        "tree_hash": identity["tree_hash"],
        "dirty": identity["dirty"],
        "runtime_package_sha256": identity["runtime_package_sha256"],
        "runtime_environment": identity["runtime_environment"],
        "runtime_environment_sha256": identity["runtime_environment_sha256"],
        "version": version_output,
        "storage": {
            "graph_json_bytes": graph_path.stat().st_size,
        },
        "event_ingest": {"supported": False},
        "exact_retrieval": {
            "supported": False,
            "correct": False,
            "reason": "Graphify has no exact-event store or event identity contract",
        },
        "graph_label_lookup": {
            "supported": True,
            "correct": "Target Widget" in output,
        },
        "temporal_retrieval": {"supported": False},
        "scope_isolation": {"supported": False},
        "graph_two_hop": {
            "supported": True,
            "correct": graph_correct,
            "output_bytes": len(output.encode()),
            "estimated_context_tokens": context_tokens,
            "latency_measurement": "median_and_p95_of_fresh_cli_queries",
            **_public_raw_artifact(output),
            **timing,
        },
        "bounded_context": {
            "supported": True,
            "budget": CONTEXT_BUDGET,
            "output_bytes": len(output.encode()),
            "estimated_context_tokens": context_tokens,
            "within_budget": _within_budget(output),
            "evidence_present": all(
                marker in output
                for marker in ("Gateway Anchor", "Bridge Relay", "Target Widget")
            ),
            "correct": bounded_context_correct,
            "measurement": "same_repeated_structural_query_output",
            **_public_raw_artifact(output),
        },
        "audited_redaction": {"supported": False},
    }


def run(
    *,
    event_count: int,
    graph_nodes: int,
    repeats: int,
    optmem_repo: Path,
    graphify_bin: Path,
) -> dict[str, Any]:
    measurement_protocol = _measurement_protocol(repeats)
    with tempfile.TemporaryDirectory(prefix="iris-comparison-") as temporary:
        root = Path(temporary)
        graph_path = root / "synthetic-graph.json"
        _make_graph(graph_path, graph_nodes)
        ingest_repeats = max(3, repeats)
        ingest_samples, ingest_orders = _measure_ingest_trials(
            root / "ingest-trials",
            event_count=event_count,
            repeats=ingest_repeats,
            optmem_repo=optmem_repo,
        )
        iris = _iris_results(
            root / "iris",
            graph_path,
            event_count=event_count,
            repeats=repeats,
            ingest_seconds_samples=ingest_samples["iris_memory"],
        )
        optmem = _optmem_results(
            optmem_repo,
            root / "optmem",
            event_count=event_count,
            repeats=repeats,
            ingest_seconds_samples=ingest_samples["optmem"],
        )
        graphify = _graphify_results(graphify_bin, graph_path, repeats=repeats)

    functional = {
        "iris_memory": {
            "exact": iris["exact_retrieval"]["correct"],
            "temporal": (
                iris["temporal_retrieval"]["historical_correct"]
                and iris["temporal_retrieval"]["current_correct"]
            ),
            "scope": not iris["scope_isolation"]["cross_scope_leak"],
            "graph_two_hop": iris["graph_two_hop"]["correct"],
            "bounded_context": iris["bounded_context"]["correct"],
            "audited_redaction": (
                iris["audited_redaction"]["payload_absent_from_retrieval"]
                and iris["audited_redaction"]["chain_valid"]
            ),
        },
        "optmem": {
            "exact": optmem["exact_retrieval"]["correct"],
            "temporal": False,
            "scope": False,
            "graph_two_hop": False,
            "bounded_context": optmem["bounded_context"]["correct"],
            "audited_redaction": False,
        },
        "graphify": {
            "exact": graphify["exact_retrieval"]["correct"],
            "temporal": False,
            "scope": False,
            "graph_two_hop": graphify["graph_two_hop"]["correct"],
            "bounded_context": graphify["bounded_context"]["correct"],
            "audited_redaction": False,
        },
    }
    qualification = _gate_qualification(functional)
    exact_latency = {
        "iris_memory": iris["exact_retrieval"]["median_ms"],
        "optmem": optmem["exact_retrieval"]["median_ms"],
    }
    exact_context = {
        "iris_memory": iris["exact_retrieval"]["estimated_context_tokens"],
        "optmem": optmem["exact_retrieval"]["estimated_context_tokens"],
    }
    graph_latency = {
        "iris_memory": iris["graph_two_hop"]["median_ms"],
        "graphify": graphify["graph_two_hop"]["median_ms"],
    }
    graph_context = {
        "iris_memory": iris["graph_two_hop"]["estimated_context_tokens"],
        "graphify": graphify["graph_two_hop"]["estimated_context_tokens"],
    }
    ingest_throughput = {
        "iris_memory": iris["event_ingest"]["items_per_second"],
        "optmem": optmem["event_ingest"]["items_per_second"],
    }
    ingest_storage = {
        "iris_memory": iris["storage"]["event_store_bytes_per_event"],
        "optmem": optmem["storage"]["bytes_per_event_without_completed_summaries"],
    }
    ingest_qualification = {
        "iris_memory": _ingest_qualifies(iris["event_ingest"]),
        "optmem": _ingest_qualifies(optmem["event_ingest"]),
    }
    exact_qualification = {
        "iris_memory": iris["exact_retrieval"]["correct"],
        "optmem": optmem["exact_retrieval"]["correct"],
    }
    graph_qualification = {
        "iris_memory": iris["graph_two_hop"]["correct"],
        "graphify": graphify["graph_two_hop"]["correct"],
    }
    provenance = _artifact_provenance(
        iris_repo=IRIS_REPOSITORY,
        graphify_bin=graphify_bin,
        optmem_commit=optmem["commit"],
        optmem_tree_hash=optmem["tree_hash"],
        optmem_tracked_dirty=optmem["tracked_dirty"],
        optmem_memo_sha256=optmem["memo_sha256"],
        optmem_allowed_untracked_count=optmem["allowed_untracked_count"],
        optmem_allowed_untracked_status_sha256=optmem[
            "allowed_untracked_status_sha256"
        ],
        graphify_commit=graphify["commit"],
        graphify_tree_hash=graphify["tree_hash"],
        graphify_dirty=graphify["dirty"],
        graphify_runtime_package_sha256=graphify["runtime_package_sha256"],
        graphify_runtime_environment=graphify["runtime_environment"],
        graphify_runtime_environment_sha256=graphify[
            "runtime_environment_sha256"
        ],
        graphify_version=graphify["version"],
    )
    decision_eligibility = _decision_eligibility(measurement_protocol, provenance)
    decision_grade = decision_eligibility["eligible"]
    exact_lane = {
        "eligible": (
            _qualified_systems(["iris_memory", "optmem"], exact_qualification)
            if decision_grade
            else []
        ),
        "qualification": exact_qualification,
        "latency_ms": exact_latency,
        "estimated_context_tokens": exact_context,
        "raw_artifacts": {
            system: {
                "raw_output": data["exact_retrieval"]["raw_output"],
                "raw_output_sha256": data["exact_retrieval"]["raw_output_sha256"],
            }
            for system, data in (("iris_memory", iris), ("optmem", optmem))
        },
        "latency_winner": _resource_winner(
            exact_latency,
            exact_qualification,
            conclusion_eligible=decision_grade,
        ),
        "context_winner": _resource_winner(
            exact_context,
            exact_qualification,
            conclusion_eligible=decision_grade,
        ),
    }
    workload_recommendation, diagnostic_observations = _workload_outputs(
        decision_grade
    )
    return {
        "schema": COMPARISON_SCHEMA,
        "methodology": {
            "synthetic_seed": SYNTHETIC_SEED,
            "event_count": event_count,
            "graph_nodes": graph_nodes,
            "graph_edges": graph_nodes - 1,
            "query_repeats": repeats,
            "ingest_repeats": ingest_repeats,
            "measurement_protocol": measurement_protocol,
            "decision_eligibility": decision_eligibility,
            "ingest_trial_order": [list(order) for order in ingest_orders],
            "latency_boundary": "fresh CLI process per timed query, warm OS filesystem cache",
            "query_latency_statistics": (
                "median and nearest-rank p95 over repeated timed queries; "
                "functional probes marked single-shot are not latency comparisons"
            ),
            "context_size_estimate": (
                "ceil(Unicode code points / 3.5), a shared character proxy rather "
                "than a model-specific tokenizer"
            ),
            "ingest_boundary": (
                "Iris public in-process batch API; OptMem official fresh CLI process"
            ),
            "data": "deterministic synthetic fixtures only",
            "model_calls": 0,
            "limitations": [
                "Both ingestion paths issue one durable acknowledgement per bulk "
                "operation; only Iris separately guarantees all-or-none commit semantics.",
                "Ingestion process boundaries differ and raw throughput is therefore "
                "reported as diagnostic rather than a universal winner.",
                "OptMem summary-generation model cost is excluded; wake "
                "readiness is reported separately.",
                "Graphify is evaluated as a graph navigator, not as an event-memory store.",
                "Functional gates are not a weighted universal score.",
                "Peak RAM, CPU energy, maintenance labor and public-dataset answer "
                "quality are not measured in this synthetic run.",
            ],
        },
        "environment": {
            "python": sys.version.split()[0],
            "sqlite": sqlite3.sqlite_version,
            "platform": platform.platform(),
            "machine": platform.machine(),
        },
        "provenance": provenance,
        "systems": {
            "iris_memory": iris,
            "optmem": optmem,
            "graphify": graphify,
        },
        "functional_gates": functional,
        "efficiency_envelope": {
            "definition": (
                "correct useful work divided by consumed time, context, storage and "
                "operational cost"
            ),
            "selection_rule": (
                "qualify on every mandatory capability first; compare resource vectors "
                "only among systems that complete the same task"
            ),
            "decision_eligibility": decision_eligibility,
            "operational_qualification": qualification,
            "specialized_lanes": {
                "durable_bulk_ingest": {
                    "eligible": (
                        _qualified_systems(
                            ["iris_memory", "optmem"], ingest_qualification
                        )
                        if decision_grade
                        else []
                    ),
                    "qualification": ingest_qualification,
                    "durable_ack": {
                        "iris_memory": iris["event_ingest"]["durable_ack"],
                        "optmem": optmem["event_ingest"]["durable_ack"],
                    },
                    "items_per_second": ingest_throughput,
                    "bytes_per_event": ingest_storage,
                    "median_ms": {
                        "iris_memory": iris["event_ingest"]["median_ms"],
                        "optmem": optmem["event_ingest"]["median_ms"],
                    },
                    "p95_ms": {
                        "iris_memory": iris["event_ingest"]["p95_ms"],
                        "optmem": optmem["event_ingest"]["p95_ms"],
                    },
                    "throughput_winner": _resource_winner(
                        ingest_throughput,
                        ingest_qualification,
                        higher_is_better=True,
                        conclusion_eligible=decision_grade,
                    ),
                    "storage_winner": _resource_winner(
                        ingest_storage,
                        ingest_qualification,
                        conclusion_eligible=decision_grade,
                    ),
                    "comparison_note": (
                        "OptMem stores a raw fixed-width log; Iris also prepares payload "
                        "hashes, a global chain, FTS and an atomic checkpoint"
                    ),
                },
                "all_or_none_ingest": {
                    "eligible": ["iris_memory"] if decision_grade else [],
                    "supported": {
                        "iris_memory": iris["event_ingest"]["all_or_none"],
                        "optmem": optmem["event_ingest"]["all_or_none"],
                    },
                    "comparison_note": (
                        "OptMem durable bulk import may retain a complete-record prefix "
                        "after interruption, so it is not an atomicity peer."
                    ),
                },
                "exact_event_lookup_raw_output": exact_lane,
                "exact_event_lookup": _legacy_exact_lane(exact_lane),
                "structural_two_hop": {
                    "eligible": (
                        _qualified_systems(
                            ["iris_memory", "graphify"], graph_qualification
                        )
                        if decision_grade
                        else []
                    ),
                    "qualification": graph_qualification,
                    "latency_ms": graph_latency,
                    "estimated_context_tokens": graph_context,
                    "raw_artifacts": {
                        system: {
                            "raw_output": data["graph_two_hop"]["raw_output"],
                            "raw_output_sha256": data["graph_two_hop"][
                                "raw_output_sha256"
                            ],
                        }
                        for system, data in (
                            ("iris_memory", iris),
                            ("graphify", graphify),
                        )
                    },
                    "latency_winner": _resource_winner(
                        graph_latency,
                        graph_qualification,
                        conclusion_eligible=decision_grade,
                    ),
                    "context_winner": _resource_winner(
                        graph_context,
                        graph_qualification,
                        conclusion_eligible=decision_grade,
                    ),
                },
                "bounded_context": {
                    "eligible": (
                        _qualified_systems(
                            ["iris_memory", "optmem", "graphify"],
                            {
                                "iris_memory": iris["bounded_context"]["correct"],
                                "optmem": optmem["bounded_context"]["correct"],
                                "graphify": graphify["bounded_context"]["correct"],
                            },
                        )
                        if decision_grade
                        else []
                    ),
                    "raw_artifacts": {
                        system: {
                            "raw_output": data["bounded_context"]["raw_output"],
                            "raw_output_sha256": data["bounded_context"][
                                "raw_output_sha256"
                            ],
                        }
                        for system, data in (
                            ("iris_memory", iris),
                            ("optmem", optmem),
                            ("graphify", graphify),
                        )
                    },
                },
            },
            "universal_composite_score": None,
            "reason_no_composite": (
                "weights would encode an unstated product decision and let cheap, "
                "unsupported operations hide mandatory failures"
            ),
        },
        "workload_recommendation": workload_recommendation,
        "diagnostic_workload_observations": diagnostic_observations,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", type=int, default=10_000)
    parser.add_argument("--graph-nodes", type=int, default=10_000)
    parser.add_argument("--repeats", type=int, default=15)
    parser.add_argument("--optmem-repo", type=Path, required=True)
    parser.add_argument("--graphify-bin", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.events < 10 or args.graph_nodes < 3 or args.repeats < 1:
        parser.error("--events >= 10, --graph-nodes >= 3 and --repeats >= 1 are required")

    result = run(
        event_count=args.events,
        graph_nodes=args.graph_nodes,
        repeats=args.repeats,
        optmem_repo=args.optmem_repo.resolve(),
        graphify_bin=args.graphify_bin.resolve(),
    )
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
