# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.454: does the judge see each thing its bars are for? No server, no browser: made-up rows.

    python evaluations/stop-outlives-3454/judge_check.py

A good set passes every bar. Each bad row, alone in the good set, misses the bars it is made for
and no other."""
import copy
import sys

import count
from count import CELLS, CONTROL, FAULT, GO, HANG1, RUNS, SHOWS


def cmd(what, t, end, executed=True, reason=None, via=None, superseded=None):
    on = {"WHEELS": "wheels", "ZERO": "wheels", "GOAL": "goal"}.get(what, "action")
    return {"what": what, "on": on, "t": t, "end": end, "executed": executed, "reason": reason, "via": via,
            "superseded": superseded}


def good(arm, cell, i):
    c = CELLS[cell]
    n, fault = len(c["at"]), {None: "ok", "hang": "hang"}.get(c.get("bridge"), str(count.SLOW_S))
    via = {"direct": None, "ros": "ros", "fallback": "direct-fallback"}[c["drive"]]
    r = {"cell": cell, "arm": arm, "run": i, "attempt": 0, "sha": arm * 3, "voided": None, "nav2_drove": 0, "goal_lived": True if c.get("goal") else None, "ill": [], "rested": True,
         "stop_seen": c["stop"] is not None,
         "asked": {f"GET /goal {fault}": 3},
         "goal_reads": [[-1900.0, fault]]}
    if c.get("bridge") == "slow1":
        r["asked"]["POST /goal ok"] = 1
    if cell == "go-wheels":
        return {**r, "tap_ms": None, "stop_end": None, "right": [], "left": [[5.0, 1005.0]], "turned_after": [50.0, 0.0],
                "cmds": [cmd("WHEELS", 250.0 * k, 250.0 * k + 3) for k in range(count.HELD_POSTS)] + [cmd("ZERO", 1000.0, 1003.0)]}
    if c["stop"] is None:
        return {**r, "tap_ms": None, "stop_end": None, "right": [], "left": [[130.0, 130.0 + 1300 * n]],
                "cmds": [cmd("LEFT", 120.0 + k, 1400.0 * (k + 1), via=via) for k in range(n)],
                "turned_after": [90.0 * n if c["drive"] == "direct" else 210.0, 0.0]}
    # the first is the one that runs, or that the bridge holds; the rest wait behind it
    cmds = [cmd("LEFT", -2000.0 + k, 20.0, via=via) for k in range(n)]
    left = [[-1900.0, 3.0]]
    if cell in SHOWS and arm == "dev":
        left += [[20.0, 400.0]]
    elif cell in FAULT:
        for x in cmds[0 if cell in HANG1 else 1:]:
            x.update(executed=False, reason="stopped", via=None)
        left = [] if cell in HANG1 else left
    if c.get("wheels"):
        cmds[-1]["what"] = "WHEELS"
    if c.get("wheels") or c.get("goal"):
        cmds += [cmd("GOAL", 100.0, 110.0)] if c.get("goal") else [
            {**cmd("RIGHT", 400.0 + 250 * k, 405.0 + 250 * k), "on": "wheels"} for k in range(count.HELD_POSTS)]
        return {**r, "tap_ms": -5.0, "stop_end": 5.0, "cmds": cmds, "left": left, "right": [[410.0, 1410.0]],
                "turned_after": [1.0, 50.0]}
    cmds.append(cmd("RIGHT", 400.0, 1800.0, via=via))
    return {**r, "tap_ms": -5.0, "stop_end": 5.0, "cmds": cmds, "left": left, "right": [[410.0, 1750.0]],
            "turned_after": [1.0, 90.0]}


def rows():
    return [good(arm, cell, i) for (arm, cell), n in RUNS.items() for i in range(n)]


def pick(rs, arm, cell, i=0):
    return next(r for r in rs if (r["arm"], r["cell"], r["run"]) == (arm, cell, i))


BAD = []


def bad(bar, what):
    return lambda f: BAD.append((bar if isinstance(bar, tuple) else (bar,), what, f)) or f


@bad(1, "a run is missing")
def _(rs): rs.remove(pick(rs, "branch", "queue2"))


@bad(1, "a run is there twice")
def _(rs): rs.append(copy.deepcopy(pick(rs, "branch", "queue2")))


@bad(1, "the branch's code changed in the count")
def _(rs): pick(rs, "branch", "page8")["sha"] = "other"


@bad(1, "a cell voids too often, though each run is there")
def _(rs): rs += [{**good("branch", "page8", 0), "voided": "x"}] * (count.VOIDS + 1)


@bad(2, "a hung bridge that answered")
def _(rs): pick(rs, "branch", "page1-hang")["asked"]["GET /goal ok"] = 1


@bad(2, "a hung bridge nobody asked before the STOP")
def _(rs): pick(rs, "branch", "page1-hang")["goal_reads"] = []


@bad(2, "a hung bridge that held nothing")
def _(rs): pick(rs, "branch", "page8-hang")["cmds"][0]["end"] = -1990.0


@bad(2, "a healthy bridge that hung")
def _(rs): pick(rs, "branch", "page8")["asked"]["GET /goal hang"] = 1


@bad(2, "a fallback cell that drove through ROS")
def _(rs): pick(rs, "branch", "queue2-fallback")["cmds"][0]["via"] = "ros"


@bad(2, "a verb meant for ROS that fell back")
def _(rs): pick(rs, "branch", "page1-ros-slow")["cmds"][-1]["via"] = "direct-fallback"


@bad(3, "dev shows the fault too rarely")
def _(rs):
    for i in range(3):
        pick(rs, "dev", "queue2", i)["left"] = [[-1900.0, 3.0]]


@bad(4, "an older turn runs after the STOP")
def _(rs): pick(rs, "branch", "queue2", 19)["left"].append([20.0, 1330.0])


@bad(4, "an older turn runs while the new goal drives")
def _(rs): pick(rs, "branch", "goal-after")["left"].append([420.0, 700.0])


@bad(4, "a held press's old post moves it for 150 ms")
def _(rs): pick(rs, "branch", "wheels-hang")["left"] = [[10.0, 160.0]]


@bad(4, "an older turn never ends")
def _(rs): pick(rs, "branch", "page1-hang")["left"].append([1500.0, None])


@bad(4, "a turn starts 120 ms after the STOP, for a moment")
def _(rs): pick(rs, "branch", "page8-ros-hang")["left"].append([120.0, 130.0])


@bad(4, "an older turn runs after the next press began")
def _(rs):
    r = pick(rs, "branch", "queue2")
    r["left"].append([1800.0, 3100.0])
    r["turned_after"][0] = 90.0


@bad(4, "the body turned though the board's log says it stood")
def _(rs): pick(rs, "branch", "page8")["turned_after"][0] = 12.0


@bad(4, "the control moves after the STOP")
def _(rs): pick(rs, "dev", "page1")["left"] = [[-500.0, 300.0]]


@bad(4, "late from the tap, though not from the server")
def _(rs): pick(rs, "branch", "page1-hang").update(tap_ms=-300.0)


@bad(5, "a dropped tap says it ran")
def _(rs): pick(rs, "branch", "page8")["cmds"][3].update(executed=True, reason=None)


@bad(5, "a dropped tap gives another reason")
def _(rs): pick(rs, "branch", "page1-hang")["cmds"][0].update(reason="safety_distance")


@bad((5, 8), "a dropped tap has no answer")
def _(rs): pick(rs, "branch", "page1-ros-hang")["cmds"][0].update(end=None, reason=None)


@bad(5, "a tap that came after the STOP is told so too")
def _(rs): pick(rs, "branch", "page1")["cmds"].insert(1, cmd("LEFT", 5.0, 9.0, False, "stopped"))


@bad(6, "the press after the STOP turned 40 degrees")
def _(rs): pick(rs, "branch", "queue2")["turned_after"][1] = 40.0


@bad(6, "the press after the STOP is refused")
def _(rs): pick(rs, "branch", "page8")["cmds"][-1].update(executed=False, reason="safety_distance")


@bad(6, "the press after the STOP waits longer than on dev")
def _(rs):
    for r in rs:
        if (r["arm"], r["cell"]) == ("branch", "page1"):
            r["right"] = [[900.0, 2200.0]]


@bad(7, "a healthy tap is dropped")
def _(rs): pick(rs, "branch", "go8")["cmds"][5].update(executed=False, reason="preempted")


@bad(7, "a healthy tap says it ran and did not")
def _(rs): pick(rs, "branch", "go8")["turned_after"][0] = 630.0


@bad(7, "ROS turns less than on dev")
def _(rs):
    for r in rs:
        if (r["arm"], r["cell"]) == ("branch", "go8-ros"):
            r["turned_after"][0] = 150.0


@bad(7, "a healthy tap starts later than on dev")
def _(rs):
    for r in rs:
        if (r["arm"], r["cell"]) == ("branch", "go1"):
            r["left"] = [[230.0, 1530.0]]


@bad(6, "an older tap ends the new goal")
def _(rs): pick(rs, "branch", "goal-after")["goal_lived"] = False


@bad(6, "the new goal lives and does not drive")
def _(rs): pick(rs, "branch", "goal-after").update(right=[[410.0, 700.0]], turned_after=[1.0, 8.0])


@bad((5, 6), "the new goal is told stopped")
def _(rs): pick(rs, "branch", "goal-after")["cmds"][-1].update(executed=False, reason="stopped")


@bad(6, "a held press after the STOP does not drive")
def _(rs): pick(rs, "branch", "wheels-queue").update(right=[], turned_after=[1.0, 0.0])


@bad(6, "one press after the STOP waits a second, bridge healthy")
def _(rs): pick(rs, "branch", "queue2").update(right=[[1400.0, 2750.0]])


@bad(6, "one press after the STOP waits 3 s, bridge hung")
def _(rs): pick(rs, "branch", "page8-hang").update(right=[[3400.0, 4750.0]])


@bad(7, "a held press turns less than on dev")
def _(rs):
    for r in rs:
        if (r["arm"], r["cell"]) == ("branch", "go-wheels"):
            r["turned_after"][0] = 25.0


@bad((4, 8), "the STOP is never answered")
def _(rs): pick(rs, "branch", "page1").update(stop_end=None)


@bad(8, "the press after the STOP is never answered")
def _(rs): pick(rs, "branch", "queue2")["cmds"][-1].update(end=None)


@bad(8, "a server error")
def _(rs): pick(rs, "branch", "page8")["ill"] = ["/action 500"]


@bad(8, "a robot that never comes to rest, or a hold never let go")
def _(rs): pick(rs, "branch", "page8-ros-hang")["rested"] = False


@bad(8, "a run that broke after its STOP")
def _(rs):
    r = pick(rs, "branch", "queue2")
    kept = {k: r[k] for k in ("cell", "arm", "run", "attempt", "sha", "voided")}
    r.clear()
    r.update(kept, broke="ReadTimeout: x")


@bad((4, 5), "a STOP the server never saw: its times count from the first tap")
def _(rs):
    r = pick(rs, "branch", "queue2")
    r.update(stop_seen=False, stop_end=None)
    for x in r["cmds"][:2]:
        x.update(t=x["t"] + 2100, end=2700.0, executed=True, reason=None)


# Void: only for what was true before the STOP reached the server.
def voids():
    def of(cell, **k):
        return count.why_void({**good("branch", cell, 0), **k})
    q, h = good("branch", "queue2", 0), good("branch", "page1-hang", 0)
    late_left = copy.deepcopy(q["cmds"])
    late_left[1]["t"] = 3.0
    done = [{**x, "end": -50.0} for x in h["cmds"][:1]] + h["cmds"][1:]
    yield "a good run is not void", all(count.why_void(good(a, c, 0)) is None for a, c in RUNS), True
    yield "a stack that failed", bool(of("queue2", void="RuntimeError")), True
    yield "a tap lost before the STOP", bool(of("queue2", cmds=q["cmds"][1:])), True
    yield "a tap that came after the STOP", bool(of("queue2", cmds=late_left)), True
    yield "nothing waited behind a turn", bool(of("queue2", left=[[-1900.0, -900.0]])), True
    yield "nothing waited on the bridge", bool(of("page1-hang", cmds=done)), True
    yield "a STOP the server never saw is counted, not void", of("queue2", stop_seen=False, stop_end=None, cmds=late_left) is None, True
    yield "a tap answered 500 is counted, not void", of("page1-hang", ill=["/action 500"], cmds=done) is None, True
    yield "a run that broke after its STOP is counted, not void", count.why_void({"cell": "queue2", "broke": "x"}) is None, True
    yield "a STOP with no answer is counted, not void", of("queue2", stop_end=None) is None, True
    yield "motion after the STOP is counted, not void", of("queue2", left=[[-1900.0, 3.0], [20.0, 1330.0]]) is None, True
    yield "a lost press after the STOP is counted, not void", of("queue2", cmds=q["cmds"][:-1]) is None, True


if __name__ == "__main__":
    wrong = 0
    miss, _found = count.judge(rows())
    if any(miss.values()):
        wrong += 1
        print("the good set misses", {n: m[:3] for n, m in miss.items() if m})
    for bar, what, f in BAD:
        rs = rows()
        f(rs)
        got = [n for n, m in count.judge(rs)[0].items() if m]
        ok = got == list(bar)
        wrong += not ok
        print("ok  " if ok else "BAD ", f"bar {' and '.join(map(str, bar))}: {what}" + ("" if ok else f" (missed {got})"))
    for what, got, want in voids():
        wrong += got != want
        print("ok  " if got == want else "BAD ", f"void: {what}")
    assert set(CONTROL) | set(FAULT) | set(GO) == set(CELLS)
    print(f"{len(BAD)} bad sets, {wrong} wrong")
    sys.exit(bool(wrong))
