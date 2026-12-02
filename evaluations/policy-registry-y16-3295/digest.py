# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.295 (Y16) criterion d: the in-process mission sweep, one digest.

Run from the repo root of the tree being measured (before: the base
f575202f, after: the branch):

    python evaluations/policy-registry-y16-3295/digest.py [--rows]

Every built-in policy -- frontier; vision and tiered on a fixed free scene
function; tiered with tier_search "explore"; explore -- in four houses,
seeds 0-2 (seed = the start heading turned by seed x 90 degrees), target
"red backpack", 300 s sim limit, as tests/test_mission_ends.py builds them
(MockRobot, MockWorld, the sim clock; FakeNav for the explore searches).
Each row: outcome, end reason, steps, ticks, final pose, sim time, and the
status fields a policy decides (budget.cloud_calls, budget.cloud_call_limit,
tier_search) plus the agent class. Prints one sha256 over every row and a
short summary; --rows prints every row too.
"""
import hashlib
import json
import logging
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
logging.disable(logging.CRITICAL)

HOUSES = ("starter_house", "scaled_house", "home_first_floor", "complex_house")
SEEDS = (0, 1, 2)
# (label, policy, extra kwargs) -- the scene function and navigator are added per run.
CASES = (
    ("frontier", "frontier", {}),
    ("vision", "vision", {"vision_max_calls": 40}),
    ("tiered", "tiered", {}),
    ("tiered/explore", "tiered", {"tier_search": "explore"}),
    ("explore", "explore", {}),
)


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=repr).encode()).hexdigest()


def _scene(frame):
    """A fixed, free scene: what tests/test_mission_ends.py's counting scene says."""
    return {"obstacles_ahead": [], "free_space": "clear", "doorway_visible": False,
            "important_objects": [], "safest_direction": "FORWARD"}


def run():
    from brain.memory import MissionMemory  # noqa: F401 (import order as the tests)
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from tests.test_explore import FakeNav
    rows = []
    for label, policy, extra in CASES:
        for house in HOUSES:
            for seed in SEEDS:
                grid = build_world(house)
                grid.theta = (grid.theta + seed * math.pi / 2) % (2 * math.pi)
                robot = MockRobot(grid, render=False)
                kw = dict(extra)
                if policy in ("vision", "tiered"):
                    kw["vision_fn"] = _scene
                if policy == "explore" or kw.get("tier_search") == "explore":
                    kw["navigator"] = FakeNav(robot)
                runner = MissionRunner(robot, target_object="red backpack", policy=policy,
                                       world=MockWorld(grid), mission_time_limit_s=300,
                                       clock=lambda g=grid: g.sim_time, idle=robot.pass_time,
                                       **kw)
                runner.start()
                ticks = 0
                while runner.tick():
                    ticks += 1
                    if ticks > 20000:
                        break
                runner.report_done.wait(10)
                s = runner.status()
                rows.append({"case": label, "house": house, "seed": seed,
                             "outcome": s["outcome"], "end_reason": s.get("end_reason"),
                             "steps": s.get("step"), "ticks": ticks,
                             "pose": [round(grid.x, 6), round(grid.y, 6), round(grid.theta, 6)],
                             "sim_time": round(grid.sim_time, 6),
                             "cloud_calls": s["budget"]["cloud_calls"],
                             "cloud_call_limit": s["budget"]["cloud_call_limit"],
                             "tier_search": s.get("tier_search"),
                             "policy": s.get("policy"),
                             "agent": type(runner.agent).__name__})
    return rows


if __name__ == "__main__":
    rows = run()
    if "--rows" in sys.argv:
        for r in rows:
            print(json.dumps(r, sort_keys=True))
    outcomes = {}
    for r in rows:
        outcomes.setdefault(r["case"], []).append(r["outcome"])
    print(f"missions {_sha(rows)}  {len(rows)} runs  " + "; ".join(
        f"{c}: " + ",".join(f"{o}x{v.count(o)}" for o in sorted(set(v)))
        for c, v in outcomes.items()))
