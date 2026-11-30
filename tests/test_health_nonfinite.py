"""3.251: GET /health never answers 500 on a non-finite value.

Found on the Rover (2026-11-30): a pose older than the stairs guard's wheel
history marks the guard stale with `_good_at = -inf`, its `status()` reported
`pose_age_s: inf`, and FastAPI's encoder (`allow_nan=False`) refused /health.
"""

import json
import math

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from robot import stairs_guard as sg
from sim.mock_world import MockWorld
from world import nogo

FRAME = "map-3251cafe"
ZONE = {"id": "z3251", "kind": "stairs", "x0": 4.0, "y0": 4.0, "x1": 5.0, "y1": 5.0}


class AgedWorld(MockWorld):
    """The sim's world on a saved map, its pose taken `age_s` ago (RosWorld's
    `get_pose_aged()`): older than any wheel history a new guard holds."""

    age_s = 5.0

    def get_pose(self):
        return {**super().get_pose(), "frame_id": FRAME}

    def get_pose_aged(self):
        return {**self.get_pose(), "age_s": self.age_s}


@pytest.fixture
def aged_app(monkeypatch, tmp_path):
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setenv("ROBOT_STAIRS_DIR", str(tmp_path))
    monkeypatch.setattr(server, "get_world",
                        lambda *a, robot=None, **kw: AgedWorld(robot.world))
    return server.create_app()


def _strict(body: dict) -> None:
    """What FastAPI's JSONResponse does: no NaN, no Infinity."""
    json.dumps(body, allow_nan=False)


def test_a_pose_older_than_the_wheel_history_never_500s_health(aged_app):
    c = TestClient(aged_app, raise_server_exceptions=False)   # a 500, as the Rover saw
    r = c.put("/world/nogo", json={"frame_id": FRAME, "zones": [nogo.clean_zone(ZONE)]})
    assert r.status_code == 200, r.text            # the PUT refreshes: placed from 5 s ago
    for path in ("/health", "/world/nogo"):
        r = c.get(path)
        assert r.status_code == 200, (path, r.text[:300])
        stairs = r.json()["stairs"]
        assert stairs["state"] == "stale"          # criterion 3: still counted stale
        assert stairs["pose_age_s"] is None        # criterion 2: never inf


def test_the_guard_still_counts_a_pose_older_than_its_history_stale(tmp_path):
    clock = {"t": 0.0}
    wheels = {"usable": True, "left": {"position_rad": 0.0}, "right": {"position_rad": 0.0},
              "wheel_radius_m": 0.04, "track_width_m": 0.172}
    g = sg.StairsGuard(lambda: {"usable": True, "frame_id": "map-a", "x_m": 0.0, "y_m": 0.0,
                                "heading_deg": 0.0, "age_s": 0.5},
                       lambda: wheels, directory=tmp_path, clock=lambda: clock["t"])
    g.set_zones("map-a", [{**ZONE, "x0": 1.0, "y0": -0.5, "x1": 2.0, "y1": 0.5}])
    clock["t"] = 10.0
    g.refresh()
    s = g.status()
    assert g._good_at == -math.inf                 # the internal mark is kept
    assert s["state"] == "stale" and s["pose_age_s"] is None
    assert s["reach_m"] == sg.STALE_REACH_M
    _strict(s)
    # A fresh pose afterwards reads a finite age again.
    g.pose_fn = lambda: {"usable": True, "frame_id": "map-a", "x_m": 0.0, "y_m": 0.0,
                         "heading_deg": 0.0, "age_s": 0.0}
    g.refresh()
    s = g.status()
    assert s["state"] == "armed" and s["pose_age_s"] == 0.0


def test_any_blocks_non_finite_value_reads_null_never_a_500(aged_app, caplog, monkeypatch):
    """Criterion 5: the net. inf and nan planted in four blocks, nested in
    dicts and lists; the answer goes through the app's real encoder."""
    app = aged_app
    monkeypatch.setattr(server, "_NONFINITE_LOGGED", set())        # warned once per process
    robot = app.state.battery["robot"]
    app.state.battery["batt"]["v"] = math.inf                       # battery
    app.state.tilt_guard.status = lambda: {"state": "ok", "front_drop_cm": math.nan}
    robot.lidar_status = lambda: {"usable": True, "speed_dps": -math.inf,
                                  "ranges": [1.0, math.nan, (2.0, math.inf)]}
    robot.camera_status = lambda: {"age_s": float("nan"), "frames": 3}
    c = TestClient(app, raise_server_exceptions=False)
    caplog.set_level("WARNING", logger="server")
    for _ in range(2):
        r = c.get("/health")
        assert r.status_code == 200, r.text[:300]
    h = r.json()
    assert h["battery"]["v"] is None
    assert h["tilt"] == {"state": "ok", "front_drop_cm": None}
    assert h["lidar"] == {"usable": True, "speed_dps": None, "ranges": [1.0, None, [2.0, None]]}
    assert h["camera"] == {"age_s": None, "frames": 3}
    warned = [m for m in caplog.messages if "non-finite" in m]
    assert sorted(warned) == sorted(
        f"/health: non-finite value at {p} answered as null (3.251)"
        for p in ("battery.v", "tilt.front_drop_cm", "lidar.speed_dps",
                  "lidar.ranges[]", "lidar.ranges[][]", "camera.age_s"))   # once each


def test_finite_for_json_keeps_everything_else():
    body = {"a": 1, "b": True, "c": None, "d": "inf", "e": [0.5, {"f": 2}], "g": (1, 2)}
    bad = []
    assert server.finite_for_json(body, "", bad) == {**body, "g": [1, 2]}
    assert bad == []
    _strict(server.finite_for_json({"x": [math.inf, -math.inf, math.nan]}))
    np = pytest.importorskip("numpy")
    assert server.finite_for_json({"f32": np.float32("nan"), "f16": np.float16("inf"),
                                   "i": np.int64(3)}) == {"f32": None, "f16": None, "i": 3}
    ok = server.finite_for_json({"f32": np.float32(1.5)})["f32"]
    assert ok == 1.5


def test_the_tilt_clear_answer_is_never_a_500(aged_app):
    aged_app.state.tilt_guard.status = lambda: {"state": "ok", "front_drop_cm": math.inf}
    c = TestClient(aged_app, raise_server_exceptions=False)
    r = c.post("/safety/tilt/clear", headers={"x-driver": "twin-dpad"})
    assert r.status_code == 200, r.text[:300]
    assert r.json()["tilt"]["front_drop_cm"] is None
