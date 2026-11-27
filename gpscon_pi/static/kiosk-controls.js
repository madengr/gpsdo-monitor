"use strict";

const renderKioskControls = (() => {
  const byId = (id) => document.getElementById(id);
  let update;

  function logLines(parts, columns) {
    return parts.flatMap(({text, tone}) => text.split(/\r\n?|\n/).flatMap((line) => {
      const expanded = [];
      for (const char of line) {
        if (char === "\t") expanded.push(...Array(8 - expanded.length % 8).fill(" "));
        else expanded.push(char);
      }
      const rows = [];
      for (let index = 0; index < expanded.length; index += columns) {
        rows.push({text: expanded.slice(index, index + columns).join(""), tone});
      }
      return rows.length ? rows : [{text: " ", tone}];
    }));
  }

  function initialize() {
    const source = byId("command-log");
    const navigation = byId("kiosk-log-entries");
    const select = byId("kiosk-log-entry");
    const newer = byId("kiosk-log-newer");
    const older = byId("kiosk-log-older");
    const empty = byId("kiosk-log-empty");
    const heading = byId("kiosk-log-heading");
    const body = byId("kiosk-log-body");
    const pages = byId("kiosk-log-pages");
    const previous = byId("kiosk-log-previous");
    const next = byId("kiosk-log-next");
    const status = byId("kiosk-log-page-status");
    const measure = document.createElement("canvas").getContext("2d");
    let entries = [];
    let currentIndex = 0;
    let pageIndex = 0;
    let rendered;

    function showPage() {
      const entry = entries[currentIndex];
      const width = body.clientWidth;
      const height = body.clientHeight;
      if (!entry || width === 0 || height === 0) return;

      const font = getComputedStyle(body);
      measure.font = `${font.fontSize} ${font.fontFamily}`;
      const columns = Math.max(1, Math.floor(width / measure.measureText("0").width) - 1);
      const perPage = Math.max(1, Math.floor(height / Number.parseFloat(font.lineHeight)));
      const lines = logLines(entry.parts, columns);
      const pageCount = Math.max(1, Math.ceil(lines.length / perPage));
      pageIndex = Math.max(0, Math.min(pageIndex, pageCount - 1));
      const signature = `${entry.id}|${columns}|${perPage}|${pageIndex}`;
      if (rendered === signature) return;
      rendered = signature;

      const firstLine = pageIndex * perPage;
      const visible = lines.slice(firstLine, firstLine + perPage);
      const content = document.createElement("pre");
      visible.forEach(({text, tone}, index) => {
        const line = document.createElement("span");
        line.className = tone;
        line.textContent = index < visible.length - 1 ? `${text}\n` : text;
        content.append(line);
      });
      body.replaceChildren(content);
      status.textContent = `Page ${pageIndex + 1} of ${pageCount}`;
      pages.dataset.singlePage = String(pageCount <= 1);
      previous.disabled = pageIndex === 0;
      next.disabled = pageIndex >= pageCount - 1;
    }

    function showEntry(index, keepPage = false) {
      currentIndex = Math.max(0, Math.min(index, entries.length - 1));
      if (!keepPage) pageIndex = 0;
      const entry = entries[currentIndex];
      heading.replaceChildren(...(entry ? Array.from(entry.heading.children, (child) => child.cloneNode(true)) : []));
      body.replaceChildren();
      body.hidden = heading.hidden = navigation.hidden = !entry;
      empty.hidden = Boolean(entry);
      if (!entry) pages.dataset.singlePage = "true";
      select.value = String(currentIndex);
      newer.disabled = currentIndex === 0;
      older.disabled = currentIndex >= entries.length - 1;
      rendered = null;
      showPage();
    }

    select.addEventListener("change", () => showEntry(Number(select.value)));
    newer.addEventListener("click", () => showEntry(currentIndex - 1));
    older.addEventListener("click", () => showEntry(currentIndex + 1));
    previous.addEventListener("click", () => { pageIndex -= 1; showPage(); });
    next.addEventListener("click", () => { pageIndex += 1; showPage(); });
    new ResizeObserver(showPage).observe(body);
    void document.fonts.ready.then(showPage);

    return () => {
      const selected = entries[currentIndex];
      const followNewest = currentIndex === 0 && pageIndex === 0;
      entries = Array.from(source.querySelectorAll(":scope > article"), (item, index) => {
        const entryHeading = item.firstElementChild;
        const label = Array.from(entryHeading.children, (child) => child.textContent).join(" · ");
        const parts = Array.from(item.querySelectorAll(":scope > pre"), (part) => ({text: part.textContent, tone: part.className}));
        return {id: item.dataset.entryId ?? `${label}|${index}`, heading: entryHeading, label, parts};
      });
      select.replaceChildren(...entries.map(({label}, index) => new Option(label, String(index))));
      const retained = followNewest ? -1 : entries.findIndex(({id}) => id === selected?.id);
      showEntry(Math.max(0, retained), retained >= 0);
    };
  }

  return () => {
    update ??= initialize();
    update();
  };
})();
