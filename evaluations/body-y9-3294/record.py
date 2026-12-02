# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.294 (Y9): the full per-body conformance record.

Run:  python evaluations/body-y9-3294/record.py <body> [...]
(body names as tests/body_conformance.py's bodies_under_test() gives them;
none: every body.) Per body: the suite's sweep at footprint_sweep's full size
(3 houses, 40 starts, seed 0: 5,760 runs) and its pivots (100 starts: 600),
judged by the five criteria; plus, for a body other than the Rover, the
unclamped sweep at 5 starts (criterion e: the sim honours its size). Writes
evaluations/body-y9-3294/<body>.json and prints one verdict block per body.
"""
import json
import logging
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
logging.disable(logging.CRITICAL)

from tests import body_conformance as bc          # noqa: E402

HOUSES = ("starter_house", "scaled_house", "home_first_floor")
OUT = Path(__file__).resolve().parent


def record(body):
    t0 = time.time()
    c = bc.conform(body, HOUSES, 40, 100, seed=0)
    out = {"body": body.name, "expect": body.expect, "passed": c.passed, "caught": c.caught,
           "runs": c.runs, "pivots": c.pivots, "closest_T_after_move_cm": c.closest_T_cm,
           "criteria": {k: {"ok": ok, "detail": d} for k, (ok, d) in c.criteria.items()}}
    if body.name != "rover":
        free = bc.sweep(body, HOUSES, 5, clamp=False)
        out["unclamped_deepest_cm"] = max(r["max_P"] for r in free)
        out["unclamped_runs"] = len(free)
    out["seconds"] = round(time.time() - t0, 1)
    (OUT / f"{body.name}.json").write_text(json.dumps(out, indent=2, sort_keys=True) + "\n")
    return out


def main(names):
    bodies = {b.name: b for b in bc.bodies_under_test()}
    unknown = [n for n in names if n not in bodies]
    if unknown:
        sys.exit(f"unknown bodies {unknown}; known: {sorted(bodies)}")
    for name in names or list(bodies):
        out = record(bodies[name])
        print(json.dumps(out, indent=2, sort_keys=True), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
