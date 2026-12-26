# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.439.A: can the chassis stand at the approach goals explore sends, and what
does it cost a find when it cannot? On ground truth, dev's code as it is.

    python evaluations/approach-clearance-3439/measure.py OUT.jsonl SET ARM[,ARM...] [--jobs=4] [--shard=I/N] [--houses=a,b]

ARM is NAV:MAP:STOP[:oracle].
NAV `hop` is 3.427's mission (`tests/test_explore.py`'s FakeNav, which writes the
goal into the pose, and the simulator's 0.9 m found list). `drive` is the arrival
rule's: policy `tiered` with explore's search, perception from the simulator's
report, the arrival rule at 0.40 m, the cloud's yes from the simulator's report
(no paid call), the 0.9 m list off, and `tests/drop_sweep.py`'s VettedNav, which
drives every goal through `robot/safety.py`; its goal checker is nav2's 0.10 m.
MAP is the robot's map cell in cm: 30, or 5, the same map with each cell drawn as
6 x 6 (`tests/room_cut_compare.py`'s way). STOP is the brain's and the robot
server's stop distance in cm. `oracle` is a diagnosis, not a proposal: of the
floor explore may choose from today, ground truth picks the nearest place the
chassis can stand and turn at every heading, and today's place where there is none.

SET is `procthor` (usable 0-99 and 200-299) or `named` (--houses).
An oracle mission is run only where its base arm, whose rows must be in OUT, sent a
goal without that room or ever saw the target; elsewhere the two are the same mission
(the section, amendments 1 and 2).
One row a mission, each in a process of its own; rows in OUT are not run again.
"""
import json
import logging
import math
import os
import sys
import time
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "evaluations" / "remeasure-5cm-3427")]
import contacts                                           # noqa: E402

CELL_M, K = 0.30, 6
HALF_DIAG_CM = 17.13                 # bodies/rover/body.yaml, 0.253 x 0.231 m
ROOM_CM = HALF_DIAG_CM + 1.3         # and the pivot guard's margin (PIVOT_MARGIN_CM)
TICKS = 20000


def fine(m, k=K):
    """The same map in cells of a k-th the size."""
    import numpy as np
    g = np.asarray(m["cells"]).reshape(m["height"], m["width"])
    g = np.kron(g, np.ones((k, k), dtype=g.dtype))
    return {**m, "resolution_m": m["resolution_m"] / k, "width": m["width"] * k, "height": m["height"] * k,
            "cells": g.ravel().tolist()}


def face_cm(world, x_m, y_m):
    """(cm from a point to the nearest solid face, what that solid is); 90 cm at most."""
    from tests import footprint_sweep as fs
    x, y, best = x_m / CELL_M, y_m / CELL_M, (90.0, None)
    for B in fs.occupied_near(world, x, y, 3):
        cell = (round(B[0][0]), round(B[0][1]))
        d = fs._point_square(x, y, B) * CELL_M * 100
        if d < best[0]:
            best = (d, world.objects.get(cell) or "wall")
    return round(best[0], 2), best[1]


def overlap(world, x_m, y_m, theta):
    """The solid cells the chassis overlaps at a pose."""
    from tests import footprint_sweep as fs
    x, y = x_m / CELL_M, y_m / CELL_M
    A = fs.chassis(x, y, theta)
    return [(round(B[0][0]), round(B[0][1])) for B in fs.occupied_near(world, x, y, 2.5) if fs.gap(A, B) == 0.0]


def headings_ok(world, x_m, y_m):
    """How many of 72 headings the chassis can stand at there."""
    return sum(not overlap(world, x_m, y_m, math.radians(5 * i)) for i in range(72))


def nearest_in_band(m, agent, pose, tx, ty, clearance_m, room=None):
    """`_band_point`'s own choice on map `m` at `clearance_m`; `room(x, y)`: only places it accepts."""
    from brain import explore as ex
    from brain.frontier import reachable
    steps, start, _ = reachable(m, pose["x_m"], pose["y_m"], clearance_m, agent.pass_m)
    if start is None:
        return None
    res, best = m["resolution_m"], None
    for (cx, cy), n in sorted(steps.items(), key=lambda kv: kv[1]) if room else steps.items():
        x, y = m["origin_x_m"] + (cx + 0.5) * res, m["origin_y_m"] + (cy + 0.5) * res
        if ex.APPROACH_NEAR_M <= math.hypot(x - tx, y - ty) <= ex.APPROACH_FAR_M and (best is None or n < best[0]):
            if room is None:
                best = (n, x, y)
            elif room(x, y):
                return x, y
    return None if best is None else best[1:]


class Approaches:
    """Every approach goal sent, judged where it is and as other rules would have put it."""

    def __init__(self, oracle):
        self.rows, self.verbs, self.oracle = [], Counter(), oracle
        self.recalls = []           # look-again goals: `_band_point` places these too
        self.world = self.nav = self.asked = None
        self.live = []

    def install(self):
        from brain import explore as ex
        from brain.explore import ExploreAgent
        from brain.frontier import goal_clearance_m
        book, band, point, event, verb = (self, ExploreAgent._band_point, ExploreAgent._approach_point,
                                          ExploreAgent._event, ExploreAgent._verb)

        def oracle_band(agent, pose, tx, ty):
            free = nearest_in_band(agent.world.get_map(), agent, pose, tx, ty, goal_clearance_m(agent.body.footprint),
                                   room=lambda x, y: face_cm(book.world, x, y)[0] >= ROOM_CM)
            return free or band(agent, pose, tx, ty)
        if self.oracle:
            ExploreAgent._band_point = oracle_band

        def pointed(agent, pose, tx, ty, d):
            out = point(agent, pose, tx, ty, d)
            m = agent.world.get_map()
            c = goal_clearance_m(agent.body.footprint)
            coarse = m if m["resolution_m"] > 0.2 else agent.world.coarse
            k = (d - ex.APPROACH_STANDOFF_M) / d
            line = pose["x_m"] + (tx - pose["x_m"]) * k, pose["y_m"] + (ty - pose["y_m"]) * k
            book.asked = {"target": (tx, ty), "coarse": coarse,
                          "straight": out == line and nearest_in_band(m, agent, pose, tx, ty, c) is None,
                          "at_5cm": nearest_in_band(fine(coarse), agent, pose, tx, ty, c),
                          "at_2_cells": nearest_in_band(coarse, agent, pose, tx, ty, 0.31)}
            return out
        ExploreAgent._approach_point = pointed

        def noted(agent, what, *a, **k):
            if what == "goal_sent" and k.get("kind") == "approach":
                book.sent(agent, k["goal"])
            elif what == "goal_sent" and k.get("kind") == "recall":
                x, y = agent._goal["x_m"], agent._goal["y_m"]
                book.recalls.append([round(book.world.sim_time, 1), round(x, 3), round(y, 3), *face_cm(book.world, x, y)])
            return event(agent, what, *a, **k)
        ExploreAgent._event = noted

        def verbed(agent, action, *a, **k):
            out = verb(agent, action, *a, **k)
            if agent._approach is not None and out[0] != "WAIT":
                book.verbs[f"{action} {'ok' if out[1] else 'refused'}"] += 1
            return out
        ExploreAgent._verb = verbed

    def sent(self, agent, goal):
        w, asked = self.world, self.asked
        self.asked, coarse = None, asked["coarse"]
        (tx, ty), fx, fy = asked["target"], w.x * CELL_M, w.y * CELL_M     # the poll before the send may have moved it
        x, y = agent._goal["x_m"], agent._goal["y_m"]
        at = lambda p: None if p is None else [round(p[0], 3), round(p[1], 3), *face_cm(w, *p)]
        # Arriving straight from where it stands, as FakeNav does: the solid cells the chassis
        # overlaps there, what each is, and whether the robot's own map showed it.
        way = math.atan2(y - fy, x - fx) if (x, y) != (fx, fy) else w.theta
        shown = lambda q: (0 <= q[0] < coarse["width"] and 0 <= q[1] < coarse["height"]
                           and coarse["cells"][q[1] * coarse["width"] + q[0]] == 1)
        touches = [[w.objects.get(q) or "wall", shown(q)] for q in overlap(w, x, y, way)]
        face, what = face_cm(w, x, y)
        self.rows.append({
            "t": round(w.sim_time, 1), "target": [round(tx, 2), round(ty, 2)], "goal": [round(x, 3), round(y, 3)],
            "from": [round(fx, 3), round(fy, 3)], "face_cm": face, "beside": what,
            "headings_ok": headings_ok(w, x, y), "touches": touches,
            "straight": asked["straight"],                # no floor in the band: the standoff point
            "at_5cm": at(asked["at_5cm"]),
            "at_2_cells": at(asked["at_2_cells"]),
            "end": None, "contact_steps": 0})
        self.live.append((self.nav.goal, self.rows[-1]))


def mission(house, nav, map_cm, stop, oracle):
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.maps.procthor import TARGET as PROCTHOR_TARGET
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from tests.test_explore import FakeNav
    from robot.safety import SafetyController
    target = PROCTHOR_TARGET if house.startswith("procthor") else "red backpack"

    class World(MockWorld):
        coarse = drawn = None

        def get_map(self):
            m = super().get_map()
            if map_cm == 30 or not m.get("usable"):
                return m
            if self.coarse is None or self.coarse["map_version"] != m["map_version"]:
                self.coarse, self.drawn = m, fine(m)
            return {**self.drawn}

    watches, boards, book = [], set(), Approaches(oracle)
    contacts.install(watches, boards)
    book.install()
    metres = [0.0]
    step = MockRobot.step

    def stepped(self, dt):
        x, y = self.world.x, self.world.y
        out = step(self, dt)
        metres[0] += math.hypot(self.world.x - x, self.world.y - y) * CELL_M
        return out
    MockRobot.step = stepped
    judge = contacts.Watch.judge

    def judged(self, kind):
        moved = self.pose() != self.last
        judge(self, kind)
        if moved and self.touching:
            for goal, row in book.live:
                row["contact_steps"] += goal["state"] == "active" or kind == "hop"
    contacts.Watch.judge = judged
    grid = build_world(house)
    book.world = grid
    robot, world = MockRobot(grid, render=False), World(grid)
    common = dict(target_object=target, world=world, min_distance_cm=stop, explore_goal_policy="rooms",
                  clock=lambda: grid.sim_time, idle=robot.pass_time)
    cloud = None
    if nav == "hop":
        book.nav = FakeNav(robot)
        runner = MissionRunner(robot, policy="explore", navigator=book.nav, max_steps=200, **common)
    else:
        sys.path.insert(0, str(ROOT / "evaluations" / "tiered-380" / "O"))
        from sweep_inprocess import HFOV, TruthCloud
        import sweep_inprocess
        from brain.perceive import FrameReportedPipeline
        from brain.tiered import TieredVision
        from tests.drop_sweep import _vetted_nav_class
        sweep_inprocess.TARGET = target
        pipeline = FrameReportedPipeline(target)
        pipeline.hfov_deg = HFOV
        cloud = TruthCloud()
        book.nav = driver = _vetted_nav_class()(robot, veto_rule="3.260.D")
        driver.STOP_CELLS = 1 / 3
        driver.safety = SafetyController(robot, stop)
        runner = MissionRunner(robot, policy="tiered", tier_search="explore", navigator=driver,
                               vision_fn=TieredVision(pipeline, TruthCloud(), confirm_vision_fn=cloud),
                               mission_time_limit_s=1200, **common)
    runner.start()
    ticks, going = 0, True
    while going and ticks < TICKS:
        going = runner.tick()
        ticks += 1
        for goal, row in book.live[:]:
            if goal["state"] != "active" or book.nav.goal is not goal:
                row.update(end=goal["state"] if goal["state"] != "active" else "replaced", end_s=round(grid.sim_time - row["t"], 1),
                           stood=[round(grid.x * CELL_M, 3), round(grid.y * CELL_M, 3), round(grid.heading_deg, 1)])
                book.live.remove((goal, row))
    for w in watches:
        w.judge("hop")
    assert len(watches) == 1
    w, s = watches[0], runner.status()
    cells = [c for c, n in grid.objects.items() if n == target]
    return {"outcome": s["outcome"], "capped": ticks >= TICKS, "ticks": ticks, "goals": s["explore"]["goals_sent"],
            "sim_s": round(grid.sim_time, 1), "metres": round(metres[0], 2),
            "target_m": round(min(math.dist((grid.x, grid.y), (a + .5, b + .5)) for a, b in cells) * CELL_M, 2),
            "asked_cloud": cloud.calls if cloud else None, "approaches": book.rows, "recalls": book.recalls, "verbs": dict(book.verbs),
            "contacts": w.contacts, "in_contact_steps": w.in_contact, "tail": s["log_tail"][-2:],
            "least_gap_cm": {k: v and v["gap_cm"] for k, v in w.least.items()}}


def unit(args):
    house, arm = args
    logging.disable(logging.WARNING)
    nav, map_cm, stop, *oracle = arm.split(":")
    os.environ["SIM_OBJECTS_VISIBLE"] = "off" if nav == "drive" else "on"
    from tests.stop_distance import set_stop
    set_stop(setattr, float(stop))
    t = time.time()
    try:
        row = mission(house, nav, int(map_cm), float(stop), bool(oracle))
    except Exception as e:  # noqa: BLE001 -- counted, never hidden
        row = {"outcome": "exception", "error": f"{type(e).__name__}: {e}"}
    return {"house": house, "arm": arm, "wall_s": round(time.time() - t, 1)} | row


def same_mission(base):
    """The oracle would choose every goal the base arm did. Its places are the approach goals and
    the look-again (`recall`) goals, and a base row made before amendment 2 does not hold the second.
    A look-again needs a sighting, and a sighting leaves an approach, a verb or a cloud question."""
    if base["outcome"] == "exception":
        return False
    if "recalls" not in base:
        return not (base["approaches"] or base["verbs"] or base["asked_cloud"])
    return (all(a["straight"] or a["face_cm"] >= ROOM_CM for a in base["approaches"])
            and all(face >= ROOM_CM for _, _, _, face, _ in base["recalls"]))


def main(argv):
    from sim.maps.procthor import usable
    opts = dict(a[2:].split("=") for a in argv if a.startswith("--"))
    out, which, arms = [a for a in argv if not a.startswith("--")]
    u = usable()
    houses = opts["houses"].split(",") if which == "named" else [f"procthor:val:{i}" for i in u[0:100] + u[200:300]]
    rows = {}
    if Path(out).exists():
        rows = {(r["house"], r["arm"]): r for r in map(json.loads, Path(out).read_text().splitlines())}
    lacks = [(h, a) for h in houses for a in arms.split(",") if a.endswith(":oracle") and (h, a.removesuffix(":oracle")) not in rows]
    if lacks:
        sys.exit(f"{len(lacks)} oracle missions have no base row in {out}; run the base arms first: {lacks[:3]}")
    i, n = (int(x) for x in opts.get("shard", "0/1").split("/"))
    todo = [(h, a) for h in houses[i::n] for a in arms.split(",") if (h, a) not in rows
            and not (a.endswith(":oracle") and same_mission(rows[h, a.removesuffix(":oracle")]))]
    with Pool(int(opts.get("jobs", 4)), maxtasksperchild=1) as pool, open(out, "a") as f:
        for r in pool.imap_unordered(unit, todo, chunksize=1):
            f.write(json.dumps(r) + "\n")
            f.flush()


if __name__ == "__main__":
    main(sys.argv[1:])
