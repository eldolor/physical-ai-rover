# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/vlm-latency-3272/timeline_3272.py

The shim's rows around each decided verdict of the named stacks, times in
seconds from the arrival's first question (negative: before it).

    python evaluations/vlm-latency-3272/timeline_3272.py <run>/board s005 s020 [--before 4]
"""

import argparse
import gzip
import json
from pathlib import Path

KEYS = ("k", "route", "box", "status", "score", "ve_ms", "decision_ms", "trigger", "held",
        "held_trigger", "tier", "confirmed", "undecided", "none", "local_status", "verdict_s")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("board")
    ap.add_argument("stacks", nargs="+")
    ap.add_argument("--before", type=float, default=4.0)
    a = ap.parse_args(argv)
    for s in a.stacks:
        p = Path(a.board) / s / "lat_shim.jsonl.gz"
        op = gzip.open if p.exists() else open
        p = p if p.exists() else p.with_suffix("")
        rows = [json.loads(line) for line in op(p, "rt") if line.strip()]
        for v in (r for r in rows if r["k"] == "verdict"):
            first = v["t"] - v["verdict_s"]
            print(f"== {s} verdict_s {v['verdict_s']} tier {v.get('tier')}")
            for r in sorted(rows, key=lambda r: r.get("t0", r.get("t"))):
                t = r.get("t0", r.get("t"))
                if first - a.before <= t <= v["t"] + 0.2:
                    t1 = r.get("t1", t)
                    print(f"  {t - first:+8.3f} {t1 - first:+8.3f}",
                          {k: r[k] for k in KEYS if r.get(k) is not None})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
