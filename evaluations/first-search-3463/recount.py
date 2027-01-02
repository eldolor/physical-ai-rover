# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.463.C: two counts from B's committed rows (SIMULATOR, in process), with no
import from `why.py` or from the harness, so that neither checks itself.

    python evaluations/first-search-3463/recount.py

1. B's "0 of 216": at each failure charged at the frontier on the way to the
   target, is there a way to its goal with a free cell on every side, from
   where the robot stood? And how many cells of the best way have none.
2. The harness's rate of far holds, which the recorded live runs are read
   against: a frontier or view goal the veto held, the robot over FAR_M from
   it, charged to the place.
"""
import gzip
import heapq
import json
import math
import os
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
CELL_M, FAR_M, RADIUS_M, LIMIT = 0.3, 0.75, 0.6, 3
FIXED, SCATTER = "complex_house_hazards", 8       # the houses as 3.460's `finds.py` builds them
ROWS = HERE / "why-rows.jsonl.gz"


def judged():
    with gzip.open(ROWS, "rt") as f:
        return [r for r in map(json.loads, f) if r["set"] == "judged"]


def gave_up_off_the_map(r):
    grid = r["map"].split("/")
    return (not any(f[5] for f in r["frames"]) and r["outcome"] != "out_of_budget"
            and all(grid[j][i] == "?" for i, j in r["things"]) and bool(r["way_on"]["goal"]))


def stood(r, t):
    """Where the robot was at `t`: its last frame by then."""
    return [f for f in r["frames"] if f[0] <= t + 1e-6][-1][1:3]


def cell(at):
    return tuple(math.floor(v / CELL_M + 1e-6) for v in at)


def solid(r):
    from sim.grid_world import CELL_WALL
    from sim.maps import build_world
    for v in [v for v in os.environ if v.startswith("SIM_")]:
        del os.environ[v]
    os.environ["SIM_LOW_SCATTER"] = "" if r["house"] == FIXED else f"{SCATTER}:{r['seed'] * 100 + r['k']}"
    try:
        g = build_world(r["house"])
    finally:
        del os.environ["SIM_LOW_SCATTER"]
    h, w = len(g.layout), len(g.layout[0])
    return set(g.objects) | {(i, j) for i in range(-1, w + 1) for j in range(-1, h + 1)
                             if not (0 <= i < w and 0 <= j < h) or g._cell(i, j) == CELL_WALL}


def tight(c, full):
    return any((c[0] + i, c[1] + j) in full for i in (-1, 0, 1) for j in (-1, 0, 1))


def best_way(full, a, b):
    """(the places on it of its tight cells, its length) of the way with the
    fewest tight cells, its two ends not counted; None with no way at all."""
    if b in full:
        return None
    cost, before, heap = {a: 0}, {a: None}, [(0, 0, a)]
    while heap:
        n, steps, c = heapq.heappop(heap)
        if c == b:
            way = []
            while c is not None:
                way.append(c)
                c = before[c]
            return [i for i, q in enumerate(way) if 0 < i < len(way) - 1 and tight(q, full)], len(way)
        if n > cost[c]:
            continue
        for m in ((c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)):
            k = n + (m != b and tight(m, full))
            if m not in full and k < cost.get(m, math.inf):
                cost[m], before[m] = k, c
                heapq.heappush(heap, (k, steps + 1, m))
    return None


def room(rows):
    ways, beside = [], 0
    for r in rows:
        full, goal = solid(r), r["way_on"]["goal"]
        for c in r["charges"]:
            if math.dist(c[2], goal) <= RADIUS_M:
                at = cell(stood(r, c[0]))
                beside += tight(at, full)
                ways.append(best_way(full, at, cell(goal)))
    some = [w for w in ways if w]
    return {"finds": len(rows), "failures": len(ways), "a_path": len(some), "with_room": sum(not w[0] for w in some),
            "robot_beside_something": beside,
            "with_room_but_for_n_cells_at_each_end": {
                n: sum(all(i <= n or i >= w[1] - 1 - n for i in w[0]) for w in some) for n in (1, 2, 3)},
            "middle_tight_cells": statistics.median(len(w[0]) for w in some),
            "middle_length_cells": statistics.median(w[1] for w in some)}


def far_holds(rows):
    """Far holds, and places lost to nothing but far holds, an hour of mission."""
    holds = lost = 0
    for r in rows:
        far = [c[5] in ("frontier", "view") and "held" in str(c[7]) and math.dist(stood(r, c[0]), c[1]) > FAR_M
               for c in r["charges"]]
        holds += sum(far)
        for x, y, n in r["book"]:
            at_it = [f for f, c in zip(far, r["charges"]) if math.dist(c[2], (x, y)) < 0.05]
            lost += n >= LIMIT and bool(at_it) and all(at_it)
    hours = sum(r["s"] for r in rows) / 3600
    return {"finds": len(rows), "hours": round(hours, 1), "far_holds": holds, "an_hour": round(holds / hours),
            "places_lost": lost, "lost_an_hour": round(lost / hours)}


def main():
    rows = judged()
    print(json.dumps(room([r for r in rows if gave_up_off_the_map(r)])))
    for house in (None, *sorted({r["house"] for r in rows})):
        print(house or "all", json.dumps(far_holds([r for r in rows if house in (None, r["house"])])))


if __name__ == "__main__":
    main()
