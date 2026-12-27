"""3.446.A design probe: each reading less the true room, over headings and pans.
Simulator, in process, no noise.

    PICAR_3446=<parts> python evaluations/sim-depth-bumper-3446/errors.py [seed] [starts]

Truth is built here from the layout's squares and shares no ray cast with the code
under test: a ray against each occupied square (slab test).
* row: over the path zones, the least (d cos(b) - 12.65), b the ray's bearing from the
  BODY's nose: how far the front edge can go before that hit point reaches it.
* scalar: on the camera's axis, d - 12.65, capped at 300: the room after facing it.
"""
import logging
import math
import sys
from concurrent.futures import ProcessPoolExecutor

import candidate  # noqa: F401  (installs PICAR_3446)

logging.disable(logging.CRITICAL)
from robot.safety import path_zone_indices  # noqa: E402
from sim import renderer  # noqa: E402
from sim.maps import build_world  # noqa: E402
from sim.mock_robot import MockRobot  # noqa: E402
from tests import footprint_sweep as fs  # noqa: E402

HALF = 12.65
HOUSES = ("starter_house", "scaled_house", "home_first_floor", "complex_house")
HEADINGS = range(0, 360, 15)
REACH = 14.0


def squares(w, x, y):
    own, out = (math.floor(x), math.floor(y)), []
    solid = w.camera_level_cells
    for cy in range(int(y) - 15, int(y) + 16):
        for cx in range(int(x) - 15, int(x) + 16):
            if renderer._cell_at(w.layout, cx, cy) == "#" or ((cx, cy) in solid and (cx, cy) != own):
                out.append((cx, cy))
    return out


def true_ray(cells, x, y, a):
    dx, dy = math.cos(a), math.sin(a)
    best = REACH
    for cx, cy in cells:
        lo, hi = 0.0, best
        for p, d, c in ((x, dx, cx), (y, dy, cy)):
            if abs(d) < 1e-12:
                if not c <= p <= c + 1:
                    break
                continue
            t0, t1 = (c - p) / d, (c + 1 - p) / d
            lo, hi = max(lo, min(t0, t1)), min(hi, max(t0, t1))
            if lo > hi:
                break
        else:
            best = min(best, lo)
    return best


def one(job):
    house, x, y, pan = job
    w = build_world(house)
    w.x, w.y, w.pan = x, y, pan / 90.0
    cells, out = squares(w, x, y), []
    for h in HEADINGS:
        w.theta = math.radians(h)
        r = MockRobot(w, render=False)
        g = r.get_depth_grid()
        idx = path_zone_indices(1, g["cols"], g["fov_deg"], g["pan_deg"])
        said, true = [], []
        for i in idx:
            rel = -renderer.FPV_FOV / 2 + renderer.FPV_FOV * (i + 0.5) / g["cols"]
            d = true_ray(cells, x, y, w.view_angle() + rel)
            if g["zones"][i]["distance_cm"] is not None:
                said.append(g["zones"][i]["distance_cm"])
            if d < REACH:
                true.append(max(0.0, d * 30 * math.cos(rel + math.radians(pan)) - HALF))
        if true:
            out.append(("row", h, (min(said) if said else 999.0) - min(true), min(true)))
        d = true_ray(cells, x, y, w.view_angle())
        if d < REACH:
            t = min(300.0, max(0.0, d * 30 - HALF))
            out.append(("scalar", h, r.get_distance() - t, t))
    return out


def main():
    seed, n = (int(v) for v in (sys.argv[1:] + ["5", "60"][len(sys.argv) - 1:]))
    print(f"parts {candidate.PARTS or 'none (today)'}; seed {seed}, {n} starts a house, "
          f"{len(HOUSES)} houses, {len(HEADINGS)} headings")
    with ProcessPoolExecutor(4) as pool:
        for pan in (0, 5, 10, 15, 30, 45, 90, -90):
            jobs = [(h, x, y, pan) for h in HOUSES for x, y in fs.starts(h, n, seed)]
            rows = [r for rs in pool.map(one, jobs, chunksize=8) for r in rs]
            for kind in ("row", "scalar"):
                for name, keep in (("axis", lambda h: h % 90 == 0), ("all", lambda h: True)):
                    e = [r for r in rows if r[0] == kind and keep(r[1])]
                    if not e or (pan and name == "axis"):
                        continue
                    far, near = max(e, key=lambda r: r[2]), min(e, key=lambda r: r[2])
                    err = sorted(r[2] for r in e)
                    print(f"pan {pan:4} {kind:6} {name:4} n {len(e):5}: far by >0.1 cm "
                          f"{sum(v > 0.1 for v in err):5}, worst {far[2]:+7.2f} at {far[3]:.1f} true; "
                          f"nearest {near[2]:+7.2f}; median {err[len(err) // 2]:+.2f}; "
                          f"far, true under 40: {max((r[2] for r in e if r[3] < 40), default=0):+.2f}")


if __name__ == "__main__":
    main()
