# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.442.B bar 1: the depth path's answers are the same before and after.

Run from the repo root of the tree being measured:
    python evaluations/sensor-to-bumper-3442/digest.py [config.yaml]

480 poses (20 starts in each of three houses, 8 headings; seed 0). At each,
`path_clearance()` and `forward_clearance()`, number and source, from a
controller built with the stop distance and the offset that config/schema.py
loads from the file (config/robot.yaml unless one is named). Three bodies: the
simulator, the real Rover's shape (no level row, scalar 0.0) with a scan, and
that shape without one. Prints a sha256 for each.
"""
import collections
import hashlib
import json
import logging
import math
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
for _name in ("ROBOT_BAND_HOLD", "ROBOT_BLIND_STRIP_MEMORY", "SIM_FLOOR_BAND"):
    os.environ.pop(_name, None)
logging.disable(logging.CRITICAL)

from config import schema                                              # noqa: E402
from robot.interface import unusable_grid, unusable_scan               # noqa: E402
from robot.safety import SafetyController                              # noqa: E402
from sim.maps import build_world                                       # noqa: E402
from sim.mock_robot import MockRobot                                   # noqa: E402
from tests import footprint_sweep as fs                                # noqa: E402

HOUSES = ("starter_house", "scaled_house", "home_first_floor")


class RoverShape:
    """What HardwareRobot answers on the car with no body sensors: every
    level zone unusable, scalar 0.0, the depth camera's own blocks."""

    def __init__(self, robot, scan):
        self._robot, self._scan = robot, scan

    def get_depth_grid(self):
        grid = self._robot.get_depth_grid()
        return {**unusable_grid(), **{k: grid[k] for k in ("floor", "drop") if k in grid}}

    def get_distance(self):
        return 0.0

    def get_scan(self, max_range_m=None):
        return self._robot.get_scan(max_range_m=max_range_m) if self._scan else unusable_scan()

    def __getattr__(self, name):
        return getattr(self._robot, name)


BODIES = {"simulator": lambda r: r,
          "rover, scan": lambda r: RoverShape(r, True),
          "rover, no scan": lambda r: RoverShape(r, False)}


def main(path=None):
    cfg = schema.load(path).safety
    print(f"stop {cfg.min_distance_cm:g} cm, offset {cfg.sensor_to_bumper_cm:g} cm")
    out = {name: [] for name in BODIES}
    for house in HOUSES:
        for x, y in fs.starts(house, 20, 0):
            for deg in range(0, 360, 45):
                world = build_world(house)
                world.x, world.y, world.theta = x, y, math.radians(deg)
                robot = MockRobot(world, render=False)
                for name, wrap in BODIES.items():
                    s = SafetyController(wrap(robot), cfg.min_distance_cm,
                                         sensor_to_bumper_cm=cfg.sensor_to_bumper_cm)
                    out[name].append([s.path_clearance(), s.forward_clearance()])
    for name, rows in out.items():
        sha = hashlib.sha256(json.dumps(rows).encode()).hexdigest()
        print(f"{name:15} {sha}  {len(rows)} poses  "
              f"{dict(collections.Counter(r[0][1] for r in rows))}")


if __name__ == "__main__":
    main(*sys.argv[1:2])
