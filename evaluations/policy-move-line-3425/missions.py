# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.425 criteria 1-6: `frontier` missions, and the scene against the veto.

    python evaluations/policy-move-line-3425/missions.py run ROOT OUT.jsonl [--jobs=4] [--set=g4|fresh] [--cm=5|20]
    python evaluations/policy-move-line-3425/missions.py scene ROOT [--n=200]
    python evaluations/policy-move-line-3425/missions.py score OLD.jsonl NEW.jsonl

ROOT is the tree whose code runs: this one, or an unpacked `git archive` of the
commit before. `run`: 3.156.E's 20 G4 rows and 60 fresh starts, at a 5 and a
20 cm stop. `MissionRunner` -> `frontier` -> `robot/safety.py` -> `MockRobot`.
Every simulator step is judged by `tests/footprint_sweep.py`'s chassis
(ground truth). `scene`: at `--n` open poses a house, what `sensed_scene()`
says against what `check_and_execute("FORWARD")` does from the same pose.
"""
import json
import logging
import math
import os
import random
import sys
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOUSES = ("scaled_house", "home_first_floor", "complex_house")
FRESH, SEED, MAX_STEPS, LIMIT_S, CELL = 20, 3425, 300, 1200.0, 0.30
NEAR_CM = 1.0                       # tests/footprint_sweep.py's G_BAR_CM


def starts(which):
    if which == "g4":
        rows = json.loads((HERE.parent / "dock-3156e/g4-dev.json").read_text())
        return [(r["house"], r["start"]) for r in rows]
    from tests.dock_sweep import spread_starts
    return [(h, list(s)) for h in HOUSES for s in spread_starts(h, FRESH, seed=SEED)]


def mission(which, row, house, start, cm):
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from tests.footprint_sweep import truth
    grid = build_world(house)
    grid.x, grid.y, grid.theta = start[0], start[1], math.radians(start[2] - 90)
    robot = MockRobot(grid, render=False)
    runner = MissionRunner(robot, policy="frontier", world=MockWorld(grid), target_object="red backpack",
                           max_steps=MAX_STEPS, mission_time_limit_s=LIMIT_S, min_distance_cm=float(cm),
                           clock=lambda: grid.sim_time, idle=robot.pass_time, return_to_dock=False)
    seen = {"m": 0.0, "at": (grid.x, grid.y, grid.theta), "least": math.inf, "contacts": 0, "near": 0}
    step = robot.step

    def judged(dt):
        out = step(dt)
        at = (grid.x, grid.y, grid.theta)
        if at != seen["at"]:
            seen["m"] += math.hypot(at[0] - seen["at"][0], at[1] - seen["at"][1]) * CELL
            seen["at"] = at
            gap = truth(grid)[1]
            seen["least"] = min(seen["least"], gap)
            seen["contacts"] += gap <= 0.0
            seen["near"] += gap < NEAR_CM
        return out
    robot.step = judged
    runner.start()
    while runner.tick():
        pass
    s, history = runner.status(), runner.agent.history
    refused = [r for r in history if r.action == "FORWARD" and not r.executed]
    argued = [r for r in refused if r.scene.get("safest_direction") == "FORWARD"]
    # The refusals that ended it: the run of refused FORWARDs at the end.
    tail = []
    for r in reversed(history):
        if r.action != "FORWARD" or r.executed:
            break
        tail.append(r.scene.get("safest_direction") == "FORWARD")
    return {"set": which, "row": row, "house": house, "start": start, "cm": cm, "outcome": s["outcome"],
            "end_reason": s.get("end_reason"), "steps": s["step"], "metres": round(seen["m"], 4),
            "end": [round(grid.x, 4), round(grid.y, 4), round(grid.heading_deg, 2)],
            "refused": len(refused), "refused_scene_forward": len(argued),
            "ending_scene_forward": sum(tail), "contacts": seen["contacts"], "near_steps": seen["near"],
            "least_gap_cm": round(seen["least"], 2) if math.isfinite(seen["least"]) else None}


def scene_against_veto(house, k, n, cm):
    from brain.agent import ConstrainedAgent
    from robot.safety import SafetyViolation
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from tests.footprint_sweep import truth
    base = build_world(house)
    free = [(x, y) for y, line in enumerate(base.layout) for x, c in enumerate(line)
            if c != "#" and (x, y) not in base.solid_cells]
    rng, rows = random.Random(f"3425-{house}"), []
    while len(rows) < n:
        x, y = rng.choice(free)
        grid = build_world(house)
        grid.x, grid.y, grid.theta = x + rng.random(), y + rng.random(), rng.uniform(-math.pi, math.pi)
        if truth(grid)[1] <= 0.0:
            continue
        agent = ConstrainedAgent(MockRobot(grid, render=False), min_distance_cm=float(cm))
        says, cm_ahead = agent.sensed_scene({})["safest_direction"], agent.safety.forward_clearance()[0]
        try:
            agent.safety.check_and_execute("FORWARD")
            went = True
        except SafetyViolation:
            went = False
        rows.append((says == "FORWARD", went, cm_ahead))
    return {"house": house, "cm": cm, "poses": n, "went": sum(r[1] for r in rows),
            "says_forward_refused": sum(r[0] and not r[1] for r in rows),
            "says_stop_goes": sum(r[1] and not r[0] for r in rows),
            "disagree_at_cm": sorted(r[2] for r in rows if r[0] != r[1])[:5]}


def _job(a):
    logging.disable(logging.WARNING)
    return mission(*a[1:]) if a[0] == "run" else scene_against_veto(*a[1:])


def score(old, new):
    old, new = ([json.loads(x) for x in Path(p).read_text().splitlines()] for p in (old, new))
    at = lambda rows, w, cm: [r for r in rows if r["set"] == w and r["cm"] == cm]  # noqa: E731
    same = ("outcome", "end_reason", "steps", "metres", "end")
    for w in ("g4", "fresh"):
        for name, rows, cm in (("old", old, 20), ("old", old, 5), ("new", new, 5), ("new", new, 20)):
            rs = at(rows, w, cm)
            if rs:
                least = [r["least_gap_cm"] for r in rs if r["least_gap_cm"] is not None]
                print(json.dumps({"set": w, "arm": name, "cm": cm, "missions": len(rs),
                                  "found": sum(r["outcome"] == "found" for r in rs),
                                  "blocked": [r["row"] for r in rs if r["outcome"] == "blocked"],
                                  "metres": round(sum(r["metres"] for r in rs), 1),
                                  **{k: sum(r[k] for r in rs) for k in
                                     ("steps", "refused", "refused_scene_forward", "contacts", "near_steps")},
                                  "least_gap_cm": min(least, default=None)}))
        o20, n5 = at(old, w, 20), at(new, w, 5)
        print(json.dumps({"set": w, "criterion_1_failures": [
            b["row"] for a, b in zip(o20, n5) if b["outcome"] == "blocked" and a["outcome"] != "blocked"
            and b["ending_scene_forward"]], "blocked_for_another_reason": [
            b["row"] for a, b in zip(o20, n5) if b["outcome"] == "blocked" and not b["ending_scene_forward"]],
            "criterion_5_rows_that_differ": [a["row"] for a, b in zip(o20, at(new, w, 20))
                                             if any(a[k] != b[k] for k in same)]}))


def main(argv):
    opts = dict(a[2:].split("=") for a in argv if a.startswith("--"))
    verb, root, *rest = [a for a in argv if not a.startswith("--")]
    if verb == "score":
        return score(root, *rest)
    rest = [str(Path(p).resolve()) for p in rest]
    os.chdir(root)
    sys.path.insert(0, os.getcwd())
    cms = [int(opts["cm"])] if "cm" in opts else [5, 20]
    with Pool(int(opts.get("jobs", 4))) as pool:
        if verb == "scene":
            n = int(opts.get("n", 200))
            for r in pool.imap(_job, [("scene", h, 0, n, cm) for cm in cms for h in HOUSES]):
                print(json.dumps(r))
            return None
        todo = [("run", w, i, h, s, cm) for w in ([opts["set"]] if "set" in opts else ["g4", "fresh"])
                for i, (h, s) in enumerate(starts(w)) for cm in cms]
        with open(rest[0], "w") as f:
            for r in pool.imap(_job, todo, chunksize=1):
                f.write(json.dumps(r) + "\n")
                f.flush()


if __name__ == "__main__":
    main(sys.argv[1:])
