# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/vlm-frame-3308/shim/sitecustomize.py

3.308.A's two readings, on top of 3.272's timestamp shim (loaded first, its
own rows unchanged; it installs its import hook only when LAT_SHIM_LOG is
set, so this one installs it otherwise). Nothing in sim/ or tools/ is edited.

| what                        | when                  | effect |
|-----------------------------|-----------------------|--------|
| `MockRobot.get_camera_frame` | LAT_SHIM_LOG is set   | a row in `<LAT_SHIM_LOG>.render`: t0, t1, the picture's w x h (A3's render time, in the sensor server and the robot server, under the run's load) |
| `Path.read_bytes` of a .jpg under a `recordings` directory | A1_RESIZE=WxH is set | the bytes come back as a WxH JPEG (A1: 3.78's 299 frames at 1280x720). `python -m` runs the bench as `__main__`, where an import hook cannot reach it, so the read is what is wrapped. The bench's timer starts after the read. |
"""

import importlib.util
import json
import os
import sys
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_SHIM_3272 = os.path.join(_HERE, "..", "..", "vlm-latency-3272", "shim", "sitecustomize.py")

if __name__ == "_system_sitecustomize":
    # 3272's shim chains "the next sitecustomize on the path", which is this
    # file again: the second load does nothing.
    raise ImportError("already loaded")

_spec = importlib.util.spec_from_file_location("_shim_3272", _SHIM_3272)
_base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_base)

_LOG = os.environ.get("LAT_SHIM_LOG", "")
_RESIZE = os.environ.get("A1_RESIZE", "")
_lock = threading.Lock()
_fh = None


def _render_row(row: dict) -> None:
    global _fh
    try:
        with _lock:
            if _fh is None:
                _fh = open(_LOG + ".render", "a", buffering=1)
            _fh.write(json.dumps({**row, "pid": os.getpid()}) + "\n")
    except OSError:
        pass


def _patch_mock_robot(mod) -> None:
    inner = mod.MockRobot.get_camera_frame

    def wrapped(self, *a, **k):
        t0 = time.monotonic()
        try:
            return inner(self, *a, **k)
        finally:
            _render_row({"t0": round(t0, 4), "t1": round(time.monotonic(), 4),
                         "w": getattr(self, "render_width", None),
                         "h": getattr(self, "render_height", None),
                         "render": bool(getattr(self, "render", False))})

    mod.MockRobot.get_camera_frame = wrapped


def _patch_read_bytes() -> None:
    import io
    import pathlib
    w, _, h = _RESIZE.lower().partition("x")
    size = (int(w), int(h))
    inner = pathlib.Path.read_bytes

    def read_bytes(self):
        data = inner(self)
        if self.suffix.lower() not in (".jpg", ".jpeg") or "recordings" not in self.parts:
            return data
        from PIL import Image
        im = Image.open(io.BytesIO(data)).convert("RGB").resize(size, Image.BILINEAR)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=90)
        if os.environ.get("A1_VLM_COPY") == "1":
            # 3.308.B: the bench posts straight to the service, not through
            # the brain's client, so it applies the client's own 640x480-area
            # copy (brain.local_vlm.vlm_copy) after the 1280x720 resize.
            from brain.local_vlm import vlm_copy
            return vlm_copy(buf.getvalue())
        return buf.getvalue()

    pathlib.Path.read_bytes = read_bytes


if _LOG:
    _base._PATCH["sim.mock_robot"] = _patch_mock_robot
    if "sim.mock_robot" in sys.modules:
        _patch_mock_robot(sys.modules["sim.mock_robot"])
if _RESIZE:
    _patch_read_bytes()
