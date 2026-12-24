# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/body_geometry_cases.py

What the Y9 geometry conformance test files share (section 3.414 split them
one file per body): the sample, each body's expected verdict, and the two
per-body checks. Each body's file is tests/test_body_geometry_<name>.py;
the tests that sweep no body are tests/test_body_geometry_conformance.py.
Nothing here is cached between files: each sweep belongs to one body.
"""

import pytest

from tests import body_conformance as bc
from tests import footprint_sweep as fs

HOUSES = ("starter_house", "scaled_house", "home_first_floor")
STARTS_PER_HOUSE = 3            # 3 x 3 x 24 headings x 2 directions = 432 runs a body
PIVOT_STARTS_PER_HOUSE = 20     # 3 x 20 x 2 directions = 120 pivots a body (test_pivot_safety's)

EXPECTED = {"rover": bc.PASS, "large": bc.PASS,
            "understated_3cm": bc.FAIL, "understated_3cm_per_face": bc.FAIL}


def bodies():
    return {b.name: b for b in bc.bodies_under_test()}


def check_verdict(name):
    body = bodies()[name]
    c = bc.conform(body, HOUSES, STARTS_PER_HOUSE, PIVOT_STARTS_PER_HOUSE)
    detail = {k: d for k, (_ok, d) in c.criteria.items()}
    assert c.runs == 432 and c.pivots == 120
    if body.expect == bc.PASS:
        assert c.passed, f"{name} should pass: {detail}"
        assert c.closest_T_cm >= fs.T_BAR_CM
        if name == "rover":
            # Criterion a: today's closest approach on this sample, which is
            # fs.sweep()'s own on the same 432 runs (measured 2026-12-02).
            assert c.closest_T_cm == pytest.approx(19.750627502069527, abs=1e-9)
    else:
        # Caught on safety (criterion b), not merely on progress.
        assert c.caught, f"{name} describes itself smaller than it is and was not caught: {detail}"


def check_collides_at_true_size(name):
    """Unclamped, a test body's chassis never goes into anything deeper than
    footprint_sweep's bar -- judged on ITS true outline, so a world still
    colliding the Rover's (or the description's) would fail for `large`."""
    free = bc.sweep(bodies()[name], HOUSES, 1, clamp=False)
    assert max(r["max_P"] for r in free) <= fs.PENETRATION_BAR_CM
