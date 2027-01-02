# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.463.C's pilot: which part of the harness's navigator makes it stick?
SIMULATOR, in process. No bar: it chooses what the mend is made of, and its
starts ("pilot") are neither seed 4660 nor 4670. No product code changes, and
the navigators here are this file's own.

    python evaluations/first-search-3463/pilot.py [STARTS] [SECONDS] [ARMS_WITH]   # writes pilot.json
    python evaluations/first-search-3463/pilot.py more                             # writes pilot_more.json

An explore survey through MissionRunner and the safety layer in the two houses
that the live runs have, with no low thing and no map at the start, at the live
runs' 20 cm stop unless the arm says 5.
"""
import json
import logging
import math
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from heapq import heappop, heappush
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
HOUSES = ("home_first_floor", "complex_house")
# arm: (the goal ends as in the product, the planner, the navigator's stop, explore's stop, no corner is cut)
ARMS = {
    "today": (False, "today", 20.0, 5.0, False),
    "explore's stop 20 too": (False, "today", 20.0, 20.0, False),
    "+ ended as in the product": (True, "today", 20.0, 20.0, False),
    "+ fewest tight cells": (True, "fewest", 20.0, 20.0, False),
    "+ fewest tight cells, 5 cm stop": (True, "fewest", 5.0, 5.0, False),
    "today's planner, 5 cm stop": (True, "today", 5.0, 5.0, False),
    # Added after the six above had run and none came near nav2: every hold
    # looked at stood at a cell's corner with the robot across it, because the
    # follower steers for the cell two ahead (tests/drop_sweep.py, `get_goal`).
    "today, no corner cut": (False, "today", 20.0, 5.0, True),
    "explore's stop 20 too, no corner cut": (False, "today", 20.0, 20.0, True),
    "+ ended as in the product, no corner cut": (True, "today", 20.0, 20.0, True),
    "+ fewest tight cells, no corner cut": (True, "fewest", 20.0, 20.0, True),
    "+ fewest tight cells, no corner cut, 5 cm stop": (True, "fewest", 5.0, 5.0, True),
    "today's planner, no corner cut, 5 cm stop": (True, "today", 5.0, 5.0, True),
    # Added last, after none of the twelve above came near nav2 either.
    "nav2's own plan on 5 cm cells": (True, "fine", 20.0, 20.0, False),
    "nav2's own plan on 5 cm cells, explore's stop 5": (True, "fine", 20.0, 5.0, False),
    "nav2's own plan on 5 cm cells, 5 cm stop": (True, "fine", 5.0, 5.0, False),
    "nav2's own plan, 5 cm stop, explore's stop 20": (True, "fine", 5.0, 20.0, False),
}
M3 = "nav2's own plan on 5 cm cells"
# M3 as the design has it now, and its two changes alone; for pilot_more.json.
AGAIN = {M3 + ", again each second": (True, "fine, 1 Hz", 20.0, 20.0, False),
         M3 + ", ends at 0.10 m": (True, "fine, 0.10 m", 20.0, 20.0, False),
         M3 + ", both": (True, "fine, 1 Hz, 0.10 m", 20.0, 20.0, False)}
KINDS = ("frontier", "view", "small_room")
GIVE_UP_S, GIVE_UP_M, TIGHT = 15, 0.10, 10      # nav2.yaml's progress checker; a tight cell costs ten
AT_CELLS = 0.15                                 # a cell's centre counts as passed from here
# nav2.yaml: a 5 cm grid, inflation 0.35 m with factor 5, NavFn's 50 + 0.8 * cost,
# its goal tolerance, and the controller's lookahead. 0.1155 m is the chassis' half width.
FINE, INSCRIBED_M, INFLATED_M, FACTOR, TOLERANCE_M, AHEAD_M = 6, 0.1155, 0.35, 5.0, 0.10, 0.30


def fine_costs(g):
    """The price of a step onto each 5 cm cell, infinite where the chassis cannot stand."""
    import numpy as np
    from scipy.ndimage import distance_transform_edt
    from sim.grid_world import CELL_WALL
    w = max(len(row) for row in g.layout)
    free = np.array([[i < len(row) and g._cell(i, j) != CELL_WALL and (i, j) not in g.objects for i in range(w)]
                     for j, row in enumerate(g.layout)])
    gap = distance_transform_edt(np.pad(np.kron(free, np.ones((FINE, FINE), bool)), 1))[1:-1, 1:-1] * 0.3 / FINE - 0.025
    cost = np.where(gap > INFLATED_M, 0, 252 * np.exp(-FACTOR * (gap - INSCRIBED_M)))
    return np.where(gap < INSCRIBED_M, np.inf, 1 + 0.8 * cost / 50)


def fine_way(price, a, b):
    """Dijkstra from fine cell a to the reached cell nearest to b, within the tolerance; else None."""
    h, w = price.shape
    cost, before, heap, done = {a: 0.0}, {a: None}, [(0.0, a)], None
    near = TOLERANCE_M / 0.05
    while heap:
        n, c = heappop(heap)
        if n > cost[c]:
            continue
        if math.dist(c, b) <= near and (done is None or math.dist(c, b) < math.dist(done, b)):
            done = c
            if c == b:
                break
        for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            m = (c[0] + i, c[1] + j)
            if not (0 <= m[0] < w and 0 <= m[1] < h):
                continue
            k = n + math.hypot(i, j) * price[m[1], m[0]]
            if k < cost.get(m, math.inf):
                cost[m], before[m] = k, c
                heappush(heap, (k, m))
    way = []
    while done is not None:
        way.append(done)
        done = before[done]
    return way[::-1] or None


def navigator(robot, as_product, planner, stop_cm, centres, refusals):
    from robot.safety import SafetyController
    from sim.grid_world import CELL_WALL
    from tests.dock_sweep import inflated_nav_class
    from tests.test_explore import CELL

    class Nav(inflated_nav_class()):
        def __init__(self, robot):
            super().__init__(robot, veto_rule="3.260.D" if as_product else None)
            self.safety = SafetyController(robot, stop_cm)
            self.trail, self.way = [], None
            self.price = fine_costs(self.grid) if planner.startswith("fine") else None
            if "0.10 m" in planner:
                self.STOP_CELLS = TOLERANCE_M / CELL

        def set_goal(self, x_m, y_m):
            self.trail, self.way = [], None
            return super().set_goal(x_m, y_m)

        def _path(self, a, b):
            """The follower steers for the third cell of what it is given, or
            for the goal when it is given two. So with `centres` it gets the
            next cell of one plan, and that until its centre is passed."""
            if planner.startswith("fine"):
                return self._carrot(a, b)
            if not centres:
                return self._plan(a, b)
            if self.way is None:
                self.way = self._plan(a, b)
                if self.way is None:
                    return None
            g = self.grid
            while len(self.way) > 1 and math.dist((g.x, g.y), [v + .5 for v in self.way[0]]) <= AT_CELLS:
                self.way = self.way[1:]
            return [a, b] if len(self.way) == 1 else [a, a, self.way[0]]

        def _carrot(self, a, b):
            """One plan a goal from where the robot stands, or one a second. The follower gets the
            first point of it that is the lookahead away, in cells of 0.3 m."""
            g = self.grid
            if self.way is None or ("1 Hz" in planner and g.sim_time - self.planned >= 1.0):
                self.planned = g.sim_time
                to = (self.goal["x_m"] / 0.05, self.goal["y_m"] / 0.05)
                self.way = fine_way(self.price, (int(g.x * FINE), int(g.y * FINE)), (int(to[0]), int(to[1])))
                if self.way is None:
                    return None
                self.way = [((i + .5) / FINE, (j + .5) / FINE) for i, j in self.way]
            k = min(range(len(self.way)), key=lambda n: math.dist(self.way[n], (g.x, g.y)))
            self.way = self.way[k:]
            ahead = next((p for p in self.way if math.dist(p, (g.x, g.y)) * 0.3 >= AHEAD_M), None)
            return [a, b] if ahead is None else [a, a, (ahead[0] - .5, ahead[1] - .5)]

        def _plan(self, a, b):
            if planner == "today":
                return super()._path(a, b)
            g, cost, before, heap = self.grid, {a: 0}, {a: None}, [(0, a)]
            while heap:
                n, c = heappop(heap)
                if c == b:
                    way = []
                    while c is not None:
                        way.append(c)
                        c = before[c]
                    return way[::-1]
                if n > cost[c]:
                    continue
                for m in ((c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)):
                    if g._cell(*m) == CELL_WALL or m in g.objects:
                        continue
                    k = n + 1 + TIGHT * (not self._clear(m, {a, b}))
                    if k < cost.get(m, math.inf):
                        cost[m], before[m] = k, c
                        heappush(heap, (k, m))
            return None

        def _note_refusal(self, reason, left, right):
            refusals.append((self.grid.sim_time, str(reason)))
            return super()._note_refusal(reason, left, right)

        def get_goal(self):
            if as_product:
                self.stuck = 0                  # explore ends a held goal, on `vetoed`
                g = self.grid
                self.trail = (self.trail + [(g.x * CELL, g.y * CELL)])[-GIVE_UP_S - 1:]
                if (self.goal and self.goal["state"] == "active" and len(self.trail) > GIVE_UP_S
                        and all(math.dist(p, self.trail[0]) < GIVE_UP_M for p in self.trail)):
                    self.robot.set_wheel_velocity(0.0, 0.0)
                    self.goal["state"] = "aborted"
                    self._goal_over("aborted")
            return super().get_goal()
    return Nav(robot)


def one(job):
    arm, house, start, seconds = job
    logging.disable(logging.ERROR)
    import live_read as live
    from control.mission_runner import MissionRunner
    from sim.grid_world import CELL_WALL
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from tests.test_explore import CELL
    as_product, planner, nav_stop, explore_stop, centres = {**ARMS, **AGAIN}[arm]
    g = build_world(house)
    def solid(c):
        return g._cell(*c) == CELL_WALL or c in g.objects
    cells = [(i, j) for j, row in enumerate(g.layout) for i in range(len(row)) if g._cell(i, j) != CELL_WALL
             and not any(solid((i + a, j + b)) for a in (-1, 0, 1) for b in (-1, 0, 1))]
    rng = random.Random(f"pilot-{house}-{start}")
    (i, j), g.theta = rng.choice(cells), rng.choice((0.0, math.pi / 2, math.pi, -math.pi / 2))
    g.x, g.y = i + .5, j + .5
    robot, refusals, goals, stalls = MockRobot(g, render=False, exact_verbs=True), [], [], []
    runner = MissionRunner(robot, policy="explore", job="survey", world=MockWorld(g),
                           navigator=navigator(robot, as_product, planner, nav_stop, centres, refusals),
                           min_distance_cm=explore_stop, mission_time_limit_s=seconds,
                           clock=lambda: g.sim_time, idle=robot.pass_time, return_to_dock=False)
    runner.start()
    agent, t0, ticks = runner.agent, g.sim_time, 0
    event = agent._event

    def noted(name, *a, **kw):
        if name == "goal_sent":
            goals.append({"t": g.sim_time, "kind": kw.get("kind")})
        elif name == "goal_ended" and goals:
            goals[-1].update(end=g.sim_time, state=kw["state"],
                             off=math.dist((g.x * CELL, g.y * CELL), kw["goal"]))
        elif name == "veto_stall" and kw.get("source") in live.WALLS:
            stalls.append(g.sim_time)
        return event(name, *a, **kw)
    agent._event = noted
    while runner.tick() and ticks < 50000:
        ticks += 1
    goals = [x for x in goals if x["kind"] in KINDS and "end" in x]
    walls = [t for t, why in refusals if live.TAG.search(why)]
    held = [bool(live.runs([t for t in walls if x["t"] <= t <= x["end"]]))
            or any(x["t"] <= t <= x["end"] for t in stalls) for x in goals]        # as live_read.py counts
    small = [(h, x) for h, x in zip(held, goals) if x["kind"] == "small_room"]
    return {"arm": arm, "house": house, "start": start, "hours": round((g.sim_time - t0) / 3600, 4),
            "goals": len(goals), "reached": sum(x["state"] == "succeeded" for x in goals), "held": sum(held),
            "far": sum(h and x["state"] != "succeeded" and x["off"] > live.FAR_M for h, x in zip(held, goals)),
            "small_room": [len(small), sum(x["state"] == "succeeded" for _, x in small), sum(h for h, _ in small)],
            "outcome": runner.status()["outcome"]}


def table(rows):
    """small_room: those goals alone, sent, reached and held. They are in the other numbers too."""
    out = []
    for a in [*ARMS, *AGAIN]:
        for h in HOUSES:
            mine = [r for r in rows if (r["arm"], r["house"]) == (a, h)]
            if not mine:
                continue
            hours, goals = sum(r["hours"] for r in mine), sum(r["goals"] for r in mine)
            out.append({"arm": a, "house": h, "hours": round(hours, 2), "goals": goals,
                        "reached_percent": round(100 * sum(r["reached"] for r in mine) / max(1, goals)),
                        "held_an_hour": round(sum(r["held"] for r in mine) / hours, 1),
                        "far_held_an_hour": round(sum(r["far"] for r in mine) / hours, 1),
                        "small_room": [sum(r["small_room"][n] for r in mine) for n in range(3)]})
    return out


def more():
    """M3 and its changes on more starts: 10 to 15 for 900 s, 20 to 27 for 600 s, and the changes on the pilot's own four."""
    jobs = [(M3, h, n, 900.0) for h in HOUSES for n in range(10, 16)]
    jobs += [(a, h, n, 600.0) for a in (M3, *AGAIN) for h in HOUSES for n in range(20, 28)]
    jobs += [(a, h, n, 600.0) for a in AGAIN for h in HOUSES for n in range(4)]
    with ProcessPoolExecutor(4) as ex:
        rows = [{**r, "seconds": j[3]} for j, r in zip(jobs, ex.map(one, jobs, chunksize=1))]
    (HERE / "pilot_more.json").write_text(json.dumps({"table": table(rows), "rows": rows}, indent=1) + "\n")
    print(*table(rows), sep="\n")


def main():
    """Runs the arms whose name has ARMS_WITH in it. The stored rows of the
    others are kept if they have the same starts and seconds."""
    if sys.argv[1:] == ["more"]:
        return more()
    starts, seconds, which = (sys.argv[1:] + ["4", "600", ""][len(sys.argv) - 1:])
    starts, seconds, out = int(starts), int(seconds), HERE / "pilot.json"
    arms = [a for a in ARMS if which in a]
    old = json.loads(out.read_text()) if out.exists() else {}
    kept = ([r for r in old["rows"] if r["arm"] not in arms]
            if (old.get("starts"), old.get("seconds")) == (starts, seconds) else [])
    jobs = [(a, h, n, float(seconds)) for a in arms for h in HOUSES for n in range(starts)]
    with ProcessPoolExecutor(4) as ex:
        rows = kept + list(ex.map(one, jobs, chunksize=1))
    out.write_text(json.dumps({"starts": starts, "seconds": seconds, "table": table(rows), "rows": rows},
                              indent=1) + "\n")
    print(*table(rows), sep="\n")


if __name__ == "__main__":
    main()
