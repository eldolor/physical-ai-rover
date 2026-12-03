# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.252 amendment 3 (desktop D-7): N6's owed explore survey over nav2 on
`scaled_house` with `SIM_DEPTH_PHANTOM=0.6` (the P arm) and
`EXPLORE_HAZARDS=depth`, through the brain's HTTP API, on
`tests/demo_explore.py`'s full stack (robot server, brain, ROS container).
Adapted from 3.249's `evaluations/drops-3249/live_s5.py`.

    eval "$(python tools/plan_section.py env 3.252)"
    PICAR_ROS_NETWORK=host python tools/desktop_lock.py exclusive --why 3.252 -- \\
        python evaluations/near-field-3252/live_p.py <out.json>
    python evaluations/near-field-3252/live_p.py --rescore <out.json> [logdir]

Bars (the plan file's amendment 3, written before the run):
  L1 ends on its own; 0 ERROR lines; /depth's floor carries 20-23.5 cm zones
  L2 0 hazard move refusals naming a hazard > 3 cm inside the outline; 0 live
     band hazards > 3 cm inside the outline at each hazard/hazards_swept event
  L3 0 LEFT/RIGHT hazard move refusals for a hazard on open floor
  L4 coverage >= 0.90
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

from brain import explore as ex  # noqa: E402
from sim.maps import build_world  # noqa: E402
from tests import demo_explore as de  # noqa: E402

HOUSE = "scaled_house"
PHANTOM = "0.6"
LIMIT_S = 1800
HARNESS_S = LIMIT_S + 300
CLEAN_ENDS = ("exhausted", "out_of_budget")
ERROR_MARKS = ("ERROR", "Traceback", "Exception in")
INSET_M = 0.03
COVERAGE_BAR = 0.90
LINE = re.compile(r" explore (\{.*\})\s*$")


def _open(path):
    if not os.path.exists(path) and os.path.exists(path + ".gz"):
        return gzip.open(path + ".gz", "rt", errors="replace")
    return open(path, errors="replace")


def open_floor(world, x, y):
    """The sweep's rule: the point's cell and the 8 around it hold no wall
    and no solid (scaled_house has no low object)."""
    i, j = math.floor(x / 0.3), math.floor(y / 0.3)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            cx, cy = i + dx, j + dy
            if not (0 <= cy < len(world.layout) and 0 <= cx < len(world.layout[cy])):
                return False
            if world.layout[cy][cx] == "#" or (cx, cy) in world.objects:
                return False
    return True


def inside(pt, pose):
    body = ex._chassis(pose[0], pose[1], pose[2], __import__("tests.rover_geometry", fromlist=["BODY"]).BODY.footprint)
    return ex._point_gap(pt, body) < -INSET_M


def score_logs(logs, world):
    errors = {}
    for k, v in logs.items():
        with _open(v) as f:
            errors[k] = sum(any(m in line for m in ERROR_MARKS) for line in f)
    with _open(logs["robot"]) as f:
        band_refusals = sum("floor_band" in line for line in f)
    events = []
    with _open(logs["brain"]) as f:
        for line in f:
            m = LINE.search(line)
            if m:
                try:
                    events.append(json.loads(m.group(1)))
                except ValueError:
                    continue
    live, nxt = {}, 0          # id -> (x, y, source)
    marked = swept = resets = 0
    checks = inside_at_checks = 0
    inside_examples = []
    ref = {"turn": {"inside": 0, "open": 0, "other": 0, "unknown": 0},
           "straight": {"inside": 0, "open": 0, "other": 0, "unknown": 0}}
    for e in events:
        ev = e.get("event")
        if ev == "hazards_reset":
            live, nxt = {}, 0
            resets += 1
        elif ev == "hazard":
            live[f"hazard-{nxt}"] = (e["x_m"], e["y_m"], e.get("source"))
            nxt += 1
            marked += 1
        elif ev == "hazards_swept":
            for i in e.get("ids") or ():
                live.pop(i, None)
            swept += e.get("n", 0)
        if ev in ("hazard", "hazards_swept") and e.get("pose"):
            checks += 1
            ins = [i for i, (x, y, src) in live.items()
                   if src in ex.SWEPT_SOURCES and inside((x, y), e["pose"])]
            if ins:
                inside_at_checks += 1
                inside_examples.append({"t": e["t"], "pose": e["pose"], "ids": ins[:5]})
        if ev == "hazard_move_refused":
            way = "turn" if e.get("action") in ("LEFT", "RIGHT") else "straight"
            h = live.get(e.get("hazard"))
            if h is None or not e.get("pose"):
                kind = "unknown"
            elif inside((h[0], h[1]), e["pose"]):
                kind = "inside"
            elif open_floor(world, h[0], h[1]):
                kind = "open"
            else:
                kind = "other"
            ref[way][kind] += 1
    counts = {}
    for e in events:
        counts[e.get("event")] = counts.get(e.get("event"), 0) + 1
    return {"error_lines": errors, "robot_floor_band_lines": band_refusals,
            "explore_events": len(events), "event_counts": counts,
            "hazards_marked": marked, "hazards_swept": swept, "hazards_resets": resets,
            "inside_checks": checks, "inside_at_checks": inside_at_checks,
            "inside_examples": inside_examples[:20], "hazard_move_refusals": ref}


def verdict(rec):
    ref = rec["hazard_move_refusals"]
    return {
        "L1": bool(rec["ended_on_own"] and rec["outcome"] in CLEAN_ENDS
                   and not any(rec["error_lines"].values())
                   and rec["floor_zones_20_23_5_cm"] > 0),
        "L2": ref["turn"]["inside"] + ref["straight"]["inside"] == 0
        and rec["inside_at_checks"] == 0,
        "L3": ref["turn"]["open"] == 0,
        "L4": rec["coverage"] is not None and rec["coverage"] >= COVERAGE_BAR,
    }


def rescore(out_path, log_dir=None):
    with open(out_path) as f:
        rec = json.load(f)
    world = build_world(rec["house"])
    if log_dir is None:
        log_dir = rec["run_dir"]
        if not os.path.isdir(log_dir):
            log_dir = os.path.join(os.path.dirname(os.path.abspath(out_path)), "live-logs")
    rec.update(score_logs({"robot": f"{log_dir}/explore_robot.log",
                           "brain": f"{log_dir}/explore_brain.log"}, world))
    rec["bars"] = verdict(rec)
    with open(out_path, "w") as f:
        json.dump(rec, f, indent=1, default=str)
    return rec


def main(out_path):
    os.environ["SIM_DEPTH_PHANTOM"] = PHANTOM
    os.environ["EXPLORE_HAZARDS"] = "depth"
    world = build_world(HOUSE)
    load_before = os.getloadavg()
    robot = de.stack(HOUSE)
    run_dir = de.RUN_DIR
    brain = httpx.Client(base_url=f"http://127.0.0.1:{de.BRAIN}", timeout=60)
    depth = robot.get("/depth").json()
    floor = (depth.get("floor") or {}) if isinstance(depth, dict) else {}
    near = [z["distance_cm"] for z in floor.get("zones") or ()
            if z.get("status") == "range" and z.get("distance_cm") is not None
            and 20.0 <= z["distance_cm"] <= 23.5]
    r = brain.post("/mission/start", json={"job": "survey", "policy": "explore",
                                           "mission_time_limit_s": LIMIT_S})
    start = {"status": r.status_code, "body": r.text[:300]}
    status, ended_on_own, t0, poll_errors, loads = {}, False, time.time(), 0, []
    cov = None
    try:
        while r.status_code == 200 and time.time() - t0 < HARNESS_S:
            try:
                status = brain.get("/mission/status").json()
            except httpx.HTTPError:
                poll_errors += 1
                time.sleep(1)
                continue
            if int(time.time() - t0) % 60 == 0:
                loads.append(round(os.getloadavg()[0], 2))
            if not status.get("running") and status.get("outcome") not in (None, "idle",
                                                                            "running"):
                ended_on_own = True
                break
            time.sleep(1)
        else:
            brain.post("/mission/stop")
    finally:
        try:
            cov = de.coverage(robot, HOUSE)
        except Exception:  # noqa: BLE001 -- the record is still written
            pass
        de._kill_ports()
    rec = {"house": HOUSE, "phantom": PHANTOM, "explore_hazards": "depth",
           "image": os.environ.get("ROS_IMAGE"), "load_before": [round(v, 2) for v in load_before],
           "load_samples_1min": loads, "floor_zones_20_23_5_cm": len(near),
           "start": start, "ended_on_own": ended_on_own, "outcome": status.get("outcome"),
           "end_reason": status.get("end_reason"), "steps": status.get("step"),
           "wall_s": round(time.time() - t0, 1), "poll_errors": poll_errors,
           "coverage": cov, "explore": status.get("explore"), "survey": status.get("survey"),
           "run_dir": run_dir}
    rec.update(score_logs({"robot": f"{run_dir}/explore_robot.log",
                           "brain": f"{run_dir}/explore_brain.log"}, world))
    rec["bars"] = verdict(rec)
    with open(out_path, "w") as f:
        json.dump(rec, f, indent=1, default=str)
    print(json.dumps({k: v for k, v in rec.items() if k not in ("inside_examples", "explore")},
                     indent=1, default=str))


if __name__ == "__main__":
    if sys.argv[1] == "--rescore":
        out = rescore(sys.argv[2], *sys.argv[3:4])
        print(json.dumps({k: v for k, v in out.items() if k not in ("inside_examples", "explore")},
                         indent=1, default=str))
    else:
        main(sys.argv[1])
