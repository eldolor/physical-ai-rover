# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_cov_server.py

`PLAN-ros-alignment.md` 3.300.B -- coverage of `robot/server.py`'s failure
branches: a refusal the wire carries, and the loops that must OUTLIVE one bad
tick (a dead wheel loop or battery loop is a robot nobody is watching).
Driven through the real app and its routes over a `MockRobot`.
Run with: pytest tests/test_cov_server.py -v
"""

import time

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from robot.interface import unusable_wheels
from sim.maps.starter_house import build_starter_world
from sim.mock_robot import MockRobot
from world.interface import NullWorld


class NoFeedbackBody(MockRobot):
    def __init__(self):
        super().__init__(build_starter_world())

    def get_wheel_state(self) -> dict:
        return unusable_wheels()


class NoMotorsBody(MockRobot):
    """A body that measures its wheels but cannot be told to drive them."""

    def __init__(self):
        super().__init__(build_starter_world())

    def set_wheel_velocity(self, left_rad_s, right_rad_s):
        raise NotImplementedError("this body has no motors")


def _app(monkeypatch, body, poweroff_cmd=""):
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setenv("BATTERY_POWEROFF_CMD", poweroff_cmd)
    monkeypatch.setattr(server, "get_robot", lambda *a, **kw: body)
    monkeypatch.setattr(server, "get_world", lambda *a, **kw: NullWorld())
    return server.create_app()


def _wheels(client, left, right, driver):
    return client.post("/wheels", json={"left_rad_s": left, "right_rad_s": right},
                       headers={"x-driver": driver}).json()


def _until(cond, what, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for {what}")


# ---- /wheels: a refusal the wire carries ----

def test_a_body_with_no_motors_answers_unsupported_not_an_error(monkeypatch):     # 2388
    client = TestClient(_app(monkeypatch, NoMotorsBody()))
    r = _wheels(client, 1.0, 1.0, "twin-dpad")
    assert r["executed"] is False and r["reason"] == "unsupported"
    assert "no motors" in r["detail"]


def test_nav2s_wheels_with_no_feedback_are_answered_not_logged_as_a_refusal(monkeypatch):    # 2362
    """The ROS plugin posts at 20 Hz: a lost-feedback answer is returned but
    never recorded as the robot's last refusal (it would flood /health)."""
    app = _app(monkeypatch, NoFeedbackBody())
    client = TestClient(app)
    r = _wheels(client, 1.0, 1.0, "ros")
    assert r["executed"] is False and r["reason"] == "no_feedback"
    assert "NoFeedbackBody" in r["detail"]
    assert client.get("/health").json().get("last_refusal") in (None, {}) or \
        client.get("/health").json()["last_refusal"]["reason"] != "no_feedback"


def test_a_person_with_no_feedback_is_refused_and_it_is_recorded(monkeypatch):
    # The contrast to the test above: the same loss from a person IS recorded.
    app = _app(monkeypatch, NoFeedbackBody())
    client = TestClient(app)
    r = _wheels(client, 1.0, 1.0, "twin-dpad")
    assert r["reason"] == "no_feedback"
    assert client.get("/health").json()["last_refusal"]["reason"] == "no_feedback"


# ---- loops that outlive one bad tick ----

def test_the_wheel_loop_outlives_a_bad_tick(monkeypatch):                          # 1554-55
    app = _app(monkeypatch, MockRobot(build_starter_world()))
    guard = app.state.tilt_guard
    real = guard.backoff_command
    seen = {"calls": 0}

    def flaky(wheels):
        # Only the wheel loop calls this: every call is one of its own ticks.
        seen["calls"] += 1
        if seen["calls"] <= 3:
            raise RuntimeError("a bad tick")
        return real(wheels)

    guard.backoff_command = flaky
    with TestClient(app):
        _until(lambda: seen["calls"] >= 8, "the wheel loop to tick on after three raises")


def test_the_battery_loop_outlives_a_bad_read(monkeypatch):                         # 1570-71
    monkeypatch.setattr(server, "BATTERY_POLL_S", 0.02)
    body = MockRobot(build_starter_world())
    app = _app(monkeypatch, body)
    seen = {"calls": 0}

    def bad_pack():
        seen["calls"] += 1
        return 1 if seen["calls"] <= 2 else {"usable": False}     # truthy, not a dict: .get raises

    body.get_battery = bad_pack
    with TestClient(app):
        _until(lambda: seen["calls"] >= 6, "the battery loop to read again after two bad reads")


def test_the_stairs_refresh_thread_outlives_a_bad_read(monkeypatch):               # 1771-72
    monkeypatch.setattr(server, "STAIRS_REFRESH_S", 0.02)
    app = _app(monkeypatch, MockRobot(build_starter_world()))
    # The guard object is a closure of create_app: reach it through the route's
    # status, and make the real one say it has zones and then fail to refresh.
    import robot.stairs_guard as sg
    calls = {"n": 0}

    def refresh(self, *a, **k):
        calls["n"] += 1
        raise RuntimeError("the bridge is down")

    monkeypatch.setattr(sg.StairsGuard, "status", lambda self: {"zones": 1})
    monkeypatch.setattr(sg.StairsGuard, "refresh", refresh)
    with TestClient(app):
        _until(lambda: calls["n"] >= 3, "the stairs thread to try again after a raise")


# ---- the power-off sequence: a failed step never stops it ----

def test_a_power_off_step_that_times_out_or_fails_never_stops_the_power_off(monkeypatch, tmp_path):   # 1357-58
    log = tmp_path / "steps.log"
    monkeypatch.setattr(server, "BATTERY_STEP_TIMEOUT_S", 0.3)
    monkeypatch.setattr(server, "POWEROFF_NOTICE_S", 0.0)
    monkeypatch.setenv("BATTERY_SHUTDOWN_CMDS",
                       '[["hangs", "exec sleep 30"], ["fails", "exit 3"]]')
    app = _app(monkeypatch, MockRobot(build_starter_world()), poweroff_cmd=f"echo poweroff >> {log}")
    bat = app.state.battery
    body = bat["robot"]
    body.battery = type("P", (), {"v": 9.9, "read": lambda self: self.v,
                                  "driving": lambda self, on: None})()
    TestClient(app)
    for v in (9.95, 9.94):
        body.battery.v = v
        body.pass_time(0.6)
        bat["poll"](force=True)
    assert bat["batt"]["shutdown_done"].wait(20.0)
    steps = {s["step"]: s["rc"] for s in bat["batt"]["shutdown"]}
    assert steps["hangs"] is None            # timed out: no return code
    assert steps["fails"] == 3
    assert "poweroff" in steps and log.read_text().split() == ["poweroff"]


def test_a_power_off_step_that_cannot_even_start_never_stops_the_power_off(monkeypatch, tmp_path):   # 1359-60
    log = tmp_path / "steps.log"
    monkeypatch.setattr(server, "POWEROFF_NOTICE_S", 0.0)
    monkeypatch.setenv("BATTERY_SHUTDOWN_CMDS", '[["nosuch", "true"]]')
    real_run = server.subprocess.run

    def run(cmd, *a, **k):
        if cmd == "true":
            raise OSError("cannot fork")
        return real_run(cmd, *a, **k)

    monkeypatch.setattr(server.subprocess, "run", run)
    app = _app(monkeypatch, MockRobot(build_starter_world()), poweroff_cmd=f"echo poweroff >> {log}")
    bat = app.state.battery
    body = bat["robot"]
    body.battery = type("P", (), {"v": 9.9, "read": lambda self: self.v,
                                  "driving": lambda self, on: None})()
    for v in (9.95, 9.94):
        body.battery.v = v
        body.pass_time(0.6)
        bat["poll"](force=True)
    assert bat["batt"]["shutdown_done"].wait(20.0)
    steps = {s["step"]: s["rc"] for s in bat["batt"]["shutdown"]}
    assert steps["nosuch"] is None
    assert log.read_text().split() == ["poweroff"]
