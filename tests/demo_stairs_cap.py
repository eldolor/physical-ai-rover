# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
python -m tests.demo_stairs_cap [house] [limit_s]

PLAN 3.250.B (C9): one live explore mission through the brain's HTTP API on
the full ROS stack, `stairs_watch: on`, a stairs detection injected into the
simulator's camera frames (`sim/inject_detections.py`, the robot server's
entry point here). Reads the brain's status (`stairs` counts: cap_accepted,
holds) and, all through the mission, the robot server's `GET /world/speed_limit`
and ground-truth pose, so the cap's slow window and the speed inside it are
on record. One JSON line at the end. Starts its own stack (`demo_explore.stack`,
which takes the desktop's exclusive lock).
"""

import json
import math
import os
import subprocess
import sys
import time

import httpx

from tests import demo_explore as de

FLIGHT = "sim.inject_detections:app"


def _stack(house):
    """`demo_explore.stack` with the robot server swapped for the injecting
    entry point (the one process that serves the camera frames)."""
    real = subprocess.Popen

    def popen(cmd, *a, **kw):
        if isinstance(cmd, list) and "robot.server:app" in cmd:
            cmd = [FLIGHT if c == "robot.server:app" else c for c in cmd]
        return real(cmd, *a, **kw)

    subprocess.Popen = popen
    try:
        return de.stack(house, drive=os.environ.get("ROBOT_DRIVE_C9", "ros"))
    finally:
        subprocess.Popen = real


def _speeds(samples, lo, hi):
    """Mean and peak ground-truth speed (m/s) over spans of >= 0.5 s, for the
    samples (t, x, y) whose time is within [lo, hi]."""
    pts = [s for s in samples if lo <= s[0] <= hi]
    out, i = [], 0
    for j in range(1, len(pts)):
        if pts[j][0] - pts[i][0] >= 0.5:
            out.append(math.hypot(pts[j][1] - pts[i][1], pts[j][2] - pts[i][2])
                       / (pts[j][0] - pts[i][0]))
            i = j
    return {"n": len(out), "peak": round(max(out), 3) if out else None,
            "mean": round(sum(out) / len(out), 3) if out else None}


def main():
    house = sys.argv[1] if len(sys.argv) > 1 else "scaled_house"
    limit = float(sys.argv[2]) if len(sys.argv) > 2 else 300
    os.environ["STAIRS_WATCH"] = "on"
    robot = _stack(house)
    try:
        brain = httpx.Client(base_url=f"http://127.0.0.1:{de.BRAIN}", timeout=60)
        r = brain.post("/mission/start", json={"target_object": "red backpack", "policy": "explore",
                                               "max_steps": 400,
                                               "mission_time_limit_s": int(limit)})
        if r.status_code != 200:
            print(json.dumps({"start": r.status_code, "detail": r.text[:300]}))
            return
        t0, samples, live, status = time.time(), [], [], {}
        win = None                                   # [start, end] of the cap window now open
        while time.time() - t0 < limit:
            t = time.time() - t0
            truth = robot.get("/world/truth").json()
            samples.append((t, truth["x_m"], truth["y_m"]))
            sl = robot.get("/world/speed_limit").json()
            if sl.get("cap_m_s"):
                live.append({"t": round(t, 2), **{k: sl.get(k) for k in ("cap_m_s", "reason", "left_s")}})
                win = win or [t, t]
                win[1] = t
            status = brain.get("/mission/status").json()
            if not status.get("running") and status.get("outcome") not in (None, "idle", "running"):
                break
            if win and t - win[1] > 3:               # a window opened and closed: enough
                break
            time.sleep(0.1)
        brain.post("/mission/stop")
        time.sleep(1)
        status = brain.get("/mission/status").json()
        stairs = status.get("stairs") or (status.get("explore") or {}).get("stairs")
        out = {"house": house, "seconds": round(time.time() - t0), "outcome": status.get("outcome"),
               "stairs": stairs, "live_cap_samples": len(live), "live_cap_first": live[:1],
               "window": win and [round(w, 1) for w in win],
               "speed_in_window": win and _speeds(samples, *win),
               "speed_before_window": _speeds(samples, 0, win[0]) if win else None,
               "log_tail": (status.get("log_tail") or [])[-6:]}
        print(json.dumps(out))
    finally:
        de._kill_ports()                          # logs kept, servers and container down


if __name__ == "__main__":
    main()
