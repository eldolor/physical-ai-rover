# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/find-gym-3353/live_route.py

3.353.F criterion F6: tiered finds against the live local stack through the
brain's HTTP API (robot server on the simulator, the brain, the $0 stand-in
cloud; this section's ports; no ROS), as `live.py` (C7) runs them: one with
the `route_outage` drill (control/drills.py: the brain's robot client
answers as the 12-08 route outage did, from the mission's 10th second for
20 s), and one with no drill. Samples `/mission/status` every 0.1 s and
records, per sample, the seconds since the start, the step count and the
route hold. Writes <out>.

    eval "$(python tools/plan_section.py env)"
    python evaluations/find-gym-3353/live_route.py <out.json> [max_steps]
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
PY = sys.executable

from control import drills  # noqa: E402

from live import wait_up  # noqa: E402  (this directory's C7 runner)


def mission(brain_url, fault, max_steps):
    r = httpx.post(brain_url + "/mission/start", timeout=120,
                   json={"target_object": "red backpack", "policy": "tiered",
                         "max_steps": max_steps, "mission_time_limit_s": 1800,
                         "fault": fault})
    r.raise_for_status()
    t0 = time.monotonic()
    samples, log = [], []
    while True:
        status = httpx.get(brain_url + "/mission/status", timeout=30).json()
        samples.append({"t": round(time.monotonic() - t0, 2), "step": status.get("step"),
                        "route_hold": status.get("route_hold")})
        for line in status.get("log_tail") or []:
            if line not in log:
                log.append(line)
        if not status.get("running"):
            break
        time.sleep(0.1)
    down_from = drills.ROUTE_OUTAGE_AFTER_S
    down_until = down_from + drills.ROUTE_OUTAGE_S

    def step_at(t):
        before = [s["step"] or 0 for s in samples if s["t"] <= t]
        return before[-1] if before else 0

    after = [s for s in samples if s["t"] >= down_until and (s["step"] or 0) > step_at(down_until)]
    return {"fault": fault, "outcome": status.get("outcome"), "end_code": status.get("end_code"),
            "steps": status.get("step"),
            "steps_in_outage": step_at(down_until) - step_at(down_from),
            "first_step_after_outage_s": (round(after[0]["t"] - down_until, 2) if after else None),
            "route_hold": status.get("route_hold"),
            "held_ever": any((s["route_hold"] or {}).get("holding") for s in samples),
            "log": log, "samples": samples}


def main():
    out = Path(sys.argv[1])
    max_steps = int(sys.argv[2]) if len(sys.argv) > 2 else 60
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
        runs = [mission(brain_url, drills.ROUTE_OUTAGE, max_steps),
                mission(brain_url, drills.NONE, max_steps)]
        out.write_text(json.dumps(runs, default=str, indent=1) + "\n")
        print(json.dumps([{k: v for k, v in r.items() if k not in ("log", "samples")}
                          for r in runs], default=str, indent=1))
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
