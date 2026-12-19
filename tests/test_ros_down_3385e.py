# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_ros_down_3385e.py

`PLAN-ros-alignment.md` 3.385.E, the G3 fix: with ROS's container killed
mid-mission an `explore` mission must end `failed`, naming ROS, inside 3.24
G3.1's 3 s. On the Jetson (2026-12-18) it never ended: explore holds a nav2
goal and sends no `/action`, so 3.24's refusal never reached it, and 3.76's
`_bridge_blip` waited on every 503 from the goal route, up to
BRIDGE_BLIPS_MAX in a row.

The robot server already knows the container is dead: its actuator's 20 Hz
`/wheels` pulse silent past ROS_SILENCE_S (3.24 G3). A failed goal call now
carries that (`x-ros-silent-s`, a refused goal's `ros_silent_s`), and
explore ends on it. A failed goal call with the pulse alive stays 3.76's
blip. Each test here was seen to fail without the fix.
"""

import threading
import time

import httpx
import pytest

import robot.server as server
from brain.explore import RosDown
from control.mission_runner import FAILED, MissionRunner
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld
from tests.test_explore import FakeNav
from tests.test_review_376e import _BlipNav, _explore
from tests.test_ros_fallback import ROS_SILENCE, Stack
from world.bridge_faults import ROS_SILENT_HEADER, RETRYABLE_HEADER, ros_silent_from_headers


# ---------- the robot server: says ROS is down beside a failed goal call ----------


class _GoalWorld:
    """The stack's world plus a bridge's goal routes, which fail while
    `bridge_up` is False (a dead container, or a lone blip)."""

    def __init__(self, inner):
        self.inner = inner
        self.bridge_up = True
        self.hold = False                        # the bridge answering a start-up hold

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def _call(self, reply):
        if self.hold:
            req = httpx.Request("POST", "http://bridge/goal")
            raise httpx.HTTPStatusError("503", request=req, response=httpx.Response(
                503, request=req, json={"error": "nav2 starting", "hold": "nav2_starting"}))
        if not self.bridge_up:
            raise httpx.ConnectError("container is gone",
                                     request=httpx.Request("GET", "http://bridge/goal"))
        return reply

    def set_goal(self, x_m, y_m):
        return self._call({"accepted": True, "goal_id": "g1"})

    def get_goal(self):
        return self._call({"goal": None})

    def cancel_goal(self):
        return self._call({"cancelled": False})


@pytest.fixture
def goal_stack(monkeypatch):
    real_get_world, built = server.get_world, {}

    def keep(*a, **kw):
        built["world"] = _GoalWorld(real_get_world(*a, **kw))
        return built["world"]

    monkeypatch.setattr(server, "get_world", keep)
    s = Stack(monkeypatch)
    s.world = built["world"]
    yield s
    s.close()


def _die(stack):
    stack.ros_down()
    stack.world.bridge_up = False
    time.sleep(ROS_SILENCE + 0.1)


def test_a_goal_read_with_ros_dead_says_for_how_long(goal_stack):
    goal_stack.ros_up()
    time.sleep(0.3)
    _die(goal_stack)
    r = goal_stack.client.get("/world/goal")
    assert r.status_code == 503 and r.headers.get(RETRYABLE_HEADER) == "true", r.text
    silent = ros_silent_from_headers(r.headers)
    assert silent is not None and silent >= ROS_SILENCE, r.headers
    d = goal_stack.client.delete("/world/goal")
    assert ros_silent_from_headers(d.headers) is not None, d.headers


def test_a_goal_refused_with_ros_dead_says_for_how_long(goal_stack):
    goal_stack.ros_up()
    time.sleep(0.3)
    _die(goal_stack)
    r = goal_stack.client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0},
                               headers={"x-driver": "brain"}).json()
    assert r["accepted"] is False and r["reason"] == "ros_unavailable", r
    assert r.get("retryable") is True and r.get("ros_silent_s", 0) >= ROS_SILENCE, r


def test_a_lone_failed_goal_call_with_ros_alive_says_nothing_of_ros(goal_stack):
    """3.76's case: the pulse alive, one bridge call lost -- a blip."""
    goal_stack.ros_up()
    time.sleep(0.3)
    goal_stack.world.bridge_up = False
    r = goal_stack.client.get("/world/goal")
    assert r.status_code == 503 and ROS_SILENT_HEADER not in r.headers, r.headers
    p = goal_stack.client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0},
                               headers={"x-driver": "brain"}).json()
    assert p["accepted"] is False and "ros_silent_s" not in p, p


def test_a_ros_never_heard_is_starting_not_down(goal_stack):
    goal_stack.world.bridge_up = False
    time.sleep(ROS_SILENCE + 0.1)
    r = goal_stack.client.get("/world/goal")
    assert r.status_code == 503 and ROS_SILENT_HEADER not in r.headers, r.headers


def test_a_mangled_silence_header_reads_as_none():
    assert ros_silent_from_headers({ROS_SILENT_HEADER: "soon"}) is None
    assert ros_silent_from_headers({}) is None and ros_silent_from_headers(None) is None
    assert ros_silent_from_headers({ROS_SILENT_HEADER: "0.62"}) == 0.62


# ---------- explore: ends on it, and still rides out a blip ----------


def _ros_dead_503(silent=True, silent_s="1.2"):
    headers = {RETRYABLE_HEADER: "true", **({ROS_SILENT_HEADER: silent_s} if silent else {})}
    return httpx.HTTPStatusError(
        "503", request=httpx.Request("GET", "http://r/world/goal"),
        response=httpx.Response(503, headers=headers,
                                json={"detail": "ros_unavailable: container is gone"}))


def _with_goal(nav_cls=_BlipNav):
    agent, nav = _explore(nav_cls)
    for _ in range(30):
        agent.step()
        if agent._goal is not None:
            break
    assert agent._goal is not None, "explore never sent a goal -- the test proves nothing"
    return agent, nav


def test_a_goal_read_with_ros_down_ends_the_search():
    agent, nav = _with_goal()
    nav.blip = _ros_dead_503()
    agent.step()                                 # the first: a wait (review 1)
    with pytest.raises(RosDown, match="ROS is down"):
        agent.step()


def test_a_goal_read_503_with_ros_alive_is_still_a_wait():
    """3.76 kept: the same 503 without the server's word is a blip."""
    agent, nav = _with_goal()
    nav.blip = _ros_dead_503(silent=False)
    for _ in range(5):
        assert agent.step().action == "WAIT"


class _RefusingNav(FakeNav):
    """A goal route refusing every goal as the robot server does with ROS dead."""

    ros_silent_s = 1.2

    def set_goal(self, x_m, y_m):
        self.calls.append(("set", round(x_m, 2), round(y_m, 2)))
        r = {"accepted": False, "reason": "ros_unavailable", "retryable": True,
             "bridge_status": None, "detail": "the ROS bridge did not take the goal"}
        return {**r, "ros_silent_s": self.ros_silent_s} if self.ros_silent_s is not None else r


def test_a_goal_refused_with_ros_down_ends_the_search():
    agent, nav = _explore(_RefusingNav)
    with pytest.raises(RosDown):
        for _ in range(30):
            agent.step()
    sets = [c for c in nav.calls if c[0] == "set"]
    assert len(sets) == 2, sets                  # the second refusal in a row ends it


def test_a_goal_refused_with_ros_alive_is_still_a_wait():
    agent, nav = _explore(_RefusingNav)
    nav.ros_silent_s = None
    for _ in range(30):
        agent.step()
    assert any(c[0] == "set" for c in nav.calls)


class _DyingNav(_BlipNav):
    """Alive, then dead from the `die_after`-th read on: the robot server's
    503 with `x-ros-silent-s` once the pulse has been silent, without it on
    the first read after the kill (inside ROS_SILENCE_S)."""

    die_after = None

    def get_goal(self):
        if self.die_after is not None:
            self.die_after -= 1
            if self.die_after < 0:
                self.blip = _ros_dead_503(silent=self.die_after < -1)
        return super().get_goal()


def test_the_runner_ends_failed_naming_ros_within_two_reads():
    before = set(threading.enumerate())     # earlier tests' threads are not this one's
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    nav = _DyingNav(robot)
    runner = MissionRunner(robot, target_object="red backpack", policy="explore",
                           navigator=nav, world=MockWorld(grid), max_steps=400,
                           clock=lambda: grid.sim_time, idle=robot.pass_time)
    runner.start()
    ticks_after = None
    for _ in range(200):
        if nav.goal is not None and nav.die_after is None:
            nav.die_after = 0                            # ROS dies now
            ticks_after = 0
        if not runner.tick():
            break
        if ticks_after is not None:
            ticks_after += 1
    status = runner.status()
    assert ticks_after is not None, "explore never sent a goal"
    assert status["outcome"] == FAILED, status
    assert status.get("end_code") == "ros_unavailable", status
    assert "ROS is down" in str(status.get("end_reason") or status.get("error")), status
    assert ticks_after <= 2, f"ran {ticks_after} ticks after ROS died"
    # The threads this test left, not the process's: 92 were alive late in the
    # board's serial run, from earlier tests (3.385.E fix11).
    mine = [t.name for t in threading.enumerate() if t not in before]
    assert len(mine) < 50, mine


# ---------- review 1 (both reviewers): a debounce ----------
# One failed goal call during a stall that silenced the pulse (a robot
# server stalled on the Jetson at 15 W can give both at once) ended the
# mission. Since the review: the silence must be at least ROS_DOWN_END_S
# (1.0 s) on ROS_DOWN_CALLS (2) failed goal calls in a row.


def test_one_stall_is_a_wait():
    agent, nav = _with_goal()
    nav.blip = _ros_dead_503(silent_s="1.2")
    assert agent.step().action == "WAIT"         # one silent failure: a wait
    nav.blip = False
    agent.step()                                 # answered: the count starts again
    nav.blip = _ros_dead_503(silent_s="1.2")
    assert agent.step().action == "WAIT"


def test_two_consecutive_silent_failures_end_it():
    agent, nav = _with_goal()
    nav.blip = _ros_dead_503(silent_s="1.2")
    assert agent.step().action == "WAIT"
    with pytest.raises(RosDown, match="ROS is down"):
        agent.step()


def test_a_silence_under_the_end_bar_is_never_an_end():
    agent, nav = _with_goal()
    nav.blip = _ros_dead_503(silent_s="0.73")
    for _ in range(5):
        assert agent.step().action == "WAIT"


# ---------- review 3-5: one rule, the record, a copyable error ----------


def test_a_hold_while_ros_is_silent_carries_no_silence(goal_stack):
    """A ROS booting again: the bridge answers (a hold) before the actuator
    posts. Its stale pulse must not read as ROS down (review 2)."""
    goal_stack.ros_up()
    time.sleep(0.3)
    goal_stack.ros_down()
    time.sleep(ROS_SILENCE + 0.1)
    goal_stack.world.hold = True
    r = goal_stack.client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0},
                               headers={"x-driver": "brain"}).json()
    assert r["accepted"] is False and r["reason"] == "nav2_starting", r
    assert "ros_silent_s" not in r, r
    g = goal_stack.client.get("/world/goal")
    assert g.status_code == 503 and ROS_SILENT_HEADER not in g.headers, g.headers


def test_a_refused_goal_that_ends_the_mission_is_recorded_first():
    agent, nav = _explore(_RefusingNav)
    events = []
    real = agent._event
    agent._event = lambda name, **kw: (events.append(name), real(name, **kw))
    with pytest.raises(RosDown):
        for _ in range(30):
            agent.step()
    assert events.count("goal_refused") == 2, events


def test_ros_down_survives_pickle_and_copy():
    import copy
    import pickle
    e = RosDown(1.2, "a goal call", "gone")
    for back in (pickle.loads(pickle.dumps(e)), copy.copy(e)):
        assert str(back) == str(e) and back.code == "ros_unavailable"


# ---------- second review: one unbroken outage, no reset on no answer ----------


class _Wall:
    """The wall clock `_ros_silent()` reads (the server's silence is wall time)."""

    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def test_two_stalls_far_apart_do_not_end_it():
    """Review 2, finding 1: a silent failure, minutes with no goal call, then
    another brief stall ended a healthy mission."""
    agent, nav = _with_goal()
    agent._wall = wall = _Wall()
    nav.blip = _ros_dead_503(silent_s="1.2")
    assert agent.step().action == "WAIT"         # stall 1
    wall.t += 300.0                              # minutes later, no goal call between
    nav.blip = _ros_dead_503(silent_s="1.1")     # stall 2: a new outage, not the first's
    assert agent.step().action == "WAIT"


def test_one_unbroken_outage_still_ends_it():
    agent, nav = _with_goal()
    agent._wall = wall = _Wall()
    nav.blip = _ros_dead_503(silent_s="1.2")
    assert agent.step().action == "WAIT"
    wall.t += 0.65
    nav.blip = _ros_dead_503(silent_s="1.85")
    with pytest.raises(RosDown):
        agent.step()


def test_a_call_with_no_answer_neither_adds_nor_resets():
    """Review 2, finding 2: a ReadTimeout in the brain's own client (no
    response) reset the count, so a dead ROS fell back to the 40 blips."""
    agent, nav = _with_goal()
    agent._wall = wall = _Wall()
    nav.blip = _ros_dead_503(silent_s="1.2")
    assert agent.step().action == "WAIT"
    wall.t += 0.65
    nav.blip = httpx.ReadTimeout("no answer", request=httpx.Request("GET", "http://r"))
    assert agent.step().action == "WAIT"
    wall.t += 0.65
    nav.blip = _ros_dead_503(silent_s="2.5")
    with pytest.raises(RosDown):
        agent.step()


def test_ros_down_keeps_no_live_exception_and_no_none_in_its_words():
    """Review 2, finding 3."""
    import pickle
    exc = httpx.ConnectError("gone", request=httpx.Request("GET", "http://r"))
    e = RosDown(1.2, "a goal call", exc)
    assert isinstance(e.detail, str) and "gone" in e.detail
    assert pickle.loads(pickle.dumps(e)).detail == e.detail
    assert "None" not in str(RosDown(1.2, "the goal"))


# ---------- third review: a 1.0 s tolerance, and only the server's own replies count ----------


def test_reply_latency_asymmetry_inside_the_tolerance_is_one_outage():
    """Review 3, finding 1: 0.3 s restarted the count when the second reply
    came back 0.5 s slower than the first."""
    agent, nav = _with_goal()
    agent._wall = wall = _Wall()
    nav.blip = _ros_dead_503(silent_s="1.2")
    assert agent.step().action == "WAIT"
    wall.t += 0.65
    nav.blip = _ros_dead_503(silent_s="1.35")    # 1.2 + 0.65 - 0.5
    with pytest.raises(RosDown):
        agent.step()


def test_a_flap_past_the_tolerance_restarts_at_one():
    agent, nav = _with_goal()
    agent._wall = wall = _Wall()
    nav.blip = _ros_dead_503(silent_s="1.2")
    assert agent.step().action == "WAIT"
    wall.t += 5.0
    nav.blip = _ros_dead_503(silent_s="1.5")     # < 1.2 + 5.0 - 1.0: a new outage
    assert agent.step().action == "WAIT"
    assert agent._ros_silent_calls == 1


def test_a_good_read_between_stalls_forgets_the_first():
    agent, nav = _with_goal()
    agent._wall = _Wall()
    nav.blip = _ros_dead_503(silent_s="1.2")
    agent.step()
    nav.blip = False
    agent.step()
    assert agent._ros_silent_calls == 0 and agent._ros_silent_last is None


class _GrowingRefusals(_RefusingNav):
    silences = None

    def set_goal(self, x_m, y_m):
        self.ros_silent_s = self.silences.pop(0) if self.silences else None
        self.wall.t += 0.65
        return super().set_goal(x_m, y_m)


def test_refused_goals_under_the_tolerance_end_it():
    agent, nav = _explore(_GrowingRefusals)
    agent._wall = nav.wall = _Wall()
    nav.silences = [1.2, 1.35]                   # the second 0.5 s short of 1.2 + 0.65
    with pytest.raises(RosDown):
        for _ in range(30):
            agent.step()


def test_a_proxy_error_without_the_servers_headers_leaves_the_count():
    """Review 3, finding 2: a 502 from ngrok says nothing about ROS."""
    agent, nav = _with_goal()
    agent._wall = wall = _Wall()
    nav.blip = _ros_dead_503(silent_s="1.2")
    assert agent.step().action == "WAIT"
    wall.t += 0.65
    req = httpx.Request("GET", "http://r/world/goal")
    nav.blip = httpx.HTTPStatusError("502", request=req, response=httpx.Response(502, request=req))
    assert agent.step().action == "WAIT"
    assert agent._ros_silent_calls == 1
    wall.t += 0.65
    nav.blip = _ros_dead_503(silent_s="2.5")
    with pytest.raises(RosDown):
        agent.step()
