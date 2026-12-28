# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
Bar 14: backing out over the body's own track (3.224), 5 cm stop.

    python evaluations/slowed-line-3447/retrace.py <seed> <out.jsonl> [starts a house] [workers] [v:every ...]

The lidar's rear is hidden (3.224's self box). `dev`'s controller drives one
straight forward, then each arm's controller takes over with the same track
and pose and is sent a held reverse. **"A forward of N cm" is the distance
driven, on the true pose,** never the distance asked.
"""
import math
import random
import sys

import common
from common import HOUSES, hold, verdict

DEV = common.install("dev")
FIX = common.load("fix")
from tests import footprint_sweep as fs                       # noqa: E402
from sim.maps import build_world                              # noqa: E402
from sim.mock_robot import MockRobot                          # noqa: E402

BOX = (-7.1, 3.2, -10.7, 8.5)            # 3.224's: the Rover's mast
WORKS_CM = 15.0                          # 3.224's own bar
FORWARD_M_S = 0.1
# (v, every): back-outs lost in all, of 200, and cm lost in one, at most. The other rows: 0 lost.
LIMITS = {(0.1, 250): (2, 2.0), (0.1, 300): (2, 2.0), (0.3, 250): (5, 3.5), (0.3, 300): (5, 3.5)}
ROWS = [(v, e) for v in (0.1, 0.3) for e in (50, 250, 300, 0)]


def one(job):
    out = {"key": job["key"]}
    for arm, module in (("dev", DEV), ("fix", FIX)):
        world = build_world(job["house"])
        world.x, world.y, world.theta = job["x"], job["y"], job["theta"]
        robot = MockRobot(world, render=False)
        safety = DEV.SafetyController(robot, 5.0, self_box_cm=BOX)
        hold(robot, safety, FORWARD_M_S, 0.0, 50, 0.0, job["ask"] / 100 / FORWARD_M_S)
        robot.set_wheel_velocity(0.0, 0.0)
        safety.forget_cap_bar()
        driven = math.hypot(world.x - job["x"], world.y - job["y"]) * fs.CELL_CM
        # The arm takes over: the same controller state, its own rules.
        safety.__class__ = module.SafetyController
        room, source = safety.reverse_clearance()
        x, y = world.x, world.y
        got = hold(robot, safety, -job["v"], 0.0, job["every"], job["phase"], 7.0, watchdog=True)
        out[arm] = {"driven": driven, "room": room, "source": source,
                    "back": math.hypot(world.x - x, world.y - y) * fs.CELL_CM, **got}
    if out["dev"]["driven"] != out["fix"]["driven"]:
        raise RuntimeError(f"the arms' forwards differ: {out}")
    return {**job, **out}


def jobs(seed, n, rows=ROWS):
    rng = random.Random(f"3447-retrace-{seed}")
    base = [(h, i, x, y, rng.uniform(0, 2 * math.pi), rng.uniform(20, 60), rng.uniform(1, 49))
            for h in HOUSES for i, (x, y) in enumerate(fs.starts(h, n, f"3447-retrace-{seed}"))]
    return [dict(key=f"{h}/{i}/{v}/{e}", house=h, x=x, y=y, theta=th, ask=ask, phase=ph, v=v, every=e)
            for v, e in rows for h, i, x, y, th, ask, ph in base]


def report(rows, n, only):
    common.whole(rows, 4 * n * len(only))
    full, ok = n == 50 and only == ROWS, []
    print("the counted size" if full else "a trial, the least counts are not judged")
    for v, e in ROWS:
        rs = [r for r in rows if (r["v"], r["every"]) == (v, e)]
        if not rs:
            continue
        works = {a: {r["key"] for r in rs if r[a]["back"] >= WORKS_CM} for a in ("dev", "fix")}
        far = {r["key"] for r in rs if r["dev"]["driven"] >= 40.0}
        lost = works["dev"] - works["fix"]
        lose = max(r["dev"]["back"] - r["fix"]["back"] for r in rs)
        acts = sum(r["fix"]["act"] > 0 for r in rs)
        gaps = v == 0.3 and e in (250, 300)
        print(f"v {v} every {e:3d}: n {len(rs)}, driven >= 40 cm {len(far)}, >= 34.5 "
              f"{sum(r['dev']['driven'] >= 34.5 for r in rs)}, not by the track "
              f"{sum('retrace' not in r['dev']['source'] for r in rs)} | works dev {len(works['dev'])}"
              f" (>= 40: {len(works['dev'] & far)}) fix {len(works['fix'])} | the arms differ in {sum(r['dev']['back'] != r['fix']['back'] for r in rs)} | lost {len(lost)}"
              f" (>= 40: {len(lost & far)}) gained {len(works['fix'] - works['dev'])} | most ground lost "
              f"{lose:.2f} cm | acting back-outs {acts}, ticks {sum(r['fix']['act'] for r in rs)}", flush=True)
        what = f"v {v} every {e}"
        # A row under a least count is not met, on any of its lines.
        counts = f"works on dev {len(works['dev'])} (35), after 40 cm {len(works['dev'] & far)} (25), acts {acts} (65)"
        thin = full and gaps and (len(works["dev"]) < 35 or len(works["dev"] & far) < 25 or acts < 65)

        def say(line, held, detail):
            ok.append(verdict(14, f"{what}, {line}", held and not thin,
                              f"{detail}; UNDER A LEAST COUNT: {counts}" if thin else detail))
        say("lost after a forward of 40 cm or more", not lost & far, len(lost & far))
        if (v, e) in LIMITS:
            most, cm = LIMITS[(v, e)]
            say("lost in all", len(lost) <= most, f"{len(lost)}, at most {most} of 200")
            say("ground lost in one", lose <= cm + 1e-6, f"{lose:.2f} cm, at most {cm}")
            if full and gaps:
                say("least counts", True, counts)
        elif e == 50 or v == 0.1:
            say("lost in all", not lost, len(lost))
    return all(ok)


if __name__ == "__main__":
    seed, path = int(sys.argv[1]), sys.argv[2]
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 50
    workers = int(sys.argv[4]) if len(sys.argv) > 4 else 4
    # A trial may run some rows alone; the counted run names none and gets all.
    only = [(float(v), int(e)) for v, e in (a.split(":") for a in sys.argv[5:])] or ROWS
    common.check_arms(seed)
    common.size(seed, n == 50 and only == ROWS)
    sys.exit(not report(common.sweep(path, seed, jobs(seed, n, only), one, workers), n, only))
