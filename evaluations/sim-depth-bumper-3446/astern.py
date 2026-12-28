"""3.446.B bar 4: reverse runs must not move. `fs.run()` astern from truth.py's starts.

    python evaluations/sim-depth-bumper-3446/astern.py <stop_cm> [seed] [starts]
"""
import logging
import math
import sys
from concurrent.futures import ProcessPoolExecutor

import candidate

logging.disable(logging.CRITICAL)
from robot import safety as S  # noqa: E402
from tests import footprint_sweep as fs  # noqa: E402

HOUSES = ("starter_house", "scaled_house", "home_first_floor", "complex_house")
stop, seed, n = float(sys.argv[1]), int((sys.argv[2:] or [5])[0]), int((sys.argv[3:] or [12])[0])
real = S.SafetyController
fs.SafetyController = lambda r, _c: real(r, stop)


def one(job):
    return {k: v for k, v in fs.run(*job, direction=-1).items() if v != math.inf}


if __name__ == "__main__":
    jobs = [(h, x, y, k * 15) for h in HOUSES for x, y in fs.starts(h, n, seed) for k in range(24)]
    with ProcessPoolExecutor(4) as pool:
        rows = list(pool.map(one, jobs, chunksize=16))
    candidate.keep(f"astern-{stop:g}cm-{seed}", rows)
    print(f"astern, stop {stop:g} cm: {len(rows)} runs, least G {min(r['min_G'] for r in rows):.2f}")
