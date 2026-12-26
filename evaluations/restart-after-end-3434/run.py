# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.434.B: SIGTERM to a real uvicorn brain right after a mission's end, over a
real robot server (`mode: sim`), and what is left of the mission's record.

    python evaluations/restart-after-end-3434/run.py OUT.json [--n 5] [--lanes 3]
        [--cells grid|control|dead|hung|both|mid]

`grid`: map held 0/1/3 s x SIGTERM 0/0.1/0.3/0.8 s after the end reads.
`dead`/`hung`: the robot server killed/SIGSTOPped as the end reads.
`both`: both servers get SIGTERM together, as run.sh's cleanup does.
`debrief`/`saw`: no SIGTERM, the debrief timed from the mission's end, the saw's
save held 2 s in `saw`. `sawterm`: the same hold, SIGTERM as the end reads.
`mid`: SIGTERM with the mission still running; the brain's last POST after it
(the robot's own watchdog counts from there), and its /stop if it sends one.
Each trial has its own two processes, ports and directories.
"""
import argparse
import concurrent.futures
import json
import os
import signal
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


def serve(app, port, env, log):
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port),
         "--log-level", "warning"], cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT)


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


def trial(kind, hold_s, delay_s):
    root = Path(tempfile.mkdtemp(prefix="r3434-"))
    log = open(root / "log", "w")
    ports = free_port(), free_port()
    robot_url, brain_url = (f"http://127.0.0.1:{p}" for p in ports)
    base = {k: v for k, v in os.environ.items() if not k.startswith(("PICAR_", "ROBOT_", "ROS_"))}
    base.update(PYTHONPATH=f"{REPO}:{HERE}", MAP_HOLD_S=str(hold_s), STOP_LOG=str(root / "posts"))
    benv = {**base, "ROBOT_URL": robot_url, "MISSION_RECORD_DIR": str(root / "missions"),
            "INTERVENTION_DIR": str(root / "int"), "INVENTORY_DIR": str(root / "inv"),
            "WHAT_I_SAW_DIR": str(root / "saw"), "SCHEDULE_DIR": str(root / "sched"),
            "INVENTORY_BUCKET": "", "METRICS_URL": "",      # nothing leaves the machine
            "EXPLORE_CHOICE_DIR": str(root / "choices"), "TIMES": str(root / "times"),
            "SAW_HOLD_S": "2" if kind.startswith("saw") else "0"}
    robot = brain = None
    try:
        robot = serve("slow_robot:app", ports[0], base, log)
        up(robot_url, robot)
        brain = serve("slow_brain:app", ports[1], benv, log)
        up(brain_url, brain)
        with httpx.Client(base_url=brain_url, timeout=30) as c:
            r = c.post("/mission/start", json={
                "target_object": "red backpack", "policy": "frontier",
                "max_steps": 100000 if kind == "mid" else 12, "mission_time_limit_s": 600})
            r.raise_for_status()
            end = time.monotonic() + 90
            if kind == "mid":
                while c.get("/mission/status").json().get("step", 0) < 5:
                    time.sleep(0.02)
            else:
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
        t_wall, t0 = time.time(), time.monotonic()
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
        if kind == "mid":
            posts = [ln.split() for ln in (root / "posts").read_text().splitlines()]
            after = [(round(float(t) - t_wall, 3), p) for t, p in posts if float(t) >= t_wall]
            out["stop_after_s"] = next((t for t, p in after if p == "/stop"), None)
            out["last_post_after_s"] = after[-1] if after else None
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
         "both": [("both", 0, 0)], "mid": [("mid", 0, 0)]}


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
            r = trial(*job)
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
