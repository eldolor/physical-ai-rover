# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_body_geometry_rover.py

Y9 geometry conformance (section 3.294) for the `rover` body, on its true
outline. One file per body (section 3.414); what they share is in
tests/body_geometry_cases.py.
"""

import pytest

pytest.register_assert_rewrite("tests.body_geometry_cases")

from robot.body import nominal
from tests import body_conformance as bc
from tests import body_geometry_cases as cases
from tests import footprint_sweep as fs


@pytest.mark.parametrize("name", ["rover"])
def test_each_body_gets_its_verdict(name):
    cases.check_verdict(name)


def test_a_the_suite_s_rover_runs_are_footprint_sweep_s():
    """The generalisation is faithful: for the Rover, the same starts and the
    same result dict, run for run, as the frozen footprint_sweep.py."""
    rover = bc.rover()
    assert rover.description == nominal("rover")
    for house in cases.HOUSES:
        starts = fs.starts(house, 2)
        assert bc.starts(rover, house, 2) == starts
        for x, y in starts:
            for heading in (0, 105, 240):
                for d in (+1, -1):
                    assert bc.run(rover, house, x, y, heading, d) == fs.run(house, x, y, heading, d)
        pivots = fs.pivot_starts(house, 3)
        assert bc.pivot_starts(rover, house, 3) == pivots
        for x, y, th in pivots:
            for d in (+1, -1):
                assert bc.pivot_run(rover, house, x, y, th, d) == fs.pivot_run(house, x, y, th, d)
