# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tilt-3247/trade.py -- 3.247.A's probe, run during the build
(before the bar run): falls on edges and false stops on bumps against the
trip level, 3 seeds, at 0.05-0.2 m/s (edges) and 0.1-0.3 m/s (bumps).
Its printed table, from the build's run (with the climb exemption, since
dropped, on and off), is `trade-probe.txt`. Per cell: e<falls>/<runs> on
straight edges (0 and 40 deg), t<falls> of 3 on `threshold_edge`, c<falls>
of 3 on the corner; FS: false stops of 4 per bump and speed.

    python evaluations/tilt-3247/trade.py
"""

import json
import logging
import os
import sys
from collections import defaultdict
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from tests.tilt_sweep import run  # noqa: E402

TRIPS = (0.004, 0.006, 0.008, 0.010, 0.012, 0.016)
BODIES = ("nominal", "com_back", "com_fwd", "stiff")


def job(a):
    kind, body, v, ang, seed, trip, bump = a
    r = run(kind, body, v, ang, seed, 1, True, 1.2 if kind == "flat" else 1.0, bump, trip)
    return (kind, body, v, ang, trip, bump, r["fell"], r["trips"] > 0)


def main():
    args = []
    for trip in TRIPS:
        for body in BODIES:
            for v in (0.05, 0.1, 0.2):
                for kind, ang in (("edge", 0), ("edge", 40), ("corner", 0), ("threshold_edge", 0)):
                    for seed in range(3):
                        args.append((kind, body, v, ang, seed, trip, None))
            for v in (0.1, 0.3):
                for bump in ("threshold", "doormat", "cable"):
                    for ang in (0, 30):
                        for seed in range(2):
                            args.append(("flat", body, v, ang, seed, trip, bump))
    with Pool(os.cpu_count() or 2, initializer=lambda: logging.disable(logging.WARNING)) as p:
        rows = p.map(job, args, chunksize=4)
    json.dump(rows, open(os.path.join(HERE, "trade.json"), "w"))
    for trip in TRIPS:
        line = [f"trip {trip * 100:.1f}cm"]
        for body in BODIES:
            for v in (0.05, 0.1, 0.2):
                sel = [r for r in rows if r[1] == body and r[2] == v and r[4] == trip]
                e = [r for r in sel if r[0] == "edge"]
                t = [r for r in sel if r[0] == "threshold_edge"]
                c = [r for r in sel if r[0] == "corner"]
                line.append(f"{body[:5]}{v}:e{sum(r[6] for r in e)}/{len(e)},"
                            f"t{sum(r[6] for r in t)},c{sum(r[6] for r in c)}")
        by = defaultdict(lambda: [0, 0])
        for r in rows:
            if r[0] == "flat" and r[4] == trip:
                by[(r[5], r[2])][0] += r[7]
                by[(r[5], r[2])][1] += 1
        line.append(" FS " + " ".join(f"{k[0][:4]}{k[1]}:{a}/{b}" for k, (a, b) in sorted(by.items())))
        print(" ".join(line))


if __name__ == "__main__":
    main()
