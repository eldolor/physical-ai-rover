# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.374.E, E8: how the near finds of 3.460's tuning seeds lost their target.
SIMULATOR, no detector. Records only: it reads the agent's own scene and the
simulator's truth, and asks the robot for nothing, so no draw changes.

    git worktree add --detach TREE 9f93caafaddc48a082d53fc74f6363dfa22c9c42
    python evaluations/arrival-3374/trace.py run OUT.jsonl --tree TREE --rows F4620.jsonl,F4621.jsonl [--only N] [--workers 4]
    python evaluations/arrival-3374/trace.py score OUT.jsonl

`--rows` are the stored rows of 3.460's branch. TREE must be at the commit that
made them. `run` skips the finds OUT already holds, so a cut-off run goes on.
`--only N` is the pilot: the N finds of the shortest stored time. The causes, their order, the
void rule and the stop rule are E8's, written in the plan before any run.
"""
from __future__ import annotations

import json
import logging
import math
import os
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

COMMIT = "9f93caafaddc48a082d53fc74f6363dfa22c9c42"
CELL_M = 0.30
AT_M, CENTRE_DEG, RADIUS_M = 0.7, 3.0, 0.40     # explore's band; the arrival rule's two
HELD_DEG, HELD_M = 1.0, 0.01
MAX_LEFT_OUT = 10
VISION, SENT, HELD, RANGE, OFF, OTHER = (
    "three vision failures", "sent off", "turn or step held", "range", "off center", "other")
VERBS = ("LEFT", "RIGHT", "FORWARD", "REVERSE")


def near(r):
    return (r["arm"] == "sight" and r["outcome"] != "found" and r["drawn"].get("detected", 0) > 0
            and r["nearest_m"] <= 0.6)


def key(r):
    return (r["seed"], r["house"], r["k"], r["find"])


class Recorder:
    """One find's stands. `tick` is called after each choice, `dropped` on a
    frame that gave no tick, `verb` on each turn or step."""

    def __init__(self):
        self.stands, self.now, self.place, self.ticks = [], None, None, 0
        self.made = []          # this choice's turns and steps: was each held

    def verb(self, action, out, turned_deg, moved_m):
        if action not in VERBS or out[0] == "WAIT":
            return
        turn = action in ("LEFT", "RIGHT")
        self.made.append(not out[1] or (turned_deg < HELD_DEG if turn else moved_m < HELD_M))

    def timed_out(self):
        if self.now is not None:
            self.now["timed_out"] += 1

    def end(self, why, t, **more):
        if self.now is not None:
            self.stands.append({**self.now, "why": why, "end_s": round(t, 2), **more})
            self.now = None

    def tick(self, t, at, seen, goal, arrival, perception, edge, given_up):
        """`seen`: the place the agent remembers, or None. `goal`: the kind of the goal
        live after the choice, or None. `edge`: the arrival rule's own answer on this
        frame, which its reason hides when the frame is off center too. `given_up`: why
        this choice gave the place up, or None."""
        self.ticks += 1
        made, self.made = self.made, []
        status = perception.get("status")
        detected = status == "detected"
        if seen is not None and (self.now is None or detected):
            self.place = seen
        off = None if self.place is None else math.dist(at, self.place)
        if self.now is None and detected and goal is None and off is not None and off <= AT_M:
            self.now = {"from_s": round(t, 2), "detected": 0, "panned": 0, "centred": 0, "in_range": 0, "both": 0, "dropped_run": 0,
                        "absent": 0, "no_look": 0, "timed_out": 0, "verbs": 0, "held": 0, "streaks": 0, "log": []}
        now = self.now
        if now is None:
            if given_up:
                self.place = None
            return
        bearing, r = perception.get("bearing_deg"), arrival.get("range_m")
        if detected:
            # A panned frame: the rule judges neither its bearing nor its range.
            panned = (arrival.get("reason") or "").startswith("camera panned")
            centred = not panned and bearing is not None and abs(bearing) <= CENTRE_DEG
            close = r is not None and r <= RADIUS_M and not edge
            now["detected"] += 1
            now["panned"] += panned
            now["centred"] += centred
            now["in_range"] += close
            now["both"] += centred and close
            now["streaks"] += (arrival.get("streak") or 0) > 0
            now["dropped_run"] = 0
        else:
            now["dropped_run"] += 1
            now["absent" if status == "absent" else "no_look"] += 1
        now["log"].append([round(t, 2), (status or "-")[0], None if bearing is None else round(bearing, 1), r,
                           round(off, 2), goal])
        now["verbs"] += len(made)
        now["held"] += sum(made)
        if given_up:
            self.end(given_up, t)
            self.place = None           # only a place read again opens the next stand
        elif goal is not None:
            self.end("goal", t, goal=goal)
        elif off > AT_M:
            self.end("left the place", t)


def cause(stand):
    """E8's table, in its order."""
    if stand["why"] == "vision":
        return VISION
    if stand["why"] == "goal" and 1 <= stand["dropped_run"] <= 2:
        return SENT
    if stand["why"] in ("gave up", "backed off") or 3 * stand["held"] >= stand["verbs"] > 0:
        return HELD
    judged = stand["detected"] - stand["panned"]
    if 2 * stand["in_range"] < judged:
        return RANGE
    if 2 * stand["centred"] < judged:
        return OFF
    return OTHER


def under_sent_off(stand):
    """Not E8's: the cause with "sent off" moved to the end of the table."""
    got = cause(stand)
    below = cause({**stand, "why": "-"}) if got == SENT else got
    return SENT if got == SENT and below == OTHER else below


def find_cause(row, cause=cause):
    if row["end_reason"].startswith("vision unavailable"):
        return VISION
    counts = Counter(cause(s) for s in row["stands"])
    if not counts:
        return OTHER
    top = max(counts.values())
    tied = [c for c in (VISION, HELD, RANGE, OFF, OTHER, SENT) if counts[c] == top]
    return tied[0]                              # a tie goes against "sent off"


def _finds(tree):
    import importlib.util
    if tree not in sys.path:
        sys.path.insert(0, tree)
    spec = importlib.util.spec_from_file_location(
        "finds_3460", Path(tree) / "evaluations" / "real-sightings-3460" / "finds.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _hook(finds):
    """Wraps explore's choice and verbs and the stand-in's answer, once a process.
    The grid comes from the stand-in, which each find makes first."""
    from brain.arrival import RANGE_LIDAR, ArrivalCheck
    from brain.explore import ExploreAgent
    state = {}
    made, perceive = finds.StandIn.__init__, finds.StandIn.perceive
    choose, verb, give_up = ExploreAgent._choose_tick, ExploreAgent._verb, ExploreAgent._give_up_sighting

    observe, is_edge = ArrivalCheck._observe, ArrivalCheck._is_edge

    def init(self, robot, grid, *a, **kw):
        state.update(grid=grid, rec=Recorder(), gave_up=False, edge=False, observing=False)
        made(self, robot, grid, *a, **kw)

    def answer(self, frame):
        try:
            return perceive(self, frame)
        except TimeoutError:
            state["rec"].timed_out()
            raise

    def observed(self, *a, **kw):
        state.update(edge=False, observing=True)
        try:
            readout = observe(self, *a, **kw)
        finally:
            state["observing"] = False
        # The camera's floor range and the two agreeing overrule the beams' edge.
        state["edge"] = state["edge"] and readout.get("range_from", RANGE_LIDAR) == RANGE_LIDAR
        return readout

    def edge(window):
        out = is_edge(window)
        if state.get("observing"):
            state["edge"] = out
        return out

    def truth():
        g = state["grid"]
        return g.x * CELL_M, g.y * CELL_M, math.degrees(g.theta)

    def chosen(self, frame, scene):
        backed, refused, state["gave_up"] = len(self._backed_off), len(self._refused_at), False
        out = choose(self, frame, scene)
        given = ("gave up" if state["gave_up"] else "backed off" if len(self._backed_off) > backed
                 else "identity refused" if len(self._refused_at) > refused else None)
        state["rec"].tick(self.clock(), truth()[:2], self._last_seen, (self._goal or {}).get("kind"),
                          scene.get("_arrival") or {}, scene.get("_perception") or {},
                          state["edge"], given)
        return out

    def moved(self, action, *a, **kw):
        x, y, h = truth()
        out = verb(self, action, *a, **kw)
        x2, y2, h2 = truth()
        state["rec"].verb(action, out, abs((h2 - h + 180.0) % 360.0 - 180.0), math.hypot(x2 - x, y2 - y))
        return out

    def given_up(self, *a, **kw):
        state["gave_up"] = True
        return give_up(self, *a, **kw)
    finds.StandIn.__init__, finds.StandIn.perceive = init, answer
    ArrivalCheck._observe, ArrivalCheck._is_edge = observed, staticmethod(edge)
    ExploreAgent._choose_tick, ExploreAgent._verb, ExploreAgent._give_up_sighting = chosen, moved, given_up
    return state


_STATE = {}


def job(args):
    """One `k`: its first find, and its second when that is asked for."""
    tree, seed, house, k, second, stored = args
    logging.disable(logging.WARNING)
    if not _STATE:
        finds = _finds(tree)
        _STATE.update(finds=finds, state=_hook(finds))
    finds, state = _STATE["finds"], _STATE["state"]
    from control.inventory_store import InventoryStore
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        store, cells = InventoryStore(os.path.join(tmp, "sight")), None
        for which in ("first", "second") if second else ("first",):
            start = finds.first_start(k) if which == "first" else 60 + k
            row, cells = finds.find(house, k, seed, "sight", start, store, cells, "on")
            rec, old = state["rec"], stored[which]
            rec.end("vision" if row["end_reason"].startswith("vision unavailable") else "find ended", row["s"])
            out.append({**{f: row[f] for f in ("seed", "house", "k", "find", "outcome", "end_reason", "s", "path")},
                        "near": near(old), "same_outcome": row["outcome"] == old["outcome"],
                        "same_path": row["path"] == old["path"], "choices": rec.ticks, "stands": rec.stands})
    return out


def read(path):
    """The rows of a file; a line cut off at the end is dropped."""
    rows = []
    for line in Path(path).read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def clean(tree):
    """Stops unless TREE is at the stored rows' commit, with nothing changed."""
    at = subprocess.run(["git", "-C", tree, "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    dirty = subprocess.run(["git", "-C", tree, "status", "--porcelain", "-uno"], capture_output=True, text=True, check=True)
    if at.stdout.strip() != COMMIT or dirty.stdout.strip():
        raise SystemExit(f"{tree} is not a clean {COMMIT}")


def run(out, tree, rows, only=None, workers=4):
    clean(tree)
    stored = {key(r): r for p in rows for r in read(p) if r["arm"] == "sight"}
    wanted = {k for k, r in stored.items() if near(r)}
    done = {key(r) for r in read(out)} if Path(out).exists() else set()
    jobs = []
    for seed, house, k in sorted({w[:3] for w in wanted},
                                 key=lambda i: (sum(stored[(*i, f)]["s"] for f in ("first", "second")
                                                    if (*i, f) in wanted), i))[:only]:
        second = (seed, house, k, "second") in wanted
        if not {(seed, house, k, f) for f in (("first", "second") if second else ("first",))} <= done:
            jobs.append((tree, seed, house, k, second,
                         {f: stored[(seed, house, k, f)] for f in ("first", "second") if (seed, house, k, f) in stored}))
    print(len(wanted), "near finds;", len(done), "rows there;", len(jobs), "jobs", flush=True)
    with ProcessPoolExecutor(workers) as ex, open(out, "a") as f:
        if Path(out).stat().st_size and not Path(out).read_text().endswith("\n"):
            f.write("\n")
        waiting, failed = {ex.submit(job, j): j[1:5] for j in jobs}, 0
        for got in as_completed(waiting):
            if got.exception() is not None:
                failed += 1
                print("FAILED", waiting[got], repr(got.exception()), flush=True)
                continue
            f.write("".join(json.dumps(r) + "\n" for r in got.result() if key(r) not in done))
            f.flush()
    if failed:
        raise SystemExit(f"{failed} jobs failed; their rows are missing")


def score(rows):
    by = {key(r): r for r in rows}
    ok = lambda r: r["same_path"] and r["same_outcome"]                         # noqa: E731
    near_rows = [r for r in by.values() if r["near"]]
    left = [r for r in near_rows if not ok(r) or not ok(by[(*key(r)[:3], "first")])]
    kept = [r for r in near_rows if r not in left]
    causes = Counter(find_cause(r) for r in kept)
    sent, n, out = causes[SENT], len(kept), len(left)
    verdict = lambda a, b: 2 * a < b                                            # noqa: E731
    flips = len({verdict(sent, n), verdict(sent, n + out), verdict(sent + out, n + out)}) > 1
    back, later = 0, []
    sent_finds = [r for r in kept if any(cause(s) == SENT for s in r["stands"])]
    for r in sent_finds:
        i = next(i for i, s in enumerate(r["stands"]) if cause(s) == SENT)
        if r["stands"][i + 1:]:
            back += 1
            nxt = r["stands"][i + 1]
            later.append((round(nxt["from_s"] - r["stands"][i]["end_s"], 1), cause(nxt)))
    waits = sorted(w for w, _ in later)
    stands = [s for r in kept for s in r["stands"]]
    stood = [r for r in kept if r["stands"]]
    gone = [s for s in stands if cause(s) == SENT]
    return {
        "note": "simulator, no detector: 3.460's stand-in and rates",
        "near": len(near_rows), "same_outcome": sum(r["same_outcome"] for r in near_rows),
        "same_path": sum(r["same_path"] for r in near_rows), "left_out": [list(key(r)) for r in left],
        "void": out > MAX_LEFT_OUT or flips or len(near_rows) != 156, "counted": n,
        "causes": {c: causes[c] for c in (VISION, SENT, HELD, RANGE, OFF, OTHER)},
        "occurred_in": {c: sum(any(cause(s) == c for s in r["stands"]) for r in kept)
                        for c in (VISION, SENT, HELD, RANGE, OFF, OTHER)},
        "stands": len(stands), "stands_by_cause": dict(Counter(map(cause, stands)).most_common()),
        "stands_by_end": dict(Counter(s["why"] + (": " + s["goal"] if "goal" in s else "") for s in stands).most_common()),
        "goal_after_dropped_ticks": dict(sorted(Counter(s["dropped_run"] for s in stands if s["why"] == "goal").items())),
        "no_stand": n - len(stood), "sent_off_of_those_that_stood": [causes[SENT], len(stood)],
        "sent_off_stands": {"all": len(gone), "with_a_streak": sum(s["streaks"] > 0 for s in gone),
                            "one_or_two_detections": sum(s["detected"] <= 2 for s in gone),
                            "the_cause_under_it": dict(Counter(map(under_sent_off, gone)).most_common())},
        "causes_if_sent_off_came_last": dict(Counter(find_cause(r, under_sent_off) for r in kept).most_common()),
        "came_back": {"finds_sent_off": len(sent_finds), "stood_again": back,
                      "median_s_later": waits[len(waits) // 2] if waits else None,
                      "next_stand": dict(Counter(c for _, c in later).most_common())},
        "sent_off_share": round(sent / n, 4) if n else None, "F_stops": verdict(sent, n)}


def main(argv):
    opt = lambda name, default=None: argv[argv.index(name) + 1] if name in argv else default     # noqa: E731
    if argv[:1] == ["score"] and len(argv) == 2:
        print(json.dumps(score(read(argv[1])), indent=1))
    elif argv[:1] == ["run"] and opt("--tree") and opt("--rows"):
        run(argv[1], str(Path(opt("--tree")).resolve()), opt("--rows").split(","),
            int(opt("--only")) if opt("--only") else None, int(opt("--workers", 4)))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
