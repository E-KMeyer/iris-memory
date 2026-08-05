#!/usr/bin/env python3
"""Deterministic correctness/performance smoke benchmark for Iris Memory."""

from __future__ import annotations

import argparse
import json
import math
import platform
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from iris_memory import MemoryStore, __version__
from iris_memory.adapters import import_graphify
from iris_memory.context import ContextAssembler
from iris_memory.retrieval import HybridRetriever


def _git_state() -> dict[str, str | bool | None]:
    root = Path(__file__).resolve().parents[1]

    def run(*args: str) -> str | None:
        result = subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return result.stdout.strip() if result.returncode == 0 else None

    commit = run("rev-parse", "HEAD")
    status = run("status", "--porcelain")
    return {"commit": commit, "dirty": bool(status) if status is not None else None}


def _environment() -> dict:
    return {
        "iris_memory": __version__,
        "python": sys.version.split()[0],
        "sqlite": sqlite3.sqlite_version,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor() or None,
        "git": _git_state(),
        "token_estimator": "ceil(unicode_characters/3.5)",
        "seed": 0,
    }


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(fraction * len(ordered)) - 1)]


def _graph(path: Path) -> None:
    path.write_text(
        json.dumps(
            {
                "directed": True,
                "multigraph": True,
                "graph": {"built_at_commit": "synthetic"},
                "nodes": [
                    {"id": "index", "label": "Structural index", "file_type": "artifact"},
                    {"id": "catalog", "label": "Catalog Alpha", "file_type": "artifact"},
                    {"id": "entry", "label": "UX entry", "file_type": "concept"},
                ],
                "links": [
                    {
                        "source": "index",
                        "target": "catalog",
                        "relation": "locates",
                        "confidence": "EXTRACTED",
                    },
                    {
                        "source": "catalog",
                        "target": "entry",
                        "relation": "contains",
                        "confidence": "EXTRACTED",
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def run(event_count: int, repeats: int, root: Path) -> dict:
    store = MemoryStore.create(root)
    started = time.perf_counter()
    for index in range(event_count):
        store.append_event(
            f"Evento operacional {index}: verificação incremental concluída.",
            project="demo",
            kind="observation",
            source_uri=f"synthetic://event/{index}",
        )
    store.add_fact(
        "Project Atlas",
        "active storage",
        "remote archive",
        project="demo",
        valid_from="2026-01-01",
    )
    store.add_fact(
        "Project Atlas",
        "active storage",
        "local ledger",
        project="demo",
        valid_from="2026-08-05",
    )
    store.append_event(
        "Checksum operacional abcdef0123456789 verificado.",
        project="demo",
        kind="artifact_index",
        source_uri="artifact://catalog/checksum",
        importance=1.0,
    )
    store.append_event(
        "Project Atlas active storage LEAK-SENTINEL",
        project="other-project",
        kind="scope_probe",
    )
    graph_path = root / "graph.json"
    _graph(graph_path)
    import_graphify(store, graph_path, project="demo")
    ingest_seconds = time.perf_counter() - started

    cases = [
        {
            "name": "graph_two_hop",
            "query": "Where is the UX entry?",
            "expected": "Structural index",
            "forbidden": "LEAK-SENTINEL",
            "required_type": "graph_node",
            "as_of": None,
            "graph_depth": 2,
            "must_fail_without_graph_expansion": True,
        },
        {
            "name": "historical_fact",
            "query": "active storage Project Atlas",
            "expected": "remote archive",
            "forbidden": "local ledger",
            "required_type": "fact",
            "as_of": "2026-06-01",
            "graph_depth": 0,
        },
        {
            "name": "current_fact",
            "query": "active storage Project Atlas",
            "expected": "local ledger",
            "forbidden": "remote archive",
            "required_type": "fact",
            "as_of": "2026-08-06",
            "graph_depth": 0,
        },
        {
            "name": "exact_hash",
            "query": "abcdef0123456789",
            "expected": "abcdef0123456789",
            "forbidden": "LEAK-SENTINEL",
            "required_type": "event",
            "as_of": None,
            "graph_depth": 0,
        },
    ]
    retriever = HybridRetriever(store)
    assembler = ContextAssembler(retriever)
    cold_latencies: list[float] = []
    warm_latencies: list[float] = []
    context_tokens: list[int] = []
    passed = 0
    details: list[dict] = []
    for case in cases:
        query = str(case["query"])
        kwargs = {
            "project": "demo",
            "as_of": case["as_of"],
            "limit": 20,
            "graph_depth": case["graph_depth"],
        }
        cold_started = time.perf_counter()
        hits = retriever.search(query, **kwargs)
        cold_ms = (time.perf_counter() - cold_started) * 1_000
        cold_latencies.append(cold_ms)

        case_warm: list[float] = []
        for _ in range(repeats):
            warm_started = time.perf_counter()
            hits = retriever.search(query, **kwargs)
            case_warm.append((time.perf_counter() - warm_started) * 1_000)
        warm_latencies.extend(case_warm)

        expected_hits = [
            hit
            for hit in hits
            if str(case["expected"]).casefold() in hit.text.casefold()
            and hit.doc_type == case["required_type"]
        ]
        forbidden_found = any(
            str(case["forbidden"]).casefold() in hit.text.casefold() for hit in hits
        )
        ablation_passed = True
        if case.get("must_fail_without_graph_expansion"):
            ablated = retriever.search(
                query,
                project="demo",
                as_of=case["as_of"],
                limit=20,
                graph_depth=0,
            )
            ablation_passed = not any(
                str(case["expected"]).casefold() in hit.text.casefold() for hit in ablated
            )
        case_passed = bool(expected_hits) and not forbidden_found and ablation_passed
        passed += int(case_passed)
        pack = assembler.assemble(
            query,
            project="demo",
            as_of=case["as_of"],
            budget_tokens=1_024,
            graph_depth=int(case["graph_depth"]),
        )
        context_tokens.append(pack.estimated_tokens)
        details.append(
            {
                "name": case["name"],
                "query": query,
                "as_of": case["as_of"],
                "expected": case["expected"],
                "forbidden": case["forbidden"],
                "required_type": case["required_type"],
                "passed": case_passed,
                "graph_ablation_passed": ablation_passed,
                "expected_evidence_ids": [hit.doc_id for hit in expected_hits],
                "top_evidence": [
                    {"type": hit.doc_type, "id": hit.doc_id, "text": hit.text} for hit in hits[:5]
                ],
                "latency_ms_cold": cold_ms,
                "latency_ms_warm_median": statistics.median(case_warm),
                "context_estimated_tokens": pack.estimated_tokens,
            }
        )

    operational_storage = store.stats()
    with store._connect() as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    checkpointed_storage = store.stats()
    return {
        "schema": "iris-synthetic-benchmark-v2",
        "environment": _environment(),
        "configuration": {
            "synthetic_events": event_count,
            "warm_repeats": repeats,
            "candidate_limit": 80,
            "result_limit": 20,
            "context_estimated_token_budget": 1_024,
        },
        "events": checkpointed_storage["events"],
        "cases_passed": passed,
        "cases_total": len(cases),
        "ingest_seconds": ingest_seconds,
        "storage_operational_bytes": operational_storage["storage_bytes"],
        "storage_checkpointed_bytes": checkpointed_storage["storage_bytes"],
        "latency_ms_cold_median": statistics.median(cold_latencies),
        "latency_ms_warm_p50": _percentile(warm_latencies, 0.50),
        "latency_ms_warm_p95": _percentile(warm_latencies, 0.95),
        "latency_ms_warm_p99": _percentile(warm_latencies, 0.99),
        "context_estimated_tokens_mean": statistics.mean(context_tokens),
        "details": details,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", type=int, default=1_000)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--out")
    args = parser.parse_args()
    if args.events < 1 or args.repeats < 1:
        parser.error("--events and --repeats must be positive")

    with tempfile.TemporaryDirectory(prefix="iris-bench-") as temp:
        result = run(args.events, args.repeats, Path(temp) / "store")
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        output = Path(args.out)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if result["cases_passed"] == result["cases_total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
