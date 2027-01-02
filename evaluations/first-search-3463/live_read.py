# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.463.C: is nav2 held by the veto on its way to a far place, as the harness's
navigator is? Read from live SIMULATOR runs already recorded in `evaluations/`.
It runs nothing. The rules are the section's, written before any was opened.

    python evaluations/first-search-3463/live_read.py      # writes live.json

Of each frontier or view goal:
* a *far hold*: it ended stalled, aborted or timed out, over FAR_M from the
  goal, at a wall refusal run of HOLD_S (`scan_footprint`, `floor_band`,
  `depth_grid`) or on a `veto_stall` at one;
* *held at all*: the veto refused it at a wall for HOLD_S without a gap of over
  GAP_S, anywhere on the way and however it ended. Most of these brains are
  older than 3.245 and waited where today's gives the goal up at 3 s, so this is
  the most that today's could charge. It counts goals that then got there.
"""
import gzip
import importlib.util
import json
import math
import re
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVALS = HERE.parent
FAR_M, HOLD_S, GAP_S, RADIUS_M, LIMIT = 0.75, 3.0, 1.0, 0.6, 3
WALLS = ("scan_footprint", "floor_band", "depth_grid")
FAILED = ("stalled", "aborted", "timeout")
HOME, COMPLEX, SCALED, STAIRS = "home_first_floor", "complex_house", "scaled_house", "scaled_house_stairs"

# (the brain's log, its house). All at the 20 cm stop: each robot log's own refusals say "<= 20cm".
LIKE = [(f"slam-345/{a}-{n}/explore_brain.log", HOME) for a in ("baseline", "fix") for n in (1, 2, 3)]
LIKE += [(f"slam-367/{a}-run-{n}/explore_brain.log.gz", HOME) for a in "ABC" for n in (1, 2, 3)]
LIKE += [(f"slam-368/run-{n}/explore_brain.log.gz", HOME) for n in (1, 2, 3)]
LIKE += [(f"floor-374/b2b-run-20261012-{n}/explore_brain.log.gz", HOME) for n in (200559, 202918, 205133)]
LIKE += [(f"carried-no-memory-3205/{n}.log.gz", COMPLEX) for n in (
    "live-b1-logs/run-20261124-035441/brain-1795514084", "live-b2-logs/run-20261124-043937/brain-1795516779",
    "live-b3-logs/run-20261124-052313/brain-1795519396")]
LIKE += [(f"{n}/explore_brain.log.gz", STAIRS) for n in (
    "drops-3249/s5-logs", "nav2-cancel-3260/c6-logs", "nav2-cancel-3260/e5-logs")]
# The simulated house, with the whole stack on the Jetson. These brains have today's 3 s rule (3.260.D).
LIKE += [(f"soak-brain-record-3342/board/{n}/brain.log", h) for n, h in (
    ("run1/board/m000", HOME), ("run1/board/m001", COMPLEX), ("run5-slippers-MISS/board/m000", COMPLEX))]
# Printed and not used: which of the section's five conditions it fails, or what sets it apart.
UNLIKE = [(f"carried-no-memory-3205/{n}.log.gz", COMPLEX, "3: on a saved map") for n in (
    "live-b1-logs/run-20261124-035441/brain-1795515822", "live-b2-logs/run-20261124-043937/brain-1795518525",
    "live-b3-logs/run-20261124-052313/brain-1795521147")]
PHANTOM = "false near returns put in by SIM_DEPTH_PHANTOM=0.6; not one of the five, set apart after it was read"
UNLIKE += [("near-field-3252/live-logs/explore_brain.log.gz", SCALED, PHANTOM),
           ("nav2-cancel-3260/d6-logs/explore_brain.log.gz", SCALED, PHANTOM),
           ("mujoco-3329/B3/b7/logs/run-20261206-224519/explore_brain.log.gz", SCALED,
            "another body (MuJoCo); not one of the five, set apart after it was read")]

EVENT = re.compile(r"^(\d+\.\d+) \w+ explore (?:mission=\S+ )?explore (\{.*\})\s*$")
REFUSED = re.compile(r"^(\d+\.\d+) WARNING server (?:mission=\S+ )?refused \(safety_distance\) for ros: (.*)$")
TAG = re.compile(r"\((%s)" % "|".join(WALLS))


def _open(path):
    return gzip.open(path, "rt", errors="replace") if path.suffix == ".gz" else open(path, errors="replace")


def missions(path):
    out = []
    with _open(path) as f:
        for line in f:
            if "mission started: " in line:
                out.append({"t0": float(line.split()[0]), "end": None, "goals": [], "vetoes": []})
            if not out:
                continue
            m = out[-1]
            if m["end"] is None and ("mission ended" in line or " exhausted: " in line):
                m["end"] = float(line.split()[0])
            e = EVENT.match(line)
            if not e:
                continue
            t, e = float(e[1]), json.loads(e[2])
            if e["event"] == "goal_sent":
                m["goals"].append({"t": t, "kind": e["kind"], "goal": e["goal"]})
            elif e["event"] == "goal_ended" and m["goals"]:
                m["goals"][-1].update(end=t, state=e["state"], at=(e.get("pose") or [None])[:2])
            elif e["event"] == "veto_stall":
                m["vetoes"].append((t, e.get("source")))
    return out


def wall_refusals(path):
    """Of the robot servers whose logs lie beside the brain's: (time, which)."""
    out = []
    for p in sorted(path.parent.glob("*robot*.log*")):
        with _open(p) as f:
            for line in f:
                m = REFUSED.match(line)
                tag = m and TAG.search(m[2])
                if tag:
                    out.append((float(m[1]), tag[1]))
    return sorted(out)


def runs(times):
    out = []
    for t in times:
        if out and t - out[-1][1] <= GAP_S:
            out[-1][1] = t
        else:
            out.append([t, t])
    return [r for r in out if r[1] - r[0] >= HOLD_S]


def lost(goals):
    """Places with LIMIT of these goals, each within RADIUS_M of the place's first."""
    places = []
    for g in goals:
        near = next((p for p in places if math.dist(p[0], g["goal"]) <= RADIUS_M), None)
        if near:
            near[1] += 1
        else:
            places.append([g["goal"], 1])
    return sum(n >= LIMIT for _, n in places)


def read(name, house):
    path = EVALS / name
    m, walls = missions(path)[0], wall_refusals(path)
    small = [g for g in m["goals"] if g["kind"] == "small_room" and "end" in g]
    goals = [g for g in m["goals"] if g["kind"] in ("frontier", "view") and "end" in g]
    for g in goals + small:
        mine = [(t, tag) for t, tag in walls if g["t"] <= t <= g["end"]]
        held = runs([t for t, _ in mine])
        # Explore ends a goal at 3 s by its own clock, so its last refusal can be a period short of 3 s.
        # It logs the stall before the goal's end, so none of a goal's own comes after it.
        stalled = any(g["t"] <= t <= g["end"] and s in WALLS for t, s in m["vetoes"])
        g["held"] = bool(held) or stalled
        at_the_end = any(g["end"] - r[1] <= 2.0 for r in held) or stalled
        g["far"] = (g["state"] in FAILED and at_the_end and None not in g["at"]
                    and math.dist(g["at"], g["goal"]) > FAR_M)
    end = m["end"] or max(g["end"] for g in goals)
    return {"run": name, "house": house, "hours": round((end - m["t0"]) / 3600, 3), "goals": len(goals),
            "reached": sum(g["state"] == "succeeded" for g in goals), "far_holds": sum(g["far"] for g in goals),
            "held_at_all": sum(g["held"] for g in goals), "lost_to_far_holds": lost([g for g in goals if g["far"]]),
            "lost_to_any_hold": lost([g for g in goals if g["held"]]),
            "small_room_goals": len(small), "small_room_reached": sum(g["state"] == "succeeded" for g in small),
            "small_room_held": sum(g["held"] for g in small),
            "wall_refusals": dict(Counter(tag for t, tag in walls if m["t0"] <= t <= end).most_common())}


def upper(n):
    """The upper end of the two-sided 95% Poisson interval of a count."""
    lo, hi = float(n), n + 10.0 * math.sqrt(n + 1) + 10.0
    for _ in range(80):
        mid, term, total = (lo + hi) / 2, 1.0, 1.0
        for k in range(1, n + 1):
            term *= mid / k
            total += term
        lo, hi = (mid, hi) if total * math.exp(-mid) > 0.025 else (lo, mid)
    return hi


def pooled(rows):
    hours, goals = sum(r["hours"] for r in rows), sum(r["goals"] for r in rows)
    out = {"runs": len(rows), "hours": round(hours, 2), "goals": goals, "reached": sum(r["reached"] for r in rows),
           "small_room_goals": sum(r["small_room_goals"] for r in rows),
           "small_room_reached": sum(r["small_room_reached"] for r in rows),
           "small_room_held": sum(r["small_room_held"] for r in rows)}
    held = sum(r["held_at_all"] for r in rows) + out["small_room_held"]
    out["reached_percent"] = round(100 * out["reached"] / goals, 1)
    out["with_small_rooms"] = {
        "goals": goals + out["small_room_goals"], "held_an_hour": round(held / hours, 1),
        "reached_percent": round(100 * (out["reached"] + out["small_room_reached"]) / (goals + out["small_room_goals"]), 1)}
    for what in ("far_holds", "held_at_all", "lost_to_far_holds", "lost_to_any_hold"):
        n = sum(r[what] for r in rows)
        out[what] = {"n": n, "an_hour": round(n / hours, 1), "at_most_an_hour": round(upper(n) / hours, 1)}
    return out


def harness():
    spec = importlib.util.spec_from_file_location("recount_3463", HERE / "recount.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows, out = mod.judged(), {}
    for house in sorted({r["house"] for r in rows}):
        mine = [r for r in rows if r["house"] == house]
        out[house] = {**mod.far_holds(mine), "goals": sum(f[7][:1] == "G" for r in mine for f in r["frames"]),
                      "far_holds_by": dict(Counter(str(c[7]).split(", ")[-1] for r in mine for c in r["charges"]
                                                   if c[5] in ("frontier", "view") and "held" in str(c[7])
                                                   and math.dist(mod.stood(r, c[0]), c[1]) > mod.FAR_M).most_common())}
    return out


def main():
    like, unlike = [read(*x) for x in LIKE], [{**read(n, h), "why_not": why} for n, h, why in UNLIKE]
    out = {"like": {h: pooled([r for r in like if r["house"] == h]) for h in (HOME, COMPLEX, STAIRS)},
           "harness": harness(), "like_runs": like, "unlike_runs": unlike}
    (HERE / "live.json").write_text(json.dumps(out, indent=1) + "\n")
    for k in ("like", "harness"):
        for h, v in out[k].items():
            print(k, h, json.dumps(v))
    for r in unlike:
        print("unlike", json.dumps(r))


if __name__ == "__main__":
    main()
