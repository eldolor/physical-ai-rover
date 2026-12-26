# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.424: `robot.server:app` with the simulator's true pose written down at
every step.

`survey.py` starts this in place of `robot.server:app`. Nothing the robot
decides reads it. After every sub-step `MockRobot.step()` integrates (a turn,
then a travel), at each step's end and after every idle tick it adds one record to a list; a
thread writes the list to PICAR_STEP_LOG four times a second. The gaps are
worked out later (`truth.py`), so the wheel loop pays only for the append.

A record: epoch s, x and y in cells, theta in rad, kind (IDLE, TURN,
TRAVEL, END of a step).
"""
import os
import struct
import threading
import time

from sim.grid_world import GridWorld
from sim.mock_robot import MockRobot

REC = struct.Struct("<ddddB")
IDLE, TURN, TRAVEL, END = 0, 1, 2, 3
FLUSH_S = 0.25


class Recorder:
    def __init__(self, path):
        self.fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        self.rows, self.world, self.lock = [], None, threading.Lock()
        threading.Thread(target=self._loop, daemon=True, name="step-log").start()

    def add(self, w, kind):
        self.rows.append((time.time(), w.x, w.y, w.theta, kind))

    def flush(self):
        with self.lock:
            rows, self.rows = self.rows, []
            data = b"".join(REC.pack(*r) for r in rows)
            while data:
                data = data[os.write(self.fd, data):]

    def _loop(self):
        while True:
            time.sleep(FLUSH_S)
            self.flush()


def install(rec, only=None):
    """Wrap the four calls that move the body or its clock. Returns an undo.

    With `only`, no other robot is recorded (the tests: one left running on a
    thread added rows). The harness has one body and passes none."""
    was = (MockRobot.step, MockRobot.pass_time, GridWorld.rotate, GridWorld.translate)

    def step(self, dt):
        if only is not None and self is not only:
            return was[0](self, dt)
        rec.world = self.world           # only the body's own world, never a copy
        try:
            return was[0](self, dt)
        finally:
            rec.world = None
            rec.add(self.world, END)

    def pass_time(self, dt):
        was[1](self, dt)
        if only is None or self is only:
            rec.add(self.world, IDLE)

    def rotate(self, *a, **k):
        out = was[2](self, *a, **k)
        if rec.world is self:
            rec.add(self, TURN)
        return out

    def translate(self, *a, **k):
        out = was[3](self, *a, **k)
        if rec.world is self:
            rec.add(self, TRAVEL)
        return out

    MockRobot.step, MockRobot.pass_time = step, pass_time
    GridWorld.rotate, GridWorld.translate = rotate, translate

    def undo():
        (MockRobot.step, MockRobot.pass_time, GridWorld.rotate, GridWorld.translate) = was
    return undo


if os.environ.get("PICAR_STEP_LOG"):
    RECORDER = Recorder(os.environ["PICAR_STEP_LOG"])
    install(RECORDER)
    from robot.server import app  # noqa: E402,F401
