# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/planner_sweep.py -- 3.307.B: `explore` with and without the planner
(`brain/planner.py`, mocked model), in process, on the same houses, as
3.65/3.96 ran explore: `MissionRunner(policy="explore")` on `MockRobot` /
`MockWorld`, with `evaluations/explore-365/harness.py`'s `MeteredNav` for nav2
(FakeNav plus each succeeded goal's true-floor path in metres).

    python -m tests.planner_sweep ARM [N] [START] > rows.jsonl
        ARM: R (the rule alone) | P (planner, mock) | H (hang) | G (garbage)
             | E (raise) | S (slow) | B (bad id)
        N houses from usable ProcTHOR val house START (default 100 from 0),
        then scaled_house and complex_house's small things.

**How the planner is installed (`install_planner`).** The planner's hook in
explore, its key and the runner's wiring are step 3.307.B2 (those files are
fenced by other sessions' claims on 2026-12-02). Until then this harness
installs it on the real agent the way `evaluations/goal-learn-396/train.py`
installs its policies -- instance methods on the agent -- so everything below
the goal choice (the runner, explore's sends, the retry book, nav2's stand-in
and `robot/safety.py`) is the real path:

* after explore computes this choice's frontiers, the planner sees the pool
  (`ExploreAgent._pool()`, the candidates the rules allow) and decides;
* with no planner goal, explore's own rule path runs, unchanged;
* with one, the pooled branch sends the pool candidate the goal names,
  through explore's own `_send_pooled()`.

A statement about the planner's plumbing and its mock's decision rule, not a
language model, and not driving (FakeNav hops; 2 s a goal). See the section
file, A8.
"""

import json
import math
from collections import Counter
import os
import statistics
import sys
import time
import types

ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "evaluations", "explore-365"))

from brain.frontier import known_near                      # noqa: E402
from brain.goal_policy import LinearGoalPolicy, FEATURES   # noqa: E402
from brain.planner import (Planner, PlannerConfig, MockPlannerModel,  # noqa: E402
                           SimExecutor)
from control.mission_runner import MissionRunner           # noqa: E402
from sim.grid_world import CELL_WALL                        # noqa: E402
from sim.maps import build_world                           # noqa: E402
from sim.maps.procthor import TARGET, usable               # noqa: E402
from sim.mock_robot import MockRobot                       # noqa: E402
from sim.mock_world import MockWorld                       # noqa: E402
from tests.procthor_sweep import MAX_STEPS, TICK_CAP       # noqa: E402

ARMS = ("R", "P", "H", "G", "E", "S", "B", "RR", "PR")
# RR/PR: R and P under `explore_goal_policy: rooms` (the shipped default), a
# diagnostic beside the bars, which are judged on the rule (A9).
LATENCY_S = 4.0


def _metered_nav():
    from harness import MeteredNav                         # evaluations/explore-365
    return MeteredNav


class _PlannerPick:
    """The pooled branch's stand-in policy while a planner goal is applied:
    `goal_policy` must be non-None for explore to take that branch. Never
    scores anything; `_learned_goal` is replaced below."""
    rooms = False


def candidates_of(agent, m, pose, pool, feats, choice: int) -> list:
    """The pool as the planner's candidate dicts (`CANDIDATE_KEYS`): the
    features `_pool()` computed, unscaled, and each goal's room type where the
    robot's own map has labels."""
    goals = [c.goal for _, c, _ in pool]
    types_ = agent._goal_types(agent._floor(m), goals) if goals else []
    out = []
    for i, ((kind, c, _rank), f) in enumerate(zip(pool, feats)):
        out.append({
            "id": f"{choice}.{i}", "kind": kind,
            "x_m": round(c.goal[0], 2), "y_m": round(c.goal[1], 2),
            "path_m": round(c.distance_m, 2),
            "size_m": round(getattr(c, "size_m", 0.0), 2) if kind == "frontier" else 0.0,
            "area_m2": round(getattr(c, "area_m2", 0.0), 2) if kind == "view" else 0.0,
            "unknown_near": round(f[FEATURES.index("unknown_near")], 3),
            "unseen_near": round(f[FEATURES.index("unseen_near")], 3),
            "failed": int(round(f[FEATURES.index("failed")] * 2)),
            "reached": int(round(f[FEATURES.index("reached")] * 2)),
            "room_type": types_[i] if types_ else None,
        })
    return out


def install_planner(agent, planner: Planner, cost_ms: list = None,
                    counts: dict = None) -> None:
    """Put `planner` in front of `agent`'s goal choice (see the module
    docstring). `cost_ms` collects the wall time the planner adds to each
    choice it sees (pool snapshot + `choose`); `counts["fallback"]` counts
    choices where the planner's candidate was not in explore's own pool at the
    send (then the configured policy or the rule's first is sent, unlabelled),
    `counts["sent"]` the sends the planner's goal decided. (The planner's own
    `applied` counts choices its goal named, some of which explore then spent
    on an earlier exit -- a small-room goal, an ask: Thermos, 2026-12-02.)"""
    orig_frontiers = agent._frontiers
    orig_next = agent._next_frontier
    orig_learned = agent._learned_goal
    orig_policy = agent.goal_policy              # the configured one: kept
    world = agent.world
    orig_get_map = world.get_map
    state = {"choice": 0, "place": None, "raw": None}
    if counts is not None:
        counts.setdefault("fallback", 0)
        counts.setdefault("sent", 0)             # sends the planner's goal decided

    def get_map(*a, **kw):
        m = orig_get_map(*a, **kw)
        state["raw"] = m                         # the map's own cells (explore's `raw`)
        return m

    def _next_frontier(self, now):
        state["place"] = None
        self.goal_policy = orig_policy           # unless the planner applies, below
        return orig_next(now)

    def _frontiers(self, m, floor, pose, leave, rch):
        out = orig_frontiers(m, floor, pose, leave, rch)
        if not planner.active:
            return out
        t0 = time.perf_counter()
        now = self.clock()
        state["choice"] += 1
        raw = state["raw"] if state["raw"] is not None else m
        aside = list(self._aside_at)             # the snapshot logs nothing of its own
        try:
            pool, feats = self._pool(m, pose, out, leave,
                                     lambda x, y: known_near(raw, x, y, self.retry.radius_m),
                                     now, {"reached twice": 0, "set aside": 0}, rch)
        finally:
            self._aside_at = aside
        cands = candidates_of(self, m, pose, pool, feats, state["choice"])
        retry = self.retry
        pick = planner.choose(now, self.memory, pose, cands,
                              blocked=lambda x, y: (retry.failures_near(x, y) > 0
                                                    or retry.is_set_aside(x, y)),
                              rooms_entered=sorted(self.rooms_entered))
        if pick is not None:
            c = next(c for c in cands if c["id"] == pick)
            state["place"] = (c["x_m"], c["y_m"])
            if self.goal_policy is None:
                self.goal_policy = _PlannerPick()   # explore's pooled branch, for the send
        if cost_ms is not None:
            cost_ms.append((time.perf_counter() - t0) * 1000.0)
        return out

    def _learned_goal(self, m, pose, frontiers, leave, known, now, skipped, rch=None):
        if state["place"] is None:
            return orig_learned(m, pose, frontiers, leave, known, now, skipped, rch)
        scratch = {"reached twice": 0, "set aside": 0}   # orig_learned may pool again
        aside = list(self._aside_at)
        pool, _feats = self._pool(m, pose, frontiers, leave, known, now, scratch, rch)
        if not pool:
            skipped.update(scratch)
            return None
        px, py = state["place"]
        i = min(range(len(pool)),
                key=lambda k: math.hypot(pool[k][1].goal[0] - px, pool[k][1].goal[1] - py))
        if math.hypot(pool[i][1].goal[0] - px, pool[i][1].goal[1] - py) > planner.config.place_m:
            if counts is not None:
                counts["fallback"] += 1
            if orig_policy is not None:
                self._aside_at = aside
                return orig_learned(m, pose, frontiers, leave, known, now, skipped, rch)
            skipped.update(scratch)
            kind, c, rank = pool[0]              # the rule's own first, in pool order
            return self._send_pooled(kind, c, rank, now, len(pool), skipped)
        skipped.update(scratch)
        kind, c, rank = pool[i]
        if counts is not None:
            counts["sent"] += 1
        return self._send_pooled(kind, c, rank, now, len(pool), skipped, planner=True)

    world.get_map = get_map
    agent._next_frontier = types.MethodType(_next_frontier, agent)
    agent._frontiers = types.MethodType(_frontiers, agent)
    agent._learned_goal = types.MethodType(_learned_goal, agent)


def planner_for_arm(arm: str, payloads: list = None) -> Planner:
    """The arm's planner: P the honest mock at LATENCY_S; the drills fail
    every call their way."""
    fault = {"G": "garbage", "E": "raise", "B": "bad_id"}.get(arm)
    model = MockPlannerModel(fault)
    if payloads is not None:
        inner = model

        def model(payload, _inner=inner):
            payloads.append(payload)
            return _inner(payload)
    config = PlannerConfig()
    latency = {"H": math.inf, "S": config.timeout_s + 1.0}.get(arm, LATENCY_S)
    return Planner(model, executor=SimExecutor(lambda n: latency), config=config)


def run(house: str, target: str, arm: str, payloads: list = None) -> dict:
    """One mission. Row: outcome, ticks, goals, metres, the planner's stats,
    its cost on the choice, and ground-truth ticks off the floor (bar 10)."""
    grid = build_world(house)
    robot = MockRobot(grid, render=False)
    nav = _metered_nav()(robot)
    runner = MissionRunner(robot, target_object=target, policy="explore", navigator=nav,
                           world=MockWorld(grid), max_steps=MAX_STEPS,
                           clock=lambda: grid.sim_time, idle=robot.pass_time,
                           explore_goal_policy="rooms" if arm in ("RR", "PR") else "rule")
    planner, cost, counts = None, [], {}
    if arm not in ("R", "RR"):
        planner = planner_for_arm(arm, payloads)
        install_planner(runner.agent, planner, cost, counts)
    row = {"house": house, "target": target, "arm": arm}
    off_floor = 0
    try:
        runner.start()
        ticks = 0
        while runner.tick() and ticks < TICK_CAP:
            ticks += 1
            cell = (grid.robot_x, grid.robot_y)
            if grid._cell(*cell) == CELL_WALL or cell in grid.objects:
                off_floor += 1
        s = runner.status()
        row.update(outcome=s["outcome"], ticks=ticks, capped=ticks >= TICK_CAP,
                   goals=s.get("explore", {}).get("goals_sent") or 0,
                   metres=round(nav.metres + robot._path_m, 2))
    except Exception as e:  # noqa: BLE001 -- counted, never hidden
        row.update(outcome="exception", error=f"{type(e).__name__}: {e}", goals=0, metres=0.0)
    finally:
        if planner is not None:
            planner.close()
    row["off_floor_ticks"] = off_floor
    if planner is not None:
        row["planner"] = dict(planner.stats.as_dict(), fallback=counts.get("fallback", 0),
                              sent=counts.get("sent", 0))
        xs = sorted(cost)
        row["cost_ms"] = ({"n": len(xs), "p90": round(xs[min(len(xs) - 1, int(0.9 * len(xs)))], 2),
                           "max": round(xs[-1], 2)} if xs else None)
    return row


def missions(n: int = 100, start: int = 0) -> list:
    """(house, target) for the sweep: ProcTHOR val usable houses, then the
    named houses (A9)."""
    out = [(f"procthor:val:{i}", TARGET) for i in usable()[start:start + n]]
    out.append(("scaled_house", "red backpack"))
    from sim.maps.complex_house import SMALL_NAMES
    present = set(build_world("complex_house").objects.values())
    out += [("complex_house", t) for t in sorted(SMALL_NAMES & present)]
    return out


ROW_KEYS = ("outcome", "ticks", "goals", "metres")


def _median(xs):
    return statistics.median(xs) if xs else None


def summary(rows: dict) -> dict:
    """The A9 bars from `{arm: [row, ...]}` (the same missions, same order)."""
    if not rows:
        raise ValueError("no rows")
    R = rows.get("R")
    first = R if R is not None else next(iter(rows.values()))
    key = [(r["house"], r["target"]) for r in first]
    out = {"missions": len(first)}
    for arm, rs in rows.items():
        if [(r["house"], r["target"]) for r in rs] != key:
            raise ValueError(f"arm {arm}'s missions are not R's")
        pt = [r for r in rs if r["house"].startswith("procthor")]
        named = [r for r in rs if not r["house"].startswith("procthor")]
        a = {"found_procthor": sum(r["outcome"] == "found" for r in pt), "n_procthor": len(pt),
             "found_named": sum(r["outcome"] == "found" for r in named), "n_named": len(named),
             "exceptions": sum(r["outcome"] == "exception" for r in rs),
             "off_floor_ticks": sum(r.get("off_floor_ticks", 0) for r in rs)}
        a["outcomes"] = dict(sorted(Counter(r["outcome"] for r in rs).items()))
        if arm not in ("R", "RR"):
            bname = "RR" if arm == "PR" else "R"
            if bname not in rows:
                out[arm] = a
                a["note"] = f"no {bname} rows to compare with"
                continue
            base = rows[bname]
            both = [(r, q) for r, q in zip(base, rs) if r["outcome"] == q["outcome"] == "found"]
            a["metres_to_found_median"] = {bname: _median([r["metres"] for r, _ in both]),
                                           arm: _median([q["metres"] for _, q in both]),
                                           "n_both": len(both)}
            a["goals_to_found_median"] = {bname: _median([r["goals"] for r, _ in both]),
                                          arm: _median([q["goals"] for _, q in both])}
            calls = [q["planner"]["calls"] for q in rs if "planner" in q]
            a["calls"] = {"max": max(calls), "median": _median(calls),
                          "total": sum(calls)}
            a["failed_calls"] = sum(sum(q["planner"]["failures"].values()) for q in rs)
            a["disabled"] = dict(Counter(q["planner"]["disabled"] for q in rs))
            a["fallback"] = sum(q["planner"].get("fallback", 0) for q in rs)
            a["sent"] = sum(q["planner"].get("sent", 0) for q in rs)
            a["goals_set"] = sum(q["planner"]["goals"] for q in rs)
            a["applied"] = sum(q["planner"]["applied"] for q in rs)
            a["ended"] = {k: sum(q["planner"]["ended"][k] for q in rs)
                          for k in rs[0]["planner"]["ended"]}
            a["stale_answers"] = sum(q["planner"]["stale_answers"] for q in rs)
            a["no_opinion"] = sum(q["planner"]["no_opinion"] for q in rs)
            a["identical_to_base"] = sum({k: q.get(k) for k in ROW_KEYS} == {k: r.get(k) for k in ROW_KEYS}
                                      for r, q in zip(base, rs))
            p90s = [q["cost_ms"]["p90"] for q in rs if q.get("cost_ms")]
            maxs = [q["cost_ms"]["max"] for q in rs if q.get("cost_ms")]
            a["cost_ms"] = {"p90_of_mission_p90s": sorted(p90s)[int(0.9 * len(p90s))] if p90s else None,
                            "max": max(maxs) if maxs else None}
        out[arm] = a
    return out


def main(argv):
    if argv and argv[0] == "summary":
        d = argv[1]
        rows = {}
        for arm in ARMS:
            path = os.path.join(d, f"{arm}.jsonl")
            if os.path.exists(path):
                rows[arm] = [json.loads(line) for line in open(path) if line.strip()]
        print(json.dumps(summary(rows), indent=1))
        return
    arm = argv[0] if argv else "R"
    if arm not in ARMS:
        raise SystemExit(f"arm must be one of {ARMS}")
    n = int(argv[1]) if len(argv) > 1 else 100
    start = int(argv[2]) if len(argv) > 2 else 0
    for house, target in missions(n, start):
        print(json.dumps(run(house, target, arm)), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
