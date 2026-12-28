"""3.446.B bar 14: missions on the local stack, through the brain's HTTP API. The robot
server and the brain server of the tree this is run from, on section 3.446's ports; the
simulated house; the rule-based `frontier` policy (no model, no paid call); no ROS.

    eval "$(python tools/plan_section.py env)"
    python evaluations/sim-depth-bumper-3446/live.py [house] [steps]

Two starts (the house's own, and turned 90 deg clockwise) at the 5 and the 20 cm stop, fresh
servers for each. `sim.realtime` is on in the copied config, so a move takes its time and
the ground truth between two reads is on its way. Contact: the chassis' gap to the nearest
occupied square is 0 at any read of `GET /world/truth`.
"""
import json
import logging
import math
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import candidate
import httpx

logging.disable(logging.CRITICAL)
from sim.maps import build_world  # noqa: E402
from tests import footprint_sweep as fs  # noqa: E402

ROBOT, BRAIN = int(os.environ["PICAR_ROBOT_PORT"]), int(os.environ["PICAR_BRAIN_PORT"])
HOUSE, STEPS = (sys.argv[1:] or ["scaled_house"])[0], int((sys.argv[2:] or [120])[0])
CLEAN = ("found", "out_of_budget", "exhausted", "blocked")
LIMIT_S = 900


def gap_cm(w, x_m, y_m, heading_deg):
    w.x, w.y, w.theta = x_m / 0.3, y_m / 0.3, math.radians(heading_deg - 90.0)
    return fs.truth(w)[1]


def config(folder, stop):
    """config/robot.yaml with both stop distances at `stop` and real-time verbs."""
    text = Path("config/robot.yaml").read_text()
    text, stops = re.subn(r"(?m)^(  min_distance_cm:) [\d.]+", rf"\1 {stop:g}", text)
    text, real = re.subn(r"(?m)^  realtime: false", "  realtime: true", text)
    assert (stops, real) == (2, 1), (stops, real)
    path = Path(folder) / "robot.yaml"
    path.write_text(text)
    return str(path)


def wait_up(client, procs):
    for _ in range(300):
        for p in procs:
            if p.poll() is not None:
                raise RuntimeError(f"a server ended with {p.returncode}")
        try:
            if client.get("/health").status_code == 200:
                return
        except httpx.TransportError:
            pass
        time.sleep(0.1)
    raise RuntimeError("a server did not come up")


def ports_free():
    for port in (ROBOT, BRAIN):
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", port))         # raises if another server still holds it


def mission(stop, turn):
    ports_free()
    w = build_world(HOUSE)
    with tempfile.TemporaryDirectory() as d:
        env = {k: v for k, v in os.environ.items()
               if k not in ("APP_SHARED_SECRET", "LOCAL_SECRET", "PICAR_3446") and not k.startswith("SIM_")}
        env.update(ROBOT_CONFIG_PATH=config(d, stop), SIM_MAP=HOUSE, SIM_START_TURN_DEG=str(turn),
                   ROBOT_MODE="sim", WORLD_MODE="sim", ROBOT_DRIVE="direct", ROBOT_URL=f"http://127.0.0.1:{ROBOT}")
        logs, procs = open(Path(d) / "log", "w+"), []
        try:
            for app, port in (("robot.server:app", ROBOT), ("control.brain_server:app", BRAIN)):
                procs.append(subprocess.Popen(
                    [sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port),
                     "--log-level", "warning"], env=env, stdout=logs, stderr=subprocess.STDOUT))
            with httpx.Client(base_url=f"http://127.0.0.1:{ROBOT}", timeout=10) as robot, \
                    httpx.Client(base_url=f"http://127.0.0.1:{BRAIN}", timeout=30) as brain:
                wait_up(robot, procs)
                wait_up(brain, procs)
                r = brain.post("/mission/start", json={"target_object": "red backpack", "policy": "frontier",
                                                       "max_steps": STEPS, "record": False})
                r.raise_for_status()
                t0, least, reads, gaps, last, path = time.time(), math.inf, 0, [], None, 0.0
                status, asked = {"running": True}, 0.0
                while time.time() - t0 < LIMIT_S:
                    t = time.time()
                    p = robot.get("/world/truth").json()
                    gaps.append(t if not gaps else t - tick)
                    tick, reads = t, reads + 1
                    least = min(least, gap_cm(w, p["x_m"], p["y_m"], p["heading_deg"]))
                    if last:
                        path += math.hypot(p["x_m"] - last["x_m"], p["y_m"] - last["y_m"])
                    last = p
                    if t - asked > 0.5:
                        status, asked = brain.get("/mission/status").json(), t
                        if not status["running"] and status["outcome"] not in ("idle", "running"):
                            break
                    time.sleep(max(0.0, 0.05 - (time.time() - t)))
        finally:
            for p in procs:
                p.terminate()
            for p in procs:
                p.wait(timeout=20)
            logs.seek(0)
            errors = [line for line in logs.read().splitlines() if "Traceback" in line or " ERROR " in line]
            logs.close()
    rate = reads / (time.time() - t0)
    return {"house": HOUSE, "stop_cm": stop, "turn_deg": turn, "outcome": status.get("outcome"),
            "end_reason": status.get("end_reason"), "path_m": round(path, 3), "least_gap_cm": round(least, 3),
            "end": [round(last[k], 3) for k in ("x_m", "y_m", "heading_deg")], "reads": reads,
            "reads_per_s": round(rate, 1), "longest_wait_s": round(max(gaps[1:]), 3), "server_errors": errors[:5],
            "clean": status.get("outcome") in CLEAN and not errors, "contact": least <= 0.0}


if __name__ == "__main__":
    w = build_world(HOUSE)
    # The check itself: against a wall it must say contact, and at the start not.
    wall = next((x, y) for y, row in enumerate(w.layout) for x, c in enumerate(row) if c == "#" and 0 < x < len(row) - 1)
    assert gap_cm(w, (wall[0] + .5) * .3, (wall[1] + 1.2) * .3, 0.0) == 0.0, "the contact check is blind"
    w = build_world(HOUSE)
    assert gap_cm(w, w.x * .3, w.y * .3, w.heading_deg) > 0.0
    rows = [mission(stop, turn) for stop in (5.0, 20.0) for turn in (0, 90)]
    for r in rows:
        print(json.dumps(r))
    candidate.keep(f"live-{HOUSE}", rows)
