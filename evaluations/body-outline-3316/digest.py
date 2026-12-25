# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.316 criterion b: one digest per consumer of an outline-derived margin.

Run from the repo root of the tree being measured (before: dev, after: the
branch):  python evaluations/body-outline-3316/digest.py [part ...]

Parts (all by default):
  frontier  brain/frontier.py reach / find_frontiers / find_view_gaps and
            brain/dock.py home_path_m on the maps a short explore mission
            leaves in four houses, at fixed starts, with the clearances explore
            and the dock use (GOAL_CLEARANCE_M / PASS_CLEARANCE_M before; the
            body's after)
  explore   tests/procthor_sweep.run_house over usable ProcTHOR houses 0-9
            (explore end to end through MissionRunner), plus each run's sent goals
  pivot     tests/drop_sweep.turn_run over turn_args(40): the drop guard's
            pivot check on the wheel loop (PIVOT_GAP_CM)
  wedge     the spot sets robot/wedge_watch.SpotBook posts for a fixed series
            of wedges (SPOT_R_M), at the radius the robot server gives it
  backoff   tests/tilt_sweep.py one() over its edge (n=3), bump (n=1) and reverse
            (n=1) runs: the tilt guard's trip and back-off (BACKOFF_M), added
            after 3.312 landed (before: dev f3fca8a6)
"""
import hashlib
import inspect
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
logging.disable(logging.CRITICAL)


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=repr).encode()).hexdigest()


def _rover():
    from robot.body import nominal
    return nominal().footprint


def _clearances():
    from brain import frontier as fr
    if hasattr(fr, "GOAL_CLEARANCE_M"):
        return fr.GOAL_CLEARANCE_M, fr.PASS_CLEARANCE_M
    fp = _rover()
    return fr.goal_clearance_m(fp), fr.pass_clearance_m(fp)


def _maps():
    from sim.maps import build_world
    from tests.test_explore import _mission
    out = []
    for house in ("starter_house", "scaled_house", "home_first_floor", "complex_house"):
        runner, _, grid = _mission(house=house, max_steps=40)
        out.append((house, runner.world.get_map(), grid))
    return out


def frontier():
    import random
    from brain import dock as dk
    from brain import frontier as fr
    from tests.rover_geometry import leave_clearance_m      # 3.45's rule, moved by 3.428
    goal, pas = _clearances()
    fp = _rover()
    leave = leave_clearance_m(20.0, fp.length_m)
    rows = []
    for house, m, grid in _maps():
        rng = random.Random(house)
        free = [i for i, c in enumerate(m["cells"]) if c == fr.CELL_FREE]
        res, w = m["resolution_m"], m["width"]
        for k in range(12):
            i = free[rng.randrange(len(free))]
            x = m["origin_x_m"] + (i % w + 0.5) * res
            y = m["origin_y_m"] + (i // w + 0.5) * res
            r = fr.reach(m, x, y, clearance_m=leave, pass_m=pas)
            rg = fr.reach(m, x, y, clearance_m=goal, pass_m=pas)
            fs = fr.find_frontiers(m, x, y, clearance_m=leave, reach_map=r)
            vg = fr.find_view_gaps(m, x, y, set(), clearance_m=leave, reach_map=r)
            j = free[rng.randrange(len(free))]
            hx = m["origin_x_m"] + (j % w + 0.5) * res
            hy = m["origin_y_m"] + (j // w + 0.5) * res
            dock = {"x_m": x, "y_m": y, "theta": 0.0}
            kw = {}
            if "pass_m" in inspect.signature(dk.home_path_m).parameters:
                kw = {"pass_m": pas}
            hp = dk.home_path_m(m, dock, hx, hy, **kw)
            rows.append([house, k, len(r), r.dist.tolist()[:50], float(r.dist.sum()),
                         len(rg), [(f.goal, len(f.cells)) for f in fs],
                         [(g.goal, round(g.area_m2, 6)) for g in vg], hp])
    print(f"frontier {_sha(rows)}  {len(rows)} starts, goal {goal!r} pass {pas!r}")


def explore():
    from sim.maps.procthor import usable
    from tests import procthor_sweep as ps
    rows = []
    for i in usable()[:10]:
        row = ps.run_house(i)
        rows.append(row)
    print(f"explore  {_sha(rows)}  {len(rows)} houses: "
          f"{[(r['index'], r['outcome'], r.get('goals')) for r in rows]}")


def pivot():
    from tests import drop_sweep as ds
    rows = [ds.turn_run(a) for a in ds.turn_args(40)]
    refused = sum(1 for r in rows if r.get("refused_first"))
    print(f"pivot    {_sha(rows)}  {len(rows)} runs, {refused} refused first")


def wedge():
    from robot import wedge_watch as ww
    # 3.325: spot_r_m / spot_ahead take the body's ahead (`spot_ahead_m`,
    # the Rover's 0.30 m, SPOT_AHEAD_M's value), so this part still runs.
    ahead = ww.spot_ahead_m(_rover()) if hasattr(ww, "spot_ahead_m") else None
    kw = {} if ahead is None else {"ahead_m": ahead}
    if hasattr(ww, "SPOT_R_M"):
        book = ww.SpotBook()
    else:
        book = ww.SpotBook(r_m=ww.spot_r_m(_rover(), **kw))
    out = []
    for k in range(12):
        x, y = ww.spot_ahead(0.1 * k, 0.05 * k * k % 1.0, 30.0 * k, **kw)
        out.append(book.add(10.0 * k, x, y, session="s"))
    print(f"wedge    {_sha(out)}  {len(out)} adds, r {out[0][0]['r_m']!r}")


def backoff():
    from tests import tilt_sweep as ts
    runs = [ts.one(a) for a in (ts.edge_args(n=3) + ts.bump_args(n=1) + ts.reverse_args(n=1))]
    print(f"backoff  {_sha(runs)}  {len(runs)} sweep runs")


if __name__ == "__main__":
    parts = sys.argv[1:] or ["frontier", "explore", "pivot", "wedge", "backoff"]
    for p in parts:
        globals()[p]()
