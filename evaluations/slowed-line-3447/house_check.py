# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
The check of `complex_house` (M107; session management set the rule on
December 28, 2026, before a row of seed 3448 existed). It judges no bar.

    python evaluations/slowed-line-3447/house_check.py <seed> <dev.jsonl> <fix.jsonl>

At seed 3447 the fix docked from fewer starts of `complex_house` and from
more of `home_first_floor`. So the direction is named here, and only
`complex_house` is judged, on new rows: a start's two post timings as one,
starts that lose a trip with the fix against starts that gain one, a
one-sided sign test. More lose than gain and p under 0.05: nothing lands,
and it goes to session management with where each lost robot stopped. Exits 1
then. The other houses are printed for information.
"""
import sys
from collections import Counter
from math import comb

from trips_home import read

ARMS = {"dev": "a08eca813", "fix": "dd40da741"}         # the counted commits, and no other
JUDGED = "complex_house"
STARTS = {"complex_house": 184, "home_first_floor": 184, "scaled_house": 112}


def lose_p(lose: int, gain: int) -> float:
    """One-sided, exact: at least this many of the changed starts lose."""
    n = lose + gain
    return sum(comb(n, i) for i in range(lose, n + 1)) / 2 ** n


def main(seed, dev_path, fix_path) -> bool:
    (h1, dev), (h2, fix) = read(dev_path, seed, "dev"), read(fix_path, seed, "fix")
    whole = {f"find/{h}/{i}/{t}" for h, n in STARTS.items() for i in range(n) for t in "ab"}
    if h1 != h2 or dev.keys() != whole or fix.keys() != whole:
        raise SystemExit(f"not two whole arms of the same runs: dev {len(dev)}, fix {len(fix)}, of {len(whole)}: nothing is judged")
    if {a: h1.get(a) for a in ARMS} != ARMS:
        raise SystemExit(f"rows of {h1}, not of {ARMS}")
    if any(dev[k]["start"] != fix[k]["start"] or dev[k]["timing"] != fix[k]["timing"] for k in whole):
        raise SystemExit("the two arms do not share their starts and timings")
    print("seed 3447, a known answer: it judges nothing here" if seed == 3447 else f"seed {seed}")
    print(f"dev {h1['dev']}, fix {h1['fix']}, files {h1['files']}")
    ok = True
    for house in STARTS:
        at = {a: Counter() for a in ("dev", "fix")}
        for a, rows in (("dev", dev), ("fix", fix)):
            for k, r in rows.items():
                if r["house"] == house and r["row"]["return"] == "docked":
                    at[a][k[:-2]] += 1
        starts = [f"find/{house}/{i}" for i in range(STARTS[house])]
        lose = sum(at["fix"][s] < at["dev"][s] for s in starts)
        gain = sum(at["fix"][s] > at["dev"][s] for s in starts)
        p = lose_p(lose, gain)
        print(f"{house}{' (judged)' if house == JUDGED else ''}: trips docked dev {sum(at['dev'].values())}, fix "
              f"{sum(at['fix'].values())} of {2 * len(starts)}; starts that lose a trip {lose}, gain one {gain}, the same "
              f"{len(starts) - lose - gain}; one-sided sign test p = {p:.4f}")
        if house == JUDGED:
            ok = not (lose > gain and p < 0.05)
    for k in sorted(whole):
        if dev[k]["row"]["return"] == "docked" != fix[k]["row"]["return"]:
            row = fix[k]["row"]
            print("  lost with the fix:", k, row["return"], row.get("return_reason") or row.get("reason"), fix[k]["end"])
    print(f"{JUDGED}:", "passes" if ok else "FAILS (more starts lose a trip than gain one, p under 0.05): GOES TO SESSION MANAGEMENT")
    return ok


if __name__ == "__main__":
    sys.exit(not main(int(sys.argv[1]), *sys.argv[2:4]))
