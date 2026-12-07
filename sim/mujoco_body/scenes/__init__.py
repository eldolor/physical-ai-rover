# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The MuJoCo body's scenes (PLAN-ros-alignment 3.329.C): hardwood, mat, rug
and tile edges, shag, a corner and the balance board, laid into a house.

Each builder returns MJCF fragments for `model.mjcf(scene=...)`:
{"asset", "world", "contact"}. Every physical value is `scenes.yaml`'s, and
each one there is a [PLACEHOLDER] until the attended Rover session (3.329 D).

Geom classes (A.1, A.4): edge slabs and shag are terrain (group 0, the lidar's
mask sees them, A.4 never counts a Rover geom on them as a safety contact);
the corner's step and wall and the board are obstacles (group 2).

Placement is 3.263's seeded rule (`tests/felt_sweep.py lay_boards`, itself
`sim/maps scatter_low`'s): a scene's anchor is the centre of a reachable
cell whose eight neighbours are plain floor with nothing on them, never
within 1 m of the house's start, never one whose loss would cut off floor.
The Rover's approach heading is one of the four the house is drawn on, taken
in seeded order; a placement stands only when the Rover's lane is clear of
the house on MuJoCo's own geometry (`lane_clear`).
"""

from __future__ import annotations

import math
import random
from pathlib import Path

import numpy as np
import yaml

from sim.mujoco_body import model as M

SCENES = Path(__file__).with_name("scenes.yaml")
KEEP_M = 1.0                 # 3.263's rule: no scene anchor within this of the house's start
CELL_M = 0.30                # sim.grid_world.OUTLINE_CELL_M (pinned by the tests)
LANE_CAP_M = 3.0             # the longest lane `lane_clear` judges (T's cap)

ROVER_BODIES = ("chassis",) + tuple(f"wheel_{n}" for n in M.WHEELS)
ROVER_GEOMS = (("rover/chassis",) + tuple(f"rover/{nm}" for nm, _, _ in M.CAD_BOXES)
               + ("rover/lidar",) + tuple(f"rover/{n}" for n in M.WHEELS))


def load_scenes(path: Path = SCENES) -> dict:
    return yaml.safe_load(Path(path).read_text())


def _f(v) -> str:
    return " ".join(repr(float(x)) for x in v)


def yaw_quat(yaw: float) -> tuple:
    return (math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2))


def unit(yaw: float) -> np.ndarray:
    return np.array([math.cos(yaw), math.sin(yaw)])


# Visual only (no mass, no contact): each piece its own colour, so a video shows it.
MATERIALS = {"mat_scene_hard": "0.55 0.56 0.60 1", "mat_scene_soft": "0.48 0.30 0.52 1",
             "mat_scene_step": "0.62 0.45 0.25 1"}


def _material(name: str) -> str:
    return f'<material name="{name}" rgba="{MATERIALS[name]}"/>'


def merge(*frags) -> dict:
    """Fragments joined; an asset already present is not repeated (two pieces
    may share a material)."""
    out = {"asset": "", "world": "", "contact": ""}
    for f in frags:
        for k in out:
            v = f.get(k, "")
            if k == "asset" and v and v in out[k]:
                continue
            out[k] += v
    return out


# -- footprints: where a piece stands, as (centre_xy, half_xy, yaw) rectangles --------

def slab_rect(anchor, normal_yaw: float, depth: float, width: float, x0: float = 0.0) -> tuple:
    c = np.asarray(anchor, float) + unit(normal_yaw) * (x0 + depth / 2)
    return (tuple(c), (depth / 2, width / 2), normal_yaw)


def corner_rects(anchor, heading: float, S: dict, side: int = +1) -> list:
    """The corner's step and wall (see `corner`)."""
    C = S["corner"]
    u, v = unit(heading), unit(heading + math.pi / 2)
    a = np.asarray(anchor, float)
    half_w = M.Geometry().width / 2
    off = side * (half_w + C["wall_gap_m"] + C["wall_thickness_m"] / 2)
    x_lo, x_hi = -C["wall_length_m"], C["step_depth_m"]
    return [(tuple(a + u * C["step_depth_m"] / 2), (C["step_depth_m"] / 2, C["step_width_m"] / 2), heading),
            (tuple(a + u * (x_lo + x_hi) / 2 + v * off), ((x_hi - x_lo) / 2, C["wall_thickness_m"] / 2), heading)]


def board_rect(centre_xy, yaw: float, S: dict) -> tuple:
    B = S["board"]
    return (tuple(centre_xy), (B["deck_length_m"] / 2, B["deck_width_m"] / 2), yaw)


FOOTPRINT_STEP_M = 0.05


def footprint_clear(world, rects) -> bool:
    """No point of any rectangle (sampled every 5 cm, edges included) lies on
    a house wall, on an object or off the map: a scene piece never stands in
    the house's own geometry."""
    from sim.grid_world import CELL_WALL
    layout = world.layout if isinstance(world.layout, list) else world.layout.splitlines()
    for (cx, cy), (hx, hy), yaw in rects:
        u, v = unit(yaw), unit(yaw + math.pi / 2)
        nx, ny = max(1, math.ceil(2 * hx / FOOTPRINT_STEP_M)), max(1, math.ceil(2 * hy / FOOTPRINT_STEP_M))
        for i in range(nx + 1):
            for j in range(ny + 1):
                a, b = -hx + 2 * hx * i / nx, -hy + 2 * hy * j / ny
                x, y = cx + u[0] * a + v[0] * b, cy + u[1] * a + v[1] * b
                gx, gy = math.floor(x / CELL_M), math.floor(-y / CELL_M)
                if not (0 <= gy < len(layout) and 0 <= gx < len(layout[gy])):
                    return False
                if layout[gy][gx] == CELL_WALL or (gx, gy) in world.objects:
                    return False
    return True


# -- the pieces ------------------------------------------------------------------

def box(name: str, cls: str, centre_xy, z_lo: float, z_hi: float, half_xy, yaw: float,
        material: str = "mat_wall", friction: float | None = None) -> dict:
    """A static box, yawed, from `z_lo` to `z_hi`: terrain or obstacle;
    `friction` its sliding friction (None: MuJoCo's default, 1)."""
    grp = {"terrain": M.G_TERRAIN, "obstacle": M.G_OBSTACLE}[cls]
    c = (centre_xy[0], centre_xy[1], (z_lo + z_hi) / 2)
    hs = (half_xy[0], half_xy[1], (z_hi - z_lo) / 2)
    return {"world": f'<geom name="{name}" type="box" pos="{_f(c)}" size="{_f(hs)}" '
                     f'quat="{_f(yaw_quat(yaw))}" group="{grp}" contype="0" conaffinity="1" '
                     + (f'friction="{float(friction)!r} 0.005 0.0001" ' if friction is not None else '')
                     + f'material="{material}"/>'}


def soft_box(name: str, centre_xy, height: float, half_xy, yaw: float, timeconst: float,
             damping: float, mu: float) -> dict:
    """A compliant layer from the floor to `height` (A1's patch): its own body,
    excluded from the Rover's bodies, with an explicit pair per Rover geom
    carrying the layer's solref (priority-based softness was A1's bug)."""
    c = (centre_xy[0], centre_xy[1], height / 2)
    world = (f'<body name="{name}_body" pos="{_f(c)}" quat="{_f(yaw_quat(yaw))}">'
             f'<geom name="{name}" type="box" size="{_f((half_xy[0], half_xy[1], height / 2))}" '
             f'group="{M.G_TERRAIN}" contype="0" conaffinity="1" material="mat_scene_soft"/></body>')
    contact = "".join(f'<exclude body1="{name}_body" body2="{b}"/>' for b in ROVER_BODIES)
    contact += "".join(f'<pair geom1="{name}" geom2="{g}" condim="3" '
                       f'friction="{mu} {mu} 0.005 0.0001 0.0001" solref="{timeconst!r} {damping!r}" '
                       f'solimp="0.9 0.95 0.001"/>' for g in ROVER_GEOMS)
    return {"asset": _material("mat_scene_soft"), "world": world, "contact": contact}


def slab(name: str, anchor, normal_yaw: float, height: float, depth: float, width: float, *,
         soft: dict | None = None, x0: float = 0.0, friction: float | None = None) -> dict:
    """A slab whose near face (the edge) is the line through `anchor` square to
    `normal_yaw`, running `depth` past it (from `x0` along the normal) and
    `width` along it. `soft`: {"timeconst", "damping", "mu"} for a compliant one
    (its pairs carry `mu`); `friction`: a rigid one's surface."""
    centre, half, _ = slab_rect(anchor, normal_yaw, depth, width, x0)
    if soft:
        return soft_box(name, centre, height, half, normal_yaw, soft["timeconst"], soft["damping"],
                        soft["mu"])
    return merge({"asset": _material("mat_scene_hard")},
                 box(name, "terrain", centre, 0.0, height, half, normal_yaw, material="mat_scene_hard",
                     friction=friction))


def corner(anchor, heading: float, S: dict, side: int = +1) -> dict:
    """3.248's S5: a step ahead (its face through `anchor`, square to
    `heading`) and a wall alongside on the Rover's `side` (+1 left), from
    `wall_length` back of the face to the step's back."""
    C = S["corner"]
    (step, step_half, _), (wall, wall_half, _) = corner_rects(anchor, heading, S, side)
    return merge({"asset": _material("mat_scene_step")},
                 box("corner_step", "obstacle", step, 0.0, C["step_height_m"], step_half, heading,
                     material="mat_scene_step"),
                 box("corner_wall", "obstacle", wall, 0.0, C["wall_height_m"], wall_half, heading))


def board_sagitta(B: dict) -> float:
    R, c = B["arc_radius_m"], B["arc_chord_m"]
    return R - math.sqrt(R * R - (c / 2) ** 2)


def rocker_vertices(B: dict, n: int = 24) -> np.ndarray:
    """The rocker in the board's frame (origin on the deck's underside,
    centre; x along the deck): an arc segment of radius R spanning the chord,
    extruded across the deck's width; its lowest point at z = -sagitta. Convex
    (A1's `board_arc_vertices`)."""
    R, c, wy = B["arc_radius_m"], B["arc_chord_m"], B["deck_width_m"] / 2
    half = math.asin(c / 2 / R)
    s = board_sagitta(B)
    out = []
    for y in (-wy, wy):
        for i in range(n + 1):
            a = -half + 2 * half * i / n
            out.append((R * math.sin(a), y, (R - s) - R * math.cos(a)))
    return np.asarray(out)


def board_volumes(B: dict) -> tuple:
    R, c = B["arc_radius_m"], B["arc_chord_m"]
    th = 2 * math.asin(c / 2 / R)
    rock = 0.5 * R * R * (th - math.sin(th)) * B["deck_width_m"]
    deck = B["deck_length_m"] * B["deck_width_m"] * B["deck_thickness_m"]
    return deck, rock


def board(centre_xy, yaw: float, S: dict, z: float = 0.0) -> dict:
    """The balance board: a free body, the deck on a convex rocker, at rest
    level on its fulcrum, long axis along `yaw`. One density for deck and
    rocker, so the mass is the scene file's and the centre of mass the solid's.
    Its geoms carry priority 1, so its friction is used against the floor and
    the Rover alike (the floor plane's is the tyre's). `z`: the floor's
    height under it (a layer's top, 3.329.C2)."""
    B = S["board"]
    s = board_sagitta(B)
    deck_v, rock_v = board_volumes(B)
    dens = B["mass_kg"] / (deck_v + rock_v)
    t = B["deck_thickness_m"]
    fr = f'{B["friction"]} 0.005 0.0001'
    verts = " ".join(_f(p) for p in rocker_vertices(B))
    asset = f'<mesh name="board_rocker" vertex="{verts}"/>'
    world = (f'<body name="board" pos="{_f((centre_xy[0], centre_xy[1], z + s))}" quat="{_f(yaw_quat(yaw))}">'
             f'<freejoint name="board_root"/>'
             f'<geom name="board/deck" type="box" pos="0 0 {t / 2!r}" '
             f'size="{_f((B["deck_length_m"] / 2, B["deck_width_m"] / 2, t / 2))}" group="{M.G_OBSTACLE}" '
             f'contype="1" conaffinity="1" priority="1" friction="{fr}" density="{dens!r}" '
             f'material="mat_object"/>'
             f'<geom name="board/rocker" type="mesh" mesh="board_rocker" group="{M.G_OBSTACLE}" '
             f'contype="1" conaffinity="1" priority="1" friction="{fr}" density="{dens!r}" '
             f'material="mat_object"/></body>')
    return {"asset": asset, "world": world}


# -- 3.329.C2: the board rocked back, and a rug under the board -----------------

def board_rocked_tilt(S: dict) -> float:
    """The rocked board's rest tilt (rad): the far end's underside and the
    half-cylinder rocker (its axis on the deck's underside) both on the floor,
    sin(tilt) = 2 R / deck length."""
    return math.asin(2 * S["board_rocked"]["rocker_radius_m"] / S["board"]["deck_length_m"])


def board_rocked_rect(centre_xy, yaw: float, S: dict) -> tuple:
    B = S["board"]
    th = board_rocked_tilt(S)
    # the plan half-length, padded by the deck's thickness leaning out at the far end
    return (tuple(centre_xy), (B["deck_length_m"] / 2 * math.cos(th) + B["deck_thickness_m"] * math.sin(th),
                               B["deck_width_m"] / 2), yaw)


def board_rocked_com_over_axis(S: dict) -> float:
    """How far the rocked board's centre of mass sits over the rocker's axis
    (m), one density: the deck's centroid t/2 over it, the half-cylinder's
    4R/(3 pi) under it. Positive: level is unstable and the board rests on
    an end."""
    B, K = S["board"], S["board_rocked"]
    R, w, t = K["rocker_radius_m"], K["rocker_width_m"], B["deck_thickness_m"]
    deck_v, rock_v = B["deck_length_m"] * B["deck_width_m"] * t, 0.5 * math.pi * R * R * w
    return (deck_v * t / 2 - rock_v * 4 * R / (3 * math.pi)) / (deck_v + rock_v)


def board_rocked(centre_xy, yaw: float, S: dict) -> dict:
    """The balance board at rest rocked back (3.290's overhang, 12-02): the
    deck of `board`, on `board_rocked`'s half-cylinder rocker (radius R,
    width w, under the deck's centre), tilted about its cross axis so the far
    end (+x along `yaw`) rests on the floor and the near end is raised 2 R.
    `centre_xy` is the deck's centre in plan (the rocker's axis); one density
    so the mass is the file's. A free body as `board()` is, named the same, so
    C2's measures read it unchanged."""
    B, K = S["board"], S["board_rocked"]
    R, w = K["rocker_radius_m"], K["rocker_width_m"]
    t, L, W = B["deck_thickness_m"], B["deck_length_m"], B["deck_width_m"]
    if 2 * R >= L:
        raise ValueError("board_rocked: the rocker is taller than the deck is long")
    if w > W:
        raise ValueError("board_rocked: the rocker is wider than the deck")
    if board_rocked_com_over_axis(S) <= 0:
        raise ValueError("board_rocked: the centre of mass is not over the rocker's axis, "
                         "so the board would rest level, not rocked back")
    deck_v, rock_v = L * W * t, 0.5 * math.pi * R * R * w
    dens = B["mass_kg"] / (deck_v + rock_v)
    tilt = board_rocked_tilt(S)
    fr = f'{B["friction"]} 0.005 0.0001'
    # a half-cylinder below the deck, axis along y at z = 0: rocker_vertices
    # with chord 2R is exactly that (its sagitta R)
    verts = " ".join(_f(p) for p in rocker_vertices({"arc_radius_m": R, "arc_chord_m": 2 * R,
                                                     "deck_width_m": w}))
    asset = f'<mesh name="board_rocker" vertex="{verts}"/>'
    # yaw about z, then the tilt about the board's own y (far end, +x, down)
    qy, qt = yaw_quat(yaw), (math.cos(tilt / 2), 0.0, math.sin(tilt / 2), 0.0)
    q = (qy[0] * qt[0] - qy[3] * qt[3], -qy[3] * qt[2], qy[0] * qt[2], qy[3] * qt[0])
    world = (f'<body name="board" pos="{_f((centre_xy[0], centre_xy[1], R))}" quat="{_f(q)}">'
             f'<freejoint name="board_root"/>'
             f'<geom name="board/deck" type="box" pos="0 0 {t / 2!r}" '
             f'size="{_f((L / 2, W / 2, t / 2))}" group="{M.G_OBSTACLE}" '
             f'contype="1" conaffinity="1" priority="1" friction="{fr}" density="{dens!r}" '
             f'material="mat_object"/>'
             f'<geom name="board/rocker" type="mesh" mesh="board_rocker" group="{M.G_OBSTACLE}" '
             f'contype="1" conaffinity="1" priority="1" friction="{fr}" density="{dens!r}" '
             f'material="mat_object"/></body>')
    return {"asset": asset, "world": world}


BOARD_GEOMS = ("board/deck", "board/rocker")


def rug_under_board(anchor, heading: float, x0: float, S: dict, soft: dict) -> dict:
    """The rug (`rug`): a compliant slab from `x0` along `heading` past
    `anchor` (its near edge square to the heading), `soft` its calibrated
    {"timeconst", "damping", "mu"} for the Rover's pairs (`soft_box`). The
    board on it meets it through explicit pairs too, the same solref, the
    friction `rug.board_friction` (the board's own pairs, so the board's
    default contact with the slab is excluded)."""
    G = S["rug"]
    frag = slab("rug", anchor, heading, G["height_m"], G["depth_m"], G["width_m"], soft=soft, x0=x0)
    mu = G["board_friction"]
    frag["contact"] += '<exclude body1="rug_body" body2="board"/>' + "".join(
        f'<pair geom1="rug" geom2="{g}" condim="3" friction="{mu} {mu} 0.005 0.0001 0.0001" '
        f'solref="{soft["timeconst"]!r} {soft["damping"]!r}" solimp="0.9 0.95 0.001"/>' for g in BOARD_GEOMS)
    return frag


# -- soft layers: the Rover's rest sink, calibrated -----------------------------

def rest_height(params, scene=None, start_z: float = 0.0, settle_s: float = 1.0) -> float:
    """The chassis origin's height after the body's settle plus `settle_s`,
    on an open floor (no house) with `scene` under it."""
    from sim.mujoco_body.body import MujocoBody
    b = MujocoBody(None, params=params, scene=scene, start_z=start_z)
    b.advance(settle_s)
    return float(b.d.qpos[b.root_qadr + 2])


def calibrate_sink(params, height: float, sink: float, damping: float, *, mu: float | None = None,
                   iters: int = 16) -> dict:
    """The layer's solref time constant at which the Rover, parked on a wide
    patch of it, rests `sink` lower than on a rigid slab of the same height
    (A1's calibration, `evaluations/mujoco-3329/engines/mujoco/SETUP.md`).
    Bisection in log time constant between 2 steps and 0.5 s. `mu`: the
    layer's friction against the tyre (its pairs carry it), else the tyre's."""
    mu = params.tyre["friction"] if mu is None else float(mu)
    z_rigid = rest_height(params, slab("cal", (-2.0, 0.0), 0.0, height, 4.0, 4.0), start_z=height)

    def sink_at(tc):
        soft = {"timeconst": tc, "damping": damping, "mu": mu}
        return z_rigid - rest_height(params, slab("cal", (-2.0, 0.0), 0.0, height, 4.0, 4.0, soft=soft),
                                     start_z=height)
    lo, hi = math.log(2 * params.solver["timestep_s"]), math.log(0.5)
    s_lo, s_hi = sink_at(math.exp(lo)), sink_at(math.exp(hi))
    if s_lo > sink:
        raise ValueError(f"sink {sink} m is below the stiffest layer's {s_lo:.5f} m")
    if s_hi < sink:
        raise ValueError(f"sink {sink} m is beyond the softest layer's {s_hi:.5f} m")
    for _ in range(iters):
        mid = (lo + hi) / 2
        if sink_at(math.exp(mid)) < sink:
            lo = mid
        else:
            hi = mid
    tc = math.exp((lo + hi) / 2)
    return {"timeconst": tc, "damping": damping, "mu": mu, "sink_m": sink_at(tc), "target_sink_m": sink,
            "height_m": height}


# -- placement (3.263's seeded rule) ---------------------------------------------

def _reachable(layout, start, blocked) -> set:
    from collections import deque
    h, w = len(layout), len(layout[0])
    seen, q = {start}, deque([start])
    while q:
        x, y = q.popleft()
        for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if (n not in seen and 0 <= n[0] < w and 0 <= n[1] < h
                    and layout[n[1]][n[0]] in ".D" and n not in blocked):
                seen.add(n)
                q.append(n)
    return seen


def _admitted(world) -> tuple:
    """(every reachable floor cell, sorted; the set 3.263's rule admits).
    Independent of the seed, so computed once per world."""
    cached = getattr(world, "_scenes_3329_admitted", None)
    if cached is not None:
        return cached
    layout = world.layout if isinstance(world.layout, list) else world.layout.splitlines()
    start = (world.robot_x, world.robot_y)
    objects = dict(world.objects)
    floor = _reachable(layout, start, set(objects))
    ok = set()
    for cell in floor:
        if math.dist(cell, start) * CELL_M < KEEP_M:
            continue
        if any(not (0 <= cell[1] + j < len(layout) and 0 <= cell[0] + i < len(layout[0]))
               or layout[cell[1] + j][cell[0] + i] != "." or (cell[0] + i, cell[1] + j) in objects
               for i in (-1, 0, 1) for j in (-1, 0, 1)):
            continue
        if _reachable(layout, start, set(objects) | {cell}) != floor - {cell}:
            continue
        ok.add(cell)
    out = (sorted(floor), ok)
    world._scenes_3329_admitted = out
    return out


def open_cells(world, seed: str) -> list:
    """Every cell 3.263's rule admits, in the seeded order it tries them (the
    reachable floor shuffled by the seed, then filtered: `lay_boards`' order)."""
    floor, ok = _admitted(world)
    cells = list(floor)
    random.Random(f"3329C-cells-{seed}").shuffle(cells)
    return [c for c in cells if c in ok]


def cell_centre(cell) -> tuple:
    """A grid cell's centre in the world frame (model.grid_to_world)."""
    x, y, _ = M.grid_to_world(cell[0] + 0.5, cell[1] + 0.5, 0.0, CELL_M)
    return x, y


class HouseLanes:
    """The house alone, settled once, for `lane_clear` checks on MuJoCo's own
    geometry (A.4's travel-to-contact and gap, `sim.mujoco_body.truth`)."""

    def __init__(self, house: str, params):
        import mujoco
        from sim.mujoco_body.body import MujocoBody
        from sim.mujoco_body.truth import Truth
        self.house = house
        self.body = MujocoBody(house, params=params)
        self.world = self.body.world
        self.truth = Truth(self.body, cap_m=LANE_CAP_M)
        self._mj = mujoco

    def lane(self, x: float, y: float, yaw: float) -> tuple:
        """(T forward in m, gap in m) for the Rover placed at (x, y, yaw), its
        suspension as settled."""
        mj, t = self._mj, self.truth
        sd = t.scratch
        mj.mj_copyData(sd, self.body.m, self.body.d)
        q = t.qx
        sd.qpos[q], sd.qpos[q + 1] = x, y
        sd.qpos[q + 3:q + 7] = yaw_quat(yaw)
        mj.mj_kinematics(self.body.m, sd)
        G = t.gap(sd, cap=0.5)
        T = t._walk(x, y, math.cos(yaw), math.sin(yaw))
        return T, G

    def lane_clear(self, x, y, yaw, forward_m: float, gap_m: float = 0.0) -> bool:
        if forward_m > LANE_CAP_M:
            # T is capped: a longer lane would read as blocked everywhere.
            raise ValueError(f"a lane of {forward_m:.2f} m is beyond the check's {LANE_CAP_M} m")
        T, G = self.lane(x, y, yaw)
        return T >= forward_m and G > gap_m


class NoPlacement(ValueError):
    """No cell and heading in this house passes the rule, the footprint and
    the lane (a lane beyond the check's cap is a plain ValueError instead)."""


def place(lanes: HouseLanes, seed: str, start_of, forward_m: float, gap_m: float = 0.0,
          jitter: tuple = (0.0, 0.0), footprint_of=None) -> dict:
    """The first (cell, heading) in seeded order whose Rover start
    `start_of(anchor, heading)` -> (x, y, yaw) has `forward_m` of clear lane
    and a gap over `gap_m`, and whose scene `footprint_of(anchor, heading)`
    (rectangles) stands clear of the house (`footprint_clear`). `jitter`
    (lateral m, heading rad) is drawn once per placement from the same seed:
    a person's aim at D."""
    rng = random.Random(f"3329C-place-{seed}")
    dl = rng.uniform(-jitter[0], jitter[0])
    dh = rng.uniform(-jitter[1], jitter[1])
    for cell in open_cells(lanes.world, seed):
        heads = [0.0, math.pi / 2, math.pi, -math.pi / 2]
        rng.shuffle(heads)
        for h in heads:
            anchor = cell_centre(cell)
            if footprint_of is not None and not footprint_clear(lanes.world, footprint_of(anchor, h)):
                continue
            x, y, yaw = start_of(anchor, h)
            v = unit(yaw + math.pi / 2)
            x, y, yaw = x + v[0] * dl, y + v[1] * dl, yaw + dh
            if lanes.lane_clear(x, y, yaw, forward_m, gap_m):
                return {"cell": list(cell), "anchor": list(anchor), "heading": h,
                        "start": [x, y, yaw], "jitter": [dl, dh]}
    raise NoPlacement(f"no placement in {lanes.house} for {seed}")
