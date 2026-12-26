# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.432 bar 7: one `frontier` mission over HTTP, on the shipped config.

The rows were made when that config said `boxed_in_s: 120`. It ships 0 (off) since M52, so set 120
in `config/robot.yaml` to run it again.

    eval "$(python tools/plan_section.py env)"
    python evaluations/boxed-in-search-3432/live.py SET ROW OUT.json

The robot server (simulator behind it) and the brain server run as their own
programs on this section's ports; the robot starts at `missions.py`'s known
start SET ROW ("g4" or "3425"). The odometry is polled every 0.25 s, and the
wall time from its last growth of 5 cm to the mission's end is written down.
"""
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
RP, BP = os.environ["PICAR_ROBOT_PORT"], os.environ["PICAR_BRAIN_PORT"]
ROBOT, BRAIN = f"http://127.0.0.1:{RP}", f"http://127.0.0.1:{BP}"


def up(module, port, env, cwd):
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", module, "--port", port, "--log-level", "warning"],
                         cwd=cwd, env=env)
    for _ in range(300):
        with contextlib.suppress(httpx.HTTPError):
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200:
                return p
        time.sleep(0.2)
    p.terminate()
    raise SystemExit(f"{module} did not start")


def main(which, row, out):
    import missions
    _, _, house, start = next(s for s in missions.starts("known") if s[0] == which and s[1] == int(row))
    env = {k: v for k, v in os.environ.items() if k not in ("APP_SHARED_SECRET", "LOCAL_SECRET")}
    with tempfile.TemporaryDirectory(prefix="boxed-3432-") as cwd:
        env.update(PYTHONPATH=f"{ROOT}{os.pathsep}{HERE}", SIM_MAP=house, ROBOT_URL=ROBOT,
                   SIM_START=",".join(map(str, start)), VISION_URL="http://127.0.0.1:9", INTERVENTION_DIR=cwd)
        procs = []
        try:
            procs.append(up("start_server:app", RP, env, cwd))
            procs.append(up("control.brain_server:app", BP, env, cwd))
            httpx.post(BRAIN + "/mission/start", timeout=30, json={
                "target_object": missions.TARGET, "policy": "frontier"}).raise_for_status()
            began = moved = time.monotonic()
            base, s = 0.0, {"running": True}
            while s["running"] and time.monotonic() - began < 400:
                time.sleep(0.25)
                d = httpx.get(ROBOT + "/odometry", timeout=5).json()["distance_m"]
                if d - base >= missions.GAIN_M:
                    base, moved = d, time.monotonic()
                s = httpx.get(BRAIN + "/mission/status", timeout=5).json()
            end = time.monotonic()
            got = {"set": which, "row": int(row), "house": house, "start": start, "running": s["running"],
                   "outcome": s["outcome"], "end_reason": s.get("end_reason"), "steps": s.get("step"),
                   "metres": round(base, 3), "wall_s": round(end - began, 1),
                   "since_last_gain_s": round(end - moved, 1), "return": s.get("return")}
        finally:
            for p in procs:
                p.terminate()
            for p in procs:
                p.wait(timeout=15)
    Path(out).write_text(json.dumps(got, indent=1) + "\n")
    print(json.dumps(got))


if __name__ == "__main__":
    main(*sys.argv[1:])
