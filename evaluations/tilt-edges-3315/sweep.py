# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tilt-edges-3315/sweep.py -- 3.315's own rows
(`docs/plans/ros-alignment/3.315-tilt-floor-edges.md`), on
`tests/tilt_sweep.py`:

* `c1`: floor transitions (`transition_args()`): a step up and down of
  0.3-2.0 cm, hard and soft edged, at 0/30/60 deg, forward, reversing,
  stopping on it and pivoting on it, 0.05-0.3 m/s, 3.247's four bodies.
  The verdict is the guard's trips per cell.
* `c3`: the stairwell (`stair_args()`): a 15 and a 20 cm drop met square and
  at 30 and 60 deg, front first and reversing, 0.05-0.3 m/s. A fall is the
  centre of mass over the drop (ground truth); the margin is the centre of
  mass's distance to the drop at the trip.

Writes `<label>/c1.json` or `<label>/c3.json` (summary and rows).

    python evaluations/tilt-edges-3315/sweep.py LABEL c1|c3 [--quick]
"""

import json
import logging
import os
import sys
import time
from collections import defaultdict
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from tests import tilt_sweep as ts  # noqa: E402


def _quiet():
    logging.disable(logging.WARNING)


def _pool(fn, args):
    with Pool(max(1, (os.cpu_count() or 2)), initializer=_quiet) as p:
        return p.map(fn, args, chunksize=2)


def c1_summary(rows):
    """Trips per cell (height, up/down, edge, angle, maneuver, speed,
    body), and the totals by height."""
    cells = defaultdict(lambda: {"runs": 0, "tripped": 0})
    by_h = defaultdict(lambda: {"runs": 0, "tripped": 0})
    for r in rows:
        k = (f"{r['height_cm']}cm {'up' if r['up'] else 'down'} "
             f"{'soft' if r['soft'] else 'hard'} a{r['angle']} {r['maneuver']} "
             f"v{r['speed']} {r['body']}")
        for d in (cells[k], by_h[f"{r['height_cm']}cm {'up' if r['up'] else 'down'}"]):
            d["runs"] += 1
            d["tripped"] += r["trips"] > 0
    le15 = [r for r in rows if r["height_cm"] <= 1.5]
    by_m = defaultdict(lambda: {"runs": 0, "tripped": 0})
    for r in le15:
        d = by_m[f"{'up' if r['up'] else 'down'} {r['maneuver']}"]
        d["runs"] += 1
        d["tripped"] += r["trips"] > 0
    return {"runs": len(rows), "trips_le_1.5cm": sum(r["trips"] > 0 for r in le15),
            "runs_le_1.5cm": len(le15),
            "trips_2.0cm": sum(r["trips"] > 0 for r in rows if r["height_cm"] == 2.0),
            "by_height": dict(by_h), "le_1.5cm_by_maneuver": dict(by_m),
            "cells_2.0cm_tripped": {k: v for k, v in cells.items()
                                    if k.startswith("2.0cm") and v["tripped"]},
            "cells_le_1.5cm_tripped": {k: v for k, v in cells.items()
                                       if not k.startswith("2.0cm") and v["tripped"]}}


def c3_summary(rows):
    """Per cell (depth, body, speed, angle, direction): runs, falls, and the
    trip's margin (cm of the centre of mass from the drop) min and mean."""
    cells = defaultdict(lambda: {"runs": 0, "falls": 0, "caught": 0, "margins": []})
    for r in rows:
        k = f"d{r['depth_cm']} {r['body']} v{r['speed']} a{r['angle']} {'fwd' if r['direction'] > 0 else 'rev'}"
        d = cells[k]
        d["runs"] += 1
        d["falls"] += r["fell"]
        d["caught"] += (not r["fell"]) and r["tripped"]
        if r["tripped"] and r["tripped_gap_cm"] is not None:
            d["margins"].append(r["tripped_gap_cm"])
    for d in cells.values():
        m = d.pop("margins")
        d["margin_cm_min"] = min(m) if m else None
        d["margin_cm_mean"] = round(sum(m) / len(m), 1) if m else None
    return {"runs": len(rows), "falls": sum(r["fell"] for r in rows),
            "cells_all_caught": sorted(k for k, d in cells.items() if d["caught"] == d["runs"]),
            "cells": dict(cells)}


def _tag_b(r):
    return f"{r['extra'][1] * 100:.1f}cm g{r['extra'][2] * 100:.0f}"


def _tag_d(r):
    return f"{r['extra'][1] * 100:.1f}cm"


def _tag_ce(r):
    return f"{r['height_cm']}cm"


def stress_summary(rows, tag):
    """(b)-(e): per cell (the row's tag, body, speed, angle, direction):
    runs, falls, runs a hub went over a drop, and of those the runs the
    guard tripped in. The rows keep the seed for the run-by-run comparison
    with dev (`compare.py`)."""
    cells = defaultdict(lambda: {"runs": 0, "falls": 0, "hub_over": 0, "tripped_hub_over": 0,
                                 "tripped": 0})
    for r in rows:
        k = (f"{tag(r)} {r['body']} v{r['speed']} a{r['angle']} "
             f"{'fwd' if r['direction'] > 0 else 'rev'}")
        d = cells[k]
        d["runs"] += 1
        d["falls"] += r["fell"]
        d["tripped"] += r["trips"] > 0
        if r["hub_over"]:
            d["hub_over"] += 1
            d["tripped_hub_over"] += r["trips"] > 0
    return {"runs": len(rows), "falls": sum(r["fell"] for r in rows),
            "tripped": sum(r["trips"] > 0 for r in rows), "cells": dict(cells)}


def main(label, what, quick=False):
    t0 = time.time()
    out = os.path.join(HERE, label)
    os.makedirs(out, exist_ok=True)
    from robot.tilt_guard import TRIP_DROP_M
    if what == "c1":
        rows = _pool(ts.transition_one, ts.transition_args(n=1 if quick else 2))
        summ = c1_summary(rows)
    elif what == "c3":
        rows = _pool(ts.stair_one, ts.stair_args(n=2 if quick else 4))
        summ = c3_summary(rows)
    elif what == "c1a":
        rows = _pool(ts.transition_one, [a for a in ts.transition_args(n=4) if a[1]])
        summ = c1_summary(rows)
    elif what == "b":
        rows = _pool(ts.stress_one, ts.step_drop_args(n=2 if quick else 4))
        summ = stress_summary(rows, _tag_b)
    elif what == "d":
        rows = _pool(ts.stress_one, ts.side_lip_args(n=2 if quick else 4))
        summ = stress_summary(rows, _tag_d)
    elif what in ("c", "e"):
        scen = "pivot" if what == "c" else "back"
        rows = _pool(ts.climb_then_one, ts.climb_then_args(scen, n=2 if quick else 4))
        summ = stress_summary(rows, _tag_ce)
    else:
        sys.exit(f"unknown sweep {what!r}: c1, c1a, c3, b, c, d or e")
    summ.update({"label": label, "quick": quick, "trip_drop_cm": TRIP_DROP_M * 100,
                 "wall_s": round(time.time() - t0, 1)})
    with open(os.path.join(out, f"{what}.json"), "w") as fh:
        json.dump({"summary": summ, "rows": rows}, fh, indent=1)
    print(json.dumps({k: v for k, v in summ.items() if not k.startswith("cells")}, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], "--quick" in sys.argv)
