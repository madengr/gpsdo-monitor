"use strict";

const renderTimeScales = (() => {
  function signedSeconds(value) {
    return Number.isFinite(value) ? `${value > 0 ? "+" : ""}${value} s` : "—";
  }

  function zoneLabel(value) {
    if (!Number.isInteger(value)) return "—";
    const minutes = Math.abs(value) / 60;
    const hoursLabel = String(Math.floor(minutes / 60)).padStart(2, "0");
    const minutesLabel = String(minutes % 60).padStart(2, "0");
    return `${value < 0 ? "−" : "+"}${hoursLabel}:${minutesLabel}`;
  }

  function leapLabel(value) {
    if (value === 0) return "None Pending";
    if (value === 1 || value === -1) return `${signedSeconds(value)} Pending`;
    return "—";
  }

  return function render(snapshot, dashboardOffline = false) {
    const panel = $("time-scales-panel");
    if (!panel) return;
    if (!panel.firstElementChild) {
      panel.setAttribute("aria-labelledby", "time-scales-title");
      panel.innerHTML = `
        <div class="panel-heading"><h2 id="time-scales-title">Time Scales</h2><span class="pill" id="time-scales-source"></span></div>
        <dl class="mini-details time-scales-dates" id="time-scales-dates"></dl>
        <dl class="mini-details time-scales-values" id="time-scales-values"></dl>
        <p class="muted clock-note" id="time-scales-note"></p>
        <div class="timecode-readout" aria-labelledby="timecode-title">
          <div class="panel-heading"><h3 id="timecode-title">Receiver T2 Timecode</h3><span class="pill" id="timecode-status"></span></div>
          <code id="timecode-raw" class="timecode-frame" hidden></code>
          <dl class="mini-details time-scales-values" id="timecode-values" hidden></dl>
          <p class="muted clock-note" id="timecode-note"></p>
        </div>`;
    }

    const scales = snapshot?.time_scales;
    const adjusted = Boolean(scales?.rollover_weeks);
    const source = scales?.source === "receiver" ? (adjusted ? "Receiver · Rollover Adjusted" : "Receiver T2")
      : scales?.source === "internet" ? "Internet UTC" : "Waiting for UTC";
    const warning = dashboardOffline || adjusted || scales?.status === "expired";
    setTone("time-scales-source", dashboardOffline ? "Last Dashboard Sample" : source,
      warning ? "warn" : scales?.status === "ready" ? "good" : "");
    keyValues("time-scales-dates", [
      ["UTC", scales?.utc],
      ["GPS Time", scales?.gps],
      ["TAI", scales?.tai],
    ]);
    keyValues("time-scales-values", [
      ["GPS − UTC", signedSeconds(scales?.gps_utc_s)],
      ["TAI − UTC", signedSeconds(scales?.tai_utc_s)],
      ["MJD (UTC)", numeric(scales?.mjd_utc, 5)],
      ["Full GPS Week", Number.isInteger(scales?.gps_week) ? scales.gps_week : "—"],
      ["10-bit GPS Week", scales?.gps_week_10bit],
      ["GPS Time of Week", units(scales?.gps_tow_s, "s")],
    ]);
    const leapData = scales?.leap_table_expiry ? `IERS leap-second table expires ${scales.leap_table_expiry}.` : "";
    const correction = adjusted ? `Calendar shifted by ${scales.rollover_weeks > 0 ? "+" : ""}${scales.rollover_weeks} weeks.` : "";
    const anchor = scales?.source === "internet" ? "Computed from the NTP UTC estimate."
      : scales?.source === "receiver" ? "Computed for the 1 PPS edge tagged by the receiver sample." : "";
    const statusNote = scales?.note ?? (scales ? "" : "Waiting for receiver or Internet UTC samples.");
    setTone("time-scales-note", [anchor, correction, statusNote, leapData].filter(Boolean).join(" "),
      scales?.status === "expired" ? "warn" : "");

    const code = scales?.timecode;
    const frameStatus = code?.status;
    const frameLabels = {ready: "Valid", invalid: "Receiver Flagged Invalid", stale: "Last Receiver Sample", unavailable: "Unavailable"};
    const stale = frameStatus === "stale" || dashboardOffline && Boolean(code?.raw);
    setTone("timecode-status", stale ? "Last Receiver Sample" : frameLabels[frameStatus] ?? "Waiting for T2",
      stale || frameStatus === "unavailable" ? "warn" : frameStatus === "invalid" ? "bad" : frameStatus === "ready" ? "good" : "");
    $("timecode-raw").hidden = !code?.raw;
    $("timecode-values").hidden = !code?.raw;
    write("timecode-raw", code?.raw);
    keyValues("timecode-values", [
      ["Raw Pulse Calendar", code?.reported],
      ["Receiver Time Mode", typeof code?.utc_mode === "boolean" ? (code.utc_mode ? "UTC" : "GPS Time") : "—"],
      ["Time Zone Offset", zoneLabel(code?.zone_s)],
      ["Time Figure of Merit", code?.time_fom],
      ["Frequency Figure of Merit", code?.frequency_fom],
      ["Leap Second Flag", leapLabel(code?.leap_pending)],
      ["Service Requested", typeof code?.service_requested === "boolean" ? (code.service_requested ? "Yes" : "No") : "—"],
      ["Time Validity Flag", validity(code?.valid)],
    ]);
    setTone("timecode-note", code?.note ?? "Waiting for receiver timecode.", frameStatus === "unavailable" ? "warn" : "");
  };
})();
