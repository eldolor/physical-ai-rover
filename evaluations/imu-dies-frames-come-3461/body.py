# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.A: the simulated body's server with an IMU that can die while the fake board's frames go on.

`PUT /__imu {"how", "pitch_dps"}`. `how`: `ok`; `zeros` (every field 0); `hold` (the last sample over and over: what the
firmware's source shows; `pitch_dps` puts that nose-up rate in the held gyro, as if the sample were taken in the middle of a
pitch, `yaw_dps` a turn's rate: the sim's own gyro has no yaw); `accel0` (the accelerometer 0, the gyro live); `gyro` (the gyro held, the accelerometer live). `silent_s`: the
board says nothing for so long first, as in a reboot. `START=zeros` or `hold`: it is dead before the robot server starts. A healthy IMU has a new sample every 0.1 s, so most go out in two frames, as the Rover's did; `LATE`: the
share of samples that come 0.1 s late. With `SIM_IMU_NOISE=0` the healthy frames are the fake board's own. `missing`: the frames have no
IMU fields. `blink`: dead and alive in turn, so many seconds each. `PUT /__tip {"deg"}`: the nose goes down by about so much.
3.461.A's file was in front of the fake board; this one is behind it, where the wire is.
`GET /__truth`: the chassis as it is, whatever the IMU says."""
import collections
import json
import math
import os
import random
import time

import room

room.patch(with_drop=True)
from robot.attitude import GYRO_LSB_PER_DPS  # noqa: E402
from sim import fake_esp32  # noqa: E402

fake_esp32.GIMBAL_DEG_PER_S = float(os.environ.get("SERVO_DPS") or fake_esp32.GIMBAL_DEG_PER_S)      # 135: a look takes 1.33 s (3.459)
from sim.body_server import app as inner  # noqa: E402
from sim.chassis_tilt import add_bump  # noqa: E402

body, board = inner.state.body, inner.state.board
if os.environ.get("NOISE_SEED"):
    body.chassis.rng = random.Random(os.environ["NOISE_SEED"])       # the simulator's own is 0 in every stack: the same noise again each time
IMU = ("ax", "ay", "az", "gx", "gy", "gz")
ACCEL, GYRO = IMU[:3], IMU[3:]
NOISE, LATE = os.environ.get("SIM_IMU_NOISE") == "1", float(os.environ.get("LATE") or 0)
REFRESH_S = 0.09                                 # a new sample every second frame, 0.1 s: under it, so that a frame a little early does not wait for the next
lates = random.Random(os.environ.get("SEED"))     # the same late samples for the same seed
fault, last, back = {"how": "ok", "t": None}, {"raw": None, "sent": None, "at": 0.0, "due": REFRESH_S}, {"t": None}
log, _write = collections.deque(maxlen=400), board._write      # the IMU fields as the board sent them


def dead_now(t):
    """`blink`: dead for so long, alive for so long, in turn."""
    blink = fault.get("blink")
    return fault["how"] != "ok" and not (blink and int((t - fault["t"]) / blink) % 2)


def fresh_at():
    """When the last new sample went out, of the half (accelerometer or gyro) that has had none for longer."""
    rows, out = list(log), []
    for half in (slice(1, 4), slice(4, 7)):
        n = len(rows) - 1
        while n > 0 and rows[n - 1][half] == rows[n][half]:
            n -= 1
        out.append(rows[n][0] if rows else time.monotonic())
    return min(out)


def spoiled(raw, t):
    """What the board sends for the healthy sample `raw`."""
    how = fault["how"] if dead_now(t) else "ok"
    if how == "zeros":
        return dict.fromkeys(IMU, 0)
    if how == "accel0":
        return {**raw, **dict.fromkeys(ACCEL, 0)}
    if how == "gyro":
        return {**raw, **{k: fault["held"][k] for k in GYRO}}
    if how == "hold":
        out = dict(fault["held"])
        if fault.get("pitch_dps") is not None:
            out["gy"] = int(round(-fault["pitch_dps"] * GYRO_LSB_PER_DPS))
        if fault.get("yaw_dps") is not None:
            out["gz"] = int(round(fault["yaw_dps"] * GYRO_LSB_PER_DPS))
        return out
    return raw


def write(frame):
    """The last thing before the wire, so the fake board's own moving counts (3.461.B) cannot bring a held sample to life."""
    if frame.get("T") == 1001:
        t, own = time.monotonic(), {k: frame[k] for k in IMU}
        if not NOISE:
            last["raw"] = own                    # the fake board as it is: a new sample in every frame
        elif last["raw"] is None or t - last["at"] >= last["due"]:
            last.update(raw=own, at=t, due=REFRESH_S + (0.1 if lates.random() < LATE else 0.0))
        if fault.get("held") is None:
            fault["held"] = dict(last["sent"] or last["raw"])
        if fault["how"] == "missing" and dead_now(t):
            frame = {k: v for k, v in frame.items() if k not in IMU}
        else:
            last["sent"] = spoiled(last["raw"], t)
            frame = {**frame, **last["sent"]}
            log.append([t, *(last["sent"][k] for k in IMU)])
            if fault["how"] == "ok" and back["t"] is None:
                back["t"] = t                    # the first good frame since the IMU was told to live
    return _write(frame)


if os.environ.get("START"):
    fault.update(how=os.environ["START"], t=time.monotonic())
board._write = write


def tip(deg):
    """A strip under the rear axle: the nose goes down by about `deg`. The robot faces east (`room.py`)."""
    w = body.world
    x, y = w.x * room.CELL_M - 0.0855, w.y * room.CELL_M
    add_bump(w, (x, y - 0.2), (x, y + 0.2), 0.05, 0.171 * math.sin(math.radians(deg)))


def truth():
    w, c, line = body.world, body.chassis, room.edge_x_m()
    x = w.x * room.CELL_M
    com = body.com_xy_m()[0]
    return {"now": time.monotonic(), "x_m": round(x, 4), "heading_deg": round(w.heading_deg, 2), "pitch_deg": round(math.degrees(c.pitch), 2), "wheels_down": c.wheels_down,
            "fallen": c.fallen, "to_edge_m": None if line is None else round(line - x, 4),
            "com_over": line is not None and com >= line, "sent": [x[1:] for x in log], "sent_at": [round(x[0], 4) for x in log], "imu": last["sent"], "how": fault["how"], "died": fault["t"], "fresh": fault.get("fresh"), "back": back["t"]}


async def app(scope, receive, send):
    path = scope.get("path")
    if scope["type"] != "http" or path not in ("/__imu", "/__truth", "/__tip"):
        return await inner(scope, receive, send)
    got = json.loads((await receive()).get("body") or b"{}")
    with board.lock:
        if path == "/__imu":
            fresh = fresh_at()
            fault.clear()
            fault.update(got, t=time.monotonic(), fresh=fresh)
            back["t"] = None
            if got.get("silent_s"):
                board.silent_until = time.monotonic() + got["silent_s"]
        if path == "/__tip":
            tip(got["deg"])
        out = json.dumps(truth()).encode()
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": out})
