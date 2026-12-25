# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.425 criteria 7-11: explore's escape checks (`_creep_ends()`,
`_still_wedged()`) at the 5 cm stop, today's line against the default verb's.

    python evaluations/policy-move-line-3425/escapes.py poses ROOT OUT.jsonl [--n=200] [--jobs=4]
    python evaluations/policy-move-line-3425/escapes.py trap ROOT
    python evaluations/policy-move-line-3425/escapes.py surveys ROOT OUT.jsonl [--jobs=4]
    python evaluations/policy-move-line-3425/escapes.py score OLD.jsonl NEW.jsonl

ROOT is the tree whose code runs. `poses`: `tests/escape_sweep.py`'s sampling
and escape (seed 3425), judged at the lines a default verb (19.5 cm) and nav2's
0.20 m/s (12 cm) need at a 5 cm stop. `trap`: 3.172's 20 poses, its
`run_escape()` with the agent at a 5 cm stop. `surveys`: 3.423's
`survey_rooms.survey()`, up to 10 starts a house, with the escapes counted.
"""
import importlib.util
import json
import logging
import math
import os
import random
import sys
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parent
STOP_CM, SEED = 5.0, 3425
NAV2_M_S = 0.20                     # service/slam's RPP desired speed (3.44)
SURVEYS = ("home_first_floor", "scaled_house", "complex_house")


def _load(rel, name):
    # ROOT's own copy (the working directory): it puts its tree first on the path.
    spec = importlib.util.spec_from_file_location(name, Path("evaluations", rel).resolve())
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _ends(s):
    return s.forward_clearance()[0], s.reverse_clearance()[0]


def _past(ends, line):
    return any(e is None or e > line for e in ends)


def lines(s):
    from robot.motion import verb_speed_m_s
    return (s.required_clearance_cm(verb_speed_m_s(50, s.geometry.step_m)),
            s.required_clearance_cm(NAV2_M_S))


def candidates(n):
    """(x, y, heading, kind) wedged for a default verb, until `n` have one turn free."""
    from robot.safety import SafetyController
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from tests import escape_sweep as es
    from tests.footprint_sweep import truth
    rng, base, out, one = random.Random(SEED), build_world(es.HOUSE), [], 0
    free = [(x, y) for y, row in enumerate(base.layout) for x, c in enumerate(row)
            if c != "#" and (x, y) not in base.solid_cells]
    while one < n:
        cx, cy = rng.choice(free)
        x, y, h = (cx + rng.random()) * es.CELL, (cy + rng.random()) * es.CELL, rng.uniform(0, 360)
        w = es._world(x, y, h)
        if not 0.0 < truth(w)[1] <= es.NEAR_CM:
            continue
        s = SafetyController(MockRobot(w, render=False), STOP_CM)
        if _past(_ends(s), lines(s)[0]):
            continue
        trap = s.pivot_blocked(+1.0) is not None and s.pivot_blocked(-1.0) is not None
        one += not trap
        out.append((x, y, h, "trap" if trap else "one_turn"))
    return out


def one_pose(i, x, y, h, kind):
    """`escape_sweep.escape()` at the 5 cm stop: up to MAX_ESCAPES rounds,
    ended at the first that leaves either end past the default verb's line."""
    from brain.explore import MAX_ESCAPES, ExploreAgent
    from brain.memory import MissionMemory
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from tests import escape_sweep as es
    from tests.footprint_sweep import truth
    from tests.test_explore import WedgedNav
    grid = es._world(x, y, h)
    robot = MockRobot(grid, render=False)
    low, step = [truth(grid)[1]], robot.step

    def judged(dt):
        out = step(dt)
        low[0] = min(low[0], truth(grid)[1])
        return out
    robot.step = judged
    agent = ExploreAgent(robot, MissionMemory(mission="m", target_object="purple elephant"),
                         navigator=WedgedNav(robot), clock=lambda: grid.sim_time, world=MockWorld(grid),
                         min_distance_cm=STOP_CM)
    verb, nav2 = lines(agent.safety)
    before, t0, moves, k = _ends(agent.safety), grid.sim_time, [], 0
    for k in range(1, MAX_ESCAPES + 1):
        agent._queue_escape("sweep")
        for _ in range(80):
            if not agent._pending:
                break
            action, done, _why = agent._do_pending()
            moves.append(f"{action}{'' if done else '!'}")
        if _past(_ends(agent.safety), verb):
            break
    after = _ends(agent.safety)
    return {"i": i, "kind": kind, "before": before, "after": after, "freed": _past(after, verb),
            "nav2_before": _past(before, nav2), "nav2_after": _past(after, nav2), "escapes": k,
            "sim_s": round(grid.sim_time - t0, 2), "moved_cm": round(
                math.hypot(grid.x * es.CELL - x, grid.y * es.CELL - y) * 100, 1),
            "low_cm": round(low[0], 2), "moves": moves}


def one_survey(house, k):
    from brain import explore
    escapes, queue = [], explore.ExploreAgent._queue_escape

    def counted(self, why, *a, **kw):
        escapes.append(why)
        return queue(self, why, *a, **kw)
    explore.ExploreAgent._queue_escape = counted
    row = _load("remeasure-5cm-3423/survey_rooms.py", "survey_rooms").survey(house, k, 10, STOP_CM)
    explore.ExploreAgent._queue_escape = queue
    return {**row, "escapes": len(escapes)}


def _job(a):
    logging.disable(logging.ERROR)
    return {"pose": one_pose, "survey": one_survey}[a[0]](*a[1:])


def trap():
    logging.disable(logging.WARNING)
    ts = _load("rehearsal-fixes-3172/trap_sweep.py", "trap_sweep")
    from sim.maps import build_world
    real = ts.explore.ExploreAgent
    ts.explore.ExploreAgent = lambda *a, **kw: real(*a, min_distance_cm=STOP_CM, **kw)
    rows = [ts.run_escape(p) for p in ts.traps(build_world(ts.HOUSE))]
    print(json.dumps({"poses": len(rows), "freed": sum(r["freed_s"] is not None for r in rows),
                      "contacts": sum(r["contacts"] for r in rows), "low_cm": min(r["low_cm"] for r in rows),
                      "slowest_s": max((r["freed_s"] or 0) for r in rows)}))


def score(old, new):
    from statistics import median
    a, b = ([json.loads(x) for x in Path(p).read_text().splitlines()] for p in (old, new))
    if "house" in a[0]:
        for name, rows in (("old", a), ("new", b)):
            print(json.dumps({"arm": name, "surveys": len(rows), "entered": sum(r["entered"] for r in rows),
                              "outcomes": {o: sum(r["outcome"] == o for r in rows) for o in
                                           sorted({r["outcome"] for r in rows})},
                              "escapes": sum(r["escapes"] for r in rows)}))
        return
    assert [(r["i"], r["before"]) for r in a] == [(r["i"], r["before"]) for r in b]
    for key in ("freed", "nav2_after"):
        won = sum(y[key] and not x[key] for x, y in zip(a, b))
        lost = sum(x[key] and not y[key] for x, y in zip(a, b))
        n = won + lost
        p = min(1.0, 2 * sum(math.comb(n, i) for i in range(min(won, lost) + 1)) / 2 ** n) if n else 1.0
        print(json.dumps({"measure": key, "poses": len(a), "old": sum(r[key] for r in a),
                          "new": sum(r[key] for r in b), "won": won, "lost": lost, "p": p,
                          "points": round(100 * (won - lost) / len(a), 1)}))
    print(json.dumps({"extra_s_median": round(median(y["sim_s"] - x["sim_s"] for x, y in zip(a, b)), 2),
                      "nav2_lost_by_escape": [sum(r["nav2_before"] and not r["nav2_after"] for r in rows)
                                              for rows in (a, b)],
                      "contacts": [sum(r["low_cm"] <= 0 for r in rows) for rows in (a, b)],
                      "low_cm": [min(r["low_cm"] for r in rows) for rows in (a, b)],
                      "traps": sum(r["kind"] == "trap" for r in a)}))


def main(argv):
    opts = dict(x[2:].split("=") for x in argv if x.startswith("--"))
    verb, root, *rest = [x for x in argv if not x.startswith("--")]
    if verb == "score":
        return score(root, *rest)
    rest = [str(Path(p).resolve()) for p in rest]
    os.chdir(root)
    sys.path.insert(0, os.getcwd())
    if verb == "trap":
        return trap()
    from tests.survey_sweep import starts
    todo = ([("survey", h, k) for h in SURVEYS for k in range(len(starts(h, 10)))] if verb == "surveys" else
            [("pose", i, *c) for i, c in enumerate(candidates(int(opts.get("n", 200))))])
    with Pool(int(opts.get("jobs", 4))) as pool, open(rest[0], "w") as f:
        for r in pool.imap(_job, todo, chunksize=1):
            f.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    main(sys.argv[1:])
