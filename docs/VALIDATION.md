# Validation record

Validation date: 2026-08-05. This records local evidence for experimental
`0.2.0`; it is not a production certification.

## Frozen upstreams

- Graphify `4e7e6b1f7e0df10ed07d5f28f9189bbde42940f1`, package `0.9.33`;
- OptMem `1fb164cf39028047781f72ac3bb1e5a691c1dcb0`.

Exact metadata is in `research-sources.lock.json`; interpretation is in
`SOURCE_AUDIT.md`.

## Local gates

```text
uv lock --check       passed
ruff check .          passed
pytest                34 passed
uv build              wheel and source distribution built
clean wheel install   init/add/search/forget/verify passed
```

Covered regressions include:

- 64 concurrent appenders and chain/checkpoint verification;
- immutable envelopes and hash-bound payloads;
- audited text/source/metadata redaction and direct-delete rejection;
- redaction-driven fact, FTS, and summary invalidation;
- atomic/idempotent fact creation, corroboration, and project scope;
- timezone normalization, historical/current facts, and retrograde rejection;
- future/superseded evidence exclusion;
- semantic-backend cross-project injection;
- context overflow under the documented estimator;
- malformed/dangling Graphify input, rollback, identity shrink guard, parallel
  edge preservation, source commit fields, and stale learning;
- OptMem append growth, full preflight, invalid dates, and rewrite detection;
- summary configuration invalidation, cache reuse, corruption, and FTS repair.

## Graphify self-analysis

Graphify `0.9.33` generated a local, ignored navigation artifact without a
model/API call:

- 266 supplied nodes and 603 raw edges;
- 69 dangling endpoint edge occurrences;
- 23 same-endpoint groups that a simple graph could collapse;
- no exact duplicate edges;
- a cross-module query connected `MemoryStore`, `Redaction`,
  `HybridRetriever`, `GraphifyImport`, the CLI, schema, and tests;
- Graphify's local token estimator reported 14,700 corpus words, about 5,600
  tokens per sample query, and 3.5x reduction versus its naive estimate.

These figures are diagnostics for this revision, not stable product claims.
`graphify-out/` is intentionally ignored.

## Synthetic smoke benchmark

Command:

```bash
uv run python benchmarks/run_synthetic.py --events 1000 --repeats 20
```

Environment: Python 3.13.13, SQLite 3.53.1, Linux x86-64.

| Check | Result |
|---|---:|
| isolated cases | 4/4 passed |
| total ledger events | 1,004 |
| ingest time | 0.815 s |
| warm p50 | 1.19 ms |
| warm p95 | 3.95 ms |
| warm p99 | 7.36 ms |
| checkpointed storage | 1,347,584 bytes |
| mean context estimate | 231.5 tokens |

Cases cover a graph-only two-hop result with zero-depth ablation, historical
fact, current fact, exact hash, and forbidden cross-project evidence. Machine
load and filesystem cache affect timing. This is a regression smoke test, not
evidence that Iris Memory beats either research baseline.

## Packaging and publication gates

The source distribution contains only source, tests, synthetic benchmark,
documentation, notices, and packaging metadata. A wheel installed into a new
virtual environment successfully executed the complete
`init → add → search → forget → verify` flow. Generated graphs, virtual
environments, distributions, local databases, and benchmark result files are
excluded from repository history.
