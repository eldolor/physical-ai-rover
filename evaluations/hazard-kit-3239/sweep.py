# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/hazard-kit-3239/sweep.py

3.239 S (`docs/plans/ros-alignment/3.239-rover-hazard-kit.md`): the switch
`explore_hazards` on and off, in process, through MissionRunner ->
ExploreAgent -> the safety layer -> MockRobot, judged on ground truth by
3.237's harness and judge (`evaluations/explore3-3237/sweep.py`: `Judge`,
`LidarNav` honouring hazard zones as nav2 honours keepouts, its houses and
amendment 3's seeds). The one difference from 3.237's arms: the hazard list
is built by MissionRunner from the key, as the brain server passes it, and is
never injected here.

Arms (rows to results/):
  K0  explore_hazards off, no floor block (SIM_FLOOR_BAND=0): the Rover, lidar only
  Kd  depth: the floor band published (veto and hazards)
  Kb  both: the band, and the camera at a commanded tilt of -15 deg while driving

    python evaluations/hazard-kit-3239/sweep.py K0 Kd Kb
    python evaluations/hazard-kit-3239/sweep.py judge     # the bars, from results/

The container's 4 cores, not the desktop: no desktop lock (3.128); on the
desktop wrap it in `python tools/desktop_lock.py shared`.
"""

import json
import logging
import math
import sys
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load_3237():
    """3.237's harness and judge, unchanged, under a name of its own (both
    files are `sweep.py`)."""
    import importlib.util
    if "sweep3237" in sys.modules:
        return sys.modules["sweep3237"]
    spec = importlib.util.spec_from_file_location(
        "sweep3237", ROOT / "evaluations" / "explore3-3237" / "sweep.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sweep3237"] = mod
    spec.loader.exec_module(mod)
    return mod


s37 = _load_3237()

OUT = Path(__file__).with_name("results")
# arm -> (3.237's arm whose robot it builds: floor band and tilt; explore_hazards)
ARMS = {"K0": ("R1", "off"), "Kd": ("R2", "depth"), "Kb": ("R4t", "both")}
SCATTER, SALT = s37.ROUNDS["R"][0], s37.ROUNDS["R"][1]     # amendment 3's seeds


def _run(args):
    from control.mission_runner import MissionRunner
    from sim.mock_world import MockWorld
    arm, house, x, y, heading, job = args
    base, key = ARMS[arm]
    world = s37.house_world(house, SCATTER)
    world.x, world.y = x, y
    world.theta = math.radians(heading - 90)
    low = set(s37.low_of(world))
    tall = set(world.objects) - low
    start = (math.floor(x), math.floor(y))
    floor = s37.reachable(world, start, set(world.objects))
    robot = s37.build_robot(base, world)
    judge = s37.Judge(world, low, tall, robot)
    step = robot.step
    tilt = s37.B_ARMS[base][2]

    def checked(dt):
        judge.cmd = (robot._cmd_left_rad_s, robot._cmd_right_rad_s)
        if tilt and any(judge.cmd):
            robot.tilt_deg = tilt        # held down while driving, as the robot server holds it
        out = step(dt)
        judge.check()
        return out
    robot.step = checked
    holder = {}
    nav = s37.lidar_nav(robot, zones_fn=lambda: getattr(holder.get("agent"), "zones", ()))
    kw = {"job": "survey"} if job == "survey" else {"target_object": s37.TARGET}
    runner = MissionRunner(robot, policy="explore", navigator=nav, world=MockWorld(world),
                           mission_time_limit_s=s37.LIMIT_S, clock=lambda: world.sim_time,
                           idle=robot.pass_time, explore_hazards=key, **kw)
    agent = runner.agent
    holder["agent"] = agent
    if agent.hazards is not None:
        judge.zones_fn = lambda: agent._hazard_zones
        verb = agent._verb

        def driving(*a, **k):
            judge.verb = True
            try:
                return verb(*a, **k)
            finally:
                judge.verb = False
        agent._verb = driving
    t0 = time.time()
    runner.start()
    ticks = 0
    while runner.tick() and ticks < s37.TICK_CAP:
        ticks += 1
    st = runner.status()
    targets = [c for c, n in world.objects.items() if n == s37.TARGET]
    end_m = min((math.dist((world.x, world.y), (c[0] + 0.5, c[1] + 0.5)) * 0.3 for c in targets),
                default=math.inf)
    at300 = judge.seen_at_300 if judge.seen_at_300 is not None else judge.seen
    return {"arm": arm, "house": house, "x": x, "y": y, "heading": heading, "job": job,
            "explore_hazards": key, "outcome": st.get("outcome"), "sim_s": round(world.sim_time, 1),
            "end_target_m": round(end_m, 2),
            "low_contacts": judge.low_events, "other_contacts": judge.other_events,
            "coverage": round(len(judge.seen & floor) / len(floor), 4),
            "coverage_300": round(len(at300 & floor) / len(floor), 4),
            "ticks": ticks, "capped": ticks >= s37.TICK_CAP,
            "low_by_motion": judge.by_motion, "low_known_verb": judge.low_known_verb,
            "hazard_moves_refused": agent.hazard_moves_refused,
            "hazards": dict(agent.hazards.added) if agent.hazards is not None else None,
            "refusals_floor_band": nav.refusals["floor_band"],
            "refusals_other": nav.refusals["other"], "wall_s": round(time.time() - t0, 1)}


def run(args):
    try:
        return _run(args)
    except Exception as e:  # noqa: BLE001 -- one failed mission must not lose the arm
        arm, house, x, y, heading, job = args
        return {"arm": arm, "house": house, "x": x, "y": y, "heading": heading, "job": job,
                "error": f"{type(e).__name__}: {e}"}


def judge():
    """S1-S3 against K0, from the rows on disk."""
    rows = {a: json.loads((OUT / f"{a}.json").read_text())["rows"] for a in ARMS
            if (OUT / f"{a}.json").exists()}
    base = s37.summary(rows["K0"])
    finds0 = sum(s37._found(r) for r in rows["K0"] if r["job"] == "find" and "error" not in r)
    out = {}
    for a in ("Kd", "Kb"):
        if a not in rows:
            continue
        sm = s37.summary(rows[a])
        finds = sum(s37._found(r) for r in rows[a] if r["job"] == "find" and "error" not in r)
        n, t0, t1 = s37.paired_find_time(rows[a], rows["K0"])
        share = sm["low_contacts"] / base["low_contacts"] if base["low_contacts"] else None
        bar = 0.20 if a == "Kb" else 0.40
        out[a] = {
            "S1_low_share": round(share, 4) if share is not None else None,
            "S1_met": share is not None and share <= bar
                      and sm["other_contacts"] <= base["other_contacts"],
            "S2_end": (sm["coverage_median"], base["coverage_median"]),
            "S2_300": (sm["coverage_300_median"], base["coverage_300_median"]),
            "S2_met": (sm["coverage_median"] >= base["coverage_median"] - 0.03
                       and sm["coverage_300_median"] >= base["coverage_300_median"] - 0.05),
            "S3_finds": (finds, finds0), "S3_paired": (n, t0, t1),
            "S3_met": finds >= finds0 and (t0 is None or t1 <= 1.15 * t0),
            "summary": sm}
    out["K0"] = {"summary": base, "finds": finds0}
    print(json.dumps(out, indent=1))
    (OUT / "judge.json").write_text(json.dumps(out, indent=1) + "\n")


def main(*arms):
    if arms == ("judge",):
        return judge()
    logging.disable(logging.WARNING)
    OUT.mkdir(parents=True, exist_ok=True)
    for arm in arms:
        if arm not in ARMS:
            raise SystemExit(f"unknown arm {arm!r}: one of {tuple(ARMS)}")
    for arm in arms:
        jobs = [(h, *st) for h in s37.HOUSES for st in s37.starts(h, SCATTER, SALT)]
        tasks = [(arm, h, x, y, hd, job) for h, x, y, hd in jobs for job in ("find", "survey")]
        t = time.time()
        log = OUT / f"{arm}.jsonl"
        log.write_text("")
        rows = []
        with Pool(4) as pool:
            for r in pool.imap(run, tasks):
                rows.append(r)
                with log.open("a") as f:
                    f.write(json.dumps(r) + "\n")
        out = {"arm": arm, **s37.summary(rows), "wall_s": round(time.time() - t), "rows": rows}
        (OUT / f"{arm}.json").write_text(json.dumps(out, indent=1) + "\n")
        print(json.dumps({k: v for k, v in out.items() if k != "rows"}), flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
