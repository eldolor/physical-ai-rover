# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.427: the third 5 cm group, measured through each test's own mission.

    python evaluations/remeasure-5cm-3427/measure.py OUT.jsonl CASE[,CASE...] STOP[:NAV] [--reps=N] [--jobs=2]
    python evaluations/remeasure-5cm-3427/measure.py --verdict OUT.jsonl

CASE: net rooms held low edge local metered coverage procthor. STOP is the
brain's stop distance in cm. NAV is the one `tests/felt_sweep.py`'s SlipNav
vets its driving with (the robot server's; hard-coded 20.0 there), used by
held and low only; it is STOP unless given.

One row per mission, each in a process of its own; rows already in OUT are not
run again. The stop distance is set as the default of `MissionRunner`'s own
argument, so every harness below it runs unedited.
"""
import inspect
import json
import logging
import math
import statistics
import sys
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "evaluations" / "goal-learn-396", ROOT / "evaluations" / "explore-365",
          ROOT / "evaluations" / "mat-stall-3230", ROOT):
    sys.path.insert(0, str(p))


def set_stop(brain_cm, nav_cm):
    from control.mission_runner import MissionRunner
    from robot.safety import SafetyController
    from tests import felt_sweep
    init = MissionRunner.__init__
    names = [n for n, p in inspect.signature(init).parameters.items()
             if p.default is not p.empty and p.kind is p.POSITIONAL_OR_KEYWORD]
    d = list(init.__defaults__)
    d[names.index("min_distance_cm")] = float(brain_cm)
    init.__defaults__ = tuple(d)
    felt_sweep.SafetyController = lambda robot, cm, **kw: SafetyController(robot, float(nav_cm), **kw)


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
            "metered": ["won", "lost"], "coverage": ["complex_house"]}[case]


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


def recorded(case, key):
    """The 20 cm row the test pins, or None."""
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
    case, key, stop, nav, rep = args
    logging.disable(logging.WARNING)
    set_stop(stop, nav)
    t = time.time()
    row = json.loads(json.dumps(run_case(case, key)))
    return {"case": case, "key": key, "stop_cm": stop, "nav_cm": nav, "rep": rep,
            "wall_s": round(time.time() - t, 1), "row": row}


PINNED = {"low": ("episodes", "episode_s", "hold_s", "returns", "felt_events", "free_m2",
                  "goals_reached", "ticks"),
          "metered": ("outcome", "ticks", "goals", "metres")}
PINNED["held"] = PINNED["low"] + ("held_events", "latencies")


def verdict(path):
    rows = [json.loads(x) for x in Path(path).read_text().splitlines()]
    arms = {}
    for r in rows:
        arms.setdefault((r["case"], r["stop_cm"], r["nav_cm"]), []).append(r)
    for (case, stop, nav), rs in sorted(arms.items()):
        head = f"{case} stop {stop:g} nav {nav:g}:"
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
    brain, _, nav = stop.partition(":")
    brain, nav = float(brain), float(nav or brain)
    done = set()
    if Path(out).exists():
        for x in Path(out).read_text().splitlines():
            r = json.loads(x)
            done.add(json.dumps([r["case"], r["key"], r["stop_cm"], r["nav_cm"], r["rep"]]))
    todo = [u for rep in range(int(opts.get("reps", 1))) for c in cases.split(",") for k in keys(c)
            if json.dumps(list(u := (c, k, brain, nav, rep))) not in done]
    with Pool(int(opts.get("jobs", 2)), maxtasksperchild=1) as pool, open(out, "a") as f:
        for r in pool.imap_unordered(unit, todo):
            f.write(json.dumps(r) + "\n")
            f.flush()


if __name__ == "__main__":
    main(sys.argv[1:])
