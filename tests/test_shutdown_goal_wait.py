# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""PLAN-ros-alignment.md 3.324 (3.268's follow-up 1): a shutdown WAITS,
bounded, for a nav2 goal's end.

3.268's signal Stop started the goal-ending loop on a daemon thread nobody
waited for, so the process could exit before the cancel reached the bridge;
a shutdown with no signal started none at all. Now the lifespan's `finally`
makes sure one runs (after the body's stop) and waits up to
`SHUTDOWN_GOAL_WAIT_S` for it to see nav2 report the goal over.

In process, against tests/test_ros_goals.py's stub bridge. The stub's cancel
is slowed so a daemon thread cannot win the race by luck.
"""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from tests.test_ros_goals import world_with
from tests.test_ros_world import FakeTruth
from tests.test_shutdown_stops import _keep_robot, _within, stand_in_handlers  # noqa: F401

SLOW_CANCEL_S = 0.2
SLACK_S = 0.5


@pytest.fixture(autouse=True)
def _no_secret(monkeypatch):
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.delenv("ROBOT_DRIVE", raising=False)


def _served(monkeypatch, events=None):
    """An app on the stub bridge whose cancel takes SLOW_CANCEL_S, and the
    robot it built; `events` records the body's stops and the bridge's
    cancels in order."""
    world, bridge = world_with(truth=FakeTruth(1.0, 1.0, 90.0))
    real_cancel = world.cancel_goal

    def slow_cancel():
        time.sleep(SLOW_CANCEL_S)
        out = real_cancel()
        if events is not None:
            events.append("cancel")
        return out

    world.cancel_goal = slow_cancel
    monkeypatch.setattr(server, "get_world", lambda *a, **kw: world)

    def dress(bot):
        if events is None:
            return
        real_stop = bot.stop

        def stop():
            events.append("stop")
            return real_stop()
        bot.stop = stop

    built = _keep_robot(monkeypatch, wrap=dress)
    return server.create_app(), world, bridge, built


def _goal(client):
    r = client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()
    assert r["accepted"] is True, r


def _shut(app, body):
    """`body(client)` inside the lifespan (on a portal thread, so no signal
    handler is chained); the seconds the lifespan's shutdown took."""
    client = TestClient(app)
    client.__enter__()
    body(client)
    t0 = time.monotonic()
    client.__exit__(None, None, None)
    return time.monotonic() - t0


# ---------- criterion 1: the cancel reaches the bridge before the lifespan returns ----------


def test_a_shutdown_with_no_signal_ends_a_live_goal(monkeypatch):
    app, _, bridge, _ = _served(monkeypatch)
    _shut(app, _goal)
    assert bridge.cancelled >= 1 and bridge.goal is None, (bridge.cancelled, bridge.goal)


def test_a_sigterm_shutdown_waits_for_the_goal_end(monkeypatch, stand_in_handlers):  # noqa: F811
    import signal
    app, _, bridge, built = _served(monkeypatch)

    def body(client):
        _goal(client)
        stops = built["robot"].stop_count
        signal.raise_signal(signal.SIGTERM)
        assert _within(lambda: built["robot"].stop_count > stops)

    async def go():
        async with app.router.lifespan_context(app):
            await asyncio.to_thread(body, TestClient(app))
    asyncio.run(go())
    # The lifespan has returned: the daemon thread's cancel must be in already.
    assert bridge.cancelled >= 1 and bridge.goal is None, (bridge.cancelled, bridge.goal)


@pytest.mark.timing
def test_a_shutdown_with_no_goal_does_not_wait(monkeypatch):
    app, _, bridge, _ = _served(monkeypatch)
    took = _shut(app, lambda client: None)
    assert bridge.cancelled == 0
    assert took < SLOW_CANCEL_S, took


@pytest.mark.timing
def test_a_slow_close_does_not_use_up_the_goal_wait(monkeypatch):
    """Review: the bound ran from the goal end's start, before the drain
    and close(); a close slower than the bound left the wait none, and the
    process exited with the cancel unconfirmed. It runs from the wait's own
    start now."""
    app, world, bridge, built = _served(monkeypatch)
    world.cancel_goal_real = world.cancel_goal

    def body(client):
        _goal(client)
        # The cancel lands ~0.3 s after close() returns (1.5 s: this 1.3 s and the stub's
        # 0.2 s, against close()'s 1.2 s): inside the bound from the wait, past it from the start.
        world.cancel_goal = lambda: (time.sleep(server.SHUTDOWN_GOAL_WAIT_S + 0.3),
                                     world.cancel_goal_real())[1]
        built["robot"].close = lambda: time.sleep(server.SHUTDOWN_GOAL_WAIT_S + 0.2)

    _shut(app, body)
    assert bridge.cancelled >= 1 and bridge.goal is None, (bridge.cancelled, bridge.goal)


# ---------- criterion 2: the wait is bounded ----------


@pytest.mark.timing
def test_a_hung_cancel_holds_shutdown_no_longer_than_the_bound(monkeypatch):
    app, world, bridge, _ = _served(monkeypatch)

    def body(client):
        _goal(client)
        world.cancel_goal = lambda: time.sleep(5.0)

    took = _shut(app, body)
    assert took <= server.SHUTDOWN_GOAL_WAIT_S + SLACK_S, took
    assert took >= server.SHUTDOWN_GOAL_WAIT_S * 0.9, f"never waited: {took}"


@pytest.mark.timing
def test_a_hung_goal_read_holds_shutdown_no_longer_than_the_bound(monkeypatch):
    app, world, bridge, _ = _served(monkeypatch)

    def body(client):
        _goal(client)
        world.get_goal = lambda: time.sleep(5.0)

    took = _shut(app, body)
    assert took <= server.SHUTDOWN_GOAL_WAIT_S + SLACK_S, took


def test_the_bound_is_no_longer_than_the_signal_stops_wait():
    assert server.SHUTDOWN_GOAL_WAIT_S <= server.SIGNAL_STOP_WAIT_S


# ---------- criterion 4: the stop comes first ----------


def test_the_wheels_stop_before_the_cancel(monkeypatch):
    events = []
    app, _, bridge, _ = _served(monkeypatch, events)

    def body(client):
        _goal(client)
        events.clear()

    _shut(app, body)
    assert "cancel" in events and "stop" in events, events
    assert events.index("stop") < events.index("cancel"), events
