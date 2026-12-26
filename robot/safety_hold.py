# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/safety_hold.py

The floor band's hold (3.252.H), off by default: `_BandHold`, one per
`robot/safety.py` `SafetyController` (3.438). It never imports `robot.safety`
or `robot.safety_geometry`; `robot/safety.py` re-exports every name here.
"""

import logging
import math
import os
import threading
import time
from typing import Optional, Tuple

import numpy as np

from robot.interface import ZONE_NO_TARGET, ZONE_RANGE, ZONE_UNUSABLE
from robot.motion import scan_points_cm

logger = logging.getLogger("safety")


# ---------------- 3.252.H: the band hold ----------------
#
# The Rover's near-field phantoms ride with the body: a range in the floor
# band's bottom rows that stays put while the body drives. A real thing ahead
# closes by the distance the body drives. `_BandHold` passes, for one frame,
# a band zone nearer than BAND_HOLD_NEAR_CM only when both of these hold over
# the last BAND_HOLD_CM of forward travel, the travel confirmed by the lidar:
#
# * its column's near readings stayed within BAND_HOLD_TOL_CM (the
#   phantoms' spread; 3.5 cm in the simulator); and
# * projected back along the travel (BAND_HOLD_EVIDENCE_CM or more ago), the
#   point it names was seen empty in at least BAND_HOLD_ABSENT_MIN frames and
#   seen occupied in none. The band's columns are 0.76 deg wide, so a real
#   thing off the centre line sweeps across columns as the body closes and is
#   fresh in each; the first check alone would pass it. A world-fixed thing
#   was seen where it now projects; a phantom was not.
#
# Travel counts only when the lidar's straight-ahead returns, predicted
# through the odometry (turns included), agree within BAND_HOLD_LIDAR_TOL_CM.
# A disagreement (wheels turning, body still: slip or a stall the encoders
# count), a reverse, or unreadable wheels void everything held. Off unless
# ROBOT_BAND_HOLD=1 (or `band_hold=True`). PLAN-ros-alignment 3.252.H.
BAND_HOLD_ENV = "ROBOT_BAND_HOLD"
BAND_HOLD_NEAR_CM = 35.0           # brain/hazards.py BAND_NEAR_CM: the near field
BAND_HOLD_TOL_CM = 3.5             # the simulator's phantom spread (20-23.5 cm)
BAND_HOLD_CM = 8.0                 # confirmed travel a column must hold over (>= 2 x tol)
BAND_HOLD_SLACK_CM = 10.0          # frames kept past BAND_HOLD_CM (a column read in them holds)
BAND_HOLD_EVIDENCE_CM = 7.0        # back-projection only from frames this far back
BAND_HOLD_EVIDENCE_TOL_CM = 1.5    # a reading this near the projected range: occupied
BAND_HOLD_ABSENT_MIN = 3           # frames that must have seen the point empty
BAND_HOLD_LIDAR_TOL_CM = 2.0       # the lidar's closing against the wheels'
BAND_HOLD_LIDAR_HALF_DEG = 3.0     # "straight ahead" for the lidar
BAND_HOLD_LIDAR_MIN_RETURNS = 3
BAND_HOLD_PENDING_CM = 2.0         # wheel travel past the last lidar confirmation
BAND_HOLD_TURN_DEG = 20.0          # heading spread over the frames kept
BAND_HOLD_BACK_CM = 0.5            # a reverse farther than this voids
BAND_HOLD_SCAN_RANGE_M = 8.0       # the confirmation scan's reach (the D500 reads to 12 m)
BAND_HOLD_MERGE_CM = 0.25          # frames nearer than this (and 1 deg) merge
BAND_HOLD_MERGE_DEG = 1.0
BAND_HOLD_MAX_FRAMES = 256
BAND_HOLD_MAX_READINGS = 6         # per column per frame
BAND_HOLD_LOG_S = 10.0             # the INFO summary's period
BAND_HOLD_STALE_CM = 6.0           # the same band this far of travel: a stale grid, void


def band_hold_setting(value=None) -> bool:
    """`band_hold=` as given, else ROBOT_BAND_HOLD ("1" on; unset or "0"
    off). Anything else raises: a typo must not read as off."""
    if value is not None:
        return bool(value)
    raw = os.environ.get(BAND_HOLD_ENV, "").strip()
    if raw in ("", "0"):
        return False
    if raw == "1":
        return True
    raise ValueError(f"{BAND_HOLD_ENV}={raw!r}: expected 1 or 0")


class _HoldFrame:
    __slots__ = ("w", "X", "Y", "h", "ranges", "absent", "pts", "fwd", "band", "ok", "n")

    def __init__(self, w, X, Y, h, band, pts, fwd):
        self.w, self.X, self.Y, self.h = w, X, Y, h     # cm, cm, cm, deg (unwrapped, CW+)
        self.band = band                 # (cols, fov, pan, origin, min_cm, max_cm)
        self.ranges = {}                 # column -> ranges read there (cm)
        self.absent = set()              # columns that read nothing in range
        self.pts = pts                   # the lidar's forward sector, body cm (x, y right)
        self.fwd = fwd                   # median x straight ahead, or None
        self.ok = None                   # confirmed against which base frame (its `n`)
        self.n = 0                       # its serial, set by the hold


class _BandHold:
    """3.252.H's state, one per controller, every read and write under one
    lock (the wheel loop, a verb's thread and `/depth` all vet). It only ever
    PASSES a zone: anything it cannot judge is vetted as before."""

    def __init__(self):
        self._lock = threading.Lock()
        self._frames = []
        self._w_max = None
        self._serial = 0
        self.passed = 0                  # zones passed, over the controller's life
        self.voids = {}                  # reason -> count
        self.last_passed = frozenset()   # the columns passed on the latest vet
        self._logged = (time.monotonic(), 0, {})     # (when, passed, voids) at the last summary
        self._image = None               # (the band's contents, wheel travel when first read)
        self._recent = {}                # column -> wheel travel when it was last passed

    # -- state --
    def _void(self, why: str) -> None:
        if self._frames:
            self.voids[why] = self.voids.get(why, 0) + 1
            logger.debug("band hold voided: %s", why)
        self._frames = []
        self._w_max = None

    @staticmethod
    def _pose(robot) -> Optional[Tuple[float, float]]:
        """(signed mean wheel travel cm, odometry heading deg) or None."""
        try:
            w = robot.get_wheel_state() or {}
            o = robot.get_odometry() or {}
            if not (w.get("usable") and w.get("left") and w.get("right")
                    and o.get("usable") and o.get("heading_deg") is not None):
                return None
            travel = ((float(w["left"]["position_rad"]) + float(w["right"]["position_rad"]))
                      / 2.0 * float(w["wheel_radius_m"]) * 100.0)
            heading = float(o["heading_deg"])
        except Exception:  # noqa: BLE001 -- unread is unknown motion
            return None
        if not (math.isfinite(travel) and math.isfinite(heading)):
            return None
        return travel, heading

    @staticmethod
    def _sector(robot, lidar_x_cm: float):
        """The lidar's returns within BAND_HOLD_TURN_DEG + a margin of
        straight ahead, body cm (x ahead, y RIGHT), and their median x within
        BAND_HOLD_LIDAR_HALF_DEG; (None, None) when there is no scan."""
        get_scan = getattr(robot, "get_scan", None)
        if get_scan is None:
            return None, None
        try:
            scan = get_scan(max_range_m=BAND_HOLD_SCAN_RANGE_M)
            if not scan or not scan.get("usable", True):
                return None, None
            pts = np.array(list(scan_points_cm(scan, lidar_x_cm / 100.0)),
                           dtype=float).reshape(-1, 2)
        except Exception:  # noqa: BLE001 -- no confirmation, never an exception
            return None, None
        if not len(pts):
            return None, None
        xs, ys = pts[:, 0], -pts[:, 1]          # y LEFT -> y right
        bear = np.degrees(np.arctan2(ys, xs - lidar_x_cm))
        keep = (np.abs(bear) <= BAND_HOLD_TURN_DEG + BAND_HOLD_LIDAR_HALF_DEG + 5.0) & (
            xs > lidar_x_cm) & np.isfinite(xs) & np.isfinite(ys)
        sx, sy = xs[keep], ys[keep]
        return (sx, sy), _BandHold._fwd(sx, sy, lidar_x_cm)

    @staticmethod
    def _fwd(xs, ys, lidar_x_cm: float) -> Optional[float]:
        if xs is None or not len(xs):
            return None
        near = np.abs(np.degrees(np.arctan2(ys, xs - lidar_x_cm))) <= BAND_HOLD_LIDAR_HALF_DEG
        if int(near.sum()) < BAND_HOLD_LIDAR_MIN_RETURNS:
            return None
        return float(np.median(xs[near]))

    @staticmethod
    def _to(frame, X, Y):
        """World (dead-reckoned) cm -> `frame`'s body cm (x ahead, y right)."""
        h = math.radians(frame.h)
        dx, dy = X - frame.X, Y - frame.Y
        return dx * math.cos(h) + dy * math.sin(h), -dx * math.sin(h) + dy * math.cos(h)

    @staticmethod
    def _world(frame, x, y):
        h = math.radians(frame.h)
        return (frame.X + x * math.cos(h) - y * math.sin(h),
                frame.Y + x * math.sin(h) + y * math.cos(h))

    def _agrees(self, base, f, lidar_x_cm) -> Optional[bool]:
        """Does `f`'s straight-ahead return sit where `base`'s returns,
        carried through the odometry, say it should? None: cannot tell."""
        if f.fwd is None or base.pts is None:
            return None
        bx, by = base.pts
        h0, h1 = math.radians(base.h), math.radians(f.h)
        WX = base.X + bx * math.cos(h0) - by * math.sin(h0)
        WY = base.Y + bx * math.sin(h0) + by * math.cos(h0)
        dx, dy = WX - f.X, WY - f.Y
        px = dx * math.cos(h1) + dy * math.sin(h1)
        py = -dx * math.sin(h1) + dy * math.cos(h1)
        pred = self._fwd(px, py, lidar_x_cm)
        if pred is None:
            return None
        return abs(pred - f.fwd) <= BAND_HOLD_LIDAR_TOL_CM

    # -- one vet --
    def judge(self, robot, band: tuple, zones: list, cands: list, lidar_x_cm: float) -> frozenset:
        """Record this frame and answer the candidates' columns it passes.
        `band`: (cols, fov, pan, origin, min_cm, max_cm); `zones`: the band's
        zones; `cands`: [(column, distance_cm, bearing_deg incl. pan)] --
        the zones nearer than BAND_HOLD_NEAR_CM inside the corridor."""
        with self._lock:
            out = self._judge(robot, band, zones, cands, lidar_x_cm)
            self.last_passed = out
            self.passed += len(out)
            self._summary()
            return out

    def went_blind(self, robot, zones: list) -> frozenset:
        """The columns passed within the last BAND_HOLD_CM of travel (by the
        wheels, either way) that, or a neighbour of which, now read
        unusable: a passed thing that came inside the band's minimum range.
        They bind at the band's blind edge (Thermos: a thing that arrived
        at the phantoms' ranges is passed until it goes blind). Unread
        wheels: every recent column."""
        with self._lock:
            if not self._recent:
                return frozenset()
            pose = self._pose(robot)
            if pose is not None:
                self._recent = {c: w0 for c, w0 in self._recent.items()
                                if abs(pose[0] - w0) <= BAND_HOLD_CM}
            out = set()
            for c in self._recent:
                if not 0 <= c < len(zones):
                    continue                 # a band with fewer columns now
                for n in (c - 1, c, c + 1):
                    z = zones[n] if 0 <= n < len(zones) else None
                    if isinstance(z, dict) and z.get("status") == ZONE_UNUSABLE:
                        out.add(c)
            return frozenset(out)

    def _summary(self) -> None:
        """At most every BAND_HOLD_LOG_S, and only when something changed:
        the zones passed and the voids since the last line (INFO)."""
        now = time.monotonic()
        when, passed, voids = self._logged
        if now - when < BAND_HOLD_LOG_S:
            return
        new_voids = {k: v - voids.get(k, 0) for k, v in self.voids.items() if v != voids.get(k, 0)}
        if self.passed != passed or new_voids:
            logger.info("band hold: %d zones passed, voids %s in the last %.0f s",
                        self.passed - passed, new_voids or "{}", now - when)
        self._logged = (now, self.passed, dict(self.voids))

    def _judge(self, robot, band, zones, cands, lidar_x_cm) -> frozenset:
        if not cands and not self._frames:
            return frozenset()
        pose = self._pose(robot)
        if pose is None:
            self._void("wheels_unread")
            return frozenset()
        w, heading = pose
        if self._w_max is not None and w < self._w_max - BAND_HOLD_BACK_CM:
            self._void("reverse")
        # The same band again (code review): a grid that has not updated
        # names the pose it was taken at, never this one, so it is never
        # recorded again. Its answer stands for BAND_HOLD_STALE_CM of travel
        # (a camera slower than the vets), then everything held is void.
        # Nor after a void: the image keeps its pose until the band changes.
        image = tuple((z.get("status"), z.get("distance_cm")) if isinstance(z, dict) else None
                      for z in zones)
        if self._image is not None and self._image[0] == image:
            moved = abs(w - self._image[1])
            if moved > BAND_HOLD_STALE_CM and self._frames:
                self._void("stale_grid")
                return frozenset()
            if moved >= BAND_HOLD_MERGE_CM:
                if not self._frames:
                    return frozenset()
                return self.last_passed & frozenset(c[0] for c in cands)
        else:
            self._image = (image, w)
        last = self._frames[-1] if self._frames else None
        if last is not None:
            dh = (heading - last.h + 180.0) % 360.0 - 180.0
            h = last.h + dh
            dw = w - last.w
            mid = math.radians(last.h + dh / 2.0)
            X, Y = last.X + dw * math.cos(mid), last.Y + dw * math.sin(mid)
        else:
            h, X, Y = heading, 0.0, 0.0
        self._w_max = w if self._w_max is None else max(self._w_max, w)
        if (last is not None and abs(w - last.w) < BAND_HOLD_MERGE_CM
                and abs(h - last.h) < BAND_HOLD_MERGE_DEG and last.band == band):
            frame = last                 # the same place: one frame, more readings
        else:
            pts, fwd = self._sector(robot, lidar_x_cm)
            frame = _HoldFrame(w, X, Y, h, band, pts, fwd)
            self._serial += 1
            frame.n = self._serial
            self._frames.append(frame)
        for i, z in enumerate(zones):
            if not isinstance(z, dict):
                continue
            st = z.get("status")
            if st == ZONE_NO_TARGET:
                frame.absent.add(i)
            elif st == ZONE_RANGE and z.get("distance_cm") is not None:
                try:
                    d = float(z["distance_cm"])
                except (TypeError, ValueError, OverflowError):
                    continue
                if math.isfinite(d):
                    got = frame.ranges.setdefault(i, [])
                    got.append(d)
                    if len(got) > BAND_HOLD_MAX_READINGS:
                        del got[0]           # the latest kept (Thermos: a thing that came later)
        # Keep the window (and the frame just before it), at most MAX frames.
        floor_w = w - BAND_HOLD_CM - BAND_HOLD_SLACK_CM
        keep = [f for f in self._frames if f.w >= floor_w]
        if len(keep) > BAND_HOLD_MAX_FRAMES:
            keep = keep[-BAND_HOLD_MAX_FRAMES:]
        self._frames = keep
        if not cands:
            return frozenset()
        # Travel confirmed by the lidar, against the window's first frame.
        base = next((f for f in keep if f.pts is not None), None)
        if base is None:
            return frozenset()
        confirmed = None
        for f in keep:
            if f is base:
                continue
            if f.ok != base.n:
                agree = self._agrees(base, f, lidar_x_cm)
                if agree is False:
                    self._void("slip")
                    return frozenset()
                if agree is None:
                    continue
                f.ok = base.n
            confirmed = f.w if confirmed is None else max(confirmed, f.w)
        if confirmed is None or w - confirmed > BAND_HOLD_PENDING_CM:
            return frozenset()
        if base.w > confirmed - BAND_HOLD_CM:
            return frozenset()
        hs = [f.h for f in keep]
        if max(hs) - min(hs) > BAND_HOLD_TURN_DEG:
            return frozenset()
        here = keep[-1]
        out = set()
        for col, d, bdeg in cands:
            if self._passes(keep, here, col, d, bdeg, band, confirmed):
                out.add(col)
                self._recent[col] = w
        return frozenset(out)

    def _passes(self, keep, here, col, d, bdeg, band, confirmed) -> bool:
        # 1. the column held its range over the confirmed travel
        early = late = False
        lo = hi = d
        for f in keep:
            near = [r for r in f.ranges.get(col, ()) if r < BAND_HOLD_NEAR_CM]
            if not near:
                continue
            if f.w <= confirmed - BAND_HOLD_CM:
                early = True
            late = True
            lo, hi = min(lo, *near), max(hi, *near)
            if hi - lo > BAND_HOLD_TOL_CM:
                return False
        if not (early and late):
            return False
        # 2. projected back, the point was seen empty and never occupied
        origin = band[3]
        b = math.radians(bdeg)
        WX, WY = self._world(here, origin + d * math.cos(b), d * math.sin(b))
        absent = 0
        for f in keep:
            if here.w - f.w < BAND_HOLD_EVIDENCE_CM:
                continue
            cols, fov, pan, f_origin, min_cm, max_cm = f.band
            x, y = self._to(f, WX, WY)
            dk = math.hypot(x - f_origin, y)
            bk = math.degrees(math.atan2(y, x - f_origin)) - pan
            c = int(math.floor((bk + fov / 2.0) / fov * cols))
            if not (0 <= c < cols) or not (min_cm <= dk <= max_cm):
                continue                 # it could not have been seen there
            past = {}
            for n in (c - 1, c, c + 1):
                got = f.ranges.get(n, ())
                if any(abs(r - dk) <= BAND_HOLD_EVIDENCE_TOL_CM for r in got):
                    return False         # seen there: world-fixed
                past[n] = n in f.absent or any(r > dk + BAND_HOLD_EVIDENCE_TOL_CM for r in got)
            # Seen past by the column itself; or, where only a nearer reading
            # hid it there, by both neighbours. An unusable or unread column
            # is no evidence (Thermos).
            hidden = bool(f.ranges.get(c)) and not past[c]
            absent += past[c] or (hidden and past[c - 1] and past[c + 1])
        return absent >= BAND_HOLD_ABSENT_MIN
