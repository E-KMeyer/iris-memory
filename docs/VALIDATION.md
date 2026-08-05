# Validation record

Validation date: 2026-08-05. This is local engineering evidence for
experimental `0.2.0`, not a production certification or a universal memory
ranking.

## Frozen upstreams

- Graphify commit `4e7e6b1f7e0df10ed07d5f28f9189bbde42940f1`, package
  `0.9.33`;
- OptMem commit `1fb164cf39028047781f72ac3bb1e5a691c1dcb0`.

Exact metadata is in [`research-sources.lock.json`](../research-sources.lock.json);
the clean-room interpretation is in [`SOURCE_AUDIT.md`](SOURCE_AUDIT.md).

## Local release gates

The final code gates were executed on Linux x86-64 with Python `3.13.13` and
SQLite `3.53.1`:

```text
uv lock --check                                      passed
uv run ruff check .                                  passed
uv run pytest                                        131 passed
uv run python benchmarks/run_synthetic.py \
  --events 100 --repeats 2                           4/4 cases passed
uv build                                              wheel + sdist built
clean wheel install                                  passed
browser verification at 1600×1000                   passed
```

The 131 tests cover, among other regressions:

- atomic batch prevalidation, one-transaction durability, chain order,
  checkpoint/FTS rollback and contiguous concurrent sequence ranges;
- immutable envelopes, hash-bound private payloads and audited redaction;
- replay-safe OptMem tombstones, append growth, rewrite/truncation rejection,
  legacy ambiguity and all-or-none import;
- temporal fact truth, project isolation, bounded context, exact two-hop graph
  depth and endpoint citations;
- Graphify import identity, shrink detection, malformed/dangling input and
  transactional projection rollback;
- benchmark correctness gates, raw observations, deterministic bootstrap CI95,
  raw-output hashes, exact sweep coordinates and displayed-metric binding;
- dirty/changing source rejection for Iris, Graphify and OptMem;
- dashboard SSE/HTTP behavior, cross-origin and media-type rejection, and
  PID-to-health-port lifecycle safety.

The exact published tree at commit
`a521913886e3de0183764e05764762f71e05a4f2` also passed the full
[GitHub Actions run 31048843186](https://github.com/E-KMeyer/iris-memory/actions/runs/31048843186):
the package job and all six test jobs across Windows, Ubuntu and macOS on
Python 3.10 and 3.14. A Windows-only failure in predecessor commits was traced
to probing a PID with `os.kill(pid, 0)` before establishing a trusted `/proc`
identity. The final implementation fails closed before that probe, and its
regression test requires that no signal is attempted when identity is
unavailable.

## Decision-grade comparison artifacts

The public schema-v3 artifacts were generated from clean Iris commit
`ac3549edf669d1e94cc9ea5457c961e39085c6bc`. They contain synthetic data only,
all timing observations, deterministic bootstrap intervals, raw outputs and
digests, plus commit/tree/runtime provenance:

| Workload | Artifact | SHA-256 |
| --- | --- | --- |
| 1,000 events + 1,000 nodes; 7 repetitions | [`comparison-v3-1k.json`](benchmark-artifacts/comparison-v3-1k.json) | `aff4ab05c937d12cb1758c0ca49117d34e2572815070a6ed27ffd11296a9f8a0` |
| 10,000 events + 10,000 nodes; 15 repetitions | [`comparison-v3-10k.json`](benchmark-artifacts/comparison-v3-10k.json) | `c6b844ee69c2ce2e6977cf497f0405c200fb946f330025fc84df3db566347822` |

Both artifacts are decision-eligible under their frozen protocol. Iris passes
all six post-projection operational gates; OptMem and Graphify each pass two.
The resource result remains a Pareto set: OptMem leads the minimal-log lane,
Graphify uses the least structural context, and Iris is the only candidate that
completes temporal, scoped, atomic and audited operational-memory work. Exact
numbers and limitations are in
[`COMPARATIVE_BENCHMARK.md`](COMPARATIVE_BENCHMARK.md).

The independent-system dashboard adds native structural extraction as an
eighth gate. The measured state is Iris `7/8`, OptMem `3/8`, Graphify `3/8`;
none is declared independently complete. This is intentionally separate from
the recommended Iris-ledger plus Graphify-projection architecture.

## Live dashboard verification

A real local run used 10 events, 3 graph nodes, 3 query repetitions and the
collapsed single valid load point. The evidence audit returned `valid: true`:
the expected coordinate, every observation, sample count, deterministic CI95,
raw-output digest, readiness gate, qualification flag and displayed chart value
matched. On a clean source tree its global decision was `gap`, not a winner.

Playwright then verified the completed result at `1600×1000`:

- the protocol was visibly valid and the global 8-gate decision was present;
- seven metric tabs and eight SVGs (seven live plus one analysis chart) rendered;
- unsupported work displayed `N/D`;
- non-equivalent total storage and asymmetric-process ingestion stayed
  diagnostic, with no position;
- exact-latency context disclosed the rich-JSON versus raw-line asymmetry;
- no console/page/request errors or horizontal overflow occurred.

The server was stopped after validation. The UI test is deterministic and uses
no CDN or external media.

## Synthetic regression smoke

The required `100`-event/`2`-repeat smoke ran on clean commit
`6cf28f4b4eee932b0019fd73c958e35671a9f3f2`:

| Check | Observation |
| --- | ---: |
| isolated cases | 4/4 passed |
| total ledger events | 104 |
| ingest elapsed | 0.0613 s |
| warm p50 / p95 / p99 | 0.858 / 3.313 / 3.313 ms |
| checkpointed storage | 356,352 bytes |
| mean context proxy | 182.5 |

The cases cover exact hash retrieval, historical/current truth, scoped
two-hop structural evidence and graph ablation. Timings are machine-load and
cache sensitive; this smoke is a regression gate, not cross-system evidence.

## Graphify self-analysis

Graphify `0.9.33` refreshed the ignored local navigation graph from commit
`6cf28f4b` without a model/API call:

- 70 files and approximately 85,244 corpus words;
- 688 nodes, 1,364 edges and 52 communities;
- 93% extracted, 7% inferred and 0% ambiguous edges;
- no import cycles;
- the efficiency query connected `_measurement_evidence_audit`,
  `_series_metric_errors`, `_paired_sweep`, source/runtime provenance, the
  dashboard, both baseline adapters and their tests.

These figures describe that source revision and are not stable product
performance claims. `graphify-out/` remains local and ignored.

## Packaging and publication

`uv build` produced both `iris_memory-0.2.0-py3-none-any.whl` and the source
distribution. A fresh virtual environment installed the wheel and passed
`init → add → search → forget → search → verify`; the forgotten payload no
longer appeared and the chain remained valid.

The source distribution contains the two reviewed schema-v3 JSON artifacts and
their manifest. Ad-hoc outputs under `benchmark-results/`, generated graphs,
virtual environments, local databases, captures and build products remain
ignored.

## Remaining decision gates

Current evidence does not measure public long-memory answer quality, CPU time,
peak RAM, energy, concurrency under load, maintenance effort or production
model/API cost. The next ranking gate is the frozen public-dataset matrix in
[`BENCHMARKS.md`](BENCHMARKS.md): Recall@k/MRR/nDCG, temporal and citation
accuracy, stale-fact rate, tokens and cost per correct answer, CPU/RAM,
cold-cache latency and confidence intervals.
