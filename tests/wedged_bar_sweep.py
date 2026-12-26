# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/wedged_bar_sweep.py -- 3.418's in-process pairs
(`docs/plans/ros-alignment/3.418-wedged-bar.md`, criteria 1-5).

    python tests/wedged_bar_sweep.py nooks|chain|open|home <out.json> [workers]

Two arms on the same seeds: `brain/dock.py`'s `wedged()` as shipped, and as
on dev since 3.370 (`WEDGED_AHEAD_CM` at the 5 cm safety bar, which leaves
3.418's second case nothing to add). `SEEDS` = `second` since amendment 3; the
rows in `evaluations/wedged-bar-3418/first/` are the first proposal's, seeds
`""`, nooks 0-39, a 20 cm bar with the full turn margin.

* `nooks` (criterion 1): 3.228.B's 40 nooks (`tight_home_sweep`), the robot
  creeping in through the server's vet to a seeded forward reading, 3 depths.
  The whole trip home through `MissionRunner`.
* `chain` (criterion 2): 3.410's ROS chain model (`paired_sweep.trip`) from
  the 20 live let-go poses and offsets round them. The trip's own check and
  escape run first, before nav2's turn, as `ReturnTrip.step()` does live.
* `open` (criteria 3 and 4): seeded poses the body fits at. A false escape
  is `wedged()` where the true footprint can spin. Then whole trips from
  the new false escapes, the robot having driven up to the pose.
* `home` (criterion 8): `dock_sweep`'s missions in the three houses, each cut
  by a seeded time limit, so the trip home starts wherever the mission was.
"""

import json
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SEEDS = "second"
DEV_BAR_CM = 5.0
SERVER_BAR_CM = 5.0                     # config/robot.yaml's safety.min_distance_cm
SHORT_RUNWAY_M = 0.25                   # the live let-go rooms astern were 16-19 cm
DEPTHS_CM = ((4.0, 8.0), (8.0, 13.0), (13.0, 19.0))
HOUSES = ("scaled_house", "home_first_floor", "complex_house")
POSES = 1000
OPEN_TRIPS = 100
OFFSETS = 10
RUNWAY_M = 0.60
LIVE_EXTRA_S = 3.9                      # an escape REVERSE live (7.2 s) over this body's 3.3 s
HOME_LIMIT_S = (60.0, 600.0)
PAIRS_JSON = ROOT / "evaluations" / "verb-budget-3410" / "score-pairs.json"
PAIRS_RAW = Path.home() / "picar-traces-3410" / "pairs"
STARTS_JSON = ROOT / "evaluations" / "wedged-bar-3418" / "live-starts.json"


def _shipped_bar():
    import brain.dock
    return brain.dock.WEDGED_AHEAD_CM


def _set_arm(arm):
    import brain.dock
    brain.dock.WEDGED_AHEAD_CM = DEV_BAR_CM if arm == "dev" else SHIPPED_BAR_CM


SHIPPED_BAR_CM = _shipped_bar()         # before any arm sets it


def _server_body_class():
    from robot.retrace import LINE_UP_LEGS
    from tests.tight_home_sweep import ServerBody

    class LiveServerBody(ServerBody):
        """A brain's REVERSE as the robot server runs it: lined up, in legs."""

        def reverse(self, speed=50, duration=0.5):
            return self._do("REVERSE", speed=speed, duration=duration,
                            line_up=True, legs=LINE_UP_LEGS)

    return LiveServerBody


def home_trip(grid, arrive):
    """The trip home from where `arrive(grid, robot, server)` leaves the
    robot, through `MissionRunner`; the mission's time is already spent."""
    from control.mission_runner import MissionRunner
    from sim.mock_world import MockWorld
    from tests.footprint_sweep import truth
    from tests.tight_home_sweep import CELL, TICK_CAP, can_spin, nav_class, rover_mock_class
    robot = rover_mock_class()(grid, render=False, exact_verbs=True)
    nav = nav_class()(robot)
    server = nav.safety
    server.min_distance_cm = SERVER_BAR_CM
    body = _server_body_class()(robot, server, vets=True)
    runner = MissionRunner(body, policy="explore", navigator=nav, world=MockWorld(grid),
                           mission_time_limit_s=1.0, clock=lambda: grid.sim_time,
                           idle=robot.pass_time, return_to_dock=True, job="survey")
    worst = {"gap": math.inf}
    step = robot.step

    def watched(dt):
        r = step(dt)
        server._retrace_sample()
        worst["gap"] = min(worst["gap"], truth(grid)[1])
        return r
    robot.step = watched
    runner.start()
    dock = (grid.x, grid.y)
    escape_moves = _count_escape_moves()
    arrive(grid, robot, server)
    f, source = server.forward_clearance()
    at = {"x": round(grid.x, 4), "y": round(grid.y, 4), "deg": round(math.degrees(grid.theta), 2),
          "forward_cm": f, "forward_source": source, "can_spin": can_spin(grid)}
    nav.plan_failures, worst["gap"], t0, ticks = 0, truth(grid)[1], grid.sim_time, 0
    while runner.tick() and ticks < TICK_CAP:
        ticks += 1
    ret = runner.status().get("return") or {}
    return {**at, "return": ret.get("state"), "reason": ret.get("reason"), "escapes": ret.get("escapes"),
            "reversals": ret.get("reversals"), "metres": ret.get("metres"),
            "trip_s": round(grid.sim_time - t0, 1), "plan_failures": nav.plan_failures,
            "err_m": round(math.hypot(grid.x - dock[0], grid.y - dock[1]) * CELL, 3),
            "escape_moves": escape_moves[0], "min_gap_cm": round(worst["gap"], 2), "capped": ticks >= TICK_CAP}


def _count_escape_moves():
    """[n]: the REVERSEs the next trip home's escapes ask for."""
    import brain.dock as docking
    real = getattr(docking.ReturnTrip._move, "real", docking.ReturnTrip._move)
    n = [0]

    def move(self, name, action, **kw):
        n[0] += name == "escape"
        return real(self, name, action, **kw)
    move.real = real
    docking.ReturnTrip._move = move
    return n


# ---- criterion 1 ----

def nook_trip(args):
    from robot.safety import SafetyViolation
    from sim.maps import build_world
    from tests.tight_home_sweep import HOUSE
    arm, seed, depth, runway, (c, d) = args
    _set_arm(arm)
    rng = random.Random(f"3418-{SEEDS}-nook-{seed}-{depth}")
    want, side, turn = rng.uniform(*DEPTHS_CM[depth]), rng.uniform(-0.3, 0.3) / 30.0, math.radians(rng.uniform(-0.3, 0.3))
    grid = build_world(HOUSE)
    p = (-d[1], d[0])
    for o in ((c[0] + d[0], c[1] + d[1]), (c[0] + p[0], c[1] + p[1]), (c[0] - p[0], c[1] - p[1])):
        grid.objects[o] = "box"

    def arrive(grid, robot, server):
        grid.x = c[0] - 2 * d[0] + 0.5 + side * p[0]
        grid.y = c[1] - 2 * d[1] + 0.5 + side * p[1]
        grid.theta = math.atan2(d[1], d[0]) + turn
        if runway == "short":
            # Its last SHORT_RUNWAY_M only: the box's face is 1 cell past the nook's middle, less half a cell.
            on = 0.5 - (server.body.footprint.length_m / 2 + want / 100 + SHORT_RUNWAY_M) / 0.30
            grid.x, grid.y = (c[0] + 0.5 + on * d[0] + side * p[0], c[1] + 0.5 + on * d[1] + side * p[1])
        server._retrace_sample()
        for speed, duration, most in ((50, 1.0, 4), (5, 0.2, 60)):
            for _ in range(most):
                f = server.forward_clearance()[0]
                if f is not None and f <= want:
                    return
                try:
                    server.check_and_execute("FORWARD", speed=speed, duration=duration)
                except SafetyViolation:
                    break
    row = home_trip(grid, arrive)
    return {"arm": arm, "seed": seed, "depth": depth, "runway": runway, "want_cm": round(want, 2),
            "in_nook": math.hypot(row["x"] - c[0] - 0.5, row["y"] - c[1] - 0.5) < 0.75, **row}


# ---- criterion 2 ----

def live_starts():
    """The 20 valid live trips' let-go poses, written once beside the evaluation."""
    if not STARTS_JSON.exists():
        out = []
        for t in json.loads(PAIRS_JSON.read_text())["trips"]:
            if t["valid"]:
                rec = json.loads((PAIRS_RAW / t["trip"] / f"nook-{t['nook']}.json").read_text())
                out.append({"trip": t["trip"], "nook": t["nook"], "cell": rec["cell"], "dir": rec["dir"],
                            "pose": rec["let_go_truth"], "live": t["return"], "forward_cm": t["let_go"]["forward_cm"]})
        STARTS_JSON.write_text(json.dumps(out, indent=1))
    return json.loads(STARTS_JSON.read_text())


def _paired_sweep():
    import importlib.util
    path = ROOT / "evaluations" / "verb-budget-3410" / "paired_sweep.py"
    spec = importlib.util.spec_from_file_location("paired_sweep_3410", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def chain_trip(args):
    import brain.dock as docking
    from sim.mock_robot import MockRobot
    from tests.footprint_sweep import truth
    arm, start, i = args
    _set_arm(arm)
    rng = random.Random(f"3418-{SEEDS}-{start['trip']}-{i}")
    x, y, deg = start["pose"]
    if i:
        x, y, deg = x + rng.uniform(-0.01, 0.01), y + rng.uniform(-0.015, 0.015), deg + rng.uniform(-1.0, 1.0)
    seen = {"gap": math.inf, "on": False, "escapes": 0, "turn_room_cm": None}
    real_trip, real_step = docking.ReturnTrip, MockRobot.step

    def step(self, dt):
        r = real_step(self, dt)
        if seen["on"]:
            seen["gap"] = min(seen["gap"], truth(self.world)[1])
        return r

    def begins(*a, **k):
        """The trip as `step()` begins it: the check, then the escape."""
        back = real_trip(*a, **k)
        seen["on"], seen["turn_room_cm"] = True, docking.turn_room_cm(back.safety)
        seen["forward"] = back.safety.forward_clearance()
        if docking.wedged(back.safety):
            back._begin_escape("wedged at the start")
        polls = 0
        while (back._escaping > 0 or back._moves) and polls < 20:
            polls += 1
            if back._moves:
                back._moves.pop(0)
                back._move("nudge", "FORWARD", speed=docking.NUDGE_SPEED, duration=docking.NUDGE_S)
            else:
                back._escape_step()
        seen["escapes"] = back.escapes
        return back
    docking.ReturnTrip, MockRobot.step = begins, step
    try:
        # `paired_sweep.trip` stands the U on the cells ahead of and beside a nook that opens +y.
        r = _paired_sweep().trip((x, y, deg), tuple(start["cell"]), i)
    finally:
        docking.ReturnTrip, MockRobot.step = real_trip, real_step
    return {"arm": arm, "trip": start["trip"], "nook": start["nook"], "offset": i, "out": r["out"],
            "escapes": seen["escapes"], "shifts": r["shifts"], "forward": seen["forward"],
            "turn_room_cm": seen["turn_room_cm"], "requests": len(r["requests"]),
            "longest_s": max(q["s"] for q in r["requests"]), "min_gap_cm": round(seen["gap"], 2), "final": r["final"]}


# ---- criteria 3 and 4 ----

def open_poses(house):
    """Every sampled pose with what each bar says of it."""
    import brain.dock as docking
    from robot.safety import SafetyController
    from sim.grid_world import CELL_WALL
    from sim.maps import build_world
    from tests.covered_floor_sweep import ROVER_BOX
    from tests.footprint_sweep import truth
    from tests.tight_home_sweep import can_spin, rover_mock_class
    grid = build_world(house)
    robot = rover_mock_class()(grid, render=False)
    rng, rows = random.Random(f"3418-{SEEDS}-open-{house}"), []
    h, w = len(grid.layout), max(map(len, grid.layout))
    while len(rows) < POSES:
        grid.x, grid.y, grid.theta = rng.uniform(0, w), rng.uniform(0, h), rng.uniform(-math.pi, math.pi)
        cell = (math.floor(grid.x), math.floor(grid.y))
        if grid._cell(*cell) == CELL_WALL or cell in grid.objects or truth(grid)[1] <= 1.0:
            continue
        safety = SafetyController(robot, SERVER_BAR_CM, self_box_cm=ROVER_BOX)
        row = {"house": house, "x": grid.x, "y": grid.y, "theta": grid.theta, "can_spin": can_spin(grid),
               "forward": safety.forward_clearance(), "turn_room_cm": docking.turn_room_cm(safety)}
        for arm in ("dev", "fix"):
            _set_arm(arm)
            row[arm] = docking.wedged(safety)
        rows.append(row)
    return rows


def open_trip(args):
    from sim.maps import build_world
    from tests.footprint_sweep import truth
    from tests.tight_home_sweep import CELL
    arm, i, pose = args
    _set_arm(arm)
    ran = {}

    def arrive(grid, robot, server):
        """Driven up to the pose from as far behind it as the body fits, so
        the retrace track holds the way in."""
        dx, dy, back = math.cos(pose["theta"]), math.sin(pose["theta"]), 0.0
        grid.theta = pose["theta"]
        while back < RUNWAY_M:
            grid.x, grid.y = pose["x"] - (back + 0.02) / CELL * dx, pose["y"] - (back + 0.02) / CELL * dy
            if truth(grid)[1] <= 1.0:
                break
            back += 0.02
        for k in range(int(round(back / 0.02)), -1, -1):
            grid.x, grid.y = pose["x"] - k * 0.02 / CELL * dx, pose["y"] - k * 0.02 / CELL * dy
            if k:
                # A step on the wheels, so odometry and the track both hold it.
                r = robot.get_wheel_state()["wheel_radius_m"]
                robot.set_wheel_velocity(0.2 / r, 0.2 / r)
                server._retrace_sample()
                robot.advance(0.1)
                robot.set_wheel_velocity(0.0, 0.0)
        server._retrace_sample()
        ran["runway_m"] = round(back, 2)
    row = home_trip(build_world(pose["house"]), arrive)
    return {"arm": arm, "pose": i, **ran, **row}


# ---- criterion 8 ----

def home_mission(args):
    import brain.dock as docking
    from sim.mock_robot import MockRobot
    from tests import dock_sweep
    from tests.footprint_sweep import truth
    arm, case = args
    _set_arm(arm)
    limit = random.Random(f"3418-{SEEDS}-home-{case}").uniform(*HOME_LIMIT_S)
    seen, begin, was = [], docking.ReturnTrip._begin_escape, dock_sweep.LIMIT_S
    real_trip, real_step, gap = docking.ReturnTrip.step, MockRobot.step, {"on": False, "cm": math.inf}

    def trip_step(self):
        gap["on"] = True
        return real_trip(self)

    def step(self, dt):
        r = real_step(self, dt)
        if gap["on"]:
            gap["cm"] = min(gap["cm"], truth(self.world)[1])
        return r

    def counted(self, why):
        seen.append(why)
        return begin(self, why)
    docking.ReturnTrip._begin_escape, dock_sweep.LIMIT_S = counted, limit
    docking.ReturnTrip.step, MockRobot.step = trip_step, step
    try:
        row = dock_sweep.run_one(("on",) + tuple(case))
    finally:
        docking.ReturnTrip._begin_escape, dock_sweep.LIMIT_S = begin, was
        docking.ReturnTrip.step, MockRobot.step = real_trip, real_step
    return {**row, "arm": arm, "limit_s": round(limit, 1), "escapes": len(seen), "escape_why": seen,
            "min_gap_cm": None if gap["cm"] == math.inf else round(gap["cm"], 2)}


# ---- verdicts ----

def mcnemar(gain, loss):
    """Exact two-sided p for `gain` pairs one way and `loss` the other."""
    n = gain + loss
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(min(gain, loss) + 1)) / 2 ** n)


def pairs(rows, key, good):
    if not rows:
        return {"pairs": 0, "dev": 0, "fix": 0, "contacts": 0, "min_gap_cm": None}
    dev = {key(r): r for r in rows if r["arm"] == "dev"}
    fix = {key(r): r for r in rows if r["arm"] == "fix"}
    assert dev.keys() == fix.keys()
    gain = sum(good(fix[k]) and not good(dev[k]) for k in dev)
    loss = sum(good(dev[k]) and not good(fix[k]) for k in dev)
    net = {}                            # a cluster (one nook, one pose) counts once: its key's first part
    for k in dev:
        net[k[0]] = net.get(k[0], 0) + good(fix[k]) - good(dev[k])
    up, down = sum(n > 0 for n in net.values()), sum(n < 0 for n in net.values())
    return {"clusters": {"n": len(net), "up": up, "down": down, "p": round(mcnemar(up, down), 6)},
            "pairs": len(dev), "dev": sum(map(good, dev.values())), "fix": sum(map(good, fix.values())),
            "gain": gain, "loss": loss, "p": round(mcnemar(gain, loss), 6),
            "escaped": {"dev": sum((r["escapes"] or 0) > 0 for r in dev.values()),
                        "fix": sum((r["escapes"] or 0) > 0 for r in fix.values())},
            "contacts": sum(r["min_gap_cm"] <= 0.0 for r in rows), "min_gap_cm": min(r["min_gap_cm"] for r in rows)}


def med(xs):
    xs = sorted(xs)
    return None if not xs else (xs[(len(xs) - 1) // 2] + xs[len(xs) // 2]) / 2


def _live_s(r):
    return r["trip_s"] + LIVE_EXTRA_S * r["escape_moves"]


def _docked(r):
    return r["return"] == "docked"


def _quiet():
    import logging
    logging.disable(logging.WARNING)


def main(what, dest, workers=1):
    from multiprocessing import Pool
    import brain.dock as docking
    from tests.tight_home_sweep import nooks
    _quiet()
    arms = ("dev", "fix")
    with Pool(workers, initializer=_quiet) as pool:
        if what == "nooks":
            rows = pool.map(nook_trip, [(a, i, k, way, n) for a in arms for i, n in enumerate(nooks(80)) if i >= 40
                                        for k in range(len(DEPTHS_CM)) for way in ("long", "short")], chunksize=1)
            good = [r for r in rows if r["in_nook"]]
            v = {"never_entered": (len(rows) - len(good)) // 2}
            for way in ("long", "short"):
                mine = [r for r in good if r["runway"] == way]
                v[way] = pairs(mine, lambda r: (r["seed"], r["depth"]), _docked)
                for k in range(len(DEPTHS_CM)):
                    v[f"{way}, {DEPTHS_CM[k]}"] = pairs([r for r in mine if r["depth"] == k],
                                                        lambda r: (r["seed"], k), _docked)
        elif what == "chain":
            rows = pool.map(chain_trip, [(a, s, i) for a in arms for s in live_starts()
                                         for i in range(OFFSETS + 1)], chunksize=1)
            v = {"all": pairs(rows, lambda r: (r["trip"], r["offset"]), lambda r: r["out"])}
            for n in (0, 8):
                v[f"nook {n}"] = pairs([r for r in rows if r["nook"] == n],
                                       lambda r: (r["trip"], r["offset"]), lambda r: r["out"])
        elif what == "home":
            from tests.dock_sweep import cases
            todo = [c for c in cases("on") if c[0] in HOUSES]
            rows = pool.map(home_mission, [(a, c) for a in arms for c in todo], chunksize=1)
            dev, fix = rows[:len(todo)], rows[len(todo):]
            v = {"missions": len(todo), "new_escapes": sum(bool(f["escapes"]) and not d["escapes"]
                                                           for d, f in zip(dev, fix)),
                 **{n: {"docked": sum(map(_docked, rs)), "escaped": sum(bool(r["escapes"]) for r in rs),
                        "rooms": sum(r["rooms"] for r in rs), "trip_s_median": med([r["trip_s"] for r in rs if "trip_s" in r]),
                        "contacts": sum(r["min_gap_cm"] is not None and r["min_gap_cm"] <= 0.0 for r in rs),
                        "min_gap_cm": min(r["min_gap_cm"] for r in rs if r["min_gap_cm"] is not None),
                        "reserve_escape": sum("escape_s" in (r.get("home_pred") or {}) for r in rs)}
                    for n, rs in (("dev", dev), ("fix", fix))}}
        else:
            poses = sum(pool.map(open_poses, HOUSES), [])
            v = {}
            for name in HOUSES + ("pooled",):
                spin = [r for r in poses if r["can_spin"] and name in (r["house"], "pooled")]
                v[name] = {"can_spin": len(spin), **{f"false_{a}": sum(r[a] for r in spin) for a in arms},
                           "new_false": sum(r["fix"] and not r["dev"] for r in spin),
                           "cannot_spin": sum(not r["can_spin"] for r in poses if name in (r["house"], "pooled")),
                           "near": sum(r["turn_room_cm"] is not None and r["turn_room_cm"] < 10.0 for r in spin)}
            false = [r for r in poses if r["can_spin"] and r["fix"]
                     and not r["dev"]][:OPEN_TRIPS]
            rows = pool.map(open_trip, [(a, i, p) for a in arms for i, p in enumerate(false)], chunksize=1)
            v["trips"] = pairs(rows, lambda r: (r["pose"],), _docked)
            both = [(a, b) for a, b in zip(rows[:len(false)], rows[len(false):]) if _docked(a) and _docked(b)]
            v["trips"].update(both_docked=len(both),
                              extra_s_median=med([_live_s(b) - _live_s(a) for a, b in both]),
                              extra_m_median=med([b["metres"] - a["metres"] for a, b in both]),
                              extra_s_max=max([_live_s(b) - _live_s(a) for a, b in both], default=None))
            rows = poses + rows
    Path(dest).write_text(json.dumps({"bar_cm": SHIPPED_BAR_CM, "cannot_turn_cm": docking.CANNOT_TURN_CM, "seeds": SEEDS, "verdict": v}, indent=1)[:-2]
                          + ',\n "rows": [\n' + ",\n".join(json.dumps(r) for r in rows) + "\n]}\n")
    print(json.dumps(v, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 1)
