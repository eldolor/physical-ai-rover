# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/demo_ros_silent_stop.py -- run by hand (3.254 criterion 7).

One mission through both servers' HTTP APIs with ROS killed mid-mission:
`uvicorn robot.server` in `drive: ros`, `uvicorn control.brain_server`, and
a stand-in for the ROS container in its OWN process (`--ros`): a bridge
answering `POST /cmd_vel` and `GET /health` on the bridge port, turning
twists into a wheel command after R4's measured delay, and the actuator
plugin's 20 Hz `POST /wheels` (as `ros`) carrying that command. Killing that
process (SIGKILL) is the container dying: the posts stop and the bridge
refuses connections. Ground truth is `GET /world/pose` (the sim's exact pose,
R0), polled every 10 ms.

    python -m tests.demo_ros_silent_stop [runs]
    python -m tests.demo_ros_silent_stop --standing [runs]

`--standing`: no mission; the stand-in's plugin posts a 0.30 m/s forward as
nav2's controller would (a command standing, no verb), and is killed while
it drives -- the case 3.254's stop is for.

Uses this section's ports (`plan_section.py env`) or PICAR_*_PORT.
"""

import json
import math
import os
import random
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

ROBOT_PORT = int(os.environ.get("PICAR_ROBOT_PORT", 11540))
BRAIN_PORT = int(os.environ.get("PICAR_BRAIN_PORT", 11541))
BRIDGE_PORT = int(os.environ.get("PICAR_BRIDGE_PORT", 11545))
ROBOT = f"http://127.0.0.1:{ROBOT_PORT}"
BRAIN = f"http://127.0.0.1:{BRAIN_PORT}"
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGDIR = os.environ.get("EXPLORE_LOGDIR", "/tmp/vision-picar-3.254")


def ros_standin():
    """The ROS container's two faces the robot server sees."""
    from sim.mock_robot import TRACK_WIDTH_M, WHEEL_RADIUS_M
    lock, pending, cmd = threading.Lock(), deque(), [0.0, 0.0]
    standing = float(os.environ.get("STANDIN_FORWARD_M_S", "0") or 0)
    if standing:
        cmd[:] = [standing / WHEEL_RADIUS_M] * 2
    rng = random.Random(7)

    class Bridge(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _answer(self, body):
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._answer({"ok": True})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            with lock:
                due = max(time.monotonic() + rng.uniform(0.04, 0.15),
                          pending[-1][0] if pending else 0.0)
                pending.append((due, body))
            self._answer({"published": body.get("driver")})

    server = ThreadingHTTPServer(("127.0.0.1", BRIDGE_PORT), Bridge)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = httpx.Client(base_url=ROBOT, timeout=2.0)
    while True:                                   # the plugin's 20 Hz write()
        time.sleep(0.05)
        now = time.monotonic()
        with lock:
            while pending and pending[0][0] <= now:
                _, t = pending.popleft()
                half = t["angular_rad_s"] * TRACK_WIDTH_M / 2
                cmd[:] = [(t["linear_m_s"] - half) / WHEEL_RADIUS_M,
                          (t["linear_m_s"] + half) / WHEEL_RADIUS_M]
            left, right = cmd
        try:
            client.post("/wheels", json={"left_rad_s": left, "right_rad_s": right},
                        headers={"x-driver": "ros"})
        except httpx.HTTPError:
            pass


def wait_up(url, path="/health", s=30.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < s:
        try:
            if httpx.get(url + path, timeout=1.0).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise SystemExit(f"{url} never came up")


def pose():
    p = httpx.get(ROBOT + "/world/pose", timeout=1.0).json()
    return p["x_m"], p["y_m"]


def moving_speed(prev, cur, dt):
    return math.hypot(cur[0] - prev[0], cur[1] - prev[1]) / dt if dt > 0 else 0.0


def one_run(i, standing=False):
    os.makedirs(LOGDIR, exist_ok=True)
    env = {**os.environ, "ROBOT_DRIVE": "ros", "SIM_MAP": "scaled_house", "WORLD_MODE": "sim",
           "ROS_BRIDGE_URL": f"http://127.0.0.1:{BRIDGE_PORT}", "ROBOT_URL": ROBOT,
           "APP_SHARED_SECRET": "",
           "ROBOT_STOP_FILE": "off"}     # 3.448.B: never the checkout's own, a real stack's
    py = sys.executable
    logs = [open(os.path.join(LOGDIR, f"silent-{n}-{i}.log"), "w") for n in ("robot", "brain", "ros")]
    robot = subprocess.Popen([py, "-m", "uvicorn", "robot.server:app", "--port", str(ROBOT_PORT)],
                             env=env, cwd=REPO, stdout=logs[0], stderr=subprocess.STDOUT)
    brain = subprocess.Popen([py, "-m", "uvicorn", "control.brain_server:app", "--port", str(BRAIN_PORT)],
                             env=env, cwd=REPO, stdout=logs[1], stderr=subprocess.STDOUT)
    ros = None
    try:
        wait_up(ROBOT)
        wait_up(BRAIN)
        ros_env = {**env, "STANDIN_FORWARD_M_S": "0.30"} if standing else env
        ros = subprocess.Popen([py, "-m", "tests.demo_ros_silent_stop", "--ros"], env=ros_env, cwd=REPO, stdout=logs[2], stderr=subprocess.STDOUT)
        t0 = time.monotonic()
        while not httpx.get(ROBOT + "/health").json()["drive"].get("ros_up"):
            if time.monotonic() - t0 > 10:
                raise SystemExit("ROS never came up")
            time.sleep(0.1)
        if standing:
            return standing_run(i, ros, t0)
        r = httpx.post(BRAIN + "/mission/start", json={"target_object": "red backpack",
                                                       "policy": "frontier", "max_steps": 400},
                       timeout=30.0)
        r.raise_for_status()
        # Kill while the robot is moving, after a few steps through ROS.
        time.sleep(3.0)
        prev, tp = pose(), time.monotonic()
        while True:
            time.sleep(0.02)
            cur, tc = pose(), time.monotonic()
            if moving_speed(prev, cur, tc - tp) > 0.05:           # over 5 cm/s
                break
            prev, tp = cur, tc
            if tc - t0 > 60:
                raise SystemExit("the robot never moved")
        os.kill(ros.pid, signal.SIGKILL)
        ros.wait()
        killed = time.monotonic()
        p0, last_move, prev = pose(), killed, pose()
        ended_at, status = None, None
        while time.monotonic() - killed < 5.0:
            time.sleep(0.01)
            cur = pose()
            if cur != prev:
                last_move, prev = time.monotonic(), cur
            if ended_at is None:
                st = httpx.get(BRAIN + "/mission/status", timeout=1.0).json()
                if not st.get("running"):
                    ended_at, status = time.monotonic(), st
        assert ended_at is not None, "the mission was still running 5 s after the kill"
        at_end = pose()
        time.sleep(2.0)
        unmoved = pose() == at_end
        print(json.dumps({
            "run": i,
            "mission_ended_s": round(ended_at - killed, 3),
            "outcome": status.get("outcome"),
            "error": (status.get("error") or "")[:120],
            "last_motion_after_kill_s": round(last_move - killed, 3),
            "moved_after_kill_m": round(math.hypot(prev[0] - p0[0], prev[1] - p0[1]), 3),
            "unmoved_2s_after_end": unmoved,
            "last_refusal": httpx.get(ROBOT + "/health").json().get("last_refusal"),
        }), flush=True)
    finally:
        for p in (ros, brain, robot):
            if p is not None and p.poll() is None:
                p.terminate()
                try:
                    p.wait(10)
                except subprocess.TimeoutExpired:
                    p.kill()
        for f in logs:
            f.close()


def standing_run(i, ros, t0):
    prev, tp = pose(), time.monotonic()
    while True:                                   # until it drives
        time.sleep(0.02)
        cur, tc = pose(), time.monotonic()
        if moving_speed(prev, cur, tc - tp) > 0.05 and tc - t0 > 0.5:
            break
        prev, tp = cur, tc
        if tc - t0 > 10:
            raise SystemExit("the robot never moved")
    os.kill(ros.pid, signal.SIGKILL)
    ros.wait()
    killed = time.monotonic()
    age = httpx.get(ROBOT + "/health").json()["drive"]["ros_post_age_s"]
    p0 = prev = pose()
    last_move = killed
    while time.monotonic() - killed < 2.0:
        time.sleep(0.01)
        cur = pose()
        if cur != prev:
            last_move, prev = time.monotonic(), cur
    h = httpx.get(ROBOT + "/health").json()
    print(json.dumps({
        "run": i, "mode": "standing",
        "post_age_at_kill_s": age,
        "last_motion_after_kill_s": round(last_move - killed, 3),
        "last_motion_after_last_post_s": round(last_move - killed + age, 3),
        "moved_after_kill_m": round(math.hypot(prev[0] - p0[0], prev[1] - p0[1]), 3),
        "ros_unavailable_count": h.get("refusal_counts", {}).get("ros_unavailable", 0),
        "last_stop_reason": (h.get("watchdog") or {}).get("last_stop_reason") or h.get("last_stop_reason"),
    }), flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--ros"]:
        ros_standin()
    else:
        args = [a for a in sys.argv[1:] if a != "--standing"]
        for i in range(int(args[0]) if args else 1):
            one_run(i, standing="--standing" in sys.argv)
