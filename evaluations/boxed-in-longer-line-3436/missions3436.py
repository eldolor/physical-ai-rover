# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.436: 3.432's missions on fresh starts, with both arms of a mission from one run.

    python evaluations/boxed-in-longer-line-3436/missions3436.py starts
    python evaluations/boxed-in-longer-line-3436/missions3436.py run STAGE [--line=L] [--jobs=4] [--blocks=N]

`MissionRunner` -> policy -> `robot/safety.py` -> `MockRobot`, in process, on simulator time to 1,200 s, with 3.432's
own `build()`, `shut_in()` and stand-in cloud. `starts` draws `starts.json` (seed tag 3436). `run` appends to
STAGE.jsonl and skips the rows already there, so a stage that was cut off goes on where it stopped. STAGES says
what each one is.

`mode` of a row: `off` (no rule), `shadow` (the rule's own `_boxed_in()` is asked at every step; where it would end the
mission, the row at that moment goes into `ended` and the mission goes on), `on` (the rule ends it).
"""
import json
import logging
import math
import os
import random
import sys
import time
import zlib
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "evaluations/boxed-in-search-3432")]
import missions as old  # noqa: E402  (3.432's harness)

CELL, GAIN_M, TICK_S = old.CELL, old.GAIN_M, old.TICK_S
SPEEDS = (0.5, 1.2, 2.5)
SETS = {"design": (10, 30), "judge": (20, 60), "pocket": (4, 28)}      # a simulator house, ProcTHOR houses
SAME = ("outcome", "end_reason", "steps", "metres", "rooms", "end", "sim_s")
KEY = ("set", "i", "arm", "speed", "cm", "stands_s", "mode", "slow_map", "force", "line")


# -- the starts --

def _free(w, x, y):
    return all(w.layout[y + b][x + a] == "." and (x + a, y + b) not in w.objects for a in (-1, 0, 1) for b in (-1, 0, 1))


def _way(w, x, y, deg):
    """3.432's `pockets()`: three cells wide, from one behind to seven ahead."""
    from sim.grid_world import CELL_WALL
    t = math.radians(deg - 90)
    dx, dy = round(math.cos(t)), round(math.sin(t))
    return all(w._cell(*c) != CELL_WALL and c not in w.solid_cells
               for c in ((x + dx * k - dy * s, y + dy * k + dx * s) for k in range(-1, 8) for s in (-1, 0, 1)))


def _holds(house, start):
    """While the person stands there the robot creeps up to them, then gains under 5 cm from 10 s to 60 s
    (amendment 1), at both stops."""
    for cm in (5, 20):
        still = mission(house, start, "frontier", cm, stands_s=math.inf, limit_s=60.0)["still"]
        if not (still and not still[-1]["later"] and still[-1]["at_s"] <= 10.0):
            return False
    return True


def _draw(a):
    logging.disable(logging.CRITICAL)
    which, house, n, used = a
    from sim.maps import build_world
    w, rng = build_world(house), random.Random(f"3436-{which}-{house}")
    cells = [(x, y) for y in range(1, len(w.layout) - 1) for x in range(1, len(w.layout[0]) - 1)
             if _free(w, x, y) and (x, y) not in used]
    rng.shuffle(cells)
    out = []
    for x, y in cells:
        for deg in ([rng.randrange(0, 360, 90)] if which != "pocket" else rng.sample((0, 90, 180, 270), 4)):
            s = [x + 0.5, y + 0.5, deg]
            if len(out) < n and (which != "pocket" or (_way(w, x, y, deg) and _holds(house, s))):
                out.append(s)
                break
    return out


def draw_starts():
    from sim.maps.procthor import usable
    used = {h: set() for h in old.HOUSES}
    for h, s in [(h, s) for _, _, h, s in old.starts("known") + old.starts("fresh")] + [(h, s) for h, _, s in old.pockets()]:
        used[h].add((int(s[0]), int(s[1])))
    pool = usable("train")
    random.Random("3436-houses").shuffle(pool)
    out = {}
    with Pool(4) as p:
        for which, (per, many) in SETS.items():
            sim = p.map(_draw, [(which, h, per, used[h]) for h in old.HOUSES])
            for h, got in zip(old.HOUSES, sim):
                assert len(got) == per, (which, h, len(got))
                used[h] |= {(int(s[0]), int(s[1])) for s in got}
            far = []
            while len(far) < many:
                todo, pool = pool[:many - len(far)], pool[many - len(far):]
                far += [(f"procthor:train:{n}", g[0]) for n, g in
                        zip(todo, p.map(_draw, [(which, f"procthor:train:{n}", 1, ()) for n in todo])) if g]
            near = [[(h, s) for s in got] for h, got in zip(old.HOUSES, sim)]
            if which == "judge":        # bar 1's first 80, then blocks of 10
                rows = [x for g in near for x in g[:10]] + far[:50]
                rest = [x for t in zip(*(g[10:] for g in near)) for x in t] + far[50:]
                rows += rest
            else:
                rows = [x for g in near for x in g] + far
            out[which] = [{"i": i, "house": h, "start": s} for i, (h, s) in enumerate(rows)]
    (HERE / "starts.json").write_text("{\n" + ",\n".join(
        f' "{k}": [\n  ' + ",\n  ".join(json.dumps(r) for r in v) + "\n ]" for k, v in out.items()) + "\n}\n")
    print({k: len(v) for k, v in out.items()})


# -- one mission --

def _quick(world):
    """`old.quick()`, and for a person who stands still too."""
    observe, last = world._observe, [None]

    def once():
        g = world.world
        at = (g.x, g.y, g.robot_x, g.robot_y, tuple(g._discs), len(g.objects))
        if at == last[0]:
            return 0
        last[0] = at
        return observe()
    world._observe = once
    return world


def mission(house, start, arm, cm, *, speed=None, seed="", stands_s=None, mode="off", line=None, slow_map=False,
            force=False, limit_s=old.LIMIT_S):
    from control import mission_policies as mp
    from sim.maps import build_movers, build_world
    from sim.mock_robot import MockRobot
    from tests.approach_sweep import chassis_gap_m
    from tests.footprint_sweep import truth
    grid = build_world(house)
    grid.x, grid.y, grid.theta = start[0], start[1], math.radians(start[2] - 90)
    if speed:
        for m in build_movers(house, f"approach:{speed}:{zlib.crc32(f'3436-{seed}-{speed}-{cm}'.encode())}"):
            grid.add_mover(m)
    leaves = old.shut_in(grid, start) if stands_s else None
    robot = MockRobot(grid, render=False)
    jumped, contacts, walked_into = [0.0], [0], [0]
    at, read, step, pass_time = [(grid.x, grid.y)], robot.get_odometry, robot.step, robot.pass_time

    def look():
        """A move that the wheels did not make is nav2's (`FakeNav`)."""
        d = math.dist(at[0], (grid.x, grid.y)) * CELL
        at[0] = (grid.x, grid.y)
        return d

    def touching():
        return any(chassis_gap_m(grid.x, grid.y, grid.theta, d) <= 0.0 for d in grid._discs)

    def passed(dt):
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
    robot.step, robot.pass_time, robot.get_odometry = stepped, passed, odometry
    rooms = {c: n for n, cs in sorted(grid.rooms.items(), key=lambda kv: -len(kv[1])) for c in cs}
    old.quick, old.LIMIT_S = (lambda w: w) if slow_map else _quick, limit_s
    kept = dict(mp._REGISTRY)
    if force:
        from dataclasses import replace
        for p in mp.BUILTINS:
            mp._REGISTRY[p.name] = replace(p, ends_boxed_in=True)
    try:
        runner = old.build(arm, robot, grid, cm, None if mode == "off" else line, f"3436-{seed}-{house}")
    finally:
        mp._REGISTRY.clear()
        mp._REGISTRY.update(kept)
    fired = []
    if mode == "shadow":
        real = runner._boxed_in

        def shadow(result, mark):
            said = real(result, mark)
            if said is not None and not fired:
                fired.append(said)
            return None
        runner._boxed_in = shadow
    runner.start()
    base, since, active, refused, last_refused = odometry()["distance_m"], 0.0, 0.0, 0, None
    stretches, entered = [], set()
    n, more, judged, ended, been = 0, True, None, None, []

    def close(later):
        if active >= 10.0 or refused >= 10:
            stretches.append({"at_s": round(since, 1), "s": round(active, 1), "refused": refused, "later": later,
                              "last": last_refused})

    def row(outcome, reason, sim_s):
        return {"outcome": outcome, "end_reason": reason, "steps": runner.status()["step"], "sim_s": round(sim_s, 2),
                "metres": round(odometry()["distance_m"], 3), "rooms": len(entered - {None}),
                "end": [round(grid.x, 4), round(grid.y, 4), round(grid.heading_deg, 2)]}
    while more:
        t0, held0 = grid.sim_time, runner._paused_s()
        cooling = runner._cooldown_until is not None
        if leaves is not None and grid.sim_time >= stands_s:
            leaves()
            leaves = None
        more = runner.tick()
        t1 = grid.sim_time
        n += 1
        entered.add(rooms.get((int(grid.x), int(grid.y))))
        if fired and ended is None:         # what the rule would have left behind
            ended = row("blocked", fired[0], t1)
            ended["counted_s"] = round(active + t1 - t0, 1)
        if more:
            robot.pass_time(TICK_S)
        been.append((grid.sim_time, grid.x * CELL, grid.y * CELL))
        h = runner.agent.history
        if odometry()["distance_m"] - base >= GAIN_M:
            close(True)
            base, since, active, refused, last_refused = odometry()["distance_m"], grid.sim_time, 0.0, 0, None
            continue
        if cooling:
            continue
        r = h[-1] if h else None
        if r is None or r is judged or r.action == "WAIT":
            continue
        judged = r
        active += max(0.0, grid.sim_time - t0 - (runner._paused_s() - held0))
        if not r.executed:
            refused += 1
            last_refused = f"{r.action}: {str(r.detail)[:80]}"
    close(False)
    s = runner.status()
    late = [p for p in been if p[0] >= grid.sim_time - 300]
    span = math.hypot(*(max(p[i] for p in late) - min(p[i] for p in late) for i in (1, 2)))
    return {**row(s["outcome"], s.get("end_reason"), grid.sim_time), "ticks": n, "contacts": contacts[0],
            "walked_into": walked_into[0], "last_300_s_span_m": round(span, 2), "still": stretches, "ended": ended}


# -- the stages --

def job(which, i, cm, arm="frontier", speed=None, stands_s=None, mode="off", line=None, slow_map=False, force=False):
    return dict(zip(KEY, (which, i, arm, speed, cm, stands_s, mode, slow_map, force, line)))


def stage_jobs(stage, line, blocks):
    n = 80 + 10 * blocks
    if stage == "design":
        return [job("design", i, cm, speed=v) for i in range(60) for v in SPEEDS for cm in (5, 20)]
    if stage == "design-slow-map":          # 12 missions: every fifth start, the speeds and stops in turn
        return [job("design", i, (5, 20)[k % 2], speed=SPEEDS[k % 3], slow_map=True) for k, i in enumerate(range(0, 60, 5))]
    if stage == "judge-person":
        return [job("judge", i, cm, speed=v, mode="shadow", line=line) for i in range(n) for v in SPEEDS for cm in (5, 20)]
    if stage == "judge-still":
        return [job("judge", i, cm, mode="shadow", line=line) for i in range(120) for cm in (5, 20)]
    if stage == "pocket":
        return [job("pocket", i, cm, stands_s=line + d, mode="shadow", line=line)
                for i in range(40) for d in (-120, -60, -20, 30, 120) for cm in (5, 20)]
    if stage == "on":                       # the rule really on: every mission the shadow ended, and 60 it did not
        got = [r for s in ("judge-person", "judge-still", "pocket") for r in load(s)]
        spared = sorted((r for r in got if not r["ended"] and r["set"] == "judge"), key=order)
        pick = [r for r in got if r["ended"]] + random.Random("3436-on").sample(spared, 60)
        return [{**{k: r[k] for k in KEY}, "mode": "on"} for r in pick]
    if stage == "others":
        arms = ("explore", "survey", "tiered", "tiered-explore", "vision")
        return ([job("judge", i, cm, arm=a, mode=m, line=line if m == "on" else None)
                 for a in arms for i in (0, 10, 20, 30, 31) for cm in (5, 20) for m in ("off", "on")]
                + [job("judge", i, cm, arm=a, speed=1.2, mode="shadow", line=line, force=True)
                   for a in ("tiered", "vision") for i in range(40) for cm in (5, 20)])
    if stage in ("off-here", "off-base"):   # bar 9
        return [job("judge", i, (5, 20)[k % 2], speed=v and SPEEDS[k % 3])
                for v in (None, 1) for k, i in enumerate(range(0, 80, 4))]
    raise SystemExit(f"no stage {stage}")


def order(r):
    return [str(r[k]).rjust(8) for k in KEY]


def load(stage):
    p = HERE / f"{stage}.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def _run(a):
    j, r = a
    logging.disable(logging.CRITICAL)
    t = time.time()
    got = mission(r["house"], r["start"], j["arm"], j["cm"], speed=j["speed"], seed=f"{j['set']}-{j['i']}",
                  stands_s=j["stands_s"], mode=j["mode"], line=j["line"], slow_map=j["slow_map"], force=j["force"])
    return {**j, "house": r["house"], **got, "cost_s": round(time.time() - t, 1)}


def run(stage, line=None, jobs=4, blocks=0):
    where = json.loads((HERE / "starts.json").read_text())
    done = {tuple(order(r)) for r in load(stage)}
    todo = [j for j in stage_jobs(stage, line, blocks) if tuple(order(j)) not in done]
    random.Random(1).shuffle(todo)          # the slow ones spread over the processes; no row depends on it
    print(f"{stage}: {len(todo)} to run, {len(done)} there", flush=True)
    with Pool(jobs) as pool, open(HERE / f"{stage}.jsonl", "a") as f:
        for r in pool.imap_unordered(_run, [(j, where[j["set"]][j["i"]]) for j in todo]):
            f.write(json.dumps(r) + "\n")
            f.flush()
    rows = sorted(load(stage), key=order)
    (HERE / f"{stage}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"{stage}: done, {len(rows)} rows, {sum(r['cost_s'] for r in rows) / 60:.0f} process minutes", flush=True)


if __name__ == "__main__":
    os.chdir(ROOT)
    opts = dict((a[2:].split("=") + ["1"])[:2] for a in sys.argv[1:] if a.startswith("--"))
    verb, *rest = [a for a in sys.argv[1:] if not a.startswith("--")]
    if verb == "starts":
        draw_starts()
    else:
        for one in rest:
            run(one, float(opts["line"]) if "line" in opts else None, int(opts.get("jobs", 4)), int(opts.get("blocks", 0)))
