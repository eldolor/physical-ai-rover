// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Anshu Gaind
/* control/board_health_lab.js -- the Lab console's Board health tab (3.367).
 *
 * Reads GET /metrics/hw-trends (control/hw_trends.py): the board's metrics
 * rollups (3.366) as days, weeks and missions, each metric's low and high
 * with their times and a mean weighted by count; KPI tiles; rule-based
 * flags. Draws one strip per chosen metric over the same periods (3.367.H:
 * gauges as low-to-high bars, counts as plain bars), a table of every check,
 * and a table of the periods. "Summary" reads a saved written analysis (GET /metrics/hw-summary)
 * and, only when none is saved and the person confirms, asks for one (POST:
 * one paid model call; the user, 2026-12-10).
 *
 * Every stored string (a mission id carries a person's target) is escaped
 * on its way into innerHTML. Colours are ui.css tokens.
 */
(function () {
  "use strict";

  var Lab = window.Lab;
  var $ = function (id) { return document.getElementById(id); };
  var esc = Lab.escapeHtml;
  var data = null;
  var loadSeq = 0;
  var stale = true;

  var CHART_METRICS = [
    ["temp.tj", "tj temperature"], ["power.VDD_IN", "VDD_IN power"],
    ["mem.available", "Memory available"], ["proc.brain.rss", "Brain RSS"],
    ["proc.robot.rss", "Robot RSS"], ["proc.ros.rss", "ROS RSS"],
    ["proc.brain.cpu", "Brain CPU"], ["proc.robot.cpu", "Robot CPU"],
    ["cpu.busy_avg", "CPU busy (mean of cores)"], ["gpu.load", "GPU load"],
    ["fan.rpm", "Fan"], ["robot.wheel.max_dt", "Wheel loop max period"],
    // 3.367.E: from the motor board's frame log, rebuilt missions so far.
    ["robot.link.cmd_rtt", "Board command round trip"], ["robot.link.rx_gap", "Gap between board lines"],
    ["robot.link.wheel_delivered", "Wheel commands answered"], ["robot.link.stale_stops", "Stale-route stops"],
    ["robot.link.send_errors", "Failed sends"], ["mem.ram_used", "RAM used (tegrastats)"],
    ["robot.wheel.late_ticks", "Late wheel ticks"], ["robot.board.cmd_failed", "Board commands failed"],
    ["throttle.max", "Throttle state"], ["temp.gpu", "GPU temperature"],
  ];
  // 3.367.H: counts are drawn as plain bars from 0. A counter that only
  // grows (the logger's) is drawn by its rise, summed over parts; a
  // frame-log count (one per part, n = 1) by its sum, mean x n, so a week
  // is its days added up, not its busiest day (review of H).
  var COUNTS = { "robot.wheel.late_ticks": "rise", "robot.board.cmd_failed": "rise",
                 "robot.link.wheel_delivered": "sum", "robot.link.stale_stops": "sum",
                 "robot.link.send_errors": "sum", "robot.link.wheel_queued": "sum" };
  var PICK_KEY = "vp_bh_metrics";
  var DEFAULT_PICK = ["temp.tj", "power.VDD_IN", "mem.available"];
  var picked = DEFAULT_PICK.slice();
  try {
    var kept = JSON.parse(localStorage.getItem(PICK_KEY) || "null");
    if (Array.isArray(kept)) picked = kept;          // none chosen stays none chosen
  } catch (e) { /* private mode or junk: the default */ }
  picked = CHART_METRICS.map(function (c) { return c[0]; })
    .filter(function (m) { return picked.indexOf(m) >= 0; });   // known ones, once each, in list order
  // The table's columns: [metric, mark, heading].
  var COLS = [["temp.tj", "hi", "tj high"], ["power.VDD_IN", "hi", "VDD_IN high"],
              ["mem.available", "lo", "Memory low"], ["proc.brain.rss", "hi", "Brain RSS high"],
              ["robot.wheel.late_ticks", "rise", "Late ticks"]];
  var UNIT = { C: "°C", mW: "mW", MB: "MB", "%": "%", ms: "ms", s: "s", V: "V",
               MHz: "MHz", rpm: "rpm", count: "", state: "" };

  function fmt(v, unit) {
    if (v == null || typeof v !== "number") return "–";
    var u = UNIT[unit] !== undefined ? UNIT[unit] : (unit || "");
    var n = Math.abs(v) >= 100 ? Math.round(v).toLocaleString("en-US") : (Math.round(v * 10) / 10).toString();
    return u ? n + " " + u : n;
  }
  // 3.367.F: the zone times are shown in (the user's pick, kept in this
  // browser). Days and weeks stay UTC days: only the clock times move.
  var TZ_KEY = "vp_bh_tz";
  var tz = "UTC";
  try { tz = localStorage.getItem(TZ_KEY) || "UTC"; } catch (e) { /* private mode: UTC */ }
  var fmtCache = {};
  function formatter(zone) {
    if (!fmtCache[zone]) {
      fmtCache[zone] = new Intl.DateTimeFormat("en-US", {
        timeZone: zone === "local" ? undefined : zone, month: "2-digit", day: "2-digit",
        hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZoneName: "short" });
    }
    return fmtCache[zone];
  }
  function when(t) {
    if (typeof t !== "number") return "";
    var parts = {};
    formatter(tz).formatToParts(new Date(t * 1000)).forEach(function (x) { parts[x.type] = x.value; });
    return parts.month + "-" + parts.day + " " + parts.hour + ":" + parts.minute + " " + (parts.timeZoneName || "");
  }
  function badge(r) {
    if (r.open) return ' <span class="bh-src bh-open" title="Still being written: posted every 10 minutes (3.367.G)">so far</span>' + srcBadge(r);
    if (r.unfinished) return ' <span class="bh-src" title="The logger stopped before it closed">unfinished</span>' + srcBadge(r);
    return srcBadge(r);
  }
  function srcBadge(r) {
    if (r.source === "reconstructed") return ' <span class="bh-src" title="Rebuilt from older logs (3.367.E)">rebuilt</span>';
    if (r.source === "mixed") return ' <span class="bh-src" title="Part rebuilt from older logs (3.367.E)">part rebuilt</span>';
    return "";
  }
  function length(r) {
    if (typeof r.start_wall !== "number" || typeof r.end_wall !== "number") return "";
    var s = Math.round(r.end_wall - r.start_wall);
    return s >= 3600 ? (s / 3600).toFixed(1) + " h" : s >= 60 ? Math.round(s / 60) + " min" : s + " s";
  }
  function mark(r, metric, m) {
    var x = (r.metrics || {})[metric];
    if (!x) return null;
    if (m === "sum") return typeof x.mean === "number" && typeof x.n === "number" ? Math.round(x.mean * x.n) : null;
    return m === "rise" ? x.rise : x[m];
  }
  function unitOf(metric) {
    var all = (data && [].concat(data.days, data.missions)) || [];
    for (var i = 0; i < all.length; i++) {
      var x = (all[i].metrics || {})[metric];
      if (x) return x.unit;
    }
    return "";
  }
  function label(r, group) {
    if (group === "day") return r.id.slice(0, 4) + "-" + r.id.slice(4, 6) + "-" + r.id.slice(6, 8);
    if (group === "week" && r.partial) return r.id + " (part)";
    return r.id;
  }

  // ---------- KPIs ----------
  function renderKpis() {
    $("bh-kpis").innerHTML = (data.kpis || []).map(function (k) {
      var foot = k.at ? when(k.at) : (k.key === "late_ticks_rise" ? "rise, summed over days"
        + (k.resets ? "; " + k.resets + " day(s) with a counter reset not counted" : "") : "");
      return '<div class="card"><div class="label">' + esc(k.label) + '</div><div class="value">'
        + esc(fmt(k.value, k.unit)) + '</div><div class="foot">' + esc(foot) + '</div></div>';
    }).join("");
  }

  // ---------- the range chart ----------
  function rows(group) {
    return (group === "week" ? data.weeks : group === "mission" ? data.missions : data.days) || [];
  }

  function metricName(metric) {
    for (var i = 0; i < CHART_METRICS.length; i++) if (CHART_METRICS[i][0] === metric) return CHART_METRICS[i][1];
    return metric;
  }

  // One strip per chosen metric, every strip over the same periods in the
  // same slots, so a rise in one lines up with the others (3.367.H).
  function renderChart() {
    var group = $("bh-group").value;
    var list = rows(group).slice().reverse();                 // oldest on the left
    var box = $("bh-chart");
    if (!list.length) { box.innerHTML = '<p class="empty">No periods in this window.</p>'; return; }
    if (!picked.length) { box.innerHTML = '<p class="empty">Choose a metric under Metrics.</p>'; return; }
    var W = Math.max(280, Math.round(box.clientWidth || 640));
    box.innerHTML = picked.map(function (metric) { return strip(metric, list, group, W); }).join("")
      + axisRow(list, group, W);
  }

  function frame(W) {
    return { W: W, H: W < 500 ? 96 : 110, L: 64, R: 12, T: 8, B: 8 };
  }

  function strip(metric, list, group, W) {
    var f = frame(W), unit = unitOf(metric), count = COUNTS[metric];
    var step = (f.W - f.L - f.R) / list.length;
    var bw = Math.max(3, Math.min(28, step * 0.55));
    var pts = [];
    list.forEach(function (r, i) {
      var p = count ? { i: i, r: r, lo: 0, hi: mark(r, metric, count) }
        : { i: i, r: r, lo: mark(r, metric, "lo"), hi: mark(r, metric, "hi"), mean: mark(r, metric, "mean") };
      if (typeof p.lo === "number" && typeof p.hi === "number") pts.push(p);
    });
    var head = '<div class="bh-strip" data-metric="' + esc(metric) + '"><div class="bh-strip-head">'
      + esc(metricName(metric)) + ' <span class="foot">' + esc(count ? "count per " + group : "low to high, dot = mean")
      + '</span></div>';
    if (!pts.length) return head + '<p class="empty">No data for this metric in this window.</p></div>';
    var lo = Math.min.apply(null, pts.map(function (p) { return p.lo; }));
    var hi = Math.max.apply(null, pts.map(function (p) { return p.hi; }));
    if (count) lo = 0;
    if (hi === lo) { hi += 1; if (!count) lo -= 1; }
    function y(v) { return f.T + (f.H - f.T - f.B) * (1 - (v - lo) / (hi - lo)); }
    var svg = ['<svg class="bh-svg" viewBox="0 0 ' + f.W + ' ' + f.H + '" role="img" aria-label="'
      + esc(metricName(metric) + (count ? " per " : " low to high per ") + group) + '">'];
    [lo, hi].forEach(function (v) {
      svg.push('<line class="bh-grid" x1="' + f.L + '" x2="' + (f.W - f.R) + '" y1="' + y(v) + '" y2="' + y(v) + '"/>');
      svg.push('<text class="bh-axis" x="' + (f.L - 6) + '" y="' + (y(v) + 4) + '" text-anchor="end">'
        + esc(fmt(v, unit)) + '</text>');
    });
    pts.forEach(function (p) {
      var cx = f.L + step * (p.i + 0.5);
      var title = label(p.r, group) + ": " + (count ? fmt(p.hi, unit)
        : fmt(p.lo, unit) + " to " + fmt(p.hi, unit) + (typeof p.mean === "number" ? ", mean " + fmt(p.mean, unit) : ""));
      svg.push('<g class="bh-bar' + (count ? " bh-count" : "") + '" data-id="' + esc(p.r.id) + '"><title>' + esc(title) + '</title>'
        + '<rect x="' + (cx - bw / 2) + '" y="' + y(p.hi) + '" width="' + bw + '" height="'
        + Math.max(1.5, y(p.lo) - y(p.hi)) + '" rx="2"/>'
        + (!count && typeof p.mean === "number" ? '<circle cx="' + cx + '" cy="' + y(p.mean) + '" r="3"/>' : "")
        + '</g>');
    });
    svg.push("</svg>");
    return head + svg.join("") + "</div>";
  }

  // The periods' names once, under the last strip.
  function axisRow(list, group, W) {
    var f = frame(W);
    var first = list[0], last = list[list.length - 1];
    return '<svg class="bh-svg bh-xaxis" viewBox="0 0 ' + f.W + ' 22" aria-hidden="true">'
      + '<text class="bh-axis" x="' + f.L + '" y="15">' + esc(label(first, group)) + '</text>'
      + (list.length > 1 ? '<text class="bh-axis" x="' + (f.W - f.R) + '" y="15" text-anchor="end">'
         + esc(label(last, group)) + '</text>' : "") + '</svg>';
  }

  function renderPicker() {
    $("bh-pick-count").textContent = picked.length + " chosen";
    $("bh-pick").innerHTML = CHART_METRICS.map(function (m) {
      return '<label class="bh-pick-item"><input type="checkbox" value="' + esc(m[0]) + '"'
        + (picked.indexOf(m[0]) >= 0 ? " checked" : "") + '> ' + esc(m[1]) + '</label>';
    }).join("");
  }

  // ---------- flags ----------
  var FLAG_TEXT = { mem_low: "Memory available low", late_ticks: "Late wheel ticks",
                    throttled: "Throttled", tj_hot: "tj hot", rss_growth: "RSS grew" };
  var RESULT = { pass: "Passed", fail: "Failed", no_data: "No data" };
  function failedText(f) {
    f = f || {};
    return [[f.mission, "mission"], [f.day, "day"]].filter(function (x) { return x[0]; })
      .map(function (x) { return x[0] + " " + x[1] + (x[0] === 1 ? "" : "s"); }).join(", ");
  }
  function renderFlags() {
    var f = data.flags || [];
    var rowsHtml = (data.checks || []).map(function (c) {
      var u = unitOf(c.metric);
      var limit = c.threshold == null ? "20% over the week before"
        : c.test + " " + fmt(c.threshold, u) + " fails";
      var worst = c.worst ? fmt(c.worst.value, unitOf(c.worst.metric || c.metric)) + " · "
        + c.worst.scope + " " + label(c.worst, c.worst.scope) : "–";
      return '<tr class="bh-check-' + esc(c.status) + '"><td data-label="Check">' + esc(c.label)
        + '<div class="foot">' + esc(c.source) + '</div></td>'
        + '<td data-label="Rule">' + esc(limit) + '</td>'
        + '<td data-label="Worst">' + esc(worst) + '</td>'
        + '<td data-label="Result"><span class="bh-result">' + esc(RESULT[c.status] || c.status)
        + (c.status === "fail" ? " (" + failedText(c.failed) + ")" : "") + '</span></td></tr>';
    }).join("");
    var table = '<div class="runs-wrap"><table id="bh-checks"><thead><tr><th>Check</th><th>Rule</th>'
      + '<th>Worst in window</th><th>Result</th></tr></thead><tbody>' + rowsHtml + '</tbody></table></div>';
    var failures = f.length ? '<h3 class="field-label">Where a check failed</h3><ul class="bh-flag-list">' + f.map(function (x) {
      return '<li><b>' + esc(FLAG_TEXT[x.flag] || x.flag) + '</b> ' + esc(x.scope + " " + label(x, x.scope))
        + ': ' + esc(x.metric + " " + x.mark + " " + fmt(x.value, unitOf(x.metric)) + " "
        + x.test + " " + fmt(x.threshold, unitOf(x.metric)))
        + (x.at ? ' <span class="foot">' + esc(when(x.at)) + '</span>' : "") + '</li>';
    }).join("") + '</ul>' : "";
    $("bh-flags").innerHTML = table + failures;
  }

  // ---------- the periods table ----------
  function renderTable() {
    var group = $("bh-group").value;
    var list = rows(group);
    var flagged = {};
    (data.flags || []).forEach(function (f) { flagged[f.id] = (flagged[f.id] || 0) + 1; });
    if (!list.length) {
      $("bh-table").innerHTML = '<tbody><tr><td class="empty">No ' + esc(group) + 's in this window.</td></tr></tbody>';
      return;
    }
    var heads = [group === "mission" ? "Mission or survey" : group === "week" ? "Week" : "Day",
                 group === "mission" ? "Job, length" : "Rows"];
    var withOutcome = group === "mission";
    var head = '<thead><tr><th>' + esc(heads[0]) + '</th><th>' + esc(heads[1]) + '</th>'
      + (withOutcome ? '<th>Outcome</th>' : "")
      + COLS.map(function (c) { return '<th>' + esc(c[2]) + '</th>'; }).join("")
      + '<th>Flags</th><th></th></tr></thead>';
    var body = list.map(function (r) {
      var id = esc(r.id);
      var nflags = group === "week"
        ? (r.days || []).reduce(function (a, d) { return a + (flagged[d] || 0); }, 0) : (flagged[r.id] || 0);
      // data-label: the heading each cell shows on a phone, where the
      // table reads as one card per period (lab.css, as #runs does).
      return '<tr data-id="' + id + '"><td data-label="' + esc(heads[0]) + '"><button type="button" class="link bh-marks" data-id="' + id
        + '" aria-expanded="false">' + esc(label(r, group)) + '</button>' + badge(r)
        + (group === "mission" ? ' <span class="foot bh-start" data-t="' + esc(String(r.start_wall)) + '">'
           + esc(when(r.start_wall)) + '</span>' : "") + '</td><td data-label="' + esc(heads[1]) + '">'
        + esc(group === "mission" ? (r.job || "") + (r.parts > 1 ? ", " + r.parts + " parts" : "") + ", " + length(r)
                                   : String(r.rows))
        + '</td>' + (withOutcome ? '<td data-label="Outcome">' + esc(r.outcome || "–") + '</td>' : "")
        + COLS.map(function (c) {
          return '<td data-label="' + esc(c[2]) + '">' + esc(fmt(mark(r, c[0], c[1]), unitOf(c[0]))) + '</td>';
        }).join("") + '<td data-label="Flags">' + (nflags || "0") + '</td><td class="bh-actions"><button type="button" class="bh-sum" data-id="'
        + id + '">Summary</button></td></tr>';
    }).join("");
    $("bh-table").innerHTML = head + '<tbody>' + body + '</tbody>';
  }

  function find(group, id) {
    var list = rows(group);
    for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i];
    return null;
  }

  function detailRow(tr, cls, html) {
    var next = tr.nextElementSibling;
    if (next && next.classList.contains(cls)) { next.remove(); return null; }
    var row = document.createElement("tr");
    row.className = "bh-detail " + cls;
    row.innerHTML = '<td colspan="' + (tr.children.length) + '">' + html + '</td>';
    tr.after(row);
    return row;
  }

  function showMarks(btn) {
    var r = find($("bh-group").value, btn.dataset.id);
    if (!r) return;
    var names = Object.keys(r.metrics || {}).sort();
    var row = detailRow(btn.closest("tr"), "bh-marks-row", '<div class="bh-marks-wrap"><table class="bh-marks-table"><thead><tr>'
      + '<th>Metric</th><th>Low</th><th>High</th><th>Mean</th><th>n</th></tr></thead><tbody>'
      + names.map(function (n) {
        var m = r.metrics[n];
        return '<tr><td>' + esc(n) + '</td><td>' + esc(fmt(m.lo, m.unit)) + ' <span class="foot">'
          + esc(when(m.lo_at)) + '</span></td><td>' + esc(fmt(m.hi, m.unit)) + ' <span class="foot">'
          + esc(when(m.hi_at)) + '</span></td><td>' + esc(fmt(m.mean, m.unit)) + '</td><td>'
          + esc(String(m.n)) + '</td></tr>';
      }).join("") + '</tbody></table></div>');
    btn.setAttribute("aria-expanded", row ? "true" : "false");
  }

  function summaryHtml(s) {
    var foot = [s.model_id ? "Model " + s.model_id : "", s.tokens ? s.tokens.input + " in / " + s.tokens.output + " out tokens" : "",
                typeof s.cost_usd === "number" ? "$" + s.cost_usd.toFixed(4) : "",
                s.written_at ? "written " + when(s.written_at) : ""].filter(Boolean).join(" · ");
    return '<div class="bh-summary-text">' + esc(s.text || "").replace(/\n/g, "<br>") + '</div>'
      + '<p class="foot">' + esc(foot) + '</p>'
      + (s.save_error ? '<p class="err">This summary was paid for but ' + esc(s.save_error)
         + '. It is shown here once; Summary will ask to write it again.</p>' : "")
      + (s.stale ? '<p class="status">The period\'s metrics have changed since this was written. '
         + '<button type="button" class="bh-again">Write it again</button></p>' : "");
  }

  function summaryUrl(group, id) {
    return "metrics/hw-summary?scope=" + encodeURIComponent(group) + "&id=" + encodeURIComponent(id);
  }

  // The server's own reason, not a bare status (413, 502 and 503 each mean
  // something different to the person reading it).
  function failure(r) {
    return r.json().then(function (b) { return new Error((b && b.detail) || "HTTP " + r.status); },
                         function () { return new Error("HTTP " + r.status); });
  }

  var STILL = '<p class="status" role="status">Still writing. Open Summary again in a minute: '
    + 'it is saved when done, and nothing more is paid.</p>';
  var inFlight = {};     // scope + id: a POST this page has made and not heard back from

  function write(group, id, again, cell) {
    var key = group + " " + id;
    if (inFlight[key]) { cell.innerHTML = STILL; return Promise.resolve(); }
    var title = (again ? "Write the summary of " : "Write a summary of ") + group + " " + id + (again ? " again?" : "?");
    return Lab.confirm(title, [
      "One paid call to the walks service's judge model, on this period's metrics and the one before it.",
      "The answer is saved, so this period is not paid for again."], "Write it").then(function (yes) {
      if (!yes) return false;
      if (inFlight[key]) { cell.innerHTML = STILL; return true; }
      inFlight[key] = true;
      cell.innerHTML = '<p class="status" role="status">Writing… (up to a minute)</p>';
      return fetch("metrics/hw-summary", {
        method: "POST", headers: Lab.headers({ "content-type": "application/json" }),
        body: JSON.stringify({ scope: group, id: id, again: !!again }),
      }).then(function (p) {
        // 202: another tab or click is writing it; 504: the gateway gave up
        // at 30 s while the service goes on and saves the answer.
        if (p.status === 202 || p.status === 504) { cell.innerHTML = STILL; return true; }
        if (!p.ok) return failure(p).then(function (e) { throw e; });
        return p.json().then(function (s) { cell.innerHTML = summaryHtml(s); return true; });
      }).finally(function () { delete inFlight[key]; });
    });
  }

  function showSummary(btn) {
    var group = $("bh-group").value, id = btn.dataset.id;
    var tr = btn.closest("tr");
    var row = detailRow(tr, "bh-sum-row", '<p class="status" role="status">Reading the saved summary…</p>');
    if (!row) return;
    var cell = row.firstElementChild;
    cell.dataset.scope = group;
    cell.dataset.id = id;
    if (inFlight[group + " " + id]) { cell.innerHTML = STILL; return; }
    fetch(summaryUrl(group, id), { headers: Lab.headers() }).then(function (r) {
      if (r.status === 202) { cell.innerHTML = STILL; return; }
      if (r.ok) return r.json().then(function (s) { cell.innerHTML = summaryHtml(s); });
      if (r.status !== 404) return failure(r).then(function (e) { throw e; });
      return write(group, id, false, cell).then(function (done) { if (done === false) row.remove(); });
    }).catch(function (e) {
      cell.innerHTML = '<p class="err">Could not get a summary: ' + esc(e.message) + '</p>';
    });
  }

  function again(btn) {
    var cell = btn.closest("td");
    write(cell.dataset.scope, cell.dataset.id, true, cell).catch(function (e) {
      cell.innerHTML = '<p class="err">Could not get a summary: ' + esc(e.message) + '</p>';
    });
  }

  $("bh-table").addEventListener("click", function (e) {
    var b = e.target.closest("button");
    if (!b) return;
    if (b.classList.contains("bh-marks")) showMarks(b);
    else if (b.classList.contains("bh-sum")) showSummary(b);
    else if (b.classList.contains("bh-again")) again(b);
  });

  // A mission's id holds its UTC start; this shows it in the picked zone too.
  function renderMissionStarts() {
    Array.prototype.forEach.call(document.querySelectorAll("#bh-table .bh-start"), function (el) {
      el.textContent = when(Number(el.dataset.t));
    });
  }

  function renderAll() {
    renderKpis();
    renderChart();
    renderFlags();
    renderTable();
    $("bh-foot").textContent = (data.days || []).length + " day(s), " + (data.missions || []).length
      + " mission(s) and survey(s) since " + label({ id: data.first_day }, "day")
      + " (UTC). A week combines its days: its low is the lowest daily low, its high the highest daily high,"
      + " its mean the days' means weighted by their rows.";
  }

  function clearView() {
    data = null;
    ["bh-kpis", "bh-chart", "bh-flags", "bh-table"].forEach(function (id) { $(id).innerHTML = ""; });
    $("bh-foot").textContent = "";
  }

  var updatedAt = null;
  function renderUpdated() {
    $("bh-updated").textContent = updatedAt ? "Updated " + when(updatedAt) : "";
  }
  function busy(on) {
    var b = $("bh-reload");
    b.disabled = on;
    b.textContent = on ? "Refreshing…" : "Refresh";
    b.setAttribute("aria-busy", on ? "true" : "false");
  }

  function load() {
    var seq = ++loadSeq;
    stale = false;
    $("bh-error").hidden = true;
    $("bh-prompt").hidden = Lab.connected;
    if (!Lab.connected) { clearView(); updatedAt = null; renderUpdated(); return; }
    busy(true);
    fetch("metrics/hw-trends?days=" + $("bh-days").value, { headers: Lab.headers() })
      .then(function (r) {
        if (!r.ok) {
          throw new Error("HTTP " + r.status
            + (r.status === 401 || r.status === 403 ? " -- the secret was refused." : ""));
        }
        return r.json();
      })
      .then(function (d) {
        if (seq !== loadSeq) return;
        data = d;
        updatedAt = Date.now() / 1000;
        renderAll();
        renderUpdated();
      })
      .catch(function (e) {
        if (seq !== loadSeq) return;
        clearView();
        updatedAt = null;                                 // review of H: no "Updated" beside an error
        renderUpdated();
        $("bh-error").hidden = false;
        $("bh-error").textContent = "Could not load the board's metrics: " + e.message;
      })
      .finally(function () { if (seq === loadSeq) busy(false); });
  }

  // ---------- Now (3.387.C) ----------
  // GET /metrics/hw-now: the board's newest row, posted every 30 s, with
  // its age (the server's clock against when it stored it) and each FLAGS
  // rule on it. One read per click; nothing refreshes on its own.
  var NOW_STALE_S = 90;
  var NOW_TILES = [
    ["temp.tj", "tj"], ["power.VDD_IN", "VDD_IN"], ["mem.available", "Memory available"],
    ["mem.swap_used", "Swap used"], ["cpu.busy_avg", "CPU busy (mean)"], ["cpu.busy_max", "CPU busy (top core)"],
    ["cpu.mhz_max", "CPU clock (top)"], ["gpu.load", "GPU load"], ["fan.rpm", "Fan"],
    ["throttle.max", "Throttle state"], ["load.1m", "Load (1 min)"],
    ["proc.robot.rss", "Robot RSS"], ["proc.brain.rss", "Brain RSS"], ["proc.ros.rss", "ROS RSS"],
  ];
  var nowSeq = 0;
  function nowStale(s) { return typeof s === "number" && Math.round(s) > NOW_STALE_S; }
  function nowAge(s) {
    if (typeof s !== "number") return "";
    var a = Math.max(0, Math.round(s));
    var txt = a < 120 ? a + " s ago" : Math.round(a / 60) + " min ago";
    return a > NOW_STALE_S ? "stale: " + txt : txt;
  }
  function nowName(k) {
    var n = metricName(k);
    if (n !== k) return n;
    var p = k.split(".");
    if (p[0] === "temp") return p.slice(1).join(".") + " temperature";
    if (p[0] === "power") return p.slice(1).join(".") + " power";
    if (p[0] === "proc" && p.length === 3) return p[1] + (p[2] === "rss" ? " RSS" : " CPU");
    return k;
  }
  function clearNow() {
    $("bh-now").innerHTML = "";
    $("bh-now-more").innerHTML = "";
    $("bh-now-age").textContent = "";
  }
  function renderNow(d) {
    var m = d.metrics || {};
    var failing = {};
    (d.checks || []).forEach(function (c) { if (c.status === "fail") failing[c.metric] = c; });
    var tile = function (metric, name) {
      var v = m[metric];
      if (!v) return "";
      var c = failing[metric];
      return '<div class="card' + (c ? " bh-now-bad" : "") + '" data-metric="' + esc(metric) + '">'
        + '<div class="label">' + esc(name) + '</div><div class="value">' + esc(fmt(v[0], v[1]))
        + '</div><div class="foot">' + (c ? esc("fails: " + c.label) : "") + '</div></div>';
    };
    $("bh-now").innerHTML = NOW_TILES.map(function (t) { return tile(t[0], t[1]); }).join("");
    var shown = {};
    NOW_TILES.forEach(function (t) { shown[t[0]] = true; });
    var rest = Object.keys(m).filter(function (k) { return !shown[k]; }).sort();
    var rows = rest.map(function (k) {
      var c = failing[k];
      return "<tr" + (c ? ' class="bh-now-bad"' : "") + "><td>" + esc(nowName(k)) + "</td><td>"
        + esc(fmt(m[k][0], m[k][1])) + "</td></tr>";
    }).join("");
    var checks = (d.checks || []).map(function (c) {
      return "<li>" + esc(c.label) + ": " + esc(c.status === "fail" ? "fails" : c.status === "pass" ? "passes" : "no data")
        + (c.value != null ? " (" + esc(fmt(c.value, unitOf(c.metric) || (m[c.metric] || [])[1])) + ")" : "") + "</li>";
    }).join("");
    $("bh-now-more").innerHTML = (rows ? '<table class="bh-now-rest"><tbody>' + rows + "</tbody></table>" : "")
      + (checks ? '<ul class="bh-now-checks">' + checks + "</ul>" : "")
      + '<p class="foot">Read at ' + esc(when(d.wall))
      + (d.mission_id ? "; mission " + esc(d.mission_id) : "; no mission running") + ".</p>";
    var age = $("bh-now-age");
    age.textContent = nowAge(d.age_s);
    age.classList.toggle("bh-now-stale", nowStale(d.age_s));    // the same test as the words
  }
  function loadNow() {
    var seq = ++nowSeq;
    var btn = $("bh-now-btn");
    $("bh-now-error").hidden = true;
    if (!Lab.connected) { clearNow(); $("bh-now-error").hidden = false;
      $("bh-now-error").textContent = "Connect above first."; return; }
    btn.disabled = true;
    btn.setAttribute("aria-busy", "true");
    fetch("metrics/hw-now", { headers: Lab.headers() })
      .then(function (r) {
        // The service's own "none stored" 404 names it; any other 404 (no
        // such route on an older walks Lambda) is an error (review of C).
        if (r.status === 404) {
          return r.json().catch(function () { return {}; }).then(function (b) {
            if (b && /no snapshot/.test(String(b.detail || ""))) return null;
            throw new Error("HTTP 404 -- this walks service has no snapshot route.");
          });
        }
        if (!r.ok) {
          throw new Error("HTTP " + r.status
            + (r.status === 401 || r.status === 403 ? " -- the secret was refused." : ""));
        }
        return r.json();
      })
      .then(function (d) {
        if (seq !== nowSeq) return;
        clearNow();
        if (!d) { $("bh-now-age").textContent = "No snapshot: the board has not posted one."; return; }
        renderNow(d);
      })
      .catch(function (e) {
        if (seq !== nowSeq) return;
        clearNow();
        $("bh-now-error").hidden = false;
        $("bh-now-error").textContent = "Could not read the board's snapshot: " + e.message;
      })
      .finally(function () {
        // Always: a reconnect mid-read drops the answer, never the button (review of C).
        btn.disabled = false;
        btn.setAttribute("aria-busy", "false");
      });
  }
  $("bh-now-btn").onclick = loadNow;
  Lab.onConnect(function () { nowSeq++; clearNow(); $("bh-now-error").hidden = true; });

  renderPicker();
  $("bh-pick").onchange = function () {
    picked = Array.prototype.filter.call($("bh-pick").querySelectorAll("input"), function (i) { return i.checked; })
      .map(function (i) { return i.value; });
    try { localStorage.setItem(PICK_KEY, JSON.stringify(picked)); } catch (e) { /* not kept */ }
    $("bh-pick-count").textContent = picked.length + " chosen";
    if (data) renderChart();
  };
  var resizeTimer = null;
  window.addEventListener("resize", function () {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () { if (data && Lab.tab === "board") renderChart(); }, 150);
  });
  Lab.onTab(function (name) { if (name === "board" && data) renderChart(); });
  var tzSel = $("bh-tz");
  if (tzSel) {
    if (!Array.prototype.some.call(tzSel.options, function (o) { return o.value === tz; })) tz = "UTC";
    tzSel.value = tz;
    tzSel.onchange = function () {
      tz = tzSel.value;
      try { localStorage.setItem(TZ_KEY, tz); } catch (e) { /* not kept: still shown */ }
      // Only what shows a time: the table is left as it is, so an open
      // summary (perhaps a paid call in flight) is not closed (review of F).
      if (data) { renderKpis(); renderFlags(); renderMissionStarts(); renderUpdated(); }
    };
  }
  $("bh-reload").onclick = load;
  $("bh-days").onchange = load;
  $("bh-group").onchange = function () { if (data) { renderChart(); renderTable(); } };
  Lab.onConnect(function () {
    stale = true;
    if (Lab.tab === "board") load();
  });
  Lab.onTab(function (name) {
    if (name === "board" && stale) load();
  });
})();
