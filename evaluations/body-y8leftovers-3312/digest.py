# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.312 (Y8's leftovers) criterion b: one digest per thing that must not move.

Run from the repo root of the tree being measured (before: dev a261e60b,
after: the branch):  python evaluations/body-y8leftovers-3312/digest.py [part ...]

Parts (all by default):
  sweep    3.278's: fs.sweep(3 houses, 40 starts, seed 0), 5,760 runs, and
           fs.pivot_sweep(3 houses, 100 starts, seed 0), 600 runs: sha256 of every
           run's result, and the minimum true clearance G
  tilt     robot/tilt_guard.py dips() over a 41 x 41 attitude grid (at the body's
           half track), and tests/tilt_sweep.py run() on every chassis body over an
           edge, a bump and a reverse (the guard and sim/chassis_tilt.py together)
  chassis  sim/chassis_tilt.py ChassisTilt (BodyParams()) driven over a threshold
           with noise on: pitch, roll, belly load, wheels down, IMU per step
  sim      sim/mock_robot.py: tilt_step clamps, the verbs (exact and rounded) at
           several speeds and durations: their results and final poses
  hazards  the keepout radius explore posts for a hazard (brain/hazards.py)
  dock     control/nogo_store.covers_dock over 400 zones about a dock
"""
import hashlib
import json
import logging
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
    print(f"sweep   {_sha(runs)}  {len(runs)} runs  min true clearance (min_G, cm) "
          f"{min(r['min_G'] for r in runs):.4f}")
    print(f"pivot   {_sha(piv)}  {len(piv)} runs")


def tilt():
    from robot import tilt_guard as tg
    from tests import tilt_sweep as ts
    import inspect
    half = 0.172 / 2          # the Rover's half track, as the guard reads it from its body
    # After 3.312 dips() takes the axles (front x, rear x) from the body; before, HALF_BASE_M.
    extra = ((0.0855, -0.0855),) if len(inspect.signature(tg.dips).parameters) > 3 else ()
    grid = [tg.dips(p * 0.5, r * 0.5, half, *extra) for p in range(-20, 21) for r in range(-20, 21)]
    runs = []
    for args in (ts.edge_args(n=2) + ts.bump_args(n=1) + ts.reverse_args(n=1)):
        runs.append(ts.one(args))
    print(f"tilt    {_sha([grid, runs])}  {len(grid)} attitudes, {len(runs)} sweep runs")


def chassis():
    from sim.chassis_tilt import THRESHOLD, BodyParams, ChassisTilt, Terrain, add_bump
    from sim.maps import build_world
    world = build_world("starter_house")
    add_bump(world, (1.0, 0.5), (1.0, 2.0), **THRESHOLD)
    terrain = Terrain(world, 0.30)
    ch = ChassisTilt(BodyParams(), seed=3, noise=True)
    rows, x = [], 0.6
    for i in range(400):
        x += 0.2 * 0.01
        ch.step(0.01, terrain, x, 1.2, 0.0, 0.2)
        rows.append([ch.truth(), ch.imu_sample()])
    print(f"chassis {_sha(rows)}  {len(rows)} steps, BodyParams {BodyParams()}")


def sim():
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    out = []
    r = MockRobot(build_world("scaled_house"), render=False)
    for d in (10, 25, -50, -10, 70, -90):
        out.append(r.tilt_step(d))
    for exact in (False, True):
        r = MockRobot(build_world("scaled_house"), render=False, exact_verbs=exact)
        for speed, dur in ((50, 0.5), (100, 0.5), (30, 0.8), (20, 0.2), (75, 1.0)):
            out.append(r.drive_forward(speed, dur))
            out.append(r.turn_left(37))
            out.append(r.reverse(speed, dur / 2))
            out.append(r.turn_right(90))
            w = r.world
            out.append([round(w.x, 9), round(w.y, 9), round(w.theta, 9)])
    print(f"sim     {_sha(out)}  {len(out)} answers")


def hazards():
    from brain import hazards as hz
    r = getattr(hz, "KEEPOUT_R_M", None)
    if r is None:
        from robot.body import nominal
        from brain.explore import zone_grow_m
        r = hz.keepout_r_m(zone_grow_m(nominal().footprint))
    print(f"hazards {_sha(r)}  keepout r_m {r!r}")


def dock():
    from control import nogo_store as ns
    dock = {"x_m": 2.0, "y_m": 2.0, "theta": 1.0}
    kw = {}
    import inspect
    if "clear_m" in inspect.signature(ns.covers_dock).parameters:
        from robot.body import nominal
        from world import nogo
        kw = {"clear_m": nogo.dock_clear_m(nominal().footprint)}
    out = []
    for i in range(20):
        for j in range(20):
            x0, y0 = 1.0 + i * 0.05, 1.0 + j * 0.05
            z = {"id": "z1", "x0": x0, "y0": y0, "x1": x0 + 0.3, "y1": y0 + 0.2}
            out.append(ns.covers_dock(z, dock, **kw))
    print(f"dock    {_sha(out)}  {sum(out)} of {len(out)} cover")


if __name__ == "__main__":
    parts = sys.argv[1:] or ["sweep", "tilt", "chassis", "sim", "hazards", "dock"]
    for p in parts:
        globals()[p]()
