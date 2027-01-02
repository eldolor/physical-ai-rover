# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.459's bars 5 and 6: the calls a live server made of its tilt guard, played into the guard before 3.459
(`tests/tilt_guard_reference.py`) and into `robot/tilt_guard.py`.

    python evaluations/tilt-alert-camera-step-3459/replay.py [--plays 200] [--threads 40] [--plant P]

A recording (`calls/*.json.gz`, made by `record.py`) holds each call of the guard with the clock, its arguments and
what the body answered in it, and the time of every good IMU frame. In a replay the body answers a recorded call with what it
answered then, and any other read by the clock: an attitude while the last good frame is at most `FEEDBACK_STALE_S` old,
else none. Nothing is popped from a queue, so a guard that asks once more gets the same answers.
"""
import argparse
import bisect
import collections
import copy
import gzip
import json
import logging
import random
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from robot import tilt_guard as new  # noqa: E402
from robot.hardware_robot import FEEDBACK_STALE_S  # noqa: E402
from tests import tilt_guard_reference as old  # noqa: E402

RECORDINGS = sorted((HERE / "calls").glob("*.json.gz"))
LEVEL = {"usable": True, "pitch_deg": 0.0, "roll_deg": 0.0, "pitch_rate_dps": 0.0, "roll_rate_dps": 0.0, "age_s": 0.0}
GONE = {"usable": False}


def load(path):
    with gzip.open(path, "rt") as f:
        return json.load(f)


class Body:
    def __init__(self, rec):
        self.frames, self.t, self.own, self.gate, self.asked = rec["frames"], rec["calls"][0]["t"], threading.local(), True, 0

    def clock(self):
        return self.t

    def get_attitude(self):
        row = getattr(self.own, "row", None)
        if row is not None and "att" in row:
            return dict(row["att"])
        self.asked += 1
        i = bisect.bisect_right(self.frames, self.t)
        return dict(LEVEL if i and self.t - self.frames[i - 1] <= FEEDBACK_STALE_S else GONE)

    def get_wheel_state(self):
        row = getattr(self.own, "row", None)
        return row["wheels"] if row is not None and "wheels" in row else {"usable": False}


def guard(mod, rec, cls=None):
    """(body, guard) of module `mod`, in record mode if the recording was."""
    b = Body(rec)
    gated = {"record": True, "record_gate": lambda: (b.gate, None if b.gate else "planted")} if "gate" in rec["calls"][0] else {}
    return b, (cls or mod.TiltGuard)(b, clock=b.clock, **gated)


def no_dead(d, names):
    """`d` without `names`, which 3.461 added and the frozen reference has not. No recording here has a dead IMU, so each must be None."""
    for name in names:
        assert d.get(name) is None, (name, d[name])
    return {k: v for k, v in d.items() if k not in names}


def fields(g):
    """All that the guard holds, but for the parts it was built from."""
    return {k: (str(v) if k == "_gate_seq" else copy.deepcopy(v)) for k, v in no_dead(vars(g), ("_dead",)).items() if k not in ("robot", "_lock", "_clock", "_record_gate")}


def call(b, g, row):
    b.t, b.gate, b.own.row = row["t"], row.get("gate", True), row
    try:
        return getattr(g, row["call"])(*row["args"])
    finally:
        b.own.row = None


def places(rec, rng):
    """{index of a call: the clock times of the `status()` calls before it}: a random share of the gaps, 1 to 3 in each."""
    share, calls, at = rng.random(), rec["calls"], collections.defaultdict(list)
    for i in range(1, len(calls)):
        if rng.random() < share:
            at[i] = sorted(rng.uniform(calls[i - 1]["t"], calls[i]["t"]) for _ in range(rng.randint(1, 3)))
    return at


def play(rec, rng, cls=None, every=40):
    """One play into both. Returns what it saw, or raises AssertionError at the first difference."""
    (bo, go), (bn, gn) = guard(old, rec), guard(new, rec, cls)
    at, saw = places(rec, rng), collections.Counter()
    for i, row in enumerate(rec["calls"]):
        for t in at.get(i, ()):
            bo.t = bn.t = t
            a, z = go.status(), no_dead(gn.status(), ("dead",))
            assert not (z["unusable"] and not a["unusable"]), (i, t, "a new alert")
            saw["status"] += 1
            saw["taken away"] += a.pop("unusable") and not z.pop("unusable", True)
            z.pop("unusable", None)
            assert a == z, (i, t, a, z)
        a, z = call(bo, go, row), call(bn, gn, row)
        assert a == z, (i, row, a, z)
        saw["calls"] += 1
        saw["tilt_unusable"] += row["call"] == "limit" and a[2] is not None and a[2].startswith("tilt_unusable")
        saw["backoff"] += row["call"] == "backoff_command" and a is not None
        saw["resume"] += row["call"] == "confirm" and a is not None
        if i % every == 0:
            assert fields(go) == fields(gn), (i, row)
    assert fields(go) == fields(gn), "the end"
    saw.update(trips=go.trips, clears=go.clears, would_trips=go.would_trips)
    saw["backed away"] = saw["backoff"] and go.trips
    return saw


def answers(rec, cls=None, beside=False):
    """Every answer of the new guard to the recorded calls, with its state and its last good read after each, and its fields at
    the end; `beside`: another thread calls `status()` as fast as it can meanwhile, and in each pause of 0.1 s or more (a
    camera step) the clock stands at three places until it has answered there. Then how often it asked the body, too."""
    b, g = guard(new, rec, cls)
    off, n, fault = threading.Event(), [0], []

    def ask():
        try:
            while not off.is_set():
                g.status()
                n[0] += 1
        except Exception as e:                   # one that died has asked nothing, and "equal" would pass
            fault.append(e)
    t = threading.Thread(target=ask, daemon=True)
    if beside:
        t.start()
    try:
        out, was = [], rec["calls"][0]["t"]
        for row in rec["calls"]:
            if row["t"] - was >= 0.1 and beside:
                for share in (0.3, 0.6, 0.99):
                    b.t, seen = was + share * (row["t"] - was), n[0]
                    while n[0] < seen + 2 and t.is_alive():
                        time.sleep(0)
            was = row["t"]
            out.append((call(b, g, row), g._last_usable_at, g.state))
    finally:
        off.set()
        if beside:
            t.join(10)
    assert not fault, fault
    return out, fields(g), n[0], b.asked


# ---- planted faults
class Writes(new.TiltGuard):
    """`status()` lets the lock go and writes when it was last usable."""

    def status(self):
        out = super().status()
        if not out["unusable"] and self._last_usable_at is not None:
            self._last_usable_at = self._clock()
        return out


class Keeps(new.TiltGuard):
    """The same, but only when it asked the body and had a good answer."""

    def status(self):
        out = super().status()
        if not out["unusable"] and self.unusable():
            self._last_usable_at = self._clock()
        return out


class Observes(new.TiltGuard):
    def status(self):
        self.observe()
        return super().status()


class Dead(new.TiltGuard):
    """3.461's new field and key, not None: `no_dead()` must see them."""

    def _update(self, direction):
        out = super()._update(direction)
        self._dead = "planted"
        return out


PLANTS = {"": None, "writes": Writes, "keeps": Keeps, "observes": Observes, "dead": Dead}


def main():
    logging.disable()                            # each trip writes a line
    p = argparse.ArgumentParser()
    p.add_argument("--plays", type=int, default=200)
    p.add_argument("--threads", type=int, default=40)
    p.add_argument("--plant", choices=list(PLANTS), default="")
    p.add_argument("--only", type=int)
    a = p.parse_args()
    t0, bad, total = time.monotonic(), 0, collections.Counter()
    for k, path in enumerate(RECORDINGS):
        if a.only is not None and k != a.only:
            continue
        rec, rng, red, saw = load(path), random.Random(3459 + k), [], collections.Counter()
        for _ in range(a.plays):
            try:
                one = play(rec, rng, PLANTS[a.plant])
                saw["plays"] += 1
                saw["status"] += one["status"]
                saw["taken away"] += one["taken away"]
            except AssertionError as e:
                red.append(str(e)[:160])
        alone, two, asks, body = answers(rec, PLANTS[a.plant])[:2], 0, 0, 0
        sys.setswitchinterval(1e-5)
        for _ in range(a.threads):
            got = answers(rec, PLANTS[a.plant], beside=True)
            two += got[:2] != alone
            asks += got[2]
            body += got[3]
        sys.setswitchinterval(0.005)
        base = play(rec, random.Random(0)) if not a.plant else {}
        what = {x: base[x] for x in ("calls", "trips", "resume", "backed away", "clears", "would_trips", "tilt_unusable")} if base else {}
        total.update(what)
        bad += len(red) + two + (body == 0)      # a thread that never asked the body has shown nothing
        print(f"{path.name}: {rec['calls'][-1]['t'] - rec['calls'][0]['t']:.0f} s, {what}; bar 5: {len(red)} of {a.plays} plays differ, {dict(saw)}"
              f"{' ' + red[0] if red else ''}; bar 6: {two} of {a.threads} differ, {asks} status() calls beside them, {body} asked the body", flush=True)
    print("in all", dict(total), "MET" if not bad else "MISSED", f"{time.monotonic() - t0:.0f} s")
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
