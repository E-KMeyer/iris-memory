# Live benchmark dashboard

The benchmark dashboard is a local decision instrument for comparing Iris
Memory, OptMem and Graphify as **independent systems**. It does not recommend a
hybrid runtime and it does not count an unsupported capability as a fast result.

## Start it

From the repository root:

```bash
uv run python benchmarks/dashboard_server.py --open
```

The server binds to `127.0.0.1:8765` by default. If the frozen baseline tools
are not in their detected locations, pass them explicitly:

```bash
uv run python benchmarks/dashboard_server.py \
  --optmem-repo ~/.graphify/repos/VictorTaelin/OptMem \
  --graphify-bin .venv/bin/graphify \
  --open
```

Select the maximum event count, maximum graph-node count, number of timed
repetitions and three to eight curve points, then choose **Executar
comparação**. The server derives logarithmically spaced real workloads ending
at the selected maxima. It does not invent intermediate values. The browser
receives every completed point, phase and log over a local Server-Sent Events
stream, so the SVG lines grow while the benchmark is running. The engineering
decision remains blocked until the complete gate matrix exists.

## What is judged

The independent-readiness gate is stricter than the original six runtime
probes. Every candidate must provide all eight capabilities:

1. durable event ingestion;
2. exact event retrieval;
3. historical and current truth;
4. project-scope isolation;
5. native structural extraction;
6. two-hop structural query;
7. bounded context;
8. audited redaction.

The distinction between gates and resource metrics prevents a fast but
incomplete tool from winning. Only systems that pass every gate can be compared
for the final resource trade-off. The resource panels then expose:

- estimated context-token curves for exact and structural work;
- median query-latency curves;
- durable ingestion-throughput curves;
- event-ledger bytes per item and total-artifact curves.

There is deliberately no universal weighted score. Weights can conceal a
missing mandatory capability, and storage artifacts do not all carry the same
responsibilities.

## Current architectural gap

Iris Memory can query a serialized graph projection through its adapter, but it
does not yet extract that production graph from source code by itself. The
dashboard therefore marks `native_structural_extraction` as failed for Iris,
even when its two-hop query is correct. Graphify is invoked as a comparison
baseline; its executable is not folded into the proposed Iris runtime.

This makes the current conclusion falsifiable: Iris may be the closest
candidate, but it is not called an independently complete memory until a native
extractor passes the same frozen gate.

## Runtime contract

The server uses only Python's standard library and serves three local assets.
It does not use a CDN, send telemetry or execute browser-provided shell text.
Input is restricted to bounded integers, one benchmark may run at a time, and
the generated fixture lives in a temporary directory.

Endpoints:

| Endpoint | Purpose |
| --- | --- |
| `GET /api/health` | local liveness check |
| `GET /api/state` | current run snapshot for reload recovery |
| `GET /api/events` | SSE phase, measurement and terminal events |
| `POST /api/run` | start one bounded benchmark run |

The terminal at the bottom is a rendering of benchmark events, not an
interactive shell.

## Interpretation limits

The frozen synthetic workload is useful for regression and architecture
qualification. It does not yet prove answer quality on public long-memory
datasets. CPU time, peak memory, energy and model/API cost also remain outside
the current measurement. These omissions are shown in the page beside the raw
JSON so a visually attractive chart cannot overstate the evidence.
