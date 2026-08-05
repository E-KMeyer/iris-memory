#!/usr/bin/env python3
"""Serve the live Iris Memory baseline dashboard on localhost.

The server intentionally uses only the Python standard library. It executes the
same frozen synthetic probes as ``compare_baselines.py`` and streams phase and
measurement events to the browser with Server-Sent Events.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import queue
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
import webbrowser
from collections.abc import Callable
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlsplit

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ASSET_ROOT = Path(__file__).resolve().parent / "dashboard"
RUNTIME_ROOT = PROJECT_ROOT / "benchmark-results"
DEFAULT_PID_PATH = RUNTIME_ROOT / "dashboard.pid"
DEFAULT_LOG_PATH = RUNTIME_ROOT / "dashboard.log"
MAX_REQUEST_BYTES = 16_384

SYSTEM_LABELS = {
    "iris_memory": "Iris Memory",
    "optmem": "OptMem",
    "graphify": "Graphify",
}

INDEPENDENT_GATE_LABELS = {
    "event_ingest": "Ingestão durável de eventos",
    "exact_event_retrieval": "Recuperação exata de eventos",
    "temporal_truth": "Verdade histórica e atual",
    "scope_isolation": "Isolamento por projeto",
    "native_structural_extraction": "Extração estrutural nativa",
    "structural_two_hop": "Consulta estrutural em dois saltos",
    "bounded_context": "Contexto com orçamento",
    "audited_redaction": "Exclusão auditável",
}


def _load_baseline() -> ModuleType:
    source = Path(__file__).with_name("compare_baselines.py")
    spec = importlib.util.spec_from_file_location("iris_dashboard_baseline", source)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load benchmark module: {source}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


BASELINE = _load_baseline()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _validate_config(raw: dict[str, Any]) -> dict[str, int]:
    constraints = {
        "events": (10, 100_000, 1_000),
        "graph_nodes": (3, 100_000, None),
        "repeats": (1, 30, 7),
        "samples": (3, 8, 5),
    }
    validated: dict[str, int] = {}
    for field, (minimum, maximum, default) in constraints.items():
        value = raw.get(field, default)
        if field == "graph_nodes" and value is None:
            value = raw.get("events", constraints["events"][2])
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{field} must be an integer")
        if not minimum <= value <= maximum:
            raise ValueError(f"{field} must be between {minimum} and {maximum}")
        validated[field] = value
    return validated


def _sweep_values(maximum: int, *, minimum: int, samples: int) -> list[int]:
    """Return unique logarithmic load points ending exactly at ``maximum``."""
    if maximum <= minimum:
        return [maximum]
    ratio = (maximum / minimum) ** (1 / (samples - 1))
    values = [round(minimum * ratio**index) for index in range(samples)]
    values[0] = minimum
    values[-1] = maximum
    return list(dict.fromkeys(values))


def _independent_gates(
    iris: dict[str, Any], optmem: dict[str, Any], graphify: dict[str, Any]
) -> dict[str, dict[str, bool]]:
    return {
        "iris_memory": {
            "event_ingest": iris["event_ingest"].get("query_ready_after_ingest", False),
            "exact_event_retrieval": iris["exact_retrieval"]["correct"],
            "temporal_truth": (
                iris["temporal_retrieval"]["historical_correct"]
                and iris["temporal_retrieval"]["current_correct"]
            ),
            "scope_isolation": not iris["scope_isolation"]["cross_scope_leak"],
            # The current core consumes a serialized graph projection. It does
            # not yet extract a production graph from source by itself.
            "native_structural_extraction": False,
            "structural_two_hop": iris["graph_two_hop"]["correct"],
            "bounded_context": iris["bounded_context"]["supported"],
            "audited_redaction": (
                iris["audited_redaction"]["payload_absent_from_retrieval"]
                and iris["audited_redaction"]["chain_valid"]
            ),
        },
        "optmem": {
            "event_ingest": optmem["event_ingest"].get(
                "query_ready_after_ingest", False
            ),
            "exact_event_retrieval": optmem["exact_retrieval"]["correct"],
            "temporal_truth": False,
            "scope_isolation": False,
            "native_structural_extraction": False,
            "structural_two_hop": False,
            "bounded_context": optmem["bounded_context"]["supported"],
            "audited_redaction": False,
        },
        "graphify": {
            "event_ingest": False,
            "exact_event_retrieval": False,
            "temporal_truth": False,
            "scope_isolation": False,
            "native_structural_extraction": True,
            "structural_two_hop": graphify["graph_two_hop"]["correct"],
            "bounded_context": graphify["bounded_context"]["supported"],
            "audited_redaction": False,
        },
    }


def _qualification(gates: dict[str, dict[str, bool]]) -> dict[str, dict[str, Any]]:
    total = len(INDEPENDENT_GATE_LABELS)
    return {
        system: {
            "passed": sum(values.values()),
            "required": total,
            "coverage_percent": 100 * sum(values.values()) / total,
            "qualified": all(values.values()),
            "missing": [key for key, passed in values.items() if not passed],
        }
        for system, values in gates.items()
    }


def _event_storage_per_item(system: str, data: dict[str, Any]) -> float | None:
    storage = data.get("storage", {})
    if system == "iris_memory":
        if "event_ledger_bytes_per_event" in storage:
            return float(storage["event_ledger_bytes_per_event"])
        items = data.get("event_ingest", {}).get("items") or 0
        return float(storage.get("bytes", 0)) / items if items else None
    if system == "optmem":
        value = storage.get("bytes_per_event_without_completed_summaries")
        return float(value) if value is not None else None
    return None


def _assemble_result(
    *,
    iris: dict[str, Any],
    optmem: dict[str, Any],
    graphify: dict[str, Any],
    config: dict[str, int],
    elapsed_seconds: float,
) -> dict[str, Any]:
    systems = {
        "iris_memory": iris,
        "optmem": optmem,
        "graphify": graphify,
    }
    gates = _independent_gates(iris, optmem, graphify)
    qualification = _qualification(gates)
    qualified = [name for name, value in qualification.items() if value["qualified"]]
    closest = max(qualification, key=lambda name: qualification[name]["passed"])

    iris_graph_tokens = iris["graph_two_hop"]["estimated_context_tokens"]
    graphify_graph_tokens = graphify["graph_two_hop"]["estimated_context_tokens"]
    token_gap = iris_graph_tokens - graphify_graph_tokens
    reduction_target = (
        100 * token_gap / iris_graph_tokens if iris_graph_tokens and token_gap > 0 else 0.0
    )

    if qualified:
        decision = {
            "status": "qualified",
            "winner": qualified[0] if len(qualified) == 1 else None,
            "closest": closest,
            "headline": "Existe sistema independente qualificado",
            "detail": (
                f"{SYSTEM_LABELS[qualified[0]]} passou todos os gates obrigatórios."
                if len(qualified) == 1
                else "Mais de um sistema passou todos os gates; compare o custo por tarefa."
            ),
        }
    else:
        decision = {
            "status": "gap",
            "winner": None,
            "closest": closest,
            "headline": "Nenhum dos três é completo de forma independente",
            "detail": (
                "Iris Memory é o mais próximo, mas ainda depende de uma projeção "
                "estrutural preexistente; falta extração estrutural nativa."
            ),
        }

    return {
        "schema": "iris-independent-dashboard-v1",
        "mode": "independent_systems_only",
        "generated_at": _utc_now(),
        "elapsed_seconds": elapsed_seconds,
        "config": config,
        "systems": systems,
        "independent_readiness": {
            "gate_labels": INDEPENDENT_GATE_LABELS,
            "gates": gates,
            "qualification": qualification,
            "decision": decision,
            "evidence_note": (
                "The six original runtime probes are measured. Native structural "
                "extraction is an architecture-readiness gate from the frozen source audit."
            ),
        },
        "token_efficiency": {
            "exact_event": {
                "iris_memory": iris["exact_retrieval"]["estimated_context_tokens"],
                "optmem": optmem["exact_retrieval"]["estimated_context_tokens"],
                "graphify": None,
            },
            "structural_two_hop": {
                "iris_memory": iris_graph_tokens,
                "optmem": None,
                "graphify": graphify_graph_tokens,
            },
            "iris_structural_gap_tokens": token_gap,
            "iris_structural_reduction_target_percent": reduction_target,
        },
        "resource_views": {
            "exact_latency_ms": {
                "iris_memory": iris["exact_retrieval"]["median_ms"],
                "optmem": optmem["exact_retrieval"]["median_ms"],
                "graphify": None,
            },
            "graph_latency_ms": {
                "iris_memory": iris["graph_two_hop"]["median_ms"],
                "optmem": None,
                "graphify": graphify["graph_two_hop"]["median_ms"],
            },
            "ingest_items_per_second": {
                "iris_memory": iris["event_ingest"]["items_per_second"],
                "optmem": optmem["event_ingest"]["items_per_second"],
                "graphify": None,
            },
            "event_storage_bytes_per_item": {
                name: _event_storage_per_item(name, data)
                for name, data in systems.items()
            },
            "artifact_storage_bytes": {
                "iris_memory": iris["storage"]["bytes"],
                "optmem": optmem["storage"]["bytes"],
                "graphify": graphify["storage"]["graph_json_bytes"],
            },
        },
        "limits": [
            "Synthetic fixtures do not prove answer quality on public memory datasets.",
            "CPU, peak RAM, energy and model/API cost are not yet measured.",
            "Storage artifacts carry different responsibilities and are not equivalent.",
            "Iris structural queries currently start from an imported node-link fixture.",
        ],
    }


def _series_point(
    *,
    iris: dict[str, Any],
    optmem: dict[str, Any],
    graphify: dict[str, Any],
    events: int,
    graph_nodes: int,
) -> dict[str, Any]:
    """Keep only chart evidence in streamed sweep points."""
    return {
        "events": events,
        "graph_nodes": graph_nodes,
        "token_efficiency": {
            "exact_event": {
                "iris_memory": iris["exact_retrieval"]["estimated_context_tokens"],
                "optmem": optmem["exact_retrieval"]["estimated_context_tokens"],
                "graphify": None,
            },
            "structural_two_hop": {
                "iris_memory": iris["graph_two_hop"]["estimated_context_tokens"],
                "optmem": None,
                "graphify": graphify["graph_two_hop"]["estimated_context_tokens"],
            },
        },
        "resource_views": {
            "exact_latency_ms": {
                "iris_memory": iris["exact_retrieval"]["median_ms"],
                "optmem": optmem["exact_retrieval"]["median_ms"],
                "graphify": None,
            },
            "graph_latency_ms": {
                "iris_memory": iris["graph_two_hop"]["median_ms"],
                "optmem": None,
                "graphify": graphify["graph_two_hop"]["median_ms"],
            },
            "ingest_items_per_second": {
                "iris_memory": iris["event_ingest"]["items_per_second"],
                "optmem": optmem["event_ingest"]["items_per_second"],
                "graphify": None,
            },
            "event_storage_bytes_per_item": {
                "iris_memory": _event_storage_per_item("iris_memory", iris),
                "optmem": _event_storage_per_item("optmem", optmem),
                "graphify": None,
            },
            "artifact_storage_bytes": {
                "iris_memory": iris["storage"]["bytes"],
                "optmem": optmem["storage"]["bytes"],
                "graphify": graphify["storage"]["graph_json_bytes"],
            },
        },
    }


Publish = Callable[[dict[str, Any]], None]


def _log(publish: Publish, message: str, *, level: str = "info") -> None:
    publish({"kind": "log", "level": level, "message": message})


def _run_comparison(
    *,
    config: dict[str, int],
    optmem_repo: Path,
    graphify_bin: Path,
    publish: Publish,
) -> dict[str, Any]:
    started = time.perf_counter()
    event_points = _sweep_values(
        config["events"], minimum=10, samples=config["samples"]
    )
    graph_points = _sweep_values(
        config["graph_nodes"], minimum=3, samples=config["samples"]
    )
    point_count = max(len(event_points), len(graph_points))
    if point_count > 1:
        event_points = [
            event_points[round(index * (len(event_points) - 1) / (point_count - 1))]
            for index in range(point_count)
        ]
        graph_points = [
            graph_points[round(index * (len(graph_points) - 1) / (point_count - 1))]
            for index in range(point_count)
        ]
    series: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="iris-dashboard-") as temporary:
        root = Path(temporary)
        _log(
            publish,
            f"Varredura real com {point_count} pontos até "
            f"{config['events']:,} eventos e {config['graph_nodes']:,} nós",
        )
        for index, (event_count, graph_count) in enumerate(
            zip(event_points, graph_points, strict=True), start=1
        ):
            graph_path = root / f"synthetic-graph-{index}.json"
            BASELINE._make_graph(graph_path, graph_count)
            _log(
                publish,
                f"[PONTO {index}/{point_count}] {event_count:,} eventos · "
                f"{graph_count:,} nós",
                level="notice",
            )

            publish(
                {"kind": "phase", "system": "iris_memory", "status": "running"}
            )
            _log(publish, "[IRIS] ingestão, verdade temporal e consulta")
            iris = BASELINE._iris_results(
                root / f"iris-{index}",
                graph_path,
                event_count=event_count,
                repeats=config["repeats"],
            )
            publish({"kind": "system", "system": "iris_memory", "data": iris})
            _log(
                publish,
                "[IRIS] ponto medido — "
                f"{iris['exact_retrieval']['median_ms']:.1f} ms · "
                f"{iris['graph_two_hop']['estimated_context_tokens']} tokens",
                level="success",
            )

            publish({"kind": "phase", "system": "optmem", "status": "running"})
            _log(publish, "[OPTMEM] importação e recuperação exata")
            optmem = BASELINE._optmem_results(
                optmem_repo,
                root / f"optmem-{index}",
                event_count=event_count,
                repeats=config["repeats"],
            )
            publish({"kind": "system", "system": "optmem", "data": optmem})
            _log(
                publish,
                "[OPTMEM] ponto medido — "
                f"{optmem['exact_retrieval']['median_ms']:.1f} ms · "
                f"{optmem['exact_retrieval']['estimated_context_tokens']} tokens",
                level="success",
            )

            publish({"kind": "phase", "system": "graphify", "status": "running"})
            _log(publish, "[GRAPHIFY] carga do grafo e travessia em dois saltos")
            graphify = BASELINE._graphify_results(
                graphify_bin,
                graph_path,
                repeats=config["repeats"],
            )
            publish({"kind": "system", "system": "graphify", "data": graphify})
            _log(
                publish,
                "[GRAPHIFY] ponto medido — "
                f"{graphify['graph_two_hop']['median_ms']:.1f} ms · "
                f"{graphify['graph_two_hop']['estimated_context_tokens']} tokens",
                level="success",
            )

            point = _series_point(
                iris=iris,
                optmem=optmem,
                graphify=graphify,
                events=event_count,
                graph_nodes=graph_count,
            )
            series.append(point)
            publish(
                {
                    "kind": "sample",
                    "index": index,
                    "total": point_count,
                    "sample": point,
                }
            )

        for system in SYSTEM_LABELS:
            publish({"kind": "phase", "system": system, "status": "complete"})

    result = _assemble_result(
        iris=iris,
        optmem=optmem,
        graphify=graphify,
        config=config,
        elapsed_seconds=time.perf_counter() - started,
    )
    result["benchmark_series"] = series
    _log(publish, result["independent_readiness"]["decision"]["headline"], level="notice")
    return result


class DashboardRuntime:
    def __init__(self, *, optmem_repo: Path, graphify_bin: Path) -> None:
        self.optmem_repo = optmem_repo
        self.graphify_bin = graphify_bin
        self.server_started_at = _utc_now()
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue[dict[str, Any]]] = set()
        self._state: dict[str, Any] = {
            "status": "idle",
            "run_id": None,
            "started_at": None,
            "phase": None,
            "systems": {},
            "series": [],
            "result": None,
            "error": None,
            "defaults": {
                "events": 1_000,
                "graph_nodes": 1_000,
                "repeats": 7,
                "samples": 5,
            },
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._state))

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        channel: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=256)
        with self._lock:
            self._subscribers.add(channel)
            snapshot = json.loads(json.dumps(self._state))
        channel.put_nowait({"kind": "snapshot", "state": snapshot, "timestamp": _utc_now()})
        return channel

    def unsubscribe(self, channel: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers.discard(channel)

    def publish(self, event: dict[str, Any]) -> None:
        with self._lock:
            enriched = {
                "timestamp": _utc_now(),
                "run_id": self._state.get("run_id"),
                **event,
            }
            kind = event.get("kind")
            if kind == "phase":
                self._state["phase"] = {
                    "system": event["system"],
                    "status": event["status"],
                }
            elif kind == "system":
                self._state["systems"][event["system"]] = event["data"]
            elif kind == "sample":
                self._state["series"].append(event["sample"])
            elif kind == "complete":
                self._state.update(
                    status="complete",
                    phase=None,
                    result=event["result"],
                    error=None,
                )
            elif kind == "error":
                self._state.update(status="error", phase=None, error=event["message"])
            subscribers = tuple(self._subscribers)

        for channel in subscribers:
            try:
                channel.put_nowait(enriched)
            except queue.Full:
                try:
                    channel.get_nowait()
                    channel.put_nowait(enriched)
                except (queue.Empty, queue.Full):
                    pass

    def start(self, raw_config: dict[str, Any]) -> str:
        config = _validate_config(raw_config)
        with self._lock:
            if self._state["status"] == "running":
                raise RuntimeError("a benchmark run is already active")
            run_id = uuid.uuid4().hex
            self._state = {
                **self._state,
                "status": "running",
                "run_id": run_id,
                "started_at": _utc_now(),
                "phase": None,
                "systems": {},
                "series": [],
                "result": None,
                "error": None,
                "config": config,
            }

        self.publish(
            {
                "kind": "started",
                "config": config,
                "message": "Benchmark independente iniciado",
            }
        )
        thread = threading.Thread(
            target=self._execute,
            kwargs={"run_id": run_id, "config": config},
            name=f"iris-dashboard-{run_id[:8]}",
            daemon=True,
        )
        thread.start()
        return run_id

    def _execute(self, *, run_id: str, config: dict[str, int]) -> None:
        try:
            result = _run_comparison(
                config=config,
                optmem_repo=self.optmem_repo,
                graphify_bin=self.graphify_bin,
                publish=self.publish,
            )
        except Exception as exc:  # pragma: no cover - exercised through HTTP/E2E
            traceback.print_exc()
            self.publish(
                {
                    "kind": "error",
                    "message": f"{type(exc).__name__}: {exc}",
                }
            )
            return
        with self._lock:
            if self._state.get("run_id") != run_id:
                return
        self.publish({"kind": "complete", "result": result})


def _handler(runtime: DashboardRuntime) -> type[BaseHTTPRequestHandler]:
    class DashboardHandler(BaseHTTPRequestHandler):
        server_version = "IrisBenchmarkDashboard/1"

        def _headers(self, *, content_type: str, length: int | None = None) -> None:
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "connect-src 'self'; img-src 'self' data:; object-src 'none'; "
                "base-uri 'none'; frame-ancestors 'none'",
            )
            if length is not None:
                self.send_header("Content-Length", str(length))

        def _json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
            self.send_response(status)
            self._headers(content_type="application/json; charset=utf-8", length=len(body))
            self.end_headers()
            self.wfile.write(body)

        def _static(self, name: str, content_type: str) -> None:
            path = ASSET_ROOT / name
            try:
                body = path.read_bytes()
            except OSError:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self.send_response(HTTPStatus.OK)
            self._headers(content_type=content_type, length=len(body))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path
            if path == "/":
                self._static("index.html", "text/html; charset=utf-8")
            elif path == "/app.js":
                self._static("app.js", "text/javascript; charset=utf-8")
            elif path == "/styles.css":
                self._static("styles.css", "text/css; charset=utf-8")
            elif path == "/api/state":
                self._json(HTTPStatus.OK, runtime.snapshot())
            elif path == "/api/events":
                self._events()
            elif path == "/api/health":
                self._json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "server_pid": os.getpid(),
                        "server_started_at": runtime.server_started_at,
                        "run_status": runtime.snapshot()["status"],
                    },
                )
            else:
                self.send_error(HTTPStatus.NOT_FOUND)

        def _events(self) -> None:
            self.send_response(HTTPStatus.OK)
            self._headers(content_type="text/event-stream; charset=utf-8")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            channel = runtime.subscribe()
            try:
                while True:
                    try:
                        event = channel.get(timeout=15)
                        data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                        packet = f"data: {data}\n\n".encode()
                    except queue.Empty:
                        packet = b": heartbeat\n\n"
                    self.wfile.write(packet)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                runtime.unsubscribe(channel)

        def do_POST(self) -> None:  # noqa: N802
            if urlsplit(self.path).path != "/api/run":
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                size = -1
            if size < 0 or size > MAX_REQUEST_BYTES:
                self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "invalid body"})
                return
            try:
                payload = json.loads(self.rfile.read(size) or b"{}")
                if not isinstance(payload, dict):
                    raise ValueError("request body must be an object")
                run_id = runtime.start(payload)
            except json.JSONDecodeError:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON"})
                return
            except ValueError as exc:
                self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc)})
                return
            except RuntimeError as exc:
                self._json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return
            self._json(HTTPStatus.ACCEPTED, {"run_id": run_id})

        def log_message(self, format_: str, *args: Any) -> None:
            if urlsplit(self.path).path not in {"/api/events", "/api/state"}:
                super().log_message(format_, *args)

    return DashboardHandler


class DashboardHTTPServer(ThreadingHTTPServer):
    """Do not let long-lived SSE connections block a clean local shutdown."""

    daemon_threads = True
    allow_reuse_address = True


def _default_graphify_bin() -> Path | None:
    local = PROJECT_ROOT / ".venv" / "bin" / "graphify"
    if local.is_file():
        return local
    resolved = shutil.which("graphify")
    return Path(resolved) if resolved else None


def _default_optmem_repo() -> Path | None:
    configured = os.environ.get("IRIS_OPTMEM_REPO")
    candidates = [
        Path(configured).expanduser() if configured else None,
        Path.home() / ".graphify" / "repos" / "VictorTaelin" / "OptMem",
    ]
    return next((path for path in candidates if path and (path / "memo").is_file()), None)


def _read_running_pid(pid_path: Path) -> int | None:
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    try:
        os.kill(pid, 0)
    except (OSError, ProcessLookupError):
        return None
    proc_cmdline = Path(f"/proc/{pid}/cmdline")
    if proc_cmdline.exists():
        try:
            command = proc_cmdline.read_bytes().replace(b"\0", b" ")
        except OSError:
            return None
        if b"dashboard_server.py" not in command:
            return None
    return pid


def _health_available(host: str, port: int) -> bool:
    connect_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    try:
        with socket.create_connection((connect_host, port), timeout=0.25) as connection:
            connection.sendall(
                b"GET /api/health HTTP/1.0\r\nHost: localhost\r\n\r\n"
            )
            return b" 200 " in connection.recv(64)
    except OSError:
        return False


def _launch_daemon(args: argparse.Namespace) -> int:
    running = _read_running_pid(args.pid_file)
    url = f"http://{args.host}:{args.port}"
    if running is not None and _health_available(args.host, args.port):
        print(f"Dashboard já está ativo (PID {running}): {url}")
        if args.open:
            webbrowser.open(url)
        return 0

    args.pid_file.parent.mkdir(parents=True, exist_ok=True)
    args.log_file.parent.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--host",
        args.host,
        "--port",
        str(args.port),
        "--optmem-repo",
        str(args.optmem_repo.resolve()),
        "--graphify-bin",
        str(args.graphify_bin.resolve()),
        "--pid-file",
        str(args.pid_file.resolve()),
    ]
    with args.log_file.open("ab") as log:
        process = subprocess.Popen(  # noqa: S603
            command,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    args.pid_file.write_text(f"{process.pid}\n", encoding="utf-8")
    for _ in range(50):
        if process.poll() is not None:
            break
        if _health_available(args.host, args.port):
            print(f"Dashboard ativo em segundo plano (PID {process.pid}): {url}")
            print(f"Log: {args.log_file}")
            if args.open:
                webbrowser.open(url)
            return 0
        time.sleep(0.1)
    args.pid_file.unlink(missing_ok=True)
    print(f"Falha ao iniciar o dashboard. Consulte {args.log_file}", file=sys.stderr)
    return 1


def _stop_daemon(pid_path: Path) -> int:
    pid = _read_running_pid(pid_path)
    if pid is None:
        pid_path.unlink(missing_ok=True)
        print("Dashboard já está parado.")
        return 0
    os.kill(pid, signal.SIGTERM)
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except OSError:
            break
        time.sleep(0.1)
    pid_path.unlink(missing_ok=True)
    print(f"Dashboard encerrado (PID {pid}).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--optmem-repo", type=Path, default=_default_optmem_repo())
    parser.add_argument("--graphify-bin", type=Path, default=_default_graphify_bin())
    parser.add_argument("--open", action="store_true", help="open the dashboard in a browser")
    control = parser.add_mutually_exclusive_group()
    control.add_argument("--daemon", action="store_true", help="run in the background")
    control.add_argument("--stop", action="store_true", help="stop the background server")
    control.add_argument("--status", action="store_true", help="show background server status")
    parser.add_argument("--pid-file", type=Path, default=DEFAULT_PID_PATH)
    parser.add_argument("--log-file", type=Path, default=DEFAULT_LOG_PATH)
    args = parser.parse_args()

    if args.stop:
        return _stop_daemon(args.pid_file)
    if args.status:
        pid = _read_running_pid(args.pid_file)
        if pid is not None and _health_available(args.host, args.port):
            print(f"Dashboard ativo (PID {pid}): http://{args.host}:{args.port}")
            return 0
        print("Dashboard parado.")
        return 1
    if args.optmem_repo is None or not (args.optmem_repo / "memo").is_file():
        parser.error("OptMem not found; pass --optmem-repo or set IRIS_OPTMEM_REPO")
    if args.graphify_bin is None or not args.graphify_bin.is_file():
        parser.error("Graphify executable not found; pass --graphify-bin")
    if not 0 <= args.port <= 65_535:
        parser.error("--port must be between 0 and 65535")
    if args.daemon:
        return _launch_daemon(args)

    runtime = DashboardRuntime(
        optmem_repo=args.optmem_repo.resolve(),
        graphify_bin=args.graphify_bin.resolve(),
    )
    server = DashboardHTTPServer((args.host, args.port), _handler(runtime))
    actual_port = server.server_address[1]
    url = f"http://{args.host}:{actual_port}"
    print(f"Iris benchmark dashboard: {url}", flush=True)
    args.pid_file.parent.mkdir(parents=True, exist_ok=True)
    args.pid_file.write_text(f"{os.getpid()}\n", encoding="utf-8")
    if args.open:
        threading.Timer(0.4, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard encerrado.")
    finally:
        server.server_close()
        if _read_running_pid(args.pid_file) == os.getpid():
            args.pid_file.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
