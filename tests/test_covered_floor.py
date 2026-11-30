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
import statistics
import time

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from robot import retrace
from robot.retrace import (COVER_INSET_CM, LINE_UP_MAX_DEG, RETRACE_MAX_CM, RETRACE_WINDOW_S,
                           RetraceTrack)
from robot.safety import FOOTPRINT_LENGTH_M, FOOTPRINT_WIDTH_M, SafetyController, SafetyViolation
from sim.grid_world import GridWorld
from sim.mock_robot import MockRobot
from tests import covered_floor_sweep as cs
from tests import footprint_sweep as fs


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
    assert retrace.OUTLINE_HALF_LENGTH_CM == pytest.approx(FOOTPRINT_LENGTH_M * 50.0)
    assert retrace.OUTLINE_HALF_WIDTH_CM == pytest.approx(FOOTPRINT_WIDTH_M * 50.0)


def test_no_track_no_covered_room():
    track = RetraceTrack()
    assert track.covered_room_cm(0.0) == 0.0
    assert track.line_up_deg(0.0, 20.0) is None


def test_a_start_covers_only_the_floor_under_the_body():
    # The body has been nowhere yet: nothing behind it is known.
    track = RetraceTrack()
    track.update(0.0, 0.0, 0.0)
    assert track.covered_room_cm(0.0) == 0.0


def test_a_straight_track_gives_its_length_back_capped():
    track = RetraceTrack()
    t, _ = _straight(track, 30)
    assert track.covered_room_cm(t) == pytest.approx(30.0, abs=2.5)
    track = RetraceTrack()
    t, _ = _straight(track, 120)
    assert track.covered_room_cm(t) == RETRACE_MAX_CM


def test_a_turn_empties_the_straight_room_and_the_line_up_finds_the_way_back():
    track = RetraceTrack()
    t, s = _straight(track, 60)
    t = _pivot(track, t, s, 0.0, 30.0)
    assert track.covered_room_cm(t) < 5.0
    turn = track.line_up_deg(t, 30.0)
    assert turn is not None and turn == pytest.approx(-30.0, abs=1.5)
    assert track.covered_room_cm(t, turn) == RETRACE_MAX_CM


def test_the_line_up_answers_the_middle_of_the_band():
    track = RetraceTrack()
    t, s = _straight(track, 60)
    t = _pivot(track, t, s, 0.0, 25.0)
    turn = track.line_up_deg(t, 30.0)
    band = [k for k in range(-int(LINE_UP_MAX_DEG), int(LINE_UP_MAX_DEG) + 1)
            if track.covered_room_cm(t, k) > 30.0]
    assert band and turn == pytest.approx((min(band) + max(band)) / 2.0, abs=0.51)


def test_the_line_up_is_bounded_and_honours_also():
    track = RetraceTrack()
    t, s = _straight(track, 60)
    t = _pivot(track, t, s, 0.0, 50.0)
    assert track.line_up_deg(t, 30.0, max_deg=20.0) is None
    assert track.line_up_deg(t, 30.0, also=lambda turn: False) is None


def test_covered_floor_ages_out():
    track = RetraceTrack()
    t, s = _straight(track, 40)
    # Standing still keeps the track (no sample moves), but the floor ages.
    assert track.covered_room_cm(t + RETRACE_WINDOW_S + 5.0) == 0.0


@pytest.mark.parametrize("how", ["jump", "gap", "unusable"])
def test_the_cells_clear_with_the_track(how):
    track = RetraceTrack()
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
    track = RetraceTrack()
    t, s = _straight(track, 120)
    for _ in range(30):                                       # backed 30 cm
        s -= 0.01
        t += 0.05
        track.update(t, s, 0.0)
    assert track.covered_room_cm(t) <= RETRACE_MAX_CM - 30.0 + 0.5


def test_criterion_6_the_update_is_cheap():
    track = RetraceTrack()
    t, s, times = 0.0, 0.0, []
    for k in range(400):
        s += 0.01
        t += 0.05
        a = time.perf_counter()
        track.update(t, s, (k * 0.5) % 360.0)
        times.append(time.perf_counter() - a)
    assert statistics.median(times) * 1000.0 < 1.0, statistics.median(times)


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


def test_criterion_4_a_persons_reverse_never_turns():
    # The same corner, the REVERSE asked as a person asks it: refused, and
    # the heading is where the turn left it.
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


def test_criterion_4_over_http_a_persons_reverse_never_turns(monkeypatch):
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
        out = client.post("/action", json={"action": "REVERSE", "speed": 50, "duration": 1.0},
                          headers={"x-driver": "twin-dpad"}).json()
    assert out.get("executed") is not True
    assert (world.theta, world.x, world.y) == (th, x, y)
