# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.355: the MuJoCo body's pivot structures, fitted to 3.352's hardwood runs.

    python evaluations/mujoco-3329/fit/pivot_structure.py [--out DIR] [--workers N]

On the desktop it is a heavy job: run it under the shared lock (CLAUDE.md
3c), `python tools/desktop_lock.py shared --why 3.355-fit -- python
evaluations/mujoco-3329/fit/pivot_structure.py`; it steps aside between
rounds. It uses every core unless `--workers` says otherwise.

The bars, structures, bounds and order are the section file's
(docs/plans/ros-alignment/3.355-rover-pivot-structure.md), written before
this ran. The commands, the Rover's values, the rest rule and E1's bounds are
3.354's (`fit.py`, imported, unchanged). Per structure (S1 the middle axle's
load share, S2 the crowned tyre, S3 lateral tyre compliance; then all three
together only if none alone meets the target):

1. a joint grid over the structure's parameter and friction in [0.40, 1.20]
   on the two qualifying pivots, at the current latency;
2. the route latency on D1 HW 0.40 at that point; 1 and 2 alternate until
   both repeat (at most 5 rounds);
3. every condition measured at the best point, judged on T1-T3.

Writes pivot_structure.json.
"""

from __future__ import annotations

import argparse
import importlib.util
import itertools
import json
import multiprocessing
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load_fit_3354():
    """3.354's harness (the commands, the Rover, E1), loaded by path under its
    own name: no `sys.path` entry and no bare `fit` module left behind. It is
    registered in sys.modules so the fork pool's workers resolve it."""
    name = "fit_3354_harness"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, HERE / "fit.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


F = _load_fit_3354()

from sim.mujoco_body.params import load_fit, load_params  # noqa: E402

FRICTION = (0.40, 1.20, 0.02)
SHARE = (0.20, 0.60, 0.02)
STIFFNESS = (1000.0, 1630.0, 2660.0, 4330.0, 7070.0, 11500.0, 18800.0, 30600.0, 50000.0)
COMBO_FRICTION = (0.40, 1.20, 0.04)
COMBO_SHARE = (0.20, 0.60, 0.04)
FRICTION_FLOOR = 0.40
MAX_ROUNDS = 5
V2_NAME = "hardwood_fit_v2"
KEEP_ROWS = 25
_WORKERS = [max(1, os.cpu_count() or 1)]


def workers() -> int:
    return _WORKERS[0]


def _step_aside() -> None:
    """Between rounds, yield to an exclusive desktop job (CLAUDE.md 3c); a
    no-op where the lock tool is absent or no lock is held."""
    try:
        sys.path.insert(0, str(F.ROOT / "tools"))
        import desktop_lock
        desktop_lock.step_aside()
    except Exception:          # noqa: BLE001 -- the lock is the desktop's, optional here
        pass
    finally:
        if sys.path and sys.path[0] == str(F.ROOT / "tools"):
            sys.path.pop(0)

# Each structure: its grid of option overrides (the friction grid is joined to it).
STRUCTURES = {
    "S1": {"what": "the middle axle's load share",
           "grid": [{"suspension__middle_load_share": s} for s in F._grid(*SHARE)],
           "friction": FRICTION},
    "S2": {"what": "the crowned tyre contact",
           "grid": [{"tyre__profile": "crowned"}],
           "friction": FRICTION},
    "S3": {"what": "lateral tyre compliance",
           "grid": [{"tyre__lateral_stiffness_n_m": k} for k in STIFFNESS],
           "friction": FRICTION},
}
COMBO = {"what": "S1 + S2 + S3 together",
         "grid": [{"suspension__middle_load_share": s, "tyre__profile": "crowned",
                   "tyre__lateral_stiffness_n_m": k}
                  for s, k in itertools.product(F._grid(*COMBO_SHARE), STIFFNESS)],
         "friction": COMBO_FRICTION}


def params(option: dict, friction: float):
    return load_params(**F.SET_VALUES, **option, tyre__friction=friction)


def _tie_key(row):
    """3.355's order: the smaller objective, then the higher friction, then the
    lower structure value (a share or stiffness; the binary S2 has one)."""
    vals = [v for v in row["option"].values() if isinstance(v, (int, float))]
    return (row["objective"], -row["friction"], tuple(vals))


class FitError(RuntimeError):
    """A structure that cannot be fitted (every grid point capped, or a capped
    run at its best point): recorded as that structure's FAILED, not a crash."""


def _pivot_point(point) -> dict:
    option, mu, latency_s, pivots = point
    P = params(option, mu)
    runs = {k: F.run_pivot(P, c["angle_deg"], c["w_rad_s"], latency_s) for k, c in pivots}
    errs = {k: (runs[k]["turn_deg"] - c["value"]) / c["value"] for k, c in pivots}
    return {"option": option, "friction": mu, "rel_err": errs,
            "objective": max(abs(e) for e in errs.values()),
            "capped": any(r["capped"] for r in runs.values())}


def grid_pivots(rover: dict, structure: dict, latency_s: float) -> dict:
    pivots = [(k, c) for k, c in rover.items() if c["kind"] == "pivot" and c["fit"]]
    points = [(option, mu, latency_s, pivots)
              for option in structure["grid"] for mu in F._grid(*structure["friction"])]
    # Each point is its own body, so the grid runs on every core; the rows
    # come back in the grid's order, so the choice is the serial one's.
    with multiprocessing.get_context("fork").Pool(workers()) as pool:
        rows = pool.map(_pivot_point, points, chunksize=8)
    ok = [r for r in rows if not r["capped"]]
    if not ok:
        raise FitError(f"{structure['what']}: every pivot grid point hit the cap at latency {latency_s}")
    best = min(ok, key=_tie_key)
    # The record keeps the grid's best rows (its size and capped count whole):
    # the full grids are megabytes and the script re-makes them.
    kept = sorted((r for r in rows if not r["capped"]), key=_tie_key)[:KEEP_ROWS]
    return {"on": [k for k, _ in pivots], "latency_s": latency_s, "best": best,
            "grid_points": len(rows), "capped_rows": sum(r["capped"] for r in rows), "grid_best": kept}


def grid_latency(rover: dict, option: dict, friction: float) -> dict:
    stops = [(k, c) for k, c in rover.items() if c["kind"] == "stop" and c["fit"]]
    P = params(option, friction)
    rows = []
    for lat in F._grid(*F.LATENCY_BOUNDS):
        runs = {k: F.run_stop(P, c["v_m_s"], lat) for k, c in stops}
        errs = {k: runs[k]["stop_m"] - c["value"] for k, c in stops}
        rows.append({"latency_s": lat, "err_m": errs, "objective": max(abs(e) for e in errs.values()),
                     "capped": any(r["capped"] for r in runs.values())})
    ok = [r for r in rows if not r["capped"]]
    if not ok:
        raise FitError(f"{option} friction {friction}: every latency grid point hit the cap")
    best = min(ok, key=lambda r: (r["objective"], r["latency_s"]))
    return {"on": [k for k, _ in stops], "best": best["latency_s"], "objective": best["objective"],
            "capped_rows": sum(r["capped"] for r in rows), "grid": rows}


def at_bound(structure: dict, best: dict) -> list:
    """Which of the best point's values sit on their grid's edge."""
    out = []
    lo, hi, _ = structure["friction"]
    if best["friction"] in (lo, hi):
        out.append("friction")
    for key, v in best["option"].items():
        vals = sorted({o[key] for o in structure["grid"]}, key=str)
        if len(vals) > 1 and isinstance(v, (int, float)) and v in (min(vals), max(vals)):
            out.append(key)
    return out


def fit_structure(rover: dict, structure: dict) -> dict:
    latency, rounds, prev, settled = 0.0, [], None, False
    for _ in range(MAX_ROUNDS):
        pv = grid_pivots(rover, structure, latency)
        b = pv["best"]
        la = grid_latency(rover, b["option"], b["friction"])
        rounds.append({"pivots": pv, "route_latency_s": la})
        print(f"  {structure['what']}: round {len(rounds)} {b['option']} friction {b['friction']} "
              f"latency {la['best']} objective {b['objective'] * 100:.1f}%", flush=True)
        latency = la["best"]
        key = (json.dumps(b["option"], sort_keys=True), b["friction"], la["best"])
        if prev == key:
            settled = True
            break
        prev = key
        _step_aside()
    b = rounds[-1]["pivots"]["best"]
    lat = rounds[-1]["route_latency_s"]["best"]
    P = params(b["option"], b["friction"])
    conditions = measure_detail(P, lat)
    # The objective as judged: at the latency the record states. (Settled,
    # it is the last grid's; unsettled, the grid ran at the round before's.)
    pivots = [(k, c) for k, c in rover.items() if c["kind"] == "pivot" and c["fit"]]
    objective = max(abs(conditions[k]["value"] - c["value"]) / c["value"] for k, c in pivots)
    return {"what": structure["what"], "rounds": rounds, "settled": settled,
            "option": b["option"], "friction": b["friction"], "route_latency_s": lat,
            "objective": objective, "grid_objective": b["objective"],
            "grid_latency_s": rounds[-1]["pivots"]["latency_s"],
            "at_bound": at_bound(structure, b), "conditions": conditions}


def measure_detail(P, latency_s: float) -> dict:
    """Every condition at a point, with the pivots' wheels' angle and ratio."""
    out = {}
    for v in F.STOPS:
        r = F.run_stop(P, v, latency_s)
        out[f"D1 HW {v:.2f}"] = {"value": r["stop_m"], "capped": r["capped"]}
    for ang, w in F.PIVOTS:
        r = F.run_pivot(P, ang, w, latency_s)
        out[f"D2 HW {ang}deg w{w:g}"] = {"value": r["turn_deg"], "wheels_angle_deg": r["wheels_angle_deg"],
                                         "ratio": r["turn_deg"] / r["wheels_angle_deg"],
                                         "capped": r["capped"]}
    r = F.run_drift(P, latency_s)
    out["D3 HW 0.20 2.00m"] = {"value": r["lateral_m"], "capped": r["capped"]}
    capped = [k for k, c in out.items() if c["capped"]]
    if capped:
        raise FitError(f"capped runs at the best point: {capped}")
    return out


def verdict(rover: dict, fit: dict) -> dict:
    """T1 (both qualifying pivots inside 8 %), T2 (D1 HW 0.40 inside its
    bound), T3 (friction at or above 0.40), per the section file."""
    rows, t1, t2 = [], True, True
    for k, c in rover.items():
        got = fit["conditions"][k]["value"]
        b = F.bound(c)
        inside = abs(got - c["value"]) <= b
        rows.append({"condition": k, "status": "fit" if c["fit"] else "data insufficient",
                     "rover": c["value"], "mujoco": got, "bound": b, "inside": inside})
        if c["fit"] and c["kind"] == "pivot":
            t1 = t1 and inside
        if c["fit"] and c["kind"] == "stop":
            t2 = t2 and inside
    t3 = fit["friction"] >= FRICTION_FLOOR - 1e-12
    return {"T1": t1, "T2": t2, "T3": t3, "met": t1 and t2 and t3, "table": rows}


def baseline(rover: dict) -> dict:
    """hardwood_fit (3.354), measured with the same detail, for the table."""
    f = load_fit("hardwood_fit")
    return {"conditions": measure_detail(f.params, f.harness["route_latency_s"])}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(HERE / "results"))
    ap.add_argument("--workers", type=int, default=workers(), help="processes for the grids (default: every core)")
    a = ap.parse_args(argv)
    _WORKERS[0] = max(1, a.workers)
    t0 = time.time()
    rover = F.rover_conditions()
    record = {"section": "3.355", "runs_csv": str(F.RUNS_CSV.relative_to(F.ROOT)), "set": F.SET_VALUES,
              "rover": rover, "hardwood_fit": baseline(rover), "structures": {}}
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    def save(partial: bool) -> None:
        record["partial"] = partial
        record["elapsed_s"] = round(time.time() - t0, 1)
        (out / "pivot_structure.json").write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")

    def run(name, s):
        try:
            res = fit_structure(rover, s)
            res["verdict"] = verdict(rover, res)
        except FitError as e:
            res = {"what": s["what"], "error": str(e), "verdict": {"met": False}}
        record["structures"][name] = res
        save(partial=True)               # a later crash keeps what is done
        if "error" in res:
            print(name, s["what"], "FAILED (cannot be fitted):", res["error"], flush=True)
            return
        print(name, s["what"], res["option"], "friction", res["friction"], "latency", res["route_latency_s"],
              f"objective {res['objective'] * 100:.1f}%", "MET" if res["verdict"]["met"] else "FAILED",
              "at bound", res["at_bound"], flush=True)

    for name, s in STRUCTURES.items():
        run(name, s)
    if not any(r["verdict"]["met"] for r in record["structures"].values()):
        run("S1+S2+S3", COMBO)
    met = {k: r for k, r in record["structures"].items() if r["verdict"]["met"]}
    record["winner"] = min(met, key=lambda k: met[k]["objective"]) if met else None
    save(partial=False)
    print("winner", record["winner"], "elapsed", record["elapsed_s"])
    return record


if __name__ == "__main__":
    main()
