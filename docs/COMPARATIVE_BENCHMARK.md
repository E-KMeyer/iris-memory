# Comparative efficiency benchmark

Status: measured and remeasured after the graph-import optimization on
2026-08-05; suitable for an architecture decision, not a claim of universal
memory quality.

## Decision

Use **Iris Memory as the canonical operational ledger** and **Graphify as a
replaceable structural projection**. Keep the OptMem adapter for migration and
experimentation, but do not use OptMem as IRIS's authoritative memory.

This is not a single-score victory. OptMem is the smallest and fastest raw
append-log baseline. Graphify emits the most compact structural answer. Iris
Memory is the only evaluated system that passes every capability required by
the operational workload.

## Frozen inputs

- Iris Memory `0.2.0`, repository state containing
  `benchmarks/compare_baselines.py`;
- OptMem commit `1fb164cf39028047781f72ac3bb1e5a691c1dcb0`;
- Graphify `0.9.33`;
- Python `3.13.13`, SQLite `3.53.1`, Linux x86-64;
- deterministic synthetic data, no private data and no model calls;
- warm filesystem cache, but a fresh CLI process for every timed query.

Two scales were run: 1,000 events plus a 1,000-node/999-edge chain with seven
query repetitions; and 10,000 events plus a 10,000-node/9,999-edge chain with
15 repetitions.

## Functional result

| Required capability | Iris Memory | OptMem | Graphify |
| --- | ---: | ---: | ---: |
| Exact retrieval | pass | pass | pass for graph labels |
| Historical and current fact | pass | unsupported | unsupported |
| Project-scope isolation | pass | unsupported | unsupported |
| Two-hop graph traversal | pass | unsupported | pass |
| Bounded context | pass | pass | pass |
| Audited payload redaction | pass | unsupported | unsupported |
| **Total operational gates** | **6/6** | **2/6** | **3/6** |

OptMem returned the obsolete and current values together, returned a marker
from another project scope, and could not make `wake` ready without its pending
compression/summarization stage. Its `forget` operation removes summaries, not
the raw append log. Iris redaction removed the marker from retrieval and kept
the hash chain valid.

## 10k efficiency result

All latencies below are medians. Storage columns are not direct equivalents:
Iris includes the event ledger, graph projection, indexes and provenance;
OptMem contains the raw event log without completed summaries; Graphify is the
graph JSON alone.

| Measure | Iris Memory | OptMem | Graphify |
| --- | ---: | ---: | ---: |
| Exact query | 49.1 ms | **33.7 ms** | not an event query |
| Two-hop graph query | **63.4 ms** | unsupported | 383.9 ms |
| Exact output | 447 bytes | **67 bytes** | not comparable |
| Two-hop graph output | 5,336 bytes | unsupported | **469 bytes** |
| Event ingestion | 513.5 events/s | **128,761 events/s bulk** | unsupported |
| Graph projection import | **61,944 nodes+edges/s** | unsupported | prebuilt input |
| Checkpointed/fixture storage | 20.4 MB | 3.20 MB | 3.22 MB |
| Audited redaction | 25.3 ms | unsupported | unsupported |

OptMem's ingestion lead is deliberately not presented as an equivalent
durability result: it bulk-imports plain text, while Iris confirms each
transactional event and maintains indexes and a verifiable ledger. Graphify's
compact structural response is valuable for agent context even though its
fresh-process query is slower in this fixture.

## Scaling observation

The initial run exposed nonlinear graph-import behavior. The same frozen
fixtures were rerun after replacing redundant per-document FTS deletes with one
project-scoped delete and a transactional bulk insert:

| Scale | Before | After | Speedup | After throughput |
| --- | ---: | ---: | ---: | ---: |
| 1k nodes + 999 edges | 0.743 s | 0.030 s | 24.7x | 66,398 items/s |
| 10k nodes + 9,999 edges | 76.648 s | 0.323 s | **237.4x** | 61,944 items/s |

The 10x optimized scale required 10.7x the time, replacing the previous
approximately quadratic curve with a near-linear one at the measured sizes. An
additional import-only probe loaded 100,000 nodes and 99,999 edges in 6.62
seconds (30,228 items/s), with all 199,999 FTS rows present.

The original cross-system run also observed:

- Iris exact-query median moved from 44.3 ms to 49.1 ms;
- Iris two-hop-query median moved from 50.9 ms to 63.4 ms;
- Graphify two-hop-query median moved from 171.4 ms to 383.9 ms;
- OptMem exact-query median moved from 22.7 ms to 33.7 ms;
- Iris event throughput fell from 1,486 to 514 events/s;
- Iris graph-import throughput falling from 2,691 to 261 nodes+edges/s before
  the optimization.

The measured 10k blocker is resolved. The import remains one atomic
`BEGIN IMMEDIATE` transaction, and failure injection during the bulk FTS write
confirmed complete rollback of the active import, graph rows, search rows and
activation audit. Large rebuilds should still run as background projections:
the transaction holds the single-writer lock, and the current `search_rows`
buffer adds O(nodes + edges) memory. Chunked insertion without intermediate
commits is the next option if graphs reach hundreds of thousands or millions of
entities. Query latency stayed comparatively stable.

## What this validates

For IRIS's operational brain, the hybrid architecture is more effective than
using either external system alone:

1. Iris Memory owns authoritative events, temporal truth, project boundaries,
   provenance, retention and audit.
2. Graphify owns codebase extraction and compact structural orientation.
3. Graphify snapshots are imported asynchronously as reconstructible
   projections; a failed or slow import must never block event writes.
4. OptMem remains an external import format and a useful lower bound for raw
   regex-log speed, not the source of truth.

## Limits and next validation

This benchmark validates implementation capabilities and local efficiency. It
does not prove answer quality on human conversations or agent trajectories.
The next gate is the frozen public-dataset matrix in `docs/BENCHMARKS.md`, with
Recall@k/MRR/nDCG, temporal accuracy, stale-fact rate, answer correctness,
token cost, cold-cache latency, concurrency and confidence intervals. Until
then, the decision above is strong for system architecture and provisional for
general memory-quality rankings.
