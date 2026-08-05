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
            "persisted_items": 100,
            "items_per_second": 40000.0,
            "durable_ack": True,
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
        "bounded_context": {
            "supported": True,
            "within_budget": True,
            "correct": True,
        },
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
            "items": 100,
            "persisted_items": 100,
            "items_per_second": 150000.0,
            "durable_ack": True,
            "query_ready_after_ingest": True,
        },
        "exact_retrieval": {
            "correct": True,
            "median_ms": 3.1,
            "estimated_context_tokens": 17,
        },
        "bounded_context": {
            "supported": True,
            "within_budget": True,
            "correct": True,
        },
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
        "bounded_context": {
            "supported": True,
            "within_budget": True,
            "correct": True,
        },
        "storage": {"graph_json_bytes": 9000},
    }
    return iris, optmem, graphify


def _provenance(*, reproducible: bool = True) -> dict[str, Any]:
    return {
        "iris_memory": {
            "commit": "iris-commit",
            "commit_reproduces_executed_source": reproducible,
        },
        "optmem": {
            "commit": "optmem-commit",
            "tree_hash": "optmem-tree",
            "tracked_dirty": False,
            "memo_sha256": "optmem-memo",
        },
        "graphify": {
            "commit": "graphify-commit",
            "tree_hash": "graphify-tree",
            "dirty": False,
            "wrapper_sha256": "graphify-wrapper",
            "runtime_package_sha256": "graphify-package",
            "runtime_environment_sha256": "graphify-environment",
        },
        "frozen_source_audit": {
            "repository_path": "docs/SOURCE_AUDIT.md",
            "sha256": "source-audit",
            "executed_in_benchmark": False,
        },
    }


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


def test_dashboard_handler_uses_http11_for_persistent_event_streams() -> None:
    runtime = DASHBOARD.DashboardRuntime(
        optmem_repo=Path("/tmp/optmem"), graphify_bin=Path("/tmp/graphify")
    )

    handler = DASHBOARD._handler(runtime)

    assert handler.protocol_version == "HTTP/1.1"


def test_runtime_preserves_actual_collapsed_point_total() -> None:
    runtime = DASHBOARD.DashboardRuntime(
        optmem_repo=Path("/tmp/optmem"), graphify_bin=Path("/tmp/graphify")
    )

    runtime.publish(
        {
            "kind": "sample",
            "index": 1,
            "total": 1,
            "sample": {"events": 10, "graph_nodes": 3},
        }
    )

    assert runtime.snapshot()["point_total"] == 1


def test_dashboard_provenance_fails_closed_when_git_changes_during_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    git_start = {
        "commit": "start",
        "dirty": False,
        "dirty_entry_count": 0,
        "status_sha256": "clean",
        "commit_reproduces_executed_source": True,
    }
    git_end = {**git_start, "commit": "end"}
    source_start = {
        "git": git_start,
        "runtime_source_manifest_sha256": "runtime",
        "frozen_source_audit_sha256": "audit",
    }
    source_end = {
        "git": git_end,
        "runtime_source_manifest_sha256": "runtime",
        "frozen_source_audit_sha256": "audit",
    }
    monkeypatch.setattr(
        DASHBOARD.BASELINE,
        "_artifact_provenance",
        lambda **_kwargs: {
            "iris_memory": {"commit_reproduces_executed_source": True}
        },
    )
    monkeypatch.setattr(DASHBOARD, "_dashboard_source_snapshot", lambda: source_end)
    monkeypatch.setattr(
        DASHBOARD, "LOADED_RUNTIME_SOURCE_MANIFEST_SHA256", "runtime"
    )

    provenance = DASHBOARD._dashboard_provenance(
        optmem={
            "commit": "commit",
            "tree_hash": "tree",
            "tracked_dirty": False,
            "memo_sha256": "memo",
            "allowed_untracked_count": 0,
            "allowed_untracked_status_sha256": "empty",
        },
        graphify={
            "commit": "commit",
            "tree_hash": "tree",
            "dirty": False,
            "runtime_package_sha256": "package",
            "runtime_environment": {"python": "test"},
            "runtime_environment_sha256": "environment",
            "version": "test",
        },
        graphify_bin=Path("graphify"),
        source_start=source_start,
    )

    iris = provenance["iris_memory"]
    assert iris["commit_reproduces_executed_source"] is False
    assert iris["dashboard_execution_identity"]["git_unchanged_during_run"] is False
    assert provenance["frozen_source_audit"]["sha256"] == "audit"


def test_independent_qualification_does_not_hide_native_extraction_gap() -> None:
    iris, optmem, graphify = _system_results()
    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=_provenance(),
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
    assert result["schema"] == "iris-independent-dashboard-v2"
    assert result["measurement_protocol"]["conclusion_eligible"] is True


def test_event_ingest_gate_rejects_partial_persistence() -> None:
    iris, optmem, graphify = _system_results()
    iris["event_ingest"]["persisted_items"] = 99

    gates = DASHBOARD._independent_gates(iris, optmem, graphify)

    assert gates["iris_memory"]["event_ingest"] is False


@pytest.mark.parametrize(
    "missing_field",
    ["items", "persisted_items", "durable_ack", "query_ready_after_ingest"],
)
def test_event_ingest_gate_fails_closed_without_required_evidence(
    missing_field: str,
) -> None:
    iris, optmem, graphify = _system_results()
    iris["event_ingest"].pop(missing_field)

    gates = DASHBOARD._independent_gates(iris, optmem, graphify)

    assert gates["iris_memory"]["event_ingest"] is False


def test_bounded_context_gate_rejects_compact_but_incorrect_output() -> None:
    iris, optmem, graphify = _system_results()
    iris["bounded_context"]["correct"] = False
    assert iris["bounded_context"]["within_budget"] is True

    gates = DASHBOARD._independent_gates(iris, optmem, graphify)

    assert gates["iris_memory"]["bounded_context"] is False


def test_result_exposes_token_target_and_unsupported_values_as_null() -> None:
    iris, optmem, graphify = _system_results()
    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=_provenance(),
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


def test_result_declares_proxy_audit_and_visual_interpolation() -> None:
    iris, optmem, graphify = _system_results()
    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=_provenance(),
        config={"events": 100, "graph_nodes": 100, "repeats": 3},
        elapsed_seconds=1.25,
    )

    methodology = result["methodology"]
    proxy = methodology["context_token_proxy"]
    assert proxy["formula"] == "ceil(Unicode code points / 3.5)"
    assert proxy["is_model_tokenizer"] is False
    assert proxy["exact_retrieval_payloads"] == {
        "iris_memory": "rich JSON retrieval response",
        "optmem": "matching recall line",
        "graphify": None,
    }
    native = methodology["native_structural_extraction"]
    assert native["evidence"] == "frozen_source_audit"
    assert native["evidence_sha256"] == "source-audit"
    assert native["executed_in_benchmark"] is False
    assert methodology["chart_series"]["synthetic_measurements"] is False


def test_query_runs_below_three_repeats_are_experimental_without_ranking() -> None:
    iris, optmem, graphify = _system_results()
    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=_provenance(),
        config={"events": 100, "graph_nodes": 100, "repeats": 2},
        elapsed_seconds=1.25,
    )

    protocol = result["measurement_protocol"]
    assert protocol == {
        "query_repeats": 2,
        "minimum_query_repeats_for_conclusion": 3,
        "experimental": True,
        "median_ci95_available": False,
        "conclusion_eligible": False,
        "ineligibility_reasons": [
            "insufficient_query_repeats_or_missing_median_ci95"
        ],
    }
    decision = result["independent_readiness"]["decision"]
    assert decision["status"] == "experimental"
    assert decision["winner"] is None
    assert decision["closest"] is None
    assert decision["ranking"] is None


def test_dirty_source_is_diagnostic_even_with_enough_repeats() -> None:
    iris, optmem, graphify = _system_results()
    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=_provenance(reproducible=False),
        config={"events": 100, "graph_nodes": 100, "repeats": 3},
        elapsed_seconds=1.25,
    )

    protocol = result["measurement_protocol"]
    assert protocol["experimental"] is False
    assert protocol["median_ci95_available"] is True
    assert protocol["conclusion_eligible"] is False
    assert protocol["ineligibility_reasons"] == ["iris_worktree_is_dirty"]
    decision = result["independent_readiness"]["decision"]
    assert decision["status"] == "unreproducible"
    assert decision["winner"] is None
    assert decision["closest"] is None
    assert decision["ranking"] is None


def test_unbound_source_audit_blocks_dashboard_decision() -> None:
    iris, optmem, graphify = _system_results()
    provenance = _provenance()
    provenance["frozen_source_audit"]["sha256"] = ""

    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=provenance,
        config={"events": 100, "graph_nodes": 100, "repeats": 3},
        elapsed_seconds=1.25,
    )

    assert result["measurement_protocol"]["ineligibility_reasons"] == [
        "frozen_source_audit_is_not_hash_bound"
    ]
    assert result["independent_readiness"]["decision"]["status"] == (
        "unreproducible"
    )
