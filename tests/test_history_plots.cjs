const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const test = require("node:test");
const {runInNewContext} = require("node:vm");

const staticDirectory = join(__dirname, "..", "gpscon_pi", "static");
const source = ["plots.js", "history-panels.js"]
  .map((file) => readFileSync(join(staticDirectory, file), "utf8"))
  .join("\n");
const plotHistory = runInNewContext(`${source}\nplotHistory`, {window: {devicePixelRatio: 1}});

function yAxisLabels(key, values) {
  const labels = [];
  const noop = () => {};
  const context = {
    setTransform: noop, clearRect: noop, beginPath: noop, moveTo: noop, lineTo: noop, stroke: noop,
    save: noop, rect: noop, clip: noop, setLineDash: noop, arc: noop, fill: noop, restore: noop,
    measureText: (label) => ({width: label.length * 7}),
    fillText(label) {
      if (this.textAlign === "right") labels.push(label);
    },
  };
  const canvas = {clientWidth: 960, clientHeight: 480, getContext: () => context};
  const start = 1700000000;
  const points = values.map((value, index) => [start + 60 * (index + 1), value]);
  plotHistory(canvas, [{key, points, color: "#c9ef92"}], 1, null, {start, end: start + 3600});
  return labels;
}

test("Relative EFC graticule keeps three decimal places including trailing zeros", () => {
  const labels = yAxisLabels("efc_percent", [24.1305, 24.1365]);
  assert.deepEqual(labels, ["24.137", "24.136", "24.134", "24.133", "24.131", "24.130"]);
});

test("a narrow Relative EFC range uses consistent extra digits for distinct ticks", () => {
  const labels = yAxisLabels("efc_percent", [24.13006, 24.13026]);
  assert.equal(labels.length, 6);
  assert.equal(new Set(labels).size, labels.length);
  assert.ok(labels.every((label) => /^24\.\d{5}$/.test(label)), labels.join(", "));
});

test("other plotted measurements keep their existing axis precision", () => {
  const labels = yAxisLabels("phase_ns", [0, 10]);
  assert.deepEqual(labels, ["10.8", "8.48", "6.16", "3.84", "1.52", "-0.8"]);
});
