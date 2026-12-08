# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/find-gym-3353/live.py

3.353.C criterion C7: one tiered find against the live local stack, through
the brain's HTTP API. The robot server (the simulator, `SIM_MAP`), the brain
(`control.brain_server`) and the $0 stand-in cloud
(`evaluations/tiered-380/E/standin_cloud.py`: every /navigate "not visible,
RIGHT") each run as their own process on this section's ports
(`tools/plan_section.py env`). No ROS. Records the mission's status, and
every step's `spin_guard` readout, to <out>.

    eval "$(python tools/plan_section.py env)"
    python evaluations/find-gym-3353/live.py <out.json> [target] [max_steps]
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable


def wait_up(url, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=2).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"{url} never came up")


def main():
    out = Path(sys.argv[1])
    target = sys.argv[2] if len(sys.argv) > 2 else "red backpack"
    max_steps = int(sys.argv[3]) if len(sys.argv) > 3 else 120
    robot_port = int(os.environ["PICAR_ROBOT_PORT"])
    brain_port = int(os.environ["PICAR_BRAIN_PORT"])
    cloud_port = int(os.environ["PICAR_SENSOR2_PORT"])
    robot_url = f"http://127.0.0.1:{robot_port}"
    brain_url = f"http://127.0.0.1:{brain_port}"
    calls = out.with_suffix(".calls.jsonl")
    env = {**os.environ, "SIM_MAP": os.environ.get("SIM_MAP", "scaled_house"),
           "ROBOT_URL": robot_url, "VISION_URL": f"http://127.0.0.1:{cloud_port}",
           "WORLD_MODE": "sim"}
    env.pop("APP_SHARED_SECRET", None)
    procs = [
        subprocess.Popen([PY, str(ROOT / "evaluations/tiered-380/E/standin_cloud.py"),
                          str(cloud_port), str(calls)], cwd=ROOT, env=env),
        subprocess.Popen([PY, "-m", "uvicorn", "robot.server:app", "--host", "127.0.0.1",
                          "--port", str(robot_port), "--log-level", "warning"],
                         cwd=ROOT, env=env),
        subprocess.Popen([PY, "-m", "uvicorn", "control.brain_server:app", "--host", "127.0.0.1",
                          "--port", str(brain_port), "--log-level", "warning"],
                         cwd=ROOT, env=env),
    ]
    try:
        wait_up(robot_url + "/health")
        wait_up(brain_url + "/health")
        r = httpx.post(brain_url + "/mission/start", timeout=120,
                       json={"target_object": target, "policy": "tiered",
                             "max_steps": max_steps, "mission_time_limit_s": 1800})
        r.raise_for_status()
        # The status carries the LAST frame's tier readout, so it is sampled
        # once per step seen (a fast tick can skip one).
        readouts, last_step, log = [], None, []
        while True:
            status = httpx.get(brain_url + "/mission/status", timeout=30).json()
            if status.get("step") != last_step:
                last_step = status.get("step")
                readouts.append({"step": last_step, "action": status.get("last_action"),
                                 "spin_guard": (status.get("tier") or {}).get("spin_guard"),
                                 "reasoning": status.get("last_reasoning")})
            for line in status.get("log_tail") or []:
                if line not in log:
                    log.append(line)
            if not status.get("running"):
                break
            time.sleep(0.1)
        out.write_text(json.dumps({"target": target, "max_steps": max_steps,
                                   "status": status, "readouts": readouts,
                                   "log": log},
                                  default=str, indent=1) + "\n")
        print(json.dumps({"outcome": status.get("outcome"), "step": status.get("step"),
                          "found": status.get("found"),
                          "spin_guard_last": (status.get("tier") or {}).get("spin_guard")},
                         default=str))
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    main()
