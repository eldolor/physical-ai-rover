# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.459's bar 5: five recordings of what a live robot server asks of its tilt guard, 60 s or more each, for `replay.py`.

    python evaluations/tilt-alert-camera-step-3459/record.py

Looks, verbs, `/wheels`, IMU gaps of 0.2 to 0.6 s, dips that trip at the front and at the rear, a resume trip, clears; the
fifth in record mode, whose gate falls away now and then. A dip is planted in what the body answers (`PUT /__dip`), at
the seeds 3459 to 3463. The server's code is today's; what is kept is the calls and their inputs, not its answers.
"""
import concurrent.futures
import gzip
import json
import math
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import measure as m  # noqa: E402


def deg(cm):
    return math.degrees(math.asin(cm / 100 / 0.0855))


def one(seed):
    rng, gate = random.Random(seed), seed == 3463
    r = m.Rig(GUARD="new", RECORD="gate" if gate else "1")
    c = r.c2

    def dip(d):
        c.put("/__dip", json={"deg": d})

    def post(v, s):
        end = time.monotonic() + s
        while time.monotonic() < end:
            c.post("/wheels", json={"left_rad_s": v / r.s.r, "right_rad_s": v / r.s.r})
            time.sleep(0.08)

    def settle():
        end = time.monotonic() + 10
        while time.monotonic() < end and c.get("/health").json()["tilt"]["state"] == "backing":
            time.sleep(0.1)
        c.post("/safety/tilt/clear")
        time.sleep(0.2)

    def trip(way):                               # the leading end dips on the move: back off, hold, a person clears
        post(way * 0.1, 0.5)
        dip(-way * deg(2.6 if gate else 1.0))
        post(way * 0.1, 0.3)
        dip(0.0)
        settle()

    def resume():                                # a dip inside the braking allowance, then the move goes on
        post(0.3, 0.4)
        c.post("/wheels", json={"left_rad_s": 0, "right_rad_s": 0})
        dip(-deg(0.9))
        post(0.3, 0.2)
        dip(0.0)
        settle()
        post(-0.1, 0.8)
        c.post("/wheels", json={"left_rad_s": 0, "right_rad_s": 0})

    def small(way):                              # record mode: a would-be trip
        post(way * 0.1, 0.4)
        dip(-way * deg(1.0))
        post(way * 0.1, 0.3)
        dip(0.0)
        c.post("/wheels", json={"left_rad_s": 0, "right_rad_s": 0})

    def gap(after):
        r.imu("imu", at="look" if after else "now", after_s=m.LONG - 0.3 if after else 0, for_s=rng.choice((0.2, 0.35, 0.45, 0.6)))
        if after:
            r.look()
        else:
            time.sleep(0.25)
        r.straight(rng.choice(("verb", "wheels")))

    def flip():
        c.put("/__gate", json={"ok": False})
        post(0.05, 0.4)
        c.put("/__gate", json={"ok": True})
        time.sleep(1.2)

    acts = [lambda: trip(1), lambda: trip(-1), resume, lambda: gap(True), lambda: gap(True), lambda: gap(False), r.look, lambda: r.straight("verb"),
            lambda: r.straight("wheels"), lambda: c.post("/action", json={"action": "LEFT", "angle": 30})]
    if gate:
        acts += [flip, lambda: small(1), lambda: small(-1)]
    try:
        end, n = time.monotonic() + 62, 0
        while time.monotonic() < end or n < len(acts):
            todo = acts[:]
            rng.shuffle(todo)
            for act in todo:
                act()
                n += 1
                time.sleep(0.2)
                if time.monotonic() > end and n >= len(acts):
                    break
        got = c.get("/__calls").json()
    finally:
        r.s.close()
    got["calls"] = [x for x in got["calls"] if x["t"] <= got["calls"][-1]["t"]]
    (HERE / "calls").mkdir(exist_ok=True)
    with gzip.GzipFile(HERE / "calls" / f"{seed}.json.gz", "wb", mtime=0) as f:
        f.write(json.dumps(got).encode())
    return seed, len(got["calls"]), n


if __name__ == "__main__":
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        for x in pool.map(one, range(3459, 3464)):
            print(*x)
