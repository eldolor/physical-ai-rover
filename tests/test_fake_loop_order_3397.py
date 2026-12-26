# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_fake_loop_order_3397.py

`PLAN-ros-alignment.md` 3.397, fix 2: the fake board lets the body's wheels
run at the old speed up to the moment a command (or a reboot, or the
heartbeat's own stop) changes them, then at the new one. Set at the next loop
and integrated over the whole interval, a stop wiped out the travel of the
loop before it arrived, and test_c1's pivot rested short.

The order is read off the body's own call log, so nothing here is timed.
"""

import threading
import time

from sim.fake_esp32 import FakeEsp32
from tests.test_ros_driver_board import body


class LoggingBody:
    """A MockRobot that records, for every advance(), when it ended and the
    velocity it ran at."""

    def __init__(self):
        self.inner = body()
        self.lock = threading.Lock()
        self.advances = []          # (wall time, (left, right) rad/s in force)
        self.velocity = (0.0, 0.0)

    def set_wheel_velocity(self, left, right):
        with self.lock:
            self.velocity = (left, right)
        return self.inner.set_wheel_velocity(left, right)

    def advance(self, dt):
        with self.lock:
            self.advances.append((time.monotonic(), self.velocity))
        self.inner.advance(dt)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def test_a_stop_takes_effect_when_it_arrives():
    """Through the command handler: the wheels run at the old speed up to the
    stop's arrival, and every advance after it at zero."""
    b = LoggingBody()
    board = FakeEsp32(b, firmware="fork")
    try:
        board._handle(b'{"T":1,"L":0.2,"R":-0.2}')
        time.sleep(0.1)
        t0 = time.monotonic()
        board._handle(b'{"T":1,"L":0,"R":0}')
        t1 = time.monotonic()
        time.sleep(0.1)
    finally:
        board.close()
    at_stop = [v for t, v in b.advances if t0 <= t <= t1]
    # The handler's own advance ran at the old speed (a loop may also log one
    # in the window, at either speed).
    assert any(v != (0.0, 0.0) for v in at_stop), b.advances[-8:]
    after = [v for t, v in b.advances if t > t1]
    assert after and all(v == (0.0, 0.0) for v in after), after[:3]


def test_a_reboot_stops_the_wheels_at_the_brownout():
    """The counters restart from zero and stay there: no travel at the old
    speed is carried into the new boot (the review of fix 2)."""
    b = LoggingBody()
    board = FakeEsp32(b, firmware="fork")
    try:
        board._handle(b'{"T":1,"L":0.2,"R":-0.2}')
        time.sleep(0.1)
        board.reboot()
        with board.lock:
            first = list(board.counts)
        time.sleep(0.1)
        with board.lock:
            later = list(board.counts)
    finally:
        board.close()
    assert first == [0, 0] and later == [0, 0], (first, later)


def test_the_heartbeats_own_stop_drives_from_the_loop_that_fires_it():
    """The board's own stop: the loop that fires it sets zero, so the next
    interval already runs at zero (the review of fix 2)."""
    b = LoggingBody()
    board = FakeEsp32(b, firmware="fork")
    try:
        with board.lock:
            board.heartbeat_ms = 60
            board._touch()
            board._set_goal_speed(0.2, -0.2)
        time.sleep(0.3)
        log = board.setpoint_history()
    finally:
        board.close()
    t_hb = next(t for _, t, sp, cause in log if cause == "heartbeat")
    after = [v for t, v in b.advances if t > t_hb]
    assert after[0] == (0.0, 0.0), after[:3]


def test_a_closed_board_moves_nothing():
    """A command that reaches the handler after close() (a held web request)
    does not move the body (the review of fix 2)."""
    b = LoggingBody()
    board = FakeEsp32(b, firmware="fork")
    board._handle(b'{"T":1,"L":0.2,"R":-0.2}')
    time.sleep(0.05)
    board.close()
    n = len(b.advances)
    time.sleep(0.05)
    board._handle(b'{"T":1,"L":0,"R":0}')
    assert len(b.advances) == n


def test_a_new_board_zeroes_a_leftover_command():
    """A body handed over still rolling: the new board's zero applies at once."""
    b = LoggingBody()
    b.set_wheel_velocity(5.0, 5.0)
    board = FakeEsp32(b, firmware="fork")
    try:
        time.sleep(0.05)
    finally:
        board.close()
    assert b.advances and all(v == (0.0, 0.0) for _, v in b.advances), b.advances[:3]


def test_a_body_step_that_raises_never_costs_the_stop():
    """The handler's advance raises: the stop still lands (the review of fix 2)."""
    b = LoggingBody()
    board = FakeEsp32(b, firmware="fork")
    try:
        board._handle(b'{"T":1,"L":0.2,"R":-0.2}')
        time.sleep(0.05)
        real = b.advance
        me = threading.current_thread()

        def boom(dt):
            # Only the handler's advance, on this thread; the loop's runs.
            if threading.current_thread() is me:
                raise RuntimeError("a mover fell over")
            real(dt)
        with board.lock:
            b.advance = boom
        board._handle(b'{"T":1,"L":0,"R":0}')
        with board.lock:
            setpoint = list(board.setpoint)
            b.advance = real
    finally:
        board.close()
    assert setpoint == [0.0, 0.0]
    assert board.advance_errors == 1


def _raising_on_this_thread(b):
    real = b.advance
    me = threading.current_thread()

    def boom(dt):
        if threading.current_thread() is me:
            raise RuntimeError("a mover fell over")
        real(dt)
    return real, boom


def test_a_body_step_that_raises_never_costs_a_reboot_or_a_close():
    b = LoggingBody()
    board = FakeEsp32(b, firmware="fork")
    board._handle(b'{"T":1,"L":0.2,"R":-0.2}')
    time.sleep(0.05)
    real, boom = _raising_on_this_thread(b)
    with board.lock:
        b.advance = boom
    board.reboot()
    with board.lock:
        rebooted = (board.reboots, list(board.setpoint))
    board.close()                    # raises nothing, and ends the board
    assert rebooted == (1, [0.0, 0.0])
    assert board.advance_errors == 2
    assert board._stopped


def test_a_wait_on_the_lock_is_not_read_as_speed():
    """The loop waits 40 ms on `lock`: the counts cover that time, and so does
    the measured speed (the review of fix 2)."""
    b = LoggingBody()
    board = FakeEsp32(b, firmware="fork")
    try:
        board._handle(b'{"T":1,"L":0.2,"R":0.2}')
        time.sleep(0.1)
        with board.lock:
            time.sleep(0.04)
        time.sleep(0.003)
        with board.lock:
            measured = list(board.measured)
    finally:
        board.close()
    assert all(abs(m - 0.2) < 0.05 for m in measured), measured


# ---------- the travel itself, to a tenth of a millimetre (the orchestrator's review) ----------

V_RAD = 5.0           # rad/s, about 0.2 m/s at the wheel


def _right_m(b):
    w = b.inner.get_wheel_state()
    return w["right"]["position_rad"] * w["wheel_radius_m"], w["wheel_radius_m"]


def _switched_at(board, b, line):
    """Hand the board a command; the instant the body was advanced to before
    its speed changed. That is the board's `_advanced_at` plus the handler's
    own advance -- the very `now` the board used, not a second clock read."""
    me = threading.current_thread()
    got = []
    real = b.inner.advance

    def advance(dt):
        if threading.current_thread() is me:
            got.append(board._advanced_at + dt)     # read under `lock`, before it moves
        real(dt)
    b.inner.advance = advance
    try:
        board._handle(line)
    finally:
        b.inner.advance = real
    if got:
        return got[0]
    with board.lock:
        # No time had passed since the last advance; a board without the
        # body's clock (before fix 2) is timed by the wall clock instead.
        return getattr(board, "_advanced_at", time.monotonic())


def _run(board, b, hold_s):
    """A pivot started and stopped through the handler, `hold_s` apart:
    (travel of the right wheel, what the speed times the time says)."""
    with board.lock:
        x0, r = _right_m(b)
    v = V_RAD * r
    cmd = ('{"T":1,"L":%.4f,"R":%.4f}' % (-v, v)).encode()
    t_start = _switched_at(board, b, cmd)
    if hold_s:
        time.sleep(hold_s)
    t_stop = _switched_at(board, b, b'{"T":1,"L":0,"R":0}')
    time.sleep(0.03)                  # loops after the stop move nothing
    with board.lock:
        x1, _ = _right_m(b)
    return x1 - x0, v * (t_stop - t_start)


def test_a_start_and_stop_inside_one_loop_travel_their_time():
    """Two commands 3 ms apart, most often inside one 10 ms loop. Set at the
    next loop, the old board drove none of it, or a whole loop's worth."""
    b = LoggingBody()
    board = FakeEsp32(b, firmware="fork")
    try:
        time.sleep(0.05)
        errs = []
        for _ in range(5):
            got, want = _run(board, b, 0.003)
            errs.append(got - want)
            time.sleep(0.02)
    finally:
        board.close()
    assert all(abs(e) < 0.0001 for e in errs), [round(e * 1000, 3) for e in errs]


def test_a_stop_anywhere_in_a_loop_ends_the_travel_there():
    """Runs of 0.1 s, whose stop lands at any point of a loop: the travel is
    the speed times the time, whatever the phase. On the old board each end
    was off by up to one loop (about 2 mm)."""
    b = LoggingBody()
    board = FakeEsp32(b, firmware="fork")
    try:
        time.sleep(0.05)
        errs = []
        for k in range(5):
            got, want = _run(board, b, 0.1 + 0.002 * k)
            errs.append(got - want)
            time.sleep(0.02)
    finally:
        board.close()
    assert all(abs(e) < 0.0001 for e in errs), [round(e * 1000, 3) for e in errs]
