"use strict";

function antennaHeatmapGeometry(width, height) {
  return {cx: width / 2, cy: height / 2, radius: Math.min(width, height) / 2 - 30};
}

function antennaHeatmapSector(context, payload, cell, cx, cy, radius) {
  const from = (cell.azimuth - 90) * Math.PI / 180;
  const to = from + payload.azimuth_step * Math.PI / 180;
  const outer = radius * (90 - cell.elevation) / 90;
  const inner = radius * Math.max(0, 90 - cell.elevation - payload.elevation_step) / 90;
  context.beginPath();
  context.arc(cx, cy, outer, from, to);
  if (inner) {
    context.arc(cx, cy, inner, to, from, true);
  } else {
    context.lineTo(cx, cy);
  }
  context.closePath();
}

function drawAntennaHeatmap(canvas, payload, selectedCell = null) {
  const plot = canvasContext(canvas);
  if (!plot) return;
  const {context, width, height} = plot;
  const {cx, cy, radius} = antennaHeatmapGeometry(width, height);
  if (radius < 20) return;

  circle(context, cx, cy, radius, plotInk.dark);
  for (const cell of payload?.cells ?? []) {
    antennaHeatmapSector(context, payload, cell, cx, cy, radius);
    context.fillStyle = skySignalColor(cell.median_ss);
    context.fill();
  }

  context.strokeStyle = plotInk.grid;
  for (const azimuth of [0, 45, 90, 135]) {
    const [x, y] = skyCoordinates({azimuth, elevation: 0}, cx, cy, radius);
    strokeLine(context, x, y, 2 * cx - x, 2 * cy - y);
  }
  for (const elevation of [0, 30, 60]) {
    circle(context, cx, cy, radius * (90 - elevation) / 90, null, elevation ? plotInk.grid : plotInk.strong);
  }

  if (payload && selectedCell) {
    context.save();
    antennaHeatmapSector(context, payload, selectedCell, cx, cy, radius);
    context.strokeStyle = plotInk.dark;
    context.lineWidth = 4;
    context.stroke();
    context.strokeStyle = "#f2f7f3";
    context.lineWidth = 1.5;
    context.stroke();
    context.restore();
  }

  context.fillStyle = plotInk.text;
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.fillText("N", cx, cy - radius - 18);
  context.fillText("E", cx + radius + 18, cy);
  context.fillText("S", cx, cy + radius + 17);
  context.fillText("W", cx - radius - 18, cy);

  context.save();
  context.textAlign = "left";
  context.textBaseline = "bottom";
  context.strokeStyle = plotInk.dark;
  context.lineWidth = 3;
  context.lineJoin = "round";
  for (const elevation of [0, 30, 60, 90]) {
    const y = cy - radius * (90 - elevation) / 90 - 2;
    const label = elevation + "°";
    context.strokeText(label, cx + 5, y);
    context.fillText(label, cx + 5, y);
  }
  context.restore();
}

function antennaHeatmapCell(payload, azimuth, elevation) {
  if (!payload || !Number.isFinite(azimuth) || !Number.isFinite(elevation)
      || azimuth < 0 || azimuth > 360 || elevation < 0 || elevation > 90) {
    return null;
  }
  const {azimuth_step: azimuthStep, elevation_step: elevationStep} = payload;
  const azimuthBin = Math.floor((azimuth % 360) / azimuthStep) * azimuthStep;
  const elevationBin = Math.min(Math.floor(elevation / elevationStep) * elevationStep, 90 - elevationStep);
  return payload.cells.find(({azimuth: a, elevation: e}) => a === azimuthBin && e === elevationBin)
    ?? {azimuth: azimuthBin, elevation: elevationBin, median_ss: null, count: 0};
}

function antennaHeatmapCellAt(canvas, payload, event) {
  const rect = canvas.getBoundingClientRect();
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  const {cx, cy, radius} = antennaHeatmapGeometry(width, height);
  if (!rect.width || !rect.height || radius < 20) return null;

  const dx = (event.clientX - rect.left) / rect.width * width - cx;
  const dy = (event.clientY - rect.top) / rect.height * height - cy;
  const distance = Math.hypot(dx, dy);
  if (distance > radius) return null;

  const azimuth = distance ? (Math.atan2(dx, -dy) * 180 / Math.PI + 360) % 360 : 0;
  const elevation = 90 * (1 - distance / radius);
  return antennaHeatmapCell(payload, azimuth, elevation);
}
