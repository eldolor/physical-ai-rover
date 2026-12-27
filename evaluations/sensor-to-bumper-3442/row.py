"""3.442 evidence 2: the poses where the grid house's level row reads farther than
the room ahead, and what the full veto answers there. Simulator, in process, no
noise, camera centered.

    python evaluations/sensor-to-bumper-3442/row.py

The truth is `renderer.cast_ray_exact()` along the same four path rays, less half
the Rover's 25.3 cm length. The row is cast by `cast_ray()`, which marches in
1.5 cm steps and can pass between two diagonal cells.
"""
import logging
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
logging.disable(logging.CRITICAL)

from robot.safety import SafetyController  # noqa: E402
from sim import renderer  # noqa: E402
from sim.maps import build_world  # noqa: E402
from sim.mock_robot import MockRobot  # noqa: E402
from tests import footprint_sweep as fs  # noqa: E402

PATH_ZONES = (2, 3, 4, 5)                     # of 8, what `path_zone_indices()` picks here

poses, far = 0, []
for house in ("starter_house", "scaled_house", "home_first_floor"):
    for x, y in fs.starts(house, 200, 0):
        for heading in range(0, 360, 45):
            w = build_world(house)
            w.x, w.y, w.theta = x, y, math.radians(heading)
            r = MockRobot(w, render=False)
            veto = SafetyController(r, min_distance_cm=5)
            said, source = veto.path_clearance(r.get_depth_grid())
            if source != "depth_grid":
                continue
            poses += 1
            left = w.view_angle() - renderer.FPV_FOV / 2
            true = max(0.0, min(
                renderer.cast_ray_exact(w.layout, x, y, left + renderer.FPV_FOV * (i + 0.5) / 8,
                                        solid=w.camera_level_cells) * 30.0 - 12.65
                for i in PATH_ZONES))
            if said > true + 0.1:
                far.append((said - true, house, round(x, 2), round(y, 2), heading, said,
                            round(true, 1), veto.forward_clearance()))
print(f"{poses} poses, {len(far)} read too far; worst {max(f[0] for f in far):.1f} cm")
for f in far:
    print("  house %s, x %s, y %s, heading %s: row %s, true %s, forward_clearance() %s" % f[1:])
