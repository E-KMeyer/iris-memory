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
        with urllib.request.urlopen(f"{origin}/app.js") as response:  # noqa: S310
            application = response.read().decode("utf-8")
            assert response.headers.get_content_type() in {
                "application/javascript",
                "text/javascript",
            }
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
    assert 'id="run-stage-progress"' in index
    assert 'aria-label="Progresso da etapa atual"' in index
    assert 'aria-busy="false"' in index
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
    assert ".chart-line-provisional" in stylesheet
    assert ".chart-point-provisional" in stylesheet
    assert "@keyframes stage-indeterminate" in stylesheet
    assert "@keyframes reveal-segment" in stylesheet
    assert "prefers-reduced-motion: reduce" in stylesheet
    assert 'ui.buttonLabel.textContent = running ? "Carregando" : "Start"' in application


def test_streaming_ui_preserves_authoritative_results_and_recovers_event_gaps() -> None:
    root = Path(__file__).parents[1]
    application = (root / "benchmarks" / "dashboard" / "app.js").read_text(
        encoding="utf-8"
    )
    index = (root / "benchmarks" / "dashboard" / "index.html").read_text(
        encoding="utf-8"
    )
    stylesheet = (
        root / "benchmarks" / "dashboard" / "cinematic.css"
    ).read_text(encoding="utf-8")

    assert 'id="run-stage-system"' in index
    assert 'id="run-stage-label"' in index
    assert 'id="run-stage-detail"' in index
    assert 'id="run-stage-progress"' in index
    assert 'aria-busy="false"' in index

    assert "provisional: null" in application
    assert "function provisionalSample()" in application
    assert "function getChartSeries(spec = null)" in application
    assert "const latest = getSeries().at(-1);" in application
    assert 'case "observation":' in application
    assert 'case "timed_out":' in application
    assert "state.provisional = null;" in application
    assert '"data-provisional": "true"' in application
    assert "visual-only-between-observed-endpoints-no-extrapolation" in application

    assert "requestAnimationFrame" in application
    assert "sequence <= state.lastSeq" in application
    assert "sequence > state.lastSeq + 1" in application
    assert 'fetch("/api/state", { cache: "no-store" })' in application
    assert 'state.connectionState = "reconciling"' in application

    assert '.stage-track[data-state="indeterminate"]' in stylesheet
    assert ".chart-line-provisional" in stylesheet
    assert ".chart-point-provisional" in stylesheet
    assert "@keyframes reveal-segment" in stylesheet
    assert "animation: none !important" in stylesheet
    assert "overflow: hidden" in stylesheet
