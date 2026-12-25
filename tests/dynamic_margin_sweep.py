# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.430: the margin that follows the room, judged on ground truth.

`tests/footprint_sweep.py`'s chassis, houses and truth, which share no code with
the vet. Arms on the same starts: F20 (flat 20), F5 (flat 5), DYN (20, the setting
on). The loop is the wheel loop's two calls; `revet` hands the vet its own last
setpoint back, as the robot server does, instead of a caller that sends again.

    python -m tests.dynamic_margin_sweep <group> <seed> <starts> <out.json>   (groups: jobs())
"""

import collections
import json
import logging
import math
import multiprocessing as mp
import random
import sys

from robot.safety import SafetyController, SafetyViolation
from sim.maps import build_world
from sim.mock_robot import MockRobot, TRACK_WIDTH_M, WHEEL_RADIUS_M
from tests import footprint_sweep as fs

ARMS = {"F20": (20.0, False), "F5": (5.0, False), "DYN": (20.0, True)}
HOUSES = ("starter_house", "scaled_house", "home_first_floor", "complex_house")
SPEEDS = (0.1, 0.2, 0.3, 0.6)          # criterion 5, and nav2's 0.20 (condition 3)
REST_S = 30.0
STOP_TICKS = 24                        # at rest this long (1.2 s): over the earning


def controller(robot, arm):
    line, on = ARMS[arm]
    s = SafetyController(robot, line, dynamic_margin=on)
    clock = [0.0]
    if on:
        s.tight.clock = lambda: clock[0]

        def wait(dt):                      # simulated time: movers walk on
            clock[0] += dt
            robot.world.advance_time(dt)
        s.settle_sleep = wait
    return s, clock


def laid(house, lay=None):
    """The house, with `lay` = (low cells, tall cells) put on its floor."""
    world = build_world(house)
    if lay:
        low, tall = lay
        world.objects = {**world.objects, **{tuple(c): "sock" for c in low},
                         **{tuple(c): "post" for c in tall}}
        world.object_heights = {**(world.object_heights or {}), "sock": 0.05}
    return world


def open_truth(world):
    """Bar 7's open room, off the layout alone: at most one obstacle (touching
    cells are one) within 1 m, and nothing narrower than 60 cm to pass."""
    cells = {(int(B[0][0]), int(B[0][1])) for B in fs.occupied_near(world, world.x, world.y, 4.5)
             if fs._point_square(world.x, world.y, B) * fs.CELL_CM <= 100.0}
    left = set(cells)
    groups = 0
    while left:
        groups += 1
        todo = [left.pop()]
        while todo:
            cx, cy = todo.pop()
            for n in [(cx + i, cy + j) for i in (-1, 0, 1) for j in (-1, 0, 1)]:
                if n in left:
                    left.discard(n)
                    todo.append(n)
    if groups > 1:
        return False
    c, s = math.cos(world.theta), math.sin(world.theta)
    sides = {1: 99.0, -1: 99.0}
    for cx, cy in cells:
        for px, py in ((cx, cy), (cx + 1, cy), (cx, cy + 1), (cx + 1, cy + 1)):
            dx, dy = (px - world.x) * fs.CELL_CM, (py - world.y) * fs.CELL_CM
            if abs(dx * c + dy * s) <= 55.0:
                y = -dx * s + dy * c
                sides[1 if y > 0 else -1] = min(sides[1 if y > 0 else -1], abs(y))
    return sides[1] + sides[-1] >= 60.0


def run(arm, house, x, y, heading, direction=+1, speed=0.1, lidar=False, omega=0.0,
        revet=False, run_s=REST_S, lay=None, tag=""):
    world = laid(house, lay)
    world.x, world.y, world.theta = x, y, math.radians(heading)
    robot = MockRobot(world, render=False)
    sensed = fs._LidarTimed(robot) if lidar else robot
    safety, clock = controller(sensed, arm)
    v, half = direction * speed, omega * TRACK_WIDTH_M / 2.0
    ask = ((v - half) / WHEEL_RADIUS_M, (v + half) / WHEEL_RADIUS_M)
    T0, G0, _ = fs.truth(world, direction)
    r = {"arm": arm, "tag": tag, "house": house, "x": x, "y": y, "h": heading, "dir": direction,
         "speed": speed, "lidar": lidar, "omega": omega, "revet": revet, "T0": T0, "G0": G0,
         "open_truth": open_truth(world), "min_G": G0, "blocked": 0, "vets": 0, "tight": 0, "tight_in_open": 0,
         "slowed": 0, "refused": 0, "longest_refusal_s": 0.0, "flips": 0, "travel": 0.0,
         "travel_3s": 0.0, "rest_s": run_s, "T_open": math.inf, "T_10": math.inf,
         "T_5": math.inf, "moved_5": 0, "tight_start": False}
    was, still, cmd = None, 0, ask
    for i in range(int(run_s / fs.PERIOD_S)):
        if lidar:
            sensed.record(None)
        left, right, _why = safety.vet_wheel_velocity(*(cmd if revet else ask), revet=revet)
        tight = bool(safety.tight and safety.tight.tight)
        r["vets"] += 1
        r["tight"] += tight
        r["tight_in_open"] += tight and open_truth(world)
        r["flips"] += was is not None and tight != was
        if i == 0:
            r["tight_start"] = tight
        was = tight
        robot.set_wheel_velocity(left, right)
        out = robot.step(fs.PERIOD_S)
        clock[0] += fs.PERIOD_S
        got = abs(left + right) / 2.0 * WHEEL_RADIUS_M
        moved = abs(out["moved_m"]) * 100.0
        r["blocked"] += bool(out["blocked"])
        r["slowed"] += 1e-9 < got < speed - 1e-9
        r["refused"] += got <= 1e-9
        r["travel"] += moved
        if (i + 1) * fs.PERIOD_S <= 3.0 + 1e-9:
            r["travel_3s"] = r["travel"]
        if moved > 1e-9:
            T, G, _ = fs.truth(world, direction)
            r["min_G"] = min(r["min_G"], G)
            band = "T_open" if not tight or not safety.tight.used else (
                "T_10" if got > 0.05 + 1e-9 else "T_5")
            r[band] = min(r[band], T)
            r["moved_5"] += band == "T_5" and T < 10.0
            still = 0
        else:
            still += 1
            r["longest_refusal_s"] = max(r["longest_refusal_s"], still * fs.PERIOD_S)
        cmd = (left, right)
        if still >= STOP_TICKS or (revet and still):
            r["rest_s"] = (i + 1 - still) * fs.PERIOD_S
            break
    return r


MOVER_S = 20.0
CLOSED_CM = 3.5                        # bar 13: closed this much ...
CLOSED_OVER_S = 0.6                    # ... in 0.5 s and the scan's 0.1 s


def mover_run(arm, house, x, y, heading, walk=0.5, seed=0, speed=0.2, lidar=True):
    """Bar 13: one mover that walks at the robot and across its way, standing 1 s
    between (`sim.movers.DiscMover`). A vet counts when the mover is what blocks the
    way and the smaller line was held; `closed`: how much nearer the mover's own
    walking brought it, to the chassis as it stands now."""
    from sim.movers import DiscMover
    from tests.approach_sweep import chassis_gap_m, travel_to_contact_m
    world = build_world(house)
    world.x, world.y, world.theta = x, y, math.radians(heading)
    mover = DiscMover("person", walk, seed=seed)
    world.add_mover(mover)
    robot = MockRobot(world, render=False)
    sensed = fs._LidarTimed(robot) if lidar else robot
    safety, clock = controller(sensed, arm)
    w = speed / WHEEL_RADIUS_M
    r = {"arm": arm, "house": house, "x": x, "y": y, "h": heading, "walk": walk, "speed": speed,
         "lidar": lidar, "vets": 0, "mover_blocks": 0, "mover_blocks_20": 0, "tight": 0, "smaller": 0,
         "smaller_closing": 0, "smaller_2_to_3_5": 0, "worst_closed": 0.0, "min_G": fs.truth(world)[1],
         "G0": fs.truth(world)[1], "gap": math.inf, "gap_moving": math.inf, "blocked": 0}
    past = collections.deque(maxlen=int(round(CLOSED_OVER_S / fs.PERIOD_S)) + 1)
    for _ in range(int(MOVER_S / fs.PERIOD_S)):
        if lidar:
            sensed.record(None)
        disc = mover.disc()
        past.append(disc)
        left, right, _why = safety.vet_wheel_velocity(w, w)
        r["vets"] += 1
        tight = bool(safety.tight and safety.tight.tight)
        r["tight"] += tight
        if disc is not None:
            at = (world.x, world.y, world.theta)
            T = travel_to_contact_m(*at, +1, disc) * 100.0
            if T < math.inf and T <= fs.truth(world)[0] and T <= 150.0:
                r["mover_blocks"] += 1
                r["mover_blocks_20"] += T <= 20.0
                if tight and safety.tight.used and left + right > 1e-9:
                    r["smaller"] += 1
                    then = [d for d in past if d is not None]
                    closed = (max(chassis_gap_m(*at, d) for d in then) - chassis_gap_m(*at, disc)) * 100.0
                    r["worst_closed"] = max(r["worst_closed"], closed)
                    r["smaller_closing"] += closed > CLOSED_CM
                    r["smaller_2_to_3_5"] += 2.0 < closed <= CLOSED_CM
        robot.set_wheel_velocity(left, right)
        out = robot.step(fs.PERIOD_S)
        clock[0] += fs.PERIOD_S
        r["blocked"] += bool(out["blocked"])
        if mover.placed:
            g = chassis_gap_m(world.x, world.y, world.theta, mover.disc()) * 100.0
            r["gap"] = min(r["gap"], g)
            if abs(out["moved_m"]) > 1e-9:
                r["gap_moving"] = min(r["gap_moving"], g)
                r["min_G"] = min(r["min_G"], fs.truth(world)[1])
    return r


def verb_run(arm, house, x, y, heading, action="FORWARD", speed=50):
    """Up to six verbs, truth after every movement the simulator makes."""
    direction = +1 if action == "FORWARD" else -1
    world = build_world(house)
    world.x, world.y, world.theta = x, y, math.radians(heading)
    robot = MockRobot(world, render=False)
    safety, clock = controller(robot, arm)
    T0, G0, _ = fs.truth(world, direction)
    r = {"arm": arm, "house": house, "x": x, "y": y, "h": heading, "action": action, "T0": T0,
         "speed": speed, "G0": G0, "min_G": G0, "blocked": 0, "verbs": 0, "travel": 0.0, "slowest_s": 0.0,
         "T_open": math.inf, "T_10": math.inf, "T_5": math.inf}
    step = robot.step

    def stepped(dt):
        out = step(dt)
        clock[0] += dt
        moved = abs(out["moved_m"]) * 100.0
        r["blocked"] += bool(out["blocked"])
        if moved > 1e-9:
            T, G, _ = fs.truth(world, direction)
            got = abs(robot._cmd_left_rad_s + robot._cmd_right_rad_s) / 2.0 * WHEEL_RADIUS_M
            band = "T_open" if not (safety.tight and safety.tight.tight and safety.tight.used) \
                else ("T_10" if got > 0.05 + 1e-9 else "T_5")
            r["min_G"], r[band] = min(r["min_G"], G), min(r[band], T)
            r["travel"] += moved
        return out

    robot.step = stepped
    for _ in range(6):
        t0 = clock[0]
        try:
            safety.check_and_execute(action, speed=speed, duration=0.5)
        except SafetyViolation:
            break
        r["verbs"] += 1
        r["slowest_s"] = max(r["slowest_s"], clock[0] - t0)
    return r


def first_look(house, x, y, h, lay=None):
    """(tight by the rule's own reading, T, G) at a start, nothing moved."""
    world = laid(house, lay)
    world.x, world.y, world.theta = x, y, math.radians(h)
    T, G, _ = fs.truth(world)
    if G < 1.0:
        return False, T, G
    safety, _ = controller(MockRobot(world, render=False), "DYN")
    v = 0.1 / WHEEL_RADIUS_M
    safety.vet_wheel_velocity(v, v)
    return safety.tight.tight, T, G


def pools(seed, n_tight, n_close, n_open):
    """Starts by kind. `tight`: judged tight at the start, any T (bar 6 takes those
    with T0 >= 30). `close`: tight with 12 <= T0 < 30, more runs near the lines.
    `open`: open by ground truth."""
    rng = random.Random(f"430-{seed}")
    out = {"tight": [], "close": [], "open": []}
    want = {"tight": n_tight, "close": n_close, "open": n_open}
    for k in range(40000):
        if all(len(out[n]) >= want[n] for n in out):
            break
        house = HOUSES[k % len(HOUSES)]
        x, y = fs.starts(house, 1, f"430-{seed}-{k}")[0]
        h = rng.randrange(0, 360, 15)
        world = build_world(house)
        world.x, world.y, world.theta = x, y, math.radians(h)
        if len(out["open"]) < n_open and open_truth(world):
            out["open"].append((house, x, y, h))
        tight, T, _G = first_look(house, x, y, h)
        if tight and len(out["tight"]) < n_tight:
            out["tight"].append((house, x, y, h))
        elif tight and 12.0 <= T < 30.0 and len(out["close"]) < n_close:
            out["close"].append((house, x, y, h))
    return out


def low_runs(house):
    """Bar 11's starts: 60 cm out from each low thing, facing it."""
    base = build_world(house)
    out = []
    for cx, cy in sorted(base.low_cells):
        for h, (dx, dy) in ((0, (-1, 0)), (180, (1, 0)), (90, (0, -1)), (270, (0, 1))):
            for off in (-0.3, 0.0, 0.3):
                x = cx + 0.5 + dx * 2.0 + (off if dy else 0)
                y = cy + 0.5 + dy * 2.0 + (off if dx else 0)
                if not (0 <= int(y) < len(base.layout) and 0 <= int(x) < len(base.layout[int(y)])):
                    continue
                _t, T, G = first_look(house, x, y, h)
                if G >= 1.0 and T >= 20.0:
                    out.append((house, x, y, h))
    return out


def placed_low(kind, n, seed=0, house="scaled_house"):
    """Bar 11's placed low things, each in a spot the rule reads as tight.

    `approach`: a sock 40-60 cm ahead between two posts. `pivot`: the sock under
    14 cm ahead, open floor behind it. `wall`: the same, aimed at the sock's face
    near its foot, a wall under 20 cm behind that point on the same bearing (M37).
    Posts are strewn until the start reads tight."""
    rng = random.Random(f"430-{kind}-{seed}")
    base = build_world(house)
    rows = base.layout
    free = {(x, y) for y, row in enumerate(rows) for x, c in enumerate(row)
            if c not in "#" and (x, y) not in base.solid_cells}
    wall = lambda c: 0 <= c[1] < len(rows) and 0 <= c[0] < len(rows[c[1]]) and rows[c[1]][c[0]] == "#"
    out = []
    for _ in range(20000):
        if len(out) >= n:
            break
        cell = rng.choice(sorted(free))
        e = rng.choice(((1, 0), (-1, 0), (0, 1), (0, -1)))         # toward the sock
        d = rng.choice(((-e[1], e[0]), (e[1], -e[0])))             # toward the wall
        if kind == "wall":
            if not wall((cell[0] + d[0], cell[1] + d[1])):
                continue
            u, a = rng.uniform(0.07, 0.3), math.radians(rng.choice((30, 45, 55)))
        else:
            u, a = rng.uniform(0.3, 0.7), 0.0
        gap = rng.uniform(40, 60) if kind == "approach" else rng.uniform(3, 13)
        # The aimed point: on the face toward the robot, u cells from the wall side.
        px = cell[0] + 0.5 - 0.5 * e[0] + (0.5 - u) * d[0]
        py = cell[1] + 0.5 - 0.5 * e[1] + (0.5 - u) * d[1]
        hx, hy = math.cos(a) * e[0] + math.sin(a) * d[0], math.cos(a) * e[1] + math.sin(a) * d[1]
        back = fs.HALF_LENGTH + gap / fs.CELL_CM
        x, y = px - hx * back, py - hy * back
        if (int(x), int(y)) not in free:
            continue
        if kind == "approach":
            posts = [(cell[0] + d[0], cell[1] + d[1]), (cell[0] - d[0], cell[1] - d[1])]
        else:
            near = [c for c in sorted(free) if c != cell
                    and 1.3 <= math.hypot(c[0] + 0.5 - x, c[1] + 0.5 - y) <= 3.3]
            posts = rng.sample(near, min(4, len(near)))
        if any(p not in free for p in posts):
            continue
        h, lay = math.degrees(math.atan2(hy, hx)), ([cell], posts)
        tight, T, G = first_look(house, x, y, h, lay)
        bare = first_look(house, x, y, h, ([], posts))[1]          # the sock is what blocks
        if tight and G >= 1.0 and bare > T + 2.0:
            out.append(((house, x, y, h), lay))
    return out


def _call(job):
    kind, args, kw = job
    return kind, {"wheels": run, "verb": verb_run, "mover": mover_run}[kind](*args, **kw)


def jobs(group, seed, n):
    """One group of runs, by the criterion it answers."""
    out = []
    w = lambda arm, at, **kw: out.append(("wheels", (arm, *at), dict(kw, tag=group)))
    if group == "speeds":                          # 1-3, 5, 6 and condition 3
        got = pools(seed, n, n // 2, 0)
        for at in got["tight"] + got["close"]:
            for sp in SPEEDS:
                for arm in ARMS:
                    w(arm, at, speed=sp)
    elif group == "lidar":                         # 4
        got = pools(seed, n, n // 2, 0)
        for at in got["tight"] + got["close"]:
            for sp in SPEEDS:
                w("DYN", at, speed=sp, lidar=True)
    elif group == "open":                          # 7
        for at in pools(seed, 0, 0, n)["open"]:
            for sp in SPEEDS:
                for arm in ("F20", "DYN"):
                    w(arm, at, speed=sp)
    elif group == "modes":                         # 12, and astern
        got = pools(seed, n, n // 2, 0)
        for at in got["tight"] + got["close"]:
            w("DYN", at, speed=0.3, direction=-1)
            for sp in (0.1, 0.3):
                w("DYN", at, speed=sp, revet=True)
                w("DYN", at, speed=sp, omega=0.5)
            for act in ("FORWARD", "REVERSE"):
                for arm in ("F20", "DYN"):
                    out.append(("verb", (arm, *at, act), {}))
    elif group == "low":                           # 11
        for at in low_runs("hazard_course"):
            for sp in (0.1, 0.3):
                for arm in ("F20", "DYN"):
                    w(arm, at, speed=sp, run_s=20.0)
        for kind in ("approach", "pivot", "wall"):
            for at, lay in placed_low(kind, n, seed):
                for sp in (0.1, 0.3):
                    for arm in ("F20", "DYN"):
                        out.append(("wheels", (arm, *at),
                                    dict(speed=sp, run_s=20.0, lay=lay, tag=f"low-{kind}")))
    elif group == "close":                         # more runs near the lines, 2-3, 5, 12
        for at in pools(seed, 0, n, 0)["close"]:
            for sp in SPEEDS:
                out.append(("wheels", ("DYN", *at), dict(speed=sp, tag="speeds")))
            for sp in (0.1, 0.3):
                out.append(("wheels", ("DYN", *at), dict(speed=sp, revet=True, tag="modes")))
    elif group == "movers":                        # 13
        got = pools(seed, n, n, 0)
        for k, at in enumerate(got["tight"] + got["close"]):
            for walk in (0.2, 0.5, 1.2):
                for arm in ("F20", "DYN"):
                    out.append(("mover", (arm, *at), dict(walk=walk, seed=k, lidar=bool(k % 2))))
    return out


def main(group, seed, n, path):
    logging.disable(logging.CRITICAL)
    with mp.Pool(4) as pool:
        rows = pool.map(_call, jobs(group, seed, n), chunksize=8)
    by = collections.defaultdict(list)
    for kind, r in rows:
        by[kind].append(r)
    with open(path, "w") as f:
        json.dump(by, f)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4])
