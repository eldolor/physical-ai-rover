# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.236.A criterion 6's live stack and probe (the section file's "A: the
desktop half"). Run under the desktop lock, exclusive, from a worktree after
`eval "$(python tools/plan_section.py env 3.236)"`:

    PICAR_ROS_NETWORK=host ROS_IMAGE=vision-picar-ros:plan-3.236 \
        python evaluations/scan-stamp-3236/live.py up|down [tag]
    python evaluations/scan-stamp-3236/live.py probe 60 OUT.json

`up` starts the split body, two sensor programs, the fake lidar, the robot
server (ROBOT_DRIVE=ros, WORLD_MODE=ros), the brain and the ROS container,
as 3.42's recipe; `down` keeps the container's log beside this file."""
import json
import os
import statistics
import subprocess
import sys
import time

import httpx

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
E = os.environ
P = {k: int(E[k]) for k in ("PICAR_ROBOT_PORT", "PICAR_BRAIN_PORT", "PICAR_BODY_PORT",
                            "PICAR_SENSOR_PORT", "PICAR_SENSOR2_PORT", "PICAR_BRIDGE_PORT")}
C = E["PICAR_ROS_CONTAINER"]
IMAGE = E.get("ROS_IMAGE", "vision-picar-ros:plan-3.236")
LINK = "/tmp/picar-lidar-3236"
RUN = "/tmp/scan3236-run"
PIDS = os.path.join(RUN, "pids")


def env():
    e = {k: v for k, v in E.items() if k not in ("APP_SHARED_SECRET", "LOCAL_SECRET")}
    e.update(SIM_MAP="scaled_house", ROBOT_MODE="hardware", SIM_MOTOR_BOARD="fake",
             SIM_BOARD_FIRMWARE="fork", ROBOT_DRIVE="ros", WORLD_MODE="ros", SIM_LIDAR="fake",
             ROBOT_LIDAR=LINK, SIM_BODY_URL=f"http://127.0.0.1:{P['PICAR_BODY_PORT']}",
             SIM_SENSORS_URL=f"http://127.0.0.1:{P['PICAR_SENSOR_PORT']},"
                             f"http://127.0.0.1:{P['PICAR_SENSOR2_PORT']}",
             SIM_BODY_SHM="picar_sim_3236", ROS_BRIDGE_URL=f"http://127.0.0.1:{P['PICAR_BRIDGE_PORT']}",
             PICAR_LOG_LEVEL="WARNING", PICAR_INSECURE="1",
             PICAR_ROBOT_URL=f"http://127.0.0.1:{P['PICAR_ROBOT_PORT']}",
             PICAR_BRAIN_URL=f"http://127.0.0.1:{P['PICAR_BRAIN_PORT']}",
             PICAR_BRIDGE_URL=f"http://127.0.0.1:{P['PICAR_BRIDGE_PORT']}")
    return e


def up():
    os.makedirs(RUN, exist_ok=True)
    e = env()
    pids = []

    def start(name, args, extra=None):
        pe = dict(e, **(extra or {}))
        pr = subprocess.Popen([sys.executable] + args, cwd=ROOT, env=pe,
                              stdout=open(f"{RUN}/{name}.log", "w"), stderr=subprocess.STDOUT)
        pids.append(pr.pid)
        json.dump(pids, open(PIDS, "w"))
        time.sleep(3 if args[1] == "uvicorn" else 0.5)

    tail = ["--host", "127.0.0.1", "--log-level", "warning"]
    start("body", ["-m", "uvicorn", "sim.body_server:app", "--port", str(P["PICAR_BODY_PORT"])] + tail)
    start("sensor1", ["-m", "uvicorn", "sim.sensor_server:app", "--port", str(P["PICAR_SENSOR_PORT"])] + tail)
    start("sensor2", ["-m", "uvicorn", "sim.sensor_server:app", "--port", str(P["PICAR_SENSOR2_PORT"])] + tail)
    if os.path.exists(LINK):
        os.remove(LINK)
    start("lidar", ["-m", "sim.fake_lidar", "--link", LINK])
    for _ in range(50):
        if os.path.exists(LINK):
            break
        time.sleep(0.1)
    start("robot", ["-m", "uvicorn", "robot.server:app", "--port", str(P["PICAR_ROBOT_PORT"])] + tail)
    start("brain", ["-m", "uvicorn", "control.brain_server:app", "--port", str(P["PICAR_BRAIN_PORT"])] + tail,
          {"ROBOT_URL": e["PICAR_ROBOT_URL"]})
    subprocess.run(["docker", "rm", "-f", C], capture_output=True)
    subprocess.run(["docker", "run", "-d", "--name", C, "--network", "host", "-v", "picar-maps:/maps",
                    "-e", f"BRIDGE_PORT={P['PICAR_BRIDGE_PORT']}", "-e", "BRIDGE_HOST=127.0.0.1",
                    "-e", f"ROBOT_URL={e['PICAR_ROBOT_URL']}", "-e", f"BRAIN_URL={e['PICAR_BRAIN_URL']}",
                    "-e", f"ROS_DOMAIN_ID={E['ROS_DOMAIN_ID']}", IMAGE, "ros2", "launch",
                    "picar_bringup", "picar.launch.py"], check=True, capture_output=True)
    robot = httpx.Client(base_url=e["PICAR_ROBOT_URL"], timeout=30)
    end = time.time() + 150
    while time.time() < end:
        try:
            if robot.get("/health").json()["drive"]["ros_up"] and robot.get("/world/map").json().get("usable"):
                print("stack up", flush=True)
                return
        except Exception:  # noqa: BLE001
            pass
        time.sleep(2)
    raise SystemExit("stack did not come up")


def down(tag="run"):
    out = E.get("SCAN3236_OUT", HERE)
    with open(f"{out}/ros-container-{tag}.log", "w") as f:
        subprocess.run(["docker", "logs", C], stdout=f, stderr=subprocess.STDOUT)
    subprocess.run(["docker", "rm", "-f", C], capture_output=True)
    try:
        pids = json.load(open(PIDS))
    except OSError:
        pids = []
    for sig in ("-TERM", "-KILL"):
        for pid in pids:
            subprocess.run(["kill", sig, str(pid)], capture_output=True)
        time.sleep(2)
    for path in (LINK, PIDS):
        if os.path.exists(path):
            os.remove(path)
    print("stack down", flush=True)


def pct(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(round(q * (len(v) - 1))))]


def probe(dur, out):
    bridge = httpx.Client(base_url=E["PICAR_BRIDGE_URL"], timeout=10)
    h0 = bridge.get("/health").json()
    r = subprocess.run(["docker", "exec", "-i", C, "bash", "-lc",
                        f"source /opt/ros/humble/setup.bash && python3 - {dur}"],
                       stdin=open(os.path.join(HERE, "ros_scan_probe.py")),
                       capture_output=True, text=True, timeout=dur + 90)
    h1 = bridge.get("/health").json()
    rows = json.loads(r.stdout.strip().splitlines()[-1])["rows"]
    age = [(n - s) * 1000 for n, s in rows]
    stamps = [s for _, s in rows]
    gaps = [(b - a) * 1000 for a, b in zip(stamps, stamps[1:])]
    res = {"messages": len(rows), "age_ms_min_med_p95_max": [min(age), statistics.median(age), pct(age, .95), max(age)],
           "outside_0_250": sum(1 for a in age if not 0 <= a <= 250),
           "distinct_stamps": len(set(stamps)),
           "gap_ms_median": statistics.median(gaps) if gaps else None,
           "gap_ms_p5_p95": [pct(gaps, .05), pct(gaps, .95)] if gaps else None,
           "scans_published_delta": h1["scans_published"] - h0["scans_published"],
           "scans_repeated_delta": h1["scans_repeated"] - h0["scans_repeated"],
           "load1": os.getloadavg()[0], "dur_s": dur}
    json.dump(dict(res, rows=rows), open(out, "w"))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    {"up": up, "down": lambda: down(*sys.argv[2:3]),
     "probe": lambda: probe(float(sys.argv[2]), sys.argv[3])}[sys.argv[1]]()
