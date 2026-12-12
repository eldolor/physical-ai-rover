# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/clutter-3369/generator.py

3.369.A (`docs/plans/ros-alignment/3.369-clutter-threader.md`): the
generator measured against G1-G4, in the simulator's own geometry.

  G1  the catalogue: entries, and any field empty or out of range.
  G2  every tier's 50 layouts drawn in two separate processes; the same
      seed must give the same bytes (`Layout.to_json()`).
  G3  every emitted layout solved again by a fresh planner; the redraw rate
      (draws the planner could not solve over all its draws) per tier.
  G4  `gym_1209()` drawn into the grid world equals 3.358.A's course
      (`sim/maps/hazard_course.py`): its cells, objects, heights, rooms and
      start.

    python evaluations/clutter-3369/generator.py run
    python evaluations/clutter-3369/generator.py judge

`run` writes results/generator.json (each layout's sha256, not the layouts:
a seed draws its layout again). On the desktop wrap it in
`python tools/desktop_lock.py shared --why 3.369.A -- ...`.
"""

import hashlib
import json
import math
import os
import statistics
import subprocess
import sys
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RESULTS = Path(__file__).with_name("results")
TIERS = ("T1", "T2", "T3", "T4", "T5")
SEEDS = 50
WORKERS = int(os.environ.get("SWEEP_WORKERS", "4"))
G1_MIN = 50


def one(args):
    from sim.clutter.layout import generate
    from sim.clutter.planner import Planner, path_length_m
    tier, seed = args
    t0 = time.time()
    lay = generate(tier, seed)
    js = lay.to_json()
    path = Planner(lay).solve()                   # G3: a fresh planner, again
    return {"tier": tier, "seed": seed, "sha256": hashlib.sha256(js.encode()).hexdigest(),
            "draws": lay.draws, "unsolved": lay.unsolved, "rebuilds": lay.dials.get("rebuilds", 0),
            "budget": lay.dials.get("budget", 0),
            "objects": len(lay.objects),
            "crossable": sum(1 for p in lay.objects if p.spec.crossable),
            "shortest_m": lay.shortest_m, "resolved": path is not None,
            "resolved_m": round(path_length_m(path), 3) if path else None,
            "dials": {k: v for k, v in lay.dials.items() if k not in ("free", "rebuilds", "budget")},
            "wall_s": round(time.time() - t0, 2)}


def hashes_in_subprocess() -> dict:
    """G2's second drawing: a separate interpreter, so nothing cached in
    this one can make two draws agree."""
    code = ("import hashlib, json, sys; sys.path.insert(0, %r)\n"
            "from multiprocessing import Pool\n"
            "from sim.clutter.layout import generate\n"
            "def h(a): return '%%s:%%d' %% a, hashlib.sha256(generate(*a).to_json().encode()).hexdigest()\n"
            "if __name__ == '__main__':\n"
            "    with Pool(%d) as p: print(json.dumps(dict(p.map(h, [(t, s) for t in %r for s in range(%d)]))))\n"
            ) % (str(ROOT), WORKERS, TIERS, SEEDS)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         cwd=str(ROOT))
    return json.loads(out.stdout)


def g1() -> dict:
    from sim.clutter.catalogue import CATALOGUE, missing_fields
    bad = {n: missing_fields(s) for n, s in CATALOGUE.items() if missing_fields(s)}
    cats = {}
    for s in CATALOGUE.values():
        cats[s.category] = cats.get(s.category, 0) + 1
    return {"entries": len(CATALOGUE), "by_category": dict(sorted(cats.items())),
            "crossable": sum(1 for s in CATALOGUE.values() if s.crossable),
            "under_lidar": sum(1 for s in CATALOGUE.values() if s.lidar == "under"),
            "incomplete": bad}


def g4() -> dict:
    from sim.clutter.layout import gym_1209, to_grid_world
    from sim.maps import hazard_course as hc
    w = to_grid_world(gym_1209())
    ref = hc.build_hazard_course_world()
    checks = {
        "cells": w.layout == ref.layout,
        "objects": w.objects == ref.objects,
        "heights": w.object_heights == ref.object_heights,
        "rooms": w.rooms == hc.ROOMS,
        "start": (math.isclose(w.x, ref.x, abs_tol=1e-9) and math.isclose(w.y, ref.y, abs_tol=1e-9)
                  and math.isclose(math.cos(w.theta - ref.theta), 1.0, abs_tol=1e-12)),
    }
    return checks


def run():
    RESULTS.mkdir(exist_ok=True)
    tasks = [(t, s) for t in TIERS for s in range(SEEDS)]
    with Pool(WORKERS) as pool:
        rows = pool.map(one, tasks)
    second = hashes_in_subprocess()
    for r in rows:
        r["sha256_again"] = second[f"{r['tier']}:{r['seed']}"]
    out = {"g1": g1(), "g4": g4(), "rows": rows}
    path = RESULTS / "generator.json"
    path.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    return path


def tier_stats(rows) -> dict:
    draws = sum(r["draws"] for r in rows)
    unsolved = sum(r["unsolved"] for r in rows)
    return {"layouts": len(rows), "draws": draws, "unsolved": unsolved,
            "redraw_rate": round(unsolved / draws, 3) if draws else None,
            "rebuilds": sum(r["rebuilds"] for r in rows),
            "budget": sum(r["budget"] for r in rows),
            "objects": [min(r["objects"] for r in rows), max(r["objects"] for r in rows)],
            "shortest_m_median": round(statistics.median(r["shortest_m"] for r in rows), 3),
            "resolved": sum(1 for r in rows if r["resolved"]),
            "same_bytes": sum(1 for r in rows if r["sha256"] == r["sha256_again"])}


def judge():
    data = json.loads((RESULTS / "generator.json").read_text())
    rows = data["rows"]
    tiers = {t: tier_stats([r for r in rows if r["tier"] == t]) for t in TIERS}
    verdict = {
        "G1": data["g1"]["entries"] >= G1_MIN and not data["g1"]["incomplete"],
        "G2": all(r["sha256"] == r["sha256_again"] for r in rows) and len(rows) == len(TIERS) * SEEDS,
        "G3": all(r["resolved"] for r in rows) and len(rows) == len(TIERS) * SEEDS,
        "G4": all(data["g4"].values()),
    }
    out = {"g1": data["g1"], "g4": data["g4"], "tiers": tiers, "verdict": verdict}
    print(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    if sys.argv[1:2] == ["run"]:
        print(run(), file=sys.stderr)
    judge()
