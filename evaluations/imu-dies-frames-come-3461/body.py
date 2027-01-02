# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.A: the simulated body's server with an IMU that can die while the fake board's frames go on.

`PUT /__imu {"how", "pitch_dps"}`. `how`: `ok`; `zeros` (every field 0); `hold` (the last sample over and over: what the
firmware's source shows; `pitch_dps` puts that nose-up rate in the held gyro, as if the sample were taken in the middle of a
pitch, `yaw_dps` a turn's rate: the sim's own gyro has no yaw); `accel0` (the accelerometer 0, the gyro live); `gyro` (the gyro held, the accelerometer live). `silent_s`: the
board says nothing for so long first, as in a reboot. `START=zeros` or `hold`: it is dead before the robot server starts. A healthy IMU has a new sample every 0.1 s, so most go out in two frames, as the Rover's did.
`GET /__truth`: the chassis as it is, whatever the IMU says."""
import collections
import json
import math
import os
import time

import room

room.patch(with_drop=True)
from robot.attitude import GYRO_LSB_PER_DPS  # noqa: E402
from sim.body_server import app as inner  # noqa: E402

body, board = inner.state.body, inner.state.board
real, REFRESH_S = body.imu_raw, 0.1
fault, last = {"how": "ok", "t": None}, {"raw": real(), "sent": None, "at": 0.0}


def imu_raw():
    how = fault["how"]
    if how in ("ok", "accel0", "gyro") and time.monotonic() - last["at"] >= REFRESH_S:      # by time: the sim's own tick asks here too
        held = {k: last["raw"][k] for k in ("gx", "gy", "gz")} if how == "gyro" else {}
        last.update(raw={**real(), **held}, at=time.monotonic())
    out = dict(last["raw"])
    if how == "zeros":
        out = {k: 0 for k in out}
    elif how == "accel0":
        out.update(ax=0, ay=0, az=0)
    elif how == "hold":
        if fault.get("pitch_dps") is not None:
            out["gy"] = int(round(-fault["pitch_dps"] * GYRO_LSB_PER_DPS))
        if fault.get("yaw_dps") is not None:
            out["gz"] = int(round(fault["yaw_dps"] * GYRO_LSB_PER_DPS))
    last["sent"] = out
    return out


if os.environ.get("START"):
    fault.update(how=os.environ["START"], t=time.monotonic())
body.imu_raw = imu_raw
log, _write = collections.deque(maxlen=400), board._write      # the IMU fields as the board sent them


def write(frame):
    if frame.get("T") == 1001:
        log.append([frame[k] for k in ("ax", "ay", "az", "gx", "gy", "gz")])
    return _write(frame)


board._write = write


def truth():
    w, c, line = body.world, body.chassis, room.edge_x_m()
    x = w.x * room.CELL_M
    com = body.com_xy_m()[0]
    return {"now": time.monotonic(), "x_m": round(x, 4), "pitch_deg": round(math.degrees(c.pitch), 2), "wheels_down": c.wheels_down,
            "fallen": c.fallen, "to_edge_m": None if line is None else round(line - x, 4),
            "com_over": line is not None and com >= line, "sent": list(log), "imu": last["sent"], "how": fault["how"], "died": fault["t"]}


async def app(scope, receive, send):
    path = scope.get("path")
    if scope["type"] != "http" or path not in ("/__imu", "/__truth"):
        return await inner(scope, receive, send)
    got = json.loads((await receive()).get("body") or b"{}")
    with board.lock:
        if path == "/__imu":
            fault.clear()
            fault.update(got, t=time.monotonic())
            if got.get("silent_s"):
                board.silent_until = time.monotonic() + got["silent_s"]
        out = json.dumps(truth()).encode()
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": out})
