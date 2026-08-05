from __future__ import annotations

import copy
import hashlib
import importlib.util
import sys
from functools import cache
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
IRIS_EXACT_OUTPUT = "i" * 84
OPTMEM_EXACT_OUTPUT = "o" * 59
IRIS_STRUCTURAL_OUTPUT = "s" * 630
GRAPHIFY_STRUCTURAL_OUTPUT = "g" * 413


@cache
def _cached_bootstrap_interval(
    observations: tuple[float, ...],
) -> tuple[float, float]:
    interval = DASHBOARD.BASELINE._bootstrap_median_ci95(list(observations))
    return float(interval["low"]), float(interval["high"])


def _timing_evidence(median_ms: float, raw_output: str | None = None) -> dict[str, Any]:
    delta = median_ms * 0.05
    observations = [median_ms - delta, median_ms, median_ms + delta]
    interval_low, interval_high = _cached_bootstrap_interval(tuple(observations))
    evidence: dict[str, Any] = {
        "sample_count": 3,
        "observations_ms": observations,
        "median_ms": median_ms,
        "median_ci95_ms": {"low": interval_low, "high": interval_high},
        "median_ci95_method": "deterministic_nonparametric_percentile_bootstrap",
        "median_ci95_resamples": DASHBOARD.BASELINE.BOOTSTRAP_RESAMPLES,
        "median_ci95_seed": DASHBOARD.BASELINE.STATISTICAL_BOOTSTRAP_SEED,
        "p95_ms": observations[-1],
    }
    if raw_output is not None:
        evidence.update(
            raw_output=raw_output,
            raw_output_sha256=hashlib.sha256(raw_output.encode()).hexdigest(),
        )
    return evidence


def _system_results() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    iris = {
        "event_ingest": {
            "items": 100,
            "persisted_items": 100,
            "items_per_second": 40000.0,
            "durable_ack": True,
            "query_ready_after_ingest": True,
            **_timing_evidence(2.5),
        },
        "exact_retrieval": {
            "correct": True,
            "estimated_context_tokens": DASHBOARD.BASELINE._estimated_context_tokens(
                IRIS_EXACT_OUTPUT
            ),
            **_timing_evidence(4.2, IRIS_EXACT_OUTPUT),
        },
        "temporal_retrieval": {
            "historical_correct": True,
            "current_correct": True,
        },
        "scope_isolation": {"cross_scope_leak": False},
        "graph_two_hop": {
            "correct": True,
            "estimated_context_tokens": DASHBOARD.BASELINE._estimated_context_tokens(
                IRIS_STRUCTURAL_OUTPUT
            ),
            **_timing_evidence(8.0, IRIS_STRUCTURAL_OUTPUT),
        },
        "bounded_context": {
            "supported": True,
            "within_budget": True,
            "correct": True,
            "raw_output": "iris bounded output",
            "raw_output_sha256": hashlib.sha256(
                b"iris bounded output"
            ).hexdigest(),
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
            "items_per_second": 100 * 1_000 / 1.5,
            "durable_ack": True,
            "query_ready_after_ingest": True,
            **_timing_evidence(1.5),
        },
        "exact_retrieval": {
            "correct": True,
            "estimated_context_tokens": DASHBOARD.BASELINE._estimated_context_tokens(
                OPTMEM_EXACT_OUTPUT
            ),
            **_timing_evidence(3.1, OPTMEM_EXACT_OUTPUT),
        },
        "bounded_context": {
            "supported": True,
            "within_budget": True,
            "correct": True,
            "raw_output": "optmem bounded output",
            "raw_output_sha256": hashlib.sha256(
                b"optmem bounded output"
            ).hexdigest(),
        },
        "storage": {
            "bytes": 12000,
            "bytes_per_event_without_completed_summaries": 120.0,
        },
    }
    graphify = {
        "graph_two_hop": {
            "correct": True,
            "estimated_context_tokens": DASHBOARD.BASELINE._estimated_context_tokens(
                GRAPHIFY_STRUCTURAL_OUTPUT
            ),
            **_timing_evidence(31.0, GRAPHIFY_STRUCTURAL_OUTPUT),
        },
        "bounded_context": {
            "supported": True,
            "within_budget": True,
            "correct": True,
            "raw_output": "graphify bounded output",
            "raw_output_sha256": hashlib.sha256(
                b"graphify bounded output"
            ).hexdigest(),
        },
        "storage": {"graph_json_bytes": 9000},
    }
    return iris, optmem, graphify


def _dashboard_series(
    *,
    iris: dict[str, Any],
    optmem: dict[str, Any],
    graphify: dict[str, Any],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    series: list[dict[str, Any]] = []
    for workload in DASHBOARD._workload_plan(config):
        events = workload["events"]
        graph_nodes = workload["graph_nodes"]
        iris_point = copy.deepcopy(iris)
        optmem_point = copy.deepcopy(optmem)
        graphify_point = copy.deepcopy(graphify)
        for system, throughput in (
            (iris_point, 40_000.0),
            (optmem_point, 150_000.0),
        ):
            median_ms = events * 1_000 / throughput
            system["event_ingest"].update(
                items=events,
                persisted_items=events,
                items_per_second=throughput,
                **_timing_evidence(median_ms),
            )
        iris_point["storage"]["bytes"] = 300 * events
        optmem_point["storage"]["bytes"] = 120 * events
        graphify_point["storage"]["graph_json_bytes"] = 90 * graph_nodes
        series.append(
            DASHBOARD._series_point(
                iris=iris_point,
                optmem=optmem_point,
                graphify=graphify_point,
                events=events,
                graph_nodes=graph_nodes,
                workload=(
                    {
                        "fixture_seed": workload["fixture_seed"],
                        "fixture_profile": workload["fixture_profile"],
                        "event_semantic_sha256": DASHBOARD.BASELINE._fixture_manifest(
                            events,
                            workload["fixture_seed"],
                            workload["fixture_profile"],
                        )["semantic_sha256"],
                        "graph_sha256": "a" * 64,
                    }
                    if config.get("profile") == "stress"
                    else None
                ),
            )
        )
    return series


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
        "profile": "stress",
        "events": 25_000,
        "graph_nodes": 25_000,
        "repeats": 11,
        "samples": 8,
        "warmups": 2,
        "fixture_seed": 20_260_805,
        "deadline_seconds": 1_800,
    }
    assert DASHBOARD._validate_config(
        {
            "profile": "standard",
            "events": 100,
            "graph_nodes": 200,
            "repeats": 3,
            "samples": 4,
        }
    ) == {
        "profile": "standard",
        "events": 100,
        "graph_nodes": 200,
        "repeats": 3,
        "samples": 4,
        "warmups": 0,
        "fixture_seed": 0,
        "deadline_seconds": 600,
    }

    with pytest.raises(ValueError, match="events must be between"):
        DASHBOARD._validate_config({"events": 9})
    with pytest.raises(ValueError, match="repeats must be an integer"):
        DASHBOARD._validate_config({"repeats": True})
    with pytest.raises(ValueError, match="profile must be standard or stress"):
        DASHBOARD._validate_config({"profile": "cinema"})
    with pytest.raises(ValueError, match="warmups must be between"):
        DASHBOARD._validate_config({"warmups": 6})


def test_sweep_values_are_real_unique_points_with_exact_boundaries() -> None:
    values = DASHBOARD._sweep_values(1000, minimum=10, samples=5)

    assert values == [10, 32, 100, 316, 1000]
    assert values == sorted(set(values))
    assert DASHBOARD._sweep_values(10, minimum=10, samples=5) == [10]


def test_stress_workload_plan_is_seeded_reproducible_and_varied() -> None:
    config = DASHBOARD._validate_config({})

    first = DASHBOARD._workload_plan(config)
    second = DASHBOARD._workload_plan(config)

    assert first == second
    assert len(first) == 8
    assert first[-1]["events"] == 25_000
    assert first[-1]["graph_nodes"] == 25_000
    assert {point["fixture_profile"] for point in first} == {
        "randomized_mixed"
    }
    assert len({point["fixture_seed"] for point in first}) == len(first)


def test_resource_snapshot_records_local_pressure_without_dependencies() -> None:
    snapshot = DASHBOARD._resource_snapshot()

    assert snapshot["logical_cpu_count"] is None or snapshot["logical_cpu_count"] > 0
    assert snapshot["temporary_disk_free_bytes"] > 0
    assert snapshot["process_user_cpu_seconds"] >= 0
    assert snapshot["children_user_cpu_seconds"] >= 0
    assert isinstance(snapshot["platform"], str) and snapshot["platform"]


def test_runtime_sequences_progress_and_keeps_provisional_out_of_series() -> None:
    runtime = DASHBOARD.DashboardRuntime(
        optmem_repo=Path("/tmp/optmem"), graphify_bin=Path("/tmp/graphify")
    )
    provisional = DASHBOARD._empty_provisional_point(
        DASHBOARD._workload_plan(DASHBOARD._validate_config({}))[0]
    )

    runtime.publish(
        {
            "kind": "observation",
            "point_index": 1,
            "point_total": 8,
            "events": 10,
            "graph_nodes": 3,
            "system": "iris_memory",
            "stage": "ingest",
            "stage_label": "MEDINDO INGESTÃO",
            "completed": 1,
            "total": 11,
            "determinate": True,
            "sample": provisional,
        }
    )
    runtime.publish(
        {
            "kind": "progress",
            "point_index": 1,
            "point_total": 8,
            "events": 10,
            "graph_nodes": 3,
            "system": "optmem",
            "stage": "ingest",
            "stage_label": "MEDINDO INGESTÃO",
            "completed": 2,
            "total": 11,
            "determinate": True,
        }
    )

    snapshot = runtime.snapshot()
    assert snapshot["last_seq"] == 2
    assert snapshot["series"] == []
    assert snapshot["provisional"]["provisional"] is True
    assert snapshot["progress"]["completed"] == 2
    channel = runtime.subscribe()
    subscribed = channel.get_nowait()
    assert subscribed["kind"] == "snapshot"
    assert subscribed["seq"] == 2


def test_live_observations_publish_real_running_medians_only() -> None:
    published: list[dict[str, Any]] = []
    workload = DASHBOARD._workload_plan(DASHBOARD._validate_config({}))[0]
    live = DASHBOARD._LivePointProgress(
        publish=published.append,
        workload=workload,
        point_total=8,
    )

    live.observe(
        {
            "stage": "ingest",
            "system": "iris_memory",
            "completed": 1,
            "total": 2,
            "duration_ms": 10.0,
        }
    )
    live.observe(
        {
            "stage": "ingest",
            "system": "iris_memory",
            "completed": 2,
            "total": 2,
            "duration_ms": 30.0,
        }
    )

    assert [event["kind"] for event in published] == [
        "observation",
        "observation",
    ]
    assert published[-1]["aggregate_method"] == (
        "median_of_completed_observations"
    )
    assert published[-1]["aggregate"] == pytest.approx(
        workload["events"] / 0.020
    )
    provisional = published[-1]["sample"]
    assert provisional["provisional"] is True
    assert provisional["resource_views"]["ingest_items_per_second"][
        "iris_memory"
    ] == pytest.approx(workload["events"] / 0.020)


def test_query_callback_task_selects_the_provisional_metric_lane() -> None:
    published: list[dict[str, Any]] = []
    workload = DASHBOARD._workload_plan(DASHBOARD._validate_config({}))[0]
    live = DASHBOARD._LivePointProgress(
        publish=published.append,
        workload=workload,
        point_total=8,
    )

    live.observe(
        {
            "kind": "timing_observation",
            "stage": "query",
            "task": "exact_retrieval",
            "system": "iris_memory",
            "completed": 1,
            "total": 11,
            "duration_ms": 12.5,
        }
    )

    event = published[-1]
    assert event["stage"] == "exact_retrieval"
    assert event["stage_label"] == "MEDINDO RECUPERAÇÃO"
    assert event["sample"]["resource_views"]["exact_latency_ms"][
        "iris_memory"
    ] == pytest.approx(12.5)

    live.observe(
        {
            "kind": "timing_observation",
            "stage": "query",
            "task": "structural_two_hop",
            "system": "graphify",
            "completed": 1,
            "total": 11,
            "duration_ms": 31.25,
        }
    )

    structural = published[-1]
    assert structural["stage"] == "graph_two_hop"
    assert structural["stage_label"] == "MEDINDO GRAFO"
    assert structural["sample"]["resource_views"]["graph_latency_ms"][
        "graphify"
    ] == pytest.approx(31.25)


def test_timeout_is_terminal_and_discards_provisional_evidence() -> None:
    runtime = DASHBOARD.DashboardRuntime(
        optmem_repo=Path("/tmp/optmem"), graphify_bin=Path("/tmp/graphify")
    )
    runtime.publish(
        {
            "kind": "observation",
            "point_index": 1,
            "point_total": 8,
            "events": 10,
            "graph_nodes": 3,
            "system": "iris_memory",
            "stage": "ingest",
            "stage_label": "MEDINDO INGESTÃO",
            "completed": 1,
            "total": 11,
            "determinate": True,
            "sample": {"provisional": True},
        }
    )
    runtime.publish({"kind": "timed_out", "message": "deadline exceeded"})

    snapshot = runtime.snapshot()
    assert snapshot["status"] == "timed_out"
    assert snapshot["error"] == "deadline exceeded"
    assert snapshot["provisional"] is None
    assert snapshot["progress"] is None
    assert snapshot["result"] is None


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
    external = {
        "valid": True,
        "optmem": {"commit": "optmem"},
        "graphify": {"commit": "graphify"},
    }
    monkeypatch.setattr(
        DASHBOARD.BASELINE,
        "_artifact_provenance",
        lambda **_kwargs: {
            "iris_memory": {"commit_reproduces_executed_source": True},
            "optmem": {"tracked_dirty": False},
            "graphify": {"dirty": False},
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
        external_start=external,
        external_end=external,
    )

    iris = provenance["iris_memory"]
    assert iris["commit_reproduces_executed_source"] is False
    assert iris["dashboard_execution_identity"]["git_unchanged_during_run"] is False
    assert provenance["frozen_source_audit"]["sha256"] == "audit"


def test_dashboard_provenance_fails_closed_when_external_identity_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    git = {
        "commit": "same",
        "dirty": False,
        "dirty_entry_count": 0,
        "status_sha256": "clean",
        "commit_reproduces_executed_source": True,
    }
    source = {
        "git": git,
        "runtime_source_manifest_sha256": "runtime",
        "frozen_source_audit_sha256": "audit",
    }
    monkeypatch.setattr(
        DASHBOARD.BASELINE,
        "_artifact_provenance",
        lambda **_kwargs: {
            "iris_memory": {"commit_reproduces_executed_source": True},
            "optmem": {"tracked_dirty": False},
            "graphify": {"dirty": False},
        },
    )
    monkeypatch.setattr(DASHBOARD, "_dashboard_source_snapshot", lambda: source)
    monkeypatch.setattr(
        DASHBOARD, "LOADED_RUNTIME_SOURCE_MANIFEST_SHA256", "runtime"
    )
    external_start = {
        "valid": True,
        "optmem": {"commit": "start"},
        "graphify": {"commit": "same"},
    }
    external_end = {
        "valid": True,
        "optmem": {"commit": "end"},
        "graphify": {"commit": "same"},
    }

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
        source_start=source,
        external_start=external_start,
        external_end=external_end,
    )

    assert provenance["external_execution_identity"]["unchanged_during_run"] is False
    assert provenance["optmem"]["tracked_dirty"] is True
    assert provenance["graphify"]["dirty"] is False
    _protocol, eligibility = DASHBOARD._dashboard_decision_eligibility(
        config={"events": 100, "graph_nodes": 100, "repeats": 3},
        provenance=provenance,
    )
    assert eligibility["eligible"] is False
    assert "optmem_provenance_is_not_clean_and_complete" in eligibility["reasons"]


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


def test_gap_detail_uses_actual_coverage_leaders() -> None:
    iris, optmem, graphify = _system_results()
    iris["event_ingest"]["persisted_items"] = 99
    iris["exact_retrieval"]["correct"] = False
    iris["temporal_retrieval"]["historical_correct"] = False
    iris["scope_isolation"]["cross_scope_leak"] = True
    iris["graph_two_hop"]["correct"] = False
    iris["bounded_context"]["correct"] = False
    iris["audited_redaction"]["chain_valid"] = False

    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=_provenance(),
        config={"events": 100, "graph_nodes": 100, "repeats": 3},
        elapsed_seconds=1.25,
    )

    decision = result["independent_readiness"]["decision"]
    assert decision["closest"] is None
    assert decision["closest_candidates"] == ["optmem", "graphify"]
    assert "OptMem e Graphify" in decision["detail"]
    assert "Iris Memory é o mais próximo" not in decision["detail"]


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


def test_series_masks_incorrect_tasks_and_preserves_audit_evidence() -> None:
    iris, optmem, graphify = _system_results()
    iris["bounded_context"].update(
        raw_output="bounded synthetic evidence",
        raw_output_sha256="bounded-hash",
    )
    iris["exact_retrieval"].update(
        correct=False,
        observations_ms=[4.0, 4.2, 4.4],
        sample_count=3,
        median_ci95_ms={"low": 4.0, "high": 4.4},
        raw_output="wrong synthetic output",
        raw_output_sha256="raw-hash",
    )

    point = DASHBOARD._series_point(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        events=100,
        graph_nodes=100,
    )

    assert point["resource_qualification"]["exact_event"]["iris_memory"] is False
    assert point["token_efficiency"]["exact_event"]["iris_memory"] is None
    assert point["resource_views"]["exact_latency_ms"]["iris_memory"] is None
    evidence = point["task_evidence"]["exact_event"]["iris_memory"]
    assert evidence["correct"] is False
    assert evidence["observations_ms"] == [4.0, 4.2, 4.4]
    assert evidence["median_ci95_ms"] == {"low": 4.0, "high": 4.4}
    assert evidence["raw_output"] == "wrong synthetic output"
    assert evidence["raw_output_sha256"] == "raw-hash"
    for system, gates in point["independent_gates"].items():
        assert set(point["gate_evidence"][system]) == set(gates)
        for gate, passed in gates.items():
            assert point["gate_evidence"][system][gate]["passed"] is passed
    bounded = point["gate_evidence"]["iris_memory"]["bounded_context"][
        "details"
    ]
    assert bounded["raw_output"] == "bounded synthetic evidence"
    assert bounded["raw_output_sha256"] == "bounded-hash"


def test_result_summary_masks_an_incorrect_final_task_without_a_series() -> None:
    iris, optmem, graphify = _system_results()
    iris["exact_retrieval"]["correct"] = False

    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=_provenance(),
        config={"events": 100, "graph_nodes": 100, "repeats": 3},
        elapsed_seconds=1.25,
    )

    assert result["token_efficiency"]["exact_event"]["iris_memory"] is None
    assert result["resource_views"]["exact_latency_ms"]["iris_memory"] is None


def test_missing_structural_operand_keeps_reduction_target_unknown() -> None:
    iris, optmem, graphify = _system_results()
    graphify["graph_two_hop"]["correct"] = False

    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=_provenance(),
        config={"events": 100, "graph_nodes": 100, "repeats": 3},
        elapsed_seconds=1.25,
    )

    assert result["token_efficiency"]["iris_structural_gap_tokens"] is None
    assert result["token_efficiency"][
        "iris_structural_reduction_target_percent"
    ] is None


@pytest.mark.parametrize(
    "tamper",
    [
        "missing_ci",
        "wrong_ci_bounds",
        "short_observations",
        "wrong_count",
        "wrong_raw_hash",
        "gate_hash",
        "truncated_series",
        "duplicate_scale",
        "wrong_scale",
        "wrong_metric_latency",
        "wrong_metric_tokens",
        "wrong_metric_throughput",
        "wrong_resource_qualification",
        "wrong_storage",
        "wrong_gate_binding",
        "task_gate_conflict",
    ],
)
def test_series_measurement_evidence_fails_closed(tamper: str) -> None:
    iris, optmem, graphify = _system_results()
    config = {"events": 100, "graph_nodes": 100, "repeats": 3, "samples": 3}
    series = _dashboard_series(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        config=config,
    )
    series = copy.deepcopy(series)
    point = series[0]
    exact = point["task_evidence"]["exact_event"]["iris_memory"]
    if tamper == "missing_ci":
        exact["median_ci95_ms"] = None
    elif tamper == "wrong_ci_bounds":
        exact["median_ci95_ms"] = {
            "low": exact["median_ms"] - 0.01,
            "high": exact["median_ms"] + 0.01,
        }
    elif tamper == "short_observations":
        exact["observations_ms"] = exact["observations_ms"][:-1]
    elif tamper == "wrong_count":
        exact["sample_count"] = 2
    elif tamper == "wrong_raw_hash":
        exact["raw_output"] += " tampered"
    elif tamper == "gate_hash":
        bounded = point["gate_evidence"]["iris_memory"]["bounded_context"][
            "details"
        ]
        bounded["raw_output"] += " tampered"
    elif tamper == "truncated_series":
        series.pop()
    elif tamper == "duplicate_scale":
        series[1]["events"] = series[0]["events"]
    elif tamper == "wrong_scale":
        series[1]["graph_nodes"] += 1
    elif tamper == "wrong_metric_latency":
        point["resource_views"]["exact_latency_ms"]["iris_memory"] = 0.001
    elif tamper == "wrong_metric_tokens":
        point["token_efficiency"]["exact_event"]["iris_memory"] = 1
    elif tamper == "wrong_metric_throughput":
        point["resource_views"]["ingest_items_per_second"]["iris_memory"] *= 2
    elif tamper == "wrong_resource_qualification":
        point["resource_qualification"]["exact_event"]["iris_memory"] = False
    elif tamper == "wrong_storage":
        point["resource_views"]["event_storage_bytes_per_item"]["iris_memory"] = 1
    elif tamper == "wrong_gate_binding":
        point["independent_gates"]["iris_memory"]["temporal_truth"] = False
        point["gate_evidence"]["iris_memory"]["temporal_truth"]["passed"] = False
    else:
        exact["correct"] = False
        point["resource_qualification"]["exact_event"]["iris_memory"] = False
        point["token_efficiency"]["exact_event"]["iris_memory"] = None
        point["resource_views"]["exact_latency_ms"]["iris_memory"] = None

    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=_provenance(),
        config=config,
        elapsed_seconds=1.25,
        series=series,
    )

    protocol = result["measurement_protocol"]
    audit = result["methodology"]["measurement_evidence"]
    assert protocol["conclusion_eligible"] is False
    assert protocol["median_ci95_available"] is False
    assert "measurement_evidence_incomplete_or_invalid" in protocol[
        "ineligibility_reasons"
    ]
    assert audit["valid"] is False
    assert audit["errors"]
    decision = result["independent_readiness"]["decision"]
    assert decision["status"] == "invalid_evidence"
    assert "proveniência" not in decision["headline"].lower()


def test_complete_series_evidence_is_decision_eligible() -> None:
    iris, optmem, graphify = _system_results()
    config = {"events": 100, "graph_nodes": 100, "repeats": 3, "samples": 3}
    series = _dashboard_series(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        config=config,
    )

    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=_provenance(),
        config=config,
        elapsed_seconds=1.25,
        series=series,
    )

    assert result["methodology"]["measurement_evidence"]["valid"] is True
    assert result["measurement_protocol"]["conclusion_eligible"] is True


def test_stress_series_requires_the_seeded_workload_identity() -> None:
    iris, optmem, graphify = _system_results()
    config = DASHBOARD._validate_config(
        {
            "profile": "stress",
            "events": 100,
            "graph_nodes": 100,
            "repeats": 3,
            "samples": 3,
            "warmups": 0,
        }
    )
    series = _dashboard_series(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        config=config,
    )
    series[1]["workload"]["fixture_seed"] += 1

    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=_provenance(),
        config=config,
        elapsed_seconds=1.25,
        series=series,
    )

    evidence = result["methodology"]["measurement_evidence"]
    assert evidence["valid"] is False
    assert "point_2.workload.fixture_seed" in evidence["errors"]
    assert result["measurement_protocol"]["conclusion_eligible"] is False


def test_final_readiness_requires_every_measured_point_to_pass() -> None:
    iris, optmem, graphify = _system_results()
    config = {"events": 100, "graph_nodes": 100, "repeats": 3, "samples": 3}
    series = _dashboard_series(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        config=config,
    )
    series[0]["independent_gates"]["iris_memory"]["exact_event_retrieval"] = False

    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=_provenance(),
        config=config,
        elapsed_seconds=1.25,
        series=series,
    )

    qualification = result["independent_readiness"]["qualification"]["iris_memory"]
    assert qualification["passed"] == 6
    assert "exact_event_retrieval" in qualification["missing"]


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
    assert methodology["ingest_comparison"] == {
        "iris_memory_boundary": "public in-process atomic batch API",
        "optmem_boundary": "official fresh CLI import process",
        "diagnostic_not_universal_winner": True,
    }


def test_technical_report_explains_cost_return_and_causal_limits() -> None:
    iris, optmem, graphify = _system_results()
    config = {"events": 100, "graph_nodes": 100, "repeats": 3, "samples": 3}
    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=_provenance(),
        config=config,
        elapsed_seconds=1.25,
        series=_dashboard_series(
            iris=iris,
            optmem=optmem,
            graphify=graphify,
            config=config,
        ),
    )

    body, filename, result_sha256 = DASHBOARD._technical_report_document(
        result,
        target="iris_memory",
        run_id="run-evidence",
    )
    document = body.decode()
    expected_hash = hashlib.sha256(
        DASHBOARD.json.dumps(
            result,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()

    assert filename.startswith("laudo-tecnico-iris-memory-")
    assert filename.endswith(".html")
    assert result_sha256 == expected_hash
    assert expected_hash in document
    assert "Matriz custo × retorno" in document
    assert "PROVA DE ALGORITMO" in document
    causal_warning = (
        "Capacidade comprovada; a causalidade custo → benefício ainda não foi provada."
    )
    assert causal_warning in document
    assert "ABLAÇÃO EXIGIDA" in document
    assert "Hᵢ = SHA-256" in document
    assert "Contexto · recuperação exata" in document
    assert "Contexto · consulta estrutural" in document
    assert "Latência · recuperação exata" in document
    assert "Armazenamento · bytes por evento" in document
    assert "DIAGNÓSTICO" in document

    repeated = DASHBOARD._technical_report_document(
        result,
        target="iris_memory",
        run_id="run-evidence",
    )
    assert repeated == (body, filename, result_sha256)


def test_technical_report_escapes_dynamic_evidence() -> None:
    iris, optmem, graphify = _system_results()
    provenance = _provenance()
    provenance["iris_memory"]["commit"] = '</code><script>alert("x")</script>'
    result = DASHBOARD._assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        provenance=provenance,
        config={"events": 100, "graph_nodes": 100, "repeats": 3},
        elapsed_seconds=1.25,
    )

    body, _filename, _result_sha256 = DASHBOARD._technical_report_document(
        result,
        target="iris_memory",
        run_id=None,
    )
    document = body.decode()

    assert "<script>" not in document
    assert "&lt;script&gt;" in document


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
