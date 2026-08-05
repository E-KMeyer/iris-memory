# Iris Memory

Iris Memory is a local-first, provenance-grounded memory core for AI agents.
It keeps durable evidence separate from disposable indexes, supports temporal
facts, imports Graphify structure, and assembles cited context under a bounded
token estimate. The default runtime has no model, network, or cloud dependency.

This repository contains implementation code, documentation, and synthetic test
fixtures only. It does not contain a private memory database or product data.

## Why it exists

The design was derived from a clean-room comparison of three implementations:

| Input | Strength retained | Boundary added by Iris Memory |
|---|---|---|
| OptMem | small append log and rebuildable summaries | data importer only; no source copied because the audited repository declares no license |
| Graphify | local code graph, provenance, feedback overlay | optional producer; `graph.json` is a rebuildable projection, never canonical evidence |
| Iris Memory 0.1 prototype | temporal facts, hybrid retrieval, cited context | private payload separation, auditable redaction, generic public fixtures |

The central rule is: **preserve verifiable evidence envelopes; treat every
interpretation and index as rebuildable.**

## Capabilities

- transactional SQLite ledger with versioned, domain-separated SHA-256 chaining;
- atomic batch ingestion with one `synchronous=FULL` acknowledgement for the
  complete batch, alongside the durable single-event append;
- private payload rows separated from immutable event envelopes;
- `forget` workflow that erases text, metadata, and source URI while retaining
  only their hashes and a later audit event;
- temporal fact supersession and corroborating evidence links;
- FTS5/BM25 retrieval, optional semantic-backend protocol, reciprocal-rank
  fusion, and bounded graph expansion;
- Graphify node-link import with artifact digests, compressed source bytes,
  missing-endpoint policy, and fail-closed shrink detection;
- strict, independent import of user-owned OptMem `LOG.txt` records with
  replay-safe, non-sensitive redaction commitments;
- sparse 16-by-4 summary cache with source IDs and deterministic invalidation;
- compact JSONL context that labels retrieved content as untrusted evidence.

The current release is an experimental single-user core, not a hosted or
multi-tenant service.

## Quick start

Python 3.10 or newer is required. The core has no runtime dependency.

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e .

iris-memory --store .iris-memory init
iris-memory --store .iris-memory add \
  "The structural index is generated locally" \
  --project demo --source decision://example/001
iris-memory --store .iris-memory fact \
  "Project Atlas" "uses" "a local ledger" --project demo
iris-memory --store .iris-memory search \
  "local ledger" --project demo
```

Import a local Graphify projection:

```bash
iris-memory --store .iris-memory import-graphify \
  ./graphify-out/graph.json --project demo
```

Build cited context under an explicit estimate:

```bash
iris-memory --store .iris-memory context \
  "what did we decide about the index?" --project demo --budget 2048
```

Text may arrive through standard input so callers do not interpolate untrusted
memory into a shell command:

```bash
printf '%s' "$DOCUMENT_TEXT" | \
  iris-memory --store .iris-memory add --project demo --kind document
```

Bootstrap and migration code can use the public batch API. Inputs are fully
validated before the writer lock; success makes the entire ordered batch
durable and searchable, while any failure rolls it all back:

```python
from iris_memory import EventDraft, MemoryStore

store = MemoryStore(".iris-memory")
events = store.append_events(
    EventDraft(text, project="demo", kind="document")
    for text in source_documents
)
print(events[0].seq, events[-1].seq)
```

`append_event` acknowledges one independently durable event. `append_events`
acknowledges one atomic batch; it does not claim that each prefix was committed.

## Auditable forgetting

An event envelope contains hashes and temporal/scope fields. The original text,
metadata, and source URI live in a separate payload row. To remove a payload:

```bash
iris-memory --store .iris-memory forget evt_... --reason retention-policy
iris-memory --store .iris-memory verify
```

The operation appends a non-sensitive audit event, deletes the target payload,
removes its search/fact projections, and invalidates project summaries. The
original bytes cannot be recovered from the database; their hashes remain so
the ledger still proves which envelope was redacted. The reason itself is
durable and must not contain sensitive text.

## Storage model

```text
events (canonical immutable envelopes + hashes)
  ├── event_contents (payloads; deletable only through audited redaction)
  ├── facts + evidence links (temporal projection)
  ├── search_fts (derived lexical index)
  ├── graph imports/blobs + active node/edge projection
  └── summaries (rebuildable, configuration-keyed cache)
```

SQLite uses WAL, `synchronous=FULL`, foreign keys, a busy timeout, and
`BEGIN IMMEDIATE` for serialized writes. `iris-memory verify` checks the event
chain, checkpoint, retained payload hashes, and redaction proofs.

## Consolidation

```bash
iris-memory --store .iris-memory consolidate \
  --project demo --leaf-size 16 --fanout 4
```

The default layout creates one leaf per 16 eligible events and one parent per
four children. Parents cite child summaries instead of duplicating all event
IDs. Summaries are caches: corruption, missing FTS state, configuration changes,
or redaction cause reconstruction from retained evidence.

## Verification

```bash
uv sync --frozen --extra dev
uv run ruff check .
uv run pytest
uv run python benchmarks/run_synthetic.py --events 1000 --repeats 5
uv build
```

The benchmark is a deterministic regression smoke test, not evidence of general
memory superiority. The frozen schema-v3 comparison publishes raw observations,
confidence intervals, outputs and provenance under
[`docs/benchmark-artifacts/`](docs/benchmark-artifacts/); its qualified,
non-universal interpretation is in
[`docs/COMPARATIVE_BENCHMARK.md`](docs/COMPARATIVE_BENCHMARK.md).

The local live dashboard applies the same correctness-first gates before
showing resource frontiers:

```bash
uv run python benchmarks/dashboard_server.py --daemon --open
```

Architecture, source audit, threat boundaries, decisions, and evaluation gates
are under [`docs/`](docs/).

## Frozen research inputs

- Graphify `4e7e6b1f7e0df10ed07d5f28f9189bbde42940f1` (`0.9.33`)
- OptMem `1fb164cf39028047781f72ac3bb1e5a691c1dcb0`

The sources are research baselines and are not vendored. Exact metadata is in
[`research-sources.lock.json`](research-sources.lock.json).

## License

Apache-2.0. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).
