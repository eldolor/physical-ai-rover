# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
sim/maps/hazard_course.py -- 3.358.A: a course of low hazards (SIM_MAP=hazard_course).

A synthetic room built from 3.358's description of the hazards and their
sizes (`docs/plans/ros-alignment/3.358-hazard-course.md`), not from any
house: the room's shape and size are this file's own. What it keeps from
the description:

* four dumbbells in a row, 60 cm apart edge to edge (the description's 50-70
  cm; 60 is the one the 30 cm grid can draw), and 60 cm from each wall, so
  every way to the far side passes a gap of the course's width. Three stand
  on end at 0.18 m (above the lidar's 12 cm plane), one lies at 0.08 m
  (under it);
* the target, "blue running shoes", 1.8 m beyond the row (the description's
  1.5-2 m), in front of an armchair;
* an exercise ball to the right of the far side, and a weight rack's two
  bar feet (0.06 m, under the lidar) by the right wall;
* the start beside the right-hand dumbbell, facing the row.

Two things the Rover's camera did on 2026-12-09 are modelled on the world:
the detector reports a dumbbell as "toy car" (`GridWorld.detect_as`; 17 of
the 19 hazards that run were toy cars), and a dumbbell's range is a floor
cast with a pitch error (`GridWorld.camera_range_error`,
`sim.grid_world.CameraRangeError`): N(0, `SIM_CAMERA_PITCH_SIGMA_DEG`,
default 1.0) degrees a frame, seeded by `SIM_CAMERA_PITCH_SEED` (default 0).
Both are stand-ins until 3.357's gym frames measure them.

Known limits: every object is one or more whole 30 cm cells, so a dumbbell
(about 10 cm across) is three times its size here and the 60 cm gaps are
between cell edges; its true place is its cell's centre.
"""

import os

from sim.grid_world import CameraRangeError, GridWorld, Heading

#   x: 0         1
#      0123456789012345
LAYOUT = [
    "################",   # 0
    "#..............#",   # 1  armchair at x 7-8, y 1-2
    "#..............#",   # 2
    "#..............#",   # 3  the shoes at (8, 3)
    "#..............#",   # 4
    "#..............#",   # 5  the ball at x 11-12, y 5-6
    "#..............#",   # 6
    "#..............#",   # 7
    "#..............#",   # 8
    "#..............#",   # 9  the row: dumbbells at x 3, 6, 9, 12
    "#..............#",   # 10
    "#..............#",   # 11 the start, (13.5, 10.8)
    "#..............#",   # 12
    "#..............#",   # 13
    "#..............#",   # 14
    "#..............#",   # 15
    "#..............#",   # 16
    "################",   # 17
]

TARGET = "blue running shoes"
DUMBBELL = "dumbbell"
DUMBBELL_LYING = "dumbbell lying"
DUMBBELL_LABELS = (DUMBBELL, DUMBBELL_LYING)
# The label the detector reports for a dumbbell (the 12-09 log).
DETECTED_AS = "toy car"
ROW_Y = 9
DUMBBELL_X = (3, 6, 9, 12)
GAP_CELLS = 2                     # 60 cm edge to edge
SHOES = (8, 3)
START = (13.5, 10.8)              # cells; beside the right-hand dumbbell
START_HEADING = Heading.N

OBJECTS = {
    (DUMBBELL_X[0], ROW_Y): DUMBBELL_LYING,
    (DUMBBELL_X[1], ROW_Y): DUMBBELL,
    (DUMBBELL_X[2], ROW_Y): DUMBBELL,
    (DUMBBELL_X[3], ROW_Y): DUMBBELL,
    SHOES: TARGET,
    (7, 1): "armchair", (8, 1): "armchair", (7, 2): "armchair", (8, 2): "armchair",
    (11, 5): "exercise ball", (12, 5): "exercise ball",
    (11, 6): "exercise ball", (12, 6): "exercise ball",
    (14, 2): "weight rack foot", (14, 7): "weight rack foot",
}
HEIGHTS_M = {
    DUMBBELL: 0.18, DUMBBELL_LYING: 0.08,
    # At the lidar's plane, not under it: the shoes return a beam. 3.374's
    # grazing model (`SIM_LIDAR_GRAZE`) may name them for a run that wants
    # the Rover's flicker; the baseline leaves it off.
    TARGET: 0.12,
    "armchair": 0.9, "exercise ball": 0.6, "weight rack foot": 0.06,
}
ROOMS = {"gym": {(x, y) for y in range(1, 17) for x in range(1, 15)}}

PITCH_SIGMA_DEG = 1.0


def dumbbell_cells() -> list:
    """The four dumbbells' cells, left to right."""
    return [(x, ROW_Y) for x in DUMBBELL_X]


def build_hazard_course_world(pitch_sigma_deg: float = None, seed: int = None) -> GridWorld:
    """The course, its camera model on. `pitch_sigma_deg` and `seed` default
    to SIM_CAMERA_PITCH_SIGMA_DEG and SIM_CAMERA_PITCH_SEED ("" is unset)."""
    if pitch_sigma_deg is None:
        raw = os.environ.get("SIM_CAMERA_PITCH_SIGMA_DEG") or None
        try:
            pitch_sigma_deg = PITCH_SIGMA_DEG if raw is None else float(raw)
        except ValueError:
            raise ValueError(f"SIM_CAMERA_PITCH_SIGMA_DEG must be a number; got {raw!r}") from None
    if seed is None:
        raw = os.environ.get("SIM_CAMERA_PITCH_SEED") or "0"
        try:
            seed = int(raw)
        except ValueError:
            raise ValueError(f"SIM_CAMERA_PITCH_SEED must be an integer; got {raw!r}") from None
    world = GridWorld(layout=list(LAYOUT), rooms=ROOMS, objects=dict(OBJECTS),
                      heading=START_HEADING, x=START[0], y=START[1],
                      object_heights=dict(HEIGHTS_M))
    world.detect_as = {label: DETECTED_AS for label in DUMBBELL_LABELS}
    world.camera_range_error = CameraRangeError(DUMBBELL_LABELS, pitch_sigma_deg=pitch_sigma_deg,
                                                seed=seed)
    return world
