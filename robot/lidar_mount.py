# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/lidar_mount.py

3.266 / Y5 (audit L2): where the lidar sits on the body, split out of the
driver (`robot/lidar_ld19.py`) so `robot/mover_tracker.py` (core) need not
import a driver. `robot.lidar_ld19.LIDAR_YAW_DEG` stays importable.

Y7 (3.277): the NOMINAL yaw, read from the Rover's description; a unit's
measured yaw (bodies/rover/calibration/<unit>.yaml, or LIDAR_YAW_DEG in the
env) is resolved by `robot.body.load_body()` and handed to the driver by
`robot/factory.py`. The name is an alias until Y8 (D-8).
"""

from robot.body import nominal as _nominal_body

# `[CAD]` -- Waveshare's URDF turns the lidar 90 degrees to the left
# (3.26/3.27): the lidar's zero faces the robot's left, which is -90 in the
# body's clockwise-positive frame. A body bearing is the lidar's own angle
# plus this. Measured on the car by 3.42 criterion 7 (a box dead ahead must
# read 0 +/- 2 degrees); until then it is the CAD's word.
LIDAR_YAW_DEG = _nominal_body().lidar.yaw_deg
