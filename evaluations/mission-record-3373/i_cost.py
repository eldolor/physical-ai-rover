# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.373.I: whose cost is recording's tick p90, this step's or its base's?

    python evaluations/mission-record-3373/i_cost.py --base <tree> --records <dir>

`i_live.py`'s finds on two trees of this repo, the base (`git archive
3d50aea5c`) and this one, recording on and off in each: six finds an arm,
interleaved, the order reversed every round. Timed, so the caller holds the
desktop's exclusive lock. Writes tick times only.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import c1          # noqa: E402

TARGETS = ["red backpack", "refrigerator"] * 3


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", type=Path, required=True)
    ap.add_argument("--records", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path(__file__).with_name("i-cost.json"))
    args = ap.parse_args()
    trees = {"base": args.base.resolve(), "branch": c1.ROOT}
    arms = [("base", True), ("branch", True), ("branch", False), ("base", False)]
    root = args.records.resolve()
    root.mkdir(parents=True, exist_ok=True)
    runs = []
    for i, target in enumerate(TARGETS):
        for tree, on in (arms if i % 2 == 0 else arms[::-1]):
            c1.lt.ROOT = trees[tree]
            got = c1.run_tiered("scaled_house", target, root, extra={"record": on})
            row = {"tree": tree, "record_on": on, "target": target,
                   "outcome": got.get("outcome"), "tick_time_s": got.get("tick_time_s")}
            print(json.dumps(row), flush=True)
            runs.append(row)
    mean = {}
    for tree, on in arms:
        p90 = [r["tick_time_s"]["p90"] for r in runs if (r["tree"], r["record_on"]) == (tree, on)]
        mean[f"{tree}_{'on' if on else 'off'}"] = round(sum(p90) / len(p90), 4)
    out = {"source": "the desktop simulator, scaled_house, tiered, the live local stack",
           "p90_mean_s": mean,
           "branch_on_over_base_on": round(mean["branch_on"] / mean["base_on"] - 1, 4),
           "base_rise": round(mean["base_on"] / mean["base_off"] - 1, 4),
           "branch_rise": round(mean["branch_on"] / mean["branch_off"] - 1, 4), "runs": runs}
    args.out.write_text(json.dumps(out, indent=1) + "\n")
    print({k: v for k, v in out.items() if k != "runs"})


if __name__ == "__main__":
    main()
