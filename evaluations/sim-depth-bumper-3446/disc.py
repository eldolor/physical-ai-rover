"""3.446.A: a disc mover (0.15 m radius) dead ahead, true room 2 to 100 cm: what the row
and the scalar say. Simulator, in process.

    PICAR_3446=<parts> python evaluations/sim-depth-bumper-3446/disc.py
"""
import candidate
from sim import renderer
from sim.maps import build_world
from sim.mock_robot import MockRobot

w = build_world("home_first_floor")
real = type(w).camera_level_cells.fget
best = max(((renderer.cast_ray_exact(w.layout, x + .5, y + .5, 0.0, solid=w.solid_cells), x + .5, y + .5)
            for y, row in enumerate(w.layout) for x, c in enumerate(row)
            if c != "#" and (x, y) not in w.solid_cells))
w.x, w.y, w.theta = best[1], best[2], 0.0
out = []
for room in range(2, 101):
    ahead = (room + 12.65 + 15.0) / 30.0
    disc = (w.x + ahead, w.y, 0.5)
    type(w).camera_level_cells = property(lambda s: renderer.SolidWithDiscs(real(s), (disc,)))
    r = MockRobot(w, render=False)
    zones = [z["distance_cm"] for z in r.get_depth_grid()["zones"][2:6] if z["distance_cm"] is not None]
    out.append((min(zones, default=999) - room, r.get_distance() - room))
type(w).camera_level_cells = property(real)
print(f"parts {candidate.PARTS or 'none'}: free {best[0] * 30:.0f} cm; row less true "
      f"{min(o[0] for o in out):+.2f} to {max(o[0] for o in out):+.2f}; scalar less true "
      f"{min(o[1] for o in out):+.2f} to {max(o[1] for o in out):+.2f}")
candidate.keep("disc", out)
