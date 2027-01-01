# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.460.C's finds, bars 1, 2, 3, 5, 6, 11 and 12. SIMULATOR: no detector runs
here. A stand-in makes the answers, so this proves the wiring only. The sample
and the stand-in's errors were written in the plan (C6, C7, C10) before any of
this code; what it left open is fixed here, before the first run.

    python evaluations/real-sightings-3460/finds.py run OUT.jsonl --seed S [--finds 60|80] [--low on|off] [--part I/N]
    python evaluations/real-sightings-3460/finds.py score OUT.jsonl ... [--finds 60|80]
    python evaluations/real-sightings-3460/finds.py same OLD.jsonl NEW.jsonl
    python evaluations/real-sightings-3460/finds.py off OUT.json --seed S [--tree DIR] [--part I/N]

Each find is the whole path: MissionRunner, explore, safety, MockRobot, and nav2
in miniature driving through the veto (`tests/dock_sweep.py`), on B's three
houses with their low things. The target is a low thing whose name is in no
other label. Explore sees by the same stand-in (`PerceptionSight`), and the
arrival's identity is the simulator's own.

`--low`: explore's floor range and the low arrival, both off as shipped. With
them off no find of a thing under the lidar's plane ends `found`, so bar 5
would compare nothing with nothing; `on` (the default here) is the sample.

Time. Perception takes PERCEIVE_S (the Jetson's median, 3.33) and a tick is
followed by the brain's own wait, TICK_S. A timeout passes TIMEOUT_S, the drills'
deadline: one frame in 20 is there to test bar 3, and at the shipped 20 s each
it would take about half of every mission.

Arms, for the 20 finds a house that have a second one (bar 5). `sight`: this
step's store. `full`: the simulator's own inventory, `inventory_sight` off and
every object it sees fed with no error. The first finds draw the same errors,
so they drive alike (`same_first`); the second finds start from one other
place, each with its own first find's store and map. `empty` (M231, not judged):
the `sight` arm's second finds again with a store that holds nothing.

What counts:
  bar 2   on the store and on a shadow one holding B's earlier mission, given
          the same calls and steering nothing: a landmark with a name that was
          not asked for, lowered or with a miss pending
  bar 3   a frame that raised, timed out or was `unavailable`, after which
          either store's miss state differs
  bar 5   found, and the time to the end; a find that did not find counts as
          LIMIT_S. Every pair is kept. Under MIN_FOUND found in the full arm it
          is not met, for want of evidence (M229)
  bar 6   the simulator's own contacts, driving and turning ("BLOCKED"); `found` farther than
          FOUND_M from every thing of that name. `not_judged` splits the
          contacts by kind, by what was touched and into episodes
  bar 11  first finds: reported landmarks within MERGE_M of a thing of their name
  bar 12  first finds: of the things a joined frame sighted, those with such a
          landmark
  forgot  targets still in place, at REPORT_BELIEF or more when the find began,
          that it left under it or marked `not_found`: the second finds'
          carried ones, and the shadow's

A sample with a find missing or twice, two seeds, or `--low off` meets no bar (`met` is null). `--part` counts
from 0.

`off` is bar 1: the switch off, today's frames, a digest of each mission's moves
and saved inventory, and of how often each sensor was read (but not by the
thread that brakes at a goal's end: its reads go by the wall clock). Run it on this tree and on `dev`'s, and compare the files.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import random
import statistics
import sys
import tempfile
import threading
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(sys.argv[sys.argv.index("--tree") + 1] if "--tree" in sys.argv
            else Path(__file__).resolve().parents[2]).resolve()
sys.path.insert(0, str(ROOT))

CELL_M = 0.30
HOUSES = ("complex_house_hazards", "scaled_house", "home_first_floor")
SCATTER = 8                     # B's: low things laid in a house that has none
FINDS, SECONDS = 60, 20         # a house; 80 first finds when M229 d says so
MIN_FOUND = 30                  # M229 c: of the full arm's second finds
LIMIT_S, FOUND_M = 1200.0, 0.9  # 3.175's
TICK_CAP = 20000
FRAME = "map-3460"
SPOT_M, SPOT_S = 0.05, 5.0      # one episode of contacts
PERCEIVE_S, TICK_S, TIMEOUT_S = 0.061, 0.25, 2.0
# C10 point 2 and C7.
MISSED, REPEAT, REPEAT_M, REPEAT_DEG = 0.22, 0.5, 0.5, 30.0
OVER_FLOOR, UNAVAILABLE, TIMES_OUT = 2 / 3, 1 / 7, 1 / 20
LOW = ("explore_floor_range", "arrival_low_target")
# B's errors.
RANGE_SIGMA, BOX_SIGMA_PX, BEARING_SIGMA_DEG, FOOT_M = 0.15, 2.0, 3.0, 0.10


def first_start(k):
    """The second finds have starts 60 to 79, whatever the sample's size."""
    return k if k < 60 else k + SECONDS


def _sweep():
    import importlib.util
    spec = importlib.util.spec_from_file_location("sweep_3460", ROOT / "evaluations" / "real-sightings-3460" / "sweep.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _camera():
    from brain.floor_eye import floor_camera_of
    from control.brain_config import load_brain_config
    return floor_camera_of(load_brain_config())


def _wrap(deg):
    return (deg + 180.0) % 360.0 - 180.0


class StandIn:
    """The detector's errors over the simulator's truth, for one target.

    A real camera's frame carries no detections, so they are taken off the
    frame and kept here by its number. A thing in view reads `absent` 22% of the
    time, and in the same view the last draw repeats half the time; two
    thirds of those carry a score over the floor."""

    def __init__(self, robot, grid, target, rng):
        self.robot, self.grid, self.target, self.rng = robot, grid, target, rng
        self.truth, self.n, self.last, self.cell = {}, 0, None, None
        self.counts = Counter()
        self.draw_box = _sweep().draw_box
        real = robot.get_camera_frame

        def frame():
            f = real()
            self.n += 1
            # A headless frame names no source; these are the simulator's.
            self.truth[self.n] = {**f, "metadata": {**(f.get("metadata") or {}), "source": "sim"}}
            self.truth.pop(self.n - 64, None)
            return {**{k: v for k, v in f.items() if k not in ("detections", "objects_visible")},
                    "metadata": {**(f.get("metadata") or {}), "source": "stand-in", "standin": self.n}}
        robot.get_camera_frame = frame

    def full(self, frame):
        """The frame this one was, with the simulator's own detections."""
        return self.truth[frame["metadata"]["standin"]]

    def _missed(self, pan):
        g = self.grid
        at = (g.x * CELL_M, g.y * CELL_M, math.degrees(g.theta) + pan)
        last, rng = self.last, self.rng
        near = last is not None and math.dist(at[:2], last[0][:2]) <= REPEAT_M \
            and abs(_wrap(at[2] - last[0][2])) <= REPEAT_DEG
        # Every draw is made, used or not: the two arms stay on the same ones.
        again, fresh = rng.random() < REPEAT, rng.random() < MISSED
        missed = last[1] if near and again else fresh
        self.last = (at, missed)
        return missed

    def perceive(self, frame):
        from brain.perceive import ABSENT, DETECTED, UNAVAILABLE as NONE, Box, Candidate, Detection, Perception
        rng, self.cell = self.rng, None
        u, over = rng.random(), rng.random()
        errors = [rng.gauss(0, 1) for _ in range(4)]
        truth = self.full(frame)
        pan = float(truth.get("pan_deg") or 0.0)
        if u < TIMES_OUT:
            self.counts["timed_out"] += 1
            self.robot.pass_time(TIMEOUT_S)
            raise TimeoutError("the stand-in timed out")
        self.robot.pass_time(PERCEIVE_S)
        if u < TIMES_OUT + UNAVAILABLE:
            self.counts["unavailable"] += 1
            return Perception(status=NONE, synthesised=True, reason="the stand-in did not look")
        seen = [d for d in truth["detections"] if d["label"] == self.target]
        if not seen:
            self.counts["absent_true"] += 1
            return Perception(status=ABSENT, synthesised=True)
        if self._missed(pan):
            if over >= OVER_FLOOR:
                self.counts["absent_false_look"] += 1
                return Perception(status=ABSENT, synthesised=True)
            self.counts["absent_false_borderline"] += 1
            d = Perception(status=ABSENT, synthesised=True).as_dict()
            return SimpleNamespace(as_dict=lambda: {**d, "candidates": 1, "best_probability": 0.4})
        self.counts["detected"] += 1
        d = min(seen, key=lambda d: d["distance_m"])
        g = self.grid
        a, r = g.theta + math.radians(pan + d["bearing_deg"]), d["distance_m"] / CELL_M
        at = (g.x + r * math.cos(a), g.y + r * math.sin(a))
        self.cell = min((c for c, n in g.objects.items() if n == self.target),
                        key=lambda c: math.dist(at, (c[0] + .5, c[1] + .5)))
        self.cell_off_m = math.dist(at, (self.cell[0] + .5, self.cell[1] + .5)) * CELL_M
        bearing = d["bearing_deg"] + BEARING_SIGMA_DEG * errors[0]
        r = max(0.2, d["distance_m"] * (1 + RANGE_SIGMA * errors[1]))
        box = self.draw_box(bearing, r, g.object_heights[self.target], FOOT_M, 0.0,
                            (BOX_SIGMA_PX * errors[2], BOX_SIGMA_PX * errors[3]))
        best = Candidate(detection=Detection(box=Box(*box), label=self.target, confidence=1.0),
                         similarity=1.0, bearing_deg=pan + bearing)
        return Perception(status=DETECTED, candidates=[best], best=best, synthesised=True,
                          pan_deg=pan, tilt_known=True, image_size=(640.0, 480.0))


def targets(grid):
    """Low things whose name is in no other label: explore's own match is by
    "contains", so another thing would pass for the target."""
    labels = set(grid.objects.values())
    return [n for n in sorted({grid.objects[c] for c in grid.low_cells})
            if not any(n in other and n != other for other in labels)]


def _house(house, k, seed):
    from sim.maps import build_world
    for var in [v for v in os.environ if v.startswith("SIM_")]:
        os.environ.pop(var)
    os.environ["SIM_LOW_SCATTER"] = "" if house == HOUSES[0] else f"{SCATTER}:{seed * 100 + k}"
    return build_world(house)


def _shadow_rows(grid, target, k):
    """B's store from an earlier mission: every low thing where it stands, every
    third with votes under two names, and the target once where nothing is."""
    low = {c: grid.objects[c] for c in grid.low_cells}
    names, rows = sorted(set(low.values())), []
    for n, (c, label) in enumerate(sorted(low.items())):
        other = names[(names.index(label) + 1) % len(names)]
        rows.append({"label": label, "x_m": (c[0] + .5) * CELL_M, "y_m": (c[1] + .5) * CELL_M, "belief": 0.98,
                     "votes": {label: 3, **({other: 2} if n % 3 == 0 else {})}})
    empty = sorted(c for cells in grid.rooms.values() for c in cells
                   if c not in grid.objects and all(math.dist(c, o) > 4 for o in low)
                   and math.dist((c[0] + .5, c[1] + .5), (grid.x, grid.y)) < 8)
    if empty:
        i, j = random.Random(f"ghost-{k}").choice(empty)
        rows.append({"label": target, "x_m": (i + .5) * CELL_M, "y_m": (j + .5) * CELL_M,
                     "belief": 0.98, "votes": {target: 3}})
    return rows


def _miss_state(store):
    return {lm.id: (round(lm.score, 9), lm._pending_miss, lm._miss_pose, lm.misses,
                    dict(lm.not_found), repr(lm._absent)) for lm in store.landmarks}


def _touched(grid, event):
    """What a BLOCKED event was against, from the pose it left: the body is
    put a hair further on, looked at, and put back. Reads only."""
    x, y, theta = grid.x, grid.y, grid.theta
    try:
        if "turning" in event:
            grid.theta = theta + math.copysign(math.radians(0.05), float(event.rsplit(" of ", 1)[1].split()[0]))
        else:
            # A drive stops half a cell from what its ray meets, short of the chassis.
            on = (-1 if "backward" in event else 1) * (max(0.0, 0.5 - grid.outline_half_length) + 0.005)
            grid.x, grid.y = x + on * math.cos(theta), y + on * math.sin(theta)
        hit = {c for c in grid.solid_cells
               if grid.footprint_overlaps(grid.x, grid.y, solid=frozenset({c}), walls=False)}
        if hit & set(grid.low_cells):
            return "low"
        if hit:
            return "tall"
        return "wall" if grid.footprint_overlaps(grid.x, grid.y, solid=frozenset()) else "unknown"
    finally:
        grid.x, grid.y, grid.theta = x, y, theta


def _touches(events):
    """Counts of events and episodes. An episode is a run of one kind at one
    spot: within SPOT_M of its first event, and no more than SPOT_S after its
    last one."""
    out, runs = Counter(), []
    for kind, x, y, t, what in events:
        out[f"{kind}_events"] += 1
        out[f"{kind}_events_{what}"] += 1
        run = runs[-1] if runs else None
        if run is None or run[0] != kind or math.hypot(x - run[1], y - run[2]) > SPOT_M or t - run[3] > SPOT_S:
            runs.append(run := [kind, x, y, t, set()])
        run[3] = t
        run[4].add(what)
    for kind, _x, _y, _t, whats in runs:
        out[f"{kind}_episodes"] += 1
        out[f"{kind}_episodes_low"] += "low" in whats
    return dict(out)


def find(house, k, seed, arm, start, store, cells=None, low="on"):
    """One find. Returns (its row, the map it ended with)."""
    from brain import inventory as inv
    from brain.arrival import geometry_identity
    from brain.explore_sight import PerceptionSight
    from control.mission_runner import MissionRunner
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from tests.dock_sweep import inflated_nav_class

    class SavedMap(MockWorld):
        def get_pose(self):
            p = super().get_pose()
            return dict(p, frame_id=FRAME) if p.get("usable") else p

    second = cells is not None
    grid = _house(house, k, seed)
    names = targets(grid)
    target = names[k % len(names)]
    (cx, cy), theta = _sweep().starts(grid, 120, seed)[start]
    grid.x, grid.y, grid.theta = cx + 0.5, cy + 0.5, theta
    contacts, touches, record = [], [], grid._record

    def counted(event):
        if event.startswith("BLOCKED"):
            contacts.append(event)
            touches.append(("turning" if "turning" in event else "driving", grid.x * CELL_M, grid.y * CELL_M,
                            grid.sim_time, _touched(grid, event)))
        record(event)
    grid._record = counted
    world = SavedMap(grid)
    if second:
        world._cells = list(cells)
    robot = MockRobot(grid, render=False, exact_verbs=True)
    eye = StandIn(robot, grid, target, random.Random(f"{seed}-{house}-{k}-{second}"))
    refused = []

    def identity(f):
        said = geometry_identity(eye.full(f), target=target)
        refused.extend([grid.sim_time] * (said is False))
        return said
    sight = PerceptionSight(eye, identity_fn=identity)
    runner = MissionRunner(robot, policy="explore", navigator=inflated_nav_class()(robot), world=world,
                           target_object=target, vision_fn=sight,
                           mission_time_limit_s=LIMIT_S, clock=lambda: grid.sim_time, idle=robot.pass_time,
                           return_to_dock=False, **{switch: low for switch in LOW}, floor_camera=_camera(),
                           inventory_sight="on" if arm != "full" else "off",
                           detections_fn=None if arm != "full" else lambda f: inv.frame_detections(eye.full(f)))
    runner.inventory_prior = store.latest_for
    runner.inventory_sink = lambda report: store.save(f"{'second' if second else 'first'}-{arm}", report)

    shadow = inv.Inventory(sight=inv.SIGHT_PERCEPTION)
    shadow.seed(FRAME, {"frame_id": FRAME, "carry_seq": 1, "reported": _shadow_rows(grid, target, k)})
    things = [c for c, n in grid.objects.items() if n == target]
    sighted, tally, real = set(), Counter(), runner.inventory.observe

    def right(x, y):
        return min(math.hypot(x - (c[0] + .5) * CELL_M, y - (c[1] + .5) * CELL_M) for c in things) <= inv.MERGE_M

    def observe(dets, pose, scan, **kw):
        if arm == "full":
            return real(dets, pose, scan, **kw)
        if dets:
            sighted.add(eye.cell)
        asked = {inv._name(n) for n in kw["asked"]}
        for who, one in (("own", runner.inventory), ("shadow", shadow)):
            before = {lm.id: (lm.score, lm._pending_miss, {inv._name(n) for n in lm.names()})
                      for lm in one.landmarks}
            (real if who == "own" else shadow.observe)(dets, pose, scan, **kw)
            for lm in one.landmarks:
                score, pending, named = before.get(lm.id, (None, None, None))
                if score is None or not (lm.score < score or (lm._pending_miss is not None
                                                              and lm._pending_miss != pending)):
                    continue
                tally[f"{who}_lowered_{'asked' if named <= asked else 'not_asked'}"] += 1
    runner.inventory.observe = observe
    note, reads = runner._note_odometry, []

    def noted(*a, **kw):
        reads.append(grid.sim_time)
        return note(*a, **kw)
    runner._note_odometry = noted
    guarded = runner._guarded_vision

    def watched(frame):
        held, bad = (_miss_state(runner.inventory), _miss_state(shadow)), dict(eye.counts)
        try:
            return guarded(frame)
        finally:
            if arm != "full" and any(eye.counts[w] > bad.get(w, 0) for w in ("timed_out", "unavailable")):
                tally["no_answer_frames"] += 1
                tally["no_answer_changed"] += held != (_miss_state(runner.inventory), _miss_state(shadow))
    runner._guarded_vision = watched
    if getattr(runner.agent, "vision_fn", None) == guarded:
        runner.agent.vision_fn = watched

    began = {"shadow": {lm.id: lm.belief for lm in shadow.landmarks}, "own": {}}
    seed_own = runner.inventory.seed

    def seeded(*a, **kw):
        n = seed_own(*a, **kw)
        began["own"] = {lm.id: lm.belief for lm in runner.inventory.landmarks}
        return n
    runner.inventory.seed = seeded

    runner.start()
    ticks, path = 0, hashlib.sha256()

    def off_now():
        return min(math.dist((grid.x, grid.y), (c[0] + .5, c[1] + .5)) for c in things) * CELL_M
    nearest = off_now()
    while runner.tick() and ticks < TICK_CAP:
        ticks += 1
        nearest = min(nearest, off_now())
        path.update(f"{grid.x:.6f},{grid.y:.6f},{grid.theta:.6f};".encode())
        robot.pass_time(TICK_S)
    status, report = runner.status(), runner.inventory_report()
    off = off_now()
    rows = [d for d in report["reported"] if d["label"] == target]
    good = [d for d in rows if right(d["x_m"], d["y_m"])]

    def forgot(landmarks, who):
        """[targets in place a recall could use at the start, under
        REPORT_BELIEF at the end, marked not_found]."""
        kept = [lm for lm in landmarks if began[who].get(lm.id, 0.0) >= inv.REPORT_BELIEF
                and lm.label == target and right(lm.x, lm.y)]
        return [len(kept), sum(lm.belief < inv.REPORT_BELIEF for lm in kept),
                sum(bool(lm.not_found) for lm in kept)]

    def close_pairs(landmarks):
        """M227: [pairs of different names within RELABEL_M, those nearest to
        the same real thing]."""
        def of(lm):
            return min(grid.objects, key=lambda c: math.hypot(lm.x - (c[0] + .5) * CELL_M, lm.y - (c[1] + .5) * CELL_M))
        pairs = [(a, b) for n, a in enumerate(landmarks) for b in landmarks[n + 1:]
                 if a.label != b.label and math.hypot(a.x - b.x, a.y - b.y) <= inv.RELABEL_M]
        return [len(pairs), sum(of(a) == of(b) for a, b in pairs)]
    return {"house": house, "k": k, "seed": seed, "arm": arm, "low": low, "find": "second" if second else "first",
            "target": target, "outcome": status["outcome"], "end_reason": (status.get("end_reason") or "")[:120],
            "s": round(grid.sim_time, 1), "ticks": ticks, "capped": ticks >= TICK_CAP,
            "off_m": round(off, 2), "nearest_m": round(nearest, 2),
            "arrivals_refused": len(refused), "wrong_found": status["outcome"] == "found" and off > FOUND_M,
            "longest_read_gap_s": round(max((b - a for a, b in zip(reads, reads[1:])), default=0.0), 2),
            "contacts": len(contacts), "turning_contacts": sum("turning" in c for c in contacts), "path": path.hexdigest()[:16],
            "touches": _touches(touches),
            "sight_frames": dict(runner.sight_frames), "drawn": dict(eye.counts), "tally": dict(tally),
            "things_sighted": len(sighted),
            "things_held": sum(any(math.hypot(d["x_m"] - (c[0] + .5) * CELL_M, d["y_m"] - (c[1] + .5) * CELL_M)
                                   <= inv.MERGE_M for d in good) for c in sighted),
            "reported": len(rows), "reported_right": len(good),
            "candidates": sum(d["label"] == target for d in report["candidates"]),
            "carried_target": forgot(runner.inventory.landmarks, "own")[0],
            "forgot": forgot(runner.inventory.landmarks, "own"),
            "forgot_shadow": forgot(shadow.landmarks, "shadow") if arm != "full" else None,
            "close_pairs": close_pairs(runner.inventory.landmarks) if arm != "full" else None,
            "close_pairs_shadow": close_pairs(shadow.landmarks) if arm != "full" else None,
            }, list(world._cells)


def job(args):
    house, k, seed, low = args
    logging.disable(logging.WARNING)
    from control.inventory_store import InventoryStore
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for arm in ("sight", "full") if k < SECONDS else ("sight",):
            store = InventoryStore(os.path.join(tmp, arm))
            row, cells = find(house, k, seed, arm, first_start(k), store, low=low)
            rows.append(row)
            if k < SECONDS:
                rows.append(find(house, k, seed, arm, 60 + k, store, cells, low)[0])
                if arm == "sight":
                    empty = InventoryStore(os.path.join(tmp, "empty"))       # M231 d
                    last = find(house, k, seed, "empty", 60 + k, empty, cells, low)[0]
        if k < SECONDS:
            rows.append(last)
    return rows


def _lost(first):
    """What became of the target in the first finds where the stand-in detected
    it. A detected frame that was not `seen` went to one of `reasons`; `moving`
    and the others count looks too, so theirs are upper bounds except when only
    one of them is not 0."""
    out, frames = Counter(), Counter()
    for r in first:
        detected, seen = r["drawn"].get("detected", 0), r["sight_frames"].get("seen", 0)
        if not detected:
            continue
        frames.update(detected=detected, seen=seen)
        frames.update({why: r["sight_frames"].get(why, 0) for why in
                       ("moving", "no_capture", "no_pose", "repeat", "no_bearing", "refused", "failed")})
        out["detected"] += 1
        out["never_joined" if not seen else "held" if r["things_held"] else
            "reported_elsewhere" if r["reported"] else "only_a_candidate" if r["candidates"] else "no_landmark"] += 1
    return {"finds": dict(out), "share": {k: round(v / out["detected"], 4) for k, v in out.items()},
            "frames": dict(frames), "frames_lost_share": round(1 - frames["seen"] / frames["detected"], 4)
            if frames["detected"] else None}


def _why_failed(rows):
    """The finds that did not find, one cause each (the first that fits), and
    their outcomes."""
    causes, outcomes = Counter(), Counter()
    for r in rows:
        if r["outcome"] == "found":
            continue
        seen = r["drawn"].get("detected", 0) > 0
        if r["outcome"] == "failed":                  # a crash is not called a timeout, nor a target never sighted
            cause = "three_vision_failures" if r["end_reason"].startswith("vision unavailable") else "other: failed"
        elif not seen:
            cause = "never_sighted"
        elif r["arrivals_refused"]:
            cause = "arrival_refused"
        else:
            cause = {"arrived_unconfirmed": "arrival_unconfirmed",
                     "out_of_budget": "time_limit"}.get(r["outcome"], f"other: {r['outcome']}")
        causes[cause] += 1
        outcomes[f"{r['outcome']}, {'sighted' if seen else 'never sighted'}"] += 1
    return {"of": len(rows), "causes": dict(causes.most_common()), "outcomes": dict(outcomes.most_common())}


def _bar6_prints(arms, firsts):
    """Printed beside bar 6, not judged (the orchestrator, January 1, 2027)."""
    out = {}
    for arm, rows in arms.items():
        kept = [r["touches"] for r in rows if "touches" in r]       # the first 4620 and 4621 rows have none
        if not kept:
            continue
        total = sum((Counter(t) for t in kept), Counter())
        out[arm] = {"finds": len(kept), **{f"finds_{kind}": sum(t.get(f"{kind}_events", 0) > 0 for t in kept)
                                           for kind in ("driving", "turning")},
                    **{f"{kind}_{what}": total[f"{kind}_{what}"] for kind in ("driving", "turning")
                       for what in ("events", "episodes", "episodes_low", "events_low", "events_tall", "events_wall",
                                    "events_unknown")}}
    return {**out, "first_pairs_equal_contacts": [sum(a["contacts"] == b["contacts"] for a, b in firsts), len(firsts)]}


def _empty(rows, arms):
    """M231 d, not judged: does the memory help at all."""
    took = lambda r: r["s"] if r["outcome"] == "found" else LIMIT_S                  # noqa: E731
    by = {name: {(r["seed"], r["house"], r["k"]): r for r in rs} for name, rs in (("empty", rows), *arms.items())}
    shared = sorted(set.intersection(*(set(d) for d in by.values())))
    return {"reads": "not judged; the second finds of all three arms, over the same ones", "finds": len(shared),
            "complete": len(rows) == len(by["empty"]) == len(shared) == SECONDS * len(HOUSES),
            **{name: {"found": sum(d[i]["outcome"] == "found" for i in shared),
                      "median_s": statistics.median(took(d[i]) for i in shared) if shared else None,
                      "mean_s": round(statistics.fmean(took(d[i]) for i in shared), 1) if shared else None}
               for name, d in by.items()},
            "sight_only_found": sum(by["sight"][i]["outcome"] == "found" != by["empty"][i]["outcome"] for i in shared),
            "empty_only_found": sum(by["empty"][i]["outcome"] == "found" != by["sight"][i]["outcome"] for i in shared),
            "began_with_something": sum(r["carried_target"] > 0 for r in rows)}


def same(old, new):
    """Whether every row of `old` is in `new`, equal on every field it has."""
    key = lambda r: (r["seed"], r["house"], r["k"], r["arm"], r["find"])             # noqa: E731
    have = {key(r): r for r in new}
    differ = [key(r) for r in old if key(r) not in have or any(have[key(r)].get(f) != v for f, v in r.items())]
    return {"rows": len(old), "same": len(old) - len(differ), "differ": differ[:20]}


def score(rows, finds=FINDS):
    third = [r for r in rows if r["arm"] == "empty"]
    rows = [r for r in rows if r["arm"] != "empty"]
    def share(a, b):
        return round(a / b, 4) if b else None
    pick = lambda **w: [r for r in rows if all(r[f] == v for f, v in w.items())]     # noqa: E731
    first, sight = pick(arm="sight", find="first"), pick(arm="sight")
    add = lambda rs, f: sum((Counter(r[f]) for r in rs), Counter())                  # noqa: E731
    tally, frames = add(sight, "tally"), add(sight, "sight_frames")
    reported, good = (sum(r[f] for r in first) for f in ("reported", "reported_right"))
    things, held = (sum(r[f] for r in first) for f in ("things_sighted", "things_held"))
    key = lambda r: (r["seed"], r["house"], r["k"])                                  # noqa: E731
    a, b = ({key(r): r for r in pick(arm=arm, find="second")} for arm in ("sight", "full"))
    fa, fb = ({key(r): r for r in pick(arm=arm, find="first")} for arm in ("sight", "full"))
    pairs = [(a[i], b[i]) for i in sorted(a) if i in b]
    took = lambda r: r["s"] if r["outcome"] == "found" else LIMIT_S                  # noqa: E731
    found = [sum(p[i]["outcome"] == "found" for p in pairs) for i in (0, 1)]
    mid = [statistics.median(took(p[i]) for p in pairs) if pairs else None for i in (0, 1)]
    both = [p for p in pairs if all(r["outcome"] == "found" for r in p)]
    forgot = lambda rs, f: [sum(c) for c in zip(*(r[f] for r in rs))] or [0, 0, 0]                # noqa: E731
    not_asked = tally["own_lowered_not_asked"] + tally["shadow_lowered_not_asked"]
    contacts, wrong = (sum(r[f] for r in sight) for f in ("contacts", "wrong_found"))
    want = {(seed, h, k, arm, find) for seed in {r["seed"] for r in rows} for h in HOUSES for k in range(finds)
            for arm in (("sight", "full") if k < SECONDS else ("sight",))
            for find in (("first", "second") if k < SECONDS else ("first",))}
    extra = sum((*key(r), r["arm"], r["find"]) not in want for r in rows)
    missing = len(want - {(*key(r), r["arm"], r["find"]) for r in rows})
    out = {
        "note": "simulator, no detector runs here: a stand-in's errors, so this proves the wiring only",
        "settings": f"explore_floor_range and arrival_low_target on; a timed-out frame, 1 in 20 by assumption, "
                    f"costs {TIMEOUT_S:g} s (M229)",
        "seeds": sorted({r["seed"] for r in rows}), "first_finds": len(first), "pairs": len(pairs),
        "missing": missing, "extra": extra, "twice": len(rows) - len({(*key(r), r["arm"], r["find"]) for r in rows}),
        "bar2": {"lowered_not_asked": not_asked, "met": not_asked == 0 and tally["shadow_lowered_asked"] > 0,
                 **dict(sorted(tally.items()))},
        "bar3": {"frames": tally["no_answer_frames"], "recorded_a_miss": tally["no_answer_changed"],
                 "met": tally["no_answer_changed"] == 0 and tally["no_answer_frames"] > 0},
        "bar5": {"found": found, "median_s": mid,
                 "ratio": round(mid[0] / mid[1], 3) if pairs else None,
                 "met": found[1] >= MIN_FOUND and found[0] >= found[1] - 2 and mid[0] <= 1.10 * mid[1],
                 "evidence": found[1] >= MIN_FOUND,
                 "both_found": len(both), "both_found_median_s": [
                     statistics.median(p[i]["s"] for p in both) if both else None for i in (0, 1)],
                 "with_something_remembered": [sum(p[i]["carried_target"] > 0 for p in pairs) for i in (0, 1)],
                 "full_found_share": share(found[1], len(pairs)),
                 "same_first": sum(fa[i]["path"] == fb[i]["path"] for i in a if i in fa and i in fb)},
        "bar6": {"contacts": contacts, "wrong_found": wrong, "met": contacts == 0 and wrong == 0,
                 "full_arm": [sum(r[f] for r in pick(arm="full")) for f in ("contacts", "wrong_found")],
                 "not_judged": _bar6_prints({"sight": sight, "full": pick(arm="full"), "empty": third},
                                            [(fa[i], fb[i]) for i in sorted(fb) if i in fa])},
        "empty_arm": _empty(third, {"sight": list(a.values()), "full": list(b.values())}),
        "bar11": {"reported": reported, "right": good, "share": share(good, reported),
                  "projected": {n: round(reported / len(first) * n) for n in (180, 240)} if first else None,
                  "met": reported >= 100 and good >= 0.95 * reported},
        "bar12": {"things_sighted": things, "held": held, "share": share(held, things),
                  "met": things > 0 and held >= 0.72 * things,
                  "by_house": {h: [sum(r["things_held"] for r in first if r["house"] == h),
                                   sum(r["things_sighted"] for r in first if r["house"] == h)] for h in HOUSES}},
        "lost": _lost(first),
        "why_failed": {"first": _why_failed(first), "second_sight": _why_failed(list(a.values())),
                       "second_full": _why_failed(list(b.values()))},
        "first_outcomes": dict(Counter(r["outcome"] for r in first)),
        "first_median_s": statistics.median(r["s"] for r in first),
        "sight_frames": dict(sorted(frames.items())),
        "moving_share": share(frames["moving"], sum(frames.values())),
        "moving_share_of_sightings_and_looks": share(
            frames["moving"], frames["moving"] + frames["seen"] + frames["absent"]),
        "longest_read_gap_s": max(r["longest_read_gap_s"] for r in sight),
        "drawn": dict(sorted(add(sight, "drawn").items())),
        "forgot": {"columns": "[in place, under REPORT_BELIEF at the end, marked not_found, share under, share marked]",
                   **{name: [*n, share(n[1], n[0]), share(n[2], n[0])] for name, n in (
                       ("second_finds", forgot(list(a.values()), "forgot")),
                       ("second_finds_full", forgot(list(b.values()), "forgot")),
                       ("shadow_first_finds", forgot(first, "forgot_shadow")))}},
        "close_pairs": {"columns": "[different names within RELABEL_M, of them nearest to one real thing]",
                        "reads": "the stand-in knows one name a find, so this is mostly how the things are laid "
                                 "out (the shadow is seeded with all of them), not what two names for one thing cost",
                        "own": forgot(sight, "close_pairs"), "shadow": forgot(sight, "close_pairs_shadow")},
        "capped": sum(r["capped"] for r in rows)}
    # A part of the sample, seeds pooled or the other setting: nothing is met.
    if out["missing"] or out["extra"] or out["twice"] or len(out["seeds"]) != 1 or {r["low"] for r in rows} != {"on"}:
        for bar in (v for f, v in out.items() if f.startswith("bar")):
            bar["met"] = None
    return out


OFF_KINDS = ("frontier", "explore")


def off_mission(args):
    """Bar 1: one mission with the switch off, as the simulator runs today."""
    house, k, seed = args
    logging.disable(logging.WARNING)
    from control.inventory_store import InventoryStore
    from control.mission_runner import MissionRunner
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from tests.dock_sweep import inflated_nav_class
    grid = _house(house, k, seed)
    names = targets(grid)
    (cx, cy), theta = _sweep().starts(grid, 67, seed)[k]
    grid.x, grid.y, grid.theta = cx + 0.5, cy + 0.5, theta
    robot, calls = MockRobot(grid, render=False, exact_verbs=True), Counter()
    for name in ("get_camera_frame", "get_scan", "get_odometry", "get_depth_grid"):
        def counted(*a, _real=getattr(robot, name), _name=name, **kw):
            # A goal's end brakes on a thread of its own, by the wall clock: its
            # reads differ between two runs of one tree, so they are left out.
            if not threading.current_thread().name.startswith("mission-goal-end"):
                calls[_name] += 1
            return _real(*a, **kw)
        setattr(robot, name, counted)
    policy = OFF_KINDS[k % 2]
    kw = {"navigator": inflated_nav_class()(robot)} if policy == "explore" else {"max_steps": 150}
    with tempfile.TemporaryDirectory() as tmp:
        store = InventoryStore(tmp)
        runner = MissionRunner(robot, policy=policy, world=MockWorld(grid), target_object=names[k % len(names)],
                               mission_time_limit_s=LIMIT_S, clock=lambda: grid.sim_time,
                               idle=robot.pass_time, return_to_dock=False, **kw)
        saved = []
        runner.inventory_sink = lambda report: (saved.append(report), store.save("one", report))
        runner.start()
        ticks, digest = 0, hashlib.sha256()
        while runner.tick() and ticks < TICK_CAP:
            ticks += 1
            digest.update(f"{grid.x!r},{grid.y!r},{grid.theta!r},{grid.sim_time!r};".encode())
    kept = [{f: v for f, v in r.items() if f not in ("t", "mission_id")} for r in saved]
    digest.update(json.dumps(kept, sort_keys=True, default=str).encode())
    digest.update(json.dumps(sorted(calls.items())).encode())
    return {"house": house, "k": k, "policy": policy, "ticks": ticks, "outcome": runner.status()["outcome"],
            "landmarks": sum(len(r["reported"]) + len(r["candidates"]) for r in kept),
            "digest": digest.hexdigest()}


def _size(argv):
    """`--finds N` taken out of `argv`: first finds a house."""
    if "--finds" not in argv:
        return FINDS
    at = argv.index("--finds")
    value = argv[at + 1:at + 2]
    del argv[at:at + 2]
    if value not in (["60"], ["80"]):
        raise SystemExit("--finds: 60 or 80 a house (M229 d)")
    return int(value[0])


def main(argv):
    argv = list(argv)
    finds = _size(argv)
    if argv[:1] == ["score"] and argv[1:]:
        rows = [json.loads(x) for p in argv[1:] for x in Path(p).read_text().splitlines()]
        print(json.dumps(score(rows, finds), indent=1))
        return
    if argv[:1] == ["same"] and len(argv) == 3:
        got = same(*([json.loads(x) for x in Path(p).read_text().splitlines()] for p in argv[1:]))
        print(json.dumps(got))
        raise SystemExit(0 if got["rows"] and got["same"] == got["rows"] else 1)
    if argv[:1] not in (["run"], ["off"]) or "--seed" not in argv:
        raise SystemExit(__doc__)
    out, seed = Path(argv[1]), int(argv[argv.index("--seed") + 1])
    if out.exists():
        raise SystemExit(f"{out} exists: never overwritten")
    if argv[0] == "off":
        jobs = [(h, k, seed) for k in range(67) for h in HOUSES][:200]
    else:
        low = argv[argv.index("--low") + 1] if "--low" in argv else "on"
        jobs = [(h, k, seed, low) for k in range(finds) for h in HOUSES]
    if "--part" in argv:
        i, n = (int(x) for x in argv[argv.index("--part") + 1].split("/"))
        if not 0 <= i < n:
            raise SystemExit(f"--part {i}/{n}: I counts from 0")
        jobs = jobs[i::n]
    n = 0
    with ProcessPoolExecutor() as ex, out.open("x") as f:
        for got in ex.map(job if argv[0] == "run" else off_mission, jobs):
            for row in got if isinstance(got, list) else [got]:
                f.write(json.dumps(row) + "\n")
                n += 1
            f.flush()
    print(n, "rows")


if __name__ == "__main__":
    main(sys.argv[1:])
