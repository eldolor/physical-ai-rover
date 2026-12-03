# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.278 (Y8) criterion d: one live sim mission through the brain's HTTP API
(CLAUDE.md 7.2), the robot server and the brain as two uvicorn processes.

Run from the root of the tree being measured (before: dev 1769fcf6, after:
the branch), with this section's ports:

    python evaluations/body-y8-3278/live_mission.py [--robot-port 11780] [--brain-port 11781]

The robot server runs the simulator (`SIM_MAP=scaled_house`, no ROS); the
brain is pointed at it (`ROBOT_URL`) and `POST /mission/start` runs the
`frontier` policy -- brain/agent.py's in-process SafetyController, the D-7
edge -- for a fixed step budget. Prints one JSON line: outcome, end state,
steps, and how many `GET /body` requests the robot server logged.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path


def _get(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.loads(r.read())


def _post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def _wait(url, s=60):
    end = time.time() + s
    while time.time() < end:
        try:
            return _get(url)
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    raise SystemExit(f"{url} never answered")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--robot-port", type=int, default=int(os.environ.get("PICAR_ROBOT_PORT", 11780)))
    ap.add_argument("--brain-port", type=int, default=int(os.environ.get("PICAR_BRAIN_PORT", 11781)))
    ap.add_argument("--steps", type=int, default=60)
    args = ap.parse_args()
    env = {k: v for k, v in os.environ.items()
           if k not in ("APP_SHARED_SECRET", "ROBOT_MODE", "WORLD_MODE", "ROBOT_DRIVE")}
    env.update(SIM_MAP="scaled_house", PYTHONUNBUFFERED="1")
    logs = Path(tempfile.mkdtemp(prefix="y8-live-"))
    robot_log, brain_log = open(logs / "robot.log", "w"), open(logs / "brain.log", "w")
    robot = subprocess.Popen([sys.executable, "-m", "uvicorn", "robot.server:app", "--port",
                              str(args.robot_port)], env=env, stdout=robot_log, stderr=subprocess.STDOUT)
    brain = None
    try:
        _wait(f"http://127.0.0.1:{args.robot_port}/health")
        brain = subprocess.Popen([sys.executable, "-m", "uvicorn", "control.brain_server:app", "--port",
                                  str(args.brain_port)],
                                 env={**env, "ROBOT_URL": f"http://127.0.0.1:{args.robot_port}"},
                                 stdout=brain_log, stderr=subprocess.STDOUT)
        base = f"http://127.0.0.1:{args.brain_port}"
        _wait(f"{base}/health")
        _post(f"{base}/mission/start", {"target_object": "purple elephant", "policy": "frontier",
                                        "max_steps": args.steps})
        t0 = time.time()
        while True:
            s = _get(f"{base}/mission/status")
            if not s.get("running") and s.get("outcome"):
                break
            if time.time() - t0 > 600:
                raise SystemExit("mission never ended")
            time.sleep(0.5)
        robot_log.flush()
        text = (logs / "robot.log").read_text()
        print(json.dumps({"outcome": s.get("outcome"), "end_state": s.get("end_state"),
                          "steps": s.get("step"), "wall_s": round(time.time() - t0, 1),
                          "get_body_requests": text.count('"GET /body'), "logs": str(logs)}))
    finally:
        for p in (brain, robot):
            if p is not None:
                p.terminate()
                try:
                    p.wait(10)
                except subprocess.TimeoutExpired:
                    p.kill()


if __name__ == "__main__":
    main()
