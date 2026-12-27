"""3.446.A: 3.442's scalar.py over 8 headings (a number its section never recorded), with
the exact ray as truth. Simulator, in process, no noise, camera centered.

    PICAR_3446=<parts> python evaluations/sim-depth-bumper-3446/scalar8.py
"""
import logging
import math

import candidate

logging.disable(logging.CRITICAL)
from sim import renderer  # noqa: E402
from sim.maps import build_world  # noqa: E402
from sim.mock_robot import MockRobot  # noqa: E402
from tests import footprint_sweep as fs  # noqa: E402

for headings in ((0, 90, 180, 270), tuple(range(0, 360, 45))):
    poses, over, worst = 0, 0, (-99.0,)
    for house in ("starter_house", "scaled_house", "home_first_floor"):
        w = build_world(house)
        r = MockRobot(w, render=False)
        for x, y in fs.starts(house, 200, 0):
            for h in headings:
                w.x, w.y, w.theta = x, y, math.radians(h)
                d = renderer.cast_ray_exact(w.layout, x, y, w.view_angle(), solid=w.camera_level_cells)
                if d >= renderer.FPV_MAX_DIST:
                    continue
                true, said = max(0.0, d * 30 - 12.65), r.get_distance()
                poses, over = poses + 1, over + (said > true + 0.1)
                worst = max(worst, (said - true, house, round(x, 2), round(y, 2), h, said, round(true, 2)))
    print(f"parts {candidate.PARTS or 'none'}, {len(headings)} headings: {poses} poses, {over} too far, worst {worst}")
