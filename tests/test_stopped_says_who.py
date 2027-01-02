# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""tests/test_stopped_says_who.py

`PLAN-ros-alignment.md` 3.462: an answer `stopped` names who ended the move, when the server knows.

`SAID` is the robot server's sentences. They are held against the real server's answers here, and
`tests/test_ui_stopped_says_who_3462.py` feeds the same ones to the page, which reads how they begin."""

import threading
import time

import pytest

import robot.server as server
from tests.test_stop_outlives import LEFT, ME, SPIN, WAIT_S, rig as plain_rig  # noqa: F401
from tests.test_watchdog_waiting_verb import early, rig, ros  # noqa: F401

SAID = {
    "overtaken": "a stop was pressed after this LEFT was sent; it was not carried out",
    "verb-person": "a person's stop ended this LEFT before it moved the robot",
    "verb-watchdog": "the watchdog stopped this LEFT before it moved the robot",
    "verb-other": "a stop ended this LEFT before it moved the robot",
    "wheels-person": "a person's stop landed while this command was applied",
    "wheels-watchdog": "the watchdog stopped this command as it was applied",
    "wheels-other": "a stop landed while this command was applied",
}


def watchdog_fires(r):
    """The server's own watchdog, on a stamp made old. Returns once its stop is in."""
    state, robot = r.cell("state"), r.cell("robot")
    state["watchdog_stop_from"], n = -1, robot.stop_count
    end = time.monotonic() + WAIT_S
    while state["watchdog_stop_from"] < 0 or robot.stop_count == n:
        assert time.monotonic() < end, "the watchdog never fired"
        state["last_command_at"] = time.monotonic() - 5.0       # a post from the plugin may refresh it
        time.sleep(0.01)
    state["last_command_at"] = time.monotonic()


def person(r):
    r.stop()


def autopilot(r):
    assert r.client.post("/stop", json={}, headers={"x-driver": "brain"}).json()["executed"]


def signal(r):
    """What the robot server's `signal_stop()` does as it goes down. That stop ranks as a person's, and
    nobody pressed one."""
    r.cell("batt")["requested"] = {"by": server.DRIVER_SHUTDOWN, "at": time.monotonic()}
    r.cell("stop")(x_driver=server.DRIVER_SHUTDOWN, x_stop_tap=server.NO_TAP, x_stop_ends="")


def why(r):
    return r.client.get("/health").json()["last_stop_reason"]


# ---------- a verb under `drive: ros` that never drove ----------

@pytest.mark.parametrize("stop,said,left", [
    (person, "verb-person", "person_stop"), (watchdog_fires, "verb-watchdog", "stopped"), (autopilot, "verb-other", None)])
def test_a_verb_that_never_drove_says_who_ended_it(ros, stop, said, left):  # noqa: F811
    r = ros()
    before = r.pose()
    answer = early(r, lambda: stop(r))
    assert r.pose() == before
    assert answer == {"executed": False, "reason": "stopped", "detail": SAID[said]}
    assert (why(r) or {}).get("reason") == left         # as before 3.462: that stop's own, or none


@pytest.mark.parametrize("first,then", [(person, watchdog_fires), (watchdog_fires, person)])
def test_a_persons_stop_beside_the_watchdogs_is_the_persons(ros, first, then):  # noqa: F811
    """The second stop lands as the verb has ended and its answer is about to be made."""
    r = ros()
    real = r.cell("ended_unmoved")

    def both(*a, **kw):
        then(r)
        return real(*a, **kw)
    r.cells["ended_unmoved"].cell_contents = both
    answer = early(r, lambda: first(r))
    assert answer == {"executed": False, "reason": "stopped", "detail": SAID["verb-person"]}
    assert why(r)["detail"] == SAID["verb-person"]      # written when the watchdog stopped it too, as before


def test_a_watchdog_stop_from_before_the_verb_is_not_named(ros):  # noqa: F811
    r = ros()
    watchdog_fires(r)
    assert early(r, lambda: autopilot(r))["detail"] == SAID["verb-other"]


def test_a_persons_stop_from_before_the_verb_is_not_named(ros):  # noqa: F811
    r = ros()
    r.stop()
    assert early(r, lambda: watchdog_fires(r))["detail"] == SAID["verb-watchdog"]


def test_a_verb_overtaken_before_it_began_keeps_its_words(plain_rig):  # noqa: F811
    r = plain_rig()
    asked, let_go = r.held("door", "/action", LEFT)
    r.stop()
    let_go()
    assert asked.answer()["detail"] == SAID["overtaken"]


# ---------- a `/wheels` post under `drive: direct` ----------

def landing(r, *stops, body=SPIN):
    """A wheel post with `stops` landing between its stop count and its write. Returns its answer and
    what ran from that write on."""
    robot, ran, real = r.robot, [], r.robot.set_wheel_velocity
    asked_who = r.cell("overtaken")

    def write(left, right):
        if (left or right) and not ran:
            def land():
                for s in stops:
                    s(r)
            t = threading.Thread(target=land)
            t.start()
            t.join(WAIT_S)
            assert not t.is_alive()
            ran.append("write")
        elif ran:
            ran.append("zero")
        return real(left, right)

    def overtaken(driver):
        if ran:
            ran.append("who")
        return asked_who(driver)
    robot.set_wheel_velocity = write
    r.cells["overtaken"].cell_contents = overtaken
    try:
        return r.client.post("/wheels", json=body, headers=ME).json(), ran
    finally:
        del robot.set_wheel_velocity


@pytest.mark.parametrize("stops,said", [
    ((person,), "wheels-person"), ((watchdog_fires,), "wheels-watchdog"), ((autopilot,), "wheels-other"),
    ((signal,), "wheels-other"),
    ((person, watchdog_fires), "wheels-person"), ((watchdog_fires, person), "wheels-person")])
def test_a_wheel_post_says_who_stopped_it_once_the_wheels_are_at_zero(plain_rig, stops, said):  # noqa: F811
    r = plain_rig()
    with r.client:                          # its lifespan: the watchdog's loop runs
        answer, ran = landing(r, *stops)
        assert r.wheels() == (0.0, 0.0)
    assert ran[:2] == ["write", "zero"], "something ran before the wheels had their zero"
    assert answer == {"executed": False, "reason": "stopped", "detail": SAID[said]}
    assert why(r)["detail"] == SAID[said]               # as before 3.462: this answer's own


def test_a_wheel_post_with_no_stop_drives(plain_rig):  # noqa: F811
    r = plain_rig()
    answer, ran = landing(r)
    assert answer["executed"] and r.wheels() == (-1.0, 1.0)
    assert ran == ["write"]
