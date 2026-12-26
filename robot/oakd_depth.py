# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/oakd_depth.py -- 3.222: the OAK-D Lite's stereo depth as the floor
band (3.74) and the drop block (3.159) on the real Rover.

The D500 scans at its own height and passes over a sock, a cable or a
stair edge. The simulator has published `get_depth_grid()["floor"]` and
`["drop"]` since 3.74 and 3.159; this driver publishes the same two blocks,
in the same shape, from a real depth frame, so `robot/safety.py` and
`robot/drop_guard.py` read the car exactly as they read the simulator. It
lives in the robot server, outside ROS (rule 3: a sensor that feeds a veto).

**Geometry** (`DepthGeometry`, pure numpy). Each depth pixel is put in the
body frame by the measured mounting (`Mount`: the lens's height above the
floor, its pitch, how far ahead of the chassis centre it sits, any sideways
offset). A point's height says what it is: floor within a tolerance of the
floor plane, a thing above it (up to the robot's own height), a drop below
it. Per column (96 over the camera's 73 degrees, as the simulator's):

* **floor band**: the nearest thing at a horizontal range from the lens in
  [`min_range_cm`, `max_range_cm`], at the bearing it lay at. It takes the
  `min_points`-th nearest point of the column, so one speckle is not a
  sock. A thing nearer than `min_range_cm`, or a column whose floor region
  returned too little (a dropout, or a thing inside the stereo's MinZ,
  where it returns nothing) is UNUSABLE; nothing found over enough seen
  floor is NO_TARGET.
* **drop block**: the column's pixel rows walked outward along the floor,
  from the first row that sees floor to its own farthest (at most
  `DROP_WALK_CM`), less the stereo's blind wedge (amendment 7: floor whose
  match in the left image falls past its edge never returns; unseen, never
  an edge). Floor runs on while rows read floor and through speckle; it
  ends at a run of non-floor rows covering `end_cm` with few floor pixels
  in it: a thing (`kind: thing`), points below the floor (`kind: edge`),
  or mostly no return (unseen floor: NO_TARGET, floor to the row before).
  Each zone carries its own `near_cm` / `far_cm`; a column with no floor
  row before its end is UNUSABLE.

**Cost** (3.222 amendment 2). Floor, thing and below are each an interval
of depth along a pixel's fixed ray, so their bounds are whole millimetres
found at build, and a frame is classified by integer compares; floats are
made only for the things. `tests/oakd_geometry_reference.py` holds the
answers to the geometry K6/K7 were first measured with.

**Freshness.** A frame older than `STALE_S` gives both blocks with every
zone UNUSABLE, never no block: a missing `drop` block switches the drop
guard off (`no_drop_sensor`), an unusable one keeps it on, and its memory
-- floor never seen is never clear -- stops a forward move at the end of
remembered floor (3.222 design, K5).

depthai is imported only by `OakdSource`: the suite never needs it.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass, replace
from typing import Callable, Optional, Tuple

import numpy as np

from robot.interface import ZONE_NO_TARGET, ZONE_RANGE, ZONE_UNUSABLE

logger = logging.getLogger(__name__)

# The simulator's band (sim/mock_robot.py FLOOR_BAND_*, DROP_*): the same
# columns and reach, so the safety layer's numbers mean the same thing.
COLS = 96
FOV_DEG = 73.0              # the OV7251 pair's horizontal field
MIN_RANGE_CM = 20.0         # MinZ at extended disparity, rounded up
MAX_RANGE_CM = 150.0
DROP_FAR_CM = 100.0
# 3.222 amendment 7: how far out each drop column is walked. The guard
# follows the corridor RUN_CM (60) past the bumper, 63 cm from the lens and
# ~65 at its side; past ~70 a column is a row or two a centimetre and an
# edge read there is remembered (edges are sticky) before it is seen again
# nearer, where it is seen better.
DROP_WALK_CM = 70.0
# 3.249: drop evidence (a point below the floor plane: the floor is missing
# where its ray crossed the plane) is looked for out to this crossing range.
EVIDENCE_FAR_CM = 200.0
DROP_MODES = ("on", "off", "evidence")   # ROBOT_DEPTH_DROP (env only)
# 3.249 (review): an evidence frame with returns on less than this share of
# its pixels is a camera that cannot see (a covered lens), not "no drop".
BLIND_SHARE = 0.02
ALIGNS = ("right", "rectified_right")   # OakdSource(align=): 3.222 amendment 5


def check_depth_setting(decimation, align) -> None:
    """Refuse a decimation or align the driver cannot honour, before any
    device opens. Decimation 2 with `right` was the default until amendment
    5's review: depthai sends full-size frames there against halved
    intrinsics, so every frame was refused and the band never read."""
    if decimation not in (1, 2):
        raise ValueError(f"depth decimation {decimation!r}: 1 or 2")
    if align not in ALIGNS:
        raise ValueError(f"depth align {align!r}: one of {sorted(ALIGNS)}")
    if decimation == 2 and align == "right":
        raise ValueError("depth decimation 2 needs align rectified_right: aligned to the "
                         "right camera depthai sends full-size frames (3.222 amendment 5)")

STALE_S = 0.5               # K5: unusable within 0.5 s
REOPEN_S = 2.0
STALL_S = 2.0               # nothing from an open device this long: reopen it
BAD_FRAMES = 10             # unusable frames in a row: reopen

_FLOOR, _THING, _BELOW, _NONE = 0, 1, 2, 3
_U16 = 65535


def _bounds(conds, keep=None):
    """Whole-millimetre bounds [lo, hi] of depth d (mm, z = d / 10 cm)
    where every condition `alpha + beta * z >= 0` (`> 0` when strict)
    holds, per pixel; an empty interval is (1, 0). `keep` False: empty."""
    shape = np.broadcast(*[np.asarray(b) for _, b, _ in conds]).shape
    lo = np.ones(shape)
    hi = np.full(shape, float(_U16))
    for alpha, beta, strict in conds:
        beta = np.broadcast_to(np.asarray(beta, dtype=np.float64), shape)
        with np.errstate(divide="ignore", invalid="ignore"):
            edge = -10.0 * alpha / beta                     # mm where it turns
        up, down, flat = beta > 0, beta < 0, beta == 0
        if strict:
            lo = np.where(up, np.maximum(lo, np.floor(edge) + 1), lo)
            hi = np.where(down, np.minimum(hi, np.ceil(edge) - 1), hi)
            dead = flat & (alpha <= 0)
        else:
            lo = np.where(up, np.maximum(lo, np.ceil(edge)), lo)
            hi = np.where(down, np.minimum(hi, np.floor(edge)), hi)
            dead = flat & (alpha < 0)
        lo = np.where(dead, _U16 + 1.0, lo)
    if keep is not None:
        lo = np.where(keep, lo, _U16 + 1.0)
    empty = ~(lo <= hi) | (lo > _U16) | (hi < 1)
    lo = np.where(empty, 1, np.clip(lo, 1, _U16)).astype(np.uint16)
    hi = np.where(empty, 0, np.clip(hi, 0, _U16)).astype(np.uint16)
    return lo, hi


@dataclass(frozen=True)
class Mount:
    """Where the lens is on the body (3.222: measured by the user with a
    tape, 2026-11-26). `pitch_deg` is DOWN-positive; `lateral_cm` is to the
    RIGHT of the centreline (the body's clockwise-positive side)."""
    height_cm: float = 14.0
    pitch_deg: float = 0.0
    x_cm: float = 9.5
    lateral_cm: float = 0.0

    def __post_init__(self):
        # Refused where it is built, so a bad setting fails start-up rather
        # than the reader retrying it for ever (review).
        if not (all(math.isfinite(v) for v in (self.height_cm, self.pitch_deg,
                                               self.x_cm, self.lateral_cm))
                and self.height_cm > 0 and abs(self.pitch_deg) < 80):
            raise ValueError(f"unusable depth mount: {self!r}")


@dataclass(frozen=True)
class Intrinsics:
    """The depth frame's pinhole model, in pixels, at its own resolution.
    `baseline_cm`: the stereo pair's, the other camera to the LEFT of the
    one the depth is aligned to (3.222 amendment 7); 0 models no blind
    wedge (a synthetic frame)."""
    width: int
    height: int
    fx: float
    fy: float
    cx: float
    cy: float
    baseline_cm: float = 0.0


@dataclass(frozen=True)
class Tuning:
    floor_tol_cm: float = 1.5       # floor within this of the plane ...
    tol_per_m_cm: float = 1.0       # ... widened by this per metre of range
    drop_cm: float = 4.0            # below the plane by this: a drop
    max_height_cm: float = 40.0     # above this the robot passes under
    min_points: int = 4             # a thing needs this many points
    min_seen: float = 0.5           # share of a column's floor pixels returned
    stride: int = 2                 # every n-th pixel, both ways
    # Amendment 7: floor whose match in the left image would fall within
    # this share of the image's width of its right edge is out of the
    # stereo's view (fitted on the board's frames, 2026-11-29).
    wedge_margin: float = 0.05
    # Amendment 7: floor ends only at non-floor rows covering this much range.
    end_cm: float = 4.0
    # ... and whose returned pixels read floor no more than this share.
    end_floor: float = 0.2
    # 3.249: a point this far below the floor plane is drop evidence ...
    evidence_cm: float = 4.0       # amendment 1: picked by E1's re-run (run 3)
    # ... once this many such pixels in a column cross the plane within
    # `max(evidence_span_cm, 2 row steps)` of the nearest of them, and they
    # are at least `evidence_share` of the returned pixels crossing there
    # (amendment 1: scattered mismatches never reach half; past a lip almost
    # every returned pixel reads below).
    evidence_points: int = 4
    evidence_span_cm: float = 5.0
    evidence_share: float = 0.5


def unusable_blocks(mount: Mount, cols: int = COLS, fov_deg: float = FOV_DEG,
                    near_cm: float = MIN_RANGE_CM, max_range_cm: float = MAX_RANGE_CM,
                    far_cm: float = DROP_WALK_CM, drop: str = "on") -> dict:
    """Both blocks, every zone unusable: what a stale camera publishes.
    `drop` "evidence" (3.249): the drop block is the evidence block (its
    `mode`, its reach); unusable there is no evidence, never a drop."""
    zones = lambda: [{"status": ZONE_UNUSABLE, "distance_cm": None} for _ in range(cols)]  # noqa: E731
    if drop == "evidence":
        return {
            "floor": unusable_blocks(mount, cols, fov_deg, near_cm, max_range_cm, far_cm)["floor"],
            "drop": {"mode": "evidence", "cols": cols, "fov_deg": fov_deg, "pan_deg": 0.0,
                     "origin_x_cm": mount.x_cm, "near_cm": near_cm,
                     "far_cm": EVIDENCE_FAR_CM, "zones": zones()},
        }
    return {
        "floor": {"cols": cols, "fov_deg": fov_deg, "pan_deg": 0.0,
                  "origin_x_cm": mount.x_cm, "min_range_cm": MIN_RANGE_CM,
                  "max_range_cm": max_range_cm, "zones": zones()},
        "drop": {"cols": cols, "fov_deg": fov_deg, "pan_deg": 0.0,
                 "origin_x_cm": mount.x_cm, "near_cm": near_cm, "far_cm": far_cm,
                 "zones": zones()},
    }


def column_reach(floor_col, floor_range, down, cols):
    """The floor band's reach, and which columns see floor out to it (3.222
    amendment 4), plus the drop block's (unchanged). `floor_col` /
    `floor_range`: each pixel's band column and where its ray meets the
    floor; `down`: the pixels whose ray does, inside the band's field. A
    column's farthest floor is side-limited when it lies on the image's left
    or right edge (the field, not the image's top or the horizon, stops it).
    The band's reach is the nearest of the top-limited columns' farthest
    floor (the worst column's if none is), capped at 150; a column short of
    it may read a thing but never clear. The drop's `far_cm` stays the
    worst column's farthest floor, capped at 100: its memory marks floor to
    `far_cm` along every column it calls clear, and a side-limited corridor
    column read unusable would leave its ring unseen (review).
    Returns (max_range_cm, far_cm, band_full)."""
    lasts = np.full(cols, -np.inf)
    np.maximum.at(lasts, floor_col[down], floor_range[down])
    edge = np.zeros(down.shape, dtype=bool)
    edge[:, 0] = edge[:, -1] = True
    edge &= down
    lasts_edge = np.full(cols, -np.inf)
    np.maximum.at(lasts_edge, floor_col[edge], floor_range[edge])
    seen = np.isfinite(lasts)
    worst = float(lasts[seen].min()) if seen.any() else 0.0
    top = seen & (lasts_edge < lasts)
    reach = float(lasts[top].min()) if top.any() else worst
    max_range = min(MAX_RANGE_CM, reach)
    return max_range, min(DROP_FAR_CM, worst), lasts >= max_range - 1e-6


def decimated(intr: Intrinsics, n: int) -> Intrinsics:
    """The intrinsics of every n-th pixel both ways from (0, 0): pixel i of
    the decimated frame is pixel n*i of the full one, so the ray through it
    is (n*i - cx) / fx = (i - cx/n) / (fx/n)."""
    if n <= 1:
        return intr
    return Intrinsics(width=-(-intr.width // n), height=-(-intr.height // n),
                      fx=intr.fx / n, fy=intr.fy / n, cx=intr.cx / n, cy=intr.cy / n,
                      baseline_cm=intr.baseline_cm)


class DepthGeometry:
    """Depth frame (millimetres, 0 = no return) -> the two blocks. Built once
    per intrinsics: every pixel's ray, and where it meets the floor, are
    fixed by the mounting."""

    def __init__(self, intr: Intrinsics, mount: Mount = Mount(),
                 tuning: Tuning = Tuning(), cols: int = COLS, fov_deg: float = FOV_DEG):
        self.intr, self.mount, self.tuning = intr, mount, tuning
        self.cols, self.fov_deg = cols, fov_deg
        s = max(1, int(tuning.stride))
        u = np.arange(0, intr.width, s, dtype=np.float32)
        v = np.arange(0, intr.height, s, dtype=np.float32)
        self._s = s
        self._rows = v.astype(np.int32)
        uu, vv = np.meshgrid(u, v)
        self._xn = (uu - intr.cx) / intr.fx               # right, per unit depth
        self._yn = (vv - intr.cy) / intr.fy               # down, per unit depth
        th = math.radians(mount.pitch_deg)
        self._c, self._sn = math.cos(th), math.sin(th)
        # Per unit depth: forward and up in the body frame.
        self._fwd = self._c - self._yn * self._sn
        self._up = -self._sn - self._yn * self._c
        # Range per unit depth, for the tolerance, when the lens is centred
        # (one multiply a pixel; review: the forward distance is tighter
        # than designed at the field's edges).
        self._rng_per_z = np.hypot(self._fwd, self._xn)
        # Where each ray meets the floor (rays at or above the horizon never do).
        down = self._up < -1e-6
        t = np.where(down, mount.height_cm / np.where(down, -self._up, 1.0), np.inf)
        ff = t * self._fwd
        fr = t * self._xn + mount.lateral_cm
        self._floor_range = np.where(down, np.hypot(ff, fr), np.inf)
        self._floor_col = np.where(down, self._col_of(np.degrees(np.arctan2(fr, ff))), -1)
        down = down & (self._floor_col >= 0)        # inside the band's field
        # Amendment 7: the stereo's blind wedge. The depth is aligned to the
        # right camera; floor near on its right has its match in the left
        # image past that image's right edge (disparity fx * B / z), so it
        # never returns, on any floor. It is unseen, never an edge.
        self._blind = self._wedge(uu, t, down)
        # The floor seen nearest: the drop block's `near_cm` and where the
        # band's floor region starts.
        # The worst column's (review): a column at the field's edge first sees
        # floor further out than the centre's (range f / cos b), and the
        # drop memory marks floor from `near_cm` along every column.
        firsts = np.full(cols, np.inf)
        np.minimum.at(firsts, self._floor_col[down], self._floor_range[down])
        firsts = firsts[np.isfinite(firsts)]
        self.near_cm = float(max(MIN_RANGE_CM, firsts.max())) if firsts.size else MIN_RANGE_CM
        # And the farthest (review): a camera pitched down sees no floor past
        # its top ray, so neither block may claim floor, or clear, past it.
        self.max_range_cm, self.far_cm, self._band_full = \
            column_reach(self._floor_col, self._floor_range, down, cols)
        # Amendment 7: no column is walked past `DROP_WALK_CM`, the worst
        # included, so the block's far (the worst column's) is capped there.
        self.far_cm = min(self.far_cm, DROP_WALK_CM)
        region = down & (self._floor_range >= self.near_cm) & (self._floor_range <= self.max_range_cm)
        self._region = region
        self._region_count = np.bincount(self._floor_col[region].ravel(), minlength=cols)[:cols]
        # The drop walk: per column, its floor rows outward (bottom up),
        # within [near, far], as one padded matrix of row indices so a frame
        # is walked in a few array operations (3.222 C: a loop per column
        # cost 23 ms a frame on the Jetson).
        # Amendment 7: each column walks out to its own farthest floor (capped
        # at `DROP_WALK_CM`), not the worst column's, and only where the
        # stereo can see: its blind rows are left out, so a column on the
        # wedge starts where its view of the floor does.
        walk = (down & ~self._blind & (self._floor_range >= self.near_cm - 1e-6)
                & (self._floor_range <= DROP_WALK_CM))
        self._walk = walk
        self._nrows = n = len(self._rows)
        key = self._floor_col * n + np.arange(n)[:, None]
        self._walk_keys = key[walk]
        size = cols * n
        total = np.bincount(self._walk_keys, minlength=size)[:size].reshape(cols, n)
        rng = np.bincount(self._walk_keys, weights=self._floor_range[walk],
                          minlength=size)[:size].reshape(cols, n)
        with np.errstate(invalid="ignore", divide="ignore"):
            walk_range = rng / total
        outward = [np.nonzero(total[k] > 0)[0][::-1] for k in range(cols)]
        # At least two: a walk of one row (a degenerate mount) must not
        # leave nothing to pair (review: argmax of an empty axis raised).
        width = max(2, max(len(o) for o in outward))
        # Padding points at row `n`, a row that always reads floor, so it
        # never ends a walk: a lone last row does not end the floor (review).
        self._order = np.full((cols, width), n, dtype=np.intp)
        for k, o in enumerate(outward):
            self._order[k, :len(o)] = o
        self._has_rows = np.array([len(o) > 0 for o in outward])
        self._walk_rows = np.array([len(o) for o in outward])
        # Each column's own reach: its first and last walked floor.
        lo = np.where(total > 0, walk_range, np.inf).min(axis=1)
        hi = np.where(total > 0, walk_range, -np.inf).max(axis=1)
        self.col_near = [round(float(v), 1) if np.isfinite(v) else None for v in lo]
        self.col_far = [round(float(v), 1) if np.isfinite(v) else None for v in hi]
        self._walk_total = total
        self._order_range = np.take_along_axis(
            np.concatenate([walk_range, np.full((cols, 1), np.nan)], axis=1), self._order, axis=1)
        self._build_bounds()
        # Where each walk row sits in the outward matrix, so a frame's counts
        # are scattered there once (amendment 7: the walks are longer).
        inv = np.full(cols * (n + 1), -1, dtype=np.int64)
        inv[(np.arange(cols)[:, None] * (n + 1) + self._order).ravel()] = np.arange(cols * width)
        self._ukey_pos = inv[(self._ukeys // n) * (n + 1) + self._ukeys % n]
        self._build_evidence()

    def _build_evidence(self) -> None:
        """3.249: the pixels that can carry drop evidence and their bounds.
        A point more than `evidence_cm` below the floor plane was reached
        through the plane, so the floor is missing where the pixel's ray
        crosses it: `_floor_range`, fixed by the pixel whatever the depth
        read. Eligible: rays that meet the floor inside the band's field at a
        crossing in [MIN_RANGE_CM, EVIDENCE_FAR_CM]. A pixel with no return,
        or one at the floor, says nothing (M3)."""
        tn, H = self.tuning, float(self.mount.height_cm)
        fr = self._floor_range
        ok = (self._floor_col >= 0) & np.isfinite(fr) & (fr >= MIN_RANGE_CM) & (fr <= EVIDENCE_FAR_CM)
        lo, hi = _bounds([(-(H + float(tn.evidence_cm)), -self._up.astype(np.float64), True)], ok)
        idx = np.flatnonzero((lo <= hi).ravel())
        col = self._floor_col.ravel()[idx].astype(np.int64)
        rng = fr.ravel()[idx].astype(np.float64)
        # Amendment 1: sorted once by (column, crossing); a frame gathers in
        # this order, so each candidate's window is a fixed index range.
        order = np.lexsort((rng, col))
        idx, col, rng = idx[order], col[order], rng[order]
        self._ev_idx = idx
        self._ev_lo, self._ev_hi = lo.ravel()[idx], hi.ravel()[idx]
        self._ev_col, self._ev_rng = col, rng
        # A row step at a crossing c (stride s, a lens H up): ~(c^2 + H^2) s / (H fy).
        step = (rng ** 2 + H * H) * self._s / (H * float(self.intr.fy))
        span = np.maximum(float(tn.evidence_span_cm), 2.0 * step)
        # The window's end: the first pixel past c + span, or the column's end.
        key = col * 10000.0 + rng
        self._ev_end = np.searchsorted(key, key + span, side="right")

    def evidence(self, depth_mm: np.ndarray) -> dict:
        """3.249: one frame's drop block in evidence mode. Per column, the
        nearest crossing c at which `evidence_points` below pixels, and at
        least `evidence_share` of the returned pixels, cross the floor plane
        within [c, c + span] (amendment 1): `ZONE_RANGE`,
        `kind: edge`, `below: true`, `distance_cm` that crossing (the lip, or
        up to a row step past it). No such cluster: `ZONE_NO_TARGET`, which
        here means no evidence, never floor seen."""
        d = self._strided(depth_mm)
        return self._evidence(d)

    def _evidence(self, d) -> dict:
        dv = d[self._ev_idx]
        below = (dv >= self._ev_lo) & (dv <= self._ev_hi)
        found = {}
        if below.any():
            tn = self.tuning
            cb = np.concatenate([[0], np.cumsum(below)])
            cr = np.concatenate([[0], np.cumsum(dv > 0)])
            i = np.flatnonzero(below)
            e = self._ev_end[i]
            nb, nr = cb[e] - cb[i], cr[e] - cr[i]
            good = (nb >= max(1, int(tn.evidence_points))) & (nb >= float(tn.evidence_share) * nr)
            gi = i[good]
            if gi.size:
                # Sorted by (column, crossing): each column's first is its nearest.
                cols_u, first = np.unique(self._ev_col[gi], return_index=True)
                for c, j in zip(cols_u.tolist(), gi[first].tolist()):
                    found[c] = round(float(self._ev_rng[j]), 1)
        # A frame where almost nothing returned anywhere is a camera that
        # cannot see (a covered lens: fresh frames of zeros), every zone
        # unusable, which the guard reads as blind (review). Judged on the
        # whole frame, not the floor: a featureless floor that returns
        # nothing, under walls that do, is unseen floor and no veto (third
        # review: a per-column rule refused every move on plain tile).
        blind = float(np.count_nonzero(d)) < BLIND_SHARE * d.size
        zones = []
        for c in range(self.cols):
            if blind:
                zones.append({"status": ZONE_UNUSABLE, "distance_cm": None})
            elif c in found:
                zones.append({"status": ZONE_RANGE, "distance_cm": found[c], "kind": "edge",
                              "below": True})
            else:
                zones.append({"status": ZONE_NO_TARGET, "distance_cm": None})
        return {"mode": "evidence", "cols": self.cols, "fov_deg": self.fov_deg, "pan_deg": 0.0,
                "origin_x_cm": self.mount.x_cm, "near_cm": round(self.near_cm, 1),
                "far_cm": EVIDENCE_FAR_CM, "zones": zones}

    def _build_bounds(self) -> None:
        """Amendment 2: each class is an interval of depth along a pixel's
        fixed ray, so its bounds are found once, in whole millimetres (the
        frame's own unit), and a frame is classified by integer compares.
        Along a ray at depth z (cm): height h = H + u z; the tolerance
        a + c z, on the range from the LENS, z * |(fwd, right)| (the
        2026-11-27 geometry used the range from the centreline beside an
        offset lens: within 0.01 x `lateral_cm` cm of tolerance)."""
        tn, m = self.tuning, self.mount
        H = float(m.height_cm)
        u = self._up.astype(np.float64)
        a = float(tn.floor_tol_cm)
        c = float(tn.tol_per_m_cm) * 0.01 * self._rng_per_z.astype(np.float64)
        M, D = float(tn.max_height_cm), float(tn.drop_cm)
        ahead = self._fwd > 0
        # floor: tol - h >= 0 and tol + h >= 0
        floor = _bounds([((a - H), (c - u), False), ((H + a), (u + c), False)])
        # thing: h - tol > 0, M - h >= 0, and ahead of the lens
        thing = _bounds([((H - a), (u - c), True), ((M - H), -u, False)], ahead)
        # below: -D - h > 0
        below = _bounds([(-(H + D), -u, True)])
        flat = lambda b: (b[0].ravel(), b[1].ravel())  # noqa: E731
        self._thing_lo, self._thing_hi = flat(thing)
        w = np.flatnonzero(self._walk.ravel())
        keymap = np.full(self._walk.size, -1, dtype=np.int64)
        keymap[w] = self._walk_keys
        self._walk_idx = w
        # Counted on the (column, row)s the walk has, compactly, then
        # scattered back.
        self._ukeys, cid = np.unique(keymap[w], return_inverse=True)
        self._walk_cid6 = cid.ravel() * 6
        self._u_total = self._walk_total.ravel()[self._ukeys]
        cidmap = np.full(self._walk.size, -1, dtype=np.int64)
        cidmap[w] = cid.ravel()
        self._cidmap = cidmap                 # a thing pixel's walk row (-1: none)
        self._wb = [(lo[w], hi[w]) for lo, hi in map(flat, (floor, thing, below))]
        self._region_idx = np.flatnonzero(self._region.ravel())
        self._region_col = self._floor_col.ravel()[self._region_idx]
        # Off a centred lens a pixel's bearing does not depend on its depth.
        if m.lateral_cm == 0:
            bear = np.degrees(np.arctan2(self._xn, self._fwd)).astype(np.float32)
            self._bear = bear.ravel()
            self._bear_col = self._col_of(bear).ravel()
        else:
            self._bear = self._bear_col = None
        self._xn_f, self._fwd_f = self._xn.ravel(), self._fwd.ravel()
        self._rpz_f = self._rng_per_z.ravel()

    def _wedge(self, u, depth_cm, down):
        """The pixels whose floor the stereo cannot see (amendment 7): its
        match in the left image, u + fx * B / z, within `wedge_margin` of
        that image's right edge or past it. None without a baseline."""
        b = float(self.intr.baseline_cm or 0.0)
        if b <= 0:
            return np.zeros(down.shape, dtype=bool)
        with np.errstate(divide="ignore", invalid="ignore"):
            disparity = np.where(down, self.intr.fx * b / np.where(down, depth_cm, 1.0), 0.0)
        edge = (1.0 - float(self.tuning.wedge_margin)) * self.intr.width
        return down & (u + disparity > edge)

    def _col_of(self, bearing_deg):
        col = np.floor((bearing_deg + self.fov_deg / 2.0) / self.fov_deg * self.cols).astype(np.int32)
        return np.where((col >= 0) & (col < self.cols), col, -1)

    def _strided(self, depth_mm: np.ndarray) -> np.ndarray:
        s = self._s
        d = depth_mm[::s, ::s]
        if d.shape != self._xn.shape:
            raise ValueError(f"depth frame {depth_mm.shape} is not {self.intr.height}x{self.intr.width}")
        if d.dtype != np.uint16:
            # The bounds are whole millimetres of the device's uint16; a cast
            # would wrap or truncate another source's values (review).
            raise ValueError(f"depth frame dtype {d.dtype} is not uint16 millimetres")
        return np.ascontiguousarray(d).ravel()

    def blocks(self, depth_mm: np.ndarray, drop: str = "on") -> dict:
        """One frame's `floor` and `drop` blocks. `drop` (3.249): "on" the
        drop walk (3.159 / 3.222), "evidence" the evidence block, "off" none."""
        d = self._strided(depth_mm)
        # The things, over the whole frame; floats only for them.
        t_idx = np.flatnonzero((d >= self._thing_lo) & (d <= self._thing_hi))
        z = d[t_idx].astype(np.float32) * np.float32(0.1)
        if self._bear is not None:
            t_rng = z * self._rpz_f[t_idx]
            t_bear, t_col = self._bear[t_idx], self._bear_col[t_idx]
        else:
            right = z * self._xn_f[t_idx] + np.float32(self.mount.lateral_cm)
            f = z * self._fwd_f[t_idx]
            t_rng = np.hypot(f, right)
            t_bear = np.degrees(np.arctan2(right, f))
            t_col = self._col_of(t_bear)
        seen = np.bincount(self._region_col, weights=d[self._region_idx] > 0,
                           minlength=self.cols)[:self.cols]
        out = {"floor": self._band(seen, t_col, t_rng, t_bear)}
        if drop == "on":
            out["drop"] = self._drop(d, t_idx, t_rng)
        elif drop == "evidence":
            out["drop"] = self._evidence(d)
        return out

    # -- the floor band -------------------------------------------------------

    def _band(self, seen, col, t_rng, t_bear) -> dict:
        tn, cols = self.tuning, self.cols
        inside = col >= 0
        near_thing = inside & (t_rng < MIN_RANGE_CM)
        in_band = inside & (t_rng >= MIN_RANGE_CM) & (t_rng <= self.max_range_cm)
        too_near = np.bincount(col[near_thing], minlength=cols)[:cols]
        c_in, r_in, b_in = col[in_band], t_rng[in_band], t_bear[in_band]
        order = np.lexsort((r_in, c_in))
        c_in, r_in, b_in = c_in[order], r_in[order], b_in[order]
        starts = np.searchsorted(c_in, np.arange(cols))
        counts = np.bincount(c_in, minlength=cols)[:cols]
        k = max(1, int(tn.min_points))
        enough = seen >= tn.min_seen * self._region_count
        zones = []
        for i in range(cols):
            if too_near[i] >= k:
                zones.append({"status": ZONE_UNUSABLE, "distance_cm": None})
            elif counts[i] >= k:
                j = starts[i] + k - 1
                zones.append({"status": ZONE_RANGE, "distance_cm": round(float(r_in[j]), 1),
                              "bearing_deg": round(float(b_in[j]), 3) + 0.0})
            elif self._region_count[i] and enough[i] and self._band_full[i]:
                zones.append({"status": ZONE_NO_TARGET, "distance_cm": None})
            else:
                zones.append({"status": ZONE_UNUSABLE, "distance_cm": None})
        return {"cols": cols, "fov_deg": self.fov_deg, "pan_deg": 0.0,
                "origin_x_cm": self.mount.x_cm, "min_range_cm": MIN_RANGE_CM,
                "max_range_cm": round(self.max_range_cm, 1), "zones": zones,
                # 3.431: where the lowest ray meets the floor (the worst
                # column); a thing nearer may sit under it, unseen.
                "floor_from_cm": round(self.near_cm, 1)}

    # -- the drop block -------------------------------------------------------

    def _counts(self, d, t_idx, t_rng):
        """Per walk row (`_ukeys`): its label and its pixel counts."""
        dw = d[self._walk_idx]
        (flo, fhi), (tlo, thi), (blo, bhi) = self._wb
        # One code a walk pixel, one count. Floor and below can both hold
        # far out, where the tolerance passes the drop threshold; a thing is
        # neither. 0 no return, 1 other, 2 floor, 3 thing, 4 below, 5 both.
        code = (dw > 0).view(np.int8) + ((dw >= flo) & (dw <= fhi)).view(np.int8)
        code += ((dw >= tlo) & (dw <= thi)).view(np.int8) * np.int8(2)
        code += ((dw >= blo) & (dw <= bhi)).view(np.int8) * np.int8(3)
        u = self._ukeys.size
        c = np.bincount(self._walk_cid6 + code, minlength=u * 6)[:u * 6].reshape(u, 6)
        n_valid = self._u_total - c[:, 0]
        n_floor, n_thing, n_below = c[:, 2] + c[:, 5], c[:, 3], c[:, 4] + c[:, 5]
        # The things' ranges, summed per walk row.
        cid = self._cidmap[t_idx]
        on = cid >= 0
        rng_u = np.bincount(cid[on], weights=t_rng[on], minlength=u)[:u]
        # A row's label: no return over half of it -> none; else the most
        # common of floor, thing, below; a returned row that is none of the
        # three (between the tolerance and the drop threshold) is floor.
        label = self._row_labels(n_valid, n_floor, n_thing, n_below, self._u_total)
        return label, n_floor, n_thing, n_below, n_valid, rng_u

    def row_labels(self, depth_mm: np.ndarray) -> np.ndarray:
        """Each (column, image row)'s label, floor where the walk has none:
        the per-pixel classification the frozen reference checks."""
        d = np.ascontiguousarray(depth_mm[::self._s, ::self._s]).ravel()
        t_idx = np.flatnonzero((d >= self._thing_lo) & (d <= self._thing_hi))
        label = np.full(self.cols * self._nrows, _FLOOR, dtype=np.int8)
        label[self._ukeys] = self._counts(d, t_idx, np.zeros(t_idx.size))[0]
        return label.reshape(self.cols, self._nrows)

    def _outward(self, per_row: np.ndarray, fill) -> np.ndarray:
        """A (column, image row) matrix in walk order, `fill` past a walk."""
        pad = np.full((self.cols, 1), fill, dtype=per_row.dtype)
        return np.take_along_axis(np.concatenate([per_row, pad], axis=1), self._order, axis=1)

    def _drop(self, d, t_idx, t_rng) -> dict:
        label, n_floor, n_thing, n_below, n_valid, rng_u = self._counts(d, t_idx, t_rng)
        shape = self._order.shape
        pos = self._ukey_pos
        lab = np.full(shape[0] * shape[1], _FLOOR, dtype=np.int8)
        lab[pos] = label
        px = np.zeros((6, shape[0] * shape[1]))   # floor, below, returned, all; things, their range
        px[:, pos] = (n_floor, n_below, n_valid, self._u_total, n_thing, rng_u)
        px = px.reshape(6, *shape)
        return self._walk_labels(lab.reshape(shape), px[4], px[5], px[:4])

    @staticmethod
    def _row_labels(n_valid, n_floor, n_thing, n_below, total):
        """Each (column, row): none, floor, thing or below."""
        # The commonest; a tie goes to the first of floor, thing, below
        # (argmax's order, as the 2026-11-27 geometry), and no count at all
        # is floor.
        label = np.full(n_floor.shape, _FLOOR, dtype=np.int8)
        label[(n_thing > n_floor) & (n_thing >= n_below)] = _THING
        label[(n_below > n_floor) & (n_below > n_thing)] = _BELOW
        label[n_valid * 2 < total] = _NONE
        return label

    def _walk_labels(self, lab, n_thing, thing_rng, px) -> dict:
        """The drop block from the walk's labels, each column outward (rows
        in `_order`'s order, padding floor): `n_thing` / `thing_rng` its
        things and their summed range, `px` its floor, below, returned and
        all pixels.

        Floor ends at a run of rows that are not floor, at least two of them
        and covering at least `end_cm` of range (3.222 amendment 7: a column
        is a few pixels wide, so one pixel flips a row; two thin rows in a
        row were speckle on a real floor). A shorter run is speckle: the
        floor runs on through it. A short run first is a column whose view
        starts at its first floor row (its own `near_cm`); a short run last,
        one whose floor is seen to the row before it (its own `far_cm`).
        And over the run's returned pixels at most `end_floor` may read floor:
        past a real lip none does, while a glossy floor's reflection reads
        below beside the floor it is seen in. A run is judged on its pixels
        together: mostly unreturned, it is unseen floor (M3), never a lip;
        else an edge if below is at least as many as the rest of the returned
        pixels that are not floor (anything above the plane, counted as a
        thing; a tie is an edge: `below * 2 >= returned - floor`), else a
        thing."""
        cols = self.cols
        # Cumulative pixel counts outward, so a run's are two lookups each.
        px = np.asarray(px, dtype=np.float64)
        cum = np.concatenate([np.zeros((px.shape[0], cols, 1)), np.cumsum(px, axis=2)], axis=2)
        rng = self._order_range
        width = lab.shape[1]
        nonfloor = lab != _FLOOR
        pos = np.broadcast_to(np.arange(width), lab.shape)
        # Per row: the first floor row at or after it (`width`: none).
        nxt = np.minimum.accumulate(np.where(nonfloor, width, pos)[:, ::-1], axis=1)[:, ::-1]
        first = nonfloor & np.concatenate([np.ones((cols, 1), bool), ~nonfloor[:, :-1]], axis=1)
        last = np.clip(nxt - 1, 0, width - 1)
        span = np.take_along_axis(rng, last, axis=1) - rng
        run_f, run_b, run_v, run_all = (np.take_along_axis(cum, (last + 1)[None], axis=2)
                                        - cum[:, :, :-1])
        clean = run_f <= float(self.tuning.end_floor) * run_v
        ends = first & (last > pos) & (span >= float(self.tuning.end_cm) - 1e-6)
        found = ends.any(axis=1)
        e = np.argmax(ends, axis=1)
        at = (np.arange(cols), e)
        # A run mostly unreturned is unseen (M3), else the commoner of below
        # (an edge) and thing among its returned pixels that are not floor.
        # A long run with floor among it (a reflection beside the floor, or a
        # lip crossing the column at a slant) is not walked through: the
        # floor is seen to the row before it, the run unseen (review).
        unseen = (run_v[at] * 2 < run_all[at]) | ~clean[at]
        unseen_to = np.round(np.take_along_axis(rng, last, axis=1)[at], 1).tolist()
        kind = np.where(unseen, _NONE, np.where(run_b[at] * 2 >= run_v[at] - run_f[at],
                                                _BELOW, _THING))
        # Each column's floor rows before its end: a short run first or last
        # is speckle its view starts or ends at, so it sees floor from its
        # first floor row to its last (amendment 7).
        stop = np.where(found, e, self._walk_rows)
        seen = ~nonfloor & (pos < stop[:, None])
        any_floor = seen.any(axis=1)
        lo = np.argmax(seen, axis=1)
        hi = width - 1 - np.argmax(seen[:, ::-1], axis=1)
        near_s = np.round(rng[np.arange(cols), lo], 1).tolist()
        far_s = np.round(rng[np.arange(cols), hi], 1).tolist()
        edge_d = np.round(rng[at], 1).tolist()
        thing_n = n_thing[at]
        with np.errstate(invalid="ignore", divide="ignore"):
            thing_d = np.round(thing_rng[at] / thing_n, 1).tolist()
        has, any_f, fnd = self._has_rows.tolist(), any_floor.tolist(), found.tolist()
        kinds, thing_n = kind.tolist(), thing_n.tolist()
        zones = []
        for k in range(cols):
            # Amendment 7: where this column's view of the floor starts and
            # ends (None: it has none to see). NO_TARGET is floor to its far.
            near_k, far_k = (near_s[k], far_s[k]) if any_f[k] else (self.col_near[k],
                                                                   self.col_far[k])
            if not has[k]:
                zone = {"status": ZONE_UNUSABLE, "distance_cm": None}
            elif fnd[k] and kinds[k] != _NONE:
                thing = kinds[k] == _THING
                d = thing_d[k] if thing and thing_n[k] > 0 else edge_d[k]
                zone = {"status": ZONE_RANGE, "distance_cm": d,
                        "kind": "thing" if thing else "edge"}
            elif any_f[k]:
                # Floor to its far, then nothing, or a run mostly unreturned:
                # unseen floor, never a lip (M3). `unseen_to_cm`: where that
                # run ends, so the guard forgets floor it remembers across it.
                zone = {"status": ZONE_NO_TARGET, "distance_cm": None}
                if fnd[k]:
                    zone["unseen_to_cm"] = unseen_to[k]
            else:
                # No floor row seen before the end: it says nothing (M3).
                zone = {"status": ZONE_UNUSABLE, "distance_cm": None}
            zone["near_cm"], zone["far_cm"] = near_k, far_k
            zones.append(zone)
        return {"cols": cols, "fov_deg": self.fov_deg, "pan_deg": 0.0,
                "origin_x_cm": self.mount.x_cm, "near_cm": round(self.near_cm, 1),
                "far_cm": round(self.far_cm, 1), "zones": zones}


class DepthCamera:
    """The newest frame's blocks, computed on a reader thread of its own.

    `open_source()` returns an object with `intrinsics()` -> `Intrinsics`,
    `read()` -> `(depth_mm, t_monotonic)` or None for nothing this time, and
    `close()`. Any of them may raise; the reader closes the source and opens
    it again after `reopen_s`. So does a source that delivers nothing for
    `stall_s`, or `BAD_FRAMES` frames in a row it cannot use (review: a hung
    stream on a device that stays open never recovered).

    Freshness is judged on the frame's ARRIVAL on our clock; its age (for
    `_aged()`) on its device timestamp, which can only make it older
    (review: a device clock behind ours read stale for good, one ahead read
    fresh frames that were late)."""

    def __init__(self, open_source: Callable[[], object], mount: Mount = Mount(),
                 tuning: Tuning = Tuning(), stale_s: float = STALE_S,
                 reopen_s: float = REOPEN_S, stall_s: Optional[float] = None,
                 monotonic: Callable[[], float] = time.monotonic, name: str = "depth",
                 drop="on"):
        self._open_source = open_source
        # 3.222 amendment 8: "off" (or False) publishes no drop block, so the
        # drop guard reads `no_drop_sensor` (K1-K3 on glossy floor; env only).
        # 3.249: "evidence" publishes the evidence block (a drop only where
        # points lie below the floor; unseen floor is no veto).
        self.drop_mode = {True: "on", False: "off"}.get(drop, drop) if isinstance(drop, bool) else drop
        if self.drop_mode not in DROP_MODES:
            raise ValueError(f"drop mode {drop!r}: one of {DROP_MODES}")
        self.drop = self.drop_mode != "off"
        if self.drop_mode == "off":
            logger.warning("%s: the drop block is OFF (ROBOT_DEPTH_DROP=off): no drop guard; "
                           "attended test runs only (3.222 amendment 8)", name)
        elif self.drop_mode == "evidence":
            logger.warning("%s: the drop block is EVIDENCE only (ROBOT_DEPTH_DROP=evidence): "
                           "a drop stops the robot only where points are seen below the "
                           "floor; floor not seen is no veto (3.249)", name)
        self.mount, self.tuning = mount, tuning
        self.stale_s, self.reopen_s = stale_s, reopen_s
        self.stall_s = STALL_S if stall_s is None else stall_s
        self._monotonic = monotonic
        self.name = name
        self._lock = threading.Lock()
        self._blocks: Optional[dict] = None
        self._taken_at: Optional[float] = None       # the device's word, never after arrival
        self._arrived_at: Optional[float] = None     # ours, for staleness
        self._reach = {"near_cm": MIN_RANGE_CM, "max_range_cm": MAX_RANGE_CM,
                       "far_cm": DROP_WALK_CM}
        self._frames = 0
        self._opens = 0
        self._failures = 0
        self._last_error: Optional[str] = None
        self._compute_s: Optional[float] = None
        self._running = True
        self._source = None
        self._thread = threading.Thread(target=self._run, name=f"{name}-reader", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        geometry, last_good, bad, phase = None, 0.0, 0, "open"
        while self._running:
            try:
                if self._source is None:
                    phase = "open"
                    self._source = self._open_source()
                    geometry = DepthGeometry(self._source.intrinsics(), self.mount,
                                             self._tuning_for(self._source))
                    with self._lock:
                        self._opens += 1
                        self._reach = {"near_cm": geometry.near_cm,
                                       "max_range_cm": geometry.max_range_cm,
                                       "far_cm": geometry.far_cm}
                    last_good, bad, phase = self._monotonic(), 0, "read"
                got = self._source.read()
                if got is None:
                    if self._monotonic() - last_good > self.stall_s:
                        raise RuntimeError(f"no frame for {self.stall_s:g} s")
                    self._sleep(0.005)
                    continue
                depth, taken_at = got
                t0 = time.perf_counter()
                try:
                    blocks = geometry.blocks(depth, drop=self.drop_mode)
                except Exception as e:  # noqa: BLE001 -- a bad frame says nothing
                    bad += 1
                    if bad >= BAD_FRAMES:
                        raise RuntimeError(f"{bad} frames in a row unusable: {e}") from e
                    self._note_failure(f"frame: {e}")
                    continue
                spent = time.perf_counter() - t0
                now = self._monotonic()
                taken = float(taken_at) if taken_at is not None else now
                if not math.isfinite(taken):
                    taken = now
                with self._lock:
                    recovered, self._last_error = self._last_error is not None, None
                    if self.drop_mode == "evidence":
                        # 3.249 (review): the guard folds each frame once and
                        # ages its candidates in frames, not in calls.
                        blocks["drop"]["frame"] = self._frames + 1
                    # 3.431 (review): the blind-strip memory counts a frame's
                    # clear look once, however often the frame is read.
                    blocks["floor"]["frame"] = self._frames + 1
                    self._blocks = blocks
                    self._arrived_at, self._taken_at = now, min(taken, now)
                    self._frames += 1
                    self._compute_s = spent
                last_good, bad = now, 0
                if recovered:
                    logger.warning("%s: delivering again", self.name)
            except Exception as e:  # noqa: BLE001 -- a USB device may fail any way
                self._note_failure(f"{phase}: {e}")
                self._close_source()
                self._sleep(self.reopen_s)
        self._close_source()

    def _tuning_for(self, source) -> Tuning:
        """A source that decimates on the device (amendment 2) has taken
        every n-th pixel already: the host strides only what is left."""
        n = getattr(source, "decimation", 1) or 1
        stride = int(self.tuning.stride)
        if not isinstance(n, int) or n < 1 or stride % n:
            # A stride the decimation does not divide would silently change
            # the pixels sampled (review).
            raise ValueError(f"host stride {stride} is not a multiple of the device's "
                             f"decimation {n!r}")
        return self.tuning if n == 1 else replace(self.tuning, stride=stride // n)

    def _note_failure(self, why: str) -> None:
        with self._lock:
            self._failures += 1
            repeat = why == self._last_error
            self._last_error = why
        if not repeat:
            logger.warning("%s: %s", self.name, why)

    def _close_source(self) -> None:
        source, self._source = self._source, None
        if source is not None:
            try:
                source.close()
            except Exception:  # noqa: BLE001 -- already failing; closing is best-effort
                pass

    def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while self._running and time.monotonic() < end:
            time.sleep(min(0.05, seconds))

    def _fresh(self, now: float) -> bool:
        return self._arrived_at is not None and now - self._arrived_at <= self.stale_s

    def blocks(self) -> dict:
        """The `floor` and `drop` blocks of `get_depth_grid()`: the newest
        frame's, or every zone unusable when it is stale (never omitted)."""
        now = self._monotonic()
        with self._lock:
            fresh = self._fresh(now)
            blocks, reach = self._blocks, dict(self._reach)
            if fresh and blocks is not None and "floor" in blocks:
                # 3.431 (review): the frame's own age, read with it, so the
                # blind-strip memory places it at the pose it was taken.
                blocks = {**blocks, "floor": {**blocks["floor"], "age_s": round(
                    min(max(0.0, now - self._taken_at), now - self._arrived_at + self.stale_s), 4)}}
        if not fresh:
            blocks = unusable_blocks(self.mount, drop=self.drop_mode, **reach)
        if not self.drop:
            blocks = {"floor": blocks["floor"]}
        return blocks

    def sensor_age_s(self) -> Optional[float]:
        """The frame's age, while it is fresh; None when stale -- its blocks
        are then unusable and never compared, so their age must not shrink
        the other sensors' clearances (`SafetyController._aged`)."""
        now = self._monotonic()
        with self._lock:
            if not self._fresh(now):
                return None
            # At most `stale_s` old (+ since arrival): a device clock behind
            # ours must not age a frame that came in on time by seconds.
            return min(max(0.0, now - self._taken_at), now - self._arrived_at + self.stale_s)

    def status(self) -> dict:
        """For `/health` -- description, never a verdict (control/health.py)."""
        now = self._monotonic()
        with self._lock:
            age = None if self._taken_at is None else round(now - self._taken_at, 3)
            return {"frames": self._frames, "age_s": age, "fresh": self._fresh(now),
                    "opens": self._opens, "failures": self._failures,
                    "last_error": self._last_error,
                    "compute_ms": (None if self._compute_s is None
                                   else round(self._compute_s * 1000.0, 1)),
                    "mount": {"height_cm": self.mount.height_cm, "pitch_deg": self.mount.pitch_deg,
                              "x_cm": self.mount.x_cm, "lateral_cm": self.mount.lateral_cm},
                    "reader_tid": self._thread.native_id,
                    "drop": self.drop_mode}

    def close(self) -> None:
        self._running = False
        self._thread.join(timeout=3.0)
        if self._thread.is_alive():
            # A reader inside a device open keeps it until the open returns;
            # it closes the source itself then.
            logger.warning("%s: reader still busy at close; the device may be held "
                           "until its open returns", self.name)


class OakdSource:
    """The OAK-D Lite through depthai 2.x: the mono pair at `resolution`,
    extended disparity (3.74 B4), left-right check, a 7x7 median, depth
    aligned to the right camera (`align="right"`, `CAM_C`) or to the
    rectified right frame (`"rectified_right"`, amendment 5), `fps` frames a
    second. `decimation` 2 asks the device to decimate (pixel skipping,
    amendment 2); it holds only under `rectified_right` (aligned to a camera
    socket, depthai scales the depth back to full size), so 2 with `right`
    is refused. On the board (amendment 5) neither met its bars: the
    device's decimated pixels agree with the host stride's at 77.5% (bar 90)
    and the raw intrinsics put the rectified floor 0.56 deg off (bar 0.5),
    so `right` with 1 is the setting. 15 fps: at 10 the
    band's age at the vet failed K7 (p95 155.6 ms), and at 15 the
    2026-11-27 geometry cost 29% of a core, past K6. The frame's timestamp
    is the device's, synced by depthai to the host's steady clock
    (`time.monotonic()` on Linux)."""

    def __init__(self, resolution: str = "THE_480_P", fps: float = 15.0,
                 device_id: Optional[str] = None, decimation: int = 1,
                 align: str = "right"):
        check_depth_setting(decimation, align)
        import depthai as dai

        self.align = align
        self._dai = dai
        self.decimation = decimation
        res = getattr(dai.MonoCameraProperties.SensorResolution, resolution)
        p = dai.Pipeline()
        left, right = p.create(dai.node.MonoCamera), p.create(dai.node.MonoCamera)
        left.setBoardSocket(dai.CameraBoardSocket.CAM_B)
        right.setBoardSocket(dai.CameraBoardSocket.CAM_C)
        for cam in (left, right):
            cam.setResolution(res)
            cam.setFps(fps)
        stereo = p.create(dai.node.StereoDepth)
        stereo.setDefaultProfilePreset(dai.node.StereoDepth.PresetMode.HIGH_DENSITY)
        stereo.setExtendedDisparity(True)
        stereo.setLeftRightCheck(True)
        stereo.setSubpixel(False)
        stereo.initialConfig.setMedianFilter(dai.MedianFilter.KERNEL_7x7)
        if decimation > 1:
            cfg = stereo.initialConfig.get()
            dec = cfg.postProcessing.decimationFilter
            dec.decimationFactor = decimation
            dec.decimationMode = (dai.RawStereoDepthConfig.PostProcessing
                                  .DecimationFilter.DecimationMode.PIXEL_SKIPPING)
            stereo.initialConfig.set(cfg)
        # Amendment 5: aligned to the right camera (a socket), depthai scales
        # the depth to that camera's size, undoing the decimation; aligned to
        # the rectified right frame it keeps it. The intrinsics are the right
        # camera's calibrated matrix either way (checked on the board by the
        # floor plane, amendment 5 item 3).
        if align == "rectified_right":
            stereo.setDepthAlign(dai.StereoDepthProperties.DepthAlign.RECTIFIED_RIGHT)
        else:
            stereo.setDepthAlign(dai.CameraBoardSocket.CAM_C)
        left.out.link(stereo.left)
        right.out.link(stereo.right)
        out = p.create(dai.node.XLinkOut)
        out.setStreamName("depth")
        stereo.depth.link(out.input)
        info = dai.DeviceInfo(device_id) if device_id else None
        self._device = dai.Device(p, info) if info else dai.Device(p)
        try:
            w, h = right.getResolutionWidth(), right.getResolutionHeight()
            calib = self._device.readCalibration()
            m = calib.getCameraIntrinsics(dai.CameraBoardSocket.CAM_C, w, h)
            self._intr = decimated(Intrinsics(width=w, height=h, fx=m[0][0], fy=m[1][1],
                                              cx=m[0][2], cy=m[1][2],
                                              baseline_cm=self._baseline_cm(calib)), decimation)
            self._queue = self._device.getOutputQueue("depth", maxSize=1, blocking=False)
        except Exception:
            self._device.close()
            raise

    def _baseline_cm(self, calib) -> float:
        """The pair's baseline (amendment 7: the blind wedge), from the
        calibration; the OAK-D Lite's 7.5 cm if it cannot say."""
        try:
            b = abs(float(calib.getBaselineDistance(self._dai.CameraBoardSocket.CAM_C,
                                                    self._dai.CameraBoardSocket.CAM_B)))
        except Exception as e:  # noqa: BLE001 -- an old calibration: the spec's
            logger.warning("depth: no baseline in the calibration (%s); 7.5 cm", e)
            return 7.5
        return b if math.isfinite(b) and 2.0 <= b <= 20.0 else 7.5

    def intrinsics(self) -> Intrinsics:
        return self._intr

    def read(self) -> Optional[Tuple[np.ndarray, float]]:
        msg = self._queue.tryGet()
        if msg is None:
            if self._device.isClosed():
                raise RuntimeError("the OAK-D closed")
            return None
        return msg.getFrame(), msg.getTimestamp().total_seconds()

    def close(self) -> None:
        self._device.close()
