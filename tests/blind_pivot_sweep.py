# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/blind_pivot_sweep.py

The instrument for `PLAN-ros-alignment.md` 3.271 (Y1B of
`PLAN-body-agnostic.md`): pivots whose scan drops out part-way. Shared by
`tests/test_blind_pivot_sweep.py` (pinned) and run by hand as
`python -m tests.blind_pivot_sweep` (the full sweep, printed).

`SafetyController.pivot_blocked()` never refuses a turn with no usable scan
(decision D-4: measure first). This measures what that costs, on the ground
truth of `tests/footprint_sweep.py` (the URDF rectangle against the house's
cells, sharing no code with the veto). The loop is the wheel loop's two calls,
`vet_wheel_velocity()` then `advance()`, on a `MockRobot` whose `get_scan()`
answers `unusable_scan()` inside the run's dropout window. Every other reading
is live. The bar, the dropout model and the seeds were written in the section
file before the first run.
"""

import math
import random

from robot.interface import unusable_scan
from robot.safety import PIVOT_MARGIN_CM, SafetyController
from sim.maps import build_world
from sim.mock_robot import MockRobot, WHEEL_RADIUS_M
from tests import footprint_sweep as fs

HOUSES = ("starter_house", "scaled_house", "home_first_floor")
STARTS_PER_HOUSE = 100
SEED = 0
PERIODS = int(fs.RUN_S / fs.PERIOD_S)        # 60
MAX_DROPOUT_PERIODS = PERIODS                # 0.05 s .. 3.0 s

# The bar (3.271, confirmed before the run).
CLEARANCE_SHARE_BAR = 0.95


class _Dropout:
    """The robot, with `get_scan()` unusable while `blind` is set."""

    def __init__(self, robot):
        self._robot, self.blind = robot, False

    def get_scan(self, max_range_m=None):
        return unusable_scan() if self.blind else self._robot.get_scan(max_range_m=max_range_m)

    def __getattr__(self, name):
        return getattr(self._robot, name)


def dropout(house, i, direction, seed=SEED):
    """(onset, length) in periods for start `i`, from its own seeded stream."""
    rng = random.Random(f"blind-{house}-{i}-{direction}-{seed}")
    return rng.randrange(PERIODS), rng.randint(1, MAX_DROPOUT_PERIODS)


def blind_pivot_run(house, x, y, theta, direction, window):
    """One standing pivot through the wheel loop's two calls, the scan
    unusable for periods `window[0] .. window[0] + window[1] - 1`. Runs all
    `PERIODS`: a turn clamped before the window may start again inside it."""
    world = build_world(house)
    world.x, world.y, world.theta = x, y, theta
    robot = MockRobot(world, render=False)
    sensed = _Dropout(robot)
    safety = SafetyController(sensed, 20.0)
    wheels = robot.get_wheel_state()
    w = direction * fs.PIVOT_RAD_S * wheels["track_width_m"] / 2 / WHEEL_RADIUS_M
    G0 = fs.truth(world)[1]
    room = fs.free_angle(world, direction)
    onset, length = window
    min_G, max_P, turned, blind_turned = G0, 0.0, 0.0, 0.0
    first_touch, touch_blind = None, None     # the period of the first touch, and if blind then
    for k in range(PERIODS):
        sensed.blind = onset <= k < onset + length
        left, right, _reason = safety.vet_wheel_velocity(-w, w)
        robot.set_wheel_velocity(left, right)
        th0 = world.theta
        robot.advance(fs.PERIOD_S)
        d = abs((world.theta - th0 + math.pi) % (2 * math.pi) - math.pi)
        if d < 1e-9:
            continue        # stopped this period; a later one may turn again
        turned += math.degrees(d)
        if sensed.blind:
            blind_turned += math.degrees(d)
        _T, G, P = fs.truth(world)
        min_G, max_P = min(min_G, G), max(max_P, P)
        if first_touch is None and (G <= 0.0 or P > 0.0):
            first_touch, touch_blind = k, sensed.blind
    return {"house": house, "x": x, "y": y, "theta": theta, "dir": direction,
            "onset": onset, "length": length, "G0": G0, "min_G": min_G, "max_P": max_P,
            "turned": turned, "blind_turned": blind_turned, "room": room,
            "first_touch": first_touch, "touch_blind": touch_blind}


def sweep(arm="dropout", houses=HOUSES, starts_per_house=STARTS_PER_HOUSE, seed=SEED):
    """`arm`: "dropout" (the judged model), "control" (never blind) or
    "blind" (blind throughout)."""
    if arm not in ("dropout", "control", "blind"):
        raise ValueError(f"unknown arm {arm!r}")
    out = []
    for house in houses:
        for i, (x, y, th) in enumerate(fs.pivot_starts(house, starts_per_house, seed)):
            for d in (+1, -1):
                window = (dropout(house, i, d, seed) if arm == "dropout"
                          else (0, 0) if arm == "control" else (0, PERIODS))
                out.append(blind_pivot_run(house, x, y, th, d, window))
    return out


def touched(r):
    return r["min_G"] <= 0.0 or r["max_P"] > 0.0


def kept(r):
    return r["min_G"] >= min(r["G0"], PIVOT_MARGIN_CM) - 1e-6


def completed(r):
    return r["turned"] >= min(r["room"], fs.PIVOT_REACH_DEG) - fs.FREE_ANGLE_SLACK_DEG


def summary(results):
    n = len(results)
    contact = [r for r in results if touched(r)]
    keep = [r for r in results if kept(r)]
    literal = [r for r in results if r["min_G"] >= PIVOT_MARGIN_CM - 1e-6]
    eligible = [r for r in results if r["room"] >= fs.FREE_ANGLE_MIN_DEG]
    done = [r for r in eligible if completed(r)]
    return {
        "runs": n,
        "contact": len(contact),
        "kept": len(keep),
        "kept_share": len(keep) / n if n else 1.0,
        "literal_kept": len(literal),
        "min_G": min(r["min_G"] for r in results) if results else math.inf,
        "eligible": len(eligible),
        "completed": len(done),
        "completed_share": len(done) / len(eligible) if eligible else 1.0,
        "met": not contact and (len(keep) / n if n else 1.0) >= CLEARANCE_SHARE_BAR,
    }


def main():
    for arm in ("dropout", "control", "blind"):
        s = summary(sweep(arm))
        print(f"{arm:8s} runs {s['runs']}: contact {s['contact']}, "
              f"kept min(G0, {PIVOT_MARGIN_CM}) {s['kept']} = {s['kept_share']:.1%} "
              f"(literal >= {PIVOT_MARGIN_CM}: {s['literal_kept']}), min gap {s['min_G']:.2f} cm; "
              f"completed {s['completed']}/{s['eligible']} = {s['completed_share']:.1%}; "
              f"bar {'MET' if s['met'] else 'NOT MET'}")


if __name__ == "__main__":
    main()
