# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.325 (Y8 round 3): the small-room clearance and the wedge spot's centre
read the body description --
`docs/plans/ros-alignment/3.325-y8-round3-outline.md`.

* b: each derivation is exactly the old constant on the Rover;
* c: `tests/fixtures/bodies/large` (0.32 x 0.27 m) changes each consumer
  (explore's small-room reach, the spot's centre); a 0.60 m body still
  marks a spot; the spot clears the chassis of every fixture body.
"""
import ast
import logging
import math
from pathlib import Path

import pytest

import brain.explore as E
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


# ---------- c: a larger body changes each consumer ----------

def test_the_large_body_gets_its_own():
    fp = LARGE.footprint
    assert E.small_room_clearance_m(fp) == 0.28


@pytest.mark.parametrize("name,body", BODIES, ids=[n for n, _ in BODIES])
def test_every_fixture_bodys_small_room_clearance_is_live(name, body):
    """Above A3's floor (the half-diagonal + 0.01 m) and below the goal
    clearance, so the small-room goal does something for each."""
    fp = body.footprint
    small = E.small_room_clearance_m(fp)
    assert small >= math.hypot(fp.length_m, fp.width_m) / 2 + E.SMALL_ROOM_BODY_GAP_M
    assert small < E.leave_clearance_m(20.0, fp.length_m)


def _survey_agent(monkeypatch, body):
    from tests.test_small_rooms_3173 import _agent
    monkeypatch.setattr(MockRobot, "describe", lambda self: body)
    return _agent()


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
    leave = E.leave_clearance_m(agent.safety.min_distance_cm, body.footprint.length_m)
    rch = E.reach(m, POSE["x_m"], POSE["y_m"], clearance_m=leave, pass_m=agent.pass_m)
    seen = _spy_reach(monkeypatch)
    agent._small_room_goal(m, POSE, rch, agent.clock())
    assert seen == [want]


def test_a_body_whose_small_room_clearance_reaches_the_goals_has_none(monkeypatch, caplog):
    """Wide and short: 0.39 m against a goal clearance of 0.30 m. Off for
    that body, said once, and no cut is run."""
    import dataclasses
    from tests.test_small_rooms_3173 import POSE, _map
    wide = dataclasses.replace(ROVER, footprint=Footprint(0.20, 0.60))
    agent = _survey_agent(monkeypatch, wide)
    seen = _spy_reach(monkeypatch)
    with caplog.at_level(logging.WARNING, logger=E.logger.name):
        assert agent.small_room_m is None
        assert agent._small_room_goal(_map(), POSE, None, agent.clock()) is None
        assert agent._small_room_goal(_map(), POSE, None, agent.clock() + 10) is None
    assert seen == []
    said = [r for r in caplog.records if "small rooms: off for this body" in r.getMessage()]
    assert len(said) == 1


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
