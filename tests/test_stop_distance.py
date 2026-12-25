# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.427: `tests/stop_distance.py` names the shipped stop distance, reaches what
it says it does, and puts it back."""
import pytest

from tests import felt_sweep
from tests.stop_distance import RECORDED_CM, SHIPPED_CM, set_stop


def _built():
    """The stop distances a mission built with no argument, and SlipNav, get."""
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    robot = MockRobot(build_world("starter_house"), render=False)
    runner = MissionRunner(robot, target_object="x")
    return runner.agent.safety.min_distance_cm, felt_sweep.SlipNav(robot).safety.min_distance_cm


def test_the_shipped_number_is_the_configs():
    import yaml
    from pathlib import Path
    from control.brain_config import load_brain_config
    from control.mission_runner import DEFAULT_MIN_DISTANCE_CM
    cfg = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "robot.yaml").read_text())
    assert cfg["safety"]["min_distance_cm"] == load_brain_config()["min_distance_cm"] \
        == DEFAULT_MIN_DISTANCE_CM == SHIPPED_CM


@pytest.mark.parametrize("cm", [SHIPPED_CM, RECORDED_CM, 12.0])
def test_both_halves_get_the_named_distance_and_it_is_put_back(cm):
    before = _built()
    with pytest.MonkeyPatch.context() as m:
        set_stop(m.setattr, cm)
        assert _built() == (cm, cm)
        set_stop(m.setattr, cm, nav_cm=7.0)
        assert _built() == (cm, 7.0)
    assert _built() == before
