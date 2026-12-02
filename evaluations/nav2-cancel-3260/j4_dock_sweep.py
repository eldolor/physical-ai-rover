# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.J's bar J4: `tests/dock_sweep.py`'s missions on the clean sims (its
nav stands in for nav2 with no veto run, so no `vetoed` is ever read) under
two checkouts, compared row by row.

    python evaluations/nav2-cancel-3260/j4_dock_sweep.py run <checkout root> <out.json> [workers]
    python evaluations/nav2-cancel-3260/j4_dock_sweep.py compare <before.json> <after.json>

`run` imports `tests/dock_sweep.py` and `brain/` from <checkout root> (a
worktree of `dev`, then this branch) and runs the `on` arm's 90 missions; the
bar's 20 seeded starts are the first 20 (scaled_house, 10 starts x find and
survey), and all 90 are compared. Same: outcome, end reason, return state and
reason, ticks, end time, end pose error.
"""

import json
import sys

KEYS = ("outcome", "end_reason", "return", "return_reason", "ticks", "end_s",
        "err_m", "err_deg", "actions", "reversals", "metres_home")


def run(root, out, workers=4):
    sys.path.insert(0, root)
    sys.path.insert(0, root + "/tests")
    import multiprocessing as mp
    import dock_sweep as D
    import brain.dock
    assert brain.dock.__file__.startswith(root), brain.dock.__file__
    cases = [("on",) + c for c in D.cases("on")]
    with mp.Pool(workers) as pool:
        rows = pool.map(D.run_one, cases, chunksize=1)
    with open(out, "w") as f:
        json.dump({"root": root, "rows": rows}, f)
    print(len(rows), "missions")


def compare(a, b):
    ra, rb = json.load(open(a))["rows"], json.load(open(b))["rows"]
    key = lambda r: json.dumps([r["house"], r["start"], r["job"]])
    da, db = {key(r): r for r in ra}, {key(r): r for r in rb}
    assert da.keys() == db.keys()
    order = [key(r) for r in ra]
    differ = [k for k in order if any(da[k].get(x) != db[k].get(x) for x in KEYS)]
    first20 = order[:20]
    out = {"missions": len(order), "differ": len(differ),
           "first_20_differ": sum(k in differ for k in first20),
           "returns": sum(da[k]["return"] not in (None,) for k in order),
           "docked": sum(da[k]["return"] == "docked" for k in order),
           "differing": differ[:10]}
    print(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    if sys.argv[1] == "run":
        run(sys.argv[2], sys.argv[3], int(sys.argv[4]) if len(sys.argv) > 4 else 4)
    else:
        compare(sys.argv[2], sys.argv[3])
