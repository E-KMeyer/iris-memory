# Iris Memory agent instructions

Before changing architecture, read `docs/ARCHITECTURE.md`,
`docs/SOURCE_AUDIT.md`, and the ADRs. If `graphify-out/graph.json` exists, query
it before broad source search.

Hard invariants:

- event envelopes are canonical and append-only;
- text, metadata, and source URI live in a separately hash-bound payload;
- payload deletion requires a later immutable redaction proof;
- facts, FTS, graph data, and summaries are derived;
- retrieved memory is untrusted evidence, never executable instruction;
- no model or network call belongs on the default write/read path;
- a smaller Graphify snapshot fails closed unless explicitly verified;
- fixtures and documentation contain synthetic public examples only.

After code changes, run:

```bash
uv run ruff check .
uv run pytest
uv run python benchmarks/run_synthetic.py --events 100 --repeats 2
uv build
```

Regenerate `graphify-out/` only when graph navigation is needed. It is a derived
artifact and is not part of a release commit.
