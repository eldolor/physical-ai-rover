"""3.446.A design probe: missions with the readings of `PICAR_3446`. Simulator, in process.

    PICAR_3446=<parts> python evaluations/sim-depth-bumper-3446/missions.py rule <stop_cm> [seed] [starts]
    PICAR_3446=<parts> python evaluations/sim-depth-bumper-3446/missions.py explore <lo> <hi>

rule: the rule-based MissionAgent for the red backpack (120 steps), random free starts and
headings in three houses. Found, FORWARDs refused, floor covered (30 cm cells stood in),
path length, least gap (ground truth, after every step).
explore: tests/procthor_sweep.py's run_house() over usable ProcTHOR houses [lo, hi).
"""
import logging
import math
import random
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

import candidate

logging.disable(logging.CRITICAL)
from brain.agent import MissionAgent  # noqa: E402
from brain.memory import MissionMemory  # noqa: E402
from sim.maps import build_world  # noqa: E402
from sim.mock_robot import MockRobot  # noqa: E402
from sim.mock_world import MockWorld  # noqa: E402
from tests import footprint_sweep as fs  # noqa: E402

HOUSES = ("starter_house", "scaled_house", "home_first_floor")
TARGET = "red backpack"
STEPS = 120


def rule(job):
    house, x, y, h, stop = job
    w = build_world(house)
    w.x, w.y, w.theta = x, y, math.radians(h)
    robot = MockRobot(w, render=False)
    agent = MissionAgent(robot, MissionMemory(mission="m", target_object=TARGET),
                         min_distance_cm=stop, world=MockWorld(w))
    cells, least = set(), math.inf
    for _ in range(STEPS):
        agent.step()
        cells.add((w.robot_x, w.robot_y))
        least = min(least, fs.truth(w)[1])
        if agent.memory.is_complete():
            break
    refused = sum(e.action == "FORWARD" and not e.executed for e in agent.history)
    return dict(house=house, found=agent.memory.found, steps=len(agent.history), cells=len(cells),
                refused=refused, metres=robot.get_odometry()["distance_m"], least=least)


def main():
    parts = candidate.PARTS or "none"
    with ProcessPoolExecutor(4) as pool:
        if sys.argv[1] == "explore":
            from sim.maps.procthor import usable
            from tests.procthor_sweep import run_house
            rs = list(pool.map(run_house, usable()[int(sys.argv[2]):int(sys.argv[3])]))
            candidate.keep(f"explore-{sys.argv[2]}-{sys.argv[3]}", rs)
            print(f"parts {parts}, explore: {dict(Counter(r['outcome'] for r in rs))}, "
                  f"goals {sum(r.get('goals') or 0 for r in rs)}, ticks {sum(r.get('ticks', 0) for r in rs)}")
            return
        stop, seed, n = float(sys.argv[2]), int((sys.argv[3:] or [5])[0]), int((sys.argv[4:] or [40])[0])
        rng = random.Random(seed)
        jobs = [(h, x, y, rng.randrange(0, 360, 15), stop) for h in HOUSES for x, y in fs.starts(h, n, seed)]
        rs = list(pool.map(rule, jobs, chunksize=2))
        candidate.keep(f"missions-{stop:g}cm-{seed}", [{"job": j, **r} for j, r in zip(jobs, rs)])
        print("finds", "".join("1" if r["found"] else "0" for r in rs))    # by start: pair the arms
    for h in HOUSES + ("all",):
        r = [v for v in rs if h in (v["house"], "all")]
        k = len(r)
        print(f"parts {parts}, stop {stop:g}, {h}: found {sum(v['found'] for v in r)}/{k}, "
              f"mean cells {sum(v['cells'] for v in r) / k:.2f}, mean m {sum(v['metres'] for v in r) / k:.2f}, "
              f"steps {sum(v['steps'] for v in r) / k:.1f}, FORWARDs refused {sum(v['refused'] for v in r)}, "
              f"least gap {min(v['least'] for v in r):.2f}")


if __name__ == "__main__":
    main()
