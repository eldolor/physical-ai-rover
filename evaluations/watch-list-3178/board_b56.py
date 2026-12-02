# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.178.B5's first-frame half, on the board: the time from a new target (and
a new list) to its first perceived frame, text cache empty, list off and on.

  PICAR_TEXT_CACHE=<empty dir> .venv/bin/python evaluations/watch-list-3178/board_b56.py first off|on [target]

Prints one JSON line. Run it from a checkout with the weights and recordings
beside it (tools/jetson/README.md). The per-frame half is
`control.perception_eval score --device cuda [--watch default]`.
"""
import json
import sys
import time
from pathlib import Path


def main() -> int:
    if len(sys.argv) < 3 or sys.argv[1] != "first" or sys.argv[2] not in ("off", "on"):
        print(__doc__)
        return 2
    mode = sys.argv[2]
    target = sys.argv[3] if len(sys.argv) > 3 else "red backpack"
    from brain.perceive import pipeline_for
    from brain.watch_list import DEFAULT_WATCH_LIST
    from control.perception_eval import frame_dict
    frame = frame_dict(Path("recordings/red-backpack-20260921-203152/frame-0000.jpg"))
    t0 = time.perf_counter()
    pipe = pipeline_for(target, device="cuda",
                        watch=list(DEFAULT_WATCH_LIST) if mode == "on" else ())
    t1 = time.perf_counter()
    pipe.perceive(frame)
    t2 = time.perf_counter()
    pipe.perceive(frame)
    t3 = time.perf_counter()
    print(json.dumps({"mode": mode, "target": target, "build_s": round(t1 - t0, 2),
                      "first_frame_s": round(t2 - t1, 2),
                      "target_to_first_frame_s": round(t2 - t0, 2),
                      "second_frame_s": round(t3 - t2, 3)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
