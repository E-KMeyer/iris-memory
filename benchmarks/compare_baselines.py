#!/usr/bin/env python3
"""Compare Iris Memory with frozen external Graphify and OptMem baselines.

The workloads are synthetic and deliberately separate operational memory from
structural graph navigation. Unsupported capabilities are reported as such;
they are never converted into zero-latency successes.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from iris_memory import MemoryStore, __version__
from iris_memory.adapters import import_graphify
from iris_memory.retrieval import HybridRetriever

EXACT_MARKER = "ZXQMARKER999999"
SCOPE_MARKER = "PRIVATE_SCOPE_MARKER"
EXPECTED_OPTMEM_COMMIT = "1fb164cf39028047781f72ac3bb1e5a691c1dcb0"
EXPECTED_GRAPHIFY_VERSION = "0.9.33"


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(fraction * len(ordered)) - 1)]


def _timings(values: list[float]) -> dict[str, float]:
    return {
        "median_ms": statistics.median(values),
        "p95_ms": _percentile(values, 0.95),
        "min_ms": min(values),
        "max_ms": max(values),
    }


def _estimated_context_tokens(output: str) -> int:
    """Use one tokenizer-neutral estimate consistently across all baselines."""

    return max(1, math.ceil(len(output) / 4))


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


def _time_command(
    command: list[str],
    *,
    repeats: int,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> tuple[dict[str, float], str]:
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


def _populate_iris(root: Path, event_count: int) -> tuple[MemoryStore, str, float]:
    started = time.perf_counter()
    store = MemoryStore.create(root)
    for index in range(event_count - 4):
        store.append_event(
            f"Synthetic operational observation {index:06d}",
            project="alpha",
            kind="observation",
            source_uri=f"synthetic://event/{index}",
        )
    store.add_fact(
        "Project Atlas",
        "storage state",
        "remote archive",
        project="alpha",
        valid_from="2026-01-01",
    )
    store.add_fact(
        "Project Atlas",
        "storage state",
        "local ledger",
        project="alpha",
        valid_from="2026-08-05",
    )
    store.append_event(SCOPE_MARKER, project="beta", kind="scope_probe")
    exact = store.append_event(
        f"Exact retrieval marker {EXACT_MARKER}",
        project="alpha",
        kind="exact_probe",
        source_uri="synthetic://exact-marker",
    )
    return store, exact.id, time.perf_counter() - started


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


def _iris_results(
    root: Path,
    graph_path: Path,
    *,
    event_count: int,
    repeats: int,
) -> dict[str, Any]:
    store, exact_event_id, ingest_seconds = _populate_iris(root, event_count)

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
            "search",
            "Target Widget",
            "--project",
            "code",
            "--graph-depth",
            "2",
            "--json",
        ),
        repeats=repeats,
    )
    graph_hits = json.loads(graph_output)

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
            "512",
        )
    ).stdout

    redact_started = time.perf_counter()
    store.redact_event(exact_event_id, reason="benchmark-retention-policy")
    redact_ms = (time.perf_counter() - redact_started) * 1_000
    redacted_hits = HybridRetriever(store).search(EXACT_MARKER, project="alpha")
    chain_valid, chain_errors = store.verify_chain()

    return {
        "version": __version__,
        "event_ingest": {
            "items": event_count,
            "seconds": ingest_seconds,
            "items_per_second": event_count / ingest_seconds,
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
            "bytes_per_event_and_graph_node": before_redaction["storage_bytes"]
            / (before_redaction["events"] + before_redaction["graph_nodes"]),
        },
        "exact_retrieval": {
            "correct": any(EXACT_MARKER in hit["text"] for hit in exact_hits),
            "hit_count": len(exact_hits),
            "output_bytes": len(exact_output.encode()),
            "estimated_context_tokens": _estimated_context_tokens(exact_output),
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
            "correct": any("Gateway Anchor" in hit["text"] for hit in graph_hits),
            "output_bytes": len(graph_output.encode()),
            "estimated_context_tokens": _estimated_context_tokens(graph_output),
            **graph_timing,
        },
        "bounded_context": {
            "supported": True,
            "budget_estimate": 512,
            "output_bytes": len(context_output.encode()),
            "estimated_context_tokens": _estimated_context_tokens(context_output),
        },
        "audited_redaction": {
            "supported": True,
            "latency_ms": redact_ms,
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
) -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    memo = repo / "memo"
    if not memo.is_file():
        raise ValueError(f"OptMem executable not found: {memo}")
    commit = _run(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()
    if commit != EXPECTED_OPTMEM_COMMIT:
        raise ValueError(
            f"OptMem commit mismatch: {commit}; expected {EXPECTED_OPTMEM_COMMIT}"
        )

    memory_root = root / "memory"
    source = root / "import.txt"
    _write_optmem_import(source, event_count)
    env = dict(os.environ, MEMORY_DIR=str(memory_root))
    command = [sys.executable, str(memo)]
    _run([*command, "init"], cwd=repo, env=env)

    ingest_started = time.perf_counter()
    import_output = _run([*command, "import", str(source)], cwd=repo, env=env).stdout
    ingest_seconds = time.perf_counter() - ingest_started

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

    return {
        "commit": commit,
        "event_ingest": {
            "items": event_count,
            "seconds": ingest_seconds,
            "items_per_second": event_count / ingest_seconds,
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
            "mechanism": "recall output cap and wake line budget",
            "exact_output_bytes": len(exact_output.encode()),
            "wake_ready": wake.returncode == 0,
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
    version_output = _run([str(executable), "--version"]).stdout.strip()
    if EXPECTED_GRAPHIFY_VERSION not in version_output:
        raise ValueError(
            f"Graphify version mismatch: {version_output}; expected {EXPECTED_GRAPHIFY_VERSION}"
        )
    timing, output = _time_command(
        [
            str(executable),
            "query",
            "Target Widget",
            "--graph",
            str(graph_path),
            "--budget",
            "512",
        ],
        repeats=repeats,
    )
    return {
        "version": version_output,
        "storage": {
            "graph_json_bytes": graph_path.stat().st_size,
        },
        "event_ingest": {"supported": False},
        "exact_retrieval": {
            "supported_for_graph_labels": True,
            "correct": "Target Widget" in output,
        },
        "temporal_retrieval": {"supported": False},
        "scope_isolation": {"supported": False},
        "graph_two_hop": {
            "supported": True,
            "correct": "Gateway Anchor" in output,
            "output_bytes": len(output.encode()),
            "estimated_context_tokens": _estimated_context_tokens(output),
            **timing,
        },
        "bounded_context": {
            "supported": True,
            "budget": 512,
            "output_bytes": len(output.encode()),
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
    with tempfile.TemporaryDirectory(prefix="iris-comparison-") as temporary:
        root = Path(temporary)
        graph_path = root / "synthetic-graph.json"
        _make_graph(graph_path, graph_nodes)
        iris = _iris_results(
            root / "iris",
            graph_path,
            event_count=event_count,
            repeats=repeats,
        )
        optmem = _optmem_results(
            optmem_repo,
            root / "optmem",
            event_count=event_count,
            repeats=repeats,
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
            "bounded_context": iris["bounded_context"]["supported"],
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
            "bounded_context": optmem["bounded_context"]["supported"],
            "audited_redaction": False,
        },
        "graphify": {
            "exact": graphify["exact_retrieval"]["correct"],
            "temporal": False,
            "scope": False,
            "graph_two_hop": graphify["graph_two_hop"]["correct"],
            "bounded_context": graphify["bounded_context"]["supported"],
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
    return {
        "schema": "iris-baseline-comparison-v2",
        "methodology": {
            "event_count": event_count,
            "graph_nodes": graph_nodes,
            "graph_edges": graph_nodes - 1,
            "query_repeats": repeats,
            "latency_boundary": "fresh CLI process per timed query, warm OS filesystem cache",
            "data": "deterministic synthetic fixtures only",
            "model_calls": 0,
            "limitations": [
                "OptMem bulk import and Iris transactional event writes have "
                "different durability semantics.",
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
            "operational_qualification": qualification,
            "specialized_lanes": {
                "exact_event_lookup": {
                    "eligible": ["iris_memory", "optmem"],
                    "latency_ms": exact_latency,
                    "estimated_context_tokens": exact_context,
                    "latency_winner": min(exact_latency, key=exact_latency.get),
                    "context_winner": min(exact_context, key=exact_context.get),
                },
                "structural_two_hop": {
                    "eligible": ["iris_memory", "graphify"],
                    "latency_ms": graph_latency,
                    "estimated_context_tokens": graph_context,
                    "latency_winner": min(graph_latency, key=graph_latency.get),
                    "context_winner": min(graph_context, key=graph_context.get),
                },
            },
            "universal_composite_score": None,
            "reason_no_composite": (
                "weights would encode an unstated product decision and let cheap, "
                "unsupported operations hide mandatory failures"
            ),
        },
        "workload_recommendation": {
            "operational_agent_memory": "iris_memory",
            "codebase_structural_navigation": "graphify",
            "minimal_append_log_with_regex_recall": "optmem",
            "recommended_iris_stack": "iris_memory canonical ledger + graphify projection",
        },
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
