# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.446.C bar 15: 3.418's trips home from a nook, one tree at a time. Simulator, in process.

    python evaluations/sim-depth-bumper-3446/nooks.py <seed> [nooks a house]

The trip is `tests/wedged_bar_sweep.py`'s `nook_trip()` as shipped: the robot creeps into a U
one cell wide to a seeded forward reading at the 5 cm stop, then goes home through
`MissionRunner`. What is new is where: 3.418 has 80 nooks of one house. Here every nook
`tight_home_sweep.nooks()` could draw is listed, in three houses, and the seed picks among them
and sets the offsets. Each nook is entered at 3 depths, the long way and the last 0.25 m only.
"""
import logging
import math
import random
import sys
from concurrent.futures import ProcessPoolExecutor

import candidate

logging.disable(logging.CRITICAL)
from sim.grid_world import CELL_WALL  # noqa: E402
from sim.maps import build_world  # noqa: E402
from tests import tight_home_sweep as th  # noqa: E402
from tests import wedged_bar_sweep as wb  # noqa: E402

HOUSES = ("scaled_house", "home_first_floor", "complex_house")
WAYS = ("long", "short")


def every_nook(house):
    """All of `tight_home_sweep.nooks()`'s candidates by its own rules, not a draw of them."""
    w = build_world(house)
    dock, out = (w.x, w.y), []

    def free(c):
        return w._cell(*c) != CELL_WALL and c not in w.objects

    for y, row in enumerate(w.layout):
        for x, ch in enumerate(row):
            if ch != "." or math.hypot(x + 0.5 - dock[0], y + 0.5 - dock[1]) < 4:
                continue
            for d in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                p = (-d[1], d[0])
                u = [(x + d[0], y + d[1]), (x + p[0], y + p[1]), (x - p[0], y - p[1])]
                way = [(x - d[0], y - d[1]), (x - 2 * d[0], y - 2 * d[1])]
                if not all(map(free, [(x, y), *u, *way])):
                    continue
                saved = dict(w.objects)
                w.objects.update({o: "box" for o in u})
                roomy = True
                for cx, cy in way:
                    w.x, w.y = cx + 0.5, cy + 0.5
                    roomy = roomy and th.can_spin(w)
                w.objects = saved
                if roomy:
                    out.append(((x, y), d))
    return out


def picks(house, seed, n):
    """`n` nooks, no cell twice."""
    listed, out = every_nook(house), {}
    random.Random(f"3446-nooks-{house}-{seed}").shuffle(listed)
    for c, d in listed:
        out.setdefault(c, d)
    return list(out.items())[:n]


def one(job):
    house, i, depth, way, c, d, seed = job
    th.HOUSE, wb.SEEDS = house, f"3446-{seed}-{house}"
    return {"house": house, "nook": [c, d], **wb.nook_trip(("fix", i, depth, way, (c, d)))}


if __name__ == "__main__":
    seed, n = int(sys.argv[1]), int((sys.argv[2:] or [40])[0])
    jobs = [(h, i, k, way, c, d, seed) for h in HOUSES for i, (c, d) in enumerate(picks(h, seed, n))
            for k in range(len(wb.DEPTHS_CM)) for way in WAYS]
    with ProcessPoolExecutor(4) as pool:
        rows = list(pool.map(one, jobs, chunksize=2))
    candidate.keep(f"nooks-{seed}", rows)
    for h in HOUSES:
        r = [v for v in rows if v["house"] == h and v["in_nook"]]
        print(f"{h}: {len(r)} trips in the nook, docked {sum(v['return'] == 'docked' for v in r)}, "
              f"escaped {sum((v['escapes'] or 0) > 0 for v in r)}, least gap {min((v['min_gap_cm'] for v in r), default=math.inf):.2f}")
