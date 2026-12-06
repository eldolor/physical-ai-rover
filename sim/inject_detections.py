# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
sim/inject_detections.py -- 3.250.B: a stairs detection injected into the
simulator's camera frames, for one live mission (C9).

The simulator has no stairs, so the stairs watch (3.244) never sees one in a
live run. This module is an ASGI entry point, `sim.inject_detections:app`,
that the demo starts in place of `robot.server:app`. It wraps
`MockRobot.get_camera_frame` so that, once the robot has asked for
`SIM_INJECT_AFTER` frames (default 10), a flight of stairs is placed
`SIM_INJECT_AHEAD_M` (default 1.2) m in front of the robot, fixed in the world
from then on; every later frame whose camera sees it (within 1.8 m, +-33
degrees of the body heading) carries one extra `{"label": "stairs", ...}`
detection, as the brain's own in-process C9 test does
(`tests/test_speed_limit_3250.py`). Nothing else is touched: the detection is
data in a frame, so it reaches the brain only through the robot server's
camera route, exactly as a real detector's would, and the robot server's
safety is not involved (the watch steers; it never vetoes).

Simulator only: it refuses to load when `ROBOT_MODE` is not `sim`.
"""

import math
import os
import threading

MAX_RANGE_M = 1.8
HALF_FOV_DEG = 33.0
LABEL = "stairs"


def refuse_unless_sim() -> None:
    mode = os.environ.get("ROBOT_MODE") or "sim"
    if mode != "sim":
        raise RuntimeError(f"sim.inject_detections is simulator-only; ROBOT_MODE is {mode!r}")


class StairsInjector:
    """One fixed flight, placed ahead of the robot on frame `after`."""

    def __init__(self, after: int = 10, ahead_m: float = 1.2):
        self.after, self.ahead_m = int(after), float(ahead_m)
        self.n = 0
        self.at = None            # (x_m, y_m) once placed
        self.reported = 0
        self._lock = threading.Lock()

    def detection(self, pose: dict):
        """The detection dict for this frame, or None. `pose`: the world's
        x_m, y_m, heading_deg (heading 0 is -y, clockwise positive)."""
        with self._lock:
            self.n += 1
            if self.at is None:
                if self.n < self.after:
                    return None
                h = math.radians(pose["heading_deg"])
                self.at = (pose["x_m"] + self.ahead_m * math.sin(h),
                           pose["y_m"] - self.ahead_m * math.cos(h))
            dx, dy = self.at[0] - pose["x_m"], self.at[1] - pose["y_m"]
            r = math.hypot(dx, dy)
            b = (math.degrees(math.atan2(dx, -dy)) - pose["heading_deg"] + 180) % 360 - 180
            if r > MAX_RANGE_M or abs(b) > HALF_FOV_DEG:
                return None
            self.reported += 1
            return {"label": LABEL, "bearing_deg": round(b, 2), "distance_m": round(r, 3)}


def install(after: int = 10, ahead_m: float = 1.2) -> StairsInjector:
    """Wrap `MockRobot.get_camera_frame` (once per process)."""
    refuse_unless_sim()
    from sim.mock_robot import MockRobot
    if getattr(MockRobot, "_stairs_injector", None) is not None:
        return MockRobot._stairs_injector          # once per process
    from sim.mock_world import MockWorld

    inj = StairsInjector(after, ahead_m)
    plain = MockRobot.get_camera_frame

    def get_camera_frame(self):
        frame = plain(self)
        det = inj.detection(MockWorld(self.world).get_pose())
        if det is not None:
            frame = dict(frame)
            frame["detections"] = list(frame.get("detections") or []) + [det]
        return frame

    MockRobot.get_camera_frame = get_camera_frame
    MockRobot._stairs_injector = inj
    return inj


def _build():
    install(int(os.environ.get("SIM_INJECT_AFTER", 10)),
            float(os.environ.get("SIM_INJECT_AHEAD_M", 1.2)))
    from robot.server import app as robot_app
    return robot_app


def __getattr__(name):
    """`app` is built on first use, so importing this module (its tests) does
    not start a robot server."""
    if name == "app":
        built = globals()["app"] = _build()
        return built
    raise AttributeError(name)
