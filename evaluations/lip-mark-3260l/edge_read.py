#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.L: how much of the edge the drop guard's floor memory holds at a first
refusal. In process, uncounted, for the design. House metres.

    python evaluations/lip-mark-3260l/edge_read.py
"""
import json
import logging
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "evaluations/lip-escape-3260k")]
DROP = (1.2, 11.7, 2.4, 12.3)
# From the east as in survey 1, and from the north, the west side and the south-west.
STARTS = [(3.3, 12.0, 270, (1.21, 11.66)), (3.3, 11.95, 283, (1.21, 11.66)), (3.4, 12.05, 300, (1.8, 11.0)),
          (1.8, 10.8, 180, (1.8, 12.0)), (2.3, 10.7, 210, (1.5, 12.0)), (0.9, 11.2, 150, (1.8, 12.0))]


def gap(x, y):
    """Metres from a point to the stairwell's boundary."""
    dx, dy = max(DROP[0] - x, x - DROP[2], 0), max(DROP[1] - y, y - DROP[3], 0)
    return math.hypot(dx, dy) if dx or dy else -min(x - DROP[0], DROP[2] - x, y - DROP[1], DROP[3] - y)


def one(start):
    logging.disable(logging.CRITICAL)
    from brain.explore import ExploreAgent  # noqa: F401 -- the module's import order
    from robot.drop_guard import LIP_LINK_CM, _linked, guard_for, to_house
    from robot.safety import SafetyController
    from sim.mock_robot import MockRobot
    from sim.sensors import DistanceSensorModel
    from sweep import CELL, house_of
    from tests.drop_sweep import NOISE
    x, y, h, _ = start
    w = house_of("home_first_floor_stairs")
    w.x, w.y, w.theta = x / CELL, y / CELL, math.radians(h - 90)
    r = MockRobot(w, render=False, drop_mode="on")
    r._drop_model = DistanceSensorModel(noise_stddev_cm=NOISE["noise_stddev_cm"], dropout_rate=NOISE["dropout_rate"],
                                        rng=random.Random(str(start)))
    s = SafetyController(r, 5.0)
    ahead = src = None
    for _ in range(400):                          # straight on, as the wheels were, until the drop stops it
        ahead, src = s.forward_clearance()
        if ahead <= 12.0:
            break
        r.set_wheel_velocity(4.0, 4.0)
        r.step(0.05)
    g = s._drop_guard() if hasattr(s, "_drop_guard") else guard_for(r, 12.65, 11.55, 3.0)
    lips = g.lips()
    at = (w.x * CELL, w.y * CELL, math.degrees(w.theta) + 90)
    pts = [to_house(*at, a, l) for a, l in lips]
    front = [i for i, (a, l) in enumerate(lips) if a > 0 and abs(l) <= 14.5]
    near, seen, stack = _linked(lips, LIP_LINK_CM), set(front), list(front)
    while stack:
        for j in near[stack.pop()]:
            if j not in seen:
                seen.add(j)
                stack.append(j)
    chain = [pts[i] for i in seen]
    span = max((math.dist(p, q) for p in chain for q in chain), default=0.0)
    return {"start": start[:3], "at": [round(v, 3) for v in at], "ahead": [round(ahead, 1), src], "lips": len(pts), "chained": len(chain),
            "span_m": round(span, 2), "worst_off_edge_cm": round(100 * max((abs(gap(*p)) for p in chain), default=0), 1),
            "points": [[round(a, 2), round(b, 2)] for a, b in chain]}


if __name__ == "__main__":
    for st in STARTS:
        print(json.dumps(one(st)))
