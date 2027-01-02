# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.B, uncounted, no bar: a verb under `drive: ros` whose IMU dies in the middle. How long after the death do the wheels stop,
and what does the verb answer? 3.459's stack (a stub bridge and a stand-in for the wheel plugin), this section's body.

    python evaluations/imu-dies-frames-come-3461/ros_verb.py [hold|zeros|gyro ...]"""
import importlib.util
import json
import os
import sys
import threading
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("stack_3459", HERE.parents[0] / "tilt-alert-camera-step-3459/stack.py")
stack = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stack)
now = time.monotonic


class Stack(stack.Stack):
    def _start(self, target, env, cwd=stack.REPO):
        mine = {"slow_body:app": "body:app", "sim.sensor_server:app": "sensors:app"}.get(target)      # one room for both
        if not mine:
            return super()._start(target, env, cwd)
        was, stack.HERE = stack.HERE, HERE
        try:
            return super()._start(mine, {**env, "PYTHONPATH": f"{env['PYTHONPATH']}{os.pathsep}{HERE}"}, cwd)
        finally:
            stack.HERE = was


def one(death):
    s, got = Stack("ros", SIM_IMU_NOISE="1"), {}
    body = httpx.Client(base_url=s.body, timeout=30)
    try:
        c = s.http("twin-dpad")
        x0 = body.get("/__truth").json()["x_m"]
        th = threading.Thread(target=lambda: got.update(c.post("/action", json={"action": "FORWARD", "speed": 30, "duration": 3.0}).json()))
        th.start()
        time.sleep(1.0)
        x1 = body.get("/__truth").json()["x_m"]
        died = body.put("/__imu", json={"how": death}).json()["died"]
        rows = []
        while now() - died < 3.0:
            t = body.get("/__truth").json()
            rows.append((t["now"] - died, t["x_m"]))
            time.sleep(0.02)
        th.join()
        end = rows[-1][1]
        stopped = next(t for t, x in rows if abs(x - end) < 0.001)
        tilt = c.get("/health").json()["tilt"]
        return {"death": death, "before_m": round(x1 - x0, 3), "wheels_stopped_after_s": round(stopped, 2), "gone_m": round(end - rows[0][1], 3),
                "answer": {k: got.get(k) for k in ("executed", "reason", "detail", "clamped")}, "health": {k: tilt[k] for k in ("state", "unusable", "dead")}}
    finally:
        s.close()


if __name__ == "__main__":
    for d in sys.argv[1:] or ("hold",):
        print(json.dumps(one(d)))
