# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""PLAN-ros-alignment.md 3.268 (Y4 of PLAN-body-agnostic.md): a graceful
shutdown COMMANDS a stop.

The robot server's lifespan `finally` cancelled its loops -- the watchdog
among them -- and never told the body to stop, so on SIGTERM the wheels
stopped only by silence (the board's 200 ms heartbeat). Now it calls
`robot.stop()` then `close()`, each guarded, before the loops go.

Criterion (a) is here, in process. Criterion (b), the live SIGTERM timing,
is `control/drills.py`'s `sigterm` drill; its log is in the section file.
"""

import asyncio
import threading
import time

import pytest
from fastapi.testclient import TestClient

import robot.server as server


@pytest.fixture(autouse=True)
def _no_secret(monkeypatch):
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.delenv("ROBOT_DRIVE", raising=False)


def _keep_robot(monkeypatch, wrap=None):
    """create_app() builds its own robot; keep a handle on it (and let a
    test dress it before the app sees it)."""
    real, built = server.get_robot, {}

    def keep(*a, **kw):
        bot = real(*a, **kw)
        if wrap is not None:
            wrap(bot)
        built["robot"] = bot
        return bot

    monkeypatch.setattr(server, "get_robot", keep)
    return built


def _wheels(robot):
    w = robot.get_wheel_state()
    return w["left"]["velocity_rad_s"], w["right"]["velocity_rad_s"]


def _drive(client):
    r = client.post("/wheels", json={"left_rad_s": 1.0, "right_rad_s": 1.0},
                    headers={"x-driver": "brain"}).json()
    assert r["executed"] is True, r


# ---------- criterion (a) ----------


def test_a_shutdown_while_driving_commands_a_stop(monkeypatch):
    """(a): after app shutdown the backend has recorded a stop, and the
    standing command is zero. Fails at the fork point: the `finally` only
    cancelled the loops, so the command stood (the body kept it)."""
    built = _keep_robot(monkeypatch)
    app = server.create_app()
    with TestClient(app) as client:
        robot = built["robot"]
        _drive(client)
        assert _wheels(robot) != (0.0, 0.0)
        stops_before = robot.stop_count
    assert robot.stop_count > stops_before
    assert _wheels(robot) == (0.0, 0.0)


def test_the_stop_comes_before_close(monkeypatch):
    """`robot.stop()` then `close()`: a body whose close releases its device
    is told to stop while it can still hear."""
    calls = []

    def dress(bot):
        real_stop = bot.stop

        def stop():
            calls.append("stop")
            return real_stop()
        bot.stop = stop
        bot.close = lambda: calls.append("close")

    _keep_robot(monkeypatch, dress)
    with TestClient(server.create_app()):
        calls.clear()
    assert calls[:2] == ["stop", "close"], calls


def test_a_stop_that_raises_still_closes_and_shuts_down(monkeypatch):
    """A backend whose stop raises: close still runs and the shutdown
    completes (the loops are cancelled after both, unguarded by either)."""
    closed = []

    def dress(bot):
        def stop():
            raise RuntimeError("the serial line is gone")
        bot.stop = stop
        bot.close = lambda: closed.append(True)

    _keep_robot(monkeypatch, dress)
    app = server.create_app()
    with TestClient(app):
        pass                          # exiting must not raise
    assert closed == [True]


def test_a_close_that_raises_does_not_stop_the_shutdown(monkeypatch):
    def dress(bot):
        def close():
            raise OSError("bad file descriptor")
        bot.close = close

    built = _keep_robot(monkeypatch, dress)
    with TestClient(server.create_app()) as client:
        _drive(client)
        stops = built["robot"].stop_count
    assert built["robot"].stop_count > stops


def test_a_wrapper_with_no_close_closes_the_body_it_wraps(monkeypatch):
    """Under `drive: ros` the robot is a wrapper with no close of its own;
    the body under it (`inner`, the HardwareRobot on the car) is closed."""
    closed = []

    class Inner:
        def close(self):
            closed.append(True)

    def dress(bot):
        bot.inner = Inner()

    _keep_robot(monkeypatch, dress)
    with TestClient(server.create_app()):
        pass
    assert closed == [True]


def test_a_body_with_no_close_is_only_stopped(monkeypatch):
    """`close()` is optional on the contract: MockRobot has none."""
    built = _keep_robot(monkeypatch)
    with TestClient(server.create_app()):
        robot = built["robot"]
        assert not hasattr(robot, "close")
        stops = robot.stop_count
    assert robot.stop_count > stops


def test_the_stop_does_not_wait_for_a_verb_holding_the_motion_lock(monkeypatch):
    """Stop while a loop holds the lock: a direct verb holds `motion_lock`
    for as long as it drives. The shutdown's stop takes no lock (as /stop
    does not), so it lands at once and the verb ends on the stop count
    (3.22) -- it does not wait out the verb's 5 s. The lifespan runs on its
    own event loop here; the verb comes through a client with none."""
    built = _keep_robot(monkeypatch)
    app = server.create_app()
    robot = built["robot"]
    inside, ended = threading.Event(), {}

    def long_verb(*a, **kw):
        inside.set()
        stops0 = robot.stop_count
        t0 = time.monotonic()
        while robot.stop_count == stops0 and time.monotonic() - t0 < 5.0:
            time.sleep(0.005)
        ended["by_stop"] = robot.stop_count != stops0
        ended["after_s"] = time.monotonic() - t0
        return {"action": "look_left"}

    monkeypatch.setattr(robot, "verb_plan", lambda *a, **kw: None, raising=False)
    monkeypatch.setattr(robot, "look_left", long_verb, raising=False)
    # close() only once the verb is done writing (review: a close under a
    # running verb let its next write land on a closed, or reused, fd).
    monkeypatch.setattr(robot, "close", lambda: ended.setdefault(
        "verb_done_at_close", "by_stop" in ended), raising=False)
    reply = {}

    async def lifespan_around_a_verb():
        async with app.router.lifespan_context(app):
            t = threading.Thread(target=lambda: reply.setdefault("r", TestClient(app).post(
                "/action", json={"action": "LOOK_LEFT"},
                headers={"x-driver": "twin-dpad"}).json()))
            t.start()
            assert await asyncio.to_thread(inside.wait, 5.0), "the verb never started"
            reply["t0"] = time.monotonic()
        reply["shutdown_s"] = time.monotonic() - reply["t0"]
        await asyncio.to_thread(t.join, 6.0)

    asyncio.run(lifespan_around_a_verb())
    assert ended.get("by_stop") is True, ended
    assert ended.get("verb_done_at_close") is True, ended
    assert reply["shutdown_s"] < 2.0, reply
    assert ended["after_s"] < 4.0, ended
    assert reply["r"]["executed"] is True, reply


# ---------- the stop AT the signal (the change of scope, option A) ----------
#
# uvicorn's own handler reaches the lifespan's shutdown 100-200 ms after the
# signal (its 0.1 s tick, then a fixed 0.1 s sleep), so the server chains a
# stop in front of it. Here the lifespan runs on the test's MAIN thread (as
# under uvicorn), a recorder stands in for uvicorn's `handle_exit`, and the
# routes are called through a client with no lifespan of its own.


@pytest.fixture
def stand_in_handlers():
    """A Python handler on SIGTERM and SIGINT standing in for uvicorn's,
    recording what reached it; the real ones are put back after."""
    import signal
    seen = []
    saved = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}

    def handle_exit(signum, frame):
        seen.append(signum)

    for s in saved:
        signal.signal(s, handle_exit)
    yield seen, handle_exit
    for s, h in saved.items():
        signal.signal(s, h)


def _within(cond, timeout_s=2.0):
    t0 = time.monotonic()
    while not cond() and time.monotonic() - t0 < timeout_s:
        time.sleep(0.005)
    return cond()


def _run_lifespan(app, body):
    """`body(client)` inside the app's lifespan, run on this (main) thread."""
    async def go():
        async with app.router.lifespan_context(app):
            await asyncio.to_thread(body, TestClient(app))
    asyncio.run(go())


def test_a_sigterm_stops_the_wheels_at_once_and_reaches_uvicorns_handler(
        monkeypatch, stand_in_handlers):
    import signal
    seen, handle_exit = stand_in_handlers
    built = _keep_robot(monkeypatch)
    app = server.create_app()
    out = {}

    def body(client):
        robot = built["robot"]
        _drive(client)
        stops = robot.stop_count
        signal.raise_signal(signal.SIGTERM)
        out["stopped"] = _within(lambda: robot.stop_count > stops)
        out["wheels"] = _wheels(robot)
        out["seen"] = list(seen)
        out["battery"] = client.get("/battery").json()["ladder"]["request"]
        out["why"] = client.get("/health").json().get("last_stop_reason")

    _run_lifespan(app, body)
    assert out["stopped"] and out["wheels"] == (0.0, 0.0), out
    assert out["seen"] == [signal.SIGTERM], out          # uvicorn's handler still ran
    assert out["battery"] is None, out      # a restart is no person's Shut down
    # Named as the server's, not "server-shutdown pressed Stop".
    assert "shutting down" in out["why"]["detail"], out["why"]
    # Put back as found once the lifespan ends.
    assert signal.getsignal(signal.SIGTERM) is handle_exit
    assert signal.getsignal(signal.SIGINT) is handle_exit


def test_a_move_inside_the_window_is_refused_and_a_stop_is_not(monkeypatch, stand_in_handlers):
    """Between the signal and uvicorn closing its socket (100-200 ms), a
    post must not drive again: the brain is refused by the shutdown's Stop
    latch, a person by `shutting_down`; ROS's posts are held at zero. A
    stop still gets through."""
    import signal
    built = _keep_robot(monkeypatch)
    app = server.create_app()
    out = {}

    def body(client):
        robot = built["robot"]
        _drive(client)
        stops = robot.stop_count
        signal.raise_signal(signal.SIGTERM)
        assert _within(lambda: robot.stop_count > stops)
        cmd = {"left_rad_s": 1.0, "right_rad_s": 1.0}
        out["brain"] = client.post("/wheels", json=cmd, headers={"x-driver": "brain"}).json()
        out["person"] = client.post("/wheels", json=cmd,
                                    headers={"x-driver": "twin-dpad"}).json()
        out["ros"] = client.post("/wheels", json=cmd, headers={"x-driver": "ros"}).json()
        out["verb"] = client.post("/action", json={"action": "FORWARD"},
                                  headers={"x-driver": "twin-dpad"}).json()
        out["brain_verb"] = client.post("/action", json={"action": "FORWARD"},
                                        headers={"x-driver": "brain"}).json()
        out["wheels"] = _wheels(robot)
        out["stop"] = client.post("/stop", headers={"x-driver": "brain"}).json()

    _run_lifespan(app, body)
    assert out["wheels"] == (0.0, 0.0), out
    for who in ("brain", "person", "verb", "brain_verb"):
        assert out[who]["executed"] is False, (who, out[who])
    assert out["person"]["reason"] == "shutting_down", out["person"]
    assert out["verb"]["reason"] == "shutting_down", out["verb"]
    # ROS's post is answered with a zero (held), never a move.
    assert (out["ros"].get("ignored") is True
            or out["ros"].get("applied") == {"left_rad_s": 0.0, "right_rad_s": 0.0}), out["ros"]
    assert out["stop"]["executed"] is True, out["stop"]


def test_sigint_and_a_second_sigterm_reach_uvicorns_handler_as_before(
        monkeypatch, stand_in_handlers):
    import signal
    seen, _ = stand_in_handlers
    built = _keep_robot(monkeypatch)

    app = server.create_app()
    out = {}

    def body(client):
        robot = built["robot"]
        stops = robot.stop_count
        # One at a time: a second SIGTERM pending before the first is handled
        # merges into it (POSIX), which is the kernel, not this server.
        for n, sig in enumerate((signal.SIGTERM, signal.SIGTERM, signal.SIGINT), 1):
            signal.raise_signal(sig)
            assert _within(lambda: len(seen) >= n), seen
        _within(lambda: robot.stop_count > stops)
        time.sleep(0.1)
        out["stops"] = robot.stop_count - stops
        out["seen"] = list(seen)

    _run_lifespan(app, body)
    assert out["seen"] == [signal.SIGTERM, signal.SIGTERM, signal.SIGINT], out
    assert out["stops"] == 1, out                 # one signal stop, not one per signal


def test_a_failing_stop_still_lets_uvicorn_take_the_signal(monkeypatch, stand_in_handlers):
    """The signal's stop raises: uvicorn's handler was still called (the
    server exits), and the lifespan still ends cleanly."""
    import signal
    seen, _ = stand_in_handlers
    tried = []

    def dress(bot):
        def stop():
            tried.append(True)
            raise RuntimeError("the serial line is gone")
        bot.stop = stop

    _keep_robot(monkeypatch, dress)
    app = server.create_app()

    def body(client):
        signal.raise_signal(signal.SIGTERM)
        assert _within(lambda: bool(tried))

    _run_lifespan(app, body)                      # must not raise
    assert seen == [signal.SIGTERM]
    assert len(tried) >= 2                        # the signal's, then the lifespan's


def test_a_default_handler_is_left_alone(monkeypatch):
    """Over SIG_DFL there is no graceful shutdown to chain onto: nothing is
    installed (the lifespan's stop still covers a graceful exit)."""
    import signal
    saved = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    try:
        _keep_robot(monkeypatch)
        app = server.create_app()
        seen = {}
        _run_lifespan(app, lambda c: seen.setdefault("h", signal.getsignal(signal.SIGTERM)))
        assert seen["h"] is signal.SIG_DFL
    finally:
        signal.signal(signal.SIGTERM, saved)


def test_off_the_main_thread_nothing_is_installed(monkeypatch, stand_in_handlers):
    """TestClient runs the lifespan on a portal thread: signals cannot be
    set there, and nothing tries."""
    import signal
    _, handle_exit = stand_in_handlers
    _keep_robot(monkeypatch)
    with TestClient(server.create_app()):
        assert signal.getsignal(signal.SIGTERM) is handle_exit


# ---------- criterion (b), live: the drill (control/drills.py) ----------
#
# The full 20-run measurement is in the section file. These run the same
# drill briefly so a regression fails the suite: the robot server under
# ROBOT_MODE=hardware SIM_MOTOR_BOARD=fake, SIGTERM while driving.


@pytest.mark.parametrize("launcher", ["uvicorn", "locked_serve"])
def test_a_sigterm_while_driving_is_stopped_by_a_command_not_the_heartbeat(launcher):
    """At the fork point every zero came from the board's own heartbeat
    (282-378 ms). Now the server commands it (`T:1`), under both launchers
    the repo uses (run.sh's locked_serve and plain uvicorn)."""
    from control.drills import sigterm_drill
    out = sigterm_drill(runs=2, launcher=launcher)
    assert out["summary"]["valid"] == 2, out
    assert out["summary"]["causes"] == ["T:1"], out


@pytest.mark.timing
def test_a_sigterm_while_driving_zeroes_the_board_within_100_ms():
    """3.268 (b)'s bar, pinned: 100 ms from the signal to the board's zero
    setpoints (the 20-run measurement: the section file)."""
    from control.drills import SIGTERM_BAR_S, sigterm_drill
    out = sigterm_drill(runs=5)
    assert out["summary"]["valid"] == 5, out
    assert out["summary"]["max_ms"] <= SIGTERM_BAR_S * 1000, out


def test_a_persons_shut_down_inside_the_signals_window_is_the_signals(
        monkeypatch, stand_in_handlers):
    """Both reviews raised it; the fix that started a power-off there was
    worse (the body closed under it, the process exit cutting it part-way).
    So a Shut down in the window is refused 409 `server_restarting`: the
    twin shows a refusal and clears its banner, never a shutdown underway."""
    import signal
    built = _keep_robot(monkeypatch)
    app = server.create_app()
    out = {}

    def body(client):
        robot = built["robot"]
        stops = robot.stop_count
        signal.raise_signal(signal.SIGTERM)
        assert _within(lambda: robot.stop_count > stops)
        r = client.post("/power/shutdown", headers={"x-driver": "twin-dpad"})
        out["r"] = (r.status_code, r.json())

    _run_lifespan(app, body)
    assert out["r"][0] == 409, out
    assert out["r"][1]["detail"].startswith("server_restarting"), out


def _shutdown_done(app):
    steps = TestClient(app).get("/battery").json()["ladder"]["shutdown"]   # no lifespan
    return any(st["step"] == "poweroff" for st in steps)


def test_a_running_power_off_keeps_the_body_open(monkeypatch):
    """A power-off running at shutdown stops the wheels itself; close()
    under it would make its next stop write to a closed body (review)."""
    closed = []

    def dress(bot):
        bot.close = lambda: closed.append(True)

    built = _keep_robot(monkeypatch, dress)
    app = server.create_app()
    gate = threading.Event()
    syncing = threading.Event()

    def slow_sync():                  # the power-off's flush, held until the app is down
        syncing.set()
        gate.wait(5.0)
    monkeypatch.setattr(server.os, "sync", slow_sync)
    try:
        with TestClient(app) as client:
            r = client.post("/power/shutdown", headers={"x-driver": "twin-dpad"}).json()
            assert r["started"] is True, r
            assert syncing.wait(5.0)
    finally:
        gate.set()
    # The power-off thread ends before the next test runs.
    assert _within(lambda: _shutdown_done(app), 5.0)
    assert closed == []


def test_close_waits_for_a_signal_stop_still_running(monkeypatch, stand_in_handlers):
    """Thermos (3.268): a signal stop slower than SIGNAL_STOP_WAIT_S must not
    have close() run under it; the body is left for the process exit."""
    import signal
    monkeypatch.setattr(server, "SIGNAL_STOP_WAIT_S", 0.05)
    release, entered, closed = threading.Event(), threading.Event(), []

    def dress(bot):
        real = bot.stop

        def slow_stop():
            if threading.current_thread().name == "signal-stop":
                entered.set()
                release.wait(2.0)
            return real()
        bot.stop = slow_stop
        bot.close = lambda: closed.append(True)

    _keep_robot(monkeypatch, dress)
    app = server.create_app()

    def body(client):
        signal.raise_signal(signal.SIGTERM)
        assert entered.wait(2.0)

    try:
        _run_lifespan(app, body)
    finally:
        release.set()
    assert closed == []
