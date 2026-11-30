# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/sim-drive-ramp-3261/steps.py -- 3.261's own instrument
(`docs/plans/ros-alignment/3.261-sim-drive-ramp.md`): the tilt guard's
reading on a FLAT floor through speed steps, driven the way the robot
server's wheel loop drives the sim body (a standing command changed at
once, then `advance(dt)` with the loop's measured dt), and the same path
toward a real edge.

* **S (stability): flat floor, speed steps.** Each run: a schedule of
  standing commands (0 -> 0.3 -> 0.1 -> 0.6 -> 0 -> -0.3 -> 0 m/s, 1.5 s
  each), the wheel loop's tick at a dt band (0.05, 0.10, 0.20 s, each
  +/-20 % jitter: 0.10 and 0.20 stand for a loop under load), IMU noise on
  and off, 20 seeds. The guard is read every tick with its trip held out
  (`trip_drop_m` inf) so the whole run is seen; the peak dip of the
  LEADING end (front while forward, rear while reversing) is recorded. A
  **false trip** is a run whose peak reaches `TRIP_DROP_M` (0.6 cm) on a
  floor with no edge. Ground truth: the chassis' own pitch.
* **S-fake: the same, the estimator handed the body's STEPPED speed**, as
  `HardwareRobot` is under `SIM_MOTOR_BOARD=fake` (the fake board's ideal
  PID reports the setpoint in `L`/`R` while its IMU rides the chassis).
  Before 3.261 it is the same run as S.
* **E (progress / safety): an edge, the same path.** From rest 0.35-0.55 m
  (centre of mass) from a straight drop, a standing command toward it at
  0.05 / 0.1 / 0.2 m/s, 0 and 20 degrees off square, 8 seeds, dt 0.05 and
  0.10, noise on, the guard armed at 0.6 cm. Recorded: tripped before the
  centre of mass passed the edge (the truth: the grid under it), the gap at
  the trip, and the travel from the start to the trip. The body stops at
  once on a trip (no actuator model: this is the server's path, where
  `tests/tilt_sweep.py` has the car's).

    python evaluations/sim-drive-ramp-3261/steps.py OUT.json
"""

import json
import logging
import math
import os
import random
import sys
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from robot.tilt_guard import TRIP_DROP_M, TiltGuard  # noqa: E402
from sim.grid_world import GridWorld  # noqa: E402
from sim.mock_robot import WHEEL_RADIUS_M, MockRobot  # noqa: E402
from tests import tilt_sweep as ts  # noqa: E402

SCHEDULE = (0.0, 0.3, 0.1, 0.6, 0.0, -0.3, 0.0)
HOLD_S = 1.5
DT_BANDS = (0.05, 0.10, 0.20)
SEEDS = 20


def _robot(kind, seed, noise, x0, y0, heading):
    world = GridWorld(ts.layout_of(kind), {"room": set()})
    world.bumps = []
    world.x, world.y, world.theta = x0 / ts.CELL_M, y0 / ts.CELL_M, heading
    return world, MockRobot(world, render=False, drop_sensor=False, imu_noise=noise,
                            imu_seed=seed)


def _stepped_speed(robot):
    """The estimator handed the body's stepped ride speed (S-fake)."""
    def _ride(dt, speed_m_s):
        w = robot.world
        robot.chassis.step(dt, robot._terrain, w.x * ts.CELL_M, w.y * ts.CELL_M, w.theta,
                           speed_m_s)
        robot._speed_m_s = speed_m_s
        robot._imu_tick(w.sim_time + dt)
    robot._ride = _ride


def flat(args):
    dt_band, noise, seed = args[:3]
    fake = len(args) > 3 and args[3]
    rng = random.Random(seed * 7919 + int(dt_band * 1000))
    # Centre of a 24-cell room heading +y: 2.4 m to the far wall each way;
    # the schedule's net travel is under 1.5 m.
    world, robot = _robot("flat", seed, noise, 3.6, 2.4, math.pi / 2)
    if fake:
        _stepped_speed(robot)
    guard = TiltGuard(robot, trip_drop_m=math.inf)
    t = 0.0
    peak = 0.0
    peak_at = None
    truth = 0.0
    for i, v in enumerate(SCHEDULE):
        w = v / WHEEL_RADIUS_M
        end = (i + 1) * HOLD_S
        while t < end:
            direction = None if v == 0 else (1 if v > 0 else -1)
            guard.update(direction)
            lead = guard.front_drop if v >= 0 else guard.rear_drop
            if direction is not None and lead > peak:
                peak, peak_at = lead, (round(t, 2), SCHEDULE[i - 1] if i else 0.0, v)
            robot.set_wheel_velocity(w, w)
            dt = dt_band * (0.8 + 0.4 * rng.random())
            robot.advance(dt)
            t += dt
            truth = max(truth, abs(math.degrees(robot.chassis.pitch)))
    return {"dt": dt_band, "noise": noise, "fake": bool(fake), "seed": seed, "peak_dip_mm": round(peak * 1000, 3),
            "peak_at": peak_at, "false_trip": peak >= TRIP_DROP_M,
            "truth_max_pitch_deg": round(truth, 3)}


def edge(args):
    speed, angle, dt_band, seed = args
    rng = random.Random(seed)
    start_gap = 0.35 + 0.2 * rng.random()
    a = math.radians(angle) * (1 if rng.random() < 0.5 else -1)
    heading = math.pi / 2 + a
    world, robot = _robot("edge", seed, True, 3.0 + rng.random(), ts.EDGE_Y_M - start_gap,
                          heading)
    guard = TiltGuard(robot)
    w = speed / WHEEL_RADIUS_M
    x0, y0 = world.x, world.y
    t, fell, tripped, gap = 0.0, False, False, None
    while t < 1.0 / speed + 2.0:
        guard.update(1)
        if guard.trips:
            tripped = True
            gap = ts._edge_gap_m(robot, world)
            break
        robot.set_wheel_velocity(w, w)
        dt = dt_band * (0.8 + 0.4 * rng.random())
        robot.advance(dt)
        t += dt
        if ts._fell(robot, world) or robot.chassis.fallen:
            fell = True
            break
    travel = math.hypot(world.x - x0, world.y - y0) * ts.CELL_M
    return {"speed": speed, "angle": angle, "dt": dt_band, "seed": seed, "fell": fell,
            "tripped": tripped, "start_gap_cm": round(start_gap * 100, 1),
            "gap_at_trip_cm": None if gap is None else round(gap * 100, 2),
            "travel_cm": round(travel * 100, 2)}


def main(out):
    logging.disable(logging.WARNING)
    with Pool(os.cpu_count() or 2) as p:
        f = p.map(flat, [(d, n, s, fk) for fk in (False, True) for d in DT_BANDS
                         for n in (False, True) for s in range(SEEDS)])
        e = p.map(edge, [(v, a, d, s) for v in (0.05, 0.1, 0.2) for a in (0, 20)
                         for d in (0.05, 0.10) for s in range(8)])
    summary = {"flat": {}, "flat_fake": {}, "edge": {}}
    for fk, d, n in [(fk, d, n) for fk in (False, True) for d in DT_BANDS for n in (False, True)]:
        rows = [r for r in f if r["dt"] == d and r["noise"] == n and r["fake"] == fk]
        pk = sorted(r["peak_dip_mm"] for r in rows)
        summary["flat_fake" if fk else "flat"][f"dt{d} noise{int(n)}"] = {
            "runs": len(rows), "false_trips": sum(r["false_trip"] for r in rows),
            "peak_dip_mm_median": pk[len(pk) // 2], "peak_dip_mm_max": pk[-1],
            "truth_max_pitch_deg": max(r["truth_max_pitch_deg"] for r in rows)}
    for v in (0.05, 0.1, 0.2):
        for d in (0.05, 0.10):
            rows = [r for r in e if r["speed"] == v and r["dt"] == d]
            gaps = sorted(r["gap_at_trip_cm"] for r in rows if r["tripped"])
            summary["edge"][f"v{v} dt{d}"] = {
                "runs": len(rows), "tripped": sum(r["tripped"] for r in rows),
                "fell": sum(r["fell"] for r in rows),
                "gap_at_trip_cm_median": gaps[len(gaps) // 2] if gaps else None,
                "gap_at_trip_cm_min": gaps[0] if gaps else None,
                "early_trips_over_20cm": sum(g > 20 for g in gaps)}
    json.dump({"summary": summary, "flat": f, "edge": e}, open(out, "w"), indent=1)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
