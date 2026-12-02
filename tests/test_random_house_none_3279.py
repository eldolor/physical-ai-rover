# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.279: `PlainSimHouseSwapper.pick` with no other usable house (found by
3.266 Y5) answered a 500 (`IndexError` from `random.choice([])`); it is a
409 `no_other_house` that changes nothing."""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from robot import factory


def _swapper(current):
    robot = SimpleNamespace(world=SimpleNamespace(map_name=current))
    return factory.PlainSimHouseSwapper(robot, None)


def test_pick_with_only_the_current_house_says_so(monkeypatch):
    monkeypatch.setattr("sim.maps.procthor.usable", lambda: [7, 8, 9])
    with pytest.raises(factory.NoOtherHouse):
        _swapper("procthor:val:7").pick(1)          # the only candidate is the current one


def test_pick_with_no_usable_house_says_so(monkeypatch):
    monkeypatch.setattr("sim.maps.procthor.usable", lambda: [])
    with pytest.raises(factory.NoOtherHouse):
        _swapper("scaled_house").pick(100)


def test_pick_still_never_returns_the_current_house(monkeypatch):
    monkeypatch.setattr("sim.maps.procthor.usable", lambda: [1, 2])
    for _ in range(20):
        assert _swapper("procthor:val:1").pick(2) == "procthor:val:2"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ROBOT_MODE", "sim")
    monkeypatch.setenv("SIM_MAP", "scaled_house")
    for k in ("SIM_MOTOR_BOARD", "WORLD_MODE", "ROBOT_DRIVE", "APP_SHARED_SECRET"):
        monkeypatch.delenv(k, raising=False)
    with TestClient(server.create_app()) as c:
        yield c


def test_the_route_answers_409_and_changes_nothing(client, monkeypatch):
    monkeypatch.setattr("sim.maps.procthor.usable", lambda: [])
    before = client.get("/health").json()["sim_map"]

    def _never(*a, **k):
        raise AssertionError("a refused swap built or loaded a house")

    monkeypatch.setattr(factory.PlainSimHouseSwapper, "build", _never)
    monkeypatch.setattr(factory.PlainSimHouseSwapper, "load", _never)
    r = client.post("/sim/house/random")
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "no_other_house"
    assert client.get("/health").json()["sim_map"] == before
