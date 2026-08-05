# Benchmark plan

The synthetic runner is a regression smoke test. Claims about memory quality
require frozen public datasets and an Iris-specific adversarial set.

The first frozen implementation-efficiency comparison is recorded in
[`COMPARATIVE_BENCHMARK.md`](COMPARATIVE_BENCHMARK.md). It validates operational
capabilities and records the current graph-import and atomic event-batch
frontiers; it does not replace the quality evaluation planned below.
Its schema-v3 raw artifacts, including observations, CI95, outputs and source
hashes, are published under [`benchmark-artifacts/`](benchmark-artifacts/).

## Baselines

1. no memory;
2. full context;
3. FTS5/BM25 only;
4. dense retrieval only;
5. FTS plus dense RRF;
6. OptMem at frozen commit;
7. Graphify local at frozen commit;
8. Iris without graph expansion;
9. Iris without dense retrieval;
10. Iris without temporal filtering;
11. complete Iris configuration.

OptMem runs only as an external baseline. Its source is neither copied nor
linked into Iris.

## Public datasets

- [LoCoMo](https://github.com/snap-research/locomo): factual, temporal and
  multi-hop dialogue memory.
- [LongMemEval](https://github.com/xiaowu0162/LongMemEval): information
  extraction, knowledge updates, temporal reasoning and abstention.
- [MemBench](https://aclanthology.org/2025.findings-acl.989/): factual and
  reflective memory quality and efficiency.
- Agent trajectory benchmarks are added only when their data and evaluation
  scripts can be pinned and reproduced.

## IrisBench

The project-specific set should contain sanitized or synthetic cases for:

- decisions superseded multiple times;
- “now,” “at date X” and “what did we believe at date Y” questions;
- identical entity names in different projects;
- exact hashes, shards, tensors and file paths;
- code-to-document-to-decision graph paths;
- duplicate and near-duplicate documents;
- Portuguese accents, abbreviations, misspellings and voice transcription;
- contradictory sources with different authority;
- prompt injection stored as untrusted evidence;
- Graphify file deletion and refactoring;
- missing/corrupt summaries;
- unavailable external snapshot target;
- retention, deletion and cross-scope leakage attempts.

A hidden test partition must never be used for prompt, weight or threshold
tuning.

## Metrics

### Retrieval quality

- Recall@k, Precision@k, MRR and nDCG;
- evidence recall, not only text similarity;
- current and historical temporal accuracy;
- stale-fact usage rate;
- contradiction coverage;
- provenance precision;
- abstention accuracy;
- cross-project/user leakage.

### Final answer

- exact match/F1 and key-fact coverage;
- factuality and citation correctness;
- hallucination rate;
- accuracy by question category.

### Economy

- ingestion and query tokens;
- memory tokens per correct response;
- amortized cost per correct response;
- bytes per unique fact;
- total bytes including vector indexes;
- deduplication and compression ratios;
- write amplification;
- CPU, RAM and disk;
- p50/p95/p99 with cold and warm caches.

### Robustness

- kill/restart after confirmed writes;
- idempotent replay;
- 32 concurrent writers;
- checksum corruption detection;
- deterministic projection rebuild;
- schema migration and cache invalidation;
- recovery after a partial Graphify update.

The local dashboard `stress` campaign covers deterministic randomized fixtures,
fresh-store ingest repetitions, excluded query warmups, per-point seeds, a
bounded deadline and process-tree pressure snapshots. It is a heavy single-run
regression instrument, not the complete saturation program above. Concurrency,
kill/restart, long soak and public-dataset quality remain separate gates and
must not be inferred from a successful dashboard run.

## Comparison rules

- Freeze answer model, extraction model, embedder, prompts, tokenizer, token
  budget, `top_k`, commits and random seeds.
- Evaluate retrieval separately from answer generation.
- Never compare a retrieval metric from one system to QA accuracy from another.
- Treat runs with fewer than three repetitions as exploratory only.
  Decision-grade results require at least three repetitions and confidence
  intervals.
- Suppress winners when the executed Iris tree, frozen baseline checkout,
  executable/runtime environment or source-audit identity is dirty, incomplete
  or changes during the run.
- Publish raw per-question artifacts and failure cases.
- Report quality-vs-token and quality-vs-cost curves, not only the best score.
- Plot measured load points explicitly; connecting or smoothed lines are visual
  interpolation, not observed intermediate measurements.
- Record both cold-cache and warm-cache results.
- Use ablations to identify which mechanism created each gain.
