"use strict";

const SYSTEMS = ["iris_memory", "optmem", "graphify"];
const LABELS = {
  iris_memory: "Iris Memory",
  optmem: "OptMem",
  graphify: "Graphify",
};
const COLORS = {
  iris_memory: "var(--iris)",
  optmem: "var(--optmem)",
  graphify: "var(--graphify)",
};
const SVG_NS = "http://www.w3.org/2000/svg";

const ui = {
  button: document.querySelector("#run-button"),
  status: document.querySelector("#run-status"),
  clock: document.querySelector("#run-clock"),
  connection: document.querySelector("#connection-dot"),
  disclosure: document.querySelector("#benchmark-disclosure"),
  protocolLabel: document.querySelector("#protocol-label"),
  protocolDetail: document.querySelector("#protocol-detail"),
};

const state = {
  status: "idle",
  startedAt: null,
  series: [],
  result: null,
  config: null,
  latestMessage: "Pronto para executar",
};

const charts = [
  { id: "chart-exact-tokens", path: ["token_efficiency", "exact_event"], unit: "proxy", digits: 0, xKey: "events", xLabel: "eventos" },
  { id: "chart-graph-tokens", path: ["token_efficiency", "structural_two_hop"], unit: "proxy", digits: 0, xKey: "graph_nodes", xLabel: "nós do grafo" },
  { id: "chart-exact-latency", path: ["resource_views", "exact_latency_ms"], unit: "ms", digits: 2, xKey: "events", xLabel: "eventos" },
  { id: "chart-graph-latency", path: ["resource_views", "graph_latency_ms"], unit: "ms", digits: 2, xKey: "graph_nodes", xLabel: "nós do grafo" },
  { id: "chart-ingest", path: ["resource_views", "ingest_items_per_second"], unit: "itens/s", digits: 0, xKey: "events", xLabel: "eventos" },
  { id: "chart-storage-item", path: ["resource_views", "event_storage_bytes_per_item"], unit: "B/evento", digits: 1, xKey: "events", xLabel: "eventos" },
  { id: "chart-storage-total", path: ["resource_views", "artifact_storage_bytes"], unit: "bytes", digits: 0, bytes: true, xKey: "events", xLabel: "escala da carga" },
];

function getPath(value, path) {
  return path.reduce((current, key) => current?.[key], value);
}

function formatNumber(value, digits = 0) {
  return new Intl.NumberFormat("pt-BR", {
    maximumFractionDigits: digits,
    minimumFractionDigits: digits,
  }).format(value);
}

function formatBytes(value) {
  if (value < 1024) return `${formatNumber(value)} B`;
  const units = ["KiB", "MiB", "GiB"];
  let current = value / 1024;
  let index = 0;
  while (current >= 1024 && index < units.length - 1) {
    current /= 1024;
    index += 1;
  }
  return `${formatNumber(current, current < 10 ? 2 : 1)} ${units[index]}`;
}

function compactNumber(value) {
  return new Intl.NumberFormat("pt-BR", {
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(value);
}

function metricText(value, spec) {
  if (!Number.isFinite(value)) return "N/D";
  return spec.bytes
    ? formatBytes(value)
    : `${formatNumber(value, spec.digits)} ${spec.unit}`;
}

function svgElement(name, attributes = {}) {
  const element = document.createElementNS(SVG_NS, name);
  for (const [key, value] of Object.entries(attributes)) {
    element.setAttribute(key, value);
  }
  return element;
}

function smoothPath(points) {
  if (!points.length) return "";
  if (points.length === 1) return `M ${points[0].x} ${points[0].y}`;
  let path = `M ${points[0].x} ${points[0].y}`;
  for (let index = 0; index < points.length - 1; index += 1) {
    const before = points[Math.max(0, index - 1)];
    const current = points[index];
    const next = points[index + 1];
    const after = points[Math.min(points.length - 1, index + 2)];
    path += ` C ${current.x + (next.x - before.x) / 6} ${current.y + (next.y - before.y) / 6}, ${next.x - (after.x - current.x) / 6} ${next.y - (after.y - current.y) / 6}, ${next.x} ${next.y}`;
  }
  return path;
}

function renderLineChart(spec) {
  const container = document.querySelector(`#${spec.id}`);
  const series = state.result?.benchmark_series ?? state.series;
  const width = 720;
  const height = 270;
  const plot = { left: 62, right: 704, top: 22, bottom: 222 };
  const allValues = series.flatMap((sample) => {
    const values = getPath(sample, spec.path) ?? {};
    return SYSTEMS.map((system) => values[system]).filter(Number.isFinite);
  });
  const maximum = allValues.length ? Math.max(...allValues) : 1;
  const yMaximum = maximum * 1.12 || 1;
  const xFor = (index) => plot.left + (index * (plot.right - plot.left)) / Math.max(1, series.length - 1);
  const yFor = (value) => plot.bottom - (value / yMaximum) * (plot.bottom - plot.top);
  const svg = svgElement("svg", {
    class: "chart-svg",
    viewBox: `0 0 ${width} ${height}`,
    role: "img",
    "aria-label": `${container.getAttribute("aria-label")}; ${series.length} pontos medidos; linhas são interpolação apenas visual`,
  });

  for (let index = 0; index <= 10; index += 1) {
    const x = plot.left + (index * (plot.right - plot.left)) / 10;
    svg.append(svgElement("line", {
      x1: x,
      y1: plot.top,
      x2: x,
      y2: plot.bottom,
      class: index % 2 ? "chart-grid-line minor" : "chart-grid-line",
    }));
  }
  for (let index = 0; index <= 8; index += 1) {
    const y = plot.top + (index * (plot.bottom - plot.top)) / 8;
    svg.append(svgElement("line", {
      x1: plot.left,
      y1: y,
      x2: plot.right,
      y2: y,
      class: index % 2 ? "chart-grid-line minor" : "chart-grid-line",
    }));
  }

  for (let index = 0; index <= 4; index += 1) {
    const label = svgElement("text", {
      x: plot.left - 9,
      y: plot.top + (index * (plot.bottom - plot.top)) / 4 + 4,
      class: "chart-tick-label",
      "text-anchor": "end",
    });
    label.textContent = compactNumber(yMaximum * (1 - index / 4));
    svg.append(label);
  }

  if (series.length) {
    const indexes = [...new Set([0, Math.floor((series.length - 1) / 2), series.length - 1])];
    for (const index of indexes) {
      const label = svgElement("text", {
        x: xFor(index),
        y: plot.bottom + 19,
        class: "chart-tick-label",
        "text-anchor": index === 0 ? "start" : index === series.length - 1 ? "end" : "middle",
      });
      label.textContent = compactNumber(series[index][spec.xKey]);
      svg.append(label);
    }
  }

  const yLabel = svgElement("text", { x: plot.left, y: 14, class: "chart-axis-label" });
  yLabel.textContent = spec.unit;
  const xLabel = svgElement("text", { x: plot.right, y: height - 7, class: "chart-axis-label", "text-anchor": "end" });
  xLabel.textContent = spec.xLabel;
  svg.append(yLabel, xLabel);

  for (const system of SYSTEMS) {
    const points = series.flatMap((sample, index) => {
      const value = getPath(sample, spec.path)?.[system];
      return Number.isFinite(value) ? [{ x: xFor(index), y: yFor(value), value }] : [];
    });
    if (!points.length) continue;
    const path = svgElement("path", {
      d: smoothPath(points),
      class: "chart-line",
      "data-system": system,
      "data-interpolation": "visual-only",
    });
    path.style.setProperty("--system-color", COLORS[system]);
    svg.append(path);
    for (const point of points) {
      const circle = svgElement("circle", {
        cx: point.x,
        cy: point.y,
        r: 3.2,
        class: "chart-point",
      });
      circle.style.setProperty("--system-color", COLORS[system]);
      const title = svgElement("title");
      title.textContent = `${LABELS[system]}: ${metricText(point.value, spec)}`;
      circle.append(title);
      svg.append(circle);
    }
  }

  if (!series.length) {
    const empty = svgElement("text", {
      x: width / 2,
      y: height / 2,
      class: "chart-axis-label",
      "text-anchor": "middle",
    });
    empty.textContent = "AGUARDANDO START";
    svg.append(empty);
  }

  const legend = document.createElement("div");
  legend.className = "chart-legend";
  const latest = series.at(-1);
  for (const system of SYSTEMS) {
    const value = latest ? getPath(latest, spec.path)?.[system] : null;
    const item = document.createElement("div");
    item.className = "legend-item";
    item.dataset.system = system;
    item.dataset.supported = String(Number.isFinite(value));
    item.style.setProperty("--system-color", COLORS[system]);
    const swatch = document.createElement("span");
    swatch.className = "legend-swatch";
    const name = document.createElement("span");
    name.className = "legend-name";
    name.textContent = LABELS[system];
    const output = document.createElement("span");
    output.className = "legend-value";
    output.textContent = metricText(value, spec);
    item.append(swatch, name, output);
    legend.append(item);
  }
  container.replaceChildren(svg, legend);
}

function render() {
  ui.button.disabled = state.status === "running";
  ui.button.textContent = state.status === "running" ? "Executando…" : "Start";
  ui.status.textContent = state.latestMessage;
  const protocol = state.result?.measurement_protocol;
  const repeats = protocol?.query_repeats ?? state.config?.repeats;
  const experimental = protocol?.experimental ?? (Number.isInteger(repeats) && repeats < 3);
  ui.disclosure.dataset.experimental = String(experimental);
  if (experimental) {
    ui.protocolLabel.textContent = "EXPERIMENTAL";
    ui.protocolDetail.textContent = `${repeats} repetição(ões) de consulta: pontos diagnósticos, sem conclusão ou ranking.`;
  } else if (Number.isInteger(repeats)) {
    ui.protocolLabel.textContent = "PROTOCOLO VÁLIDO";
    ui.protocolDetail.textContent = `${repeats} repetições de consulta; resultado elegível para conclusão.`;
  } else {
    ui.protocolLabel.textContent = "PROTOCOLO";
    ui.protocolDetail.textContent = "Conclusões exigem no mínimo 3 repetições de consulta.";
  }
  for (const spec of charts) renderLineChart(spec);

  const qualification = state.result?.independent_readiness?.qualification;
  for (const system of SYSTEMS) {
    const output = document.querySelector(`#score-${system}`);
    const score = qualification?.[system];
    output.textContent = score ? `${score.passed}/${score.required}` : "—";
  }
}

function resetForRun(config = null) {
  state.status = "running";
  state.startedAt = new Date();
  state.series = [];
  state.result = null;
  state.config = config;
  state.latestMessage = "Executando ponto 1 de 5";
  render();
}

function applySnapshot(snapshot) {
  state.status = snapshot.status ?? "idle";
  state.startedAt = snapshot.started_at ? new Date(snapshot.started_at) : null;
  state.series = snapshot.series ?? snapshot.result?.benchmark_series ?? [];
  state.result = snapshot.result ?? null;
  state.config = snapshot.config ?? snapshot.result?.config ?? null;
  if (state.status === "complete") {
    state.latestMessage = snapshot.result?.measurement_protocol?.experimental
      ? "Execução experimental concluída — sem ranking"
      : "Execução concluída";
  }
  else if (state.status === "running") state.latestMessage = `Executando · ${state.series.length}/5 pontos`;
  else if (state.status === "error") state.latestMessage = snapshot.error ?? "Falha na execução";
  else state.latestMessage = "Pronto para executar";
  render();
}

function handleEvent(event) {
  switch (event.kind) {
    case "snapshot":
      applySnapshot(event.state);
      break;
    case "started":
      if (state.status !== "running") resetForRun(event.config);
      else state.config = event.config;
      break;
    case "sample":
      state.series.push(event.sample);
      state.latestMessage = event.index === event.total
        ? "Finalizando resultados"
        : `Executando ponto ${event.index + 1} de ${event.total}`;
      render();
      break;
    case "complete":
      state.status = "complete";
      state.result = event.result;
      state.series = event.result.benchmark_series ?? state.series;
      state.config = event.result.config ?? state.config;
      state.latestMessage = event.result.measurement_protocol?.experimental
        ? "Execução experimental concluída — sem ranking"
        : "Execução concluída";
      render();
      break;
    case "error":
      state.status = "error";
      state.latestMessage = event.message;
      render();
      break;
    default:
      break;
  }
}

async function startBenchmark() {
  try {
    const response = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error ?? `HTTP ${response.status}`);
    if (state.status !== "running") resetForRun();
  } catch (error) {
    state.status = "error";
    state.latestMessage = error.message;
    render();
  }
}

function updateClock() {
  let elapsed = 0;
  if (state.startedAt) {
    const end = state.status === "running"
      ? Date.now()
      : state.result
        ? state.startedAt.getTime() + state.result.elapsed_seconds * 1000
        : Date.now();
    elapsed = Math.max(0, end - state.startedAt.getTime());
  }
  const minutes = Math.floor(elapsed / 60000);
  const seconds = (elapsed % 60000) / 1000;
  ui.clock.textContent = `${String(minutes).padStart(2, "0")}:${seconds.toFixed(1).padStart(4, "0")}`;
  ui.clock.dateTime = `PT${(elapsed / 1000).toFixed(1)}S`;
}

ui.button.addEventListener("click", startBenchmark);

fetch("/api/state")
  .then((response) => response.json())
  .then(applySnapshot)
  .catch((error) => {
    state.status = "error";
    state.latestMessage = error.message;
    render();
  });

const events = new EventSource("/api/events");
events.onopen = () => {
  ui.connection.dataset.state = "connected";
};
events.onerror = () => {
  ui.connection.dataset.state = "error";
  if (state.status !== "running") {
    state.latestMessage = "Servidor indisponível";
    render();
  }
};
events.onmessage = (message) => {
  try {
    handleEvent(JSON.parse(message.data));
  } catch (error) {
    state.status = "error";
    state.latestMessage = `Evento inválido: ${error.message}`;
    render();
  }
};

setInterval(updateClock, 100);
render();
