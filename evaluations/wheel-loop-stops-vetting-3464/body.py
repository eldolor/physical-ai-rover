# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.464.A: the simulated body's server with three routes of the measurement's own. `PUT /__place {x, y, deg}` (cells,
compass degrees) puts the robot down at rest; `PUT /__track` forgets the track and `GET /__track` gives it: every 5 ms
[t, x_m, y_m, left setpoint, right setpoint, when the board last took a wheel command, wheel commands so far, contacts],
on time.monotonic(), the clock every process of the host shares."""
import math
import threading
import time

from sim import fake_esp32

count = {"n": 0}
_touch = fake_esp32.FakeEsp32._touch


def touch(self):
    count["n"] += 1
    return _touch(self)


fake_esp32.FakeEsp32._touch = touch
from sim.body_server import app  # noqa: E402

body, board, rows = app.state.body, app.state.board, []


def record():
    while True:
        g = body.world
        with board.lock:
            rows.append([time.monotonic(), g.x * 0.3, g.y * 0.3, *board.setpoint, board.last_cmd_at, count["n"],
                         sum(e.startswith("BLOCKED") for e in list(g.log))])
        time.sleep(0.005)


threading.Thread(target=record, daemon=True).start()


@app.put("/__place")
def place(req: dict):
    g = body.world
    with board.lock:
        g.x, g.y, g.theta = req["x"], req["y"], math.radians(req["deg"] - 90)
        g.log.clear()
    return {}


@app.put("/__track")
def forget():
    rows.clear()
    return {}


@app.get("/__track")
def track():
    return list(rows)
