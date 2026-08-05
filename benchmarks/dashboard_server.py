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
import importlib.util
import json
import math
import os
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
from types import ModuleType
from typing import Any
from urllib.parse import urlsplit

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ASSET_ROOT = Path(__file__).resolve().parent / "dashboard"
RUNTIME_ROOT = PROJECT_ROOT / "benchmark-results"
DEFAULT_PID_PATH = RUNTIME_ROOT / "dashboard.pid"
DEFAULT_LOG_PATH = RUNTIME_ROOT / "dashboard.log"
MAX_REQUEST_BYTES = 16_384
MIN_QUERY_REPEATS_FOR_CONCLUSION = 3
SOURCE_AUDIT_PATH = PROJECT_ROOT / "docs" / "SOURCE_AUDIT.md"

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
        *(ASSET_ROOT / name for name in ("index.html", "app.js", "styles.css", "cinematic.css")),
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


def _validate_config(raw: dict[str, Any]) -> dict[str, int]:
    constraints = {
        "events": (10, 100_000, 1_000),
        "graph_nodes": (3, 100_000, None),
        "repeats": (1, 30, 7),
        "samples": (3, 8, 5),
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
    return validated


def _sweep_values(maximum: int, *, minimum: int, samples: int) -> list[int]:
    """Return unique logarithmic load points ending exactly at ``maximum``."""
    if maximum <= minimum:
        return [maximum]
    ratio = (maximum / minimum) ** (1 / (samples - 1))
    values = [round(minimum * ratio**index) for index in range(samples)]
    values[0] = minimum
    values[-1] = maximum
    return list(dict.fromkeys(values))


def _paired_sweep(config: dict[str, int]) -> list[tuple[int, int]]:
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
    *, config: dict[str, int], provenance: dict[str, Any]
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
    config: dict[str, int],
    elapsed_seconds: float,
    series: list[dict[str, Any]] | None = None,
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
            "CPU, peak RAM, energy and model/API cost are not yet measured.",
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
    *, series: list[dict[str, Any]] | None, config: dict[str, int]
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
    expected_points = _paired_sweep(config)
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
            expected_events, expected_graph_nodes = expected_points[point_index - 1]
            if point.get("events") != expected_events:
                errors.append(f"{prefix}.events")
            if point.get("graph_nodes") != expected_graph_nodes:
                errors.append(f"{prefix}.graph_nodes")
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
        "validated_points": len(series),
    }


def _series_point(
    *,
    iris: dict[str, Any],
    optmem: dict[str, Any],
    graphify: dict[str, Any],
    events: int,
    graph_nodes: int,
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


Publish = Callable[[dict[str, Any]], None]


def _log(publish: Publish, message: str, *, level: str = "info") -> None:
    publish({"kind": "log", "level": level, "message": message})


def _run_comparison(
    *,
    config: dict[str, int],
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
    sweep = _paired_sweep(config)
    point_count = len(sweep)
    series: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="iris-dashboard-") as temporary:
        root = Path(temporary)
        _log(
            publish,
            f"Varredura real com {point_count} pontos até "
            f"{config['events']:,} eventos e {config['graph_nodes']:,} nós",
        )
        for index, (event_count, graph_count) in enumerate(
            sweep, start=1
        ):
            graph_path = root / f"synthetic-graph-{index}.json"
            BASELINE._make_graph(graph_path, graph_count)
            _log(
                publish,
                f"[PONTO {index}/{point_count}] {event_count:,} eventos · "
                f"{graph_count:,} nós",
                level="notice",
            )

            publish(
                {"kind": "phase", "system": "iris_memory", "status": "running"}
            )
            _log(publish, "[INGESTÃO] amostras alternadas em stores novos")
            ingest_samples, _ingest_orders = BASELINE._measure_ingest_trials(
                root / f"ingest-trials-{index}",
                event_count=event_count,
                repeats=max(3, config["repeats"]),
                optmem_repo=optmem_repo,
            )
            _log(publish, "[IRIS] ingestão, verdade temporal e consulta")
            iris = BASELINE._iris_results(
                root / f"iris-{index}",
                graph_path,
                event_count=event_count,
                repeats=config["repeats"],
                ingest_seconds_samples=ingest_samples["iris_memory"],
            )
            publish({"kind": "system", "system": "iris_memory", "data": iris})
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
                root / f"optmem-{index}",
                event_count=event_count,
                repeats=config["repeats"],
                ingest_seconds_samples=ingest_samples["optmem"],
            )
            publish({"kind": "system", "system": "optmem", "data": optmem})
            _log(
                publish,
                "[OPTMEM] ponto medido — "
                f"{optmem['exact_retrieval']['median_ms']:.1f} ms · "
                f"{optmem['exact_retrieval']['estimated_context_tokens']} tokens",
                level="success",
            )

            publish({"kind": "phase", "system": "graphify", "status": "running"})
            _log(publish, "[GRAPHIFY] carga do grafo e travessia em dois saltos")
            graphify = BASELINE._graphify_results(
                graphify_bin,
                graph_path,
                repeats=config["repeats"],
            )
            publish({"kind": "system", "system": "graphify", "data": graphify})
            _log(
                publish,
                "[GRAPHIFY] ponto medido — "
                f"{graphify['graph_two_hop']['median_ms']:.1f} ms · "
                f"{graphify['graph_two_hop']['estimated_context_tokens']} tokens",
                level="success",
            )

            point = _series_point(
                iris=iris,
                optmem=optmem,
                graphify=graphify,
                events=event_count,
                graph_nodes=graph_count,
            )
            series.append(point)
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
    result = _assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=provenance,
        config=config,
        elapsed_seconds=time.perf_counter() - started,
        series=series,
    )
    _log(publish, result["independent_readiness"]["decision"]["headline"], level="notice")
    return result


class DashboardRuntime:
    def __init__(self, *, optmem_repo: Path, graphify_bin: Path) -> None:
        self.optmem_repo = optmem_repo
        self.graphify_bin = graphify_bin
        self.server_started_at = _utc_now()
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue[dict[str, Any]]] = set()
        self._state: dict[str, Any] = {
            "status": "idle",
            "run_id": None,
            "started_at": None,
            "phase": None,
            "systems": {},
            "series": [],
            "point_total": 5,
            "result": None,
            "error": None,
            "defaults": {
                "events": 1_000,
                "graph_nodes": 1_000,
                "repeats": 7,
                "samples": 5,
            },
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._state))

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        channel: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=256)
        with self._lock:
            self._subscribers.add(channel)
            snapshot = json.loads(json.dumps(self._state))
        channel.put_nowait({"kind": "snapshot", "state": snapshot, "timestamp": _utc_now()})
        return channel

    def unsubscribe(self, channel: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers.discard(channel)

    def publish(self, event: dict[str, Any]) -> None:
        with self._lock:
            enriched = {
                "timestamp": _utc_now(),
                "run_id": self._state.get("run_id"),
                **event,
            }
            kind = event.get("kind")
            if kind == "phase":
                self._state["phase"] = {
                    "system": event["system"],
                    "status": event["status"],
                }
            elif kind == "system":
                self._state["systems"][event["system"]] = event["data"]
            elif kind == "sample":
                self._state["series"].append(event["sample"])
                self._state["point_total"] = event["total"]
            elif kind == "complete":
                self._state.update(
                    status="complete",
                    phase=None,
                    point_total=len(event["result"].get("benchmark_series", ())),
                    result=event["result"],
                    error=None,
                )
            elif kind == "error":
                self._state.update(status="error", phase=None, error=event["message"])
            subscribers = tuple(self._subscribers)

        for channel in subscribers:
            try:
                channel.put_nowait(enriched)
            except queue.Full:
                try:
                    channel.get_nowait()
                    channel.put_nowait(enriched)
                except (queue.Empty, queue.Full):
                    pass

    def start(self, raw_config: dict[str, Any]) -> str:
        config = _validate_config(raw_config)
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
                "point_total": config["samples"],
                "result": None,
                "error": None,
                "config": config,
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

    def _execute(self, *, run_id: str, config: dict[str, int]) -> None:
        try:
            result = _run_comparison(
                config=config,
                optmem_repo=self.optmem_repo,
                graphify_bin=self.graphify_bin,
                publish=self.publish,
            )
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

        def _headers(self, *, content_type: str, length: int | None = None) -> None:
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; "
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

        def _events(self) -> None:
            self.send_response(HTTPStatus.OK)
            self._headers(content_type="text/event-stream; charset=utf-8")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            channel = runtime.subscribe()
            try:
                while True:
                    try:
                        event = channel.get(timeout=15)
                        data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                        packet = f"data: {data}\n\n".encode()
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
