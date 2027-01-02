# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""tests/test_watchdog_waiting_verb.py

`PLAN-ros-alignment.md` 3.455: under `drive: ros` a verb that waited is not ended by the watchdog on
a stamp from before its wait, and a verb that a stop ended before it moved does not say it ran.

The fault is forced, not timed. The verb is held past the watchdog's second with the ROS plugin
posting, and let go as the plugin pauses for less than `ROS_SILENCE_S`. On the code before 3.455 a
watchdog poll always falls in that pause and reads the verb's own old stamp."""

import time

import pytest

import robot.server as server
from control.remote_robot import RemoteRobot
from robot.motion import SafetyViolation
from tests.conftest import ASGI_BASE_URL
from tests.test_stop_outlives import LEFT, ME, SPIN, WAIT_S, Rig

BRAIN = {"x-driver": "brain"}
PAUSE_S = 0.25              # two watchdog polls, and under ROS_SILENCE_S (0.5)
OVER_S = 1.2                # longer than the watchdog's second


@pytest.fixture
def rig(monkeypatch):
    made = []

    def make(*a, **kw):
        made.append(Rig(monkeypatch, *a, **kw))
        return made[-1]
    yield make
    for r in made:
        if r.stack:
            r.stack.chain.revive()
        r.close()


def pause(r):
    """The plugin stops posting. The bridge and the chain live on."""
    r.stack.alive.clear()
    r.stack._beat.join()


def verb(r, body=LEFT, **headers):
    return r.send("/action", body, **headers)


def begun(r):
    """Wait until the verb streams its twists."""
    n = r.robot_ros.verbs_through_ros
    return lambda: r.wait_for(lambda: r.robot_ros.verbs_through_ros > n, "the verb never began")


@pytest.fixture
def ros(rig):
    def make(**kw):
        r = rig("ros", **kw)
        r.robot_ros = r.stack.robot
        return r
    return make


def held_verb(r, place, body, headers):
    """A verb waiting at `place` for longer than the watchdog's second."""
    real = r.send
    r.send = lambda path, b, hold=None, **h: real(path, b, hold, **{**h, **headers})
    try:
        got = r.held(place, "/action", body)
    finally:
        del r.send
    time.sleep(OVER_S)
    return got


# ---------- the cut ----------

@pytest.mark.parametrize("who", [ME, BRAIN], ids=["person", "brain"])
@pytest.mark.parametrize("goals,place", [(True, "read"), (False, "taken")])
def test_a_verb_that_waited_is_not_cut(ros, who, goals, place):
    r = ros(goals=goals)
    asked, let_go = held_verb(r, place, LEFT, who)
    before = r.pose()
    pause(r)
    let_go()
    time.sleep(PAUSE_S)
    r.stack.ros_up()
    answer = asked.answer()
    assert answer["executed"] is True and not answer["result"].get("superseded"), answer
    assert r.pose() != before


def test_the_stamp_never_goes_back_for_a_ros_verb(ros):
    r = ros()
    asked, let_go = held_verb(r, "taken", LEFT, ME)
    pause(r)
    newest = r.cell("state")["last_command_at"]
    start = begun(r)
    let_go()
    start()
    assert r.cell("state")["last_command_at"] == newest
    r.stack.ros_up()
    asked.answer()


def test_a_ros_verb_still_stamps_when_nothing_newer_came(ros):
    """It is a word from a driver: with an older stamp it counts, from its arrival."""
    r = ros()
    pause(r)
    old = r.cell("state")["last_command_at"]
    start, sent = begun(r), time.monotonic()
    asked = verb(r)
    start()
    assert sent <= r.cell("state")["last_command_at"] <= time.monotonic()
    assert r.cell("state")["last_command_at"] > old
    r.stack.ros_up()
    asked.answer()


def test_a_wheels_post_that_waited_keeps_its_arrival_stamp(rig):
    """On purpose: a standing command from a driver silent for longer than the watchdog's second must
    not get another one (3.454 found that the old stamp is what ends it)."""
    r = rig("direct")
    sent = time.monotonic()
    asked, let_go = r.held("taken", "/wheels", SPIN)
    arrived_by = time.monotonic()
    time.sleep(OVER_S)
    r.cell("state")["last_command_at"] = time.monotonic()       # someone else's newer word
    let_go()
    assert asked.answer()["executed"]
    assert sent <= r.cell("state")["last_command_at"] <= arrived_by


# ---------- what a verb that never moved says ----------

def test_a_verb_whose_plugin_died_is_ended_by_the_watchdog_and_says_so(ros):
    r = ros()
    before, start = r.pose(), begun(r)
    pause(r)
    asked = verb(r)
    start()
    answer = asked.answer()
    assert r.pose() == before
    assert (answer["executed"], answer["reason"]) == (False, "stopped"), answer
    assert answer["detail"] == "the watchdog stopped this LEFT before it moved the robot"
    health = r.client.get("/health").json()
    assert health["last_stop_reason"]["detail"] == answer["detail"]     # 3.164: never the watchdog's own record
    assert health["refusal_counts"]["stopped"] == 1


def early(r, stop, body=LEFT, **headers):
    """A verb under way that has not driven yet, `stop()`, and its answer."""
    start = begun(r)
    pause(r)
    asked = verb(r, body, **headers)
    start()
    stop()
    r.stack.ros_up()
    return asked.answer()


def test_a_verb_a_stop_ended_before_it_moved_says_so(ros):
    r = ros()
    before = r.pose()
    answer = early(r, r.stop)
    assert r.pose() == before
    assert (answer["executed"], answer["reason"]) == (False, "stopped"), answer
    assert answer["detail"] == "a person's stop ended this LEFT before it moved the robot"


def test_the_reason_that_the_stop_wrote_is_kept(ros):
    """`stopped` is the verb's answer. Why the robot stopped is what the stop itself wrote (review)."""
    r = ros()
    why = {"reason": "driver_gone", "detail": "its connection closed", "driver": "brain", "at": time.monotonic()}

    def gone():
        r.stack.robot.stop()
        r.cell("state")["last_stop_reason"] = why
    assert early(r, gone, **BRAIN)["reason"] == "stopped"
    assert r.cell("state")["last_stop_reason"] is why
    assert early(r, r.stop)["reason"] == "stopped"
    assert r.client.get("/health").json()["last_stop_reason"]["reason"] == "person_stop"


def test_a_refusal_during_the_verb_is_not_why_the_watchdog_stopped_it(ros):
    """The brain is refused while a person's verb stands still, then the watchdog ends the verb."""
    r = ros()
    start = begun(r)
    pause(r)
    asked = verb(r)
    start()
    assert r.client.post("/action", json=LEFT, headers=BRAIN).json()["reason"] == "preempted"
    answer = asked.answer()
    why = r.client.get("/health").json()["last_stop_reason"]
    assert (why["reason"], why["driver"], why["detail"]) == ("stopped", ME["x-driver"], answer["detail"])


def test_under_a_persons_stop_the_brain_hears_person_stop_once(ros):
    r = ros()
    answer = early(r, r.stop, **BRAIN)
    assert (answer["executed"], answer["reason"]) == (False, "person_stop"), answer
    assert r.client.get("/health").json()["refusal_counts"] == {"person_stop": 1}


def test_reserve_latched_during_the_verb_answers_by_its_own_name(ros):
    r = ros()

    def reserve():
        r.cell("ladder").level = server.RESERVE
        r.stack.robot.stop()
    assert early(r, reserve, **BRAIN)["reason"] == server.BATTERY_RESERVE


def test_a_verb_that_drove_and_was_then_cut_is_answered_as_before(ros):
    r = ros()
    asked = verb(r, {"action": "LEFT", "angle": 180})
    before = r.pose()
    r.wait_for(lambda: r.pose() != before, "it never turned")
    r.stop()
    answer = asked.answer()
    assert answer["executed"] is True and answer["result"]["superseded"] is True, answer


def test_a_tap_that_the_same_persons_next_tap_replaces_is_answered_as_before(ros):
    """Its twist may still be on its way, so the server cannot say it did not run."""
    r = ros()
    start = begun(r)
    pause(r)
    first = verb(r)
    start()
    again = begun(r)
    second = verb(r, {"action": "RIGHT", "angle": 30})
    again()
    r.stack.ros_up()
    assert first.answer()["executed"] is True and first.answer()["result"]["superseded"] is True
    assert second.answer()["executed"] is True


def stub_verb(r, monkeypatch, result, drive=False, stop=True):
    """The safety layer answers `result` for the next verb, after a wheel command and a stop."""
    def carried(*_a, **_kw):
        if drive:
            r.stack.robot.set_wheel_velocity(1.0, 1.0)
        if stop:
            r.stack.robot.stop()
        return result
    monkeypatch.setattr(r.cell("safety"), "check_and_execute", carried)


STOPPED_REVERSE = {"action": "reverse", "moved_m": 0.0, "stopped_short": "stopped", "reason": "a stop"}


@pytest.mark.parametrize("what,body,result,drive,stop,executed", [
    ("a stop in the settle before a line-up", {"action": "REVERSE"}, STOPPED_REVERSE, False, True, False),
    ("a line-up turn that drove", {"action": "REVERSE"}, STOPPED_REVERSE, True, True, True),
    ("out of time, with no stop", {"action": "REVERSE"}, {"moved_m": 0.0, "stopped_short": "timeout"}, False, False, True),
    ("out of time, after a refused line-up's own stop", {"action": "REVERSE"},
     {"moved_m": 0.0, "stopped_short": "timeout"}, False, True, True),
    ("a camera step", {"action": "LOOK_LEFT"}, {"superseded": True}, False, True, True),
])
def test_which_answers_change(ros, monkeypatch, what, body, result, drive, stop, executed):
    r = ros()
    pause(r)
    stub_verb(r, monkeypatch, result, drive, stop)
    assert verb(r, body).answer()["executed"] is executed, what


def test_a_twist_held_at_zero_after_a_stop_is_not_motion(ros):
    robot = ros().stack.robot
    n = robot.wheel_drives
    robot.stop()
    robot.set_wheel_velocity(1.0, 1.0)
    robot.set_wheel_velocity(0.0, 0.0)
    assert robot.wheel_drives == n


# ---------- the brain ----------

def cut_brain_verb(r):
    pause(r)
    start = begun(r)
    asked = verb(r, **BRAIN)
    start()
    return asked


def test_after_a_cut_verb_the_brains_claim_lapses_and_its_next_verb_moves(ros):
    r = ros()
    answer = cut_brain_verb(r).answer()
    assert (answer["executed"], answer["reason"]) == (False, "stopped"), answer
    assert r.client.get("/health").json()["authority_holder"] is None
    r.stack.ros_up()
    r.wait_for(lambda: r.client.get("/health").json()["drive"]["ros_up"], "ROS never came back")
    before = r.pose()
    assert r.client.post("/action", json=LEFT, headers=BRAIN).json()["executed"] is True
    assert r.pose() != before


def test_the_brains_client_raises_for_it(ros):
    r = ros()
    pause(r)
    robot = RemoteRobot(ASGI_BASE_URL, client=r.client)
    with pytest.raises(SafetyViolation, match="the watchdog stopped this LEFT"):
        robot.turn_left(90)
