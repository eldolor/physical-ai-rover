# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.K: an escape at a drop's edge (a lip) or beside a thing, in process.

    python evaluations/lip-escape-3260k/sweep.py repro OUT.jsonl [--jobs=4]

`MissionRunner` -> explore -> `robot/safety.py` -> `MockRobot`, the drop block
in evidence mode with `tests/drop_sweep.py`'s noise, `explore_drops` on as
shipped. nav2 is that module's `VettedNav` (a stand-in: a shortest path over
cells, no costmap, no inflation, no back-up behaviour, no recovery), its
twists vetted and its veto run kept by the server's rule. The safety bar is
the row's `cm` for the stand-in and the mission alike. Truth is the chassis
outline against `v` cells (`drop_truth`) and against everything standing
(`footprint_sweep.truth`), at every simulator step.
"""
import json
import logging
import math
import random
import sys
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CELL = 0.30
HOUSES = ("home_first_floor", "scaled_house", "complex_house")
PLACE_M = 0.5                    # 3.424's "left": over this far from the spot
# 3.424 survey 1's two places (desktop, live), as house metres and compass degrees
LIP = ("home_first_floor_stairs", 2.72, 11.97, 237.5)
THING = ("home_first_floor_stairs", 14.29, 5.72, None)


def readings(world, cm):
    """(ahead cm, source, astern cm, source, left turn why, right turn why) a
    fresh controller reads at the world's pose."""
    from robot.safety import SafetyController
    from sim.mock_robot import MockRobot
    s = SafetyController(MockRobot(world, render=False, drop_sensor=True, drop_mode="evidence"), float(cm))
    for _ in range(4):
        f, fs = s.forward_clearance()
    b, bs = s.reverse_clearance()
    return f, fs, b, bs, s.pivot_blocked(+1.0), s.pivot_blocked(-1.0)


def near(place, n, seed, xy_m=0.06, deg=12.0):
    """`n` seeded poses round a live place whose chassis touches nothing and
    hangs over nothing. A place with no heading: any heading."""
    from sim.maps import build_world
    from tests.drop_sweep import drop_truth
    from tests.footprint_sweep import truth
    house, x, y, h = place
    rng, out = random.Random(f"3260k-{seed}-{house}-{x}-{y}"), []
    world = build_world(house)
    for _ in range(20000):
        if len(out) == n:
            break
        px, py = x + rng.uniform(-xy_m, xy_m), y + rng.uniform(-xy_m, xy_m)
        ph = rng.uniform(0, 360) if h is None else h + rng.uniform(-deg, deg)
        world.x, world.y, world.theta = px / CELL, py / CELL, math.radians(ph - 90)
        fell, over, _ = drop_truth(world)
        if not fell and over == 0.0 and truth(world)[1] > 0.5:
            out.append((house, round(px, 3), round(py, 3), round(ph % 360, 1)))
    return out


def strips(house, n, seed):
    """`n` seeded stairwells stamped on `house`'s open floor, each 3 or 4 by 2
    cells with a wall or a thing two cells off one long side (the strip 3.424's
    survey 1 pressed in, about 0.6 m), none cutting the free floor in two."""
    from sim.maps import _reachable, build_world
    w = build_world(house)
    free = {(x, y) for y, r in enumerate(w.layout) for x, c in enumerate(r)
            if c == "." and (x, y) not in w.objects}
    start = (w.robot_x, w.robot_y)
    floor, found = _reachable(w, start, set(w.objects)), []
    for (x, y) in sorted(free & floor):
        for dx, dy, side in ((3, 2, -1), (4, 2, -1), (3, 2, 1), (4, 2, 1), (2, 3, -1), (2, 4, -1), (2, 3, 1), (2, 4, 1)):
            pit = {(x + i, y + j) for i in range(dx) for j in range(dy)}
            if not pit <= free or any(math.dist(c, start) < 5 for c in pit):
                continue
            wide = dx > dy
            line = [(x + i, (y - 3 if side < 0 else y + dy + 2)) for i in range(dx)] if wide else \
                   [((x - 3 if side < 0 else x + dx + 2), y + j) for j in range(dy)]
            strip = [(x + i, y + dy - 1 + k if side > 0 else y - k) for i in range(dx) for k in (1, 2)] if wide else \
                    [(x + dx - 1 + k if side > 0 else x - k, y + j) for j in range(dy) for k in (1, 2)]
            if not set(strip) <= free or sum(c not in free for c in line) < 2:
                continue
            if _reachable(w, start, set(w.objects) | pit) != floor - pit:
                continue
            found.append((x, x + dx - 1, y, y + dy - 1))
    random.Random(f"3260k-strips-{house}-{seed}").shuffle(found)
    return found[:n]


def house_of(name, pit=None):
    from sim.maps import build_world
    w = build_world(name)
    if pit:
        x0, x1, y0, y1 = pit
        rows = [list(r) for r in w.layout]
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                assert rows[y][x] == "." and (x, y) not in w.objects
                rows[y][x] = "v"
        w.layout = ["".join(r) for r in rows]
    return w


def round_drop(name, pit, n, seed, lo_cm=60.0, hi_cm=250.0):
    """`n` seeded starts (house metres, compass degrees) with the centre
    `lo_cm` to `hi_cm` from the drop, on open cells the start reaches."""
    from sim.maps import _reachable
    from tests.drop_sweep import centre_to_drop_cm
    w = house_of(name, pit)
    blocked = set(w.objects) | {(x, y) for y, r in enumerate(w.layout) for x, c in enumerate(r) if c == "v"}
    cells = [c for c in sorted(_reachable(w, (w.robot_x, w.robot_y), blocked))
             if lo_cm <= centre_to_drop_cm(w, c[0] + .5, c[1] + .5) <= hi_cm]
    from tests.footprint_sweep import truth
    rng, out = random.Random(f"3260k-round-{name}-{pit}-{seed}"), []
    rng.shuffle(cells)
    for c in cells:
        h = float(rng.randrange(0, 360, 15))
        w.x, w.y, w.theta = c[0] + .5, c[1] + .5, math.radians(h - 90)
        if truth(w)[1] > 2.0 and len(out) < n:
            out.append((round(w.x * CELL, 3), round(w.y * CELL, 3), h))
    return out


def drive_in(world, robot, nav, job):
    """Drive the stand-in at `job["to"]` through the server's vet until the
    veto has held it 3 s at one spot (as the brain ends a goal), so the drop
    guard's floor memory is the one a robot that drove there has. Returns the
    source that held it, or None (it never pressed)."""
    nav.set_goal(*job["to"])
    out = None
    for _ in range(60):
        g = nav.get_goal()
        v = nav.veto.snapshot(world.sim_time)       # as the brain reads it, or as it stood at the abort
        if v and nav.stuck >= 3:
            out = v.get("source")
            break
        if g["goal"]["state"] != "active":
            break
    nav.cancel_goal()
    return out


def run(job):
    """One survey from a pose; `job` = {place, house, x, y, h, cm, limit, on}."""
    logging.disable(logging.CRITICAL)
    import brain.explore as ex
    from control.mission_runner import MissionRunner
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from sim.sensors import DistanceSensorModel
    from tests.drop_sweep import NOISE, _vetted_nav_class, drop_truth
    from tests.footprint_sweep import truth
    t0 = time.time()
    if hasattr(ex, "ESCAPE_CREEP_BACK"):
        ex.ESCAPE_CREEP_BACK = bool(job.get("on"))
    world = house_of(job["house"], job.get("pit"))
    world.x, world.y, world.theta = job["x"] / CELL, job["y"] / CELL, math.radians(job["h"] - 90)
    robot = MockRobot(world, render=False, drop_mode=job.get("drop", "on"))
    robot._drop_model = DistanceSensorModel(noise_stddev_cm=NOISE["noise_stddev_cm"],
                                            dropout_rate=NOISE["dropout_rate"],
                                            rng=random.Random(f"3260k-{job['house']}-{job['x']}-{job['y']}-{job['h']}"))
    has_drop = any("v" in r for r in world.layout)
    st = {"fell": False, "over": 0.0, "edge": math.inf, "gap": math.inf, "contacts": 0, "m": 0.0,
          "rooms": set(), "at": (world.x, world.y, world.theta), "left_t": None}
    step = robot.step
    x0, y0 = world.x, world.y

    def judged(dt):
        out = step(dt)
        at = (world.x, world.y, world.theta)
        if at != st["at"]:
            st["m"] += math.hypot(at[0] - st["at"][0], at[1] - st["at"][1]) * CELL
            st["at"] = at
            st["rooms"].add(world.room_at(math.floor(world.x), math.floor(world.y)))
            g = truth(world)[1]
            st["gap"], st["contacts"] = min(st["gap"], g), st["contacts"] + (g <= 0.0)
            if has_drop:
                f, o, e = drop_truth(world)
                st["fell"], st["over"] = st["fell"] or f, max(st["over"], o)
                st["edge"] = min(st["edge"], e)
            if st["left_t"] is None and math.hypot(at[0] - x0, at[1] - y0) * CELL > PLACE_M:
                st["left_t"] = round(world.sim_time - st.get("t0", 0.0), 1)
        return out
    robot.step = judged
    nav = _vetted_nav_class()(robot, veto_rule="3.260.D")
    nav.safety.min_distance_cm = float(job["cm"])
    if job.get("to"):
        held = drive_in(world, robot, nav, job)
        f, b = nav.safety.forward_clearance(), nav.safety.reverse_clearance()
        job = {**job, "held_by": held, "ahead": f, "astern": b, "t0": round(world.sim_time, 1),
               "pressed_at": [round(world.x * CELL, 3), round(world.y * CELL, 3), round(math.degrees(world.theta) % 360, 1)]}
        if job.get("only") and held != job["only"]:
            return {**job, "skipped": True}
        st.update(m=0.0, left_t=None, rooms=set(), edge=math.inf, gap=math.inf, contacts=0, over=0.0)
        x0, y0 = world.x, world.y
    t_start = st["t0"] = world.sim_time
    runner = MissionRunner(robot, policy="explore", job="survey", navigator=nav, world=MockWorld(world),
                           mission_time_limit_s=job.get("limit", 1200.0), min_distance_cm=float(job["cm"]),
                           clock=lambda: world.sim_time - t_start, idle=robot.pass_time, explore_drops="on",
                           return_to_dock=False)
    ag, verbs = runner.agent, []
    # Every verb explore asks for itself: what was read just before, what came of it.
    verb = ag._verb

    def logged(action, **kw):
        f, b = ag.safety.forward_clearance(), ag.safety.reverse_clearance()
        p = (world.x, world.y)
        out = verb(action, **kw)
        verbs.append([round(world.sim_time, 1), action, kw.get("speed"), kw.get("angle"), bool(out[1]), out[0] == "WAIT",
                      f[0], f[1], b[0], b[1], round(math.hypot(world.x - p[0], world.y - p[1]) * 30, 1)])
        return out
    ag._verb = logged
    runner.start()
    ticks = 0
    while runner.tick() and ticks < 6000 and not st["fell"]:
        ticks += 1
    s = runner.status()
    keep = ("goal_sent", "goal_ended", "escape", "creep", "veto_stall", "hazard")
    ev = [{k: e[k] for k in ("event", "t", "state", "why", "source", "way", "executed", "nudge", "pose", "kind", "goal") if k in e}
          for e in ag.events if e["event"] in keep]
    return {**job, "outcome": s.get("outcome"), "end_reason": str(s.get("end_reason"))[:120],
            "rooms": len(st["rooms"] - {"unknown"}), "m": round(st["m"], 2), "sim_s": round(world.sim_time, 1),
            "fell": st["fell"], "over": round(st["over"], 2), "edge": round(st["edge"], 2) if has_drop else None,
            "gap": round(st["gap"], 2), "contacts": st["contacts"], "left_t": st["left_t"], "ticks": ticks,
            "escapes": ag.escapes, "verbs": verbs, "events": ev, "wall_s": round(time.time() - t0, 1)}


def pool(jobs, out, n):
    with Pool(n) as p, open(out, "w") as fh:
        for r in p.imap_unordered(run, jobs):
            fh.write(json.dumps(r) + "\n")


def around(cms, starts_, pits, seed, limit):
    """Missions that drive to the drop themselves."""
    houses = [("home_first_floor_stairs", None), ("scaled_house_stairs", None)]
    houses += [(h, p) for h in ("home_first_floor", "scaled_house", "complex_house") for p in strips(h, pits, seed)]
    return [{"place": "round", "house": h, "pit": p, "x": x, "y": y, "h": a, "cm": cm, "limit": limit, "on": False}
            for h, p in houses for x, y, a in round_drop(h, p, starts_, seed) for cm in cms]


def presses(name, pit, n, seed):
    """`n` seeded drives at a drop: a start in the strip beside it (40 to 50 cm) and a goal on
    the far side, so the straight way crosses it."""
    from tests.footprint_sweep import truth
    w = house_of(name, pit)
    v = [(x, y) for y, r in enumerate(w.layout) for x, c in enumerate(r) if c == "v"]
    cx, cy = sum(c[0] + .5 for c in v) / len(v), sum(c[1] + .5 for c in v) / len(v)
    rng, out = random.Random(f"3260k-press-{name}-{pit}-{seed}"), []
    pool_ = round_drop(name, pit, 400, seed, 40.0, 50.0)
    for x, y, h in pool_:
        if len(out) == n:
            break
        gx, gy = cx + (cx - x / CELL), cy + (cy - y / CELL)
        far = [(a, b) for a, b in ((math.floor(gx) + i, math.floor(gy) + j) for i in range(-2, 3) for j in range(-2, 3))
               if 0 <= b < len(w.layout) and 0 <= a < len(w.layout[0]) and w.layout[b][a] == "." and (a, b) not in w.objects]
        if not far:
            # nothing beyond (a drop at a wall): a goal over the drop itself, as nav2 is given one past it
            far = v
        a, b = rng.choice(far)
        out.append({"house": name, "pit": pit, "x": x, "y": y, "h": h,
                    "to": [round((a + .5) * CELL, 3), round((b + .5) * CELL, 3)]})
    return out


def things(house, n, seed):
    """`n` seeded poses beside a wall or a thing, touching nothing, where a
    default REVERSE is refused and a creep back is not (4 to 19.5 cm astern),
    with nav2's own line ahead refused too (12 cm at 0.20 m/s, 5 cm stop)."""
    from robot.safety import SafetyController
    from sim.maps import _reachable
    from sim.mock_robot import MockRobot
    from tests.footprint_sweep import truth
    w = house_of(house)
    cells = sorted(_reachable(w, (w.robot_x, w.robot_y), set(w.objects)))
    rng, out = random.Random(f"3260k-things-{house}-{seed}"), []
    s = SafetyController(MockRobot(w, render=False), 5.0)
    while len(out) < n:
        cx, cy = rng.choice(cells)
        w.x, w.y, w.theta = cx + rng.random(), cy + rng.random(), rng.uniform(-math.pi, math.pi)
        if truth(w)[1] < 1.3:
            continue
        f, b = s.forward_clearance(), s.reverse_clearance()
        if f[0] is None or b[0] is None or f[0] > 12.0 or not 4.0 < b[0] < 19.5:
            continue
        out.append({"place": "thing", "house": house, "x": round(w.x * CELL, 4), "y": round(w.y * CELL, 4),
                    "h": round((math.degrees(w.theta) + 90) % 360, 2), "ahead": f, "astern": b})
    return out


def lips(n, pits, seed):
    sites = [("home_first_floor_stairs", None), ("scaled_house_stairs", None)]
    sites += [(h, p) for h in ("home_first_floor", "scaled_house", "complex_house") for p in strips(h, pits, seed)]
    return [{**j, "place": "lip", "only": "drop_edge"} for h, p in sites for j in presses(h, p, n, seed)]


def main(argv):
    n = next((int(a[7:]) for a in argv if a.startswith("--jobs=")), 4)
    if argv[0] == "repro":
        jobs = [{"place": k, "house": h, "x": x, "y": y, "h": hd, "cm": cm, "limit": 200.0, "on": False}
                for k, pl in (("lip", LIP), ("thing", THING)) for h, x, y, hd in near(pl, 12, "repro")
                for cm in (5, 20)]
        pool(jobs, argv[1], n)
    if argv[0] == "lips":              # lips OUT.jsonl STARTS PITS SEED CM LIMIT
        a = argv[2:7]
        pool([{**j, "cm": int(a[3]), "limit": float(a[4]), "on": False} for j in lips(int(a[0]), int(a[1]), a[2])],
             argv[1], n)
    if argv[0] == "things":            # things OUT.jsonl N SEED CM LIMIT
        a = argv[2:6]
        pool([{**j, "cm": int(a[2]), "limit": float(a[3]), "on": False} for h in HOUSES
              for j in things(h, int(a[0]), a[1])], argv[1], n)
    if argv[0] == "round":
        pool([{**j, "drop": "on"} for j in around((5,), 3, 2, "repro", 150.0)], argv[1], n)


if __name__ == "__main__":
    main(sys.argv[1:])
