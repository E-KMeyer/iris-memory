# ADR 0001: canonical ledger with disposable projections

- Status: accepted
- Date: 2026-08-05

## Context

Graphify supplies rich code structure but not temporal event history. OptMem
supplies a durable chronological log but limited retrieval and no declared
license. Running both as permanent stores would duplicate data and leave truth,
deletion, and recovery semantics unresolved.

## Decision

Use one independent SQLite event ledger as the canonical source. Treat FTS,
facts, summaries, semantic vectors, and Graphify nodes/edges as derived
projections. Integrate upstream systems only through serialized data adapters.

## Consequences

Benefits:

- one ordering and integrity model;
- projections can be rebuilt or replaced independently;
- no OptMem code or Graphify private API dependency;
- retrieval mechanisms can evolve without migrating evidence.

Costs:

- adapters must preserve provenance and detect partial artifacts;
- projection rebuild tooling becomes mandatory before production;
- the ledger does not inherit every upstream feature automatically.

## Rejected alternatives

- dual live stores: conflicting truth and duplicated retention policy;
- merged upstream fork: licensing and high-churn coupling;
- Graphify-only store: no event/temporal semantics;
- OptMem-only store: insufficient retrieval/governance and no usable license.
