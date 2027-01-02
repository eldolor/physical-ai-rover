# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.B, uncounted, no bar: how long an IMU that lives again stays dead, for three limits of the gap that starts the 1.5 s again (the
design has 0.20 s). `ImuAlive` alone, pure Python, noise of its own in each run as the standing simulated IMU has it (gyro 1.6 counts, so that
two samples in a row are now and then equal), a frame every 0.05 s with 2 ms of jitter, a sample every 0.1 s, late by 0.1 s with the
probability `late`.

    python evaluations/imu-dies-frames-come-3461/gap.py [RUNS]"""
import inspect
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import robot.attitude as A  # noqa: E402

KEYS, SOURCE, LIMIT = ("ax", "ay", "az", "gx", "gy", "gz"), inspect.getsource(A.ImuAlive), "self.dead_s / 2"
assert SOURCE.count(LIMIT) == 1


def back(alive, seed, late):
    rng = random.Random(seed)

    def new():
        return dict(zip(KEYS, [round(rng.gauss(0, 80)), round(rng.gauss(0, 80)), 8192 + round(rng.gauss(0, 80)), *(round(rng.gauss(0, 1.6)) for _ in range(3))]))
    sent, due, first = new(), 0, None
    for n in range(2000):
        t = n * 0.05 + rng.uniform(-0.002, 0.002)
        if n == 40 or n >= due and not 20 <= n < 40:         # frames 20 to 39: one sample held for 1 s
            sent, due = new(), n + (4 if rng.random() < late else 2)
        alive.feed(sent, t)
        if n >= 40:
            first = t if first is None else first
            if not alive.why:
                return t - first
    return float("inf")


if __name__ == "__main__":
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else 4000
    for gap in (0.20, 0.25, 0.30):
        space = dict(vars(A))
        exec(SOURCE.replace(LIMIT, str(gap)), space)  # noqa: S102
        for late in (0.0, 0.1, 0.3):
            got = sorted(back(space["ImuAlive"](), s, late) for s in range(runs))
            print(json.dumps({"gap_s": gap, "late": late, "runs": runs, "over_2s_percent": round(100 * sum(g > 2 for g in got) / runs, 2), "half_s": round(got[runs // 2], 2),
                              "99_in_100_s": round(got[int(0.99 * runs)], 2), "longest_s": round(got[-1], 2)}))
