# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.432 bar 10: the `frontier` missions behind `tests/test_disc_movers.py` and
`tests/test_inventory_precision_3167.py`, with the rule at 120 s and without it.

    python evaluations/boxed-in-search-3432/bar10.py OUT.jsonl

`approach_sweep`: every verbs mission of its record. `inventory_sweep`: every mission of seed
3463. Both at the shipped 5 cm stop, as 3.427 left them, with their own 150-step budget. A second
pair gives each 4,800 steps, a 0.25 s tick and the 1,200 s limit, since 150 steps may end before
120 s have passed.
"""
import json
import logging
import sys
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
RULE_S = 120.0


def one(a):
    logging.disable(logging.CRITICAL)
    which, i, rule, long = a
    import control.mission_runner as mr
    from tests import approach_sweep as ap, inventory_sweep as inv
    from tests.stop_distance import SHIPPED_CM, set_stop
    mr.MissionRunner = REAL         # a pool process runs many missions: undo the last one's wrap
    set_stop(setattr, SHIPPED_CM)
    real, kept = REAL, []

    def runner(robot, *args, **kw):
        if rule:
            kw["boxed_in_s"] = RULE_S
        if long:
            kw.update(max_steps=4800, mission_time_limit_s=1200.0)
        r = real(robot, *args, **kw)
        if long:
            tick = r.tick

            def paced():
                more = tick()
                if more:
                    robot.pass_time(0.25)
                return more
            r.tick = paced
        kept.append((r, robot))
        return r
    mr.MissionRunner = inv.MissionRunner = runner
    if which == "disc movers":
        ap.mission(verbs()[i])
    else:
        inv.run_one(inv.starts(seed=3463)[i], seed=3463 * 100 + i)
    r, robot = kept[-1]
    s = r.status()
    return {"sweep": which, "i": i, "rule": rule, "long": long, "outcome": s["outcome"], "end_reason": s["end_reason"],
            "steps": s["step"], "sim_s": round(robot.world.sim_time, 1),
            "metres": round(robot.get_odometry()["distance_m"], 3), "rooms": sorted(r.memory.visited_rooms)}


def verbs():
    from tests import approach_sweep as ap
    return [a for a in ap.mission_args() if a[6] == "verbs"]


def main(out):
    global REAL
    import control.mission_runner as mr
    from tests import inventory_sweep as inv
    REAL = mr.MissionRunner
    todo = [(w, i, rule, long) for long in (False, True)
            for w, n in (("disc movers", len(verbs())), ("inventory", len(inv.starts(seed=3463))))
            for i in range(n) for rule in (False, True)]
    with Pool(4) as pool:
        rows = pool.map(one, todo, chunksize=1)
    Path(out).write_text("".join(json.dumps(r) + "\n" for r in rows))
    for off, on in zip(rows[::2], rows[1::2]):
        if any(off[k] != on[k] for k in off if k != "rule"):
            print(json.dumps([off, on]))
    print(len(rows) // 2, "pairs")


if __name__ == "__main__":
    main(sys.argv[1])
