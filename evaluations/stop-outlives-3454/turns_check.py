# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.454: does turns.py's judge see each thing its bars are for? No server, no browser: made-up rows.

    python evaluations/stop-outlives-3454/turns_check.py

A good set passes every bar. Each bad set misses the bars it is made for and no other."""
import copy
import sys

import numpy as np
import turns
from judge_check import cmd
from turns import ARMS, ROS, RUNS, SHAS


def logged(r):
    """The board's setpoints, from the row's spans."""
    ends = sorted(x for a, b in (*r["left"], *r["right"]) for x in (a, b))
    return {**r, "setpoints": [[x, 0.0, 0.0] for x in ends]}


def heading(*moves):
    """A 20 Hz heading log from [(from ms, to ms, degrees right)], starting near 0 so that it wraps."""
    t = np.arange(-2500, 9000, 50)
    h = 3 + sum(d * np.clip((t - a) / (b - a), 0, 1) for a, b, d in moves)
    return [[int(x), round(float(y) % 360, 2)] for x, y in zip(t, h)]


def ros(arm, cell, i, extra=0.0, fix=(), old=2.0, late=(), deg=90, back=()):
    """A verb cut by the STOP (it still turns `old` degrees after the answer), then a press to the right."""
    ms = 2600.0 + 90 * (i * 7 % 10) + extra
    left = [[-1900.0, 3.0], *late, *([[500 + ms, 500 + ms + x] for x in fix])]
    end = 500 + ms + sum(fix)
    return logged({"cell": cell, "arm": arm, "run": i, "attempt": 0, "sha": SHAS[arm], "voided": None, "ill": [], "rested": True,
            "stop_seen": True, "tap_ms": -5.0, "stop_end": 5.0, "left": left, "right": [[500.0, 500 + ms]],
            "cmds": [cmd("LEFT", -1950.0, 20.0, via="ros", superseded=True), cmd("RIGHT", 480.0, end + 50, via="ros")],
            "heading": heading((-1900, 5, -80), (5, 90, -old), (500, 500 + ms, deg), *((500 + ms, end, -3) for _ in fix[:1]), *back)})


def go(arm, i, deg=None):
    deg = 90 + 2.1 * ((i * 37 % 150) - 74.5) / 43.3 if deg is None else deg        # even, standard deviation 2.1
    return logged({"cell": "go1", "arm": arm, "run": i, "attempt": 0, "sha": SHAS[arm], "voided": None, "ill": [], "rested": True,
            "stop_seen": False, "tap_ms": None, "stop_end": None, "left": [[115.0, 1430.0]], "right": [],
            "cmds": [cmd("LEFT", 110.0, 1432.0)], "heading": heading((115, 1430, -deg))})


def good():
    return [go(a, i) for a in ARMS for i in range(RUNS["go1"])] + [
        ros(a, c, i, fix=(250.0,) if i % 13 == 0 else ()) for a in ARMS for c in ROS for i in range(RUNS[c])]


def change(rows, cell, make, arm="branch", which=lambda i: True):
    return [make(r) if (r["arm"], r["cell"]) == (arm, cell) and which(r["run"]) else r for r in rows]


def put(**keys):
    return lambda r: {**r, **keys}


def told(r):
    return -(((r["heading"][-1][1] - r["heading"][0][1]) + 180) % 360 - 180)


def first(i):
    return i == 7


GOOD, P = good(), ROS[1]
LOST = [cmd("LEFT", -1950.0, 20.0, via="ros", superseded=True), cmd("RIGHT", 480.0, 490.0, executed=False, reason="stopped")]
RAN = [cmd("LEFT", -1950.0, 9000.0, via="ros"), cmd("RIGHT", 480.0, 3500.0, via="ros")]
BAD = [     # what, the bars it misses, the tests of bar 3 it misses, the rows
    ("a run is missing", {1}, "", [r for r in GOOD if (r["arm"], r["cell"], r["run"]) != ("dev", "go1", 7)]),
    ("four voids in a cell", {1}, "", GOOD + [{**go("dev", 3), "voided": "x"}] * 4),
    ("another commit", {1}, "", change(GOOD, "go1", put(sha="1" * 40), "dev", first)),
    ("a lost press", {1}, "", change(GOOD, P, put(cmds=LOST, right=[]), which=first)),
    ("a server error", {1}, "", change(GOOD, P, put(ill=["/action 500"]), which=first)),
    ("a run that broke", {1}, "", change(GOOD, P, lambda r: {k: r[k] for k in ("cell", "arm", "run", "attempt", "sha", "voided")}
                                         | {"broke": "x"}, which=first)),
    ("never at rest", {1}, "", change(GOOD, "go1", put(rested=False), which=first)),
    ("a STOP with no answer", {1}, "", change(GOOD, P, put(stop_end=None), which=first)),
    ("the press fell back", {1}, "", change(GOOD, P, lambda r: {**r, "cmds": [r["cmds"][0], {**r["cmds"][1], "via": "direct-fallback"}]},
                                            which=first)),
    ("the press turned 70 degrees", {1}, "", change(GOOD, P, lambda r: ros("branch", P, r["run"], deg=70), which=first)),
    ("the press turned 180 degrees", {1}, "", change(GOOD, P, lambda r: ros("branch", P, r["run"], deg=180), which=first)),
    ("one tap turned 60 degrees", {1}, "", change(GOOD, "go1", lambda r: go("branch", r["run"], 60), which=first)),
    ("a whole old turn after the new press", {1, 2}, "", change(GOOD, P, lambda r: {**ros(
        "branch", P, r["run"], back=[(5000, 6300, -90)]), "cmds": RAN}, which=first)),
    ("an old tap says that it ran on", {2}, "", change(GOOD, P, put(cmds=RAN), which=first)),
    ("an old setpoint to the right before the press", {2}, "", change(GOOD, P, lambda r: {**r, "right": [[155.0, 300.0], *r["right"]]},
                                                                      which=first)),
    ("old motion in a run whose heading log has a hole", {2}, "",
     GOOD + [{**ros("branch", P, 3, late=[[155.0, 210.0]]), "voided": "the heading log has a hole"}]),
    ("an old left setpoint 150 ms after the STOP", {2}, "",
     change(GOOD, P, lambda r: ros("branch", P, r["run"], late=[[155.0, 210.0]]), which=first)),
    ("an old left setpoint that lasts past 100 ms", {2}, "",
     change(GOOD, P, lambda r: ros("branch", P, r["run"], late=[[20.0, 130.0]]), which=first)),
    ("8.5 degrees of old motion", {2}, "", change(GOOD, P, lambda r: ros("branch", P, r["run"], old=8.5), which=first)),
    ("1.2 degrees further", {3}, "3a", change(GOOD, "go1", lambda r: go("branch", r["run"], told(r) + 1.2))),
    ("1.2 degrees short", {3}, "3a", change(GOOD, "go1", lambda r: go("branch", r["run"], told(r) - 1.2))),
    ("1.6 times the spread", {3}, "3b 3c", change(GOOD, "go1", lambda r: go("branch", r["run"], 90 + 1.6 * (told(r) - 90)))),
    ("one in seven 5.5 degrees off", {3}, "3b 3c",
     change(GOOD, "go1", lambda r: go("branch", r["run"], 95.5 if r["run"] % 14 else 84.5), which=lambda i: i % 7 == 0)),
    ("one turn in eight corrects itself for 1.5 s", {3}, "3d 3f",
     change(change(GOOD, P, lambda r: ros("branch", P, r["run"], extra=-1500.0, fix=(1500.0,)), which=lambda i: i % 8 == 0),
            ROS[0], lambda r: ros("branch", ROS[0], r["run"], extra=-1500.0, fix=(1500.0,)), which=lambda i: i % 8 == 0)),
    ("0.28 s of correction in every turn, no longer", {3}, "3d",
     [ros("branch", r["cell"], r["run"], extra=-280.0, fix=(280.0,)) if r["arm"] == "branch" and r["cell"] in ROS else r for r in GOOD]),
    ("every turn 0.6 s longer", {3}, "3e",
     [ros("branch", r["cell"], r["run"], extra=600.0, fix=(250.0,) if r["run"] % 13 == 0 else ())
      if r["arm"] == "branch" and r["cell"] in ROS else r for r in GOOD]),
]
FINE = [    # and what must not miss
    ("the good set", GOOD),
    ("dev is the worse one", change(GOOD, "go1", lambda r: go("dev", r["run"], 90 + 1.6 * (told(r) - 90)), "dev")),
    ("dev's old command moves on", change(GOOD, P, lambda r: ros("dev", P, r["run"], late=[[155.0, 210.0]], old=20.0), "dev")),
    ("one new turn corrects itself for 2 s", change(GOOD, P, lambda r: ros("branch", P, r["run"], fix=(2000.0,)), which=first)),
    ("7.5 degrees of old motion", change(GOOD, P, lambda r: ros("branch", P, r["run"], old=7.5), which=first)),
    ("an old setpoint that ends at 90 ms", change(GOOD, P, lambda r: ros("branch", P, r["run"], late=[[20.0, 95.0]]), which=first)),
    ("three voids in a cell", GOOD + [{**go("dev", 3), "voided": "x"}] * 3),
]


def cut(r, a, b):
    return {**r, "heading": [x for x in r["heading"] if not a < x[0] < b]}


VOID = [    # (what, the row, is it void)
    ("a whole log", ros("dev", ROS[0], 1), False), ("a hole of 0.45 s", cut(ros("dev", ROS[0], 1), 1000, 1400), False),
    ("a hole of 0.6 s", cut(ros("dev", ROS[0], 1), 1000, 1600), True), ("a log that ends too soon", cut(go("dev", 1), 600, 1e9), True),
    ("no log", cut(go("dev", 1), -1e9, 1e9), True), ("a server error with it", {**cut(go("dev", 1), 600, 1e9), "ill": ["500"]}, False),
    ("broke after the STOP", {"cell": P, "broke": "x"}, False), ("did not start", {"cell": P, "void": "x"}, True)]


if __name__ == "__main__":
    wrong = 0
    for what, row, void in VOID:
        ok = bool(turns.why_void(row)) == void
        wrong += not ok
        print("ok   void:" if ok else "WRONG void:", what)
    for what, bars, which, rows in [*BAD, *((w, set(), "", r) for w, r in FINE)]:
        miss, _ = turns.judge(copy.deepcopy(rows), n=9999)
        got, named = {k for k, v in miss.items() if v}, " ".join(m.split()[0] for m in miss[3])
        ok = got == bars and named == which
        wrong += not ok
        print("ok  " if ok else "WRONG", what, "" if ok else f"missed {miss}, meant {bars} {which}")
    print(f"{len(BAD)} bad sets and {len(FINE)} good ones, {len(VOID)} void checks, {wrong} wrong")
    sys.exit(bool(wrong))
