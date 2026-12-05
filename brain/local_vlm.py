# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
brain/local_vlm.py

3.80.C (`docs/plans/ros-alignment/3.80-tiered-identity.md`): the brain's
client for the local VLM service (`service/local_vlm/`, 3.80.B), the middle
tier between perception and the cloud.

`ask(frame)` returns the service's answer -- `status` and the raw `score`;
the thresholds are the policy's (`brain/tiered.py`). It raises
`LocalVLMAbsent` only when there is no service to answer: a refused
connection or a 503 (loading, or its driver gone). A hang is not absence:
the client's own timeout comes back as status `timeout`, which the policy
counts as unable, so a wedged service costs `tier_local_max_unable`
questions and then the cloud is asked.
"""

from __future__ import annotations

import base64
import io
import logging
import math
from typing import Optional

import httpx
from robot.identity import mission_headers  # Y18 (3.309): x-mission-id

logger = logging.getLogger(__name__)

# B6 (2026-10-14): a deadline that falls inside the driver's image encode or
# prefill is felt by the NEXT request, which waits about 1 s for the
# cancelled one to end. The HTTP timeout allows the deadline plus that tail,
# so a healthy service is never cut off by its own client.
TAIL_S = 2.0

# 3.152: how long the policy's probe of a down VE waits for `/health`, under
# a second so a closed policy's probe ends within one (amendment 1).
PROBE_TIMEOUT_S = 0.8
# httpx bounds each phase, and the read per socket read, not the whole
# request (reviews 2-3); /health is one small reply, so in practice the sum.
# Most of it goes to the read, where a VE busy at 15 W is slow (review 3).
PROBE_TIMEOUT = httpx.Timeout(connect=0.2, read=0.5, write=0.05, pool=0.05)


# 3.80.D: Qwen2.5-VL answers a box in the pixels of the image it was fed,
# which its processor resizes ("smart_resize": each side to a multiple of 28,
# the area inside these bounds). Edge-LLM sizes the image by the engine's
# builder_config (min_image_tokens, max_image_tokens_per_image), not by
# preprocessor_config's `size`. A 640x480 frame is seen at 644x476. Checked on the board in 3.80.E (D10:
# the box's bearing against perception's).
PATCH = 28
# The bounds are the ENGINES' (3.80.I): built with min_image_tokens 128 and
# max_image_tokens 512 (each token one 28 x 28 patch; visual/config.json's
# builder_config, read by Edge-LLM's qwenViTRunner), not the model's stock
# 56 x 56 .. 28 x 28 x 16384. A 1280x720 frame is seen at 840x448; with the
# stock bound every box on it read 0.65x its true position, and a 320x200
# render (seen at 420x252) read 1.36x, to the right.
MIN_PIXELS = 28 * 28 * 128
MAX_PIXELS = 28 * 28 * 512


def model_size(width: int, height: int) -> tuple:
    """`(width, height)` of the image as Qwen2.5-VL sees it."""
    h = max(PATCH, round(height / PATCH) * PATCH)
    w = max(PATCH, round(width / PATCH) * PATCH)
    if h * w > MAX_PIXELS:
        beta = math.sqrt(height * width / MAX_PIXELS)
        h = max(PATCH, math.floor(height / beta / PATCH) * PATCH)
        w = max(PATCH, math.floor(width / beta / PATCH) * PATCH)
    elif h * w < MIN_PIXELS:
        beta = math.sqrt(MIN_PIXELS / (height * width))
        h = math.ceil(height * beta / PATCH) * PATCH
        w = math.ceil(width * beta / PATCH) * PATCH
    return w, h


def _box_frac(box, jpeg: bytes) -> Optional[list]:
    """The box as fractions of the image's width and height, clipped to it."""
    try:
        from PIL import Image
        w, h = model_size(*Image.open(io.BytesIO(jpeg)).size)
        x1, y1, x2, y2 = (float(v) for v in box)
    except Exception:  # noqa: BLE001 -- no box is better than a wrong one
        return None
    return [min(1.0, max(0.0, v)) for v in (x1 / w, y1 / h, x2 / w, y2 / h)]


# 3.308.B: the area of a 640x480 frame, the size 3.78's corpus was judged at
# (644x476 seen: 391 image tokens).
FRAME_AREA = 640 * 480


def vlm_copy(jpeg: bytes, max_area: int = FRAME_AREA) -> bytes:
    """An area-preserving copy of `jpeg` at no more than `max_area` pixels,
    the same aspect (a 1280x720 frame becomes 738x416, about
    391 image tokens). A frame already that small is returned untouched,
    never enlarged. Any failure returns the original: the full frame is
    slower, not wrong."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(jpeg))
        w, h = im.size
        if w * h <= max_area:
            return jpeg
        f = math.sqrt(max_area / (w * h))
        size = (max(1, int(w * f)), max(1, int(h * f)))
        out = io.BytesIO()
        im.convert("RGB").resize(size, Image.LANCZOS).save(out, format="JPEG", quality=90)
        return out.getvalue()
    except Exception:  # noqa: BLE001
        return jpeg


class LocalVLMAbsent(RuntimeError):
    """No local VLM to ask: not running, still loading, or its driver died."""


def _jpeg(frame: dict) -> Optional[bytes]:
    """The frame's pixels as JPEG bytes (the service takes JPEG only), or
    None if it has none."""
    b64 = frame.get("image_base64")
    if not b64:
        return None
    raw = base64.b64decode(b64)
    if raw.startswith(b"\xff\xd8"):
        return raw
    from PIL import Image  # a teleop phone may send PNG or HEIC-decoded frames
    out = io.BytesIO()
    Image.open(io.BytesIO(raw)).convert("RGB").save(out, format="JPEG", quality=90)
    return out.getvalue()


class LocalVLMClient:
    def __init__(self, url: str, target: str, *, secret: Optional[str] = None,
                 deadline_s: float = 3.0, client: Optional[httpx.Client] = None,
                 frame_640: bool = False):
        self.url = url.rstrip("/")
        self.target = target
        self.secret = secret
        self.deadline_s = float(deadline_s)
        self.timeout_s = self.deadline_s + TAIL_S
        # 3.308.B: send the model an area-preserving 640x480 copy of a larger
        # frame (the brain, YOLOE and CLIP keep the full one).
        self.frame_640 = bool(frame_640)
        self._http = client or httpx.Client(timeout=self.timeout_s)

    def ask(self, frame: dict, box: bool = False) -> dict:
        """`{"status", "score", ...}`; status `answered`, or an unable one
        (`timeout`, `unparsed`, `busy`, `error`). Raises LocalVLMAbsent.

        3.80.D: `box` asks for where, too (a sighting): a yes then carries
        `box` (the model's pixels) and `box_frac` (fractions of the frame),
        unless the deadline came first."""
        return self._post("identity", frame, box=box)

    def direction(self, frame: dict) -> dict:
        """3.80.F: the search question. `{"status", "direction", "p",
        "mass", ...}`: `direction` is `left`, `right` or `forward` when
        status is `answered`; the unable statuses and LocalVLMAbsent are
        `ask`'s."""
        got = self._post("direction", frame)
        if got.get("reason") == "HTTP 404":
            # A service from before 3.80.F: no direction to be had, which is
            # not the local tier failing (no escalation is earned by it).
            return {"status": "unsupported", "score": None, "reason": "HTTP 404"}
        return got

    def _post(self, route: str, frame: dict, box: bool = False) -> dict:
        try:
            jpeg = _jpeg(frame)
        except Exception as e:  # noqa: BLE001 -- a frame we cannot encode is unable, not absent
            return {"status": "error", "score": None, "reason": f"frame not encodable: {e}"}
        if jpeg is None:
            return {"status": "error", "score": None, "reason": "frame has no image"}
        if self.frame_640:
            jpeg = vlm_copy(jpeg)
        headers = {**({"x-app-secret": self.secret.encode("utf-8")} if self.secret else {}),
                   **mission_headers()}          # Y18 (3.309): x-mission-id
        body = {"image_b64": base64.b64encode(jpeg).decode(), "target": self.target,
                "deadline_s": self.deadline_s}
        if box:
            body["box"] = True
        try:
            r = self._http.post(f"{self.url}/{route}", json=body, headers=headers,
                                timeout=self.timeout_s)
        except httpx.TimeoutException:
            return {"status": "timeout", "score": None,
                    "reason": f"no reply in {self.timeout_s:g} s"}
        except httpx.HTTPError as e:
            # Refused, reset or dropped: the service is not there (an OOM
            # kill drops the connection mid-request).
            raise LocalVLMAbsent(f"local VLM unreachable: {e}") from e
        if r.status_code == 503:
            raise LocalVLMAbsent(f"local VLM not ready: {r.text[:200]}")
        if r.status_code != 200:
            # A wrong secret or a request it refuses is our fault; unable, so
            # the cloud is still reached after max_unable, and loud.
            logger.warning("local VLM answered %d: %s", r.status_code, r.text[:200])
            return {"status": "error", "score": None, "reason": f"HTTP {r.status_code}"}
        try:
            got = r.json()
        except ValueError:
            return {"status": "error", "score": None, "reason": "reply is not JSON"}
        if not isinstance(got, dict):
            return {"status": "error", "score": None, "reason": "reply is not an object"}
        if box and got.get("box") is not None:
            got["box_frac"] = _box_frac(got["box"], jpeg)
        return got

    __call__ = ask

    def healthy(self, timeout=PROBE_TIMEOUT) -> bool:
        """3.152: the service's free `/health` says `ready: true`. Never
        raises: a refusal, an error, a slow reply or a reply that is not
        ready are all False. Asked only while the policy holds VE down."""
        try:
            r = self._http.get(f"{self.url}/health", timeout=timeout)
            return r.status_code == 200 and (r.json() or {}).get("ready") is True
        except Exception:  # noqa: BLE001 -- any failure is "not ready"
            return False

    def close(self) -> None:
        self._http.close()
