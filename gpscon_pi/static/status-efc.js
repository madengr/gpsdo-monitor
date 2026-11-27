"use strict";

function createStatusEfcChart(container, {request}) {
  return createStatusHistoryChart(container, {
    request,
    metric: "efc_percent",
    title: "Relative EFC (%)",
    label: "Relative electronic frequency correction history in percent over the past 24 hours",
    sampleName: "EFC",
    hours: 24,
  });
}

function createStatusHistoryChart(container, {
  request, metric, title, label = `${title} history over the past hour`, sampleName = title,
  color = plotColors[0], expectedGap = 5, hours = 1, centerOnZero = false,
}) {
  const refreshMilliseconds = hours > 6 ? 60000 : 15000;
  const metricParameter = encodeURIComponent(metric);
  const endpoint = `/api/history?metric=${metricParameter}&hours=${hours}`;
  const periodLabel = hours === 1 ? "Hour" : `${hours} Hours`;
  const waiting = `Waiting for ${sampleName} samples`;
  let active = false;
  let demo = null;
  let loading = false;
  let failed = false;
  let generation = 0;
  let timer = null;
  let history = null;
  let painted = null;

  const heading = document.createElement("div");
  heading.className = "status-efc-heading";
  const link = document.createElement("a");
  link.href = `#graphs?metric=${metricParameter}`;
  link.className = "status-efc-title";
  link.textContent = title;
  const period = document.createElement("span");
  period.className = "status-efc-period";
  period.textContent = `Past ${periodLabel}`;
  heading.append(link, period);

  const plot = document.createElement("div");
  plot.className = "status-efc-plot";
  const canvas = document.createElement("canvas");
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", label);
  canvas.hidden = true;
  const message = document.createElement("p");
  message.className = "status-efc-message";
  message.setAttribute("role", "status");
  message.textContent = waiting;
  plot.append(canvas, message);
  container.replaceChildren(heading, plot);

  function redraw() {
    if (!active) return;
    const hasPoints = Boolean(history?.points.length);
    const showingLast = hasPoints && failed;
    period.textContent = showingLast ? `Last Loaded ${periodLabel}` : `Past ${periodLabel}`;
    period.title = showingLast ? `Could not refresh ${sampleName} history.` : "";
    period.dataset.stale = String(showingLast);
    canvas.hidden = !hasPoints;
    message.hidden = hasPoints;
    if (!hasPoints) {
      const text = failed ? `${sampleName} history unavailable` : loading ? `Loading ${sampleName} history…` : waiting;
      if (message.textContent !== text) message.textContent = text;
      painted = null;
      return;
    }

    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    const scale = window.devicePixelRatio;
    if (!width || !height || (painted?.history === history && painted.width === width && painted.height === height && painted.scale === scale)) return;
    const series = [{key: metric, points: history.points, color}];
    plotHistory(canvas, series, hours, null, history, {compact: true, expectedGap: demo ? 60 : expectedGap, centerOnZero});
    painted = {history, width, height, scale};
  }

  function stopRefresh() {
    clearTimeout(timer);
    timer = null;
    generation++;
    loading = false;
  }

  async function refresh() {
    if (!active || demo === null || loading) return;
    const requested = ++generation;
    loading = true;
    if (!history?.points.length) redraw();
    try {
      const result = await request(endpoint);
      if (!active || requested !== generation) return;
      if (!Array.isArray(result?.points) || !Number.isFinite(result?.start) || !Number.isFinite(result?.end) || result.end <= result.start) {
        failed = true;
        return;
      }
      const points = result.points.filter((point) => Array.isArray(point) && Number.isFinite(point[0]) && Number.isFinite(point[1]));
      history = {points, start: result.start, end: result.end};
      failed = false;
    } catch {
      if (active && requested === generation) failed = true;
    } finally {
      if (active && requested === generation) {
        loading = false;
        timer = setTimeout(refresh, refreshMilliseconds);
        redraw();
      }
    }
  }

  function update(snapshot) {
    if (!active || typeof snapshot?.connection?.demo !== "boolean") return;
    if (demo !== snapshot.connection.demo) {
      stopRefresh();
      demo = snapshot.connection.demo;
      history = null;
      failed = false;
    }
    if (timer === null && !loading) void refresh();
  }

  return {
    setVisible(value, snapshot) {
      if (active === Boolean(value)) return;
      active = Boolean(value);
      if (!active) {
        stopRefresh();
        return;
      }
      update(snapshot);
      redraw();
    },
    update,
    redraw,
  };
}
