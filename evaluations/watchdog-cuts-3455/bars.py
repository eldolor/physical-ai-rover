# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.455's bars and their judge (the section's "The bars"). No server: rows in, verdicts out.

Every time in a row is ms from the moment the server had the first command; in a `held-stop` row, which
3.454's own code makes, from the STOP."""
import statistics

WAIT = ("hang", "slow", "brain")                    # a verb waits on the goal read, the plugin alive
VERBS = (*WAIT, "ok", "direct")                     # one LEFT of 30 degrees that nothing should end
RUNS = {("dev", "hang"): 40, ("branch", "hang"): 40, ("dev", "slow"): 20, ("branch", "slow"): 20,
        ("dev", "brain"): 20, ("branch", "brain"): 20, ("dev", "ok"): 10, ("branch", "ok"): 10,
        ("dev", "direct"): 5, ("branch", "direct"): 10, ("dev", "stop-early"): 5, ("branch", "stop-early"): 20,
        ("dev", "dies-wait"): 10, ("branch", "dies-wait"): 20, ("dev", "dies-mid"): 10, ("branch", "dies-mid"): 20,
        ("dev", "held"): 10, ("branch", "held"): 20, ("dev", "held-stop"): 5, ("branch", "held-stop"): 10}
VOIDS = 3
LIVE_MS = 500.0             # a plugin whose last answered post is no older than this is alive (ROS_SILENCE_S)
HELD_MS = {"hang": 1950.0, "slow": 1450.0, "brain": 1950.0, "direct": 1950.0, "dies-wait": 1950.0, "held": 1950.0}
VIA = {"direct": None, **dict.fromkeys(("hang", "slow", "brain", "ok", "stop-early", "dies-wait", "dies-mid"), "ros")}
CUT_SHOWN = 8               # of dev's 80 runs in WAIT
EARLY_SHOWN = 15             # of the branch's 20 `stop-early` runs: a LEFT the board never drove, or bar 6 asks nothing there
LIE_SHOWN = 8               # of dev's 10 `dies-wait` runs
HELD_RAN_MS, MID_MS, WAIT_END_MS, SLACK_MS = 150.0, 650.0, 1250.0, 50.0
LATE_MS, LATE_DEG = 100.0, 8.0                      # 3.454's bar 4
TURN_DEG, TURN_OFF, TURN_MEDIAN, START_MS = 30.0, 10.0, 4.0, 100.0
TURNS_OFF = 2               # of the branch's 100 turns, how many may be more than TURN_OFF out


def why_void(r):
    """Settled by the harness's own record alone, never by what the server did: the stack did not start,
    or the plugin (which is the harness's) was itself late, so the watchdog was right to judge it."""
    if "void" in r:
        return r["void"]
    if "broke" in r or r["ill"] or r["cell"] == "held-stop":
        return None
    if r["cell"] in (*WAIT, "ok", "stop-early") and r["post_gap_ms"] > LIVE_MS:
        return f"the harness's plugin was silent for {r['post_gap_ms']} ms"
    return None


def drove(r, cmd):
    """Did the board drive this command's way? (Every counted command is a LEFT; `pair` trials had a RIGHT.)"""
    first = r["right"][0][0] if r["right"] else float("inf")
    return bool(r["right"]) if cmd["what"] == "RIGHT" else any(a < first for a, _ in r["left"])


def cut_alive(r):
    """The watchdog's polls that said "stop" while the ROS plugin was posting."""
    return [f for f in r["fires"] if f["post_ago_ms"] <= LIVE_MS]


def start(r):
    return r["left"][0][0] if r["left"] else float("inf")


def end(r):
    return float("inf") if any(b is None for _, b in r["left"]) else max((b for _, b in r["left"]), default=0.0)


def median(xs):
    xs = list(xs)
    return statistics.median(xs) if xs else float("nan")


def judge(rows):
    """({bar: [what missed]}, {finding: value}). An empty list is a pass."""
    miss, found = {n: [] for n in range(1, 9)}, {}
    good = {k: [r for r in rows if (r["arm"], r["cell"]) == k and not r["voided"]] for k in RUNS}
    for k, n in RUNS.items():                                               # 1
        bad = sum((r["arm"], r["cell"]) == k and bool(r["voided"]) for r in rows)
        if sorted(r["run"] for r in good[k]) != list(range(n)) or bad > VOIDS:
            miss[1].append(f"{k}: {len(good[k])} of {n} runs, {bad} void")
    for arm in ("dev", "branch"):
        shas = {r["sha"] for r in rows if r["arm"] == arm}
        if len(shas) != 1 or any("+edits" in s for s in shas):
            miss[1].append(f"{arm}: {sorted(shas)}")
    for r in rows:                                                          # 8
        if not r["voided"] and ("broke" in r or r["ill"] or not r["rested"]):
            miss[8].append(f"{r['arm']} {r['cell']} {r['run']}: {r.get('broke') or r['ill'] or 'not at rest'}")
    good = {k: [r for r in v if "broke" not in r] for k, v in good.items()}

    def name(r):
        return f"{r['arm']} {r['cell']} {r['run']}"
    for (arm, cell), rs in good.items():                                    # 2
        for r in rs:
            if cell != "held-stop" and cell in HELD_MS and (r["cmds"][0]["end"] or 0) < HELD_MS[cell]:
                miss[2].append(f"{name(r)}: answered at {r['cmds'][0]['end']} ms, the read did not hold it")
            if cell in VIA and r["cmds"][0]["executed"] and r["cmds"][0]["via"] != VIA[cell]:
                miss[2].append(f"{name(r)}: went by {r['cmds'][0]['via']}")
    never = sum(not drove(r, r["cmds"][0]) for r in good["branch", "stop-early"])
    found["branch: stop-early runs whose LEFT never drove"] = f"{never} of {len(good['branch', 'stop-early'])}"
    if never < EARLY_SHOWN:
        miss[2].append(f"stop-early: {never} LEFTs never drove, wanted {EARLY_SHOWN}")
    waited = [r for c in WAIT for r in good["dev", c]]                      # 3
    cuts = [r for r in waited if cut_alive(r) and not r["left"]]
    lies = [r for r in good["dev", "dies-wait"] if not r["left"] and r["cmds"][0]["executed"]]
    found["dev: waiting verbs cut unmoved with the plugin alive"] = f"{len(cuts)} of {len(waited)}"
    found["dev: dies-wait verbs unmoved and answered executed"] = f"{len(lies)} of {len(good['dev', 'dies-wait'])}"
    if len(cuts) < CUT_SHOWN:
        miss[3].append(f"{len(cuts)} cut, wanted {CUT_SHOWN}")
    if len(lies) < LIE_SHOWN:
        miss[3].append(f"dies-wait: {len(lies)} shown, wanted {LIE_SHOWN}")
    for cell in (*WAIT, "ok", "stop-early"):                                      # 4
        miss[4] += [f"{name(r)}: stopped on a stamp {cut_alive(r)[0]['age_ms']} ms old"
                    for r in good["branch", cell] if cut_alive(r)]
    held = {a: [end(r) - start(r) if r["left"] else 0.0 for r in good[a, "held"]] for a in ("dev", "branch")}   # 5
    mid = {a: [end(r) - r["last_post"] for r in good[a, "dies-mid"]] for a in ("dev", "branch")}
    for what, by, most in (("held: ran", held, HELD_RAN_MS), ("dies-mid: drove past the last post", mid, MID_MS)):
        found[f"{what}, ms, median (most), dev / branch"] = " / ".join(
            f"{median(by[a]):.0f} ({max(by[a], default=0):.0f})" for a in by)
        miss[5] += [f"{what} {x:.0f} ms" for x in by["branch"] if x > most]
        if by["dev"] and by["branch"] and median(by["branch"]) > median(by["dev"]) + SLACK_MS:
            miss[5].append(f"{what}: the median is over dev's by more than {SLACK_MS:.0f} ms")
    for r in good["branch", "dies-wait"]:
        late = (r["cmds"][0]["end"] or float("inf")) - r["last_post"]
        if r["left"] or r["right"] or late > WAIT_END_MS:
            miss[5].append(f"{name(r)}: moved {r['left']}, or ended {late:.0f} ms after the last post")
    for r in good["branch", "held-stop"]:
        over = max([b - r["stop_end"] if b is not None else float("inf") for _, b in r["left"]] + [0.0])
        if over > LATE_MS or r["turned_after"][0] > LATE_DEG:
            miss[5].append(f"{name(r)}: {over:.0f} ms and {r['turned_after'][0]} deg after the STOP")
    for (arm, cell), rs in good.items():                                    # 6
        if arm == "dev" or cell == "held-stop":
            continue
        for r in rs:
            for c in r["cmds"]:
                if c["executed"] is not drove(r, c):
                    miss[6].append(f"{name(r)}: {c['what']} answered executed {c['executed']}, and drove: {drove(r, c)}")
                elif not c["executed"] and (
                        c["reason"] != "stopped" or (cell in ("dies-wait", "stop-early")
                                                     and ("watchdog" in (c["detail"] or "")) is not (cell == "dies-wait"))):
                    miss[6].append(f"{name(r)}: told {c['reason']}: {c['detail']}")
    off = []                                                                # 7
    for cell in VERBS:
        dev = [r for r in good["dev", cell] if r["left"]]
        mine = good["branch", cell]
        net = {id(r): r["turned"][0] - r["turned"][1] for r in (*dev, *mine)}
        off += [f"{name(r)}: turned {net[id(r)]:.1f} deg" for r in mine if abs(net[id(r)] - TURN_DEG) > TURN_OFF]
        miss[7] += [f"{name(r)}: never moved" for r in mine if not r["left"]]
        if dev and mine:
            a, b = median(net[id(r)] for r in dev), median(net[id(r)] for r in mine)
            s, t = median(map(start, dev)), median(map(start, mine))
            found[f"{cell}: median deg, first motion ms, dev / branch"] = f"{a:.1f} {s:.0f} / {b:.1f} {t:.0f}"
            if abs(a - b) > TURN_MEDIAN or not t - s <= START_MS:
                miss[7].append(f"{cell}: {b:.1f} deg from {t:.0f} ms, dev {a:.1f} from {s:.0f}")
    found[f"branch: turns more than {TURN_OFF:.0f} deg out"] = len(off)
    miss[7] += off if len(off) > TURNS_OFF else []
    miss[7] += [f"{name(r)}: the press after the STOP turned {r['turned_after'][1]} deg"
                for r in good["branch", "held-stop"] if r["turned_after"][1] < 30.0]
    return miss, found


def report(rows):
    miss, found = judge(rows)
    for k, v in found.items():
        print(f"{k}: {v}")
    for n, bad in miss.items():
        print(f"bar {n}: " + (f"MISS ({len(bad)})" if bad else "PASS"))
        for b in bad[:12]:
            print("   ", b)
    return int(any(miss.values()))
