# Comparative efficiency benchmark

Status: decision-grade for the frozen synthetic implementation workload under
schema v3; suitable for an architecture decision, not a universal memory-quality
ranking. Revision date: 2026-08-05.

## Outcome

Use **Iris Memory as the canonical operational ledger** and **Graphify as a
replaceable structural projection**. Keep the OptMem adapter for migration and
research, not as IRIS's authoritative memory.

This is a qualified Pareto result, not a single-score victory:

- Iris Memory is the only candidate that passes all six post-projection
  operational gates;
- OptMem is the 10k raw-log frontier for durable bulk throughput and bytes per
  event, and it wins exact raw-output lookup;
- Graphify is the structural-context frontier;
- Iris is the structural-query latency frontier after projection and the only
  candidate that completes temporal, scoped and audited memory tasks.

The separate independent-system dashboard adds native structural extraction as
an eighth gate. Iris passes 7/8 there because it consumes a graph projection
rather than extracting production source code itself. It is therefore not
described as a complete standalone code-memory system.

## Frozen evidence

- Iris Memory `0.2.0`, commit
  `ac3549edf669d1e94cc9ea5457c961e39085c6bc`, clean at execution;
- OptMem commit `1fb164cf39028047781f72ac3bb1e5a691c1dcb0`, clean tracked
  tree and verified `memo` digest;
- Graphify commit `4e7e6b1f7e0df10ed07d5f28f9189bbde42940f1`, package
  `0.9.33`, clean tree with verified wrapper, package and runtime-environment
  manifests;
- Python `3.13.13`, SQLite `3.53.1`, Linux x86-64;
- deterministic synthetic data, no private data and no model calls.

Raw decision artifacts:

| Workload | Artifact | SHA-256 |
| --- | --- | --- |
| 1,000 events + 1,000 nodes; 7 query/ingest repetitions | [`comparison-v3-1k.json`](benchmark-artifacts/comparison-v3-1k.json) | `aff4ab05c937d12cb1758c0ca49117d34e2572815070a6ed27ffd11296a9f8a0` |
| 10,000 events + 10,000 nodes; 15 query/ingest repetitions | [`comparison-v3-10k.json`](benchmark-artifacts/comparison-v3-10k.json) | `c6b844ee69c2ce2e6977cf497f0405c200fb946f330025fc84df3db566347822` |

Both artifacts contain every timing observation, deterministic 5,000-resample
bootstrap CI95, raw query outputs and their digests, trial order, frozen commits,
tree hashes and executable/runtime identities. A run with fewer than three
samples, missing CI, dirty Iris source or incomplete baseline provenance emits
no winner or workload recommendation.

## Efficiency model

Efficiency means **correct useful work per consumed resource**, not speed in
isolation. The evaluation uses a vector:

- correctness and mandatory capability coverage;
- latency and durable throughput;
- context consumed per correct result;
- storage footprint and write responsibility;
- model/API work and readiness after ingestion;
- isolation, provenance, deletion, atomicity and recovery behavior.

Correctness is a constraint before cost. Only systems that complete the same
task enter that task's resource comparison. Unsupported work is never counted
as a zero-cost success. No weighted universal score is emitted because its
weights would encode an unstated product decision and could let cheap failures
hide a missing mandatory capability.

The context measure is the shared proxy
`ceil(Unicode code points / 3.5)`, not a model tokenizer. Exact lookup is also
semantically asymmetric: Iris returns provenance-rich JSON while OptMem returns
one matching raw line.

## Functional qualification

| Mandatory post-projection capability | Iris Memory | OptMem | Graphify |
| --- | ---: | ---: | ---: |
| Exact event retrieval | pass | pass | unsupported |
| Historical and current fact | pass | unsupported | unsupported |
| Project-scope isolation | pass | unsupported | unsupported |
| Exact two-hop structural traversal with citations | pass | unsupported | pass |
| Correct bounded context | pass | pass | pass |
| Audited payload redaction | pass | unsupported | unsupported |
| **Total** | **6/6** | **2/6** | **2/6** |

Iris redaction removed the payload from retrieval and kept its chain valid.
OptMem returned obsolete and current values together, exposed the other-scope
marker, and its `forget` command did not remove the raw append log. Graphify is
correctly treated as a graph navigator rather than an event ledger.

## Resource frontiers

The event-ingestion process boundary is not identical: Iris uses its public
in-process atomic batch API, while OptMem uses its official fresh CLI. Both
return one durable bulk acknowledgement; only Iris guarantees all-or-none
rollback and has envelopes, payload hashes, the global chain, FTS and checkpoint
ready at return. Throughput is therefore a specialized diagnostic lane.

At 1k, Iris ingested 33,643 events/s (29.7 ms median, CI95 29.2–30.5) and
OptMem 27,019 events/s (37.0 ms, CI95 32.6–40.8). At 10k the frontier crosses:
OptMem's simpler log reached 103,532 events/s versus Iris's 33,110 events/s.
The crossover is consistent with the documented process-boundary asymmetry,
but this run does not contain an ablation that isolates its cause.

### 10k decision result

Repeated timings below are medians with bootstrap CI95. Graph import and
redaction are single-shot diagnostics. Storage artifacts carry different
responsibilities and are not direct equivalents.

| Measure | Iris Memory | OptMem | Graphify |
| --- | ---: | ---: | ---: |
| Exact query | 75.1 ms (66.0–103.9) | **53.8 ms (50.3–56.6)** | not an event query |
| Two-hop context query | **84.4 ms (77.0–116.8)** | unsupported | 519.6 ms (494.2–547.9) |
| Exact raw output | 449 bytes / 129 proxy tokens | **67 bytes / 20 proxy tokens** | not comparable |
| Correct cited two-hop context | 1,165 bytes / 331 proxy tokens | unsupported | **469 bytes / 134 proxy tokens** |
| Durable bulk ingestion | 33,110 events/s | **103,532 events/s raw log** | unsupported |
| Atomic all-or-none ingestion | **supported** | unsupported | unsupported |
| Event-only storage | 10.756 MB / 1,075.6 bytes/event | **3.200 MB / 320.0 bytes/event** | unsupported |
| Graph projection import | 24,694 nodes+edges/s | unsupported | prebuilt input |
| Combined fixture storage | 20.886 MB | 3.200 MB raw log | 3.220 MB graph JSON |
| Audited redaction | 20.2 ms | unsupported | unsupported |

At this scale OptMem's raw-log import is 3.1× faster and its record uses 3.4×
fewer bytes. Iris's cited two-hop query is 6.2× faster after projection, while
Graphify's response uses about 2.5× less context. Exact raw-output lookup favors
OptMem in time and proxy size, but that lane does not compare equal-semantic
responses.

The result is deliberately a set of frontiers:

- **minimal append log and regex recall:** OptMem;
- **compact structural orientation:** Graphify;
- **fast structural traversal after projection:** Iris;
- **temporal, scoped, atomic and audited operational memory:** Iris is the only
  qualified candidate;
- **recommended IRIS stack:** Iris canonical ledger plus an asynchronous,
  replaceable Graphify projection.

## Engineering changes validated

`append_events` fully prevalidates input, constructs one ordered global chain
and commits envelopes, private payloads, FTS rows and checkpoint in one
`synchronous=FULL` transaction. Fault injection leaves the previous ledger,
search index and checkpoint unchanged, and concurrent batches occupy contiguous
sequence ranges. At 10k its median was 302.0 ms (CI95 296.8–340.8; p95
464.7 ms). `append_event` remains the independently durable unit API.

Structural context v2 stores shared graph provenance once, keeps the exact two
required edges, rejects a third hop, and preserves both endpoint citations. It
labels every JSONL record—including provenance—as untrusted evidence.

The strict OptMem replay adapter now commits source identity, ordinal and raw
320-byte record digest in non-sensitive redaction tombstones. It rejects
truncation, byte rewrite and ambiguous v1 replay state after redaction, while
append growth remains idempotent and cannot resurrect erased content.

Graph projection import measured 0.034 s for 1,999 node+edge items at 1k and
0.810 s for 19,999 items at 10k. The 10× load took 23.7× the time, so the
published v3 evidence still shows scaling pressure. Large rebuilds should
remain asynchronous projections; chunked insertion without intermediate
commits is the next option for much larger graphs.

## Architecture decision

1. Iris Memory owns authoritative events, temporal truth, project boundaries,
   provenance, retention and audit.
2. Graphify owns source extraction and compact structural orientation.
3. Graph snapshots are imported asynchronously as reconstructible projections;
   a failed or slow import must never block event writes.
4. OptMem remains an external import format and a lower bound for minimal-log
   cost, not a source of truth.

## Limits and next gate

This benchmark validates local implementation capabilities and efficiency on a
deterministic synthetic workload. It does not prove answer quality on human
conversations or agent trajectories. Peak RAM, CPU time/energy, maintenance
labor, concurrency under load and production model/API cost are not measured.

The next decision gate is the frozen public-dataset matrix in
[`BENCHMARKS.md`](BENCHMARKS.md): Recall@k/MRR/nDCG, temporal and citation
accuracy, stale-fact rate, answer correctness, tokens and cost per correct
answer, CPU/RAM, cold-cache latency, concurrency and confidence intervals.
Until those results exist, Iris is first only for the qualified operational
workload described here—not universally first among memory systems.
