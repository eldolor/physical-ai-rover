# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
Bars 2, 3, 5 and 6: held `/wheels` commands, straight and on an arc, judged
on the true room (`tests/footprint_sweep.py`'s `truth()`).

    python evaluations/slowed-line-3447/line.py <seed> <out.jsonl> [scale] [workers]

`scale` 1 is the counted size; a trial names a smaller one (0.1). Both arms
run each start with the same clock phase. A straight start is put 2 to 12 cm
short of its line on its own track, so that the line is met. `truth()` caps
the room ahead at 75 cm; `true_room()` here does not (amendment 5).
"""
import functools
import math
import random
import sys

import common
from common import HOUSES, hold, line_cm, verdict, watch

ARMS = {"dev": common.install("dev"), "fix": common.load("fix")}
from tests import footprint_sweep as fs                       # noqa: E402
from sim.maps import build_world                              # noqa: E402
from sim.mock_robot import MockRobot                          # noqa: E402

EVERY = (0, 20, 50, 250, 300)            # ms between posts; 0: sent once
ARC_EVERY = (0, 50, 250, 300)
SAME_CM = 0.05                           # bars 2 and 6
EXCUSED = 0.01                           # of a row, at most (amendment 5)
REACH = math.hypot(fs.HALF_LENGTH, fs.HALF_WIDTH) + math.sqrt(0.5)     # cells
HEADINGS = 6
FULL = {"starts": 15, "control": 5, "arcs": 60}   # a house: 360, 120 and 240 runs a row
# (stop, v): starts a house. 0.1 and 0.3 m/s at 20 cm are the control.
STRAIGHT = {(5.0, 0.1): "starts", (5.0, 0.3): "starts", (5.0, 0.6): "starts",
            (20.0, 0.6): "starts", (20.0, 0.1): "control", (20.0, 0.3): "control"}
LEAST = {("line", 5.0, 0.1, 1): 70, ("line", 5.0, 0.1, -1): 40, ("line", 5.0, 0.3, 1): 65,
         ("line", 5.0, 0.3, -1): 100, ("line", 5.0, 0.6, 1): 30, ("line", 5.0, 0.6, -1): 70,
         ("line", 20.0, 0.6, 1): 30, ("line", 20.0, 0.6, -1): 70,
         ("arc", 5.0, 0.1, 1): 15, ("arc", 5.0, 0.1, -1): 20, ("arc", 5.0, 0.3, 1): 30,
         ("arc", 5.0, 0.3, -1): 35}


@functools.lru_cache(maxsize=None)
def _cells(house):
    """Every wall and solid cell of the house, the border round it included."""
    world = build_world(house)
    size = max(len(world.layout), max(map(len, world.layout)))
    return fs.occupied_near(world, size / 2, size / 2, size)


def true_room(house, world, d) -> float:
    """`fs.truth()`'s room (cm) without its 75 cm cap, by its own geometry."""
    at, way = fs.chassis(world.x, world.y, world.theta), (d * math.cos(world.theta), d * math.sin(world.theta))
    room = math.inf
    for B in _cells(house):
        x, y = B[0][0] + 0.5 - world.x, B[0][1] + 0.5 - world.y
        ahead = x * way[0] + y * way[1]
        if -REACH < ahead < room + REACH and abs(x * way[1] - y * way[0]) < REACH:
            room = min(room, fs.travel_to_contact(at, B, way))
    room *= fs.CELL_CM
    capped = fs.truth(world, d)[0]
    if not math.isfinite(room) or abs(min(room, 75.0) - capped) > 1e-6:
        raise RuntimeError(f"{house} {world.x, world.y, world.theta}: room {room}, truth() {capped}")
    return room


def one(job):
    out = {}
    for arm, module in ARMS.items():
        world = build_world(job["house"])
        world.x, world.y, world.theta = job["x"], job["y"], job["theta"]
        d, v, stop = job["d"], job["v"], job["stop"]
        room = true_room(job["house"], world, d)
        if job["kind"] == "line" and room > line_cm(stop, v) + 3:
            on = max(0.0, room - line_cm(stop, v) - job["short"]) / fs.CELL_CM * d
            world.x += on * math.cos(world.theta)
            world.y += on * math.sin(world.theta)
        x, y = world.x, world.y
        robot = MockRobot(world, render=False)
        safety = module.SafetyController(robot, stop)
        need, seen = safety.required_clearance_cm(v), watch(safety)
        room0, gap0 = true_room(job["house"], world, d), fs.truth(world, d)[1]
        got = {"past": 0, "gap": gap0}

        def tick(let):
            """After the re-vet (`let` m/s), and after the body moved (None)."""
            if let is None:
                got["gap"] = min(got["gap"], fs.truth(world, d)[1])
            elif abs(let) > 1e-9 and seen["cm"] is not None and seen["cm"] <= need:
                got["past"] += 1
        got |= hold(robot, safety, d * v, job["omega"], job["every"], job["phase"],
                    8.0 if job["kind"] == "line" else 5.0, on_tick=tick)
        out[arm] = {**got, "room0": room0, "gap0": gap0, "room": true_room(job["house"], world, d),
                    "travel": math.hypot(world.x - x, world.y - y) * fs.CELL_CM}
    return {**job, **out}


def jobs(seed, scale):
    n = {k: max(1, round(v * scale)) for k, v in FULL.items()}
    out = []
    rng = random.Random(f"3447-line-{seed}")
    base = [(h, i, k, x, y, rng.uniform(0, 2 * math.pi), rng.uniform(1, 49), rng.uniform(2, 12))
            for h in HOUSES for i, (x, y) in enumerate(fs.starts(h, n["starts"], f"3447-line-{seed}"))
            for k in range(HEADINGS)]
    for (stop, v), size in STRAIGHT.items():
        for d in (1, -1):
            for e in EVERY:
                out += [dict(key=f"line/{stop:g}/{v}/{d}/{e}/{h}/{i}/{k}", kind="line", stop=stop, v=v,
                             d=d, every=e, omega=0.0, house=h, x=x, y=y, theta=th, phase=ph, short=sh)
                        for h, i, k, x, y, th, ph, sh in base if i < n[size]]
    rng = random.Random(f"3447-arc-{seed}")
    base = [(h, i, x, y, rng.uniform(0, 2 * math.pi), rng.uniform(1, 49),
             (1 if i % 2 else -1) * rng.uniform(0.2, 0.8))
            for h in HOUSES for i, (x, y) in enumerate(fs.starts(h, n["arcs"], f"3447-arc-{seed}"))]
    for v in (0.1, 0.3):
        for d in (1, -1):
            for e in ARC_EVERY:
                out += [dict(key=f"arc/5/{v}/{d}/{e}/{h}/{i}", kind="arc", stop=5.0, v=v, d=d, every=e,
                             omega=om, house=h, x=x, y=y, theta=th, phase=ph)
                        for h, i, x, y, th, ph, om in base]
    return out


def excused(r) -> bool:
    """Amendment 5: the resend rate alone moved this end. `dev` at the same
    rate ended in the same place, and neither arm drove at its line."""
    return (abs(r["dev"]["room"] - r["fix"]["room"]) <= SAME_CM
            and r["dev"]["past"] == 0 and r["fix"]["past"] == 0)


def report(rows, scale):
    common.whole(rows, 30 * 360 + 10 * 360 + 20 * 120 + 16 * 240 if scale == 1 else len(rows))
    by = {}
    for r in rows:
        by.setdefault((r["kind"], r["stop"], r["v"], r["d"], r["every"]), []).append(r)
    full, thin, over = scale == 1, {"line": [], "arc": []}, []
    total = dict.fromkeys(("nearer", "farther", "excused", "past", "gap", "contact", "refused", "control", "room"), 0)
    for (kind, stop, v, d, e), rs in sorted(by.items(), key=lambda b: (b[0][0], b[0][1:])):
        act = sum(r["fix"]["act"] > 0 for r in rs)
        n = {"past": sum(r["fix"]["past"] for r in rs),
             "contact": sum(r["fix"]["gap"] < 1.0 - 1e-6 and r["fix"]["gap"] < r["fix"]["gap0"] - 1e-6 for r in rs),
             "refused": sum((r["fix"]["first"][0] == 0) != (r["dev"]["first"][0] == 0) for r in rs)}
        dev = f"dev: past {sum(r['dev']['past'] > 0 for r in rs)} runs"
        if kind == "line":
            start = lambda r: r["key"].split("/", 5)[5]                       # noqa: E731
            ref = {start(r): r["dev"] for r in by[(kind, stop, v, d, 50)]}
            # True room at the end, less than the reference's: nearer.
            more = {a: [ref[start(r)]["room"] - r[a]["room"] for r in rs] for a in ARMS}
            moved = [(r, x) for r, x in zip(rs, more["fix"]) if abs(x) > SAME_CM]
            let_off = [(r, x) for r, x in moved if excused(r)]
            for r, x in let_off:
                print(f"  excused {r['key']}: ends {x:+.2f} cm nearer than the reference; room at the end: reference "
                      f"{ref[start(r)]['room']:.2f}, dev at this rate {r['dev']['room']:.2f}, fix {r['fix']['room']:.2f}; "
                      f"ticks at or under the line: dev {r['dev']['past']}, fix {r['fix']['past']}")
            n["nearer"] = sum(x > 0 and not excused(r) for r, x in moved)
            n["farther"] = sum(x < 0 and not excused(r) for r, x in moved)
            n["excused"] = len(let_off)
            if len(let_off) > EXCUSED * len(rs):
                over.append(f"{stop:g}/{v}/{d}/{e}: {len(let_off)} of {len(rs)}")
            n["gap"] = sum(r["fix"]["gap"] < r["dev"]["gap"] - 1e-6 for r in rs)
            # The body goes straight, so its travel IS the room it used: checked.
            n["room"] = sum(abs((r[a]["room0"] - r[a]["room"]) - r[a]["travel"]) > 1e-3 for r in rs for a in ARMS)
            dev += f", nearer {sum(x > SAME_CM for x in more['dev'])}, by up to {max(more['dev']):.2f} cm"
            if (stop, v) in ((20.0, 0.1), (20.0, 0.3)):
                n["control"] = sum(r["dev"]["travel"] != r["fix"]["travel"] for r in rs)
        least = LEAST.get((kind, stop, v, d))
        short = full and least is not None and act < least
        if short:
            thin[kind].append(f"{kind} {stop:g}/{v}/{d}/{e}: {act} of {least}")
        for k, x in n.items():
            total[k] += x
        print(f"{kind} stop {stop:g} v {v} {'ahead ' if d > 0 else 'astern'} every {e:3d}: n {len(rs)} | fix: "
              + ", ".join(f"{k} {x}" for k, x in n.items())
              + f" | acting runs {act}, ticks {sum(r['fix']['act'] for r in rs)}"
              + (f", least {least}{' UNDER' if short else ''}" if least else "") + f" | {dev}", flush=True)
    if total["room"]:
        raise SystemExit(f"{total['room']} straight runs whose travel is not the room they used")
    print("the counted size" if full else f"scale {scale}: a trial, least counts not judged")
    ok = []

    def say(bar, what, held, detail, kinds=("line",)):
        """A line judged on a row under its least count is not met."""
        under = [x for k in kinds for x in thin[k]]
        ok.append(verdict(bar, what, held and not under,
                          f"{detail}; UNDER ITS LEAST COUNT: {under}" if under else detail))
    both = ("line", "arc")
    many = f"{total['excused']} excused" + (f"; OVER 1% OF A ROW: {over}" if over else "")
    say(2, "runs that end nearer than dev's every 50 ms", not total["nearer"] and not over, f"{total['nearer']}, {many}")
    say(2, "ticks driven at or under the asked line, straight and arc", not total["past"], total["past"], both)
    say(2, "control runs that differ", not total["control"], total["control"])
    say(3, "straight runs whose least gap is under dev's", not total["gap"], total["gap"])
    say(3, "new contacts, straight and arc", not total["contact"], total["contact"], both)
    say(5, "starts refused on one arm only, straight and arc", not total["refused"], total["refused"], both)
    say(6, "runs that end farther than dev's every 50 ms", not total["farther"] and not over, f"{total['farther']}, {many}")
    return all(ok)


if __name__ == "__main__":
    seed, path = int(sys.argv[1]), sys.argv[2]
    scale = float(sys.argv[3]) if len(sys.argv) > 3 else 1
    common.check_arms(seed)
    common.size(seed, scale == 1)
    workers = int(sys.argv[4]) if len(sys.argv) > 4 else 4
    sys.exit(not report(common.sweep(path, seed, jobs(seed, scale), one, workers), scale))
