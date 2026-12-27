"""3.446.A design probe (after the second opinion): the row against EVERY ray in the path
zones' slices, not only its own. Simulator, in process, no noise, camera centered.

    PICAR_3446=<parts> python evaluations/sim-depth-bumper-3446/gaps.py [seed] [starts]

Truth: the least (d cos b - 12.65) over 241 rays from -15 to +15 deg (the four path zones'
slices), by `errors.py`'s own slab cast. `inner` is the same over -11.25 to +11.25 deg.
Also times `get_depth_grid()`.
"""
import math
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import candidate
from errors import HALF, HOUSES, squares, true_rays
from sim.maps import build_world
from sim.mock_robot import MockRobot
from tests import footprint_sweep as fs

RAYS = [math.radians(-15 + 30 * k / 240) for k in range(241)]


def one(job):
    house, x, y = job
    w = build_world(house)
    w.x, w.y = x, y
    cells, out = squares(w, x, y), []
    cells = [c for c in cells if math.hypot(c[0] + .5 - x, c[1] + .5 - y) < 5]
    for h in range(0, 360, 15):
        w.theta = math.radians(h)
        d = true_rays(cells, x, y, [w.theta + a for a in RAYS])
        rooms = [(a, max(0.0, v * 30 * math.cos(a) - HALF)) for a, v in zip(RAYS, d)]
        whole = min(r for _, r in rooms)
        inner = min(r for a, r in rooms if abs(a) <= math.radians(11.26))
        if whole > 60:
            continue
        z = MockRobot(w, render=False).get_depth_grid()["zones"][2:6]
        said = min((v["distance_cm"] for v in z if v["distance_cm"] is not None), default=999.0)
        out.append((said - whole, said - inner, inner, h, fs.truth(w)[0], said))
    return out


if __name__ == "__main__":
    seed, n = (int(v) for v in (sys.argv[1:] + ["5", "12"][len(sys.argv) - 1:]))
    with ProcessPoolExecutor(3) as pool:
        rows = [r for rs in pool.map(one, [(h, x, y) for h in HOUSES for x, y in fs.starts(h, n, seed)]) for r in rs]
    print(f"parts {candidate.PARTS or 'none'} rays {candidate.SLICE_RAYS if 's' in candidate.PARTS else 1}, {len(rows)} poses")
    for name, k in (("all slices", 0), ("inner", 1)):
        e = sorted(r[k] for r in rows)
        print(f"  {name}: above by >0.1 cm {sum(v > .1 for v in e)}, worst {e[-1]:+.2f}; nearest {e[0]:+.2f}, median {e[len(e) // 2]:+.2f}; "
              f"under 40 cm true worst {max(r[k] for r in rows if r[2] < 40):+.2f}")
    t = [r for r in rows if r[4] < 40]
    print(f"  against travel to contact under 40 cm: row above by >0.1 cm in {sum(r[5] > r[4] + .1 for r in t)} of {len(t)}, "
          f"worst {max(r[5] - r[4] for r in t):+.2f}")
    r = MockRobot(build_world("home_first_floor"), render=False)
    ts = []
    for _ in range(400):
        t0 = time.perf_counter(); r.get_depth_grid(); ts.append(time.perf_counter() - t0)
    print(f"  get_depth_grid() median {sorted(ts)[200] * 1e3:.2f} ms")
