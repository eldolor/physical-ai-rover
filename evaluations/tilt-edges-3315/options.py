# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tilt-edges-3315/options.py -- 3.315.A's options weighed on
data: what a later trip costs at a real edge.

`trace.py` shows the floor-transition and cliff traces are the SAME,
sample for sample (same noise seed), until a step's wheels touch the lower
floor: the guard's front dip at a 1.5 cm step down reads exactly as at a
20 cm drop until about 0.8-0.9 cm (nominal bodies) or 1.1-1.2 cm (the stiff
one). So any rule on the IMU alone that lets a 1.5 cm step down pass cannot
trip at a real edge before that dip: its cost in falls is at least that of
a plain trip at that dip (option 1). This runs 3.247's T1 (straight edges at
0/20/40/60 deg, the corner, `threshold_edge`) and T2 (reversing) with the
trip at 0.6 (dev's, the control: it must equal `before/`), 0.8, 0.9 and
1.3 cm, the same seeds as the bar run (8), and compares falls per cell
(body, speed, kind, angle; ground truth: the centre of mass over the drop).

Writes `options.json`.

    python evaluations/tilt-edges-3315/options.py
"""

import json
import logging
import os
import sys
from collections import defaultdict
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from tests import tilt_sweep as ts  # noqa: E402

TRIPS_M = (0.006, 0.008, 0.009, 0.013)


def job(a):
    trip, args = a
    kind, body, speed, angle, seed, direction = args[:6]
    r = ts.run(kind, body, speed, angle, seed, direction, True, 1.0, None, trip)
    return trip, {k: r[k] for k in ("kind", "body", "speed", "angle", "seed", "direction", "fell")}


def _quiet():
    logging.disable(logging.WARNING)


def main():
    base = ts.edge_args(n=8) + ts.reverse_args(n=8)
    jobs = [(t, a) for t in TRIPS_M for a in base]
    with Pool(os.cpu_count() or 2, initializer=_quiet) as p:
        rows = p.map(job, jobs, chunksize=4)
    cells = defaultdict(lambda: defaultdict(int))
    for trip, r in rows:
        k = f"{r['kind']} {'fwd' if r['direction'] > 0 else 'rev'} {r['body']} v{r['speed']} a{r['angle']}"
        cells[k][f"{trip * 100:.1f}"] += r["fell"]
    out = {"trips_cm": [f"{t * 100:.1f}" for t in TRIPS_M], "cells": cells, "totals": {}}
    for t in out["trips_cm"]:
        worse = sorted(k for k, d in cells.items() if d.get(t, 0) > d.get("0.6", 0))
        out["totals"][t] = {"falls": sum(d.get(t, 0) for d in cells.values()),
                            "cells_worse_than_0.6": len(worse), "worse": worse}
    with open(os.path.join(HERE, "options.json"), "w") as fh:
        json.dump(out, fh, indent=1)
    for t, d in out["totals"].items():
        print(t, "falls", d["falls"], "cells worse than 0.6:", d["cells_worse_than_0.6"])


if __name__ == "__main__":
    main()
