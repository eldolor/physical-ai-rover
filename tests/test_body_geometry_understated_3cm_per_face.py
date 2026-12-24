# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_body_geometry_understated_3cm_per_face.py

Y9 geometry conformance (section 3.294) for the `understated_3cm_per_face` body, on its true
outline. One file per body (section 3.414); what they share is in
tests/body_geometry_cases.py.
"""

import pytest

pytest.register_assert_rewrite("tests.body_geometry_cases")

from tests import body_geometry_cases as cases


@pytest.mark.parametrize("name", ["understated_3cm_per_face"])
def test_each_body_gets_its_verdict(name):
    cases.check_verdict(name)


@pytest.mark.parametrize("name", ["understated_3cm_per_face"])
def test_e_the_simulator_collides_a_test_body_at_its_true_size(name):
    cases.check_collides_at_true_size(name)
