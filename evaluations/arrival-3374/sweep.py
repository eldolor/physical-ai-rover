# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/arrival-3374/sweep.py

3.374 (`docs/plans/ros-alignment/3.374-arrival-low-target.md`): explore finds
judged by ARRIVAL, in process, through MissionRunner -> ExploreAgent -> the
safety layer -> MockRobot. 3.237's houses, starts (amendment 3's `r2-`),
lidar-only body (`L`), `LidarNav` and judge (`evaluations/explore3-3237/
sweep.py`); the mission is the Rover's: policy `explore` with perception's
sightings (`PerceptionSight` over `FrameReportedPipeline`), `ArrivalCheck`,
and the geometry's identity (`sim_arrival_confirm: geometry`). `found`
comes only from a confirmed arrival -- never from 3.237's seen-within-0.9 m.

Kinds:
  graze  the target's top meets the lidar's plane (`SIM_LIDAR_GRAZE`):
         complex_house_hazards' `shoes`, each ProcTHOR house's red backpack
  low    3.365's: the same targets at 0.10 m (under the plane)
  tall   the red backpack at its own height

Arms: A0 dev as is, camera tilt 0 (3.374.A runs A0 `graze`: C1). A1 and A2
are 3.374.B's.

    python evaluations/arrival-3374/sweep.py A0 [--kind graze|low|tall]
    python evaluations/arrival-3374/sweep.py judge

Rows go to results/<arm>-<kind>.jsonl. On the desktop wrap it in
`python tools/desktop_lock.py shared --why 3.374 -- ...`.
"""

import importlib.util
import json
import logging
import math
import os
import statistics
import sys
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RESULTS = Path(__file__).with_name("results")
CELL_M = 0.30
LOW_TARGET_M = 0.10
KINDS = ("graze", "low", "tall")
ARMS = ("A0",)                       # A1, A2: 3.374.B
SALT = "r2-"
WORKERS = int(os.environ.get("SWEEP_WORKERS", "4"))
NEAR_M = 0.6                         # "centred within 0.6 m" (C1, C2, C4)
C1_MAX = 0.20                        # C1: arrival judged on at most 20% of them


def _load_3237():
    if "sweep3237" in sys.modules:
        return sys.modules["sweep3237"]
    spec = importlib.util.spec_from_file_location(
        "sweep3237", ROOT / "evaluations" / "explore3-3237" / "sweep.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sweep3237"] = mod
    spec.loader.exec_module(mod)
    return mod


def target_of(house, kind):
    if kind in ("graze", "low") and not house.startswith("procthor"):
        return "shoes"
    return "red backpack"


def _env(kind, target):
    """The world's environment for this kind: the grazing label, or none."""
    if kind == "graze":
        os.environ["SIM_LIDAR_GRAZE"] = target
    else:
        os.environ.pop("SIM_LIDAR_GRAZE", None)
    os.environ.pop("SIM_LIDAR_GRAZE_SEED", None)
    os.environ.pop("SIM_FLOOR_RANGE_SIGMA", None)


def world_for(house, kind):
    """3.237's house (its scatter), the target placed per kind."""
    s37 = _load_3237()
    target = target_of(house, kind)
    s37.TARGET = target
    _env(kind, target)
    world = s37.house_world(house, False)
    if kind == "low" and target == "red backpack":
        heights = dict(world.object_heights or {})
        heights["red backpack"] = LOW_TARGET_M
        world.object_heights = heights
    return world, target


def _truth_m(world, cells):
    """Ground truth: the body's centre to the nearest point of the target's
    cells, in metres."""
    s37 = _load_3237()
    return min((s37._point_square(world.x, world.y, c) * CELL_M for c in cells),
               default=math.inf)


class _Frames:
    """Every frame `ArrivalCheck.observe` judged, with the ground truth
    beside it. Installed on the class in the worker (one job a process)."""

    def __init__(self, world, cells, centre_deg):
        self.world, self.cells, self.centre_deg = world, cells, centre_deg
        self.rows = []

    def record(self, scene, readout):
        p = scene.get("_perception") or {}
        bearing = p.get("bearing_deg")
        truth = _truth_m(self.world, self.cells)
        centred = (p.get("status") == "detected" and bearing is not None
                   and not p.get("pan_deg") and abs(float(bearing)) <= self.centre_deg)
        self.rows.append({"t": round(self.world.sim_time, 2), "state": readout.get("state"),
                          "detected": p.get("status") == "detected",
                          "reason": readout.get("reason"), "range_m": readout.get("range_m"),
                          "streak": readout.get("streak"), "truth_m": round(truth, 3),
                          "centred": centred, "near": centred and truth <= NEAR_M})


def _install(frames):
    import brain.arrival as arrival
    base = getattr(arrival.ArrivalCheck, "_p3374_base", None)
    if base is None:
        base = arrival.ArrivalCheck._p3374_base = arrival.ArrivalCheck.observe

    def observe(self, scene, robot, stamp=None):
        out = base(self, scene, robot, stamp=stamp)
        frames.record(scene, out)
        return out
    arrival.ArrivalCheck.observe = observe


class _Contacts:
    """Ground-truth contacts with the target's own cells (C5), 3.237's
    judge rule: the outline within CONTACT_CM, counted again after LEAVE_CM."""

    def __init__(self, world, cells):
        self.world, self.cells = world, cells
        self.touching, self.events = {}, 0

    def check(self):
        s37 = _load_3237()
        w = self.world
        near = [c for c in self.cells if abs(c[0] + 0.5 - w.x) < 2.5 and abs(c[1] + 0.5 - w.y) < 2.5]
        if not near:
            return
        a = s37.chassis(w.x, w.y, w.theta)
        for c in near:
            g = s37.gap(a, s37.square(*c)) * s37.CELL_CM
            was = self.touching.get(c, False)
            if not was and g <= s37.CONTACT_CM:
                self.touching[c] = True
                self.events += 1
            elif was and g >= s37.LEAVE_CM:
                self.touching[c] = False


def run(args):
    try:
        return _run(args)
    except Exception as e:  # noqa: BLE001 -- one failed mission must not lose the arm
        arm, kind, house, x, y, heading = args
        return {"arm": arm, "kind": kind, "house": house, "x": x, "y": y, "heading": heading,
                "error": f"{type(e).__name__}: {e}"}


def _run(args):
    import functools

    from brain.arrival import ARRIVAL_CENTRE_DEG, geometry_identity
    from brain.explore_sight import PerceptionSight
    from brain.perceive import FrameReportedPipeline
    from control.mission_runner import MissionRunner
    from sim.mock_world import MockWorld

    logging.disable(logging.WARNING)
    arm, kind, house, x, y, heading = args
    s37 = _load_3237()
    world, target = world_for(house, kind)
    world.x, world.y = x, y
    world.theta = math.radians(heading - 90)
    cells = [c for c, n in world.objects.items() if n == target]
    low = set(s37.low_of(world))
    judge = s37.Judge(world, low, set(world.objects) - low)
    robot = s37.build_robot("L", world)
    frame_fn = robot.get_camera_frame

    def sim_frame():
        # Provenance, as the board's rendered frames carry it: without it the
        # geometry cannot judge an identity (3.143's SimRobot).
        # And no `objects_visible`: that is the simulator's 0.9 m "found"
        # (`SIM_PERCEPTION_RANGE_CELLS`), which a real camera does not have
        # and which ended the first smoke run `found` with no arrival.
        frame = frame_fn()
        frame.setdefault("metadata", {"source": "sim"})
        frame.pop("objects_visible", None)
        return frame
    robot.get_camera_frame = sim_frame
    contacts = _Contacts(world, cells)
    step = robot.step

    def checked(dt):
        judge.cmd = (robot._cmd_left_rad_s, robot._cmd_right_rad_s)
        out = step(dt)
        judge.check()
        contacts.check()
        return out
    robot.step = checked
    frames = _Frames(world, cells, ARRIVAL_CENTRE_DEG)
    _install(frames)
    holder = {}
    nav = s37.lidar_nav(robot, zones_fn=lambda: getattr(holder.get("agent"), "zones", ()))
    sight = PerceptionSight(FrameReportedPipeline(target),
                            identity_fn=functools.partial(geometry_identity, target=target))
    runner = MissionRunner(robot, policy="explore", vision_fn=sight, navigator=nav,
                           world=MockWorld(world), target_object=target,
                           mission_time_limit_s=s37.LIMIT_S, clock=lambda: world.sim_time,
                           idle=robot.pass_time)
    t0 = time.time()
    runner.start()
    holder["agent"] = runner.agent
    ticks = 0
    while runner.tick() and ticks < s37.TICK_CAP:
        ticks += 1
    s = runner.status()
    rows = frames.rows
    near = [r for r in rows if r["near"]]
    arrived = [r for r in rows if r["state"] == "arrived"]
    reasons = {}
    for r in near:
        if r["state"] != "arrived":
            key = (r["reason"] or "").split(":")[0][:60]
            reasons[key] = reasons.get(key, 0) + 1
    verdicts = s.get("arrival_verdicts") or []
    return {"arm": arm, "kind": kind, "house": house, "target": target,
            "x": x, "y": y, "heading": heading,
            "sight_from": runner.agent.sight_from,
            "outcome": s.get("outcome"), "sim_s": round(world.sim_time, 1),
            "ticks": ticks, "capped": ticks >= s37.TICK_CAP,
            "end_target_m": round(_truth_m(world, cells), 3),
            "frames_judged": len(rows),
            "frames_detected": sum(r["detected"] for r in rows),
            "frames_centred": sum(r["centred"] for r in rows),
            "frames_near": len(near),
            "first_near_s": near[0]["t"] if near else None,
            "frames_arrived": len(arrived),
            "first_arrived_s": arrived[0]["t"] if arrived else None,
            # The running number, not the kept list (50 at most; review).
            "arrivals_judged": verdicts[-1].get("n", len(verdicts)) if verdicts else 0,
            "verdicts": [{k: v.get(k) for k in ("tier", "confirmed")} for v in verdicts],
            "near_reasons": reasons,
            "closest_m": round(min((r["truth_m"] for r in rows), default=math.inf), 3),
            "target_contacts": contacts.events,
            "low_contacts": judge.low_events, "other_contacts": judge.other_events,
            "wall_s": round(time.time() - t0, 1)}


def tasks(arm, kind):
    s37 = _load_3237()
    out = []
    for house in s37.HOUSES:
        s37.TARGET = target_of(house, kind)
        _env(kind, s37.TARGET)
        for x, y, heading in s37.starts(house, False, salt=SALT):
            out.append((arm, kind, house, x, y, heading))
    return out


def job(args):
    row = run(args)
    print(f"{row['arm']} {row['kind']:5} {row['house']:22} {row.get('outcome')!s:20} "
          f"near {row.get('frames_near')} judged {row.get('arrivals_judged')} "
          f"{row.get('error') or ''}{row.get('wall_s')} s", file=sys.stderr, flush=True)
    return row


def run_arm(arm, kind):
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{arm}-{kind}.jsonl"
    todo = tasks(arm, kind)
    with Pool(WORKERS, maxtasksperchild=1) as pool, path.open("w") as f:
        for row in pool.imap_unordered(job, todo):
            f.write(json.dumps(row) + "\n")
            f.flush()
    return path


def rows_of(arm, kind):
    path = RESULTS / f"{arm}-{kind}.jsonl"
    if not path.exists():
        return None
    return [json.loads(line) for line in path.open() if line.strip()]


def stats(rows):
    """One arm and kind's numbers. Missions that errored are counted apart
    and enter no rate."""
    ok = [r for r in rows if not r.get("error")]
    near = [r for r in ok if r["frames_near"] > 0]
    judged_near = [r for r in near if r["arrivals_judged"] > 0]
    found = [r for r in ok if r["outcome"] == "found"]
    reasons = {}
    for r in near:
        for k, v in r["near_reasons"].items():
            reasons[k] = reasons.get(k, 0) + v
    to_arrive = [r["first_arrived_s"] - r["first_near_s"] for r in judged_near
                 if r["first_arrived_s"] is not None and r["first_near_s"] is not None
                 and r["first_arrived_s"] >= r["first_near_s"]]
    return {"n": len(rows), "errors": len(rows) - len(ok),
            "capped": sum(1 for r in ok if r.get("capped")),
            "centred_near": len(near),
            "judged_of_near": len(judged_near),
            "judged_rate_of_near": round(len(judged_near) / len(near), 3) if near else None,
            "judged_any": sum(1 for r in ok if r["arrivals_judged"] > 0),
            "found": len(found), "found_rate": round(len(found) / len(ok), 3) if ok else None,
            "outcomes": {o: sum(1 for r in ok if r["outcome"] == o)
                         for o in sorted({str(r["outcome"]) for r in ok})},
            "near_frames": sum(r["frames_near"] for r in near),
            "near_reasons": dict(sorted(reasons.items(), key=lambda kv: -kv[1])),
            "near_to_arrival_median_s": (round(statistics.median(to_arrive), 1)
                                         if to_arrive else None),
            "target_contacts": sum(r["target_contacts"] for r in ok)}


def judge():
    out = {}
    for arm in ARMS:
        for kind in KINDS:
            rows = rows_of(arm, kind)
            if rows is not None:
                out[f"{arm}-{kind}"] = stats(rows)
    verdict = {}
    a0 = out.get("A0-graze")
    if a0 and a0["centred_near"]:
        verdict["C1"] = a0["judged_rate_of_near"] <= C1_MAX
    print(json.dumps({"stats": out, "verdict": verdict}, indent=1))
    return out, verdict


def main(argv):
    if argv[:1] == ["judge"]:
        judge()
        return
    kind = argv[argv.index("--kind") + 1] if "--kind" in argv else "graze"
    if kind not in KINDS:
        raise SystemExit(f"--kind must be one of {KINDS}")
    for arm in [a for a in argv if a in ARMS]:
        print(f"{arm} {kind}: {run_arm(arm, kind)}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
