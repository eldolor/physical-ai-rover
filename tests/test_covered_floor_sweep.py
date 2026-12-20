# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_covered_floor_sweep.py

PLAN-ros-alignment.md 3.248 criterion 2's long half: 3.224's 200-run
wheel-velocity sweep (`tests/test_reverse_retrace.py`'s starts and variants),
re-run with the covered floor in `reverse_clearance()` and judged on the sim
body's TRUE pose: no reverse puts the outline more than 2.5 cm outside the
floor the body truly covered. ~140 s, so in `SLOW_FILES` (the nightly).
"""
import math

import pytest

from robot.safety import SafetyController
from sim.mock_robot import MockRobot, WHEEL_RADIUS_M
from tests import covered_floor_sweep as cs
from tests import footprint_sweep as fs


# ---- criterion 2: 3.224's sweep, on the floor it truly covered ---------------

@pytest.fixture(scope="module", autouse=True)
def _seen_floor_off():
    """3.376.B: this sweep pins 3.224's track and 3.248's covered floor on a
    body that casts no mast (its scan sees through to the floor behind), so
    the seen floor is held off here. It is judged on a body with the mast in
    its scan in `tests/test_astern_lidar_376b.py`."""
    from robot.retrace import RetraceTrack
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(RetraceTrack, "seen_on", False)
        yield


def _truth_run(house, x, y, heading_deg, forward_cm, variant):
    from sim.maps import build_world
    world = build_world(house)
    world.x, world.y, world.theta = x, y, math.radians(heading_deg)
    robot = MockRobot(world, render=False)
    safety = SafetyController(robot, 20.0, self_box_cm=cs.ROVER_BOX)
    truth = cs._Truth(robot, world)
    w = fs.SPEED_M_S / WHEEL_RADIUS_M
    left = w * (1.03 if variant == "drift" else 1.0)
    for _ in range(int(forward_cm / 100.0 / fs.SPEED_M_S / fs.PERIOD_S)):
        l, r, _ = safety.vet_wheel_velocity(left, w)
        robot.set_wheel_velocity(l, r)
        robot.advance(fs.PERIOD_S)
    if variant == "pivot":
        wp = 0.6 * robot.get_wheel_state()["track_width_m"] / 2 / WHEEL_RADIUS_M
        start = world.theta
        for _ in range(200):
            if abs((world.theta - start + math.pi) % (2 * math.pi) - math.pi) >= math.radians(20):
                break
            l, r, _ = safety.vet_wheel_velocity(-wp, wp)
            robot.set_wheel_velocity(l, r)
            robot.advance(fs.PERIOD_S)
    mark = len(truth.poses)
    for _ in range(int(4.0 / fs.PERIOD_S)):
        l, r, _ = safety.vet_wheel_velocity(-2 * w, -2 * w)
        robot.set_wheel_velocity(l, r)
        robot.advance(fs.PERIOD_S)
    robot.set_wheel_velocity(0.0, 0.0)
    return cs.outside_cm(truth.poses[:mark], truth.poses[mark:])


def test_criterion_2_the_3224_sweep_stays_on_covered_floor():
    import random
    rng = random.Random(3224)
    houses = ("scaled_house", "home_first_floor")
    n = 200
    starts = [(h, x, y) for h in houses for x, y in fs.starts(h, n // len(houses) + 5, 3224)]
    worst = 0.0
    for i in range(n):
        house, x, y = starts[i % len(starts)]
        roll = rng.random()
        variant = "straight" if roll < 0.6 else ("drift" if roll < 0.8 else "pivot")
        worst = max(worst, _truth_run(house, x, y, rng.uniform(0, 360), rng.uniform(5, 80), variant))
    assert worst <= cs.OUTSIDE_BAR_CM, worst
