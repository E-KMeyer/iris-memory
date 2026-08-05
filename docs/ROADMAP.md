# Roadmap and acceptance gates

## 0.2 — clean-room local core

- [x] immutable, versioned event-envelope chain;
- [x] separately stored text/source/metadata payloads;
- [x] audited payload redaction with projection invalidation;
- [x] SQLite WAL concurrency and checkpoint verification;
- [x] temporal fact supersession and corroboration;
- [x] FTS5 retrieval and optional semantic-backend protocol;
- [x] Graphify artifact import with shrink and endpoint policies;
- [x] one/two-hop bidirectional graph expansion;
- [x] bounded cited context;
- [x] sparse summary cache;
- [x] strict OptMem data importer;
- [x] synthetic tests, smoke benchmark, and public-data scan.

## 0.3 — evidence governance

- tenant, user, agent, session, and project scopes;
- evidence spans for byte, line, page, and timecode;
- privacy classification and declarative retention schedules;
- source authority independent from extraction confidence;
- full bitemporal fact revisions (`valid_*` and `tx_*`);
- signed or externally anchored checkpoints;
- schema migrations and a general projection-rebuild command;
- backup retention rules that propagate redaction policy.

## 0.4 — selective semantics

- benchmark multilingual local embedding candidates;
- embed canonical facts and hard semantic content, not every event;
- evaluate compact vector formats;
- skip dense search for IDs, paths, and hashes;
- rerank only low-margin or multi-hop questions;
- cache by query, scope, index generation, and time.

## 0.5 — agent interfaces and synchronization

- structured MCP calls without shell interpolation;
- staged subagent writes with central deduplication;
- encrypted incremental snapshots and restore drills;
- conflict-free synchronization protocol with explicit ownership;
- hosted control plane only after scope isolation is proven.

## Acceptance gates

Release claims require a frozen machine, corpus, configuration, and raw result
artifact. Targets are hypotheses until measured:

- zero confirmed-event loss in crash/restart tests;
- zero cross-scope leakage;
- every surfaced fact has resolvable evidence;
- no critical category regresses by more than two points against the best
  baseline;
- a five-point temporal/update gain, or equivalent accuracy with 35% fewer
  input tokens;
- 30% lower cost per correct answer than the best baseline;
- 30% less storage than running two baseline stores in parallel;
- p95 deterministic retrieval below 250 ms at 100,000 assertions and below one
  second at 1,000,000 assertions on the reference machine;
- required-fact retention above 99.5% after ten summary levels;
- redacted payload bytes absent from live logical exports and rebuilt indexes;
- every benchmark artifact records commit, model, prompt, tokenizer, and seed.
