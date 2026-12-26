# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_keepout_wiring_3230d.py -- 3.230.D-wire: the brain's switch for a
held mark kept with the map (`docs/plans/ros-alignment/3.230-mat-edge-stuck.md`,
"Owed while 3.263 fences these files").

* `explore_held_keep` (env `EXPLORE_HELD_KEEP`), off, acts only under
  `explore_held`;
* `MissionRunner(explore_held_keep=)` sets the agent's `held_keep`;
* the brain server gives such a mission's agent its `held_sink`: the map's
  store, the reach explore passes, the known dock and the body's clearance.

The mark, the store and the sweeps are `tests/test_keepout_3230d.py`'s.
"""
import time
import types

import pytest
import tests.rover_geometry as rg
from fastapi.testclient import TestClient

from control import nogo_store
from control.brain_config import load_brain_config
from control.mission_runner import MissionRunner
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld
from tests import test_no_go as tng
from tests.test_body_leftovers_3312 import OTHER
from tests.test_keepout_3230d import FRAME, FramedWorld, PostNav
from tests.test_no_go import zoned_server  # noqa: F401 -- a fixture
from world import nogo


# ---------------- the key ----------------

def test_the_key_ships_off_and_the_env_sets_it(monkeypatch):
    monkeypatch.delenv("EXPLORE_HELD_KEEP", raising=False)
    assert load_brain_config()["explore_held_keep"] == "off"
    monkeypatch.setenv("EXPLORE_HELD_KEEP", " ON ")
    assert load_brain_config()["explore_held_keep"] == "on"
    monkeypatch.setenv("EXPLORE_HELD_KEEP", "maybe")
    with pytest.raises(ValueError, match="explore_held_keep"):
        load_brain_config()


def test_a_bare_yaml_on_reads_as_on(tmp_path, monkeypatch):
    monkeypatch.delenv("EXPLORE_HELD_KEEP", raising=False)
    p = tmp_path / "robot.yaml"
    for bare, want in (("on", "on"), ("off", "off")):
        p.write_text(f"brain:\n  explore_held_keep: {bare}\n")
        assert load_brain_config(str(p))["explore_held_keep"] == want


# ---------------- the runner ----------------

def _runner(**kw):
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    return MissionRunner(robot, policy="explore", navigator=PostNav(robot), world=FramedWorld(grid),
                         clock=lambda: grid.sim_time, idle=robot.pass_time, job="survey", **kw)


@pytest.mark.parametrize("held, keep, want", [
    ("on", "on", True), ("on", "off", False), ("off", "on", False), ("off", "off", False)])
def test_the_runner_sets_held_keep_only_under_explore_held(held, keep, want):
    r = _runner(explore_held=held, explore_held_keep=keep)
    assert r.agent.held_keep is want and r.explore_held_keep == ("on" if want else "off")
    assert r.agent.held_on is (held == "on") and r.agent.held_sink is None


def test_the_runner_defaults_to_off_and_refuses_another_value():
    assert _runner(explore_held="on").agent.held_keep is False
    with pytest.raises(ValueError, match="explore_held_keep"):
        _runner(explore_held="on", explore_held_keep="maybe")


# ---------------- the brain server ----------------

class _DockWorld(FramedWorld):
    """FramedWorld whose pose carries the saved map's dock, as RosWorld's does."""
    dock = None

    def get_pose(self):
        p = super().get_pose()
        if p.get("usable") and self.dock:
            p["dock"] = dict(self.dock)
        return p


@pytest.fixture
def start(tmp_path, monkeypatch):
    """Starts a survey through POST /mission/start; yields the store and the
    runner the brain server built, with nav2 stood in for."""
    monkeypatch.setenv("NOGO_DIR", str(tmp_path / "nogo"))
    monkeypatch.setenv("INVENTORY_DIR", str(tmp_path / "inventory"))    # the reports go beside it
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setattr(nogo_store, "_DEFAULT", None)
    from control import brain_server
    clients = []

    def go(held="on", keep="on", dock=None, body=None, tick=True):
        monkeypatch.setenv("EXPLORE_HELD", held)
        monkeypatch.setenv("EXPLORE_HELD_KEEP", keep)
        grid = build_world("scaled_house")
        robot = MockRobot(grid, render=False)
        if body is not None:
            monkeypatch.setattr(robot, "describe", lambda: body)
        world = _DockWorld(grid)
        world.dock = dock
        nav = PostNav(robot)
        nav.available, nav.close, nav.base_url = (lambda: True), (lambda: None), "http://nav.invalid"
        monkeypatch.setattr(brain_server, "_new_navigator", lambda *a, **k: nav)
        started = []
        real = MissionRunner.start
        monkeypatch.setattr(MissionRunner, "start", lambda self: started.append(self) or real(self))
        if not tick:
            monkeypatch.setattr(MissionRunner, "tick", lambda self: True)
        c = TestClient(brain_server.create_app(robot_factory=lambda: robot,
                                               world_factory=lambda r: world))
        c.__enter__()
        clients.append(c)
        r = c.post("/mission/start", json={"job": "survey", "policy": "explore"})
        assert r.status_code == 200, r.text
        return types.SimpleNamespace(client=c, runner=started[0], agent=started[0].agent,
                                     store=nogo_store.default_store(), grid=grid)
    yield go
    for c in clients:
        c.post("/mission/stop")
        c.__exit__(None, None, None)


@pytest.mark.parametrize("held, keep", [("on", "off"), ("off", "on"), ("off", "off")])
def test_off_the_agent_has_no_sink(start, held, keep):
    m = start(held=held, keep=keep, tick=False)
    assert m.agent.held_keep is False and m.agent.held_sink is None


def test_on_the_sink_saves_to_the_maps_store_with_the_reach_given(start):
    m = start(tick=False)
    assert m.agent.held_keep is True
    r = m.agent.held_sink(FRAME, add=[(4.0, 3.0)], drop=[], reach_m=0.40)
    (z,) = m.store.zones(FRAME)
    assert r["added"] == [z["id"]] and z["by"] == "robot"
    assert z == dict(nogo_store.held_zone(4.0, 3.0, z["set_at"], 0.40), id=z["id"])
    listed = m.client.get("/mission/nogo").json()["zones"]
    assert [q["id"] for q in listed] == [z["id"]] and listed[0]["by"] == "robot"
    assert m.agent.held_sink(FRAME, add=[], drop=[z["id"]])["dropped"] == [z["id"]]
    assert m.store.zones(FRAME) == []


@pytest.mark.parametrize("body, saved", [(rg.BODY, 1), (OTHER, 0)])
def test_the_sink_keeps_clear_of_the_dock_by_the_bodys_own_clearance(start, body, saved):
    """A mark whose zone ends 0.195 m from the dock's leg: past the Rover's
    0.18 m, inside the larger body's 0.21 m."""
    assert nogo.dock_clear_m(rg.BODY.footprint) < 0.195 < nogo.dock_clear_m(OTHER.footprint)
    dock = {"x_m": 6.0, "y_m": 3.0, "heading_deg": 0.0}
    m = start(dock=dock, body=body, tick=False)
    a, b = nogo_store.dock_leg({"x_m": 6.0, "y_m": 3.0, "theta": 0.0})
    # The leg runs along one axis; the mark sits beside it on the other.
    along_x = abs(a[0] - b[0]) > abs(a[1] - b[1])
    off = nogo_store.held_zone(0.0, 0.0)["x1"] + 0.195
    p = ((a[0] + b[0]) / 2, a[1] + off) if along_x else (a[0] + off, (a[1] + b[1]) / 2)
    r = m.agent.held_sink(FRAME, add=[p], drop=[])
    assert len(r["added"]) == saved and len(m.store.zones(FRAME)) == saved
    assert bool(r["skipped"]) is (not saved)


def test_a_dock_with_no_readable_body_saves_nothing_rather_than_guess(start, monkeypatch):
    m = start(dock={"x_m": 6.0, "y_m": 3.0, "heading_deg": 0.0}, tick=False)
    monkeypatch.setattr(m.runner.robot, "describe",
                        lambda: (_ for _ in ()).throw(RuntimeError("no /body")))
    with pytest.raises(ValueError, match="clearance"):
        m.agent.held_sink(FRAME, add=[(1.0, 1.0)], drop=[])
    assert m.store.zones(FRAME) == []


def _until(fn, limit_s=30.0):
    t0 = time.monotonic()
    while not fn() and time.monotonic() - t0 < limit_s:
        time.sleep(0.05)
    return fn()


def test_a_held_goal_in_a_mission_saves_its_mark(start):
    m = start()
    assert _until(lambda: m.agent.held_saved >= 1), m.runner.status()
    assert [e for e in m.agent.events if e["event"] == "held_saved"]
    assert all(z["by"] == "robot" for z in m.store.zones(FRAME))


def test_a_failing_save_does_not_stop_the_mission(start, monkeypatch):
    monkeypatch.setattr(nogo_store.NoGoStore, "keep_held",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    m = start()
    assert _until(lambda: m.agent.held_save_failed >= 1), m.runner.status()
    step = m.runner.status()["step"]
    assert _until(lambda: m.runner.status()["step"] > step + 2 or not m.runner.is_running())
    s = m.runner.status()
    assert s["outcome"] not in ("error", "failed"), s
    assert m.agent.held_saved == 0 and s["step"] > step
    assert [e for e in m.agent.events if e["event"] == "held_not_saved"]


# ---------------- the robot server's words ----------------

def test_the_goal_refusal_names_the_robots_zones_too(zoned_server):  # noqa: F811
    client, _, _ = zoned_server
    z = nogo.clean_zone(dict(tng.ZONE, by="robot"))
    client.put("/world/nogo", json={"frame_id": tng.FRAME, "zones": [z]})
    r = client.post("/world/goal", json={"x_m": 2.5, "y_m": 1.0},
                    headers={"x-driver": "twin-dpad"}).json()
    assert r["reason"] == "no_go_zone" and r["zone"] == z["id"]
    assert "a no-go zone a person drew or the robot saved" in r["detail"]
