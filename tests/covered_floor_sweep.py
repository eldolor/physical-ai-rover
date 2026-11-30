# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/covered_floor_sweep.py

The instrument for `docs/plans/ros-alignment/3.248-covered-floor-escape.md`
criteria 1-3: a dead-end corner with a turn inside it, the Rover's self box
configured, and a REVERSE asked as the brain asks it (`line_up=True`, what the
robot server passes for an autonomous driver) or as a person asks it.

**Judged on ground truth** (CLAUDE.md section 6): the contact gap is
`tests/footprint_sweep.py`'s, off the house's cells; "outside covered floor"
is measured against the outlines the sim body TRULY occupied (its pose every
period), never against the grid under test.
"""
import math
import random

from robot.safety import SafetyController, SafetyViolation
from sim.grid_world import GridWorld
from sim.mock_robot import MockRobot, WHEEL_RADIUS_M
from tests import footprint_sweep as fs

ROVER_BOX = (-7.1, 3.2, -10.7, 8.5)       # 3.218's measured box
CELL_CM = fs.CELL_CM
HL_CM, HW_CM = fs.HALF_LENGTH * CELL_CM, fs.HALF_WIDTH * CELL_CM
# A dead end, 60 cm wide (two cells), 2.4 m long, walled all round.
LAYOUT = ["##########",
          "#........#",
          "#........#",
          "##########"]

# Criteria (written before the run, the section file).
N_STARTS = 24
G_BAR_CM = fs.G_BAR_CM          # 1: no contact
BACK_MIN_CM = 15.0              # 1, 3: the back-out moves at least this
TODAY_MAX_CM = 1.0              # 1: today's code moves under this
OUTSIDE_BAR_CM = 2.5            # 2: never farther outside the floor it truly covered
IN_MIN_CM = 40.0                # a start that drove in less tests nothing


def corner_start(seed: int) -> dict:
    """A start in the dead end: the side wall 3.5-8 cm off one flank (beyond
    the corridor's 3 cm side margin, so forward is not refused at once),
    45-75 cm short of the end wall's bar, a heading within 5 deg of straight
    in, and the turn to make once forward is refused: 10-45 deg, toward the
    side wall or away."""
    rng = random.Random(3248_000 + seed)
    side = rng.choice((+1, -1))              # +1: the wall at the grid's bottom
    gap_cm = rng.uniform(3.5, 8.0)
    y = (3 - fs.HALF_WIDTH - gap_cm / CELL_CM) if side > 0 else (1 + fs.HALF_WIDTH + gap_cm / CELL_CM)
    x = 9 - fs.HALF_LENGTH - (20.0 + rng.uniform(45.0, 75.0)) / CELL_CM
    return {"seed": seed, "x": x, "y": y, "yaw0_deg": rng.uniform(-5.0, 5.0),
            "turn_deg": rng.uniform(10.0, 45.0) * rng.choice((+1, -1)),
            "side": side, "gap_cm": gap_cm}


def _outline_points(x, y, theta, step_cm=0.5):
    """The outline's perimeter, in cm, world frame."""
    ux, uy = math.cos(theta), math.sin(theta)
    nx, ny = -uy, ux
    cx, cy = x * CELL_CM, y * CELL_CM
    pts = []
    for a0, b0, a1, b1 in ((HL_CM, -HW_CM, HL_CM, HW_CM), (HL_CM, HW_CM, -HL_CM, HW_CM),
                           (-HL_CM, HW_CM, -HL_CM, -HW_CM), (-HL_CM, -HW_CM, HL_CM, -HW_CM)):
        n = max(1, int(math.hypot(a1 - a0, b1 - b0) / step_cm))
        for k in range(n):
            a, b = a0 + (a1 - a0) * k / n, b0 + (b1 - b0) * k / n
            pts.append((cx + ux * a + nx * b, cy + uy * a + ny * b))
    return pts


def _dist_to_outline(px, py, pose):
    x, y, theta = pose
    dx, dy = px - x * CELL_CM, py - y * CELL_CM
    ux, uy = math.cos(theta), math.sin(theta)
    a, b = dx * ux + dy * uy, -dx * uy + dy * ux
    return math.hypot(max(abs(a) - HL_CM, 0.0), max(abs(b) - HW_CM, 0.0))


def outside_cm(poses_before, poses_after) -> float:
    """Truth for criterion 2: the farthest any point of the outline at any
    pose in `poses_after` lies from the union of the outlines at
    `poses_before` (every pose the body truly occupied before)."""
    worst = 0.0
    before = poses_before[::2] + poses_before[-1:]
    for pose in poses_after:
        for px, py in _outline_points(*pose):
            d = min(_dist_to_outline(px, py, p) for p in before)
            worst = max(worst, d)
    return worst


class _Truth:
    """Wraps `robot.advance()` to log the true pose and the true gap every
    period, whoever drives (the test's own loop, a verb, a line-up)."""

    def __init__(self, robot, world):
        self.robot, self.world = robot, world
        self.poses, self.min_gap = [(world.x, world.y, world.theta)], math.inf
        real = robot.advance

        def advance(dt):
            real(dt)
            self.poses.append((world.x, world.y, world.theta))
            self.min_gap = min(self.min_gap, fs.truth(world, +1)[1])
        robot.advance = advance


def run_corner(start: dict, line_up: bool) -> dict:
    world = GridWorld(list(LAYOUT), {}, x=start["x"], y=start["y"],
                      theta=math.radians(start["yaw0_deg"]))
    robot = MockRobot(world, render=False)
    safety = SafetyController(robot, 20.0, self_box_cm=ROVER_BOX)
    truth = _Truth(robot, world)
    w = fs.SPEED_M_S / WHEEL_RADIUS_M
    x0, y0 = world.x, world.y
    # In, through the wheel loop's vet, until forward is refused.
    for _ in range(int(12.0 / fs.PERIOD_S)):
        l, r, _ = safety.vet_wheel_velocity(w, w)
        robot.set_wheel_velocity(l, r)
        robot.advance(fs.PERIOD_S)
    robot.set_wheel_velocity(0.0, 0.0)
    in_cm = math.hypot(world.x - x0, world.y - y0) * CELL_CM
    # The turn inside the corner (the pivot guard may stop it short).
    wheels = robot.get_wheel_state()
    wp = 0.6 * wheels["track_width_m"] / 2 / WHEEL_RADIUS_M
    t0, sgn = world.theta, (1 if start["turn_deg"] > 0 else -1)
    for _ in range(400):
        if abs((world.theta - t0 + math.pi) % (2 * math.pi) - math.pi) >= math.radians(abs(start["turn_deg"])):
            break
        l, r, _ = safety.vet_wheel_velocity(-sgn * wp, sgn * wp)
        robot.set_wheel_velocity(l, r)
        robot.advance(fs.PERIOD_S)
    robot.set_wheel_velocity(0.0, 0.0)
    turned = math.degrees((world.theta - t0 + math.pi) % (2 * math.pi) - math.pi)
    mark = len(truth.poses)
    gap_before = truth.min_gap
    truth.min_gap = math.inf
    xr, yr, th_r = world.x, world.y, world.theta
    refused = None
    try:
        # Today's code (before 3.248) takes no `line_up`: passed only when asked.
        extra = {"line_up": True} if line_up else {}
        safety.check_and_execute("REVERSE", speed=50, duration=1.0, **extra)
    except SafetyViolation as e:
        refused = str(e)
    back = math.hypot(world.x - xr, world.y - yr) * CELL_CM
    return {"seed": start["seed"], "in_cm": in_cm, "turned_deg": turned, "back_cm": back,
            "line_up_deg": math.degrees((world.theta - th_r + math.pi) % (2 * math.pi) - math.pi),
            "min_gap_cm": min(gap_before, truth.min_gap),
            "escape_gap_cm": truth.min_gap if truth.min_gap != math.inf else None,
            "outside_cm": outside_cm(truth.poses[:mark], truth.poses[mark:]),
            "refused": refused}


def sweep(line_up: bool, n: int = N_STARTS, max_seeds: int = 200) -> tuple:
    """The first `n` seeded starts that drove in at least `IN_MIN_CM` (the
    drive-in does not depend on `line_up`, so both arms get the same
    starts), and how many seeds were skipped for driving in less."""
    runs, skipped = [], 0
    for s in range(max_seeds):
        if len(runs) == n:
            break
        r = run_corner(corner_start(s), line_up)
        if r["in_cm"] < IN_MIN_CM:
            skipped += 1
            continue
        runs.append(r)
    return runs, skipped


if __name__ == "__main__":       # pragma: no cover - printed by hand
    for lu in (False, True):
        print("line_up" if lu else "today")
        runs, skipped = sweep(lu)
        print("skipped (drove in under 40 cm):", skipped)
        for r in runs:
            print({k: (round(v, 1) if isinstance(v, float) else v) for k, v in r.items()
                   if k != "refused"}, (r["refused"] or "")[:70])
