# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.423 criterion 4: which rooms an in-process survey enters at a 5 cm and a
20 cm stop distance, and how near a wall it stands.

    python evaluations/remeasure-5cm-3423/survey_rooms.py OUT.jsonl [HOUSE:STARTS ...] [--jobs=4]
    python evaluations/remeasure-5cm-3423/survey_rooms.py --map-cells

`MissionRunner` -> explore -> `MockRobot`, `tests/test_explore.py`'s `FakeNav`
for nav2, `survey_sweep`'s starts. Per survey: how it ended, the rooms the
robot's centre was in after a tick, the share of each room not entered that
the map shows, the least ground-truth gap (`tests/footprint_sweep.py`'s
chassis) over every pose stood at, and where that pose came from: the goal, its
distance to the nearest occupied face. `FakeNav.get_goal()` writes the goal into
the simulator's pose: nothing drives there and no veto is asked, so the gap is
the goal's own clearance on the simulator's 30 cm map, never a contact driven to.

`--map-cells`: the same goal rule's least clearance to a wall's face on a map
of 5 cm cells (SLAM's), over the goal stops of `test_small_rooms_3173`'s map.
"""
import json
import logging
import math
import sys
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CELL_CM = 30.0
DEFAULT = ("home_first_floor:3", "scaled_house:3", "complex_house:3")


def _wall_cm(world, x_m, y_m):
    """Ground truth: a point to the nearest occupied square's face; None past 90 cm."""
    from tests import footprint_sweep as fs
    x, y = x_m * 100 / CELL_CM, y_m * 100 / CELL_CM
    return min((fs._point_square(x, y, b) * CELL_CM for b in fs.occupied_near(world, x, y, 3)), default=None)


def rooms_of(world):
    return {c: n for n, cs in sorted(world.rooms.items(), key=lambda kv: -len(kv[1])) for c in cs}


def survey(house, k, n_starts, stop_cm):
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from tests import footprint_sweep as fs
    from tests import survey_sweep as sw
    from tests.demo_explore import reachable_cells
    from tests.test_explore import FakeNav
    (cx, cy), theta, _ = sw.starts(house, n_starts)[k]
    grid, truth = build_world(house), build_world(house)
    grid.x, grid.y, grid.theta = cx + 0.5, cy + 0.5, theta
    room, robot, world = rooms_of(truth), MockRobot(grid, render=False), MockWorld(grid)
    runner = MissionRunner(robot, job="survey", policy="explore", navigator=FakeNav(robot), world=world,
                           min_distance_cm=stop_cm, mission_time_limit_s=sw.TIME_LIMIT_S,
                           clock=lambda: grid.sim_time, idle=robot.pass_time)
    runner.start()
    entered, least, last = set(), None, None
    for _ in range(sw.TICK_CAP):
        here = room.get((int(math.floor(grid.x)), int(math.floor(grid.y))))
        entered.add(here)
        pose = (grid.x, grid.y, grid.theta)
        if pose != last:
            last = pose
            gap = fs.truth(grid)[1]
            if math.isfinite(gap) and (least is None or gap < least["gap_cm"]):
                wall = _wall_cm(truth, grid.x * 0.3, grid.y * 0.3)
                least = {"gap_cm": round(gap, 2), "room": here, "x_m": round(grid.x * 0.3, 3),
                         "y_m": round(grid.y * 0.3, 3), "heading_deg": round(grid.heading_deg, 1),
                         "centre_to_face_cm": None if wall is None else round(wall, 2)}
        if not runner.tick():
            break
    entered.discard(None)
    goals = {}
    for e in runner.agent.events:
        if e.get("event") == "goal_sent":
            goals.setdefault(e["kind"], []).append(_wall_cm(truth, *e["goal"]))
    m, reach = world.get_map(), reachable_cells(truth)
    seen = {}
    for name in sorted(set(truth.rooms) - entered):
        cells = [c for c in truth.rooms[name] if c in reach]
        seen[name] = round(sum(m["cells"][y * m["width"] + x] != -1 for x, y in cells) / max(1, len(cells)), 3)
    return {"house": house, "start": k, "stop_cm": stop_cm, "outcome": runner.status()["outcome"],
            "entered": len(entered), "rooms": len(truth.rooms), "not_entered_seen": seen,
            "coverage": sw.coverage(truth, m), "least_gap": least, "sim_s": round(grid.sim_time),
            "goals": {q: {"n": len(v), "least_centre_to_face_cm": round(min((c for c in v if c is not None), default=90.0), 1)} for q, v in goals.items()}}


def _job(a):
    logging.disable(logging.ERROR)
    return survey(*a)


def map_cells():
    from brain.frontier import reach
    from tests.rover_geometry import (FOOTPRINT_LENGTH_M, FOOTPRINT_WIDTH_M, PASS_CLEARANCE_M,
                                      leave_clearance_m)      # 3.45's rule, moved by 3.428
    from tests.test_small_rooms_3173 import POSE, RES, _map
    from world.interface import CELL_OCCUPIED
    m = _map()
    w = m["width"]
    occ = [(i % w, i // w) for i, c in enumerate(m["cells"]) if c == CELL_OCCUPIED]
    for stop_cm in (5.0, 20.0):
        leave = leave_clearance_m(stop_cm, FOOTPRINT_LENGTH_M)
        r = reach(m, POSE["x_m"], POSE["y_m"], clearance_m=leave, pass_m=PASS_CLEARANCE_M)
        least = min(math.hypot(max(abs(c % w - i) - 0.5, 0), max(abs(c // w - j) - 0.5, 0))
                    for c in r.order.tolist() for i, j in occ
                    if abs(c % w - i) < 9 and abs(c // w - j) < 9) * RES * 100
        print(json.dumps({"map_cell_cm": RES * 100, "stop_cm": stop_cm, "goal_clearance_cm": round(leave * 100, 2),
                          "goal_stops": len(r), "least_centre_to_face_cm": round(least, 2),
                          "half_diagonal_cm": round(math.hypot(FOOTPRINT_LENGTH_M, FOOTPRINT_WIDTH_M) * 50, 2)}))


def main(argv):
    if "--map-cells" in argv:
        return map_cells()
    jobs = next((int(a.split("=")[1]) for a in argv if a.startswith("--jobs=")), 4)
    out, *houses = [a for a in argv if not a.startswith("--")]
    todo = [(h, k, int(n), cm) for h, n in (x.rsplit(":", 1) for x in houses or DEFAULT)
            for k in range(int(n)) for cm in (5.0, 20.0)]
    with Pool(jobs) as pool, open(out, "w") as f:
        for row in pool.imap(_job, todo, chunksize=1):
            f.write(json.dumps(row) + "\n")


if __name__ == "__main__":
    main(sys.argv[1:])
