"use strict";

const gpsReferenceOrbitRadius = 26559710; // IS-GPS-200N, Table 30-II
const wgs84EquatorialRadius = 6378137;
const wgs84Flattening = 1 / 298.257223563;
const wgs84PolarRadius = wgs84EquatorialRadius * (1 - wgs84Flattening);
const wgs84EccentricitySquared = wgs84Flattening * (2 - wgs84Flattening);
const wgs84SecondEccentricitySquared = wgs84EccentricitySquared / (1 - wgs84EccentricitySquared);
const groundTrackRadians = Math.PI / 180;

function groundTrackSite(position) {
  const {latitude, longitude, altitude_m: altitude} = position ?? {};
  if (!Number.isFinite(latitude) || Math.abs(latitude) > 90
      || !Number.isFinite(longitude) || Math.abs(longitude) > 180) return null;

  const height = Number.isFinite(altitude) ? altitude : 0;
  const sinLatitude = Math.sin(latitude * groundTrackRadians);
  const cosLatitude = Math.cos(latitude * groundTrackRadians);
  const normalRadius = wgs84EquatorialRadius / Math.sqrt(1 - wgs84EccentricitySquared * sinLatitude ** 2);
  // Work in a frame rotated about Earth's axis to put the site on longitude zero.
  const x = (normalRadius + height) * cosLatitude;
  const z = (normalRadius * (1 - wgs84EccentricitySquared) + height) * sinLatitude;
  const radiusSquared = x ** 2 + z ** 2;
  if (radiusSquared >= gpsReferenceOrbitRadius ** 2) return null;

  return {x, z, sinLatitude, cosLatitude, longitude, radiusSquared};
}

function groundPositionFromSite(site, satellite) {
  const {azimuth, elevation} = satellite ?? {};
  if (!Number.isFinite(azimuth) || azimuth < 0 || azimuth > 360
      || !Number.isFinite(elevation) || elevation < 0 || elevation > 90) return null;

  const horizontal = elevation === 90 ? 0 : Math.cos(elevation * groundTrackRadians);
  const up = Math.sin(elevation * groundTrackRadians);
  const north = horizontal * Math.cos(azimuth * groundTrackRadians);
  const east = horizontal * Math.sin(azimuth * groundTrackRadians);
  const rayX = up * site.cosLatitude - north * site.sinLatitude;
  const rayZ = up * site.sinLatitude + north * site.cosLatitude;
  const dot = site.x * rayX + site.z * rayZ;
  const distance = Math.sqrt(dot ** 2 + gpsReferenceOrbitRadius ** 2 - site.radiusSquared) - dot;
  const x = site.x + distance * rayX;
  const y = distance * east;
  const z = site.z + distance * rayZ;

  // Convert the intersection to a WGS 84 ground point along the ellipsoid normal.
  const equatorialDistance = Math.hypot(x, y);
  const reducedLatitude = Math.atan2(z, equatorialDistance * (1 - wgs84Flattening));
  const latitude = Math.atan2(
    z + wgs84SecondEccentricitySquared * wgs84PolarRadius * Math.sin(reducedLatitude) ** 3,
    equatorialDistance - wgs84EccentricitySquared * wgs84EquatorialRadius * Math.cos(reducedLatitude) ** 3,
  ) / groundTrackRadians;
  const longitude = site.longitude + Math.atan2(y, x) / groundTrackRadians;
  return {latitude, longitude: (longitude + 540) % 360 - 180};
}

function estimateGroundPosition(position, satellite) {
  const site = groundTrackSite(position);
  return site ? groundPositionFromSite(site, satellite) : null;
}

function drawGroundTrackSegment(context, projectX, projectY, from, to, segment = strokeLine) {
  const deltaLongitude = to.longitude - from.longitude;
  if (Math.abs(deltaLongitude) <= 180) {
    segment(context, projectX(from.longitude), projectY(from.latitude), projectX(to.longitude), projectY(to.latitude));
    return;
  }

  const edge = deltaLongitude > 0 ? -180 : 180;
  const unwrapped = to.longitude + edge * 2;
  if (unwrapped === from.longitude) {
    for (const longitude of [-180, 180]) {
      segment(context, projectX(longitude), projectY(from.latitude), projectX(longitude), projectY(to.latitude));
    }
    return;
  }
  const fraction = (edge - from.longitude) / (unwrapped - from.longitude);
  const edgeY = projectY(from.latitude + fraction * (to.latitude - from.latitude));
  segment(context, projectX(from.longitude), projectY(from.latitude), projectX(edge), edgeY);
  segment(context, projectX(-edge), edgeY, projectX(to.longitude), projectY(to.latitude));
}

function drawGroundVisibility(context, projectX, projectY, position, elevationMask) {
  const site = groundTrackSite(position);
  if (!site) return;
  const boundaries = [{elevation: 0, color: "#9db3b3", dash: [4, 4], width: 1.5}];
  if (Number.isFinite(elevationMask) && elevationMask > 0 && elevationMask < 90) {
    boundaries.push({elevation: elevationMask, color: "#f7c080", dash: [], width: 1.75});
  }
  context.save();
  for (const {elevation, color, dash, width} of boundaries) {
    const points = Array.from({length: 180}, (_, index) =>
      groundPositionFromSite(site, {azimuth: index * 2, elevation})
    );
    points.push(points[0]);
    context.strokeStyle = color;
    context.lineWidth = width;
    context.setLineDash(dash);
    strokeTrackPath(context, points, (from, to, append) =>
      drawGroundTrackSegment(context, projectX, projectY, from, to, append)
    );
  }
  if (elevationMask === 90) {
    context.setLineDash([]);
    circle(context, projectX(position.longitude), projectY(position.latitude), 13, null, "#f7c080");
  }
  context.restore();
}

function groundTrackMaximumGap(history) {
  const gaps = [];
  for (let index = 1; index < history.length; index++) {
    const gap = history[index][0] - history[index - 1][0];
    if (Number.isFinite(gap) && gap > 0) gaps.push(gap);
  }
  if (gaps.length < 2) return 180;
  gaps.sort((a, b) => a - b);
  const cadence = gaps[Math.floor((gaps.length - 1) / 2)];
  // Long-range history is thinned. Cap even those segments well below an orbital pass.
  return Math.min(90 * 60, Math.max(180, cadence * 2));
}

function drawGroundTracks(context, projectX, projectY, position, satellites = [], skyHistory = []) {
  const site = groundTrackSite(position);
  if (!site) return;

  const maximumGap = groundTrackMaximumGap(skyHistory);
  let previous = new Map();
  let previousTime = null;
  context.save();
  context.lineWidth = 1.5;
  context.lineCap = "round";
  for (const [time, readings] of skyHistory) {
    const points = new Map();
    const elapsed = time - previousTime;
    for (const satellite of readings) {
      const point = groundPositionFromSite(site, satellite);
      if (!point) continue;
      const {latitude, longitude} = point;
      const color = skySignalColor(satellite.snr ?? satellite.signal_strength);
      const last = previous.get(satellite.prn);
      points.set(satellite.prn, point);
      context.globalAlpha = satellite.tracked ? .58 : .38;
      if (last && elapsed > 0 && elapsed <= maximumGap) {
        context.strokeStyle = color;
        drawGroundTrackSegment(context, projectX, projectY, last, point);
      } else {
        circle(context, projectX(longitude), projectY(latitude), 1.25, color);
      }
    }
    previous = points;
    previousTime = time;
  }
  context.restore();

  context.save();
  context.font = '600 10px "Cascadia Mono", "DejaVu Sans Mono", monospace';
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.lineWidth = 1.5;
  for (const satellite of satellites) {
    const point = groundPositionFromSite(site, satellite);
    if (!point) continue;
    const x = projectX(point.longitude);
    const y = projectY(point.latitude);
    const color = skySignalColor(satellite.snr ?? satellite.signal_strength);
    context.setLineDash(satellite.tracked ? [] : [2, 2]);
    circle(context, x, y, 8.5, plotInk.dark, color);
    context.setLineDash([]);
    context.fillStyle = "#e8f0ea";
    context.fillText(String(satellite.prn), x, y + .5);
  }
  context.restore();
}
