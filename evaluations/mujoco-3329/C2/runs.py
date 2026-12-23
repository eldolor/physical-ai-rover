# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.C2: D6's held-out additions on the MuJoCo body -- (1) the balance
board starting rocked back (3.290's overhang), (2) the board on the rug --
run exactly as C ran C2, and their records.

    python evaluations/mujoco-3329/C2/runs.py [--only r1,rocked,rug] [--jobs 4]

What each condition is, how it is run and its bars (R1 at rest, R2 the rocked
start) are written in the section file's Log before the recorded runs
(docs/plans/ros-alignment/3.329-mujoco-contact-body.md, 3.329.C2). The board
runs are C's `board_run` with a `variant`; every measure is C2's. Records go
to `results/` (committed), stamped as C's are.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location("c_runs_for_c2", HERE.parent / "C" / "runs.py")
C = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(C)

import mujoco  # noqa: E402

from sim.mujoco_body import model as M  # noqa: E402
from sim.mujoco_body import scenes as SC  # noqa: E402

RESULTS = HERE / "results"
VARIANTS = ("rocked", "rug")
R2_TILT_TOL_DEG = 1.0             # R2: the rocked start within this of the computed tilt
INPUTS = C.INPUTS + ("evaluations/mujoco-3329/C2/runs.py",)


def provenance() -> dict:
    sha = subprocess.run(["git", "rev-parse", "--short=9", "HEAD"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *INPUTS], cwd=ROOT,
                           capture_output=True, text=True, check=True).stdout.strip()
    return {"_commit": sha + ("+dirty" if dirty else ""), "_seed": C.SEED, "_friction": C.FRICTION,
            "_env": {"mujoco": mujoco.__version__, "python": sys.version.split()[0]},
            "_pid": {k: float(C.params().motor[f"pid_{k}"]) for k in ("kp", "ki", "kd")}}   # 3.409


FROZEN_KP = 200.0     # 3.409: results/ holds the records measured at kp 200, kept as they are


def refuse_frozen(folder, pid) -> None:
    """3.409: never write a record on other gains into the kp 200 folder."""
    if Path(folder).resolve() == (HERE / "results").resolve() and pid["kp"] != FROZEN_KP:
        raise SystemExit(f"{folder} holds the kp {FROZEN_KP:g} records, kept as they are (3.409); "
                         f"this run is on kp {pid['kp']:g}: pass the results-kp20 folder")


def rocked_tilt_deg() -> float:
    return math.degrees(SC.board_rocked_tilt(C.scene_file()))


# -- R1: at rest --------------------------------------------------------------------

def _depth_without(body, skip: set) -> float:
    """The deepest -dist over the contact list, pairs touching a `skip` geom
    left out (the rug's: its sink is the calibrated layer)."""
    worst = 0.0
    for k in range(body.d.ncon):
        c = body.d.contact[k]
        if int(c.geom1) in skip or int(c.geom2) in skip:
            continue
        worst = max(worst, -float(c.dist))
    return worst


def rest_run(variant: str, house: str) -> dict:
    """C1's park for a new scene: the Rover 1 m back of the deck's near end
    (in plan), 60 s after the settle; on the rug, the Rover and the board
    both on it."""
    S = C.scene_file()
    half_len = M.Geometry().length / 2
    near = S["board"]["deck_length_m"] / 2 * (math.cos(SC.board_rocked_tilt(S)) if variant == "rocked" else 1.0)
    back = C.REST_OFF_M + half_len + near
    rug_x0 = -(back + half_len + C.RUG_BEHIND_M)
    if variant == "rug" and rug_x0 + S["rug"]["depth_m"] < near + 0.10:
        raise ValueError("rug.depth_m does not reach past the board's far end")

    def start_of(anchor, h):
        u = SC.unit(h)
        return anchor[0] - u[0] * back, anchor[1] - u[1] * back, h

    def foot(a, h):
        if variant == "rocked":
            return [SC.board_rocked_rect(a, h, S)]
        return [SC.board_rect(a, h, S), SC.slab_rect(a, h, S["rug"]["depth_m"], S["rug"]["width_m"], rug_x0)]
    prefer = house
    house, pl = C.place_in(prefer, f"c2r1-{variant}-{prefer}-{C.SEED}", start_of,
                           forward_m=C.REST_OFF_M - 0.05, footprint_of=foot)
    if variant == "rocked":
        frag, z0 = SC.board_rocked(pl["anchor"], pl["heading"], S), 0.0
    else:
        G = S["rug"]
        frag = SC.merge(SC.board(pl["anchor"], pl["heading"], S, z=G["height_m"]),
                        SC.rug_under_board(pl["anchor"], pl["heading"], rug_x0, S, C.rug_soft()))
        z0 = G["height_m"]
    body = C.build(house, pl["start"], frag, start_z=z0)
    rug = {mujoco.mj_name2id(body.m, mujoco.mjtObj.mjOBJ_GEOM, "rug")} if variant == "rug" else set()
    p0 = body.body_positions()
    worst_move, worst_pen = 0.0, _depth_without(body, rug)

    def each(b):
        nonlocal worst_move, worst_pen
        worst_move = max(worst_move, float(np.abs(b.d.xpos - p0).max()))
        worst_pen = max(worst_pen, _depth_without(b, rug))
    body.advance(C.REST_S, each_step=each)
    worst_move = max(worst_move, float(np.abs(body.body_positions() - p0).max()))
    return {"scene": variant, "house": house, "preferred_house": prefer, "placement": pl, "rest_s": C.REST_S,
            "max_displacement_m": C.r6(worst_move), "max_penetration_m": C.r6(worst_pen),
            "rug_pairs_left_out": bool(rug),
            "met": worst_move <= C.REST_MOVE_BAR_M and worst_pen <= C.REST_PEN_BAR_M}


def r2(rows) -> dict:
    """R2 over a record's rocked rows: the start's tilt within the tolerance
    of the computed tilt and the raised (near) end's underside over the top
    plate's top."""
    want = rocked_tilt_deg()
    worst = max(abs(x["board_start_tilt_deg"] - want) for x in rows)
    least = min(x["deck_near_underside_over_plate_at_start_m"] for x in rows)
    return {"computed_tilt_deg": C.r6(want), "worst_tilt_error_deg": C.r6(worst),
            "least_near_underside_over_plate_at_start_m": C.r6(least),
            "met": worst <= R2_TILT_TOL_DEG and least > 0.0}


# -- the jobs ---------------------------------------------------------------------

def run_job(job):
    kind, args = job
    if kind == "r1":
        return rest_run(*args)
    return C.board_run(*args)


JOBS = {"r1": lambda: [("r1", (v, h)) for v in VARIANTS for h in C.HOUSES],
        "rocked": lambda: [("c2v", a) for a in C.c2v_jobs("rocked")],
        "rug": lambda: [("c2v", a) for a in C.c2v_jobs("rug")]}
FILES = {"r1": "r1_rest.json", "rocked": "c2_board_rocked.json", "rug": "c2_board_rug.json"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="r1,rocked,rug")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--results", default=str(RESULTS),
                    help="where the records go (3.409: results-kp20)")
    a = ap.parse_args()
    results = Path(a.results)
    refuse_frozen(results, provenance()["_pid"])
    kinds = a.only.split(",")
    unknown = [k for k in kinds if k not in JOBS]
    if unknown:
        raise SystemExit(f"unknown --only {unknown}: one of {sorted(JOBS)}")
    results.mkdir(parents=True, exist_ok=True)
    from multiprocessing import Pool
    for kind in kinds:
        stamp = provenance()
        jobs = JOBS[kind]()
        with Pool(a.jobs) as pool:
            rows = pool.map(run_job, jobs, chunksize=1)
        if provenance() != stamp:
            raise SystemExit(f"{kind}: an input changed while it ran ({stamp['_commit']} -> "
                             f"{provenance()['_commit']}); nothing written")
        rec = {**stamp, "_rows": len(rows), "_scenes": str(SC.SCENES.relative_to(ROOT)), "rows": rows}
        if kind == "rug":
            rec["_soft_layers"] = [{k: C.r6(v) if isinstance(v, float) else v
                                    for k, v in dict(C.rug_soft(), layer="rug").items()}]
        if kind == "rocked":
            rec["_r2"] = r2(rows)
        if kind == "r1":
            rec["_r1_met"] = all(x["met"] for x in rows)
        (results / FILES[kind]).write_text(json.dumps(rec, indent=1) + "\n")
        print(kind, len(rows), "rows ->", FILES[kind])


if __name__ == "__main__":
    main()
