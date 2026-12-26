# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.385.F's smoke bars S1 to S3, read from the logs in <out>. Exit 1 on any miss."""
import json
import re
import sys
from pathlib import Path

out = Path(sys.argv[1])
bars = {}
s1 = (out / "s1/run-1.log").read_text()
bars["S1 33 passed, 0 failed, 0 skipped"] = bool(re.search(r"=+ 33 passed in ", (s1.strip().splitlines() or [""])[-1]))
goals, nav, unreachable, preempt = [], {}, {}, {}
for line in (out / "s2/run-1.log").read_text().splitlines():
    if line.startswith('{"goal"'):
        goals.append(json.loads(line))
    for name, box in (("nav stats ", nav), ("unreachable ", unreachable), ("preempt ", preempt)):
        if line.startswith(name):
            box.update(json.loads(line[len(name):]))
bars["S2 6 of 6 within 0.20 m"] = len(goals) == 6 and all(
    g["state"] == "succeeded" and g.get("end_error_m", 99) <= 0.20 for g in goals)
bars["S2 closest at least 0.10 m"] = bool(goals) and min(g.get("min_clearance_m") or 0 for g in goals) >= 0.10
bars["S2 at most 1 reversal per meter"] = bool(nav) and nav["reversals"] <= nav["metres"]
bars["S2 unreachable aborted within 60 s"] = unreachable.get("state") == "aborted" and unreachable.get("seconds", 99) <= 60
bars["S2 tap cancels within 1 s"] = bool(preempt.get("tap_executed")) and \
    (preempt.get("seconds_from_tap_sent_to_canceled") or 99) <= 1.0
for s in ("s1", "s2"):
    health = (out / s / "health-1.log").read_text()
    bars[f"{s}: scaled_house, fork firmware"] = bool(
        re.search(r'"sim_map": *"scaled_house"', health) and re.search(r'"fork_firmware": *true', health))
    m = re.search(r"^wheel_loop (\{.*\})$", health, re.M)
    w = json.loads(m.group(1)) if m else {}
    bars[f"S3 {s}: 0 late of {w.get('moving_ticks')}"] = w.get("late_ticks") == 0 and w.get("moving_ticks", 0) > 0
for name, met in bars.items():
    print("MET   " if met else "MISSED", name)
print("goals", [(g.get("end_error_m"), g.get("min_clearance_m")) for g in goals], "nav", nav, "unreachable", unreachable,
      "preempt", preempt)
sys.exit(0 if all(bars.values()) else 1)
