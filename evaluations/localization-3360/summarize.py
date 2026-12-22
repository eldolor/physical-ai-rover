# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
python evaluations/localization-3360/summarize.py OUT.json RUN.json [RUN.json ...]

3.360.A's criteria 1 and 2, judged from run_sim.py's per-run JSON the same
way every time, into one record of numbers.

Criterion 1: every soak run's tape half met (`criterion_1_tape`), on both
houses, and every `jumps` run's detector found each of 3.38's truth jumps
with no extra. Criterion 2: a home_first_floor soak of at least 60 minutes
and at least 6 checks whose report has every one of criteria 3-7's fields.
"""

import json
import sys

REPORT_KEYS = {"criterion_3": ("checks", "span_min", "max_error_m", "max_heading_deg",
                               "slope_cm_per_h", "met"),
               "criterion_4": ("jumps", "steps_over_0_2_m", "met"),
               "criterion_5": ("met",),
               "criterion_6": ("distance_m", "rooms", "missions", "contact_samples", "met"),
               "criterion_7": ("pose_delay_p50_ms", "pose_delay_p90_ms", "ros_cpu_pct_mean")}


def complete(rep):
    """Every field of B's report is present and none of criterion 7's is empty."""
    missing = [f"{c}.{k}" for c, ks in REPORT_KEYS.items() for k in ks if k not in rep.get(c, {})]
    empty = [f"criterion_7.{k}" for k in REPORT_KEYS["criterion_7"]
             if rep.get("criterion_7", {}).get(k) is None]
    return missing + empty


def judge(runs):
    soaks = [r for r in runs if r["mode"] == "soak"]
    jumps = [r for r in runs if r["mode"] == "jumps"]
    houses = {r["house"] for r in soaks}
    tape_rows = [row for r in soaks for row in r["criterion_1_tape"]["rows"]]
    j_truth = sum(len(r["jumps_vs_truth"]["truth_jumps"]) for r in jumps)
    j_missed = sum(len(r["jumps_vs_truth"]["missed"]) for r in jumps)
    j_extra = sum(len(r["jumps_vs_truth"]["extra"]) for r in jumps)
    c1 = {"houses": sorted(houses), "checks": len(tape_rows),
          "checks_out_of_bar": sum(not x["ok"] for x in tape_rows),
          "max_d_pos_cm": max((x["d_pos_cm"] for x in tape_rows), default=None),
          "max_d_head_deg": max((x["d_head_deg"] for x in tape_rows), default=None),
          "jump_runs": len(jumps), "truth_jumps": j_truth, "missed": j_missed, "extra": j_extra}
    original = "evaluations/slam-339/slam-original.yaml"
    valid = [r for r in jumps if r.get("slam") == original and r.get("start") == 200
             and r["jumps_vs_truth"].get("coverage", 0) >= 0.9]
    c1["jump_runs_valid"] = len(valid)
    # The reading of 2026-12-22: with no truth jump in the three runs the half
    # is judged as written, and the record says it had nothing to find.
    c1["nothing_to_find"] = j_truth == 0
    c1["met"] = (houses >= {"scaled_house", "home_first_floor"} and c1["checks"] > 0
                 and c1["checks_out_of_bar"] == 0 and len(valid) >= 3
                 and j_missed == 0 and j_extra == 0)
    dry = [r for r in soaks if r["house"] == "home_first_floor"]
    c2 = []
    for r in dry:
        rep = r["report"]
        gaps = complete(rep)
        c2.append({"minutes": rep["criterion_3"]["span_min"], "checks": rep["criterion_3"]["checks"],
                   "missing": gaps,
                   "met": rep["criterion_3"]["span_min"] >= 60 and rep["criterion_3"]["checks"] >= 6
                   and not gaps})
    return {"criterion_1": c1, "criterion_2": {"runs": c2, "met": bool(c2) and all(x["met"] for x in c2)}}


def main():
    out, paths = sys.argv[1], sys.argv[2:]
    runs = [json.load(open(p)) for p in paths]
    rec = {"section": "3.360.A", "source": "simulator, the desktop",
           "verdicts": judge(runs), "runs": runs}
    json.dump(rec, open(out, "w"), indent=1)
    print(json.dumps(rec["verdicts"], indent=1))


if __name__ == "__main__":
    main()
