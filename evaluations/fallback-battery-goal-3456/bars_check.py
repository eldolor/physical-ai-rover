# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.456: does the judge see each thing its bars are for? No server: made-up rows.

    python evaluations/fallback-battery-goal-3456/bars_check.py [--mutate]

A good set passes every bar. Each bad set differs in one thing, and misses its own bars and no other.
`--mutate` changes one line of the judge at a time and says which changes no set here sees."""
import concurrent.futures
import copy
import sys
import types
from pathlib import Path

import bars
from bars import AFTER, B_FAULT, DRIVE, ENDED, NONE, RUNS, STOPS, TAPS, VIA, WHEELS

GONE = "a person drove after this goal was sent; it was not kept"
BY_STOP = "a stop was pressed after this goal was sent; the goal was not passed to nav2"


def cmd(what, t, end, ok=True, reason=None, detail=None, via=None, status=200):
    return dict(what=what, t=t, end=end, ok=ok, reason=reason, detail=detail, via=via, status=status)


def good_a(arm, cell):
    n, via = TAPS.get(cell, 2), VIA[DRIVE.get(cell, "direct")]
    if cell == "a-well":
        return dict(cmds=[cmd("LEFT", 5.0, 1300.0, via=via), cmd("LEFT", 205.0, 2600.0, via=via)], left=[[15.0, 2590.0]],
                    right=[], fired=None, waited=0, turning=False, turned_deg=179.0)
    fault = arm == "dev" and cell != "a-direct2"
    rest = [cmd("LEFT", -500.0 + 50 * i, 8.0 + 50 * i, via=via) if fault else
            cmd("LEFT", -500.0 + 50 * i, 8.0, False, "battery_poweroff", "powering off") for i in range(1, n)]
    return dict(cmds=[cmd("LEFT", -500.0, 7.0, via=via), *rest], left=[[-490.0, 0.8], *([[12.0, 55.0]] if fault else [])],
                right=[], fired="reserve held 5 s", waited=n - 1, turning=True, turned_deg=3.0)


def good_b(arm, cell):
    via, fault = VIA[DRIVE.get(cell, "direct")], arm == "dev" and cell in B_FAULT
    t = {"b-mid-direct": 1100.0, "b-mid-ros": 1100.0}.get(cell, 0.0 if cell in NONE else -900.0 if cell in AFTER else 100.0)
    posts = WHEELS.get(cell, 2)
    if "wheels" in cell or cell == "b-long":
        over = t + 250.0 * posts
        mine = [*[cmd("WHEELS", t + 250.0 * i, t + 250.0 * i + 3) for i in range(posts)], cmd("ZERO", over, over + 2)]
    else:
        over = t + (1300.0 if cell in bars.MID else 500.0)
        mine = [cmd("LEFT", t, over, via=via)]
    kept = fault or cell in AFTER
    told = dict(ok=False, reason="stopped", detail=BY_STOP if cell == "b-tap-stop" else GONE) if (
        cell == "b-tap-stop" or arm == "branch" and not kept) and cell != "b-long" else {}
    posted = [] if cell in NONE else [cmd("GOAL", 0.0, 1850.0, **told)]
    both = max(over + 3, 1850.0 if posted else 0.0)
    watched = both + 2500.0
    first = [cmd("STOP", -55.0, -51.0)] if cell in STOPS else []
    return dict(cmds=[*first, *posted, *mine, cmd("STOP", watched + 1, watched + 5)], left=[[t + 25.0, over]],
                right=[[both + 1000.0, watched + 3]] if kept else [], older_live=cell in STOPS,
                held=dict(at=8.0, for_ms=1800.5, id="g2") if posted else None, live="g2" if kept else None,
                over_ms=510 if kept else 3, watched_ms=watched, rested=True)


def good(arm, cell, i):
    b = cell.startswith("b-")
    return dict(arm=arm, cell=cell, run=i, attempt=0, counted=True, sha=arm * 3, voided=None, ill=[], lost=[], read_ms=1e5,
                watching=True, plugin=dict(n=90, status={"200": 90}, failed=[]) if b else None,
                **(good_b if b else good_a)(arm, cell))


def whole():
    return [good(arm, cell, i) for (arm, cell), n in RUNS.items() for i in range(n)]


def plant(change, arm, cell, n=1):
    """`change` made to the last `n` runs of one cell of one arm."""
    rows = whole()
    for r in [r for r in rows if (r["arm"], r["cell"]) == (arm, cell)][-n:]:
        change(r)
    return rows


def put(**k):
    return lambda r: r.update(copy.deepcopy(k))


def on(what, n=0, **k):
    """The `n`th command of a kind changed."""
    return lambda r: bars.of(r, what)[n].update(k)


def do(*changes):
    return lambda r: [c(r) for c in changes]


def drop(what):
    return lambda r: r["cmds"].remove(bars.of(r, what)[-1])


def add(side, *span):
    return lambda r: r[side].append(list(span))


def broke(r):
    for k in ("left", "right", "cmds", "ill", "plugin"):
        r.pop(k)
    r["broke"] = "KeyError"


def void(why, **k):
    """An extra attempt, void, beside the good run."""
    return lambda arm, cell, change=None, n=1: [*whole(), *[_void(arm, cell, why, change, k) for _ in range(n)]]


def _void(arm, cell, why, change, k):
    r = {**good(arm, cell, 0), "voided": why, **k}
    if change:
        change(r)
    return r


def as_dev(cell):
    """The branch does what dev does."""
    return lambda r: r.update({**good("dev", cell, r["run"]), "arm": r["arm"], "sha": r["sha"]})


def as_branch(cell):
    return lambda r: r.update({**good("branch", cell, r["run"]), "arm": r["arm"], "sha": r["sha"]})


ORDER = "the move and the goal's answer came in the other order"
SLOW = do(on("LEFT", end=1900.0), put(left=[[125.0, 1890.0]]))
START = dict(void="RuntimeError: x", voided="RuntimeError: x")
STARTED = {"arm": "branch", "cell": "b-tap", "run": 0, "attempt": 1, "counted": True, "sha": "branch" * 3, **START}

BAD = {
    # 1
    "a run is missing": ({1}, lambda: whole()[1:]),
    "a run is there twice": ({1}, lambda: [*whole(), good("branch", "b-tap", 0)]),
    "seven attempts at a run": ({1}, lambda: [*whole(), *[STARTED] * 6]),
    "a cell that is not in the count": ({1}, lambda: [*whole(), {**good("branch", "a-direct2", 0), "cell": "a-direct8"}]),
    "two shas in an arm": ({1}, lambda: plant(put(sha="other"), "branch", "b-tap")),
    "the arms are one build": ({1}, lambda: [{**r, "sha": "same"} for r in whole()]),
    "an edited checkout": ({1}, lambda: [{**r, "sha": r["sha"] + "+edits"} if r["arm"] == "branch" else r for r in whole()]),
    "a trial's row": ({1}, lambda: plant(put(counted=False), "dev", "b-tap")),
    "nobody watched the ladder": ({1}, lambda: plant(put(watching=False), "branch", "a-well")),
    "a good run called void": ({1}, lambda: void("I did not like it")("branch", "b-tap")),
    "a void run that counts": ({1, 2}, lambda: plant(SLOW, "dev", "b-tap")),
    # 2
    "another way to Power-off": ({2}, lambda: plant(put(fired="read at rest"), "branch", "a-queue2")),
    "not all the taps waited": ({2}, lambda: plant(do(drop("LEFT"), lambda r: r["cmds"].append(cmd("LEFT", 3.0, 9.0, False, "battery_poweroff")), put(waited=6)), "branch", "a-queue8")),
    "a fallback tap went another way": ({2}, lambda: plant(on("LEFT", via=None), "branch", "a-queue2")),
    "a tap through ROS went by the fallback": ({2}, lambda: plant(on("LEFT", via="direct-fallback"), "branch", "b-tap")),
    "the server had the goal after the move": ({2}, lambda: plant(on("GOAL", t=101.0), "branch", "b-tap")),
    "a goal sent before the older move was over": ({2}, lambda: plant(on("LEFT", end=1.0), "branch", "b-after-tap")),
    "the stub did not hold the goal's post": ({2}, lambda: plant(put(held=dict(at=8.0, for_ms=20.0, id="g2")), "branch", "b-tap")),
    "the stub never had it, its answer late all the same": ({2}, lambda: plant(put(held=None), "branch", "b-tap")),
    # 3
    "dev shows the battery fault in 6 of 8": ({3}, lambda: plant(as_branch("a-queue2"), "dev", "a-queue2", 2)),
    "dev shows the goal's fault in 6 of 8": ({3}, lambda: plant(as_branch("b-wheels"), "dev", "b-wheels", 2)),
    "dev's waiting taps did not move": ({3}, lambda: plant(put(left=[[-490.0, 4.0]]), "dev", "a-queue8", 2)),
    "dev's waiting taps were refused": ({3}, lambda: plant(on("LEFT", 1, ok=False, reason="battery_poweroff"), "dev", "a-queue2", 2)),
    "dev's goal lived and nav2 did not drive": ({3}, lambda: plant(put(right=[]), "dev", "b-mid-direct", 2)),
    "dev's nav2 drove and the goal was over": ({3}, lambda: plant(put(live=None), "dev", "b-tap", 2)),
    "dev's live goal was another": ({3}, lambda: plant(put(live="g1"), "dev", "b-wheels-stop", 2)),
    # 4
    "a waiting tap moved 12 ms after": ({4}, lambda: plant(add("left", 12.0, 30.0), "branch", "a-queue2")),
    "it moved the other way": ({4}, lambda: plant(add("right", 12.0, 30.0), "branch", "a-queue8")),
    "direct drive moved after it": ({4}, lambda: plant(add("left", 12.0, 30.0), "branch", "a-direct2")),
    "the turning tap ran 60 ms on": ({4}, lambda: plant(put(left=[[-490.0, 60.0]]), "branch", "a-queue2")),
    "the turning tap never ended": ({4}, lambda: plant(put(left=[[-490.0, None]]), "branch", "a-queue2")),
    "the branch has no battery fix": ({4, 6}, lambda: plant(as_dev("a-queue2"), "branch", "a-queue2")),
    # 5
    "the branch has no goal fix": ({5, 6}, lambda: plant(as_dev("b-brain-tap"), "branch", "b-brain-tap")),
    "the goal is live and nav2 stands": ({5}, lambda: plant(put(live="g2"), "branch", "b-tap")),
    "nav2 drives 210 ms after both": ({5}, lambda: plant(add("right", 2000.0, 2210.0), "branch", "b-wheels")),
    "nav2 drives after a mid tap through ROS": ({5}, lambda: plant(add("right", 3000.0, 3300.0), "branch", "b-mid-ros")),
    "nav2 never stops": ({5}, lambda: plant(add("right", 1900.0, None), "branch", "b-tap-direct")),
    "a void run where the goal lived": ({5}, lambda: void(ORDER)("branch", "b-tap", do(SLOW, put(live="g2")))),
    "a void run where nav2 drove": ({5}, lambda: void(ORDER)("branch", "b-tap", do(SLOW, add("right", 2000.0, 2500.0)))),
    "nav2 drove and the goal had no answer": ({2, 5, 6, 10}, lambda: plant(do(on("GOAL", end=None, status=None, ok=None, reason=None, detail=None), add("right", 1900.0, 2900.0)), "branch", "b-mid-direct")),
    # 6
    "a waiting tap says executed": ({6}, lambda: plant(on("LEFT", 1, ok=True, reason=None, via="direct-fallback"), "branch", "a-queue2")),
    "a waiting tap says both": ({6}, lambda: plant(on("LEFT", 1, ok=True, via="direct-fallback"), "branch", "a-queue2")),
    "one of seven says something else": ({6}, lambda: plant(on("LEFT", 5, reason="stopped"), "branch", "a-queue8")),
    "direct drive says something else": ({6}, lambda: plant(on("LEFT", 1, reason="stopped"), "branch", "a-direct2")),
    "the tap that turned is told another thing": ({6}, lambda: plant(on("LEFT", ok=False, reason="battery_poweroff"), "branch", "a-queue2")),
    "the goal is said to be accepted": ({6}, lambda: plant(on("GOAL", ok=True, reason=None, detail=None), "branch", "b-mid-ros")),
    "the goal has another reason": ({6}, lambda: plant(on("GOAL", reason="mission_ended"), "branch", "b-brain-tap")),
    "the goal's detail names a stop": ({6}, lambda: plant(on("GOAL", detail=BY_STOP), "branch", "b-wheels-stop")),
    "the goal's detail names both": ({6}, lambda: plant(on("GOAL", detail=GONE + ", a stop"), "branch", "b-tap")),
    "the goal has no detail": ({6}, lambda: plant(on("GOAL", detail=None), "branch", "b-tap")),
    # 7
    "a healthy tap refused": ({7}, lambda: plant(on("LEFT", 1, ok=False, reason="battery_poweroff"), "branch", "a-well")),
    "a healthy turn 11 deg short": ({7}, lambda: plant(put(turned_deg=169.0), "branch", "a-well")),
    "every healthy turn 6 deg short": ({7}, lambda: plant(put(turned_deg=173.0), "branch", "a-well", 10)),
    # 8
    "a goal after the move is refused": ({8}, lambda: plant(do(on("GOAL", ok=False, reason="stopped", detail=GONE), put(live=None, right=[], over_ms=3)), "branch", "b-after-tap")),
    "it is accepted and ended": ({8}, lambda: plant(put(live=None, right=[], over_ms=3), "branch", "b-after-wheels")),
    "it is kept and refused": ({8}, lambda: plant(on("GOAL", ok=False, reason="stopped"), "branch", "b-after-tap")),
    "the move before it was refused": ({8}, lambda: plant(on("LEFT", ok=False, reason="stopped"), "branch", "b-after-tap")),
    "the move before it moved nothing": ({8}, lambda: plant(put(left=[]), "branch", "b-after-wheels")),
    "it is live and nav2 stands": ({8}, lambda: plant(put(right=[]), "branch", "b-after-tap")),
    "the STOP ends it in 1.1 s": ({8}, lambda: plant(put(over_ms=1100), "branch", "b-after-tap")),
    "the STOP never ends it": ({8}, lambda: plant(put(over_ms=None), "branch", "b-after-tap")),
    "nav2 drives on after the STOP": ({8}, lambda: plant(lambda r: r["right"][-1].__setitem__(1, None), "branch", "b-after-wheels")),
    "it turns the other way after the STOP": ({8}, lambda: plant(add("left", 4900.0, 4990.0), "branch", "b-after-tap")),
    # 9
    "a move is refused": ({9}, lambda: plant(on("LEFT", ok=False, reason="preempted"), "branch", "b-tap")),
    "the second post of a press is refused": ({9}, lambda: plant(on("WHEELS", 1, ok=False, reason="stopped"), "branch", "b-none-wheels")),
    "a move begins after 260 ms": ({9}, lambda: plant(put(left=[[360.0, 500.0]]), "branch", "b-tap")),
    "a move moves nothing": ({9}, lambda: plant(put(left=[]), "branch", "b-none-tap")),
    "every move begins 40 ms late": ({9}, lambda: plant(put(left=[[165.0, 500.0]]), "branch", "b-tap", 16)),
    "no move of dev's moved": ({9}, lambda: plant(put(left=[]), "dev", "b-none-tap", 5)),
    "a held press drove 2.7 s": ({9}, lambda: plant(put(left=[[125.0, 2825.0]]), "branch", "b-long")),
    "a held press left the goal": ({9}, lambda: plant(put(live="g2"), "branch", "b-long")),
    "the goal behind a STOP is kept": ({9}, lambda: plant(do(on("GOAL", ok=True, reason=None), put(live="g2")), "branch", "b-tap-stop")),
    "the goal behind a STOP is said to be kept": ({9}, lambda: plant(on("GOAL", ok=True, reason=None), "branch", "b-tap-stop")),
    "it is refused and lives": ({9}, lambda: plant(put(live="g2"), "branch", "b-tap-stop")),
    # 10
    "a server error": ({10}, lambda: plant(put(ill=["/action 500"]), "dev", "a-well")),
    "a server error in a void run": ({1, 10}, lambda: void(ORDER, ill=["/action 500"])("dev", "b-tap", SLOW)),
    "a request with no answer, on dev": ({10}, lambda: plant(on("ZERO", end=None, status=None, ok=None), "dev", "b-none-wheels")),
    "a request answered after 31 s": ({10}, lambda: plant(on("LEFT", end=31005.0), "dev", "a-well")),
    "a request the server never had": ({10}, lambda: plant(drop("ZERO"), "dev", "b-none-wheels")),
    "the last STOP never came": ({10}, lambda: plant(drop("STOP"), "dev", "b-none-tap")),
    "the first STOP was refused": ({10}, lambda: plant(on("STOP", ok=False), "dev", "b-wheels-stop")),
    "a STOP was answered 401": ({10}, lambda: plant(on("STOP", status=401, ok=None), "dev", "b-none-tap")),
    "a command was answered 422": ({10}, lambda: plant(on("LEFT", status=422, ok=None), "dev", "b-none-tap")),
    "the plugin's post failed": ({10}, lambda: plant(put(plugin=dict(n=9, status={"200": 9}, failed=["ReadTimeout"])), "dev", "b-tap")),
    "the plugin's post was a 500": ({10}, lambda: plant(put(plugin=dict(n=9, status={"200": 8, "500": 1}, failed=[])), "branch", "b-tap")),
    "the plugin never posted": ({10}, lambda: plant(put(plugin=dict(n=0, status={}, failed=[])), "branch", "b-tap")),
    "the robot never rests": ({10}, lambda: plant(put(rested=False), "dev", "b-long")),
    "a run broke": ({10}, lambda: plant(broke, "dev", "b-long")),
}
FINE = {
    "the good set": whole,
    "dev shows a fault in 7 of 8": lambda: plant(as_branch("b-wheels"), "dev", "b-wheels"),
    "the turning tap ran 45 ms on": lambda: plant(put(left=[[-490.0, 45.0]]), "branch", "a-queue2"),
    "a motion began 8 ms after": lambda: plant(add("left", 8.0, 9.0), "branch", "a-queue2"),
    "nav2 drives 190 ms after both": lambda: plant(add("right", 2000.0, 2190.0), "branch", "b-wheels"),
    "nav2 drives before the goal's answer": lambda: plant(add("right", 1000.0, 1840.0), "branch", "b-wheels"),
    "a move begins after 240 ms": lambda: plant(put(left=[[340.0, 500.0]]), "branch", "b-tap"),
    "every move begins 28 ms late": lambda: plant(put(left=[[153.0, 500.0]]), "branch", "b-tap", 16),
    "five void attempts": lambda: [*whole(), *[STARTED] * 5],
    "a tap that outlasted the goal's answer is void": lambda: void(ORDER)("branch", "b-tap", SLOW),
}


def voids():
    q, tap = good("dev", "a-queue2", 0), good("branch", "b-tap", 0)
    mid, stop = good("branch", "b-mid-ros", 0), good("dev", "b-tap-stop", 0)
    late = {**tap, "cmds": [{**c, "end": 1900.0} if c["what"] == "LEFT" else c for c in tap["cmds"]]}
    return [("a good run", tap, False), ("the stack never started", STARTED, True),
            ("it broke after the first command", {"cell": "b-tap", "broke": "x"}, False),
            ("no tap waited", {**q, "waited": 0}, True), ("none turned", {**q, "turning": False}, True),
            ("Power-off never came", {**q, "fired": None, "waited": 0, "turning": False}, False),
            ("the move outlasted the answer", late, True),
            ("and the server failed", {**late, "ill": ["/action 500"]}, False),
            ("and the stub had not held the goal", {**late, "held": dict(at=1.0, for_ms=3.0, id="g2")}, False),
            ("a request with no answer", {**late, "cmds": [*late["cmds"], cmd("STOP", 9.0, None)]}, False),
            ("the mid tap was over", {**mid, "cmds": [{**c, "end": 1700.0} if c["what"] == "LEFT" else c for c in mid["cmds"]]}, True),
            ("no older goal at the STOP", {**stop, "older_live": False}, True)]


def check(judge=bars, tell=print):
    wrong = 0
    sets = [(name, set(), rows) for name, rows in FINE.items()] + [(name, *b) for name, b in BAD.items()]
    for name, want, rows in sets:
        miss = judge.judge(rows())[0]
        got = {n for n, bad in miss.items() if bad}
        wrong += got != want
        tell("ok   " if got == want else "WRONG", name, sorted(got), "" if got == want else f"wanted {sorted(want)}: {[m[:3] for m in miss.values() if m]}")
    for name, r, want in voids():
        ok = bool(judge.why_void(r)) == want
        wrong += not ok
        tell("ok   " if ok else "WRONG", "void:", name)
    tell(f"{len(BAD)} bad sets, {len(FINE)} good, {len(voids())} void checks, {wrong} wrong")
    return wrong


# (a line of bars.py's text, what it becomes). Each must turn a set or a void check above.
MUTATIONS = [
    ("BEGINS_MS, OVER_MS = 10.0, 50.0", "BEGINS_MS, OVER_MS = 13.0, 50.0"), ("BEGINS_MS, OVER_MS = 10.0, 50.0", "BEGINS_MS, OVER_MS = 7.0, 50.0"),
    ("BEGINS_MS, OVER_MS = 10.0, 50.0", "BEGINS_MS, OVER_MS = 10.0, 61.0"), ("BEGINS_MS, OVER_MS = 10.0, 50.0", "BEGINS_MS, OVER_MS = 10.0, 44.0"),
    ("NAV2_MS = 200.0", "NAV2_MS = 211.0"), ("NAV2_MS = 200.0", "NAV2_MS = 100.0"),
    ("FIRST_MS, FIRST_MEDIAN_MS, LONG_MS = 250.0, 30.0, 2800.0", "FIRST_MS, FIRST_MEDIAN_MS, LONG_MS = 261.0, 30.0, 2800.0"),
    ("FIRST_MS, FIRST_MEDIAN_MS, LONG_MS = 250.0, 30.0, 2800.0", "FIRST_MS, FIRST_MEDIAN_MS, LONG_MS = 150.0, 30.0, 2800.0"),
    ("FIRST_MS, FIRST_MEDIAN_MS, LONG_MS = 250.0, 30.0, 2800.0", "FIRST_MS, FIRST_MEDIAN_MS, LONG_MS = 250.0, 41.0, 2800.0"),
    ("FIRST_MS, FIRST_MEDIAN_MS, LONG_MS = 250.0, 30.0, 2800.0", "FIRST_MS, FIRST_MEDIAN_MS, LONG_MS = 250.0, 27.0, 2800.0"),
    ("FIRST_MS, FIRST_MEDIAN_MS, LONG_MS = 250.0, 30.0, 2800.0", "FIRST_MS, FIRST_MEDIAN_MS, LONG_MS = 250.0, 30.0, 2600.0"),
    ("SHOWN = 7", "SHOWN = 6"), ("SHOWN = 7", "SHOWN = 8"), ("TRIES = 6", "TRIES = 7"), ("TRIES = 6", "TRIES = 5"),
    ("DEV_LATE_MS, NAV2_DROVE_MS = 5.0, 1000.0", "DEV_LATE_MS, NAV2_DROVE_MS = 3.0, 1000.0"),
    ("TURN_DEG, TURN_OFF, TURN_MEDIAN = 180.0, 10.0, 5.0", "TURN_DEG, TURN_OFF, TURN_MEDIAN = 180.0, 12.0, 5.0"),
    ("TURN_DEG, TURN_OFF, TURN_MEDIAN = 180.0, 10.0, 5.0", "TURN_DEG, TURN_OFF, TURN_MEDIAN = 180.0, 10.0, 7.0"),
    ("STOP_ENDS_MS, STOP_LATE_MS = 1000.0", "STOP_ENDS_MS, STOP_LATE_MS = 1101.0"), ("HELD_MS = 1700.0", "HELD_MS = 10.0"),
    ("ANSWER_MS = 30000.0", "ANSWER_MS = 32000.0"),
    ("return max((c[\"end\"] for c in [*of(r, \"GOAL\"), *moves(r)] if answered(c)), default=0.0)", "return 0.0"),
    ("(a, read if b is None else b)", "(a, a if b is None else b)"),
    ("return h is not None and h[\"for_ms\"] is not None and h[\"for_ms\"] >= HELD_MS", "return ends(of(r, \"GOAL\")) > 1700"),
    ("return h is not None and h[\"for_ms\"] is not None and h[\"for_ms\"] >= HELD_MS", "return h is None or h[\"for_ms\"] >= HELD_MS"),
    ("return ends(mine) < goal", "return True"),
    ("return any(c[\"t\"] < goal < (c[\"end\"] if answered(c) else math.inf) for c in mine)", "return True"),
    ("if \"broke\" in r or r[\"ill\"] or any(not answered(c) for c in r[\"cmds\"]):", "if \"broke\" in r or any(not answered(c) for c in r[\"cmds\"]):"),
    ("if \"broke\" in r or r[\"ill\"] or any(not answered(c) for c in r[\"cmds\"]):", "if \"broke\" in r or r[\"ill\"]:"),
    ("and r[\"fired\"] is not None and (r[\"waited\"] < 1 or not r[\"turning\"])", "and (r[\"waited\"] < 1 or not r[\"turning\"])"),
    ("and (r[\"waited\"] < 1 or not r[\"turning\"])", "and r[\"waited\"] < 1"),
    ("and (r[\"waited\"] < 1 or not r[\"turning\"])", "and not r[\"turning\"]"),
    ("and held(r) and not in_order(r):", "and not in_order(r):"),
    ("return not (math.isfinite(a) and math.isfinite(b) and a - b <= by)", "return a - b > by"),
    ("return c[\"ok\"] is False and c[\"reason\"] == reason", "return c[\"ok\"] is False"),
    ("return c[\"ok\"] is False and c[\"reason\"] == reason", "return c[\"reason\"] == reason"),
    ("in on([*r[\"left\"], *r[\"right\"]], math.inf) if b > stop", "in on([*r[\"right\"]], math.inf) if b > stop"),
    ("in on([*r[\"left\"], *r[\"right\"]], math.inf) if b > stop", "in on([*r[\"left\"]], math.inf) if b > stop"),
    ("return r[\"over_ms\"] is not None and r[\"over_ms\"] <= STOP_ENDS_MS and not late", "return not late"),
    ("!= list(range(n)):", "== []:"), (" or \"+edits\" in \"\".join(s)", ""), (" or shas[\"dev\"] & shas[\"branch\"]", ""),
    ("len(s) != 1 or", "len(s) < 1 or"), ("if r[\"counted\"] is not True:", "if False:"), ("if why_void(r) != r[\"voided\"]:", "if False:"),
    ("r[\"watching\"] is not True", "r[\"watching\"] is None"), ("miss[1] += [f\"{(r['arm']", "_ = [f\"{(r['arm']"),
    ("if any(c[\"ok\"] and c[\"via\"] != want for c in of(r, \"LEFT\")):", "if False:"),
    ("if not (r[\"fired\"] or \"\").startswith(\"reserve held\"):", "if not r[\"fired\"]:"),
    ("or r[\"waited\"] != TAPS.get(cell, 2) - 1:", "or r[\"waited\"] < 1:"),
    ("or goal[0][\"t\"] >= min(c[\"t\"] for c in mine):", "or False:"),
    ("elif not held(r):", "elif False:"), ("if cell in AFTER and not ends(moves(r))", "if False and not ends(moves(r))"),
    ("return r[\"live\"] is not None and r[\"live\"] == (r[\"held\"] or {}).get(\"id\") and nav2_after(r) > NAV2_DROVE_MS", "return r[\"live\"] is not None and nav2_after(r) > NAV2_DROVE_MS"),
    ("return r[\"live\"] is not None and r[\"live\"] == (r[\"held\"] or {}).get(\"id\") and nav2_after(r) > NAV2_DROVE_MS", "return nav2_after(r) > NAV2_DROVE_MS"),
    (" and nav2_after(r) > NAV2_DROVE_MS", ""), ("return last > DEV_LATE_MS and any(c[\"ok\"] is True for c in waiters(r))", "return last > DEV_LATE_MS"),
    ("return last > DEV_LATE_MS and any(c[\"ok\"] is True for c in waiters(r))", "return any(c[\"ok\"] is True for c in waiters(r))"),
    ("spans = [*r[\"left\"], *r[\"right\"]]", "spans = r[\"left\"]"), ("for cell in (*A_FAULT, \"a-direct2\"):\n        for r in whole", "for cell in A_FAULT:\n        for r in whole"),
    ("for a, b in on(spans, math.inf)):", "for a, b in on(spans, 0.0)):"),
    ("for r in rows:\n        if r[\"arm\"] == \"branch\" and r[\"cell\"] in ENDED", "for r in every:\n        if r[\"arm\"] == \"branch\" and r[\"cell\"] in ENDED"),
    ("if r[\"live\"] is not None:\n                say(5", "if False:\n                say(5"), ("if nav2_after(r) > NAV2_MS:", "if False:"),
    ("ENDED = (*B_FAULT, \"b-mid-ros\")", "ENDED = B_FAULT"), ("if not all(refused(c, \"battery_poweroff\")", "if not any(refused(c, \"battery_poweroff\")"),
    ("if not usual or turner(r) != usual[0][0]:", "if False:"), (" or DROVE not in (g[0][\"detail\"] or \"\")", ""), (" or \"stop\" in g[0][\"detail\"]", ""),
    ("!= [True, True] or", "== [] or"), ("or abs(r[\"turned_deg\"] - TURN_DEG) > TURN_OFF", ""),
    ("if not g or g[0][\"ok\"] is not True or r[\"live\"] is None", "if not g or r[\"live\"] is None"),
    ("elif nav2_after(r) <= NAV2_DROVE_MS:", "elif False:"), ("if not stop_ends(r):", "if False:"),
    ("if any(c[\"ok\"] is not True for c in moves(r)) or not r[\"left\"]:", "if not r[\"left\"]:"),
    ("if any(c[\"ok\"] is not True for c in moves(r)) or not r[\"left\"]:", "if any(c[\"ok\"] is not True for c in moves(r)):"),
    ("if not moves(r) or any(c[\"ok\"] is not True for c in moves(r)):", "if not moves(r) or moves(r)[0][\"ok\"] is not True:"),
    ("if not first_motion(r) <= FIRST_MS:", "if False:"), ("if later_than(*pair, FIRST_MEDIAN_MS):", "if False:"),
    ("if ran < LONG_MS or r[\"live\"] is not None:", "if ran < LONG_MS:"),
    ("if not g or not refused(g[0], \"stopped\") or r[\"live\"] is not None:", "if not g or not refused(g[0], \"stopped\"):"),
    ("if not g or not refused(g[0], \"stopped\") or r[\"live\"] is not None:", "if r[\"live\"] is not None:"),
    ("if r[\"ill\"]:", "if False:"), ("if got != expected(r[\"cell\"]):", "if False:"), ("if not answered(c) or c[\"end\"] - c[\"t\"]", "if answered(c) and c[\"end\"] - c[\"t\"]"),
    ("if any(c[\"status\"] != 200 or c[\"ok\"] is not True for c in of(r, \"STOP\")):", "if False:"),
    ("if any(answered(c) and c[\"status\"] != 200 for c in r[\"cmds\"]):", "if False:"),
    ("(r[\"plugin\"][\"failed\"] or set(", "(set("), (" or set(r[\"plugin\"][\"status\"]) != {\"200\"}", ""),
    ("and r[\"rested\"] is not True:", "and False:"), ("say(10, r, f\"broke: {r['broke']}\")", "pass"),
]


def mutant(change):
    """What becomes of one change to the judge: None if a set above sees it."""
    text, (a, b) = Path(bars.__file__).read_text(), change
    if text.count(a) != 1:
        return f"STALE ({text.count(a)} times): {a}"
    other = types.ModuleType("mutant")
    exec(compile(text.replace(a, b), "mutant", "exec"), other.__dict__)
    try:
        return None if check(other, lambda *_: None) else f"NOT SEEN: {a}  ->  {b}"
    except Exception:  # noqa: BLE001 -- a judge that falls over is seen too
        return None


def mutate():
    with concurrent.futures.ProcessPoolExecutor(4) as x:
        missed = [m for m in x.map(mutant, MUTATIONS, chunksize=4) if m]
    print(*missed, f"{len(MUTATIONS) - len(missed)} of {len(MUTATIONS)} changes to the judge seen", sep="\n")
    return len(missed)


if __name__ == "__main__":
    sys.exit(int(bool(mutate() if "--mutate" in sys.argv else check())))
