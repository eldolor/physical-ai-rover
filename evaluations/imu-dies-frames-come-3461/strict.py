# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.A: is the trial design ever looser than today's guard? The same frames into both. Uncounted.

    python evaluations/imu-dies-frames-come-3461/strict.py [--runs 400]

Pure Python: the real `AttitudeEstimator` and `TiltGuard`, no wheels, so no braking allowance and a trip holds at once. Each run
draws a fault (or none), its time and its length, a real dip (or none), and a move that is straight, a turn or both. At every
frame: whatever today's guard takes off a move, the design's takes off too, and the two guards' trips are the same."""
import argparse
import collections
import json
import math
import random

from alive import ImuAlive, patch_guard
from robot.attitude import GYRO_LSB_PER_DPS, AttitudeEstimator, raw_from_body
from robot.tilt_guard import TiltGuard

today_limit, _ = patch_guard()
FAULTS = ("none", "zeros", "hold", "hold_rate", "accel0", "gyro", "ax")


class Body:
    def __init__(self):
        self.t, self.est, self.alive = 0.0, AttitudeEstimator(), ImuAlive()

    def get_attitude(self):
        return {**self.est.reading(self.t, 0.25), "dead": self.alive.why}

    def get_wheel_state(self):
        return {"usable": False}


def spoil(fault, raw, held, rate):
    if fault == "zeros":
        return {k: 0 for k in raw}
    if fault == "hold":
        return held
    if fault == "hold_rate":
        return {**held, "gy": int(-rate * GYRO_LSB_PER_DPS)}
    return {**raw, **{"accel0": dict(ax=0, ay=0, az=0), "gyro": {k: held[k] for k in ("gx", "gy", "gz")}, "ax": {"ax": held["ax"]}}.get(fault, {})}


def run(seed, out):
    rng = random.Random(seed)
    fault, rate, turn = rng.choice(FAULTS), rng.uniform(-25, 25), rng.choice(((0.1, 0.0), (0.0, 0.5), (0.1, 0.5), (-0.1, 0.0)))
    start, length = rng.uniform(1, 2), rng.choice((0.3, 1.0, 9.0))
    dip_at, dip, over = rng.uniform(0.5, 6), rng.choice((0, -6, -6, 6)), rng.uniform(0.1, 1.0)
    body, last, held = Body(), 0.0, None
    a, b = TiltGuard(body, clock=lambda: body.t), TiltGuard(body, clock=lambda: body.t)
    raw, n, looser, other, stricter = None, 0, 0, 0, 0
    while body.t < 7:
        if n % 2 == 0:                           # a new sample in every second frame
            p = dip * min(1.0, max(0.0, (body.t - dip_at) / over))
            w, last = (p - last) / 0.1, p
            g = rng.gauss
            raw = raw_from_body((math.sin(math.radians(p)) + g(0, .01), g(0, .01), math.cos(math.radians(p)) + g(0, .01)), (g(0, .3), -w + g(0, .3), g(0, .3)))
        sent = raw
        if start <= body.t < start + length:
            held = held or dict(raw)
            sent = spoil(fault, raw, held, rate)
        body.alive.feed(sent, body.t)
        body.est.update(sent, body.t)
        way = (turn[0] > 0) - (turn[0] < 0)
        a.update(way)
        b.update(way)
        x, y = today_limit(a, *turn), b.limit(*turn)
        looser += abs(y[0]) > abs(x[0]) + 1e-12 or abs(y[1]) > abs(x[1]) + 1e-12
        stricter += abs(y[0]) < abs(x[0]) - 1e-12
        other += (a.trips, a.state) != (b.trips, b.state)
        body.t, n = round(body.t + 0.05, 3), n + 1
    k = out[fault]
    for name, v in (("runs", 1), ("frames", n), ("trips", a.trips), ("frames_looser", looser), ("frames_other_trip", other), ("frames_stricter", stricter)):
        k[name] += v


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--runs", type=int, default=400)
    a = p.parse_args()
    out = collections.defaultdict(collections.Counter)
    for i in range(a.runs):
        run(3461 + i, out)
    for f in FAULTS:
        print(json.dumps({"fault": f, **out[f]}))
