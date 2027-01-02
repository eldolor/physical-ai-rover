# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.A: the real robot server, with one route more. `GET /__att`: what the body's `get_attitude()` and the guard's `status()`
say. `DESIGN=1` puts the trial design in (`alive.py`), `DESIGN=kept` the one with the braking allowance kept."""
import json
import os
import time

if os.environ.get("DESIGN") in ("1", "kept"):
    import alive
    alive.patch(kept=os.environ["DESIGN"] == "kept")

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
