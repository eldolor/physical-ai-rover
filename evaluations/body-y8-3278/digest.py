# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.278 (Y8) criterion c: one digest per thing that must not move.

Run from the repo root of the tree being measured (before: dev 1769fcf6,
after: the branch):  python evaluations/body-y8-3278/digest.py [part ...]

Parts (all by default):
  sweep    fs.sweep(starter, scaled, home_first_floor; 40 starts; seed 0) --
           = demo_footprint_sweep, 5,760 runs -- and fs.pivot_sweep(same, 100
           starts, seed 0), 600 runs: sha256 of every run's result (Y7's method)
  cone     path_zone_indices() over 5 grid shapes x 6 FOVs x 7 pans and the
           corridor rule over 2,080 body-frame points (Y7's criterion f grid)
  missions the in-process mission sweep: the frontier policy (brain/agent.py's
           in-process SafetyController, the D-7 edge) and the explore policy
           (FakeNav), each in four houses, as tests/test_mission_ends.py runs
           them (MockRobot, MockWorld, sim clock): outcome, steps, final pose,
           sim time per mission
Prints one line per part: its sha256 and a short summary.
"""
import hashlib
import json
import logging
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
logging.disable(logging.CRITICAL)


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=repr).encode()).hexdigest()


def sweep():
    from tests import footprint_sweep as fs
    houses = ("starter_house", "scaled_house", "home_first_floor")
    runs = fs.sweep(houses, 40, 0)
    piv = fs.pivot_sweep(houses, 100, 0)
    g = min(r["G"] for r in runs) if runs and "G" in runs[0] else None
    print(f"sweep  {_sha(runs)}  {len(runs)} runs  min G {g}")
    gp = min(r.get("G", math.inf) for r in piv) if piv else None
    print(f"pivot  {_sha(piv)}  {len(piv)} runs  min G {gp}")


def cone():
    from robot import safety
    out = []
    for rows, cols in ((1, 8), (8, 8), (4, 16), (1, 64), (1, 360)):
        for fov in (None, 45.0, 60.0, 73.0, 120.0, 360.0):
            for pan in (None, -40.0, -15.0, 0.0, 7.5, 20.0, 90.0):
                out.append(safety.path_zone_indices(rows, cols, fov, pan))
    pts = []
    for i in range(52):
        for j in range(40):
            along, lat = -10.0 + i * 1.3, j * 0.9
            pts.append(safety._corridor_room(along, lat))
    print(f"cone   {_sha([out, pts])}  {len(out)} cone cases, {len(pts)} corridor points")


def missions():
    from brain.memory import MissionMemory  # noqa: F401 (import order as the tests)
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from tests.test_explore import FakeNav
    rows = []
    for policy in ("frontier", "explore"):
        for house in ("starter_house", "scaled_house", "home_first_floor", "complex_house"):
            grid = build_world(house)
            robot = MockRobot(grid, render=False)
            kw = dict(navigator=FakeNav(robot)) if policy == "explore" else {}
            runner = MissionRunner(robot, target_object="purple elephant", policy=policy,
                                   world=MockWorld(grid), mission_time_limit_s=300,
                                   clock=lambda g=grid: g.sim_time, idle=robot.pass_time, **kw)
            runner.start()
            ticks = 0
            while runner.tick():
                ticks += 1
                if ticks > 20000:
                    break
            runner.report_done.wait(10)
            s = runner.status()
            rows.append({"policy": policy, "house": house, "outcome": s["outcome"],
                         "steps": s.get("step"), "ticks": ticks,
                         "pose": [round(grid.x, 6), round(grid.y, 6),
                                  round(grid.theta, 6)],
                         "sim_time": round(grid.sim_time, 6)})
    print(f"mission {_sha(rows)}  " + "; ".join(
        f"{r['policy'][:4]}/{r['house'][:7]} {r['outcome']} {r['steps']}" for r in rows))


if __name__ == "__main__":
    parts = sys.argv[1:] or ["sweep", "cone", "missions"]
    for p in parts:
        globals()[p]()
