const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const test = require("node:test");
const {runInNewContext} = require("node:vm");

const staticDirectory = join(__dirname, "..", "gpscon_pi", "static");
const source = ["plots.js", "ground-tracks.js", "passes.js"]
  .map((file) => readFileSync(join(staticDirectory, file), "utf8"))
  .join("\n");
const {
  estimateGroundPosition, drawGroundTrackSegment, drawGroundVisibility, drawGroundTracks, drawNextRise, upcomingMapPass,
} = runInNewContext(
  source + "\n({estimateGroundPosition, drawGroundTrackSegment, drawGroundVisibility, drawGroundTracks, drawNextRise, upcomingMapPass})",
);

test("the zenith projects to the WGS 84 receiver coordinates", () => {
  const position = {latitude: -44.3, longitude: -121.7, altitude_m: 357};
  const point = estimateGroundPosition(position, {azimuth: 136, elevation: 90});
  assert.ok(Math.abs(point.latitude - position.latitude) < 1e-6);
  assert.ok(Math.abs(point.longitude - position.longitude) < 1e-6);
  assert.equal(estimateGroundPosition(position, {azimuth: 136, elevation: -1}), null);
  assert.equal(estimateGroundPosition({latitude: null, longitude: 45}, {azimuth: 0, elevation: 90}), null);
});

test("equatorial horizon sightings meet the orbit at the expected longitude", () => {
  const position = {latitude: 0, longitude: 172};
  const longitudeOffset = Math.acos(6378137 / 26559710) * 180 / Math.PI;
  const east = estimateGroundPosition(position, {azimuth: 90, elevation: 0});
  const west = estimateGroundPosition(position, {azimuth: 270, elevation: 0});
  assert.ok(Math.abs(east.latitude) < 1e-9);
  assert.ok(Math.abs(west.latitude) < 1e-9);
  assert.ok(Math.abs(east.longitude - (172 + longitudeOffset - 360)) < 1e-9);
  assert.ok(Math.abs(west.longitude - (172 - longitudeOffset)) < 1e-9);
});

test("antimeridian crossings draw two edge pieces in either direction", () => {
  const western = {longitude: 175, latitude: 10};
  const eastern = {longitude: -175, latitude: 20};
  const context = canvasSpy();
  const identity = (value) => value;
  drawGroundTrackSegment(context, identity, identity, western, eastern);
  drawGroundTrackSegment(context, identity, identity, eastern, western);
  assert.deepEqual(context.lines, [
    [[175, 10], [180, 15]],
    [[-180, 15], [-175, 20]],
    [[-175, 20], [-180, 15]],
    [[180, 15], [175, 10]],
  ]);
});

test("horizon and elevation-mask outlines span the expected equatorial angles", () => {
  const context = canvasSpy();
  const identity = (value) => value;
  drawGroundVisibility(context, identity, identity, {latitude: 0, longitude: 0}, 10);
  const [horizon, mask] = context.strokes;
  assert.equal(context.strokes.length, 2);
  assert.deepEqual(horizon.dashes, [4, 4]);
  assert.deepEqual(mask.dashes, []);
  for (const [stroke, elevation] of [[horizon, 0], [mask, 10]]) {
    const angle = elevation * Math.PI / 180;
    const expected = (Math.acos(6378137 / 26559710 * Math.cos(angle)) - angle) * 180 / Math.PI;
    const endpoints = stroke.lines.flat();
    assert.ok(Math.abs(Math.max(...endpoints.map(([longitude]) => longitude)) - expected) < 1e-9);
    assert.deepEqual(endpoints[0], endpoints.at(-1));
  }
});

test("visibility outlines wrap at map edges without spanning the map", () => {
  const context = canvasSpy();
  const identity = (value) => value;
  drawGroundVisibility(context, identity, identity, {latitude: 37.4, longitude: -122.1}, 10);
  assert.equal(context.strokes.length, 2);
  for (const {lines} of context.strokes) {
    assert.ok(lines.flat().some(([longitude]) => longitude === -180));
    assert.ok(lines.flat().some(([longitude]) => longitude === 180));
    assert.ok(lines.every(([[x1], [x2]]) => Math.abs(x2 - x1) < 20));
  }
});

test("visibility shows a single horizon with a zero or missing mask and requires a site", () => {
  const identity = (value) => value;
  for (const elevationMask of [0, null]) {
    const context = canvasSpy();
    drawGroundVisibility(context, identity, identity, {latitude: 90, longitude: 0}, elevationMask);
    assert.equal(context.strokes.length, 1);
    assert.ok(context.lines.flat().every(([, latitude]) => Number.isFinite(latitude)));
  }
  const context = canvasSpy();
  drawGroundVisibility(context, identity, identity, {}, 10);
  assert.equal(context.strokes.length, 0);
});

test("history gaps and missing PRNs break paths while the current marker keeps its SS color", () => {
  const context = canvasSpy();
  const position = {latitude: 37, longitude: -122};
  const satellite = {prn: 7, azimuth: 35, elevation: 42, snr: 0, tracked: true};
  const following = {...satellite, elevation: 43};
  const history = [
    [0, [satellite]], [30, [following]], [60, []], [90, [satellite]],
    [900, [following]], [930, [satellite]],
  ];
  const identity = (value) => value;
  drawGroundTracks(context, identity, identity, position, [satellite], history);
  assert.equal(context.lines.length, 2);
  assert.deepEqual(context.labels, ["7"]);
  assert.deepEqual(context.borders, ["rgb(110, 170, 252)"]);
});

test("next acquisition stays at its projected position while the countdown clears the map edges", () => {
  const bounds = {left: 15, right: 315, top: 24, bottom: 174};
  const projectX = (longitude) => bounds.left + (longitude + 180) * 300 / 360;
  const projectY = (latitude) => bounds.top + (90 - latitude) * 150 / 180;
  for (const longitude of [-180, 180]) {
    for (const latitude of [-90, 90]) {
      const context = canvasSpy();
      drawNextRise(context, projectX, projectY, bounds, {prn: 7, countdown: "12m 08s", point: {latitude, longitude}});
      assert.deepEqual(context.arcs[0], [projectX(longitude), projectY(latitude), 6.5]);
      assert.deepEqual(context.labels, ["Next PRN 07 · 12m 08s"]);
      const [left, top, width, height] = context.badges[0];
      assert.ok(left >= bounds.left && left + width <= bounds.right);
      assert.ok(top >= bounds.top && top + height <= bounds.bottom);
    }
  }
});

test("next map forecast counts down to acquisition and advances to the following PRN", () => {
  const point = {at: 105.25, latitude: 15, longitude: -170, elevation: 10};
  const forecast = {status: "ready", elevation_mask: 10, generated_at: 90, hours: 6, passes: [
    {prn: 21, aos_at: 3900, track: [{at: 3900, latitude: 35, longitude: 50}]},
    {prn: 8, aos_at: 100},
    {prn: 3, aos_at: 105.25, track: [point]},
    {prn: 6, aos_at: null},
  ]};
  const next = upcomingMapPass(forecast, 100);
  assert.deepEqual([next.prn, next.countdown, next.elevationMask, next.point], [3, "0m 06s", 10, point]);
  const after = upcomingMapPass(forecast, 105.25);
  assert.equal(after.prn, 21);
  assert.equal(after.countdown, "1h 03m 15s");
  assert.equal(upcomingMapPass(forecast, 3900), null);
});

test("next map forecast handles missing acquisition coordinates and expires", () => {
  const forecast = {status: "cached", hours: 1, generated_at: 0, elevation_mask: 10, passes: [
    {prn: 7, aos_at: 3600, track: [{at: 3610, latitude: 15, longitude: -170}]},
  ]};
  const next = upcomingMapPass(forecast, 3595);
  assert.equal(next.point, null);
  assert.equal(next.cached, true);
  assert.equal(next.countdown, "0m 05s");
  assert.equal(upcomingMapPass(forecast, 3600), null);
  assert.equal(upcomingMapPass({...forecast, status: "unavailable"}, 3595), null);
});

test("next acquisition reduces the label on a narrow map and preserves the marker", () => {
  const context = canvasSpy();
  const bounds = {left: 15, right: 160, top: 25, bottom: 115};
  const forecast = {prn: 7, countdown: "12m 08s", point: {latitude: 0, longitude: 0}};
  drawNextRise(context, () => 80, () => 60, bounds, forecast);
  assert.deepEqual(context.labels, ["PRN 07 · 12m 08s"]);
  const tiny = canvasSpy();
  drawNextRise(tiny, () => 40, () => 60, {...bounds, right: 115}, forecast);
  assert.deepEqual(tiny.arcs[0], [40, 60, 6.5]);
  assert.deepEqual(tiny.badges, []);
});

function canvasSpy() {
  return {
    lines: [],
    labels: [],
    borders: [],
    strokes: [],
    arcs: [],
    badges: [],
    save() {},
    restore() {},
    beginPath() { this.start = null; this.lineIndex = this.lines.length; },
    moveTo(x, y) { this.start = [x, y]; },
    lineTo(x, y) { this.lines.push([this.start, [x, y]]); this.start = [x, y]; },
    stroke() {
      if (this.start === null) this.borders.push(this.strokeStyle);
      this.strokes.push({lines: this.lines.slice(this.lineIndex), dashes: this.dashes});
    },
    setLineDash(dashes) { this.dashes = Array.from(dashes); },
    fill() {},
    arc(x, y, radius) { this.arcs.push([x, y, radius]); },
    roundRect(x, y, width, height) { this.badges.push([x, y, width, height]); },
    measureText(text) { return {width: text.length * 7}; },
    fillText(label) { this.labels.push(label); },
  };
}
