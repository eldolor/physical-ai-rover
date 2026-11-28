# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.237.E: explore's own moves (the wedged escape's REVERSE, CREEP and
turns, FACE turns) consult the hazard list and never drive the chassis onto
a known low thing. Off (no hazard list) changes nothing.
`docs/plans/ros-alignment/3.237-explore-three-sensors.md`, E."""

import math

from brain import hazards as hz
from brain.explore import ExploreAgent
from brain.memory import MissionMemory
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld
from tests.test_explore import FakeNav

POSE = {"usable": True, "x_m": 2.0, "y_m": 3.0, "heading_deg": 0.0}   # facing -y


def _at(bearing_deg, r_m):
    """A point r_m from POSE's centre on a compass bearing (0 ahead)."""
    b = math.radians(POSE["heading_deg"] + bearing_deg)
    return POSE["x_m"] + r_m * math.sin(b), POSE["y_m"] - r_m * math.cos(b)


def _agent(hazards=True, at=None):
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    agent = ExploreAgent(robot, MissionMemory(mission="m", target_object="x"),
                         navigator=FakeNav(robot), clock=lambda: grid.sim_time,
                         world=MockWorld(grid))
    agent._pose = lambda: dict(POSE)
    sent = []

    def execute(action, **kw):
        sent.append((action, kw.get("angle")))
        return {"executed": action}
    agent.safety.check_and_execute = execute
    agent.robot.get_scan = lambda: {"usable": False}       # no scan: RIGHT is tried first
    if at is not None:
        x, y = at
        zone = {"id": f"{hz.ID_PREFIX}0", "x0": x - hz.HALF_M, "x1": x + hz.HALF_M,
                "y0": y - hz.HALF_M, "y1": y + hz.HALF_M}
        agent._hazard_zones = [zone]
    if hazards:
        agent.hazards = hz.HazardList()
    return agent, sent


def _run_pending(agent, n=20):
    for _ in range(n):
        if not agent._pending:
            break
        agent._do_pending()


def test_off_sends_the_reverse_whatever_lies_astern():
    """No hazard list: the move goes to the safety layer as today."""
    agent, sent = _agent(hazards=False, at=_at(180, 0.30))
    agent._pending = ["REVERSE"]
    _run_pending(agent)
    assert sent == [("REVERSE", None)] and agent.hazard_moves_refused == 0


def test_a_reverse_onto_a_known_hazard_astern_is_refused():
    """val:9's case: the escape reversed into a sock the camera had listed."""
    agent, sent = _agent(at=_at(180, 0.30))
    agent._pending = ["REVERSE"]
    out = agent._do_pending()
    assert out[0] == "REVERSE" and out[1] is False and "known low thing" in out[2]
    assert sent == [] and agent.hazard_moves_refused == 1
    assert any(e["event"] == "hazard_move_refused" for e in agent.events)


def test_a_reverse_away_from_a_hazard_ahead_goes_and_a_forward_onto_it_does_not():
    agent, sent = _agent(at=_at(0, 0.30))
    agent._pending = ["REVERSE", "FORWARD"]
    _run_pending(agent)
    assert sent == [("REVERSE", None)] and agent.hazard_moves_refused == 1


def test_a_refused_reverse_with_the_front_open_drives_out_ahead():
    """3.85's fallback runs on the brain's refusal as on the safety layer's."""
    agent, sent = _agent(at=_at(180, 0.30))
    agent._front_open = lambda: True
    agent._queue_escape("wedged")
    agent._do_pending()
    assert agent._pending[0] == "FORWARD"


def test_an_escape_turn_that_sweeps_a_hazard_tries_the_next_until_one_is_clear():
    """val:3's case: the turn swung a corner into a listed thing. A hazard
    60 deg to the right, 0.32 m out: both quarter turns and a right eighth
    sweep a corner nearer; a left eighth turns the corner away."""
    agent, sent = _agent(at=_at(60, 0.32))
    agent._pending = [("OPEN",)]
    _run_pending(agent)
    assert sent == [("LEFT", 45)], sent
    assert agent.hazard_moves_refused == 3


def test_a_robot_touching_a_hazard_may_still_turn_or_drive_away():
    """Inside the reach already: only moves that bring it nearer are refused."""
    agent, sent = _agent(at=_at(180, 0.20))
    agent._pending = ["FORWARD"]
    _run_pending(agent)
    assert sent == [("FORWARD", None)]


def test_a_persons_zone_is_not_a_hazard_here():
    agent, sent = _agent()
    x, y = _at(180, 0.30)
    agent._hazard_zones = [{"id": "z1", "x0": x - 0.15, "x1": x + 0.15,
                            "y0": y - 0.15, "y1": y + 0.15}]
    agent._pending = ["REVERSE"]
    _run_pending(agent)
    assert sent == [("REVERSE", None)]


def test_a_turn_to_the_target_is_not_gated_but_one_to_an_unseen_patch_is():
    """Review: the floor band may list the target itself, and a refused FACE
    charges its sighting a retry failure; only moves away from the target's
    business are gated."""
    target = _at(90, 1.0)
    agent, sent = _agent(at=_at(60, 0.32))
    agent._pending = [("FACE", target, 90, False, True)]
    agent._do_pending()
    assert sent == [("RIGHT", 90)] and agent.hazard_moves_refused == 0
    agent, sent = _agent(at=_at(60, 0.32))
    agent._pending = [("FACE", target, 90)]
    agent._do_pending()
    assert sent == [] and agent.hazard_moves_refused == 1


def test_a_move_that_plans_nothing_is_not_refused():
    agent, _ = _agent(at=_at(180, 0.30))
    assert agent._onto_hazard("REVERSE", {"speed": 0}) is None
    assert agent._onto_hazard("REVERSE", {}) is not None


def test_a_pose_the_gate_cannot_read_refuses_nothing():
    """Bug pass: a usable pose with no heading must not kill the tick."""
    agent, sent = _agent(at=_at(180, 0.30))
    agent._pose = lambda: {"usable": True, "x_m": 2.0, "y_m": 3.0}
    agent._pending = ["REVERSE"]
    _run_pending(agent)
    assert sent == [("REVERSE", None)]
