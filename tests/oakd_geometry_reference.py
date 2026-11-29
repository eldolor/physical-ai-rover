# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/oakd_geometry_reference.py -- FROZEN: `robot/oakd_depth.py`'s
`DepthGeometry` as it was on `dev` `f4e417c` (2026-11-29), the geometry
3.222 K6/K7 were measured with (`19c830e9`, 2026-11-27). Amendment 2 (2026-11-29) replaced it with
one that classifies on integer millimetre bounds; `tests/test_oakd_depth.py`
holds the new one to this one's blocks, zone for zone on its scenes (not
bit-exact at a threshold's float32 rounding), and to <= 60% of its time a
frame. Keep the code's exact answers; do not "simplify" it. Amendment 4
(2026-11-29) changed the band's reach (its own copy of the rule here): this
copy still freezes the per-pixel classification. Amendment 7 (2026-11-29)
changed the drop walk's reach and ends: the new geometry is held to this
one's band and its walk rows' labels (`row_labels`), not its drop block.
"""

from __future__ import annotations

import math

import numpy as np

from robot.interface import ZONE_NO_TARGET, ZONE_RANGE, ZONE_UNUSABLE
from robot.oakd_depth import (COLS, DROP_FAR_CM, FOV_DEG, MAX_RANGE_CM, MIN_RANGE_CM,
                              Intrinsics, Mount, Tuning)

_FLOOR, _THING, _BELOW, _NONE = 0, 1, 2, 3


class ReferenceGeometry:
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
        # Amendment 4 (2026-11-29): the band's reach from the top-limited
        # columns, a column short of it never clear; the drop's unchanged.
        # Its own copy, not production's (review: a frozen copy must not
        # track the code it checks).
        lasts = np.full(cols, -np.inf)
        np.maximum.at(lasts, self._floor_col[down], self._floor_range[down])
        edge = np.zeros(down.shape, dtype=bool)
        edge[:, 0] = edge[:, -1] = True
        edge &= down
        lasts_edge = np.full(cols, -np.inf)
        np.maximum.at(lasts_edge, self._floor_col[edge], self._floor_range[edge])
        seen = np.isfinite(lasts)
        worst = float(lasts[seen].min()) if seen.any() else 0.0
        top = seen & (lasts_edge < lasts)
        reach = float(lasts[top].min()) if top.any() else worst
        self.max_range_cm = min(MAX_RANGE_CM, reach)
        self.far_cm = min(DROP_FAR_CM, worst)
        self._band_full = lasts >= self.max_range_cm - 1e-6
        region = down & (self._floor_range >= self.near_cm) & (self._floor_range <= self.max_range_cm)
        self._region = region
        self._region_count = np.bincount(self._floor_col[region].ravel(), minlength=cols)[:cols]
        # The drop walk: per column, its floor rows outward (bottom up),
        # within [near, far], as one padded matrix of row indices so a frame
        # is walked in a few array operations (3.222 C: a loop per column
        # cost 23 ms a frame on the Jetson).
        walk = down & (self._floor_range >= self.near_cm - 1e-6) & (self._floor_range <= self.far_cm)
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
        self._walk_total = total
        self._order_range = np.take_along_axis(
            np.concatenate([walk_range, np.full((cols, 1), np.nan)], axis=1), self._order, axis=1)

    def _col_of(self, bearing_deg):
        col = np.floor((bearing_deg + self.fov_deg / 2.0) / self.fov_deg * self.cols).astype(np.int32)
        return np.where((col >= 0) & (col < self.cols), col, -1)

    def blocks(self, depth_mm: np.ndarray) -> dict:
        """One frame's `floor` and `drop` blocks."""
        tn = self.tuning
        s = self._s
        z = depth_mm[::s, ::s].astype(np.float32) * np.float32(0.1)   # cm along the axis
        if z.shape != self._xn.shape:
            raise ValueError(f"depth frame {depth_mm.shape} is not {self.intr.height}x{self.intr.width}")
        valid = z > 0
        f = z * self._fwd
        h = self.mount.height_cm + z * self._up
        if self.mount.lateral_cm == 0:
            rng = z * self._rng_per_z
        else:
            rng = np.hypot(f, z * self._xn + self.mount.lateral_cm)
        tol = tn.floor_tol_cm + tn.tol_per_m_cm * 0.01 * rng
        floor = valid & (np.abs(h) <= tol)
        thing = valid & (h > tol) & (h <= tn.max_height_cm) & (f > 0)
        below = valid & (h < -tn.drop_cm)
        # Bearing only where a thing stands (most pixels are floor).
        t_rng = rng[thing]
        t_bear = np.degrees(np.arctan2(z[thing] * self._xn[thing] + self.mount.lateral_cm,
                                       f[thing]))
        return {"floor": self._band(valid, thing, t_rng, t_bear),
                "drop": self._drop(valid, floor, thing, below, t_rng)}

    def row_labels(self, depth_mm: np.ndarray) -> np.ndarray:
        """Each (column, image row)'s label over this copy's walk (3.222
        amendment 7 gave the walk new ends: the classification is what this
        copy still freezes). An accessor only; the answers are `blocks()`'s."""
        tn, s = self.tuning, self._s
        z = depth_mm[::s, ::s].astype(np.float32) * np.float32(0.1)
        valid = z > 0
        f = z * self._fwd
        h = self.mount.height_cm + z * self._up
        if self.mount.lateral_cm == 0:
            rng = z * self._rng_per_z
        else:
            rng = np.hypot(f, z * self._xn + self.mount.lateral_cm)
        tol = tn.floor_tol_cm + tn.tol_per_m_cm * 0.01 * rng
        cols, n = self.cols, self._nrows
        walk, keys = self._walk, self._walk_keys

        def count(mask):
            return np.bincount(keys[mask[walk]], minlength=cols * n)[:cols * n].reshape(cols, n)

        return self._row_labels(count(valid), count(valid & (np.abs(h) <= tol)),
                                count(valid & (h > tol) & (h <= tn.max_height_cm) & (f > 0)),
                                count(valid & (h < -tn.drop_cm)))

    # -- the floor band -------------------------------------------------------

    def _band(self, valid, thing, t_rng, t_bear) -> dict:
        tn, cols = self.tuning, self.cols
        col = self._col_of(t_bear)
        inside = col >= 0
        near_thing = inside & (t_rng < MIN_RANGE_CM)
        in_band = inside & (t_rng >= MIN_RANGE_CM) & (t_rng <= self.max_range_cm)
        too_near = np.bincount(col[near_thing], minlength=cols)[:cols]
        seen = np.bincount(self._floor_col[self._region & valid], minlength=cols)[:cols]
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
                "max_range_cm": round(self.max_range_cm, 1), "zones": zones}

    # -- the drop block -------------------------------------------------------

    def _drop(self, valid, floor, thing, below, t_rng) -> dict:
        cols, n = self.cols, self._nrows
        size = cols * n
        walk, keys = self._walk, self._walk_keys

        def count(mask, weights=None):
            sel = mask[walk]
            return np.bincount(keys[sel], weights=None if weights is None else weights,
                               minlength=size)[:size].reshape(cols, n)

        n_valid, n_floor = count(valid), count(floor)
        n_thing, n_below = count(thing), count(below)
        # The things' ranges, summed per row (t_rng is over every thing;
        # take the ones on walk rows).
        thing_rng = count(thing, t_rng[walk[thing]])
        # A row's label: no return over half of it -> none; else the most
        # common of floor, thing, below; a returned row that is none of the
        # three (between the tolerance and the drop threshold) is floor.
        return self._walk_labels(self._row_labels(n_valid, n_floor, n_thing, n_below),
                                 n_thing, thing_rng)

    def _row_labels(self, n_valid, n_floor, n_thing, n_below):
        """Each (column, row): none, floor, thing or below."""
        total = self._walk_total
        stack = np.stack([n_floor, n_thing, n_below])
        label = np.argmax(stack, axis=0).astype(np.int8)
        label[stack.max(axis=0) == 0] = _FLOOR
        label[n_valid * 2 < total] = _NONE
        return label

    def _walk_labels(self, label, n_thing, thing_rng) -> dict:
        """The drop block from the row labels: each column walked outward."""
        cols = self.cols
        label = np.concatenate([label, np.full((cols, 1), _FLOOR, np.int8)], axis=1)
        lab = np.take_along_axis(label, self._order, axis=1)          # outward
        nonfloor = lab != _FLOOR
        ends = nonfloor[:, :-1] & nonfloor[:, 1:]                     # two in a row
        found = ends.any(axis=1)
        e = np.argmax(ends, axis=1)
        rows = self._order[np.arange(cols), e]
        kind = lab[np.arange(cols), e]
        zones = []
        for k in range(cols):
            if not self._has_rows[k]:
                zones.append({"status": ZONE_UNUSABLE, "distance_cm": None})
            elif not found[k]:
                zones.append({"status": ZONE_NO_TARGET, "distance_cm": None})
            elif e[k] == 0 and kind[k] == _NONE:
                # The first floor row unseen: it says nothing (M3).
                zones.append({"status": ZONE_UNUSABLE, "distance_cm": None})
            elif kind[k] == _THING:
                d = float(thing_rng[k, rows[k]] / max(1, n_thing[k, rows[k]]))
                zones.append({"status": ZONE_RANGE, "distance_cm": round(d, 1), "kind": "thing"})
            else:
                d = float(self._order_range[k, e[k]])
                zones.append({"status": ZONE_RANGE, "distance_cm": round(d, 1), "kind": "edge"})
        return {"cols": cols, "fov_deg": self.fov_deg, "pan_deg": 0.0,
                "origin_x_cm": self.mount.x_cm, "near_cm": round(self.near_cm, 1),
                "far_cm": round(self.far_cm, 1), "zones": zones}
