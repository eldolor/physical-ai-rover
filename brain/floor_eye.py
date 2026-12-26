# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
brain/floor_eye.py -- 3.239: things on the floor in the pan-tilt camera's
frames, as the hazard list takes them (`brain/hazards.py` `detection_points`).

The simulator reports `frame["detections"]` itself; a real camera's frame is
only pixels. This turns one into the other on the board, with no cloud call:

* **YOLOE** prompted with the hazard classes (3.74 C's list and the scatter's,
  `hazards.HAZARD_CLASSES`) proposes boxes; a box under the confidence gate
  is dropped by the detector itself.
* **The floor-contact range** places each box (3.74 C's order: never a guess
  dressed as a measurement). The box's bottom-centre pixel is cast through a
  pinhole camera pitched `mount_pitch_deg - tilt_deg` below level (tilt up
  positive, the frame's `tilt_deg`: commanded on the Rover, 3.239 design 1),
  from a lens `height_m` above the floor and `ahead_m` ahead of the centre,
  onto the floor plane. A ray that meets no floor within `max_range_m` marks
  nothing. The focal length comes from the horizontal field and the image's
  width (square pixels assumed: an intrinsic this project has not measured).

**3.244: stairs too.** The same call carries `brain/stairs.py`'s prompts when
the stairs watch is on (one detector pass a tick), each class set with its
own confidence gate (`class_confidence`), and each box also reports `edge`:
its bottom-left and bottom-right corners' floor-contact bearing and range,
when both cast onto the floor (a flight's lip, or its first riser's foot).

**Steers only** (3.74, rule 4): what this reports becomes a hazard zone that
explore and nav2 plan around; it never vetoes a move.

**Bounded.** One worker thread holds the model; `detections()` hands it the
frame and waits at most `timeout_s`. While a frame is still being worked on
no other is queued (the tick goes on without camera hazards), and a model
that raises or hangs marks nothing -- the mission behaves as if the camera
were absent, never worse (3.239 F1-F3).
"""

import base64
import binascii
import io
import logging
import math
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Optional, Sequence

from brain.hazards import HAZARD_CLASSES, cast_sigma_m

logger = logging.getLogger(__name__)

TIMEOUT_S = 0.5           # the most a tick waits for one frame (3.239 design 3)
MIN_DEPRESSION_DEG = 2.0  # a ray this near the horizon meets the floor too far to trust


def floor_contact(box: tuple, width: float, height: float, *, hfov_deg: float,
                  pitch_down_deg: float, height_m: float, ahead_m: float,
                  max_range_m: float) -> Optional[tuple]:
    """(bearing_deg off the camera's axis, clockwise positive; distance_m from
    the robot's centre) of the floor point under the bottom-centre of `box`
    (x1, y1, x2, y2 in pixels), or None when that pixel's ray meets no floor
    within `max_range_m` of the lens.

    Camera axes: x right, y down, z along the axis. The axis is pitched
    `pitch_down_deg` below level, so the pixel's ray (xc, yc, 1) has, in the
    floor frame, forward cos p - yc sin p, down yc cos p + sin p and right xc;
    it meets the floor plane `height_m` below the lens at t = h / down."""
    if width <= 0 or height <= 0 or not 0 < hfov_deg < 180:
        return None
    f = (width / 2.0) / math.tan(math.radians(hfov_deg) / 2.0)
    u = (box[0] + box[2]) / 2.0
    v = min(float(box[3]), height)          # a box past the bottom edge: the nearest floor seen
    xc, yc = (u - width / 2.0) / f, (v - height / 2.0) / f
    p = math.radians(pitch_down_deg)
    down = yc * math.cos(p) + math.sin(p)
    if down <= math.sin(math.radians(MIN_DEPRESSION_DEG)) * math.hypot(1.0, yc):
        return None                          # at or above the horizon
    t = height_m / down
    fwd, right = t * (math.cos(p) - yc * math.sin(p)), t * xc
    if fwd <= 0 or math.hypot(fwd, right) > max_range_m:
        return None
    ahead = fwd + ahead_m
    return math.degrees(math.atan2(right, ahead)), math.hypot(ahead, right)


def box_width_m(left: tuple, right: tuple) -> float:
    """3.358.B: the floor distance between a box's two bottom corners, each
    (bearing_deg off the axis, distance_m from the centre) as
    `floor_contact` gives them: the thing's width at its range."""
    (bl, rl), (br, rr) = left, right
    xl, yl = rl * math.sin(math.radians(bl)), rl * math.cos(math.radians(bl))
    xr, yr = rr * math.sin(math.radians(br)), rr * math.cos(math.radians(br))
    return math.hypot(xr - xl, yr - yl)


def floor_camera_of(config: dict) -> dict:
    """3.365: the pan-tilt camera's floor-contact geometry from the brain's
    config (the `hazard_camera_*` keys, 3.239), as `target_floor_range`
    takes it."""
    return {"height_m": float(config["hazard_camera_height_m"]),
            "ahead_m": float(config["hazard_camera_ahead_m"]),
            "mount_pitch_deg": float(config["hazard_camera_mount_pitch_deg"]),
            "hfov_deg": float(config["hazard_camera_hfov_deg"]),
            "max_range_m": float(config["hazard_camera_max_range_m"])}


def target_floor_range(perception: dict, camera: dict) -> Optional[float]:
    """3.365: the distance from the robot's centre to the floor under the
    bottom-centre of perception's best box (its `box`, `image_size` and
    `tilt_deg`, up positive), or None when perception has no box or the ray
    meets no floor within reach. For a target standing on the floor this is
    its range; one on furniture casts past it or to no floor, and callers
    take the shorter of this and the lidar's."""
    box, size = perception.get("box"), perception.get("image_size")
    if not box or not size or len(box) != 4 or len(size) != 2:
        return None
    if perception.get("tilt_deg") is None or perception.get("tilt_known") is False:
        return None             # review: an unknown tilt is no range, never level
    try:
        tilt = float(perception["tilt_deg"])
        hit = floor_contact(tuple(float(v) for v in box), float(size[0]), float(size[1]),
                            hfov_deg=camera["hfov_deg"],
                            pitch_down_deg=camera["mount_pitch_deg"] - tilt,
                            height_m=camera["height_m"], ahead_m=camera["ahead_m"],
                            max_range_m=camera["max_range_m"])
    except (TypeError, ValueError, KeyError):
        return None
    return None if hit is None else round(hit[1], 4)


def _image(frame: dict) -> Optional[bytes]:
    b64 = frame.get("image_base64")
    if not b64:
        return None
    try:
        return base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        return None


def _size(image: bytes) -> tuple:
    from PIL import Image   # the perception extras' (lazy, as brain/perceive.py)

    with Image.open(io.BytesIO(image)) as img:
        return float(img.width), float(img.height)


class FloorEye:
    """Hazard-class detections, floor-placed, from a real camera's frames.

    `backend` has `detect_text(image_bytes, classes) -> [Detection]` (YOLOE,
    `brain/perceive.py`); `size_fn(image_bytes) -> (w, h)` reads the pixels'
    size (PIL by default)."""

    def __init__(self, backend, *, height_m: float, ahead_m: float, mount_pitch_deg: float,
                 hfov_deg: float, max_range_m: float,
                 classes: Sequence[str] = HAZARD_CLASSES, timeout_s: float = TIMEOUT_S,
                 size_fn=_size, class_confidence: Optional[dict] = None):
        self.backend = backend
        self.height_m, self.ahead_m = float(height_m), float(ahead_m)
        self.mount_pitch_deg, self.hfov_deg = float(mount_pitch_deg), float(hfov_deg)
        self.max_range_m = float(max_range_m)
        self.classes = tuple(classes)
        # 3.244: label -> the least confidence a box of it needs (the
        # detector's own gate is the lowest of these); a label absent here
        # passes whatever the detector passed.
        self.class_confidence = dict(class_confidence or {})
        self.timeout_s = float(timeout_s)
        self._size = size_fn
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="floor-eye")
        self._busy: Optional[Future] = None
        self._lock = threading.Lock()
        self.frames = 0          # frames worked on to the end
        self.skipped = 0         # frames not taken: the last still working, or no image
        self.failed = 0          # frames whose detector raised or ran past the timeout
        self.boxes = 0           # hazard boxes placed on the floor
        self._warned = False

    def _work(self, image: bytes, tilt_deg: float, classes: tuple) -> list:
        w, h = self._size(image)
        out = []
        backend = self.backend
        if backend is None:
            return []
        for d in backend.detect_text(image, list(classes)) or ():
            label = getattr(d, "label", None)
            if label not in classes:
                continue
            conf = float(getattr(d, "confidence", 0.0) or 0.0)
            if conf < self.class_confidence.get(label, 0.0):
                continue
            b = d.box
            cast = dict(hfov_deg=self.hfov_deg, pitch_down_deg=self.mount_pitch_deg - tilt_deg,
                        height_m=self.height_m, ahead_m=self.ahead_m,
                        max_range_m=self.max_range_m)
            hit = floor_contact((b.x1, b.y1, b.x2, b.y2), w, h, **cast)
            if hit is None:
                continue
            det = {"label": label, "bearing_deg": round(hit[0], 2),
                   "distance_m": round(hit[1], 3), "confidence": round(conf, 3),
                   "range_from": "floor_contact",
                   # 3.358.B: the cast's range error from a pitch error.
                   "range_sigma_m": round(cast_sigma_m(hit[1], self.height_m), 4)}
            # 3.244: the bottom corners, each cast as a box of no width.
            left = floor_contact((b.x1, b.y1, b.x1, b.y2), w, h, **cast)
            right = floor_contact((b.x2, b.y1, b.x2, b.y2), w, h, **cast)
            if left is not None and right is not None:
                det["edge"] = [[round(left[0], 2), round(left[1], 3)],
                               [round(right[0], 2), round(right[1], 3)]]
                # 3.358.B: the box's width on the floor, corner to corner.
                det["width_m"] = round(box_width_m(left, right), 3)
            out.append(det)
        return out

    def _warn(self, why: str) -> None:
        if not self._warned:
            self._warned = True
            logger.warning("floor eye: %s; that frame marks nothing (said once)", why)

    def detections(self, frame: dict, classes: Optional[Sequence[str]] = None) -> list:
        """This frame's hazard detections in the simulator's shape (bearing
        off the camera's axis, range from the centre), or [] -- never an
        exception. `classes` narrows the prompt (explore leaves the target out)."""
        image = _image(frame)
        if image is None:
            self.skipped += 1
            return []
        tilt = frame.get("tilt_deg")
        if (isinstance(tilt, bool) or not isinstance(tilt, (int, float))
                or not math.isfinite(tilt)):
            # No commanded or measured tilt: the pitch would be a guess
            # (review), so nothing is placed. ROBOT_CAMERA_TILT_DEG gives one.
            self.skipped += 1
            self._warn("the frame carries no tilt_deg (set ROBOT_CAMERA_TILT_DEG)")
            return []
        tilt = float(tilt)
        cls = tuple(classes) if classes is not None else self.classes
        with self._lock:
            if self._busy is not None and not self._busy.done():
                self.skipped += 1           # never queued behind a hung or slow call (F3)
                return []
            try:
                fut = self._pool.submit(self._work, image, tilt, cls)
            except RuntimeError:            # closed
                self.skipped += 1
                return []
            self._busy = fut
        try:
            out = fut.result(timeout=self.timeout_s)
        except FutureTimeout:
            self.failed += 1
            self._warn(f"the detector took longer than {self.timeout_s:g} s")
            return []
        except Exception as exc:  # noqa: BLE001 -- steering only: a failed frame marks nothing
            self.failed += 1
            self._warn(f"the detector failed ({exc})")
            return []
        self.frames += 1
        self.boxes += len(out)
        # 3.275: this frame's boxes, for the twin's readout (`brain/reading.py`).
        self.last_read = {"captured_at": frame.get("captured_at"), "detections": list(out)[:24]}
        return out

    last_read = None

    def status(self) -> dict:
        return {"frames": self.frames, "skipped": self.skipped, "failed": self.failed,
                "boxes": self.boxes}

    def close(self) -> None:
        """The worker goes, and the model with it once a running frame ends
        (review: a runner kept for its status must not hold YOLOE)."""
        self._pool.shutdown(wait=False, cancel_futures=True)
        self.backend = None


def eye_gates(config: dict) -> tuple:
    """(the detector's own confidence, label -> confidence) for the eye
    `config` asks for: 3.239's hazard classes at `hazard_camera_confidence`
    and, with `stairs_watch` on (3.244), the stairs prompts at
    `stairs_confidence`. The detector passes the lowest; each label is then
    held to its own."""
    from brain.stairs import STAIRS_CLASSES

    gates = {c: float(config["hazard_camera_confidence"]) for c in HAZARD_CLASSES}
    if config.get("stairs_watch") == "on":
        gates.update({c: float(config["stairs_confidence"]) for c in STAIRS_CLASSES})
    return min(gates.values()), gates


def make_floor_eye(config: dict, device: Optional[str] = None) -> FloorEye:
    """The real eye, YOLOE loaded (the perception extras). Raises
    `brain.perceive.PerceptionUnavailable` naming the pip command if absent."""
    from brain.perceive import YoloE, _free_unused

    _free_unused()             # a model a finished mission let go (as pipeline_for does)
    floor, gates = eye_gates(config)
    backend = YoloE(confidence=floor, device=device)
    return FloorEye(backend, height_m=config["hazard_camera_height_m"],
                    ahead_m=config["hazard_camera_ahead_m"],
                    mount_pitch_deg=config["hazard_camera_mount_pitch_deg"],
                    hfov_deg=config["hazard_camera_hfov_deg"],
                    max_range_m=config["hazard_camera_max_range_m"],
                    classes=tuple(gates), class_confidence=gates)
