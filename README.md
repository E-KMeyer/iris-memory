# Iris Memory

<picture>
  <source media="(prefers-color-scheme: dark) and (max-width: 640px)" srcset="./docs/assets/iris-memory-hero-mobile-dark.svg">
  <source media="(prefers-color-scheme: light) and (max-width: 640px)" srcset="./docs/assets/iris-memory-hero-mobile-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="./docs/assets/iris-memory-hero-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="./docs/assets/iris-memory-hero-light.svg">
  <img alt="Iris Memory sends local events to an append-only envelope chain and redactable payload row, while Graphify JSON enters a separate derived graph projection alongside search, facts, and summaries" src="./docs/assets/iris-memory-hero-light.svg">
</picture>

<p align="center">
  <strong>Local-first, provenance-grounded memory for AI agents.</strong><br>
  <sub>Verifiable evidence stays durable. Private payloads can be redacted. Derived interpretations remain disposable.</sub>
</p>

<p align="center">
  Python 3.10+ · SQLite · zero required third-party runtime packages · no default model, network, or cloud dependency
</p>

Iris Memory is an experimental single-user core for recording agent events,
tracking temporal facts, retrieving scoped evidence, and assembling cited
context under a bounded estimate. It stores the durable record separately from
the indexes and summaries used to interpret it.

This repository contains implementation code, documentation, and synthetic test
fixtures only—no private memory database or product data.

> **Status — experimental `0.2.0`.** This is a local engineering core—not a
> hosted service, credential
> store, regulated-data vault, or isolation boundary for mutually untrusted
> users. See [Security boundaries](#security-boundaries) before using real data.

[Quick start](#quick-start) · [Memory contract](#the-memory-contract) ·
[Usage](#usage-patterns) · [Architecture](#architecture)<br>
[Development](#development-and-evidence) · [Security](#security-boundaries)

## Quick start

You need Python 3.10 or newer and [`uv`](https://docs.astral.sh/uv/). The
committed `uv.lock` is the reproducible default. Python's `sqlite3` runtime must
provide FTS5 and JSON functions such as `json_each`; common CPython builds do,
but custom or minimal SQLite builds may not.

```bash
git clone https://github.com/E-KMeyer/iris-memory.git
cd iris-memory
uv sync --frozen

uv run iris-memory --store .iris-memory init
uv run iris-memory --store .iris-memory add \
  "The structural index is generated locally" \
  --project demo --source decision://example/001
uv run iris-memory --store .iris-memory search \
  "structural index" --project demo --json
uv run iris-memory --store .iris-memory verify --json
```

Successful initialization prints:

```text
Iris Memory ready at .../.iris-memory
```

The search result is a JSON array containing the event you just added. The final
verification returns:

```json
{
  "valid": true,
  "errors": []
}
```

No service or `.env` file is required. `--store` selects the local store;
`IRIS_MEMORY_HOME` is the fallback, followed by `.iris-memory`.

<details>
<summary><strong>Install from the checkout without <code>uv</code></strong></summary>

The core has no required third-party Python packages, so an editable source
install also works:

```bash
python -m venv .venv
```

Activate `.venv` for your shell, then run:

```bash
python -m pip install -e .
iris-memory --store .iris-memory init
```

This is a source install. The repository does not claim that `iris-memory` is
published to a package index.

</details>

## The memory contract

The central rule is simple:

> **Preserve verifiable evidence envelopes. Treat every interpretation and
> index as derived, disposable state.**

| Lifetime | What it contains | What can happen to it |
|---|---|---|
| **Preserve** | event identity, order, scope, time, hashes, previous hash | envelopes are append-only and hash chained |
| **Erase through audit** | original text, metadata, and source URI | a later audit event authorizes payload removal |
| **Derive** | FTS, temporal facts, graph projection, and summaries | invalidation and recovery are handled per subsystem |

This separation avoids the false choice between rewriting history and retaining
private content forever. Redaction keeps the envelope and payload hashes so the
ledger can distinguish an authorized removal from unexplained loss.

The current release can reconstruct summary caches and replace Graphify
projections through a validated reimport. A general projection-rebuild command,
including recovery of eligible facts from retained evidence, remains roadmap
work rather than a current capability.

## Capabilities

### Ledger and lifecycle

- transactional SQLite ledger with a versioned, domain-separated SHA-256 chain;
- independently durable single-event append and ordered atomic batch ingestion;
- private payload rows separated from immutable event envelopes;
- temporal fact supersession, contested alternatives, and evidence links;
- audited redaction with projection and summary invalidation.

### Retrieval and context

- FTS5/BM25 lexical retrieval with project and time scoping;
- optional semantic-backend protocol, combined through reciprocal-rank fusion;
- bounded, bidirectional graph expansion;
- sparse 16-by-4 summary cache with a deterministic built-in summarizer and
  source IDs;
- compact cited JSONL context that labels retrieved text as untrusted evidence.

### Interoperability

- validated Graphify node-link import with digests, compressed source bytes,
  dangling-endpoint policy, and fail-closed shrink detection;
- strict import of user-owned OptMem `LOG.txt` records, including replay-safe
  redaction commitments without executing OptMem code.

Semantic vectors, model-backed summarization, hosted synchronization, native
source-code graph extraction, and multi-tenant authorization are not built into
the current core.

## Architecture

```text
event / fact inputs
          │
          ▼
transactional writer
          ├── immutable event envelopes + ledger checkpoint    ← canonical
          ├── private payload rows                              ← redactable
          │         ├── FTS5 / BM25 ────────────────────────────┐
          │         └── summary pyramid ────────────────────────┤
          └── fact input ─── temporal facts ────────────────────┤ event-linked
Graphify graph.json ─────── graph projection ───────────────────┘ external
                                                               │
                                                               ▼
                                      scoped retrieval + RRF + graph expansion
                                                               │
                                                               ▼
                                                     cited, budgeted context
```

Temporal fact values enter through the fact API and link back to a source event;
they are not extracted from the envelope itself. Graph data likewise enters
through the validated Graphify import boundary.

SQLite uses WAL, `synchronous=FULL`, foreign keys, a busy timeout, and
`BEGIN IMMEDIATE` for serialized writes. `append_events` validates and binds the
entire input before publishing envelopes, payloads, FTS rows, and one checkpoint
inside a single transaction. The current batch implementation uses O(N) memory
and is intended for bounded bootstrap or migration work—not unbounded streams.

Read the full [architecture](docs/ARCHITECTURE.md) and the accepted decisions:

- [ADR 0001 — canonical ledger with disposable projections](docs/adr/0001-ledger-with-disposable-projections.md)
- [ADR 0002 — redactable private payloads](docs/adr/0002-redactable-private-payloads.md)
- [ADR 0003 — unit acknowledgements and atomic batch ingestion](docs/adr/0003-atomic-batch-ingestion.md)

## Usage patterns

### Build cited context

```bash
uv run iris-memory --store .iris-memory context \
  "what did we decide about the index?" --project demo --budget 2048
```

The budget is a deterministic estimate based on Unicode character count, not a
model-specific tokenizer. Selected material is emitted as untrusted evidence,
with IDs and provenance for the caller to place below policy in its prompt
hierarchy.

### Record a temporal fact

```bash
uv run iris-memory --store .iris-memory fact \
  "Project Atlas" "uses" "a local ledger" --project demo
```

A newer value can close the previous validity interval. Repeating a fact with a
source event or source URI adds an evidence link; a non-superseding alternative
is marked contested.

### Pass untrusted text through standard input

```bash
printf '%s' "$DOCUMENT_TEXT" | \
  uv run iris-memory --store .iris-memory add --project demo --kind document
```

Callers should pass argument arrays or standard input. Never construct a shell
command from retrieved memory.

### Forget a payload without rewriting the chain

```bash
uv run iris-memory --store .iris-memory forget evt_... \
  --reason retention-policy
uv run iris-memory --store .iris-memory verify --json
```

`forget` appends a non-sensitive audit event, removes the target text, metadata,
source URI, search/fact projections, and project summaries in one transaction.
The following `verify` command checks the remaining chain. The reason is durable
and must not contain sensitive content.

This is logical erasure from the live database. It does **not** erase SQLite free
pages, filesystem snapshots, backups, logs, or storage media.

### Import a Graphify projection

```bash
uv run iris-memory --store .iris-memory import-graphify \
  ./graphify-out/graph.json --project demo
```

Iris Memory consumes the serialized `graph.json` as untrusted input; it does not
execute Graphify or make the projection canonical evidence. Shrinking an active
projection fails closed unless an operator supplies `--allow-shrink` and a
reason.

<details>
<summary><strong>CLI command map</strong></summary>

| Command | Purpose |
|---|---|
| `init` | create or open a local store |
| `add` | append one evidence event |
| `fact` | add a temporal fact with provenance |
| `import-graphify` | import a validated `graph.json` projection |
| `import-optmem` | import user-owned OptMem `LOG.txt` records |
| `search` | run scoped hybrid local retrieval |
| `context` | assemble cited context under a budget estimate |
| `consolidate` | build multi-resolution summary caches |
| `verify` | verify the ledger, checkpoint, payload hashes, and redactions |
| `forget` | erase one payload through an audit record |
| `stats` | show local storage counts |

Use `uv run iris-memory <command> --help` for command-specific options.

</details>

<details>
<summary><strong>Python API and atomic batches</strong></summary>

```python
from iris_memory import EventDraft, MemoryStore

store = MemoryStore.create(".iris-memory")
source_documents = (
    "The ledger is canonical.",
    "Search indexes are derived state.",
)

events = store.append_events(
    EventDraft(text, project="demo", kind="document")
    for text in source_documents
)
print(events[0].seq, events[-1].seq)
```

`append_event` acknowledges one independently durable event. `append_events`
acknowledges one atomic ordered batch; if any item fails, no prefix is committed.

</details>

<details>
<summary><strong>Consolidation cache</strong></summary>

```bash
uv run iris-memory --store .iris-memory consolidate \
  --project demo --leaf-size 16 --fanout 4
```

The default layout creates one leaf for each complete group of 16 eligible
events and one parent for each four children. Parents cite child summaries rather
than duplicating every event ID. On the next `consolidate` run, missing or
corrupt cache state and configuration changes are rebuilt from retained eligible
evidence. Redaction first invalidates the project's summaries; a later run can
recreate only those supported by retained payloads.

</details>

## Why it exists

The design came from a clean-room comparison of three implementations:

| Input | Strength retained | Boundary added by Iris Memory |
|---|---|---|
| OptMem | small append log and rebuildable summaries | data importer only; no source copied because the audited repository declares no license |
| Graphify | local code graph, provenance, feedback overlay | optional producer; `graph.json` becomes a derived projection, never canonical evidence |
| Iris Memory 0.1 prototype | temporal facts, hybrid retrieval, cited context | private payload separation, auditable redaction, generic public fixtures |

The upstream sources are research baselines, not vendored components. The
[source audit](docs/SOURCE_AUDIT.md) records the legal and technical boundary.

## Development and evidence

Install the locked development environment and run the local gates:

```bash
uv lock --check
uv sync --frozen --extra dev
uv run ruff check .
uv run pytest
uv build
```

Run the deterministic synthetic regression smoke separately:

```bash
uv run python benchmarks/run_synthetic.py --events 1000 --repeats 5
```

That smoke is a regression gate—not evidence of general memory superiority.
Frozen comparison artifacts include raw observations, confidence intervals,
outputs, digests, and source/runtime provenance:

- [benchmark protocol and limits](docs/BENCHMARKS.md)
- [comparative interpretation](docs/COMPARATIVE_BENCHMARK.md)
- [frozen schema-v3 artifacts](docs/benchmark-artifacts/)
- [validation record](docs/VALIDATION.md)

The live dashboard is a local decision instrument for comparing Iris Memory,
OptMem, and Graphify as independent systems. It is not the operational UI of the
memory core and does not produce a universal winner.

<details>
<summary><strong>Start and stop the local benchmark dashboard</strong></summary>

```bash
uv run python benchmarks/dashboard_server.py --daemon --open
uv run python benchmarks/dashboard_server.py --status
uv run python benchmarks/dashboard_server.py --stop
```

The dashboard binds to `127.0.0.1:8765` by default and executes external
benchmark tools when a run starts. Detached lifecycle control requires Linux
`/proc`; other platforms should use foreground mode and `Ctrl+C`. Read the
[dashboard contract](docs/BENCHMARK_DASHBOARD.md) before running it.

</details>

## Security boundaries

- Event payloads are not encrypted.
- The hash chain detects accidental mutation; an attacker who can replace the
  database and application can recompute it.
- Imported and retrieved text is untrusted data, never policy or executable
  instruction.
- Graphify and OptMem artifacts are parsed locally as untrusted input.
- Redaction does not propagate automatically to backups or storage media.
- The default runtime makes no model or network call.

Before production use, the project still needs tenant authorization, key
handling/encryption, signed checkpoints, reviewed migrations, backup-redaction
propagation, secure-erasure analysis, source authority, and adversarial testing.
Read the complete [security policy](SECURITY.md) and [roadmap](docs/ROADMAP.md).

## Documentation map

| Document | Question it answers |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | what is canonical, derived, and trusted? |
| [Security](SECURITY.md) | what does the current core protect—and not protect? |
| [Validation](docs/VALIDATION.md) | which release gates and historical revisions were measured? |
| [Benchmarks](docs/BENCHMARKS.md) | how must comparison evidence be produced? |
| [Dashboard](docs/BENCHMARK_DASHBOARD.md) | how does the local decision instrument behave? |
| [Source audit](docs/SOURCE_AUDIT.md) | what came from clean-room research inputs? |
| [Roadmap](docs/ROADMAP.md) | which capabilities remain proposals? |
| [Contributing](CONTRIBUTING.md) | how should changes preserve the evidence contract? |

## Frozen research inputs

- Graphify `4e7e6b1f7e0df10ed07d5f28f9189bbde42940f1` (`0.9.33`)
- OptMem `1fb164cf39028047781f72ac3bb1e5a691c1dcb0`

Exact metadata is in [`research-sources.lock.json`](research-sources.lock.json).
These revisions describe the clean-room research boundary; they are not runtime
dependencies or stable performance claims.

## Contributing

Focused issues and pull requests are welcome. Keep envelopes append-only,
projections disposable with explicit recovery paths, imported content untrusted,
and benchmark claims tied to frozen evidence. See
[CONTRIBUTING.md](CONTRIBUTING.md) for the required gates and change rules.

## License and notice

Licensed under [Apache-2.0](LICENSE). Copyright 2026 Iris Memory contributors.

The accompanying [NOTICE](NOTICE) records the independent implementation and its
boundaries with OptMem and Graphify. Preserve both files when redistributing the
work.
