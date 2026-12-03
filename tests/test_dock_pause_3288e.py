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
from control.mission_runner import EXHAUSTED, OUT_OF_BUDGET, RESERVE_STILL_S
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


# -- the reviews' findings ---------------------------------------------------------

def test_reserve_heard_by_the_hold_on_the_charger_is_no_answer():
    """Review 2: the robot server's ladder refuses autonomy at Reserve
    whoever holds the robot, so Reserve in a charger hold says nothing of the
    person: the hold stays (its words say why) and is asked again; once the
    probe is accepted the wait goes on (Reserve does not end the charge)."""
    runner, nav, grid, robot, bat = charge_mission(v0=11.0, charge=0.001, charge_stall_s=5000.0)
    to_charging(runner)
    look = robot.look_center

    def held():
        raise Preempted(PERSON)
    robot.look_center = held
    for _ in range(10):
        assert runner.tick()

    def reserve():
        raise BatteryReserve("battery_reserve: 10.15 V")
    robot.look_center = reserve
    for _ in range(10):
        assert runner.tick()
    s = runner.status()
    assert s["paused"]["detail"].startswith("battery_reserve"), s["paused"]
    assert s["charge"]["state"] == "charging" and s["holds"]["count"] == 1
    robot.look_center = look
    for _ in range(5):
        assert runner.tick()
    s = runner.status()
    assert s["paused"] is None and s["charge"]["state"] == "charging", s["log_tail"]


def test_a_stop_heard_by_the_hold_closes_the_hold():
    """Review: the probe's Stop ends the return through `_end`; the hold is
    closed with it, so the ended mission's held seconds stop growing."""
    runner, nav, grid, robot = _returning()
    _hold_return(runner, nav, robot)

    def stopped():
        raise StoppedByPerson("person_stop: a person pressed Stop")
    robot.look_center = stopped
    _drain(runner, 50)
    assert not runner.is_running() and runner._held is None
    held = runner.status()["holds"]["held_s"]
    grid.sim_time += 30.0
    assert runner.status()["holds"]["held_s"] == held


def test_the_trips_own_goal_past_its_wait_is_no_persons_hold():
    """Review: `a nav2 goal is active` while the goal is the trip's own is
    no person: the goal is cancelled and the trip's wait starts again where
    it is (review 2: its approach and budgets kept), at most OWN_CANCELS_MAX
    times; then the return has failed."""
    from brain.dock import OWN_CANCELS_MAX
    runner, nav, grid, robot = _returning()
    trip = runner._return_trip
    runner._navigator.own_goal_live = lambda: True
    cancelled = []
    runner._navigator.cancel_own = lambda: cancelled.append(1)
    real = trip.step

    def own(*a, **k):
        raise Preempted("a nav2 goal is active -- one autonomous driver at a time")
    trip.step = own
    trip.state, trip.tries = "creep", 1
    for n in range(OWN_CANCELS_MAX):
        assert runner.tick()
        s = runner.status()
        assert s["paused"] is None and s["holds"]["count"] == 0 and trip.holds == 0
        assert len(cancelled) == n + 1 and trip.own_cancels == n + 1
        assert (trip.state, trip.tries) == ("creep", 1), "the approach and its budgets kept"
    assert "own goal held the robot" in trip.log[-1]
    assert not runner.tick()
    s = runner.status()
    assert s["outcome"] == EXHAUSTED and s["return"]["state"] == "failed"
    assert s["return"]["reason"].startswith("own_goal_held"), s["return"]
    assert real is not None


def test_a_drive_back_that_fails_keeps_the_charge_counted():
    """Review: the cycle a hold interrupted is counted once whether or not
    the drive back docks (review 2: a drive back that really fails)."""
    runner, nav, grid, robot, bat = charge_mission(v0=11.0, charge=0.001, charge_stall_s=5000.0)
    to_charging(runner)
    assert runner.status()["charge"]["cycles"] == 1
    runner._charging.holds = 1
    runner._charge_rehome(runner._charging, "moved 1.20 m from the dock")
    s = runner.status()
    assert s["charge"]["cycles"] == 1 and s["charge"]["state"] == "returning"
    assert s["return"]["state"] == "returning" and s["return"]["reason"] is None
    runner._return_trip.step = lambda: ("failed", "error: the drive back failed")
    assert not runner.tick()
    s = runner.status()
    assert s["outcome"] == OUT_OF_BUDGET and s["return"]["state"] == "failed"
    assert s["charge"]["cycles"] == 1 and s["charge"]["state"] == "not_docked"
    assert not runner._charge_again


def test_what_the_person_drove_is_not_the_trips_metres():
    dock = {"x_m": 1.0, "y_m": 2.0, "theta": 90.0}
    pose = {"usable": True, "x_m": 0.0, "y_m": 0.0, "heading_deg": 0.0}
    trip = ReturnTrip(dock, object(), None, lambda: dict(pose), _Clock())
    trip._pose()
    pose["x_m"] = 5.0                   # the person drove it 5 m in a hold
    trip.resume(10.0)
    trip._pose()
    assert trip.metres == 0.0


def test_reserve_in_a_charger_hold_off_the_dock_ends_the_charge_left_dock():
    """Second opinion: off the dock at Reserve nothing charges and autonomy
    is refused (no drive back), so the hold would never end: the charge ends
    `left_dock`, as before E; on the dock the hold stays (the pack charges)."""
    runner, nav, grid, robot, bat = charge_mission(v0=11.0, charge=0.001, charge_stall_s=5000.0)
    to_charging(runner)

    def held():
        raise Preempted(PERSON)
    robot.look_center = held
    for _ in range(10):
        assert runner.tick()
    grid.x += 1.5                       # the person drove it ~0.45 m off the dock

    def reserve():
        raise BatteryReserve("battery_reserve: 10.15 V")
    robot.look_center = reserve
    t0 = grid.sim_time
    s = _drain(runner, 60)
    assert not runner.is_running(), s["log_tail"]
    assert s["outcome"] == OUT_OF_BUDGET and s["charge"]["state"] == "left_dock"
    assert "Reserve" in s["charge"]["reason"] and s["paused"] is None and runner._held is None
    assert grid.sim_time - t0 >= RESERVE_STILL_S       # only once it stood still


def test_reserve_in_a_charger_hold_waits_while_the_person_still_drives():
    """Review: at Reserve the probe cannot tell whether the person still
    drives; while the robot moves, the end (and its stop) waits."""
    runner, nav, grid, robot, bat = charge_mission(v0=11.0, charge=0.001, charge_stall_s=5000.0)
    to_charging(runner)

    def reserve():
        raise BatteryReserve("battery_reserve: 10.15 V")
    robot.look_center = lambda *a, **k: (_ for _ in ()).throw(Preempted(PERSON))
    for _ in range(5):
        assert runner.tick()
    robot.look_center = reserve
    grid.x += 1.5
    for _ in range(20):                 # the person keeps driving it about
        grid.x += 0.3
        assert runner.tick(), runner.status()["log_tail"]
    assert runner.status()["paused"] is not None


def test_reserve_in_a_charger_hold_with_no_pose_ends_by_the_stall_clock():
    """Review: an unknown pose is bounded by the charge's stall rule."""
    runner, nav, grid, robot, bat = charge_mission(v0=11.0, charge=0.0, charge_stall_s=30.0)
    to_charging(runner)

    def reserve():
        raise BatteryReserve("battery_reserve: 10.15 V")
    robot.look_center = lambda *a, **k: (_ for _ in ()).throw(Preempted(PERSON))
    for _ in range(5):
        assert runner.tick()
    robot.look_center = reserve
    runner.world.get_pose = lambda: {"usable": False}
    s = _drain(runner, 500)
    assert not runner.is_running() and s["charge"]["state"] == "no_charge", s["log_tail"]


def _reserve_hold(runner, robot):
    robot.look_center = lambda *a, **k: (_ for _ in ()).throw(Preempted(PERSON))
    for _ in range(5):
        assert runner.tick()

    def reserve(*a, **k):
        raise BatteryReserve("battery_reserve: 10.15 V")
    robot.look_center = reserve


def test_a_reserve_hold_on_the_dock_that_charges_does_not_end():
    """Review: on the dock the pack charges past Reserve -- a rise keeps the
    hold, the charge's own samples untouched."""
    runner, nav, grid, robot, bat = charge_mission(v0=11.0, charge=0.05, charge_stall_s=30.0)
    to_charging(runner)
    charge = runner._charging
    samples = (charge.over, charge._rose_at)
    _reserve_hold(runner, robot)
    for _ in range(300):
        assert runner.tick(), runner.status()["log_tail"]
    assert runner.status()["paused"] is not None and runner._charging is charge
    assert (charge.over, charge._rose_at) == samples


def test_a_pose_lost_for_a_moment_while_driving_does_not_end_it():
    runner, nav, grid, robot, bat = charge_mission(v0=11.0, charge=0.0, charge_stall_s=5.0)
    to_charging(runner)
    _reserve_hold(runner, robot)
    real, n = runner.world.get_pose, [0]

    def flaky():
        n[0] += 1
        return {"usable": False} if n[0] % 2 else real()
    runner.world.get_pose = flaky
    grid.x += 1.5
    for _ in range(40):
        grid.x += 0.1 if n[0] % 4 < 2 else -0.1      # the person drives it to and fro
        assert runner.tick(), runner.status()["log_tail"]


def test_each_reserve_hold_starts_its_stillness_afresh():
    runner, nav, grid, robot, bat = charge_mission(v0=11.0, charge=0.0, charge_stall_s=5000.0)
    to_charging(runner)
    look = robot.look_center
    _reserve_hold(runner, robot)
    for _ in range(30):                 # held at Reserve, still, on the dock
        assert runner.tick()
    robot.look_center = look            # let go
    for _ in range(5):
        assert runner.tick()
    assert runner.status()["paused"] is None and runner._reserve_hold is None
    _reserve_hold(runner, robot)        # a second hold; the person drives it off
    grid.x += 1.5
    assert runner.tick()
    assert runner.is_running(), "ended on the first probe: the first hold's stillness was reused"


def test_a_reserve_hold_keeps_the_battery_on_the_status():
    runner, nav, grid, robot, bat = charge_mission(v0=11.0, charge=0.05, charge_stall_s=30.0)
    to_charging(runner)
    _reserve_hold(runner, robot)
    runner._battery_v = None
    for _ in range(5):                  # the next probe (HOLD_PROBE_S) reads it
        assert runner.tick()
    assert runner._battery_v is not None and runner.status()["paused"] is not None
