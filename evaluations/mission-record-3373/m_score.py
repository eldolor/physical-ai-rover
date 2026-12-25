# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.373.M: the board's rows into m.json, by the section's rule.

    python evaluations/mission-record-3373/m_score.py <rows.jsonl> [--out m.json]

A pair counts when both its runs are valid. A pair run again (runs named
`<run>r`) stands in the first one's place, and every run stays in the file."""

import argparse
import json
import math
import statistics
from pathlib import Path

BAR_PCT = 10.0
T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262}
# Student's t, two-sided 95%, by degrees of freedom


def interval(values: list, digits: int = 1) -> dict:
    mean = statistics.mean(values)
    half = (T95[len(values) - 1] * statistics.stdev(values) / math.sqrt(len(values))
            if len(values) > 1 else None)
    return {"each": [round(v, digits) for v in values], "mean": round(mean, digits),
            "ci95": None if half is None else [round(mean - half, digits), round(mean + half, digits)]}


def finished(rows: list) -> list:
    """One row a run: its `ended`, or its `started` alone when it was cut."""
    runs = {}
    for r in rows:
        runs[r["run"]] = {**r, "valid": bool(r.get("valid"))}
    return list(runs.values())


def pairs(runs: list) -> tuple:
    """(the pairs that count, by arm; how many were run again; left out)."""
    kept, again, out = [], 0, 0
    for n in sorted({r["pair"] for r in runs}):
        mine = [r for r in runs if r["pair"] == n]
        second = [r for r in mine if r["run"].endswith("r")]
        again += bool(second)
        two = {r["arm"]: r for r in (second or mine)}
        if len(two) == 2 and all(r["valid"] for r in two.values()):
            kept.append(two)
        else:
            out += 1
    return kept, again, out


def score(runs: list) -> dict:
    kept, again, out = pairs(runs)
    if not kept:
        return {"pairs": 0, "pairs_run_again": again, "pairs_left_out": out, "met": False}
    at = {q: {a: [p[a]["tick_time_s"][q] for p in kept] for a in ("base", "branch")}
          for q in ("p50", "p90")}
    mean = {q: {a: statistics.mean(v) for a, v in arms.items()} for q, arms in at.items()}
    rise = 100 * (mean["p90"]["branch"] / mean["p90"]["base"] - 1)
    late = sum(p["branch"]["wheel_late_ticks"] for p in kept)
    both = list(zip(at["p90"]["branch"], at["p90"]["base"]))
    return {"pairs": len(kept), "pairs_run_again": again, "pairs_left_out": out,
            "p90_mean_s": {a: round(v, 4) for a, v in mean["p90"].items()},
            "p50_mean_s": {a: round(v, 4) for a, v in mean["p50"].items()},
            "p90_rise_pct": round(rise, 1),
            "late_ticks": {a: sum(p[a]["wheel_late_ticks"] for p in kept) for a in ("base", "branch")},
            "met": rise <= BAR_PCT and late <= sum(p["base"]["wheel_late_ticks"] for p in kept),
            "paired_rise_pct": interval([100 * (b / a - 1) for b, a in both]),
            "paired_rise_ms": interval([1000 * (b - a) for b, a in both]),
            "mb_per_min": {a: round(statistics.mean(p[a]["mb_per_min"] for p in kept), 3)
                           for a in ("base", "branch")}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("rows", type=Path)
    ap.add_argument("--out", type=Path, default=Path(__file__).with_name("m.json"))
    args = ap.parse_args()
    rows = [json.loads(x) for x in args.rows.read_text().splitlines() if x.strip()]
    runs = [r for r in finished(rows) if r["pair"]]             # pair 0: the harness check
    out = {"source": "the Jetson board on the bench, 15 W, a simulated body, home_first_floor, "
                     "red backpack, CLOUD=off, VLM=none, perception loop at 4 Hz, recording on "
                     "in both arms", "bar_pct": BAR_PCT,
           **{p: score([r for r in runs if r["policy"] == p]) for p in ("explore", "tiered")},
           "harness_check": [r for r in finished(rows) if not r["pair"]], "runs": runs}
    args.out.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({p: out[p] for p in ("explore", "tiered")}, indent=1))


if __name__ == "__main__":
    main()
