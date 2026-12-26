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


TTL_S = 300.0              # a hazard not seen again for this long is dropped
HALF_M = 0.15              # a hazard's zone: a square this far each way (one sim cell)

# 3.358.B (part A): each class and its half-extent prior, metres each way
# from its place. The first eight are the sim's low labels
# (`sim/maps/complex_house.py` HAZARDS_FT, `sim/maps/__init__.py`
# SCATTER_LABELS) at the old square, HALF_M, which every sim object fills
# (one 30 cm cell). The rest are a gym's (3.358's course, 2026-12-09): a
# dumbbell about 30 cm long lies either way; a kettlebell's base about 24
# cm; a weight plate about 45 cm across; an exercise ball 65 cm (the lidar
# meets it below its widest); a mat's edge and a rack's bar foot, priors
# only. A measured box width replaces the prior (`floor_eye`'s `width_m`).
# Priors, not measurements: 3.357's gym frames measure them.
CLASS_HALF_M = {
    "cable": HALF_M, "sock": HALF_M, "shoe": HALF_M, "toy": HALF_M, "pet bowl": HALF_M,
    "slippers": HALF_M, "towel": HALF_M, "toy car": HALF_M,
    "dumbbell": 0.15, "kettlebell": 0.12, "weight plate": 0.23, "exercise ball": 0.33,
    "mat edge": 0.15, "weight rack foot": 0.20,
}
HAZARD_CLASSES = tuple(CLASS_HALF_M)
MIN_HALF_M = 0.03          # a measured width never shrinks a zone below this
# 3.358.B (part B): a camera hazard's place carries its uncertainty.
# A floor cast's range error from a pitch error (`floor_eye.floor_contact`):
# r = h / tan(d), so dr = (h^2 + r^2) / h * dd -- 2.4 cm at 0.5 m, 8.7 cm at
# 1 m and 27 cm at 1.8 m for 1 degree from 0.21 m. Stated, not measured
# (3.358.A's stand-in, until 3.357's gym frames).
CAST_PITCH_SIGMA_DEG = 1.0
CAST_HEIGHT_M = 0.210      # the pan-tilt lens over the floor (brain_config's hazard_camera_height_m)
BEARING_SIGMA_DEG = 2.0    # across the ray: the pan's and the box centre's error, stated
SIGMA_FLOOR_M = 0.02       # no sighting is surer than this either way
# The OAK-D's depth at the box's bottom: stereo error grows with the square
# of the range (2 cm + 2 cm per m^2, stated; 3.74 C).
DEPTH_SIGMA_BASE_M, DEPTH_SIGMA_PER_M2 = 0.02, 0.02
DEPTH_AGREE_SIGMAS = 3.0   # depth replaces a cast only within this many sigmas of it,
DEPTH_AGREE_MAX_M = 0.20   # and never further off than this (review: at 1.5 m 3 sigmas is 0.6 m,
                           # which let a nearer thing in the column "agree")
# A sighting joins the live hazard it is likeliest to be, when within this
# Mahalanobis distance squared (chi-square, 2 degrees of freedom, 99.9 %: a
# dumbbell is seen hundreds of times a mission, and at 99 % one look in a
# hundred made a second hazard of it).
GATE_D2 = 13.82
# The pose rule cuts an unsure place only: a hazard this sure (its worst-axis
# sigma) that still reaches the chassis is touching it, and keeps its extent.
SURE_SIGMA_M = 0.05
UNCERT_CAP_M = 0.30        # a zone grows by its worst-axis sigma, at most this
MOVE_REID_M = 0.02         # a zone moved or resized this much takes a new id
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
# 3.260.L: a lip the robot was refused at (`brain/lips.py`). Its own half size:
# 0.08 m and the chassis' half-width make nav2's disc and explore's zone 0.20 m,
# against the guard's 14.5 cm a side at one mark every 10 cm.
LIP_SOURCE = "lip"
LIP_HALF_M = 0.08
LIP_TTL_S = 600.0
LIP_CAP = 32               # lips at most; they never push out another source's hazard
LIP_SAME_M = 0.05          # a lip point this near a live lip is that lip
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
    return [(s["label"], s["x"], s["y"]) for s in detection_sightings(frame, pose, pan_deg, classes)]


def _forms(word: str) -> set:
    w = word.strip().lower()
    out = {w}
    if len(w) > 3 and w.endswith("es"):
        out.add(w[:-2])
    if len(w) > 2 and w.endswith("s"):
        out.add(w[:-1])
    return out


def names_class(target: str, cls: str) -> bool:
    """3.358.B (part A): the target names the class when the class's words
    end the target's, the last plural or not: "blue running shoes" names
    "shoe", "socks" names "sock", "red toy car" names "toy car" and not
    "toy". A shared head noun alone is not enough (review): "tennis ball"
    does not name "exercise ball", nor "paper plate" "weight plate"."""
    t, c = target.strip().lower().split(), cls.strip().lower().split()
    if not t or not c or len(c) > len(t):
        return False
    return t[len(t) - len(c):-1] == c[:-1] and bool(_forms(t[-1]) & _forms(c[-1]))


def classes_for_target(classes: Iterable[str], target: Optional[str]) -> list:
    """The hazard classes less those the target names (the target is never
    its own hazard: a find for shoes must not wall off the shoes)."""
    return [c for c in classes if not (target and names_class(target, c))]


def cast_sigma_m(range_m: float, height_m: float = CAST_HEIGHT_M,
                 pitch_sigma_deg: float = CAST_PITCH_SIGMA_DEG) -> float:
    """A floor cast's range error at `range_m` (one sigma), from the pitch's."""
    h = max(float(height_m), 1e-3)
    return max(SIGMA_FLOOR_M, (h * h + range_m * range_m) / h * math.radians(pitch_sigma_deg))


def depth_sigma_m(range_m: float) -> float:
    """The OAK-D depth's range error at `range_m` (one sigma, stated)."""
    return DEPTH_SIGMA_BASE_M + DEPTH_SIGMA_PER_M2 * range_m * range_m


def _cov(pose: dict, bearing_deg: float, along: float, across: float) -> tuple:
    """(xx, xy, yy) in the house frame for errors `along` and `across` a
    ray at compass `heading + bearing`."""
    a = math.radians(pose["heading_deg"] + bearing_deg)
    ux, uy = math.sin(a), -math.cos(a)
    vx, vy = -uy, ux
    sa, sc = along * along, across * across
    return (sa * ux * ux + sc * vx * vx, sa * ux * uy + sc * vx * vy, sa * uy * uy + sc * vy * vy)


def detection_sightings(frame: dict, pose: dict, pan_deg: float,
                        classes: Iterable[str] = HAZARD_CLASSES,
                        height_m: float = CAST_HEIGHT_M) -> list:
    """3.358.B: each detection of a hazard class with a bearing and a range,
    as a sighting: {label, x, y, cov (xx, xy, yy), half_m, range_m,
    range_from}. Its range error is the detection's own `range_sigma_m`
    when it carries one, else a floor cast's (`cast_sigma_m`: the
    simulator's ranges stand in for one); across the ray, BEARING_SIGMA_DEG.
    Its half-extent is half the detection's `width_m` when measured, else
    the class's prior."""
    classes = set(classes)
    out = []
    for d in frame.get("detections") or ():
        if (d.get("label") in classes and d.get("bearing_deg") is not None
                and d.get("distance_m") is not None):
            b = float(pan_deg) + float(d["bearing_deg"])
            r = float(d["distance_m"])
            x, y = _point(pose, b, r)
            along = d.get("range_sigma_m")
            along = (float(along) if isinstance(along, (int, float)) and math.isfinite(along)
                     and along > 0 else cast_sigma_m(r, height_m))
            across = max(SIGMA_FLOOR_M, r * math.radians(BEARING_SIGMA_DEG))
            width = d.get("width_m")
            prior = CLASS_HALF_M.get(d["label"], HALF_M)
            measured = isinstance(width, (int, float)) and math.isfinite(width) and width > 0
            # A box's width is its extent across the view only, and a box at
            # the frame's edge or half hidden reads narrow (review): it may
            # grow a zone past the prior, never shrink it below.
            half = max(prior, min(float(width) / 2.0, HELD_MAX_R_M)) if measured else prior
            out.append({"label": d["label"], "x": x, "y": y,
                        "cov": _cov(pose, b, max(along, SIGMA_FLOOR_M), across),
                        "half_m": half, "measured": measured,
                        "range_m": r, "range_from": d.get("range_from") or "cast"})
    return out


def _band_zone_at(band: dict, bearing_deg: float) -> Optional[tuple]:
    """(zone, its bearing off the body, its half-width in degrees) of the
    floor band's column holding `bearing_deg` (off the body), or None."""
    fov, cols = float(band.get("fov_deg") or 0.0), int(band.get("cols") or 0)
    zones = band.get("zones") or []
    if fov <= 0 or not cols or len(zones) != cols:
        return None
    pan = float(band.get("pan_deg") or 0.0)
    k = int(math.floor((bearing_deg - pan + fov / 2.0) / (fov / cols)))
    if not 0 <= k < cols:
        return None
    z = zones[k]
    b = z.get("bearing_deg")
    b = (-fov / 2.0 + fov * (k + 0.5) / cols) if b is None else float(b)
    return z, pan + b, fov / cols / 2.0


def depth_ranged(detections: Iterable, band: Optional[dict], pan_deg: float,
                 near_cm: float = BAND_NEAR_CM, height_m: float = CAST_HEIGHT_M) -> list:
    """3.358.B (part B): the detections, each re-ranged from the OAK-D's
    floor band where depth reaches its bearing and agrees with its cast
    within DEPTH_AGREE_SIGMAS (the band's range is the nearest thing in that
    column: something nearer in front of it disagrees and leaves the cast).
    A zone nearer than `near_cm` (3.252's phantoms), unusable or empty
    re-ranges nothing (M3). A re-ranged one carries `range_from: depth` and
    its `range_sigma_m`; every other is returned as it came."""
    dets = list(detections or ())
    if not isinstance(band, dict):
        return dets
    ahead = float(band.get("origin_x_cm") or 0.0) / 100.0
    out = []
    for d in dets:
        try:
            b = float(pan_deg) + float(d["bearing_deg"])
            r = float(d["distance_m"])
            hit = _band_zone_at(band, b)
        except (TypeError, ValueError, KeyError):
            out.append(d)
            continue
        if hit is None or d.get("range_from") == "depth":
            out.append(d)
            continue
        z, zb, half_deg = hit
        dist = z.get("distance_cm")
        if (z.get("status") != "range" or not isinstance(dist, (int, float))
                or not math.isfinite(dist) or dist < near_cm):
            out.append(d)
            continue
        # The band's point, ranged from the robot's centre along the
        # detection's bearing (the zone is a column, not a ray).
        lens = dist / 100.0
        fwd = ahead + lens * math.cos(math.radians(zb))
        side = lens * math.sin(math.radians(zb))
        rd = math.hypot(fwd, side)
        cast_s = d.get("range_sigma_m")
        cast_s = (float(cast_s) if isinstance(cast_s, (int, float)) and cast_s > 0
                  else cast_sigma_m(r, height_m))
        if abs(rd - r) > min(DEPTH_AGREE_SIGMAS * math.hypot(cast_s, depth_sigma_m(rd)),
                             DEPTH_AGREE_MAX_M):
            out.append(d)
            continue
        out.append({**d, "distance_m": round(rd, 3), "range_from": "depth",
                    "range_sigma_m": round(depth_sigma_m(rd), 4)})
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
    stairs strip lives far longer than a sock); a refresh never shortens it.

    3.358.B: a camera hazard is a tracked object (`add_sighting`): its place
    carries a covariance, a sighting joins the live hazard it is likeliest to
    be (GATE_D2) and moves it by their weights, so nearer sightings count for
    more and a hazard sharpens as the robot closes. Its zone is its extent
    plus its worst-axis sigma (UNCERT_CAP_M at most), and never more than
    the robot's own pose allows (`clear_of`). A zone that moves or resizes by
    MOVE_REID_M takes a new id: a consumer caching zones by id sees a new
    one. Every other source keeps the fixed square and `add`."""

    def __init__(self, ttl_s: float = TTL_S, half_m: float = HALF_M,
                 merge_m: float = MERGE_M, cap: int = CAP):
        self.ttl_s, self.half_m, self.merge_m, self.cap = ttl_s, half_m, merge_m, cap
        # [id, x, y, last_seen, source, label, ttl_s, meta]; meta: "cov"
        # (None: an untracked square), "ext", "cap" (the pose rule's), "n",
        # "base" (the first id), "k" (its re-ids), "pub" (x, y, half last given out).
        self._items: list = []
        self._pending: list = []          # [x, y, first_seen] awaiting a second look
        self._next = 0
        self.rev = 0
        self.added = {"camera": 0, "floor_band": 0}
        self.added_labels: dict = {}      # 3.358.B: new hazards by "source:label"
        self.sightings = 0                # 3.358.B: camera sightings taken
        self.joined = 0                   # ... that joined a live hazard
        self.shrunk = 0                   # zones cut to clear the robot's own pose

    def _expire(self, now: float) -> None:
        keep = [h for h in self._items if now - h[3] <= h[6]]
        if len(keep) != len(self._items):
            self._items = keep
            self.rev += 1

    @staticmethod
    def _sigma(h: list) -> float:
        """A tracked hazard's worst-axis sigma (its covariance's larger axis)."""
        xx, xy, yy = h[7]["cov"]
        return math.sqrt(max(0.0, (xx + yy) / 2.0 + math.hypot((xx - yy) / 2.0, xy)))

    def _half(self, h: list) -> float:
        m = h[7]
        if m["cov"] is None:
            return m.get("half", self.half_m)
        half = m["ext"] + min(self._sigma(h), UNCERT_CAP_M)
        return half if m["cap"] is None else min(half, m["cap"])

    def _touch(self, h: list) -> None:
        """The set changed when this hazard's zone moved or resized by
        MOVE_REID_M since it was last given out; it then takes a new id."""
        half = self._half(h)
        px, py, ph = h[7]["pub"]
        if max(abs(h[1] - px), abs(h[2] - py), abs(half - ph)) >= MOVE_REID_M:
            h[7]["k"] += 1
            h[0] = f"{h[7]['base']}.{h[7]['k']}"
            h[7]["pub"] = (h[1], h[2], half)
            self.rev += 1

    def _refresh(self, h: list, now: float, ttl: float) -> None:
        # The life left after this refresh is the longer of the two (a sock
        # seen beside a confirmed strip never shortens it).
        life = max(h[6] - (now - h[3]), ttl)
        if life > h[6]:
            # A longer life than it had (3.244: a strip confirmed): the set
            # changed, so nav2 hears the new expiry now.
            self.rev += 1
        h[6] = life
        h[3] = now

    def _new(self, x: float, y: float, now: float, source: str, label: str, ttl: float,
             cov=None, ext: Optional[float] = None, half: Optional[float] = None) -> None:
        if len(self._items) >= self.cap:
            # The one due to lapse first goes (the oldest, while every hazard
            # has the list's life; 3.244: a confirmed strip outlives socks).
            # Never the one being added (review: it was dropped as it was
            # counted and logged).
            # 3.260.L: a lip goes before any other source's.
            self._items.sort(key=lambda h: (h[4] != LIP_SOURCE, h[3] + h[6]))
            del self._items[0]
        hid = f"{ID_PREFIX}{self._next}"
        meta = {"cov": cov, "ext": self.half_m if ext is None else float(ext), "cap": None,
                "n": 1, "base": hid, "k": 0, "pub": (x, y, 0.0)}
        if half is not None:
            meta["half"] = half
        item = [hid, x, y, now, source, label, ttl, meta]
        meta["pub"] = (x, y, self._half(item))
        self._items.append(item)
        self._next += 1
        self.added[source] = self.added.get(source, 0) + 1
        key = f"{source}:{label}"
        self.added_labels[key] = self.added_labels.get(key, 0) + 1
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
            if h[7]["cov"] is not None and h[4] != source:
                # Review: a drop, a stairs strip or a band point inside a
                # camera zone grown by its uncertainty is its own hazard.
                continue
            if h[4] == LIP_SOURCE:
                continue                  # 3.260.L: only `add_lip` refreshes a lip
            half = self._half(h)
            if abs(h[1] - x) <= half and abs(h[2] - y) <= half:
                self._refresh(h, now, ttl)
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
        self._new(x, y, now, source, label, ttl)
        return True

    def add_lip(self, x: float, y: float, now: float) -> bool:
        """3.260.L: mark a point of a lip; True if it is a new hazard. Within
        LIP_SAME_M of a live lip it refreshes that one. Never merged with
        another source's hazard, and never one pushed out for it: with the
        list full of others it is not marked."""
        self._expire(now)
        lips = [h for h in self._items if h[4] == LIP_SOURCE]
        for h in lips:
            if math.hypot(h[1] - x, h[2] - y) <= LIP_SAME_M:
                self._refresh(h, now, LIP_TTL_S)
                return False
        if len(lips) >= LIP_CAP or len(self._items) >= self.cap:
            if not lips:
                return False
            self._items.remove(min(lips, key=lambda h: h[3]))
        self._new(x, y, now, LIP_SOURCE, LIP_SOURCE, LIP_TTL_S, half=LIP_HALF_M)
        return True

    def add_sighting(self, s: dict, now: float, source: str = "camera",
                     ttl_s: Optional[float] = None) -> bool:
        """3.358.B: take one sighting (`detection_sightings`' shape); True if
        it is a new hazard. Inside an untracked hazard's square (a band
        point, a drop, a felt mark) it refreshes that one, as `add`. Else it
        joins the tracked hazard it is likeliest to be within GATE_D2 -- the
        two covariances plus each one's half-extent, since two looks at one
        thing see different parts of it -- and moves it by their weights;
        else it is a new hazard."""
        self._expire(now)
        ttl = self.ttl_s if ttl_s is None else float(ttl_s)
        x, y, label = float(s["x"]), float(s["y"]), s.get("label", "")
        ext = float(s.get("half_m") or self.half_m)
        e2 = (ext / 2.0) ** 2
        rxx, rxy, ryy = s["cov"]
        self.sightings += 1
        best, best_d2 = None, GATE_D2
        for h in self._items:
            m = h[7]
            if h[4] == LIP_SOURCE:
                continue                  # 3.260.L
            if m["cov"] is None:
                half = self._half(h)
                if abs(h[1] - x) <= half and abs(h[2] - y) <= half:
                    self._refresh(h, now, ttl)
                    return False
                continue
            if h[4] != source or h[5] != label:
                continue                  # review: a sock beside a dumbbell is its own
            pxx, pxy, pyy = m["cov"]
            g = e2 + (m["ext"] / 2.0) ** 2
            a, b, c = pxx + rxx + g, pxy + rxy, pyy + ryy + g
            det = a * c - b * b
            if det <= 0:
                continue
            dx, dy = x - h[1], y - h[2]
            d2 = (c * dx * dx - 2 * b * dx * dy + a * dy * dy) / det
            if d2 <= best_d2:
                best, best_d2 = h, d2
        if best is None:
            self._new(x, y, now, source, label, ttl, cov=(rxx, rxy, ryy), ext=ext)
            return True
        m = best[7]
        pxx, pxy, pyy = m["cov"]
        # Fuse: K = P (P + R')^-1, R' the sighting's with its half-extent.
        a, b, c = pxx + rxx + e2, pxy + rxy, pyy + ryy + e2
        det = a * c - b * b
        ia, ib, ic = c / det, -b / det, a / det
        kxx, kxy = pxx * ia + pxy * ib, pxx * ib + pxy * ic
        kyx, kyy = pxy * ia + pyy * ib, pxy * ib + pyy * ic
        dx, dy = x - best[1], y - best[2]
        best[1] += kxx * dx + kxy * dy
        best[2] += kyx * dx + kyy * dy
        # P' = (I - K) P, kept symmetric.
        nxx = (1 - kxx) * pxx - kxy * pxy
        nxy = (1 - kxx) * pxy - kxy * pyy
        nyy = -kyx * pxy + (1 - kyy) * pyy
        m["cov"] = (max(nxx, 1e-8), nxy, max(nyy, 1e-8))
        m["ext"] = max(m["ext"], ext)     # a wider look grows it; a narrow one never shrinks it
        m["n"] += 1
        self.joined += 1
        self._refresh(best, now, ttl)
        self._touch(best)
        return False

    def clear_of(self, gap_fn, sources: Iterable[str] = ("camera",)) -> int:
        """3.358.B: a zone that would hold the robot's own pose is wrong --
        the robot stands there touching nothing -- so each tracked hazard of
        `sources` whose square reaches the chassis is cut to clear it, from
        this pose: the cut is worked out again each call, so it grows back
        as the robot leaves (review). `gap_fn(x, y)` is the gap from a place
        to the chassis; the square's half becomes gap / sqrt(2), so its
        corner clears too, but a hazard sure of its place (SURE_SIGMA_M)
        keeps its extent: the uncertainty is what the pose rules out, and a
        sure one that reaches the chassis is one the robot touches. A place
        at or just inside the outline (the caller drops one deeper, 3.252)
        is cut to MIN_HALF_M unless sure. Run after the tick's sightings, so
        the zone given out is the cut one. The number cut this call."""
        n = 0
        sources = set(sources)
        for h in self._items:
            m = h[7]
            if h[4] not in sources or m["cov"] is None:
                continue
            gap = float(gap_fn(h[1], h[2]))
            fit = gap / math.sqrt(2.0) if gap > 0 else MIN_HALF_M
            if self._sigma(h) <= SURE_SIGMA_M:
                fit = max(fit, m["ext"])        # sure of its place: never below its extent
            whole = m["ext"] + min(self._sigma(h), UNCERT_CAP_M)
            cap = round(fit, 4) if whole > fit + 1e-6 else None
            if cap != m["cap"]:
                m["cap"] = cap
                self._touch(h)                  # a new id only past MOVE_REID_M
            if cap is not None:
                n += 1
        self.shrunk += n
        return n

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
            half = self._half(h)
            if (abs(h[1] - x) <= half and abs(h[2] - y) <= half and h[5] != label
                    and (source is None or h[4] == source)):
                h[5] = label
                self.rev += 1
                return True
        return False

    def has(self, source: str) -> bool:
        return any(h[4] == source for h in self._items)

    def live_labelled(self, now: float) -> list:
        """(x, y, seconds left, label) for each live hazard (3.230.D)."""
        self._expire(now)
        return [(h[1], h[2], h[6] - (now - h[3]), h[5]) for h in self._items]

    def live_sized(self, now: float) -> list:
        """3.358.B: (x, y, seconds left, label, half) for each live hazard,
        its zone's half-size (its extent and uncertainty, cut by the pose rule)."""
        self._expire(now)
        return [(h[1], h[2], h[6] - (now - h[3]), h[5], self._half(h)) for h in self._items]

    def zones(self, now: float) -> list:
        self._expire(now)
        out = []
        for h in self._items:
            r = self._half(h)
            z = {"id": h[0], "x0": h[1] - r, "x1": h[1] + r, "y0": h[2] - r, "y1": h[2] + r,
                 "source": h[4], "label": h[5]}
            if h[7]["cov"] is not None:
                z["tracked"] = True           # its half holds its place's uncertainty
            out.append(z)
        return out

    def live(self, now: float) -> list:
        """(x, y, seconds left) for each live hazard (3.239: nav2's keepouts)."""
        self._expire(now)
        return [(h[1], h[2], h[6] - (now - h[3])) for h in self._items]

    def __len__(self) -> int:
        return len(self._items)
