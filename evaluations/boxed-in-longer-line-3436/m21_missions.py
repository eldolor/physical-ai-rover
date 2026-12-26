# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.436 bar 9: the missions behind `test_disc_movers` and `test_inventory_precision_3167` to 1,200 s, the rule at LINE
and without it. 3.432's `bar10.py`, its long pairs only.

    python evaluations/boxed-in-longer-line-3436/m21_missions.py LINE
"""
import json
import sys
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parent / "boxed-in-search-3432")]
import bar10  # noqa: E402


def main(line):
    from tests import inventory_sweep as inv
    bar10.RULE_S = line                 # before the pool forks
    todo = [(w, i, rule, True) for w, n in (("disc movers", len(bar10.verbs())), ("inventory", len(inv.starts(seed=3463))))
            for i in range(n) for rule in (False, True)]
    with Pool(4) as pool:
        rows = pool.map(bar10.one, todo, chunksize=1)
    (HERE / "m21.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    pairs = list(zip(rows[::2], rows[1::2]))
    print(json.dumps({"pairs": len(pairs), "changed": sum(any(a[k] != b[k] for k in a if k != "rule") for a, b in pairs),
                      "ended": sum((b["end_reason"] or "").startswith("boxed in") for _, b in pairs),
                      "lost_a_find_or_a_room": [[a["sweep"], a["i"]] for a, b in pairs
                                                if (a["outcome"] == "found") > (b["outcome"] == "found")
                                                or set(a["rooms"]) - set(b["rooms"])]}))


if __name__ == "__main__":
    main(float(sys.argv[1]))
