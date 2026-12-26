# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.373.B criterion C1: missions and surveys recorded whole.

    python evaluations/mission-record-3373/c1.py tiered <house> <n> [--out c1.jsonl]
    python evaluations/mission-record-3373/c1.py explore <house> <n> [--out c1.jsonl]
    python evaluations/mission-record-3373/c1.py survey <house> <n> [--out c1.jsonl]

Every mission runs through the brain's HTTP API on a fresh live stack with
recording on (the default). `tiered`: the robot server, the brain and the
local VLM service on tests/demo_local_tier.py's fake (the cloud unreachable:
no paid call). `explore` and `survey`: tests/demo_explore.stack(), the ROS
container with nav2 and slam_toolbox (it takes the desktop's exclusive lock).

Each record is read back and checked: every decided tick has its step row
and its frame (status `ticks` == step rows == walk.jsonl rows == frames, and
`frames_failed`, `frames_without_rows`, `rows_dropped` all 0), and meta.json
names the revision and the full brain config. One JSON line a mission:
counts only, never a frame, a scan or a map (they show the house; the
records stay under MISSION_RECORD_DIR, never committed).
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tests import demo_local_tier as lt          # noqa: E402

LIMIT_S = 600
TARGETS = {"scaled_house": ["red backpack", "bed", "refrigerator", "sofa", "red backpack"],
           "home_first_floor": ["red backpack", "toilet", "desk", "washer", "armchair"]}


def check_record(status: dict, record_root: Path, wait_s: float = 30.0) -> dict:
    rec = status.get("record") or {}
    d = Path(rec["dir"]) if rec.get("dir") else None
    if d is None or not d.is_absolute():
        d = record_root / Path(rec.get("dir") or "").name if rec.get("dir") else None
    if d is None:
        return {"record": rec, "whole": False, "why": "no record"}
    deadline = time.monotonic() + wait_s
    meta = {}
    while time.monotonic() < deadline:
        try:
            meta = json.loads((d / "meta.json").read_text())
        except (OSError, ValueError):        # not there yet, or mid-write
            meta = {}
        if meta.get("unfinished") is False:
            break
        time.sleep(0.5)

    def lines(name):
        p = d / name
        return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []
    trace, walk = lines("trace.jsonl"), lines("walk.jsonl")
    steps = [r for r in trace if r.get("kind") == "step"]
    frames = sorted(p.name for p in d.glob("frame-*.jpg"))
    scan = d / "sensors" / "scan.jsonl"
    out = {
        "record": d.name, "unfinished": meta.get("unfinished"),
        "ticks": status.get("ticks"), "step_rows": len(steps), "walk_rows": len(walk),
        "frames": len(frames), "meta_frames": meta.get("frames"), "meta_steps": meta.get("steps"),
        "steps_without_frame": sum(1 for r in steps if not r.get("frame")),
        "frames_failed": meta.get("frames_failed"),
        "frames_without_rows": meta.get("frames_without_rows"),
        "rows_dropped": meta.get("rows_dropped"), "steps_unrecorded": meta.get("steps_unrecorded"),
        "recording_stopped": meta.get("recording_stopped"),
        "maps": meta.get("maps"), "maps_failed": meta.get("maps_failed"),
        "explore_rows": sum(1 for r in trace if r.get("kind") == "explore"),
        "robot_rows": len(lines("robot.jsonl")),
        "scan_rows": len(scan.read_text().splitlines()) if scan.exists() else 0,
        "git_revision": (meta.get("identity") or {}).get("git_revision"),
        "dirty": (meta.get("identity") or {}).get("dirty"),
        "config_keys": len(meta.get("brain_config") or {}),
        "body": meta.get("body"), "record_kind": meta.get("kind"),
        "bytes": sum(p.stat().st_size for p in d.rglob("*") if p.is_file()),
        "elapsed_s": meta.get("elapsed_s"),
        "first_row": trace[0].get("kind") if trace else None,
        "last_row": trace[-1].get("kind") if trace else None,
    }
    out["whole"] = bool(
        out["unfinished"] is False and out["ticks"]
        and out["ticks"] == out["step_rows"] == out["walk_rows"] == out["frames"]
        == out["meta_frames"] == out["meta_steps"]
        and out["steps_without_frame"] == 0
        and out["frames_failed"] == 0 and out["frames_without_rows"] == 0
        and out["rows_dropped"] == 0 and not out["recording_stopped"]
        and out["git_revision"] and out["config_keys"] > 50
        and out["first_row"] == "start" and out["last_row"] == "end")
    return out


def wait_end(brain, limit_s):
    t0, status = time.time(), {}
    while time.time() - t0 < limit_s + 120:
        status = brain.get("/mission/status").json()
        if not status.get("running") and status.get("outcome") not in (None, "idle", "running"):
            return status, round(time.time() - t0)
        time.sleep(0.5)
    brain.post("/mission/stop")
    time.sleep(3)
    return brain.get("/mission/status").json(), round(time.time() - t0)


def run_tiered(house, target, record_root, extra=None, during=None, service=None, sightings="no"):
    """tests/demo_local_tier.py's three servers, one mission, recording on.
    3.373.I: `extra` start fields, and `during(robot, brain)` once it runs.
    3.373.F: `sightings`, what the local model says to a frame's question, by
    `service` (the local VLM's program; none: demo_local_tier's)."""
    robot_p, brain_p, vlm_p = lt.free_port(), lt.free_port(), lt.free_port()
    env = {k: v for k, v in os.environ.items()
           if k not in ("APP_SHARED_SECRET", "LOCAL_SECRET", "LOCAL_VLM_SECRET", "MISSION_RECORD")}
    env.update(SIM_MAP=house, PICAR_LOG_LEVEL="WARNING", METRICS_URL="", INVENTORY_BUCKET="",
               MISSION_RECORD_DIR=str(record_root))
    logs = Path(os.environ.get("EXPLORE_LOGDIR", "/tmp")) / f"c1-tiered-{int(time.time())}"
    logs.mkdir(parents=True, exist_ok=True)
    procs = [
        subprocess.Popen([lt.PY, "-c", service or lt.SERVICE, str(vlm_p), "yes", sightings], cwd=lt.ROOT, env=env,
                         stdout=open(logs / "vlm.log", "w"), stderr=subprocess.STDOUT),
        subprocess.Popen([lt.PY, "-m", "uvicorn", "robot.server:app", "--port", str(robot_p),
                          "--host", "127.0.0.1", "--log-level", "warning"], cwd=lt.ROOT, env=env,
                         stdout=open(logs / "robot.log", "w"), stderr=subprocess.STDOUT),
        subprocess.Popen([lt.PY, "-m", "uvicorn", "control.brain_server:app", "--port",
                          str(brain_p), "--host", "127.0.0.1", "--log-level", "warning"],
                         cwd=lt.ROOT, stdout=open(logs / "brain.log", "w"), stderr=subprocess.STDOUT,
                         env=dict(env, ROBOT_URL=f"http://127.0.0.1:{robot_p}",
                                  VISION_URL=lt.DEAD_URL, PICAR_LOG_LEVEL="INFO",
                                  LOCAL_VLM_URL=f"http://127.0.0.1:{vlm_p}")),
    ]
    try:
        lt.wait(f"http://127.0.0.1:{vlm_p}", ok=lambda r: r.json().get("ready"))
        lt.wait(f"http://127.0.0.1:{robot_p}")
        lt.wait(f"http://127.0.0.1:{brain_p}")
        brain = httpx.Client(base_url=f"http://127.0.0.1:{brain_p}", timeout=60)
        r = brain.post("/mission/start", json={"target_object": target, "policy": "tiered",
                                               "mission_time_limit_s": LIMIT_S, **(extra or {})})
        if r.status_code != 200:
            return {"start": r.status_code, "detail": r.text[:300]}
        if during is not None:
            during(httpx.Client(base_url=f"http://127.0.0.1:{robot_p}", timeout=60), brain)
        status, secs = wait_end(brain, LIMIT_S)
        return {"outcome": status.get("outcome"), "seconds": secs, "logs": str(logs),
                "tick_time_s": status.get("tick_time_s"),
                **check_record(status, record_root)}
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()


def run_ros(kind, house, target, record_root):
    """tests/demo_explore.py's stack (fresh each mission), one find or survey."""
    os.environ["MISSION_RECORD_DIR"] = str(record_root)
    os.environ.pop("MISSION_RECORD", None)
    from tests import demo_explore as dx
    dx.stack(house)
    try:
        brain = httpx.Client(base_url=f"http://127.0.0.1:{dx.BRAIN}", timeout=60)
        body = ({"job": "survey", "policy": "explore", "mission_time_limit_s": LIMIT_S}
                if kind == "survey" else
                {"target_object": target, "policy": "explore", "max_steps": 200,
                 "mission_time_limit_s": LIMIT_S})
        r = brain.post("/mission/start", json=body)
        if r.status_code != 200:
            return {"start": r.status_code, "detail": r.text[:300]}
        status, secs = wait_end(brain, LIMIT_S)
        return {"outcome": status.get("outcome"), "seconds": secs, "run_dir": dx.RUN_DIR,
                **check_record(status, record_root)}
    finally:
        dx._kill_ports()
        subprocess.run(["docker", "rm", "-f", dx.CONTAINER], capture_output=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=("tiered", "explore", "survey"))
    ap.add_argument("house")
    ap.add_argument("n", type=int)
    ap.add_argument("--out", default=str(Path(__file__).with_name("c1.jsonl")))
    ap.add_argument("--records", default=os.environ.get(
        "C1_RECORDS", "/tmp/vision-picar-3.373/missions"))
    args = ap.parse_args()
    record_root = Path(args.records).resolve()
    record_root.mkdir(parents=True, exist_ok=True)
    for i in range(args.n):
        target = TARGETS[args.house][i % len(TARGETS[args.house])]
        t0 = time.time()
        try:
            row = (run_tiered(args.house, target, record_root) if args.kind == "tiered"
                   else run_ros(args.kind, args.house, target, record_root))
        except Exception as e:  # noqa: BLE001 -- recorded as a failed run, never skipped
            row = {"error": str(e)[:300]}
        row = {"kind": args.kind, "house": args.house, "target": None if args.kind == "survey"
               else target, "i": i, "started": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t0)),
               **row}
        row.pop("logs", None)
        row.pop("run_dir", None)
        print(json.dumps(row), flush=True)
        with open(args.out, "a") as f:
            f.write(json.dumps(row) + "\n")


if __name__ == "__main__":
    main()
