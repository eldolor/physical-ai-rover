# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.443's bars 1 to 5 and 7 on run.py's rows: `python bars.py AFTER.json...`.
Every condition of the section's table; prints each miss, exits 1 on any."""
import collections
import json
import sys

STOPPED = "Stopped while the mission was being set up."
PERSON = "twin-dpad"
AWAITS = ("pose", "zones", "record")
COUNTS = {**{(c, at): n for c, n in (("second", 20), ("stop", 20), ("fail", 20), ("signal", 10))
             for at in AWAITS}, ("race", None): 60, ("time", None): 1}
RACE_EACH_WAY = 10
PUT_BACK = ["resume", "relatch"]


def misses(r):
    """The conditions this run does not meet."""
    cell, want = r["cell"], {}
    if "error" in r:
        return [f"error: {r['error']}"]
    if cell == "second":
        want = {"first": 200, "second": 409, "second_while_held": True, "missions": 1, "running": True}
    elif cell in ("stop", "fail") or (cell == "race" and r["first"] != 200):
        want = {"moves": 0, "missions": 0, "running": False, "latch": PERSON, "lifts": PUT_BACK,
                "next": 200, "next_moved": True,
                **({"first": 500} if cell == "fail" else
                   {"first": 409, "detail": STOPPED, "stop": 200})}
    elif cell == "race":
        want = {"moves": 0, "missions": 1, "running": False, "lifts": ["resume"], "stop": 200,
                "next": 200, "next_moved": True}
    elif cell == "signal":
        want = {"first": 503, "moves": 0, "missions": 0, "latch": PERSON, "lifts": PUT_BACK}
    out = [f"{k}: {r.get(k)!r}, not {v!r}" for k, v in want.items() if r.get(k) != v]
    if cell == "signal":
        if r["stop_after_s"] is None or r["stop_after_s"] > 0.5:
            out.append(f"stop_after_s: {r['stop_after_s']}")
        if r["exit_s"] > 7.5:
            out.append(f"exit_s: {r['exit_s']}")
    if cell == "time":
        if r["n"] < 200:
            out.append(f"n: {r['n']}")
        if r["median_diff"] > 3.0:
            out.append(f"median_diff: {r['median_diff']}")
        if r["p90_branch"] > r["p90_dev"] + 5.0:
            out.append(f"p90: {r['p90_branch']} against {r['p90_dev']}")
    return out


def judge(rows):
    """Every miss, the runs that are missing or too many among them."""
    out = [f"{r['cell']} {r.get('at')}: {m}" for r in rows for m in misses(r)]
    got = collections.Counter((r["cell"], r.get("at")) for r in rows)
    out += [f"{k}: {got[k]} runs, not {COUNTS.get(k)}" for k in {*got, *COUNTS}
            if got[k] != COUNTS.get(k)]
    race = [r.get("first") for r in rows if r["cell"] == "race"]
    out += [f"race: {race.count(c)} answered {c}, under {RACE_EACH_WAY}" for c in (200, 409)
            if race.count(c) < RACE_EACH_WAY]
    return out


if __name__ == "__main__":
    all_rows = [r for path in sys.argv[1:] for r in json.load(open(path))]
    found = judge(all_rows)
    print("\n".join(found) or f"all bars met, {len(all_rows)} rows")
    sys.exit(bool(found))
