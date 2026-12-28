# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.J: the robot server's CPU for one `GET /odometry` (simulator).

    eval "$(python tools/plan_section.py env)"
    python evaluations/twin-ux-3399/J/cost.py
"""
import os
import subprocess
import sys
import time

import httpx

PORT, READS, H = os.environ["PICAR_ROBOT_PORT"], 2000, {"x-app-secret": "dummy-code-1234"}
URL = f"http://127.0.0.1:{PORT}"


def cpu_s(pid):
    f = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
    return (int(f[11]) + int(f[12])) / os.sysconf("SC_CLK_TCK")


server = subprocess.Popen([sys.executable, "-m", "uvicorn", "robot.server:app", "--port", PORT,
                           "--log-level", "warning"], env={**os.environ, "APP_SHARED_SECRET": H["x-app-secret"]})
try:
    with httpx.Client(headers=H) as c:
        for _ in range(100):
            try:
                c.get(URL + "/health")
                break
            except httpx.HTTPError:
                time.sleep(0.2)
        a = cpu_s(server.pid)
        time.sleep(5)
        idle = (cpu_s(server.pid) - a) / 5
        a, t = cpu_s(server.pid), time.monotonic()
        for _ in range(READS):
            c.get(URL + "/odometry").raise_for_status()
        took = time.monotonic() - t
        print(f"{READS} reads: {1000 * (cpu_s(server.pid) - a - idle * took) / READS:.2f} ms of CPU "
              f"and {1000 * took / READS:.2f} ms each; idle {100 * idle:.1f} % of a core")
finally:
    server.terminate()
    server.wait(timeout=15)
