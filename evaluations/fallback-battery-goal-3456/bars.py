# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.456's bars and their judge (the section's "The bars", with amendment 1). No server: rows in, verdicts out.

Every time in a row is ms. In an `a-` row zero is the moment Power-off latched (`a-well`: the first tap), in a
`b-` row the moment the server had the first command of the run that is not a STOP. A span is [from, to] of the
board's own wheel setpoints, `to` None while it was still on as the log was read. LEFT is the person, RIGHT is
nav2 (or, inside a tap under `drive: ros`, the tap's own correction)."""
import collections
import math
import statistics

A_FAULT, B_FIRST = ("a-queue2", "a-queue8"), ("b-wheels-stop", "b-wheels", "b-tap", "b-tap-direct", "b-brain-tap")
B_FAULT = (*B_FIRST, "b-mid-direct")
MID, AFTER, NONE = ("b-mid-direct", "b-mid-ros"), ("b-after-wheels", "b-after-tap"), ("b-none-wheels", "b-none-tap")
FAULT = (*A_FAULT, *B_FAULT)
OTHER = ("a-well", "a-direct2", *AFTER, *NONE, "b-long", "b-tap-stop", "b-mid-ros")
RUNS = {**{("dev", c): 8 for c in FAULT}, **{("branch", c): 16 for c in FAULT},
        **{("dev", c): 5 for c in OTHER}, **{("branch", c): 10 for c in OTHER}}
ENDED = (*B_FAULT, "b-mid-ros")                 # the goal must not outlive the move
STOPS = ("b-wheels-stop", "b-tap-stop")         # an older goal, and a STOP that is ending it
TAPS = {"a-queue8": 8}                          # else 2
WHEELS = {"b-long": 12}                         # posts of a held press, else 2
DRIVE = {"a-queue2": "fallback", "a-queue8": "fallback", "a-well": "fallback", "b-tap": "ros", "b-brain-tap": "ros",
         "b-mid-ros": "ros", "b-none-tap": "ros", "b-after-tap": "ros", "b-tap-stop": "ros"}    # else direct
VIA = {"fallback": "direct-fallback", "ros": "ros", "direct": None}
TRIES = 6
SHOWN = 7                                       # of dev's 8 runs of a fault cell
DEV_LATE_MS, NAV2_DROVE_MS = 5.0, 1000.0
BEGINS_MS, OVER_MS = 10.0, 50.0                 # amendment 1: after Power-off latched
NAV2_MS = 200.0                                 # amendment 1: after the goal's answer and the move's end
TURN_DEG, TURN_OFF, TURN_MEDIAN = 180.0, 10.0, 5.0
STOP_ENDS_MS, STOP_LATE_MS = 1000.0, 100.0
FIRST_MS, FIRST_MEDIAN_MS, LONG_MS = 250.0, 30.0, 2800.0        # 250: amendment 1
HELD_MS = 1700.0                                # the stub is told to hold a goal's post for 1,800
ANSWER_MS = 30000.0
DROVE = "a person drove"


def of(r, *what):
    return [c for c in r["cmds"] if c["what"] in what]


def moves(r):
    return of(r, "LEFT", "WHEELS", "ZERO")


def expected(cell):
    """What a run of the cell sends."""
    if cell.startswith("a-"):
        return {"LEFT": TAPS.get(cell, 2)}
    press = cell in ("b-wheels-stop", "b-wheels", "b-long", "b-after-wheels", "b-none-wheels")
    want = {"WHEELS": WHEELS.get(cell, 2), "ZERO": 1} if press else {"LEFT": 1}
    return {**want, "STOP": 2 if cell in STOPS else 1, **({} if cell in NONE else {"GOAL": 1})}


def answered(c):
    return c["end"] is not None


def ends(cmds):
    """The last answer's time; never, if one has none."""
    return max((c["end"] if answered(c) else math.inf for c in cmds), default=math.inf)


def on(spans, read):
    return [(a, read if b is None else b) for a, b in spans]


def both(r):
    """The later of the goal's answer and the move's end. One that never came does not hide what nav2 drove."""
    return max((c["end"] for c in [*of(r, "GOAL"), *moves(r)] if answered(c)), default=0.0)


def nav2_after(r):
    """ms that nav2 drove after the goal's answer and the move's end, until the run's last STOP."""
    since, until = both(r), r["watched_ms"]
    return sum(max(0.0, min(b, until) - max(a, since)) for a, b in on(r["right"], r["read_ms"]))


def held(r):
    """Did the stub, by its own record, keep the goal's post for its time and then give it to nav2?"""
    h = r["held"]
    return h is not None and h["for_ms"] is not None and h["for_ms"] >= HELD_MS


def in_order(r):
    goal, mine = ends(of(r, "GOAL")), moves(r)
    if r["cell"] in B_FIRST:
        return ends(mine) < goal
    return any(c["t"] < goal < (c["end"] if answered(c) else math.inf) for c in mine)


def why_void(r):
    """Only what the section allows. A run that broke after its first command, a server error or a request with no
    answer is never void, and neither is a goal that the stub did not hold: that may be the server's doing."""
    if "void" in r:
        return r["void"]
    if "broke" in r or r["ill"] or any(not answered(c) for c in r["cmds"]):
        return None
    if r["cell"] in (*A_FAULT, "a-direct2") and r["fired"] is not None and (r["waited"] < 1 or not r["turning"]):
        return "no tap turned with one waiting as Power-off latched"
    if r["cell"] in STOPS and not r["older_live"]:
        return "the older goal was not live at the STOP"
    if r["cell"] in (*B_FIRST, *MID) and held(r) and not in_order(r):
        return "the move and the goal's answer came in the other order"
    return None


def first_motion(r):
    """ms from the move's reaching the server to the person's first motion."""
    t = min((c["t"] for c in moves(r)), default=math.inf)
    return min((a - t for a, _ in r["left"] if a >= t), default=math.inf)


def median(xs):
    xs = list(xs)
    return statistics.median(xs) if xs else math.inf


def later_than(branch, dev, by):
    """Is branch's median more than `by` above dev's? One that never moved, on either arm, has no median: a miss."""
    a, b = median(branch), median(dev)
    return not (math.isfinite(a) and math.isfinite(b) and a - b <= by)


def refused(c, reason):
    return c["ok"] is False and c["reason"] == reason


def stop_ends(r):
    """Does the run's last STOP end the goal in time, with no motion after it, either way?"""
    stop = of(r, "STOP")[-1:]
    if not stop or not answered(stop[0]) or stop[0]["status"] != 200:
        return False
    late = [b for a, b in on([*r["left"], *r["right"]], math.inf) if b > stop[0]["end"] + STOP_LATE_MS]
    return r["over_ms"] is not None and r["over_ms"] <= STOP_ENDS_MS and not late


def judge(rows):
    """({bar: [what missed]}, {finding: value}). An empty list is a pass."""
    miss, found = {n: [] for n in range(1, 11)}, {}

    def say(n, r, why):
        miss[n].append(f"{r['arm']} {r['cell']} {r['run']}{' (void)' if r['voided'] else ''}: {why}")
    kept = {k: [r for r in rows if (r["arm"], r["cell"]) == k and not r["voided"]] for k in RUNS}
    whole = {k: [r for r in rs if "broke" not in r] for k, rs in kept.items()}
    # 1: every run is there, of one build an arm, and the watcher watched
    for k, n in RUNS.items():
        if sorted(r["run"] for r in kept[k]) != list(range(n)):
            miss[1].append(f"{k}: runs {sorted(r['run'] for r in kept[k])}, not 0 to {n - 1}")
    tried = collections.Counter((r["arm"], r["cell"], r["run"]) for r in rows)
    miss[1] += [f"{k}: {n} attempts" for k, n in tried.items() if n > TRIES]
    miss[1] += [f"{(r['arm'], r['cell'])} is no cell of the count" for r in rows if (r["arm"], r["cell"]) not in RUNS]
    shas = {arm: {r["sha"] for r in rows if r["arm"] == arm} for arm in ("dev", "branch")}
    if any(len(s) != 1 or "+edits" in "".join(s) for s in shas.values()) or shas["dev"] & shas["branch"]:
        miss[1].append(f"shas: {shas}")
    for r in rows:
        if r["counted"] is not True:
            say(1, r, "not marked counted")
        if "void" not in r and "broke" not in r and r["cell"].startswith("a-") and r["watching"] is not True:
            say(1, r, "the ladder was not watched")
        if why_void(r) != r["voided"]:
            say(1, r, f"void as {r['voided']!r}, and by the row {why_void(r)!r}")
    every = [r for rs in whole.values() for r in rs]
    # 2: the fault is the one meant
    for r in every:
        cell = r["cell"]
        want = VIA[DRIVE.get(cell, "direct")]
        if any(c["ok"] and c["via"] != want for c in of(r, "LEFT")):
            say(2, r, f"a tap went by {[c['via'] for c in of(r, 'LEFT')]}, not {want}")
        if cell in (*A_FAULT, "a-direct2"):
            if not (r["fired"] or "").startswith("reserve held"):
                say(2, r, f"Power-off by {r['fired']!r}")
            elif not r["turning"] or r["waited"] != TAPS.get(cell, 2) - 1:
                say(2, r, f"{r['waited']} taps waited, turning: {r['turning']}")
        if cell in (*B_FIRST, *MID, "b-long", "b-tap-stop"):
            goal, mine = of(r, "GOAL"), moves(r)
            if not goal or not mine or goal[0]["t"] >= min(c["t"] for c in mine):
                say(2, r, "the server did not have the goal before the move")
            elif not held(r):
                say(2, r, f"the stub's own record of the goal's post: {r['held']}")
            elif cell in (*B_FIRST, *MID) and not in_order(r):
                say(2, r, "the move and the goal's answer came in the other order")
        if cell in AFTER and not ends(moves(r)) < min((c["t"] for c in of(r, "GOAL")), default=-math.inf):
            say(2, r, "the move was not over before the goal was sent")
        if cell in STOPS and not r["older_live"]:
            say(2, r, "no older goal at the STOP")
    # 3: dev shows it
    for cell in FAULT:
        def shows(r):
            if cell in B_FAULT:
                return r["live"] is not None and r["live"] == (r["held"] or {}).get("id") and nav2_after(r) > NAV2_DROVE_MS
            last = max((b for _, b in on([*r["left"], *r["right"]], math.inf)), default=0.0)
            return last > DEV_LATE_MS and any(c["ok"] is True for c in waiters(r))
        n = sum(shows(r) for r in whole["dev", cell])
        found[f"dev shows {cell}"] = f"{n} of {len(kept['dev', cell])}"
        if n < SHOWN:
            miss[3].append(f"{cell}: dev shows it in {n}")
    # 4: nothing begins after Power-off latched, and what was on is over
    for cell in (*A_FAULT, "a-direct2"):
        for r in whole["branch", cell]:
            spans = [*r["left"], *r["right"]]
            if any(a > BEGINS_MS for a, _ in spans):
                say(4, r, f"a motion began {max(a for a, _ in spans)} ms after Power-off latched")
            if any(a <= BEGINS_MS and b > OVER_MS for a, b in on(spans, math.inf)):
                say(4, r, f"the motion that was on ended at {[b for a, b in spans if a <= BEGINS_MS][-1]}")
    # 5: the goal does not outlive the move, in void runs too
    for r in rows:
        if r["arm"] == "branch" and r["cell"] in ENDED and "void" not in r and "broke" not in r:
            if r["live"] is not None:
                say(5, r, "a goal is live 2.5 s after its answer")
            if nav2_after(r) > NAV2_MS:
                say(5, r, f"nav2 drove {nav2_after(r):.0f} ms after both")
    # 6: what they are told
    for cell in (*A_FAULT, "a-direct2"):
        usual = collections.Counter(turner(r) for r in whole["dev", cell]).most_common(1)
        for r in whole["branch", cell]:
            if not all(refused(c, "battery_poweroff") for c in waiters(r)):
                say(6, r, f"the waiting taps: {[(c['ok'], c['reason']) for c in waiters(r)]}")
            if not usual or turner(r) != usual[0][0]:
                say(6, r, f"the tap that turned: {turner(r)}, on dev {usual}")
    for cell in ENDED:
        for r in whole["branch", cell]:
            g = of(r, "GOAL")
            if not g or not refused(g[0], "stopped") or DROVE not in (g[0]["detail"] or "") or "stop" in g[0]["detail"]:
                say(6, r, f"the goal: {g and (g[0]['ok'], g[0]['reason'], g[0]['detail'])}")
    # 7: a healthy pack on the fallback
    for r in whole["branch", "a-well"]:
        if [c["ok"] for c in of(r, "LEFT")] != [True, True] or abs(r["turned_deg"] - TURN_DEG) > TURN_OFF:
            say(7, r, f"{[c['ok'] for c in of(r, 'LEFT')]}, {r['turned_deg']} deg")
    turns = [median(r["turned_deg"] for r in whole[arm, "a-well"]) for arm in ("dev", "branch")]
    found["a-well degrees, dev and branch"] = turns
    if not (all(map(math.isfinite, turns)) and abs(turns[0] - turns[1]) <= TURN_MEDIAN):
        miss[7].append(f"median turn, dev and branch: {turns}")
    # 8: a goal sent after the move is kept, and a STOP ends it
    for cell in AFTER:
        for r in whole["branch", cell]:
            g = of(r, "GOAL")
            if not g or g[0]["ok"] is not True or r["live"] is None or r["live"] != (r["held"] or {}).get("id"):
                say(8, r, f"the goal was not kept: {g and (g[0]['ok'], g[0]['reason'])}, live {r['live']}")
            elif nav2_after(r) <= NAV2_DROVE_MS:
                say(8, r, f"nav2 drove {nav2_after(r):.0f} ms")
            if any(c["ok"] is not True for c in moves(r)) or not r["left"]:
                say(8, r, f"the move before it: {[(c['what'], c['ok'], c['reason']) for c in moves(r)]}, motion {r['left']}")
            if not stop_ends(r):
                say(8, r, f"after the STOP: goal over in {r['over_ms']} ms, motion {r['right'][-1:]}")
    # 9: a move drives at once
    for cell in (c for c in (*B_FAULT, *OTHER) if c.startswith("b-") and c not in AFTER):
        for r in whole["branch", cell]:
            if not moves(r) or any(c["ok"] is not True for c in moves(r)):
                say(9, r, f"the move: {[(c['what'], c['ok'], c['reason']) for c in moves(r)]}")
            if not first_motion(r) <= FIRST_MS:
                say(9, r, f"first motion after {first_motion(r):.0f} ms")
        pair = [[first_motion(r) for r in whole[arm, cell]] for arm in ("branch", "dev")]
        found[f"first motion {cell}, dev and branch"] = [round(median(p), 1) for p in reversed(pair)]
        if later_than(*pair, FIRST_MEDIAN_MS):
            miss[9].append(f"{cell}: median first motion, branch and dev: {[median(p) for p in pair]}")
    for r in whole["branch", "b-long"]:
        ran = sum(b - a for a, b in on(r["left"], r["read_ms"]))
        if ran < LONG_MS or r["live"] is not None:
            say(9, r, f"the press drove {ran:.0f} ms, live {r['live']}")
    for r in whole["branch", "b-tap-stop"]:
        g = of(r, "GOAL")
        if not g or not refused(g[0], "stopped") or r["live"] is not None:
            say(9, r, f"the goal: {g and (g[0]['ok'], g[0]['reason'])}, live {r['live']}")
    # 10: the server stays well, both arms, void runs too
    for r in rows:
        if "void" in r:
            continue
        if "broke" in r:
            say(10, r, f"broke: {r['broke']}")
            continue
        if r["ill"]:
            say(10, r, f"{r['ill']}")
        got = collections.Counter(c["what"] for c in r["cmds"])
        if got != expected(r["cell"]):
            say(10, r, f"the server had {dict(got)} of {expected(r['cell'])}")
        slow = [c["what"] for c in r["cmds"] if not answered(c) or c["end"] - c["t"] > ANSWER_MS]
        if slow:
            say(10, r, f"no answer in 30 s: {slow}")
        if any(c["status"] != 200 or c["ok"] is not True for c in of(r, "STOP")):
            say(10, r, "a STOP was not carried out")
        if any(answered(c) and c["status"] != 200 for c in r["cmds"]):
            say(10, r, f"{[(c['what'], c['status']) for c in r['cmds'] if c['status'] != 200]}")
        if r["plugin"] is not None and (r["plugin"]["failed"] or set(r["plugin"]["status"]) != {"200"}):
            say(10, r, f"the plugin's posts: {r['plugin']}")
        if r["cell"].startswith("b-") and r["rested"] is not True:
            say(10, r, "no rest, or nav2's hold not let go, within 15 s")
    found["slowest post of the plugin, ms"] = max((r["plugin"].get("slowest_ms", 0) for r in rows if r.get("plugin")), default=None)
    found["void"] = [f"{r['arm']} {r['cell']} {r['run']}: {r['voided']}" for r in rows if r["voided"]]
    found["degrees after Power-off, dev and branch"] = [
        max((r["turned_deg"] for c in A_FAULT for r in whole[arm, c]), default=None) for arm in ("dev", "branch")]
    found["nav2 after both on the branch, most ms"] = max(
        (nav2_after(r) for r in rows if r["arm"] == "branch" and r["cell"] in ENDED and "live" in r), default=None)
    return miss, found


def at_poweroff(r):
    """The taps the server had and had not answered as Power-off latched, in their order."""
    return [c for c in of(r, "LEFT") if c["t"] < 0 and (not answered(c) or c["end"] > 0)]


def turner(r):
    """What the tap that turned was told: the first of them, as the lock is taken in turn."""
    return next(((c["ok"], c["reason"]) for c in at_poweroff(r)), None)


def waiters(r):
    return at_poweroff(r)[1:]
