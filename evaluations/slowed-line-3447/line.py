# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
Bars 2, 3, 5 and 6: held `/wheels` commands, straight and on an arc, judged
on the true room (`tests/footprint_sweep.py`'s `truth()`).

    python evaluations/slowed-line-3447/line.py <seed> <out.jsonl> [scale] [workers]

`scale` 1 is the counted size; a trial names a smaller one (0.1). Both arms
run each start with the same clock phase. A straight start is put 2 to 12 cm
short of its line on its own track, so that the line is met.
"""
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
HEADINGS = 6
FULL = {"starts": 15, "control": 5, "arcs": 30}   # a house: 360, 120 and 120 runs a row
# (stop, v): starts a house. 0.1 and 0.3 m/s at 20 cm are the control.
STRAIGHT = {(5.0, 0.1): "starts", (5.0, 0.3): "starts", (5.0, 0.6): "starts",
            (20.0, 0.6): "starts", (20.0, 0.1): "control", (20.0, 0.3): "control"}
LEAST = {("line", 5.0, 0.1, 1): 70, ("line", 5.0, 0.1, -1): 40, ("line", 5.0, 0.3, 1): 65,
         ("line", 5.0, 0.3, -1): 100, ("line", 5.0, 0.6, 1): 30, ("line", 5.0, 0.6, -1): 70,
         ("line", 20.0, 0.6, 1): 30, ("line", 20.0, 0.6, -1): 70,
         ("arc", 5.0, 0.1, 1): 15, ("arc", 5.0, 0.1, -1): 20, ("arc", 5.0, 0.3, 1): 30,
         ("arc", 5.0, 0.3, -1): 35}


def one(job):
    out = {}
    for arm, module in ARMS.items():
        world = build_world(job["house"])
        world.x, world.y, world.theta = job["x"], job["y"], job["theta"]
        d, v, stop = job["d"], job["v"], job["stop"]
        room, _, _ = fs.truth(world, d)
        if job["kind"] == "line" and room > line_cm(stop, v) + 3:
            on = max(0.0, room - line_cm(stop, v) - job["short"]) / fs.CELL_CM * d
            world.x += on * math.cos(world.theta)
            world.y += on * math.sin(world.theta)
        x, y = world.x, world.y
        robot = MockRobot(world, render=False)
        safety = module.SafetyController(robot, stop)
        need, seen = safety.required_clearance_cm(v), watch(safety)
        room0, gap0, _ = fs.truth(world, d)
        got = {"past": 0, "gap": gap0}

        def tick(let):
            """After the re-vet (`let` m/s), and after the body moved (None)."""
            if let is None:
                got["gap"] = min(got["gap"], fs.truth(world, d)[1])
            elif abs(let) > 1e-9 and seen["cm"] is not None and seen["cm"] <= need:
                got["past"] += 1
        got |= hold(robot, safety, d * v, job["omega"], job["every"], job["phase"],
                    8.0 if job["kind"] == "line" else 5.0, on_tick=tick)
        out[arm] = {**got, "room0": room0, "gap0": gap0, "room": fs.truth(world, d)[0],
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


def report(rows, scale):
    if scale == 1:
        common.whole(rows, 30 * 360 + 10 * 360 + 20 * 120 + 16 * 120)
    by = {}
    for r in rows:
        by.setdefault((r["kind"], r["stop"], r["v"], r["d"], r["every"]), []).append(r)
    total = {"nearer": 0, "farther": 0, "past": 0, "gap": 0, "contact": 0, "refused": 0, "short": 0,
             "control": 0, "room": 0}
    for (kind, stop, v, d, e), rs in sorted(by.items(), key=lambda b: (b[0][0], b[0][1:])):
        act = sum(r["fix"]["act"] > 0 for r in rs)
        n = {"past": sum(r["fix"]["past"] for r in rs),
             "contact": sum(r["fix"]["gap"] < 1.0 - 1e-6 and r["fix"]["gap"] < r["fix"]["gap0"] - 1e-6 for r in rs)}
        dev = f"dev: past {sum(r['dev']['past'] > 0 for r in rs)} runs"
        if kind == "line":
            ref = {r["key"].split("/", 5)[5]: r["dev"] for r in by[(kind, stop, v, d, 50)]}
            more = {a: [r[a]["travel"] - ref[r["key"].split("/", 5)[5]]["travel"] for r in rs] for a in ARMS}
            n["nearer"] = sum(x > SAME_CM for x in more["fix"])
            n["farther"] = sum(x < -SAME_CM for x in more["fix"])
            n["gap"] = sum(r["fix"]["gap"] < r["dev"]["gap"] - 1e-6 for r in rs)
            n["refused"] = sum((r["fix"]["first"][0] == 0) != (r["dev"]["first"][0] == 0) for r in rs)
            # The body goes straight, so its travel IS the room it used: checked.
            n["room"] = sum(abs((r[a]["room0"] - r[a]["room"]) - r[a]["travel"]) > 1e-3
                            for r in rs for a in ARMS if r[a]["room0"] < 74.9)
            dev += f", nearer {sum(x > SAME_CM for x in more['dev'])}, by up to {max(more['dev']):.2f} cm"
            if (stop, v) in ((20.0, 0.1), (20.0, 0.3)):
                n["control"] = sum(r["dev"]["travel"] != r["fix"]["travel"] for r in rs)
        least = LEAST.get((kind, stop, v, d))
        thin = scale == 1 and least is not None and act < least
        n["short"] = thin
        for k, x in n.items():
            total[k] += x
        print(f"{kind} stop {stop:g} v {v} {'ahead ' if d > 0 else 'astern'} every {e:3d}: n {len(rs)} | fix: "
              + ", ".join(f"{k} {x}" for k, x in n.items() if k != "short")
              + f" | acting runs {act}, ticks {sum(r['fix']['act'] for r in rs)}"
              + (f", least {least}{' UNDER' if thin else ''}" if least else "") + f" | {dev}", flush=True)
    if not rows:
        common.whole(rows, 1)
    if total["room"]:
        raise SystemExit(f"{total['room']} straight runs whose travel is not the room they used")
    full = scale == 1
    print("the counted size" if full else f"scale {scale}: a trial, least counts not judged")
    ok = [verdict(2, "runs that end nearer than dev's every 50 ms", total["nearer"] == 0, total["nearer"]),
          verdict(2, "ticks driven at or under the asked line", total["past"] == 0, total["past"]),
          verdict(2, "control runs that differ", total["control"] == 0, total["control"]),
          verdict(2, "rows under their least count", not total["short"], total["short"] if full else "not judged"),
          verdict(3, "straight runs whose least gap is under dev's", total["gap"] == 0, total["gap"]),
          verdict(3, "new contacts, straight and arc", total["contact"] == 0, total["contact"]),
          verdict(5, "starts refused on one arm only", total["refused"] == 0, total["refused"]),
          verdict(6, "runs that end farther than dev's every 50 ms", total["farther"] == 0, total["farther"])]
    return all(ok)


if __name__ == "__main__":
    seed, path = int(sys.argv[1]), sys.argv[2]
    scale = float(sys.argv[3]) if len(sys.argv) > 3 else 1
    common.check_arms(seed)
    report(common.sweep(path, seed, jobs(seed, scale), one, int(sys.argv[4]) if len(sys.argv) > 4 else 4), scale)
