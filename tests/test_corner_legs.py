# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_corner_legs.py

PLAN-ros-alignment.md 3.256 criterion 5 (fast): the user's D2, "back out in
legs" -- a lined-up REVERSE whose covered lane ends before the distance it
asked for lines up again with the next part of the track and backs out
again, bounded: at most `legs` legs, never more than it asked for, ended by
a stop, a later leg's refusal keeping what was won; `legs` never reaches the
body. And D1: a person's REVERSE (one leg) lines up. The sweeps (criteria
1-4) are `tests/test_corner_reverse_sweep.py` (slow tier) and
`tests/test_corner_reverse.py`.

3.376.B: the body here casts no mast, so the lidar sees the floor astern and
the seen floor would let a REVERSE back out without a line-up. This file pins
3.256's mechanism, so the seen floor is held off.
"""
import logging
import math

import pytest

from robot import retrace
from robot.body import nominal
from robot.safety import SafetyController, SafetyViolation, verb_speed_m_s
from sim.grid_world import GridWorld
from sim.mock_robot import MockRobot
from tests import corner_reverse_sweep as crs
from tests import covered_floor_sweep as cfs
import tests.rover_geometry as rg

ASKED_CM = 30.0          # a creep REVERSE plans one whole 30 cm move (sim/mock_robot.py)


@pytest.fixture(autouse=True, scope="module")
def _seen_floor_off():
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(retrace.RetraceTrack, "seen_on", False)
        yield


@pytest.fixture(autouse=True)
def _quiet():
    logging.disable(logging.WARNING)
    yield
    logging.disable(logging.NOTSET)


def _nudged():
    """A D-pad style track: three short nudges with turns between, the last
    turn leaving no straight lane behind."""
    world = GridWorld(list(crs.ROOM), {}, x=2.0, y=3.0, theta=0.0)
    robot = MockRobot(world, render=False)
    safety = SafetyController(robot, 20.0, self_box_cm=cfs.ROVER_BOX)
    clock = crs._Clocked(robot, wall=False)
    for cm, deg in ((12, 20), (12, 20), (12, -25)):
        crs._drive(safety, robot, world, clock, cm)
        crs._turn(safety, robot, world, clock, deg)
    return world, robot, safety


def _back_cm(world, x, y):
    return math.hypot(world.x - x, world.y - y) * crs.CELL_CM


def test_the_creep_backs_out_in_legs_along_the_track():
    world, robot, safety = _nudged()
    x, y = world.x, world.y
    out = safety.check_and_execute("REVERSE", speed=crs.CREEP_SPEED, duration=1.0,
                                   line_up=True, legs=retrace.LINE_UP_LEGS)
    assert 2 <= out["legs"] <= retrace.LINE_UP_LEGS
    assert _back_cm(world, x, y) >= 15.0
    # Never more than the REVERSE asked for, over all its legs.
    assert out["backed_m"] * 100.0 <= ASKED_CM + 0.5


def test_the_legs_are_bounded():
    world, robot, safety = _nudged()
    out = safety.check_and_execute("REVERSE", speed=crs.CREEP_SPEED, duration=1.0,
                                   line_up=True, legs=2)
    assert out["legs"] <= 2


def test_one_leg_is_the_reverse_as_before():
    # A person's (the robot server passes legs=1): one line-up, one back-out.
    world, robot, safety = _nudged()
    calls = []
    real = safety._check_and_execute_leg

    def leg(*a, **kw):
        if a and a[0] == "REVERSE":
            calls.append(kw)
        return real(*a, **kw)
    safety._check_and_execute_leg = leg
    out = safety.check_and_execute("REVERSE", speed=crs.CREEP_SPEED, duration=1.0, line_up=True)
    assert len(calls) == 1 and "legs" not in out


def test_without_line_up_there_are_no_legs():
    world, robot, safety = _nudged()
    th = world.theta
    with pytest.raises(SafetyViolation):
        safety.check_and_execute("REVERSE", speed=50, duration=1.0, legs=4)
    assert world.theta == th


def test_a_stop_after_a_leg_ends_the_legs():
    world, robot, safety = _nudged()
    real, n = safety._check_and_execute_leg, []

    def leg(*a, **kw):
        out = real(*a, **kw)
        if a and a[0] == "REVERSE":
            n.append(1)
            robot.stop()                     # a person's Stop, just after the leg
        return out
    safety._check_and_execute_leg = leg
    out = safety.check_and_execute("REVERSE", speed=crs.CREEP_SPEED, duration=1.0,
                                   line_up=True, legs=4)
    assert len(n) == 1 and out["legs"] == 1


def test_a_later_legs_refusal_keeps_what_was_won():
    world, robot, safety = _nudged()
    x, y = world.x, world.y
    real, n = safety._line_up_for_reverse, []

    def line_up(need, corrective=False, gains=()):
        n.append(corrective)
        if len(safety._legs_seen) > 1:
            return "line-up LEFT 9 deg refused (test)", None
        return real(need, corrective=corrective, gains=gains)
    safety._legs_seen = []
    leg_real = safety._check_and_execute_leg

    def leg(*a, **kw):
        if a and a[0] == "REVERSE":
            safety._legs_seen.append(1)
        return leg_real(*a, **kw)
    safety._check_and_execute_leg = leg
    safety._line_up_for_reverse = line_up
    out = safety.check_and_execute("REVERSE", speed=crs.CREEP_SPEED, duration=1.0,
                                   line_up=True, legs=4)          # does not raise
    assert out["legs"] == 1
    assert len(safety._legs_seen) == 2                            # the second was tried
    assert _back_cm(world, x, y) > 0.0


def test_legs_never_reach_the_body():
    world, robot, safety = _nudged()
    seen = []
    real = robot.verb_done

    def done(action, plan, outcome, **kw):
        seen.append(kw)
        return real(action, plan, outcome, **kw)
    robot.verb_done = done
    safety.check_and_execute("REVERSE", speed=crs.CREEP_SPEED, duration=1.0,
                             line_up=True, legs=4)
    assert seen and all("legs" not in kw and "line_up" not in kw
                        and "leg_target_m" not in kw for kw in seen)


def test_a_body_without_plans_is_asked_speed_times_duration():
    world, robot, safety = _nudged()
    robot.verb_plan = lambda *a, **kw: None
    assert safety._asked_reverse_m("REVERSE", {"speed": 50, "duration": 0.5}) == pytest.approx(
        verb_speed_m_s(50, rg.VERB_STEP_M) * 0.5)


def test_a_line_up_turn_keeps_the_outline_on_covered_floor():
    # 3.256 amendment 1: every heading a chosen turn passes keeps the outline
    # (inset by PIVOT_COVER_INSET_CM) on covered cells.
    track = retrace.RetraceTrack(nominal())
    t, s = 0.0, 0.0
    for _ in range(60):                       # 30 cm straight at heading 0
        track.update(t, s, 0.0)
        t, s = t + 0.05, s + 0.005
    assert track._pivot_pose_covered(t, 0.0)
    assert not track._pivot_pose_covered(t, 45.0)   # a corner swings onto floor never covered
    assert track.line_up_deg(t, 5.0, on_cover=True) == 0.0


def test_the_legs_share_one_verbs_time():
    # The legs of one REVERSE fit inside LEGS_MAX_S of the request's time
    # (the brain's 10 s RemoteRobot request); out of time, the REVERSE ends
    # "timeout" with VERB_MAX_REASON, as a verb cut at VERB_MAX_S does.
    from robot.interface import VERB_MAX_REASON
    from robot.safety import LEG_OVERHEAD_S, LEGS_MAX_S
    world, robot, safety = _nudged()
    t = iter([0.0] + [LEGS_MAX_S - LEG_OVERHEAD_S] * 10)
    safety.legs_clock = lambda: next(t)
    out = safety.check_and_execute("REVERSE", speed=crs.CREEP_SPEED, duration=1.0,
                                   line_up=True, legs=4)
    assert out["legs"] == 1
    assert out["stopped_short"] == "timeout" and out["reason"] == VERB_MAX_REASON


def test_a_later_legs_back_out_is_cut_to_the_deadline_after_its_line_up():
    # Review (/code-review on 07040678): a line-up's turns and waits can
    # outlast LEG_OVERHEAD_S, so the leg's distance is judged after them.
    from robot.safety import LEGS_MAX_S
    world, robot, safety = _nudged()
    now = {"t": 0.0}
    safety.legs_clock = lambda: now["t"]
    real = safety._line_up_for_reverse
    calls = []

    def slow_line_up(need, corrective=False, gains=()):
        calls.append(1)
        out = real(need, corrective=corrective, gains=gains)
        if len(seen) >= 1:
            now["t"] = LEGS_MAX_S + 1.0     # a later leg's line-up ran past the deadline
        return out
    safety._line_up_for_reverse = slow_line_up
    seen = []
    leg_real = safety._check_and_execute_leg

    def leg(*a, **kw):
        before = safety._wheel_travel_m()
        try:
            return leg_real(*a, **kw)
        finally:
            if a and a[0] == "REVERSE":
                seen.append(abs(safety._wheel_travel_m() - before))
    safety._check_and_execute_leg = leg
    out = safety.check_and_execute("REVERSE", speed=crs.CREEP_SPEED, duration=1.0,
                                   line_up=True, legs=4)
    assert len(seen) >= 2 and seen[1] < 1e-6, seen     # the late leg backed out nothing
    assert seen[0] > 0.0 and out["backed_m"] > 0.0


def test_a_line_up_is_not_silenced_by_its_own_starting_cells():
    # Review: the starting heading's own cells are not tested.
    track = retrace.RetraceTrack(nominal())
    t, s = 0.0, 0.0
    for _ in range(60):
        track.update(t, s, 0.0)
        t, s = t + 0.05, s + 0.005
    snap = track._snapshot()
    snap._pivot_pose_covered = lambda now, turn: turn != 0.0
    track._snapshot = lambda: snap
    assert track.line_up_deg(t, 5.0, on_cover=True) == 0.0
