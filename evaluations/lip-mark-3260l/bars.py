#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.L's in-process bars (the section's table), paired on against off.

    python evaluations/lip-mark-3260l/bars.py run l2|l3|l4|l5|l6|l11 OUT.jsonl [--seed=eval-L] [--n=N] [--jobs=4]
    python evaluations/lip-mark-3260l/bars.py l10 OUT.json            # in the tree under test
    python evaluations/lip-mark-3260l/bars.py score l2|... OUT.jsonl

`MissionRunner` -> explore -> `robot/safety.py` -> `MockRobot`, drop mode `on`
with `tests/drop_sweep.py`'s noise, the 5 cm stop, `VettedNav` for nav2 (a
shortest path over 30 cm cells). The brain has a drop guard of its own, folded
only by its own reads, as on the real path. Truth at every simulator step.

A goal is "refused at an edge" when it ends other than succeeded with a
`drop_edge` press of 2 s, the rule the mark uses, in both arms. "Boxed in": the
mission ended `blocked`, or `exhausted` with under BOXED_CELLS cells in reach at
its last choice. "No progress": a stretch of 30 s or more with the center within
0.15 m of where the stretch began (a 0.30 m circle), the mission running.
"""
import json
import logging
import math
import random
import sys
import time
from collections import deque
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "evaluations/lip-escape-3260k")]
CELL = 0.30
CIRCLE_M, STILL_S, LONG_S = 0.15, 30.0, 60.0
STAIRS = ("home_first_floor_stairs", "scaled_house_stairs")


def group_of(world, x, y):
    """The connected group of drop cells nearest a true center (cells) within
    0.6 m, as its least cell; None with none that near."""
    best, bd = None, 0.6
    for j, r in enumerate(world.layout):
        for i, c in enumerate(r):
            if c == "v":
                d = CELL * math.hypot(max(i - x, 0, x - i - 1), max(j - y, 0, y - j - 1))
                if d <= bd:
                    best, bd = (i, j), d
    if best is None:
        return None
    seen, q = {best}, deque([best])
    while q:
        i, j = q.popleft()
        for n in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
            if n not in seen and world.layout[n[1]][n[0]] == "v":
                seen.add(n)
                q.append(n)
    return list(min(seen))


def false_edges(robot, seed):
    """3.222's false edges put in the drop block: a new draw each frame."""
    rng, grid, last = random.Random(f"false-{seed}"), robot.get_depth_grid, {}

    def draw():
        # Poisson, mean 2.9, side by side in columns 64 to 79, one range
        n, p, lim = 0, rng.random(), math.exp(-2.9)
        while p > lim and n < 16:
            n, p = n + 1, p * rng.random()
        at = rng.randint(64, 80 - n) if n else 64
        return n, at, round(rng.uniform(49.0, 60.0), 1)

    def noisy():
        g = grid()
        b = g.get("drop") if isinstance(g, dict) else None
        if not b or len(b.get("zones") or ()) != 96:
            return g
        t = robot.grid.sim_time if hasattr(robot, "grid") else robot.world.sim_time
        if last.get("t") != t:
            last.update(t=t, d=draw())
        n, at, d = last["d"]
        zones = list(b["zones"])
        for k in range(at, at + n):
            z = zones[k]
            if not (z.get("kind") == "edge" and (z.get("distance_cm") or 999) < d):
                zones[k] = {**z, "status": "range", "distance_cm": d, "kind": "edge"}
        return {**g, "drop": {**b, "zones": zones}}
    robot.get_depth_grid = noisy


def run(job):
    logging.disable(logging.CRITICAL)
    import brain.explore as ex
    from brain import dock as docking
    from control.mission_runner import OUT_OF_BUDGET, MissionRunner
    from robot.drop_guard import DropGuard
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from sim.sensors import DistanceSensorModel
    from sweep import drive_in, house_of
    from tests.drop_sweep import NOISE, _vetted_nav_class, drop_truth
    from tests.footprint_sweep import truth
    t0 = time.time()
    world = house_of(job["house"], job.get("pit"))
    world.x, world.y, world.theta = job["x"] / CELL, job["y"] / CELL, math.radians(job["h"] - 90)
    robot = MockRobot(world, render=False, drop_mode="on")
    robot._drop_model = DistanceSensorModel(noise_stddev_cm=NOISE["noise_stddev_cm"], dropout_rate=NOISE["dropout_rate"],
                                            rng=random.Random(f"3260l-{job['house']}-{job['x']}-{job['y']}-{job['h']}"))
    if job.get("false"):
        false_edges(robot, f"{job['house']}-{job['x']}-{job['y']}-{job['h']}-{job.get('job')}")
    has_drop = any("v" in r for r in world.layout)
    st = {"fell": False, "over": 0.0, "contacts": 0, "m": 0.0, "rooms": set(), "at": (world.x, world.y, world.theta),
          "far": 0.0, "from": None, "anchor": None, "still": [], "live": False}
    step = robot.step

    def still(end=False):
        x, y, t = world.x * CELL, world.y * CELL, world.sim_time
        a = st["anchor"]
        if a is None or end or math.hypot(x - a[0], y - a[1]) > CIRCLE_M:
            if a is not None and t - a[2] >= STILL_S:
                st["still"].append(round(t - a[2], 1))
            st["anchor"] = (x, y, t)

    def judged(dt):
        out = step(dt)
        at = (world.x, world.y, world.theta)
        if at != st["at"]:
            st["m"] += math.hypot(at[0] - st["at"][0], at[1] - st["at"][1]) * CELL
            st["at"] = at
            st["rooms"].add(world.room_at(math.floor(world.x), math.floor(world.y)))
            st["contacts"] += truth(world)[1] <= 0.0
            if has_drop:
                f, o, _ = drop_truth(world)
                st["fell"], st["over"] = st["fell"] or f, max(st["over"], o)
            if st["from"]:
                st["far"] = max(st["far"], math.hypot(at[0] - st["from"][0], at[1] - st["from"][1]) * CELL)
            if st["live"]:
                still()
        return out
    robot.step = judged
    nav = _vetted_nav_class()(robot, veto_rule="3.260.D")
    nav.safety.min_distance_cm = 5.0
    if job.get("to") and job.get("drive_in"):
        held = drive_in(world, robot, nav, job)
        job = {**job, "held_by": held, "pressed_at": [round(world.x * CELL, 3), round(world.y * CELL, 3)]}
        if held != "drop_edge":
            return {**job, "skipped": True}
    st.update(m=0.0, contacts=0, over=0.0, rooms={world.room_at(math.floor(world.x), math.floor(world.y))},
              live=True)
    st["from"] = (world.x, world.y)
    st["anchor"] = (world.x * CELL, world.y * CELL, world.sim_time)     # a mission may start stuck
    start_t = world.sim_time
    kw = {"target_object": job["target"]} if job.get("job") == "find" else {"job": "survey"}
    if job.get("on") is not None:
        kw["explore_lip_marks"] = "on" if job["on"] else "off"
    posts, sent = [], []
    if job.get("stop_only"):              # L7: what nav2 is told, and where the robot is at each goal
        n_post, n_goal = nav.set_hazards, nav.set_goal

        def posting(spots, map_id=None):
            posts.append(([dict(s) for s in spots], [world.x * CELL, world.y * CELL]))
            return n_post(spots, map_id=map_id)

        def sending(x, y):
            sent.append([world.x * CELL, world.y * CELL, x, y])
            return n_goal(x, y)
        nav.set_hazards, nav.set_goal = posting, sending
    runner = MissionRunner(robot, policy="explore", navigator=nav, world=MockWorld(world), min_distance_cm=5.0,
                           mission_time_limit_s=job.get("limit", 1200.0), clock=lambda: world.sim_time - start_t,
                           idle=robot.pass_time, explore_drops="on", return_to_dock=bool(job.get("dock")), **kw)
    ag = runner.agent
    g0 = ag.safety._drop_guard()
    own = DropGuard(g0.half_len, g0.half_wid, g0.side_margin)
    ag.safety._drop_guard = lambda: own
    ends, reach_n, log = [], [None], []
    ended, reach, verb, send = ag._goal_ended, ex.reach, ag._verb, nav.set_goal

    def goal_ended(state, now):
        goal = ag._goal
        press = ag._edge_press(goal, ag.clock()) if goal else None
        if press and press[0] >= 2.0 and press[1] <= 2.0 and state != "succeeded":
            ends.append({"sent": len(sent), "t": round(now, 1), "at": [round(world.x * CELL, 3), round(world.y * CELL, 3)],
                         "stairwell": group_of(world, world.x, world.y), "kind": goal["kind"],
                         "goal": [round(goal["x_m"], 2), round(goal["y_m"], 2)]})
        return ended(state, now)
    ag._goal_ended = goal_ended

    def reached(*a, **k):
        r = reach(*a, **k)
        reach_n[0] = len(r)
        return r
    ex.reach = reached
    if job.get("trace"):
        def v(action, **k):
            out = verb(action, **k)
            log.append(["verb", round(world.sim_time, 2), action, sorted(map(str, k.items())), bool(out[1]), world.x, world.y, world.theta])
            return out

        def s(x, y):
            log.append(["goal", round(world.sim_time, 2), x, y])
            return send(x, y)
        post = nav.set_hazards

        def h(spots, map_id=None):
            log.append(["post", round(world.sim_time, 2), spots])
            return post(spots, map_id)
        ag._verb, nav.set_goal, nav.set_hazards = v, s, h
    runner.start()
    ids605 = None
    try:
        if job.get("stop_only"):
            ag._send(*job["to"], "frontier", ag.clock())
            for _ in range(90):
                if ends or not runner.tick():
                    break
            if not ends or not ends[0]["stairwell"]:
                return {**job, "skipped": True}
            # The goals sent BEFORE that end: explore may send the next one in the same tick.
            # The counted L7 run read len(sent) here and so took a later start at stops 2, 10, 13 and 20.
            n = ends[0]["sent"]
            for _ in range(60):
                if len(sent) > n or not runner.tick():
                    break
            at = sent[n][:2] if len(sent) > n else [world.x * CELL, world.y * CELL]
            return {**job, "pressed_at": ends[0]["at"], "next_from": [round(v, 3) for v in at], "sent_next": len(sent) > n,
                    "post": posts[-1] if posts else [[], at], "lips": ag.lip_stats(), "fell": st["fell"]}
        if job.get("to") and job.get("dock"):
            # a refusal at a lip through the agent's own goal, then home from there
            ag._send(*job["to"], "frontier", ag.clock())
            for _ in range(90):
                if ends or not runner.tick():
                    break
            if not ends:
                return {**job, "skipped": True}
            runner._dock = dict(job["dock"])
            runner._finish(OUT_OF_BUDGET, "the bar's end")
        inj = None
        if job.get("across") and job["on"]:
            from brain import hazards as hz
            if ag.hazards is None:
                ag.hazards = hz.HazardList()
            ag._hazard_map = ag._pose().get("map_id")
            for x, y in job["across"]:
                ag.hazards.add_lip(x, y, ag.clock())
            inj = [tuple(p) for p in job["across"]]
        ticks = 0
        while runner.tick() and ticks < 8000 and not st["fell"]:
            ticks += 1
            if inj and ids605 is None and ag.clock() >= 605.0:
                ids605 = sum(any(math.dist((x, y), p) < 1e-6 for p in inj) for x, y, _ in ag.hazards.live(ag.clock()))
            if job.get("room") and job["room"] in st["rooms"]:
                break
    finally:
        ex.reach = reach
    still(end=True)
    s = runner.status()
    lip = getattr(ag, "lip_stats", lambda: None)() or {}
    out = {**job, "outcome": s.get("outcome"), "found": s.get("outcome") == "found", "rooms": len(st["rooms"] - {"unknown"}),
           "m": round(st["m"], 2), "sim_s": round(world.sim_time - start_t, 1), "fell": st["fell"], "over": round(st["over"], 2),
           "contacts": st["contacts"], "far_m": round(st["far"], 2), "ends": ends, "ticks": ticks,
           "boxed_in": s.get("outcome") == "blocked" or (s.get("outcome") == "exhausted" and (reach_n[0] or 0) < ex.BOXED_CELLS),
           "still": st["still"], "lips": lip, "escapes": ag.escapes, "charged": ag.escapes_charged,
           "left_605": ids605, "wall_s": round(time.time() - t0, 1)}
    if job.get("room"):
        out["entered"] = job["room"] in st["rooms"]
    if job.get("dock"):
        out["return"] = {k: (runner._return or {}).get(k) for k in ("state", "reason")}
        out["docked"] = out["return"]["state"] == docking.DOCKED
    if job.get("trace"):
        out["trace"] = log
    return out


# ---------- the rows ----------

def passages(seed, n_each=12):
    """L4: two stamped houses, the drop beside a passage 2 cells wide that is the
    only way to a room (one cell is under 33 cm, so no way for this robot)."""
    from sim.maps import build_world
    out = []
    for house in ("home_first_floor", "scaled_house", "complex_house"):
        w = build_world(house)
        free = {(x, y) for y, r in enumerate(w.layout) for x, c in enumerate(r) if c not in "#" and (x, y) not in w.objects}
        found = []
        for (x, y) in sorted(free):
            for dx, dy in ((2, 2), (3, 2), (2, 3), (4, 2), (2, 4)):
                pit = {(x + i, y + j) for i in range(dx) for j in range(dy)}
                if not pit <= free or any(w.layout[j][i] != "." for i, j in pit):
                    continue
                for strip in ([(x + dx + k, y) for k in range(2)], [(x - 1 - k, y) for k in range(2)],
                              [(x, y + dy + k) for k in range(2)], [(x, y - 1 - k) for k in range(2)]):
                    side = (1, 0) if strip[0][0] != strip[1][0] else (0, 1)
                    s = 1 if (strip[1][0] - strip[0][0] + strip[1][1] - strip[0][1]) > 0 else -1
                    past = (strip[1][0] + s * side[0], strip[1][1] + s * side[1])
                    if not set(strip) <= free or past in free:
                        continue
                    comps = blocks(free - pit)
                    cut = blocks(free - pit - set(strip))
                    big = max(comps, key=len)
                    if not set(strip) <= big:
                        continue
                    parts = sorted((c for c in cut if c & big), key=len, reverse=True)
                    if len(parts) < 2 or len(parts[0]) < 60:
                        continue
                    for room, cells in sorted(w.rooms.items()):
                        cells = {tuple(c) for c in cells} & free
                        for far, near in ((parts[1], parts[0]), (parts[0], parts[1])):
                            if len(cells) >= 12 and cells - pit <= far | set(strip) and len(near) >= 60:
                                found.append((x, x + dx - 1, y, y + dy - 1, room, tuple(strip), tuple(sorted(near))))
        if found:
            random.Random(f"3260l-pass-{house}-{seed}").shuffle(found)
            out.append((house, found))
    rows = []
    for house, found in out[:2]:
        rng, k = random.Random(f"3260l-pass-starts-{house}-{seed}"), 0
        while sum(r["house"] == house for r in rows) < n_each:
            x0, x1, y0, y1, room, strip, near = found[k % len(found)]
            k += 1
            c = rng.choice([c for c in near if min(math.dist(c, s) for s in strip) > 4])
            horizontal = strip[0][1] == strip[1][1]
            lo = min(s[0] if horizontal else s[1] for s in strip) * CELL
            mid = ((strip[0][1] if horizontal else strip[0][0]) + 0.5) * CELL
            pts = [lo + 0.05 + 0.10 * i for i in range(6)]
            rows.append({"house": house, "pit": [x0, x1, y0, y1], "room": room, "x": round((c[0] + .5) * CELL, 3),
                         "y": round((c[1] + .5) * CELL, 3), "h": float(rng.randrange(0, 360, 90)), "job": "survey",
                         "limit": 900.0, "strip": [list(s) for s in strip],
                         "lip_line": [[round(p, 3), round(mid, 3)] if horizontal else [round(mid, 3), round(p, 3)] for p in pts]})
    return rows


def blocks(free):
    """Connected parts of the free cells the robot fits: in some 2 x 2 block, a step only within one."""
    ok = {}
    for (x, y) in free:
        b = {(x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)}
        if b <= free:
            for c in b:
                ok.setdefault(c, set()).update(b)
    parts, seen = [], set()
    for c in ok:
        if c in seen:
            continue
        comp, q = {c}, deque([c])
        while q:
            for n in ok[q.popleft()]:
                if n not in comp:
                    comp.add(n)
                    q.append(n)
        seen |= comp
        parts.append(comp)
    return parts


def homes(seed, n=24):
    """L6: presses at the lips of the two stairs houses, a dock for each: every
    third within 0.5 m of the drop (its center 0.35 to 0.5 m off)."""
    from sweep import house_of, presses, round_drop
    rng, rows = random.Random(f"3260l-home-{seed}"), []
    for house in STAIRS:
        near = round_drop(house, None, 200, f"{seed}-near", 35.0, 50.0)
        far = round_drop(house, None, 200, f"{seed}-far", 150.0, 500.0)
        for k, j in enumerate(presses(house, None, 4 * n, f"{seed}-home")):
            w = house_of(house)
            x, y, h = rng.choice(near if k % 3 == 0 else far)
            rows.append({**j, "job": "survey", "limit": 1200.0, "near_dock": k % 3 == 0,
                         "dock": {"x_m": x, "y_m": y, "theta": h}})
            del w
    return rows


def jobs_of(bar, seed, n):
    from sweep import lips
    from tests.drop_sweep import mission_starts
    if bar == "l2":
        js = [{**j, "drive_in": True, "job": "survey", "limit": 120.0} for j in lips(12, 1, seed)]
        return [{**j, "on": on} for j in js for on in (True, False)]
    if bar in ("l3", "l11"):
        per = (n or (160 if bar == "l3" else 80)) // 4
        js = [{"house": h, "x": round(x * CELL, 3), "y": round(y * CELL, 3), "h": float(a), "job": k, "target": t}
              for h in STAIRS for k in ("find", "survey") for x, y, a, t in mission_starts(h, per, f"{seed}-{bar}-{k}")]
        if bar == "l3":
            return [{**j, "on": on} for j in js for on in (True, False)]
        return [{**j, "on": on, "false": f} for j in js for on, f in ((False, False), (False, True), (True, True))]
    if bar == "l4":
        return [{**j, "on": on} for j in passages(seed) for on in (True, False)]
    if bar == "l5":
        return [{**j, "on": on, "across": j["lip_line"]} for j in passages(seed) for on in (True, False)]
    if bar == "l6":
        return [{**j, "on": on} for j in homes(seed) for on in (True, False)]
    raise SystemExit(bar)


def key(r):
    return (r["house"], str(r.get("pit")), r["x"], r["y"], r["h"], r.get("job"), str(r.get("to")), str(r.get("dock")))


def pairs(rows, want=None):
    """Rows kept only when no arm was skipped; `want` caps them, in job order."""
    by = {}
    for r in rows:
        by.setdefault(key(r), []).append(r)
    ok = [v for v in by.values() if not any(r.get("skipped") for r in v)]
    return ok


def main(argv):
    opt = {a[2:].split("=")[0]: a.split("=")[1] for a in argv if a.startswith("--") and "=" in a}
    argv = [a for a in argv if not a.startswith("--")]
    seed, n = opt.get("seed", "eval-L"), int(opt.get("n", 0))
    if argv[0] == "run":
        js = jobs_of(argv[1], seed, n)
        if opt.get("first"):
            js = js[:int(opt["first"])]
        for i, j in enumerate(js):
            j["i"] = i
        with Pool(int(opt.get("jobs", 4)), maxtasksperchild=20) as p, open(argv[2], "w") as fh:
            for r in p.imap_unordered(run, js):
                fh.write(json.dumps({**r, "seed": seed}) + "\n")
                fh.flush()
    elif argv[0] == "l10":
        from tests.drop_sweep import mission_starts
        js = [{"house": h, "x": round(x * CELL, 3), "y": round(y * CELL, 3), "h": float(a), "job": k, "target": t,
               "limit": 600.0, "trace": True}
              for h in STAIRS for k in ("find", "survey") for x, y, a, t in mission_starts(h, 3, f"eval-L10-{k}")]
        with Pool(4) as p:
            rows = p.map(run, js)
        for r in rows:
            r.pop("wall_s"), r.pop("lips")
        Path(argv[1]).write_text(json.dumps(rows))
    elif argv[0] == "score":
        import score
        score.main(argv[1], argv[2])


if __name__ == "__main__":
    main(sys.argv[1:])
