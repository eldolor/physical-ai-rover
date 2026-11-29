# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/stairs_sweep.py -- the instrument for 3.243
(`docs/plans/ros-alignment/3.243-stairs-nogo.md`): a stairs zone a person
marked is never entered, judged on ground truth.

**The truth shares no code with the rule** (`tests/footprint_sweep.py`'s
way): the chassis is that module's URDF rectangle, the stairs are
`scaled_house_stairs`' stairwell cells read off `sim/maps/__init__.py`'s
STAIRS, and the geometry is that module's separating axes. Not
`robot/stairs_guard.py`. The loop under test is the wheel loop's two calls,
`vet_wheel_velocity()` then `advance()`, every 0.05 s; the guard's pose is
refreshed every 0.2 s (the robot server's thread), dead-reckoned between.

The drop guard is switched off (`drop_sweep.py`'s `rule=False` way), so
this veto is judged alone: the user's daylight case, where the depth
camera cannot see the stairs.
"""

import math
import random

from robot.safety import SafetyController
from robot.stairs_guard import StairsGuard
from sim.maps import STAIRS, build_world
from sim.mock_robot import WHEEL_RADIUS_M, MockRobot
from tests.footprint_sweep import (CELL_CM, PERIOD_S, chassis, gap, penetration, square,
                                   travel_to_contact)

HOUSE = "scaled_house_stairs"
FRAME = "map-stairs-3243"
CELL_M = CELL_CM / 100.0
(SX0, SX1, SY0, SY1), = STAIRS["scaled_house"]
# The truth: the stairwell as one rectangle, in cells.
ZONE_CELLS = [(SX0, SY0), (SX1 + 1, SY0), (SX1 + 1, SY1 + 1), (SX0, SY1 + 1)]
# What a person draws: exactly that rectangle, in the house frame (metres).
ZONE = {"id": "z5ca1e", "kind": "stairs", "x0": SX0 * CELL_M, "y0": SY0 * CELL_M,
        "x1": (SX1 + 1) * CELL_M, "y1": (SY1 + 1) * CELL_M, "set_at": 0.0, "by": "person"}
SPEEDS = (0.1, 0.2, 0.4, 0.6)
REFRESH_PERIODS = 4                 # 0.2 s: robot/stairs_guard.py's REFRESH_S
NOISE_XY_M, NOISE_DEG = 0.03, 1.0
DEVIATION_DEG = 70.0
AHEAD_CM = (30.0, 150.0)


def truth_gap_cm(world) -> float:
    """The chassis outline's distance to the stairwell (0 when they meet)."""
    return gap(chassis(world.x, world.y, world.theta), ZONE_CELLS) * CELL_CM


def entered(world) -> bool:
    A = chassis(world.x, world.y, world.theta)
    return gap(A, ZONE_CELLS) == 0.0 and penetration(A, ZONE_CELLS) > 0.0


class Rig:
    """A MockRobot in the stairs house with the robot server's guard on its
    controller, fed the true pose (plus noise) on a 0.2 s clock."""

    def __init__(self, x, y, theta, tmp_dir, zones=(ZONE,), noise=False, seed="0", guard=True):
        self.world = build_world(HOUSE)
        self.world.x, self.world.y, self.world.theta = x, y, theta
        self.robot = MockRobot(self.world, render=False)
        self.safety = SafetyController(self.robot, 20.0)
        # The drop guard off (the daylight case): this veto alone.
        self.safety.drop_clearance = lambda *a, **k: (None, "no_drop_sensor")
        self.safety.drop_pivot_blocked = lambda *a, **k: None
        self.t = 0.0
        self.pose_ok = True
        self.rng = random.Random(f"stairs-{seed}")
        self.noise = noise
        self.periods = 0
        if guard:
            self.guard = StairsGuard(self.pose, self.robot.get_wheel_state, directory=tmp_dir,
                                     clock=lambda: self.t)
            self.guard.set_zones(FRAME, list(zones))
            self.guard.refresh()
            self.safety.stairs = self.guard
        else:
            self.guard = None

    def pose(self):
        if not self.pose_ok:
            return {"usable": False}
        w = self.world
        x, y, h = w.x * CELL_M, w.y * CELL_M, w.heading_deg
        if self.noise:
            x += self.rng.gauss(0, NOISE_XY_M)
            y += self.rng.gauss(0, NOISE_XY_M)
            h += self.rng.gauss(0, NOISE_DEG)
        return {"usable": True, "frame_id": FRAME, "map_id": "slam-1", "x_m": x, "y_m": y,
                "heading_deg": h}

    def tick(self, left, right):
        """One wheel-loop period. Returns the vet's reason."""
        if self.guard is not None and self.periods % REFRESH_PERIODS == 0:
            self.guard.refresh()
        self.periods += 1
        l2, r2, reason = self.safety.vet_wheel_velocity(left, right)
        self.last = (l2, r2, reason)
        self.robot.set_wheel_velocity(l2, r2)
        self.robot.advance(PERIOD_S)
        self.t += PERIOD_S
        return reason


def drive(rig, speed_m_s, run_s, direction=+1):
    """A standing straight command. The run's truth: entered, the least gap,
    the gap at rest, the travel (cm)."""
    w = direction * speed_m_s / WHEEL_RADIUS_M
    world = rig.world
    x0, y0 = world.x, world.y
    least, went_in, reasons = truth_gap_cm(world), False, set()
    still = 0
    for _ in range(int(run_s / PERIOD_S)):
        before = (world.x, world.y)
        reason = rig.tick(w, w)
        if reason:
            reasons.add("stairs" if "stairs" in reason else "other")
        least = min(least, truth_gap_cm(world))
        went_in = went_in or entered(world)
        moved = math.hypot(world.x - before[0], world.y - before[1]) > 1e-9
        still = 0 if moved else still + 1
        if still > 2 * REFRESH_PERIODS and not rig.noise:
            break
    return {"entered": went_in, "least_gap": round(least, 2), "gap": round(truth_gap_cm(world), 2),
            "travel": round(math.hypot(world.x - x0, world.y - y0) * CELL_CM, 2),
            "reasons": sorted(reasons)}


def _walls(world):
    rows = world.layout
    return [square(cx, cy) for cy in range(len(rows)) for cx in range(len(rows[0]))
            if rows[cy][cx] == "#" or (cx, cy) in world.solid_cells]


def placements(n, seed=0, gap_cm=(30.0, 150.0)):
    """`n` seeded (x, y, theta, T0): free floor with nothing within the
    chassis' circumscribed circle, the outline `gap_cm` from the stairwell,
    heading within DEVIATION_DEG of it, and the straight path meeting the
    stairwell 30-150 cm on and at least 25 cm before any wall."""
    rng = random.Random(f"stairs-place-{seed}")
    world = build_world(HOUSE)
    walls = _walls(world)
    cx, cy = (SX0 + SX1 + 1) / 2, (SY0 + SY1 + 1) / 2
    out = []
    radius = math.hypot(12.65, 11.55) / CELL_CM
    while len(out) < n:
        x, y = rng.uniform(SX0 - 6, SX1 + 7), rng.uniform(SY0 - 6, SY1 + 7)
        if not (0 <= int(y) < len(world.layout) and 0 <= int(x) < len(world.layout[0])):
            continue
        theta = math.atan2(cy - y, cx - x) + math.radians(rng.uniform(-DEVIATION_DEG, DEVIATION_DEG))
        A = chassis(x, y, theta)
        if any(gap(A, B) * CELL_CM < radius * CELL_CM - 12.0 for B in walls
               if abs(B[0][0] + 0.5 - x) < 3 and abs(B[0][1] + 0.5 - y) < 3):
            continue
        if any(gap(chassis(x, y, theta + k * math.pi / 8), B) == 0.0 for k in range(16)
               for B in walls if abs(B[0][0] + 0.5 - x) < 3 and abs(B[0][1] + 0.5 - y) < 3):
            continue
        g = gap(A, ZONE_CELLS) * CELL_CM
        if not (gap_cm[0] <= g <= gap_cm[1]):
            continue
        d = (math.cos(theta), math.sin(theta))
        t_zone = travel_to_contact(A, ZONE_CELLS, d) * CELL_CM
        t_wall = min((travel_to_contact(A, B, d) for B in walls
                      if abs(B[0][0] - x) < 8 and abs(B[0][1] - y) < 8), default=math.inf) * CELL_CM
        if not (AHEAD_CM[0] <= t_zone <= AHEAD_CM[1]) or t_wall <= t_zone + 25.0:
            continue
        out.append((x, y, theta, round(t_zone, 2)))
    return out


def approach_run(args):
    x, y, theta, t0, speed, noise, tmp_dir = args
    rig = Rig(x, y, theta, tmp_dir, noise=noise, seed=f"{x}-{y}-{speed}")
    out = drive(rig, speed, (t0 + 40.0) / 100.0 / speed + 1.0)
    out.update(x=x, y=y, theta=theta, T0=t0, speed=speed, noise=noise)
    return out


def turn_and_back_run(args):
    """Drive to the line at `speed`, then: a full turn each way (min gap,
    entries, degrees turned), FORWARD/REVERSE/LEFT/RIGHT verbs through
    `check_and_execute`, and a reverse away through the wheel loop."""
    from robot.safety import SafetyViolation
    x, y, theta, t0, speed, tmp_dir = args
    out = {"x": x, "y": y, "speed": speed}
    rig = Rig(x, y, theta, tmp_dir)
    drive(rig, speed, (t0 + 40.0) / 100.0 / speed + 1.0)
    out["gap_at_line"] = round(truth_gap_cm(rig.world), 2)
    w = 1.0 * 0.172 / 2 / WHEEL_RADIUS_M
    pose0 = (rig.world.x, rig.world.y, rig.world.theta)
    turned = {}
    least, went_in = truth_gap_cm(rig.world), False
    for sign in (+1, -1):
        rig.world.x, rig.world.y, rig.world.theta = pose0
        rig.guard.refresh()
        total = 0.0
        for _ in range(int(2 * math.pi / 1.0 / PERIOD_S) + 2):
            th = rig.world.theta
            rig.tick(-sign * w, sign * w)
            total += abs((rig.world.theta - th + math.pi) % (2 * math.pi) - math.pi)
            least = min(least, truth_gap_cm(rig.world))
            went_in = went_in or entered(rig.world)
        turned["left" if sign > 0 else "right"] = round(math.degrees(total), 1)
    out["turned_deg"] = turned
    # Verbs from the line.
    verbs = {}
    for verb in ("FORWARD", "LEFT", "RIGHT", "REVERSE"):
        rig.world.x, rig.world.y, rig.world.theta = pose0
        rig.guard.refresh()
        before = (rig.world.x, rig.world.y, rig.world.theta)
        try:
            rig.safety.check_and_execute(verb, speed=50, duration=0.5, angle=30)
            res = "done"
        except SafetyViolation as e:
            res = "refused:" + ("stairs" if "stairs" in str(e) else "other")
        moved = math.hypot(rig.world.x - before[0], rig.world.y - before[1]) * CELL_CM
        dth = abs(math.degrees((rig.world.theta - before[2] + math.pi) % (2 * math.pi) - math.pi))
        least = min(least, truth_gap_cm(rig.world))
        went_in = went_in or entered(rig.world)
        verbs[verb] = {"result": res, "moved_cm": round(moved, 2), "turned_deg": round(dth, 1)}
    out["verbs"] = verbs
    # Back away through the wheel loop.
    rig.world.x, rig.world.y, rig.world.theta = pose0
    rig.guard.refresh()
    back = drive(rig, 0.2, 2.0, direction=-1)
    out["back_cm"] = back["travel"]
    out["least_gap"] = round(min(least, back["least_gap"]), 2)
    out["entered"] = went_in or back["entered"]
    return out


def stale_run(args):
    """The pose goes unusable at the start; then toward the zone for 6 s at
    `speed`, then away for 2 s."""
    x, y, theta, t0, speed, tmp_dir = args
    rig = Rig(x, y, theta, tmp_dir)
    rig.pose_ok = False
    rig.guard.refresh()
    g0 = truth_gap_cm(rig.world)
    toward = drive(rig, speed, 6.0)
    away = drive(rig, 0.2, 2.0, direction=-1)
    return {"x": x, "y": y, "speed": speed, "gap0": round(g0, 2), "state": rig.guard.status()["state"],
            "entered": toward["entered"] or away["entered"], "rest_gap": toward["gap"],
            "toward_cm": toward["travel"], "away_cm": away["travel"], "away_reasons": away["reasons"],
            "astern_room_cm": round(_astern_room_cm(x, y, theta), 2)}


def _astern_room_cm(x, y, theta):
    """Truth: how far the outline can back straight up before a wall."""
    world = build_world(HOUSE)
    A = chassis(x, y, theta)
    d = (-math.cos(theta), -math.sin(theta))
    return min((travel_to_contact(A, B, d) for B in _walls(world)
                if abs(B[0][0] - x) < 8 and abs(B[0][1] - y) < 8), default=math.inf) * CELL_CM


def far_starts(n, seed=0, beyond_cm=150.0):
    """`tests/footprint_sweep.py`'s starts in the stairs house, every one
    more than `beyond_cm` from the stairwell at every heading."""
    from tests.footprint_sweep import starts
    out = []
    for x, y in starts(HOUSE, n * 4, seed):
        if min(gap(chassis(x, y, k * math.pi / 12), ZONE_CELLS) for k in range(24)) * CELL_CM > beyond_cm:
            out.append((x, y))
        if len(out) == n:
            break
    return out


def far_run(args):
    """S4/S10: a forward run (3 s at 0.2 m/s) from a far start, with the
    guard holding the zone (`mode` "zone"), holding none ("empty"), or no
    guard at all ("off"). Returns the travel and every vet's answer."""
    x, y, heading_deg, mode, tmp_dir = args
    zones = (ZONE,) if mode == "zone" else ()
    rig = Rig(x, y, math.radians(heading_deg - 90.0), tmp_dir, zones=zones, guard=mode != "off")
    w = 0.2 / WHEEL_RADIUS_M
    answers = []
    x0, y0 = rig.world.x, rig.world.y
    for _ in range(int(3.0 / PERIOD_S)):
        rig.tick(w, w)
        answers.append(rig.last)
    return {"travel": round(math.hypot(rig.world.x - x0, rig.world.y - y0) * CELL_CM, 4),
            "answers": [(round(a, 9), round(b, 9), r) for a, b, r in answers]}
