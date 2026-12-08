# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.105.BL: run 1 (nav2 paused, mission ends nav2_stuck) and run 2 (resumed, normal mission).

    eval "$(python tools/plan_section.py env)"; PICAR_ROS_NETWORK=host \
    python tools/desktop_lock.py exclusive --why "3.105.BL live" -- python evaluations/nav2-gate-3105/bl_live.py
"""
import json
import os
import subprocess
import sys
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
import httpx  # noqa: E402
from tests import demo_explore as de  # noqa: E402

OUT = os.path.join(ROOT, "evaluations", "nav2-gate-3105", "bl")
os.makedirs(OUT, exist_ok=True)
BR = os.environ["PICAR_BRIDGE_URL"]
BRAIN = os.environ["PICAR_BRAIN_URL"]
CT = os.environ["PICAR_ROS_CONTAINER"]
SRC = ("source /opt/ros/humble/setup.bash && ros2 service call "
       "/lifecycle_manager_navigation/manage_nodes nav2_msgs/srv/ManageLifecycleNodes '{command: %d}'")


def health():
    return httpx.get(BR + "/health", timeout=10).json()


def lifecycle(cmd):
    r = subprocess.run(["docker", "exec", CT, "bash", "-lc", SRC % cmd],
                       capture_output=True, text=True, timeout=120)
    return (r.stdout + r.stderr)[-300:]


def wait_active(want, timeout=180):
    t = time.time()
    while time.time() - t < timeout:
        try:
            h = health()
            if bool(h.get("nav2", {}).get("active")) == want and (
                    not want or h.get("slam", {}).get("state") == "ready"):
                return h
        except Exception:
            pass
        time.sleep(2)
    raise RuntimeError(f"nav2.active never {want}: {health()}")


def mission(tag, cap_s):
    brain = httpx.Client(base_url=BRAIN, timeout=30)
    t0 = time.time()
    bodies, healths, holder = [], [], {}

    def run():
        holder["res"] = de.run_mission(robot, "scaled_house", target="red backpack")
    th = threading.Thread(target=run)
    th.start()
    last = 0
    while th.is_alive() and time.time() - t0 < cap_s:
        time.sleep(1)
        try:
            bodies.append({"t": round(time.time() - t0, 1), **brain.get("/mission/status").json()})
            if time.time() - last > 15:
                healths.append({"t": round(time.time() - t0, 1), "h": health()})
                last = time.time()
        except Exception as e:
            bodies.append({"t": round(time.time() - t0, 1), "err": str(e)})
    if th.is_alive():
        brain.post("/mission/stop")
        holder["capped"] = True
    th.join(120)
    healths.append({"t": round(time.time() - t0, 1), "h": health()})
    json.dump({"bodies": bodies, "healths": healths}, open(f"{OUT}/{tag}_poll.json", "w"))
    return holder, (bodies[-1] if bodies else {})


KEYS = ("outcome", "end_code", "end_reason", "running", "explore")
robot = de.stack("scaled_house")
res = {}
res["health_before"] = wait_active(True)
res["pause"] = lifecycle(1)
t_pause = time.time()
res["health_paused"] = wait_active(False, 60)
holder, last = mission("run1", 300)
res["run1"] = {"result": holder.get("res"), "capped": holder.get("capped"),
               "since_pause_s": round(time.time() - t_pause, 1),
               "final_status": {k: last.get(k) for k in KEYS}}
res["run1_health_end"] = health()
json.dump(res, open(f"{OUT}/summary.json", "w"), indent=1, default=str)
print("RUN1", json.dumps(res["run1"], default=str), flush=True)
res["resume"] = lifecycle(2)
res["health_resumed"] = wait_active(True)
holder, last = mission("run2", 900)
res["run2"] = {"result": holder.get("res"), "capped": holder.get("capped"),
               "final_status": {k: last.get(k) for k in KEYS}}
json.dump(res, open(f"{OUT}/summary.json", "w"), indent=1, default=str)
print("RUN2", json.dumps(res["run2"], default=str), flush=True)
