# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_mission_pause_3288.py -- 3.288.B: a person's D-pad press pauses the
mission, it resumes when they let go, and only Stop ends it
(`docs/plans/ros-alignment/3.288-dpad-ends-mission.md`, the user's option 2).

* Criterion 1 (the pause): after the refusal that tells the brain of the
  press, no wheel verb and no goal until the person's authority lapses; the
  status reads `paused` on every tick of the hold; no hold ends the mission.
  Stop during a hold ends it `cancelled`/`stop`.
* Criterion 2 (the resume): the next goal under 2 s after the lapse, and the
  survey ends as an uninterrupted one does -- three of the 21 paired surveys
  run here; all 21 are pinned from `evaluations/pause-3288/`.
* Criterion 3 (safety unchanged): through the real robot server (ASGI), the
  only thing a paused brain sends is LOOK_CENTER, and the robot does not move
  for it; an autonomous holder still ends the mission `failed`.
"""

import json
import time
from pathlib import Path

import pytest

from control.mission_runner import CANCELLED, EXHAUSTED, FAILED, HOLD_PROBE_S, MissionRunner
from control.remote_robot import RemoteRobot
from robot.interface import Preempted, StoppedByPerson
from robot.server import create_app
from tests import pause_sweep_3288 as ps
from tests.conftest import ASGI_BASE_URL, asgi_client

EVAL = Path(__file__).resolve().parent.parent / "evaluations" / "pause-3288"
RESUME_BAR_S = 2.0


def _rows(name):
    return [json.loads(x) for x in (EVAL / name).read_text().splitlines() if x.startswith("{")]


# ---------- criteria 1-2 in process: the sweep's own harness ----------

@pytest.mark.parametrize("i", [1, 3, 6])          # scaled_house: holds 1 s, 8 s, 300 s
def test_a_dpad_hold_pauses_a_survey_which_resumes_and_ends_as_uninterrupted(i):
    house, start = ps.sweep_starts()[i]
    r = ps.run(house, start, hold_s=ps.HOLDS_S[i % len(ps.HOLDS_S)],
               press_after=ps.PRESS_AFTER[i % len(ps.PRESS_AFTER)])
    assert r["pressed"], r
    assert r["outcome"] == EXHAUSTED and r["cancelled_by"] is None, r
    assert r["coverage"] >= 0.95, r
    assert r["wheel_after_refusal"] == 0, r
    assert r["paused_seen"] == r["held_ticks"], r
    assert r["resume_s"] is not None and r["resume_s"] < RESUME_BAR_S, r
    # No time limit on a hold, and the time paused is not the survey's (the
    # pause starts at the brain's first refused command, which can come
    # seconds after the press: explore may be waiting then, sending nothing).
    assert r["paused_s"] > 0, r


def test_the_recorded_sweeps_meet_the_bars():
    """Criterion 2's bar was measured first (21 of 21 exhausted on dev
    cd9c9d53, `baseline.jsonl`); the paired run, the same starts with a hold
    in each, met it (`paired.jsonl`)."""
    base, paired = _rows("baseline.jsonl"), _rows("paired.jsonl")
    assert len(base) == len(paired) == 21
    assert [r["outcome"] for r in base] == [EXHAUSTED] * 21
    assert [(r["house"], r["start"]) for r in base] == [(r["house"], r["start"]) for r in paired]
    assert [r["outcome"] for r in paired] == [EXHAUSTED] * 21
    assert all(r["pressed"] and r["coverage"] >= 0.95 for r in paired)
    assert all(r["wheel_after_refusal"] == 0 for r in paired)
    assert all(r["paused_seen"] == r["held_ticks"] for r in paired)
    assert max(r["resume_s"] for r in paired) < RESUME_BAR_S
    assert sorted({r["hold_s"] for r in paired}) == sorted(ps.HOLDS_S)


# ---------- a person's Stop during a hold, and the other refusals ----------

class _Refusing(ps.HeldRobot):
    """A robot whose refusal changes mid-hold: a person holds it, then
    presses Stop (or another driver takes it)."""

    then = None

    def _gate(self, name):
        if self.then is not None and name == "look_center":
            raise self.then
        super()._gate(name)


def _held_survey(then):
    house, start = ps.sweep_starts()[0]
    grid = ps.build_world(house)
    (cx, cy), theta, _room = start
    grid.x, grid.y, grid.theta = cx + 0.5, cy + 0.5, theta
    robot = _Refusing(grid, render=False)
    person = ps.Person(grid, 3600.0)
    robot.person = person
    nav = ps.HeldNav(robot, person, 2)
    runner = MissionRunner(robot, job="survey", policy="explore", navigator=nav,
                           world=ps.MockWorld(grid), clock=lambda: grid.sim_time,
                           idle=robot.pass_time)
    runner.start()
    while runner.tick() and not runner.status()["paused"]:
        pass
    assert runner.status()["paused"], runner.status()["log_tail"]
    sets = len([c for c in nav.calls if c[0] == "set"])
    robot.then = then
    t0 = grid.sim_time
    while runner.tick():
        assert grid.sim_time - t0 < 3 * HOLD_PROBE_S, "the pause did not hear it"
    assert len([c for c in nav.calls if c[0] == "set"]) == sets
    return runner.status()


def test_stop_during_a_hold_ends_the_mission_cancelled_by_stop():
    st = _held_survey(StoppedByPerson("twin-dpad pressed Stop -- autonomy stays stopped "
                                      "until a new mission starts"))
    assert st["outcome"] == CANCELLED and st["cancelled_by"] == "stop", st
    assert st["paused"] is None


def test_an_autonomous_holder_during_a_hold_still_ends_it_failed():
    st = _held_survey(Preempted("brain is driving -- one autonomous driver at a time, "
                                "so brain was refused until it lapses"))
    assert st["outcome"] == FAILED, st


# ---------- criterion 3: through the real robot server's arbitration ----------

class _Spy(RemoteRobot):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.sent = []

    def _action(self, action, **kwargs):
        self.sent.append(action)
        return super()._action(action, **kwargs)


def test_a_paused_brain_sends_only_the_probe_and_never_moves_the_body():
    """A person holds the robot for 2.5 s (a D-pad verb every 0.3 s, as the
    twin's hold refreshes). The brain, paused, sends LOOK_CENTER only, every
    one refused `preempted`; the body does not move for any of it; once the
    person stops, the brain gets the robot back within the lapse and a
    probe, and the mission runs on."""
    client = asgi_client(create_app())
    try:
        robot = _Spy(ASGI_BASE_URL, client=client)
        runner = MissionRunner(robot, target_object="red backpack", max_steps=40)
        runner.start()
        assert runner.tick()
        assert client.post(ASGI_BASE_URL + "/action", json={"action": "LOOK_LEFT"},
                           headers={"x-driver": "twin-dpad"}).json()["executed"]
        assert runner.tick()
        assert runner.status()["paused"]["by"] == "twin-dpad", runner.status()["log_tail"]
        robot.sent.clear()
        odo0 = robot.get_odometry()
        end = time.monotonic() + 2.5
        last = 0.0
        while time.monotonic() < end:
            if time.monotonic() - last >= 0.3:
                last = time.monotonic()
                client.post(ASGI_BASE_URL + "/action", json={"action": "LOOK_LEFT"},
                            headers={"x-driver": "twin-dpad"})
            assert runner.tick()
            assert runner.status()["paused"], runner.status()["log_tail"]
        assert robot.sent and set(robot.sent) == {"LOOK_CENTER"}, robot.sent
        odo1 = robot.get_odometry()
        assert (odo1.get("x_m"), odo1.get("y_m"), odo1.get("theta_deg")) == \
            (odo0.get("x_m"), odo0.get("y_m"), odo0.get("theta_deg"))
        released = time.monotonic()
        while runner.status()["paused"]:
            assert runner.tick()
            assert time.monotonic() - released < 1.0 + 2 * HOLD_PROBE_S + 0.5
        while runner.tick():
            pass
        st = runner.status()
        assert st["outcome"] != CANCELLED, st
        assert st["holds"]["count"] == 1
    finally:
        client.close()


# ---------- review fixes (/code-review of 3.288.B), each red first ----------

def test_a_hold_open_at_the_end_is_closed_and_stops_counting():
    """The end in a hold left `_held` open: `paused` set after the end and
    `holds.held_s` growing with the clock for ever."""
    house, start = ps.sweep_starts()[0]
    grid = ps.build_world(house)
    (cx, cy), theta, _room = start
    grid.x, grid.y, grid.theta = cx + 0.5, cy + 0.5, theta
    robot = ps.HeldRobot(grid, render=False)
    robot.person = ps.Person(grid, 3600.0)
    nav = ps.HeldNav(robot, robot.person, 2)
    runner = MissionRunner(robot, job="survey", policy="explore", navigator=nav,
                           world=ps.MockWorld(grid), clock=lambda: grid.sim_time,
                           idle=robot.pass_time)
    runner.start()
    while runner.tick() and not runner.status()["paused"]:
        pass
    for _ in range(10):
        runner.tick()
    runner.stop()
    st = runner.status()
    assert st["paused"] is None and st["outcome"] == CANCELLED, st
    held = st["holds"]["held_s"]
    assert held > 0
    robot.pass_time(30.0)
    assert runner.status()["holds"]["held_s"] == held


def test_a_probe_that_fails_for_no_link_reason_ends_the_mission_failed():
    st = _held_survey(RuntimeError("robot server answered 500"))
    assert st["outcome"] == FAILED and "probe failed" in st["end_reason"], st


@pytest.mark.parametrize("whose", ["own", "persons"])
def test_a_goal_at_the_probe_resumes_only_if_it_is_the_missions_own(whose):
    """`a nav2 goal is active` at the probe: the mission's own last accepted
    goal resumes it (review: the pause held on while nav2 drove it); any
    other goal -- a person's tap-to-goal after the mission's own (Thermos:
    `sent_goal` stays true, and it resumed and re-paused every probe) --
    keeps it paused."""
    house, start = ps.sweep_starts()[0]
    grid = ps.build_world(house)
    (cx, cy), theta, _room = start
    grid.x, grid.y, grid.theta = cx + 0.5, cy + 0.5, theta
    robot = _Refusing(grid, render=False)
    person = ps.Person(grid, 3600.0)
    robot.person = person
    nav = ps.HeldNav(robot, person, 2)
    runner = MissionRunner(robot, job="survey", policy="explore", navigator=nav,
                           world=ps.MockWorld(grid), clock=lambda: grid.sim_time,
                           idle=robot.pass_time)
    runner.start()
    while runner.tick() and not runner.status()["paused"]:
        pass
    robot.then = Preempted("a nav2 goal is active -- one autonomous driver at a time, so "
                           "brain was refused until it ends or is cancelled")
    gate = runner._navigator
    ox, oy = gate._own
    at = (ox, oy) if whose == "own" else (ox + 1.0, oy)
    gate._nav.get_goal = lambda: {"goal": {"state": "active", "x_m": at[0], "y_m": at[1]}}
    t0 = grid.sim_time
    if whose == "own":
        # Resumed; the person still holds the robot, so its next command pauses it again.
        while not any("resumed" in x for x in runner.status()["log_tail"]):
            assert runner.tick()
            assert grid.sim_time - t0 < 3 * HOLD_PROBE_S, runner.status()["log_tail"]
    else:
        while grid.sim_time - t0 < 6 * HOLD_PROBE_S:
            assert runner.tick()
        st = runner.status()
        assert st["paused"] and st["holds"]["count"] == 1, st
        assert not any("resumed" in x for x in st["log_tail"]), st["log_tail"]
    runner.stop()


def test_a_probe_with_no_answer_in_time_keeps_the_pause():
    """Thermos: call_with_timeout's TimeoutError (a robot server slow past
    PERSON_PROBE_S) ended a paused mission `failed`; `_hear_a_person` reads
    the same as no answer."""
    with pytest.raises(AssertionError, match="did not hear"):
        _held_survey(TimeoutError("call exceeded 2.0s"))


def test_a_link_blip_in_a_hold_is_counted_and_sends_no_stop():
    """`_handle_link_failure` stops the car; under the person's hand a stop
    from the paused brain cut their drive (the server refuses nobody's stop)."""
    import httpx
    client = asgi_client(create_app())
    try:
        robot = _Spy(ASGI_BASE_URL, client=client)
        runner = MissionRunner(robot, target_object="red backpack", max_steps=40)
        runner.start()
        assert runner.tick()
        client.post(ASGI_BASE_URL + "/action", json={"action": "LOOK_LEFT"},
                    headers={"x-driver": "twin-dpad"})
        assert runner.tick() and runner.status()["paused"]
        stops = []
        real_stop, real_request = robot.stop, client.request
        robot.stop = lambda: stops.append(1) or real_stop()

        def lost(method, url, **kw):
            if str(url).endswith("/action") and (kw.get("json") or {}).get("action") == "LOOK_CENTER":
                raise httpx.ConnectError("no route to the robot")
            return real_request(method, url, **kw)
        client.request = lost
        end = time.monotonic() + 3 * HOLD_PROBE_S
        while time.monotonic() < end:
            assert runner.tick()
        st = runner.status()
        assert st["paused"] and st["link_failures"] >= 1, st
        assert stops == [], "a paused brain stopped the robot under the person's hand"
        runner.stop()
    finally:
        client.close()


def test_a_pick_question_open_through_a_hold_is_deferred_and_counted_once():
    """The ask's own one-minute clock ran on through a hold (the pick timed
    out under the person's hand), and its paused time and the hold's were
    both counted (the time limit ran short by the overlap)."""
    from brain.choice_log import GoalAsk
    now = [0.0]
    ask = GoalAsk(lambda: now[0], timeout_s=60.0)
    ask.open([{"id": 1}, {"id": 2}], 0)
    now[0] = 10.0
    ask.defer(40.0)                      # a 40 s hold from t = 10 is longer than the wait
    assert ask.snapshot()["remaining_s"] == 60.0 and ask.paused_s() == 0.0
    now[0] = 50.0
    ask.defer(20.0)                      # a 20 s hold inside the wait
    assert ask.snapshot()["remaining_s"] == 40.0 and ask.paused_s() == 20.0
