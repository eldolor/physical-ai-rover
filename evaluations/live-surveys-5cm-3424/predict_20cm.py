# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.424.C's prediction (2026-12-25): could the shipped goal rules, at the 20 cm
stop, send a goal to the kitchen spot where surveys 1 to 3 had their least gap?

    python evaluations/live-surveys-5cm-3424/predict_20cm.py                     # the prediction, 4 min
    python evaluations/live-surveys-5cm-3424/predict_20cm.py --count ROWS.jsonl  # what a survey did

One light process, no stack. It reads the maps the brain itself recorded in
surveys 1 to 3 (outside git; the first of each survey is the saved map as
loaded, before the robot moved) and runs the brain's own code on them: `reach`,
`find_frontiers` and `ExploreAgent._small_room_goal`. It prints numbers only,
never a map.
"""
import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from scipy import ndimage

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from brain.explore import ExploreAgent, small_room_clearance_m  # noqa: E402
from brain.room_labels import segment  # noqa: E402
from brain.frontier import find_frontiers, pass_clearance_m, reach  # noqa: E402
from control.stream_recorder import unpack_map  # noqa: E402
from robot.body import load_body  # noqa: E402
from tests.rover_geometry import leave_clearance_m  # noqa: E402  (3.45's rule, moved by 3.428)
from world.interface import CELL_FREE, CELL_OCCUPIED  # noqa: E402

RAW = Path.home() / "picar-traces-3424"
MISSIONS = RAW / "brain-state" / "missions"
SPOT, GOAL = (14.29, 5.70), (14.3, 5.82)
NEAR_M = 0.25
FOOT = load_body().footprint


def small_goals(m, pose):
    """Every small-room goal the rule could send on this map, one after another,
    with nothing stood in and nothing set aside. (Each one sent marks the
    regions near it as tried, so another order could send others.) Second: the
    pocket at the spot, (its area m2, how near the spot the rule could stand),
    which `SMALL_ROOM_MIN_M2` alone keeps out."""
    a = object.__new__(ExploreAgent)
    clock = iter(range(0, 10 ** 6, 100))
    sent = []

    def send(gx, gy, now, info, since=None):
        a._small_tried.append((gx, gy))
        sent.append((round(gx, 2), round(gy, 2)))
        return "GOAL", True, ""
    a.__dict__.update(
        _survey=lambda: True, safety=SimpleNamespace(min_distance_cm=20.0, body=load_body()),
        robot=SimpleNamespace(), clock=lambda: next(clock), _small_held=None, _small_at=None,
        _small_none_on=None, _small_off_logged=False, _small_error_logged=False,
        _small_tried=[], _stood=set(), _stood_in=set(), _floor_of=None,
        retry=SimpleNamespace(available=lambda *x, **k: True), _send_small=send)
    leave = leave_clearance_m(20.0, FOOT.length_m)
    rch = reach(m, *pose, clearance_m=leave, pass_m=pass_clearance_m(FOOT))
    while a._small_room_goal(m, {"x_m": pose[0], "y_m": pose[1]}, rch, 0.0) is not None:
        if len(sent) > 60:
            raise RuntimeError("the small-room rule did not run out")
    if a._small_error_logged:
        raise RuntimeError("the small-room cut failed")
    floor = a._floor(m)
    reg = a._small_regions(m, segment(floor)[0], rch).ravel()
    small = reach(m, *pose, clearance_m=small_room_clearance_m(FOOT), pass_m=pass_clearance_m(FOOT))
    off = np.hypot(*(cells_xy(m, small.order) - SPOT).T)
    pocket = None
    for k in np.argsort(off):
        if off[k] > NEAR_M:
            break
        if reg[small.order[k]] >= 0:
            area = float((reg == reg[small.order[k]]).sum()) * m["resolution_m"] ** 2
            pocket = [round(area, 3), round(float(off[k]), 3)]
            break
    return sent, pocket


def cells_xy(m, order):
    w, res = m["width"], m["resolution_m"]
    return np.stack([m["origin_x_m"] + (order % w + 0.5) * res,
                     m["origin_y_m"] + (order // w + 0.5) * res], axis=1)


def at(m, pose):
    """The numbers for one map, the robot at `pose`."""
    res, w, h = m["resolution_m"], m["width"], m["height"]
    cells = np.asarray(m["cells"], dtype=np.int8).reshape(h, w)
    away = ndimage.distance_transform_edt(cells != CELL_OCCUPIED) * res
    i, j = int((GOAL[0] - m["origin_x_m"]) / res), int((GOAL[1] - m["origin_y_m"]) / res)
    out = {"goal_cell_free": bool(cells[j, i] == CELL_FREE), "goal_to_occupied_m": round(float(away[j, i]), 3)}
    for name, stop in (("5cm", 5.0), ("20cm", 20.0)):
        leave = leave_clearance_m(stop, FOOT.length_m)
        rch = reach(m, *pose, clearance_m=leave, pass_m=pass_clearance_m(FOOT))
        xy = cells_xy(m, rch.order)
        fr = [f.goal for f in find_frontiers(m, *pose, clearance_m=leave, reach_map=rch,
                                             pass_m=pass_clearance_m(FOOT))]
        out[name] = {"stops": len(rch),
                     "stop_nearest_goal_m": round(float(np.hypot(*(xy - GOAL).T).min()), 3),
                     "stop_nearest_spot_m": round(float(np.hypot(*(xy - SPOT).T).min()), 3),
                     "frontier_nearest_spot": min(((round(math.dist(g, SPOT), 2), (round(g[0], 2), round(g[1], 2)))
                                                   for g in fr), default=None)}
    sent, out["small_pocket_at_spot"] = small_goals(m, pose)
    out["small_nearest_spot"] = min(((round(math.dist(g, SPOT), 2), g) for g in sent), default=None)
    return out


def count(rows):
    """Per counted survey: the goals that ended with the robot within NEAR_M
    of the spot (the brain's pose), and the seconds it spent there on truth."""
    sys.path.insert(0, str(HERE))
    import lost_time
    import truth
    for r in map(json.loads, Path(rows).read_text().splitlines()):
        if r["status"] != "counted" or "t0" not in r:
            continue
        ev = lost_time.brain_events((RAW / r["raw"] / "explore_brain.log").read_text(errors="replace").splitlines())
        ends = [e["pose"][:2] for _, e in ev if e["event"] == "goal_ended" and (e.get("pose") or [None])[0] is not None]
        steps = [q for q in truth.read_steps(RAW / f"{r['run']}-steps.bin") if r["t0"] <= q[0] <= r["t1"]]
        off = [math.dist((q[1] * 0.3, q[2] * 0.3), SPOT) for q in steps]
        near = sum(b[0] - a[0] for a, b, d in zip(steps, steps[1:], off) if d <= NEAR_M)
        print(json.dumps({"run": r["run"], "arm": r.get("arm", "stop5"),
                          "goals_ended_near": sum(math.dist(e, SPOT) <= NEAR_M for e in ends), "goals": len(ends),
                          "seconds_near": round(near, 1), "nearest_m": round(min(off), 2)}))


def main():
    print("clearances m:", leave_clearance_m(5.0, FOOT.length_m), leave_clearance_m(20.0, FOOT.length_m),
          "small room", small_room_clearance_m(FOOT))
    for d in sorted(MISSIONS.iterdir()):
        recs = [json.loads(p.read_text()) for p in sorted((d / "sensors").glob("map-*.json"))]
        t0 = recs[0]["t"]
        worst = {"20cm": 9e9, "small": 9e9, "frontier": 9e9, "goal_to_occupied": 0.0, "pocket_m2": 0.0}
        for k, r in enumerate(recs):
            m, p = unpack_map(r["map"]), r["pose"]
            if not m.get("usable") or not p.get("usable"):
                continue
            got = at(m, (p["x_m"], p["y_m"]))
            worst["20cm"] = min(worst["20cm"], got["20cm"]["stop_nearest_spot_m"])
            worst["goal_to_occupied"] = max(worst["goal_to_occupied"], got["goal_to_occupied_m"])
            worst["pocket_m2"] = max(worst["pocket_m2"], (got["small_pocket_at_spot"] or [0.0])[0])
            for key, v in (("small", got["small_nearest_spot"]), ("frontier", got["20cm"]["frontier_nearest_spot"])):
                if v:
                    worst[key] = min(worst[key], v[0])
            if k == 0:
                print(d.name[-30:], "saved map, at the dock", m["map_id"], json.dumps(got), flush=True)
        print("  over", len(recs), "maps to", round(recs[-1]["t"] - t0), "s, nearest to the spot, m:", worst, flush=True)


if __name__ == "__main__":
    count(sys.argv[2]) if sys.argv[1:2] == ["--count"] else main()
