# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.B, uncounted, no bar: do four stacks at once move the times? The same runs of bars 3, 7, 8 and 12 with one stack at a time and with
four. Run numbers from 9000 on, so none of them is a counted run's.

    python evaluations/imu-dies-frames-come-3461/lanes.py ROWS.jsonl --dev WORKTREE_OF_DEV LANES
    python evaluations/imu-dies-frames-come-3461/lanes.py ROWS.jsonl              the table"""
import collections
import concurrent.futures
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import count as c  # noqa: E402

JOBS = [(b, case, side, 9000 + i) for i in range(10) for b, case, side in (("7", "missing", "built"), ("7", "missing", "dev"), ("3", "hold moving", "built"), ("8", "zeros", "built"), ("12", "hold 0.5", "built"))]
TIMES = {"7": "told_s", "3": "refused_s", "8": "free_s", "12": "refused_s"}


if __name__ == "__main__":
    if len(sys.argv) > 2:
        dev, lanes = Path(sys.argv[3]).resolve(), int(sys.argv[4])
        c.AT["built"] = c.stamp()
        with concurrent.futures.ThreadPoolExecutor(lanes) as pool, open(sys.argv[1], "a") as f:
            for row in pool.map(lambda j: c.one(j, dev, False, lanes), JOBS):
                f.write(json.dumps(row) + "\n")
        raise SystemExit
    by = collections.defaultdict(list)
    for r in map(json.loads, open(sys.argv[1])):
        by[r["bar"], r["case"], r["side"], r["lanes"]].append(r)
    for (bar, case, side, lanes), rows in sorted(by.items()):
        # from the last new sample where the run knows it, so that the moment of the death in a frame does not blur the comparison
        t = [r[TIMES[bar]] + (r.get("last_new_s") or 0) for r in rows if r.get(TIMES[bar])]
        print(json.dumps({"bar": bar, "case": case, "side": side, "lanes": lanes, "runs": len(rows), "with_a_time": len(t), "broke": sum("broke" in r for r in rows), **({"least": round(min(t), 3), "half": round(statistics.median(t), 3), "most": round(max(t), 3)} if t else {}),
                          "late_s": max(r["late_s"] for r in rows), "void": sum(bool(r.get("void")) for r in rows), "load": max(x for r in rows for x in r["load"])}))
