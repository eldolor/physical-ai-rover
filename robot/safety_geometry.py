# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/safety_geometry.py

The geometry `robot/safety.py`'s controller judges by (3.438): the body's
numbers (`Geometry`), the path cone (`path_zone_indices()`), the swept
corridor, a scan's points in the body frame, the pivot rows and the lidar's
self box. No controller state, no move and no veto here; it never imports
`robot.safety`.

Everything here is re-exported by `robot/safety.py`, and code outside
`robot/` imports it from there. A test that REPLACES a name must set it on the
module whose functions read it: here, for a name these functions use, and on
both when the controller reads it too (`PIVOT_MARGIN_CM`, for one).
"""

import logging
import math
from typing import Optional, Tuple

import numpy as np

from robot.interface import DEPTH_COLS_DEFAULT
from robot.motion import scan_points_cm
from robot.body import nominal as _nominal_body

logger = logging.getLogger("safety")

# Lateral room the corridor keeps beyond each side of the chassis. Returns
# BESIDE the body (not ahead of the leading edge) never stop a straight
# move -- a straight move cannot close on them, and treating them as
# blockers is R6's stop-polygon failure, frozen against a jamb. The margin
# is small because the starter house's doors are 30cm against a 23.1cm
# chassis (3.45cm a side; 5.1 on the old 19.8cm one); 3cm less the sim's
# 1.5cm ray-march over-read leaves 1.5cm that a converging wall can never
# close. Any larger and the corridor would refuse every starter-house door
# (`tests/chassis_fit.py` measures that edge at +3.5cm). The car's lidar is
# rated +/-3cm (RPLidar C1), so this is a hardware-day calibration item
# alongside the cone's width -- R8, with the chassis in hand.
CORRIDOR_SIDE_MARGIN_CM = 3.0
# 3.218: a self box -- the part of the robot the lidar sees (the Rover's
# pan-tilt mast, right behind it) -- must lie inside the chassis outline by
# at least this much on every side, or it could hide a real obstacle at the
# edge of the body.
SELF_BOX_EDGE_MIN_CM = 0.5


# ---- pivots (PLAN-ros-alignment.md 3.19) ----
#
# A rectangle does not pivot within its own footprint: its corners sit
# 17.1cm from the rotation centre, its sides 11.55cm, so a turn sweeps a
# ring beyond the sides (15.1 and 9.9 on the old 2WD chassis). A turn is
# refused when the chassis, rotated by what it
# would turn before the next vet, would come within
# `PIVOT_MARGIN_CM` of a scan return AND that direction closes on it --
# turning AWAY is never refused, which is what lets a robot pinned against
# furniture free itself (R2b's "pivot away from a wall"). With no usable scan
# on a body that expects one, every turn is refused (3.274): nothing sees it.
# 1.2 when 3.19 set it, with the lidar at the centre (closest pivot then
# 1.02 cm). 3.27 put the lidar 4 cm ahead, so the REAR corners are read from
# ~4 cm farther and adjacent 1-degree beams land ~0.07 cm further apart
# there; one guarded turn then came to 0.96 cm. 1.3 = 1.2 plus that spacing,
# rounded up -- moved after seeing the data, and recorded as such in 3.27.
PIVOT_MARGIN_CM = 1.3
PIVOT_AGE_SAMPLES = 4           # 3.42: points checked across the turn a scan has missed
# 3.141: a return farther than this from the chassis NOW is never looked
# ahead for (`_PivotRows`, as `pivot_blocked()`'s loop skipped it before).
PIVOT_NEAR_CM = PIVOT_MARGIN_CM + 20.0
# 3.141: the slack of `_PivotRows`' numpy pre-filter. It only picks
# which returns to re-check with the exact expression; a float's rounding
# (~1e-15 cm here) is far inside it, so it can never hide a blocking one.
PIVOT_FILTER_SLACK_CM = 1e-9

# What counts as "the path the next move crosses" -- phase M3, reworked by
# PLAN-onboard-perception.md section 5.1. The reason is geometry rather
# than taste, and the geometry is an ANGLE.
#
# The rule: a zone is in the path if its bearing is within
# +/-atan(half the chassis width / one move's travel) of straight ahead.
# That is the cone the chassis sweeps crossing the ground the next move
# covers, so the veto refuses what the robot would hit and nothing else.
#
# The two failure modes either side of it are both real and both
# observable in the grid world. Too WIDE and the outermost rays of a
# 60-degree cone read the side walls of a 30cm corridor at ~18cm, so the
# robot is permanently vetoed in every corridor it is supposed to drive
# down. Too NARROW and it degenerates to the single centre ray
# `get_distance()` already was, looking straight through a doorway while
# the frame is about to catch the chassis.
#
# **Why this is an angle and not a fraction of the columns.** It used to
# be `PATH_FRACTION = 0.5`, the middle half of the columns, which was a
# sound proxy while every sensor considered had a narrow forward field --
# 60 degrees in the sim, 45 on a VL53L5CX. On a 360-degree lidar the
# middle half of the columns is +/-90 degrees: the entire forward
# hemisphere, which is precisely the permanently-vetoed-in-every-corridor
# failure above. The grid carried `rows`/`cols` but never the angular span
# they cover, because with every sensor so far that span was implicit and
# similar. A 360-degree sensor makes the omission load-bearing, so
# `get_depth_grid()` now carries `fov_deg` and this selects on it.
#
# On the sim's 60-degree/8-column grid the two rules pick the same four
# zones, which is what makes this a change of input rather than of
# behaviour. On a 45-degree ToF the angular rule picks six columns where
# the fraction picked four -- the fraction's +/-11.25 degrees spans 12cm at
# one move's travel, which does NOT bracket a 16.5cm chassis. The old
# comment claimed it did. It was arithmetic that happened to land close
# enough on the one sensor it was checked against.
#
# The cone's width (`cone_width_cm`) is the PiCar-X's 16.5cm. It was kept on the belief that
# it over-states the differential chassis (148mm) and so errs wide -- but
# 148mm is the DECK. Across the wheels the old chassis was 19.8cm, and the
# UGV Rover is 23.1cm (the description's footprint, the xacro, nav2's
# footprint), so this cone errs NARROW by ~6.6cm. The corridor check above
# is what covers the gap
# (3.18); this cone alone does not. **Re-measure it on the real chassis**
# -- a hardware-day pre-flight item, not a guess to leave standing.
#
# Y7 (3.277, criterion f): its source is now the body description's
# `cone_width_cm` (bodies/rover/body.yaml), KEPT at 16.5 rather than derived
# from the footprint: derived (23.1) it would widen the cone and change its
# answers, which Y7 must not. Y8 (3.278): read per controller
# (`Geometry.cone_width_cm`); the module alias is gone.

# How far ahead the cone is required to bracket the chassis: one move's
# travel, since that is the ground `path_zone_indices()` is asked about.
# One grid cell in the sim, and what the original arithmetic used.
PATH_REFERENCE_CM = 30.0
# The cone's half-angle is `Geometry.path_half_angle_deg`:
# atan(cone width / 2 / PATH_REFERENCE_CM).


class Geometry:
    """Y8 (3.278): the numbers this module judges a body by, from its
    description (`robot/body.py`): the footprint, the lidar's offset, the
    cone's width, the chassis cap, the verb step, and what follows from
    them. One per controller (`SafetyController.geometry`, from its robot's
    `describe()`); the module functions take one, the nominal Rover's when
    a frozen reference calls them without. Every derived number is the
    expression the module constants used before Y8, so the answers are
    bit-identical (3.278 criterion c)."""

    __slots__ = ("length_m", "width_m", "lidar_x_m", "cone_width_cm", "max_v_m_s", "step_m",
                 "half_len_cm", "half_wid_cm", "lidar_to_rear_bumper_cm",
                 "lidar_to_front_bumper_cm", "path_half_angle_deg")

    def __init__(self, body):
        self.length_m = body.footprint.length_m
        self.width_m = body.footprint.width_m
        lidar = body.lidar
        # A body with no 2-D lidar has no usable scan, so the offset is never
        # applied to one; 0.0 keeps the arithmetic defined.
        self.lidar_x_m = lidar.x_m if lidar is not None else 0.0
        self.cone_width_cm = body.cone_width_cm
        self.max_v_m_s = body.drive.max_v_m_s
        self.step_m = body.verbs.step_m
        self.half_len_cm = self.length_m * 50.0
        self.half_wid_cm = self.width_m * 50.0
        # How far the lidar sits from the REAR bumper: half the chassis plus
        # its offset ahead of the centre. Subtracted from a rear range before
        # it is compared with `min_distance_cm`. (Was 15.0 -- half the old
        # sim's 30 cm robot -- until 3.27 derived it from the chassis.)
        self.lidar_to_rear_bumper_cm = self.length_m * 50.0 + self.lidar_x_m * 100.0
        # 3.42: and to the front bumper -- the lidar is 4 cm ahead of the
        # centre, so the front edge is nearer to it than the rear.
        self.lidar_to_front_bumper_cm = self.length_m * 50.0 - self.lidar_x_m * 100.0
        self.path_half_angle_deg = math.degrees(
            math.atan(self.cone_width_cm / 2 / PATH_REFERENCE_CM))

    def __eq__(self, other):
        return isinstance(other, Geometry) and all(
            getattr(self, k) == getattr(other, k) for k in self.__slots__)

    __hash__ = None

    def __repr__(self):
        return (f"Geometry(length_m={self.length_m}, width_m={self.width_m}, "
                f"lidar_x_m={self.lidar_x_m}, cone_width_cm={self.cone_width_cm})")


# What the module functions use when called without a geometry: the frozen
# references alone (`tests/vet_reference.py` calls `_corridor_room(along,
# lateral)`). Live code passes its controller's (tests/test_layering.py).
_NOMINAL_GEOMETRY = Geometry(_nominal_body())

# The pre-5.1 rule, still used for a grid that does not declare `fov_deg`.
# Correct for the narrow forward sensors that are the only ones able to
# omit it (see `path_zone_indices()`), and wrong for a wide one -- which is
# why omitting it is warned about rather than silently accepted.
PATH_FRACTION = 0.5

# Above how many columns an undeclared field of view is treated as a
# mistake rather than as a narrow sensor. `DEPTH_COLS_DEFAULT` is what a
# VL53L5CX gives per row and what every backend here publishes today, so
# anything wider is a sensor this module has not been told the geometry of.
_WIDE_GRID_COLS = DEPTH_COLS_DEFAULT

# One warning per process, not per call: this is on the veto's hot path.
_warned_missing_fov = False


def _zone_bearings_deg(cols: int, fov_deg: float) -> list:
    """The bearing of each column's centre, left to right, relative to
    straight ahead.

    Matches how the zones are cast in the first place -- `MockRobot`'s
    `get_depth_grid()` and `sim/renderer.py`'s ray loop both walk
    `-fov/2 + fov * (i + 0.5) / cols`. Two copies of that convention is
    how the strip and the veto would start disagreeing about which
    direction a zone points.
    """
    return [-fov_deg / 2 + fov_deg * (i + 0.5) / cols for i in range(cols)]


def path_zone_indices(rows: int, cols: int, fov_deg=None, pan_deg=None,
                      half_angle_deg: Optional[float] = None) -> list:
    """Which zones of a `rows` x `cols` grid the next move crosses.

    `fov_deg` is the grid's own horizontal field of view, straight out of
    `get_depth_grid()`. Given one, the path is every column whose bearing
    is within `half_angle_deg` of ahead (the body's cone,
    `Geometry.path_half_angle_deg`; the nominal Rover's when not given).
    Without one, it falls back to
    the middle `PATH_FRACTION` of the columns.

    **The fallback is for narrow sensors only, and says so out loud.** A
    backend that reports real ranges over a wide field and omits `fov_deg`
    gets the pre-5.1 behaviour, which on a 360-degree unit selects the
    whole forward hemisphere and vetoes everything. That is a silent
    fallback of exactly the kind M7 exists to remove, so it warns.

    **`pan_deg` is where the grid points, relative to the BODY** (3.18 part
    2), published by a backend whose depth sensor pans with the camera --
    the sim's does. Zones are chosen by their bearing relative to the body,
    because the path is where the chassis goes, not where the camera looks.
    A grid panned off the path returns NO zones, and `path_clearance()` says
    so rather than reading a side wall as the way ahead: 3.17's "flaky"
    18.0 cm was exactly that, a camera left panned by a preempted mission.

    Rows are not narrowed here: the sim publishes `rows: 1` (`cast_ray()`
    has no elevation), and on a real sensor the rows that matter are
    decided by M8's floor rejection, which is geometry this layer does not
    have. Taking all rows until then is the conservative reading -- a floor
    return would veto a legal move rather than hide a real one.
    """
    global _warned_missing_fov
    if cols <= 0:
        return []
    half = _NOMINAL_GEOMETRY.path_half_angle_deg if half_angle_deg is None else half_angle_deg

    pan = float(pan_deg or 0.0)
    if fov_deg and fov_deg > 0:
        bearings = [(b + pan + 180.0) % 360.0 - 180.0
                    for b in _zone_bearings_deg(cols, float(fov_deg))]
        chosen = [c for c, b in enumerate(bearings) if abs(b) <= half]
        if not chosen:
            # Slices wider than the cone itself -- a coarse 360-degree grid.
            # Keep the column(s) pointing most nearly ahead rather than
            # returning nothing and falling through to the scalar, which is
            # the same `max(1, ...)` promise the fraction branch makes --
            # but only a slice that actually COVERS ahead. A grid panned
            # off the path has none, and says so by returning nothing.
            nearest = min(abs(b) for b in bearings)
            if nearest <= float(fov_deg) / cols / 2 + 1e-9:
                chosen = [c for c, b in enumerate(bearings)
                          if abs(abs(b) - nearest) < 1e-9]
    elif abs(pan) > half:
        # No geometry, and pointed away: nothing in it is the path.
        chosen = []
    else:
        if cols > _WIDE_GRID_COLS and not _warned_missing_fov:
            _warned_missing_fov = True
            logger.warning(
                "depth grid reports %d columns but no fov_deg -- falling back to "
                "the middle %.0f%% of columns, which is only correct for a narrow "
                "forward sensor. A wide sensor must declare fov_deg "
                "(PLAN-onboard-perception.md 5.1).", cols, PATH_FRACTION * 100)
        span = max(1, round(cols * PATH_FRACTION))
        first = (cols - span) // 2
        chosen = list(range(first, first + span))

    return [r * cols + c for r in range(rows) for c in chosen]


def _corridor_room(along_cm: float, lateral_cm: float,
                   geom: Optional[Geometry] = None) -> Optional[float]:
    """How far the chassis can travel before its leading edge reaches a
    point `along_cm` ahead of `base_link` (in the direction of travel) and
    `lateral_cm` off the centre-line -- 3.18's swept corridor, the one rule
    the scan (`footprint_clearance()`) and the floor band
    (`floor_clearance()`) are both judged by. Ahead of the edge and within
    half the width plus `CORRIDOR_SIDE_MARGIN_CM`: its distance past the
    edge. Beside the body, only within the outline's own width: 0.0 (the
    body is on it). Anything else never stops a straight move (R6's
    stop-polygon froze the robot against a jamb): None. `geom`: the body's
    (`SafetyController.geometry`); the nominal Rover's when not given."""
    g = _NOMINAL_GEOMETRY if geom is None else geom
    half_len = g.half_len_cm
    half_wid = g.half_wid_cm
    if along_cm > half_len and lateral_cm <= half_wid + CORRIDOR_SIDE_MARGIN_CM:
        return along_cm - half_len
    if 0.0 < along_cm <= half_len and lateral_cm <= half_wid:
        return 0.0
    return None


def _corridor_rooms(along, lateral, geom: Optional[Geometry] = None):
    """`_corridor_room()` over arrays (3.141.E): the room for each point, inf
    where it never stops a straight move. The same products, differences
    and comparisons, so the same numbers; `tests/test_vet_cost_3141.py` pins
    the two equal."""
    g = _NOMINAL_GEOMETRY if geom is None else geom
    half_len = g.half_len_cm
    half_wid = g.half_wid_cm
    ahead = (along > half_len) & (lateral <= half_wid + CORRIDOR_SIDE_MARGIN_CM)
    beside = (0.0 < along) & (along <= half_len) & (lateral <= half_wid)
    return np.where(ahead, along - half_len, np.where(beside, 0.0, np.inf))


class _ScanPoints:
    """3.141.E: a scan's returns in the body frame, computed once for every
    vet stage that reads the same scan contents (`scan_points_cm()`'s exact
    Python arithmetic, so every later answer is the per-point loop's): the
    corridor, the turn guard, and the robot server's two vets of one tick
    (the wheel loop's and `/wheels`'). The last scan's contents are kept,
    read-only; a different scan (or lidar offset) replaces them. Only the key
    and the arrays are held, never the caller's scan."""

    _last = None                       # (key, (X, Y))

    @classmethod
    def of(cls, scan: dict, lidar_x_m: float) -> tuple:
        """`(X, Y)`: the points, in scan order, as read-only numpy arrays,
        the lidar `lidar_x_m` ahead of base_link (the body's). Keyed by the
        scan's contents and the offset every time (no identity shortcut: a
        scan changed in place must never get its old points)."""
        key = (scan["angle_min_deg"], scan["angle_increment_deg"], lidar_x_m,
               tuple(scan["ranges_m"]))   # a scan without them raises, as before
        last = cls._last
        if last is not None and last[0] == key:
            return last[1]
        a = np.array(list(scan_points_cm(scan, lidar_x_m)), dtype=float).reshape(-1, 2)
        xs, ys = a[:, 0].copy(), a[:, 1].copy()
        xs.setflags(write=False)
        ys.setflags(write=False)
        cls._last = (key, (xs, ys))    # one assignment: old or new, never half
        return xs, ys


class _PivotRows:
    """A scan's returns as `pivot_blocked()` looks at them, built once for
    all of `pivot_scale()`'s passes (3.141.B), in one numpy pass from the
    scan's exact body-frame points (3.141.E: `_ScanPoints`).

    Each return is rotated across the aged arc of `missed` radians (3.42: a
    real lidar's points are up to ~150 ms old and the body may have been
    turning since, so each point's bearing NOW lies on an arc between where
    the scan put it and that turn later). The rows are every `(x, y)` of
    those whose distance to the chassis rectangle now is within
    `PIVOT_NEAR_CM`, in scan order (point by point, the arc in order) -- the
    ones the per-point loop before 3.141 went on to look ahead for.

    `first_blocking(c, s)` answers one pass: the distance after the turn
    (cos `c`, sin `s`) of the first row in scan order that ends under
    `PIVOT_MARGIN_CM` AND closes, or None. The rotations are numpy's (the
    same IEEE products and differences as Python's); the distances are
    numpy's `hypot`, which may differ from `math.hypot` in the last bit, so
    they are a filter only, with `PIVOT_FILTER_SLACK_CM` to spare: every row
    it passes is decided in order by the exact expressions the loop used --
    its distance now (a row the loop would not have kept is skipped) and
    after -- so the first blocking row and its number are the loop's."""

    def __init__(self, scan: dict, missed: float, geom: Geometry):
        self.scan, self.missed = scan, missed
        arc = [missed * k / PIVOT_AGE_SAMPLES for k in range(PIVOT_AGE_SAMPLES + 1)] \
            if missed else [0.0]
        rots = [(math.cos(-a), math.sin(-a)) for a in arc]
        self._hl, self._hw = geom.half_len_cm, geom.half_wid_cm
        # A return farther from base_link than this cannot come within
        # PIVOT_NEAR_CM of the chassis at any rotation: never rotated.
        reach = PIVOT_NEAR_CM + math.hypot(self._hl, self._hw) + PIVOT_FILTER_SLACK_CM
        x0, y0 = _ScanPoints.of(scan, geom.lidar_x_m)
        keep = np.hypot(x0, y0) <= reach
        x0, y0 = x0[keep], y0[keep]
        # One column per point of the arc, so a row-major flatten is the
        # loop's order: point by point, the arc in order.
        if len(x0):
            xs = np.stack([ca * x0 - sa * y0 for ca, sa in rots], axis=1).ravel()
            ys = np.stack([sa * x0 + ca * y0 for ca, sa in rots], axis=1).ravel()
        else:
            xs = ys = np.zeros(0)
        nows = self._ndist(xs, ys)
        near = nows <= PIVOT_NEAR_CM + PIVOT_FILTER_SLACK_CM
        self._xs, self._ys, self._nows = xs[near], ys[near], nows[near]

    def _dist(self, x: float, y: float) -> float:
        return math.hypot(max(abs(x) - self._hl, 0.0), max(abs(y) - self._hw, 0.0))

    def _ndist(self, xs, ys):
        return np.hypot(np.maximum(np.abs(xs) - self._hl, 0.0),
                        np.maximum(np.abs(ys) - self._hw, 0.0))

    def first_blocking(self, c: float, s: float) -> Optional[float]:
        xs, ys, nows = self._xs, self._ys, self._nows
        if not len(xs):
            return None
        after = self._ndist(c * xs - s * ys, s * xs + c * ys)
        slack = PIVOT_FILTER_SLACK_CM
        for i in np.flatnonzero((after < PIVOT_MARGIN_CM + slack)
                                & (after < nows - 1e-6 + slack)).tolist():
            x, y = float(xs[i]), float(ys[i])
            now = self._dist(x, y)
            if now > PIVOT_NEAR_CM:
                continue
            after_i = self._dist(c * x - s * y, s * x + c * y)
            if after_i < PIVOT_MARGIN_CM and after_i < now - 1e-6:
                return after_i
        return None


def _parse_self_box(value) -> Optional[Tuple[float, float, float, float]]:
    """`self_box()`'s shape checks alone (four finite numbers, a real box);
    None for None or "". The outline check is `_self_box_inside()`."""
    if value is None or value == "":
        return None
    parts = value.split(",") if isinstance(value, str) else list(value)
    if len(parts) != 4:
        raise ValueError(f"a lidar self box is x_min,x_max,y_min,y_max in cm, got {value!r}")
    x0, x1, y0, y1 = (float(v) for v in parts)
    if not all(math.isfinite(v) for v in (x0, x1, y0, y1)) or not (x0 < x1 and y0 < y1):
        raise ValueError(f"a lidar self box needs x_min < x_max and y_min < y_max, got {value!r}")
    return (x0, x1, y0, y1)


def _self_box_inside(box, geom: "Geometry", value=None) -> None:
    """Raises ValueError unless `box` lies inside `geom`'s outline by
    `SELF_BOX_EDGE_MIN_CM` on every side and not ahead of its lidar."""
    value = box if value is None else value
    x0, x1, y0, y1 = box
    hl = geom.half_len_cm - SELF_BOX_EDGE_MIN_CM
    hw = geom.half_wid_cm - SELF_BOX_EDGE_MIN_CM
    if not (-hl <= x0 and x1 <= hl and -hw <= y0 and y1 <= hw):
        raise ValueError(f"the lidar self box {value!r} is not inside the chassis outline "
                         f"by {SELF_BOX_EDGE_MIN_CM} cm (x within +/-{hl:.2f}, y within +/-{hw:.2f})")
    if x1 > geom.lidar_x_m * 100.0:
        raise ValueError(f"the lidar self box {value!r} reaches ahead of the lidar "
                         f"(x_max must be <= {geom.lidar_x_m * 100.0:.1f} cm)")


def self_box(value, geom: Optional[Geometry] = None) -> Optional[Tuple[float, float, float, float]]:
    """3.218: `(x_min, x_max, y_min, y_max)` in cm, body frame (x ahead,
    y left), from a list or a "x0,x1,y0,y1" string; None for None or "".
    Raises ValueError unless it is a real box inside the chassis outline by
    `SELF_BOX_EDGE_MIN_CM` on every side, and not ahead of the lidar: the
    box is for what the lidar sees BEHIND it, so it can never mask the front
    half of the body (review, 3.218). `geom`: the body's outline and lidar
    (`SafetyController.geometry`); the nominal Rover's when not given."""
    box = _parse_self_box(value)
    if box is not None:
        _self_box_inside(box, _NOMINAL_GEOMETRY if geom is None else geom, value)
    return box
