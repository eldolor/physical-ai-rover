# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.335.C bar 5: a person's `/wheels` ends a nav2 goal, as a person's
`/action` has since 3.97 (the user, 2026-10-24: a person's move ends a goal
under every drive, so the robot never sets off on its own once they let
go). 3.219's held press and 3.335.C's joystick drive through `/wheels`, and
until 3.335.C that route never started 3.97's goal end: under
`drive: direct` a held press won while it ran, then nav2 drove on once the
person's authority lapsed.

In process, against tests/test_ros_goals.py's fake bridge, as
tests/test_person_verb_ends_goal.py does for `/action`."""

import time

import httpx
import pytest
from fastapi.testclient import TestClient

import robot.server as server
from robot.ros_drive import STOP_HOLD_S
from robot.safety import SafetyController
from robot.interface import WheelFeedbackLost
from tests.test_ros_goals import GoalBridge, world_with
from tests.test_ros_world import FakeTruth

FORWARD = {"left_rad_s": 3.0, "right_rad_s": 3.0}
ZERO = {"left_rad_s": 0.0, "right_rad_s": 0.0}


class CountingBridge(GoalBridge):
    """GoalBridge that counts the goal reads (`GET /goal`)."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.goal_reads = 0
        self.fail_reads = 0          # the next N goal reads answer 500
        self.read_delay_s = 0.0      # a slow (hung) bridge

    def handler(self, request):
        if request.url.path == "/goal" and request.method == "GET":
            self.goal_reads += 1
            if self.read_delay_s:
                time.sleep(self.read_delay_s)
            if self.fail_reads > 0:
                self.fail_reads -= 1
                return httpx.Response(500, json={"detail": "bridge hiccup (test)"})
        return super().handler(request)


@pytest.fixture
def served(monkeypatch):
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    truth = FakeTruth(1.0, 1.0, 90.0)
    bridge = CountingBridge(start_truth={k: truth.pose[k] for k in ("x_m", "y_m", "heading_deg")})
    world, _ = world_with(truth=truth, bridge=bridge)
    monkeypatch.setattr(server, "get_world", lambda *a, **kw: world)
    client = TestClient(server.create_app())

    def nav2_tick():
        """What nav2 does each period: drive while it holds an active goal."""
        if bridge.goal and bridge.goal.get("state") == "active":
            client.post("/wheels", json=FORWARD, headers={"x-driver": "ros"})

    def wheel_speeds():
        w = client.get("/wheels").json()
        return w["left"]["velocity_rad_s"], w["right"]["velocity_rad_s"]

    return client, bridge, nav2_tick, wheel_speeds


def _wait(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end and not cond():
        time.sleep(0.01)
    return cond()


def _lapse():
    """Past the person's authority (watchdog_timeout_s, 1.0 s by default)
    and 3.84's hold, so nav2 would drive again if its goal were alive."""
    time.sleep(max(STOP_HOLD_S, 1.0) + 0.2)


@pytest.mark.parametrize("driver", ["twin-dpad", "teleop-operator", ""])
def test_a_persons_wheels_end_the_goal(served, driver):
    client, bridge, nav2_tick, wheel_speeds = served
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    nav2_tick()
    assert wheel_speeds() != (0.0, 0.0), "the fake nav2 never drove -- the test proves nothing"
    headers = {"x-driver": driver} if driver else {}
    r = client.post("/wheels", json=FORWARD, headers=headers).json()
    assert r.get("executed"), r
    client.post("/wheels", json=ZERO, headers=headers)            # the release
    assert _wait(lambda: bridge.goal is None), "the goal outlived a person's held drive"
    _lapse()
    nav2_tick()
    assert wheel_speeds() == (0.0, 0.0), "nav2 drove on after the person let go"


@pytest.mark.parametrize("driver", ["brain", "ros"])
def test_an_autonomous_drivers_wheels_leave_the_goal(served, driver):
    client, bridge, nav2_tick, wheel_speeds = served
    client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0})
    client.post("/wheels", json=FORWARD, headers={"x-driver": driver})
    time.sleep(0.3)
    assert bridge.goal is not None and bridge.goal["state"] == "active"


def test_a_persons_zero_leaves_the_goal(served):
    """A zero is not driving (it never takes authority): no take-over."""
    client, bridge, nav2_tick, wheel_speeds = served
    client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0})
    client.post("/wheels", json=ZERO, headers={"x-driver": "twin-dpad"})
    time.sleep(0.3)
    assert bridge.goal is not None and bridge.goal["state"] == "active"


def test_a_refused_press_still_ends_the_goal(served, monkeypatch):
    """3.97: any move counts, even one the safety layer then refuses -- a
    person's press is the take-over. Here the vet refuses every wheel
    command (no wheel feedback, 3.265), and the goal still ends."""
    client, bridge, nav2_tick, wheel_speeds = served

    def no_feedback(self, left, right):
        raise WheelFeedbackLost("no fresh wheel feedback (test)")

    client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0})
    monkeypatch.setattr(SafetyController, "vet_wheel_velocity", no_feedback)
    r = client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"}).json()
    assert r.get("executed") is False and r.get("reason") == "no_feedback", r
    assert _wait(lambda: bridge.goal is None), "a refused press left the goal running"


def test_a_stream_reads_the_goal_about_once_a_second(served):
    """The goal read is a bridge request: a held press re-posts every
    250 ms (the joystick up to 10 a second), so a stream reads it at its
    start and then at most once a `watchdog_timeout_s` (1.0 s), not on each
    post. No goal is running, so no ending loop reads it either."""
    client, bridge, nav2_tick, wheel_speeds = served
    before = bridge.goal_reads
    t0 = time.monotonic()
    for i in range(20):
        speed = 2.0 + 0.05 * i                                     # a joystick's changing command
        r = client.post("/wheels", json={"left_rad_s": speed, "right_rad_s": speed},
                        headers={"x-driver": "twin-dpad"}).json()
        assert r.get("executed"), r
    elapsed = time.monotonic() - t0
    time.sleep(0.2)                                                # the last check's thread
    reads = bridge.goal_reads - before
    print(f"\n[3.335.C bar 5] 20 posts in {elapsed:.2f} s: {reads} goal reads")
    assert reads <= 1 + int(elapsed / 1.0), f"{reads} goal reads for one stream"


def test_a_failed_first_read_is_tried_again_within_the_stream(served):
    """Review (code-review): a bridge read that fails answers "no goal". A
    stream must not take that as checked for good: the goal still ends
    while the person keeps driving."""
    client, bridge, nav2_tick, wheel_speeds = served
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    bridge.fail_reads = 1
    end = time.monotonic() + 2.0
    while time.monotonic() < end and bridge.goal is not None:
        client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
        time.sleep(0.25)
    assert bridge.goal is None, "one failed read left the goal running for the whole stream"


def test_a_goal_accepted_mid_stream_is_ended_by_the_next_post(served):
    """Review (code-review): the person holding the robot can send a goal
    (a tap with the other finger); their next non-zero post ends it, as a
    verb after a tap ends the tap's goal (3.97)."""
    client, bridge, nav2_tick, wheel_speeds = served
    assert client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"}).json()["executed"]
    time.sleep(0.1)                                                # the stream's first check
    r = client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0},
                    headers={"x-driver": "twin-dpad"}).json()
    assert r["accepted"] is True, r
    client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
    assert _wait(lambda: bridge.goal is None), "a goal sent mid-stream outlived the next post"


def test_a_hung_bridge_never_holds_a_drive_post(served):
    """Review (Thermos): under `drive: direct` the goal read has no
    `ros_up` skip, so it runs off the post: a slow bridge must not hold the
    person's drive post (and the twin's release zero queued behind it)."""
    client, bridge, nav2_tick, wheel_speeds = served
    bridge.read_delay_s = 1.5
    t0 = time.monotonic()
    r = client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"}).json()
    took = time.monotonic() - t0
    print(f"\n[3.335.C review] drive post with a 1.5 s bridge: {took * 1000:.0f} ms")
    assert r.get("executed"), r
    assert took < 0.5, took
    t0 = time.monotonic()
    client.post("/wheels", json=ZERO, headers={"x-driver": "twin-dpad"})
    assert time.monotonic() - t0 < 0.5
    time.sleep(1.6)                                                # let the check's thread finish


def test_a_new_stream_after_a_release_reads_again(served):
    """A release ends the stream: the next press is a new take-over, and a
    goal sent in between is ended by it."""
    client, bridge, nav2_tick, wheel_speeds = served
    client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
    client.post("/wheels", json=ZERO, headers={"x-driver": "twin-dpad"})
    _lapse()
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    r = client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"}).json()
    assert r.get("executed"), r
    assert _wait(lambda: bridge.goal is None), "the second press did not end the goal"
