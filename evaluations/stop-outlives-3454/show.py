# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.454, stage 1: a person's move that runs after their STOP, with a verb that lasts and no
bridge fault. A trial, uncounted.

    python evaluations/stop-outlives-3454/show.py ROWS.jsonl [--runs 5] [--only queue2,tap1]

The real robot server on the fake motor board (`ROBOT_MODE=hardware SIM_MOTOR_BOARD=fake`), its
body and sensors in programs of their own, over 3.452's stub bridge, healthy. Taps and STOP are
HTTP posts named `twin-dpad`. What moved is the board's own log of its wheel setpoints, on the
host's one clock. No server code is changed.
"""
import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
_spec = importlib.util.spec_from_file_location("fault_3452", REPO / "evaluations/goal-lease-3452/fault.py")
fault = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fault)
now = time.monotonic
ME = {"x-driver": "twin-dpad"}
LEFT = {"action": "LEFT", "angle": 90}

# cell: (drive, is ROS's actuator posting, seconds of each tap, second of the STOP)
CELLS = {
    "tap1": ("direct", False, (0.0,), 0.5),
    "queue2": ("direct", False, (0.0, 0.25), 0.6),
    "queue8": ("direct", False, tuple(0.1 * i for i in range(8)), 1.0),
    "queue2-fallback": ("ros", False, (0.0, 0.25), 0.6),
}


class Bridge(fault.Bridge):
    """3.452's stub, with a person's twist kept for the stand-in actuator."""
    twist = (0.0, 0.0, 0.0)

    def act(self, route, body):
        if route == "POST /cmd_vel":
            t = json.loads(body)
            self.twist = (t.get("linear_m_s", 0.0), t.get("angular_rad_s", 0.0), now())
            return {"ok": True}
        return super().act(route, body)


class Stack:
    """The robot server, the fake board's body and its sensors, and the stub bridge."""

    def __init__(self, drive, repo=REPO):
        self.bridge, self.rows, self.procs = Bridge(), [], []
        self.shm = f"p3454_{uuid.uuid4().hex[:8]}"
        self.log = tempfile.TemporaryFile("w+")
        drop = ("PICAR_", "ROBOT_", "ROS_", "SIM_", "WORLD_", "APP_SHARED")
        base = {k: v for k, v in os.environ.items() if not k.startswith(drop)}
        base.update(SIM_MAP="scaled_house", PYTHONPATH=str(repo), PICAR_INSECURE="1",
                    SIM_BODY_SHM=self.shm)
        try:
            self.body = self._start("sim.body_server:app", base)
            self.sensors = self._start("sim.sensor_server:app", base)
            self.url = self._start("arrivals:app", {
                **base, "ROBOT_MODE": "hardware", "SIM_MOTOR_BOARD": "fake", "WORLD_MODE": "ros",
                "ROBOT_DRIVE": drive, "SIM_BODY_URL": self.body, "SIM_SENSORS_URL": self.sensors,
                "ROS_BRIDGE_URL": f"http://127.0.0.1:{self.bridge.server.server_port}"}, watched=True)
        except BaseException:
            self.close()
            raise
        self.http = httpx.Client(timeout=30, limits=httpx.Limits(max_connections=50))

    def _start(self, target, env, watched=False):
        port = fault.free_port()
        p = subprocess.Popen([sys.executable, "-m", "uvicorn", target, "--app-dir", str(HERE), "--host",
                              "127.0.0.1", "--port", str(port), "--log-level", "warning"],
                             cwd=env["PYTHONPATH"], env=env, stderr=self.log, text=True,
                             stdout=subprocess.PIPE if watched else self.log)
        self.procs.append(p)
        if watched:
            threading.Thread(target=self._read, args=(p.stdout,), daemon=True).start()
        url = f"http://127.0.0.1:{port}"
        end = now() + 60
        while now() < end and p.poll() is None:
            try:
                if httpx.get(url + "/health", timeout=2).status_code == 200:
                    return url
            except httpx.HTTPError:
                time.sleep(0.05)
        self.log.seek(0)
        raise RuntimeError(f"{target} never answered: {self.log.read()[-600:]}")

    def _read(self, lines):
        """`arrivals`' lines, one row a request, filled in as its body and its answer come."""
        known = {}
        for x in lines:
            if x.startswith("{"):
                got = json.loads(x)
                if got["id"] in known:
                    known[got["id"]].update(got)
                else:
                    known[got["id"]] = got
                    self.rows.append(got)

    def heading(self):
        return self.http.get(self.body + "/truth").json()["heading_deg"]

    def setpoints(self, after=0):
        return self.http.get(self.body + "/board/setpoints", params={"after": after}).json()

    def close(self):
        self.bridge.over.set()
        for p in self.procs:
            p.kill()
            p.wait()
        Path("/dev/shm", self.shm).unlink(missing_ok=True)      # a killed body program leaves its block
        self.bridge.server.shutdown()


def driven(log, since):
    """[(from, to)] while the board's setpoint was not zero, from `since` on."""
    out, start = [], None
    for e in log:
        on = bool(e["left"] or e["right"])
        if on and start is None:
            start = e["t"]
        elif not on and start is not None:
            out.append((max(start, since), e["t"]))
            start = None
    if start is not None:
        out.append((max(start, since), None))
    return [(a, b) for a, b in out if b is None or b > since]


def one(stack, cell, i):
    _drive, _ros, taps, stop_at = CELLS[cell]
    before = stack.setpoints()
    seen, t0 = (before[-1]["seq"] if before else 0), now() + 0.1
    n = len(stack.rows)

    def post(at, path, body, extra=None):
        time.sleep(max(0.0, t0 + at - now()))
        stack.http.post(stack.url + path, json=body, headers={**ME, **(extra or {})})
    jobs = [threading.Thread(target=post, args=(a, "/action", LEFT)) for a in taps]
    jobs.append(threading.Thread(target=post, args=(stop_at, "/stop", {}, {"x-stop-tap": uuid.uuid4().hex})))
    for j in jobs:
        j.start()
    jobs[-1].join()
    turned0 = stack.heading()
    for j in jobs:
        j.join()
    time.sleep(1.0)
    rows = stack.rows[n:]
    stop = next(r for r in rows if r["p"].endswith("/stop"))
    log = stack.setpoints(seen)
    after = driven(log, stop["end"])
    turning = [e for e in log if e["t"] <= stop["t"]]
    acts = sorted((r for r in rows if r["p"].endswith("/action")), key=lambda r: r["t"])
    return {"cell": cell, "run": i, "counted": False,
            "taps_ms": [[round(1000 * (a[k] - stop["t"])) for k in ("t", "end")] for a in acts],
            "answers": [[json.loads(a["answer"]).get(k) for k in ("executed", "reason")] for a in acts],
            "driving_at_the_stop": bool(turning and turning[-1]["left"]),
            "stop_answered_ms": round(1000 * (stop["end"] - stop["t"]), 1),
            "driven_after_stop_ms": [[round(1000 * (x - stop["end"])) for x in s if x is not None] for s in after],
            "turned_after_stop_deg": round((stack.heading() - turned0 + 180) % 360 - 180, 1)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("rows")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--only", default=",".join(CELLS))
    a = ap.parse_args()
    with open(a.rows, "a") as f:
        for cell in a.only.split(","):
            stack = Stack(CELLS[cell][0])
            try:
                time.sleep(1.0)
                for i in range(a.runs):
                    row = one(stack, cell, i)
                    f.write(json.dumps(row) + "\n")
                    print(json.dumps(row), flush=True)
            finally:
                stack.close()
