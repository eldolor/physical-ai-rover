# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.420 bar 1: the Rover's behavior is identical before and after.

Run from the repo root of the tree being measured (before: the branch's base
on dev, after: the branch):  python evaluations/creep-3420/digest.py [part ...]

Parts (all by default):
  sweep  3.278's: fs.sweep(starter, scaled, home_first_floor; 40 starts;
         seed 0), 5,760 runs, and fs.pivot_sweep(same, 100 starts, seed 0),
         600 runs: sha256 of every run's result
  cone   3.278's: path_zone_indices() over 210 cases and the corridor rule
         over 2,080 body-frame points
  creep  the bar the creep pair sets: required_clearance_cm() at stop
         distances 5 and 20 cm over 41 speeds, asked and not asked;
         stop_distance_cm() over the same speeds; and tests/creep_sweep.py
         (40 near starts a house, seed 0) on the verb path and the wheel
         loop, instant sensing: sha256 of every value and every run. Not
         hashed here: the stairs guard's and the band hold's use of
         CREEP_MARGIN_CM (their own tests cover them; the band hold is off,
         ROBOT_BAND_HOLD is cleared below) and brain/explore.py's calls
Prints one line per part: its sha256 and a short summary.
"""
import hashlib
import importlib.util
import json
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
os.environ.pop("ROBOT_BAND_HOLD", None)     # every run judges the same path
logging.disable(logging.CRITICAL)

_Y8 = Path.cwd() / "evaluations" / "body-y8-3278" / "digest.py"
_spec = importlib.util.spec_from_file_location("digest_3278", _Y8)
_y8 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_y8)

sweep = _y8.sweep
cone = _y8.cone


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=repr).encode()).hexdigest()


def creep():
    from robot import safety
    from tests import creep_sweep as cs
    speeds = [round(-0.6 + i * 0.03, 4) for i in range(41)]
    bars = []
    for stop_cm in (5.0, 20.0):
        ctl = safety.SafetyController(None, stop_cm)
        for v in speeds + [None]:
            for asked in (False, True):
                bars.append([stop_cm, v, asked, ctl.required_clearance_cm(v, asked)])
    stops = [[v, safety.stop_distance_cm(v)] for v in speeds]
    runs = {p: cs.sweep(cs.HOUSES, 40, 0, path=p, lidar=False) for p in ("verb", "wheels")}
    ends = {p: round(min(r["min_G"] for r in rs), 4) for p, rs in runs.items()}
    print(f"creep  {_sha([bars, stops, runs])}  {len(bars)} bars, {len(stops)} stops, "
          f"{sum(len(r) for r in runs.values())} creep runs  min G {ends}")


if __name__ == "__main__":
    parts = sys.argv[1:] or ["sweep", "cone", "creep"]
    for p in parts:
        globals()[p]()
