# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.452.B: the judge of `count_b.py` fed made-up rows. The good set passes every bar; each bad
row, one change to it, fails its bar.

    python evaluations/goal-lease-3452/judge_check_b.py
"""
import copy
import importlib.util
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location("count_b_3452", Path(__file__).with_name("count_b.py"))
b = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(b)
WANT = b.plan()
LAPSED = {"lapses": 1, "latch": {"by": "brain", "lapsed": True}}


def good(bar, arm, cell, run):
    r = {"bar": bar, "arm": arm, "cell": cell, "run": run, "code": f"code of {arm}", "voids": 0, "lapses": 0, "latch": None}
    red = arm != "branch"
    if cell == "clean":
        return {**r, "asks": ["GET /slam/pose", "POST /goal"], "accepted": True, "leased": True, "answer_s": 0.01,
                "last_drive_after_end_s": -0.02, "goal_live": False}
    if cell.startswith("resend"):
        return {**r, "first_taken": cell != "resend-503", "again_s": 0.45, "leased": True, "driven_s": 6.0, "longest_gap_s": 0.06,
                "reason": "nav2_starting" if cell == "resend-503" else "ros_unavailable", "first_drive_s": 0.01, "cancels_after": 0,
                "answer_next_s": 0.02, **({} if cell != "resend-slow" else
                                          {"again_s": 4.1 if red else 7.8, "answer_next_s": 3.65 if red else 7.35})}
    if cell == "lapse-health":
        return {**r, **LAPSED, "answer": "autonomy_lapsed", "last_refusal": "autonomy_lapsed",
                "last_stop_reason": "autonomy_lapsed", "refusal_count": 1}
    r.update(end_after_over_s=0.3, released_s=0.31, reason="ros_unavailable", posted=True, reads_in_hang=2)
    if cell in b.ORPHANS:
        late, hung = cell in b.LATE, cell == "orphan-hung"
        r.update(landed_s=0.5 if late else -2.0, asked_after=150 if red or hung else 3,
                 last_drive_s=7.97 if red else (None if late else 0.004), goal_live=red or hung,
                 cancels=0 if red or hung else 1, persons_goal_live=None, persons_last_drive_s=None)
        if "person" in b.CELLS[cell][1]:
            r.update(persons_goal_live=False, persons_last_drive_s=-2.0)
        if cell == "orphan-kill":
            r["released_s"] = None
        if cell == "orphan-late-leased":
            r.update(end_after_over_s=-1.7, released_s=-1.69)
        if hung:
            r.update(live_after_thaw=red, driven_after_thaw_s=3.9 if red else 0.0)
        return r
    window, lost = cell in b.WINDOW, red and bar != 4
    r.update(landed_s=None, asked_after=0, last_drive_s=None, goal_live=not lost, persons_goal_live=not lost,
             cancels=int(lost), persons_last_drive_s=-0.7 if lost else 7.98,
             longest_stand_s=8.7 if lost else (4.1 if cell == "person-hung" and not red else 0.8 if window else 0.06))
    if window:
        r.update(end_after_over_s=-0.7, released_s=-0.7)
    if cell == "person-503":
        r["reason"] = "nav2_starting"
    if cell == "person-pose-hang":
        r["posted"] = False
    if cell == "person-401" and lost:
        r.update(persons_goal_live=True, goal_live=True, cancels=0)
    return r


O, P = "orphan-end", "person-lost-then-end"
BAD = [     # (the bar, the arm, the cell, what is wrong)
    (1, "branch", O, {"last_drive_s": 0.6}),
    (1, "branch", O, {"goal_live": True}),
    (1, "branch", O, {"last_drive_s": None}),               # nothing ever drove
    (1, "branch", O, {"asked_after": 0}),
    (1, "branch", O, {"landed_s": None}),                   # the bridge never took it
    (1, "branch", O, {"end_after_over_s": -0.2}),           # 3.452.A's window, not this one
    (1, "branch", O, {"reason": "preempted"}),
    (1, "branch", O, {"cancels": 0}),                       # it went by itself
    (1, "branch", "orphan-kill", LAPSED),
    (1, "branch", "orphan-late", {"landed_s": -0.1, "last_drive_s": 0.0}),
    (1, "branch", "orphan-late", {"last_drive_s": 0.6}),
    (1, "branch", "orphan-late", {"asked_after": 0}),
    (1, "branch", "orphan-hung", {"asked_after": 3}),       # nav2 fell silent: no hold was tried
    (1, "branch", "orphan-hung", {"goal_live": False}),     # the bridge did not hang
    (1, "branch", "orphan-hung", {"live_after_thaw": True}),
    (1, "branch", "orphan-hung", {"driven_after_thaw_s": 0.3}),
    (2, "dev", O, {"goal_live": False}),
    (2, "dev", O, {"last_drive_s": 0.1}),
    (2, "dev", "person-503", {"persons_goal_live": True, "persons_last_drive_s": 7.9, "cancels": 0, "longest_stand_s": 0.8}),
    (2, "dev", "person-503", {"landed_s": -0.5}),
    (3, "no-end", O, {"goal_live": False, "last_drive_s": 0.0, "cancels": 1}),
    (3, "no-landing-watch", "orphan-late", {"goal_live": False, "last_drive_s": None, "cancels": 1}),
    (3, "ends-any-goal", P, {"persons_goal_live": True, "persons_last_drive_s": 7.9, "cancels": 0, "longest_stand_s": 0.1}),
    (3, "refusal-unclear", "person-401", {"persons_goal_live": True, "persons_last_drive_s": 7.9, "cancels": 0, "longest_stand_s": 0.8}),
    (4, "branch", P, {"persons_goal_live": False}),
    (4, "branch", P, {"persons_last_drive_s": 3.0}),
    (4, "branch", P, {"persons_last_drive_s": None}),       # it never drove
    (4, "branch", P, {"longest_stand_s": 0.7}),
    (4, "branch", P, {"cancels": 1}),
    (4, "branch", P, {"asked_after": 5}),                   # another goal drove
    (4, "branch", "person-503", {"end_after_over_s": 0.1}),
    (4, "branch", "person-503", {"longest_stand_s": 1.3}),
    (4, "branch", "person-401", {"persons_last_drive_s": -0.7, "longest_stand_s": 8.7}),
    (4, "branch", "person-hung", {"longest_stand_s": 4.6}),
    (4, "branch", "person-pose-hang", LAPSED),
    (4, "dev", P, {"persons_goal_live": False}),
    (5, "branch", "resend", {"leased": False}),
    (5, "branch", "resend", {"driven_s": 3.0}),
    (5, "branch", "resend", {"cancels_after": 1}),
    (5, "branch", "resend", {"again_s": 1.6}),
    (5, "branch", "resend-503", {"first_drive_s": 0.4}),
    (5, "branch", "resend-slow", {"answer_next_s": 8.6, "again_s": 9.0}),
    (5, "dev", "resend-slow", {"answer_next_s": 8.6, "again_s": 9.0}),
    (5, "branch", "resend-slow", {"answer_next_s": 0.02}),      # the bridge was not slow
    (5, "branch", "resend-slow", {"answer_next_s": None}),
    (5, "branch", "resend-slow", {"leased": False}),
    (5, "branch", "resend-slow", {"driven_s": 3.0}),
    (5, "branch", "resend-slow", {"longest_gap_s": 0.4}),
    (5, "branch", "resend-slow", {"cancels_after": 1}),
    (5, "branch", "resend-slow", {"reason": "nav2_starting"}),
    (5, "branch", "resend-slow", LAPSED),
    (5, "branch", "resend", {"first_taken": False}),            # its pose timed out: a plain refusal
    (5, "dev", "resend-slow", {"first_taken": False}),
    (6, "branch", "clean", {"asks": ["GET /slam/pose", "POST /goal", "GET /goal"]}),
    (6, "branch", "clean", {"goal_live": True}),
    (6, "branch", "clean", {"accepted": False}),
    (6, "branch", "clean", {"last_drive_after_end_s": 0.6}),
    # the reviewer's, each passed by the judge's first version
    (1, "branch", "orphan-over-person", {"persons_goal_live": None, "persons_last_drive_s": None}),
    (1, "branch", "orphan-kill", {"released_s": 0.31}),
    (1, "branch", O, {"released_s": None}),
    (1, "branch", O, {"posted": False}),
    (1, "branch", "orphan-hung", {"reads_in_hang": 0}),
    (1, "branch", "orphan-late-over-person", {"goal_live": True, "last_drive_s": 7.9, "cancels": 0}),
    (1, "branch", "orphan-late-leased", {"end_after_over_s": 0.3, "released_s": 0.31}),
    (2, "dev", "person-503", {"persons_goal_live": True, "persons_last_drive_s": 7.9, "cancels": 0, "longest_stand_s": 1.3}),
    (3, "no-end", O, {"goal_live": False, "cancels": 0}),
    (3, "quits-at-known", "orphan-late-over-person", {"goal_live": False, "last_drive_s": None, "cancels": 1}),
    (3, "refusal-unclear", "person-401", {"persons_last_drive_s": 7.9, "longest_stand_s": 1.3}),
    (4, "branch", P, {"reason": "battery_reserve"}),
    (4, "branch", "person-503", {"reason": "no SLAM session yet"}),
    (4, "branch", "person-hung", {"longest_stand_s": 0.05}),
    (4, "branch", "person-lost-post", {"end_after_over_s": -9.0, "released_s": -9.0, "longest_stand_s": 8.7}),
    (4, "dev", P, {"persons_last_drive_s": -0.2}),
    (5, "branch", "resend", {"latch": {"by": "brain", "lapsed": True}}),
    (5, "branch", "resend", {"first_drive_s": -50.0}),
    (5, "branch", "resend", {"longest_gap_s": 5.9}),
    (6, "branch", "clean", {"last_drive_after_end_s": -5.0}),
    (6, "branch", "clean", {"answer_s": 1.9}),
    (8, "branch", "lapse-health", {"last_refusal": "person_stop"}),         # M154: the lapse or the watchdog, no other
    (8, "branch", "lapse-health", {"last_refusal": None}),
    (8, "branch", "lapse-health", {"last_stop_reason": None}),
    (8, "branch", "lapse-health", {"refusal_count": 0}),
]


def check():
    rows = [good(*k) for k in WANT]
    ok, missing, bad = b.judge(rows, WANT)
    wrong = [] if all(ok.values()) and len(ok) == 7 and not missing and not bad else [("the good rows", ok)]
    for bar, arm, cell, change in BAD:
        some = copy.deepcopy(rows)
        next(r for r in some if (r["bar"], r["arm"], r["cell"]) == (bar, arm, cell)).update(change)
        if b.judge(some, WANT)[0][bar]:
            wrong.append((bar, arm, cell, change))
    for cell, late in (("resend", 0.75), ("resend-slow", 8.4)):         # bar 5 is a median too
        slow = copy.deepcopy(rows)
        for r in slow:
            if (r["arm"], r["cell"]) == ("branch", cell):
                r["again_s"] = late
        if b.judge(slow, WANT)[0][5]:
            wrong.append((5, cell, "a late goal"))
    _ok, missing, bad = b.judge([{**rows[0], "broken": "x"}] + rows, WANT)
    if not bad:
        wrong.append("a broken row, then a good one of the same run")
    for other in ("another", None, "code of dev"):
        if not b.judge([{**rows[0], "code": other}] + rows[1:], WANT)[2]:
            wrong.append(("a row of another code", other))
    watched = [{**r, "last_refusal": "watchdog"} if r["cell"] == "lapse-health" else r for r in rows]
    if not b.judge(watched, WANT)[0][8]:
        wrong.append("the watchdog's name in last_refusal is allowed (M154)")
    if b.judge(rows, WANT, "code of branch")[2] or not b.judge(rows, WANT, "newer code")[2]:
        wrong.append("a count of older code")
    if not b.judge(rows + [good(1, "dev", O, 0)], WANT)[2]:
        wrong.append("a row nobody planned")
    for r, name in ((None, "missing"), ({"void": "x"}, "void"), ({"broken": "x"}, "broken")):
        some = rows[1:] + ([{**{k: rows[0][k] for k in ("bar", "arm", "cell", "run")}, **r}] if r else [])
        _ok, missing, bad = b.judge(some, WANT)
        if not (missing or bad):
            wrong.append(name)
    return wrong


if __name__ == "__main__":
    wrong = check()
    print(f"{len(BAD) + 11} bad sets; not caught:", wrong or "none")
    sys.exit(bool(wrong))
