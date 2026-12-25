# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.307.N: `MeteredNav` (evaluations/explore-365/harness.py), the in-process
sweeps' nav2 stand-in and metre counter, gives the same row whichever way the
mission's end races it.

When a mission ends, `MissionRunner._end` cancels the mission's own nav2
goal on a daemon thread (`mission-goal-end` -> `_GoalGate.end` ->
`cancel_own`, 3.76 C1), and `cancel_own` polls `get_goal()` first. FakeNav
carries a goal out on its next poll, so a goal sent on the mission's last
tick was carried out -- and metered -- by that thread whenever it ran before
the harness read `nav.metres`: on `procthor:val:36`, arm R, 38.11 m when it
won and 37.81 m when it lost (3.307.B's bar 6).
"""

import threading

import pytest

from sim.maps.procthor import TARGET

KEYS = ("outcome", "ticks", "goals", "metres")


def _harness():
    import tests.planner_sweep  # noqa: F401 -- puts evaluations/explore-365 on the path
    import harness
    return harness


def _race(monkeypatch, end_wins: bool) -> list:
    """The mission's end thread forced to win (it runs to its end before
    `start()` returns) or to lose (held back; the caller starts it once the
    row has been read, as when the harness reads first). Only the runner's
    `threading` is replaced. Returns the held-back threads."""
    import types
    import control.mission_runner as mr
    end, held = _harness().END_THREAD, []

    class Thread(threading.Thread):
        def start(self):
            if self.name != end:
                return super().start()
            if end_wins:
                super().start()
                self.join()
            else:
                held.append(self)

    names = {k: getattr(threading, k) for k in dir(threading) if not k.startswith("__")}
    monkeypatch.setattr(mr, "threading", types.SimpleNamespace(**{**names, "Thread": Thread}))
    return held


@pytest.fixture
def sweep_run():
    from tests.planner_sweep import run
    return run


def test_the_end_thread_is_the_one_named_here():
    """The harness knows the end thread by its name; if the runner renames
    it, this fails instead of the bypass quietly doing nothing."""
    import inspect
    import control.mission_runner as mr
    assert f'name="{_harness().END_THREAD}"' in inspect.getsource(mr.MissionRunner._end)


# 3.307.N's measured row (20 cm): the goal sent on the last tick is not driven.
# At the shipped 5 cm it is the same row since 3.428.
HOUSE_36_R = {20.0: {"outcome": "found", "ticks": 60, "goals": 15, "metres": 37.81},
              5.0: {"outcome": "found", "ticks": 60, "goals": 15, "metres": 37.81}}


@pytest.mark.parametrize("stop_cm", HOUSE_36_R)
def test_house_36_arm_r_is_the_same_whichever_way_the_end_races(monkeypatch, sweep_run, stop_cm):
    from tests.stop_distance import set_stop
    set_stop(monkeypatch.setattr, stop_cm)
    _race(monkeypatch, end_wins=True)
    won = sweep_run("procthor:val:36", TARGET, "R")
    held = _race(monkeypatch, end_wins=False)
    lost = sweep_run("procthor:val:36", TARGET, "R")
    assert len(held) == 1
    threading.Thread.start(held[0])      # the end, late: after the row was read
    held[0].join(10)
    assert not held[0].is_alive()
    assert won["outcome"] == "found", won
    assert {k: won[k] for k in KEYS} == {k: lost[k] for k in KEYS}
    assert {k: won[k] for k in KEYS} == HOUSE_36_R[stop_cm]


def test_the_end_s_poll_neither_drives_nor_meters_nor_moves_the_robot():
    """On the end thread, a poll leaves an active goal active (nav2 mid-drive)
    so `cancel_own` cancels it; on any other thread FakeNav's rule holds."""
    MeteredNav = _harness().MeteredNav
    from sim.maps import build_world
    from sim.mock_robot import MockRobot

    grid = build_world("procthor:val:36")
    nav = MeteredNav(MockRobot(grid, render=False))
    x, y = grid.x, grid.y
    nav.set_goal((grid.robot_x + 2.5) * 0.30, (grid.robot_y + 0.5) * 0.30)
    seen = {}
    t = threading.Thread(target=lambda: seen.update(nav.get_goal()),
                         name=_harness().END_THREAD)
    t.start()
    t.join()
    assert seen["goal"]["state"] == "active"
    assert (grid.x, grid.y, nav.metres) == (x, y, 0.0)
    assert nav.calls[-1] == ("get",)
    assert nav.get_goal()["goal"]["state"] in ("succeeded", "aborted")


def test_n4_the_recorded_sweep_only_the_racing_missions_change():
    """3.307.N's N4, pinned: arm R over the 118 sweep missions with the fixed
    meter equals the old meter with the end forced to lose on all 118; four
    missions race, each by one 0.30 m hop, and 3.307.B's recorded R row is
    the race-won value on every one."""
    import json
    import os
    root = os.path.join(os.path.dirname(__file__), "..", "evaluations", "planner-3307-n")
    s = json.load(open(os.path.join(root, "summary.json")))
    assert (s["missions"], s["fixed_equals_end_lost"], s["exceptions"]) == (118, 118, 0)
    assert s["fixed_differs_from_recorded"] == len(s["racing"]) == 4
    assert [r["house"] for r in s["racing"]] == [f"procthor:val:{i}" for i in (36, 83, 102, 162)]
    for r in s["racing"]:
        assert r["recorded_m"] == r["end_won_m"] and r["fixed_m"] == r["end_lost_m"]
        assert round(r["end_won_m"] - r["end_lost_m"], 2) == 0.30
