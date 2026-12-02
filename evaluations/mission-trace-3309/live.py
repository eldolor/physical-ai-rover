# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
Y18 (3.309) criterion a, live: one sim mission through the brain's HTTP API
(CLAUDE.md section 7 rule 2), three real servers, no paid call.

    python evaluations/mission-trace-3309/live.py [--steps N] [--policy vision]

* `uvicorn robot.server:app` (the simulator), logging at its new default
  (no PICAR_LOG_LEVEL: INFO), uvicorn's access lines on;
* `uvicorn control.brain_server:app`, likewise, with VISION_URL at
* the real vision service app with only its model call stubbed
  (`fake_cloud.py`).

A `vision` mission is started with `POST /mission/start` and polled to its
end. Then, against the brain's mission ID (its `starting as <id>` line):

* robot: every line from `robot mission N ... is brain mission <id>` to its
  close carries `mission=<id>`;
* brain: every line from `starting as <id>` to the end of the log carries it
  (the brain keeps its mission's ID until the next start);
* cloud: every `POST /navigate` line the vision service logged carries it,
  and their count equals the mission's own count of cloud calls.

Writes `result.json` beside this file and exits 1 if a bar fails. Ports
come from `plan_section.py env` (PICAR_ROBOT_PORT etc.); logs go to
EXPLORE_LOGDIR or a temporary directory.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time

import httpx

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
PY = sys.executable
LINE = re.compile(r"^\d+\.\d{3} [A-Z]+ \S+ ")


def _wait(url, proc, what, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{what} exited early ({proc.returncode})")
        try:
            if httpx.get(url, timeout=1).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"{what} not up in {timeout}s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=15)
    ap.add_argument("--policy", default="vision")
    args = ap.parse_args()
    robot_port = int(os.environ.get("PICAR_ROBOT_PORT", 12090))
    brain_port = int(os.environ.get("PICAR_BRAIN_PORT", 12091))
    cloud_port = int(os.environ.get("PICAR_SENSOR_PORT", 12093))
    logdir = os.environ.get("EXPLORE_LOGDIR") or tempfile.mkdtemp(prefix="y18-")
    os.makedirs(logdir, exist_ok=True)
    logs = {k: os.path.join(logdir, f"y18_{k}.log") for k in ("robot", "brain", "cloud")}
    env = {k: v for k, v in os.environ.items()
           if k not in ("APP_SHARED_SECRET", "PICAR_LOG_LEVEL", "LOG_FORMAT", "VISION_URL",
                        "SIM_MAP", "WORLD_MODE", "ROBOT_DRIVE", "METRICS_URL")}
    env["METRICS_URL"] = ""
    procs = []
    try:
        procs.append(subprocess.Popen(
            [PY, os.path.join(HERE, "fake_cloud.py"), str(cloud_port)], cwd=ROOT, env=env,
            stdout=open(logs["cloud"], "w"), stderr=subprocess.STDOUT))
        procs.append(subprocess.Popen(
            [PY, "-m", "uvicorn", "robot.server:app", "--host", "127.0.0.1",
             "--port", str(robot_port), "--log-level", "info"], cwd=ROOT, env=env,
            stdout=open(logs["robot"], "w"), stderr=subprocess.STDOUT))
        benv = dict(env, ROBOT_URL=f"http://127.0.0.1:{robot_port}",
                    VISION_URL=f"http://127.0.0.1:{cloud_port}")
        procs.append(subprocess.Popen(
            [PY, "-m", "uvicorn", "control.brain_server:app", "--host", "127.0.0.1",
             "--port", str(brain_port), "--log-level", "info"], cwd=ROOT, env=benv,
            stdout=open(logs["brain"], "w"), stderr=subprocess.STDOUT))
        _wait(f"http://127.0.0.1:{cloud_port}/health", procs[0], "cloud")
        _wait(f"http://127.0.0.1:{robot_port}/health", procs[1], "robot server")
        _wait(f"http://127.0.0.1:{brain_port}/health", procs[2], "brain")
        brain = httpx.Client(base_url=f"http://127.0.0.1:{brain_port}", timeout=60)
        r = brain.post("/mission/start", json={"target_object": "red backpack",
                                               "policy": args.policy, "max_steps": args.steps})
        r.raise_for_status()
        deadline = time.time() + 600
        while True:
            status = brain.get("/mission/status").json()
            if not status["running"]:
                break
            if time.time() > deadline:
                raise RuntimeError("the mission did not end in 600 s")
            time.sleep(0.5)
        time.sleep(2.0)       # the close and the last lines reach the files
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                p.kill()

    text = {k: open(v, errors="replace").read().splitlines() for k, v in logs.items()}
    out = {"policy": args.policy, "max_steps": args.steps, "logs": logs,
           "outcome": status.get("outcome"), "steps": status.get("step"),
           "cloud_calls_by_mission": status.get("cloud_calls")}
    start = [i for i, x in enumerate(text["brain"]) if " starting as " in x]
    if len(start) != 1:
        raise SystemExit(f"expected one start line in the brain's log, found {len(start)}")
    mid = re.search(r" starting as (\S+):", text["brain"][start[0]]).group(1)
    out["mission_id"] = mid
    tag = f" mission={mid} "

    def tally(lines):
        lines = [x for x in lines if x.strip()]
        parsed = [x for x in lines if LINE.match(x)]
        stray = [x for x in parsed if tag not in x]
        unparsed = [x for x in lines if not LINE.match(x) and not x.startswith((" ", "\t", "Traceback"))]
        return {"lines": len(parsed), "with_id": len(parsed) - len(stray),
                "without_id": len(stray), "examples_without": stray[:5],
                "not_log_lines": len(unparsed), "examples_not_log": unparsed[:5]}

    b = text["brain"][start[0]:]
    out["brain"] = tally(b)
    # The mission's own record of its cloud calls: `/mission/status` carries
    # no count for a vision mission, so the brain's one line per answered
    # call (`vision policy chose ...`, brain/vision_agent.py).
    if out["cloud_calls_by_mission"] is None:
        out["cloud_calls_by_mission"] = sum(" vision policy chose " in x for x in b)
        out["cloud_calls_source"] = "the brain's `vision policy chose` lines"
    out["brain"]["access_lines"] = sum(" uvicorn.access " in x for x in b)
    rob = text["robot"]
    opened = [i for i, x in enumerate(rob) if f" is brain mission {mid}" in x]
    closed = [i for i, x in enumerate(rob) if f"(brain mission {mid})" in x]
    out["robot_join"] = {"opened": len(opened), "closed": len(closed),
                         "line": rob[opened[0]] if opened else None}
    if opened and closed:
        w = rob[opened[0]:closed[-1] + 1]
        out["robot"] = tally(w)
        out["robot"]["access_lines"] = sum(" uvicorn.access " in x for x in w)
    nav = [x for x in text["cloud"] if "POST /navigate " in x]
    out["cloud"] = {"navigate_calls": len(nav),
                    "with_id": sum(x.endswith(f"mission={mid}") for x in nav),
                    "examples": nav[:2]}
    models = [x for x in text["cloud"] if "GET /navigate/models " in x]
    out["cloud"]["models_checks"] = len(models)
    out["cloud"]["models_with_id"] = sum(x.endswith(f"mission={mid}") for x in models)

    bars = {
        "a_robot_every_line": bool(opened and closed) and out["robot"]["without_id"] == 0
        and out["robot"]["lines"] > 0 and out["robot"]["not_log_lines"] == 0,
        "a_brain_every_line": out["brain"]["without_id"] == 0 and out["brain"]["lines"] > 0
        and out["brain"]["not_log_lines"] == 0,
        "a_every_cloud_call": out["cloud"]["navigate_calls"] > 0
        and out["cloud"]["with_id"] == out["cloud"]["navigate_calls"]
        and out["cloud_calls_by_mission"] == out["cloud"]["navigate_calls"],
        "b_service_logs_it": out["cloud"]["with_id"] > 0,
    }
    out["bars"] = bars
    with open(os.path.join(HERE, "result.json"), "w") as f:
        json.dump(out, f, indent=2)
    print(json.dumps(out, indent=2))
    sys.exit(0 if all(bars.values()) else 1)


if __name__ == "__main__":
    main()
