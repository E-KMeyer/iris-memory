from __future__ import annotations

import hashlib
import json
import runpy
import subprocess
from pathlib import Path

import pytest

BENCHMARK = runpy.run_path(
    str(Path(__file__).parents[1] / "benchmarks" / "compare_baselines.py")
)
_make_graph = BENCHMARK["_make_graph"]
_fixture_manifest = BENCHMARK["_fixture_manifest"]
_fixture_subseed = BENCHMARK["_fixture_subseed"]
_percentile = BENCHMARK["_percentile"]
_bootstrap_median_ci95 = BENCHMARK["_bootstrap_median_ci95"]
_estimated_context_tokens = BENCHMARK["_estimated_context_tokens"]
_public_raw_artifact = BENCHMARK["_public_raw_artifact"]
_bounded_context_qualifies = BENCHMARK["_bounded_context_qualifies"]
_gate_qualification = BENCHMARK["_gate_qualification"]
_alternating_ingest_orders = BENCHMARK["_alternating_ingest_orders"]
_measure_ingest_trials = BENCHMARK["_measure_ingest_trials"]
_ingest_timings = BENCHMARK["_ingest_timings"]
_ingest_qualifies = BENCHMARK["_ingest_qualifies"]
_measurement_protocol = BENCHMARK["_measurement_protocol"]
_decision_eligibility = BENCHMARK["_decision_eligibility"]
_measure_iris_ingest = BENCHMARK["_measure_iris_ingest"]
_measure_optmem_ingest = BENCHMARK["_measure_optmem_ingest"]
_graphify_checkout = BENCHMARK["_graphify_checkout"]
_graphify_interpreter_command = BENCHMARK["_graphify_interpreter_command"]
_optmem_checkout = BENCHMARK["_optmem_checkout"]
_populate_iris = BENCHMARK["_populate_iris"]
_structural_two_hop_correct = BENCHMARK["_structural_two_hop_correct"]
_within_budget = BENCHMARK["_within_budget"]
_artifact_provenance = BENCHMARK["_artifact_provenance"]
_git_provenance = BENCHMARK["_git_provenance"]
_sha256_file = BENCHMARK["_sha256_file"]
_run = BENCHMARK["_run"]
_time_command = BENCHMARK["_time_command"]
_write_optmem_import = BENCHMARK["_write_optmem_import"]
_qualified_systems = BENCHMARK["_qualified_systems"]
_resource_winner = BENCHMARK["_resource_winner"]
_legacy_exact_lane = BENCHMARK["_legacy_exact_lane"]
_workload_outputs = BENCHMARK["_workload_outputs"]
COMPARISON_SCHEMA = BENCHMARK["COMPARISON_SCHEMA"]
CONTEXT_BUDGET = BENCHMARK["CONTEXT_BUDGET"]
OPTMEM_PART_CHARS = BENCHMARK["OPTMEM_PART_CHARS"]
OPTMEM_RECALL_FOOTER_RESERVE = BENCHMARK["OPTMEM_RECALL_FOOTER_RESERVE"]
OPTMEM_LOG_RECORD_BYTES = BENCHMARK["OPTMEM_LOG_RECORD_BYTES"]
SYNTHETIC_SEED = BENCHMARK["SYNTHETIC_SEED"]
STATISTICAL_BOOTSTRAP_SEED = BENCHMARK["STATISTICAL_BOOTSTRAP_SEED"]
BOOTSTRAP_RESAMPLES = BENCHMARK["BOOTSTRAP_RESAMPLES"]
SEQUENTIAL_FIXTURE_PROFILE = BENCHMARK["SEQUENTIAL_FIXTURE_PROFILE"]
RANDOMIZED_MIXED_FIXTURE_PROFILE = BENCHMARK[
    "RANDOMIZED_MIXED_FIXTURE_PROFILE"
]


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        text=True,
        capture_output=True,
    ).stdout.strip()


def test_comparison_fixture_matches_graphify_undirected_contract(tmp_path):
    target = tmp_path / "graph.json"

    _make_graph(target, 10)

    graph = json.loads(target.read_text(encoding="utf-8"))
    assert graph["directed"] is False
    assert graph["multigraph"] is False
    assert len(graph["nodes"]) == 10
    assert len(graph["links"]) == 9
    assert [node["label"] for node in graph["nodes"][-3:]] == [
        "Gateway Anchor",
        "Bridge Relay",
        "Target Widget",
    ]


def test_sequential_fixture_defaults_remain_byte_stable(tmp_path):
    default_graph = tmp_path / "default-graph.json"
    explicit_graph = tmp_path / "explicit-graph.json"
    default_import = tmp_path / "default-import.txt"
    explicit_import = tmp_path / "explicit-import.txt"

    _make_graph(default_graph, 32)
    _make_graph(
        explicit_graph,
        32,
        fixture_seed=SYNTHETIC_SEED,
        fixture_profile=SEQUENTIAL_FIXTURE_PROFILE,
    )
    _write_optmem_import(default_import, 32)
    _write_optmem_import(
        explicit_import,
        32,
        fixture_seed=SYNTHETIC_SEED,
        fixture_profile=SEQUENTIAL_FIXTURE_PROFILE,
    )

    assert default_graph.read_bytes() == explicit_graph.read_bytes()
    assert default_import.read_bytes() == explicit_import.read_bytes()
    assert _fixture_manifest(32) == _fixture_manifest(
        32, SYNTHETIC_SEED, SEQUENTIAL_FIXTURE_PROFILE
    )


def test_randomized_mixed_fixture_is_reproducible_and_seed_sensitive(tmp_path):
    same_a = tmp_path / "same-a.json"
    same_b = tmp_path / "same-b.json"
    different = tmp_path / "different.json"
    import_a = tmp_path / "same-a.txt"
    import_b = tmp_path / "same-b.txt"
    import_different = tmp_path / "different.txt"

    for path, seed in ((same_a, 17), (same_b, 17), (different, 18)):
        _make_graph(
            path,
            48,
            fixture_seed=seed,
            fixture_profile=RANDOMIZED_MIXED_FIXTURE_PROFILE,
        )
    for path, seed in ((import_a, 17), (import_b, 17), (import_different, 18)):
        _write_optmem_import(
            path,
            64,
            fixture_seed=seed,
            fixture_profile=RANDOMIZED_MIXED_FIXTURE_PROFILE,
        )

    assert same_a.read_bytes() == same_b.read_bytes()
    assert same_a.read_bytes() != different.read_bytes()
    assert import_a.read_bytes() == import_b.read_bytes()
    assert import_a.read_bytes() != import_different.read_bytes()
    assert _fixture_manifest(
        64, 17, RANDOMIZED_MIXED_FIXTURE_PROFILE
    ) == _fixture_manifest(64, 17, RANDOMIZED_MIXED_FIXTURE_PROFILE)
    assert _fixture_manifest(64, 17, RANDOMIZED_MIXED_FIXTURE_PROFILE)[
        "semantic_sha256"
    ] != _fixture_manifest(64, 18, RANDOMIZED_MIXED_FIXTURE_PROFILE)[
        "semantic_sha256"
    ]
    assert _fixture_subseed(17, "events.order") == 1_303_284_840_653_738_382
    assert _fixture_subseed(17, "events.order") != _fixture_subseed(
        17, "graph.topology"
    )


def test_randomized_mixed_manifest_proves_workload_diversity():
    manifest = _fixture_manifest(64, 23, RANDOMIZED_MIXED_FIXTURE_PROFILE)
    dimensions = manifest["dimensions"]

    assert manifest["profile"] == RANDOMIZED_MIXED_FIXTURE_PROFILE
    assert dimensions["events"] == 64
    assert dimensions["projects"] == ["alpha", "beta", "gamma"]
    assert dimensions["duplicate_records"] > 0
    assert dimensions["unicode_records"] > 0
    assert dimensions["text_bytes_max"] > dimensions["text_bytes_min"]
    assert {
        "unicode_observation",
        "scope_observation",
        "long_observation",
        "duplicate_observation",
        "near_duplicate_observation",
        "artifact_observation",
    }.issubset(dimensions["kinds"])


def test_randomized_graph_preserves_isolated_two_hop_oracle(tmp_path):
    graph_path = tmp_path / "randomized.json"
    _make_graph(
        graph_path,
        40,
        fixture_seed=91,
        fixture_profile=RANDOMIZED_MIXED_FIXTURE_PROFILE,
    )
    graph = json.loads(graph_path.read_text(encoding="utf-8"))

    assert [node["label"] for node in graph["nodes"][-3:]] == [
        "Gateway Anchor",
        "Bridge Relay",
        "Target Widget",
    ]
    anchor_ids = {"node_000037", "node_000038", "node_000039"}
    anchor_edges = [
        edge
        for edge in graph["links"]
        if edge["source"] in anchor_ids or edge["target"] in anchor_ids
    ]
    assert [(edge["source"], edge["target"]) for edge in anchor_edges] == [
        ("node_000037", "node_000038"),
        ("node_000038", "node_000039"),
    ]


def test_randomized_graph_never_materializes_the_quadratic_pair_space(
    tmp_path, monkeypatch
):
    original_random = BENCHMARK["random"].Random

    class GuardedRandom(original_random):
        def shuffle(self, values):
            assert len(values) <= 1_024, "quadratic candidate list was materialized"
            return super().shuffle(values)

    monkeypatch.setattr(BENCHMARK["random"], "Random", GuardedRandom)
    graph_path = tmp_path / "stress-shape.json"

    _make_graph(
        graph_path,
        1_024,
        fixture_seed=20_260_805,
        fixture_profile=RANDOMIZED_MIXED_FIXTURE_PROFILE,
    )

    graph = json.loads(graph_path.read_text(encoding="utf-8"))
    assert len(graph["nodes"]) == 1_024
    assert 1_024 < len(graph["links"]) < 2_048


def test_randomized_text_workload_is_shared_by_iris_and_optmem(tmp_path):
    event_count = 64
    seed = 31337
    drafts = BENCHMARK["_iris_drafts"](
        event_count,
        fixture_seed=seed,
        fixture_profile=RANDOMIZED_MIXED_FIXTURE_PROFILE,
    )
    source = tmp_path / "optmem-import.txt"
    _write_optmem_import(
        source,
        event_count,
        fixture_seed=seed,
        fixture_profile=RANDOMIZED_MIXED_FIXTURE_PROFILE,
    )
    rows = source.read_text(encoding="utf-8").splitlines()

    assert len(drafts) == len(rows) == event_count
    assert all(
        f"text={draft.content}" in row
        for draft, row in zip(drafts, rows, strict=True)
    )
    assert max(len(row.partition(" ")[2].encode()) for row in rows) <= 280
    assert [row.partition(" ")[0] for row in rows] == sorted(
        row.partition(" ")[0] for row in rows
    )
    assert len(
        _fixture_manifest(event_count, seed, RANDOMIZED_MIXED_FIXTURE_PROFILE)[
            "semantic_sha256"
        ]
    ) == 64


def test_percentile_uses_nearest_rank():
    assert _percentile([4.0, 1.0, 3.0, 2.0], 0.95) == 4.0


def test_median_ci95_is_seeded_deterministic_and_requires_three_samples():
    values = [1.0, 2.0, 9.0, 10.0, 11.0]

    first = _bootstrap_median_ci95(values)
    second = _bootstrap_median_ci95(values)

    assert first == second
    assert first is not None
    assert first["low"] <= 9.0 <= first["high"]
    assert _bootstrap_median_ci95([1.0, 2.0]) is None

    timing = _ingest_timings([value / 1_000 for value in values], 100)
    assert timing["samples"] == len(values)
    assert timing["sample_count"] == len(values)
    assert timing["observations_ms"] == values
    assert timing["median_ci95_ms"] == first
    assert _bootstrap_median_ci95(timing["observations_ms"]) == timing[
        "median_ci95_ms"
    ]
    assert timing["median_ci95_method"] == (
        "deterministic_nonparametric_percentile_bootstrap"
    )
    assert timing["median_ci95_seed"] == STATISTICAL_BOOTSTRAP_SEED
    assert timing["median_ci95_resamples"] == BOOTSTRAP_RESAMPLES
    assert timing["p99_ms"] == max(values)
    assert timing["median_absolute_deviation_ms"] == 2.0
    assert timing["coefficient_of_variation"] > 0


def test_timed_command_excludes_warmups_and_emits_one_callback_per_observation(
    monkeypatch,
):
    calls: list[list[str]] = []
    events: list[dict] = []

    def fake_run(command, **_kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, f"output-{len(calls)}", "")

    monkeypatch.setitem(_time_command.__globals__, "_run", fake_run)
    timing, output = _time_command(
        ["synthetic-command"],
        repeats=3,
        warmups=2,
        progress=events.append,
        progress_context={"system": "candidate", "task": "exact_retrieval"},
    )

    assert len(calls) == 5
    assert timing["sample_count"] == 3
    assert timing["warmup_runs"] == 2
    assert len(timing["observations_ms"]) == 3
    assert output == "output-5"
    assert [event["completed"] for event in events] == [1, 2, 3]
    assert all(
        event
        == {
            "system": "candidate",
            "task": "exact_retrieval",
            "kind": "timing_observation",
            "stage": "query",
            "completed": event["completed"],
            "total": 3,
            "warmups": 2,
            "duration_ms": event["duration_ms"],
            "elapsed_seconds": event["elapsed_seconds"],
        }
        for event in events
    )


def test_subprocess_boundary_forces_utf8_evidence_on_every_host(monkeypatch):
    captured: dict = {}

    def fake_run(command, **kwargs):
        captured.update(kwargs)
        return subprocess.CompletedProcess(command, 0, "Bridge → Target", "")

    monkeypatch.setattr(BENCHMARK["subprocess"], "run", fake_run)

    result = _run(["synthetic-command"], env={"IRIS_SENTINEL": "present"})

    assert result.stdout == "Bridge → Target"
    assert captured["encoding"] == "utf-8"
    assert captured["env"]["PYTHONIOENCODING"] == "utf-8"
    assert captured["env"]["IRIS_SENTINEL"] == "present"


def test_efficiency_qualification_does_not_hide_mandatory_failures():
    qualification = _gate_qualification(
        {
            "complete": {"exact": True, "scope": True, "redaction": True},
            "fast_but_incomplete": {
                "exact": True,
                "scope": False,
                "redaction": False,
            },
        }
    )

    assert qualification["complete"]["qualified"] is True
    assert qualification["fast_but_incomplete"] == {
        "passed": 1,
        "required": 3,
        "coverage_percent": 100 / 3,
        "qualified": False,
        "missing": ["scope", "redaction"],
    }


def test_context_estimate_is_shared_across_baselines():
    assert _estimated_context_tokens("12345") == 2


def test_bounded_context_rejects_empty_wrong_and_incorrect_task_outputs():
    assert not _bounded_context_qualifies("", expected_evidence=("expected",))
    assert not _bounded_context_qualifies(
        "wrong evidence", expected_evidence=("expected",)
    )
    assert not _bounded_context_qualifies(
        "expected", expected_evidence=("expected",), task_correct=False
    )
    assert _bounded_context_qualifies(
        "correct expected evidence", expected_evidence=("expected",)
    )


def test_incorrect_fast_candidate_cannot_win_a_resource_lane():
    values = {"correct": 20.0, "fast_but_wrong": 1.0}
    qualification = {"correct": True, "fast_but_wrong": False}

    assert _qualified_systems(list(values), qualification) == ["correct"]
    assert _resource_winner(values, qualification) == "correct"
    assert _resource_winner(values, dict.fromkeys(values, False)) is None


def test_exact_resource_tie_has_no_single_winner():
    values = {"iris_memory": 100.0, "graphify": 100.0}
    qualification = dict.fromkeys(values, True)

    assert _resource_winner(values, qualification) is None
    assert _resource_winner(values, qualification, higher_is_better=True) is None


def test_exploratory_run_reports_no_resource_winner():
    exploratory = _measurement_protocol(2)
    decision_grade = _measurement_protocol(3)

    assert exploratory["exploratory"] is True
    assert exploratory["conclusion_eligible"] is False
    assert exploratory["median_ci95_available"] is False
    assert decision_grade["exploratory"] is False
    assert decision_grade["conclusion_eligible"] is True
    assert decision_grade["median_ci95_available"] is True
    assert (
        _resource_winner(
            {"fast": 1.0, "slow": 2.0},
            {"fast": True, "slow": True},
            conclusion_eligible=exploratory["conclusion_eligible"],
        )
        is None
    )


def test_partial_persistence_is_not_ingest_eligible_or_a_winner():
    complete = {
        "items": 100,
        "persisted_items": 100,
        "query_ready_after_ingest": True,
        "durable_ack": True,
    }
    partial = {**complete, "persisted_items": 99}
    qualification = {
        "complete": _ingest_qualifies(complete),
        "partial": _ingest_qualifies(partial),
    }
    throughput = {"complete": 100.0, "partial": 10_000.0}

    assert qualification == {"complete": True, "partial": False}
    assert _qualified_systems(list(throughput), qualification) == ["complete"]
    assert (
        _resource_winner(throughput, qualification, higher_is_better=True)
        == "complete"
    )


def test_each_timed_iris_trial_rejects_partial_persistence(tmp_path, monkeypatch):
    class PartialStore:
        def append_events(self, drafts):
            return tuple(drafts)

        def stats(self):
            return {"events": 9}

    class PartialMemoryStore:
        @staticmethod
        def create(_root):
            return PartialStore()

    monkeypatch.setitem(
        _measure_iris_ingest.__globals__, "MemoryStore", PartialMemoryStore
    )

    with pytest.raises(RuntimeError, match="requested 10, persisted 9"):
        _measure_iris_ingest(tmp_path / "iris", 10)


def test_each_timed_optmem_trial_rejects_partial_persistence(tmp_path, monkeypatch):
    def partial_import(command, *, cwd=None, env=None, check=True):
        del cwd, check
        assert env is not None
        memory_root = Path(env["MEMORY_DIR"])
        memory_root.mkdir(parents=True, exist_ok=True)
        log_path = memory_root / "LOG.txt"
        if command[-1] == "init":
            log_path.write_bytes(b"")
        elif "import" in command:
            log_path.write_bytes(b"x" * (9 * OPTMEM_LOG_RECORD_BYTES))
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setitem(_measure_optmem_ingest.__globals__, "_run", partial_import)

    with pytest.raises(RuntimeError, match="requested 10, persisted 9"):
        _measure_optmem_ingest(
            tmp_path / "optmem-repo",
            tmp_path / "optmem-repo" / "memo",
            tmp_path / "trial",
            10,
        )


def test_ingest_trials_alternate_order_and_report_distribution():
    assert _alternating_ingest_orders(4) == [
        ("iris_memory", "optmem"),
        ("optmem", "iris_memory"),
        ("iris_memory", "optmem"),
        ("optmem", "iris_memory"),
    ]

    timing = _ingest_timings([0.004, 0.001, 0.003, 0.002], 100)
    assert timing["samples"] == 4
    assert timing["median_ms"] == 2.5
    assert timing["p95_ms"] == 4.0
    assert timing["seconds"] == 0.0025
    assert timing["items_per_second"] == 40_000
    assert timing["latency_measurement"] == "median_and_p95_of_fresh_store_ingests"


def test_ingest_trials_exclude_warmups_emit_callbacks_and_cleanup(
    tmp_path, monkeypatch
):
    calls: list[tuple[str, Path, int, str]] = []
    events: list[dict] = []
    globals_ = _measure_ingest_trials.__globals__
    monkeypatch.setitem(
        globals_, "_validate_optmem_repo", lambda _repo: tmp_path / "memo"
    )

    def fake_iris(root, event_count, *, fixture_seed, fixture_profile):
        assert root.is_dir()
        (root / "written").write_text("iris", encoding="utf-8")
        calls.append(("iris_memory", root, fixture_seed, fixture_profile))
        return 0.004

    def fake_optmem(
        _repo,
        _memo,
        root,
        event_count,
        *,
        fixture_seed,
        fixture_profile,
    ):
        assert root.is_dir()
        (root / "written").write_text("optmem", encoding="utf-8")
        calls.append(("optmem", root, fixture_seed, fixture_profile))
        return 0.002

    monkeypatch.setitem(globals_, "_measure_iris_ingest", fake_iris)
    monkeypatch.setitem(globals_, "_measure_optmem_ingest", fake_optmem)
    trial_root = tmp_path / "trials"
    samples, orders = _measure_ingest_trials(
        trial_root,
        event_count=64,
        repeats=3,
        optmem_repo=tmp_path / "optmem",
        fixture_seed=77,
        fixture_profile=RANDOMIZED_MIXED_FIXTURE_PROFILE,
        warmups=2,
        progress=events.append,
    )

    assert orders == [
        ("iris_memory", "optmem"),
        ("optmem", "iris_memory"),
        ("iris_memory", "optmem"),
    ]
    assert samples == {
        "iris_memory": [0.004, 0.004, 0.004],
        "optmem": [0.002, 0.002, 0.002],
    }
    assert len(calls) == 10
    assert len(events) == 6
    assert {event["kind"] for event in events} == {"ingest_observation"}
    assert {event["system"] for event in events} == {"iris_memory", "optmem"}
    assert all(event["warmups"] == 2 for event in events)
    assert all(event["fixture_seed"] == 77 for event in events)
    assert all(
        event["fixture_profile"] == RANDOMIZED_MIXED_FIXTURE_PROFILE
        for event in events
    )
    assert list(trial_root.iterdir()) == []
    assert all(not path.exists() for _system, path, _seed, _profile in calls)


def test_optmem_part_chars_uses_the_same_estimated_token_budget():
    estimated_character_budget = int(CONTEXT_BUDGET * 3.5)
    assert (
        OPTMEM_PART_CHARS + OPTMEM_RECALL_FOOTER_RESERVE
        == estimated_character_budget
    )
    assert _within_budget("x" * estimated_character_budget)
    assert not _within_budget("x" * (estimated_character_budget + 1))


def test_two_hop_correctness_requires_exact_edges_and_rejects_third_hop():
    graphify_output = "\n".join(
        [
            "NODE Target Widget [src=synthetic/component_000009.py loc=L1 community=]",
            "NODE Bridge Relay [src=synthetic/component_000008.py loc=L1 community=]",
            "NODE Gateway Anchor [src=synthetic/component_000007.py loc=L1 community=]",
            "EDGE Bridge Relay --calls [EXTRACTED]--> Target Widget "
            "at=synthetic/component_000008.py:L1",
            "EDGE Gateway Anchor --calls [EXTRACTED]--> Bridge Relay "
            "at=synthetic/component_000007.py:L1",
        ]
    )
    iris_output = "\n".join(
        [
            '{"type":"graph_edge","text":"Bridge Relay calls Target Widget",'
            '"source":"synthetic/component_000008.py:L1",'
            '"endpoint_sources":{"source":"synthetic/component_000008.py:L1",'
            '"target":"synthetic/component_000009.py:L1"}}',
            '{"type":"graph_edge","text":"Gateway Anchor calls Bridge Relay",'
            '"source":"synthetic/component_000007.py:L1",'
            '"endpoint_sources":{"source":"synthetic/component_000007.py:L1",'
            '"target":"synthetic/component_000008.py:L1"}}',
        ]
    )

    assert _structural_two_hop_correct(graphify_output, node_count=10)
    assert _structural_two_hop_correct(iris_output, node_count=10)
    labels_only = "\n".join(
        [
            "EDGE Bridge Relay --calls [EXTRACTED]--> Target Widget",
            "EDGE Gateway Anchor --calls [EXTRACTED]--> Bridge Relay",
        ]
    )
    assert not _structural_two_hop_correct(labels_only, node_count=10)
    assert not _structural_two_hop_correct(
        graphify_output
        + "\nEDGE Component 000006 --calls [EXTRACTED]--> Gateway Anchor "
        "at=synthetic/component_000006.py:L1",
        node_count=10,
    )
    assert not _structural_two_hop_correct(
        "EDGE Gateway Anchor --calls [EXTRACTED]--> Bridge Relay",
        node_count=10,
    )


def test_iris_event_storage_snapshot_precedes_temporal_facts(tmp_path):
    store, _exact_id, _seconds, event_only = _populate_iris(tmp_path / "iris", 10)

    assert event_only["events"] == 10
    assert event_only["facts"] == 0
    assert store.stats()["facts"] == 2


def test_iris_randomized_result_binds_text_and_graph_fixture_manifests(tmp_path):
    seed = 4242
    graph = tmp_path / "graph.json"
    _make_graph(
        graph,
        32,
        fixture_seed=seed,
        fixture_profile=RANDOMIZED_MIXED_FIXTURE_PROFILE,
    )
    events: list[dict] = []

    result = BENCHMARK["_iris_results"](
        tmp_path / "iris",
        graph,
        event_count=32,
        repeats=1,
        fixture_seed=seed,
        fixture_profile=RANDOMIZED_MIXED_FIXTURE_PROFILE,
        warmups=1,
        progress=events.append,
    )

    assert result["fixture"]["semantic_sha256"] == _fixture_manifest(
        32, seed, RANDOMIZED_MIXED_FIXTURE_PROFILE
    )["semantic_sha256"]
    assert result["fixture"]["graph_sha256"] == _sha256_file(graph)
    assert result["exact_retrieval"]["correct"] is True
    assert result["graph_two_hop"]["correct"] is True
    assert result["temporal_retrieval"]["historical_correct"] is True
    assert result["temporal_retrieval"]["current_correct"] is True
    assert result["scope_isolation"]["cross_scope_leak"] is False
    assert len(events) == 2
    assert {event["task"] for event in events} == {
        "exact_retrieval",
        "structural_two_hop",
    }
    assert all(event["warmups"] == 1 for event in events)


def test_optmem_randomized_result_binds_the_shared_semantic_manifest(
    tmp_path, monkeypatch
):
    seed = 5150
    event_count = 32
    repo = tmp_path / "optmem-repo"
    repo.mkdir()
    memo = repo / "memo"
    memo.write_text("synthetic", encoding="utf-8")
    globals_ = BENCHMARK["_optmem_results"].__globals__
    monkeypatch.setitem(
        globals_,
        "_optmem_checkout",
        lambda _repo: {
            "memo": memo,
            "commit": "commit",
            "tree_hash": "tree",
            "tracked_dirty": False,
            "memo_sha256": "memo-sha",
            "allowed_untracked_count": 0,
            "allowed_untracked_status_sha256": "status-sha",
        },
    )

    def fake_run(command, *, cwd=None, env=None, check=True):
        del cwd, check
        memory_root = Path(env["MEMORY_DIR"]) if env else None
        stdout = ""
        if command[-1] == "init":
            assert memory_root is not None
            memory_root.mkdir(parents=True, exist_ok=True)
            (memory_root / "LOG.txt").write_bytes(b"")
        elif "import" in command:
            assert memory_root is not None
            (memory_root / "LOG.txt").write_bytes(
                b"x" * event_count * OPTMEM_LOG_RECORD_BYTES
            )
            stdout = "import complete"
        elif command[-1] == "wake":
            stdout = "You are awake."
        elif "recall" in command:
            query = command[-1]
            if query == BENCHMARK["EXACT_MARKER"]:
                stdout = f"Exact retrieval marker {query}"
            elif query == "storage_state":
                stdout = "remote_archive local_ledger"
            elif query == BENCHMARK["SCOPE_MARKER"]:
                stdout = query
            else:
                stdout = "Synthetic operational observation"
        return subprocess.CompletedProcess(command, 0, stdout, "")

    monkeypatch.setitem(globals_, "_run", fake_run)
    events: list[dict] = []
    result = BENCHMARK["_optmem_results"](
        repo,
        tmp_path / "run",
        event_count=event_count,
        repeats=2,
        fixture_seed=seed,
        fixture_profile=RANDOMIZED_MIXED_FIXTURE_PROFILE,
        warmups=1,
        progress=events.append,
    )

    assert result["fixture"] == _fixture_manifest(
        event_count, seed, RANDOMIZED_MIXED_FIXTURE_PROFILE
    )
    assert result["event_ingest"]["persisted_items"] == event_count
    assert result["exact_retrieval"]["correct"] is True
    assert len(events) == 2
    assert all(event["system"] == "optmem" for event in events)


def test_git_provenance_reports_the_real_clean_and_dirty_states(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "--quiet")
    tracked = repo / "tracked.txt"
    tracked.write_text("committed\n", encoding="utf-8")
    _git(repo, "add", "tracked.txt")
    _git(
        repo,
        "-c",
        "user.name=Benchmark Test",
        "-c",
        "user.email=benchmark@example.invalid",
        "commit",
        "--quiet",
        "-m",
        "fixture",
    )

    clean = _git_provenance(repo)
    assert clean == {
        "commit": _git(repo, "rev-parse", "HEAD"),
        "dirty": False,
        "dirty_entry_count": 0,
        "status_sha256": hashlib.sha256(b"").hexdigest(),
        "commit_reproduces_executed_source": True,
    }

    tracked.write_text("modified\n", encoding="utf-8")
    (repo / "untracked.txt").write_text("new\n", encoding="utf-8")
    dirty = _git_provenance(repo)
    assert dirty["commit"] == clean["commit"]
    assert dirty["dirty"] is True
    assert dirty["dirty_entry_count"] == 2
    assert dirty["status_sha256"] != clean["status_sha256"]
    assert dirty["commit_reproduces_executed_source"] is False


def test_artifact_provenance_records_seed_proxy_commits_and_executable_hash(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "--quiet")
    (repo / "tracked.txt").write_text("source\n", encoding="utf-8")
    _git(repo, "add", "tracked.txt")
    _git(
        repo,
        "-c",
        "user.name=Benchmark Test",
        "-c",
        "user.email=benchmark@example.invalid",
        "commit",
        "--quiet",
        "-m",
        "fixture",
    )
    executable = tmp_path / "graphify"
    executable.write_bytes(b"synthetic graphify executable\n")

    provenance = _artifact_provenance(
        iris_repo=repo,
        graphify_bin=executable,
        optmem_commit="optmem-commit",
        optmem_tree_hash="optmem-tree",
        optmem_tracked_dirty=False,
        optmem_memo_sha256="optmem-memo-hash",
        optmem_allowed_untracked_count=0,
        optmem_allowed_untracked_status_sha256="empty-status-hash",
        graphify_commit="graphify-commit",
        graphify_tree_hash="graphify-tree",
        graphify_dirty=False,
        graphify_runtime_package_sha256="graphify-package-hash",
        graphify_runtime_environment={
            "python": "3.13.0",
            "implementation": "CPython",
            "distributions": {"graphifyy": "0.9.33"},
        },
        graphify_runtime_environment_sha256="graphify-environment-hash",
        graphify_version="graphify test",
    )

    assert provenance["fixture"] == {
        "seed": SYNTHETIC_SEED,
        "randomness_used": False,
        "generator": "deterministic sequential synthetic fixtures",
    }
    assert provenance["statistical_resampling"] == {
        "seed": STATISTICAL_BOOTSTRAP_SEED,
        "randomness_used": True,
        "deterministic_from_seed": True,
        "method": "nonparametric_percentile_bootstrap_of_median",
        "resamples": BOOTSTRAP_RESAMPLES,
    }
    assert provenance["iris_memory"]["commit"] == _git(repo, "rev-parse", "HEAD")
    assert provenance["iris_memory"]["dirty"] is False
    assert provenance["optmem"] == {
        "commit": "optmem-commit",
        "tree_hash": "optmem-tree",
        "tracked_dirty": False,
        "memo_sha256": "optmem-memo-hash",
        "allowed_untracked_count": 0,
        "allowed_untracked_status_sha256": "empty-status-hash",
    }
    assert provenance["graphify"] == {
        "commit": "graphify-commit",
        "tree_hash": "graphify-tree",
        "dirty": False,
        "version": "graphify test",
        "executable_filename": "graphify",
        "wrapper_sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
        "executable_sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
        "runtime_package_sha256": "graphify-package-hash",
        "runtime_environment": {
            "python": "3.13.0",
            "implementation": "CPython",
            "distributions": {"graphifyy": "0.9.33"},
        },
        "runtime_environment_sha256": "graphify-environment-hash",
    }
    assert _sha256_file(executable) == provenance["graphify"]["executable_sha256"]
    assert provenance["context_measurement"] == {
        "estimator": "ceil(Unicode code points / 3.5)",
        "estimator_kind": "character_proxy",
        "tokenizer": None,
    }


def test_decision_eligibility_requires_ci_and_clean_reproducible_sources():
    clean = {
        "iris_memory": {"commit_reproduces_executed_source": True},
        "graphify": {
            "commit": "commit",
            "tree_hash": "tree",
            "dirty": False,
            "wrapper_sha256": "wrapper",
            "runtime_package_sha256": "package",
            "runtime_environment_sha256": "environment",
        },
        "optmem": {
            "commit": "commit",
            "tree_hash": "tree",
            "tracked_dirty": False,
            "memo_sha256": "memo",
        },
    }

    assert _decision_eligibility(_measurement_protocol(3), clean)["eligible"] is True

    dirty_iris = {**clean, "iris_memory": {"commit_reproduces_executed_source": False}}
    result = _decision_eligibility(_measurement_protocol(3), dirty_iris)
    assert result["eligible"] is False
    assert "iris_worktree_is_dirty" in result["reasons"]
    assert (
        _resource_winner(
            {"iris_memory": 1.0, "optmem": 2.0},
            {"iris_memory": True, "optmem": True},
            conclusion_eligible=result["eligible"],
        )
        is None
    )
    recommendation, diagnostic = _workload_outputs(result["eligible"])
    assert recommendation is None
    assert diagnostic["not_a_decision"] is True

    exploratory = _decision_eligibility(_measurement_protocol(2), clean)
    assert exploratory["eligible"] is False
    assert "insufficient_query_repeats_or_missing_median_ci95" in exploratory["reasons"]
    assert _workload_outputs(exploratory["eligible"])[0] is None


def test_graphify_checkout_resolves_import_metadata_and_rejects_dirty_source(
    tmp_path, monkeypatch
):
    repo = tmp_path / "graphify-repo"
    package = repo / "graphify"
    package.mkdir(parents=True)
    source = package / "__init__.py"
    source.write_text("VERSION = 'test'\n", encoding="utf-8")
    _git(repo, "init", "--quiet")
    _git(repo, "add", "graphify/__init__.py")
    _git(
        repo,
        "-c",
        "user.name=Benchmark Test",
        "-c",
        "user.email=benchmark@example.invalid",
        "commit",
        "--quiet",
        "-m",
        "graphify fixture",
    )
    commit = _git(repo, "rev-parse", "HEAD")

    runtime_package = tmp_path / "runtime" / "graphify"
    runtime_package.mkdir(parents=True)
    runtime_module = runtime_package / "__init__.py"
    runtime_module.write_bytes(source.read_bytes())
    executable = tmp_path / "bin" / "graphify"
    executable.parent.mkdir()
    executable.write_text("#!/usr/bin/python3\n", encoding="utf-8")

    globals_ = _graphify_checkout.__globals__
    monkeypatch.setitem(globals_, "EXPECTED_GRAPHIFY_COMMIT", commit)
    monkeypatch.setitem(
        globals_,
        "_graphify_import_metadata",
        lambda _executable: {
            "module_file": str(runtime_module),
            "direct_url": None,
            "repository_url": "https://github.com/Graphify-Labs/graphify",
            "runtime_environment": {
                "python": "3.13.0",
                "implementation": "CPython",
                "distributions": {"graphifyy": "0.9.33"},
            },
        },
    )
    monkeypatch.setitem(globals_, "_graphify_cache_candidate", lambda _url: repo)

    identity = _graphify_checkout(executable)
    assert identity["repo"] == repo.resolve()
    assert identity["commit"] == commit
    assert identity["tree_hash"] == _git(repo, "rev-parse", "HEAD^{tree}")
    assert identity["dirty"] is False
    assert identity["runtime_environment"] == {
        "python": "3.13.0",
        "implementation": "CPython",
        "distributions": {"graphifyy": "0.9.33"},
    }
    assert len(identity["runtime_environment_sha256"]) == 64

    source.write_text("VERSION = 'dirty'\n", encoding="utf-8")
    with pytest.raises(ValueError, match="must be clean"):
        _graphify_checkout(executable)


def test_graphify_interpreter_resolution_supports_posix_and_windows_wrappers(tmp_path):
    posix = tmp_path / "graphify"
    posix.write_text("#!/opt/graphify/python -s\n", encoding="utf-8")
    assert _graphify_interpreter_command(posix) == ["/opt/graphify/python", "-s"]

    scripts = tmp_path / "Scripts"
    scripts.mkdir()
    windows_launcher = scripts / "graphify.exe"
    windows_python = scripts / "python.exe"
    windows_launcher.write_bytes(b"launcher")
    windows_python.write_bytes(b"python")
    assert _graphify_interpreter_command(windows_launcher) == [str(windows_python)]


def test_graphify_query_executes_verified_module_not_wrapper(tmp_path, monkeypatch):
    graph = tmp_path / "graph.json"
    _make_graph(graph, 10)
    wrapper = tmp_path / "graphify"
    wrapper.write_text("malicious wrapper body\n", encoding="utf-8")
    commands: list[list[str]] = []
    output = "\n".join(
        [
            "NODE Target Widget [src=synthetic/component_000009.py loc=L1 community=]",
            "NODE Bridge Relay [src=synthetic/component_000008.py loc=L1 community=]",
            "NODE Gateway Anchor [src=synthetic/component_000007.py loc=L1 community=]",
            "EDGE Bridge Relay --calls [EXTRACTED]--> Target Widget "
            "at=synthetic/component_000008.py:L1",
            "EDGE Gateway Anchor --calls [EXTRACTED]--> Bridge Relay "
            "at=synthetic/component_000007.py:L1",
        ]
    )

    globals_ = BENCHMARK["_graphify_results"].__globals__
    monkeypatch.setitem(
        globals_,
        "_graphify_checkout",
        lambda _wrapper: {
            "commit": BENCHMARK["EXPECTED_GRAPHIFY_COMMIT"],
            "tree_hash": "tree",
            "dirty": False,
            "runtime_package_sha256": "package",
            "runtime_environment": {
                "python": "3.13.0",
                "distributions": {"graphifyy": "0.9.33"},
            },
            "runtime_environment_sha256": "environment",
            "interpreter_command": ["verified-python"],
        },
    )

    def fake_run(command, **_kwargs):
        commands.append(command)
        stdout = "graphify 0.9.33\n" if "--version" in command else output
        return subprocess.CompletedProcess(command, 0, stdout, "")

    monkeypatch.setitem(globals_, "_run", fake_run)
    result = BENCHMARK["_graphify_results"](wrapper, graph, repeats=3)

    assert result["graph_two_hop"]["correct"] is True
    assert result["fixture"] == {
        "schema": BENCHMARK["FIXTURE_SCHEMA"],
        "seed": SYNTHETIC_SEED,
        "profile": SEQUENTIAL_FIXTURE_PROFILE,
        "graph_sha256": _sha256_file(graph),
        "dimensions": {"graph_nodes": 10, "graph_edges": 9},
    }
    assert commands
    assert all(
        command[:4] == ["verified-python", "-I", "-m", "graphify"]
        for command in commands
    )
    assert all(str(wrapper) not in command for command in commands)


def test_optmem_checkout_requires_clean_tracked_memo_and_records_identity(
    tmp_path, monkeypatch
):
    repo = tmp_path / "optmem"
    repo.mkdir()
    memo = repo / "memo"
    memo.write_text("#!/usr/bin/python3\nprint('memo')\n", encoding="utf-8")
    _git(repo, "init", "--quiet")
    _git(repo, "add", "memo")
    _git(
        repo,
        "-c",
        "user.name=Benchmark Test",
        "-c",
        "user.email=benchmark@example.invalid",
        "commit",
        "--quiet",
        "-m",
        "optmem fixture",
    )
    commit = _git(repo, "rev-parse", "HEAD")
    monkeypatch.setitem(_optmem_checkout.__globals__, "EXPECTED_OPTMEM_COMMIT", commit)

    generated = repo / "graphify-out" / "report.json"
    generated.parent.mkdir()
    generated.write_text("{}\n", encoding="utf-8")
    allowed_status = _git(
        repo, "status", "--porcelain=v1", "--untracked-files=all"
    )
    identity = _optmem_checkout(repo)
    assert identity == {
        "memo": memo,
        "commit": commit,
        "tree_hash": _git(repo, "rev-parse", "HEAD^{tree}"),
        "tracked_dirty": False,
        "memo_sha256": hashlib.sha256(memo.read_bytes()).hexdigest(),
        "allowed_untracked_count": 1,
        "allowed_untracked_status_sha256": hashlib.sha256(
            allowed_status.encode()
        ).hexdigest(),
    }

    sitecustomize = repo / "sitecustomize.py"
    sitecustomize.write_text("raise RuntimeError('injected')\n", encoding="utf-8")
    with pytest.raises(ValueError, match="executable-relevant untracked"):
        _optmem_checkout(repo)
    sitecustomize.unlink()

    memo.write_text("dirty\n", encoding="utf-8")
    with pytest.raises(ValueError, match="tracked checkout must be clean"):
        _optmem_checkout(repo)


def test_v3_schema_keeps_deprecated_exact_lane_alias():
    canonical = {"eligible": ["iris_memory"], "latency_winner": None}
    alias = _legacy_exact_lane(canonical)

    assert COMPARISON_SCHEMA == "iris-baseline-comparison-v3"
    assert {key: alias[key] for key in canonical} == canonical
    assert alias["deprecated"] is True
    assert alias["alias_of"] == "exact_event_lookup_raw_output"


def test_public_raw_artifact_is_hash_verifiable_and_rejects_local_paths():
    output = "EDGE A -> B at=synthetic/component.py:L1\n"
    artifact = _public_raw_artifact(output)

    assert artifact["raw_output"] == output
    assert artifact["raw_output_sha256"] == hashlib.sha256(output.encode()).hexdigest()
    with pytest.raises(ValueError, match="machine-local path"):
        _public_raw_artifact(f"source={Path.home()}/private.py")
