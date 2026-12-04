# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/vlm-frame-3308/lat_a2.py

3.308.A's A2 on the board: 3.272's `lat_p7.py` (3.136.C's `lat.py`, the
timestamp shim, `procthor:val:0`'s three pairs), with the simulator
rendering at SIM_RENDER (the environment's; refused when unset, so a run
at 320x200 is never taken for A2) and this section's shim (3.272's plus the
render-time rows).

    SIM_RENDER=1280x720 python evaluations/vlm-frame-3308/lat_a2.py <out> --p7 20 --p6 0 --p5 0
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAT_P7_DIR = HERE.parent / "vlm-latency-3272"
sys.path.insert(0, str(LAT_P7_DIR))

import lat_p7  # noqa: E402

SHIM = HERE / "shim"


class RenderStack(lat_p7.ShimStack):
    def __init__(self, *a, extra_env=None, **k):
        env = dict(extra_env or {})
        env["SIM_RENDER"] = os.environ["SIM_RENDER"]
        super().__init__(*a, extra_env=env, **k)
        self.env["PYTHONPATH"] = str(SHIM)


def patch() -> None:
    lat_p7.patch()
    lat_p7.lat.LatStack = RenderStack


if __name__ == "__main__":
    if not os.environ.get("SIM_RENDER"):
        raise SystemExit("SIM_RENDER is not set (A2 is 1280x720)")
    lat_p7.p7_only(sys.argv[1:])
    patch()
    raise SystemExit(lat_p7.lat.main())
