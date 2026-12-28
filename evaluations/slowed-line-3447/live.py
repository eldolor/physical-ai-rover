# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
Bar 12: the real robot server, on the wall clock. Run it alone: it is a timing.

    python evaluations/slowed-line-3447/live.py <out.json> [runs]

* `held`: a command at 0.3 m/s sent every 0.3 s until it stops, ahead and
  astern, `runs` (3) each; what the vet reads then; and whether a new
  0.05 m/s command moves from there.
* `mission`: one find mission started through the brain's HTTP API, the
  robot server a program of its own, the chassis' true gap sampled all along.

3.422's criteria 1 and 3 are the third part of the bar, three times each:
`pytest tests/test_wheels_command.py -k "criterion_1_a_standing or criterion_3"`.
The server runs the checked-out code: check out the fix's commit first.
"""
import json
import math
import subprocess
import sys
import time
from pathlib import Path

import common
from common import ROOT, verdict

import httpx                                                  # noqa: E402
from fastapi.testclient import TestClient                     # noqa: E402

import robot.server as server                                 # noqa: E402
from sim.mock_robot import WHEEL_RADIUS_M                     # noqa: E402
from tests import footprint_sweep as fs                       # noqa: E402
from tests.ports import free_port                             # noqa: E402

READS_CM = 17.9
HEADERS = {"x-driver": "ros"}


def held(d):
    """From the starter house's start: the wall ahead (facing north) and the
    one astern are both about 32 cm off."""
    built, real = {}, server.get_robot

    def keep(*a, **kw):
        built["robot"] = real(*a, **kw)
        return built["robot"]
    server.get_robot = keep
    try:
        app = server.create_app()
    finally:
        server.get_robot = real
    with TestClient(app) as c:
        world, safety = built["robot"].world, app.state.safety

        def post(v):
            w = v / WHEEL_RADIUS_M
            return c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w}, headers=HEADERS).json()

        def read():
            return (safety.forward_clearance() if d > 0 else safety.reverse_clearance())[0]
        if d > 0:
            c.post("/action", json={"action": "LEFT", "angle": 90}, headers={"x-driver": "twin-dpad"})
            time.sleep(1.2)                       # the D-pad's authority lapses
        began, x, y = read(), world.x, world.y
        for _ in range(10):
            post(d * 0.3)
            time.sleep(0.3)
        got = {"d": d, "began_cm": began, "reads_cm": read(), "room_cm": round(fs.truth(world, d)[0], 2),
               "moved_cm": round(math.hypot(world.x - x, world.y - y) * fs.CELL_CM, 2)}
        x, y = world.x, world.y
        for _ in range(3):
            post(d * 0.05)
            time.sleep(0.3)
        got["slow_moved_cm"] = round(math.hypot(world.x - x, world.y - y) * fs.CELL_CM, 2)
        post(0.0)
        return got


def _serve(app, port, **env):
    import os
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port),
                             "--log-level", "warning"], cwd=ROOT, env={**os.environ, **env})
    url = f"http://127.0.0.1:{port}"
    end = time.monotonic() + 60
    while time.monotonic() < end:
        try:
            if httpx.get(f"{url}/health", timeout=0.5).status_code == 200:
                return proc, url
        except httpx.HTTPError:
            time.sleep(0.1)
    proc.terminate()
    raise RuntimeError(f"{app} never came up")


def mission():
    from sim.maps import build_world
    house = "scaled_house"
    world, procs = build_world(house), []
    try:
        proc, robot = _serve("robot.server:app", free_port(), SIM_MAP=house)
        procs.append(proc)
        proc, brain = _serve("control.brain_server:app", free_port(), ROBOT_URL=robot, SIM_MAP=house)
        procs.append(proc)
        r = httpx.post(f"{brain}/mission/start", timeout=30, json={
            "target_object": "red backpack", "policy": "frontier", "max_steps": 150, "mission_time_limit_s": 240})
        if r.status_code != 200:
            raise RuntimeError(f"mission/start: {r.status_code} {r.text}")
        gap, contacts, samples, moved, last = math.inf, 0, 0, 0.0, None
        while True:
            t = httpx.get(f"{robot}/world/truth", timeout=5).json()
            world.x, world.y = t["x_m"] / 0.3, t["y_m"] / 0.3
            world.theta = math.radians(t["heading_deg"]) - math.pi / 2
            g = fs.truth(world)[1]
            gap, contacts, samples = min(gap, g), contacts + (g < 1.0), samples + 1
            if last:
                moved += math.hypot(world.x - last[0], world.y - last[1]) * 0.3
            last = (world.x, world.y)
            status = httpx.get(f"{brain}/mission/status", timeout=10).json()
            if not status["running"]:
                break
            time.sleep(0.05)
        return {"outcome": status.get("outcome"), "steps": status.get("step"), "samples": samples,
                "contacts": contacts, "min_gap_cm": round(gap, 2), "moved_m": round(moved, 2)}
    finally:
        for p in procs:
            p.terminate()
            p.wait(timeout=15)


if __name__ == "__main__":
    # It has no seed: it is the counted run at 3 runs, on the fix's commit.
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    full = n == 3 and common.sha("fix") != "worktree"
    common.check_arms(common.COUNTED_SEED if full else 0)
    if full and (ROOT / "robot/safety.py").read_text() != common.source("fix"):
        raise SystemExit("robot/safety.py is not the fix's: check that commit out")
    common.size(common.COUNTED_SEED if full else 0, full)
    out = {"at": common._git("rev-parse", "--short=9", "HEAD").strip(), "fix": common.sha("fix"), "counted": full,
           "held": [held(d) for d in (1, -1) for _ in range(n)], "mission": mission()}
    Path(sys.argv[1]).write_text(json.dumps(out, indent=1) + "\n")
    ok = [verdict(12, f"held 0.3 m/s {'ahead' if r['d'] > 0 else 'astern'}",
                  r["reads_cm"] >= READS_CM and r["moved_cm"] > 1 and r["slow_moved_cm"] > 0.5, r) for r in out["held"]]
    m = out["mission"]
    ok.append(verdict(12, "one mission through the brain", m["contacts"] == 0 and m["moved_m"] > 1, m))
    sys.exit(not all(ok))
