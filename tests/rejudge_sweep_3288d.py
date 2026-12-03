# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/rejudge_sweep_3288d.py

`PLAN-ros-alignment.md` 3.288.D's in-process sweep (bars in
`docs/plans/ros-alignment/3.288-dpad-ends-mission.md`): a person presses the
D-pad while the arrival's identity call is out and lets go two probes later,
either without moving the robot (`stationary`) or after turning it 180
degrees and driving it forward up to 1 m (`moved`). Before 3.288.D the end
kept the confirmed identity, so a moved run read `found` away from the
target.

The real path in process: `MissionRunner` -> `tiered` -> the halt gate and
SafetyController -> `MockRobot` in `scaled_house`, from the 12
`CLEAR_STARTS` of `tests/test_bearing_turns.py`.

    python tests/rejudge_sweep_3288d.py [--out evaluations/rejudge-3288d/x.jsonl]
"""

import argparse
import json
import logging
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from brain.perceive import FrameReportedPipeline  # noqa: E402
from brain.tiered import TRIGGER_ARRIVAL, TieredVision  # noqa: E402
from control.mission_runner import MissionRunner  # noqa: E402
from robot.interface import Preempted  # noqa: E402
from sim.mock_robot import MockRobot  # noqa: E402
from tests.conftest import mock_world_for  # noqa: E402
from tests.test_bearing_turns import (ARRIVED_CELLS, CLEAR_STARTS, GOAL, TARGET,  # noqa: E402
                                      _quiet_cloud)
from tests.test_cloud_health import _placed  # noqa: E402

MAX_STEPS = 200
RELEASE_AFTER = 2           # probes refused before the person lets go
PUSH_M = 1.0                # how far the person drives it away, at most
PUSH_STEP_S = 0.25
CLEAR_CM = 40.0             # the person stops short of anything ahead
ARMS = ("stationary", "moved")


class Person(MockRobot):
    """Once pressed, every probe is refused (`twin-dpad is driving`) until
    RELEASE_AFTER of them; a `moved` person drives the robot away first."""

    def __init__(self, grid, arm):
        super().__init__(grid, render=False)
        self.arm, self.pressed, self.probes, self.away = arm, False, 0, None

    def press(self):
        if self.pressed:
            return
        self.pressed = True
        if self.arm == "moved":
            MockRobot.turn_left(self, 90)
            MockRobot.turn_left(self, 90)
            start = self.get_odometry().get("distance_m") or 0.0
            for _ in range(40):
                done = (self.get_odometry().get("distance_m") or 0.0) - start
                if done >= PUSH_M or self.get_distance() <= CLEAR_CM:
                    break
                MockRobot.drive_forward(self, 50, PUSH_STEP_S)
        self.away = cells_from_target(self)

    def look_center(self):
        if self.pressed:
            self.probes += 1
            if self.probes <= RELEASE_AFTER:
                raise Preempted("twin-dpad is driving")
        return super().look_center()


def cells_from_target(robot) -> float:
    g = robot.grid if hasattr(robot, "grid") else robot.world
    return math.hypot(g.x - GOAL[0], g.y - GOAL[1])


def run(start, arm, log_to=None, tweak=None) -> dict:
    """One run; `log_to`, a path for its intervention line (3.99); `tweak`,
    called with the runner before it starts (tests)."""
    robot = Person(_placed(start), arm)
    calls = {"all": 0, "after_hold": 0}

    def confirm(frame):
        calls["all"] += 1
        if robot.pressed:
            calls["after_hold"] += 1
        robot.press()                   # the person presses while the call is out
        return _quiet_cloud(frame)      # ... and the cloud then says yes

    tier = TieredVision(FrameReportedPipeline(TARGET), _quiet_cloud, steer_on_sight=True,
                        hold_goal=True, confirm_vision_fn=confirm)
    runner = MissionRunner(robot, target_object=TARGET, max_steps=MAX_STEPS, policy="tiered",
                           vision_fn=tier, world=mock_world_for(robot))
    if log_to is not None:
        from brain.intervention_log import InterventionLog
        runner.intervention_log = InterventionLog(log_to)
    if tweak is not None:
        tweak(runner)
    runner.start()
    while runner.tick():
        pass
    st = runner.status()
    if log_to is not None:
        runner.intervention_done.wait(10)
    end = cells_from_target(robot)
    return {"start": list(start), "arm": arm, "outcome": st["outcome"],
            "reached_arrival": bool(tier.stats.triggers.get(TRIGGER_ARRIVAL)),
            "pressed": robot.pressed, "away_cells": None if robot.away is None
            else round(robot.away, 2), "end_cells": round(end, 2),
            "at_target": end <= ARRIVED_CELLS, "calls": calls["all"],
            "calls_after_hold": calls["after_hold"], "holds": st["holds"]["count"],
            "held_since_confirm": st.get("held_since_confirm"), "steps": st.get("step"),
            "late_pending": runner.late_confirmation_pending()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    logging.disable(logging.WARNING)
    rows = [run(s, arm) for arm in ARMS for s in CLEAR_STARTS]
    out = open(args.out, "w") if args.out else None
    for r in rows:
        line = json.dumps(r)
        print(line)
        if out:
            out.write(line + "\n")
    if out:
        out.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
