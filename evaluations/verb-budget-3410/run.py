# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/verb-budget-3410/run.py -- 3.410 criteria 3 and 4: named nooks
through 3.228.C's harness (`evaluations/tight-home-3228c/run_nooks.py`).

    eval "$(python tools/plan_section.py env)"; export PICAR_ROS_NETWORK=host PICAR_LOCK_PRIORITY=normal
    python evaluations/verb-budget-3410/run.py <out_dir> [nooks=8,0,2,7,9] [stand=3]
    python evaluations/verb-budget-3410/run.py --score <out_dir> <score.json>

`stand` 2 enters from two cells out, as 2026-12-21's runs of these five nooks
did (3.228.C's amendment 4 moved it to three after them; 3.410 amendment 2).

An invalid nook (the drive-in did not reach the mouth) is run again, at most
twice, its earlier record kept as `nook-<k>-attempt<n>.json`. The score reads
each run's logs: every autonomous request's seconds as the robot server
counted them (`... for brain answered in N s`), which held a line-up turn, and
the brain's `POST /action failed` lines -- over the whole stack's life, both
surveys and both trips home, not only the measured trip.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RERUNS = 2
ANSWERED = re.compile(r"(\w+) for (\S+) answered in ([\d.]+)s")


def run(out_dir, wanted, stand=3):
    sys.path.insert(0, str(ROOT / "evaluations" / "tight-home-3228c"))
    import run_nooks as rn
    if stand == 2:
        rn.stand_free = lambda cell: False
    out_dir.mkdir(parents=True, exist_ok=True)
    known = rn.nooks(max(wanted) + 1)
    try:
        for k in wanted:
            for attempt in range(1 + RERUNS):
                rec = rn.one(k, *known[k], out_dir)
                if rec["valid"]:
                    break
                if attempt < RERUNS:
                    (out_dir / f"nook-{k}.json").rename(out_dir / f"nook-{k}-attempt{attempt + 1}.json")
    finally:
        rn.dx._kill_ports()


def score_run(rec):
    run_dir = Path(rec["run_dir"])
    requests, lined = [], 0
    for ln in (run_dir / "explore_robot.log").read_text(errors="replace").splitlines():
        if "REVERSE lined up:" in ln or "REVERSE line-up cut by time" in ln:
            lined += 1
        m = ANSWERED.search(ln)
        if m:
            reverse = m.group(1) == "REVERSE"
            requests.append({"action": m.group(1), "driver": m.group(2), "s": float(m.group(3)),
                             "line_ups": lined if reverse else 0})
            if reverse:
                lined = 0
    brain = (run_dir / "explore_brain.log").read_text(errors="replace")
    failed = [ln for ln in brain.splitlines() if "RobotUnreachable: POST /action" in ln
              or "robot link" in ln and "POST /action failed" in ln]
    ret = (rec.get("status") or {}).get("return") or {}
    with_turn = [q for q in requests if q["line_ups"]]
    return {"nook": rec["nook"], "valid": rec["valid"], "invalid_why": rec.get("invalid_why"),
            "return": ret.get("state"), "reason": ret.get("reason"), "escapes": ret.get("escapes"),
            "trip_s": ret.get("elapsed_s"), "metres": ret.get("metres"), "end_err_m": rec.get("end_err_m"),
            "requests": len(requests), "with_line_up": len(with_turn),
            "line_up_s": [q["s"] for q in with_turn],
            "longest_s": max((q["s"] for q in requests), default=None),
            "post_action_timeouts": sum("timed out" in ln for ln in failed),
            "post_action_other": [ln.split("POST /action failed: ")[-1] for ln in failed
                                  if "timed out" not in ln],
            "hung_up": sum("hung up mid-verb" in ln for ln in
                           (run_dir / "explore_robot.log").read_text(errors="replace").splitlines()),
            "load_before": [round(x, 2) for x in rec["load_before"]], "run_dir": run_dir.name}


def score(out_dir, dest):
    rows = [score_run(json.loads(p.read_text())) for p in sorted(out_dir.glob("nook-*.json"))]
    total = {"stacks": len(rows), "valid": sum(r["valid"] for r in rows),
             "docked": sum(r["return"] == "docked" for r in rows if r["valid"]),
             "requests": sum(r["requests"] for r in rows),
             "with_line_up": sum(r["with_line_up"] for r in rows),
             "longest_s": max((r["longest_s"] or 0.0 for r in rows), default=0.0),
             "post_action_timeouts": sum(r["post_action_timeouts"] for r in rows)}
    Path(dest).write_text(json.dumps({"total": total, "nooks": rows}, indent=1))
    for r in rows:
        print(json.dumps(r))
    print(json.dumps(total))


if __name__ == "__main__":
    if sys.argv[1] == "--score":
        score(Path(sys.argv[2]), sys.argv[3])
    else:
        run(Path(sys.argv[1]), [int(x) for x in (sys.argv[2] if len(sys.argv) > 2 else "8,0,2,7,9").split(",")],
            int(sys.argv[3]) if len(sys.argv) > 3 else 3)
