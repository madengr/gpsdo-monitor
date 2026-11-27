"use strict";

const recoveryStyles = {
  holdover: {label: "Holdover", color: "#f7c080", band: "#f7c08020"},
  recovery: {label: "Recovery", color: "#98c5ee", band: "#98c5ee1d"},
  locked: {label: "GPS Lock", color: "#80d8c0", band: "#80d8c017"},
  stabilized: {label: "Stabilized", color: "#c9ef92"},
  interrupted: {label: "Monitoring Interrupted", color: "#a7b6aa"},
  reference_lost: {label: "GPS Reference Lost", color: "#ffa69c", band: "#ffa69c20"},
  reference_restored: {label: "GPS Reference Restored", color: "#cab7ff"},
  reference_interrupted: {label: "Outage Monitoring Interrupted", color: "#a7b6aa"},
};
const recoveryTime = new Intl.DateTimeFormat("en-GB", {
  timeZone: "UTC", year: "numeric", month: "short", day: "numeric",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});

function drawRecoveryBands(context, x, top, bottom, range, timeline, outageOnly) {
  if (!timeline) return;
  const outages = timeline.events.filter(({kind}) => isOutageEvent(kind));
  const recovery = timeline.events.filter(({kind}) => !isOutageEvent(kind));
  drawEventBands(context, x, top, bottom, range, timeline.previous_reference, outages);
  if (!outageOnly) drawEventBands(context, x, top, bottom, range, timeline.previous, recovery);
}

function drawEventBands(context, x, top, bottom, range, prior, events) {
  for (const event of [...events, {at: range.end}]) {
    const lower = prior && Math.max(range.start, prior.at);
    const band = recoveryStyles[prior?.kind]?.band;
    if (band && lower < event.at) {
      context.fillStyle = band;
      context.fillRect(x(lower), top, x(event.at) - x(lower), bottom - top);
    }
    prior = event;
  }
}

function drawRecoveryMarkers(context, x, top, bottom, timeline, outageOnly) {
  if (!timeline) return;
  const stack = new Map();
  context.save();
  context.lineWidth = 1;
  for (const event of timeline.events) {
    if (outageOnly && !isOutageEvent(event.kind)) continue;
    const style = recoveryStyles[event.kind];
    if (!style) continue;
    const position = Math.round(x(event.at)) + .5;
    const index = stack.get(position) || 0;
    stack.set(position, index + 1);
    context.strokeStyle = style.color;
    context.setLineDash([4, 4]);
    strokeLine(context, position, top, position, bottom);
    context.setLineDash([]);
    circle(context, position, top + 5 + 9 * index, 3, style.color);
  }
  context.restore();
}

function isOutageEvent(kind) {
  return kind.startsWith("reference_");
}

function observedDuration(value) {
  if (!Number.isFinite(value)) return "—";
  if (value < 60) return `${Math.round(value)} s`;
  const rounded = Math.round(value);
  const hours = Math.floor(rounded / 3600);
  const minutes = Math.floor(rounded % 3600 / 60);
  return `${hours ? `${hours} h ` : ""}${minutes} min ${rounded % 60} s`;
}

function renderRecovery(timeline, error, outageOnly) {
  const snapshot = state.snapshot;
  const logFull = snapshot?.connection?.status === "connected"
    && !snapshot.poll_errors?.diagnostic_log_count && snapshot.latest.diagnostic_log_full;
  $("recovery-log-notice").hidden = !logFull;
  if (logFull) {
    write("recovery-log-notice", `The HP diagnostic log is full (${snapshot.latest.diagnostic_log_count} entries). Timing continues from receiver status polls. The HP log cannot record new reasons while full.`);
  }
  const events = (timeline?.events || []).filter(({kind}) => !outageOnly || isOutageEvent(kind));
  for (const legend of document.querySelectorAll(".recovery-legend [data-recovery]")) {
    legend.hidden = outageOnly && !isOutageEvent(legend.dataset.recovery) && legend.dataset.recovery !== "interrupted";
  }
  const rows = $("recovery-rows");
  const prior = outageOnly ? timeline?.previous_reference : timeline?.previous_reference?.kind === "reference_lost"
    ? timeline.previous_reference : timeline?.previous;
  const signature = JSON.stringify([events, error, Boolean(timeline), outageOnly, prior?.kind]);
  if (rows.dataset.signature === signature) return;
  const expanded = new Set([...rows.querySelectorAll("details[open]")].map((node) => node.dataset.event));
  let rendered = [...events].reverse().map((event) => {
    const details = event.details || {};
    const stableTime = observedDuration(details.elapsed_to_stable_seconds);
    const row = tableRow([
      recoveryTime.format(event.at * 1000),
      recoveryStyles[event.kind]?.label || event.kind,
      observedDuration(details.outage_seconds),
      observedDuration(details.elapsed_to_lock_seconds),
      stableTime === "—" || !Number.isFinite(details.lock_to_stable_seconds)
        ? stableTime
        : `${stableTime} total · ${observedDuration(details.lock_to_stable_seconds)} after lock`,
      "",
    ]);
    const mark = element("span", "series-key");
    mark.dataset.recovery = event.kind;
    row.cells[1].prepend(mark);
    const notes = row.lastElementChild;
    if (event.reason) notes.append(element("div", "", event.reason));
    else if (event.kind === "holdover") {
      const logNote = details.diagnostic_log ? "HP logged holdover without a specific reason." : "No matching HP log entry available.";
      notes.append(element("div", "muted", logNote));
      if (details.discipline && details.discipline !== "Holdover") notes.append(element("div", "", `Receiver status · ${details.discipline}`));
    }
    if (!details.start_observed && ["holdover", "recovery", "locked", "stabilized"].includes(event.kind)) {
      notes.append(element("div", "muted", "Holdover start was outside the observed interval."));
    }
    if (details.status_raw || details.diagnostic_log) {
      const disclosure = element("details");
      disclosure.dataset.event = event.id;
      disclosure.open = expanded.has(event.id);
      disclosure.append(element("summary", "", details.diagnostic_log ? "HP Log and Status Snapshot" : "Status Snapshot"));
      if (details.diagnostic_log) disclosure.append(element("pre", "", details.diagnostic_log));
      if (details.status_raw) disclosure.append(element("pre", "", details.status_raw));
      notes.append(disclosure);
    }
    if (!notes.hasChildNodes()) notes.textContent = "—";
    return row;
  });
  if (!rendered.length) {
    const running = recoveryStyles[prior?.kind]?.band;
    const message = error || (!timeline
      ? "Waiting for receiver history."
      : running
        ? `${recoveryStyles[prior.kind].label} was recorded before this range. Select a longer range to see the event.`
        : outageOnly ? "No GPS outages recorded in this range." : "No holdover, recovery or GPS outage events recorded in this range.");
    rendered = [tableNotice(6, message)];
  }
  populateRows("recovery-rows", rendered, signature);
}

const heatmapState = {request: 0, payload: null, drawn: null, error: ""};

function renderAntennaHistory() {
  const {payload, error} = heatmapState;
  const canvas = $("antenna-heatmap");
  const az = $("heatmap-az").valueAsNumber;
  const el = $("heatmap-el").valueAsNumber;
  const selected = Number.isFinite(az) && Number.isFinite(el) && az >= 0 && az < 360 && el >= 0 && el <= 90
    ? antennaHeatmapCell(payload, az, el) : null;
  const view = [payload, az, el, canvas.clientWidth, canvas.clientHeight];
  if (!heatmapState.drawn || !view.every((value, index) => Object.is(value, heatmapState.drawn[index]))) {
    drawAntennaHeatmap(canvas, payload, selected);
    heatmapState.drawn = view;
  }
  const prnSelect = $("heatmap-prn");
  const prns = payload?.prns || [];
  const options = [...new Set([...prns.map(String), prnSelect.value].filter(Boolean))];
  const signature = options.join(",");
  if (prnSelect.dataset.signature !== signature) {
    const value = prnSelect.value;
    prnSelect.replaceChildren(new Option("All PRNs", ""), ...options.map((option) => new Option(`PRN ${option}`, option)));
    prnSelect.value = value;
    prnSelect.dataset.signature = signature;
  }
  const sampleCount = payload?.sample_count;
  write("heatmap-summary", error || (sampleCount > 0
    ? `${localNumber.format(sampleCount)} readings across ${localNumber.format(payload.cells.length)} bins · ${payload.azimuth_step}° azimuth × ${payload.elevation_step}° elevation. Blank cells have no readings.`
    : payload ? "No satellite signal readings in this range." : "Waiting for satellite history."));
  write("heatmap-reading", selected && payload
    ? `${selected.azimuth}–${selected.azimuth + payload.azimuth_step}° az · ${selected.elevation}–${selected.elevation + payload.elevation_step}° el · ${selected.count
      ? `Median SS ${numeric(selected.median_ss)} · ${localNumber.format(selected.count)} ${selected.count === 1 ? "reading" : "readings"}`
      : "No readings"}`
    : "Tap a cell or enter its angles to see the median and sample count.");
}

async function loadAntennaHistory(clear = false) {
  if (state.view !== "map") return;
  const id = ++heatmapState.request;
  const hours = Number($("heatmap-days").value) * 24;
  const prn = $("heatmap-prn").value;
  if (clear) {
    heatmapState.payload = null;
    heatmapState.error = "";
    renderAntennaHistory();
  }
  try {
    const payload = await request(`/api/antenna-heatmap?hours=${hours}${prn ? `&prn=${encodeURIComponent(prn)}` : ""}`);
    if (id !== heatmapState.request) return;
    heatmapState.payload = payload;
    heatmapState.error = "";
  } catch (error) {
    if (id !== heatmapState.request) return;
    heatmapState.error = "Antenna heat map unavailable.";
  }
  if (state.view === "map") renderAntennaHistory();
}

function wireAntennaHistory() {
  for (const id of ["heatmap-days", "heatmap-prn"]) $(id).addEventListener("change", () => void loadAntennaHistory(true));
  for (const id of ["heatmap-az", "heatmap-el"]) $(id).addEventListener("input", renderAntennaHistory);
  $("antenna-heatmap").addEventListener("click", (event) => {
    const cell = antennaHeatmapCellAt(event.currentTarget, heatmapState.payload, event);
    if (!cell) return;
    $("heatmap-az").value = cell.azimuth;
    $("heatmap-el").value = cell.elevation;
    renderAntennaHistory();
  });
  window.setInterval(loadAntennaHistory, 60000);
}
