# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_ros_silent_stop.py

`PLAN-ros-alignment.md` 3.254: a standing `ros` wheel command stops once the
actuator has been silent for `ROS_SILENCE_S` -- the point the robot server
already calls ROS down -- not at the 1.0 s watchdog (B3.1), which stays as it
is. Before it, a 0.30 m/s command drove on for 0.95-0.97 s, 0.29 m after
the container died (3.250's measurement, repeated in 3.254).

Measured on ground truth: the sim world's pose, never a reading the server
uses. The harness is `tests/test_ros_fallback.py`'s: a real app in
`drive: ros`, the actuator plugin's 20 Hz `/wheels` heartbeat played by a
thread, "the container dies" the heartbeat stopping and the bridge refusing.
"""

import math
import time

import pytest

import robot.server as server
from tests.conftest import asgi_client
from tests.test_ros_fallback import Stack

SPEED_M_S = 0.30
CELL_M = 0.30                                    # starter_house: a cell is 30 cm
# Criterion 1's bars (the section file): ROS_SILENCE_S + one wheel tick, plus
# 0.05 s for the event loop and the 10 ms pose sampling; distance at the speed.
STOP_BAR_S = server.ROS_SILENCE_S + server.WHEEL_LOOP_INTERVAL_S + 0.05
STOP_BAR_M = SPEED_M_S * STOP_BAR_S
# The setup's progress check (3.254.A): wait for the distance, not for a fixed
# time. The body moves in whole ticks, so 0.4 s left about 8 mm of room.
SETUP_M = 0.10
SETUP_MAX_S = 3.0


@pytest.fixture
def stack(monkeypatch):
    s = Stack(monkeypatch)
    yield s
    s.close()


def _drive(stack):
    """ROS up, and a 0.30 m/s forward standing through its actuator."""
    stack.ros_up()
    time.sleep(0.3)
    r = stack.inner.get_wheel_state()["wheel_radius_m"]
    p0 = stack.pose()
    stack.chain.command = (SPEED_M_S / r, SPEED_M_S / r)
    t0 = time.monotonic()
    while stack.pose() == p0:                         # until a post has reached the wheels
        assert time.monotonic() - t0 < 1.0, "the command never reached the wheels"
        time.sleep(0.005)


def _metres(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1]) * CELL_M


def _wait_until_driven(stack, metres):
    """Until the robot has moved `metres` from here, `SETUP_MAX_S` at most."""
    start, t0 = stack.pose(), time.monotonic()
    while (moved := _metres(start, stack.pose())) < metres:
        assert time.monotonic() - t0 < SETUP_MAX_S, f"the command was not driving: {moved:.3f} m"
        time.sleep(0.01)


def _kill(stack):
    """The container dies as test_ros_fallback kills it, but the command
    stays as the plugin last posted it (`ros_down` zeroes the chain's own
    command, which the dead heartbeat can no longer post anyway)."""
    stack.bridge_up = False
    stack.alive.clear()
    stack._beat.join()


def _last_motion(stack, watch_s=2.0):
    """Seconds from now to the robot's last motion, and metres moved."""
    t0, p0 = time.monotonic(), stack.pose()
    prev, last = p0, t0
    while time.monotonic() - t0 < watch_s:
        time.sleep(0.01)
        p = stack.pose()
        if p != prev:
            prev, last = p, time.monotonic()
    return last - t0, _metres(p0, prev)


def test_a_standing_ros_command_stops_at_ros_silence(stack):
    """Criterion 1."""
    _drive(stack)
    _wait_until_driven(stack, SETUP_M)
    _kill(stack)
    # The silence began at the last post, not at the join: count from there.
    age = stack.client.get("/health").json()["drive"]["ros_post_age_s"]
    after_s, metres = _last_motion(stack)
    after_s += age
    assert after_s <= STOP_BAR_S, f"drove on for {after_s:.3f} s after the last post"
    assert metres <= STOP_BAR_M, f"drove {metres:.3f} m after ROS died"
    # Recorded, once for the silence. (The watchdog, unchanged, still fires
    # at 1.0 s and records its own stop on top: B3.1 is not replaced.)
    counts = stack.client.get("/health").json()["refusal_counts"]
    assert counts.get("ros_unavailable") == 1, counts


def test_a_hiccup_under_ros_silence_changes_nothing(stack):
    """Criterion 2: the heartbeat pauses and resumes. The gap is the pause
    plus up to a heartbeat period before it and the first post's latency
    after, so the pause is 0.30 s, not nearer 0.5 s (review)."""
    _drive(stack)
    time.sleep(0.2)
    stops = stack.robot.stop_count
    refusals = stack.client.get("/health").json().get("refusal_counts", {}).get("ros_unavailable", 0)
    stack.alive.clear()
    stack._beat.join()
    before = stack.pose()
    time.sleep(0.30)
    stack.ros_up()                                     # the posts resume, same command
    time.sleep(0.25)
    assert stack.robot.stop_count == stops, "a hiccup under ROS_SILENCE_S stopped the robot"
    assert stack.client.get("/health").json().get("refusal_counts", {}).get("ros_unavailable", 0) == refusals
    assert _metres(before, stack.pose()) >= 0.13, "the robot did not keep moving through it"


def test_the_fallback_drives_after_the_silent_stop(stack):
    """Criterion 3: the stop is once per silence -- a person's verb on the
    fallback, later in the same outage, runs its whole move."""
    _drive(stack)
    time.sleep(0.2)
    _kill(stack)
    stack.chain.die()
    time.sleep(server.ROS_SILENCE_S + 0.3)             # stopped by now
    stops = stack.robot.stop_count
    before = stack.pose()
    reply = stack.act("FORWARD")
    assert reply.get("executed") is True and reply["result"].get("via") == "direct-fallback", reply
    assert abs(_metres(before, stack.pose()) * 100 - 30.0) <= 0.5
    time.sleep(0.3)                                    # and no stop lands after it either
    assert stack.robot.stop_count == stops


def test_drive_direct_is_unaffected(monkeypatch):
    """Criterion 4: under drive: direct a person's standing /wheels command,
    with no ROS anywhere, still drives past ROS_SILENCE_S."""
    monkeypatch.setenv("ROBOT_DRIVE", "direct")
    monkeypatch.setenv("SIM_MAP", "starter_house")
    built = {}
    real = server.get_robot

    def keep(*a, **kw):
        built["robot"] = real(*a, **kw)
        return built["robot"]

    monkeypatch.setattr(server, "get_robot", keep)
    with asgi_client(server.create_app()) as client:
        world = built["robot"].world
        r = built["robot"].get_wheel_state()["wheel_radius_m"]
        reply = client.post("/wheels", json={"left_rad_s": SPEED_M_S / r, "right_rad_s": SPEED_M_S / r},
                            headers={"x-driver": "twin-dpad"}).json()
        assert reply.get("executed") is True, reply
        time.sleep(server.ROS_SILENCE_S + 0.1)
        at = (world.x, world.y)
        time.sleep(0.15)
        assert (world.x, world.y) != at, "drive: direct's standing command stopped at ROS_SILENCE_S"
