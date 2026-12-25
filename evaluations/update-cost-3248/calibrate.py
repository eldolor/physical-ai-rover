# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.248.D: the quiet CPU time of `tests/stamp_yardstick.py`'s stamp, timed
beside `RetraceTrack.update()` as criterion 6's test does; 12 fresh processes."""
import json
import math
import os
import pathlib
import statistics
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

if len(sys.argv) > 1 and sys.argv[1] == "one":
    from robot.body import nominal
    from robot.retrace import RetraceTrack
    from tests.stamp_yardstick import stamp
    track, cells = RetraceTrack(nominal()), {}
    t = s = x = y = 0.0
    ups, refs = [], []
    for k in range(400):
        s += 0.01
        t += 0.05
        h = (k * 0.5) % 360.0
        x += 0.01 * math.cos(math.radians(h))
        y += 0.01 * math.sin(math.radians(h))
        a = time.thread_time()
        track.update(t, s, h)
        b = time.thread_time()
        stamp(cells, t, x, y, h)
        c = time.thread_time()
        ups.append((b - a) * 1000.0)
        refs.append((c - b) * 1000.0)
    print(json.dumps({"update": statistics.median(ups), "stamp": statistics.median(refs),
                      "ratio": statistics.median(u / r for u, r in zip(ups, refs)),
                      "load1": os.getloadavg()[0]}))
else:
    while os.getloadavg()[0] >= 1.5:
        time.sleep(2.0)
    rows = [json.loads(subprocess.check_output([sys.executable, __file__, "one"], cwd=ROOT))
            for _ in range(12)]
    json.dump(rows, open(sys.argv[1], "w"), indent=1)
    for key in ("update", "stamp", "ratio", "load1"):
        v = [r[key] for r in rows]
        print(key, round(statistics.median(v), 4), round(min(v), 4), round(max(v), 4))
