# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.249 B1 on the Rover, no motion (the user present): 30 OAK-D frames
through the evidence geometry, with the lip taped at a known distance (or
none, on open floor). Prints per frame the columns with evidence, their
crossings, the share within +/-10 cm of the tape among the columns whose
centre ray meets the lip, and the frame's return share (the 2% blind rule).
The frames are kept for replay (`--save`), on the board only (a home's floor).

    python evaluations/drops-3249/board_b1.py --lip-cm 100 [--height 13.6 --pitch 2.3 --x 9.5 --lateral 0] [--save f.npz]
    python evaluations/drops-3249/board_b1.py --open-floor
"""

import argparse
import json
import math
import time

import numpy as np

from robot.oakd_depth import BLIND_SHARE, EVIDENCE_FAR_CM, DepthGeometry, Mount, OakdSource


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lip-cm", type=float, help="the taped lip's distance from the lens, square ahead")
    ap.add_argument("--open-floor", action="store_true")
    ap.add_argument("--height", type=float, default=13.6)
    ap.add_argument("--pitch", type=float, default=2.3)
    ap.add_argument("--x", type=float, default=9.5, help="lens ahead of the centre, cm (DEPTH_X_CM)")
    ap.add_argument("--lateral", type=float, default=0.0, help="lens right of centre, cm (DEPTH_LATERAL_CM)")
    ap.add_argument("--frames", type=int, default=30)
    ap.add_argument("--save")
    a = ap.parse_args()
    if (a.lip_cm is None) == (not a.open_floor):
        ap.error("one of --lip-cm or --open-floor")
    src = OakdSource(fps=15.0)
    try:
        geom = DepthGeometry(src.intrinsics(), Mount(height_cm=a.height, pitch_deg=a.pitch,
                                                     x_cm=a.x, lateral_cm=a.lateral))
        truth = {}
        if a.lip_cm is not None:
            fr, col = geom._floor_range, geom._floor_col
            for k in range(geom.cols):
                c = math.cos(math.radians(-geom.fov_deg / 2 + geom.fov_deg * (k + 0.5) / geom.cols))
                r = a.lip_cm / c
                sel = (col == k) & np.isfinite(fr)
                if sel.any() and fr[sel].min() <= r <= min(EVIDENCE_FAR_CM, fr[sel].max()):
                    truth[k] = r
        if a.lip_cm is not None and not truth:
            raise SystemExit(f"no column's ray meets a lip at {a.lip_cm:g} cm inside "
                             f"{EVIDENCE_FAR_CM:g} cm: nothing to score")
        frames, rows, last = [], [], time.monotonic()
        while len(rows) < a.frames:
            got = src.read()
            if got is None:
                if time.monotonic() - last > 5.0:
                    raise SystemExit("no frame from the OAK-D for 5 s")
                time.sleep(0.005)
                continue
            last = time.monotonic()
            depth, _ = got
            frames.append(depth.copy())
            zones = geom.evidence(depth)["zones"]
            seen = {k: z["distance_cm"] for k, z in enumerate(zones) if z["status"] == "range"}
            within = sum(1 for k, r in truth.items() if k in seen and abs(seen[k] - r) <= 10.0)
            d = depth[::geom._s, ::geom._s]
            rows.append({"evidence_columns": len(seen),
                         "nearest_cm": min(seen.values()) if seen else None,
                         "truth_columns": len(truth),
                         "share_within_10cm": round(within / len(truth), 3) if truth else None,
                         "return_share": round(float(np.count_nonzero(d)) / d.size, 3),
                         "blind": all(z["status"] == "unusable" for z in zones)})
            print(json.dumps(rows[-1]))
        if a.save:
            np.savez_compressed(a.save, depth=np.stack(frames))
        shares = [r["share_within_10cm"] for r in rows if r["share_within_10cm"] is not None]
        print(json.dumps({"frames": len(rows), "blind_share_rule": BLIND_SHARE,
                          "frames_with_evidence": sum(r["evidence_columns"] > 0 for r in rows),
                          "median_share_within_10cm": (sorted(shares)[len(shares) // 2]
                                                       if shares else None)}))
    finally:
        src.close()


if __name__ == "__main__":
    main()
