# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.204.D: 3.46's sweep (seed 3462), one row a mission, with every reported
object that is not where one of its kind stands.

    cd CHECKOUT; python .../D/rows.py OUT.jsonl MISSIONS [--gate]

It runs the code of the checkout it is started in, so one copy measures any
commit. `--beds` prints mission 3's `bed` entries instead, the unreported too. `--gate` turns `inventory_edge_gate` on. The last row is the sweep's score.
"""
import functools
import json
import logging
import os
import sys
from multiprocessing import Pool

sys.path.insert(0, os.getcwd())
from tests import inventory_sweep as sweep  # noqa: E402

GATE = "--gate" in sys.argv


def one(k):
    logging.disable(logging.WARNING)
    if GATE:
        sweep.MissionRunner = functools.partial(sweep.MissionRunner, inventory_edge_gate=True)
    return sweep.run_one(sweep.starts(seed=3462)[k], seed=3462 * 100 + k)


def main(out, missions):
    if "--beds" in sys.argv:
        rep = one(3)["report"]
        with open(out, "w") as f:
            for kind in ("reported", "candidates"):
                for lm in rep[kind]:
                    if lm["label"] == "bed":
                        f.write(json.dumps({"kind": kind, **{n: lm[n] for n in ("x_m", "y_m", "hits", "first_step", "last_step")}}) + "\n")
        return
    with Pool(2, maxtasksperchild=1) as pool:
        runs = pool.map(one, range(int(missions)), chunksize=1)
    with open(out, "w") as f:
        for k, r in enumerate(runs):
            rep = r["report"]["reported"]
            wrong = [{**{n: lm[n] for n in ("label", "x_m", "y_m", "hits", "first_step", "last_step")},
                      "off_m": round(d, 2)} for lm in rep if (d := sweep._nearest_of_class(lm)[1]) > sweep.MATCH_M]
            f.write(json.dumps({"mission": k, "outcome": r["outcome"], "steps": len(r["actions"]),
                                "reported": len(rep), "wrong": wrong}) + "\n")
        f.write(json.dumps({"score": sweep.score(runs)}) + "\n")


if __name__ == "__main__":
    main(*[a for a in sys.argv[1:] if not a.startswith("--")])
