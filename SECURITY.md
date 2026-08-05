# Security

## Current status

Iris Memory 0.2 is an experimental single-user local core. Do not use it as a
credential store, regulated-data vault, or isolation boundary between mutually
untrusted users.

## Boundaries

- SQLite writes are transactional; event envelopes are hash chained.
- The chain detects accidental mutation, not an attacker who can replace the
  entire database and recompute it.
- Original event payloads are not encrypted.
- `forget` removes text, metadata, and source URI from the live database and
  invalidates local projections. It does not erase filesystem snapshots,
  backups, free pages, logs, or storage media.
- Redaction reasons and audit event identifiers are durable; reasons must be
  non-sensitive.
- Retrieved text is untrusted evidence and must never become system policy or
  executable instruction.
- Callers should pass CLI argument arrays or standard input, never construct a
  shell command from memory text.
- Graphify and OptMem artifacts are untrusted input and are parsed locally.
- Graphify shrinkage fails closed unless an operator records a reason.
- The default runtime performs no network or model call.

## Before production use

Required work includes tenant/user authorization, encryption or OS-backed key
handling, signed checkpoints, bitemporal revisions, schema migrations, backup
redaction propagation, secure-erasure analysis, source authority, and
adversarial testing.

## Reporting

Do not publish memory contents in an issue. Provide a minimal synthetic
reproduction and version/commit through a private security channel once one is
configured.
