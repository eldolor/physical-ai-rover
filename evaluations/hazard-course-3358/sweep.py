# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/hazard-course-3358/sweep.py

3.358.A (`docs/plans/ros-alignment/3.358-hazard-course.md`): `dev` as it is,
on the simulated hazard course (`SIM_MAP=hazard_course`,
`sim/maps/hazard_course.py`), judged against E1-E5. In process, through
MissionRunner -> ExploreAgent -> the safety layer -> MockRobot, as the
Rover ran on 2026-12-09: policy `explore`, camera hazards
(`explore_hazards="camera"`), the camera tilted -15 deg while driving,
perception's sightings (`PerceptionSight` over `FrameReportedPipeline`),
`found` only from a confirmed arrival (`brain/arrival.py`), no 0.9 m found
list on the frames. The course's camera model is on: a dumbbell reads as
"toy car" and its range is a floor cast with a pitch error.

3.237's lidar-only body (`L`: the floor band withheld from the veto, as the
Rover), its nav2 stand-in (`LidarNav`: walls and what the lidar sees, hazard
zones grown by the half-width) and its ground-truth judge
(`tests/footprint_sweep.py`'s rectangle, a contact within 1 cm, counted again
after 3 cm) are reused from `evaluations/explore3-3237/sweep.py`.

Starts: STARTS seeded jitters of the course's start beside the right-hand
dumbbell (up to JITTER_M each way and JITTER_DEG of heading); start k also
seeds the camera's pitch error with k.

How each criterion is read here (written before the run, 2026-12-12):
  E1  camera hazards added over the mission (`HazardList.added["camera"]`;
      every camera hazard on this course is a dumbbell's): <= 6 per mission.
  E2  after the robot's centre has first come within 1 m of a dumbbell's
      centre, every live camera hazard nearest that dumbbell lies within
      0.15 m of its centre, sampled after every tick.
  E3  outcome `found` (a confirmed arrival) on >= 9 of 10 starts.
  E4  0 contacts with anything (judge's events, low and other) over E3's starts.
  E5  steps whose action is LEFT or RIGHT: under 30 % of steps, per
      mission. A step is a tick whose action is not WAIT or STOP (amendment
      2: WAIT polls a goal nav2 is driving). The share of all ticks and the
      time the wheels pivoted are reported beside it.

    python evaluations/hazard-course-3358/sweep.py A0
    python evaluations/hazard-course-3358/sweep.py judge

Rows go to results/<arm>.jsonl. On the desktop wrap it in
`python tools/desktop_lock.py shared --why 3.358.A -- ...`.
"""

import importlib.util
import json
import logging
import math
import os
import random
import statistics
import sys
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RESULTS = Path(__file__).with_name("results")
HOUSE = "hazard_course"
ARMS = ("A0",)
STARTS = 10
JITTER_M = 0.05
JITTER_DEG = 20
TILT_DEG = -15.0                  # ROBOT_CAMERA_TILT_DEG on 12-09
LIMIT_S = 1200.0
TICK_CAP = 5000
PITCH_SIGMA_DEG = 1.0              # the course's stand-in (sim/maps/hazard_course.py)
WORKERS = int(os.environ.get("SWEEP_WORKERS", "4"))
CELL_M = 0.30
# The criteria's bars (3.358, written 2026-12-09).
E1_MAX = 6
E2_MET_M, E2_MAX_M = 1.0, 0.15
E3_MIN = 9
E4_MAX = 0
E5_MAX = 0.30
TURNS = ("LEFT", "RIGHT")
# Amendment 2: not steps. WAIT is a poll while a goal drives, STOP a halt.
NOT_STEPS = ("WAIT", "STOP")


def _load_3237():
    if "sweep3237" in sys.modules:
        return sys.modules["sweep3237"]
    spec = importlib.util.spec_from_file_location(
        "sweep3237", ROOT / "evaluations" / "explore3-3237" / "sweep.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sweep3237"] = mod
    spec.loader.exec_module(mod)
    return mod


def starts():
    """(k, x, y, heading) for STARTS seeded jitters of the course's start."""
    from sim.maps import hazard_course as hc
    rng = random.Random("3358-starts")
    j = JITTER_M / CELL_M
    return [(k, round(hc.START[0] + rng.uniform(-j, j), 4), round(hc.START[1] + rng.uniform(-j, j), 4),
             rng.randrange(-JITTER_DEG, JITTER_DEG + 1, 5) % 360) for k in range(STARTS)]


def world_for(k):
    """The course with start k's pitch-error seed; no grazing target."""
    from sim.maps.hazard_course import build_hazard_course_world
    for var in ("SIM_LIDAR_GRAZE", "SIM_FLOOR_RANGE_SIGMA", "SIM_LOW_SCATTER", "SIM_START_TURN_DEG"):
        os.environ.pop(var, None)
    world = build_hazard_course_world(pitch_sigma_deg=PITCH_SIGMA_DEG, seed=k)
    world.map_name = HOUSE
    return world


class Placement:
    """E2: per dumbbell, when the robot first came within E2_MET_M of it and
    the worst distance of a live camera hazard nearest it after that."""

    def __init__(self, world, agent_fn, dumbbells):
        self.world, self.agent_fn = world, agent_fn
        self.centres = [((c[0] + 0.5) * CELL_M, (c[1] + 0.5) * CELL_M) for c in dumbbells]
        self.met_s = [None] * len(dumbbells)
        self.worst_m = [0.0] * len(dumbbells)
        self.samples = [0] * len(dumbbells)
        self.bad = [0] * len(dumbbells)
        self.marked = [False] * len(dumbbells)     # a live hazard nearest it, last sample

    def sample(self):
        w = self.world
        here = (w.x * CELL_M, w.y * CELL_M)
        for i, c in enumerate(self.centres):
            if self.met_s[i] is None and math.dist(here, c) <= E2_MET_M:
                self.met_s[i] = round(w.sim_time, 1)
        agent = self.agent_fn()
        hz = getattr(agent, "hazards", None)
        if hz is None:
            return
        now = w.sim_time
        # Lapsed hazards are not live (review); filtered here, never expired
        # through the list, which would move its revision under the agent.
        points = [(h[1], h[2]) for h in hz._items if h[4] == "camera" and now - h[3] <= h[6]]
        mine = [[] for _ in self.centres]
        for p in points:
            i = min(range(len(self.centres)), key=lambda k: math.dist(p, self.centres[k]))
            mine[i].append(math.dist(p, self.centres[i]))
        for i in range(len(self.centres)):
            if self.met_s[i] is None:
                continue
            self.samples[i] += 1
            self.marked[i] = bool(mine[i])
            worst = max(mine[i], default=0.0)
            self.worst_m[i] = max(self.worst_m[i], worst)
            if worst > E2_MAX_M:
                self.bad[i] += 1


def run(args):
    try:
        return _run(args)
    except Exception as e:  # noqa: BLE001 -- one failed mission must not lose the arm
        arm, k, x, y, heading = args
        return {"arm": arm, "k": k, "x": x, "y": y, "heading": heading,
                "error": f"{type(e).__name__}: {e}"}


def _run(args):
    import functools

    from brain.explore_sight import PerceptionSight
    from brain.arrival import geometry_identity
    from brain.perceive import FrameReportedPipeline
    from control.mission_runner import MissionRunner
    from sim.maps import hazard_course as hc
    from sim.mock_world import MockWorld

    logging.disable(logging.WARNING)
    arm, k, x, y, heading = args
    s37 = _load_3237()
    world = world_for(k)
    world.x, world.y = x, y
    world.theta = math.radians(heading - 90)
    target = hc.TARGET
    target_cells = [c for c, n in world.objects.items() if n == target]
    low = set(s37.low_of(world))
    judge = s37.Judge(world, low, set(world.objects) - low)
    robot = s37.build_robot("L", world)
    robot.tilt_deg = TILT_DEG
    frame_fn = robot.get_camera_frame

    def sim_frame():
        # Provenance, as 3.374's sweep (the geometry judges identity), and no
        # `objects_visible`: a real camera has no 0.9 m found list.
        frame = frame_fn()
        frame.setdefault("metadata", {"source": "sim"})
        frame.pop("objects_visible", None)
        return frame
    robot.get_camera_frame = sim_frame
    step = robot.step
    motion_s = {"forward": 0.0, "astern": 0.0, "pivot": 0.0, "still": 0.0}

    def checked(dt):
        judge.cmd = (robot._cmd_left_rad_s, robot._cmd_right_rad_s)
        motion_s[judge._motion()] += dt
        if any(judge.cmd):
            robot.tilt_deg = TILT_DEG        # 3.237 amendment 3: driven tilted
        out = step(dt)
        judge.check()
        return out
    robot.step = checked
    holder = {}
    nav = s37.lidar_nav(robot, zones_fn=lambda: getattr(holder.get("agent"), "zones", ()))
    sight = PerceptionSight(FrameReportedPipeline(target),
                            identity_fn=functools.partial(geometry_identity, target=target))
    runner = MissionRunner(robot, policy="explore", vision_fn=sight, navigator=nav,
                           world=MockWorld(world), target_object=target,
                           explore_hazards="camera",
                           mission_time_limit_s=LIMIT_S, clock=lambda: world.sim_time,
                           idle=robot.pass_time)
    t0 = time.time()
    runner.start()
    holder["agent"] = runner.agent
    place = Placement(world, lambda: holder.get("agent"), hc.dumbbell_cells())
    actions = {}
    ticks = 0
    while ticks < TICK_CAP:
        done = runner._ticks
        more = runner.tick()
        ticks += 1
        a = getattr(runner, "_last_action", None)
        # Only a tick that completed a step sets `_last_action` (review): an
        # early return keeps the last one, which must not count again.
        if a and runner._ticks != done:
            actions[str(a)] = actions.get(str(a), 0) + 1
        place.sample()
        if not more:
            break
    s = runner.status()
    agent = runner.agent
    acted = sum(v for a, v in actions.items() if a not in NOT_STEPS)
    turns = sum(actions.get(t, 0) for t in TURNS)
    end_m = min((s37._point_square(world.x, world.y, c) * CELL_M for c in target_cells),
                default=math.inf)
    verdicts = s.get("arrival_verdicts") or []
    hz = agent.hazards
    return {"arm": arm, "k": k, "x": x, "y": y, "heading": heading,
            "sight_from": agent.sight_from,
            "outcome": s.get("outcome"), "sim_s": round(world.sim_time, 1),
            "ticks": ticks, "capped": ticks >= TICK_CAP,
            "end_target_m": round(end_m, 3),
            "arrivals_judged": verdicts[-1].get("n", len(verdicts)) if verdicts else 0,
            # E1
            "camera_hazards": (hz.added or {}).get("camera", 0) if hz is not None else None,
            "hazards_live_end": len(hz) if hz is not None else None,
            "hazards_inside": getattr(agent, "hazards_inside", None),
            "hazards_swept": getattr(agent, "hazards_swept", None),
            "pitch_sigma_deg": world.camera_range_error.pitch_sigma_deg,
            "casts": world.camera_range_error.cast_n, "casts_dropped": world.camera_range_error.dropped,
            # E2
            "met_s": place.met_s, "worst_m": [round(v, 3) for v in place.worst_m],
            "e2_samples": place.samples, "e2_bad": place.bad, "e2_marked_end": place.marked,
            # E4
            "low_contacts": judge.low_events, "other_contacts": judge.other_events,
            "low_by_motion": judge.by_motion,
            # What was touched, by label (a wall: "wall").
            "touched": sorted({world.objects.get(c, "wall") for c in judge.touching}),
            # E5
            "actions": actions, "acted": acted, "turns": turns,
            "turn_share": round(turns / acted, 3) if acted else None,
            "turn_share_all_ticks": round(turns / ticks, 3) if ticks else None,
            "motion_s": {m: round(v, 1) for m, v in motion_s.items()},
            "hazard_moves_refused": getattr(agent, "hazard_moves_refused", None),
            "goals_sent": getattr(agent, "goals_sent", None),
            "wall_s": round(time.time() - t0, 1)}


def tasks(arm):
    return [(arm, k, x, y, h) for k, x, y, h in starts()]


def job(args):
    row = run(args)
    print(f"{row['arm']} k={row['k']} {row.get('outcome')!s:16} hazards {row.get('camera_hazards')} "
          f"turns {row.get('turn_share')} contacts {row.get('low_contacts')}/{row.get('other_contacts')} "
          f"{row.get('error') or ''}{row.get('wall_s')} s", file=sys.stderr, flush=True)
    return row


def run_arm(arm):
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{arm}.jsonl"
    rows = []
    with Pool(WORKERS, maxtasksperchild=1) as pool:
        for row in pool.imap_unordered(job, tasks(arm)):
            rows.append(row)
    rows.sort(key=lambda r: r["k"])
    with path.open("w") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")
    return path


def rows_of(arm):
    path = RESULTS / f"{arm}.jsonl"
    if not path.exists():
        return None
    return [json.loads(line) for line in path.open() if line.strip()]


def stats(rows):
    """One arm's numbers and E1-E5's verdicts. A mission that errored enters
    no rate and fails every criterion it would have been judged on."""
    ok = [r for r in rows if not r.get("error")]
    errors = len(rows) - len(ok)
    hazards = [r["camera_hazards"] for r in ok]
    pairs = [(r["worst_m"][i], r["e2_bad"][i], r["e2_samples"][i])
             for r in ok for i in range(len(r["met_s"])) if r["met_s"][i] is not None]
    found = sum(1 for r in ok if r["outcome"] == "found")
    contacts = sum(r["low_contacts"] + r["other_contacts"] for r in ok)
    shares = [r["turn_share"] for r in ok if r["turn_share"] is not None]
    out = {
        "n": len(rows), "errors": errors,
        "outcomes": {o: sum(1 for r in ok if str(r["outcome"]) == o)
                     for o in sorted({str(r["outcome"]) for r in ok})},
        "camera_hazards": {"median": statistics.median(hazards) if hazards else None,
                           "min": min(hazards, default=None), "max": max(hazards, default=None),
                           "missions_within": sum(1 for h in hazards if h <= E1_MAX)},
        "e2_pairs_met": len(pairs),
        "e2_pairs_within": sum(1 for w, _, _ in pairs if w <= E2_MAX_M),
        "e2_pairs_unmarked_end": sum(1 for r in ok for i in range(len(r["met_s"]))
                                     if r["met_s"][i] is not None and not r["e2_marked_end"][i]),
        "e2_worst_m_median": round(statistics.median([w for w, _, _ in pairs]), 3) if pairs else None,
        "e2_bad_sample_share": (round(sum(b for _, b, _ in pairs) / sum(n for _, _, n in pairs), 3)
                                if pairs and sum(n for _, _, n in pairs) else None),
        "found": found,
        "contacts": contacts,
        "low_contacts": sum(r["low_contacts"] for r in ok),
        "other_contacts": sum(r["other_contacts"] for r in ok),
        "turn_share": {"median": round(statistics.median(shares), 3) if shares else None,
                       "max": max(shares, default=None),
                       "missions_under": sum(1 for v in shares if v < E5_MAX)},
        "hazard_moves_refused": sum(r["hazard_moves_refused"] or 0 for r in ok),
        "capped": sum(1 for r in ok if r.get("capped")),
    }
    verdict = {
        "E1": not errors and bool(ok) and all(h <= E1_MAX for h in hazards),
        "E2": not errors and bool(pairs) and all(w <= E2_MAX_M for w, _, _ in pairs),
        "E3": found >= E3_MIN and len(rows) == STARTS,
        "E4": not errors and bool(ok) and contacts <= E4_MAX,
        "E5": not errors and bool(shares) and len(shares) == len(ok) and all(v < E5_MAX for v in shares),
    }
    return out, verdict


def judge():
    out = {}
    for arm in ARMS:
        rows = rows_of(arm)
        if rows is not None:
            st, verdict = stats(rows)
            out[arm] = {"stats": st, "verdict": verdict}
    print(json.dumps(out, indent=1))
    return out


def main(argv):
    if argv[:1] == ["judge"]:
        judge()
        return
    for arm in [a for a in argv if a in ARMS]:
        print(f"{arm}: {run_arm(arm)}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
