# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.427: the third 5 cm group, measured through each test's own mission.

    python evaluations/remeasure-5cm-3427/measure.py OUT.jsonl CASE[,CASE...] STOP[:NAV[:LEAVE]] [--reps=N] [--jobs=2]
        [--only=KEY,KEY...] [--pivots=off] [--small=off]
    python evaluations/remeasure-5cm-3427/measure.py --verdict OUT.jsonl

CASE: net rooms held low edge local metered coverage procthor disc band; edge20 and low24,
run after the misses to explain them, are the whole sweeps `edge` and `low` each
take one or two missions of. STOP is the
brain's stop distance in cm. NAV is the one `tests/felt_sweep.py`'s SlipNav
vets its driving with (the robot server's; hard-coded 20.0 there), used by
held and low only; it is STOP unless given. LEAVE (a diagnosis, never a bar's
arm) is the stop distance explore's goal clearance alone is computed from
(`brain.explore.leave_clearance_m`): 5:5:20 is the 5 cm robot sent only to the
goals a 20 cm one may stand at.

--only: these keys alone (a house's index). --pivots=off is the other diagnosis:
3.19's pivot guard answers "clear" to every turn, so a turn refused beside a wall
is made. Its rows have "pivots": "off" and go in a file of their own. So do those
of --small=off: 3.173's small-room goal stays off. In a survey (held, low, edge) LEAVE=20
turns that goal on too, and this tells the two apart.

One row per mission, the small cases' each in a process of its own; rows already in OUT are not
run again. The stop distance is set as the default of `MissionRunner`'s own
argument, so every harness below it runs unedited.
"""
import json
import logging
import math
import statistics
import sys
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# goal-learn-396 last, so first on the path: explore-365 has a train.py too.
for p in (ROOT / "evaluations" / "explore-365", ROOT / "evaluations" / "mat-stall-3230", ROOT,
          ROOT / "evaluations" / "goal-learn-396"):
    sys.path.insert(0, str(p))


def keys(case):
    from sim.maps.procthor import usable
    u = usable()
    if case == "net":
        return u[0:100] + u[200:300]
    if case == "procthor":
        return u[0:100]
    if case == "rooms":
        import train as T
        return [[s, h, mode] for mode in ("R", "U") for s, h in T.select_houses()]
    return {"held": [0, 10], "low": [11, 4], "edge": ["off", "on"], "local": [0],
            "edge20": [[k, g] for k in range(20) for g in ("off", "on")],
            "low24": [[r["house"], r["seed"]] for r in _load("mat-stall-3230/b4-steps-inf.json")["rows"]],
            "metered": ["won", "lost"], "coverage": ["complex_house"],
            "disc": [2.5], "band": ["on", "off"]}[case]


def _load(path):
    return json.loads((ROOT / "evaluations" / path).read_text())


def _module(path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(Path(path).stem + "_3427", ROOT / "evaluations" / path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_case(case, key):
    if case == "net":
        from harness import run_house
        from brain.goal_policy import NetGoalPolicy
        return run_house(key, policy=NetGoalPolicy.load())
    if case == "disc":
        from tests.approach_sweep import mission
        rows = [r for r in recorded_a3() if r["speed"] == key]
        r = rows[0]
        return mission((r["house"], r["x"], r["y"], r["heading"], r["target"], key, "verbs", 0))
    if case == "band":
        from robot.safety import SafetyController
        from tests import test_inventory_precision_3167 as t
        if key == "off":
            SafetyController.floor_clearance = lambda self, *a, **k: (None, "no_floor_band")
        return {"outcome": "16 ticks", "steps": t._mission_one(16)}
    if case == "procthor":
        from tests.procthor_sweep import run_house
        return run_house(key)
    if case == "rooms":
        import train as T
        r = T.mission(key[0], key[1], key[2], "wired")
        return {k: r.get(k) for k in ("outcome", "capped", "goals", "metres", "ticks", "target")}
    if case in ("held", "low"):
        import held_baseline
        rec = recorded(case, key)
        args = (rec["house"], rec["x"], rec["y"], rec["heading"], rec["seed"], math.inf)
        return held_baseline.mission(args + ((True,) if case == "held" else ()))
    if case == "edge":
        from brain import inventory as inv
        mod = _module("phantom-landmark-3204/sweep.py")
        return mod.mission(0, False, edge=inv.EDGE_GAP_M if key == "on" else None)
    if case == "edge20":
        from brain import inventory as inv
        r = _module("phantom-landmark-3204/sweep.py").mission(
            key[0], False, edge=inv.EDGE_GAP_M if key[1] == "on" else None)
        far = [c for c in r["carried"] if c["off_m"] > inv.MERGE_M]
        return {k: r[k] for k in ("outcome", "recall", "seen")} | {"phantoms": len(far), "true": len(r["carried"]) - len(far)}
    if case == "low24":
        import held_baseline
        rec = next(r for r in _load("mat-stall-3230/b4-steps-inf.json")["rows"]
                   if [r["house"], r["seed"]] == key)
        r = held_baseline.mission((rec["house"], rec["x"], rec["y"], rec["heading"], rec["seed"], math.inf))
        return {k: r[k] for k in ("outcome", "free_m2", "rooms", "goals_reached", "hold_s")} | {
            "free_m2_at_20": rec["free_m2"]}
    if case == "local":
        from tests import test_local_arrival as t
        runner, grid, tier, _, identity, cloud = t._blind_mission(async_cloud=True)
        return {"outcome": runner.status()["outcome"], "distance_m": round(t._target_distance_m(grid), 3),
                "identity_asked": identity.asked, "guarded": tier.stats.guarded,
                "close_ins": runner.agent.close_ins, "sim_s": round(grid.sim_time, 2)}
    if case == "metered":
        import threading
        from sim.maps.procthor import TARGET
        from tests import test_metered_nav as t
        from tests.planner_sweep import run

        class Patch:
            setattr = staticmethod(setattr)
        held = t._race(Patch, end_wins=key == "won")
        row = run("procthor:val:36", TARGET, "R")
        for th in held:
            threading.Thread.start(th)
            th.join(10)
        return {k: row[k] for k in t.KEYS} | {"late_ends": len(held)}
    if case == "coverage":
        from brain.mission_report import map_coverage
        from tests import test_mission_ends as t
        from tests.demo_explore import reachable_cells
        grid = t.build_world(key)
        robot, world = t.MockRobot(grid, render=False), t.MockWorld(grid)
        runner = t.MissionRunner(robot, target_object="purple elephant", policy="explore",
                                 navigator=t.FakeNav(robot), world=world, mission_time_limit_s=600,
                                 clock=lambda: grid.sim_time, idle=robot.pass_time)
        runner.start()
        s = t._drive(runner, max_ticks=20000)
        m = world.get_map()
        # Amendment 1: the truth floods from the START pose; the end pose's
        # count says whether the test's old way could have measured it.
        reach = len(reachable_cells(grid))
        start = t.build_world(key)
        return {"outcome": s["outcome"], "estimate": map_coverage(m)["coverage"],
                "truth": round(t._truth_coverage(m, start), 4), "reported": s["report"]["coverage"],
                "reachable_from_start": len(reachable_cells(start)), "reachable_from_end": reach,
                "goals": s.get("explore", {}).get("goals_sent"), "sim_s": round(grid.sim_time, 1)}
    raise SystemExit(f"unknown case {case}")


def recorded_a3():
    from tests.test_disc_movers import _record
    return [r for r in _record()["rows"] if r["drive"] == "verbs" and r["house"] == "scaled_house"]


def recorded(case, key):
    """The 20 cm row the test pins, or None."""
    if case == "disc":
        return next(r for r in recorded_a3() if r["speed"] == key)
    if case in ("held", "low"):
        name = {"held": "c-held.json", "low": "b4-steps-inf.json"}[case]
        return next(r for r in _load(f"mat-stall-3230/{name}")["rows"]
                    if r["house"] == "scaled_house" and r["seed"] == key)
    if case == "edge":
        name = {"off": "dev-clean.jsonl", "on": "B/tune-clean-edge1.0.jsonl"}[key]
        path = ROOT / "evaluations" / "phantom-landmark-3204" / name
        return json.loads(path.read_text().splitlines()[0])
    if case == "metered":
        return {"outcome": "found", "ticks": 60, "goals": 15, "metres": 37.81}
    return None


def unit(args):
    case, key, stop, nav, leave, rep, off = args
    logging.disable(logging.WARNING)
    from tests.stop_distance import set_stop
    set_stop(setattr, stop, nav, leave)
    if "small" in off:
        import brain.explore
        brain.explore.SMALL_ROOMS = False
    if "pivots" in off:
        from robot.safety import SafetyController
        SafetyController.pivot_scale = lambda self, *a, **k: (1.0, None)
        SafetyController.pivot_blocked = lambda self, *a, **k: None
    t = time.time()
    row = json.loads(json.dumps(run_case(case, key)))
    return {"case": case, "key": key, "stop_cm": stop, "nav_cm": nav, "leave_cm": leave, "rep": rep,
            "wall_s": round(time.time() - t, 1), "row": row} | dict.fromkeys(off, "off")


PINNED = {"low": ("episodes", "episode_s", "hold_s", "returns", "felt_events", "free_m2",
                  "goals_reached", "ticks"),
          "metered": ("outcome", "ticks", "goals", "metres")}
PINNED["held"] = PINNED["low"] + ("held_events", "latencies")


def verdict(path):
    rows = [json.loads(x) for x in Path(path).read_text().splitlines()]
    arms = {}
    for r in rows:
        arms.setdefault((r["case"], r["stop_cm"], r["nav_cm"], r["leave_cm"] or 0), []).append(r)
    for (case, stop, nav, leave), rs in sorted(arms.items()):
        head = f"{case} stop {stop:g} nav {nav:g}" + (f" goals {leave:g}:" if leave else ":")
        if case in ("net", "procthor", "rooms"):
            for mode in (("R", "U") if case == "rooms" else (None,)):
                m = [r for r in rs if mode is None or r["key"][2] == mode]
                bad = [r["key"] for r in m if r["row"]["outcome"] in ("exception", "running", None)
                       or r["row"].get("capped")]
                found = [r for r in m if r["row"]["outcome"] == "found"]
                miss = [(r["key"], r["row"]["outcome"]) for r in m if r["row"]["outcome"] != "found"]
                goals = [r["row"]["goals"] for r in found]
                print(head, mode or "", f"n {len(m)} not clean {bad} found {len(found)} median goals "
                      f"{statistics.median(goals)} mean {statistics.mean(goals):.2f} missed {miss}")
            continue
        if case in ("edge20", "low24"):
            for arm in (("off", "on") if case == "edge20" else (None,)):
                m = [r["row"] for r in rs if arm is None or r["key"][1] == arm]
                print(head, arm or "", f"n {len(m)}", {k: round(statistics.mean(r[k] for r in m), 4)
                      for k, v in m[0].items() if not isinstance(v, str)},
                      "not exhausted", sum(r["outcome"] != "exhausted" for r in m))
            continue
        for key in sorted({json.dumps(r["key"]) for r in rs}):
            m = [r for r in rs if json.dumps(r["key"]) == key]
            texts = {json.dumps(r["row"], sort_keys=True) for r in m}
            rec = recorded(case, json.loads(key))
            same = "-"
            if rec is not None:
                diff = [k for k in PINNED.get(case, rec) if m[0]["row"][k] != rec[k]]
                same = "equal" if not diff else f"differs in {diff}"
            row = dict(m[0]["row"])
            if case == "edge":
                row = {k: row[k] for k in ("outcome", "recall", "seen", "unplaced", "observations")} | {
                    "carried": len(row["carried"]),
                    "phantoms": [(c["label"], c["off_m"]) for c in row["carried"] if c["off_m"] > 0.5]}
            print(head, key, f"runs {len(m)} distinct {len(texts)} recorded row: {same}\n    {json.dumps(row)}")


def main(argv):
    if argv[0] == "--verdict":
        return verdict(argv[1])
    opts = dict(a[2:].split("=") for a in argv if a.startswith("--"))
    out, cases, stop = [a for a in argv if not a.startswith("--")]
    arm = [float(x) for x in stop.split(":")]
    brain, nav, leave = arm[0], (arm + arm[:1])[1], (arm + [None] * 2)[2]
    done = set()
    if Path(out).exists():
        for x in Path(out).read_text().splitlines():
            r = json.loads(x)
            done.add(json.dumps([r["case"], r["key"], r["stop_cm"], r["nav_cm"], r["leave_cm"], r["rep"]]))
    off, only = [k for k in ("pivots", "small") if opts.get(k) == "off"], opts.get("only")
    keep = lambda k: only is None or str(k[1] if isinstance(k, list) else k) in only.split(",")
    todo = [u + (off,) for rep in range(int(opts.get("reps", 1))) for c in cases.split(",") for k in keys(c)
            if keep(k) and json.dumps(list(u := (c, k, brain, nav, leave, rep))) not in done]
    # A process of its own for each small case; the sweeps' houses share one ten at a time.
    each = 10 if set(cases.split(",")) <= {"net", "rooms", "procthor", "edge20", "low24"} else 1
    with Pool(int(opts.get("jobs", 2)), maxtasksperchild=each) as pool, open(out, "a") as f:
        for r in pool.imap_unordered(unit, todo):
            f.write(json.dumps(r) + "\n")
            f.flush()


if __name__ == "__main__":
    main(sys.argv[1:])
