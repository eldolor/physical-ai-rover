# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.373.I: whose cost is recording's tick p90, this step's or its base's?

    python evaluations/mission-record-3373/i_cost.py --base <tree> --records <dir>
        [--rounds 12 --out i-cost-12.json]

`i_live.py`'s finds on two trees of this repo, the base (`git archive
3d50aea5c`) and this one, recording on and off in each: one find an arm a
round, the order reversed every round. Timed, so the caller holds the
desktop's exclusive lock. Writes tick times only. `paired()` is the section's
rule: per-round differences and their 95% t intervals.
"""

import argparse
import json
import math
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import c1          # noqa: E402

TARGETS = ["red backpack", "refrigerator"]
T95 = {5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 11: 2.201}
# Student's t, two-sided 95%, by degrees of freedom


def interval(values: list) -> dict:
    n, mean = len(values), statistics.mean(values)
    half = T95[n - 1] * statistics.stdev(values) / math.sqrt(n) if n - 1 in T95 else None
    return {"n": n, "mean": round(mean, 2),
            "ci95": None if half is None else [round(mean - half, 2), round(mean + half, 2)]}


def paired(runs: list) -> dict:
    """Each round's four finds against each other; a round short of one is left out."""
    rounds = []
    for i in range(0, len(runs), 4):
        p90 = {(r["tree"], r["record_on"]): 1000 * r["tick_time_s"]["p90"]
               for r in runs[i:i + 4] if r.get("tick_time_s")}
        if len(p90) == 4:
            rounds.append(p90)
    cost = {t: [r[t, True] - r[t, False] for r in rounds] for t in ("base", "branch")}
    return {"rounds": len(rounds),
            "branch_on_over_base_on_pct": interval(
                [100 * (r["branch", True] / r["base", True] - 1) for r in rounds]),
            "branch_on_less_base_on_ms": interval(
                [r["branch", True] - r["base", True] for r in rounds]),
            "branch_on_less_off_ms": interval(cost["branch"]),
            "base_on_less_off_ms": interval(cost["base"]),
            "difference_of_differences_ms": interval(
                [a - b for a, b in zip(cost["branch"], cost["base"])])}


def mb_per_min(runs: list) -> dict:
    """Each tree's record bytes over its missions' time, recording on."""
    out = {}
    for tree in ("base", "branch"):
        on = [r for r in runs if r["tree"] == tree and r["record_on"] and r.get("elapsed_s")]
        out[tree] = (round(sum(r["bytes"] for r in on) / 1e6 / (sum(r["elapsed_s"] for r in on) / 60), 3)
                     if on else None)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", type=Path, required=True)
    ap.add_argument("--records", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path(__file__).with_name("i-cost.json"))
    ap.add_argument("--rounds", type=int, default=6)
    args = ap.parse_args()
    trees = {"base": args.base.resolve(), "branch": c1.ROOT}
    arms = [("base", True), ("branch", True), ("branch", False), ("base", False)]
    root = args.records.resolve()
    root.mkdir(parents=True, exist_ok=True)
    runs = []
    for i in range(args.rounds):
        target = TARGETS[i % 2]
        for tree, on in (arms if i % 2 == 0 else arms[::-1]):
            c1.lt.ROOT = trees[tree]
            got = c1.run_tiered("scaled_house", target, root, extra={"record": on})
            row = {"tree": tree, "record_on": on, "target": target,
                   "outcome": got.get("outcome"), "tick_time_s": got.get("tick_time_s"),
                   # 3.373.L: MB a minute with recording on
                   **({k: got.get(k) for k in ("bytes", "elapsed_s")} if on else {})}
            print(json.dumps(row), flush=True)
            runs.append(row)
    out = {"source": "the desktop simulator, scaled_house, tiered, the live local stack",
           "paired": paired(runs), "mb_per_min": mb_per_min(runs), "runs": runs}
    args.out.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out["paired"], indent=1))


if __name__ == "__main__":
    main()
