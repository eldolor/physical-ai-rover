#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.424: the bars L1-L3 on `surveys.jsonl`, then what is recorded with no bar.

    python evaluations/live-surveys-5cm-3424/score.py [ROWS.jsonl]

A survey that had begun and has no `counted` row, or one whose steps are
missing, missed every bar. Exit 0 whatever the verdict: a miss is a result.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
import truth as T  # noqa: E402
from sim.maps import build_world  # noqa: E402

SURVEYS = 5
SMALL = ("laundry", "pantry")
HOUSE = "home_first_floor_stairs"
MAX_QUIET_S = 2.0           # a longer hole in the step log is said beside the verdict


def counted(rows):
    """One row per begun survey, in order; an empty one where it died."""
    done = {r["run"]: r for r in rows if r["status"] == "counted"}
    return [done.get(r["run"], {"run": r["run"], "died": True}) for r in rows if r["status"] == "begun"]


def judge(rows, n_rooms):
    """{bar: (met, what was measured)}. Under five surveys nothing is met."""
    surveys = counted(rows)
    n = len(surveys)
    t = [s.get("truth") or {} for s in surveys]
    m = [s.get("mission") or {} for s in surveys]
    whole = [bool(x.get("steps")) and not x.get("jumps") for x in t]
    rooms = [len(x.get("rooms_entered_s") or {}) for x in t]
    small = {k: sum(k in (x.get("rooms_entered_s") or {}) for x in t) for k in SMALL}
    contacts = sum(x.get("contacts") or 0 for x in t)
    falls = sum(bool(x.get("fell")) for x in t)
    # An end with no outcome (it died) is not known to be other than `failed`.
    failed = sum(x.get("outcome") in (None, "failed") for x in m)
    docked = sum(bool(x.get("docked")) for x in m)
    full = n == SURVEYS
    return {
        "L1": (full and all(k == n_rooms for k in rooms) and all(v == n for v in small.values()),
               f"rooms {rooms} of {n_rooms}; laundry {small['laundry']} of {n}, pantry {small['pantry']} of {n}"),
        "L2": (full and all(whole) and contacts == 0 and falls == 0,
               f"contacts {contacts}, falls {falls}; every step read in {sum(whole)} of {n}"),
        "L3": (full and failed == 0 and docked == n, f"`failed` or no end {failed}; docked {docked} of {n}"),
    }


def _low(items, key):
    known = [x for x in items if x.get(key) is not None]
    return min(known, key=lambda x: x[key]) if known else None


def report(rows):
    n_rooms = len(build_world(HOUSE).rooms)
    for r in rows:
        if r["status"] == "invalid":
            t = r.get("truth") or {}
            print(f"INVALID {r['run']}: {r.get('invalid')}; contacts before that {t.get('contacts')}")
    for s in counted(rows):
        t, m = s.get("truth") or {}, s.get("mission") or {}
        print(f"\nsurvey {s['run']}: " + ("DIED" if s.get("died") else
              f"{m.get('outcome')} ({m.get('end_reason')}), {m.get('seconds')} s, docked {m.get('docked')}, "
              f"load {s.get('load')}, cloud calls {(m.get('standin_calls') or {}).get('cloud')} (stand-in)"))
        if s.get("error") or s.get("truth_error"):
            print(f"  error: {s.get('error') or ''} {s.get('truth_error') or ''}")
        if not t.get("steps"):
            print("  no steps recorded")
            continue
        entered = t["rooms_entered_s"]
        print(f"  rooms {len(entered)} of {n_rooms}; " + ", ".join(
            f"{k} at {entered[k]} s" if k in entered else f"{k} NOT entered" for k in SMALL))
        print(f"  contacts {t['contacts']} ({t['contact_steps']} steps) {t['contact_at']}; fell {t['fell']}")
        print(f"  lowest gap {t['min_gap_cm']} cm at {t['min_gap_at']}")
        print(f"  {t['steps']} steps, {t['moving_steps']} of them moving (the server's "
              f"wheel loop counted {(s.get('wheel_loop') or {}).get('moving_ticks')}); longest hole {t['longest_quiet_s']} s"
              + (" (LONG)" if t["longest_quiet_s"] > MAX_QUIET_S else "")
              + f"; jumps {t['jumps']}; end off the server's truth {t.get('end_error_m')} m; "
              f"things moved {s.get('things_moved')}")
        goals, pivots = t["goals"], t["pivots"]
        print(f"  {len(goals)} goals, least gap at one {_low(goals, 'gap_at_goal_cm')}")
        print(f"  {len(pivots)} pivots, least gap in one {_low(pivots, 'gap_cm')}")
        near = [g for g in goals if g["wall_m"] < T.NEAR_WALL_M]
        print(f"  goals within {T.NEAR_WALL_M} m of a wall: {len(near)}")
        for g in near:
            print(f"    {g['at_s']} s {g['kind']} {g['goal']} {g['room']}: wall {g['wall_m']} m, "
                  f"{g['ended']}, gap at it {g['gap_at_goal_cm']} cm, on its leg {g['gap_leg_cm']} cm")
    print(f"\nstack time {sum(r.get('stack_s') or 0 for r in rows) / 3600:.2f} h")
    for bar, (met, what) in judge(rows, n_rooms).items():
        n = len(counted(rows))
        print(f"{bar}: {what}: " + ("met" if met else "FAILED" if n == SURVEYS else f"not decided, {n} of {SURVEYS}"))


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "surveys.jsonl"
    report([json.loads(x) for x in path.read_text().splitlines()])
