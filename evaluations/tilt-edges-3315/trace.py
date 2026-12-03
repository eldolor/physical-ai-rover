# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tilt-edges-3315/trace.py -- 3.315.A's probe: the guard's dip,
sample by sample, at a real edge (a 20 cm drop) and at floor steps up and
down of 0.6-2.0 cm, the guard watching but never tripping (trip 10 m), the
same body, speed and noise seed for each, straight on, forward and reversing,
3.247's four bodies at 0.05-0.3 m/s, `tests/tilt_sweep.py`'s car.

Writes `trace.json` (per run: the rotation centre past the edge cm, the
centre of mass past it cm, front and rear dip cm, the filter's pitch rate
deg/s, the chassis' true pitch deg) and prints, per body and speed: where
the cliff's leading dip crosses 0.6-1.5 cm, where it falls, and each step's
peak leading dip (and the other end's).

    python evaluations/tilt-edges-3315/trace.py [--print]
"""

import json
import logging
import math
import os
import sys
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from robot.tilt_guard import TiltGuard  # noqa: E402
from sim.chassis_tilt import add_bump  # noqa: E402
from sim.grid_world import GridWorld  # noqa: E402
from sim.mock_robot import WHEEL_RADIUS_M, MockRobot  # noqa: E402
from tests import tilt_sweep as ts  # noqa: E402

OUT = os.path.join(HERE, "trace.json")
HEIGHTS_M = (0.006, 0.010, 0.015, 0.020)
LEVELS_CM = (0.6, 0.8, 1.0, 1.2, 1.5)


def trace(args):
    kind, h, body, v, seed, direction = args
    world = GridWorld(ts.layout_of("edge" if kind == "cliff" else "flat"), {"room": set()})
    world.bumps = []
    e = ts.EDGE_Y_M
    if kind == "down":
        add_bump(world, (0.3, e - 1.0), (6.9, e - 1.0), 2.0, h, "carpet")
    if kind == "up":
        add_bump(world, (0.3, e + 1.0), (6.9, e + 1.0), 2.0, h, "carpet")
    world.x, world.y = 3.5 / ts.CELL_M, (e - 0.35) / ts.CELL_M
    world.theta = math.pi / 2 if direction > 0 else -math.pi / 2
    robot = MockRobot(world, render=False, drop_sensor=False, imu_noise=True, imu_seed=seed,
                      body_params=ts.BODIES[body])
    g = TiltGuard(robot, trip_drop_m=10.0)
    car = ts.Car(robot)
    for _ in range(20):
        g.observe()
        car.command(0, 0)
        car.run_period()
    w = direction * v / WHEEL_RADIUS_M
    out = []
    for _ in range(int(0.6 / v / ts.PERIOD_S)):
        g.update(direction)
        att = robot.get_attitude()
        com = robot.com_xy_m()[1] - e
        out.append((round(100 * (world.y * ts.CELL_M - e), 2), round(100 * com, 2),
                    round(100 * g.front_drop, 3), round(100 * g.rear_drop, 3),
                    round(att.get("pitch_rate_dps") or 0, 2),
                    round(math.degrees(robot.chassis.pitch), 3)))
        if kind == "cliff" and (ts._fell(robot, world) or robot.chassis.fallen):
            break
        car.command(w, w)
        car.run_period()
    return list(args), out


def jobs():
    out = []
    for body in ts.BODIES:
        for v in (0.05, 0.1, 0.2, 0.3):
            for d in (1, -1):
                out.append(("cliff", 0, body, v, 0, d))
                for h in HEIGHTS_M:
                    out.append(("down", h, body, v, 0, d))
                    out.append(("up", h, body, v, 0, d))
    return out


def report(res):
    idx = {tuple(a): o for a, o in res}
    for d in (1, -1):
        col = 2 if d > 0 else 3
        s = 1 if d > 0 else -1
        print(f"DIRECTION {d}: the leading end's dip; positions are the rotation centre past "
              f"the edge, cm along the travel")
        for body in ts.BODIES:
            for v in (0.05, 0.1, 0.2, 0.3):
                o = idx[("cliff", 0, body, v, 0, d)]
                cross = {}
                for lv in LEVELS_CM:
                    cross[lv] = next((r[0] * s for r in o if r[col] >= lv), None)
                steps = []
                for h in HEIGHTS_M:
                    od, ou = idx[("down", h, body, v, 0, d)], idx[("up", h, body, v, 0, d)]
                    steps.append(f"dn{h * 100:.1f}:{max(r[col] for r in od):.2f}"
                                 f"/up{max(r[col] for r in ou):.2f}"
                                 f"/other{max(r[5 - col] for r in od):.2f},"
                                 f"{max(r[5 - col] for r in ou):.2f}")
                print(f" {body:8s} v{v}: cliff falls at {o[-1][0] * s:+.1f}, peak "
                      f"{max(r[col] for r in o):.2f}, crosses {cross} | " + " ".join(steps))


def _quiet():
    logging.disable(logging.WARNING)


def main():
    if "--print" not in sys.argv:
        with Pool(os.cpu_count() or 2, initializer=_quiet) as p:
            res = p.map(trace, jobs())
        with open(OUT, "w") as fh:
            json.dump(res, fh)
    report(json.load(open(OUT)))


if __name__ == "__main__":
    main()
