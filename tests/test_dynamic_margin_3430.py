# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.430: a safety margin that follows the room. The rule's own cases, on built
scans and a hand-turned clock; the sweeps that judge it on ground truth are
`tests/dynamic_margin_sweep.py`'s."""

import math

import numpy as np
import pytest

from config import schema
from robot import tight_spot as ts
from robot.safety import SafetyController
from tests.rover_geometry import GEOMETRY


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def post(x, y):
    return [(x + dx, y + dy) for dx, dy in ((0, -2), (-1, 0), (0, 2))]


def pts(*posts):
    p = sorted((q for ps in posts for q in ps), key=lambda q: math.atan2(q[1], q[0]))
    a = np.array(p, dtype=float).reshape(-1, 2)
    return a[:, 0], a[:, 1]


def wall(x, half=150):
    return [(x, y) for y in range(-half, half + 1, 2)]


def wheels(pos=0.0):
    return {"usable": True, "wheel_radius_m": 0.04, "track_width_m": 0.172,
            "left": {"position_rad": pos}, "right": {"position_rad": pos}}


def test_a_flat_wall_and_a_wall_with_one_post_are_open_rooms():
    assert not ts.is_tight(*pts(wall(60)), GEOMETRY, +1, 47.0)
    assert not ts.is_tight(*pts([q for q in wall(90) if abs(q[1]) > 4], post(50, 0))  # the post hides the wall behind
                           , GEOMETRY, +1, 37.0)


def test_three_posts_are_tight_and_two_far_apart_are_not():
    assert ts.is_tight(*pts(post(60, 40), post(60, -40), post(-50, 50)), GEOMETRY, +1, None)
    assert not ts.is_tight(*pts(post(60, 40), post(60, -40)), GEOMETRY, +1, None)


def test_a_path_under_60_cm_is_tight_and_a_wider_one_is_not():
    assert ts.is_tight(*pts(post(20, 28), post(20, -28)), GEOMETRY, +1, None)
    assert not ts.is_tight(*pts(post(20, 32), post(20, -32)), GEOMETRY, +1, None)


def _hold(spot, clock, xs, ys, seconds, v=0.1, dt=0.05):
    for _ in range(int(round(seconds / dt))):
        spot.read(wheels(), xs, ys, GEOMETRY, +1, 30.0)
        spot.note(v)
        clock.t += dt
    spot.read(wheels(), xs, ys, GEOMETRY, +1, 30.0)


def test_the_smaller_line_takes_half_a_second_of_slow_tight_vets():
    clock = Clock()
    spot = ts.TightSpot(clock)
    xs, ys = pts(post(43, 0), post(60, -40), post(60, 40))
    _hold(spot, clock, xs, ys, 0.4)
    assert not spot.earned(0.10, (42.0, 0.0))
    spot.note(0.1)
    clock.t += 0.05
    _hold(spot, clock, xs, ys, 0.1)
    assert spot.earned(0.10, (42.0, 0.0))
    assert not spot.earned(0.05, (42.0, 0.0))       # it went at 0.10


def test_a_blocker_that_was_not_there_does_not_earn_it():
    clock = Clock()
    spot = ts.TightSpot(clock)
    xs, ys = pts(post(43, 0), post(60, -40), post(60, 40))
    _hold(spot, clock, xs, ys, 0.7)
    assert not spot.earned(0.10, (37.0, 0.0))


def test_one_open_reading_or_a_gap_takes_it_back_at_once():
    for how in ("open", "gap"):
        clock = Clock()
        spot = ts.TightSpot(clock)
        xs, ys = pts(post(43, 0), post(60, -40), post(60, 40))
        _hold(spot, clock, xs, ys, 0.7)
        spot.note(0.1)
        if how == "open":
            spot.read(wheels(), *pts(post(43, 0)), GEOMETRY, +1, 30.0)
            assert spot.slow()                      # the speed waits HOLD_S
            assert not spot.earned(0.10, (42.0, 0.0))
        clock.t += 0.6
        spot.read(wheels(), xs, ys, GEOMETRY, +1, 30.0)
        assert not spot.earned(0.10, (42.0, 0.0))


def test_the_lines_are_over_the_stopping_distance_and_come_from_one_place():
    s = SafetyController(None, 20.0, dynamic_margin=True)
    assert [s.required_clearance_cm(v, tight=True) for v in (0.05, 0.10, 0.2)] == [5.0, 10.0, 20.0]
    assert s.required_clearance_cm(0.05) == 20.0


def test_off_is_the_default_and_on_needs_20_cm():
    assert SafetyController(None, 20.0).tight is None
    assert schema.from_dict({}).safety.dynamic_margin is False
    ok = schema.from_dict({"safety": {"dynamic_margin": True, "min_distance_cm": 20}})
    assert ok.safety.dynamic_margin is True
    with pytest.raises(schema.ConfigError, match="dynamic_margin"):
        schema.from_dict({"safety": {"dynamic_margin": True, "min_distance_cm": 5}})
