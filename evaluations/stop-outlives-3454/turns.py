# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.454's turn check: is a turn on the branch worse than on dev? (the section's "The turn check")

    python evaluations/stop-outlives-3454/turns.py trial ROWS.jsonl --dev /path/to/a/dev/checkout [--runs 1]
    python evaluations/stop-outlives-3454/turns.py run ROWS.jsonl --dev /path/to/a/dev/checkout
    python evaluations/stop-outlives-3454/turns.py judge ROWS.jsonl
    python evaluations/stop-outlives-3454/turns.py power        # no server: what these sizes can show

`count.py`'s stack, cells and void rules, unchanged. Each row also keeps the body's true heading at
20 Hz and the board's setpoints, both in ms from the moment the server had the STOP (no STOP: from
just before the first tap), so an older command's motion and a new turn's own correction can be told apart.
"""
import argparse
import collections
import concurrent.futures
import json
import math
import sys
import threading
from pathlib import Path

import count
import numpy as np
from count import BLOCK, TRIES, VOIDS

ARMS = ("dev", "branch")
ROS = ("page1-ros", "page8-ros")
RUNS = {"go1": 150, **dict.fromkeys(ROS, 150)}                   # of each arm
# the last commit that touched the code under test, in 25ce179f5 and in de9ac1d86
SHAS = {"branch": "e08733ff78e4a63acc530749b9f55a08422b2b2e", "dev": "e5d8df06f560c1054ea8285a053f18de4b53ab98"}
AFTER_MS, OLD_DEG, OFF_DEG, LONG_MS = 100.0, 8.0, 5.0, 300.0
TURN_DEG, GAP_MS = 12.0, 500        # a turn ends this near 90 degrees (the count's bar 6); the heading log's longest hole
ALPHA, SHUFFLES = 0.01, 99_999
TESTS = {   # what is averaged over an arm's runs: cells, does a change either way count, and a change that matters
    "3a angle": (("go1",), True, 2.0),                          # degrees
    "3b spread": (("go1",), False, 0.5),                        # part of dev's spread
    "3c off by more than 5": (("go1",), False, 0.10),           # share of the turns
    "3d correction time": (ROS, False, 500.0),                  # ms
    "3e length of the turn": (ROS, False, 1000.0),              # ms
    "3f corrected over 0.3 s": (ROS, False, 0.10),              # share of the turns
}

_facts, _why_void = count.facts, count.why_void


def facts(reqs, log, asked, t0, stop_tap, truth):
    zero = next((r["t"] for r in reqs if r["p"].endswith("/stop")), t0)
    return {**_facts(reqs, log, asked, t0, stop_tap, truth),
            "heading": [[round(1000 * (t - zero)), round(d, 2)] for t, d in truth],
            "setpoints": [[round(1000 * (e["t"] - zero), 1), e["left"], e["right"]] for e in log]}


def why_void(r):
    """The count's rule, and this harness's own heading log with a hole in it: that says nothing of either arm."""
    why = _why_void(r)
    if why or "void" in r or "broke" in r or r["ill"]:
        return why
    h = [x[0] for x in r["heading"]]
    holes = [b - a for a, b in zip(h, h[1:]) if b - a > GAP_MS]
    if holes or not h or (r["setpoints"] and h[-1] < r["setpoints"][-1][0]):
        return f"the heading log has a hole: {holes or 'it ends before the wheels do'}"
    return None


# ---------- what a row says ----------
def steps(r, a, b):
    """The heading's steps, right positive, inside [a, b] ms; a step across an edge gives its part."""
    out = []
    for (t, x), (u, y) in zip(r["heading"], r["heading"][1:]):
        inside = min(u, b) - max(t, a)
        if inside > 0:
            out.append(((y - x + 180) % 360 - 180) * inside / (u - t))
    return out


def angle(r):
    """go1: the net degrees to the left that one tap turned."""
    return -sum(steps(r, -math.inf, math.inf))


def asked(r):
    return next((x["t"] for x in r["cmds"] if x["what"] == "RIGHT"), math.inf)


def press(r):
    """(start, end) of the new press's turn: from its first setpoint, to the right, to the last one's end."""
    start = min((a for a, _ in r["right"] if a >= asked(r)), default=math.inf)
    ends = [math.inf if b is None else b for a, b in (*r["left"], *r["right"]) if a >= start]
    return start, max(ends, default=math.inf)


def corrections(r):
    return [(a, b) for a, b in r["left"] if a >= press(r)[0]]


def old_motion(r):
    """Bar 2: (setpoints from 100 ms after the STOP's answer that are no part of the new press, degrees left from the
    answer itself to that press). To the right too: an old turn's own correction goes that way."""
    since, until = r["stop_end"], press(r)[0]
    late = [s for side, end in ((r["left"], until), (r["right"], asked(r))) for s in side
            if s[0] < end and (s[1] is None or s[1] > since + AFTER_MS)]
    return late, -sum(d for d in steps(r, since, until) if d < 0)


def old_ran(r):
    """LEFT commands from before the STOP that ran to their end after it."""
    return [x for x in count.older(r) if x["executed"] and not x["superseded"] and x["end"] > 0]


# ---------- the test: whole blocks change arms ----------
def shuffled(blocks, two_sided, n=SHUFFLES, seed=3454):
    """(branch's mean less dev's, p) by a permutation test. `blocks` is [(cell, arm, [value of each run])]: the
    five runs of one stack stay together, and a block changes arms only with blocks of its own cell."""
    rng, total = np.random.default_rng(seed), np.zeros((n + 1, 2))
    size = {a: sum(len(v) for _, arm, v in blocks if arm == a) for a in ARMS}
    for cell in sorted({c for c, _, _ in blocks}):
        mine = sorted((b for b in blocks if b[0] == cell), key=lambda b: b[1] == "branch")
        sums, k = np.array([sum(b[2]) for b in mine], float), sum(b[1] == "branch" for b in mine)
        put = np.argsort(rng.random((n + 1, len(mine))), axis=1)
        put[0] = np.arange(len(mine))                           # the first is what was measured
        got = sums[put]
        total += np.stack([got[:, :len(mine) - k].sum(1), got[:, len(mine) - k:].sum(1)], 1)
    diff = total[:, 1] / size["branch"] - total[:, 0] / size["dev"]
    seen = np.abs(diff - diff[1:].mean()) if two_sided else diff
    return float(diff[0]), float((seen >= seen[0] - 1e-9).mean())


def tests(turned, corrected, lasted, **how):
    """{test: (branch less dev, p, dev's mean)}, from {(cell, arm, block): [value of each run]} of each measure."""
    both = {a: [x for (_, arm, _), v in turned.items() if arm == a for x in v] for a in ARMS}
    mid = {a: float(np.median(v)) for a, v in both.items()}
    of = {"3a angle": turned,
          "3b spread": {k: [abs(x - mid[k[1]]) for x in v] for k, v in turned.items()},
          "3c off by more than 5": {k: [abs(x - 90) > OFF_DEG for x in v] for k, v in turned.items()},
          "3d correction time": corrected, "3e length of the turn": lasted,
          "3f corrected over 0.3 s": {k: [x > LONG_MS for x in v] for k, v in corrected.items()}}
    out = {}
    for t, by in of.items():
        diff, p = shuffled([(k[0], k[1], v) for k, v in by.items()], TESTS[t][1], **how)
        dev = float(np.mean([x for k, v in by.items() if k[1] == "dev" for x in v]))
        out[t] = (diff / dev if t == "3b spread" and dev else diff, p, dev)
    return out


# ---------- the bars ----------
def broken(r):
    """Why a run that is not void is still no turn to compare. It misses bar 1, on either arm."""
    if "broke" in r or r["ill"] or not r["rested"]:
        return r.get("broke") or r["ill"] or "never at rest"
    stop = count.CELLS[r["cell"]]["stop"] is not None
    if any(x["end"] is None for x in r["cmds"]) or (stop and r["stop_end"] is None):
        return "unanswered"
    want, via = ("RIGHT", "ros") if stop else ("LEFT", None)
    mine = [x for x in r["cmds"] if x["what"] == want]
    if len(mine) != 1 or not mine[0]["executed"] or mine[0]["via"] != via:
        return f"the {want} tap was not carried out: {mine}"
    if not r["heading"] or (stop and math.inf in press(r)):
        return "no turn was logged"
    deg = sum(steps(r, press(r)[0], math.inf)) if stop else angle(r)
    return None if abs(deg - 90) <= TURN_DEG else f"the {want} tap turned {deg:.1f} degrees"


def judge(rows, **how):
    miss, found, name = {n: [] for n in (1, 2, 3)}, {}, "{arm} {cell} {run}".format_map
    kept = [r for r in rows if not r["voided"]]
    for arm in ARMS:
        for cell, n in RUNS.items():
            ids = sorted(r["run"] for r in kept if (r["arm"], r["cell"]) == (arm, cell))
            bad = sum((r["arm"], r["cell"]) == (arm, cell) for r in rows) - len(ids)
            if ids != list(range(n)) or bad > VOIDS:
                miss[1].append(f"{arm} {cell}: {len(ids)} of {n} runs, {bad} void")
        if {r["sha"] for r in rows if r["arm"] == arm} != {SHAS[arm]}:
            miss[1].append(f"{arm} ran another commit")
    miss[1] += [f"{name(r)}: {broken(r)}" for r in kept if broken(r)]
    good = [r for r in kept if not broken(r)]
    for r in rows:                                              # a void or broken run too, if its STOP was answered
        if r["arm"] == "branch" and r["cell"] in ROS and r.get("stop_end") is not None:
            late, deg = old_motion(r)
            if late or deg > OLD_DEG or old_ran(r):
                miss[2].append(f"{name(r)}: old setpoints {late}, {deg:.1f} deg left, {len(old_ran(r))} old ran on")
    turned, corrected, lasted = (collections.defaultdict(list) for _ in range(3))
    for r in good:
        k = (r["cell"], r["arm"], r["run"] // BLOCK)
        if r["cell"] == "go1":
            turned[k].append(angle(r))
        else:
            corrected[k].append(sum(b - a for a, b in corrections(r)))
            lasted[k].append(press(r)[1] - press(r)[0])
    if {(k[0], k[1]) for k in (*turned, *lasted)} != {(c, a) for c in RUNS for a in ARMS}:
        miss[3].append("a cell of an arm has no turn")
        return miss, found
    for t, (diff, p, dev) in tests(turned, corrected, lasted, **how).items():
        found[t] = f"branch less dev {diff:+.3g}{' of dev' if t == '3b spread' else ''}, dev {dev:.4g}, p {p:.4f}"
        if p < ALPHA:
            miss[3].append(f"{t}: {found[t]}")
    ros = [r for r in good if r["cell"] in ROS]
    found["old motion"] = {a: f"{max(old_motion(r)[1] for r in ros if r['arm'] == a):.1f} deg left at most" for a in ARMS}
    # no bar: a left setpoint long before the new turn is done would not look like a correction
    found["degrees right when a correction began, least"] = {
        a: round(min((sum(steps(r, press(r)[0], s[0])) for r in ros if r["arm"] == a for s in corrections(r)),
                     default=math.nan), 1) for a in ARMS}
    found["longest gap in the heading, ms"] = max(b[0] - a[0] for r in good for a, b in zip(r["heading"], r["heading"][1:]))
    found["void"] = [f"{name(r)}: {r['voided']}" for r in rows if r["voided"]]
    return miss, found


def report(rows):
    miss, found = judge(rows)
    for k, v in found.items():
        print(f"{k}: {v}")
    for n, m in miss.items():
        print(f"bar {n}: {'PASS' if not m else f'MISS ({len(m)}) ' + '; '.join(m[:5])}")
    return any(miss.values())


# ---------- what these sizes can show, from the count's own rows ----------
def power(sims=1000, n=999):
    print(f"runs an arm: {RUNS}")
    old = [json.loads(x) for x in (Path(__file__).parent / "counted.jsonl").read_text().splitlines()]
    by = collections.defaultdict(list)                          # single 90 degree turns, whole blocks, about 90
    for r in old:
        c = count.CELLS[r["cell"]]
        if r["cell"] == "go1" or (r["cell"] in ("page1", *count.QUEUE, *count.HANG1, *count.HANG8)
                                  and r["cell"] not in ("wheels-queue", "wheels-hang", "page1-ros-slow", "goal-after")):
            by[r["cell"], r["arm"], r["run"] // BLOCK].append(r["turned_after"][0 if c["stop"] is None else 1])
    mean = {c: np.mean([x for k, v in by.items() if k[0] == c for x in v]) for c in {k[0] for k in by}}
    turns = np.array([np.array(v) - mean[k[0]] + 90 for k, v in by.items()])
    ros = np.array([[sum(b - a for a, b in corrections(r)), press(r)[1] - press(r)[0]] for r in old if r["cell"] in ROS])
    long = ros[ros[:, 0] > LONG_MS]
    print(f"from {turns.size} single turns and {len(ros)} turns under ROS, {len(long)} of them corrected over 0.3 s; {sims} made-up checks each")
    rng = np.random.default_rng(1)

    def once(shift=0.0, wide=1.0, off=0.0, corrected=0.0, slow=0.0):
        t, c, s = {}, {}, {}
        for a in ARMS:
            b = a == "branch"
            for i in range(RUNS["go1"] // BLOCK):
                x = turns[rng.integers(len(turns))]
                x = 90 + (x - 90) * (wide if b else 1) + shift * b
                far = b * (rng.random(BLOCK) < off)
                t["go1", a, i] = list(np.where(far, 90 + 6 * rng.choice((-1, 1), BLOCK), x))
            for cell in ROS:
                for i in range(RUNS[cell] // BLOCK):
                    x = ros[rng.integers(len(ros), size=BLOCK)]
                    more = (b * (rng.random(BLOCK) < corrected))[:, None] * long[rng.integers(len(long), size=BLOCK)]
                    c[cell, a, i], s[cell, a, i] = list(x[:, 0] + more[:, 0]), list(x[:, 1] + slow * b)
        return tests(t, c, s, n=n, seed=int(rng.integers(2**31)))

    def share(names, **change):
        return np.mean([any(got[t][1] < ALPHA for t in names) for got in (once(**change) for _ in range(sims))])
    equal = [{t: v[1] < ALPHA for t, v in once().items()} for _ in range(4 * sims)]
    print("two equal arms:", {t: round(float(np.mean([e[t] for e in equal])), 4) for t in TESTS},
          "any:", round(float(np.mean([any(e.values()) for e in equal])), 4))
    more = f"corrected (each adds {long[:, 0].mean():.0f} ms)"
    for names, key, tries in (("3a", "shift", (0.75, 1.0, 1.25, 1.5, 2.0)), ("3b", "wide", (1.3, 1.4, 1.5, 1.6)),
                              ("3c", "off", (0.08, 0.10, 0.12, 0.15, 0.20)), ("3d", "corrected", (0.1, 0.15, 0.2, 0.3, 0.4)),
                              ("3e", "slow", (300, 400, 500, 600, 1000)), ("3f", "corrected", (0.08, 0.10, 0.12, 0.15, 0.20))):
        t = [x for x in TESTS if x[:2] == names]
        print(f"{t[0]}: {more if key == 'corrected' else key}", {x: round(float(share(t, **{key: x})), 2) for x in tries})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["trial", "run", "judge", "power"])
    ap.add_argument("rows", nargs="?")
    ap.add_argument("--dev", type=Path, help="the dev arm: a checkout of de9ac1d86")
    ap.add_argument("--runs", type=int, default=1, help="of a trial, each arm and cell")
    ap.add_argument("--lanes", type=int, default=3)
    a = ap.parse_args()
    if a.what == "power":
        sys.exit(power())
    if a.what == "judge":
        sys.exit(report([json.loads(x) for x in Path(a.rows).read_text().splitlines()]))
    out, repos = Path(a.rows), {"dev": a.dev, "branch": count.REPO}
    shas = {k: count.sha(v) for k, v in repos.items()}
    if shas != SHAS:
        ap.error(f"the arms are {shas}")
    if out.exists():
        ap.error(f"{out} exists: the check runs once")
    count.facts, count.why_void = facts, why_void
    lock, todo = threading.Lock(), []
    for cell, n in RUNS.items():
        n = a.runs if a.what == "trial" else n
        for at in range(0, n, BLOCK):                           # a block of each arm in turn, dev first in every other pair
            for arm in ARMS[::1 if at // BLOCK % 2 else -1]:
                todo.append((at / n, arm, cell, range(at, min(at + BLOCK, n))))
    todo.sort(key=lambda j: j[0])                               # the cells side by side to the end

    def lane(job):
        _, arm, cell, ids = job
        tried = dict.fromkeys(ids, 0)
        while any(n < TRIES for n in tried.values()):
            done = set()
            for r in count.block(cell, repos[arm], [i for i in ids if tried[i] < TRIES], tried):
                with lock, open(out, "a") as f:
                    f.write(json.dumps({**r, "arm": arm, "sha": shas[arm], "counted": a.what == "run"}) + "\n")
                print(arm, cell, r["run"], r["voided"] and "void: " + r["voided"] or "ok", flush=True)
                if r["voided"] is None:
                    done.add(r["run"])
            tried.update(dict.fromkeys(done, TRIES))
    with concurrent.futures.ThreadPoolExecutor(a.lanes) as x:
        for f in [x.submit(lane, j) for j in todo]:
            f.result()
