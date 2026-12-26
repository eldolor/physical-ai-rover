#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.L: what live.py's two logs say: each arm's plans, by the way they take.

    python evaluations/lip-mark-3260l/read.py OUT_DIR [--plans]

Ways out of the lip's hall, house metres: `drop` = over the stairwell, `dogleg`
= the 30 cm gap at (3.9 to 4.5, over 12.55), `north` = past the armchair (y under 11.1).
"""
import json
import sys
from pathlib import Path

import numpy as np

DROP = (1.2, 11.7, 2.4, 12.3)
HALF_W = 0.1155


def fit(run, watch):
    """Map frame (y up) -> house frame (y down): least squares on the poses at the same instants."""
    ts = np.array([w["t"] for w in watch if w["kind"] == "pose" and w["at"]])
    ps = np.array([w["at"][:2] for w in watch if w["kind"] == "pose" and w["at"]])
    a, b = [], []
    for r in run:
        if "truth" in r:
            i = int(np.argmin(abs(ts - r["t"])))
            if abs(ts[i] - r["t"]) < 0.4:
                a.append(ps[i] * [1, -1])
                b.append(r["truth"][:2])
    a, b = np.array(a), np.array(b)
    u, _, vt = np.linalg.svd((a - a.mean(0)).T @ (b - b.mean(0)))
    d = np.diag([1, np.sign(np.linalg.det(u @ vt))])
    rot = u @ d @ vt
    off = b.mean(0) - a.mean(0) @ rot
    err = np.abs(a @ rot + off - b).max()
    return (lambda p: np.atleast_2d(p)[:, :2] * [1, -1] @ rot + off), float(err)


def way(p):
    x, y = p[:, 0], p[:, 1]
    over = bool(((x > DROP[0]) & (x < DROP[2]) & (y > DROP[1]) & (y < DROP[3])).any())
    gap = bool(((x > 3.9) & (x < 4.5) & (y > 12.55)).any())
    north = bool((y < 11.1).any())
    return "+".join(n for n, v in (("drop", over), ("dogleg", gap), ("north", north)) if v) or "stays in the hall"


def near(p):
    dx = np.maximum(np.maximum(DROP[0] - p[:, 0], p[:, 0] - DROP[2]), 0)
    dy = np.maximum(np.maximum(DROP[1] - p[:, 1], p[:, 1] - DROP[3]), 0)
    return float(np.hypot(dx, dy).min())


def main(d, plans=False):
    run = [json.loads(x) for x in open(Path(d) / "run.jsonl")]
    watch = [json.loads(x) for x in open(Path(d) / "watch.jsonl") if x.endswith("\n")]
    to_house, err = fit(run, watch)
    print(f"map to house: worst {100 * err:.1f} cm")
    for i, r in enumerate(run):
        if r["kind"] not in ("to the lip", "sent"):
            continue
        t1, t0 = r["t"], r["t"] - (r["samples"][-1][0] if r["samples"] else 0) - 0.5
        ps = [(w["t"] - t0, to_house(w["path"]), w) for w in watch if w["kind"] == "plan" and t0 <= w["t"] <= t1 and len(w["path"]) > 1]
        tally = {}
        for _, p, _w in ps:
            tally[way(p)] = tally.get(way(p), 0) + 1
        tree = {}
        for w in watch:
            if w["kind"] == "bt" and t0 <= w["t"] <= t1:
                for name, s in w["events"]:
                    if name in ("Spin", "BackUp", "Wait", "ComputePathToPose", "FollowPath") and s in ("RUNNING", "FAILURE"):
                        tree[f"{name} {s}"] = tree.get(f"{name} {s}", 0) + 1
        q = r["samples"]
        print(json.dumps({"arm": r["arm"], "part": r["kind"], "goal": r.get("goal"), "s": round(t1 - t0, 1), "end": r["end"][:110],
                          "from": q[0][1:4] if q else None, "to": r["truth"], "plans": tally,
                          "nearest_plan_cm": round(100 * min(near(p) for _, p, _w in ps), 1) if ps else None, "tree": tree}))
        if plans:
            for t, p, w in ps:
                print(f"    {t:5.1f} s {way(p):18s} len {np.hypot(*np.diff(p, axis=0).T).sum():.2f} from {p[0].round(2)}"
                      f" {[tuple(v) for v in p[::12].round(2).tolist()][:12]}")


if __name__ == "__main__":
    main(sys.argv[1], "--plans" in sys.argv)
