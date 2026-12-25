# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.430's bar 9 (M38): finds on `hazard_course` and `home_first_floor`, 10 starts
each, three arms on the same starts, once, nothing tuned.

The recorded harnesses, unchanged: 3.358's (`evaluations/hazard-course-3358/sweep.py`)
and 3.237's (`evaluations/explore3-3237/sweep.py`), MissionRunner -> explore -> the
safety layer -> MockRobot, arm `L` (the floor band withheld, as the Rover), nav goals
driven through the vet. An arm sets the margin of EVERY controller made: the brain's
and nav's.

    python evaluations/dynamic-margin-3430/finds.py <F20|F5|DYN> <hazard|home> <out.json>
"""
import importlib.util
import json
import sys
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
ARMS = {"F20": (20.0, False), "F5": (5.0, False), "DYN": (20.0, True)}
STARTS = 10


def load(name, path):
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, ROOT / "evaluations" / path / "sweep.py")
        sys.modules[name] = mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    return sys.modules[name]


def set_arm(arm, made, body):
    """Every SafetyController from here on has the arm's margin, on simulated time."""
    from robot.safety import SafetyController
    line, on = ARMS[arm]
    init = SafetyController.__init__

    def forced(self, robot, min_distance_cm=20.0, *a, **k):
        k["dynamic_margin"] = on
        init(self, robot, line, *a, **k)
        world = body[0].world                   # the brain's is a wrapper of it
        self.settle_clock = lambda: world.sim_time
        self.settle_sleep = body[0].pass_time
        if on:
            self.tight.clock = lambda: world.sim_time
        made.append(self)
    SafetyController.__init__ = forced


def job(task):
    arm, where, k = task
    made, body = [], []
    set_arm(arm, made, body)
    s37 = load("sweep3237", "explore3-3237")
    walked = [0.0, 0, 0]
    build = s37.build_robot

    def metered(a, world):
        robot = build(a, world)
        body.append(robot)
        step = robot.step

        def counted(dt):
            out = step(dt)
            walked[0] += abs(out["moved_m"])
            walked[1] += bool(out["blocked"])
            return out
        robot.step = counted
        return robot
    s37.build_robot = metered
    if where == "hazard":
        s58 = load("sweep3358", "hazard-course-3358")
        row = s58.run(("L", *s58.starts()[k]))
    else:
        import logging
        logging.disable(logging.WARNING)
        s37.STARTS = STARTS
        row = s37.run(("L", "home_first_floor", *s37.starts("home_first_floor")[k], "find"))
    row.update(arm=arm, where=where, k=k, metres=round(walked[0], 2), blocked=walked[1],
               lines=sorted({c.min_distance_cm for c in made}), controllers=len(made))
    return row


def main(arm, where, out, ks=range(STARTS)):
    with Pool(1, maxtasksperchild=1) as pool:
        rows = pool.map(job, [(arm, where, k) for k in ks], chunksize=1)
    Path(out).write_text(json.dumps(rows, indent=0))


if __name__ == "__main__":
    main(*sys.argv[1:4], *([[int(k) for k in sys.argv[4:]]] if len(sys.argv) > 4 else []))
