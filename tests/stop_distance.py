# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""tests/stop_distance.py -- 3.427: run a whole-mission harness at a named stop
distance, without editing it.

The harnesses (`evaluations/mat-stall-3230/held_baseline.py`, 3.204's sweep,
`tests/planner_sweep.py`, ...) build `MissionRunner` with its own default, 5 cm
since 3.370, and `tests/felt_sweep.py`'s SlipNav vets its driving with a
controller hard-coded at 20 cm, which stands for the robot server's. Their
records were made with both at 20 cm.
"""
import inspect
import math

SHIPPED_CM = 5.0        # config/robot.yaml's, both keys (pinned in tests/test_stop_distance.py)
RECORDED_CM = 20.0      # what the sweeps' records were made at, before 3.370


def set_stop(setattr_, brain_cm, nav_cm=None, leave_cm=None):
    """Set the brain's stop distance and the nav stand-in's (the same unless
    given) through `setattr_(object, name, value)`: `monkeypatch.setattr` in a
    test, the built-in in a process of its own. `leave_cm`: the stop distance
    the goal clearance alone is computed from, by the rule before 3.428, half the
    length plus the stop (3.427's diagnosis; 5 gives its 5 cm arm on today's code)."""
    from control.mission_runner import MissionRunner
    from robot.safety import SafetyController
    from tests import felt_sweep
    nav_cm = brain_cm if nav_cm is None else nav_cm
    init = MissionRunner.__init__
    named = [n for n, p in inspect.signature(init).parameters.items()
             if p.default is not p.empty and p.kind is p.POSITIONAL_OR_KEYWORD]
    values = list(init.__defaults__)
    values[named.index("min_distance_cm")] = float(brain_cm)
    setattr_(init, "__defaults__", tuple(values))
    setattr_(felt_sweep, "SafetyController",
             lambda robot, _cm, **kw: SafetyController(robot, float(nav_cm), **kw))
    if leave_cm is not None:
        from brain import explore
        from tests.rover_geometry import leave_clearance_m
        setattr_(explore, "goal_cells", lambda body, res: math.ceil(
            leave_clearance_m(float(leave_cm), body.footprint.length_m) / res))
