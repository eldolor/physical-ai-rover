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
`scan_points_cm` / `verb_speed_m_s` need `LIDAR_X_M` and `VERB_FULL_SPEED_M_S`.
Y7 (3.277) made both numbers reads of the body description.
"""

import math

from robot.body import nominal as _nominal_body

# Y7 (3.277): both numbers are reads of the Rover's description
# (bodies/rover/body.yaml); the names stay as aliases until Y8 (D-8).
# The lidar sits this far ahead of base_link (3.27). The same number is
# `laser_x` in the xacro and the sim's scan origin (`tests/test_wall_linters.py`).
# Re-measure on the car.
LIDAR_X_M = _nominal_body().lidar.x_m

# A verb's `speed` 0-100 is a fraction of 2 moves of `verbs.step_m` (0.30 m)
# a second -- the rule every backend's verbs share (`moves_for()`).
VERB_FULL_SPEED_M_S = 2.0 * _nominal_body().verbs.step_m


class SafetyViolation(Exception):
    """Raised when an action is blocked by the safety layer."""


def verb_speed_m_s(speed) -> float:
    """A straight verb's `speed` (0-100) as metres per second."""
    return max(0.0, min(100.0, float(speed))) / 100.0 * VERB_FULL_SPEED_M_S


def scan_points_cm(scan: dict):
    """Every return of a scan as a point in the BODY frame (`base_link`):
    `(x, y)` in cm, x ahead and y to the LEFT (REP-103), with the lidar's
    `LIDAR_X_M` offset applied -- 3.27. Scan angles are clockwise-positive
    with 0 ahead, the project's bearing convention. Beams with no return are
    skipped. The one place a scan is moved off the lidar; every distance-to-
    chassis judgement goes through it."""
    a0, inc = scan["angle_min_deg"], scan["angle_increment_deg"]
    off = LIDAR_X_M * 100.0
    for i, r in enumerate(scan["ranges_m"]):
        if r is None:
            continue
        a = math.radians(a0 + i * inc)
        yield r * 100.0 * math.cos(a) + off, -r * 100.0 * math.sin(a)
