# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/near-field-3252/replay_glare.py -- 3.252.L (amendment 6): three
glare rules replayed on synthetic depth frames through the driver's own
geometry (`robot/oakd_depth.py`) and `robot/drop_guard.py`, with the rules in
this script only. Neither module is changed here; a rule that meets L1-L3 goes
into 3.249 by amendment, after M (`docs/plans/ros-alignment/
3.252-near-field-phantoms.md`, "3.252.L" and "L's words made exact").

The rules:
* **L-crop** (F4's): the bottom N rows (0, 20, 40, 60) ignored: zeroed in the
  frame and blind in the walk, as the wedge is.
* **L-wedge** (F6's): the walk's blind set is the floor whose stereo slack
  `W - 1 - u - fx B / z` is under 20 px (3.222 amendment 7's zero-return
  region), in place of the driver's 32 px margin; no wedge gap inside the
  corridor may exceed the guard's `WEDGE_CM` (checked, else it raises).
* **L-mirror** (new): a returned pixel more than `evidence_cm` below the
  floor plane is reflected across the plane and projected into the image; if
  the pixel it lands on holds a return within 10 cm of the reflected point,
  along that pixel's ray, it is a reflection and is zeroed (no evidence).

The scenes (a)-(d) and the bars L1-L3 are the section file's. Run from the
repo root:

    python evaluations/near-field-3252/replay_glare.py [--frames 100] [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from robot import drop_guard as dg  # noqa: E402
from robot.oakd_depth import (COLS, FOV_DEG, ZONE_RANGE, DepthGeometry,  # noqa: E402
                              Intrinsics, Mount, Tuning)
from tests.drop_evidence_synth import BOARD, FB, noisy_mm, row_step  # noqa: E402

# 3.222's glare re-check plane (2026-11-29): the lens 13.52 cm up, 1.74 deg down.
MOUNT = Mount(height_cm=13.52, pitch_deg=1.74, x_cm=9.5, lateral_cm=0.0)
# The Rover's outline and the corridor's side margin, as the guard's tests use.
GUARD_DIMS = (12.65, 11.55, 3.0)

# The stereo's blind wedge in the frames (3.222 amendment 7: return share 0.00
# under 20 px of slack, a 6 px transition).
WEDGE_SLACK_PX = 20.0
WEDGE_RAMP_PX = 6.0

# (a) and (b): the wall the floor mirrors, square ahead of the lens.
WALL_CM = 500.0
WALL_TOP_CM = 250.0
# (a): where the floor shows the wall's image instead of itself.
GLOSS_CROSS_CM = (50.0, 60.0)
GLOSS_COLS = (60, 79)
GLOSS_P = 2.0 / 3.0
GLOSS_BLOCK = (2, 6)          # rows x pixels: 3 pixels at stride 2
GLOSS_DEPTH_CM = (100.0, 120.0)   # how far below the plane the image lies (3.222 (d))

# (c) and (d): the lip.
LOW_DROP_CM = 18.0
STAIR_WALL_PAST_CM = 90.0
LIPS_FROM_CENTRE_CM = (100.0, 150.0, 200.0)

CROPS = (0, 20, 40, 60)
MIRROR_TOL_CM = 10.0
FRAMES = 100
SEED = 3252


# -- the frames ---------------------------------------------------------------

@lru_cache(maxsize=4)
def _rays(intr: Intrinsics, pitch_deg: float):
    """Per full-resolution pixel, per unit depth: forward, up (lens frame,
    body axes) and right; and the ray's length per unit depth."""
    u, v = np.meshgrid(np.arange(intr.width, dtype=np.float64),
                       np.arange(intr.height, dtype=np.float64))
    xn = (u - intr.cx) / intr.fx
    yn = (v - intr.cy) / intr.fy
    th = math.radians(pitch_deg)
    fwd = math.cos(th) - yn * math.sin(th)
    up = -math.sin(th) - yn * math.cos(th)
    return fwd, up, xn, np.sqrt(xn * xn + yn * yn + 1.0), u


def cast(mount: Mount = MOUNT, intr: Intrinsics = BOARD, lip_fwd_cm=None,
         drop_cm: float = LOW_DROP_CM, wall_fwd_cm=None, wall_top_cm: float = WALL_TOP_CM) -> np.ndarray:
    """True depth (cm along the optical axis, inf: no surface). Floor to
    `lip_fwd_cm` ahead of the lens (None: no lip); past it a lower floor
    `drop_cm` down; a wall square ahead at `wall_fwd_cm` (None: none), from
    the lowest floor in front of it up to `wall_top_cm` above the floor."""
    fwd, up, _, _, _ = _rays(intr, mount.pitch_deg)
    h = mount.height_cm
    best = np.full(fwd.shape, np.inf)

    def take(t, ok):
        np.minimum(best, np.where(ok & (t > 0), t, np.inf), out=best)

    with np.errstate(divide="ignore", invalid="ignore"):
        dn = up < 0
        t_floor = -h / up
        near = t_floor * fwd
        take(t_floor, dn if lip_fwd_cm is None else dn & (near < lip_fwd_cm))
        if lip_fwd_cm is not None:
            t_low = -(h + drop_cm) / up
            take(t_low, dn & (t_low * fwd >= lip_fwd_cm))
        if wall_fwd_cm is not None:
            t_w = wall_fwd_cm / fwd
            z_w = h + t_w * up
            bottom = 0.0 if lip_fwd_cm is None or wall_fwd_cm < lip_fwd_cm else -drop_cm
            take(t_w, (fwd > 0) & (z_w >= bottom) & (z_w <= wall_top_cm))
    return best


def _floor_cols(intr: Intrinsics, mount: Mount):
    """Per full-resolution pixel: where its ray crosses the floor plane
    (range from the lens, cm; inf if it never does) and the band column there."""
    fwd, up, xn, _, _ = _rays(intr, mount.pitch_deg)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(up < 0, -mount.height_cm / up, np.inf)
        ff, rr = t * fwd, t * xn + mount.lateral_cm
        rng = np.where(up < 0, np.hypot(ff, rr), np.inf)
        bear = np.degrees(np.arctan2(rr, ff))
    col = np.floor((bear + FOV_DEG / 2.0) / FOV_DEG * COLS)
    col = np.where(np.isfinite(rng) & (col >= 0) & (col < COLS), col, -1).astype(np.int32)
    return rng, col


@dataclass(frozen=True)
class Scene:
    name: str
    z: np.ndarray                 # true depth, cm
    gloss: np.ndarray | None      # (a): pixels that may show the mirror image
    mirror_z: np.ndarray | None   # their depth when they do


def scene(kind: str, lip_from_centre_cm: float | None = None, mount: Mount = MOUNT,
          intr: Intrinsics = BOARD) -> Scene:
    """The section's scenes: "a" glossy floor, "b" matte floor, "c" a lip with
    nothing above the void, "d" a stairwell (a wall past the lip that runs
    on above the floor). `lip_from_centre_cm`: the lip's range from the
    body's centre, for (c) and (d)."""
    if kind in ("a", "b"):
        z = cast(mount, intr, wall_fwd_cm=WALL_CM)
        if kind == "b":
            return Scene("b", z, None, None)
        rng, col = _floor_cols(intr, mount)
        fwd, up, _, _, _ = _rays(intr, mount.pitch_deg)
        with np.errstate(divide="ignore", invalid="ignore"):
            t_m = WALL_CM / fwd
            h_m = mount.height_cm + t_m * up
        gloss = ((rng >= GLOSS_CROSS_CM[0]) & (rng <= GLOSS_CROSS_CM[1])
                 & (col >= GLOSS_COLS[0]) & (col <= GLOSS_COLS[1])
                 & (fwd > 0) & (h_m <= -GLOSS_DEPTH_CM[0]) & (h_m >= -GLOSS_DEPTH_CM[1])
                 & np.isfinite(z))
        return Scene("a", z, gloss, np.where(gloss, t_m, np.inf))
    if kind in ("c", "d"):
        lip = float(lip_from_centre_cm) - mount.x_cm
        wall = lip + STAIR_WALL_PAST_CM if kind == "d" else None
        return Scene(f"{kind}@{lip_from_centre_cm:g}", cast(mount, intr, lip_fwd_cm=lip,
                                                         wall_fwd_cm=wall), None, None)
    raise ValueError(f"unknown scene {kind!r}")


def frame(sc: Scene, rng: np.random.Generator, intr: Intrinsics = BOARD) -> np.ndarray:
    """One noisy frame (uint16 mm) of a scene: the glossy blocks drawn, the
    stereo noise, then the wedge's dropout on whatever surface was matched."""
    z = sc.z
    if sc.gloss is not None:
        bh, bw = GLOSS_BLOCK
        blocks = rng.random((-(-intr.height // bh), -(-intr.width // bw))) < GLOSS_P
        pick = np.repeat(np.repeat(blocks, bh, axis=0), bw, axis=1)[:intr.height, :intr.width]
        z = np.where(sc.gloss & pick, sc.mirror_z, z)
    d = noisy_mm(z, rng)
    _, _, _, _, u = _rays(intr, MOUNT.pitch_deg)
    with np.errstate(divide="ignore"):
        disp = np.where(np.isfinite(z), FB / z, 0.0)
    slack = intr.width - 1 - u - disp
    keep = np.clip((slack - WEDGE_SLACK_PX) / WEDGE_RAMP_PX, 0.0, 1.0)
    return np.where(rng.random(d.shape) < keep, d, 0).astype(np.uint16)


# -- the rules ----------------------------------------------------------------

class ReplayGeometry(DepthGeometry):
    """The driver's geometry with L-crop's and L-wedge's blind sets in place
    of its own wedge (amendment 7's `_wedge` is the one hook; nothing else
    differs)."""

    def __init__(self, intr: Intrinsics, mount: Mount, tuning: Tuning = Tuning(),
                 crop_rows: int = 0, wedge_slack_px=None):
        self._crop_rows = int(crop_rows)
        self._wedge_slack = wedge_slack_px
        super().__init__(intr, mount, tuning)

    def _wedge(self, u, depth_cm, down):
        if self._wedge_slack is None:
            blind = super()._wedge(u, depth_cm, down)
        else:
            with np.errstate(divide="ignore", invalid="ignore"):
                disp = np.where(down, self.intr.fx * self.intr.baseline_cm
                                / np.where(down, depth_cm, 1.0), 0.0)
            blind = down & (self.intr.width - 1 - u - disp < float(self._wedge_slack))
        if self._crop_rows > 0:
            blind = blind | (down & (self._rows[:, None] >= self.intr.height - self._crop_rows))
        return blind


def crop(d: np.ndarray, rows: int) -> np.ndarray:
    if rows <= 0:
        return d
    out = d.copy()
    out[-rows:, :] = 0
    return out


def mirror(d: np.ndarray, mount: Mount = MOUNT, intr: Intrinsics = BOARD,
           evidence_cm: float = Tuning().evidence_cm, tol_cm: float = MIRROR_TOL_CM,
           tol_px=None):
    """L-mirror: (the frame with reflections zeroed, how many were).
    `tol_px` (a record, not the rule): match within that many pixels of
    disparity instead of `tol_cm` along the ray."""
    fwd_u, up_u, xn, ray, _ = _rays(intr, mount.pitch_deg)
    z = d.astype(np.float64) * 0.1
    h = mount.height_cm
    height = h + z * up_u
    vi, ui = np.nonzero((d > 0) & (height < -evidence_cm))
    if vi.size == 0:
        return d, 0
    zp = z[vi, ui]
    f, r = zp * fwd_u[vi, ui], zp * xn[vi, ui]
    up_rel = -2.0 * h - zp * up_u[vi, ui]          # the reflection's height less the lens's
    th = math.radians(mount.pitch_deg)
    c, s = math.cos(th), math.sin(th)
    zc = c * f - s * up_rel                        # back to the lens frame (the rotation is its own inverse)
    yd = -s * f - c * up_rel
    ok = zc > 1e-6
    with np.errstate(divide="ignore", invalid="ignore"):
        uu = np.rint(intr.cx + intr.fx * r / zc)
        vv = np.rint(intr.cy + intr.fy * yd / zc)
    ok &= (uu >= 0) & (uu < intr.width) & (vv >= 0) & (vv < intr.height)
    hit = np.zeros(vi.shape, dtype=bool)
    ui2, vi2 = uu[ok].astype(np.intp), vv[ok].astype(np.intp)
    zo = z[vi2, ui2]
    if tol_px is None:
        hit[ok] = (zo > 0) & (np.abs(zo - zc[ok]) * ray[vi2, ui2] <= tol_cm)
    else:
        fb = intr.fx * intr.baseline_cm
        with np.errstate(divide="ignore"):
            hit[ok] = (zo > 0) & (np.abs(fb / zo - fb / zc[ok]) <= float(tol_px))
    out = d.copy()
    out[vi[hit], ui[hit]] = 0
    return out, int(hit.sum())


@dataclass(frozen=True)
class Rules:
    crop: int = 0
    wedge: bool = False
    mirror: bool = False
    mirror_px: float | None = None     # a record: the mirror's match in disparity pixels

    @property
    def label(self) -> str:
        parts = [f"crop{self.crop}"] if self.crop else []
        parts += ["wedge"] if self.wedge else []
        if self.mirror:
            parts += ["mirror" if self.mirror_px is None else f"mirror{self.mirror_px:g}px"]
        return "+".join(parts) or "none"


NONE = Rules()


@lru_cache(maxsize=16)
def geometry(rules_crop: int, rules_wedge: bool) -> DepthGeometry:
    return ReplayGeometry(BOARD, MOUNT, crop_rows=rules_crop,
                          wedge_slack_px=WEDGE_SLACK_PX if rules_wedge else None)


def apply(d: np.ndarray, rules: Rules) -> np.ndarray:
    d = crop(d, rules.crop)
    if rules.mirror:
        d, _ = mirror(d, tol_px=rules.mirror_px)
    return d


def walk_block(d: np.ndarray, rules: Rules) -> dict:
    return geometry(rules.crop, rules.wedge).blocks(apply(d, rules), drop="on")["drop"]


def evidence_block(d: np.ndarray, rules: Rules) -> dict:
    return geometry(rules.crop, rules.wedge).evidence(apply(d, rules))


class _Still:
    def get_wheel_state(self):
        return {"usable": True, "left": {"position_rad": 0.0}, "right": {"position_rad": 0.0},
                "wheel_radius_m": 0.04}

    def get_odometry(self):
        return {"usable": True, "heading_deg": 0.0}


def ring_seen(block: dict) -> bool:
    guard = dg.DropGuard(*GUARD_DIMS)
    guard.update(_Still(), {"drop": block})
    return bool(guard.ring_seen)


def edges(block: dict) -> dict:
    """Column -> range of each zone reading an edge."""
    return {k: z["distance_cm"] for k, z in enumerate(block["zones"])
            if z.get("status") == ZONE_RANGE and z.get("kind") == "edge"}


def wedge_gaps(geom: DepthGeometry) -> list:
    """Per corridor column of the walk: how far past the block's near its own
    view of the floor starts (the guard's blind range, `drop_guard._fold`)."""
    reach = GUARD_DIMS[1] + GUARD_DIMS[2]
    out = []
    for k in range(geom.cols):
        b = math.radians(-geom.fov_deg / 2.0 + geom.fov_deg * (k + 0.5) / geom.cols)
        sin_b = abs(math.sin(b))
        exit_cm = reach / sin_b if sin_b > 1e-9 else math.inf
        cn = geom.col_near[k]
        col_near = math.inf if cn is None else max(geom.near_cm, cn)
        out.append(round(min(col_near, exit_cm) - geom.near_cm, 1))
    return out


def check_wedge(geom: DepthGeometry) -> float:
    worst = max(wedge_gaps(geom))
    if worst > dg.WEDGE_CM:
        raise AssertionError(f"a wedge gap of {worst} cm inside the corridor passes the guard's "
                             f"WEDGE_CM {dg.WEDGE_CM}: the ring would read the wedge as unseen floor")
    return worst


# -- the bars -----------------------------------------------------------------

def l1(frames: int = FRAMES, seed: int = SEED) -> dict:
    """(b): the ring per frame, no rule, L-wedge, each cut alone and with the
    wedge, and every rule (each crop)."""
    worst_gap = check_wedge(geometry(0, True))
    sc, rng = scene("b"), np.random.default_rng(seed)
    variants = ([NONE, Rules(wedge=True)] + [Rules(crop=c) for c in CROPS if c]
                + [Rules(crop=c, wedge=True) for c in CROPS if c]
                + [Rules(crop=c, wedge=True, mirror=True) for c in CROPS])
    seen = {r.label: 0 for r in variants}
    for _ in range(frames):
        d = frame(sc, rng)
        for r in variants:
            seen[r.label] += ring_seen(walk_block(d, r))
    return {"frames": frames, "ring_seen": seen, "wedge_gap_max_cm": worst_gap,
            "met": seen[Rules(wedge=True).label] == frames}


def l2(frames: int = FRAMES, seed: int = SEED + 1) -> dict:
    """(a): false drop edges in each mode, no rule, L-mirror, every rule."""
    sc, rng = scene("a"), np.random.default_rng(seed)
    variants = [NONE, Rules(mirror=True)] + [Rules(crop=c, wedge=True, mirror=True) for c in CROPS]
    counts = {m: {r.label: 0 for r in variants} for m in ("walk", "evidence")}
    removed = 0
    for _ in range(frames):
        d = frame(sc, rng)
        removed += mirror(d)[1]
        for r in variants:
            counts["walk"][r.label] += len(edges(walk_block(d, r)))
            counts["evidence"][r.label] += len(edges(evidence_block(d, r)))
    share = {}
    for m, c in counts.items():
        base = c[NONE.label]
        share[m] = round(1.0 - c[Rules(mirror=True).label] / base, 4) if base else None
    # (b), the same floor matte, on the same seed: the edges the stereo noise
    # makes without any glare, which no mirror rule could remove (review).
    matte, rng = scene("b"), np.random.default_rng(seed)
    noise = {"walk": 0, "evidence": 0}
    for _ in range(frames):
        d = frame(matte, rng)
        noise["walk"] += len(edges(walk_block(d, NONE)))
        noise["evidence"] += len(edges(evidence_block(d, NONE)))
    return {"frames": frames, "false_edges": counts, "removed_share": share,
            "matte_false_edges": noise,
            "mirror_pixels_zeroed_a_frame": round(removed / frames, 1),
            "met": all(v is not None and v >= 0.95 for v in share.values())}


# A record beside L3 (review): the evidence block never reads the walk's blind
# set, so L3 cannot see L-wedge or the crop's blind rows. The walk can, but it
# ends 70 cm from the lens, short of L3's lips; these are inside it.
WALK_LIPS_FROM_CENTRE_CM = (45.0, 60.0)


def l3(frames: int = FRAMES, seed: int = SEED + 2, lips=LIPS_FROM_CENTRE_CM,
       mode: str = "evidence") -> dict:
    """(c) and (d): the lip's edges kept, frame by frame, under each rule
    alone and every rule (each crop). `mode` "evidence" is the bar; "walk"
    the record at `WALK_LIPS_FROM_CENTRE_CM`."""
    if mode not in ("evidence", "walk"):
        raise ValueError(f"unknown mode {mode!r}")
    read = evidence_block if mode == "evidence" else walk_block
    variants = ([Rules(wedge=True), Rules(mirror=True)] + [Rules(crop=c) for c in CROPS if c]
                + [Rules(crop=c, wedge=True, mirror=True) for c in CROPS])
    out = {}
    for kind in ("c", "d"):
        for lip in lips:
            sc = scene(kind, lip)
            rng = np.random.default_rng(seed + int(lip) + (0 if kind == "c" else 7))
            g0 = geometry(0, False)
            kept = {r.label: 0 for r in variants}
            lost_cols = {r.label: 0 for r in variants}
            # Of the lost: still an edge, nearer than a row step (safer), and
            # hidden (no edge, or one farther than a row step): the safety half.
            nearer_cols = {r.label: 0 for r in variants}
            hidden_cols = {r.label: 0 for r in variants}
            hidden_frames = {r.label: 0 for r in variants}
            min_cols, empty = 10 ** 6, 0
            for _ in range(frames):
                d = frame(sc, rng)
                base = edges(read(d, NONE))
                min_cols = min(min_cols, len(base))
                if not base:
                    empty += 1
                    continue
                for r in variants:
                    got = edges(read(d, r))
                    lost = [k for k, c in base.items()
                            if k not in got or abs(got[k] - c) > row_step(g0, c)]
                    hidden = [k for k in lost if k not in got or got[k] > base[k]]
                    kept[r.label] += not lost
                    lost_cols[r.label] += len(lost)
                    hidden_cols[r.label] += len(hidden)
                    nearer_cols[r.label] += len(lost) - len(hidden)
                    hidden_frames[r.label] += bool(hidden)
            out[sc.name] = {"frames": frames, "frames_without_lip": empty,
                            "min_lip_columns": min_cols, "kept_frames": kept,
                            "lost_columns": lost_cols, "nearer_columns": nearer_cols,
                            "hidden_columns": hidden_cols, "hidden_frames": hidden_frames}
    met = {}
    for r in variants:
        met[r.label] = all(v["frames_without_lip"] == 0 and v["kept_frames"][r.label] == frames
                           for v in out.values())
    hides = {r.label: any(v["frames_without_lip"] or v["hidden_frames"][r.label]
                          for v in out.values()) for r in variants}
    return {"cases": out, "met_by_rule": met, "hides_a_lip_by_rule": hides}


MIRROR_1PX = Rules(mirror=True, mirror_px=1.0)


def mirror_px_record(frames: int = FRAMES) -> dict:
    """A record, not a bar: L-mirror matched within one pixel of disparity
    (at 5 m one pixel is ~70 cm of depth, so 10 cm asks the two pixels to
    round to the same disparity). Its L2 share in each mode, and whether it
    keeps the stairwell's lip (L3's (d))."""
    sc, rng = scene("a"), np.random.default_rng(SEED + 1)
    counts = {"walk": [0, 0], "evidence": [0, 0]}
    for _ in range(frames):
        d = frame(sc, rng)
        for i, r in enumerate((NONE, MIRROR_1PX)):
            counts["walk"][i] += len(edges(walk_block(d, r)))
            counts["evidence"][i] += len(edges(evidence_block(d, r)))
    share = {m: round(1.0 - c[1] / c[0], 4) if c[0] else None for m, c in counts.items()}
    kept = {}
    for lip in LIPS_FROM_CENTRE_CM:
        sc, rng = scene("d", lip), np.random.default_rng(SEED + 2 + int(lip) + 7)
        g0, n = geometry(0, False), 0
        for _ in range(frames):
            d = frame(sc, rng)
            base, got = edges(g0.evidence(d)), edges(evidence_block(d, MIRROR_1PX))
            n += bool(base) and all(k in got and abs(got[k] - c) <= row_step(g0, c)
                                    for k, c in base.items())
        kept[f"d@{lip:g}"] = n
    return {"frames": frames, "false_edges": counts, "removed_share": share, "d_kept_frames": kept}


def crop_record() -> dict:
    """L-crop: the nearest floor each walk column sees, for each row cut,
    with the driver's wedge and with L-wedge: the walk's own `col_near`
    (review: the raw floor crossings ignored the block's near and the
    wedge). `corridor_max_cm`: the farthest of the columns the guard judges
    the ring on; `max_cm`: of all columns that see floor."""
    reach = GUARD_DIMS[1] + GUARD_DIMS[2]
    out = {}
    for wedge in (False, True):
        for c in CROPS:
            g = geometry(c, wedge)
            vals = list(g.col_near)
            seen = [v for v in vals if v is not None]
            corridor = []
            for k, v in enumerate(vals):
                b = math.radians(-g.fov_deg / 2.0 + g.fov_deg * (k + 0.5) / g.cols)
                if v is not None and v * abs(math.sin(b)) <= reach:
                    corridor.append(v)
            out[f"{'wedge' if wedge else 'driver'}_crop{c}"] = {
                "centre_cm": vals[COLS // 2], "corridor_max_cm": max(corridor),
                "max_cm": max(seen), "columns_seeing_floor": len(seen), "per_column_cm": vals}
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--frames", type=int, default=FRAMES)
    p.add_argument("--json", help="write the full record here")
    a = p.parse_args(argv)
    if a.frames < 1:
        p.error("--frames must be at least 1")
    t0 = time.time()
    rec = {"mount": {"height_cm": MOUNT.height_cm, "pitch_deg": MOUNT.pitch_deg},
           "l1": l1(a.frames), "l2": l2(a.frames), "l3": l3(a.frames),
           "record_l3_walk": l3(a.frames, lips=WALK_LIPS_FROM_CENTRE_CM, mode="walk"),
           "crop": crop_record(),
           "record_mirror_1px": mirror_px_record(a.frames)}
    rec["seconds"] = round(time.time() - t0, 1)
    if a.json:
        with open(a.json, "w") as f:
            json.dump(rec, f, indent=1)
    short = json.loads(json.dumps(rec))
    for v in short["crop"].values():
        v.pop("per_column_cm")
    print(json.dumps(short, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
