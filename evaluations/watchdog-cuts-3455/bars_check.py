# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.455: does the judge see each thing its bars are for? No server: made-up rows.

    python evaluations/watchdog-cuts-3455/bars_check.py

A good set passes every bar. Each bad set differs in one thing, and misses its own bars and no other."""
import copy
import sys

from bars import RUNS, WAIT, judge, why_void

WD = "the watchdog stopped this LEFT before it moved the robot"


def cmd(what="LEFT", t=0.0, end=4000.0, executed=True, reason=None, detail=None, via="ros", superseded=None, deg=-30.0):
    return dict(what=what, t=t, end=end, executed=executed, reason=reason, detail=detail, via=via,
                superseded=superseded, turned_deg=deg)


def fire(at, age, ago):
    return dict(at=at, stamp=at - age, age_ms=age, age_before_ms=40, post_ago_ms=ago)


def cut(r, executed=True):
    """The fault: a poll on a stale stamp ends the verb with the plugin alive."""
    r.update(left=[], turned=[0.0, 0.0], fires=[fire(2020.0, 2019, 20)],
             cmds=[cmd(end=2056.0, executed=executed, superseded=True, deg=0.0, **({} if executed else dict(reason="stopped", detail=WD)))])


def good(arm, cell, i):
    r = dict(arm=arm, cell=cell, run=i, attempt=0, sha=arm * 3, voided=None, ill=[], rested=True, right=[],
             fires=[], last_post=4300.0, post_gap_ms=56, turned=[30.0, 0.0], left=[[2030.0, 3900.0]], cmds=[cmd()])
    if cell in WAIT and arm == "dev" and i % 4 == 0:
        cut(r)
    elif cell == "ok":
        r.update(left=[[25.0, 1900.0]], cmds=[cmd(end=2030.0)])
    elif cell == "direct":
        r["cmds"][0]["via"] = None
    elif cell == "stop-early":
        told = dict(executed=False, reason="stopped", detail="a stop ended this LEFT") if arm == "branch" else {}
        r.update(left=[], turned=[0.0, 0.0], cmds=[cmd(end=150.0, superseded=True, deg=0.0, **told)])
    elif cell == "dies-wait":
        at = 2024.0 if arm == "dev" else 2760.0
        told = dict(executed=False, reason="stopped", detail=WD) if arm == "branch" else {}
        r.update(left=[], turned=[0.0, 0.0], last_post=1670.0, fires=[fire(at, 1080, at - 1670)],
                 cmds=[cmd(end=at + 40, superseded=True, deg=0.0, **told)])
    elif cell == "dies-mid":
        r.update(left=[[36.0, 1313.0]], last_post=788.0, turned=[81.0, 0.0], cmds=[cmd(end=1358.0, superseded=True, deg=-81.0)],
                 fires=[fire(1841.0, 1051, 1050)])
    elif cell == "held":
        r.update(left=[[2016.0, 2070.0]], turned=[2.9, 0.0], cmds=[cmd("WHEELS", end=2017.0, via=None)], fires=[fire(2070.0, 2064, 9e6)])
    elif cell == "held-stop":
        r = {k: r[k] for k in ("arm", "cell", "run", "attempt", "sha", "voided", "ill", "rested")}
        r.update(stop_end=4.7, left=[], right=[[3258.0, 4005.0]], turned_after=[0.0, 39.8], cmds=[])
    return r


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


def told(**k):
    return lambda r: r["cmds"][0].update(k)


def broke(r):
    for k in ("left", "right", "cmds", "fires", "turned", "ill", "rested"):
        r.pop(k)
    r["broke"] = "ReadTimeout"


def no_fault(rows):
    fine = good("branch", "hang", 0)
    for r in rows:
        if r["arm"] == "dev" and r["cell"] in WAIT:
            r.update(copy.deepcopy({k: fine[k] for k in ("left", "turned", "fires", "cmds")}))
    return rows


BAD = {
    "a run is missing": ({1}, lambda: whole()[1:]),
    "a run is there twice": ({1}, lambda: [*whole(), good("branch", "ok", 0)]),
    "four voids in a cell": ({1}, lambda: whole() + [{**good("branch", "ok", 0), "voided": "x"}] * 4),
    "two shas in an arm": ({1}, lambda: plant(put(sha="other"), "branch", "ok")),
    "an edited checkout": ({1}, lambda: [{**r, "sha": r["sha"] + "+edits"} if r["arm"] == "branch" else r for r in whole()]),
    "the read did not hold the verb": ({2}, lambda: plant(told(end=700.0), "branch", "hang")),
    "the late read was not late": ({2}, lambda: plant(told(end=900.0), "dev", "slow")),
    "a held post was not held": ({2}, lambda: plant(told(end=20.0), "branch", "held")),
    "the verb went by the fallback": ({2}, lambda: plant(told(via="direct-fallback"), "branch", "ok")),
    "a dead plugin's verb went by the fallback": ({2}, lambda: plant(told(via="direct-fallback"), "branch", "dies-mid")),
    "every early STOP came after it drove": ({2}, lambda: plant(lambda r: (r.update(left=[[32.0, 86.0]]), r["cmds"][0].update(executed=True)), "branch", "stop-early", 20)),
    "dev does not show the cut": ({3}, lambda: no_fault(whole())),
    "dev answers a dead plugin's verb rightly": ({3}, lambda: plant(told(executed=False, reason="stopped", detail=WD), "dev", "dies-wait", 3)),
    "a cut verb, answered as on dev": ({4, 6, 7}, lambda: plant(cut, "branch", "hang")),
    "a cut verb, answered rightly": ({4, 7}, lambda: plant(lambda r: cut(r, False), "branch", "slow")),
    "the brain's verb cut": ({4, 7}, lambda: plant(lambda r: cut(r, False), "branch", "brain")),
    "a cut after it moved": ({4}, lambda: plant(put(fires=[fire(3000.0, 1100, 20)]), "branch", "ok")),
    "a held post runs a second": ({5}, lambda: plant(put(left=[[2016.0, 3020.0]]), "branch", "held")),
    "every held post a little longer": ({5}, lambda: plant(put(left=[[2016.0, 2126.0]]), "branch", "held", 20)),
    "a held post runs 210 ms": ({5}, lambda: plant(put(left=[[2016.0, 2226.0]]), "branch", "held")),
    "a held post never ends": ({5}, lambda: plant(put(left=[[2016.0, None]]), "branch", "held")),
    "the wheels outlive the plugin": ({5}, lambda: plant(put(left=[[36.0, 1880.0]]), "branch", "dies-mid")),
    "every dead plugin's motion 60 ms longer": ({5}, lambda: plant(put(left=[[36.0, 1373.0]]), "branch", "dies-mid", 20)),
    "a verb moves with the plugin dead": ({5, 6}, lambda: plant(put(left=[[2100.0, 2500.0]]), "branch", "dies-wait")),
    "a verb waits on a dead plugin": ({5}, lambda: plant(told(end=3600.0), "branch", "dies-wait")),
    "a verb ends 1.6 s after the last post": ({5}, lambda: plant(told(end=3270.0), "branch", "dies-wait")),
    "a held post moves after the STOP": ({5}, lambda: plant(put(left=[[1400.0, 1500.0]]), "branch", "held-stop")),
    "it turned 9 deg after the STOP": ({5}, lambda: plant(put(turned_after=[9.0, 39.8]), "branch", "held-stop")),
    "an unmoved verb says executed": ({6}, lambda: plant(told(executed=True, reason=None), "branch", "dies-wait")),
    "an unmoved verb does not name the watchdog": ({6}, lambda: plant(told(detail="a stop"), "branch", "dies-wait")),
    "an unmoved verb is a veto": ({6}, lambda: plant(told(reason="safety_distance"), "branch", "dies-wait")),
    "a verb a STOP ended unmoved says executed": ({6}, lambda: plant(told(executed=True), "branch", "stop-early")),
    "a STOP is told as the watchdog's": ({6}, lambda: plant(told(detail=WD), "branch", "stop-early")),
    "a STOP is told as a newer driver": ({6}, lambda: plant(told(reason="preempted"), "branch", "stop-early")),
    "a verb that ran says it did not": ({6}, lambda: plant(told(executed=False, reason="stopped"), "branch", "ok")),
    "a cut verb that had turned says it did not": ({6}, lambda: plant(told(executed=False), "branch", "dies-mid")),
    "three turns far out": ({7}, lambda: plant(put(turned=[41.0, 0.0]), "branch", "hang", 3)),
    "every turn 5 deg short": ({7}, lambda: plant(put(turned=[25.0, 0.0]), "branch", "ok", 10)),
    "every verb starts 200 ms late": ({7}, lambda: plant(put(left=[[2230.0, 3900.0]]), "branch", "hang", 40)),
    "the press after the STOP is lost": ({7}, lambda: plant(put(turned_after=[0.0, 0.0]), "branch", "held-stop")),
    "a server error": ({8}, lambda: plant(put(ill=["/action 500"]), "branch", "ok")),
    "the robot never rests": ({8}, lambda: plant(put(rested=False), "dev", "ok")),
    "a run broke": ({8}, lambda: plant(broke, "branch", "ok")),
}


def main():
    wrong = 0
    fine = {"the good set": whole(), "two turns far out": plant(put(turned=[41.0, 0.0]), "branch", "hang", 2),
            "a held post runs 190 ms": plant(put(left=[[2016.0, 2206.0]]), "branch", "held"),
            "a verb ends 1.4 s after the last post": plant(told(end=3070.0), "branch", "dies-wait"),
            "a LEFT that moved a little before the STOP": plant(lambda r: (r.update(left=[[32.0, 86.0]]), r["cmds"][0].update(executed=True, reason=None)), "branch", "stop-early")}
    for name, rows in fine.items():
        got = {n: bad for n, bad in judge(rows)[0].items() if bad}
        wrong += bool(got)
        print("ok   " if not got else "WRONG", name, got or "")
    for name, (want, rows) in BAD.items():
        got = {n for n, bad in judge(rows())[0].items() if bad}
        wrong += got != want
        print("ok   " if got == want else "WRONG", name, sorted(got), "" if got == want else f"wanted {sorted(want)}")
    row = good("branch", "hang", 0)
    voids = [("a good run", row, False), ("the harness's plugin was late", {**row, "post_gap_ms": 700}, True),
             ("the plugin was late and the server failed", {**row, "post_gap_ms": 700, "ill": ["/action 500"]}, False),
             ("the plugin was killed on purpose", {**good("branch", "dies-wait", 0), "post_gap_ms": 2500}, False),
             ("the stack never started", {"cell": "ok", "void": "RuntimeError"}, True),
             ("it broke after the command", {"cell": "ok", "broke": "x"}, False)]
    for name, r, want in voids:
        ok = bool(why_void(r)) == want
        wrong += not ok
        print("ok   " if ok else "WRONG", "void:", name)
    print(f"{len(BAD)} bad sets, {len(fine)} good, {len(voids)} void checks, {wrong} wrong")
    return int(bool(wrong))


if __name__ == "__main__":
    sys.exit(main())
