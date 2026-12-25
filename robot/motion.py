# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/motion.py

3.270 / Y6 (PLAN-body-agnostic.md): the few safety-layer names that brain/ and
control/ share, so they need not import `robot.safety` (the veto's own module).
`robot/safety.py` re-exports every one: `robot.safety.SafetyViolation is
robot.motion.SafetyViolation`, one class, never a copy. A pure move.

Why a new module, not `robot/interface.py`: interface.py is the body contract;
these are the safety layer's vocabulary and two numbers that go with it, and
`scan_points_cm` / `verb_speed_m_s` need a lidar offset and a verb step.
Y7 (3.277) made both numbers reads of the body description; Y8 (3.278) removed
the aliases: each caller passes its own body's (`describe()`'s `lidar.x_m`,
`verbs.step_m`), the brain's from `GET /body`.
"""

import math

from robot.body import nominal as _nominal_body

# Y8 (3.278): what `scan_points_cm()` uses when no offset is passed -- for the
# frozen references alone (`tests/pivot_reference.py`, `tests/vet_reference.py`
# call it with the scan only, and are never edited). Live code passes its
# body's offset; tests/test_layering.py checks every live call does.
_NOMINAL_LIDAR_OFFSET_M = _nominal_body().lidar.x_m

# Y7's two creep numbers the brain shares (3.44), moved here from
# robot/safety.py by Y8 so brain/explore.py need not import the veto's module
# (re-exported there: one object). A verb asked at or under CREEP_M_S needs
# only CREEP_MARGIN_CM of room.
#
# Body-independent: safety policy, not body description, so not in
# bodies/<name>/body.yaml (3.420). Every clearance is turned into a distance
# from the body's leading edge before a bar is compared (the scan through
# `robot.safety.Geometry`, the depth grid through `safety.sensor_to_bumper_cm`),
# so the margin is the gap kept past that edge whatever the body's size. The
# margin took its 3 cm from the corridor's side margin (3.18),
# `CORRIDOR_SIDE_MARGIN_CM`, which 3.278 kept in the safety layer as "a margin,
# not geometry"; it sits with that one, PIVOT_MARGIN_CM, DROP_MARGIN_CM, the
# reaction time and DECEL_M_S2. stop_distance_cm()'s speed term stays under
# that margin up to about 0.089 m/s; CREEP_M_S sits well under it (0.84 cm at
# 0.03). What could set them per body (a range sensor's accuracy, braking) is
# not in the description; if a second body differs there, the whole family
# moves together. tests/test_creep_policy_3420.py pins it.
CREEP_M_S = 0.03
CREEP_MARGIN_CM = 3.0


class SafetyViolation(Exception):
    """Raised when an action is blocked by the safety layer."""


def verb_speed_m_s(speed, step_m: float) -> float:
    """A straight verb's `speed` (0-100) as metres per second: a fraction of
    2 moves of `step_m` (the body's `verbs.step_m`) a second -- the rule every
    backend's verbs share (`moves_for()`)."""
    return max(0.0, min(100.0, float(speed))) / 100.0 * (2.0 * step_m)


def scan_points_cm(scan: dict, lidar_x_m: float = None):
    """Every return of a scan as a point in the BODY frame (`base_link`):
    `(x, y)` in cm, x ahead and y to the LEFT (REP-103), with the lidar's
    offset ahead of base_link (`lidar_x_m`, the body's `lidar.x_m`) applied
    -- 3.27. Scan angles are clockwise-positive
    with 0 ahead, the project's bearing convention. Beams with no return are
    skipped. The one place a scan is moved off the lidar; every distance-to-
    chassis judgement goes through it."""
    a0, inc = scan["angle_min_deg"], scan["angle_increment_deg"]
    off = (_NOMINAL_LIDAR_OFFSET_M if lidar_x_m is None else lidar_x_m) * 100.0
    for i, r in enumerate(scan["ranges_m"]):
        if r is None:
            continue
        a = math.radians(a0 + i * inc)
        yield r * 100.0 * math.cos(a) + off, -r * 100.0 * math.sin(a)
