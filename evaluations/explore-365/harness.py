# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/explore-365/harness.py -- 3.65 phase 2: one `explore` mission in
a usable ProcTHOR house, as tests/procthor_sweep.py runs it (FakeNav for
nav2), with the goal choice given as weights (None = the rule) and the
metres driven measured: each succeeded nav goal's shortest path on the true
floor, plus what the verbs drove (`MockRobot`'s odometer).
"""
import math
import os
import sys
import threading
from collections import deque

# 3.186: this checkout's root, never "." -- "." loaded the LAUNCH directory's
# brain/ whatever checkout a sweep named (3.180's void baseline).
ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if sys.path[:1] != [ROOT]:
    sys.path.insert(0, ROOT)


def _own_checkout(imported_only: bool) -> None:
    """Refuse robot code from another checkout: imported before this file
    (checked first), or found earlier on the path (checked after the imports)."""
    for pkg in ("brain", "control", "sim", "world", "tests"):
        if imported_only and pkg not in sys.modules:
            continue
        where = os.path.dirname(os.path.realpath(__import__(pkg).__file__))
        if where != os.path.join(ROOT, pkg):
            raise SystemExit(f"{pkg} is {where}, not under {ROOT}: this harness's own checkout")


_own_checkout(imported_only=True)
from brain.goal_policy import LinearGoalPolicy            # noqa: E402
from control.mission_runner import MissionRunner          # noqa: E402
from sim.maps import build_world                          # noqa: E402
from sim.maps.procthor import TARGET                      # noqa: E402
from sim.mock_robot import MockRobot                      # noqa: E402
from sim.mock_world import MockWorld                      # noqa: E402
from tests.procthor_sweep import MAX_STEPS, TICK_CAP      # noqa: E402
from sim.grid_world import CELL_WALL                       # noqa: E402
from tests.test_explore import CELL, FakeNav              # noqa: E402

# Every harness that imports this one records the brain it ran.
_own_checkout(imported_only=False)
BRAIN = os.path.join(ROOT, "brain")
print(f"brain: {BRAIN}", file=sys.stderr)

GOAL_COST, METRE_COST = 0.02, 0.01   # 3.65 phase 2's reward, fixed before training
# A mission that raises scores far below any miss (200 goals and 2 km driven
# is -25), so the trainer can never learn to crash.
CRASH_COST = 100.0


# The thread `MissionRunner._end` cancels the mission's own nav2 goal on
# (tests/test_metered_nav.py fails if it is renamed).
END_THREAD = "mission-goal-end"


class MeteredNav(FakeNav):
    """FakeNav that adds each succeeded goal's shortest true-floor path."""

    def __init__(self, robot):
        super().__init__(robot)
        self.metres = 0.0

    def _path_cells(self, a, b):
        g = self.grid
        dist, q = {a: 0}, deque([a])
        while q:
            c = q.popleft()
            if c == b:
                return dist[c]
            for n in ((c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)):
                if n not in dist and g._cell(*n) != CELL_WALL and n not in g.objects:
                    dist[n] = dist[c] + 1
                    q.append(n)
        return 0

    def get_goal(self):
        # 3.307.N: the mission's end cancels its own goal on a thread of its
        # own (`MissionRunner`'s "mission-goal-end", 3.76 C1), polling first.
        # FakeNav would carry the goal out on that poll -- and this would
        # meter it -- whenever the thread beat the harness's read of
        # `metres`: a race, 0.30 m on procthor:val:36. nav2 would be mid-drive
        # and take the cancel, so that poll reports the goal as it stands.
        if threading.current_thread().name == END_THREAD:
            self.calls.append(("get",))
            return {"goal": self.goal, "plan": []}
        g = self.grid
        start = (g.robot_x, g.robot_y)
        active = bool(self.goal and self.goal["state"] == "active")
        out = super().get_goal()
        if active and self.goal["state"] == "succeeded":
            to = (math.floor(self.goal["x_m"] / CELL), math.floor(self.goal["y_m"] / CELL))
            self.metres += self._path_cells(start, to) * CELL
        return out


def run_house(index: int, weights=None, policy=None, split: str = "val") -> dict:
    """`weights` -> a LinearGoalPolicy; `policy` -> any object with
    `best`/`score` (the network, or train_net.py's sampler). Neither: the rule."""
    grid = build_world(f"procthor:{split}:{index}")
    robot = MockRobot(grid, render=False)
    nav = MeteredNav(robot)
    runner = MissionRunner(robot, target_object=TARGET, policy="explore", navigator=nav,
                           world=MockWorld(grid), max_steps=MAX_STEPS,
                           clock=lambda: grid.sim_time, idle=robot.pass_time)
    if weights is not None:
        runner.agent.goal_policy = LinearGoalPolicy(weights)
    if policy is not None:
        runner.agent.goal_policy = policy
    row = {"index": index}
    try:
        runner.start()
        ticks = 0
        while runner.tick() and ticks < TICK_CAP:
            ticks += 1
        s = runner.status()
        row.update(outcome=s["outcome"], ticks=ticks, capped=ticks >= TICK_CAP,
                   goals=s.get("explore", {}).get("goals_sent") or 0,
                   metres=round(nav.metres + robot._path_m, 2))
    except Exception as e:  # noqa: BLE001 -- counted, never hidden
        row.update(outcome="exception", error=f"{type(e).__name__}: {e}", goals=0, metres=0.0)
    if row["outcome"] == "exception":
        # Never better than a real miss, or the trainer would learn to crash.
        row["reward"] = -CRASH_COST
    else:
        row["reward"] = round((row["outcome"] == "found") - GOAL_COST * row["goals"]
                              - METRE_COST * row["metres"], 4)
    return row
