# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.B, uncounted, no bar: how long an IMU that lives again stays dead when some of its samples come 0.1 s late. `ImuAlive` alone,
pure Python: a frame every 0.05 s, a sample due every 0.1 s, each late by one sample's time with the probability `late`.

    python evaluations/imu-dies-frames-come-3461/late_back.py [SEEDS]"""
import json
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from robot.attitude import DEAD_S, ImuAlive  # noqa: E402

KEYS = ("ax", "ay", "az", "gx", "gy", "gz")


def back(seed, late, jitter, every):
    """Seconds from the first good frame to alive; None: not within 196 s. A late sample comes just 0.2 s after the one before it, and a
    sum of 0.05 s steps is now and then a hair under that. `every`: each such gap counts as missing."""
    rng, alive, t = random.Random(seed), ImuAlive(dead_s=DEAD_S - 1e-9 * every), 0.0

    def new():
        return dict(zip(KEYS, (rng.randint(-60, 60), rng.randint(-60, 60), 8192 + rng.randint(-60, 60), *(rng.randint(-20, 20) for _ in range(3)))))
    sent, due = new(), 0
    for n in range(4000):
        t = n * 0.05 + (rng.uniform(-jitter, jitter) if jitter else 0.0)
        if 40 <= n < 80:                         # dead: one sample held for 2 s
            alive.feed(sent, t)
            first = None
            continue
        if n == 80:
            due = n
            assert alive.why
        if n >= due:
            sent, due = new(), n + (4 if rng.random() < late else 2)
        alive.feed(sent, t)
        if n >= 80:
            first = t if first is None else first
            if not alive.why:
                return t - first
    return None


if __name__ == "__main__":
    seeds = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
    for late in (0.0, 0.1, 0.3):
        for jitter, every in ((0.0, False), (0.0, True), (0.005, False)):
            got = [back(s, late, jitter, every) for s in range(seeds)]
            never, got = got.count(None), sorted(float("inf") if g is None else g for g in got)
            print(json.dumps({"late": late, "jitter_s": jitter, "every_gap_counts": every, "seeds": seeds, "half_s": round(statistics.median(got), 2), "nine_in_ten_s": round(got[int(0.9 * seeds)], 2),
                              "longest_s": round(max(g for g in got if g < 1e9), 2), "not_within_196_s": never}))
