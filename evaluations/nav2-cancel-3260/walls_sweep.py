# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.D D1, D3, D4: wall clamps with the turn passing, in process.

    python evaluations/nav2-cancel-3260/walls_sweep.py <rule> C P   # rule: 3.260 | 3.260.D
    python evaluations/nav2-cancel-3260/walls_sweep.py judge

3.252's harness (`evaluations/near-field-3252/sweep.py`: 3.237's 11 houses x
5 starts, survey, low things scattered, the floor band on, ground-truth
coverage and contacts; its `LidarNav` is `tests/drop_sweep.py`'s VettedNav
planning over what the lidar sees) through MissionRunner -> explore ->
`robot/safety.py` -> MockRobot, arms C (clean depth) and P
(`SIM_DEPTH_PHANTOM=0.6`). The nav keeps the robot server's veto run as
`refuse()` keeps it, under `rule`:

* "3.260": `counts_3260` (a halted twist, or a translation zeroed at a
  confirmed drop edge) -- the code before 3.260.D, frozen here;
* "3.260.D": the server's `VetoRun.refused` -- the picked wall rule.

Per goal, every candidate of the plan's D1 is shadowed tick by tick as
explore's `_vetoed_stall` reads a run (a counted run of `VETO_STALL_S` with
less than `STALL_M` of progress): G0 / G3 / G7 (a wall translation clamp, the
turn passing, counts once the press has lasted 0 / 3 / 7 s) and H30 / H60
(once the heading has swept 30 / 60 degrees, summed, during the press). Each
goal row keeps its end, and each candidate's fire time. Wall stretches
(`stretches`: per source, split on a gap over `VETO_GAP_S`) are kept with the
goal they fell under.
"""

import json
import logging
import math
import os
import sys
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from brain.explore import STALL_M, VETO_STALL_S  # noqa: E402
from robot.veto_run import (VETO_GAP_S, WALL_TAGS, edge_tag,  # noqa: E402
                            source_tag)


def counts_3260(detail, halted):
    """The server's rule before 3.260.D, frozen (review): a halted twist, or
    a translation zeroed at a confirmed drop edge. The before arm and every
    shadow's base; the server's predicate now counts walls too."""
    return bool(halted or edge_tag(detail))
CANDIDATES = {"G0": ("t", 0.0), "G3": ("t", 3.0), "G7": ("t", 7.0),
              "H30": ("h", 30.0), "H60": ("h", 60.0)}
ARMS = {"C": None, "P": "0.6"}
RULES = ("3.260", "3.260.D")
OUT = Path(__file__).with_name("walls")


def wall_tag(detail):
    """The wall tag of a "forward|reverse clamped: ... (<wall>)" clause, else
    None (the server's prose; `robot/veto_run.py`'s clause split)."""
    for clause in (detail or "").split(";"):
        c = clause.strip()
        if (c.startswith("forward clamped:") or c.startswith("reverse clamped:")) \
                and source_tag(c) in WALL_TAGS:
            return source_tag(c)
    return None


class Shadow:
    """One candidate over one goal, as explore reads the server's run."""

    def __init__(self, kind, value):
        self.kind, self.value = kind, value
        self.reset()

    def reset(self):
        self.last = None          # last refusal of the press (any counted or wall)
        self.press = None         # (start t, last heading, swept deg) of the wall press
        self.run_last = None      # last counted refusal
        self.anchor = None        # (x, y, since)
        self.fired = None

    def note(self, t, detail, halted, x, y, heading):
        if self.last is not None and t - self.last > VETO_GAP_S:
            self.press = None
        self.last = t
        counts = counts_3260(detail, halted)
        if not counts and wall_tag(detail):
            if self.press is None:
                self.press = [t, heading, 0.0]
            else:
                d = (heading - self.press[1] + 180.0) % 360.0 - 180.0
                self.press[1] = heading
                self.press[2] += abs(d)
            counts = (t - self.press[0] >= self.value if self.kind == "t"
                      else self.press[2] >= self.value)
        if not counts:
            return
        if self.run_last is None or t - self.run_last > VETO_GAP_S:
            self.anchor = (x, y, t)
        elif math.hypot(x - self.anchor[0], y - self.anchor[1]) >= STALL_M:
            self.anchor = (x, y, t)
        self.run_last = t
        if self.fired is None and t - self.anchor[2] >= VETO_STALL_S:
            self.fired = t


def stretches(times_by_tag):
    out = []
    for tag, times in times_by_tag.items():
        cur = None
        for t in sorted(times):
            if cur and t - cur[2] <= VETO_GAP_S:
                cur[1] += 1
                cur[2] = t
            else:
                cur = [t, 1, t]
                out.append((tag, cur))
    return [{"tag": tag, "start": round(a, 2), "s": round(c - a, 2), "n": n}
            for tag, (a, n, c) in out]


def instrument(nav, rule):
    """The nav keeps the server's veto run under `rule`, logs each goal with
    its candidates' shadows and its wall refusals."""
    from robot.veto_run import VetoRun
    nav.veto_rule = rule            # VettedNav reports `vetoed` when set
    nav.veto = VetoRun()
    mine = []
    g = nav.grid

    def goal_over(state):
        if mine and mine[-1]["end"] is None:
            mine[-1].update(end=state, end_t=round(g.sim_time, 2))

    vn_goal_over, set_goal, get_goal = nav._goal_over, nav.set_goal, nav.get_goal

    def goal_over_(state):              # VettedNav's ends (replaced, canceled, ...)
        vn_goal_over(state)
        goal_over(state)

    def set_goal_(x_m, y_m):
        reply = set_goal(x_m, y_m)      # on accept VettedNav ends the last, resets the run
        if reply.get("accepted"):
            mine.append({"sent_t": round(g.sim_time, 2), "end": None, "end_t": None,
                         "shadows": {k: Shadow(*v) for k, v in CANDIDATES.items()},
                         "walls": {}})
        return reply

    def get_goal_():
        reply = get_goal()              # LidarNav's keepout abort skips _goal_over
        st = (reply.get("goal") or {}).get("state")
        if st in ("aborted", "succeeded", "canceled"):
            goal_over(st)
        return reply

    def note_refusal(reason, left, right):
        t = g.sim_time
        halted = not (left or right)
        if rule == "3.260":
            if counts_3260(reason, halted):
                nav.veto.note(t, reason)
        else:
            nav.veto.refused(t, reason, halted)
        if not mine or mine[-1]["end"] is not None:
            return
        row = mine[-1]
        tag = wall_tag(reason)
        if tag and not edge_tag(reason):
            row["walls"].setdefault(tag, []).append(round(t, 3))
        for sh in row["shadows"].values():
            sh.note(t, reason, halted, g.x * 0.3, g.y * 0.3, math.degrees(g.theta))

    nav._goal_over, nav.set_goal, nav.get_goal = goal_over_, set_goal_, get_goal_
    nav._note_refusal = note_refusal

    def rows():
        goal_over("mission_end")
        out = []
        for r in mine:
            out.append({"sent_t": r["sent_t"], "end": r["end"], "end_t": r["end_t"],
                        "fired": {k: (None if s.fired is None else round(s.fired, 2))
                                  for k, s in r["shadows"].items()},
                        "walls": stretches(r["walls"])})
        return out
    return rows


def _run(args):
    from control.mission_runner import MissionRunner
    from sim.mock_world import MockWorld
    nf = _load("sweep3252", "evaluations/near-field-3252/sweep.py")
    s39 = nf._load("sweep3239", "evaluations/hazard-kit-3239/sweep.py")
    s37 = s39.s37
    arm, rule, house, x, y, heading, job = args[:7]
    # 3.260.H: an eighth field, the wall retry's distance (`wall_retry_sweep.py`;
    # absent or None: off, as `dev`). Set every call: a worker runs both arms.
    import brain.explore as explore_mod
    explore_mod.WALL_RETRY_FROM_M = args[7] if len(args) > 7 else None
    world = s37.house_world(house, s39.SCATTER)
    world.x, world.y = x, y
    world.theta = math.radians(heading - 90)
    low = set(s37.low_of(world))
    tall = set(world.objects) - low
    start = (math.floor(x), math.floor(y))
    floor = s37.reachable(world, start, set(world.objects))
    robot = s37.build_robot("R2", world)
    judge = s37.Judge(world, low, tall, robot)
    step = robot.step

    def checked(dt):
        judge.cmd = (robot._cmd_left_rad_s, robot._cmd_right_rad_s)
        out = step(dt)
        judge.check()
        return out
    robot.step = checked
    holder = {}
    nav = s37.lidar_nav(robot, zones_fn=lambda: getattr(holder.get("agent"), "zones", ()))
    goal_rows = instrument(nav, rule)
    kw = {"job": "survey"} if job == "survey" else {"target_object": s37.TARGET}
    runner = MissionRunner(robot, policy="explore", navigator=nav, world=MockWorld(world),
                           mission_time_limit_s=s37.LIMIT_S, clock=lambda: world.sim_time,
                           idle=robot.pass_time, explore_hazards="depth", **kw)
    agent = runner.agent
    holder["agent"] = agent
    judge.zones_fn = lambda: agent._hazard_zones
    t0 = time.time()
    runner.start()
    ticks = 0
    while runner.tick() and ticks < s37.TICK_CAP:
        ticks += 1
    st = runner.status()
    stalls = [e for e in agent.events if e["event"] == "veto_stall"]
    return {"arm": arm, "rule": rule, "house": house, "x": x, "y": y, "heading": heading,
            "job": job, "phantom": os.environ.get("SIM_DEPTH_PHANTOM"),
            "outcome": st.get("outcome"), "sim_s": round(world.sim_time, 1),
            "low_contacts": judge.low_events, "other_contacts": judge.other_events,
            "coverage": round(len(judge.seen & floor) / len(floor), 4),
            "ticks": ticks, "capped": ticks >= s37.TICK_CAP,
            "veto_stalls": len(stalls),
            "veto_stall_sources": sorted({str(e.get("source")) for e in stalls}),
            "goals": goal_rows(), "wall_s": round(time.time() - t0, 1),
            "wall_retry_from_m": explore_mod.WALL_RETRY_FROM_M,
            "events_cut": len(agent.events) >= explore_mod.MAX_EVENTS,
            "wall_h": _drop_sweep().wall_h_stats(agent.events)}


def _drop_sweep():
    import tests.drop_sweep as ds
    return ds


def _load(name, rel):
    import importlib.util
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def run(args):
    try:
        return _run(args)
    except Exception as e:  # noqa: BLE001 -- one failed mission must not lose the arm
        import traceback
        return {"arm": args[0], "rule": args[1], "house": args[2], "x": args[3], "y": args[4],
                "error": f"{type(e).__name__}: {e}", "tb": traceback.format_exc()[-800:]}


def shadows(rows):
    """D1: per candidate, the goals it would end, how many of those then
    succeeded (false cancels) and the press-seconds it saves."""
    goals = [g for r in rows if "error" not in r for g in r["goals"]]
    out = {"goals": len(goals), "succeeded": sum(g["end"] == "succeeded" for g in goals)}
    for k in CANDIDATES:
        fired = [g for g in goals if g["fired"][k] is not None]
        false = [g for g in fired if g["end"] == "succeeded"]
        saved = sum(g["end_t"] - g["fired"][k] for g in fired
                    if g["end"] != "succeeded" and g["end_t"] is not None)
        out[k] = {"fires": len(fired), "false_cancels": len(false),
                  "false_share": round(len(false) / len(fired), 3) if fired else 0.0,
                  "saved_s": round(saved, 1),
                  "eligible": (len(false) / len(fired) <= 0.05) if fired else True}
    return out


def summary(rows):
    ok = [r for r in rows if "error" not in r]
    walls = [w for r in ok for g in r["goals"] for w in g["walls"]]
    cov = [r["coverage"] for r in ok]
    return {"runs": len(rows), "errors": len(rows) - len(ok),
            "capped": sum(r["capped"] for r in ok),
            "coverage_mean": round(sum(cov) / len(cov), 4) if cov else None,
            "coverage_median": sorted(cov)[len(cov) // 2] if cov else None,
            "low_contacts": sum(r["low_contacts"] for r in ok),
            "other_contacts": sum(r["other_contacts"] for r in ok),
            "veto_stalls": sum(r["veto_stalls"] for r in ok),
            "wall_stretches": len(walls),
            "wall_stretch_max_s": max((w["s"] for w in walls), default=0.0),
            "wall_stretch_max_n": max((w["n"] for w in walls), default=0),
            "wall_press_s": round(sum(w["s"] for w in walls), 1),
            "wall_press_s_by_tag": {t: round(sum(w["s"] for w in walls if w["tag"] == t), 1)
                                    for t in WALL_TAGS},
            "goal_ends": {e: sum(g["end"] == e for r in ok for g in r["goals"])
                          for e in sorted({g["end"] for r in ok for g in r["goals"]})},
            "shadows": shadows(ok)}


def main(*argv):
    if argv == ("judge",):
        return judge()
    rule, arms = argv[0], argv[1:]
    if rule not in RULES or not arms or any(a not in ARMS for a in arms):
        raise SystemExit("usage: walls_sweep.py 3.260|3.260.D C P   |   walls_sweep.py judge")
    logging.disable(logging.WARNING)
    nf = _load("sweep3252", "evaluations/near-field-3252/sweep.py")
    s39 = nf._load("sweep3239", "evaluations/hazard-kit-3239/sweep.py")
    s37 = s39.s37
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = [(h, *st) for h in s37.HOUSES for st in s37.starts(h, s39.SCATTER, s39.SALT)]
    n = int(os.environ.get("WALLS_N", "0")) or len(jobs)
    for arm in arms:
        if ARMS[arm] is None:
            os.environ.pop("SIM_DEPTH_PHANTOM", None)
        else:
            os.environ["SIM_DEPTH_PHANTOM"] = ARMS[arm]
        tasks = [(arm, rule, h, x, y, hd, "survey") for h, x, y, hd in jobs[:n]]
        t = time.time()
        rows = []
        with Pool(int(os.environ.get("WALLS_PROCS", "4"))) as pool:
            for r in pool.imap(run, tasks):
                rows.append(r)
        out = {"arm": arm, "rule": rule, "summary": summary(rows),
               "wall_s": round(time.time() - t), "rows": rows}
        (OUT / f"{rule}-{arm}.json").write_text(json.dumps(out) + "\n")
        print(json.dumps({"arm": arm, "rule": rule, **out["summary"]}), flush=True)


def judge():
    res = {}
    for f in sorted(OUT.glob("*.json")):
        if f.name == "judge.json":
            continue
        d = json.loads(f.read_text())
        res[(d["rule"], d["arm"])] = d["summary"]
    out = {"D1": {arm: res[("3.260", arm)]["shadows"] for arm in ARMS if ("3.260", arm) in res}}
    for arm in ARMS:
        b, a = res.get(("3.260", arm)), res.get(("3.260.D", arm))
        if b and a:
            out[f"D3-D4 {arm}"] = {
                "coverage_mean": (b["coverage_mean"], a["coverage_mean"]),
                "contacts": (b["low_contacts"] + b["other_contacts"],
                             a["low_contacts"] + a["other_contacts"]),
                "capped": (b["capped"], a["capped"]),
                "wall_press_s": (b["wall_press_s"], a["wall_press_s"]),
                "wall_stretch_max_s": (b["wall_stretch_max_s"], a["wall_stretch_max_s"])}
    print(json.dumps(out, indent=1))
    (OUT / "judge.json").write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main(*sys.argv[1:])
