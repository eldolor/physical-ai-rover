#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.L: which recorded planner routes enter a keepout disc they were given?

    python evaluations/lip-mark-3260l/disc_check.py

Reads rows only: `l7-paths.json.gz` with `l7-stops.json`, and 3.260.K's and the
edge cases' `planner-paths.json.gz` (each case with its start, discs and path,
metres, y up). `service/slam/probe/lip_probe.py` may leave a disc more than
about 0.5 m from the robot undrawn. A disc left out can change only a route
that enters it, since a disc adds cost in its own cells and nowhere else.
A route may enter by up to 3.5 cm, half a 5 cm cell's diagonal, with the disc drawn.
"""
import gzip
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent


def entry(start, discs, path):
    """(deepest entry m, nearest entry point's distance from the start along x or y) or None."""
    got = []
    for a, b in zip(path, path[1:]):
        n = max(1, math.ceil(math.dist(a, b) / 0.02))
        for k in range(n + 1):
            t = (a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n)
            got += [(r - math.dist((x, y), t), max(abs(t[0] - start[0]), abs(t[1] - start[1])))
                    for x, y, r in discs if math.dist((x, y), t) < r]
    return (round(max(g[0] for g in got), 3), round(min(g[1] for g in got), 2)) if got else None


def main():
    import l7                                       # its layouts, for the flip of y
    res = {r["id"]: r for r in json.loads(gzip.open(HERE / "l7-paths.json.gz").read())}
    rows = {(r["stop"], r["goal"]): r for r in map(json.loads, open(HERE / "l7-rows.jsonl"))}
    print("L7, marked: stop, goal, deepest entry m, from the start m, clear of the drop")
    for i, s in enumerate(json.loads((HERE / "l7-stops.json").read_text())["stops"]):
        lay, _ = l7.rows_of(s)
        for g in range(4):
            path = [(x, l7.route.flip(lay, y)) for x, y in res[f"{i}|{g}|marked"]["path"]]
            e = entry(s["next_from"], l7.drawn(s), path)
            if e:
                m = rows[(i, g)]["marked"]
                print(" ", i, g, *e, m["plan"] and m["near_m"] >= l7.route.CLEAR_M)
    arms = {}
    for c in json.loads(gzip.open(HERE / "planner-paths.json.gz").read()):
        if c["discs"]:
            a = arms.setdefault((c["set"], c["id"].split("|", 1)[1]), [0, 0, []])
            a[0] += 1
            a[1] += any(max(abs(x - c["start"][0]), abs(y - c["start"][1])) + r > 0.5 for x, y, r in c["discs"])
            e = entry(c["start"], c["discs"], c["path"])
            a[2] += [(c["id"].split("|")[0], *e)] if e else []
    print("K and the edge cases: set, arm: cases, with a disc reaching past 0.5 m, routes that enter one")
    for k, v in arms.items():
        print(" ", *k, *v)


if __name__ == "__main__":
    main()
