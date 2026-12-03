# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.252.B (N-B) on the Rover, NO MOTION (the user present): where the OAK-D's
floor band reads things on open floor, and what 3.252's hazard path makes of
them. Per frame, from the device's open:

* the band's range zones by range from the lens (20-25, 25-30, 30-35, 35-50,
  50-150 cm) and the forward room each leaves (`robot/safety.py`'s corridor
  rule: what the D-pad's FORWARD was clamped by);
* the image rows of the "thing" pixels nearer than 35 cm (share in the
  bottom 40 rows);
* what `brain/hazards.py` `band_points()` would mark with the lidar seeing
  past everything (open floor), at `BAND_NEAR_CM` and at 20 cm (before 3.252);
* the frame's return share, and (live, `--exposure`) the right mono camera's
  exposure time and ISO, for the frame-10 step 3.249 B1 saw; with `--save`,
  the device's per-pixel stereo confidence map beside each depth frame, so a
  near-field rule can be fitted on confidence rather than on range.

    PYTHONPATH=. python evaluations/near-field-3252/board_nb.py --open-floor [--frames 60] [--preset high_density|high_accuracy] [--exposure] [--save f.npz] [--still f.png]
    PYTHONPATH=. python evaluations/near-field-3252/board_nb.py --sock-cm 60      # a sock taped 60 cm ahead of the lens
    PYTHONPATH=. python evaluations/near-field-3252/board_nb.py --replay ~/b1-open.npz   # 3.249 B1's frames, intrinsics from the device

Before it (CLAUDE.md 3c, 6): `python tools/jetson/board_lock.py hold --why
"3.252 N-B"`, `sudo systemctl stop picar-stack picar-ngrok` (the stack holds
the OAK-D), the local VLM held with `tools/jetson/vlm_hold.sh`; after, all
put back as found and the lock released. The section file's run-book has the
order.

The mount defaults are D-4's (13.6 cm, 2.3 deg, 9.5 cm ahead): pass the
plane fit's. Frames stay on the board (a home's floor). `--exposure`,
`--preset` and `--still` build their own pipeline (OakdSource's settings plus
the right mono out) and have NOT run on the board yet: if one fails, run
without it and record that.
"""

import argparse
import json
import math
import time

import numpy as np

from brain.hazards import BAND_NEAR_CM, band_points
from robot.oakd_depth import COLS, FOV_DEG, DepthGeometry, Intrinsics, Mount, OakdSource
from robot.safety import _corridor_room

BINS = ((20, 25), (25, 30), (30, 35), (35, 50), (50, 151))
BOTTOM_ROWS = 40
POSE = {"usable": True, "x_m": 0.0, "y_m": 0.0, "heading_deg": 0.0}
OPEN_SCAN = {"usable": True, "angle_min_deg": -180.0, "angle_increment_deg": 1.0,
             "ranges_m": [math.inf] * 360}


class _MonoSource:
    """OakdSource's depth pipeline plus the right mono camera's frames, for
    exposure and ISO (`--exposure`, `--still`) and a preset choice. Not yet
    run on the board."""

    def __init__(self, preset: str, fps: float = 15.0):
        import depthai as dai
        p = dai.Pipeline()
        left, right = p.create(dai.node.MonoCamera), p.create(dai.node.MonoCamera)
        left.setBoardSocket(dai.CameraBoardSocket.CAM_B)
        right.setBoardSocket(dai.CameraBoardSocket.CAM_C)
        res = dai.MonoCameraProperties.SensorResolution.THE_480_P
        for cam in (left, right):
            cam.setResolution(res)
            cam.setFps(fps)
        stereo = p.create(dai.node.StereoDepth)
        stereo.setDefaultProfilePreset(getattr(dai.node.StereoDepth.PresetMode, preset.upper()))
        stereo.setExtendedDisparity(True)
        stereo.setLeftRightCheck(True)
        stereo.setSubpixel(False)
        stereo.initialConfig.setMedianFilter(dai.MedianFilter.KERNEL_7x7)
        stereo.setDepthAlign(dai.CameraBoardSocket.CAM_C)
        left.out.link(stereo.left)
        right.out.link(stereo.right)
        for name, src in (("depth", stereo.depth), ("right", stereo.syncedRight),
                          ("conf", stereo.confidenceMap)):
            x = p.create(dai.node.XLinkOut)
            x.setStreamName(name)
            src.link(x.input)
        self._device = dai.Device(p)
        calib = self._device.readCalibration()
        m = calib.getCameraIntrinsics(dai.CameraBoardSocket.CAM_C, 640, 480)
        self._intr = Intrinsics(width=640, height=480, fx=m[0][0], fy=m[1][1], cx=m[0][2],
                                cy=m[1][2], baseline_cm=7.5)
        self._qd = self._device.getOutputQueue("depth", maxSize=4, blocking=True)
        self._qr = self._device.getOutputQueue("right", maxSize=4, blocking=True)
        self._qc = self._device.getOutputQueue("conf", maxSize=4, blocking=True)
        self.last_right = None
        self.confidence = []          # per frame, saved beside the depth (`--save`)

    def intrinsics(self):
        return self._intr

    def read(self):
        d = self._qd.get()
        r = self._qr.get()
        self.last_right = r
        self.confidence.append(self._qc.get().getFrame().copy())
        return d.getFrame(), {"exposure_us": r.getExposureTime().total_seconds() * 1e6,
                              "iso": r.getSensitivity()}

    def close(self):
        self._device.close()


def _frame_row(geom, mount, depth):
    band = geom.blocks(depth, drop="off")["floor"]
    hist = {f"{lo}-{hi}": 0 for lo, hi in BINS}
    rooms = []
    for k, z in enumerate(band["zones"]):
        if z["status"] != "range":
            continue
        d = z["distance_cm"]
        for lo, hi in BINS:
            if lo <= d < hi:
                hist[f"{lo}-{hi}"] += 1
        b = math.radians(z["bearing_deg"])
        room = _corridor_room(mount.x_cm + d * math.cos(b), abs(d * math.sin(b)))
        if room is not None:
            rooms.append(room)
    s = geom._s
    dv = geom._strided(depth)
    thing = (dv >= geom._thing_lo) & (dv <= geom._thing_hi)
    z = dv.astype(np.float32) * 0.1
    near = thing & (z * geom._rpz_f < BAND_NEAR_CM)
    w = geom._xn.shape[1]
    rows = (np.flatnonzero(near) // w) * s
    bottom = float(np.mean(rows >= depth.shape[0] - BOTTOM_ROWS)) if rows.size else None
    d2 = depth[::s, ::s]
    return {"band_range_zones": sum(hist.values()), "by_range_cm": hist,
            "forward_room_cm": round(min(rooms), 1) if rooms else None,
            "near_thing_pixels": int(near.sum()),
            "near_thing_bottom_share": None if bottom is None else round(bottom, 3),
            "near_thing_row_min": int(rows.min()) if rows.size else None,
            "marked_3252": len(band_points(band, OPEN_SCAN, POSE, __import__("tests.rover_geometry", fromlist=["BODY"]).BODY.lidar.x_m)),
            "marked_before": len(band_points(band, OPEN_SCAN, POSE, __import__("tests.rover_geometry", fromlist=["BODY"]).BODY.lidar.x_m, near_cm=0.0)),
            "return_share": round(float(np.count_nonzero(d2)) / d2.size, 3)}, band


def _sock_hit(band, mount, sock_cm):
    """Any band range zone within 10 cm of a sock taped `sock_cm` ahead of
    the lens on the centre line, marked by 3.252's rule."""
    pts = band_points(band, OPEN_SCAN, POSE, __import__("tests.rover_geometry", fromlist=["BODY"]).BODY.lidar.x_m)
    # POSE faces -y; the lens is mount.x_cm ahead of the centre.
    want = (0.0, -(mount.x_cm + sock_cm) / 100.0)
    return any(math.hypot(x - want[0], y - want[1]) <= 0.10 for x, y in pts)


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--open-floor", action="store_true")
    g.add_argument("--sock-cm", type=float, help="a sock taped this far ahead of the lens, centre line")
    g.add_argument("--replay", help="an .npz of depth frames (3.249 B1's), intrinsics from the device")
    ap.add_argument("--height", type=float, default=13.6)
    ap.add_argument("--pitch", type=float, default=2.3)
    ap.add_argument("--x", type=float, default=9.5)
    ap.add_argument("--lateral", type=float, default=0.0)
    ap.add_argument("--frames", type=int, default=60)
    ap.add_argument("--preset", default="high_density", choices=("high_density", "high_accuracy"))
    ap.add_argument("--exposure", action="store_true", help="log the right mono's exposure and ISO")
    ap.add_argument("--still", help="save the last right mono frame (png) to look at the bottom rows")
    ap.add_argument("--save")
    a = ap.parse_args()
    mount = Mount(height_cm=a.height, pitch_deg=a.pitch, x_cm=a.x, lateral_cm=a.lateral)
    own = a.exposure or a.still or a.preset != "high_density"
    src = _MonoSource(a.preset) if own else OakdSource(fps=15.0)
    try:
        geom = DepthGeometry(src.intrinsics(), mount, cols=COLS, fov_deg=FOV_DEG)
        frames = np.load(a.replay)["depth"] if a.replay else None
        rows, saved, last = [], [], time.monotonic()
        n = len(frames) if frames is not None else a.frames
        for i in range(n):
            extra = {}
            if frames is not None:
                depth = frames[i]
            else:
                got = src.read()
                if got is None:
                    if time.monotonic() - last > 5.0:
                        raise SystemExit("no frame from the OAK-D for 5 s")
                    time.sleep(0.005)
                    continue
                last = time.monotonic()
                depth, meta = got
                if isinstance(meta, dict):
                    extra = meta
                saved.append(depth.copy())
            row, band = _frame_row(geom, mount, depth)
            row.update(frame=i + 1, **extra)
            if a.sock_cm is not None:
                row["sock_marked"] = _sock_hit(band, mount, a.sock_cm)
            rows.append(row)
            print(json.dumps(row), flush=True)
        if a.save and saved:
            conf = getattr(src, "confidence", None)
            extra = {"confidence": np.stack(conf)} if conf else {}
            np.savez_compressed(a.save, depth=np.stack(saved), **extra)
        if a.still and getattr(src, "last_right", None) is not None:
            import cv2
            cv2.imwrite(a.still, src.last_right.getCvFrame())
        near = sum(r["by_range_cm"]["20-25"] + r["by_range_cm"]["25-30"] + r["by_range_cm"]["30-35"]
                   for r in rows)
        total = sum(r["band_range_zones"] for r in rows)
        out = {"frames": len(rows), "mount": [a.height, a.pitch, a.x, a.lateral], "preset": a.preset,
               "band_zones_total": total, "near_share_under_35": round(near / total, 3) if total else None,
               "frames_marked_3252": sum(r["marked_3252"] > 0 for r in rows),
               "frames_marked_before": sum(r["marked_before"] > 0 for r in rows),
               "frames_forward_room_le_20": sum(r["forward_room_cm"] is not None
                                                and r["forward_room_cm"] <= 20 for r in rows)}
        if a.sock_cm is not None:
            out["sock_marked_share"] = round(sum(r["sock_marked"] for r in rows) / len(rows), 3)
        print(json.dumps(out))
    finally:
        src.close()


if __name__ == "__main__":
    main()
