# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_route_gate_3353f.py

PLAN-ros-alignment.md 3.353.F: the route-health gate. While the motor
board's command route delivers nothing (the robot server's /health
`motor_board.command.last_delivered_age_s` over ROUTE_DOWN_S), a mission
holds -- no step, paused time -- and resumes when the route answers again;
a hold past ROUTE_HOLD_MAX_S ends it `failed`, `route_down`. The sweep with
the numbers is `evaluations/find-gym-3353/route_gate.py`; these pin it.
"""

import importlib.util
import os
import time

import pytest

from control import drills
from control.mission_runner import (FAILED, ROUTE_DOWN, ROUTE_DOWN_S, ROUTE_HOLD_MAX_S,
                                    ROUTE_PROBE_S, MissionRunner, route_down_age)

_HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location(
    "route_gate_3353f", os.path.join(_HERE, "..", "evaluations", "find-gym-3353", "route_gate.py"))
rg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rg)


def test_the_signal_is_read_only_where_it_is_given():
    assert route_down_age(None) is None
    assert route_down_age({}) is None
    assert route_down_age({"motor_board": None}) is None
    assert route_down_age({"motor_board": {"command": None}}) is None
    assert route_down_age({"motor_board": {"command": {"last_delivered_age_s": None}}}) is None
    assert route_down_age({"motor_board": {"command": {"last_delivered_age_s": True}}}) is None
    assert route_down_age({"motor_board": {"command": {"last_delivered_age_s": float("nan")}}}) is None
    # Down only when the latest attempt failed (review: an idle route under
    # drive: direct sends nothing and ages without fault).
    assert route_down_age({"motor_board": {"command": {"last_delivered_age_s": 3.5}}}) == 0.0
    assert route_down_age({"motor_board": {"command": {"last_delivered_age_s": 3.5,
                                                       "last_failed_age_s": None}}}) == 0.0
    assert route_down_age({"motor_board": {"command": {"last_delivered_age_s": 3.5,
                                                       "last_failed_age_s": 9.0}}}) == 0.0
    assert route_down_age({"motor_board": {"command": {"last_delivered_age_s": 3.5,
                                                       "last_failed_age_s": 0.1}}}) == 3.5
    # ...and only while the failures are recent: a sender that stopped trying
    # says nothing about the route now (review).
    assert route_down_age({"motor_board": {"command": {"last_delivered_age_s": 9.0,
                                                       "last_failed_age_s": 1.5}}}) == 0.0


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_f1_f2_the_outage_spends_almost_no_steps_and_the_mission_resumes(seed):
    dev = rg.run(seed, outage=True, gate=False)
    gate = rg.run(seed, outage=True, gate=True)
    if dev["sim_s"] < rg.OUTAGE_AT_S + rg.OUTAGE_S:
        pytest.skip("this start ended before the outage was over")
    assert gate["steps_while_down"] <= 2, gate
    assert dev["steps_while_down"] > 50, dev
    assert gate["first_step_after_s"] is not None
    assert gate["first_step_after_s"] <= ROUTE_PROBE_S + 0.5, gate
    assert gate["route_hold"]["holds"] >= 1
    assert gate["outcome"] is not None


def test_f3_a_route_that_never_comes_back_ends_the_mission_route_down():
    grid = rg.build_world("scaled_house")
    grid.x, grid.y, grid.theta = rg.start_pose(0)
    robot = rg.OutageBody(grid, outage_at_s=5.0, outage_s=1e9)
    runner = MissionRunner(robot, target_object=rg.TARGET, max_steps=rg.MAX_STEPS,
                           policy="tiered",
                           vision_fn=rg.TieredVision(rg.FrameReportedPipeline(rg.TARGET),
                                                     rg._quiet_cloud, steer_on_sight=True,
                                                     hold_goal=True),
                           world=rg.mock_world_for(robot))
    runner.start()
    held_from = None
    while runner.tick():
        s = runner.status()
        if held_from is None and (s.get("route_hold") or {}).get("holding"):
            held_from = robot.sim_clock()
        robot.pass_time(0.25)
    s = runner.status()
    assert s["outcome"] == FAILED and s["end_code"] == ROUTE_DOWN, s["end_reason"]
    assert held_from is not None
    held = robot.sim_clock() - held_from
    assert ROUTE_HOLD_MAX_S <= held <= ROUTE_HOLD_MAX_S + 2.0, held


class _Clock:
    """A hand-wound clock."""

    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def idle(self, dt):
        self.t += dt


class _HeldRobot(rg.OutageBody):
    """Down from the start; counts every verb and frame the brain asks for."""

    def __init__(self, grid):
        super().__init__(grid, outage_at_s=0.0, outage_s=1e9)
        self.frames = 0

    def get_camera_frame(self):
        self.frames += 1
        return super().get_camera_frame()


def test_f5_a_hold_keeps_the_three_failsafes_apart():
    grid = rg.build_world("scaled_house")
    grid.x, grid.y, grid.theta = rg.start_pose(0)
    robot = _HeldRobot(grid)
    calls = {"vision": 0}
    tier = rg.TieredVision(rg.FrameReportedPipeline(rg.TARGET), rg._quiet_cloud,
                           steer_on_sight=True, hold_goal=True)

    def counting(frame):
        calls["vision"] += 1
        return tier(frame)

    runner = MissionRunner(robot, target_object=rg.TARGET, max_steps=rg.MAX_STEPS,
                           policy="tiered", vision_fn=counting, world=rg.mock_world_for(robot))
    runner.start()
    # Blocked steps arm the gate; it holds once the route has been silent
    # ROUTE_DOWN_S (a few 0.8 s blocked verbs).
    for _ in range(10):
        runner.tick()
        if (runner.status().get("route_hold") or {}).get("holding"):
            break
    assert runner.status()["route_hold"]["holding"]
    vision0, refused0, frames0 = calls["vision"], robot.refused, robot.frames
    failures0 = runner._vision_failures
    for _ in range(40):
        began = time.monotonic()
        assert runner.tick()
        took = time.monotonic() - began
        s = runner.status()
        assert took <= ROUTE_PROBE_S + 0.1                   # B3.3: the tick returns
        assert s["seconds_since_last_tick"] is not None and s["seconds_since_last_tick"] < 1.0
    assert calls["vision"] == vision0                    # B3.2: no call, nothing counted
    assert runner._vision_failures == failures0
    assert robot.refused == refused0                     # no verb sent while held
    assert robot.frames == frames0


def test_f6_the_drill_holds_the_client_still_in_its_window():
    clock = _Clock()

    class _Client:
        def turn_right(self, angle=90):
            return {"turned": angle}

        def get_health(self):
            return {"motor_board": None, "ok": True}

    r = drills.RouteOutageRobot(_Client(), after_s=10.0, length_s=20.0, verb_s=0.0,
                                clock=clock, sleep=clock.idle)
    assert r.turn_right(angle=45) == {"turned": 45}
    assert route_down_age(r.get_health()) is None
    clock.t = 15.0
    with pytest.raises(drills.SafetyViolation, match="did not carry it out"):
        r.turn_right(angle=45)
    assert route_down_age(r.get_health()) == pytest.approx(5.0)
    assert route_down_age(r.get_health()) > ROUTE_DOWN_S
    clock.t = 31.0
    assert r.turn_right(angle=45) == {"turned": 45}
    assert r.get_health()["ok"] is True
    assert drills.ROUTE_OUTAGE in drills.FAULTS


@pytest.mark.timing        # wall-clock: ready's serial pass, not beside xdist workers
def test_the_route_says_how_long_it_has_answered_nothing():
    """robot/board_http.py's `last_delivered_age_s` and `last_failed_age_s`:
    near 0 while the board answers (no failure yet), growing while every
    request is lost (the last failure recent), back near 0 when the route
    returns. An idle route ages with no failure: never read as down."""
    from robot.board_http import HttpCommandSender
    from sim.fake_esp32 import FakeEsp32, FakeEsp32Http
    from sim.maps.scaled_house import build_scaled_world
    from sim.mock_robot import MockRobot

    def wait(cond, timeout=3.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if cond():
                return True
            time.sleep(0.01)
        return cond()

    zero = {"T": 1, "L": 0.0, "R": 0.0}
    board = FakeEsp32(MockRobot(build_scaled_world(), render=False))
    face = FakeEsp32Http(board)
    sender = HttpCommandSender(face.url)
    try:
        sender.submit(dict(zero))
        assert wait(lambda: sender.status()["sent"] >= 1)
        assert sender.status()["last_delivered_age_s"] < 0.5
        assert sender.status()["last_failed_age_s"] is None
        time.sleep(0.6)                                   # idle: ages, never down
        assert route_down_age({"motor_board": {"command": sender.status()}}) == 0.0
        face.lose_next(n=10_000, hang_s=0.2)
        lost_from = time.monotonic()
        while time.monotonic() - lost_from < 1.2:      # the wheel loop's zeros, 20 Hz
            sender.submit(dict(zero))
            time.sleep(0.05)
        assert sender.status()["last_delivered_age_s"] >= 1.0
        assert route_down_age({"motor_board": {"command": sender.status()}}) >= 1.0
        face.lose_next(n=0)

        def answered_again():
            sender.submit(dict(zero))
            return sender.status()["last_delivered_age_s"] < 0.5
        assert wait(answered_again)
    finally:
        sender.close()
        face.close()
        board.close()


def test_a_stop_during_a_hold_closes_it():
    """Review (Thermos): an end inside an open route hold closes it, so the
    ended mission's paused time and `route_hold` stop moving."""
    grid = rg.build_world("scaled_house")
    grid.x, grid.y, grid.theta = rg.start_pose(0)
    robot = _HeldRobot(grid)
    runner = MissionRunner(robot, target_object=rg.TARGET, max_steps=rg.MAX_STEPS,
                           policy="tiered",
                           vision_fn=rg.TieredVision(rg.FrameReportedPipeline(rg.TARGET),
                                                     rg._quiet_cloud, steer_on_sight=True,
                                                     hold_goal=True),
                           world=rg.mock_world_for(robot), mission_time_limit_s=600)
    runner.start()
    for _ in range(10):
        runner.tick()
        if (runner.status().get("route_hold") or {}).get("holding"):
            break
    for _ in range(8):
        runner.tick()
    runner.stop()
    s0 = runner.status()
    assert s0["route_hold"]["holding"] is False
    paused0 = runner._paused_s()
    robot.pass_time(30.0)
    assert runner._paused_s() == paused0
    assert runner.status()["route_hold"] == s0["route_hold"]


def test_a_flapping_route_ends_on_the_total_held():
    """Review (Thermos): holds that each end before ROUTE_HOLD_MAX_S still end
    the mission once their total reaches ROUTE_HELD_TOTAL_MAX_S."""
    from control.mission_runner import ROUTE_HELD_TOTAL_MAX_S
    grid = rg.build_world("scaled_house")
    grid.x, grid.y, grid.theta = rg.start_pose(0)
    robot = rg.OutageBody(grid, outage_at_s=0.0, outage_s=1e9)
    runner = MissionRunner(robot, target_object=rg.TARGET, max_steps=rg.MAX_STEPS,
                           policy="tiered",
                           vision_fn=rg.TieredVision(rg.FrameReportedPipeline(rg.TARGET),
                                                     rg._quiet_cloud, steer_on_sight=True,
                                                     hold_goal=True),
                           world=rg.mock_world_for(robot))
    runner._route_held_s = ROUTE_HELD_TOTAL_MAX_S - 5.0      # earlier holds
    runner.start()
    while runner.tick():
        robot.pass_time(0.25)
    s = runner.status()
    assert s["outcome"] == FAILED and s["end_code"] == ROUTE_DOWN, s["end_reason"]
    assert runner._route_held_s < ROUTE_HELD_TOTAL_MAX_S + 2.0
