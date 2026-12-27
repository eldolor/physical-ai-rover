"""3.442 evidence 2: how far the grid house's scalar `get_distance()` is from the
room ahead of the car's front. Simulator, in process, no noise, camera centered.

    python evaluations/sensor-to-bumper-3442/scalar.py

The truth is a ray cast in 0.001-cell steps from the body's center, less half the
Rover's 25.3 cm length. The scalar is a whole number of 30 cm cells. From the
Thermos pass on step B, 2026-12-27.
"""
import logging
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
logging.disable(logging.CRITICAL)

from sim import renderer  # noqa: E402
from sim.maps import build_world  # noqa: E402
from sim.mock_robot import MockRobot  # noqa: E402
from tests import footprint_sweep as fs  # noqa: E402

poses = over = 0
worst = (-99.0, None)
for house in ("starter_house", "scaled_house", "home_first_floor"):
    for x, y in fs.starts(house, 200, 0):
        for heading in (0, 90, 180, 270):
            w = build_world(house)
            w.x, w.y, w.theta = x, y, math.radians(heading)
            step, renderer.FPV_STEP = renderer.FPV_STEP, 0.001
            raw = renderer.cast_ray(w.layout, x, y, w.view_angle(), solid=w.camera_level_cells)
            renderer.FPV_STEP = step
            if raw >= renderer.FPV_MAX_DIST:
                continue                      # nothing in range to measure
            true = max(0.0, raw * 30.0 - 12.65)
            said = MockRobot(w, render=False).get_distance()
            poses += 1
            over += said > true + 0.1
            if said - true > worst[0]:
                worst = (said - true, (house, round(x, 2), round(y, 2), heading, said, round(true, 2)))
print(f"{poses} poses, {over} read too far; worst {worst[0]:.2f} cm: "
      f"(house, x, y, heading, reported cm, true cm) = {worst[1]}")
