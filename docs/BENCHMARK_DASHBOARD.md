# Live benchmark dashboard

The benchmark dashboard is a local decision instrument for comparing Iris
Memory, OptMem and Graphify as **independent systems**. It does not recommend a
hybrid runtime and it does not count an unsupported capability as a fast result.

## Start it

For normal local use, start it detached from the terminal:

```bash
uv run python benchmarks/dashboard_server.py --daemon --open
```

The server stays alive after a benchmark finishes. Its lifecycle is explicit:

```bash
uv run python benchmarks/dashboard_server.py --status
uv run python benchmarks/dashboard_server.py --stop
```

Run without `--daemon` only when foreground logs and `Ctrl+C` shutdown are
preferred. Detached PID lifecycle control currently requires Linux `/proc` so
that `--stop` can prove process identity before sending a signal; on platforms
without that evidence it fails closed and foreground mode is required.

The server binds to `127.0.0.1:8765` by default. If the frozen baseline tools
are not in their detected locations, pass them explicitly:

```bash
uv run python benchmarks/dashboard_server.py \
  --optmem-repo ~/.graphify/repos/VictorTaelin/OptMem \
  --graphify-bin .venv/bin/graphify \
  --daemon --open
```

The internal page exposes an independent-system selector, the global readiness
decision, seven resource charts and a **Start** button. Start now selects the
bounded `stress` profile: 25,000 events, 25,000 graph nodes, eleven timed
repetitions, two discarded warmups and eight logarithmically spaced real
workloads. A `standard` profile remains available through the JSON API for quick
diagnostics.

The stress campaign derives one fixture seed per point with SHA-256 from a
published master seed. The resulting workload varies Unicode, project scope,
payload length, duplicates and background graph topology while retaining the
planted exact, temporal, isolation and two-hop oracles. Each point uses its
derived seed; all fresh trials inside that point receive the identical canonical
workload in alternating system order. The same seed recreates the same fixture;
distinct point seeds must produce distinct workload hashes.

Every solid marker is a completed measured workload. During a point, callbacks
run only after a real timer stops and stream the running median as a hollow,
dashed provisional endpoint. Provisional values never enter ranking, gates,
the recorded series or the technical report. Connecting-line animation is only
visual interpolation between received values and never creates a sample.

The browser receives progress, observations, completed points, phases and logs
over a local Server-Sent Events stream over HTTP/1.1. Events carry a stable run
ID and monotonic sequence; the current progress and provisional point live in
the snapshot, so reload reconciliation does not turn a missed animation into a
measurement. The local bounded protocol uses a lossless subscriber queue rather
than silently deleting old events.

Runs with fewer than three query repetitions are visibly marked
**EXPERIMENTAL** and emit neither a ranking nor a decision conclusion. This is
useful for checking the interface quickly without turning a diagnostic sample
into benchmark evidence.

Three repetitions alone are not enough. Dashboard schema v2 also requires a
clean Iris commit, unchanged loaded/run-start/run-end source manifests, clean
verified Graphify and OptMem revisions, and a SHA-256-bound frozen source
audit. A source change during a run or a long-lived server executing code from
an older checkout produces **NÃO REPRODUZÍVEL**, with no winner or ranking.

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
incomplete tool from becoming the universal winner. The eight-gate result asks
whether any system is independently complete. Separately, each resource lane
compares only systems that produced a correct, qualified result for that same
task; a system can lead a specialized frontier without passing all eight gates.
The resource panels expose:

- the shared `ceil(Unicode code points / 3.5)` context proxy for exact and
  structural work (it is not a model tokenizer);
- median query-latency curves;
- durable ingestion-throughput curves;
- ingestion-artifact bytes per item and total-artifact curves.

The ingestion curve is diagnostic rather than a universal winner: Iris uses
its public in-process atomic batch API, while OptMem uses its official fresh CLI
import process. Every point preserves this boundary together with raw timing
observations and CI95.

The exact-retrieval context lane is intentionally labelled asymmetric: Iris
returns provenance-rich JSON while OptMem returns a matching raw line. The
proxy is applied consistently, but the artifacts do not carry equal semantics.

After a run completes, **Gerar laudo** is available in both the grid and the
expanded analysis. It downloads a self-contained, printable HTML document for
the selected target. The document includes the complete canonical result,
its SHA-256 digest, frozen identities, all gates and metrics, and a prioritized
engineering plan. It does not call a model or mutate the recorded run.

For each measured resource disadvantage, the report keeps four claims separate:

1. the arithmetic cost difference;
2. the capability demonstrated by a gate, algorithm and test;
3. the engineering trade-off inferred from those two observations;
4. the controlled ablation still required before claiming that the capability
   caused the complete cost difference.

This distinction matters for rich JSON versus a raw line and for a ledger/index
versus a fixed record log. Coexistence is not causality, and the report never
turns a number of passed gates into a universal ROI score.

There is deliberately no universal weighted score. Weights can conceal a
missing mandatory capability, and storage artifacts do not all carry the same
responsibilities.

## Current architectural gap

Iris Memory can query a serialized graph projection through its adapter, but it
does not yet extract that production graph from source code by itself. The
dashboard therefore marks `native_structural_extraction` as failed for Iris,
even when its two-hop query is correct. Graphify is invoked as a comparison
baseline; its executable is not folded into the proposed Iris runtime.
This gate is established from the frozen source audit; the dashboard does not
execute a production source extractor for each system.
The JSON result records the audit digest and explicitly marks that distinction.

This makes the current conclusion falsifiable: Iris may be the closest
candidate, but it is not called an independently complete memory until a native
extractor passes the same frozen gate.

## Runtime contract

The server uses only Python's standard library and serves local assets.
It does not use a CDN, send telemetry or execute browser-provided shell text.
Input is restricted to bounded integers, one benchmark may run at a time, and
the generated fixture lives in a temporary directory. The stress profile runs a
disk/RAM preflight, enforces a total deadline and deletes each point's stores
before advancing. Start/end evidence records process and child CPU time, peak
RSS where the platform exposes it, `/proc` I/O counters when available and
temporary-disk capacity. These harness-level counters do not claim per-system
resource attribution.

`POST /api/run` accepts JSON only and rejects cross-origin browser requests, so
another site cannot spend local CPU by submitting a form to the loopback
server. Daemon reuse, status and shutdown bind the PID-file identity to the
`server_pid` returned by the configured health port. A mismatched PID/port
fails closed without sending a signal or overwriting the PID file.

Endpoints:

| Endpoint | Purpose |
| --- | --- |
| `GET /api/health` | liveness, stable server PID, start time and run state |
| `GET /api/state` | current run snapshot for reload recovery |
| `GET /api/events` | SSE phase and measurement events |
| `GET /api/report?target=...` | download the completed run as an auditable HTML report |
| `POST /api/run` | start one bounded benchmark run |

## Loading and streaming states

Within the fixed desktop layout the active run exposes the point, stage, system
and real observation count. The button and workspace remain `aria-busy` while
the status progresses through fixture preparation, ingest, exact retrieval,
graph retrieval and point consolidation. A determined stage advances smoothly;
work with no observable substeps uses an indeterminate indicator. Error and
deadline states remove provisional evidence and never produce a reportable
decision.

## Interpretation limits

The seeded synthetic workload is useful for regression, local stress and
architecture qualification. It does not yet prove answer quality on public
long-memory datasets, multi-client concurrency, saturation, soak stability or
energy/model/API cost. Process-tree counters identify machine pressure but do
not make dissimilar in-process and CLI boundaries universally rankable.
