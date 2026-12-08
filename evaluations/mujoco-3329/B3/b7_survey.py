# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-3's B7: one `explore` survey through the brain's HTTP API on the
MuJoCo body.

    ROS_IMAGE=vision-picar-ros:plan-3.329 PICAR_ROS_NETWORK=host \\
        python evaluations/mujoco-3329/B3/b7_survey.py [house]

As the section's log says before the run: `explore` needs nav2, so the
stack is `tests.demo_explore.stack()` (robot server, brain, ROS container)
with `ROBOT_MODE=mujoco`; the robot server and the brain are two processes
and the brain reaches the body only over HTTP. One `POST /mission/start`
(`tests/demo_survey.py`'s survey body). Sampled while it runs: the
ground-truth pose (`/world/truth`) at 10 Hz, the brain's status at 1 Hz, the
robot server's `/health` and the 1-min load every 10 s. MET when the mission
ends on its own in a terminal outcome within the limit, the wheel loop moved
(`moving_ticks` > 0) and the ground-truth path is >= 1 m.

Writes `b7/b7.json` (the verdict and numbers), `b7/poses.json.gz` (the samples,
for the video) and `b7/status.json` (the brain's last status), and keeps the
robot, brain and ROS logs under `b7/logs/` (gzipped, `demo_explore.keep_logs`).
"""

from __future__ import annotations

import gzip
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
os.environ["ROBOT_MODE"] = "mujoco"
os.environ.setdefault("PICAR_ROS_NETWORK", "host")

import httpx  # noqa: E402

from sim.grid_world import CELL_WALL  # noqa: E402
from sim.maps import build_world  # noqa: E402
from tests import demo_explore as dx  # noqa: E402
from tests.footprint_sweep import CELL_CM, chassis, gap, square  # noqa: E402

SURVEY_LIMIT_S = 1800.0          # tests/demo_survey.py's
GRACE_S = 120.0
PATH_MIN_M = 1.0
LOAD_MAX = 4.0                   # 3.79's bar on the 1-min load
POSE_S, STATUS_S, HEALTH_S = 0.1, 1.0, 10.0
TERMINAL_RUNNING = (None, "idle", "running")
OUT = HERE / "b7"


def _load1() -> float:
    return float(Path("/proc/loadavg").read_text().split()[0])


def _commit() -> str:
    sha = subprocess.run(["git", "rev-parse", "--short=9", "HEAD"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", "sim/mujoco_body", "robot",
                            "brain", "control", "world", "config", "tests/demo_explore.py",
                            "evaluations/mujoco-3329/B3/b7_survey.py"],
                           cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    return sha + ("+dirty" if dirty else "")


def survey(house: str = "scaled_house") -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    world = build_world(house)
    walls = {(x, y) for y, row in enumerate(world.layout) for x, c in enumerate(row)
             if c == CELL_WALL}
    objs = set(world.objects)
    commit = _commit()
    started_utc = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    poses, health, loads, errors = [], [], [], []
    status, ended_on_its_own, start, up_s = {}, False, None, None
    final_health, cov, stuck = {}, None, None
    min_gap, contact_samples = math.inf, 0
    t0 = time.time()
    # Everything from the stack's bring-up on is inside the try (review): a
    # stack that never comes up is stopped, its logs kept, and recorded.
    try:
        t_stack = time.time()
        try:
            robot = dx.stack(house)
        except Exception as exc:  # noqa: BLE001 -- recorded as where it stuck
            stuck = f"stack: {exc!r}"
            raise
        up_s = round(time.time() - t_stack, 1)
        brain = httpx.Client(base_url=f"http://127.0.0.1:{dx.BRAIN}", timeout=60)
        body = {"job": "survey", "policy": "explore", "mission_time_limit_s": SURVEY_LIMIT_S}
        r = brain.post("/mission/start", json=body)
        start = {"status_code": r.status_code, "body": r.json() if r.headers.get(
            "content-type", "").startswith("application/json") else r.text[:500]}
        t0 = time.time()
        next_status = next_health = t0
        if r.status_code == 200:
            while time.time() - t0 < SURVEY_LIMIT_S + GRACE_S:
                now = time.time()
                # One failed sample is counted and skipped, never the run (review).
                try:
                    tr = robot.get("/world/truth").json()
                    if tr.get("x_m") is None:
                        raise ValueError(f"truth unusable: {tr}")
                    poses.append((round(now - t0, 3), tr["x_m"], tr["y_m"], tr["heading_deg"]))
                except Exception as exc:  # noqa: BLE001
                    errors.append((round(now - t0, 1), "truth", repr(exc)[:200]))
                if now >= next_health:
                    next_health = now + HEALTH_S
                    loads.append(_load1())
                    try:
                        h = robot.get("/health").json()
                        health.append({"t": round(now - t0, 1), "wheel_loop": h.get("wheel_loop"),
                                       "last_refusal": h.get("last_refusal")})
                    except Exception as exc:  # noqa: BLE001
                        errors.append((round(now - t0, 1), "health", repr(exc)[:200]))
                if now >= next_status:
                    next_status = now + STATUS_S
                    try:
                        status = brain.get("/mission/status").json()
                    except Exception as exc:  # noqa: BLE001
                        errors.append((round(now - t0, 1), "status", repr(exc)[:200]))
                    else:
                        if not status.get("running") and status.get("outcome") not in TERMINAL_RUNNING:
                            ended_on_its_own = True
                            break
                time.sleep(max(0.0, POSE_S - (time.time() - now)))
            else:
                status = brain.post("/mission/stop").json().get("status", {})
        final_health = robot.get("/health").json()
        cov = dx.coverage(robot, house)
    except Exception as exc:  # noqa: BLE001 -- the record is written either way
        stuck = stuck or repr(exc)[:500]
    finally:
        try:
            dx._kill_ports()             # keeps nav2's log into the run dir, stops it all
        finally:
            kept = dx.keep_logs(str(OUT / "logs"))
    # The grid footprint's gap, after the run (the harness adds no load while it runs).
    cells = walls | objs
    for _t, xm, ym, hd in poses:
        x, y = xm / 0.3, ym / 0.3
        a = chassis(x, y, math.radians(hd) - math.pi / 2)
        near = [gap(a, square(*c)) * CELL_CM for c in cells
                if abs(c[0] + 0.5 - x) <= 1.6 and abs(c[1] + 0.5 - y) <= 1.6]
        if near:
            min_gap = min(min_gap, min(near))
            contact_samples += min(near) < 1.0          # one per pose sample
    path_m = sum(math.hypot(b[1] - a[1], b[2] - a[2]) for a, b in zip(poses, poses[1:]))
    elapsed = (status.get("budget") or {}).get("elapsed_s")
    moving = (final_health.get("wheel_loop") or {}).get("moving_ticks", 0)
    verdict = {
        "terminal_on_its_own": ended_on_its_own,
        "within_limit": ended_on_its_own and elapsed is not None
        and elapsed <= SURVEY_LIMIT_S + GRACE_S,
        "wheels_moved": bool(moving and moving > 0),
        "path_ge_1m": path_m >= PATH_MIN_M,
    }
    rec = {
        "_commit": commit, "started_utc": started_utc, "stuck": stuck,
        "sample_errors": len(errors), "errors": errors[:50],
        "house": house, "robot_mode": "mujoco", "world_mode": "ros",
        "ros_image": os.environ.get("ROS_IMAGE"), "stack_up_s": up_s, "start": start,
        "outcome": status.get("outcome"), "end_reason": status.get("end_reason"),
        "elapsed_s": elapsed, "wall_s": round(time.time() - t0, 1),
        "path_m": round(path_m, 2), "moving_ticks": moving,
        "late_ticks": (final_health.get("wheel_loop") or {}).get("late_ticks"),
        "coverage_truth": cov, "goals": (status.get("explore") or {}).get("goals_sent"),
        "survey": status.get("survey"),
        "grid_footprint_min_gap_cm": None if min_gap == math.inf else round(min_gap, 2),
        "grid_footprint_contact_samples": contact_samples, "pose_samples": len(poses),
        "load1_max": max(loads, default=None),
        "load1_median": sorted(loads)[len(loads) // 2] if loads else None,
        "load1_samples": loads,
        # 3.79 / the orchestrator (2026-12-06): a run above ~4 is INVALID,
        # re-run once when the load drops; recorded, never counted.
        "load_valid": bool(loads) and max(loads) <= LOAD_MAX,
        "logs_kept": [str(Path(p).relative_to(ROOT)) for p in kept["kept"]],
        "logs_lost": kept["lost"],
        "verdict": verdict,
        # An INVALID run (load) is recorded, never counted (Thermos review).
        "B7_met": all(verdict.values()) and stuck is None and bool(loads) and max(loads) <= LOAD_MAX,
    }
    with gzip.open(OUT / "poses.json.gz", "wt") as f:          # ~1 MB raw
        f.write(json.dumps({"house": house, "samples": poses}) + "\n")
    (OUT / "status.json").write_text(json.dumps(status, indent=1, default=str) + "\n")
    (OUT / "health.json").write_text(json.dumps(health, indent=1) + "\n")
    text = json.dumps(rec, indent=1, default=str) + "\n"
    (OUT / f"b7-{started_utc}.json").write_text(text)     # every run kept, an invalid one too
    # b7.json is the run that counts: a valid run is never replaced by a
    # later invalid one (Thermos review); every run keeps its own copy.
    cur = OUT / "b7.json"
    prev_valid = cur.exists() and json.loads(cur.read_text()).get("load_valid")
    if rec["load_valid"] or not prev_valid:
        cur.write_text(text)
    return rec


if __name__ == "__main__":
    out = survey(sys.argv[1] if len(sys.argv) > 1 else "scaled_house")
    print(json.dumps({k: v for k, v in out.items() if k not in ("logs_kept", "survey")}))
