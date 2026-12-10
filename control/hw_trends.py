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
# within each rollup (hi - lo), summed; the robot server restarting resets
# the counter, which only makes the sum an undercount.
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


def combine(rollups: list, kind: str, rid: str) -> dict:
    """One rollup from several (a mission's parts, a week's days): lowest
    low and highest high with their times, means weighted by count."""
    out = {"kind": kind, "id": rid, "parts": len(rollups), "job": None,
           "start_wall": None, "end_wall": None, "rows": 0, "metrics": {}}
    for r in rollups:
        out["job"] = out["job"] or r.get("job")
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
            c = out["metrics"].get(name)
            if c is None:
                out["metrics"][name] = {"unit": m.get("unit"), "lo": lo, "lo_at": m.get("lo_at"),
                                        "hi": hi, "hi_at": m.get("hi_at"), "mean": mean, "n": n,
                                        "rise": hi - lo}
                continue
            if lo < c["lo"]:
                c["lo"], c["lo_at"] = lo, m.get("lo_at")
            if hi > c["hi"]:
                c["hi"], c["hi_at"] = hi, m.get("hi_at")
            c["mean"] = (c["mean"] * c["n"] + mean * n) / (c["n"] + n)
            c["n"] += n
            c["rise"] += hi - lo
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
                    "at": m.get(f"{mark}_at") if mark in ("lo", "hi") else None})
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


def trends(rollups: Iterable[dict], now: float, days: int) -> dict:
    """The tab's whole answer for the last `days` UTC days up to `now`."""
    first = (dt.datetime.fromtimestamp(now, tz=dt.timezone.utc).date()
             - dt.timedelta(days=days - 1)).strftime("%Y%m%d")
    day_list, parts = [], {}
    for r in rollups:
        if not isinstance(r, dict) or not isinstance(r.get("metrics"), dict):
            continue
        d = day_of(r)
        if d is None or d < first:
            continue
        if r.get("kind") == "day":
            day_list.append(combine([r], "day", r["id"]))
        elif r.get("kind") == "mission":
            parts.setdefault(str(r.get("id")), []).append(r)
    missions = [combine(sorted(p, key=lambda r: r.get("part") or 1), "mission", rid)
                for rid, p in parts.items()]
    missions.sort(key=lambda r: r.get("start_wall") or 0, reverse=True)
    day_list.sort(key=lambda r: r["id"], reverse=True)
    by_week: dict = {}
    for d in day_list:
        by_week.setdefault(iso_week(d["id"]), []).append(d)
    weeks = [combine(v, "week", k) for k, v in sorted(by_week.items(), reverse=True)]
    for w, k in zip(weeks, sorted(by_week, reverse=True)):
        w["days"] = sorted(d["id"] for d in by_week[k])
    period = combine(day_list, "period", f"{first}-")
    return {"days_asked": days, "first_day": first, "days": day_list, "missions": missions,
            "weeks": weeks, "kpis": kpis(period, len(missions)), "flags": flags(day_list, missions)}
