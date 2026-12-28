# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
The trips home of bar 10's finds, by start (M106, term 3; session management
set the rule on December 28, 2026, before a counted row existed). Bar 10
prints the trips home and does not judge them.

    python evaluations/slowed-line-3447/trips_home.py <seed> <dev.jsonl> <fix.jsonl>

A start's two post timings count as one. Starts with fewer trips docked with
the fix, against starts with more: a two-sided sign test. If the first are
more and p is under 0.05, nothing lands on the bars alone, and it goes to
session management with where each lost robot stopped. Exits 1 then.
"""
import gzip
import json
import sys
from collections import Counter
from math import comb
from pathlib import Path

COUNTED_SEED, COUNTED_STARTS = 3447, 480


def sign_p(k: int, n: int) -> float:
    """Two-sided, exact, at one half."""
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(k, n - k) + 1)) / 2 ** n) if n else 1.0


def read(path, seed, arm):
    data = Path(path).read_bytes()
    head, *rows = (json.loads(x) for x in (gzip.decompress(data) if path.endswith(".gz") else data).splitlines())
    if head.get("seed") != seed or head.get("arm") != f"{arm} find":
        raise SystemExit(f"{path} is of {head}, not seed {seed}, {arm} find")
    keys = [r["key"] for r in rows]
    if len(keys) != len(set(keys)):
        raise SystemExit(f"{path} holds a run twice")
    return {k: v for k, v in head.items() if k != "arm"}, {r["key"]: r for r in rows}


def main(seed, dev_path, fix_path) -> bool:
    (h1, dev), (h2, fix) = read(dev_path, seed, "dev"), read(fix_path, seed, "fix")
    if h1 != h2 or dev.keys() != fix.keys():
        raise SystemExit("the two files are not of the same runs")
    starts = sorted({k[:-2] for k in dev})
    if not starts or {f"{s}/{t}" for s in starts for t in "ab"} != dev.keys():
        raise SystemExit("a start without both its timings")
    if seed == COUNTED_SEED and len(starts) != COUNTED_STARTS:
        raise SystemExit(f"{len(starts)} starts of {COUNTED_STARTS}: nothing is judged")
    docked = {n: Counter(k[:-2] for k, r in rows.items() if r["row"]["return"] == "docked")
              for n, rows in (("dev", dev), ("fix", fix))}
    fewer = [s for s in starts if docked["fix"][s] < docked["dev"][s]]
    more = [s for s in starts if docked["fix"][s] > docked["dev"][s]]
    p = sign_p(len(fewer), len(fewer) + len(more))
    ok = not (len(fewer) > len(more) and p < 0.05)
    print("the counted seed" if seed == COUNTED_SEED else "a trial, never counts")
    print(f"{len(starts)} starts, trips docked: dev {sum(docked['dev'].values())}, fix {sum(docked['fix'].values())} of {len(dev)}")
    print(f"trips home by start: fewer docked with the fix {len(fewer)}, more {len(more)}, the same "
          f"{len(starts) - len(fewer) - len(more)}; two-sided sign test p = {p:.4f}")
    for k in sorted(dev):
        if dev[k]["row"]["return"] == "docked" != fix[k]["row"]["return"]:
            row = fix[k]["row"]
            print("  lost with the fix:", k, row["return"], row.get("return_reason") or row.get("reason"), fix[k]["end"])
    print("trips home:", "nothing to send" if ok else "GOES TO SESSION MANAGEMENT (fewer docked, p under 0.05)")
    return ok


if __name__ == "__main__":
    sys.exit(not main(int(sys.argv[1]), *sys.argv[2:4]))
