# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.446.C, beside bar 15: the gap on the way INTO the nook. Simulator, in process.

    cd <tree> && python <this file> <counted nooks rows> <seed> <out.jsonl.gz>

Bar 15 asks for 0 contacts in all 1,440 trips, and `home_trip()` starts its least gap at the
let-go, so the counted rows do not hold the creep in. This drives the same creep (the same
`nook_trip()`, cut off at the let-go) and watches `truth()`'s gap after every step. It is not a
second run of the bar: no trip home is made. Written before it ran: a contact is a gap at or
under 0 on any step, the limit is 0 of 1,440, and every let-go pose must equal the counted row's
to its last recorded digit, or the check proves nothing.
"""
import gzip
import json
import math
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path.cwd()))
import nooks  # noqa: E402
from tests import wedged_bar_sweep as wb  # noqa: E402
from tests.footprint_sweep import truth  # noqa: E402

real_home_trip = wb.home_trip


class LetGo(Exception):
    pass


def creep_only(grid, arrive):
    seen = {"steps": 0, "least_cm": math.inf}

    def watched_arrive(grid, robot, server):
        step = robot.step

        def watched(dt):
            r = step(dt)
            seen["steps"] += 1
            seen["least_cm"] = min(seen["least_cm"], truth(grid)[1])
            return r
        robot.step = watched
        arrive(grid, robot, server)
        raise LetGo
    try:
        real_home_trip(grid, watched_arrive)
    except LetGo:
        pass
    return {"x": round(grid.x, 4), "y": round(grid.y, 4), "deg": round(math.degrees(grid.theta), 2), **seen}


def one(job):
    wb.home_trip = creep_only
    return nooks.one(job)


if __name__ == "__main__":
    rows_path, seed, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    jobs = [(h, i, k, way, c, d, seed) for h in nooks.HOUSES for i, (c, d) in enumerate(nooks.picks(h, seed, 80))
            for k in range(len(wb.DEPTHS_CM)) for way in nooks.WAYS]
    with ProcessPoolExecutor(4) as pool:
        got = list(pool.map(one, jobs, chunksize=4))
    with gzip.open(rows_path, "rt") as f:
        counted = [json.loads(line) for line in f]
    with gzip.open(out, "wt") as f:
        f.writelines(json.dumps(r) + "\n" for r in got)
    key = ("house", "seed", "depth", "runway", "want_cm", "x", "y", "deg", "in_nook")
    same = sum(all(a[k] == b[k] for k in key) for a, b in zip(got, counted, strict=True))
    moved = [r for r in got if r["steps"]]
    print(f"{len(got)} creeps, let-go equal to the counted row: {same}; that moved: {len(moved)}; "
          f"contacts: {sum(r['least_cm'] <= 0 for r in moved)}; least gap {min(r['least_cm'] for r in moved):.2f} cm")
