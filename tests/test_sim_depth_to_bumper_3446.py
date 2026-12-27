# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""PLAN-ros-alignment.md 3.446: the grid house's two distances, the level
depth row and the scalar, measured to the front bumper.

Truth here is a slab test of each ray against each occupied square. It shares
no ray cast with the code under test. The three promises are the ones in
`MockRobot.get_depth_grid()`'s docstring.
"""
import dataclasses
import math
import random

import pytest

from robot.body import nominal
from sim import renderer
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.sensors import DistanceSensorModel
from tests import footprint_sweep as fs

HOUSES = ("starter_house", "scaled_house", "home_first_floor", "complex_house")
CELL, REACH = 30.0, 14.0
PANS = (0, 10, -30, 45, -90, 90)


def _squares(w):
    own, solid = (math.floor(w.x), math.floor(w.y)), w.camera_level_cells
    near = [(cx, cy) for cy in range(own[1] - 15, own[1] + 16) for cx in range(own[0] - 15, own[0] + 16)]
    return [c for c in near if renderer._cell_at(w.layout, *c) == "#" or (c in solid and c != own)]


def _ray(squares, x, y, angle):
    """Cells to the first square along the ray; REACH where there is none."""
    best, d = REACH, (math.cos(angle), math.sin(angle))
    for cell in squares:
        lo, hi = 0.0, best
        for p, v, c in zip((x, y), d, cell):
            if abs(v) < 1e-12:
                if not c <= p <= c + 1:
                    lo = math.inf
                continue
            a, b = sorted(((c - p) / v, (c + 1 - p) / v))
            lo, hi = max(lo, a), min(hi, b)
        if lo <= hi:
            best = lo
    return best


def _errors(half_cm, make):
    """(kind, pan, reading less truth) over seeded poses, half of them off
    the 15 degree grid, camera swung by each of PANS."""
    out = []
    for house in HOUSES:
        w = build_world(house)
        for k, (x, y) in enumerate(fs.starts(house, 4, seed=1)):
            w.x, w.y = x, y
            robot, squares = make(w), _squares(w)
            for j in range(12):
                w.theta = math.radians(30 * j + (11.3 if k % 2 else 0.0))
                for pan in PANS:
                    w.pan = pan / 90.0
                    for i, z in enumerate(robot.get_depth_grid()["zones"]):
                        rel = -26.25 + 7.5 * i
                        d = _ray(squares, x, y, w.view_angle() + math.radians(rel))
                        if d >= REACH:
                            continue
                        along = rel + pan if abs(rel + pan) <= 30 else rel
                        room = max(0.0, d * CELL * math.cos(math.radians(along)) - half_cm)
                        said = math.inf if z["distance_cm"] is None else z["distance_cm"]
                        out.append(("row", pan, said - room))
                    d = _ray(squares, x, y, w.view_angle())
                    if d < REACH:
                        room = min(300.0, max(0.0, d * CELL - half_cm))
                        out.append(("scalar", pan, robot.get_distance() - room))
    return out


@pytest.fixture(scope="module")
def rover_errors():
    return _errors(12.65, lambda w: MockRobot(w, render=False))


def test_promise_1_no_reading_is_above_the_room_to_the_bumper(rover_errors):
    """Faults b and c, and a's projection: the march back in the row reads
    up to several metres far, `round()` back in the scalar up to 30 cm."""
    for kind in ("row", "scalar"):
        e = [r for r in rover_errors if r[0] == kind]
        assert len(e) > 1000
        assert max(e, key=lambda r: r[2])[2] <= 0.05, max(e, key=lambda r: r[2])


def test_the_row_starts_at_the_bumper_and_not_at_half_a_cell(rover_errors):
    """Fault a: it read up to 3.85 cm near. A peek counts too: a zone far off
    the nose is projected on the camera's axis, not to nothing on the nose's."""
    assert min(e for kind, _, e in rover_errors if kind == "row") >= -0.15
    assert min(e for kind, _, e in rover_errors if kind == "scalar") >= -32.5


def test_a_longer_body_moves_both_readings():
    """The bumper is the described body's, not a constant."""
    long = _with_length(0.40)
    e = _errors(20.0, lambda w: long(w, render=False))
    assert max(r[2] for r in e) <= 0.05
    assert min(r[2] for r in e if r[0] == "row") >= -0.15


def _with_length(length_m):
    body = nominal()
    other = dataclasses.replace(body, footprint=dataclasses.replace(body.footprint, length_m=length_m))
    return type("Other", (MockRobot,), {"describe": lambda self: other})


def test_the_scalar_starts_at_the_half_cell_or_the_bumper_whichever_is_further():
    """And in the sensor model's own cells, when they are not 30 cm."""
    w = build_world("scaled_house")
    w.x, w.y, w.theta = 2.45, 4.5, math.pi       # the wall is 1.45 cells ahead
    assert _with_length(0.10)(w, render=False).get_distance() == 0.0     # not 1.45 - 0.17
    small = MockRobot(w, render=False, sensor=DistanceSensorModel(cell_cm=20.0))
    w.x = 2.55                                   # 1.55 less 12.65 / 20: under one cell
    assert small.get_distance() == 2.0           # the model's floor
    w.x = 2.65
    assert small.get_distance() == 20.0


def test_promises_2_and_3_on_one_wall_ahead():
    """Every zone on the wall reads the same room, and the scalar is at most
    that and within a cell and 2.35 cm of it."""
    w = build_world("scaled_house")
    # The living room's west wall, seen facing west from every distance to it.
    robot, seen = MockRobot(w, render=False), 0
    for k in range(60):
        w.x, w.y, w.theta = 1.6 + 0.05 * k, 4.5, math.pi
        zones = [z["distance_cm"] for z in robot.get_depth_grid()["zones"]]
        room = (w.x - 1.0) * CELL - 12.65
        ahead = zones[2:6]                       # the path zones: this wall at every x here
        assert max(ahead) - min(ahead) <= 0.1 + 1e-9
        assert -0.11 <= ahead[0] - room <= 0.0 + 1e-6
        scalar = robot.get_distance()
        assert scalar % 30 == 0 and ahead[0] - 32.4 <= scalar <= ahead[0] + 1e-9
        seen += scalar >= 30
    assert seen > 20


def test_a_disc_mover_dead_ahead(monkeypatch):
    """No ray points dead ahead, so the row may pass 0.8 cm of a round thing's
    front between two rays (bar 3). The scalar's ray is on the axis."""
    w = build_world("scaled_house")
    w.x, w.y, w.theta = 6.5, 4.5, 0.0
    level = type(w).camera_level_cells.fget
    robot = MockRobot(w, render=False)
    for room in range(2, 60, 3):
        disc = (w.x + (room + 12.65 + 15.0) / CELL, w.y, 0.5)
        monkeypatch.setattr(type(w), "camera_level_cells",
                            property(lambda s: renderer.SolidWithDiscs(level(s), (disc,))))
        zones = [z["distance_cm"] for z in robot.get_depth_grid()["zones"][2:6]]
        assert min(z for z in zones if z is not None) <= room + 1.0
        assert robot.get_distance() <= room


def test_a_noisy_run_draws_what_it_drew():
    """One dropout and one noise draw a zone, one of each for the scalar, in
    zone order: a seeded noisy run drops the readings it dropped before."""
    w = build_world("scaled_house")
    rng, twin = random.Random(3446), random.Random(3446)
    robot = MockRobot(w, render=False, sensor=DistanceSensorModel(
        noise_stddev_cm=3.0, dropout_rate=0.3, rng=rng))
    for _ in range(20):
        dropped = []
        for _zone in range(8):
            dropped.append(twin.random() < 0.3)
            if not dropped[-1]:
                twin.gauss(0.0, 3.0)
        assert [z["status"] == "unusable" for z in robot.get_depth_grid()["zones"]] == dropped
        gone = twin.random() < 0.3
        if not gone:
            twin.gauss(0.0, 3.0)
        assert (robot.get_distance() == 0.0) == gone
    assert rng.getstate() == twin.getstate()
