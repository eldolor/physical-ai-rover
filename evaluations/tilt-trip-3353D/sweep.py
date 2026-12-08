# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tilt-trip-3353D/sweep.py -- 3.353.D's T3 and T4
(`docs/plans/ros-alignment/3.353-find-gym-tuning.md`, section D, written
before this ran), on the earlier steps' own instruments unchanged:

* `stairs`: 3.315's C3 rows (`tests/tilt_sweep.py` `stair_args(n=4)`).
* `brake`: 3.276's C4 rows (`evaluations/tilt-brake-3276/brake.py` `edge()`).
* `steps`: 3.315's C1 rows (`transition_args(n=1)`).

The trip under test is set as `TiltGuard`'s default in every worker, so
the instruments run as written. The recorded runs (2026-12-08) had the
braking allowance capped at `HARD_DROP_M` (T1's design: an end tripped at
`max(trip, min(trip + allow, HARD_DROP_M))`); T3 failed at every candidate,
so the cap did not ship and a re-run on dev's guard differs from the record
where a braking allowance would have lifted a trip past 2.0 cm (none at
0.6 cm: 0.6 + 0.9 < 2.0). Writes `<trip_cm>/<rows>.json`.

    python evaluations/tilt-trip-3353D/sweep.py TRIP_CM stairs|brake|steps
"""

import json
import logging
import os
import sys
import time
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "evaluations", "tilt-brake-3276"))

from robot.tilt_guard import TiltGuard  # noqa: E402
from tests import tilt_sweep as ts  # noqa: E402
import brake  # noqa: E402

WORKERS = max(1, (os.cpu_count() or 2) - 2)


def set_trip(trip_m):
    """The trip every `TiltGuard()` built without one gets (the instruments
    build theirs so)."""
    logging.disable(logging.WARNING)
    d = list(TiltGuard.__init__.__defaults__)
    d[0] = trip_m                    # (trip_drop_m, clock, record, record_gate)
    TiltGuard.__init__.__defaults__ = tuple(d)


def brake_args():
    cuts = (("slow", 0.05), ("slow", 0.1), ("stop", 0.05), ("stop", 0.1))
    return [(b, vh, cut, g / 100, ang, s, d) for b in ts.BODIES for vh in (0.2, 0.3)
            for cut in cuts for g in range(8, 21, 2) for ang in (0, 20) for s in range(4)
            for d in (0.5, 2.0)]


def main(trip_cm: float, what: str):
    t0 = time.time()
    trip_m = trip_cm / 100.0
    fn, args = {"stairs": (ts.stair_one, ts.stair_args(n=4)),
                "brake": (brake.edge, brake_args()),
                "steps": (ts.transition_one, ts.transition_args(n=1))}[what]
    with Pool(WORKERS, initializer=set_trip, initargs=(trip_m,)) as p:
        rows = p.map(fn, args, chunksize=4)
    out = os.path.join(HERE, f"{trip_cm:.1f}")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, f"{what}.json"), "w") as fh:
        json.dump({"trip_cm": trip_cm, "rows_kind": what, "runs": len(rows),
                   "wall_s": round(time.time() - t0, 1), "rows": rows}, fh, indent=0)
    print(f"{what} at {trip_cm} cm: {len(rows)} runs, {round(time.time() - t0)} s")


if __name__ == "__main__":
    main(float(sys.argv[1]), sys.argv[2])
