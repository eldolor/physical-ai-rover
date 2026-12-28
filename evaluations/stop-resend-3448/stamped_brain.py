# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.443's gap_brain.py with every request the brain sends a row in RUN_DIR/asks:
when it left, how long it took and how it ended (run.py starts it). A frozen robot
server logs a request late, so what left when is stamped here. BRAIN names the brain.
ZONES: the pose names a saved map with no dock of its own, and there is a goal route, so
the mission's dock is its start: a zone over it is left out and goes back when it ends."""
import json
import os
import threading
import time
from pathlib import Path

import httpx

from control.remote_navigator import RemoteNavigator
from control.remote_world import RemoteWorld

RUN_DIR, BRAIN = Path(os.environ["RUN_DIR"]), os.environ.get("BRAIN", "b0")
_send = httpx.Client.send


def send(self, request, **kw):
    t0, end = time.time(), "failed"
    try:
        response = _send(self, request, **kw)
        end = response.status_code
        return response
    finally:
        with open(RUN_DIR / "asks", "a") as f:
            f.write(json.dumps({"t": t0, "done": time.time(), "brain": BRAIN, "method": request.method,
                                "path": request.url.path, "end": end,
                                "thread": threading.current_thread().name}) + "\n")


httpx.Client.send = send

if os.environ.get("ZONES"):
    _pose = RemoteWorld.get_pose
    RemoteWorld.get_pose = lambda self: {**{k: v for k, v in _pose(self).items() if k != "dock"},
                                         "usable": True, "frame_id": "a-saved-map"}
    RemoteNavigator.available = lambda self: True

from gap_brain import app  # noqa: E402,F401
