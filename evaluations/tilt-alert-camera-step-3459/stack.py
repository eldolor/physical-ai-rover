# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.459.A: the real robot server under `served.py`, over the fake motor board, the body and the sensors, each a
program of its own. `drive`: `direct`; `ros` (3.452's stub bridge and a stand-in for the wheel plugin, both from
`evaluations/twin-ux-3399/AD`); `fallback` (`ros` with no plugin, so a person drives by the direct fallback);
`sim` (the plain simulator in the robot server's own process, no board)."""
import importlib.util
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
AD = REPO / "evaluations/twin-ux-3399/AD"
now = time.monotonic


def load(name):
    spec = importlib.util.spec_from_file_location(name, AD / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


probe = load("probe")
foreign = load("foreign")
free_port = probe.fault.free_port


class Stack:
    _actuator = foreign.Stack._actuator

    def __init__(self, drive="direct", dps=270.0, bridge=None, **env):
        self.procs, self.done, self.bridge = [], threading.Event(), (bridge or foreign.Bridge)()
        self.shm, self.log = f"p3459_{uuid.uuid4().hex[:8]}", tempfile.TemporaryFile("w+")
        self.dir = tempfile.TemporaryDirectory()
        drop = ("PICAR_", "ROBOT_", "ROS_", "SIM_", "WORLD_", "APP_SHARED", "ANTHROPIC", "VISION_")
        base = {k: v for k, v in os.environ.items() if not k.startswith(drop)}
        base.update(ROBOT_STOP_FILE="off", SIM_MAP="scaled_house", PYTHONPATH=str(REPO), APP_SHARED_SECRET=probe.CODE,
                    SIM_BODY_SHM=self.shm, RECORDINGS_DIR=self.dir.name, INTERVENTION_DIR=self.dir.name, SERVO_DPS=str(dps), **env)
        try:
            plain = drive == "sim"
            self.base = base
            self.body = None if plain else self._start("slow_body:app", base)
            sensors = None if plain else self._start("sim.sensor_server:app", base)
            self.robot = self._start("served:app", {**base, "ROBOT_MODE": "sim", "ROBOT_DRIVE": "direct", "WORLD_MODE": "none"} if plain else {
                **base, "ROBOT_MODE": "hardware", "SIM_MOTOR_BOARD": "fake", "SIM_BODY_URL": self.body, "SIM_SENSORS_URL": sensors,
                "ROBOT_DRIVE": "direct" if drive == "direct" else "ros", "WORLD_MODE": "none" if drive == "direct" and not bridge else "ros",
                "ROS_BRIDGE_URL": f"http://127.0.0.1:{self.bridge.server.server_port}"})
            w = self.http("twin-dpad").get("/wheels").json()
            if drive == "ros":
                threading.Thread(target=self._actuator, args=(w["wheel_radius_m"], w["track_width_m"]), daemon=True).start()
            self.r = w["wheel_radius_m"]
            time.sleep(1.0)
        except BaseException:
            self.close()
            raise

    def http(self, driver):
        return httpx.Client(base_url=self.robot, timeout=30, headers={"x-app-secret": probe.CODE, "x-driver": driver})

    def _start(self, target, env, cwd=REPO):
        port = free_port()
        p = subprocess.Popen([sys.executable, "-m", "uvicorn", target, "--app-dir", str(HERE), "--host", "127.0.0.1", "--port", str(port),
                              "--log-level", "warning"], cwd=cwd, env=env, stderr=self.log, stdout=self.log, text=True)
        self.procs.append(p)
        url, end = f"http://127.0.0.1:{port}", now() + 90
        while now() < end and p.poll() is None:
            try:
                if httpx.get(url + "/health", timeout=2).status_code < 500:
                    return url
            except httpx.HTTPError:
                time.sleep(0.05)
        self.log.seek(0)
        raise RuntimeError(f"{target} never answered: {self.log.read()[-1500:]}")

    def close(self):
        self.done.set()
        self.bridge.over.set()
        for p in self.procs:
            p.kill()
            p.wait()
        Path("/dev/shm", self.shm).unlink(missing_ok=True)
        self.bridge.server.shutdown()
