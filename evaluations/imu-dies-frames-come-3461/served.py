# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.A: the real robot server, with one route more. `GET /__att`: what the body's `get_attitude()` and the guard's `status()`
say. `DESIGN=1` puts the trial design (`alive.py`) in front of `HardwareRobot`: a frame from a dead IMU goes on without its IMU
keys, so the body's own staleness rule speaks."""
import json
import os
import time

from robot.hardware_robot import HardwareRobot

if os.environ.get("DESIGN") == "1":
    from alive import ImuAlive
    real = HardwareRobot._on_base_feedback

    def feedback(self, frame):
        if not hasattr(self, "_alive"):
            self._alive = ImuAlive()
        if not self._alive.feed(frame, time.monotonic()):
            frame = {k: v for k, v in frame.items() if k not in ("ax", "ay", "az", "gx", "gy", "gz")}
        return real(self, frame)

    HardwareRobot._on_base_feedback = feedback

from robot.server import app as inner  # noqa: E402  (it builds the robot, so after the lines above)

guard = inner.state.tilt_guard


async def app(scope, receive, send):
    if scope["type"] != "http" or scope.get("path") != "/__att":
        return await inner(scope, receive, send)
    await receive()
    est = guard.robot._attitude
    out = json.dumps({"now": time.monotonic(), "att": guard.robot.get_attitude(), "rejected": est.rejected, "samples": est.samples,
                      "tilt": guard.status()}).encode()
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": out})
