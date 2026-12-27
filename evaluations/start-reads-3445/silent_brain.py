# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The real brain server, whose start meets one of 3.445's cases (run.py starts it).

CASE `body`: the pose names a saved map and its dock, zones are stored for it, and
the no-go keeper, which would have read the body before the start, could not.
`dock`: every pose is unusable. `odometry`: the same, with a goal route, so the
start wants the odometry. `both`: `odometry`, silent from the second pose on. `second`: the start's first pose is unusable, its
second is not, with a goal route. `plain`: nothing changed. RUN_DIR/arm (`all` or
`reads`): the robot server falls silent as the start's own read goes out.
Every request the brain sends is a row in RUN_DIR/asks: the thread it left
from, and whether that was the event loop's. RUN_DIR/kept: what the runner
knew at its first tick."""
import asyncio
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

import httpx

import control.brain_server as bs
from control.mission_runner import MissionRunner
from control.remote_robot import RemoteRobot, RobotUnreachable
from control.remote_world import RemoteWorld

RUN_DIR = Path(os.environ["RUN_DIR"])
CASE = os.environ.get("CASE", "plain")
LAUNCH = ("read_dock", "set_nogo", "start", "read_for_start", "_dock_clear_m")    # the start's, dev's and this branch's


def _on_loop():
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


def _from_start():
    """This read is the start's own: not the keeper's, the scheduler's or a tick's."""
    names = {(Path(f.filename).name, f.name) for f in traceback.extract_stack()}
    return (any(("mission_runner.py", n) in names for n in LAUNCH)
            and ("mission_runner.py", "tick") not in names)


def _silence():
    arm = RUN_DIR / "arm"
    if arm.exists() and _from_start():
        arm.rename(RUN_DIR / "silent")


_send = httpx.Client.send


def send(self, request, **kw):
    t0, loop, end = time.time(), _on_loop(), "failed"
    try:
        response = _send(self, request, **kw)
        end = response.status_code
        return response
    finally:
        with open(RUN_DIR / "asks", "a") as f:
            f.write(json.dumps({"t": t0, "took": round(time.time() - t0, 4), "method": request.method,
                                "path": request.url.path, "said": request.content.decode(errors="replace")[:300],
                                "loop": loop, "end": end,
                                "thread": threading.current_thread().name}) + "\n")


httpx.Client.send = send

_pose, _describe, _odometry = RemoteWorld.get_pose, RemoteRobot.describe, RemoteRobot.get_odometry


def get_pose(self):
    if CASE in ("dock", "both"):
        _silence()
    got = _pose(self)
    if CASE == "body":
        at = {k: got[k] for k in ("x_m", "y_m", "heading_deg")}
        return {**got, "usable": True, "frame_id": "a-saved-map", "dock": at}
    if CASE in ("dock", "odometry", "both") or (
            CASE == "second" and sys._getframe(1).f_code.co_name == "_pose_and_frame"):
        return {"usable": False, "reason": "no pose yet"}
    return got


def describe(self):
    if CASE == "body" and self._body is None:
        if threading.current_thread().name == "nogo-keeper":
            raise RobotUnreachable("GET", "/body", "not read yet")      # or the client has it already
        _silence()
    return _describe(self)


def get_odometry(self):
    if CASE == "odometry":
        _silence()
    return _odometry(self)


RemoteWorld.get_pose, RemoteRobot.describe, RemoteRobot.get_odometry = get_pose, describe, get_odometry
if CASE in ("odometry", "both", "second"):
    bs.RemoteNavigator.available = lambda self: True

_tick = MissionRunner.tick


def tick(self):
    if not getattr(self, "_kept_3445", False):
        self._kept_3445 = True
        s = self.status()
        with open(RUN_DIR / "kept", "a") as f:
            f.write(json.dumps({
                "dock": self._dock, "dock_frame": self._dock_frame, "dock_saved": self._dock_saved,
                "dock_read": self._dock_read, "odom0": self._dock_odom0, "clear_m": self._dock_clear,
                "zones": self.nogo_zones, "refused": self.nogo_dock_refused, "frame": self.nogo_frame,
                "home": self._home is not None, "late": self._dock_late_at is not None,
                "outcome": s.get("outcome"), "nogo": s.get("nogo"), "return": s.get("return")}) + "\n")
    return _tick(self)


MissionRunner.tick = tick

from control.brain_server import app  # noqa: E402,F401
