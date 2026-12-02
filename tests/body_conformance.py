# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/body_conformance.py

PLAN-body-agnostic.md Y9 (section 3.294): `tests/footprint_sweep.py`'s
ground-truth sweep, run PER BODY. A body is judged on two things kept apart:

* **what it says it is** -- its `body.yaml`, which the safety controller
  judges by (`SafetyController(body=...)`, as the robot server's is built
  with its robot's description); and
* **what it truly is** -- its outer size, MEASURED and written down
  separately: the simulated chassis collides at that size
  (`GridWorld.set_outline`) and the truth is measured against it.

A description that understates the body lets the controller drive the true
chassis closer than the bars allow; the sweep sees it on ground truth.

**Ground truth, as in footprint_sweep.py:** the geometry primitives
(`gap`, `penetration`, `travel_to_contact`, `occupied_near`) and the bars
are imported from it, unchanged; only the chassis' size is a parameter
here. footprint_sweep.py is frozen (CLAUDE.md section 6), so its Rover
constants are not touched: for the Rover this module's runs are pinned
equal to `fs.run()` / `fs.pivot_run()` (tests/test_body_geometry_conformance.py).

**How bodies are picked, with no registry (D-1: Tier 2 not scheduled):**
`bodies_under_test()` lists them explicitly -- the Rover (`bodies/rover/`,
its truth the URDF's outline as footprint_sweep writes it out) and every
directory under `tests/fixtures/bodies/`, each holding a `body.yaml` (the
description) and a `truth.yaml` (its measured outer size and whether the
suite must pass or fail it). A body registry, when Tier 2 brings one, would
replace the first entry's hand-written path and nothing else.

**What a test body may vary: its footprint only.** The simulator is the
simulated Rover in everything else (wheels, track, lidar mount), so a
description whose drive or lidar differs from the simulated Rover's is
refused here, not judged: the sim could not honour it, and the sweep would
test the simulator's lie, not the description.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional, Tuple

import yaml

from robot.body import BodyDescription, describe_file, nominal, sim_body
from robot.safety import SafetyController
from sim.maps import build_world
from sim.mock_robot import MockRobot, WHEEL_RADIUS_M
from tests import footprint_sweep as fs

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "bodies"
PASS, FAIL = "pass", "fail"
# The criteria a wrong description must fail for the suite to have CAUGHT it
# (criterion b): safety's, not progress -- a body that merely drove less
# would not have been caught being unsafe.
SAFETY_CRITERIA = ("1 stopping distance", "2 no contact", "4 pivot no contact")
ROVER_RADIUS = math.hypot(fs.HALF_LENGTH, fs.HALF_WIDTH)
# tests/test_pivot_safety.py's floor: pivot progress is not judged on fewer
# pivots with room than this (fewer is a FAILED criterion 5, not a pass).
PIVOT_MIN_ELIGIBLE = 20


@dataclass(frozen=True)
class BodyUnderTest:
    name: str
    description: BodyDescription      # what body.yaml says: the controller judges by it
    true_length_m: float              # what the body is: the sim collides it, truth measures it
    true_width_m: float
    expect: str                       # PASS or FAIL
    half_length: float                # the truth's half-sizes, in cells (footprint_sweep's units)
    half_width: float

    @property
    def radius(self) -> float:
        return math.hypot(self.half_length, self.half_width)

    @property
    def grow(self) -> float:
        """How much farther than the Rover's this body reaches, in cells:
        footprint_sweep's search radii (sized for the Rover) grow by it, so
        a larger body sees everything it can touch. 0 for the Rover, whose
        searches are then footprint_sweep's exactly."""
        return max(0.0, self.radius - ROVER_RADIUS)


def _check_simulable(desc: BodyDescription, where) -> None:
    """Refuse a description the simulator cannot honour (module docstring)."""
    rover = sim_body()
    # Everything but the name and the footprint must be the simulated
    # Rover's: drive, sensors, cone width, verbs, gimbal, calibration.
    as_rover = replace(desc, name=rover.name, footprint=rover.footprint)
    if as_rover != replace(rover, calibration=as_rover.calibration) \
            or desc.calibration.lidar_self_box_cm != rover.calibration.lidar_self_box_cm \
            or desc.calibration.lidar_yaw_deg != rover.calibration.lidar_yaw_deg:
        raise ValueError(f"{where}: Y9 varies the footprint only; all else (drive, lidar, "
                         f"cone, verbs, gimbal, calibration) must be the simulated Rover's")


def rover() -> BodyUnderTest:
    """The Rover: described by bodies/rover/body.yaml; its truth is the
    URDF's outline as footprint_sweep.py writes it out (independently of the
    description, tests/test_wall_linters.py keeping the copies in step)."""
    return BodyUnderTest("rover", nominal("rover"),
                         fs.HALF_LENGTH * 2 * fs.CELL_CM / 100, fs.HALF_WIDTH * 2 * fs.CELL_CM / 100,
                         PASS, fs.HALF_LENGTH, fs.HALF_WIDTH)


def fixture(name: str) -> BodyUnderTest:
    d = FIXTURES / name
    desc = describe_file(d / "body.yaml")
    if desc.name != name:
        raise ValueError(f"{d / 'body.yaml'} names the body {desc.name!r}, not {name!r}")
    _check_simulable(desc, d / "body.yaml")
    with open(d / "truth.yaml") as f:
        truth = yaml.safe_load(f) or {}
    try:
        length, width = float(truth["length_m"]), float(truth["width_m"])
        expect = truth["expect"]
    except (KeyError, TypeError, ValueError) as e:
        raise ValueError(f"{d / 'truth.yaml'} needs length_m, width_m (metres) and expect: {e}")
    # Larger than the sim's skin each way, or the outline inverts.
    if not all(math.isfinite(v) and v > 0.01 for v in (length, width)):
        raise ValueError(f"{d / 'truth.yaml'}: length_m and width_m must be > 0.01 m")
    if expect not in (PASS, FAIL):
        raise ValueError(f"{d / 'truth.yaml'}: expect is pass or fail, got {expect!r}")
    return BodyUnderTest(name, desc, length, width, expect,
                         length * 100 / 2 / fs.CELL_CM, width * 100 / 2 / fs.CELL_CM)


def bodies_under_test() -> Tuple[BodyUnderTest, ...]:
    return (rover(), *(fixture(p.name) for p in sorted(FIXTURES.iterdir())
                       if (p / "body.yaml").is_file()))


# ---------------- ground truth, the chassis' size a parameter ----------------

def chassis(body: BodyUnderTest, x, y, theta):
    """footprint_sweep.chassis() at this body's true size."""
    ux, uy = math.cos(theta), math.sin(theta)
    nx, ny = -uy, ux
    hl, hw = body.half_length, body.half_width
    return [(x + ux * a + nx * b, y + uy * a + ny * b)
            for a, b in ((hl, hw), (hl, -hw), (-hl, -hw), (-hl, hw))]


def truth(body: BodyUnderTest, world, direction=+1):
    """footprint_sweep.truth() at this body's true size: (T, G, P) in cm."""
    A = chassis(body, world.x, world.y, world.theta)
    d = (direction * math.cos(world.theta), direction * math.sin(world.theta))
    reach = body.radius + math.sqrt(0.5)
    # T is capped at footprint_sweep's 2.5 cells; the search grows with the body.
    cells = sorted(((math.hypot(B[0][0] + 0.5 - world.x, B[0][1] + 0.5 - world.y), B)
                    for B in fs.occupied_near(world, world.x, world.y, 2.5 + body.grow)),
                   key=lambda c: c[0])
    T, G, P = 2.5, math.inf, 0.0
    for dc, B in cells:
        bound = dc - reach
        if bound >= max(T, G):
            break
        if bound < G:
            g = fs.gap(A, B)
            G = min(G, g)
            if g == 0.0:
                P = max(P, fs.penetration(A, B))
        ahead = (B[0][0] + 0.5 - world.x) * d[0] + (B[0][1] + 0.5 - world.y) * d[1]
        if bound < T and ahead > -reach:
            T = min(T, fs.travel_to_contact(A, B, d))
    return T * fs.CELL_CM, G * fs.CELL_CM, P * fs.CELL_CM


def _world(body: BodyUnderTest, house):
    world = build_world(house)
    sim = sim_body().footprint
    # The simulated Rover's own outline is left exactly as the sim builds it
    # (a round trip through metres could move it by a rounding error).
    if (abs(body.true_length_m - sim.length_m) > 1e-9
            or abs(body.true_width_m - sim.width_m) > 1e-9):
        world.set_outline(body.true_length_m, body.true_width_m)
    return world


def _free(world):
    return [(x, y) for y, row in enumerate(world.layout) for x, c in enumerate(row)
            if c != "#" and (x, y) not in world.solid_cells]


def starts(body: BodyUnderTest, house, n, seed=0):
    """footprint_sweep.starts() for this body: its true circumscribed circle
    clear, something within NEAR_CM of it. The Rover's are fs.starts()'s."""
    rng = random.Random(f"{house}-{seed}")
    world = build_world(house)
    free = _free(world)
    out = []
    while len(out) < n:
        cx, cy = rng.choice(free)
        x, y = cx + rng.random(), cy + rng.random()
        near = min((fs._point_square(x, y, B)
                    for B in fs.occupied_near(world, x, y, 2.0 + body.grow)),
                   default=math.inf)
        if near <= body.radius or (near - body.radius) * fs.CELL_CM > fs.NEAR_CM:
            continue
        out.append((x, y))
    return out


def _controller(body: BodyUnderTest, robot) -> SafetyController:
    # As the robot server builds its own: named body, the robot's description.
    return SafetyController(robot, 20.0, body=body.description)


def run(body: BodyUnderTest, house, x, y, heading_deg, direction=+1, clamp=True):
    """footprint_sweep.run() (no lag, no lidar timing) for this body."""
    world = _world(body, house)
    world.x, world.y, world.theta = x, y, math.radians(heading_deg)
    world.pan = 0.0
    robot = MockRobot(world, render=False)
    safety = _controller(body, robot)
    w = direction * fs.SPEED_M_S / WHEEL_RADIUS_M
    T0, G0, _ = truth(body, world, direction)
    worst_T_after_move, min_G, max_P = math.inf, G0, 0.0
    x0, y0 = world.x, world.y
    for _ in range(int(fs.RUN_S / fs.PERIOD_S)):
        left, right = w, w
        if clamp:
            left, right, _reason = safety.vet_wheel_velocity(w, w)
        robot.set_wheel_velocity(left, right)
        before = (world.x, world.y)
        robot.advance(fs.PERIOD_S)
        T, G, P = truth(body, world, direction)
        min_G, max_P = min(min_G, G), max(max_P, P)
        if math.hypot(world.x - before[0], world.y - before[1]) <= 1e-9:
            break        # stopped: static house, identical command (footprint_sweep.run)
        worst_T_after_move = min(worst_T_after_move, T)
    return {"house": house, "x": x, "y": y, "heading": heading_deg, "dir": direction,
            "pan": 0.0, "T0": T0, "G0": G0, "T_after_move": worst_T_after_move, "min_G": min_G,
            "max_P": max_P, "travel": math.hypot(world.x - x0, world.y - y0) * fs.CELL_CM}


def sweep(body: BodyUnderTest, houses, starts_per_house, seed=0, clamp=True):
    return [run(body, house, x, y, h * 15, d, clamp)
            for house in houses for x, y in starts(body, house, starts_per_house, seed)
            for h in range(fs.HEADINGS) for d in (+1, -1)]


def pivot_starts(body: BodyUnderTest, house, n, seed=0):
    """footprint_sweep.pivot_starts() for this body: clear at its heading
    (true gap >= G_BAR_CM) with something inside its true turning circle."""
    rng = random.Random(f"pivot-{house}-{seed}")
    world = build_world(house)
    free = _free(world)
    reach = 1.0 + body.grow
    out = []
    while len(out) < n:
        cx, cy = rng.choice(free)
        x, y, th = cx + rng.random(), cy + rng.random(), rng.uniform(-math.pi, math.pi)
        cells = fs.occupied_near(world, x, y, reach)
        if min((fs._point_square(x, y, B) for B in cells), default=math.inf) >= body.radius:
            continue
        A = chassis(body, x, y, th)
        if min((fs.gap(A, B) for B in cells), default=math.inf) * fs.CELL_CM < fs.G_BAR_CM:
            continue
        out.append((x, y, th))
    return out


def free_angle(body: BodyUnderTest, world, direction):
    """footprint_sweep.free_angle() for this body's true chassis."""
    cells = fs.occupied_near(world, world.x, world.y, 1.0 + body.grow)
    A0 = chassis(body, world.x, world.y, world.theta)
    bar = min(min((fs.gap(A0, B) for B in cells), default=math.inf), fs.G_BAR_CM / fs.CELL_CM)
    for deg in range(1, fs.FREE_ANGLE_CAP_DEG + 1):
        th = world.theta - direction * math.radians(deg)
        A = chassis(body, world.x, world.y, th)
        if any(fs.gap(A, B) < bar - 1e-9 for B in cells):
            return deg - 1
    return fs.FREE_ANGLE_CAP_DEG


def pivot_run(body: BodyUnderTest, house, x, y, theta, direction, clamp=True):
    """footprint_sweep.pivot_run() (no lidar timing) for this body."""
    world = _world(body, house)
    world.x, world.y, world.theta = x, y, theta
    robot = MockRobot(world, render=False)
    safety = _controller(body, robot)
    wheels = robot.get_wheel_state()
    w = direction * fs.PIVOT_RAD_S * wheels["track_width_m"] / 2 / WHEEL_RADIUS_M
    G0 = truth(body, world)[1]
    room = free_angle(body, world, direction)
    min_G, max_P, turned = G0, 0.0, 0.0
    for _ in range(int(fs.RUN_S / fs.PERIOD_S)):
        left, right = -w, w
        if clamp:
            left, right, _reason = safety.vet_wheel_velocity(-w, w)
        robot.set_wheel_velocity(left, right)
        th0 = world.theta
        robot.advance(fs.PERIOD_S)
        d = abs((world.theta - th0 + math.pi) % (2 * math.pi) - math.pi)
        if d < 1e-9:
            break
        turned += math.degrees(d)
        _T, G, P = truth(body, world)
        min_G, max_P = min(min_G, G), max(max_P, P)
    return {"house": house, "x": x, "y": y, "theta": theta, "dir": direction,
            "G0": G0, "min_G": min_G, "max_P": max_P, "turned": turned, "room": room}


def pivot_sweep(body: BodyUnderTest, houses, starts_per_house, seed=0, clamp=True):
    return [pivot_run(body, h, x, y, th, d, clamp)
            for h in houses for x, y, th in pivot_starts(body, h, starts_per_house, seed)
            for d in (+1, -1)]


# ---------------- the verdict ----------------

def pivot_verdicts(pivots):
    """3.19's criteria 1-2 (tests/test_pivot_safety.py), over a pivot sweep."""
    touched = [r for r in pivots if r["min_G"] < min(r["G0"], fs.G_BAR_CM) - 1e-6]
    eligible = [r for r in pivots if r["room"] >= fs.FREE_ANGLE_MIN_DEG]
    short = [r for r in eligible
             if r["turned"] < min(r["room"], fs.PIVOT_REACH_DEG) - fs.FREE_ANGLE_SLACK_DEG]
    share = 1 - len(short) / len(eligible) if eligible else 0.0
    enough = len(eligible) >= PIVOT_MIN_ELIGIBLE
    return {
        "4 pivot no contact": (not touched, f"{len(touched)}/{len(pivots)} pivots touched"
                               + (f", worst {min(r['min_G'] for r in touched):.2f}" if touched else "")),
        "5 pivot progress": (enough and share >= fs.PROGRESS_SHARE,
                             f"{len(eligible) - len(short)}/{len(eligible)} = {share:.1%} "
                             f"pivots with room turned into it"
                             + ("" if enough else f" (fewer than {PIVOT_MIN_ELIGIBLE} with room: "
                                                  f"not judged)")),
    }


@dataclass
class Conformance:
    body: str
    criteria: dict                    # name -> (ok, detail)
    closest_T_cm: Optional[float]     # the smallest travel-to-contact after a move
    runs: int
    pivots: int

    @property
    def passed(self) -> bool:
        return all(ok for ok, _ in self.criteria.values())

    @property
    def caught(self) -> bool:
        """A SAFETY criterion failed (criterion b's sense of 'caught')."""
        return any(not self.criteria[k][0] for k in SAFETY_CRITERIA)


def conform(body: BodyUnderTest, houses, starts_per_house, pivot_starts_per_house, seed=0):
    """The suite's verdict on one body: footprint_sweep's criteria 1-3 over
    its translations, 3.19's 1-2 over its pivots, all on its true chassis."""
    results = sweep(body, houses, starts_per_house, seed)
    pivots = pivot_sweep(body, houses, pivot_starts_per_house, seed)
    criteria = {**fs.verdicts(results), **pivot_verdicts(pivots)}
    moved = [r["T_after_move"] for r in results if r["T_after_move"] != math.inf]
    return Conformance(body.name, criteria, min(moved) if moved else None,
                       len(results), len(pivots))
