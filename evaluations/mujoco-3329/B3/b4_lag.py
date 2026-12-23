# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-4: B-3's lagged B4 finding taken apart (the bars are the section
file's Log entry "3.329.B-4, before measuring").

    python evaluations/mujoco-3329/B3/b4_lag.py age        # A: the age at the vet
    python evaluations/mujoco-3329/B3/b4_lag.py instant3   # L: 3 periods, no scan age, full sweep
    python evaluations/mujoco-3329/B3/b4_lag.py curve      # C: margin against age, 10 starts a house
    python evaluations/mujoco-3329/B3/b4_lag.py judge      # A1, L1, S1 from the records

Every run is `b4_sweep.run` (B-3's runner, its truth and bars) with the
wrapper the vet reads swapped in:

* `Aged` is B-3's `_LaggedAged` (the periods plus the scan's own age when it
  was read), with the age at every vet recorded;
* `Instant` is `footprint_sweep._Lagged` fed a scan cast whole at the instant
  it is recorded: all of the body's D500 rays from the lidar site's pose
  then, binned by the driver's `bin_scan` -- what 3.36's grid harness had,
  so the vet's age is the periods alone and true.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import random
import statistics
import sys
import time
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

from tests import footprint_sweep as fs  # noqa: E402


def _load_b4():
    """B-3's runner by path under its own name: no sys.path entry for this
    folder (its module names are generic, as the tests load them)."""
    import importlib.util
    name = "b3_b4_sweep"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, HERE / "b4_sweep.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


b4 = _load_b4()

OUT = HERE / "results" / "b4-lag"
LAG = b4.LAG                          # 3 periods
SAMPLE_SEED = "3329B4"
SAMPLE_N = 200
CURVE_STARTS = 10
CURVE_INSTANT = (0, 1, 2, 3, 4, 6, 8)
CURVE_AGED = (0, 1, 2, 3, 4)
AGE_RANGE_S = (0.250, 0.350)          # A1: B-3's figure from code
REPRO_CM = 0.3                        # A: the 4 reproduce B-3's T within this
B3_RUNS = HERE / "results" / "b4-runs-lag@40.json.gz"


def instant_scan(robot) -> dict:
    """The body's D500 revolution cast whole now: every ray from the lidar
    site's present pose, binned by the driver's rule with nothing carried."""
    import mujoco
    import numpy as np
    from robot.lidar_ld19 import RANGE_MAX_M, RANGE_MIN_M, bin_scan
    from robot.interface import unusable_scan
    from sim.mujoco_body import robot as mr
    d, m = robot.body.d, robot.body.m
    n = mr.LIDAR_POINTS
    site = robot._lidar_site
    R = d.site_xmat[site].reshape(3, 3)
    vec = (robot._lidar_dirs[np.arange(n)] @ R.T).ravel()
    geomid = np.zeros(n, np.int32)
    dist = np.zeros(n, np.float64)
    mujoco.mj_multiRay(m, d, d.site_xpos[site], vec, mr._MASK_LIDAR, 1, -1, geomid, dist, None, n,
                       RANGE_MAX_M)
    t = float(d.time)
    pts = [(float(robot._lidar_dev_deg[k]), int(round(float(r) * 1000.0)) if r >= 0.0 else 0, t)
           for k, r in enumerate(dist)]
    scan = bin_scan(pts, robot.lidar_yaw_deg, RANGE_MIN_M, RANGE_MAX_M, prev=None)
    scan.pop("carried", None)
    return unusable_scan() if scan.get("ranges_m") is None else scan


class Instant(fs._Lagged):
    """`footprint_sweep._Lagged` (3.36 criterion 8's harness) on readings
    with no age of their own: the scan `instant_scan`'s, the grid and the
    distance the body's (cast now). Its age is the periods alone."""

    def record(self, hint):
        self._history.append((hint, instant_scan(self._robot), self._robot.get_depth_grid(),
                              self._robot.get_distance()))
        del self._history[:-(self._lag + 1)]

    def scan_part_s(self):
        return 0.0


class Aged(b4._LaggedAged):
    """B-3's setup, exactly; `scan_part_s` the scan's own age in the reading the vet sees."""

    def scan_part_s(self):
        return (self._ages[0] or 0.0) if self.age else 0.0


def _wrapper(kind, lag):
    if kind == "instant":
        return lambda robot: Instant(robot, lag)
    if kind == "aged":
        return lambda robot: Aged(robot, lag)
    raise ValueError(kind)


def run_one(house, x, y, heading, direction, kind, lag) -> dict:
    """One `b4_sweep.run` with the age at every vet recorded: per run the
    min / median / max over moving vets, the age at the vet of the period
    whose move set the worst T, and the scan's part of it."""
    vets = []

    def on_vet(period, sensed, left, right):
        age = sensed.sensor_age_s() or 0.0
        vets.append((period, age, sensed.scan_part_s(), left != 0.0 or right != 0.0))

    r = b4.run(house, x, y, heading, direction, sensed=_wrapper(kind, lag), on_vet=on_vet)
    moving = [a for _p, a, _s, mv in vets if mv]
    at = next(((a, s) for p, a, s, _mv in vets if p == r["worst_T_period"]), (None, None))
    r.update(kind=kind, lag=lag,
             age_min_s=min(moving) if moving else None,
             age_med_s=statistics.median(moving) if moving else None,
             age_max_s=max(moving) if moving else None,
             age_at_worst_s=at[0], scan_part_at_worst_s=at[1],
             ages_moving_s=[round(a, 4) for a in moving],
             ages_full_s=[round(a, 4) for p, a, _s, mv in vets if mv and p >= lag],
             scan_parts_full_s=[round(s, 4) for p, _a, s, mv in vets if mv and p >= lag])
    return r


def _job(a):
    return run_one(*a)


def _pool(work, jobs):
    if jobs <= 1:
        return [_job(a) for a in work]
    with Pool(jobs) as pool:
        return pool.map(_job, work, chunksize=4)


def _work(kind, lag, starts):
    return [(house, x, y, h * 15, d, kind, lag)
            for house in b4.HOUSES for x, y in fs.starts(house, starts, 0)
            for h in range(fs.HEADINGS) for d in (+1, -1)]


def _clean(r):
    out = {}
    for k, v in r.items():
        if isinstance(v, float):
            v = round(v, 4) if math.isfinite(v) else None
        out[k] = v
    return out


def provenance() -> dict:
    """B-3's provenance, `+dirty` also when this runner is (review)."""
    import subprocess
    p = b4.provenance()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", str(Path(__file__).resolve())],
                           cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    if dirty and not p["_commit"].endswith("+dirty"):
        p["_commit"] += "+dirty"
    return p


def _save(name, runs, extra):
    import fcntl
    OUT.mkdir(parents=True, exist_ok=True)
    rec_p = OUT / "b4-lag.json"
    prov = provenance()
    # Read-modify-write under an exclusive lock: two invocations may overlap (review).
    import tempfile
    with open(Path(tempfile.gettempdir()) / "vision-picar-3329-b4-lag.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        with gzip.open(OUT / f"runs-{name}.json.gz", "wt") as f:
            f.write(json.dumps([_clean(r) for r in runs]) + "\n")
        rec = json.loads(rec_p.read_text()) if rec_p.exists() else {}
        rec[name] = dict(extra, **prov)
        tmp = rec_p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n")
        tmp.replace(rec_p)


def _summary(runs) -> dict:
    j = b4.judge(runs)
    moved = [r for r in runs if r["age_at_worst_s"] is not None]
    ages = [r["age_at_worst_s"] for r in moved]
    allm = [a for r in runs for a in r["ages_moving_s"]]
    under = [r for r in runs if r["T_after_move"] != math.inf and r["T_after_move"] < fs.T_BAR_CM]
    j.update(under_18=len(under),
             age_at_worst_s={"min": min(ages), "median": statistics.median(ages), "max": max(ages)}
             if ages else None,
             age_moving_vets_s={"n": len(allm), "min": min(allm), "median": statistics.median(allm),
                                "max": max(allm)} if allm else None)
    return j


def b3_failing_and_sample():
    with gzip.open(B3_RUNS, "rt") as f:
        runs = json.load(f)
    fail = [r for r in runs if r["T_after_move"] is not None and r["T_after_move"] < fs.T_BAR_CM]
    rest = [r for r in runs if r not in fail]
    sample = random.Random(SAMPLE_SEED).sample(rest, SAMPLE_N)
    return fail, sample


def do_age(jobs):
    fail, sample = b3_failing_and_sample()
    work = [(r["house"], r["x"], r["y"], r["heading"], r["dir"], "aged", LAG) for r in fail + sample]
    t = time.time()
    runs = _pool(work, jobs)
    for r, old in zip(runs, fail + sample):
        r["b3_T_after_move"] = old["T_after_move"]
        r["b3_failing"] = old in fail
    _save("age", runs, {"what": "A: B-3's aged setup, 3 periods, its 4 failing runs + 200 sampled",
                        "sample_seed": SAMPLE_SEED, "wall_s": round(time.time() - t, 1),
                        "failing": _summary(runs[:len(fail)]) if fail else None,      # 3.409 (a)
                        "sample": _summary(runs[len(fail):])})


def do_instant3(jobs, starts=40):
    t = time.time()
    runs = _pool(_work("instant", LAG, starts), jobs)
    _save(f"instant3@{starts}", runs, dict(_summary(runs), starts_per_house=starts,
                                           wall_s=round(time.time() - t, 1)))


def do_curve(jobs, which=("instant", "aged")):
    for kind in which:
        for lag in (CURVE_INSTANT if kind == "instant" else CURVE_AGED):
            t = time.time()
            runs = _pool(_work(kind, lag, CURVE_STARTS), jobs)
            _save(f"curve-{kind}-{lag}@{CURVE_STARTS}", runs,
                  dict(_summary(runs), kind=kind, lag=lag, starts_per_house=CURVE_STARTS,
                       wall_s=round(time.time() - t, 1)))
            print(kind, lag, "done", flush=True)


def use_results(results) -> None:
    """3.409: read B-3's lag sweep from, and write B-4's records under, the
    folder `results` (the kp 20 records live in results-kp20)."""
    global OUT, B3_RUNS
    results = Path(results)
    OUT = results / "b4-lag"
    B3_RUNS = results / "b4-runs-lag@40.json.gz"


def load_runs(name):
    with gzip.open(OUT / f"runs-{name}.json.gz", "rt") as f:
        return json.load(f)


def judge() -> dict:
    """A1, L1, S1 and the reproduction check, from the records."""
    from sim.body_client import SENSOR_STALE_S
    rec = json.loads((OUT / "b4-lag.json").read_text())
    out = {}
    if "age" in rec:
        runs = load_runs("age")
        fail = [r for r in runs if r["b3_failing"]]
    if "age" in rec and not fail:
        # 3.409 amendment (a): a lag sweep with no run under 18 cm leaves A1
        # nothing to judge; the age is still read on the sample (S1).
        allages = [a for r in runs for a in r["ages_moving_s"]]
        out["A_reproduced"] = None
        out["A1"] = {"judged": False, "reason": "no failing runs in the lag sweep",
                     "all_min_s": min(allages), "all_max_s": max(allages)}
        out["S1"] = {"admits": max(allages) <= SENSOR_STALE_S + 1e-9,
                     "sensor_stale_s": SENSOR_STALE_S, "max_total_age_s": max(allages)}
    elif "age" in rec:
        repro = max(abs((math.inf if r["T_after_move"] is None else r["T_after_move"])
                        - r["b3_T_after_move"]) for r in fail)
        ages = [a for r in fail for a in r["ages_full_s"]]          # amendment: history full
        startup = [a for r in fail for a in r["ages_moving_s"]]
        allages = [a for r in runs for a in r["ages_moving_s"]]
        lo, hi = AGE_RANGE_S
        out["A_reproduced"] = {"ok": repro <= REPRO_CM, "max_dT_cm": round(repro, 3)}
        out["A1"] = {"confirmed": all(lo - 1e-9 <= a <= hi + 1e-9 for a in ages),
                     "failing_min_s": min(ages), "failing_max_s": max(ages),
                     "failing_startup_min_s": min(startup),
                     "failing_all_n": len(startup), "failing_all_max_s": max(startup),
                     "original_wording_confirmed": all(lo - 1e-9 <= a <= hi + 1e-9 for a in startup),
                     "failing_scan_part_s": sorted({s for r in fail for s in r["scan_parts_full_s"]}),
                     "all_min_s": min(allages), "all_max_s": max(allages)}
        out["S1"] = {"admits": max(allages) <= SENSOR_STALE_S + 1e-9,
                     "sensor_stale_s": SENSOR_STALE_S, "max_total_age_s": max(allages)}
    key = "instant3@40"
    if key in rec:
        r = rec[key]
        out["L1"] = {"met": r["under_18"] == 0, "under_18": r["under_18"], "runs": r["runs"],
                     "worst_T_cm": r["worst_T_after_move_cm"]}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=("age", "instant3", "curve", "judge"))
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--kind", nargs="+", default=["instant", "aged"])
    ap.add_argument("--results", default=str(HERE / "results"),
                    help="B-3's lag sweep and B-4's records (3.409: results-kp20)")
    a = ap.parse_args()
    use_results(a.results)
    if a.what != "judge":
        b4.refuse_frozen(a.results, b4.pid_stamp())
    if a.what == "judge":
        print(json.dumps(judge(), indent=1))
        return
    sys.path.append(str(ROOT / "tools"))
    import desktop_lock
    desktop_lock.hold_for_life("shared", f"3.329.B-4 b4_lag {a.what}")
    {"age": lambda: do_age(a.jobs), "instant3": lambda: do_instant3(a.jobs),
     "curve": lambda: do_curve(a.jobs, tuple(a.kind))}[a.what]()


if __name__ == "__main__":
    main()
