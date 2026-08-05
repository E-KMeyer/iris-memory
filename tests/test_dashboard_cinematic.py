from __future__ import annotations

import importlib.util
import sys
import threading
import urllib.request
from pathlib import Path
from types import ModuleType


def _load_dashboard() -> ModuleType:
    source = Path(__file__).parents[1] / "benchmarks" / "dashboard_server.py"
    spec = importlib.util.spec_from_file_location("iris_dashboard_cinematic_target", source)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


DASHBOARD = _load_dashboard()


def test_cinematic_dashboard_assets_are_served_without_external_media() -> None:
    runtime = DASHBOARD.DashboardRuntime(
        optmem_repo=Path("/tmp/optmem"), graphify_bin=Path("/tmp/graphify")
    )
    server = DASHBOARD.DashboardHTTPServer(
        ("127.0.0.1", 0), DASHBOARD._handler(runtime)
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        origin = f"http://127.0.0.1:{server.server_address[1]}"
        with urllib.request.urlopen(origin) as response:  # noqa: S310
            index = response.read().decode("utf-8")
        with urllib.request.urlopen(f"{origin}/cinematic.css") as response:  # noqa: S310
            stylesheet = response.read().decode("utf-8")
            assert response.headers.get_content_type() == "text/css"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert 'href="/cinematic.css"' in index
    assert "Eficiência de memória" in index
    assert 'id="target-selector"' in index
    assert 'id="live-panel"' in index
    assert 'id="review-panel"' in index
    assert 'id="show-grid"' in index
    assert 'id="show-review"' in index
    assert index.count("data-report-download") == 2
    assert index.count("Gerar laudo") == 2
    assert 'id="readiness-decision"' in index
    assert "oito gates independentes" in index
    assert 'id="ingest-boundary"' in index
    assert "Ingestão diagnóstica" in index
    assert "não é ranking universal" in index
    assert index.count('data-metric="') == 7
    assert index.count('role="tab"') == 7
    assert "https://" not in index
    assert "@font-face" not in stylesheet
    assert "--iris: #6556ff" in stylesheet
    assert "--optmem: #008dff" in stylesheet
    assert "--graphify: #14d9ef" in stylesheet
    assert 'body[data-panel="review"] .live-panel' in stylesheet
    assert "prefers-reduced-motion: reduce" in stylesheet
