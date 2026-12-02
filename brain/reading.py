# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.275: what the robot read from the last frame it analysed.

One *reading* per decided step: the frame it came from (seq, capture time and
its own shrunken JPEG), the detector's candidates, which tier answered, the
floor eye's boxes and the live hazards, and what the policy did with it. Kept
by `ReadingHolder`, served read-only by `control/brain_server.py`
(`GET /mission/reading`, `/mission/reading/frame`). Nothing here calls the
robot, the cloud or a model, and nothing moves.
"""
from __future__ import annotations

import base64
import io
import threading
import time
from typing import Optional

STALE_S = 10.0          # a reading older than this is marked stale
THUMB_PX = 320          # the stored copy of the frame: long side, pixels
MAX_CANDIDATES = 12
MAX_BOXES = 24
MAX_HAZARDS = 16
TEXT_MAX = 400


def _num(v, nd: int = 3) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf")):
        return None
    return round(float(v), nd)


def _text(v) -> Optional[str]:
    return None if v is None else str(v)[:TEXT_MAX]


def thumbnail(frame: dict) -> Optional[bytes]:
    """The frame's pixels as a small JPEG, or None (no image, or not decodable)."""
    b64 = frame.get("image_base64") if isinstance(frame, dict) else None
    if not b64:
        return None
    try:
        from PIL import Image
        with Image.open(io.BytesIO(base64.b64decode(b64))) as im:
            im.draft("RGB", (THUMB_PX * 2, THUMB_PX * 2))    # JPEG: decode at a fraction
            im = im.convert("RGB")
            im.thumbnail((THUMB_PX, THUMB_PX))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=70)
            return out.getvalue()
    except Exception:  # noqa: BLE001 -- a frame we cannot shrink has no picture, never an error
        return None


class RecordingEye:
    """Wraps the floor eye: same calls, and remembers the last frame's boxes."""

    def __init__(self, eye):
        self._eye = eye
        self.last: Optional[dict] = None

    def detections(self, frame, classes=None):
        out = self._eye.detections(frame, classes)
        self.last = {"captured_at": frame.get("captured_at") if isinstance(frame, dict) else None,
                     "detections": list(out or ())[:MAX_BOXES]}
        return out

    def __getattr__(self, name):          # status, close, ...
        return getattr(self._eye, name)


def candidates_of(perception) -> list:
    """The detector's crops of a `brain.perceive.Perception`: label, the
    detector's confidence, CLIP's P for the target, and the pixel box."""
    out = []
    for c in list(getattr(perception, "candidates", None) or ())[:MAX_CANDIDATES]:
        d = c.detection
        out.append({"label": _text(d.label), "confidence": _num(d.confidence),
                    "p": _num(c.probability),
                    "box": [round(d.box.x1), round(d.box.y1), round(d.box.x2), round(d.box.y2)]})
    return out


def boxes_of(read: Optional[dict], captured_at) -> list:
    """The eye's boxes, only if they are of this very frame."""
    if not read or read.get("captured_at") != captured_at:
        return []
    out = []
    for d in read.get("detections") or ():
        if isinstance(d, dict):
            out.append({"label": _text(d.get("label")), "confidence": _num(d.get("confidence")),
                        "bearing_deg": _num(d.get("bearing_deg"), 1), "range_m": _num(d.get("range_m"), 2)})
    return out


def hazards_of(hazard_list, now: float) -> list:
    if hazard_list is None:
        return []
    try:
        return [{"id": z["id"], "label": _text(z.get("label")), "source": z.get("source")}
                for z in hazard_list.zones(now)[:MAX_HAZARDS]]
    except Exception:  # noqa: BLE001 -- a reading about hazards never breaks a step
        return []


def build(result, *, perception, eye_read, hazard_list, step_now: float, mono_now: float) -> dict:
    """One reading from a decided step. `perception` is the policy's
    Perception object for THIS frame or None; `eye_read` a RecordingEye.last."""
    frame = result.frame if isinstance(result.frame, dict) else {}
    meta = frame.get("metadata") or {}
    scene = result.scene or {}
    cap = frame.get("captured_at")
    tier = scene.get("_tier") or {}
    nav = scene.get("_navigate") or {}
    pj = scene.get("_perception") or {}
    local_landed = tier.get("local_landed") or {}
    if tier.get("cloud_called") or tier.get("cloud_landed"):
        read_by = "cloud"
    elif tier.get("local_called") or local_landed:
        read_by = "local_vlm"
    elif pj:
        read_by = "detector"
    else:
        read_by = "none"
    return {
        "step": result.step,
        "read_at": step_now,                      # wall clock, for the age
        "read_mono": mono_now,
        "frame": {"seq": meta.get("seq") if isinstance(meta.get("seq"), int) else None,
                  "captured_at": _num(cap, 3), "tilt_deg": _num(frame.get("tilt_deg"), 1),
                  "pan_deg": _num(frame.get("pan_deg"), 1)},
        "read_by": read_by,
        "perception": ({"status": pj.get("status"), "label": pj.get("label"),
                        "match_probability": pj.get("match_probability"),
                        "bearing_deg": _num(pj.get("bearing_deg"), 1),
                        "synthesised": pj.get("synthesised"),
                        "reason": _text(pj.get("reason")),
                        "candidates": candidates_of(perception) if perception is not None else []}
                       if pj else None),
        "tier": ({"trigger": tier.get("trigger"), "cloud_called": bool(tier.get("cloud_called")),
                  "local_called": _text(tier.get("local_called")),
                  "local_landed": ({"answer": local_landed.get("answer"),
                                    "score": _num(local_landed.get("score"))}
                                   if local_landed else None),
                  "in_flight": tier.get("in_flight"), "holding": _text(tier.get("holding"))}
                 if tier else None),
        "says": _text(nav.get("reasoning")),
        "free_space": scene.get("free_space"),
        "objects": [_text(o) for o in (scene.get("important_objects") or [])[:8]],
        "hazard_boxes": boxes_of(eye_read, cap),
        "hazards": hazards_of(hazard_list, mono_now),
        "did": {"action": result.action, "executed": bool(result.executed),
                "detail": _text(result.detail)},
    }


class ReadingHolder:
    """The latest reading and its frame's JPEG, one lock, swapped whole."""

    def __init__(self):
        self._lock = threading.Lock()
        self._reading: Optional[dict] = None
        self._jpeg: Optional[bytes] = None

    def holds(self, frame: dict) -> bool:
        """True when the held reading is of this very picture (so a repeat
        decision on it needs no new thumbnail)."""
        with self._lock:
            r = self._reading
        cap = frame.get("captured_at") if isinstance(frame, dict) else None
        seq = (frame.get("metadata") or {}).get("seq") if isinstance(frame, dict) else None
        return (r is not None and cap is not None and self._jpeg is not None
                and r["frame"]["captured_at"] == _num(cap, 3)
                and r["frame"]["seq"] == (seq if isinstance(seq, int) else None))

    def put(self, reading: dict, jpeg: Optional[bytes]) -> None:
        with self._lock:
            prev = self._reading
            same = (prev is not None and reading["frame"]["captured_at"] is not None
                    and prev["frame"]["captured_at"] == reading["frame"]["captured_at"]
                    and prev["frame"]["seq"] == reading["frame"]["seq"])
            if same:
                # The same picture decided on again (explore WAITs several times
                # a second; a frozen camera repeats one): its age is from the
                # first time it was read, so a stuck feed goes stale.
                reading["read_at"] = prev["read_at"]
            self._reading, self._jpeg = reading, jpeg

    def clear(self) -> None:
        with self._lock:
            self._reading = self._jpeg = None

    def view(self, *, running: bool, ended: bool, now_wall: float) -> dict:
        """The route's answer. `state`: none (no mission yet), waiting
        (running, no step decided), reading, ended (the last reading, kept)."""
        with self._lock:
            r, has_img = self._reading, self._jpeg is not None
        if r is None:
            return {"state": "waiting" if running else "none", "reading": None}
        age = max(0.0, now_wall - r["read_at"])
        return {"state": "reading" if running else "ended",
                "age_s": round(age, 1), "stale": age > STALE_S, "stale_after_s": STALE_S,
                "has_image": has_img, "reading": r}

    def jpeg_for(self, step: int) -> Optional[bytes]:
        """The JPEG of reading `step`, and of no other: a request for a step
        that has since been replaced gets None, never a later frame."""
        with self._lock:
            r = self._reading
            return self._jpeg if r is not None and r["step"] == step else None


    def snapshot(self) -> tuple:
        """(reading, jpeg) taken together, so a caller never pairs two frames."""
        with self._lock:
            return self._reading, self._jpeg


def now_wall() -> float:
    return time.time()
