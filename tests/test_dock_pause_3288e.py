# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.288.E: a person's D-pad take-over on the trip home and on the charger
pauses that phase (the user's option 2) instead of ending it `cancelled`/
`dpad` (3.156's path); only Stop ends it
(`docs/plans/ros-alignment/3.288-dpad-ends-mission.md`, E1-E5).

In process: `MissionRunner` -> explore -> `robot/safety.py` -> `MockRobot`,
nav2 stood in for by `tests/test_dock_return.py`'s RecNav, and pinned runs of
`tests/dock_pause_sweep_3288e.py` (the inflated VettedNav, 3.288.B's person)."""

import pytest

from brain.dock import ReturnTrip, staging_point
from control.mission_runner import EXHAUSTED, OUT_OF_BUDGET
from robot.interface import BatteryReserve, Preempted, StoppedByPerson
from tests import dock_pause_sweep_3288e as sweep
from tests.test_dock_return import _returning
from tests.test_resume_recharge import mission as charge_mission
from tests.test_resume_recharge import to_charging

PERSON = "twin-dpad is driving -- brain is lower priority and was refused"


def _hold_return(runner, nav, robot, ticks=10):
    """A person takes the robot on the trip home: the trip's next goal and
    the pause's probe are refused with the person's words."""
    nav.raise_on_set = Preempted(PERSON)
    nav.goal = None
    runner._return_trip.state = "goal"
    look = robot.look_center

    def held():
        raise Preempted(PERSON)
    robot.look_center = held
    for _ in range(ticks):
        assert runner.tick()
    assert runner.status()["paused"]["by"] == "twin-dpad", runner.status()["log_tail"]
    return look


def _drain(runner, cap=3000):
    n = 0
    while runner.tick() and n < cap:
        n += 1
    return runner.status()


# -- E1, E2, E3: pinned runs of the sweep --------------------------------------

@pytest.mark.parametrize("i", [0, 1])
def test_a_press_on_the_trip_home_pauses_and_the_trip_docks(i):
    """E1/E2: run 0 pressed at the trip's first accepted goal, run 1 at its
    first goal send (refused); dev ended both returns `cancelled`."""
    house, st, job, press, hold_s = sweep.cases("paired")[i]
    assert press == ("goal", "start")[i]
    row = sweep.run_trip((house, st, job, press, hold_s))
    assert row["pressed"] and row["return"] == "docked", row
    assert row["outcome"] == "found" and row["decided"] == "found"
    assert row["wheel_after_refusal"] == 0 and row["return_holds"] == 1
    assert row["held_ticks"] > 0 and row["paused_seen"] == row["held_ticks"]
    assert row["resume_s"] is not None and row["resume_s"] < 2.0


@pytest.mark.parametrize("arm", ["stationary", "moved"])
def test_a_press_on_the_charger_pauses_and_the_charge_resumes(arm):
    """E3: held 1 s on the charger; stationary, the wait goes on; moved off
    the dock, the robot is driven back and charges there (one cycle)."""
    row = sweep.run_charge((arm, 1.0))
    assert row["pressed"] and row["charge"] == "resumed", row
    assert row["cycles"] == 1 and row["history"] == 1
    assert row["wheel_after_refusal"] == 0 and row["paused_seen"] == row["held_ticks"] > 0
    assert ("returning" in row["states"]) == (arm == "moved"), row["states"]


# -- E4: what still ends the phase ---------------------------------------------

@pytest.mark.parametrize("exc,state,why", [
    (StoppedByPerson("person_stop: a person pressed Stop"), "cancelled", "stop"),
    (Preempted("ros is driving -- brain is lower priority and was refused"), "failed", "autonomous"),
    (BatteryReserve("battery_reserve: 10.15 V"), "failed", "battery_reserve"),
])
def test_in_a_hold_on_the_trip_home_stop_battery_and_autonomy_still_end_it(exc, state, why):
    runner, nav, grid, robot = _returning()
    _hold_return(runner, nav, robot)

    def refused():
        raise exc
    robot.look_center = refused
    s = _drain(runner, 50)
    assert not runner.is_running()
    assert s["outcome"] == EXHAUSTED and s["end_reason"] == "decided"
    assert s["return"]["state"] == state and why in s["return"]["reason"], s["return"]
    assert s["paused"] is None


def test_a_stop_in_a_hold_on_the_charger_still_ends_the_charge():
    runner, nav, grid, robot, bat = charge_mission(v0=11.0, charge=0.001, charge_stall_s=5000.0)
    to_charging(runner)

    def held():
        raise Preempted(PERSON)
    robot.look_center = held
    for _ in range(10):
        assert runner.tick()
    assert runner.status()["paused"]["by"] == "twin-dpad"

    def stopped():
        raise StoppedByPerson("person_stop: a person pressed Stop")
    robot.look_center = stopped
    s = _drain(runner, 50)
    assert not runner.is_running()
    assert s["outcome"] == OUT_OF_BUDGET and s["charge"]["state"] == "cancelled"
    assert "stop" in s["charge"]["reason"]


def test_the_brains_stop_in_a_hold_on_the_trip_home():
    runner, nav, grid, robot = _returning()
    _hold_return(runner, nav, robot)
    runner.stop("a person pressed Stop")
    s = runner.status()
    assert not runner.is_running() and s["outcome"] == EXHAUSTED
    assert s["return"]["state"] == "cancelled" and s["paused"] is None


# -- the approach's refused verb, and the resume itself --------------------------

def test_a_refused_verb_of_the_approach_pauses_and_the_trip_starts_again():
    runner, nav, grid, robot = _returning()
    trip = runner._return_trip
    nav.goal = None
    trip.state = "turn"
    grid.theta += 1.0                   # off the dock's heading: the approach must turn
    look, verb = robot.look_center, trip.safety.check_and_execute

    def held(*a, **k):
        raise Preempted(PERSON)         # the robot server's refusal, through the veto layer
    robot.look_center = trip.safety.check_and_execute = held
    for _ in range(10):
        if not runner.tick() or runner.status()["paused"]:
            break
    assert runner.status()["paused"]["by"] == "twin-dpad", runner.status()["log_tail"]
    robot.look_center, trip.safety.check_and_execute = look, verb
    for _ in range(10):                 # the pause's next probe (HOLD_PROBE_S) resumes it
        assert runner.tick()
        if trip.holds:
            break
    assert trip.holds == 1 and trip.state in ("goal", "driving"), trip.log[-3:]
    s = _drain(runner)
    assert s["outcome"] == EXHAUSTED and s["return"]["state"] == "docked", s["log_tail"]


class _Clock:
    t = 100.0

    def __call__(self):
        return self.t


def test_resume_starts_the_trip_again_from_a_goal_and_leaves_the_hold_out_of_its_time():
    dock = {"x_m": 1.0, "y_m": 2.0, "theta": 90.0}
    clock = _Clock()
    trip = ReturnTrip(dock, object(), None, lambda: {}, clock)
    t0 = trip.t0
    trip.state, trip.fine, trip.fine_tries, trip.tries = "creep", True, 1, 2
    trip.target, trip._moves, trip._escaping, trip.actions = (9.0, 9.0), ["back"], 2, 30
    clock.t += 40.0
    trip.resume(25.0)
    assert trip.state == "goal" and trip.target == staging_point(dock)
    assert (trip.fine, trip.fine_tries, trip.tries, trip._moves, trip._escaping) == (False, 0, 0, [], 0)
    assert trip.t0 == t0 + 25.0 and trip.holds == 1 and trip.summary()["holds"] == 1
    assert trip.actions == 30 and trip._act0 == 30        # the approach's cap counts afresh
    trip.direct = True
    trip.resume(1.0)
    assert trip.target == (1.0, 2.0) and trip.holds == 2


# -- E5 and the time it counts ---------------------------------------------------

def test_a_hold_on_the_charger_is_paused_time_once():
    """The charge's time is already paused: a hold on it is not counted
    again (the search after the charge gets no extra time for it)."""
    runner, nav, grid, robot, bat = charge_mission(v0=11.0, charge=0.001, charge_stall_s=5000.0)
    to_charging(runner)
    p0, c0 = runner.status()["budget"]["paused_s"], grid.sim_time
    look = robot.look_center

    def held():
        raise Preempted(PERSON)
    robot.look_center = held
    for _ in range(40):
        assert runner.tick()
    robot.look_center = look
    for _ in range(3):
        assert runner.tick()
    p1, c1 = runner.status()["budget"]["paused_s"], grid.sim_time
    assert c1 - c0 > 5.0
    assert p1 - p0 <= (c1 - c0) + 0.01, (p1 - p0, c1 - c0)
    assert runner.status()["holds"]["count"] == 1


def test_the_hold_on_the_trip_home_is_on_the_record():
    runner, nav, grid, robot = _returning()
    look = _hold_return(runner, nav, robot)
    s = runner.status()
    assert s["paused"]["reason"] == "you are driving" and s["return"]["state"] == "returning"
    nav.raise_on_set, robot.look_center = None, look
    s = _drain(runner)
    assert s["holds"]["count"] == 1 and s["return"]["holds"] == 1
