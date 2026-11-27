"use strict";

const $ = (id) => document.getElementById(id);
const screens = ["status", "report", "time", "map", "graphs", "controls"];
const statusMetrics = ["phase_ns", "efc_percent", "predicted_uncertainty_us", "dac", "tfom", "ffom"];
const signalMetric = "satellite_signal";
const ntpMetric = "ntp";
const ntpMeasurements = [
  {key: "ntp_offset_ms", label: "NTP Server − Host Offset", unit: "ms", color: "#c9ef92"},
  {key: "ntp_delay_ms", label: "Round-Trip Delay", unit: "ms", color: "#98c5ee"},
  {key: "ntp_uncertainty_ms", label: "Estimated Uncertainty", unit: "ms", color: "#f7c080"},
];
const recentSkyHours = 1;
const trackingChannels = 6;
const state = {
  view: "status",
  snapshot: null,
  apiError: "",
  commands: [],
  metrics: [],
  selectedMetrics: new Set(["phase_ns"]),
  graphMode: "receiver",
  signalPrn: null,
  signalPrns: [],
  history: {},
  stats: {},
  graphHours: 1,
  graphError: "",
  graphRequest: 0,
  graphRequestedAt: 0,
  graphRange: null,
  recovery: null,
  ntpInfo: null,
  filteredAlpha: null,
  skyHistory: null,
  skyHours: recentSkyHours,
  skyRequest: 0,
  satelliteSlots: Array(trackingChannels).fill(null),
  predictedPass: null,
  land: null,
  busy: "",
  stateRequest: 0,
  snapshotSeen: 0,
};

const utcTime = new Intl.DateTimeFormat("en-GB", {timeZone: "UTC", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"});
const utcDate = new Intl.DateTimeFormat("en-US", {timeZone: "UTC", weekday: "long", month: "long", day: "numeric", year: "numeric"});
const statusUtcDate = new Intl.DateTimeFormat("en-GB", {timeZone: "UTC", day: "numeric", month: "short", year: "numeric"});
const localNumber = new Intl.NumberFormat("en-US", {maximumFractionDigits: 6});

function write(id, value) {
  const node = $(id);
  const text = String(value ?? "—");
  if (node.textContent !== text) node.textContent = text;
}

function setTone(id, text, tone = "") {
  write(id, text);
  const node = $(id);
  if (node.dataset.tone !== tone) node.dataset.tone = tone;
}

function element(tag, className, value) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (value !== undefined && value !== null) node.textContent = String(value);
  return node;
}

function tableRow(values) {
  const row = element("tr");
  row.append(...values.map((value) => element("td", "", value ?? "—")));
  return row;
}

function keyValues(id, fields) {
  const parent = $(id);
  const signature = JSON.stringify(fields);
  if (parent.dataset.signature === signature) return;
  parent.dataset.signature = signature;
  parent.replaceChildren(...fields.map(([label, value]) => {
    const item = element("div");
    item.append(element("dt", "", label), element("dd", "", value ?? "—"));
    return item;
  }));
}

function populateRows(id, rows, signature) {
  const parent = $(id);
  if (parent.dataset.signature === signature) return;
  parent.dataset.signature = signature;
  parent.replaceChildren(...rows);
}

function tableNotice(columns, message) {
  const row = tableRow([message]);
  row.firstElementChild.colSpan = columns;
  return row;
}

function numeric(value, digits) {
  if (!Number.isFinite(value)) return "—";
  if (digits !== undefined) return value.toFixed(digits);
  return value !== 0 && (Math.abs(value) < 0.000001 || Math.abs(value) >= 1e8)
    ? value.toExponential(3)
    : localNumber.format(value);
}

function units(value, unit, digits) {
  return Number.isFinite(value) ? `${numeric(value, digits)}${["°", "%"].includes(unit) ? "" : " "}${unit}` : "—";
}

function validity(value) {
  return typeof value === "boolean" ? (value ? "Valid" : "Invalid") : value;
}

function epoch(seconds) {
  return Number.isFinite(seconds) ? new Date(seconds * 1000) : null;
}

function isoDate(value) {
  if (typeof value !== "string") return null;
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? date : null;
}

function sampleStamp(seconds) {
  const date = epoch(seconds);
  return date ? `Sample ${utcTime.format(date)} UTC` : "Waiting for data";
}

async function request(path, body) {
  const options = {cache: "no-store"};
  if (body !== undefined) {
    options.method = "POST";
    options.headers = {"Content-Type": "application/json"};
    const token = $("control-token").value;
    if (token) options.headers["X-Control-Token"] = token;
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(result.error || `HTTP ${response.status}`);
    error.status = response.status;
    error.code = result.code;
    throw error;
  }
  return result;
}

function current() {
  return state.snapshot?.latest ?? {};
}

function selectView() {
  const [requested, params] = location.hash.slice(1).split("?");
  const view = screens.includes(requested) ? requested : "status";
  const previous = state.view;
  state.view = view;
  for (const screen of screens) $(screen).hidden = screen !== view;
  for (const link of document.querySelectorAll(".tabs a")) {
    if (link.dataset.view === view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  passPanel.setVisible(view === "map");
  for (const chart of statusHistoryCharts) chart.setVisible(view === "status", state.snapshot);
  if (previous !== view) window.scrollTo(0, 0);
  const options = new URLSearchParams(params);
  selectKioskGraphsView(view, options);
  const metric = options.get("metric");
  if (view === "graphs" && options.get("events") === "outage") $("recovery-filter").value = "outage";
  if (view === "graphs" && metric) {
    const mode = metric === signalMetric || metric === ntpMetric ? metric : "receiver";
    if (state.graphMode !== mode) resetGraphHistory();
    state.graphMode = mode;
    if (mode === "receiver" && state.metrics.some(({key}) => key === metric)) state.selectedMetrics = new Set([metric]);
  }
  renderActive();
  if (view === "graphs") void loadHistory();
  if (view === "map") void loadAntennaHistory();
  void loadSkyHistory();
}

function advanceView(direction) {
  const index = (screens.indexOf(state.view) + direction + screens.length) % screens.length;
  location.hash = screens[index];
}

function renderReceiverLights(connected) {
  const latest = current();
  const snapshot = state.snapshot;
  const responding = connected && !state.apiError && (Number.isFinite(snapshot?.updated_at) || Boolean(latest.identity || latest.status_raw));
  const status = responding && !snapshot?.poll_errors?.status;
  const alarm = responding && !snapshot?.poll_errors?.alarm_led;
  const lights = [
    ["power", "Power", responding ? true : null],
    ["lock", "GPS Lock", status ? latest.lock : null],
    ["holdover", "Holdover", status ? latest.holdover : null],
    ["alarm", "Alarm", alarm ? latest.alarm_led : null],
  ];
  const parts = lights.map(([id, label, value]) => {
    const indication = value === true ? "On" : value === false ? "Off" : "Unavailable";
    const light = $(`receiver-led-${id}`);
    if (light.dataset.state !== indication.toLowerCase()) light.dataset.state = indication.toLowerCase();
    return `${label} ${indication.toLowerCase()}`;
  });
  const description = `${parts.join(". ")}.`;
  write("receiver-led-description", description);
  const mark = $("receiver-mark");
  if (mark.title !== description) mark.title = description;
}

function renderConnection() {
  const connection = state.snapshot?.connection ?? {};
  const access = state.snapshot?.control ?? {};
  const status = connection.status || "disconnected";
  const connected = status === "connected";
  const changing = status === "connecting" || status === "disconnecting";
  let label = {disconnected: "Offline", connecting: "Connecting", connected: "Connected", disconnecting: "Disconnecting", error: "Serial error"}[status] || status;
  let tone = connected ? "good" : changing ? "warn" : status === "error" ? "bad" : "";
  if (connected && connection.demo) label = "Simulation";
  if (state.apiError) {
    label = "Server unavailable";
    tone = "bad";
  }
  write("connection-label", label);
  renderReceiverLights(connected);
  $("connection-badge").dataset.tone = tone;
  setTone("connection-state", label, tone);
  const restricted = access.available === false || Boolean(state.apiError);
  const connectionBusy = Boolean(state.busy) || changing;
  const retrying = Boolean(connection.retry_at);
  $("connect-button").disabled = restricted || connected || connectionBusy || retrying;
  $("disconnect-button").disabled = restricted || (!connected && !retrying) || connectionBusy;
  $("poll-button").disabled = restricted || !connected || Boolean(state.busy);
  $("send-command").disabled = restricted || !connected || Boolean(state.busy);
  $("token-field").hidden = !access.token_required;
  $("control-access").hidden = access.available !== false;
  if (connected || retrying) {
    if (connection.port) $("serial-port").value = connection.port;
    if (connection.baudrate) $("baud-rate").value = connection.baudrate;
    $("demo-mode").checked = connection.demo;
  }
  const lockPortInputs = restricted || connected || retrying || connectionBusy;
  $("serial-port").disabled = lockPortInputs || $("demo-mode").checked;
  $("baud-rate").disabled = lockPortInputs || $("demo-mode").checked;
  $("demo-mode").disabled = lockPortInputs;
  $("refresh-ports").disabled = lockPortInputs || $("demo-mode").checked;
  write("control-freshness", retrying ? "Retrying serial connection" : "Serial connection");
  write("connection-error", connection.error || "");
  $("connection-error").hidden = !connection.error;
  write("footer-port", connection.demo && connected ? "Simulated receiver" : connection.port && connected ? `${connection.port} · ${connection.baudrate} baud` : "Serial offline");
  write("footer-sample", state.snapshot?.updated_at ? sampleStamp(state.snapshot.updated_at) : "No telemetry received");
  write("instrument-identity", current().identity || "");
  const prompt = $("instrument-prompt");
  prompt.hidden = !connection.prompt || !connected;
  write("instrument-prompt", connection.prompt ? `Receiver prompt · ${connection.prompt}` : "");
  prompt.title = sampleStamp(connection.prompt_at);
}

function renderStatus() {
  const latest = current();
  const connected = state.snapshot?.connection?.status === "connected" && !state.apiError;
  const satellites = Array.isArray(latest.satellites) ? latest.satellites : [];
  const isTracking = latest.lock === true;
  const isHoldover = latest.holdover === true;
  let label = "Unknown", tone = "", title = "Awaiting receiver", description = "Connect to start monitoring.";
  if (connected || state.snapshot?.updated_at) {
    label = isHoldover ? "Holdover" : isTracking ? "Locked" : latest.lock === false ? "Unlocked" : "Unknown";
    tone = isHoldover || latest.lock === false ? "warn" : isTracking ? "good" : "";
    title = isHoldover ? "Holdover" : isTracking ? "GPS Locked" : latest.lock === false ? "Not Locked" : "Awaiting lock status";
    description = !connected ? "Last reported status · receiver offline." : typeof latest.outputs_valid === "boolean" ? `Receiver reports outputs ${validity(latest.outputs_valid).toLowerCase()}.` : "Receiver telemetry is active.";
  }
  setTone("lock-indicator", label, tone);
  $("lock-glyph").dataset.tone = tone;
  write("lock-value", title);
  write("lock-description", description);
  write("receiver-mode", latest.mode);
  write("receiver-discipline", latest.discipline);
  write("receiver-holdover", typeof latest.holdover === "boolean" ? (latest.holdover ? "Active" : "Inactive") : null);
  write("status-freshness", sampleStamp(state.snapshot?.field_times?.status_raw));
  renderStatusClock();
  for (const chart of statusHistoryCharts) chart.redraw();
  const tracked = latest.tracked_count ?? (Array.isArray(latest.satellites) ? satellites.filter(({tracked}) => tracked).length : null);
  const visible = latest.visible_count ?? (Array.isArray(latest.satellites) ? satellites.length : null);
  write("tracked-count", tracked);
  write("visible-count", `/ ${visible ?? "—"} visible`);
  write("satellite-status", tracked > 0 ? "Signal Strength (SS, Relative Units)" : tracked !== null ? "No satellites tracked" : "Waiting for satellite telemetry");
  renderSatelliteBars(satellites);

  const recentSky = state.skyHistory?.hours === recentSkyHours ? state.skyHistory : null;
  renderStatusSignalHistory(recentSky);
  plotSky($("status-sky-canvas"), satellites, recentSky?.samples ?? []);
  write("status-sky-period", recentSky?.error || "Past Hour");
  const metrics = state.metrics.filter(({key}) => statusMetrics.includes(key));
  for (const {key} of metrics) write(`metric-${key}`, numeric(latest[key]));

  const health = latest.health_items && !Array.isArray(latest.health_items) ? Object.entries(latest.health_items) : [];
  const flags = health.map(([key, value]) => [key.replaceAll("_", " "), value]);
  const statusClock = (latest.receiver_clock ?? latest.receiver_time)?.match(/T(\d\d:\d\d:\d\d)/)?.[1];
  const diagnostics = [
    ["Outputs", validity(latest.outputs_valid)],
    ["GPS 1 PPS Reference", validity(latest.reference_valid)],
    ["Hold Threshold", units(latest.holdover_threshold_us, "µs")],
    ["Receiver UTC Sample", statusClock],
    ["Life Count", latest.life_count],
    ["Position Mode", latest.position_mode],
    ["Elevation Mask", units(latest.elevation_mask ?? latest.elevation_mask_deg, "°")],
    ["Antenna Delay", units(latest.antenna_delay_ns, "ns")],
    ...flags,
  ].filter(([, value]) => value !== undefined && value !== null && value !== "—");
  $("diagnostic-fields").hidden = !diagnostics.length;
  keyValues("diagnostic-fields", diagnostics);
  const explicitHealth = latest.health?.trim() || "";
  const healthy = /^(?:ok|healthy|normal|pass(?:ed)?|health monitor (?:normal|ok)|reference ready)$/i;
  const unknown = /^(?:unknown|unavailable|n\/?a|—)?$/i;
  const faults = /\b(?:faults?|fail(?:ed|ure|ing)?|invalid|errors?|not ok|bad|unhealthy|abnormal|warning)\b/i;
  const subsystems = flags.map(([, value]) => String(value ?? "").trim());
  const fault = faults.test(explicitHealth) || subsystems.some((value) => !healthy.test(value) && !unknown.test(value));
  const confirmedHealthy = healthy.test(explicitHealth) || (subsystems.length > 0 && subsystems.every((value) => healthy.test(value)));
  if (!connected || state.snapshot?.poll_errors?.status) setTone("alarm-indicator", "Unknown");
  else if (fault) setTone("alarm-indicator", faults.test(explicitHealth) ? explicitHealth : "Fault", "bad");
  else if (confirmedHealthy) setTone("alarm-indicator", "OK", "good");
  else setTone("alarm-indicator", "Unknown");
}

function renderSatelliteBars(satellites) {
  const tracked = new Map(satellites.filter(({tracked, prn}) => tracked && Number.isInteger(prn)).map((reading) => [reading.prn, reading]));
  const slots = state.satelliteSlots.map((prn) => {
    const reading = tracked.get(prn) ?? null;
    tracked.delete(prn);
    return reading;
  });
  for (const reading of tracked.values()) {
    const empty = slots.indexOf(null);
    if (empty < 0) break;
    slots[empty] = reading;
  }
  state.satelliteSlots = slots.map((reading) => reading?.prn ?? null);
  const bars = $("satellite-bars");
  const signature = JSON.stringify(slots.map((reading) => [reading?.prn, reading?.snr ?? reading?.signal_strength]));
  if (bars.dataset.signature === signature) return;
  bars.dataset.signature = signature;
  bars.replaceChildren(...slots.map((satellite, index) => {
    const column = element("div", "satellite-bar");
    const fill = element("i");
    const level = satellite?.snr ?? satellite?.signal_strength;
    const observed = isSkySignal(level);
    const label = satellite ? `PRN ${satellite.prn} · ${observed ? `SS ${numeric(level)}` : "No SS reading"}` : `Slot ${index + 1} empty`;
    if (observed) fill.style.setProperty("--reading", `${level / skySignalMaximum * 100}%`);
    fill.style.background = skySignalBarGradient(level);
    column.append(fill, element("span", "", satellite?.prn));
    column.setAttribute("role", "listitem");
    column.setAttribute("aria-label", label);
    if (satellite) column.title = label;
    return column;
  }));
}

function renderStatusSignalHistory(history) {
  const end = dashboardNow();
  const start = end - recentSkyHours * 3600;
  const samples = (history?.samples ?? []).filter(([at]) => at >= start && at <= end);
  let slots = state.satelliteSlots;
  if (!slots.some(Number.isInteger)) {
    const lastTracked = samples.findLast(([, readings]) => readings.some(({tracked}) => tracked));
    slots = (lastTracked?.[1] ?? []).filter(({tracked}) => tracked).slice(0, trackingChannels).map(({prn}) => prn);
  }
  const byPrn = new Map();
  for (const [index, prn] of slots.entries()) {
    if (!Number.isInteger(prn)) continue;
    byPrn.set(prn, {key: `prn_${prn}`, prn, color: plotColors[index], points: []});
  }
  let previous = new Set();
  for (const [at, readings] of samples) {
    const present = new Set();
    for (const satellite of readings) {
      const prn = satellite.prn;
      const series = byPrn.get(prn);
      const strength = satellite.snr ?? satellite.signal_strength;
      if (!series || !isSkySignal(strength)) continue;
      series.points.push([at, strength, !previous.has(prn)]);
      present.add(prn);
    }
    previous = present;
  }
  const series = [...byPrn.values()].filter(({points}) => points.length);
  const legend = $("status-signal-legend");
  const signature = series.map(({prn, color}) => `${prn}:${color}`).join(",");
  if (legend.dataset.signature !== signature) {
    legend.dataset.signature = signature;
    legend.replaceChildren(...series.map(({prn, color}) => {
      const entry = element("span", "", prn);
      entry.title = `PRN ${prn}`;
      entry.setAttribute("aria-label", entry.title);
      const key = element("i", "series-key");
      key.style.setProperty("--series-color", color);
      entry.prepend(key);
      return entry;
    }));
  }
  legend.hidden = !series.length;
  $("status-signal-empty").hidden = Boolean(series.length);
  write("status-signal-empty", history?.error ? "Signal history unavailable" : history ? "No signal readings in the past hour" : "Waiting for signal history");
  plotHistory($("status-signal-canvas"), series, recentSkyHours, null, {start, end}, {
    valueDomain: [0, skySignalMaximum],
    expectedGap: 60,
    compact: true,
  });
}

const reportTokens = new RegExp([
  /(?<bad>\b(?:not (?:valid|ok)|invalid|faults?|errors?|err|fail(?:ed|ure)?)\b)/,
  /(?<warn>^[ \t]*>>[ \t]*(?:Recovery|Holdover|Power-?up|Locked to GPS:[ \t]*Stabilizing Frequency)\b|\b(?:Valid[ \t]*\/[ \t]*Reduced Accuracy|Reduced Accuracy)\b)/,
  /(?<muted>^[ \t]*(?:Locked to GPS|Recovery|Holdover|Power-?up)(?=[ \t]{2}|\r?$))/,
  /(?<good>^[ \t]*>>[ \t]*Locked to GPS\b|\bDiscipline: Locked to GPS\b|\b(?:OK|Valid|GPS 1PPS Synchronized to UTC)\b)/,
  /(?<heading>\b(?:Receiver Status|Synchronization|Acquisition|Health Monitor|SmartClock Mode|Reference Outputs|Holdover Uncertainty|GPS Receiver|Reference Oscillator|PRN[ \t]+El[ \t]+Az(?:[ \t]+(?:SS|C\/N))?)\b)/,
].map(({source}) => source).join("|"), "gim");

function writeReport(node, report) {
  if (node.textContent === report) return;
  const fragment = document.createDocumentFragment();
  let end = 0;
  for (const token of report.matchAll(reportTokens)) {
    const tone = Object.keys(token.groups).find((key) => token.groups[key] !== undefined);
    fragment.append(report.slice(end, token.index), element("span", "report-" + tone, token[0]));
    end = token.index + token[0].length;
  }
  fragment.append(report.slice(end));
  const scrollLeft = node.scrollLeft;
  node.replaceChildren(fragment);
  node.scrollLeft = scrollLeft;
}

function renderReport() {
  const snapshot = state.snapshot;
  const report = current().status_raw;
  const text = $("diagnostics-text");
  writeReport(text, report || "Waiting for status report.");
  text.toggleAttribute("data-scrollable", text.scrollWidth > text.clientWidth);
  write("report-freshness", sampleStamp(snapshot?.field_times?.status_raw));
  const notice = state.apiError ? "Dashboard connection lost."
    : snapshot?.connection?.status !== "connected" && report ? "Receiver disconnected. Showing the last report."
    : snapshot?.poll_errors?.status || "";
  write("report-notice", notice);
  $("report-notice").hidden = !notice;
}

function timingDuration(seconds, signed = false) {
  if (!Number.isFinite(seconds)) return "—";
  const absolute = Math.abs(seconds);
  const prefix = seconds < 0 ? "−" : seconds > 0 && signed ? "+" : "";
  const reading = absolute < 1 ? units(absolute * 1000, "ms", absolute < .01 ? 1 : 0) : units(absolute, "s", 2);
  return `${prefix}${reading}`;
}

function sampleAge(seconds) {
  if (!Number.isFinite(seconds)) return "—";
  if (seconds < 60) return units(Math.floor(seconds), "s");
  if (seconds < 3600) return units(Math.floor(seconds / 60), "min");
  return units(seconds / 3600, "h", 1);
}

function internetUtcEstimate(snapshot) {
  const reference = snapshot?.network_time;
  if (reference?.status !== "ready") return null;
  const serverTime = snapshot?.server_time;
  const offset = Number.isFinite(reference?.offset_s) && Number.isFinite(serverTime) ? reference.offset_s : null;
  const estimate = reference?.utc_now ?? (offset === null ? null : serverTime + offset);
  return Number.isFinite(estimate) ? estimate : null;
}

function renderInternetClock(snapshot, elapsed, estimate) {
  const reference = snapshot?.network_time;
  const serverTime = snapshot?.server_time;
  const shown = estimate === null ? null : epoch(estimate + (state.apiError ? 0 : elapsed));
  write("internet-clock", shown ? utcTime.format(shown) : "--:--:--");
  write("internet-date", shown ? utcDate.format(shown) : "—");

  const source = reference?.server;
  const sourceLabel = source && /(^|\.)nist\.gov\.?$/i.test(source) ? `NIST · ${source}` : source;
  const referenceAge = reference?.age_s ?? (Number.isFinite(reference?.sampled_at) && Number.isFinite(serverTime) ? serverTime - reference.sampled_at : null);
  keyValues("internet-fields", [
    ["Source", sourceLabel],
    ["Stratum", reference?.stratum],
    ["Round Trip", timingDuration(reference?.delay_s)],
    ["Sample Age", Number.isFinite(referenceAge) ? sampleAge(Math.max(0, referenceAge + elapsed)) : "—"],
  ]);

  if (state.apiError) {
    setTone("internet-pill", "Dashboard Offline", "warn");
    setTone("internet-clock-note", shown ? "Showing the last Internet UTC estimate." : "Dashboard connection lost.", "warn");
  } else if (shown) {
    setTone("internet-pill", "Network Sample", "good");
    setTone("internet-clock-note", "Estimated from the latest NTP sample.");
  } else if (reference?.status === "disabled") {
    setTone("internet-pill", "Disabled");
    setTone("internet-clock-note", "Internet time sampling is disabled.");
  } else if (reference?.status === "error") {
    setTone("internet-pill", "Source Unavailable", "warn");
    setTone("internet-clock-note", reference.error || "The Internet time source did not provide a usable sample.", "warn");
  } else if (reference?.status === "syncing") {
    setTone("internet-pill", "Sampling");
    setTone("internet-clock-note", "Waiting for the Internet time source to respond.");
  } else {
    setTone("internet-pill", "Waiting for Sample");
    setTone("internet-clock-note", "Waiting for Internet UTC telemetry.");
  }
}

function comparisonReading(offset, uncertainty) {
  const milliseconds = Math.max(Math.abs(offset), uncertainty || 0) < 1;
  const scale = milliseconds ? 1000 : 1;
  const unit = milliseconds ? "ms" : "s";
  const validUncertainty = Number.isFinite(uncertainty) && uncertainty > 0;
  const quantum = validUncertainty ? 10 ** Math.max(-3, Math.floor(Math.log10(uncertainty * scale))) : milliseconds ? 1 : 0.1;
  const digits = Math.max(0, Math.round(-Math.log10(quantum)));
  const roundedOffset = Math.round(Math.abs(offset) * scale / quantum) * quantum;
  const sign = roundedOffset === 0 ? "" : offset < 0 ? "−" : "+";
  const roundedUncertainty = Math.ceil(uncertainty * scale / quantum - 1e-10) * quantum;
  return {
    value: `${sign}${units(roundedOffset, unit, digits)}`,
    uncertainty: validUncertainty ? `±${units(roundedUncertainty, unit, digits)}` : "—",
  };
}

function renderTimeComparison(snapshot, elapsed) {
  const comparison = snapshot?.time_comparison;
  const status = comparison?.status;
  const ready = status === "ready" && Number.isFinite(comparison.offset_s);
  const reading = ready ? comparisonReading(comparison.offset_s, comparison.uncertainty_s) : null;
  const rollover = ready ? comparison.rollover_weeks : null;
  const calendarAdjustment = Number.isInteger(rollover) && rollover !== 0;
  const internetTime = snapshot?.network_time?.utc_now ?? snapshot?.server_time;
  const sample = comparison?.sampled_at;
  const age = Number.isFinite(internetTime) && Number.isFinite(sample) ? sampleAge(Math.max(0, internetTime - sample + elapsed)) : "—";
  write("comparison-value", reading?.value);
  $("comparison-fields").hidden = !ready;
  keyValues("comparison-fields", ready ? [["Uncertainty", reading.uncertainty], ["Sample Age", age]] : []);

  if (ready) {
    setTone("comparison-pill", state.apiError ? "Last Estimate" : calendarAdjustment ? "Rollover Adjusted" : "Serial Estimate", state.apiError || calendarAdjustment ? "warn" : "good");
    const adjustment = calendarAdjustment ? ` A ${rollover > 0 ? "+" : "−"}${numeric(Math.abs(rollover))}-week calendar adjustment applies to this estimate.` : "";
    setTone("comparison-note", `Estimated from the receiver’s serial UTC and NTP samples.${adjustment}`);
    return;
  }

  if (status === "simulation") {
    setTone("comparison-pill", "Simulation");
    setTone("comparison-note", "A live receiver is required for a timing comparison.");
  } else if (status === "disabled") {
    setTone("comparison-pill", "Disabled");
    setTone("comparison-note", "Internet time sampling is disabled.");
  } else if (status === "unavailable") {
    setTone("comparison-pill", "Unavailable", "warn");
    setTone("comparison-note", comparison.error || "The available samples cannot be compared.", "warn");
  } else {
    setTone("comparison-pill", "Waiting for Samples");
    setTone("comparison-note", comparison?.error || "Waiting for receiver and Internet UTC samples.");
  }
}

function snapshotElapsed() {
  return Math.max(0, (performance.now() - state.snapshotSeen) / 1000);
}

function receiverClockReading(snapshot, elapsed) {
  const latest = snapshot?.latest ?? {};
  const reported = isoDate(latest.receiver_time);
  const sampled = snapshot?.field_times?.receiver_time ?? snapshot?.updated_at;
  const serverTime = snapshot?.server_time;
  const connected = snapshot?.connection?.status === "connected" && !state.apiError;
  const leap = !reported ? latest.receiver_clock?.match(/^(\d{4}-\d\d-\d\d)T(\d\d:\d\d:60)/) : null;
  const reportedDay = reported ?? (leap ? isoDate(`${leap[1]}T00:00:00Z`) : null);
  const receiverAge = Number.isFinite(sampled) && Number.isFinite(serverTime) ? Math.max(0, serverTime - sampled + elapsed) : null;
  const statusPoll = snapshot?.status_poll;
  const completed = statusPoll ? statusPoll.completed_at : snapshot?.field_times?.status_raw;
  const statusAge = Number.isFinite(completed) && Number.isFinite(serverTime) ? Math.max(0, serverTime - completed + elapsed) : null;
  const advancing = connected && !snapshot?.poll_errors?.status && latest.time_valid !== false &&
    receiverAge !== null && statusAge !== null && statusAge <= (statusPoll?.max_age_s ?? 11);
  const display = reported ? new Date(reported.getTime() + (advancing ? Math.floor(receiverAge) : 0) * 1000) : null;
  const internetEstimate = internetUtcEstimate(snapshot);
  const networkOffset = internetEstimate !== null && Number.isFinite(serverTime) ? internetEstimate - serverTime : null;
  const sampleTime = sampled ?? serverTime;
  const comparison = Number.isFinite(sampleTime) ? epoch(sampleTime + (networkOffset ?? 0)) : null;
  const dayMs = 86400000;
  const dateGap = reportedDay && comparison ? Math.floor(comparison.getTime() / dayMs) - Math.floor(reportedDay.getTime() / dayMs) : 0;
  const rollover = snapshot?.time_comparison;
  const rolloverWeeks = rollover?.rollover_weeks;
  const adjusted = rollover?.status === "ready" && latest.time_valid === true && Boolean(reportedDay) && networkOffset !== null &&
    Number.isInteger(rolloverWeeks) && rolloverWeeks !== 0 && Math.abs(dateGap - rolloverWeeks * 7) <= 1;
  const displayDay = display ?? reportedDay;
  const calendar = adjusted ? new Date(displayDay.getTime() + rolloverWeeks * 7 * dayMs) : displayDay;
  return {
    sampled, statusAge, advancing, display, reportedDay, internetEstimate, networkOffset, dateGap, rolloverWeeks, adjusted, calendar,
    clock: display ? utcTime.format(display) : leap?.[2] ?? "--:--:--",
  };
}

function renderStatusClock() {
  const {statusAge, advancing, reportedDay, clock, calendar, adjusted, dateGap} = receiverClockReading(state.snapshot, snapshotElapsed());
  const unverified = reportedDay && current().time_valid === false;
  const clockState = unverified ? "Unverified" : reportedDay && !advancing ? "Last Sample" : "";
  write("status-report-age", statusAge === null ? "—" : `${Math.floor(statusAge)} s ago`);
  write("status-utc-state", clockState);
  $("status-utc-state").hidden = !clockState;
  write("status-utc-clock", clock);
  write("status-utc-date", calendar ? statusUtcDate.format(calendar) : "—");
  const dateNote = adjusted ? "Rollover Adjusted" : Math.abs(dateGap) > 1 ? "Date Discrepancy" : "";
  write("status-utc-date-note", dateNote);
  $("status-utc-date-note").hidden = !dateNote;
  $("status-utc").dataset.tone = reportedDay ? (advancing ? "good" : "warn") : "";
}

function renderClock() {
  const snapshot = state.snapshot;
  const latest = current();
  const elapsed = snapshotElapsed();
  const {
    sampled, advancing, display, reportedDay, clock, internetEstimate, networkOffset, dateGap, rolloverWeeks, adjusted, calendar,
  } = receiverClockReading(snapshot, elapsed);
  renderInternetClock(snapshot, elapsed, internetEstimate);
  renderTimeComparison(snapshot, elapsed);

  write("receiver-clock", clock);
  write("receiver-date", calendar ? utcDate.format(calendar) : "—");
  write("time-freshness", sampleStamp(reportedDay && Number.isFinite(sampled) ? sampled + (networkOffset ?? 0) : null));
  if (adjusted) {
    setTone("clock-pill", advancing ? "Rollover Adjusted" : "Last Sample · Adjusted", "warn");
    const shift = `${rolloverWeeks > 0 ? "+" : "−"}${numeric(Math.abs(rolloverWeeks))}`;
    setTone("receiver-clock-note", `Calendar adjusted by ${shift} weeks using Internet UTC. The Report tab shows the receiver’s original date.`, "warn");
  } else if (Math.abs(dateGap) > 1) {
    setTone("clock-pill", "Date Discrepancy", "warn");
    const exactRollover = Math.abs(dateGap) === 1024 * 7;
    const gapLabel = exactRollover ? "1,024 weeks" : `${numeric(Math.abs(dateGap))} days`;
    const direction = dateGap > 0 ? "behind" : "ahead of";
    setTone("receiver-clock-note", `Receiver date is ${gapLabel} ${direction} the ${networkOffset === null ? "server" : "Internet UTC"} sample date${exactRollover ? ", consistent with GPS week rollover" : ""}.`, "warn");
  } else if (latest.time_valid === false) {
    setTone("clock-pill", "Unverified UTC", "warn");
    setTone("receiver-clock-note", "The receiver flagged its UTC as unverified.", "warn");
  } else {
    setTone("clock-pill", reportedDay ? (advancing ? "Receiver Sample" : "Last Sample") : "No Time Sample", reportedDay ? (advancing ? "good" : "warn") : "");
    setTone("receiver-clock-note", display && advancing ? "The display advances between receiver samples." : "Time as reported by the receiver.");
  }
  keyValues("timing-fields", [
    ["GPS 1 PPS Reference", validity(latest.reference_valid)],
    ["Time Interval", units(latest.phase_ns, "ns")],
    ["Antenna Delay", units(latest.antenna_delay_ns, "ns")],
    ["Time Figure of Merit", latest.tfom],
    ["Frequency Figure of Merit", latest.ffom],
    ["Receiver UTC", validity(latest.time_valid)],
  ]);
}

function dashboardNow() {
  const sampled = state.snapshot?.server_time;
  return Number.isFinite(sampled) ? sampled + snapshotElapsed() : Date.now() / 1000;
}

function nextMapPassText({rise, message}) {
  if (!rise) return message;
  const prn = String(rise.prn).padStart(2, "0");
  const mask = Number.isFinite(rise.elevationMask) ? `${rise.elevationMask}°` : "the receiver mask";
  return `Next PRN ${prn} in ${rise.countdown} · crosses ${mask} at ${utcTime.format(epoch(rise.at))} UTC${rise.cached ? " · cached elements" : ""}`;
}

function renderMap(next = passPanel.nextOnMap()) {
  const latest = current();
  const position = latest.position || {};
  const hasPosition = Number.isFinite(position.latitude) && Number.isFinite(position.longitude);
  const reportedMask = latest.elevation_mask ?? latest.elevation_mask_deg;
  const elevationMask = Number.isFinite(reportedMask) && reportedMask >= 0 && reportedMask <= 90 ? reportedMask : null;
  const satellites = Array.isArray(latest.satellites) ? latest.satellites : [];
  write("map-freshness", sampleStamp(Math.max(state.snapshot?.field_times?.position || 0, state.snapshot?.field_times?.satellites || 0) || state.snapshot?.updated_at));
  setTone("position-pill", hasPosition ? (latest.position_mode || "Position received") : "No position sample", hasPosition ? "good" : "");
  write("latitude", units(position.latitude, "°", 6));
  write("longitude", units(position.longitude, "°", 6));
  write("altitude", units(position.altitude_m, "m", 1));
  write("sky-count", satellites.length ? `${satellites.filter(({tracked}) => tracked).length} tracked` : "—");
  const skyHistory = state.skyHistory?.hours === state.skyHours ? state.skyHistory : null;
  const paths = skyHistory?.samples ?? [];
  plotWorld($("world-canvas"), state.land, position, satellites, paths, state.predictedPass, elevationMask, next.rise?.point ? next.rise : null);
  plotSky($("sky-canvas"), satellites, paths, state.predictedPass);
  write("next-map-pass", nextMapPassText(next));
  $("next-map-pass").classList.toggle("visually-hidden", Boolean(next.rise?.point) || !hasPosition);
  $("world-visibility-legend").hidden = !hasPosition;
  write("map-horizon-label", elevationMask === 0 ? "Horizon and Receiver Mask · 0°" : "Geometric Horizon · 0°");
  $("map-mask").hidden = elevationMask === null || elevationMask === 0;
  write("map-mask-label", elevationMask === 90 ? "Receiver Mask · 90° (Zenith)" : `Receiver Mask · ${elevationMask}°`);
  $("map-mask").classList.toggle("at-zenith", elevationMask === 90);
  $("predicted-track-note").hidden = !state.predictedPass;
  if (state.predictedPass) write("predicted-track-note", `Predicted pass · PRN ${state.predictedPass.prn}`);
  $("sky-path-status").hidden = !skyHistory?.error;
  write("sky-path-status", skyHistory?.error || "");
  renderAntennaHistory();

  const signature = JSON.stringify(satellites);
  if ($("satellite-rows").dataset.signature !== signature) {
    const rows = [...satellites].sort((a, b) => a.prn - b.prn).map((satellite) => {
      const row = tableRow([satellite.prn, units(satellite.azimuth, "°"), units(satellite.elevation, "°"), numeric(satellite.snr ?? satellite.signal_strength), satellite.tracked ? "Tracked" : satellite.acquiring ? "Acquiring" : "Visible"]);
      if (satellite.tracked) row.lastElementChild.dataset.tone = "good";
      return row;
    });
    populateRows("satellite-rows", rows.length ? rows : [tableNotice(5, "Waiting for satellite telemetry.")], signature);
  }
}

function phaseSettings() {
  const enabled = $("phase-filter").checked;
  $("phase-alpha").disabled = !enabled;
  const alpha = $("phase-alpha").valueAsNumber;
  const limit = $("phase-limit").valueAsNumber;
  return {
    alpha: enabled && Number.isFinite(alpha) && alpha > 0 && alpha <= 1 ? alpha : null,
    limit: Number.isFinite(limit) && limit > 0 ? limit : null,
  };
}

function plottedStatistics(points) {
  const measurements = points.map(([, value]) => value);
  const count = measurements.length;
  if (!count) return {count};
  const mean = measurements.reduce((sum, value) => sum + value, 0) / count;
  const variation = measurements.reduce((sum, value) => sum + (value - mean) ** 2, 0);
  return {
    last: measurements.at(-1),
    min: Math.min(...measurements),
    max: Math.max(...measurements),
    mean,
    stddev: count > 1 ? Math.sqrt(variation / (count - 1)) : null,
    count,
  };
}

function renderGraphs() {
  const settings = phaseSettings();
  const signal = state.graphMode === signalMetric;
  const ntp = state.graphMode === ntpMetric;
  let selected = state.metrics.filter(({key}) => state.selectedMetrics.has(key));
  if (signal) selected = state.signalPrn === null ? [] : [{key: signalMetric, label: `PRN ${state.signalPrn}`, unit: "SS"}];
  if (ntp) selected = ntpMeasurements;
  const series = selected.map((metric) => ({
    ...metric,
    points: state.history[metric.key] || [],
    color: metric.color ?? plotColors[signal ? 0 : state.metrics.indexOf(metric) % plotColors.length],
  }));
  const phase = series.find(({key}) => key === "phase_ns");
  if (phase && settings.alpha && settings.alpha === state.filteredAlpha) {
    series.push({...phase, key: "phase_filtered", label: "TI Low-Pass", color: "#f3abe1", points: state.history.phase_filtered || []});
  }
  const primary = series.find(({points}) => points.length) || series[0];
  const title = ntp ? "NTP History" : signal ? "Satellite Signal Strength" : series.length > 1 ? "Measurement Overlays" : primary?.label || "Measurement History";
  write("graph-label", title);
  $("graph-canvas").setAttribute("aria-label", title);
  write("graph-unit", ntp ? "ms · Shared Scale" : signal ? "SS · Relative Units" : series.length > 1 ? `Y Axis · ${primary.label}${primary.unit ? ` (${primary.unit})` : ""}` : primary?.unit || "—");
  $("graph-unit").title = !ntp && series.length > 1 ? "Other measurements use separate vertical scales. Raw and filtered TI share one scale." : "";
  const emptyText = state.graphError || (ntp
    ? (state.ntpInfo?.server ? "No successful NTP samples in this range." : state.ntpInfo ? "Internet time polling is disabled." : "Loading NTP history.")
    : signal ? "No satellite signal samples in this range." : !series.length ? "Select a measurement." : "No samples in this range.");
  write("graph-empty", emptyText);
  $("graph-empty").hidden = series.some(({points}) => points.length) && !state.graphError;
  for (const button of $("graph-metrics").querySelectorAll("button")) {
    const metric = button.dataset.metric;
    button.setAttribute("aria-pressed", String(signal || ntp ? metric === state.graphMode : state.selectedMetrics.has(metric)));
  }
  $("phase-options").hidden = signal || ntp;
  $("signal-prn-field").hidden = !signal;
  $("ntp-history-note").hidden = !ntp || !state.ntpInfo?.server;
  if (ntp && state.ntpInfo?.server) {
    const peers = state.ntpInfo.peers.map(({address, stratum}) => `${address} (stratum ${stratum})`).join(" · ");
    write("ntp-history-note", `${state.ntpInfo.server} · Offset is the NTP reference minus this computer’s clock.${peers ? ` Peers: ${peers}.` : ""}`);
  }
  if (signal) renderSignalChoices();
  const presentation = series.map(({key, label, unit, points, color}) => {
    const suffix = unit ? ` (${unit})` : "";
    const stats = state.stats[key] || plottedStatistics(points);
    return {label: `${label}${suffix}`, stats, color, plotted: !state.stats[key]};
  });
  const signature = JSON.stringify(presentation);
  if ($("graph-series-rows").dataset.signature !== signature) {
    const rows = presentation.map(({label, stats, color, plotted}) => {
      const row = tableRow([label, ...[stats.last, stats.min, stats.max, stats.mean, stats.stddev, stats.trend_per_hour].map((value) => numeric(value)), stats.count]);
      const key = element("span", "series-key");
      key.style.setProperty("--series-color", color);
      row.firstElementChild.prepend(key);
      if (plotted) row.title = "Statistics use the plotted points.";
      return row;
    });
    populateRows("graph-series-rows", rows.length ? rows : [tableNotice(8, signal ? "No PRN available in this range." : "Waiting for measurement definitions.")], signature);
  }
  const exportLink = $("export-history");
  exportLink.hidden = (signal || ntp) && !series.some(({points}) => points.length);
  const exportMetric = selected.length === 1 ? `&metric=${encodeURIComponent(selected[0].key)}` : "";
  exportLink.href = ntp ? `/api/ntp-history.csv?hours=${state.graphHours}` : signal ? `/api/signal-history.csv?hours=${state.graphHours}&prn=${state.signalPrn}` : `/api/history.csv?hours=${state.graphHours}${exportMetric}`;
  exportLink.title = selected.length === 1 ? `Export ${selected[0].label} raw samples` : "Export all raw measurements in the selected range";
  const outageOnly = $("recovery-filter").value === "outage";
  $("recovery-panel").hidden = ntp;
  if (!ntp) renderRecovery(state.recovery, state.graphError, outageOnly);
  renderKioskGraphs();
  plotHistory($("graph-canvas"), series, state.graphHours, signal || ntp ? null : settings.limit, state.graphRange, {
    recovery: state.recovery, outageOnly, sharedScale: ntp, expectedGap: state.ntpInfo?.poll_interval_s,
  });
}

function renderSignalChoices() {
  const select = $("signal-prn");
  const prns = [...new Set([...state.signalPrns, state.signalPrn])].filter(Number.isInteger).sort((a, b) => a - b);
  const signature = prns.join(",");
  if (select.dataset.signature !== signature) {
    const options = prns.map((prn) => new Option(`PRN ${prn}`, String(prn)));
    select.replaceChildren(...(options.length ? options : [new Option("No Samples", "")]));
    select.dataset.signature = signature;
  }
  select.disabled = prns.length === 0;
  if (state.signalPrn !== null && select.value !== String(state.signalPrn)) select.value = String(state.signalPrn);
}

function renderLog() {
  const withSystem = $("system-log").checked;
  const entries = (state.snapshot?.log ?? []).filter(({source}) => withSystem || source !== "system");
  const panel = $("command-log");
  const signature = JSON.stringify([withSystem, entries]);
  if (panel.dataset.signature === signature) return;
  panel.dataset.signature = signature;
  panel.replaceChildren(...entries.slice().sort((a, b) => b.at - a.at).map((entry) => {
    const item = element("article");
    item.dataset.entryId = String(entry.at);
    const heading = element("header");
    const date = epoch(entry.at);
    heading.append(element("time", "", date ? `${utcTime.format(date)} UTC` : "—"), element("code", "", entry.command));
    item.append(heading, element("pre", entry.error ? "error" : "", entry.error || entry.response || "Sent"));
    if (entry.warning) item.append(element("pre", "warning", entry.warning));
    return item;
  }));
  if (!entries.length) panel.append(element("p", "muted", "No commands sent."));
  renderKioskControls();
}

function renderActive() {
  renderConnection();
  if (state.view === "status") renderStatus();
  if (state.view === "report") renderReport();
  if (state.view === "time") {
    renderClock();
    renderTimeScales(state.snapshot, Boolean(state.apiError));
  }
  if (state.view === "map") renderMap();
  if (state.view === "graphs") renderGraphs();
  if (state.view === "controls") renderLog();
}

async function refreshState() {
  const id = ++state.stateRequest;
  try {
    const snapshot = await request("/api/state");
    if (id !== state.stateRequest) return;
    const oldMode = state.snapshot?.connection?.demo;
    state.snapshot = snapshot;
    state.snapshotSeen = performance.now();
    passPanel.update(snapshot);
    for (const chart of statusHistoryCharts) chart.update(snapshot);
    state.apiError = "";
    if (oldMode !== snapshot.connection?.demo) {
      resetGraphHistory();
      state.signalPrn = null;
      state.signalPrns = [];
      state.skyHistory = null;
      state.satelliteSlots.fill(null);
      $("heatmap-prn").value = "";
      heatmapState.payload = null;
      heatmapState.error = "";
      heatmapState.request++;
      void loadHistory();
      void loadSkyHistory();
      void loadAntennaHistory();
    }
  } catch (error) {
    if (id !== state.stateRequest) return;
    state.apiError = error.message;
  }
  renderActive();
}

async function refreshLoop() {
  await refreshState();
  window.setTimeout(refreshLoop, 1250);
}

function resetGraphHistory() {
  state.history = {};
  state.stats = {};
  state.graphRange = null;
  state.recovery = null;
  state.ntpInfo = null;
  state.filteredAlpha = null;
  state.graphError = "";
}

async function loadHistory() {
  if (state.view !== "graphs") return;
  const id = ++state.graphRequest;
  state.graphRequestedAt = Date.now();
  const signal = state.graphMode === signalMetric;
  const ntp = state.graphMode === ntpMetric;
  const alpha = !signal && !ntp && state.selectedMetrics.has("phase_ns") ? phaseSettings().alpha : null;
  const filter = alpha ? `&phase_alpha=${alpha}` : "";
  const prn = state.signalPrn !== null ? `&prn=${state.signalPrn}` : "";
  try {
    const route = ntp ? "ntp-history" : signal ? "signal-history" : "history";
    const result = await request(`/api/${route}?hours=${state.graphHours}${signal ? prn : filter}`);
    if (id !== state.graphRequest) return;
    if (signal) {
      state.signalPrn = result.prn;
      state.signalPrns = result.prns;
      state.history = {[signalMetric]: result.points};
      state.stats = {[signalMetric]: result.stats[result.prn]};
    } else {
      state.history = result.series || {};
      state.stats = result.stats || {};
    }
    state.graphRange = {start: result.start, end: result.end};
    state.recovery = result.recovery || null;
    state.ntpInfo = ntp ? result : null;
    state.filteredAlpha = alpha;
    state.graphError = "";
  } catch (error) {
    if (id !== state.graphRequest) return;
    resetGraphHistory();
    state.graphError = signal && error.status === 404 ? "Restart the monitor to enable satellite signal history." : "History unavailable.";
  }
  if (state.view === "graphs") renderGraphs();
}

async function loadSkyHistory() {
  const hours = state.view === "status" ? recentSkyHours : state.view === "map" ? state.skyHours : 0;
  const id = ++state.skyRequest;
  if (!hours) return;
  try {
    const result = await request(`/api/sky-history?hours=${hours}`);
    if (id !== state.skyRequest) return;
    state.skyHistory = {hours, samples: result.samples ?? []};
  } catch {
    if (id !== state.skyRequest) return;
    state.skyHistory = {hours, samples: [], error: "Track History Unavailable"};
  }
  if (state.view === "status") renderStatus();
  if (state.view === "map") renderMap();
}

async function loadDefinitions() {
  try {
    const data = await request("/api/commands");
    state.commands = data.commands;
    state.metrics = data.metrics.map((metric) => ({
      ...metric,
      label: metric.label.replace(/(^|\s)([a-z]\w*)/g, (_, space, word) => space + (word === "of" ? word : word[0].toUpperCase() + word.slice(1))),
    }));
    const groups = new Map();
    for (const preset of state.commands) {
      const category = preset.category || "Commands";
      if (!groups.has(category)) {
        const group = element("optgroup");
        group.label = category;
        groups.set(category, group);
        $("command-preset").append(group);
      }
      const option = element("option", "", `${preset.label} · ${preset.command}`);
      option.value = preset.command;
      groups.get(category).append(option);
    }
    for (const metric of state.metrics) {
      const toggle = element("button", "", metric.label);
      toggle.type = "button";
      toggle.dataset.metric = metric.key;
      $("graph-metrics").insertBefore(toggle, $("signal-metric"));
      if (!statusMetrics.includes(metric.key)) continue;
      const card = element("a", "panel metric");
      card.href = `#graphs?metric=${encodeURIComponent(metric.key)}`;
      const reading = element("div", "metric-reading");
      const value = element("strong", "", "—");
      value.id = `metric-${metric.key}`;
      reading.append(value, element("small", "", metric.unit));
      card.append(element("h2", "metric-label", metric.label), reading);
      $("metric-grid").append(card);
    }
    if (!state.metrics.some(({key}) => state.selectedMetrics.has(key)) && state.metrics.length) state.selectedMetrics = new Set([state.metrics[0].key]);
    selectView();
  } catch {
    window.setTimeout(loadDefinitions, 5000);
  }
}

async function loadPorts() {
  try {
    const data = await request("/api/ports");
    if (!$("serial-port").value) $("serial-port").value = data.default_port || "";
    $("serial-ports").replaceChildren(...data.ports.map(({device, description}) => {
      const option = element("option", "", description);
      option.value = device;
      return option;
    }));
  } catch (error) {
    setTone("connection-message", error.message, "bad");
  }
}

async function changeConnection(connecting) {
  if (state.busy) return;
  const port = $("serial-port").value.trim();
  const demo = $("demo-mode").checked;
  if (connecting && !port && !demo) {
    setTone("connection-message", "Choose a serial port.", "bad");
    $("serial-port").focus();
    return;
  }
  state.busy = "connection";
  renderConnection();
  setTone("connection-message", connecting ? "Connecting…" : "Disconnecting…");
  try {
    await request(connecting ? "/api/connect" : "/api/disconnect", connecting ? {port, baudrate: Number($("baud-rate").value), demo} : {});
    await refreshState();
    setTone("connection-message", "");
  } catch (error) {
    setTone("connection-message", error.message, "bad");
  } finally {
    state.busy = "";
    renderConnection();
  }
}

async function pollNow() {
  if (state.busy) return;
  state.busy = "poll";
  renderConnection();
  setTone("connection-message", "Requesting a fresh sample…");
  try {
    await request("/api/poll", {});
    setTone("connection-message", "Poll requested.");
  } catch (error) {
    setTone("connection-message", error.message, "bad");
  } finally {
    state.busy = "";
    renderConnection();
  }
}

function commandFor(value) {
  return state.commands.find(({command}) => command.toUpperCase() === value.toUpperCase());
}

function confirmCommand(command) {
  const dialog = $("confirm-command");
  write("confirm-command-text", command);
  dialog.returnValue = "cancel";
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "send"), {once: true});
  });
}

function expectsResponse(command) {
  const preset = commandFor(command);
  return preset?.expect_response ?? command.includes("?");
}

function updateResponseToggle(command) {
  const query = expectsResponse(command);
  $("expect-response").checked = query;
  $("expect-response").disabled = query;
}

function presetHelp(preset) {
  if (!preset) return "Choose a preset or enter an instrument command.";
  return [preset.description, preset.parameters ? `Arguments · ${preset.parameters}` : ""].filter(Boolean).join(" ");
}

async function sendCommand() {
  if (state.busy) return;
  const command = $("raw-command").value.trim();
  const preset = commandFor(command);
  const mutating = preset?.dangerous || command.split(";").some((part) => !part.includes("?"));
  if (!command) return;
  state.busy = "command";
  renderConnection();
  try {
    const body = {command, confirm: Boolean(mutating), expect_response: $("expect-response").checked};
    if (mutating && !await confirmCommand(command)) {
      setTone("command-message", "Command canceled.");
      return;
    }
    setTone("command-message", "Sending…");
    let result;
    try {
      result = await request("/api/command", body);
    } catch (error) {
      if (error.code !== "confirmation_required" || body.confirm) throw error;
      if (!await confirmCommand(command)) {
        setTone("command-message", "Command canceled.");
        return;
      }
      result = await request("/api/command", {...body, confirm: true});
    }
    setTone("command-message", result.error || result.warning || (result.response ? "Response received." : "Command sent."), result.error ? "bad" : result.warning ? "warn" : "");
    await refreshState();
  } catch (error) {
    setTone("command-message", error.message, "bad");
    await refreshState();
  } finally {
    state.busy = "";
    renderConnection();
  }
}

function handleRange(groupID, assign) {
  $(groupID).addEventListener("click", (event) => {
    const button = event.target.closest("button[data-hours]");
    if (!button) return;
    for (const choice of $(groupID).querySelectorAll("button")) choice.setAttribute("aria-pressed", String(choice === button));
    assign(Number(button.dataset.hours));
  });
}

let touchStart = null;
const touchTarget = "input, textarea, select, button, a, dialog, .terminal, .table-wrap, #diagnostics-text[data-scrollable]";
$("screens").addEventListener("touchstart", (event) => {
  if (event.touches.length !== 1 || event.target.closest(touchTarget)) {
    touchStart = null;
    return;
  }
  const touch = event.touches[0];
  touchStart = {id: touch.identifier, x: touch.clientX, y: touch.clientY};
}, {passive: true});
$("screens").addEventListener("touchend", (event) => {
  if (!touchStart) return;
  const touch = Array.from(event.changedTouches).find(({identifier}) => identifier === touchStart.id);
  const start = touchStart;
  touchStart = null;
  if (!touch) return;
  const dx = touch.clientX - start.x;
  const dy = touch.clientY - start.y;
  if (Math.abs(dx) > 70 && Math.abs(dx) > Math.abs(dy) * 1.5) advanceView(dx < 0 ? 1 : -1);
}, {passive: true});
$("screens").addEventListener("touchcancel", () => { touchStart = null; }, {passive: true});
window.addEventListener("hashchange", selectView);
window.addEventListener("resize", renderActive);
window.addEventListener("keydown", (event) => {
  if (event.altKey || event.ctrlKey || event.metaKey || event.target.closest(touchTarget) || $("confirm-command").open) return;
  if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
    event.preventDefault();
    advanceView(event.key === "ArrowRight" ? 1 : -1);
  }
});

$("command-preset").addEventListener("change", (event) => {
  const preset = commandFor(event.target.value);
  if (!preset) return;
  $("raw-command").value = preset.command;
  updateResponseToggle(preset.command);
  write("command-help", presetHelp(preset));
});
$("raw-command").addEventListener("input", (event) => {
  const command = event.target.value.trim();
  const preset = commandFor(command);
  $("command-preset").value = preset?.command || "";
  updateResponseToggle(command);
  write("command-help", presetHelp(preset));
});
$("connection-form").addEventListener("submit", (event) => { event.preventDefault(); void changeConnection(true); });
$("disconnect-button").addEventListener("click", () => void changeConnection(false));
$("poll-button").addEventListener("click", pollNow);
$("refresh-ports").addEventListener("click", loadPorts);
$("demo-mode").addEventListener("change", renderConnection);
$("command-form").addEventListener("submit", (event) => { event.preventDefault(); void sendCommand(); });
$("system-log").addEventListener("change", renderLog);

$("graph-metrics").addEventListener("click", (event) => {
  const metric = event.target.closest("button[data-metric]")?.dataset.metric;
  if (!metric) return;
  if (metric === signalMetric || metric === ntpMetric || state.graphMode !== "receiver") {
    if (metric !== state.graphMode) location.hash = `graphs?metric=${metric}`;
    return;
  }
  if (!state.selectedMetrics.has(metric)) state.selectedMetrics.add(metric);
  else if (state.selectedMetrics.size > 1) state.selectedMetrics.delete(metric);
  renderGraphs();
  if (metric === "phase_ns" && phaseSettings().alpha) void loadHistory();
});
$("phase-filter").addEventListener("change", () => { renderGraphs(); void loadHistory(); });
let filterTimer;
$("phase-alpha").addEventListener("input", () => {
  renderGraphs();
  window.clearTimeout(filterTimer);
  filterTimer = window.setTimeout(loadHistory, 250);
});
$("phase-limit").addEventListener("input", renderGraphs);
$("recovery-filter").addEventListener("change", renderGraphs);
$("signal-prn").addEventListener("change", (event) => {
  state.signalPrn = Number(event.target.value);
  resetGraphHistory();
  renderGraphs();
  void loadHistory();
});
handleRange("graph-periods", (hours) => {
  state.graphHours = hours;
  resetGraphHistory();
  renderGraphs();
  void loadHistory();
});
handleRange("sky-periods", (hours) => { state.skyHours = hours; renderMap(); void loadSkyHistory(); });

document.documentElement.style.setProperty("--sky-strength-gradient", skySignalGradient);
wireAntennaHistory();
const passPanel = createPassesPanel($("passes-panel"), {
  request,
  clock: dashboardNow,
  onTrackChange(pass) {
    if (state.predictedPass === pass) return;
    state.predictedPass = pass;
    if (state.view === "map") renderMap();
  },
});
wireKioskGraphs(renderGraphs);
const statusHistoryCharts = [
  createStatusEfcChart($("status-efc"), {request}),
  createStatusHistoryChart($("status-phase"), {
    request,
    metric: "phase_ns",
    title: "1 PPS Time Interval (ns)",
    label: "1 PPS time interval history in nanoseconds over the past hour, centered on zero",
    sampleName: "1 PPS time interval",
    expectedGap: 7,
    centerOnZero: true,
  }),
];
selectView();
void refreshLoop();
void loadPorts();
void loadDefinitions();
void request("/land.json").then((land) => {
  state.land = land;
  if (state.view === "map") renderMap();
}).catch(() => {});
window.setInterval(() => {
  const interval = state.graphHours > 6 ? 60000 : 10000;
  if (Date.now() - state.graphRequestedAt >= interval) void loadHistory();
}, 5000);
window.setInterval(loadSkyHistory, 30000);
window.setInterval(() => {
  if (state.view === "time") renderClock();
  if (state.view === "status") renderStatusClock();
  if (state.view === "map") {
    const next = passPanel.nextOnMap();
    if ($("next-map-pass").textContent !== nextMapPassText(next)) renderMap(next);
  }
}, 250);
