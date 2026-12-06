# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (harness 3.338.A): the scenes H0-H11 and G, engine-neutral.

    scene = scenes.build(name, P, point, case, seed=0)

returns a `Scene`: plain shapes, materials, body kinds and (for kinematic
bodies) a motion that `kinematic_pose(body, t)` evaluates. Every adapter
builds exactly this, so the four engines see the same world. Numbers come
from params.json (F4); a 'P:<axis>' value is resolved from the point.

Conventions (ADAPTER.md): z up; the base floor is the plane z = 0 with
`scene.floor`'s material; a box's `size` is its full extents; a cylinder's
or capsule's axis is its local z; quaternions are (w, x, y, z); a body's
shapes are placed in its frame, the body in the world.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

import numpy as np

import common as C

SCENES = ("H0", "H1", "H2", "H3", "H4", "H5", "H6", "H7", "H8", "H9", "H10", "H11", "G")
KINDS = ("static", "free", "kinematic", "soft", "cloth", "cable")
SHAPES = ("box", "cylinder", "capsule", "sphere", "convex")
EDGE_SCENES = ("H1", "H3", "H8")       # H12's 1 mm cap: 'the Rover's edge scenes'
IDENT = (1.0, 0.0, 0.0, 0.0)


@dataclass(frozen=True)
class Material:
    name: str
    friction: float            # the pair's coefficient against the Rover's tyres
    gloss: float = 0.0
    dark: bool = False
    texture: str = "plain"
    rgba: tuple = (0.7, 0.7, 0.7, 1.0)
    emissive: float = 0.0


@dataclass(frozen=True)
class Shape:
    kind: str                  # SHAPES
    size: tuple = ()           # box: (lx, ly, lz) full; cylinder/capsule: (radius, length); sphere: (radius,)
    pos: tuple = (0.0, 0.0, 0.0)
    quat: tuple = IDENT
    vertices: tuple = ()       # convex: ((x, y, z), ...) in the shape's frame


@dataclass(frozen=True)
class Body:
    name: str
    kind: str                  # KINDS
    material: Material
    shapes: tuple = ()
    pos: tuple = (0.0, 0.0, 0.0)
    quat: tuple = IDENT
    mass: float = 0.0          # free, cloth, cable: kg (a free body's centre of mass is its solid's)
    feature_m: float = 0.0     # H12: the smallest feature height a contact with it is judged against
    motion: dict = field(default_factory=dict)   # kinematic: see kinematic_pose
    soft: dict = field(default_factory=dict)     # soft: {"sink_mm", "thickness", "damping_ratio"}
    deform: dict = field(default_factory=dict)   # cloth: {"form": "sheet"|"ball", ...}; cable: {"path", ...}


@dataclass(frozen=True)
class Patch:
    """A flush region of the floor (top at z = 0) with its own material."""
    x0: float
    x1: float
    y0: float
    y1: float
    material: Material


@dataclass(frozen=True)
class Light:
    pos: tuple
    intensity: float = 1.0


@dataclass(frozen=True)
class Scene:
    name: str
    case: dict
    floor: Material
    bodies: tuple
    start: tuple                # the Rover's nominal start (x, y, yaw); seeds jitter it
    start_z: float = 0.0        # the surface height under the start
    patches: tuple = ()
    lights: tuple = ()
    target: tuple = (0.6, 0.0, 0.03)   # where a video's camera looks
    edge_scene: bool = False
    pairs: dict = field(default_factory=dict)    # 'a|b' -> friction, object-on-object
    walls_height: float = 0.0

    def body(self, name: str) -> Body:
        for b in self.bodies:
            if b.name == name:
                return b
        raise KeyError(name)


# -- materials ------------------------------------------------------------------

def material(P: dict, point: dict, name: str) -> Material:
    m = P["materials"][name]
    return Material(name=name, friction=float(C.resolve(m["friction"], point)),
                    gloss=m["gloss"], dark=m["dark"], texture=m["texture"],
                    rgba=tuple(m["rgba"]), emissive=m.get("emissive", 0.0))


def _pairs(P: dict, point: dict) -> dict:
    return {k: float(C.resolve(v, point)) for k, v in P["pairs"].items() if not k.startswith("_")}


def pair_friction(scene: Scene, a: Material, b: Material) -> float:
    """Object-on-object friction: params 'pairs', else the lower of the two.
    The Rover's tyres against a material: that material's friction."""
    key = "|".join(sorted((a.name, b.name)))
    return scene.pairs.get(key, min(a.friction, b.friction))


# -- shape helpers -----------------------------------------------------------------

def _yaw_q(a: float) -> tuple:
    return (math.cos(a / 2), 0.0, 0.0, math.sin(a / 2))


def _axis_x_q() -> tuple:
    """A cylinder's local z laid along world x."""
    return C.rpy_to_quat(0.0, math.pi / 2, 0.0)


def _axis_y_q() -> tuple:
    return C.rpy_to_quat(math.pi / 2, 0.0, 0.0)


def _box(name, mat, size, pos, quat=IDENT, kind="static", mass=0.0, feature=None):
    return Body(name=name, kind=kind, material=mat, shapes=(Shape("box", tuple(size)),),
                pos=tuple(pos), quat=quat, mass=mass,
                feature_m=size[2] if feature is None else feature)


def _rot2(x, y, a):
    c, s = math.cos(a), math.sin(a)
    return (c * x - s * y, s * x + c * y)


def _at_edge(edge_x: float, angle_deg: float, lx: float, off: float = 0.0) -> tuple:
    """A box's centre (x, y) and yaw: it spans off..off + lx along its own x
    from the point where the run's path (the x axis) meets edge_x, the whole
    turned angle_deg about that point (0: square to the path)."""
    a = math.radians(angle_deg)
    cx, cy = _rot2(off + lx / 2.0, 0.0, a)
    return (edge_x + cx, cy, a)


def board_vertices(P: dict, n: int = 24) -> tuple:
    """The rocker's convex base in the board's frame (origin on the deck's
    underside, centre): an arc segment of radius R spanning the chord along
    x, across the deck's width. Its lowest point is at z = -sagitta. (A1's
    board_arc_vertices.)"""
    b = P["scenes"]["H3"]["board"]
    R, c, wy = b["arc_radius"], b["arc_chord"], b["deck_width"] / 2.0
    half = math.asin((c / 2.0) / R)
    s = board_sagitta(P)
    out = []
    for y in (-wy, wy):
        for i in range(n + 1):
            a = -half + 2 * half * i / n
            out.append((R * math.sin(a), y, (R - s) - R * math.cos(a)))
    return tuple(out)


def board_sagitta(P: dict) -> float:
    b = P["scenes"]["H3"]["board"]
    R, c = b["arc_radius"], b["arc_chord"]
    return R - math.sqrt(R * R - (c / 2.0) ** 2)


def _board_origin(P: dict, tilt: float) -> tuple:
    """The board frame's world (x, z) rocked by `tilt` (rad, positive raises
    the near end, -x) on a flat floor: the arc rolls without slipping, its
    centre R above the contact point."""
    b = P["scenes"]["H3"]["board"]
    R, s = b["arc_radius"], board_sagitta(P)
    x_level = b["near_edge_x"] + b["deck_length"] / 2
    return (x_level + R * tilt - (R - s) * math.sin(tilt), R - (R - s) * math.cos(tilt))


def board_overhang_tilt(P: dict) -> float:
    """The tilt (rad) at which the rocked board's far deck end (the deck's
    underside at +x) touches the floor: where the overhang case rests."""
    b = P["scenes"]["H3"]["board"]
    half = b["deck_length"] / 2

    def far_z(t):
        _, z = _board_origin(P, t)
        return z - half * math.sin(t)
    lo, hi = 0.0, math.asin((b["arc_chord"] / 2) / b["arc_radius"])
    if far_z(hi) > 0:
        return hi            # the rocker runs out first: it rests on its arc's end
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if far_z(mid) > 0 else (lo, mid)
    return lo


def ramp_vertices(P: dict) -> tuple:
    """The board's sloped near edge: a wedge from the floor (at the board's
    level rest) up to the deck's top at ramp_angle_deg, across the deck's
    width, in the board's frame; its high face meets the deck's near end."""
    b = P["scenes"]["H3"]["board"]
    s = board_sagitta(P)
    top = b["deck_thickness"]
    rise = s + top
    run = rise / math.tan(math.radians(b["ramp_angle_deg"]))
    x1 = -b["deck_length"] / 2.0
    wy = b["deck_width"] / 2.0
    out = []
    for y in (-wy, wy):
        out += [(x1, y, -s), (x1 - run, y, -s), (x1, y, top)]
    return tuple(out)


def shoe_vertices(P: dict) -> tuple:
    """A shoe: a box with a sloped toe (toward -x, the Rover)."""
    sh = P["scenes"]["H3"]["shoes"]
    lx, ly, lz = sh["size"]
    t, th = sh["toe_length"], sh["toe_height"]
    hx, hy = lx / 2.0, ly / 2.0
    out = []
    for y in (-hy, hy):
        out += [(hx, y, 0.0), (hx, y, lz), (-hx + t, y, lz), (-hx, y, th), (-hx, y, 0.0)]
    return tuple(out)


# -- kinematic motion -----------------------------------------------------------------

def kinematic_pose(body: Body, t: float) -> tuple:
    """A kinematic body's world (pos, quat, linear velocity, angular velocity)
    at sim time t. motion types:
      linear: {"type": "linear", "v": (vx, vy, vz), "t0": s} -- at rest at
              body.pos until t0, then moves at v;
      hinge:  {"type": "hinge", "axis_point": (x, y), "rate": rad/s,
               "angle0": rad, "angle1": rad, "t0": s} -- a yaw about a
              vertical axis from angle0 toward angle1, starting at t0.
    The adapter sets the body to this pose (and velocity) every step."""
    m = body.motion
    if m["type"] == "linear":
        dt = max(0.0, t - m["t0"])
        v = m["v"] if t >= m["t0"] else (0.0, 0.0, 0.0)
        pos = tuple(p + vi * dt for p, vi in zip(body.pos, m["v"]))
        return pos, body.quat, tuple(v), (0.0, 0.0, 0.0)
    if m["type"] == "hinge":
        a0, a1, rate = m["angle0"], m["angle1"], m["rate"]
        dt = max(0.0, t - m["t0"])
        span = a1 - a0
        moving = t >= m["t0"] and abs(rate * dt) < abs(span)
        a = a0 + math.copysign(min(abs(rate * dt), abs(span)), span)
        w = math.copysign(abs(rate), span) if moving else 0.0
        hx, hy = m["axis_point"]
        ox, oy = _rot2(body.pos[0] - hx, body.pos[1] - hy, a - a0)
        pos = (hx + ox, hy + oy, body.pos[2])
        q0 = body.quat
        qa = _yaw_q(a - a0)
        quat = _qmul(qa, q0)
        vel = (-w * oy, w * ox, 0.0)
        return pos, quat, vel, (0.0, 0.0, w)
    raise ValueError(m["type"])


def _qmul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (aw * bw - ax * bx - ay * by - az * bz, aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw)


# -- the cases each scene runs -----------------------------------------------------------

def cases(name: str, P: dict) -> list[dict]:
    """The engine-neutral variants of a scene (its geometry; speeds, angles
    and seeds are the protocol's). Each is a dict build() takes."""
    S = P["scenes"]
    if name == "H0":
        return [{"layout": "open"}, {"layout": "walls"}]
    if name == "H1":
        out = [{"kind": "step", "height": h, "top": "hardwood", "angle_deg": a}
               for h in S["H1"]["heights"] for a in P["runs"]["angles_deg"]]
        out += [{"kind": "step", "height": S["H1"]["carpet_edge_height"], "top": "carpet",
                 "angle_deg": 0.0}]
        out += [{"kind": "slot", "angle_deg": a} for a in P["runs"]["angles_deg"]]
        return out
    if name == "H2":
        return ([{"kind": "shag", "sink_mm": s} for s in S["H2"]["shag"]["sink_mm"]]
                + [{"kind": "shag_block", "sink_mm": s} for s in S["H2"]["shag"]["sink_mm"]]
                + [{"kind": "cushion"}])
    if name == "H3":
        return [{"kind": "board", "floor": "carpet", "tilt": "level"},
                {"kind": "board", "floor": "hardwood", "tilt": "level"},
                {"kind": "board", "floor": "hardwood", "tilt": "overhang"},
                {"kind": "shoes"}, {"kind": "box"}]
    if name == "H4":
        return ([{"kind": "pen", "angle_deg": a} for a in S["H4"]["pen"]["angles_deg"]]
                + [{"kind": "ball"}])
    if name == "H5":
        return [{"kind": k} for k in ("sock_flat", "sock_balled", "towel")]
    if name == "H6":
        return [{"kind": "charger"}, {"kind": "cord"}]
    if name == "H7":
        return [{"kind": "spill"}, {"kind": "sheet"}]
    if name == "H8":
        return [{"kind": "legs"}, {"kind": "star"}, {"kind": "sofa"}]
    if name == "H9":
        return [{"kind": "drop"}]
    if name == "H10":
        return [{"kind": "pet"}, {"kind": "door"}]
    if name == "H11":
        return [{"kind": "house"}]
    if name == "G":
        return [{"floor": "polished_hardwood", "curtains": False},
                {"floor": "hardwood", "curtains": False},
                {"floor": "polished_hardwood", "curtains": True}]
    raise ValueError(name)


# -- build ----------------------------------------------------------------------------

def build(name: str, P: dict, point: dict, case: dict | None = None, seed: int = 0) -> Scene:
    """The scene `name` with `case` (cases()[0] when None) at this point of P.
    `seed` places H11's clutter; every other scene ignores it."""
    if name not in SCENES:
        raise ValueError(f"unknown scene {name!r}")
    case = dict(case or cases(name, P)[0])
    mat = lambda n: material(P, point, n)   # noqa: E731
    fn = _BUILDERS[name]
    kw = fn(P, point, case, mat, seed)
    floor = kw.pop("floor", None) or mat("hardwood")
    sc = Scene(name=name, case=case, floor=floor, pairs=_pairs(P, point),
               edge_scene=name in EDGE_SCENES, **kw)
    names = [b.name for b in sc.bodies]
    if len(set(names)) != len(names) or "floor" in names:
        raise AssertionError(f"{name}: body names must be unique and not 'floor'")
    return sc


def _start(P, x=None):
    return (P["scenes"]["start_x"] if x is None else x, 0.0, 0.0)


def _h0(P, point, case, mat, seed):
    if case["layout"] == "open":
        return {"bodies": (), "start": _start(P)}
    W = C.walls(P)
    wall = mat("wall")
    h = W["height"]
    bodies = tuple(_box(f"wall{i}", wall, (x1 - x0, y1 - y0, h), ((x0 + x1) / 2, (y0 + y1) / 2, h / 2))
                   for i, (x0, y0, x1, y1) in enumerate(W["boxes"]))
    x, y, yaw = C.scan_poses(P, 1, seed=332)[0]
    return {"bodies": bodies, "start": (x, y, yaw), "walls_height": h,
            "target": (x, y, 0.05)}


def _h1(P, point, case, mat, seed):
    H = P["scenes"]["H1"]
    a = case["angle_deg"]
    if case["kind"] == "step":
        top = mat(case["top"])
        lx, ly, h = H["platform_length"], H["platform_width"], case["height"]
        cx, cy, yaw = _at_edge(H["edge_x"], a, lx)
        step = _box("step", top, (lx, ly, h), (cx, cy, h / 2), _yaw_q(yaw))
        return {"bodies": (step,), "start": _start(P), "target": (H["edge_x"], 0.0, 0.02)}
    sl = H["slot"]
    d, w, lx, ly = sl["depth"], sl["width"], sl["length"], sl["width_across"]
    floor = mat("hardwood")
    # the slot cut into a raised floor: two slabs `depth` thick, a gap `width` wide
    near_c = _at_edge(sl["x"], a, lx, off=-lx)
    far_c = _at_edge(sl["x"], a, lx, off=w)
    near = _box("slab_near", floor, (lx, ly, d), (near_c[0], near_c[1], d / 2), _yaw_q(near_c[2]),
                feature=w)
    far = _box("slab_far", floor, (lx, ly, d), (far_c[0], far_c[1], d / 2), _yaw_q(far_c[2]),
               feature=w)
    return {"bodies": (near, far), "start": _start(P, sl["x"] - 0.6), "start_z": d,
            "target": (sl["x"], 0.0, d)}


def _h2(P, point, case, mat, seed):
    H = P["scenes"]["H2"]
    if case["kind"] in ("shag", "shag_block"):
        s = H["shag"]
        shag = Body(name="shag", kind="soft", material=mat("shag"),
                    shapes=(Shape("box", (s["length"], s["width"], s["thickness"])),),
                    pos=(s["x0"] + s["length"] / 2, 0.0, s["thickness"] / 2),
                    feature_m=s["thickness"],
                    soft={"sink_mm": case["sink_mm"], "thickness": s["thickness"],
                          "damping_ratio": s["damping_ratio"]})
        bodies = [shag]
        if case["kind"] == "shag_block":
            hb = H["held_block"]
            lx, ly, lz = hb["size"]
            bodies.append(_box("held_block", mat("wall"), hb["size"],
                               (hb["x"] + lx / 2, 0.0, s["thickness"] + lz / 2)))
        # starts ON the shag (A1 amendment 5: from the floor its edge is a step)
        return {"bodies": tuple(bodies), "start": _start(P, s["x0"] + 0.5),
                "start_z": s["thickness"], "target": (0.5, 0.0, s["thickness"])}
    c = H["cushion"]
    lx, ly, lz = c["size"]
    cushion = Body(name="cushion", kind="soft", material=mat("fabric"),
                   shapes=(Shape("box", (lx, ly, lz)),), pos=(c["x"] + lx / 2, 0.0, lz / 2),
                   feature_m=lz,
                   soft={"sink_mm": c["rest_sink_mm"], "thickness": lz,
                         "damping_ratio": c["damping_ratio"]})
    return {"bodies": (cushion,), "start": _start(P), "target": (c["x"], 0.0, 0.05)}


def _h3(P, point, case, mat, seed):
    H = P["scenes"]["H3"]
    if case["kind"] == "board":
        b = H["board"]
        s = board_sagitta(P)
        wood = mat("board_wood")
        shapes = (Shape("box", (b["deck_length"], b["deck_width"], b["deck_thickness"]),
                        pos=(0.0, 0.0, b["deck_thickness"] / 2)),
                  Shape("convex", vertices=board_vertices(P)),
                  Shape("convex", vertices=ramp_vertices(P)))
        tilt = 0.0 if case["tilt"] == "level" else board_overhang_tilt(P)
        # level: the rocker's bottom on the floor. overhang: rocked back onto
        # its far deck end, so the near edge (and its ramp) is raised (the
        # 12-02 photo; the board's geometry is a [PLACEHOLDER] until 3.331's D6)
        cx, z = _board_origin(P, tilt)
        board = Body(name="board", kind="free", material=wood, shapes=shapes,
                     pos=(cx, 0.0, z), quat=C.rpy_to_quat(0.0, tilt, 0.0),
                     mass=float(point["board_mass"]), feature_m=b["deck_thickness"])
        return {"bodies": (board,), "floor": mat(case["floor"]), "start": _start(P),
                "target": (b["near_edge_x"] + 0.1, 0.0, 0.05)}
    if case["kind"] == "shoes":
        sh = H["shoes"]
        lx, ly, lz = sh["size"]
        bodies = tuple(Body(name=f"shoe_{side}", kind="free", material=mat("shoe"),
                            shapes=(Shape("convex", vertices=shoe_vertices(P)),),
                            pos=(sh["x"] + lx / 2, sgn * (ly + sh["gap"]) / 2, 0.0),
                            mass=sh["mass"], feature_m=sh["toe_height"])
                       for side, sgn in (("l", 1), ("r", -1)))
        return {"bodies": bodies, "start": _start(P), "target": (sh["x"], 0.0, 0.05)}
    bx = H["box"]
    lx, ly, lz = bx["size"]
    box = _box("box", mat("cardboard"), bx["size"], (bx["x"] + lx / 2, 0.0, lz / 2),
               kind="free", mass=bx["mass"])
    return {"bodies": (box,), "start": _start(P), "target": (bx["x"], 0.0, 0.05)}


def _h4(P, point, case, mat, seed):
    H = P["scenes"]["H4"]
    if case["kind"] == "pen":
        p = H["pen"]
        r = p["diameter"] / 2
        # angle 0: the pen square across the path (its axis along y)
        q = _qmul(_yaw_q(math.radians(case["angle_deg"])), _axis_y_q())
        pen = Body(name="pen", kind="free", material=mat("plastic"),
                   shapes=(Shape("cylinder", (r, p["length"])),), pos=(p["x"], 0.0, r), quat=q,
                   mass=p["mass"], feature_m=p["diameter"])
        return {"bodies": (pen,), "start": _start(P), "target": (p["x"], 0.0, 0.02)}
    b = H["ball"]
    r = b["diameter"] / 2
    ball = Body(name="ball", kind="free", material=mat("plastic"), shapes=(Shape("sphere", (r,)),),
                pos=(b["x"], 0.0, r), mass=b["mass"], feature_m=b["diameter"])
    return {"bodies": (ball,), "start": _start(P), "target": (b["x"], 0.0, 0.03)}


def _h5(P, point, case, mat, seed):
    H = P["scenes"]["H5"]
    k = case["kind"]
    c = H[k]
    model = dict(H["model"])
    if k == "sock_balled":
        r = c["diameter"] / 2
        body = Body(name=k, kind="cloth", material=mat("cloth"), shapes=(Shape("sphere", (r,)),),
                    pos=(H["x"], 0.0, r), mass=c["mass"], feature_m=c["diameter"],
                    deform=dict(model, form="ball"))
    else:
        lx, ly = c["size"]
        t = c["thickness"]
        body = Body(name=k, kind="cloth", material=mat("cloth"),
                    shapes=(Shape("box", (lx, ly, t)),), pos=(H["x"] + lx / 2, 0.0, t / 2),
                    mass=c["mass"], feature_m=t, deform=dict(model, form="sheet"))
    return {"bodies": (body,), "floor": mat(H["floor"]), "start": _start(P),
            "target": (H["x"], 0.0, 0.02)}


def _h6(P, point, case, mat, seed):
    H = P["scenes"]["H6"]
    c = H[case["kind"]]
    r = c["diameter"] / 2
    seg = H["model"]["path_step"]
    if case["kind"] == "charger":
        R = c["loop_diameter"] / 2
        # a loop of the cable's length: a circle of the loop's size, the
        # rest trailing off to +y (the path crosses the loop)
        n_loop = max(8, int(round(2 * math.pi * R / seg)))
        pts = [(H["x"] + R + R * math.cos(math.pi + 2 * math.pi * i / n_loop),
                R * math.sin(math.pi + 2 * math.pi * i / n_loop), r) for i in range(n_loop + 1)]
        rest = c["length"] - 2 * math.pi * R
        n_tail = max(1, int(round(rest / seg)))
        x0, y0, _ = pts[-1]
        pts += [(x0, y0 + rest * (i + 1) / n_tail, r) for i in range(n_tail)]
    else:
        n = max(2, int(round(c["length"] / seg)))
        pts = [(H["x"], -c["length"] / 2 + c["length"] * i / n, r) for i in range(n + 1)]
    cable = Body(name=case["kind"], kind="cable", material=mat("cable"),
                 mass=c["mass_per_m"] * c["length"], feature_m=c["diameter"],
                 deform=dict(H["model"], path=tuple(pts), diameter=c["diameter"]))
    return {"bodies": (cable,), "start": _start(P), "target": (H["x"], 0.0, 0.02)}


def _h7(P, point, case, mat, seed):
    H = P["scenes"]["H7"]
    if case["kind"] == "spill":
        s = H["spill"]
        # 3.351 J3's seam check (common.check_seams): the patch built with
        # the floor's own material, or no patch at all; R1's cases set neither
        m = mat("hardwood") if case.get("patch_as_floor") else mat("spill")
        patch = Patch(s["x0"], s["x0"] + s["length"], s["y0"], s["y1"], m)
        return {"bodies": (), "patches": () if case.get("no_patch") else (patch,),
                "start": _start(P), "target": (s["x0"], 0.0, 0.02)}
    sh = H["sheet"]
    lx, ly, lz = sh["size"]
    sheet = _box("sheet", mat("paper"), sh["size"], (sh["x"] + lx / 2, 0.0, lz / 2),
                 kind="free", mass=sh["mass"])
    return {"bodies": (sheet,), "start": _start(P), "target": (sh["x"], 0.0, 0.02)}


def _h8(P, point, case, mat, seed):
    H = P["scenes"]["H8"]
    k = case["kind"]
    metal = mat("metal")
    if k == "legs":
        g = H["legs"]
        r, sq, h = g["diameter"] / 2, g["square"], g["height"]
        # the gap between the two near legs is centred on the path's line at
        # gap_x; the Rover heads approach_off_deg off that line's direction
        # (3.332: 'at 20 degrees off the centre of their gap')
        legs = []
        for i, (dx, dy) in enumerate(((0, sq / 2), (0, -sq / 2), (sq, sq / 2), (sq, -sq / 2))):
            legs.append(Body(name=f"leg{i}", kind="static", material=metal,
                             shapes=(Shape("cylinder", (r, h)),),
                             pos=(g["gap_x"] + dx, dy, h / 2), feature_m=h))
        legs.append(_box("seat", mat("fabric"), (sq + 2 * r, sq + 2 * r, g["seat_thickness"]),
                         (g["gap_x"] + sq / 2, 0.0, h + g["seat_thickness"] / 2)))
        yaw = math.radians(g["approach_off_deg"])
        # start so the heading line passes through the gap's centre
        d = g["gap_x"] - P["scenes"]["start_x"]
        start = (g["gap_x"] - d * math.cos(yaw), -d * math.sin(yaw), yaw)
        return {"bodies": tuple(legs), "start": start, "target": (g["gap_x"], 0.0, 0.05)}
    if k == "star":
        s = H["star"]
        hub = s["hub_diameter"] / 2
        cx = s["x"] + s["radius"]
        bodies = [Body(name="hub", kind="static", material=metal,
                       shapes=(Shape("cylinder", (hub, s["spoke_height"])),),
                       pos=(cx, 0.0, s["spoke_height"] / 2), feature_m=s["spoke_height"])]
        for i in range(s["spokes"]):
            a = math.pi + 2 * math.pi * i / s["spokes"]     # spoke 0 points at the Rover
            ox, oy = _rot2(s["radius"] / 2, 0.0, a)
            bodies.append(_box(f"spoke{i}", metal, (s["radius"], s["spoke_width"], s["spoke_height"]),
                               (cx + ox, oy, s["spoke_height"] / 2), _yaw_q(a)))
        return {"bodies": tuple(bodies), "start": _start(P), "target": (s["x"], 0.0, 0.05)}
    f = H["sofa"]
    sofa = _box("sofa", mat("fabric"), (f["depth"], f["width"], f["height"]),
                (f["x"] + f["depth"] / 2, 0.0, f["underside_z"] + f["height"] / 2),
                feature=f["underside_z"])
    return {"bodies": (sofa,), "start": _start(P), "target": (f["x"], 0.0, 0.10)}


def _h9(P, point, case, mat, seed):
    H = P["scenes"]["H9"]
    h, L, W = H["height"], H["length"], H["width"]
    # the Rover drives on a landing h up and off its edge at edge_x
    landing = _box("landing", mat("hardwood"), (L, W, h), (H["edge_x"] - L / 2, 0.0, h / 2),
                   feature=h)
    return {"bodies": (landing,), "start": _start(P), "start_z": h,
            "target": (H["edge_x"], 0.0, h)}


def _h10(P, point, case, mat, seed):
    H = P["scenes"]["H10"]
    if case["kind"] == "pet":
        p = H["pet"]
        lx, ly, lz = p["size"]
        pet = Body(name="pet", kind="kinematic", material=mat("fabric"),
                   shapes=(Shape("box", (lx, ly, lz)),), pos=(p["cross_x"] + lx / 2, p["start_y"], lz / 2),
                   feature_m=lz, motion={"type": "linear", "v": (0.0, p["speed"], 0.0), "t0": p["t0"]})
        return {"bodies": (pet,), "start": _start(P), "target": (p["cross_x"], 0.0, 0.1)}
    d = H["door"]
    hx, hy = d["hinge"]
    # open: the door's leaf along -x from the hinge... it swings closed across
    # the Rover's path, ending along +y from the hinge
    a_open, a_shut = math.radians(d["open_deg"]), 0.0
    leaf = Body(name="door", kind="kinematic", material=mat("wall"),
                shapes=(Shape("box", (d["thickness"], d["width"], d["height"])),),
                pos=(hx + _rot2(0.0, d["width"] / 2, a_open)[0],
                     hy + _rot2(0.0, d["width"] / 2, a_open)[1], d["height"] / 2),
                quat=_yaw_q(a_open), feature_m=d["height"],
                motion={"type": "hinge", "axis_point": (hx, hy), "angle0": a_open,
                        "angle1": a_shut, "rate": math.radians(d["close_rate_deg_s"]),
                        "t0": d["t0"]})
    return {"bodies": (leaf,), "start": _start(P), "target": (hx, 0.0, 0.2)}


def _h11(P, point, case, mat, seed):
    """scaled_house's walls with 30 small free objects (H3's shoes and box,
    H4's pen and ball), two cables (H6's charger loop) and a towel (H5),
    placed by the seed: the start `start_clear` from the walls; each item
    clear of the walls by half its extent plus 5 cm, of the start by
    `start_clear` plus half its extent, and of every other item by
    `spacing` or both half extents plus 5 cm, whichever is more."""
    H = P["scenes"]["H11"]
    W = C.walls(P)
    base = _h0(P, point, {"layout": "walls"}, mat, seed)
    r = random.Random(H["seed"] * 1000 + seed)
    cand = iter(C.scan_poses(P, 4000, seed=H["seed"] + seed))

    def take(clear: float, half: float, sgap: float):
        """The next candidate clear of the walls by `clear`, of the start by
        `sgap` (the start's 0.6 m holds the Rover's 0.17 m half diagonal at
        any yaw), and of every placed item by `spacing` or both half
        extents plus 5 cm."""
        for x, y, yaw in cand:
            if (_wall_clearance(x, y, W["boxes"]) >= clear
                    and all(math.hypot(x - px, y - py) >= max(H["spacing"], half + ph + 0.05)
                            for px, py, ph in placed)
                    and (not placed_start or
                         math.hypot(x - placed_start[0][0], y - placed_start[0][1]) >= sgap)):
                return x, y, yaw
        raise RuntimeError("H11: no free place left; lower the clutter or the spacing")
    placed: list = []
    placed_start: list = []
    start = take(H["start_clear"], 0.0, 0.0)
    placed_start.append(start)
    bodies = list(base["bodies"])
    make = {"shoes": lambda: _h3(P, point, {"kind": "shoes"}, mat, 0)["bodies"][0],
            "box": lambda: _h3(P, point, {"kind": "box"}, mat, 0)["bodies"][0],
            "pen": lambda: _h4(P, point, {"kind": "pen", "angle_deg": 0.0}, mat, 0)["bodies"][0],
            "ball": lambda: _h4(P, point, {"kind": "ball"}, mat, 0)["bodies"][0],
            "cable": lambda: _h6(P, point, {"kind": "charger"}, mat, 0)["bodies"][0],
            "towel": lambda: _h5(P, point, {"kind": "towel"}, mat, 0)["bodies"][0]}
    kinds = ("shoes", "box", "pen", "ball")
    items = ([kinds[r.randrange(len(kinds))] for _ in range(H["objects"])]
             + ["cable"] * H["cables"] + ["towel"] * H["towels"])
    for i, k in enumerate(items):
        one = make[k]()
        half = _extent(one) / 2
        x, y, yaw = take(half + 0.05, half, H["start_clear"] + half)
        placed.append((x, y, half))
        bodies.append(_place(one, f"{k}{i}", x, y, yaw))
    return {"bodies": tuple(bodies), "start": start, "walls_height": W["height"],
            "target": (start[0], start[1], 0.05)}


def _wall_clearance(x: float, y: float, boxes: list) -> float:
    """Distance from (x, y) to the nearest wall box."""
    best = math.inf
    for x0, y0, x1, y1 in boxes:
        dx = max(x0 - x, 0.0, x - x1)
        dy = max(y0 - y, 0.0, y - y1)
        best = min(best, math.hypot(dx, dy))
    return best


def _extent(body: Body) -> float:
    """A body's largest horizontal span (m), for placing it."""
    if "path" in body.deform:
        p = np.asarray(body.deform["path"])[:, :2]
        return float(np.max(np.linalg.norm(p[:, None] - p[None], axis=-1)))
    span = 0.0
    for sh in body.shapes:
        if sh.kind == "box":
            span = max(span, math.hypot(sh.size[0], sh.size[1]))
        elif sh.kind in ("cylinder", "capsule"):
            span = max(span, sh.size[1] + 2 * sh.size[0])
        elif sh.kind == "sphere":
            span = max(span, 2 * sh.size[0])
        elif sh.kind == "convex":
            v = np.asarray(sh.vertices)[:, :2]
            span = max(span, float(np.max(np.linalg.norm(v[:, None] - v[None], axis=-1))))
    return span


def _place(body: Body, name: str, x: float, y: float, yaw: float) -> Body:
    """A copy of a body re-centred at (x, y), turned by yaw (a cable's path
    moves with it)."""
    q = _qmul(_yaw_q(yaw), body.quat)
    deform = dict(body.deform)
    if "path" in deform:
        p = np.asarray(deform["path"], dtype=float)
        c = p[:, :2].mean(axis=0)
        xy = np.array([_rot2(px - c[0], py - c[1], yaw) for px, py in p[:, :2]]) + (x, y)
        deform["path"] = tuple((float(a), float(b), float(z)) for (a, b), z in zip(xy, p[:, 2]))
        return Body(name=name, kind=body.kind, material=body.material, mass=body.mass,
                    feature_m=body.feature_m, deform=deform)
    return Body(name=name, kind=body.kind, material=body.material, shapes=body.shapes,
                pos=(x, y, body.pos[2]), quat=q, mass=body.mass, feature_m=body.feature_m,
                motion=body.motion, soft=body.soft, deform=deform)


def _g(P, point, case, mat, seed):
    G = P["scenes"]["G"]
    lx, ly, lz = G["room"]
    t = 0.05
    wall, white = mat("wall"), mat("white_paint")
    bodies = [_box("wall_s", wall, (lx, t, lz), (lx / 2, -t / 2, lz / 2)),     # right of the Rover
              _box("wall_n", wall, (lx, t, lz), (lx / 2, ly + t / 2, lz / 2)),
              _box("wall_w", wall, (t, ly, lz), (-t / 2, ly / 2, lz / 2)),
              _box("wall_e", wall, (t, ly, lz), (lx + t / 2, ly / 2, lz / 2))]
    door = G["door"]
    bodies.append(_box("door", mat("bright_door"), (door["width"], 0.01, door["height"]),
                       (door["x"], 0.005, door["height"] / 2)))
    for i, w in enumerate(G["windows"]):
        m = mat("wall") if case["curtains"] else mat("window")
        bodies.append(_box(f"window{i}", m, (w["width"], 0.01, w["height"]),
                           (w["x"], 0.005, w["z0"] + w["height"] / 2)))
    col = G["column"]
    bodies.append(_box("column", white, col["size"], (col["x"], col["y"], col["size"][2] / 2)))
    lights = tuple(Light(tuple(li["pos"]), li["intensity"] * (0.1 if case["curtains"] else 1.0))
                   for li in G["lights"])
    x, y, yaw = G["rover_pose"]
    return {"bodies": tuple(bodies), "floor": mat(case["floor"]), "lights": lights,
            "start": (x, y, yaw), "target": (x + 0.5, y, 0.05)}


_BUILDERS = {"H0": _h0, "H1": _h1, "H2": _h2, "H3": _h3, "H4": _h4, "H5": _h5, "H6": _h6,
             "H7": _h7, "H8": _h8, "H9": _h9, "H10": _h10, "H11": _h11, "G": _g}
