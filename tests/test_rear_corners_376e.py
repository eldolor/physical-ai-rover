# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.376.E: a rear corner the lidar's mast hides touches a wall in a turn
(`docs/plans/ros-alignment/3.376-reverse-refused.md`, "Step E").

One contact on an open floor beside one wall, through the server's own vet,
with the mast cast as 3.218 recorded it; the same turn with no mast stops
short of the wall. Then the recorded sweep, its counts pinned, so a later fix
has to change them. Ground truth is `tests/footprint_sweep.py`'s.
"""

import importlib.util
import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "evaluations" / "reverse-refused-376"
PERIOD_S = 0.05
TRACK_M = 0.172


def _load(name, file):
    """An evaluation module under a name of its own (many folders ship a
    `sweep.py`)."""
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, EVAL / file)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


def _sweep():
    return _load("sweep_376", "sweep.py")


@pytest.fixture
def rear(monkeypatch):
    """`rear_corners.py`, which imports its neighbor as `sweep`: that name is
    lent for the test only, as its folder on the path is."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setitem(sys.modules, "sweep", _sweep())
    return _load("rear_corners_376", "rear_corners.py")


def _beside_a_wall(side):
    """The body along a wall, its center 15 cm from it: clear by 3.4 cm, and
    inside the 17.1 cm its corners need to turn. `side` 1: the wall is on the
    left."""
    from tests.drop_sweep import world_of
    layout = ["#" * 20] + ["#" + "." * 18 + "#" for _ in range(18)] + ["#" * 20]
    return world_of(layout, 1.5, 10.0, math.radians(-90.0 * side))


def _turn(world, mast, omega, seconds=1.5, each=None):
    """A turn in place through the wheel loop's two calls. The least true gap
    in cm, and the degrees turned."""
    from robot.safety import SafetyController
    from sim.mock_robot import WHEEL_RADIUS_M
    from tests.footprint_sweep import truth
    from tests.tight_home_sweep import rover_mock_class
    cls = _sweep().shadowed_rover_class(mast) if mast else rover_mock_class()
    robot = cls(world, render=False, exact_verbs=True)
    safety = SafetyController(robot, 20.0)
    wheel = omega * TRACK_M / 2.0 / WHEEL_RADIUS_M
    least, turned = truth(world)[1], 0.0
    for _ in range(int(seconds / PERIOD_S)):
        if each is not None:
            each(robot, least)
        left, right, _ = safety.vet_wheel_velocity(-wheel, wheel)
        robot.set_wheel_velocity(left, right)
        th = world.theta
        robot.advance(PERIOD_S)
        turned += math.degrees(abs((world.theta - th + math.pi) % (2 * math.pi) - math.pi))
        least = min(least, truth(world)[1])
    return least, turned


@pytest.mark.parametrize("side", (1, -1))
def test_today_a_hidden_rear_corner_touches_the_wall(side):
    # A fix has to change this one: the gap must then stay at 1.0 cm or more.
    # Turning away from a wall beside it swings the rear corner into it.
    least, _ = _turn(_beside_a_wall(side), "full", -1.0 * side)
    assert least == 0.0


def test_only_the_bins_every_scan_hit_are_enough_to_hide_it():
    # On the right the recorded mast starts at 137 degrees, not 134, and the
    # guard sees the wall just in time to stop at 0.28 cm. On the left it
    # touches. Both are under the guard's own 1.0 cm bar.
    left, _ = _turn(_beside_a_wall(1), "recorded", -1.0)
    right, _ = _turn(_beside_a_wall(-1), "recorded", 1.0)
    assert left == 0.0
    assert 0.0 < right < 1.0


@pytest.mark.parametrize("side", (1, -1))
def test_the_same_turn_stops_short_when_no_mast_hides_the_corner(side):
    least, turned = _turn(_beside_a_wall(side), None, -1.0 * side)
    assert least >= 1.0
    assert turned >= 5.0


def test_the_mast_is_the_recorded_one():
    full, recorded = _sweep().mast_bins("full"), _sweep().mast_bins("recorded")
    arc = {b for b in range(-180, 180) if abs(b) >= 134}
    assert set(full) == arc
    assert set(recorded) < arc
    # Every bearing a rear corner (145.3 degrees) came to touch at is a bin
    # all 40 recorded scans hit, both sides.
    assert all(s * b in recorded for b in range(139, 149) for s in (1, -1))


def test_the_outline_is_the_rovers(rear):
    import tests.footprint_sweep as fs
    from robot.body import load_body
    body = load_body("rover")
    assert (rear.HL, rear.HW) == (body.footprint.length_m * 50, body.footprint.width_m * 50)
    assert rear.HL == pytest.approx(fs.HALF_LENGTH * 30) and rear.HW == pytest.approx(fs.HALF_WIDTH * 30)
    assert rear.LIDAR_X == pytest.approx(body.lidar.x_m * 100)


@pytest.mark.parametrize("side", (1, -1))
def test_a_remembered_return_would_have_stopped_it(rear, side):
    # Rule M as the recount asks it: before the touch, on returns this same
    # turn saw. The memory's frames and signs, checked on both sides.
    world = _beside_a_wall(side)
    memory, said = rear.Memory(), []
    t = {"now": 0.0}

    def each(robot, least):
        g = robot.world
        memory.move((g.x * 30.0, -g.y * 30.0, -g.theta))
        memory.scan(robot.get_scan(max_range_m=0.6), 60.0, t["now"])
        t["now"] += PERIOD_S
        said.append((least, memory.blocks(-1.0 * side, t["now"])["M_10s"],
                     memory.blocks(1.0 * side, t["now"])["M_10s"]))
    least, _ = _turn(world, "full", -1.0 * side, each=each)
    assert least == 0.0
    gap, _, turning_back = next(row for row in said if row[1])
    assert gap >= 1.0, gap              # it speaks with the true gap still open
    assert not said[0][1]               # and lets the turn begin
    assert not turning_back             # the turn that opens the gap goes on


@pytest.mark.parametrize("center_cm, whole, smaller", ((15.0, True, True), (16.4, True, False),
                                                       (17.3, False, False)))
def test_how_deep_a_corner_goes_is_judged_on_the_corners_radius(rear, center_cm, whole, smaller):
    # Part 1's outline test, checked against arithmetic. The corners turn at
    # 17.13 cm from the center; with the outline 1 cm smaller on every side,
    # at 15.72 cm. A wall between the two is touched by the first only.
    world = _beside_a_wall(1)
    pose = (1.0 + center_cm / 30.0, 10.0, world.theta)
    for way in (1.0, -1.0):
        turn = way * math.radians(90)
        assert rear.sweep_touches(world, pose, turn) is whole
        assert rear.sweep_touches(world, pose, turn, rear.smaller_by(1.0)) is smaller


def test_the_cads_corners_are_nearer_than_the_rectangles(rear):
    # Read off the committed meshes again, so the numbers cannot drift.
    import struct

    import numpy as np
    meshes = ROOT / "evaluations" / "rover-cad-sim" / "meshes"

    def points(name):
        raw = (meshes / name).read_bytes()
        n = struct.unpack("<I", raw[80:84])[0]
        rows = np.frombuffer(raw[84:84 + 50 * n],
                             dtype=np.dtype([("n", "<3f4"), ("v", "<9f4"), ("a", "<u2")]))
        return rows["v"].reshape(-1, 3) * 100.0

    outline = np.array(rear.CAD_OUTLINE_CM)
    assert np.hypot(*outline.T).max() == pytest.approx(16.59, abs=0.01)
    assert math.hypot(rear.HL, rear.HW) == pytest.approx(17.13, abs=0.01)
    shell = np.ptp(points("base_link.stl"), axis=0)
    # The widest and longest of the shell; the wheels reach a little further back.
    assert sorted(shell)[1:] == pytest.approx([23.04, 24.52], abs=0.05)
    assert np.ptp(outline[:, 1]) == pytest.approx(23.04, abs=0.05)
    assert np.ptp(outline[:, 0]) == pytest.approx(25.1, abs=0.05)


def test_the_clock_switch_puts_the_real_clock_back():
    import time

    import robot.safety as rs
    with _sweep().sim_time_in_safety(lambda: 7.0):
        assert rs.time.monotonic() == 7.0 and rs.SafetyController.legs_clock() == 7.0
    assert rs.time is time


def test_part_1_as_recorded():
    # The simulator, 2026-12-22, 40 explore finds on complex_house per arm.
    # Test 4 fired: the step stopped there. The numbers as recorded.
    rec = json.loads((EVAL / "rear-376e.json").read_text())["part_1"]
    n = {a: (v["starts_of_contact"], v["runs_with_a_contact"]) for a, v in rec["arms"].items()}
    assert n == {"today": (50, 15), "recorded": (30, 13), "nomast": (0, 0), "wall": (52, 16)}
    assert all(v["runs"] == 40 and v["capped"] == 0 and v["track_drops"] == 0
               for v in rec["arms"].values())
    fired = {k: rec[k] for k in ("1_shadow_too_wide", "2_not_the_mast", "3_the_clock",
                                 "4_outline", "6_nav2_stand_in")}
    assert fired == {"1_shadow_too_wide": False, "2_not_the_mast": False, "3_the_clock": False,
                     "4_outline": True, "6_nav2_stand_in": False}
    assert rec["5_not_vetted"] == 0 and rec["1_starts_in_a_bin_some_recorded_scan_missed"] == 0
    assert rec["6_starts_by_the_brains_verbs"] == 28
    assert rec["4_control_touch_with_the_outline_as_it_is"] == 50
    assert rec["4_touch_with_the_outline_1cm_smaller"] == 15
    left = rec["4_added_afterwards_starts_and_runs_left"]
    assert left["today"]["cad_plan_view"] == [30, 12]
    assert left["recorded"]["cad_plan_view"] == [19, 10]
    rows = ("0.5", "1.0", "1.5", "2.0")
    assert [left["today"]["smaller_on_every_side_by_cm"][k] for k in rows] == [
        [28, 12], [15, 9], [8, 5], [0, 0]]
    assert [left["recorded"]["smaller_on_every_side_by_cm"][k] for k in rows] == [
        [15, 10], [4, 4], [1, 1], [0, 0]]
    assert rec["4_touch_with_the_pivot_2cm_ahead_behind"] == [50, 45]


def test_an_arc_with_its_forward_part_refused_is_still_an_arc(rear):
    # One recorded start was swept 2.9 degrees where about 29 were left.
    from types import SimpleNamespace
    obs = rear.Observer()
    for err_deg, mover, left in ((29.0, "follow arc", 29.0), (-29.0, "follow arc", 29.0),
                                 (50.0, "follow in place", 20.0)):
        obs.nav = SimpleNamespace(phase="follow", err=math.radians(err_deg))
        assert obs._mover() == mover
        assert obs._asked_left(mover) == pytest.approx(left)


def test_todays_count_on_one_start_of_the_sweep(rear, monkeypatch):
    # Start 24's first 60 s: one start of contact, 64 steps long, with the mast
    # cast, none without it. A fix must bring it to 0, and change this.
    # Until 3.428 this was start 19, with three; the search no longer goes
    # where it touched. Of the 40 starts' first 60 s, 6, 24 and 31 touch now
    # (evaluations/goal-clearance-3428/mast-40-starts.jsonl), all in nav2's stand-in's
    # turns: no start touches in a brain's verb there, as start 19's three did.
    # The observer rides along, so its bookkeeping is checked too.
    import logging
    sweep = _sweep()
    monkeypatch.setattr(sweep, "LIMIT_S", 60.0)
    start = sweep.starts(40)[24]
    logging.disable(logging.WARNING)
    try:
        cast = rear.run_case((24, start, "today"))
        bare = sweep.run_one((24, start, {"clock": "sim"}))
    finally:
        logging.disable(logging.NOTSET)
    assert (cast["contact_starts"], cast["contact_steps"]) == (1, 64)
    assert (bare["contact_starts"], bare["contact_steps"]) == (0, 0)
    seen = cast["starts"]
    assert [s["mover"] for s in seen] == ["spin"]
    assert all(s["vetted"] and s["turning"] and s["touches_itself"] for s in seen)
    assert [s["whole_turn_deg"] for s in seen] == [90.0]
    assert [s["granted"] for s in seen] == [0.641]
    assert [s["touches_1cm_smaller"] for s in seen] == [True]
