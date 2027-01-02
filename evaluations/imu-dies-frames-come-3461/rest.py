# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.A: the Rover's IMU standing still, from `evaluations/rover-2026-11-30/raw_tilt.log` (real Rover, one frame a second, the
first 70 rows: nobody touches it), and the trial design fed with it. Uncounted.

    python evaluations/imu-dies-frames-come-3461/rest.py [--hours 4]

The log has no two frames in a row, so how long a sample repeats is NOT in it. The second half makes frames at 19.6 Hz, each
axis drawn on its own from the 70 rows, a new sample every `refresh` seconds: that is a model, not a recording."""
import argparse
import itertools
import json
import random
import re
import statistics
from pathlib import Path

from alive import ImuAlive

AXES = ("ax", "ay", "az", "gx", "gy", "gz")
LOG = Path(__file__).resolve().parents[1] / "rover-2026-11-30/raw_tilt.log"


def rows():
    out = [re.findall(r"\[([^\]]+)\]", x) for x in LOG.read_text().splitlines()]
    return [tuple(int(v) for v in ",".join(r).split(",")) for r in out if len(r) == 2]


def longest(seq):
    return max(len(list(g)) for _, g in itertools.groupby(seq))


def model(rest, hours, refresh_s, rng, frame_s=0.051):
    """(times the design called a healthy IMU dead, the longest run of frames with one accelerometer triple, with one gyro triple)."""
    d, t, due, deaths, was, run, top = ImuAlive(), 0.0, 0.0, 0, True, {"a": 0, "g": 0}, {"a": 0, "g": 0}
    raw = old = None
    cols = list(zip(*rest))
    while t < hours * 3600:
        if t >= due:
            raw, due = {k: rng.choice(c) for k, c in zip(AXES, cols)}, due + refresh_s
        for s in "ag":
            run[s] = run[s] + 1 if old and all(raw[s + x] == old[s + x] for x in "xyz") else 1
            top[s] = max(top[s], run[s])
        old, ok = raw, d.feed(raw, t) is None
        deaths += was and not ok
        was, t = ok, t + frame_s
    return deaths, top["a"], top["g"]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--hours", type=float, default=4.0)
    a = p.parse_args()
    every = rows()
    rest = every[:70]
    print(json.dumps({"rows": len(every), "rest": len(rest), "sd": {k: round(statistics.pstdev(c), 1) for k, c in zip(AXES, zip(*rest))},
                      "mean": {k: round(statistics.mean(c), 1) for k, c in zip(AXES, zip(*rest))},
                      "longest_run_1_hz": {**{k: longest([r[i] for r in rest]) for i, k in enumerate(AXES)}, "accel": longest([r[:3] for r in rest]),
                                           "gyro": longest([r[3:] for r in rest]), "all": longest(rest)},
                      "equal_pairs": {n: sum(x[s] == y[s] for x, y in itertools.combinations(rest, 2)) for n, s in
                                      (("accel", slice(0, 3)), ("gyro", slice(3, 6)), ("all", slice(0, 6)))},
                      "pairs": len(rest) * (len(rest) - 1) // 2}))
    for refresh in (0.073, 0.1, 0.2, 0.3, 0.4, 0.5):
        print(json.dumps({"refresh_s": refresh, "hours": a.hours, "deaths, longest accel, longest gyro": model(rest, a.hours, refresh, random.Random(3461))}))
