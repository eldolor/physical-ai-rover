# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/rover_geometry.py

3.278 (Y8, PLAN-body-agnostic.md): the nominal Rover's numbers under the names
the tests have always used. Y8 removed them from the code (robot/safety.py,
robot/motion.py, robot/hardware_robot.py, sim/grid_world.py: each consumer now
reads its body's description), so a test that wants "the Rover's lidar offset"
reads it here -- from bodies/rover/body.yaml through robot/body.py, never a
literal. Tests are outside criterion (a)'s grep by the plan's own wording.
"""

from robot.body import nominal
from robot.safety import Geometry

BODY = nominal()
GEOMETRY = Geometry(BODY)

FOOTPRINT_LENGTH_M = BODY.footprint.length_m
FOOTPRINT_WIDTH_M = BODY.footprint.width_m
LIDAR_X_M = GEOMETRY.lidar_x_m
CHASSIS_WIDTH_CM = BODY.cone_width_cm
MAX_LINEAR_M_S = BODY.drive.max_v_m_s
VERB_STEP_M = BODY.verbs.step_m
VERB_FULL_SPEED_M_S = 2.0 * BODY.verbs.step_m
LIDAR_TO_REAR_BUMPER_CM = GEOMETRY.lidar_to_rear_bumper_cm
LIDAR_TO_FRONT_BUMPER_CM = GEOMETRY.lidar_to_front_bumper_cm
PATH_HALF_ANGLE_DEG = GEOMETRY.path_half_angle_deg
WHEEL_RADIUS_M = BODY.drive.diff.wheel_radius_m
TRACK_WIDTH_M = BODY.drive.diff.track_m
COUNTS_PER_REV = BODY.drive.diff.counts_per_rev
PAN_LIMITS_DEG = (BODY.gimbal.pan_min_deg, BODY.gimbal.pan_max_deg)
TILT_LIMITS_DEG = (BODY.gimbal.tilt_min_deg, BODY.gimbal.tilt_max_deg)
HALF_TRACK_M = BODY.drive.diff.track_m / 2
# world/nogo.py's HALF_WIDTH_M (0.12) until Y8: explore's zone_grow_m(footprint).
ZONE_GROW_M = __import__("brain.explore", fromlist=["zone_grow_m"]).zone_grow_m(BODY.footprint)
# 3.312: robot/tilt_guard.py's HALF_BASE_M (0.171 / 2) and sim/chassis_tilt.py's
# axle_x_m until 3.312: the description's drive.diff.axle_x_m.
AXLE_X_M = BODY.drive.diff.axle_x_m
AXLES_X_M = (BODY.drive.diff.front_axle_x_m, BODY.drive.diff.rear_axle_x_m)
HALF_BASE_M = BODY.drive.diff.wheelbase_m / 2
# brain/frontier.py's GOAL_CLEARANCE_M (0.22) and PASS_CLEARANCE_M (0.15) until
# 3.316: the body's goal_clearance_m / pass_clearance_m, with no default.
GOAL_CLEARANCE_M = __import__("brain.frontier", fromlist=["x"]).goal_clearance_m(BODY.footprint)
PASS_CLEARANCE_M = __import__("brain.frontier", fromlist=["x"]).pass_clearance_m(BODY.footprint)


def leave_clearance_m(min_distance_cm: float, length_m: float) -> float:
    """3.45's goal clearance, half the length plus the stop distance setting:
    `brain/explore.py`'s rule until 3.428 (`goal_room_m` there now). Kept here
    for the scripts that remake records made with it, never for new work."""
    return length_m / 2 + min_distance_cm / 100.0
