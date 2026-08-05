# ADR 0002: redactable private payloads

- Status: accepted
- Date: 2026-08-05

## Context

The prototype placed original text inside an immutable event row. That made the
integrity promise easy to explain but forced a false choice: break the chain or
retain private content forever.

## Decision

Keep an immutable envelope containing payload hashes and chain fields. Store
text, metadata, and source URI in a separate one-to-one payload row. Redaction
must append an audit event, record the three original hashes, invalidate derived
state, and then delete the payload in one transaction.

## Consequences

Benefits:

- logical erasure does not rewrite history;
- verification distinguishes authorized redaction from unexplained loss;
- indexes and summaries cannot remain valid after their source disappears.

Costs and limits:

- audit identifiers, hashes, and non-sensitive reason remain permanently;
- backup/media erasure is outside SQLite and needs a separate policy;
- schema version 2 is intentionally incompatible with prototype databases until
  a reviewed migration is implemented.

## Rejected alternatives

- soft-delete flag: original bytes remain present;
- overwrite with a tombstone: breaks payload hash or rewrites evidence;
- encryption-only crypto-shredding: introduces key management before the local
  core has a stable threat model.
