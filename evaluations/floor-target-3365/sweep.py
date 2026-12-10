# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/floor-target-3365/sweep.py

3.365 (`docs/plans/ros-alignment/3.365-floor-target-range.md`): explore finds
of a target under the lidar's plane, in process, through MissionRunner ->
ExploreAgent -> the safety layer -> MockRobot. 3.237's harness and judge
unchanged (`evaluations/explore3-3237/sweep.py`: `LidarNav`, `Judge`, its 11
houses, `STARTS` 5, amendment 3's starts `r2-`), on its lidar-only body (`L`).

Kinds:
  low   complex_house_hazards' `shoes` (0.10 m); in each ProcTHOR house the
        red backpack given height 0.10 m (under the 0.12 m plane)
  tall  the red backpack at its own height

Arms:
  A0  explore as it is (no floor range)
  A1  explore_floor_range on, SIM_FLOOR_RANGE_SIGMA 0.15
  A2  explore_floor_range on, SIM_FLOOR_RANGE_SIGMA 0.30

    python evaluations/floor-target-3365/sweep.py A0 [A1 A2] [--kind low|tall|both]
    python evaluations/floor-target-3365/sweep.py judge

Rows go to results/<arm>-<kind>.jsonl. On the desktop wrap it in
`python tools/desktop_lock.py shared --why 3.365 -- ...`.
"""

import importlib.util
import json
import math
import os
import statistics
import sys
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RESULTS = Path(__file__).with_name("results")
CELL_M = 0.30
LOW_TARGET_M = 0.10
ARMS = {"A0": None, "A1": 0.15, "A2": 0.30}
SALT = "r2-"
WORKERS = int(os.environ.get("SWEEP_WORKERS", "4"))


def _load_3237():
    if "sweep3237" in sys.modules:
        return sys.modules["sweep3237"]
    spec = importlib.util.spec_from_file_location(
        "sweep3237", ROOT / "evaluations" / "explore3-3237" / "sweep.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sweep3237"] = mod
    spec.loader.exec_module(mod)
    return mod


def target_of(house, kind):
    if kind == "low" and not house.startswith("procthor"):
        return "shoes"
    return "red backpack"


def _setup(arm, house, kind):
    """Points 3.237's module at this job's target and arm. Run once per job,
    in the worker process."""
    s37 = _load_3237()
    s37.TARGET = target_of(house, kind)
    sigma = ARMS[arm]
    if sigma is None:
        os.environ.pop("SIM_FLOOR_RANGE_SIGMA", None)
    else:
        os.environ["SIM_FLOOR_RANGE_SIGMA"] = str(sigma)
    if not getattr(s37, "_p3365_house", None):
        base_house = s37.house_world

        def house_world(h, b=False):
            world = base_house(h, b)
            if getattr(s37, "_p3365_kind", None) == "low" and s37.TARGET == "red backpack":
                heights = dict(world.object_heights or {})
                heights["red backpack"] = LOW_TARGET_M
                world.object_heights = heights
            return world
        s37.house_world = house_world
        s37._p3365_house = base_house
    s37._p3365_kind = kind

    import control.mission_runner as mr
    if not getattr(mr, "_p3365_base", None):
        mr._p3365_base = mr.MissionRunner
    base = mr._p3365_base
    on = sigma is not None

    class Runner(base):
        def __init__(self, *a, **kw):
            if on:
                kw["explore_floor_range"] = "on"
            super().__init__(*a, **kw)
    mr.MissionRunner = Runner

    import brain.explore as ex
    if not getattr(ex.ExploreAgent, "_p3365", False):
        orig = ex.ExploreAgent._send_approach

        def _send_approach(self, tx, ty, now, scene=None):
            rec = s37.__dict__.setdefault("_p3365_approaches", [])
            rec.append((round(tx, 3), round(ty, 3), round(self.clock(), 1)))
            return orig(self, tx, ty, now, scene)
        ex.ExploreAgent._send_approach = _send_approach
        ex.ExploreAgent._p3365 = True
    return s37


def job(args):
    arm, kind, house, x, y, heading = args
    s37 = _setup(arm, house, kind)
    s37._p3365_approaches = []
    world = s37.house_world(house, False)
    truth = [((c[0] + 0.5) * CELL_M, (c[1] + 0.5) * CELL_M)
             for c, n in world.objects.items() if n == s37.TARGET]
    row = s37.run((arm, house, x, y, heading, "find"))
    errs = [round(min(math.hypot(ax - tx, ay - ty) for tx, ty in truth), 3)
            for ax, ay, _ in s37._p3365_approaches] if truth else []
    row.update({"kind": kind, "target": s37.TARGET, "approaches": s37._p3365_approaches,
                "approach_err_m": errs})
    print(f"{arm} {kind:4} {house:22} {row.get('outcome')!s:14} sim {row.get('sim_s')} "
          f"approaches {len(errs)} med_err {statistics.median(errs) if errs else None} "
          f"{row.get('wall_s')} s", file=sys.stderr, flush=True)
    return row


def tasks(arm, kind):
    s37 = _load_3237()
    out = []
    for house in s37.HOUSES:
        s37.TARGET = target_of(house, kind)
        _setup(arm, house, kind)
        for x, y, heading in s37.starts(house, False, salt=SALT):
            out.append((arm, kind, house, x, y, heading))
    return out


def run_arm(arm, kind):
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{arm}-{kind}.jsonl"
    todo = tasks(arm, kind)
    with Pool(WORKERS, maxtasksperchild=1) as pool, path.open("w") as f:
        for row in pool.imap_unordered(job, todo):
            f.write(json.dumps(row) + "\n")
            f.flush()
    return path


def _rows(arm, kind):
    path = RESULTS / f"{arm}-{kind}.jsonl"
    if not path.exists():
        return None
    return [json.loads(line) for line in path.open() if line.strip()]


def _key(r):
    return (r["house"], r["x"], r["y"], r["heading"])


def found(r):
    return r.get("outcome") == "found"


def stats(rows):
    errs = [e for r in rows for e in r.get("approach_err_m") or ()]
    return {"n": len(rows), "found": sum(map(found, rows)),
            "found_rate": round(sum(map(found, rows)) / len(rows), 3) if rows else None,
            "errors": sum(1 for r in rows if r.get("error")),
            "approaches": len(errs),
            "approach_err_median_m": round(statistics.median(errs), 3) if errs else None,
            "approach_err_over_1m": round(sum(e > 1.0 for e in errs) / len(errs), 3) if errs else None,
            "contacts": sum((r.get("low_contacts") or 0) + (r.get("other_contacts") or 0)
                            for r in rows if not r.get("error"))}


def judge():
    out = {}
    for arm in ARMS:
        for kind in ("low", "tall"):
            rows = _rows(arm, kind)
            if rows is not None:
                out[f"{arm}-{kind}"] = stats(rows)
    print(json.dumps(out, indent=1))
    a0l, a1l, a2l = (_rows(a, "low") for a in ARMS)
    a0t, a1t = _rows("A0", "tall"), _rows("A1", "tall")
    verdict = {}
    if a1l:
        s = stats(a1l)
        verdict["C1"] = (s["approach_err_median_m"] is not None and s["approach_err_median_m"] <= 0.50
                         and s["approach_err_over_1m"] <= 0.10)
    if a0l and a1l:
        verdict["C2"] = stats(a1l)["found_rate"] >= stats(a0l)["found_rate"] + 0.20
    if a0t and a1t:
        base = {_key(r): r for r in a0t}
        both = [(base[_key(r)]["sim_s"], r["sim_s"]) for r in a1t
                if found(r) and _key(r) in base and found(base[_key(r)])]
        slower = (statistics.median(b for _, b in both) / statistics.median(a for a, _ in both)
                  if both else None)
        verdict["C3"] = (abs(stats(a1t)["found_rate"] - stats(a0t)["found_rate"]) <= 0.05
                         and slower is not None and slower <= 1.10)
        verdict["C3_slower"] = None if slower is None else round(slower, 3)
    if a0l and a2l:
        s = stats(a2l)
        verdict["C4"] = (s["approach_err_median_m"] is not None and s["approach_err_median_m"] <= 0.75
                         and s["found_rate"] >= stats(a0l)["found_rate"] + 0.10)
    if a0l and a1l and a0t and a1t:
        verdict["C5"] = (stats(a1l)["contacts"] + stats(a1t)["contacts"]
                         <= stats(a0l)["contacts"] + stats(a0t)["contacts"])
    print(json.dumps(verdict, indent=1))
    return out, verdict


def main(argv):
    if argv[:1] == ["judge"]:
        judge()
        return
    kind = argv[argv.index("--kind") + 1] if "--kind" in argv else "both"
    arms = [a for a in argv if a in ARMS]
    kinds = ("low", "tall") if kind == "both" else (kind,)
    for arm in arms:
        for k in kinds:
            print(f"{arm} {k}: {run_arm(arm, k)}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
