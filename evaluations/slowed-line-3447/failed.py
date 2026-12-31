# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.447.C's bars C4, C5 and C6: a new `/wheels` command whose vet raises while
an older one stands, judged on the true room.

    python evaluations/slowed-line-3447/failed.py <seed> <out.jsonl> [scale] [workers]

`dev` is `robot/safety.py` at 3.447.C's base, `fix` the same file at
`$PICAR_3447_FIX`. Seeds 11 to 17 are trials. Any other is the counted one:
over 3448, at scale 1, on committed files, the fix named by its commit.

* `pair` (C4): the same commands to both arms, none failing. New commands and
  the loop's re-vets mixed; every answer and the remembered line compared.
* `fail` (C5, C6): one held command, sent once, each arm with and without a
  new command that fails: one exception out of the clearance read or the
  pivot search, in the first tick after something slowed the standing one
  (a faster one: in the first tick). The clock is exact, 50 ms, and has no
  watchdog.
"""
import hashlib
import math
import random
import sys

import common

common.DEV_SHA = "3edd3d703"             # 3.447.C's base (its safety.py is `dd40da741`'s, B's fix)
from common import HOUSES, LOOP_MS, line_cm, verdict          # noqa: E402

from line import ARMS, SAME_CM, true_room                     # noqa: E402  (it installs the arms first)
from tests import footprint_sweep as fs                       # noqa: E402
from sim.maps import build_world                              # noqa: E402
from sim.mock_robot import MockRobot                          # noqa: E402

# `common.digest()` names this script and what the arms load; `true_room()` and the arms come from line.py.
_files = common.digest
common.digest = lambda: f"{_files()}-{hashlib.sha256((common.HERE / 'line.py').read_bytes()).hexdigest()[:8]}"
TRIALS = range(11, 18)
STARTS, VETS, STOP = 15, 100, 5.0        # a house; C4's vets a start
# name: standing m/s, new m/s, new rad/s, cap
ROWS = {"0.3-0.1": (0.3, 0.1, 0.0, None), "0.3-0.05": (0.3, 0.05, 0.0, None),
        "0.6-0.3": (0.6, 0.3, 0.0, None), "0.3-turn": (0.3, 0.0, 0.5, None),
        "0.3-0.1-cap": (0.3, 0.1, 0.0, 0.1), "0.1-0.3": (0.1, 0.3, 0.0, None)}
FASTER = "0.1-0.3"                       # C6 only: it stops the slow one early
LEAST = 30                               # of 120 take the failed post
AFTER_M_S = 0.05                         # C6: the command after it


class Planted(Exception):
    pass


def boom(*a, **k):
    raise Planted


def speeds(ws, v, omega=0.0):
    half = omega * ws["track_width_m"] / 2.0
    return (v - half) / ws["wheel_radius_m"], (v + half) / ws["wheel_radius_m"]


def play(module, job, failing) -> dict:
    stand, new, omega, cap = ROWS[job["row"]]
    d, world = job["d"], build_world(job["house"])
    world.x, world.y, world.theta = job["x"], job["y"], job["theta"]
    room = true_room(job["house"], world, d)
    if room > line_cm(STOP, stand) + 3:
        on = max(0.0, room - line_cm(STOP, stand) - job["short"]) / fs.CELL_CM * d
        world.x += on * math.cos(world.theta)
        world.y += on * math.sin(world.theta)
    robot = MockRobot(world, render=False)
    safety = module.SafetyController(robot, STOP)
    safety.speed_cap = lambda: cap
    ws = robot.get_wheel_state()
    radius = ws["wheel_radius_m"]
    out = {"gap0": fs.truth(world, d)[1], "failed": False, "slowed": False, "stopped": False}
    out["gap"] = out["gap0"]
    robot.set_wheel_velocity(*safety.vet_wheel_velocity(*speeds(ws, d * stand))[:2])
    for _ in range(int(20000 / LOOP_MS)):
        ws = robot.get_wheel_state()
        a, b = ws["left"]["velocity_rad_s"], ws["right"]["velocity_rad_s"]
        if a == 0 and b == 0:
            safety.forget_cap_bar()              # the wheel loop, at rest
            out["stopped"] = True
            break
        out["slowed"] |= abs(a + b) / 2 * radius < stand - 1e-6
        if failing and not out["failed"] and (out["slowed"] or job["row"] == FASTER):
            reads = safety.forward_clearance, safety.reverse_clearance, safety.pivot_scale
            safety.forward_clearance = safety.reverse_clearance = safety.pivot_scale = boom
            try:
                safety.vet_wheel_velocity(*speeds(ws, d * new, omega))
            except Planted:
                out["failed"] = True             # `/wheels` answers 500, and writes nothing
            safety.forward_clearance, safety.reverse_clearance, safety.pivot_scale = reads
        left, right, _ = safety.vet_wheel_velocity(a, b, revet=True)
        robot.set_wheel_velocity(left, right)
        robot.advance(LOOP_MS / 1000.0)
        out["gap"] = min(out["gap"], fs.truth(world, d)[1])
    out["room"] = true_room(job["house"], world, d)
    after = safety.vet_wheel_velocity(*speeds(ws, d * AFTER_M_S))
    out["after"] = bool(after[0] or after[1])
    return out


def pair(job) -> dict:
    """C4: the arms side by side, each with its own world."""
    rng, same = random.Random(job["key"]), 0
    sides = []
    for module in ARMS.values():
        world = build_world(job["house"])
        world.x, world.y, world.theta = job["x"], job["y"], job["theta"]
        robot = MockRobot(world, render=False)
        safety = module.SafetyController(robot, STOP)
        sides.append((robot, safety))
    kinds = {"new": 0, "revet": 0}
    first = None
    while sum(kinds.values()) < VETS:
        cap = 0.1 if job["capped"] and rng.random() < 0.7 else None
        turn = rng.uniform(-1.0, 1.0) if rng.random() < 0.4 else 0.0
        v = 0.0 if rng.random() < 0.1 else rng.choice((1, -1)) * rng.uniform(0.02, 0.6)
        fresh, got = rng.random() < 0.4, []
        ws = sides[0][0].get_wheel_state()
        still = not (ws["left"]["velocity_rad_s"] or ws["right"]["velocity_rad_s"])
        fresh |= still
        for robot, safety in sides:
            ws = robot.get_wheel_state()
            if still:
                safety.forget_cap_bar()
            safety.speed_cap = lambda cap=cap: cap
            ask = speeds(ws, v, turn) if fresh else (ws["left"]["velocity_rad_s"], ws["right"]["velocity_rad_s"])
            answer = safety.vet_wheel_velocity(*ask, revet=not fresh)
            robot.set_wheel_velocity(*answer[:2])
            robot.advance(LOOP_MS / 1000.0)
            got.append((*answer, safety._cap_bar_v))
        kinds["new" if fresh else "revet"] += 1
        same += got[0] == got[1]
        if got[0] != got[1] and first is None:
            first = [sum(kinds.values()), *map(list, got)]
    return {"same": same, **kinds, "first": first}


def one(job):
    if job["kind"] == "pair":
        return {**job, **pair(job)}
    return {**job, **{f"{arm}{'+' if f else ''}": play(module, job, f)
                      for arm, module in ARMS.items() for f in (False, True)}}


def jobs(seed, scale):
    n = max(1, round(STARTS * scale))
    rng = random.Random(f"3447C-{seed}")
    base = [(h, i, x, y, rng.uniform(0, 2 * math.pi), rng.uniform(2, 12))
            for h in HOUSES for i, (x, y) in enumerate(fs.starts(h, n, f"3447C-{seed}"))]
    out = [dict(key=f"pair/{seed}/{h}/{i}", kind="pair", house=h, x=x, y=y, theta=th, capped=bool(i % 2))
           for h, i, x, y, th, _ in base]
    return out + [dict(key=f"fail/{row}/{d}/{h}/{i}", kind="fail", row=row, d=d, house=h, x=x, y=y, theta=th, short=sh)
                  for row in ROWS for d in (1, -1) for h, i, x, y, th, sh in base]


def report(rows, scale) -> bool:
    full = scale == 1
    pairs = [r for r in rows if r["kind"] == "pair"]
    ok = []
    if full:
        common.whole(pairs, 4 * STARTS)
        common.whole(rows, 4 * STARTS + len(ROWS) * 2 * 4 * STARTS)
    vets = VETS * len(pairs)
    ok.append(verdict("C4", "nothing moves when nothing fails", sum(r["same"] for r in pairs) == vets,
                      f"{sum(r['same'] for r in pairs)} of {vets} identical ({sum(r['new'] for r in pairs)} new commands, "
                      f"{sum(r['revet'] for r in pairs)} re-vets); first difference {next((r['first'] for r in pairs if r['first']), None)}"))
    for row in ROWS:
        rs = [r for r in rows if r["kind"] == "fail" and r["row"] == row]
        took = [r for r in rs if r["dev+"]["failed"] and r["fix+"]["failed"]]
        moved = {arm: [r[f"{arm}+"]["room"] - r[arm]["room"] for r in took] for arm in ARMS}
        way = -1 if row != FASTER else 1                        # dev's fault: nearer, or farther
        red = sum(way * m > SAME_CM for m in moved["dev"])
        thin = len(took) < LEAST or red * 2 < len(took)
        nearer, farther = sum(m < -SAME_CM for m in moved["fix"]), sum(m > SAME_CM for m in moved["fix"])
        contacts = sum(r["fix+"]["gap"] < 1.0 - 1e-6 and r["fix+"]["gap"] < r["fix+"]["gap0"] - 1e-6 for r in rs)
        unstopped = sum(not r[a]["stopped"] for r in rs for a in ("dev", "dev+", "fix", "fix+"))
        after = sum(r["fix"]["after"] and not r["fix+"]["after"] for r in took)
        odd = sum((r["dev+"]["failed"] != r["fix+"]["failed"]) or (r["dev"] != r["fix"]) for r in rs)
        what = (f"{len(took)} of {len(rs)} took the failure, least {LEAST}; dev off by over {SAME_CM} cm in {red}, worst "
                f"{max((way * m for m in moved['dev']), default=0):.1f} cm")
        good = not (thin and full) and not unstopped and not odd
        if row != FASTER:
            ok.append(verdict("C5", row, good and not nearer and not contacts,
                              f"fix nearer {nearer}, new contacts {contacts}; {what}"
                              + (" THIN" if thin else "") + (f"; {unstopped} never stopped" if unstopped else "")
                              + (f"; {odd} odd" if odd else "")))
        ok.append(verdict("C6", row, good and not farther and not after,
                          f"fix farther {farther}, a slow command refused after {after}"
                          + (f"; {what}{' THIN' if thin else ''}" if row == FASTER else "")))
    return all(ok)


if __name__ == "__main__":
    seed, path = int(sys.argv[1]), sys.argv[2]
    scale = float(sys.argv[3]) if len(sys.argv) > 3 else 1
    if seed not in TRIALS:
        if seed <= 3448:
            raise SystemExit(f"seed {seed} is spent")
        if scale != 1 or common.sha("fix") == "worktree":
            raise SystemExit(f"seed {seed} is a counted one: full size, and the fix's commit in PICAR_3447_FIX")
        common.COUNTED_SEED = seed
    common.size(seed, scale == 1)
    common.check_arms(seed)
    got = common.sweep(path, seed, jobs(seed, scale), one, int(sys.argv[4]) if len(sys.argv) > 4 else 4)
    sys.exit(0 if report(got, scale) else 1)
