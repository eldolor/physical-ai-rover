# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/planner-3307-b2/sweep.py -- 3.307.B2's sweep: B's 118 missions
(`tests.planner_sweep.missions`), with the planner reached THROUGH THE KEY:
`MissionRunner(planner="mock", planner_executor=SimExecutor(...),
planner_fault=...)` builds it and hands it to explore's own hook
(`ExploreAgent._planner_goal`). Nothing is installed on the agent; the path is
runner -> explore -> `robot/safety.py` -> MockRobot, nav2's stand-in
`MeteredNav` (FakeNav plus each goal's true path in metres).

    python evaluations/planner-3307-b2/sweep.py ARM [N] [START] > ARM.jsonl
        ARM: R (key off) | P (mock, 4 s) | H (hang) | G (garbage) | E (raise)
             | S (slow) | B (bad id) | RR / PR (R / P under explore_goal_policy rooms)
    python evaluations/planner-3307-b2/sweep.py summary DIR

The bars are the section file's W1-W8 (3.307-planner-c8.md, "3.307.B2 bars").
The model is the mock (A8): a statement about the plumbing and the mock's rule,
not a language model, and not driving (FakeNav hops).
"""

import json
import math
import os
import sys

ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "evaluations", "explore-365"))

from brain.planner import PlannerConfig, SimExecutor      # noqa: E402
from control.mission_runner import MissionRunner           # noqa: E402
from sim.grid_world import CELL_WALL                        # noqa: E402
from sim.maps import build_world                           # noqa: E402
from sim.mock_robot import MockRobot                       # noqa: E402
from sim.mock_world import MockWorld                       # noqa: E402
from tests.planner_sweep import LATENCY_S, missions, summary   # noqa: E402
from tests.procthor_sweep import MAX_STEPS, TICK_CAP       # noqa: E402

ARMS = ("R", "P", "H", "G", "E", "S", "B", "RR", "PR")
FAULTS = {"G": "garbage", "E": "raise", "B": "bad_id"}


def latency_for(arm: str) -> float:
    """B's latencies (tests/planner_sweep.planner_for_arm): H never answers,
    S always past the deadline, the rest at LATENCY_S on the sim clock."""
    return {"H": math.inf, "S": PlannerConfig().timeout_s + 1.0}.get(arm, LATENCY_S)


def run(house: str, target: str, arm: str) -> dict:
    """One mission; the row has B's keys (`tests/planner_sweep.run`)."""
    from harness import MeteredNav                         # evaluations/explore-365
    grid = build_world(house)
    robot = MockRobot(grid, render=False)
    nav = MeteredNav(robot)
    on = arm not in ("R", "RR")
    lat = latency_for(arm)
    runner = MissionRunner(robot, target_object=target, policy="explore", navigator=nav,
                           world=MockWorld(grid), max_steps=MAX_STEPS,
                           clock=lambda: grid.sim_time, idle=robot.pass_time,
                           explore_goal_policy="rooms" if arm in ("RR", "PR") else "rule",
                           planner="mock" if on else "off",
                           planner_executor=SimExecutor(lambda n: lat) if on else None,
                           planner_fault=FAULTS.get(arm))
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
        s = None
    row["off_floor_ticks"] = off_floor
    if on:
        st = runner._planner_status() or {}
        # `sent`: the sends explore made on the planner's word (the goal
        # events carrying `planner`); `fallback` is 0 by construction here
        # (the hook sends only an id of this choice's own pool).
        sent = sum(1 for e in runner.agent.events
                   if e.get("event") == "goal_sent" and e.get("planner"))
        row["planner"] = {k: st.get(k) for k in ("calls", "failures", "no_opinion",
                                                  "stale_answers", "dropped_triggers",
                                                  "goals", "ended", "applied", "disabled")}
        row["planner"].update(fallback=0, sent=sent, built=st.get("built"))
        xs = sorted(runner.agent.planner_ms)
        row["cost_ms"] = ({"n": len(xs), "p90": round(xs[min(len(xs) - 1, int(0.9 * len(xs)))], 2),
                           "max": round(xs[-1], 2)} if xs else None)
        row["status_planner"] = s is not None and s.get("planner") is not None
    return row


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
