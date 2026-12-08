# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tilt-trip-3353D/gym_replay.py -- 3.353.D's T2
(`docs/plans/ros-alignment/3.353-find-gym-tuning.md`, section D, written
before this ran): the 12-08 gym's motor-board frames replayed offline
through `robot/attitude.py` and the tilt guard's dips. No board, no Rover.

Each `T:1001` frame's raw IMU goes to the estimator with the wheels' mean
speed (`L`/`R`, as `robot/hardware_robot.py` feeds it); a `TiltGuard` on the
Rover's nominal body, with a trip it cannot reach, reads the attitude on
every frame with the direction the wheels give (standing: `observe()`;
wheels opposite: a turn, both ends; else the sign of the mean). Its
`front_drop` / `rear_drop` are the dips the board's guard computed.

Writes `replay.json` here: per trip in the log, the tripping end's peak dip
within +/-2 s; the whole log's largest dip per end; separate excursions over
each threshold (one excursion ends when the dip falls under half of it),
of either end at any time, and of the end the trip test reads while
moving (`judged_excursions`: what a guard at that trip would have tripped
on, the back-offs' rebounds included).
No positions and no raw frames are written (the logs stay off the repo).

    python evaluations/tilt-trip-3353D/gym_replay.py FRAMES.jsonl GYM.log
"""

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "evaluations", "tilt-edges-3315"))

from robot import attitude  # noqa: E402
from robot.tilt_guard import TiltGuard  # noqa: E402
from replay import Stand  # noqa: E402  (3.315's stand-in body: the Rover's description)

WINDOW_S = 2.0
THRESHOLDS_CM = (0.6, 1.0, 1.5, 1.6, 1.8, 2.0)
MOVING_M_S = 0.005
TRIP = re.compile(r"tilt trip (\{.*\})")


def trips_of(log_path: str) -> list:
    out = []
    with open(log_path) as fh:
        for line in fh:
            m = TRIP.search(line)
            if m:
                d = json.loads(m.group(1))
                out.append({"at": d["at"], "end": d["end"], "logged_drop_cm": d["drop_cm"]})
    return out


def direction_of(left: float, right: float):
    if abs(left) < MOVING_M_S and abs(right) < MOVING_M_S:
        return None
    if left * right < 0:
        return 0
    return 1 if left + right > 0 else -1


def series(frames_path: str) -> list:
    est = attitude.AttitudeEstimator()
    s = Stand()
    g = TiltGuard(s, trip_drop_m=10.0, clock=s.clock)   # never trips: the dips are read
    out = []
    with open(frames_path) as fh:
        for line in fh:
            if '"dir":"rx"' not in line:
                continue
            row = json.loads(line)
            try:
                f = json.loads(row["raw"])
            except (ValueError, KeyError):
                continue
            if f.get("T") != 1001 or "ax" not in f:
                continue
            t = row["mono"]
            left, right = float(f.get("L", 0.0)), float(f.get("R", 0.0))
            est.update(f, t, (left + right) / 2.0)
            s.t, s.v = t, (left + right) / 2.0
            s.att = est.reading(t, 0.5)
            d = direction_of(left, right)
            g.update(d)
            # The dip the trip test reads for this direction (0 standing).
            judged = (0.0 if d is None else g.front_drop if d > 0 else g.rear_drop if d < 0
                      else max(g.front_drop, g.rear_drop))
            out.append((t, g.front_drop, g.rear_drop, judged))
    return out


def excursions(ser: list, thr_cm: float, judged: bool = False) -> int:
    n, over = 0, False
    for _, f, r, j in ser:
        d = 100 * (j if judged else max(f, r))
        if not over and d >= thr_cm:
            n, over = n + 1, True
        elif over and d < thr_cm / 2:
            over = False
    return n


def main(frames_path: str, log_path: str):
    ser = series(frames_path)
    events = []
    for tr in trips_of(log_path):
        k = 1 if tr["end"] == "front" else 2
        win = [x for x in ser if abs(x[0] - tr["at"]) <= WINDOW_S]
        peak = max((x[k] for x in win), default=None)
        events.append(dict(tr, frames_in_window=len(win),
                           replay_peak_cm=None if peak is None else round(100 * peak, 2),
                           replay_at_trip_cm=round(100 * min(ser, key=lambda x: abs(x[0] - tr["at"]))[k], 2)))
    res = {"frames": len(ser), "span_s": round(ser[-1][0] - ser[0][0], 1) if ser else 0,
           "events": events,
           "max_front_cm": round(100 * max(x[1] for x in ser), 2),
           "max_rear_cm": round(100 * max(x[2] for x in ser), 2),
           "excursions": {str(t): excursions(ser, t) for t in THRESHOLDS_CM},
           # Only the end the trip test reads, moving (standing reads never trip).
           "judged_excursions": {str(t): excursions(ser, t, True) for t in THRESHOLDS_CM}}
    with open(os.path.join(HERE, "replay.json"), "w") as fh:
        json.dump(res, fh, indent=1)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
