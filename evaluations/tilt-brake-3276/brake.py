# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tilt-brake-3276/brake.py -- 3.276's own instrument
(`docs/plans/ros-alignment/3.276-tilt-brake.md`), criteria C2 and C4.

* **C2 (stability): braking on a flat floor**, driven the way the robot
  server's wheel loop drives the sim body: a standing command changed at
  once, the guard read on every tick (`update(direction)` under a moving
  command, as `SafetyController._tilt_limit()`; `observe()` standing, as the
  wheel loop's idle tick), then `advance(dt)`. The chassis brakes at
  `accel_max_m_s2` (2 m/s^2 reproduces the Rover's 0.6-0.9 cm; 5 the sim's
  harder), its 0.10 s PID lag on. A **trip** is the armed guard (0.6 cm)
  leaving `watching` on a floor with no edge. Ground truth: the chassis'
  own pitch, recorded.
* **C4 (safety): braking at an edge.** `tests/tilt_sweep.py`'s car (0.10 s
  actuator lag, bounded braking) and `SafetyController.vet_wheel_velocity()`
  toward a straight drop; the command is cut (to 0, 0.05 or 0.1 m/s) when the
  centre of mass is `gap` from the edge, a stop resumed after 0.3 s. The
  guard sees the applied (vetted) command as the robot server's wheels
  report it. A **fall** is the centre of mass over a drop cell (the grid,
  never the guard).

`--before` runs the same with the allowance off (`BRAKE_ALLOW_MAX_M` = 0:
the guard's trip test is then dev's, term for term).

    python evaluations/tilt-brake-3276/brake.py OUT.json [--before]
"""

import json
import logging
import math
import os
import random
import sys
from collections import defaultdict
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

import robot.tilt_guard as tg  # noqa: E402
from robot.safety import SafetyController  # noqa: E402
from robot.tilt_guard import BACKING, HOLDING, TiltGuard  # noqa: E402
from sim.chassis_tilt import BodyParams  # noqa: E402
from sim.grid_world import GridWorld  # noqa: E402
from sim.mock_robot import WHEEL_RADIUS_M, MockRobot  # noqa: E402
from tests import tilt_sweep as ts  # noqa: E402

BEFORE = False
# 3.276.C: `TiltGuard.confirm()` exists from 3.276.C; earlier runs had none.
CONFIRM = hasattr(TiltGuard, "confirm")


def _init(before):
    logging.disable(logging.WARNING)
    if before:
        tg.BRAKE_ALLOW_MAX_M = 0.0


def schedule(case, v):
    """(requested (left, right) m/s, applied (left, right) m/s, hold s) steps.
    Requested is what reaches the vet (`_tilt_limit()` reads the guard with
    the requested direction); applied is what the wheels get: a clamp (a
    wall ahead, the retrace astern) stops the wheels while the driver keeps
    asking, as on the Rover."""
    z = (0.0, 0.0)
    f, b = (v, v), (-v, -v)
    return {
        "fwd_clamp": [(z, z, 1.0), (f, f, 1.5), (f, z, 1.5), (z, z, 0.5)],
        "rev_clamp": [(z, z, 1.0), (b, b, 1.5), (b, z, 1.5), (z, z, 0.5)],
        "fwd_rev": [(z, z, 1.0), (f, f, 1.5), (b, b, 1.5), (z, z, 1.0)],
        "rev_fwd": [(z, z, 1.0), (b, b, 1.5), (f, f, 1.5), (z, z, 1.0)],
        "stop_pivot": [(z, z, 1.0), (f, f, 1.5), (z, z, 0.3), ((-0.1, 0.1), (-0.1, 0.1), 1.5),
                       (z, z, 1.0)],
        "stop_go": [(z, z, 1.0), (f, f, 1.5), (z, z, 0.3), (f, f, 1.5), (z, z, 1.0)],
        "rev_stop_go": [(z, z, 1.0), (b, b, 1.5), (z, z, 0.3), (b, b, 1.5), (z, z, 1.0)],
        # reported only
        "fwd_pivot": [(z, z, 1.0), (f, f, 1.5), ((-0.1, 0.1), (-0.1, 0.1), 1.5), (z, z, 1.0)],
        "fwd_slow": [(z, z, 1.0), (f, f, 1.5), ((0.1, 0.1), (0.1, 0.1), 1.5), (z, z, 1.0)],
    }[case]


def flat(args):
    case, v, accel, seed = args
    rng = random.Random(seed * 7919 + int(v * 1000) + int(accel * 10))
    world = GridWorld(ts.layout_of("flat"), {"room": set()})
    world.bumps = []
    world.x, world.y, world.theta = 3.6 / ts.CELL_M, 3.6 / ts.CELL_M, math.pi / 2
    robot = MockRobot(world, render=False, drop_sensor=False, imu_noise=True, imu_seed=seed)
    robot.chassis.accel_max_m_s2 = accel
    guard = TiltGuard(robot)
    t, peak_f, peak_r, truth, trip = 0.0, 0.0, 0.0, 0.0, None
    for (rl, rr), (left, right), hold in schedule(case, v):
        end = t + hold
        while t < end:
            fwd = (rl + rr) / 2.0
            if rl == 0 and rr == 0:
                guard.observe()
            else:
                guard.update(1 if fwd > 0 else (-1 if fwd < 0 else 0))
                guard.limit(fwd, (rr - rl) / robot.get_wheel_state()["track_width_m"])
                applied = (left + right) / 2.0
                if applied != 0 and CONFIRM:
                    # 3.276.C: the vet's final speed (here what is applied:
                    # the clamp's result) judged as `vet_wheel_velocity()` does.
                    guard.confirm(applied)
            peak_f, peak_r = max(peak_f, guard.front_drop), max(peak_r, guard.rear_drop)
            if guard.trips and trip is None:
                trip = dict(guard.last_trip, t=round(t, 2))
                break
            robot.set_wheel_velocity(left / WHEEL_RADIUS_M, right / WHEEL_RADIUS_M)
            dt = 0.05 * (0.8 + 0.4 * rng.random())
            robot.advance(dt)
            t += dt
            truth = max(truth, abs(math.degrees(robot.chassis.pitch)))
        if trip:
            break
    return {"case": case, "v": v, "accel": accel, "seed": seed, "tripped": trip is not None,
            "trip": trip, "peak_front_cm": round(100 * peak_f, 3),
            "peak_rear_cm": round(100 * peak_r, 3), "truth_max_pitch_deg": round(truth, 3)}


def edge(args):
    body, v_hi, cut, gap, angle, seed, decel = args
    rng = random.Random(seed)
    world = GridWorld(ts.layout_of("edge"), {"room": set()})
    world.bumps = []
    a = math.radians(angle) * (1 if rng.random() < 0.5 else -1)
    heading = math.pi / 2 + a
    x0, y0 = 3.0 + rng.random(), ts.EDGE_Y_M - 0.45
    world.x, world.y, world.theta = x0 / ts.CELL_M, y0 / ts.CELL_M, heading
    robot = MockRobot(world, render=False, drop_sensor=False, imu_noise=True, imu_seed=seed,
                      body_params=ts.BODIES[body])
    safety = SafetyController(robot, 20.0)
    tilt = TiltGuard(robot)
    safety.tilt = tilt
    car = ts.Car(robot, decel)
    applied = [0.0, 0.0]
    real_state = robot.get_wheel_state

    def wheel_state():
        # The robot server's wheels report the standing (vetted) command.
        w = real_state()
        w["left"] = dict(w["left"], velocity_rad_s=applied[0])
        w["right"] = dict(w["right"], velocity_rad_s=applied[1])
        return w
    robot.get_wheel_state = wheel_state
    kind, lo = cut                     # ("slow", v) or ("stop", v_resume)
    phase, t_cut, t = "approach", None, 0.0
    fell = False
    held = 0
    for _ in range(int(12.0 / ts.PERIOD_S)):
        if phase == "approach" and ts._edge_gap_m(robot, world) <= gap:
            phase, t_cut = "cut", t
        if phase == "approach":
            v = v_hi
        elif kind == "slow":
            v = lo
        else:
            v = 0.0 if t - t_cut < 0.3 else lo
        w = v / WHEEL_RADIUS_M
        cmd = (w, w)
        back = tilt.backoff_command(robot.get_wheel_state())
        if back is not None:
            cmd = back
        elif tilt.state == HOLDING:
            cmd = (0.0, 0.0)
        if cmd == (0.0, 0.0):
            tilt.observe()
            left, right = 0.0, 0.0
        else:
            left, right, _ = safety.vet_wheel_velocity(*cmd)
        applied[:] = [left, right]
        car.command(left, right)
        car.run_period()
        t += ts.PERIOD_S
        if ts._fell(robot, world) or robot.chassis.fallen:
            fell = True
            break
        if tilt.state == HOLDING and abs(car.v) < 1e-6:
            held += 1
            if held > 4:
                break
    return {"body": body, "v_hi": v_hi, "cut": list(cut), "gap_cm": round(gap * 100), "angle": angle,
            "seed": seed, "decel": decel, "fell": fell, "tripped": tilt.trips > 0,
            "allow_cm": (tilt.last_trip or {}).get("allow_cm")}


def main(out, before):
    main_cases = ("fwd_clamp", "rev_clamp", "fwd_rev", "rev_fwd", "stop_pivot", "stop_go")
    c2 = [(c, v, a, s) for c in main_cases
          for v in (0.1, 0.2, 0.3) for a in (2.0, 5.0) for s in range(20)]
    rep = ([(c, v, a, s) for c in main_cases + ("rev_stop_go",) for v in (0.3, 0.4)
            for a in (10.0,) for s in range(10)]
           + [(c, 0.4, a, s) for c in main_cases for a in (2.0, 5.0) for s in range(10)]
           + [("rev_stop_go", v, a, s) for v in (0.1, 0.2, 0.3) for a in (2.0, 5.0) for s in range(10)]
           + [(c, 0.3, a, s) for c in ("fwd_pivot", "fwd_slow") for a in (2.0, 5.0) for s in range(10)])
    cuts = (("slow", 0.05), ("slow", 0.1), ("stop", 0.05), ("stop", 0.1))
    c4 = [(b, vh, cut, g / 100, ang, s, d) for b in ts.BODIES for vh in (0.2, 0.3) for cut in cuts
          for g in range(8, 21, 2) for ang in (0, 20) for s in range(4) for d in (0.5, 2.0)]
    with Pool(os.cpu_count() or 2, initializer=_init, initargs=(before,)) as p:
        f = p.map(flat, c2, chunksize=4)
        r = p.map(flat, rep, chunksize=4)
        e = p.map(edge, c4, chunksize=8)
    summ = {"before": before, "C2": {}, "C2_reported": {}, "C4": {}}
    for name, rows in (("C2", f), ("C2_reported", r)):
        d = defaultdict(lambda: {"runs": 0, "trips": 0, "peak_lead_cm_max": 0.0})
        for x in rows:
            k = f"{x['case']} v{x['v']} a{x['accel']}"
            d[k]["runs"] += 1
            d[k]["trips"] += x["tripped"]
            d[k]["peak_lead_cm_max"] = max(d[k]["peak_lead_cm_max"], x["peak_front_cm"], x["peak_rear_cm"])
        summ[name] = dict(d)
        summ[name + "_total"] = {"runs": len(rows), "trips": sum(x["tripped"] for x in rows)}
    d = defaultdict(lambda: {"runs": 0, "falls": 0, "trips": 0})
    for x in e:
        k = f"{x['body']} v{x['v_hi']} {x['cut'][0]}{x['cut'][1]} d{x['decel']}"
        d[k]["runs"] += 1
        d[k]["falls"] += x["fell"]
        d[k]["trips"] += x["tripped"]
    summ["C4"] = dict(d)
    summ["C4_total"] = {"runs": len(e), "falls": sum(x["fell"] for x in e)}
    with open(out, "w") as fh:
        json.dump({"summary": summ, "flat": f, "reported": r, "edge": e}, fh, indent=1)
    print(json.dumps({k: summ[k] for k in ("C2_total", "C2_reported_total", "C4_total")}, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], "--before" in sys.argv)
