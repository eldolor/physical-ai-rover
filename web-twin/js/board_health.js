// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Anshu Gaind
// web-twin/js/board_health.js -- 3.366.D: the Board health card on Home.
//
// The brain's `GET /metrics` serves the robot's hardware and software
// metrics (tools/jetson/hw_metrics.py writes them each second): each
// metric's value now, its unit, and the low and high water marks of the
// mission or survey running and of the UTC day. This module only declares
// (3.132 Stage 2B's rule): `boardHealthView` turns that answer into the
// card's summary and rows; app.js fetches and draws them. Engineer mode only
// (the user, 2026-12-09).
//
// Everything a server sent is data: names and values reach the page through
// `esc` or as a placeholder of `t`, never as markup.

// Groups in the order the card shows them. A metric goes to the first group
// whose test it passes; one no group claims goes to "other".
export const GROUPS = [
  { key: "temps", test: (n) => n.startsWith("temp.") },
  { key: "power", test: (n) => n.startsWith("power.") },
  { key: "compute", test: (n) => n.startsWith("cpu.") || n.startsWith("gpu.") || n === "load.1m"
                                  || n === "throttle.max" || n.startsWith("fan.") },
  { key: "memory", test: (n) => n.startsWith("mem.") },
  { key: "services", test: (n) => n.startsWith("proc.") },
  { key: "robot", test: (n) => n.startsWith("robot.") },
  { key: "brain", test: (n) => n.startsWith("brain.") || n.startsWith("mission.") },
];

const PREFIXES = ["temp.", "power.", "proc.", "robot.", "brain.", "mission."];

// The row's label: the metric's name without its group's prefix.
export function shortName(name) {
  for (const p of PREFIXES) if (name.startsWith(p)) return name.slice(p.length);
  return name;
}

// A value with its unit, rounded for a phone: one decimal under 100, none
// above; watts from milliwatts; "–" for nothing.
export function num(v, unit) {
  if (v == null || typeof v !== "number" || !isFinite(v)) return "–";
  if (unit === "mW") return (v / 1000).toFixed(2);
  return Math.abs(v) >= 100 || unit === "count" || unit === "state" || unit === "rpm" || unit === "MHz"
    ? String(Math.round(v)) : v.toFixed(1);
}

export function unitText(unit) {
  if (unit === "mW") return " W";
  if (unit === "MHz" || unit === "rpm") return "";       // named by the row (cpu.mhz_max, fan.rpm)
  if (unit === "C") return " °C";
  if (unit === "%") return "%";
  return unit === "count" || unit === "state" || !unit ? "" : " " + unit;
}

export function fmt(v, unit) {
  const n = num(v, unit);
  return n === "–" ? n : n + unitText(unit);
}

// A low-to-high span with the unit once: "48.0–55.5 °C".
export function span(lo, hi, unit) {
  if (num(lo, unit) === "–" && num(hi, unit) === "–") return "";
  return num(lo, unit) + "–" + num(hi, unit) + unitText(unit);
}

function marks(rollup, name) {
  const m = rollup && rollup.metrics && rollup.metrics[name];
  return m ? { lo: m.lo, hi: m.hi } : null;
}

// The hottest temperature a reading carries, as [name, value], or null.
function hottest(now) {
  let best = null;
  for (const n in now) {
    if (n.startsWith("temp.") && typeof now[n] === "number" && (!best || now[n] > best[1])) best = [n, now[n]];
  }
  return best;
}

// The card: `state` (none | stale | live), the summary line (escaped), and
// `groups` [{key, rows: [{name, label, now, mission, day}]}] with every value
// already formatted and escaped: `mission` and `day` are low-to-high spans.
// `inMission` says whether a mission or survey column is drawn.
export function boardHealthView(m, t, esc) {
  if (!m) return null;
  if (m.configured === false) return { state: "none", summary: esc(t("board.none")), groups: [] };
  const now = (m.now && typeof m.now === "object") ? m.now : null;
  if (!now) {
    return { state: "stale", groups: [],
             summary: esc(t("board.unavailable", { why: m.error || "" })) };
  }
  const units = m.units || {};
  const mission = m.mission && m.mission.metrics ? m.mission : null;
  const day = m.day && m.day.metrics ? m.day : null;
  const names = Object.keys(now).sort();
  const groups = GROUPS.map((g) => ({ key: g.key, rows: [] }));
  const other = { key: "other", rows: [] };
  for (const name of names) {
    const unit = units[name];
    const mm = marks(mission, name), dm = marks(day, name);
    const row = { name: esc(name), label: esc(shortName(name)), now: esc(fmt(now[name], unit)),
                  mission: mm ? esc(span(mm.lo, mm.hi, unit)) : "",
                  day: dm ? esc(span(dm.lo, dm.hi, unit)) : "" };
    const i = GROUPS.findIndex((g) => g.test(name));
    (i >= 0 ? groups[i] : other).rows.push(row);
  }
  if (other.rows.length) groups.push(other);
  const hot = hottest(now);
  const parts = [];
  if (hot) parts.push(t("board.hot", { name: esc(shortName(hot[0])), v: esc(fmt(hot[1], "C")) }));
  if (now["power.VDD_IN"] != null) parts.push(t("board.power", { v: esc(fmt(now["power.VDD_IN"], "mW")) }));
  if (now["mem.available"] != null) parts.push(t("board.mem", { v: esc(fmt(now["mem.available"], "MB")) }));
  if (mission && hot) {
    const mk = marks(mission, hot[0]);
    if (mk) parts.push(t("board.missionHigh", { v: esc(fmt(mk.hi, "C")) }));
  }
  let summary = parts.join(" · ");
  const stale = m.stale === true;
  if (stale) summary = t("board.stale", { age: m.age_s == null ? "?" : esc(String(Math.round(m.age_s))) })
                       + (summary ? " · " + summary : "");
  return { state: stale ? "stale" : "live", summary: summary, groups: groups.filter((g) => g.rows.length),
           inMission: !!mission,
           missionLabel: mission ? esc(t(mission.job === "survey" ? "board.colSurvey" : "board.colMission"))
                                 : "" };
}
