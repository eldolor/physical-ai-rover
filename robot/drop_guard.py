# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/drop_guard.py -- 3.159: no fall at a stair.

The lidar scans at 12 cm and sees a stairwell as open space; the cone, the
swept corridor and 3.74's floor band look for things. This looks for
missing floor. The depth camera's `drop` block (a field of
`get_depth_grid()`, beside `floor`) says, per column, how far along it the
floor is seen continuously and what ended it: an `edge` (the floor drops
away, or no return where floor should be), a `thing` (a wall or an object:
the other sensors' business) or nothing within reach (`NO_TARGET`).

**Unseen is never clear, and never a distance** (M3, both ways). The
camera is blind under the bumper (MinZ, ~14 cm past it), nothing looks
astern, and a column drops out. So the rule is not judged on one frame but
on a **floor memory**: 5 cm cells in the body's own dead-reckoned frame
(wheel travel and odometry heading -- egocentric, rule 2), marked `floor`
along each column out to where it ends, `edge` at an edge, `thing` at a
thing. A move may go only as far as remembered floor reaches:
* forward and astern, along the swept corridor (`_corridor_room`'s width);
* a turn, only if the chassis' swept outline stays on remembered floor or
  is already off it (a turn that opens the gap is never refused, 3.19).

At start the robot's own disc (`SEED_RADIUS_CM`) is floor: it stands there,
on the dock. Cells are forgotten `FORGET_M` of travel after they were seen
(dead reckoning drifts with distance, not with time: a robot that waits a
minute must not lose the strip under its bumper). A backend with no `drop`
block reads `no_drop_sensor` and the guard is off: a real body without a
depth driver (3.222's `robot/oakd_depth.py` publishes one, unusable when
stale, so the guard stays on), or one whose driver was told
`ROBOT_DEPTH_DROP=off` for an attended test run (3.222 amendment 8).

**Evidence mode** (3.249, a block with `"mode": "evidence"`:
`ROBOT_DEPTH_DROP=evidence` on the car, `SIM_DROP=evidence` in the
simulator). The camera then reports only positive evidence of a drop: points
seen below the floor plane, placed where their rays crossed it. Floor is not
remembered and **unseen floor is no veto** (it stays unknown, M3). Each
evidence point is a *candidate*: it refuses a straight move through it while
seen (`drop_seen`, `CANDIDATE_FRAMES` frames), never a turn, never sticky. It
is *confirmed* -- a sticky `EDGE` with its lip, as above -- when evidence lands
within `CONFIRM_LINK_CM` of it from a robot position `CONFIRM_BASE_CM` from
where it was first seen: a lip stays put, a glossy floor's reflection moves
with the camera. A move then stops at a confirmed edge (`drop_edge`) or a live
candidate; a turn is judged on the confirmed lips as before. Astern, where
the camera never looks, a reverse may go only over floor the body has
stood on (its outline is marked floor every update, as in 3.159's mode):
`drop_unseen_astern` beyond it (review). A block with no usable zone (a
stale or dead camera, a covered lens), or a grid without the block once the
guard is on (the split simulator's stale bundle), refuses forward moves
(`drop_unusable`) until a usable frame comes (review: M3 -- a camera that cannot see is not evidence of
nothing).
"""

from __future__ import annotations

import math
import threading
import weakref
from typing import Optional, Tuple

from robot.interface import ZONE_NO_TARGET, ZONE_RANGE, ZONE_UNUSABLE

CELL_CM = 5.0
SEED_RADIUS_CM = 30.0
FORGET_M = 3.0
# How far past the leading edge the corridor is followed. Past the largest
# required clearance (48 cm at 0.6 m/s), so beyond it floor is clear.
RUN_CM = 60.0
STEP_CM = 2.5
LATERAL_STEP_CM = 3.0
# A turn is looked at in steps of this, out to the larger of one step and
# the angle it covers in PIVOT_HORIZON_S (two wheel-loop periods): a fast
# turn must not carry a corner past an edge between two looks.
PIVOT_STEP_DEG = 5.0
PIVOT_HORIZON_S = 0.1
# A turn is refused only when it shrinks the outline's gap to a remembered
# lip and ends under the guard's `pivot_gap_cm` (`pivot_gap_cm()`): how far a
# corner swings past the outline (the half-diagonal less the half-width; the
# Rover's 17.13 - 11.55 = 5.6 cm) plus how far apart the lip samples lie
# (LIP_SPACING_CM, amendment 3), up to the whole centimetre (the Rover's 8 cm;
# 3.316: the body's, no longer the Rover's number).
LIP_SPACING_CM = 2.4


def pivot_gap_cm(half_len_cm: float, half_wid_cm: float) -> float:
    """3.316: the pivot check's gap for an outline of these half-sizes --
    a corner's swing past it plus LIP_SPACING_CM, up to the whole
    centimetre (rounded to a micrometre first, so binary noise never pushes
    a whole centimetre up one). The Rover's: 8.0."""
    swing = math.hypot(half_len_cm, half_wid_cm) - min(half_len_cm, half_wid_cm)
    return float(math.ceil(round(swing + LIP_SPACING_CM, 4)))
# Two lip samples this close are one lip, and the floor ends on the line
# between them (amendment 4: at most one sample per cell, so they lie 2-7 cm
# apart, and a corner's nearest point on a lip is usually between two).
LIP_LINK_CM = 2 * CELL_CM
# 3.159.B2's mark: discs nav2 plans around, one per MARK_STEP_M of lip.
MARK_R_M = 0.30
MARK_STEP_M = 0.15
# A lip nearer the centre than this is not marked: its disc would cover the
# robot's own centre, and nav2 cannot plan from inside a keepout.
MARK_CLEAR_M = MARK_R_M + 0.05
MARK_TTL_S = 3600.0
MAX_MARKS = 64

FLOOR, EDGE, THING = 1, 2, 3
# 3.222 amendment 7: a column whose view of the floor starts up to this far
# past the block's MinZ ring (the stereo's blind wedge) has the gap filled
# as blind range when the ring is seen; one blind further out is unseen.
WEDGE_CM = 20.0
# Memory is pruned of cells seen more than FORGET_M of travel ago once it
# holds this many (10 m^2 of 5 cm cells), and again each time it doubles.
PRUNE_AT = 4000
# 3.249: evidence mode. A candidate refuses a straight move while seen in
# the last CANDIDATE_FRAMES camera frames (1 s at the OAK-D's 15 fps; a block
# carrying a `frame` number is folded once per frame and aged by it, one
# without -- the simulator's, read afresh on every call -- counts each
# update as a frame: review, an age in calls shrank as callers were added);
# it is confirmed (a sticky edge) by evidence within CONFIRM_LINK_CM of it
# from a robot position CONFIRM_BASE_CM from where it was first seen.
EVIDENCE = "evidence"
CANDIDATE_FRAMES = 15
CONFIRM_LINK_CM = 7.5
CONFIRM_BASE_CM = 15.0
MAX_CANDIDATES = 2000

_GUARDS: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()
_GUARDS_LOCK = threading.Lock()


def guard_for(robot, half_len_cm: float, half_wid_cm: float, side_margin_cm: float
              ) -> "DropGuard":
    """The one floor memory of `robot`, shared by every `SafetyController`
    over it (the wheel loop's, the verbs', the drills'). Two memories dead-
    reckoning apart would disagree about where remembered floor lies, and
    the one called least would place it worst."""
    with _GUARDS_LOCK:
        try:
            guard = _GUARDS.get(robot)
        except TypeError:                     # unhashable or no weakref: its own
            return DropGuard(half_len_cm, half_wid_cm, side_margin_cm)
        if guard is None:
            guard = DropGuard(half_len_cm, half_wid_cm, side_margin_cm)
            try:
                _GUARDS[robot] = guard
            except TypeError:
                pass
        return guard


class DropGuard:
    """The floor memory and the three questions asked of it. One per robot
    (`guard_for`), shared by its `SafetyController`s; the wheel loop and a
    verb read it from two threads, so every read and write holds `_lock`."""

    def __init__(self, half_len_cm: float, half_wid_cm: float, side_margin_cm: float):
        self.half_len = half_len_cm
        self.half_wid = half_wid_cm
        self.pivot_gap_cm = pivot_gap_cm(half_len_cm, half_wid_cm)    # 3.316
        self.side_margin = side_margin_cm
        # Taken off the room before an edge or unseen floor, so that the
        # bar a straight move keeps from a drop is never below the full
        # one: a creep (3.44's 3 cm) may nose up to a sock, not to a stair.
        self._lock = threading.Lock()
        self._cells: dict = {}          # (i, j) -> (state, path_m when seen)
        self._pose = None               # (x_cm, y_cm, theta_rad, path_m)
        self._wheels = None             # last (left_rad, right_rad)
        self._prune_at = PRUNE_AT
        self.lens_x = 0.0               # the block's origin_x_cm, as last read
        self.active = False
        self.probed = False             # a grid has been asked for once
        self.ring_seen = False          # the last frame saw floor at MinZ
        self.folds = 0                  # updates that advanced the pose
        # 3.249: the block's mode ("" for 3.159's), and evidence mode's
        # candidates: cell -> [(x, y) where seen, (x, y) robot then, last fold].
        self.mode = ""
        self._cands: dict = {}
        self.confirmed = 0              # candidates made edges (evidence mode)
        self._frame = 0                 # evidence mode: the frame count candidates age by
        self._frame_id = None           # the last folded block's own `frame`, if it has one
        self._pruned_at = 0             # the frame candidates were last pruned at
        self.blind = False              # the last evidence block had no usable zone, or a grid came without one

    # -- the body's own frame -------------------------------------------------

    def _advance(self, robot) -> Optional[tuple]:
        """Dead-reckon from the wheels since the last call: the distance
        from both wheels' travel, the heading from odometry."""
        try:
            w = robot.get_wheel_state()
            odo = robot.get_odometry()
        except Exception:  # noqa: BLE001 -- no motion to integrate
            return self._pose
        if not (w.get("usable") and odo.get("usable")):
            return self._pose
        l, r = w["left"]["position_rad"], w["right"]["position_rad"]
        theta = math.radians(-float(odo["heading_deg"]))     # cw+ compass -> ccw+
        if self._pose is None:
            self._pose = (0.0, 0.0, theta, 0.0)
            self._wheels = (l, r)
            self._seed()
            return self._pose
        dl, dr = l - self._wheels[0], r - self._wheels[1]
        self._wheels = (l, r)
        ds = (dl + dr) / 2.0 * w["wheel_radius_m"] * 100.0
        x, y, th0, path = self._pose
        mid = th0 + _wrap(theta - th0) / 2.0
        self._pose = (x + ds * math.cos(mid), y + ds * math.sin(mid), theta,
                      path + abs(ds) / 100.0)
        return self._pose

    def _seed(self) -> None:
        x, y, _, path = self._pose
        n = int(SEED_RADIUS_CM // CELL_CM) + 1
        ci, cj = _cell(x, y)
        for i in range(ci - n, ci + n + 1):
            for j in range(cj - n, cj + n + 1):
                if math.hypot((i - ci) * CELL_CM, (j - cj) * CELL_CM) <= SEED_RADIUS_CM:
                    self._cells[(i, j)] = (FLOOR, path)

    def _to_world(self, along: float, lateral: float) -> Tuple[float, float]:
        """Body (along ahead, lateral to the LEFT) -> the memory's frame."""
        x, y, th, _ = self._pose
        c, s = math.cos(th), math.sin(th)
        return x + along * c - lateral * s, y + along * s + lateral * c

    def _state(self, along: float, lateral: float) -> Optional[int]:
        got = self._cells.get(_cell(*self._to_world(along, lateral)))
        return got[0] if got else None

    # -- what the camera saw --------------------------------------------------

    def update(self, robot, grid: Optional[dict]) -> str:
        """Fold this frame's `drop` block into memory. Returns a reason when
        there is no usable block (`no_drop_sensor`), else ''."""
        block = (grid or {}).get("drop") if isinstance(grid, dict) else None
        with self._lock:
            if not isinstance(block, dict) or not block.get("zones"):
                if not self.active:
                    return "no_drop_sensor"
                block = None              # a frame without one: memory only
            self.active = True
            if block is not None:
                self.mode = EVIDENCE if block.get("mode") == EVIDENCE else ""
            if self._advance(robot) is None:
                return "drop_unusable"
            self.folds += 1
            path = self._pose[3]
            if self.mode == EVIDENCE:
                # 3.249: no floor the camera sees is remembered, only what the
                # body stands on (the astern rule) and the evidence.
                # Sampled every half cell (review: at 5 cm a diagonal left
                # cells inside the outline unmarked; a cell clipped only by a
                # sliver at the edge may still go unmarked: fail-safe, astern).
                pad = CELL_CM / 2.0
                for along in _steps(-self.half_len, self.half_len, pad):
                    for lat in _steps(-self.half_wid, self.half_wid, pad):
                        self._mark(along, lat, FLOOR, path)
                if block is None and isinstance(grid, dict):
                    # A grid without the block (the split simulator's stale
                    # bundle): the camera is not seeing (review).
                    self.blind = True
                if block is not None:
                    # Whether this block sees at all, on every block (third
                    # review: a repeated frame after a missing block stayed blind).
                    self.blind = not any(isinstance(z, dict) and z.get("status") != ZONE_UNUSABLE
                                         for z in block["zones"])
                    fid = _frame_no(block.get("frame"))
                    seen = any(isinstance(z, dict) and z.get("status") != ZONE_UNUSABLE
                               for z in block["zones"])
                    # A block is a new frame when its number changed (going
                    # back is a restarted counter: folded, aged one); a
                    # frameless block is folded when it sees anything, and a
                    # frameless unusable one (a stale camera) ages nothing
                    # (fourth and fifth reviews). The last number is kept
                    # across frameless blocks.
                    fresh = seen if fid is None else fid != self._frame_id
                    if fresh:
                        step = 1
                        if fid is not None and self._frame_id is not None and fid > self._frame_id:
                            step = min(fid - self._frame_id, CANDIDATE_FRAMES + 1)
                        if fid is not None:
                            self._frame_id = fid
                        self._frame += step
                        self._fold_evidence(block, path)
                self._forget(path)
                return ""
            # The body stands on what is under it.
            for along in _steps(-self.half_len, self.half_len, CELL_CM):
                for lat in _steps(-self.half_wid, self.half_wid, CELL_CM):
                    self._mark(along, lat, FLOOR, path)
            if block is not None:
                self._fold(block, path)
            self._forget(path)
            return ""

    def _fold(self, block: dict, path: float) -> None:
        try:
            fov = float(block["fov_deg"])
            cols = len(block["zones"])
            origin = float(block.get("origin_x_cm") or 0.0)
            pan = float(block.get("pan_deg") or 0.0)
            near = float(block["near_cm"])
            far = float(block["far_cm"])
        except (TypeError, ValueError, KeyError):
            return                                   # unreadable: memory only (M3)
        if not (cols and fov > 0 and math.isfinite(origin) and math.isfinite(pan)):
            return
        self.lens_x = origin
        reach = self.half_wid + self.side_margin
        ring_seen = True          # every corridor column sees floor from its MinZ ring
        ends = []                 # (point, kind) per column, None where it said nothing
        wedge = {}                # column -> its blind range's end, past the ring (3.222 a7)
        floors, forget = [], []   # (bearing, from, to) per column
        for k, zone in enumerate(block["zones"]):
            centre = -fov / 2.0 + fov * (k + 0.5) / cols        # cw+ like the band
            b = math.radians(centre + pan)
            # 3.222 amendment 7: a zone may say where its own view of the
            # floor starts and ends (the stereo's blind wedge, a column's
            # own reach); `near_cm` None: it has no floor to see.
            col_near, col_far = near, far
            if isinstance(zone, dict) and "near_cm" in zone:
                seen_from = _cm(zone.get("near_cm"))
                col_near = math.inf if seen_from is None else max(near, seen_from)
                col_far = _cm(zone.get("far_cm"))
                col_far = far if col_far is None else col_far
            # Where its ray leaves the corridor; a column is judged on the
            # ring when its view starts inside it (as `near` always was).
            sin_b = abs(math.sin(b))
            exit_cm = reach / sin_b if sin_b > 1e-9 else math.inf
            in_corridor = col_near <= exit_cm
            end, kind = None, None
            status = zone.get("status") if isinstance(zone, dict) else None
            if not math.isfinite(col_near):
                status = None                            # no floor to see: says nothing
            if status == ZONE_NO_TARGET:
                end = col_far
                unseen_to = _cm(zone.get("unseen_to_cm"))
                if unseen_to is not None and unseen_to > end:
                    forget.append((b, end + CELL_CM / 2.0, unseen_to))
            elif status == ZONE_RANGE:
                try:
                    end = float(zone["distance_cm"])
                except (TypeError, ValueError, KeyError):
                    end = None
                if end is not None and not math.isfinite(end):
                    end = None
                kind = EDGE if zone.get("kind") == "edge" else THING
            # Unusable, or unreadable: says nothing (M3).
            # Floor seen past its own near: a cell of it before an edge or
            # unseen floor (a zone's own far may now stop short), any before
            # a thing.
            sees_floor = end is not None and end >= col_near + (0.0 if kind == THING else CELL_CM)
            if in_corridor and not sees_floor:
                ring_seen = False
            # The part of its ray inside the corridor it cannot see, past the
            # ring: blind range if short and the column saw floor where its
            # view starts (review: else something may stand in it); unseen
            # floor if long (M3), so a block that sees nothing never passes.
            blind_to = min(col_near, exit_cm)
            if blind_to > near + 1e-6:
                if blind_to - near > WEDGE_CM:
                    ring_seen = False
                elif sees_floor:
                    wedge[k] = blind_to
            if end is None:
                ends.append(None)
                continue
            # Floor from the column's nearest reach to just short of the end.
            floors.append((b, col_near, end - CELL_CM / 2.0))
            ends.append(((origin + end * math.cos(b), -end * math.sin(b)), kind)
                        if kind is not None else None)
        # Floor remembered across a run this frame saw unreturned is forgotten
        # (an edge or a thing kept), before this frame's floor is marked:
        # past a lip that returns nothing, floor once misread is not kept.
        for b, lo, hi in forget:
            d = lo
            while d <= hi:
                key = _cell(*self._to_world(origin + d * math.cos(b), -d * math.sin(b)))
                got = self._cells.get(key)
                if got is not None and got[0] == FLOOR:
                    del self._cells[key]
                d += STEP_CM
        for b, lo, hi in floors:
            d = lo
            while d < hi:
                self._mark(origin + d * math.cos(b), -d * math.sin(b), FLOOR, path)
                d += STEP_CM
        self.ring_seen = ring_seen
        if ring_seen:
            # The band from the bumper to the MinZ ring, across the
            # corridor, is blind to the camera. An edge (straight, on this
            # scale) cannot cross it without crossing the ring inside the
            # corridor, which every corridor column just saw as floor -- so
            # the band is floor. Without this a turn in a tight place leaves
            # it unseen for good and the robot never drives on (3.159.B
            # amendment 2). An edge already remembered stays. Half a cell
            # wider all round: the corridor search samples on its own
            # lattice, and a cell it clips at a corner must be here.
            # 3.222 amendment 7: the stereo's blind wedge is blind range too.
            # A column whose view starts past the MinZ ring (by at most
            # `WEDGE_CM`) has the band between them filled, inside the
            # corridor: the ring there is its own near, which it saw as floor
            # if it is a corridor column, and the corridor's side otherwise,
            # as the rectangle's sides always were.
            pad = CELL_CM / 2.0
            top = origin + near + (WEDGE_CM if wedge else 0.0)
            for along in _steps(self.half_len - pad, top + pad, pad):
                for lat in _steps(-reach - pad, reach + pad, pad):
                    if along <= origin + near + pad or self._in_wedge(
                            along - origin, lat, wedge, fov, cols, pan, pad):
                        self._mark(along, lat, FLOOR, path)
        # The ends last, so no column's floor paints over another's end.
        prev = None
        for end in ends:
            if end is None:
                prev = None
                continue
            at, kind = end
            self._mark(*at, kind, path, lip=kind == EDGE)
            # A wall is a line, not the dots its columns end on: join two
            # neighbours' ends, so a sightline cannot slip between them.
            if kind == THING and prev is not None and math.dist(prev, at) <= 2 * CELL_CM:
                for f in _steps(0.0, 1.0, 0.25):
                    self._mark(prev[0] + (at[0] - prev[0]) * f, prev[1] + (at[1] - prev[1]) * f,
                               THING, path)
            prev = at if kind == THING else None

    def _fold_evidence(self, block: dict, path: float) -> None:
        """3.249: each `below` edge zone a candidate where its ray crossed the
        floor; one seen again from far enough away is an edge."""
        try:
            fov = float(block["fov_deg"])
            cols = len(block["zones"])
            origin = float(block.get("origin_x_cm") or 0.0)
            pan = float(block.get("pan_deg") or 0.0)
        except (TypeError, ValueError, KeyError):
            return                                   # unreadable: says nothing (M3)
        if not (cols and fov > 0 and math.isfinite(origin) and math.isfinite(pan)):
            return
        self.lens_x = origin
        here = self._pose[:2]
        for k, zone in enumerate(block["zones"]):
            if not (isinstance(zone, dict) and zone.get("status") == ZONE_RANGE
                    and zone.get("kind") == "edge" and zone.get("below") is True):
                continue                             # no evidence: says nothing
            d = _cm(zone.get("distance_cm"))
            if d is None or d <= 0:
                continue
            b = math.radians(-fov / 2.0 + fov * (k + 0.5) / cols + pan)
            along, lat = origin + d * math.cos(b), -d * math.sin(b)
            at = self._to_world(along, lat)
            if self._confirms(at, here):
                self._mark(along, lat, EDGE, path, lip=True)
                self.confirmed += 1
        # Candidates not seen for CANDIDATE_FRAMES frames go; a cap keeps a
        # noisy camera from growing the dict without bound.
        if len(self._cands) > MAX_CANDIDATES or self._frame - self._pruned_at >= CANDIDATE_FRAMES:
            self._pruned_at = self._frame
            self._cands = {c: v for c, v in self._cands.items()
                           if self._frame - v[2] <= CANDIDATE_FRAMES}
            if len(self._cands) > MAX_CANDIDATES:
                keep = sorted(self._cands.items(), key=lambda kv: kv[1][2])[-MAX_CANDIDATES:]
                self._cands = dict(keep)

    def _confirms(self, at, here) -> bool:
        """Record evidence at `at` (memory frame) seen from `here`; True when
        it confirms a candidate first seen CONFIRM_BASE_CM or more away."""
        ci, cj = _cell(*at)
        n = int(math.ceil(CONFIRM_LINK_CM / CELL_CM))
        near = None
        for i in range(ci - n, ci + n + 1):
            for j in range(cj - n, cj + n + 1):
                got = self._cands.get((i, j))
                if got is None or self._frame - got[2] > CANDIDATE_FRAMES:
                    continue
                if math.dist(got[0], at) > CONFIRM_LINK_CM:
                    continue
                if math.dist(got[1], here) >= CONFIRM_BASE_CM:
                    # Kept: the lip's next samples nearby confirm too, so
                    # the turn check has the whole lip, not one per cell.
                    got[2] = self._frame
                    return True
                near = near or (i, j)
        key = (ci, cj)
        if near is not None:
            self._cands[near][2] = self._frame            # seen again, same place
        if key not in self._cands or self._frame - self._cands[key][2] > CANDIDATE_FRAMES:
            self._cands[key] = [at, here, self._frame]
        else:
            self._cands[key][2] = self._frame
        return False

    def _candidate(self, along: float, lateral: float) -> bool:
        got = self._cands.get(_cell(*self._to_world(along, lateral)))
        return got is not None and self._frame - got[2] <= CANDIDATE_FRAMES

    @staticmethod
    def _in_wedge(ahead, lat, wedge, fov, cols, pan, pad) -> bool:
        """Whether a point (cm ahead of the lens, lateral LEFT) lies short of
        the near of a wedge column at its bearing (amendment 7)."""
        if not wedge or ahead <= 0:
            return False
        bearing = math.degrees(math.atan2(-lat, ahead)) - pan       # cw+
        k = math.floor((bearing + fov / 2.0) / fov * cols)
        col_near = wedge.get(k)
        return col_near is not None and math.hypot(ahead, lat) < col_near + pad

    def _mark(self, along, lateral, state, path, lip=False) -> None:
        """`lip`: an edge's own ray end, kept with its cell (where in the
        cell the floor ended) for the turn check's gap and the mark."""
        at = self._to_world(along, lateral)
        key = _cell(*at)
        old = self._cells.get(key)
        # An edge is sticky: nothing but an edge rewrites one (a noisy range
        # past a lip must not paint floor over a stairwell, nor a wall's end
        # or its join a thing that would hide the lip from `clearance`).
        if old is not None and old[0] == EDGE and state != EDGE:
            return
        self._cells[key] = (state, path, at) if lip else (state, path)

    def _forget(self, path: float) -> None:
        if len(self._cells) < self._prune_at:
            return
        self._cells = {k: v for k, v in self._cells.items() if path - v[1] <= FORGET_M}
        self._prune_at = max(PRUNE_AT, 2 * len(self._cells))

    # -- the questions ---------------------------------------------------------

    def clearance(self, direction: int, margin_cm: float = 0.0
                  ) -> Tuple[Optional[float], str]:
        """Room along the swept corridor before floor that is not
        remembered (`drop_unseen`) or an edge (`drop_edge`), less
        `margin_cm` (the caller's: the memory is shared); None when the
        corridor is remembered floor out to `RUN_CM` (or a thing ends it:
        the cone's and the corridor's). On, with no pose to read memory
        from (no usable wheels or odometry yet): 0, `drop_unusable` (M3)."""
        margin = margin_cm
        with self._lock:
            if not self.active:
                return None, "no_drop_sensor"
            if self._pose is None:
                return 0.0, "drop_unusable"
            if self.mode == EVIDENCE:
                return self._evidence_clearance(direction, margin)
            reach = self.half_wid + self.side_margin
            lats = list(_steps(-reach, reach, LATERAL_STEP_CM))
            ended = [False] * len(lats)
            # Lines from the centre outward, so a thing met on one excuses
            # unseen floor on every line beyond it on that side too: behind
            # a wall is floor the camera cannot see and the body cannot
            # reach (the cone, the corridor and the floor band stop it at
            # the wall). A thing never hides a remembered edge: an edge on
            # any line is the answer, however many things lie before it
            # (a remembered thing may have walked away).
            order = sorted(range(len(lats)), key=lambda n: abs(lats[n]))
            for room in _steps(0.0, RUN_CM, STEP_CM):
                along = direction * (self.half_len + room)
                for n in order:
                    lat = lats[n]
                    st = self._state(along, lat)
                    if st == EDGE:
                        return self._room(room, margin), "drop_edge"
                    if ended[n]:
                        continue
                    if st == THING:
                        for m, other in enumerate(lats):
                            if abs(other) >= abs(lat) and (other * lat > 0 or lat == 0):
                                ended[m] = True
                    elif st is None:
                        if direction > 0 and self._shadowed(along, lat):
                            ended[n] = True          # behind a thing: as the thing
                            continue
                        return self._room(room, margin), ("drop_unseen" if direction > 0
                                                          else "drop_unseen_astern")
            return None, "drop_floor_seen"

    def _evidence_clearance(self, direction: int, margin: float) -> Tuple[Optional[float], str]:
        """3.249: room along the swept corridor before a confirmed edge
        (`drop_edge`) or a live candidate (`drop_seen`); floor never seen
        is passed (it is unknown, never a veto by itself)."""
        if direction > 0 and self.blind:
            return 0.0, "drop_unusable"
        reach = self.half_wid + self.side_margin
        lats = sorted(_steps(-reach, reach, LATERAL_STEP_CM), key=abs)
        for room in _steps(0.0, RUN_CM, STEP_CM):
            along = direction * (self.half_len + room)
            for lat in lats:
                st = self._state(along, lat)
                if st == EDGE:
                    return self._room(room, margin), "drop_edge"
                if self._candidate(along, lat):
                    return self._room(room, margin), "drop_seen"
                if direction < 0 and st is None and abs(lat) <= self.half_wid:
                    # Astern the camera never looks: only floor the body
                    # has stood on, across its own width (review; 3.159's
                    # astern rule; the side margin is the lidar's business).
                    return self._room(room, margin), "drop_unseen_astern"
        return None, "drop_evidence_clear"

    def _shadowed(self, along: float, lat: float) -> bool:
        """Whether the sightline from the lens to this point crosses a
        remembered thing: floor the camera cannot see behind a wall."""
        x0 = self.lens_x
        n = max(1, int(math.hypot(along - x0, lat) / STEP_CM))
        for k in range(1, n):
            f = k / n
            if self._state(x0 + (along - x0) * f, lat * f) == THING:
                return True
        return False

    @staticmethod
    def _room(room: float, margin: float) -> float:
        return round(max(0.0, room - margin), 1)

    def pivot_blocked(self, omega_rad_s: float) -> Optional[str]:
        """A turn that would shrink the outline's gap to a remembered lip
        and end under `pivot_gap_cm` (amendment 3: measured on the lip
        samples' line (amendment 4), not the 5 cm cells, which refused turns
        that opened the gap, B's D4). A turn that opens the gap, or keeps it at
        `pivot_gap_cm` (the Rover's 8 cm) or more, is never refused. Unseen floor does not refuse a turn
        (amendment 2): a corner swings at most the half-diagonal less the
        smaller half-size past the outline (the Rover's 5.6 cm), so
        the worst it can do is overhang, never fall -- and the turn sweep
        judges that on truth (D2)."""
        if omega_rad_s == 0:
            return None
        with self._lock:
            if not self.active:
                return None
            if self._pose is None:
                return "drop_unusable"
            reach = max(PIVOT_STEP_DEG, math.degrees(abs(omega_rad_s)) * PIVOT_HORIZON_S)
            looks = int(math.ceil(reach / PIVOT_STEP_DEG - 1e-9))
            lips = self._lips_near(math.hypot(self.half_len, self.half_wid) + self.pivot_gap_cm)
            if not lips:
                return None
            # Lip by lip: a lip the turn opens, or one already inside the
            # outline, must not excuse another the turn closes; along one
            # lip a corner sliding by keeps its gap, and a part of it may
            # close only as far as its nearest part already is. A chord
            # across a bend that clips the outline, its samples outside it,
            # is not a gap of 0 that nothing can close on: that lip is
            # judged on its samples alone, which cannot cross.
            lines = [line if self._line_gap(line, 1.0, 0.0) > 0 else _samples_of(line)
                     for line in _lines(lips)]
            now = [self._line_gap(line, 1.0, 0.0) for line in lines]
            for k in range(1, looks + 1):
                # The body turned by `step` is the lips turned by -step.
                step = math.radians(math.copysign(reach * k / looks, omega_rad_s))
                c, s = math.cos(step), math.sin(step)
                for line, g0 in zip(lines, now):
                    after = self._line_gap(line, c, s)
                    if after < self.pivot_gap_cm and after < g0 - 1e-6:
                        return "drop_pivot_edge"
            return None

    def _line_gap(self, line: list, c: float, s: float) -> float:
        """The outline's distance from a lip's segments (`_lines`), the lip
        turned by the rotation (c, s) about the centre."""
        return min(self._segment_gap(a0 * c + l0 * s, -a0 * s + l0 * c,
                                     a1 * c + l1 * s, -a1 * s + l1 * c)
                   for a0, l0, a1, l1 in line)

    def _segment_gap(self, a0, l0, a1, l1) -> float:
        """A body-frame segment's distance from the chassis outline: 0 if it
        crosses it, else at a segment's end or an outline corner."""
        if _crosses_box(a0, l0, a1, l1, self.half_len, self.half_wid):
            return 0.0
        corners = [(sa * self.half_len, sl * self.half_wid) for sa in (-1, 1) for sl in (-1, 1)]
        return min(self._gap(a0, l0), self._gap(a1, l1),
                   *(_to_segment(ca, cl, a0, l0, a1, l1) for ca, cl in corners))

    def _gap(self, along: float, lat: float) -> float:
        """A body-frame point's distance from the chassis outline (0 on or
        inside it)."""
        return math.hypot(max(abs(along) - self.half_len, 0.0),
                          max(abs(lat) - self.half_wid, 0.0))

    def _lips_near(self, radius_cm: float) -> list:
        """The remembered lip samples within `radius_cm` of the centre, in
        the body frame, (along, lateral) (an edge cell with none: its centre)."""
        x, y, th, _ = self._pose
        c, s = math.cos(th), math.sin(th)
        n = int(radius_cm // CELL_CM) + 1
        ci, cj = _cell(x, y)
        out = []
        for i in range(ci - n, ci + n + 1):
            for j in range(cj - n, cj + n + 1):
                got = self._cells.get((i, j))
                if not got or got[0] != EDGE:
                    continue
                px, py = got[2] if len(got) > 2 else ((i + 0.5) * CELL_CM, (j + 0.5) * CELL_CM)
                dx, dy = px - x, py - y
                if math.hypot(dx, dy) <= radius_cm:
                    out.append((dx * c + dy * s, -dx * s + dy * c))
        return out

    def lips(self, radius_cm: float = RUN_CM + 40.0) -> list:
        """The remembered lip samples near the robot, body frame (along
        ahead, lateral left, cm): what the mark is made of."""
        with self._lock:
            if not self.active or self._pose is None:
                return []
            return self._lips_near(radius_cm)


def _linked(points: list, link: float) -> tuple:
    """Each point's neighbours within `link`, by index."""
    near = [[] for _ in points]
    for i, p in enumerate(points):
        for j in range(i + 1, len(points)):
            if math.dist(p, points[j]) <= link:
                near[i].append(j)
                near[j].append(i)
    return near


def _lines(lips: list) -> list:
    """Lip samples (along, lateral) as lips: one list of segments
    (a0, l0, a1, l1) per set of samples chained within `LIP_LINK_CM`; a
    sample with no neighbour is a segment of no length."""
    near = _linked(lips, LIP_LINK_CM)
    seen, out = set(), []
    for start in range(len(lips)):
        if start in seen:
            continue
        seen.add(start)
        stack, line = [start], []
        while stack:
            i = stack.pop()
            if not near[i]:
                line.append(lips[i] + lips[i])
            for j in near[i]:
                if j not in seen:
                    seen.add(j)
                    stack.append(j)
                if i < j:
                    line.append(lips[i] + lips[j])
        out.append(line)
    return out


def _samples_of(line: list) -> list:
    """A lip's segments as its samples alone, each a segment of no length."""
    return [q for a0, l0, a1, l1 in line for q in ((a0, l0, a0, l0), (a1, l1, a1, l1))]


def _crosses_box(a0, l0, a1, l1, half_a, half_l) -> bool:
    """Whether a segment enters the box of these half-sizes about the origin."""
    lo, hi = 0.0, 1.0
    for p, d, h in ((a0, a1 - a0, half_a), (l0, l1 - l0, half_l)):
        if d == 0.0:
            if abs(p) > h:
                return False
            continue
        t0, t1 = sorted(((-h - p) / d, (h - p) / d))
        lo, hi = max(lo, t0), min(hi, t1)
        if lo > hi:
            return False
    return True


def _to_segment(x, y, a0, l0, a1, l1) -> float:
    """A point's distance to a segment."""
    da, dl = a1 - a0, l1 - l0
    length2 = da * da + dl * dl
    t = 0.0 if length2 == 0.0 else max(0.0, min(1.0, ((x - a0) * da + (y - l0) * dl) / length2))
    return math.hypot(x - (a0 + t * da), y - (l0 + t * dl))


def to_house(x_m: float, y_m: float, heading_deg: float, along_cm: float, lat_cm: float) -> tuple:
    """A body-frame point (along ahead, lateral left, cm) at a house pose
    (x east, y south, compass heading: 0 = -y, 90 = +x) -> house metres."""
    h = math.radians(heading_deg)
    a, l = along_cm / 100.0, lat_cm / 100.0
    return x_m + a * math.sin(h) - l * math.cos(h), y_m - a * math.cos(h) - l * math.sin(h)


class DropMarks:
    """3.159.B2: the drop discs nav2 must plan around, in the house frame.
    Held back (3.159.B3 missed its bar too): the robot server does not send them
    (`evaluations/drop-3159/mark-held.patch` is the wiring); the sweep
    harness's `missions-marked` uses this book.
    One per `MARK_STEP_M` grid square of lip (at its first lip point), at
    most `MAX_MARKS` (the oldest dropped), living `MARK_TTL_S` and resent
    with every keepout post. A new SLAM session (`session`) empties the book: its discs were
    placed on another map. Not thread safe: the caller holds its lock."""

    def __init__(self, r_m: float = MARK_R_M, step_m: float = MARK_STEP_M,
                 ttl_s: float = MARK_TTL_S, max_marks: int = MAX_MARKS):
        self.r_m, self.step_m, self.ttl_s, self.max_marks = r_m, step_m, ttl_s, max_marks
        self.marks = {}                  # key -> (x_m, y_m, until)
        self.session = None

    def add(self, now: float, points: list, session=None, at=None) -> int:
        """House-frame lip points; returns how many discs are new. `at`: the
        robot's centre (x, y). A lip nearer it than `MARK_CLEAR_M` (the one
        a turn was just refused at) is marked by a disc moved out along the
        line from the centre, so it still covers the lip but not the robot."""
        if session != self.session:
            self.marks, self.session = {}, session
        self.marks = {k: v for k, v in self.marks.items() if v[2] > now}
        new = 0
        out_to = MARK_CLEAR_M
        for x, y in points:
            if at is not None:
                d = math.hypot(x - at[0], y - at[1])
                if 0 < d < out_to:
                    x, y = at[0] + (x - at[0]) * out_to / d, at[1] + (y - at[1]) * out_to / d
            # One disc per grid square of lip, centred where its first lip
            # point fell (a grid centre could round back toward the robot).
            key = (round(x / self.step_m), round(y / self.step_m))
            if key in self.marks:
                continue
            self.marks[key] = (x, y, now + self.ttl_s)
            new += 1
        if len(self.marks) > self.max_marks:
            keep = sorted(self.marks.items(), key=lambda kv: kv[1][2])[-self.max_marks:]
            self.marks = dict(keep)
        return new

    def on_marked(self, points: list) -> list:
        """Those of these house-frame lip points on a lip a disc already
        covers: chained within `LIP_LINK_CM` to one inside a disc
        (amendment 4: the next piece of a marked lip is the same lip)."""
        near = _linked(points, LIP_LINK_CM / 100.0)
        stack = [i for i, p in enumerate(points)
                 if any(math.hypot(p[0] - x, p[1] - y) <= self.r_m
                        for x, y, _ in self.marks.values())]
        seen = set(stack)
        while stack:
            for j in near[stack.pop()]:
                if j not in seen:
                    seen.add(j)
                    stack.append(j)
        return [points[i] for i in sorted(seen)]

    def spots(self, now: float, at=None) -> list:
        """The live discs as the bridge takes them (`set_keepout`), less any
        that covers `at` (the robot's centre now, if known): nav2 cannot
        plan from inside a keepout."""
        return [{"x_m": round(x, 3), "y_m": round(y, 3), "r_m": self.r_m,
                 "ttl_s": max(round(until - now, 1), 0.1)}
                for x, y, until in self.marks.values()
                if until > now and (at is None or math.hypot(x - at[0], y - at[1]) > self.r_m)]


def _outline(half_len, half_wid, step=3.0):
    for a in _steps(-half_len, half_len, step):
        yield a, half_wid
        yield a, -half_wid
    for l in _steps(-half_wid, half_wid, step):
        yield half_len, l
        yield -half_len, l


def _frame_no(value) -> Optional[int]:
    """A block's `frame` as an int (an int-valued float or numpy integer
    too), else None: frameless (fifth review: a non-int id was never folded)."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return int(f) if math.isfinite(f) and f == int(f) else None


def _cm(value) -> Optional[float]:
    """A zone's distance field as a finite float, else None."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _steps(lo, hi, step):
    n = max(1, int(math.ceil((hi - lo) / step)))
    for k in range(n + 1):
        yield lo + (hi - lo) * k / n


def _cell(x, y):
    return (math.floor(x / CELL_CM), math.floor(y / CELL_CM))


def _wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi
