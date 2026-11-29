# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/drop_evidence_synth.py -- 3.249's synthetic stereo frames for E1-E3
(`docs/plans/ros-alignment/3.249-depth-drop-zones.md`).

A ray cast of a floor, optionally ending at a straight lip with a lower floor
past it and a far wall, through the same pinhole model as the driver, then the
stereo noise model the criteria name: true disparity `fB / z`, Gaussian noise
of sd `sigma_px`, rounded to whole pixels (the OAK-D Lite's extended disparity
has no subpixel); a share `mismatch` of pixels replaced by a uniform disparity
in [1, 95]; 0 (no return) where the disparity is under 1 or the depth inside
MinZ. The truth (where the lip is) shares no code with `robot/oakd_depth.py`.

Run as a script for the E1/E2 record:
    python -m tests.drop_evidence_synth out.json
"""

from __future__ import annotations

import math

import numpy as np

from robot.oakd_depth import DepthGeometry, Intrinsics, Mount, Tuning

# The board's calibration (3.222 C), the right camera at 480P.
BOARD = Intrinsics(width=640, height=480, fx=459.6, fy=459.3, cx=348.5, cy=230.2,
                   baseline_cm=7.5)
FB = BOARD.fx * 7.5          # cm px
MIN_Z_CM = 18.0
MAX_DISP = 95               # the mismatches' uniform range (the criteria's [1, 95])
EXT_MAX_DISP = 190          # extended disparity's top (MinZ ~18 cm); run 2 clamped at 95: a bug
PITCHES = (0.0, 2.3, 5.0)
LIPS_CM = (60.0, 100.0, 150.0, 190.0)
ANGLES = (0.0, 30.0, -30.0)
DROP_CM = 18.0
WELL_CM = 90.0


def mount_at(pitch_deg: float) -> Mount:
    return Mount(height_cm=13.6, pitch_deg=pitch_deg, x_cm=9.5, lateral_cm=0.0)


def depth_cm(mount: Mount, intr: Intrinsics = BOARD, lip_cm=None, angle_deg=0.0,
             drop_cm: float = DROP_CM, well_cm: float = WELL_CM) -> np.ndarray:
    """True depth (cm along the optical axis, inf for no surface) of the
    scene in the lens's frame. The lip is a line on the floor `lip_cm` from
    the lens along the direction `angle_deg` (clockwise, 0 ahead) and square
    to it; past it a lower floor `drop_cm` down, then a wall `well_cm` past
    the lip, up to 1 m."""
    u, v = np.meshgrid(np.arange(intr.width, dtype=np.float64),
                       np.arange(intr.height, dtype=np.float64))
    xn = (u - intr.cx) / intr.fx
    yn = (v - intr.cy) / intr.fy
    th = math.radians(mount.pitch_deg)
    fwd = math.cos(th) - yn * math.sin(th)
    up = -math.sin(th) - yn * math.cos(th)
    right = xn
    h = mount.height_cm
    best = np.full(xn.shape, np.inf)

    def take(t, ok):
        np.minimum(best, np.where(ok & (t > 0), t, np.inf), out=best)

    a = math.radians(angle_deg)
    nx, ny = math.cos(a), math.sin(a)          # the lip's normal (ahead, right)
    along = lambda t: t * (fwd * nx + right * ny)   # noqa: E731 -- distance along the normal
    with np.errstate(divide="ignore", invalid="ignore"):
        t_floor = -h / up
        if lip_cm is None:
            take(t_floor, up < 0)
        else:
            take(t_floor, (up < 0) & (along(t_floor) < lip_cm))
            t_low = -(h + drop_cm) / up
            take(t_low, (up < 0) & (along(t_low) >= lip_cm) & (along(t_low) < lip_cm + well_cm))
            dn = fwd * nx + right * ny
            t_riser = lip_cm / dn                     # the riser under the lip
            z_r = h + t_riser * up
            take(t_riser, (dn > 0) & (z_r < 0) & (z_r >= -drop_cm))
            t_wall = (lip_cm + well_cm) / dn
            z_w = h + t_wall * up
            take(t_wall, (dn > 0) & (z_w >= -drop_cm) & (z_w <= 100.0))
    return best


def noisy_mm(z_cm: np.ndarray, rng: np.random.Generator, sigma_px: float = 0.5,
             mismatch: float = 0.01) -> np.ndarray:
    """The noise model: integer disparity, Gaussian sd `sigma_px` before
    rounding, `mismatch` of the pixels a uniform disparity; depth in mm."""
    with np.errstate(divide="ignore"):
        disp = np.where(np.isfinite(z_cm) & (z_cm >= MIN_Z_CM), FB / z_cm, 0.0)
    disp = np.round(disp + rng.normal(0.0, sigma_px, disp.shape))
    swap = rng.random(disp.shape) < mismatch
    disp = np.where(swap, rng.integers(1, MAX_DISP + 1, disp.shape), disp)
    disp = np.where(disp > EXT_MAX_DISP, 0.0, disp)        # past the search: no return
    with np.errstate(divide="ignore"):
        z = np.where(disp >= 1, FB / disp, 0.0)
    z = np.where((z >= MIN_Z_CM) & (z < 6553.0), z, 0.0)
    return np.round(z * 10.0).astype(np.uint16)


def lip_columns(geom: DepthGeometry, lip_cm: float, angle_deg: float) -> dict:
    """Truth, by column: where each column's centre ray meets the lip line on
    the floor (range from the lens, cm), for columns that do so inside the
    camera's view (a floor crossing the geometry has, within 200 cm)."""
    a = math.radians(angle_deg)
    out = {}
    fr = geom._floor_range
    col = geom._floor_col
    for k in range(geom.cols):
        b = math.radians(-geom.fov_deg / 2.0 + geom.fov_deg * (k + 0.5) / geom.cols)
        c = math.cos(b - a)
        if c <= 1e-6:
            continue
        r = lip_cm / c
        sel = (col == k) & np.isfinite(fr)
        if not sel.any() or r > 200.0 or r < fr[sel].min() or r > fr[sel].max():
            continue
        out[k] = r
    return out


def row_step(geom: DepthGeometry, r: float) -> float:
    h = geom.mount.height_cm
    return (r * r + h * h) * geom._s / (h * geom.intr.fy)


def e1(frames: int = 500, seed: int = 3249, thresholds=(4.0, 6.0, 8.0)) -> dict:
    """Flat floor: evidence columns per frame at each threshold and pitch."""
    rng = np.random.default_rng(seed)
    out = {}
    for pitch in PITCHES:
        m = mount_at(pitch)
        z = depth_cm(m)
        geoms = {e: DepthGeometry(BOARD, m, Tuning(evidence_cm=e)) for e in thresholds}
        counts = {e: 0 for e in thresholds}
        frames_hit = {e: 0 for e in thresholds}
        for _ in range(frames):
            d = noisy_mm(z, rng)
            for e, g in geoms.items():
                n = sum(zone["status"] == "range" for zone in g.evidence(d)["zones"])
                counts[e] += n
                frames_hit[e] += n > 0
        out[str(pitch)] = {str(e): {"columns": counts[e], "frames_with_any": frames_hit[e],
                                    "frames": frames} for e in thresholds}
    return out


def e2(frames: int = 50, seed: int = 32492, pitch: float = 2.3) -> dict:
    """Each lip: per frame, columns with evidence; of the truth's columns, the
    share reading within [lip - 5, lip + one row step + 5]."""
    rng = np.random.default_rng(seed)
    m = mount_at(pitch)
    g = DepthGeometry(BOARD, m)
    out = {}
    for lip in LIPS_CM:
        for ang in ANGLES:
            z = depth_cm(m, lip_cm=lip, angle_deg=ang)
            truth = lip_columns(g, lip, ang)
            min_cols, good, total, worst_over = 10 ** 6, 0, 0, -math.inf
            for _ in range(frames):
                zones = g.evidence(noisy_mm(z, rng))["zones"]
                seen = [k for k, zz in enumerate(zones) if zz["status"] == "range"]
                min_cols = min(min_cols, len(seen))
                for k, r in truth.items():
                    total += 1
                    zz = zones[k]
                    if zz["status"] == "range":
                        d = zz["distance_cm"]
                        if r - 5.0 <= d <= r + row_step(g, r) + 5.0:
                            good += 1
                        worst_over = max(worst_over, d - r)
            out[f"{lip:g}@{ang:g}"] = {"truth_columns": len(truth), "min_columns_a_frame": min_cols,
                                       "share_within": round(good / total, 4) if total else None,
                                       "worst_past_lip_cm": round(worst_over, 1)}
    return out


def e3(frames: int = 500, seed: int = 32493, pitch: float = 2.3) -> dict:
    """E3: flat noisy frames through the driver into the drop guard in
    evidence mode, the robot moving 2 cm a frame: confirmed edges and drop
    refusals (forward and astern) counted."""
    from robot.drop_guard import DropGuard

    class Body:
        pos = 0.0

        def get_wheel_state(self):
            return {"usable": True, "left": {"position_rad": self.pos},
                    "right": {"position_rad": self.pos}, "wheel_radius_m": 0.04}

        def get_odometry(self):
            return {"usable": True, "heading_deg": 0.0}

    rng = np.random.default_rng(seed)
    m = mount_at(pitch)
    geom, z = DepthGeometry(BOARD, m), depth_cm(m)
    g, body = DropGuard(12.65, 11.55, 3.0), Body()
    refusals = {"forward": 0, "astern": 0, "turn": 0}
    for _ in range(frames):
        g.update(body, {"drop": geom.blocks(noisy_mm(z, rng), drop="evidence")["drop"]})
        refusals["forward"] += g.clearance(+1, 17.0)[0] is not None
        refusals["astern"] += g.clearance(-1, 17.0)[0] is not None
        refusals["turn"] += g.pivot_blocked(2.0) is not None or g.pivot_blocked(-2.0) is not None
        body.pos += 0.02 / 0.04
    return {"frames": frames, "confirmed": g.confirmed, "refusals": refusals}


def main(argv):
    import json
    import time
    t0 = time.time()
    rec = {"e1": e1(), "e2": e2()}
    rec["seconds"] = round(time.time() - t0, 1)
    with open(argv[0], "w") as f:
        json.dump(rec, f, indent=1)
    print(json.dumps(rec, indent=1))


if __name__ == "__main__":
    import sys
    main(sys.argv[1:])
