# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.432: missions of every policy, with each stretch in which the robot gained nothing.

    python evaluations/boxed-in-search-3432/missions.py person OUT.jsonl [--cm=5|20] [--rule=SECONDS]
    python evaluations/boxed-in-search-3432/missions.py run OUT.jsonl --arm=ARM --set=known|fresh
        [--cm=5|20] [--jobs=4] [--rows=N] [--rule=SECONDS] [--force]

`MissionRunner` -> policy -> `robot/safety.py` -> `MockRobot`, in process, on simulator time, to
the real services' limits (1,200 s). Without `--rule` the rule is off; `--force` turns it on for
a policy that says no. `known`: 3.425's 80 starts (G4's 20 and 60 of seed 3425), on
which the fault was found. `fresh`: starts of seed 3432, nobody has looked at them. ARM:

    frontier   the rule-based search
    movers     the same, with a person who walks at the robot and across its way (`approach:0.5`)
    explore    a find under explore, `tests/test_explore.py`'s `FakeNav` for nav2
    survey     a survey under explore, the same
    tiered     `FrameReportedPipeline` for the detector, a stand-in cloud, cloud search
    tiered-explore   the same tiers, explore's search
    vision     the stand-in cloud decides every step

`person` (reported, no bar): the robot in a pocket one cell wide, shut on both sides and behind, and
a person standing in the only way out for 60, 110 or 150 s, then gone. Four open places a house.

The stand-in cloud (`Cloud`) steers at a target in the picture; with none it walks on and turns at
random, seeded, and 1 answer in 5 ignores what is in the way, as a model does. It is no model:
these arms show what the rule does to such a policy, not what a model would do.

A still stretch is the time since the robot's own path length (odometry) last grew by
`GAIN_M`: `s`, the seconds in it that were no wait on purpose; `refused`, the verbs that came
back not executed (counted from the last gain, where the rule counts from the first refusal
after it, so the rule may come a step or two later); `later`, whether the path grew again after it. `FakeNav` puts the robot at its
goal without the wheels, so the harness adds that way to the odometry, as nav2's wheels would.
The brain server sleeps 0.25 s between ticks, and so does this: a refused verb and a STOP take no
simulator time of their own.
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
sys.path.insert(0, str(HERE.parents[1]))

HOUSES = ("scaled_house", "home_first_floor", "complex_house")
KNOWN_N, KNOWN_SEED, FRESH_N, FRESH_SEED = 20, 3425, 20, 3432
LIMIT_S, CELL, GAIN_M, KEEP_S = 1200.0, 0.30, 0.05, 10.0
TICK_S = 0.25                       # the brain server's `tick_interval_s`
TARGET = "red backpack"
ARMS = ("frontier", "movers", "explore", "survey", "tiered", "tiered-explore", "vision")


def starts(which):
    from tests.dock_sweep import spread_starts
    if which == "fresh":
        return [("fresh", i, h, list(s)) for h in HOUSES
                for i, s in enumerate(spread_starts(h, FRESH_N, seed=FRESH_SEED))]
    g4 = json.loads((HERE.parent / "dock-3156e/g4-dev.json").read_text())
    fresh = [(h, list(s)) for h in HOUSES for s in spread_starts(h, KNOWN_N, seed=KNOWN_SEED)]
    return ([("g4", i, r["house"], r["start"]) for i, r in enumerate(g4)]
            + [("3425", i, h, s) for i, (h, s) in enumerate(fresh)])


class Cloud:
    def __init__(self, seed):
        self.rng = random.Random(seed)

    def __call__(self, frame):
        seen = [d for d in frame.get("detections") or [] if TARGET in d["label"]]
        size = None
        if seen:
            b = seen[0]["bearing_deg"]
            go = "FORWARD" if abs(b) <= 10 else "LEFT" if b < 0 else "RIGHT"
            size = None if go == "FORWARD" else max(5, int(abs(b)))
        else:
            near = (frame.get("distance_cm") or 999) < 60
            blind = self.rng.random() < 0.2
            go = ("FORWARD" if not near or blind else self.rng.choice(("LEFT", "RIGHT")))
            if not near and self.rng.random() < 0.15:
                go = self.rng.choice(("LEFT", "RIGHT"))
        scene = {"obstacles_ahead": [], "free_space": "unknown", "doorway_visible": False,
                 "important_objects": [TARGET] if seen else [], "safest_direction": go,
                 "_navigate": {"reasoning": "stand-in", "target_visible": bool(seen)}}
        if size:
            scene["turn_deg"] = size
        return scene


def quick(world):
    """`MockWorld` marks 360 rays on every map read. From the pose it last marked from, in a
    house where nothing moves, that marks nothing: skipped (most of a still mission's time)."""
    observe, last = world._observe, [None]

    def once():
        g = world.world
        at = (g.x, g.y, g.robot_x, g.robot_y)
        if at == last[0]:
            return 0
        last[0] = at
        return observe()
    world._observe = once
    return world


def build(arm, robot, grid, cm, rule, seed):
    from brain.perceive import FrameReportedPipeline
    from brain.tiered import TieredVision
    from control.mission_runner import MissionRunner
    from sim.mock_world import MockWorld
    from tests.test_explore import FakeNav
    seen = MockWorld(grid)
    kw = dict(world=seen if arm in ("movers", "person") else quick(seen), mission_time_limit_s=LIMIT_S, min_distance_cm=float(cm),
              clock=lambda: grid.sim_time, idle=robot.pass_time, return_to_dock=False)
    if rule is not None:
        kw["boxed_in_s"] = rule
    cloud = Cloud(seed)
    if arm == "survey":
        return MissionRunner(robot, job="survey", policy="explore", navigator=FakeNav(robot), **kw)
    if arm == "explore":
        return MissionRunner(robot, policy="explore", target_object=TARGET, navigator=FakeNav(robot), **kw)
    if arm.startswith("tiered"):
        tier = TieredVision(FrameReportedPipeline(TARGET), cloud, confirm_vision_fn=cloud,
                            steer_on_sight=True, hold_goal=True)
        if arm == "tiered-explore":
            kw.update(tier_search="explore", navigator=FakeNav(robot))
        return MissionRunner(robot, policy="tiered", target_object=TARGET, vision_fn=tier, **kw)
    if arm == "vision":
        return MissionRunner(robot, policy="vision", target_object=TARGET, vision_fn=cloud, **kw)
    return MissionRunner(robot, policy="frontier", target_object=TARGET, **kw)


def pockets(n=4):
    """Open places (seed 3432) with seven free cells ahead: (house, i, start)."""
    from sim.grid_world import CELL_WALL
    from sim.maps import build_world
    from tests.dock_sweep import spread_starts
    out = []
    for h in HOUSES:
        w, got = build_world(h), 0
        for x, y, deg in spread_starts(h, 60, seed=FRESH_SEED):
            t = math.radians(deg - 90)
            dx, dy, cx, cy = round(math.cos(t)), round(math.sin(t)), int(x), int(y)
            way = [(cx + dx * k - dy * s, cy + dy * k + dx * s) for k in range(-1, 8) for s in (-1, 0, 1)]
            if got < n and all(w._cell(*c) != CELL_WALL and c not in w.solid_cells for c in way):
                out.append((h, got, [x, y, deg]))
                got += 1
    return out


def shut_in(grid, start):
    """Boxes on both sides and behind; a person two cells ahead. Returns what takes them away."""
    from sim.movers import DiscMover
    t = math.radians(start[2] - 90)
    dx, dy, cx, cy = round(math.cos(t)), round(math.sin(t)), int(start[0]), int(start[1])
    for k, s in ((0, -1), (0, 1), (-1, 0), (-1, -1), (-1, 1)):
        grid.objects[cx + dx * k - dy * s, cy + dy * k + dx * s] = "box"
    who = DiscMover("person", 0.5)
    who.x, who.y = start[0] + 2 * dx, start[1] + 2 * dy
    grid.disc_movers.append(who)
    grid._discs = (who.disc(),)
    who.advance = lambda *a, **k: None

    def gone():
        grid.disc_movers.clear()
        grid._discs = ()
    return gone


def mission(arm, which, row, house, start, cm, rule, stands_s=None):
    from sim.maps import build_movers, build_world
    from sim.mock_robot import MockRobot
    from tests.approach_sweep import chassis_gap_m
    from tests.footprint_sweep import truth
    grid = build_world(house)
    grid.x, grid.y, grid.theta = start[0], start[1], math.radians(start[2] - 90)
    if arm == "movers":
        for m in build_movers(house, f"approach:0.5:{row}"):
            grid.add_mover(m)
    leaves = shut_in(grid, start) if stands_s else None
    robot = MockRobot(grid, render=False)
    jumped, contacts, walked_into = [0.0], [0], [0]
    at, read, step = [(grid.x, grid.y)], robot.get_odometry, robot.step

    def look():
        """A move that the wheels did not make is nav2's (`FakeNav`)."""
        d = math.dist(at[0], (grid.x, grid.y)) * CELL
        at[0] = (grid.x, grid.y)
        return d

    def touching():
        """The chassis on a person's disc, which `truth()` does not see."""
        return any(chassis_gap_m(grid.x, grid.y, grid.theta, d) <= 0.0 for d in grid._discs)

    def passed(dt):
        """The robot stands; only the person moves."""
        pass_time(dt)
        walked_into[0] += touching()

    def stepped(dt):
        jumped[0] += look()
        was = at[0]
        out = step(dt)
        look()
        if at[0] != was:
            contacts[0] += truth(grid)[1] <= 0.0 or touching()
        else:
            walked_into[0] += touching()
        return out

    def odometry():
        jumped[0] += look()
        o = dict(read())
        o["distance_m"] = (o.get("distance_m") or 0.0) + jumped[0]
        return o
    pass_time = robot.pass_time
    robot.step, robot.pass_time, robot.get_odometry = stepped, passed, odometry
    rooms = {c: n for n, cs in sorted(grid.rooms.items(), key=lambda kv: -len(kv[1])) for c in cs}
    runner = build(arm, robot, grid, cm, rule, f"{which}-{row}-{house}")
    runner.start()
    base, since, active, refused, last_refused = odometry()["distance_m"], 0.0, 0.0, 0, None
    stretches, entered, headings = [], set(), set()

    def close(later):
        if active >= KEEP_S or refused >= 5:
            stretches.append({"at_s": round(since, 1), "s": round(active, 1), "refused": refused,
                              "headings": len(headings), "later": later, "last": last_refused})
    more, n, been, judged = True, 0, [], None
    while more:
        t0, held0 = grid.sim_time, runner._paused_s()
        cooling = runner._cooldown_until is not None
        if leaves is not None and grid.sim_time >= stands_s:
            leaves()
            leaves = None
        more = runner.tick()
        if more:
            robot.pass_time(TICK_S)
        n += 1
        been.append((grid.sim_time, grid.x * CELL, grid.y * CELL))
        entered.add(rooms.get((int(grid.x), int(grid.y))))
        h = runner.agent.history
        if odometry()["distance_m"] - base >= GAIN_M:
            close(True)
            base, since, active, refused, last_refused = odometry()["distance_m"], grid.sim_time, 0.0, 0, None
            headings = set()
            continue
        if cooling:
            continue
        r = h[-1] if h else None
        if r is None or r is judged or r.action == "WAIT":
            continue                # no step was taken in this tick, or a wait
        judged = r
        active += max(0.0, grid.sim_time - t0 - (runner._paused_s() - held0))
        headings.add(round(grid.heading_deg / 5))
        if not r.executed:
            refused += 1
            last_refused = f"{r.action}: {str(r.detail)[:120]}"
    close(False)
    s = runner.status()
    entered.discard(None)
    late = [p for p in been if p[0] >= grid.sim_time - 300]
    span = math.hypot(*(max(p[i] for p in late) - min(p[i] for p in late) for i in (1, 2)))
    return {"arm": arm, "set": which, "row": row, "house": house, "start": start, "cm": cm, "stands_s": stands_s,
            "outcome": s["outcome"], "end_reason": s.get("end_reason"), "steps": s["step"], "ticks": n,
            "sim_s": round(grid.sim_time, 1), "metres": round(odometry()["distance_m"], 3),
            "rooms": len(entered), "contacts": contacts[0], "walked_into": walked_into[0],
            "last_300_s_span_m": round(span, 2),
            "end": [round(grid.x, 4), round(grid.y, 4), round(grid.heading_deg, 2)],
            "stuck_episodes": s.get("stuck_episodes"), "still": stretches}


def _job(a):
    logging.disable(logging.CRITICAL)
    if a[-1]:
        from dataclasses import replace
        from control import mission_policies as mp
        for p in mp.BUILTINS:
            mp._REGISTRY[p.name] = replace(p, ends_boxed_in=True)
    return mission(*a[:-1])


def _person(a):
    logging.disable(logging.CRITICAL)
    return mission("person", *a)


def main(argv):
    opts = dict((a[2:].split("=") + ["1"])[:2] for a in argv if a.startswith("--"))
    verb, out = [a for a in argv if not a.startswith("--")]
    assert verb in ("run", "person"), verb
    os.chdir(HERE.parents[1])
    cms = [int(opts["cm"])] if "cm" in opts else [5, 20]
    rule = float(opts["rule"]) if "rule" in opts else None
    todo = [] if verb == "person" else [
        (opts["arm"], w, i, h, s, cm, rule, "force" in opts) for w, i, h, s in starts(opts["set"]) for cm in cms]
    job = _job
    if verb == "person":
        job, todo = _person, [("pocket", i, h, s, cm, rule, stands) for h, i, s in pockets()
                              for cm in cms for stands in (60, 110, 150)]
    if "rows" in opts:
        todo = todo[:int(opts["rows"])]
    with Pool(int(opts.get("jobs", 4))) as pool, open(out, "w") as f:
        for r in pool.imap(job, todo, chunksize=1):
            f.write(json.dumps(r) + "\n")
            f.flush()


if __name__ == "__main__":
    main(sys.argv[1:])
