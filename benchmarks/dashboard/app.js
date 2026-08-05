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
  buttonLabel: document.querySelector("#run-button span"),
  status: document.querySelector("#run-status"),
  clock: document.querySelector("#run-clock"),
  connection: document.querySelector("#connection-dot"),
  disclosure: document.querySelector("#benchmark-disclosure"),
  protocolLabel: document.querySelector("#protocol-label"),
  protocolDetail: document.querySelector("#protocol-detail"),
  progress: document.querySelector("#run-progress"),
  progressLabel: document.querySelector("#run-progress-label"),
  decisionHeadline: document.querySelector("#decision-headline"),
  decisionDetail: document.querySelector("#decision-detail"),
  signalCoverage: document.querySelector("#signal-coverage"),
  signalCoverageNote: document.querySelector("#signal-coverage-note"),
  signalContext: document.querySelector("#signal-context"),
  signalContextNote: document.querySelector("#signal-context-note"),
  signalLatency: document.querySelector("#signal-latency"),
  signalLatencyNote: document.querySelector("#signal-latency-note"),
  signalIngest: document.querySelector("#signal-ingest"),
  signalIngestNote: document.querySelector("#signal-ingest-note"),
};

const state = {
  status: "idle",
  startedAt: null,
  series: [],
  result: null,
  config: null,
  totalPoints: 5,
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

function comparisonText(primary, baseline, noun, { higherIsBetter = false } = {}) {
  if (!Number.isFinite(primary) || !Number.isFinite(baseline) || baseline === 0) return null;
  const ratio = primary / baseline;
  if (Math.abs(ratio - 1) < 0.015) return `Praticamente igual ao ${noun}`;
  const relation = ratio > 1
    ? `${formatNumber(ratio, 1)}×`
    : `${formatNumber(1 / ratio, 1)}×`;
  if (higherIsBetter) {
    return ratio > 1 ? `${relation} a vazão do ${noun}` : `${relation} abaixo do ${noun}`;
  }
  return ratio > 1 ? `${relation} o custo do ${noun}` : `${relation} mais econômica que ${noun}`;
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
  const series = state.result?.benchmark_series ?? state.series ?? [];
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

  const latest = series.at(-1);
  const description = svgElement("desc");
  description.textContent = latest
    ? SYSTEMS.map((system) => {
      const value = getPath(latest, spec.path)?.[system];
      return `${LABELS[system]} ${metricText(value, spec)}`;
    }).join("; ")
    : "Nenhuma medição disponível.";
  svg.append(description);

  const gradientId = `${spec.id}-iris-area`;
  const definitions = svgElement("defs");
  const gradient = svgElement("linearGradient", {
    id: gradientId,
    x1: "0",
    y1: "0",
    x2: "0",
    y2: "1",
  });
  gradient.append(
    svgElement("stop", { offset: "0%", "stop-color": "#6556ff", "stop-opacity": "0.18" }),
    svgElement("stop", { offset: "100%", "stop-color": "#6556ff", "stop-opacity": "0" }),
  );
  definitions.append(gradient);
  svg.append(definitions);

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

  const pointsBySystem = Object.fromEntries(SYSTEMS.map((system) => [
    system,
    series.flatMap((sample, index) => {
      const value = getPath(sample, spec.path)?.[system];
      return Number.isFinite(value) ? [{ x: xFor(index), y: yFor(value), value }] : [];
    }),
  ]));

  const irisPoints = pointsBySystem.iris_memory;
  if (irisPoints.length > 1) {
    const area = svgElement("path", {
      d: `${smoothPath(irisPoints)} L ${irisPoints.at(-1).x} ${plot.bottom} L ${irisPoints[0].x} ${plot.bottom} Z`,
      class: "chart-area",
      fill: `url(#${gradientId})`,
      "aria-hidden": "true",
    });
    svg.append(area);
  }

  if (series.length) {
    svg.append(svgElement("line", {
      x1: xFor(series.length - 1),
      y1: plot.top,
      x2: xFor(series.length - 1),
      y2: plot.bottom,
      class: "chart-scan-line",
      "aria-hidden": "true",
    }));
  }

  for (const system of SYSTEMS) {
    const points = pointsBySystem[system];
    if (!points.length) continue;
    const path = svgElement("path", {
      d: smoothPath(points),
      class: "chart-line",
      "data-system": system,
      "data-interpolation": "visual-only",
    });
    path.style.setProperty("--system-color", COLORS[system]);
    svg.append(path);
    for (const [index, point] of points.entries()) {
      const circle = svgElement("circle", {
        cx: point.x,
        cy: point.y,
        r: 3.2,
        class: "chart-point",
      });
      circle.style.setProperty("--system-color", COLORS[system]);
      circle.style.animationDelay = `${index * 45}ms`;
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
      class: "chart-empty",
      "text-anchor": "middle",
    });
    empty.textContent = "AGUARDANDO START";
    svg.append(empty);
  }

  const legend = document.createElement("div");
  legend.className = "chart-legend";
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
  container.closest(".chart-card").dataset.hasData = String(Boolean(series.length));
}

function renderProgress() {
  const maximum = Math.max(1, state.totalPoints);
  while (ui.progress.children.length < maximum) {
    const step = document.createElement("span");
    step.dataset.step = String(ui.progress.children.length + 1);
    const indicator = document.createElement("i");
    const label = document.createElement("b");
    label.textContent = "…";
    step.append(indicator, label);
    ui.progress.append(step);
  }
  const count = Math.min(maximum, state.result?.benchmark_series?.length ?? state.series.length);
  ui.progress.style.gridTemplateColumns = `repeat(${maximum}, minmax(0, 1fr))`;
  ui.progress.setAttribute("aria-valuemax", String(maximum));
  ui.progress.setAttribute("aria-valuenow", String(count));
  ui.progressLabel.textContent = `${count} / ${maximum}`;
  for (const [index, step] of [...ui.progress.children].entries()) {
    step.hidden = index >= maximum;
    let stepState = "waiting";
    if (index < count) stepState = "complete";
    else if (state.status === "running" && index === count) stepState = "active";
    step.dataset.state = stepState;
    const measured = (state.result?.benchmark_series ?? state.series)[index];
    if (measured) step.querySelector("b").textContent = compactNumber(measured.events);
  }
}

function renderSignals() {
  const series = state.result?.benchmark_series ?? state.series;
  const latest = series.at(-1);
  const qualification = state.result?.independent_readiness?.qualification?.iris_memory;

  if (qualification) {
    ui.signalCoverage.textContent = `${qualification.passed} / ${qualification.required}`;
    ui.signalCoverageNote.textContent = `${formatNumber(qualification.coverage_percent, 1)}% dos gates obrigatórios`;
  } else {
    ui.signalCoverage.textContent = "—";
    ui.signalCoverageNote.textContent = "Aguardando os oito gates";
  }

  const structural = latest?.token_efficiency?.structural_two_hop ?? {};
  ui.signalContext.textContent = Number.isFinite(structural.iris_memory)
    ? `${formatNumber(structural.iris_memory)} proxy`
    : "—";
  ui.signalContextNote.textContent = comparisonText(
    structural.iris_memory,
    structural.graphify,
    "Graphify",
  ) ?? "Proxy do último ponto";

  const exactLatency = latest?.resource_views?.exact_latency_ms ?? {};
  ui.signalLatency.textContent = Number.isFinite(exactLatency.iris_memory)
    ? `${formatNumber(exactLatency.iris_memory, 2)} ms`
    : "—";
  ui.signalLatencyNote.textContent = comparisonText(
    exactLatency.iris_memory,
    exactLatency.optmem,
    "OptMem",
  ) ?? "Mediana da Iris";

  const ingest = latest?.resource_views?.ingest_items_per_second ?? {};
  ui.signalIngest.textContent = Number.isFinite(ingest.iris_memory)
    ? `${compactNumber(ingest.iris_memory)} /s`
    : "—";
  ui.signalIngestNote.textContent = comparisonText(
    ingest.iris_memory,
    ingest.optmem,
    "OptMem",
    { higherIsBetter: true },
  ) ?? "Persistida e consultável";
}

function renderDecision() {
  const decision = state.result?.independent_readiness?.decision;
  if (decision) {
    ui.decisionHeadline.textContent = decision.headline;
    ui.decisionDetail.textContent = decision.detail;
  } else if (state.status === "running") {
    ui.decisionHeadline.textContent = "Coletando evidência";
    ui.decisionDetail.textContent = "Os sinais aparecem conforme cada carga real é concluída. Nenhuma conclusão é antecipada.";
  } else if (state.status === "error") {
    ui.decisionHeadline.textContent = "Execução interrompida";
    ui.decisionDetail.textContent = state.latestMessage;
  } else {
    ui.decisionHeadline.textContent = "Pronto para executar";
    ui.decisionDetail.textContent = "A eficácia funcional é verificada antes do consumo de recursos. Pressione Start para iniciar cinco cargas reais.";
  }
}

function render() {
  document.body.dataset.runState = state.status;
  ui.button.disabled = state.status === "running";
  ui.buttonLabel.textContent = state.status === "running" ? "Executando" : "Start";
  ui.status.textContent = state.latestMessage;
  const protocol = state.result?.measurement_protocol;
  const repeats = protocol?.query_repeats ?? state.config?.repeats;
  const experimental = protocol?.experimental ?? (Number.isInteger(repeats) && repeats < 3);
  const conclusionEligible = protocol?.conclusion_eligible
    ?? (Number.isInteger(repeats) && repeats >= 3);
  ui.disclosure.dataset.experimental = String(!conclusionEligible);
  if (experimental) {
    ui.protocolLabel.textContent = "EXPERIMENTAL";
    ui.protocolDetail.textContent = `${repeats} repetição(ões) de consulta: pontos diagnósticos, sem conclusão ou ranking.`;
  } else if (conclusionEligible && Number.isInteger(repeats)) {
    ui.protocolLabel.textContent = "PROTOCOLO VÁLIDO";
    ui.protocolDetail.textContent = `${repeats} repetições com proveniência limpa; resultado elegível para conclusão.`;
  } else if (Number.isInteger(repeats)) {
    ui.protocolLabel.textContent = "NÃO REPRODUZÍVEL";
    const reasons = protocol?.ineligibility_reasons ?? [];
    ui.protocolDetail.textContent = reasons.length
      ? `Sem conclusão ou ranking: ${reasons.join("; ")}.`
      : "Sem conclusão ou ranking: a proveniência desta execução não é reproduzível.";
  } else {
    ui.protocolLabel.textContent = "PROTOCOLO";
    ui.protocolDetail.textContent = "Conclusões exigem no mínimo 3 repetições de consulta.";
  }
  for (const spec of charts) renderLineChart(spec);
  renderProgress();
  renderSignals();
  renderDecision();

  const qualification = state.result?.independent_readiness?.qualification;
  for (const system of SYSTEMS) {
    const output = document.querySelector(`#score-${system}`);
    const score = qualification?.[system];
    output.textContent = score ? `${score.passed}/${score.required}` : "—";
    const coverage = document.querySelector(`#coverage-${system}`);
    coverage.style.width = score ? `${score.coverage_percent}%` : "0%";
  }
}

function completionMessage(result) {
  if (result?.measurement_protocol?.experimental) {
    return "Execução experimental concluída — sem ranking";
  }
  if (result?.measurement_protocol?.conclusion_eligible === false) {
    return "Execução diagnóstica concluída — proveniência inelegível";
  }
  return "Execução concluída";
}

function resetForRun(config = null) {
  state.status = "running";
  state.startedAt = new Date();
  state.series = [];
  state.result = null;
  state.config = config;
  state.totalPoints = config?.samples ?? 5;
  state.latestMessage = `Executando ponto 1 de ${state.totalPoints}`;
  render();
}

function applySnapshot(snapshot) {
  state.status = snapshot.status ?? "idle";
  state.startedAt = snapshot.started_at ? new Date(snapshot.started_at) : null;
  state.series = snapshot.series ?? snapshot.result?.benchmark_series ?? [];
  state.result = snapshot.result ?? null;
  state.config = snapshot.config ?? snapshot.result?.config ?? null;
  state.totalPoints = snapshot.point_total
    ?? snapshot.result?.benchmark_series?.length
    ?? snapshot.config?.samples
    ?? 5;
  if (state.status === "complete") {
    state.latestMessage = completionMessage(snapshot.result);
  }
  else if (state.status === "running") state.latestMessage = `Executando · ${state.series.length}/${state.totalPoints} pontos`;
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
      state.totalPoints = event.total;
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
      state.latestMessage = completionMessage(event.result);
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
