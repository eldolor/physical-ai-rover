"""3.446.A design probe: standing forward commands to rest, judged on ground truth
(`tests/footprint_sweep.py`). Simulator, in process, no noise.

    PICAR_3446=<parts> python evaluations/sim-depth-bumper-3446/truth.py <stop_cm> [seed] [starts] [speed_m_s] [lag]

Each run goes to rest or 12 s, not footprint_sweep's 3 s, so the last T is where the
stop line put the robot. `lag`: the vet reads what is that many 50 ms
periods old, aged as the split simulator's is (3.36). Prints contacts, the least T after a move, and the last T of
the runs that stopped on a clamp.
"""
import logging
import math
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

import candidate  # noqa: F401

logging.disable(logging.CRITICAL)
from robot import safety as S  # noqa: E402
from tests import footprint_sweep as fs  # noqa: E402

HOUSES = ("starter_house", "scaled_house", "home_first_floor", "complex_house")
stop, seed, n, speed = (float(sys.argv[1]), int((sys.argv[2:] or [5])[0]),
                        int((sys.argv[3:] or [12])[0]), float((sys.argv[4:] or [0.1])[0]))
real = S.SafetyController
LAG = int((sys.argv[5:] or [0])[0])
last = {}


class Noting(real):
    def vet_wheel_velocity(self, *a, **k):
        out = super().vet_wheel_velocity(*a, **k)
        if out[2]:
            last["why"] = out[2]
        return out


fs.SafetyController = lambda r, _c: Noting(r, stop)
fs.RUN_S = 12.0 if speed <= 0.1 else 4.0


def one(job):
    last.clear()
    r = fs.run(*job, speed_m_s=speed, lag=LAG)
    w = fs.build_world(job[0])
    a = math.radians(job[3])
    w.x, w.y, w.theta = (job[1] + math.cos(a) * r["travel"] / 30, job[2] + math.sin(a) * r["travel"] / 30, a)
    r["last_T"] = fs.truth(w)[0]
    why = last.get("why", "")
    r["why"] = why[why.rfind("(") + 1:].rstrip(")") if why else ""
    return r


if __name__ == "__main__":
    jobs = [(h, x, y, k * 15) for h in HOUSES for x, y in fs.starts(h, n, seed) for k in range(24)]
    with ProcessPoolExecutor(4) as pool:
        rs = list(pool.map(one, jobs, chunksize=16))
    candidate.keep(f"truth-{stop:g}cm-{speed:g}ms-lag{LAG}-{seed}",
                   [{"job": j, **{k: v for k, v in r.items() if v != math.inf}} for j, r in zip(jobs, rs)])
    moved = [r for r in rs if r["T_after_move"] < 1e9]
    held = sorted(r["last_T"] for r in moved if r["why"])
    touch = [r for r in rs if r["min_G"] < min(r["G0"], fs.G_BAR_CM) - 1e-6]
    print(f"parts {candidate.PARTS or 'none'}; stop {stop:g} cm, {speed:g} m/s, lag {LAG}, seed {seed}, {len(rs)} runs, "
          f"{len(moved)} moved, contacts {len(touch)}, least T after a move "
          f"{min(r['T_after_move'] for r in moved):.2f}, least G {min(r['min_G'] for r in moved):.2f}, "
          f"mean travel {sum(r['travel'] for r in rs) / len(rs):.3f}")
    print(f"   clamped and moved {len(held)}: last T min {held[0]:.2f} median {held[len(held) // 2]:.2f} "
          f"p90 {held[int(.9 * len(held))]:.2f} max {held[-1]:.2f}; by {dict(Counter(r['why'] for r in moved))}")
