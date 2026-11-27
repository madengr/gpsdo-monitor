"use strict";

const plotColors = ["#c9ef92", "#f7c080", "#98c5ee", "#cab7ff", "#80d8c0", "#ddd99b", "#ffa69c"];
const plotInk = {
  strong: "#5b7762",
  grid: "#31483a",
  zero: "#a7c5b2",
  text: "#a7b6aa",
  land: "#253c2d",
  coast: "#517158",
  active: "#c9ef92",
  inactive: "#a7b6aa",
  dark: "#111b14",
};
const chartTime = new Intl.DateTimeFormat("en-GB", {timeZone: "UTC", hour: "2-digit", minute: "2-digit", hourCycle: "h23"});
const chartTimeWithSeconds = new Intl.DateTimeFormat("en-GB", {timeZone: "UTC", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"});
const chartDay = new Intl.DateTimeFormat("en-GB", {timeZone: "UTC", day: "numeric", month: "short"});
const skySignalMaximum = 255;
const skySignalStops = [
  [0, [110, 170, 252]],
  [64, [102, 222, 177]],
  [128, [190, 233, 118]],
  [192, [255, 199, 102]],
  [skySignalMaximum, [249, 95, 93]],
];
const skySignalGradient = skySignalBarGradient(skySignalMaximum, "to right");

function isSkySignal(value) {
  return Number.isFinite(value) && value >= 0 && value <= skySignalMaximum;
}

function skyRgb(channels) {
  return `rgb(${channels.join(", ")})`;
}

function skySignalColor(value) {
  if (!isSkySignal(value)) return plotInk.inactive;
  const index = skySignalStops.findIndex(([level]) => value <= level);
  const [low, start] = skySignalStops[Math.max(0, index - 1)];
  const [high, end] = skySignalStops[index];
  const fraction = high === low ? 0 : (value - low) / (high - low);
  return skyRgb(start.map((channel, i) => Math.round(channel + fraction * (end[i] - channel))));
}

function skySignalBarGradient(value, direction = "to top") {
  if (!isSkySignal(value) || value === 0) return skySignalColor(value);
  const stops = skySignalStops
    .filter(([level]) => level < value)
    .map(([level, channels]) => `${skyRgb(channels)} ${level / value * 100}%`);
  stops.push(`${skySignalColor(value)} 100%`);
  return `linear-gradient(${direction}, ${stops.join(", ")})`;
}

function canvasContext(canvas) {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return null;
  const pixelRatio = Math.min(window.devicePixelRatio || 1, 3);
  const physicalWidth = Math.round(width * pixelRatio);
  const physicalHeight = Math.round(height * pixelRatio);
  if (canvas.width !== physicalWidth) canvas.width = physicalWidth;
  if (canvas.height !== physicalHeight) canvas.height = physicalHeight;
  const context = canvas.getContext("2d");
  context.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
  context.clearRect(0, 0, width, height);
  context.font = '12px "Cascadia Mono", "DejaVu Sans Mono", monospace';
  context.lineWidth = 1;
  return {context, width, height};
}

function strokeLine(context, x1, y1, x2, y2) {
  context.beginPath();
  context.moveTo(x1, y1);
  context.lineTo(x2, y2);
  context.stroke();
}

function circle(context, x, y, radius, fill, stroke) {
  context.beginPath();
  context.arc(x, y, radius, 0, 2 * Math.PI);
  if (fill) {
    context.fillStyle = fill;
    context.fill();
  }
  if (stroke) {
    context.strokeStyle = stroke;
    context.stroke();
  }
}

function plotWorld(canvas, land, position, satellites, history, predictedPass, elevationMask, nextRise) {
  const plot = canvasContext(canvas);
  if (!plot) return;
  const {context, width, height} = plot;
  const worldWidth = Math.min(width - 30, (height - 31) * 2);
  const worldHeight = worldWidth / 2;
  const left = (width - worldWidth) / 2;
  const top = (height - worldHeight) / 2;
  const x = (longitude) => left + (longitude + 180) / 360 * worldWidth;
  const y = (latitude) => top + (90 - latitude) / 180 * worldHeight;
  context.strokeStyle = plotInk.grid;
  for (let longitude = -180; longitude <= 180; longitude += 30) strokeLine(context, x(longitude), top, x(longitude), top + worldHeight);
  for (let latitude = -90; latitude <= 90; latitude += 30) strokeLine(context, left, y(latitude), left + worldWidth, y(latitude));
  if (land?.polygons) {
    context.fillStyle = plotInk.land;
    context.strokeStyle = plotInk.coast;
    for (const polygon of land.polygons) {
      context.beginPath();
      for (const ring of polygon) {
        for (const [index, [longitude, latitude]] of ring.entries()) {
          const method = index ? "lineTo" : "moveTo";
          context[method](x(longitude), y(latitude));
        }
        context.closePath();
      }
      context.fill("evenodd");
      context.stroke();
    }
  }

  if (!Number.isFinite(position.latitude) || !Number.isFinite(position.longitude)) return;
  drawGroundVisibility(context, x, y, position, elevationMask);
  drawGroundTracks(context, x, y, position, satellites, history);
  drawPredictedPass(context, predictedPass,
    ({latitude, longitude}) => Number.isFinite(latitude) && Number.isFinite(longitude) ? [x(longitude), y(latitude)] : null,
    (from, to, append) => drawGroundTrackSegment(context, x, y, from.point, to.point, append));
  const markerX = x(position.longitude);
  const markerY = y(position.latitude);
  circle(context, markerX, markerY, 11, "#c9ef9228", "#c9ef927a");
  circle(context, markerX, markerY, 4.5, plotInk.active);
  drawNextRise(context, x, y, {left, top, right: left + worldWidth, bottom: top + worldHeight}, nextRise);
}

function drawNextRise(context, projectX, projectY, map, forecast) {
  const {prn, countdown, point} = forecast ?? {};
  if (!Number.isInteger(prn) || typeof countdown !== "string" || !countdown
      || !Number.isFinite(point?.latitude) || Math.abs(point.latitude) > 90
      || !Number.isFinite(point?.longitude) || Math.abs(point.longitude) > 180) return;

  const x = projectX(point.longitude);
  const y = projectY(point.latitude);
  const color = "#ffd18a";
  const compactLabel = "PRN " + String(prn).padStart(2, "0") + " · " + countdown;
  const fullLabel = "Next " + compactLabel;
  const padding = 7;
  const margin = 4;
  const gap = 12;
  const labelHeight = 22;

  context.save();
  context.font = '600 11px "Cascadia Mono", "DejaVu Sans Mono", monospace';
  context.lineWidth = 1.25;
  const fullWidth = Math.ceil(context.measureText(fullLabel).width) + padding * 2;
  const showFull = fullWidth <= map.right - map.left - margin * 2;
  const label = showFull ? fullLabel : compactLabel;
  const labelWidth = showFull ? fullWidth : Math.ceil(context.measureText(compactLabel).width) + padding * 2;
  const minX = map.left + margin, maxX = map.right - margin - labelWidth;
  const minY = map.top + margin, maxY = map.bottom - margin - labelHeight;
  if (minX <= maxX && minY <= maxY) {
    let left = Math.max(minX, Math.min(x - labelWidth / 2, maxX));
    let preferredY = y - labelHeight / 2;
    if (x + gap <= maxX) left = x + gap;
    else if (x - gap - labelWidth >= minX) left = x - gap - labelWidth;
    else preferredY = y + gap <= maxY ? y + gap : y - gap - labelHeight;
    const top = Math.max(minY, Math.min(preferredY, maxY));
    const attachX = Math.max(left, Math.min(x, left + labelWidth));
    const attachY = Math.max(top, Math.min(y, top + labelHeight));
    context.strokeStyle = color;
    strokeLine(context, x, y, attachX, attachY);
    context.beginPath();
    context.roundRect(left, top, labelWidth, labelHeight, 4);
    context.fillStyle = plotInk.dark;
    context.fill();
    context.stroke();
    context.fillStyle = color;
    context.textAlign = "left";
    context.textBaseline = "middle";
    context.fillText(label, left + padding, top + labelHeight / 2);
  }
  context.lineWidth = 2;
  circle(context, x, y, 6.5, plotInk.dark, color);
  circle(context, x, y, 1.75, color);
  context.restore();
}

function skyCoordinates(satellite, centerX, centerY, radius) {
  if (!Number.isFinite(satellite.azimuth) || !Number.isFinite(satellite.elevation)) return null;
  if (satellite.elevation < 0 || satellite.elevation > 90) return null;
  const radians = satellite.azimuth * Math.PI / 180;
  const distance = (90 - satellite.elevation) / 90 * radius;
  return [centerX + Math.sin(radians) * distance, centerY - Math.cos(radians) * distance];
}

function drawTrails(context, history, cx, cy, radius) {
  const spacing = history.length > 1 ? (history.at(-1)[0] - history[0][0]) / (history.length - 1) : 0;
  const maximumGap = Math.max(180, spacing * 2.5);
  let previous = new Map();
  let previousTime = 0;
  context.save();
  context.lineWidth = 1.5;
  for (const [time, readings] of history) {
    const locations = new Map();
    for (const satellite of readings) {
      const point = skyCoordinates(satellite, cx, cy, radius);
      if (!point) continue;
      locations.set(satellite.prn, point);
      const last = previous.get(satellite.prn);
      const color = skySignalColor(satellite.snr ?? satellite.signal_strength);
      context.globalAlpha = satellite.tracked ? .56 : .36;
      if (last && time - previousTime <= maximumGap && Math.hypot(point[0] - last[0], point[1] - last[1]) < radius * .48) {
        context.strokeStyle = color;
        strokeLine(context, ...last, ...point);
      } else if (history.length > 1) {
        circle(context, ...point, 1.25, color);
      }
    }
    previous = locations;
    previousTime = time;
  }
  context.restore();
}

function plotSky(canvas, satellites, history, predictedPass) {
  const plot = canvasContext(canvas);
  if (!plot) return;
  const {context, width, height} = plot;
  const radius = Math.min(width, height) / 2 - 31;
  if (radius < 20) return;
  const cx = width / 2;
  const cy = height / 2;
  for (const elevation of [0, 30, 60]) {
    const ringRadius = radius * (90 - elevation) / 90;
    circle(context, cx, cy, ringRadius, null, elevation ? plotInk.grid : plotInk.strong);
    context.fillStyle = plotInk.text;
    context.textAlign = "left";
    context.textBaseline = "bottom";
    context.fillText(`${elevation}°`, cx + 5, cy - ringRadius - 2);
  }
  context.strokeStyle = plotInk.grid;
  strokeLine(context, cx - radius, cy, cx + radius, cy);
  strokeLine(context, cx, cy - radius, cx, cy + radius);
  context.fillStyle = plotInk.text;
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.fillText("N", cx, cy - radius - 18);
  context.fillText("S", cx, cy + radius + 16);
  context.fillText("E", cx + radius + 17, cy);
  context.fillText("W", cx - radius - 17, cy);
  drawTrails(context, history, cx, cy, radius);
  drawPredictedPass(context, predictedPass, (point) => skyCoordinates(point, cx, cy, radius));
  context.save();
  context.lineWidth = 2;
  context.font = '600 12px "Cascadia Mono", "DejaVu Sans Mono", monospace';
  for (const satellite of satellites) {
    const point = skyCoordinates(satellite, cx, cy, radius);
    if (!point) continue;
    const [x, y] = point;
    const color = skySignalColor(satellite.snr ?? satellite.signal_strength);
    context.setLineDash(satellite.tracked ? [] : [3, 3]);
    circle(context, x, y, 11, plotInk.dark, color);
    context.fillStyle = "#e8f0ea";
    context.fillText(String(satellite.prn), x, y + 1);
  }
  context.restore();
}

function strokeTrackPath(context, points, connect) {
  context.beginPath();
  let endX, endY;
  function append(path, x1, y1, x2, y2) {
    if (x1 !== endX || y1 !== endY) path.moveTo(x1, y1);
    path.lineTo(x2, y2);
    endX = x2;
    endY = y2;
  }
  for (let index = 1; index < points.length; index += 1) {
    const from = points[index - 1], to = points[index];
    if (!from || !to) {
      endX = endY = undefined;
      continue;
    }
    connect(from, to, append);
  }
  context.stroke();
}

function drawPredictedPass(context, pass, project, segment) {
  if (!pass?.track?.length) return;
  const color = "#cab7ff";
  const points = pass.track.map((point) => {
    const xy = project(point);
    return xy ? {point, xy} : null;
  });
  const valid = points.filter(Boolean);
  if (!valid.length) return;
  context.save();
  context.lineWidth = 2;
  context.strokeStyle = color;
  context.setLineDash([6, 5]);
  strokeTrackPath(context, points, segment ?? ((from, to, append) => append(context, ...from.xy, ...to.xy)));
  context.setLineDash([]);
  const peak = valid.reduce((best, candidate) => (
    Math.abs(candidate.point.at - pass.peak_at) < Math.abs(best.point.at - pass.peak_at) ? candidate : best
  ));
  const [x, y] = peak.xy;
  circle(context, x, y, 4, plotInk.dark, color);
  context.font = '600 11px "Cascadia Mono", "DejaVu Sans Mono", monospace';
  context.textAlign = "left";
  context.textBaseline = "bottom";
  context.lineWidth = 3;
  context.strokeStyle = plotInk.dark;
  context.strokeText(`PRN ${pass.prn}`, x + 6, y - 4);
  context.fillStyle = color;
  context.fillText(`PRN ${pass.prn}`, x + 6, y - 4);
  context.restore();
}

function scaleDomain(points, centerOnZero = false) {
  if (!points.length) return centerOnZero ? [-2, 2] : [0, 1];
  const values = points.map(([, value]) => value);
  const minimum = Math.min(...values);
  const maximum = Math.max(...values);
  const padding = maximum > minimum ? (maximum - minimum) * .08 : Math.abs(maximum) * .02 || 1;
  if (centerOnZero) {
    const extent = Math.max(Math.abs(minimum - padding), Math.abs(maximum + padding));
    const limit = Math.ceil(extent / 2) * 2;
    return [-limit, limit];
  }
  return [minimum - padding, maximum + padding];
}

function formatTick(value) {
  if (Math.abs(value) >= 100000 || (value !== 0 && Math.abs(value) < .001)) return value.toExponential(1);
  return String(Number(value.toPrecision(4)));
}

function formatEfcTicks(ticks) {
  const distinctTicks = new Set(ticks).size;
  let labels;
  for (let places = 3; places <= 20; places++) {
    labels = ticks.map((tick) => {
      const label = tick.toFixed(places);
      return label.startsWith("-") && Number(label) === 0 ? label.slice(1) : label;
    });
    if (new Set(labels).size === distinctTicks) break;
  }
  return labels;
}

function plotHistory(canvas, series, hours, phaseLimit, range, {
  recovery, outageOnly, sharedScale, valueDomain, expectedGap, compact = false, centerOnZero = false,
} = {}) {
  const plot = canvasContext(canvas);
  if (!plot) return;
  const {context, width, height} = plot;
  const right = width - (compact ? 12 : 18);
  const top = compact ? 11 : 17;
  const bottom = height - (compact ? 26 : 32);
  if (bottom <= top) return;
  const end = range?.end ?? Date.now() / 1000;
  const start = range?.start ?? end - hours * 3600;
  const spanSeconds = end - start;
  const commonDomain = valueDomain ?? (sharedScale ? scaleDomain(series.flatMap(({points}) => points), centerOnZero) : null);
  const domain = new Map(series.map(({key, points}) => [key, commonDomain ?? scaleDomain(points, centerOnZero)]));
  const tiDomain = phaseLimit ? [-phaseLimit, phaseLimit] : domain.get("phase_ns");
  if (tiDomain) {
    domain.set("phase_ns", tiDomain);
    domain.set("phase_filtered", tiDomain);
  }
  const primary = series.find(({points}) => points.length) || series[0];
  const [minimum, maximum] = domain.get(primary?.key) ?? valueDomain ?? [0, 1];
  const zeroCentered = centerOnZero && minimum < 0 && maximum === -minimum;
  let horizontalLines = compact ? Math.max(1, Math.min(3, Math.floor((bottom - top) / 14))) : 5;
  if (zeroCentered) horizontalLines = bottom - top >= 56 ? 4 : 2;
  const tickSpacing = (maximum - minimum) / horizontalLines;
  const decimalPlaces = compact ? Math.min(8, Math.max(0, Math.ceil(-Math.log10(tickSpacing)))) : 0;
  const efcAxis = !compact && primary?.key === "efc_percent";
  const ticks = primary?.points.length || valueDomain
    ? Array.from({length: horizontalLines + 1}, (_, line) => maximum - line * tickSpacing) : [];
  const labels = efcAxis ? formatEfcTicks(ticks) : ticks.map((tick, line) => {
    if (zeroCentered && line === horizontalLines / 2) return "0";
    return compact ? tick.toFixed(decimalPlaces) : formatTick(tick);
  });
  const defaultLeft = compact ? 30 : width < 410 ? 55 : 71;
  const left = compact || efcAxis
    ? Math.ceil(Math.max(defaultLeft, ...labels.map((label) => context.measureText(label).width + 13))) : defaultLeft;
  if (right <= left) return;
  const x = (time) => left + (time - start) / spanSeconds * (right - left);
  drawRecoveryBands(context, x, top, bottom, {start, end}, recovery, outageOnly);
  context.textAlign = "right";
  context.textBaseline = "middle";
  for (let line = 0; line <= horizontalLines; line += 1) {
    const fraction = line / horizontalLines;
    const gridY = top + fraction * (bottom - top);
    const zeroLine = zeroCentered && line === horizontalLines / 2;
    context.strokeStyle = zeroLine ? plotInk.zero : plotInk.grid;
    context.lineWidth = zeroLine ? 2 : 1;
    strokeLine(context, left, gridY, right, gridY);
    if (labels.length) {
      context.fillStyle = zeroLine ? plotInk.zero : plotInk.text;
      context.fillText(labels[line], left - 8, gridY);
    }
  }
  const verticalLines = Math.max(2, Math.min(9, Math.floor((right - left) / 105)));
  const timeFormat = hours > 24 ? chartDay : hours < 0.25 ? chartTimeWithSeconds : chartTime;
  context.textAlign = "center";
  context.textBaseline = "top";
  for (let line = 0; line <= verticalLines; line += 1) {
    const fraction = line / verticalLines;
    const gridX = left + fraction * (right - left);
    context.strokeStyle = plotInk.grid;
    strokeLine(context, gridX, top, gridX, bottom);
    context.fillStyle = plotInk.text;
    const date = new Date((start + fraction * spanSeconds) * 1000);
    const label = timeFormat.format(date);
    const labelHalfWidth = context.measureText(label).width / 2;
    context.fillText(label, Math.min(width - labelHalfWidth - 4, gridX), bottom + 8);
  }
  context.save();
  context.beginPath();
  context.rect(left, top, right - left, bottom - top);
  context.clip();
  drawRecoveryMarkers(context, x, top, bottom, recovery, outageOnly);
  for (const {key, points, color} of series) {
    if (!points.length) continue;
    const [low, high] = domain.get(key);
    const y = (value) => bottom - (value - low) / (high - low) * (bottom - top);
    const averageGap = points.length > 1 ? (points.at(-1)[0] - points[0][0]) / (points.length - 1) : 0;
    const gap = expectedGap ? Math.max(2.5 * expectedGap, 2 * spanSeconds / 360) : Math.max(90, 5 * averageGap);
    context.lineWidth = key === "phase_filtered" ? 1.5 : 2;
    context.strokeStyle = color;
    context.lineJoin = "round";
    context.setLineDash(key === "phase_filtered" ? [4, 3] : []);
    context.beginPath();
    let previousTime = 0;
    for (const [time, value, breakBefore] of points) {
      if (breakBefore || time - previousTime > gap) context.moveTo(x(time), y(value));
      else context.lineTo(x(time), y(value));
      previousTime = time;
    }
    context.stroke();
    const [lastTime, lastValue] = points.at(-1);
    circle(context, x(lastTime), y(lastValue), 3.5, color);
  }
  context.restore();
}
