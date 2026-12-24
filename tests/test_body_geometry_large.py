# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_body_geometry_large.py

Y9 geometry conformance (section 3.294) for the `large` body, on its true
outline. One file per body (section 3.414); what they share is in
tests/body_geometry_cases.py.
"""

import math

import pytest

pytest.register_assert_rewrite("tests.body_geometry_cases")

from tests import body_conformance as bc
from tests import body_geometry_cases as cases


@pytest.mark.parametrize("name", ["large"])
def test_each_body_gets_its_verdict(name):
    cases.check_verdict(name)


@pytest.mark.parametrize("name", ["large"])
def test_e_the_simulator_collides_a_test_body_at_its_true_size(name):
    cases.check_collides_at_true_size(name)


def test_e_a_test_body_s_world_has_its_outline_and_the_rover_s_is_untouched():
    large = cases.bodies()["large"]
    world = bc._world(large, "starter_house")
    assert math.isclose(world.outline_half_length * 30.0 + 0.2, 16.0)
    assert math.isclose(world.outline_half_width * 30.0 + 0.2, 13.5)
    # The Rover's world is left exactly as the simulator builds it.
    from sim.grid_world import OUTLINE_HALF_LENGTH, OUTLINE_HALF_WIDTH
    rover_world = bc._world(bc.rover(), "starter_house")
    assert (rover_world.outline_half_length, rover_world.outline_half_width) == \
        (OUTLINE_HALF_LENGTH, OUTLINE_HALF_WIDTH)
    assert "outline_half_length" not in vars(rover_world)
