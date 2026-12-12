# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.358.A (CLAUDE.md section 7 rule 2): one A0 find on the hazard course on
the live local stack through the brain's HTTP API -- `tests/demo_explore.py`'s
full stack (robot server, brain, ROS container with nav2), `SIM_MAP=
hazard_course` with its camera model (a dumbbell reads as "toy car", its
range a floor cast with a pitch error, seed 0), policy explore with camera
hazards (`EXPLORE_HAZARDS=camera`), perception's sightings
(`EXPLORE_SIGHT=perception`) and no 0.9 m found list (`SIM_OBJECTS_VISIBLE=
off`). main() sets them.

    eval "$(python tools/plan_section.py env)"
    PICAR_ROS_NETWORK=host ROS_IMAGE=vision-picar-ros:latest \\
        python tools/desktop_lock.py exclusive --why 3.358.A -- \\
        python evaluations/hazard-course-3358/live.py evaluations/hazard-course-3358/results/live-A0.json

Records numbers only; the mission's own status file (with its map) stays
in EXPLORE_LOGDIR, out of Git.
"""

import json
import math
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

HOUSE = "hazard_course"


def _brain_events(run_dir):
    """Camera hazards and explore's own refusals, counted in the brain's log."""
    path = os.path.join(run_dir, "explore_brain.log")
    text = open(path).read() if os.path.exists(path) else ""
    return {"camera_hazards": sum(1 for line in text.splitlines()
                                  if '"event": "hazard"' in line and '"source": "camera"' in line),
            "hazard_moves_refused": text.count('"event": "hazard_move_refused"')}


def main(out):
    from sim.maps import hazard_course as hc
    os.environ.update(EXPLORE_HAZARDS="camera", EXPLORE_SIGHT="perception",
                      SIM_OBJECTS_VISIBLE="off", SIM_CAMERA_PITCH_SEED="0")
    for var in ("SIM_LIDAR_GRAZE", "SIM_FLOOR_RANGE_SIGMA", "SIM_LOW_SCATTER",
                "SIM_START_TURN_DEG", "SIM_CAMERA_PITCH_SIGMA_DEG"):
        os.environ.pop(var, None)
    from tests import demo_explore as de
    robot = de.stack(HOUSE)
    try:
        t0 = time.time()
        res = de.run_mission(robot, HOUSE, policy="explore", target=hc.TARGET, max_steps=2000)
        if "status_file" not in res:
            raise RuntimeError(f"mission start refused: {res}")
        with open(os.path.join(de.RUN_DIR or de.LOGDIR, res["status_file"])) as f:
            status = json.load(f)
        verdicts = status.get("arrival_verdicts") or []
        truth = robot.get("/world/truth").json()
        x, y = truth["x_m"] / 0.3, truth["y_m"] / 0.3
        c = hc.SHOES
        end_m = math.hypot(max(c[0] - x, 0, x - c[0] - 1), max(c[1] - y, 0, y - c[1] - 1)) * 0.3
        rec = {"house": HOUSE, "target": hc.TARGET,
               # Seed 0 starts the draws; it does not fix them on a live
               # server, whose frames more than one caller asks for (review).
               "pitch_seed": 0, "pitch_seed_fixes_run": False,
               "outcome": res.get("outcome"),
               "seconds": res.get("seconds"), "steps": res.get("steps"),
               "arrivals_judged": verdicts[-1].get("n", len(verdicts)) if verdicts else 0,
               "perception_source": (status.get("perception") or {}).get("crop_source"),
               "goals_sent": (status.get("explore") or {}).get("goals_sent"),
               # Explore's events are in the brain's log, not the status (review
               # of the first live run, whose status carried none of them).
               **_brain_events(de.RUN_DIR or de.LOGDIR),
               "return": (status.get("return") or {}).get("state"),
               "end_target_m": round(end_m, 3),
               "min_gap_cm": res.get("min_gap_cm"), "contact_samples": res.get("contact_samples"),
               "wall_s": round(time.time() - t0)}
    finally:
        de._kill_ports()
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w") as f:
        json.dump(rec, f, indent=1)
    print(json.dumps(rec), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
