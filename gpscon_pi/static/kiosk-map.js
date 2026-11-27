"use strict";

document.addEventListener("DOMContentLoaded", () => {
  const map = document.getElementById("map");
  const passPanel = document.getElementById("passes-panel");
  const satelliteRows = document.getElementById("satellite-rows");
  const satelliteTable = satelliteRows.closest("table");
  const tableArea = satelliteTable.closest(".table-wrap");
  const pages = document.getElementById("kiosk-satellite-pages");
  const previous = document.getElementById("kiosk-satellite-previous");
  const next = document.getElementById("kiosk-satellite-next");
  const pageLabel = document.getElementById("kiosk-satellite-page");
  const viewport = window.matchMedia("(min-width: 1100px) and (min-height: 850px)");
  let satellitePage = 0;

  function renderSatellites() {
    const rows = [...satelliteRows.rows];
    if (!viewport.matches) {
      rows.forEach((row) => { row.hidden = false; });
      pages.hidden = true;
      return;
    }
    if (map.hidden) return;
    pages.hidden = rows.length < 2;
    const rowHeight = parseFloat(getComputedStyle(satelliteTable).getPropertyValue("--kiosk-satellite-row-height")) || 32;
    const height = tableArea.clientHeight - satelliteTable.tHead.offsetHeight;
    const perPage = Math.max(1, Math.floor(height / rowHeight));
    const lastPage = Math.max(0, Math.ceil(rows.length / perPage) - 1);
    satellitePage = Math.min(satellitePage, lastPage);
    const firstRow = satellitePage * perPage;
    const lastRow = Math.min(firstRow + perPage, rows.length);
    rows.forEach((row, index) => { row.hidden = index < firstRow || index >= lastRow; });
    previous.disabled = satellitePage === 0;
    next.disabled = satellitePage >= lastPage;
    const label = `${firstRow + 1}–${lastRow} of ${rows.length}`;
    if (pageLabel.textContent !== label) pageLabel.textContent = label;
  }

  previous.addEventListener("click", () => { satellitePage = Math.max(0, satellitePage - 1); renderSatellites(); });
  next.addEventListener("click", () => { satellitePage++; renderSatellites(); });
  new MutationObserver(renderSatellites).observe(satelliteRows, {childList: true});
  new ResizeObserver(renderSatellites).observe(tableArea);
  function setPaginationMode() {
    const enabled = viewport.matches;
    map.toggleAttribute("data-kiosk-map", enabled);
    renderSatellites();
    passPanel.dispatchEvent(new CustomEvent("gpscon-map-pagination", {detail: enabled}));
    // Existing plots recalculate canvas geometry when the layout changes.
    requestAnimationFrame(() => window.dispatchEvent(new Event("resize")));
  }
  viewport.addEventListener("change", setPaginationMode);
  setPaginationMode();
});
