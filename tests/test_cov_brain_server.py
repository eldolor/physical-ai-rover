# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_cov_brain_server.py

`PLAN-ros-alignment.md` 3.300.C -- coverage of `control/brain_server.py`'s
refusals at `POST /mission/start`: a start is refused (a 400/409 naming why)
BEFORE any motor turns, and the one failure that must NOT refuse (a Stop that
cannot be lifted) leaves the latch in place. Over HTTP, through the real app.
Run with: pytest tests/test_cov_brain_server.py -v
"""

import base64

from fastapi.testclient import TestClient

from control.brain_server import create_app
from tests.conftest import RecordingRobot, fresh_mock_robot

FRAME_B64 = base64.b64encode(b"\xff\xd8\xff\xd9").decode()


def _app(tmp_path, robot, allow_recording=True):
    config = tmp_path / "robot.yaml"
    config.write_text(f"brain:\n  allow_recording: {'true' if allow_recording else 'false'}\n"
                      f"  recording_dir: {tmp_path / 'recordings'}\n")
    return create_app(config_path=str(config), robot_factory=lambda: robot)


def _start(client, **extra):
    return client.post("/mission/start",
                       json={"target_object": "red backpack", "policy": "frontier",
                             "max_steps": 3, **extra})


def _stop(client):
    client.post("/mission/stop")


def test_record_walk_on_a_brain_that_stores_nothing_is_a_400_and_no_mission(tmp_path):     # 903
    robot = RecordingRobot(fresh_mock_robot())
    with TestClient(_app(tmp_path, robot, allow_recording=False)) as client:
        r = _start(client, record_walk="a-walk")
        assert r.status_code == 400 and "allow_recording" in r.text
        assert client.get("/mission/status").json().get("running") in (False, None)
    moved = [c for c in robot.calls if "drive" in str(c) or "wheel" in str(c) or "turn" in str(c)]
    assert not moved, moved                       # no motor turned


def test_record_walk_over_an_existing_walk_is_a_400(tmp_path):                              # 906
    with TestClient(_app(tmp_path, RecordingRobot(fresh_mock_robot()))) as client:
        assert client.post("/recording/frame", json={
            "walk": "dup", "seq": 0, "image_base64": FRAME_B64, "media_type": "image/jpeg",
            "navigate": {"action": "FORWARD"}}).status_code == 200
        r = _start(client, record_walk="dup")
        assert r.status_code == 400 and "already exists" in r.text
        assert client.get("/mission/status").json().get("running") in (False, None)


def test_a_pack_the_ladder_is_still_checking_refuses_the_start(tmp_path):                  # 1382
    robot = RecordingRobot(fresh_mock_robot())
    robot.get_battery = lambda: {"usable": True, "v": 11.9, "level": "ok",
                                 "ladder": {"checking": True, "samples": 2}}
    with TestClient(_app(tmp_path, robot)) as client:
        r = _start(client)
        assert r.status_code == 409
        assert r.json()["detail"].startswith("battery_low") and "again at rest" in r.json()["detail"]
        assert client.get("/mission/status").json().get("running") in (False, None)


def test_the_same_start_goes_ahead_when_the_ladder_is_not_checking(tmp_path):
    # The control for the refusal above.
    robot = RecordingRobot(fresh_mock_robot())
    robot.get_battery = lambda: {"usable": True, "v": 11.9, "level": "ok",
                                 "ladder": {"checking": False, "samples": 2}}
    with TestClient(_app(tmp_path, robot)) as client:
        r = _start(client)
        assert r.status_code == 200, r.text
        _stop(client)


def test_a_stop_that_cannot_be_lifted_does_not_refuse_the_start(tmp_path):                  # 1567-71
    robot = RecordingRobot(fresh_mock_robot())
    lifted = {"n": 0}

    def resume():
        lifted["n"] += 1
        raise ConnectionError("the robot server did not answer")

    robot.resume_autonomy = resume
    with TestClient(_app(tmp_path, robot)) as client:
        r = _start(client)
        assert r.status_code == 200, r.text      # never a refusal: the latch just stays
        assert lifted["n"] == 1
        _stop(client)
