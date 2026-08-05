# Frozen source audit

Audit date: 2026-08-05. Findings apply only to the revisions pinned in
`research-sources.lock.json`. Repository popularity is not treated as evidence
of correctness.

## Executive decision

The three inputs should not be merged at source level:

- Graphify remains an optional structural producer;
- OptMem remains an external research/data-migration baseline;
- the earlier Iris Memory prototype is the clean-room implementation baseline;
- the canonical runtime is an independent transactional ledger with disposable
  projections.

This avoids two incompatible sources of truth, respects the missing OptMem
license, and keeps a fast-moving Graphify internal API outside the storage core.

## Reproducible inputs

| Input | Frozen revision | License at revision | Use |
|---|---|---|---|
| [Graphify](https://github.com/Graphify-Labs/graphify/tree/4e7e6b1f7e0df10ed07d5f28f9189bbde42940f1) | `4e7e6b1f7e0df10ed07d5f28f9189bbde42940f1`, package `0.9.33` | Apache-2.0 with retained MIT notice | optional local producer through `graph.json` |
| [OptMem](https://github.com/VictorTaelin/OptMem/tree/1fb164cf39028047781f72ac3bb1e5a691c1dcb0) | `1fb164cf39028047781f72ac3bb1e5a691c1dcb0` | none declared | external baseline and user-owned `LOG.txt` migration |
| Iris Memory prototype | supplied `0.1.0` source package | Apache-2.0 | implementation baseline; no database or generated artifacts carried forward |

Neither upstream source tree is vendored. The optional package extra pins the
audited Graphify release, while the adapter itself reads serialized data only.

## Graphify

### Strengths verified in code and graph queries

- broad local structural extraction with language-specific parsers;
- source locations, confidence labels, communities, typed edges, and
  hyperedges in the serialized contract;
- incremental manifests/caches, atomic output paths, diagnostics, and a large
  test surface;
- query traversal plus deterministic feedback reflection;
- current query expansion examines predecessors and successors for directed
  graphs;
- release `0.9.33` retries individual worker failures in-process, does not cache
  anomalous zero-node results, surfaces empty extraction, and applies watch-mode
  shrink guards.

The last item matters because several failure risks recorded in an earlier
prototype audit were fixed by the pinned release. They are not repeated here as
current defects.

### Remaining boundaries

1. **A graph is a projection, not a ledger.** `graph.json` does not provide
   event ordering, deletion proofs, temporal claim revisions, or independent
   access scopes.
2. **Some build paths use `Graph`/`DiGraph`.** Parallel edges between identical
   endpoints can collapse before serialization in clustered paths. Diagnostic
   multigraph compatibility does not change the default storage class.
3. **Markdown frontmatter is excluded from semantic-cache hashing.** This is an
   intentional performance choice, but consumers that depend on changed
   frontmatter metadata should force refresh or treat that metadata separately.
4. **Missing endpoint nodes are valid output in some cases.** External imports
   and unresolved references can produce useful edges without materialized
   nodes. A consumer must reject, preserve, or materialize them explicitly.
5. **Headline context reduction is corpus-dependent.** The local self-graph
   showed meaningful reduction for architecture queries, but that does not
   establish retrieval quality or end-to-end cost on another corpus.

### Iris Memory response

- store Graphify bytes and digests as versioned import evidence;
- keep a separate active projection that can be replaced transactionally;
- preserve the raw edge array with stable local IDs rather than reconstructing
  it through a simple graph;
- search both incoming and outgoing relations;
- materialize missing endpoints as counted ambiguous placeholders by default,
  with a strict rejection option;
- reject unexplained identity shrinkage.

The adapter cannot recreate an edge that an upstream build already collapsed.
Where exact multiplicity is required, generate a no-cluster artifact or compare
extractor-level output before import.

## OptMem

### Strengths verified in code

- one small Python executable with a directly inspectable format;
- fixed-width 320-byte append log and 288-byte summary-tree records;
- advisory locking, `fsync`, and partial-tail repair;
- hierarchical summaries that can be dropped and rebuilt;
- bounded chronological context selection.

### Limits for permanent agent memory

- `recall` is a full chronological regular-expression scan;
- context selection is age/position based rather than evidence- or query-aware;
- the binary hierarchy approaches one summary record per event at scale;
- there are no temporal claims, contradictions, source authority, provenance
  spans, or access scopes;
- its `forget` operation drops derived summaries, not raw log content;
- the installer fetches the current branch without a frozen checksum;
- no declared repository license permits copying or deriving its source.

### Iris Memory response

The strict importer reads only user-owned raw records, validates the entire file
before a transaction, detects rewrites, and imports append growth idempotently.
OptMem summaries are ignored. The retained ideas are general architecture
patterns—append evidence and rebuild compression—not source code.

After an imported payload is redacted, replay safety retains only non-sensitive
commitments: source-identity hash, record ordinal, SHA-256 of the original
320-byte record and replay-URI hash. These tombstones cannot recover a path or
payload, but they reject later truncation, byte rewrite and resurrection. An
ambiguous older replay tombstone without the record digest fails closed.

## Iris Memory 0.1 prototype

### Strengths retained

- SQLite WAL ledger and checkpoint;
- temporal facts and corroborating evidence;
- FTS plus optional semantic candidates through RRF;
- Graphify artifact preservation and fail-closed import;
- bounded cited context and sparse summary cache;
- zero default runtime dependencies.

### Gaps found in the reanalysis

1. Event text was embedded in an update/delete-protected row. A legitimate
   retention request required breaking integrity or retaining the text forever.
2. The prototype described deletion/privacy as future work despite presenting
   itself as permanent memory.
3. Examples and generated artifacts were tied to one private operating context,
   so they were unsuitable for a public clean-room repository.
4. Its committed generated graph contained missing endpoint relationships,
   confirming that an explicit endpoint policy is necessary.
5. Benchmark results were smoke evidence only and could not justify a claim of
   superiority over either upstream.

### Changes in 0.2

- immutable envelope and removable payload are separate tables;
- text, source URI, and metadata can be erased together;
- redaction is a later audit event checked by `verify`;
- dependent fact/search/summary projections are invalidated;
- public examples and benchmark data are fully synthetic;
- generated environments, distributions, graphs, and benchmark results are not
  carried into the initial history.

## Alternatives

| Alternative | Integrity | Retrieval | Licensing/coupling | Decision |
|---|---:|---:|---:|---|
| run OptMem and Graphify as two live stores | conflicting truth | split | unlicensed dependency plus duplication | reject |
| fork and merge upstream source | unclear | potentially broad | high churn; OptMem cannot be copied | reject |
| use only Graphify | no event/temporal ledger | strong structural navigation | acceptable license | reject as canonical store |
| use only OptMem | durable simple log | weak query semantics | no declared license | reject |
| independent ledger plus adapters/projections | one truth source | composable | clean boundary | select |

## Proof still required

The result is a tested architecture, not a production certification. Remaining
proof includes frozen public memory datasets, adversarial prompt-injection and
scope tests, crash/restart trials, schema migrations, signed checkpoints,
filesystem-level deletion analysis, and independent quality/cost reproduction.
