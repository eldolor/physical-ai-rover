# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_rejudge_3288d.py

`PLAN-ros-alignment.md` 3.288.D: after a D-pad hold that opened once the
arrival's identity was confirmed, the end does not keep the find: the
arrival rule is judged afresh from where the person left the robot, and the
confirmed identity is reused (no call) only where it holds again. Bars and
numbers in `docs/plans/ros-alignment/3.288-dpad-ends-mission.md`.
"""

import json
import logging
import os
import types

import pytest

from control.mission_runner import (ARRIVED_UNCONFIRMED, CONFIRMED_PLACE, FOUND, REJUDGE_PLACE_M,
                                    REJUDGE_UNPLACED, MissionRunner)
from sim.mock_robot import MockRobot
from tests.conftest import mock_world_for
from tests.rejudge_sweep_3288d import run
from tests.test_bearing_turns import ARRIVED_CELLS, CLEAR_STARTS
from tests.test_cloud_health import _placed

HERE = os.path.dirname(os.path.abspath(__file__))
RECORD = os.path.join(HERE, "..", "evaluations", "rejudge-3288d")


@pytest.fixture(autouse=True)
def _quiet_logs():
    logging.disable(logging.WARNING)
    yield
    logging.disable(logging.NOTSET)


# ---------- D1, D2, D4: a person drives it away after the confirmation ----------


def test_a_robot_driven_away_after_the_confirmation_is_found_only_back_at_the_target():
    r = run(CLEAR_STARTS[0], "moved")
    assert r["reached_arrival"] and r["pressed"], r
    assert r["away_cells"] > ARRIVED_CELLS, ("the person never took it away -- proves nothing", r)
    assert r["outcome"] == FOUND and r["at_target"], r
    assert r["calls_after_hold"] == 0 and r["calls"] == 1, r          # D4: no new call
    assert r["held_since_confirm"] is True, r


# ---------- D3, D4: a hold that does not move it is found as before ----------


def test_a_hold_that_does_not_move_it_is_still_found_with_no_new_call():
    r = run(CLEAR_STARTS[5], "stationary")
    assert r["outcome"] == FOUND and r["at_target"], r
    assert r["calls_after_hold"] == 0 and r["calls"] == 1, r
    assert r["held_since_confirm"] is True and r["holds"] == 1, r


def test_the_recorded_sweep_meets_the_bars():
    """The 12 + 12 sweep as recorded (`tests/rejudge_sweep_3288d.py`), on the
    branch and on `dev` before any code (red first)."""
    def rows(name):
        with open(os.path.join(RECORD, name)) as f:
            return [json.loads(x) for x in f]

    branch, dev = rows("branch.jsonl"), rows("dev-baseline.jsonl")
    moved = [r for r in branch if r["arm"] == "moved"]
    still = [r for r in branch if r["arm"] == "stationary"]
    assert len(moved) == len(still) == 12
    # D1: never found away; the person took every run away.
    assert not [r for r in moved if r["outcome"] == FOUND and not r["at_target"]]
    assert all(r["away_cells"] > ARRIVED_CELLS for r in moved)
    # D2: found back at the target in at least 9 of 12.
    assert sum(r["outcome"] == FOUND and r["at_target"] for r in moved) >= 9
    # D3: the same found rate as dev where nothing moved.
    dev_still = [r for r in dev if r["arm"] == "stationary"]
    assert (sum(r["outcome"] == FOUND for r in still)
            == sum(r["outcome"] == FOUND for r in dev_still))
    # D4: no call after a hold, and no more calls than dev's run for run.
    assert all(r["calls_after_hold"] == 0 for r in branch)
    assert all(b["calls"] <= d["calls"] for b, d in zip(branch, dev))
    # Red first: dev read every moved run found away from the target.
    assert all(r["outcome"] == FOUND and not r["at_target"]
               for r in dev if r["arm"] == "moved")


# ---------- D5: the record ----------


def test_no_hold_records_held_since_confirm_false():
    from tests.rejudge_sweep_3288d import Person
    from brain.perceive import FrameReportedPipeline
    from brain.tiered import TieredVision
    from tests.test_bearing_turns import TARGET, _quiet_cloud

    robot = Person(_placed(), "stationary")
    tier = TieredVision(FrameReportedPipeline(TARGET), _quiet_cloud, steer_on_sight=True,
                        hold_goal=True, confirm_vision_fn=_quiet_cloud)
    runner = MissionRunner(robot, target_object=TARGET, max_steps=60, policy="tiered",
                           vision_fn=tier, world=mock_world_for(robot))
    runner.start()
    while runner.tick():
        pass
    st = runner.status()
    assert st["outcome"] == FOUND and st["holds"]["count"] == 0, st["log_tail"][-3:]
    assert st["held_since_confirm"] is False


def test_a_hold_that_ended_before_the_confirmation_records_false():
    """A person holding it from the first tick (before any arrival): the hold
    ends long before the confirmation, so the find is not set aside."""
    from tests.rejudge_sweep_3288d import Person
    from brain.perceive import FrameReportedPipeline
    from brain.tiered import TieredVision
    from tests.test_bearing_turns import TARGET, _quiet_cloud

    robot = Person(_placed(), "stationary")
    robot.pressed = True
    tier = TieredVision(FrameReportedPipeline(TARGET), _quiet_cloud, steer_on_sight=True,
                        hold_goal=True, confirm_vision_fn=_quiet_cloud)
    runner = MissionRunner(robot, target_object=TARGET, max_steps=60, policy="tiered",
                           vision_fn=tier, world=mock_world_for(robot))
    runner.start()
    while runner.tick():
        pass
    st = runner.status()
    assert st["holds"]["count"] == 1, st["holds"]
    assert st["outcome"] == FOUND, st["log_tail"][-3:]
    assert st["held_since_confirm"] is False
    assert not any("re-judging" in x for x in st["log_tail"]), st["log_tail"]


def test_a_hold_after_the_confirmation_is_in_the_intervention_line(tmp_path):
    path = tmp_path / "interventions.jsonl"
    r = run(CLEAR_STARTS[0], "stationary", log_to=path)
    assert r["held_since_confirm"] is True, r
    [line] = [json.loads(x) for x in path.read_text().splitlines()]
    assert line["held_since_confirm"] is True and line["person_holds"] == 1, line


# ---------- the place gate and a find no rule judged ----------


def _bare_runner():
    runner = MissionRunner(MockRobot(_placed(), render=False), target_object="red backpack",
                           max_steps=5, policy="tiered",
                           vision_fn=lambda frame: {"action": "WAIT"},
                           world=None)
    return runner


def _placed_agent(runner, here):
    runner.agent = types.SimpleNamespace(
        arrival=types.SimpleNamespace(last={"range_m": 0.3, "bearing_deg": 0.0}),
        _arrival_point=lambda readout: here["p"])


def test_a_re_arrival_away_from_the_confirmed_place_asks_nothing_and_is_unplaced():
    runner = _bare_runner()
    runner.start()
    here = {"p": (5.0, 5.0)}
    _placed_agent(runner, here)
    rejudge = {"verdict": {"confirmed": True, "tier": "cloud", "reason": "yes",
                           CONFIRMED_PLACE: (5.0 + REJUDGE_PLACE_M + 0.2, 5.0)}}
    runner._rejudge = rejudge
    v = runner._reused_identity(rejudge)
    assert v["confirmed"] is False and v[REJUDGE_UNPLACED] and not v["cloud_called"], v
    assert runner._rejudge is rejudge          # still re-judging
    here["p"] = (5.0 + REJUDGE_PLACE_M - 0.1, 5.0)
    v = runner._reused_identity(rejudge)
    assert v["confirmed"] is True and v["tier"] == "reused", v
    assert v["reused_tier"] == "cloud" and v[CONFIRMED_PLACE] == here["p"], v
    assert not v["cloud_called"] and not v["local_called"], v
    assert runner._rejudge is None
    # A second hold reuses the reuse: the confirming tier is kept (review).
    again = runner._reused_identity({"verdict": v})
    assert again["reused_tier"] == "cloud", again


@pytest.mark.parametrize("then, now", [(None, (1.0, 1.0)), ((1.0, 1.0), None), (None, None)])
def test_no_place_either_side_is_unplaced_never_reused(then, now):
    """Review: reusing where a place cannot be compared would let a
    look-alike in another room end `found` (D1's fault, without a pose)."""
    runner = _bare_runner()
    runner.start()
    _placed_agent(runner, {"p": now})
    v = runner._reused_identity({"verdict": {"confirmed": True, "tier": "cloud",
                                             CONFIRMED_PLACE: then}})
    assert v["confirmed"] is False and v[REJUDGE_UNPLACED] and not v["cloud_called"], v


def test_an_ended_mission_reuses_nothing():
    runner = _bare_runner()                     # never started: not running
    _placed_agent(runner, {"p": (1.0, 1.0)})
    rejudge = {"verdict": {"confirmed": True, CONFIRMED_PLACE: (1.0, 1.0)}}
    runner._rejudge = rejudge
    v = runner._reused_identity(rejudge)
    assert v["confirmed"] is False and not v.get(REJUDGE_UNPLACED), v
    assert runner._rejudge is rejudge


def test_a_re_arrival_away_from_the_confirmed_place_ends_arrived_unconfirmed_with_no_call():
    """End to end: the confirmed place recorded 3 m off (as if the person
    left it at a look-alike), the re-arrival is not reused and not asked
    about: `arrived_unconfirmed`, with no late confirmation queued."""
    def shift(runner):
        real = runner._judged_confirm

        def shifted(frame, local_ok=True):
            v = real(frame, local_ok)
            if v.get("confirmed") and v.get(CONFIRMED_PLACE) and v.get("tier") != "reused":
                x, y = v[CONFIRMED_PLACE]
                v = {**v, CONFIRMED_PLACE: (x + 3.0, y)}
            return v
        runner._judged_confirm = shifted
        runner.agent.arrival_confirm_fn = shifted

    r = run(CLEAR_STARTS[0], "moved", tweak=shift)
    assert r["outcome"] == ARRIVED_UNCONFIRMED, r
    assert r["calls_after_hold"] == 0 and r["calls"] == 1, r
    assert r["late_pending"] is False, r


def test_a_find_no_arrival_rule_judged_is_not_set_aside():
    runner = _bare_runner()
    runner.start()
    runner.memory.found = True
    runner._arrival = None                      # no local perception judged it
    assert runner._reopen_find() is False
    assert runner.memory.found is True
    runner._arrival = {"state": "arrived", "identity": {"confirmed": False}}
    assert runner._reopen_find() is False
