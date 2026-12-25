# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.427's safety half (M23): contacts and the least true gap in the missions
measure.py runs, on ground truth, at every simulator step.

    python evaluations/remeasure-5cm-3427/contacts.py OUT.jsonl CASE[,CASE...] STOP [--only=KEY,...] [--jobs=2] [--again=ROWS.jsonl]
    python evaluations/remeasure-5cm-3427/contacts.py --verdict OUT.jsonl

The cases, keys and STOP are measure.py's. The gap and the overlap are
`tests/footprint_sweep.py`'s `truth()`: the chassis outline against the walls
and objects at the simulator's true pose, nothing the veto reads. It is taken at
the start, after every `MockRobot.step`, and at any pose found changed without a
step, which is one the nav stand-in wrote (a hop). Boards `felt_sweep` laid are
judged apart: those missions exist to push against them.

A contact names the goal that sent it and what the robot's map showed, when that
goal was sent, in the cells the chassis touches (`touched`). --again: only the
missions with a contact in ROWS, which had no such field when it was made.
"""
import json
import logging
import math
import statistics
import sys
import time
from collections import Counter
from multiprocessing import Pool
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure                                            # noqa: E402  (sets the path)

NEAR_CM = 1.0                # footprint_sweep.G_BAR_CM
KINDS = ("start", "hop", "turn", "drive")
GOAL = {"kind": None, "map": None}   # the last goal explore sent and the map it had, for a contact's row
MAP_SAYS = {-1: "unknown", 0: "free", 1: "occupied"}


def touched(world, boards):
    """What GOAL's map said of each solid cell the chassis overlaps now."""
    from tests import footprint_sweep as fs
    m, A, out = GOAL["map"], fs.chassis(world.x, world.y, world.theta), Counter()
    if m is None:
        return {}
    assert abs(m["resolution_m"] - 0.3) < 1e-9 and m["origin_x_m"] == m["origin_y_m"] == 0.0, "not the grid's cells"
    for B in fs.occupied_near(world, world.x, world.y, 2.5):
        cx, cy = round(B[0][0]), round(B[0][1])
        if (cx, cy) not in boards and fs.gap(A, B) == 0.0:
            inside = 0 <= cx < m["width"] and 0 <= cy < m["height"]
            out[MAP_SAYS[m["cells"][cy * m["width"] + cx]] if inside else "off the map"] += 1
    return dict(out)


class Watch:
    """One MockRobot's poses, judged (module docstring)."""

    def __init__(self, robot, boards):
        self.world, self.boards = robot.world, boards
        self.last, self.touching, self.near, self.board = None, False, False, False
        self.poses = dict.fromkeys(KINDS, 0)
        self.least = dict.fromkeys(KINDS)
        self.contacts, self.board_contacts = [], []
        self.near_n = dict.fromkeys(KINDS, 0)
        self.in_contact = {"turn": 0, "drive": 0}         # steps that began and ended touching
        self.began_in_contact = {"turn": 0, "drive": 0}   # that began touching, however they ended

    def pose(self):
        return (self.world.x, self.world.y, self.world.theta)

    def gaps(self):
        from tests.footprint_sweep import truth
        w = self.world
        boards = set(self.boards)
        at = dict(x=w.x, y=w.y, theta=w.theta, layout=w.layout)
        _, gap, deep = truth(SimpleNamespace(**at, solid_cells=set(w.solid_cells) - boards))
        # An all-floor house of the boards alone.
        at["layout"] = ["." * len(row) for row in w.layout]
        board = truth(SimpleNamespace(**at, solid_cells=boards))[1] if boards else math.inf
        return gap, deep, board

    def judge(self, kind):
        now = self.pose()
        if now == self.last:
            return
        self.last = now
        gap, deep, board = self.gaps()
        self.poses[kind] += 1
        w = self.world
        at = {"kind": kind, "gap_cm": round(gap, 3), "deep_cm": round(deep, 3),
              "x_m": round(w.x * 0.3, 3), "y_m": round(w.y * 0.3, 3),
              "heading_deg": round(w.heading_deg, 1), "t": round(w.sim_time, 2), "goal": GOAL["kind"]}
        if math.isfinite(gap) and (self.least[kind] is None or gap < self.least[kind]["gap_cm"]):
            self.least[kind] = at
        touching, near = gap <= 0.0, 0.0 < gap < NEAR_CM
        if touching and kind == "hop":
            at["touched"] = touched(w, boards=set(self.boards))
        if self.touching and kind in self.began_in_contact:
            self.began_in_contact[kind] += 1
        if touching and not self.touching:
            self.contacts.append(at)
        elif touching and kind in self.in_contact:
            self.in_contact[kind] += 1
        elif touching and kind == "hop":                  # from one wall into another
            self.contacts.append(at)
        if near and not self.near:
            self.near_n[kind] += 1
        if board <= 0.0 and not self.board:
            self.board_contacts.append(kind)
        self.touching, self.near, self.board = touching, near, board <= 0.0


def install(watches, boards):
    from sim.mock_robot import MockRobot
    from tests import felt_sweep
    init, step, pass_time, lay = (MockRobot.__init__, MockRobot.step, MockRobot.pass_time,
                                  felt_sweep.lay_boards)

    def laid(*a, **k):
        out = lay(*a, **k)
        boards.update(tuple(c) for c in out)
        return out

    def built(self, *a, **k):
        init(self, *a, **k)
        watches.append(Watch(self, boards))
        self._watch = watches[-1]

    def written(self):
        assert self._watch.last is not None, "a step before the mission started"
        self._watch.judge("hop")

    def stepped(self, dt):
        written(self)
        x, y, _ = self._watch.pose()
        out = step(self, dt)
        moved = math.hypot(self.world.x - x, self.world.y - y) > 1e-9
        self._watch.judge("drive" if moved else "turn")
        return out

    def passed(self, dt):
        written(self)
        return pass_time(self, dt)
    MockRobot.__init__, MockRobot.step, MockRobot.pass_time = built, stepped, passed
    felt_sweep.lay_boards = laid
    from brain.explore import ExploreAgent
    from sim.mock_world import MockWorld
    event, get_map, latest = ExploreAgent._event, MockWorld.get_map, {}

    def mapped(self):
        latest["map"] = m = get_map(self)
        return m
    MockWorld.get_map = mapped

    def noted(self, what, *a, **k):
        if what == "goal_sent":
            GOAL.update(kind=k["kind"], map=latest["map"] | {"cells": list(latest["map"]["cells"])})
        return event(self, what, *a, **k)
    ExploreAgent._event = noted
    # The start pose, before anything has moved: the harnesses set it on the world
    # around building the robot, and all of them before the mission starts.
    from control.mission_runner import MissionRunner
    begin = MissionRunner.start

    def started(self, *a, **k):
        for w in watches:
            w.judge("start")
        return begin(self, *a, **k)
    MissionRunner.start = started


def unit(args):
    case, key, stop = args
    logging.disable(logging.WARNING)
    from tests.stop_distance import set_stop
    set_stop(setattr, stop)
    watches, boards = [], set()
    install(watches, boards)
    t = time.time()
    row = measure.run_case(case, key)
    out = []
    for w in watches:
        w.judge("hop")                                    # a hop nothing stepped after
        out.append({"poses": w.poses, "contacts": w.contacts, "in_contact_steps": w.in_contact,
                    "began_in_contact_steps": w.began_in_contact,
                    "under_1cm": w.near_n, "least": w.least, "board_contacts": len(w.board_contacts)})
    assert len(out) == 1, f"{case} {key}: {len(out)} robots"
    return {"case": case, "key": key, "stop_cm": stop, "wall_s": round(time.time() - t, 1),
            "outcome": row["outcome"], "goals": row.get("goals")} | out[0]


def verdict(path):
    arms = {}
    for x in Path(path).read_text().splitlines():
        r = json.loads(x)
        name = r["case"] + (f" {r['key'][2]}" if r["case"] == "rooms" else
                            "" if r["case"] in ("net", "procthor") else f" {r['key']}")
        arms.setdefault((name, r["stop_cm"]), []).append(r)
    for (name, stop), rs in sorted(arms.items()):
        by = {k: [c for r in rs for c in r["contacts"] if c["kind"] == k] for k in KINDS}
        least = {}
        for k in KINDS:
            got = [r["least"][k] | {"key": r["key"]} for r in rs if r["least"][k]]
            if got:
                least[k] = min(got, key=lambda c: (c["gap_cm"], -c["deep_cm"]))
        print(f"{name} stop {stop:g}: missions {len(rs)}, with a contact {sum(bool(r['contacts']) for r in rs)};"
              f" contacts", {k: len(v) for k, v in by.items()},
              "steps already touching", {k: sum(r["in_contact_steps"][k] for r in rs) for k in ("turn", "drive")},
              "under 1 cm", {k: sum(r["under_1cm"][k] for r in rs) for k in KINDS},
              "boards", sum(r["board_contacts"] for r in rs))
        for k, c in least.items():
            print(f"    least {k}: {c['gap_cm']} cm (overlap {c['deep_cm']}) at ({c['x_m']}, {c['y_m']}) m,"
                  f" {c['heading_deg']} deg, t {c['t']}, key {c['key']}")
        goals = [r["goals"] for r in rs if r["outcome"] == "found" and r.get("goals") is not None]
        print(f"    outcomes {dict(Counter(r['outcome'] for r in rs))}; median goals of the found "
              f"{statistics.median(goals) if goals else None}; contacts by goal "
              f"{dict(Counter(c.get('goal') for cs in by.values() for c in cs))}")
        split = Counter((c["goal"], "+".join(sorted(c["touched"]))) for c in by["hop"] if "touched" in c)
        if split:
            print(f"    touched, by goal and the map's word: {dict(split)}")
        deep = max((c for cs in by.values() for c in cs), key=lambda c: c["deep_cm"], default=None)
        if deep:                      # `least` holds the first 0.0 cm pose, not the deepest
            print(f"    deepest contact: {deep}")
        for k in ("turn", "drive"):
            for c in by[k][:5]:
                print(f"    NEW {k} contact: {c}")


def main(argv):
    if argv[0] == "--verdict":
        return verdict(argv[1])
    opts = dict(a[2:].split("=") for a in argv if a.startswith("--"))
    out, cases, stop = [a for a in argv if not a.startswith("--")]
    only, again = opts.get("only"), None
    if "again" in opts:
        again = {json.dumps([r["case"], r["key"], r["stop_cm"]])
                 for r in map(json.loads, Path(opts["again"]).read_text().splitlines()) if r["contacts"]}
    done = set()
    if Path(out).exists():
        done = {json.dumps([r["case"], r["key"], r["stop_cm"]])
                for r in map(json.loads, Path(out).read_text().splitlines())}
    todo = [u for c in cases.split(",") for k in measure.keys(c)
            if (only is None or str(k[1] if isinstance(k, list) else k) in only.split(","))
            and (id_ := json.dumps(list(u := (c, k, float(stop))))) not in done
            and (again is None or id_ in again)]
    # A process of its own for each mission: MockRobot is patched for good in it.
    with Pool(int(opts.get("jobs", 2)), maxtasksperchild=1) as pool, open(out, "a") as f:
        for r in pool.imap_unordered(unit, todo, chunksize=1):
            f.write(json.dumps(r) + "\n")
            f.flush()


if __name__ == "__main__":
    main(sys.argv[1:])
