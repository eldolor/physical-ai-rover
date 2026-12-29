# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/ros-ramp-3450/ramp.py -- 3.450.B's harness: where a ROS verb ends
(`docs/plans/ros-alignment/3.450-ros-ramp-keeps-line.md`, Criteria).

    python evaluations/ros-ramp-3450/ramp.py run <set> <seed> <out.jsonl> [size] [fault]
    python evaluations/ros-ramp-3450/ramp.py report <seed> <rows.jsonl>...

Sets: `ideal` and `slow` (the body held to 0.5 m/s2) start near a wall, bars
1 to 3; `random` starts anywhere, bar 4; `worse` (0.25 m/s2) is reported,
not judged. Counted: seed 3450 at the full size, committed files only.

The verb takes the server's path, modeled: one real `SafetyController` serves
`check_and_execute()` and the vet of every post, `RosDriveRobot` makes the
ramp, 3.24's chain model (`tests/ros_verb_sweep.py`) delays its twists on a
virtual clock, and every 50 ms the wheel loop re-vets the standing speeds as
`robot/server.py` does. Left out: the server itself and `RosDriveRobot`'s hold
after a stop, which could only stop a late twist sooner. Ends are judged on true room, never on a reading.
Rows are appended as each verb ends; a verb already in the file is not run
again. `fault` plants one (`FAULTS`), to see the bars and the pin miss.
"""
import hashlib
import json
import logging
import math
import os
import random
import subprocess
import sys
import threading
from multiprocessing import get_context
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import httpx                                                  # noqa: E402

from robot.safety import SafetyController, SafetyViolation    # noqa: E402
from sim.maps import build_world                              # noqa: E402
from sim.mock_robot import MockRobot                          # noqa: E402
from tests import footprint_sweep as fs                       # noqa: E402
from tests import ros_verb_sweep as rv                        # noqa: E402

COUNTED_SEED = 3450
STOP_CM = 5.0
HOUSES = ("starter_house", "scaled_house", "home_first_floor", "complex_house")
SPEEDS = {17: 0.102, 20: 0.12, 50: 0.3, 100: 0.6}   # a verb's speed, %: m/s
BRAKES = {"ideal": 0.0, "slow": 0.5, "worse": 0.25, "random": 0.0}
SIZE = {"ideal": 400, "slow": 400, "worse": 100, "random": 50}   # verbs a speed; random: starts a house
LEAST, LEAST_A_SPEED, LEAST_CLEAR = 1500, 150, 200
FLOOR_CM = {"ideal": 4.5, "slow": 4.0}
FULL_CM, FULL_TOL_CM = 30.0, 0.44
FAULTS = ("", "ramp-3cm", "gain-1")
SHARED = ("robot", "sim", "bodies", "config", "tests/footprint_sweep.py", "tests/ros_verb_sweep.py",
          "evaluations/ros-ramp-3450/ramp.py")


def line_cm(v):
    """The asked line, worked out here and never asked of the controller."""
    return max(STOP_CM, 3.0 + 100.0 * (0.25 * v + v * v))


class Chain(rv.SafeChain):
    """`SafeChain` with the server's tick: re-vet with `revet`, forget at
    rest. `brake` m/s2: the chassis follows the setpoint no faster than that,
    and the vet reads the setpoint back, as on the real body."""

    def __init__(self, inner, safety, seed, on_advance, brake):
        super().__init__(inner, safety, seed, on_advance)
        self.brake, self.real = brake, 0.0

    def _tick(self):
        w = self.inner.get_wheel_state()
        left, right, radius = w["left"]["velocity_rad_s"], w["right"]["velocity_rad_s"], w["wheel_radius_m"]
        if left or right:
            new = self.safety.vet_wheel_velocity(left, right, revet=True)[:2]
            if new != (left, right):
                self.inner.set_wheel_velocity(*new)
            left, right = new
        else:
            self.safety.forget_cap_bar()
        before = (self.inner.world.x, self.inner.world.y, self.inner.world.theta)
        if not self.brake:
            if left or right:
                self.inner.advance(rv.LOOP_S)
                self.on_advance(before)
            return
        step = self.brake * rv.LOOP_S
        self.real += max(-step, min(step, (left + right) / 2 * radius - self.real))
        if self.real:
            self.inner.set_wheel_velocity(self.real / radius, self.real / radius)
            self.inner.advance(rv.LOOP_S)
            self.inner.set_wheel_velocity(left, right)
            self.on_advance(before)


class RosBody(rv.ros_drive.RosDriveRobot):
    """A stop's zeros go out on a thread of their own. On the virtual clock
    it must end first, or a run does not repeat (3.447's code review)."""

    def stop(self):
        result = super().stop()
        for t in threading.enumerate():
            if t.name == "ros-stop-zero" and t is not threading.current_thread():
                t.join(10.0)
                if t.is_alive():
                    raise RuntimeError("the stop's zeros did not end")
        return result


def _world(job):
    world = build_world(job["house"])
    world.x, world.y, world.theta = job["x"], job["y"], job["theta"]
    return world


def _travel(world, job):
    return math.hypot(world.x - job["x"], world.y - job["y"]) * fs.CELL_CM


def ros(job, brake=0.0, fault=""):
    """One verb under `drive: ros`."""
    if fault not in FAULTS:
        raise ValueError(fault)
    world, d = _world(job), 1 if job["action"] == "FORWARD" else -1
    inner = MockRobot(world, render=False)
    body = RosBody(inner, "http://bridge")
    safety = SafetyController(body, STOP_CM)
    if fault == "ramp-3cm":
        real = safety.required_clearance_cm

        def need(v, creep=False):
            asked = safety._asked_v_m_s
            return 3.0 if asked and v is not None and abs(v) < asked - 1e-6 else real(v, creep)
        safety.required_clearance_cm = need
    room, gap0 = fs.truth(world, d)[:2]
    least = [room, gap0]                                 # on the way, not only at the end

    def moved(before):
        least[:] = map(min, least, fs.truth(world, d)[:2])
    chain = Chain(inner, safety, job["chain"], moved, brake)
    body._http = httpx.Client(base_url="http://bridge", transport=httpx.MockTransport(chain.handler))
    refused, gain = None, rv.ros_drive.LINEAR_GAIN_PER_S
    if fault == "gain-1":
        rv.ros_drive.LINEAR_GAIN_PER_S = 1.0
    try:
        with rv._virtual_time(chain.clock):
            try:
                safety.check_and_execute(job["action"], speed=job["speed"], duration=job.get("duration", 0.5))
            except SafetyViolation as e:
                refused = str(e)
            chain.run_until(chain.clock.now + 2.5)       # the last twists land, the slow body comes to rest
    finally:
        rv.ros_drive.LINEAR_GAIN_PER_S = gain
    if chain.pending or chain.real:
        raise RuntimeError(f"{job['key']}: still moving")
    return {"room": fs.truth(world, d)[0], "gap0": gap0, "gap": least[1], "least": least[0], "travel": _travel(world, job),
            "refused": refused}


def direct(job):
    """The same verb under `drive: direct`, the ideal body."""
    world, d, refused = _world(job), 1 if job["action"] == "FORWARD" else -1, None
    try:
        SafetyController(MockRobot(world, render=False), STOP_CM).check_and_execute(
            job["action"], speed=job["speed"], duration=job.get("duration", 0.5))
    except SafetyViolation as e:
        refused = str(e)
    return {"room": fs.truth(world, d)[0], "travel": _travel(world, job), "refused": refused}


def one(args):
    job, kind, fault = args
    row = {**job, "set": kind, "ros": ros(job, BRAKES[kind], fault)}
    if kind in ("ideal", "random"):
        row["direct"] = direct(job)
    return row


def jobs(kind, seed, size):
    """Near a wall: every start is 0.5 to 32 cm above its asked line (18 cm
    at 0.6 m/s), `size` verbs a speed, half each way, the houses in turn."""
    rng, out = random.Random(f"3450-{seed}-{kind}"), []
    if kind == "random":
        for h in HOUSES:
            rng = random.Random(f"3450-{seed}-random-{h}")   # a larger size keeps the smaller one's starts
            for i, (x, y) in enumerate(fs.starts(h, size, f"3450-{seed}-random")):
                theta = rng.uniform(0, 2 * math.pi)
                for action in ("FORWARD", "REVERSE"):
                    for speed in SPEEDS:
                        job = dict(key=f"random/{speed}/{action}/{h}/{i}", house=h, x=x, y=y, theta=theta,
                                   action=action, speed=speed, chain=rng.randrange(1 << 30))
                        out.append({**job, "room0": fs.truth(_world(job), 1 if action == "FORWARD" else -1)[0]})
        return out
    pools = {h: iter(fs.starts(h, 60 * size, f"3450-{seed}-{kind}")) for h in HOUSES}
    for speed, v in SPEEDS.items():
        for action, d in (("FORWARD", 1), ("REVERSE", -1)):
            kept, turn = 0, 0
            while kept < size // 2:
                h = HOUSES[turn % len(HOUSES)]
                turn += 1
                want = line_cm(v) + rng.uniform(0.5, 32.0 if v < 0.5 else 18.0)
                for _try in range(12):                   # a house with no room for it gives up its turn
                    x, y = next(pools[h])
                    job = dict(key=f"{kind}/{speed}/{action}/{kept}", house=h, x=x, y=y,
                               theta=rng.uniform(0, 2 * math.pi), action=action, speed=speed)
                    room = fs.truth(_world(job), d)[0]
                    if want <= room < 74.9:
                        on = (room - want) / fs.CELL_CM * d
                        job["x"] += on * math.cos(job["theta"])
                        job["y"] += on * math.sin(job["theta"])
                        out.append({**job, "chain": rng.randrange(1 << 30), "room0": fs.truth(_world(job), d)[0]})
                        kept += 1
                        break
    return out


def full_size(kind, size):
    """The counted size. Bar 4 may add random starts, in tens."""
    return size == SIZE[kind] or kind == "random" and size > SIZE[kind] and size % 10 == 0


def _git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True, text=True).stdout


def head(kind, seed, size, fault):
    files = hashlib.sha256()
    for f in sorted(_git("ls-files", "--", *SHARED).split("\n")):
        if f.endswith((".py", ".yaml", ".json")):
            files.update(f.encode() + b"\0" + (ROOT / f).read_bytes())
    return {"head": True, "set": kind, "seed": seed, "size": size, "fault": fault, "files": files.hexdigest()[:12]}


def run(kind, seed, path, size, fault, workers):
    if seed == COUNTED_SEED and (fault or not full_size(kind, size) or _git("status", "--porcelain", "--", *SHARED)):
        raise SystemExit("seed 3450 is the counted one: full size, no fault, committed files only")
    path, first, done = Path(path), head(kind, seed, size, fault), set()
    if path.exists():
        lines = path.read_text().splitlines()
        if json.loads(lines[0]) != first:
            raise SystemExit(f"{path} is of {lines[0]}, not {first}")
        done = {json.loads(x)["key"] for x in lines[1:]}
    else:
        path.write_text(json.dumps(first) + "\n")
    todo = [(j, kind, fault) for j in jobs(kind, seed, size) if j["key"] not in done]
    with path.open("a") as out, get_context("fork").Pool(workers) as pool:
        for row in pool.imap(one, todo, chunksize=4):
            out.write(json.dumps(row) + "\n")
            out.flush()
    print(f"{path}: {len(done) + len(todo)} rows, {len(done)} from before")


def clear_verbs(sets, starts=None):
    """Bar 4's verbs: ideal body, and direct mode covers the full move.
    `starts`: only the first so many random starts a house."""
    return [r for k in ("ideal", "random") if k in sets for r in sets[k][1]
            if abs(r["direct"]["travel"] - FULL_CM) <= FULL_TOL_CM
            and (k == "ideal" or starts is None or int(r["key"].rsplit("/", 1)[1]) < starts)]


def added_too_many(sets):
    """Random starts are added only until there are enough clear verbs, never
    after enough were counted: a second look at a bar that was judged."""
    size = sets["random"][0]["size"]
    return size > SIZE["random"] and len(clear_verbs(sets, size - 10)) >= LEAST_CLEAR


def report(seed, paths):
    """The bars. True when every bar the rows can judge is met."""
    sets, ok = {}, []
    whole = seed == COUNTED_SEED
    for p in paths:
        lines = [json.loads(x) for x in Path(p).read_text().splitlines()]
        h = lines[0]
        if h["seed"] != seed or h["files"] != head(h["set"], seed, h["size"], h["fault"])["files"]:
            raise SystemExit(f"{p} is of another seed or other files: {h}")
        want = {j["key"] for j in jobs(h["set"], seed, h["size"])}
        if len(lines) - 1 != len(want) or {r["key"] for r in lines[1:]} != want or h["set"] in sets:
            raise SystemExit(f"{p} is not whole, or its set comes twice")
        sets[h["set"]] = (h, lines[1:])

    missing = [k for k in ("ideal", "slow", "random") if k not in sets]
    if seed == COUNTED_SEED and missing:
        raise SystemExit(f"the counted report needs every judged set; missing {missing}")
    if whole and added_too_many(sets):
        raise SystemExit("random starts were added after there were enough clear verbs")

    def bar(n, held, text):
        ok.append(held)
        print(f"{'' if whole else 'TRIAL '}bar {n}: {'met' if held else 'MISSED'} -- {text}")
    for kind in ("ideal", "slow", "worse"):
        if kind not in sets:
            continue
        h, rows = sets[kind]
        full = full_size(kind, h["size"])
        above = [r for r in rows if r["room0"] >= line_cm(SPEEDS[r["speed"]])]
        print(f"{kind}{' FAULT ' + h['fault'] if h['fault'] else ''}: {len(rows)} verbs, {len(above)} start at or above "
              f"their asked line{'' if full else ' (a trial size)'}")
        for speed, v in SPEEDS.items():
            rs = [r for r in above if r["speed"] == speed]
            under = [line_cm(v) - r["ros"]["room"] for r in rs if r["ros"]["room"] < line_cm(v)]
            print(f"  {v} m/s: {len(rs)}; under the asked line {len(under)}, by over 0.3 cm {sum(u > 0.3 for u in under)}, "
                  f"most {max(under, default=0):.1f}; least room {min(r['ros']['room'] for r in rs):.2f}, on the way {min(r['ros']['least'] for r in rs):.2f}; full moves "
                  f"{sum(abs(r['ros']['travel'] - FULL_CM) <= FULL_TOL_CM for r in rs)}")
        if kind in FLOOR_CM:
            low = [(r["key"], round(r["ros"]["room"], 2)) for r in above if r["ros"]["room"] < FLOOR_CM[kind]]
            enough = not full or (len(above) >= LEAST and all(
                sum(r["speed"] == s for r in above) >= LEAST_A_SPEED for s in SPEEDS))
            bar(1 if kind == "ideal" else 3, not low and enough,
                f"{len(low)} of {len(above)} end under {FLOOR_CM[kind]} cm {low[:5]}{'' if enough else '; TOO FEW VERBS'}")
            hit = [r["key"] for r in rows if r["ros"]["gap"] <= 0 < r["ros"]["gap0"]]
            bar(2, not hit, f"{kind}: {len(hit)} new contacts {hit[:5]}, least gap {min(r['ros']['gap'] for r in rows):.2f} cm")
    if "random" in sets:
        clear = clear_verbs(sets)
        same = sum(abs(r["ros"]["travel"] - FULL_CM) <= FULL_TOL_CM for r in clear)
        bar(4, len(clear) >= LEAST_CLEAR and same >= 0.95 * len(clear),
            f"{same} of {len(clear)} clear verbs cover 30 cm = {same / max(1, len(clear)):.1%}, at least 95% of at least {LEAST_CLEAR}")
    return all(ok)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)                    # refusals are data here
    if sys.argv[1] == "run":
        kind_, seed_, out_ = sys.argv[2], int(sys.argv[3]), sys.argv[4]
        run(kind_, seed_, out_, int(sys.argv[5]) if len(sys.argv) > 5 else SIZE[kind_],
            sys.argv[6] if len(sys.argv) > 6 else "", int(os.environ.get("WORKERS", "4")))
    else:
        sys.exit(not report(int(sys.argv[2]), sys.argv[3:]))
