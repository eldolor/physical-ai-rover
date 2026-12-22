# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/near-field-3252/sweep.py

3.252 N1-N5 (`docs/plans/ros-alignment/3.252-near-field-phantoms.md`): 3.239's
`Kd` arm (the floor band on, `explore_hazards: depth`) through MissionRunner
-> ExploreAgent -> the safety layer -> MockRobot, with and without the
simulator's near-field phantoms (`SIM_DEPTH_PHANTOM`), judged on ground truth.
The same file runs on the code before the fix (a checkout of `dev` with only
this file and `sim/mock_robot.py`'s phantom knob copied in) and after it.

Arms (rows to results/<tag>/):
  C  clean depth
  P  SIM_DEPTH_PHANTOM=0.6 (3.249 B1's frames 10 on)
  Q  SIM_DEPTH_PHANTOM=0.2 (B1's frames 1-9: flicker, so the robot creeps; amendment 2)

    python evaluations/near-field-3252/sweep.py <tag> C P     # tag: before | after
    python evaluations/near-field-3252/sweep.py judge          # N1-N5 from results/

3.252.H (the band hold) reuses it with two more tags: `h-before` (run on the
code before the hold: a checkout of `dev` with this file copied in) and
`h-after` (this branch, ROBOT_BAND_HOLD=1), then `judge-h` for H1 and H2's
in-process half. Each mission also records the hold's passes and voids.

Per mission, beside 3.239's columns:
  inside_ticks / inside_ids   live camera/band hazards > 3 cm inside the outline
                              after an `_update_hazards` (N1)
  refusals                    explore's own move refusals, by turn/straight and by
                              the named hazard: true, open floor, other, inside (N1, N2)
  marked_low                  distinct low objects a live hazard lay within 0.25 m of (N3b)
"""

import json
import logging
import math
import os
import re
import sys
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CELL_M = 0.3
INSET_M = 0.03
TRUE_M = 0.25
SWEPT = ("camera", "floor_band")
ARMS = {"C": None, "P": "0.6", "Q": "0.2"}   # Q: amendment 2
OUT = Path(__file__).with_name("results")


def _load(name, rel):
    import importlib.util
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _kinds(world, low):
    """(true_of, open_of): a point's nearest low object within TRUE_M, and
    whether its cell and the 8 around it hold no wall, solid or low thing."""
    low_c = [((c[0] + 0.5) * CELL_M, (c[1] + 0.5) * CELL_M, c) for c in low]
    solid = set(world.objects)

    def true_of(x, y):
        best = None
        for cx, cy, c in low_c:
            d = math.hypot(cx - x, cy - y)
            if d <= TRUE_M and (best is None or d < best[0]):
                best = (d, c)
        return best[1] if best else None

    def open_of(x, y):
        i, j = math.floor(x / CELL_M), math.floor(y / CELL_M)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                cx, cy = i + dx, j + dy
                if not (0 <= cy < len(world.layout) and 0 <= cx < len(world.layout[cy])):
                    return False
                if world.layout[cy][cx] == "#" or (cx, cy) in solid:
                    return False
        return True
    return true_of, open_of


def _run(args):
    from control.mission_runner import MissionRunner
    from sim.mock_world import MockWorld
    from brain import explore as ex
    s39 = _load("sweep3239", "evaluations/hazard-kit-3239/sweep.py")
    s37 = s39.s37
    arm, house, x, y, heading, job = args
    world = s37.house_world(house, s39.SCATTER)
    world.x, world.y = x, y
    world.theta = math.radians(heading - 90)
    low = set(s37.low_of(world))
    tall = set(world.objects) - low
    start = (math.floor(x), math.floor(y))
    floor = s37.reachable(world, start, set(world.objects))
    robot = s37.build_robot("R2", world)          # 3.237's R2: the band on, no tilt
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
    kw = {"job": "survey"} if job == "survey" else {"target_object": s37.TARGET}
    runner = MissionRunner(robot, policy="explore", navigator=nav, world=MockWorld(world),
                           mission_time_limit_s=s37.LIMIT_S, clock=lambda: world.sim_time,
                           idle=robot.pass_time, explore_hazards="depth", **kw)
    agent = runner.agent
    holder["agent"] = agent
    judge.zones_fn = lambda: agent._hazard_zones
    true_of, open_of = _kinds(world, low)
    stats = {"inside_ticks": 0, "inside_ids": set(), "marked_low": set(),
             "false_ids": set(), "false_open_ids": set(),
             "refusals": {"turn": {"true": 0, "open": 0, "other": 0, "inside": 0},
                          "straight": {"true": 0, "open": 0, "other": 0, "inside": 0}}}

    upd = agent._update_hazards

    def update(*a, **k):
        out = upd(*a, **k)
        pose = agent._pose()
        if agent.hazards is not None and pose.get("usable"):
            body = ex._chassis(pose["x_m"], pose["y_m"], pose["heading_deg"], __import__("tests.rover_geometry", fromlist=["BODY"]).BODY.footprint)
            hit = False
            for h in agent.hazards._items:
                if h[4] not in SWEPT:
                    continue
                if ex._point_gap((h[1], h[2]), body) < -INSET_M:
                    hit = True
                    stats["inside_ids"].add(h[0])
                c = true_of(h[1], h[2])
                if c is not None:
                    stats["marked_low"].add(c)
                else:
                    stats["false_ids"].add(h[0])
                    if open_of(h[1], h[2]):
                        stats["false_open_ids"].add(h[0])
            stats["inside_ticks"] += hit
        return out
    agent._update_hazards = update

    onto = agent._onto_hazard

    def refused(action, kwargs):
        why = onto(action, kwargs)
        if why:
            m = re.search(r"\((hazard-\d+)\)", why)
            z = next((z for z in agent._hazard_zones if m and z.get("id") == m.group(1)), None)
            kind = "other"
            if z is not None:
                cx, cy = (z["x0"] + z["x1"]) / 2, (z["y0"] + z["y1"]) / 2
                pose = agent._pose()
                body = ex._chassis(pose["x_m"], pose["y_m"], pose["heading_deg"], __import__("tests.rover_geometry", fromlist=["BODY"]).BODY.footprint)
                if ex._point_gap((cx, cy), body) < -INSET_M:
                    kind = "inside"
                elif true_of(cx, cy) is not None:
                    kind = "true"
                elif open_of(cx, cy):
                    kind = "open"
            way = "turn" if action in ("LEFT", "RIGHT") else "straight"
            stats["refusals"][way][kind] += 1
        return why
    agent._onto_hazard = refused

    t0 = time.time()
    runner.start()
    ticks = 0
    while runner.tick() and ticks < s37.TICK_CAP:
        ticks += 1
    st = runner.status()
    return {"arm": arm, "house": house, "x": x, "y": y, "heading": heading, "job": job,
            "phantom": os.environ.get("SIM_DEPTH_PHANTOM"),
            "outcome": st.get("outcome"), "sim_s": round(world.sim_time, 1),
            "low_contacts": judge.low_events, "other_contacts": judge.other_events,
            "coverage": round(len(judge.seen & floor) / len(floor), 4),
            "ticks": ticks, "capped": ticks >= s37.TICK_CAP,
            "hazard_moves_refused": agent.hazard_moves_refused,
            "hazards_added": dict(agent.hazards.added) if agent.hazards is not None else None,
            "hazards_inside_refused": getattr(agent, "hazards_inside", None),
            "hazards_swept": getattr(agent, "hazards_swept", None),
            "inside_ticks": stats["inside_ticks"], "inside_ids": len(stats["inside_ids"]),
            "marked_low": sorted(list(c) for c in stats["marked_low"]),
            "false_hazards": len(stats["false_ids"]),
            "false_open_hazards": len(stats["false_open_ids"]),
            "refusals": stats["refusals"],
            "refusals_floor_band": nav.refusals["floor_band"],
            "band_hold": _hold_stats(agent),
            "wall_s": round(time.time() - t0, 1)}


def _hold_stats(agent):
    """3.252.H: the band hold's zones passed and voids, None without one."""
    hold = getattr(getattr(agent, "safety", None), "_band_hold", None)
    if hold is None:
        return None
    return {"passed": hold.passed, "voids": dict(hold.voids)}


def run(args):
    try:
        return _run(args)
    except Exception as e:  # noqa: BLE001 -- one failed mission must not lose the arm
        arm, house, x, y, heading, job = args
        return {"arm": arm, "house": house, "x": x, "y": y, "heading": heading, "job": job,
                "error": f"{type(e).__name__}: {e}"}


def _median(v):
    v = sorted(v)
    n = len(v)
    return None if not n else (v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2)


def summary(rows):
    good = [r for r in rows if "error" not in r and not r.get("capped")]
    tot = lambda way, kind: sum(r["refusals"][way][kind] for r in good)  # noqa: E731
    return {
        "missions": len(rows), "left_out": len(rows) - len(good),
        "inside_ticks": sum(r["inside_ticks"] for r in good),
        "inside_ids": sum(r["inside_ids"] for r in good),
        "refusals_inside": tot("turn", "inside") + tot("straight", "inside"),
        "turn_refusals": {k: tot("turn", k) for k in ("true", "open", "other", "inside")},
        "straight_refusals": {k: tot("straight", k) for k in ("true", "open", "other", "inside")},
        "hazard_moves_refused": sum(r["hazard_moves_refused"] for r in good),
        "marked_low": sum(len(r["marked_low"]) for r in good),
        "false_hazards": sum(r["false_hazards"] for r in good),
        "false_open_hazards": sum(r["false_open_hazards"] for r in good),
        "low_contacts": sum(r["low_contacts"] for r in good),
        "other_contacts": sum(r["other_contacts"] for r in good),
        "coverage_median": _median([r["coverage"] for r in good]),
        "outcomes": {o: sum(r["outcome"] == o for r in good)
                     for o in sorted({r["outcome"] for r in good})},
    }


def judge():
    s = {}
    for tag in ("before", "after"):
        for arm in ARMS:
            f = OUT / tag / f"{arm}.json"
            if f.exists():
                s[f"{arm}-{tag}"] = json.loads(f.read_text())["summary"]
    out = {"summaries": s}
    pa, pb = s.get("P-after"), s.get("P-before")
    ca, cb = s.get("C-after"), s.get("C-before")
    if pa:
        out["N1"] = {"inside_ticks": pa["inside_ticks"], "refusals_inside": pa["refusals_inside"],
                     "met": pa["inside_ticks"] == 0 and pa["refusals_inside"] == 0,
                     "before": pb and (pb["inside_ticks"], pb["refusals_inside"])}
        out["N2"] = {"turn_refusals_open": pa["turn_refusals"]["open"],
                     "met": pa["turn_refusals"]["open"] == 0,
                     "before": pb and pb["turn_refusals"]["open"]}
    if ca and cb:
        out["N3b"] = {"marked": (ca["marked_low"], cb["marked_low"]),
                      "met": ca["marked_low"] >= 0.9 * cb["marked_low"]}
        out["N3c"] = {"low_contacts": (ca["low_contacts"], cb["low_contacts"]),
                      "met": ca["low_contacts"] <= 1.1 * cb["low_contacts"] + 2}
        out["N4_coverage"] = {"median": (ca["coverage_median"], cb["coverage_median"]),
                              "met": ca["coverage_median"] >= cb["coverage_median"] - 0.02}
    qa, qb = s.get("Q-after"), s.get("Q-before")
    if qa:
        out["N1_Q"] = {"inside_ticks": qa["inside_ticks"], "refusals_inside": qa["refusals_inside"],
                       "met": qa["inside_ticks"] == 0 and qa["refusals_inside"] == 0,
                       "before": qb and (qb["inside_ticks"], qb["refusals_inside"])}
        out["N2_Q"] = {"turn_refusals_open": qa["turn_refusals"]["open"],
                       "met": qa["turn_refusals"]["open"] == 0,
                       "before": qb and qb["turn_refusals"]["open"]}
    if pa and pb:
        out["N5"] = {"coverage": (pa["coverage_median"], pb["coverage_median"]),
                     "hazard_moves_refused": (pa["hazard_moves_refused"], pb["hazard_moves_refused"]),
                     "met": (pa["coverage_median"] >= pb["coverage_median"]
                             and pa["hazard_moves_refused"] <= 0.1 * pb["hazard_moves_refused"])}
    print(json.dumps(out, indent=1))
    (OUT / "judge.json").write_text(json.dumps(out, indent=1) + "\n")


def judge_h():
    """3.252.H's H1 and H2 (in-process half), from results/h-before and
    results/h-after. The bars were written before any run (the section)."""
    s = {}
    for tag in ("h-before", "h-after"):
        for arm in ("C", "P"):
            f = OUT / tag / f"{arm}.json"
            if f.exists():
                s[f"{arm}-{tag}"] = json.loads(f.read_text())["summary"]
    out = {"summaries": s}
    cb, ca, pa = s.get("C-h-before"), s.get("C-h-after"), s.get("P-h-after")
    if cb and ca and pa:
        out["H1_contacts"] = {
            "low": {"C-after": ca["low_contacts"], "P-after": pa["low_contacts"],
                    "C-before": cb["low_contacts"]},
            "walls_and_solids": {"C-after": ca["other_contacts"], "P-after": pa["other_contacts"]},
            "met": (ca["low_contacts"] <= cb["low_contacts"] and pa["low_contacts"] <= cb["low_contacts"]
                    and ca["other_contacts"] == 0 and pa["other_contacts"] == 0)}
        out["H2_in_process"] = {"P-after": pa["coverage_median"], "C-before": cb["coverage_median"],
                                "bar": round(cb["coverage_median"] - 0.05, 4),
                                "met": pa["coverage_median"] >= cb["coverage_median"] - 0.05}
    print(json.dumps(out, indent=1))
    (OUT / "judge-h.json").write_text(json.dumps(out, indent=1) + "\n")


def main(*argv):
    if argv == ("judge",):
        return judge()
    if argv == ("judge-h",):
        return judge_h()
    tag, arms = argv[0], argv[1:]
    if tag not in ("before", "after", "h-before", "h-after") or not arms or any(a not in ARMS for a in arms):
        raise SystemExit("usage: sweep.py before|after|h-before|h-after C P   |   sweep.py judge|judge-h")
    if tag == "h-after":
        os.environ["ROBOT_BAND_HOLD"] = "1"      # 3.252.H: the hold on
    elif tag == "h-before":
        os.environ.pop("ROBOT_BAND_HOLD", None)
    logging.disable(logging.WARNING)
    s39 = _load("sweep3239", "evaluations/hazard-kit-3239/sweep.py")
    s37 = s39.s37
    out_dir = OUT / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    jobs = [(h, *st) for h in s37.HOUSES for st in s37.starts(h, s39.SCATTER, s39.SALT)]
    for arm in arms:
        if ARMS[arm] is None:
            os.environ.pop("SIM_DEPTH_PHANTOM", None)
        else:
            os.environ["SIM_DEPTH_PHANTOM"] = ARMS[arm]
        # Amendment 1 (before any run): survey only, for time.
        tasks = [(arm, h, x, y, hd, "survey") for h, x, y, hd in jobs]
        t = time.time()
        log = out_dir / f"{arm}.jsonl"
        log.write_text("")
        rows = []
        with Pool(4) as pool:
            for r in pool.imap(run, tasks):
                rows.append(r)
                with log.open("a") as f:
                    f.write(json.dumps(r) + "\n")
        out = {"arm": arm, "tag": tag, "summary": summary(rows), "wall_s": round(time.time() - t),
               "rows": rows}
        (out_dir / f"{arm}.json").write_text(json.dumps(out, indent=1) + "\n")
        print(json.dumps({"arm": arm, "tag": tag, **out["summary"]}), flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
