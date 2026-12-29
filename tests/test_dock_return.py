# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.156.B: the return to the dock (`docs/plans/ros-alignment/
3.156-return-to-dock.md`), in process -- `MissionRunner` -> the explore
policy -> `robot/safety.py` -> `MockRobot`, nav2 stood in for by
`tests/test_explore.py`'s FakeNav (the sweep drives), the dock the start pose (D1, D6).

C8's red-first tests: D2's every end state (a return after `found`,
`exhausted`, `out_of_budget`, a survey's end, `arrived_unconfirmed` and
`blocked`; none after `cancelled`, `failed` or a battery at Reserve), D5's
every refusal (a Stop, a D-pad, Reserve mid-return), D3's reserve, and
`return_to_dock` off reproducing today's end."""

import math

import pytest

from brain.dock import DOCK_TOL_DEG, DOCK_TOL_M, HomeBudget, ahead, staging_point, wedged
from control.mission_runner import (ARRIVED_UNCONFIRMED, BLOCKED, CANCELLED, EXHAUSTED, FAILED,
                                    FOUND, OUT_OF_BUDGET, MissionRunner)
from robot.interface import BatteryReserve, Preempted
from sim.battery import SimBattery
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld
from tests.test_explore import FakeNav


def ROVER_PASS():          # 3.316: the trip home's pass clearance, the Rover's
    from tests.rover_geometry import PASS_CLEARANCE_M
    return PASS_CLEARANCE_M

CELL = 0.30


class RecNav(FakeNav):
    """FakeNav that can be told to refuse (never ready) or to raise."""

    def __init__(self, robot, never_ready=False):
        super().__init__(robot)
        self.never_ready = never_ready
        self.raise_on_set = None

    def set_goal(self, x_m, y_m):
        if self.raise_on_set is not None:
            raise self.raise_on_set
        if self.never_ready:
            raise RuntimeError("POST /goal -> 503 hold: nav2_not_ready")
        return super().set_goal(x_m, y_m)


def mission(target="red backpack", house="scaled_house", job=None, never_ready=False,
            battery=None, return_to_dock=True, **kw):
    grid = build_world(house)
    robot = MockRobot(grid, render=False, battery=battery)
    if battery is not None:
        battery.clock = lambda: grid.sim_time
        battery.since = grid.sim_time
    nav = RecNav(robot, never_ready=never_ready)
    args = {"job": "survey"} if job == "survey" else {"target_object": target}
    runner = MissionRunner(robot, policy="explore", navigator=nav, world=MockWorld(grid),
                           max_steps=kw.pop("max_steps", 200), clock=lambda: grid.sim_time,
                           idle=robot.pass_time, return_to_dock=return_to_dock, **args, **kw)
    return runner, nav, grid, robot


def run(runner, cap=6000):
    runner.start()
    n = 0
    while runner.tick() and n < cap:
        n += 1
    return runner.status()


def truth_error(grid, dock):
    x, y = grid.x * CELL, grid.y * CELL
    return (math.hypot(x - dock["x_m"], y - dock["y_m"]),
            abs((grid.heading_deg - dock["theta"] + 180) % 360 - 180))


def docked_at_start(s, grid):
    assert s["return"]["state"] == "docked", s["return"]
    m, deg = truth_error(grid, s["dock"])
    assert m <= DOCK_TOL_M and deg <= DOCK_TOL_DEG, (m, deg)


# -- D2: a return after every end state that asks for one -------------------

def test_found_then_home():
    runner, nav, grid, _ = mission()
    s = run(runner)
    assert s["outcome"] == FOUND, s["log_tail"]
    assert s["dock"]["source"] == "start"
    docked_at_start(s, grid)
    assert any("returning to the dock" in l for l in s["log_tail"])


def test_a_survey_ends_then_home():
    runner, nav, grid, _ = mission(job="survey")
    s = run(runner)
    assert s["outcome"] == EXHAUSTED
    docked_at_start(s, grid)


@pytest.mark.parametrize("outcome", [EXHAUSTED, OUT_OF_BUDGET, ARRIVED_UNCONFIRMED, BLOCKED])
def test_every_returning_end_state_goes_home(outcome):
    """The outcome is decided first and never changed by the return."""
    runner, nav, grid, robot = mission()
    runner.start()
    for _ in range(8):                  # leave the dock
        runner.tick()
    runner._finish(outcome, "decided")
    assert runner.is_running(), "the return runs before the end"
    n = 0
    while runner.tick() and n < 3000:
        n += 1
    s = runner.status()
    assert s["outcome"] == outcome and s["end_reason"] == "decided"
    docked_at_start(s, grid)


@pytest.mark.parametrize("outcome,why", [(CANCELLED, "person"), (FAILED, "fault")])
def test_no_return_after_a_person_or_a_fault(outcome, why):
    runner, nav, grid, robot = mission()
    runner.start()
    for _ in range(8):
        runner.tick()
    if outcome == CANCELLED:
        runner.stop("a person")
    else:
        runner.abort("a fault")
    s = runner.status()
    assert not runner.is_running() and s["outcome"] == outcome
    assert s["return"] == {"state": "skipped", "reason": why}


def test_no_return_at_the_battery_reserve():
    runner, nav, grid, robot = mission()
    runner.start()
    runner.tick()
    runner._battery_level = "reserve"
    runner._finish(OUT_OF_BUDGET, "battery at reserve (10.15 V), as the robot server reads it")
    s = runner.status()
    assert not runner.is_running()
    assert s["return"] == {"state": "skipped", "reason": "battery_reserve"}


def test_no_nav2_is_skipped_never_guessed():
    """3.423: nav2 goes after 8 ticks, not 4. At a 5 cm stop distance the
    first goal's stand-in arrival is a corner, wedged, where the return
    rightly backs out first (3.228.B); by 8 the robot stands clear, over 2 m
    from the dock, so any move after the end would be a guess at the way."""
    runner, nav, grid, robot = mission()
    runner.start()
    for _ in range(8):                  # nav2 up for the search ...
        runner.tick()
    assert truth_error(grid, runner.status()["dock"])[0] > 2.0 and not wedged(runner.agent.safety)
    nav.never_ready = True              # ... then gone for the return
    runner._finish(EXHAUSTED, "decided")
    pose = (grid.x, grid.y, grid.theta)
    n = 0
    while runner.tick() and n < 500:
        n += 1
    s = runner.status()
    assert s["outcome"] == EXHAUSTED
    assert s["return"]["state"] == "skipped" and s["return"]["reason"].startswith("no_nav2")
    assert (grid.x, grid.y, grid.theta) == pose, "no verb, a turn included, on a guess at the way home"


def test_no_nav2_and_wedged_backs_out_then_is_skipped():
    """3.423: the search ends wedged in a corner (after 4 ticks, at the 5 cm
    stop distance) and nav2 is gone. The return's escape (3.228.B) backs the
    robot straight out, a few cm, and the return then ends `skipped`: no turn
    and nothing toward the dock."""
    runner, nav, grid, robot = mission()
    runner.start()
    for _ in range(4):
        runner.tick()
    assert wedged(runner.agent.safety)
    nav.never_ready = True
    x0, y0, theta = grid.x, grid.y, grid.theta
    runner._finish(EXHAUSTED, "decided")
    n = 0
    while runner.tick() and n < 500:
        n += 1
    s = runner.status()
    assert s["outcome"] == EXHAUSTED
    assert s["return"]["state"] == "skipped" and s["return"]["reason"].startswith("no_nav2")
    assert s["return"]["escapes"] == 1 and s["return"]["reversals"] == s["return"]["actions"] > 0
    dx, dy = (grid.x - x0) * CELL, (grid.y - y0) * CELL
    back = -(dx * math.cos(theta) + dy * math.sin(theta))
    assert grid.theta == theta and back == pytest.approx(math.hypot(dx, dy))
    assert back == pytest.approx(0.05, abs=0.01)         # 5.0 cm measured


def test_return_to_dock_off_is_todays_end():
    runner, nav, grid, robot = mission(return_to_dock=False)
    s = run(runner)
    assert s["outcome"] == FOUND
    assert s["return"] is None
    assert not any("returning" in l for l in s["log_tail"])


# -- D5: a person and the battery still win ----------------------------------

def _returning(**kw):
    runner, nav, grid, robot = mission(**kw)
    runner.start()
    for _ in range(8):
        runner.tick()
    runner._finish(EXHAUSTED, "decided")
    for _ in range(3):
        runner.tick()
    assert runner.is_running() and runner.status()["return"]["state"] == "returning"
    return runner, nav, grid, robot


def test_a_stop_during_the_return_cancels_it_and_keeps_the_outcome():
    runner, nav, grid, robot = _returning()
    runner.stop("a person pressed Stop")
    s = runner.status()
    assert not runner.is_running()
    assert s["outcome"] == EXHAUSTED and s["end_reason"] == "decided"
    assert s["return"]["state"] == "cancelled"
    x, y = grid.x, grid.y
    assert not runner.tick()
    assert (grid.x, grid.y) == (x, y), "no motion after the Stop"


def test_a_dpad_pauses_the_return_and_it_docks_after():
    """3.288.E (the user's option 2, rewritten from 3.156's end): a person's
    D-pad take-over on the trip home PAUSES it -- it used to end the return
    `cancelled`/`dpad` -- and once the person lets go the trip starts again
    from where it was left, and docks; the decided outcome is kept."""
    runner, nav, grid, robot = _returning()
    nav.raise_on_set = Preempted("twin-dpad is driving")
    nav.goal = None                     # the goal ended under the D-pad: the next set raises
    runner._return_trip.state = "goal"
    look = robot.look_center

    def held():
        raise Preempted("twin-dpad is driving -- brain is lower priority and was refused")
    robot.look_center = held
    for _ in range(20):
        assert runner.tick()
    s = runner.status()
    assert s["paused"]["by"] == "twin-dpad" and s["return"]["state"] == "returning", s["log_tail"]
    nav.raise_on_set, robot.look_center = None, look       # the person let go
    n = 0
    while runner.tick() and n < 3000:
        n += 1
    s = runner.status()
    assert s["outcome"] == EXHAUSTED and s["return"]["state"] == "docked", s["log_tail"]
    assert s["return"]["holds"] == 1 and s["holds"]["count"] == 1


def test_reserve_mid_return_ends_it_failed():
    runner, nav, grid, robot = _returning()
    nav.raise_on_set = BatteryReserve("battery_reserve: 10.15 V")
    runner._return_trip.state = "goal"
    n = 0
    while runner.tick() and n < 50:
        n += 1
    s = runner.status()
    assert s["outcome"] == EXHAUSTED
    assert s["return"] == {**s["return"], "state": "failed", "reason": "battery_reserve"}
    assert "battery_reserve" in s["error"]


def test_an_autonomous_takeover_mid_return_is_a_fault_not_a_dpad():
    runner, nav, grid, robot = _returning()
    nav.raise_on_set = Preempted("ros is driving")
    runner._return_trip.state = "goal"
    n = 0
    while runner.tick() and n < 50:
        n += 1
    s = runner.status()
    assert s["outcome"] == EXHAUSTED and s["return"]["state"] == "failed"
    assert "autonomous" in s["error"]


# -- D3: the return reserve ---------------------------------------------------

def test_the_time_reserve_ends_the_search_early_and_docks_by_the_limit():
    runner, nav, grid, robot = mission(target="unicorn", mission_time_limit_s=60.0)
    s = run(runner)
    assert s["outcome"] == OUT_OF_BUDGET
    assert "return reserve" in s["end_reason"], s["end_reason"]
    docked_at_start(s, grid)
    assert grid.sim_time <= 60.0 + 60.0


def test_the_battery_reserve_ends_the_search_early():
    bat = SimBattery(v0=11.0, drain_v_per_s=0.004)
    runner, nav, grid, robot = mission(target="unicorn", house="home_first_floor", battery=bat,
                                       battery_floor_v=10.5)
    s = run(runner)
    assert s["outcome"] == OUT_OF_BUDGET
    assert "return reserve" in s["end_reason"] and "battery" in s["end_reason"], s["end_reason"]
    docked_at_start(s, grid)
    assert bat.true_v() > 10.2, "Reserve reached before docking"


def test_home_budget_units():
    dock = {"x_m": 1.0, "y_m": 1.0, "theta": 90.0, "source": "start"}
    b = HomeBudget(dock, pass_m=ROVER_PASS)
    assert b.v_obs() == 0.10                        # before 30 s of driving
    for k in range(9):                              # 6 m in 40 s, read every 5 s
        b.observe_pose({"usable": True, "x_m": 1.0 + 0.75 * k, "y_m": 1.0}, 5.0 * k)
    assert b.v_obs() == pytest.approx(0.15)
    b.observe_pose({"usable": True, "x_m": 7.1, "y_m": 1.0}, 140.0)    # a 100 s pause
    assert b.driving_s == pytest.approx(50.0)                          # counted as 10 s
    b.observe_battery(12.0, 0.0)
    b.observe_battery(12.0, 10.0)                   # the same reading: not a sample
    b.observe_battery(11.9, 30.0)
    assert b.drain_v_s() == 0.0                     # under 60 s apart
    b.observe_battery(11.8, 100.0)
    assert b.drain_v_s() == pytest.approx(0.002)
    sx, sy = staging_point(dock)
    fx, fy = ahead(90.0)
    assert (fx, fy) == pytest.approx((1.0, 0.0))
    assert (sx, sy) == pytest.approx((0.7, 1.0))    # 0.30 m behind, facing east


def test_exact_verbs_move_the_asked_distance_and_are_opt_in():
    """The sweep's body (`exact_verbs`) moves a straight verb's own distance,
    as the car's verbs do; every other MockRobot keeps whole cells."""
    from sim.mock_robot import CELLS_PER_SECOND_AT_FULL_SPEED
    for exact, want_cells in ((True, 0.4), (False, 1.0)):
        grid = build_world("scaled_house")
        robot = MockRobot(grid, render=False, exact_verbs=exact)
        dur = 0.4 / (0.2 * CELLS_PER_SECOND_AT_FULL_SPEED)     # 0.4 cells at speed 20
        plan = robot.verb_plan("FORWARD", speed=20, duration=dur)
        assert plan["target"] == pytest.approx(want_cells * CELL), exact


def test_the_config_turns_the_return_on_and_refuses_a_bad_wait(tmp_path):
    """D2: on by default in the brain's config; a wait that is not a finite
    number > 0 is refused at load, as the other timeouts are."""
    import yaml
    from control.brain_config import load_brain_config
    c = load_brain_config()
    assert c["return_to_dock"] is True and c["return_wait_s"] == 30.0
    for bad in ({"return_wait_s": 0}, {"return_wait_s": float("inf")},
                {"return_wait_s": True}, {"return_to_dock": "yes"}):
        p = tmp_path / "robot.yaml"
        p.write_text(yaml.safe_dump({"brain": bad}))
        with pytest.raises(ValueError):
            load_brain_config(p)


# -- review round 1 ------------------------------------------------------------

def test_the_search_goal_is_cancelled_when_the_return_starts():
    runner, nav, grid, robot = mission()
    runner.start()
    for _ in range(4):
        runner.tick()
    nav.goal = {"state": "active", "x_m": 3.0, "y_m": 0.75}
    nav.get_goal = lambda: {"goal": nav.goal, "plan": []}     # still driving
    runner._navigator._own = (3.0, 0.75)
    runner._finish(EXHAUSTED, "decided")
    assert ("cancel",) in nav.calls, "the brain's stop spares its own goal: ended here"


def test_a_stop_during_the_return_is_an_intervention():
    lines = []

    class Sink:
        def append(self, line):
            lines.append(line)
    runner, nav, grid, robot = _returning()
    runner.intervention_log = Sink()
    runner.stop("a person pressed Stop")
    runner._intervention_writer.join(5)
    assert lines and lines[0]["outcome"] == EXHAUSTED and lines[0]["return"] == "cancelled"
    assert lines[0]["intervention"]["kind"] == "stop"


def test_an_abort_during_the_return_is_visible():
    runner, nav, grid, robot = _returning()
    runner.abort("brain tick hung")
    s = runner.status()
    assert s["outcome"] == EXHAUSTED and s["return"]["state"] == "failed"
    assert "brain tick hung" in s["error"]


def test_no_reserve_at_the_dock():
    """A short limit is not a reason to end at once: at the dock there is
    nothing to drive home."""
    runner, nav, grid, robot = mission(target="unicorn", mission_time_limit_s=20.0)
    runner.start()
    assert runner.tick() and runner.is_running()
    assert runner.status()["budget"]["home"].get("at_dock") is True


def test_an_approach_that_cannot_close_ends_and_never_spins():
    """Review round 1: a creep stopped short (the next verb would overshoot)
    with the robot still outside the tolerance looped turn -> creep -> final
    with no verb, until the 600 s cap."""
    from brain.dock import ReturnTrip
    state = {"x": 0.0, "y": 0.42, "h": 0.0, "t": 0.0}

    class Safety:
        from tests.rover_geometry import BODY as body     # Y8: dock reads its verb step here

        def check_and_execute(self, action, **kw):
            if action == "FORWARD":
                state["y"] -= 0.30
            elif action == "REVERSE":
                state["y"] += 0.30
            return {}
    trip = ReturnTrip({"x_m": 0.0, "y_m": 0.0, "theta": 0.0, "source": "start"}, object(),
                      Safety(), lambda: {"usable": True, "x_m": state["x"], "y_m": state["y"],
                                         "heading_deg": state["h"]}, lambda: state["t"])
    trip.state = "turn"
    got = None
    for _ in range(500):
        got = trip.step()
        if got is not None:
            break
    assert got is not None and got[0] == "failed" and "not_aligned" in got[1], got


@pytest.mark.parametrize("shutdown, via", [(True, "loop_cancelled"), (False, "brain_stop")])
def test_the_return_says_whether_a_person_or_a_shutdown_ended_it(shutdown, via):
    """3.399.X: `reason` is "stop" for both, as before; `via` tells them apart."""
    runner, nav, grid, robot = mission()
    runner.start()
    for _ in range(8):
        runner.tick()
    runner._finish(EXHAUSTED, "decided")
    assert runner.is_running() and "via" not in runner.status()["return"]
    runner.loop_cancelled = shutdown
    runner.stop("mission loop cancelled")
    s = runner.status()
    assert s["outcome"] == EXHAUSTED and (s["cancelled_by"], s["end_via"]) == (None, None)
    assert [s["return"][k] for k in ("state", "reason", "via")] == ["cancelled", "stop", via]
