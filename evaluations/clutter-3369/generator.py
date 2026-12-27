# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/clutter-3369/generator.py

3.369.A (`docs/plans/ros-alignment/3.369-clutter-threader.md`): the
generator measured against G1-G4, in the simulator's own geometry.

  G1  the catalogue: entries, and any field empty or out of range.
  G2  every tier's 50 layouts drawn by two separate programs; the same
      seed must give the same bytes (`Layout.to_json()`).
  G3  every emitted layout solved again by a fresh planner; the redraw rate
      (draws the planner could not solve over all it judged) per tier. A
      seed that hits a cap (`layout.Capped`) emits nothing: it is a row with
      its counts, and G3, which wants SEEDS layouts a tier, is not met.
  G4  `gym_1209()` drawn into the grid world equals 3.358.A's course
      (`sim/maps/hazard_course.py`): its cells, objects, heights, rooms and
      start.

    python evaluations/clutter-3369/generator.py run            # every part, PARTS at a time
    python evaluations/clutter-3369/generator.py part T3 1      # one tier, one pass
    python evaluations/clutter-3369/generator.py judge          # the rows, into generator.json

A part is one program drawing one tier's seeds for one pass (1: drawn and
solved again; 2: drawn only, for G2). It prints and writes a row a seed to
results/layouts-<tier>-<pass>.jsonl as each is drawn, so a stopped run
resumes: a seed with a row under the same code and caps (`stamp()`) is not
drawn again. Rows hold each layout's sha256, not the layout: a seed draws
its layout again. No new seed is started after BUDGET_S; the seeds not
drawn are then missing, and G2 and G3 are not met. On the desktop wrap it in
`python tools/desktop_lock.py shared --why 3.369.A -- ...`.
"""

import fcntl
import hashlib
import json
import math
import os
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RESULTS = Path(__file__).with_name("results")
TIERS = ("T1", "T2", "T3", "T4", "T5")
PASSES = (1, 2)
SEEDS = 50
PARTS = int(os.environ.get("SWEEP_WORKERS", "4"))
BUDGET_S = 3600.0                      # the whole run's, in wall seconds
G1_MIN = 50
CODE = ("sim/clutter/catalogue.py", "sim/clutter/geometry.py", "sim/clutter/layout.py",
        "sim/clutter/planner.py")


def stamp() -> dict:
    """What a row depends on: the drawing code, the caps and the chassis."""
    from sim.clutter import layout, planner
    h = hashlib.sha256()
    for name in CODE:
        h.update((ROOT / name).read_bytes())
    return {"code": h.hexdigest()[:16], "max_expansions": planner.MAX_EXPANSIONS,
            "max_draws": layout.MAX_DRAWS, "max_budget_hits": layout.MAX_BUDGET_HITS,
            "chassis_m": [round(2 * planner.HALF_L, 4), round(2 * planner.HALF_W, 4)]}


def draw(tier: str, seed: int, which: int) -> dict:
    from sim.clutter.layout import Capped, generate
    from sim.clutter.planner import Planner, path_length_m
    t0 = time.time()
    seen = []
    row = {"tier": tier, "seed": seed, "pass": which, "stamp": stamp()}
    try:
        lay = generate(tier, seed, on_draw=lambda result, n: seen.append((result, n)))
    except Capped as e:
        row.update(capped=e.cap, **e.counts)
    else:
        row.update(capped=None, sha256=hashlib.sha256(lay.to_json().encode()).hexdigest(),
                   draws=lay.draws, unsolved=lay.unsolved, rebuilds=lay.dials["rebuilds"],
                   budget=lay.dials["budget"], objects=len(lay.objects),
                   crossable=sum(1 for p in lay.objects if p.spec.crossable),
                   shortest_m=lay.shortest_m,
                   dials={k: v for k, v in lay.dials.items() if k not in ("free", "rebuilds", "budget")})
        if which == 1:                                 # G3: a fresh planner, again
            path = Planner(lay).solve()
            row.update(resolved=path is not None,
                       resolved_m=round(path_length_m(path), 3) if path else None)
    row["expanded_max"] = max((n for _, n in seen), default=0)
    row["wall_s"] = round(time.time() - t0, 2)
    return row


def rows_path(tier: str, which: int) -> Path:
    return RESULTS / f"layouts-{tier}-{which}.jsonl"


def read_rows(path: Path) -> list:
    """A file's rows. A last line cut short by a kill is dropped; any other
    bad line raises."""
    if not path.exists():
        return []
    lines = path.read_text().split("\n")
    rows = []
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            if i != len(lines) - 1:
                raise
    return rows


def part(tier: str, which: int, deadline: float = None, seeds: int = None) -> int:
    """One tier's seeds for one pass; returns how many are left undrawn."""
    RESULTS.mkdir(exist_ok=True)
    path = rows_path(tier, which)
    seeds = SEEDS if seeds is None else seeds
    now = stamp()
    with path.open("a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)         # one writer a file
        old = read_rows(path)
        kept = {r["seed"]: r for r in old if r["stamp"] == now and r["seed"] < seeds}
        # Rewritten without a cut line or another code's rows, then appended to.
        f.truncate(0)
        f.write("".join(json.dumps(r, sort_keys=True) + "\n" for r in kept.values()))
        f.flush()
        left = [s for s in range(seeds) if s not in kept]
        print(f"{tier} pass {which}: {len(kept)} rows kept, {len(old) - len(kept)} of other code "
              f"dropped, {len(left)} to draw", flush=True)
        while left:
            if deadline is not None and time.time() >= deadline:
                print(f"{tier} pass {which}: out of time, seeds {left} not drawn", flush=True)
                break
            row = draw(tier, left.pop(0), which)
            f.write(json.dumps(row, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())
            print(f"{tier} pass {which} seed {row['seed']}: "
                  + (f"CAPPED ({row['capped']})" if row["capped"] else f"{row['shortest_m']} m")
                  + f", judged {row['draws']}, unsolved {row['unsolved']}, rebuilds "
                    f"{row['rebuilds']}, budget {row['budget']}, {row['expanded_max']} "
                    f"expansions at most, {row['wall_s']} s", flush=True)
        return len(left)


def run() -> int:
    """Every part as its own program, PARTS at a time; 0 when all are whole.
    Programs, not a `multiprocessing` Pool: the parked run's second drawing
    was a Pool in a `python -c`, which never returns under Python 3.14's
    forkserver (its workers cannot import the function)."""
    deadline = time.time() + BUDGET_S
    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")

    def one(job):
        return subprocess.run([sys.executable, str(Path(__file__).resolve()), "part", job[0],
                               str(job[1]), repr(deadline)], cwd=str(ROOT), env=env).returncode
    with ThreadPoolExecutor(PARTS) as pool:
        codes = list(pool.map(one, [(t, p) for p in PASSES for t in TIERS]))
    return 1 if any(codes) else 0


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
    return {
        "cells": w.layout == ref.layout,
        "objects": w.objects == ref.objects,
        "heights": w.object_heights == ref.object_heights,
        "rooms": w.rooms == hc.ROOMS,
        "start": (math.isclose(w.x, ref.x, abs_tol=1e-9) and math.isclose(w.y, ref.y, abs_tol=1e-9)
                  and math.isclose(math.cos(w.theta - ref.theta), 1.0, abs_tol=1e-12)),
    }


def tier_stats(first: list, second: list) -> dict:
    """One tier's counts. The redraw rate is over the draws the planner
    judged, a capped seed's included; `redrawn_all` is every redraw, the
    rebuilds and the budget hits too, over every draw."""
    out = [r for r in first if not r["capped"]]
    judged = sum(r["draws"] for r in first)
    unsolved = sum(r["unsolved"] for r in first)
    rebuilds = sum(r["rebuilds"] for r in first)
    budget = sum(r["budget"] for r in first)
    every = judged + rebuilds + budget
    again = {r["seed"]: (r["capped"], r.get("sha256")) for r in second}
    return {"seeds": len(first), "layouts": len(out),
            "capped": sorted(r["seed"] for r in first if r["capped"]),
            "draws": judged, "unsolved": unsolved,
            "redraw_rate": round(unsolved / judged, 3) if judged else None,
            "rebuilds": rebuilds, "budget": budget,
            "redrawn_all": round((every - len(out)) / every, 3) if every else None,
            "objects": [min(r["objects"] for r in out), max(r["objects"] for r in out)] if out else None,
            "shortest_m_median": round(statistics.median(r["shortest_m"] for r in out), 3) if out else None,
            "expanded_max": max((r["expanded_max"] for r in first), default=0),
            "resolved": sum(1 for r in out if r["resolved"] and r["resolved_m"] == r["shortest_m"]),
            # Drawn twice alike: the same bytes, or the same cap hit.
            "same_twice": sum(1 for r in first if again.get(r["seed"]) == (r["capped"], r.get("sha256")))}


def judge() -> dict:
    tiers, stamps, whole = {}, [], True
    for t in TIERS:
        first, second = (read_rows(rows_path(t, p)) for p in PASSES)
        for rows in (first, second):
            whole &= sorted(r["seed"] for r in rows) == list(range(SEEDS))
            for r in rows:
                if r["stamp"] not in stamps:
                    stamps.append(r["stamp"])
        tiers[t] = tier_stats(first, second)
    whole &= len(stamps) == 1                          # one code, one set of caps
    one, four = g1(), g4()
    verdict = {
        "G1": one["entries"] >= G1_MIN and not one["incomplete"],
        "G2": whole and all(s["same_twice"] == SEEDS for s in tiers.values()),
        "G3": whole and all(s["resolved"] == SEEDS for s in tiers.values()),
        "G4": all(four.values()),
    }
    return {"stamps": stamps, "g1": one, "g4": four, "tiers": tiers, "verdict": verdict}


def main(argv) -> int:
    if argv[:1] == ["part"]:
        part(argv[1], int(argv[2]), float(argv[3]) if len(argv) > 3 else None)
        return 0
    code = run() if argv[:1] == ["run"] else 0
    out = judge()
    print(json.dumps(out, indent=1))
    (RESULTS / "generator.json").write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
