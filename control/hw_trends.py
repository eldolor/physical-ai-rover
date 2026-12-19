# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
hw_trends.py

3.367 (docs/plans/ros-alignment/3.367-board-health-tab.md): the board's
metrics rollups (3.366, `tools/jetson/hw_rollup.py`), read back for the Lab
console's Board health tab. Pure: lists of rollup dicts in, plain dicts out;
the walks service reads the store (`control/hw_rollup_routes.py`).

A rollup holds, per metric, its low and high water marks with their times,
its mean and its count. Combining rollups (a mission's parts, a week's days)
keeps the lowest low and the highest high with their times and weights the
means by their counts. Nothing here blends a percentile: there are none.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Iterable, Optional

DAY_RE = re.compile(r"^\d{8}$")
# The board's mission ids begin with their UTC start, e.g. 20261210t050211...
MISSION_DAY_RE = re.compile(r"^(\d{8})t", re.IGNORECASE)

# The KPI tiles: (key, metric, mark, label). `rise` is a counter's growth
# within each rollup (hi - lo), summed. A rollup in which the counter went
# back (a robot server restart) has no known rise: it is left out and
# counted in `resets`, never read as hi - lo (`_rise`).
KPIS = (
    ("tj_hi", "temp.tj", "hi", "Hottest tj"),
    ("vdd_in_hi", "power.VDD_IN", "hi", "Peak VDD_IN"),
    ("vdd_in_mean", "power.VDD_IN", "mean", "Mean VDD_IN"),
    ("mem_available_lo", "mem.available", "lo", "Lowest memory available"),
    ("robot_rss_hi", "proc.robot.rss", "hi", "Peak robot RSS"),
    ("brain_rss_hi", "proc.brain.rss", "hi", "Peak brain RSS"),
    ("late_ticks_rise", "robot.wheel.late_ticks", "rise", "Late wheel ticks"),
    ("throttle_hi", "throttle.max", "hi", "Throttle state"),
)

# The rule-based flags. Each: (key, metric, mark, test, threshold, source).
# `rss_growth` compares a day's high with the highest of the 7 days before.
FLAGS = (
    ("mem_low", "mem.available", "lo", "<", 500.0,
     "3.136's MemAvailable floor (500 MB)"),
    ("late_ticks", "robot.wheel.late_ticks", "rise", ">", 0.0,
     "any late wheel tick (3.136 P4)"),
    ("throttled", "throttle.max", "hi", ">", 0.0,
     "any throttle or alert cooling state above 0"),
    ("tj_hot", "temp.tj", "hi", ">=", 80.0,
     "chosen in 3.367 as a starting value, not from a datasheet"),
)
RSS_GROWTH = 0.20               # chosen in 3.367 as a starting value
RSS_METRICS = ("proc.robot.rss", "proc.brain.rss", "proc.ros.rss", "proc.local_vlm.rss")


def _num(v) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _rise(m: dict, lo: float, hi: float) -> Optional[float]:
    """A counter's rise over one rollup: high minus low, when the low came
    no later than the high. A low after the high means the counter went
    back (the robot server restarted): its rise is unknown, and hi - lo
    would count the old run's total as new (review of 3.367)."""
    if hi == lo:
        return 0.0
    lo_at, hi_at = _num(m.get("lo_at")), _num(m.get("hi_at"))
    if lo_at is not None and hi_at is not None and lo_at > hi_at:
        return None
    return hi - lo


def source_of(rollups: list) -> str:
    """`logger`, `reconstructed` (every part rebuilt from older logs, 3.367.E)
    or `mixed`. A rollup with no `source`, as the logger writes, is the logger's;
    a combined one (a week's days) carries its own."""
    kinds = {r.get("source") or "logger" for r in rollups}
    if not kinds:
        return "logger"
    return kinds.pop() if len(kinds) == 1 else "mixed"


def combine(rollups: list, kind: str, rid: str) -> dict:
    """One rollup from several (a mission's parts, a week's days): lowest
    low and highest high with their times, means weighted by count. `rise`
    sums each part's known rise; `resets` counts the parts whose counter
    went back, whose rise is left out."""
    out = {"kind": kind, "id": rid, "parts": len(rollups), "job": None,
           "start_wall": None, "end_wall": None, "rows": 0, "metrics": {},
           "source": source_of(rollups), "outcome": None,
           "open": any(r.get("open") is True for r in rollups)}   # 3.367.G: still being written
    for r in rollups:
        out["job"] = out["job"] or r.get("job")
        out["outcome"] = r.get("outcome") or out["outcome"]    # the last part's
        s, e = _num(r.get("start_wall")), _num(r.get("end_wall"))
        if s is not None and (out["start_wall"] is None or s < out["start_wall"]):
            out["start_wall"] = s
        if e is not None and (out["end_wall"] is None or e > out["end_wall"]):
            out["end_wall"] = e
        out["rows"] += int(r.get("rows") or 0)
        for name, m in (r.get("metrics") or {}).items():
            lo, hi, mean, n = _num(m.get("lo")), _num(m.get("hi")), _num(m.get("mean")), m.get("n")
            if lo is None or hi is None or mean is None or not isinstance(n, int) or n <= 0:
                continue
            if "rise" in m:
                # Already combined (a day of parts inside a week): keep its
                # rise and resets; hi - lo across parts would misread them (review of F).
                rise, resets = _num(m.get("rise")) or 0.0, int(m.get("resets") or 0)
            else:
                one = _rise(m, lo, hi)
                rise, resets = one or 0.0, int(one is None)
            c = out["metrics"].get(name)
            if c is None:
                out["metrics"][name] = {"unit": m.get("unit"), "lo": lo, "lo_at": m.get("lo_at"),
                                        "hi": hi, "hi_at": m.get("hi_at"), "mean": mean, "n": n,
                                        "rise": rise, "resets": resets}
                continue
            if lo < c["lo"]:
                c["lo"], c["lo_at"] = lo, m.get("lo_at")
            if hi > c["hi"]:
                c["hi"], c["hi_at"] = hi, m.get("hi_at")
            c["mean"] = (c["mean"] * c["n"] + mean * n) / (c["n"] + n)
            c["n"] += n
            c["rise"] += rise
            c["resets"] += resets
    for c in out["metrics"].values():
        c["mean"] = round(c["mean"], 3)
        c["rise"] = round(c["rise"], 3)
    return out


def iso_week(day_id: str) -> str:
    d = dt.date(int(day_id[:4]), int(day_id[4:6]), int(day_id[6:8]))
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def day_of(rollup: dict) -> Optional[str]:
    """A rollup's UTC day: a day rollup's id, a mission's start."""
    if rollup.get("kind") == "day" and DAY_RE.match(str(rollup.get("id"))):
        return rollup["id"]
    s = _num(rollup.get("start_wall"))
    if s is not None:
        return dt.datetime.fromtimestamp(s, tz=dt.timezone.utc).strftime("%Y%m%d")
    m = MISSION_DAY_RE.match(str(rollup.get("id") or ""))
    return m.group(1) if m else None


def _mark(r: dict, metric: str, mark: str) -> Optional[float]:
    m = (r.get("metrics") or {}).get(metric)
    if not m:
        return None
    if mark == "rise":
        return m.get("rise", (m["hi"] - m["lo"]) if "hi" in m and "lo" in m else None)
    return _num(m.get(mark))


def kpis(rollup: dict, missions: int) -> list:
    out = []
    for key, metric, mark, label in KPIS:
        m = (rollup.get("metrics") or {}).get(metric) or {}
        out.append({"key": key, "label": label, "metric": metric, "mark": mark,
                    "value": _mark(rollup, metric, mark), "unit": m.get("unit"),
                    "at": m.get(f"{mark}_at") if mark in ("lo", "hi") else None,
                    "resets": m.get("resets", 0) if mark == "rise" else 0})
    out.append({"key": "missions", "label": "Missions and surveys", "metric": None,
                "mark": None, "value": missions, "unit": "count", "at": None})
    return out


def _test(v: float, op: str, t: float) -> bool:
    return {"<": v < t, ">": v > t, ">=": v >= t}[op]


def flags(days: list, missions: list) -> list:
    """Every flag that fires, on each day and each mission; newest first."""
    out = []
    for scope, rollups in (("mission", missions), ("day", days)):
        for r in rollups:
            for key, metric, mark, op, threshold, source in FLAGS:
                v = _mark(r, metric, mark)
                if v is not None and _test(v, op, threshold):
                    out.append({"flag": key, "scope": scope, "id": r["id"], "metric": metric,
                                "mark": mark, "value": v, "threshold": threshold, "test": op,
                                "source": source, "at": (r["metrics"][metric].get(f"{mark}_at")
                                                         if mark in ("lo", "hi") else r.get("end_wall"))})
    def date(r):
        i = r["id"]
        return dt.date(int(i[:4]), int(i[4:6]), int(i[6:8]))
    dated = [r for r in days if DAY_RE.match(str(r.get("id")))]
    for r in dated:
        d = date(r)
        before = [b for b in dated if 1 <= (d - date(b)).days <= 7]   # calendar days, not rows
        for metric in RSS_METRICS:
            v = _mark(r, metric, "hi")
            prev = [p for p in (_mark(b, metric, "hi") for b in before) if p is not None]
            if v is None or not prev:
                continue
            top = max(prev)
            if top > 0 and v > top * (1 + RSS_GROWTH):
                out.append({"flag": "rss_growth", "scope": "day", "id": r["id"], "metric": metric,
                            "mark": "hi", "value": v, "threshold": round(top * (1 + RSS_GROWTH), 1),
                            "test": ">", "source": "20% over the 7 days before (chosen in 3.367)",
                            "at": r["metrics"][metric].get("hi_at")})
    out.sort(key=lambda f: (f.get("at") or 0), reverse=True)
    return out


def now_checks(metrics: dict) -> list:
    """3.387.C: the FLAGS rules on one live snapshot (`metrics` name ->
    [value, unit]). A rule on a low or a high tests the value now; a rise
    (late ticks) needs a period, so it is not tested here. Each rule is
    `pass`, `fail` or `no_data`, with the same label the Checks panel shows."""
    out = []
    for key, metric, mark, op, threshold, source in FLAGS:
        if mark not in ("lo", "hi"):
            continue
        v = metrics.get(metric)
        v = _num(v[0]) if isinstance(v, (list, tuple)) and v else None
        out.append({"key": key, "label": _check_label(key, threshold), "metric": metric,
                    "test": op, "threshold": threshold, "source": source, "value": v,
                    "status": "no_data" if v is None else ("fail" if _test(v, op, threshold) else "pass")})
    return out


BASELINE_DAYS = 7               # rss_growth's look-back, read before the window

def _check_label(key: str, threshold: Optional[float]) -> str:
    """Built from the rule's own threshold, so the two cannot disagree (review of H)."""
    t = "" if threshold is None else f"{threshold:g}"
    return {"mem_low": f"Memory available stays at or above {t} MB",
            "late_ticks": "No late wheel ticks",
            "throttled": "No throttling",
            "tj_hot": f"tj stays under {t} C",
            "rss_growth": f"No service's memory grows over {RSS_GROWTH:.0%} in a week"}[key]


def _failed(flags: list) -> dict:
    """Distinct periods per scope: one event in a mission is one mission
    and one day, never "2" (review of H)."""
    return {scope: len({f["id"] for f in flags if f["scope"] == scope}) for scope in ("mission", "day")}


def checks(days: list, missions: list, flagged: list, baseline: list = ()) -> list:
    """3.367.H: every rule, passed or not, over the window's days and
    missions: its threshold and source, the worst value seen (lowest for a
    `<` rule, highest otherwise) and where, and `pass`, `fail` or `no_data`."""
    out = []
    for key, metric, mark, op, threshold, source in FLAGS:
        seen = []
        for scope, rollups in (("mission", missions), ("day", days)):
            for r in rollups:
                v = _mark(r, metric, mark)
                if v is not None:
                    seen.append((v, scope, r["id"]))
        worst = (min if op == "<" else max)(seen, key=lambda s: s[0]) if seen else None
        failed = _failed([f for f in flagged if f["flag"] == key])
        out.append({"key": key, "label": _check_label(key, threshold), "metric": metric, "mark": mark,
                    "test": op, "threshold": threshold, "source": source,
                    "worst": None if worst is None else {"value": worst[0], "scope": worst[1], "id": worst[2]},
                    "checked": len(seen), "failed": failed,
                    "status": "no_data" if not seen else "fail" if any(failed.values()) else "pass"})
    growth = [f for f in flagged if f["flag"] == "rss_growth"]
    # Checked only where flags() could compare: a day with an RSS high and
    # one in the 7 calendar days before it (review of H: "Passed" on a first day).
    def date(r):
        i = r["id"]
        return dt.date(int(i[:4]), int(i[4:6]), int(i[6:8]))
    dated = [r for r in list(days) + list(baseline) if DAY_RE.match(str(r.get("id")))]
    checked = 0
    for r in days:
        if not DAY_RE.match(str(r.get("id"))):
            continue
        before = [b for b in dated if 1 <= (date(r) - date(b)).days <= 7]
        if any(_mark(r, m, "hi") is not None and any(_mark(b, m, "hi") is not None for b in before)
               for m in RSS_METRICS):
            checked += 1
    top = max(growth, key=lambda f: f["value"] / f["threshold"] if f["threshold"] > 0 else float("inf")) if growth else None
    failed = _failed(growth)
    out.append({"key": "rss_growth", "label": _check_label("rss_growth", None), "metric": "proc.*.rss",
                "mark": "hi", "test": ">", "threshold": None,
                "source": f"{RSS_GROWTH:.0%} over the 7 days before (chosen in 3.367)",
                "worst": None if top is None else {"value": top["value"], "scope": "day", "id": top["id"],
                                                   "metric": top["metric"]},
                "checked": checked, "failed": failed,
                "status": "fail" if growth else "pass" if checked else "no_data"})
    return out


OPEN_STALE_S = 1800     # 3.367.G: three of the logger's 600 s periods with no newer copy


def closed_first(rollups: Iterable[dict], now: float) -> list:
    """An open copy (`open: true`, 3.367.G) is dropped where the closed copy
    of the same kind, id and part exists. One not refreshed for OPEN_STALE_S
    (a logger that stopped) is kept, its data as it was, but no longer open."""
    rollups = [r for r in rollups if isinstance(r, dict)]
    closed = {(r.get("kind"), str(r.get("id")), r.get("part") or 1)
              for r in rollups if r.get("open") is not True}
    out = []
    for r in rollups:
        if r.get("open") is True:
            if (r.get("kind"), str(r.get("id")), r.get("part") or 1) in closed:
                continue
            end = _num(r.get("end_wall"))
            if end is None or now - end > OPEN_STALE_S:
                r = {**r, "open": False, "unfinished": True}
        out.append(r)
    return out


def trends(rollups: Iterable[dict], now: float, days: int) -> dict:
    """The tab's whole answer for the last `days` UTC days up to `now`.
    Pass the BASELINE_DAYS before the window too: they are never listed,
    only used so a window's first days get rss_growth's full look-back, the
    same in a 14-day view as in a 90-day one (review of 3.367)."""
    today = dt.datetime.fromtimestamp(now, tz=dt.timezone.utc).date()
    first = (today - dt.timedelta(days=days - 1)).strftime("%Y%m%d")
    base_first = (today - dt.timedelta(days=days - 1 + BASELINE_DAYS)).strftime("%Y%m%d")
    day_parts, base_parts, parts = {}, {}, {}
    rollups = closed_first(rollups, now)
    for r in rollups:
        if not isinstance(r, dict) or not isinstance(r.get("metrics"), dict):
            continue
        if r.get("kind") == "day" and not DAY_RE.match(str(r.get("id"))):
            continue                              # review: a bad id took the whole tab down
        d = day_of(r)
        if d is None or d < base_first:
            continue
        if d < first:
            if r.get("kind") == "day":
                base_parts.setdefault(r["id"], []).append(r)
            continue
        if r.get("kind") == "day":
            # A day's parts (the logger's part 1, a rebuilt stretch's 900, 3.367.F)
            # are one day, as a mission's are one mission.
            day_parts.setdefault(r["id"], []).append(r)
        elif r.get("kind") == "mission":
            parts.setdefault(str(r.get("id")), []).append(r)
    def by_part(p):
        return sorted(p, key=lambda r: r.get("part") or 1)
    day_list = [combine(by_part(p), "day", rid) for rid, p in day_parts.items()]
    baseline = [combine(by_part(p), "day", rid) for rid, p in base_parts.items()]
    missions = [combine(by_part(p), "mission", rid) for rid, p in parts.items()]
    missions.sort(key=lambda r: r.get("start_wall") or 0, reverse=True)
    day_list.sort(key=lambda r: r["id"], reverse=True)
    by_week: dict = {}
    for d in day_list:
        by_week.setdefault(iso_week(d["id"]), []).append(d)
    weeks = [combine(v, "week", k) for k, v in sorted(by_week.items(), reverse=True)]
    first_date = dt.date(int(first[:4]), int(first[4:6]), int(first[6:8]))
    for w, k in zip(weeks, sorted(by_week, reverse=True)):
        w["days"] = sorted(d["id"] for d in by_week[k])
        # The window cut this week's start: its marks are of the days shown.
        monday = dt.date.fromisocalendar(int(k[:4]), int(k[6:]), 1)
        w["partial"] = monday < first_date
    period = combine(day_list, "period", f"{first}-")
    in_window = {d["id"] for d in day_list}
    flagged = [f for f in flags(day_list + baseline, missions)
               if f["scope"] == "mission" or f["id"] in in_window]
    return {"days_asked": days, "first_day": first, "days": day_list, "missions": missions,
            "weeks": weeks, "kpis": kpis(period, len(missions)), "flags": flagged,
            "checks": checks(day_list, missions, flagged, baseline)}
