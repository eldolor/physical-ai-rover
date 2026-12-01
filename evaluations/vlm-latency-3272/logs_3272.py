# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/vlm-latency-3272/logs_3272.py

3.272's read of 3.136.C runs 3-4 (before any measurement): each P7 verdict
with its mission's end and the board's sysfs samples over [end - verdict_s
- 3 s, end + 0.5 s] (`MemAvailable` minimum, GPU temperature maximum, GPU
clock), slowest first.

    python evaluations/vlm-latency-3272/logs_3272.py \
        evaluations/jetson-perf-3136/board/lat-run4-20261201-0747 \
        evaluations/jetson-perf-3136/board/lat-run3-20261130-1110
"""

import gzip
import json
import os
import sys


def main(runs) -> int:
    for run in runs:
        print("==", run)
        b = os.path.join(run, "board")
        p7 = [json.loads(line) for line in open(os.path.join(b, "p7.jsonl"))]
        tel = os.path.join(b, "telemetry", "sysfs.jsonl")
        rows = []
        if os.path.exists(tel + ".gz"):
            rows = [json.loads(line) for line in gzip.open(tel + ".gz", "rt")]
        elif os.path.exists(tel):
            rows = [json.loads(line) for line in open(tel)]
        out = []
        for r in p7:
            d = os.path.join(b, "s%03d" % r["stack"])
            end = None
            try:
                for line in open(os.path.join(d, "interventions", "interventions.jsonl")):
                    end = json.loads(line)["ended_at"]
            except (OSError, ValueError, KeyError):
                pass
            w = [x for x in rows if end and end - r["verdict_s"] - 3 <= x.get("t", 0) <= end + 0.5]
            mem = min((x["mem_mb"] for x in w if x.get("mem_mb") is not None), default=None)
            gt = max(((x.get("temps") or {}).get("gpu-thermal", 0) for x in w), default=0) / 1000
            ghz = sorted(set(x["gpu_hz"][0] // 1000000 for x in w if x.get("gpu_hz")))
            score = r.get("local_score")
            out.append((r["verdict_s"], f"s{r['stack']:03d} {r['house']:18s} {r['target']:14s} "
                        f"{str(r.get('tier')):5s} v={r['verdict_s']:.3f} "
                        f"score={'-' if score is None else f'{score:.2f}'} "
                        f"end={end} mem_min={mem} gpuT={gt:.1f} gpuMHz={ghz}"))
        for _, s in sorted(out, reverse=True):
            print(s)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
