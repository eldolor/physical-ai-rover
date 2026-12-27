"""3.446.B bars 8, 10 and 13, one tree at a time. Simulator, in process.

    python evaluations/sim-depth-bumper-3446/same.py digest [seed] [poses]   bar 8
    python evaluations/sim-depth-bumper-3446/same.py noise [seed] [poses]    bar 10
    python evaluations/sim-depth-bumper-3446/same.py cost [seed] [poses]     bar 13

digest: a sha256 for each thing the change must not move. `PICAR_3446_STEP=<cells>` runs it
with another ray-march step, its own check: the picture's hash must then change.
noise: which zones and scalar readings drop out, 3 cm of noise and 0.3 dropout.
"""
import hashlib
import json
import logging
import math
import os
import random
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import candidate

logging.disable(logging.CRITICAL)
from sim import renderer  # noqa: E402
from sim.fake_lidar import world_caster  # noqa: E402
from sim.maps import build_world  # noqa: E402
from sim.mock_robot import MockRobot  # noqa: E402
from sim.mock_world import MockWorld  # noqa: E402
from sim.sensors import DistanceSensorModel  # noqa: E402

HOUSES = ("starter_house", "scaled_house", "home_first_floor", "complex_house")
if os.environ.get("PICAR_3446_STEP"):
    renderer.FPV_STEP = float(os.environ["PICAR_3446_STEP"])


def poses(house, seed, n):
    """Seeded free poses anywhere in the house, some with the camera swung."""
    w, rng = build_world(house), random.Random(f"{house}-{seed}")
    free = [(x, y) for y, row in enumerate(w.layout) for x, c in enumerate(row)
            if c != "#" and (x, y) not in w.solid_cells]
    for _ in range(n):
        x, y = rng.choice(free)
        yield (x + rng.uniform(.05, .95), y + rng.uniform(.05, .95), rng.uniform(-math.pi, math.pi),
               rng.choice((0, 0, 0, 1, -1)))


def digest(job):
    house, seed, n = job
    w = build_world(house)
    robot, world, lidar = MockRobot(w, drop_sensor=True), MockWorld(w), world_caster(w)
    shas = {}
    for x, y, theta, pan in poses(house, seed, n):
        w.x, w.y, w.theta, w.pan = x, y, theta, pan
        world.observe()
        frame, grid = robot.get_camera_frame(), robot.get_depth_grid()
        seen = {"jpeg": frame["image_base64"], "detections": frame["detections"],
                "wall_profile": renderer.wall_profile(w.layout, w.x, w.y, w.view_angle()), "floor": grid["floor"], "drop": grid["drop"],
                "grid_shape": [grid[k] for k in ("rows", "cols", "pan_deg", "fov_deg")],
                "scan": robot.get_scan(), "short_scan": robot.get_scan(max_range_m=0.6),
                "fake_lidar": [lidar(a, 0.0) for a in range(0, 360, 5)]}
        for k, v in seen.items():
            shas.setdefault(k, hashlib.sha256()).update(json.dumps(v, sort_keys=True, default=repr).encode())
    shas["map"] = hashlib.sha256(json.dumps(world.get_map(), sort_keys=True, default=repr).encode())
    return {"house": house, "poses": n, **{k: v.hexdigest() for k, v in shas.items()}}


def noise(job):
    house, seed, n = job
    w = build_world(house)
    robot = MockRobot(w, render=False, sensor=DistanceSensorModel(
        noise_stddev_cm=3.0, dropout_rate=0.3, rng=random.Random(seed)))
    out = []
    for x, y, theta, pan in poses(house, seed, n):
        w.x, w.y, w.theta, w.pan = x, y, theta, pan
        zones = robot.get_depth_grid()["zones"]
        # a drop-out is 0.0 for the scalar; a real reading is never under 2 cm
        out.append([house, "".join("x" if z["status"] == "unusable" else "." for z in zones),
                    robot.get_distance() == 0.0])
    return out


def cost(seed, n):
    w = build_world("home_first_floor")
    robot, ts = MockRobot(w, render=False), []
    for w.x, w.y, w.theta, w.pan in poses("home_first_floor", seed, n):
        t0 = time.perf_counter()
        robot.get_depth_grid()
        ts.append(time.perf_counter() - t0)
    return sorted(ts)[n // 2] * 1e3


if __name__ == "__main__":
    what, seed, n = sys.argv[1], int((sys.argv[2:] or [5])[0]), int((sys.argv[3:] or [50])[0])
    if what == "cost":
        print(f"get_depth_grid() median {cost(seed, n):.4f} ms over {n} poses")
        sys.exit()
    with ProcessPoolExecutor(4) as pool:
        got = list(pool.map({"digest": digest, "noise": noise}[what], [(h, seed, n) for h in HOUSES]))
    if what == "noise":
        got = [r for rows in got for r in rows]
        print(f"noise: {len(got)} poses, {sum(r[1].count('x') for r in got)} zones and "
              f"{sum(r[2] for r in got)} scalar readings dropped")
    else:
        for r in got:
            print(r["house"], {k: v[:10] for k, v in r.items() if k not in ("house", "poses")})
    candidate.keep(f"{what}-{seed}", got)
