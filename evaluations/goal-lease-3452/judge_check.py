# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.452: the judge of `count.py` fed made-up rows. The good set passes all nine bars; each bad
row, one change to it, fails its bar and is seen by the exit code's rule.

    python evaluations/goal-lease-3452/judge_check.py
"""
import copy
import importlib.util
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location("count_3452", Path(__file__).with_name("count.py"))
count = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(count)
WANT = [k for part in count.plan() for k in part]
LAPSED = {"lapses": 1, "latch": {"by": "brain", "lapsed": True}}


def good(bar, arm, cell, run):
    r = {"bar": bar, "arm": arm, "cell": cell, "run": run, "voids": 0, "lapses": 0, "latch": None}
    if cell == "killed":
        late = {"driven_after_taken_s": 11.9, "goal_live": True} if arm == "dev" else {
            "driven_after_taken_s": 0.1, "goal_live": False, **LAPSED}
        return {**r, "asked_after_taken": 2, **late}
    if cell == "running":
        return {**r, "live_at_home": True, "longest_drive_gap_s": 0.1, "return": "returning", "watched_s": 31.9,
                "longest_gap_s": 0.26, "releases": 0, "goals_leased": [True, True]}
    if cell.startswith("next"):
        n = 0 if (arm, cell) == ("branch", "next-live") else 1
        return {**r, "let_go": n, "let_go_after_taken_s": 0.01 if n else None, "same_place": True, "leased": True,
                "goal_live": arm == "branch", "cancels_after": 0 if arm == "branch" else 1}
    r.update(lease_over_s=0.004, last_drive_s=-0.02, goal_live=False, canceled=True, clear_last=cell == "a-slow-marks",
             stop_at_s=0.002, dropped={"lost-one": 1, "lost-all": 3}.get(cell, 0),
             post_out_at_end=bool({"inflight", "first"} & set(count.CELLS[cell][1])))
    if bar in (2, 3):
        r.update(lease_over_s=2.0, last_drive_s=2.0)
    if cell == "lost-all":
        r.update(lease_over_s=0.8, last_drive_s=0.6, **LAPSED)
    return r


BAD = [     # (the bar, the arm, the cell, what is wrong)
    (1, "branch", "a-hang", {"last_drive_s": 0.6}),
    (1, "branch", "a-hang", {"lease_over_s": None}),
    (1, "branch", "a-hang", LAPSED),
    (1, "branch", "lost-all", {"last_drive_s": 1.6}),
    (1, "branch", "lost-all", {"dropped": 0}),
    (1, "branch", "lost-one", {"dropped": 0}),
    (1, "branch", "first-late-answer", {"post_out_at_end": False}),
    (1, "branch", "e-lost-answer", {"post_out_at_end": False}),
    (2, "dev", "a-hang", {"last_drive_s": 0.4}),        # the lease ended late; nav2 never drove
    (2, "dev", "c-goal-lock", {"post_out_at_end": False}),
    (3, "release-last", "a-hang", {"lease_over_s": 0.1, "last_drive_s": 0.1, **LAPSED}),
    (3, "no-retired-ids", "e-lost-answer", {"lease_over_s": 0.1, "last_drive_s": 0.1}),
    (3, "no-retired-ids", "e-lost-answer", {"lease_over_s": 0.1, "last_drive_s": 0.1, "lapses": 1}),
    (4, "branch", "normal", {"last_drive_s": 0.6}),
    (4, "branch", "normal", {"canceled": False}),
    (4, "branch", "normal", {"lease_over_s": None}),
    (5, "branch", "next-live", {"goal_live": False}),
    (5, "branch", "next-live", {"cancels_after": 1}),
    (5, "branch", "next-inflight", {"let_go": 0, "let_go_after_taken_s": None}),
    (5, "branch", "next-inflight", {"let_go_after_taken_s": -0.5}),
    (5, "cancel-as-before", "next-live", {"goal_live": True}),
    (5, "cancel-as-before", "next-live", {"let_go": 0, "let_go_after_taken_s": None}),
    (6, "branch", "running", {"longest_gap_s": 1.1}),
    (6, "branch", "running", {"live_at_home": False}),
    (6, "branch", "running", {"longest_drive_gap_s": 1.1}),
    (6, "branch", "running", {"goals_leased": [True, False]}),
    (7, "branch", "normal", {"stop_at_s": None}),
    (8, "branch", "a-slow-marks", {"clear_last": False}),
    (10, "branch", "killed", {"asked_after_taken": 0, "driven_after_taken_s": 0.0}),
    (10, "branch", "killed", {"driven_after_taken_s": 0.6}),
    (10, "dev", "killed", {"driven_after_taken_s": 0.0}),
    (10, "dev", "killed", {"goal_live": False}),
]


def check():
    rows = [good(*k) for k in WANT]
    ok, missing, bad = count.judge(rows, WANT)
    wrong = [] if len(ok) == 9 and all(ok.values()) and not missing and not bad else [("the good rows", ok)]
    for bar, arm, cell, change in BAD:
        some = copy.deepcopy(rows)
        next(r for r in some if (r["arm"], r["cell"]) == (arm, cell)).update(change)
        fails = [b for b in range(1, 11) if b != 9 and not count.judge(some, WANT)[0].get(b)]
        print(f"bar {bar}, {arm} {cell} {change}: fails {fails}")
        if bar not in fails:
            wrong.append((bar, arm, cell, change))
    slow = copy.deepcopy(rows)          # bar 7 is a median: every Stop of the branch late
    for r in slow:
        if (r["arm"], r["cell"]) == ("branch", "normal"):
            r["stop_at_s"] = 0.05
    if count.judge(slow, WANT)[0][7]:
        wrong.append((7, "a late Stop"))
    for r, name in ((None, "missing"), ({"void": "x"}, "void"), ({"broken": "x"}, "broken")):
        some = rows[1:] + ([{**{k: rows[0][k] for k in ("bar", "arm", "cell", "run")}, **r}] if r else [])
        _ok, missing, bad = count.judge(some, WANT)
        if not (missing or bad):
            wrong.append(name)
    return wrong


if __name__ == "__main__":
    wrong = check()
    print("not caught:", wrong or "none")
    sys.exit(bool(wrong))
