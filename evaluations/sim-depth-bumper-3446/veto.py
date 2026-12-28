"""3.446.A design probe: what the full veto and the rule-based agent's test answer with
today's readings and with the candidate's, on the same poses. Simulator, in process.

    python evaluations/sim-depth-bumper-3446/veto.py <parts> [seed] [starts]

`-` for the parts patches nothing: the tree's own code in both columns, and `judge.py`
compares the rows of two trees.
"""
import logging
import math
import random
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

import candidate

logging.disable(logging.CRITICAL)
from robot.safety import SafetyController  # noqa: E402
from sim import mock_robot  # noqa: E402
from sim.maps import build_world  # noqa: E402
from tests import footprint_sweep as fs  # noqa: E402

PARTS, seed, n = sys.argv[1].strip("-"), int((sys.argv[2:] or [5])[0]), int((sys.argv[3:] or [40])[0])
M = mock_robot.MockRobot
OLD = (M.get_depth_grid, M.get_distance)
candidate.install(PARTS)
NEW = (M.get_depth_grid, M.get_distance)
HOUSES = ("starter_house", "scaled_house", "home_first_floor", "complex_house")
AGENT_CM = 31.0        # the rule-based agent's side_clearance_cm, 30, + 1 (brain/agent.py:575)


def one(job):
    house, x, y = job
    w = build_world(house)
    w.x, w.y = x, y
    out = []
    off = random.Random(f"{x}-{y}").uniform(0, 15)       # not only the house's own angles
    for h in (off + 15 * k for k in range(24)):
        w.theta = math.radians(h)
        row = []
        for grid, dist in (OLD, NEW):
            M.get_depth_grid, M.get_distance = grid, dist
            r = M(w, render=False)
            cm, src = SafetyController(r, 5.0).forward_clearance()
            row += [math.inf if cm is None else cm, src, r.get_distance()]
        out.append((fs.truth(w)[0], *row))
    return out


if __name__ == "__main__":
    jobs = [(h, x, y) for h in HOUSES for x, y in fs.starts(h, n, seed)]
    with ProcessPoolExecutor(4) as pool:
        rows = [r for rs in pool.map(one, jobs, chunksize=4) for r in rs]
    print(f"parts {PARTS}, seed {seed}, {len(rows)} poses; forward_clearance() by source: "
          f"today {dict(Counter(r[2] for r in rows))}, candidate {dict(Counter(r[5] for r in rows))}")
    # true room, forward_clearance() (null: nothing in range), its source, the scalar
    candidate.keep(f"veto-{seed}", [[round(r[0], 3), None if r[4] == math.inf else r[4], r[5], r[6]] for r in rows])
    near = [r for r in rows if r[0] < 74.0]
    for name, k in (("today", 1), ("candidate", 4)):
        c = [r for r in near if r[0] <= 40.0]
        print(f"  {name}: true room to 40 cm in {len(c)}; veto above it by more than 0.1 cm in "
              f"{sum(r[k] > r[0] + 0.1 for r in c)}, worst {max(r[k] - r[0] for r in c):+.2f}")
    for name, k in (("today", 1), ("candidate", 4)):
        print(f"  {name}: true room under 74 cm in {len(near)}; veto above it by more than 0.6 cm in "
              f"{sum(r[k] > r[0] + 0.6 for r in near)}, worst {max(r[k] - r[0] for r in near):+.2f}")
    for bar in (5.0, 6.5, 19.5, 20.0, 34.5):
        print(f"  line {bar:4}: refused today {sum(r[1] <= bar for r in rows)}, candidate "
              f"{sum(r[4] <= bar for r in rows)}; newly refused {sum(r[1] > bar >= r[4] for r in rows)}, "
              f"newly allowed {sum(r[4] > bar >= r[1] for r in rows)}, of those true room at or under the line "
              f"{sum(r[4] > bar >= r[1] and r[0] <= bar for r in rows)}")
    print(f"  the agent's 'clear' (scalar >= {AGENT_CM:g}): today {sum(r[3] >= AGENT_CM for r in rows)}, candidate "
          f"{sum(r[6] >= AGENT_CM for r in rows)}; true to false {sum(r[3] >= AGENT_CM > r[6] for r in rows)}, "
          f"false to true {sum(r[6] >= AGENT_CM > r[3] for r in rows)}")
