# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.424: the pivots at (9.61, 10.62), beside a chair, in every recorded survey.

`python evaluations/live-surveys-5cm-3424/chair_pivots.py` prints one JSON line
a survey, from `~/picar-traces-3424` (kept on the desktop, not in the
repository). It runs no simulator and no safety code. `truth_*` is the pose the
simulator logged each step against the house as built; `scan_*` is worked out
here from the recorded lidar scans, against the same chassis rectangle; the
scans are recorded to 1 cm and 1 degree, so it is good to about 1 cm: it shows
that the lidar sees the thing, not how near it is.

`center_to_thing_cm` is the least distance from the point the robot turns on.
A corner is HALF_DIAG from that point, so `corner_would_pass_cm` is the room a
corner has as it swings past, whatever the guard does.
"""
import glob
import json
import math
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]

import truth  # noqa: E402
from sim.grid_world import CELL_WALL  # noqa: E402
from tests.footprint_sweep import HALF_LENGTH, HALF_WIDTH, chassis, gap, square  # noqa: E402

RAW = Path(os.path.expanduser("~/picar-traces-3424"))
SPOT, NEAR_M = (9.608, 10.622), 0.10
HALF_DIAG_CM = math.hypot(HALF_LENGTH, HALF_WIDTH) * 30.0
CORNERS = ("front right", "front left", "rear left", "rear right")   # `chassis`'s order
LIDAR_AHEAD_CM, CELL_CM = 4.0, 30.0
ARMS = (("5 cm", "surveys.jsonl"), ("20 cm", "control.jsonl"), ("3.428", None))
ARM_3428 = (  # run, raw folder's stamp, start and end (epoch s): `arm-3428.jsonl` is on that arm's branch
    ("20261225-122214", "20261225-122218", 1798222949.265, 1798224720.512),
    ("20261225-125209", "20261225-125214", 1798224744.609, 1798226498.667),
    ("20261225-132149", "20261225-132154", 1798226525.159, 1798228292.932),
    ("20261225-135145", "20261225-135149", 1798228320.398, 1798230083.498),
    ("20261225-142135", "20261225-142140", 1798230111.056, 1798231878.36))


def surveys():
    for arm, name in ARMS:
        if name is None:
            yield from ((arm, *r) for r in ARM_3428)
            continue
        for line in open(HERE / name):
            r = json.loads(line)
            if r.get("truth"):
                yield arm, r["run"], Path(r["raw"]).name.replace("run-", ""), r["t0"], r["t1"]


def heading(theta):
    return round((math.degrees(theta) + 90) % 360, 1)


def to_cell_cm(x, y, c):
    return math.hypot(max(c[0] - x, 0, x - c[0] - 1), max(c[1] - y, 0, y - c[1] - 1)) * CELL_CM


def closest(x, y, theta, solid):
    """The nearest thing to the chassis: name, cell, cm, and the corner nearest it."""
    body = chassis(x, y, theta)
    c = min((c for c in solid if to_cell_cm(x, y, c) < 90), key=lambda c: gap(body, square(*c)))
    d = [to_cell_cm(px, py, c) for px, py in body]
    k = d.index(min(d))
    return {"thing": solid[c], "cell": list(c), "gap_cm": round(gap(body, square(*c)) * CELL_CM, 2),
            "corner": CORNERS[k], "corner_cm": round(d[k], 2)}


def scan_gap(rec):
    """The least distance from a recorded scan's returns to the chassis, cm
    (bearings clockwise from ahead), and that return's bearing."""
    best = (math.inf, None)
    for i, r in enumerate(rec["r"]):
        if r is None:
            continue
        b = math.radians(rec["a0"] + i * rec["da"])
        ahead, right = LIDAR_AHEAD_CM + r * 100 * math.cos(b), r * 100 * math.sin(b)
        d = math.hypot(max(abs(ahead) - HALF_LENGTH * CELL_CM, 0), max(abs(right) - HALF_WIDTH * CELL_CM, 0))
        best = min(best, (d, rec["a0"] + i * rec["da"]))
    return [round(best[0], 2), best[1]]


def mission(t0, name):
    """The mission folder whose trace starts nearest t0."""
    def start(p):
        return json.loads(open(p).readline())["t"]
    p = min(glob.glob(str(RAW / "brain-state*/missions/*/trace.jsonl")), key=lambda p: abs(start(p) - t0))
    assert abs(start(p) - t0) < 60, (name, p)
    return Path(p).parent


def row(arm, run, raw, t0, t1, world):
    solid = {(i, j): "wall" for j, r in enumerate(world.layout) for i, c in enumerate(r) if c == CELL_WALL}
    walls = dict(solid)
    solid.update(world.objects)
    steps = [r for r in truth.read_steps(RAW / f"{run}-steps.bin") if t0 <= r[0] <= t1]
    evs = [e for e in truth.events(RAW / f"run-{raw}/explore_brain.log") if t0 <= e["at"] <= t1]
    here = [r for r in steps if math.hypot(r[1] * .3 - SPOT[0], r[2] * .3 - SPOT[1]) <= NEAR_M]
    pivots = [p for p in truth.analyse(steps, evs, world, t0, t1)["pivots"]
              if math.hypot(p["x_m"] - SPOT[0], p["y_m"] - SPOT[1]) <= NEAR_M]
    out = {"arm": arm, "run": run, "near_the_spot_s": round(len({int((r[0] - t0) * 2) for r in here}) / 2, 1),
           "pivots_there": [{k: p[k] for k in ("at_s", "to_s", "deg", "x_m", "y_m", "gap_cm")} for p in pivots]}
    if not pivots:
        return out
    p = min(pivots, key=lambda p: p["gap_cm"])
    a, b = t0 + p["at_s"], t0 + p["to_s"]
    turn = [r for r in steps if a - .06 <= r[0] <= b + .06]
    low = min(turn, key=lambda r: closest(*r[1:4], solid)["gap_cm"])
    goal = [e for e in evs if e["event"] == "goal_sent" and e["at"] <= a][-1]
    ended = next((e for e in evs if e["event"] == "goal_ended" and e["at"] > goal["at"]), None)
    verbs = [e for e in evs if e["event"] == "verb" and goal["at"] < e["at"] <= b]
    gx, gy = goal["goal"][0] / .3, goal["goal"][1] / .3
    cw = min(walls, key=lambda c: to_cell_cm(gx, gy, c))
    ct = min(world.objects, key=lambda c: to_cell_cm(gx, gy, c))
    d = mission(t0, run)
    said = {}
    for line in open(d / "robot.jsonl"):
        r = json.loads(line)
        if a - 1 <= r["wall"] <= b + 1:
            m = re.sub(r"[\d.]+cm <", "<", r["detail"])
            q = said.setdefault((r["driver"], m, r["halted"]), {
                "driver": r["driver"], "detail": r["detail"], "halted": r["halted"], "n": 0,
                "from_s": round(r["wall"] - t0, 2)})
            q["n"] += 1
            q["to_s"] = round(r["wall"] - t0, 2)
    center = to_cell_cm(low[1], low[2], tuple(closest(*low[1:4], solid)["cell"]))
    scans = [json.loads(x) for x in open(d / "sensors/scan.jsonl")]
    scans = [r for r in scans if a - .3 <= r["wall"] <= b + .6 and r.get("usable")]
    out["closest"] = {
        "s": [p["at_s"], p["to_s"]], "deg": p["deg"], "turned_by": "a verb" if verbs else "nav2, under its goal",
        "goal": goal["goal"], "goal_kind": goal["kind"], "goal_sent_s": round(goal["at"] - t0, 1),
        "goal_from": goal["pose"], "goal_ended": [round(ended["at"] - t0, 1), ended["state"]] if ended else None,
        "truth_goal_to_wall_cm": round(to_cell_cm(gx, gy, cw), 1),
        "truth_goal_to_thing_cm": [world.objects[ct], round(to_cell_cm(gx, gy, ct), 1)],
        "truth_heading": [heading(turn[0][3]), heading(turn[-1][3])],
        "truth_deg_s": round(abs(p["deg"]) / max(p["to_s"] - p["at_s"], .05), 1),
        "truth_at_start": closest(*turn[0][1:4], solid), "truth_at_least": closest(*low[1:4], solid),
        "center_to_thing_cm": round(center, 2), "corner_would_pass_cm": round(center - HALF_DIAG_CM, 2),
        "server_said": list(said.values()),
        "scan_gap_cm_and_bearing": [[round(r["wall"] - t0, 1), *scan_gap(r)] for r in scans],
        "thing_height_m": (world.object_heights or {}).get(closest(*low[1:4], solid)["thing"])}
    return out


if __name__ == "__main__":
    from sim.maps import build_world
    os.environ["SIM_MAP"] = "home_first_floor_stairs"
    for s in surveys():
        print(json.dumps(row(*s, build_world("home_first_floor_stairs"))), flush=True)
