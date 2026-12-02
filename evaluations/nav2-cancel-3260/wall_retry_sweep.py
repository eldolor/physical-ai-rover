# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.H S-walls: one retry from another start at a wall-dropped place.

    python evaluations/nav2-cancel-3260/wall_retry_sweep.py C P     # both H arms, each depth arm
    python evaluations/nav2-cancel-3260/wall_retry_sweep.py judge

3.260.D's harness (`walls_sweep.py`: 3.252's 11 houses x 5 starts, survey,
low things, the floor band on, ground-truth coverage and contacts; VettedNav
under the server's "3.260.D" veto rule) through MissionRunner -> explore ->
`robot/safety.py` -> MockRobot, depth arms C (clean) and P
(`SIM_DEPTH_PHANTOM=0.6`, D6's analogue), each under H's arms "before"
(`WALL_RETRY_FROM_M` None, `dev`) and "retry" (`WALL_RETRY_ON_M`, 1.0 m).
Rows go to `wall-retry/<h-arm>-<arm>.json`, never over 3.260.D's `walls/`.
"""

import json
import logging
import os
import sys
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import walls_sweep as ws  # noqa: E402
from brain.explore import WALL_RETRY_ON_M  # noqa: E402

OUT = Path(__file__).with_name("wall-retry")
H_ARMS = {"before": None, "retry": WALL_RETRY_ON_M}


def h_summary(rows):
    ok = [r for r in rows if "error" not in r]
    h = [r["wall_h"] for r in ok]
    return {**ws.summary(rows),
            **{k: sum(x[k] for x in h) for k in ("goals_sent", "goals_succeeded", "wall_presses",
                                                 "held", "retries", "retries_succeeded")},
            "places_over_1_send_after_held": sum(n > 1 for x in h for n in x["sends_after_held"]),
            "limit_sends_unspent": sum(x["limit_sends_unspent"] for x in h),
            "events_cut": sum(r["events_cut"] for r in ok)}


def main(*argv):
    if argv == ("judge",):
        return judge()
    arms = argv
    if not arms or any(a not in ws.ARMS for a in arms):
        raise SystemExit("usage: wall_retry_sweep.py C P   |   wall_retry_sweep.py judge")
    logging.disable(logging.WARNING)
    nf = ws._load("sweep3252", "evaluations/near-field-3252/sweep.py")
    s39 = nf._load("sweep3239", "evaluations/hazard-kit-3239/sweep.py")
    s37 = s39.s37
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = [(h, *st) for h in s37.HOUSES for st in s37.starts(h, s39.SCATTER, s39.SALT)]
    n = int(os.environ.get("WALLS_N", "0")) or len(jobs)
    for arm in arms:
        for h_arm, value in H_ARMS.items():
            if ws.ARMS[arm] is None:
                os.environ.pop("SIM_DEPTH_PHANTOM", None)
            else:
                os.environ["SIM_DEPTH_PHANTOM"] = ws.ARMS[arm]
            tasks = [(arm, "3.260.D", h, x, y, hd, "survey", value) for h, x, y, hd in jobs[:n]]
            t = time.time()
            with Pool(int(os.environ.get("WALLS_PROCS", "4"))) as pool:
                rows = list(pool.imap(ws.run, tasks))
            out = {"what": "3.260.H S-walls", "arm": arm, "h_arm": h_arm, "n": len(tasks),
                   "summary": h_summary(rows), "wall_s": round(time.time() - t), "rows": rows}
            (OUT / f"{h_arm}-{arm}.json").write_text(json.dumps(out) + "\n")
            s = out["summary"]
            print(json.dumps({"arm": arm, "h_arm": h_arm,
                              **{k: s[k] for k in ("runs", "errors", "coverage_mean",
                                                   "low_contacts", "other_contacts", "capped",
                                                   "goals_succeeded", "held", "retries",
                                                   "retries_succeeded",
                                                   "places_over_1_send_after_held",
                                                   "limit_sends_unspent")}}),
                  flush=True)


def judge():
    """H2-H5's S-walls half, per depth arm, the H arms paired."""
    res = {}
    for f in sorted(OUT.glob("*-*.json")):
        d = json.loads(f.read_text())
        res[(d["h_arm"], d["arm"])] = d["summary"]
    out = {}
    for arm in ws.ARMS:
        b, a = res.get(("before", arm)), res.get(("retry", arm))
        if not (b and a):
            continue
        cov_bar = b["coverage_mean"] + (0.010 if arm == "P" else -0.005)
        out[arm] = {
            "coverage_mean": (b["coverage_mean"], a["coverage_mean"]),
            "H4_bar": round(cov_bar, 4), "H4_met": a["coverage_mean"] >= cov_bar,
            "contacts": (b["low_contacts"] + b["other_contacts"],
                         a["low_contacts"] + a["other_contacts"]),
            "H3_met": (a["low_contacts"] + a["other_contacts"]
                       <= b["low_contacts"] + b["other_contacts"]),
            "goals_succeeded": (b["goals_succeeded"], a["goals_succeeded"]),
            "H5_met": a["goals_succeeded"] >= b["goals_succeeded"],
            "capped": (b["capped"], a["capped"]),
            "errors": (b["errors"], a["errors"]),
            "events_cut": (b["events_cut"], a["events_cut"]),
            "held": (b["held"], a["held"]), "retries": a["retries"],
            "retries_succeeded": a["retries_succeeded"],
            "places_over_1_send_after_held": a["places_over_1_send_after_held"],
            "limit_sends_unspent": (b["limit_sends_unspent"], a["limit_sends_unspent"]),
            "H2_met": (a["limit_sends_unspent"] == 0 and a["capped"] <= b["capped"]
                       and a["events_cut"] == 0)}
        if not a["retries"]:
            # The bars: no retry sent, H2/H4/H5 are vacuous, not met (review).
            for k in ("H2_met", "H4_met", "H5_met"):
                out[arm][k] = "vacuous"
    out["retries_all_arms"] = sum(v["retries"] for k, v in out.items() if isinstance(v, dict))
    print(json.dumps(out, indent=1))
    (OUT / "judge.json").write_text(json.dumps(out, indent=1) + "\n")
    return out


if __name__ == "__main__":
    main(*sys.argv[1:])
