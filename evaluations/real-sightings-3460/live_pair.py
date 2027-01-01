# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.460.C's live pair: one find and its second find through the brain's HTTP
API on the full stack (robot server, brain, ROS container with nav2). Not
judged: it shows the wiring holds over HTTP. SIMULATOR: no detector runs; the
sightings are the simulator's own, with no error.

    eval "$(python tools/plan_section.py env)"
    PICAR_ROS_NETWORK=host python evaluations/real-sightings-3460/live_pair.py OUT.json

`tests/demo_explore.py`'s stack (it takes the desktop lock), on
complex_house_hazards, `inventory_sight`, `explore_floor_range` and
`arrival_low_target` on. The first find goes home to the dock and the second
starts there, on the same servers and map. The inventory stays in a folder of
this run; nothing is uploaded.
"""
import glob
import json
import math
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
HOUSE, TARGET, CELL_M = "complex_house_hazards", "cable", 0.30


def explore_events(run_dir):
    """The brain's `explore {json}` lines so far, in order."""
    out = []
    for path in sorted(glob.glob(f"{run_dir}/*brain*.log"), key=os.path.getmtime):
        for line in open(path, errors="replace"):
            at = line.find("explore {")
            if at >= 0:
                try:
                    out.append(json.loads(line[at + len("explore "):]))
                except ValueError:
                    continue
    return out


def main(out, target=TARGET):
    if os.path.exists(out):
        raise SystemExit(f"{out} exists: never overwritten")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    from tests import demo_explore as de
    inv_dir = os.path.join(de.LOGDIR, f"inventory-pair-{int(time.time())}")
    os.makedirs(inv_dir)
    os.environ.update(INVENTORY_SIGHT="on", EXPLORE_FLOOR_RANGE="on", ARRIVAL_LOW_TARGET="on",
                      EXPLORE_SIGHT="perception", SIM_DETECTION_BOX="on", SIM_OBJECTS_VISIBLE="off",
                      INVENTORY_DIR=inv_dir, INVENTORY_BUCKET="")
    de.heavy_lock()             # first: the cleanup below must not reach another run's stack
    rows, had, home = [], 0, None
    try:
        robot = de.stack(HOUSE)
        for which in ("first", "second"):
            began = robot.get("/world/truth").json()
            files = set(glob.glob(f"{inv_dir}/**/*.json", recursive=True))
            res = de.run_mission(robot, HOUSE, policy="explore", target=target, max_steps=100000)
            if "status_file" not in res:
                raise RuntimeError(f"mission start refused: {res}")
            time.sleep(4)                                   # the inventory's save thread
            events = explore_events(de.RUN_DIR or de.LOGDIR)
            mine, had = events[had:], len(events)
            goals = [e for e in mine if e.get("event") == "goal_sent"]
            new = [json.load(open(p)) for p in
                   sorted(set(glob.glob(f"{inv_dir}/**/*.json", recursive=True)) - files, key=os.path.getmtime)]
            reports = [r for r in new if isinstance(r, dict) and "reported" in r]
            report = reports[-1] if reports else {}
            things = [((x + .5) * CELL_M, (y + .5) * CELL_M) for x, y in res["target_at"]]
            rows.append({
                "find": which, "house": HOUSE, "target": target,
                **{f: res.get(f) for f in ("outcome", "seconds", "steps", "travel_m", "min_gap_cm", "contact_samples")},
                # The second starts at the dock only if the first got home: these two say so.
                "start_to_target_m": round(min(math.dist((began["x_m"], began["y_m"]), t) for t in things), 2),
                "start_to_first_start_m": round(math.dist(
                    (began["x_m"], began["y_m"]), home := home or (began["x_m"], began["y_m"])), 2),
                "goals": len(goals), "first_goal": goals[0].get("kind") if goals else None,
                "recalls": sum(e.get("event") == "recall" for e in mine) + sum(g.get("kind") == "recall" for g in goals),
                "sight_frames": report.get("sight_frames"),
                "frame_id_kept": bool(report.get("frame_id")),
                # Truth and the map may differ by SLAM's start: read as a hint.
                "target_rows": [{"belief": r["belief"], "sight": r.get("sight"), "where": where,
                                 "off_m": round(min(math.dist((r["x_m"], r["y_m"]), t) for t in things), 2)}
                                for where in ("reported", "candidates") for r in report.get(where, [])
                                if r["label"] == target]})
            print(json.dumps(rows[-1]), flush=True)
    finally:
        de._kill_ports()
        if rows:
            with open(out, "w") as f:
                json.dump({"note": "simulator, no detector runs here; not judged", "rows": rows}, f, indent=1)
                f.write("\n")


if __name__ == "__main__":
    main(*sys.argv[1:])
