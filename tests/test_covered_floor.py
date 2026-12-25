# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_covered_floor.py

PLAN-ros-alignment.md 3.248: a REVERSE into floor the chassis already
covered, and the line-up turn that makes one possible after a turn in a
corner (`robot/retrace.py`, `robot/safety.py`). Criteria 1-6 of
`docs/plans/ros-alignment/3.248-covered-floor-escape.md`, judged on the sim
body's TRUE pose (`tests/covered_floor_sweep.py`), never on the grid under
test.
"""
import math
import pathlib
import platform
import statistics
import time

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from robot import retrace
from robot.body import nominal
from robot.retrace import (COVER_INSET_CM, LINE_UP_MAX_DEG, RETRACE_MAX_CM, RETRACE_WINDOW_S,
                           RetraceTrack)
from robot.safety import (FOOTPRINT_LENGTH_M, FOOTPRINT_WIDTH_M, PIVOT_LOOKAHEAD_S, SafetyController,
                          SafetyViolation)
from sim.grid_world import GridWorld
from sim.mock_robot import MockRobot, WHEEL_RADIUS_M
from tests import covered_floor_sweep as cs
from tests import footprint_sweep as fs
from tests import stamp_reference


def _straight(track, cm, t=0.0, s=0.0, heading=0.0, step_cm=1.0):
    end = s + cm / 100.0
    while s < end - 1e-9:
        s += step_cm / 100.0
        t += 0.05
        track.update(t, s, heading)
    return t, s


def _pivot(track, t, s, h0, h1, step=1.0):
    n = int(round(abs(h1 - h0) / step))
    for k in range(1, n + 1):
        t += 0.05
        track.update(t, s, h0 + math.copysign(k * step, h1 - h0))
    return t


# ---- the grid itself --------------------------------------------------------

def test_the_outline_is_the_safety_layers():
    """3.311 (b): the Rover's outline, from its description, is exactly the
    one the safety layer judges by and the literals it replaced (12.65 by
    11.55), so the Rover's covered floor is bit-identical."""
    from robot.safety import Geometry
    g = Geometry(nominal())
    assert RetraceTrack(nominal()).outline_cm == (g.half_len_cm, g.half_wid_cm)
    assert (g.half_len_cm, g.half_wid_cm) == (FOOTPRINT_LENGTH_M * 50.0, FOOTPRINT_WIDTH_M * 50.0)
    assert (g.half_len_cm, g.half_wid_cm) == (12.65, 11.55)


_LARGE = pathlib.Path(__file__).resolve().parent / "fixtures" / "bodies" / "large" / "body.yaml"


def _corner_track(body):
    track = RetraceTrack(body)
    t, s = _straight(track, 40.0)
    return track, _pivot(track, t, s, 0.0, 30.0)


def test_a_body_of_another_size_covers_by_its_own_outline():
    """3.311 (c): a test body of another size changes the outline the
    covered floor is stamped and judged by -- and so the answers -- where
    the Rover's literals judged every body by the Rover's."""
    from robot.body import describe_file
    large = describe_file(_LARGE)
    rover_track, t = _corner_track(nominal())
    large_track, t2 = _corner_track(large)
    assert t == t2
    assert large_track.outline_cm == (large.footprint.length_m * 50.0,
                                      large.footprint.width_m * 50.0) == (16.0, 13.5)
    # A larger rectangle lies wholly over every cell the smaller one did, and more.
    assert set(rover_track._cells) < set(large_track._cells)
    assert rover_track.best_lane(t) != large_track.best_lane(t)


def test_a_controller_hands_its_body_to_its_track():
    """3.311: `SafetyController(body=...)` (the robot server's) judges the
    covered floor by that body; asked of the robot, by the robot's."""
    from robot.body import describe_file
    large = describe_file(_LARGE)
    world = GridWorld(list(cs.LAYOUT), {}, x=2.0, y=1.5, theta=0.0)
    robot = MockRobot(world, render=False)
    named = SafetyController(robot, 20.0, self_box_cm=cs.ROVER_BOX, body=large)
    asked = SafetyController(robot, 20.0, self_box_cm=cs.ROVER_BOX)
    # The same track through each controller's own: the floor each covers
    # (before 3.311 both were the Rover's, the same cells).
    for safety in (named, asked):
        t, s = _straight(safety._retrace, 40.0)
        _pivot(safety._retrace, t, s, 0.0, 30.0)
    assert set(asked._retrace._cells) < set(named._retrace._cells)
    assert named._retrace.outline_cm == (16.0, 13.5)
    assert asked._retrace.outline_cm == (12.65, 11.55)


def test_an_unread_body_covers_no_floor_until_it_is_read():
    """3.311: a controller whose body could not be read when it was built
    (the brain's `GET /body` failing) is never given the Rover's outline:
    its track keeps poses but covers no floor, and the first read of the body
    (any vet's `geometry`) hands the track its outline. A sample never asks
    the body itself (review: an HTTP request per sample under the lock)."""
    world = GridWorld(list(cs.LAYOUT), {}, x=2.0, y=1.5, theta=0.0)
    robot = MockRobot(world, render=False)
    fail = {"on": True}
    real = robot.describe

    def describe():
        if fail["on"]:
            raise ConnectionError("GET /body: unreachable")
        return real()

    robot.describe = describe
    safety = SafetyController(robot, 20.0, self_box_cm=cs.ROVER_BOX)
    assert safety._retrace.outline_cm is None
    asks = {"n": 0}
    count = describe

    def describe():
        asks["n"] += 1
        return count()

    robot.describe = describe
    safety._retrace_sample()
    assert asks["n"] == 0 and safety._retrace.outline_cm is None
    with pytest.raises(ConnectionError):
        safety.geometry                           # the body still cannot be read
    assert safety._retrace.outline_cm is None
    track = RetraceTrack(None)
    t, s = _straight(track, 40.0)
    assert track.describe(t)["poses"] and not track._cells
    assert track.covered_room_cm(t) == 0.0 and track.best_lane(t) == (0.0, 0.0)
    assert track.room_cm(t) > 0.0                 # 3.224's straight line needs no outline
    fail["on"] = False
    safety.geometry
    assert safety._retrace.outline_cm == (12.65, 11.55)


def test_an_outline_read_late_covers_the_floor_under_the_body_now():
    """3.311 (review): a body read late stamps the newest pose at once; the
    floor driven before the read stays uncovered (recorded)."""
    track = RetraceTrack(None)
    t, s = _straight(track, 40.0)
    track.set_body(nominal())
    fresh = RetraceTrack(nominal())
    fresh._stamp(*track._poses[-1])               # the outline at the newest pose, alone
    assert set(track._cells) == set(fresh._cells) != set()


def test_a_bad_footprint_is_refused_before_anything_is_kept():
    """3.311 (review): `_set_body` checks the track's outline before it
    touches the self box; a controller built with such a body keeps its
    box and covers no floor."""
    world = GridWorld(list(cs.LAYOUT), {}, x=2.0, y=1.5, theta=0.0)
    robot = MockRobot(world, render=False)
    safety = SafetyController(robot, 20.0, self_box_cm=cs.ROVER_BOX)

    import dataclasses
    from robot.body import Footprint
    bad = dataclasses.replace(nominal(), footprint=Footprint(0.0, 0.2))   # Geometry takes it
    before = (safety.self_box_cm, safety._bg, safety._retrace.outline_cm)
    with pytest.raises(ValueError):
        safety._set_body(bad)
    assert (safety.self_box_cm, safety._bg, safety._retrace.outline_cm) == before


def test_a_changed_outline_forgets_the_floor_and_a_bad_one_is_refused():
    from robot.body import describe_file
    track, t = _corner_track(nominal())
    assert track._cells
    track.set_body(nominal())                     # the same outline: kept
    assert track._cells
    track.set_body(describe_file(_LARGE))
    assert not track._cells and track.outline_cm == (16.0, 13.5)

    class _Bad:
        class footprint:
            length_m, width_m = float("nan"), 0.2

    with pytest.raises(ValueError):
        track.set_body(_Bad)
    assert track.outline_cm == (16.0, 13.5)


def test_no_track_no_covered_room():
    track = RetraceTrack(nominal())
    assert track.covered_room_cm(0.0) == 0.0
    assert track.line_up_deg(0.0, 20.0) is None


def test_a_start_covers_only_the_floor_under_the_body():
    # The body has been nowhere yet: nothing behind it is known.
    track = RetraceTrack(nominal())
    track.update(0.0, 0.0, 0.0)
    assert track.covered_room_cm(0.0) == 0.0


def test_a_straight_track_gives_its_length_back_capped():
    track = RetraceTrack(nominal())
    t, _ = _straight(track, 30)
    assert track.covered_room_cm(t) == pytest.approx(30.0, abs=2.5)
    track = RetraceTrack(nominal())
    t, _ = _straight(track, 120)
    assert track.covered_room_cm(t) == RETRACE_MAX_CM


def test_a_turn_empties_the_straight_room_and_the_line_up_finds_the_way_back():
    track = RetraceTrack(nominal())
    t, s = _straight(track, 60)
    t = _pivot(track, t, s, 0.0, 30.0)
    assert track.covered_room_cm(t) < 5.0
    turn = track.line_up_deg(t, 30.0)
    assert turn is not None and turn == pytest.approx(-30.0, abs=1.5)
    assert track.covered_room_cm(t, turn) == RETRACE_MAX_CM


def test_the_line_up_answers_the_middle_of_the_band():
    track = RetraceTrack(nominal())
    t, s = _straight(track, 60)
    t = _pivot(track, t, s, 0.0, 25.0)
    turn = track.line_up_deg(t, 30.0)
    band = [k for k in range(-int(LINE_UP_MAX_DEG), int(LINE_UP_MAX_DEG) + 1)
            if track.covered_room_cm(t, k) > 30.0]
    assert band and turn == pytest.approx((min(band) + max(band)) / 2.0, abs=0.51)


def test_the_line_up_is_bounded_and_honours_also():
    track = RetraceTrack(nominal())
    t, s = _straight(track, 60)
    t = _pivot(track, t, s, 0.0, 50.0)
    assert track.line_up_deg(t, 30.0, max_deg=20.0) is None
    assert track.line_up_deg(t, 30.0, also=lambda turn: False) is None


def test_covered_floor_ages_out():
    track = RetraceTrack(nominal())
    t, s = _straight(track, 40)
    # Standing still keeps the track (no sample moves), but the floor ages.
    assert track.covered_room_cm(t + RETRACE_WINDOW_S + 5.0) == 0.0


@pytest.mark.parametrize("how", ["jump", "gap", "unusable"])
def test_the_cells_clear_with_the_track(how):
    track = RetraceTrack(nominal())
    t, s = _straight(track, 40)
    if how == "jump":
        track.update(t + 0.05, s + retrace.JUMP_M + 0.1, 0.0)
    elif how == "gap":
        track.update(t + retrace.GAP_S + 0.5, s + 0.02, 0.0)
    else:
        track.update(t + 0.05, None, 0.0)
    assert track.covered_room_cm(t + 1.0) == 0.0
    assert track.line_up_deg(t + 1.0, 20.0) is None


def test_one_back_out_never_passes_the_cap():
    track = RetraceTrack(nominal())
    t, s = _straight(track, 120)
    for _ in range(30):                                       # backed 30 cm
        s -= 0.01
        t += 0.05
        track.update(t, s, 0.0)
    assert track.covered_room_cm(t) <= RETRACE_MAX_CM - 30.0 + 0.5


# The quiet CPU time of tests/stamp_reference.py's stamp on the desktop: the
# median of 12 fresh processes (3.248.D, evaluations/update-cost-3248), on an
# i5-10400 under Python 3.14.4. Measure it again (calibrate.py there) when the
# desktop's hardware, the Python version, the footprint or the reference changes.
STAMP_QUIET_MS = 0.61


@pytest.mark.timing
@pytest.mark.skipif(platform.machine() == "aarch64",
                    reason="3.248 criterion 6 is a desktop bar (1 ms median); the Jetson's "
                           "number is the Rover step's (3.385.E fix11)")
def test_criterion_6_the_update_is_cheap():
    """The update costs under 1.64 times the as-built stamp (1.0 / 0.61), which
    is under 1 ms on the quiet desktop (3.248.D's amendment). The 1 ms itself
    is shown by evaluations/update-cost-3248's measure.py and calibrate.py,
    not by each run of this test. A busy
    process on the core's other thread doubles this thread's CPU time (0.61 to
    1.24 ms), as much as a real slowdown would. So each update is timed beside
    a frozen workload that the shared core slows alike, and the ratio is put
    back on the quiet scale. The ratio is taken pair by pair, because the
    thread can change cores half way."""
    track, cells = RetraceTrack(nominal()), {}
    assert track.outline_cm == (stamp_reference.HALF_LENGTH_CM, stamp_reference.HALF_WIDTH_CM), \
        ("the body's footprint is not the reference's: change tests/stamp_reference.py and "
         "recalibrate STAMP_QUIET_MS (evaluations/update-cost-3248/calibrate.py)")
    t = s = x = y = 0.0
    updates, ratios = [], []
    for k in range(400):
        s += 0.01
        t += 0.05
        heading = (k * 0.5) % 360.0
        x += 0.01 * math.cos(math.radians(heading))
        y += 0.01 * math.sin(math.radians(heading))
        a = time.thread_time()
        track.update(t, s, heading)
        b = time.thread_time()
        stamp_reference.stamp(cells, t, x, y, heading)
        c = time.thread_time()
        updates.append(b - a)
        ratios.append((b - a) / (c - b))
    ratio = statistics.median(ratios)
    quiet_ms = ratio * STAMP_QUIET_MS
    said = (f"criterion 6: {quiet_ms:.3f} ms quiet; measured "
            f"{statistics.median(updates) * 1000.0:.3f} ms; {ratio:.3f} times the as-built stamp")
    print(said)
    assert quiet_ms < 1.0, said


# ---- criteria 1-3: the corner, on ground truth -------------------------------

@pytest.fixture(scope="module")
def corner():
    runs, skipped = cs.sweep(line_up=True)
    return runs, skipped


def test_criterion_1_and_3_every_corner_backs_out_without_contact(corner):
    runs, _ = corner
    assert len(runs) == cs.N_STARTS
    assert all(r["refused"] is None for r in runs), [r["refused"] for r in runs if r["refused"]]
    assert min(r["back_cm"] for r in runs) >= cs.BACK_MIN_CM
    assert min(r["escape_gap_cm"] for r in runs) >= cs.G_BAR_CM
    # The line-up undid the turn that brought it in, within a few degrees.
    assert all(abs(r["line_up_deg"] + r["turned_deg"]) <= 4.0 for r in runs), \
        [(r["turned_deg"], r["line_up_deg"]) for r in runs]


def test_criterion_2_never_outside_the_floor_it_truly_covered(corner):
    runs, _ = corner
    assert max(r["outside_cm"] for r in runs) <= cs.OUTSIDE_BAR_CM
    assert cs.OUTSIDE_BAR_CM >= COVER_INSET_CM + 0.5    # the design's own bound


def test_criterion_4_a_reverse_without_line_up_never_turns():
    # The same corner, the REVERSE asked without `line_up` (a person's, until
    # 3.256's D1 had the server ask it for every driver): refused, and the
    # heading is where the turn left it.
    r = cs.run_corner(cs.corner_start(0), line_up=False)
    assert r["refused"] is not None and r["back_cm"] < cs.TODAY_MAX_CM
    assert r["line_up_deg"] == pytest.approx(0.0, abs=0.01)


def test_a_start_with_no_track_is_refused_even_lined_up():
    world = GridWorld(list(cs.LAYOUT), {}, x=4.0, y=2.0, theta=0.0)
    robot = MockRobot(world, render=False)
    safety = SafetyController(robot, 20.0, self_box_cm=cs.ROVER_BOX)
    with pytest.raises(SafetyViolation, match="astern_occluded"):
        safety.check_and_execute("REVERSE", speed=50, duration=1.0, line_up=True)
    assert (world.x, world.y, world.theta) == (4.0, 2.0, 0.0)


def test_without_a_self_box_nothing_changes():
    world = GridWorld(list(cs.LAYOUT), {}, x=4.0, y=2.0, theta=0.0)
    safety = SafetyController(MockRobot(world, render=False), 20.0)
    assert safety._retrace is None and safety._line_up_turn(20.0) is None


def test_line_up_is_never_passed_to_the_body():
    seen = {}

    class _Body(MockRobot):
        def verb_done(self, action, plan, outcome, **kwargs):
            seen.update(kwargs)
            return super().verb_done(action, plan, outcome, **kwargs)

    world = GridWorld(list(cs.LAYOUT), {}, x=4.0, y=2.0, theta=0.0)
    SafetyController(_Body(world, render=False), 20.0).check_and_execute(
        "FORWARD", speed=50, duration=0.5, line_up=True)
    assert "line_up" not in seen


# ---- criterion 5: the brain's controller over HTTP ---------------------------

def test_criterion_5_the_brains_reverse_reaches_the_server_and_backs_out(monkeypatch):
    from control.remote_robot import RemoteRobot
    from tests.conftest import ASGI_BASE_URL
    start = cs.corner_start(3)
    world = GridWorld(list(cs.LAYOUT), {}, x=start["x"], y=start["y"],
                      theta=math.radians(start["yaw0_deg"]))
    built = {}

    def placed(*a, **kw):
        built["robot"] = MockRobot(world, render=False)
        return built["robot"]

    monkeypatch.setattr(server, "get_robot", placed)
    monkeypatch.setenv("ROBOT_LIDAR_SELF_BOX_CM", ",".join(str(v) for v in cs.ROVER_BOX))
    with TestClient(server.create_app(), base_url=ASGI_BASE_URL) as client:
        brain_body = RemoteRobot(ASGI_BASE_URL, client=client)
        brain = SafetyController(brain_body, 20.0)       # the brain's own, as brain/agent.py builds it
        assert brain.defer_astern_occluded and brain.self_box_cm == cs.ROVER_BOX
        x0 = world.x
        for _ in range(12):                                # in, until forward is refused
            try:
                brain.check_and_execute("FORWARD", speed=50, duration=1.0)
            except SafetyViolation:
                break
        assert (world.x - x0) * fs.CELL_CM >= cs.IN_MIN_CM
        brain.check_and_execute("RIGHT", angle=25)
        th, xr, yr = world.theta, world.x, world.y
        # The brain's: passed on by the brain's controller, lined up and backed
        # out by the server.
        brain.check_and_execute("REVERSE", speed=50, duration=1.0)
        back = math.hypot(world.x - xr, world.y - yr) * fs.CELL_CM
        turned = math.degrees((world.theta - th + math.pi) % (2 * math.pi) - math.pi)
    assert back >= cs.BACK_MIN_CM, back
    assert abs(turned) >= 10.0, turned


def test_3256_criterion_6_over_http_a_persons_reverse_lines_up_and_backs_out(monkeypatch):
    # 3.248 pinned that a person's REVERSE never turns (the user's 2026-11-29
    # rule). 3.256 (D1, the user, 2026-11-30: "Let it line up first")
    # reversed it: the twin's tap (speed 50, duration 0.5) after a D-pad turn
    # lines up and backs out, one leg.
    start = cs.corner_start(3)
    world = GridWorld(list(cs.LAYOUT), {}, x=start["x"], y=start["y"],
                      theta=math.radians(start["yaw0_deg"]))
    monkeypatch.setattr(server, "get_robot", lambda *a, **kw: MockRobot(world, render=False))
    monkeypatch.setenv("ROBOT_LIDAR_SELF_BOX_CM", ",".join(str(v) for v in cs.ROVER_BOX))
    with TestClient(server.create_app()) as client:
        for _ in range(12):
            out = client.post("/action", json={"action": "FORWARD", "speed": 50, "duration": 1.0},
                              headers={"x-driver": "twin-dpad"}).json()
            if out.get("executed") is not True:
                break
        client.post("/action", json={"action": "RIGHT", "angle": 25},
                    headers={"x-driver": "twin-dpad"})
        th, x, y = world.theta, world.x, world.y
        out = client.post("/action", json={"action": "REVERSE", "speed": 50, "duration": 0.5},
                          headers={"x-driver": "twin-dpad"}).json()
    assert out.get("executed") is True, out
    assert out["result"].get("legs") is None                 # one leg: not the brain's legs
    assert abs(world.theta - th) > math.radians(5)              # it lined up
    assert math.hypot(world.x - x, world.y - y) * cs.CELL_CM >= 10.0


# ---- review fixes (/code-review on 7bb7774c) ---------------------------------

def test_a_turn_does_not_reset_the_back_out_cap():
    track = RetraceTrack(nominal())
    t, s = _straight(track, 100)
    for _ in range(50):                                       # backed the full cap
        s -= 0.01
        t += 0.05
        track.update(t, s, 0.0)
    assert track.covered_room_cm(t) == 0.0
    t += 0.05
    track.update(t, s, 2.0)                                   # a 2 deg turn sample
    assert track.covered_room_cm(t) == 0.0
    assert track.covered_room_cm(t, -2.0) == 0.0


def _turned_in_corner(seed=3):
    start = cs.corner_start(seed)
    world = GridWorld(list(cs.LAYOUT), {}, x=start["x"], y=start["y"],
                      theta=math.radians(start["yaw0_deg"]))
    robot = MockRobot(world, render=False)
    safety = SafetyController(robot, 20.0, self_box_cm=cs.ROVER_BOX)
    w = fs.SPEED_M_S / WHEEL_RADIUS_M
    for _ in range(int(12.0 / fs.PERIOD_S)):
        l, r, _ = safety.vet_wheel_velocity(w, w)
        robot.set_wheel_velocity(l, r)
        robot.advance(fs.PERIOD_S)
    robot.set_wheel_velocity(0.0, 0.0)
    safety.check_and_execute("RIGHT", angle=25)
    return world, robot, safety


def test_a_refused_line_up_refuses_the_reverse():
    world, robot, safety = _turned_in_corner()
    safety.pivot_scale = lambda omega, scan=None: (0.0, "turn clamped (test)")
    x, y = world.x, world.y
    with pytest.raises(SafetyViolation, match="line-up .* refused"):
        safety.check_and_execute("REVERSE", speed=50, duration=1.0, line_up=True)
    assert (world.x, world.y) == (x, y)


def test_a_superseded_line_up_runs_no_reverse():
    world, robot, safety = _turned_in_corner()
    real = safety._check_and_execute

    def turn_superseded(action, need, line_up=False, **kw):
        if action in ("LEFT", "RIGHT"):
            return {"superseded": True}
        return real(action, need, line_up=line_up, **kw)

    safety._check_and_execute = turn_superseded
    x, y = world.x, world.y
    out = safety.check_and_execute("REVERSE", speed=50, duration=1.0, line_up=True)
    assert out == {"superseded": True} and (world.x, world.y) == (x, y)


@pytest.mark.parametrize("source, lines_up", [
    ("astern_occluded", True), ("retrace", True), ("scan_footprint (retrace)", True),
    ("scan_footprint, aged 80 ms (retrace)", True),
    ("drop (retrace)", False), ("stairs zone (retrace)", False)])
def test_only_the_unseen_rear_lines_up_or_defers(source, lines_up):
    from robot.safety import _rear_unseen_shortfall
    assert _rear_unseen_shortfall(source) is lines_up


# ---- root cause 4: a wall alongside reads ~0 cm astern -----------------------

@pytest.mark.parametrize("gap_cm, near_zero", [(1.5, True), (2.5, True), (4.0, False)])
def test_a_wall_alongside_inside_the_side_margin_reads_zero_astern(gap_cm, near_zero):
    """The test day's `rear clearance=0.0cm (scan_footprint (retrace))`: a
    wall parallel to the flank, inside the corridor's 3 cm side margin, has a
    return just past the rear edge, so the corridor astern reads ~0 although
    a straight reverse never closes on it. It is a source the line-up
    answers (it turns away, and `seen_clear` re-judges the corridor there)."""
    from robot.safety import CORRIDOR_SIDE_MARGIN_CM, _rear_unseen_shortfall
    from tests.rover_geometry import LIDAR_X_M
    side_y = -(RetraceTrack(nominal()).outline_cm[1] + gap_cm)          # the right flank
    ranges = [None] * 720
    for i in range(720):
        a = math.radians(-180.0 + i * 0.5)                      # clockwise-positive, 0 ahead
        dx, dy = math.cos(a), -math.sin(a)                      # body frame, y left
        if dy < -1e-6:
            t = (side_y) / dy                                   # cm from the lidar
            if t > 0 and abs(LIDAR_X_M * 100.0 + t * dx) <= 80.0:
                ranges[i] = t / 100.0

    class _Wall:
        def get_scan(self, max_range_m=None):
            return {"usable": True, "angle_min_deg": -180.0, "angle_increment_deg": 0.5,
                    "range_min_m": 0.02, "range_max_m": 12.0, "ranges_m": list(ranges)}

        def get_wheel_state(self):
            return {"usable": False}

    safety = SafetyController(_Wall(), 20.0, self_box_cm=cs.ROVER_BOX)
    room, source = safety.footprint_clearance(-1, mask_self_box=True)
    assert gap_cm < CORRIDOR_SIDE_MARGIN_CM or not near_zero
    if near_zero:
        assert source == "scan_footprint" and room < 1.0, (room, source)
        assert _rear_unseen_shortfall(f"{source} (retrace)")
    else:
        assert room is None, (room, source)


# ---- review fixes (/code-review on 084b7606) ---------------------------------

def test_turn_scrub_neither_uses_up_nor_renews_the_cap():
    track = RetraceTrack(nominal())
    t, s = _straight(track, 100)
    for k in range(50):                     # a 50 deg pivot whose mean travel drifts back
        s -= 0.0006
        t += 0.05
        track.update(t, s, float(k + 1))
    assert track._backed_m == pytest.approx(0.03, abs=1e-6)      # 3 cm from the peak, not more
    track2 = RetraceTrack(nominal())
    t, s = _straight(track2, 100)
    for _ in range(50):
        s -= 0.01
        t += 0.05
        track2.update(t, s, 0.0)
    for k in range(40):                     # a slow forward arc of 16 cm: not yet RENEW_M
        s += 0.004
        t += 0.05
        track2.update(t, s, float(k + 1))
    assert track2._backed_m == pytest.approx(0.34, abs=1e-6)
    for k in range(20):                     # 8 cm more: past RENEW_M, a new back-out
        s += 0.004
        t += 0.05
        track2.update(t, s, float(k + 41))
    assert track2._backed_m == 0.0


def test_a_clamped_corrective_line_up_is_skipped_and_the_reverse_runs(monkeypatch):
    world, robot, safety = _turned_in_corner()
    # The first line-up (25 deg) lands with room above the bar but under the
    # gain (24 cm); the corrective one (2 deg) would be clamped: skipped, and
    # the REVERSE runs on the room won.
    turns = iter([-25.0, -2.0])
    monkeypatch.setattr(safety, "_line_up_turn", lambda need, gains=(): next(turns, None))
    rooms = iter([(5.0, "retrace"), (24.0, "retrace")])
    monkeypatch.setattr(safety, "reverse_clearance", lambda: next(rooms, None) or (24.0, "retrace"))
    real_ps = safety.pivot_scale

    def clamp_small(omega, scan=None):
        if abs(math.degrees(omega * PIVOT_LOOKAHEAD_S)) < 5.0 and len(calls) > 1:
            return 0.0, "clamped (test)"
        return real_ps(omega, scan)

    monkeypatch.setattr(safety, "pivot_scale", clamp_small)
    calls = []
    real = safety._line_up_for_reverse
    monkeypatch.setattr(safety, "_line_up_for_reverse",
                        lambda need, corrective=False, gains=(): (calls.append(corrective),
                                                               real(need, corrective, gains))[1])
    x, y = world.x, world.y
    safety.check_and_execute("REVERSE", speed=50, duration=0.5, line_up=True)
    assert calls == [False, True]
    assert math.hypot(world.x - x, world.y - y) * fs.CELL_CM > 1.0


@pytest.mark.parametrize("when", ["before", "during"])
def test_a_stop_around_the_line_up_runs_no_reverse_and_raises_nothing(when):
    from robot.interface import VERB_STOP_BASELINE
    world, robot, safety = _turned_in_corner()
    real = safety._check_and_execute

    def turn(action, need, line_up=False, **kw):
        if action in ("LEFT", "RIGHT"):
            if when == "during":
                robot.stop()
            return {"turned_deg": 5.0}
        return real(action, need, line_up=line_up, **kw)

    safety._check_and_execute = turn
    token = VERB_STOP_BASELINE.set(getattr(robot, "stop_count", 0))
    try:
        if when == "before":
            robot.stop()                    # landed after the server's baseline
        x, y = world.x, world.y
        out = safety.check_and_execute("REVERSE", speed=50, duration=1.0, line_up=True)
    finally:
        VERB_STOP_BASELINE.reset(token)
    assert out.get("stopped_short") == "stopped" and out.get("moved_m") == 0.0
    assert (world.x, world.y) == (x, y)


def test_the_cap_renews_after_a_real_forward_and_never_wears_down():
    track = RetraceTrack(nominal())
    t, s = _straight(track, 100)
    for _ in range(10):                     # back 20, turn, forward 25: ten times
        for _ in range(20):
            s -= 0.01
            t += 0.05
            track.update(t, s, 0.0)
        for _ in range(25):
            s += 0.01
            t += 0.05
            track.update(t, s, 0.0)
    assert track._backed_m == 0.0


def test_a_body_with_no_box_does_not_defer_a_seen_wall():
    class _Srv:
        def vets_moves_on_server(self):
            return True

        def get_scan(self, max_range_m=None):
            r = [3.0] * 360
            for a in range(-10, 11):
                r[(0 + a) % 360] = 0.20               # a wall 20 cm astern (index 0 = -180 deg)
            return {"usable": True, "angle_min_deg": -180.0, "angle_increment_deg": 1.0,
                    "range_min_m": 0.02, "range_max_m": 12.0, "ranges_m": r}

        def get_wheel_state(self):
            return {"usable": True}

        def get_depth_grid(self):
            return {"usable": False}

        def lidar_self_box_cm(self):
            return None

        def reverse(self, **kw):
            raise AssertionError("deferred")

        def stop(self):
            return {}

    safety = SafetyController(_Srv(), 20.0)
    assert safety.defer_astern_occluded and safety.self_box_cm is None
    with pytest.raises(SafetyViolation):
        safety.check_and_execute("REVERSE", speed=50, duration=1.0)


# ---- criterion 5's second half: an explore escape through MissionRunner ------

def test_criterion_5_an_explore_escape_through_the_runner_backs_out(monkeypatch):
    """The brain as it runs: `MissionRunner` with the `explore` policy over
    `RemoteRobot` to a real robot server app, wedged in criterion 1's corner
    after a turn. Explore's escape (3.245's rule, untouched) queues its
    REVERSE first; the brain's controller passes it to the server, which
    lines up and backs out."""
    from control.mission_runner import MissionRunner
    from control.remote_robot import RemoteRobot
    from sim.mock_world import MockWorld
    from tests.conftest import ASGI_BASE_URL
    from tests.test_explore import FakeNav
    start = cs.corner_start(3)
    world = GridWorld(list(cs.LAYOUT), {}, x=start["x"], y=start["y"],
                      theta=math.radians(start["yaw0_deg"]))
    body = MockRobot(world, render=False)
    monkeypatch.setattr(server, "get_robot", lambda *a, **kw: body)
    monkeypatch.setenv("ROBOT_LIDAR_SELF_BOX_CM", ",".join(str(v) for v in cs.ROVER_BOX))
    with TestClient(server.create_app(), base_url=ASGI_BASE_URL) as client:
        def act(action, **kw):
            return client.post("/action", json={"action": action, **kw},
                               headers={"x-driver": "brain"}).json()

        x0 = world.x
        for _ in range(12):                                # in, as the brain drives
            if act("FORWARD", speed=50, duration=1.0).get("executed") is not True:
                break
        assert (world.x - x0) * fs.CELL_CM >= cs.IN_MIN_CM
        assert act("RIGHT", angle=25).get("executed") is True
        runner = MissionRunner(RemoteRobot(ASGI_BASE_URL, client=client), target_object="x",
                               policy="explore", navigator=FakeNav(body), world=MockWorld(world),
                               mission_time_limit_s=1200)
        runner.start()
        agent = runner.agent
        assert agent.safety.defer_astern_occluded and agent.safety.self_box_cm == cs.ROVER_BOX
        seen, real = [], agent.safety.check_and_execute

        def spy(action, **kw):
            try:
                out = real(action, **kw)
                seen.append((action, None))
                return out
            except SafetyViolation as e:
                seen.append((action, str(e)))
                raise

        agent.safety.check_and_execute = spy
        th, xr, yr = world.theta, world.x, world.y
        agent._queue_escape("wedged")
        agent._do_pending()                                # the escape's REVERSE
        back = math.hypot(world.x - xr, world.y - yr) * fs.CELL_CM
        turned = math.degrees((world.theta - th + math.pi) % (2 * math.pi) - math.pi)
        runner.stop("test over")
    assert seen and seen[0] == ("REVERSE", None), seen
    assert back >= cs.BACK_MIN_CM, (back, seen)
    assert abs(turned) >= 10.0, turned


def test_a_stop_before_a_refused_line_up_reads_as_stopped():
    world, robot, safety = _turned_in_corner()
    real = safety._check_and_execute

    def turn(action, need, line_up=False, **kw):
        if action in ("LEFT", "RIGHT"):
            robot.stop()                    # a person's
            robot.stop()                    # the refusal's own
            raise SafetyViolation("Blocked RIGHT: stopped after 0.3deg")
        return real(action, need, line_up=line_up, **kw)

    safety._check_and_execute = turn
    out = safety.check_and_execute("REVERSE", speed=50, duration=1.0, line_up=True)
    assert out.get("stopped_short") == "stopped"
