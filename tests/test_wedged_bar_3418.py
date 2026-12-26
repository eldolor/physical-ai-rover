# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_wedged_bar_3418.py -- `wedged()` past the stop distance
(`docs/plans/ros-alignment/3.418-wedged-bar.md`). It read `min_distance_cm`
until 3.370 moved that from 20 to 5 cm, and the trip home's escape went quiet.
"""

import math

import pytest

import brain.dock as docking
from control.mission_runner import DEFAULT_MIN_DISTANCE_CM


class _Safety:
    """What `wedged()` reads: a forward clearance and a bar, boxed in at the sides."""

    def __init__(self, forward, bar=DEFAULT_MIN_DISTANCE_CM):
        self.min_distance_cm = bar
        self._forward = forward

    def forward_clearance(self):
        return self._forward


@pytest.fixture
def no_room(monkeypatch):
    monkeypatch.setattr(docking, "turn_room_cm", lambda safety: -2.0)


@pytest.mark.parametrize("cm, source", [(4.5, "depth_grid"), (6.0, "depth_grid"), (7.5, "scan_footprint"),
                                        (8.7, "scan_footprint")])
def test_the_live_let_go_readings_are_wedged_at_the_shipped_bar(no_room, cm, source):
    # 3.410's 20 live trips read these; at 5 cm only the first was wedged.
    assert docking.wedged(_Safety((cm, source))) is True


@pytest.mark.parametrize("bar", [3.0, 5.0, 20.0, 50.0])
def test_no_stop_distance_takes_the_20_cm_away(no_room, bar):
    assert docking.wedged(_Safety((19.0, "depth_grid"), bar)) is True
    assert docking.wedged(_Safety((21.0, "depth_grid"), bar)) is (bar > 21.0)


@pytest.mark.parametrize("room, near, further", [(-2.0, True, True), (1.9, True, True), (2.1, True, False),
                                                 (9.9, True, False), (10.1, False, False), (None, False, False)])
def test_past_the_stop_distance_only_a_body_that_cannot_turn(monkeypatch, room, near, further):
    # The full 10 cm margin at 20 cm ahead escaped from 142 of 2,920 poses it could spin at.
    monkeypatch.setattr(docking, "turn_room_cm", lambda safety: room)
    assert docking.wedged(_Safety((4.0, "depth_grid"))) is near
    assert docking.wedged(_Safety((12.0, "depth_grid"))) is further


@pytest.mark.parametrize("forward", [(0.0, "ahead_not_observed"), (0.0, "path_not_observed"), (None, "no_scan")])
def test_an_unobserved_way_ahead_is_still_not_wedged(no_room, forward):
    assert docking.wedged(_Safety(forward)) is False


@pytest.mark.parametrize("bar, moves", [(5.0, []), (20.0, ["nudge"])])
def test_a_refused_escape_does_not_creep_on_into_the_dead_end(monkeypatch, bar, moves):
    # Review: with 7 cm ahead and nothing vetting astern, the creep forward
    # would spend the room there is. Under the safety bar it stays (3.228).
    from tests.test_tight_home_3228 import _Body, _Nav, _trip
    monkeypatch.setattr(docking, "turn_room_cm", lambda safety: -2.0)
    nav = _Nav([])
    trip = _trip(_Body(near_m=0.20), nav, bar=bar)
    assert trip.safety.forward_clearance()[0] > 5.0
    trip.step()
    assert trip.escapes == 1 and "escape REVERSE refused" in trip.log[-1]
    assert trip._moves == moves


def test_the_bar_is_what_the_server_asks_of_a_usual_forward():
    """The two are kept apart on purpose, and this fails when they part by
    over 1 cm: re-measure `wedged()` (`tests/wedged_bar_sweep.py`) then."""
    from robot.motion import verb_speed_m_s
    from robot.safety import SafetyController
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    safety = SafetyController(MockRobot(build_world("scaled_house"), render=False), DEFAULT_MIN_DISTANCE_CM)
    need = safety.required_clearance_cm(verb_speed_m_s(50, safety.geometry.step_m))
    assert math.isclose(docking.WEDGED_AHEAD_CM, need, abs_tol=1.0), need


def test_every_live_let_go_reads_wedged(monkeypatch):
    # The 19 recorded let-go readings of the paired live run (criterion 7).
    # `dev` read 8 of its 9 as free, and 3 of those trips never got out.
    import json
    from pathlib import Path
    score = Path(__file__).parents[1] / "evaluations/wedged-bar-3418/score-live.json"
    trips = [t for t in json.loads(score.read_text())["trips"] if t["valid"]]
    assert len(trips) == 19
    for t in trips:
        seen = t["let_go"]
        monkeypatch.setattr(docking, "turn_room_cm", lambda safety: seen["turn_room_cm"])
        reading = (seen["forward_cm"], seen["forward_source"])
        assert docking.wedged(_Safety(reading, seen["bar_cm"])), t["trip"]
    fix = [t for t in trips if t["arm"] == "branch"]
    assert [(t["return"], t["escapes"]) for t in fix] == [("docked", 1)] * 10
    dev = [t for t in trips if t["arm"] == "dev"]
    assert sum(t["return"] == "docked" for t in dev) == 6
    free = [t["return"] for t in dev if not t["let_go"]["wedged"]]
    assert (len(free), free.count("failed")) == (8, 3)
