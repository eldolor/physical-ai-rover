# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Is the robot in a tight spot, and has it earned the smaller stop line? --
PLAN-ros-alignment.md 3.430.

`robot/safety.py` keeps 20 cm in the open. In a tight spot it slows, and may then
keep 10 cm at 0.10 m/s or 5 cm at 0.05 m/s (`BANDS`). This module answers two
questions for it, from the lidar and the wheels alone; it commands nothing.

* **Tight** (`is_tight`): three or more compact objects within `NEAR_M`, or a
  path under `PATH_CM` wide. A wall is not an object.
* **Earned** (`TightSpot.earned`): for all of the last `EARN_S` the spot read
  tight, every command was at or under the band's speed, and what blocks the way
  now was there then. A person walking up was not there, so never earns it. The
  wait also covers the braking: `velocity_rad_s` is the COMMAND on the real board,
  so nothing here can measure a speed directly.

Every unknown answers "not tight" or "not earned": the 20 cm line.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Callable, Optional, Tuple

import numpy as np

# (speed m/s, line cm), fastest first. Each line is over the stopping distance at
# its speed (6.5 and 4.5 cm); `required_clearance_cm()` keeps the larger anyway.
BANDS: Tuple[Tuple[float, float], ...] = ((0.10, 10.0), (0.05, 5.0))
NEAR_M = 1.0              # an object counts when its nearest return is this near
OBJECT_MAX_CM = 45.0      # a compact cluster; larger is a wall or furniture's side
OBJECTS_MIN = 3
PATH_CM = 60.0            # left plus right of the center line
PATH_AHEAD_CM = 40.0      # how far past the leading edge the path is measured
PATH_BLOCK_CM = 5.0       # only what is this much nearer than what blocks the way
SCAN_M = 1.5              # the scan's range: a wall within NEAR_M shows its length
EARN_S = 0.5              # TIGHT_EARN_S
HOLD_S = 0.5              # TIGHT_HOLD_S: open readings before the speed comes up
GAP_S = 0.25              # nobody vetted for this long: nothing is remembered
STILL_CM = 2.0            # a return within this of the blocker, then: it was there
SPEED_EPS = 1e-6


def _clusters(xs, ys, split_cm: float) -> list:
    """Runs of neighboring returns (bearing order, ends joined), split where the
    chassis could pass between two of them."""
    n = len(xs)
    if n == 0:
        return []
    gaps = np.hypot(np.roll(xs, -1) - xs, np.roll(ys, -1) - ys) > split_cm
    cuts = np.flatnonzero(gaps)
    if len(cuts) == 0:
        return [np.arange(n)]
    order = np.roll(np.arange(n), -(int(cuts[0]) + 1))
    return [c for c in np.split(order, np.flatnonzero(gaps[order]) + 1) if len(c)]


def is_tight(xs, ys, geom, direction: int, block_cm: Optional[float]) -> bool:
    """`xs`, `ys`: one scan's returns in the body frame, cm, the robot's own mast
    left out. `block_cm`: the room in the swept corridor that way (None: clear)."""
    if not len(xs):
        return False
    near = 0
    for c in _clusters(xs, ys, 2.0 * geom.half_wid_cm):
        cx, cy = xs[c], ys[c]
        if (np.hypot(cx, cy).min() <= NEAR_M * 100.0
                and math.hypot(np.ptp(cx), np.ptp(cy)) <= OBJECT_MAX_CM):
            near += 1
    if near >= OBJECTS_MIN:
        return True
    along = direction * xs
    reach = geom.half_len_cm + PATH_AHEAD_CM
    if block_cm is not None:
        reach = min(reach, geom.half_len_cm + block_cm - PATH_BLOCK_CM)
    beside = (along >= -geom.half_len_cm) & (along <= reach)
    left, right = ys[beside & (ys > 0)], -ys[beside & (ys < 0)]
    return bool(len(left) and len(right) and left.min() + right.min() < PATH_CM)


class TightSpot:
    """One controller's memory of the last `EARN_S` of vets."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        # Under `drive: ros` a verb's wait runs beside the `/wheels` vets: one vet,
        # read() to note(), holds this throughout.
        self.lock = threading.RLock()
        # (t, direction, tight, |command| m/s, pose, returns in the body frame)
        self._seen: deque = deque()
        self._pose = (0.0, 0.0, 0.0)              # dead reckoned, cm and rad
        self._wheels: Optional[Tuple[float, float]] = None
        self._tight_at: Optional[float] = None
        self.tight = False                        # the last reading, for /health
        self.open_vet = False                     # read() ran, note() has not
        self.used = False                         # the last vet held a smaller line

    def reset(self) -> None:
        self._seen.clear()

    def begin(self) -> None:
        self.open_vet = False

    def lost(self) -> None:
        """No usable scan: not tight, and nothing remembered."""
        self.tight = self.open_vet = False
        self.reset()

    def _track(self, w: dict) -> bool:
        """Carry the pose by the wheels. False (and nothing kept) without them."""
        if not w.get("usable"):
            self._wheels = None
            self.reset()
            return False
        now = (w["left"]["position_rad"], w["right"]["position_rad"])
        was, self._wheels = self._wheels, now
        if was is None:
            self.reset()
            return True
        r = w["wheel_radius_m"] * 100.0
        dl, dr = (now[0] - was[0]) * r, (now[1] - was[1]) * r
        turn = (dr - dl) / (w["track_width_m"] * 100.0)
        x, y, h = self._pose
        mid, ds = h + turn / 2.0, (dl + dr) / 2.0
        self._pose = (x + ds * math.cos(mid), y + ds * math.sin(mid), h + turn)
        return True

    def read(self, wheels: dict, xs, ys, geom, direction: int,
             block_cm: Optional[float]) -> bool:
        """One vet's reading. Call before `earned()`; `note()` closes the vet."""
        now = self.clock()
        if not self._track(wheels):
            self.lost()
            return False
        self.open_vet = True
        if self._seen and (now - self._seen[-1][0] > GAP_S or self._seen[-1][1] != direction):
            self.reset()
        self.tight = is_tight(xs, ys, geom, direction, block_cm)
        if self.tight:
            self._tight_at = now
        else:
            self.reset()
        self._now = (now, direction, self.tight, self._pose, xs, ys)
        return self.tight

    def slow(self) -> bool:
        """Tight now, or left less than `HOLD_S` ago: the speed stays down."""
        return self._tight_at is not None and self.clock() - self._tight_at < HOLD_S or self.tight

    def note(self, v_m_s: float) -> None:
        """The speed this vet let through."""
        if not self.open_vet:
            return
        self.open_vet = False
        now, direction, tight, pose, xs, ys = self._now
        if not tight:
            return
        self._seen.append((now, direction, abs(v_m_s), pose, xs, ys))
        while len(self._seen) > 1 and now - self._seen[1][0] >= EARN_S:
            self._seen.popleft()

    def earned(self, cap_m_s: float, blocker: Optional[Tuple[float, float]]) -> bool:
        """Whether the band at `cap_m_s` may be used now. `blocker`: the nearest
        return in the way, body frame, cm; None when the way is clear."""
        if not self.tight or not self._seen:
            return False
        first = self._seen[0]
        if self._now[0] - first[0] < EARN_S:
            return False
        if any(s[2] > cap_m_s + SPEED_EPS for s in self._seen):
            return False
        if blocker is None:
            return True
        # The blocker, carried back into the body frame it would have had then.
        x, y, h = self._pose
        wx = x + blocker[0] * math.cos(h) - blocker[1] * math.sin(h)
        wy = y + blocker[0] * math.sin(h) + blocker[1] * math.cos(h)
        x0, y0, h0 = first[3]
        dx, dy = wx - x0, wy - y0
        bx = dx * math.cos(h0) + dy * math.sin(h0)
        by = -dx * math.sin(h0) + dy * math.cos(h0)
        return bool(len(first[4]) and np.hypot(first[4] - bx, first[5] - by).min() <= STILL_CM)
