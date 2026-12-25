# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.325 (Y8 round 3): the small-room clearance and the wedge spot's centre
read the body description --
`docs/plans/ros-alignment/3.325-y8-round3-outline.md`.

* b: each derivation is exactly the old constant on the Rover;
* c: `tests/fixtures/bodies/large` (0.32 x 0.27 m) changes each consumer
  (explore's small-room reach, the spot's centre); a 0.60 m body still
  marks a spot; the spot clears the chassis of every fixture body.

3.423: the small-room cases set the stop distance to 20 cm by name. They prove
the code there and are NOT a measurement at 5 cm: at the shipped 5 cm the goal
is off for every body, which
`test_at_the_configured_stop_distance_no_body_has_a_small_room_goal` pins.
"""
import ast
import logging
import math
from pathlib import Path

import pytest

import brain.explore as E
from robot import wedge_watch as ww
from robot.body import Footprint, describe_file
from sim.mock_robot import MockRobot
from tests.rover_geometry import BODY as ROVER

ROOT = Path(__file__).resolve().parent.parent
LARGE = describe_file(ROOT / "tests/fixtures/bodies/large/body.yaml")
FIXTURES = sorted((ROOT / "tests/fixtures/bodies").rglob("body.yaml"))
BODIES = [("rover", ROVER)] + [(str(p.parent.relative_to(ROOT / "tests/fixtures/bodies")),
                                describe_file(p)) for p in FIXTURES]


# ---------- b: the Rover's numbers, exactly ----------

def test_each_derivation_is_the_old_constant_on_the_rover():
    fp = ROVER.footprint
    assert E.small_room_clearance_m(fp) == 0.25      # SMALL_ROOM_CLEARANCE_M (3.173.B)
    ahead = ww.spot_ahead_m(fp)
    assert ahead == 0.30                             # SPOT_AHEAD_M (3.68 amendment 1)
    assert ww.spot_r_m(fp, ahead) == 0.15
    assert ww.SpotBook(ww.spot_r_m(fp, ahead)).dedupe_m == 0.30   # SPOT_DEDUPE_M (3.83)


# ---------- c: a larger body changes each consumer ----------

def test_the_large_body_gets_its_own():
    fp = LARGE.footprint
    assert E.small_room_clearance_m(fp) == 0.28
    assert ww.spot_ahead_m(fp) == 0.33
    assert ww.spot_r_m(fp, ww.spot_ahead_m(fp)) == 0.15


@pytest.mark.parametrize("length_m", [0.253, 0.32, 0.54, 0.56, 0.60, 1.20])
def test_no_body_is_too_long_for_a_spot(length_m):
    """3.316 kept the centre 0.30 m ahead, so past ~0.54 m no spot fitted
    and the robot server turned spots off. At the body's own ahead every
    body gets a 0.15 m spot."""
    fp = Footprint(length_m, 0.3)
    ahead = ww.spot_ahead_m(fp)
    assert ww.spot_r_m(fp, ahead) == 0.15
    book = ww.SpotBook(ww.spot_r_m(fp, ahead))
    assert book.add(0.0, *ww.spot_ahead(1.0, 1.0, 0.0, ahead)) is not None


@pytest.mark.parametrize("name,body", BODIES, ids=[n for n, _ in BODIES])
def test_the_spot_clears_the_chassis_of_every_body(name, body):
    """The disc must not reach under the robot's own footprint, or the
    robot stands on lethal cells the moment it is marked (3.68 amendment 1;
    `tests/test_wedge_watch.py` checked the Rover only)."""
    fp = body.footprint
    ahead = ww.spot_ahead_m(fp)
    r = ww.spot_r_m(fp, ahead)
    half_len, half_w = fp.length_m / 2, fp.width_m / 2
    nearest = math.hypot(ahead - half_len, 0.0)                # the nose's centre
    corner = math.hypot(ahead - half_len, half_w)
    assert min(nearest, corner) >= r + ww.SPOT_GAP_M - 1e-9


@pytest.mark.parametrize("name,body", BODIES, ids=[n for n, _ in BODIES])
def test_every_fixture_bodys_small_room_clearance_is_live(name, body):
    """Above A3's floor (the half-diagonal + 0.01 m) and fewer cells than an
    ordinary goal's on SLAM's map and the simulator's, so the small-room goal
    does something for each (3.428)."""
    fp = body.footprint
    small = E.small_room_clearance_m(fp)
    assert small >= math.hypot(fp.length_m, fp.width_m) / 2 + E.SMALL_ROOM_BODY_GAP_M
    for res in (0.05, 0.30):
        assert math.ceil(small / res) < E.goal_cells(body, res)


def _survey_agent(monkeypatch, body, **kw):
    from tests.test_small_rooms_3173 import _agent
    monkeypatch.setattr(MockRobot, "describe", lambda self: body)
    return _agent(**kw)


def _spy_reach(monkeypatch):
    seen = []
    real = E.reach

    def spy(*a, **kw):
        seen.append(kw.get("clearance_m", a[3] if len(a) > 3 else None))
        return real(*a, **kw)
    monkeypatch.setattr(E, "reach", spy)
    return seen


@pytest.mark.parametrize("body,want", [(ROVER, 0.25), (LARGE, 0.28)])
def test_the_small_room_reach_is_called_at_the_bodys_clearance(monkeypatch, body, want):
    from tests.test_small_rooms_3173 import POSE, _map
    agent = _survey_agent(monkeypatch, body)
    assert agent.small_room_m == want
    m = _map()
    leave = E.goal_reach_m(body, m["resolution_m"])
    rch = E.reach(m, POSE["x_m"], POSE["y_m"], clearance_m=leave, pass_m=agent.pass_m)
    seen = _spy_reach(monkeypatch)
    agent._small_room_goal(m, POSE, rch, agent.clock())
    assert seen == [want]


def test_a_body_whose_small_room_clearance_reaches_the_goals_has_none(monkeypatch, caplog):
    """Wide and short: 0.39 m against a goal room of 0.33 m, 8 cells of 5 cm
    each. Off, said once, and no cut is run."""
    import dataclasses
    from tests.test_small_rooms_3173 import POSE, _map
    wide = dataclasses.replace(ROVER, footprint=Footprint(0.20, 0.60))
    agent = _survey_agent(monkeypatch, wide)
    assert agent.small_room_m == 0.39 and E.goal_cells(wide, 0.05) == 8
    seen = _spy_reach(monkeypatch)
    with caplog.at_level(logging.WARNING, logger=E.logger.name):
        assert agent._small_room_goal(_map(), POSE, None, agent.clock()) is None
        assert agent._small_room_goal(_map(), POSE, None, agent.clock() + 10) is None
    assert seen == []
    said = [r for r in caplog.records if "small rooms: off on this map" in r.getMessage()]
    assert len(said) == 1


@pytest.mark.parametrize("res", [0.05, 0.30])
@pytest.mark.parametrize("name,body", BODIES, ids=[n for n, _ in BODIES])
def test_at_the_configured_stop_distance_every_body_has_a_small_room_goal(monkeypatch, name, body, res):
    """3.428 amendment 1, the opposite of 3.423's criterion 3: at 3.370's 5 cm
    the goal is on for the Rover and the four fixture bodies, on SLAM's 5 cm
    cells and the simulator's 30, so the cut is run at the body's clearance."""
    from control.mission_runner import DEFAULT_MIN_DISTANCE_CM
    from tests.test_small_rooms_3173 import POSE, _map
    agent = _survey_agent(monkeypatch, body)
    assert agent.safety.min_distance_cm == DEFAULT_MIN_DISTANCE_CM == 5.0
    m = _map() if res == 0.05 else {
        "usable": True, "resolution_m": res, "width": 10, "height": 10,
        "origin_x_m": 0.0, "origin_y_m": 0.0,
        "cells": [E.CELL_OCCUPIED if 0 in (i, j) or 9 in (i, j) else E.CELL_FREE
                  for j in range(10) for i in range(10)]}
    rch = E.reach(m, POSE["x_m"], POSE["y_m"], clearance_m=E.goal_reach_m(body, res), pass_m=agent.pass_m)
    seen = _spy_reach(monkeypatch)
    agent._small_room_goal(m, POSE, rch, agent.clock())
    assert seen == [E.small_room_clearance_m(body.footprint)]


def test_small_rooms_switch_off(monkeypatch):
    """The 3.173 sweeps' "off" (`evaluations/small-rooms-3173/b_*.py`)."""
    from tests.test_small_rooms_3173 import _goal
    agent = _survey_agent(monkeypatch, ROVER)
    monkeypatch.setattr(E, "SMALL_ROOMS", False)
    assert _goal(agent) is None
    monkeypatch.setattr(E, "SMALL_ROOMS", True)
    assert _goal(agent) is not None


def test_the_small_room_reach_takes_the_agents_value_not_a_constant():
    """AST: `_small_room_goal`'s reach call passes a local read from
    `self.small_room_m`, and no module clearance constant is left."""
    tree = ast.parse((ROOT / "brain/explore.py").read_text())
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "_small_room_goal")
    reads = {t.id for n in ast.walk(fn) if isinstance(n, ast.Assign)
             and isinstance(n.value, ast.Attribute) and n.value.attr == "small_room_m"
             for t in n.targets if isinstance(t, ast.Name)}
    calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call)
             and getattr(n.func, "id", None) == "reach"]
    assert len(calls) == 1
    kw = {k.arg: k.value for k in calls[0].keywords}
    assert isinstance(kw.get("clearance_m"), ast.Name) and kw["clearance_m"].id in reads
    assert not hasattr(E, "SMALL_ROOM_CLEARANCE_M")


# ---------- c: the robot server marks at the body's ahead ----------

@pytest.mark.parametrize("body,ahead", [
    (ROVER, 0.30), (LARGE, 0.33),
    (__import__("dataclasses").replace(ROVER, footprint=Footprint(0.60, 0.30)), 0.47)],
    ids=["rover", "large", "long_0.60"])
def test_the_robot_server_marks_the_spot_at_its_bodys_ahead(monkeypatch, body, ahead):
    """The robot stands at the session's start (ROS origin) facing ROS +x:
    the spot is the body's ahead straight ahead, 0.15 m across. A 0.60 m
    body, which 3.316's fixed 0.30 m left with no spot at all, marks one."""
    from fastapi.testclient import TestClient

    import tests.test_wedge_watch as tw
    from robot import server
    from robot.safety import SafetyController
    from tests.test_ros_goals import world_with
    from tests.test_ros_world import FakeTruth
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setattr(server, "description_of", lambda robot: body)
    bridge = tw.KeepoutBridge(start_truth={"x_m": 1.0, "y_m": 1.0, "heading_deg": 90.0})
    world, _ = world_with(truth=FakeTruth(1.0, 1.0, 90.0), bridge=bridge)
    monkeypatch.setattr(server, "get_world", lambda *a, **kw: world)
    monkeypatch.setattr(server, "WedgeWatch", lambda: ww.WedgeWatch(hold_s=0.2))
    monkeypatch.setattr(SafetyController, "vet_wheel_velocity",
                        lambda self, l, r, **kw: (0.0, 0.0, tw.CLAMP) if l + r > 0 else (l, r, None))
    client = TestClient(server.create_app())
    assert client.post("/world/goal", json={"x_m": 3.0, "y_m": 1.0}).json()["accepted"]
    tw.drive_refused(client, 0.5)
    assert tw.wait_for(lambda: bridge.keepout)
    s = bridge.keepout[0]
    assert (s["x_m"], s["y_m"]) == pytest.approx((ahead, 0.0), abs=1e-3)
    assert s["r_m"] == 0.15


def test_a_small_room_clearance_in_the_goals_cells_runs_no_cut(monkeypatch, caplog):
    """Review: reach counts clearances in whole cells. 0.25 x 0.40 m gives
    0.31 m against a goal room of 0.32 m: below it in metres, but both need 7
    cells of 5 cm, so the cut is not run, said once."""
    import dataclasses
    from tests.test_small_rooms_3173 import POSE, _map
    body = dataclasses.replace(ROVER, footprint=Footprint(0.25, 0.40))
    agent = _survey_agent(monkeypatch, body)
    assert agent.small_room_m == 0.31
    assert E.goal_room_m(body) == pytest.approx(0.32) and E.goal_cells(body, 0.05) == 7
    seen = _spy_reach(monkeypatch)
    with caplog.at_level(logging.WARNING, logger=E.logger.name):
        assert agent._small_room_goal(_map(), POSE, None, agent.clock()) is None
        assert agent._small_room_goal(_map(), POSE, None, agent.clock() + 10) is None
    assert seen == []
    assert len([r for r in caplog.records if "small rooms: off on this map" in r.getMessage()]) == 1
