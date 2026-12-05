# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (sensor layer, 3.339.A): the analytic answer key.

E1's threshold is ">= 99 % of scan rays and of depth pixels within 1 cm of
the analytic answer (A1's `scan_reference`, extended to depth)". A1's
`common.scan_reference` cast 2-D rays against axis-aligned wall boxes; this
casts 3-D rays against every shape `scenes.py` builds, exactly, in pure
numpy, so it runs in every engine's environment and in the suite:

    reference.cast_rays(P, scene, chassis, origins, dirs, max_range, include_self=False)
        -> (dist (N,), body (N,), material (N,))      # Sim.cast_rays' returns
    reference.RefSim(P, scene, chassis)               # a "sim" whose cast_rays is the key,
                                                      #   for sensors.Rig.snapshot (E1)
    reference.chassis_mask(P, pan, tilt, hfov_deg, width, height)   # E1b: the CAD meshes
    reference.rear_floor_area(P, pan, tilt, hfov_deg, mask)          # E1b's score

What it casts against (ADAPTER.md's scene, as built):
* the base floor, the plane z = 0, with `scene.floor`'s material, or a
  patch's where the hit lies inside one (H7's spill is flush: no step);
* every scene body's shapes at its pose at t = 0: static and free bodies
  where they start, kinematic ones at `scenes.kinematic_pose(body, 0)`, a
  soft layer's box (its top, unsunk), a cloth's box or sphere and a cable's
  capsules along its starting path (the engine's cloth moves; the key is
  only compared at seeded static poses, before any step);
* with `include_self`, the Rover at `chassis`: `rover.collision`'s shapes
  and the six wheel cylinders, named `rover/<part>`, material "rover".

Exactness: boxes by slabs, spheres, cylinders and capsules by their
quadrics, convex shapes by their face planes (every convex shape scenes.py
builds is a prism along its local y: the board's rocker and ramp, the
shoes; another hull needs scipy). A ray that starts inside a solid does not
hit that solid (the front face only, as a camera inside a housing sees out
of it). `inf` past `max_range` or on a miss.

E1b's key is NOT the collision boxes: "the mask of what the chassis hides
matches an analytic cast of the CAD meshes" -- Waveshare's own meshes
(`rover.urdf`, `rover.meshes`, Apache-2.0, evaluations/rover-cad-sim/NOTICE)
posed by the URDF's joints, plus the two middle wheels the CAD fuses into
the chassis (cylinders from `rover.wheel`, as build_rover.py adds them).
The pan-tilt's tilt bracket and the camera's own housing (`pt_link2`,
`pt_camera_link`) move with the lens and are left out; the pan yoke
(`pt_link1`) turns with the pan and is kept.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from functools import lru_cache

import numpy as np

import common as C
import scenes as S

EPS = 1e-9
# The URDF's base_footprint sits this far above the body frame's origin (the
# plane of the six wheel bottoms): its wheel centres are 38.8 mm up on an
# 80 mm wheel (params.json rover._doc). Derived from the URDF below, not typed.
CAMERA_LINKS = ("pt_link2", "pt_camera_link")     # move with the lens: not in the mask
PAN_LINKS = ("pt_link1",)                          # turn with the pan


# -- shapes as arrays ------------------------------------------------------------------

def _rays(origins, dirs):
    o = np.atleast_2d(np.asarray(origins, dtype=float))
    d = np.atleast_2d(np.asarray(dirs, dtype=float))
    if o.shape != d.shape or o.shape[1] != 3:
        raise ValueError(f"origins {o.shape} and dirs {d.shape} must both be (N, 3)")
    n = np.linalg.norm(d, axis=1, keepdims=True)
    if np.any(n == 0):
        raise ValueError("a zero direction")
    return o, d / n


def _to_local(o, d, pos, R):
    """Rays into a frame at pos with rotation R (columns its axes)."""
    return (o - pos) @ R, d @ R


def hit_box(o, d, size):
    """Entry distance into a box of full extents `size` centred at the
    origin (rays in its frame); inf on a miss or from inside."""
    h = np.asarray(size, dtype=float) / 2.0
    with np.errstate(divide="ignore", invalid="ignore"):
        t1 = (-h - o) / d
        t2 = (h - o) / d
    # a ray parallel to a slab: inside it for all t, or never
    par = d == 0
    inside = np.abs(o) <= h
    lo = np.where(par, np.where(inside, -np.inf, np.inf), np.minimum(t1, t2))
    hi = np.where(par, np.where(inside, np.inf, -np.inf), np.maximum(t1, t2))
    tmin, tmax = lo.max(axis=1), hi.min(axis=1)
    ok = (tmax >= tmin) & (tmin > EPS)
    return np.where(ok, tmin, np.inf)


def hit_sphere(o, d, r, centre=(0.0, 0.0, 0.0)):
    oc = o - np.asarray(centre, dtype=float)
    b = np.einsum("ij,ij->i", oc, d)
    c = np.einsum("ij,ij->i", oc, oc) - r * r
    disc = b * b - c
    with np.errstate(invalid="ignore"):
        t = -b - np.sqrt(disc)
    ok = (disc >= 0) & (c > 0) & (t > EPS)
    return np.where(ok, t, np.inf)


def hit_cylinder(o, d, r, length, caps=True):
    """A cylinder along local z, centred, radius r, `length` long."""
    h = length / 2.0
    a = d[:, 0] ** 2 + d[:, 1] ** 2
    b = o[:, 0] * d[:, 0] + o[:, 1] * d[:, 1]
    c = o[:, 0] ** 2 + o[:, 1] ** 2 - r * r
    disc = b * b - a * c
    with np.errstate(invalid="ignore", divide="ignore"):
        t = (-b - np.sqrt(disc)) / a
    z = o[:, 2] + t * d[:, 2]
    side = np.where((a > 0) & (disc >= 0) & (c > 0) & (t > EPS) & (np.abs(z) <= h), t, np.inf)
    if not caps:
        return side
    best = side
    for zc in (-h, h):
        with np.errstate(divide="ignore", invalid="ignore"):
            tc = (zc - o[:, 2]) / d[:, 2]
            x, y = o[:, 0] + tc * d[:, 0], o[:, 1] + tc * d[:, 1]
        # the front cap only: the ray comes from outside that cap's plane
        outside = np.where(zc > 0, o[:, 2] > zc, o[:, 2] < zc)
        cap = np.where(outside & (tc > EPS) & (x * x + y * y <= r * r), tc, np.inf)
        best = np.minimum(best, cap)
    return best


def hit_capsule(o, d, r, length):
    h = length / 2.0
    best = hit_cylinder(o, d, r, length, caps=False)
    for zc in (-h, h):
        ts = hit_sphere(o, d, r, (0.0, 0.0, zc))
        # the sphere's hit counts only on its outer half
        z = o[:, 2] + np.where(np.isfinite(ts), ts, 0.0) * d[:, 2]
        keep = np.isfinite(ts) & ((z <= -h) if zc < 0 else (z >= h))
        best = np.minimum(best, np.where(keep, ts, np.inf))
    return best


def _hull2d(pts):
    """Andrew's monotone chain: the convex hull of 2-D points, CCW."""
    p = sorted(set(map(tuple, np.round(np.asarray(pts, dtype=float), 12))))
    if len(p) < 3:
        raise ValueError("a convex shape needs a polygon")

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for q in p:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], q) <= 0:
            lower.pop()
        lower.append(q)
    for q in reversed(p):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], q) <= 0:
            upper.pop()
        upper.append(q)
    return np.array(lower[:-1] + upper[:-1])


@lru_cache(maxsize=None)
def convex_planes(vertices: tuple) -> tuple:
    """A convex shape's face planes (normals (F, 3), offsets (F,)), n.x <= c
    inside. scenes.py's hulls are prisms along local y (two copies of one
    x-z polygon at two y values): built exactly from the polygon. Another
    hull is built with scipy, if present."""
    v = np.asarray(vertices, dtype=float)
    ys = np.unique(np.round(v[:, 1], 12))
    if len(ys) == 2:
        a = v[np.isclose(v[:, 1], ys[0])][:, [0, 2]]
        b = v[np.isclose(v[:, 1], ys[1])][:, [0, 2]]
        if set(map(tuple, np.round(a, 12))) == set(map(tuple, np.round(b, 12))):
            poly = _hull2d(a)               # (x, z), CCW in the x-z plane
            ns, cs = [], []
            for i in range(len(poly)):
                p0, p1 = poly[i], poly[(i + 1) % len(poly)]
                ex, ez = p1 - p0
                # outward normal of a CCW polygon in (x, z): (ez, -ex)
                n2 = np.array([ez, -ex]) / math.hypot(ex, ez)
                n = np.array([n2[0], 0.0, n2[1]])
                ns.append(n)
                cs.append(n[0] * p0[0] + n[2] * p0[1])
            ns += [np.array([0.0, 1.0, 0.0]), np.array([0.0, -1.0, 0.0])]
            cs += [ys[1], -ys[0]]
            return np.array(ns), np.array(cs)
    try:
        from scipy.spatial import ConvexHull
    except ImportError as e:   # pragma: no cover - every scene's hull is a prism
        raise ValueError("a non-prism convex shape needs scipy") from e
    hull = ConvexHull(v)
    return hull.equations[:, :3].copy(), -hull.equations[:, 3].copy()


def hit_convex(o, d, vertices):
    n, c = convex_planes(tuple(map(tuple, np.asarray(vertices, dtype=float))))
    num = c[None, :] - o @ n.T          # (N, F): >= 0 inside the plane
    den = d @ n.T
    with np.errstate(divide="ignore", invalid="ignore"):
        t = num / den
    enter = np.where(den < 0, t, np.where((den == 0) & (num < 0), np.inf, -np.inf))
    leave = np.where(den > 0, t, np.where((den == 0) & (num < 0), -np.inf, np.inf))
    tmin, tmax = enter.max(axis=1), leave.min(axis=1)
    ok = (tmax >= tmin) & (tmin > EPS)
    return np.where(ok, tmin, np.inf)


def hit_shape(o, d, sh: S.Shape, body_pos, body_quat):
    """Entry distance into one scenes.Shape of a body at (pos, quat)."""
    Rb = C.quat_to_mat(body_quat)
    Rs = C.quat_to_mat(sh.quat)
    pos = np.asarray(body_pos, dtype=float) + Rb @ np.asarray(sh.pos, dtype=float)
    lo, ld = _to_local(o, d, pos, Rb @ Rs)
    if sh.kind == "box":
        return hit_box(lo, ld, sh.size)
    if sh.kind == "sphere":
        return hit_sphere(lo, ld, sh.size[0])
    if sh.kind == "cylinder":
        return hit_cylinder(lo, ld, sh.size[0], sh.size[1])
    if sh.kind == "capsule":
        return hit_capsule(lo, ld, sh.size[0], sh.size[1])
    if sh.kind == "convex":
        return hit_convex(lo, ld, sh.vertices)
    raise ValueError(sh.kind)


# -- the scene and the Rover as solids ---------------------------------------------------

def _seg_quat(p0, p1):
    """The rotation taking local z to the segment p0 -> p1."""
    z = np.asarray(p1, dtype=float) - np.asarray(p0, dtype=float)
    z /= np.linalg.norm(z)
    a = np.cross([0.0, 0.0, 1.0], z)
    s, c = np.linalg.norm(a), z[2]
    if s < 1e-12:
        return (1.0, 0.0, 0.0, 0.0) if c > 0 else (0.0, 1.0, 0.0, 0.0)
    a /= s
    ang = math.atan2(s, c)
    return (math.cos(ang / 2), *(a * math.sin(ang / 2)))


def scene_solids(scene: S.Scene, t: float = 0.0) -> list:
    """Every scene body as (name, material, shape, pos, quat) at time t
    (kinematic bodies moved; the rest where they were built)."""
    out = []
    for b in scene.bodies:
        pos, quat = b.pos, b.quat
        if b.kind == "kinematic":
            pos, quat, _, _ = S.kinematic_pose(b, t)
        if b.kind == "cable":
            path = np.asarray(b.deform["path"], dtype=float)
            r = b.deform["diameter"] / 2.0
            for p0, p1 in zip(path[:-1], path[1:]):
                L = float(np.linalg.norm(p1 - p0))
                if L <= 0:
                    continue
                out.append((b.name, b.material.name, S.Shape("capsule", (r, L)),
                            tuple((p0 + p1) / 2), _seg_quat(p0, p1)))
            continue
        for sh in b.shapes:
            out.append((b.name, b.material.name, sh, pos, quat))
    return out


def rover_solids(P: dict) -> list:
    """The Rover's collision shapes and six wheels in the BODY frame, as
    (part, shape, pos, quat) (ADAPTER.md: rover.collision plus cylinders
    rover.wheel.radius by width about body y)."""
    out = []
    for c in P["rover"]["collision"]:
        if c["type"] == "box":
            lo, hi = np.array(c["min"]), np.array(c["max"])
            out.append((c["name"], S.Shape("box", tuple(hi - lo)), tuple((lo + hi) / 2), S.IDENT))
        elif c["type"] == "cylinder":
            out.append((c["name"], S.Shape("cylinder", (c["radius"], c["length"])),
                        tuple(c["centre"]), S.IDENT))
        else:
            raise ValueError(c["type"])
    w = P["rover"]["wheel"]
    qy = C.rpy_to_quat(math.pi / 2, 0.0, 0.0)          # local z along body y
    for name, pos in C.wheel_positions(P).items():
        out.append((name, S.Shape("cylinder", (w["radius"], w["width"])), pos, qy))
    return out


def _floor_material(scene: S.Scene, x, y):
    mats = np.full(x.shape, scene.floor.name, dtype=object)
    for p in scene.patches:
        inside = (x >= p.x0) & (x <= p.x1) & (y >= p.y0) & (y <= p.y1)
        mats[inside] = p.material.name
    return mats


def cast_rays(P: dict, scene: S.Scene, chassis: dict, origins, dirs, max_range: float,
              include_self: bool = False, t: float = 0.0):
    """The answer key, with Sim.cast_rays' returns (ADAPTER.md): dist (N,)
    float (inf on a miss or past max_range), body (N,) the hit body's name
    ('floor', a scene body, 'rover/<part>'; '' on a miss), material (N,)
    ('rover' for the Rover; '' on a miss). The Rover is transparent unless
    include_self; it stands at `chassis` (a Sim.chassis() dict)."""
    o, d = _rays(origins, dirs)
    n = len(o)
    dist = np.full(n, np.inf)
    body = np.full(n, "", dtype=object)
    mat = np.full(n, "", dtype=object)
    with np.errstate(divide="ignore", invalid="ignore"):
        tf = np.where((d[:, 2] < 0) & (o[:, 2] > 0), -o[:, 2] / d[:, 2], np.inf)
    hit = np.isfinite(tf) & (tf > EPS)
    dist[hit] = tf[hit]
    body[hit] = "floor"
    if hit.any():
        p = o[hit] + tf[hit, None] * d[hit]
        mat[hit] = _floor_material(scene, p[:, 0], p[:, 1])
    for name, mname, sh, pos, quat in scene_solids(scene, t):
        ts = hit_shape(o, d, sh, pos, quat)
        better = ts < dist
        dist[better], body[better], mat[better] = ts[better], name, mname
    if include_self:
        Rb = C.quat_to_mat(chassis["quat"])
        pb = np.array([chassis["x"], chassis["y"], chassis["z"]], dtype=float)
        qb = tuple(chassis["quat"])
        for part, sh, pos, quat in rover_solids(P):
            wpos = pb + Rb @ np.asarray(pos, dtype=float)
            ts = hit_shape(o, d, sh, wpos, S._qmul(qb, quat))
            better = ts < dist
            dist[better], body[better], mat[better] = ts[better], f"rover/{part}", "rover"
    far = dist > max_range
    dist[far], body[far], mat[far] = np.inf, "", ""
    return dist, body, mat


class RefSim:
    """A stand-in Sim whose cast_rays is the answer key, for
    `sensors.Rig.snapshot` (ADAPTER.md: "E1 compares rig.snapshot(sim) with
    rig.snapshot(<sim whose cast_rays is this>) at seeded static poses,
    before any step")."""
    ENGINE = "reference"
    CAN_DEPTH = False
    CAN_RENDER = False

    def __init__(self, P: dict, scene: S.Scene, chassis: dict, t: float = 0.0):
        self.P, self.scene, self._chassis, self.time = P, scene, dict(chassis), t
        self.dt = 0.001

    def chassis(self) -> dict:
        return dict(self._chassis)

    def cast_rays(self, origins, dirs, max_range, include_self=False):
        return cast_rays(self.P, self.scene, self._chassis, origins, dirs, max_range,
                         include_self=include_self, t=self.time)


def resting_chassis(scene: S.Scene, pose=None) -> dict:
    """The chassis standing level on the surface at its start (or `pose`
    (x, y, yaw)), at rest: the pose E1 compares sensors at."""
    x, y, yaw = scene.start if pose is None else pose
    q = C.rpy_to_quat(0.0, 0.0, yaw)
    return {"x": float(x), "y": float(y), "z": float(scene.start_z), "roll": 0.0, "pitch": 0.0,
            "yaw": float(yaw), "quat": q, "vx": 0.0, "vy": 0.0, "vz": 0.0,
            "wx": 0.0, "wy": 0.0, "wz": 0.0}


# -- E1b: the CAD meshes ---------------------------------------------------------------

def _obj(path) -> np.ndarray:
    """An OBJ's triangles (T, 3, 3), polygons fanned."""
    vs, tris = [], []
    for line in path.read_text().splitlines():
        if line.startswith("v "):
            vs.append([float(x) for x in line.split()[1:4]])
        elif line.startswith("f "):
            idx = [int(tok.split("/")[0]) for tok in line.split()[1:]]
            idx = [i - 1 if i > 0 else len(vs) + i for i in idx]
            for k in range(1, len(idx) - 1):
                tris.append((idx[0], idx[k], idx[k + 1]))
    v = np.asarray(vs, dtype=float)
    return v[np.asarray(tris, dtype=int)]


def _tf(xyz, rpy):
    T = np.eye(4)
    T[:3, :3] = C.quat_to_mat(C.rpy_to_quat(*rpy))
    T[:3, 3] = xyz
    return T


def _floats(s, n=3):
    return [float(x) for x in (s or " ".join(["0"] * n)).split()]


@lru_cache(maxsize=4)
def cad_links(urdf_rel: str, meshes_rel: str, wheel_key: tuple) -> dict:
    """Each URDF link's visual triangles in its own link frame, and the
    joint tree: {link: (parent, T_parent_link (4x4), joint_type, axis,
    triangles in the link frame | None)}."""
    urdf = C.repo_path(urdf_rel)
    mesh_dir = C.repo_path(meshes_rel)
    root = ET.parse(urdf).getroot()
    links = {}
    for ln in root.findall("link"):
        tris = None
        vis = ln.find("visual")
        if vis is not None and vis.find("geometry/mesh") is not None:
            org = vis.find("origin")
            T = _tf(_floats(org.get("xyz") if org is not None else None),
                    _floats(org.get("rpy") if org is not None else None))
            fn = vis.find("geometry/mesh").get("filename").split("/")[-1]
            tri = _obj(mesh_dir / fn)
            tris = tri @ T[:3, :3].T + T[:3, 3]
        links[ln.get("name")] = [None, np.eye(4), "fixed", None, tris]
    for j in root.findall("joint"):
        org = j.find("origin")
        child = j.find("child").get("link")
        ax = j.find("axis")
        links[child][0] = j.find("parent").get("link")
        links[child][1] = _tf(_floats(org.get("xyz") if org is not None else None),
                              _floats(org.get("rpy") if org is not None else None))
        links[child][2] = j.get("type")
        links[child][3] = np.array(_floats(ax.get("xyz"))) if ax is not None else None
    return {k: tuple(v) for k, v in links.items()}


def _axis_rot(axis, a):
    axis = np.asarray(axis, dtype=float) / np.linalg.norm(axis)
    x, y, z = axis
    c, s = math.cos(a), math.sin(a)
    C1 = 1 - c
    return np.array([[c + x * x * C1, x * y * C1 - z * s, x * z * C1 + y * s],
                     [y * x * C1 + z * s, c + y * y * C1, y * z * C1 - x * s],
                     [z * x * C1 - y * s, z * y * C1 + x * s, c + z * z * C1]])


def cad_triangles(P: dict, pan: float = 0.0) -> np.ndarray:
    """The CAD Rover's triangles in the BODY frame (T, 3, 3) at this pan
    (rad, left-positive), the camera's own links left out, the two middle
    wheels added as 32-sided cylinders. The body frame is the URDF's
    base_footprint lowered to the wheel bottoms' plane."""
    R = P["rover"]
    w = R["wheel"]
    links = cad_links(R["urdf"], R["meshes"], (w["radius"], w["width"]))

    memo: dict = {}

    def world(name):
        if name in memo:
            return memo[name]
        parent, T, jtype, axis, _ = links[name]
        if parent is None:
            M = np.eye(4)
        else:
            M = world(parent) @ T
            if name in PAN_LINKS and axis is not None:
                # the joint's positive angle is about `axis`; pan is
                # left-positive about body z
                J = np.eye(4)
                J[:3, :3] = _axis_rot(axis, pan * float(np.sign(axis[2]) or 1.0))
                M = M @ J
        memo[name] = M
        return M
    # body frame = base_footprint lowered: find the footprint's height above
    # the wheel bottoms from an outer wheel's joint (its centre is at radius)
    wheel_z = None
    for name, (parent, T, jtype, axis, tris) in links.items():
        if jtype == "continuous" and "wheel" in name:
            wheel_z = (world(name) @ np.array([0, 0, 0, 1.0]))[2]
            break
    lift = w["radius"] - wheel_z            # 1.2 mm on this URDF
    out = []
    for name, (_, _, _, _, tris) in links.items():
        if tris is None or name in CAMERA_LINKS:
            continue
        M = world(name)
        t = tris @ M[:3, :3].T + M[:3, 3]
        t[..., 2] += lift
        out.append(t)
    # the middle wheels (build_rover.py adds them; the CAD fuses them)
    for nm, (x, y, z) in C.wheel_positions(P).items():
        if nm[1] != "1":
            continue
        out.append(_cylinder_tris((x, y, z), w["radius"], w["width"]))
    return np.concatenate(out, axis=0)


def _cylinder_tris(centre, r, width, n=32) -> np.ndarray:
    """A closed cylinder about body y as triangles."""
    cx, cy, cz = centre
    a = np.linspace(0, 2 * math.pi, n + 1)
    ring = np.stack([cx + r * np.cos(a), np.zeros_like(a), cz + r * np.sin(a)], axis=1)
    lo, hi = ring.copy(), ring.copy()
    lo[:, 1], hi[:, 1] = cy - width / 2, cy + width / 2
    tris = []
    for i in range(n):
        tris += [(lo[i], lo[i + 1], hi[i]), (hi[i], lo[i + 1], hi[i + 1])]
        tris += [((cx, cy - width / 2, cz), lo[i + 1], lo[i]),
                 ((cx, cy + width / 2, cz), hi[i], hi[i + 1])]
    return np.asarray(tris, dtype=float)


def hit_triangles(o, d, tris, chunk: int = 256) -> np.ndarray:
    """Nearest hit (Moller-Trumbore, both faces) of each ray on the
    triangles; inf on a miss."""
    best = np.full(len(o), np.inf)
    v0all, e1all, e2all = tris[:, 0], tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    for s in range(0, len(tris), chunk):
        v0, e1, e2 = v0all[s:s + chunk], e1all[s:s + chunk], e2all[s:s + chunk]   # (T, 3)
        p = np.cross(d[:, None, :], e2[None])                                     # (N, T, 3)
        det = np.einsum("ntk,tk->nt", p, e1)
        with np.errstate(divide="ignore", invalid="ignore"):
            inv = 1.0 / det
            tv = o[:, None, :] - v0[None]
            u = np.einsum("ntk,ntk->nt", tv, p) * inv
            q = np.cross(tv, e1[None])
            v = np.einsum("ntk,nk->nt", q, d) * inv
            t = np.einsum("ntk,tk->nt", q, e2) * inv
            ok = (np.abs(det) > 1e-14) & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > EPS)
        best = np.minimum(best, np.where(ok, t, np.inf).min(axis=1))
    return best


def pinhole(R: np.ndarray, hfov_deg: float, width: int, height: int, stride: int = 1):
    """Pixel rays of a pinhole camera whose rotation R has columns (ahead,
    left, up): (dirs (h, w, 3) world, ahead component 1; u (w,), v (h,)).
    Square pixels; the principal point at the image centre; u right, v down
    (robot/oakd_depth.py's convention: xn = (u - cx) / fx, yn = (v - cy) / fy)."""
    fx = (width / 2.0) / math.tan(math.radians(hfov_deg) / 2.0)
    cx, cy = (width - 1) / 2.0, (height - 1) / 2.0
    u = np.arange(0, width, stride, dtype=float)
    v = np.arange(0, height, stride, dtype=float)
    uu, vv = np.meshgrid(u, v)
    xn, yn = (uu - cx) / fx, (vv - cy) / fx
    cam = np.stack([np.ones_like(xn), -xn, -yn], axis=-1)       # ahead, left, up
    return cam @ R.T, u, v, fx


def chassis_pose0() -> dict:
    return {"x": 0.0, "y": 0.0, "z": 0.0, "quat": (1.0, 0.0, 0.0, 0.0)}


def chassis_mask(P: dict, pan: float, tilt: float, hfov_deg: float, width: int, height: int,
                 stride: int = 1) -> np.ndarray:
    """E1b's key: which pixels of the pan-tilt view the CAD Rover hides
    (bool (h, w)), the Rover level at the origin, pan and tilt in rad (the
    view's; common.sensor_pose). Each triangle is tested against the rays
    of the pixels its projection covers (all of them if it crosses the
    lens's plane), so a full 640 x 480 mask costs seconds, not minutes."""
    pos, R = C.sensor_pose(P, chassis_pose0(), "pt_camera", pan, tilt)
    dirs, u, v, fx = pinhole(R, hfov_deg, width, height, stride)
    h, w = dirs.shape[:2]
    d = dirs / np.linalg.norm(dirs, axis=-1, keepdims=True)
    cx, cy = (width - 1) / 2.0, (height - 1) / 2.0
    tris = cad_triangles(P, pan)
    cam = (tris - pos) @ R                                   # (T, 3, 3): ahead, left, up
    mask = np.zeros((h, w), dtype=bool)
    ahead = cam[..., 0] > 1e-6
    keep = ahead.any(axis=1)              # a triangle wholly behind the lens is never hit
    tris, cam = tris[keep], cam[keep]
    # a triangle crossing the lens's plane: its part ahead of the plane
    # a = near (Sutherland-Hodgman), for its pixel box only
    near = 1e-3
    lo_u, hi_u = np.empty(len(tris)), np.empty(len(tris))
    lo_v, hi_v = np.empty(len(tris)), np.empty(len(tris))
    for k, c in enumerate(cam):
        if (c[:, 0] > near).all():
            poly = c
        else:
            pts = []
            for i in range(3):
                p0, p1 = c[i], c[(i + 1) % 3]
                if p0[0] > near:
                    pts.append(p0)
                if (p0[0] > near) != (p1[0] > near):
                    s_ = (near - p0[0]) / (p1[0] - p0[0])
                    pts.append(p0 + s_ * (p1 - p0))
            if not pts:
                lo_u[k] = hi_u[k] = lo_v[k] = hi_v[k] = np.nan
                continue
            poly = np.array(pts)
        pu = cx - fx * poly[:, 1] / poly[:, 0]
        pv = cy - fx * poly[:, 2] / poly[:, 0]
        lo_u[k], hi_u[k], lo_v[k], hi_v[k] = pu.min(), pu.max(), pv.min(), pv.max()
    good = np.isfinite(lo_u)
    tris, lo_u, hi_u, lo_v, hi_v = tris[good], lo_u[good], hi_u[good], lo_v[good], hi_v[good]
    iu0 = np.searchsorted(u, lo_u - 1.0)
    iu1 = np.searchsorted(u, hi_u + 1.0, side="right")
    iv0 = np.searchsorted(v, lo_v - 1.0)
    iv1 = np.searchsorted(v, hi_v + 1.0, side="right")
    for tri, a0, a1, b0, b1 in zip(tris, iu0, iu1, iv0, iv1):
        if a1 <= a0 or b1 <= b0:
            continue
        sub = d[b0:b1, a0:a1].reshape(-1, 3)
        t = hit_triangles(np.broadcast_to(pos, sub.shape).copy(), sub, tri[None])
        mask[b0:b1, a0:a1] |= np.isfinite(t).reshape(b1 - b0, a1 - a0)
    return mask


def iou(a: np.ndarray, b: np.ndarray) -> float:
    a, b = np.asarray(a, dtype=bool), np.asarray(b, dtype=bool)
    union = np.count_nonzero(a | b)
    return 1.0 if union == 0 else np.count_nonzero(a & b) / union


def rear_floor_area(P: dict, pan: float, tilt: float, hfov_deg: float, mask: np.ndarray,
                    max_range: float | None = None) -> float:
    """E1b's score: the floor area (m^2) the pan-tilt view sees behind the
    rear bumper (body x behind the tail's back face), unhidden by `mask`
    (h, w) and within the camera's reach (`rover.pt_camera.max_range` from
    the lens, 3.231/3.239's ~1.8 m), the Rover level at the origin. Each
    pixel's footprint is the floor quad its four corners' rays meet."""
    c = P["rover"]["pt_camera"]
    max_range = c["max_range"] if max_range is None else max_range
    h, w = mask.shape
    pos, R = C.sensor_pose(P, chassis_pose0(), "pt_camera", pan, tilt)
    fx = (w / 2.0) / math.tan(math.radians(hfov_deg) / 2.0)
    cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
    uc = np.arange(w + 1) - 0.5
    vc = np.arange(h + 1) - 0.5
    uu, vv = np.meshgrid(uc, vc)
    cam = np.stack([np.ones_like(uu), -(uu - cx) / fx, -(vv - cy) / fx], axis=-1)
    d = cam @ R.T
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(d[..., 2] < 0, -pos[2] / d[..., 2], np.inf)
    hit = np.isfinite(t)
    p = pos + np.where(hit, t, 0.0)[..., None] * d               # (h+1, w+1, 3)
    ok_c = hit & (np.linalg.norm(p - pos, axis=-1) <= max_range)
    a, b, cc, dd = p[:-1, :-1], p[:-1, 1:], p[1:, 1:], p[1:, :-1]
    area = 0.5 * np.abs((a[..., 0] * b[..., 1] - b[..., 0] * a[..., 1])
                        + (b[..., 0] * cc[..., 1] - cc[..., 0] * b[..., 1])
                        + (cc[..., 0] * dd[..., 1] - dd[..., 0] * cc[..., 1])
                        + (dd[..., 0] * a[..., 1] - a[..., 0] * dd[..., 1]))
    ok = ok_c[:-1, :-1] & ok_c[:-1, 1:] & ok_c[1:, 1:] & ok_c[1:, :-1]
    tail = min(c_["min"][0] for c_ in P["rover"]["collision"] if c_["type"] == "box")
    centre = (a + cc) / 2
    behind = centre[..., 0] < tail
    keep = ok & behind & ~np.asarray(mask, dtype=bool)
    return float(np.where(keep, area, 0.0).sum())
