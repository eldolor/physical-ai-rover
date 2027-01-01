# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.460.B's sweep, bars 2 and 4. SIMULATOR: no detector runs here, the boxes
are synthetic, and this proves the wiring only. The sample, the error model and
what counts were written in docs/plans/ros-alignment/3.460-real-sightings-memory.md
("The measurement, fixed before any run") before the first run.

    python evaluations/real-sightings-3460/sweep.py run OUT.jsonl --seed S
    python evaluations/real-sightings-3460/sweep.py score OUT.jsonl
    python evaluations/real-sightings-3460/sweep.py gap      # M216, condition 3

Each mission is the whole path (MissionRunner, frontier policy, safety,
MockRobot). Its inventories are fed from the runner's frame hook, with the pose
and scan of that moment, every arm on the same frames and the same draws:

  floor     bar 4's arm: the low things, range error 0.15, box edges 2 px
  no_top    the rule as it was at 1069150a: the box's top not asked (M216)
  lidar     the same sightings with no floor camera
  literal   the design's words: the lidar whenever the floor cast has no range
  floor30   range error 0.30 (3.365's second arm)
  pitch     and a camera pitch wrong by N(0, 1) deg for the whole mission
  all, all_lidar   every object fed, tall ones too, with and without the camera
  asked, unasked   bar 2: one name asked for, over a store carried from before
  asked_no_top     `asked` with the rule at 1069150a (M216, condition 4)
"""
from __future__ import annotations

import json
import logging
import math
import os
import random
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from brain import inventory as inv  # noqa: E402
from brain.floor_eye import floor_camera_of  # noqa: E402
from control.brain_config import load_brain_config  # noqa: E402
from control.mission_runner import MissionRunner  # noqa: E402
from sim.maps import build_world  # noqa: E402
from sim.mock_robot import MockRobot  # noqa: E402
from tests.conftest import mock_world_for  # noqa: E402

CELL_M = 0.30
HOUSES = ("complex_house_hazards", "scaled_house", "home_first_floor")
SCATTER = 8                     # low things laid in a house that has none
MISSIONS = 20                   # a house
MAX_STEPS = 150
RANGE_SIGMA, RANGE_SIGMA_HIGH = 0.15, 0.30    # 3.365 A1, A2
PITCH_SIGMA_DEG = 1.0           # 3.358's stand-in
BOX_SIGMA_PX = 2.0              # 3.178 G names 2 px; assumed
BEARING_SIGMA_DEG, DROP = 3.0, 0.10           # 3.46
FOOT_M = 0.10                   # a low thing's near side, before its centre
TALL_TOP_M = 0.50               # furniture, for the `all` arms
RIGHT_M = inv.MERGE_M
W, H = 640, 480
CAMERA = floor_camera_of(load_brain_config())
BAR2_ARMS = ("asked", "asked_no_top", "unasked")
ARMS = ("floor", "no_top", "lidar", "literal", "floor30", "pitch", "all", "all_lidar")


def starts(world, n: int, seed: int) -> list:
    """Rooms in turn, a free cell with free neighbours, a random heading."""
    rng = random.Random(seed)
    free = {room: sorted(c for c in cells
                         if all((c[0] + dx, c[1] + dy) in cells
                                and (c[0] + dx, c[1] + dy) not in world.objects
                                for dx in (-1, 0, 1) for dy in (-1, 0, 1)))
            for room, cells in sorted(world.rooms.items())}
    rooms = [r for r in free if free[r]]
    return [(rng.choice(free[rooms[k % len(rooms)]]), rng.uniform(-math.pi, math.pi))
            for k in range(n)]


def draw_box(bearing_deg: float, range_m: float, top_m: float, foot_m: float,
             pitch_error_deg: float, edges: tuple) -> list:
    """The box a detector would put round a thing at a camera bearing and range
    from the body centre, `edges` the pixel errors of its top and bottom."""
    f = (W / 2) / math.tan(math.radians(CAMERA["hfov_deg"]) / 2)
    p = math.radians(CAMERA["mount_pitch_deg"] + pitch_error_deg)
    b = math.radians(bearing_deg)

    def pixel(r, up):
        ahead = max(0.02, r * math.cos(b) - CAMERA["ahead_m"])
        drop = CAMERA["height_m"] - up
        z = max(1e-3, ahead * math.cos(p) + drop * math.sin(p))
        return (W / 2 + f * r * math.sin(b) / z,
                H / 2 + f * (drop * math.cos(p) - ahead * math.sin(p)) / z)
    u, bottom = pixel(max(0.1, range_m - foot_m), 0.0)
    _, top = pixel(range_m, top_m)
    clamp = lambda v: float(round(min(H, max(0.0, v))))   # noqa: E731
    return [round(u - 15, 1), clamp(top + edges[0]), round(u + 15, 1), clamp(bottom + edges[1])]


class Bench:
    """Every arm's inventory, and what each sighting came to."""

    def __init__(self, grid, robot, world, k: int, rng: random.Random):
        self.grid, self.robot, self.world, self.rng, self.k = grid, robot, world, rng, k
        self.low = {c: grid.objects[c] for c in grid.low_cells}
        self.names = sorted(set(self.low.values()))
        self.pitch = rng.gauss(0.0, PITCH_SIGMA_DEG)
        self.lidar_x = robot.describe().lidar.x_m
        self.stores = {a: inv.Inventory() for a in ARMS}
        self.tally = {a: Counter() for a in ARMS}
        self.sighted = set()
        self.placed = {a: set() for a in ARMS}       # things with a landmark made from them
        self.frames = 0
        self.error = None
        self._bar2_start()

    # ---- bar 4 ----

    def _detections(self, frame: dict) -> dict:
        """arm -> its detections, all from one set of draws."""
        out = {a: [] for a in ARMS}
        g = self.rng.gauss
        low_names = set(self.names)
        self.kept = set()                # cells the stand-in detector reported this frame
        for d in frame.get("detections") or ():
            if d["label"] not in low_names:
                continue
            cell = min((c for c, n in self.low.items() if n == d["label"]),
                       key=lambda c: abs(math.hypot(c[0] + .5 - self.grid.x, c[1] + .5 - self.grid.y)
                                         * CELL_M - d["distance_m"]))
            keep = self.rng.random() >= DROP
            bearing = d["bearing_deg"] + g(0, BEARING_SIGMA_DEG)
            slip, edges = g(0, 1), (g(0, BOX_SIGMA_PX), g(0, BOX_SIGMA_PX))
            if not keep:
                continue
            self.sighted.add(cell)
            self.kept.add(cell)
            top = self.grid.object_heights[d["label"]]

            def det(sigma, pitch=0.0):
                r = max(0.2, d["distance_m"] * (1 + sigma * slip))
                return {"label": d["label"], "bearing_deg": bearing, "cell": cell,
                        "box": draw_box(bearing, r, top, FOOT_M, pitch, edges),
                        "image_size": [W, H], "tilt_deg": 0.0, "tilt_known": True}
            one = det(RANGE_SIGMA)
            for a in ("floor", "no_top", "lidar", "literal", "all", "all_lidar"):
                out[a].append(one)
            out["floor30"].append(det(RANGE_SIGMA_HIGH))
            out["pitch"].append(det(RANGE_SIGMA, self.pitch))
        tall = {"detections": [d for d in frame.get("detections") or () if d["label"] not in low_names]}
        for d in inv.frame_detections(tall) or ():
            near = min(r["distance_m"] for r in tall["detections"] if r["label"] == d["label"]
                       and abs(r["bearing_deg"] - d["bearing_deg"]) <= 30)
            keep, bearing = self.rng.random() >= DROP, d["bearing_deg"] + g(0, BEARING_SIGMA_DEG)
            r, edges = max(0.2, near * (1 + RANGE_SIGMA * g(0, 1))), (g(0, BOX_SIGMA_PX), g(0, BOX_SIGMA_PX))
            if keep:
                one = {"label": d["label"], "bearing_deg": bearing, "image_size": [W, H],
                       "box": draw_box(bearing, r, TALL_TOP_M, CELL_M / 2, 0.0, edges),
                       "tilt_deg": 0.0, "tilt_known": True}
                out["all"].append(one)
                out["all_lidar"].append(one)
        return out

    def __call__(self, frame: dict):
        """The runner swallows what its frame hook raises, so a raise is kept
        and `mission` ends on it: the arms would be on different frames."""
        try:
            return self._frame(frame)
        except Exception as e:
            self.error = self.error or e
            raise

    def _frame(self, frame: dict):
        self.frames += 1
        pose = self.world.get_pose()
        scan = self.robot.get_scan(max_range_m=inv.MAX_RANGE_M + 0.5)
        pan = float(frame.get("pan_deg") or 0.0)
        kw = dict(pan_deg=pan, fov_deg=float(frame.get("fov_deg") or inv.DEFAULT_FOV_DEG),
                  step=self.frames, lidar_x_m=self.lidar_x)
        returns = inv.scan_returns(scan, self.lidar_x)
        dets = self._detections(frame)
        for a in ARMS:
            camera = None if a in ("lidar", "all_lidar") else CAMERA
            real, plane = inv._floor_casts, inv.LIDAR_PLANE_M
            if a == "no_top":
                inv.LIDAR_PLANE_M = -1.0         # no top is under it
            if a == "literal":
                inv._floor_casts = lambda d, c: (real(d, c)[0],) * 2 + (False,)
            try:
                for d in dets[a]:
                    if "cell" in d:
                        self._count(a, d, returns, pose, pan, camera)
                self.stores[a].observe(dets[a], pose, scan, floor_camera=camera,
                                       asked=None if a.startswith("all") else self.names, **kw)
            finally:
                inv._floor_casts, inv.LIDAR_PLANE_M = real, plane
        self._bar2(frame, [d for d in dets["floor"]], pose, scan, kw)
        return None            # the runner's own inventory holds nothing: no arm steers

    def _count(self, arm, d, returns, pose, pan, camera):
        """One sighting: which range placed it, and whether that was right."""
        bearing = inv._wrap(pan + d["bearing_deg"])
        r, source = self.stores[arm]._range_of(d, returns, bearing, camera)
        t = self.tally[arm]
        t["sightings"] += 1
        if r is None or r > inv.MAX_RANGE_M:
            t["unplaced"] += 1
            return
        x, y = inv._place(pose, bearing, r)
        self.placed[arm].add(d["cell"])
        t[source] += 1
        t[f"{source}_right"] += math.hypot(x - (d["cell"][0] + .5) * CELL_M,
                                           y - (d["cell"][1] + .5) * CELL_M) <= RIGHT_M

    def _off(self, lm: dict, low: bool) -> float:
        """A landmark's distance from a thing of its name: a low one's centre,
        a tall one's nearest cell."""
        best = math.inf
        for (i, j), name in self.grid.objects.items():
            if name != lm["label"]:
                continue
            dx, dy = lm["x_m"] - (i + .5) * CELL_M, lm["y_m"] - (j + .5) * CELL_M
            if not low:
                dx, dy = max(0, abs(dx) - CELL_M / 2), max(0, abs(dy) - CELL_M / 2)
            best = min(best, math.hypot(dx, dy))
        return best

    def result(self) -> dict:
        arms = {}
        for a in ARMS:
            rep = self.stores[a].report()
            rows = rep["reported"] + rep["candidates"]
            low = [(self._off(d, True), d["reported"], d["belief"], d["hits"]) for d in rows if d["label"] in self.names]
            tall = [self._off(d, False) for d in rows if d["label"] not in self.names]
            held = {c for c in self.sighted for d in rows if d["label"] == self.low[c]
                    and math.hypot(d["x_m"] - (c[0] + .5) * CELL_M, d["y_m"] - (c[1] + .5) * CELL_M) <= RIGHT_M}
            heights = [[d["height_m"], self.grid.object_heights[d["label"]], d["range_from"]]
                       for d in rows if "height_m" in d and d["label"] in self.names]
            arms[a] = {"low": low, "tall": tall, "sightings": dict(self.tally[a]),
                       "things_sighted": len(self.sighted), "things_held": len(held),
                       "things_no_landmark": len(self.sighted - self.placed[a]),
                       "heights": heights}
        return {"frames": self.frames, "arms": arms, "bar2": self.bar2, "ghost": self._ghosts()}

    # ---- bar 2 ----

    def _bar2_start(self):
        """The store an earlier mission left: every low thing where it stands,
        every third one with votes under two names, and one landmark of the
        name asked for where nothing is."""
        self.name = self.names[self.k % len(self.names)]
        rows = []
        for n, (c, label) in enumerate(sorted(self.low.items())):
            other = self.names[(self.names.index(label) + 1) % len(self.names)]
            rows.append({"label": label, "x_m": (c[0] + .5) * CELL_M, "y_m": (c[1] + .5) * CELL_M,
                         "belief": 0.98, "votes": {label: 3, **({other: 2} if n % 3 == 0 else {})}})
        g = self.grid
        rng = random.Random(f"ghost-{self.k}")
        empty = [(i, j) for cells in g.rooms.values() for i, j in cells
                 if (i, j) not in g.objects and all(math.dist((i, j), c) > 4 for c in self.low)
                 and math.dist((i + .5, j + .5), (g.x, g.y)) < 8]
        if empty:
            i, j = rng.choice(sorted(empty))
            rows.append({"label": self.name, "x_m": (i + .5) * CELL_M, "y_m": (j + .5) * CELL_M,
                         "belief": 0.98, "votes": {self.name: 3}})
        self.ghost_id = len(rows) if empty else None
        self.carried = {}
        for a in BAR2_ARMS:
            self.carried[a] = store = inv.Inventory()
            store.seed("sim", {"frame_id": "sim", "carry_seq": 1, "reported": rows})
        self.bar2 = {a: Counter() for a in BAR2_ARMS}

    def _ghosts(self) -> dict:
        """M216, condition 4: what became of the landmark where nothing is."""
        out = {}
        for a, store in self.carried.items():
            lm = next((m for m in store.landmarks if m.id == self.ghost_id), None)
            out[a] = None if lm is None else {
                "looked_at": lm._miss_pose is not None, "misses": lm.misses,
                "belief": round(lm.belief, 3)}
        return out

    def _bar2(self, frame, dets, pose, scan, kw):
        pose = {**pose, "frame_id": "sim"}
        asked = [] if self.frames % 7 == 0 else [self.name]
        dets = [d for d in dets if d["label"] in asked]
        if self.frames % 10 == 0:
            dets = None
        for a, store in self.carried.items():
            before = {lm.id: (lm.score, lm._pending_miss, lm.label) for lm in store.landmarks}
            plane = inv.LIDAR_PLANE_M
            if a == "asked_no_top":
                inv.LIDAR_PLANE_M = -1.0
            try:
                store.observe(dets, pose, scan, floor_camera=CAMERA,
                              asked=None if a == "unasked" else asked, **kw)
            finally:
                inv.LIDAR_PLANE_M = plane
            t = self.bar2[a]
            for lm in store.landmarks:
                score, pending, label = before.get(lm.id, (None, None, None))
                if score is None:
                    continue
                held = lm._pending_miss is not None and lm._pending_miss != pending
                if not (lm.score < score or held):
                    continue
                if dets is None:
                    t["no_answer_lowered"] += 1
                if label not in asked:
                    t["lowered_not_asked"] += 1
                    continue
                t["lowered_asked"] += 1
                if a == "asked":
                    t[self._why_missed(lm, frame)] += 1

    def _why_missed(self, lm, frame) -> str:
        """Point 4: an asked miss on a thing that still stands there."""
        here = [c for c, n in self.low.items() if n == lm.label
                and math.hypot(lm.x - (c[0] + .5) * CELL_M, lm.y - (c[1] + .5) * CELL_M) <= RIGHT_M]
        if not here:
            return "asked_gone"
        c = here[0]
        if not self.grid.floor_in_view(c[0] + .5, c[1] + .5):
            return "asked_there_outside_vertical_view"
        dist = math.hypot(c[0] + .5 - self.grid.x, c[1] + .5 - self.grid.y) * CELL_M
        seen = any(d["label"] == lm.label and abs(d["distance_m"] - dist) < 0.01
                   for d in frame.get("detections") or ())
        if c in self.kept:       # seen, and not placed on it: elsewhere, or only a bearing
            return "asked_there_placed_elsewhere"
        return "asked_there_detection_dropped" if seen else "asked_there_not_in_picture"


def mission(job) -> dict:
    house, k, seed = job
    logging.disable(logging.WARNING)
    for var in ("SIM_FLOOR_RANGE_SIGMA", "SIM_LIDAR_GRAZE", "SIM_DETECTION_BOX", "SIM_MOVERS",
                "SIM_HAZARD_RECALL", "SIM_HAZARD_FP"):
        os.environ.pop(var, None)
    os.environ["SIM_LOW_SCATTER"] = ("" if house == HOUSES[0] else f"{SCATTER}:{seed * 100 + k}")
    grid = build_world(house)
    (cx, cy), theta = starts(grid, MISSIONS, seed)[k]
    grid.x, grid.y, grid.theta = cx + 0.5, cy + 0.5, theta
    robot = MockRobot(grid, render=False)
    world = mock_world_for(robot)
    bench = Bench(grid, robot, world, k, random.Random(f"{seed}-{house}-{k}"))
    runner = MissionRunner(robot, target_object="unicorn", max_steps=MAX_STEPS, policy="frontier",
                           world=world, detections_fn=bench)
    runner.start()
    while runner.tick():
        pass
    if bench.error is not None:
        raise bench.error
    return {"house": house, "k": k, "seed": seed, "outcome": runner.status()["outcome"],
            **bench.result()}


def score(rows: list) -> dict:
    def share(a, b):
        return round(a / b, 4) if b else None

    out = {"note": "simulator, no detector runs here: this proves the wiring only",
           "missions": len(rows), "seeds": sorted({r["seed"] for r in rows}),
           "frames": sum(r["frames"] for r in rows), "arms": {}}
    for a in ARMS:
        low = [x for r in rows for x in r["arms"][a]["low"]]
        tall = [x for r in rows for x in r["arms"][a]["tall"]]
        t = sum((Counter(r["arms"][a]["sightings"]) for r in rows), Counter())
        held, things = (sum(r["arms"][a][f] for r in rows) for f in ("things_held", "things_sighted"))
        good = sum(d <= RIGHT_M for d, *_ in low)
        rep = [d for d, reported, *_ in low if reported]
        errs = sorted(abs(z - true) for r in rows for z, true, _ in r["arms"][a]["heights"])
        out["arms"][a] = {
            "landmarks": len(low), "right": good, "share": share(good, len(low)),
            "by_house": {h: share(sum(d <= RIGHT_M for r in rows if r["house"] == h
                                      for d, *_ in r["arms"][a]["low"]),
                                  sum(len(r["arms"][a]["low"]) for r in rows if r["house"] == h))
                         for h in HOUSES},
            "reported": len(rep), "reported_share": share(sum(d <= RIGHT_M for d in rep), len(rep)),
            "wrong_one_look": sum(d > RIGHT_M and n == 1 for d, _, _, n in low),
            "wrong_reported": sum(d > RIGHT_M for d in rep),
            "things_sighted": things, "things_held_right": held,
            "things_no_landmark": (none := sum(r["arms"][a]["things_no_landmark"] for r in rows)),
            "no_landmark_share": share(none, things),
            "sightings": dict(sorted(t.items())),
            "placed_right": share(t["floor_right"] + t["lidar_right"], t["floor"] + t["lidar"]),
            "height_error_median_m": round(errs[len(errs) // 2], 3) if errs else None,
            **({"tall_landmarks": len(tall), "tall_share": share(sum(d <= RIGHT_M for d in tall), len(tall))}
               if tall else {})}
    out["bar2"] = {a: dict(sorted(sum((Counter(r["bar2"][a]) for r in rows), Counter()).items()))
                   for a in BAR2_ARMS}
    ghosts = {a: [r["ghost"][a] for r in rows if r["ghost"][a]] for a in BAR2_ARMS}
    out["ghost"] = {a: {"planted": len(g), "looked_at": sum(x["looked_at"] for x in g),
                        "misses": sum(x["misses"] for x in g),
                        "still_reported": sum(x["belief"] >= inv.REPORT_BELIEF for x in g),
                        "looked_at_still_reported": sum(x["looked_at"] and x["belief"] >= inv.REPORT_BELIEF
                                                        for x in g)}
                    for a, g in ghosts.items()}
    out["bar2_lowered_not_asked"] = out["bar2"]["asked"].get("lowered_not_asked", 0)
    f = out["arms"]["floor"]
    out["bar4"] = {"share": f["share"], "landmarks": f["landmarks"],
                   "met": f["landmarks"] >= 100 and f["right"] >= 0.9 * f["landmarks"]}
    out["bar2_met"] = (out["bar2_lowered_not_asked"] == 0
                       and out["bar2"]["asked"].get("lowered_asked", 0) > 0)
    return out


def gap(draws: int = 4000, seed: int = 4608) -> list:
    """M216, condition 3: a thing just over the lidar's plane, which the lidar
    does range rightly. Of its sightings past the cast's reach that were placed
    right, how many does the box's top turn into bearings? Geometry and the
    sweep's error model, no house: ranges even over 1.8 to 4 m, the lidar on
    its near side. Not judged."""
    rng, out = random.Random(f"gap-{seed}"), []
    for top in (0.12, 0.15, 0.20):
        for pitch in (0.0, PITCH_SIGMA_DEG):
            right = lost = 0
            for _ in range(draws):
                true = rng.uniform(1.8, inv.MAX_RANGE_M)
                r = max(0.2, true * (1 + RANGE_SIGMA * rng.gauss(0, 1)))
                box = draw_box(0.0, r, top, FOOT_M, rng.gauss(0, 1) * pitch,
                               (rng.gauss(0, BOX_SIGMA_PX), rng.gauss(0, BOX_SIGMA_PX)))
                det = {"label": "x", "bearing_deg": 0.0, "box": box, "image_size": [W, H],
                       "tilt_deg": 0.0, "tilt_known": True}
                returns, store, plane = [(0.0, true - FOOT_M)], inv.Inventory(), inv.LIDAR_PLANE_M
                try:
                    inv.LIDAR_PLANE_M = -1.0
                    before = store._range_of(det, returns, 0.0, CAMERA)
                finally:
                    inv.LIDAR_PLANE_M = plane
                if before[1] != inv.RANGE_LIDAR or inv._floor_casts(det, CAMERA)[0] is not None:
                    continue
                right += 1
                lost += store._range_of(det, returns, 0.0, CAMERA)[0] is None
            out.append({"top_m": top, "pitch_error_deg": pitch, "draws": draws,
                        "placed_right_past_reach": right, "now_a_bearing": lost,
                        "share": round(lost / right, 4) if right else None})
    return out


def main(argv):
    if argv[:1] == ["gap"]:
        print(json.dumps(gap(), indent=1))
        return
    if argv[:1] == ["score"]:
        print(json.dumps(score([json.loads(x) for x in Path(argv[1]).read_text().splitlines()]), indent=1))
        return
    if argv[:1] != ["run"]:
        raise SystemExit(__doc__)
    out, seed = Path(argv[1]), int(argv[argv.index("--seed") + 1])
    if out.exists():
        raise SystemExit(f"{out} exists: never overwritten")
    jobs = [(h, k, seed) for h in HOUSES for k in range(MISSIONS)]
    with ProcessPoolExecutor() as ex:
        rows = list(ex.map(mission, jobs))
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(json.dumps(score(rows), indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
