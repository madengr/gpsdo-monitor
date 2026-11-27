"use strict";

const kioskGraphMedia = matchMedia("(min-width: 1100px) and (min-height: 850px)");
const kioskGraphState = {
  view: "plot",
  eventPage: 0,
  eventPages: [],
  eventLayout: null,
  eventFilter: "",
  snapshotPage: 0,
  snapshotPages: [],
  snapshotText: "",
  snapshotLayout: "",
};

function kioskGraphNode(id) {
  return document.getElementById(id);
}

function selectKioskGraphsView(view, options) {
  if (view !== "graphs") return;
  kioskGraphState.view = options.get("events") === "outage" ? "recovery" : "plot";
  kioskGraphState.eventPage = 0;
  kioskGraphState.eventLayout = null;
}

function renderKioskGraphs() {
  const graph = kioskGraphNode("graphs");
  const rows = kioskGraphNode("recovery-rows");
  if (!kioskGraphMedia.matches) {
    if (!graph.dataset.kioskGraphs) return;
    delete graph.dataset.kioskGraphs;
    kioskGraphState.eventLayout = null;
    for (const row of rows.rows) row.hidden = false;
    const dialog = kioskGraphNode("kiosk-recovery-snapshot");
    if (dialog.open) dialog.close();
    return;
  }

  const recoveryAvailable = !kioskGraphNode("recovery-panel").hidden;
  const view = recoveryAvailable ? kioskGraphState.view : "plot";
  graph.dataset.kioskGraphs = view;
  const nav = kioskGraphNode("kiosk-graphs-nav");
  nav.hidden = !recoveryAvailable;
  for (const button of nav.querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.graphView === view));
  }
  if (view === "recovery" && !graph.hidden) measureKioskRecoveryPages();
}

function measureKioskRecoveryPages() {
  const table = kioskGraphNode("kiosk-recovery-table");
  if (!table.clientHeight) return;
  const body = kioskGraphNode("recovery-rows");
  const filter = kioskGraphNode("recovery-filter").value;
  const range = kioskGraphNode("graph-periods").querySelector('[aria-pressed="true"]')?.dataset.hours ?? "";
  const selection = range + ":" + filter;
  if (kioskGraphState.eventFilter !== selection) {
    kioskGraphState.eventPage = 0;
    kioskGraphState.eventFilter = selection;
  }

  const pager = kioskGraphNode("kiosk-recovery-pager");
  const layout = [body.dataset.signature, table.clientWidth, table.clientHeight];
  if (layout.every((value, index) => value === kioskGraphState.eventLayout?.[index])) return;

  const rows = [...body.rows];
  pager.hidden = true;
  for (const row of rows) row.hidden = false;
  const heights = rows.map((row) => row.getBoundingClientRect().height);
  const headingHeight = table.querySelector("thead").getBoundingClientRect().height;
  const completeHeight = heights.reduce((total, height) => total + height, headingHeight + 1);
  pager.hidden = completeHeight <= table.clientHeight;

  const available = table.clientHeight - headingHeight - 1;
  const pages = [];
  let first = 0;
  let used = 0;
  for (const [index, height] of heights.entries()) {
    if (index > first && used + height > available) {
      pages.push([first, index]);
      first = index;
      used = 0;
    }
    used += height;
  }
  pages.push([first, rows.length]);
  kioskGraphState.eventPages = pages;
  kioskGraphState.eventPage = Math.min(kioskGraphState.eventPage, pages.length - 1);
  showKioskRecoveryPage();
  kioskGraphState.eventLayout = [body.dataset.signature, table.clientWidth, table.clientHeight];
}

function showKioskRecoveryPage() {
  const {eventPage, eventPages} = kioskGraphState;
  const page = eventPages[eventPage];
  if (!page) return;
  const body = kioskGraphNode("recovery-rows");
  const [first, last] = page;
  for (const [index, row] of [...body.rows].entries()) row.hidden = index < first || index >= last;

  kioskGraphNode("kiosk-recovery-pager").hidden = eventPages.length <= 1;
  kioskGraphNode("kiosk-recovery-newer").disabled = eventPage === 0;
  kioskGraphNode("kiosk-recovery-older").disabled = eventPage === eventPages.length - 1;
  const label = kioskGraphNode("kiosk-recovery-page");
  const text = "Page " + (eventPage + 1) + " of " + eventPages.length;
  if (label.textContent !== text) label.textContent = text;
}

function showKioskRecoverySnapshot(summary) {
  const dialog = kioskGraphNode("kiosk-recovery-snapshot");
  kioskGraphNode("kiosk-recovery-snapshot-title").textContent = summary.textContent;
  kioskGraphState.snapshotText = [...summary.parentElement.querySelectorAll("pre")]
    .map(({textContent}) => textContent).join("\n\n");
  kioskGraphState.snapshotLayout = "";
  kioskGraphState.snapshotPage = 0;
  dialog.showModal();
  measureKioskSnapshotPages();
}

function measureKioskSnapshotPages() {
  const pre = kioskGraphNode("kiosk-recovery-snapshot-text");
  if (!pre.clientHeight || !pre.clientWidth) return;
  const css = getComputedStyle(pre);
  const width = pre.clientWidth - parseFloat(css.paddingLeft) - parseFloat(css.paddingRight);
  const height = pre.clientHeight - parseFloat(css.paddingTop) - parseFloat(css.paddingBottom);
  const measure = document.createElement("canvas").getContext("2d");
  measure.font = css.fontSize + " " + css.fontFamily;
  const columns = Math.max(1, Math.floor(width / measure.measureText("0").width));
  const rows = Math.max(1, Math.floor(height / parseFloat(css.lineHeight)));
  const layout = columns + "x" + rows;
  if (layout === kioskGraphState.snapshotLayout) return;

  const lines = [];
  for (const line of kioskGraphState.snapshotText.split(/\r\n?|\n/)) {
    const characters = [];
    for (const character of line) {
      if (character === "\t") {
        const tabWidth = 4 - characters.length % 4;
        for (let index = 0; index < tabWidth; index++) characters.push(" ");
      } else {
        characters.push(character);
      }
    }
    if (!characters.length) lines.push("");
    for (let start = 0; start < characters.length; start += columns) {
      lines.push(characters.slice(start, start + columns).join(""));
    }
  }
  const pages = [];
  for (let start = 0; start < lines.length; start += rows) pages.push(lines.slice(start, start + rows).join("\n"));
  kioskGraphState.snapshotLayout = layout;
  kioskGraphState.snapshotPages = pages;
  kioskGraphState.snapshotPage = Math.min(kioskGraphState.snapshotPage, pages.length - 1);
  showKioskSnapshotPage();
}

function showKioskSnapshotPage() {
  const {snapshotPage, snapshotPages} = kioskGraphState;
  kioskGraphNode("kiosk-recovery-snapshot-text").textContent = snapshotPages[snapshotPage];
  kioskGraphNode("kiosk-snapshot-page").textContent = "Page " + (snapshotPage + 1) + " of " + snapshotPages.length;
  kioskGraphNode("kiosk-snapshot-previous").disabled = snapshotPage === 0;
  kioskGraphNode("kiosk-snapshot-next").disabled = snapshotPage === snapshotPages.length - 1;
}

function wireKioskGraphs(renderGraphs) {
  kioskGraphNode("kiosk-graphs-nav").addEventListener("click", (event) => {
    const view = event.target.closest("[data-graph-view]")?.dataset.graphView;
    if (view) {
      kioskGraphState.view = view;
      renderGraphs();
    }
  });
  kioskGraphNode("kiosk-recovery-newer").addEventListener("click", () => {
    kioskGraphState.eventPage--;
    showKioskRecoveryPage();
  });
  kioskGraphNode("kiosk-recovery-older").addEventListener("click", () => {
    kioskGraphState.eventPage++;
    showKioskRecoveryPage();
  });
  kioskGraphNode("recovery-rows").addEventListener("click", (event) => {
    const summary = event.target.closest("summary");
    if (kioskGraphMedia.matches && summary) {
      event.preventDefault();
      showKioskRecoverySnapshot(summary);
    }
  });
  kioskGraphNode("kiosk-snapshot-previous").addEventListener("click", () => {
    kioskGraphState.snapshotPage--;
    showKioskSnapshotPage();
  });
  kioskGraphNode("kiosk-snapshot-next").addEventListener("click", () => {
    kioskGraphState.snapshotPage++;
    showKioskSnapshotPage();
  });
  kioskGraphMedia.addEventListener("change", () => {
    if (kioskGraphNode("graphs").hidden) renderKioskGraphs();
    else renderGraphs();
  });
  const snapshotBody = kioskGraphNode("kiosk-recovery-snapshot-text");
  new ResizeObserver(measureKioskSnapshotPages).observe(snapshotBody);
}
