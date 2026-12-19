/* issuelog status site: renders the embedded tracker data.
 *
 * No libraries and no network: the page must open from disk. Every string that
 * comes from the tracker (titles, summaries, log entries) is inserted with
 * textContent, never as HTML.
 */
(function () {
  "use strict";

  const DATA = JSON.parse(document.getElementById("issuelog-data").textContent);

  // --- constants ------------------------------------------------------------

  // Status order is also the stacking order of every status bar.
  const STATUSES = [
    { key: "OPEN", label: "Open", icon: "\u25CF" },        // filled circle
    { key: "PARTIAL", label: "Partial", icon: "\u25D0" },  // half circle
    { key: "FIXED", label: "Fixed", icon: "\u2713" },      // check mark
    { key: "WONTFIX", label: "Won't fix", icon: "\u2298" } // circled slash
  ];
  const STATUS = Object.fromEntries(STATUSES.map((s) => [s.key, s]));
  const SEVERITIES = ["Critical", "High", "Medium", "Low", "Info"];
  // Open findings at these levels lead the dashboard ("fix these first").
  const URGENT = new Set(["Critical", "High"]);
  const OPEN_STATUSES = new Set(["OPEN", "PARTIAL"]);
  const CLOSED_STATUSES = new Set(["FIXED", "WONTFIX"]);
  const DAY = 86400000;

  const state = {
    component: "",  // "" = every component
    view: "dashboard",
    selected: null, // finding id selected in the graph
  };

  // --- small helpers --------------------------------------------------------

  /** Create an element: el("div", {class: "x"}, [child, "text"]). */
  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    setAttrs(node, attrs);
    append(node, children);
    return node;
  }

  const SVG_NS = "http://www.w3.org/2000/svg";
  function svg(tag, attrs, children) {
    const node = document.createElementNS(SVG_NS, tag);
    setAttrs(node, attrs);
    append(node, children);
    return node;
  }

  function setAttrs(node, attrs) {
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "text") node.textContent = value;
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? "" : String(value));
    }
  }

  function append(node, children) {
    for (const child of [].concat(children || [])) {
      if (child === null || child === undefined || child === false) continue;
      node.appendChild(typeof child === "string" || typeof child === "number" ? document.createTextNode(String(child)) : child);
    }
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
    return node;
  }

  const parseDate = (text) => (text ? new Date(text + "T00:00:00Z") : null);
  const isoDay = (date) => date.toISOString().slice(0, 10);
  const pct = (part, whole) => (whole ? Math.round((100 * part) / whole) : 0);
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;

  function median(values) {
    if (!values.length) return null;
    const sorted = values.slice().sort((a, b) => a - b);
    const mid = Math.floor(sorted.length / 2);
    return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
  }

  /** White or near-black text, whichever reads better on a filled mark. */
  function inkFor(element) {
    const rgb = getComputedStyle(element).backgroundColor.match(/\d+/g);
    if (!rgb) return "on-dark";
    const [r, g, b] = rgb.slice(0, 3).map((v) => {
      const c = Number(v) / 255;
      return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    });
    const luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b;
    // Contrast with white is (1.05)/(L+0.05); with #2E3440 (L about 0.03) it is (L+0.05)/0.08.
    return 1.05 / (luminance + 0.05) >= (luminance + 0.05) / 0.08 ? "on-dark" : "on-light";
  }

  function statusBadge(status) {
    const info = STATUS[status] || { label: status || "unknown", icon: "?" };
    return el("span", { class: `badge st-${status}` }, [
      el("span", { class: "icon", "aria-hidden": "true", text: info.icon }),
      info.label,
    ]);
  }

  // --- data access (all views read through the component filter) ---------------

  const componentByStem = Object.fromEntries(DATA.components.map((c) => [c.stem, c]));
  const findingById = Object.fromEntries(DATA.findings.map((f) => [f.id, f]));

  function findings() {
    return DATA.findings.filter((f) => !state.component || f.component === state.component);
  }

  function pocs() {
    return DATA.pocs.filter((p) => !state.component || p.component === state.component);
  }

  function components() {
    return DATA.components.filter((c) => !state.component || c.stem === state.component);
  }

  function countBy(items, key) {
    const counts = {};
    for (const item of items) counts[item[key]] = (counts[item[key]] || 0) + 1;
    return counts;
  }

  // --- tooltip ------------------------------------------------------------------

  const tooltip = document.getElementById("tooltip");

  /** rows: [{value, label, cls}] - the value leads, the label follows. */
  function showTip(event, title, rows) {
    clear(tooltip);
    if (title) tooltip.appendChild(el("div", { class: "tip-title", text: title }));
    for (const row of rows) {
      tooltip.appendChild(el("div", { class: "tip-row" }, [
        row.cls ? el("span", { class: `key ${row.cls}`, style: "background: var(--c)" }) : null,
        el("strong", { text: row.value }),
        el("span", { text: row.label }),
      ]));
    }
    tooltip.hidden = false;
    moveTip(event);
  }

  function moveTip(event) {
    const pad = 14;
    const box = tooltip.getBoundingClientRect();
    let x = event.clientX + pad;
    let y = event.clientY + pad;
    if (x + box.width > window.innerWidth - 8) x = event.clientX - box.width - pad;
    if (y + box.height > window.innerHeight - 8) y = event.clientY - box.height - pad;
    tooltip.style.left = `${Math.max(8, x)}px`;
    tooltip.style.top = `${Math.max(8, y)}px`;
  }

  function hideTip() { tooltip.hidden = true; }

  /** Hover and keyboard focus show the same tooltip. */
  function withTip(node, title, rows) {
    node.setAttribute("tabindex", "0");
    node.setAttribute("aria-label", [title].concat(rows.map((r) => `${r.label}: ${r.value}`)).join(", "));
    node.addEventListener("pointerenter", (e) => showTip(e, title, rows));
    node.addEventListener("pointermove", moveTip);
    node.addEventListener("pointerleave", hideTip);
    node.addEventListener("focus", () => {
      const r = node.getBoundingClientRect();
      showTip({ clientX: r.left + r.width / 2, clientY: r.bottom }, title, rows);
    });
    node.addEventListener("blur", hideTip);
    return node;
  }

  // --- building blocks ----------------------------------------------------------

  function card(title, subtitle, body, span, table) {
    const head = el("div", { class: "card-head" }, [
      el("div", null, [el("h2", { text: title }), subtitle ? el("p", { class: "muted", text: subtitle }) : null]),
    ]);
    const node = el("div", { class: `card ${span || "span-12"}` }, [head].concat(body));
    if (table) node.appendChild(tableToggle(table));
    return node;
  }

  /** Every chart has a table view: the accessible, exact twin of the picture. */
  function tableToggle(table) {
    const wrap = el("div", { class: "table-wrap", hidden: true }, [table]);
    const button = el("button", { class: "ghost table-toggle", type: "button", "aria-expanded": "false", text: "Show table" });
    button.addEventListener("click", () => {
      wrap.hidden = !wrap.hidden;
      button.textContent = wrap.hidden ? "Show table" : "Hide table";
      button.setAttribute("aria-expanded", String(!wrap.hidden));
    });
    return el("div", null, [button, wrap]);
  }

  function table(headers, rows, numeric) {
    const num = new Set(numeric || []);
    return el("table", null, [
      el("thead", null, el("tr", null, headers.map((h, i) => el("th", { class: num.has(i) ? "num" : null, text: h })))),
      el("tbody", null, rows.map((row) => el("tr", null, row.map((cell, i) =>
        el("td", { class: num.has(i) ? "num" : null }, cell instanceof Node ? cell : String(cell)))))),
    ]);
  }

  function tile(label, value, note, hero) {
    return el("div", { class: `card tile${hero ? " hero" : ""}` }, [
      el("div", { class: "label", text: label }),
      el("div", { class: "value", text: String(value) }),
      note ? el("div", { class: "note", text: note }) : null,
    ]);
  }

  function legend(items) {
    return el("div", { class: "legend" }, items.map((item) =>
      el("span", null, [el("span", { class: `swatch ${item.shape || ""} ${item.cls || ""} fill`.trim(), "aria-hidden": "true" }), item.label])));
  }

  function statusLegend() {
    return legend(STATUSES.map((s) => ({ cls: `st-${s.key}`, label: s.label })));
  }

  /** One whole split into parts: a tall segmented bar with in-block labels. */
  function segmentedBar(parts, total) {
    const bar = el("div", { class: "segbar", role: "img" });
    const described = [];
    for (const part of parts) {
      if (!part.value) continue; // a part at zero draws nothing
      const share = pct(part.value, total);
      described.push(`${part.label} ${part.value} (${share}%)`);
      const block = el("div", { class: `${part.cls} fill`, style: `flex: ${part.value} 1 0` }, [
        el("span", { text: `${share}%` }),
      ]);
      withTip(block, part.label, [{ value: part.value, label: `${share}% of ${total}` }]);
      bar.appendChild(block);
    }
    bar.setAttribute("aria-label", described.join(", "));
    // After layout: pick the label ink, and drop labels that do not fit their block.
    requestAnimationFrame(() => fitSegmentLabels(bar));
    return bar;
  }

  function fitSegmentLabels(bar) {
    for (const block of bar.children) {
      const label = block.firstChild;
      label.classList.remove("on-dark", "on-light");
      label.classList.add(inkFor(block));
      label.style.visibility = label.scrollWidth + 12 <= block.clientWidth ? "visible" : "hidden";
    }
  }

  /** Horizontal bars, one per row, each split by status; widths share one scale. */
  function statusRows(rows) {
    const max = Math.max(1, ...rows.map((r) => r.total));
    const grid = el("div", { class: "rows" });
    for (const row of rows) {
      grid.appendChild(el("div", { class: "name", title: row.label, text: row.label }));
      const stack = el("div", { class: "stack", style: `width: calc(${(100 * row.total) / max}% - 40px)` });
      for (const s of STATUSES) {
        const value = row.counts[s.key] || 0;
        if (!value) continue;
        const seg = el("div", { class: `st-${s.key} fill`, style: `flex: ${value} 1 0` });
        withTip(seg, row.label, [{ value, label: `${s.icon} ${s.label}`, cls: `st-${s.key}` }]);
        stack.appendChild(seg);
      }
      grid.appendChild(el("div", { class: "track" }, [stack, el("span", { class: "total", text: String(row.total) })]));
    }
    return grid;
  }

  /** Horizontal bars of single values, colored by an ordinal class per row. */
  function valueRows(rows) {
    const max = Math.max(1, ...rows.map((r) => r.value));
    const grid = el("div", { class: "rows" });
    for (const row of rows) {
      grid.appendChild(el("div", { class: "name", text: row.label }));
      const bar = el("div", { class: "stack", style: `width: calc(${(100 * row.value) / max}% - 40px)` }, [
        row.value ? el("div", { class: `${row.cls} fill`, style: "flex: 1 1 0" }) : null,
      ]);
      if (row.value) withTip(bar.firstChild, row.label, [{ value: row.value, label: row.unit || "", cls: row.cls }]);
      grid.appendChild(el("div", { class: "track" }, [bar, el("span", { class: "total", text: String(row.value) })]));
    }
    return grid;
  }

  // --- dashboard -------------------------------------------------------------------

  function renderDashboard(root) {
    const list = findings();
    const counts = countBy(list, "status");
    const total = list.length;
    const open = (counts.OPEN || 0) + (counts.PARTIAL || 0);
    const openHigh = list.filter((f) => OPEN_STATUSES.has(f.status) && URGENT.has(f.severity)).length;

    if (!total) {
      root.appendChild(el("div", { class: "card" }, el("p", { class: "empty", text: "No findings yet. File the first one with: python tools/il.py new-finding" })));
      return;
    }

    root.appendChild(el("div", { class: "kpis" }, [
      tile("Open findings", open, counts.PARTIAL ? `${counts.PARTIAL} of them partial` : `of ${total} in total`, true),
      tile("Total findings", total, plural(components().length, "component")),
      tile("Fixed", counts.FIXED || 0, `${pct(counts.FIXED || 0, total)}% of all findings`),
      tile("Won't fix", counts.WONTFIX || 0, "closed as intended or out of scope"),
      tile("Open, Critical or High", openHigh, openHigh ? "fix these first" : "none open"),
    ]));

    const grid = el("div", { class: "grid", style: "margin-top: 16px" });
    root.appendChild(grid);

    const parts = STATUSES.map((s) => ({ label: `${s.icon} ${s.label}`, value: counts[s.key] || 0, cls: `st-${s.key}` }));
    grid.appendChild(card("Status of all findings", `${total} findings`, [segmentedBar(parts, total), statusLegend()], "span-12",
      table(["Status", "Findings", "Share"], parts.map((p) => [p.label, p.value, `${pct(p.value, total)}%`]), [1, 2])));

    // Per component, most open first.
    const rows = components().map((c) => {
      const own = list.filter((f) => f.component === c.stem);
      return { label: c.name, counts: countBy(own, "status"), total: own.length };
    }).filter((r) => r.total).sort((a, b) =>
      ((b.counts.OPEN || 0) + (b.counts.PARTIAL || 0)) - ((a.counts.OPEN || 0) + (a.counts.PARTIAL || 0)) || b.total - a.total);
    grid.appendChild(card("Findings by component", "sorted by open findings", [statusRows(rows), statusLegend()], "span-8",
      table(["Component"].concat(STATUSES.map((s) => s.label), ["Total"]),
        rows.map((r) => [r.label].concat(STATUSES.map((s) => r.counts[s.key] || 0), [r.total])), [1, 2, 3, 4, 5])));

    // Open findings by severity: severity is ordered, so it takes the ordinal ramp.
    const openList = list.filter((f) => OPEN_STATUSES.has(f.status));
    const bySeverity = countBy(openList, "severity");
    const sevRows = SEVERITIES.map((s) => ({ label: s, value: bySeverity[s] || 0, cls: `sev-${s}`, unit: "open" }));
    grid.appendChild(card("Open findings by severity", `${openList.length} open`, [valueRows(sevRows)], "span-4",
      table(["Severity", "Open"], sevRows.map((r) => [r.label, r.value]), [1])));

    // Top priorities from the README, split by their current status: the open
    // ones first, the closed ones after. Each table is ordered by severity, and
    // within a severity by the README's own order.
    const prio = DATA.priorities
      .map((p, order) => ({ f: findingById[p.id], order }))
      .filter((p) => p.f && (!state.component || p.f.component === state.component));
    const prioOrder = (a, b) => severityRank(a.f.severity) - severityRank(b.f.severity) || a.order - b.order;
    const openPrio = prio.filter((p) => OPEN_STATUSES.has(p.f.status)).sort(prioOrder);
    const closedPrio = prio.filter((p) => !OPEN_STATUSES.has(p.f.status)).sort(prioOrder);
    grid.appendChild(card("Top priorities: open", `${openPrio.length} from README.md, most severe first`,
      [priorityTable(openPrio, "No open finding among the priorities.")], "span-12"));
    grid.appendChild(card("Top priorities: fixed", `${closedPrio.length} from README.md, most severe first`,
      [priorityTable(closedPrio, "No priority closed yet.")], "span-12"));
  }

  /** Position of a severity in SEVERITIES (Critical first); unknown ones last. */
  function severityRank(severity) {
    const rank = SEVERITIES.indexOf(severity);
    return rank < 0 ? SEVERITIES.length : rank;
  }

  /** The priority findings as a table: severity, ID, title, status. */
  function priorityTable(items, emptyText) {
    if (!items.length) return el("p", { class: "empty", text: emptyText });
    return el("div", { class: "table-wrap" }, [table(["Severity", "ID", "Title", "Status"], items.map(({ f }) => [
      el("span", { class: "sev-cell" }, [el("span", { class: `swatch sev-${f.severity} fill`, "aria-hidden": "true" }), f.severity || "?"]),
      findingLink(f.id),
      f.title,
      el("span", null, [statusBadge(f.status), f.statusDate ? el("span", { class: "muted", text: ` ${f.statusDate}` }) : null]),
    ]))]);
  }

  /** A finding ID that opens it in the graph. */
  function findingLink(id) {
    return el("button", { class: "link-button", type: "button", text: id, onclick: () => openInGraph(id) });
  }

  // --- statistics ----------------------------------------------------------------------

  function renderStats(root) {
    const list = findings();
    const pocList = pocs();
    const withPoc = list.filter((f) => f.pocs.length);
    const ran = pocList.filter((p) => p.result);
    const passed = ran.filter((p) => p.result.passed).length;
    const lastRun = ran.map((p) => p.result.time).sort().pop();

    root.appendChild(el("div", { class: "kpis" }, [
      tile("PoCs", pocList.length, plural(new Set(pocList.map((p) => p.extension)).size, "file type")),
      tile("Findings with a PoC", `${pct(withPoc.length, list.length)}%`, `${withPoc.length} of ${list.length}`),
      tile("Last run: passed", ran.length ? `${passed}/${ran.length}` : "never", lastRun ? `run ${lastRun.replace("T", " ").slice(0, 16)} UTC` : "python tools/il.py run"),
      tile("Median days to fix", fixDays(list).median ?? "n/a", fixDays(list).note),
    ]));

    const grid = el("div", { class: "grid", style: "margin-top: 16px" });
    root.appendChild(grid);
    grid.appendChild(card("Needs attention", "PoC results that disagree with the finding's status", [attentionList(list)], "span-12"));

    // Per component table.
    const rows = components().map((c) => {
      const own = list.filter((f) => f.component === c.stem);
      const ownPocs = pocList.filter((p) => p.component === c.stem);
      const claim = DATA.claims.find((k) => k.component === c.stem);
      return [
        c.name, own.length, own.filter((f) => OPEN_STATUSES.has(f.status)).length,
        own.filter((f) => OPEN_STATUSES.has(f.status) && URGENT.has(f.severity)).length,
        ownPocs.length, `${pct(own.filter((f) => f.pocs.length).length, own.length)}%`,
        c.lastReviewed || "", claim ? `${claim.agent}${claim.task ? ": " + claim.task : ""}` : "",
      ];
    });
    grid.appendChild(card("Components", `${rows.length} components`, [el("div", { class: "table-wrap" },
      table(["Component", "Findings", "Open", "Open High", "PoCs", "PoC coverage", "Last reviewed", "Claimed by"], rows, [1, 2, 3, 4, 5]))]));

    // Severity x status matrix.
    const matrix = SEVERITIES.map((sev) => [sev].concat(STATUSES.map((s) => list.filter((f) => f.severity === sev && f.status === s.key).length),
      [list.filter((f) => f.severity === sev).length]));
    grid.appendChild(card("Severity by status", "every finding", [el("div", { class: "table-wrap" },
      table(["Severity"].concat(STATUSES.map((s) => s.label), ["Total"]), matrix, [1, 2, 3, 4, 5]))], "span-6"));

    // Reproducibility of open findings.
    const repro = {};
    for (const f of list.filter((x) => OPEN_STATUSES.has(x.status))) {
      const key = !f.reproducibility ? "not stated"
        : /^always/i.test(f.reproducibility) ? "always"
        : /not reproduced/i.test(f.reproducibility) ? "not reproduced"
        : /\d+\s+(of|in|\/)\s+\d+/i.test(f.reproducibility) ? "intermittent (N of M)" : "other";
      repro[key] = (repro[key] || 0) + 1;
    }
    const reproRows = ["always", "intermittent (N of M)", "not reproduced", "other", "not stated"]
      .filter((k) => repro[k]).map((k) => [k, repro[k]]);
    grid.appendChild(card("Reproducibility of open findings", "from the Found line", [reproRows.length
      ? el("div", { class: "table-wrap" }, table(["Reproducibility", "Open findings"], reproRows, [1]))
      : el("p", { class: "empty", text: "No open findings." })], "span-6"));

    // PoCs by file type and kind.
    const byExt = {};
    for (const p of pocList) {
      const key = `${p.extension} (${p.kind})`;
      byExt[key] = byExt[key] || { total: 0, passed: 0, failed: 0, never: 0 };
      byExt[key].total += 1;
      if (!p.result) byExt[key].never += 1;
      else if (p.result.passed) byExt[key].passed += 1;
      else byExt[key].failed += 1;
    }
    grid.appendChild(card("PoCs by file type", "results of the last run of each PoC", [Object.keys(byExt).length
      ? el("div", { class: "table-wrap" }, table(["Type", "PoCs", "Passed", "Failed", "Never run"],
          Object.entries(byExt).map(([k, v]) => [k, v.total, v.passed, v.failed, v.never]), [1, 2, 3, 4]))
      : el("p", { class: "empty", text: "No PoCs yet." })], "span-6"));

    const claimsBody = DATA.claims.length
      ? el("div", { class: "table-wrap" }, table(["Component", "Agent", "Task", "Since"],
          DATA.claims.map((k) => [k.component, k.agent, k.task, k.since.replace("T", " ").slice(0, 16)])))
      : el("p", { class: "empty", text: "No component is claimed." });
    grid.appendChild(card("Work in progress", `coordination mode: ${DATA.mode}`, [claimsBody], "span-6"));
  }

  function fixDays(list) {
    const days = list.filter((f) => f.status === "FIXED" && f.foundDate && f.statusDate)
      .map((f) => Math.max(0, Math.round((parseDate(f.statusDate) - parseDate(f.foundDate)) / DAY)));
    const m = median(days);
    return { median: m === null ? null : m, note: days.length ? `over ${plural(days.length, "fixed finding")} with both dates` : "needs Found and Fixed dates" };
  }

  /** PoC results that contradict the tracker: the most useful thing a run tells. */
  function attentionList(list) {
    const items = [];
    for (const f of list) {
      for (const path of f.pocs) {
        const poc = DATA.pocs.find((p) => p.path === path);
        if (!poc || !poc.result) continue;
        if (f.status === "FIXED" && !poc.result.passed) {
          items.push({ f, text: `is FIXED but its PoC fails (${poc.result.reason}): a regression?`, path });
        } else if (OPEN_STATUSES.has(f.status) && poc.result.passed) {
          items.push({ f, text: `is ${f.status} but its PoC passes: fixed already, or the PoC is not failing for the bug?`, path });
        }
      }
    }
    const never = pocs().filter((p) => !p.result).length;
    if (!items.length && !never) return el("p", { class: "empty", text: "Nothing: every PoC that ran agrees with its finding." });
    const ul = el("ul", { class: "alerts" }, items.map((i) =>
      el("li", null, [statusBadge(i.f.status), findingLink(i.f.id), el("span", { text: i.text }), el("code", { class: "muted", text: i.path })])));
    if (never) ul.appendChild(el("li", null, el("span", { class: "muted", text: `${plural(never, "PoC")} never ran: python tools/il.py run` })));
    return ul;
  }

  // --- timeline --------------------------------------------------------------------------

  function renderTimeline(root) {
    const list = findings();
    const dated = list.filter((f) => f.foundDate);
    const undated = list.length - dated.length;

    const grid = el("div", { class: "grid" });
    root.appendChild(grid);

    const chartBox = el("div");
    const note = undated ? `${plural(undated, "finding")} without a Found date are left out of the chart` : "cumulative counts";
    grid.appendChild(card("Found and closed over time", note, [chartBox, legend([
      { cls: "st-OPEN", shape: "line", label: "Found" }, { cls: "st-FIXED", shape: "line", label: "Closed (fixed or won't fix)" }])],
      "span-12", timelineTable(dated)));
    drawWhenSized(chartBox, (width) => lineChart(chartBox, width, cumulativeSeries(dated)));

    grid.appendChild(card("Events", "newest first: findings found and closed, and review-log entries", [eventList(list)]));
  }

  function cumulativeSeries(list) {
    const found = list.map((f) => f.foundDate);
    const closed = list.filter((f) => CLOSED_STATUSES.has(f.status) && f.statusDate).map((f) => f.statusDate);
    const all = found.concat(closed).sort();
    if (!all.length) return null;
    const start = parseDate(all[0]);
    const end = new Date(Math.max(parseDate(all[all.length - 1]), parseDate(DATA.generated.slice(0, 10))));
    const days = [];
    for (let t = start.getTime(); t <= end.getTime(); t += DAY) days.push(new Date(t));
    const tally = (dates) => {
      const perDay = countBy(dates.map((d) => ({ d })), "d");
      let running = 0;
      return days.map((day) => (running += perDay[isoDay(day)] || 0));
    };
    return { days, found: tally(found), closed: tally(closed) };
  }

  function timelineTable(list) {
    const s = cumulativeSeries(list);
    if (!s) return table(["Date", "Found", "Closed", "Open"], []);
    const rows = [];
    s.days.forEach((d, i) => {
      if (i === 0 || s.found[i] !== s.found[i - 1] || s.closed[i] !== s.closed[i - 1]) {
        rows.push([isoDay(d), s.found[i], s.closed[i], s.found[i] - s.closed[i]]);
      }
    });
    return table(["Date", "Found (total)", "Closed (total)", "Open"], rows, [1, 2, 3]);
  }

  /** Charts need their real width: draw once laid out, and again on resize. */
  function drawWhenSized(box, draw) {
    let last = 0;
    const redraw = () => {
      const width = box.clientWidth;
      if (width && width !== last) { last = width; draw(width); }
    };
    requestAnimationFrame(redraw);
    window.addEventListener("resize", () => { if (box.isConnected) redraw(); });
  }

  function lineChart(box, width, series) {
    clear(box);
    if (!series) {
      box.appendChild(el("p", { class: "empty", text: "No dated findings yet." }));
      return;
    }
    const height = 260;
    const m = { top: 12, right: 120, bottom: 28, left: 40 };
    const plotW = width - m.left - m.right;
    const plotH = height - m.top - m.bottom;
    const n = series.days.length;
    const maxY = Math.max(1, ...series.found);
    const step = niceStep(maxY);
    const top = Math.ceil(maxY / step) * step;
    const x = (i) => m.left + (n === 1 ? plotW / 2 : (i * plotW) / (n - 1));
    const y = (v) => m.top + plotH - (v * plotH) / top;

    const root = svg("svg", { class: "chart", viewBox: `0 0 ${width} ${height}`, width, height, role: "img",
      "aria-label": `Found and closed findings over time: ${series.found[n - 1]} found, ${series.closed[n - 1]} closed` });

    for (let v = 0; v <= top; v += step) {
      root.appendChild(svg("line", { class: "grid-line", x1: m.left, x2: m.left + plotW, y1: y(v), y2: y(v) }));
      root.appendChild(svg("text", { class: "axis-label", x: m.left - 8, y: y(v) + 4, "text-anchor": "end", text: v.toLocaleString() }));
    }
    for (const i of dateTicks(series.days, plotW)) {
      root.appendChild(svg("text", { class: "axis-label", x: x(i), y: height - 8, "text-anchor": "middle", text: isoDay(series.days[i]) }));
    }

    // Step lines: a count changes on a day and holds until the next change.
    const stepPath = (values) => values.map((v, i) => (i === 0 ? `M${x(0)},${y(v)}` : `H${x(i)}V${y(v)}`)).join("");
    const lines = [
      { values: series.found, cls: "st-OPEN", label: "Found" },
      { values: series.closed, cls: "st-FIXED", label: "Closed" },
    ];
    // End labels sit at the line ends; nudge apart only when they would overlap.
    const ends = lines.map((l) => y(l.values[n - 1]));
    if (Math.abs(ends[0] - ends[1]) < 14) { ends[0] -= 7; ends[1] += 7; }
    lines.forEach((line, k) => {
      root.appendChild(svg("path", { class: `series ${line.cls}`, d: stepPath(line.values) }));
      root.appendChild(svg("circle", { class: `end-dot ${line.cls} fill`, cx: x(n - 1), cy: y(line.values[n - 1]), r: 4 }));
      root.appendChild(svg("text", { class: "end-label", x: x(n - 1) + 10, y: ends[k] + 4, text: `${line.label} ${line.values[n - 1]}` }));
    });

    // Crosshair: snaps to the nearest day, one tooltip for both series.
    const cross = svg("line", { class: "crosshair", y1: m.top, y2: m.top + plotH, visibility: "hidden" });
    root.appendChild(cross);
    const hit = svg("rect", { x: m.left, y: m.top, width: plotW, height: plotH, fill: "transparent" });
    hit.addEventListener("pointermove", (e) => {
      const rect = root.getBoundingClientRect();
      const px = ((e.clientX - rect.left) * width) / rect.width;
      const i = Math.max(0, Math.min(n - 1, Math.round(((px - m.left) / plotW) * (n - 1))));
      cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
      showTip(e, isoDay(series.days[i]), [
        { value: series.found[i], label: "found", cls: "st-OPEN" },
        { value: series.closed[i], label: "closed", cls: "st-FIXED" },
        { value: series.found[i] - series.closed[i], label: "open" },
      ]);
    });
    hit.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });
    root.appendChild(hit);
    box.appendChild(root);
  }

  function niceStep(max) {
    const raw = max / 4;
    const power = Math.pow(10, Math.floor(Math.log10(raw)));
    return [1, 2, 5, 10].map((k) => k * power).find((s) => s >= raw) || power * 10;
  }

  function dateTicks(days, plotW) {
    const count = Math.max(2, Math.min(days.length, Math.floor(plotW / 110)));
    if (days.length === 1) return [0];
    const ticks = [];
    for (let k = 0; k < count; k++) ticks.push(Math.round((k * (days.length - 1)) / (count - 1)));
    return Array.from(new Set(ticks));
  }

  function eventList(list) {
    const events = [];
    for (const f of list) {
      if (f.foundDate) events.push({ date: f.foundDate, kind: "Found", f });
      if (f.statusDate && f.status !== "OPEN") events.push({ date: f.statusDate, kind: STATUS[f.status] ? STATUS[f.status].label : f.status, f });
    }
    if (!state.component) for (const entry of DATA.log) events.push({ date: entry.date, kind: "Review log", text: entry.text });
    events.sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0));
    if (!events.length) return el("p", { class: "empty", text: "No dated events yet." });

    const ul = el("ul", { class: "events" });
    let month = "";
    for (const e of events) {
      if (e.date.slice(0, 7) !== month) {
        month = e.date.slice(0, 7);
        ul.appendChild(el("li", { class: "month", text: month }));
      }
      const badge = e.f
        ? (e.kind === "Found" ? el("span", { class: "badge st-OPEN" }, [el("span", { class: "icon", "aria-hidden": "true", text: "+" }), "Found"]) : statusBadge(e.f.status))
        : el("span", { class: "badge", text: "Review log" });
      const what = e.f ? el("span", null, [findingLink(e.f.id), " ", e.f.title]) : el("span", { text: e.text });
      ul.appendChild(el("li", { class: "event" }, [el("span", { class: "date", text: e.date }), badge, what]));
    }
    return ul;
  }

  // --- graph -----------------------------------------------------------------------------

  const graph = { nodes: [], links: [], byId: {}, view: { x: 0, y: 0, k: 1 }, options: { closed: true, member: true, mention: true } };

  function renderGraph(root) {
    const layout = el("div", { class: "graph-layout" });
    const left = el("div", { class: "card" });
    const details = el("div", { class: "card details" });
    layout.appendChild(left);
    layout.appendChild(details);
    root.appendChild(layout);

    const search = el("input", { type: "search", placeholder: "ID or title", list: "graph-ids", "aria-label": "Find a finding" });
    const ids = el("datalist", { id: "graph-ids" }, DATA.findings.map((f) => el("option", { value: f.id, label: f.title })));
    search.addEventListener("change", () => {
      const q = search.value.trim().toLowerCase();
      const hit = DATA.findings.find((f) => f.id.toLowerCase() === q) || DATA.findings.find((f) => f.title.toLowerCase().includes(q));
      if (hit) selectNode(hit.id, true);
    });
    const toggle = (key, label) => {
      const box = el("input", { type: "checkbox" });
      box.checked = graph.options[key];
      box.addEventListener("change", () => { graph.options[key] = box.checked; buildGraph(); });
      return el("label", null, [box, " ", label]);
    };
    left.appendChild(el("div", { class: "graph-controls" }, [
      el("label", null, ["Find ", search]), ids,
      toggle("closed", "Closed findings"), toggle("member", "Component links"), toggle("mention", "Mentions"),
    ]));
    const box = el("div", { class: "graph-box" });
    left.appendChild(box);
    left.appendChild(legend([
      { cls: "st-OPEN", shape: "round", label: "Finding (color: status, size: severity)" },
      { shape: "ring", label: "Component" },
      { cls: "edge-key", shape: "line", label: "Related (arrow from the finding whose Related line names the other)" },
      { cls: "mention-key", shape: "line", label: "Mention" },
    ]));
    graph.box = box;
    graph.details = details;
    buildGraph();
    showDetails(state.selected);
  }

  /** Nodes and links for the current filter and options. */
  function buildGraph() {
    const inScope = (f) => !state.component || f.component === state.component;
    const visible = new Set();
    for (const f of DATA.findings) {
      if (!graph.options.closed && CLOSED_STATUSES.has(f.status) && f.id !== state.selected) continue;
      if (inScope(f)) visible.add(f.id);
    }
    // With a component filter, keep the other components' findings that link to it: they are the context.
    if (state.component) {
      for (const f of DATA.findings) {
        if (!visible.has(f.id)) continue;
        for (const t of linkedIds(f)) if (graph.options.closed || !CLOSED_STATUSES.has(findingById[t].status)) visible.add(t);
      }
      for (const f of DATA.findings) {
        if (visible.has(f.id)) continue;
        if (linkedIds(f).some((t) => visible.has(t) && inScope(findingById[t]))) visible.add(f.id);
      }
    }

    const old = graph.byId;
    const nodes = [];
    const stems = new Set(Array.from(visible, (id) => findingById[id].component));
    const compList = DATA.components.filter((c) => stems.has(c.stem));
    compList.forEach((c, i) => {
      // Deterministic start: components on a circle, so the layout is the same every time.
      const angle = (2 * Math.PI * i) / Math.max(1, compList.length);
      const prev = old["c:" + c.stem];
      nodes.push(prev || { id: "c:" + c.stem, type: "component", label: c.name, stem: c.stem,
        x: Math.cos(angle) * 220, y: Math.sin(angle) * 220, vx: 0, vy: 0 });
    });
    let k = 0;
    for (const id of visible) {
      const f = findingById[id];
      const home = nodes.find((n) => n.id === "c:" + f.component);
      const prev = old[id];
      const angle = k++ * 2.399963; // golden angle spreads the starting points
      nodes.push(prev || { id, type: "finding", f, x: home.x + Math.cos(angle) * 60, y: home.y + Math.sin(angle) * 60, vx: 0, vy: 0 });
    }
    graph.nodes = nodes;
    graph.byId = Object.fromEntries(nodes.map((n) => [n.id, n]));

    const links = [];
    for (const id of visible) {
      const f = findingById[id];
      if (graph.options.member) links.push({ source: id, target: "c:" + f.component, kind: "member" });
      for (const r of f.related) if (visible.has(r.id)) links.push({ source: id, target: r.id, kind: "related", label: r.relation });
      if (graph.options.mention) for (const t of f.mentions) if (visible.has(t)) links.push({ source: id, target: t, kind: "mention" });
    }
    // Without component links, keep each finding near its component with an invisible spring.
    graph.springs = links.slice();
    if (!graph.options.member) for (const id of visible) graph.springs.push({ source: id, target: "c:" + findingById[id].component, kind: "hidden" });
    graph.links = links;

    // A fresh layout settles before it is drawn; a rebuild after a toggle keeps
    // the known positions and only relaxes them.
    const fresh = nodes.some((n) => !old[n.id]);
    settle(fresh ? 400 : 120);
    drawGraph();
    if (fresh) fitView();
  }

  function linkedIds(f) {
    const out = f.related.map((r) => r.id).concat(f.mentions);
    for (const g of DATA.findings) {
      if (g.related.some((r) => r.id === f.id) || g.mentions.includes(f.id)) out.push(g.id);
    }
    return out;
  }

  const RADIUS = { Critical: 11.5, High: 10, Medium: 8, Low: 6.5, Info: 5.5 };
  const nodeRadius = (n) => (n.type === "component" ? 16 : RADIUS[n.f.severity] || 6);

  function drawGraph() {
    const box = clear(graph.box);
    const root = svg("svg", { role: "img", "aria-label": `Graph of ${graph.nodes.length} nodes and ${graph.links.length} links` });
    root.appendChild(svg("defs", null, svg("marker", { id: "arrow", viewBox: "0 0 10 10", refX: 10, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" },
      svg("path", { class: "g-arrow", d: "M0,0 L10,5 L0,10 z" }))));
    const viewport = svg("g");
    root.appendChild(viewport);
    const edgeLayer = svg("g");
    const nodeLayer = svg("g");
    viewport.appendChild(edgeLayer);
    viewport.appendChild(nodeLayer);

    for (const link of graph.links) {
      link.el = svg("line", { class: `g-edge ${link.kind}`, "marker-end": link.kind === "related" ? "url(#arrow)" : null });
      if (link.kind !== "member") {
        link.el.addEventListener("pointerenter", (e) => showTip(e, link.kind === "related" ? "Related" : "Mention",
          [{ value: `${link.source} \u2192 ${link.target}`, label: link.label || "named in the text" }]));
        link.el.addEventListener("pointerleave", hideTip);
      }
      edgeLayer.appendChild(link.el);
    }
    for (const node of graph.nodes) {
      const r = nodeRadius(node);
      const g = svg("g", { class: "g-node", tabindex: 0, role: "button",
        "aria-label": node.type === "component" ? `Component ${node.label}` : `${node.id}: ${node.f.title}, ${node.f.status}` });
      if (node.type === "component") {
        g.appendChild(svg("circle", { class: "component", r }));
        g.appendChild(svg("text", { class: "component-label", y: r + 14, "text-anchor": "middle", text: node.label }));
      } else {
        g.appendChild(svg("circle", { class: `finding st-${node.f.status} fill`, r }));
        g.appendChild(svg("text", { class: "finding-label", x: r + 4, y: 4, text: node.id }));
      }
      node.el = g;
      bindNode(node, root);
      nodeLayer.appendChild(g);
    }
    graph.svg = root;
    graph.viewport = viewport;
    box.appendChild(root);
    box.appendChild(el("div", { class: "graph-hint", text: "Drag nodes, drag the background to pan, scroll to zoom. Click a finding for details." }));
    bindPanZoom(root);
    applyView();
    paint();
    if (state.selected) highlight(state.selected);
  }

  // Force layout: repulsion between every pair, springs along links, a pull to
  // the center. Trackers have at most a few hundred nodes, so the plain O(n^2)
  // repulsion is fast enough and keeps the code simple.
  const REPULSION = { cc: 24000, cf: 1800, ff: 420 };            // component-component, mixed, finding-finding
  const SPRING = {                                                // rest length, strength
    member: [55, 0.16], hidden: [55, 0.16], related: [80, 0.05], mention: [120, 0.008],
  };
  const MAX_SPEED = 30;

  function step(alpha) {
    const nodes = graph.nodes;
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const p = nodes[i], q = nodes[j];
        let dx = q.x - p.x, dy = q.y - p.y;
        let d2 = dx * dx + dy * dy;
        if (d2 < 1) { dx = (i % 3) - 1 || 0.5; dy = (j % 3) - 1 || 0.5; d2 = 1; } // coincident: push apart deterministically
        const pair = p.type === "component" && q.type === "component" ? "cc" : p.type === q.type ? "ff" : "cf";
        const force = (REPULSION[pair] * alpha) / d2;
        const d = Math.sqrt(d2);
        p.vx -= (dx / d) * force; p.vy -= (dy / d) * force;
        q.vx += (dx / d) * force; q.vy += (dy / d) * force;
      }
    }
    for (const link of graph.springs) {
      const s = graph.byId[link.source], t = graph.byId[link.target];
      if (!s || !t) continue;
      const [rest, strength] = SPRING[link.kind];
      const dx = t.x - s.x, dy = t.y - s.y;
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const pull = (d - rest) * strength * alpha;
      s.vx += (dx / d) * pull; s.vy += (dy / d) * pull;
      t.vx -= (dx / d) * pull; t.vy -= (dy / d) * pull;
    }
    for (const n of nodes) {
      n.vx -= n.x * 0.01 * alpha; n.vy -= n.y * 0.01 * alpha; // gravity keeps loose nodes near the center
      if (n.fixed) { n.vx = 0; n.vy = 0; continue; }
      const speed = Math.hypot(n.vx, n.vy);
      if (speed > MAX_SPEED) { n.vx *= MAX_SPEED / speed; n.vy *= MAX_SPEED / speed; }
      n.x += n.vx; n.y += n.vy;
      n.vx *= 0.6; n.vy *= 0.6; // damping
    }
  }

  /** Run the layout to rest without drawing: the first paint is already settled. */
  function settle(ticks) {
    for (let t = 0; t < ticks; t++) step(1 - t / ticks * 0.95);
  }

  /** Animate a short relaxation, after a drag. */
  function simulate(alpha) {
    graph.alpha = Math.max(graph.alpha || 0, alpha);
    if (graph.running) return;
    graph.running = true;
    const tick = () => {
      step(graph.alpha);
      paint();
      graph.alpha *= 0.95;
      if (graph.alpha > 0.02 && graph.svg && graph.svg.isConnected) requestAnimationFrame(tick);
      else graph.running = false;
    };
    requestAnimationFrame(tick);
  }

  /** Zoom and center so every node is in view. */
  function fitView() {
    if (!graph.nodes.length) return;
    const xs = graph.nodes.map((n) => n.x), ys = graph.nodes.map((n) => n.y);
    const minX = Math.min(...xs) - 40, maxX = Math.max(...xs) + 40;
    const minY = Math.min(...ys) - 40, maxY = Math.max(...ys) + 50; // room for component labels
    const box = graph.box.getBoundingClientRect();
    const k = Math.min(1.6, box.width / (maxX - minX), box.height / (maxY - minY));
    graph.view = { k, x: -((minX + maxX) / 2) * k, y: -((minY + maxY) / 2) * k };
    applyView();
  }

  function paint() {
    for (const link of graph.links) {
      const s = graph.byId[link.source], t = graph.byId[link.target];
      // Stop lines at the node's edge so arrowheads stay visible.
      const dx = t.x - s.x, dy = t.y - s.y;
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const rs = nodeRadius(s), rt = nodeRadius(t) + (link.kind === "related" ? 2 : 0);
      link.el.setAttribute("x1", s.x + (dx / d) * rs);
      link.el.setAttribute("y1", s.y + (dy / d) * rs);
      link.el.setAttribute("x2", t.x - (dx / d) * rt);
      link.el.setAttribute("y2", t.y - (dy / d) * rt);
    }
    for (const node of graph.nodes) node.el.setAttribute("transform", `translate(${node.x},${node.y})`);
  }

  function applyView() {
    const box = graph.box.getBoundingClientRect();
    const v = graph.view;
    graph.viewport.setAttribute("transform", `translate(${box.width / 2 + v.x},${box.height / 2 + v.y}) scale(${v.k})`);
    // Finding IDs only when zoomed in enough to read them, plus the focused ones.
    graph.svg.querySelectorAll(".finding-label").forEach((t) => { t.style.display = v.k >= 1.1 ? "" : "none"; });
    if (state.selected) highlight(state.selected);
  }

  /** Screen point -> graph coordinates. */
  function toGraph(event) {
    const box = graph.box.getBoundingClientRect();
    const v = graph.view;
    return { x: (event.clientX - box.left - box.width / 2 - v.x) / v.k, y: (event.clientY - box.top - box.height / 2 - v.y) / v.k };
  }

  function bindPanZoom(root) {
    let pan = null;
    root.addEventListener("pointerdown", (e) => {
      if (e.target !== root) return; // nodes handle their own drags
      pan = { x: e.clientX, y: e.clientY, vx: graph.view.x, vy: graph.view.y, moved: false };
      root.classList.add("panning");
      root.setPointerCapture(e.pointerId);
    });
    root.addEventListener("pointermove", (e) => {
      if (!pan) return;
      graph.view.x = pan.vx + e.clientX - pan.x;
      graph.view.y = pan.vy + e.clientY - pan.y;
      pan.moved = pan.moved || Math.abs(e.clientX - pan.x) + Math.abs(e.clientY - pan.y) > 3;
      applyView();
    });
    root.addEventListener("pointerup", () => {
      if (pan && !pan.moved) selectNode(null); // a click on the background clears the selection
      pan = null;
      root.classList.remove("panning");
    });
    root.addEventListener("wheel", (e) => {
      e.preventDefault();
      // Zoom around the pointer: the graph point under it stays under it.
      const before = toGraph(e);
      const k = Math.min(4, Math.max(0.25, graph.view.k * Math.exp(-e.deltaY * 0.0015)));
      graph.view.k = k;
      const after = toGraph(e);
      graph.view.x += (after.x - before.x) * k;
      graph.view.y += (after.y - before.y) * k;
      applyView();
    }, { passive: false });
  }

  function bindNode(node, root) {
    let drag = null;
    node.el.addEventListener("pointerdown", (e) => {
      e.stopPropagation();
      drag = { x: e.clientX, y: e.clientY, moved: false };
      node.fixed = true;
      node.el.setPointerCapture(e.pointerId);
    });
    node.el.addEventListener("pointermove", (e) => {
      if (!drag) return;
      drag.moved = drag.moved || Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y) > 3;
      if (!drag.moved) return;
      const p = toGraph(e);
      node.x = p.x; node.y = p.y;
      paint();
      simulate(0.3);
    });
    node.el.addEventListener("pointerup", () => {
      if (drag && !drag.moved) {
        node.fixed = false;
        if (node.type === "finding") selectNode(node.id);
      }
      drag = null;
    });
    node.el.addEventListener("keydown", (e) => {
      if ((e.key === "Enter" || e.key === " ") && node.type === "finding") { e.preventDefault(); selectNode(node.id); }
    });
    node.el.addEventListener("pointerenter", () => { if (!state.selected) highlight(node.id); });
    node.el.addEventListener("pointerleave", () => { if (!state.selected) highlight(null); });
  }

  /** Dim everything except a node and its direct neighbors. */
  function highlight(id) {
    if (!graph.svg) return;
    if (!id || !graph.byId[id]) {
      graph.svg.classList.remove("focus");
      return;
    }
    const keep = new Set([id]);
    for (const link of graph.links) {
      if (link.source === id) keep.add(link.target);
      if (link.target === id) keep.add(link.source);
    }
    graph.svg.classList.add("focus");
    for (const node of graph.nodes) {
      node.el.classList.toggle("dim", !keep.has(node.id));
      const label = node.el.querySelector(".finding-label");
      if (label && keep.has(node.id)) label.style.display = "";
      const halo = node.el.querySelector(".halo");
      if (node.id === id && !halo) node.el.insertBefore(svg("circle", { class: "halo", r: nodeRadius(node) + 4 }), node.el.firstChild);
      if (node.id !== id && halo) halo.remove();
    }
    for (const link of graph.links) link.el.classList.toggle("dim", link.source !== id && link.target !== id);
  }

  function selectNode(id, center) {
    state.selected = id;
    if (id && !graph.byId[id]) { graph.options.closed = true; buildGraph(); }
    highlight(id);
    showDetails(id);
    if (id && center && graph.byId[id]) {
      const n = graph.byId[id];
      graph.view.x = -n.x * graph.view.k;
      graph.view.y = -n.y * graph.view.k;
      applyView();
    }
    history.replaceState(null, "", id ? `#graph/${id}` : "#graph");
    updateStatusLine();
  }

  function openInGraph(id) {
    const f = findingById[id];
    if (f && state.component && f.component !== state.component) setComponent("");
    state.selected = id;
    switchView("graph");
    requestAnimationFrame(() => selectNode(id, true));
  }

  function showDetails(id) {
    const box = graph.details;
    if (!box) return;
    clear(box);
    const f = id && findingById[id];
    if (!f) {
      box.appendChild(el("h3", { text: "Details" }));
      box.appendChild(el("p", { class: "muted", text: "Click a finding to see its status, its links and its PoCs. Arrows come from a finding's Related line (found while checking, root cause of...); thin lines from finding IDs named in its text." }));
      return;
    }
    const comp = componentByStem[f.component];
    box.appendChild(el("h3", { text: `${f.id}: ${f.title}` }));
    box.appendChild(statusBadge(f.status));
    const rows = [
      ["Severity", el("span", null, [el("span", { class: `swatch sev-${f.severity} fill`, "aria-hidden": "true" }), " ", f.severityText || f.severity])],
      ["Component", comp ? comp.name : f.component],
      ["Found", f.foundDate || "not stated"],
      [f.status === "OPEN" ? "Status" : `${STATUS[f.status] ? STATUS[f.status].label : f.status} on`, f.status === "OPEN" ? "open" : f.statusDate || "no date"],
      ["Reproducibility", f.reproducibility || "not stated"],
      ["Location", f.location ? el("code", { text: f.location }) : "not stated"],
    ];
    box.appendChild(el("dl", null, rows.flatMap(([k, v]) => [el("dt", { text: k }), el("dd", null, v)])));
    if (f.summary) box.appendChild(el("p", { class: "summary", text: f.summary }));

    const outgoing = f.related.map((r) => ({ text: r.relation, id: r.id, dir: "out" }))
      .concat(f.mentions.map((m) => ({ text: "mentions", id: m, dir: "out" })));
    const incoming = [];
    for (const g of DATA.findings) {
      for (const r of g.related) if (r.id === f.id) incoming.push({ text: r.relation, id: g.id });
      if (g.mentions.includes(f.id)) incoming.push({ text: "mentions", id: g.id });
    }
    if (outgoing.length || incoming.length) {
      box.appendChild(el("h3", { text: "Links", style: "margin-top: 14px" }));
      box.appendChild(el("ul", null, outgoing.map((l) => el("li", null, [`${l.text} `, findingLink(l.id), ` (${findingById[l.id].title})`]))
        .concat(incoming.map((l) => el("li", null, [findingLink(l.id), ` ${l.text} this (${findingById[l.id].title})`])))));
    }

    box.appendChild(el("h3", { text: "PoCs", style: "margin-top: 14px" }));
    if (!f.pocs.length) box.appendChild(el("p", { class: "muted", text: "No PoC." }));
    else box.appendChild(el("ul", null, f.pocs.map((path) => {
      const poc = DATA.pocs.find((p) => p.path === path);
      const result = poc && poc.result ? (poc.result.passed ? "passed" : `failed: ${poc.result.reason}`) : "never run";
      return el("li", null, [el("code", { text: path }), ` (${result})`]);
    })));
    if (comp && DATA.trackerHref !== undefined) {
      box.appendChild(el("p", null, el("a", { href: `${DATA.trackerHref}${comp.file}`, text: `Open ${comp.file}` })));
    }
  }

  // --- views, filter, theme ----------------------------------------------------------------

  const renderers = { dashboard: renderDashboard, stats: renderStats, timeline: renderTimeline, graph: renderGraph };

  function render() {
    hideTip();
    for (const [name, draw] of Object.entries(renderers)) {
      const section = document.getElementById(`view-${name}`);
      section.classList.toggle("active", name === state.view);
      clear(section);
      if (name === state.view) draw(section); // only the visible view: charts need its real width
    }
    document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.view === state.view)));
    const comp = componentByStem[state.component];
    document.getElementById("filter-note").textContent = comp ? comp.description : "";
    updateStatusLine();
  }

  function switchView(view) {
    state.view = view;
    if (view !== "graph") history.replaceState(null, "", `#${view}`);
    render();
  }

  function setComponent(stem) {
    state.component = stem;
    document.getElementById("filter-component").value = stem;
    render();
  }

  function setupHeader() {
    document.getElementById("project").textContent = DATA.project;
    document.querySelector(".tabs").setAttribute("aria-label", `${DATA.project} sections`);
    document.title = `${DATA.project}: issue status`;
    document.getElementById("meta").textContent =
      `Generated ${DATA.generated.replace("T", " ").slice(0, 16)} UTC \u00B7 ` +
      `${/^no git/.test(DATA.revision) ? "not a git checkout" : "revision " + DATA.revision} \u00B7 ${plural(DATA.findings.length, "finding")}`;

    const select = document.getElementById("filter-component");
    select.appendChild(el("option", { value: "", text: "All components" }));
    for (const c of DATA.components) select.appendChild(el("option", { value: c.stem, text: c.name }));
    select.addEventListener("change", () => setComponent(select.value));

    document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));

    // Palette (orbit, nord) and mode (dark, light) are chosen apart; both are
    // remembered. Rendering again is needed: in-bar label inks depend on colors.
    const root = document.documentElement;
    const remember = (key, value) => { try { localStorage.setItem(key, value); } catch (e) { /* file:// may forbid storage */ } };
    const modeButton = document.getElementById("mode-toggle");
    const syncThemeControls = () => {
      modeButton.textContent = root.dataset.mode === "dark" ? "\u2600 light" : "\u263E dark";
      document.querySelectorAll("[data-theme-choice]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.themeChoice === root.dataset.theme)));
      document.getElementById("sb-theme").textContent = `${root.dataset.theme}:${root.dataset.mode}`;
    };
    modeButton.addEventListener("click", () => {
      root.dataset.mode = root.dataset.mode === "dark" ? "light" : "dark";
      remember("issuelog:mode", root.dataset.mode);
      syncThemeControls();
      render();
    });
    document.querySelectorAll("[data-theme-choice]").forEach((b) => b.addEventListener("click", () => {
      root.dataset.theme = b.dataset.themeChoice;
      remember("issuelog:theme", root.dataset.theme);
      syncThemeControls();
      render();
    }));
    syncThemeControls();

    document.getElementById("sb-revision").textContent = /^no git/.test(DATA.revision) ? "no git" : `rev ${DATA.revision}`;
    document.getElementById("sb-generated").textContent = `${DATA.generated.replace("T", " ").slice(0, 16)} UTC`;
  }

  /** The status line names where the reader is, like an editor's. */
  function updateStatusLine() {
    const comp = componentByStem[state.component];
    const parts = ["~", state.view].concat(comp ? [comp.stem] : []).concat(state.view === "graph" && state.selected ? [state.selected] : []);
    document.getElementById("sb-path").textContent = parts.join("/");
    const scoped = DATA.findings.filter((f) => !comp || f.component === comp.stem);
    document.getElementById("sb-open").textContent = `${scoped.filter((f) => f.status === "OPEN" || f.status === "PARTIAL").length} open / ${scoped.length}`;
  }

  function startFromHash() {
    const [view, id] = location.hash.replace(/^#/, "").split("/");
    if (renderers[view]) state.view = view;
    if (view === "graph" && id && findingById[id]) state.selected = id;
  }

  setupHeader();
  startFromHash();
  render();
})();
