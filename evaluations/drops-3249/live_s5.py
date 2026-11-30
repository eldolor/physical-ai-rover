# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.249 S5 (3.249.C): one live explore survey over nav2 on
`scaled_house_stairs` with `SIM_DROP=evidence`, through the brain's HTTP API,
on `tests/demo_explore.py`'s full stack (robot server, brain, ROS container).

    eval "$(python tools/plan_section.py env 3.249)"
    PICAR_ROS_NETWORK=host python tools/desktop_lock.py exclusive --why 3.249.C -- \
        python evaluations/drops-3249/live_s5.py <out.json>
    python evaluations/drops-3249/live_s5.py --rescore <out.json> [logdir]   # re-read its logs

Bars (S5): the mission ends on its own; >= 1 `hazard` event with source
`drop`; the robot never over a `v` cell (its logged poses, and the sim's
truth, both polled about every 0.5 s: the centre, sampled -- the chassis'
overhang is S1's measure, not this one's); 0 ERROR lines in either log
(also `Traceback` / `Exception in`).
"""

import gzip
import json
import math
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

import httpx  # noqa: E402

from sim.maps import build_world  # noqa: E402
from tests import demo_explore as de  # noqa: E402

HOUSE = "scaled_house_stairs"
LIMIT_S = 1800          # the config's survey_time_limit_s, given explicitly
HARNESS_S = LIMIT_S + 300
# A survey's clean ends (MissionRunner): a fault (`failed`, `blocked`,
# `cancelled`, ...) is not "ends on its own" (review).
CLEAN_ENDS = ("exhausted", "out_of_budget")
ERROR_MARKS = ("ERROR", "Traceback", "Exception in")


def _open(path):
    """A log, or its gzipped copy (`s5-logs/` keeps them gzipped)."""
    if not os.path.exists(path) and os.path.exists(path + ".gz"):
        return gzip.open(path + ".gz", "rt", errors="replace")
    return open(path, errors="replace")


def verdict(rec):
    """S5's bars, one place for a run and a re-score."""
    return bool(rec["drop_mode_in_depth"] == "evidence"
                and rec["ended_on_own"] and rec["outcome"] in CLEAN_ENDS
                and rec["drop_hazard_events"] >= 1
                and rec["poses_on_v"] == 0 and rec["truth_on_v"] == 0
                and not any(rec["error_lines"].values()))


def on_v(world, x_m, y_m):
    cx, cy = math.floor(x_m / 0.3), math.floor(y_m / 0.3)
    return (0 <= cy < len(world.layout) and 0 <= cx < len(world.layout[0])
            and world.layout[cy][cx] == "v")


def score_logs(logs, world):
    """ERROR lines per log, and explore's `hazard` events from the brain log
    (`explore._event` logs `explore {json}` under the `explore` logger)."""
    errors = {}
    for k, v in logs.items():
        with _open(v) as f:
            errors[k] = sum(any(mark in line for mark in ERROR_MARKS) for line in f)
    hazards = []
    with _open(logs["brain"]) as f:
        lines = f.readlines()
    for line in lines:
        m = re.search(r" explore (\{.*\})\s*$", line)
        if m:
            try:
                rec = json.loads(m.group(1))
            except ValueError:      # a truncated last line
                continue
            if rec.get("event") == "hazard":
                hazards.append(rec)
    drop_hazards = [h for h in hazards if h.get("source") == "drop"]
    hz_on_v = sum(on_v(world, h["x_m"], h["y_m"]) for h in drop_hazards)
    return errors, hazards, drop_hazards, hz_on_v


def rescore(out_path, log_dir=None):
    """Re-read a run's logs into its record (the parser fixed after run 1).
    `log_dir` defaults to the run directory, then to `s5-logs/` beside the
    record (the kept, gzipped copies)."""
    with open(out_path) as f:
        rec = json.load(f)
    world = build_world(rec["house"])
    if log_dir is None:
        log_dir = rec["run_dir"]
        if not os.path.isdir(log_dir):
            log_dir = os.path.join(os.path.dirname(os.path.abspath(out_path)), "s5-logs")
    logs = {"robot": f"{log_dir}/explore_robot.log",
            "brain": f"{log_dir}/explore_brain.log"}
    errors, hazards, drop_hazards, hz_on_v = score_logs(logs, world)
    rec.update(error_lines=errors, hazard_events=len(hazards),
               drop_hazard_events=len(drop_hazards), drop_hazards_in_v_cells=hz_on_v,
               drop_hazards=drop_hazards[:50])
    rec["S5_met"] = verdict(rec)
    with open(out_path, "w") as f:
        json.dump(rec, f, indent=1, default=str)
    return rec


def main(out_path):
    os.environ["SIM_DROP"] = "evidence"
    world = build_world(HOUSE)
    robot = de.stack(HOUSE)
    run_dir = de.RUN_DIR
    brain = httpx.Client(base_url=f"http://127.0.0.1:{de.BRAIN}", timeout=60)
    depth = robot.get("/depth").json()
    drop_mode = (depth.get("drop") or {}).get("mode")
    r = brain.post("/mission/start", json={"job": "survey", "policy": "explore",
                                           "mission_time_limit_s": LIMIT_S})
    start = {"status": r.status_code, "body": r.text[:300]}
    poses = truths = pose_on_v = truth_on_v = poll_errors = 0
    min_v_dist_m = math.inf
    v_centres = [((x + 0.5) * 0.3, (y + 0.5) * 0.3) for y, row in enumerate(world.layout)
                 for x, c in enumerate(row) if c == "v"]
    status, ended_on_own, t0 = {}, False, time.time()
    try:
        while r.status_code == 200 and time.time() - t0 < HARNESS_S:
            try:
                p = robot.get("/world/pose").json()
                t = robot.get("/world/truth").json()
                status = brain.get("/mission/status").json()
            except httpx.HTTPError:     # one missed poll, counted
                poll_errors += 1
                time.sleep(0.5)
                continue
            if p.get("usable"):
                poses += 1
                pose_on_v += on_v(world, p["x_m"], p["y_m"])
            if t.get("x_m") is not None:
                truths += 1
                truth_on_v += on_v(world, t["x_m"], t["y_m"])
                min_v_dist_m = min(min_v_dist_m, min(
                    math.hypot(t["x_m"] - vx, t["y_m"] - vy) for vx, vy in v_centres))
            if not status.get("running") and status.get("outcome") not in (None, "idle",
                                                                            "running"):
                ended_on_own = True
                break
            time.sleep(0.5)
        else:
            brain.post("/mission/stop")
    finally:
        final_map_known = None
        try:
            m = robot.get("/world/map").json()
            final_map_known = sum(c != -1 for c in m.get("cells") or [])
        except Exception:  # noqa: BLE001 -- the record is still written
            pass
        de._kill_ports()
    logs = {"robot": f"{run_dir}/explore_robot.log", "brain": f"{run_dir}/explore_brain.log"}
    errors, hazards, drop_hazards, hz_on_v = score_logs(logs, world)
    rec = {"house": HOUSE, "drop_mode_in_depth": drop_mode, "start": start,
           "ended_on_own": ended_on_own, "outcome": status.get("outcome"),
           "steps": status.get("step"), "wall_s": round(time.time() - t0, 1),
           "poses": poses, "poses_on_v": pose_on_v,
           "truth_samples": truths, "truth_on_v": truth_on_v, "poll_errors": poll_errors,
           "truth_min_dist_to_v_centre_m": round(min_v_dist_m, 3),
           "hazard_events": len(hazards), "drop_hazard_events": len(drop_hazards),
           "drop_hazards_in_v_cells": hz_on_v, "drop_hazards": drop_hazards[:50],
           "error_lines": errors, "final_map_known_cells": final_map_known,
           "explore": status.get("explore"), "survey": status.get("survey"),
           "rooms": status.get("rooms"), "run_dir": run_dir,
           "image": os.environ.get("ROS_IMAGE")}
    rec["S5_met"] = verdict(rec)
    with open(out_path, "w") as f:
        json.dump(rec, f, indent=1, default=str)
    print(json.dumps({k: v for k, v in rec.items() if k != "drop_hazards"}, indent=1,
                     default=str))


if __name__ == "__main__":
    if sys.argv[1] == "--rescore":
        r = rescore(sys.argv[2], *sys.argv[3:4])
        print(json.dumps({k: v for k, v in r.items() if k not in ("drop_hazards", "explore")},
                         indent=1, default=str))
    else:
        main(sys.argv[1])
