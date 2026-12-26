# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.440 B8: import time of two unpacked vision zips, interleaved fresh processes.

    <python with the lock's deps> import_time.py <before dir> <after dir>
"""
import os
import statistics
import subprocess
import sys

CODE = "import time; t = time.perf_counter(); import vision_handler; print((time.perf_counter() - t) * 1e3)"
got = {d: [] for d in sys.argv[1:3]}
for _ in range(20):
    for d, times in got.items():
        r = subprocess.run([sys.executable, "-c", CODE], cwd=d, capture_output=True, text=True, check=True,
                           env={**os.environ, "AWS_DEFAULT_REGION": "us-east-2"})
        times.append(float(r.stdout))
for d, times in got.items():
    print(d, f"median {statistics.median(times):.0f} ms, min {min(times):.0f}, max {max(times):.0f}, n {len(times)}")
