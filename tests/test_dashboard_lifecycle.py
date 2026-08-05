from __future__ import annotations

import argparse
import http.client
import importlib.util
import json
import os
import sys
import threading
import urllib.request
from pathlib import Path
from types import ModuleType


def _load_dashboard() -> ModuleType:
    source = Path(__file__).parents[1] / "benchmarks" / "dashboard_server.py"
    spec = importlib.util.spec_from_file_location(
        "iris_dashboard_lifecycle_target", source
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


DASHBOARD = _load_dashboard()


class RecordingRuntime:
    def __init__(self) -> None:
        self.started: list[dict[str, object]] = []

    def start(self, payload: dict[str, object]) -> str:
        self.started.append(payload)
        return "run-id"


class ReportRuntime:
    def __init__(self) -> None:
        self.state: dict[str, object] = {"status": "idle", "result": None}

    def snapshot(self) -> dict[str, object]:
        return json.loads(json.dumps(self.state))


def test_health_reports_stable_server_identity_and_run_state() -> None:
    runtime = DASHBOARD.DashboardRuntime(
        optmem_repo=Path("/tmp/optmem"), graphify_bin=Path("/tmp/graphify")
    )
    server = DASHBOARD.DashboardHTTPServer(
        ("127.0.0.1", 0), DASHBOARD._handler(runtime)
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(  # noqa: S310
            f"http://127.0.0.1:{server.server_address[1]}/api/health"
        ) as response:
            payload = json.load(response)
        assert payload == {
            "status": "ok",
            "server_pid": os.getpid(),
            "server_started_at": runtime.server_started_at,
            "run_status": "idle",
        }
        assert DASHBOARD._health_available(
            "127.0.0.1", server.server_address[1]
        )
        assert DASHBOARD._health_matches_pid(
            "127.0.0.1", server.server_address[1], os.getpid()
        )
        assert not DASHBOARD._health_matches_pid(
            "127.0.0.1", server.server_address[1], os.getpid() + 1
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_event_stream_emits_sequence_ids_and_recovers_from_snapshot() -> None:
    runtime = DASHBOARD.DashboardRuntime(
        optmem_repo=Path("/tmp/optmem"), graphify_bin=Path("/tmp/graphify")
    )
    runtime.publish(
        {
            "kind": "progress",
            "point_index": 1,
            "point_total": 8,
            "events": 10,
            "graph_nodes": 3,
            "system": "iris_memory",
            "stage": "ingest",
            "stage_label": "MEDINDO INGESTÃO",
            "completed": 1,
            "total": 11,
            "determinate": True,
        }
    )
    server = DASHBOARD.DashboardHTTPServer(
        ("127.0.0.1", 0), DASHBOARD._handler(runtime)
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.server_address[1], timeout=2
    )
    try:
        connection.request("GET", "/api/events")
        response = connection.getresponse()
        assert response.status == 200
        assert response.getheader("Content-Type") == "text/event-stream; charset=utf-8"
        assert response.readline().decode().strip() == "id: 1"
        data_line = response.readline().decode().strip()
        assert data_line.startswith("data: ")
        event = json.loads(data_line.removeprefix("data: "))
        assert event["kind"] == "snapshot"
        assert event["seq"] == 1
        assert event["state"]["progress"]["completed"] == 1
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_run_endpoint_rejects_cross_origin_and_non_json_requests() -> None:
    runtime = RecordingRuntime()
    server = DASHBOARD.DashboardHTTPServer(
        ("127.0.0.1", 0), DASHBOARD._handler(runtime)
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    def post(*, origin: str, content_type: str) -> int:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        connection.request(
            "POST",
            "/api/run",
            body="{}",
            headers={"Content-Type": content_type, "Origin": origin},
        )
        response = connection.getresponse()
        response.read()
        status = response.status
        connection.close()
        return status

    try:
        assert post(
            origin="https://attacker.example", content_type="application/json"
        ) == 403
        assert post(
            origin=f"http://127.0.0.1:{port}", content_type="text/plain"
        ) == 415
        assert post(
            origin=f"http://127.0.0.1:{port}",
            content_type="application/json; charset=utf-8",
        ) == 202
        assert runtime.started == [{}]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_report_endpoint_fails_closed_then_downloads_completed_result(
    monkeypatch,
) -> None:
    runtime = ReportRuntime()
    server = DASHBOARD.DashboardHTTPServer(
        ("127.0.0.1", 0), DASHBOARD._handler(runtime)
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    def get(path: str) -> tuple[int, dict[str, str], bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read()
        headers = dict(response.getheaders())
        status = response.status
        connection.close()
        return status, headers, body

    try:
        status, _headers, body = get("/api/report")
        assert status == 409
        assert json.loads(body)["error"] == "a completed benchmark result is required"

        runtime.state = {
            "status": "complete",
            "run_id": "run-id",
            "result": {"schema": "result"},
        }
        monkeypatch.setattr(
            DASHBOARD,
            "_technical_report_document",
            lambda result, *, target, run_id: (
                b"<html>report</html>",
                "laudo-tecnico-iris-memory.html",
                "result-sha",
            ),
        )

        invalid_status, _invalid_headers, _invalid_body = get(
            "/api/report?target=unknown"
        )
        assert invalid_status == 422

        status, headers, body = get("/api/report?target=iris_memory")
        assert status == 200
        assert body == b"<html>report</html>"
        assert headers["Content-Type"] == "text/html; charset=utf-8"
        assert headers["Content-Disposition"] == (
            'attachment; filename="laudo-tecnico-iris-memory.html"'
        )
        assert headers["Cache-Control"] == "no-store"
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["X-IRIS-Result-SHA256"] == "result-sha"
        assert headers["ETag"] == (
            '"' + DASHBOARD.hashlib.sha256(body).hexdigest() + '"'
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_stale_or_invalid_pid_files_are_not_reported_as_running(tmp_path: Path) -> None:
    missing = tmp_path / "missing.pid"
    invalid = tmp_path / "invalid.pid"
    invalid.write_text("not-a-pid\n", encoding="utf-8")

    assert DASHBOARD._read_running_pid(missing) is None
    assert DASHBOARD._read_running_pid(invalid) is None


def test_pid_control_fails_closed_without_process_identity(
    tmp_path: Path, monkeypatch
) -> None:
    pid_path = tmp_path / "dashboard.pid"
    pid_path.write_text(f"{os.getpid()}\n", encoding="utf-8")
    original_exists = Path.exists

    def exists_without_proc(path: Path) -> bool:
        if str(path).startswith("/proc/"):
            return False
        return original_exists(path)

    def fail_if_signaled(*_args: object) -> None:
        raise AssertionError("PID must not be probed without a trusted identity source")

    monkeypatch.setattr(Path, "exists", exists_without_proc)
    monkeypatch.setattr(DASHBOARD.os, "kill", fail_if_signaled)

    assert DASHBOARD._read_running_pid(pid_path) is None


def test_daemon_launch_is_rejected_without_process_identity(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(DASHBOARD, "_process_identity_available", lambda: False)
    args = argparse.Namespace(
        pid_file=tmp_path / "dashboard.pid",
        log_file=tmp_path / "dashboard.log",
        host="127.0.0.1",
        port=8765,
        optmem_repo=tmp_path / "optmem",
        graphify_bin=tmp_path / "graphify",
        open=False,
    )

    assert DASHBOARD._launch_daemon(args) == 2
    assert "primeiro plano" in capsys.readouterr().err
    assert not args.pid_file.exists()


def test_daemon_launch_preserves_pid_file_when_port_identity_does_not_match(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    pid_path = tmp_path / "dashboard.pid"
    pid_path.write_text("4242\n", encoding="utf-8")
    args = argparse.Namespace(
        pid_file=pid_path,
        log_file=tmp_path / "dashboard.log",
        host="127.0.0.1",
        port=8765,
        optmem_repo=tmp_path / "optmem",
        graphify_bin=tmp_path / "graphify",
        open=False,
    )
    monkeypatch.setattr(DASHBOARD, "_process_identity_available", lambda: True)
    monkeypatch.setattr(DASHBOARD, "_read_running_pid", lambda _path: 4242)
    monkeypatch.setattr(DASHBOARD, "_health_matches_pid", lambda *_args: False)

    assert DASHBOARD._launch_daemon(args) == 1
    assert "pid-file foi preservado" in capsys.readouterr().err
    assert pid_path.read_text(encoding="utf-8") == "4242\n"


def test_daemon_launch_never_accepts_health_from_another_pid(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    class FakeProcess:
        pid = 4242

        def __init__(self) -> None:
            self.terminated = False

        def poll(self) -> None:
            return None

        def terminate(self) -> None:
            self.terminated = True

        def wait(self, *, timeout: int) -> int:
            assert timeout == 2
            return 0

        def kill(self) -> None:
            raise AssertionError("graceful termination should be enough")

    process = FakeProcess()
    args = argparse.Namespace(
        pid_file=tmp_path / "dashboard.pid",
        log_file=tmp_path / "dashboard.log",
        host="127.0.0.1",
        port=8765,
        optmem_repo=tmp_path / "optmem",
        graphify_bin=tmp_path / "graphify",
        open=False,
    )
    monkeypatch.setattr(DASHBOARD, "_process_identity_available", lambda: True)
    monkeypatch.setattr(DASHBOARD, "_read_running_pid", lambda _path: None)
    monkeypatch.setattr(DASHBOARD, "_health_available", lambda *_args: False)
    monkeypatch.setattr(DASHBOARD, "_health_matches_pid", lambda *_args: False)
    monkeypatch.setattr(DASHBOARD.subprocess, "Popen", lambda *_args, **_kwargs: process)
    monkeypatch.setattr(DASHBOARD.time, "sleep", lambda _seconds: None)

    assert DASHBOARD._launch_daemon(args) == 1
    assert process.terminated is True
    assert not args.pid_file.exists()
    assert "Falha ao iniciar" in capsys.readouterr().err


def test_stop_preserves_pid_file_and_never_signals_on_identity_mismatch(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    pid_path = tmp_path / "dashboard.pid"
    pid_path.write_text("4242\n", encoding="utf-8")
    monkeypatch.setattr(DASHBOARD, "_read_running_pid", lambda _path: 4242)
    monkeypatch.setattr(DASHBOARD, "_health_matches_pid", lambda *_args: False)

    def fail_if_signaled(*_args: object) -> None:
        raise AssertionError("identity mismatch must never send a signal")

    monkeypatch.setattr(DASHBOARD.os, "kill", fail_if_signaled)

    assert (
        DASHBOARD._stop_daemon(pid_path, host="127.0.0.1", port=8765) == 1
    )
    assert "nenhum processo foi encerrado" in capsys.readouterr().err
    assert pid_path.read_text(encoding="utf-8") == "4242\n"
