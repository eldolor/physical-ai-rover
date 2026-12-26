# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/memory-moved-3175/sweep.py -- 3.175.A: a find whose target moved
between missions on a saved map, in process (`tests/dock_sweep.py`'s way: the
simulator's clock, `InflatedNav`, the frame's detections). The criteria A1-A7
are in `docs/plans/ros-alignment/3.175-memory-when-things-move.md`.

Each trial is one target, one move (another room, within its room, or gone)
and five missions on a real chain: an `InventoryStore` directory of its own and
one saved map's `frame_id` on every pose, so a mission seeds from the head of
the chain and saves its report as the live brain does. Since 3.175.B (amendment
B0) each mission of the chain also starts from the map the previous one ended
with, as the car reloads its saved map; `seed` and `cold` start from nothing.

    python tools/desktop_lock.py shared --why "3.175.A sweep" -- \\
        python evaluations/memory-moved-3175/sweep.py run ROWS.jsonl WORKDIR [WORKERS]
    python evaluations/memory-moved-3175/sweep.py score ROWS.jsonl

3.175.J: each trial has a time between missions (`gap_s()`), and each mission
a wall clock (`MissionRunner.report_wall_clock`) that starts where the last
one ended plus the gap. `run ... --fade` turns the inventory's fade on with
the simulator's placeholders (`SIM_PLACEHOLDER_HALF_LIFE_S`), which only
`plan/3.175-j-fade`'s inventory has (the fade was not shipped);
`score-j ROWS.jsonl CONTROL.jsonl` scores J1-J5 against the control.
"""

import json
import math
import random
import statistics
import sys
import zlib
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

HOUSES = ("complex_house", "scaled_house", "home_first_floor")
ONLY = {"scaled_house": ("red backpack",), "home_first_floor": ("red backpack",)}
FRAME = "map-3175"
LIMIT_S = 1200.0
CELL = 0.30
FOUND_M = 0.9              # 3.80.G2: a find within this of the target is right
SAME_ROOM_MIN = 5          # cells: a move within the room is at least 1.5 m
RECALL_NEAR_M = 1.0        # A3: a recall this close to the old place is to it
TICK_CAP = 20000
MISSIONS = ("seed", "fresh", "stale", "after", "cold")
# 3.175.J: the time between missions, one per trial (`gap_s`), and the wall
# clock a chain starts at (any fixed epoch time: only differences count).
GAPS_S = (3600.0, 86400.0, 604800.0)       # 1 hour, 1 day, 1 week
T0 = 1_800_000_000.0


def targets(grid, house):
    """One-cell objects whose name no other label contains (the found rule's
    substring match would take that other object for the target)."""
    labels = list(grid.objects.values())
    one = [n for n in set(labels) if labels.count(n) == 1]
    ok = [n for n in one if not any(n in other and other != n for other in set(labels))]
    return sorted(n for n in ok if n in ONLY.get(house, ok))


def floor_from(grid, start):
    """True floor reachable from `start`, past nothing solid."""
    from sim.grid_world import CELL_WALL
    seen, q = {start}, deque([start])
    while q:
        c = q.popleft()
        for n in ((c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)):
            if n not in seen and grid._cell(*n) != CELL_WALL and n not in grid.objects:
                seen.add(n)
                q.append(n)
    return seen


def open_cells(grid, floor):
    """Floor whose eight neighbours are floor too: an object put there blocks
    no passage, and `move_object` takes it (not by the robot)."""
    dock = (grid.robot_x, grid.robot_y)
    return sorted(c for c in floor
                  if all((c[0] + dx, c[1] + dy) in floor for dx in (-1, 0, 1) for dy in (-1, 0, 1))
                  and math.dist(c, dock) > 3)


def trials():
    from sim.maps import build_world
    out = []
    for house in HOUSES:
        grid = build_world(house)
        floor = floor_from(grid, (grid.robot_x, grid.robot_y))
        cells = open_cells(grid, floor)
        for t in targets(grid, house):
            p0 = next(c for c, n in grid.objects.items() if n == t)
            room = grid.room_at(*p0)
            rng = random.Random(zlib.crc32(f"{house}:{t}".encode()))
            by_room = {}
            for c in cells:
                by_room.setdefault(grid.room_at(*c), []).append(c)
            others = sorted(r for r in by_room if r not in (room, "unknown"))
            for r in rng.sample(others, min(2, len(others))):
                out.append({"house": house, "target": t, "p0": p0, "move": "room",
                            "p1": rng.choice(by_room[r]), "to_room": r})
            same = [c for c in by_room.get(room, ()) if math.dist(c, p0) >= SAME_ROOM_MIN]
            if same:
                out.append({"house": house, "target": t, "p0": p0, "move": "within",
                            "p1": rng.choice(same), "to_room": room})
            out.append({"house": house, "target": t, "p0": p0, "move": "gone", "p1": None,
                        "to_room": None})
    for i, tr in enumerate(out):
        tr["id"] = f"{tr['house']}:{tr['target']}:{tr['move']}:{i}"
    return out


def trials_hash():
    """3.175.B amendment B0: the trial list both arms run, as 16 hex digits
    (ids, P0 and P1), so a test can pin that B-dev and B-fix ran the same."""
    import hashlib
    rows = [[t["id"], list(t["p0"]), t["p1"] and list(t["p1"])] for t in trials()]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]


def gap_s(trial_id):
    """3.175.J: the trial's time between missions, in seconds: one of
    `GAPS_S` by the trial id's crc32, before `fresh`, `stale` and `after`."""
    return GAPS_S[zlib.crc32(trial_id.encode()) % len(GAPS_S)]


def gaps_hash():
    """3.175.J: the gap of every trial, as 16 hex digits, so a test pins it."""
    import hashlib
    rows = [[t["id"], gap_s(t["id"])] for t in trials()]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]


def _faded(row, saved_t, now):
    """3.175.J: a saved row's belief at `now`, by the inventory's own
    `belief_from` (a tree without it: unchanged)."""
    import brain.inventory as inventory
    fn = getattr(inventory, "belief_from", None)
    b = float(row["belief"])
    return b if fn is None else fn(b, str(row["label"]).strip().lower(), saved_t, now)


def mission(trial, where, store_dir, name, cells=None, start_t=T0):
    """One find from the house's dock with the target at `where` (a cell, or
    None: gone), on the chain in `store_dir`, starting from the map `cells`
    (3.175.B amendment B0: the previous mission's; None, unknown), its wall
    clock starting at `start_t` (3.175.J). Returns (the row, the map the
    mission ended with)."""
    import logging
    logging.disable(logging.WARNING)
    from brain.inventory import REPORT_BELIEF
    from control.inventory_store import InventoryStore
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from tests.dock_sweep import inflated_nav_class

    class SavedMap(MockWorld):
        def get_pose(self):
            p = super().get_pose()
            return dict(p, frame_id=FRAME) if p.get("usable") else p

    grid = build_world(trial["house"])
    p0 = tuple(trial["p0"])
    if where is None:
        objs = dict(grid.objects)
        objs.pop(p0)
        grid.objects = objs
    elif tuple(where) != p0:
        grid.move_object(p0, tuple(where))
    contacts = []
    record = grid._record

    def counted(event):
        if event.startswith("BLOCKED"):
            contacts.append(event)
        record(event)
    grid._record = counted
    world = SavedMap(grid)
    if cells is not None:
        world._cells = list(cells)
    robot = MockRobot(grid, render=False, exact_verbs=True)
    store = InventoryStore(str(store_dir))
    runner = MissionRunner(robot, policy="explore", navigator=inflated_nav_class()(robot),
                           world=world, target_object=trial["target"],
                           mission_time_limit_s=LIMIT_S, clock=lambda: grid.sim_time,
                           idle=robot.pass_time, return_to_dock=False)
    runner.inventory_prior = store.latest_for
    # 3.175.J: the wall clock the report is stamped with and faded to.
    runner.report_wall_clock = lambda: start_t + grid.sim_time
    old = ((p0[0] + 0.5) * CELL, (p0[1] + 0.5) * CELL)
    # 3.175.J (J1): the prior report's best row for the target at P0, saved
    # and faded to this mission's start, and what the inventory carried.
    prior = store.latest_for(FRAME) or {}
    p0_rows = [d for key in ("reported", "candidates") for d in prior.get(key) or []
               if runner.memory.names_target(d["label"])
               and math.dist((d["x_m"], d["y_m"]), old) <= RECALL_NEAR_M]
    best = max(p0_rows, key=lambda d: _faded(d, prior.get("t"), start_t), default=None)
    p0_saved = None if best is None else float(best["belief"])
    p0_expected = None if best is None else _faded(best, prior.get("t"), start_t)
    seeded = {}
    inv, seed = runner.inventory, runner.inventory.seed

    def seed_and_read(*a, **k):
        n = seed(*a, **k)
        seeded["p0"] = max((lm.belief for lm in inv.landmarks
                            if lm.carried and runner.memory.names_target(lm.label)
                            and math.dist((lm.x, lm.y), old) <= RECALL_NEAR_M), default=None)
        return n
    inv.seed = seed_and_read
    runner.inventory_sink = lambda report: store.save(f"{name}-{trial['id']}".replace(":", "_").replace(" ", "_"), report)
    runner.start()
    agent, events = runner.agent, []
    note = agent._event

    def kept(name, pose=None, **fields):
        # Explore keeps its last MAX_EVENTS only; this list keeps them all,
        # and names the carried place each recall goal was sent for.
        rec = {"event": name, **fields}
        if name == "goal_sent" and fields.get("kind") == "recall" and agent.recall:
            rec["place"] = list(agent.recall[0])
        events.append(rec)
        note(name, pose, **fields)
    agent._event = kept
    ticks = 0
    while runner.tick() and ticks < TICK_CAP:
        ticks += 1
    s = runner.status()
    goals = [e for e in events if e["event"] == "goal_sent"]
    queued = [p for e in events if e["event"] == "recall_set" for p in e.get("places") or []]
    # A recall acted on: a goal sent for a carried place, or a place close
    # enough to be faced where the robot stood (`here`).
    acted = [e["place"] for e in goals if e.get("kind") == "recall" and "place" in e]
    acted += [e["at"] for e in events if e["event"] == "recall" and e.get("here")]
    first_queued = next((e.get("places") or [] for e in events if e["event"] == "recall_set"), [])
    target_m = None
    if where is not None:
        target_m = math.dist((grid.x, grid.y), (where[0] + 0.5, where[1] + 0.5)) * CELL
    try:                                   # 3.175.I's measures, on a tree that has them (JI)
        from brain.inventory import RECALL_SKIP, not_reached_cost
    except ImportError:
        RECALL_SKIP = not_reached_cost = None
    i_rows = [d for key in ("reported", "candidates")
              for d in (runner.inventory_report() or {}).get(key) or []]
    i_fields = {} if not_reached_cost is None else {
        "not_reached": sum(lm._not_reached for lm in runner.inventory.landmarks),
        "p0_recallable": any(d["belief"] >= REPORT_BELIEF and runner.memory.names_target(d["label"])
                             and math.dist((d["x_m"], d["y_m"]), old) <= RECALL_NEAR_M
                             and not_reached_cost(d.get("history")) < RECALL_SKIP
                             for d in i_rows)}
    return {"carried_map": cells is not None, "trial": trial["id"], "house": trial["house"], "target": trial["target"],
            "move": trial["move"], "mission": name, "outcome": s["outcome"],
            "end_reason": (s.get("end_reason") or "")[:160], "search_s": round(grid.sim_time, 1),
            "ticks": ticks, "capped": ticks >= TICK_CAP,
            "target_m": None if target_m is None else round(target_m, 2),
            "wrong_found": s["outcome"] == "found" and (target_m is None or target_m > FOUND_M),
            "first_goal": goals[0]["kind"] if goals else None,
            "recall_goals": sum(g["kind"] == "recall" for g in goals),
            "queued": queued, "acted": acted,
            "recalled_old": any(math.dist(p, old) <= RECALL_NEAR_M for p in acted),
            "contacts": sum(c.startswith("BLOCKED at") for c in contacts),
            "blocked_turning": sum(c.startswith("BLOCKED turning") for c in contacts),
            "goals": len(goals),
            # 3.175.F: whether the target's landmark at P0 ends this mission
            # reportable (its F-risk measure; F's own abort_misses field is
            # in rows-f.jsonl only, its rule not shipped).
            "p0_reported": any(lm.belief >= REPORT_BELIEF and runner.memory.names_target(lm.label)
                               and math.dist((lm.x, lm.y), old) <= RECALL_NEAR_M
                               for lm in runner.inventory.landmarks),
            # 3.175.J: the time before this mission, its wall-clock start, the
            # fade's switch, the P0 row saved, faded (expected) and carried,
            # and the first recall list (J1).
            "gap_s": None, "start_t": round(start_t, 3),
            "fade": bool(getattr(__import__("brain.inventory").inventory, "FADE_HALF_LIFE_S", None)),
            "p0_saved": p0_saved,
            "p0_expected": None if p0_expected is None else round(p0_expected, 6),
            "p0_seeded": None if seeded.get("p0") is None else round(seeded["p0"], 6),
            "first_queued": first_queued, **i_fields}, list(world._cells)


def run_trial(args):
    trial, work, fade = (list(args) + [False])[:3]
    import brain.inventory as inventory
    if fade:                               # 3.175.J: the placeholders, this worker only
        if not hasattr(inventory, "SIM_PLACEHOLDER_HALF_LIFE_S"):
            raise SystemExit("--fade needs plan/3.175-j-fade's brain/inventory.py (not shipped)")
        inventory.FADE_HALF_LIFE_S = dict(inventory.SIM_PLACEHOLDER_HALF_LIFE_S)
    gap = gap_s(trial["id"])
    d = Path(work) / trial["id"].replace(":", "_").replace(" ", "_")
    chain, cold = d / "chain", d / "cold"
    for p in (chain, cold):
        p.mkdir(parents=True, exist_ok=True)
        for f in p.glob("*.json"):
            f.unlink()                    # a re-run trial starts from an empty store
    p0, p1 = trial["p0"], trial["p1"]
    rows, cells, t = [], None, T0
    for name, where in (("seed", p0), ("fresh", p0), ("stale", p1), ("after", p1)):
        if name != "seed":
            t += rows[-1]["search_s"] + gap                    # 3.175.J: time between missions
        row, cells = mission(trial, where, chain, name, cells, start_t=t)    # B0: the map carried
        row["gap_s"] = None if name == "seed" else gap
        rows.append(row)
    if trial["move"] != "gone":
        rows.append(mission(trial, p1, cold, "cold")[0])
    return rows


def run(out, work, workers, fade=False):
    import multiprocessing as mp
    done = set()
    if Path(out).exists():
        rows = [json.loads(line) for line in open(out)]
        have = {}
        for r in rows:
            if r.get("carried_map") is not None:     # review: never resume over A's rows
                have.setdefault(r["trial"], set()).add(r["mission"])
        done = {t for t, ms in have.items()
                if {"seed", "fresh", "stale", "after"} <= ms and ("cold" in ms or ":gone:" in t)}
    todo = [(t, work, fade) for t in trials() if t["id"] not in done]
    print(f"{len(todo)} trials to run", flush=True)
    with mp.Pool(workers) as pool, open(out, "a") as f:
        for rows in pool.imap_unordered(run_trial, todo):
            for r in rows:
                f.write(json.dumps(r) + "\n")
            f.flush()
            print(rows[0]["trial"], [(r["mission"], r["outcome"], r["search_s"]) for r in rows], flush=True)


def _pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(math.ceil(q * len(xs))) - 1)] if xs else None


def score(path):
    rows = [json.loads(line) for line in open(path)]
    by = {}
    for r in rows:
        by.setdefault(r["trial"], {})[r["mission"]] = r      # a re-run trial: its last rows
    full = {k: v for k, v in by.items()
            if {"seed", "fresh", "stale", "after"} <= set(v) and ("cold" in v or ":gone:" in k)}
    moved = [v for v in full.values() if v["stale"]["move"] != "gone" and "cold" in v]
    gone = [v for v in full.values() if v["stale"]["move"] == "gone"]
    f = lambda vs, m: sum(v[m]["outcome"] == "found" for v in vs)  # noqa: E731
    med = lambda vs, m: statistics.median(v[m]["search_s"] for v in vs) if vs else None  # noqa: E731
    out = {"trials": len(full), "moved": len(moved), "gone": len(gone)}
    out["A1"] = {"stale_found": f(moved, "stale"), "cold_found": f(moved, "cold"),
                 "met": f(moved, "stale") >= f(moved, "cold") - 1}
    cost = [v["stale"]["search_s"] - v["cold"]["search_s"] for v in moved]
    out["A2"] = {"median_s": statistics.median(cost) if cost else None, "p90_s": _pct(cost, 0.9),
                 "met": bool(cost) and statistics.median(cost) <= 60 and _pct(cost, 0.9) <= 180}
    again = [v["after"]["trial"] for v in full.values() if v["after"]["recalled_old"]]
    out["A3"] = {"recalled_old_again": len(again), "of": len(full), "trials": again, "met": not again}
    out["A4"] = {"after_found": f(moved, "after"), "cold_found": f(moved, "cold"),
                 "after_median_s": med(moved, "after"), "cold_median_s": med(moved, "cold"),
                 "met": bool(moved) and f(moved, "after") >= f(moved, "cold")
                 and med(moved, "after") <= med(moved, "cold")}
    seeded = [v for v in full.values() if v["seed"]["outcome"] == "found"]
    first = sum(v["fresh"]["first_goal"] == "recall" for v in seeded)
    vs = list(full.values())
    out["A5"] = {"fresh_found": f(vs, "fresh"), "seed_found": f(vs, "seed"),
                 "first_recall": first, "of_seed_found": len(seeded),
                 "fresh_median_s": med(vs, "fresh"), "seed_median_s": med(vs, "seed"),
                 "met": bool(vs) and f(vs, "fresh") >= f(vs, "seed")
                 and first >= 0.95 * len(seeded) and med(vs, "fresh") <= 0.5 * med(vs, "seed")}
    out["A6"] = {"found_when_gone": sum(v[m]["outcome"] == "found" for v in gone for m in ("stale", "after")),
                 "met": all(v[m]["outcome"] != "found" for v in gone for m in ("stale", "after"))}
    out["A7"] = {"wrong_found": sum(r["wrong_found"] for r in rows),
                 "contacts": sum(r["contacts"] for r in rows), "capped": sum(r["capped"] for r in rows),
                 "met": not any(r["wrong_found"] or r["contacts"] for r in rows)}
    print(json.dumps(out, indent=1))
    return out


def _full(path):
    by = {}
    for r in (json.loads(line) for line in open(path)):
        by.setdefault(r["trial"], {})[r["mission"]] = r
    return {k: v for k, v in by.items()
            if {"seed", "fresh", "stale", "after"} <= set(v) and ("cold" in v or ":gone:" in k)}


def j1(path):
    """3.175.J's J1 over one arm's rows: every chained mission with a P0 row
    carried what the fade says (within 0.001; both under the carry bar
    counts), and none whose faded belief is under `REPORT_BELIEF` queued a
    recall within `RECALL_NEAR_M` of P0 at seeding (amendment J1a: the list
    explore is handed once, at the seed)."""
    from brain.inventory import CARRY_MIN_BELIEF, REPORT_BELIEF
    p0_of = {t["id"]: t["p0"] for t in trials()}
    rows, bad, later = 0, [], []
    for v in _full(path).values():
        for m in ("fresh", "stale", "after"):
            r = v[m]
            if r["p0_expected"] is None:
                continue
            rows += 1
            e, got = r["p0_expected"], r["p0_seeded"]
            same = (got is None and e < CARRY_MIN_BELIEF) or (got is not None and abs(got - e) <= 0.001)
            p0 = p0_of[r["trial"]]
            here = ((p0[0] + 0.5) * CELL, (p0[1] + 0.5) * CELL)
            queued = any(math.dist(q, here) <= RECALL_NEAR_M for q in r["first_queued"])
            if not same or (e < REPORT_BELIEF and queued):
                bad.append((r["trial"], m, e, got, queued))
            if e < REPORT_BELIEF and r["recalled_old"]:
                later.append((r["trial"], m))
    # Amendment J1a: a later recall near P0 is a look-again at this mission's
    # own sighting (3.192.B), not memory; counted as context only.
    return {"rows": rows, "bad": bad, "met": rows > 0 and not bad, "context_later_recall": later}


def score_j(path, control):
    """3.175.J: J1-J5 for an arm's rows against the control's (C)."""
    for p, want in ((path, None), (control, False)):
        # Bug pass: a resumed run under the other switch would mix arms.
        fades = {json.loads(line).get("fade") for line in open(p)}
        assert len(fades) == 1 and (want is None or fades == {want}), (p, fades)
    s, c = score(path), score(control)
    out = {"J1": j1(path)}
    out["J2"] = {"A3": s["A3"]["recalled_old_again"], "control": c["A3"]["recalled_old_again"],
                 "met": s["A3"]["recalled_old_again"] <= 5}
    out["J3"] = {"fresh_found": s["A5"]["fresh_found"], "control": c["A5"]["fresh_found"],
                 "fresh_median_s": s["A5"]["fresh_median_s"], "control_median_s": c["A5"]["fresh_median_s"],
                 "met": s["A5"]["fresh_found"] >= c["A5"]["fresh_found"] - 2
                 and s["A5"]["fresh_median_s"] <= c["A5"]["fresh_median_s"] + 60}
    out["J4"] = {"stale_found": s["A1"]["stale_found"], "control_stale": c["A1"]["stale_found"],
                 "after_found": s["A4"]["after_found"], "control_after": c["A4"]["after_found"],
                 "p90_s": s["A2"]["p90_s"], "control_p90_s": c["A2"]["p90_s"],
                 "met": s["A1"]["stale_found"] >= c["A1"]["stale_found"]
                 and s["A4"]["after_found"] >= c["A4"]["after_found"]
                 and s["A2"]["p90_s"] <= c["A2"]["p90_s"]}
    out["J5"] = {"A6": s["A6"]["found_when_gone"], "wrong_found": s["A7"]["wrong_found"],
                 "contacts": s["A7"]["contacts"], "met": s["A6"]["met"] and s["A7"]["met"]}
    full = _full(path)
    seeded = [v for v in full.values() if v["seed"]["outcome"] == "found"]
    if seeded and "not_reached" in seeded[0]["fresh"]:      # JI: I3 against C
        risk = [v for v in seeded if v["fresh"]["not_reached"] and not v["fresh"]["p0_recallable"]]
        out["I3"] = {"risk": len(risk), "of": len(seeded), "met": len(risk) <= 5}
    print(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "run":
        fade = "--fade" in a
        a = [x for x in a if x != "--fade"]
        run(a[1], a[2], int(a[3]) if len(a) > 3 else 4, fade=fade)
    elif a and a[0] == "score-j":
        score_j(a[1], a[2])
    elif a and a[0] == "score":
        score(a[1])
    elif a and a[0] == "trials":
        for t in trials():
            print(t["id"], t["p0"], t["p1"], t["to_room"])
    else:
        sys.exit(__doc__)
