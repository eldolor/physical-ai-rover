# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_tight_home_3228.py

PLAN-ros-alignment.md 3.228.B (`docs/plans/ros-alignment/3.228-trip-home-fails.md`,
section B): the trip home from a tight spot.

* 3.229 follow-up (d): the brain's controller passes an `astern_occluded`
  REVERSE to a body that re-vets every move (the robot server over HTTP),
  and only that refusal; an in-process body is unchanged.
* F4: the trip home backs out first when it starts wedged, or when a goal
  is aborted with the robot unmoved; the time reserve counts the escape.
* The in-process sweep's numbers (`tests/tight_home_sweep.py`), one seed
  each way, pinned.
"""

import pytest

import brain.dock as docking
from robot.safety import SafetyController, SafetyViolation


def ROVER_PASS():          # 3.316: the trip home's pass clearance, the Rover's
    from tests.rover_geometry import PASS_CLEARANCE_M
    return PASS_CLEARANCE_M

ROVER_BOX = (-7.1, 3.2, -10.7, 8.5)


class _Body:
    """A body with a scan (open floor, or a return at `near_m` ahead),
    wheels reporting, and verbs that record what reached it."""

    def __init__(self, near_m=None, vets=None, ranges=None):
        self.ranges = ranges if ranges is not None else [3.0] * 360
        if near_m is not None:
            for a in range(-20, 21):
                self.ranges[180 + a] = near_m
        self.done = []
        if vets is not None:
            self.vets_moves_on_server = lambda: vets

    def describe(self):
        # Y8 (3.278): the brain reads its body's geometry from the robot.
        from tests.rover_geometry import BODY
        return BODY

    def get_scan(self, max_range_m=None):
        return {"usable": True, "angle_min_deg": -180.0, "angle_increment_deg": 1.0,
                "range_min_m": 0.02, "range_max_m": 12.0, "ranges_m": list(self.ranges)}

    def get_wheel_state(self):
        return {"usable": True}

    def get_odometry(self):
        return {"usable": False}

    def get_depth_grid(self):
        return {"usable": False}

    def get_distance(self):
        return 0.0

    def lidar_self_box_cm(self):
        return ROVER_BOX

    def reverse(self, speed=50, duration=0.5):
        self.done.append(("REVERSE", speed, duration))
        return {"action": "reverse"}

    def drive_forward(self, speed=50, duration=0.5):
        self.done.append(("FORWARD", speed, duration))
        return {"action": "drive_forward"}

    def stop(self):
        return {}


class _Server(_Body):
    """A body that says the robot server re-vets its moves."""

    def vets_moves_on_server(self):
        return True


# ---- (d): astern_occluded is passed on, and only that ----------------------

def test_an_in_process_body_still_refuses_astern_occluded():
    body = _Body()
    safety = SafetyController(body, 20.0)
    assert safety.reverse_clearance() == (0.0, "astern_occluded")
    with pytest.raises(SafetyViolation, match="astern_occluded"):
        safety.check_and_execute("REVERSE", speed=5, duration=1.0)
    assert body.done == []


def test_a_body_the_server_revets_gets_the_astern_occluded_reverse():
    body = _Server()
    safety = SafetyController(body, 20.0)
    assert safety.defer_astern_occluded is True
    safety.check_and_execute("REVERSE", speed=5, duration=1.0)
    assert body.done == [("REVERSE", 5, 1.0)]


def test_other_refusals_stay_in_the_brain():
    # 3.248 widened (d): a measured retrace room under the bar is passed on
    # too (the server's track is denser, and it may line up first); it is
    # still refused here for an in-process body.
    body = _Server()
    safety = SafetyController(body, 20.0)
    safety._retrace_room = lambda: 10.0
    safety.footprint_clearance = lambda *a, **k: (None, "scan_footprint_no_target")
    safety.check_and_execute("REVERSE", speed=50, duration=1.0)
    assert body.done == [("REVERSE", 50, 1.0)]
    body.done.clear()
    local = _Body()
    safety = SafetyController(local, 20.0)
    safety._retrace_room = lambda: 10.0
    safety.footprint_clearance = lambda *a, **k: (None, "scan_footprint_no_target")
    with pytest.raises(SafetyViolation, match="retrace"):
        safety.check_and_execute("REVERSE", speed=50, duration=1.0)
    # A forward refusal is untouched.
    near = _Server(near_m=0.05)
    with pytest.raises(SafetyViolation):
        SafetyController(near, 20.0).check_and_execute("FORWARD", speed=50, duration=1.0)
    assert body.done == [] and local.done == [] and near.done == []


@pytest.mark.parametrize("answer", [False, None, "yes", OSError("down")])
def test_only_a_plain_true_defers(answer):
    class _Odd(_Body):
        def vets_moves_on_server(self):
            if isinstance(answer, Exception):
                raise answer
            return answer
    assert SafetyController(_Odd(), 20.0).defer_astern_occluded is False


def test_the_gate_and_remote_robot_pass_the_answer_through():
    from control.mission_runner import _HaltGate
    from control.remote_robot import RemoteRobot
    assert RemoteRobot.__new__(RemoteRobot).vets_moves_on_server() is True
    assert _HaltGate(_Server(), lambda: True).vets_moves_on_server() is True
    assert _HaltGate(_Body(), lambda: True).vets_moves_on_server() is False
    assert SafetyController(_HaltGate(_Server(), lambda: True), 20.0).defer_astern_occluded is True


# ---- F4: wedged, the escape, the reserve ------------------------------------

def test_wedged_reads_the_bar_and_the_turn_room():
    assert docking.wedged(SafetyController(_Body(), 20.0)) is False
    # Something 12 cm ahead of the lidar: forward under the bar.
    assert docking.wedged(SafetyController(_Body(near_m=0.12), 20.0)) is True
    # Something beside the body inside the corner radius plus the margin.
    ranges = [3.0] * 360
    ranges[180 + 90] = 0.20
    side = SafetyController(_Body(ranges=ranges), 20.0)
    assert docking.turn_room_cm(side) < docking.TURN_MARGIN_CM
    # Review: a wall beside the body with the way ahead open is not wedged.
    assert docking.no_turn_room(side) is True and docking.wedged(side) is False


def test_a_malformed_scan_is_unknown_not_an_error():
    class _Bad(_Body):
        def get_scan(self, max_range_m=None):
            return {"usable": True, "ranges_m": [0.1] * 360}     # no angles
    safety = SafetyController(_Body(), 20.0)
    safety.robot = _Bad()
    assert docking.turn_room_cm(safety) is None and docking.no_turn_room(safety) is False


@pytest.mark.parametrize("answer", ["yes", 1, OSError("down")])
def test_the_gate_wants_exactly_true(answer):
    from control.mission_runner import _HaltGate

    class _Odd(_Body):
        def vets_moves_on_server(self):
            if isinstance(answer, Exception):
                raise answer
            return answer
    gate = _HaltGate(_Odd(), lambda: True)
    assert gate.vets_moves_on_server() is False
    assert SafetyController(gate, 20.0).defer_astern_occluded is False


class _Nav:
    def __init__(self, states):
        self.states = list(states)
        self.goals = []

    def set_goal(self, x, y):
        self.goals.append((x, y))
        return {"accepted": True, "goal_id": len(self.goals)}

    def get_goal(self):
        return {"goal": {"state": self.states.pop(0) if self.states else "active"}}

    def cancel_goal(self):
        return {}


def _trip(body, nav, pose=None, bar=20.0):
    pose = pose or {"usable": True, "x_m": 2.0, "y_m": 2.0, "heading_deg": 0.0}
    t = [0.0]

    def clock():
        t[0] += 1.0
        return t[0]
    return docking.ReturnTrip(docking.dock_from_pose({"usable": True, "x_m": 0.0, "y_m": 0.0, "heading_deg": 0.0}), nav,
                              SafetyController(body, bar), lambda: dict(pose), clock)


def test_a_wedged_start_backs_out_at_creep_speed_before_the_goal():
    body = _Server(near_m=0.12)
    nav = _Nav([])
    trip = _trip(body, nav)
    trip.step()
    assert body.done == [("REVERSE", docking.NUDGE_SPEED, docking.ESCAPE_BACK_S)]
    assert nav.goals == [] and trip.escapes == 1
    for _ in range(docking.ESCAPE_BACKS):
        trip.step()
    # Still wedged (the fake body never moves): ESCAPE_BACKS in all, then the goal.
    assert [d[0] for d in body.done] == ["REVERSE"] * docking.ESCAPE_BACKS
    assert len(nav.goals) == 1


def test_an_open_start_goes_straight_to_the_goal():
    body = _Server()
    nav = _Nav([])
    _trip(body, nav).step()
    assert body.done == [] and len(nav.goals) == 1


def test_an_unmoved_abort_while_wedged_backs_out():
    body = _Server()
    nav = _Nav(["aborted"])
    trip = _trip(body, nav)
    trip.step()                         # open: the goal
    assert len(nav.goals) == 1
    body.ranges[180] = 0.12             # now wedged, and the robot never moved
    trip.step()                         # the abort
    assert trip.escapes == 1 and body.done == []
    trip.step()
    assert body.done == [("REVERSE", docking.NUDGE_SPEED, docking.ESCAPE_BACK_S)]


def test_a_refused_escape_reverse_ends_the_escape():
    body = _Body(near_m=0.20)           # no server: astern_occluded refused here
    nav = _Nav([])
    trip = _trip(body, nav)
    assert docking.wedged(trip.safety)
    trip.step()
    assert body.done == [] and "escape REVERSE refused" in trip.log[-1]
    # Bug pass: a refused first REVERSE queues `_back_off`'s creep forward
    # (once per place), then the goal.
    assert trip._moves == ["nudge"]
    trip.step()
    assert body.done == [("FORWARD", docking.NUDGE_SPEED, docking.NUDGE_S)]
    trip.step()
    assert len(nav.goals) == 1


def test_a_blind_forward_reading_is_not_wedged():
    safety = SafetyController(_Body(near_m=0.12), 20.0)
    safety.forward_clearance = lambda grid=None: (0.0, "ahead_not_observed")
    assert docking.wedged(safety) is False


def test_off_means_no_wedge_check(monkeypatch):
    monkeypatch.setattr(docking, "ESCAPE_BACKS", 0)
    body = _Server(near_m=0.12)
    nav = _Nav([])
    trip = _trip(body, nav)
    trip.step()
    assert body.done == [] and len(nav.goals) == 1 and trip.escapes == 0


def test_the_reserve_counts_the_escape_only_when_wedged_and_close():
    budget = docking.HomeBudget({"x_m": 0.0, "y_m": 0.0, "heading_deg": 0.0}, pass_m=ROVER_PASS)
    pose = {"usable": True, "x_m": 1.0, "y_m": 0.0}
    asked = []

    def is_wedged(answer):
        def f():
            asked.append(answer)
            return answer
        return f
    th = budget.t_home(budget.path_m(lambda: {}, pose, 0.0))
    # Far from the line: not asked at all.
    assert budget.reserve_reason(lambda: {}, pose, 0.0, th + 100, None, None,
                                 is_wedged=is_wedged(True)) is None
    assert asked == []
    left = th + docking.ESCAPE_RESERVE_S / 2
    assert budget.reserve_reason(lambda: {}, pose, 0.0, left, None, None,
                                 is_wedged=is_wedged(False)) is None
    why = budget.reserve_reason(lambda: {}, pose, 0.0, left, None, None, is_wedged=is_wedged(True))
    assert "back out first" in why and budget.last["escape_s"] == docking.ESCAPE_RESERVE_S


    def boom():
        raise OSError("scan lost")
    assert budget.reserve_reason(lambda: {}, pose, 0.0, left, None, None, is_wedged=boom) is None


# ---- the sweep, one seed each way (B1's numbers are in the section file) -----

def test_the_sweep_one_nook_before_and_after(monkeypatch):
    """3.418's nook trip, 3.228's own harness until 3.446. That one drives in by
    whole FORWARDs and, with the simulator's row measured to the bumper, parks at
    20.0 cm ahead, where `wedged()` asks for under 20: no trip of its 40 begins
    with an escape. This one parks at a seeded 13 to 19 cm."""
    from tests import tight_home_sweep, wedged_bar_sweep
    monkeypatch.setattr(docking, "WEDGED_AHEAD_CM", docking.WEDGED_AHEAD_CM)     # nook_trip sets it per arm
    monkeypatch.setattr(docking.ReturnTrip, "_move", docking.ReturnTrip._move)           # and counts through it
    args = ("fix", 40, 2, "long", tight_home_sweep.nooks(41)[40])
    after = wedged_bar_sweep.nook_trip(args)
    monkeypatch.setattr(docking, "ESCAPE_BACKS", 0)
    before = wedged_bar_sweep.nook_trip(args)
    assert before["in_nook"] and 13.0 <= before["forward_cm"] < 19.0
    assert not before["can_spin"] and before["return"] == "failed"
    assert before["reason"] == "nav2_aborted" and before["plan_failures"] >= 2
    assert after["return"] == "docked" and after["escapes"] >= 1
    assert min(before["min_gap_cm"], after["min_gap_cm"]) > 0.0
