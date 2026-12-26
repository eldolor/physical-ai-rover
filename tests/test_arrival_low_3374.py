# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_arrival_low_3374.py

3.374 (`docs/plans/ros-alignment/3.374-arrival-low-target.md`): arrival on a
target at the lidar's height. On the Rover (2026-12-10, 01:02Z) the running
shoes were centred and over the gate for 32 frames and `arrivals_judged`
stayed 0: their top meets the lidar's plane, so the returns flicker.

Step A: the simulator's lidar-height target (`SIM_LIDAR_GRAZE`), its noise
model, and C1 (the failure reproduces under A0) pinned from the recorded
sweep (`evaluations/arrival-3374/results/`).
"""

import json
import math
import statistics
from pathlib import Path

import pytest

from sim import grid_world
from sim.grid_world import GridWorld
from sim.mock_robot import MockRobot

RESULTS = Path(__file__).resolve().parent.parent / "evaluations" / "arrival-3374" / "results"
ROOM = ["#" * 12] + ["#" + "." * 10 + "#" for _ in range(10)] + ["#" * 12]
TARGET = (8, 5)
AHEAD = 180                      # the scan's beam dead ahead (angle_min -180, 1 deg)
# C1 as recorded (2026-12-12, A0 `graze`, 55 missions): missions centred within
# 0.6 m, and those of them with an arrival judged.
C1_NEAR, C1_JUDGED = 21, 1
# The tall control (A0 `tall`, the same 55 starts): the harness does arrive.
TALL_NEAR, TALL_JUDGED = 22, 18


def _room(height=0.10):
    w = GridWorld(ROOM, {"r": set()}, objects={TARGET: "shoes"},
                  object_heights={"shoes": height})
    w.x, w.y, w.theta = 5.5, 5.5, 0.0       # facing east, the shoes 2.5 cells ahead
    return w, MockRobot(w, render=False)


@pytest.fixture
def graze(monkeypatch):
    monkeypatch.setenv("SIM_LIDAR_GRAZE", "shoes")
    monkeypatch.delenv("SIM_LIDAR_GRAZE_SEED", raising=False)


def _ahead(robot, n):
    return [robot.get_scan()["ranges_m"][AHEAD - 2:AHEAD + 3] for _ in range(n)]


# ---------- the switch ----------

def test_off_unless_named(monkeypatch):
    """No `SIM_LIDAR_GRAZE`: no draw, the scan as before (a low thing under
    every beam), the level row the lidar's plane."""
    monkeypatch.delenv("SIM_LIDAR_GRAZE", raising=False)
    w, r = _room()
    assert w.lidar_beam_solid() is None and w.graze_cells == frozenset()
    assert w.camera_level_cells == w.lidar_solid_cells
    assert TARGET in w.low_cells
    wall = r.get_scan()["ranges_m"][AHEAD]
    assert all(row[2] == wall for row in _ahead(r, 20))


def test_a_grazing_label_stands_at_the_plane(graze):
    """Named, the shoes are not low whatever their height says: solid to the
    body and the planner, under the camera's level row."""
    w, _ = _room(height=0.10)
    assert TARGET not in w.low_cells
    assert TARGET in w.lidar_solid_cells and TARGET in w.solid_cells
    assert w.graze_cells == frozenset({TARGET})
    assert TARGET not in w.camera_level_cells


def test_an_unnamed_label_is_untouched(monkeypatch):
    monkeypatch.setenv("SIM_LIDAR_GRAZE", "red backpack")
    w, _ = _room(height=0.10)
    assert TARGET in w.low_cells and w.graze_cells == frozenset()


# ---------- the noise model ----------

def test_returns_hit_and_miss_scan_to_scan(graze):
    """Over 400 scans the beam ahead reads the shoes on some and the wall
    behind on the rest, near the model's rate (0.5 x 0.7), and the five-beam
    arrival window mixes the two on some scans (an edge)."""
    w, r = _room()
    shoes_m = (TARGET[0] - 5.5) * 0.30 - 0.04       # the lidar 4 cm ahead of centre
    rows = _ahead(r, 400)
    hits = [row[2] is not None and row[2] < 1.0 for row in rows]
    assert all(row[2] is not None for row in rows)
    near = [row[2] for row, h in zip(rows, hits) if h]
    assert near and all(abs(v - shoes_m) < 0.1 for v in near)
    rate = sum(hits) / len(hits)
    want = grid_world.GRAZE_SCAN_P * grid_world.GRAZE_BEAM_P
    assert abs(rate - want) < 0.06, rate
    mixed = sum(1 for row in rows if 0 < sum(v < 1.0 for v in row) < len(row))
    whole_miss = sum(1 for row in rows if all(v > 1.0 for v in row))
    assert mixed > 50 and whole_miss > 150, (mixed, whole_miss)


def test_the_draw_is_seeded(graze, monkeypatch):
    a = _ahead(_room()[1], 50)
    assert _ahead(_room()[1], 50) == a
    monkeypatch.setenv("SIM_LIDAR_GRAZE_SEED", "7")
    assert _ahead(_room()[1], 50) != a


def test_the_depth_row_does_not_range_the_grazing_top(graze):
    """The lens is above the plane: the level row looks over the shoes to the
    wall, on every grid."""
    w, r = _room()
    assert TARGET not in w.camera_level_cells
    w2, r2 = _room()
    w2.objects = {}
    assert r.get_depth_grid()["zones"] == r2.get_depth_grid()["zones"]


def test_the_two_camera_readings_agree_over_the_grazing_top(graze):
    """M3: `get_distance()` and the depth row are the two candidates the
    veto chooses between (review): both look over the shoes to the wall."""
    w, r = _room()
    w2, r2 = _room()
    w2.objects = {}
    assert r.get_distance() == r2.get_distance()


def test_the_camera_sees_the_grazing_target_as_a_tall_thing(graze):
    """A deliberate choice (review): the 12 cm top shows above the floor
    contact, so the target is not gated by the low rule's floor view; it is
    detected close in, where the floor at its centre is out of the frame."""
    w = GridWorld(ROOM, {"r": set()}, objects={(6, 5): "shoes"},
                  object_heights={"shoes": 0.10})
    w.x, w.y, w.theta = 5.5, 5.5, 0.0
    assert not w.floor_in_view(6.5, 5.5)
    assert any(d["label"] == "shoes" for d in w.frame_description()["detections"])


def test_the_fake_lidar_refuses_a_grazing_world(graze):
    """Its caster would read the top steady (review): refused, not wrong."""
    from sim.fake_lidar import world_caster
    with pytest.raises(ValueError, match="SIM_LIDAR_GRAZE"):
        world_caster(_room()[0])


def test_objects_visible_off_empties_the_found_list(monkeypatch):
    """Amendment 1: `SIM_OBJECTS_VISIBLE=off`, the 0.9 m list empty (a real
    camera has none); the detections stay."""
    w = GridWorld(ROOM, {"r": set()}, objects={(7, 5): "red backpack"})
    w.x, w.y, w.theta = 5.5, 5.5, 0.0
    monkeypatch.delenv("SIM_OBJECTS_VISIBLE", raising=False)
    assert w.frame_description()["objects_visible"] == ["red backpack"]
    monkeypatch.setenv("SIM_OBJECTS_VISIBLE", "off")
    frame = w.frame_description()
    assert frame["objects_visible"] == [] and frame["detections"]
    monkeypatch.setenv("SIM_OBJECTS_VISIBLE", " OFF ")
    assert w.frame_description()["objects_visible"] == []
    monkeypatch.setenv("SIM_OBJECTS_VISIBLE", "no")
    with pytest.raises(ValueError, match="SIM_OBJECTS_VISIBLE"):
        w.frame_description()


# ---------- C1, pinned from the recorded sweep ----------

def _rows(name):
    path = RESULTS / f"{name}.jsonl"
    if not path.exists():
        pytest.skip(f"{path.name} not recorded")
    return [json.loads(line) for line in path.open() if line.strip()]


def _sweep():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "sweep3374", RESULTS.parent / "sweep.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_found_comes_only_from_a_judged_arrival():
    """The harness's `found` is arrival's, never the simulator's 0.9 m rule:
    every found row judged an arrival, from perception's sightings."""
    for name in ("A0-graze", "A0-tall"):
        rows = _rows(name)
        assert all(r["sight_from"] == "perception" for r in rows if not r.get("error"))
        assert all(r["arrivals_judged"] >= 1 for r in rows if r.get("outcome") == "found")


def test_c1_the_failure_reproduces_under_a0():
    """C1 as recorded in the plan file (2026-12-12)."""
    s = _sweep().stats(_rows("A0-graze"))
    assert (s["n"], s["errors"]) == (55, 0)
    assert s["centred_near"] == C1_NEAR
    assert s["judged_of_near"] == C1_JUDGED
    assert s["judged_rate_of_near"] <= 0.20


def test_the_tall_control_arrives():
    """A0 on the tall target: the same harness does judge arrivals, so C1's
    count is the grazing top's, not the harness's."""
    s = _sweep().stats(_rows("A0-tall"))
    assert (s["n"], s["errors"]) == (55, 0)
    assert s["judged_of_near"] == TALL_JUDGED and s["centred_near"] == TALL_NEAR


# ---------- 3.374.B: B2-B5, the switch, and 3.365's Thermos findings ----------

from brain.arrival import (APPROACHING, ARRIVAL_BOTTOM_SHARE, ARRIVED,  # noqa: E402
                           RANGE_AGREE, RANGE_BOTTOM, RANGE_FLOOR, ArrivalCheck)
from brain.floor_eye import floor_camera_of, floor_contact  # noqa: E402
from control.brain_config import DEFAULTS, load_brain_config  # noqa: E402

CAMERA = floor_camera_of(DEFAULTS)
W, H = 640.0, 480.0


class _Lidar:
    """A scan: `wall_m` everywhere, and `near` {beam index: range} on top."""

    def __init__(self, wall_m, near=None):
        self.wall_m, self.near = wall_m, dict(near or {})

    def get_scan(self, **_):
        ranges = [self.wall_m] * 360
        for i, r in self.near.items():
            ranges[i] = r
        return {"usable": True, "angle_min_deg": -180.0, "angle_increment_deg": 1.0,
                "ranges_m": ranges}

    def describe(self):
        import types
        return types.SimpleNamespace(lidar=types.SimpleNamespace(x_m=0.0))


def _box_bottom(range_m, tilt=0.0, width=200.0, top=200.0):
    """A centred box whose bottom casts onto the floor `range_m` out."""
    lo, hi = 0.0, H
    for _ in range(60):
        mid = (lo + hi) / 2.0
        hit = floor_contact((W / 2 - width / 2, 0, W / 2 + width / 2, mid), W, H,
                            hfov_deg=CAMERA["hfov_deg"],
                            pitch_down_deg=CAMERA["mount_pitch_deg"] - tilt,
                            height_m=CAMERA["height_m"], ahead_m=CAMERA["ahead_m"],
                            max_range_m=CAMERA["max_range_m"])
        if hit is None or hit[1] > range_m:
            lo = mid
        else:
            hi = mid
    return [W / 2 - width / 2, min(top, hi - 1), W / 2 + width / 2, hi]


def _seen(box, tilt=0.0, bearing=0.0):
    share = (box[2] - box[0]) * (box[3] - box[1]) / (W * H)
    return {"_perception": {"status": "detected", "bearing_deg": bearing, "pan_deg": 0.0,
                            "tilt_deg": tilt, "tilt_known": True, "box": box,
                            "image_size": [W, H], "box_share": round(share, 3)}}


def _check(on=True):
    c = ArrivalCheck()
    c.floor_camera = CAMERA
    c.low_target = on
    return c


AT_BOTTOM = [W / 2 - 150, 250.0, W / 2 + 150, H]     # reaches the bottom edge, share 0.215


def test_b2_bottom_edge_counts_within_the_radius():
    """B2: the shoes' box reaches the frame's bottom; the lidar reads the
    wall behind at 2 m. On: two frames arrive, the range is the nearest floor
    the camera sees. Off: never."""
    on = _check()
    outs = [on.observe(_seen(AT_BOTTOM), _Lidar(2.0)) for _ in range(2)]
    assert outs[-1]["state"] == ARRIVED and outs[-1]["range_from"] == RANGE_BOTTOM
    assert outs[-1]["range_m"] <= on.radius_m
    off = _check(on=False)
    off.floor_camera = None
    assert all(off.observe(_seen(AT_BOTTOM), _Lidar(2.0))["state"] == APPROACHING
               for _ in range(3))


def test_b2_needs_a_box_share_and_a_near_bottom_row():
    sliver = [W / 2 - 5, H - 6, W / 2 + 5, H]
    assert (10 * 6) / (W * H) < ARRIVAL_BOTTOM_SHARE
    # The lidar at 0.5 m: not past the floor contact, so 3.365's stand-in
    # (which takes any box past the lidar) stays out of it.
    c = _check()
    assert c.observe(_seen(sliver), _Lidar(0.5))["streak"] == 0
    # Tilted up 20 deg the frame's bottom row casts past the radius: the
    # bottom edge says nothing about 0.40 m.
    c = _check()
    out = c.observe(_seen(AT_BOTTOM, tilt=20.0), _Lidar(0.5))
    assert out["streak"] == 0 and out["range_from"] != RANGE_BOTTOM


def test_b3_returns_at_the_floor_range_are_the_target_not_an_edge():
    """B3: two of the five beams hit the grazing top at 0.35 m, three pass
    over to the wall at 2 m. Before: the median is the wall. On: the target,
    at 0.35 m."""
    near = {178: 0.35, 181: 0.35}
    box = _box_bottom(0.35)
    off = ArrivalCheck()
    assert off.observe(_seen(box), _Lidar(2.0, near))["streak"] == 0
    on = _check()
    outs = [on.observe(_seen(box), _Lidar(2.0, near)) for _ in range(2)]
    assert outs[-1]["state"] == ARRIVED
    assert outs[-1]["range_from"] == RANGE_AGREE
    assert outs[-1]["range_m"] == pytest.approx(0.35, abs=0.01)


def test_b3_keeps_a_jamb_an_edge():
    """A jamb at 0.6 m beside a target the camera puts at 0.35 m: no return
    agrees with the floor range, so it stays an edge."""
    c = _check()
    out = c.observe(_seen(_box_bottom(0.35)), _Lidar(3.0, {178: 0.6, 179: 0.6}))
    assert out["streak"] == 0 and out["range_from"] == "lidar"


def test_b3_a_return_between_the_target_and_the_wall_is_an_edge():
    """Review: one beam agrees with the floor range (0.35 m), one reads 0.5 m
    -- neither the target nor past it to the wall -- so the window is an
    edge, not the target."""
    c = _check()
    out = c.observe(_seen(_box_bottom(0.35)), _Lidar(2.0, {178: 0.35, 179: 0.35, 181: 0.5}))
    assert out["streak"] == 0 and out["range_from"] != RANGE_AGREE


def test_thermos_2_a_window_with_no_return_is_not_on_the_floor():
    """3.365's Thermos finding 2: every beam of the window missing (glass, a
    dropout) is not "past the floor contact"."""
    c = ArrivalCheck()
    c.floor_camera = CAMERA
    blind = _Lidar(2.0, {i: None for i in range(170, 191)})
    assert c.observe(_seen(_box_bottom(0.35)), blind)["streak"] == 0
    # With a return past it, as 3.365 built it.
    assert c.observe(_seen(_box_bottom(0.35)), _Lidar(2.0))["range_from"] == RANGE_FLOOR


def test_b5_every_judged_frame_logs_its_line(caplog):
    """B5 (C8): one `arrival_frame` line a judged frame, tagged with the
    mission, carrying state, reason, range, its source and the streak."""
    import logging
    c = _check()
    c.mission_fn = lambda: "m-1"
    frames = [_seen(AT_BOTTOM), {"_perception": {"status": "absent"}}, _seen(AT_BOTTOM)]
    with caplog.at_level(logging.INFO, logger="brain.arrival"):
        outs = [c.observe(f, _Lidar(2.0)) for f in frames]
    lines = [json.loads(r.getMessage()[len("arrival_frame "):]) for r in caplog.records
             if r.getMessage().startswith("arrival_frame ")]
    assert len(lines) == len(frames)
    assert all(line["mission"] == "m-1" for line in lines)
    assert [line["state"] for line in lines] == [o["state"] for o in outs]
    assert lines[0]["range_from"] == RANGE_BOTTOM and lines[0]["streak"] == 1
    assert set(lines[0]) >= {"state", "reason", "range_m", "range_from", "streak"}


def test_b5_off_logs_nothing(caplog):
    import logging
    c = _check(on=False)
    with caplog.at_level(logging.INFO, logger="brain.arrival"):
        c.observe(_seen(AT_BOTTOM), _Lidar(2.0))
    assert not [r for r in caplog.records if r.getMessage().startswith("arrival_frame")]


# ---------- B4: close-in ----------

def _closer(arrival, perception_bearing=0.0):
    import types
    from brain.explore import ExploreAgent
    a = ExploreAgent.__new__(ExploreAgent)
    a.sight_from = "perception"
    a.low_target = True
    a.close_ins = 0
    a._close_in_refused = 0
    a._pending = []
    a.arrival = ArrivalCheck()
    a.safety = types.SimpleNamespace(body=types.SimpleNamespace(verbs=types.SimpleNamespace(step_m=0.30)))
    calls = []

    def verb(action, gate=True, **kw):
        calls.append((action, kw))
        return action, True, "done"
    a._verb = verb
    scene = {"_arrival": arrival,
             "_perception": {"status": "detected", "bearing_deg": perception_bearing}}
    return a, scene, calls


def test_b4_close_in_holds_on_a_frame_that_counts():
    a, scene, calls = _closer({"state": APPROACHING, "streak": 1, "range_m": 0.3})
    out = a._close_in(scene, (1.0, 0.0))
    assert out[0] == "WAIT" and calls == []
    a.low_target = False
    a._close_in(scene, (1.0, 0.0))
    assert calls and calls[0][0] == "FORWARD" and "duration" not in calls[0][1]


def test_b4_never_holds_a_streak_already_long_enough():
    """Review: a streak at ARRIVAL_FRAMES that is still `approaching` (its
    stamps do not span ARRIVAL_SPAN_S, a frozen camera) must not hold the
    robot for the rest of the mission."""
    a, scene, calls = _closer({"state": APPROACHING, "streak": 2, "range_m": 0.3})
    assert a._close_in(scene, (1.0, 0.0))[0] != "WAIT" and calls


def test_b4_steps_small_inside_0_6_m():
    from brain.explore import CLOSE_IN_STEP_M
    from robot.motion import verb_speed_m_s
    a, scene, calls = _closer({"state": APPROACHING, "streak": 0, "range_m": 2.0, "floor_m": 0.5})
    a._close_in(scene, (1.0, 0.0))
    action, kw = calls[0]
    assert action == "FORWARD"
    assert verb_speed_m_s(50, 0.30) * kw["duration"] == pytest.approx(CLOSE_IN_STEP_M, abs=0.005)
    assert 0.05 <= CLOSE_IN_STEP_M <= 0.10
    a, scene, calls = _closer({"state": APPROACHING, "streak": 0, "range_m": 1.5})
    a._close_in(scene, (1.0, 0.0))
    assert "duration" not in calls[0][1]               # outside 0.6 m: the full step


# ---------- 3.365's Thermos findings 1, 3, 5 ----------

def _pinner(floor_points, floor_ranged, now=100.0):
    import collections
    from brain.explore import ExploreAgent
    a = ExploreAgent.__new__(ExploreAgent)
    a.floor_camera = CAMERA
    a._floor_sighted = collections.deque(floor_points)
    a._floor_ranged = floor_ranged
    a.clock = lambda: now
    return a


def test_thermos_1_a_lidar_ranged_sighting_far_from_the_pin_is_its_own():
    pts = [(1.0, 1.0, 99.0)] * 10
    assert _pinner(pts, floor_ranged=False)._pinned((3.0, 3.0)) == (3.0, 3.0)
    assert _pinner(pts, floor_ranged=True)._pinned((3.0, 3.0)) == (1.0, 1.0)
    # Near the pin, lidar-ranged: still the pin.
    assert _pinner(pts, floor_ranged=False)._pinned((1.1, 1.0)) == (1.0, 1.0)


def test_thermos_3_old_floor_sightings_age_out():
    from brain.explore import PIN_MAX_AGE_S
    old = [(1.0, 1.0, 0.0)] * 50
    fresh = [(2.0, 2.0, 100.0)] * 5
    a = _pinner(old + fresh, floor_ranged=True, now=100.0)
    assert 100.0 - 0.0 > PIN_MAX_AGE_S
    assert a._pinned((2.0, 2.0)) == (2.0, 2.0)


def test_thermos_5_a_perception_built_outside_perceive_knows_no_tilt():
    from brain.perceive import ABSENT, Perception
    assert Perception(status=ABSENT).as_dict()["tilt_known"] is False


# ---------- the sim's detection boxes ----------

def test_sim_boxes_only_when_asked(monkeypatch):
    monkeypatch.delenv("SIM_LIDAR_GRAZE", raising=False)
    monkeypatch.delenv("SIM_DETECTION_BOX", raising=False)
    w, r = _room(height=0.30)
    frame = r.get_camera_frame()
    assert "image_size" not in frame
    assert all("box" not in d for d in frame["detections"])
    monkeypatch.setenv("SIM_DETECTION_BOX", "on")
    frame = r.get_camera_frame()
    assert frame["image_size"] == [640.0, 480.0]
    (det,) = [d for d in frame["detections"] if d["label"] == "shoes"]
    x1, y1, x2, y2 = det["box"]
    assert 0 <= x1 < x2 <= 640 and 0 <= y1 < y2 <= 480
    monkeypatch.setenv("SIM_DETECTION_BOX", "maybe")
    with pytest.raises(ValueError, match="SIM_DETECTION_BOX"):
        r.get_camera_frame()


def test_sim_box_reaches_the_bottom_edge_up_close(monkeypatch):
    """Nearer than the nearest floor in view, the box's bottom is the frame's
    bottom row; 2.5 cells out it is not. The perception readout carries it."""
    from brain.perceive import FrameReportedPipeline
    monkeypatch.setenv("SIM_DETECTION_BOX", "on")
    w, r = _room(height=0.12)
    w.camera_tilt_deg = -15.0
    far = [d for d in r.get_camera_frame()["detections"] if d["label"] == "shoes"][0]["box"]
    assert far[3] < 480
    w.x = TARGET[0] - 0.55                     # the near face 0.165 m ahead of the centre
    near = [d for d in r.get_camera_frame()["detections"] if d["label"] == "shoes"][0]["box"]
    assert near[3] == 480
    frame = {**r.get_camera_frame(), "tilt_deg": -15.0}
    p = FrameReportedPipeline("shoes").perceive(frame).as_dict()
    assert p["box"][3] == 480 and p["image_size"] == [640.0, 480.0]
    assert p["tilt_deg"] == -15.0 and p["tilt_known"] is True


# ---------- the switch ----------

def test_switch_defaults_and_env(monkeypatch):
    import yaml
    assert DEFAULTS["arrival_low_target"] == "off"
    monkeypatch.delenv("ARRIVAL_LOW_TARGET", raising=False)
    assert load_brain_config()["arrival_low_target"] == "off"
    robot_yaml = Path(__file__).resolve().parent.parent / "config" / "robot.yaml"
    assert yaml.safe_load(robot_yaml.read_text())["brain"]["arrival_low_target"] == "off"
    monkeypatch.setenv("ARRIVAL_LOW_TARGET", "on")
    assert load_brain_config()["arrival_low_target"] == "on"
    monkeypatch.setenv("ARRIVAL_LOW_TARGET", "maybe")
    with pytest.raises(ValueError):
        load_brain_config()


def test_mission_runner_turns_b_on_only_when_asked():
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_world import MockWorld

    class _Nav:
        def set_goal(self, *a):
            return {}

        def get_goal(self):
            return {}

        def cancel_goal(self):
            return {}

    world = build_world("complex_house_hazards")
    robot = MockRobot(world, render=False)
    on = MissionRunner(robot, target_object="shoes", policy="explore", navigator=_Nav(),
                       world=MockWorld(world), arrival_low_target="on", floor_camera=CAMERA)
    off = MissionRunner(robot, target_object="shoes", policy="explore", navigator=_Nav(),
                        world=MockWorld(world))
    assert on.agent.arrival.low_target and on.agent.low_target
    assert on.agent.arrival.floor_camera == CAMERA
    assert on.agent.floor_camera is None              # explore's pinning stays 3.365's
    assert not off.agent.arrival.low_target and not off.agent.low_target
    assert off.agent.arrival.floor_camera is None
    with pytest.raises(ValueError):
        MissionRunner(robot, target_object="shoes", policy="explore", navigator=_Nav(),
                      world=MockWorld(world), arrival_low_target="yes")


# ---------- 3.374.B: C2-C8, pinned from the recorded sweep (2026-12-20) ----------

def _arm(name):
    s = _sweep().stats(_rows(name))
    assert (s["n"], s["errors"]) == (55, 0)
    return s


def test_b_judge_as_recorded():
    """The verdicts recorded in the plan file: C2, C5, C7, C8 met; C3, C4,
    C6 failed. A change to the rows or the judge that flips one fails here."""
    for name in ("A0-graze", "A0-low", "A0-tall", "A2-graze", "A2-low", "A2-tall",
                 "A0-graze-look", "A2-graze-look"):
        _rows(name)                      # skips when a recorded file is missing
    _, verdict = _sweep().judge()
    assert {k: verdict[k] for k in ("C2", "C3", "C4", "C5", "C6", "C7", "C8")} == {
        "C2": True, "C3": False, "C4": False, "C5": True,
        "C6": False, "C7": True, "C8": True}
    assert (verdict["C4_median_s"], verdict["C4_n"]) == (17.6, 33)


def test_c2_arrival_fires_on_graze_and_low():
    g, lo = _arm("A2-graze"), _arm("A2-low")
    assert (g["centred_near"], g["judged_of_near"]) == (21, 19)
    assert (lo["centred_near"], lo["judged_of_near"]) == (14, 14)


def test_c3_found_rates():
    assert (_arm("A0-graze")["found"], _arm("A2-graze")["found"]) == (1, 19)
    assert (_arm("A0-low")["found"], _arm("A2-low")["found"]) == (0, 14)


def test_c5_contacts_fall():
    assert (_arm("A0-graze")["target_contacts"], _arm("A2-graze")["target_contacts"]) == (224, 97)
    assert (_arm("A0-low")["target_contacts"], _arm("A2-low")["target_contacts"]) == (164, 17)


def test_c6_wrong_arrivals():
    assert _arm("A0-graze-look")["wrong_arrival_missions"] == 2
    assert _arm("A2-graze-look")["wrong_arrival_missions"] == 9


def test_c7_tall_unchanged_and_c8_logged():
    assert _arm("A0-tall")["found"] == _arm("A2-tall")["found"] == 18
    for name in ("A2-graze", "A2-low"):
        s = _arm(name)
        assert s["c8_logged_all"] == s["c8_missions"] == s["centred_near"]


def test_brain_server_builds_no_floor_camera_while_its_switches_are_off():
    """3.365's Thermos finding 4: no camera geometry unless a switch reads it,
    and a config without the camera keys still starts with both off."""
    from control import brain_server
    off = {**DEFAULTS, "explore_floor_range": "off", "arrival_low_target": "off"}
    assert brain_server._floor_camera_for(off) is None
    bare = {"explore_floor_range": "off", "arrival_low_target": "off"}
    assert brain_server._floor_camera_for(bare) is None
    for key in ("explore_floor_range", "arrival_low_target"):
        cam = brain_server._floor_camera_for({**off, key: "on"})
        assert cam is not None and cam == floor_camera_of(DEFAULTS)


# ---------- 3.374.C: where C4's seconds go (the diagnosis, 2026-12-26) ----------

def _seconds():
    import importlib.util
    import sys
    if "seconds3374" not in sys.modules:
        path = Path(__file__).resolve().parent.parent / "evaluations" / "arrival-3374" / "seconds.py"
        spec = importlib.util.spec_from_file_location("seconds3374", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["seconds3374"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["seconds3374"]


def test_c_the_diagnosis_as_recorded():
    """The numbers in the plan file: most of the seconds are goals, few are
    close-in turns; the sighting explore uses is the wall behind, the floor
    range on the same frames is the target."""
    path = (Path(__file__).resolve().parent.parent / "evaluations" / "arrival-3374"
            / "results" / "seconds-A2.jsonl")
    traces = [json.loads(line) for line in path.open()]
    assert len(traces) == 33 and all(t["rows_match"] for t in traces)
    s = _seconds()
    out = s.split(traces)
    assert (out["arrived"], out["median_s"], out["over_15_s"]) == (33, 17.6, 18)
    goals = sum(out["spent_s"][k] for k in s.GROUPS[:3])
    assert (round(goals, 1), out["spent_s"]["close-in turns"], out["sum_s"]) == (1769.8, 93.3, 2120.1)
    assert (out["seen_err_median_m"], out["floor_err_median_m"]) == (0.67, 0.02)
    assert (out["approach_goals"], out["approach_goal_err_median_m"]) == (151, 1.2)
    # The band, read again over the same record: the cause stays.
    assert s.band(traces, 6) == {"deg": 6, "median_s": 11.3, "over_15_s": 15, "sum_s": 1697}
    assert s.band(traces, 3)["median_s"] == 15.3      # optimistic: 17.6 as run


def test_c_a_tick_is_put_in_its_group():
    s = _seconds()
    tick = {"detected": True, "range_m": 0.2, "goal": None, "executed": True}
    live = {**tick, "action": "WAIT", "detail": "nav2 active: approach", "goal": "approach"}
    assert s.group_of(live) == s.GROUPS[0]
    assert s.group_of({**live, "range_m": 0.9}) == s.GROUPS[1]
    assert s.group_of({**live, "detected": False}) == s.GROUPS[2]
    assert s.group_of({**tick, "action": "LEFT", "detail": "closing in: x"}) == s.GROUPS[3]
    assert s.group_of({**tick, "action": "WAIT",
                       "detail": "holding for the arrival's next frame"}) == s.GROUPS[4]
    assert s.group_of({**tick, "action": "REVERSE", "detail": "x"}) == s.GROUPS[5]
    # Metres to the nearest point of the target's cell, 0 on it.
    assert s._off((0.45, 0.45), [(1, 1)]) == 0.0
    assert s._off((0.0, 0.45), [(1, 1)]) == pytest.approx(0.3)
    assert s._off(None, [(1, 1)]) is None


def _a3_arm(monkeypatch, seconds, contacts=(0, 0), rerun=True, again=None, tall=None, wrong=None):
    """`judge_c` over a made-up A3 beside B's recorded A2 and A0. `tall`: A3's
    tall finds; `wrong`: its look-alike round's wrong arrivals; `again`: the
    rerun's rows that differ from B's, by (arm, kind, look)."""
    sw = _sweep()
    real = sw.rows_of
    made = {}
    for kind, secs, hits in zip(("graze", "low"), seconds, contacts):
        rows = [dict(r) for r in real("A2", kind)]
        for i, r in enumerate(rows):
            on = i < len(secs)
            r.update(arm="A3", target_contacts=hits if i == 0 else 0, error=None,
                     frames_near=1 if on else 0, arrivals_judged=int(on),
                     outcome="found" if on else "exhausted",
                     first_gate_near_s=100.0 if on else None,
                     first_near_s=100.0 if on else None,
                     first_arrived_s=100.0 + secs[i] if on else None)
        made[("A3", kind, False)] = rows
    if tall is not None:
        made[("A3", "tall", False)] = _found(real("A0", "tall"), tall)
    if wrong is not None:
        made[("A3", "graze", True)] = _wrong(real("A2", "graze", True), wrong)

    def rows_of(arm, kind, look=False, base=sw.RESULTS):
        if arm == "A3":
            return made.get((arm, kind, look))
        if base == sw.RERUN:        # B's own rows, but for what `again` names
            return (again or {}).get((arm, kind, look), real(arm, kind, look)) if rerun else None
        return real(arm, kind, look)
    monkeypatch.setattr(sw, "rows_of", rows_of)
    out = {}
    for arm, kind, look in (("A2", "graze", False), ("A2", "low", False), ("A3", "graze", False),
                            ("A3", "low", False), ("A3", "tall", False), ("A3", "graze", True),
                            ("A0", "tall", False), ("A2", "graze", True)):
        rows = rows_of(arm, kind, look)
        if rows is not None:
            out[sw.name_of(arm, kind, look)] = sw.stats(rows)
    return sw.judge_c(out)


def _found(rows, n):
    return [{**r, "outcome": "found" if i < n else "exhausted"} for i, r in enumerate(rows)]


def _wrong(rows, n):
    return [{**r, "arrived_wrong": int(i < n)} for i, r in enumerate(rows)]


def test_c_the_guards_catch_a_median_that_fell_by_losing_missions(monkeypatch):
    v = _a3_arm(monkeypatch, ([2.0] * 10 + [90.0] * 5, [2.0] * 5), contacts=(97, 17))
    assert v["C4"] is True and v["C4_n"] == 20          # the speed alone passes
    assert v["G1"] is False and v["G4"] is False and v["within_15_s"] == 15
    assert v["G3"] is True
    assert v["C7"] is None and v["G2"] is None          # arms not run: not met


def test_c_the_guards_pass_an_arm_that_is_faster_and_loses_nothing(monkeypatch):
    v = _a3_arm(monkeypatch, ([2.0] * 17, [15.0] * 12), contacts=(98, 0))
    assert all(v[k] is True for k in ("C4", "C2", "G1", "G4"))
    assert v["G3"] is False                              # 98 contacts, A2's 97
    # Amendment 4: without the rerun of B's arms no guard against A2 is met.
    v = _a3_arm(monkeypatch, ([2.0] * 17, [15.0] * 12), rerun=False)
    assert v["C4"] is True and [v[k] for k in ("G1", "G3", "G4")] == [None] * 3


def test_c_the_guards_hold_against_the_rerun_too(monkeypatch):
    """Amendment 4: a guard met on B's rows and not on the rerun is not met."""
    fast = ([2.0] * 17, [2.0] * 12)
    real = _sweep().rows_of
    low = [dict(r) for r in real("A2", "low")]
    # Found: 18 low in the rerun, so A3's 12 is under it less 5 points.
    v = _a3_arm(monkeypatch, fast, again={("A2", "low", False): _found(low, 18)})
    assert v["G1"] is False and v["G3"] is True
    assert v["rerun"]["A2-low"]["found"] == 18           # printed beside the verdict
    # Contacts: none in the rerun, one in A3 (B's A2 has 17).
    clean = [{**r, "target_contacts": 0} for r in low]
    v = _a3_arm(monkeypatch, fast, contacts=(0, 1), again={("A2", "low", False): clean})
    assert v["G3"] is False and v["G1"] is True


def test_c_g4_needs_two_more_than_the_rerun(monkeypatch):
    real = _sweep().rows_of
    low = [dict(r) for r in real("A2", "low")]
    slow = [r for r in low if r["first_arrived_s"] is not None
            and r["first_gate_near_s"] is not None
            and r["first_arrived_s"] - r["first_gate_near_s"] > 15.0]
    for r in slow[:2]:
        r["first_arrived_s"] = r["first_gate_near_s"] + 5.0     # 15 -> 17 within 15 s
    again = {("A2", "low", False): low}
    for n, met in ((18, False), (19, True)):
        v = _a3_arm(monkeypatch, ([2.0] * 17, [2.0] * (n - 17)), again=again)
        assert (v["within_15_s"], v["rerun_within_15_s"], v["G4"]) == (n, 17, met)


def test_c_c7_and_g2_on_made_up_arms(monkeypatch):
    """A3's tall and look-alike arms are not run yet: the bars' two sides."""
    fast = ([2.0] * 17, [2.0] * 12)
    for tall, c7 in ((15, False), (16, True), (20, True), (21, False)):
        assert _a3_arm(monkeypatch, fast, tall=tall)["C7"] is c7, tall
    for wrong, g2 in ((9, True), (10, False)):
        assert _a3_arm(monkeypatch, fast, wrong=wrong)["G2"] is g2, wrong
    real = _sweep().rows_of
    v = _a3_arm(monkeypatch, fast, tall=16, wrong=9, again={
        ("A0", "tall", False): _found(real("A0", "tall"), 20),
        ("A2", "graze", True): _wrong(real("A2", "graze", True), 8)})
    assert v["C7"] is False and v["G2"] is False


def test_c_a_misspelt_flag_runs_nothing(monkeypatch):
    """`--re-run` once meant: write over B's committed rows."""
    sw = _sweep()
    monkeypatch.setattr(sw, "run_arm", lambda *a: pytest.fail("ran"))
    for argv in (["A2", "--re-run"], ["A9"], ["A2", "--kind"], ["A2", "--kind", "lo"]):
        with pytest.raises(SystemExit):
            sw.main(argv)
    ran = []
    monkeypatch.setattr(sw, "run_arm", lambda *a: ran.append(a))
    sw.main(["A2", "--kind", "low", "--look", "--rerun"])
    assert ran == [("A2", "low", True, sw.RERUN)]


def test_c_an_arm_never_writes_over_recorded_rows(monkeypatch, tmp_path):
    """A plain `A2 --kind graze` (the `--rerun` forgotten) stops at once."""
    sw = _sweep()
    monkeypatch.setattr(sw, "Pool", lambda *a, **k: pytest.fail("ran"))
    path = tmp_path / "A2-graze.jsonl"
    path.write_text("kept")
    with pytest.raises(SystemExit):
        sw.run_arm("A2", "graze", base=tmp_path)
    assert path.read_text() == "kept"


def test_c_the_band_skips_a_run_that_never_arrived():
    s = _seconds()
    traces = [json.loads(line) for line in (RESULTS / "seconds-A2.jsonl").open()]
    lost = {**traces[0], "row": {**traces[0]["row"], "first_arrived_s": None}}
    assert s.band(traces + [lost], 6) == s.band(traces, 6)
    assert s.split(traces + [lost])["arrived"] == 33
    assert s.band([lost], 6)["median_s"] is None


def test_c_a_turn_held_by_a_low_thing_ends_stalled_and_is_not_refused():
    """The body's half of A3's stand at val:0 (10.5, 25.5): the lidar does
    not see what holds the corner, so nothing clamps the turn. It comes back
    `stalled`, not refused, at 0 deg and 0.0125 s, however often it is asked."""
    from robot.safety import SafetyController
    w, r = _room()
    w.x = 7.5
    safety = SafetyController(r)
    first = safety.check_and_execute("RIGHT", angle=20)
    assert first["stopped_short"] == "stalled" and 10.0 < w.heading_deg - 90.0 < 20.0
    safety.check_and_execute("RIGHT", angle=20)
    for _ in range(5):
        t, heading = w.sim_time, w.heading_deg
        out = safety.check_and_execute("RIGHT", angle=20)
        assert out["stopped_short"] == "stalled" and w.heading_deg == heading
        assert w.sim_time - t == pytest.approx(0.0125, abs=0.0002)


def test_c_a3_graze_and_low_as_recorded():
    """The two A3 arms run on 2026-12-26: C4, C2 and C5 on them."""
    out = {n: _arm(n) for n in ("A3-graze", "A3-low", "A0-graze", "A0-low")}
    v = _sweep().judge_c(out)
    assert (v["C4"], v["C4_median_s"], v["C4_n"], v["within_15_s"]) == (True, 1.9, 34, 32)
    assert v["C2"] is True and v["C5"] is True and v["F1"] is False
    assert [(out[n]["judged_of_near"], out[n]["centred_near"], out[n]["found"],
             out[n]["target_contacts"]) for n in ("A3-graze", "A3-low")] == [
        (20, 21, 20, 8), (14, 14, 14, 0)]
    # The two missions that stand still (one start, both kinds): the only
    # capped ones, and in A3's rows.
    sw = _sweep()
    a2, a3 = ([r for k in ("graze", "low") for r in _rows(f"{a}-{k}")] for a in ("A2", "A3"))
    assert [(r["house"], r["x"], r["y"], r["ticks"]) for r in a3 if r["capped"]] == [
        ("procthor:val:0", 10.5, 25.5, 5000)] * 2
    assert not any(r["capped"] for r in a2)
    # Within 0.6 m and never arrived, graze then low.
    assert [sum(r["first_gate_near_s"] is not None and r["first_arrived_s"] is None
                for r in rows if r["kind"] == k)
            for rows in (a2, a3) for k in ("graze", "low")] == [7, 3, 2, 2]
    # The starts that arrive in both arms, against B's rows.
    old, new = sw.gate_seconds(a2), sw.gate_seconds(a3)
    pairs = old.keys() & new.keys()
    assert (len(pairs), len(old.keys() - pairs), len(new.keys() - pairs)) == (27, 6, 7)
    assert [round(statistics.median(d[k] for k in pairs), 1) for d in (old, new)] == [15.3, 2.0]
