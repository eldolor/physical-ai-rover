#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.L: does live nav2 go back to the lip, with and without marks? A
diagnosis, uncounted; the section says what each outcome means.

    eval "$(python tools/plan_section.py env)"; export PICAR_ROS_NETWORK=host
    python evaluations/lip-mark-3260l/live.py OUT_DIR [ARM ...]

Each arm: a goal takes the robot to the lip (survey 1's (1.21, 11.66)) until it
is refused there, it reverses and turns right as survey 1's escapes did, the arm's marks go in through
PUT /world/hazards, and the next goal is sent. The watcher in the container
(`service/slam/probe/lip_probe.py watch`) logs the plans and the costmap.
"""
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evaluations/lip-escape-3260k"))
from route import lip_point                          # noqa: E402
from tests import demo_explore as demo               # noqa: E402

HOUSE = "home_first_floor_stairs"
LIP_GOAL, EAST, HOME, NORTH = (1.21, 11.66), (4.81, 12.51), (5.25, 11.55), (2.31, 7.86)
# Survey 1's stalls (truth poses, 3.424's lip-stalls-3428.jsonl), one a place.
SURVEY = [(2.743, 12.0, 283.3), (2.766, 11.925, 301.4), (2.75, 11.951, 307.8), (2.699, 11.914, 299.0),
          (2.744, 11.988, 315.9), (2.722, 11.98, 313.6)]
TOUR = [(4.9, 12.4), (4.05, 10.7), (3.9, 11.9)]      # both ends of the 30 cm dogleg at (4.05, 12.75), and the way north
BEFORE_LIP = [(3.9, 11.9), (3.25, 12.0)]            # so the lip is met from the east, as in survey 1
ARMS = {"east-none": (EAST, "none"), "east-one": (EAST, "one"), "east-all": (EAST, "all"),
        "home-none": (HOME, "none"), "home-one": (HOME, "one"), "home-all": (HOME, "all"),
        "north-none": (NORTH, "none"), "north-one": (NORTH, "one"), "north-all": (NORTH, "all"),
        "east-edge": (EAST, "edge"), "home-edge": (HOME, "edge"), "north-edge": (NORTH, "edge")}
# The near side as the drop guard's memory held it at one stop there (edge_read.py's first row), 8 cm apart.
EDGE = [(2.4, 11.74 + 0.08 * k) for k in range(8)]
# Under the server's own 3.0 s (robot/wedge_watch.py HOLD_S), so it lays no spot
# of its own and "none" means none: survey 1's stall 1 had none either.
REFUSED_S = 2.3
R_M, TTL_S = 0.27, 300.0


def main(out_dir, names):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    log = open(out / "run.jsonl", "w", buffering=1)

    def put(kind, **kw):
        row = {"t": round(time.time(), 2), "kind": kind, **kw}
        log.write(json.dumps(row) + "\n")
        print({k: v for k, v in row.items() if k != "samples"}, flush=True)

    r = demo.stack(HOUSE)
    subprocess.run(["docker", "cp", str(ROOT / "service/slam/probe/lip_probe.py"), f"{demo.CONTAINER}:/tmp/p.py"], check=True)
    subprocess.run(["docker", "exec", "-d", demo.CONTAINER, "bash", "-lc",
                    "source /opt/ros/jazzy/setup.bash; source /ws/install/setup.bash; "
                    f"export ROS_DOMAIN_ID={demo.ROS_DOMAIN}; python3 /tmp/p.py watch /tmp/watch.jsonl 2>/tmp/watch.err"], check=True)
    health = r.get("/health").json()
    put("up", min_distance_cm=health.get("min_distance_cm"), load=os.getloadavg())

    def truth():
        t = r.get("/world/truth").json()
        return [round(t["x_m"], 3), round(t["y_m"], 3), round(t["heading_deg"], 1)]

    def go(goal, limit, stop_on_veto=True):
        """Send a goal and follow it: (how it ended, the truth poses)."""
        reply = r.post("/world/goal", json={"x_m": goal[0], "y_m": goal[1]}).json()
        t0, seen = time.time(), []
        if not reply.get("accepted"):
            return f"not accepted: {reply}", seen
        while time.time() - t0 < limit:
            g = r.get("/world/goal").json()
            goal_now, vetoed = g.get("goal") or {}, g.get("vetoed")
            seen.append([round(time.time() - t0, 1), *truth(), (vetoed or {}).get("source"), (vetoed or {}).get("for_s")])
            if goal_now.get("state") not in ("active", "pending", None) and time.time() - t0 > 1.5:
                return str({k: goal_now.get(k) for k in ("state", "reason", "detail")}), seen
            if stop_on_veto and vetoed and (vetoed.get("for_s") or 0) >= REFUSED_S:
                r.delete("/world/goal")
                return f"vetoed: {vetoed}", seen
            time.sleep(0.25)
        r.delete("/world/goal")
        return "time", seen

    for g in TOUR:
        put("tour", goal=g, end=go(g, 60)[0], truth=truth())
    for name in names or list(ARMS):
        goal, marks = ARMS[name]
        r.put("/world/hazards", json={"spots": [], "map_id": None})
        time.sleep(2)
        for g in BEFORE_LIP:
            put("back", arm=name, goal=g, end=go(g, 60)[0], truth=truth())
        end, seen = go(LIP_GOAL, 60)
        put("to the lip", arm=name, end=end, truth=truth(), samples=seen)
        at_lip = truth()
        # An escape's REVERSE: half a second a command, until 25 cm back.
        why, t0 = None, time.time()
        while math.dist(truth()[:2], at_lip[:2]) < 0.25 and time.time() - t0 < 8:
            a = r.post("/action", json={"action": "REVERSE", "speed": 20, "duration": 0.5}).json()
            why = a.get("detail") if a.get("executed") is False else why
            time.sleep(0.4)
        r.post("/action", json={"action": "RIGHT", "angle": 90})        # the escape's OPEN turn
        t0 = time.time()
        while time.time() - t0 < 6 and abs((truth()[2] - at_lip[2] - 90 + 180) % 360 - 180) > 5:
            time.sleep(0.2)
        r.post("/action", json={"action": "STOP"})
        here = truth()
        spots = {"none": [], "one": [at_lip], "edge": [], "all": [at_lip, *SURVEY]}[marks]
        discs = [(*lip_point(p), R_M) for p in spots] if marks != "edge" else [(x, y, 0.20) for x, y in EDGE]
        told = r.put("/world/hazards", json={"map_id": None, "spots": [
            {"x_m": x, "y_m": y, "r_m": k, "ttl_s": TTL_S} for x, y, k in discs]}).json()
        time.sleep(2.5)                                   # the server's window for a person's drive, and the mask
        est = r.get("/world/pose").json()
        put("escaped", arm=name, truth=here, reverse_refused=why, told=told,
            pose=[est.get("x_m"), est.get("y_m"), est.get("heading_deg")])
        for k in range(8):                                # an unnamed driver outranks nothing for long
            end, seen = go(goal, 45)
            if not end.startswith("not accepted"):
                break
            time.sleep(1)
        put("sent", arm=name, goal=goal, end=end, truth=truth(), samples=seen, load=os.getloadavg())
    put("done")
    subprocess.run(["docker", "cp", f"{demo.CONTAINER}:/tmp/watch.jsonl", str(out / "watch.jsonl")])
    subprocess.run(["docker", "exec", demo.CONTAINER, "cat", "/tmp/watch.err"])
    demo._kill_ports()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
