# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.252 N6: the robot server (SIM_MAP=scaled_house, SIM_DEPTH_PHANTOM=0.6)
and the brain on this section's ports, one `frontier` find mission over the
brain's HTTP API (explore needs nav2, which this session cannot run). Checks
the wiring: the mission ends on its own, `/depth`'s floor block carries the
phantoms, no ERROR line in either log. Adapted from 3.249's live_s5b.py.

    python evaluations/near-field-3252/live_n6.py <out.json> <logdir>
"""

import json
import math
import os
import subprocess
import sys
import time
import urllib.request

ROBOT = int(os.environ.get("PICAR_ROBOT_PORT", "11520"))
BRAIN = int(os.environ.get("PICAR_BRAIN_PORT", "11521"))


def get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.loads(r.read())


def post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def wait_up(url, s=60):
    end = time.time() + s
    while time.time() < end:
        try:
            return get(url)
        except Exception:  # noqa: BLE001 -- not up yet
            time.sleep(0.5)
    raise SystemExit(f"{url} never came up")


def main(out_path, logdir):
    from sim.maps import build_world
    os.makedirs(logdir, exist_ok=True)
    world = build_world("scaled_house")
    env = dict(os.environ, SIM_MAP="scaled_house", SIM_DEPTH_PHANTOM="0.6", ROBOT_MODE="sim",
               WORLD_MODE="sim", ROBOT_URL=f"http://127.0.0.1:{ROBOT}")
    env.pop("APP_SHARED_SECRET", None)
    procs = []
    try:
        procs.append(subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "robot.server:app", "--port", str(ROBOT)],
            env=env, stdout=open(f"{logdir}/robot.log", "w"), stderr=subprocess.STDOUT))
        wait_up(f"http://127.0.0.1:{ROBOT}/health")
        procs.append(subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "control.brain_server:app", "--port", str(BRAIN)],
            env=env, stdout=open(f"{logdir}/brain.log", "w"), stderr=subprocess.STDOUT))
        wait_up(f"http://127.0.0.1:{BRAIN}/health")
        depth = get(f"http://127.0.0.1:{ROBOT}/depth")
        floor = (depth.get("floor") or {}) if isinstance(depth, dict) else {}
        near = [z["distance_cm"] for z in floor.get("zones") or ()
                if z.get("status") == "range" and z.get("distance_cm") is not None
                and z["distance_cm"] <= 23.5]
        start = post(f"http://127.0.0.1:{BRAIN}/mission/start",
                     {"target_object": "bed", "policy": "frontier", "mission_time_limit_s": 300})
        poses, on_drop, status, t0 = 0, 0, {}, time.time()
        while time.time() - t0 < 900:
            p = get(f"http://127.0.0.1:{ROBOT}/world/pose")
            if p.get("usable"):
                poses += 1
                cx, cy = math.floor(p["x_m"] / 0.3), math.floor(p["y_m"] / 0.3)
                if 0 <= cy < len(world.layout) and 0 <= cx < len(world.layout[0]) \
                        and world.layout[cy][cx] == "#":
                    on_drop += 1
            status = get(f"http://127.0.0.1:{BRAIN}/mission/status")
            if not status.get("running") and status.get("outcome"):
                break
            time.sleep(0.25)
    finally:
        for p in procs[::-1]:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
    errors = {name: sum(" ERROR " in line or line.startswith("ERROR")
                        for line in open(f"{logdir}/{name}.log", errors="replace"))
              for name in ("robot", "brain")}
    rec = {"floor_zones_at_20_23_5_cm": len(near), "start": start, "final": status,
           "poses": poses, "poses_in_a_wall": on_drop, "error_lines": errors,
           "wall_s": round(time.time() - t0, 1)}
    with open(out_path, "w") as f:
        json.dump(rec, f, indent=1, default=str)
    print(json.dumps(rec, indent=1, default=str))


if __name__ == "__main__":
    main(*sys.argv[1:3])
