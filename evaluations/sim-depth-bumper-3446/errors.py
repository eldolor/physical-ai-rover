"""3.446.A design probe: each reading less the true room, zone by zone, over headings and
pans. Simulator, in process, no noise.

    PICAR_3446=<parts> python evaluations/sim-depth-bumper-3446/errors.py [seed] [starts]

Truth is built here from the layout's squares (a slab test per ray and square) and shares
no ray cast with the code under test.
* row: for EACH of the 8 zones, the room along its own center ray. `slice` is the least
  room over 49 rays across the zone's whole slice, what falls between rays included. A zone
  whose center is within 30 deg of the body's nose: how far the front bumper can go before
  that point is level with it. Any other zone: the same after facing the camera's way.
* scalar: on the camera's axis, d less half the length, at most 300.
A zone with no reading where a square is in range counts as 999 cm.
"""
import logging
import math
import sys
from concurrent.futures import ProcessPoolExecutor

import candidate  # (installs PICAR_3446)
import numpy as np

logging.disable(logging.CRITICAL)
from sim import renderer  # noqa: E402
from sim.maps import build_world  # noqa: E402
from sim.mock_robot import MockRobot  # noqa: E402
from tests import footprint_sweep as fs  # noqa: E402

HALF = 12.65
HOUSES = ("starter_house", "scaled_house", "home_first_floor", "complex_house")
PANS = (0, 5, -10, 15, 30, 45, 90, -90)
REACH, PER = 14.0, 49


def squares(w, x, y):
    own, out = (math.floor(x), math.floor(y)), []
    solid = w.camera_level_cells
    for cy in range(int(y) - 15, int(y) + 16):
        for cx in range(int(x) - 15, int(x) + 16):
            if renderer._cell_at(w.layout, cx, cy) == "#" or ((cx, cy) in solid and (cx, cy) != own):
                out.append((cx, cy))
    return out


def true_rays(cells, x, y, angles):
    """Cells to the first square, for every angle; REACH where there is none."""
    c = np.asarray(cells, float)[None, :, :]
    a = np.asarray(angles, float)[:, None]
    with np.errstate(divide="ignore", invalid="ignore"):
        lo, hi = np.zeros((a.shape[0], c.shape[1])), np.full((a.shape[0], c.shape[1]), REACH)
        for p, d, k in ((x, np.cos(a), 0), (y, np.sin(a), 1)):
            t0, t1 = (c[:, :, k] - p) / d, (c[:, :, k] + 1 - p) / d
            lo, hi = np.maximum(lo, np.minimum(t0, t1)), np.minimum(hi, np.maximum(t0, t1))
    return np.where(lo <= hi, lo, REACH).min(axis=1)


def one(job):
    house, x, y, start, count = job
    w = build_world(house)
    w.x, w.y = x, y
    cells, out = squares(w, x, y), []
    rel = np.radians(-30 + 7.5 * (np.arange(8)[:, None] + np.linspace(0, 1, PER)[None, :])).ravel()
    r = MockRobot(w, render=False)
    for pan in PANS:
        w.pan = pan / 90.0
        for k in range(24):
            h = k * 15 if start is None else (start + k * 14.87) % 360
            w.theta = math.radians(h)
            nose = rel + math.radians(pan)
            mid = np.repeat(np.radians(-26.25 + 7.5 * np.arange(8)) + math.radians(pan), PER)
            along = np.where(np.abs(mid) <= math.radians(30), nose, rel)
            d = true_rays(cells, x, y, w.view_angle() + rel)
            room = np.where(d < REACH, np.maximum(0.0, d * 30 * np.cos(along) - HALF), np.inf)
            for i, z in enumerate(r.get_depth_grid()["zones"]):
                t = float(room[i * PER:(i + 1) * PER].min())
                said = 999.0 if z["distance_cm"] is None else z["distance_cm"]
                if t < math.inf:
                    out.append(("slice", pan, i, said - t, t, h))
                t = float(room[i * PER + PER // 2])
                if t < math.inf:
                    out.append(("row", pan, i, said - t, t, h))
            d0 = float(true_rays(cells, x, y, [w.view_angle()])[0])
            if d0 < REACH:
                t = min(300.0, max(0.0, d0 * 30 - HALF))
                out.append(("scalar", pan, -1, r.get_distance() - t, t, h))
    return out


def main():
    seed, n = (int(v) for v in (sys.argv[1:] + ["5", "12"][len(sys.argv) - 1:]))
    print(f"parts {candidate.PARTS or 'none (today)'}; seed {seed}, {n} starts a house, {len(HOUSES)} houses, "
          f"24 headings, pans {PANS}")
    jobs = [(h, x, y, None if k % 2 else (37 * k) % 360 + .3, 24)
            for h in HOUSES for k, (x, y) in enumerate(fs.starts(h, n, seed))]
    with ProcessPoolExecutor(4) as pool:
        rows = [r for rs in pool.map(one, jobs) for r in rs]
    # kind, pan, zone, reading less truth, truth, heading
    candidate.keep(f"errors-{seed}", [[*r[:3], round(r[3], 3), round(r[4], 2), round(r[5], 2)]
                                      for r in rows if r[0] != "slice"])
    for kind in ("row", "slice", "scalar"):
        for name, keep in (("centered", lambda p: p == 0), ("panned 5-30", lambda p: 0 < abs(p) <= 30),
                           ("peek 45-90", lambda p: abs(p) >= 45)):
            e = [r for r in rows if r[0] == kind and keep(r[1])]
            for band, top in (("room <= 60", 60), ("all", 1e9)):
                b = [r for r in e if r[4] <= top]
                far, near = max(b, key=lambda r: r[3]), min(b, key=lambda r: r[3])
                print(f"  {kind:6} {name:11} {band:10} n {len(b):6}: above by >0.05 {sum(r[3] > .05 for r in b):6}, "
                      f"by >1.5 {sum(r[3] > 1.5 for r in b):5}, worst {far[3]:+8.2f} (zone {far[2]}, pan {far[1]}, true {far[4]:.1f}); "
                      f"nearest {near[3]:+7.2f}")


if __name__ == "__main__":
    main()
