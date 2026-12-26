# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.432: what a rule at each (seconds, refusals) line would do to recorded missions.

    python evaluations/boxed-in-search-3432/score.py lines RUN.jsonl ...
    python evaluations/boxed-in-search-3432/score.py still RUN.jsonl ...

`lines`: per arm and stop, for each line, how many missions the rule ends (`ends`), how many of
those later gained distance (`wrong`), and the simulator seconds it saves. A still stretch only
ever grows, so the rule fires in it once both its totals reach the line, a step or two later at
most (it counts from the first refusal, this from the last gain).
"""
import json
import sys
from collections import defaultdict

SECONDS, REFUSED = (10, 20, 30, 45, 60, 90, 120), (5, 10, 20)


def rows(paths):
    return [json.loads(x) for p in paths for x in open(p)]


def by_arm(rs):
    out = defaultdict(list)
    for r in rs:
        out[r["arm"], r["cm"]].append(r)
    return out


def fires(r, s, k):
    """The first still stretch the line (s, k) ends the mission in, or None."""
    return next((x for x in r["still"] if x["s"] >= s and x["refused"] >= k), None)


def lines(rs):
    for (arm, cm), ms in sorted(by_arm(rs).items()):
        print(f"{arm} {cm} cm: {len(ms)} missions, outcomes",
              {o: sum(m["outcome"] == o for m in ms) for o in sorted({m["outcome"] for m in ms})})
        for s in SECONDS:
            for k in REFUSED:
                hit = [(m, f) for m in ms if (f := fires(m, s, k))]
                if hit:
                    wrong = [m for m, f in hit if f["later"] or m["outcome"] in ("found", "room_reached")]
                    print(f"  {s:4} s {k:3} refused: ends {len(hit)}, wrong {len(wrong)}, saves "
                          f"{sum(m['sim_s'] - f['at_s'] - s for m, f in hit):.0f} s")


def still(rs):
    for r in rs:
        big = [x for x in r["still"] if x["s"] >= 10 or x["refused"] >= 10]
        if big:
            print(r["arm"], r["cm"], r["set"], r["row"], r["house"], r["outcome"], r["sim_s"], r["metres"],
                  [(x["at_s"], x["s"], x["refused"], x["headings"], x["later"], (x["last"] or "")[:60]) for x in big])


if __name__ == "__main__":
    {"lines": lines, "still": still}[sys.argv[1]](rows(sys.argv[2:]))
