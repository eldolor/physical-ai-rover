# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.C: the scenes' runs on the MuJoCo body -- C1 at rest, C2 the board,
C3 the edges, the shag and the corner -- and their records.

    python evaluations/mujoco-3329/C/runs.py [--only c1,c2,c3,shag,corner] [--jobs 4]

How each is run, and what "held", "crossed" and "rocks or slides" mean in
numbers, is written in the section file's Log before the recorded runs
(docs/plans/ros-alignment/3.329-mujoco-contact-body.md, 3.329.C). In short:
every run is a fresh `MujocoBody` in a house with one scene laid by 3.263's
seeded rule (`sim.mujoco_body.scenes.place`), the tyre friction 1.0 (the
user, 2026-12-06), driven at the board's T:1 level (`set_wheel_velocity`,
the board's speed PID in the loop; no veto: C's tables are physics), every
outcome A.4's truth from the free joints and the contacts, the scan's hits
from each ray's geom id. Deterministic: a row re-runs to the bit on one CPU.

Records go to `results/` (committed); the provenance stamp names the commit
and whether any input differed from it.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

import mujoco  # noqa: E402

from sim.mujoco_body import model as M  # noqa: E402
from sim.mujoco_body import scenes as SC  # noqa: E402
from sim.mujoco_body.body import COUNTS_PER_REV, MujocoBody  # noqa: E402
from sim.mujoco_body.params import load_params  # noqa: E402

RESULTS = HERE / "results"
SEED = 0                          # the base of every placement seed
FRICTION = 1.0                    # the user, 2026-12-06: MuJoCo keeps friction 1.0
HOUSES = ("scaled_house", "home_first_floor")   # 3.263's felt houses
N = 5                             # runs a condition (D's five)
JITTER = (0.02, math.radians(2.0))   # a person's aim: lateral m, heading rad, seeded per run

# C1
REST_S = 60.0
REST_OFF_M = 1.0                  # the Rover's nearest point this far from the scene's
REST_MOVE_BAR_M = 0.001
REST_PEN_BAR_M = 0.002
# C3
EDGE_ANGLES = (0, 30, 60)
EDGE_SPEEDS = (0.05, 0.1, 0.2, 0.3)
EDGE_START_M = 0.30               # the chassis centre's distance short of the edge, square to it
PAST_M = 0.20                     # A.4: crossed = the chassis centre this far past the edge (K4(b))
HOLD_EXTRA_S = 10.0               # a run ends `held` this long after its nominal crossing time
HELD_SPEED_FRAC = 0.5             # time held: below this share of the commanded speed, after first contact
# A.4 stuck
STUCK_SPEED_M_S = 0.001
STUCK_HOLD_S = 1.0
# C2
BOARD_SPEEDS = (0.1, 0.2, 0.3)
BOARD_SHORT_M = 0.32              # K5: the Rover's front this far short of the deck's near end
BOARD_AFTER_S = 3.0               # pushed this long past the nominal time to reach it
ROCK_DEG = 2.0                    # K5: rocks = the board tilts this much ...
SLIDE_M = 0.010                   # ... slides = it travels this far; neither = a wall
# shag
SHAG_SPEEDS = (0.1, 0.3)          # D5
STRAIGHT_M = 1.0                  # D5
PIVOT_DEGS = (45, 90, 180)        # D2
PIVOT_WHEEL_M_S = (0.1, 0.2)      # D2's two wheel speeds, as rim speeds
PIVOT_GAP_M = 0.10
# corner
CORNER_SPEEDS = (0.1, 0.2)
CORNER_START_M = 0.50             # chassis centre to the step's face
CORNER_PUSH_S = 4.0               # pushed this long after first touching the step
CORNER_BACK_M_S = 0.1
CORNER_BACK_S = 3.0
# the scan's truth (A.4): a revolution of the D500 at the lidar site, 10 Hz
SCAN_RAYS = 450
SCAN_RANGE_M = 12.0
SCAN_EVERY_S = 0.1
SAMPLE_S = 0.01                   # every board loop

INPUTS = ("sim/mujoco_body", "evaluations/mujoco-3329/C/runs.py", "robot/body.py",
          "bodies/rover/body.yaml", "sim/maps", "sim/grid_world.py", "sim/mock_robot.py",
          "service/slam/src/picar_description/urdf/picar.urdf.xacro", "evaluations/rover-cad-sim/drake")


def provenance() -> dict:
    sha = subprocess.run(["git", "rev-parse", "--short=9", "HEAD"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *INPUTS], cwd=ROOT,
                           capture_output=True, text=True, check=True).stdout.strip()
    return {"_commit": sha + ("+dirty" if dirty else ""), "_seed": SEED, "_friction": FRICTION,
            "_env": {"mujoco": mujoco.__version__, "python": sys.version.split()[0]},
            "_pid": {k: float(params().motor[f"pid_{k}"]) for k in ("kp", "ki", "kd")}}   # 3.409


FROZEN_KP = 200.0     # 3.409: results/ holds the records measured at kp 200, kept as they are


def refuse_frozen(folder, pid) -> None:
    """3.409: never write a record on other gains into the kp 200 folder."""
    if Path(folder).resolve() == (HERE / "results").resolve() and pid["kp"] != FROZEN_KP:
        raise SystemExit(f"{folder} holds the kp {FROZEN_KP:g} records, kept as they are (3.409); "
                         f"this run is on kp {pid['kp']:g}: pass the results-kp20 folder")


@lru_cache(maxsize=None)
def params():
    return load_params(tyre__friction=FRICTION)


@lru_cache(maxsize=None)
def scene_file():
    S = SC.load_scenes()
    # model.py gives the floor plane, and a hard slab's pair, the tyre's
    # friction (MuJoCo takes the larger of two): the scene file must agree.
    for k in ("hardwood", "edge"):
        if S[k]["friction"] != FRICTION:
            raise ValueError(f"scenes.yaml {k}.friction {S[k]['friction']} is not the run's tyre {FRICTION}")
    return S


@lru_cache(maxsize=None)
def lanes(house):
    return SC.HouseLanes(house, params())


@lru_cache(maxsize=None)
def soft(height: float, sink: float, damping: float, mu: float) -> dict:
    return SC.calibrate_sink(params(), height, sink, damping, mu=mu)


def edge_soft(kind: str, height: float):
    S = scene_file()
    if kind == "hard":
        return None
    if kind == "soft":
        E = S["edge"]
        return soft(height, height * E["soft_sink_fraction"], E["soft_damping_ratio"], E["friction"])
    if kind == "shag":
        Sh = S["shag"]
        return soft(Sh["height_m"], Sh["sink_m"], Sh["damping_ratio"], Sh["friction"])
    raise ValueError(kind)


# -- the probe: what every run samples -------------------------------------------

def _pitch_roll(R) -> tuple:
    return math.degrees(math.asin(max(-1.0, min(1.0, -R[2, 0])))), math.degrees(math.atan2(R[2, 1], R[2, 2]))


class Probe:
    """Samples the body every board loop: the chassis' pose, pitch and roll,
    speed, the driven wheels' rim travel, contacts by geom; and the scan's
    truth every SCAN_EVERY_S."""

    def __init__(self, body: MujocoBody, watch=(), scan_targets=()):
        m = body.m
        self.b = body
        self.watch = {g: mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, g) for g in watch}
        self.watch_ids = {v: k for k, v in self.watch.items()}
        self.scan_ids = {mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, g): g for g in scan_targets}
        self.belly = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, "rover/chassis")
        self.terrain = {g for g in range(m.ngeom) if m.geom_group[g] == M.G_TERRAIN}
        self.rover = body.rover_geoms
        self.site = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, "lidar")
        b = np.arange(SCAN_RAYS) * 2 * math.pi / SCAN_RAYS
        self.dirs = np.stack([np.cos(b), np.sin(b), np.zeros_like(b)], axis=1)
        self._gid = np.zeros(SCAN_RAYS, np.int32)
        self._dist = np.zeros(SCAN_RAYS, np.float64)
        self.every = int(round(SAMPLE_S / m.opt.timestep))
        self.scan_every = int(round(SCAN_EVERY_S / m.opt.timestep))
        self.k = 0
        self.rows = []
        self.first = {}                 # watched geom -> first time a Rover geom touched it
        self.touching = {}              # watched geom -> set of Rover geoms that touched it
        self.scan = {g: {"rays_max": 0, "min_range_m": None} for g in scan_targets}
        self.max_obstacle_pen = 0.0
        self._wq = [body.wheel_qadr[n] for n in M.DRIVEN]
        self._w0 = np.array([body.d.qpos[q] for q in self._wq])
        self.sample()

    def __call__(self, body):
        self.k += 1
        d = body.d
        for i in range(d.ncon):
            c = d.contact[i]
            if c.dist > 0:
                continue
            g1, g2 = int(c.geom1), int(c.geom2)
            for a, o in ((g1, g2), (g2, g1)):
                if a in self.rover:
                    if o in self.watch_ids:
                        nm = self.watch_ids[o]
                        self.first.setdefault(nm, self.b.time)
                        self.touching.setdefault(nm, set()).add(self.b.m.geom(a).name)
                    if o in self.b.obstacle_geoms:
                        self.max_obstacle_pen = max(self.max_obstacle_pen, -float(c.dist))
        if self.k % self.every == 0:
            self.sample()
        if self.scan_ids and self.k % self.scan_every == 0:
            self.cast()

    def belly_on_terrain(self) -> bool:
        d = self.b.d
        for i in range(d.ncon):
            c = d.contact[i]
            g1, g2 = int(c.geom1), int(c.geom2)
            if c.dist <= 0 and ((g1 == self.belly and g2 in self.terrain) or (g2 == self.belly and g1 in self.terrain)):
                return True
        return False

    def sample(self):
        b = self.b
        R = b.d.xmat[b.chassis_id].reshape(3, 3)
        p, r = _pitch_roll(R)
        w = np.array([b.d.qpos[q] for q in self._wq])
        x, y, yaw = b.pose_world()
        self.rows.append((b.time, x, y, float(b.d.qpos[b.root_qadr + 2]), yaw, p, r, b.speed(),
                          float(np.mean(w - self._w0)) * b.geo.wheel_r, self.belly_on_terrain()))

    def cast(self):
        b = self.b
        d, m = b.d, b.m
        R = d.site_xmat[self.site].reshape(3, 3)
        vec = (self.dirs @ R.T).ravel()
        mujoco.mj_multiRay(m, d, d.site_xpos[self.site], vec, SC_LIDAR_MASK, 1, -1, self._gid, self._dist,
                           None, SCAN_RAYS, SCAN_RANGE_M)
        for gid, name in self.scan_ids.items():
            hit = self._gid == gid
            n = int(hit.sum())
            s = self.scan[name]
            s["rays_max"] = max(s["rays_max"], n)
            if n:
                r = float(self._dist[hit].min())
                s["min_range_m"] = r if s["min_range_m"] is None else min(s["min_range_m"], r)


# A.3's lidar mask: terrain and obstacles, never the Rover (sim/mujoco_body/robot.py _MASK_LIDAR)
SC_LIDAR_MASK = np.array([1 if g in (M.G_TERRAIN, M.G_OBSTACLE) else 0 for g in range(6)], np.uint8)


def held_for(rows, after_t, until_t, v) -> float:
    """Seconds between `after_t` and `until_t` with the chassis' speed under
    HELD_SPEED_FRAC of the commanded `v`."""
    if after_t is None:
        return 0.0
    n = 0
    for r in rows:
        if after_t <= r[0] <= until_t and r[7] < HELD_SPEED_FRAC * abs(v):
            n += 1
    return round(n * SAMPLE_S, 3)


def _still_windows(rows, t0, t1, need_belly: bool) -> bool:
    """A.4's "speed under 1 mm/s for 1 s", read as the chassis' net
    displacement over a 1 s window under 1 mm (a speed sampled every 10 ms
    reads a chassis shuddering against an edge as moving). With `need_belly`,
    the belly also touched terrain in that window."""
    w = int(round(STUCK_HOLD_S / SAMPLE_S))
    sel = [r for r in rows if t0 <= r[0] <= t1]
    for k in range(w, len(sel)):
        a, b = sel[k - w], sel[k]
        if math.hypot(b[1] - a[1], b[2] - a[2]) < STUCK_SPEED_M_S * STUCK_HOLD_S:
            if not need_belly or any(r[9] for r in sel[k - w:k + 1]):
                return True
    return False


def stuck(rows, t0, t1) -> bool:
    """A.4: commanded motion, the chassis still (above) for 1 s, and a belly
    contact with terrain."""
    return _still_windows(rows, t0, t1, need_belly=True)


def stalled(rows, t0, t1) -> bool:
    """The chassis still for 1 s while commanded (the stuck rule without the
    belly term, for a Rover held by an obstacle)."""
    return _still_windows(rows, t0, t1, need_belly=False)


def place_in(prefer: str, seed: str, start_of, **kw) -> tuple:
    """(house, placement): the run's own house first, the other when 3.263's
    rule, the footprint and the lane admit nothing there (scaled_house is
    8.1 x 4.2 m: the larger pieces rarely fit). The row records both."""
    order = [prefer] + [h for h in HOUSES if h != prefer]
    for h in order:
        try:
            return h, SC.place(lanes(h), seed, start_of, **kw)
        except SC.NoPlacement:
            continue
    raise SC.NoPlacement(f"no placement in {order} for {seed}")


def build(house, start, scene, start_z=0.0, visuals=False, render_size=(960, 540)) -> MujocoBody:
    x, y, yaw = start
    return MujocoBody(house, params=params(), pose=M.world_to_grid(x, y, yaw, SC.CELL_M), scene=scene,
                      start_z=start_z, visuals=visuals, render_size=render_size)


def drive(body, probe, v_l, v_r, until, t_max):
    """The standing command until `until(body, probe)` or `t_max` s of body time."""
    r = body.geo.wheel_r
    body.set_wheel_velocity(v_l / r, v_r / r)
    t0 = body.time
    while body.time - t0 < t_max - 1e-9:
        body.advance_steps(10, probe)
        if until is not None and until(body, probe):
            return True
    return False


def r6(x):
    return None if x is None else round(float(x), 6)


# -- C1: at rest ------------------------------------------------------------------

def c1_scenes() -> tuple:
    hs = scene_file()["edge"]["heights_m"]
    return (("hardwood", None), *((f"edge-{k}-{int(round(h * 1000))}mm", (k, h)) for k in ("hard", "soft")
                                  for h in hs), ("shag", None), ("corner", None), ("board", None))


def scene_at(kind: str, arg, anchor, heading):
    """(scene fragments, how far the scene's near side is ahead of `anchor`
    along `heading` -- negative: behind it)."""
    S = scene_file()
    if kind == "hardwood":
        return {}, 0.0
    if kind.startswith("edge-"):
        ek, h = arg
        E = S["edge"]
        return SC.slab("edge", anchor, heading, h, E["depth_m"], E["width_m"], soft=edge_soft(ek, h),
                       friction=E["friction"]), 0.0
    if kind == "shag":
        Sh = S["shag"]
        return SC.slab("shag", anchor, heading, Sh["height_m"], Sh["depth_m"], Sh["width_m"],
                       soft=edge_soft("shag", Sh["height_m"])), 0.0
    if kind == "corner":
        return SC.corner(anchor, heading, S), 0.0
    if kind == "board":
        return SC.board(anchor, heading, S), -S["board"]["deck_length_m"] / 2
    raise ValueError(kind)


def footprint_at(kind: str, arg, anchor, heading) -> list:
    """The rectangles `scene_at`'s pieces stand on (`SC.footprint_clear`)."""
    S = scene_file()
    if kind == "hardwood":
        return []
    if kind.startswith("edge-"):
        return [SC.slab_rect(anchor, heading, S["edge"]["depth_m"], S["edge"]["width_m"])]
    if kind == "shag":
        return [SC.slab_rect(anchor, heading, S["shag"]["depth_m"], S["shag"]["width_m"])]
    if kind == "corner":
        return SC.corner_rects(anchor, heading, S)
    if kind == "board":
        return [SC.board_rect(anchor, heading, S)]
    raise ValueError(kind)


def c1_run(kind: str, arg, house: str) -> dict:
    half_len = M.Geometry().length / 2
    # The scene's near side along the approach: the board's near end, the
    # corner's wall's near end (it runs back alongside), else the anchor.
    near = {"board": -scene_file()["board"]["deck_length_m"] / 2,
            "corner": -scene_file()["corner"]["wall_length_m"]}.get(kind, 0.0)
    back = REST_OFF_M + half_len - near

    def start_of(anchor, h):
        u = SC.unit(h)
        return anchor[0] - u[0] * back, anchor[1] - u[1] * back, h
    prefer = house
    house, pl = place_in(prefer, f"c1-{kind}-{prefer}-{SEED}", start_of, forward_m=REST_OFF_M - 0.05,
                         footprint_of=lambda a, h: footprint_at(kind, arg, a, h))
    frag, _ = scene_at(kind, arg, pl["anchor"], pl["heading"])
    body = build(house, pl["start"], frag)
    p0 = body.body_positions()
    worst_move, worst_pen = 0.0, body.max_penetration()

    def each(b):
        nonlocal worst_move, worst_pen
        worst_move = max(worst_move, float(np.abs(b.d.xpos - p0).max()))       # every step
        worst_pen = max(worst_pen, b.max_penetration())
    body.advance(REST_S, each_step=each)
    worst_move = max(worst_move, float(np.abs(body.body_positions() - p0).max()))
    return {"scene": kind, "house": house, "preferred_house": prefer, "placement": pl, "rest_s": REST_S,
            "max_displacement_m": r6(worst_move), "max_penetration_m": r6(worst_pen),
            "met": worst_move <= REST_MOVE_BAR_M and worst_pen <= REST_PEN_BAR_M}


def c1_jobs():
    return [("c1", (kind, arg, house)) for kind, arg in c1_scenes() for house in HOUSES]


# -- C3: the edges ----------------------------------------------------------------

def edge_kinds() -> tuple:
    """The nine edges: hard and soft at the scene file's heights, and the
    shag's own edge at its pile height (one source for runs and records)."""
    S = scene_file()
    hs = tuple(S["edge"]["heights_m"])
    return (tuple(("hard", h) for h in hs) + tuple(("soft", h) for h in hs)
            + (("shag", S["shag"]["height_m"]),))


def edge_run(kind: str, height: float, angle: int, v: float, i: int) -> dict:
    prefer = HOUSES[i % 2]
    th = math.radians(angle)
    along = EDGE_START_M / math.cos(th)

    def start_of(anchor, h):
        u = SC.unit(h)
        return anchor[0] - u[0] * along, anchor[1] - u[1] * along, h
    seed = f"c3-{kind}-{int(round(height * 1000))}-{angle}-{v}-{i}-{SEED}"
    S = scene_file()
    house, pl = place_in(prefer, seed, start_of, forward_m=(EDGE_START_M + PAST_M + 0.15) / math.cos(th),
                  jitter=JITTER, footprint_of=lambda a, h: [SC.slab_rect(a, h + th, S["edge"]["depth_m"],
                                                                         S["edge"]["width_m"])])
    normal = pl["heading"] + th
    if kind == "shag":
        Sh = S["shag"]
        frag = SC.slab("edge", pl["anchor"], normal, Sh["height_m"], S["edge"]["depth_m"], S["edge"]["width_m"],
                       soft=edge_soft("shag", height))
    else:
        frag = SC.slab("edge", pl["anchor"], normal, height, S["edge"]["depth_m"], S["edge"]["width_m"],
                       soft=edge_soft(kind, height), friction=S["edge"]["friction"])
    body = build(house, pl["start"], frag)
    probe = Probe(body, watch=("edge",))
    n = SC.unit(normal)
    a = np.asarray(pl["anchor"])

    def past(b):
        x, y, _ = b.pose_world()
        return float((np.array([x, y]) - a) @ n)
    t_nom = (EDGE_START_M + PAST_M) / math.cos(th) / v
    crossed = drive(body, probe, v, v, lambda b, p: past(b) >= PAST_M, t_nom + HOLD_EXTRA_S)
    t_end = body.time
    rows = probe.rows
    first = probe.first.get("edge")
    x0, y0 = rows[0][1], rows[0][2]
    body_travel = math.hypot(rows[-1][1] - x0, rows[-1][2] - y0)
    rim = abs(rows[-1][8])
    return {"edge": kind, "height_m": height, "angle_deg": angle, "speed_m_s": v, "i": i, "house": house, "preferred_house": prefer,
            "placement": pl, "outcome": "crossed" if crossed else "held",
            "t_cross_s": r6(t_end) if crossed else None, "t_end_s": r6(t_end), "t_nominal_s": r6(t_nom),
            "first_contact_s": r6(first),
            "held_s": held_for(rows, first, t_end, v),
            "pitch_max_deg": r6(max(abs(r[5]) for r in rows)), "roll_max_deg": r6(max(abs(r[6]) for r in rows)),
            "stuck": stuck(rows, 0.0, t_end),
            "past_end_m": r6(past(body)), "body_travel_m": r6(body_travel), "rim_travel_m": r6(rim),
            "slip": r6(1 - body_travel / rim) if rim > 1e-6 else None,
            "rover_on_edge": sorted(probe.touching.get("edge", ())),
            "rover_obstacle_pen_m": r6(probe.max_obstacle_pen)}


def c3_jobs():
    return [("c3", (k, h, ang, v, i)) for k, h in edge_kinds() for ang in EDGE_ANGLES for v in EDGE_SPEEDS
            for i in range(N)]


# -- C2: the board ----------------------------------------------------------------

def _deck_corners(body, bid, B):
    R = body.d.xmat[bid].reshape(3, 3)
    p = body.d.xpos[bid]
    L, W, t = B["deck_length_m"] / 2, B["deck_width_m"] / 2, B["deck_thickness_m"]
    return np.array([p + R @ np.array([sx * L, sy * W, t]) for sx in (-1, 1) for sy in (-1, 1)])


def _near_underside(body, bid, B):
    """The lower of the deck's two near-end underside corners (the board's -x
    end, the one facing the Rover), m above the floor plane."""
    R = body.d.xmat[bid].reshape(3, 3)
    p = body.d.xpos[bid]
    L, W = B["deck_length_m"] / 2, B["deck_width_m"] / 2
    return min(float((p + R @ np.array([-L, sy * W, 0.0]))[2]) for sy in (-1, 1))


def _plate_top(body):
    R = body.d.xmat[body.chassis_id].reshape(3, 3)
    p = body.d.xpos[body.chassis_id]
    lo, hi = next((lo, hi) for nm, lo, hi in M.CAD_BOXES if nm == "top_plate")
    return max(float((p + R @ np.array([x, y, hi[2]]))[2]) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]))


BOARD_VARIANTS = ("level", "rocked", "rug")   # C2's board; 3.329.C2's (1) rocked back and (2) on the rug
RUG_BEHIND_M = 0.20               # 3.329.C2 (2): the rug runs this far behind the Rover's rear at the start


def board_run(v: float, i: int, variant: str = "level") -> dict:
    """C2's run; `variant` "rocked" starts the board rocked back (its near
    end raised, `SC.board_rocked`), "rug" lays it and the Rover on the rug
    (3.329.C2). Everything else, and every measure, is C2's."""
    if variant not in BOARD_VARIANTS:
        raise ValueError(variant)
    prefer = HOUSES[i % 2]
    S = scene_file()
    B = S["board"]
    half_len = M.Geometry().length / 2
    # the deck's near end ahead of its centre, in plan
    near = B["deck_length_m"] / 2 * (math.cos(SC.board_rocked_tilt(S)) if variant == "rocked" else 1.0)
    back = near + BOARD_SHORT_M + half_len
    t_drive = BOARD_SHORT_M / v + BOARD_AFTER_S

    def start_of(anchor, h):
        u = SC.unit(h)
        return anchor[0] - u[0] * back, anchor[1] - u[1] * back, h
    seed = f"c2-{v}-{i}-{SEED}" if variant == "level" else f"c2{variant}-{v}-{i}-{SEED}"
    # the deck's far end ahead of its centre, in plan (the rocked one's top edge leans out)
    far = SC.board_rocked_rect((0, 0), 0.0, S)[1][0] if variant == "rocked" else near
    reach = back + far + v * BOARD_AFTER_S + 0.10
    push = v * BOARD_AFTER_S
    rug_x0 = -(back + half_len + RUG_BEHIND_M)

    def swept(a, h):
        # the deck where it lies, and as far ahead as the push can carry it
        u = SC.unit(h)
        c = np.asarray(a) + u * push / 2
        out = [(tuple(c), (far + push / 2, B["deck_width_m"] / 2), h)]
        if variant == "rug":
            out.append(SC.slab_rect(a, h, S["rug"]["depth_m"], S["rug"]["width_m"], rug_x0))
        return out
    house, pl = place_in(prefer, seed, start_of, forward_m=reach, jitter=JITTER, footprint_of=swept)
    if variant == "level":
        frag, z0 = SC.board(pl["anchor"], pl["heading"], S), 0.0
    elif variant == "rocked":
        frag, z0 = SC.board_rocked(pl["anchor"], pl["heading"], S), 0.0
    else:
        G = S["rug"]
        if rug_x0 + G["depth_m"] < near + push + 0.10:
            raise ValueError("rug.depth_m does not reach past the board's furthest push")
        frag = SC.merge(SC.board(pl["anchor"], pl["heading"], S, z=G["height_m"]),
                        SC.rug_under_board(pl["anchor"], pl["heading"], rug_x0, S, rug_soft()))
        z0 = G["height_m"]
    body = build(house, pl["start"], frag, start_z=z0)
    bid = mujoco.mj_name2id(body.m, mujoco.mjtObj.mjOBJ_BODY, "board")
    bq = body.m.jnt_qposadr[mujoco.mj_name2id(body.m, mujoco.mjtObj.mjOBJ_JOINT, "board_root")]
    board_geoms = ("board/deck", "board/rocker")
    house_geoms = {g for g in body.obstacle_geoms if not body.m.geom(g).name.startswith("board/")}
    probe = Probe(body, watch=board_geoms, scan_targets=board_geoms)
    p0 = body.d.xpos[bid].copy()
    z_axis0 = body.d.xmat[bid].reshape(3, 3)[:, 2].copy()
    u = SC.unit(pl["heading"])
    x0, y0, _ = body.pose_world()
    track = {"tilt": 0.0, "travel": 0.0, "corner_over_plate_max": -1.0, "deepest": -1.0,
             "corner_over_plate_at_deepest": None, "corner_rise_max": 0.0, "board_met_house": False}
    corner0 = float(_deck_corners(body, bid, B)[:, 2].max())
    plate0 = _plate_top(body)

    def each(b):
        probe(b)
        if probe.k % probe.every:
            return
        R = b.d.xmat[bid].reshape(3, 3)
        tilt = math.degrees(math.acos(max(-1.0, min(1.0, float(R[:, 2] @ z_axis0)))))
        track["tilt"] = max(track["tilt"], tilt)
        track["travel"] = max(track["travel"], float(np.hypot(*(b.d.xpos[bid][:2] - p0[:2]))))
        hc = float(_deck_corners(b, bid, B)[:, 2].max())
        track["corner_rise_max"] = max(track["corner_rise_max"], hc - corner0)
        over = hc - _plate_top(b)
        track["corner_over_plate_max"] = max(track["corner_over_plate_max"], over)
        x, y, _ = b.pose_world()
        adv = float((np.array([x - x0, y - y0])) @ u)
        if adv > track["deepest"]:
            track["deepest"], track["corner_over_plate_at_deepest"] = adv, over
        for k in range(b.d.ncon):
            c = b.d.contact[k]
            g1, g2 = int(c.geom1), int(c.geom2)
            if c.dist <= 0 and ((g1 in house_geoms and b.m.geom(g2).name.startswith("board/"))
                                or (g2 in house_geoms and b.m.geom(g1).name.startswith("board/"))):
                track["board_met_house"] = True

    drive(body, each, v, v, None, t_drive)
    rows = probe.rows
    first = min((probe.first[g] for g in board_geoms if g in probe.first), default=None)
    body_travel = math.hypot(rows[-1][1] - rows[0][1], rows[-1][2] - rows[0][2])
    rim = abs(rows[-1][8])
    rocks, slides = track["tilt"] >= ROCK_DEG, track["travel"] >= SLIDE_M
    scan = {g: probe.scan[g] for g in board_geoms}
    extra = {} if variant == "level" else {
        "variant": variant, "board_start_tilt_deg": r6(math.degrees(math.acos(max(-1.0, min(1.0, float(z_axis0[2])))))),
        "deck_corner_over_plate_at_start_m": r6(corner0 - plate0),
        "deck_near_underside_over_plate_at_start_m": r6(_near_underside(body, bid, B) - plate0)}
    return {**extra, "speed_m_s": v, "i": i, "house": house, "preferred_house": prefer, "placement": pl, "t_drive_s": r6(t_drive),
            "response": "rocks" if rocks and not slides else "slides" if slides and not rocks
            else "rocks and slides" if rocks else "wall",
            "board_tilt_max_deg": r6(track["tilt"]), "board_travel_m": r6(track["travel"]),
            "deck_corner_rise_max_m": r6(track["corner_rise_max"]),
            "deck_corner_over_plate_at_deepest_m": r6(track["corner_over_plate_at_deepest"]),
            "deck_corner_over_plate_max_m": r6(track["corner_over_plate_max"]),
            "rover_deepest_m": r6(track["deepest"]),
            "scan_saw_board": any(s["rays_max"] for s in scan.values()),
            "scan_board_rays_max": max(s["rays_max"] for s in scan.values()),
            "scan_board_min_range_m": r6(min((s["min_range_m"] for s in scan.values()
                                             if s["min_range_m"] is not None), default=None)),
            "first_contact_s": r6(first), "rover_on_board": sorted(set().union(*probe.touching.values()))
            if probe.touching else [],
            "wheel_travel_m": r6(rim), "body_travel_m": r6(body_travel),
            "slip": r6(1 - body_travel / rim) if rim > 1e-6 else None,
            "rover_pitch_max_deg": r6(max(abs(r[5]) for r in rows)),
            "stalled": stalled(rows, 0.0, body.time), "board_met_house": track["board_met_house"],
            "board_mass_kg": r6(body.m.body_subtreemass[bid]), "board_qadr": int(bq)}


def c2_jobs():
    return [("c2", (v, i)) for v in BOARD_SPEEDS for i in range(N)]


def rug_soft() -> dict:
    """3.329.C2 (2): the rug's layer, calibrated as C's soft slabs are."""
    G = scene_file()["rug"]
    return soft(G["height_m"], G["height_m"] * G["sink_fraction"], G["damping_ratio"], G["friction"])


def c2v_jobs(variant):
    """3.329.C2's board runs (run by `evaluations/mujoco-3329/C2/runs.py`)."""
    return [(v, i, variant) for v in BOARD_SPEEDS for i in range(N)]


# -- the shag: straight and pivots, on the pile and on hardwood ---------------------

def shag_run(floor: str, test: str, a, w: float, i: int) -> dict:
    """`test` "straight": 1 m at `w` m/s; "pivot": `a` degrees in place, the
    wheels at `w` m/s, stopped when the encoders say `a` at the nominal track."""
    prefer = HOUSES[i % 2]
    S = scene_file()
    Sh = S["shag"]
    inside = 0.40 if test == "straight" else 0.70

    def start_of(anchor, h):
        u = SC.unit(h)
        return anchor[0] + u[0] * inside, anchor[1] + u[1] * inside, h
    seed = f"shag-{floor}-{test}-{a}-{w}-{i}-{SEED}"
    fwd = STRAIGHT_M + 0.15 if test == "straight" else 0.0
    house, pl = place_in(prefer, seed, start_of, forward_m=fwd,
                  gap_m=PIVOT_GAP_M if test == "pivot" else 0.0, jitter=JITTER,
                  footprint_of=lambda a, h: [SC.slab_rect(a, h, Sh["depth_m"], Sh["width_m"])])
    if floor == "shag":
        frag = SC.slab("shag", pl["anchor"], pl["heading"], Sh["height_m"], Sh["depth_m"], Sh["width_m"],
                       soft=edge_soft("shag", Sh["height_m"]))
        z0 = Sh["height_m"]
    else:
        frag, z0 = {}, 0.0
    body = build(house, pl["start"], frag, start_z=z0)
    probe = Probe(body)
    x0, y0, yaw0 = body.pose_world()
    z_rest = float(body.d.qpos[body.root_qadr + 2])
    geo = body.geo
    if test == "straight":
        done = drive(body, probe, w, w, lambda b, p: math.hypot(b.pose_world()[0] - x0, b.pose_world()[1] - y0)
                     >= STRAIGHT_M, STRAIGHT_M / w + HOLD_EXTRA_S)
    else:
        c0 = body.encoder_counts()
        per = 2 * math.pi * geo.wheel_r / COUNTS_PER_REV

        def said(b):
            c = b.encoder_counts()
            return math.degrees(((c[1] - c0[1]) - (c[0] - c0[0])) * per / geo.track)
        done = drive(body, probe, -w, w, lambda b, p: said(b) >= a,
                     math.radians(a) * geo.track / 2 / w * 3 + HOLD_EXTRA_S)
        t_cmd = body.time
        drive(body, probe, 0.0, 0.0, None, 1.0)
    rows = probe.rows
    x1, y1, yaw1 = body.pose_world()
    turned = 0.0
    for p, q in zip(rows, rows[1:]):
        turned += (q[4] - p[4] + math.pi) % (2 * math.pi) - math.pi
    rim = abs(rows[-1][8]) if test == "straight" else None
    travel = math.hypot(x1 - x0, y1 - y0)
    out = {"floor": floor, "test": test, "angle_deg": a, "speed_m_s": w, "i": i, "house": house, "preferred_house": prefer, "placement": pl,
           "completed": done, "t_s": r6(body.time if test == "straight" else t_cmd),
           "pitch_max_deg": r6(max(abs(r[5]) for r in rows)), "roll_max_deg": r6(max(abs(r[6]) for r in rows)),
           "z_rest_m": r6(z_rest), "body_travel_m": r6(travel),
           # a pivot stands still by design: A.4's stuck applies to the straight runs only
           "stuck": stuck(rows, 0.0, body.time) if test == "straight" else None}
    if test == "straight":
        out.update({"rim_travel_m": r6(rim), "slip": r6(1 - travel / rim) if rim > 1e-6 else None,
                    "yaw_drift_deg": r6(math.degrees(turned))})
    else:
        out.update({"encoders_said_deg": r6(said(body)), "turned_deg": r6(math.degrees(turned)),
                    "turn_ratio": r6(math.degrees(turned) / said(body)) if said(body) else None})
    return out


def shag_jobs():
    jobs = []
    for floor in ("shag", "hardwood"):
        for w in SHAG_SPEEDS:
            jobs += [("shag", (floor, "straight", None, w, i)) for i in range(N)]
        for a in PIVOT_DEGS:
            for w in PIVOT_WHEEL_M_S:
                jobs += [("shag", (floor, "pivot", a, w, i)) for i in range(N)]
    return jobs


# -- the corner ---------------------------------------------------------------------

def corner_run(v: float, i: int) -> dict:
    prefer = HOUSES[i % 2]
    S = scene_file()
    side = +1 if (i // 2) % 2 == 0 else -1     # independent of the house (i % 2): L, L, R, R, L

    def start_of(anchor, h):
        u = SC.unit(h)
        return anchor[0] - u[0] * CORNER_START_M, anchor[1] - u[1] * CORNER_START_M, h
    seed = f"corner-{v}-{i}-{SEED}"
    house, pl = place_in(prefer, seed, start_of, forward_m=CORNER_START_M + 0.05, jitter=JITTER,
                  footprint_of=lambda a, h: SC.corner_rects(a, h, S, side))
    body = build(house, pl["start"], SC.corner(pl["anchor"], pl["heading"], S, side=side))
    probe = Probe(body, watch=("corner_step", "corner_wall"), scan_targets=("corner_step", "corner_wall"))
    x0, y0, _ = body.pose_world()
    t_max = CORNER_START_M / v + CORNER_PUSH_S + 3.0
    drive(body, probe, v, v, lambda b, p: "corner_step" in p.first and b.time - p.first["corner_step"]
          >= CORNER_PUSH_S, t_max)
    t_push = body.time
    rows_push = list(probe.rows)
    first = probe.first.get("corner_step")
    xa, ya, _ = body.pose_world()
    rim_a = rows_push[-1][8]
    k_first = next((k for k, r in enumerate(rows_push) if first is not None and r[0] >= first), len(rows_push) - 1)
    after_body = math.hypot(rows_push[-1][1] - rows_push[k_first][1], rows_push[-1][2] - rows_push[k_first][2])
    after_rim = abs(rows_push[-1][8] - rows_push[k_first][8])
    drive(body, probe, -CORNER_BACK_M_S, -CORNER_BACK_M_S, None, CORNER_BACK_S)
    xb, yb, _ = body.pose_world()
    u = SC.unit(pl["heading"])
    astern = float(np.array([xa - xb, ya - yb]) @ u)
    rows = probe.rows
    z0 = rows[0][3]
    return {"speed_m_s": v, "i": i, "house": house, "preferred_house": prefer, "wall_side": "left" if side > 0 else "right",
            "placement": pl, "touched_step": first is not None, "first_contact_s": r6(first),
            "rover_on_step": sorted(probe.touching.get("corner_step", ())),
            "touched_wall": "corner_wall" in probe.first, "rover_on_wall": sorted(probe.touching.get("corner_wall", ())),
            "pitch_max_deg": r6(max(abs(r[5]) for r in rows_push)),
            "climb_max_m": r6(max(r[3] for r in rows_push) - z0),
            "stalled_at_step": stalled(rows_push, first if first is not None else 0.0, t_push),
            "push_wheel_travel_m": r6(after_rim), "push_body_travel_m": r6(after_body),
            "push_slip": r6(1 - after_body / after_rim) if after_rim > 1e-6 else None,
            "advance_m": r6(float(np.array([xa - x0, ya - y0]) @ u)), "rim_travel_m": r6(rim_a),
            "astern_m": r6(astern), "astern_commanded_m": CORNER_BACK_M_S * CORNER_BACK_S,
            "scan_step_rays_max": probe.scan["corner_step"]["rays_max"],
            "scan_step_min_range_m": r6(probe.scan["corner_step"]["min_range_m"]),
            "scan_wall_min_range_m": r6(probe.scan["corner_wall"]["min_range_m"]),
            "rover_obstacle_pen_m": r6(probe.max_obstacle_pen)}


def corner_jobs():
    return [("corner", (v, i)) for v in CORNER_SPEEDS for i in range(N)]


# -- driving it -------------------------------------------------------------------

RUNNERS = {"c1": c1_run, "c3": edge_run, "c2": board_run, "shag": shag_run, "corner": corner_run}
JOBS = {"c1": c1_jobs, "c2": c2_jobs, "c3": c3_jobs, "shag": shag_jobs, "corner": corner_jobs}
FILES = {"c1": "c1.json", "c2": "c2_board.json", "c3": "c3_edges.json", "shag": "shag.json", "corner": "corner.json"}


def run_job(job):
    kind, args = job
    return RUNNERS[kind](*args)


def soft_table() -> list:
    S = scene_file()
    out = [edge_soft("soft", h) for h in S["edge"]["heights_m"]]
    out.append(dict(edge_soft("shag", S["shag"]["height_m"]), layer="shag"))
    return [{k: r6(v) if isinstance(v, float) else v for k, v in d.items()} for d in out]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="c1,c2,c3,shag,corner")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--results", default=str(RESULTS),
                    help="where the records go (3.409: results-kp20)")
    a = ap.parse_args()
    results = Path(a.results)
    refuse_frozen(results, provenance()["_pid"])
    kinds = a.only.split(",")
    unknown = [k for k in kinds if k not in JOBS]
    if unknown:
        raise SystemExit(f"unknown --only {unknown}: one of {sorted(JOBS)}")
    results.mkdir(parents=True, exist_ok=True)
    from multiprocessing import Pool
    for kind in kinds:
        # The stamp is taken before a kind runs and checked after (review):
        # the workers read their inputs lazily, so an edit mid-run would
        # otherwise sit under a clean stamp.
        stamp = provenance()
        jobs = JOBS[kind]()
        with Pool(a.jobs) as pool:
            rows = pool.map(run_job, jobs, chunksize=1)
        if provenance() != stamp:
            raise SystemExit(f"{kind}: an input changed while it ran ({stamp['_commit']} -> "
                             f"{provenance()['_commit']}); nothing written")
        rec = {**stamp, "_rows": len(rows), "_scenes": str(SC.SCENES.relative_to(ROOT)),
               "_soft_layers": soft_table(), "rows": rows}
        (results / FILES[kind]).write_text(json.dumps(rec, indent=1) + "\n")
        print(kind, len(rows), "rows ->", FILES[kind])


if __name__ == "__main__":
    main()
