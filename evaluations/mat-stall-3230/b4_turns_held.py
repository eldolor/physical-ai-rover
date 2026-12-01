# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/mat-stall-3230/b4_turns_held.py

3.230.B4's diagnostic, not a model: `held_baseline.py --steps inf` with one
change, a turn held by a step as a pivot into a low board was before B
(`MockRobot._step_solids()`'s `rot` set back to every solid cell). It asks
whether B4's gap from A's numbers is the turn rule alone: if this arm gives
A's numbers back, nothing else in the step model moved them.

    python evaluations/mat-stall-3230/b4_turns_held.py out.json
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import sim.mock_robot as mr                      # noqa: E402
import held_baseline as hb                       # noqa: E402

_orig = mr.MockRobot._step_solids


def _turns_held(self, steps, speed, want_cells):
    sets = _orig(self, steps, speed, want_cells)
    sets["rot"] = self.world.solid_cells
    return sets


mr.MockRobot._step_solids = _turns_held          # inherited by forked workers

if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(2) as ex:
        rows = list(ex.map(hb.mission, hb.args_list(low_steps=float("inf"))))
    v = hb.verdict(rows)
    print(json.dumps(v))
    if len(sys.argv) > 1:
        with open(sys.argv[1], "w") as fh:
            json.dump({"verdict": v, "rows": rows}, fh, indent=1)
