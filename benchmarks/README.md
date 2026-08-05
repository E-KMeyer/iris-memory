# Benchmarks

`run_synthetic.py` is a deterministic smoke benchmark. Its isolated checks
cover exact hashes, historical/current facts, cross-project negatives and a
two-hop graph case that must fail when graph expansion is disabled. It records
evidence IDs/types, cold and warm latency, environment/commit, operational and
checkpointed storage, and the estimated context-token count.

```bash
uv run python benchmarks/run_synthetic.py --events 1000 --repeats 5
```

It is still not evidence of general memory quality or a baseline comparison.
The planned evaluation matrix in
[`docs/BENCHMARKS.md`](../docs/BENCHMARKS.md) freezes the reader model,
embedder, token budget, commits and datasets before comparing OptMem, Graphify
and Iris Memory.

## Frozen baseline comparison

`compare_baselines.py` runs the same deterministic operational probes against
Iris Memory, OptMem at commit
`1fb164cf39028047781f72ac3bb1e5a691c1dcb0`, and Graphify `0.9.33`. Each timed
query starts a new CLI process. Unsupported capabilities are recorded as
unsupported instead of being treated as fast successes.

Event ingestion uses Iris's public in-process atomic batch API and OptMem's
official CLI import, and records that boundary explicitly. Both acknowledge one
durable bulk operation; only Iris provides an all-or-none transaction. Fresh
stores run in alternating order and report median/p95. The output distinguishes
Iris's atomicity,
hash/FTS readiness and event-only storage from OptMem's raw fixed-width log.

```bash
uv run python benchmarks/compare_baselines.py \
  --events 10000 \
  --graph-nodes 10000 \
  --repeats 15 \
  --optmem-repo /path/to/VictorTaelin/OptMem \
  --graphify-bin .venv/bin/graphify \
  --out benchmark-results/comparison-10k.json
```

The workload covers exact retrieval, historical/current facts, project-scope
isolation, two-hop structural traversal, bounded context and audited
redaction. Schema v3 first qualifies mandatory capabilities and then reports a
Pareto envelope for throughput, storage, atomicity, latency and estimated
context use under the same 512-token character proxy; it deliberately emits no
universal weighted score. It includes every raw timing observation,
deterministic bootstrap CI95, exact raw output plus digest, and verified source
and runtime provenance. Dirty or exploratory runs emit no resource winner or
recommendation. The measured 2026-08-05 run and interpretation are documented in
[`docs/COMPARATIVE_BENCHMARK.md`](../docs/COMPARATIVE_BENCHMARK.md).

The decision-grade 1k and 10k raw JSON artifacts are published under
[`docs/benchmark-artifacts/`](../docs/benchmark-artifacts/). Keep ad-hoc reruns
outside version control under `benchmark-results/` until their provenance and
interpretation have been reviewed.
