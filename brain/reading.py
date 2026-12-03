# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.275: what the robot read from the last frame it analysed.

One *reading* per decided step: the frame it came from (seq, capture time and
its own shrunken JPEG), the detector's candidates, which tier answered, the
floor eye's boxes and the live hazards, and what the policy did with it. Kept
by `ReadingHolder`, served read-only by `control/brain_server.py`
(`GET /mission/reading`, the picture in the same answer). Nothing here calls the
robot, the cloud or a model, and nothing moves.
"""
from __future__ import annotations

import base64
import io
import itertools
import secrets
import threading
import time
from typing import Optional

from brain.hazards import CAP as MAX_HAZARDS    # every live hazard: the newest is last

STALE_S = 10.0          # a reading older than this is marked stale
THUMB_PX = 320          # the stored copy of the frame: long side, pixels
MAX_CANDIDATES = 12
MAX_BOXES = 24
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
                        "bearing_deg": _num(d.get("bearing_deg"), 1), "range_m": _num(d.get("distance_m"), 2)})
    return out


def hazards_of(hazard_list) -> list:
    """The live list as the explore step last left it: read, never expired or
    timed here (the agent's clock is its own: asking it would tick a test's
    counting clock, and expiry belongs to the step that owns the list)."""
    if hazard_list is None:
        return []
    try:
        return [{"id": h[0], "label": _text(h[5]) or None, "source": h[4]}
                for h in list(hazard_list._items)[:MAX_HAZARDS]]
    except Exception:  # noqa: BLE001 -- a reading about hazards never breaks a step
        return []


def build(result, *, perception, eye_read, hazard_list, step_now: float, mono_now: float = 0.0) -> dict:
    """One reading from a decided step. `perception` is the policy's
    Perception object for THIS frame or None; `eye_read` the floor eye's `last_read`."""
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
    elif "target_direction" in nav and not tier:
        read_by = "cloud"        # the `vision` policy: `brain/navigate.py`'s answer, no tiers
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
        "hazards": hazards_of(hazard_list),
        "did": {"action": result.action, "executed": bool(result.executed),
                "detail": _text(result.detail)},
    }


class ReadingHolder:
    """The latest reading and its frame's JPEG, one lock, swapped whole."""

    def __init__(self):
        self._lock = threading.Lock()
        self._reading: Optional[dict] = None
        self._jpeg: Optional[bytes] = None
        # Names the held picture; the token keeps one mission's ids apart from
        # the next one's on a page that is still holding the old picture.
        self._token, self._count = secrets.token_hex(4), itertools.count(1)
        self._picture: Optional[str] = None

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
            # A new id for any new picture. The step number cannot name it:
            # explore repeats one across its WAIT ticks.
            if jpeg is None:
                self._picture = None
            elif jpeg != self._jpeg or self._picture is None:
                self._picture = f"{self._token}-{next(self._count)}"
            self._reading, self._jpeg = reading, jpeg

    def clear(self) -> None:
        with self._lock:
            self._reading = self._jpeg = self._picture = None

    def view(self, *, running: bool, ended: bool, now_wall: float, have: str = "") -> dict:
        """The route's answer. `state`: none (no mission yet), waiting
        (running, no step decided), reading, ended (the last reading, kept).
        The picture rides in the same answer as the words, so they are never of
        two frames; `have` (the `picture_id` the page holds) leaves it out."""
        with self._lock:
            r, jpeg, picture = self._reading, self._jpeg, self._picture
        if r is None:
            return {"state": "waiting" if running else "none", "reading": None}
        age = max(0.0, now_wall - r["read_at"])
        out = {"state": "reading" if running else "ended",
               "age_s": round(age, 1), "stale": age > STALE_S, "stale_after_s": STALE_S,
               "has_image": jpeg is not None, "picture_id": picture, "reading": r}
        if jpeg is not None and have != picture:
            out["image_jpeg_base64"] = base64.b64encode(jpeg).decode("ascii")
        return out

    def snapshot(self) -> tuple:
        """(reading, jpeg) taken together, so a caller never pairs two frames."""
        with self._lock:
            return self._reading, self._jpeg


def now_wall() -> float:
    return time.time()
