# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.374.E: how often a real frame is dropped, and what the arrival rule does
with that. Reads stored rows only: no mission, no simulator, no detector.

    python evaluations/arrival-3374/dropped.py rates            recorded misses, gaps and call times
    python evaluations/arrival-3374/dropped.py finds F.jsonl .. 3.460.C's tuning rows, counted (they are on its branch)
    python evaluations/arrival-3374/dropped.py rule             the rule alone, by chance draws (a model, not the simulator)
    python evaluations/arrival-3374/dropped.py chance           what chance and a true gain do at F's sample sizes

`rule` models one robot standing within the radius with the target in view. It
draws a frame's answer and its bearing error, and applies the code's own steps:
two frames running inside 3 degrees arrive; a detected frame outside turns by
`turn_for`; the second missed tick running sends the robot away
(`_back_to_sighting`, then a frontier goal), and a robot sent away never comes
back, which the real one can. The range always passes and no turn is refused. So
it says what the dropped frames cost one stand, never a found rate.
"""
from __future__ import annotations

import json
import math
import random
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
EVAL = ROOT / "evaluations"
WALKS = ("inventory-346/heldout-live.json", "gpu-yoloe/yoloe-11s-seg_none.json")
# 3.91 B, criterion 5's still holds: metres, first and last frame.
HOLDS = ((0.5, 135, 144), (0.4, 160, 204), (0.3, 229, 283))
CLEAN = 0.05                # C10 point 1 of 3.460: under it an `absent` is a look
DRAWS = 20000
STAY_S = 20.0               # E3: no more waits at one place after this


def gaps(s):
    """Lengths of the runs of misses that have a detection on both sides."""
    return [m.end() - m.start() for m in re.finditer(r"(?<=D)a+(?=D)", s)]


def rates():
    out = {}
    for name in WALKS:
        by, kinds, pairs, runs, clean = {}, Counter(), Counter(), Counter(), 0
        for r in json.loads((EVAL / name).read_text())["records"]:
            by.setdefault(r["walk"], []).append(r)
        for rows in by.values():
            s = "".join(("D" if r["status"] == "detected" else "a") if r["visible"] else "." for r in rows)
            kinds.update(s)
            pairs.update(x + y for x, y in zip(s, s[1:]))
            runs.update(gaps(s))
            clean += sum(r["visible"] and r["status"] == "absent" and (r["score"] is None or r["score"] < CLEAN)
                         for r in rows)
        every = [r for rows in by.values() for r in rows]
        out[f"phone walks, {name}"] = {
            "in_view": kinds["a"] + kinds["D"], "missed": kinds["a"], "missed_clean_looks": clean,
            "missed_after_a_miss": [pairs["aa"], pairs["aa"] + pairs["aD"]],
            "missed_after_a_detection": [pairs["Da"], pairs["Da"] + pairs["DD"]],
            "gap_frames": dict(sorted(runs.items())),
            "detected_with_no_target": [sum(r["status"] == "detected" and not r["visible"] for r in every),
                                        sum(not r["visible"] for r in every)],
            "no_look": [sum(r["status"] == "unavailable" for r in every), len(every)]}
    frames = json.loads((EVAL / "tier-fusion-391" / "B5-replay-jetson.json").read_text())["frames"]
    for metres, first, last in HOLDS:
        kept = [f for f in frames if first <= f["seq"] <= last]
        s = "".join("D" if f["status"] == "detected" else "a" for f in kept)
        t = [f["captured_at"] for f in kept]
        out[f"phone walk held still at {metres} m, perceived on the Jetson"] = {
            "frames": len(s), "missed": s.count("a"),
            "missed_with_no_box": sum(f["status"] == "absent" and f["probability"] is None for f in kept),
            "longest_run_of_misses": max((len(m) for m in re.findall("a+", s)), default=0),
            "gaps_frames_and_seconds": [[m.end() - m.start(), round(t[m.end()] - t[m.start() - 1], 2)]
                                        for m in re.finditer(r"(?<=D)a+(?=D)", s)],
            "frame_s": round((t[-1] - t[0]) / (len(t) - 1), 3)}
    for name in ("B3", "B5"):
        rows = json.loads((EVAL / "tier-fusion-391" / f"{name}-replay-jetson.json").read_text())["frames"]
        live = [f for f in rows if f["perceived_live"]]
        out[f"phone walk {name}, perceived live"] = {
            "frames": len(live), "no_look": sum(f["live_status"] not in ("detected", "absent") for f in live)}
    calls, runs, none = [], 0, 0
    for path in sorted(EVAL.glob("jetson-perf-3136/board/run*/board/perc-p*.jsonl")):
        rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
        calls += [r["t1"] - r["t0"] for r in rows[1:]]      # the first one warms the models up
        none += sum(r["status"] not in ("detected", "absent") for r in rows)
        runs += 1
    calls.sort()
    out["Jetson bench, perception's loop"] = {
        "runs": runs, "calls": len(calls), "p50_s": round(calls[len(calls) // 2], 3),
        "p99_s": round(calls[int(0.99 * len(calls))], 3), "max_s": round(calls[-1], 3),
        "over_0.5_s": sum(c > 0.5 for c in calls), "no_look": none}
    return out


def finds(paths):
    """3.460.C's rows by arm: found, near (sighted, within 0.6 m, not found) and
    the same for the finds whose store held the target when they began."""
    rows = [json.loads(x) for p in paths for x in Path(p).read_text().splitlines()]
    out = {}
    for arm, which in (("sight", "first"), ("sight", "second")):
        kept = [r for r in rows if r["arm"] == arm and r["find"] == which]
        for name, some in (("all", kept), ("held", [r for r in kept if r["carried_target"] > 0])):
            lost = [r for r in some if r["outcome"] != "found"]
            vision = [r for r in lost if r["end_reason"].startswith("vision unavailable")]
            near = [r for r in lost if r["drawn"].get("detected", 0) and r["nearest_m"] <= 0.6]
            out[f"{which}, {name}"] = {"finds": len(some), "found": len(some) - len(lost), "near": len(near),
                                       "near_without_three_vision_failures": sum(r not in vision for r in near),
                                       "three_vision_failures": len(vision),
                                       "wrong_found": sum(r["wrong_found"] for r in some)}
    return out


def _errors():
    """Perception's recorded bearing errors, degrees (phone walks, 3.157)."""
    return json.loads((EVAL / "explore-sight-3157" / "scores.json").read_text())["sources"]["perc"]["B3"]["errors"]


def stand(rng, rates, hold_s, streak_held, close_in_held, turn_for, limit_s=60.0):
    """(arrived, seconds, how many dropped frames it outlived) for one stand."""
    off, t, missed, streak, misses, outlived = rng.uniform(-10, 10), 0.0, None, 0, 0, 0
    wait_from, stay_from, counted_at, gap = None, None, None, 0
    while t < limit_s:
        u = rng.random()
        t += rates["tick_s"]
        if u < rates["timed_out"]:                      # the step raises: nothing below it runs
            t += rates["timeout_s"]
            gap += 1
            continue
        again, fresh = rng.random() < 0.5, rng.random() < rates["missed"]
        if u < rates["timed_out"] + rates["no_look"]:
            dropped = True
        else:
            missed = missed if missed is not None and again else fresh
            dropped = missed
        if streak_held and counted_at is not None and t - counted_at > hold_s:
            streak, counted_at = 0, None
        if dropped:
            misses += 1
            gap += 1
            if not streak_held:
                streak = 0
            if wait_from is None:
                wait_from = t                           # the wait runs from the first dropped tick
            if close_in_held and t - wait_from <= hold_s and t - (stay_from or t) <= STAY_S:
                stay_from = stay_from or t
                misses = 0
            elif misses >= 2:                           # today's path, also once a wait is over
                return False, t, outlived
            continue
        misses, wait_from = 0, None
        measured = off + rates["bearing"](rng)
        if abs(measured) <= 3.0:
            outlived += streak > 0 and gap > 0
            streak, counted_at, gap = streak + 1, t, 0
            if streak >= 2:
                return True, t, outlived
        else:
            streak, counted_at, gap = 0, None, 0
            off -= math.copysign(turn_for(measured), measured)
    return False, t, outlived


def rule():
    from brain.tiered import turn_for
    errors = _errors()
    sets = {
        "3.460's stand-in": dict(missed=.22, no_look=1 / 7, timed_out=1 / 20, timeout_s=2.0, tick_s=.311,
                                 bearing=lambda r: r.gauss(0, 3)),
        "recorded, and its bearing error": dict(missed=.22, no_look=0., timed_out=0., timeout_s=0., tick_s=.58,
                                                bearing=lambda r: math.copysign(r.choice(errors), r.random() - .5)),
        "recorded at all ranges, 3 degrees": dict(missed=.22, no_look=0., timed_out=0., timeout_s=0., tick_s=.58,
                                                 bearing=lambda r: r.gauss(0, 3)),
        "recorded at 0.40 m (6 of 45), 3 degrees": dict(missed=6 / 45, no_look=0., timed_out=0., timeout_s=0.,
                                                        tick_s=.58, bearing=lambda r: r.gauss(0, 3)),
        "recorded at 0.3 m (39 of 55), 3 degrees": dict(missed=39 / 55, no_look=0., timed_out=0., timeout_s=0.,
                                                        tick_s=.58, bearing=lambda r: r.gauss(0, 3)),
    }
    out = {}
    for name, r in sets.items():
        out[name] = {}
        for arm, s, c, hold in (("today", False, False, 0.), ("streak held 3 s", True, False, 3.),
                                ("close-in waits 3 s", False, True, 3.), ("both, 1 s", True, True, 1.),
                                ("both, 2 s", True, True, 2.), ("both, 3 s", True, True, 3.),
                                ("both, 5 s", True, True, 5.)):
            rng = random.Random(f"{name}-{arm}")
            got = [stand(rng, r, hold, s, c, turn_for) for _ in range(DRAWS)]
            times = sorted(t for ok, t, _ in got if ok)
            out[name][arm] = {"arrived": round(len(times) / DRAWS, 3), "median_s": round(times[len(times) // 2], 1),
                              "p99_s": round(times[int(.99 * len(times))], 1)}
    return out


def _tail(k, n):
    """P(at least k heads of n)."""
    return sum(math.comb(n, i) for i in range(k, n + 1)) / 2 ** n


def chance():
    """Paired finds, switch on against off. `swap` is the share of pairs that a
    mere new draw turns each way: assumed, no run measured it."""
    out = {}
    for name, n, need, trues in (("held finds found", 114, .10, (0., .10, .15, .20)),
                                 ("all finds found", 480, .05, (0., .05, .08, .10))):
        for swap in (.05, .10):
            for true in trues:
                rng, met = random.Random(f"{name}{swap}{true}"), 0
                for _ in range(DRAWS // 10):
                    up = down = 0
                    for _ in range(n):
                        u = rng.random()
                        up += u < swap + true
                        down += swap + true <= u < 2 * swap + true
                    met += up - down >= need * n - 1e-9 and _tail(up, up + down) <= 0.05
                out[f"{name}: {n} pairs, +{need:.2f} and p <= 0.05; swap {swap:.2f}, true +{true:.2f}"] = \
                    round(met / (DRAWS // 10), 3)
    for name, n, more in (("wrong arrivals", 120, .05), ("finds with a blocked turn", 480, .05)):
        for swap in (.05, .10):
            for true in (0., .05, .10):
                rng, met = random.Random(f"{name}{swap}{true}"), 0
                for _ in range(DRAWS // 10):
                    worse = 0
                    for _ in range(n):
                        u = rng.random()
                        worse += (u < swap + true) - (swap + true <= u < 2 * swap + true)
                    met += worse <= more * n + 1e-9
                out[f"{name}: {n} pairs, at most +{more:.2f}; swap {swap:.2f}, true +{true:.2f}"] = \
                    round(met / (DRAWS // 10), 3)
    for n in (114, 480, 960):
        out[f"0 wrong of {n}: the 95% upper limit"] = round(1 - 0.05 ** (1 / n), 4)
    return out


def main(argv):
    what = {"rates": rates, "rule": rule, "chance": chance}
    if argv[:1] == ["finds"] and argv[1:]:
        got = finds(argv[1:])
    elif len(argv) == 1 and argv[0] in what:
        got = what[argv[0]]()
    else:
        raise SystemExit(__doc__)
    print(json.dumps(got, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
