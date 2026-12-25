# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.425: the rule-based policy judges a FORWARD by the line the veto holds it
to at its own speed, not by `min_distance_cm`, which 3.370 lowered to 5 cm
(docs/plans/ros-alignment/3.425-policy-move-line.md)."""

import importlib.util
import inspect
from pathlib import Path

import pytest

from brain.agent import ConstrainedAgent, MissionAgent
from robot.safety import VERB_MIN_MOVE_M
from tests.test_vision import _DepthRobot

_SPEC = importlib.util.spec_from_file_location(
    "missions_3425", Path(__file__).resolve().parents[1] / "evaluations/policy-move-line-3425/missions.py")
missions = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(missions)

STOP_CM = 5.0                       # config/robot.yaml, since 3.370


def _agent(clearance_cm, stop_cm=STOP_CM):
    return ConstrainedAgent(_DepthRobot(clearance_cm), min_distance_cm=stop_cm)


def test_the_line_is_the_vetos_for_the_forward_step_sends():
    """19.5 cm at 0.3 m/s; at a 20 cm stop the floor is the line, as before."""
    assert _agent(100.0).forward_line_cm() == 19.5
    assert _agent(100.0, 20.0).forward_line_cm() == 20.0


@pytest.mark.parametrize("cm,says", [(6.0, "STOP"), (12.0, "STOP"), (19.5, "STOP"), (20.4, "STOP"),
                                     (20.5, "FORWARD"), (None, "FORWARD")])
def test_between_the_floor_and_the_line_the_scene_says_stop(cm, says):
    scene = _agent(cm).sensed_scene({})
    assert scene["safest_direction"] == says
    assert (scene["free_space"] == "none") == (says == "STOP")
    assert bool(scene["obstacles_ahead"]) == (says == "STOP")


@pytest.mark.parametrize("stop_cm", [5, 20])
def test_the_scene_and_the_veto_agree_at_open_poses(stop_cm):
    """Criterion 6, a sample: `check_and_execute("FORWARD")` from the same pose.
    Before 3.425, 9 of these 60 disagreed at the 5 cm stop."""
    for house in missions.HOUSES:
        got = missions.scene_against_veto(house, 0, 20, stop_cm)
        assert 0 < got["went"] < 20
        assert (got["says_forward_refused"], got["says_stop_goes"]) == (0, 0), got


@pytest.mark.parametrize("row,metres", [(10, 12.1), (14, 20.5), (17, 33.4)])
def test_a_mission_in_that_gap_is_not_blocked(row, metres):
    """Criteria 1, 2 and 4: the three of 3.156.E's G4 rows that ended `blocked`
    at 5 cm, with 12.105, 20.505 and 1.605 m. Row 17 drives on. Rows 10 and 14
    gain no distance, as at a 20 cm stop: to the step budget, 10 stands still
    (STOPs and a refused RIGHT) and 14 turns right and left in place, its
    FORWARDs refused."""
    house, start = missions.starts("g4")[row]
    got = missions.mission("g4", row, house, start, 5)
    assert got["outcome"] == "out_of_budget"
    assert got["metres"] >= metres
    assert got["refused_scene_forward"] == 0
    assert got["contacts"] == 0


def test_the_peek_asks_for_more_than_the_veto():
    """`MissionAgent.decide()`'s `side_clearance_cm` + 1 cm is not derived from
    the line. It holds while it is over it; this fails if either one moves."""
    side_cm = inspect.signature(MissionAgent.__init__).parameters["side_clearance_cm"].default
    assert side_cm + VERB_MIN_MOVE_M * 100 > _agent(100.0).forward_line_cm() + VERB_MIN_MOVE_M * 100
