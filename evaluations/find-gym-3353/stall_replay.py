# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/find-gym-3353/stall_replay.py -- 3.353.H's H1
(`docs/plans/ros-alignment/3.353-find-gym-tuning.md`, section H, written
before this ran): B's 7 slow starts from the 12-08 gym, replayed through
the shipped `RosDriveRobot._run()` on the wall clock. No board, no Rover.

For each verb the server's log ended `stalled` at 0.000 with its commands
delivered and the board still (B's cause (c), found by B's own table), the
board's `T:1001` frames from the verb's start (its first twist: the `verb
target=` line's time less its duration) to the next verb's start are turned
into the encoders' heading, as `robot/hardware_robot.py` makes it from the
stock firmware: each wheel's measured speed (`L`/`R`, m/s) integrated
frame to frame and clamped into the centimetre its odometer allows
(`_anchor()`).
`_run()` reads that heading at the logged time matching its own elapsed
time, and holds the last value past the window. It is OPEN LOOP: the
board's frames are dev's run, whose commands stopped at the old stall, so
the replay can show whether the start window ends a verb before the board's
first motion, never that a verb would have completed. It runs twice: as shipped
(`VERB_START_STALL_S`), and with the start window set to `VERB_STALL_S`,
which is dev's rule (the window from the first twist).

Writes `results/stall_replay.json`: per block the end (`stalled` or not),
when, and whether the board's first motion was seen. No positions and no
raw frames are written (the logs stay off the repo).

    python evaluations/find-gym-3353/stall_replay.py FRAMES.jsonl GYM.log
"""

import bisect
import json
import os
import re
import sys
import threading
import time
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

from robot import hardware_robot, ros_drive  # noqa: E402
from robot.interface import VERB_STALL_S, VERB_START_STALL_S  # noqa: E402
from tests.rover_geometry import TRACK_WIDTH_M  # noqa: E402

T_RE = re.compile(r"(\d+\.\d+) ")


def load(frames_path, log_path):
    tx, dl, rx = [], {}, []
    with open(frames_path) as f:
        for line in f:
            d = json.loads(line)
            if d["dir"] == "tx" and d["cmd"].get("T") == 1:
                tx.append((d["wall"], d["id"], d["cmd"]["L"], d["cmd"]["R"], d["refused"]))
            elif d["dir"] == "dl" and d.get("kind") == "wheel":
                dl[d["id"]] = d.get("status")
            elif d["dir"] == "rx" and d.get("frame"):
                try:
                    fr = json.loads(d["raw"])
                except ValueError:
                    continue
                if fr.get("T") == 1001:
                    rx.append((d["wall"], float(fr["L"]), float(fr["R"]), fr["odl"], fr["odr"]))
    tx.sort()
    rx.sort()
    verbs, blocks, last_choice = [], [], None
    with open(log_path) as f:
        for ln in f:
            m = T_RE.match(ln)
            if not m:
                continue
            t = float(m.group(1))
            v = re.search(r"ros_drive .*verb target=(\S+) final=(\S+) in (\S+)s", ln)
            if v:
                verbs.append({"start": t - float(v.group(3)), "end": t,
                              "target": float(v.group(1)), "final": float(v.group(2))})
            if "vision policy chose" in ln:
                last_choice = t
            if " safety " in ln and "did not carry it out" in ln:
                blocks.append((last_choice, t))
    return tx, dl, rx, verbs, blocks


def slow_starts(tx, dl, rx, verbs, blocks):
    """B's cause (c), by B's table: no refused non-zero command and not every
    delivery failed; >= 3 non-zero commands delivered (200); the board's
    frames in the window at or under 0.02 m/s and odometers under 5 cm."""
    txw = [t[0] for t in tx]
    rxw = [r[0] for r in rx]
    out = []
    for a, b in blocks:
        nz = [t for t in tx[bisect.bisect_left(txw, a):bisect.bisect_right(txw, b + 0.2)]
              if abs(t[2]) > 1e-6 or abs(t[3]) > 1e-6]
        if not nz or any(t[4] for t in nz):
            continue
        deliv = [t for t in nz if dl.get(t[1]) == 200]
        if not deliv:
            continue
        fr = rx[bisect.bisect_left(rxw, a):bisect.bisect_right(rxw, b + 0.2)]
        still = (fr and all(abs(r[1]) <= 0.02 and abs(r[2]) <= 0.02 for r in fr)
                 and abs(fr[-1][3] - fr[0][3]) < 5 and abs(fr[-1][4] - fr[0][4]) < 5)
        if len(deliv) >= 3 and still:
            k = max((i for i, v in enumerate(verbs) if a <= v["end"] <= b + 0.5), default=None)
            if k is None:
                continue
            if any(v is verbs[k] for v, _ in out):
                continue          # the same block's second log line
            nxt = verbs[k + 1]["start"] if k + 1 < len(verbs) else verbs[k]["end"] + 2.0
            out.append((verbs[k], nxt))
    return out


def heading_track(rx, start, stop):
    """[(seconds since start, heading in rad, ccw positive)], as
    `HardwareRobot` makes it from the stock firmware: each wheel's measured
    speed integrated frame to frame, clamped into the centimetre its
    odometer allows (`_anchor()`), anchored at the first frame's bucket
    centre. `first_motion`: the first frame whose heading differs from the
    start's by more than `_run()`'s budge (tolerance / 4)."""
    rxw = [r[0] for r in rx]
    i = max(0, bisect.bisect_left(rxw, start) - 1)   # the frame in force at the start
    board, spd, prev_t = None, (0.0, 0.0), None
    track, first_motion, h0 = [], None, None
    budge = ros_drive.ANGULAR_TOLERANCE_RAD / 4
    for t, L, R, odl, odr in rx[i:]:
        if t > stop:
            break
        if board is None:
            board = [hardware_robot._bucket_centre(odl), hardware_robot._bucket_centre(odr)]
        else:
            for w, o in ((0, odl), (1, odr)):
                board[w] += spd[w] * (t - prev_t)
                lo, hi = hardware_robot._bucket(o)
                board[w] = min(max(board[w], lo), hi)
        prev_t, spd = t, (L, R)
        h = (board[1] - board[0]) / TRACK_WIDTH_M
        if h0 is None:
            h0 = h
        rel = max(0.0, t - start)
        track.append((rel, h - h0))
        if first_motion is None and abs(h - h0) > budge:
            first_motion = rel
    return track or [(0.0, 0.0)], first_motion


class _Stub:
    """Just what `_run()` uses of a `RosDriveRobot`."""
    _generation = 1
    _send_lock = threading.Lock()

    def _superseded(self, gen):
        return False

    def _send(self, linear, angular):
        pass


def replay(verb, track, start_window):
    times = [p[0] for p in track]
    t0 = time.monotonic()

    def progress():
        k = bisect.bisect_right(times, time.monotonic() - t0) - 1
        return track[max(0, k)][1]

    log = []
    with mock.patch.object(ros_drive, "VERB_START_STALL_S", start_window), \
            mock.patch.object(ros_drive.logger, "info",
                              side_effect=lambda msg, *a: log.append((time.monotonic() - t0, msg % a))):
        done, _ = ros_drive.RosDriveRobot._run(
            _Stub(), 1, verb["target"], ros_drive.TURN_RATE_RAD_S, ros_drive.MIN_ANGULAR_RAD_S,
            ros_drive.ANGULAR_TOLERANCE_RAD, progress, linear=False,
            gain=ros_drive.ANGULAR_GAIN_PER_S)
    stall = next(((t, m) for t, m in log if "stalled" in m), None)
    return {"stalled": stall is not None,
            "stalled_at_s": round(stall[0], 3) if stall else None,
            "done_rad": round(done, 4)}


def main(frames_path, log_path):
    tx, dl, rx, verbs, blocks = load(frames_path, log_path)
    found = slow_starts(tx, dl, rx, verbs, blocks)
    rows = []
    for verb, nxt in found:
        track, first = heading_track(rx, verb["start"], nxt)
        rows.append({
            "target_rad": verb["target"],
            "dev_verb_s": round(verb["end"] - verb["start"], 3),
            "window_to_next_verb_s": round(nxt - verb["start"], 3),
            "first_board_motion_s": None if first is None else round(first, 3),
            "shipped": replay(verb, track, VERB_START_STALL_S),
            "dev_rule": replay(verb, track, VERB_STALL_S),
        })
    summary = {
        "blocks": len(rows),
        "start_window_s": VERB_START_STALL_S,
        "stall_window_s": VERB_STALL_S,
        "shipped_stalled_by_0.7s": sum(1 for r in rows if r["shipped"]["stalled"]
                                       and r["shipped"]["stalled_at_s"] <= VERB_STALL_S + 0.1),
        "with_board_motion": sum(1 for r in rows if r["first_board_motion_s"] is not None),
        "dev_stalled_by_0.8s": sum(1 for r in rows if r["dev_rule"]["stalled"]
                                   and r["dev_rule"]["stalled_at_s"] <= 0.8),
    }
    out = {"summary": summary, "rows": rows}
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    with open(os.path.join(HERE, "results", "stall_replay.json"), "w") as f:
        json.dump(out, f, indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
