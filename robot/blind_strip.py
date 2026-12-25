# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.431: the veto's memory of a low thing in the floor band's blind strip.

The depth camera's floor band reads nothing nearer than its minimum range (20
cm from the lens on the OAK-D Lite, about 14 cm past the bumper) and nothing
beside a pivot or astern. A sock it ranged goes unusable as the robot closes,
the centre columns read clear, and nothing binds (3.74's known gap). This
keeps what the band ranged, in a dead-reckoned frame carried by the wheels,
so the veto can still judge it once the band cannot see it.

* **Recorded:** every band range within RECORD_CM of the lens, binned in
  CELL_CM cells; a cell keeps its latest hit point, the images that ranged
  it, the least and most lens range it was ranged at, and where the lens was
  at its first and latest hit. An image is placed at the pose it was taken
  at (the body's `sensor_age_s()` ago, off the last second of poses), and an
  image among the last RECENT_IMAGES is not recorded again (a grid read by
  `/depth`, the wheel loop and a verb, or a camera slower than the vets).
* **Bound (world-fixed only):** a cell ranged in CONFIRM_IMAGES images over a
  lens-range span of CONFIRM_SPAN_CM or more, with the lens moved that far
  between its first and latest hit. A thing on the floor closes on the lens
  as the robot drives; 3.252's near-field phantoms ride with the body at
  20-23.5 cm from the lens, so a cell they fill never spans 5 cm, and noise
  on a robot standing still never moves the lens.
* **Forgotten:** a cell the band sees clear CLEAR_TIMES times in a row (its
  point in the band's view, the column there reading nothing or a range
  CLEAR_TOL_CM or more past it), from different images or poses; a hit
  resets the count. A cell farther than KEEP_CM from `base_link` (the robot
  moved away). Past MAX_CELLS, unbound cells first, then the farthest.
  Nothing else: a real sock does not expire (3.431 D5).
* **Unread pose:** nothing is recorded or forgotten, and the cells are
  answered in the body frame of the last pose that read: they bind where
  they were (3.74's hold failed open on a feedback blip). A step over
  RESET_CM of wheel travel or RESET_DEG of heading between two reads in a
  row is a reset of the odometry (a board reboot), not a move: the body
  stays put and the reference is taken again (`resets`). So is the same
  step across an unread stretch in which the wheels went unread too: no
  motion is allowed without fresh wheel feedback (3.34). Across one in
  which the wheels read and the heading did not, it could be a real turn,
  so every cell is forgotten (`forgot["lost_pose"]`): the memory then
  answers what the band alone would, never a point it cannot place.

The memory holds state only; `robot/safety.py`'s `SafetyController` reads the
pose and the grid, hands them in, and judges the answered points with the
corridor and turn rules it judges the scan with. One instance per robot
server, shared by its controllers (3.74's review: one hold per controller
drifted apart); every read and write is under one lock. PLAN-ros-alignment
3.431.

Frames: the dead-reckoned frame is cm, heading in degrees clockwise-positive
(the odometry's), body y to the RIGHT, as `_BandHold`'s; `points()` answers
the body frame the veto uses, x ahead and y LEFT, cm from `base_link`.
"""

import collections
import logging
import math
import os
import threading
import time
from typing import Optional, Tuple

import numpy as np

from robot.interface import ZONE_NO_TARGET, ZONE_RANGE

logger = logging.getLogger(__name__)

ENV = "ROBOT_BLIND_STRIP_MEMORY"
CELL_CM = 2.0                 # the bins
RECORD_CM = 60.0              # band ranges recorded within this of the lens (D7: inside KEEP_CM)
CONFIRM_IMAGES = 3            # images that ranged a cell before it binds ...
CONFIRM_SPAN_CM = 5.0         # ... over this lens-range span and lens travel (phantoms: 3.5)
CLEAR_TOL_CM = 3.0            # a range this far past a point sees it clear
CLEAR_TIMES = 2               # clear observations in a row that forget a cell
CLEAR_EDGE_CM = 0.5           # a point this far inside where the band sees floor is unseen
KEEP_CM = 70.0                # farther than this from base_link: moved away
MAX_CELLS = 2048
RECENT_IMAGES = 8             # images remembered, so a repeat is not recorded twice
POSE_HISTORY_S = 1.0          # poses kept, to place an image read late
RESET_CM = 20.0               # a step this big between two reads is a reset, not a move
RESET_DEG = 45.0
LOG_S = 10.0                  # the INFO summary's period


def setting(value=None) -> bool:
    """`value` as given (True/False), else ROBOT_BLIND_STRIP_MEMORY ("1" on,
    "0" or unset off). Anything else raises: a typo must not read as off."""
    if value is not None:
        return bool(value)
    raw = os.environ.get(ENV, "").strip()
    if raw in ("", "0"):
        return False
    if raw == "1":
        return True
    raise ValueError(f"{ENV}={raw!r}: expected 1 or 0")


def resolved(config_value: bool) -> bool:
    """The robot server's answer: ROBOT_BLIND_STRIP_MEMORY when set (either
    way), else `safety.blind_strip_memory` from config/robot.yaml."""
    if os.environ.get(ENV, "").strip() == "":
        return bool(config_value)
    return setting(None)


class _Cell:
    __slots__ = ("x", "y", "images", "rmin", "rmax", "last", "lens0", "lens1", "clear", "seen_at",
                 "seen_frame")

    def __init__(self, x, y, r, serial, lens):
        self.x, self.y = x, y            # the latest hit, dead-reckoned cm
        self.images = 1
        self.rmin = self.rmax = r        # lens ranges it was ranged at (cm)
        self.last = serial               # the image that last ranged it
        self.lens0 = self.lens1 = lens   # the lens at its first and latest hit
        self.clear = 0                   # clear observations in a row
        self.seen_at = None              # the latest clear observation's key
        self.seen_frame = None           # ... and its frame number, when the band carries one

    @property
    def bound(self) -> bool:
        return (self.images >= CONFIRM_IMAGES and self.rmax - self.rmin >= CONFIRM_SPAN_CM
                and math.hypot(self.lens1[0] - self.lens0[0],
                               self.lens1[1] - self.lens0[1]) >= CONFIRM_SPAN_CM)


class BlindStripMemory:
    """3.431's state. Pose in: `(signed mean wheel travel cm, odometry
    heading deg)` or None (unread). Band in: its parsed fields."""

    clock = staticmethod(time.monotonic)

    def __init__(self):
        self._lock = threading.Lock()
        self._cells = {}
        self._X = self._Y = 0.0          # the body, dead-reckoned cm
        self._h = None                   # its heading, unwrapped deg (None: never read)
        self._raw_h = None               # the heading last read (deg)
        self._w = None                   # the wheel travel last read (cm)
        self._poses = collections.deque()          # (t, X, Y, h)
        self._images = collections.deque(maxlen=RECENT_IMAGES)
        self._serial = 0
        self._arrays = None              # (xs, ys) of the bound cells, cached
        self.recorded = 0                # images recorded
        self.forgot = {"seen_clear": 0, "moved_away": 0, "full": 0, "lost_pose": 0}
        self._gap = False                # an unread pose since the last read ...
        self._gap_moving = False         # ... with the wheels read in it (they could move)
        self.unread = 0                  # calls with an unread pose
        self.resets = 0                  # odometry resets taken
        self._logged = (time.monotonic(), 0, dict(self.forgot))

    # -- the pose --
    def _advance(self, pose, moving: bool = False) -> bool:
        """Carry the body to `pose`; False when it is unread. `moving`: the
        pose is unread but the wheels read, so the body could be moving."""
        try:
            w, heading = float(pose[0]), float(pose[1])
        except (TypeError, ValueError, IndexError):
            w = heading = float("nan")
        if not (math.isfinite(w) and math.isfinite(heading)):
            self.unread += 1
            if self._h is not None:
                self._gap = True
                self._gap_moving = self._gap_moving or bool(moving)
            return False
        if self._h is None:
            self._w, self._raw_h, self._h = w, heading, heading
        else:
            dh = (heading - self._raw_h + 180.0) % 360.0 - 180.0
            dw = w - self._w
            self._w, self._raw_h = w, heading
            if (abs(dw) > RESET_CM or abs(dh) > RESET_DEG) and self._gap_moving:
                # A move or a reboot across a stretch the wheels read in and
                # the heading did not: no frame places the cells now (review).
                self.forgot["lost_pose"] += len(self._cells)
                self._cells.clear()
                self._arrays = None
                self.resets += 1
                logger.warning("blind strip: pose lost (%.1f cm, %.1f deg across a gap); memory cleared", dw, dh)
            elif abs(dw) > RESET_CM or abs(dh) > RESET_DEG:
                # D4: a reboot or a re-zero, not a move: the body stays put
                # and only the readings' reference is taken again.
                self.resets += 1
                logger.warning("blind strip: odometry reset (%.1f cm, %.1f deg in one step)", dw, dh)
            elif dw or dh:
                mid = math.radians(self._h + dh / 2.0)
                self._X += dw * math.cos(mid)
                self._Y += dw * math.sin(mid)
                self._h += dh
                self._arrays = None
        self._gap = self._gap_moving = False
        now = self.clock()
        self._poses.append((now, self._X, self._Y, self._h))
        while self._poses and self._poses[0][0] < now - POSE_HISTORY_S:
            self._poses.popleft()
        return True

    def _pose_at(self, age_s: Optional[float]):
        """(X, Y, h) the body had `age_s` ago (the oldest kept, if older); now
        with no age."""
        if not age_s or not age_s > 0 or not self._poses:
            return self._X, self._Y, self._h
        then = self._poses[-1][0] - age_s
        best = self._poses[0]
        for p in self._poses:
            if p[0] <= then:
                best = p
            else:
                break
        return best[1], best[2], best[3]

    @staticmethod
    def _to(X0, Y0, h_deg, X, Y):
        """Dead-reckoned cm -> the body frame of pose (X0, Y0, h): x ahead, y RIGHT."""
        h = math.radians(h_deg)
        dx, dy = X - X0, Y - Y0
        return dx * math.cos(h) + dy * math.sin(h), -dx * math.sin(h) + dy * math.cos(h)

    # -- one band image --
    def observe(self, pose, zones: list, centres: list, fov: float, pan: float,
                origin: float, min_cm: Optional[float], max_cm: Optional[float],
                age_s: Optional[float] = None, frame=None, moving: bool = False) -> None:
        """Record a band image and count what it sees clear. `zones` are the
        band's zones, `centres` their centre bearings (deg, right positive),
        `min_cm`/`max_cm` the lens ranges it can see clear between (None:
        unknown, nothing is forgotten by sight; the caller takes the nearer
        floor the camera sees, where a real camera's lowest ray meets it),
        `age_s` how old it is (None: taken now). `frame`: the depth frame's
        number when the band carries one, so a frame read twice counts as
        one clear look (review). `moving`: `_advance()`'s."""
        with self._lock:
            if not self._advance(pose, moving):
                return
            image = (pan, origin, tuple(
                (z.get("status"), z.get("distance_cm"), z.get("bearing_deg"))
                if isinstance(z, dict) else None for z in zones))
            X0, Y0, h0 = self._pose_at(age_s)
            if image not in self._images:
                self._images.append(image)
                self._serial += 1
                self.recorded += 1
                self._record(zones, centres, pan, origin, X0, Y0, h0)
            if min_cm is not None and len(zones):
                self._count_clear(zones, fov, pan, origin, min_cm,
                                  math.inf if max_cm is None else max_cm, X0, Y0, h0,
                                  (hash(image), round(X0, 1), round(Y0, 1), round(h0, 1)), frame)
            self._forget_far()
            self._arrays = None
            self._summary()

    def _record(self, zones, centres, pan, origin, X0, Y0, h0):
        h = math.radians(h0)
        c, s = math.cos(h), math.sin(h)
        lens = (X0 + origin * c, Y0 + origin * s)
        for zone, centre in zip(zones, centres):
            if not isinstance(zone, dict) or zone.get("status") != ZONE_RANGE:
                continue
            try:
                d = float(zone["distance_cm"])
                b = zone.get("bearing_deg")
                b = math.radians((centre if b is None else float(b)) + pan)
            except (TypeError, ValueError, KeyError, OverflowError):
                continue
            if not (math.isfinite(d) and math.isfinite(b)) or d > RECORD_CM or d < 0.0:
                continue
            x, y = origin + d * math.cos(b), d * math.sin(b)       # body, y right
            X, Y = X0 + x * c - y * s, Y0 + x * s + y * c
            key = (math.floor(X / CELL_CM), math.floor(Y / CELL_CM))
            cell = self._cells.get(key)
            if cell is None:
                self._cells[key] = _Cell(X, Y, d, self._serial, lens)
                continue
            cell.x, cell.y = X, Y
            cell.rmin, cell.rmax = min(cell.rmin, d), max(cell.rmax, d)
            cell.lens1 = lens
            cell.clear, cell.seen_at = 0, None
            if cell.last != self._serial:
                cell.images += 1
                cell.last = self._serial

    def _count_clear(self, zones, fov, pan, origin, min_cm, max_cm, X0, Y0, h0, key, frame):
        if not self._cells or not fov > 0:
            return
        keys = list(self._cells)
        X = np.array([self._cells[k].x for k in keys])
        Y = np.array([self._cells[k].y for k in keys])
        bx, by = self._to(X0, Y0, h0, X, Y)
        lx = bx - origin
        r = np.hypot(lx, by)
        bear = np.degrees(np.arctan2(by, lx)) - pan
        cols = len(zones)
        col = np.floor((bear + fov / 2.0) / fov * cols).astype(int)
        view = (col >= 0) & (col < cols) & (r >= min_cm + CLEAR_EDGE_CM) & (r <= max_cm)
        for i in np.flatnonzero(view).tolist():
            cell = self._cells[keys[i]]
            if cell.last == self._serial and cell.clear == 0:
                continue                     # ranged in this very image
            z = zones[col[i]]
            if not isinstance(z, dict):
                continue
            status = z.get("status")
            if status == ZONE_NO_TARGET:
                clear = True
            elif status == ZONE_RANGE:
                try:
                    clear = float(z["distance_cm"]) >= r[i] + CLEAR_TOL_CM
                except (TypeError, ValueError, KeyError, OverflowError):
                    clear = False
            else:
                clear = False                # unusable: no evidence either way
            if not clear or cell.seen_at == key:
                continue                     # the same observation again counts once
            if frame is not None and cell.seen_frame == frame:
                continue                     # the same frame, read again from a moved pose
            cell.clear += 1
            cell.seen_at, cell.seen_frame = key, frame
            if cell.clear >= CLEAR_TIMES:
                del self._cells[keys[i]]
                self.forgot["seen_clear"] += 1

    def _forget_far(self):
        if not self._cells:
            return
        keys = list(self._cells)
        X = np.array([self._cells[k].x for k in keys])
        Y = np.array([self._cells[k].y for k in keys])
        far = np.hypot(X - self._X, Y - self._Y)
        for i in np.flatnonzero(far > KEEP_CM).tolist():
            del self._cells[keys[i]]
            self.forgot["moved_away"] += 1
            self._arrays = None
        if len(self._cells) > MAX_CELLS:
            left = sorted((self._cells[k].bound, -math.hypot(self._cells[k].x - self._X,
                                                             self._cells[k].y - self._Y), k)
                          for k in self._cells)
            for _b, _d, k in left[:len(self._cells) - MAX_CELLS]:
                del self._cells[k]
                self.forgot["full"] += 1
            self._arrays = None

    # -- the answer --
    def points(self, pose, moving: bool = False) -> Tuple[np.ndarray, np.ndarray]:
        """The bound cells' points in the body frame now: (x ahead, y LEFT)
        cm from base_link. An unread pose answers the last read one's."""
        with self._lock:
            if self._advance(pose, moving):
                self._forget_far()
            if self._arrays is None:
                pts = [(c.x, c.y) for c in self._cells.values() if c.bound]
                if not pts or self._h is None:
                    self._arrays = (np.zeros(0), np.zeros(0))
                else:
                    P = np.array(pts)
                    x, y = self._to(self._X, self._Y, self._h, P[:, 0], P[:, 1])
                    self._arrays = (x, -y)
            return self._arrays

    def stats(self) -> dict:
        with self._lock:
            return {"cells": len(self._cells),
                    "bound": sum(c.bound for c in self._cells.values()),
                    "recorded": self.recorded, "forgot": dict(self.forgot),
                    "unread": self.unread, "resets": self.resets}

    def _summary(self) -> None:
        now = time.monotonic()
        when, recorded, forgot = self._logged
        if now - when < LOG_S:
            return
        if self.recorded != recorded:
            logger.info("blind strip: %d cells (%d bound), %d images, forgot %s in the last %.0f s",
                        len(self._cells), sum(c.bound for c in self._cells.values()),
                        self.recorded - recorded,
                        {k: v - forgot.get(k, 0) for k, v in self.forgot.items()}, now - when)
        self._logged = (now, self.recorded, dict(self.forgot))
