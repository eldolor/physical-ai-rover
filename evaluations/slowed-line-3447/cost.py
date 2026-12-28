# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
Bar 13: what one vet costs. Run it alone: it is a timing.

    python evaluations/slowed-line-3447/cost.py <seed> <out.json>

Fifteen runs an arm (amendment 4), alternating which arm goes first. A run is a new command
and its re-vet at each of 300 poses, on a fresh reading each; its number is
the median vet. The bar compares the medians of the fifteen.
"""
import json
import math
import random
import statistics
import sys
import time
from pathlib import Path

import common
from common import HOUSES, verdict

ARMS = {"dev": common.install("dev"), "fix": common.load("fix")}
from tests import footprint_sweep as fs                       # noqa: E402
from sim.maps import build_world                              # noqa: E402
from sim.mock_robot import MockRobot, WHEEL_RADIUS_M          # noqa: E402

RUNS, POSES = 15, 75


def run(module, places) -> float:
    took = []
    for house, starts in places.items():
        world = build_world(house)
        robot = MockRobot(world, render=False)
        safety = module.SafetyController(robot, 5.0)
        for x, y, theta, v in starts:
            world.x, world.y, world.theta = x, y, theta
            w = v / WHEEL_RADIUS_M
            for revet in (False, True):
                t = time.perf_counter()
                left, right, _ = safety.vet_wheel_velocity(w, w, revet=revet)
                took.append(time.perf_counter() - t)
                w = left or w
    return statistics.median(took) * 1e6


if __name__ == "__main__":
    seed = int(sys.argv[1])
    common.check_arms(seed)
    common.size(seed, True)
    rng = random.Random(f"3447-cost-{seed}")
    places = {h: [(x, y, rng.uniform(0, 2 * math.pi), rng.choice((-0.3, -0.1, 0.1, 0.3)))
                  for x, y in fs.starts(h, POSES, f"3447-cost-{seed}")] for h in HOUSES}
    for module in ARMS.values():
        run(module, places)                 # warm: imports, caches
    got = {a: [] for a in ARMS}
    for i in range(RUNS):
        for arm in (list(ARMS) if i % 2 == 0 else list(ARMS)[::-1]):
            got[arm].append(round(run(ARMS[arm], places), 2))
    ratio = statistics.median(got["fix"]) / statistics.median(got["dev"])
    Path(sys.argv[2]).write_text(json.dumps({**common.head_of(seed), "median_us": got, "ratio": round(ratio, 4)}) + "\n")
    sys.exit(not verdict(13, "one vet's cost", ratio <= 1.05, f"{ratio:.3f} times dev's; medians, us: {got}"))
