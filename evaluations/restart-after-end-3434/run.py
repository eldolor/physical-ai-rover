# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.434.B: SIGTERM to a real uvicorn brain right after a mission's end, over a
real robot server (`mode: sim`), and what is left of the mission's record.

    python evaluations/restart-after-end-3434/run.py OUT.json [--n 5] [--lanes 3]
        [--cells grid|control|dead|hung|both|...|mid|mid-dead|...]

`grid`: map held 0/1/3 s x SIGTERM 0/0.1/0.3/0.8 s after the end reads.
`dead`/`hung`: the robot server killed/SIGSTOPped as the end reads.
`both`: both servers get SIGTERM together, as run.sh's cleanup does.
`debrief`/`saw`: no SIGTERM, the debrief timed from the mission's end, the saw's
save held 2 s in `saw`. `sawterm`: the same hold, SIGTERM as the end reads.
`mid*` (3.434.F): SIGTERM with the mission still running and the wheels turning,
the body in real time (SIM_MOTOR_BOARD=fake); MID below names the cells. What the robot server
received after the signal, when the wheels stood, and the record.
Each trial has its own two processes, ports and directories.
"""
import argparse
import concurrent.futures
import json
import os
import random
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO))
from tests.ports import free_port  # noqa: E402

EXIT_LIMIT_S = 60.0
MID_EXIT_LIMIT_S = 12.0     # past run.sh's 8 s: "did not exit in time"
MOTION = ("/action", "/wheels", "/world/goal")

# 3.434.F's cells. env: read by slow_robot.py (both holds and the slowness start
# at a flag file) and slow_brain.py; robot: what happens to the robot server just
# before the signal; conn: a request held half sent; limit: "run.sh" passes the
# brain the graceful limit run.sh's own line has (none on dev), None passes none.
# sim: the body and the map in the robot server's own process, whose moves take no
# time: the one cell with a last map to judge, and no wheels to time.
MID = {
    "mid": {},
    "mid-sim": {"sim": True},
    "mid-gate": {"env": {"GATE_HOLD_S": "1"}, "held": True},
    "mid-wire": {"env": {"WIRE_HOLD_S": "1"}, "held": True},
    "mid-wire-hung": {"env": {"WIRE_HOLD_S": "30"}, "held": True},
    "mid-conn": {"conn": True},
    "mid-conn-nolimit": {"conn": True, "limit": None},
    "mid-dead": {"robot": "dead"},
    "mid-slow": {"env": {"SLOW_S": "1"}},
    "mid-hung": {"robot": "hung"},
    "mid-write": {"env": {"RECORD_HOLD_S": "60"}},
    "mid-both": {"robot": "both"},
}


def run_sh_limit():
    """The graceful limit on the brain's own line of run.sh, as uvicorn's flags."""
    text = (REPO / "service/tunnel/run.sh").read_text().replace("\\\n", " ")
    line = next(ln for ln in text.splitlines() if "control.brain_server:app" in ln)
    got = re.search(r"--timeout-graceful-shutdown[ =](\d+)", line)
    return ["--timeout-graceful-shutdown", got.group(1)] if got else []


def listening(port):
    """Whether anything listens on 127.0.0.1:port, without connecting to it."""
    want = f"0100007F:{port:04X}"
    return any(f[1] == want and f[3] == "0A" for f in
               (ln.split() for ln in Path("/proc/net/tcp").read_text().splitlines()[1:]))


def wait_file(path, limit_s, what):
    end = time.monotonic() + limit_s
    while not path.exists():
        assert time.monotonic() < end, what
        time.sleep(0.005)


def serve(app, port, env, log, extra=()):
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port),
         "--log-level", "warning", *extra], cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT)


def up(url, proc):
    end = time.monotonic() + 60
    while time.monotonic() < end and proc.poll() is None:
        try:
            if httpx.get(url + "/health", timeout=1.0).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    raise RuntimeError(f"{url} never came up")


def rows(path):
    """(rows, whole): whole is False when a line does not parse."""
    if not path.is_file():
        return [], False
    out = []
    for line in path.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            return out, False
    return out, True


def judge(root):
    """Each of the criteria's five: whole, cut or missing."""
    got = {}
    recs = [d for d in (root / "missions").glob("*") if d.is_dir()]
    if len(recs) != 1:
        return {"record": f"{len(recs)} records"}
    rec = recs[0]
    try:
        meta = json.loads((rec / "meta.json").read_text())
        got["meta"] = "whole" if meta.get("unfinished") is False else "cut"
        got["maps_failed"] = meta.get("maps_failed")
    except (OSError, ValueError):
        meta, got["meta"] = {}, "missing"
    walk, ok = rows(rec / "walk.jsonl")
    frames = len(list(rec.glob("frame-*.jpg")))
    got["walk"] = "missing" if not walk else "whole" if ok and len(walk) == frames else "cut"
    trace, ok = rows(rec / "trace.jsonl")
    kinds = [r.get("kind") for r in trace]
    got["trace"] = ("missing" if not trace
                    else "whole" if ok and kinds and kinds[-1] == "end" else "cut")
    last_step = max((i for i, k in enumerate(kinds) if k == "step"), default=-1)
    last = [r for r in trace[last_step + 1:] if r.get("kind") == "map"]
    got["map"] = "missing"
    if last:
        try:
            json.loads((rec / last[-1]["file"]).read_text())
            got["map"] = "whole"
        except (OSError, ValueError):
            got["map"] = "cut"
    deb = list((root / "saw").rglob("debrief.json"))
    got["report"] = "missing"
    if deb:
        try:
            head = json.loads(deb[0].read_text()).get("headline") or {}
            got["report"] = "whole" if head.get("coverage") is not None else "no coverage"
        except ValueError:
            got["report"] = "cut"
    return got


def brain_env(base, root, robot_url, saw_hold_s="0"):
    return {**base, "ROBOT_URL": robot_url, "MISSION_RECORD_DIR": str(root / "missions"),
            "INTERVENTION_DIR": str(root / "int"), "INVENTORY_DIR": str(root / "inv"),
            "WHAT_I_SAW_DIR": str(root / "saw"), "SCHEDULE_DIR": str(root / "sched"),
            "INVENTORY_BUCKET": "", "METRICS_URL": "",      # nothing leaves the machine
            "EXPLORE_CHOICE_DIR": str(root / "choices"), "TIMES": str(root / "times"),
            "SAW_HOLD_S": saw_hold_s}


def json_rows(path):
    return [json.loads(ln) for ln in path.read_text().splitlines()] if path.is_file() else []


def judge_mid(root, t_sig, t_exit):
    """The robot server's own log against the signal. Times in s after it."""
    posts = [{**p, "at": p["t"] - t_sig} for p in json_rows(root / "posts") if p["ev"] == "in"]
    done = {p["n"]: p for p in json_rows(root / "posts") if p["ev"] == "out"}
    after = [p for p in posts if p["at"] >= 0]
    stops = [p for p in after if p["path"] == "/stop"]
    first = stops[0]["at"] if stops else None
    moves = [p for p in after if p["path"] in MOTION]
    late = [p for p in moves if first is not None and p["at"] > first]
    # Commands that reached the app after the first /stop, a held one included.
    held = [p for p in posts if p["path"] in MOTION and first is not None
            and p["at"] < first < p["app"] - t_sig]
    rnd = lambda x: None if x is None else round(x, 3)  # noqa: E731
    out = {"stop_after_s": rnd(first), "stops": len(stops),
           "motion_after_stop": len(late), "motion_held_past_stop": len(held),
           "held_outcomes": [done.get(p["n"], {}).get("body") for p in held + late],
           "last_motion_s": rnd(max((p["app"] - t_sig for p in moves + held), default=None)),
           "last_stop_s": rnd(stops[-1]["at"]) if stops else None}
    # Wheel spans: [began, stood], from a 5 ms sampler in the robot server.
    spans, began = [], None
    for m in json_rows(root / "motion"):
        if m["moving"]:
            began = m["t"] - t_sig
        elif began is not None:
            spans.append((began, m["t"] - t_sig))
            began = None
    out["moving_at_signal"] = any(a <= 0 < b for a, b in spans) or (began is not None and began <= 0)
    ends = [b for a, b in spans if b > 0]
    out["wheels_zero_s"] = None if began is not None else rnd(max(ends, default=0.0))
    if first is not None:
        out["moving_after_stop_s"] = rnd(sum(b - max(a, first) for a, b in spans if b > first))
    out["exit_s"] = None if t_exit is None else round(t_exit - t_sig, 2)
    return out


def trial_mid(name):
    opt = MID[name]
    root = Path(tempfile.mkdtemp(prefix="r3434f-"))
    log = open(root / "log", "w")
    ports = free_port(), free_port()
    robot_url, brain_url = (f"http://127.0.0.1:{p}" for p in ports)
    base = {k: v for k, v in os.environ.items() if not k.startswith(("PICAR_", "ROBOT_", "ROS_"))}
    base.update(PYTHONPATH=f"{REPO}:{HERE}", MAP_HOLD_S="0", RUN_DIR=str(root), **opt.get("env", {}))
    limit = run_sh_limit() if opt.get("limit", "run.sh") else []
    # The body as its own programs, in real time, as run.sh starts it (3.36).
    body_port, sensor_port = free_port(), free_port()
    if not opt.get("sim"):
        base.update(ROBOT_MODE="hardware", WORLD_MODE="none", SIM_MOTOR_BOARD="fake",
                    PICAR_INSECURE="1",         # loopback only, as tests/conftest.py's SimPrograms
                    SIM_BODY_URL=f"http://127.0.0.1:{body_port}",
                    SIM_SENSORS_URL=f"http://127.0.0.1:{sensor_port}",
                    SIM_BODY_SHM=f"r3434_{body_port}")
    robot = brain = conn = None
    sims = []
    try:
        if not opt.get("sim"):
            sims.append(serve("sim.body_server:app", body_port, base, log))
            sims.append(serve("sim.sensor_server:app", sensor_port, base, log))
        for port, proc in zip((body_port, sensor_port), sims):
            up(f"http://127.0.0.1:{port}", proc)
        robot = serve("slow_robot:app", ports[0], {**base, "SAMPLE": "1"}, log)
        up(robot_url, robot)
        brain = serve("slow_brain:app", ports[1], brain_env(base, root, robot_url), log, limit)
        up(brain_url, brain)
        with httpx.Client(base_url=brain_url, timeout=30) as c:
            c.post("/mission/start", json={
                "target_object": "red backpack", "policy": "frontier",
                "max_steps": 100000, "mission_time_limit_s": 600}).raise_for_status()
            end = time.monotonic() + 60
            while c.get("/mission/status").json().get("step", 0) < (12 if opt.get("sim") else 3):
                assert time.monotonic() < end, "the mission never moved"
                time.sleep(0.02)
        if opt.get("conn"):
            conn = socket.create_connection(("127.0.0.1", ports[1]))
            conn.sendall(b"POST /mission/explore/pick HTTP/1.1\r\nHost: x\r\n"
                         b"Content-Type: application/json\r\nContent-Length: 100\r\n\r\n{")
            time.sleep(0.2)
        if opt.get("held"):
            (root / "hold").touch()             # the next move is held, and says so
            wait_file(root / "held", 30, "no move was held")
        elif not opt.get("sim"):
            with httpx.Client(base_url=robot_url, timeout=5) as c:
                while not abs(c.get("/wheels").json()["left"]["velocity_rad_s"] or 0) > 0.5:
                    assert time.monotonic() < end, "the wheels never turned"
                    time.sleep(0.005)
            time.sleep(random.uniform(0, 0.2))      # anywhere in the verb
        if opt.get("robot") == "dead":
            robot.kill()
        elif opt.get("robot") == "hung":
            robot.send_signal(signal.SIGSTOP)
        (root / "armed").touch()                # SLOW_S and RECORD_HOLD_S begin
        t_sig = time.time()
        if opt.get("robot") == "both":          # run.sh's order
            robot.send_signal(signal.SIGTERM)
        brain.send_signal(signal.SIGTERM)
        t_exit = closed = None
        while time.time() < t_sig + MID_EXIT_LIMIT_S:
            if closed is None and not listening(ports[1]):
                closed = round(time.time() - t_sig, 2)
            if brain.poll() is not None:
                t_exit = time.time()
                break
            time.sleep(0.005)
        if opt.get("robot") == "hung":
            robot.send_signal(signal.SIGCONT)   # what the hung server does on waking
        time.sleep(2.5)                         # past the watchdog's 1 s and a held move
        out = {"kind": name, "limit": limit[1:] or None, **judge_mid(root, t_sig, t_exit),
               "port_closed_s": closed, **judge(root)}
        out["saw"] = "whole" if list((root / "saw").rglob("report.json")) else "missing"
        out["gave_up"] = [ln.split("gave up on: ")[1] for ln in (root / "log").read_text().splitlines()
                          if "gave up on: " in ln]
        return out
    finally:
        if conn is not None:
            conn.close()
        for p in (brain, robot):
            if p is not None and p.poll() is None:
                p.kill()
                p.wait()
        for p in sims:                          # asked: the body frees its shared memory
            p.terminate()
        for p in sims:
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        log.close()


def trial(kind, hold_s, delay_s):
    root = Path(tempfile.mkdtemp(prefix="r3434-"))
    log = open(root / "log", "w")
    ports = free_port(), free_port()
    robot_url, brain_url = (f"http://127.0.0.1:{p}" for p in ports)
    base = {k: v for k, v in os.environ.items() if not k.startswith(("PICAR_", "ROBOT_", "ROS_"))}
    base.update(PYTHONPATH=f"{REPO}:{HERE}", MAP_HOLD_S=str(hold_s), RUN_DIR=str(root))
    benv = brain_env(base, root, robot_url, "2" if kind.startswith("saw") else "0")
    robot = brain = None
    try:
        robot = serve("slow_robot:app", ports[0], base, log)
        up(robot_url, robot)
        brain = serve("slow_brain:app", ports[1], benv, log)
        up(brain_url, brain)
        with httpx.Client(base_url=brain_url, timeout=30) as c:
            r = c.post("/mission/start", json={
                "target_object": "red backpack", "policy": "frontier",
                "max_steps": 12, "mission_time_limit_s": 600})
            r.raise_for_status()
            end = time.monotonic() + 90
            while c.get("/mission/status").json()["running"]:
                assert time.monotonic() < end, "the mission never ended"
                time.sleep(0.005)
        if kind in ("control", "debrief", "saw"):
            time.sleep(4 * hold_s + 6)
        if kind == "dead":
            robot.kill()
        elif kind == "hung":
            robot.send_signal(signal.SIGSTOP)
        time.sleep(delay_s)
        t0 = time.monotonic()
        brain.send_signal(signal.SIGTERM)
        if kind == "both":
            robot.send_signal(signal.SIGTERM)
        try:
            brain.wait(EXIT_LIMIT_S)
            took = round(time.monotonic() - t0, 2)
        except subprocess.TimeoutExpired:
            took = None
        out = {"kind": kind, "hold_s": hold_s, "delay_s": delay_s, "exit_s": took, **judge(root)}
        times = dict(ln.split() for ln in (root / "times").read_text().splitlines()
                     ) if (root / "times").is_file() else {}
        if "debrief" in times:
            out["debrief_after_end_s"] = round(float(times["debrief"]) - float(times["end"]), 2)
        out["saw"] = "whole" if list((root / "saw").rglob("report.json")) else "missing"
        out["gave_up"] = [ln.split("gave up on: ")[1] for ln in (root / "log").read_text().splitlines()
                          if "gave up on: " in ln]
        return out
    finally:
        for p in (brain, robot):
            if p is not None and p.poll() is None:
                p.kill()
                p.wait()
        log.close()


CELLS = {"grid": [("grid", h, d) for h in (0, 1, 3) for d in (0, 0.1, 0.3, 0.8)],
         "control": [("control", h, 0) for h in (0, 1, 3)],
         "dead": [("dead", 0, 0)], "hung": [("hung", 0, 0)],
         "debrief": [("debrief", 0, 0), ("debrief", 3, 0)], "saw": [("saw", 0, 0)],
         "sawterm": [("sawterm", 0, 0)],
         "both": [("both", 0, 0)], **{name: [(name, 0, 0)] for name in MID}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--lanes", type=int, default=3)
    ap.add_argument("--cells", default="grid")
    a = ap.parse_args()
    jobs = [c for _ in range(a.n) for name in a.cells.split(",") for c in CELLS[name]]
    lock, got = threading.Lock(), []

    def one(job):
        try:
            r = trial_mid(job[0]) if job[0] in MID else trial(*job)
        except Exception as e:  # noqa: BLE001 -- a trial that broke is a row, not a hole
            r = {"kind": job[0], "hold_s": job[1], "delay_s": job[2], "error": repr(e)}
        with lock:
            got.append(r)
            print(json.dumps(r), flush=True)

    with concurrent.futures.ThreadPoolExecutor(a.lanes) as pool:
        list(pool.map(one, jobs))
    Path(a.out).write_text("[\n" + ",\n".join(json.dumps(r) for r in got) + "\n]\n")


if __name__ == "__main__":
    main()
