"""S8 diagnosis: rerun S2's sweep (spacing + doors, cap 60, sim room as source)
and classify every missed cell of every room, keeping the state for later."""
import json, sys, pickle, time
import numpy as np
from collections import Counter
from control.mission_runner import MissionRunner
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld
from tests.demo_explore import reachable_cells
from tests.test_explore import FakeNav
from tests import survey_sweep as ss
from brain import room_labels as rl

def trace(house, start):
    grid = build_world(house)
    if start is not None:
        (cx, cy), theta, _ = start
        grid.x, grid.y, grid.theta = cx + .5, cy + .5, theta
    robot = MockRobot(grid, render=False); world = MockWorld(grid)
    poses = []
    runner = MissionRunner(robot, job="survey", policy="explore", navigator=FakeNav(robot), world=world,
                           mission_time_limit_s=ss.TIME_LIMIT_S, room_label_max_calls=None,
                           room_label_mode="spacing", clock=lambda: grid.sim_time, idle=robot.pass_time)
    runner.start(); t = 0
    while runner.tick() and t < ss.TICK_CAP:
        t += 1; poses.append((grid.x, grid.y))
    m = world.get_map(); lab = runner.room_labeller
    layer = runner.room_labels()
    truth = build_world(house)
    score = ss.score_labels(truth, layer, m["width"])
    return dict(house=house, start=start[2] if start else None, m=m, seeds=[list(s) for s in lab.seeds],
                calls=lab.calls, capped=lab.capped, poses=poses, score=score, layer=layer,
                outcome=runner.status()["outcome"])

if __name__ == "__main__":
    which = sys.argv[1]; out = sys.argv[2]
    if which == "houses":
        seed = int(sys.argv[3]) if len(sys.argv) > 3 else 370
        jobs = [(h, st) for h in ss.HOUSES for st in ss.starts(h, seed=seed)]
    else:
        from sim.maps.procthor import usable
        a, b = int(sys.argv[3]), int(sys.argv[4])
        jobs = [(f"procthor:val:{i}", None) for i in usable()[a:b]]
    res = []
    t0 = time.time()
    for h, st in jobs:
        r = trace(h, st); res.append(r)
        print(h, r["start"], r["calls"], len(r["score"]["rooms_below_95"]), r["score"]["wrong_deep"], f"{time.time()-t0:.0f}s", flush=True)
    pickle.dump(res, open(out, "wb"))
