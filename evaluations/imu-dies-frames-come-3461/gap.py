# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.B, uncounted, no bar: how long an IMU that lives again stays dead, for three limits of the gap that starts the 1.5 s again
(`ALIVE_GAP_S`), and whether an IMU that goes on and off is ever called alive. `ImuAlive` alone, pure Python, noise of its own in each run as the standing simulated IMU has it (gyro 1.6 counts, so that
two samples in a row are now and then equal), a frame every 0.05 s with 2 ms of jitter, a sample every 0.1 s, late by 0.1 s with the
probability `late`.

    python evaluations/imu-dies-frames-come-3461/gap.py [RUNS]"""
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from robot.attitude import ImuAlive  # noqa: E402

KEYS, GAPS = ("ax", "ay", "az", "gx", "gy", "gz"), (0.20, 0.25, 0.30)
ON_OFF = ((1.0, 0.2), (1.0, 0.3), (1.0, 0.4), (1.0, 1.0), (0.5, 0.3), (0.1, 0.2), (0.1, 0.3))


def new(rng):
    return dict(zip(KEYS, [round(rng.gauss(0, 80)), round(rng.gauss(0, 80)), 8192 + round(rng.gauss(0, 80)), *(round(rng.gauss(0, 1.6)) for _ in range(3))]))


def back(alive, seed, late):
    rng = random.Random(seed)
    sent, due, first = new(rng), 0, None
    for n in range(2000):
        t = n * 0.05 + rng.uniform(-0.002, 0.002)
        if n == 40 or n >= due and not 20 <= n < 40:         # frames 20 to 39: one sample held for 1 s
            sent, due = new(rng), n + (4 if rng.random() < late else 2)
        alive.feed(sent, t)
        if n >= 40:
            first = t if first is None else first
            if not alive.why:
                return t - first
    return float("inf")


def on_off(alive, seed, on, off, seconds=60):
    """An IMU that lives for `on` s and holds its last sample for `off` s, in turn, after a first death: the share of the frames in which it
    is called alive. The turn starts at a moment of its own."""
    rng = random.Random(seed)
    sent, due, free, shift = new(rng), 0, 0, rng.uniform(0, on + off)
    for n in range(40 + 20 * seconds):
        t = n * 0.05 + rng.uniform(-0.002, 0.002)
        living = n < 20 or n >= 40 and (t + shift) % (on + off) < on
        if living and n >= due:
            sent, due = new(rng), n + 2
        alive.feed(sent, t)
        free += n >= 40 and not alive.why
    return free / (20 * seconds)


if __name__ == "__main__":
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else 4000
    for gap in GAPS:
        for late in (0.0, 0.1, 0.3):
            got = sorted(back(ImuAlive(alive_gap_s=gap), s, late) for s in range(runs))
            print(json.dumps({"gap_s": gap, "late": late, "runs": runs, "over_2s_percent": round(100 * sum(g > 2 for g in got) / runs, 2), "half_s": round(got[runs // 2], 2),
                              "99_in_100_s": round(got[int(0.99 * runs)], 2), "longest_s": round(got[-1], 2)}))
    for on, off in ON_OFF:
        for gap in GAPS:
            got = [on_off(ImuAlive(alive_gap_s=gap), s, on, off) for s in range(150)]
            print(json.dumps({"on_s": on, "off_s": off, "gap_s": gap, "runs_of_60_s": 150, "runs_ever_alive_percent": round(100 * sum(g > 0 for g in got) / 150, 1), "time_alive_percent": round(100 * sum(got) / 150, 1)}))
