# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.463.C: where in its 30 cm cell did the robot stand when the veto held it?
Reads B's stored rows (SIMULATOR, in process), runs nothing.

    python evaluations/first-search-3463/corners.py

The harness's follower steers for the cell two ahead, so at a bend it drives
across the corner of a cell (`tests/drop_sweep.py`, `get_goal`). If that is what
holds it, holds are near a cell's corner. At a corner: within a quarter of a cell
of a grid line on both axes. One spot a find is counted once, because a stuck
robot is charged again and again at the same place. The frames beside it leave out
those within 5 cm of a held spot, or a stuck robot would be its own comparison.
"""
import gzip
import json
import math
from bisect import bisect_right
from pathlib import Path

CELL_M, NEAR = 0.3, 0.25


def at_corner(x_m, y_m):
    return all(abs(v / CELL_M - round(v / CELL_M)) <= NEAR for v in (x_m, y_m))


def spots(row):
    """The frame poses [x, y, heading] that a charged 3 s hold was last seen at, one a place."""
    times, out = [f[0] for f in row["frames"]], []
    for c in row["charges"]:
        if not str(c[7]).startswith("held 3 s, vetoed"):
            continue
        k = bisect_right(times, c[0]) - 1
        if k >= 0 and c[0] - times[k] <= 1.5:               # the hold lasts 3 s, so it stood here
            p = row["frames"][k][1:4]
            if all(math.dist(p[:2], q[:2]) > 0.05 for q in out):
                out.append(p)
    return out


def main():
    here = Path(__file__).resolve().parent
    rows = [json.loads(line) for line in gzip.open(here / "why-rows.jsonl.gz", "rt")]
    rows = [r for r in rows if r["set"] == "judged"]           # the 116
    out = {}
    for house in sorted({r["house"] for r in rows}):
        mine, moving = [], []
        for r in (r for r in rows if r["house"] == house):
            held = spots(r)
            mine += held
            moving += [f[1:3] for f in r["frames"] if all(math.dist(f[1:3], p[:2]) > 0.05 for p in held)]
        out[house] = {"spots": len(mine), "at_a_corner": sum(at_corner(*p[:2]) for p in mine),
                      "frames": len(moving), "frames_at_a_corner": sum(at_corner(*p) for p in moving)}
    return out


if __name__ == "__main__":
    for name, v in main().items():
        print(name, v, f"{v['at_a_corner'] / v['spots']:.0%} of spots, {v['frames_at_a_corner'] / v['frames']:.0%} of the other frames")
