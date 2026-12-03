# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.327 (3.307.N's follow-ups): `FakeNav` and `WalkingNav` (tests/test_explore.py)

F1. On the mission's end thread ("mission-goal-end") a poll reports the goal
    as it stands and drives nothing, so pose and sim_time read after a mission
    do not depend on whether that thread beat the reader.
F2. The cancel reply is the bridge's spelling, {"cancelled": <goal was live>}
    (bridge.py do_DELETE), so the runner's gate records taken=True.
"""

import threading

import pytest

from control.mission_runner import MissionRunner
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld
from tests.test_explore import END_THREAD, FakeNav, WalkingNav
from tests.test_metered_nav import _race


def _setup(cls, house="procthor:val:36"):
    grid = build_world(house)
    robot = MockRobot(grid, render=False)
    return grid, cls(robot)


@pytest.mark.parametrize("cls", [FakeNav, WalkingNav])
def test_f1_an_end_thread_poll_drives_nothing(cls):
    grid, nav = _setup(cls)
    nav.set_goal((grid.robot_x + 2.5) * 0.30, (grid.robot_y + 0.5) * 0.30)
    before = (grid.x, grid.y, grid.theta, grid.sim_time)
    seen = {}
    t = threading.Thread(target=lambda: seen.update(nav.get_goal()), name=END_THREAD)
    t.start()
    t.join()
    assert seen["goal"]["state"] == "active"
    assert (grid.x, grid.y, grid.theta, grid.sim_time) == before
    nav.get_goal()                                  # any other thread: it drives
    assert (grid.x, grid.y, grid.sim_time) != (before[0], before[1], before[3])


@pytest.mark.parametrize("cls", [FakeNav, WalkingNav])
@pytest.mark.parametrize("end_wins", [True, False])
def test_f1_the_end_racing_either_way_leaves_the_same_world(monkeypatch, cls, end_wins):
    """A mission whose last tick sends a goal: the end thread forced to win or
    held back until the world is read gives the same pose and sim_time."""
    def run(wins):
        held = _race(monkeypatch, end_wins=wins)
        grid = build_world("procthor:val:36")
        robot = MockRobot(grid, render=False)
        nav = cls(robot)
        r = MissionRunner(robot, target_object="red backpack", policy="explore", navigator=nav,
                          world=MockWorld(grid), max_steps=12,
                          clock=lambda: grid.sim_time, idle=robot.pass_time)
        r.start()
        for _ in range(200):
            if not r.tick():
                break
        out = (round(grid.x, 6), round(grid.y, 6), round(grid.sim_time, 6))
        for h in held:
            threading.Thread.start(h)
            h.join(10)
        return out
    assert run(end_wins) == run(not end_wins)


@pytest.mark.parametrize("cls", [FakeNav, WalkingNav])
def test_f2_the_cancel_reply_is_the_bridges_spelling(cls):
    grid, nav = _setup(cls)
    assert nav.cancel_goal() == {"cancelled": False}          # nothing live
    nav.set_goal((grid.robot_x + 2.5) * 0.30, (grid.robot_y + 0.5) * 0.30)
    assert nav.cancel_goal() == {"cancelled": True}
    assert nav.goal["state"] == "canceled"                     # nav2's state string
    assert nav.cancel_goal() == {"cancelled": False}


def test_f2_the_gate_records_a_harness_cancel_as_taken():
    grid, nav = _setup(FakeNav)
    robot = nav.robot
    r = MissionRunner(robot, target_object="red backpack", policy="explore", navigator=nav,
                      world=MockWorld(grid), max_steps=3,
                      clock=lambda: grid.sim_time, idle=robot.pass_time)
    gate = r._navigator                                       # the _GatedNavigator
    nav.set_goal(grid.x * 0.30 + 0.6, grid.y * 0.30)
    gate._sent_cancel()
    assert gate.cancels[-1][3] is True
