#!/usr/bin/env python3
"""Serve the live Iris Memory baseline dashboard on localhost.

The server intentionally uses only the Python standard library. It executes the
same frozen synthetic probes as ``compare_baselines.py`` and streams phase and
measurement events to the browser with Server-Sent Events.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import html
import importlib.util
import json
import math
import os
import platform
import queue
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
import webbrowser
from collections.abc import Callable
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template
from types import ModuleType
from typing import Any
from urllib.parse import parse_qs, urlsplit

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ASSET_ROOT = Path(__file__).resolve().parent / "dashboard"
RUNTIME_ROOT = PROJECT_ROOT / "benchmark-results"
DEFAULT_PID_PATH = RUNTIME_ROOT / "dashboard.pid"
DEFAULT_LOG_PATH = RUNTIME_ROOT / "dashboard.log"
MAX_REQUEST_BYTES = 16_384
MAX_REPORT_BYTES = 8 * 1024 * 1024
MIN_QUERY_REPEATS_FOR_CONCLUSION = 3
SOURCE_AUDIT_PATH = PROJECT_ROOT / "docs" / "SOURCE_AUDIT.md"

STANDARD_PROFILE = {
    "events": 1_000,
    "graph_nodes": 1_000,
    "repeats": 7,
    "samples": 5,
    "warmups": 0,
    "fixture_seed": 0,
    "deadline_seconds": 600,
}
STRESS_PROFILE = {
    "events": 25_000,
    "graph_nodes": 25_000,
    "repeats": 11,
    "samples": 8,
    "warmups": 2,
    "fixture_seed": 20_260_805,
    "deadline_seconds": 1_800,
}
PROFILE_DEFAULTS = {
    "standard": STANDARD_PROFILE,
    "stress": STRESS_PROFILE,
}
STRESS_FIXTURE_PROFILE = "randomized_mixed"

SYSTEM_LABELS = {
    "iris_memory": "Iris Memory",
    "optmem": "OptMem",
    "graphify": "Graphify",
}

INDEPENDENT_GATE_LABELS = {
    "event_ingest": "Ingestão durável de eventos",
    "exact_event_retrieval": "Recuperação exata de eventos",
    "temporal_truth": "Verdade histórica e atual",
    "scope_isolation": "Isolamento por projeto",
    "native_structural_extraction": "Extração estrutural nativa",
    "structural_two_hop": "Consulta estrutural em dois saltos",
    "bounded_context": "Contexto com orçamento",
    "audited_redaction": "Exclusão auditável",
}

REPORT_METRICS: tuple[dict[str, Any], ...] = (
    {
        "key": "exact_context",
        "label": "Contexto · recuperação exata",
        "path": ("token_efficiency", "exact_event"),
        "unit": "proxy",
        "digits": 0,
        "direction": "lower",
        "ranked": True,
        "comparability": "comparável com ressalva: saídas funcionalmente assimétricas",
    },
    {
        "key": "structural_context",
        "label": "Contexto · consulta estrutural",
        "path": ("token_efficiency", "structural_two_hop"),
        "unit": "proxy",
        "digits": 0,
        "direction": "lower",
        "ranked": True,
        "comparability": "comparável na tarefa estrutural correta de dois saltos",
    },
    {
        "key": "exact_latency",
        "label": "Latência · recuperação exata",
        "path": ("resource_views", "exact_latency_ms"),
        "unit": "ms",
        "digits": 2,
        "direction": "lower",
        "ranked": True,
        "comparability": "comparável com ressalva: serialização e conteúdo distintos",
    },
    {
        "key": "structural_latency",
        "label": "Latência · consulta estrutural",
        "path": ("resource_views", "graph_latency_ms"),
        "unit": "ms",
        "digits": 2,
        "direction": "lower",
        "ranked": True,
        "comparability": "comparável na tarefa estrutural correta de dois saltos",
    },
    {
        "key": "ingest",
        "label": "Vazão · ingestão durável",
        "path": ("resource_views", "ingest_items_per_second"),
        "unit": "itens/s",
        "digits": 0,
        "direction": "higher",
        "ranked": False,
        "comparability": "diagnóstico: IRIS in-process × OptMem CLI fresca",
    },
    {
        "key": "event_storage",
        "label": "Armazenamento · bytes por evento",
        "path": ("resource_views", "event_storage_bytes_per_item"),
        "unit": "B/evento",
        "digits": 1,
        "direction": "lower",
        "ranked": True,
        "comparability": "comparável com ressalva: responsabilidades persistidas distintas",
    },
    {
        "key": "artifact_storage",
        "label": "Armazenamento · artefato total",
        "path": ("resource_views", "artifact_storage_bytes"),
        "unit": "bytes",
        "digits": 0,
        "direction": "lower",
        "ranked": False,
        "comparability": "diagnóstico: ledger, log e grafo não são artefatos equivalentes",
    },
)

IRIS_TRADEOFFS: dict[str, dict[str, str]] = {
    "exact_context": {
        "return": (
            "A resposta rica transporta identidade, fonte, confiança, validade temporal "
            "e metadados; esses campos tornam a evidência citável e verificável por escopo."
        ),
        "proof": (
            "O artefato bruto medido contém esses campos; HybridRetriever.search resolve "
            "project/as_of antes da saída, e os gates exact_event_retrieval, temporal_truth "
            "e scope_isolation passaram."
        ),
        "ablation": (
            "Executar a mesma consulta em perfis compact e audit, com a mesma evidência e "
            "os mesmos gates; atribuir ao envelope apenas a diferença entre os perfis."
        ),
    },
    "structural_context": {
        "return": (
            "O contexto inclui regra de não execução, escopo da requisição, confiança, "
            "digest/commit do grafo e localização dos dois endpoints de cada aresta."
        ),
        "proof": (
            "ContextAssembler preserva proveniência e orçamento; o artefato medido contém "
            "o registro do import e as fontes dos endpoints, e structural_two_hop passou."
        ),
        "ablation": (
            "Comparar envelope atual com uma codificação por dicionário para fontes e chaves, "
            "mantendo digest, commit, confiança, endpoints e correção bit a bit verificáveis."
        ),
    },
    "exact_latency": {
        "return": (
            "A busca filtra projeto e tempo, resolve proveniência, combina rankings por RRF "
            "e revalida qualquer backend semântico antes de materializar o resultado."
        ),
        "proof": (
            "HybridRetriever.search aplica resolução local a cada candidato; testes rejeitam "
            "vazamento entre projetos e evidência futura, e os gates correspondentes passaram."
        ),
        "ablation": (
            "Medir separadamente startup da CLI, abertura/validação SQLite, FTS, resolução "
            "temporal, expansão de grafo e serialização; otimizar somente o componente dominante."
        ),
    },
    "event_storage": {
        "return": (
            "Cada evento mantém envelope encadeado, payload hash-bound removível, checkpoint "
            "e índice FTS pronto no mesmo commit durável."
        ),
        "proof": (
            "Hᵢ = SHA-256('iris-event-v2' ∥ Hᵢ₋₁ ∥ canonical(envelopeᵢ)); append_events "
            "publica envelopes, payloads, FTS e checkpoint numa única transação, e verify_chain "
            "recalcula a cadeia."
        ),
        "ablation": (
            "Usar SQLite dbstat e checkpoint fixo para decompor bytes por tabela/índice/WAL; "
            "comparar ledger, payload e FTS sem remover integridade ou prontidão de consulta."
        ),
    },
}

IRIS_ALGORITHM_PROOFS: tuple[dict[str, str], ...] = (
    {
        "id": "A1",
        "title": "Integridade e atomicidade",
        "gate": "event_ingest",
        "invariant": (
            "Hᵢ = SHA-256('iris-event-v2' ∥ Hᵢ₋₁ ∥ canonical(envelopeᵢ)); "
            "um lote confirmado publica envelope, payload, FTS e checkpoint juntos."
        ),
        "source": "src/iris_memory/store.py::_append_events; MemoryStore.verify_chain",
        "test": (
            "tests/test_store.py::test_atomic_batch_rolls_back_envelopes_payloads_fts_and_checkpoint"
        ),
    },
    {
        "id": "A2",
        "title": "Escopo e verdade temporal",
        "gate": "scope_isolation",
        "invariant": (
            "Todo candidato é resolvido novamente com project e as_of antes do ranking final; "
            "um backend opcional não pode ampliar o escopo local."
        ),
        "source": "src/iris_memory/retrieval.py::HybridRetriever.search::_resolve",
        "test": (
            "tests/test_retrieval.py::test_semantic_backend_result_is_rechecked_against_project_scope"
        ),
    },
    {
        "id": "A3",
        "title": "Contexto limitado e citável",
        "gate": "bounded_context",
        "invariant": (
            "Uma evidência só entra se estimate_tokens(candidato) ≤ orçamento; fonte, confiança "
            "e vínculos de evidência permanecem no JSONL."
        ),
        "source": "src/iris_memory/context.py::ContextAssembler.assemble",
        "test": "tests/test_retrieval.py::test_context_is_cited_and_respects_budget",
    },
    {
        "id": "A4",
        "title": "Redação auditável",
        "gate": "audited_redaction",
        "invariant": (
            "A remoção anexa prova posterior com hashes, invalida projeções e elimina o payload "
            "na mesma transação sem reescrever a cadeia."
        ),
        "source": "src/iris_memory/store.py::MemoryStore.redact_event",
        "test": "tests/test_store.py::test_redaction_erases_payload_and_rebuildable_derivatives",
    },
    {
        "id": "A5",
        "title": "Travessia estrutural com proveniência",
        "gate": "structural_two_hop",
        "invariant": (
            "A expansão é limitada por profundidade e cada aresta selecionada conserva import, "
            "digest e localização dos endpoints."
        ),
        "source": "src/iris_memory/retrieval.py::HybridRetriever._graph_expand",
        "test": "benchmarks/compare_baselines.py::_structural_two_hop_correct",
    },
)


def _load_baseline() -> ModuleType:
    source = Path(__file__).with_name("compare_baselines.py")
    spec = importlib.util.spec_from_file_location("iris_dashboard_baseline", source)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load benchmark module: {source}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


BASELINE = _load_baseline()


def _runtime_source_manifest_sha256() -> str:
    paths = [
        Path(__file__).resolve(),
        Path(__file__).with_name("compare_baselines.py").resolve(),
        *(PROJECT_ROOT / "src" / "iris_memory").rglob("*.py"),
        *(
            ASSET_ROOT / name
            for name in (
                "index.html",
                "app.js",
                "styles.css",
                "cinematic.css",
                "report_template.html",
            )
        ),
    ]
    digest = hashlib.sha256()
    for path in sorted(paths):
        relative = path.relative_to(PROJECT_ROOT).as_posix().encode()
        content = path.read_bytes()
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return digest.hexdigest()


LOADED_RUNTIME_SOURCE_MANIFEST_SHA256 = _runtime_source_manifest_sha256()


def _dashboard_source_snapshot() -> dict[str, Any]:
    return {
        "git": BASELINE._git_provenance(PROJECT_ROOT),
        "runtime_source_manifest_sha256": _runtime_source_manifest_sha256(),
        "frozen_source_audit_sha256": BASELINE._sha256_file(SOURCE_AUDIT_PATH),
    }


def _external_identity_snapshot(
    *, optmem_repo: Path, graphify_bin: Path
) -> dict[str, Any]:
    optmem = BASELINE._optmem_checkout(optmem_repo)
    graphify = BASELINE._graphify_checkout(graphify_bin)
    return {
        "valid": True,
        "optmem": {
            key: optmem[key]
            for key in (
                "commit",
                "tree_hash",
                "tracked_dirty",
                "memo_sha256",
                "allowed_untracked_count",
                "allowed_untracked_status_sha256",
            )
        },
        "graphify": {
            "commit": graphify["commit"],
            "tree_hash": graphify["tree_hash"],
            "dirty": graphify["dirty"],
            "wrapper_sha256": BASELINE._sha256_file(graphify_bin.resolve(strict=True)),
            "runtime_package_sha256": graphify["runtime_package_sha256"],
            "runtime_environment_sha256": graphify[
                "runtime_environment_sha256"
            ],
        },
    }


def _safe_external_identity_snapshot(
    *, optmem_repo: Path, graphify_bin: Path
) -> dict[str, Any]:
    try:
        return _external_identity_snapshot(
            optmem_repo=optmem_repo,
            graphify_bin=graphify_bin,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return {"valid": False, "error_type": type(exc).__name__}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _resource_snapshot() -> dict[str, Any]:
    """Capture local harness pressure without adding a runtime dependency."""

    maximum_rss_bytes: int | None = None
    child_maximum_rss_bytes: int | None = None
    try:
        import resource

        self_usage = resource.getrusage(resource.RUSAGE_SELF)
        child_usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        multiplier = 1 if sys.platform == "darwin" else 1024
        maximum_rss_bytes = int(self_usage.ru_maxrss * multiplier)
        child_maximum_rss_bytes = int(child_usage.ru_maxrss * multiplier)
    except (ImportError, OSError, ValueError):
        pass

    io_counters: dict[str, int] = {}
    try:
        for line in Path("/proc/self/io").read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition(":")
            if separator and value.strip().isdigit():
                io_counters[key] = int(value.strip())
    except OSError:
        pass

    available_memory_bytes: int | None = None
    try:
        memory_lines = Path("/proc/meminfo").read_text(encoding="utf-8").splitlines()
        available_line = next(
            line for line in memory_lines if line.startswith("MemAvailable:")
        )
        available_memory_bytes = int(available_line.split()[1]) * 1024
    except (OSError, StopIteration, ValueError, IndexError):
        pass

    process_times = os.times()
    return {
        "captured_at": _utc_now(),
        "monotonic_seconds": time.monotonic(),
        "logical_cpu_count": os.cpu_count(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "process_user_cpu_seconds": process_times.user,
        "process_system_cpu_seconds": process_times.system,
        "children_user_cpu_seconds": process_times.children_user,
        "children_system_cpu_seconds": process_times.children_system,
        "process_maximum_rss_bytes": maximum_rss_bytes,
        "children_maximum_rss_bytes": child_maximum_rss_bytes,
        "available_memory_bytes": available_memory_bytes,
        "process_io": io_counters or None,
        "temporary_disk_free_bytes": shutil.disk_usage(tempfile.gettempdir()).free,
    }


def _validate_config(raw: dict[str, Any]) -> dict[str, Any]:
    profile = raw.get("profile", "stress")
    if not isinstance(profile, str) or profile not in PROFILE_DEFAULTS:
        raise ValueError("profile must be standard or stress")
    defaults = PROFILE_DEFAULTS[profile]
    constraints = {
        "events": (10, 100_000, defaults["events"]),
        "graph_nodes": (3, 100_000, defaults["graph_nodes"]),
        "repeats": (1, 30, defaults["repeats"]),
        "samples": (3, 8, defaults["samples"]),
        "warmups": (0, 5, defaults["warmups"]),
        "fixture_seed": (0, 2_147_483_647, defaults["fixture_seed"]),
        "deadline_seconds": (30, 7_200, defaults["deadline_seconds"]),
    }
    validated: dict[str, int] = {}
    for field, (minimum, maximum, default) in constraints.items():
        value = raw.get(field, default)
        if field == "graph_nodes" and value is None:
            value = raw.get("events", constraints["events"][2])
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{field} must be an integer")
        if not minimum <= value <= maximum:
            raise ValueError(f"{field} must be between {minimum} and {maximum}")
        validated[field] = value
    return {"profile": profile, **validated}


def _sweep_values(maximum: int, *, minimum: int, samples: int) -> list[int]:
    """Return unique logarithmic load points ending exactly at ``maximum``."""
    if maximum <= minimum:
        return [maximum]
    ratio = (maximum / minimum) ** (1 / (samples - 1))
    values = [round(minimum * ratio**index) for index in range(samples)]
    values[0] = minimum
    values[-1] = maximum
    return list(dict.fromkeys(values))


def _paired_sweep(config: dict[str, Any]) -> list[tuple[int, int]]:
    """Return the exact event/node coordinates a dashboard run must measure."""

    event_points = _sweep_values(
        config["events"], minimum=10, samples=config["samples"]
    )
    graph_points = _sweep_values(
        config["graph_nodes"], minimum=3, samples=config["samples"]
    )
    point_count = max(len(event_points), len(graph_points))
    if point_count > 1:
        event_points = [
            event_points[round(index * (len(event_points) - 1) / (point_count - 1))]
            for index in range(point_count)
        ]
        graph_points = [
            graph_points[round(index * (len(graph_points) - 1) / (point_count - 1))]
            for index in range(point_count)
        ]
    return list(zip(event_points, graph_points, strict=True))


def _fixture_subseed(master_seed: int, *, point_index: int) -> int:
    material = f"iris-heavy-v1:{master_seed}:{point_index}".encode()
    return int.from_bytes(hashlib.sha256(material).digest()[:4], "big") & 0x7FFFFFFF


def _workload_plan(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Bind every measured load to its deterministic fixture identity."""

    profile = config.get("profile", "standard")
    master_seed = int(config.get("fixture_seed", 0))
    plan: list[dict[str, Any]] = []
    for index, (events, graph_nodes) in enumerate(_paired_sweep(config), start=1):
        randomized = profile == "stress"
        plan.append(
            {
                "index": index,
                "events": events,
                "graph_nodes": graph_nodes,
                "fixture_seed": (
                    _fixture_subseed(master_seed, point_index=index)
                    if randomized
                    else master_seed
                ),
                "fixture_profile": (
                    STRESS_FIXTURE_PROFILE if randomized else "sequential"
                ),
            }
        )
    return plan


def _independent_gates(
    iris: dict[str, Any], optmem: dict[str, Any], graphify: dict[str, Any]
) -> dict[str, dict[str, bool]]:
    return {
        "iris_memory": {
            "event_ingest": BASELINE._ingest_qualifies(iris["event_ingest"]),
            "exact_event_retrieval": iris["exact_retrieval"]["correct"],
            "temporal_truth": (
                iris["temporal_retrieval"]["historical_correct"]
                and iris["temporal_retrieval"]["current_correct"]
            ),
            "scope_isolation": not iris["scope_isolation"]["cross_scope_leak"],
            # The current core consumes a serialized graph projection. It does
            # not yet extract a production graph from source by itself.
            "native_structural_extraction": False,
            "structural_two_hop": iris["graph_two_hop"]["correct"],
            "bounded_context": iris["bounded_context"].get("correct", False),
            "audited_redaction": (
                iris["audited_redaction"]["payload_absent_from_retrieval"]
                and iris["audited_redaction"]["chain_valid"]
            ),
        },
        "optmem": {
            "event_ingest": BASELINE._ingest_qualifies(optmem["event_ingest"]),
            "exact_event_retrieval": optmem["exact_retrieval"]["correct"],
            "temporal_truth": False,
            "scope_isolation": False,
            "native_structural_extraction": False,
            "structural_two_hop": False,
            "bounded_context": optmem["bounded_context"].get("correct", False),
            "audited_redaction": False,
        },
        "graphify": {
            "event_ingest": False,
            "exact_event_retrieval": False,
            "temporal_truth": False,
            "scope_isolation": False,
            "native_structural_extraction": True,
            "structural_two_hop": graphify["graph_two_hop"]["correct"],
            "bounded_context": graphify["bounded_context"].get("correct", False),
            "audited_redaction": False,
        },
    }


def _qualification(gates: dict[str, dict[str, bool]]) -> dict[str, dict[str, Any]]:
    total = len(INDEPENDENT_GATE_LABELS)
    return {
        system: {
            "passed": sum(values.values()),
            "required": total,
            "coverage_percent": 100 * sum(values.values()) / total,
            "qualified": all(values.values()),
            "missing": [key for key, passed in values.items() if not passed],
        }
        for system, values in gates.items()
    }


def _event_storage_per_item(system: str, data: dict[str, Any]) -> float | None:
    storage = data.get("storage", {})
    if system == "iris_memory":
        if "event_store_bytes_per_event" in storage:
            return float(storage["event_store_bytes_per_event"])
        if "event_ledger_bytes_per_event" in storage:
            return float(storage["event_ledger_bytes_per_event"])
        items = data.get("event_ingest", {}).get("items") or 0
        return float(storage.get("bytes", 0)) / items if items else None
    if system == "optmem":
        value = storage.get("bytes_per_event_without_completed_summaries")
        return float(value) if value is not None else None
    return None


def _dashboard_provenance(
    *,
    optmem: dict[str, Any],
    graphify: dict[str, Any],
    graphify_bin: Path,
    source_start: dict[str, Any],
    external_start: dict[str, Any],
    external_end: dict[str, Any],
) -> dict[str, Any]:
    """Bind a dashboard decision to the exact audited sources it executed."""

    provenance = BASELINE._artifact_provenance(
        iris_repo=PROJECT_ROOT,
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
    source_end = _dashboard_source_snapshot()
    start_git = source_start["git"]
    end_git = source_end["git"]
    git_unchanged = all(
        start_git.get(key) == end_git.get(key)
        for key in ("commit", "dirty", "dirty_entry_count", "status_sha256")
    )
    runtime_unchanged = (
        LOADED_RUNTIME_SOURCE_MANIFEST_SHA256
        == source_start["runtime_source_manifest_sha256"]
        == source_end["runtime_source_manifest_sha256"]
    )
    audit_unchanged = (
        source_start["frozen_source_audit_sha256"]
        == source_end["frozen_source_audit_sha256"]
    )
    optmem_unchanged = (
        external_start.get("valid") is True
        and external_end.get("valid") is True
        and external_start.get("optmem") == external_end.get("optmem")
    )
    graphify_unchanged = (
        external_start.get("valid") is True
        and external_end.get("valid") is True
        and external_start.get("graphify") == external_end.get("graphify")
    )
    external_unchanged = optmem_unchanged and graphify_unchanged
    iris = provenance["iris_memory"]
    iris["commit_reproduces_executed_source"] = (
        iris["commit_reproduces_executed_source"]
        and start_git.get("commit_reproduces_executed_source") is True
        and git_unchanged
        and runtime_unchanged
    )
    iris["dashboard_execution_identity"] = {
        "loaded_runtime_source_manifest_sha256": (
            LOADED_RUNTIME_SOURCE_MANIFEST_SHA256
        ),
        "run_start_runtime_source_manifest_sha256": source_start[
            "runtime_source_manifest_sha256"
        ],
        "run_end_runtime_source_manifest_sha256": source_end[
            "runtime_source_manifest_sha256"
        ],
        "run_start_git": start_git,
        "run_end_git": end_git,
        "git_unchanged_during_run": git_unchanged,
        "loaded_source_matches_start_and_end": runtime_unchanged,
    }
    provenance["frozen_source_audit"] = {
        "repository_path": "docs/SOURCE_AUDIT.md",
        "sha256": (
            source_start["frozen_source_audit_sha256"]
            if audit_unchanged
            else None
        ),
        "run_start_sha256": source_start["frozen_source_audit_sha256"],
        "run_end_sha256": source_end["frozen_source_audit_sha256"],
        "unchanged_during_run": audit_unchanged,
        "executed_in_benchmark": False,
    }
    provenance["external_execution_identity"] = {
        "run_start": external_start,
        "run_end": external_end,
        "unchanged_during_run": external_unchanged,
    }
    provenance["optmem"]["tracked_dirty"] = (
        provenance["optmem"]["tracked_dirty"] or not optmem_unchanged
    )
    provenance["optmem"]["unchanged_during_run"] = optmem_unchanged
    provenance["graphify"]["dirty"] = (
        provenance["graphify"]["dirty"] or not graphify_unchanged
    )
    provenance["graphify"]["unchanged_during_run"] = graphify_unchanged
    return provenance


def _dashboard_decision_eligibility(
    *, config: dict[str, Any], provenance: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    protocol = BASELINE._measurement_protocol(config["repeats"])
    eligibility = BASELINE._decision_eligibility(protocol, provenance)
    audit = provenance.get("frozen_source_audit", {})
    reasons = list(eligibility["reasons"])
    if not audit.get("sha256"):
        reasons.append("frozen_source_audit_is_not_hash_bound")
    eligibility = {
        **eligibility,
        "eligible": not reasons,
        "reasons": reasons,
        "requires": [
            *eligibility["requires"],
            "sha256_bound_frozen_source_audit",
        ],
    }
    return protocol, eligibility


def _assemble_result(
    *,
    iris: dict[str, Any],
    optmem: dict[str, Any],
    graphify: dict[str, Any],
    provenance: dict[str, Any],
    config: dict[str, Any],
    elapsed_seconds: float,
    series: list[dict[str, Any]] | None = None,
    load_evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    systems = {
        "iris_memory": iris,
        "optmem": optmem,
        "graphify": graphify,
    }
    gates = _independent_gates(iris, optmem, graphify)
    if series:
        gates = {
            system: {
                gate: all(
                    point["independent_gates"][system][gate] for point in series
                )
                for gate in values
            }
            for system, values in gates.items()
        }
    qualification = _qualification(gates)
    qualified = [name for name, value in qualification.items() if value["qualified"]]
    top_coverage = max(value["passed"] for value in qualification.values())
    coverage_leaders = [
        name for name, value in qualification.items() if value["passed"] == top_coverage
    ]
    coverage_reference = coverage_leaders[0]
    closest = coverage_reference if len(coverage_leaders) == 1 else None

    # Build the public summary from the same correctness-gated representation
    # used by the charts.  Callers that assemble a single result without a
    # sweep must not be able to reintroduce an invalid raw metric here.
    last_series_point = (
        series[-1]
        if series
        else _series_point(
            iris=iris,
            optmem=optmem,
            graphify=graphify,
            events=config["events"],
            graph_nodes=config["graph_nodes"],
        )
    )
    iris_graph_tokens = (
        last_series_point["token_efficiency"]["structural_two_hop"]["iris_memory"]
    )
    graphify_graph_tokens = (
        last_series_point["token_efficiency"]["structural_two_hop"]["graphify"]
    )
    token_gap = (
        iris_graph_tokens - graphify_graph_tokens
        if iris_graph_tokens is not None and graphify_graph_tokens is not None
        else None
    )
    reduction_target = (
        100 * token_gap / iris_graph_tokens
        if iris_graph_tokens and token_gap is not None and token_gap > 0
        else 0.0 if token_gap is not None else None
    )

    baseline_protocol, decision_eligibility = _dashboard_decision_eligibility(
        config=config,
        provenance=provenance,
    )
    measurement_evidence = _measurement_evidence_audit(
        series=series,
        config=config,
    )
    if not measurement_evidence["valid"]:
        decision_eligibility = {
            **decision_eligibility,
            "eligible": False,
            "reasons": [
                *decision_eligibility["reasons"],
                "measurement_evidence_incomplete_or_invalid",
            ],
            "requires": [
                *decision_eligibility["requires"],
                "valid_per_point_observations_ci95_and_raw_output_hashes",
            ],
        }
    experimental = baseline_protocol["exploratory"]
    conclusion_eligible = decision_eligibility["eligible"]
    if experimental:
        decision = {
            "status": "experimental",
            "winner": None,
            "closest": None,
            "ranking": None,
            "headline": "EXPERIMENTAL — sem conclusão ou ranking",
            "detail": (
                f"A execução usou {config['repeats']} repetição(ões) de consulta; "
                f"são necessárias ao menos {MIN_QUERY_REPEATS_FOR_CONCLUSION}. "
                "Os pontos servem somente para diagnóstico."
            ),
        }
    elif not conclusion_eligible:
        measurement_invalid = (
            "measurement_evidence_incomplete_or_invalid"
            in decision_eligibility["reasons"]
        )
        provenance_invalid = any(
            reason != "measurement_evidence_incomplete_or_invalid"
            for reason in decision_eligibility["reasons"]
        )
        if measurement_invalid and provenance_invalid:
            detail = (
                "A evidência por ponto e a proveniência da execução falharam nos "
                "requisitos publicados; nenhum ranking foi emitido."
            )
        elif measurement_invalid:
            detail = (
                "A série não contém todas as cargas, observações, IC95 e hashes "
                "exigidos pelo protocolo; nenhum ranking foi emitido."
            )
        else:
            detail = (
                "A amostragem é suficiente, mas a execução não está ligada a "
                "fontes limpas e reproduzíveis; nenhum ranking foi emitido."
            )
        decision = {
            "status": "invalid_evidence" if measurement_invalid else "unreproducible",
            "winner": None,
            "closest": None,
            "ranking": None,
            "headline": (
                "INELEGÍVEL — evidência de medição inválida"
                if measurement_invalid
                else "DIAGNÓSTICO — proveniência inelegível"
            ),
            "detail": detail,
        }
    elif qualified:
        decision = {
            "status": "qualified",
            "winner": qualified[0] if len(qualified) == 1 else None,
            "closest": closest,
            "ranking": None,
            "headline": "Existe sistema independente qualificado",
            "detail": (
                f"{SYSTEM_LABELS[qualified[0]]} passou todos os gates obrigatórios."
                if len(qualified) == 1
                else "Mais de um sistema passou todos os gates; compare o custo por tarefa."
            ),
        }
    else:
        if len(coverage_leaders) == 1:
            coverage_detail = (
                f"{SYSTEM_LABELS[closest]} teve a maior cobertura "
                f"({top_coverage}/{qualification[closest]['required']})"
            )
        else:
            labels = " e ".join(SYSTEM_LABELS[name] for name in coverage_leaders)
            coverage_detail = (
                f"A maior cobertura foi um empate entre {labels} "
                f"({top_coverage}/{qualification[coverage_reference]['required']})"
            )
        decision = {
            "status": "gap",
            "winner": None,
            "closest": closest,
            "closest_candidates": coverage_leaders,
            "ranking": None,
            "headline": "Nenhum dos três é completo de forma independente",
            "detail": f"{coverage_detail}; ainda faltam gates obrigatórios.",
        }

    return {
        "schema": "iris-independent-dashboard-v2",
        "mode": "independent_systems_only",
        "generated_at": _utc_now(),
        "elapsed_seconds": elapsed_seconds,
        "config": config,
        "provenance": provenance,
        "measurement_protocol": {
            "query_repeats": config["repeats"],
            "minimum_query_repeats_for_conclusion": (
                MIN_QUERY_REPEATS_FOR_CONCLUSION
            ),
            "experimental": experimental,
            "median_ci95_available": (
                baseline_protocol["median_ci95_available"]
                and measurement_evidence["valid"]
            ),
            "conclusion_eligible": conclusion_eligible,
            "ineligibility_reasons": decision_eligibility["reasons"],
        },
        "methodology": {
            "load_campaign": load_evidence
            or {
                "profile": config.get("profile", "standard"),
                "randomized_fixtures": False,
                "visual_provisional_points_are_measurements": False,
            },
            "context_token_proxy": {
                "formula": "ceil(Unicode code points / 3.5)",
                "is_model_tokenizer": False,
                "exact_retrieval_payloads": {
                    "iris_memory": "rich JSON retrieval response",
                    "optmem": "matching recall line",
                    "graphify": None,
                },
                "comparison_note": (
                    "The same proxy is applied to asymmetric artifacts: Iris Memory "
                    "returns rich JSON while OptMem returns one matching line."
                ),
            },
            "native_structural_extraction": {
                "evidence": "frozen_source_audit",
                "evidence_sha256": provenance["frozen_source_audit"]["sha256"],
                "executed_in_benchmark": False,
                "finding_by_system": {
                    name: values["native_structural_extraction"]
                    for name, values in gates.items()
                },
            },
            "chart_series": {
                "line": "visual_interpolation_between_measured_points",
                "measured_points": "markers_only",
                "synthetic_measurements": False,
            },
            "ingest_comparison": {
                "iris_memory_boundary": "public in-process atomic batch API",
                "optmem_boundary": "official fresh CLI import process",
                "diagnostic_not_universal_winner": True,
            },
            "measurement_evidence": measurement_evidence,
        },
        "systems": systems,
        "benchmark_series": series or [],
        "independent_readiness": {
            "gate_labels": INDEPENDENT_GATE_LABELS,
            "gates": gates,
            "qualification": qualification,
            "decision": decision,
            "evidence_note": (
                "Seven runtime gates (durable ingest plus six operational "
                "capabilities) are preserved with evidence at every point. Native "
                "structural extraction is an architecture-readiness gate from the "
                "SHA-256-bound frozen source audit, not a per-run extractor probe."
            ),
        },
        "token_efficiency": {
            "exact_event": {
                "iris_memory": (
                    last_series_point["token_efficiency"]["exact_event"][
                        "iris_memory"
                    ]
                ),
                "optmem": (
                    last_series_point["token_efficiency"]["exact_event"]["optmem"]
                ),
                "graphify": None,
            },
            "structural_two_hop": {
                "iris_memory": iris_graph_tokens,
                "optmem": None,
                "graphify": graphify_graph_tokens,
            },
            "iris_structural_gap_tokens": token_gap,
            "iris_structural_reduction_target_percent": reduction_target,
        },
        "resource_views": {
            "exact_latency_ms": {
                "iris_memory": (
                    last_series_point["resource_views"]["exact_latency_ms"][
                        "iris_memory"
                    ]
                ),
                "optmem": (
                    last_series_point["resource_views"]["exact_latency_ms"][
                        "optmem"
                    ]
                ),
                "graphify": None,
            },
            "graph_latency_ms": {
                "iris_memory": (
                    last_series_point["resource_views"]["graph_latency_ms"][
                        "iris_memory"
                    ]
                ),
                "optmem": None,
                "graphify": (
                    last_series_point["resource_views"]["graph_latency_ms"][
                        "graphify"
                    ]
                ),
            },
            "ingest_items_per_second": {
                "iris_memory": (
                    last_series_point["resource_views"][
                        "ingest_items_per_second"
                    ]["iris_memory"]
                ),
                "optmem": (
                    last_series_point["resource_views"][
                        "ingest_items_per_second"
                    ]["optmem"]
                ),
                "graphify": None,
            },
            "event_storage_bytes_per_item": {
                name: last_series_point["resource_views"][
                    "event_storage_bytes_per_item"
                ][name]
                for name in systems
            },
            "artifact_storage_bytes": {
                "iris_memory": (
                    last_series_point["resource_views"]["artifact_storage_bytes"][
                        "iris_memory"
                    ]
                ),
                "optmem": (
                    last_series_point["resource_views"]["artifact_storage_bytes"][
                        "optmem"
                    ]
                ),
                "graphify": (
                    last_series_point["resource_views"]["artifact_storage_bytes"][
                        "graphify"
                    ]
                ),
            },
        },
        "limits": [
            "Synthetic fixtures do not prove answer quality on public memory datasets.",
            (
                "Campaign-boundary CPU/RSS/I/O snapshots are not per-system "
                "time series; energy and model/API cost are not measured."
            ),
            "Storage artifacts carry different responsibilities and are not equivalent.",
            "Iris structural queries currently start from an imported node-link fixture.",
        ],
    }


def _query_point_evidence(
    data: dict[str, Any], *, artifact_storage_bytes: int | None = None
) -> dict[str, Any]:
    evidence = {
        key: data.get(key)
        for key in (
            "correct",
            "sample_count",
            "warmup_runs",
            "observations_ms",
            "median_ms",
            "median_ci95_ms",
            "median_ci95_method",
            "median_ci95_resamples",
            "median_ci95_seed",
            "p95_ms",
            "estimated_context_tokens",
            "raw_output",
            "raw_output_sha256",
        )
    }
    if artifact_storage_bytes is not None:
        evidence["artifact_storage_bytes"] = artifact_storage_bytes
    return evidence


def _ingest_point_evidence(
    data: dict[str, Any],
    *,
    storage_bytes_per_item: float | None = None,
    artifact_storage_bytes: int | None = None,
) -> dict[str, Any]:
    evidence = {
        "qualified": BASELINE._ingest_qualifies(data),
        **{
            key: data.get(key)
            for key in (
                "items",
                "persisted_items",
                "durable_ack",
                "query_ready_after_ingest",
                "all_or_none",
                "sample_count",
                "warmup_runs",
                "observations_ms",
                "median_ms",
                "median_ci95_ms",
                "median_ci95_method",
                "median_ci95_resamples",
                "median_ci95_seed",
                "p95_ms",
            )
        },
    }
    if storage_bytes_per_item is not None:
        evidence["storage_bytes_per_item"] = storage_bytes_per_item
    if artifact_storage_bytes is not None:
        evidence["artifact_storage_bytes"] = artifact_storage_bytes
    return evidence


def _gate_point_evidence(
    *,
    gates: dict[str, dict[str, bool]],
    iris: dict[str, Any],
    optmem: dict[str, Any],
    graphify: dict[str, Any],
) -> dict[str, dict[str, dict[str, Any]]]:
    """Retain auditable evidence for every readiness boolean at this load."""

    source_audit_details = {
        "iris_memory": {
            "evidence": "frozen_source_audit",
            "finding": "consumes a serialized graph projection",
        },
        "optmem": {
            "evidence": "frozen_source_audit",
            "finding": "no native structural extractor",
        },
        "graphify": {
            "evidence": "frozen_source_audit",
            "finding": "native source-to-graph extraction is supported",
        },
    }
    details: dict[str, dict[str, dict[str, Any]]] = {
        "iris_memory": {
            "event_ingest": _ingest_point_evidence(iris["event_ingest"]),
            "exact_event_retrieval": _query_point_evidence(
                iris["exact_retrieval"]
            ),
            "temporal_truth": dict(iris["temporal_retrieval"]),
            "scope_isolation": dict(iris["scope_isolation"]),
            "native_structural_extraction": source_audit_details["iris_memory"],
            "structural_two_hop": _query_point_evidence(iris["graph_two_hop"]),
            "bounded_context": dict(iris["bounded_context"]),
            "audited_redaction": dict(iris["audited_redaction"]),
        },
        "optmem": {
            "event_ingest": _ingest_point_evidence(optmem["event_ingest"]),
            "exact_event_retrieval": _query_point_evidence(
                optmem["exact_retrieval"]
            ),
            "temporal_truth": dict(
                optmem.get(
                    "temporal_retrieval",
                    {"supported": False, "reason": "no temporal fact contract"},
                )
            ),
            "scope_isolation": dict(
                optmem.get(
                    "scope_isolation",
                    {"supported": False, "reason": "recall is not project scoped"},
                )
            ),
            "native_structural_extraction": source_audit_details["optmem"],
            "structural_two_hop": {
                "supported": False,
                "reason": "no structural graph query contract",
            },
            "bounded_context": dict(optmem["bounded_context"]),
            "audited_redaction": dict(
                optmem.get(
                    "audited_redaction",
                    {
                        "supported": False,
                        "reason": "forget does not erase the raw append log",
                    },
                )
            ),
        },
        "graphify": {
            "event_ingest": {
                "supported": False,
                "reason": "not an event-memory store",
            },
            "exact_event_retrieval": dict(
                graphify.get(
                    "exact_retrieval",
                    {
                        "supported": False,
                        "correct": False,
                        "reason": "no exact-event identity contract",
                    },
                )
            ),
            "temporal_truth": {
                "supported": False,
                "reason": "no temporal fact contract",
            },
            "scope_isolation": {
                "supported": False,
                "reason": "no event project-scope contract",
            },
            "native_structural_extraction": source_audit_details["graphify"],
            "structural_two_hop": _query_point_evidence(
                graphify["graph_two_hop"]
            ),
            "bounded_context": dict(graphify["bounded_context"]),
            "audited_redaction": {
                "supported": False,
                "reason": "no audited event-payload redaction contract",
            },
        },
    }
    return {
        system: {
            gate: {"passed": gates[system][gate], "details": evidence}
            for gate, evidence in system_details.items()
        }
        for system, system_details in details.items()
    }


def _finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _valid_sha256(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        int(value, 16)
    except ValueError:
        return False
    return True


def _timing_evidence_errors(
    data: dict[str, Any],
    *,
    expected_samples: int,
    location: str,
    require_raw_output: bool,
) -> list[str]:
    errors: list[str] = []
    observations = data.get("observations_ms")
    sample_count = data.get("sample_count")
    if sample_count != expected_samples:
        errors.append(f"{location}.sample_count")
    if not isinstance(observations, list) or len(observations) != expected_samples:
        errors.append(f"{location}.observations_ms")
        finite_observations: list[float] = []
    else:
        finite_observations = [
            float(value) for value in observations if _finite_number(value) and value >= 0
        ]
        if len(finite_observations) != expected_samples:
            errors.append(f"{location}.observations_ms_finite")

    median = data.get("median_ms")
    p95 = data.get("p95_ms")
    if not _finite_number(median) or median < 0:
        errors.append(f"{location}.median_ms")
    if not _finite_number(p95) or p95 < 0:
        errors.append(f"{location}.p95_ms")
    if len(finite_observations) == expected_samples:
        expected_median = statistics.median(finite_observations)
        expected_p95 = sorted(finite_observations)[
            max(0, math.ceil(0.95 * expected_samples) - 1)
        ]
        if not _finite_number(median) or not math.isclose(
            float(median), expected_median, rel_tol=1e-12, abs_tol=1e-12
        ):
            errors.append(f"{location}.median_mismatch")
        if not _finite_number(p95) or not math.isclose(
            float(p95), expected_p95, rel_tol=1e-12, abs_tol=1e-12
        ):
            errors.append(f"{location}.p95_mismatch")

    interval = data.get("median_ci95_ms")
    if expected_samples >= MIN_QUERY_REPEATS_FOR_CONCLUSION:
        if not isinstance(interval, dict):
            errors.append(f"{location}.median_ci95_ms")
        else:
            low = interval.get("low")
            high = interval.get("high")
            expected_interval = (
                BASELINE._bootstrap_median_ci95(finite_observations)
                if len(finite_observations) == expected_samples
                else None
            )
            if (
                not _finite_number(low)
                or not _finite_number(high)
                or not _finite_number(median)
                or low > median
                or median > high
            ):
                errors.append(f"{location}.median_ci95_bounds")
            elif expected_interval is None or not (
                math.isclose(
                    float(low),
                    float(expected_interval["low"]),
                    rel_tol=1e-12,
                    abs_tol=1e-12,
                )
                and math.isclose(
                    float(high),
                    float(expected_interval["high"]),
                    rel_tol=1e-12,
                    abs_tol=1e-12,
                )
            ):
                errors.append(f"{location}.median_ci95_mismatch")
        if data.get("median_ci95_method") != (
            "deterministic_nonparametric_percentile_bootstrap"
        ):
            errors.append(f"{location}.median_ci95_method")
        if data.get("median_ci95_resamples") != BASELINE.BOOTSTRAP_RESAMPLES:
            errors.append(f"{location}.median_ci95_resamples")
        if data.get("median_ci95_seed") != BASELINE.STATISTICAL_BOOTSTRAP_SEED:
            errors.append(f"{location}.median_ci95_seed")

    if require_raw_output:
        raw_output = data.get("raw_output")
        raw_digest = data.get("raw_output_sha256")
        if not isinstance(raw_output, str) or not raw_output:
            errors.append(f"{location}.raw_output")
        elif not isinstance(raw_digest, str) or not hmac.compare_digest(
            raw_digest,
            hashlib.sha256(raw_output.encode()).hexdigest(),
        ):
            errors.append(f"{location}.raw_output_sha256")
    return errors


def _metric_matches(actual: Any, expected: float | int | None) -> bool:
    if expected is None:
        return actual is None
    return _finite_number(actual) and math.isclose(
        float(actual), float(expected), rel_tol=1e-12, abs_tol=1e-12
    )


def _series_metric_errors(point: dict[str, Any], *, location: str) -> list[str]:
    """Bind every public chart value to its qualified per-point evidence."""

    errors: list[str] = []
    task_evidence = point.get("task_evidence", {})
    qualification = point.get("resource_qualification", {})
    tokens = point.get("token_efficiency", {})
    resources = point.get("resource_views", {})

    query_lanes = {
        "exact_event": {
            "systems": ("iris_memory", "optmem"),
            "latency_view": "exact_latency_ms",
        },
        "structural_two_hop": {
            "systems": ("iris_memory", "graphify"),
            "latency_view": "graph_latency_ms",
        },
    }
    supported_by_lane = {
        "exact_event": {"iris_memory", "optmem"},
        "structural_two_hop": {"iris_memory", "graphify"},
        "durable_ingest": {"iris_memory", "optmem"},
    }
    gate_by_lane = {
        "exact_event": "exact_event_retrieval",
        "structural_two_hop": "structural_two_hop",
        "durable_ingest": "event_ingest",
    }
    for lane, supported in supported_by_lane.items():
        for system in SYSTEM_LABELS:
            evidence = task_evidence.get(lane, {}).get(system)
            if lane == "durable_ingest" and isinstance(evidence, dict):
                expected = BASELINE._ingest_qualifies(evidence)
            elif lane != "durable_ingest" and isinstance(evidence, dict):
                expected = evidence.get("correct") is True
            else:
                expected = False
            if system not in supported:
                expected = False
            if qualification.get(lane, {}).get(system) is not expected:
                errors.append(f"{location}.resource_qualification.{lane}.{system}")
            if system in supported:
                gate = gate_by_lane[lane]
                if (
                    point.get("independent_gates", {}).get(system, {}).get(gate)
                    is not expected
                ):
                    errors.append(f"{location}.task_gate_binding.{lane}.{system}")
                gate_details = (
                    point.get("gate_evidence", {})
                    .get(system, {})
                    .get(gate, {})
                    .get("details", {})
                )
                if isinstance(evidence, dict) and isinstance(gate_details, dict):
                    shared_keys = {
                        "correct",
                        "items",
                        "persisted_items",
                        "durable_ack",
                        "query_ready_after_ingest",
                        "sample_count",
                        "warmup_runs",
                        "observations_ms",
                        "median_ms",
                        "median_ci95_ms",
                        "p95_ms",
                        "estimated_context_tokens",
                        "raw_output_sha256",
                    }
                    if any(
                        evidence.get(key) != gate_details.get(key)
                        for key in shared_keys
                        if key in evidence or key in gate_details
                    ):
                        errors.append(f"{location}.task_gate_evidence.{lane}.{system}")

    for lane, specification in query_lanes.items():
        for system in specification["systems"]:
            evidence = task_evidence.get(lane, {}).get(system, {})
            qualified = evidence.get("correct") is True
            raw_output = evidence.get("raw_output")
            expected_tokens = (
                BASELINE._estimated_context_tokens(raw_output)
                if qualified and isinstance(raw_output, str)
                else None
            )
            if qualified and evidence.get("estimated_context_tokens") != expected_tokens:
                errors.append(f"{location}.{lane}.{system}.context_proxy_evidence")
            if not _metric_matches(
                tokens.get(lane, {}).get(system), expected_tokens
            ):
                errors.append(f"{location}.token_efficiency.{lane}.{system}")
            expected_latency = evidence.get("median_ms") if qualified else None
            if not _metric_matches(
                resources.get(specification["latency_view"], {}).get(system),
                expected_latency,
            ):
                errors.append(
                    f"{location}.resource_views.{specification['latency_view']}.{system}"
                )

    unsupported_metrics = (
        ("token_efficiency", "exact_event", "graphify"),
        ("token_efficiency", "structural_two_hop", "optmem"),
        ("resource_views", "exact_latency_ms", "graphify"),
        ("resource_views", "graph_latency_ms", "optmem"),
        ("resource_views", "ingest_items_per_second", "graphify"),
        ("resource_views", "event_storage_bytes_per_item", "graphify"),
    )
    roots = {"token_efficiency": tokens, "resource_views": resources}
    for root, lane, system in unsupported_metrics:
        if roots[root].get(lane, {}).get(system) is not None:
            errors.append(f"{location}.{root}.{lane}.{system}")

    ingest_evidence = task_evidence.get("durable_ingest", {})
    for system in ("iris_memory", "optmem"):
        evidence = ingest_evidence.get(system, {})
        qualified = BASELINE._ingest_qualifies(evidence)
        median_ms = evidence.get("median_ms")
        items = evidence.get("items")
        expected_throughput = (
            items * 1_000 / median_ms
            if qualified
            and isinstance(items, int)
            and not isinstance(items, bool)
            and _finite_number(median_ms)
            and median_ms > 0
            else None
        )
        if evidence.get("items") != point.get("events"):
            errors.append(f"{location}.durable_ingest.{system}.items")
        if not _metric_matches(
            resources.get("ingest_items_per_second", {}).get(system),
            expected_throughput,
        ):
            errors.append(
                f"{location}.resource_views.ingest_items_per_second.{system}"
            )
        expected_per_item = (
            evidence.get("storage_bytes_per_item") if qualified else None
        )
        if not _metric_matches(
            resources.get("event_storage_bytes_per_item", {}).get(system),
            expected_per_item,
        ):
            errors.append(
                f"{location}.resource_views.event_storage_bytes_per_item.{system}"
            )
        expected_artifact = (
            evidence.get("artifact_storage_bytes") if qualified else None
        )
        if not _metric_matches(
            resources.get("artifact_storage_bytes", {}).get(system),
            expected_artifact,
        ):
            errors.append(f"{location}.resource_views.artifact_storage_bytes.{system}")

    graph_evidence = task_evidence.get("structural_two_hop", {}).get(
        "graphify", {}
    )
    expected_graph_artifact = (
        graph_evidence.get("artifact_storage_bytes")
        if graph_evidence.get("correct") is True
        else None
    )
    if not _metric_matches(
        resources.get("artifact_storage_bytes", {}).get("graphify"),
        expected_graph_artifact,
    ):
        errors.append(f"{location}.resource_views.artifact_storage_bytes.graphify")
    return errors


def _gate_pass_from_evidence(
    *, system: str, gate: str, details: dict[str, Any]
) -> bool:
    if gate == "event_ingest":
        return system != "graphify" and BASELINE._ingest_qualifies(details)
    if gate == "exact_event_retrieval":
        return system != "graphify" and details.get("correct") is True
    if gate == "temporal_truth":
        return (
            system == "iris_memory"
            and details.get("historical_correct") is True
            and details.get("current_correct") is True
        )
    if gate == "scope_isolation":
        return system == "iris_memory" and details.get("cross_scope_leak") is False
    if gate == "native_structural_extraction":
        return system == "graphify"
    if gate == "structural_two_hop":
        return system in {"iris_memory", "graphify"} and details.get("correct") is True
    if gate == "bounded_context":
        return details.get("correct") is True
    if gate == "audited_redaction":
        return (
            system == "iris_memory"
            and details.get("payload_absent_from_retrieval") is True
            and details.get("chain_valid") is True
        )
    return False


def _measurement_evidence_audit(
    *, series: list[dict[str, Any]] | None, config: dict[str, Any]
) -> dict[str, Any]:
    """Validate that every measured point really satisfies the public protocol."""

    if series is None:
        return {
            "applicable": False,
            "valid": True,
            "errors": [],
            "note": "single-result assembly; live dashboard runs always provide a series",
        }

    errors: list[str] = []
    expected_points = _workload_plan(config)
    if len(series) != len(expected_points):
        errors.append("series.length")
    expected_queries = config["repeats"]
    expected_ingests = max(MIN_QUERY_REPEATS_FOR_CONCLUSION, expected_queries)
    query_tasks = {
        "exact_event": ("iris_memory", "optmem"),
        "structural_two_hop": ("iris_memory", "graphify"),
    }
    for point_index, point in enumerate(series, start=1):
        prefix = f"point_{point_index}"
        if point_index <= len(expected_points):
            expected = expected_points[point_index - 1]
            if point.get("events") != expected["events"]:
                errors.append(f"{prefix}.events")
            if point.get("graph_nodes") != expected["graph_nodes"]:
                errors.append(f"{prefix}.graph_nodes")
            if config.get("profile") == "stress":
                workload = point.get("workload")
                if not isinstance(workload, dict):
                    errors.append(f"{prefix}.workload")
                else:
                    for field in ("fixture_seed", "fixture_profile"):
                        if workload.get(field) != expected[field]:
                            errors.append(f"{prefix}.workload.{field}")
                    expected_manifest = BASELINE._fixture_manifest(
                        expected["events"],
                        expected["fixture_seed"],
                        expected["fixture_profile"],
                    )
                    if workload.get("event_semantic_sha256") != expected_manifest.get(
                        "semantic_sha256"
                    ):
                        errors.append(f"{prefix}.workload.event_semantic_sha256")
                    if not _valid_sha256(workload.get("graph_sha256")):
                        errors.append(f"{prefix}.workload.graph_sha256")
        else:
            errors.append(f"{prefix}.unexpected")
        for task, systems in query_tasks.items():
            for system in systems:
                evidence = point.get("task_evidence", {}).get(task, {}).get(system)
                if not isinstance(evidence, dict):
                    errors.append(f"{prefix}.{task}.{system}.missing")
                    continue
                errors.extend(
                    _timing_evidence_errors(
                        evidence,
                        expected_samples=expected_queries,
                        location=f"{prefix}.{task}.{system}",
                        require_raw_output=True,
                    )
                )
                if config.get("warmups", 0) and evidence.get(
                    "warmup_runs"
                ) != config["warmups"]:
                    errors.append(f"{prefix}.{task}.{system}.warmup_runs")
        for system in ("iris_memory", "optmem"):
            evidence = (
                point.get("task_evidence", {})
                .get("durable_ingest", {})
                .get(system)
            )
            if not isinstance(evidence, dict):
                errors.append(f"{prefix}.durable_ingest.{system}.missing")
                continue
            errors.extend(
                _timing_evidence_errors(
                    evidence,
                    expected_samples=expected_ingests,
                    location=f"{prefix}.durable_ingest.{system}",
                    require_raw_output=False,
                )
            )

        point_gates = point.get("independent_gates", {})
        gate_evidence = point.get("gate_evidence", {})
        for system in SYSTEM_LABELS:
            for gate in INDEPENDENT_GATE_LABELS:
                record = gate_evidence.get(system, {}).get(gate)
                details = record.get("details") if isinstance(record, dict) else None
                if not isinstance(details, dict):
                    errors.append(f"{prefix}.gate_evidence.{system}.{gate}")
                    continue
                expected_pass = _gate_pass_from_evidence(
                    system=system,
                    gate=gate,
                    details=details,
                )
                if (
                    record.get("passed") is not expected_pass
                    or point_gates.get(system, {}).get(gate) is not expected_pass
                ):
                    errors.append(f"{prefix}.gate_binding.{system}.{gate}")
        for system in SYSTEM_LABELS:
            bounded = (
                gate_evidence.get(system, {})
                .get("bounded_context", {})
                .get("details", {})
            )
            raw_output = bounded.get("raw_output")
            raw_digest = bounded.get("raw_output_sha256")
            if not isinstance(raw_output, str) or not raw_output:
                errors.append(f"{prefix}.bounded_context.{system}.raw_output")
            elif not isinstance(raw_digest, str) or not hmac.compare_digest(
                raw_digest,
                hashlib.sha256(raw_output.encode()).hexdigest(),
            ):
                errors.append(f"{prefix}.bounded_context.{system}.raw_output_sha256")
        errors.extend(_series_metric_errors(point, location=prefix))

    return {
        "applicable": True,
        "valid": not errors,
        "errors": sorted(set(errors)),
        "expected_query_samples_per_point": expected_queries,
        "expected_ingest_samples_per_point": expected_ingests,
        "fixture_profile": (
            STRESS_FIXTURE_PROFILE
            if config.get("profile") == "stress"
            else "sequential"
        ),
        "warmups_excluded_per_query": config.get("warmups", 0),
        "validated_points": len(series),
    }


def _series_point(
    *,
    iris: dict[str, Any],
    optmem: dict[str, Any],
    graphify: dict[str, Any],
    events: int,
    graph_nodes: int,
    workload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Keep qualified chart values and enough raw evidence to audit each point."""
    gates = _independent_gates(iris, optmem, graphify)
    qualifies = {
        "exact_event": {
            "iris_memory": iris["exact_retrieval"]["correct"],
            "optmem": optmem["exact_retrieval"]["correct"],
            "graphify": False,
        },
        "structural_two_hop": {
            "iris_memory": iris["graph_two_hop"]["correct"],
            "optmem": False,
            "graphify": graphify["graph_two_hop"]["correct"],
        },
        "durable_ingest": {
            "iris_memory": BASELINE._ingest_qualifies(iris["event_ingest"]),
            "optmem": BASELINE._ingest_qualifies(optmem["event_ingest"]),
            "graphify": False,
        },
    }

    def qualified_value(
        task: str, system: str, value: float | int | None
    ) -> float | int | None:
        return value if qualifies[task][system] else None

    iris_ingest_evidence = _ingest_point_evidence(
        iris["event_ingest"],
        storage_bytes_per_item=_event_storage_per_item("iris_memory", iris),
        artifact_storage_bytes=iris["storage"]["bytes"],
    )
    optmem_ingest_evidence = _ingest_point_evidence(
        optmem["event_ingest"],
        storage_bytes_per_item=_event_storage_per_item("optmem", optmem),
        artifact_storage_bytes=optmem["storage"]["bytes"],
    )
    iris_structural_evidence = _query_point_evidence(
        iris["graph_two_hop"],
        artifact_storage_bytes=iris["storage"]["bytes"],
    )
    graphify_structural_evidence = _query_point_evidence(
        graphify["graph_two_hop"],
        artifact_storage_bytes=graphify["storage"]["graph_json_bytes"],
    )

    return {
        "events": events,
        "graph_nodes": graph_nodes,
        "workload": workload,
        "independent_gates": gates,
        "gate_evidence": _gate_point_evidence(
            gates=gates,
            iris=iris,
            optmem=optmem,
            graphify=graphify,
        ),
        "resource_qualification": qualifies,
        "task_evidence": {
            "exact_event": {
                "iris_memory": _query_point_evidence(iris["exact_retrieval"]),
                "optmem": _query_point_evidence(optmem["exact_retrieval"]),
            },
            "structural_two_hop": {
                "iris_memory": iris_structural_evidence,
                "graphify": graphify_structural_evidence,
            },
            "durable_ingest": {
                "iris_memory": iris_ingest_evidence,
                "optmem": optmem_ingest_evidence,
            },
        },
        "token_efficiency": {
            "exact_event": {
                "iris_memory": qualified_value(
                    "exact_event",
                    "iris_memory",
                    iris["exact_retrieval"]["estimated_context_tokens"],
                ),
                "optmem": qualified_value(
                    "exact_event",
                    "optmem",
                    optmem["exact_retrieval"]["estimated_context_tokens"],
                ),
                "graphify": None,
            },
            "structural_two_hop": {
                "iris_memory": qualified_value(
                    "structural_two_hop",
                    "iris_memory",
                    iris["graph_two_hop"]["estimated_context_tokens"],
                ),
                "optmem": None,
                "graphify": qualified_value(
                    "structural_two_hop",
                    "graphify",
                    graphify["graph_two_hop"]["estimated_context_tokens"],
                ),
            },
        },
        "resource_views": {
            "exact_latency_ms": {
                "iris_memory": qualified_value(
                    "exact_event", "iris_memory", iris["exact_retrieval"]["median_ms"]
                ),
                "optmem": qualified_value(
                    "exact_event", "optmem", optmem["exact_retrieval"]["median_ms"]
                ),
                "graphify": None,
            },
            "graph_latency_ms": {
                "iris_memory": qualified_value(
                    "structural_two_hop",
                    "iris_memory",
                    iris["graph_two_hop"]["median_ms"],
                ),
                "optmem": None,
                "graphify": qualified_value(
                    "structural_two_hop",
                    "graphify",
                    graphify["graph_two_hop"]["median_ms"],
                ),
            },
            "ingest_items_per_second": {
                "iris_memory": qualified_value(
                    "durable_ingest",
                    "iris_memory",
                    iris["event_ingest"]["items_per_second"],
                ),
                "optmem": qualified_value(
                    "durable_ingest",
                    "optmem",
                    optmem["event_ingest"]["items_per_second"],
                ),
                "graphify": None,
            },
            "event_storage_bytes_per_item": {
                "iris_memory": qualified_value(
                    "durable_ingest",
                    "iris_memory",
                    _event_storage_per_item("iris_memory", iris),
                ),
                "optmem": qualified_value(
                    "durable_ingest",
                    "optmem",
                    _event_storage_per_item("optmem", optmem),
                ),
                "graphify": None,
            },
            "artifact_storage_bytes": {
                "iris_memory": qualified_value(
                    "durable_ingest", "iris_memory", iris["storage"]["bytes"]
                ),
                "optmem": qualified_value(
                    "durable_ingest", "optmem", optmem["storage"]["bytes"]
                ),
                "graphify": qualified_value(
                    "structural_two_hop",
                    "graphify",
                    graphify["storage"]["graph_json_bytes"],
                ),
            },
        },
    }


def _empty_provisional_point(workload: dict[str, Any]) -> dict[str, Any]:
    systems = {name: None for name in SYSTEM_LABELS}
    return {
        "events": workload["events"],
        "graph_nodes": workload["graph_nodes"],
        "workload": {
            "fixture_seed": workload["fixture_seed"],
            "fixture_profile": workload["fixture_profile"],
        },
        "provisional": True,
        "token_efficiency": {
            "exact_event": dict(systems),
            "structural_two_hop": dict(systems),
        },
        "resource_views": {
            "exact_latency_ms": dict(systems),
            "graph_latency_ms": dict(systems),
            "ingest_items_per_second": dict(systems),
            "event_storage_bytes_per_item": dict(systems),
            "artifact_storage_bytes": dict(systems),
        },
    }


def _set_provisional_metric(
    point: dict[str, Any], path: tuple[str, str], system: str, value: Any
) -> None:
    if system in SYSTEM_LABELS and (value is None or _finite_number(value)):
        point[path[0]][path[1]][system] = value


def _apply_system_to_provisional(
    point: dict[str, Any], *, system: str, data: dict[str, Any]
) -> None:
    if system == "iris_memory":
        _set_provisional_metric(
            point,
            ("token_efficiency", "exact_event"),
            system,
            data["exact_retrieval"]["estimated_context_tokens"],
        )
        _set_provisional_metric(
            point,
            ("token_efficiency", "structural_two_hop"),
            system,
            data["graph_two_hop"]["estimated_context_tokens"],
        )
        _set_provisional_metric(
            point,
            ("resource_views", "graph_latency_ms"),
            system,
            data["graph_two_hop"]["median_ms"],
        )
        storage = data["storage"]
        per_item = _event_storage_per_item(system, data)
        total = storage["bytes"]
    elif system == "optmem":
        _set_provisional_metric(
            point,
            ("token_efficiency", "exact_event"),
            system,
            data["exact_retrieval"]["estimated_context_tokens"],
        )
        storage = data["storage"]
        per_item = _event_storage_per_item(system, data)
        total = storage["bytes"]
    elif system == "graphify":
        _set_provisional_metric(
            point,
            ("token_efficiency", "structural_two_hop"),
            system,
            data["graph_two_hop"]["estimated_context_tokens"],
        )
        _set_provisional_metric(
            point,
            ("resource_views", "graph_latency_ms"),
            system,
            data["graph_two_hop"]["median_ms"],
        )
        per_item = None
        total = data["storage"]["graph_json_bytes"]
    else:
        return

    if system != "graphify":
        _set_provisional_metric(
            point,
            ("resource_views", "exact_latency_ms"),
            system,
            data["exact_retrieval"]["median_ms"],
        )
        _set_provisional_metric(
            point,
            ("resource_views", "ingest_items_per_second"),
            system,
            data["event_ingest"]["items_per_second"],
        )
    _set_provisional_metric(
        point,
        ("resource_views", "event_storage_bytes_per_item"),
        system,
        per_item,
    )
    _set_provisional_metric(
        point,
        ("resource_views", "artifact_storage_bytes"),
        system,
        total,
    )


Publish = Callable[[dict[str, Any]], None]

STAGE_LABELS = {
    "fixture": "PREPARANDO CARGA",
    "ingest": "MEDINDO INGESTÃO",
    "exact_retrieval": "MEDINDO RECUPERAÇÃO",
    "graph_two_hop": "MEDINDO GRAFO",
    "system_complete": "CONSOLIDANDO SISTEMA",
    "point_complete": "CONSOLIDANDO PONTO",
}


class _LivePointProgress:
    """Translate real timing callbacks into non-classifying live evidence."""

    def __init__(
        self,
        *,
        publish: Publish,
        workload: dict[str, Any],
        point_total: int,
    ) -> None:
        self.publish = publish
        self.workload = workload
        self.point_total = point_total
        self.provisional = _empty_provisional_point(workload)
        self.observations: dict[tuple[str, str], list[float]] = {}
        self.observation_count = 0

    def _common(self, *, stage: str, system: str | None) -> dict[str, Any]:
        return {
            "point_index": self.workload["index"],
            "point_total": self.point_total,
            "events": self.workload["events"],
            "graph_nodes": self.workload["graph_nodes"],
            "fixture_seed": self.workload["fixture_seed"],
            "fixture_profile": self.workload["fixture_profile"],
            "system": system,
            "stage": stage,
            "stage_label": STAGE_LABELS.get(stage, stage.replace("_", " ").upper()),
        }

    def stage(
        self,
        stage: str,
        *,
        system: str | None = None,
        completed: int = 0,
        total: int = 0,
        determinate: bool = False,
    ) -> None:
        self.publish(
            {
                "kind": "progress",
                **self._common(stage=stage, system=system),
                "completed": completed,
                "total": total,
                "determinate": determinate,
            }
        )

    def observe(self, event: dict[str, Any]) -> None:
        raw_stage = str(event.get("stage", event.get("phase", "measurement")))
        task = str(event.get("task", ""))
        stage = task if raw_stage == "query" and task else raw_stage
        if stage == "structural_two_hop":
            stage = "graph_two_hop"
        system = str(event.get("system", ""))
        if system not in SYSTEM_LABELS:
            return
        completed = int(event.get("completed", event.get("index", 0)))
        total = int(event.get("total", 0))
        raw_duration_ms = event.get("duration_ms")
        duration_ms = (
            float(raw_duration_ms) if _finite_number(raw_duration_ms) else None
        )
        if duration_ms is None:
            raw_elapsed_seconds = event.get("elapsed_seconds")
            elapsed_seconds = (
                float(raw_elapsed_seconds)
                if _finite_number(raw_elapsed_seconds)
                else None
            )
            if elapsed_seconds is not None:
                duration_ms = elapsed_seconds * 1_000
        if duration_ms is None or duration_ms <= 0:
            self.stage(
                stage,
                system=system,
                completed=completed,
                total=total,
                determinate=total > 0,
            )
            return

        values = self.observations.setdefault((stage, system), [])
        values.append(duration_ms)
        aggregate = statistics.median(values)
        metric: str | None = None
        unit = "ms"
        display_value = aggregate
        if stage == "ingest":
            metric = "ingest_items_per_second"
            display_value = self.workload["events"] / (aggregate / 1_000)
            unit = "itens/s"
        elif stage == "exact_retrieval":
            metric = "exact_latency_ms"
        elif stage == "graph_two_hop":
            metric = "graph_latency_ms"

        if metric is not None:
            _set_provisional_metric(
                self.provisional,
                ("resource_views", metric),
                system,
                display_value,
            )
        self.observation_count += 1
        self.publish(
            {
                "kind": "observation",
                **self._common(stage=stage, system=system),
                "completed": completed or len(values),
                "total": total,
                "determinate": total > 0,
                "value": duration_ms,
                "aggregate": display_value,
                "aggregate_method": "median_of_completed_observations",
                "unit": unit,
                "sample": json.loads(json.dumps(self.provisional)),
            }
        )

    def system_complete(self, system: str, data: dict[str, Any]) -> None:
        _apply_system_to_provisional(self.provisional, system=system, data=data)
        self.publish(
            {
                "kind": "observation",
                **self._common(stage="system_complete", system=system),
                "completed": 1,
                "total": 1,
                "determinate": True,
                "sample": json.loads(json.dumps(self.provisional)),
            }
        )


def _log(publish: Publish, message: str, *, level: str = "info") -> None:
    publish({"kind": "log", "level": level, "message": message})


def _run_comparison(
    *,
    config: dict[str, Any],
    optmem_repo: Path,
    graphify_bin: Path,
    publish: Publish,
) -> dict[str, Any]:
    source_start = _dashboard_source_snapshot()
    external_start = _external_identity_snapshot(
        optmem_repo=optmem_repo,
        graphify_bin=graphify_bin,
    )
    started = time.perf_counter()
    deadline = started + config.get("deadline_seconds", 600)
    resource_start = _resource_snapshot()
    workload_plan = _workload_plan(config)
    point_count = len(workload_plan)
    series: list[dict[str, Any]] = []
    streamed_observations = 0

    def ensure_deadline() -> None:
        if time.perf_counter() > deadline:
            raise TimeoutError(
                f"Benchmark excedeu o deadline de {config['deadline_seconds']} s"
            )

    with tempfile.TemporaryDirectory(prefix="iris-dashboard-") as temporary:
        root = Path(temporary)
        _log(
            publish,
            f"Campanha {config.get('profile', 'standard')} com {point_count} pontos até "
            f"{config['events']:,} eventos e {config['graph_nodes']:,} nós",
        )
        for workload in workload_plan:
            ensure_deadline()
            index = workload["index"]
            event_count = workload["events"]
            graph_count = workload["graph_nodes"]
            live = _LivePointProgress(
                publish=publish,
                workload=workload,
                point_total=point_count,
            )

            def on_observation(
                event: dict[str, Any], live_progress: _LivePointProgress = live
            ) -> None:
                ensure_deadline()
                live_progress.observe(event)

            live.stage("fixture")
            _log(
                publish,
                f"[PONTO {index}/{point_count}] {event_count:,} eventos · "
                f"{graph_count:,} nós · seed {workload['fixture_seed']}",
                level="notice",
            )
            with tempfile.TemporaryDirectory(
                prefix=f"point-{index:02d}-", dir=root
            ) as point_temporary:
                point_root = Path(point_temporary)
                graph_path = point_root / "synthetic-graph.json"
                BASELINE._make_graph(
                    graph_path,
                    graph_count,
                    fixture_seed=workload["fixture_seed"],
                    fixture_profile=workload["fixture_profile"],
                )
                live.stage("fixture", completed=1, total=1, determinate=True)

                publish(
                    {"kind": "phase", "system": "iris_memory", "status": "running"}
                )
                _log(publish, "[INGESTÃO] stores novos, ordem alternada e seeds derivados")
                ingest_samples, _ingest_orders = BASELINE._measure_ingest_trials(
                    point_root / "ingest-trials",
                    event_count=event_count,
                    repeats=max(3, config["repeats"]),
                    optmem_repo=optmem_repo,
                    fixture_seed=workload["fixture_seed"],
                    fixture_profile=workload["fixture_profile"],
                    warmups=config.get("warmups", 0),
                    progress=on_observation,
                )

                _log(publish, "[IRIS] ingestão, verdade temporal e consultas")
                iris = BASELINE._iris_results(
                    point_root / "iris",
                    graph_path,
                    event_count=event_count,
                    repeats=config["repeats"],
                    ingest_seconds_samples=ingest_samples["iris_memory"],
                    fixture_seed=workload["fixture_seed"],
                    fixture_profile=workload["fixture_profile"],
                    warmups=config.get("warmups", 0),
                    progress=on_observation,
                )
                publish({"kind": "system", "system": "iris_memory", "data": iris})
                live.system_complete("iris_memory", iris)
                _log(
                    publish,
                    "[IRIS] ponto medido — "
                    f"{iris['exact_retrieval']['median_ms']:.1f} ms · "
                    f"{iris['graph_two_hop']['estimated_context_tokens']} tokens",
                    level="success",
                )

                publish({"kind": "phase", "system": "optmem", "status": "running"})
                _log(publish, "[OPTMEM] importação e recuperação exata")
                optmem = BASELINE._optmem_results(
                    optmem_repo,
                    point_root / "optmem",
                    event_count=event_count,
                    repeats=config["repeats"],
                    ingest_seconds_samples=ingest_samples["optmem"],
                    fixture_seed=workload["fixture_seed"],
                    fixture_profile=workload["fixture_profile"],
                    warmups=config.get("warmups", 0),
                    progress=on_observation,
                )
                publish({"kind": "system", "system": "optmem", "data": optmem})
                live.system_complete("optmem", optmem)
                _log(
                    publish,
                    "[OPTMEM] ponto medido — "
                    f"{optmem['exact_retrieval']['median_ms']:.1f} ms · "
                    f"{optmem['exact_retrieval']['estimated_context_tokens']} tokens",
                    level="success",
                )

                publish({"kind": "phase", "system": "graphify", "status": "running"})
                _log(publish, "[GRAPHIFY] travessia em grafo aleatorizado")
                graphify = BASELINE._graphify_results(
                    graphify_bin,
                    graph_path,
                    repeats=config["repeats"],
                    warmups=config.get("warmups", 0),
                    progress=on_observation,
                    fixture_seed=workload["fixture_seed"],
                    fixture_profile=workload["fixture_profile"],
                )
                publish({"kind": "system", "system": "graphify", "data": graphify})
                live.system_complete("graphify", graphify)
                _log(
                    publish,
                    "[GRAPHIFY] ponto medido — "
                    f"{graphify['graph_two_hop']['median_ms']:.1f} ms · "
                    f"{graphify['graph_two_hop']['estimated_context_tokens']} tokens",
                    level="success",
                )

                live.stage("point_complete", completed=1, total=1, determinate=True)
                event_digests = {
                    iris.get("fixture", {}).get("semantic_sha256"),
                    optmem.get("fixture", {}).get("semantic_sha256"),
                }
                graph_digests = {
                    iris.get("fixture", {}).get("graph_sha256"),
                    graphify.get("fixture", {}).get("graph_sha256"),
                }
                if len(event_digests) != 1 or not all(
                    isinstance(digest, str) and len(digest) == 64
                    for digest in event_digests
                ):
                    raise RuntimeError(
                        "Iris e OptMem não receberam o mesmo workload semântico"
                    )
                if len(graph_digests) != 1 or not all(
                    isinstance(digest, str) and len(digest) == 64
                    for digest in graph_digests
                ):
                    raise RuntimeError(
                        "Iris e Graphify não receberam o mesmo grafo canônico"
                    )
                workload_evidence = {
                    "fixture_seed": workload["fixture_seed"],
                    "fixture_profile": workload["fixture_profile"],
                    "event_semantic_sha256": next(iter(event_digests)),
                    "graph_sha256": next(iter(graph_digests)),
                }
                point = _series_point(
                    iris=iris,
                    optmem=optmem,
                    graphify=graphify,
                    events=event_count,
                    graph_nodes=graph_count,
                    workload=workload_evidence,
                )
                series.append(point)
                streamed_observations += live.observation_count
                publish(
                    {
                        "kind": "sample",
                        "index": index,
                        "total": point_count,
                        "sample": point,
                    }
                )

        for system in SYSTEM_LABELS:
            publish({"kind": "phase", "system": system, "status": "complete"})

    external_end = _safe_external_identity_snapshot(
        optmem_repo=optmem_repo,
        graphify_bin=graphify_bin,
    )
    provenance = _dashboard_provenance(
        optmem=optmem,
        graphify=graphify,
        graphify_bin=graphify_bin,
        source_start=source_start,
        external_start=external_start,
        external_end=external_end,
    )
    provenance["fixture"] = {
        "schema": "iris-heavy-v1" if config.get("profile") == "stress" else "iris-standard-v1",
        "profile": config.get("profile", "standard"),
        "master_seed": config.get("fixture_seed", 0),
        "point_seeds": [point["fixture_seed"] for point in workload_plan],
        "fixture_profile": (
            STRESS_FIXTURE_PROFILE
            if config.get("profile") == "stress"
            else "sequential"
        ),
        "randomness_used": config.get("profile") == "stress",
        "deterministic_from_seed": True,
    }
    resource_end = _resource_snapshot()
    load_evidence = {
        "schema": "iris-heavy-v1",
        "profile": config.get("profile", "standard"),
        "randomized_fixtures": config.get("profile") == "stress",
        "master_seed": config.get("fixture_seed", 0),
        "point_seeds": [point["fixture_seed"] for point in workload_plan],
        "warmups_per_query_excluded": config.get("warmups", 0),
        "timed_query_repeats_per_point": config["repeats"],
        "fresh_ingest_trials_per_system_per_point": max(3, config["repeats"]),
        "streamed_real_observations": streamed_observations,
        "deadline_seconds": config.get("deadline_seconds"),
        "resource_start": resource_start,
        "resource_end": resource_end,
        "visual_provisional_points_are_measurements": False,
        "final_series_contains_only_completed_points": True,
        "randomized_dimensions": [
            "unicode",
            "scope",
            "payload_length",
            "duplicates",
            "graph_topology",
        ],
    }
    result = _assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=provenance,
        config=config,
        elapsed_seconds=time.perf_counter() - started,
        series=series,
        load_evidence=load_evidence,
    )
    _log(publish, result["independent_readiness"]["decision"]["headline"], level="notice")
    return result


def _report_path(result: dict[str, Any], path: tuple[str, ...]) -> Any:
    current: Any = result
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _report_number(value: Any, *, digits: int = 0) -> str:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return "N/D"
    if not math.isfinite(float(value)):
        return "N/D"
    return f"{float(value):,.{digits}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _report_metric_value(value: Any, metric: dict[str, Any]) -> str:
    formatted = _report_number(value, digits=metric["digits"])
    return formatted if formatted == "N/D" else f"{formatted} {metric['unit']}"


def _report_metric_analysis(
    result: dict[str, Any], target: str
) -> list[dict[str, Any]]:
    eligible = result.get("measurement_protocol", {}).get("conclusion_eligible") is True
    analyses: list[dict[str, Any]] = []
    for metric in REPORT_METRICS:
        values = _report_path(result, metric["path"])
        values = values if isinstance(values, dict) else {}
        numeric = {
            system: float(value)
            for system, value in values.items()
            if system in SYSTEM_LABELS
            and not isinstance(value, bool)
            and isinstance(value, int | float)
            and math.isfinite(float(value))
        }
        target_value = numeric.get(target)
        outcome = "unsupported"
        best_value: float | None = None
        best_systems: list[str] = []
        delta_text = "—"
        if target_value is not None and not metric["ranked"]:
            outcome = "diagnostic"
        elif target_value is not None and not eligible:
            outcome = "ineligible"
        elif target_value is not None and numeric:
            chooser = min if metric["direction"] == "lower" else max
            best_value = chooser(numeric.values())
            best_systems = [
                system
                for system, value in numeric.items()
                if math.isclose(value, best_value, rel_tol=1e-12, abs_tol=1e-12)
            ]
            if target in best_systems:
                outcome = "tie" if len(best_systems) > 1 else "frontier"
                delta_text = "fronteira medida"
            else:
                outcome = "measured"
                absolute = (
                    target_value - best_value
                    if metric["direction"] == "lower"
                    else best_value - target_value
                )
                relative = absolute / abs(best_value) if best_value else None
                relative_text = (
                    f"; {relative * 100:.1f}% acima da fronteira"
                    if relative is not None and metric["direction"] == "lower"
                    else f"; {relative * 100:.1f}% abaixo da fronteira"
                    if relative is not None
                    else ""
                )
                delta_text = (
                    f"{_report_metric_value(absolute, metric)}{relative_text}"
                )
        analyses.append(
            {
                **metric,
                "values": values,
                "numeric": numeric,
                "target_value": target_value,
                "best_value": best_value,
                "best_systems": best_systems,
                "outcome": outcome,
                "delta_text": delta_text,
            }
        )
    return analyses


def _report_direct_artifact_proof(result: dict[str, Any], metric_key: str) -> str:
    systems = result.get("systems", {})
    iris = systems.get("iris_memory", {}) if isinstance(systems, dict) else {}
    if metric_key == "structural_context":
        raw = iris.get("graph_two_hop", {}).get("raw_output")
        if not isinstance(raw, str):
            return ""
        encoded_lines = [line.encode() for line in raw.splitlines(keepends=True)]
        edge_bytes = sum(
            len(line) for line in encoded_lines if b'"type":"graph_edge"' in line
        )
        provenance_bytes = sum(
            len(line)
            for line in encoded_lines
            if b'"type":"provenance_registry"' in line
        )
        total_bytes = len(raw.encode())
        envelope_bytes = max(0, total_bytes - edge_bytes - provenance_bytes)
        target = result.get("token_efficiency", {}).get(
            "iris_structural_reduction_target_percent"
        )
        target_text = (
            f" A redução para empatar a fronteira é {float(target):.2f}%."
            if isinstance(target, int | float) and not isinstance(target, bool)
            else ""
        )
        return (
            " Decomposição direta do artefato medido: "
            f"{edge_bytes} B em arestas, {provenance_bytes} B no registro de "
            f"proveniência e {envelope_bytes} B em envelope/footer."
            f"{target_text}"
        )
    if metric_key == "exact_context":
        raw = iris.get("exact_retrieval", {}).get("raw_output")
        if not isinstance(raw, str):
            return ""
        try:
            compact = json.dumps(
                json.loads(raw), ensure_ascii=False, separators=(",", ":")
            )
        except (TypeError, ValueError, json.JSONDecodeError):
            return ""
        raw_bytes = len(raw.encode())
        compact_bytes = len(compact.encode())
        compact_proxy = math.ceil(len(compact) / 3.5)
        return (
            " Ablação de serialização sem remover campos: "
            f"{raw_bytes} B → {compact_bytes} B e ~{compact_proxy} proxy; "
            "isso reduz formatação, mas não iguala o contrato de uma linha do OptMem."
        )
    return ""


def _technical_report_document(
    result: dict[str, Any], *, target: str, run_id: str | None
) -> tuple[bytes, str, str]:
    if target not in SYSTEM_LABELS:
        raise ValueError("unknown report target")

    escape = lambda value: html.escape(str(value), quote=True)  # noqa: E731
    canonical_result = json.dumps(
        result,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    result_sha256 = hashlib.sha256(canonical_result).hexdigest()
    source_generated_at = result.get("generated_at", "unknown")
    generated_at = source_generated_at
    stamp = "".join(character for character in str(source_generated_at) if character.isdigit())[:14]
    stamp = stamp or "sem-data"
    filename = f"laudo-tecnico-{target.replace('_', '-')}-{stamp}.html"

    readiness = result.get("independent_readiness", {})
    decision = readiness.get("decision", {})
    qualification = readiness.get("qualification", {})
    gates = readiness.get("gates", {})
    gate_labels = readiness.get("gate_labels", INDEPENDENT_GATE_LABELS)
    protocol = result.get("measurement_protocol", {})
    provenance = result.get("provenance", {})
    target_qualification = qualification.get(target, {})
    analyses = _report_metric_analysis(result, target)

    outcome_labels = {
        "frontier": "VENCE",
        "tie": "EMPATE",
        "measured": "PERDE",
        "unsupported": "N/D",
        "ineligible": "INELEGÍVEL",
        "diagnostic": "DIAGNÓSTICO",
    }
    metric_rows: list[str] = []
    for analysis in analyses:
        values = "<br>".join(
            f"<span>{escape(SYSTEM_LABELS[system])}: "
            f"{escape(_report_metric_value(analysis['values'].get(system), analysis))}</span>"
            for system in SYSTEM_LABELS
        )
        best = (
            ", ".join(SYSTEM_LABELS[system] for system in analysis["best_systems"])
            if analysis["best_systems"]
            else "—"
        )
        metric_rows.append(
            "<tr>"
            f"<th>{escape(analysis['label'])}</th>"
            f"<td class=values>{values}</td>"
            f"<td>{escape(outcome_labels[analysis['outcome']])}</td>"
            f"<td>{escape(best)}</td>"
            f"<td>{escape(analysis['delta_text'])}</td>"
            f"<td>{escape(analysis['comparability'])}</td>"
            "</tr>"
        )

    gate_rows: list[str] = []
    for gate, label in gate_labels.items():
        cells = "".join(
            f"<td class={'pass' if gates.get(system, {}).get(gate) is True else 'fail'}>"
            f"{'PASSA' if gates.get(system, {}).get(gate) is True else 'FALHA'}</td>"
            for system in SYSTEM_LABELS
        )
        gate_rows.append(f"<tr><th>{escape(label)}</th>{cells}</tr>")

    tradeoff_rows: list[str] = []
    if target == "iris_memory":
        for analysis in analyses:
            tradeoff = IRIS_TRADEOFFS.get(analysis["key"])
            if analysis["outcome"] != "measured" or tradeoff is None:
                continue
            best = ", ".join(
                SYSTEM_LABELS[system] for system in analysis["best_systems"]
            )
            cost = (
                f"{_report_metric_value(analysis['target_value'], analysis)}; "
                f"fronteira {best}: {_report_metric_value(analysis['best_value'], analysis)}; "
                f"diferença {analysis['delta_text']}"
            )
            direct_proof = _report_direct_artifact_proof(result, analysis["key"])
            tradeoff_rows.append(
                "<article class=tradeoff>"
                f"<header><span>{escape(analysis['label'])}</span>"
                f"<strong>{escape(cost)}</strong></header>"
                "<dl><div><dt>RETORNO OBSERVÁVEL</dt>"
                f"<dd>{escape(tradeoff['return'])}</dd></div>"
                "<div><dt>PROVA DE ALGORITMO</dt>"
                f"<dd>{escape(tradeoff['proof'] + direct_proof)}</dd></div>"
                "<div><dt>VEREDITO CAUSAL</dt><dd>Capacidade comprovada; "
                "a causalidade custo → benefício ainda não foi provada.</dd></div>"
                "<div><dt>ABLAÇÃO EXIGIDA</dt>"
                f"<dd>{escape(tradeoff['ablation'])}</dd></div></dl>"
                "</article>"
            )
    if not tradeoff_rows:
        tradeoff_rows.append(
            "<p class=empty>Nenhuma perda classificável possui matriz de trade-off "
            "para este alvo.</p>"
        )

    iris_gates = gates.get("iris_memory", {})
    proof_rows = "".join(
        "<tr>"
        f"<th>{escape(proof['id'])} · {escape(proof['title'])}</th>"
        f"<td class={'pass' if iris_gates.get(proof['gate']) is True else 'fail'}>"
        f"{'PASSA' if iris_gates.get(proof['gate']) is True else 'FALHA'}</td>"
        f"<td><code>{escape(proof['invariant'])}</code></td>"
        f"<td><code>{escape(proof['source'])}</code><br><small>{escape(proof['test'])}</small></td>"
        "</tr>"
        for proof in IRIS_ALGORITHM_PROOFS
    )

    priorities: list[tuple[str, str, str, str]] = []
    iris_missing = qualification.get("iris_memory", {}).get("missing", [])
    if "native_structural_extraction" in iris_missing:
        priorities.append(
            (
                "P0",
                "Extração estrutural nativa",
                (
                    "Implementar extrator local mínimo com contrato de nós, arestas, "
                    "localização, confiança e digest; manter Graphify apenas como "
                    "baseline/adaptador."
                ),
                (
                    "IRIS atinge 8/8 gates em corpus congelado e reproduz a consulta "
                    "de dois saltos sem artefato externo."
                ),
            )
        )
    lost_keys = {item["key"] for item in analyses if item["outcome"] == "measured"}
    if lost_keys & {"exact_context", "structural_context"}:
        structural = next(
            (item for item in analyses if item["key"] == "structural_context"),
            None,
        )
        structural_goal = (
            max(0, math.floor(structural["best_value"]) - 1)
            if structural and structural["best_value"] is not None
            else None
        )
        structural_validation = (
            f"Reduzir para ≤{structural_goal} proxy e manter correção, hashes de "
            "evidência e gates de segurança."
            if structural_goal is not None
            else (
                "Reduzir o proxy estrutural sem alterar correção, hashes de "
                "evidência nem gates de segurança."
            )
        )
        priorities.append(
            (
                "P0",
                "Perfis compact/audit com ablação",
                (
                    "Adicionar codificação compacta que preserve digest, fonte, "
                    "confiança, escopo e validade; medir contra o envelope atual."
                ),
                structural_validation,
            )
        )
    if "exact_latency" in lost_keys:
        priorities.append(
            (
                "P1",
                "Decompor o caminho de recuperação exata",
                (
                    "Medir startup da CLI, conexão/verify SQLite, FTS, resolução, "
                    "expansão e JSON; criar fast path exato somente após localizar "
                    "o dominante."
                ),
                "p95 e mediana menores com os mesmos sete repeats, CI95, artefato e gates.",
            )
        )
    if "event_storage" in lost_keys:
        priorities.append(
            (
                "P2",
                "Orçamento físico por responsabilidade",
                (
                    "Instrumentar SQLite dbstat e WAL/checkpoint para atribuir bytes "
                    "a envelope, payload, FTS e índices antes de otimizar."
                ),
                (
                    "Relatório de bytes por componente e redução medida sem remover "
                    "FULL, hash chain, FTS ou redação auditável."
                ),
            )
        )
    priorities.append(
        (
            "P2",
            "Tokens reais por modelo",
            (
                "Manter o proxy determinístico e adicionar tokenizadores congelados "
                "como vistas auxiliares."
            ),
            "Laudo informa proxy e tokens reais sem misturá-los num score universal.",
        )
    )
    priority_rows = "".join(
        f"<tr><td>{escape(priority)}</td><th>{escape(title)}</th>"
        f"<td>{escape(action)}</td><td>{escape(validation)}</td></tr>"
        for priority, title, action, validation in priorities
    )

    provenance_rows = []
    for system in SYSTEM_LABELS:
        identity = provenance.get(system, {})
        secondary_identity = identity.get(
            "tree_hash", identity.get("status_sha256", "N/D")
        )
        dirty = identity.get("dirty", identity.get("tracked_dirty", "N/D"))
        provenance_rows.append(
            "<tr>"
            f"<th>{escape(SYSTEM_LABELS[system])}</th>"
            f"<td><code>{escape(identity.get('commit', 'N/D'))}</code></td>"
            f"<td><code>{escape(secondary_identity)}</code></td>"
            f"<td>{escape(dirty)}</td>"
            "</tr>"
        )

    evidence_json = html.escape(
        json.dumps(
            result, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
        ),
        quote=False,
    )
    target_label = SYSTEM_LABELS[target]
    headline = decision.get("headline", "Sem decisão geral")
    detail = decision.get("detail", "—")
    protocol_label = (
        "elegível" if protocol.get("conclusion_eligible") is True else "inelegível"
    )
    template = Template(
        (ASSET_ROOT / "report_template.html").read_text(encoding="utf-8")
    )
    report = template.substitute(
        target_label=escape(target_label),
        run_id=escape(run_id or "N/D"),
        source_generated_at=escape(source_generated_at),
        generated_at=escape(generated_at),
        result_sha256=escape(result_sha256),
        headline=escape(headline),
        detail=escape(detail),
        target_passed=escape(target_qualification.get("passed", 0)),
        target_required=escape(
            target_qualification.get("required", len(gate_labels))
        ),
        protocol_label=protocol_label,
        system_headers="".join(
            f"<th>{escape(label)}</th>" for label in SYSTEM_LABELS.values()
        ),
        gate_rows="".join(gate_rows),
        metric_rows="".join(metric_rows),
        tradeoff_rows="".join(tradeoff_rows),
        proof_rows=proof_rows,
        priority_rows=priority_rows,
        provenance_rows="".join(provenance_rows),
        context_estimator=escape(
            provenance.get("context_measurement", {}).get("estimator", "N/D")
        ),
        evidence_json=evidence_json,
    )
    return report.encode(), filename, result_sha256


class DashboardRuntime:
    def __init__(self, *, optmem_repo: Path, graphify_bin: Path) -> None:
        self.optmem_repo = optmem_repo
        self.graphify_bin = graphify_bin
        self.server_started_at = _utc_now()
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue[dict[str, Any]]] = set()
        self._sequence = 0
        self._state: dict[str, Any] = {
            "status": "idle",
            "run_id": None,
            "started_at": None,
            "phase": None,
            "systems": {},
            "series": [],
            "point_total": STRESS_PROFILE["samples"],
            "progress": None,
            "provisional": None,
            "last_seq": 0,
            "result": None,
            "error": None,
            "defaults": {"profile": "stress", **STRESS_PROFILE},
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._state))

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        # The bounded protocol emits at most a few thousand local events.  An
        # unbounded channel is preferable here to silently deleting a measured
        # point or terminal state for a temporarily slow browser.
        channel: queue.Queue[dict[str, Any]] = queue.Queue()
        with self._lock:
            self._subscribers.add(channel)
            snapshot = json.loads(json.dumps(self._state))
        channel.put_nowait(
            {
                "kind": "snapshot",
                "state": snapshot,
                "timestamp": _utc_now(),
                "run_id": snapshot.get("run_id"),
                "seq": snapshot.get("last_seq", 0),
            }
        )
        return channel

    def unsubscribe(self, channel: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers.discard(channel)

    def publish(self, event: dict[str, Any]) -> None:
        with self._lock:
            self._sequence += 1
            enriched = {
                "timestamp": _utc_now(),
                "run_id": self._state.get("run_id"),
                "seq": self._sequence,
                **event,
            }
            self._state["last_seq"] = self._sequence
            kind = event.get("kind")
            if kind == "phase":
                self._state["phase"] = {
                    "system": event["system"],
                    "status": event["status"],
                }
            elif kind == "system":
                self._state["systems"][event["system"]] = event["data"]
            elif kind in {"progress", "observation"}:
                self._state["progress"] = {
                    key: event.get(key)
                    for key in (
                        "point_index",
                        "point_total",
                        "events",
                        "graph_nodes",
                        "system",
                        "stage",
                        "stage_label",
                        "completed",
                        "total",
                        "determinate",
                    )
                }
                if kind == "observation" and isinstance(event.get("sample"), dict):
                    self._state["provisional"] = event["sample"]
            elif kind == "sample":
                sample_index = event["index"]
                series = self._state["series"]
                if sample_index == len(series) + 1:
                    series.append(event["sample"])
                elif 1 <= sample_index <= len(series):
                    series[sample_index - 1] = event["sample"]
                self._state["point_total"] = event["total"]
                self._state["provisional"] = None
            elif kind == "complete":
                self._state.update(
                    status="complete",
                    phase=None,
                    progress=None,
                    provisional=None,
                    point_total=len(event["result"].get("benchmark_series", ())),
                    result=event["result"],
                    error=None,
                )
            elif kind in {"error", "timed_out"}:
                self._state.update(
                    status=kind,
                    phase=None,
                    progress=None,
                    provisional=None,
                    error=event["message"],
                )
            subscribers = tuple(self._subscribers)

        for channel in subscribers:
            channel.put_nowait(enriched)

    def start(self, raw_config: dict[str, Any]) -> str:
        config = _validate_config(raw_config)
        preflight = _resource_snapshot()
        if config["profile"] == "stress":
            if preflight["temporary_disk_free_bytes"] < 2 * 1024**3:
                raise ValueError("stress profile requires at least 2 GiB of free disk")
            available_memory = preflight["available_memory_bytes"]
            if available_memory is not None and available_memory < 1024**3:
                raise ValueError("stress profile requires at least 1 GiB of available RAM")
        with self._lock:
            if self._state["status"] == "running":
                raise RuntimeError("a benchmark run is already active")
            run_id = uuid.uuid4().hex
            self._state = {
                **self._state,
                "status": "running",
                "run_id": run_id,
                "started_at": _utc_now(),
                "phase": None,
                "systems": {},
                "series": [],
                "point_total": len(_workload_plan(config)),
                "progress": None,
                "provisional": None,
                "result": None,
                "error": None,
                "config": config,
                "preflight": preflight,
            }

        self.publish(
            {
                "kind": "started",
                "config": config,
                "message": "Benchmark independente iniciado",
            }
        )
        thread = threading.Thread(
            target=self._execute,
            kwargs={"run_id": run_id, "config": config},
            name=f"iris-dashboard-{run_id[:8]}",
            daemon=True,
        )
        thread.start()
        return run_id

    def _execute(self, *, run_id: str, config: dict[str, Any]) -> None:
        try:
            result = _run_comparison(
                config=config,
                optmem_repo=self.optmem_repo,
                graphify_bin=self.graphify_bin,
                publish=self.publish,
            )
        except TimeoutError as exc:  # pragma: no cover - exercised through HTTP/E2E
            self.publish({"kind": "timed_out", "message": str(exc)})
            return
        except Exception as exc:  # pragma: no cover - exercised through HTTP/E2E
            traceback.print_exc()
            self.publish(
                {
                    "kind": "error",
                    "message": f"{type(exc).__name__}: {exc}",
                }
            )
            return
        with self._lock:
            if self._state.get("run_id") != run_id:
                return
        self.publish({"kind": "complete", "result": result})


def _handler(runtime: DashboardRuntime) -> type[BaseHTTPRequestHandler]:
    class DashboardHandler(BaseHTTPRequestHandler):
        server_version = "IrisBenchmarkDashboard/1"
        protocol_version = "HTTP/1.1"

        def _headers(
            self,
            *,
            content_type: str,
            length: int | None = None,
            content_security_policy: str | None = None,
        ) -> None:
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                content_security_policy
                or "default-src 'self'; script-src 'self'; style-src 'self'; "
                "connect-src 'self'; img-src 'self' data:; object-src 'none'; "
                "base-uri 'none'; frame-ancestors 'none'",
            )
            if length is not None:
                self.send_header("Content-Length", str(length))

        def _json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
            self.send_response(status)
            self._headers(content_type="application/json; charset=utf-8", length=len(body))
            self.end_headers()
            self.wfile.write(body)

        def _static(self, name: str, content_type: str) -> None:
            path = ASSET_ROOT / name
            try:
                body = path.read_bytes()
            except OSError:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self.send_response(HTTPStatus.OK)
            self._headers(content_type=content_type, length=len(body))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path
            if path == "/":
                self._static("index.html", "text/html; charset=utf-8")
            elif path == "/app.js":
                self._static("app.js", "text/javascript; charset=utf-8")
            elif path == "/styles.css":
                self._static("styles.css", "text/css; charset=utf-8")
            elif path == "/cinematic.css":
                self._static("cinematic.css", "text/css; charset=utf-8")
            elif path == "/api/state":
                self._json(HTTPStatus.OK, runtime.snapshot())
            elif path == "/api/report":
                self._report()
            elif path == "/api/events":
                self._events()
            elif path == "/api/health":
                self._json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "server_pid": os.getpid(),
                        "server_started_at": runtime.server_started_at,
                        "run_status": runtime.snapshot()["status"],
                    },
                )
            else:
                self.send_error(HTTPStatus.NOT_FOUND)

        def _report(self) -> None:
            snapshot = runtime.snapshot()
            if snapshot.get("status") != "complete" or not isinstance(
                snapshot.get("result"), dict
            ):
                self._json(
                    HTTPStatus.CONFLICT,
                    {"error": "a completed benchmark result is required"},
                )
                return
            query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
            targets = query.get("target", ["iris_memory"])
            if len(targets) != 1 or targets[0] not in SYSTEM_LABELS:
                self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid target"})
                return
            try:
                body, filename, result_sha256 = _technical_report_document(
                    snapshot["result"],
                    target=targets[0],
                    run_id=snapshot.get("run_id"),
                )
            except (TypeError, ValueError) as exc:
                self._json(
                    HTTPStatus.UNPROCESSABLE_ENTITY,
                    {"error": f"report evidence is invalid: {exc}"},
                )
                return
            if len(body) > MAX_REPORT_BYTES:
                self._json(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    {"error": "report exceeds the local document size limit"},
                )
                return
            report_sha256 = hashlib.sha256(body).hexdigest()
            self.send_response(HTTPStatus.OK)
            self._headers(
                content_type="text/html; charset=utf-8",
                length=len(body),
                content_security_policy=(
                    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
                    "object-src 'none'; base-uri 'none'; form-action 'none'; "
                    "frame-ancestors 'none'"
                ),
            )
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("ETag", f'"{report_sha256}"')
            self.send_header("X-IRIS-Result-SHA256", result_sha256)
            self.end_headers()
            self.wfile.write(body)

        def _events(self) -> None:
            self.send_response(HTTPStatus.OK)
            self._headers(content_type="text/event-stream; charset=utf-8")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            channel = runtime.subscribe()
            try:
                while True:
                    try:
                        event = channel.get(timeout=5)
                        data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                        sequence = event.get("seq", "")
                        packet = f"id: {sequence}\ndata: {data}\n\n".encode()
                    except queue.Empty:
                        packet = b": heartbeat\n\n"
                    self.wfile.write(packet)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                runtime.unsubscribe(channel)

        def do_POST(self) -> None:  # noqa: N802
            if urlsplit(self.path).path != "/api/run":
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            origin = self.headers.get("Origin")
            port = self.server.server_address[1]
            allowed_origins = {
                f"http://127.0.0.1:{port}",
                f"http://localhost:{port}",
                f"http://[::1]:{port}",
            }
            if origin is not None and origin.rstrip("/") not in allowed_origins:
                self._json(
                    HTTPStatus.FORBIDDEN,
                    {"error": "cross-origin benchmark runs are forbidden"},
                )
                return
            content_type = self.headers.get("Content-Type", "")
            if content_type.partition(";")[0].strip().casefold() != "application/json":
                self._json(
                    HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                    {"error": "Content-Type must be application/json"},
                )
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                size = -1
            if size < 0 or size > MAX_REQUEST_BYTES:
                self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "invalid body"})
                return
            try:
                payload = json.loads(self.rfile.read(size) or b"{}")
                if not isinstance(payload, dict):
                    raise ValueError("request body must be an object")
                run_id = runtime.start(payload)
            except json.JSONDecodeError:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON"})
                return
            except ValueError as exc:
                self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc)})
                return
            except RuntimeError as exc:
                self._json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return
            self._json(HTTPStatus.ACCEPTED, {"run_id": run_id})

        def log_message(self, format_: str, *args: Any) -> None:
            if urlsplit(self.path).path not in {"/api/events", "/api/state"}:
                super().log_message(format_, *args)

    return DashboardHandler


class DashboardHTTPServer(ThreadingHTTPServer):
    """Do not let long-lived SSE connections block a clean local shutdown."""

    daemon_threads = True
    allow_reuse_address = True


def _default_graphify_bin() -> Path | None:
    configured = os.environ.get("IRIS_GRAPHIFY_BIN")
    candidates = [
        Path(configured).expanduser() if configured else None,
        (
            Path.home()
            / ".graphify"
            / "repos"
            / "Graphify-Labs"
            / "graphify"
            / ".venv"
            / "bin"
            / "graphify"
        ),
    ]
    frozen = next((path for path in candidates if path and path.is_file()), None)
    if frozen is not None:
        return frozen
    resolved = shutil.which("graphify")
    return Path(resolved) if resolved else None


def _default_optmem_repo() -> Path | None:
    configured = os.environ.get("IRIS_OPTMEM_REPO")
    candidates = [
        Path(configured).expanduser() if configured else None,
        Path.home() / ".graphify" / "repos" / "VictorTaelin" / "OptMem",
    ]
    return next((path for path in candidates if path and (path / "memo").is_file()), None)


def _read_running_pid(pid_path: Path) -> int | None:
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    proc_cmdline = Path(f"/proc/{pid}/cmdline")
    # Check the trusted identity source before probing the PID.  In particular,
    # os.kill(pid, 0) is not a portable existence check on Windows.
    if not proc_cmdline.exists():
        return None
    try:
        os.kill(pid, 0)
    except (OSError, ProcessLookupError):
        return None
    # A reused PID must never authorize SIGTERM against an unrelated process.
    # Without a trusted process-identity source, daemon control fails closed.
    try:
        command = proc_cmdline.read_bytes().replace(b"\0", b" ")
    except OSError:
        return None
    if b"dashboard_server.py" not in command:
        return None
    return pid


def _health_payload(host: str, port: int) -> dict[str, Any] | None:
    connect_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    try:
        with socket.create_connection((connect_host, port), timeout=0.25) as connection:
            connection.sendall(
                b"GET /api/health HTTP/1.0\r\nHost: localhost\r\n\r\n"
            )
            response = connection.makefile("rb")
            status_line = response.readline(4_096)
            if b" 200 " not in status_line:
                return None
            content_length: int | None = None
            while True:
                header = response.readline(8_192)
                if header in {b"\r\n", b"\n", b""}:
                    break
                name, separator, value = header.partition(b":")
                if separator and name.strip().lower() == b"content-length":
                    content_length = int(value.strip())
            body = response.read(content_length) if content_length is not None else response.read()
            payload = json.loads(body)
            return payload if isinstance(payload, dict) else None
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def _health_available(host: str, port: int) -> bool:
    return _health_payload(host, port) is not None


def _health_matches_pid(host: str, port: int, pid: int) -> bool:
    payload = _health_payload(host, port)
    server_pid = payload.get("server_pid") if payload is not None else None
    return (
        payload is not None
        and payload.get("status") == "ok"
        and isinstance(server_pid, int)
        and not isinstance(server_pid, bool)
        and server_pid == pid
    )


def _process_identity_available() -> bool:
    """Return whether daemon lifecycle can prove PID ownership safely."""

    return Path(f"/proc/{os.getpid()}/cmdline").is_file()


def _launch_daemon(args: argparse.Namespace) -> int:
    if not _process_identity_available():
        print(
            "Modo --daemon indisponível sem identidade de processo via /proc; "
            "execute em primeiro plano.",
            file=sys.stderr,
        )
        return 2
    running = _read_running_pid(args.pid_file)
    url = f"http://{args.host}:{args.port}"
    if running is not None:
        if _health_matches_pid(args.host, args.port, running):
            print(f"Dashboard já está ativo (PID {running}): {url}")
            if args.open:
                webbrowser.open(url)
            return 0
        print(
            "Recusado: o PID registrado não corresponde ao servidor dessa porta; "
            "o pid-file foi preservado.",
            file=sys.stderr,
        )
        return 1
    if _health_available(args.host, args.port):
        print(
            "Recusado: a porta já responde por outro servidor; o pid-file não foi alterado.",
            file=sys.stderr,
        )
        return 1

    args.pid_file.parent.mkdir(parents=True, exist_ok=True)
    args.log_file.parent.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--host",
        args.host,
        "--port",
        str(args.port),
        "--optmem-repo",
        str(args.optmem_repo.resolve()),
        "--graphify-bin",
        str(args.graphify_bin.resolve()),
        "--pid-file",
        str(args.pid_file.resolve()),
    ]
    with args.log_file.open("ab") as log:
        process = subprocess.Popen(  # noqa: S603
            command,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    args.pid_file.write_text(f"{process.pid}\n", encoding="utf-8")
    for _ in range(50):
        if process.poll() is not None:
            break
        if _health_matches_pid(args.host, args.port, process.pid):
            print(f"Dashboard ativo em segundo plano (PID {process.pid}): {url}")
            print(f"Log: {args.log_file}")
            if args.open:
                webbrowser.open(url)
            return 0
        time.sleep(0.1)
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
    args.pid_file.unlink(missing_ok=True)
    print(f"Falha ao iniciar o dashboard. Consulte {args.log_file}", file=sys.stderr)
    return 1


def _stop_daemon(pid_path: Path, *, host: str, port: int) -> int:
    pid = _read_running_pid(pid_path)
    if pid is None:
        pid_path.unlink(missing_ok=True)
        print("Dashboard já está parado.")
        return 0
    if not _health_matches_pid(host, port, pid):
        print(
            "Recusado: o PID registrado não corresponde ao servidor dessa porta; "
            "nenhum processo foi encerrado e o pid-file foi preservado.",
            file=sys.stderr,
        )
        return 1
    os.kill(pid, signal.SIGTERM)
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except OSError:
            break
        time.sleep(0.1)
    pid_path.unlink(missing_ok=True)
    print(f"Dashboard encerrado (PID {pid}).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--optmem-repo", type=Path, default=_default_optmem_repo())
    parser.add_argument("--graphify-bin", type=Path, default=_default_graphify_bin())
    parser.add_argument("--open", action="store_true", help="open the dashboard in a browser")
    control = parser.add_mutually_exclusive_group()
    control.add_argument("--daemon", action="store_true", help="run in the background")
    control.add_argument("--stop", action="store_true", help="stop the background server")
    control.add_argument("--status", action="store_true", help="show background server status")
    parser.add_argument("--pid-file", type=Path, default=DEFAULT_PID_PATH)
    parser.add_argument("--log-file", type=Path, default=DEFAULT_LOG_PATH)
    args = parser.parse_args()

    if args.stop:
        return _stop_daemon(args.pid_file, host=args.host, port=args.port)
    if args.status:
        pid = _read_running_pid(args.pid_file)
        if pid is not None and _health_matches_pid(args.host, args.port, pid):
            print(f"Dashboard ativo (PID {pid}): http://{args.host}:{args.port}")
            return 0
        print("Dashboard parado.")
        return 1
    if args.optmem_repo is None or not (args.optmem_repo / "memo").is_file():
        parser.error("OptMem not found; pass --optmem-repo or set IRIS_OPTMEM_REPO")
    if args.graphify_bin is None or not args.graphify_bin.is_file():
        parser.error("Graphify executable not found; pass --graphify-bin")
    if not 0 <= args.port <= 65_535:
        parser.error("--port must be between 0 and 65535")
    if args.daemon:
        return _launch_daemon(args)

    runtime = DashboardRuntime(
        optmem_repo=args.optmem_repo.resolve(),
        graphify_bin=args.graphify_bin.resolve(),
    )
    server = DashboardHTTPServer((args.host, args.port), _handler(runtime))
    actual_port = server.server_address[1]
    url = f"http://{args.host}:{actual_port}"
    print(f"Iris benchmark dashboard: {url}", flush=True)
    args.pid_file.parent.mkdir(parents=True, exist_ok=True)
    args.pid_file.write_text(f"{os.getpid()}\n", encoding="utf-8")
    if args.open:
        threading.Timer(0.4, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard encerrado.")
    finally:
        server.server_close()
        if _read_running_pid(args.pid_file) == os.getpid():
            args.pid_file.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
