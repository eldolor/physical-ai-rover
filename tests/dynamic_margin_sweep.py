# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.430: the margin that follows the room, judged on ground truth.

`tests/footprint_sweep.py`'s chassis, houses and truth, which share no code with
the vet. Arms on the same starts: F20 (flat 20), F5 (flat 5), DYN (20, the setting
on). The loop is the wheel loop's two calls; `revet` hands the vet its own last
setpoint back, as the robot server does, instead of a caller that sends again.

    python -m tests.dynamic_margin_sweep [starts per house] [out.json]
"""

import collections
import json
import math
import multiprocessing as mp
import sys

from robot.safety import SafetyController, SafetyViolation
from sim.maps import build_world
from sim.mock_robot import MockRobot, TRACK_WIDTH_M, WHEEL_RADIUS_M
from tests import footprint_sweep as fs

ARMS = {"F20": (20.0, False), "F5": (5.0, False), "DYN": (20.0, True)}
HOUSES = ("starter_house", "scaled_house", "home_first_floor", "complex_house")
SPEEDS = (0.1, 0.2, 0.3, 0.6)          # criterion 5, and nav2's 0.20 (condition 3)
REST_S = 30.0
STOP_TICKS = 24                        # at rest this long (1.2 s): over the earning


def controller(robot, arm):
    line, on = ARMS[arm]
    s = SafetyController(robot, line, dynamic_margin=on)
    clock = [0.0]
    if on:
        s.tight.clock = lambda: clock[0]

        def wait(dt):                      # simulated time: movers walk on
            clock[0] += dt
            robot.world.advance_time(dt)
        s.settle_sleep = wait
    return s, clock


def open_truth(world):
    """Bar 7's open room, off the layout alone: at most one obstacle (touching
    cells are one) within 1 m, and nothing narrower than 60 cm to pass."""
    cells = {(int(B[0][0]), int(B[0][1])) for B in fs.occupied_near(world, world.x, world.y, 4.5)
             if fs._point_square(world.x, world.y, B) * fs.CELL_CM <= 100.0}
    left = set(cells)
    groups = 0
    while left:
        groups += 1
        todo = [left.pop()]
        while todo:
            cx, cy = todo.pop()
            for n in [(cx + i, cy + j) for i in (-1, 0, 1) for j in (-1, 0, 1)]:
                if n in left:
                    left.discard(n)
                    todo.append(n)
    if groups > 1:
        return False
    c, s = math.cos(world.theta), math.sin(world.theta)
    sides = {1: 99.0, -1: 99.0}
    for cx, cy in cells:
        for px, py in ((cx, cy), (cx + 1, cy), (cx, cy + 1), (cx + 1, cy + 1)):
            dx, dy = (px - world.x) * fs.CELL_CM, (py - world.y) * fs.CELL_CM
            if abs(dx * c + dy * s) <= 55.0:
                y = -dx * s + dy * c
                sides[1 if y > 0 else -1] = min(sides[1 if y > 0 else -1], abs(y))
    return sides[1] + sides[-1] >= 60.0


def run(arm, house, x, y, heading, direction=+1, speed=0.1, lidar=False, omega=0.0,
        revet=False, run_s=REST_S):
    world = build_world(house)
    world.x, world.y, world.theta = x, y, math.radians(heading)
    robot = MockRobot(world, render=False)
    sensed = fs._LidarTimed(robot) if lidar else robot
    safety, clock = controller(sensed, arm)
    v, half = direction * speed, omega * TRACK_WIDTH_M / 2.0
    ask = ((v - half) / WHEEL_RADIUS_M, (v + half) / WHEEL_RADIUS_M)
    T0, G0, _ = fs.truth(world, direction)
    r = {"arm": arm, "house": house, "x": x, "y": y, "h": heading, "dir": direction,
         "speed": speed, "lidar": lidar, "omega": omega, "revet": revet, "T0": T0, "G0": G0,
         "open_truth": open_truth(world), "min_G": G0, "blocked": 0, "vets": 0, "tight": 0,
         "slowed": 0, "refused": 0, "longest_refusal_s": 0.0, "flips": 0, "travel": 0.0,
         "travel_3s": 0.0, "rest_s": run_s, "T_open": math.inf, "T_10": math.inf,
         "T_5": math.inf, "moved_5": 0, "tight_start": False}
    was, still, cmd = None, 0, ask
    for i in range(int(run_s / fs.PERIOD_S)):
        if lidar:
            sensed.record(None)
        left, right, _why = safety.vet_wheel_velocity(*(cmd if revet else ask), revet=revet)
        tight = bool(safety.tight and safety.tight.tight)
        r["vets"] += 1
        r["tight"] += tight
        r["flips"] += was is not None and tight != was
        if i == 0:
            r["tight_start"] = tight
        was = tight
        robot.set_wheel_velocity(left, right)
        out = robot.step(fs.PERIOD_S)
        clock[0] += fs.PERIOD_S
        got = abs(left + right) / 2.0 * WHEEL_RADIUS_M
        moved = abs(out["moved_m"]) * 100.0
        r["blocked"] += bool(out["blocked"])
        r["slowed"] += 1e-9 < got < speed - 1e-9
        r["refused"] += got <= 1e-9
        r["travel"] += moved
        if (i + 1) * fs.PERIOD_S <= 3.0 + 1e-9:
            r["travel_3s"] = r["travel"]
        if moved > 1e-9:
            T, G, _ = fs.truth(world, direction)
            r["min_G"] = min(r["min_G"], G)
            band = "T_open" if not tight or not safety.tight.used else (
                "T_10" if got > 0.05 + 1e-9 else "T_5")
            r[band] = min(r[band], T)
            r["moved_5"] += band == "T_5" and T < 10.0
            still = 0
        else:
            still += 1
            r["longest_refusal_s"] = max(r["longest_refusal_s"], still * fs.PERIOD_S)
        cmd = (left, right)
        if still >= STOP_TICKS or (revet and still):
            r["rest_s"] = (i + 1 - still) * fs.PERIOD_S
            break
    return r


def verb_run(arm, house, x, y, heading, action="FORWARD", speed=50):
    """Up to six verbs, truth after every movement the simulator makes."""
    direction = +1 if action == "FORWARD" else -1
    world = build_world(house)
    world.x, world.y, world.theta = x, y, math.radians(heading)
    robot = MockRobot(world, render=False)
    safety, clock = controller(robot, arm)
    T0, G0, _ = fs.truth(world, direction)
    r = {"arm": arm, "house": house, "x": x, "y": y, "h": heading, "action": action, "T0": T0,
         "speed": speed, "G0": G0, "min_G": G0, "blocked": 0, "verbs": 0, "travel": 0.0, "slowest_s": 0.0,
         "T_open": math.inf, "T_10": math.inf, "T_5": math.inf}
    step = robot.step

    def stepped(dt):
        out = step(dt)
        clock[0] += dt
        moved = abs(out["moved_m"]) * 100.0
        r["blocked"] += bool(out["blocked"])
        if moved > 1e-9:
            T, G, _ = fs.truth(world, direction)
            got = abs(robot._cmd_left_rad_s + robot._cmd_right_rad_s) / 2.0 * WHEEL_RADIUS_M
            band = "T_open" if not (safety.tight and safety.tight.tight and safety.tight.used) \
                else ("T_10" if got > 0.05 + 1e-9 else "T_5")
            r["min_G"], r[band] = min(r["min_G"], G), min(r[band], T)
            r["travel"] += moved
        return out

    robot.step = stepped
    for _ in range(6):
        t0 = clock[0]
        try:
            safety.check_and_execute(action, speed=speed, duration=0.5)
        except SafetyViolation:
            break
        r["verbs"] += 1
        r["slowest_s"] = max(r["slowest_s"], clock[0] - t0)
    return r


def low_runs(house):
    """Bar 11's starts: 60 cm out from each low thing, facing it."""
    base = build_world(house)
    out = []
    for cx, cy in sorted(base.low_cells):
        for h, (dx, dy) in ((0, (-1, 0)), (180, (1, 0)), (90, (0, -1)), (270, (0, 1))):
            for off in (-0.3, 0.0, 0.3):
                w = build_world(house)
                w.x, w.y = cx + 0.5 + dx * 2.0 + (off if dy else 0), cy + 0.5 + dy * 2.0 + (off if dx else 0)
                w.theta = math.radians(h)
                if not (0 <= int(w.y) < len(w.layout) and 0 <= int(w.x) < len(w.layout[int(w.y)])):
                    continue
                T, G, _ = fs.truth(w)
                if G >= 1.0 and T >= 20.0:
                    out.append((house, w.x, w.y, h))
    return out


def _call(job):
    kind, args, kw = job
    return kind, {"wheels": run, "verb": verb_run}[kind](*args, **kw)


def jobs(n):
    """Groups by criterion; F5 only where a flat arm is compared."""
    out = []
    for house in HOUSES:
        for x, y in fs.starts(house, n, 430):
            for k in range(8):
                at = (house, x, y, k * 45)
                for sp in SPEEDS:
                    for arm in ARMS:
                        out.append(("wheels", (arm, *at), dict(speed=sp)))
                out.append(("wheels", ("DYN", *at), dict(speed=0.3, direction=-1)))
                out.append(("wheels", ("DYN", *at), dict(speed=0.3, revet=True)))
                out.append(("wheels", ("DYN", *at), dict(speed=0.2, omega=0.5)))
                for sp in (0.1, 0.3):
                    out.append(("wheels", ("DYN", *at), dict(speed=sp, lidar=True)))
                for act in ("FORWARD", "REVERSE"):
                    for arm in ("F20", "DYN"):
                        out.append(("verb", (arm, *at, act), {}))
    for house in ("hazard_course", "complex_house"):
        for at in low_runs(house):
            for arm in ("F20", "DYN"):
                for sp in (0.1, 0.3):
                    out.append(("wheels", (arm, *at), dict(speed=sp, run_s=20.0)))
    return out


def main(n=2, path=None):
    work = jobs(n)
    with mp.Pool(4) as pool:
        rows = pool.map(_call, work, chunksize=16)
    by = collections.defaultdict(list)
    for kind, r in rows:
        by[kind].append(r)
    if path:
        with open(path, "w") as f:
            json.dump(by, f)
    return by


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 2, sys.argv[2] if len(sys.argv) > 2 else None)
