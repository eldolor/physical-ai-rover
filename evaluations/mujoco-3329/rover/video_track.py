# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/mujoco-3329/rover/video_track.py

3.331.V -- the run-book's measuring half. A phone films the Rover from 1.9 m
up over printed ArUco markers; this turns each video into per-run numbers
(stop distance, pivot angle, lateral offset, heading change, time held,
crossed) on the frame log's clock.

Pipeline (run-book 3.3/3.4):
  1. `Camera.from_floor_markers`: the floor homography from ids 0-3 (all 16
     corners, least squares), the floor frame's metres.
  2. `track_rover`: the Rover markers (ids 10 front, 11 rear, 6 cm, ~0.12 m
     up). A point at height h seen from H over the floor appears pushed away
     from the camera's nadir by H/(H-h); `Camera.to_height` pulls it back.
     Base position and heading come from the two markers and their measured
     offsets from base_link.
  3. `sync_offset`: coarse by motion onset, then least squares on the
     steady-speed stretch (the section's V2: the onset's lag from rest is
     tens of ms). Only 1 parameter (the clock offset) is fitted; the path
     offset is anchored by the rest before the run.
  4. `run_numbers`: the numbers E reads.

Only numpy is needed except where marked (cv2): the suite imports this
module without OpenCV, and the cv2 parts raise a clear error.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Iterable, Optional

import numpy as np

try:  # the project's suite must not need OpenCV
    import cv2
except ImportError:  # pragma: no cover - exercised where cv2 is absent
    cv2 = None

ARUCO_DICT = "DICT_4X4_50"
FLOOR_IDS = (0, 1, 2, 3)
FRONT_ID, REAR_ID = 10, 11
FLOOR_MM, ROVER_MM = 150.0, 60.0
STEADY_MIN_S = 0.3


def _need_cv2():
    if cv2 is None:
        raise RuntimeError("OpenCV is needed: pip install -r "
                           "evaluations/mujoco-3329/rover/requirements.txt")


def wrap(a):
    return (np.asarray(a) + math.pi) % (2 * math.pi) - math.pi


# --------------------------------------------------------------- markers

def aruco_detector():
    _need_cv2()
    d = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, ARUCO_DICT))
    p = cv2.aruco.DetectorParameters()
    p.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    return cv2.aruco.ArucoDetector(d, p)


def marker_image(marker_id: int, px: int = 400, border: int = 1):
    """A marker (4x4 bits) with a white quiet zone of `border` bit-widths."""
    _need_cv2()
    d = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, ARUCO_DICT))
    m = cv2.aruco.generateImageMarker(d, marker_id, px)
    q = px // 6 * border
    return cv2.copyMakeBorder(m, q, q, q, q, cv2.BORDER_CONSTANT, value=255)


def detect(gray, detector=None) -> dict:
    """{id: 4x2 corners (px)}, corners in marker order (TL, TR, BR, BL)."""
    detector = detector or aruco_detector()
    corners, ids, _ = detector.detectMarkers(gray)
    if ids is None:
        return {}
    return {int(i): c.reshape(4, 2).astype(float) for i, c in zip(ids.ravel(), corners)}


def marker_square(cx, cy, size_m, yaw=0.0):
    """World corners (TL, TR, BR, BL as seen from above, +x right, +y UP the
    page) of a marker centred (cx, cy) turned `yaw`."""
    h = size_m / 2
    base = np.array([[-h, h], [h, h], [h, -h], [-h, -h]])
    c, s = math.cos(yaw), math.sin(yaw)
    return base @ np.array([[c, s], [-s, c]]) + [cx, cy]


# ---------------------------------------------------------------- camera

@dataclass
class Camera:
    """Image -> floor metres. `H` the floor homography; `cam_h` the camera's
    height over the floor; `nadir` the floor point under the lens."""
    H: np.ndarray
    cam_h: float
    nadir: np.ndarray
    image_size: tuple = (1920, 1080)      # (width, height) of THE clip

    @classmethod
    def from_floor_markers(cls, dets: dict, layout: dict, cam_h: float,
                           image_size: tuple) -> "Camera":
        """`layout`: {id: (cx, cy)} of the floor markers' centres in the
        lane's frame, metres, as measured with the tape (axis-aligned, 15 cm,
        or {id: (cx, cy, yaw)}). `image_size` (width, height) is the clip's
        own (`gray.shape[::-1]`): the nadir is its centre, so a wrong size
        puts the marker-height correction about the wrong point."""
        _need_cv2()
        src, dst = [], []
        for i in FLOOR_IDS:
            if i in dets and i in layout:
                cx, cy, *yaw = layout[i]
                src.append(dets[i])
                dst.append(marker_square(cx, cy, FLOOR_MM / 1000, yaw[0] if yaw else 0.0))
        if len(src) < 3:
            raise ValueError(f"need at least 3 floor markers, found {len(src)}")
        H, _ = cv2.findHomography(np.vstack(src), np.vstack(dst), 0)
        cam = cls(H=H, cam_h=cam_h, nadir=np.zeros(2), image_size=image_size)
        cam.nadir = cam.to_floor([[image_size[0] / 2, image_size[1] / 2]])[0]
        return cam

    def to_floor(self, px) -> np.ndarray:
        p = np.asarray(px, float).reshape(-1, 2)
        q = np.c_[p, np.ones(len(p))] @ self.H.T
        return q[:, :2] / q[:, 2:3]

    def to_height(self, xy, h: float) -> np.ndarray:
        """Floor-plane readings of points that are really `h` over the floor,
        corrected: a point at height h is seen pushed out by H/(H-h)."""
        xy = np.asarray(xy, float)
        return self.nadir + (xy - self.nadir) * (self.cam_h - h) / self.cam_h


# ----------------------------------------------------------------- rover

@dataclass
class RoverMarkers:
    """Measured on day 1 with calipers (run-book 3.3), from base_link.

    **Mounting:** each marker lies flat with the picture's UP toward the
    Rover's front (like an arrow on it: its TL-TR edge, the marker's top,
    is then across the Rover, TL on the left). That is `mount_yaw = -90
    degrees`: the marker picture's +x points to the Rover's right."""
    front_x: float = 0.06       # id 10, metres ahead of the rotation centre
    rear_x: float = -0.06       # id 11, metres behind
    height: float = 0.12        # both, over the floor
    mount_yaw: float = -math.pi / 2


@dataclass
class Track:
    t: np.ndarray               # seconds on the video's own clock
    xy: np.ndarray              # base_link on the floor, metres
    yaw: np.ndarray             # radians, unwrapped
    found: np.ndarray           # which frames had a Rover marker
    n_frames: int = 0


def pose_from_markers(cam: Camera, rm: RoverMarkers, dets: dict):
    """(x, y, yaw) of base_link from one frame's detections, or None.

    A rigid fit (rotation and translation, least squares) of every visible
    marker corner, corrected to the markers' height, to the corners' known
    places in the base frame. Both markers give the 12 cm lever arm for the
    heading and all 8 corners vote; one marker alone still gives a pose from
    its own 6 cm edges (noisier)."""
    model, meas = [], []
    for i, off in ((FRONT_ID, rm.front_x), (REAR_ID, rm.rear_x)):
        if i in dets:
            model.append(marker_square(off, 0.0, ROVER_MM / 1000, rm.mount_yaw))
            meas.append(cam.to_height(cam.to_floor(dets[i]), rm.height))
    if not model:
        return None
    A, B = np.vstack(model), np.vstack(meas)
    ca, cb = A.mean(0), B.mean(0)
    Ac, Bc = A - ca, B - cb
    yaw = math.atan2(float((Ac[:, 0] * Bc[:, 1] - Ac[:, 1] * Bc[:, 0]).sum()),
                     float((Ac * Bc).sum()))
    c, s = math.cos(yaw), math.sin(yaw)
    base = cb - np.array([c * ca[0] - s * ca[1], s * ca[0] + c * ca[1]])
    return float(base[0]), float(base[1]), yaw


def track_rover(frames: Iterable, fps: float, cam: Camera,
                rm: Optional[RoverMarkers] = None, t0: float = 0.0,
                times: Optional[list] = None) -> Track:
    """`frames`: grayscale arrays, one per video frame. `times`: the
    container's own per-frame timestamps in seconds (the list `read_video`
    fills as frames are read); without them frame k is at k / fps, which
    drifts on a variable-frame-rate phone clip."""
    if not fps or fps <= 0:
        raise ValueError("the clip's frame rate reads as 0: pass the real fps")
    rm = rm or RoverMarkers()
    detector = aruco_detector()
    ts, xs, yaws, ok = [], [], [], []
    n = 0
    for k, g in enumerate(frames):
        n += 1
        pose = pose_from_markers(cam, rm, detect(g, detector))
        ts.append(t0 + (times[k] if times is not None and k < len(times) else k / fps))
        if pose is None:
            xs.append((np.nan, np.nan)); yaws.append(np.nan); ok.append(False)
        else:
            xs.append(pose[:2]); yaws.append(pose[2]); ok.append(True)
    yaw = np.array(yaws, float)
    good = ~np.isnan(yaw)
    yaw[good] = np.unwrap(yaw[good])
    return Track(np.array(ts), np.array(xs, float), yaw, np.array(ok), n)


def read_video(path: str):
    """(gray frame iterator, fps, times): `times` is filled with each frame's
    container timestamp (s) as the iterator is consumed. The capture is
    released when the iterator ends or is closed."""
    _need_cv2()
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise FileNotFoundError(path)
    fps = cap.get(cv2.CAP_PROP_FPS)
    if not fps or fps <= 0:
        cap.release()
        raise ValueError(f"{path}: the frame rate reads as 0")
    times: list = []

    def gen():
        try:
            while True:
                ms = cap.get(cv2.CAP_PROP_POS_MSEC)
                ok, f = cap.read()
                if not ok:
                    break
                times.append(ms / 1000.0)
                yield cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        finally:
            cap.release()
    return gen(), fps, times


# ------------------------------------------------------- the frame log

def read_jsonl(path: str) -> list:
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    return rows


def wheel_track(rows: list):
    """(mono, travel_m): the mean of the two odometers, from the `rx`
    frames. The fork's `odlt`/`odrt` are tenths of a mm, stock `odl`/`odr`
    centimetres. A reboot (a jump back) is not handled here: one run's rows."""
    t, s = [], []
    for r in rows:
        if r.get("dir") != "rx" or not r.get("frame"):
            continue
        try:
            f = json.loads(r["raw"]) if isinstance(r.get("raw"), str) else r.get("raw")
        except ValueError:
            continue
        if not isinstance(f, dict):
            continue
        if "odlt" in f and "odrt" in f:
            v = (f["odlt"] + f["odrt"]) / 2 / 10000.0
        elif "odl" in f and "odr" in f:
            v = (f["odl"] + f["odr"]) / 2 / 100.0
        else:
            continue
        t.append(r["mono"]); s.append(v)
    return np.array(t), np.array(s)


def slice_rows(rows: list, mono_from: float, mono_to: float) -> list:
    """The rows of one run out of a day's log (one file a server start): those
    stamped within [mono_from, mono_to] (`dl` rows by their `queued`)."""
    keep = []
    for r in rows:
        t = r.get("queued", r.get("mono")) if r.get("dir") == "dl" else r.get("mono")
        if t is not None and mono_from <= t <= mono_to:
            keep.append(r)
    return keep


def _is_wheel_cmd(r):
    c = r.get("cmd")
    return (r.get("dir") == "tx" and isinstance(c, dict) and c.get("T") == 1
            and "L" in c and "R" in c)


UNSENT_HALFWIDTH_S = 0.1        # B6's p99 reply: used when no `dl` can be found


def stop_time(rows: list, after: Optional[float] = None):
    """(time, half_width_s) of the stop's arrival at the board: the first
    zero wheel command that follows a non-zero one (at or after `after`,
    mono). Rows are one run (`slice_rows`).

    Which clock, and why. Under the Wi-Fi route a command is queued, SENT
    (the request left), the board applies it, and the board's answer comes
    back (`answered`). The board acted between `sent` and `answered`: `sent`
    is a lower bound, `answered` an upper bound, and the midpoint the
    unbiased guess with `(answered - sent)/2` as its stated uncertainty
    (carried to the stop distance as v * half_width). Queue time alone
    would add the queueing delay (0-20 ms) that never moved the wheels.
    A zero that was coalesced into a newer one (`gone`, `by`) is followed to
    the command that was sent. Under serial there is no reply to wait for:
    the write's `mono` and `written` bracket it the same way. If no `dl`
    can be found the queue time comes back with a wide half width
    (`UNSENT_HALFWIDTH_S`), never 0. Refused or substituted commands
    (`ok` False) are not the driver's stop and are skipped."""
    moving = False
    zero = None
    for r in sorted((r for r in rows if _is_wheel_cmd(r) and r.get("ok", True)),
                    key=lambda r: r["mono"]):
        if after is not None and r["mono"] < after:
            continue
        c = r["cmd"]
        if c.get("L") or c.get("R"):
            moving = True
        elif moving:
            zero = r
            break
    if zero is None:
        return None
    if zero.get("route") == "serial":
        a, b = zero["mono"], zero.get("written", zero["mono"])
        return (a + b) / 2, (b - a) / 2
    by_id = {r["id"]: r for r in rows if r.get("dir") == "dl" and r.get("status") == 200 and "id" in r}
    gone = {r["id"]: r for r in rows if r.get("dir") == "gone" and "id" in r}
    zid, hops = zero.get("id"), 0
    while zid is not None and zid not in by_id and zid in gone and hops < 20:
        zid = gone[zid].get("by")                 # coalesced into a newer command
        hops += 1
    if zid in by_id:
        d = by_id[zid]
        return (d["sent"] + d["answered"]) / 2, (d["answered"] - d["sent"]) / 2
    return zero["mono"], UNSENT_HALFWIDTH_S


# ------------------------------------------------------------------ sync

def _path_s(track: Track):
    """Travel along the run's own direction (start rest to end rest), from
    the first found frame. Projection, not the summed step lengths: the
    steps' noise adds up (2 mm a frame is metres over a run)."""
    ok = track.found
    t, xy = track.t[ok], track.xy[ok]
    n = max(3, int(0.2 * len(t)))
    p0, p1 = xy[:n].mean(0), xy[-n:].mean(0)
    d = p1 - p0
    if np.hypot(*d) < 1e-6:
        return t, np.zeros(len(t))
    d = d / np.hypot(*d)
    return t, (xy - p0) @ d


def onset(t, s, thresh_m=0.005, rest_s=0.25, hold=3):
    """First time the travel leaves its starting rest: more than `thresh_m`
    (and 6 sigma of the rest's own noise) from the rest's mean for `hold`
    samples in a row, so one noisy sample is not a start. The first
    `rest_s` seconds are the rest; a run must start from rest."""
    t, s = np.asarray(t, float), np.asarray(s, float)
    m = t < t[0] + rest_s
    if m.sum() < 3:
        return None
    dev = np.abs(s - s[m].mean())
    lim = max(thresh_m, 6 * float(s[m].std()))
    over = dev > lim
    for i in range(len(t) - hold + 1):
        if over[i:i + hold].all():
            return float(t[i])
    return None


def _dedupe(t, y):
    """Sorted by time, one value for each stamp (rx rows read in one chunk
    share a `mono`): the last one."""
    t, y = np.asarray(t, float), np.asarray(y, float)
    o = np.argsort(t, kind="stable")
    t, y = t[o], y[o]
    keep = np.r_[t[1:] != t[:-1], True]
    return t[keep], y[keep]


def sync_offset(video_t, video_s, wheel_t, wheel_s, window=None,
                span_s=0.3, steps=241):
    """The clock offset `dt` so that video time t_v lines up with wheel time
    t_w = t_v + dt. Returns (dt_coarse, dt_fine, residual_m).

    Coarse: onsets. Fine: the video's travel against the wheel's, least
    squares over `window` (t_w0, t_w1), the steady-speed stretch before the
    stop; default the middle half of the span where the wheels move above
    half their peak speed. One parameter: the travel's zero is each source's
    rest before the run, so the fit cannot trade time for distance."""
    video_t, video_s = np.asarray(video_t, float), np.asarray(video_s, float)
    wheel_t, wheel_s = _dedupe(wheel_t, wheel_s)
    video_s = video_s - video_s[video_t < video_t[0] + 0.25].mean()
    wheel_s = wheel_s - wheel_s[wheel_t < wheel_t[0] + 0.25].mean()
    # `_path_s` is positive along the run's own direction; a reversing run
    # has negative wheel travel. Make the video's sign the wheels'.
    if video_s[np.argmax(np.abs(video_s))] * wheel_s[np.argmax(np.abs(wheel_s))] < 0:
        video_s = -video_s
    ov, ow = onset(video_t, video_s), onset(wheel_t, wheel_s)
    if ov is None or ow is None:
        raise ValueError("no motion onset in the video or the wheel track")
    coarse = ow - ov
    if window is None:
        # Speed over +-0.1 s on a regular grid (frames can arrive bunched,
        # with equal stamps, and a stock odometer moves in 1 cm steps).
        g = np.arange(wheel_t[0], wheel_t[-1], 0.01)
        sg = np.interp(g, wheel_t, wheel_s)
        v = np.abs(np.r_[np.zeros(10), (sg[20:] - sg[:-20]) / 0.2, np.zeros(10)])[: len(g)]
        peak = float(np.percentile(v, 90))
        fast = g[v > 0.5 * peak] if peak > 0 else []
        if len(fast) < 2:
            raise ValueError("no steady stretch in the wheel track")
        lo, hi = fast[0], fast[-1]
        window = (lo + 0.25 * (hi - lo), lo + 0.75 * (hi - lo))
    if window[1] - window[0] < STEADY_MIN_S * 0.5:
        raise ValueError("the steady stretch is too short to fit")

    def cost(dt):
        tw = np.linspace(window[0], window[1], 200)
        pred = np.interp(tw - dt, video_t, video_s)
        return float(np.mean((pred - np.interp(tw, wheel_t, wheel_s)) ** 2))
    grid = coarse + np.linspace(-span_s, span_s, steps)
    c = np.array([cost(d) for d in grid])
    j = int(np.argmin(c))
    if 0 < j < len(grid) - 1:                     # parabola through the minimum
        y0, y1, y2 = c[j - 1], c[j], c[j + 1]
        den = y0 - 2 * y1 + y2
        step = grid[1] - grid[0]
        fine = grid[j] + (0.5 * step * (y0 - y2) / den if den > 0 else 0.0)
    else:
        fine = float(grid[j])
    return coarse, float(fine), math.sqrt(c[j])


# -------------------------------------------------------------- run numbers

def _rest_value(t, y, t_from, t_to):
    """The mean of y over [t_from, t_to] (a rest stretch)."""
    m = (t >= t_from) & (t <= t_to)
    return y[m].mean(axis=0) if m.any() else None


def _speed(track: Track, half_s=0.15):
    """Speed from the displacement across +-`half_s` (a plain difference of
    neighbouring frames is all noise at 60 fps: 2 mm over 17 ms is 0.17 m/s)."""
    ok = track.found
    t, xy = track.t[ok], track.xy[ok]
    xs, ys = np.interp(t + half_s, t, xy[:, 0]), np.interp(t + half_s, t, xy[:, 1])
    xp, yp = np.interp(t - half_s, t, xy[:, 0]), np.interp(t - half_s, t, xy[:, 1])
    return t, np.hypot(xs - xp, ys - yp) / (2 * half_s)


def _slope(t, y, half_s):
    """The least-squares slope of y over the samples within +-`half_s` of each
    t (one-sided at a clip's ends). A two-point difference across the window
    reads per-frame noise as motion."""
    w = np.zeros_like(t)
    lo = np.searchsorted(t, t - half_s, side="left")
    hi = np.searchsorted(t, t + half_s, side="right")
    for i in range(len(t)):
        a, b = lo[i], hi[i]
        if b - a < 2:
            # No neighbor inside the window (a sparse track): the secant
            # through the nearest neighbors, never 0, which would read as rest.
            a, b = max(i - 1, 0), min(i + 2, len(t))
            if b - a < 2:
                continue
        tt, yy = t[a:b], y[a:b]
        dt = tt - tt.mean()
        den = float(dt @ dt)
        if den > 0:
            w[i] = float(dt @ (yy - yy.mean())) / den
    return w


def _yaw_rate(track: Track, half_s=0.15):
    """Yaw rate (deg/s): the slope of the unwrapped heading over +-`half_s`."""
    ok = track.found
    t = track.t[ok]
    return t, np.degrees(_slope(t, np.unwrap(track.yaw[ok]), half_s))


def _rest_speed(track: Track, half_s=0.15):
    """Speed (m/s) for the rest test: the slopes of x and y over +-`half_s`.
    `_speed`'s two-point difference, and the old two-point yaw rate, broke a
    0.35 s rest in 24 of 200 seeds at V5's heading noise (sigma 0.5 degree)
    and 5 of 200 on position noise alone (2.5 mm): the board's end-to-end
    failure (3.385.E fix11). `_speed` stays as it was for the stop numbers."""
    ok = track.found
    t, xy = track.t[ok], track.xy[ok]
    return t, np.hypot(_slope(t, xy[:, 0], half_s), _slope(t, xy[:, 1], half_s))


def rest_stretches(track: Track, v_rest=0.04, w_rest_deg=5.0, min_s=0.15):
    """The first and the last stretch where the Rover is at rest (slower than
    `v_rest` and turning slower than `w_rest_deg`/s): the start and the end of
    the run. The speed window (+-0.15 s) eats 0.15 s of rest at each end of it,
    so a 0.5 s rest leaves 0.2 s: the run-book rests at least 0.5 s. A pivot moves nothing, so the yaw rate counts too. Returns
    ((a0, a1), (b0, b1)) in video time."""
    t, v = _rest_speed(track)
    _, w = _yaw_rate(track)
    still = (v < v_rest) & (np.abs(w) < w_rest_deg)
    runs, i = [], 0
    while i < len(t):
        if still[i]:
            j = i
            while j + 1 < len(t) and still[j + 1]:
                j += 1
            if t[j] - t[i] >= min_s:
                runs.append((t[i], t[j]))
            i = j + 1
        else:
            i += 1
    if len(runs) < 2:
        raise ValueError("no rest before and after the run in the video")
    return runs[0], runs[-1]


@dataclass
class RunNumbers:
    stop_distance_m: Optional[float] = None
    stop_halfwidth_m: Optional[float] = None
    pivot_deg: Optional[float] = None
    lateral_offset_m: Optional[float] = None
    heading_change_deg: Optional[float] = None
    held_s: Optional[float] = None
    crossed: Optional[bool] = None
    notes: list = field(default_factory=list)


def run_numbers(track: Track, dt: float, stop_mono: Optional[float] = None,
                stop_halfwidth_s: float = 0.0, lane_dir: Optional[tuple] = None,
                cmd_active: Optional[tuple] = None, hold_frac: float = 0.5,
                edge: Optional[dict] = None) -> RunNumbers:
    """The per-run numbers. `dt` from `sync_offset` (wheel mono = video t +
    dt); `stop_mono` and its half width from `stop_time`; `lane_dir` the
    lane's direction (unit x, y; default the run's own start heading);
    `cmd_active` (mono_from, mono_to) the non-zero speed command; `edge`
    {"point": (x, y), "normal": (nx, ny), "rear_x": metres of the rear axle
    behind base_link} for D4's crossed / held."""
    out = RunNumbers()
    (a0, a1), (b0, b1) = rest_stretches(track)
    t, ok = track.t, track.found
    p0 = _rest_value(t[ok], track.xy[ok], a0, a1)
    p1 = _rest_value(t[ok], track.xy[ok], b0, b1)
    y0 = _rest_value(t[ok], track.yaw[ok], a0, a1)
    y1 = _rest_value(t[ok], track.yaw[ok], b0, b1)
    out.pivot_deg = math.degrees(y1 - y0)
    out.heading_change_deg = out.pivot_deg
    d = np.array(lane_dir, float) if lane_dir is not None else np.array([math.cos(y0), math.sin(y0)])
    d = d / np.hypot(*d)
    disp = p1 - p0
    out.lateral_offset_m = float(d[0] * disp[1] - d[1] * disp[0])   # +left of the lane
    if stop_mono is not None:
        tv = stop_mono - dt
        xs = np.array([np.interp(tv, t[ok], track.xy[ok][:, 0]),
                       np.interp(tv, t[ok], track.xy[ok][:, 1])])
        out.stop_distance_m = float(np.hypot(*(p1 - xs)))
        _, v = _speed(track)
        vs = float(np.interp(tv, t[ok], v))
        out.stop_halfwidth_m = vs * stop_halfwidth_s
    if cmd_active is not None:
        tv0, tv1 = cmd_active[0] - dt, cmd_active[1] - dt
        tt, v = _speed(track)
        m = (tt >= tv0) & (tt <= tv1)
        # Held: speed below `hold_frac` of the approach speed (the 90th
        # percentile while the command is on). A threshold at half the
        # approach speed is crossed symmetrically by the fall and the rise,
        # so the smoothing's lag cancels in the duration; an absolute low
        # threshold would be crossed late on the fall and early on the rise.
        if m.any():
            v_ref = float(np.percentile(v[m], 90))
            low = v < hold_frac * v_ref
            fast = np.where(m & ~low)[0]
            if len(fast):
                best = cur = 0.0
                for i in range(fast[0] + 1, len(tt)):
                    if not m[i]:
                        break
                    step = tt[i] - tt[i - 1]
                    cur = cur + step if low[i] else 0.0
                    best = max(best, cur)
                out.held_s = float(best)
    if edge is not None:
        n = np.array(edge["normal"], float); n = n / np.hypot(*n)
        pt = np.array(edge["point"], float)
        u = np.array([math.cos(y1), math.sin(y1)])
        rear = p1 - edge.get("rear_x", 0.0) * u
        out.crossed = bool(np.dot(rear - pt, n) > 0)
    return out


def load_layout(path: str) -> dict:
    """The floor markers' measured centres: a JSON {"0": [x, y], ...} (metres,
    the lane frame) -> {0: (x, y)}."""
    with open(path, encoding="utf-8") as f:
        return {int(k): tuple(v) for k, v in json.load(f).items()}


# ----------------------------------------------------------- markers.pdf

def make_markers_pdf(path: str, module_px: int = 24) -> str:
    """`markers.pdf`: five A4 pages at 100 %. Pages 1-4: floor markers 0-3,
    15.0 cm black square (2.5 cm a module) with the quiet zone; page 5: the
    two Rover markers 10 and 11, 6.0 cm (1.0 cm a module). Crisp, no
    interpolation, no scaling: print at 'actual size'; check one with a ruler.
    Pure zlib: no PDF library."""
    import zlib
    _need_cv2()
    d = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, ARUCO_DICT))

    def bits(i):                                        # 6x6 modules, 0 black
        m = cv2.aruco.generateImageMarker(d, i, 6)
        return m
    PT = 72 / 2.54                                       # points a cm
    objs, pages = [], []

    def add(b):
        objs.append(b); return len(objs)
    cat_i = add(b"")                                     # placeholders, filled last
    pages_i = add(b"")
    font_i = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    layout = [([(i, 15.0)], f"floor marker id {i} - 15.0 cm square (the black part)") for i in FLOOR_IDS]
    layout.append(([(FRONT_ID, 6.0), (REAR_ID, 6.0)], "Rover markers: id 10 front, id 11 rear - 6.0 cm squares"))
    for k, (items, caption) in enumerate(layout):
        content, xobjs = [], []
        y_cm, x_cm = 24.0, 2.5
        for i, size in items:
            m = bits(i)
            img = cv2.resize(m, (6 * module_px, 6 * module_px), interpolation=cv2.INTER_NEAREST)
            comp = zlib.compress(img.tobytes())
            n = add((f"<< /Type /XObject /Subtype /Image /Width {img.shape[1]} /Height {img.shape[0]} "
                     f"/ColorSpace /DeviceGray /BitsPerComponent 8 /Interpolate false "
                     f"/Filter /FlateDecode /Length {len(comp)} >>\nstream\n").encode()
                    + comp + b"\nendstream")
            xobjs.append((f"Im{i}", n))
            y_cm -= size + 0.5 if size < 10 else size
            content.append(f"q {size*PT:.3f} 0 0 {size*PT:.3f} {x_cm*PT:.3f} {y_cm*PT:.3f} cm /Im{i} Do Q")
            # the quiet zone is the page itself (white): at least 1 module wide
            x_cm += 8.0
            y_cm = y_cm if size >= 10 else y_cm
        text = (f"BT /F1 10 Tf {2.5*PT:.1f} {27.5*PT:.1f} Td ({caption}) Tj ET "
                f"BT /F1 8 Tf {2.5*PT:.1f} {1.2*PT:.1f} Td (3.331.V - print at 100 percent, no fit-to-page; "
                f"measure the black square with a ruler) Tj ET")
        stream = (" ".join(content) + " " + text).encode()
        cs = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        xo = " ".join(f"/{nm} {n} 0 R" for nm, n in xobjs)
        pg = add((f"<< /Type /Page /Parent {pages_i} 0 R /MediaBox [0 0 595.276 841.89] "
                  f"/Contents {cs} 0 R /Resources << /Font << /F1 {font_i} 0 R >> /XObject << {xo} >> >> >>").encode())
        pages.append(pg)
    objs[cat_i - 1] = f"<< /Type /Catalog /Pages {pages_i} 0 R >>".encode()
    kids = " ".join(f"{p} 0 R" for p in pages)
    objs[pages_i - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode()
    out, off = bytearray(b"%PDF-1.4\n"), []
    for n, b in enumerate(objs, 1):
        off.append(len(out))
        out += f"{n} 0 obj\n".encode() + b + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode()
    for o in off:
        out += f"{o:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs)+1} /Root {cat_i} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    with open(path, "wb") as f:
        f.write(out)
    return path


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="3.331.V: read a run's video (see the section's test-day how-to)")
    ap.add_argument("--markers-pdf", metavar="PATH", help="write markers.pdf and stop")
    a = ap.parse_args()
    if a.markers_pdf:
        print(make_markers_pdf(a.markers_pdf))
