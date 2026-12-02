# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
brain/hazards.py -- things on the floor under the lidar, in the house frame,
for a while (3.231.C1, 3.237).

Two sources, both off by default:

* **the camera** (3.231.C1, 3.237 arm 3): detections whose label is a hazard
  class, placed by their bearing (the camera's pan included) and range. The
  simulator's range is its own; on the Rover it is the floor-contact range or
  the OAK-D's depth (3.74 C), which 3.231.C2 brings.
* **the depth camera's floor band** (3.237 arm 2): each zone with a range
  whose point the lidar sees PAST -- along the bearing from the lidar to the
  point, the scan's range is longer than the point's by more than the
  tolerance -- so something under the lidar's plane. A lidar return at or
  short of the point (a wall, a tall thing, or something in front) explains
  it. A zone `unusable` or `no_target` marks nothing (M3).

* **the depth camera's drop evidence** (3.249, `explore_drops`): each zone of
  a `drop` block in evidence mode (`"mode": "evidence"`, zones `below: true`)
  is a place the floor is missing, put in the house frame by the pose and
  confirmed from a second spot (`DropConfirm`: a lip stays put, a glossy
  floor's reflection moves with the camera). It lives `DROP_TTL_S`.

What is found **steers and never vetoes** (3.74, rule 4): explore takes each
hazard as a small no-go zone beside a person's (`ExploreAgent.hazards`), so
its goal choice and reach treat it as a wall, and a frontier behind a pile is
unreachable rather than open. The veto stays `robot/safety.py`'s. Hazards
expire after `ttl_s` (socks move); one seen again is refreshed.
"""

import math
from typing import Iterable, Optional


# The sim's low labels (`sim/maps/complex_house.py` HAZARDS_FT and
# `sim/maps/__init__.py` SCATTER_LABELS): 3.74 C's five classes and the
# scatter's three more. The Rover's list is 3.231.B's to decide.
HAZARD_CLASSES = ("cable", "sock", "shoe", "toy", "pet bowl", "slippers", "towel", "toy car")
TTL_S = 300.0              # a hazard not seen again for this long is dropped
HALF_M = 0.15              # a hazard's zone: a square this far each way (one sim cell)
# A point inside a live hazard's zone refreshes it; any other point is a new
# hazard (3.237 (a): refreshing within 0.25 m of zones 0.15 m each way dropped
# points no zone covered). MERGE_M is only how near a second look must land.
MERGE_M = 0.25
CAP = 64                   # live hazards at most; the oldest goes first
# A floor-band point is marked only when a second tick's reading lands within
# MERGE_M of it within CONFIRM_S: one reading off a pose, a scan and a grid
# read at different instants can put a door jamb "under" the lidar while the
# robot turns (bug pass). The camera's detections need no second look.
CONFIRM_S = 3.0
# A band point is low only if the lidar's range along its bearing passes it
# by more than this: 5 cm, plus 5 % of the range (stereo depth's error grows
# with range; the review's grazing wall read a point 15 cm from any beam).
EXPLAIN_BASE_M, EXPLAIN_PER_M = 0.05, 0.05
NAV_RESEND_S = 30.0        # the live set is posted again this often, changed or not
# 3.230.D: a HELD mark (label HELD_LABEL: 3.230.C's traction verdict, or a
# climb that failed) is posted with the reach of a TURNING chassis -- its
# half-size plus the chassis' circumscribed radius -- since 3.230.C's returns
# were turns beside a mark whose 0.27 m disc keeps only a half-width off. It
# carries its half-size as a core (`robot/wedge_watch.py` `drawn_r`): over the
# robot it is drawn smaller, not left out.
HELD_LABEL = "held"
HELD_CORE_M = HALF_M


# The robot server refuses a whole post holding a disc wider than this
# (robot/wedge_watch.py HAZARD_MAX_R_M, restated; pinned by a test).
HELD_MAX_R_M = 0.5


def held_keepout_r_m(footprint) -> float:
    """The held disc's radius for a body's `footprint` (Y8: from `GET
    /body`): HALF_M plus the chassis' circumscribed radius (0.321 m on the
    Rover's 0.253 x 0.231 m), never past HELD_MAX_R_M (review: a larger body
    would have the server refuse every hazard with it)."""
    return min(round(HALF_M + math.hypot(footprint.length_m / 2.0, footprint.width_m / 2.0), 3),
               HELD_MAX_R_M)

# The robot server's clearance over the robot (robot/wedge_watch.py
# INSIDE_CLEAR_M, restated: the brain process never loads that module; pinned
# equal by tests/test_keepout_3230d.py).
HELD_INSIDE_CLEAR_M = 0.08
# 3.244 (review): the robot server refuses a whole post holding a spot that
# lives longer than this (robot/wedge_watch.py HAZARD_MAX_TTL_S; the two are
# pinned equal by a test). A longer-lived hazard (a confirmed stairs strip)
# is posted at this and kept alive by the resend.
NAV_MAX_TTL_S = 600.0
SCAN_HINT_M = 2.0          # explore asks for a scan this far: the band reaches 1.5 m
# 3.252: a band zone nearer the lens than this marks no hazard (the veto,
# `robot/safety.py` `floor_clearance()`, still reads it from 20 cm). On the
# Rover the OAK-D's bottom image row meets the floor 22.5 cm out on the
# centre column and 27.8 at the field's edges (`DepthGeometry`, the D-4
# mount 13.6 cm / 2.3 deg), and that is where it read things on open floor
# at D-4 (2026-11-30; 3.249 B1's evidence from 22.9 cm in every frame):
# hazards that rode with the body, were confirmed from one spot, and lay
# under the chassis once it drove on. 35 leaves out the bottom ~9 deg of
# the image on the centre column. A real low thing is marked as it is
# approached, seen past this first.
BAND_NEAR_CM = 35.0
ID_PREFIX = "hazard-"
# 3.249: a drop is confirmed by evidence within DROP_LINK_M of it from a
# robot position DROP_BASE_M from where it was first seen (robot/drop_guard.py
# CONFIRM_*); unconfirmed points are forgotten after DROP_PENDING_S. A
# confirmed drop lives as long as 3.244's confirmed stairs strip.
DROP_LINK_M = 0.10
DROP_BASE_M = 0.15
DROP_PENDING_S = 10.0
DROP_TTL_S = 3600.0
DROP_PENDING_CAP = 512


def keepout_r_m(grow_m: float, half_m: float = HALF_M) -> float:
    """3.239: a hazard as a keepout disc for nav2 (the bridge's /nav/keepout):
    its zone's half-size plus the chassis' half-width (`grow_m`: explore's
    `zone_grow_m`, from the body description), as the sim's planner stand-in
    grows a zone, so a planned centre line keeps the chassis off the thing.
    3.312: derived (0.15 + 0.12 = 0.27 m on the Rover, the constant it
    replaces); rounded to a micrometre so a sum's binary noise never reaches
    the wire."""
    return round(half_m + grow_m, 6)


def _point(pose: dict, bearing_deg: float, r_m: float, ahead_m: float = 0.0) -> tuple:
    """A point `r_m` out along compass `heading + bearing` from a spot
    `ahead_m` ahead of the robot's centre (the house frame, as
    `ExploreAgent._sighting_now`)."""
    h = math.radians(pose["heading_deg"])
    ox, oy = pose["x_m"] + ahead_m * math.sin(h), pose["y_m"] - ahead_m * math.cos(h)
    a = math.radians(pose["heading_deg"] + bearing_deg)
    return ox + r_m * math.sin(a), oy - r_m * math.cos(a)


def detection_points(frame: dict, pose: dict, pan_deg: float,
                     classes: Iterable[str] = HAZARD_CLASSES) -> list:
    """(label, x, y) for each detection of a hazard class with a bearing and
    a range: bearing off the camera axis plus the pan, range from the centre
    (the simulator's report)."""
    classes = set(classes)
    out = []
    for d in frame.get("detections") or ():
        if (d.get("label") in classes and d.get("bearing_deg") is not None
                and d.get("distance_m") is not None):
            x, y = _point(pose, float(pan_deg) + float(d["bearing_deg"]), float(d["distance_m"]))
            out.append((d["label"], x, y))
    return out


def _scan_range_at(scan: dict, bearing_deg: float) -> float:
    """The shortest of the two beams either side of `bearing_deg` (clockwise,
    zero ahead) and the beam on it: the lidar's range along that bearing,
    erring short -- which only ever explains a point, never marks one."""
    ranges = scan.get("ranges_m") or []
    if not ranges:
        return 0.0
    a0, da = float(scan.get("angle_min_deg", -180.0)), float(scan.get("angle_increment_deg", 1.0))
    k = (bearing_deg - a0) / da
    out = math.inf
    for i in (math.floor(k), math.floor(k) + 1, round(k)):
        r = ranges[int(i) % len(ranges)]
        # No return (None, NaN, 0) is unknown -- a dropout on glass reads so --
        # and unknown explains a point, never marks one (bug pass); a range
        # past the scan's reach is an explicit inf.
        if r is None or (isinstance(r, float) and math.isnan(r)) or float(r) <= 0.0:
            return 0.0
        out = min(out, float(r))
    return out


def band_points(band: Optional[dict], scan: Optional[dict], pose: dict, lidar_x_m: float,
                near_cm: float = BAND_NEAR_CM) -> list:
    """(x, y) for each floor-band zone with a range that the lidar sees past:
    under the lidar's plane. No band, or no usable scan to tell low from
    tall, marks nothing; nor does a zone nearer the lens than `near_cm`
    (3.252). `lidar_x_m`: the lidar ahead of the centre, the body's (Y8:
    from the robot server's `GET /body`; the xacro's laser_x)."""
    if not isinstance(band, dict) or not isinstance(scan, dict) or not scan.get("usable"):
        return []
    ahead = float(band.get("origin_x_cm") or 0.0) / 100.0
    fov, cols = float(band.get("fov_deg") or 0.0), int(band.get("cols") or 0)
    pan = float(band.get("pan_deg") or 0.0)     # where the band points off the body (bug pass)
    zones = band.get("zones") or []
    if cols and len(zones) != cols:
        return []                         # a block that disagrees with itself marks nothing
    h = math.radians(pose["heading_deg"])
    lx, ly = pose["x_m"] + lidar_x_m * math.sin(h), pose["y_m"] - lidar_x_m * math.cos(h)
    out = []
    for i, z in enumerate(zones):
        if z.get("status") != "range" or z.get("distance_cm") is None:
            continue                      # unusable or nothing in reach: never a mark (M3)
        if float(z["distance_cm"]) < near_cm:
            continue                      # 3.252: the near field marks nothing
        b = z.get("bearing_deg")
        if b is None:
            if not cols:
                continue
            b = -fov / 2.0 + fov * (i + 0.5) / cols
        x, y = _point(pose, pan + float(b), float(z["distance_cm"]) / 100.0, ahead)
        # The point from the lidar: its range, and its bearing off the body.
        rho = math.hypot(x - lx, y - ly)
        beta = (math.degrees(math.atan2(x - lx, -(y - ly))) - pose["heading_deg"] + 180.0) % 360.0 - 180.0
        if _scan_range_at(scan, beta) > rho + EXPLAIN_BASE_M + EXPLAIN_PER_M * rho:
            out.append((x, y))
    return out


def drop_points(block: Optional[dict], pose: dict) -> list:
    """(x, y) in the house frame for each evidence zone of a `drop` block in
    evidence mode (3.249): `ZONE_RANGE`, `kind: edge`, `below: true`, its
    `distance_cm` from the lens along the column's bearing. A block in any
    other mode, or a zone without evidence, marks nothing (M3)."""
    if not isinstance(block, dict) or block.get("mode") != "evidence":
        return []
    zones = block.get("zones") or []
    try:
        fov = float(block.get("fov_deg") or 0.0)
        cols = int(block.get("cols") or len(zones))
        ahead = float(block.get("origin_x_cm") or 0.0) / 100.0
        pan = float(block.get("pan_deg") or 0.0)
    except (TypeError, ValueError):
        return []
    if not cols or len(zones) != cols or fov <= 0:
        return []                         # a block that disagrees with itself marks nothing
    out = []
    for i, z in enumerate(zones):
        if not (isinstance(z, dict) and z.get("status") == "range" and z.get("kind") == "edge"
                and z.get("below") is True):
            continue
        try:
            d = float(z["distance_cm"])
        except (TypeError, ValueError, KeyError):
            continue
        if not (math.isfinite(d) and d > 0):
            continue
        b = -fov / 2.0 + fov * (i + 0.5) / cols
        out.append(_point(pose, pan + b, d / 100.0, ahead))
    return out


class DropConfirm:
    """3.249: drop evidence in the house frame, confirmed from a second spot.
    `see(x, y, robot_xy, now)` returns True once evidence lands within
    `link_m` of a pending point first seen from `base_m` or more away; a
    pending point not seen again for `pending_s` is forgotten."""

    def __init__(self, link_m: float = DROP_LINK_M, base_m: float = DROP_BASE_M,
                 pending_s: float = DROP_PENDING_S, cap: int = DROP_PENDING_CAP):
        self.link_m, self.base_m, self.pending_s, self.cap = link_m, base_m, pending_s, cap
        self._pending: list = []          # [x, y, robot_x, robot_y, last_seen]

    def reset(self) -> None:
        self._pending = []

    def see(self, x: float, y: float, robot_xy: tuple, now: float) -> bool:
        self._pending = [p for p in self._pending if now - p[4] <= self.pending_s]
        near = None
        for p in self._pending:
            if math.hypot(p[0] - x, p[1] - y) <= self.link_m:
                if math.hypot(p[2] - robot_xy[0], p[3] - robot_xy[1]) >= self.base_m:
                    self._pending.remove(p)
                    return True
                near = near or p
        if near is not None:
            near[4] = now                 # seen again from about the same spot
        else:
            self._pending.append([x, y, robot_xy[0], robot_xy[1], now])
            if len(self._pending) > self.cap:
                self._pending.sort(key=lambda p: p[4])
                del self._pending[0]
        return False


class HazardList:
    """Live hazards in the house frame: added, refreshed when seen again,
    dropped after `ttl_s`, at most `cap`. `zones(now)` gives them as no-go
    zones (`world/nogo.py`'s shape), with a revision that changes only when
    the set does. 3.244: a hazard may carry its own `ttl_s` (a confirmed
    stairs strip lives far longer than a sock); a refresh never shortens it."""

    def __init__(self, ttl_s: float = TTL_S, half_m: float = HALF_M,
                 merge_m: float = MERGE_M, cap: int = CAP):
        self.ttl_s, self.half_m, self.merge_m, self.cap = ttl_s, half_m, merge_m, cap
        self._items: list = []            # [id, x, y, last_seen, source, label, ttl_s]
        self._pending: list = []          # [x, y, first_seen] awaiting a second look
        self._next = 0
        self.rev = 0
        self.added = {"camera": 0, "floor_band": 0}

    def _expire(self, now: float) -> None:
        keep = [h for h in self._items if now - h[3] <= h[6]]
        if len(keep) != len(self._items):
            self._items = keep
            self.rev += 1

    def add(self, x: float, y: float, now: float, source: str, label: str = "",
            confirm: bool = False, ttl_s: Optional[float] = None) -> bool:
        """Mark (x, y); True if it is a new hazard, False if it fell inside
        a live hazard's zone (a refresh) or (`confirm`) is waiting for a second look within CONFIRM_S.
        `ttl_s` (3.244) is this hazard's own life, the list's when None; a
        refresh keeps the longer of the two."""
        self._expire(now)
        ttl = self.ttl_s if ttl_s is None else float(ttl_s)
        for h in self._items:
            if abs(h[1] - x) <= self.half_m and abs(h[2] - y) <= self.half_m:
                # The life left after this refresh is the longer of the two
                # (a sock seen beside a confirmed strip never shortens it).
                life = max(h[6] - (now - h[3]), ttl)
                if life > h[6]:
                    # A longer life than it had (3.244: a strip confirmed):
                    # the set changed, so nav2 hears the new expiry now.
                    self.rev += 1
                h[6] = life
                h[3] = now
                return False
        if confirm:
            self._pending = [p for p in self._pending if now - p[2] <= CONFIRM_S]
            seen = [p for p in self._pending
                    if math.hypot(p[0] - x, p[1] - y) <= self.merge_m and p[2] < now]
            if not seen:
                if not any(math.hypot(p[0] - x, p[1] - y) <= self.merge_m for p in self._pending):
                    self._pending.append([x, y, now])
                return False
            self._pending = [p for p in self._pending if p not in seen]
        if len(self._items) >= self.cap:
            # The one due to lapse first goes (the oldest, while every hazard
            # has the list's life; 3.244: a confirmed strip outlives socks).
            # Never the one being added (review: it was dropped as it was
            # counted and logged).
            self._items.sort(key=lambda h: h[3] + h[6])
            del self._items[0]
        self._items.append([f"{ID_PREFIX}{self._next}", x, y, now, source, label, ttl])
        self._next += 1
        self.added[source] = self.added.get(source, 0) + 1
        self.rev += 1
        return True

    def drop_where(self, keep_out) -> list:
        """3.252: remove each live hazard for which `keep_out(x, y, source)`
        is true, and each pending point for which `keep_out(x, y, None)` is;
        the removed hazards' ids (the set changed: `rev` moves)."""
        gone = [h for h in self._items if keep_out(h[1], h[2], h[4])]
        if gone:
            self._items = [h for h in self._items if h not in gone]
            self.rev += 1
        self._pending = [p for p in self._pending if not keep_out(p[0], p[1], None)]
        return [h[0] for h in gone]

    def relabel(self, x: float, y: float, label: str, source: Optional[str] = None) -> bool:
        """3.230.D: the live hazard whose zone holds (x, y) -- of `source`
        only, when given -- takes `label` (a held verdict on a slip mark);
        True if one changed (the set did)."""
        for h in self._items:
            if (abs(h[1] - x) <= self.half_m and abs(h[2] - y) <= self.half_m and h[5] != label
                    and (source is None or h[4] == source)):
                h[5] = label
                self.rev += 1
                return True
        return False

    def live_labelled(self, now: float) -> list:
        """(x, y, seconds left, label) for each live hazard (3.230.D)."""
        self._expire(now)
        return [(h[1], h[2], h[6] - (now - h[3]), h[5]) for h in self._items]

    def zones(self, now: float) -> list:
        self._expire(now)
        r = self.half_m
        return [{"id": h[0], "x0": h[1] - r, "x1": h[1] + r, "y0": h[2] - r, "y1": h[2] + r,
                 "source": h[4], "label": h[5]} for h in self._items]

    def live(self, now: float) -> list:
        """(x, y, seconds left) for each live hazard (3.239: nav2's keepouts)."""
        self._expire(now)
        return [(h[1], h[2], h[6] - (now - h[3])) for h in self._items]

    def __len__(self) -> int:
        return len(self._items)
