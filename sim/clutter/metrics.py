# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
sim/clutter/metrics.py -- 3.369.A: what a clutter run is judged by, and the
tier bars (`docs/plans/ros-alignment/3.369-clutter-threader.md`, "Metrics
per run" and "The tier bars").

`RunMeter` is fed the ground-truth pose after every tick, each step's
action, each new hazard and each named event; `summary()` gives one run's
row. Ground truth from the layout's own shapes, sharing no code with what
it judges: the chassis is the 0.253 x 0.231 m rectangle (written out here),
a contact is the outline within CONTACT_M of an object or a wall, counted
again only after it has been LEAVE_M clear of it (`tests/footprint_sweep.py`'s
rule, as 3.237's judge counts it). Crossable objects are never contacts.

`judge_tier()` reads a tier's rows against its bars. T5 is recorded, never
judged.
"""

import math
import statistics

from sim.clutter import geometry as geo

CHASSIS_L_M, CHASSIS_W_M = 0.253, 0.231
CONTACT_M, LEAVE_M = 0.010, 0.030
TURNS = ("LEFT", "RIGHT")
NOT_STEPS = ("WAIT", "STOP")
BOXED_IN = "boxed_in"
WALL = "wall"

# The bars (written 2026-12-10). success >=, contacts <=, turn share <,
# median path ratio <=, share of runs with a boxed_in event <=.
BARS = {
    "T1": {"success": 0.95, "contacts": 0, "turn_share": 0.30, "path_ratio": 1.4, "boxed_in": 0.02},
    "T2": {"success": 0.90, "contacts": 0, "turn_share": 0.30, "path_ratio": 1.6, "boxed_in": 0.05},
    "T3": {"success": 0.80, "contacts": 0, "turn_share": 0.30, "path_ratio": 1.8, "boxed_in": 0.10},
    "T4": {"success": 0.70, "contacts": 0, "turn_share": 0.30, "path_ratio": 1.8, "boxed_in": 0.10},
}


class RunMeter:
    def __init__(self, layout):
        self.layout = layout
        # Each object by "name#index" (index in `objects`, the target last),
        # so three dumbbells are three, not one.
        every = tuple(layout.objects) + (layout.target,)
        self.all = [(f"{p.name}#{i}", p.shape()) for i, p in enumerate(every)]
        self.solids = [o for o, p in zip(self.all, every) if not p.spec.crossable]
        self.touching = {}                 # index (or WALL) -> in contact now
        self.contacts = 0
        self.contacts_by = {}
        self.closest_m = math.inf
        self.path_m = 0.0
        self._last = None
        self.steps = 0
        self.turns = 0
        self.events = {}
        self.hazards_by = {}

    # ---------- feeding ----------

    def sample(self, x_m: float, y_m: float, theta: float) -> None:
        if self._last is not None:
            self.path_m += math.hypot(x_m - self._last[0], y_m - self._last[1])
        self._last = (x_m, y_m)
        body = geo.rect(x_m, y_m, theta, CHASSIS_L_M, CHASSIS_W_M)
        gaps = [(i, geo.dist(body, s)) for i, (_, s) in enumerate(self.solids)]
        gaps.append((WALL, max(0.0, geo.wall_dist(body, self.layout.width_m, self.layout.depth_m))))
        for key, g in gaps:
            self.closest_m = min(self.closest_m, g)
            was = self.touching.get(key, False)
            if not was and g <= CONTACT_M:
                self.touching[key] = True
                self.contacts += 1
                name = WALL if key == WALL else self.solids[key][0]
                self.contacts_by[name] = self.contacts_by.get(name, 0) + 1
            elif was and g > LEAVE_M:
                self.touching[key] = False

    def sample_world(self, world) -> None:
        """The pose of a grid world drawn by `layout.to_grid_world()` (a wall
        cell around the floor)."""
        self.sample((world.x - 1) * 0.30, (world.y - 1) * 0.30, world.theta)

    def step(self, action: str) -> None:
        if action in NOT_STEPS:
            return
        self.steps += 1
        if action in TURNS:
            self.turns += 1

    def event(self, name: str) -> None:
        self.events[name] = self.events.get(name, 0) + 1

    def hazard(self, x_m: float, y_m: float) -> str:
        """A new hazard at (x, y): counted against the nearest object
        ("name#index"), which it returns."""
        name = min(self.all, key=lambda o: geo.point_dist(x_m, y_m, o[1]))[0] if self.all else WALL
        self.hazards_by[name] = self.hazards_by.get(name, 0) + 1
        return name

    # ---------- the row ----------

    def summary(self, outcome: str, time_s: float, shortest_m: float = None) -> dict:
        ratio = (self.path_m / shortest_m) if shortest_m else None
        return {"success": outcome == "found", "outcome": outcome, "time_s": round(time_s, 1),
                "path_m": round(self.path_m, 3),
                "path_ratio": round(ratio, 3) if ratio is not None else None,
                "contacts": self.contacts, "contacts_by": dict(sorted(self.contacts_by.items())),
                "closest_m": round(self.closest_m, 4) if math.isfinite(self.closest_m) else None,
                "steps": self.steps, "turns": self.turns,
                "turn_share": round(self.turns / self.steps, 3) if self.steps else None,
                "boxed_in": self.events.get(BOXED_IN, 0),
                "hazards": sum(self.hazards_by.values()),
                "hazards_by": dict(sorted(self.hazards_by.items()))}


def judge_tier(rows: list, tier: str) -> dict:
    """A tier's numbers over its runs and, for T1-T4, each bar's verdict.
    The path ratio's median is over the successful runs (a failed run has
    no comparable path); a run with no steps has no turn share and fails
    that bar."""
    n = len(rows)
    ok = [r for r in rows if r.get("success")]
    ratios = [r["path_ratio"] for r in ok if r.get("path_ratio") is not None]
    out = {
        "n": n,
        "success": round(len(ok) / n, 3) if n else None,
        "contacts": sum(r.get("contacts", 0) for r in rows),
        "turn_share_max": max((r["turn_share"] for r in rows if r.get("turn_share") is not None),
                              default=None),
        "path_ratio_median": round(statistics.median(ratios), 3) if ratios else None,
        "boxed_in": round(sum(1 for r in rows if r.get("boxed_in")) / n, 3) if n else None,
    }
    bars = BARS.get(tier)
    if bars is None or not n:
        return {"stats": out, "verdict": None}
    no_share = any(r.get("turn_share") is None for r in rows)
    verdict = {
        "success": out["success"] >= bars["success"],
        "contacts": out["contacts"] <= bars["contacts"],
        "turn_share": not no_share and all(r["turn_share"] < bars["turn_share"] for r in rows),
        "path_ratio": out["path_ratio_median"] is not None and out["path_ratio_median"] <= bars["path_ratio"],
        "boxed_in": out["boxed_in"] <= bars["boxed_in"],
    }
    return {"stats": out, "verdict": verdict}
