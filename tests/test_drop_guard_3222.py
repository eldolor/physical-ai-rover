# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.222 amendment 7 (`docs/plans/ros-alignment/3.222-oakd-floor-band.md`):
the drop guard reads a zone's own reach. A column on the stereo's blind
wedge starts past the MinZ ring; the ring is judged where the stereo can see,
the wedge filled as blind range; a block that sees nothing never passes the
ring; a block without per-zone reach (the simulator's) is judged as before."""

import math

import pytest

from robot.drop_guard import CELL_CM, EDGE, FLOOR, WEDGE_CM, DropGuard
from robot.interface import ZONE_NO_TARGET, ZONE_RANGE, ZONE_UNUSABLE

COLS, FOV, NEAR, FAR, LENS = 96, 73.0, 28.3, 32.5, 9.5
MARGIN = 17.0                       # min_distance 20 less the creep's 3


class Body:
    """At rest on the dock: wheels and odometry usable, nothing moving."""

    def get_wheel_state(self):
        return {"usable": True, "left": {"position_rad": 0.0}, "right": {"position_rad": 0.0},
                "wheel_radius_m": 0.04}

    def get_odometry(self):
        return {"usable": True, "heading_deg": 0.0}


def bearing(k):
    return -FOV / 2.0 + FOV * (k + 0.5) / COLS


def block(zone_of, near=NEAR, far=FAR):
    return {"cols": COLS, "fov_deg": FOV, "pan_deg": 0.0, "origin_x_cm": LENS,
            "near_cm": near, "far_cm": far, "zones": [zone_of(k) for k in range(COLS)]}


def floor_to(far_k, near_k=NEAR):
    return {"status": ZONE_NO_TARGET, "distance_cm": None, "near_cm": near_k, "far_cm": far_k}


def fold(b):
    g = DropGuard(12.65, 11.55, 3.0)
    g.update(Body(), {"drop": b})
    return g


def wedge_near(k):
    """The board's frames (2026-11-29): the right side's columns see floor
    only from further out than the ring."""
    b = bearing(k)
    return NEAR if b < 15.0 else NEAR + min(WEDGE_CM - 1.0, (b - 15.0) * 1.2)


def test_a_block_without_per_zone_reach_is_judged_as_before():
    """The simulator's blocks carry no `near_cm` per zone; one that carries
    the block's own reach in every zone folds the same memory."""
    def plain(k):
        if bearing(k) > 25.0:
            return {"status": ZONE_RANGE, "distance_cm": 31.0, "kind": "edge"}
        return {"status": ZONE_NO_TARGET, "distance_cm": None}

    def tagged(k):
        z = dict(plain(k))
        z["near_cm"], z["far_cm"] = NEAR, FAR
        return z

    a, b = fold(block(plain)), fold(block(tagged))
    assert a._cells == b._cells and a.ring_seen == b.ring_seen


def test_a_wedge_column_is_judged_at_its_own_near_and_its_gap_is_filled():
    g = fold(block(lambda k: floor_to(70.0, wedge_near(k))))
    assert g.ring_seen
    # The wedge's gap, right of the centreline, just past the ring: floor.
    k = next(k for k in range(COLS) if bearing(k) > 22.0)
    r = (NEAR + wedge_near(k)) / 2.0
    b = math.radians(bearing(k))
    assert g._state(LENS + r * math.cos(b), -r * math.sin(b)) == FLOOR
    room, why = g.clearance(+1, MARGIN)
    assert room is None or room > 20.0, (room, why)


def test_without_its_own_near_the_same_wedge_breaks_the_ring():
    """Today's block before amendment 7: the wedge's columns read 'no return
    where floor should be' at the ring, and nothing moves."""
    def old(k):
        if wedge_near(k) > NEAR:
            return {"status": ZONE_UNUSABLE, "distance_cm": None}
        return {"status": ZONE_NO_TARGET, "distance_cm": None}

    g = fold(block(old))
    assert not g.ring_seen
    assert g.clearance(+1, MARGIN) == (0.5, "drop_unseen")


def test_a_wedge_longer_than_the_blind_range_inside_the_corridor_fails_the_ring():
    def far_wedge(k):
        return floor_to(70.0, NEAR + WEDGE_CM + 5.0 if 0.0 < bearing(k) < 10.0 else NEAR)

    assert not fold(block(far_wedge)).ring_seen


def test_a_block_that_sees_no_floor_never_passes_the_ring():
    """Review case: every zone without floor to see must not pass the ring
    vacuously (DEPTH_LATERAL_CM=3.75 made exactly this block)."""
    g = fold(block(lambda k: {"status": ZONE_UNUSABLE, "distance_cm": None,
                              "near_cm": None, "far_cm": None}, near=109.0, far=55.9))
    assert not g.ring_seen
    room, why = g.clearance(+1, MARGIN)
    assert why == "drop_unseen" and room <= 20.0, (room, why)


def test_columns_past_the_image_beside_the_corridor_are_blind_to_its_side():
    """A column with no floor to see whose ray leaves the corridor within the
    blind range does not break the ring (the board's 91-95)."""
    def edge_cols(k):
        if bearing(k) > 32.4:
            return {"status": ZONE_UNUSABLE, "distance_cm": None, "near_cm": None, "far_cm": None}
        return floor_to(70.0)

    assert fold(block(edge_cols)).ring_seen


def test_a_real_edge_at_a_wedge_columns_own_near_breaks_the_ring():
    def lip(k):
        if bearing(k) > 22.0 and abs(wedge_near(k) * math.sin(math.radians(bearing(k)))) <= 14.55:
            return {"status": ZONE_RANGE, "distance_cm": wedge_near(k) + 1.0, "kind": "edge",
                    "near_cm": wedge_near(k), "far_cm": wedge_near(k)}
        return floor_to(70.0, wedge_near(k))

    g = fold(block(lip))
    assert not g.ring_seen
    assert any(st[0] == EDGE for st in g._cells.values())


@pytest.mark.parametrize("seen_to", [45.0, 55.0])
def test_floor_seen_to_a_columns_own_far_is_all_it_claims(seen_to):
    """NO_TARGET is floor to the zone's far, then unseen: a straight move
    stops the full bar short of where the floor stops being seen."""
    g = fold(block(lambda k: floor_to(seen_to)))
    room, why = g.clearance(+1, MARGIN)
    gap = LENS + seen_to - 12.65                    # bumper to the end of seen floor
    assert why == "drop_unseen" and room <= gap - MARGIN + CELL_CM / 2.0, (room, why, gap)
    assert room > 0.0


def test_floor_remembered_past_a_lip_that_returns_nothing_is_forgotten():
    """Review: a lip that returns nothing is unseen, not a sticky edge, so
    floor once misread past it must not stay drivable; the zone's
    `unseen_to_cm` forgets it before this frame's floor is marked."""
    g = fold(block(lambda k: floor_to(65.0)))
    assert g.clearance(+1, MARGIN)[1] != "drop_unseen" or g.clearance(+1, MARGIN)[0] > 20.0

    def lip(k):
        z = floor_to(40.0)
        z["unseen_to_cm"] = 65.0
        return z

    g.update(Body(), {"drop": block(lip)})
    room, why = g.clearance(+1, MARGIN)
    gap = LENS + 40.0 - 12.65
    assert why == "drop_unseen" and room <= gap - MARGIN + CELL_CM / 2.0, (room, why)
