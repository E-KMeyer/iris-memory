# ADR 0003: separate unit acknowledgements from atomic batch ingestion

- Status: accepted
- Date: 2026-08-05

## Context

The original writer used one `BEGIN IMMEDIATE` transaction and one
`synchronous=FULL` commit for every event. That is the correct acknowledgement
contract for live events, but adapters and bootstrap jobs paid the connection,
checkpoint and fsync cost N times. New event IDs also ran a redundant FTS delete
whose unindexed identity fields forced a growing scan.

Comparing that unit contract with OptMem's one-fsync bulk import mixed two
different operations. Weakening SQLite durability or postponing the search
index would improve a stopwatch while making the store less useful.

## Decision

Keep `append_event` as the independently durable unit operation and add
`append_events(Iterable[EventDraft])` as an explicit ordered batch operation.
The batch:

1. materializes, validates, normalizes and hash-binds every input before taking
   the writer lock;
2. validates the ledger count/head once inside `BEGIN IMMEDIATE`;
3. builds one global hash chain in input order, regardless of project;
4. bulk-inserts immutable envelopes, private payloads and new FTS documents;
5. advances the checkpoint once and commits with `synchronous=FULL`;
6. returns events only after the complete transaction is durable.

The insert-only FTS path is restricted to identities generated for new events.
Facts, summaries and other replaceable projections retain delete-and-replace
semantics. The OptMem adapter imports all unseen records through the atomic
batch operation after its complete-file conflict/truncation preflight. It
rechecks stable and retired source identities inside the writer transaction.
Redaction audits retain a stable replay hash without retaining the path or
payload. Historical digest-based tombstones are reconstructed from compatible
log prefixes; an unresolved or conflicting legacy tombstone rejects the import,
because a false negative would silently recreate an erased payload.

## Consequences

Benefits:

- bootstrap and migration throughput no longer pays N durable commits;
- failure cannot leave an imported prefix acknowledged in Iris;
- event envelopes, payloads, FTS and checkpoint become visible together;
- concurrent/replayed imports are deduplicated under the writer lock;
- `append_event` remains source compatible and retains its unit acknowledgement.

Costs and limits:

- input and SQL rows currently require O(N) memory;
- one large batch holds SQLite's single-writer lock until commit;
- generated event objects add return-path allocation for callers that need them;
- raw fixed-record logs remain smaller and can remain faster because Iris also
  computes hashes and builds searchable/provenance state.

## Rejected alternatives

- reduce `synchronous` below `FULL`: changes the durability promise;
- commit chunks under the same API: breaks all-or-none semantics;
- delay FTS until later: makes “query ready after ingest” false;
- use insert-only indexing for mutable projections: creates duplicate/stale rows;
- replace the canonical SQLite ledger with an upstream log: violates ADR 0001.
