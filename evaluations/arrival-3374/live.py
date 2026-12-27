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

3.374.B: `--arm A2` turns `arrival_low_target` on (`ARRIVAL_LOW_TARGET=on`)
and draws the frames' pixel boxes (`SIM_DETECTION_BOX=on`), and counts the
brain log's `arrival_frame` lines (B5). The live sim's looks level the tilt
(3.220.C) and its robot server takes no tilt, so the live A2 runs at tilt 0:
B2-B5 without B1.

    ... live.py evaluations/arrival-3374/results/live-A2.json --arm A2

3.374.C: `--arm A3` is A2 with `EXPLORE_FLOOR_RANGE=on` (C9).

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


def main(out, arm="A0"):
    os.environ.update(SIM_LIDAR_GRAZE=TARGET, EXPLORE_SIGHT="perception", SIM_OBJECTS_VISIBLE="off")
    os.environ.pop("SIM_LIDAR_GRAZE_SEED", None)
    if arm in ("A2", "A3"):
        os.environ.update(ARRIVAL_LOW_TARGET="on", SIM_DETECTION_BOX="on")
    elif arm != "A0":
        raise SystemExit(f"--arm must be A0, A2 or A3; got {arm!r}")
    os.environ["EXPLORE_FLOOR_RANGE"] = "on" if arm == "A3" else "off"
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
               "wall_s": round(time.time() - t0), "arm": arm}
        if arm in ("A2", "A3"):
            frames = []
            floor_range_on = False         # C9: the key took (MissionRunner's own line)
            with open(os.path.join(de.RUN_DIR or de.LOGDIR, "explore_brain.log")) as f:
                for line in f:
                    floor_range_on = floor_range_on or "explore_floor_range on: camera geometry" in line
                    at = line.find("arrival_frame ")
                    if at >= 0:
                        try:
                            frames.append(json.loads(line[at + len("arrival_frame "):]))
                        except ValueError:
                            frames.append({})
            rec["explore_floor_range_on"] = floor_range_on
            rec["arrival_frame_lines"] = len(frames)
            rec["arrival_frame_missions"] = sorted({str(fr.get("mission")) for fr in frames})
            rec["arrived_frames"] = sum(fr.get("state") == "arrived" for fr in frames)
            rec["range_from"] = {k: sum(fr.get("range_from") == k for fr in frames)
                                 for k in sorted({str(fr.get("range_from")) for fr in frames})}
    finally:
        de._kill_ports()
    if rec["perception_source"] != "frame_reported":
        raise RuntimeError(f"not perception's sightings: {rec['perception_source']!r}")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w") as f:
        json.dump(rec, f, indent=1)
    print(json.dumps(rec), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[sys.argv.index("--arm") + 1] if "--arm" in sys.argv else "A0")
