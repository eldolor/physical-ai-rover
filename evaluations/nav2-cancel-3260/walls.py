# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.D: wall stretches of nav2's refused twists in live logs, by goal.

    python evaluations/nav2-cancel-3260/walls.py <log dir> [<log dir> ...] [> out.json]

For each log dir (`explore_robot.log`/`explore_brain.log`, plain or `.gz`):
the `refused (safety_distance) for ros` lines split into stretches (one
source tag, no gap over `VETO_GAP_S`: `stretches.py`), each wall stretch
(`depth_grid`, `scan_footprint`, `floor_band`) placed under the nav2 goal it
fell in (`goal_sent` .. `goal_ended` in the brain log) with that goal's end,
moved metres and the heading at its send and end. D5: each wall stretch is
replayed offline through the server's `VetoRun.refused` (the log has no
heading and no `halted`, so halted False: the replay can
under-count, never over-count), with when its run first read
`for_s >= VETO_STALL_S`.
"""

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import stretches as S  # noqa: E402
from brain.explore import VETO_STALL_S  # noqa: E402
from robot.veto_run import WALL_TAGS, VetoRun  # noqa: E402
EVENT = re.compile(r"^(\d+\.\d+) INFO explore (?:mission=\S+ )?explore (\{.*\})\s*$")


def wall_tag(detail):
    """A translation clause zeroed at a wall ("forward|reverse clamped: ...
    (<wall>)"); a turn clause or a drop source is not one."""
    for clause in (detail or "").split(";"):
        c = clause.strip()
        if c.startswith(("forward clamped:", "reverse clamped:")) and S.source_tag(c) in WALL_TAGS:
            return S.source_tag(c)
    return None


def goals(log_dir):
    out, cur = [], None
    with S._open(os.path.join(log_dir, "explore_brain.log")) as f:
        for line in f:
            m = EVENT.match(line.rstrip("\n"))
            if not m:
                continue
            try:
                e = json.loads(m.group(2))
            except ValueError:
                continue
            at = float(m.group(1))
            if e.get("event") == "goal_sent":
                cur = {"sent": at, "goal": e.get("goal"), "heading_sent": (e.get("pose") or [0, 0, None])[2]}
            elif e.get("event") == "goal_ended" and cur is not None:
                cur.update(ended=at, state=e.get("state"), moved_m=e.get("moved_m"),
                           heading_end=(e.get("pose") or [0, 0, None])[2])
                out.append(cur)
                cur = None
    return out


def replay(items):
    """(refusal index, seconds in) at which `VetoRun.refused` first reads
    `for_s >= VETO_STALL_S` over one stretch, or None."""
    run = VetoRun()
    t0 = items[0][0]
    for i, (t, detail) in enumerate(items, 1):
        run.refused(t, detail, False)
        snap = run.snapshot(t)
        if snap and snap["for_s"] >= VETO_STALL_S:
            return i, round(t - t0, 2)
    return None


def score(log_dir):
    gs = goals(log_dir)
    rows = []
    # Grouped by the wall clause's own tag, not the detail's first (review:
    # a tilt clause first would key it otherwise and drop it).
    groups, open_ = [], {}
    for t, d in S.refusals(log_dir):
        tag = wall_tag(d)
        if not tag:
            continue
        cur = open_.get(tag)
        if cur is not None and t - cur[1][-1][0] <= S.VETO_GAP_S:
            cur[1].append((t, d))
        else:
            open_[tag] = (tag, [(t, d)])
            groups.append(open_[tag])
    for tag, items in groups:
        t0, t1 = items[0][0], items[-1][0]
        g = next((g for g in gs if g["sent"] <= t0 <= g["ended"]), None)
        rows.append({"tag": tag, "start": t0, "length_s": round(t1 - t0, 2), "n": len(items),
                     "goal": None if g is None else {k: g[k] for k in (
                         "goal", "state", "moved_m", "heading_sent", "heading_end")},
                     "replay_fires_at": replay(items)})
    under = [r for r in rows if r["goal"] is not None]
    over3 = [r for r in under if r["length_s"] > VETO_STALL_S]
    return {"log_dir": log_dir, "goals": len(gs),
            "goal_ends": {s: sum(g["state"] == s for g in gs) for s in sorted({g["state"] for g in gs})},
            "wall_stretches": len(rows), "under_goal": len(under),
            "under_goal_over_3s": len(over3),
            "over_3s_succeeded": sum(r["goal"]["state"] == "succeeded" for r in over3),
            "over_3s_press_s": round(sum(r["length_s"] for r in over3), 1),
            "stretches": rows}


if __name__ == "__main__":
    print(json.dumps([score(d) for d in sys.argv[1:]], indent=1))
