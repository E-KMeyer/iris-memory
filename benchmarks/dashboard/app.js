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

const ui = {
  form: document.querySelector("#run-form"),
  button: document.querySelector("#run-button"),
  message: document.querySelector("#form-message"),
  connectionDot: document.querySelector("#connection-dot"),
  connectionLabel: document.querySelector("#connection-label"),
  clock: document.querySelector("#run-clock"),
  decision: document.querySelector("#decision-card"),
  decisionTitle: document.querySelector("#decision-title"),
  decisionDetail: document.querySelector("#decision-detail"),
  readiness: document.querySelector("#readiness-table"),
  raw: document.querySelector("#raw-result"),
  limits: document.querySelector("#limits-list"),
  terminal: document.querySelector("#terminal-log"),
  autoscroll: document.querySelector("#autoscroll"),
  clearLog: document.querySelector("#clear-log"),
  tokenAnalysis: document.querySelector("#token-analysis"),
};

const state = {
  status: "idle",
  startedAt: null,
  systems: {},
  series: [],
  result: null,
  phases: Object.fromEntries(SYSTEMS.map((system) => [system, "waiting"])),
};

const charts = [
  { id: "chart-exact-tokens", path: ["token_efficiency", "exact_event"], unit: "tokens", digits: 0, xKey: "events", xLabel: "eventos" },
  { id: "chart-graph-tokens", path: ["token_efficiency", "structural_two_hop"], unit: "tokens", digits: 0, xKey: "graph_nodes", xLabel: "nós do grafo" },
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
  if (value < 1024) return `${formatNumber(value, 0)} B`;
  const units = ["KiB", "MiB", "GiB"];
  let current = value / 1024;
  let index = 0;
  while (current >= 1024 && index < units.length - 1) {
    current /= 1024;
    index += 1;
  }
  return `${formatNumber(current, current < 10 ? 2 : 1)} ${units[index]}`;
}

const SVG_NS = "http://www.w3.org/2000/svg";

function svgElement(name, attributes = {}) {
  const element = document.createElementNS(SVG_NS, name);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  return element;
}

function metricText(value, spec) {
  if (!Number.isFinite(value)) return "N/D";
  return spec.bytes ? formatBytes(value) : `${formatNumber(value, spec.digits)} ${spec.unit}`;
}

function compactNumber(value) {
  return new Intl.NumberFormat("pt-BR", { notation: "compact", maximumFractionDigits: 1 }).format(value);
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
    const control1 = {
      x: current.x + (next.x - before.x) / 6,
      y: current.y + (next.y - before.y) / 6,
    };
    const control2 = {
      x: next.x - (after.x - current.x) / 6,
      y: next.y - (after.y - current.y) / 6,
    };
    path += ` C ${control1.x} ${control1.y}, ${control2.x} ${control2.y}, ${next.x} ${next.y}`;
  }
  return path;
}

function renderLineChart(spec, series) {
  const container = document.querySelector(`#${spec.id}`);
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
    "aria-label": `${container.getAttribute("aria-label")}; ${series.length} pontos reais medidos`,
    preserveAspectRatio: "xMidYMid meet",
  });

  for (let index = 0; index <= 10; index += 1) {
    const x = plot.left + (index * (plot.right - plot.left)) / 10;
    svg.append(svgElement("line", { x1: x, y1: plot.top, x2: x, y2: plot.bottom, class: index % 2 ? "chart-grid-line minor" : "chart-grid-line" }));
  }
  for (let index = 0; index <= 8; index += 1) {
    const y = plot.top + (index * (plot.bottom - plot.top)) / 8;
    svg.append(svgElement("line", { x1: plot.left, y1: y, x2: plot.right, y2: y, class: index % 2 ? "chart-grid-line minor" : "chart-grid-line" }));
  }

  for (let index = 0; index <= 4; index += 1) {
    const value = yMaximum * (1 - index / 4);
    const label = svgElement("text", { x: plot.left - 9, y: plot.top + (index * (plot.bottom - plot.top)) / 4 + 4, class: "chart-tick-label", "text-anchor": "end" });
    label.textContent = compactNumber(value);
    svg.append(label);
  }

  if (series.length) {
    const labelIndexes = [...new Set([0, Math.floor((series.length - 1) / 2), series.length - 1])];
    for (const index of labelIndexes) {
      const label = svgElement("text", { x: xFor(index), y: plot.bottom + 19, class: "chart-tick-label", "text-anchor": index === 0 ? "start" : index === series.length - 1 ? "end" : "middle" });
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
    const path = svgElement("path", { d: smoothPath(points), class: "chart-line" });
    path.style.setProperty("--system-color", COLORS[system]);
    svg.append(path);
    for (const point of points) {
      const circle = svgElement("circle", { cx: point.x, cy: point.y, r: 3.2, class: "chart-point" });
      circle.style.setProperty("--system-color", COLORS[system]);
      const title = svgElement("title");
      title.textContent = `${LABELS[system]}: ${metricText(point.value, spec)}`;
      circle.append(title);
      svg.append(circle);
    }
  }

  if (!series.length) {
    const empty = svgElement("text", { x: width / 2, y: height / 2, class: "chart-axis-label", "text-anchor": "middle" });
    empty.textContent = "AGUARDANDO O PRIMEIRO PONTO MEDIDO";
    svg.append(empty);
  }

  const legend = document.createElement("div");
  legend.className = "chart-legend";
  const latest = series.at(-1);
  for (const system of SYSTEMS) {
    const value = latest ? getPath(latest, spec.path)?.[system] : null;
    const item = document.createElement("div");
    item.className = "legend-item";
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

function renderCharts() {
  const series = state.result?.benchmark_series ?? state.series;
  for (const spec of charts) renderLineChart(spec, series);

  const latest = series.at(-1);
  const irisTokens = latest?.token_efficiency?.structural_two_hop?.iris_memory;
  const graphifyTokens = latest?.token_efficiency?.structural_two_hop?.graphify;
  if (!Number.isFinite(irisTokens) || !Number.isFinite(graphifyTokens)) {
    ui.tokenAnalysis.textContent = series.length
      ? `Curvas parciais: ${series.length} ponto(s) real(is) recebido(s).`
      : "Aguardando amostras reais.";
    return;
  }
  const gap = irisTokens - graphifyTokens;
  const reduction = gap > 0 ? (100 * gap) / irisTokens : 0;
  if (gap > 0) {
    ui.tokenAnalysis.replaceChildren();
    const strong = document.createElement("strong");
    strong.textContent = `Alvo IRIS: reduzir ${formatNumber(reduction, 1)}%`;
    ui.tokenAnalysis.append(
      strong,
      document.createTextNode(` do contexto estrutural (${formatNumber(gap, 0)} tokens de diferença) sem perder cobertura.`),
    );
  } else {
    ui.tokenAnalysis.textContent = "A IRIS não apresentou desvantagem de tokens na consulta estrutural desta execução.";
  }
}

function gateBadge(passed) {
  const badge = document.createElement("span");
  badge.className = passed ? "gate-pass" : "gate-fail";
  badge.textContent = passed ? "● PASSOU" : "× FALHOU";
  return badge;
}

function renderReadiness() {
  const readiness = state.result?.independent_readiness;
  if (!readiness) {
    ui.readiness.innerHTML = '<div class="empty-state">Os gates aparecerão ao final da primeira execução.</div>';
    return;
  }

  const table = document.createElement("table");
  table.className = "readiness-table";
  const thead = document.createElement("thead");
  const header = document.createElement("tr");
  for (const label of ["Capacidade obrigatória", ...SYSTEMS.map((system) => LABELS[system])]) {
    const cell = document.createElement("th");
    cell.scope = "col";
    cell.textContent = label;
    header.append(cell);
  }
  thead.append(header);

  const tbody = document.createElement("tbody");
  for (const [gate, label] of Object.entries(readiness.gate_labels)) {
    const row = document.createElement("tr");
    const heading = document.createElement("th");
    heading.scope = "row";
    heading.textContent = label;
    row.append(heading);
    for (const system of SYSTEMS) {
      const cell = document.createElement("td");
      cell.append(gateBadge(readiness.gates[system][gate]));
      row.append(cell);
    }
    tbody.append(row);
  }

  const tfoot = document.createElement("tfoot");
  const totalRow = document.createElement("tr");
  const totalLabel = document.createElement("td");
  totalLabel.textContent = "QUALIFICAÇÃO";
  totalRow.append(totalLabel);
  for (const system of SYSTEMS) {
    const item = readiness.qualification[system];
    const cell = document.createElement("td");
    cell.textContent = `${item.passed}/${item.required} · ${item.qualified ? "QUALIFICADO" : "INCOMPLETO"}`;
    totalRow.append(cell);
  }
  tfoot.append(totalRow);
  table.append(thead, tbody, tfoot);
  ui.readiness.replaceChildren(table);
}

function renderDecision() {
  const decision = state.result?.independent_readiness?.decision;
  if (decision) {
    ui.decision.dataset.status = decision.status;
    ui.decisionTitle.textContent = decision.headline;
    ui.decisionDetail.textContent = decision.detail;
    return;
  }
  if (state.status === "running") {
    ui.decision.dataset.status = "running";
    ui.decisionTitle.textContent = "Provas em execução — conclusão bloqueada";
    ui.decisionDetail.textContent = "Os gráficos são preenchidos fase a fase; a decisão só aparece depois dos oito gates.";
  } else if (state.status === "error") {
    ui.decision.dataset.status = "gap";
    ui.decisionTitle.textContent = "Execução interrompida";
    ui.decisionDetail.textContent = "Consulte o terminal para identificar a falha antes de interpretar os resultados parciais.";
  } else {
    ui.decision.dataset.status = "idle";
    ui.decisionTitle.textContent = "Execute o teste para qualificar os candidatos";
    ui.decisionDetail.textContent = "Nenhuma conclusão será inferida antes das provas obrigatórias.";
  }
}

function renderPhases() {
  for (const system of SYSTEMS) {
    const card = document.querySelector(`.phase-card[data-system="${system}"]`);
    const status = state.phases[system];
    const labels = {
      waiting: "Aguardando execução",
      running: "Coletando métricas ao vivo",
      complete: "Medição concluída",
      error: "Falha na execução",
    };
    card.dataset.state = status;
    card.querySelector("small").textContent = labels[status] ?? status;
  }
}

function renderEvidence() {
  ui.raw.textContent = state.result ? JSON.stringify(state.result, null, 2) : "Nenhum resultado disponível.";
  if (state.result?.limits) {
    ui.limits.replaceChildren(
      ...state.result.limits.map((item) => {
        const li = document.createElement("li");
        li.textContent = item;
        return li;
      }),
    );
  }
}

function render() {
  const running = state.status === "running";
  ui.form.dataset.running = String(running);
  ui.button.disabled = running;
  for (const input of ui.form.querySelectorAll("input")) input.disabled = running;
  renderDecision();
  renderPhases();
  renderReadiness();
  renderCharts();
  renderEvidence();
}

function appendLog(message, level = "info", timestamp = new Date().toISOString()) {
  if (ui.terminal.querySelector(".log-muted") && ui.terminal.childNodes.length === 1) {
    ui.terminal.replaceChildren();
  }
  const line = document.createElement("span");
  const time = new Date(timestamp).toLocaleTimeString("pt-BR", { hour12: false });
  line.className = level === "info" ? "" : `log-${level}`;
  const timeNode = document.createElement("span");
  timeNode.className = "log-time";
  timeNode.textContent = `[${time}] `;
  line.append(timeNode, document.createTextNode(message));
  ui.terminal.append(line, document.createTextNode("\n"));
  if (ui.autoscroll.checked) ui.terminal.scrollTop = ui.terminal.scrollHeight;
}

function resetForRun(config) {
  state.status = "running";
  state.startedAt = new Date();
  state.systems = {};
  state.series = [];
  state.result = null;
  state.phases = Object.fromEntries(SYSTEMS.map((system) => [system, "waiting"]));
  ui.message.textContent = "";
  appendLog(`$ benchmark --events ${config.events} --graph-nodes ${config.graph_nodes} --repeats ${config.repeats} --samples ${config.samples}`, "notice");
  render();
}

function applySnapshot(snapshot) {
  state.status = snapshot.status ?? "idle";
  state.startedAt = snapshot.started_at ? new Date(snapshot.started_at) : null;
  state.systems = snapshot.systems ?? {};
  state.series = snapshot.series ?? snapshot.result?.benchmark_series ?? [];
  state.result = snapshot.result ?? null;
  if (snapshot.defaults) {
    document.querySelector("#events").value = snapshot.defaults.events;
    document.querySelector("#graph-nodes").value = snapshot.defaults.graph_nodes;
    document.querySelector("#repeats").value = snapshot.defaults.repeats;
    document.querySelector("#samples").value = snapshot.defaults.samples;
  }
  if (state.status === "running") {
    for (const system of Object.keys(state.systems)) state.phases[system] = "running";
    if (snapshot.phase) state.phases[snapshot.phase.system] = snapshot.phase.status;
  } else if (state.status === "complete") {
    state.phases = Object.fromEntries(SYSTEMS.map((system) => [system, "complete"]));
  }
  render();
}

function handleEvent(event) {
  switch (event.kind) {
    case "snapshot":
      applySnapshot(event.state);
      break;
    case "started":
      if (state.status !== "running") resetForRun(event.config);
      appendLog(event.message, "success", event.timestamp);
      break;
    case "phase":
      state.phases[event.system] = event.status;
      renderPhases();
      break;
    case "system":
      state.systems[event.system] = event.data;
      break;
    case "sample":
      state.series.push(event.sample);
      renderCharts();
      break;
    case "log":
      appendLog(event.message, event.level, event.timestamp);
      break;
    case "complete":
      state.status = "complete";
      state.result = event.result;
      state.series = event.result.benchmark_series ?? state.series;
      state.phases = Object.fromEntries(SYSTEMS.map((system) => [system, "complete"]));
      appendLog(`Execução concluída em ${formatNumber(event.result.elapsed_seconds, 2)} s`, "success", event.timestamp);
      render();
      break;
    case "error":
      state.status = "error";
      appendLog(event.message, "error", event.timestamp);
      render();
      break;
    default:
      break;
  }
}

async function runBenchmark(event) {
  event.preventDefault();
  const config = {
    events: Number(document.querySelector("#events").value),
    graph_nodes: Number(document.querySelector("#graph-nodes").value),
    repeats: Number(document.querySelector("#repeats").value),
    samples: Number(document.querySelector("#samples").value),
  };
  ui.message.textContent = "";
  try {
    const response = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(config),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error ?? `HTTP ${response.status}`);
    if (state.status !== "running") resetForRun(config);
  } catch (error) {
    ui.message.textContent = error.message;
    appendLog(`Não foi possível iniciar: ${error.message}`, "error");
  }
}

function updateClock() {
  let elapsed = 0;
  if (state.startedAt) {
    const end = state.status === "running" ? Date.now() : state.result
      ? state.startedAt.getTime() + state.result.elapsed_seconds * 1000
      : Date.now();
    elapsed = Math.max(0, end - state.startedAt.getTime());
  }
  const minutes = Math.floor(elapsed / 60000);
  const seconds = (elapsed % 60000) / 1000;
  ui.clock.textContent = `${String(minutes).padStart(2, "0")}:${seconds.toFixed(1).padStart(4, "0")}`;
  ui.clock.dateTime = `PT${(elapsed / 1000).toFixed(1)}S`;
}

ui.form.addEventListener("submit", runBenchmark);
ui.clearLog.addEventListener("click", () => {
  ui.terminal.replaceChildren();
  appendLog("Terminal limpo pelo operador.", "muted");
});

fetch("/api/state")
  .then((response) => response.json())
  .then(applySnapshot)
  .catch((error) => appendLog(`Falha ao ler estado inicial: ${error.message}`, "error"));

const events = new EventSource("/api/events");
events.onopen = () => {
  ui.connectionDot.dataset.state = "connected";
  ui.connectionLabel.textContent = "Ao vivo";
};
events.onerror = () => {
  ui.connectionDot.dataset.state = "error";
  ui.connectionLabel.textContent = "Reconectando";
};
events.onmessage = (message) => {
  try {
    handleEvent(JSON.parse(message.data));
  } catch (error) {
    appendLog(`Evento inválido: ${error.message}`, "error");
  }
};

setInterval(updateClock, 100);
render();
