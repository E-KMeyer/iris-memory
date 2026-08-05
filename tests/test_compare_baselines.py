from __future__ import annotations

import json
import runpy
from pathlib import Path

BENCHMARK = runpy.run_path(
    str(Path(__file__).parents[1] / "benchmarks" / "compare_baselines.py")
)
_make_graph = BENCHMARK["_make_graph"]
_percentile = BENCHMARK["_percentile"]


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


def test_percentile_uses_nearest_rank():
    assert _percentile([4.0, 1.0, 3.0, 2.0], 0.95) == 4.0
