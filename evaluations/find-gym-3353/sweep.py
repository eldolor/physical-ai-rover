# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/find-gym-3353/sweep.py

3.353.C's sweep (criteria C2 and C6): R1c's 690 missions
(`tests/test_bearing_turns.py`: detector 0.9, 10 seeds, the clear starts and
the search offsets, scaled house) through the whole mission path
(`MissionRunner` -> the tier -> `robot/safety.py` -> `MockRobot`), on a body
that turns as commanded (ratio 1.0) or one that turns 0.45 of it (the test
double `ScrubbingRobot`: the simulator models no pivot scrub).

    python evaluations/find-gym-3353/sweep.py <ratio> <max_steps> <arm> [out.json]

`arm`: `measured` (the guard counts the odometry heading) or `commanded`
(dev's count, `tier_spin_guard_measured` off; on a checkout without the
switch, dev itself).
"""

import inspect
import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from brain.tiered import TieredVision  # noqa: E402
from control.mission_runner import MissionRunner  # noqa: E402
from sim.mock_robot import MockRobot  # noqa: E402
from tests.conftest import mock_world_for  # noqa: E402
from tests.test_bearing_turns import (ARRIVED_CELLS, CLEAR_STARTS, GOAL,  # noqa: E402
                                      SEARCH_OFFSETS, SEARCH_START, TARGET, _build,
                                      _Flaky, _quiet_cloud)


class ScrubbingRobot(MockRobot):
    """A MockRobot whose pivots carry `ratio` of what they are told (3.352:
    about 0.45 on hardwood). Its odometry reports the turn it really made,
    as a calibrated `track_scrub` or an IMU would."""

    ratio = 1.0

    def verb_plan(self, action, speed=50, duration=0.5, angle=90):
        if action in ("LEFT", "RIGHT") and angle:
            angle = abs(angle) * self.ratio
        return super().verb_plan(action, speed=speed, duration=duration, angle=angle)


def starts():
    return CLEAR_STARTS + [(*SEARCH_START, o) for o in SEARCH_OFFSETS]


def mission(start, seed, ratio, max_steps, arm):
    x, y, off = start
    grid = _build()
    grid.x, grid.y = x, y
    grid.theta = math.atan2(GOAL[1] - y, GOAL[0] - x) + math.radians(off)
    robot = ScrubbingRobot(grid, render=False)
    robot.ratio = ratio
    kw = {}
    if "spin_guard_measured" in inspect.signature(TieredVision.__init__).parameters:
        kw["spin_guard_measured"] = arm == "measured"
    elif arm == "measured":
        raise SystemExit("this checkout has no measured spin guard")
    tier = TieredVision(_Flaky(TARGET, 0.9, seed), _quiet_cloud,
                        steer_on_sight=True, hold_goal=True, **kw)
    runner = MissionRunner(robot, target_object=TARGET, max_steps=max_steps,
                           policy="tiered", vision_fn=tier, world=mock_world_for(robot))
    runner.start()
    arrived_at = None
    while runner.tick():
        if arrived_at is None and math.dist((grid.x, grid.y), GOAL) <= ARRIVED_CELLS:
            arrived_at = len(runner.agent.history)
    acts = [h.action for h in runner.agent.history]
    whys = [((h.scene.get("_navigate") or {}).get("reasoning") or "")
            for h in runner.agent.history]
    arrived = math.dist((grid.x, grid.y), GOAL) <= ARRIVED_CELLS
    if arrived and arrived_at is None:
        arrived_at = len(acts)
    return {"start": list(start), "seed": seed, "arrived": bool(arrived),
            "steps_to_arrive": arrived_at if arrived else None,
            "steps": len(acts),
            "turns": sum(a in ("LEFT", "RIGHT") for a in acts),
            "spin_guard": sum("spin guard" in w for w in whys)}


def main():
    ratio, max_steps, arm = float(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    out = sys.argv[4] if len(sys.argv) > 4 else None
    t0 = time.time()
    rows = [mission(s, seed, ratio, max_steps, arm) for s in starts() for seed in range(10)]
    arrived = [r for r in rows if r["arrived"]]
    summary = {"ratio": ratio, "max_steps": max_steps, "arm": arm, "missions": len(rows),
               "arrived": len(arrived), "rate": round(len(arrived) / len(rows), 4),
               "mean_steps_to_arrive": round(sum(r["steps_to_arrive"] for r in arrived)
                                             / max(1, len(arrived)), 2),
               "turn_share": round(sum(r["turns"] for r in rows)
                                   / max(1, sum(r["steps"] for r in rows)), 3),
               "spin_guard_fires": sum(r["spin_guard"] for r in rows),
               "wall_s": round(time.time() - t0, 1)}
    print(json.dumps(summary))
    if out:
        Path(out).write_text(json.dumps({"summary": summary, "rows": rows}) + "\n")


if __name__ == "__main__":
    main()
