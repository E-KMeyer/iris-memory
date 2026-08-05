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
const OUTCOME_LABELS = {
  pending: "—",
  frontier: "VENCE",
  measured: "PERDE",
  unsupported: "N/D",
  ineligible: "INELEGÍVEL",
  diagnostic: "DIAGNÓSTICO",
};

const charts = [
  { key: "exact-tokens", id: "chart-exact-tokens", group: "CONTEXTO", title: "Recuperação exata", path: ["token_efficiency", "exact_event"], unit: "proxy", digits: 0, xKey: "events", xLabel: "eventos", direction: "lower", caveat: "Proxy comum sobre saídas assimétricas; mede tamanho do artefato, não equivalência funcional." },
  { key: "graph-tokens", id: "chart-graph-tokens", group: "CONTEXTO", title: "Consulta estrutural", path: ["token_efficiency", "structural_two_hop"], unit: "proxy", digits: 0, xKey: "graph_nodes", xLabel: "nós", direction: "lower", caveat: "Frontier da tarefa estrutural correta no último ponto; não é ranking universal." },
  { key: "exact-latency", id: "chart-exact-latency", group: "LATÊNCIA", title: "Recuperação exata", path: ["resource_views", "exact_latency_ms"], unit: "ms", digits: 2, xKey: "events", xLabel: "eventos", direction: "lower", caveat: "Saídas assimétricas: IRIS serializa JSON rico; OptMem devolve uma linha. É a latência qualificada dessa métrica, não ranking universal." },
  { key: "graph-latency", id: "chart-graph-latency", group: "LATÊNCIA", title: "Consulta estrutural", path: ["resource_views", "graph_latency_ms"], unit: "ms", digits: 2, xKey: "graph_nodes", xLabel: "nós", direction: "lower", caveat: "Latência da tarefa estrutural correta no último ponto; não é ranking universal." },
  { key: "ingest", id: "chart-ingest", group: "VAZÃO", title: "Ingestão durável", path: ["resource_views", "ingest_items_per_second"], unit: "itens/s", digits: 0, xKey: "events", xLabel: "eventos", direction: "higher", comparable: false, caveat: "Curva diagnóstica: IRIS in-process × OptMem CLI fresca; sem classificação." },
  { key: "storage-item", id: "chart-storage-item", group: "ARMAZENAMENTO", title: "Bytes por evento", path: ["resource_views", "event_storage_bytes_per_item"], unit: "B/evento", digits: 1, xKey: "events", xLabel: "eventos", direction: "lower", caveat: "Bytes do artefato de ingestão por evento; responsabilidades armazenadas diferem." },
  { key: "storage-total", id: "chart-storage-total", group: "ARMAZENAMENTO", title: "Artefato total", path: ["resource_views", "artifact_storage_bytes"], unit: "bytes", digits: 0, bytes: true, dualScale: true, xLabel: "eventos / nós", direction: "lower", comparable: false, caveat: "Artefatos não equivalentes: ledger + grafo + índices, log cru e JSON de grafo; sem classificação." },
];

const ui = {
  button: document.querySelector("#run-button"),
  buttonLabel: document.querySelector("#run-button span"),
  status: document.querySelector("#run-status"),
  clock: document.querySelector("#run-clock"),
  connection: document.querySelector("#connection-dot"),
  targetSelector: document.querySelector("#target-selector"),
  targetButtons: [...document.querySelectorAll("[data-target]")],
  progress: document.querySelector("#run-progress"),
  progressLabel: document.querySelector("#run-progress-label"),
  protocolLabel: document.querySelector("#protocol-label"),
  protocolRepeats: document.querySelector("#protocol-repeats"),
  targetResult: document.querySelector(".target-result"),
  targetResultLabel: document.querySelector("#target-result-label"),
  targetResultDetail: document.querySelector("#target-result-detail"),
  readinessDecision: document.querySelector("#readiness-decision"),
  readinessStatus: document.querySelector("#readiness-status"),
  readinessHeadline: document.querySelector("#readiness-headline"),
  readinessDetail: document.querySelector("#readiness-detail"),
  metricCaveat: document.querySelector("#metric-caveat"),
  livePanel: document.querySelector("#live-panel"),
  liveModeLabel: document.querySelector("#live-mode-label"),
  liveTitle: document.querySelector("#live-title"),
  showGridButton: document.querySelector("#show-grid"),
  showReviewButton: document.querySelector("#show-review"),
  reportButtons: [...document.querySelectorAll("[data-report-download]")],
  reviewPanel: document.querySelector("#review-panel"),
  metricTabs: [...document.querySelectorAll("[data-chart]")],
  analysisCard: document.querySelector("#analysis-card"),
  analysisGroup: document.querySelector("#analysis-group"),
  analysisTitle: document.querySelector("#analysis-title"),
  analysisUnit: document.querySelector("#analysis-unit"),
  analysisChart: document.querySelector("#analysis-chart"),
  analysisScale: document.querySelector("#analysis-scale"),
  analysisValues: document.querySelector("#analysis-values"),
  analysisDirection: document.querySelector("#analysis-direction"),
  analysisPoints: document.querySelector("#analysis-points"),
  analysisTarget: document.querySelector("#analysis-target"),
  analysisOutcome: document.querySelector("#analysis-outcome"),
};

const storedTarget = localStorage.getItem("iris-benchmark-target");
const state = {
  status: "idle",
  startedAt: null,
  series: [],
  result: null,
  config: null,
  totalPoints: 5,
  latestMessage: "Pronto",
  target: SYSTEMS.includes(storedTarget) ? storedTarget : "iris_memory",
  activeMetric: charts[0].key,
  metricSwapTimer: null,
  panelMode: "live",
  reportBusy: false,
};

function getPath(value, path) {
  return path.reduce((current, key) => current?.[key], value);
}

function getSeries() {
  return state.result?.benchmark_series ?? state.series ?? [];
}

function decisionEligible() {
  return state.result?.measurement_protocol?.conclusion_eligible === true;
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

function scaleText(sample, spec, { accessible = false } = {}) {
  if (!sample) return "—";
  if (spec.dualScale) {
    if (accessible) return `${formatNumber(sample.events)} eventos / ${formatNumber(sample.graph_nodes)} nós`;
    return `${compactNumber(sample.events)} ev / ${compactNumber(sample.graph_nodes)} nós`;
  }
  if (accessible) return `${formatNumber(sample[spec.xKey])} ${spec.xLabel}`;
  return compactNumber(sample[spec.xKey]);
}

function metricText(value, spec) {
  if (!Number.isFinite(value)) return "N/D";
  return spec.bytes ? formatBytes(value) : `${formatNumber(value, spec.digits)} ${spec.unit}`;
}

function svgElement(name, attributes = {}) {
  const element = document.createElementNS(SVG_NS, name);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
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

function measuredSegments(series, spec, system, xFor, yFor) {
  const segments = [];
  let current = [];
  for (const [index, sample] of series.entries()) {
    const value = getPath(sample, spec.path)?.[system];
    if (Number.isFinite(value)) {
      const point = { x: xFor(index), y: yFor(value), value };
      if (current.length && point.x <= current.at(-1).x) {
        segments.push(current);
        current = [];
      }
      current.push(point);
    } else if (current.length) {
      segments.push(current);
      current = [];
    }
  }
  if (current.length) segments.push(current);
  return segments;
}

function metricRankable(spec) {
  return decisionEligible() && spec.comparable !== false;
}

function metricOutcome(spec) {
  const latest = getSeries().at(-1);
  if (!latest || state.status !== "complete") return { outcome: "pending", best: null, target: null };
  const values = getPath(latest, spec.path) ?? {};
  const target = values[state.target];
  if (!Number.isFinite(target)) return { outcome: "unsupported", best: null, target: null };
  if (!decisionEligible()) return { outcome: "ineligible", best: null, target };
  if (spec.comparable === false) return { outcome: "diagnostic", best: null, target };
  const finite = SYSTEMS.map((system) => values[system]).filter(Number.isFinite);
  if (!finite.length) return { outcome: "unsupported", best: null, target: null };
  const best = spec.direction === "higher" ? Math.max(...finite) : Math.min(...finite);
  return {
    outcome: target === best ? "frontier" : "measured",
    best,
    target,
  };
}

function rankValues(spec) {
  const latest = getSeries().at(-1);
  const values = getPath(latest, spec.path) ?? {};
  return SYSTEMS.map((system) => ({
    system,
    value: values[system],
    rank: metricRankable(spec) && Number.isFinite(values[system])
      ? 1 + SYSTEMS.filter((other) => Number.isFinite(values[other]) && (
        spec.direction === "higher" ? values[other] > values[system] : values[other] < values[system]
      )).length
      : null,
  }));
}

function renderLineChart(spec, container, { large = false } = {}) {
  const series = getSeries();
  const width = large ? 1040 : 500;
  const height = large ? 450 : 228;
  const plot = large
    ? { left: 74, right: 1018, top: 25, bottom: 390 }
    : { left: 45, right: 488, top: 15, bottom: 185 };
  const allValues = series.flatMap((sample) => {
    const values = getPath(sample, spec.path) ?? {};
    return SYSTEMS.map((system) => values[system]).filter(Number.isFinite);
  });
  const maximum = allValues.length ? Math.max(...allValues) : 1;
  const yMaximum = maximum * 1.1 || 1;
  const xValues = series.map((sample, index) => spec.dualScale ? index : sample[spec.xKey]);
  const xMinimum = xValues.length ? Math.min(...xValues) : 0;
  const xMaximum = xValues.length ? Math.max(...xValues) : 0;
  const xFor = (index) => {
    if (xMinimum === xMaximum) return (plot.left + plot.right) / 2;
    return plot.left + ((xValues[index] - xMinimum) / (xMaximum - xMinimum)) * (plot.right - plot.left);
  };
  const yFor = (value) => plot.bottom - (value / yMaximum) * (plot.bottom - plot.top);
  const svg = svgElement("svg", {
    class: `chart-svg${large ? " chart-svg-large" : ""}`,
    viewBox: `0 0 ${width} ${height}`,
    role: "img",
    "aria-label": `${container.getAttribute("aria-label")}; ${series.length} pontos medidos; eixo ${spec.xLabel}`,
  });

  const latest = series.at(-1);
  const description = svgElement("desc");
  description.textContent = latest
    ? `Escalas: ${series.map((sample) => scaleText(sample, spec, { accessible: true })).join("; ")}. ${SYSTEMS.map((system) => `${LABELS[system]} ${metricText(getPath(latest, spec.path)?.[system], spec)}`).join("; ")}`
    : "Nenhuma medição disponível.";
  svg.append(description);

  const gradientId = `${container.id || "analysis"}-${spec.key}-${state.target}-area`;
  const definitions = svgElement("defs");
  const gradient = svgElement("linearGradient", { id: gradientId, x1: "0", y1: "0", x2: "0", y2: "1" });
  gradient.append(
    svgElement("stop", { offset: "0%", "stop-color": COLORS[state.target], "stop-opacity": large ? "0.16" : "0.11" }),
    svgElement("stop", { offset: "100%", "stop-color": COLORS[state.target], "stop-opacity": "0" }),
  );
  definitions.append(gradient);
  svg.append(definitions);

  const verticalLines = large ? 10 : 5;
  const horizontalLines = large ? 8 : 4;
  for (let index = 0; index <= verticalLines; index += 1) {
    const x = plot.left + (index * (plot.right - plot.left)) / verticalLines;
    svg.append(svgElement("line", { x1: x, y1: plot.top, x2: x, y2: plot.bottom, class: "chart-grid-line" }));
  }
  for (let index = 0; index <= horizontalLines; index += 1) {
    const y = plot.top + (index * (plot.bottom - plot.top)) / horizontalLines;
    svg.append(svgElement("line", { x1: plot.left, y1: y, x2: plot.right, y2: y, class: "chart-grid-line" }));
  }

  const yTicks = large ? 4 : 2;
  for (let index = 0; index <= yTicks; index += 1) {
    const label = svgElement("text", {
      x: plot.left - 7,
      y: plot.top + (index * (plot.bottom - plot.top)) / yTicks + 3,
      class: "chart-tick-label",
      "text-anchor": "end",
    });
    label.textContent = compactNumber(yMaximum * (1 - index / yTicks));
    svg.append(label);
  }

  if (series.length) {
    const uniqueIndexes = spec.dualScale
      ? series.map((_, index) => index)
      : [...new Map(series.map((sample, index) => [sample[spec.xKey], index])).values()];
    const indexes = [...new Set([
      uniqueIndexes[0],
      uniqueIndexes[Math.floor((uniqueIndexes.length - 1) / 2)],
      uniqueIndexes.at(-1),
    ])];
    for (const index of indexes) {
      const x = xFor(index);
      const label = svgElement("text", {
        x,
        y: plot.bottom + (large ? 24 : 17),
        class: "chart-tick-label",
        "text-anchor": x === plot.left ? "start" : x === plot.right ? "end" : "middle",
      });
      label.textContent = scaleText(series[index], spec);
      svg.append(label);
    }
  }

  const unitLabel = svgElement("text", { x: plot.left, y: large ? 16 : 10, class: "chart-axis-label" });
  unitLabel.textContent = spec.unit;
  const xLabel = svgElement("text", { x: plot.right, y: height - 5, class: "chart-axis-label", "text-anchor": "end" });
  xLabel.textContent = spec.xLabel;
  svg.append(unitLabel, xLabel);

  const segmentsBySystem = Object.fromEntries(SYSTEMS.map((system) => [
    system,
    measuredSegments(series, spec, system, xFor, yFor),
  ]));

  for (const [segmentIndex, targetPoints] of segmentsBySystem[state.target].entries()) {
    if (targetPoints.length > 1) {
      svg.append(svgElement("path", {
        d: `${smoothPath(targetPoints)} L ${targetPoints.at(-1).x} ${plot.bottom} L ${targetPoints[0].x} ${plot.bottom} Z`,
        class: "chart-area",
        fill: `url(#${gradientId})`,
        "data-segment": segmentIndex,
        "aria-hidden": "true",
      }));
    }
  }

  for (const system of SYSTEMS) {
    for (const [segmentIndex, points] of segmentsBySystem[system].entries()) {
      const path = svgElement("path", {
        d: smoothPath(points),
        class: `chart-line${system === state.target ? " is-target" : ""}`,
        "data-system": system,
        "data-segment": segmentIndex,
        "data-interpolation": "visual-only-within-contiguous-measurements",
      });
      path.style.setProperty("--system-color", COLORS[system]);
      svg.append(path);
      for (const point of points) {
        const circle = svgElement("circle", {
          cx: point.x,
          cy: point.y,
          r: large ? 4.2 : 2.8,
          class: `chart-point${system === state.target ? " is-target" : ""}`,
          "data-system": system,
          "data-segment": segmentIndex,
        });
        circle.style.setProperty("--system-color", COLORS[system]);
        const title = svgElement("title");
        title.textContent = `${LABELS[system]}: ${metricText(point.value, spec)}`;
        circle.append(title);
        svg.append(circle);
      }
    }
  }

  if (series.length) {
    svg.append(svgElement("line", {
      x1: xFor(series.length - 1), y1: plot.top, x2: xFor(series.length - 1), y2: plot.bottom,
      class: "chart-scan-line", "aria-hidden": "true",
    }));
  } else {
    const empty = svgElement("text", { x: width / 2, y: height / 2, class: "chart-empty", "text-anchor": "middle" });
    empty.textContent = "SEM DADOS";
    svg.append(empty);
  }

  const values = document.createElement("div");
  values.className = "chart-values";
  for (const system of SYSTEMS) {
    const value = latest ? getPath(latest, spec.path)?.[system] : null;
    const item = document.createElement("span");
    item.dataset.system = system;
    item.dataset.target = String(system === state.target);
    item.innerHTML = `<i aria-hidden="true"></i><b>${LABELS[system]}</b><output>${metricText(value, spec)}</output>`;
    values.append(item);
  }
  container.replaceChildren(svg, values);
}

function renderProgress() {
  const maximum = Math.max(1, state.totalPoints);
  while (ui.progress.children.length < maximum) {
    const step = document.createElement("span");
    step.dataset.step = String(ui.progress.children.length + 1);
    step.append(document.createElement("i"), document.createElement("b"));
    ui.progress.append(step);
  }
  const series = getSeries();
  const count = Math.min(maximum, series.length);
  ui.progress.style.gridTemplateColumns = `repeat(${maximum}, minmax(0, 1fr))`;
  ui.progress.setAttribute("aria-valuemax", String(maximum));
  ui.progress.setAttribute("aria-valuenow", String(count));
  ui.progressLabel.textContent = `${count} / ${maximum}`;
  for (const [index, step] of [...ui.progress.children].entries()) {
    step.hidden = index >= maximum;
    step.dataset.state = index < count ? "complete" : state.status === "running" && index === count ? "active" : "waiting";
    const measured = series[index];
    step.querySelector("b").textContent = measured ? compactNumber(measured.events) : "—";
  }
}

function renderProtocol() {
  const protocol = state.result?.measurement_protocol;
  const repeats = protocol?.query_repeats ?? state.config?.repeats;
  const eligible = protocol?.conclusion_eligible;
  ui.protocolRepeats.textContent = Number.isInteger(repeats) ? String(repeats) : "—";
  if (eligible === true) ui.protocolLabel.textContent = "VÁLIDO";
  else if (eligible === false) ui.protocolLabel.textContent = "INELEGÍVEL";
  else if (Number.isInteger(repeats) && repeats < 3) ui.protocolLabel.textContent = "EXPERIMENTAL";
  else ui.protocolLabel.textContent = "—";

  const qualification = state.result?.independent_readiness?.qualification;
  for (const system of SYSTEMS) {
    const score = qualification?.[system];
    document.querySelector(`#score-${system}`).textContent = score ? `${score.passed}/${score.required}` : "—";
  }
}

function renderReadiness() {
  const decision = state.result?.independent_readiness?.decision;
  const status = decision?.status ?? (state.status === "running" ? "running" : "pending");
  ui.readinessDecision.dataset.status = status;
  ui.readinessStatus.textContent = `STATUS · ${status.toUpperCase()}`;
  ui.readinessHeadline.textContent = decision?.headline
    ?? (state.status === "running" ? "Medindo os oito gates independentes" : "Aguardando os oito gates independentes");
  ui.readinessDetail.textContent = decision?.detail
    ?? "Nenhum frontier por métrica substitui esta decisão geral.";
}

function renderTargets(spec) {
  const result = metricOutcome(spec);
  for (const button of ui.targetButtons) {
    const selected = button.dataset.target === state.target;
    button.setAttribute("aria-pressed", String(selected));
    button.dataset.selected = String(selected);
    button.dataset.outcome = selected ? result.outcome : "none";
    button.disabled = state.status === "running";
  }
  ui.targetSelector.disabled = state.status === "running";
  ui.targetResult.dataset.outcome = result.outcome;
  ui.targetResultLabel.textContent = result.outcome === "pending"
    ? `${LABELS[state.target]} · aguardando`
    : `${LABELS[state.target]} · ${OUTCOME_LABELS[result.outcome]}`;
  if (result.outcome === "unsupported") ui.targetResultDetail.textContent = "Métrica sem valor qualificado para o alvo";
  else if (result.outcome === "ineligible") ui.targetResultDetail.textContent = `${metricText(result.target, spec)} · sem decisão classificatória`;
  else if (result.outcome === "diagnostic") ui.targetResultDetail.textContent = `${metricText(result.target, spec)} · leitura descritiva, sem classificação`;
  else if (result.outcome === "frontier") ui.targetResultDetail.textContent = `${metricText(result.target, spec)} · melhor valor medido no último ponto`;
  else if (result.outcome === "measured") ui.targetResultDetail.textContent = `${metricText(result.target, spec)} · melhor medido ${metricText(result.best, spec)} no último ponto`;
  else ui.targetResultDetail.textContent = "—";
}

function renderAnalysis() {
  const spec = charts.find((candidate) => candidate.key === state.activeMetric) ?? charts[0];
  ui.analysisGroup.textContent = spec.group;
  ui.analysisTitle.textContent = spec.title;
  ui.analysisUnit.textContent = `${spec.unit} ${spec.direction === "higher" ? "↑" : "↓"}`;
  ui.analysisDirection.textContent = spec.direction === "higher" ? "MAIOR" : "MENOR";
  ui.analysisPoints.textContent = String(getSeries().length);
  ui.analysisTarget.textContent = LABELS[state.target];
  ui.metricCaveat.textContent = spec.caveat;
  ui.metricCaveat.dataset.comparable = String(spec.comparable !== false);
  const result = metricOutcome(spec);
  ui.analysisOutcome.textContent = OUTCOME_LABELS[result.outcome];
  ui.analysisOutcome.dataset.outcome = result.outcome;
  ui.analysisScale.textContent = scaleText(getSeries().at(-1), spec);

  const rows = rankValues(spec);
  ui.analysisValues.replaceChildren(...rows.map(({ system, value, rank }) => {
    const row = document.createElement("tr");
    row.dataset.system = system;
    row.dataset.target = String(system === state.target);
    const position = metricRankable(spec) ? (rank ? `${rank}º` : "N/D") : "—";
    row.innerHTML = `<th><i aria-hidden="true"></i>${LABELS[system]}</th><td>${metricText(value, spec)}</td><td>${position}</td>`;
    return row;
  }));
  renderLineChart(spec, ui.analysisChart, { large: true });
  renderTargets(spec);
}

function render() {
  const completed = state.status === "complete";
  const visiblePanel = completed ? state.panelMode : "live";
  document.body.dataset.runState = state.status;
  document.body.dataset.panel = visiblePanel;
  ui.livePanel.setAttribute("aria-hidden", String(visiblePanel !== "live"));
  ui.reviewPanel.setAttribute("aria-hidden", String(visiblePanel !== "review"));
  ui.showReviewButton.hidden = !completed;
  for (const button of ui.reportButtons) {
    button.hidden = !completed;
    button.disabled = !completed || state.reportBusy;
    button.textContent = state.reportBusy ? "Gerando…" : "Gerar laudo";
  }
  ui.liveModeLabel.textContent = completed ? "RESULTADO EM GRADE" : "MEDIÇÕES AO VIVO";
  ui.liveTitle.textContent = completed ? "Todos os sinais gravados" : "Todos os sinais";
  ui.button.disabled = state.status === "running";
  ui.buttonLabel.textContent = state.status === "running" ? "Executando" : "Start";
  ui.status.textContent = state.latestMessage;

  renderProgress();
  renderProtocol();
  renderReadiness();
  for (const spec of charts) renderLineChart(spec, document.querySelector(`#${spec.id}`));
  renderAnalysis();
}

function completionMessage(result) {
  if (result?.measurement_protocol?.experimental) return "Concluído · experimental";
  if (result?.measurement_protocol?.conclusion_eligible === false) return "Concluído · inelegível";
  return "Concluído";
}

function resetForRun(config = null) {
  state.status = "running";
  state.panelMode = "live";
  state.reportBusy = false;
  state.startedAt = new Date();
  state.series = [];
  state.result = null;
  state.config = config;
  state.totalPoints = config?.samples ?? 5;
  state.latestMessage = `Executando · 0/${state.totalPoints}`;
  render();
}

function applySnapshot(snapshot) {
  const wasComplete = state.status === "complete";
  state.status = snapshot.status ?? "idle";
  state.startedAt = snapshot.started_at ? new Date(snapshot.started_at) : null;
  state.series = snapshot.series ?? snapshot.result?.benchmark_series ?? [];
  state.result = snapshot.result ?? null;
  state.config = snapshot.config ?? snapshot.result?.config ?? null;
  state.totalPoints = snapshot.point_total ?? snapshot.result?.benchmark_series?.length ?? snapshot.config?.samples ?? 5;
  if (state.status === "complete") {
    if (!wasComplete) state.panelMode = "review";
    state.latestMessage = completionMessage(snapshot.result);
  }
  else if (state.status === "running") state.latestMessage = `Executando · ${state.series.length}/${state.totalPoints}`;
  else if (state.status === "error") state.latestMessage = snapshot.error ?? "Falha";
  else state.latestMessage = "Pronto";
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
      state.latestMessage = `Executando · ${event.index}/${event.total}`;
      render();
      break;
    case "complete":
      state.status = "complete";
      state.panelMode = "review";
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

async function generateReport() {
  if (state.status !== "complete" || !state.result || state.reportBusy) return;
  state.reportBusy = true;
  state.latestMessage = "Gerando laudo";
  render();
  try {
    const response = await fetch(`/api/report?target=${encodeURIComponent(state.target)}`);
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(payload.error ?? `HTTP ${response.status}`);
    }
    const blob = await response.blob();
    const disposition = response.headers.get("Content-Disposition") ?? "";
    const match = disposition.match(/filename="([^"]+)"/i);
    const filename = match?.[1] ?? `laudo-tecnico-${state.target}.html`;
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
    state.latestMessage = "Laudo gerado";
  } catch (error) {
    state.latestMessage = `Falha no laudo · ${error.message}`;
  } finally {
    state.reportBusy = false;
    render();
  }
}

function selectMetric(key) {
  if (key === state.activeMetric) return;
  window.clearTimeout(state.metricSwapTimer);
  ui.analysisCard.classList.add("is-switching");
  for (const tab of ui.metricTabs) tab.setAttribute("aria-selected", String(tab.dataset.chart === key));
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  state.metricSwapTimer = window.setTimeout(() => {
    state.activeMetric = key;
    renderAnalysis();
    requestAnimationFrame(() => ui.analysisCard.classList.remove("is-switching"));
  }, reduced ? 0 : 140);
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
ui.showGridButton.addEventListener("click", () => {
  state.panelMode = "live";
  render();
});
ui.showReviewButton.addEventListener("click", () => {
  if (state.status !== "complete") return;
  state.panelMode = "review";
  render();
});
for (const button of ui.reportButtons) button.addEventListener("click", generateReport);
for (const button of ui.targetButtons) {
  button.addEventListener("click", () => {
    if (state.status === "running") return;
    state.target = button.dataset.target;
    localStorage.setItem("iris-benchmark-target", state.target);
    render();
  });
}
for (const tab of ui.metricTabs) tab.addEventListener("click", () => selectMetric(tab.dataset.chart));

fetch("/api/state")
  .then((response) => response.json())
  .then(applySnapshot)
  .catch((error) => {
    state.status = "error";
    state.latestMessage = error.message;
    render();
  });

const events = new EventSource("/api/events");
events.onopen = () => { ui.connection.dataset.state = "connected"; };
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
