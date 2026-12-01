# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/vlm-latency-3272/lat_p7.py

3.272.A on the board: 3.136.C's `lat.py` (amendment 7's stack, its P7
missions, its records), changed in two things only:

* each stack's brain and robot server load this section's `shim/` (the
  timestamps of criterion 1) in place of 3.136's `shim_lat/`;
* the (house, target) pairs are `procthor:val:0`'s three (all seven slow
  verdicts of 3.136.C runs 3-4 were there; `dog bed` is the fast control).

    python evaluations/vlm-latency-3272/lat_p7.py <out> --p7 20 --p6 0 --p5 0

Run by `lat_p7.sh` (3.136's `lat.sh` conditions) through `board_3272.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAT_DIR = HERE.parent / "jetson-perf-3136"
SHIM = HERE / "shim"
sys.path.insert(0, str(LAT_DIR))

import lat  # noqa: E402

PAIRS = (("procthor:val:0", "red backpack"), ("procthor:val:0", "box"),
         ("procthor:val:0", "dog bed"))


class ShimStack(lat.LatStack):
    """3.136's stack, its brain and robot server on this section's shim."""

    def __init__(self, *a, extra_env=None, **k):
        env = dict(extra_env or {})
        env["PYTHONPATH"] = str(SHIM)
        super().__init__(*a, extra_env=env, **k)


def patch(mod=lat) -> None:
    mod.QUICK = PAIRS
    mod.LatStack = ShimStack


def p7_only(argv) -> None:
    """This shim has no `scan` or `stop_in` rows, so P5 and P6 would score
    as gaps, not readings (review): refused here."""
    for flag in ("--p5", "--p6"):
        if flag in argv and argv[argv.index(flag) + 1:][:1] != ["0"]:
            raise SystemExit(f"{flag} must be 0 under 3.272's shim")
        if flag not in argv:
            raise SystemExit(f"pass {flag} 0: lat.py's default measures it")


if __name__ == "__main__":
    p7_only(sys.argv[1:])
    patch()
    raise SystemExit(lat.main())
