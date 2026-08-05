from __future__ import annotations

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
