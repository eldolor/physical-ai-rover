# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.318: closing a backend twice is safe (3.305's finding).

Leaving a TestClient runs the robot server's shutdown, which closes the body;
the second close() raised EBADF, and worse: once the first os.close(fd) has run
the number can belong to another open file, so a second os.close closes THAT.
"""
import os
import time

import pytest

from robot.hardware_robot import HardwareRobot
from sim.fake_esp32 import FakeEsp32
from sim.maps.starter_house import build_starter_world
from sim.mock_robot import MockRobot


@pytest.fixture
def car():
    body = MockRobot(build_starter_world())
    board = FakeEsp32(body)
    bot = HardwareRobot(board.path, sensors=body)
    deadline = time.monotonic() + 2
    while bot.frames == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    yield bot
    bot.close()
    board.close()


def test_a_second_close_returns_and_touches_no_fd(car, monkeypatch):
    car.close()
    calls = []
    real_close, real_write = os.close, os.write
    monkeypatch.setattr(os, "close", lambda fd: calls.append(("close", fd)) or real_close(fd))
    monkeypatch.setattr(os, "write", lambda fd, b: calls.append(("write", fd)) or real_write(fd, b))
    car.close()                       # must not raise
    assert calls == []                # no stop write, no os.close on a stale number


def test_a_reused_fd_number_is_not_closed_by_a_second_close(car):
    car.close()
    r, w = os.pipe()
    try:
        car.close()
        os.fstat(r), os.fstat(w)      # both still open
    finally:
        os.close(r), os.close(w)


def test_an_error_closing_one_part_never_skips_the_others(car):
    closed = []

    class Part:
        def __init__(self, name, fail=False):
            self.name, self.fail = name, fail

        def close(self):
            closed.append(self.name)
            if self.fail:
                raise RuntimeError(self.name)

    car.lidar, car.camera, car.depth = Part("lidar", True), Part("camera", True), Part("depth")
    with pytest.raises(RuntimeError):
        car.close()
    assert closed == ["lidar", "camera", "depth"]
    car.close()                       # and the second call is still a no-op
    assert closed == ["lidar", "camera", "depth"]


def test_the_lidar_closes_twice_without_closing_a_reused_fd():
    from robot.lidar_ld19 import Ld19Lidar
    from sim.fake_lidar import open_pty
    master, slave, path = open_pty(None)
    try:
        lid = Ld19Lidar(path)
        lid.close()
        r, w = os.pipe()
        try:
            lid.close()
            os.fstat(r), os.fstat(w)
        finally:
            os.close(r), os.close(w)
    finally:
        os.close(master), os.close(slave)


def test_an_http_teardown_error_still_closes_the_line_and_sensors(car):
    class Boom:
        def flush(self, *a, **k):
            raise RuntimeError("flush")

        def close(self):
            pass

    closed = []

    class Part:
        def close(self):
            closed.append(1)

    car._http, car.lidar = Boom(), Part()
    with pytest.raises(RuntimeError):
        car.close()
    assert car._fd == -1 and closed == [1]
