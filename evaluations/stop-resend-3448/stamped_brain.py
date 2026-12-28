# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.443's gap_brain.py with every request the brain sends a row in RUN_DIR/left as it
leaves and one in RUN_DIR/ended with how it ended (run.py starts it). A frozen robot
server logs a request late, so what left when is stamped here. BRAIN names the brain.
ZONES: the pose names a saved map with no dock of its own, and there is a goal route, so
the mission's dock is its start: a zone over it is left out and goes back when it ends."""
import itertools
import json
import os
import threading
import time
from pathlib import Path

import httpx

from control.remote_navigator import RemoteNavigator
from control.remote_world import RemoteWorld

RUN_DIR, BRAIN = Path(os.environ["RUN_DIR"]), os.environ.get("BRAIN", "b0")
_send, _n = httpx.Client.send, itertools.count()


def _row(name, **row):
    with open(RUN_DIR / name, "a") as f:
        f.write(json.dumps({"brain": BRAIN, **row}) + "\n")


def send(self, request, **kw):
    n, end = next(_n), "failed"
    _row("left", n=n, t=time.time(), method=request.method, path=request.url.path,
         thread=threading.current_thread().name)
    try:
        response = _send(self, request, **kw)
        end = response.status_code
        return response
    finally:
        _row("ended", n=n, t=time.time(), end=end)


httpx.Client.send = send

if os.environ.get("ZONES"):
    _pose = RemoteWorld.get_pose
    RemoteWorld.get_pose = lambda self: {**{k: v for k, v in _pose(self).items() if k != "dock"},
                                         "usable": True, "frame_id": "a-saved-map"}
    RemoteNavigator.available = lambda self: True

from gap_brain import app  # noqa: E402,F401
