# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_verb_budget_3410.py

PLAN-ros-alignment.md 3.410: one `POST /action` can be several verbs (a
REVERSE's line-up turns and legs, a settle's corrections), and each had
`VERB_MAX_S` of its own, so an autonomous request could outlast
`RemoteRobot`'s 10 s and read as a dead link (3.228.C's nook 8). Now they
share one `VERB_MAX_S`, from the request's arrival.

The timing tests are `tests/verb_budget_sweep.py`'s ROS chain on a virtual
clock, turns slowed to the live stack's rate.
"""
import logging
import math
from types import SimpleNamespace

import pytest

import brain.dock as docking
import robot.interface as interface
from control.remote_robot import DEFAULT_TIMEOUT_S
from robot import ros_drive
from robot.interface import REQUEST_DEADLINE, VERB_MAX_REASON, VERB_MAX_S, cut_by_time
from robot.retrace import LINE_UP_LEGS
from robot.safety import LEG_OVERHEAD_S, LINE_UP_SETTLE_MAX_S, SafetyController
from tests import corner_reverse_sweep as crs
from tests import verb_budget_sweep as vbs
from tests.test_escape_creep_389 import _agent
from tests.test_tight_home_3228 import _Nav, _Server, _trip

CUT = {"action": "reverse", "moved_m": 0.0, "stopped_short": "timeout",
       "reason": VERB_MAX_REASON, "legs": 1}


@pytest.fixture(autouse=True)
def _quiet():
    logging.disable(logging.WARNING)
    yield
    logging.disable(logging.NOTSET)


@pytest.fixture(scope="module")
def slow_runs():
    logging.disable(logging.WARNING)
    try:
        return [vbs.run(s, vbs.SLOW_TURN) for s in range(4)]
    finally:
        logging.disable(logging.NOTSET)


# ---- criterion 1: the request's time

def test_an_escapes_requests_answer_inside_the_clients_timeout(slow_runs):
    """Red on dev: 10.6-11.7 s for each start's first request."""
    s = vbs.summary(slow_runs)
    assert s["with_line_up"] >= 4
    assert s["longest_s"] <= vbs.REQUEST_BAR_S, s


def test_the_escapes_still_back_out(slow_runs):
    assert all(r["back_cm"] >= 40.0 for r in slow_runs), [r["back_cm"] for r in slow_runs]
    assert min(r["gap_cm"] for r in slow_runs) > 0.0


@pytest.mark.parametrize("spent_s", [0.0, 3.0, 4.5, 6.5, 7.5])
def test_a_request_is_bounded_from_its_arrival(spent_s):
    """A wait before the verb (the bridge, a lock) counts too, whatever is
    left; a cut one says so and is never a refusal."""
    _, world, inner, entry, chain, _ = vbs.build(0, vbs.SLOW_TURN)
    with vbs.virtual_time(chain.clock):
        _on_clock(world, inner, entry, chain)
        arrived = chain.clock.now - spent_s
        out = entry.check_and_execute("REVERSE", speed=5, duration=3.3, line_up=True,
                                      legs=LINE_UP_LEGS, arrived_at=arrived)
        assert chain.clock.now - arrived <= max(VERB_MAX_S, spent_s) + 1.0
    assert cut_by_time(out)
    assert out["backed_m"] >= -0.01


def _on_clock(world, inner, entry, chain):
    ticks = vbs._Ticks(chain)
    crs._drive(entry, inner, world, ticks, 999)
    crs._turn(entry, inner, world, ticks, vbs.cfs.corner_start(0)["turn_deg"])
    chain.run_until(chain.clock.now + 1.0)


def test_a_turn_that_took_the_time_leaves_the_back_out_to_the_next_request():
    """Run 175013's shape: no back-out starts on under LEG_OVERHEAD_S, and
    the next request, already lined up, backs out."""
    _, world, inner, entry, chain, _ = vbs.build(0, vbs.SLOW_TURN)
    with vbs.virtual_time(chain.clock):
        _on_clock(world, inner, entry, chain)
        sent, real = [], entry.robot.reverse
        entry.robot.reverse = lambda *a, **k: sent.append(1) or real(*a, **k)
        ask = {"speed": 5, "duration": 3.3, "line_up": True, "legs": LINE_UP_LEGS}
        x, y = world.x, world.y
        out = entry.check_and_execute("REVERSE", arrived_at=chain.clock.now - 4.0, **ask)
        assert cut_by_time(out) and not sent and abs(out["backed_m"]) < 0.02
        assert entry.turns >= 1
        entry.check_and_execute("REVERSE", arrived_at=chain.clock.now, **ask)
    assert sent and math.hypot(world.x - x, world.y - y) * vbs.fs.CELL_CM >= 8.0


def test_the_budget_ends_with_its_request():
    _, world, inner, entry, chain, _ = vbs.build(0)
    with vbs.virtual_time(chain.clock):
        entry.check_and_execute("LEFT", angle=5, arrived_at=chain.clock.now)
        assert REQUEST_DEADLINE.get() is None


def test_a_persons_reverse_has_no_budget():
    """No client of theirs gives up at 10 s; a cut after a long line-up would
    read as a button that does nothing."""
    _, world, inner, entry, chain, _ = vbs.build(0, vbs.SLOW_TURN)
    with vbs.virtual_time(chain.clock):
        _on_clock(world, inner, entry, chain)
        x, y = world.x, world.y
        entry.check_and_execute("REVERSE", speed=50, duration=0.5, line_up=True)
    assert math.hypot(world.x - x, world.y - y) * vbs.fs.CELL_CM >= 8.0


def test_the_budget_sits_inside_the_request_timeout():
    """What can still follow the deadline: a verb's zero and settle (3
    control periods) and the reply. The line-up's waits are cut to it."""
    assert VERB_MAX_S + 3.0 / ros_drive.CONTROL_HZ + 0.5 <= DEFAULT_TIMEOUT_S - 2.0
    assert LEG_OVERHEAD_S > LINE_UP_SETTLE_MAX_S


# ---- the wall clock, `drive: direct`

class _Clock:
    t = 100.0

    def monotonic(self):
        return self.t

    def sleep(self, dt):
        self.t += dt


class _Slow:
    """A real board's body whose wheels turn at a third of what is asked."""
    stop_count = 0

    def __init__(self, clock):
        self.clock, self.pos, self.w, self.at = clock, 0.0, 0.0, clock.t

    def _roll(self):
        self.pos += self.w * (self.clock.t - self.at) / 3.0
        self.at = self.clock.t

    def get_wheel_state(self):
        self._roll()
        side = {"position_rad": self.pos}
        return {"usable": True, "wheel_radius_m": 0.04, "track_width_m": 0.2,
                "left": side, "right": dict(side)}

    def set_wheel_velocity(self, left, right):
        self._roll()
        self.w = left


def test_a_direct_verb_ends_at_its_requests_deadline(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(interface, "time", clock)
    plan = {"kind": "straight", "left_rad_s": 0.75, "right_rad_s": 0.75, "target": 0.30,
            "wall_clock": True}
    token = REQUEST_DEADLINE.set(clock.t + 3.0)
    try:
        out = interface.carry_out_verb(_Slow(clock), plan)
    finally:
        REQUEST_DEADLINE.reset(token)
    assert (out["ended"], out["reason"]) == ("timeout", VERB_MAX_REASON)
    assert clock.t <= 103.1


class _Bridge:
    """The bridge's end of `RosDriveRobot`: every twist it is sent, onto a
    body whose wheels turn at a third of what is asked."""

    def __init__(self, clock):
        self.clock, self.body, self.twists = clock, _Slow(clock), []

    def post(self, path, json, timeout=None):
        assert path == "/cmd_vel"
        self.twists.append((self.clock.t, json["linear_m_s"], json["angular_rad_s"]))
        self.body.set_wheel_velocity(json["linear_m_s"] / 0.04, 0.0)
        return SimpleNamespace(raise_for_status=lambda: None)


@pytest.mark.parametrize("left_s", [1.5, 0.0, -2.0], ids=["mid back-out", "just past", "long past"])
def test_a_ros_verb_its_request_ran_out_on_ends_on_a_zero_twist(monkeypatch, left_s):
    """The real `_run()`: whether the deadline falls mid back-out or before
    the verb starts, the last twist on the wire is zero. Red with `_run()`'s
    closing zero taken out."""
    clock = _Clock()
    monkeypatch.setattr(ros_drive, "time", clock)
    bridge = _Bridge(clock)
    robot = ros_drive.RosDriveRobot(bridge.body, "http://bridge")
    robot._http = bridge
    monkeypatch.setattr(robot, "describe", lambda: SimpleNamespace(verbs=SimpleNamespace(step_m=0.30)))
    token = REQUEST_DEADLINE.set(clock.t + left_s)
    try:
        out = robot.reverse(speed=5, duration=3.3)
    finally:
        REQUEST_DEADLINE.reset(token)
    assert cut_by_time(out)
    assert bridge.twists[-1][1:] == (0.0, 0.0)
    moving = [t for t, v, w in bridge.twists if v or w]
    if left_s > 0:
        assert out["moved_m"] < 0.0 and moving and max(moving) <= 100.0 + left_s
    else:
        assert out["moved_m"] == 0.0 and not moving      # no time left: it never sets off
    assert clock.t <= 100.0 + max(0.0, left_s) + 0.5


def test_a_settle_does_not_outlast_its_request(monkeypatch):
    """3.89's known limit: a verb done near the cap still ran up to three
    corrections, each with a budget of its own."""
    import robot.safety as safety_mod
    clock = _Clock()
    monkeypatch.setattr(interface, "time", clock)
    monkeypatch.setattr(safety_mod, "time", clock)
    body = _Slow(clock)
    safety = object.__new__(SafetyController)
    safety.robot = body
    monkeypatch.setattr(SafetyController, "run_verb", lambda self, plan: interface.carry_out_verb(body, plan))
    start = body.get_wheel_state()
    plan = {"kind": "straight", "left_rad_s": 5.0, "right_rad_s": 5.0, "target": 0.30}
    token = REQUEST_DEADLINE.set(clock.t + 0.5)
    try:
        out = safety._settle(plan, start, 0, {"done": 0.2, "ended": "complete", "reason": None})
    finally:
        REQUEST_DEADLINE.reset(token)
    assert out["ended"] == "complete" and clock.t <= 100.6


# ---- the robot server hands the arrival on, for autonomy only

@pytest.mark.parametrize("driver, budget", [("brain", True), ("twin-dpad", False)])
def test_the_server_counts_from_the_arrival(monkeypatch, driver, budget):
    from fastapi.testclient import TestClient
    import robot.server as server
    seen = []
    real = SafetyController.check_and_execute

    def spy(self, action, **kw):
        seen.append(kw.get("arrived_at"))
        return real(self, action, **kw)
    monkeypatch.setattr(SafetyController, "check_and_execute", spy)
    with TestClient(server.create_app()) as client:
        client.post("/action", json={"action": "LEFT", "angle": 10}, headers={"x-driver": driver})
    assert len(seen) == 1 and (seen[0] is not None) is budget


# ---- the brain asks again, once

def test_the_trip_asks_again_once_for_a_back_out_its_time_ran_out_on():
    body = _Server(near_m=0.12)
    trip = _trip(body, _Nav([]))
    asked = []

    def execute(action, **kw):
        asked.append(action)
        return dict(CUT, backed_m=0.01)
    trip.safety.check_and_execute = execute
    trip._begin_escape("test")
    for _ in range(10):
        if trip._escaping > 0:
            trip._escape_step()
    assert asked == ["REVERSE"] * (docking.ESCAPE_BACKS + 1)


@pytest.mark.parametrize("answer", [dict(CUT, backed_m=0.09), dict(CUT), {"moved_m": 0.0},
                                    dict(CUT, reason=None, backed_m=0.0)])
def test_the_trip_counts_any_other_back_out(answer):
    trip = _trip(_Server(near_m=0.12), _Nav([]))
    trip.safety.check_and_execute = lambda action, **kw: dict(answer)
    trip._begin_escape("test")
    trip._escape_step()
    assert trip._escaping == docking.ESCAPE_BACKS - 1


def _escaping(results):
    agent, asked = _agent(results)
    agent._pending = ["REVERSE", ("CREEP",), ("OPEN",)]
    return agent, asked


def test_explore_asks_again_once():
    agent, asked = _escaping([dict(CUT, backed_m=0.0) for _ in range(3)])
    agent._do_pending()
    assert agent._pending[0] == "REVERSE"
    agent._do_pending()
    assert [a for a, _ in asked] == ["REVERSE", "REVERSE"]
    assert agent._pending == [("CREEP",), ("OPEN",)]


def test_explore_asks_again_before_a_face():
    """Review: a FACE after a REVERSE that only turned was tried from the
    same place, and its refusal charged the sighting."""
    agent, asked = _agent([dict(CUT, backed_m=0.0), {"moved_m": 0.3}])
    agent._pending = ["REVERSE", ("FACE", (1.0, 1.0), 90, True, True), "FORWARD"]
    agent._do_pending()
    assert agent._pending[:2] == ["REVERSE", ("FACE", (1.0, 1.0), 90, True, True)]


def test_a_stalls_back_off_asks_again_once():
    trip = _trip(_Server(near_m=0.12), _Nav([]))
    asked = []
    trip.safety.check_and_execute = lambda a, **kw: asked.append(a) or dict(CUT, backed_m=0.0)
    trip._back_off()
    assert trip._moves == ["back"]
    trip._moves.pop(0)
    trip._back_off()
    assert asked == ["REVERSE", "REVERSE"] and "back" not in trip._moves


def test_the_runners_back_off_asks_once_a_tick():
    """Review: two REVERSEs in one tick could reach B3.3's 30 s."""
    from types import SimpleNamespace
    from control.mission_runner import MissionRunner
    asked = []
    runner = SimpleNamespace(
        _log_line=lambda line: None, _refused_forwards=3, retry_cooldown_s=1.0, _stuck_episodes=1,
        retry_limit=3, clock=lambda: 0.0, agent=SimpleNamespace(safety=SimpleNamespace(
            check_and_execute=lambda a: asked.append(a) or dict(CUT, backed_m=0.0))))
    MissionRunner._back_off(runner)
    assert asked == ["REVERSE"] and runner._cooldown_until == 1.0


def test_a_turn_with_no_time_left_is_still_a_refusal():
    """Review: explore reads an executed turn as a turn made."""
    from robot.safety import SafetyViolation
    _, world, inner, entry, chain, _ = vbs.build(0)
    with vbs.virtual_time(chain.clock), pytest.raises(SafetyViolation):
        entry.check_and_execute("LEFT", angle=45, arrived_at=chain.clock.now - VERB_MAX_S)


def test_a_later_leg_that_only_turned_keeps_the_last_legs_answer():
    from tests.test_corner_legs import _nudged
    world, robot, safety = _nudged()
    real, n = safety._check_and_execute_leg, []

    def leg(action, *a, **kw):
        if action != "REVERSE":
            return real(action, *a, **kw)
        n.append(1)
        return real(action, *a, **kw) if len(n) == 1 else dict(CUT)
    safety._check_and_execute_leg = leg
    out = safety.check_and_execute("REVERSE", speed=5, duration=1.0, line_up=True, legs=4)
    assert len(n) == 2 and out["legs"] == 1
    assert cut_by_time(out) and out["backed_m"] > 0.0 and out.get("moved_m") != 0.0


def test_explore_moves_on_after_a_back_out_that_moved():
    agent, _ = _escaping([dict(CUT, backed_m=0.12)])
    agent._do_pending()
    assert agent._pending == [("CREEP",), ("OPEN",)]


def _creeping(results, ends=("REVERSE",)):
    agent, asked = _agent(results)
    agent._creep_room = lambda way: False     # inside a nook: astern_occluded, 0.0 cm
    agent._pending = [("CREEP", list(ends)), ("OPEN",)]
    return agent, asked


def test_a_creep_back_that_only_lined_up_is_asked_again_once():
    """Live, nook 0's survey, 2026-12-23: the creep's REVERSE turned 60 deg,
    ran out of time, and the escape went on to OPEN without backing out."""
    agent, asked = _creeping([dict(CUT, backed_m=0.0) for _ in range(3)])
    agent._do_pending()
    assert agent._pending[0][:2] == ("CREEP", ["REVERSE"])
    agent._do_pending()
    assert [a for a, _ in asked] == ["REVERSE", "REVERSE"]
    assert agent._pending == [("OPEN",)]


@pytest.mark.parametrize("answer", [dict(CUT, backed_m=0.12), dict(CUT), {"moved_m": 0.0}])
def test_any_other_creep_back_is_not_asked_again(answer):
    agent, _ = _creeping([answer])
    agent._do_pending()
    assert agent._pending == [("OPEN",)]


def test_a_dropped_repeat_does_not_spend_the_next_reverses():
    agent, _ = _escaping([dict(CUT, backed_m=0.0) for _ in range(3)])
    agent._do_pending()                       # queues the repeat ...
    agent._pending = [("CREEP", []), "REVERSE", ("OPEN",)]     # ... which is dropped
    agent._do_pending()
    assert agent._pending[0] == "REVERSE", "the later REVERSE lost its own repeat"
