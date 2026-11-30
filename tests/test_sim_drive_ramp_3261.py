# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_sim_drive_ramp_3261.py

`PLAN-ros-alignment.md` 3.261: the sim chassis ramps its speed as the
board's wheels do, and the attitude estimator is handed that ramped speed,
so a speed step on a flat floor reads no nose dip the chassis never had
(`docs/plans/ros-alignment/3.261-sim-drive-ramp.md`).
"""

import math

import pytest

from robot.tilt_guard import TRIP_DROP_M, TiltGuard
from sim.chassis_tilt import DRIVE_ACCEL_MAX_M_S2, ChassisTilt, Terrain
from sim.grid_world import GridWorld
from sim.mock_robot import DEFAULT_CELL_M, WHEEL_RADIUS_M, MockRobot
from tests import tilt_sweep as ts


def _flat_chassis():
    world = GridWorld(ts.layout_of("flat"), {"room": set()})
    world.bumps = []
    return ChassisTilt(), Terrain(world, DEFAULT_CELL_M)


def test_a_step_is_felt_whole_at_the_ramp_with_finite_jerk():
    """0 -> 0.3 m/s in one 50 ms step: the chassis' speed follows a ramp at
    DRIVE_ACCEL_MAX_M_S2 through a DRIVE_LAG_S lag, its acceleration never
    passes the ramp's and starts from 0 (finite jerk), it integrates to the
    whole step, and the chassis settles on the body's speed."""
    c, terrain = _flat_chassis()
    dt = 0.05
    c.step(dt, terrain, 3.6, 2.4, math.pi / 2, 0.0)
    felt = 0.0
    speeds, accels = [], []
    for _ in range(40):
        c.step(dt, terrain, 3.6, 2.4, math.pi / 2, 0.3)
        felt += c.a_fwd * dt
        speeds.append(c.speed_m_s)
        accels.append(c.a_fwd)
        assert 0.0 <= c.a_fwd <= DRIVE_ACCEL_MAX_M_S2 + 1e-12
    assert speeds[0] < DRIVE_ACCEL_MAX_M_S2 * dt           # the lag: less than the ramp
    assert accels[0] < 0.5 * DRIVE_ACCEL_MAX_M_S2          # rising, not switched on
    assert max(accels) > 0.9 * DRIVE_ACCEL_MAX_M_S2
    assert speeds[-1] == 0.3
    assert felt == pytest.approx(0.3, abs=2e-3)
    c.step(dt, terrain, 3.6, 2.4, math.pi / 2, 0.3)
    assert c.a_fwd == 0.0


def test_the_ramp_follows_a_harder_braking_car():
    """Amendment 2: `accel_max_m_s2` per chassis; a car that brakes at
    2.0 m/s^2 is felt to (the ramp lands each 10 ms step exactly)."""
    c, terrain = _flat_chassis()
    c.accel_max_m_s2 = 2.0
    c.step(0.01, terrain, 3.6, 2.4, math.pi / 2, 0.0)
    c.step(0.01, terrain, 3.6, 2.4, math.pi / 2, 0.02)
    assert c._vr == 0.02
    c2, _ = _flat_chassis()
    c2.step(0.01, terrain, 3.6, 2.4, math.pi / 2, 0.02)
    assert c2._vr == pytest.approx(0.01)                   # the default 1.0 m/s^2


@pytest.mark.parametrize("dt", [0.05, 0.10, 0.20])
def test_speed_steps_on_a_flat_floor_never_trip_the_guard(dt):
    """3.250's C2 flake, red before 3.261 (0.1 -> 0.6 at dt 0.05 with noise
    read 8.2 mm against the 6 mm trip): the wheel loop's standing commands,
    stepped at once, IMU noise on, the guard read every tick. The leading
    end's dip stays under TRIP_DROP_M on every seed."""
    for seed in range(10):
        world = GridWorld(ts.layout_of("flat"), {"room": set()})
        world.bumps = []
        world.x, world.y, world.theta = 3.6 / ts.CELL_M, 2.4 / ts.CELL_M, math.pi / 2
        robot = MockRobot(world, render=False, drop_sensor=False, imu_noise=True, imu_seed=seed)
        guard = TiltGuard(robot, trip_drop_m=math.inf)
        peak = 0.0
        for v in (0.0, 0.3, 0.1, 0.6, 0.0, -0.3, 0.0):
            w = v / WHEEL_RADIUS_M
            for _ in range(int(round(1.5 / dt))):
                guard.update(None if v == 0 else (1 if v > 0 else -1))
                if v:
                    peak = max(peak, guard.front_drop if v > 0 else guard.rear_drop)
                robot.set_wheel_velocity(w, w)
                robot.advance(dt)
        assert peak < TRIP_DROP_M, (seed, dt, peak)


def test_the_estimator_is_handed_the_ramped_speed():
    """What the attitude filter subtracts is the chassis' ramped speed, not
    the body's stepped one."""
    world = GridWorld(ts.layout_of("flat"), {"room": set()})
    world.bumps = []
    world.x, world.y, world.theta = 3.6 / ts.CELL_M, 2.4 / ts.CELL_M, math.pi / 2
    robot = MockRobot(world, render=False, drop_sensor=False)
    w = 0.3 / WHEEL_RADIUS_M
    robot.set_wheel_velocity(w, w)
    robot.advance(0.05)
    assert 0.0 < robot._speed_m_s < DRIVE_ACCEL_MAX_M_S2 * 0.05
    assert robot._speed_m_s == robot.chassis.speed_m_s
