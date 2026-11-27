"use strict";

const mapPassHours = "24";
const mapPassRefreshMs = 2 * 60 * 60 * 1000;

function upcomingMapPass(forecast, now) {
  if (!["ready", "cached"].includes(forecast?.status)) return null;
  const hoursAhead = forecast.hours ?? Number(mapPassHours);
  if (Number.isFinite(forecast.generated_at) && now >= forecast.generated_at + hoursAhead * 3600) return null;
  let next = null;
  for (const pass of forecast.passes ?? []) {
    if (!Number.isInteger(pass.prn) || !Number.isFinite(pass.aos_at) || pass.aos_at <= now) continue;
    if (!next || pass.aos_at < next.aos_at) next = pass;
  }
  if (!next) return null;
  const remaining = Math.ceil(next.aos_at - now);
  const hours = Math.floor(remaining / 3600);
  const minutes = Math.floor(remaining % 3600 / 60);
  const seconds = String(remaining % 60).padStart(2, "0");
  const countdown = hours ? `${hours}h ${String(minutes).padStart(2, "0")}m ${seconds}s` : `${minutes}m ${seconds}s`;
  const first = next.track?.[0];
  const point = first?.at === next.aos_at && Number.isFinite(first.latitude) && Math.abs(first.latitude) <= 90
    && Number.isFinite(first.longitude) && Math.abs(first.longitude) <= 180 ? first : null;
  return {prn: next.prn, countdown, elevationMask: forecast.elevation_mask, point, at: next.aos_at, cached: forecast.status === "cached"};
}

function createPassesPanel(container, {request = fetchPredictions, clock = () => Date.now() / 1000, onTrackChange = () => {}} = {}) {
  const utc = new Intl.DateTimeFormat("en-GB", {
    timeZone: "UTC", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  });
  const directions = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"];
  const forecasts = new Map();
  let siteKey = null;
  let forecastSite = null;
  let visible = false;
  let loading = false;
  let automaticForecasts = true;
  let mapPassNextAttempt = 0;
  let error = "";
  let selection = null;
  let paginated = false;
  let page = 0;
  let pageSize = 1;
  let drawnForecast = null;
  let drawnRows = "";

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text != null) element.textContent = text;
    return element;
  }

  const title = node("h2", "", "Upcoming GPS Passes");
  title.id = `${container.id || "passes"}-title`;
  container.setAttribute("aria-labelledby", title.id);
  container.hidden = true;
  const hours = node("select");
  for (const horizon of [6, 12, 24]) {
    const option = node("option", "", `Next ${horizon} Hours`);
    option.value = horizon;
    hours.append(option);
  }
  hours.value = "24";
  const rangeLabel = node("label", "passes-range");
  rangeLabel.append(node("span", "visually-hidden", "Prediction range"), hours);
  const load = node("button", "secondary passes-load");
  load.type = "button";
  const actions = node("div", "passes-actions");
  actions.append(rangeLabel, load);
  const heading = node("div", "passes-heading");
  heading.append(title, actions);
  const source = node("p", "passes-source muted");
  const notice = node("p", "passes-notice muted");
  notice.setAttribute("role", "status");
  const list = node("ol", "passes-list");
  list.setAttribute("aria-label", "Predicted passes");
  list.setAttribute("role", "list");
  const labels = node("div", "passes-columns passes-headings");
  labels.setAttribute("aria-hidden", "true");
  for (const label of ["Satellite", "Rise UTC", "Peak UTC", "Set UTC"]) labels.append(node("span", "", label));
  const previousPage = node("button", "secondary", "Previous");
  const nextPage = node("button", "secondary", "Next");
  const clearTrack = node("button", "secondary passes-clear-track", "Clear Track");
  for (const button of [previousPage, nextPage, clearTrack]) button.type = "button";
  const pageLabel = node("span", "muted");
  pageLabel.setAttribute("aria-live", "polite");
  const selectionLabel = node("p", "passes-selection");
  selectionLabel.setAttribute("role", "status");
  const pages = node("nav", "kiosk-map-pager passes-pages");
  pages.setAttribute("aria-label", "GPS pass pages");
  pages.append(previousPage, pageLabel, nextPage, selectionLabel, clearTrack);
  const results = node("div", "passes-results");
  results.append(labels, list, pages);
  const selectedNote = node("p", "passes-selection muted");
  selectedNote.setAttribute("role", "status");
  container.replaceChildren(heading, source, notice, results, selectedNote);

  function setText(element, text) {
    if (element.textContent !== text) element.textContent = text;
    element.hidden = !text;
  }

  function timestamp(at, alternate = "—") {
    if (!Number.isFinite(at)) return node("span", "", alternate);
    const date = new Date(at * 1000);
    if (!Number.isFinite(date.getTime())) return node("span", "", alternate);
    const element = node("time", "", utc.format(date));
    element.dateTime = date.toISOString();
    element.title = date.toUTCString();
    return element;
  }

  function bearing(angle) {
    if (!Number.isFinite(angle)) return "";
    return `${directions[Math.round(angle / 22.5) % 16]} · ${Math.round(angle) % 360}°`;
  }

  function satelliteLabel(pass) {
    if (pass.prn !== null && pass.prn !== undefined) return `PRN ${String(pass.prn).padStart(2, "0")}`;
    return pass.name || `NORAD ${pass.norad_id}`;
  }

  function passStage(title, at, angle, alternate) {
    const stage = node("span", "passes-stage");
    stage.append(node("span", "passes-stage-label", title), timestamp(at, alternate));
    if (angle) stage.append(node("span", "passes-angle", angle));
    return stage;
  }

  function inView(pass, now) {
    return Boolean(pass.ongoing || (Number.isFinite(pass.aos_at) && pass.aos_at <= now));
  }

  function makeRow(pass, now) {
    const line = node("li");
    const row = node("button", "passes-columns passes-row");
    row.type = "button";
    row.dataset.passId = String(pass.id);
    row.disabled = !pass.track?.length;
    const satellite = node("span", "passes-satellite");
    satellite.append(node("strong", "", satelliteLabel(pass)));
    if (pass.norad_id) satellite.append(node("span", "passes-norad", `NORAD ${pass.norad_id}`));
    if (inView(pass, now)) {
      satellite.append(node("span", "passes-in-view", "In View"));
    }
    row.append(
      satellite,
      passStage("Rise UTC", pass.aos_at, bearing(pass.aos_azimuth_deg), "Already up"),
      passStage("Peak UTC", pass.peak_at, Number.isFinite(pass.peak_elevation_deg) ? `${pass.peak_elevation_deg.toFixed(1)}° elevation` : ""),
      passStage("Set UTC", pass.los_at, bearing(pass.los_azimuth_deg), "Beyond forecast"),
    );
    row.addEventListener("click", () => setSelection(selection === pass ? null : pass));
    line.append(row);
    return line;
  }

  function setSelection(pass) {
    const changed = selection !== pass;
    selection = pass;
    for (const button of list.querySelectorAll(".passes-row")) {
      button.setAttribute("aria-pressed", String(pass !== null && String(pass.id) === button.dataset.passId));
    }
    setText(selectedNote, !paginated && pass ? `${satelliteLabel(pass)} track selected. Tap the pass again to clear it.` : "");
    setText(selectionLabel, paginated && pass ? `${satelliteLabel(pass)} track shown on both plots` : "");
    clearTrack.hidden = !paginated || !pass;
    if (visible && changed) onTrackChange(pass);
  }

  function render() {
    const forecast = forecasts.get(hours.value);
    const now = clock();
    const expired = Number.isFinite(forecast?.generated_at) && now >= forecast.generated_at + Number(hours.value) * 3600;
    const passes = expired ? [] : (forecast?.passes ?? [])
      .filter((pass) => !Number.isFinite(pass.los_at) || pass.los_at >= now)
      .sort((first, second) => Number(inView(first, now)) - Number(inView(second, now))
        || (first.aos_at ?? Infinity) - (second.aos_at ?? Infinity));
    hours.disabled = loading;
    load.disabled = loading || !siteKey;
    setText(load, loading ? "Calculating…" : forecast ? "Refresh Predictions" : "Load Predictions");
    container.setAttribute("aria-busy", String(loading));
    const metadata = [];
    if (forecast?.demo === true) metadata.push("Demo location");
    if (forecast?.source) metadata.push(forecast.source);
    if (Number.isFinite(forecast?.elevation_mask)) {
      metadata.push(`Elevation mask ${forecast.elevation_mask}°${forecast.mask_is_default ? " (factory default)" : ""}`);
    }
    if (Number.isFinite(forecast?.tle_at)) {
      const age = Number.isFinite(forecast.generated_at) ? Math.round(Math.max(0, forecast.generated_at - forecast.tle_at) / 3600) : null;
      metadata.push(`Oldest TLE epoch ${timestamp(forecast.tle_at).textContent} UTC${age == null ? "" : ` (${age} h old at calculation)`}`);
    }
    setText(source, metadata.join(" · "));
    let message = "";
    if (loading) message = "Calculating passes for the receiver position.";
    else if (error) message = forecast ? `Refresh failed. ${error} Showing the last calculations.` : error;
    else if (!siteKey) message = forecast ? "Showing the last calculations for the receiver position." : "Waiting for the receiver position.";
    else if (!forecast) message = "Load a forecast from GPS orbital elements for the receiver position.";
    else if (expired) message = "This forecast has ended. Refresh to see upcoming passes.";
    else if (forecast.reason) message = forecast.reason;
    else if (forecast.status !== "ready" && forecast.status !== "cached") message = "GPS pass predictions are unavailable.";
    else if (!passes.length) message = "No passes above the elevation mask remain in this forecast.";
    else if (forecast.status === "cached") message = "Calculations use previously downloaded orbital elements.";
    setText(notice, message);
    results.hidden = !passes.length;
    pages.hidden = !paginated;
    const lastPage = Math.max(0, Math.ceil(passes.length / pageSize) - 1);
    page = Math.min(page, lastPage);
    const firstRow = page * pageSize;
    const shown = paginated ? passes.slice(firstRow, firstRow + pageSize) : passes;
    previousPage.disabled = page === 0;
    nextPage.disabled = page >= lastPage;
    setText(pageLabel, passes.length ? `${firstRow + 1}–${firstRow + shown.length} of ${passes.length}` : "");
    const rowKey = shown.map((pass) => `${pass.id}:${inView(pass, now)}`).join("|");
    if (drawnForecast !== forecast || drawnRows !== rowKey) {
      drawnForecast = forecast;
      drawnRows = rowKey;
      list.replaceChildren(...shown.map((pass) => makeRow(pass, now)));
    }
    setSelection(passes.find((pass) => pass.id === selection?.id) || null);
  }

  async function getForecast(horizon) {
    if (loading || !siteKey) return;
    loading = true;
    error = "";
    const querySite = siteKey;
    if (horizon === mapPassHours) mapPassNextAttempt = performance.now() + mapPassRefreshMs;
    render();
    try {
      const forecast = await request(`/api/passes?hours=${horizon}`);
      if (siteKey === querySite) {
        forecasts.set(horizon, {...forecast, hours: Number(horizon), passes: Array.isArray(forecast?.passes) ? forecast.passes : []});
        if (horizon === hours.value) page = 0;
      }
    } catch (failure) {
      if (siteKey === querySite) {
        if (horizon === mapPassHours) mapPassNextAttempt = performance.now() + 60000;
        if (horizon === hours.value) error = failure.message || "GPS pass predictions could not be loaded.";
      }
    } finally {
      loading = false;
      render();
    }
  }

  function updateMapForecast() {
    if (visible && siteKey && automaticForecasts && performance.now() >= mapPassNextAttempt) {
      void getForecast(mapPassHours);
    }
  }

  load.addEventListener("click", () => void getForecast(hours.value));
  hours.addEventListener("change", () => {
    error = "";
    page = 0;
    setSelection(null);
    render();
  });
  previousPage.addEventListener("click", () => { page = Math.max(0, page - 1); render(); });
  nextPage.addEventListener("click", () => { page++; render(); });
  clearTrack.addEventListener("click", () => setSelection(null));
  container.addEventListener("gpscon-map-pagination", ({detail}) => {
    paginated = detail;
    page = 0;
    render();
  });
  if (typeof ResizeObserver === "function") {
    new ResizeObserver(([{contentRect}]) => {
      if (!paginated || contentRect.height <= 0) return;
      const rowHeight = parseFloat(getComputedStyle(list).getPropertyValue("--kiosk-pass-row-height")) || 52;
      const size = Math.max(1, Math.floor(contentRect.height / rowHeight));
      if (size === pageSize) return;
      page = Math.floor(page * pageSize / size);
      pageSize = size;
      render();
    }).observe(list);
  }

  render();
  return {
    update(snapshot) {
      automaticForecasts = snapshot?.network_time?.status !== "disabled";
      const position = snapshot?.latest?.position;
      const mask = snapshot?.latest?.elevation_mask ?? "";
      const mode = snapshot?.connection?.demo ? "demo" : "receiver";
      siteKey = Number.isFinite(position?.latitude) && Number.isFinite(position?.longitude)
        ? `${mode}:${position.latitude.toFixed(3)}:${position.longitude.toFixed(3)}:${mask}` : null;
      const siteChanged = siteKey && forecastSite !== siteKey;
      const modeChanged = forecastSite && !forecastSite.startsWith(`${mode}:`);
      if (forecastSite && (siteChanged || modeChanged)) {
        forecasts.clear();
        mapPassNextAttempt = 0;
        error = "";
        page = 0;
        setSelection(null);
        forecastSite = null;
      }
      if (siteKey) forecastSite = siteKey;
      render();
      updateMapForecast();
    },
    setVisible(value) {
      const wasVisible = visible;
      visible = Boolean(value);
      container.hidden = !visible;
      if (wasVisible !== visible && selection) onTrackChange(visible ? selection : null);
      if (visible) {
        render();
        updateMapForecast();
      }
    },
    nextOnMap() {
      if (!siteKey) return {message: "Next pass needs a receiver position."};
      const now = clock();
      const ordered = [...forecasts.values()].sort((a, b) => (b.generated_at ?? 0) - (a.generated_at ?? 0));
      for (const forecast of ordered) {
        const rise = upcomingMapPass(forecast, now);
        if (rise) return {rise};
      }
      if (!automaticForecasts && !forecasts.size && !loading) return {message: "Load a forecast to show the next pass."};
      if (loading) return {message: "Calculating next GPS pass…"};
      if (ordered.some(({status}) => status === "ready" || status === "cached")) return {message: "No upcoming pass in the forecast."};
      return {message: "Next GPS pass unavailable. Check Upcoming GPS Passes."};
    },
  };

  async function fetchPredictions(path) {
    const response = await fetch(path, {cache: "no-store"});
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || `Prediction request failed (HTTP ${response.status}).`);
    return payload;
  }
}
