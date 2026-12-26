# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.L: the lip a goal was refused at, as points for explore's hazard list.

The robot server's drop guard stops the robot at a drop's edge. nav2 does not
know the drop: its next route leads back over it. The brain keeps a floor
memory of its own (`robot/drop_guard.py`, through its own safety layer); this
reads the edge the robot was refused at out of it. Steers only: nothing here
moves the robot or vetoes a move."""

import math

PRESS_S = 2.0           # a goal that ended after a `drop_edge` run this long marks the lip
STEP_M = 0.10           # one mark every 10 cm of lip
FREE_ESCAPES = 3        # wedges with no plan not charged to MAX_ESCAPES, a mission
ASIDE_M = 0.20          # a place this near one held aside is held aside too
REPOST_S = 5.0          # a set nav2 did not take is posted again after this
CLEAR_TOL_M = 0.10      # nav2's goal tolerance: no disc nearer the dock than this


def edge_points(safety, pose: dict) -> list:
    """The remembered edge ahead of the robot in the house frame (metres),
    nearest first, one every STEP_M; [] when the memory holds none. The seeds
    are the samples in the corridor the guard follows, and one cell beside it
    (the memory is 5 cm cells); the rest are chained to them at LIP_LINK_CM."""
    from robot import drop_guard     # here: the brain's import list is pinned (test_brain_server)
    guard = safety._drop_guard()
    folds = guard.folds
    safety.drop_clearance(+1)        # one read, so the memory is at this pose
    if guard.folds == folds:
        return []                    # it could not be: a point would land elsewhere (review)
    lips = guard.lips()
    ahead = guard.half_len + drop_guard.RUN_CM
    side = guard.half_wid + guard.side_margin + drop_guard.CELL_CM
    near = drop_guard._linked(lips, drop_guard.LIP_LINK_CM)
    seen = {i for i, (a, l) in enumerate(lips) if 0 < a <= ahead and abs(l) <= side}
    stack = list(seen)
    while stack:
        for j in near[stack.pop()]:
            if j not in seen:
                seen.add(j)
                stack.append(j)
    kept = []
    for p in sorted((lips[i] for i in seen), key=lambda p: math.hypot(*p)):
        if all(math.dist(p, q) >= STEP_M * 100.0 for q in kept):
            kept.append(p)
    return [drop_guard.to_house(pose["x_m"], pose["y_m"], pose["heading_deg"], a, l)
            for a, l in kept]
