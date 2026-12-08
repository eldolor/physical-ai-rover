# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/find-gym-3353/route_gate.py -- 3.353.F's F1, F2 and F4
(`docs/plans/ros-alignment/3.353-find-gym-tuning.md`, section F, written
before this ran): the 12-08 gym's ~110 s route outage replayed in process.

Tiered missions (scaled house, the backpack, 3.31's quiet stand-in cloud)
on `OutageBody`: a `MockRobot` whose command route goes down for
`OUTAGE_S` of sim time from `OUTAGE_AT_S`. In the outage every verb comes
back blocked "the wheels did not carry it out" after `VERB_S` of sim time
(dev's stall), nothing moves, and `get_health()` says how long the route
has answered nothing, as the robot server's `/health` does since F. Each
start runs three ways: no outage, the outage with the gate off (dev), the
outage with the gate on (F). Counted: steps taken while the route is down,
the delay from the route's return to the next step, the outcome.

Writes `results/route_gate.json` (no map, no poses).

    python evaluations/find-gym-3353/route_gate.py [STARTS]
"""

import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

from brain.perceive import FrameReportedPipeline  # noqa: E402
from brain.tiered import TieredVision  # noqa: E402
from control.mission_runner import MissionRunner  # noqa: E402
from robot.motion import SafetyViolation  # noqa: E402
from sim.maps import build_world  # noqa: E402
from sim.mock_robot import MockRobot  # noqa: E402
from tests.conftest import mock_world_for  # noqa: E402
from tests.test_bearing_turns import _quiet_cloud  # noqa: E402

TARGET = "red backpack"
OUTAGE_AT_S = 30.0
OUTAGE_S = 110.0
VERB_S = 0.8
MAX_STEPS = 200
TIME_LIMIT_S = 600.0


class OutageBody(MockRobot):
    """A sim body behind a command route that goes down for a while."""

    VERBS = ("turn_left", "turn_right", "drive_forward", "reverse")

    def __init__(self, grid, outage_at_s=None, outage_s=OUTAGE_S, verb_s=VERB_S,
                 route=True, **kw):
        super().__init__(grid, render=False, **kw)
        self.outage_at_s = outage_at_s
        self.outage_s = outage_s
        self.verb_s = verb_s
        self.route = route              # False: /health describes no command route
        self.health_reads = 0
        self.refused = 0

    def route_down(self) -> bool:
        t = self.sim_clock()
        return (self.outage_at_s is not None
                and self.outage_at_s <= t < self.outage_at_s + self.outage_s)

    def _refuse(self, name):
        self.pass_time(self.verb_s)
        self.refused += 1
        raise SafetyViolation(f"Blocked {name}: stopped after 0.0deg through ROS -- the "
                              "wheels did not carry it out (the safety vet, or the chain, "
                              "held them)")

    def verb_plan(self, action, *a, **kw):
        if self.route_down():
            self._refuse(action)
        return super().verb_plan(action, *a, **kw)

    def get_health(self) -> dict:
        self.health_reads += 1
        if not self.route:
            return {"motor_board": None}
        if self.route_down():
            return {"motor_board": {"command": {
                "last_delivered_age_s": round(self.sim_clock() - self.outage_at_s, 3),
                "last_failed_age_s": 0.0}}}
        return {"motor_board": {"command": {"last_delivered_age_s": 0.05,
                                            "last_failed_age_s": None}}}


for _name in OutageBody.VERBS:
    def _make(name):
        base = getattr(MockRobot, name)

        def verb(self, *a, **kw):
            if self.route_down():
                self._refuse(name)
            return base(self, *a, **kw)
        return verb
    setattr(OutageBody, _name, _make(_name))


def start_pose(seed):
    """A free cell of the scaled house, a heading, from `seed`."""
    grid = build_world("scaled_house")
    rng = random.Random(seed)
    while True:
        x, y = rng.randrange(grid.width), rng.randrange(grid.height)
        if all(grid._is_passable(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
            return x + 0.5, y + 0.5, rng.choice((0.0, 1.5708, 3.1416, -1.5708))


def run(seed, outage, gate, route=True, record=False):
    grid = build_world("scaled_house")
    grid.x, grid.y, grid.theta = start_pose(seed)
    robot = OutageBody(grid, outage_at_s=OUTAGE_AT_S if outage else None, route=route)
    tier = TieredVision(FrameReportedPipeline(TARGET), _quiet_cloud,
                        steer_on_sight=True, hold_goal=True)
    runner = MissionRunner(robot, target_object=TARGET, max_steps=MAX_STEPS, policy="tiered",
                           vision_fn=tier, world=mock_world_for(robot),
                           mission_time_limit_s=TIME_LIMIT_S, route_gate=gate)
    runner.start()
    steps_down, actions, prev = 0, [], 0
    first_after = None
    back_at = OUTAGE_AT_S + OUTAGE_S
    while True:
        t_before = robot.sim_clock()
        alive = runner.tick()
        n = len(runner.agent.history)
        if n > prev:
            for r in runner.agent.history[prev:n]:
                actions.append(r.action)
            if outage and OUTAGE_AT_S <= t_before < back_at:
                steps_down += n - prev
            if outage and first_after is None and t_before >= back_at:
                first_after = round(t_before - back_at, 3)
            prev = n
        if not alive:
            break
        robot.pass_time(0.25)
    s = runner.status()
    out = {"seed": seed, "outcome": s["outcome"], "steps": len(runner.agent.history),
           "steps_while_down": steps_down if outage else None,
           "first_step_after_s": first_after, "route_hold": s.get("route_hold"),
           "health_reads": robot.health_reads, "sim_s": round(robot.sim_clock(), 1)}
    if record:
        out["actions"] = actions
    return out


def main(starts=20):
    rows = []
    for seed in range(starts):
        rows.append({"seed": seed,
                     "clear": run(seed, outage=False, gate=True, record=True),
                     "clear_no_route": run(seed, outage=False, gate=True, route=False, record=True),
                     "clear_gate_off": run(seed, outage=False, gate=False, record=True),
                     "dev": run(seed, outage=True, gate=False),
                     "gate": run(seed, outage=True, gate=True)})
        r = rows[-1]
        print(seed, r["clear"]["outcome"], r["dev"]["steps_while_down"], r["gate"]["steps_while_down"],
              r["gate"]["first_step_after_s"], r["gate"]["outcome"], flush=True)

    def rate(key):
        return round(100.0 * sum(1 for r in rows if r[key]["outcome"] == "found") / len(rows), 1)

    summary = {
        "starts": len(rows),
        "outage": {"at_s": OUTAGE_AT_S, "length_s": OUTAGE_S, "verb_s": VERB_S},
        "dev_steps_while_down": [r["dev"]["steps_while_down"] for r in rows],
        "gate_steps_while_down": [r["gate"]["steps_while_down"] for r in rows],
        "gate_first_step_after_s": [r["gate"]["first_step_after_s"] for r in rows],
        "found_rate": {k: rate(k) for k in ("clear", "dev", "gate")},
        "identical_no_route": sum(1 for r in rows if r["clear_no_route"]["actions"]
                                  == r["clear_gate_off"]["actions"]),
        "identical_clear": sum(1 for r in rows if r["clear"]["actions"]
                               == r["clear_gate_off"]["actions"]),
    }
    for r in rows:
        for k in ("clear", "clear_no_route", "clear_gate_off"):
            r[k].pop("actions", None)
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    with open(os.path.join(HERE, "results", "route_gate.json"), "w") as f:
        json.dump({"summary": summary, "rows": rows}, f, indent=1)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 20)
