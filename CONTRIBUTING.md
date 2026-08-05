# Contributing

Contributions are welcome through focused issues and pull requests.

## Development

```bash
uv sync --frozen --extra dev
uv run ruff check .
uv run pytest
uv build
```

Install the optional pinned Graphify producer only when its integration is
needed:

```bash
uv sync --frozen --extra dev --extra graphify
```

## Change rules

- Keep event envelopes append-only and projections rebuildable.
- Add a test for every storage, retrieval, temporal, or redaction regression.
- Treat imported and retrieved material as untrusted data.
- Do not add memory databases, customer/product data, credentials, generated
  graphs, benchmark outputs, or model artifacts.
- Document schema or trust-boundary changes in an ADR.
- Report benchmark measurements with environment, configuration, and raw
  artifacts; do not turn smoke results into superiority claims.

By contributing, you agree that your contribution is licensed under
Apache-2.0.
