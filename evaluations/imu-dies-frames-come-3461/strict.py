# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461, bars 5 and 5b: is the built guard ever looser than the one before it? One world, two robots, one with each guard.

    python evaluations/imu-dies-frames-come-3461/strict.py [--runs 5000] [--plant unfed|allow|blind|lets|swaps] [--judge] [--ends 6000]

Pure Python: the real `AttitudeEstimator` and `ImuAlive`; today's guard is `tests/tilt_guard_reference.py` (frozen), the design's is
`robot/tilt_guard.py` as built. (3.461.A's trial wrapped one guard in `alive.py`; that version is at `3c5d25fb6`.) Each robot has its own estimator,
its own wheels, which do what its own guard let through (in the order of `robot/safety.py`: update, limit, confirm; half of the straight runs as verbs, through `tilt_refusal()`), and an IMU
that feels its own braking. Both are asked the same moves and get the same noise, the same fault and the same real dip at the
same time, also if the one has stopped by then: harder than the truth, where a robot that stopped never comes to the edge.
A run ends at today's first trip, or after 7 s. Looser is: the design on today's own robot (`Rider`: the same frames, wheels and speed) has not
tripped by the frame where today does (`late_same`). With two robots: today trips and the design has not by that frame (`late`), or the
design lets more through before (`more`). A late
one is followed for 1.5 s more: within 2 frames or never, what it let through at today's trip, and how far it went on. `felt` counts the trips on a dip that is there and that the IMU can feel at least in part;
the others are trips on a held rate.

One run in six drives and then turns in place, over a dip that is a roll too: `other_end` counts the trips where the built guard on
today's robot names another end than today's, and `other_end_unexpected` those that are not the known case, told by its cause at the moment
when the built guard trips: the IMU is dead, it is a turn in place, and the end is the one that the robot drove toward before the turn, which
today's guard still gives a braking allowance. `other_end_reverse`: those that braked from driving in reverse.

`--plant` breaks the design, to see that this finds it: `unfed` (my first design: a dead IMU is not fed and not usable), `allow` (my
second: the braking allowance stays), `blind` (a dead IMU is not judged at all)."""
import argparse
import collections
import json
import logging
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from robot.attitude import G_M_S2, GYRO_LSB_PER_DPS, AttitudeEstimator, ImuAlive, raw_from_body  # noqa: E402
from robot.interface import unusable_attitude  # noqa: E402
from robot.safety import VERB_RESUME_M_S, SafetyController  # noqa: E402
from robot.tilt_guard import BACKING, HOLDING, TiltGuard  # noqa: E402
from tests import tilt_guard_reference as today  # noqa: E402

logging.disable(logging.CRITICAL)
FAULTS = ("none", "zeros", "hold", "hold_rate", "accel0", "gyro", "accel", "ax")
FEELS = ("none", "accel0", "gyro", "accel", "ax")       # something of a real dip still comes through
R, DT, RAMP = 0.04, 0.05, 1.0
THEN_TURN = 1 / 6            # the share of runs that drive and then turn in place


def refusal_before(guard, way):
    """`SafetyController.tilt_refusal()` for a straight verb as it was before 3.461 (`dev` at `875f01a63`)."""
    guard.update(way)
    why = guard.refuses_verb() or guard.confirm(way * VERB_RESUME_M_S)
    return why or ("tilt_unusable: the IMU stopped reporting" if guard.unusable() else None)


class Verbs:
    """Enough of a controller for the real `tilt_refusal()`."""

    def __init__(self, guard):
        self.tilt = guard

    def refusal(self, way):
        return SafetyController.tilt_refusal(self, "FORWARD" if way > 0 else "REVERSE")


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

    def frame(self, t, new, pitch, rate, noise, spoil, roll=0.0):
        """The world moves on to `t`, and the board sends a frame."""
        v = self.v + max(-RAMP * DT, min(RAMP * DT, self.cmd - self.v))
        self.acc, self.v = (v - self.v) / DT, v
        self.x, self.a, self.t = self.x + v * DT, self.a + self.turn * 0.086 * DT / R, t
        if new:
            p, s = math.radians(pitch), math.radians(roll)
            self.raw = raw_from_body((math.sin(p) + self.acc / G_M_S2 + noise[0], math.sin(s) * math.cos(p) + noise[1], math.cos(p) * math.cos(s) + noise[2]),
                                     (noise[3], noise[4] - rate, noise[5]))
        sent = self.raw
        if spoil:
            self.held = self.held or dict(self.raw)
            sent = spoil(self.raw, self.held)
        self.sent = sent
        self.alive.feed(sent, t)
        if not (self.plant == "unfed" and self.alive.why):
            self.est.update(sent, t, self.v)

    def ask(self, v, turn, verb=False):
        """(v, turn) let through, as the wheel route vets them, or a verb's own check in each period."""
        g, way = self.guard, (v > 0) - (v < 0)
        if v and verb:
            if refusal_before(g, way) if isinstance(g, today.TiltGuard) else Verbs(g).refusal(way):
                v = turn = 0.0
        elif v or turn:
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


def run(seed, out, new_guard, plant, late_rows, ends):
    rng = random.Random(seed)
    fault, rate = rng.choice(FAULTS), rng.uniform(-25, 25)
    speed, turn = rng.choice(((1, 0.0), (1, 0.0), (0, 0.5), (1, 0.5), (-1, 0.0))), rng.choice((0.05, 0.1, 0.2, 0.3, 0.5))
    v, w = speed[0] * turn, speed[1]
    start, length = rng.uniform(1.5, 2.5), rng.choice((0.3, 1.0, 9.0))
    dip_at, dip, over, back = start + rng.uniform(-0.3, 2.5), rng.choice((0, -5, -6, -8, 6)), rng.uniform(0.1, 1.0), rng.choice((99, 0.7))
    pause = rng.choice((None, None, rng.uniform(1, 4)))
    extra = random.Random(f"{seed} extra")      # its own, so that the runs above are 3.461.A's
    verb, turns_at, roll = bool(v) and not w and extra.random() < 0.5, None, 0.0
    if extra.random() < THEN_TURN:
        v, w, verb, pause = extra.choice((-1, 1)) * turn, 0.0, False, None
        turns_at, roll, dip, over = dip_at - extra.uniform(-0.1, 0.4), extra.choice((-9, -7, 7, 9)), extra.choice((0, 0, -2, 2)), extra.uniform(0.1, 0.5)
        fault, start, length = extra.choice(("none", "accel0", "accel", "gyro")), max(1.0, turns_at - extra.uniform(0.3, 1.5)), 9.0
    old, new = Robot(today.TiltGuard), Robot(new_guard, plant)
    rider, same = Rider(new_guard, plant, old), 0
    last, spoil, n, more, tripped, turned, other, first, then = 0.0, spoiler(fault, rate), 0, 0, None, False, None, False, None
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
        if turns_at and t >= turns_at:
            asked = (0.0, 0.5)
        tipped = roll * min(1.0, max(0.0, (t - dip_at) / over)) if t < dip_at + back else 0.0
        for r in (old, new, rider):
            r.frame(t, n % 2 == 0, p, pr, noise, bad, tipped)
        was_dead = rider.alive.why
        rides = rider.ask(*asked, verb)               # first: it reads today's wheels as today's guard finds them, before this command
        got = [old.ask(*asked, verb), new.ask(*asked, verb)]
        a, b, c = (r.guard.state in (BACKING, HOLDING) for r in (old, new, rider))
        if c and not then:                          # the moment when the built one trips: no later than today's, or `same` counts it
            then = {"dead": rider.alive.why, "turn": not asked[0] and bool(asked[1]), "front_allow_cm": round(100 * old.guard.front_allow, 2), "rear_allow_cm": round(100 * old.guard.rear_allow, 2), "t": t}
        if a and not tripped:
            same, g = not c, old.guard
            turned = not asked[0] and bool(asked[1])
            if c and g.last_trip["end"] != rider.guard.last_trip["end"]:
                end = rider.guard.last_trip["end"]
                known = then["dead"] and then["turn"] and then[f"{end}_allow_cm"] > 0 and end == ("front" if v > 0 else "rear" if v < 0 else None)
                other = f"braked from {'forward' if v > 0 else 'reverse'}" if known else "unexpected"
                ends.append({"seed": seed, "fault": fault, "dead": rider.alive.why, "today": g.last_trip["end"], "built": rider.guard.last_trip["end"], "turn": turned, "at_built_trip": {**then, "sooner_s": round(t - then["t"], 2)},
                             "front_allow_cm": round(100 * g.front_allow, 2), "rear_allow_cm": round(100 * g.rear_allow, 2), "drove": (v > 0) - (v < 0), "case": other})
        if not tripped:
            out[fault]["same_more"] += any(abs(x) > abs(y) + 1e-12 for x, y in zip(rides, got[0]))
            out[fault]["same_driving_dead"] += bool(rides[0]) and bool(was_dead)
        out[fault]["stricter"] += not tripped and not a and abs(rides[0]) < abs(got[0][0])
        if tripped:                                     # today tripped and the design had not: followed for 1.5 s more
            gone = max(gone, abs(new.x - x_then))
            drove_dead = drove_dead or bool(got[1][0]) and bool(new.alive.why)
            if b:
                after = t - t_then
            if b or t > t_then + 1.5:
                break
            n += 1
            continue
        first = first or b and not a                # the built one has tripped already; today's goes on to its own
        if a:
            tripped, t_then, x_then, p_then, went = (a, b), t, new.x, p, got[1]
            dead_then = new.alive.why
            drove_dead = bool(went[0]) and bool(dead_then)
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
    k["design_first"] += first
    if tripped:
        felt = fault in FEELS and abs(p_then) > 3
        k["today_trips"] += tripped[0]
        k["today_trips_felt"] += tripped[0] and felt
        k["on_turn"] += tripped[0] and turned
        k["other_end"] += bool(other)
        k["other_end_reverse"] += other == "braked from reverse"
        k["other_end_unexpected"] += other == "unexpected"
        k["after_death"] += tripped[0] and bool(dead_then)
        late = tripped[0] and not tripped[1]
        k["late"] += late
        k["late_same"] += same
        k["late_felt"] += late and felt
        k["late_2_frames"] += late and after is not None and after <= 0.101
        k["late_never"] += late and after is None
        k["late_driving"] += late and bool(went[0])       # a straight move let through at today's trip
        k["late_driving_dead"] += late and drove_dead         # the same while dead, then or while it is followed
        k["late_turning"] += late and not went[0] and bool(went[1])
        k["late_gone_cm"] = max(k["late_gone_cm"], round(100 * gone, 1) if late else 0)
        if late:
            late_rows.append({"seed": seed, "fault": fault, "at": t_then, "after_s": after and round(after, 2), "gone_cm": round(100 * gone, 1), "start": round(start, 2), "ends": round(start + length, 2), "pitch": round(p_then, 1), "v": v, "w": w, "let": went, "dead": dead_then})


class Allow(TiltGuard):
    """Planted: the braking allowance stays while the IMU is dead (3.461.A's second design)."""

    def _allowances(self, now, wheels):
        self._hid, self._dead = self._dead, None
        return super()._allowances(now, wheels)

    def _update(self, way):
        self._hid = None
        out = super()._update(way)
        self._dead = self._hid
        return out


class Blind(TiltGuard):
    """Planted: a dead IMU is not judged at all, but straight moves are refused."""

    def _update(self, way):
        if self.robot.alive.why:
            self._dead = self.robot.alive.why
            return self.state
        return super()._update(way)


class Lets(Blind):
    """Planted: a dead IMU refuses nothing, and is not judged: what `late_driving_dead` must see."""

    def straight_refusal(self):
        return None


class Swaps(TiltGuard):
    """Planted: a trip names the wrong end: what `other_end_unexpected` must see."""

    def _update(self, way):
        was, out = self.trips, super()._update(way)
        if self.trips > was:
            self.last_trip["end"] = {"front": "rear", "rear": "front"}[self.last_trip["end"]]
        return out


GUARDS = {"": TiltGuard, "unfed": TiltGuard, "allow": Allow, "blind": Blind, "lets": Lets, "swaps": Swaps}


def totals(runs, plant="", seed=3461):
    """({fault: counts}, the late rows, the rows with another end)."""
    out, late, ends = collections.defaultdict(collections.Counter), [], []
    for i in range(runs):
        run(seed + i, out, GUARDS[plant], plant, late, ends)
    return out, late, ends


def whole(out):
    """The counts over all faults."""
    total = collections.Counter()
    for c in out.values():
        total.update(c)
    return total


def judge(runs):
    """Bars 5 and 5b, as the section has them."""
    def much_later(c):
        return (c["late"] - c["late_2_frames"]) / c["today_trips"]
    c, planted = whole(totals(runs)[0]), {p: whole(totals(runs, p)[0]) for p in ("unfed", "blind", "allow", "lets", "swaps")}
    five = {"late on the same robot (0)": c["late_same"], "today's trips (2000)": c["today_trips"], "after a death (500)": c["after_death"],
            "on a turn (200)": c["on_turn"], "frames stricter (50000)": c["stricter"], **{f"planted {p} found ({n})": planted[p]["late_same"] for p, n in (("unfed", 200), ("blind", 200), ("allow", 1))}}
    met = (runs >= 5000 and c["late_same"] == 0 and c["today_trips"] >= 2000 and c["after_death"] >= 500 and c["on_turn"] >= 200 and c["stricter"] >= 50000
           and planted["unfed"]["late_same"] >= 200 and planted["blind"]["late_same"] >= 200 and planted["allow"]["late_same"] >= 1)
    print(json.dumps({"bar": "5", "runs": runs, **five, "no bar: let through more on the same robot, frames": c["same_more"], "met": met}))
    ends = not c["other_end_unexpected"] and planted["swaps"]["other_end_unexpected"] > 0
    print(json.dumps({"another end, no bar": c["other_end"], "braked from reverse": c["other_end_reverse"], "unexpected (one stops the work)": c["other_end_unexpected"], "planted swaps: unexpected": planted["swaps"]["other_end_unexpected"], "as known": ends}))
    both, met = met and ends, runs >= 5000 and planted["lets"]["late_driving_dead"] > 0 and much_later(c) <= 0.04 and c["late_driving_dead"] == 0 and much_later(planted["unfed"]) > 0.15 and much_later(planted["blind"]) > 0.15
    print(json.dumps({"bar": "5b", "runs": runs, "later by more than 2 frames or never (4%)": round(100 * much_later(c), 2), "with a straight move let through while dead (0)": c["late_driving_dead"],
                      **{f"planted {p} (15%)": round(100 * much_later(planted[p]), 1) for p in ("unfed", "blind")}, "planted lets: driving while dead (1)": planted["lets"]["late_driving_dead"],
                      "no bar: frames with a straight move let through while dead, and planted lets": [c["same_driving_dead"], planted["lets"]["same_driving_dead"]], "met": met}))
    return both and met


def flat(runs, guards):
    """A flat floor, a death at speed, no dip: does the stop that the refusal makes look like one? `stopped` is today's guard with the
    person letting go at the moment when the design refuses."""
    for fault in ("zeros", "hold", "accel0", "gyro", "accel"):
        for v in (0.1, 0.3, 0.5):
            row = {"flat": fault, "v": v, "runs": runs, **{f"{k}_trips": 0 for k in (*guards, "stopped")}}
            for i in range(runs):
                refused = None
                for name, guard in (*guards.items(), ("stopped", today.TiltGuard)):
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
    a.add_argument("--runs", type=int, default=None, help="1500, and 5000 with --judge")
    a.add_argument("--plant", default="", choices=tuple(GUARDS))
    a.add_argument("--flat", type=int, default=0)
    a.add_argument("--judge", action="store_true")
    a.add_argument("--ends", type=int, default=0)
    a = a.parse_args()
    a.runs = a.runs or (5000 if a.judge else 1500)
    if a.flat:
        flat(a.flat, {"today": today.TiltGuard, "kept": Allow, "none": TiltGuard})
        raise SystemExit
    if a.ends:                                   # only runs that drive and then turn in place, where the other end is rare but possible
        THEN_TURN = 1.0
        out, _, ends = totals(a.ends, seed=1_000_000)
        for row in ends:
            print(json.dumps({"other_end": row}))
        c = whole(out)
        print(json.dumps({"runs": a.ends, **{k: c[k] for k in ("today_trips", "after_death", "late_same", "same_more", "same_driving_dead", "other_end", "other_end_reverse", "other_end_unexpected")}}))
        raise SystemExit
    if a.judge:
        raise SystemExit(0 if judge(a.runs) else 1)
    out, late, ends = totals(a.runs, a.plant)
    names = ("runs", "frames", "today_trips", "today_trips_felt", "after_death", "on_turn", "other_end", "other_end_reverse", "other_end_unexpected", "same_more", "same_driving_dead", "late_same", "late", "late_felt", "late_2_frames", "late_never", "late_driving", "late_driving_dead", "late_turning", "late_gone_cm", "more", "design_first", "stricter")
    for f in (*FAULTS, "all"):
        print(json.dumps({"fault": f, "plant": a.plant, **{k: (max if k == "late_gone_cm" else sum)(c[k] for c in (out.values() if f == "all" else [out[f]])) for k in names}}))
    for r in ends:
        print(json.dumps({"other_end": r}))
    for r in late:
        print(json.dumps({"late": r}))
