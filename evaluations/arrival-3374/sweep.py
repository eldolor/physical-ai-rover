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

Arms: A0 dev as is, camera tilt 0 (3.374.A runs A0 `graze`: C1). 3.374.B:
A1 the camera at tilt -15 alone (B1); A2 tilt -15 with `arrival_low_target`
on (B2-B5) and the frames' pixel boxes (`SIM_DETECTION_BOX=on`; A0 and A1
draw none, as dev). `--look` (C6) places a look-alike in each house: an
object the detector reports under the target's label, at the target's kind,
which the geometry's identity check knows by its own name. 3.374.C: A3 is
A2 with `explore_floor_range` on, so explore's sightings take the camera's
floor range that arrival already reads.

    python evaluations/arrival-3374/sweep.py A0 A2 [--kind graze|low|tall] [--look]
    python evaluations/arrival-3374/sweep.py A2 --kind graze --rerun
    python evaluations/arrival-3374/sweep.py judge

Rows go to results/<arm>-<kind>.jsonl, with `--rerun` to results/rerun-c/
(the committed rows are kept). On the desktop wrap it in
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
RERUN = RESULTS / "rerun-c"          # 3.374.C, amendment 4: B's baselines on C's code
CELL_M = 0.30
LOW_TARGET_M = 0.10
KINDS = ("graze", "low", "tall")
ARMS = ("A0", "A1", "A2", "A3")
# 3.374.B: each arm's camera tilt (up positive), `arrival_low_target`, and
# whether frames carry pixel boxes.
ARM_SPEC = {"A0": (0.0, "off", False), "A1": (-15.0, "off", False), "A2": (-15.0, "on", True),
            "A3": (-15.0, "on", True)}
# 3.374.C (amendment 3): A3 is A2 with 3.365's `explore_floor_range` on too.
FLOOR_RANGE = {"A3": "on"}
# The simulator's own camera (sim/grid_world.py: lens 0.210 m up, 0.039 m
# ahead of the centre, 15 deg mount, 60 deg field), handed to the brain as
# its floor geometry: the brain's default field is the Rover's 66 deg.
SIM_CAMERA = {"height_m": 0.210, "ahead_m": 0.039, "mount_pitch_deg": 15.0,
              "hfov_deg": 60.0, "max_range_m": 1.8}
LOOK = "look-alike"
LOOK_MIN_M = 1.5                     # from the target, and 1 m from every start
SALT = "r2-"
WORKERS = int(os.environ.get("SWEEP_WORKERS", "4"))
NEAR_M = 0.6                         # "centred within 0.6 m" (C1, C2, C4)
C1_MAX = 0.20                        # C1: arrival judged on at most 20% of them
C2_MIN = 0.80                        # C2: arrival judged on at least 80% of them
C3_GAIN = 0.30                       # C3: found rate at least A0's plus 30 points
C4_MAX_S = 15.0                      # C4: median first-gate-within-0.6 m to arrival
C6_GAIN = 0.05                       # C6: wrong arrivals at most A0's plus 5 points
C7_BAND = 0.05                       # C7: tall found rate within 5 points of A0's
G4_MIN = 17                          # G4: A3's arrivals within 15 s, graze and low (A2: 15)
G1_BAND = 0.05                       # G1: A3's found rate at least A2's less 5 points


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


def _env(kind, target, look=False):
    """The world's environment for this kind: the grazing label (and the
    look-alike's, `--look`), or none."""
    if kind == "graze":
        os.environ["SIM_LIDAR_GRAZE"] = target + (f",{LOOK}" if look else "")
    else:
        os.environ.pop("SIM_LIDAR_GRAZE", None)
    os.environ.pop("SIM_LIDAR_GRAZE_SEED", None)
    os.environ.pop("SIM_FLOOR_RANGE_SIGMA", None)


def world_for(house, kind, look=False):
    """3.237's house (its scatter), the target placed per kind; `look`
    adds the look-alike (`place_look`)."""
    s37 = _load_3237()
    target = target_of(house, kind)
    s37.TARGET = target
    _env(kind, target, look)
    world = s37.house_world(house, False)
    if kind == "low" and target == "red backpack":
        heights = dict(world.object_heights or {})
        heights["red backpack"] = LOW_TARGET_M
        world.object_heights = heights
    if look:
        place_look(world, house, kind, target)
    return world, target


def place_look(world, house, kind, target):
    """C6: one look-alike on a free cell, seeded by the house: reachable, at
    least LOOK_MIN_M from the target and 1 m from every start, cutting off
    no free cell (3.237's scatter rule), at the target's height."""
    import random
    s37 = _load_3237()
    starts = s37.starts(house, False, salt=SALT)
    rng = random.Random(f"3374-look-{house}")
    start = (world.robot_x, world.robot_y)
    base = s37.reachable(world, start, set(world.objects))
    targets = [c for c, n in world.objects.items() if n == target]
    cells = sorted(base)
    rng.shuffle(cells)
    for c in cells:
        if any(math.dist(c, t) * CELL_M < LOOK_MIN_M for t in targets):
            continue
        if any(math.dist((c[0] + 0.5, c[1] + 0.5), (x, y)) * CELL_M < 1.0 for x, y, _ in starts):
            continue
        if s37.reachable(world, start, set(world.objects) | {c}) != base - {c}:
            continue
        objects = dict(world.objects)
        objects[c] = LOOK
        world.objects = objects
        heights = dict(world.object_heights or {})
        if target in heights or kind == "low":
            heights[LOOK] = heights.get(target, LOW_TARGET_M)
        world.object_heights = heights
        return c
    raise RuntimeError(f"{house}: no cell for the look-alike")


def _truth_m(world, cells):
    """Ground truth: the body's centre to the nearest point of the target's
    cells, in metres."""
    s37 = _load_3237()
    return min((s37._point_square(world.x, world.y, c) * CELL_M for c in cells),
               default=math.inf)


class _Frames:
    """Every frame `ArrivalCheck.observe` judged, with the ground truth
    beside it. Installed on the class in the worker (one job a process)."""

    def __init__(self, world, cells, centre_deg, look_cells=()):
        self.world, self.cells, self.centre_deg = world, cells, centre_deg
        self.look_cells = list(look_cells)
        self.rows = []

    def record(self, scene, readout):
        p = scene.get("_perception") or {}
        bearing = p.get("bearing_deg")
        truth = _truth_m(self.world, self.cells)
        centred = (p.get("status") == "detected" and bearing is not None
                   and not p.get("pan_deg") and abs(float(bearing)) <= self.centre_deg)
        wrong = False
        if readout.get("state") == "arrived" and self.look_cells:
            # C6: arrived where the look-alike is nearer than the target.
            wrong = _truth_m(self.world, self.look_cells) < truth
        self.rows.append({"t": round(self.world.sim_time, 2), "state": readout.get("state"),
                          "wrong": wrong, "range_from": readout.get("range_from"),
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


class _Lines(logging.Handler):
    """B5 (C8): counts brain.arrival's `arrival_frame` lines."""

    def __init__(self):
        super().__init__(logging.INFO)
        self.n = 0
        self.missions = set()

    def emit(self, record):
        msg = record.getMessage()
        if msg.startswith("arrival_frame "):
            self.n += 1
            try:
                self.missions.add(json.loads(msg[len("arrival_frame "):]).get("mission"))
            except ValueError:
                pass


def run(args):
    try:
        return _run(args)
    except Exception as e:  # noqa: BLE001 -- one failed mission must not lose the arm
        arm, kind, house, x, y, heading = args[:6]
        return {"arm": arm, "kind": kind, "house": house, "x": x, "y": y, "heading": heading,
                "error": f"{type(e).__name__}: {e}"}


def _run(args):
    import functools

    from brain.arrival import ARRIVAL_CENTRE_DEG, geometry_identity
    from brain.explore_sight import PerceptionSight
    from brain.perceive import FrameReportedPipeline
    from control.mission_runner import MissionRunner
    from sim.mock_world import MockWorld

    # Quiet, but brain.arrival's B5 line is counted (C8).
    logging.getLogger().setLevel(logging.CRITICAL)
    lines = _Lines()
    alog = logging.getLogger("brain.arrival")
    alog.setLevel(logging.INFO)
    alog.propagate = False
    alog.addHandler(lines)
    arm, kind, house, x, y, heading = args[:6]
    look = len(args) > 6 and bool(args[6])
    tilt, low_target, boxes = ARM_SPEC[arm]
    if boxes:
        os.environ["SIM_DETECTION_BOX"] = "on"
    else:
        os.environ.pop("SIM_DETECTION_BOX", None)
    s37 = _load_3237()
    world, target = world_for(house, kind, look)
    world.x, world.y = x, y
    world.theta = math.radians(heading - 90)
    cells = [c for c, n in world.objects.items() if n == target]
    low = set(s37.low_of(world))
    judge = s37.Judge(world, low, set(world.objects) - low)
    robot = s37.build_robot("L", world)
    robot.tilt_deg = tilt                   # B1 (A1, A2): open loop, held
    look_cells = [c for c, n in world.objects.items() if n == LOOK]
    frame_fn = robot.get_camera_frame

    def sim_frame():
        # Provenance, as the board's rendered frames carry it: without it the
        # geometry cannot judge an identity (3.143's SimRobot).
        # And no `objects_visible`: that is the simulator's 0.9 m "found"
        # (`SIM_PERCEPTION_RANGE_CELLS`), which a real camera does not have
        # and which ended the first smoke run `found` with no arrival.
        if tilt:
            # B1: the Rover's tilt is open loop with the gimbal off, held for
            # the whole find; the sim's looks level it (3.220.C), so it is set
            # again before each frame, and the frame carries it as the board's
            # does (render=False draws no picture, so no `tilt_deg` beside it).
            robot.tilt_deg = tilt
        frame = frame_fn()
        if tilt:
            frame["tilt_deg"] = tilt
        frame.setdefault("metadata", {"source": "sim"})
        frame.pop("objects_visible", None)
        if look_cells and isinstance(frame.get("detections"), list):
            # C6: the detector takes the look-alike for the target; the
            # geometry's identity check reads the true names (`_truth`).
            frame["_truth"] = frame["detections"]
            frame["detections"] = [{**d, "label": target} if d.get("label") == LOOK else d
                                   for d in frame["detections"]]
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
    frames = _Frames(world, cells, ARRIVAL_CENTRE_DEG, look_cells)
    _install(frames)
    holder = {}
    nav = s37.lidar_nav(robot, zones_fn=lambda: getattr(holder.get("agent"), "zones", ()))
    def identity(frame):
        if "_truth" in frame:
            frame = {**frame, "detections": frame["_truth"]}
        return geometry_identity(frame, target=target)
    sight = PerceptionSight(FrameReportedPipeline(target), identity_fn=identity)
    runner = MissionRunner(robot, policy="explore", vision_fn=sight, navigator=nav,
                           world=MockWorld(world), target_object=target,
                           mission_time_limit_s=s37.LIMIT_S, clock=lambda: world.sim_time,
                           idle=robot.pass_time, arrival_low_target=low_target,
                           explore_floor_range=FLOOR_RANGE.get(arm, "off"),
                           floor_camera=SIM_CAMERA if low_target == "on" else None)
    runner.mission_id = f"{arm}-{kind}-{house}-{x}-{y}-{heading}"
    t0 = time.time()
    runner.start()
    holder["agent"] = runner.agent
    ticks = 0
    while runner.tick() and ticks < s37.TICK_CAP:
        ticks += 1
    s = runner.status()
    rows = frames.rows
    near = [r for r in rows if r["near"]]
    gate_near = [r for r in rows if r["detected"] and r["truth_m"] <= NEAR_M]
    arrived = [r for r in rows if r["state"] == "arrived"]
    reasons = {}
    for r in near:
        if r["state"] != "arrived":
            key = (r["reason"] or "").split(":")[0][:60]
            reasons[key] = reasons.get(key, 0) + 1
    verdicts = s.get("arrival_verdicts") or []
    alog.removeHandler(lines)
    return {"arm": arm, "kind": kind, "house": house, "target": target, "look": look,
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
            "first_gate_near_s": gate_near[0]["t"] if gate_near else None,
            "arrival_lines": lines.n,
            "arrived_wrong": sum(r["wrong"] for r in rows),
            "arrived_from": {k: sum(1 for r in arrived if r["range_from"] == k)
                             for k in sorted({str(r["range_from"]) for r in arrived})},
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


def tasks(arm, kind, look=False):
    s37 = _load_3237()
    out = []
    for house in s37.HOUSES:
        s37.TARGET = target_of(house, kind)
        _env(kind, s37.TARGET)
        for x, y, heading in s37.starts(house, False, salt=SALT):
            out.append((arm, kind, house, x, y, heading, look))
    return out


def name_of(arm, kind, look=False):
    return f"{arm}-{kind}" + ("-look" if look else "")


def job(args):
    row = run(args)
    print(f"{row['arm']} {row['kind']:5} {row['house']:22} {row.get('outcome')!s:20} "
          f"near {row.get('frames_near')} judged {row.get('arrivals_judged')} "
          f"{row.get('error') or ''}{row.get('wall_s')} s", file=sys.stderr, flush=True)
    return row


def run_arm(arm, kind, look=False, base=RESULTS):
    base.mkdir(exist_ok=True)
    path = base / f"{name_of(arm, kind, look)}.jsonl"
    if path.exists():       # recorded rows are never written over: move them first
        raise SystemExit(f"{path} exists; move it (or delete a stopped arm's part) first")
    todo = tasks(arm, kind, look)
    with Pool(WORKERS, maxtasksperchild=1) as pool, path.open("w") as f:
        for row in pool.imap_unordered(job, todo):
            f.write(json.dumps(row) + "\n")
            f.flush()
    return path


def rows_of(arm, kind, look=False, base=RESULTS):
    path = base / f"{name_of(arm, kind, look)}.jsonl"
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
    # C4: from the first frame over the gate within 0.6 m (centred or not).
    gate_to = [r["first_arrived_s"] - r["first_gate_near_s"] for r in ok
               if r.get("first_gate_near_s") is not None and r["first_arrived_s"] is not None
               and r["first_arrived_s"] >= r["first_gate_near_s"]]
    # C8: missions whose every judged frame logged its line (B5).
    logged = [r for r in near if "arrival_lines" in r]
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
            "target_contacts": sum(r["target_contacts"] for r in ok),
            "gate_near_to_arrival_median_s": (round(statistics.median(gate_to), 1)
                                              if gate_to else None),
            "gate_near_to_arrival_n": len(gate_to),
            "wrong_arrival_missions": sum(1 for r in ok if r.get("arrived_wrong")),
            "wrong_arrival_rate": (round(sum(1 for r in ok if r.get("arrived_wrong")) / len(ok), 3)
                                   if ok else None),
            "c8_logged_all": (sum(1 for r in logged if r["arrival_lines"] == r["frames_judged"])
                              if logged else None),
            "c8_missions": len(logged)}


def judge():
    out = {}
    for arm in ARMS:
        for kind in KINDS:
            for look in (False, True):
                rows = rows_of(arm, kind, look)
                if rows is not None:
                    out[name_of(arm, kind, look)] = stats(rows)
    verdict = {}
    a0 = out.get("A0-graze")
    if a0 and a0["centred_near"]:
        verdict["C1"] = a0["judged_rate_of_near"] <= C1_MAX
    # Amendment 2 (before any B arm ran): C2, C3 and C5 are read on each of
    # graze and low; met only when both kinds meet it.
    low_kinds = ("graze", "low")
    if all(f"A2-{k}" in out for k in low_kinds):
        verdict["C2"] = all((out[f"A2-{k}"]["judged_rate_of_near"] or 0) >= C2_MIN for k in low_kinds)
        if all(f"A0-{k}" in out for k in low_kinds):
            verdict["C3"] = all(out[f"A2-{k}"]["found_rate"] >= out[f"A0-{k}"]["found_rate"] + C3_GAIN
                                for k in low_kinds)
            verdict["C5"] = all(out[f"A2-{k}"]["target_contacts"] <= out[f"A0-{k}"]["target_contacts"]
                                for k in low_kinds)
        times = []
        for k in low_kinds:
            for r in rows_of("A2", k) or []:
                if (not r.get("error") and r.get("first_gate_near_s") is not None
                        and r["first_arrived_s"] is not None
                        and r["first_arrived_s"] >= r["first_gate_near_s"]):
                    times.append(r["first_arrived_s"] - r["first_gate_near_s"])
        verdict["C4_median_s"] = round(statistics.median(times), 1) if times else None
        verdict["C4_n"] = len(times)     # arrived missions only (review): read beside C2
        verdict["C4"] = bool(times) and statistics.median(times) <= C4_MAX_S
        verdict["C8"] = all(out[f"A2-{k}"]["c8_logged_all"] == out[f"A2-{k}"]["c8_missions"]
                            for k in low_kinds)
    if "A2-graze-look" in out and "A0-graze-look" in out:
        a2w, a0w = out["A2-graze-look"]["wrong_arrival_rate"], out["A0-graze-look"]["wrong_arrival_rate"]
        verdict["C6"] = None if a2w is None or a0w is None else a2w <= a0w + C6_GAIN
    if "A2-tall" in out and "A0-tall" in out:
        verdict["C7"] = abs(out["A2-tall"]["found_rate"] - out["A0-tall"]["found_rate"]) <= C7_BAND
    if any(name.startswith("A3-") for name in out):
        verdict["C"] = judge_c(out)
    print(json.dumps({"stats": out, "verdict": verdict}, indent=1))
    return out, verdict


def gate_seconds(rows):
    """C4's seconds, a mission's start to its seconds: the first detected
    frame within 0.6 m to arrival, over the missions that arrived."""
    return {(r["kind"], r["house"], r["x"], r["y"], r["heading"]):
            r["first_arrived_s"] - r["first_gate_near_s"] for r in rows
            if not r.get("error") and r.get("first_gate_near_s") is not None
            and r.get("first_arrived_s") is not None
            and r["first_arrived_s"] >= r["first_gate_near_s"]}


def judge_c(out):
    """3.374.C (amendments 3 and 4): C4 and C5 on A3, and the guards against
    what B won. G1, G2, G3 and C7 must hold against B's rows and against the
    rerun of those arms on C's code. A bar whose rows are missing or carry
    an error reads None: not met."""
    low_kinds = ("graze", "low")
    again = {}
    for arm, kind, look in (("A2", "graze", False), ("A2", "low", False),
                            ("A2", "graze", True), ("A0", "tall", False)):
        rows = rows_of(arm, kind, look, RERUN)
        if rows is not None:
            again[name_of(arm, kind, look)] = stats(rows)

    def have(where, *names):
        return all(n in where and where[n]["n"] == 55 and where[n]["errors"] == 0 for n in names)

    def both(names, holds):
        """`holds(baseline)` on B's rows and on the rerun; None: rows missing."""
        if not (have(out, *names) and have(again, *names)):
            return None
        return holds(out) and holds(again)
    v = dict.fromkeys(("C4", "C2", "C5", "C7", "G1", "G2", "G3", "G4", "F1"))
    # The rerun's own numbers, printed beside the verdict that reads them.
    v["rerun"] = {name: {k: s[k] for k in ("n", "errors", "found", "target_contacts",
                                           "wrong_arrival_missions")}
                  for name, s in again.items()}
    if have(out, "A3-graze", "A3-low"):
        a3 = {k: out[f"A3-{k}"] for k in low_kinds}
        a2 = ("A2-graze", "A2-low")
        new = gate_seconds([r for k in low_kinds for r in rows_of("A3", k)])
        within = sum(s <= C4_MAX_S for s in new.values())
        v.update(C4_median_s=round(statistics.median(new.values()), 1) if new else None,
                 C4_n=len(new), within_15_s=within)
        # The start that stands still: no graze or low mission at the tick cap.
        v["F1"] = all(s["capped"] == 0 for s in a3.values())
        v["C4"] = bool(new) and statistics.median(new.values()) <= C4_MAX_S
        v["C2"] = all((s["judged_rate_of_near"] or 0) >= C2_MIN for s in a3.values())
        if have(out, "A0-graze", "A0-low"):
            v["C5"] = all(a3[k]["target_contacts"] <= out[f"A0-{k}"]["target_contacts"]
                          for k in low_kinds)
        v["G1"] = both(a2, lambda b: all(
            a3[k]["found"] >= b[f"A2-{k}"]["found"] - G1_BAND * 55 for k in low_kinds))
        v["G3"] = both(a2, lambda b: all(
            a3[k]["target_contacts"] <= b[f"A2-{k}"]["target_contacts"] for k in low_kinds))
        if have(again, *a2):
            old = gate_seconds([r for k in low_kinds for r in rows_of("A2", k, False, RERUN)])
            v["rerun_within_15_s"] = sum(s <= C4_MAX_S for s in old.values())
            v["rerun_median_s"] = round(statistics.median(old.values()), 1) if old else None
            v["G4"] = within >= max(G4_MIN, v["rerun_within_15_s"] + 2)
            pairs = sorted(old.keys() & new.keys())
            v["paired_n"] = len(pairs)
            if pairs:
                v["paired_A2_s"] = round(statistics.median(old[k] for k in pairs), 1)
                v["paired_A3_s"] = round(statistics.median(new[k] for k in pairs), 1)
    if have(out, "A3-tall"):
        v["C7"] = both(("A0-tall",), lambda b: abs(
            out["A3-tall"]["found"] - b["A0-tall"]["found"]) <= C7_BAND * 55)
    if have(out, "A3-graze-look"):
        v["G2"] = both(("A2-graze-look",), lambda b: out["A3-graze-look"]["wrong_arrival_missions"]
                       <= b["A2-graze-look"]["wrong_arrival_missions"])
    return v


def main(argv):
    if argv[:1] == ["judge"]:
        judge()
        return
    arms, kind, flags, left = [], "graze", set(), list(argv)
    while left:
        word = left.pop(0)
        if word == "--kind":
            kind = left.pop(0) if left else None
        elif word in ("--look", "--rerun"):
            flags.add(word)
        elif word in ARMS:
            arms.append(word)
        else:       # a misspelt --rerun would write over B's committed rows
            raise SystemExit(f"unknown argument {word!r}")
    if kind not in KINDS:
        raise SystemExit(f"--kind must be one of {KINDS}")
    look = "--look" in flags
    for arm in arms:
        path = run_arm(arm, kind, look, RERUN if "--rerun" in flags else RESULTS)
        print(f"{arm} {kind}: {path}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
