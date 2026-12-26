# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/stairs_guard.py -- 3.243: a stairs zone a person drew is a hard stop.

A stairs zone is a 3.161 zone with `kind: "stairs"` (an axis-aligned
rectangle in the saved map's house frame, `world/nogo.py`). 3.161's areas
and walls are not a safety veto. A stairs zone is: `robot/safety.py` asks
this guard, in series with the cone, the corridor, the floor band and the
drop guard (3.159), on every path (CLAUDE.md rule 4). It never replaces
the drop guard.

**The line** is the zone grown by `STAIRS_MARGIN_M`. The chassis' outline
(the URDF rectangle, centred on the rotation centre) is never let across it.
* A straight move's clearance is the outline's travel to the line, plus
  the creep bar (`clearance()`). Moving away is never refused.
* A pivot that brings the outline closer to the line, once inside it, is
  refused (`pivot_blocked()`). Turning away is always allowed.

**The pose.** `refresh()` (a robot-server thread, every `REFRESH_S`) reads
the wheels, then the world's pose. The pose is placed when it was taken (its
`age_s`, from `RosWorld.get_pose_aged()`, before the read began), and carried
forward by the wheels' travel since then, from a short wheel history. Between
reads, and while the pose is stale or lost, the position is that pose
dead-reckoned by the wheels. After `LOST_TRAVEL_MAX_M` of dead reckoning, or
a wheel jump, the estimate is dropped (`no_pose`). House frame: x east, y south, heading a compass
bearing (clockwise from north), as `WorldInterface.get_pose()` answers.

**Stale or lost.** With no usable pose on the zones' map for `POSE_FRESH_S`,
the line grows to `STALE_REACH_M` plus `DRIFT_PER_M` of the wheels' travel
since the last good pose. Motion toward a stairs zone that near is refused,
and motion away is not.

**No pose since start** on a map with stairs (`no_pose`), or a pose on a map
without them while another has some (`not_current`): nothing can be placed
in the zones' frame, so nothing is refused. `status()` says so, and the twin
shows it (never paused silently, 3.243 D4).

**Kept with the map** (D2): every set the robot server is sent is written
here, as its stairs zones only, to `<dir>/<frame_id>.json`. The file is
removed when the set holds none. The file for the map a pose names is loaded,
so the veto needs neither the brain nor a mission after a restart. The
directory is under `recordings/`, which git ignores: a home's floor plan.
The robot server uploads none of it; the board's backup of recordings/
copies it to the user's own private bucket (3.380).

Pure Python, imported by the robot server only, which builds one guard and
hands it to its controllers (`SafetyController.stairs`); a controller with
none (the brain's, a test's) has no stairs veto. It imports nothing of the
robot server.
"""

from __future__ import annotations

import collections
import json
import logging
import math
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger("stairs_guard")

STAIRS = "stairs"
# D3. The line: the zone grown by this. slam_toolbox's error on a saved map
# is about one 5 cm cell; a pose up to 0.2 s old is carried forward by the
# wheels; a finger on the 390 px map is a few cm more.
STAIRS_MARGIN_M = 0.15
# D3, stale or lost: a loop closure moves the pose up to ~0.3 m; the stop
# from the chassis' 0.6 m/s cap is 0.45 m (placeholder braking 0.5 m/s^2 plus
# 0.15 s to react); plus the margin -- 0.9 m, so 1.0 m.
STALE_REACH_M = 1.0
# Skid-steer odometry's drift per metre on a smooth floor [PLACEHOLDER until
# the Rover measures track_scrub].
DRIFT_PER_M = 0.10
# world/ros_world.py's POSE_STALE_S.
POSE_FRESH_S = 1.0
# Review: past this much dead reckoning with no pose the estimate is dropped
# (state `no_pose`, said plainly): the reach would be 2 m and growing.
LOST_TRAVEL_MAX_M = 10.0
# Review: a wheel step this large between two reads is an odometer reset, not travel.
JUMP_M = 0.5
JUMP_DEG = 90.0
# Wheel readings kept, by time, to place a pose when it was taken (review: by
# count, several vets a tick kept well under a pose's age).
HISTORY_S = POSE_FRESH_S + 1.0
# Steps a straight move is followed before the answer is the travel so far
# (conservative: a line sooner than it is). Sliding along a zone just outside
# its line is the slow case (review: 30 zones at 5 mm steps outran a tick).
MAX_STEPS = 48
REFRESH_S = 0.2
# How far ahead a straight move is followed. Past this nothing is binding:
# every bar is under 0.5 m.
HORIZON_M = 1.2
# The smallest step when following a move: a graze shallower than this may be
# stepped over (well under the margin's slack).
MIN_STEP_M = 0.005
# The chassis' outline is the body description's `footprint` (Y8, 3.278: it
# was a copy, 0.253 x 0.231): the robot server hands the guard its robot's
# (`StairsGuard(footprint=)`), and every geometry function below takes one.
STATES = ("none", "armed", "stale", "lost", "unplaced", "no_pose", "not_current")
FRAME_ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
MAX_FILE_BYTES = 256_000
DEFAULT_DIR = Path(__file__).resolve().parents[1] / "recordings" / "stairs"


def default_dir() -> Path:
    return Path(os.environ.get("ROBOT_STAIRS_DIR") or DEFAULT_DIR)


def stairs_only(zones) -> list:
    return [dict(z) for z in zones or () if isinstance(z, dict) and z.get("kind") == STAIRS]


# ---------------- geometry (metres, house frame) ----------------

def outline(x: float, y: float, heading_deg: float, footprint) -> list:
    """The chassis' four corners at a pose (x east, y south, compass heading),
    `footprint` the body's (`robot.body.Footprint`)."""
    h = math.radians(heading_deg)
    fx, fy = math.sin(h), -math.cos(h)       # forward
    rx, ry = math.cos(h), math.sin(h)        # to the right
    a, b = footprint.length_m / 2, footprint.width_m / 2
    return [(x + fx * s * a + rx * t * b, y + fy * s * a + ry * t * b)
            for s, t in ((1, 1), (1, -1), (-1, -1), (-1, 1))]


def _rect(z: dict) -> list:
    return [(z["x0"], z["y0"]), (z["x1"], z["y0"]), (z["x1"], z["y1"]), (z["x0"], z["y1"])]


def _point_seg(p, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
    return math.hypot(a[0] + t * dx - p[0], a[1] + t * dy - p[1])


def _overlap(A, B) -> bool:
    """Two convex polygons overlap (separating axes; touching counts)."""
    for P in (A, B):
        n = len(P)
        for i in range(n):
            (x1, y1), (x2, y2) = P[i], P[(i + 1) % n]
            ax, ay = y1 - y2, x2 - x1
            pa = [ax * x + ay * y for x, y in A]
            pb = [ax * x + ay * y for x, y in B]
            if max(pa) < min(pb) - 1e-12 or max(pb) < min(pa) - 1e-12:
                return False
    return True


def poly_rect_distance(poly, z: dict) -> float:
    """Metres from a convex polygon to a zone's rectangle; 0 if they meet."""
    R = _rect(z)
    if _overlap(poly, R):
        return 0.0
    best = math.inf
    for P, Q in ((poly, R), (R, poly)):
        n = len(Q)
        for p in P:
            for i in range(n):
                best = min(best, _point_seg(p, Q[i], Q[(i + 1) % n]))
    return best


def _signed_centre(x: float, y: float, z: dict) -> float:
    """The point's distance to the rectangle: positive outside, negative inside."""
    dx = max(z["x0"] - x, 0.0, x - z["x1"])
    dy = max(z["y0"] - y, 0.0, y - z["y1"])
    if dx or dy:
        return math.hypot(dx, dy)
    return -min(x - z["x0"], z["x1"] - x, y - z["y0"], z["y1"] - y)


def travel_to_line(x, y, heading_deg, direction: int, z: dict, grow: float, footprint,
                   horizon: float = HORIZON_M) -> Optional[float]:
    """Metres the outline may travel straight (`direction` +1 ahead, -1
    astern) before it comes within `grow` of zone `z`. 0.0 when already
    within and the move goes deeper; None when it never does within
    `horizon` (or the move leaves). The distance along a straight line is
    convex in the travel, so the first crossing is found by stepping, then
    halving."""
    h = math.radians(heading_deg)
    ux, uy = direction * math.sin(h), -direction * math.cos(h)

    def d(t):
        return poly_rect_distance(outline(x + ux * t, y + uy * t, heading_deg, footprint), z)
    d0 = d(0.0)
    if d0 <= grow:
        if d(MIN_STEP_M) < d0 - 1e-6:
            return 0.0
        # Already over the zone itself (both 0): deeper is the centre going in.
        if d0 == 0.0 and (_signed_centre(x + ux * MIN_STEP_M, y + uy * MIN_STEP_M, z)
                          < _signed_centre(x, y, z) - 1e-9):
            return 0.0
        return None
    # Nothing within reach: the outline's centre is at most its half
    # diagonal from any corner.
    if d0 > horizon + grow:
        return None
    # The outline moves at unit speed, so the distance falls by at most the
    # travel: a step of (distance - grow) can never pass the line.
    t, prev, steps = 0.0, d0, 0
    while t < horizon:
        steps += 1
        if steps > MAX_STEPS:
            return _settle(d, t, horizon, grow)
        nxt = min(t + max(prev - grow, MIN_STEP_M), horizon)
        cur = d(nxt)
        if cur <= grow:
            lo, hi = t, nxt
            for _ in range(12):
                mid = (lo + hi) / 2
                if d(mid) <= grow:
                    hi = mid
                else:
                    lo = mid
            return lo
        if cur > prev + 1e-9:
            return None             # past the nearest point: it only grows now
        t, prev = nxt, cur
    return None


def _settle(d, t0: float, t1: float, grow: float) -> Optional[float]:
    """Past MAX_STEPS: the convex distance's minimum on [t0, t1] by golden
    search; None if it stays outside the line, else the first crossing."""
    a, b = t0, t1
    g = (math.sqrt(5) - 1) / 2
    c, e = b - g * (b - a), a + g * (b - a)
    fc, fe = d(c), d(e)
    for _ in range(20):
        if fc < fe:
            b, e, fe = e, c, fc
            c = b - g * (b - a)
            fc = d(c)
        else:
            a, c, fc = c, e, fe
            e = a + g * (b - a)
            fe = d(e)
    tm = (a + b) / 2
    if d(tm) > grow:
        return None
    lo, hi = t0, tm
    for _ in range(12):
        mid = (lo + hi) / 2
        if d(mid) <= grow:
            hi = mid
        else:
            lo = mid
    return lo


def turn_closes(x, y, heading_deg, turn_deg: float, z: dict, grow: float,
                footprint) -> Optional[float]:
    """After turning `turn_deg` (compass: positive is clockwise, a right
    turn) in place: the outline's distance to zone `z` if it ends within
    `grow` AND closer than now, else None."""
    now = poly_rect_distance(outline(x, y, heading_deg, footprint), z)
    after = poly_rect_distance(outline(x, y, heading_deg + turn_deg, footprint), z)
    return after if after <= grow and after < now - 1e-6 else None


# ---------------- the guard ----------------

class StairsGuard:
    """The robot server's one guard. Thread safe: the wheel loop, a verb's
    thread and the refresh thread all ask it."""

    def __init__(self, pose_fn: Callable[[], dict], wheels_fn: Optional[Callable[[], dict]] = None,
                 directory=None, clock: Callable[[], float] = time.monotonic,
                 footprint=None):
        # Y8 (3.278): the outline judged, the robot's description's footprint
        # (the robot server passes its robot's); built without one, the
        # simulated Rover's (robot/body.py), never a copy.
        if footprint is None:
            from robot.body import sim_body
            footprint = sim_body().footprint
        self.footprint = footprint
        self.pose_fn = pose_fn
        self.wheels_fn = wheels_fn
        self.dir = Path(directory) if directory else default_dir()
        self.clock = clock
        self._lock = threading.Lock()           # held for arithmetic only, never across I/O
        self._refresh_lock = threading.Lock()   # one refresh at a time (review: no rewind)
        self._frame: Optional[str] = None       # the map whose stairs are loaded
        self._zones: list = []
        self._stored = set(self._glob())        # the maps with a stairs file (no glob per vet)
        self._est = None                        # [x, y, heading] on _est_frame
        self._est_frame: Optional[str] = None
        self._wheels_at = None                  # (left_rad, right_rad) last integrated
        self._history = collections.deque()     # (t, left_rad, right_rad), oldest first
        self._wheels_t = None                   # when _wheels_at was read
        self._placed = False                    # an estimate on the loaded map was ever held
        self._good_at: Optional[float] = None   # when the last usable pose was TAKEN
        self._travel_since_good = 0.0
        self._pose_now: Optional[dict] = None   # the last answer, usable or not
        self._seen_frame = False                # a pose has named a saved map since start

    # ---- the file kept with each map (D2) ----

    def _path(self, frame_id) -> Optional[Path]:
        if not isinstance(frame_id, str) or not FRAME_ID_RE.fullmatch(frame_id):
            return None
        return self.dir / f"{frame_id}.json"

    def _load(self, frame_id: Optional[str]) -> list:
        p = self._path(frame_id)
        if p is None:
            return []
        try:
            if p.stat().st_size > MAX_FILE_BYTES:
                raise ValueError("larger than any set of zones")
            doc = json.loads(p.read_text())
            zones = doc.get("zones") if isinstance(doc, dict) else None
            if not isinstance(zones, list):
                raise ValueError("not a stairs file")
            out = []
            for z in stairs_only(zones):
                vals = [float(z[k]) for k in ("x0", "y0", "x1", "y1")]
                if not all(math.isfinite(v) for v in vals) or vals[0] >= vals[2] or vals[1] >= vals[3]:
                    raise ValueError("a bad rectangle")
                out.append({"id": str(z.get("id")), "x0": vals[0], "y0": vals[1],
                            "x1": vals[2], "y1": vals[3], "kind": STAIRS})
            return out
        except FileNotFoundError:
            return []
        except Exception as e:  # noqa: BLE001 -- a damaged file: refuse to drive blind near it
            logger.error("stairs file %s unreadable (%s): every translation is refused "
                         "on that map until it is sent again", p, e)
            return [{"id": "damaged", "damaged": True}]

    def _save(self, frame_id: str, zones: list) -> None:
        p = self._path(frame_id)
        if p is None:
            return
        if not zones:
            try:
                p.unlink()
            except FileNotFoundError:
                pass
            return
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=f".{frame_id}.", dir=str(p.parent))
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump({"version": 1, "frame_id": frame_id, "zones": zones}, fh, indent=1)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, p)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        try:
            dfd = os.open(str(p.parent), os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass

    def _glob(self) -> list:
        try:
            return [p.stem for p in self.dir.glob("*.json") if not p.name.startswith(".")]
        except OSError:
            return []

    def stored_frames(self) -> list:
        with self._lock:
            return sorted(self._stored)

    def set_zones(self, frame_id: Optional[str], zones: list) -> int:
        """A set the robot server was sent (`PUT /world/nogo`): its stairs
        zones are kept for `frame_id`, on disk and, for the loaded map, here.
        Returns how many. Raises OSError if the file cannot be written, and
        ValueError for stairs on a map id no file can be named by: the caller
        refuses the set, so the person is told -- a stairs zone is never held
        only in memory."""
        keep = stairs_only(zones)
        if not frame_id:
            return 0
        if self._path(frame_id) is None:
            if keep:
                raise ValueError(f"stairs zones need a saved map id of {FRAME_ID_RE.pattern}")
            return 0
        # Under the refresh lock (review): a refresh that read the file before
        # this save must not put the old set back over this one.
        with self._refresh_lock:
            self._save(frame_id, keep)                   # I/O outside the state lock
            with self._lock:
                (self._stored.add if keep else self._stored.discard)(frame_id)
                if frame_id == self._frame or self._frame is None:
                    self._frame, self._zones = frame_id, keep
                return len(keep)

    # ---- the pose ----

    def _wheel_positions(self):
        """(t, left_rad, right_rad, radius, track) now, or None. No lock held."""
        if self.wheels_fn is None:
            return None
        try:
            w = self.wheels_fn()
        except Exception:  # noqa: BLE001 -- no wheels: the pose alone
            return None
        if not w or not w.get("usable"):
            return None
        try:
            return (self.clock(), float(w["left"]["position_rad"]), float(w["right"]["position_rad"]),
                    float(w["wheel_radius_m"]), float(w["track_width_m"]))
        except (KeyError, TypeError, ValueError):
            return None

    def _integrate(self, wp, catch_up: bool = False) -> None:
        """Carry the estimate forward to the wheel reading `wp` (under the
        lock). A reading older than the last one integrated is ignored
        (review: threads read outside the lock and arrive in any order).
        `catch_up`: the step from when a pose was taken to now, which may be
        long, so it is not judged a jump."""
        if wp is None:
            return
        if self._wheels_t is not None and wp[0] < self._wheels_t:
            return
        if not self._history or wp[0] >= self._history[-1][0]:
            self._history.append(wp[:3])
            while len(self._history) > 2 and self._history[1][0] < wp[0] - HISTORY_S:
                self._history.popleft()
        if self._est is None or self._wheels_at is None:
            self._wheels_at, self._wheels_t = wp[1:3], wp[0]
            return
        dl, dr = wp[1] - self._wheels_at[0], wp[2] - self._wheels_at[1]
        self._wheels_at, self._wheels_t = wp[1:3], wp[0]
        r, track = wp[3], wp[4]
        ds = (dl + dr) / 2.0 * r
        dth = (dr - dl) * r / track          # CCW positive: the compass heading falls
        if not catch_up and (abs(ds) > JUMP_M or abs(dth) > math.radians(JUMP_DEG)):
            # An odometer reset or a board restart (review): no travel to believe.
            # The estimate is dropped, so nothing is placed until a pose comes.
            logger.warning("stairs guard: the wheels jumped (%.2f m, %.0f deg); estimate dropped "
                           "until the next pose: translation refused near stairs", ds,
                           math.degrees(dth))
            self._est = None
            return
        x, y, h = self._est
        hm = math.radians(h - math.degrees(dth) / 2.0)
        self._est = [x + ds * math.sin(hm), y - ds * math.cos(hm), h - math.degrees(dth)]
        self._travel_since_good += abs(ds)
        if self._travel_since_good > LOST_TRAVEL_MAX_M and self._state_locked() in ("stale", "lost"):
            logger.warning("stairs guard: %.1f m dead-reckoned with no pose; estimate dropped",
                           self._travel_since_good)
            self._est = None

    def _wheels_then(self, t: float):
        """((left, right), time) of the reading at or just before `t`; None
        when the history does not reach back that far."""
        best = None
        for ht, l, r in self._history:
            if ht <= t + 1e-9:
                best = ((l, r), ht)
            else:
                break
        return best

    def refresh(self) -> None:
        """Read the wheels, then the pose (the refresh thread, and a PUT).
        The pose is placed when it was TAKEN (its `age_s` before the read
        began) and carried forward by the wheels since (review: a pose read
        over HTTP is already old)."""
        with self._refresh_lock:
            before = self._wheel_positions()
            t_ask = self.clock()
            try:
                pose = self.pose_fn() or {}
            except Exception:  # noqa: BLE001 -- unreadable is unusable
                pose = {}
            now = self._wheel_positions()
            frame = pose.get("frame_id") if pose.get("usable") else None
            xyh = None
            if frame is not None:
                try:
                    xyh = [float(pose["x_m"]), float(pose["y_m"]), float(pose["heading_deg"])]
                except (KeyError, TypeError, ValueError):
                    xyh = None
                if xyh is not None and not all(math.isfinite(v) for v in xyh):
                    xyh = None
            try:
                age = max(0.0, float(pose.get("age_s") or 0.0))
            except (TypeError, ValueError):
                age = 0.0
            zones = None
            if xyh is not None and frame != self._frame:
                zones = self._load(frame)                 # I/O outside the lock
            stored = self._glob()                         # a file restored meanwhile counts
            with self._lock:
                self._stored = set(stored)
                self._integrate(before)
                self._pose_now = pose
                if xyh is None:
                    self._integrate(now)
                    return                       # stale, then lost: the estimate carries on
                self._seen_frame = True
                if zones is not None:
                    self._frame, self._zones = frame, zones
                taken = t_ask - age
                self._est, self._est_frame = xyh, frame
                self._placed = True
                self._travel_since_good = 0.0
                base = self._wheels_then(taken) if self.wheels_fn is not None else None
                if base is None and self.wheels_fn is not None and age > 0:
                    # The history does not reach back to when it was taken:
                    # placed from the oldest kept, and counted stale (review).
                    base = (self._history[0][1:3], self._history[0][0]) if self._history else None
                    self._good_at = -math.inf
                else:
                    self._good_at = taken
                self._wheels_at, self._wheels_t = (base if base else (None, None))
                self._integrate(now, catch_up=True)   # from when it was taken, to now

    def _state_locked(self) -> str:
        if self._est is None and self._placed and self._zones and self._est_frame == self._frame:
            return "unplaced"            # review: a dropped estimate refuses, never fails open
        if self._est is not None and self._est_frame == self._frame and self._zones:
            pose = self._pose_now or {}
            if not pose.get("usable") or pose.get("frame_id") is None:
                return "lost"
            if self._good_at is None or self.clock() - self._good_at > POSE_FRESH_S:
                return "stale"
            return "armed"
        if not self._stored and not self._zones:
            return "none"
        if self._zones or not self._seen_frame:
            return "no_pose"
        return "not_current"

    def _judge(self):
        """(state, x, y, heading, grow, zones) for a vet, the estimate carried
        forward first; x is None when nothing can be judged. Returns at once,
        with no I/O, when no stairs are loaded (every house without any)."""
        if not self._zones:
            with self._lock:
                return self._state_locked(), None, None, None, None, []
        wp = self._wheel_positions()
        with self._lock:
            self._integrate(wp)
            state = self._state_locked()
            if state == "unplaced":
                return state, None, None, None, None, list(self._zones)
            if state not in ("armed", "stale", "lost"):
                return state, None, None, None, None, []
            grow = (STAIRS_MARGIN_M if state == "armed"
                    else STALE_REACH_M + DRIFT_PER_M * self._travel_since_good)
            x, y, h = self._est
            return state, x, y, h, grow, list(self._zones)

    # ---- what robot/safety.py asks ----

    def clearance(self, direction: int, creep_margin_cm: float):
        """(cm, source) as every clearance in `robot/safety.py`: the travel
        to the line plus `creep_margin_cm`, 0.0 when already over it and
        moving deeper, or (None, why) when nothing binds."""
        state, x, y, h, grow, zones = self._judge()
        if state == "unplaced":
            return 0.0, "stairs near, and the robot has lost where it is"
        if x is None:
            return None, f"stairs_{state}"
        if any(z.get("damaged") for z in zones):
            return 0.0, "stairs file damaged: re-send the zones"
        best, which = None, None
        for z in zones:
            t = travel_to_line(x, y, h, direction, z, grow, self.footprint)
            if t is not None and (best is None or t < best):
                best, which = t, z
        if best is None:
            return None, "stairs_clear"
        tag = f"stairs zone {which['id']}" + ("" if state == "armed" else f", pose {state}")
        if best <= 0.0:
            return 0.0, tag
        return round(best * 100.0 + creep_margin_cm, 1), tag

    def pivot_blocked(self, turn_ccw_rad: float) -> Optional[str]:
        """Why a pivot of `turn_ccw_rad` (REP-103, CCW positive) must be
        refused, or None."""
        if turn_ccw_rad == 0:
            return None
        state, x, y, h, grow, zones = self._judge()
        if x is None:
            return None
        if any(z.get("damaged") for z in zones):
            return None                  # a turn moves no centre; translation is refused
        turn_deg = -math.degrees(turn_ccw_rad)
        for z in zones:
            after = turn_closes(x, y, h, turn_deg, z, grow, self.footprint)
            if after is not None:
                return (f"stairs_pivot: a corner would come within {after * 100:.1f}cm of "
                        f"stairs zone {z['id']} (line {grow * 100:.0f}cm"
                        + ("" if state == "armed" else f", pose {state}") + ")")
        return None

    def status(self) -> dict:
        """/health's and GET /world/nogo's `stairs` block (D4)."""
        wp = self._wheel_positions() if self._zones else None
        with self._lock:
            self._integrate(wp)
            state = self._state_locked()
            # 3.251: null when never placed, and when placed from a pose
            # older than the wheel history (`_good_at` is -inf: stale) --
            # /health's encoder refuses inf, and a 500 darkened the twin.
            age = None if self._good_at is None else self.clock() - self._good_at
            age = round(age, 2) if age is not None and math.isfinite(age) else None
            return {"state": state, "frame_id": self._frame,
                    "zones": len([z for z in self._zones if not z.get("damaged")]),
                    "damaged": any(z.get("damaged") for z in self._zones),
                    "stored_maps": len(self._stored), "pose_age_s": age,
                    "margin_m": STAIRS_MARGIN_M,
                    "reach_m": (round(STALE_REACH_M + DRIFT_PER_M * self._travel_since_good, 3)
                                if state in ("stale", "lost") else None)}
