# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.374.E, E9: E3's wait, tried on the 480 finds of 3.460's tuning seeds.
SIMULATOR, with a stand-in for the detector. No product code: the rule is put in
front of explore's `_back_to_sighting` at run time, in the tree E8 used.

    python evaluations/arrival-3374/wait.py check CHECK.jsonl --tree TREE --rows F4620.jsonl,F4621.jsonl
    python evaluations/arrival-3374/wait.py run OUT.jsonl --tree TREE --rows F4620.jsonl,F4621.jsonl [--workers 4]
    python evaluations/arrival-3374/wait.py score OUT.jsonl

`--rows` are 3.460's stored rows, the OFF arm; each ON row carries its own. `check` is
E9's (a): 12 finds with the rule off must give their stored rows; it writes a new file. `run` skips what OUT
holds. The rule, the bar and the checks are E9's, written in the plan before this file.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import math
import os
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from math import comb
from pathlib import Path

_spec = importlib.util.spec_from_file_location("trace_3374", Path(__file__).resolve().parent / "trace.py")
trace = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(trace)

HOLD_S, PLACE_S = 3.0, 20.0                     # E3: one wait; all waits at one place
OFF_HEADING_DEG, PANNED_DEG, PAST_M = 30.0, 1.0, 0.30
AT_M, SAME_PLACE_M = 0.7, 0.5                   # explore's band; its "has not moved"
GAIN, MAX_UNEXPLAINED = 24, 5                   # E9's rule; its check (b)
FIELDS = ("seed", "house", "k", "find", "target", "outcome", "end_reason", "s", "path", "wrong_found",
          "turning_contacts", "contacts", "carried_target", "nearest_m")


class Wait:
    """E3's rule. `holds` is asked where explore would forget the place;
    `chosen` after every choice."""

    def __init__(self, on):
        self.on, self.since, self.place, self.began = on, None, None, None
        self.waits, self.waited_s, self.no_range, self.capped, self.ends = 0, 0.0, 0, 0, Counter()

    def _end(self, why, now):
        if self.since is not None:
            self.ends[why] += 1
            self.waited_s += now - self.since
            self.since = None

    @staticmethod
    def _seen(agent):
        memo = agent._sighting_memo
        return memo is not None and memo[0] == agent._ticks and memo[3] is not None

    def holds(self, agent, now):
        """True: stand still on this tick. False: today's path runs."""
        if not self.on or agent._last_seen is None or agent._goal is not None or self._seen(agent):
            return False
        x, y = agent._last_seen
        if agent.retry.dropped(x, y) or not agent.retry.available(x, y, now, approach=True):
            return False
        pose = agent._pose()
        if not pose.get("usable"):
            return False
        away = math.hypot(x - pose["x_m"], y - pose["y_m"])
        if away > AT_M:
            return False
        if self.since is None and self.place is not None and now - self.began >= PLACE_S:
            self.capped += 1
            return False
        if self.since is not None and now - self.since >= HOLD_S:
            self._end("ran out", now)
            return False
        bearing = (math.degrees(math.atan2(x - pose["x_m"], -(y - pose["y_m"])))
                   - pose["heading_deg"] + 180.0) % 360.0 - 180.0
        if abs(bearing) > OFF_HEADING_DEG:
            self._end("off the heading", now)
            return False
        if abs(agent._pan()) > PANNED_DEG:
            self._end("panned", now)
            return False
        if not any(math.hypot(p[0] - x, p[1] - y) <= SAME_PLACE_M for p in agent._floor_sighted):
            r = agent._lidar_range(bearing)
            if r is not None and r > away + PAST_M:
                self._end("the lidar reads past it", now)
                return False
        if self.since is None:
            self.since, self.waits = now, self.waits + 1
            if self.place is None:
                self.place, self.began = (x, y), now
        self.no_range += ((agent._scene or {}).get("_perception") or {}).get("status") == "detected"
        return True

    def chosen(self, agent, now, given_up):
        """What ends a wait, and what clears a place's 20 s."""
        if not self.on:
            return
        if self._seen(agent):
            self._end("seen", now)
        if self.place is None:
            return
        pose = agent._pose()
        gone = pose.get("usable") and math.hypot(self.place[0] - pose["x_m"], self.place[1] - pose["y_m"]) > AT_M
        if agent._goal is not None or given_up or gone:
            self._end("the place was left", now)
            self.place = self.began = None


def _hook():
    """Puts the rule in front of explore's, once a process."""
    from brain.explore import ExploreAgent
    state = {"wait": Wait(False)}
    back, choose, give_up = (ExploreAgent._back_to_sighting, ExploreAgent._choose_tick,
                             ExploreAgent._give_up_sighting)

    def held(self, now):
        if state["wait"].holds(self, now):
            return "WAIT", True, "at the target; waiting a dropped frame out"
        return back(self, now)

    def chosen(self, frame, scene):
        refused, state["gave_up"] = len(self._refused_at), False
        out = choose(self, frame, scene)
        state["wait"].chosen(self, self.clock(), state["gave_up"] or len(self._refused_at) > refused)
        return out

    def given_up(self, *a, **kw):
        state["gave_up"] = True
        return give_up(self, *a, **kw)
    ExploreAgent._back_to_sighting, ExploreAgent._choose_tick = held, chosen
    ExploreAgent._give_up_sighting = given_up
    return state


_STATE = {}


def _find(seed, house, k, which, store, cells, on, stored):
    finds, state = _STATE["finds"], _STATE["state"]
    wait = state["wait"] = Wait(on)
    start = finds.first_start(k) if which == "first" else 60 + k
    row, cells = finds.find(house, k, seed, "sight", start, store, cells, "on")
    wait._end("the find ended", row["s"])
    return {**{f: row[f] for f in FIELDS}, "on": on, "waits": wait.waits, "waited_s": round(wait.waited_s, 1),
            "no_range": wait.no_range, "capped": wait.capped, "ends": dict(wait.ends),
            "same": row["path"] == stored["path"] and row["outcome"] == stored["outcome"],
            "off": {f: stored[f] for f in FIELDS}}, cells


def job(args):
    """`first`: one ON first find. `second`: the OFF first find again, then the
    ON second find from its store and map. `check`: both with the rule off."""
    tree, seed, house, k, kind, stored = args
    logging.disable(logging.WARNING)
    if not _STATE:
        finds = trace._finds(tree)
        _STATE.update(finds=finds, state=_hook())
    from control.inventory_store import InventoryStore
    with tempfile.TemporaryDirectory() as tmp:
        store = InventoryStore(os.path.join(tmp, "sight"))
        first, cells = _find(seed, house, k, "first", store, None, kind == "first", stored["first"])
        if kind == "first":
            return [first]
        second, _ = _find(seed, house, k, "second", store, cells, kind == "second", stored["second"])
        return [first, second]


def _stored(tree, rows):
    trace.clean(tree)
    return {trace.key(r): r for p in rows for r in trace.read(p) if r["arm"] == "sight"}


def _args(tree, stored, at, kind):
    return (tree, *at, kind, {f: stored[(*at, f)] for f in ("first", "second") if (*at, f) in stored})


def _go(jobs, out, workers):
    failed = 0
    with ProcessPoolExecutor(workers) as ex, open(out, "a") as f:
        if Path(out).stat().st_size and not Path(out).read_text().endswith("\n"):
            f.write("\n")
        waiting = {ex.submit(job, j): j[1:5] for j in jobs}
        for got in as_completed(waiting):
            if got.exception() is not None:
                failed += 1
                print("FAILED", waiting[got], repr(got.exception()), flush=True)
                continue
            f.write("".join(json.dumps(r) + "\n" for r in got.result()))
            f.flush()
    if failed:
        raise SystemExit(f"{failed} jobs failed; their rows are missing")


def check(out, tree, rows, workers=4):
    """E9's (a)."""
    stored = _stored(tree, rows)
    if Path(out).exists():
        raise SystemExit(f"{out} is there already: give the check a new file")
    houses = sorted({i[1] for i in stored})
    _go([_args(tree, stored, (4620, h, k), "check") for h in houses for k in (0, 1)], out, workers)
    got = trace.read(out)
    bad = [trace.key(r) for r in got if not r["same"]]
    print(len(got), "finds with the rule off;", len(got) - len(bad), "gave their stored row", bad or "")
    if len(got) != 12 or bad:
        raise SystemExit("check (a) FAILED: mend the script, run nothing")


def run(out, tree, rows, workers=4):
    stored = _stored(tree, rows)
    done = {(*trace.key(r), r["on"]) for r in trace.read(out)} if Path(out).exists() else set()
    jobs = []
    for i in stored:
        kind = i[3]
        if (*i, True) not in done:
            jobs.append((sum(stored[(*i[:3], f)]["s"] for f in {"first", kind}), i[:3], kind))
    jobs.sort(reverse=True)                     # the longest first: the workers end together
    print(len(stored), "finds;", len(jobs), "jobs to do", flush=True)
    _go([_args(tree, stored, at, kind) for _, at, kind in jobs], out, workers)


def sign_test(a, b):
    """Two-sided, exact: the chance of a split this uneven from a fair coin."""
    n = a + b
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(a, b) + 1)) / 2 ** n) if n else 1.0


def score(rows):
    """The last row of a find counts: a run cut off mid-write may leave a pair's first twice."""
    by = {(*trace.key(r), r["on"]): r for r in rows}
    again = [r for r in by.values() if not r["on"] and r["find"] == "first"]
    bad = {trace.key(r)[:3] for r in again if not r["same"]}
    on = [r for r in by.values() if r["on"]]
    left = [r for r in on if r["find"] == "second" and trace.key(r)[:3] in bad]
    pairs = [r for r in on if r not in left]
    found = lambda r: r["outcome"] == "found"                                   # noqa: E731

    def compare(rs):
        gained, lost = (sum(a(r) and not b(r) for r in rs) for a, b in (
            (found, lambda r: found(r["off"])), (lambda r: found(r["off"]), found)))
        return {"finds": len(rs), "off": sum(found(r["off"]) for r in rs), "on": sum(map(found, rs)),
                "gained": gained, "lost": lost, "sign_test_p": round(sign_test(gained, lost), 6)}
    second = [r for r in pairs if r["find"] == "second"]
    everything, still = compare(pairs), [r for r in pairs if not r["waits"]]
    wrong = sum(r["wrong_found"] for r in on)
    unexplained = [[*trace.key(r), "on" if r["on"] else "off"] for r in
                   [*again, *(r for r in on if not r["waits"])] if not r["same"]]
    void = len(unexplained) > MAX_UNEXPLAINED or len(on) != 480 or len(again) != 120
    gain = everything["on"] - everything["off"]
    ends = sum((Counter(r["ends"]) for r in pairs), Counter())
    return {
        "note": "simulator, a stand-in for the detector: 3.460's harness and rates",
        "off_first_finds_again": [len(again), sum(r["same"] for r in again)],
        "left_out": [list(trace.key(r)) for r in left],
        "all": everything, "first": compare([r for r in pairs if r["find"] == "first"]), "second": compare(second),
        "second_target_held": compare([r for r in second if r["off"]["carried_target"]]),
        "second_target_not_held": compare([r for r in second if not r["off"]["carried_target"]]),
        "wrong_found": {"off": sum(r["off"]["wrong_found"] for r in on), "on": wrong},
        "blocked_turns": {arm: {"finds": sum(r["turning_contacts"] > 0 for r in rs),
                                "turns": sum(r["turning_contacts"] for r in rs)}
                          for arm, rs in (("off", [r["off"] for r in pairs]), ("on", pairs))},
        "outcomes": {arm: dict(Counter(r["outcome"] for r in rs).most_common())
                     for arm, rs in (("off", [r["off"] for r in pairs]), ("on", pairs))},
        "waits": {"finds_with_one": len(pairs) - len(still), "waits": sum(r["waits"] for r in pairs),
                  "ends": dict(ends.most_common()), "ticks_detected_without_a_range": sum(r["no_range"] for r in pairs),
                  "ticks_past_the_20_s": sum(r["capped"] for r in pairs)},
        "no_wait_but_not_as_stored": unexplained, "no_wait": len(still),
        "void": void, "net_gain": gain, "F_stays_planned": None if void else gain >= GAIN and wrong == 0}


def main(argv):
    opt = lambda name, default=None: argv[argv.index(name) + 1] if name in argv else default     # noqa: E731
    if argv[:1] == ["score"] and len(argv) == 2:
        print(json.dumps(score(trace.read(argv[1])), indent=1))
    elif argv[:1] in (["run"], ["check"]) and opt("--tree") and opt("--rows"):
        {"run": run, "check": check}[argv[0]](argv[1], str(Path(opt("--tree")).resolve()),
                                              opt("--rows").split(","), int(opt("--workers", 4)))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
