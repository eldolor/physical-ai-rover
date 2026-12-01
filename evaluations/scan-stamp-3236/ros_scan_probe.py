# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.236.A criterion 6: /scan as ROS receives it. Runs INSIDE the ROS
container (`docker exec -i C bash -lc 'source /opt/ros/humble/setup.bash &&
python3 - 60' < ros_scan_probe.py`): for every message, ROS time now at the
callback and header.stamp; prints one JSON object at the end."""
import json
import sys
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import LaserScan

DUR = float(sys.argv[1]) if len(sys.argv) > 1 else 60.0


class P(Node):
    def __init__(self):
        super().__init__("scan_stamp_probe")
        self.rows = []
        self.create_subscription(LaserScan, "/scan", self.cb, qos_profile_sensor_data)

    def cb(self, m):
        now = self.get_clock().now().nanoseconds / 1e9
        self.rows.append((now, m.header.stamp.sec + m.header.stamp.nanosec / 1e9))


rclpy.init()
n = P()
end = time.time() + DUR
while time.time() < end:
    rclpy.spin_once(n, timeout_sec=0.05)
print(json.dumps({"rows": n.rows}))
