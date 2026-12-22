# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tight-home-3228c/score.py -- 3.228.C step 3's record per nook,
from `run_nooks.py`'s `nook-<k>.json` and each stack's logs.

    python evaluations/tight-home-3228c/score.py <out_dir> <score.json>

The trip-home window is the measured survey's, from its "returning to the
dock" line to its "mission ended" line in the brain's log. In it:
* the brain's own REVERSE refusals, by source (`WARNING safety ... Blocked
  REVERSE ... (source)` in the brain's log), and the astern_occluded ones it
  passed to the robot server;
* the robot server's refusals of the brain's REVERSEs (`refused (...) for
  brain` with a REVERSE in the robot server's log), by source;
* the server's retrace passes: straight REVERSE verbs through ROS that moved
  (`ros_drive` `verb target=-0.3*k final=...`; a straight verb's target is a
  whole number of 0.30 m moves, a turn's is radians), and their meters;
* nav2's results from the container log: plans that failed (and from where),
  goals succeeded and failed, the controller's collision-ahead and patience
  lines, and recoveries.
"""

import glob
import gzip
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

TS = re.compile(r"^(\d{10}\.\d+) ")
ROS_TS = re.compile(r"\[(\d{10}\.\d+)\]")


def lines(path):
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", errors="replace") as f:
        return f.read().splitlines()


def stamped(path):
    out = []
    for ln in lines(path):
        m = TS.match(ln)
        if m:
            out.append((float(m.group(1)), ln))
    return out


def window(brain):
    """The measured survey's trip home: (mission id, t0, t1)."""
    mid = None
    for _t, ln in brain:
        if re.search(r"resumed: .* let go after ", ln):
            mid = re.search(r"mission=(\S+)", ln).group(1)
    if mid is None:
        return None, None, None
    t0 = t1 = None
    for t, ln in brain:
        if f"mission={mid}" not in ln:
            continue
        if t0 is None and "returning to the dock" in ln:
            t0 = t
        if "mission ended" in ln:
            t1 = t
    return mid, t0, t1


def source(text):
    """A refusal's source: the clearance's "min=Ncm (source)" (review: a
    line-up's or a diagnosis's parentheses come later), else a line-up
    refusal by name, else the first "(...)"."""
    m = re.search(r"min=[\d.]+cm \(([^()]*)\)", text)
    if m:
        return m.group(1)
    if "line-up" in text:
        return "line-up refused"
    found = re.findall(r"\(([^()]*)\)", text.split(" [", 1)[0])
    return found[0] if found else text[:60]


def straight(target):
    """A straight verb: a whole number of 0.30 m moves, at most three (a
    turn's radians that land near a multiple of 0.30 are not that close)."""
    k = target / 0.30
    return abs(k - round(k)) < 1e-3 and 0 < abs(round(k)) <= 3


def score_one(rec):
    run = Path(rec["run_dir"])
    brain = stamped(run / "explore_brain.log")
    robot = stamped(run / "explore_robot.log")
    mid, t0, t1 = window(brain)
    out = {"nook": rec["nook"], "cell": rec["cell"], "dir": rec["dir"], "valid": rec["valid"],
           "invalid_why": rec.get("invalid_why"), "drive_in": rec["drive_in"].get("way")}
    ret = (rec.get("status") or {}).get("return") or {}
    out.update({"outcome": ret.get("state"), "reason": ret.get("reason"), "escapes": ret.get("escapes"),
                "metres": ret.get("metres"), "trip_s": ret.get("elapsed_s"), "reversals": ret.get("reversals"),
                "end_err_m": rec.get("end_err_m"), "start_to_house_dock_m": rec.get("start_to_house_dock_m"),
                "load_before": [round(x, 2) for x in rec["load_before"]],
                "map_survey": {"outcome": (rec.get("map_survey") or {}).get("outcome"),
                               "return": ((rec.get("map_survey") or {}).get("return") or {}).get("state")}})
    lg, ct = rec.get("let_go_truth"), rec.get("centre")
    if lg and ct:
        out["let_go_from_nook_centre_m"] = round(math.hypot(lg[0] - ct[0], lg[1] - ct[1]), 3)
    if rec["valid"] and (rec.get("start") or {}).get("status") != 200:
        out["valid"], out["invalid_why"] = False, "the measured survey did not start"
    if t0 is None:
        if out["valid"]:
            out["valid"], out["invalid_why"] = False, "the measured survey's trip home never started"
        return out
    t1 = t1 if t1 is not None else math.inf
    inside = lambda t: t0 - 0.5 <= t <= t1 + 0.5          # noqa: E731
    out["window_s"] = round(t1 - t0, 1) if t1 != math.inf else None
    brain_refused = Counter(source(ln) for t, ln in brain
                            if inside(t) and " WARNING safety " in ln and "Blocked REVERSE" in ln)
    passed = sum(1 for t, ln in brain if inside(t) and "astern_occluded here: passed to the robot server" in ln)
    server_refused = Counter()
    for t, ln in robot:
        if inside(t) and "for brain:" in ln and "refused (" in ln and re.search(r"REVERSE|reverse", ln):
            detail = ln.split("for brain:", 1)[1]
            server_refused["stopped through ROS" if "through ROS" in detail else source(detail)] += 1
    passes, metres = 0, 0.0
    for t, ln in robot:
        m = re.search(r"verb target=(-?\d+\.\d+) final=(-?\d+\.\d+)", ln)
        if inside(t) and m:
            target, final = float(m.group(1)), float(m.group(2))
            if target < 0 and straight(target) and final < -0.005:
                passes += 1
                metres += -final
    ros = Counter()
    plan_from = []
    for path in glob.glob(str(run / "explore_ros_*.log")):
        for ln in lines(path):
            m = ROS_TS.search(ln)
            if not m or not inside(float(m.group(1))):
                continue
            if "failed to plan from" in ln:
                ros["plan_failed"] += 1
                f = re.search(r"from \(([^)]*)\)", ln)
                if f:
                    plan_from.append(f.group(1))
            for key, pat in (("goal_succeeded", "[bt_navigator]: Goal succeeded"),
                             ("goal_failed", "[bt_navigator]: Goal failed"),
                             ("collision_ahead", "detected collision ahead"),
                             ("controller_patience", "Controller patience exceeded"),
                             ("follow_path_aborted", "[follow_path] [ActionServer] Aborting"),
                             ("spin", "Running spin"), ("spin_failed", "spin failed"),
                             ("backup", "Running backup"), ("backup_failed", "backup failed"),
                             ("wheels_unreachable", "failed (1 in a row)")):
                if pat in ln:
                    ros[key] += 1
    out.update({"mission": mid, "brain_reverse_refused": dict(brain_refused),
                "brain_passed_astern_occluded": passed, "server_reverse_refused": dict(server_refused),
                "retrace_passes": passes, "retrace_m": round(metres, 3), "nav2": dict(ros),
                "plan_failed_from": sorted(set(plan_from))})
    return out


def main(argv):
    out_dir, dest = Path(argv[1]), Path(argv[2])
    rows = [score_one(json.loads(p.read_text()))
            for p in sorted((q for q in out_dir.glob("nook-*.json") if "attempt" not in q.name), key=lambda p: int(p.stem.split("-")[1]))]
    valid = [r for r in rows if r["valid"]][:10]      # the bar is over the first 10 valid
    docked = [r for r in valid if r["outcome"] == "docked"]
    verdict = {"valid": len(valid), "docked": len(docked),
               "share": round(len(docked) / len(valid), 3) if valid else None,
               "bar": "B1: docked from the nook in >= 80 % of 10",
               "met": len(valid) >= 10 and len(docked) >= 0.8 * len(valid)}
    dest.write_text(json.dumps({"verdict": verdict, "rows": rows}, indent=1))
    print(json.dumps(verdict))
    for r in rows:
        print(r["nook"], r["valid"], r["outcome"], r.get("escapes"), r.get("retrace_passes"),
              r.get("brain_reverse_refused"), r.get("server_reverse_refused"), r.get("nav2"))


if __name__ == "__main__":
    main(sys.argv)
