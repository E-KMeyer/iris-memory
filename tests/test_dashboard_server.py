from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest


def _load_dashboard() -> ModuleType:
    source = Path(__file__).parents[1] / "benchmarks" / "dashboard_server.py"
    spec = importlib.util.spec_from_file_location("test_dashboard_module", source)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


DASHBOARD = _load_dashboard()


def _system_results() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    iris = {
        "event_ingest": {
            "items": 100,
            "items_per_second": 40000.0,
            "query_ready_after_ingest": True,
        },
        "exact_retrieval": {
            "correct": True,
            "median_ms": 4.2,
            "estimated_context_tokens": 24,
        },
        "temporal_retrieval": {
            "historical_correct": True,
            "current_correct": True,
        },
        "scope_isolation": {"cross_scope_leak": False},
        "graph_two_hop": {
            "correct": True,
            "median_ms": 8.0,
            "estimated_context_tokens": 180,
        },
        "bounded_context": {"supported": True},
        "audited_redaction": {
            "payload_absent_from_retrieval": True,
            "chain_valid": True,
        },
        "storage": {
            "bytes": 30000,
            "event_ledger_bytes_per_event": 300.0,
        },
    }
    optmem = {
        "event_ingest": {
            "items_per_second": 150000.0,
            "query_ready_after_ingest": True,
        },
        "exact_retrieval": {
            "correct": True,
            "median_ms": 3.1,
            "estimated_context_tokens": 17,
        },
        "bounded_context": {"supported": True},
        "storage": {
            "bytes": 12000,
            "bytes_per_event_without_completed_summaries": 120.0,
        },
    }
    graphify = {
        "graph_two_hop": {
            "correct": True,
            "median_ms": 31.0,
            "estimated_context_tokens": 118,
        },
        "bounded_context": {"supported": True},
        "storage": {"graph_json_bytes": 9000},
    }
    return iris, optmem, graphify


def test_validate_config_applies_defaults_and_bounds() -> None:
    assert DASHBOARD._validate_config({}) == {
        "events": 1000,
        "graph_nodes": 1000,
        "repeats": 7,
        "samples": 5,
    }
    assert DASHBOARD._validate_config(
        {"events": 100, "graph_nodes": 200, "repeats": 3, "samples": 4}
    ) == {"events": 100, "graph_nodes": 200, "repeats": 3, "samples": 4}

    with pytest.raises(ValueError, match="events must be between"):
        DASHBOARD._validate_config({"events": 9})
    with pytest.raises(ValueError, match="repeats must be an integer"):
        DASHBOARD._validate_config({"repeats": True})


def test_sweep_values_are_real_unique_points_with_exact_boundaries() -> None:
    values = DASHBOARD._sweep_values(1000, minimum=10, samples=5)

    assert values == [10, 32, 100, 316, 1000]
    assert values == sorted(set(values))
    assert DASHBOARD._sweep_values(10, minimum=10, samples=5) == [10]


def test_independent_qualification_does_not_hide_native_extraction_gap() -> None:
    iris, optmem, graphify = _system_results()
    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        config={"events": 100, "graph_nodes": 100, "repeats": 3},
        elapsed_seconds=1.25,
    )

    readiness = result["independent_readiness"]
    assert readiness["gates"]["iris_memory"]["native_structural_extraction"] is False
    assert readiness["qualification"]["iris_memory"]["passed"] == 7
    assert readiness["qualification"]["iris_memory"]["qualified"] is False
    assert readiness["qualification"]["optmem"]["passed"] == 3
    assert readiness["qualification"]["graphify"]["passed"] == 3
    assert readiness["decision"]["winner"] is None
    assert readiness["decision"]["status"] == "gap"


def test_result_exposes_token_target_and_unsupported_values_as_null() -> None:
    iris, optmem, graphify = _system_results()
    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        config={"events": 100, "graph_nodes": 100, "repeats": 3},
        elapsed_seconds=1.25,
    )

    tokens = result["token_efficiency"]
    assert tokens["iris_structural_gap_tokens"] == 62
    assert tokens["iris_structural_reduction_target_percent"] == pytest.approx(
        34.444444
    )
    assert tokens["exact_event"]["graphify"] is None
    assert result["resource_views"]["graph_latency_ms"]["optmem"] is None
    assert result["resource_views"]["event_storage_bytes_per_item"]["graphify"] is None
