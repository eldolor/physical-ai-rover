# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.450: under `drive: ros` a verb slows before its target and each slower
twist keeps its own speed's line, so a verb can end inside the line it was
asked at. That was measured and left as it is. This pins its floor: such a
verb still ends with the 5 cm stop's room, and a fast one far from the wall.

Starts are placed so the ramp crosses the asked line: a verb that meets the
line at its full speed is stopped there and shows nothing. Both faults the
section names are planted here too, so the starts are known to catch them;
`evaluations/ros-ramp-3450/mutations.py` makes the same two in the source.
"""
import importlib.util
import math
from pathlib import Path

import pytest

from tests import footprint_sweep as fs

_spec = importlib.util.spec_from_file_location(
    "ros_ramp_3450", Path(__file__).resolve().parents[1] / "evaluations/ros-ramp-3450/ramp.py")
ramp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ramp)

FLOOR_CM = 4.5          # 3.450 bar 5: the 5 cm stop, less rounding
FAST_CM = 23.0          # and at 0.6 m/s
# speed %, room at the start, the least room at the end. The last stretch of the
# 30 cm runs into the stop. At 0.3 m/s a verb slips past its line with 15 cm to
# go at most, so it cannot end under 4.5 cm whatever the ramp's line is: with
# the 3 cm fault this start ends at 4.63, so it has a tighter floor (5.05 now).
SLOW_STARTS = [(17, 32.4, FLOOR_CM), (20, 32.6, FLOOR_CM), (50, 34.6, 4.8)]


def _end(action, speed, room, duration=0.5, fault=""):
    """True room where the verb ends, from `room` cm off a flat wall."""
    d = 1 if action == "FORWARD" else -1
    job = dict(key="pin", house="scaled_house", x=6.5, y=4.5, theta=0.0 if d > 0 else math.pi,
               action=action, speed=speed, duration=duration, chain=1)
    world = ramp._world(job)
    while fs.truth(world, d)[0] >= 74.9:
        world.x += 0.05
    job["x"] = world.x + (fs.truth(world, d)[0] - room) / fs.CELL_CM
    assert fs.truth(ramp._world(job), d)[0] == pytest.approx(room, abs=0.2)
    return ramp.ros(job, fault=fault)["room"]


@pytest.mark.parametrize("action", ["FORWARD", "REVERSE"])
@pytest.mark.parametrize("speed,room,floor", SLOW_STARTS)
def test_a_ramp_ends_inside_its_asked_line_and_never_inside_the_stop(action, speed, room, floor):
    end = _end(action, speed, room)
    assert floor <= end < ramp.line_cm(ramp.SPEEDS[speed]) - 0.3


@pytest.mark.parametrize("action", ["FORWARD", "REVERSE"])
def test_a_fast_verb_ends_far_from_the_wall(action):
    """0.6 m/s, 54 cm line. The 30 cm verb ends about 24 cm out. The 60 cm
    one meets the line at full speed and stops there; a gentler ramp would
    slip it past (the 30 cm verb cannot show that: it starts at 54 or more)."""
    assert _end(action, 100, 54.5) >= FAST_CM
    assert _end(action, 100, 66.0, duration=1.0) >= FAST_CM


@pytest.mark.parametrize("action", ["FORWARD", "REVERSE"])
def test_the_starts_catch_both_planted_faults(action):
    for speed, room, floor in SLOW_STARTS:
        assert _end(action, speed, room, fault="ramp-3cm") < floor, speed
    assert _end(action, 100, 66.0, duration=1.0, fault="gain-1") < FAST_CM
