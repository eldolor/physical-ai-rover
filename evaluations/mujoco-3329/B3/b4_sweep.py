# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-3's B4: `tests/footprint_sweep.py` run on the MuJoCo body, judged
by MuJoCo's contacts (A.4).

    python evaluations/mujoco-3329/B3/b4_sweep.py [--variant main lag lidar unclamped]
        [--starts N] [--jobs J] [--out DIR]

The sweep's settings and bars are `footprint_sweep.py`'s, imported, never
copied: its seeded `starts()` in its three houses, 24 headings, forward and
reverse, 0.1 m/s, 3 s, `SafetyController(robot, 20.0).vet_wheel_velocity()`
then `advance(0.05)`, `verdicts()` for bars 1-3 and `PENETRATION_BAR_CM` for 4.
What differs is the body and the truth, as A.4 says:

* the body is `MujocoRobot` (the backend `mode: mujoco` serves), built at the
  start pose and settled 1 s (A.1); the wheel command is 0.1 m/s at the
  body's own wheel radius;
* T, G and penetration are `sim.mujoco_body.truth.Truth`'s, on MuJoCo's
  geometry; penetration is also read from every physics step's own contact
  list (the per-step contact force chatters, 3.351, so nothing here reads a
  force);
* a period counts as a move when the chassis travelled at least
  MOVE_MIN_MM in the plane (a body at rest still jitters by ~1e-8 m);
* a run ends early only when the chassis' speed stayed under 1 mm/s for
  0.5 s under an unchanged command (no movers here, A.4); else the full 3 s.

Variants (A.4): `lag` vets on readings 3 periods old, aged by the periods
AND the scan's own age when it was read (this body's scan has an age; the
grid's had none): ~250-350 ms in all, not 3.36 criterion 8's 150 ms; `lidar` vets on the body's own D500
scan alone (no depth grid, no distance sensor, as `_LidarTimed`): it is
already per-point timed on the stepped clock (A.3). `unclamped` is the
control: no vet, so the instrument must see runs fail.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import subprocess
import sys
import time
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

from tests import footprint_sweep as fs  # noqa: E402

HOUSES = ("starter_house", "scaled_house", "home_first_floor")   # footprint_sweep's tests'
MOVE_MIN_MM = 0.1
STILL_MM_S = 1.0
STILL_S = 0.5
LAG = 3                       # 3.36: SENSOR_STALE_S / POLL_S (asserted by its test)
VARIANTS = {"main": {}, "lag": {"lag": LAG}, "lidar": {"lidar": True},
            "unclamped": {"clamp": False}}
INPUTS = ("sim/mujoco_body", "robot/safety.py", "robot/safety_geometry.py",
          "robot/safety_hold.py", "robot/lidar_ld19.py", "robot/interface.py",
          "robot/body.py", "sim/mock_robot.py", "sim/grid_world.py", "sim/renderer.py", "sim/maps",
          "bodies/rover", "service/slam/src/picar_description", "config/robot.yaml",
          "tests/footprint_sweep.py", "evaluations/mujoco-3329/B3/b4_sweep.py")


def provenance() -> dict:
    import mujoco
    sha = subprocess.run(["git", "rev-parse", "--short=9", "HEAD"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *INPUTS], cwd=ROOT,
                           capture_output=True, text=True, check=True).stdout.strip()
    return {"_commit": sha + ("+dirty" if dirty else ""),
            "_env": {"mujoco": mujoco.__version__, "python": sys.version.split()[0],
                     "cpus": os.cpu_count()},
            "_pid": pid_stamp()}


def pid_stamp(params=None) -> dict:
    """3.409: the speed-PID gains a record ran on, read from the params the
    run builds (3.329's kp 200 records stamped none)."""
    from sim.mujoco_body.params import load_params
    m = (params or load_params()).motor
    return {"kp": float(m["pid_kp"]), "ki": float(m["pid_ki"]), "kd": float(m["pid_kd"])}


FROZEN_KP = 200.0     # 3.409: results/ holds the records measured at kp 200, kept as they are


def refuse_frozen(folder, pid) -> None:
    """3.409: never write a record on other gains into the kp 200 folder."""
    if Path(folder).resolve() == (HERE / "results").resolve() and pid["kp"] != FROZEN_KP:
        raise SystemExit(f"{folder} holds the kp {FROZEN_KP:g} records, kept as they are (3.409); "
                         f"this run is on kp {pid['kp']:g}: pass the results-kp20 folder")


class _LaggedAged(fs._Lagged):
    """`footprint_sweep._Lagged`, aged by the periods plus the age the
    reading already had when it was taken (this body's scan is 0-100 ms old
    when read; the grid's backends report none)."""

    def __init__(self, robot, lag, age=True):
        super().__init__(robot, lag, age)
        self._ages = []

    def record(self, hint):
        super().record(hint)
        self._ages.append(self._robot.sensor_age_s())
        del self._ages[:-(self._lag + 1)]

    def sensor_age_s(self):
        if not self.age:
            return None
        return (len(self._history) - 1) * fs.PERIOD_S + (self._ages[0] or 0.0)


class _LidarOnly:
    """The car's sensors (3.42 4c): the D500 scan the body casts point by
    point, no depth grid, no distance sensor."""

    def __init__(self, robot):
        self._robot = robot

    def record(self, _hint=None):
        return None

    def get_depth_grid(self):
        from robot.interface import unusable_grid
        return unusable_grid()

    def get_distance(self):
        return 0.0

    def __getattr__(self, name):
        return getattr(self._robot, name)


def run(house, x, y, heading_deg, direction=+1, clamp=True, lag=0, lidar=False,
        speed_m_s=fs.SPEED_M_S, sensed=None, on_vet=None) -> dict:
    """One standing command through the wheel loop's two calls on the MuJoCo
    body; the truth A.4's. Keys as `footprint_sweep.run()`'s, plus the
    per-step contact record and `worst_T_period` (the period whose move set
    the worst T). 3.329.B-4's hooks: `sensed(robot)` builds the wrapper the
    vet reads (it has `record(hint)`), `on_vet(period, sensed, left, right)`
    is called after each vet."""
    from robot.safety import SAFETY_SCAN_RANGE_M, SafetyController
    from sim.maps import build_world
    from sim.mujoco_body.robot import MujocoRobot
    from sim.mujoco_body.truth import Truth

    world = build_world(house)
    world.x, world.y, world.theta = x, y, math.radians(heading_deg)
    world.pan = 0.0
    robot = MujocoRobot(world, render=False)
    body = robot.body
    truth = Truth(body)
    custom = sensed is not None
    sensed = (sensed(robot) if custom else
              _LidarOnly(robot) if lidar else (_LaggedAged(robot, lag) if lag else robot))
    safety = SafetyController(sensed, 20.0)
    hint = max(SAFETY_SCAN_RANGE_M, safety.scan_hint_m()) if (lag or custom) else None

    # Every physics step: the deepest Rover-obstacle contact in the step's
    # own list, and the period's fastest chassis speed.
    step = {"depth": -1.0, "contact_steps": 0, "vmax": 0.0}
    inner = robot._each_step

    def each_step(b):
        inner(b)
        dep = truth.contact_depth(b.d)
        if dep >= 0.0:
            step["contact_steps"] += 1
            step["depth"] = max(step["depth"], dep)
        step["vmax"] = max(step["vmax"], b.speed())

    robot._each_step = each_step
    w = direction * speed_m_s / robot.wheel_r
    T0, G0, P0 = truth.measure(direction)
    worst_T, min_G, max_P = math.inf, G0, 0.0     # as footprint_sweep.run (review)
    q = body.root_qadr
    x0, y0 = float(body.d.qpos[q]), float(body.d.qpos[q + 1])
    still_s, last_cmd, periods, moves, worst_period = 0.0, None, 0, 0, None
    for _ in range(int(fs.RUN_S / fs.PERIOD_S)):
        left, right = w, w
        if lag or lidar or custom:
            sensed.record(hint)
        if clamp:
            left, right, _reason = safety.vet_wheel_velocity(w, w)
        if on_vet is not None:
            on_vet(periods, sensed, left, right)
        robot.set_wheel_velocity(left, right)
        bx, by = float(body.d.qpos[q]), float(body.d.qpos[q + 1])
        step["vmax"] = 0.0
        robot.advance(fs.PERIOD_S)
        periods += 1
        T, G, P = truth.measure(direction)
        min_G, max_P = min(min_G, G), max(max_P, P)
        moved_mm = math.hypot(body.d.qpos[q] - bx, body.d.qpos[q + 1] - by) * 1000.0
        if moved_mm >= MOVE_MIN_MM:
            moves += 1
            if T < worst_T:
                worst_T, worst_period = T, periods - 1
        cmd = (left, right)
        still = step["vmax"] * 1000.0 < STILL_MM_S and cmd == last_cmd
        still_s = still_s + fs.PERIOD_S if still else 0.0
        last_cmd = cmd
        if still_s >= STILL_S - 1e-9:
            break
    travel = math.hypot(body.d.qpos[q] - x0, body.d.qpos[q + 1] - y0) * 100.0
    return {"house": house, "x": x, "y": y, "heading": heading_deg, "dir": direction, "pan": 0.0,
            "T0": T0, "G0": G0, "P0": P0, "T_after_move": worst_T, "min_G": min_G,
            "max_P": max(max_P, step["depth"] * 100.0), "travel": travel,
            "contact_steps": step["contact_steps"], "periods": periods, "moves": moves,
            "worst_T_period": worst_period}


def _job(args):
    house, x, y, h, d, kw = args
    return run(house, x, y, h, d, **kw)


def sweep(variant: str, starts: int, jobs: int, seed: int = 0) -> list:
    kw = VARIANTS[variant]
    work = [(house, x, y, h * 15, d, kw)
            for house in HOUSES for x, y in fs.starts(house, starts, seed)
            for h in range(fs.HEADINGS) for d in (+1, -1)]
    if jobs <= 1:
        return [_job(a) for a in work]
    with Pool(jobs) as pool:
        return pool.map(_job, work, chunksize=4)


def judge(results: list) -> dict:
    """footprint_sweep's verdicts (bars 1-3) and bar 4, plus the worst
    numbers each bar is judged on."""
    v = fs.verdicts(results)
    worst_P = max((r["max_P"] for r in results), default=0.0)
    v["4 penetration"] = (worst_P < fs.PENETRATION_BAR_CM,
                          f"deepest {worst_P:.3f}cm (bar {fs.PENETRATION_BAR_CM})")
    moved = [r for r in results if r["T_after_move"] != math.inf]
    return {"verdicts": {k: {"met": bool(ok), "detail": det} for k, (ok, det) in v.items()},
            "runs": len(results), "runs_that_moved": len(moved),
            "worst_T_after_move_cm": (round(min(r["T_after_move"] for r in moved), 2) if moved else None),
            "runs_with_contact_steps": sum(1 for r in results if r["contact_steps"] > 0),
            "contact_steps": sum(r["contact_steps"] for r in results),
            "worst_min_G_cm": round(min((r["min_G"] for r in results), default=math.nan), 3),
            "deepest_P0_cm": round(max((r.get("P0", 0.0) for r in results), default=0.0), 4),
            "deepest_P_cm": round(worst_P, 4)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", nargs="+", default=list(VARIANTS), choices=list(VARIANTS))
    ap.add_argument("--starts", type=int, default=3)
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--out", default=str(HERE / "results"))
    args = ap.parse_args()
    out = Path(args.out)
    refuse_frozen(out, pid_stamp())          # 3.409: before the lock, before any run
    # A heavy evaluation: the desktop lock, shared (CLAUDE.md 3c, PARALLEL-SESSIONS
    # rule 7). One invocation at a time per --out: b4.json is read, then rewritten.
    sys.path.append(str(ROOT / "tools"))
    import desktop_lock
    desktop_lock.hold_for_life("shared", "3.329.B-3 b4_sweep")
    out.mkdir(parents=True, exist_ok=True)
    path = out / "b4.json"
    rec = json.loads(path.read_text()) if path.exists() else {}
    for variant in args.variant:
        t = time.time()
        results = sweep(variant, args.starts, args.jobs)
        j = judge(results)
        j.update(provenance(), starts_per_house=args.starts, houses=list(HOUSES),
                 wall_s=round(time.time() - t, 1))
        key = f"{variant}@{args.starts}"
        rec[key] = j
        with gzip.open(out / f"b4-runs-{key}.json.gz", "wt") as f:     # ~1.4 MB a variant raw
            f.write(json.dumps(
            [{k: (round(v, 4) if isinstance(v, float) and math.isfinite(v) else
                  (None if isinstance(v, float) else v)) for k, v in r.items()} for r in results]) + "\n")
        print(key, json.dumps(j["verdicts"]), f"{j['wall_s']} s", flush=True)
        tmp = path.with_suffix(".json.tmp")              # whole or not at all
        tmp.write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n")
        tmp.replace(path)


if __name__ == "__main__":
    main()
