# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_cov_safety.py

`PLAN-ros-alignment.md` 3.300.A -- coverage of `robot/safety.py`'s failure
branches: a guard that cannot answer must REFUSE, never wave a move through
("a veto never fails open"). Each test drives the real `SafetyController`
over a `MockRobot`; the guard is the only fake. Run with:
pytest tests/test_cov_safety.py -v
"""

import pytest

import robot.safety as safety_mod
from robot.safety import SafetyController
from robot.tilt_guard import TiltGuard
from sim.grid_world import GridWorld
from sim.mock_robot import MockRobot

WHEEL = 0.2 / 0.04          # a 0.2 m/s straight at the MockRobot's wheel radius, rad/s


def _rig():
    rows = ["#" * 12] + ["#" + "." * 10 + "#" for _ in range(10)] + ["#" * 12]
    world = GridWorld(rows, {"room": set()})
    world.x, world.y, world.theta = 5.5, 5.5, 0.0
    robot = MockRobot(world, render=False, drop_sensor=False)
    return robot, SafetyController(robot, 20.0)


class _Boom:
    """A guard whose every answer raises."""

    def __getattr__(self, name):
        def raiser(*a, **k):
            raise RuntimeError(f"{name} blew up")
        return raiser


class _Stairs:
    def __init__(self, clearance=None, pivot=None):
        self._c, self._p = clearance, pivot

    def clearance(self, direction, margin):
        return self._c, "stairs"

    def pivot_blocked(self, d):
        return self._p


def test_baseline_rig_moves():
    # The control: without a broken guard the same command passes, so the
    # refusals below are the guard's doing and not the rig's.
    _, safety = _rig()
    left, right, why = safety.vet_wheel_velocity(WHEEL, WHEEL)
    assert why is None and (left, right) == (WHEEL, WHEEL)


def test_a_tilt_guard_that_raises_refuses_the_wheels():          # 1696-98
    robot, safety = _rig()
    safety.tilt = TiltGuard(robot)
    safety.tilt.observe()
    # Only `update` raises: `confirm` (the later check) would answer fine, so
    # the refusal can only have come from this branch.
    safety.tilt.update = lambda d: (_ for _ in ()).throw(RuntimeError("update blew up"))
    left, right, why = safety.vet_wheel_velocity(WHEEL, WHEEL)
    assert (left, right) == (0.0, 0.0)
    assert why == "tilt guard failed"


def test_a_tilt_confirm_that_raises_refuses_the_wheels():        # 1677-79
    robot, safety = _rig()
    safety.tilt = TiltGuard(robot)
    safety.tilt.observe()
    safety.tilt.confirm = lambda v: (_ for _ in ()).throw(RuntimeError("confirm blew up"))
    left, right, why = safety.vet_wheel_velocity(WHEEL, WHEEL)
    assert (left, right) == (0.0, 0.0)
    assert "tilt guard failed" in why


def test_a_tilt_guard_that_raises_refuses_a_verb():              # 1757-59
    _, safety = _rig()
    safety.tilt = _Boom()
    assert safety.tilt_refusal("FORWARD") == "tilt guard failed"


def test_a_tilt_refusal_is_not_asked_of_a_non_motion_action():
    _, safety = _rig()
    safety.tilt = _Boom()
    assert safety.tilt_refusal("STOP") is None      # not a verb: the guard is never asked


def test_a_quiet_imu_refuses_a_straight_verb_and_not_a_turn():   # 1755
    robot, safety = _rig()
    safety.tilt = TiltGuard(robot)
    safety.tilt.observe()
    safety.tilt.unusable = lambda: True
    assert safety.tilt_refusal("FORWARD").startswith("tilt_unusable")
    assert safety.tilt_refusal("REVERSE").startswith("tilt_unusable")
    assert safety.tilt_refusal("LEFT") is None


def test_a_stairs_guard_that_raises_leaves_no_clearance():       # 1483-85
    _, safety = _rig()
    safety.stairs = _Boom()
    clearance, why = safety.stairs_clearance(1)
    assert clearance == 0.0 and why == "stairs guard failed"


def test_a_stairs_guard_that_raises_blocks_the_turn():           # 1498-1500
    _, safety = _rig()
    safety.stairs = _Boom()
    assert safety.stairs_pivot_blocked(0.5) == "stairs guard failed"


def test_no_stairs_guard_means_no_veto_and_a_zero_turn_asks_nothing():
    _, safety = _rig()
    assert safety.stairs_clearance(1) == (None, "no_stairs")
    assert safety.stairs_pivot_blocked(0.5) is None
    safety.stairs = _Boom()
    assert safety.stairs_pivot_blocked(0.0) is None     # no turn: the guard is not asked


def test_a_pivot_blocked_by_stairs_is_clamped_to_zero():         # 1668-70
    _, safety = _rig()
    safety.stairs = _Stairs(clearance=500.0, pivot="turn toward the stairs line")
    # a pure turn: opposite wheels
    left, right, why = safety.vet_wheel_velocity(-1.0, 1.0)
    assert (left, right) == (0.0, 0.0)
    assert "pivot clamped" in why and "stairs line" in why


def _turn_plan(ccw=True):
    sign = 1.0 if ccw else -1.0
    return {"kind": "turn", "left_rad_s": -sign, "right_rad_s": sign, "target": 45.0}


def test_a_verb_pivot_refused_by_the_stairs_guard_does_nothing():   # 2124
    robot, safety = _rig()
    safety.stairs = _Stairs(pivot="stairs corner")
    out = safety.run_verb(_turn_plan())
    assert out["done"] == 0.0 and out["ended"] == "clamped"
    assert "pivot refused" in out["reason"] and "stairs corner" in out["reason"]


def test_a_verb_pivot_refused_by_the_drop_guard_does_nothing():     # 2121
    robot, safety = _rig()
    safety.drop_pivot_blocked = lambda omega, folded=False: "drop ahead of the corner"
    out = safety.run_verb(_turn_plan())
    assert out["done"] == 0.0 and out["ended"] == "clamped"
    assert "pivot refused" in out["reason"] and "drop ahead" in out["reason"]


def test_the_same_verb_pivot_turns_with_no_guard_objecting():
    # The control for the two above.
    _, safety = _rig()
    out = safety.run_verb(_turn_plan())
    assert out["done"] > 0.0


# ---- the settle pass: wheels that stop being measured end the verb, never drive on ----

def _plan():
    return {"kind": "straight", "left_rad_s": WHEEL, "right_rad_s": WHEEL, "target": 0.1}


def _start(robot):
    return robot.get_wheel_state()


@pytest.fixture
def fast_settle(monkeypatch):
    monkeypatch.setattr(safety_mod, "SETTLE_WAIT_S", 0.0)


def test_settle_with_unmeasured_wheels_ends_no_feedback_at_once(monkeypatch):     # 2160
    robot, safety = _rig()
    start = _start(robot)
    monkeypatch.setattr(robot, "get_wheel_state", lambda: {"usable": False})
    out = safety._settle(_plan(), start, 0, {"done": 0.05, "ended": "complete", "reason": ""})
    assert out["ended"] == "no_feedback" and out["done"] == 0.05
    assert "before settling" in out["reason"]


def test_settle_loses_the_wheels_between_passes(monkeypatch, fast_settle):         # 2173
    robot, safety = _rig()
    start = _start(robot)
    real = robot.get_wheel_state
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        return real() if calls["n"] == 1 else {"usable": False}

    monkeypatch.setattr(robot, "get_wheel_state", flaky)
    out = safety._settle(_plan(), start, 0, {"done": 0.05, "ended": "complete", "reason": ""})
    assert out["ended"] == "no_feedback" and "while settling" in out["reason"]


def test_a_correction_that_loses_feedback_ends_the_settle(monkeypatch, fast_settle):   # 2189
    robot, safety = _rig()
    start = _start(robot)
    monkeypatch.setattr(safety, "run_verb", lambda plan: {
        "done": 0.0, "ended": "no_feedback", "reason": "the correction lost the wheels"})
    # 0.1 m asked, nothing moved: an error far over the tolerance, so a correction runs.
    out = safety._settle(_plan(), start, 0, {"done": 0.0, "ended": "complete", "reason": ""})
    assert out["ended"] == "no_feedback"
    assert out["reason"] == "the correction lost the wheels"


def test_a_correction_the_veto_stops_is_reported_stopped(monkeypatch, fast_settle):    # 2186-87
    robot, safety = _rig()
    start = _start(robot)
    monkeypatch.setattr(safety, "run_verb", lambda plan: {
        "done": 0.0, "ended": "stopped", "reason": "stop() pressed mid-correction"})
    out = safety._settle(_plan(), start, 0, {"done": 0.0, "ended": "complete", "reason": ""})
    assert out["ended"] == "stopped"
    assert out["reason"] == "stop() pressed mid-correction"


def test_wheels_lost_after_the_last_pass_end_no_feedback(monkeypatch, fast_settle):    # 2194
    robot, safety = _rig()
    start = _start(robot)
    real = robot.get_wheel_state
    # settle reads: entry, the pass check, the progress read; the closing check fails.
    seq = iter([real(), real(), real()])

    def reads():
        try:
            return next(seq)
        except StopIteration:
            return {"usable": False}

    monkeypatch.setattr(robot, "get_wheel_state", reads)
    monkeypatch.setattr(safety, "run_verb", lambda plan: {
        "done": 0.0, "ended": "clamped", "reason": "x"})
    out = safety._settle(_plan(), start, 0, {"done": 0.0, "ended": "complete", "reason": ""})
    assert out["ended"] == "no_feedback" and "while settling" in out["reason"]


# ---- helpers that must not crash a vet when the wheels cannot be read ----

def test_the_turn_since_the_scan_of_an_unreadable_body_is_zero():      # 1028-31
    robot, safety = _rig()
    robot.turn_since_scan = lambda: None           # the body keeps no heading history
    robot.sensor_age_s = lambda: 0.5               # ...but its readings have an age
    robot.get_wheel_state = lambda: (_ for _ in ()).throw(RuntimeError("no board"))
    assert safety._turn_since_scan() == 0.0
    robot.get_wheel_state = lambda: {"usable": False}
    assert safety._turn_since_scan() == 0.0
