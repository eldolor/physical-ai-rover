# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.236.A criterion 6, step 5 under the 2026-12-02 amendment: the container
log (`docker logs -t`) split at T0 + 60 s, T0 being the epoch second at which
`live.py up` saw `ros_up` and a `usable` map. Lines matching the pattern
before the cut are listed as bring-up, after it are the bar's window.

    python amended_grep.py LOG T0_EPOCH OUT_PREFIX"""
import datetime as dt
import re
import sys

PAT = re.compile(r"outdated|dropping message|extrapolation", re.I)
log, t0, out = sys.argv[1], float(sys.argv[2]), sys.argv[3]
cut = t0 + 60.0
before, after, total = [], [], 0
for line in open(log, errors="replace"):
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?Z ", line)
    if not m:
        continue
    total += 1
    ts = dt.datetime.fromisoformat(m.group(1)).replace(tzinfo=dt.timezone.utc).timestamp() + float(m.group(2) or 0)
    if PAT.search(line):
        (after if ts >= cut else before).append(f"[t0{ts - t0:+.1f}s] {line.rstrip()}")
open(out + "-bringup.txt", "w").write("\n".join(before) + ("\n" if before else ""))
open(out + "-window.txt", "w").write("\n".join(after) + ("\n" if after else ""))
bad = [x for x in after if re.search(r"collision_monitor|local_costmap|global_costmap", x)]
print(f"lines {total}; matches before cut (bring-up) {len(before)}; in window {len(after)}; "
      f"in window from collision_monitor or costmaps {len(bad)}")
