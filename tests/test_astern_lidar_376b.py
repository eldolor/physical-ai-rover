# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.376.B (3.248.C, "trust the lidar astern"; its form, "seen floor", the
user's choice 2026-12-20): a short reverse on floor the lidar saw clear
(`docs/plans/ros-alignment/3.376-reverse-refused.md`, step B).

Every body here is `MockRobot` with the Rover's self box AND the mast in its
scan (3.218's recorded returns, `evaluations/reverse-refused-376/sweep.py`'s
`shadowed_rover_class`), and the controller's track runs on simulated time:
a simulator that casts no mast sees through it, and one faster than the wall
clock would make the 10 s window mean more driving.
"""

import importlib.util
import math
import random
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "evaluations" / "reverse-refused-376"
PERIOD_S = 0.05
TRACK_M = 0.172


def _sweep():
    if "sweep_376" not in sys.modules:
        spec = importlib.util.spec_from_file_location("sweep_376", EVAL / "sweep.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["sweep_376"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["sweep_376"]


def _world(layout=None, x=10.0, y=10.0, theta=0.0):
    from tests.drop_sweep import world_of
    layout = layout or (["#" * 20] + ["#" + "." * 18 + "#" for _ in range(18)] + ["#" * 20])
    return world_of(layout, x, y, theta)


def _rover(world, shadow=True):
    from robot.safety import SafetyController
    from tests.tight_home_sweep import rover_mock_class
    cls = _sweep().shadowed_rover_class() if shadow else rover_mock_class()
    robot = cls(world, render=False, exact_verbs=True)
    safety = SafetyController(robot, 20.0)
    safety.track_clock = lambda: world.sim_time
    return robot, safety


def _twist(robot, safety, v, w):
    from sim.mock_robot import WHEEL_RADIUS_M
    half = w * TRACK_M / 2.0
    left, right, reason = safety.vet_wheel_velocity((v - half) / WHEEL_RADIUS_M,
                                                    (v + half) / WHEEL_RADIUS_M)
    robot.set_wheel_velocity(left, right)
    robot.advance(PERIOD_S)
    safety._retrace_sample()
    return left, right, reason


def _drive(robot, safety, metres, v=0.2):
    for _ in range(int(round(metres / v / PERIOD_S))):
        _twist(robot, safety, v, 0.0)


def _spin(robot, safety, rad=1.57, w=1.0):
    for _ in range(int(round(abs(rad) / abs(w) / PERIOD_S))):
        _twist(robot, safety, 0.0, w)


def _still(robot, safety, seconds):
    for _ in range(int(round(seconds / PERIOD_S))):
        _twist(robot, safety, 0.0, 0.0)


def _backup(robot, safety, seconds=5.0):
    """nav2's BackUp: 0.05 m/s astern. (cm moved, refused twists' reasons)."""
    w = robot.world
    x0, y0 = w.x, w.y
    reasons = []
    for _ in range(int(seconds / PERIOD_S)):
        left, right, reason = _twist(robot, safety, -0.05, 0.0)
        if not (left or right):
            reasons.append(str(reason))
    return math.hypot(w.x - x0, w.y - y0) * 30.0, reasons


def _true_free_cm(world):
    from tests.footprint_sweep import truth
    return truth(world, -1)[0]


def _seen_off(monkeypatch):
    from robot.retrace import RetraceTrack
    monkeypatch.setattr(RetraceTrack, "seen_on", False)


# ---- the case the step exists for ----

def test_after_nav2s_spin_backup_backs_out_on_seen_floor():
    # Step A's cause: 40 cm in, nav2's Spin (1.57 rad), then BackUp. The
    # floor now behind lay beside the body before and during the spin, in
    # the lidar's view outside the mast's shadow. BackUp backs out about
    # SEEN_REVERSE_CM, then the seen room is spent and it stops.
    from robot.retrace import SEEN_REVERSE_CM
    world = _world()
    robot, safety = _rover(world)
    _drive(robot, safety, 0.40)
    _spin(robot, safety)
    assert _true_free_cm(world) >= 30.0
    moved, reasons = _backup(robot, safety)
    assert SEEN_REVERSE_CM - 1.0 <= moved <= SEEN_REVERSE_CM + 1.0, moved
    assert reasons and all("retrace" in r for r in reasons), set(reasons)


def test_the_same_backup_with_the_seen_floor_held_off_is_refused(monkeypatch):
    # The guard seen failing: without the seen room, step A's stall.
    _seen_off(monkeypatch)
    world = _world()
    robot, safety = _rover(world)
    _drive(robot, safety, 0.40)
    _spin(robot, safety)
    moved, _ = _backup(robot, safety)
    assert moved < 1.0, moved


def test_a_wall_close_behind_still_refuses():
    # A wall about 14 cm behind the bumper (truth), seen from beside as the
    # body turns a quarter out and back. The floor seen behind ends 3 cm
    # short of the wall's return, and the reverse needs its 20 cm bar inside
    # that: no room.
    layout = ["#" * 20] + ["#" + "." * 18 + "#" for _ in range(18)] + ["#" * 20]
    layout = [("#" if 7 <= r <= 13 else row[9]).join([row[:9], row[10:]])
              for r, row in enumerate(layout)]
    world = _world(layout, x=10.9, y=10.5, theta=0.0)
    robot, safety = _rover(world)
    free = _true_free_cm(world)
    assert 10.0 < free < 20.0, free
    _spin(robot, safety, rad=1.57)
    _spin(robot, safety, rad=1.57, w=-1.0)
    _still(robot, safety, 0.5)
    free = _true_free_cm(world)
    assert free < 25.0, free
    assert safety._retrace.describe(world.sim_time)["seen"] > 0
    moved, reasons = _backup(robot, safety)
    assert moved < 0.5, (moved, free)
    assert reasons


def test_the_seen_room_is_offered_for_one_short_back_out_only():
    # After SEEN_REVERSE_CM of back-out the seen room is 0 until the body
    # drives forward RENEW_M (3.248's renewal).
    from robot.retrace import RENEW_M, SEEN_REVERSE_CM
    world = _world()
    robot, safety = _rover(world)
    _drive(robot, safety, 0.40)
    _spin(robot, safety)
    moved, _ = _backup(robot, safety)
    assert moved <= SEEN_REVERSE_CM + 1.0
    again, _ = _backup(robot, safety)
    assert again < 0.5, again
    _drive(robot, safety, RENEW_M + 0.05)
    _spin(robot, safety)
    third, _ = _backup(robot, safety)
    assert third >= SEEN_REVERSE_CM - 1.0, third


# ---- what counts as seen ----

def _track(outline=(12.65, 11.55)):
    from robot.retrace import RetraceTrack
    t = RetraceTrack(None)
    t.set_outline(outline)
    return t


def _scan(ranges):
    return {"usable": True, "angle_min_deg": -180.0, "angle_increment_deg": 1.0,
            "range_min_m": 0.0, "range_max_m": 12.0, "ranges_m": list(ranges)}


def test_a_seen_cell_centre_lies_inside_the_scans_clear_region():
    # A ring of returns at 30 cm from the lidar: no seen centre lies farther
    # than 30 - SEEN_SHORT_CM from it.
    t = _track()
    t.update(0.0, 0.0, 0.0)
    t.update(1.0, 0.0, 0.0)
    assert t.see(1.0, _scan([0.30] * 360), 0.04)
    cells = t.seen_cells(1.0)
    assert cells
    far = max(math.hypot(x - 4.0, y) for x, y in cells)
    assert far <= 30.0 - 3.0 + 1e-9, far      # SEEN_SHORT_CM, written out


def test_the_masts_beams_stamp_nothing_behind():
    # The Rover's mast returns (3.218) in every beam from 134 to 180 degrees
    # either side, nothing elsewhere: no seen centre in that arc past the mast.
    bins = _sweep().mast_bins()
    ranges = [bins.get(int(round(-180 + i)), None) for i in range(360)]
    t = _track()
    t.update(0.0, 0.0, 0.0)
    t.update(1.0, 0.0, 0.0)
    assert t.see(1.0, _scan(ranges), 0.04)
    for x, y in t.seen_cells(1.0):
        dx, dy = x - 4.0, y             # track frame at heading 0: +y is right
        if math.hypot(dx, dy) < 1.5:
            continue
        bearing = math.degrees(math.atan2(dy, dx))
        assert abs(bearing) < 134.0 - 1.0 + 3.0, (x, y, bearing)


def test_two_dropped_mast_beams_are_cut_by_their_neighbours():
    # The Rover's bins -151 and -150 caught the mast in 17 of 40 scans
    # (3.218): two neighbours that can both read past it. The centre rule
    # (both beams either side) cuts one dropout; the pad cuts two.
    bins = _sweep().mast_bins()
    ranges = [bins.get(int(round(-180 + i)), None) for i in range(360)]
    ranges[180 - 151] = ranges[180 - 150] = None
    t = _track()
    t.update(0.0, 0.0, 0.0)
    t.update(1.0, 0.0, 0.0)
    t.see(1.0, _scan(ranges), 0.04)
    behind = [(x, y) for x, y in t.seen_cells(1.0)
              if abs(math.degrees(math.atan2(y, x - 4.0))) > 140.0
              and math.hypot(x - 4.0, y) > 3.0]
    assert behind == []


def test_a_fast_turn_stamps_nothing():
    from robot.retrace import SEEN_SMEAR_MAX_DEG
    t = _track()
    t.update(0.0, 0.0, 0.0)
    rate = (SEEN_SMEAR_MAX_DEG + 5.0) / 0.2       # deg per second
    for k in range(1, 11):
        t.update(k * 0.05, 0.0, rate * k * 0.05)
    assert not t.see(0.5, _scan([None] * 360), 0.04)
    assert t.seen_cells(0.5) == []


def test_a_slow_turn_stamps_with_the_beams_cut_by_the_smear():
    # A ring at 50 cm with one short beam at 20 cm: the cut spreads it to
    # its neighbours within the smear, so no centre beside it reads 47 cm.
    t = _track()
    t.update(0.0, 0.0, 0.0)
    for k in range(1, 11):
        t.update(k * 0.05, 0.0, 20.0 * k * 0.05)  # 20 deg/s: 4 deg over 0.2 s
    ranges = [0.50] * 360
    ranges[180] = 0.20                            # dead ahead
    assert t.see(0.5, _scan(ranges), 0.0)
    h = math.radians(10.0)
    for x, y in t.seen_cells(0.5):
        # Body frame at the newest pose (heading 10 deg clockwise).
        ahead = x * math.cos(h) + y * math.sin(h)
        right = -x * math.sin(h) + y * math.cos(h)
        if abs(math.degrees(math.atan2(right, ahead))) <= 4.0:
            assert math.hypot(ahead, right) <= 20.0 - 3.0 + 1.5, (ahead, right)


def test_seen_floor_ages_out_and_clears_with_the_track():
    from robot.retrace import SEEN_WINDOW_S
    t = _track()
    t.update(0.0, 0.0, 0.0)
    t.update(1.0, 0.0, 0.0)
    t.see(1.0, _scan([None] * 360), 0.04)
    assert t.seen_cells(1.0)
    assert t.seen_cells(1.0 + SEEN_WINDOW_S + 0.1) == []
    t.see(2.0, _scan([None] * 360), 0.04)
    t.reset("test", 2.0)
    assert t.seen_cells(2.0) == [] and t.seen_room_cm(2.0) == 0.0


def test_stamps_are_rate_limited():
    from robot.retrace import SEEN_EVERY_S
    t = _track()
    t.update(0.0, 0.0, 0.0)
    t.update(1.0, 0.0, 0.0)
    assert t.see(1.0, _scan([None] * 360), 0.04)
    assert not t.see(1.0 + SEEN_EVERY_S / 2, _scan([None] * 360), 0.04)
    assert t.see(1.0 + SEEN_EVERY_S, _scan([None] * 360), 0.04)


def test_the_scan_hint_reaches_the_seen_range():
    # The simulator reads a beam past the hint as None ("clear"); the seen
    # floor counts None as clear to SEEN_RANGE_CM, so the hint must reach it.
    from robot.retrace import SEEN_RANGE_CM
    from robot.safety import SAFETY_SCAN_RANGE_M
    assert SAFETY_SCAN_RANGE_M * 100.0 >= SEEN_RANGE_CM


def test_an_old_real_scan_stamps_nothing(monkeypatch):
    from robot.safety import SEEN_MAX_AGE_S
    world = _world()
    robot, safety = _rover(world)
    _drive(robot, safety, 0.10)
    _still(robot, safety, 0.5)
    before = safety._retrace.describe(world.sim_time)["seen"]
    old = _scan([None] * 360)
    old["capture_unix"] = time.time() - SEEN_MAX_AGE_S - 0.2
    world.sim_time += 1.0
    safety._see(old)
    assert safety._retrace.describe(world.sim_time)["seen"] <= before


# ---- the reading fix ----

def test_a_track_with_floor_but_none_behind_reads_retrace(monkeypatch):
    # 12-02 on the Rover: a refusal on a 2,862-cell track read
    # `astern_occluded`, "as if nothing could see astern".
    _seen_off(monkeypatch)
    world = _world()
    robot, safety = _rover(world)
    _drive(robot, safety, 0.40)
    _spin(robot, safety)
    room, source = safety.reverse_clearance()
    assert room == 0.0 and source == "retrace"


def test_a_fresh_track_still_reads_astern_occluded():
    world = _world()
    robot, safety = _rover(world)
    room, source = safety.reverse_clearance()
    assert room == 0.0 and source == "astern_occluded"


def test_the_reading_fix_guard_seen_failing(monkeypatch):
    # With `_retrace_driven` held at False (dev's rule), the driven track's
    # refusal reads `astern_occluded` again.
    from robot.safety import SafetyController
    _seen_off(monkeypatch)
    monkeypatch.setattr(SafetyController, "_retrace_driven", lambda self: False)
    world = _world()
    robot, safety = _rover(world)
    _drive(robot, safety, 0.40)
    _spin(robot, safety)
    assert safety.reverse_clearance()[1] == "astern_occluded"


# ---- unchanged ----

def test_without_a_self_box_reverse_answers_are_identical(monkeypatch):
    # 3.218's criterion 3 for this step: a body with no box has no track, so
    # the seen floor changes nothing (seeded starts and headings).
    from robot.safety import SafetyController
    from sim.mock_robot import MockRobot
    from tests.footprint_sweep import starts
    from sim.maps import build_world
    rng = random.Random("3376b")
    on, off = [], []
    for x, y in starts("scaled_house", 30, 5):
        w = build_world("scaled_house")
        w.x, w.y, w.theta = x, y, rng.uniform(0, 2 * math.pi)
        robot = MockRobot(w, render=False)
        ctl = SafetyController(robot, 20.0)
        assert ctl._retrace is None
        on.append(ctl.reverse_clearance())
    _seen_off(monkeypatch)
    rng = random.Random("3376b")
    for x, y in starts("scaled_house", 30, 5):
        w = build_world("scaled_house")
        w.x, w.y, w.theta = x, y, rng.uniform(0, 2 * math.pi)
        off.append(SafetyController(MockRobot(w, render=False), 20.0).reverse_clearance())
    assert on == off


def test_the_corner_escape_still_lines_up_onto_its_covered_lane(monkeypatch):
    # 3.248's corner with the seen floor on and the mast in the scan: the
    # line-up is judged on the covered lane alone, so the REVERSE still turns
    # and backs out its 15 cm or more (a 10 cm seen-floor reverse would not).
    import tests.covered_floor_sweep as cs
    from robot.safety import SafetyController
    shadowed = _sweep().shadowed_rover_class()
    cur = {}

    class Body(shadowed):
        def __init__(self, world, *a, **k):
            super().__init__(world, *a, **k)
            cur["world"] = world

    monkeypatch.setattr(cs, "MockRobot", Body)
    monkeypatch.setattr(SafetyController, "track_clock",
                        staticmethod(lambda: cur["world"].sim_time))
    runs = [cs.run_corner(cs.corner_start(i), line_up=True) for i in range(4)]
    assert all(r["refused"] is None for r in runs), [r["refused"] for r in runs]
    assert min(r["back_cm"] for r in runs) >= cs.BACK_MIN_CM, [r["back_cm"] for r in runs]
    assert min(r["escape_gap_cm"] for r in runs) >= cs.G_BAR_CM


# ---- ground truth ----

def test_seen_cells_lie_on_truly_clear_floor_through_turns():
    # complex_house: drive, turn at 1 rad/s, drive, turn back; every 20
    # ticks map the seen cells to the world (criterion 4's unit form).
    from sim.maps import build_world
    sweep = _sweep()
    world = build_world("complex_house")
    x, y, heading, _ = sweep.starts(1, seed=3)[0]
    world.x, world.y, world.theta = x, y, math.radians(heading - 90)
    robot, safety = _rover(world)
    checked = bad = 0
    plan = [(0.2, 0.0, 1.0), (0.0, 1.0, 1.6), (0.2, 0.0, 1.0), (0.0, -1.0, 3.1),
            (0.1, 0.5, 2.0), (0.0, 1.0, 1.6), (0.2, 0.0, 1.0)]
    k = 0
    for v, w, secs in plan:
        for _ in range(int(secs / PERIOD_S)):
            _twist(robot, safety, v, w)
            k += 1
            if k % 20 == 0:
                n, b = sweep.seen_violations(safety, world)
                checked += n
                bad += b
    assert checked > 2000, checked
    assert bad == 0, (bad, checked)


@pytest.mark.timing
def test_a_stamp_is_cheap():
    # Criterion 7: median CPU time (this thread's) per stamp under 1.5 ms.
    t = _track()
    t.update(0.0, 0.0, 0.0)
    t.update(1.0, 0.0, 0.0)
    rng = random.Random(7)
    costs = []
    for k in range(200):
        ranges = [None if rng.random() < 0.3 else rng.uniform(0.1, 3.0) for _ in range(360)]
        now = 1.0 + 0.1 * (k + 1)
        t.update(now, 0.0, 0.0)
        c0 = time.thread_time()
        t.see(now, _scan(ranges), 0.04)
        costs.append(time.thread_time() - c0)
    costs.sort()
    assert costs[len(costs) // 2] < 0.0015, costs[len(costs) // 2]


# ---- the review's fixes (2026-12-20) ----

def _short_track_seen_room(monkeypatch, safety, seen_cm=25.0):
    """The track gives no room behind, the seen floor `seen_cm`."""
    monkeypatch.setattr(safety, "_reverse_clearance_track", lambda: (0.0, "retrace"))
    monkeypatch.setattr(safety, "reverse_clearance", lambda: (seen_cm, "retrace"))
    monkeypatch.setattr(safety, "_seen_room", lambda: seen_cm)


@pytest.mark.parametrize("legs, refused", [(1, False), (4, True)])
def test_a_creep_lane_is_preferred_only_when_a_creep_follows(monkeypatch, legs, refused):
    # A person's REVERSE (one leg) has no creep after it: the seen floor's
    # room is its room. The brain's (legs) leaves a lane at the creep's bar
    # to the creep REVERSE that follows explore's.
    from robot.motion import CREEP_MARGIN_CM
    from robot.safety import SafetyViolation
    world = _world()
    robot, safety = _rover(world)
    _drive(robot, safety, 0.20)
    _short_track_seen_room(monkeypatch, safety)
    monkeypatch.setattr(safety, "_line_up_turn",
                        lambda need, gains=(): 5.0 if need <= CREEP_MARGIN_CM else None)
    x, y = world.x, world.y
    if refused:
        with pytest.raises(SafetyViolation):
            safety.check_and_execute("REVERSE", speed=50, duration=0.3, line_up=True, legs=legs)
    else:
        safety.check_and_execute("REVERSE", speed=50, duration=0.3, line_up=True, legs=legs)
        assert math.hypot(world.x - x, world.y - y) * 30.0 > 1.0


def test_a_line_up_turn_a_vet_would_refuse_is_skipped_on_seen_floor(monkeypatch):
    # With room on the seen floor, a line-up turn the tilt guard would refuse
    # is checked first and skipped; the REVERSE runs on the seen floor.
    world = _world()
    robot, safety = _rover(world)
    _drive(robot, safety, 0.20)
    _short_track_seen_room(monkeypatch, safety)
    monkeypatch.setattr(safety, "_line_up_turn", lambda need, gains=(): 30.0)
    monkeypatch.setattr(safety, "tilt_refusal",
                        lambda action: "tilted (test)" if action in ("LEFT", "RIGHT") else None)
    h0, x, y = world.theta, world.x, world.y
    safety.check_and_execute("REVERSE", speed=50, duration=0.3, line_up=True)
    assert world.theta == h0
    assert math.hypot(world.x - x, world.y - y) * 30.0 > 1.0


def test_a_stamp_samples_the_track_first_only_when_due(monkeypatch):
    # The pose a scan is placed at, and its turn, are the track's as of now.
    world = _world()
    robot, safety = _rover(world)
    _drive(robot, safety, 0.20)
    calls = []
    real = safety._retrace_sample
    monkeypatch.setattr(safety, "_retrace_sample", lambda: (calls.append(1), real())[1])
    world.sim_time += 1.0
    safety._scan()
    assert len(calls) == 1
    safety._scan()          # within SEEN_EVERY_S: no stamp, no sample
    assert len(calls) == 1


def test_a_controller_that_defers_to_the_server_stamps_nothing():
    # The brain's: the robot server judges the seen floor on its own track.
    world = _world()
    robot, safety = _rover(world)
    safety.defer_astern_occluded = True
    _drive(robot, safety, 0.40)
    _spin(robot, safety)
    assert safety._retrace.describe(world.sim_time)["seen"] == 0


# ---- the recorded arms (the section's "Step B results") ----

def _arm(name):
    import json
    return json.loads((EVAL / f"{name}-376b.json").read_text())["verdict"]


def test_the_recorded_arms():
    # Simulator, 2026-12-20, 40 explore finds per arm on complex_house with
    # the mast cast. Criteria 1, 2, 3 (any step) and 5 FAILED; 3 (backing
    # up) and 4 met. The numbers as recorded.
    today, c, b2 = _arm("today"), _arm("C"), _arm("B2")
    for v in (today, c, b2):
        assert v["runs"] == 40 and v["capped"] == 0 and v["track_drops"] == {}
    assert (today["b1_free_ge_30cm_episodes"], today["b1_under_2cm"]) == (344, 322)
    assert (c["b1_free_ge_30cm_episodes"], c["b1_under_2cm"]) == (325, 167)
    assert not c["b1_met"]
    assert (today["b2_reverse_verbs"], today["b2_refused_astern"]) == (589, 344)
    assert (c["b2_reverse_verbs"], c["b2_refused_astern"]) == (554, 388)
    assert not c["b2_met"]
    assert c["b3_rev_steps"] == 6949 and c["b3_rev_min_gap_cm"] >= 1.0
    assert c["b3_rev_contact_steps"] == {"plane": 0, "low": 0}
    assert c["b3_contact_steps"] == {"plane": 4807, "low": 0}
    assert today["b3_contact_steps"] == {"plane": 3666, "low": 0}
    assert (c["b4_seen_cells_checked"], c["b4_seen_cells_bad"]) == (147786, 0)
    assert (c["c6_found"], c["c6_stalled_goals"]) == (4, 255)
    assert (today["c6_found"], today["c6_stalled_goals"]) == (4, 248)
    assert (b2["b1_free_ge_30cm_episodes"], b2["b1_under_2cm"], b2["c6_found"]) == (707, 621, 8)
    assert (today["b3reach_refused_episodes"], today["b3reach_line_up_available"]) == (457, 124)
