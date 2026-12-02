"""3.238: the robot server in hardware mode hung at start-up after a fresh
boot, in `tty.setraw()` on `/dev/ttyTHS1` (the kernel in `set_termios`).

`setraw` applies its settings with `TCSAFLUSH`, which waits for the port's
output to drain; a port left at 9600 baud with echo on, under a board that
streams at 115200, echoes what it hears and never drains. A pty cannot show
that wait -- Linux's pty driver reports no pending output, so its
`set_termios` never blocks -- so `never_drains` models the serial driver:
any `tcsetattr` that is not `TCSANOW`, and any `tcdrain`, waits until the
test ends. The first test pins that the model reproduces the hang on the old
path; the rest hold the open to a bound under it, and check what it leaves.
"""

import fcntl
import os
import termios
import threading
import time
import tty

import pytest

import robot.serial_port as hw   # open_serial moved here, 3.266
from robot.hardware_robot import HardwareRobot, open_serial
from robot.lidar_ld19 import BAUD as LIDAR_BAUD, Ld19Lidar
from sim.fake_esp32 import FakeEsp32
from sim.fake_lidar import Emitter, world_caster
from sim.maps.starter_house import build_starter_world
from sim.mock_robot import MockRobot

BOUND_S = 1.0       # criterion 1: the open configures within this, under the model


class _Calls(list):
    release = None


@pytest.fixture
def never_drains(monkeypatch):
    """A line whose output never drains: every draining call waits until
    teardown. Returns the list of calls that waited."""
    release = threading.Event()
    waited = _Calls()
    real_set, real_drain = termios.tcsetattr, termios.tcdrain

    def tcsetattr(fd, when, attrs):
        if when != termios.TCSANOW:
            waited.append(("tcsetattr", when))
            release.wait()
        return real_set(fd, when, attrs)

    def tcdrain(fd):
        waited.append(("tcdrain",))
        release.wait()
        return real_drain(fd)

    for mod in (termios, tty):      # tty does `from termios import *`
        monkeypatch.setattr(mod, "tcsetattr", tcsetattr, raising=False)
        monkeypatch.setattr(mod, "tcdrain", tcdrain, raising=False)
    waited.release = release.set   # wake the waiters before closing their fd
    yield waited
    release.set()


def _as_after_boot(path):
    """Leave a tty as `/dev/ttyTHS1` is after a boot: 9600, cooked, echo on."""
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY)
    try:
        a = termios.tcgetattr(fd)
        a[0] |= termios.ICRNL | termios.IXON
        a[1] |= termios.OPOST
        a[3] |= termios.ECHO | termios.ICANON | termios.ISIG | termios.IEXTEN
        a[4] = a[5] = termios.B9600
        termios.tcsetattr(fd, termios.TCSANOW, a)
    finally:
        os.close(fd)


def _assert_raw_115200(fd):
    iflag, oflag, cflag, lflag, ispeed, ospeed, cc = termios.tcgetattr(fd)
    assert ispeed == ospeed == termios.B115200
    assert not lflag & (termios.ECHO | termios.ICANON | termios.ISIG | termios.IEXTEN)
    assert not oflag & termios.OPOST
    assert not iflag & (termios.ICRNL | termios.IXON | termios.IXOFF)
    assert cflag & termios.CSIZE == termios.CS8
    assert cflag & (termios.CREAD | termios.CLOCAL) == termios.CREAD | termios.CLOCAL
    assert not cflag & (termios.PARENB | termios.CSTOPB)
    assert cc[termios.VMIN] == 1 and cc[termios.VTIME] == 0


@pytest.fixture
def board():
    body = MockRobot(build_starter_world(), render=False)
    b = FakeEsp32(body)
    _as_after_boot(b.path)
    yield b
    b.close()


def _in_thread(fn):
    out = {}

    def run():
        try:
            out["value"] = fn()
        except BaseException as e:     # noqa: BLE001 -- reported by the test
            out["error"] = e
    t = threading.Thread(target=run, daemon=True)
    t0 = time.monotonic()
    t.start()
    t.join(BOUND_S)
    return t, out, time.monotonic() - t0


def test_the_model_reproduces_the_hang_on_the_old_path(board, never_drains):
    """What dev did before 3.238: `tty.setraw()` waits for good."""
    fd = os.open(board.path, os.O_RDWR | os.O_NOCTTY)
    t, out, _ = _in_thread(lambda: tty.setraw(fd))
    try:
        assert t.is_alive(), "setraw returned: the model no longer models the drain"
        assert ("tcsetattr", termios.TCSAFLUSH) in never_drains
    finally:
        never_drains.release()
        t.join(BOUND_S)
        os.close(fd)


def test_a_port_that_never_drains_configures_within_the_bound(board, never_drains):
    t, out, took = _in_thread(lambda: HardwareRobot(board.path))
    robot = out.get("value")
    try:
        assert not t.is_alive(), f"HardwareRobot still opening after {BOUND_S} s"
        assert "error" not in out, out.get("error")
        assert took < BOUND_S
        assert never_drains == []           # nothing on the open path waits
        _assert_raw_115200(robot._fd)
        # The link works after it: frames arrive and are parsed.
        end = time.monotonic() + 2.0
        while robot.frames == 0 and time.monotonic() < end:
            time.sleep(0.02)
        assert robot.frames > 0
        assert robot.feedback_status()["fresh"]
    finally:
        if robot is not None:
            robot.close()


def test_open_serial_leaves_a_blocking_raw_port(board):
    """Without the model, on a real pty left as after a boot."""
    t0 = time.monotonic()
    fd = open_serial(board.path, 115200)
    try:
        assert time.monotonic() - t0 < BOUND_S
        _assert_raw_115200(fd)
        assert not fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_NONBLOCK
    finally:
        os.close(fd)


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="needs /proc")
def test_an_unknown_baud_is_refused_not_replaced(board):
    with pytest.raises(ValueError):
        open_serial(board.path, 11520)


def _watch_the_port_fd(monkeypatch, path):
    """Record the fd `os.open` returns for `path` and every `os.close` after it.

    Not a before/after of /proc/self/fd: that is the whole process's, so a
    thread of another test on the same xdist worker that opens a descriptor
    in between fails it. Only the descriptor this open took is judged."""
    opened, closed = [], []
    real_open, real_close = os.open, os.close

    def open_(p, *a, **k):
        fd = real_open(p, *a, **k)
        if p == path:
            opened.append(fd)
        return fd

    def close_(fd):
        if fd in opened:
            closed.append(fd)
        return real_close(fd)
    monkeypatch.setattr(os, "open", open_)
    monkeypatch.setattr(os, "close", close_)
    return opened, closed


def test_a_refused_setting_raises_and_closes_the_fd(board, monkeypatch):
    real = termios.tcgetattr
    calls = []

    def stays_at_9600(fd):
        a = real(fd)
        calls.append(1)
        if len(calls) > 1:          # the read-back
            a[4] = a[5] = termios.B9600
        return a
    monkeypatch.setattr(hw.termios, "tcgetattr", stays_at_9600)
    opened, closed = _watch_the_port_fd(monkeypatch, board.path)
    with pytest.raises(OSError):
        open_serial(board.path)
    assert len(opened) == 1 and set(closed) == set(opened)


def test_a_failed_set_up_closes_the_fd(board, monkeypatch):
    def refuse(fd, when, attrs):
        raise termios.error(5, "Input/output error")
    monkeypatch.setattr(hw.termios, "tcsetattr", refuse)
    opened, closed = _watch_the_port_fd(monkeypatch, board.path)
    with pytest.raises(termios.error):
        open_serial(board.path)
    assert len(opened) == 1 and set(closed) == set(opened)


# --- 3.238.C: the D500's port, opened the same way --------------------------

def _lidar_pty():
    """A pty left as the lidar's tty is after a boot: 9600, cooked, echo on."""
    master, slave = os.openpty()    # not open_pty(): it calls tty.setraw, which the model hangs
    path = os.ttyname(slave)
    _as_after_boot(path)
    return master, slave, path


def test_the_lidar_open_never_waits_on_the_line(never_drains):
    """Echo is the line discipline's: an O_RDONLY open does not exempt the
    D500's port from the drain `tty.setraw()` waits on."""
    master, slave, path = _lidar_pty()
    t, out, took = _in_thread(lambda: Ld19Lidar(path))
    lidar = out.get("value")
    try:
        assert not t.is_alive(), f"Ld19Lidar still opening after {BOUND_S} s"
        assert "error" not in out, out.get("error")
        assert never_drains == []
        iflag, oflag, cflag, lflag, ispeed, ospeed, cc = termios.tcgetattr(lidar._fd)
        assert ispeed == ospeed == getattr(termios, f"B{LIDAR_BAUD}")
        assert not lflag & (termios.ECHO | termios.ICANON | termios.ISIG)
        assert not oflag & termios.OPOST
        assert not iflag & (termios.ICRNL | termios.IXON)
        assert cflag & termios.CSIZE == termios.CS8
        assert not fcntl.fcntl(lidar._fd, fcntl.F_GETFL) & os.O_NONBLOCK
        # and the scan still comes through
        em = Emitter(world_caster(build_starter_world()), t0=0.0)
        os.write(master, b"".join(em.due(0.31)))
        end = time.monotonic() + 3.0
        while lidar.revolutions < 2 and time.monotonic() < end:
            time.sleep(0.01)
        assert lidar.revolutions >= 2
    finally:
        never_drains.release()
        t.join(BOUND_S)
        if lidar is not None:
            lidar.close()
        os.close(master)
        os.close(slave)


def test_open_serial_read_only_opens_the_port_read_only():
    master, slave, path = _lidar_pty()
    try:
        fd = open_serial(path, LIDAR_BAUD, read_only=True)
        try:
            assert fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY
            assert termios.tcgetattr(fd)[4] == getattr(termios, f"B{LIDAR_BAUD}")
        finally:
            os.close(fd)
    finally:
        os.close(master)
        os.close(slave)
