# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.159 B (`docs/plans/ros-alignment/3.159-drop-detection.md`): no fall at
a stair. The depth camera's `drop` block, folded into a floor memory
(`robot/drop_guard.py`), is a wall at the end of seen floor, in series
with the cone, the corridor and the floor band; unseen floor is never
clear. Judged on ground truth (`tests/drop_sweep.py`)."""

import math

import pytest

from robot import drop_guard
from robot.interface import ZONE_UNUSABLE
from robot.safety import SafetyController
from sim.maps import build_world
from sim.mock_robot import WHEEL_RADIUS_M, MockRobot
from tests.drop_sweep import drive, drop_truth, world_of

# A room with a stairwell across its far end (rows 8-9), the robot facing it.
ROOM = (["############"]
        + ["#..........#"] * 7
        + ["#vvvvvvvvvv#"] * 2
        + ["#..........#", "############"])
DOWN = math.pi / 2          # theta grows clockwise on the y-down grid: +y


def _robot(x=6.0, y=4.0, theta=DOWN, layout=ROOM, sensor=None):
    world = world_of(layout, x, y, theta)
    return world, MockRobot(world, render=False, sensor=sensor, drop_sensor=True)


@pytest.mark.parametrize("speed", [0.1, 0.2, 0.6])
def test_a_stairwell_ahead_stops_the_robot_short_of_it(speed):
    world, robot = _robot()
    out = drive(world, speed, 30.0, robot=robot)
    assert not out["fell"] and out["overhang"] == 0.0, out
    assert out["gap"] >= 15.0, out
    assert "drop_edge" in " ".join(out["reasons"]), out


def test_without_the_rule_the_same_run_falls():
    """The red half: the lidar and the cone see open space."""
    world, robot = _robot()
    assert drive(world, 0.2, 30.0, robot=robot, rule=False)["fell"]


def test_reverse_toward_floor_never_seen_is_refused():
    world, robot = _robot(y=3.0, theta=-DOWN)       # facing away from the stairwell
    safety = SafetyController(robot, 20.0)
    clearance, source = safety.reverse_clearance()
    assert source == "drop_unseen_astern" and clearance <= 20.0, (clearance, source)


def test_reverse_over_floor_it_drove_is_allowed():
    world, robot = _robot(y=2.5)
    drive(world, 0.2, 2.5, robot=robot)              # 50 cm toward the stairwell, nowhere near it
    clearance, source = SafetyController(robot, 20.0).reverse_clearance()
    assert clearance is None or clearance > 20.0, (clearance, source)


def test_an_unusable_drop_block_is_never_clear():
    world, robot = _robot()
    real = robot.get_depth_grid

    def blind():
        grid = real()
        grid["drop"]["zones"] = [{"status": ZONE_UNUSABLE, "distance_cm": None}] * len(grid["drop"]["zones"])
        return grid
    robot.get_depth_grid = blind
    clearance, source = SafetyController(robot, 20.0).forward_clearance()
    assert source.startswith("drop_unseen") and clearance <= 20.0, (clearance, source)


def test_a_turn_toward_an_edge_beside_a_corner_is_refused_and_away_is_not():
    """Edge cells just ahead of the front-right corner: a left (CCW) pivot
    carries that corner forward onto them; a right pivot carries it back."""
    world, robot = _robot(layout=["#" * 12] + ["#" + "." * 10 + "#"] * 10 + ["#" * 12])
    safety = SafetyController(robot, 20.0)
    safety.forward_clearance()                       # the memory starts: the seed disc and a frame
    guard = drop_guard.guard_for(robot, 0, 0, 0)
    for along in (13.5, 15.0, 17.5):
        for lat in (-14.0, -11.5, -9.0):
            guard._mark(along, lat, drop_guard.EDGE, 0.0, lip=True)
    w = 1.0 * 0.172 / 2 / WHEEL_RADIUS_M             # a 1 rad/s pivot's wheel speed
    left, right, reason = safety.vet_wheel_velocity(-w, w)         # CCW, a left turn
    assert left == right == 0.0 and "drop_pivot_edge" in reason, (left, right, reason)
    left, right, reason = safety.vet_wheel_velocity(w, -w)         # CW, a right turn
    assert reason is None and left > 0, (left, right, reason)


def test_a_grid_with_no_drop_block_answers_exactly_as_before():
    world = build_world("scaled_house")
    robot = MockRobot(world, render=False)
    assert "drop" not in robot.get_depth_grid()
    on = SafetyController(robot, 20.0)
    off = SafetyController(robot, 20.0)
    off.drop_clearance = lambda *a, **k: (None, "no_drop_sensor")
    assert on.forward_clearance() == off.forward_clearance()
    assert on.reverse_clearance() == off.reverse_clearance()


def test_the_drop_block_is_the_floor_seen_and_what_ended_it():
    world, robot = _robot(y=6.0)
    block = robot.get_depth_grid()["drop"]
    mid = block["zones"][len(block["zones"]) // 2]
    # The lens is 6.5 cm ahead of the centre at y=6.0 (180 cm); the edge at
    # y=8 (240 cm): 53.5 cm of floor.
    assert mid["kind"] == "edge" and mid["distance_cm"] == pytest.approx(53.5, abs=0.2)
    assert drop_truth(world)[2] == pytest.approx(60 - 12.65, abs=0.1)


def test_the_sweeps_numbers_hold_on_a_pinned_sample():
    """D1-D4's numbers pinned (`evaluations/drop-3159/`): the approach
    sweep's first placements, exact, at the slowest and fastest speed,
    and the reverse toward floor never seen."""
    from tests import drop_sweep as ds
    places = ds.approach_placements(8)
    rows = [ds.approach_run(p + (s, False, True)) for p in places for s in (0.1, 0.6)]
    assert not any(r["fell"] for r in rows)
    assert not any(r["overhang"] > 0 for r in rows)
    assert min(r["gap"] for r in rows) >= 10.0
    back = [ds.astern_run(p + (False,)) for p in ds.approach_placements(4, seed=2)]
    assert all(r["back_cm"] == 0.0 and r["reasons"] == ["drop_unseen_astern"] for r in back)


# ---- review fixes (red first) ----

def test_a_guard_switched_on_with_no_pose_is_never_clear():
    """Review: a block seen while the wheels are unusable switched the
    guard on with no pose, and every question then read clear."""
    world, robot = _robot()
    robot.get_wheel_state = lambda: {"usable": False}
    guard = drop_guard.DropGuard(12.65, 11.55, 3.0)
    guard.update(robot, robot.get_depth_grid())
    assert guard.active
    assert guard.clearance(+1) == (0.0, "drop_unusable")
    assert guard.pivot_blocked(1.0) == "drop_unusable"


def test_a_wall_end_never_paints_over_a_remembered_edge():
    """Review: a thing's end or a wall's join rewrote an edge cell, and the
    corridor then stopped looking at that line."""
    world, robot = _robot()
    guard = drop_guard.DropGuard(12.65, 11.55, 3.0)
    guard.update(robot, robot.get_depth_grid())
    guard._mark(40.0, 0.0, drop_guard.EDGE, 0.0)
    guard._mark(40.0, 0.0, drop_guard.THING, 0.0)
    assert guard._state(40.0, 0.0) == drop_guard.EDGE


def test_the_edge_margin_is_its_own_number_whatever_the_stop_distance():
    """3.370 (the user, 2026-12-10): the drop guard keeps DROP_MARGIN_CM
    (10 cm) from an edge whatever a controller's stop distance; it used to
    follow min_distance_cm, which at 5 cm left 2 cm from a lip."""
    from robot.safety import DROP_MARGIN_CM
    world, robot = _robot(y=6.0)
    SafetyController(robot, 5.0).forward_clearance()             # takes the guard first
    a, source = SafetyController(robot, 5.0).drop_clearance(+1)
    b, _ = SafetyController(robot, 30.0).drop_clearance(+1)
    assert DROP_MARGIN_CM == 10.0
    assert source == "drop_edge" and a == pytest.approx(b, abs=0.01), (a, b)


def test_a_house_with_no_drop_reads_one_grid_per_reverse_vet_and_no_more():
    """Review: reverse asked for a depth grid on every vet in every house,
    which moved the noise streams of houses without a drop."""
    world = build_world("scaled_house")
    robot = MockRobot(world, render=False)
    calls = {"n": 0}
    real = robot.get_depth_grid

    def counted(*a, **k):
        calls["n"] += 1
        return real(*a, **k)
    robot.get_depth_grid = counted
    safety = SafetyController(robot, 20.0)
    safety.reverse_clearance()                        # the one probe
    calls["n"] = 0
    for _ in range(5):
        safety.drop_clearance(-1)
    assert calls["n"] == 0


def test_a_fast_turn_is_looked_at_as_far_as_it_turns_in_two_periods():
    """Review: a 5-degree look ahead at any rate let a 2 rad/s turn carry a
    corner past an edge between two looks. A lip 23 cm out, 24 degrees CCW
    of the front-left corner: its gap is 8.76 cm after 5 degrees of a left
    turn and 7.41 cm after 11.5."""
    world, robot = _robot()
    guard = drop_guard.DropGuard(12.65, 11.55, 3.0)
    guard.update(robot, robot.get_depth_grid())
    ang = math.atan2(11.55, 12.65) + math.radians(24.0)
    guard._mark(23.13 * math.cos(ang), 23.13 * math.sin(ang), drop_guard.EDGE, 0.0, lip=True)
    assert guard.pivot_blocked(0.5) is None              # 5 degrees: 8.76 cm
    assert guard.pivot_blocked(2.0) == "drop_pivot_edge"  # 11.5 degrees: 7.41 cm


def test_a_thing_on_the_centre_line_hides_no_edge_beside_it():
    """Thermos: a thing at lateral 0 ended every line of the corridor; a
    thing never hides a remembered edge."""
    world, robot = _robot()
    guard = drop_guard.DropGuard(12.65, 11.55, 3.0)
    guard.update(robot, robot.get_depth_grid())
    for d in range(0, 60, 2):
        for lat in range(-15, 16, 3):
            guard._mark(12.65 + d, float(lat), drop_guard.FLOOR, 0.0)
    guard._mark(12.65 + 10.0, 0.0, drop_guard.THING, 0.0)
    guard._mark(12.65 + 30.0, 9.0, drop_guard.EDGE, 0.0)
    assert guard.clearance(+1, 0.0)[1] == "drop_edge"


def test_a_first_move_that_is_a_turn_switches_the_guard_on():
    """Thermos: a turn before any straight vet ran with no pivot check."""
    world, robot = _robot()
    safety = SafetyController(robot, 20.0)
    safety.drop_pivot_blocked(1.0)
    assert safety._drop_guard().active


def test_an_arc_with_a_blind_lidar_still_folds_the_frame_for_its_turn():
    """Review 2 (both): an arc whose straight vet returned before the fold
    (`ahead_not_observed`) skipped the pivot's fetch, and a stale pose
    judged the turn."""
    world, robot = _robot()
    safety = SafetyController(robot, 20.0)
    safety.forward_clearance()                                   # the guard is on
    calls = {"n": 0}
    real = robot.get_depth_grid

    def counted(*a, **k):
        calls["n"] += 1
        return real(*a, **k)
    robot.get_depth_grid = counted
    safety.forward_clearance = lambda grid=None: (0.0, "ahead_not_observed")
    w = 1.0 * 0.172 / 2 / WHEEL_RADIUS_M
    safety.vet_wheel_velocity(0.5 * w, 1.5 * w)                 # forward and CCW
    assert calls["n"] == 1, "the turn was judged on the last tick's pose"


def test_a_missing_first_frame_does_not_spend_the_probe():
    """Review 2 (both): a first reverse with no frame at all switched the
    astern probe off for good."""
    world, robot = _robot(y=3.0, theta=-DOWN)
    real = robot.get_depth_grid
    robot.get_depth_grid = lambda *a, **k: None
    safety = SafetyController(robot, 20.0)
    assert safety.drop_clearance(-1)[1] == "no_drop_sensor"
    robot.get_depth_grid = real
    assert safety.drop_clearance(-1)[1] == "drop_unseen_astern"


# ---- 3.159.B2 (amendment 3), red first ----

@pytest.mark.parametrize("row", [8, 16, 42, 55, 62])
def test_a_turn_away_from_an_edge_is_never_refused(row):
    """B's turn sweep refused these turns away (D4 failed): the 5 cm cells
    put a corner on an edge cell while its true gap grew."""
    from tests import drop_sweep as ds
    out = ds.turn_run(ds.turn_args(300)[row])
    assert out["away"] and not out["refused_first"], out


def test_a_turn_toward_an_edge_from_under_a_centimetre_never_overhangs():
    """B's turn sweep row 264 (D2 failed): 0.84 cm from the lip, one
    wheel-loop step crossed it by 0.17 cm before the cell flipped."""
    from tests import drop_sweep as ds
    out = ds.turn_run(ds.turn_args(300)[264])
    assert out["overhang"] == 0.0 and not out["fell"], out


def test_drop_marks_are_one_disc_per_step_of_lip_and_outlive_nothing_but_their_session():
    marks = drop_guard.DropMarks()
    assert marks.add(0.0, [(1.00, 2.00), (1.02, 2.01), (1.30, 2.00)], session="s1") == 2
    spots = marks.spots(0.0)
    assert len(spots) == 2 and all(s["r_m"] == 0.30 and s["ttl_s"] == 3600.0 for s in spots)
    assert marks.add(10.0, [(1.0, 2.0)], session="s1") == 0
    assert marks.add(10.0, [(1.0, 2.0)], session="s2") == 1      # a new map: a new book
    assert len(marks.spots(10.0)) == 1


def test_a_lip_ahead_is_a_house_point_ahead():
    # Facing east (90): 50 cm ahead is +x, 10 cm to the left is -y (north).
    x, y = drop_guard.to_house(1.0, 1.0, 90.0, 50.0, 10.0)
    assert (x, y) == pytest.approx((1.5, 0.9))


def test_a_lip_the_turn_opens_does_not_excuse_one_it_closes():
    """B2 review (both): the check compared the smallest gap only, so a lip
    already inside the outline (gap 0) let every turn through, and one the
    turn opened hid another it closed."""
    world, robot = _robot()
    guard = drop_guard.DropGuard(12.65, 11.55, 3.0)
    guard.update(robot, robot.get_depth_grid())
    guard._mark(5.0, 0.0, drop_guard.EDGE, 0.0, lip=True)          # inside the outline
    ang = math.atan2(11.55, 12.65) + math.radians(8.0)              # 8 degrees CCW of a corner
    guard._mark(17.13 * math.cos(ang), 17.13 * math.sin(ang), drop_guard.EDGE, 0.0, lip=True)
    assert guard.pivot_blocked(1.0) == "drop_pivot_edge"


def test_a_disc_never_covers_the_robots_own_centre_yet_covers_its_lip():
    """B2 review (Thermos): discs within r of the centre put the robot in
    lethal keepout, where nav2 cannot plan from. Round 2 (both): skipping
    them left a turn's own lip, ~20 cm out, unmarked: it is moved out."""
    marks = drop_guard.DropMarks()
    assert marks.add(0.0, [(1.2, 1.0)], at=(1.0, 1.0)) == 1
    (s,) = marks.spots(0.0)
    d = math.hypot(s["x_m"] - 1.0, s["y_m"] - 1.0)
    assert d > drop_guard.MARK_R_M, "the robot's centre is clear"
    assert math.hypot(s["x_m"] - 1.2, s["y_m"] - 1.0) <= drop_guard.MARK_R_M, "the lip is covered"


def test_an_old_disc_the_robot_now_stands_in_is_not_sent():
    """B2 review round 2: an old disc reached by a pose shift was resent."""
    marks = drop_guard.DropMarks()
    marks.add(0.0, [(2.0, 1.0)], at=(1.0, 1.0))
    assert marks.spots(0.0) and not marks.spots(0.0, at=(2.0, 1.1))


@pytest.mark.parametrize("row", [43, 72, 105, 126, 148, 151, 165, 170])
def test_a_turn_away_from_a_lip_between_its_samples_is_never_refused(row):
    """3.159.B3 (amendment 4): B2's sweep refused these; each was one lip,
    its samples sparse enough that a turn opening the gap neared the next."""
    from tests import drop_sweep as ds
    out = ds.turn_run(ds.turn_args(300)[row])
    assert out["away"] and not out["refused_first"], out


def _guard_with_lips(points):
    g = drop_guard.DropGuard(17.0, 11.55, 0.0)
    g.active, g._pose = True, (0.0, 0.0, 0.0, 0.0)
    for x, y in points:
        g._mark(x, y, drop_guard.EDGE, 0.0, lip=True)
    return g


def test_a_straight_lip_is_measured_between_its_samples():
    """A corner off a lip's midpoint: the gap is to the line, not to the
    two samples 8 cm either side of it."""
    g = _guard_with_lips([])
    (group,) = drop_guard._lines([(17.0 + 4.0, 11.55 + 2.0), (17.0 - 4.0, 11.55 + 2.0)])
    assert g._line_gap(group, 1.0, 0.0) == pytest.approx(2.0)


def test_samples_past_the_link_distance_are_two_lips():
    far = drop_guard.LIP_LINK_CM + 1.0
    assert len(drop_guard._lines([(30.0, 0.0), (30.0, far)])) == 2
    assert len(drop_guard._lines([(30.0, 0.0), (30.0, far / 2), (30.0, far)])) == 1


def test_a_segment_cutting_a_corner_is_a_gap_of_nothing():
    """Both ends outside the outline (B3 review: the first version's were
    inside, so the crossing went untested)."""
    g = _guard_with_lips([])
    (line,) = drop_guard._lines([(14.0, 13.0), (20.0, 8.0)])
    assert g._gap(14.0, 13.0) > 0 and g._gap(20.0, 8.0) > 0
    assert g._line_gap(line, 1.0, 0.0) == 0.0


def test_a_segment_clear_of_the_outline_is_its_distance():
    g = _guard_with_lips([])
    (line,) = drop_guard._lines([(30.0, -3.0), (30.0, 3.0)])
    assert g._line_gap(line, 1.0, 0.0) == pytest.approx(13.0)


def test_a_chord_across_a_bend_does_not_excuse_the_turn():
    """B3 review (Thermos): two real samples outside the outline, their chord
    clipping a corner, read as a gap of 0, and nothing closes on 0."""
    g = _guard_with_lips([(14.0, 13.0), (20.0, 8.0)])
    assert {g.pivot_blocked(1.0), g.pivot_blocked(-1.0)} == {"drop_pivot_edge", None}, (
        "B3 review round 2: the chord must not refuse the turn that opens it either")


def test_only_a_lip_a_disc_already_covers_grows():
    """Amendment 4: the next piece of a marked lip is marked as it is seen;
    a lip across the room waits for a refusal of its own."""
    m = drop_guard.DropMarks()
    m.add(0.0, [(1.0, 1.0)])
    chain = [(1.0 + 0.09 * k, 1.0) for k in range(1, 10)]     # runs well past the disc
    other = [(5.0, 5.0)]
    assert sorted(m.on_marked(chain + other)) == sorted(chain)
