# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.452, part 1: how long a mission's nav2 goal keeps its lease after the mission ended.

    python evaluations/goal-lease-3452/fault.py ROWS.jsonl [--only a,b] [--lanes 5]

A trial to find the fault, uncounted. Each case has a real robot server of its own
(`robot.server:app` under uvicorn, `mode: sim`, `WORLD_MODE=ros`, the real `RosWorld` with
its 2 s timeout) over a stub ROS bridge, and the mission's real navigator gate over the real
`RemoteNavigator`, all over HTTP. The stub misbehaves from the mission's end on.
nav2's plugin is played by a thread that posts `/wheels` as `ros` at 20 Hz while the goal is
live at the bridge, a turn on the spot. The brain's own `/stop` goes out beside the end, as in
`MissionRunner._end()`.

Every time in a row is seconds after the mission's end.
"""
import argparse
import json
import math
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from control import mission_runner as mr  # noqa: E402
from control.brain_config import load_brain_config  # noqa: E402
from control.remote_navigator import RemoteNavigator  # noqa: E402

ALL = ("GET /goal", "POST /goal", "DELETE /goal", "GET /slam/pose", "POST /nav/keepout")
# case: (what the bridge does to which routes, the extras, seconds watched)
#   hang      takes the request and never answers
#   slow S    acts and answers S seconds late
#   drip      acts at once, then answers one byte a second
CASES = {
    "normal": ({}, (), 4),
    "a-hang": (dict.fromkeys(ALL, "hang"), (), 8),
    "a-hang-cancel": ({"DELETE /goal": "hang"}, (), 8),
    "a-hang-marks": (dict.fromkeys(ALL, "hang"), ("marks",), 10),
    "a-slow": (dict.fromkeys(ALL, 1.8), (), 10),
    "a-slow-marks": (dict.fromkeys(ALL, 1.8), ("marks",), 14),
    # spot_lock: the mission's own hazard post holds it over the bridge as the marks are cleared
    "c-spot-lock": (dict.fromkeys(ALL, "hang"), ("marks", "hazards"), 12),
    # goal_stop_lock: the ending loop of an earlier navigator's goal holds it as this mission's
    # goal is posted, and the mission ends with that post on its way
    "c-goal-lock": (dict.fromkeys(ALL, 1.8), ("earlier", "inflight"), 20),
    "b-drip-read": ({"GET /goal": "drip"}, (), 16),
    "b-drip-cancel": ({"DELETE /goal": "drip"}, (), 16),
    "b-drip-all-marks": (dict.fromkeys(ALL, "drip"), ("marks",), 26),
    "d-pool-60": (dict.fromkeys(ALL, "hang"), ("pool60",), 16),
    "d-pool-240": (dict.fromkeys(ALL, "hang"), ("pool240",), 26),
    "e-late-accept": ({"POST /goal": 1.8}, ("inflight",), 10),
    "e-lost-answer": ({"POST /goal": "drip14"}, ("inflight",), 22),
}


# Bar 10's case: a brain process of its own, killed 0.3 s after its goal post went out.
CASES["killed"] = ({"POST /goal": 1.8}, ("killed",), 13)
BRAIN = """
import sys
from control import mission_runner as mr
from control.remote_navigator import RemoteNavigator
gate = mr._GatedNavigator(RemoteNavigator(sys.argv[1]), lambda: True)
print("posting", flush=True)
gate.set_goal(1.0, 1.0)
sys.stdin.read()
"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Bridge:
    def __init__(self):
        self.goal, self.n, self.faults, self.over = None, 0, {}, threading.Event()
        self.posting = None
        self.lock = threading.Lock()
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _any(self):
                body = self.rfile.read(int(self.headers.get("content-length") or 0))
                route = f"{self.command} {self.path.split('?')[0]}"
                fault = outer.faults.get(route)
                if route == "POST /goal":
                    outer.posting = time.monotonic()
                try:
                    if fault == "hang":
                        outer.over.wait(120)
                        self.close_connection = True
                        return
                    if isinstance(fault, float):
                        outer.over.wait(fault)
                    data = json.dumps(outer.act(route, body)).encode()
                    self.send_response(200)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(data)))
                    self.end_headers()
                    if isinstance(fault, str):
                        # drip14: the whole answer takes 14 s; drip: a byte a second
                        gap = float(fault[4:]) / len(data) if fault != "drip" else 1.0
                        for i in range(len(data)):
                            outer.over.wait(gap)
                            self.wfile.write(data[i:i + 1])
                            self.wfile.flush()
                    else:
                        self.wfile.write(data)
                except OSError:
                    self.close_connection = True
            do_GET = do_POST = do_PUT = do_DELETE = _any

            def log_message(self, *_a):
                pass

        class S(ThreadingHTTPServer):
            daemon_threads, request_queue_size = True, 256
        self.server = S(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def act(self, route, body):
        with self.lock:
            if route == "GET /slam/pose":
                at = {"x_m": 0.0, "y_m": 0.0, "yaw_rad": 0.0}
                return {"session": "s1", "map": at, "odom": at, "start_truth": None}
            if route == "POST /goal":
                self.n += 1
                self.goal = {**json.loads(body), "state": "active", "goal_id": f"g{self.n}"}
                return {"state": "pending", "goal_id": f"g{self.n}"}
            if route == "DELETE /goal":
                live, self.goal = self.goal is not None, None
                return {"cancelled": live}
            if route == "GET /goal":
                return {"session": "s1", "goal": self.goal, "plan": []}
            return {}


def killed(case, bridge, url, side, faults, watch):
    """Times are seconds after the bridge took the goal."""
    bridge.faults = dict(faults)
    brain = subprocess.Popen([sys.executable, "-c", BRAIN, url], cwd=REPO, text=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert brain.stdout.readline().strip() == "posting"
        t = time.monotonic()
        while bridge.posting is None:
            assert time.monotonic() - t < 10, "the goal post never reached the bridge"
            time.sleep(0.005)
        time.sleep(0.3)
    finally:
        brain.kill()
        brain.wait()
    dead, taken, last = time.monotonic(), None, None
    while time.monotonic() - dead < watch:
        if bridge.goal is not None:
            taken = taken or time.monotonic()
            got = side.post("/wheels", json={"left_rad_s": -1.0, "right_rad_s": 1.0},
                            headers={"x-driver": "ros"}).json().get("applied") or {}
            if any(abs(v or 0) > 0 for v in got.values() if isinstance(v, (int, float))):
                last = time.monotonic()
        time.sleep(0.05)
    assert taken is not None, "the bridge never took the goal"
    h = side.get("/health").json()
    return {"case": case, "taken_after_kill_s": round(taken - dead, 2),
            "last_drive_s": None if last is None else round(last - taken, 2),
            "goal_live_at_watch_end": bridge.goal is not None,
            "watched_s": round(time.monotonic() - taken, 1), "lapses": h["goal_lease"]["lapses"],
            "latched": h["autonomy_latch"], "counted": False}


def run(case):
    faults, extras, watch = CASES[case]
    bridge, port = Bridge(), free_port()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PICAR_", "ROBOT_", "ROS_", "SIM_", "WORLD_")) and k != "APP_SHARED_SECRET"}
    env.update(ROBOT_MODE="sim", WORLD_MODE="ros", SIM_MAP="scaled_house",
               ROS_BRIDGE_URL=f"http://127.0.0.1:{bridge.server.server_port}")
    log = tempfile.TemporaryFile("w+")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "robot.server:app", "--host", "127.0.0.1",
                             "--port", str(port)], cwd=REPO, env=env, stdout=log, stderr=log)
    url = f"http://127.0.0.1:{port}"
    done = threading.Event()
    try:
        side = httpx.Client(base_url=url, timeout=30, limits=httpx.Limits(max_connections=400))
        for _ in range(300):
            try:
                if side.get("/health").status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        else:
            raise RuntimeError("the robot server never answered")
        if "killed" in extras:
            return killed(case, bridge, url, side, faults, watch)
        events, drives, running = [], [], [True]
        nav = RemoteNavigator(url, timeout=load_brain_config()["request_timeout_s"])

        def heard(r):
            r.read()
            events.append((time.monotonic(), r.request.method, r.request.url.path, r.status_code, r.json()))
        nav._client.event_hooks["response"].append(heard)
        gate = mr._GatedNavigator(nav, lambda: running[0])
        first = gate.set_goal(1.0, 1.0)
        assert first["accepted"] and first["leased"], first

        def plugin():
            c = httpx.Client(base_url=url, timeout=5)
            while not done.is_set():
                if bridge.goal is not None:
                    try:
                        got = c.post("/wheels", json={"left_rad_s": -1.0, "right_rad_s": 1.0},
                                     headers={"x-driver": "ros"}).json().get("applied") or {}
                        if any(abs(v or 0) > 0 for v in got.values() if isinstance(v, (int, float))):
                            drives.append(time.monotonic())
                    except httpx.HTTPError:
                        pass
                done.wait(0.05)
        threading.Thread(target=plugin, daemon=True).start()
        if "marks" in extras:
            r = side.put("/world/hazards", json={"map_id": None, "spots": [
                {"x_m": 3.0, "y_m": 3.0, "r_m": 0.1, "ttl_s": 300}]}).json()
            assert r["accepted"], r
        time.sleep(1.0)
        assert drives, "the goal never drove"
        bridge.faults = dict(faults)
        load = next((int(x[4:]) for x in extras if x.startswith("pool")), 0)

        def poll():
            while not done.is_set():
                try:
                    side.get("/world/pose")
                except httpx.HTTPError:
                    pass
        for _ in range(load):
            threading.Thread(target=poll, daemon=True).start()
        if load:
            time.sleep(1.0)
        if "hazards" in extras:
            threading.Thread(target=lambda: side.put("/world/hazards", json={"map_id": None, "spots": [
                {"x_m": 3.0, "y_m": 3.0, "r_m": 0.1, "ttl_s": 300}]}), daemon=True).start()
            time.sleep(0.2)     # its pose read gives up at 2 s, and then it holds spot_lock
        late = {}
        if "earlier" in extras:     # that goal's navigator is done: the ending loop starts
            nav.stop_heartbeat()
            time.sleep(0.3)
            events.clear()
            nav = RemoteNavigator(url, timeout=load_brain_config()["request_timeout_s"])
            nav._client.event_hooks["response"].append(heard)
            gate = mr._GatedNavigator(nav, lambda: running[0])

        def second():
            try:
                late["reply"] = gate.set_goal(2.0, 1.0)
            except Exception as e:  # noqa: BLE001
                late["reply"] = type(e).__name__
            late["at"] = time.monotonic()
        if "inflight" in extras:
            threading.Thread(target=second, daemon=True).start()
            time.sleep(0.3)
        t0 = time.monotonic()
        running[0] = False
        end = threading.Thread(target=gate.end, daemon=True)
        end.start()
        threading.Thread(target=lambda: side.post("/stop", headers={"x-driver": "brain"}), daemon=True).start()
        live_at_release = None
        while time.monotonic() - t0 < watch:
            if live_at_release is None and any(e[1] == "DELETE" and "heartbeat" in e[2] for e in list(events)):
                live_at_release = bridge.goal is not None
            time.sleep(0.01)
        live_end = bridge.goal is not None
        last_drive = max((d - t0 for d in drives), default=None)
        done.set()
        bridge.faults = {}
        bridge.over.set()
        beats = [e[0] - t0 for e in events if e[1] == "POST" and "heartbeat" in e[2] and e[3] == 200 and e[0] > t0]
        rel = [(e[0] - t0, e[4].get("released")) for e in events if e[1] == "DELETE" and "heartbeat" in e[2]]
        h = side.get("/health").json()

        def r2(v):
            return None if v is None or not math.isfinite(v) else round(v, 2)
        return {"case": case, "last_beat_s": r2(max(beats)) if beats else None, "beats_after": len(beats),
                "release_s": r2(rel[0][0]) if rel else None, "released_a_lease": rel[0][1] if rel else None,
                "goal_live_at_release": live_at_release, "last_drive_s": r2(last_drive),
                "goal_live_at_watch_end": live_end, "watched_s": watch,
                "second_goal": late.get("reply"), "second_goal_answer_s": r2(late["at"] - t0) if late.get("at") else None,
                "lapses": h["goal_lease"]["lapses"], "latched": h["autonomy_latch"],
                "counted": False}
    except Exception as e:  # noqa: BLE001 -- a void row says why
        log.seek(0)
        return {"case": case, "void": f"{type(e).__name__}: {e}", "log": log.read()[-600:]}
    finally:
        done.set()
        bridge.over.set()
        proc.kill()
        proc.wait()
        bridge.server.shutdown()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("rows")
    p.add_argument("--only")
    p.add_argument("--lanes", type=int, default=5)
    a = p.parse_args()
    names = a.only.split(",") if a.only else sorted(CASES, key=lambda c: -CASES[c][2])
    with ThreadPoolExecutor(a.lanes) as pool, open(a.rows, "a") as out:
        for row in pool.map(run, names):
            out.write(json.dumps(row) + "\n")
            out.flush()
            print(json.dumps(row), flush=True)
