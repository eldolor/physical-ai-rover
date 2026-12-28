# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
Bar 12's `live.py` on the tree that lands (M106 term 5, M107), unchanged,
with `dev` read as the commit the branch was rebased on.

    PICAR_3447_FIX=<landing sha> python evaluations/slowed-line-3447/live_landing.py <dev sha> <out.json>

`common.check_arms()` compares every file a run loads with the two arms'
commits. The counted `dev`, `a08eca813`, is older than other sections' code
on the landing tree, so it would refuse. Against the new base it still
proves that `robot/safety.py` is the only one that differs from `dev`. The
record gets that sha too.
"""
import json
import runpy
import sys
from pathlib import Path

import common

if __name__ == "__main__":
    dev, out = sys.argv[1:3]
    common.DEV_SHA = dev
    if common.FIX == "worktree":
        raise SystemExit("name the landing commit in PICAR_3447_FIX")
    if common._git("rev-parse", "HEAD") != common._git("rev-parse", common.FIX):
        raise SystemExit("PICAR_3447_FIX is not the commit checked out")
    sys.argv = [str(common.HERE / "live.py"), out]
    try:
        runpy.run_path(sys.argv[0], run_name="__main__")
    finally:
        if Path(out).exists():
            Path(out).write_text(json.dumps({"dev": common.sha("dev"), **json.loads(Path(out).read_text())}, indent=1) + "\n")
