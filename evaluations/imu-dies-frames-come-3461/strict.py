# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.A: is the trial design ever looser than today's guard? One world, two robots, one with each guard. Uncounted.

    python evaluations/imu-dies-frames-come-3461/strict.py [--runs 1500] [--plant unfed|allow|blind]

Pure Python: the real `AttitudeEstimator`, and the real `TiltGuard` with and without the design. Each robot has its own estimator,
its own wheels, which do what its own guard let through (in the order of `robot/safety.py`: update, limit, confirm), and an IMU
that feels its own braking. Both are asked the same moves and get the same noise, the same fault and the same real dip at the
same time, also if the one has stopped by then: harder than the truth, where a robot that stopped never comes to the edge.
A run ends at today's first trip, or after 7 s. Looser is: the design on today's own robot (`Rider`: the same frames, wheels and speed) has not
tripped by the frame where today does (`late_same`). With two robots: today trips and the design has not by that frame (`late`), or the
design lets more through before (`more`). A late
one is followed for 1.5 s more: within 2 frames or never, what it let through at today's trip, and how far it went on. `felt` counts the trips on a dip that is there and that the IMU can feel at least in part;
the others are trips on a held rate.

`--plant` breaks the design, to see that this finds it: `unfed` (my first design: a dead IMU is not fed and not usable), `allow` (my
second: the braking allowance stays), `blind` (a dead IMU is not judged at all)."""
import argparse
import collections
import json
import logging
import math
import random

from alive import ImuAlive, design
from robot.attitude import G_M_S2, GYRO_LSB_PER_DPS, AttitudeEstimator, raw_from_body
from robot.interface import unusable_attitude
from robot.tilt_guard import BACKING, HOLDING, TiltGuard

logging.disable(logging.CRITICAL)
FAULTS = ("none", "zeros", "hold", "hold_rate", "accel0", "gyro", "accel", "ax")
FEELS = ("none", "accel0", "gyro", "accel", "ax")       # something of a real dip still comes through
R, DT, RAMP = 0.04, 0.05, 1.0


class Robot:
    def __init__(self, guard, plant=""):
        self.t, self.est, self.alive, self.plant = 0.0, AttitudeEstimator(), ImuAlive(), plant
        self.cmd, self.v, self.x, self.acc, self.held, self.raw = 0.0, 0.0, 0.0, 0.0, None, None
        self.turn, self.a = 0.0, 0.0
        self.guard = guard(self, clock=lambda: self.t)

    def get_attitude(self):
        if self.plant == "unfed" and self.alive.why:
            return {**unusable_attitude(), "dead": self.alive.why}
        return {**self.est.reading(self.t, 0.25), "dead": self.alive.why}

    def get_wheel_state(self):
        side = [{"velocity_rad_s": (self.cmd + k * self.turn * 0.086) / R, "position_rad": self.x / R + k * self.a} for k in (-1, 1)]
        return {"usable": True, "left": side[0], "right": side[1], "wheel_radius_m": R}

    def frame(self, t, new, pitch, rate, noise, spoil):
        """The world moves on to `t`, and the board sends a frame."""
        v = self.v + max(-RAMP * DT, min(RAMP * DT, self.cmd - self.v))
        self.acc, self.v = (v - self.v) / DT, v
        self.x, self.a, self.t = self.x + v * DT, self.a + self.turn * 0.086 * DT / R, t
        if new:
            p = math.radians(pitch)
            self.raw = raw_from_body((math.sin(p) + self.acc / G_M_S2 + noise[0], noise[1], math.cos(p) + noise[2]), (noise[3], noise[4] - rate, noise[5]))
        sent = self.raw
        if spoil:
            self.held = self.held or dict(self.raw)
            sent = spoil(self.raw, self.held)
        self.sent = sent
        self.alive.feed(sent, t)
        if not (self.plant == "unfed" and self.alive.why):
            self.est.update(sent, t, self.v)

    def ask(self, v, turn):
        """(v, turn) let through, as the wheel route vets them."""
        g, way = self.guard, (v > 0) - (v < 0)
        if v or turn:
            g.update(way)
            v, turn, _ = g.limit(v, turn)
            if v and g.confirm(v):
                v = turn = 0.0
        else:
            g.observe()
        self.cmd, self.turn = v, turn
        return v, turn


class Rider(Robot):
    """The design's guard on today's robot: the same frames, the same wheels, the same speed in the estimator."""

    def __init__(self, guard, plant, host):
        super().__init__(guard, plant)
        self.host = host

    def get_wheel_state(self):
        return self.host.get_wheel_state()

    def frame(self, *_):
        self.t, sent = self.host.t, self.host.sent
        self.alive.feed(sent, self.t)
        if not (self.plant == "unfed" and self.alive.why):
            self.est.update(sent, self.t, self.host.v)


def spoiler(fault, rate):
    return {"zeros": lambda raw, held: {k: 0 for k in raw}, "hold": lambda raw, held: held,
            "hold_rate": lambda raw, held: {**held, "gy": int(-rate * GYRO_LSB_PER_DPS)}, "accel0": lambda raw, held: {**raw, "ax": 0, "ay": 0, "az": 0},
            "gyro": lambda raw, held: {**raw, **{k: held[k] for k in ("gx", "gy", "gz")}},
            "accel": lambda raw, held: {**raw, **{k: held[k] for k in ("ax", "ay", "az")}}, "ax": lambda raw, held: {**raw, "ax": held["ax"]}}.get(fault)


def run(seed, out, new_guard, plant, late_rows):
    rng = random.Random(seed)
    fault, rate = rng.choice(FAULTS), rng.uniform(-25, 25)
    speed, turn = rng.choice(((1, 0.0), (1, 0.0), (0, 0.5), (1, 0.5), (-1, 0.0))), rng.choice((0.05, 0.1, 0.2, 0.3, 0.5))
    v, w = speed[0] * turn, speed[1]
    start, length = rng.uniform(1.5, 2.5), rng.choice((0.3, 1.0, 9.0))
    dip_at, dip, over, back = start + rng.uniform(-0.3, 2.5), rng.choice((0, -5, -6, -8, 6)), rng.uniform(0.1, 1.0), rng.choice((99, 0.7))
    pause = rng.choice((None, None, rng.uniform(1, 4)))
    old, new = Robot(TiltGuard), Robot(new_guard, plant)
    rider, same = Rider(new_guard, plant, old), 0
    last, spoil, n, more, tripped = 0.0, spoiler(fault, rate), 0, 0, None
    noise, p, pr, after, gone = None, 0.0, 0.0, None, 0.0
    while n * DT < 7 or tripped:
        t = round(n * DT, 3)
        if n % 2 == 0:
            since = t - dip_at
            p = dip * (min(1.0, max(0.0, since / over)) if since < back else max(0.0, 1 - (since - back) / 0.2))
            pr, last = (p - last) / (2 * DT), p
            noise = [rng.gauss(0, s) for s in (.01, .01, .01, .3, .3, .3)]
        bad = spoil if start <= t < start + length else None
        asked = (0.0, 0.0) if t < 0.5 or pause and pause <= t < pause + 0.5 else (v, w)
        for r in (old, new, rider):
            r.frame(t, n % 2 == 0, p, pr, noise, bad)
        rides = rider.ask(*asked)               # first: it reads today's wheels as today's guard finds them, before this command
        got = [old.ask(*asked), new.ask(*asked)]
        a, b, c = (r.guard.state in (BACKING, HOLDING) for r in (old, new, rider))
        if a and not tripped:
            same = not c
        out[fault]["stricter"] += not tripped and not a and abs(rides[0]) < abs(got[0][0])
        if tripped:                                     # today tripped and the design had not: followed for 1.5 s more
            gone = max(gone, abs(new.x - x_then))
            if b:
                after = t - t_then
            if b or t > t_then + 1.5:
                break
            n += 1
            continue
        if a or b:
            tripped, t_then, x_then, p_then, went = (a, b), t, new.x, p, got[1]
            dead_then = new.alive.why
            if b:
                break
            n += 1
            continue
        more += abs(got[1][0]) > abs(got[0][0]) + 1e-12 or abs(got[1][1]) > abs(got[0][1]) + 1e-12
        n += 1
    k = out[fault]
    k["runs"] += 1
    k["frames"] += n
    k["more"] += more
    if tripped:
        felt = fault in FEELS and abs(p_then) > 3
        k["today_trips"] += tripped[0]
        k["today_trips_felt"] += tripped[0] and felt
        k["after_death"] += tripped[0] and bool(dead_then)
        k["design_first"] += tripped[1] and not tripped[0]
        late = tripped[0] and not tripped[1]
        k["late"] += late
        k["late_same"] += same
        k["late_felt"] += late and felt
        k["late_2_frames"] += late and after is not None and after <= 0.101
        k["late_never"] += late and after is None
        k["late_driving"] += late and bool(went[0])       # a straight move let through at today's trip
        k["late_turning"] += late and not went[0] and bool(went[1])
        k["late_gone_cm"] = max(k["late_gone_cm"], round(100 * gone, 1) if late else 0)
        if late:
            late_rows.append({"seed": seed, "fault": fault, "at": t_then, "after_s": after and round(after, 2), "gone_cm": round(100 * gone, 1), "start": round(start, 2), "ends": round(start + length, 2), "pitch": round(p_then, 1), "v": v, "w": w, "let": went, "dead": dead_then})


def flat(runs, guards):
    """A flat floor, a death at speed, no dip: does the stop that the refusal makes look like one? `stopped` is today's guard with the
    person letting go at the moment when the design refuses."""
    for fault in ("zeros", "hold", "accel0", "gyro", "accel"):
        for v in (0.1, 0.3, 0.5):
            row = {"flat": fault, "v": v, "runs": runs, **{f"{k}_trips": 0 for k in (*guards, "stopped")}}
            for i in range(runs):
                refused = None
                for name, guard in (*guards.items(), ("stopped", TiltGuard)):
                    rng, one, spoil = random.Random(i), Robot(guard), spoiler(fault, 0.0)
                    for n in range(120):
                        t = round(n * DT, 3)
                        noise = [rng.gauss(0, s) for s in (.01, .01, .01, .3, .3, .3)] if n % 2 == 0 else None
                        one.frame(t, n % 2 == 0, 0.0, 0.0, noise, spoil if t >= 1.5 + 0.05 * (i % 2) else None)
                        go = v if t >= 0.5 and not (name == "stopped" and refused is not None and t >= refused) else 0.0
                        one.ask(go, 0.0)
                        if name != "today" and refused is None and one.alive.why:
                            refused = t
                        if one.guard.state in (BACKING, HOLDING):
                            row[f"{name}_trips"] += 1
                            break
            print(json.dumps(row))


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--runs", type=int, default=1500)
    a.add_argument("--plant", default="", choices=("", "unfed", "allow", "blind"))
    a.add_argument("--flat", type=int, default=0)
    a = a.parse_args()
    if a.flat:
        flat(a.flat, {"today": TiltGuard, "kept": design(TiltGuard, kept=True), "none": design(TiltGuard)})
        raise SystemExit
    guard = design(TiltGuard)
    if a.plant == "allow":
        guard._allowances = TiltGuard._allowances
    if a.plant == "blind":
        guard._update = lambda self, way: self.state if self.robot.alive.why else TiltGuard._update(self, way)
    out, late = collections.defaultdict(collections.Counter), []
    for i in range(a.runs):
        run(3461 + i, out, guard, a.plant, late)
    names = ("runs", "frames", "today_trips", "today_trips_felt", "after_death", "late_same", "late", "late_felt", "late_2_frames", "late_never", "late_driving", "late_turning", "late_gone_cm", "more", "design_first", "stricter")
    for f in (*FAULTS, "all"):
        print(json.dumps({"fault": f, "plant": a.plant, **{k: (max if k == "late_gone_cm" else sum)(c[k] for c in (out.values() if f == "all" else [out[f]])) for k in names}}))
    for r in late:
        print(json.dumps({"late": r}))
