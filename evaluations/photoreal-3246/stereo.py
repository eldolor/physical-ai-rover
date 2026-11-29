# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.246 stage 1: rendered pair -> 8-bit sensor images -> SGBM depth ->
P1's return share and P2's drop edges, through today's `robot/oakd_depth.py`.

Run from the repo root with the repo's venv:

    python evaluations/photoreal-3246/stereo.py RENDER_DIR [--png OUT]

Every setting is amendment 1's, fixed before the measured renders.
"""
import argparse
import glob
import json
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from robot.oakd_depth import DepthGeometry, Intrinsics, Mount  # noqa: E402

W, H, F, B_CM = 640, 480, 433.0, 7.5
INTR = Intrinsics(width=W, height=H, fx=F, fy=F, cx=320.0, cy=240.0, baseline_cm=B_CM)
NEAR_V = (380, 480)          # 3.222's near-floor rows
BANDS = 10                   # 64 px columns


def sensor(lum, scale, seed):
    """Linear luminance -> the 8-bit mono image (amendment 1)."""
    x = np.clip(lum * scale, 0, None)
    srgb = np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1 / 2.4) - 0.055)
    dn = np.clip(srgb, 0, 1) * 255.0
    dn = dn + np.random.default_rng(seed).normal(0, 2.0, dn.shape)
    return np.clip(np.round(dn), 0, 255).astype(np.uint8)


def exposure(left, right):
    """One scale for the pair (the device exposes both alike): mean 0.18."""
    return 0.18 / max(1e-6, float((left.mean() + right.mean()) / 2))


def matcher():
    blk = 5
    return cv2.StereoSGBM_create(minDisparity=0, numDisparities=192, blockSize=blk,
                                 P1=8 * blk * blk, P2=32 * blk * blk, disp12MaxDiff=1,
                                 uniquenessRatio=10, speckleWindowSize=100, speckleRange=2,
                                 mode=cv2.STEREO_SGBM_MODE_SGBM_3WAY)


def depth_right(left8, right8, sgbm):
    """Depth aligned to the RIGHT camera (Intrinsics.baseline_cm's rule):
    match the mirrored pair so the right image is the reference."""
    # OpenCV leaves the reference's first numDisparities columns unmatched;
    # the device does not. Pad both mirrored images with that many flat
    # columns, so a reference pixel whose match falls off the other image
    # finds only the flat pad (no return), as on the device, and crop.
    pad = 192
    r = np.pad(right8[:, ::-1], ((0, 0), (pad, 0)), constant_values=0)
    l = np.pad(left8[:, ::-1], ((0, 0), (pad, 0)), constant_values=0)
    disp = sgbm.compute(r, l)[:, pad:][:, ::-1].astype(np.float32) / 16.0
    # A match must land inside the left image (u + d < W): one found in the
    # pad is no return, as on the device (review).
    u = np.arange(W, dtype=np.float32)[None, :]
    disp[u + disp >= W] = 0
    with np.errstate(divide="ignore"):
        z_mm = np.where(disp > 0, F * B_CM * 10.0 / disp, 0)
    return np.clip(z_mm, 0, 65535).astype(np.uint16)


def return_share(depth):
    near = depth[NEAR_V[0]:NEAR_V[1]] > 0
    return [round(float(c.mean()), 3) for c in np.array_split(near, BANDS, axis=1)]


def frames(render_dir):
    lefts = sorted(glob.glob(os.path.join(render_dir, "pose_*_left.npy")))
    for lp in lefts:
        rp = lp.replace("_left.npy", "_right.npy")
        if os.path.exists(rp):
            yield int(os.path.basename(lp).split("_")[1]), np.load(lp), np.load(rp)


def analyse(render_dir, png=None):
    sgbm = matcher()
    geo = DepthGeometry(INTR, Mount())
    out = []
    for i, l, r in frames(render_dir):
        s = exposure(l, r)
        l8, r8 = sensor(l, s, 2 * i), sensor(r, s, 2 * i + 1)
        d = depth_right(l8, r8, sgbm)
        drop = geo.blocks(d)["drop"]["zones"]
        edges = [z for z in drop if z.get("kind") == "edge"]
        floor = geo.blocks(d)["floor"]["zones"]
        out.append({"pose": i, "share": return_share(d),
                    "edges": len(edges), "edge_cm": [z["distance_cm"] for z in edges],
                    "drop": [z.get("kind") or z["status"] for z in drop],
                    "floor_near_cm": min([z["distance_cm"] for z in floor
                                          if z["status"] == "range"], default=None),
                    "saturated": round(float((r8 >= 250).mean()), 4)})
        if png:
            os.makedirs(png, exist_ok=True)
            vis = np.clip(d.astype(np.float32) / 3000.0 * 255, 0, 255).astype(np.uint8)
            vis = cv2.applyColorMap(255 - vis, cv2.COLORMAP_TURBO)
            vis[d == 0] = 0
            cv2.imwrite(os.path.join(png, f"pose_{i:02d}.png"),
                        np.hstack([cv2.cvtColor(r8, cv2.COLOR_GRAY2BGR), vis]))
    return out


def summary(rows):
    med = np.median(np.array([r["share"] for r in rows]), axis=0).round(3).tolist()
    judged = med[:8]           # amendment 2: bands 9-10 are the stereo wedge
    return {"frames": len(rows), "median_share": med,
            "bands_1_8_le_035": sum(v <= 0.35 for v in judged),
            "bands_1_8_ge_085": sum(v >= 0.85 for v in judged),
            "frames_with_edge": sum(r["edges"] > 0 for r in rows),
            "edges_per_frame": round(float(np.mean([r["edges"] for r in rows])), 2)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("render_dir")
    ap.add_argument("--png")
    ap.add_argument("--json")
    a = ap.parse_args()
    rows = analyse(a.render_dir, a.png)
    res = {"dir": os.path.basename(a.render_dir.rstrip("/")), "summary": summary(rows), "frames": rows}
    print(json.dumps(res["summary"]))
    if a.json:
        with open(a.json, "w") as f:
            json.dump(res, f, indent=1)
