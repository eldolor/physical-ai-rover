# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.A: the real robot server, with one route more. `GET /__att`: what the body's `get_attitude()` and the guard's `status()`
say. `DESIGN=1` puts the trial design in (`alive.py`), `DESIGN=kept` the one with the braking allowance kept: both for the code before 3.461.B only. `RECORD=1`: for bar 6, every sample that the estimator got, with its
state after it, and every call of the guard with its clock and what the body answered in it, as in 3.459's `served.py`. `GET /__calls`: those.
`/__att` says too when the last frame came, with which IMU fields (`frames`: the newest 60)."""
import collections
import json
import os
import threading
import time

if os.environ.get("DESIGN") in ("1", "kept"):
    import alive
    alive.patch(kept=os.environ["DESIGN"] == "kept")

from robot.attitude import AttitudeEstimator  # noqa: E402

kept, deep, frames = {"samples": [], "calls": []}, threading.local(), collections.deque(maxlen=60)
IMU, RECORD, _update = ("ax", "ay", "az", "gx", "gy", "gz"), os.environ.get("RECORD") == "1", AttitudeEstimator.update


def sample(est, raw, t, speed=None):             # under the body's own lock
    out = _update(est, raw, t, speed)
    kept["samples"].append([t, *(raw[k] for k in IMU), speed, est.pitch, est.roll, est.pitch_rate, est.roll_rate])
    return out


if RECORD:
    AttitudeEstimator.update = sample            # before the robot is built, so that its first sample is kept too

from robot.server import app as inner  # noqa: E402  (it builds the robot, so after the lines above)

guard = inner.state.tilt_guard
body = guard.robot


def arrives(frame, real=body._on_base_feedback):
    frames.append([round(time.monotonic(), 4), *(frame.get(k) for k in IMU)])
    return real(frame)


body._on_base_feedback = arrives                 # what reaches the robot server, whatever the harness thinks it sent


def record():
    attitude, wheels = body.get_attitude, body.get_wheel_state

    def told(name, real):
        def answer():
            out = real()
            if getattr(deep, "row", None) is not None:
                deep.row.setdefault(name, out)
            return out
        return answer

    def keep(name):
        real = getattr(guard, name)

        def call(*a):
            if getattr(deep, "row", None) is not None:
                return real(*a)                  # inside another call of the guard: that one's own
            deep.row = row = {"t": time.monotonic(), "call": name, "args": a}
            kept["calls"].append(row)
            try:
                return real(*a)
            finally:
                deep.row = None
        setattr(guard, name, call)
    body.get_attitude, body.get_wheel_state = told("att", attitude), told("wheels", wheels)
    for name in ("update", "limit", "confirm", "unusable", "refuses_verb", "backoff_command", "clear", "stop_backoff"):
        keep(name)


if RECORD:
    record()


async def app(scope, receive, send):
    if scope["type"] != "http" or scope.get("path") not in ("/__att", "/__calls"):
        return await inner(scope, receive, send)
    await receive()
    est = guard.robot._attitude
    out = json.dumps(kept).encode() if scope["path"] == "/__calls" else json.dumps({"now": time.monotonic(), "att": guard.robot.get_attitude(), "rejected": est.rejected, "samples": est.samples, "frames": list(frames),
                      "tilt": guard.status()}).encode()
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": out})
