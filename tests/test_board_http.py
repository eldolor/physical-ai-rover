# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_board_http.py

PLAN-ros-alignment.md 3.217: the motor board's commands over its web route,
for a board whose serial receive is dead. The body is the real backend,
`HardwareRobot`, with `command_url` set: commands go to the fake board's
HTTP face (`FakeEsp32Http`), feedback comes back over its pty. Criteria 1-6
and 8 are here in order; 7 (serial untouched) is the rest of the suite.
"""

import random
import time

import pytest
from robot.board_http import COMMAND_STALE_S, COMMAND_TIMEOUT_S, HttpCommandSender
from robot.hardware_robot import HEARTBEAT_MS, HardwareRobot
from tests.rover_geometry import WHEEL_RADIUS_M
from robot.interface import WheelFeedbackLost
from sim.fake_esp32 import BOARD_LOOP_S, FakeEsp32, FakeEsp32Http
from sim.maps.scaled_house import build_scaled_world
from sim.mock_robot import MockRobot

SPEED = 0.2 / WHEEL_RADIUS_M        # rad/s for 0.2 m/s


def _wait(cond, timeout=2.0, step=0.005):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(step)
    return cond()


def _car(delay_s=0.0):
    body = MockRobot(build_scaled_world(), render=False)
    board = FakeEsp32(body)
    face = FakeEsp32Http(board, delay_s=delay_s)
    robot = HardwareRobot(board.path, sensors=body, command_url=face.url)
    assert _wait(lambda: robot.get_wheel_state()["usable"]), "no first frame"
    return robot, board, face, body


@pytest.fixture
def car():
    made = _car()
    yield made
    made[0].close()
    made[2].close()
    made[1].close()


@pytest.fixture
def slow_car():
    """Every reply held 30 ms: above the 24 ms median measured on the Rover."""
    made = _car(delay_s=0.03)
    yield made
    made[0].close()
    made[2].close()
    made[1].close()


def _drive(robot, seconds, speed=SPEED):
    """Hold a speed as the robot server's wheel loop does: every 50 ms."""
    end = time.monotonic() + seconds
    robot.set_wheel_velocity(speed, speed)
    while time.monotonic() < end:
        time.sleep(0.05)
        robot.advance(0.05)


def test_the_windows_fit_inside_the_boards_heartbeat():
    # One timeout and one retry must land before the board stops itself.
    assert COMMAND_TIMEOUT_S * 1000 < HEARTBEAT_MS / 2 + 1
    assert COMMAND_TIMEOUT_S < COMMAND_STALE_S < 1.0


@pytest.mark.parametrize("url", ["https://10.0.0.1", "http://", "http://u:p@10.0.0.1",
                                 "http://10.0.0.1/js", "http://10.0.0.1/?x=1", "10.0.0.1",
                                 "http://rover.local", "http://localhost:8080"])
def test_only_a_bare_http_host_is_a_command_url(url):
    with pytest.raises(ValueError):
        HttpCommandSender(url)


# ---- criterion 1: it drives, and nothing goes down the serial line ----------

def test_it_drives_a_metre_and_the_serial_line_carries_no_command(car):
    robot, board, face, body = car
    start = body.get_wheel_state()
    _drive(robot, 5.0)                      # 0.2 m/s for 5 s
    robot.stop()
    assert _wait(lambda: board.setpoint == [0.0, 0.0])
    time.sleep(0.2)
    def left(state):
        return state["left"]["position_rad"]
    truth = (left(body.get_wheel_state()) - left(start)) * WHEEL_RADIUS_M
    assert truth > 0.9, f"drove {truth:.3f} m"
    assert abs(left(robot.get_wheel_state()) * WHEEL_RADIUS_M - truth) < 0.01
    assert len(face.wheel_commands()) > 50
    assert board.lines_in == len(face.received), "a command went down the pty"
    # The set-up went the same way, heartbeat first.
    assert [c["T"] for _, c in face.received[:2]] == [136, 131]
    assert board.heartbeat_ms == HEARTBEAT_MS


# ---- criterion 2: a stop is not delayed by the network ----------------------

def test_a_stop_returns_at_once_and_lands_within_150_ms(slow_car):
    robot, board, _, _ = slow_car
    for i in range(200):
        robot.set_wheel_velocity(SPEED, SPEED)
        assert _wait(lambda: board.setpoint != [0.0, 0.0], timeout=1.0), i
        t0 = time.monotonic()
        robot.stop()
        took = time.monotonic() - t0
        assert took < 0.020, f"stop() took {took * 1000:.1f} ms on try {i}"
        assert _wait(lambda: board.setpoint == [0.0, 0.0], timeout=0.150 - took, step=0.002), \
            f"the board still drove 150 ms after stop {i}"


# ---- criterion 3: a stale speed never follows a stop ------------------------

def test_the_board_ends_on_the_last_command_issued():
    rng = random.Random(3217)
    body = MockRobot(build_scaled_world(), render=False)
    board = FakeEsp32(body)
    face = FakeEsp32Http(board, delay_s=lambda: rng.choice((0.0, 0.0, 0.0, 0.001, 0.005, 0.04)))
    sender = HttpCommandSender(face.url)
    pick = random.Random(1)
    try:
        for trial in range(1000):
            last = None
            for _ in range(pick.randint(1, 6)):
                speed = pick.choice((0.0, 0.0, 0.1, 0.2, -0.1))
                last = {"T": 1, "L": speed, "R": speed}
                assert sender.submit(last)
                if pick.random() < 0.3:
                    time.sleep(pick.choice((0.001, 0.01)))
            assert sender.flush(2.0), trial
            got = face.wheel_commands()[-1][1]
            assert got == last, f"trial {trial}: issued {last}, the board ended on {got}"
            assert board.setpoint == [last["L"], last["R"]]
    finally:
        sender.close()
        face.close()
        board.close()


def test_a_speed_the_host_gave_up_on_does_not_outlive_the_stop_after_it(car):
    # Review: the board acts on request A late, after the host timed out and
    # delivered the stop. The stop is said again, so A runs until that
    # repeat, not until the heartbeat. 3.257: the fake holds A until the
    # board has handled the stop (an order, not a race against the host's
    # timeout), and the test reads the board's setpoint record, not samples.
    robot, board, face, _ = car
    def is_stop(cmd):
        return cmd.get("T") == 1 and not cmd.get("L") and not cmd.get("R")
    # The set-up is in, the first frame's too (3.451), so the next request is
    # A, and A is at the board before the stop is issued (else the stop would
    # replace it unsent).
    assert _wait(lambda: robot.frames >= 2) and robot._http.flush(2.0)
    face.late_next(n=1, behind=is_stop)
    log = board.setpoint_history()
    start = log[-1][0] if log else 0
    asked, before = face.requests, len(face.wheel_commands())
    robot.set_wheel_velocity(SPEED, SPEED)
    assert _wait(lambda: face.requests > asked)
    robot.stop()

    def after():
        return [e for e in board.setpoint_history() if e[0] > start]
    # Generous: only a broken sender takes this long; nothing is timed.
    assert _wait(lambda: any(e[2] != (0.0, 0.0) for e in after())
                 and after()[-1][2] == (0.0, 0.0), timeout=5.0), after()
    late = next(i for i, e in enumerate(after()) if e[2] != (0.0, 0.0))
    landed, ended = after()[late], after()[late + 1]
    assert landed[3] == "T:1", landed
    assert ended[2] == (0.0, 0.0) and ended[3] == "T:1", \
        f"the heartbeat, not the repeat, ended the late speed: {after()}"
    # Not `heartbeat_stopped`: it turns True 200 ms after the last repeat,
    # wheels already at zero, so reading it would be a race again.
    # The board's own order agrees: the stop was handled before A was.
    kinds = ["stop" if is_stop(c) else "speed" for _, c in face.wheel_commands()[before:]]
    assert kinds[:3] == ["stop", "speed", "stop"], kinds


def test_a_set_up_command_never_answered_cannot_hold_a_stop_or_let_a_speed_past():
    # Review: set-up went first and was retried for ever, with the stop
    # behind it.
    body = MockRobot(build_scaled_world(), render=False)
    board = FakeEsp32(body)
    face = FakeEsp32Http(board)
    sender = HttpCommandSender(face.url)
    try:
        assert sender.submit({"T": 1, "L": 0.2, "R": 0.2}) and sender.flush(1.0)
        face.lose_next(n=10_000, hang_s=0.3)
        sender.submit({"T": 136, "cmd": 200})
        time.sleep(COMMAND_STALE_S + 0.1)
        assert sender.submit({"T": 1, "L": 0.2, "R": 0.2}) is False     # no speed past it
        face.lose_next(n=0)
        # The stop that took its place lands although the set-up is still
        # ahead of it in time.
        assert _wait(lambda: board.setpoint == [0.0, 0.0], timeout=1.0)
        assert sender.flush(2.0)
        assert board.heartbeat_ms == 200
    finally:
        sender.close()
        face.close()
        board.close()


def test_a_speed_that_waited_out_a_dead_route_is_sent_as_a_stop():
    # Review: nobody re-sends it (the brain died), the route returns 0.6 s
    # later, and the old speed would have driven.
    body = MockRobot(build_scaled_world(), render=False)
    board = FakeEsp32(body)
    face = FakeEsp32Http(board)
    sender = HttpCommandSender(face.url)
    try:
        face.lose_next(n=4, hang_s=0.2)
        sender.submit({"T": 1, "L": 0.2, "R": 0.2})
        assert sender.flush(3.0, settled=True)
        speeds = [c for _, c in face.wheel_commands() if c["L"]]
        assert speeds == [] and board.setpoint == [0.0, 0.0]
        assert sender.status()["expired"] == 1
    finally:
        sender.close()
        face.close()
        board.close()


def test_a_connection_the_board_closed_while_idle_is_not_a_failure(car):
    robot, board, face, _ = car
    assert _wait(lambda: robot.feedback_status()["command"]["sent"] >= 2)
    with face._lock:
        conns = list(face._conns)
    for conn in conns:
        conn.shutdown(2)
    time.sleep(0.05)
    robot.set_wheel_velocity(SPEED, SPEED)
    assert _wait(lambda: board.setpoint != [0.0, 0.0], timeout=0.5)
    robot.stop()
    assert robot.feedback_status()["command"]["failed"] == 0


def test_a_port_that_is_not_a_tty_leaves_no_sender_thread(tmp_path):
    import threading
    before = threading.active_count()
    plain = tmp_path / "not-a-tty"
    plain.write_text("")
    with pytest.raises(Exception):
        HardwareRobot(str(plain), command_url="http://127.0.0.1:9")
    assert _wait(lambda: threading.active_count() == before, timeout=2.0)


# ---- criterion 4: a dead route refuses motion and never traps a stop --------

def test_a_dead_route_refuses_motion_and_the_heartbeat_stops_the_wheels(car):
    robot, board, face, _ = car
    _drive(robot, 0.3)
    zeroed_before = robot.stale_zeroed
    face.refuse()
    cut = time.monotonic()
    # 3.385: two parts of the product refuse the standing speed once the route
    # is stale, and either may come first (5 runs in 100 on the Jetson saw the
    # reader first, as 3.296 saw in the route test below): `advance()` re-sends
    # it and raises `WheelFeedbackLost`, or the reader thread's `_zero_if_stale`
    # (3.34) zeroes it and `advance()` then has nothing to send. Both count.
    refused = None
    while time.monotonic() - cut < 1.0:
        time.sleep(0.05)
        try:
            robot.advance(0.05)
        except WheelFeedbackLost as e:
            refused = (time.monotonic() - cut, "advance", str(e))
            break
        if robot._cmd == (0.0, 0.0) and robot.stale_zeroed > zeroed_before:
            refused = (time.monotonic() - cut, "reader", "")
            break
    assert refused, "a dead route never refused motion"
    # The first command after the cut (one 50 ms tick), COMMAND_STALE_S, then
    # the slower of the two refusals (the reader's 0.1 s poll), plus one tick of
    # scheduling slack: 0.45 s. Measured: median 0.34 s, at most 0.350 s
    # (the Jetson, 15 W, 100 runs idle and loaded).
    assert refused[0] < 0.05 + COMMAND_STALE_S + 0.10 + 0.05, refused
    if refused[1] == "advance":
        assert "web route" in refused[2]
    assert robot._cmd == (0.0, 0.0)
    # A NEW speed asked of the dead route is refused, whichever path came first,
    # and the refusal names the route (review: the reader's path says nothing).
    with pytest.raises(WheelFeedbackLost, match="web route"):
        robot.set_wheel_velocity(SPEED, SPEED)
    assert robot.feedback_status()["command"]["refused"] >= 1
    assert robot.stop() == {"action": "stop"}
    # The board stopped itself, on its own clock: its heartbeat zeroed the
    # setpoint within HEARTBEAT_MS of the last command it received, plus two of
    # its 10 ms loops. Measured 0.200-0.213 s after the last delivery (the Jetson,
    # 15 W, 200 runs).
    assert _wait(lambda: board.heartbeat_stopped, timeout=0.5, step=0.002)
    assert board.setpoint == [0.0, 0.0]
    last_delivered = face.wheel_commands()[-1][0]
    # Only the request already in flight at the cut may land after it.
    assert last_delivered - cut < COMMAND_TIMEOUT_S, \
        f"a command landed {last_delivered - cut:.3f} s after the cut"
    # After the last delivery, not after `cut`: `refuse()` may return late on a
    # loaded host, after the heartbeat already fired (review).
    beat = [t for _, t, sp, why in board.setpoint_history()
            if why == "heartbeat" and t >= last_delivered]
    assert beat, "the board's heartbeat never stopped the wheels"
    assert beat[0] - last_delivered < (HEARTBEAT_MS + 2 * BOARD_LOOP_S * 1000) / 1000, \
        f"the heartbeat was late: {beat[0] - last_delivered:.3f} s"


def test_a_route_that_comes_back_drives_again(car):
    robot, board, face, _ = car
    # Down for about 1.4 s: every one of these is abandoned after 0.1 s, so
    # the route is stale (0.25 s) for most of it. 3.296: the test used to wait
    # for `advance()` to raise. Past 0.25 s the reader thread's own
    # `_zero_if_stale` (3.34) zeroes the standing command, and then `advance()`
    # has nothing to send and raises nothing: which of the two came first was a
    # race on the 50 ms grid (2 to 20 runs in 100 saw no raise). Both are the
    # product refusing. What is asked here is the other half: a NEW speed asked
    # of a route that is stale is refused.
    face.lose_next(n=12, hang_s=0.3)
    robot.set_wheel_velocity(SPEED, SPEED)
    assert _wait(lambda: robot._http.stale(), timeout=2.0)

    def refused():                      # asked again while the route is down
        try:
            robot.set_wheel_velocity(SPEED, SPEED)
        except WheelFeedbackLost:
            return True
        return False
    assert _wait(refused, timeout=1.0), "a new speed was accepted on a stale route"
    assert _wait(lambda: not robot._http.stale(), timeout=5.0)
    robot.set_wheel_velocity(SPEED, SPEED)
    assert _wait(lambda: board.setpoint != [0.0, 0.0], timeout=1.0)
    robot.stop()


# ---- criterion 5: one lost request does not trip the 200 ms heartbeat -------

def test_one_lost_request_does_not_trip_the_heartbeat():
    for run in range(20):
        robot, board, face, _ = _car()
        try:
            _drive(robot, 0.3)
            fired = []
            face.lose_next(n=1, hang_s=1.0)
            end = time.monotonic() + 0.8
            while time.monotonic() < end:
                time.sleep(0.05)
                robot.advance(0.05)
                fired.append(board.heartbeat_stopped)
            times = [t for t, c in face.wheel_commands() if c["L"]]
            gap = max(b - a for a, b in zip(times, times[1:]))
            assert not any(fired), f"run {run}: the board's heartbeat fired"
            assert gap < HEARTBEAT_MS / 1000, f"run {run}: {gap * 1000:.0f} ms between T:1s"
            assert robot.feedback_status()["command"]["failed"] == 1
        finally:
            robot.close()
            face.close()
            board.close()


# ---- criterion 6: the wheel loop is not held --------------------------------

def test_a_wheel_command_never_waits_on_the_network(slow_car):
    robot, _, _, _ = slow_car
    took = []
    for i in range(1000):
        t0 = time.perf_counter()
        robot.set_wheel_velocity(SPEED, SPEED)
        took.append(time.perf_counter() - t0)
        if i % 50 == 0:
            time.sleep(0.01)
    took.sort()
    assert took[989] < 0.002, f"p99 {took[989] * 1000:.2f} ms"
    assert robot.feedback_status()["command"]["coalesced"] > 900


# ---- criterion 8: /health says which route ----------------------------------

def test_health_describes_the_route_and_never_judges_it(car):
    robot, _, face, _ = car
    status = robot.feedback_status()
    assert status["command_route"] == "http"
    assert status["command"]["url"] == face.url
    assert _wait(lambda: robot.feedback_status()["command"]["sent"] >= 2)    # the set-up
    for key in ("undelivered_age_s", "failed", "coalesced", "refused", "dropped"):
        assert key in status["command"]


def test_the_serial_route_says_so():
    body = MockRobot(build_scaled_world(), render=False)
    board = FakeEsp32(body)
    robot = HardwareRobot(board.path, sensors=body)
    try:
        status = robot.feedback_status()
        assert status["command_route"] == "serial" and status["command"] is None
    finally:
        robot.close()
        board.close()


def test_the_factory_reads_the_command_url(monkeypatch):
    from robot.factory import _backend

    body = MockRobot(build_scaled_world(), render=False)
    board = FakeEsp32(body)
    face = FakeEsp32Http(board)
    monkeypatch.setenv("ROBOT_SERIAL", board.path)
    monkeypatch.setenv("ROBOT_COMMAND_URL", face.url)
    monkeypatch.delenv("SIM_MOTOR_BOARD", raising=False)
    monkeypatch.setenv("PICAR_UNIT", "rover-1")      # Y7: a real board names its unit
    robot = _backend({"mode": "hardware"})
    try:
        assert robot.feedback_status()["command_route"] == "http"
        assert _wait(lambda: board.heartbeat_ms == HEARTBEAT_MS)
    finally:
        robot.close()
        face.close()
        board.close()
