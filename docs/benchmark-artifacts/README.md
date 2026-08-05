# Frozen benchmark artifacts

These public artifacts contain deterministic synthetic data only. They bind
every decision-grade result to Iris Memory commit
`ac3549edf669d1e94cc9ea5457c961e39085c6bc`, the audited Graphify and OptMem
revisions, their executable/runtime hashes, the statistical seed, all raw
timing observations, bootstrap CI95 intervals, and the raw task outputs plus
SHA-256 digests.

| Artifact | Workload | SHA-256 |
| --- | --- | --- |
| `comparison-v3-1k.json` | 1,000 events, 1,000 graph nodes, 7 query/ingest repetitions | `aff4ab05c937d12cb1758c0ca49117d34e2572815070a6ed27ffd11296a9f8a0` |
| `comparison-v3-10k.json` | 10,000 events, 10,000 graph nodes, 15 query/ingest repetitions | `c6b844ee69c2ce2e6977cf497f0405c200fb946f330025fc84df3db566347822` |

The artifacts use schema `iris-baseline-comparison-v3`. Resource winners are
emitted only after the compared systems complete the same task and the run has
enough samples, confidence intervals, and clean source/runtime provenance.
They do not provide a universal composite score.
