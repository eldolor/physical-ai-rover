# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/manual_frame_log_3331.py

PLAN-ros-alignment.md 3.331.B, run by hand: the frame log through the real
robot server (`robot.server.create_app()`, its wheel loop and `/health`) on
the fake board (`SIM_MOTOR_BOARD=fake`, sim/body_server.py and
sim/sensor_server.py as their own programs), driven over `POST /wheels`
every 50 ms as the scripted driver will.

    python tests/manual_frame_log_3331.py complete --minutes 10   # B3
    python tests/manual_frame_log_3331.py stall --minutes 2       # B4

`complete`: the log on; after close, `rx` rows with `frame: true` against
the body's `frames`, `tx` rows against the commands `_send()` was given, and
the seq gaps against `frame_log_dropped`.

`stall`: the same drive twice, once with no log and once with the log and a
500 ms stall injected into its writer every 5 s; `late_ticks` (and
`moving_ticks`, `max_dt_s`) from `/health`'s `wheel_loop` for each, and the
rows dropped. Timing numbers: hold the desktop lock exclusive
(`python tools/desktop_lock.py exclusive --why 3.331.B -- python ...`).
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from collections import Counter

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

from robot import frame_log as fl_mod                   # noqa: E402
from robot.hardware_robot import HardwareRobot          # noqa: E402

SPEED = 2.0             # rad/s at the wheel: ~0.08 m/s, pivots (never vetoed)
PATTERN = [(SPEED, -SPEED, 2.0), (0.0, 0.0, 0.5), (-SPEED, SPEED, 2.0), (0.0, 0.0, 0.5)]


def _body(app):
    r = app.state.safety.robot
    while not isinstance(r, HardwareRobot):
        r = r.inner
    return r


def _drive(client, seconds):
    """POST /wheels every 50 ms through the pattern, as a driver would."""
    end = time.monotonic() + seconds
    posts = refused = 0
    while time.monotonic() < end:
        for left, right, hold in PATTERN:
            until = min(end, time.monotonic() + hold)
            while time.monotonic() < until:
                r = client.post("/wheels", json={"left_rad_s": left, "right_rad_s": right},
                                headers={"x-driver": "brain"})
                posts += 1
                refused += not r.json().get("executed", True)
                time.sleep(0.05)
            if time.monotonic() >= end:
                break
    client.post("/stop", headers={"x-driver": "brain"})
    return posts, refused


def _run(minutes, log_dir=None, stall=False):
    """One robot server, driven for `minutes`; returns its numbers."""
    from fastapi.testclient import TestClient
    from tests.conftest import SimPrograms

    programs = SimPrograms()
    keys = {**programs.env(), "ROBOT_DRIVE": "direct", "WORLD_MODE": "none",
            "ROBOT_FRAME_LOG": log_dir or ""}
    saved = {k: os.environ.get(k) for k in keys}
    os.environ.update(keys)
    given = []
    real_send = HardwareRobot._send

    def counting(self, obj):
        given.append(obj)
        return real_send(self, obj)

    HardwareRobot._send = counting
    stalls = []
    real_write = fl_mod.FrameLog._write
    if stall:
        def slow(self, text):
            if not stalls or time.monotonic() - stalls[-1] >= 5.0:
                stalls.append(time.monotonic())
                time.sleep(0.5)
            real_write(self, text)
        fl_mod.FrameLog._write = slow
    try:
        # The module-level app, as uvicorn serves it: built on import from
        # the keys above. Each run is its own process (main()), because a
        # second app in one process would open the same board twice.
        from robot.server import app
        with TestClient(app) as client:
            body = _body(app)
            time.sleep(1.0)
            posts, refused = _drive(client, minutes * 60)
            time.sleep(0.5)
            health = client.get("/health").json()
        flog = body._frame_log
        out = {"minutes": minutes, "posts": posts, "refused": refused,
               "wheel_loop": health.get("wheel_loop"), "frames": body.frames,
               "commands_given": len(given), "stalls": len(stalls),
               "frame_log": None if flog is None else flog.status()}
        if flog is not None:
            with open(flog.path, encoding="utf-8") as f:
                rows = [json.loads(line) for line in f]
            seqs = [r["seq"] for r in rows if r["seq"] is not None]
            out.update({
                "files": len(os.listdir(os.path.dirname(flog.path))),
                "rows": len(rows), "dirs": dict(Counter(r["dir"] for r in rows)),
                "rx_frames": sum(1 for r in rows if r["dir"] == "rx" and r["frame"]),
                "tx_rows": sum(1 for r in rows if r["dir"] == "tx"),
                "seq_in_order": seqs == sorted(seqs),
                "seq_gaps": (seqs[-1] + 1 - seqs[0] - len(seqs)) if seqs else 0,
                "dropped": flog.dropped, "capped": flog.capped,
                "tx_match": [r["cmd"] for r in rows if r["dir"] == "tx"] == given,
                "file_mb": round(os.path.getsize(flog.path) / 2 ** 20, 2)})
        return out
    finally:
        HardwareRobot._send = real_send
        fl_mod.FrameLog._write = real_write
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        programs.close()


def _one(minutes, log_dir=None, stall=False):
    """One run in a fresh process; its result is the last line it prints."""
    cmd = [sys.executable, os.path.abspath(__file__), "_one", "--minutes", str(minutes)]
    if log_dir:
        cmd += ["--log", log_dir]
    if stall:
        cmd += ["--stall"]
    out = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["complete", "stall", "_one"])
    ap.add_argument("--minutes", type=float, default=None)
    ap.add_argument("--log", default=None)
    ap.add_argument("--stall", action="store_true")
    args = ap.parse_args()
    if args.what == "_one":
        print(json.dumps(_run(args.minutes, args.log, args.stall)))
        return
    tmp = tempfile.mkdtemp(prefix="frame-log-3331-")
    if args.what == "complete":
        res = {"complete": _one(args.minutes or 10.0, os.path.join(tmp, "complete"))}
    else:
        m = args.minutes or 2.0
        res = {"no_log": _one(m), "log_with_stalls": _one(m, os.path.join(tmp, "stall"), True)}
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
