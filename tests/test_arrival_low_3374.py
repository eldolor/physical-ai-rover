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
