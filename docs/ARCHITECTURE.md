# Architecture

## Decision and evidence level

Verified in the implementation:

- SQLite owns the only canonical write transaction;
- event envelopes form a versioned SHA-256 chain;
- payloads, facts, FTS rows, graph projections, and summaries have explicit
  source relationships;
- the normal read/write path performs no network or model call.

Architectural decision:

> Immutable envelopes establish order and integrity. Private payloads may be
> removed by an audited event. Every interpretation remains disposable.

This is a local single-user design. Claims about hosted scale, adversarial
tamper resistance, or semantic recall are proposals until their roadmap gates
are measured.

## System context

```mermaid
flowchart TD
    S[Sources and agent events] --> W[Transactional writer]
    W --> E[Immutable event envelopes]
    W --> P[Private payload rows]
    E --> F[Temporal facts]
    P --> X[FTS5 index]
    P --> M[Summary pyramid]
    G[Graphify graph.json] --> I[Validated graph importer]
    I --> R[Graph projection]
    E --> H[Hybrid retriever]
    P --> H
    F --> H
    X --> H
    M --> H
    R --> H
    H --> C[Cited bounded context]
```

Graphify and OptMem are outside the trust boundary. Their artifacts are parsed
as untrusted inputs. Iris Memory does not run OptMem and does not import
Graphify's Python internals.

## Canonical ledger

Each event envelope records identity, project, kind, UTC times, importance,
content/source/metadata hashes, previous hash, and record hash. The record hash
is domain-separated as `iris-event-v2` and covers the canonical envelope plus
the previous record hash. A count/head checkpoint detects accidental tail loss.

Original text, source URI, and metadata are stored in `event_contents`. Their
hashes are in the immutable envelope. Update triggers reject rewriting both the
envelope and retained payload. SQLite uses:

- `BEGIN IMMEDIATE` for one serialized writer;
- WAL for concurrent readers;
- `synchronous=FULL` for acknowledged local durability;
- foreign keys and a ten-second busy timeout;
- `application_id`, `user_version`, and schema fingerprint checks.

The writer exposes two acknowledgement granularities without changing the
ledger format. `append_event` confirms one event. `append_events` prevalidates
and prehashes caller inputs, then appends their envelopes, payloads and FTS rows
in input order under one `BEGIN IMMEDIATE` transaction and updates the global
checkpoint once. A returned batch is wholly durable; a failed batch contributes
no prefix. The chain remains global across projects. Bulk insertion is O(N)
memory in the current implementation and is intended for bounded bootstrap or
migration jobs, not unbounded streams.

The chain detects accidental mutation. It is not a signature: an attacker who
can replace the whole database and application can recompute it. Signed or
externally anchored checkpoints remain future work.

## Auditable redaction

`forget` is one transaction:

1. validate that the target payload exists and is not itself an audit event;
2. append a `redaction_audit` event containing only target identifiers, hashes,
   and a non-sensitive reason;
3. write an immutable redaction record;
4. remove affected fact and FTS projections;
5. invalidate all summaries for the target project;
6. delete the target payload row.

The target envelope and hashes remain, so later records keep the same chain.
`verify` requires every missing payload to have a later, retained audit event
whose target ID and three payload hashes agree. Direct payload deletion is
blocked unless the corresponding redaction record already exists.

This is application-level erasure from the live database, not a claim about
filesystem forensics. SQLite pages, operating-system snapshots, backups, and
storage media require their own retention and secure-erasure policy.

## Temporal facts

Facts are derived claims with world-time `valid_from` and `valid_to`. A newer
value closes the prior interval; retrograde supersession is rejected. Repeated
support is recorded in `fact_evidence_links`, and a non-superseding alternative
is marked contested. Auto-generated fact evidence is not indexed as a current
claim.

If a primary evidence payload is redacted, its fact projection is removed. A
future rebuild pipeline must be able to recreate eligible facts from retained
evidence. Full bitemporal transaction history, typed values, source authority,
and negative assertions remain roadmap items.

## Graphify adapter

The adapter accepts the frozen node-link shape:

```json
{
  "nodes": [{"id": "...", "label": "..."}],
  "links": [{"source": "...", "target": "...", "relation": "..."}]
}
```

Before activation it validates shape and unique node IDs. An absent endpoint is
either rejected (`--reject-dangling`) or materialized as a counted
`external_reference` placeholder with `AMBIGUOUS` confidence. The importer
preserves source location, confidence, community, selected attributes,
directed parallel relations, and the optional learning overlay.

Each import stores separate SHA-256 digests, compressed original bytes, source
commit when supplied, and an activation audit row. A snapshot that removes an
active node or edge identity fails closed unless the operator supplies both
`--allow-shrink` and a reason. This protects the last accepted projection from
partial extractor output; it does not make `graph.json` canonical evidence.

## OptMem adapter

The importer independently parses fixed 320-byte `LOG.txt` records. It validates
physical positions and dates for the complete file before writing, detects
rewritten imported records, and imports only append growth. It reads user-owned
data and executes no OptMem code. Summary-tree files are deliberately ignored
because they are derived state. Source identity is rechecked under the same
writer lock as insertion, so concurrent imports publish one copy. For OptMem
replay, a version 2 redaction tombstone adds only non-sensitive commitments: the
stable source-identity hash, physical record ordinal, SHA-256 digest of the full
320-byte record, and hash of the stable replay URI. It retains neither the
source path nor the erased payload. Reimport verifies the committed ordinal and
record bytes before any insertion: truncation or any byte rewrite, including
padding or date changes, fails closed; an identical redacted record is reused
without resurrecting its payload. A version 1 tombstone from an older import
without a physical-record digest is ambiguous and always fails closed. Earlier
redactions without replay aliases are resolved from compatible historical
prefixes only when the mapping is unambiguous; unresolved or conflicting
legacy evidence also fails closed.

## Retrieval

The deterministic path is:

1. normalize project and time scope before ranking;
2. generate lexical candidates with FTS5/BM25;
3. optionally accept dense candidates through a protocol;
4. combine incomparable rankings with reciprocal-rank fusion;
5. resolve current visibility and provenance;
6. expand graph seeds in both directions for a bounded depth;
7. deduplicate and render cited evidence under a token estimate.

Dense retrieval is disabled unless a caller supplies an implementation. Exact
IDs, paths, hashes, and names normally remain cheaper through lexical/graph
retrieval. Scores from BM25, vector search, and graph paths are not added raw.

## Context safety

Each context item is compact JSON with type, ID, source, confidence, validity,
and evidence links. The envelope labels all retrieved material as untrusted
evidence rather than instruction. The budget uses
`ceil(unicode_characters / 3.5)`, which is deterministic but not a model-specific
tokenizer. Production callers must still place memory below policy in their
prompt/channel hierarchy.

Context envelope v2 deduplicates graph snapshot provenance into one registry
entry and refers to it by import ID. When selected graph edges already identify
both endpoint nodes, equivalent nodes without a learning overlay are omitted.
Each compact edge carries the source locations of both endpoints. This
preserves the path, citations and verifiable snapshot digest while avoiding
repeated evidence that consumes the model's context window.

## Summary pyramid

The default cache groups 16 eligible events into a leaf and four children into
each parent. At 64 events it creates four leaves and one parent. Leaves cite
event IDs; parents cite child summary IDs, avoiding repeated full descendant
lists. Cache identity includes layout and summarizer version. Missing FTS state,
corrupt text, configuration changes, or redaction invalidate the cache.

The built-in summarizer is deterministic and intentionally modest. A
model-backed summarizer is not accepted as default until factual retention and
cost are measured on frozen datasets.

## Failure behavior

| Failure | Required response |
|---|---|
| process dies during a write | SQLite rolls back the transaction |
| any item in an atomic batch fails | SQLite rolls back every event and projection in that batch |
| retained payload changes | `verify` reports a hash mismatch |
| payload disappears without audit | `verify` reports an unauthorized gap |
| summary is missing or corrupt | rebuild from retained evidence |
| Graphify input is malformed | reject before changing the active graph |
| Graphify snapshot shrinks | reject unless explicitly reasoned |
| optional semantic backend leaks scope | resolve every result against local project/time scope |
| stored text contains instructions | expose it only as untrusted evidence |

## Quality attributes and limits

Priority order:

1. evidence integrity and scope isolation;
2. deterministic recovery and inspectability;
3. correct temporal/provenance behavior;
4. bounded latency and context size;
5. optional semantic quality.

Explicit non-goals for `0.2.0` include hosted synchronization, mutually
untrusted tenants, automatic personal-data collection, transparent model calls,
claims of benchmark superiority, and copying unlicensed upstream source.
