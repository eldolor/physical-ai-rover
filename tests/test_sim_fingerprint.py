# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_sim_fingerprint.py -- PLAN-ros-alignment.md 3.74 criterion A1.

A house with no object heights senses exactly what it did before 3.74:
scans (full and safety-hinted), the fake lidar's beams, the depth grid's
level row, the scalar, the detections and the discovered map, over a
seeded 500-step drive in each of the four houses. The digests were taken
on `dev` at 2d54e78, before any 3.74 code. A change that moves one is a
change to how the simulator senses its world, which must be deliberate:
re-pin it in the commit that makes it, and say why.

3.446 re-pinned all four: the level row and the scalar are measured to the
bumper. Nothing else the digest covers moved (its bar 8: 40 digests of the
other sensors, 0 differ).

In SLOW_FILES (~20 s): it guards the simulator, not a hot path.
"""
import pytest

from tests.sim_fingerprint import fingerprint

PINNED = {
    "starter_house": "516ec065c49de82649c005cbc4d2b97fa71b6c029afb53fc3a6079d7d5f967a8",
    "scaled_house": "c08e9797d987553cfd5b069b4fb30ff66c0831e2d4cd88527e885e32fbc7351e",
    "home_first_floor": "5fed303a234d1233f866a7ba12ee2e20b0dc06d6df509ed89d811039f4a03f2b",
    "complex_house": "eb6dd6f87e598239a8a426d801f8a55339893c73b9bc724d03a001ba64fc72ac",
}


@pytest.mark.parametrize("house", sorted(PINNED))
def test_a_house_without_heights_senses_what_it_did(house):
    assert fingerprint(house) == PINNED[house]
