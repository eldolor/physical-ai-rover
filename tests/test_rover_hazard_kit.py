# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.239: depth and pan-tilt camera hazards steer explore on the Rover, one
switch (`explore_hazards`), off by default. The section file's F1-F5 and S4:
never worse than lidar only when a sensor cannot answer, and off is off."""

import base64
import math
import threading
import time

import pytest
from fastapi.testclient import TestClient

from brain import floor_eye as fe
from brain import hazards as hz
from brain.perceive import Box, Detection
import tests.rover_geometry as rg


# ---------- the floor-contact range (brain/floor_eye.py) ----------

def _project(fwd, right, *, w=640, h=480, hfov=66.0, pitch=30.0, cam_h=0.21):
    """The test's own pinhole: a floor point `fwd` ahead of and `right` of
    the lens -> its pixel (u, v)."""
    f = (w / 2) / math.tan(math.radians(hfov) / 2)
    p = math.radians(pitch)
    # Floor frame (forward, right, up) -> camera (x right, y down, z axis).
    z = fwd * math.cos(p) + cam_h * math.sin(p)
    y = -fwd * math.sin(p) + cam_h * math.cos(p)
    return w / 2 + f * right / z, h / 2 + f * y / z


@pytest.mark.parametrize("fwd,right", [(0.3, 0.0), (0.6, 0.1), (1.0, -0.3), (1.5, 0.4)])
def test_a_box_bottom_lands_where_it_touches_the_floor(fwd, right):
    u, v = _project(fwd, right)
    bearing, dist = fe.floor_contact((u - 10, v - 40, u + 10, v), 640, 480, hfov_deg=66.0,
                                     pitch_down_deg=30.0, height_m=0.21, ahead_m=0.04,
                                     max_range_m=1.8)
    assert dist == pytest.approx(math.hypot(fwd + 0.04, right), abs=0.005)
    assert bearing == pytest.approx(math.degrees(math.atan2(right, fwd + 0.04)), abs=0.3)


def test_above_the_horizon_or_past_the_range_marks_nothing():
    kw = dict(hfov_deg=66.0, pitch_down_deg=10.0, height_m=0.21, ahead_m=0.04, max_range_m=1.8)
    assert fe.floor_contact((300, 100, 340, 200), 640, 480, **kw) is None     # above the horizon
    u, v = _project(3.0, 0.0, pitch=10.0)
    assert fe.floor_contact((u - 5, v - 5, u + 5, v), 640, 480, **kw) is None  # 3 m: past 1.8
    assert fe.floor_contact((0, 0, 10, 10), 0, 480, **kw) is None


# ---------- the eye: bounded, never raises (F1, F3) ----------

def _jpeg():
    return base64.b64encode(b"\xff\xd8not-a-real-jpeg").decode()


TILTED = {"image_base64": _jpeg(), "tilt_deg": -15.0}


class _Backend:
    def __init__(self, boxes=(), raises=None, gate=None):
        self.boxes, self.raises, self.gate, self.calls = list(boxes), raises, gate, []

    def detect_text(self, image, classes):
        self.calls.append(tuple(classes))
        if self.gate is not None:
            self.gate.wait(5.0)
        if self.raises:
            raise self.raises
        return self.boxes


def _eye(backend, **kw):
    return fe.FloorEye(backend, height_m=0.21, ahead_m=0.04, mount_pitch_deg=15.0,
                       hfov_deg=66.0, max_range_m=1.8, size_fn=lambda img: (640.0, 480.0), **kw)


def test_the_eye_places_hazard_boxes_and_leaves_the_rest():
    u, v = _project(0.8, 0.0, pitch=30.0)
    boxes = [Detection(box=Box(u - 20, v - 30, u + 20, v), label="shoe", confidence=0.6),
             Detection(box=Box(u - 20, v - 30, u + 20, v), label="sofa", confidence=0.9)]
    eye = _eye(_Backend(boxes))
    try:
        # Tilt -15 (down) on the 15 deg mount: 30 deg below level.
        out = eye.detections({"image_base64": _jpeg(), "tilt_deg": -15.0}, classes=("shoe", "sock"))
        assert [d["label"] for d in out] == ["shoe"]
        assert out[0]["distance_m"] == pytest.approx(0.84, abs=0.01)
        assert out[0]["range_from"] == "floor_contact"
        assert eye.backend.calls == [("shoe", "sock")]
        # Fed to the list as the simulator's detections are.
        pose = {"usable": True, "x_m": 0.0, "y_m": 0.0, "heading_deg": 90.0}
        (label, x, y), = hz.detection_points({"detections": out}, pose, 0.0)
        assert (label, round(x, 2), round(y, 2)) == ("shoe", 0.84, 0.0)
    finally:
        eye.close()


def test_a_failing_detector_no_image_or_no_tilt_marks_nothing():
    eye = _eye(_Backend(raises=RuntimeError("CUDA out of memory")))
    try:
        assert eye.detections({"image_base64": _jpeg(), "tilt_deg": 0.0}) == []
        assert eye.detections({}) == [] and eye.detections({"image_base64": "%%%"}) == []
        # No tilt in the frame: the pitch would be a guess (review), so nothing.
        assert eye.detections({"image_base64": _jpeg()}) == []
        assert eye.detections({"image_base64": _jpeg(), "tilt_deg": None}) == []
        assert eye.failed == 1 and eye.skipped == 4 and len(eye.backend.calls) == 1
    finally:
        eye.close()


def test_a_hung_detector_is_never_queued_behind():
    """F3: the tick waits at most the timeout; while the hung call still
    runs, the next frame is not handed over (no pile-up), and when it ends
    the eye works again."""
    gate = threading.Event()
    backend = _Backend(gate=gate)
    eye = _eye(backend, timeout_s=0.1)
    try:
        t0 = time.monotonic()
        assert eye.detections(TILTED) == []
        assert time.monotonic() - t0 < 0.5
        assert eye.detections(TILTED) == []
        assert len(backend.calls) == 1 and eye.failed == 1 and eye.skipped == 1
        gate.set()
        time.sleep(0.05)
        assert eye.detections(TILTED) == []
        assert len(backend.calls) == 2 and eye.frames == 1
    finally:
        gate.set()
        eye.close()


# ---------- the key (config/robot.yaml + control/brain_config.py) ----------

def test_the_key_is_off_by_default_and_checked(monkeypatch, tmp_path):
    from control.brain_config import load_brain_config
    monkeypatch.delenv("EXPLORE_HAZARDS", raising=False)
    assert load_brain_config()["explore_hazards"] == "off"
    monkeypatch.setenv("EXPLORE_HAZARDS", "both")
    assert load_brain_config()["explore_hazards"] == "both"
    monkeypatch.setenv("EXPLORE_HAZARDS", "lidar")
    with pytest.raises(ValueError, match="explore_hazards"):
        load_brain_config()
    monkeypatch.delenv("EXPLORE_HAZARDS")
    # A bare YAML `off` reads as false: taken as "off".
    cfg = tmp_path / "robot.yaml"
    cfg.write_text("mode: sim\nbrain:\n  explore_hazards: off\n  hazard_camera_hfov_deg: 90\n")
    c = load_brain_config(cfg)
    assert c["explore_hazards"] == "off" and c["hazard_camera_hfov_deg"] == 90.0
    cfg.write_text("mode: sim\nbrain:\n  hazard_camera_height_m: 5\n")
    with pytest.raises(ValueError, match="hazard_camera_height_m"):
        load_brain_config(cfg)


# ---------- the runner (S4, F1, F2) ----------

class _Nav:
    """FakeNav, recording every goal and hazard post."""

    def __init__(self, robot):
        from tests.test_explore import FakeNav
        self._nav = FakeNav(robot)
        self.goals, self.posts = [], []

    def set_goal(self, x, y):
        self.goals.append((round(x, 3), round(y, 3)))
        return self._nav.set_goal(x, y)

    def get_goal(self):
        return self._nav.get_goal()

    def cancel_goal(self):
        return self._nav.cancel_goal()

    def set_hazards(self, spots, map_id=None):
        self.posts.append(list(spots))
        return {"accepted": True}


def _mission(ticks=60, floor=None, **kw):
    """A seeded survey on the hazard house; the trace of where the robot
    went and every goal sent. `floor`: "unusable" (every band zone) or
    "absent" (no floor block)."""
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    world = build_world("complex_house_hazards")
    robot = MockRobot(world, render=False)
    if floor is not None:
        grid_fn = robot.get_depth_grid

        def grid():
            g = dict(grid_fn())
            if floor == "absent":
                g.pop("floor", None)
            elif isinstance(g.get("floor"), dict):
                band = dict(g["floor"])
                band["zones"] = [{**z, "status": "unusable", "distance_cm": None}
                                 for z in band.get("zones", [])]
                g["floor"] = band
            return g
        robot.get_depth_grid = grid
    nav = _Nav(robot)
    runner = MissionRunner(robot, policy="explore", job="survey", navigator=nav,
                           world=MockWorld(world), clock=lambda: world.sim_time,
                           idle=robot.pass_time, mission_time_limit_s=300, **kw)
    runner.start()
    trace = []
    for _ in range(ticks):
        if not runner.tick():
            break
        trace.append((round(world.x, 4), round(world.y, 4), round(world.theta, 4)))
    return runner, nav, trace


def test_off_is_off():
    """S4: `off` is the mission with no key at all, to the step."""
    r0, n0, t0 = _mission()
    r1, n1, t1 = _mission(explore_hazards="off")
    assert r1.agent.hazards is None and t1 == t0 and n1.goals == n0.goals and n1.posts == []


def test_on_builds_the_list_from_the_key():
    r, _, _ = _mission(ticks=1, explore_hazards="depth")
    assert isinstance(r.agent.hazards, hz.HazardList)
    assert r.agent.hazard_sources == ("floor_band",) and r.agent.hazard_eye is None
    with pytest.raises(ValueError, match="explore_hazards"):
        _mission(ticks=1, explore_hazards="all")


class _Closable:
    def __init__(self):
        self.closed = 0

    def detections(self, frame, classes=None):
        raise AssertionError("a depth-only mission never asks the camera")

    def close(self):
        self.closed += 1


def test_an_eye_the_mission_does_not_use_is_closed():
    eye = _Closable()
    r, _, _ = _mission(ticks=1, explore_hazards="depth", hazard_eye=eye)
    assert r.agent.hazard_eye is None and eye.closed == 1


def test_an_eye_is_closed_at_the_end():
    eye = _eye(_Backend())
    r, _, _ = _mission(ticks=2, explore_hazards="both", hazard_eye=eye)
    r.stop()
    assert eye._pool._shutdown and eye.backend is None      # the model let go (review)
    assert r.hazard_eye is None and r.agent.hazard_eye is None


@pytest.mark.parametrize("floor", ["unusable", "absent"])
def test_sensors_that_cannot_answer_are_lidar_only(floor):
    """F1/F2: `both` with the band unusable (or absent) and the camera's
    detector raising on every frame (or frames with no image): the same
    mission as `off`, step for step, and nav2 is never posted to."""
    eye = _eye(_Backend(raises=RuntimeError("no model")))
    try:
        _, n0, t0 = _mission(floor=floor, explore_hazards="off")
        r1, n1, t1 = _mission(floor=floor, explore_hazards="both", hazard_eye=eye)
        assert t1 == t0 and n1.goals == n0.goals
        assert len(r1.agent.hazards) == 0 and n1.posts == []
    finally:
        eye.close()


def test_hazards_reach_the_navigator_on_every_change():
    """(c): explore posts the whole live set to the navigator when it
    changes, each a keepout disc with its time left."""
    r, nav, _ = _mission(ticks=40, explore_hazards="both")
    agent = r.agent
    n = len(nav.posts)
    agent.hazards.add(5.0, 5.0, agent.clock(), "camera", "sock")
    agent._update_hazards({"detections": []}, agent.clock())
    assert len(nav.posts) == n + 1
    # 3.358.B: a tracked camera hazard posts its own size; the square added
    # here keeps 0.27, and none is past the disc the robot server takes.
    sock = [s for s in nav.posts[-1] if (s["x_m"], s["y_m"]) == (5.0, 5.0)]
    assert sock[0]["r_m"] == hz.keepout_r_m(rg.ZONE_GROW_M) == 0.27
    assert all(hz.keepout_r_m(rg.ZONE_GROW_M) <= s["r_m"] <= hz.HELD_MAX_R_M
               and 0 < s["ttl_s"] <= hz.TTL_S for s in nav.posts[-1])
    assert len(nav.posts[-1]) == len(agent.hazards) >= 1
    agent._update_hazards({"detections": []}, agent.clock())
    assert len(nav.posts) == n + 1                  # no change, no post
    # Every hazard expired: the empty set is sent once (nav2 forgets them).
    # Seen again: alive here past its first post's expiry, so the set is
    # posted again every NAV_RESEND_S with its time left (review).
    t = agent.clock() + hz.NAV_RESEND_S + 1
    agent.hazards.add(5.0, 5.0, t, "camera", "sock")
    agent._update_hazards({"detections": []}, t)
    sock = [sp for sp in nav.posts[-1] if (sp["x_m"], sp["y_m"]) == (5.0, 5.0)]
    assert len(nav.posts) == n + 2 and sock[0]["ttl_s"] == pytest.approx(hz.TTL_S, abs=0.2)
    agent._update_hazards({"detections": []}, t + hz.TTL_S + 1)
    assert nav.posts[-1] == [] and len(agent.hazards) == 0


def test_a_new_map_starts_the_list_again():
    """Review: a new SLAM session's frame is another; old points (pending
    ones included) go, the counts carry on, and nav2 hears the change."""
    r, nav, _ = _mission(ticks=5, explore_hazards="both")
    agent = r.agent
    now = agent.clock()
    agent.hazards.add(5.0, 5.0, now, "camera", "sock")
    agent.hazards.add(7.0, 7.0, now, "floor_band", confirm=True)       # pending only
    agent._update_hazards({"detections": []}, now)
    added = dict(agent.hazards.added)
    pose = dict(agent._pose(), map_id="slam-next")
    agent._pose = lambda: pose
    agent._update_hazards({"detections": []}, now)
    assert len(agent.hazards) == 0 and agent.hazards._pending == []
    assert agent.hazards.added == added and nav.posts[-1] == []


def test_a_navigator_that_refuses_changes_nothing_else(caplog):
    """F4: a refusal (or an exception) is said once; explore goes on."""
    from control.mission_runner import MissionRunner  # noqa: F401
    r, nav, _ = _mission(ticks=1, explore_hazards="depth")
    agent = r.agent
    calls = []

    def refuse(spots, map_id=None):
        calls.append(1)
        raise ConnectionError("robot server gone")
    agent.navigator.set_hazards = refuse
    agent.hazards.add(5.0, 5.0, agent.clock(), "camera", "sock")
    agent._update_hazards({"detections": []}, agent.clock())
    agent.hazards.add(6.0, 5.0, agent.clock(), "camera", "sock")
    agent._update_hazards({"detections": []}, agent.clock())
    assert len(calls) == 2 and agent.hazard_nav_sends == 2
    # Said once: the event (the log line beside it can be routed elsewhere
    # by other tests' logging set-up under xdist).
    assert sum(e["event"] == "hazard_nav_refused" for e in agent.events) == 1


# ---------- the robot server (F5) ----------

def test_hazards_ride_the_keepout_post_with_the_wedge_spots(wedged_server):
    from tests.test_keepout_clear import _wedge_once
    client, bridge = wedged_server
    pose = client.get("/world/pose").json()
    ahead = (pose["x_m"] + 0.6 * math.sin(math.radians(pose["heading_deg"])),
             pose["y_m"] - 0.6 * math.cos(math.radians(pose["heading_deg"])))
    over_robot = {"x_m": pose["x_m"], "y_m": pose["y_m"], "r_m": 0.27, "ttl_s": 60}
    body = {"spots": [{"x_m": ahead[0], "y_m": ahead[1], "r_m": 0.27, "ttl_s": 60}, over_robot],
            "map_id": pose.get("map_id")}
    r = client.put("/world/hazards", json=body)
    assert r.status_code == 200 and r.json()["accepted"] and r.json()["hazards"] == 1, r.text
    assert len(bridge.keepout) == 1 and bridge.keepout[0]["r_m"] == 0.27
    assert math.hypot(bridge.keepout[0]["x_m"], bridge.keepout[0]["y_m"]) == pytest.approx(0.6,
                                                                                       abs=1e-3)
    # A wedge mark keeps the hazard (the bridge replaces its whole set).
    assert client.post("/world/goal", json={"x_m": 3.0, "y_m": 1.0}).json()["accepted"]
    _wedge_once(client, bridge, bridge.keepout_posts)
    assert sorted(s["r_m"] for s in bridge.keepout) == [0.15, 0.27]
    # The mission's end clears both.
    r = client.delete("/world/keepout")
    # (1 wedge spot and 2 hazards held: the one over the robot was kept, not drawn)
    assert r.json()["cleared"] == 3 and r.json()["sent"] is True and bridge.keepout == []
    # Another session's hazards are refused, not drawn.
    body["map_id"] = "slam-not-this-one"
    assert client.put("/world/hazards", json=body).json()["reason"] == "the SLAM session changed"


def test_the_route_refuses_a_bad_body_and_a_world_with_no_planner(wedged_server, monkeypatch):
    client, _ = wedged_server
    for bad in ({"spots": "x"}, {"spots": [{"x_m": 0, "y_m": 0, "r_m": 2.0, "ttl_s": 1}]},
                {"spots": [{"x_m": "nan", "y_m": 0, "r_m": 0.2, "ttl_s": 1}]},
                {"spots": [{"x_m": 0, "y_m": 0, "r_m": 0.2, "ttl_s": 1}] * 65}):
        assert client.put("/world/hazards", json=bad).status_code == 422, bad


def test_a_world_with_no_planner_answers_unsupported(monkeypatch):
    import robot.server as server
    from control.remote_navigator import RemoteNavigator
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    client = TestClient(server.create_app())
    assert client.put("/world/hazards", json={"spots": []}).status_code == 501
    nav = RemoteNavigator("http://testserver", client=client, heartbeat_s=None)
    assert nav.set_hazards([], map_id=None) == {"accepted": False, "reason": "unsupported"}


# ---------- the open-loop tilt (robot/hardware_robot.py, robot/factory.py) ----------

def _wait(pred, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end and not pred():
        time.sleep(0.01)
    return pred()


@pytest.fixture
def board():
    from sim.fake_esp32 import FakeEsp32
    from sim.maps.starter_house import build_starter_world
    from sim.mock_robot import MockRobot
    body = MockRobot(build_starter_world(), render=False)
    b = FakeEsp32(body)
    yield b, body
    b.close()


def test_the_open_loop_tilt_is_sent_once_and_never_read(board):
    from robot.hardware_robot import HardwareRobot
    from sim.fake_esp32 import SERVO_CENTRE
    b, body = board
    bot = HardwareRobot(b.path, sensors=body, camera_tilt_deg=-15.4)
    try:
        assert _wait(lambda: b.servo_goal[1] != SERVO_CENTRE)
        assert b.servo_goal[0] == SERVO_CENTRE and b.module_type != 2   # no T:4: no reads
        frame = bot.get_camera_frame()
        assert (frame["pan_deg"], frame["tilt_deg"], frame["tilt_source"]) == (0.0, -15.0,
                                                                              "commanded")
        assert bot.gimbal_status() is None
    finally:
        bot.close()


def test_a_tilt_the_line_refused_is_never_stamped(board):
    from robot.hardware_robot import HardwareRobot
    b, body = board
    bot = HardwareRobot(b.path, sensors=body, camera_tilt_deg=-15)
    try:
        sent = bot._send
        bot._send = lambda obj: False
        bot._tilt_sent = False
        assert "tilt_deg" not in bot.get_camera_frame()       # refused: no tilt claimed
        bot._send = sent
        assert bot.get_camera_frame()["tilt_deg"] == -15.0    # sent again on the next read
    finally:
        bot.close()


def test_no_tilt_set_sends_nothing_and_frames_are_as_before(board):
    from robot.hardware_robot import HardwareRobot
    from sim.fake_esp32 import SERVO_CENTRE
    b, body = board
    bot = HardwareRobot(b.path, sensors=body)
    try:
        time.sleep(0.2)
        assert b.servo_goal == [SERVO_CENTRE, SERVO_CENTRE] and bot.gimbal_commands == 0
        assert "tilt_source" not in bot.get_camera_frame()
    finally:
        bot.close()
    with pytest.raises(ValueError, match="gimbal"):
        HardwareRobot(b.path, sensors=body, gimbal=True, camera_tilt_deg=-10)
    with pytest.raises(ValueError, match="camera_tilt_deg"):
        HardwareRobot(b.path, sensors=body, camera_tilt_deg=-45)


def test_the_factory_reads_the_tilt(monkeypatch):
    from robot.factory import _camera_tilt
    monkeypatch.delenv("ROBOT_CAMERA_TILT_DEG", raising=False)
    assert _camera_tilt({}) is None and _camera_tilt({"hardware": {"camera_tilt_deg": -10}}) == -10
    monkeypatch.setenv("ROBOT_CAMERA_TILT_DEG", "-15")
    assert _camera_tilt({"hardware": {"camera_tilt_deg": -10}}) == -15.0
    monkeypatch.setenv("ROBOT_CAMERA_TILT_DEG", "down")
    with pytest.raises(ValueError, match="ROBOT_CAMERA_TILT_DEG"):
        _camera_tilt({})


from tests.test_wedge_watch import wedged_server  # noqa: E402,F401 -- the fixture
