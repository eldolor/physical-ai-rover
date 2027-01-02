# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_frame_log_3331.py

PLAN-ros-alignment.md 3.331.B: the motor board's frame log
(`robot/frame_log.py`), fed by `robot/hardware_robot.py` (every line read,
every serial command) and `robot/board_http.py` (the web route's queue and
delivery times). The bars B1-B7 are in
`docs/plans/ros-alignment/3.331-mujoco-rover-runbook.md`; the 10-minute run
(B3) and the disk-stall run (B4) through the real robot server are
`tests/manual_frame_log_3331.py`, their numbers in the section file.
"""

import errno
import json
import logging
import os
import threading
import time
from collections import Counter

import pytest

from robot import frame_log as fl_mod
from robot.frame_log import FrameLog, from_env
from robot.hardware_robot import HardwareRobot
from sim.fake_esp32 import FakeEsp32, FakeEsp32Http
from sim.maps.scaled_house import build_scaled_world
from sim.mock_robot import MockRobot
from tests.rover_geometry import WHEEL_RADIUS_M

SPEED = 0.2 / WHEEL_RADIUS_M        # rad/s for 0.2 m/s


def _wait(cond, timeout=3.0, step=0.005):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(step)
    return cond()


def _rows(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def _threads_named(name):
    return [t for t in threading.enumerate() if t.name == name]


class _Counting(HardwareRobot):
    """Keeps what `_send()` was given and what went to the port, so the log can
    be checked against both. Two threads send (3.451.A), and `given` is added to
    before `_log_lock`, so only `written`, added to under it, has the wire's order."""

    def _send(self, obj):
        self.__dict__.setdefault("given", []).append(obj)
        return super()._send(obj)

    def _write_line(self, obj):
        self.__dict__.setdefault("written", []).append(dict(obj))
        return super()._write_line(obj)


def _counted(cmds):
    return Counter(json.dumps(c, sort_keys=True) for c in cmds)


def _car(tmp_path, http=False, delay_s=0.0, log=True):
    body = MockRobot(build_scaled_world(), render=False)
    board = FakeEsp32(body)
    face = FakeEsp32Http(board, delay_s=delay_s) if http else None
    flog = FrameLog(str(tmp_path / "log")) if log else None
    robot = _Counting(board.path, sensors=body, frame_log=flog,
                      **({"command_url": face.url} if http else {}))
    assert _wait(lambda: robot.get_wheel_state()["usable"]), "no first frame"
    return robot, board, face, flog


def _close(made):
    robot, board, face, _ = made
    robot.close()
    if face is not None:
        face.close()
    board.close()


def _drive(robot, seconds, speed=SPEED):
    """Hold a speed as the robot server's wheel loop does: every 50 ms."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        robot.set_wheel_velocity(speed, speed)
        time.sleep(0.05)
    robot.stop()


# ---------- B1: off by default ----------

@pytest.mark.parametrize("value", [None, "", "   "])
def test_unset_or_empty_opens_nothing(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("ROBOT_FRAME_LOG", raising=False)
    else:
        monkeypatch.setenv("ROBOT_FRAME_LOG", value)
    assert from_env() is None


def test_a_robot_without_a_log_has_no_thread_and_says_so(tmp_path):
    made = _car(tmp_path, log=False)
    try:
        assert not _threads_named("frame-log")
        fs = made[0].feedback_status()
        assert fs["frame_log"] is None and fs["frame_log_dropped"] == 0
        assert not (tmp_path / "log").exists()
    finally:
        _close(made)


def test_a_directory_that_cannot_be_made_refuses_to_start(monkeypatch, tmp_path):
    blocker = tmp_path / "a-file"
    blocker.write_text("not a directory")
    monkeypatch.setenv("ROBOT_FRAME_LOG", str(blocker / "logs"))
    with pytest.raises(OSError):
        from_env()


@pytest.mark.parametrize("cap", ["lots", "0", "-5", "nan", "inf"])
def test_a_bad_cap_refuses_to_start(monkeypatch, tmp_path, cap):
    monkeypatch.setenv("ROBOT_FRAME_LOG", str(tmp_path))
    monkeypatch.setenv("ROBOT_FRAME_LOG_MAX_MB", cap)
    with pytest.raises(ValueError):
        from_env()
    assert not list(tmp_path.iterdir())


def test_set_opens_one_file_named_by_the_start_time(monkeypatch, tmp_path):
    monkeypatch.setenv("ROBOT_FRAME_LOG", str(tmp_path / "runs"))
    monkeypatch.setenv("ROBOT_FRAME_LOG_MAX_MB", "1")
    flog = from_env()
    try:
        assert flog.max_bytes == 1 << 20
        name = os.path.basename(flog.path)
        assert name.startswith("frames-20") and name.endswith(".jsonl")
        assert _threads_named("frame-log")
        second = FrameLog(str(tmp_path / "runs"))       # the same second: its own file
        second.close()
        assert second.path != flog.path
    finally:
        flog.close()
    assert not _threads_named("frame-log")


def test_a_failed_start_closes_the_log(tmp_path):
    flog = FrameLog(str(tmp_path))
    with pytest.raises(OSError):
        HardwareRobot(str(tmp_path / "no-such-port"), frame_log=flog)
    assert _wait(lambda: not flog._thread.is_alive())


# ---------- B2, B3: the record, complete and ordered ----------

def _check_order(rows, dropped=0):
    seqs = [r["seq"] for r in rows if r["seq"] is not None]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    assert seqs[-1] + 1 - seqs[0] - len(seqs) == dropped     # gaps are drops
    for r in rows:
        assert {"seq", "dir", "mono", "wall"} <= set(r), r
    rx = [r["mono"] for r in rows if r["dir"] == "rx"]
    assert rx == sorted(rx), "the reader's rows out of order"


def test_serial_every_frame_and_command_once_in_order(tmp_path):
    made = _car(tmp_path)
    robot, _, _, flog = made
    try:
        _drive(robot, 1.5)
        time.sleep(0.2)
        frames = robot.frames
    finally:
        _close(made)
    rows = _rows(flog.path)
    _check_order(rows)
    rx = [r for r in rows if r["dir"] == "rx"]
    assert frames >= 20
    # The rows up to the count read before close; close's own stop follows.
    assert sum(r["frame"] for r in rx) >= frames
    assert all(json.loads(r["raw"])["T"] == 1001 for r in rx if r["frame"])
    assert all("ax" in json.loads(r["raw"]) for r in rx if r["frame"])     # the IMU record
    tx = [r for r in rows if r["dir"] == "tx"]
    assert [r["cmd"] for r in tx] == robot.written            # close()'s stop included
    assert _counted(robot.given) == _counted(robot.written)    # none given and never written
    for r in tx:
        assert r["route"] == "serial" and r["ok"] is True
        assert r["mono"] <= r["written"]
    assert [r["id"] for r in tx] == list(range(1, len(tx) + 1))
    assert tx[-1]["cmd"] == {"T": 1, "L": 0.0, "R": 0.0}
    assert abs(tx[-1]["wall"] - time.time()) < 60


def test_a_line_that_is_not_a_frame_is_logged_as_read(tmp_path):
    made = _car(tmp_path)
    robot, board, _, flog = made
    try:
        before = robot.frames_dropped
        os.write(board._master, b"\xff garbage\n")
        assert _wait(lambda: robot.frames_dropped > before)
        time.sleep(0.1)
    finally:
        _close(made)
    bad = [r for r in _rows(flog.path) if r["dir"] == "rx" and "garbage" in r["raw"]]
    assert len(bad) == 1 and bad[0]["frame"] is False
    assert "\\xff garbage" in bad[0]["raw"]        # bytes kept, never a decode error


def test_http_every_command_ends_delivered_or_gone(tmp_path):
    made = _car(tmp_path, http=True)
    robot, _, _, flog = made
    try:
        _drive(robot, 1.5)
        # A burst faster than one request: some are replaced in the slot.
        for i in range(30):
            robot.set_wheel_velocity(SPEED * (1 + i % 2), SPEED)
        robot.stop()
        time.sleep(0.3)
        n_given = len(robot.given)
    finally:
        _close(made)
    rows = _rows(flog.path)
    _check_order(rows)
    tx = {r["id"]: r for r in rows if r["dir"] == "tx"}
    assert len(tx) == len(robot.given) >= n_given
    assert all(r["route"] == "http" for r in tx.values())
    first = {}
    for r in rows:
        first.setdefault((r["dir"], r.get("id")), r["seq"])
    delivered = {r["id"] for r in rows if r["dir"] == "dl" and r["status"] == 200}
    gone = {r["id"] for r in rows if r["dir"] == "gone"}
    assert any(r["why"] == "coalesced" for r in rows if r["dir"] == "gone")
    for cid in tx:
        assert (cid in delivered) != (cid in gone), cid      # exactly one end
    for r in rows:
        if r["dir"] in ("dl", "gone"):
            assert first[("tx", r["id"])] < r["seq"]          # queued before it ended
        if r["dir"] == "dl":
            assert r["queued"] == tx[r["id"]]["mono"]


def test_http_delivery_times_b6(tmp_path):
    """The user's addition: when a command left and was answered, beside
    its queue time. Every reply held 30 ms."""
    made = _car(tmp_path, http=True, delay_s=0.03)
    robot, _, _, flog = made
    try:
        _drive(robot, 0.5)
        time.sleep(0.3)
    finally:
        _close(made)
    rows = _rows(flog.path)
    zeros = [r for r in rows if r["dir"] == "dl" and r["cmd"] == {"T": 1, "L": 0.0, "R": 0.0}]
    assert zeros
    for r in [r for r in rows if r["dir"] == "dl"]:
        assert r["queued"] <= r["sent"] < r["answered"], r
        assert r["mono"] == r["sent"]
        if r["status"] == 200:
            assert r["answered"] - r["sent"] >= 0.03, r


def test_http_a_failed_request_is_followed_by_its_retry(tmp_path):
    made = _car(tmp_path, http=True)
    robot, _, face, flog = made
    try:
        face.lose_next(1, hang_s=0.3)
        robot.set_wheel_velocity(0.0, 0.0)
        time.sleep(0.6)
    finally:
        _close(made)
    rows = _rows(flog.path)
    failed = [r for r in rows if r["dir"] == "dl" and r["status"] != 200]
    assert failed and failed[0]["error"]
    later = [r for r in rows if r["dir"] == "dl" and r["seq"] > failed[0]["seq"]
             and r["status"] == 200]
    assert later, "nothing delivered after the failure"


def test_http_a_refused_speed_is_logged_as_the_zero_sent(tmp_path):
    made = _car(tmp_path, http=True)
    robot, _, face, flog = made
    try:
        face.lose_next(5, hang_s=1.0)
        robot._http.submit({"T": 1, "L": 0.1, "R": 0.1})
        assert _wait(lambda: robot._http.stale(), timeout=2.0)
        assert robot._http.submit({"T": 1, "L": 0.2, "R": 0.2}) is False
        time.sleep(0.1)
    finally:
        _close(made)
    refused = [r for r in _rows(flog.path) if r["dir"] == "tx" and r["refused"]]
    assert refused and refused[0]["cmd"] == {"T": 1, "L": 0.0, "R": 0.0}
    assert refused[0]["ok"] is False


# ---------- B4: never in the loop's way ----------

def test_a_full_queue_drops_counts_and_leaves_a_gap(tmp_path):
    flog = FrameLog(str(tmp_path), queue_max=4)
    gate = threading.Event()
    real = flog._write
    flog._write = lambda text: (gate.wait(), real(text))[1]
    try:
        for i in range(20):
            flog.put({"dir": "rx", "mono": float(i), "wall": 0.0, "raw": b"x", "frame": False})
        assert flog.dropped >= 14                 # 4 queued, at most one held by the writer
    finally:
        gate.set()
        flog.close()
    rows = _rows(flog.path)
    assert len(rows) + flog.dropped == 20
    # Every row offered took a seq: the missing ones are the drops.
    seqs = [r["seq"] for r in rows]
    assert seqs == sorted(seqs) and len(set(range(20)) - set(seqs)) == flog.dropped


def test_a_stalled_disk_never_blocks_a_producer(tmp_path):
    """The writer hangs on the file for good; producers still return."""
    flog = FrameLog(str(tmp_path), queue_max=8)
    hang = threading.Event()
    flog._write = lambda text: hang.wait()
    done = threading.Event()

    def produce():
        for i in range(5000):
            flog.put({"dir": "tx", "mono": float(i), "wall": 0.0, "cmd": {"T": 1}})
        done.set()

    t = threading.Thread(target=produce, daemon=True)
    t.start()
    try:
        assert done.wait(10.0), "a producer blocked on the stalled writer"
        assert flog.dropped >= 5000 - 9
    finally:
        hang.set()
        flog.close()


@pytest.mark.timing
def test_a_stall_in_the_writer_keeps_the_wheels_measured(tmp_path):
    """500 ms stalls under driving: the reader never waits on them, so the
    feedback stays fresh, nothing is zeroed and the queue holds the rows."""
    made = _car(tmp_path)
    robot, _, _, flog = made
    real = flog._write
    stalls = []

    def slow(text):
        if not stalls or time.monotonic() - stalls[-1] > 1.0:
            stalls.append(time.monotonic())
            time.sleep(0.5)
        real(text)

    flog._write = slow
    try:
        ages = []
        end = time.monotonic() + 3.0
        while time.monotonic() < end:
            robot.set_wheel_velocity(SPEED, SPEED)
            ages.append(robot.feedback_status()["age_s"])
            time.sleep(0.05)
        robot.stop()
        assert len(stalls) >= 2
        assert robot.stale_zeroed == 0
        assert max(ages) < 0.25
    finally:
        _close(made)
    assert flog.dropped == 0
    _check_order(_rows(flog.path))


# ---------- B5: bounded on disk ----------

def test_the_cap_stops_the_file_with_one_line(tmp_path, caplog):
    flog = FrameLog(str(tmp_path), max_bytes=8192)
    with caplog.at_level(logging.WARNING, logger="robot.frame_log"):
        for i in range(500):
            flog.put({"dir": "rx", "mono": float(i), "wall": 0.0, "raw": b"y" * 40,
                      "frame": True})
        flog.close()
    assert os.path.getsize(flog.path) <= 8192
    rows = _rows(flog.path)
    caps = [r for r in rows if r["dir"] == "cap"]
    assert len(caps) == 1 and rows[-1] is caps[0]
    assert flog.capped == 500 - (len(rows) - 1)
    assert sum("size cap" in r.message for r in caplog.records) == 1


def test_a_write_error_stops_the_writer_and_never_raises(tmp_path, caplog):
    flog = FrameLog(str(tmp_path))

    def full(text):
        raise OSError(errno.ENOSPC, "No space left on device")

    flog._write = full
    with caplog.at_level(logging.WARNING, logger="robot.frame_log"):
        for i in range(10):
            flog.put({"dir": "rx", "mono": float(i), "wall": 0.0, "raw": b"z", "frame": True})
        assert _wait(lambda: flog.capped == 10)
        flog.close()
    assert "No space left" in flog.status()["error"]
    assert sum("stopped" in r.message for r in caplog.records) == 1


def test_a_row_put_after_close_is_counted_not_written(tmp_path):
    flog = FrameLog(str(tmp_path))
    flog.close()
    flog.put({"dir": "tx", "mono": 0.0, "wall": 0.0, "cmd": {"T": 1}})
    assert flog.after_close == 1 and _rows(flog.path) == []


def test_status_reaches_health(tmp_path):
    made = _car(tmp_path)
    try:
        fs = made[0].feedback_status()
        assert fs["frame_log_dropped"] == 0
        assert fs["frame_log"]["path"] == made[3].path
        assert set(fs["frame_log"]) >= {"rows", "dropped", "capped", "bytes", "max_bytes",
                                        "error"}
    finally:
        _close(made)


def test_the_queue_holds_a_minute_of_the_web_route():
    # B4: 60 rows a second (rx, tx, dl at 20 Hz each) for a minute.
    assert fl_mod.QUEUE_MAX >= 60 * 60 * 1.1


# ---------- from the reviews ----------

class _Script:
    """`HttpCommandSender._request` scripted: each call takes the next step,
    a status or an exception; a step may be a callable run first."""

    def __init__(self, sender, steps):
        self.sender, self.steps, self.calls = sender, list(steps), []

    def __call__(self, obj):
        self.calls.append(obj)
        step = self.steps.pop(0) if self.steps else 200
        if callable(step):
            step = step()
        if isinstance(step, Exception):
            raise step
        return step


def _sender_with(steps):
    from robot.board_http import HttpCommandSender
    rows = []
    s = HttpCommandSender("http://127.0.0.1:9", on_event=rows.append)
    script = _Script(s, steps)
    s._request = script
    return s, rows, script


def _ends(rows):
    delivered = {r["id"] for r in rows if r["dir"] == "dl" and r["status"] == 200}
    gone = {r["id"] for r in rows if r["dir"] == "gone"}
    return delivered, gone


@pytest.mark.parametrize("newer_during", ["the repeat", "the repeat's retry"])
def test_a_delivered_command_is_never_also_gone(newer_during):
    """A repeat of a delivered speed fails; a newer speed replaces it. The
    delivered one ends delivered, not gone (review, 3.331.B)."""
    a = {"T": 1, "L": 0.1, "R": 0.1}
    c = {"T": 1, "L": 0.3, "R": 0.3}
    holder = {}

    def newer_then_fail():
        holder["s"].submit(c)
        return OSError("lost")

    if newer_during == "the repeat":
        # a: fails, retry 200; again(a) fails while c is submitted.
        steps = [OSError("lost"), 200, newer_then_fail]
    else:
        # a: fails, retry 200; again(a) fails (put back); its retry fails
        # while c is submitted.
        steps = [OSError("lost"), 200, OSError("lost"), newer_then_fail]
    s, rows, script = _sender_with(steps)
    holder["s"] = s
    try:
        s.submit(a)
        assert s.flush(3.0, settled=True)
    finally:
        s.close()
    delivered, gone = _ends(rows)
    assert 1 in delivered and 1 not in gone, rows
    assert 2 in delivered, rows           # c got there
    ones = [r for r in rows if r["dir"] == "dl" and r["id"] == 1]
    assert [r["repeat"] for r in ones][:2] == [False, False]      # the send and its retry
    assert all(r["repeat"] for r in ones[2:])                     # after delivery


@pytest.mark.timing
def test_commands_queued_or_in_flight_at_close_are_gone():
    """The one in flight outlives close()'s 1 s join and fails after it:
    it is put back, never to be sent, so it too ends `gone` (review)."""
    hang = threading.Event()
    started = threading.Event()
    s, rows, _ = _sender_with([lambda: (started.set(), hang.wait(3.0), OSError("hung"))[2]])
    s.submit({"T": 136, "cmd": 200})      # in flight, hung
    assert started.wait(2.0)
    s.submit({"T": 131, "cmd": 1})        # queued behind it
    s.close()
    closed = lambda: {r["id"] for r in rows if r["dir"] == "gone" and r["why"] == "closed"}
    assert closed() == {2}, rows          # the queued one, at close
    hang.set()
    assert _wait(lambda: closed() == {1, 2}), rows
    assert len([r for r in rows if r["dir"] == "gone"]) == 2      # never twice


@pytest.mark.timing
def test_repeats_and_retries_of_an_expired_speed_say_so():
    from robot.board_http import COMMAND_STALE_S
    gate = threading.Event()

    def held():
        gate.wait(2.0)
        return OSError("slow")

    # The set-up held past stale (and retried), then the expired zero's
    # first send fails: its retry must still say expired.
    s, rows, _ = _sender_with([held, 200, OSError("lost")])
    try:
        s.submit({"T": 136, "cmd": 200})          # holds the line
        time.sleep(0.05)
        s.submit({"T": 1, "L": 0.2, "R": 0.2})    # waits past stale
        time.sleep(COMMAND_STALE_S + 0.1)
        gate.set()
        assert s.flush(3.0, settled=True)
    finally:
        s.close()
    two = [r for r in rows if r["dir"] == "dl" and r["id"] == 2]
    assert len(two) >= 3, two             # the failed zero, its retry, the repeats
    assert all(r["expired"] and r["cmd"] == {"T": 1, "L": 0.0, "R": 0.0} for r in two), two
    assert [r["kind"] for r in two][:2] == ["wheel", "wheel"]


def test_a_bad_gimbal_setting_leaves_no_log_open(monkeypatch, tmp_path):
    """Both reviews: a setting that raises after the log was opened, before
    the body took it, left the file and its thread behind."""
    import robot.factory as factory
    monkeypatch.setenv("ROBOT_FRAME_LOG", str(tmp_path))
    monkeypatch.setenv("ROBOT_MODE", "hardware")
    monkeypatch.delenv("SIM_MOTOR_BOARD", raising=False)
    monkeypatch.delenv("ROBOT_COMMAND_URL", raising=False)
    monkeypatch.setenv("ROBOT_SERIAL", "/dev/picar-board")
    monkeypatch.setenv("ROBOT_GIMBAL", "maybe")
    with pytest.raises(ValueError, match="on or off"):
        factory.get_robot()
    assert not list(tmp_path.iterdir())
    assert not _threads_named("frame-log")


def test_a_refused_speed_keeps_what_was_asked():
    s, rows, _ = _sender_with([])
    try:
        with s._cond:
            s._inflight_at = time.monotonic() - 1.0     # a route a second stale
        assert s.submit({"T": 1, "L": 0.2, "R": 0.2}) is False
    finally:
        with s._cond:
            s._inflight_at = None
        s.close()
    tx = [r for r in rows if r["dir"] == "tx"][0]
    assert tx["refused"] and tx["cmd"] == {"T": 1, "L": 0.0, "R": 0.0}
    assert tx["requested"] == {"T": 1, "L": 0.2, "R": 0.2}


def test_a_logged_command_is_a_copy(tmp_path):
    made = _car(tmp_path)
    robot, _, _, flog = made
    cmd = {"T": 4, "cmd": 2}
    gate = threading.Event()
    real = flog._write
    flog._write = lambda text: (gate.wait(2.0), real(text))[1]
    try:
        robot._send(cmd)
        cmd["cmd"] = 99                     # changed while its row is queued
        gate.set()
    finally:
        gate.set()
        _close(made)
    sent = [r["cmd"] for r in _rows(flog.path) if r["dir"] == "tx" and r["cmd"].get("T") == 4]
    assert sent == [{"T": 4, "cmd": 2}]


def test_a_row_after_close_is_counted_apart_from_the_cap(tmp_path):
    flog = FrameLog(str(tmp_path))
    flog.close()
    flog.put({"dir": "rx", "mono": 0.0, "wall": 0.0, "raw": b"x", "frame": True})
    assert flog.status()["after_close"] == 1 and flog.capped == 0


def test_a_write_error_with_nothing_written_leaves_no_blank_line(tmp_path):
    flog = FrameLog(str(tmp_path))
    real = flog._write
    calls = []

    def once(text):
        calls.append(text)
        if len(calls) == 2:
            raise OSError(errno.EIO, "I/O error")   # nothing reached the file
        real(text)

    flog._write = once
    for i in range(3):
        flog.put({"dir": "rx", "mono": float(i), "wall": 0.0, "raw": b"q", "frame": True})
    flog.close()
    rows = _rows(flog.path)                         # a blank line would raise here
    assert [r["dir"] for r in rows] == ["rx", "cap"]


def test_a_partial_row_is_ended_before_the_cap_line(tmp_path):
    flog = FrameLog(str(tmp_path))

    class Half:
        def __init__(self, f):
            self.f = f

        def write(self, data):
            if b'"mono":1.0' in data:
                return self.f.write(data[:10])      # the disk took ten bytes
            return self.f.write(data)

        def close(self):
            self.f.close()

    flog._file = Half(flog._file)
    for i in range(3):
        flog.put({"dir": "rx", "mono": float(i), "wall": 0.0, "raw": b"q", "frame": True})
    flog.close()
    with open(flog.path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    assert json.loads(lines[0])["dir"] == "rx"
    assert len(lines[1]) == 10                      # the partial row, on its own line
    assert json.loads(lines[2])["dir"] == "cap"


def test_a_command_after_close_is_gone():
    s, rows, _ = _sender_with([])
    s.close()
    s.submit({"T": 1, "L": 0.0, "R": 0.0})
    assert [r["why"] for r in rows if r["dir"] == "gone"] == ["closed"]


# ---------- B7: the log changes nothing the board receives ----------

def _sequence(robot):
    """A fixed sequence, each step left to land before the next, so the
    board's input depends on nothing but the sequence."""
    steps = [lambda: robot.set_wheel_velocity(SPEED, SPEED),
             lambda: robot.set_wheel_velocity(SPEED, -SPEED),
             lambda: robot.set_wheel_velocity(-SPEED / 2, -SPEED / 2),
             lambda: robot._send({"T": 4, "cmd": 2}),
             lambda: robot.set_wheel_velocity(0.0, 0.0),
             robot.stop]
    for step in steps:
        step()
        if robot._http is not None:
            assert robot._http.flush(2.0)


def _bytes_to_the_board(tmp_path, log, http):
    """What the board received: the bytes written to its port (serial), or
    the commands its web face handled with consecutive repeats collapsed (a
    slow request's retries are the route's, not the log's)."""
    import robot.hardware_robot as hr
    written = []
    made = {"fd": None}
    real_write, real_open = hr.os.write, hr.open_serial

    def recording(fd, data):
        if made["fd"] is not None and made["fd"] == fd:
            written.append(bytes(data))
        return real_write(fd, data)

    def opening(*a, **k):
        made["fd"] = real_open(*a, **k)       # only the robot's own port counts
        return made["fd"]

    body = MockRobot(build_scaled_world(), render=False)
    board = FakeEsp32(body)
    face = FakeEsp32Http(board) if http else None
    flog = FrameLog(str(tmp_path / ("on" if log else "off"))) if log else None
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(hr.os, "write", recording)
        mp.setattr(hr, "open_serial", opening)
        # 3.451: the refresh runs on a clock, and the first frame's set-up on
        # the reader: off, and waited for, so the bytes are the sequence's.
        robot = HardwareRobot(board.path, sensors=body, frame_log=flog, set_up_refresh=False,
                              **({"command_url": face.url} if http else {}))
        try:
            assert _wait(lambda: robot.frames >= 2)
            if robot._http is not None:
                assert robot._http.flush(2.0)
            _sequence(robot)
            # The comparison's preconditions, in each run: nothing zeroed on
            # stale feedback, no failed request.
            assert robot.stale_zeroed == 0
            assert robot._http is None or robot._http.status()["failed"] == 0
            if flog is not None:                # the log really was on
                assert _wait(lambda: flog.status()["rows"] > 0)
        finally:
            made["fd"] = None                   # its number may be reused after close
            robot.close()
            if face is not None:
                face.close()
            board.close()
    if flog is not None:
        assert len([r for r in _rows(flog.path) if r["dir"] == "tx"]) >= len(SEQUENCE_STEPS)
    if http:
        cmds = [json.dumps(c, sort_keys=True) for _, c in face.received]
        return [c for i, c in enumerate(cmds) if i == 0 or c != cmds[i - 1]]
    return written


SEQUENCE_STEPS = range(6)       # _sequence()'s six steps


@pytest.mark.timing
def test_b7_serial_bytes_to_the_board_are_the_same_with_the_log(tmp_path):
    """A single-threaded sequence; the reader's own sends beside the wheel
    loop are the 10-minute run's (`tx_match`, the section file)."""
    off = _bytes_to_the_board(tmp_path, log=False, http=False)
    on = _bytes_to_the_board(tmp_path, log=True, http=False)
    assert len(off) > len(SEQUENCE_STEPS) and on == off


@pytest.mark.timing
def test_b7_web_route_commands_to_the_board_are_the_same_with_the_log(tmp_path):
    off = _bytes_to_the_board(tmp_path, log=False, http=True)
    on = _bytes_to_the_board(tmp_path, log=True, http=True)
    assert len(off) > 2 and on == off
