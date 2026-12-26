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

3.252.E (amendment 4), each option for F's arms, none needs the others:
    --lights BASE,HEAD     T:132 {IO4: BASE, IO5: HEAD} before the first frame, 0,0 after the
                           last and on any failure; over ROBOT_COMMAND_URL (http://<ip>) if set,
                           else the serial port ROBOT_SERIAL. Live only.
    --blocks N             with --lights: the lamps alternate on/off every N frames (on first)
    --confidence 0-255     stereo confidence threshold (lower is stricter in depthai)
    --exposure-us US --iso ISO   the mono pair's manual exposure (both given)
    --crop-bottom ROWS     replay only: the bottom ROWS of each depth frame read as no return
    --align cam_a          depth aligned to the centre camera (this script only)
    phantom_share          in the summary: band columns holding a thing at 20-35 cm, frames 10 on

3.252.K (amendment 6), the stereo's own filters, live only; with none given the
config is what it was (the defaults are in the section's K log). Each sets only
the filter's enable or limits; its other values stay the preset's:
    --brightness MIN,MAX   brightness filter (0-256): depth dropped where the mono pixel is outside
    --spatial on|off       spatial (edge-preserving, hole-filling) filter
    --temporal on|off      temporal filter (holds values across frames: `on` is refused with --blocks)
    --speckle on|off       speckle filter
    --range-mm MIN,MAX     threshold filter: depth outside (mm, 0-65535) is dropped

Before it (CLAUDE.md 3c, 6): `python tools/jetson/board_lock.py hold --why
"3.252 N-B"`, `sudo systemctl stop picar-stack picar-ngrok` (the stack holds
the OAK-D), the local VLM held with `tools/jetson/vlm_hold.sh`; after, all
put back as found and the lock released. The section file's run-book has the
order.

The mount defaults are D-4's (13.6 cm, 2.3 deg, 9.5 cm ahead): pass the
plane fit's. Frames stay on the board (a home's floor). `--exposure`,
`--preset`, `--still`, `--confidence`, `--exposure-us`, `--align` and the five
filter flags build their own pipeline (OakdSource's settings plus the right
mono and confidence outs) and have NOT run on the board yet: if one fails, run
without it and record that. A control arm compared with one of them takes
`--exposure`, so both arms run that pipeline.
"""

import argparse
import json
import math
import os
import sys
import time
from types import SimpleNamespace

import numpy as np

from brain.hazards import BAND_NEAR_CM, band_points
from robot.oakd_depth import COLS, FOV_DEG, DepthGeometry, Intrinsics, Mount, OakdSource
from robot.safety import _corridor_room

BINS = ((20, 25), (25, 30), (30, 35), (35, 50), (50, 151))
BOTTOM_ROWS = 40
POSE = {"usable": True, "x_m": 0.0, "y_m": 0.0, "heading_deg": 0.0}
OPEN_SCAN = {"usable": True, "angle_min_deg": -180.0, "angle_increment_deg": 1.0,
             "ranges_m": [math.inf] * 360}


class SeqMatcher:
    """Pairs frames of several streams by sequence number. A set is handed out
    once every stream holds that number; a number older than the one handed
    out, or pushed out of a full buffer, is dropped and counted (`dropped`):
    a confidence map fitted on a depth frame one frame off is worse than none."""

    MAX_PENDING = 16

    def __init__(self, names):
        self.names = tuple(names)
        self._buf = {}                 # seq -> {name: frame}
        self._last = None              # the newest seq handed out
        self.dropped = 0               # sequence numbers abandoned without all partners

    def pending(self) -> int:
        return len(self._buf)

    def push(self, name, seq, frame):
        if self._last is not None and seq <= self._last:
            return                         # a straggler of a set already counted as dropped
        self._buf.setdefault(seq, {})[name] = frame
        while len(self._buf) > self.MAX_PENDING:
            self._buf.pop(min(self._buf))
            self.dropped += 1

    def pop(self):
        done = sorted(q for q, f in self._buf.items() if len(f) == len(self.names))
        if not done:
            return None
        seq = done[0]
        for old in [q for q in self._buf if q < seq]:     # older, still incomplete: gone
            del self._buf[old]
            self.dropped += 1
        got = self._buf.pop(seq)
        self._last = seq
        return tuple(got[n] for n in self.names)


class _MonoSource:
    """OakdSource's depth pipeline plus the right mono camera's frames, for
    exposure and ISO (`--exposure`, `--still`) and a preset choice. Not yet
    run on the board."""

    def __init__(self, preset: str, fps: float = 15.0, confidence=None, exposure_us=None,
                 iso=None, align: str = "right", filters=None):
        import depthai as dai
        p = dai.Pipeline()
        left, right = p.create(dai.node.MonoCamera), p.create(dai.node.MonoCamera)
        left.setBoardSocket(dai.CameraBoardSocket.CAM_B)
        right.setBoardSocket(dai.CameraBoardSocket.CAM_C)
        res = dai.MonoCameraProperties.SensorResolution.THE_480_P
        for cam in (left, right):
            cam.setResolution(res)
            cam.setFps(fps)
            if exposure_us is not None:
                cam.initialControl.setManualExposure(int(exposure_us), int(iso))
        stereo = p.create(dai.node.StereoDepth)
        stereo.setDefaultProfilePreset(getattr(dai.node.StereoDepth.PresetMode, preset.upper()))
        stereo.setExtendedDisparity(True)
        stereo.setLeftRightCheck(True)
        stereo.setSubpixel(False)
        stereo.initialConfig.setMedianFilter(dai.MedianFilter.KERNEL_7x7)
        socket = dai.CameraBoardSocket.CAM_A if align == "cam_a" else dai.CameraBoardSocket.CAM_C
        stereo.setDepthAlign(socket)
        if align == "cam_a":
            stereo.setOutputSize(640, 480)
        if confidence is not None:
            stereo.initialConfig.setConfidenceThreshold(int(confidence))
        if filters:
            apply_filters(stereo, filters)
        left.out.link(stereo.left)
        right.out.link(stereo.right)
        for name, src in (("depth", stereo.depth), ("right", stereo.syncedRight),
                          ("conf", stereo.confidenceMap)):
            x = p.create(dai.node.XLinkOut)
            x.setStreamName(name)
            src.link(x.input)
        self._device = dai.Device(p)
        calib = self._device.readCalibration()
        m = calib.getCameraIntrinsics(socket, 640, 480)
        # the driver's rule for the baseline (the blind wedge), so the two pipelines
        # differ by the options asked and not by the geometry
        baseline = OakdSource._baseline_cm(SimpleNamespace(_dai=dai), calib)
        self._intr = Intrinsics(width=640, height=480, fx=m[0][0], fy=m[1][1], cx=m[0][2],
                                cy=m[1][2], baseline_cm=baseline)
        self._qd = self._device.getOutputQueue("depth", maxSize=4, blocking=True)
        self._qr = self._device.getOutputQueue("right", maxSize=4, blocking=True)
        self._qc = self._device.getOutputQueue("conf", maxSize=4, blocking=True)
        self.last_right = None
        self.confidence = []          # per frame, saved beside the depth (`--save`)
        self._match = SeqMatcher(("depth", "right", "conf"))

    def intrinsics(self):
        return self._intr

    def read(self):
        """One depth frame with its right-mono and confidence partners, matched
        by sequence number, never by arrival order. None until a full set
        exists, so run()'s 5 s guard can fire on a stall."""
        for name, q in (("depth", self._qd), ("right", self._qr), ("conf", self._qc)):
            f = q.tryGet()
            while f is not None:
                self._match.push(name, f.getSequenceNum(), f)
                f = q.tryGet()
        got = self._match.pop()
        if got is None:
            return None
        d, r, c = got
        self.last_right = r
        self.confidence.append(c.getFrame().copy())
        return d.getFrame(), {"exposure_us": r.getExposureTime().total_seconds() * 1e6,
                              "iso": r.getSensitivity()}

    @property
    def unmatched_dropped(self) -> int:
        return self._match.dropped

    @property
    def backlog(self) -> int:
        """Sequence numbers held in the matcher, older than the next frame read."""
        return self._match.pending()

    def close(self):
        self._device.close()


def parse_pair(flag: str, text: str, top: int):
    try:
        lo, hi = (int(x) for x in text.split(","))
    except ValueError:
        raise SystemExit(f"{flag} wants MIN,MAX, got {text!r}") from None
    if not 0 <= lo < hi <= top:
        raise SystemExit(f"{flag} wants 0 <= MIN < MAX <= {top}, got {text!r}")
    return lo, hi


def filter_options(a) -> dict:
    """The 3.252.K filter flags given, keyed as `apply_filters` takes them."""
    out = {}
    for name in ("spatial", "temporal", "speckle"):
        v = getattr(a, name)
        if v is not None:
            out[name] = v == "on"
    if a.brightness is not None:
        out["brightness"] = parse_pair("--brightness", a.brightness, 256)
    if a.range_mm is not None:
        out["range_mm"] = parse_pair("--range-mm", a.range_mm, 65535)
    return out


def apply_filters(stereo, filters: dict) -> None:
    """Read the stereo node's config, change only what was asked, write it back
    (depthai 2.x's way to reach the post-processing filters, as OakdSource does
    for decimation). Call it after the preset and the other setters."""
    cfg = stereo.initialConfig.get()
    pp = cfg.postProcessing
    for name, value in filters.items():
        if name == "brightness":
            pp.brightnessFilter.minBrightness, pp.brightnessFilter.maxBrightness = value
        elif name == "range_mm":
            pp.thresholdFilter.minRange, pp.thresholdFilter.maxRange = value
        else:
            getattr(pp, f"{name}Filter").enable = value
    stereo.initialConfig.set(cfg)


class _SerialLights:
    """T:132 over the board's serial port (the stack is stopped, so the port is free)."""

    def __init__(self, port: str):
        from robot.serial_port import open_serial
        self._fd = open_serial(port, 115200)

    def send(self, cmd: dict) -> None:
        os.write(self._fd, (json.dumps(cmd) + "\n").encode())

    def close(self) -> None:
        os.close(self._fd)


class _HttpLights:
    """T:132 over the board's web route (`ROBOT_COMMAND_URL`, 3.217)."""

    def __init__(self, url: str):
        from robot.board_http import HttpCommandSender
        self._h = HttpCommandSender(url)

    def send(self, cmd: dict) -> None:
        self._h.submit(cmd)
        if not self._h.flush(2.0):
            raise RuntimeError(f"the board did not take {cmd} in 2 s")

    def close(self) -> None:
        self._h.flush(2.0)            # close() drops what is still queued
        self._h.close()


def open_lights(env=None):
    """The board's command route, as the robot server picks it: the web route
    if `ROBOT_COMMAND_URL` is set, else `ROBOT_SERIAL`."""
    env = os.environ if env is None else env
    if env.get("ROBOT_COMMAND_URL"):
        return _HttpLights(env["ROBOT_COMMAND_URL"])
    if env.get("ROBOT_SERIAL"):
        return _SerialLights(env["ROBOT_SERIAL"])
    raise SystemExit("--lights needs ROBOT_COMMAND_URL or ROBOT_SERIAL")


def light_cmd(base: int, head: int) -> dict:
    return {"T": 132, "IO4": int(base), "IO5": int(head)}


def parse_lights(text: str):
    try:
        base, head = (int(x) for x in text.split(","))
    except ValueError:
        raise SystemExit(f"--lights wants BASE,HEAD (0-255 each), got {text!r}") from None
    if not (0 <= base <= 255 and 0 <= head <= 255):
        raise SystemExit(f"--lights values are 0-255, got {text!r}")
    return base, head


def lights_on_at(frame: int, blocks) -> bool:
    """Frame numbers count from 1. Without --blocks the lamps stay on; with
    it they alternate every `blocks` frames, on first."""
    return True if not blocks else ((frame - 1) // blocks) % 2 == 0


# Frames after a lamp toggle that may have been captured before it: the device's
# output queues hold up to 4 (`maxSize=4`) and the web route can lag. They are
# printed (`settling`) but left out of the per-arm numbers.
LIGHT_SETTLE = 4
PHANTOM_FROM = 10          # frames 10 on: after the exposure settles (NB4)
PHANTOM_LO_CM, PHANTOM_HI_CM = 20.0, 35.0


def _phantom_cols(band) -> int:
    return sum(1 for z in band["zones"]
               if z["status"] == "range" and PHANTOM_LO_CM <= z["distance_cm"] < PHANTOM_HI_CM)


def phantom_share(rows):
    """Band columns holding a thing at 20-35 cm, over frames `PHANTOM_FROM` on."""
    use = [r for r in rows if r["frame"] >= PHANTOM_FROM]
    cols = sum(r["band_cols"] for r in use)
    return round(sum(r["phantom_cols"] for r in use) / cols, 3) if cols else None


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
            "return_share": round(float(np.count_nonzero(d2)) / d2.size, 3),
            "band_cols": len(band["zones"]), "phantom_cols": _phantom_cols(band)}, band


def _sock_hit(band, mount, sock_cm):
    """Any band range zone within 10 cm of a sock taped `sock_cm` ahead of
    the lens on the centre line, marked by 3.252's rule."""
    pts = band_points(band, OPEN_SCAN, POSE, __import__("tests.rover_geometry", fromlist=["BODY"]).BODY.lidar.x_m)
    # POSE faces -y; the lens is mount.x_cm ahead of the centre.
    want = (0.0, -(mount.x_cm + sock_cm) / 100.0)
    return any(math.hypot(x - want[0], y - want[1]) <= 0.10 for x, y in pts)


def build_parser():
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
    ap.add_argument("--lights", help="BASE,HEAD (0-255 each): T:132 before the first frame, 0,0 after")
    ap.add_argument("--blocks", type=int, help="with --lights: alternate on/off every N frames")
    ap.add_argument("--confidence", type=int, help="stereo confidence threshold, 0-255")
    ap.add_argument("--exposure-us", type=int, help="manual exposure of the mono pair (needs --iso)")
    ap.add_argument("--iso", type=int)
    ap.add_argument("--crop-bottom", type=int, help="replay only: bottom rows read as no return")
    ap.add_argument("--align", default="right", choices=("right", "cam_a"),
                    help="cam_a: depth aligned to the centre camera (this script only)")
    ap.add_argument("--brightness", help="MIN,MAX (0-256): the stereo brightness filter")
    ap.add_argument("--spatial", choices=("on", "off"), help="the stereo spatial filter")
    ap.add_argument("--temporal", choices=("on", "off"), help="the stereo temporal filter")
    ap.add_argument("--speckle", choices=("on", "off"), help="the stereo speckle filter")
    ap.add_argument("--range-mm", help="MIN,MAX in mm: the stereo threshold filter")
    return ap


def check_args(a):
    """Refuse a combination that would run without doing what it says."""
    if (a.exposure_us is None) != (a.iso is None):
        raise SystemExit("--exposure-us and --iso go together")
    if a.confidence is not None and not 0 <= a.confidence <= 255:
        raise SystemExit("--confidence is 0-255")
    if a.exposure_us is not None and not (1 <= a.exposure_us <= 66000 and 100 <= a.iso <= 1600):
        raise SystemExit("--exposure-us is 1-66000 (one 15 fps frame), --iso 100-1600")
    if a.crop_bottom is not None:
        if not a.replay:
            raise SystemExit("--crop-bottom is for --replay only")
        if not 0 <= a.crop_bottom <= 480:
            raise SystemExit("--crop-bottom is rows, 0 to 480")
    if a.blocks is not None and (not a.lights or a.blocks <= LIGHT_SETTLE):
        raise SystemExit(f"--blocks N needs --lights and N > {LIGHT_SETTLE} (the frames after a "
                         "toggle that may predate it are left out of each arm)")
    if a.blocks is not None and a.temporal == "on":
        raise SystemExit("--temporal on with --blocks would carry depth from one lamp state "
                         "into the other; run the temporal filter with the lamps steady")
    live_only = {"--lights": a.lights, "--confidence": a.confidence, "--exposure-us": a.exposure_us,
                 "--align": a.align != "right"}
    live_only.update({"--" + k.replace("_", "-"): True for k in filter_options(a)})
    if a.replay:
        live_only.update({"--preset": a.preset != "high_density", "--exposure": a.exposure,
                          "--still": a.still, "--save": a.save})
        bad = [k for k, v in live_only.items() if v not in (None, False)]
        if bad:
            raise SystemExit(f"{', '.join(bad)} need the device; --replay reads saved frames")
    if a.lights:
        parse_lights(a.lights)


def _make_source(a):
    own = (a.exposure or a.still or a.preset != "high_density" or a.confidence is not None
           or a.exposure_us is not None or a.align != "right" or filter_options(a))
    if own:
        extra = {"filters": filter_options(a)} if filter_options(a) else {}
        return _MonoSource(a.preset, confidence=a.confidence, exposure_us=a.exposure_us,
                           iso=a.iso, align=a.align, **extra)
    return OakdSource(fps=15.0)


def _lamps_off(lights, tries: int = 3) -> None:
    """The closing 0,0, tried `tries` times. A failure here never replaces the
    error that started the clean-up; it is said loudly instead."""
    for k in range(tries):
        try:
            lights.send(light_cmd(0, 0))
            return
        except Exception as e:                          # noqa: BLE001 -- say it, do not mask
            err = e
    print(f"LAMPS MAY STILL BE ON: 0,0 not taken after {tries} tries ({err})",
          file=sys.stderr, flush=True)


def run(a, make_source=_make_source, make_lights=open_lights,
        out=lambda line: print(line, flush=True)):
    """The whole script, with the source and the lights' route handed in so a
    test runs it against a fake. Returns the summary dict."""
    check_args(a)
    mount = Mount(height_cm=a.height, pitch_deg=a.pitch, x_cm=a.x, lateral_cm=a.lateral)
    src = make_source(a)
    lights = None
    try:
        geom = DepthGeometry(src.intrinsics(), mount, cols=COLS, fov_deg=FOV_DEG)
        frames = np.load(a.replay)["depth"] if a.replay else None
        rows, saved, last = [], [], time.monotonic()
        n = len(frames) if frames is not None else a.frames
        if a.lights:
            base, head = parse_lights(a.lights)
            lights = make_lights()
            lamp_on = None
            since_toggle = 0
        i = 0
        while i < n:
            extra = {}
            if frames is not None:
                depth = frames[i]
                if a.crop_bottom:
                    depth = depth.copy()
                    depth[max(0, depth.shape[0] - a.crop_bottom):, :] = 0
            else:
                if lights is not None:
                    want = lights_on_at(i + 1, a.blocks)
                    if want != lamp_on:
                        lights.send(light_cmd(base, head) if want else light_cmd(0, 0))
                        lamp_on = want
                        since_toggle = -getattr(src, "backlog", 0)   # buffered frames predate it
                got = src.read()
                if got is None:
                    if time.monotonic() - last > 5.0:
                        raise SystemExit("no frame from the OAK-D for 5 s"
                                         + (f" ({src.unmatched_dropped} sequence numbers dropped "
                                            "unmatched: do the three streams share numbers?)"
                                            if getattr(src, "unmatched_dropped", 0) else ""))
                    time.sleep(0.005)
                    continue
                last = time.monotonic()
                depth, meta = got
                if isinstance(meta, dict):
                    extra = meta
                saved.append(depth.copy())
            row, band = _frame_row(geom, mount, depth)
            row.update(frame=i + 1, **extra)
            if lights is not None:
                row["lights_on"] = lamp_on
                row["settling"] = since_toggle < LIGHT_SETTLE
                since_toggle += 1
            if a.sock_cm is not None:
                row["sock_marked"] = _sock_hit(band, mount, a.sock_cm)
            rows.append(row)
            out(json.dumps(row))
            i += 1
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
        summary = {"frames": len(rows), "mount": [a.height, a.pitch, a.x, a.lateral],
                   "preset": a.preset, "band_zones_total": total,
                   "near_share_under_35": round(near / total, 3) if total else None,
                   "phantom_share": phantom_share(rows),
                   "frames_marked_3252": sum(r["marked_3252"] > 0 for r in rows),
                   "frames_marked_before": sum(r["marked_before"] > 0 for r in rows),
                   "frames_forward_room_le_20": sum(r["forward_room_cm"] is not None
                                                    and r["forward_room_cm"] <= 20 for r in rows)}
        opts = {k: v for k, v in (("confidence", a.confidence), ("exposure_us", a.exposure_us),
                                  ("iso", a.iso), ("crop_bottom", a.crop_bottom),
                                  ("lights", a.lights), ("blocks", a.blocks),
                                  ("align", a.align if a.align != "right" else None))
                if v is not None}
        opts.update(filter_options(a))
        if opts:
            summary["options"] = opts
        if a.lights:
            arms = {}
            for name, flag in (("on", True), ("off", False)):
                arm = [r for r in rows if r["lights_on"] is flag and not r["settling"]]
                if arm:
                    late = [r for r in arm if r["frame"] >= PHANTOM_FROM]
                    arms[name] = {"frames": len(arm),
                                  "return_share": round(sum(r["return_share"] for r in late)
                                                        / len(late), 3) if late else None,
                                  "phantom_share": phantom_share(arm)}
            summary["by_lights"] = arms
        if a.sock_cm is not None:
            summary["sock_marked_share"] = round(sum(r["sock_marked"] for r in rows) / len(rows), 3)
        dropped = getattr(src, "unmatched_dropped", None)
        if dropped is not None:
            summary["unmatched_seqs_dropped"] = dropped
        out(json.dumps(summary))
        return summary
    finally:
        try:
            if lights is not None:
                try:
                    _lamps_off(lights)                 # also after a failure
                finally:
                    lights.close()
        finally:
            src.close()


def main():
    run(build_parser().parse_args())


if __name__ == "__main__":
    main()
