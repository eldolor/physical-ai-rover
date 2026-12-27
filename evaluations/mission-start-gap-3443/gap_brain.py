# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The real brain server with one of the start's awaits after its build held
(run.py starts it). HOLD_AT is `pose`, `zones` or `record`: while RUN_DIR/hold
is there, the first call through it touches RUN_DIR/held and waits for `hold`
to go. RUN_DIR/fail: the start raises at that await, or just after it. RUN_DIR/taken
is touched as a start takes its slot. No HOLD_AT: nothing is patched but that."""
import os
import sys
import threading
import time
from pathlib import Path

import control.brain_server as bs
from control.mission_runner import MissionRunner
from control.remote_world import RemoteWorld
from control.stream_recorder import MissionRecorder

RUN_DIR = Path(os.environ["RUN_DIR"])
AT = os.environ.get("HOLD_AT")


def _held(real):
    def call(*args, **kwargs):
        # The keeper reads the pose and sends zones on a thread of its own; the
        # scheduler reads the pose at a brain's first moments, not through
        # `_pose_and_frame()` as the start does.
        if ((AT != "pose" or sys._getframe(1).f_code.co_name == "_pose_and_frame")
                and threading.current_thread().name != "nogo-keeper"
                and (RUN_DIR / "hold").exists()
                and not (RUN_DIR / "held").exists()):
            (RUN_DIR / "held").touch()
            while (RUN_DIR / "hold").exists():
                time.sleep(0.002)
            if AT == "zones" and (RUN_DIR / "fail").exists():
                raise RuntimeError("a fault in the gap")
        return real(*args, **kwargs)
    return call


def _fails(real):
    def call(*args, **kwargs):
        if (RUN_DIR / "fail").exists():
            raise RuntimeError("a fault in the gap")
        return real(*args, **kwargs)
    return call


if AT:
    if AT == "zones":                       # sent only when the pose names a saved map
        _pose = RemoteWorld.get_pose
        RemoteWorld.get_pose = lambda self: {**_pose(self), "usable": True, "frame_id": "a-saved-map"}
    owner, name = {"pose": (RemoteWorld, "get_pose"), "zones": (bs.nogo_store_mod, "push"),
                   "record": (MissionRecorder, "open")}[AT]
    setattr(owner, name, _held(getattr(owner, name)))
    # What a failing start raises in: the step on the event loop after that await,
    # or, for `zones`, the await itself.
    after = {"pose": "read_dock", "record": "start"}.get(AT)
    if after:
        setattr(MissionRunner, after, _fails(getattr(MissionRunner, after)))

_set = bs.set_mission_id


def _taken(mission_id):
    (RUN_DIR / "taken").touch()
    return _set(mission_id)


bs.set_mission_id = _taken

from control.brain_server import app  # noqa: E402,F401
