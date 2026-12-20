# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_floor_target_3365.py

3.365 (`docs/plans/ros-alignment/3.365-floor-target-range.md`): a target
under the lidar's plane, ranged by the camera's floor contact, its sightings
pinned to one estimate, and its arrival judged on that range. The 12-09
running-shoes mission on the Rover sent 11 approach goals over about 4 m,
each ranged by the lidar on whatever stood behind the shoes.
"""

import collections
import math
import types

import pytest

from brain.arrival import APPROACHING, ARRIVED, FLOOR_PAST_M, ArrivalCheck
from brain.explore import ExploreAgent, SUPPORT_M
from brain.floor_eye import floor_camera_of, floor_contact, target_floor_range
from control.brain_config import DEFAULTS, load_brain_config

CAMERA = floor_camera_of(DEFAULTS)
_BODY = types.SimpleNamespace(lidar=types.SimpleNamespace(x_m=0.0))
W, H = 640.0, 480.0


def _box_at(range_m, width=40.0):
    """A centred box whose bottom edge casts onto the floor `range_m` from the
    robot's centre (searched on the camera's own geometry)."""
    lo, hi = 0.0, H
    for _ in range(60):
        mid = (lo + hi) / 2.0
        hit = floor_contact((W / 2 - width / 2, mid - 30, W / 2 + width / 2, mid), W, H,
                            hfov_deg=CAMERA["hfov_deg"], pitch_down_deg=CAMERA["mount_pitch_deg"],
                            height_m=CAMERA["height_m"], ahead_m=CAMERA["ahead_m"],
                            max_range_m=CAMERA["max_range_m"])
        if hit is None or hit[1] > range_m:
            lo = mid
        else:
            hi = mid
    return [W / 2 - width / 2, hi - 30, W / 2 + width / 2, hi]


def _perception(range_m, **kw):
    return {"status": "detected", "bearing_deg": 0.0, "pan_deg": 0.0, "tilt_deg": 0.0,
            "box": _box_at(range_m), "image_size": [W, H], **kw}


def _scan(range_m):
    """A full circle of returns at `range_m` (the wall behind the target)."""
    return {"usable": True, "angle_min_deg": -180.0, "angle_increment_deg": 1.0,
            "ranges_m": [range_m] * 360}


# ---------- the floor contact of perception's box ----------

def test_target_floor_range_reads_the_box_bottom():
    assert target_floor_range(_perception(1.0), CAMERA) == pytest.approx(1.0, abs=0.01)
    assert target_floor_range(_perception(0.4), CAMERA) == pytest.approx(0.4, abs=0.01)


def test_target_floor_range_none_without_a_box_or_past_reach():
    assert target_floor_range({"status": "detected"}, CAMERA) is None
    assert target_floor_range({"box": [0, 0, 10, 10], "image_size": None}, CAMERA) is None
    # A box whose bottom sits at the horizon meets no floor.
    assert target_floor_range({"box": [300, 0, 340, 10], "image_size": [W, H]}, CAMERA) is None


def test_tilt_up_moves_the_contact_out():
    """The frame's tilt (up positive) is the camera's pitch less the mount's:
    the same pixel lies further out when the camera looks up."""
    level = target_floor_range(_perception(0.8), CAMERA)
    up = target_floor_range({**_perception(0.8), "tilt_deg": 5.0}, CAMERA)
    assert up > level


# ---------- explore: the range of a sighting ----------

class _Robot:
    def __init__(self, wall_m):
        self.wall_m = wall_m

    def get_scan(self, **_):
        return _scan(self.wall_m)


def _agent(wall_m, *, floor_on, hit):
    a = ExploreAgent.__new__(ExploreAgent)
    a.robot = _Robot(wall_m)
    a.safety = types.SimpleNamespace(body=_BODY)
    a.floor_camera = CAMERA if floor_on else None
    a.sight_from = "frame"
    a._scene = {}
    a._sighted_by_local = False
    a._floor_ranged = False
    a._pose = lambda: {"usable": True, "x_m": 0.0, "y_m": 0.0, "heading_deg": 90.0}
    a._pan = lambda: 0.0
    a._hits = lambda frame: [hit]
    return a


def test_sighting_takes_the_floor_contact_over_the_wall_behind():
    """The 12-09 failure: the lidar at the shoes' bearing reads the wall 3 m
    out; the floor contact says 1.0 m. On: 1.0 m. Off: 3 m, as before."""
    hit = {"label": "shoes", "bearing_deg": 0.0, "floor_range_m": 1.0}
    on = _agent(3.0, floor_on=True, hit=hit)._sighting_now({})
    off = _agent(3.0, floor_on=False, hit=hit)._sighting_now({})
    assert math.hypot(*on) == pytest.approx(1.0, abs=0.02)
    assert math.hypot(*off) == pytest.approx(3.0, abs=0.05)


def test_sighting_keeps_a_shorter_lidar_range():
    """Something in front of the target: the lidar's shorter range stands, and
    the sighting is not counted as floor-ranged."""
    a = _agent(0.6, floor_on=True, hit={"label": "shoes", "bearing_deg": 0.0, "floor_range_m": 1.2})
    p = a._sighting_now({})
    assert math.hypot(*p) == pytest.approx(0.6, abs=0.02)
    assert a._floor_ranged is False


def test_sighting_ranges_from_perception_on_the_rover():
    a = _agent(3.0, floor_on=True, hit={"bearing_deg": 0.0})
    a.sight_from = "perception"
    a._scene = {"_perception": _perception(0.9)}
    assert math.hypot(*a._sighting_now({})) == pytest.approx(0.9, abs=0.02)
    a._sighted_by_local = True          # the local VLM's yes has no box
    assert math.hypot(*a._sighting_now({})) == pytest.approx(3.0, abs=0.05)


# ---------- explore: one pinned estimate ----------

def _pin_agent(points, floor_points=()):
    a = ExploreAgent.__new__(ExploreAgent)
    a.floor_camera = CAMERA
    a._sighted = collections.deque(points)
    a._floor_sighted = collections.deque(floor_points)
    # 3.374.B: `_pinned` reads the clock (old sightings age out) and whether
    # this tick's sighting was floor-ranged (a lidar-ranged one far from the
    # pin is its own). Each sighting asked about here is a floor-ranged one.
    a.clock = lambda: 0.0
    a._floor_ranged = True
    return a


def test_pinned_is_the_median_of_the_best_supported_cluster():
    cluster = [(1.0, 1.0), (1.1, 0.9), (0.9, 1.05), (1.05, 1.1)]
    stray = [(4.0, -1.0), (2.5, 0.5)]
    pts = cluster[:2] + stray[:1] + cluster[2:] + stray[1:]
    a = _pin_agent(pts, pts)
    x, y = a._pinned((2.5, 0.5))
    assert math.hypot(x - 1.0, y - 1.0) < SUPPORT_M / 2


def test_pinned_prefers_floor_ranged_sightings():
    """Lidar sightings past the camera's reach (the wall behind) outnumber the
    floor-ranged ones; once any floor-ranged sighting exists, only those count."""
    wall = [(3.0, 0.0)] * 10
    floor = [(1.0, 0.0), (1.05, 0.02)]
    a = _pin_agent(wall + floor, floor)
    x, y = a._pinned((1.05, 0.02))
    assert x == pytest.approx(1.025, abs=0.01)


def test_pinned_without_floor_sightings_is_the_sighting_itself():
    """A tall or moved target ranged by the lidar alone keeps today's
    behaviour: no pin (review)."""
    a = _pin_agent([(1.0, 1.0)] * 50)
    assert a._pinned((3.0, 3.0)) == (3.0, 3.0)


def test_keeps_approach_counts_floor_sightings_only():
    """The lidar's 30 wall-behind sightings at W must not keep an approach to
    W against the floor-pinned place F (review)."""
    a = _pin_agent([(3.0, 0.0)] * 30 + [(1.0, 0.0)] * 5, [(1.0, 0.0)] * 5)
    a._goal = {"kind": "approach", "target": (3.0, 0.0)}
    assert a._keeps_approach(1.0, 0.0) is False
    a.floor_camera = None                       # off: 3.213.B as before
    assert a._keeps_approach(1.0, 0.0) is True


def test_pinned_off_is_the_sighting_itself():
    a = _pin_agent([(1.0, 1.0)] * 5)
    a.floor_camera = None
    assert a._pinned((3.0, 3.0)) == (3.0, 3.0)


# ---------- arrival on a floor target ----------

class _ScanRobot:
    def __init__(self, wall_m):
        self.wall_m = wall_m

    def get_scan(self):
        return _scan(self.wall_m)

    def describe(self):
        return _BODY


def _judge(check, robot, scene, n):
    out = None
    for _ in range(n):
        out = check.observe(scene, robot)
    return out


def test_arrival_judged_on_the_floor_contact_when_the_lidar_reads_past():
    check = ArrivalCheck()
    check.floor_camera = CAMERA
    out = _judge(check, _ScanRobot(2.0), {"_perception": _perception(0.35)}, 2)
    assert out["state"] == ARRIVED
    assert out["range_from"] == "floor"
    assert out["range_m"] == pytest.approx(0.35, abs=0.02)


def test_arrival_off_reads_the_lidar_as_before():
    check = ArrivalCheck()
    out = _judge(check, _ScanRobot(2.0), {"_perception": _perception(0.35)}, 3)
    assert out["state"] == APPROACHING


def test_arrival_keeps_the_edge_guard_on_a_jamb():
    """Half the window on a jamb at 0.6 m, half through to 3 m: an edge, and
    the floor contact does not clear it (review)."""
    check = ArrivalCheck()
    check.floor_camera = CAMERA

    class _Jamb(_ScanRobot):
        def get_scan(self):
            ranges = [3.0] * 360
            for i in range(180 - 10, 180):     # bearings -10..-1 deg on the jamb
                ranges[i] = 0.6
            return {"usable": True, "angle_min_deg": -180.0, "angle_increment_deg": 1.0,
                    "ranges_m": ranges}
    out = _judge(check, _Jamb(0.0), {"_perception": _perception(0.35)}, 3)
    assert out["state"] == APPROACHING
    assert "range_from" not in out


def test_unknown_tilt_is_no_range():
    p = _perception(0.8)
    p.pop("tilt_deg")
    assert target_floor_range(p, CAMERA) is None
    # The Rover with the gimbal off and no commanded tilt: the frame has no
    # tilt, perception reads 0.0 and says it did not know.
    assert target_floor_range({**_perception(0.8), "tilt_known": False}, CAMERA) is None


def test_perception_says_whether_the_frame_carried_a_tilt():
    from brain.perceive import ABSENT, Perception, PerceptionPipeline
    pipe = PerceptionPipeline.__new__(PerceptionPipeline)
    pipe._busy = __import__("threading").Lock()
    pipe._busy_since = None
    pipe._perceive_counted = lambda frame: Perception(status=ABSENT)
    assert pipe.perceive({"pan_deg": 0.0}).as_dict()["tilt_known"] is False
    assert pipe.perceive({"pan_deg": 0.0, "tilt_deg": -10.0}).as_dict()["tilt_known"] is True


def test_arrival_keeps_the_lidar_when_it_agrees():
    """The lidar within FLOOR_PAST_M of the floor contact sees the target
    itself (a tall one on the floor): its range is the one judged."""
    check = ArrivalCheck()
    check.floor_camera = CAMERA
    out = _judge(check, _ScanRobot(0.35 + FLOOR_PAST_M - 0.05), {"_perception": _perception(0.35)}, 2)
    assert "range_from" not in out
    assert out["state"] == APPROACHING          # 0.6 m by the lidar: not yet within 0.40


# ---------- config ----------

def test_config_key_defaults_off_and_takes_the_env(monkeypatch):
    assert DEFAULTS["explore_floor_range"] == "off"
    monkeypatch.setenv("EXPLORE_FLOOR_RANGE", "on")
    assert load_brain_config()["explore_floor_range"] == "on"
    monkeypatch.setenv("EXPLORE_FLOOR_RANGE", "maybe")
    with pytest.raises(ValueError):
        load_brain_config()


# ---------- the simulator's stand-in ----------

def test_sim_floor_range_only_when_set(monkeypatch):
    from sim.maps import build_world
    monkeypatch.delenv("SIM_FLOOR_RANGE_SIGMA", raising=False)
    world = build_world("complex_house_hazards")
    assert world._floor_range_m(1.0) is None
    monkeypatch.setenv("SIM_FLOOR_RANGE_SIGMA", "0.15")
    world = build_world("complex_house_hazards")
    vals = [world._floor_range_m(1.0) for _ in range(200)]
    assert 0.9 < sum(vals) / len(vals) < 1.1
    assert world._floor_range_m(2.5) is None          # past the camera's floor reach
    from sim.grid_world import FLOOR_RANGE_REACH_M
    assert FLOOR_RANGE_REACH_M == DEFAULTS["hazard_camera_max_range_m"]
    # Seeded: a fresh world draws the same stream.
    again = build_world("complex_house_hazards")
    assert [again._floor_range_m(1.0) for _ in range(5)] == vals[:5]


def test_mission_runner_sets_the_geometry_when_on():
    """MissionRunner hands explore and its arrival the camera's geometry only
    when the switch is on."""
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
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
                       world=MockWorld(world), explore_floor_range="on")
    off = MissionRunner(robot, target_object="shoes", policy="explore", navigator=_Nav(),
                        world=MockWorld(world))
    assert on.agent.floor_camera == CAMERA
    assert off.agent.floor_camera is None
    with pytest.raises(ValueError):
        MissionRunner(robot, target_object="shoes", policy="explore", navigator=_Nav(),
                      world=MockWorld(world), explore_floor_range="yes")


def test_sim_floor_range_refuses_a_malformed_sigma(monkeypatch):
    from sim.maps import build_world
    monkeypatch.setenv("SIM_FLOOR_RANGE_SIGMA", "0.1x")
    with pytest.raises(ValueError, match="SIM_FLOOR_RANGE_SIGMA"):
        build_world("complex_house_hazards")._floor_range_m(1.0)
