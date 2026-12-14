# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.374.A (CLAUDE.md section 7 rule 2): one A0 find of a lidar-height target
on the live local stack through the brain's HTTP API -- `tests/demo_explore.py`'s
full stack (robot server, brain, ROS container with nav2), complex_house_hazards,
target `shoes` at the lidar's plane (`SIM_LIDAR_GRAZE=shoes`), policy explore
with perception's sightings (`EXPLORE_SIGHT=perception`), identity by the
geometry (`sim_arrival_confirm: geometry`, the default), and no 0.9 m found
list on the frames (`SIM_OBJECTS_VISIBLE=off`, amendment 1). main() sets all
three.

    eval "$(python tools/plan_section.py env)"
    PICAR_ROS_NETWORK=host ROS_IMAGE=vision-picar-ros:latest \\
        python tools/desktop_lock.py exclusive --why 3.374.A -- \\
        python evaluations/arrival-3374/live.py evaluations/arrival-3374/results/live-A0.json

Records numbers only (outcome, arrivals judged, closest approach); the
mission's own status file (with its map) stays in EXPLORE_LOGDIR, out of Git.
"""

import json
import math
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

HOUSE = "complex_house_hazards"
TARGET = "shoes"


def main(out):
    os.environ.update(SIM_LIDAR_GRAZE=TARGET, EXPLORE_SIGHT="perception", SIM_OBJECTS_VISIBLE="off")
    os.environ.pop("SIM_LIDAR_GRAZE_SEED", None)
    from tests import demo_explore as de
    robot = de.stack(HOUSE)
    try:
        target_at = [(o["x"], o["y"]) for o in robot.get("/sim/objects").json()["objects"]
                     if o["name"] == TARGET]
        t0 = time.time()
        res = de.run_mission(robot, HOUSE, policy="explore", target=TARGET, max_steps=2000)
        if "status_file" not in res:
            # The start was refused: keep the brain's reason (review).
            raise RuntimeError(f"mission start refused: {res}")
        with open(os.path.join(de.RUN_DIR or de.LOGDIR, res["status_file"])) as f:
            status = json.load(f)
        verdicts = status.get("arrival_verdicts") or []
        lines = status.get("full_log") or []
        truth = robot.get("/world/truth").json()
        x, y = truth["x_m"] / 0.3, truth["y_m"] / 0.3
        end_m = min((math.hypot(max(c[0] - x, 0, x - c[0] - 1), max(c[1] - y, 0, y - c[1] - 1))
                     * 0.3 for c in target_at), default=None)
        rec = {"house": HOUSE, "target": TARGET, "outcome": res.get("outcome"),
               "seconds": res.get("seconds"), "steps": res.get("steps"),
               # The running number, not the kept list (50 at most; review).
               "arrivals_judged": verdicts[-1].get("n", len(verdicts)) if verdicts else 0,
               "verdicts": [{k: v.get(k) for k in ("tier", "confirmed")} for v in verdicts],
               # Perception's sightings were in use: only `PerceptionSight` over
               # `FrameReportedPipeline` reports this (review: the status
               # carries no `sight_from`).
               "perception_source": (status.get("perception") or {}).get("crop_source"),
               "goals_sent": (status.get("explore") or {}).get("goals_sent"),
               "end_target_m": None if end_m is None else round(end_m, 3),
               "min_gap_cm": res.get("min_gap_cm"), "contact_samples": res.get("contact_samples"),
               "arrival_lines": sum("arriv" in str(line) for line in lines),
               "wall_s": round(time.time() - t0)}
    finally:
        de._kill_ports()
    if rec["perception_source"] != "frame_reported":
        raise RuntimeError(f"not perception's sightings: {rec['perception_source']!r}")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w") as f:
        json.dump(rec, f, indent=1)
    print(json.dumps(rec), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
