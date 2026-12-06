# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (3.339.B): Genesis's adapter to R1's harness (harness/ADAPTER.md).

Genesis 1.5.0 (genesis-world, R1I's `setup.sh genesis`), CPU backend,
double precision. `genesis/SETTINGS.md` holds every setting and the
document each comes from (F1); this file only builds what it says.

The world is ONE generated MJCF, loaded by Genesis's MJCF morph as one rigid
entity: the CAD Rover (seven bodies: the chassis with `rover.collision`'s
shapes and Waveshare's meshes as visuals, six wheels on hinges about body y,
the middle pair free) and every body `scenes.build` returns. Numbers come
from params.json through common.py and scenes.py (F4).

* **The motor (F2):** each driven wheel is Genesis's own velocity
  controller (`set_dofs_kv`, `set_dofs_force_range`,
  `control_dofs_velocity`): its force is computed inside the step, and under
  `gs.integrator.implicitfast` its gain enters the mass matrix implicitly
  (genesis/engine/solvers/rigid/abd/forward_dynamics.py,
  `func_mass_mat_add_diag`), as MuJoCo's velocity actuator does. No torque
  is computed in Python. Every dof's armature is 0 (`default_armature=0`):
  Genesis's default adds 0.1 kg m^2 to every joint, A1's "phantom wheel
  inertia".
* **Pair friction:** Genesis takes the larger of the two geoms' friction
  (collider/contact.py, at least 0.01). So the Rover's geoms carry 0.01 and
  every surface its material's friction (the pair is the surface's, as
  ADAPTER.md asks); an object-on-surface pair is a copy of the surface
  geometry at `scenes.pair_friction`, filtered by contype bits to that
  object's material group, against a 0.01 copy of the object. Object on
  object is the larger of the two materials' friction (Genesis's rule; the
  harness's is the lower): recorded in SETTINGS.md.
* **Rays:** a kernel over Genesis's own ray-cast targets
  (genesis/utils/raycast_qd.py, `RaycastTarget.cast` on the BVH of the
  scene's VISUAL meshes, `use_visual_raycasting`): the Rover is Waveshare's
  meshes there, as a camera sees it; scene bodies' visuals are their own
  shapes. Each ray records the mesh it hit; the mesh names its link.
"""

from __future__ import annotations

import math
import os
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "harness"))
import common as C  # noqa: E402
import scenes as S  # noqa: E402

os.environ.setdefault("PYOPENGL_PLATFORM", "egl")
import genesis as gs  # noqa: E402
import quadrants as qd  # noqa: E402  (Genesis's kernel language)

DT = 0.001                 # s: SETTINGS.md (H12's depth under Genesis's soft constraints)
FRICTION_FLOOR = 0.01      # Genesis's smallest pair friction (collider/contact.py)
KINEMATIC_MASS = 1.0e6     # kg: a kinematic body, reset to its path every step
BIT_ROVER, BIT_OBJ = 1, 2  # contype bits: the Rover; object-on-object
FLOOR_HALF = 25.0          # m: the floor's half extent when it is tiled around patches
FLOOR_SLAB = 0.1           # m: a floor tile's depth below z = 0
ROVER_DAMPRATIO = 1.0      # the Rover's geoms' dampratio (Genesis's default)
CAL_TOLERANCE = 0.30       # ADAPTER.md: a soft layer's sink within 30 %
IMPEDANCE = 0.6312         # amendment 10: solimp dmin = dmax on compliant runs, one value for both
                           # compliances, chosen so a 5 cm drop's first peak sits near the bracket's
                           # middle (~10 / ~15 mm); SETTINGS.md has the probe
COMPLIANCE_CAL_VERSION = "a12"  # the compliance entries' meaning (a10, contact_slopes, the wheels' drop)
CAL_VERSION = "a12"        # the calibration's meaning: a cache entry of another version is a miss
SOLIMP_WIDTH = 0.001       # m: MuJoCo's default width (irrelevant with dmin = dmax)
# m: the cloth tile and cable segment actually stepped (amendment 5's bounds
# are params.json's; the orchestrator's rule picks the finest whose untimed
# real-time factor for the piece is >= 0.1, SETTINGS.md). None: the bound.
RESOLUTION = {"cloth": None, "cable": None}
# The rule's choice per piece (probe of 2026-12-05, SETTINGS.md), by body
# name prefix (H11's clutter names its charger loops "cable<i>"):
PIECE_RESOLUTION = {"sock_flat": 0.03, "towel": 0.05, "charger": 0.02, "cable": 0.02, "cord": 0.03}

VISUAL_PART = {"base_link": "deck", "3d_camera_link": "oakd", "base_lidar_link": "lidar",
               "pt_base_link": "pt_column", "pt_link1": "pt_column", "pt_link2": "pt_head",
               "pt_camera_link": "pt_head"}
_INITED = False


def _piece_resolution(name: str, kind: str):
    if RESOLUTION[kind] is not None:          # a probe's override
        return RESOLUTION[kind]
    return next((v for k, v in PIECE_RESOLUTION.items() if name.startswith(k)), None)


DROP_SECONDS = 0.8         # s: the drop probe's length (touchdown at ~0.1 s, the peak ~20 ms later)


class CalibrationMiss(RuntimeError):
    """A bisection that could not reach its target in its range; `sag` is
    the best it reached (m)."""

    def __init__(self, msg, sag):
        super().__init__(msg)
        self.sag = sag


def _init():
    global _INITED
    if not _INITED:
        gs.init(backend=gs.cpu, precision="64", logging_level="warning", seed=0)
        _INITED = True


def _f(v) -> str:
    return " ".join(repr(float(x)) for x in np.atleast_1d(v))


def _mat3_to_quat(R) -> tuple:
    R = np.asarray(R, dtype=float)
    t = np.trace(R)
    if t > 0:
        s = math.sqrt(t + 1.0) * 2
        return ((0.25 * s), (R[2, 1] - R[1, 2]) / s, (R[0, 2] - R[2, 0]) / s, (R[1, 0] - R[0, 1]) / s)
    i = int(np.argmax(np.diag(R)))
    if i == 0:
        s = math.sqrt(1.0 + R[0, 0] - R[1, 1] - R[2, 2]) * 2
        return ((R[2, 1] - R[1, 2]) / s, 0.25 * s, (R[0, 1] + R[1, 0]) / s, (R[0, 2] + R[2, 0]) / s)
    if i == 1:
        s = math.sqrt(1.0 + R[1, 1] - R[0, 0] - R[2, 2]) * 2
        return ((R[0, 2] - R[2, 0]) / s, (R[0, 1] + R[1, 0]) / s, 0.25 * s, (R[1, 2] + R[2, 1]) / s)
    s = math.sqrt(1.0 + R[2, 2] - R[0, 0] - R[1, 1]) * 2
    return ((R[1, 0] - R[0, 1]) / s, (R[0, 2] + R[2, 0]) / s, (R[1, 2] + R[2, 1]) / s, 0.25 * s)


def _shape_volume(sh: S.Shape) -> float:
    if sh.kind == "box":
        return float(np.prod(sh.size))
    if sh.kind == "sphere":
        return 4.0 / 3.0 * math.pi * sh.size[0] ** 3
    if sh.kind == "cylinder":
        return math.pi * sh.size[0] ** 2 * sh.size[1]
    if sh.kind == "capsule":
        r, L = sh.size
        return math.pi * r * r * L + 4.0 / 3.0 * math.pi * r ** 3
    v = np.asarray(sh.vertices)
    ys = np.unique(np.round(v[:, 1], 12))
    poly = v[np.isclose(v[:, 1], ys[0])][:, [0, 2]]
    import reference as Rf
    hull = Rf._hull2d(poly)
    x, z = hull[:, 0], hull[:, 1]
    area = 0.5 * abs(np.dot(x, np.roll(z, 1)) - np.dot(z, np.roll(x, 1)))
    return float(area * (ys[-1] - ys[0]))


class Sim:
    ENGINE = "genesis"
    VARIANTS = ("default",)
    COMPLIANT = True
    CAN_RENDER = True
    CAN_DEPTH = False
    RAYS = "cast"

    def __init__(self, P, scene, point, *, variant="default", pose=(0.0, 0.0, 0.0), seed=0,
                 render=False):
        if variant not in self.VARIANTS:
            raise ValueError(f"variant {variant!r} not in {self.VARIANTS}")
        _init()
        self.P, self.scene_def, self.point, self.variant, self.seed = P, scene, point, variant, seed
        self.dt = DT
        self.time = 0.0
        self.pose = tuple(float(v) for v in pose)
        self.driven = C.driven_wheels(point)
        self.static_deflection = 0.0
        self.calibrated_sink_mm = None
        self._timeconst_rover = None        # compliance: the Rover's geoms' timeconst (None: rigid)
        self._impedance = IMPEDANCE
        self._slopes = None
        self._drop = None
        self._timeconst_soft = {}
        self._calibrate()
        self._build(render)

    # -- the MJCF -----------------------------------------------------------------
    def _groups(self):
        """Material groups of the moving objects (free, cloth, cable): one
        contype bit each, from bit 2 up."""
        mats = sorted({b.material.name for b in self.scene_def.bodies
                       if b.kind in ("free", "cloth", "cable")})
        if len(mats) > 29:
            raise ValueError("more than 29 object materials: out of contype bits")
        return {m: 1 << (2 + i) for i, m in enumerate(mats)}

    def _geom_xml(self, sh, name, friction, contype, conaffinity, rgba=None, density=0.0,
                  solref=None, group=3, mesh_name=None):
        a = {"name": name, "friction": f"{friction!r} 0.005 0.0001", "contype": str(contype),
             "conaffinity": str(conaffinity), "group": str(group), "density": repr(float(density)),
             "pos": _f(sh.pos), "quat": _f(sh.quat)}
        if rgba is not None:
            a["rgba"] = _f(rgba)
        if solref is not None:
            a["solref"] = _f(solref)
        elif self._compliant() and (contype == BIT_ROVER or conaffinity == BIT_ROVER):
            a.update(self._compliant_attrs())
        if sh.kind == "box":
            a.update(type="box", size=_f(np.asarray(sh.size) / 2))
        elif sh.kind == "sphere":
            a.update(type="sphere", size=_f(sh.size[:1]))
        elif sh.kind == "cylinder":
            a.update(type="cylinder", size=_f([sh.size[0], sh.size[1] / 2]))
        elif sh.kind == "capsule":
            a.update(type="capsule", size=_f([sh.size[0], sh.size[1] / 2]))
        elif sh.kind == "convex":
            a.update(type="mesh", mesh=mesh_name)
        return ET.Element("geom", a)

    def _compliant(self) -> bool:
        return self._timeconst_rover is not None

    def _compliant_attrs(self) -> dict:
        """Amendment 8: a linear contact, statically and dynamically. Every
        Rover-facing pair (the Rover's geoms and every geom they can meet,
        both carrying these, so Genesis's mean mixing changes nothing) has a
        fixed impedance d (solimp dmin = dmax, IMPEDANCE: amendment 10, one
        value for both compliances) and a timeconst calibrated for the static
        sag (`_calibrate`; SETTINGS.md)."""
        d = self._impedance
        return {"solref": _f([self._timeconst_rover, 1.0 / math.sqrt(d)]),
                "solimp": _f([d, d, SOLIMP_WIDTH, 0.5, 2.0])}

    def _mjcf(self) -> str:
        P, sc, pt = self.P, self.scene_def, self.point
        R = P["rover"]
        groups = self._groups()
        self._groups_map = groups
        root = ET.Element("mujoco", model=f"r1-{sc.name}")
        ET.SubElement(root, "compiler", angle="radian", inertiafromgeom="auto", boundmass="1e-6",
                      boundinertia="1e-12")
        ET.SubElement(root, "option", timestep=repr(DT), gravity=f"0 0 {-P['gravity']!r}")
        asset = ET.SubElement(root, "asset")
        wb = ET.SubElement(root, "worldbody")
        self._geoms = []      # per link name: [(role, part, material, rigid)] in MJCF order (collision only)
        self._links_order = []
        self._meshes = {}

        def mesh_asset(vertices):
            key = tuple(map(tuple, np.round(np.asarray(vertices), 12)))
            if key not in self._meshes:
                name = f"cvx{len(self._meshes)}"
                ET.SubElement(asset, "mesh", name=name, vertex=_f(np.asarray(vertices).ravel()))
                self._meshes[key] = name
            return self._meshes[key]

        def soft_solref(body):
            # Genesis mixes a pair as the mean of the two geoms' parameters
            # (collider/contact.py); the Rover's geoms carry dampratio 1, so the
            # layer carries 2 dr - 1 for the pair to get dr
            # (on a compliant run the Rover's geoms carry amendment 8's
            # parameters and the layer its own dr: the pair's damping ratio is
            # their mean, not dr; its sink is still calibrated. SETTINGS.md)
            tc = self._timeconst_soft.get(body.name)
            dr = body.soft.get("damping_ratio", 1.0)
            if tc is None:
                return None
            return (tc, dr) if self._compliant() else (tc, 2.0 * dr - ROVER_DAMPRATIO)

        # -- surfaces: the floor and every static, soft or kinematic body; for
        # the Rover at its material's friction, and per object group at the pair's
        floor_mat = sc.floor
        self._world_geoms = []
        tiles = self._floor_tiles()
        for m in [None] + list(groups):
            mat_m = None if m is None else S.material(P, pt, m)
            for k, (rect, mat) in enumerate(tiles):
                f = mat.friction if m is None else S.pair_friction(sc, mat, mat_m)
                conaff = BIT_ROVER if m is None else groups[m]
                attrs = {"friction": f"{f!r} 0.005 0.0001", "contype": "0", "conaffinity": str(conaff),
                         "group": "0" if m is None else "3", "rgba": _f(mat.rgba)}
                if m is None and self._compliant():
                    attrs.update(self._compliant_attrs())
                if rect is None:
                    ET.SubElement(wb, "geom", name=f"floor{k}_{m}", type="plane", size="25 25 0.1",
                                  **attrs)
                else:
                    x0, x1, y0, y1 = rect
                    ET.SubElement(wb, "geom", name=f"floor{k}_{m}", type="box",
                                  size=_f([(x1 - x0) / 2, (y1 - y0) / 2, FLOOR_SLAB / 2]),
                                  pos=_f([(x0 + x1) / 2, (y0 + y1) / 2, -FLOOR_SLAB / 2]), **attrs)
                self._world_geoms.append(("rover" if m is None else "obj", "floor", mat.name, True))
        self._patch_note = ("the floor is boxes whose tops are z = 0, tiled around each patch, the "
                            "patch a box of its own material: no plane under it, no step"
                            if sc.patches else None)

        for b in sc.bodies:
            if b.kind in ("static", "soft"):
                self._add_static(wb, b, groups, mesh_asset, soft_solref(b) if b.kind == "soft" else None)
        self._add_rover(wb, asset)
        for b in sc.bodies:
            if b.kind == "free":
                self._add_free(wb, b, groups, mesh_asset)
            elif b.kind == "kinematic":
                self._add_kinematic(wb, b, mesh_asset)
            elif b.kind == "cloth":
                self._add_cloth(wb, b, groups)
            elif b.kind == "cable":
                self._add_cable(wb, b, groups)
        return ET.tostring(root, encoding="unicode")

    def _floor_tiles(self):
        """The floor as (rect | None, material): the infinite plane when the
        scene has no patch; else boxes tiling FLOOR_HALF around the origin,
        each patch one of them and the rest of the floor around it (ADAPTER.md:
        'a box whose top is at z = 0 with the floor absent under it')."""
        sc = self.scene_def
        if not sc.patches:
            return [(None, sc.floor)]
        h = FLOOR_HALF
        xs = sorted({-h, h} | {v for p in sc.patches for v in (p.x0, p.x1)})
        ys = sorted({-h, h} | {v for p in sc.patches for v in (p.y0, p.y1)})
        out = []
        for x0, x1 in zip(xs[:-1], xs[1:]):
            for y0, y1 in zip(ys[:-1], ys[1:]):
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                mat = sc.floor
                for p in sc.patches:
                    if p.x0 <= cx <= p.x1 and p.y0 <= cy <= p.y1:
                        mat = p.material
                out.append(((x0, x1, y0, y1), mat))
        return out

    def _add_static(self, wb, b, groups, mesh_asset, solref):
        body = ET.SubElement(wb, "body", name=b.name, pos=_f(b.pos), quat=_f(b.quat))
        self._links_order.append(b.name)
        lst = self._geoms_for(b.name)
        rigid = b.kind != "soft"
        for k, sh in enumerate(b.shapes):
            mn = mesh_asset(sh.vertices) if sh.kind == "convex" else None
            body.append(self._geom_xml(sh, f"{b.name}_r{k}", b.material.friction, 0, BIT_ROVER,
                                       rgba=b.material.rgba, solref=solref, group=0, mesh_name=mn))
            lst.append(("rover", f"s{k}", b.material.name, rigid))
            for m, bit in groups.items():
                f = S.pair_friction(self.scene_def, b.material, S.material(self.P, self.point, m))
                body.append(self._geom_xml(sh, f"{b.name}_o{m}{k}", f, 0, bit, solref=solref,
                                           group=3, mesh_name=mn))
                lst.append(("obj", f"s{k}", b.material.name, rigid))

    def _geoms_for(self, link):
        for name, lst in self._geoms:
            if name == link:
                return lst
        lst = []
        self._geoms.append((link, lst))
        return lst

    def _add_moving_geoms(self, body, link, sh, k, mat, groups, density, mesh_name=None, rigid=True):
        """A moving object's three coincident geoms: the Rover's (its
        material's friction), the surfaces' (0.01, against the pair copies of
        its group), objects' (its friction). Only the last has mass."""
        lst = self._geoms_for(link)
        bit = groups[mat.name]
        body.append(self._geom_xml(sh, f"{link}_r{k}", mat.friction, 0, BIT_ROVER, rgba=mat.rgba,
                                   group=0, mesh_name=mesh_name))
        lst.append(("rover", f"p{k}", mat.name, rigid))
        body.append(self._geom_xml(sh, f"{link}_w{k}", FRICTION_FLOOR, bit, 0, group=3,
                                   mesh_name=mesh_name))
        lst.append(("world", f"p{k}", mat.name, rigid))
        body.append(self._geom_xml(sh, f"{link}_o{k}", mat.friction, BIT_OBJ, BIT_OBJ,
                                   density=density, group=3, mesh_name=mesh_name))
        lst.append(("obj", f"p{k}", mat.name, rigid))

    def _add_free(self, wb, b, groups, mesh_asset):
        body = ET.SubElement(wb, "body", name=b.name, pos=_f(b.pos), quat=_f(b.quat))
        ET.SubElement(body, "freejoint", name=f"{b.name}_free")
        self._links_order.append(b.name)
        vol = sum(_shape_volume(sh) for sh in b.shapes)
        for k, sh in enumerate(b.shapes):
            mn = mesh_asset(sh.vertices) if sh.kind == "convex" else None
            self._add_moving_geoms(body, b.name, sh, k, b.material, groups, b.mass / vol, mn)

    def _add_kinematic(self, wb, b, mesh_asset):
        pos, quat, _, _ = S.kinematic_pose(b, 0.0)
        body = ET.SubElement(wb, "body", name=b.name, pos=_f(pos), quat=_f(quat))
        ET.SubElement(body, "freejoint", name=f"{b.name}_free")
        ET.SubElement(body, "inertial", pos="0 0 0", mass=repr(KINEMATIC_MASS),
                      diaginertia=_f([KINEMATIC_MASS] * 3))
        self._links_order.append(b.name)
        lst = self._geoms_for(b.name)
        for k, sh in enumerate(b.shapes):
            body.append(self._geom_xml(sh, f"{b.name}_r{k}", b.material.friction, 0, BIT_ROVER,
                                       rgba=b.material.rgba, group=0))
            lst.append(("rover", f"p{k}", b.material.name, True))

    def _add_rover(self, wb, asset):
        P, pt = self.P, self.point
        R = P["rover"]
        mm = C.mass_model(P, pt)
        x, y, yaw = self.pose
        z0 = self.scene_def.start_z + self._rest_lift()
        ch = ET.SubElement(wb, "body", name="rover", pos=_f([x, y, z0]),
                           quat=_f(C.rpy_to_quat(0.0, 0.0, yaw)))
        ET.SubElement(ch, "freejoint", name="rover_free")
        c = mm["chassis"]
        ET.SubElement(ch, "inertial", pos=_f(c["com"]), mass=repr(c["mass"]),
                      diaginertia=_f(c["inertia"]))
        self._links_order.append("rover")
        lst = self._geoms_for("rover")
        # rigid: the timeconst floor; compliant: _compliant_attrs (via _geom_xml)
        sol = None if self._compliant() else (2 * DT, ROVER_DAMPRATIO)
        for part in R["collision"]:
            if part["type"] == "box":
                lo, hi = np.array(part["min"]), np.array(part["max"])
                sh = S.Shape("box", tuple(hi - lo), tuple((lo + hi) / 2))
            else:
                sh = S.Shape("cylinder", (part["radius"], part["length"]), tuple(part["centre"]))
            ch.append(self._geom_xml(sh, f"rover_{part['name']}", FRICTION_FLOOR, BIT_ROVER, 0,
                                     solref=sol, group=3))
            lst.append(("self", part["name"], "rover", True))
        # Waveshare's meshes as visuals (contype 0): every link but the wheels,
        # each named for the rays by the collision part it stands for (the
        # camera's own tilt bracket and housing are the head that carries the lens)
        self._rover_visual_parts = []
        for name, mfile, M in self._cad_visuals():
            self._rover_visual_parts.append(VISUAL_PART.get(name, name))
            mname = f"vis_{name}"
            ET.SubElement(asset, "mesh", name=mname, file=str(mfile))
            ET.SubElement(ch, "geom", name=f"visual_{name}", type="mesh", mesh=mname,
                          pos=_f(M[:3, 3]), quat=_f(_mat3_to_quat(M[:3, :3])), contype="0",
                          conaffinity="0", group="1", density="0",
                          rgba="0.25 0.26 0.28 1" if name.startswith("pt_") else "0.80 0.82 0.84 1")
        w = R["wheel"]
        wq = C.rpy_to_quat(math.pi / 2, 0.0, 0.0)        # a cylinder's z along body y
        mesh_of = {"L0": "left_up_wheel_link", "L2": "left_down_wheel_link",
                   "R0": "right_up_wheel_link", "R2": "right_down_wheel_link"}
        mesh_dir = C.repo_path(R["meshes"])
        for name, (wx, wy, wz) in C.wheel_positions(P).items():
            wb_ = ET.SubElement(ch, "body", name=name, pos=_f([wx, wy, wz]))
            damping = 0.0 if name in self.driven else w["free_damping"]
            wm = mm["wheels"][name]
            # amendment 12: a driven wheel's joint carries the motor's reflected
            # inertia as the dof's armature (0 on an undriven wheel)
            ET.SubElement(wb_, "joint", name=f"j{name}", type="hinge", axis="0 1 0",
                          damping=repr(float(damping)), armature=repr(float(wm["armature"])))
            ET.SubElement(wb_, "inertial", pos="0 0 0", mass=repr(wm["mass"]),
                          diaginertia=_f([wm["inertia_radial"], wm["inertia_spin"], wm["inertia_radial"]]))
            self._links_order.append(name)
            wb_.append(self._geom_xml(S.Shape("cylinder", (w["radius"], w["width"]), quat=wq),
                                      f"wheel_{name}", FRICTION_FLOOR, BIT_ROVER, 0, solref=sol,
                                      group=3))
            self._geoms_for(name).append(("self", name, "rover", True))
            if name in mesh_of:
                mname = f"vis_{name}"
                ET.SubElement(asset, "mesh", name=mname, file=str(mesh_dir / f"{mesh_of[name]}.obj"))
                ET.SubElement(wb_, "geom", name=f"visual_{name}", type="mesh", mesh=mname,
                              quat=_f(C.rpy_to_quat(math.pi, 0.0, 0.0)), contype="0",
                              conaffinity="0", group="1", density="0", rgba="0.12 0.12 0.13 1")
            else:
                ET.SubElement(wb_, "geom", name=f"visual_{name}", type="cylinder",
                              size=_f([w["radius"], w["width"] / 2]), quat=_f(wq), contype="0",
                              conaffinity="0", group="1", density="0", rgba="0.12 0.12 0.13 1")

    def _cad_visuals(self):
        """(link, mesh file, 4x4 in the BODY frame) for the URDF's non-wheel
        links (reference.py's pose of the CAD; the pan-tilt at pan 0)."""
        import reference as Rf
        R = self.P["rover"]
        w = R["wheel"]
        links = Rf.cad_links(R["urdf"], R["meshes"], (w["radius"], w["width"]))
        root = ET.parse(C.repo_path(R["urdf"])).getroot()
        files = {}
        vis_T = {}
        for ln in root.findall("link"):
            v = ln.find("visual")
            if v is not None and v.find("geometry/mesh") is not None:
                files[ln.get("name")] = C.repo_path(R["meshes"]) / v.find("geometry/mesh").get(
                    "filename").split("/")[-1]
                org = v.find("origin")
                vis_T[ln.get("name")] = Rf._tf(Rf._floats(org.get("xyz") if org is not None else None),
                                               Rf._floats(org.get("rpy") if org is not None else None))
        memo = {}

        def world(name):
            if name in memo:
                return memo[name]
            parent, T, _, _, _ = links[name]
            M = np.eye(4) if parent is None else world(parent) @ T
            memo[name] = M
            return M
        wheel_z = next(world(n)[2, 3] for n, v in links.items() if v[2] == "continuous")
        lift = w["radius"] - wheel_z
        out = []
        for name, f in files.items():
            if links[name][2] == "continuous":
                continue
            M = world(name) @ vis_T[name]
            M[2, 3] += lift
            out.append((name, f, M))
        return out

    def _rest_lift(self) -> float:
        """Start 0.1 mm above the surface so the first contact is a settle,
        not an overlap."""
        return 1e-4

    def _add_cloth(self, wb, b, groups):
        """F3: a tree of rigid tiles joined by ball joints (SETTINGS.md)."""
        d = b.deform
        res = min(d["max_resolution"], _piece_resolution(b.name, "cloth") or d["max_resolution"])
        mat = b.material
        self._deform = getattr(self, "_deform", {})
        if d.get("form") == "ball":
            # a balled sock: three spheres of half its radius in a short chain
            r = b.shapes[0].size[0]
            pieces = [(0.0, -r / 2), (0.0, 0.0), (0.0, r / 2)]
            names = []
            parent = ET.SubElement(wb, "body", name=f"{b.name}#0", pos=_f(np.add(b.pos, (0, -r / 2, -r / 2))))
            ET.SubElement(parent, "freejoint", name=f"{b.name}_free")
            body = parent
            for i in range(3):
                if i:
                    body = ET.SubElement(body, "body", name=f"{b.name}#{i}", pos=_f([0, r / 2, 0]))
                    ET.SubElement(body, "joint", name=f"{b.name}_j{i}", type="ball",
                                  stiffness=repr(float(d["bend_stiffness"])),
                                  damping=repr(float(d["damping"])), armature="0")
                sh = S.Shape("sphere", (r / 2,))
                self._links_order.append(f"{b.name}#{i}")
                self._add_moving_geoms(body, f"{b.name}#{i}", sh, 0, mat, groups,
                                       (b.mass / 3) / _shape_volume(sh), rigid=False)
                names.append(f"{b.name}#{i}")
            self._deform[b.name] = {"model": "rigid sphere chain with ball joints (F3 approximation)",
                                    "resolution": r, "links": names}
            del pieces
            return
        lx, ly, t = b.shapes[0].size
        nx, ny = max(1, math.ceil(lx / res - 1e-9)), max(1, math.ceil(ly / res - 1e-9))
        tx, ty = lx / nx, ly / ny
        m_tile = b.mass / (nx * ny)
        sh = S.Shape("box", (tx, ty, t))
        dens = m_tile / _shape_volume(sh)
        names = []
        x0 = b.pos[0] - lx / 2 + tx / 2
        y0 = b.pos[1] - ly / 2 + ty / 2
        # the spine: the middle row along x; each column hangs off its spine tile along +/-y
        jmid = ny // 2
        spine = None
        for i in range(nx):
            if spine is None:
                spine = ET.SubElement(wb, "body", name=f"{b.name}#{i}_{jmid}",
                                      pos=_f([x0 + i * tx, y0 + jmid * ty, b.pos[2]]))
                ET.SubElement(spine, "freejoint", name=f"{b.name}_free")
            else:
                spine = ET.SubElement(spine, "body", name=f"{b.name}#{i}_{jmid}", pos=_f([tx, 0, 0]))
                ET.SubElement(spine, "joint", name=f"{b.name}_s{i}", type="ball", pos=_f([-tx / 2, 0, 0]),
                              stiffness=repr(float(d["bend_stiffness"])),
                              damping=repr(float(d["damping"])), armature="0")
            nm = f"{b.name}#{i}_{jmid}"
            self._links_order.append(nm)
            self._add_moving_geoms(spine, nm, sh, 0, mat, groups, dens, rigid=False)
            names.append(nm)
            for sgn in (1, -1):
                prev = spine
                j = jmid + sgn
                while 0 <= j < ny:
                    nm = f"{b.name}#{i}_{j}"
                    tile = ET.SubElement(prev, "body", name=nm, pos=_f([0, sgn * ty, 0]))
                    ET.SubElement(tile, "joint", name=f"{nm}_j", type="ball",
                                  pos=_f([0, -sgn * ty / 2, 0]),
                                  stiffness=repr(float(d["bend_stiffness"])),
                                  damping=repr(float(d["damping"])), armature="0")
                    self._links_order.append(nm)
                    self._add_moving_geoms(tile, nm, sh, 0, mat, groups, dens, rigid=False)
                    names.append(nm)
                    prev = tile
                    j += sgn
        self._deform[b.name] = {"model": "rigid tile tree with ball joints (F3 approximation: a "
                                         "spine row along x, columns along y)",
                                "resolution": max(tx, ty), "links": names}

    def _add_cable(self, wb, b, groups):
        """F3: a chain of capsules joined by ball joints along the path."""
        d = b.deform
        path = np.asarray(d["path"], dtype=float)
        seg_len = np.linalg.norm(np.diff(path, axis=0), axis=1)
        L = float(seg_len.sum())
        seg_max = min(d["max_segment"], _piece_resolution(b.name, "cable") or d["max_segment"])
        n = max(1, math.ceil(L / seg_max - 1e-9))
        # resample the path into n equal segments
        s = np.concatenate([[0.0], np.cumsum(seg_len)])
        ts = np.linspace(0.0, L, n + 1)
        pts = np.stack([np.interp(ts, s, path[:, k]) for k in range(3)], axis=1)
        r = d["diameter"] / 2.0
        mat = b.material
        m_seg = b.mass / n
        self._deform = getattr(self, "_deform", {})
        names = []
        parent = None
        prev_R = np.eye(3)
        prev_p = None
        for i in range(n):
            p0, p1 = pts[i], pts[i + 1]
            seg = p1 - p0
            ln = float(np.linalg.norm(seg))
            xa = seg / ln
            za = np.array([0.0, 0.0, 1.0])
            ya = np.cross(za, xa)
            if np.linalg.norm(ya) < 1e-9:
                ya = np.array([0.0, 1.0, 0.0])
            ya /= np.linalg.norm(ya)
            za = np.cross(xa, ya)
            Rw = np.stack([xa, ya, za], axis=1)          # the segment's frame: x along it
            nm = f"{b.name}#{i}"
            if parent is None:
                body = ET.SubElement(wb, "body", name=nm, pos=_f(p0), quat=_f(_mat3_to_quat(Rw)))
                ET.SubElement(body, "freejoint", name=f"{b.name}_free")
            else:
                rel_p = prev_R.T @ (p0 - prev_p)
                rel_R = prev_R.T @ Rw
                body = ET.SubElement(parent, "body", name=nm, pos=_f(rel_p),
                                     quat=_f(_mat3_to_quat(rel_R)))
                ET.SubElement(body, "joint", name=f"{nm}_j", type="ball",
                              stiffness=repr(float(d["bend_stiffness"])),
                              damping=repr(float(d["damping"])), armature="0")
            sh = S.Shape("capsule", (r, ln), (ln / 2, 0.0, 0.0), C.rpy_to_quat(0.0, math.pi / 2, 0.0))
            self._links_order.append(nm)
            self._add_moving_geoms(body, nm, sh, 0, mat, groups, m_seg / _shape_volume(sh))
            names.append(nm)
            parent, prev_R, prev_p = body, Rw, p0
        self._deform[b.name] = {"model": "rigid capsule chain with ball joints (F3 approximation)",
                                "resolution": L / n, "links": names}

    # -- calibration (soft layers, P's compliance) -----------------------------------
    def _calibrate(self):
        """Soft layers and the compliant contact: bisect a timeconst until the
        Rover at rest sinks what is asked (ADAPTER.md), cached per point."""
        target = C.static_deflection(self.P, self.point)
        softs = [b for b in self.scene_def.bodies if b.kind == "soft"]
        if target <= 0 and not softs:
            return
        path = C.results_dir("genesis") / f"calib-{self.variant}.json"
        # A rest deflection depends on the point's mass, its centre of mass
        # and its compliance, not on its motor or friction: entries are keyed
        # by those three (one table under the params' fingerprint), so the
        # grid's points share their calibrations.
        table = C.cal_load(path, self.P, None, self.variant)
        rest = f"mass={self.point['mass']!r}:com_x={self.point['com_x']!r}"
        changed = False
        trusted = True              # False: this call's compliance calibration failed
        if target > 0:
            key = (f"compliance:{COMPLIANCE_CAL_VERSION}:d={IMPEDANCE!r}:"
                   f"{self.point['compliance']}:{rest}")
            def failed(e):
                return "error" in e.get("slopes", {}) or "error" in e.get("drop", {}) \
                    or bool(e.get("drop_errors"))
            entry = table.get(key)
            if entry is None or failed(entry):
                changed = table.pop(key, None) is not None or changed
                entry = self._calibrate_compliance(target)
                # a failed measurement or drop check is used this run, never
                # cached: it stays out of the table, which a soft layer's new
                # key below may save
                if failed(entry):
                    trusted = False
                else:
                    table[key] = entry
                    changed = True
            self._impedance = entry["impedance"]
            self._slopes = entry["slopes"]
            self._drop = entry["drop"]
            self._timeconst_rover = entry["timeconst"]
            self.static_deflection = entry["measured_m"]
        for b in softs:
            key = (f"soft:{CAL_VERSION}:{b.name}:{b.soft['sink_mm']!r}:{b.soft['thickness']!r}:"
                   f"{self.point['compliance']}:{rest}")
            soft = table.get(key)
            if soft is None:
                soft = self._bisect(lambda tc, b=b: self._settle_sink(soft=(b, tc)),
                                    b.soft["sink_mm"] / 1000.0)
                # bisected on this call's Rover timeconst: cached only when
                # that came from a calibration that passed
                if trusted:
                    table[key] = soft
                    changed = True
            self._timeconst_soft[b.name] = soft["timeconst"]
            self.calibrated_sink_mm = 1000.0 * soft["measured_m"]
        if changed:
            live = (f"compliance:{COMPLIANCE_CAL_VERSION}:", f"soft:{CAL_VERSION}:")
            stale = [k for k in table if not k.startswith("_") and not k.startswith(live)]
            for k in stale:
                del table[k]
            C.cal_save(path, self.P, table, None, self.variant)

    def _calibrate_compliance(self, target: float) -> dict:
        """Amendments 8 and 10: the impedance is fixed (IMPEDANCE); the
        timeconst is bisected for the static sag; the wheels' drop
        (`_wheel_drop`, checked by `common.check_drop`, which also gives the
        implied damping ratio) and the contact slopes are measured beside it."""
        k = self.point["mass"] * self.P["gravity"] / target
        self._impedance = IMPEDANCE
        try:
            st = self._bisect(lambda tc: self._settle_sink(rover_tc=tc), target)
        except CalibrationMiss as miss:
            raise CalibrationMiss(f"{self.point['compliance']} at d {IMPEDANCE}: {miss}", miss.sag) from miss
        try:
            drop = self._wheel_drop(st["timeconst"])
            errs, rec = C.check_drop(self.P, self.point, drop)
        except Exception as e:  # noqa: BLE001 - recorded against the point, not fatal
            drop, errs, rec = {"error": f"{type(e).__name__}: {e}"}, [f"drop failed: {e}"], None
        if errs:
            import warnings
            warnings.warn("; ".join(errs))
        slopes = self._measure_slopes(st["timeconst"])
        return dict(st, impedance=IMPEDANCE, k_harness=k, slopes=slopes, drop=drop,
                    drop_check=rec, drop_errors=errs)

    def _measure_slopes(self, tc: float) -> dict:
        """Amendment 8: one wheel's quasi-static contact slope dF/dx (N/m) at
        1x and 4x its weight share: the compliant Rover's own rest height with
        gravity scaled 0.9/1.1 and 3.6/4.4 (its floor pair is the compliant
        one alone), the load change over the height change, over six wheels
        (all six carry the Rover on flat floor). Each height is the mean of
        the probe's last 0.2 s. A measurement that cannot be made is recorded
        as {"error": ...}, which contact_slopes() raises."""
        W = self.point["mass"] * self.P["gravity"]
        out = {}
        try:
            for key, (a, b) in (("1x", (0.9, 1.1)), ("4x", (3.6, 4.4))):
                za, zb = self._rest_on_floor(tc, a), self._rest_on_floor(tc, b)
                dz = za - zb
                if not (math.isfinite(dz) and dz > 0):
                    raise ValueError(f"no sink change between {a} and {b} x gravity ({dz!r} m)")
                out[key] = (b - a) * W / dz / len(C.WHEELS)
        except Exception as e:  # noqa: BLE001 - recorded against the point, not fatal
            return {"error": f"{type(e).__name__}: {e}"}
        return out

    def contact_slopes(self) -> dict:
        """ADAPTER.md (amendment 8): {"1x", "4x"} N/m, measured at
        calibration for this point's compliance, mass and centre of mass."""
        if self._slopes is None:
            raise RuntimeError("contact_slopes() on a rigid point")
        if "error" in self._slopes:
            raise RuntimeError(f"contact slopes not measured: {self._slopes['error']}")
        return dict(self._slopes)

    def _rest_on_floor(self, rtc=None, gscale: float = 1.0) -> float:
        """The centre of mass's rest height on the flat floor at this point,
        the Rover's contact rigid (None) or at timeconst rtc, under gravity
        times gscale (cached per rtc, impedance and gscale for this
        calibration)."""
        cache = self.__dict__.setdefault("_rest_cache", {})
        key = (rtc, self._impedance if rtc is not None else None, gscale)
        if key not in cache:
            z = self._probe(rtc, gscale=gscale, every=True)
            cache[key] = float(np.mean(z[-int(round(0.2 / DT)):]))
        return cache[key]

    def _rigid_rest(self) -> float:
        return self._rest_on_floor(None)

    def _wheel_drop(self, tc: float) -> dict:
        """ADAPTER.md's drop (amendment 10): the Rover dropped level from
        `compliance_check.drop_gap` of wheel-to-floor gap onto flat floor at
        this point, every step (1 ms); each wheel's deepest floor contact
        from `contacts()`; the deepest wheel's FIRST peak (its first contact
        episode's maximum), its time and the time it settles (within 5 % of
        its last 0.2 s mean for good; None if that window still moves), both
        from the observed touchdown."""
        gap = float(self.P["compliance_check"]["drop_gap"])
        sim = self._probe_sim(tc, start_z=gap)
        n = int(round(DROP_SECONDS / DT))
        depth = {w: np.zeros(n) for w in C.WHEELS}
        try:
            for i in range(n):
                sim.step(1)
                for c in sim.contacts():
                    if c["a_part"] in depth and c["b"] == "floor":
                        depth[c["a_part"]][i] = max(depth[c["a_part"]][i], c["depth"])
        finally:
            sim.close()
        t = (np.arange(n) + 1) * DT
        touched = [np.flatnonzero(d > 0) for d in depth.values()]
        if not any(len(o) for o in touched):
            raise RuntimeError("the drop never touched the floor")
        t_touch = float(t[min(o[0] for o in touched if len(o))])
        best = None
        for w, d in depth.items():
            on = np.flatnonzero(d > 0)
            if not len(on):
                continue
            # the first contact episode's maximum, up to where the depth has
            # fallen 10 % below its running maximum (solver jitter is smaller)
            j, top = on[0], on[0]
            while j + 1 < n and d[j + 1] > 0 and d[j + 1] >= 0.9 * d[top]:
                j += 1
                if d[j] > d[top]:
                    top = j
            if best is None or d[top] > best[1]:
                best = (w, float(d[top]), float(t[top]), d)
        w, p, tp, d = best
        tail = d[-int(round(0.2 / DT)):]
        final = float(tail.mean())
        settle = None
        if final > 0 and float(np.ptp(tail)) <= 0.05 * final:
            off = np.flatnonzero(np.abs(d - final) > 0.05 * final)
            if not len(off):
                settle = 0.0                      # within the band throughout
            elif off[-1] + 1 < n:
                settle = float(t[off[-1] + 1]) - t_touch
        return {"p": p, "wheel": w, "peak_t": tp - t_touch, "settle_t": settle}

    def drop_peak(self) -> dict:
        """ADAPTER.md (amendment 10): {"p", "wheel", "peak_t", "settle_t"},
        measured at calibration for this point's compliance, mass and centre
        of mass (times from the touchdown)."""
        if self._drop is None:
            raise RuntimeError("drop_peak() on a rigid point")
        if "error" in self._drop:
            raise RuntimeError(f"drop not measured: {self._drop['error']}")
        return dict(self._drop)

    def _probe_sim(self, rtc, start_z=0.0, gscale: float = 1.0, soft_body=None, stc=None):
        """A calibration world, built: the Rover alone (or on one soft
        layer) at this point."""
        sim = object.__new__(Sim)
        P = self.P
        if gscale != 1.0:
            import copy
            P = copy.deepcopy(self.P)
            P["gravity"] = self.P["gravity"] * gscale
        sim.P, sim.point, sim.variant, sim.seed = P, dict(self.point), self.variant, 0
        sim.dt, sim.time = DT, 0.0
        sim.driven = self.driven
        sim.static_deflection = 0.0
        sim.calibrated_sink_mm = None
        sim._timeconst_rover = rtc
        sim._impedance = self._impedance
        sim._slopes = sim._drop = None
        sim._timeconst_soft = {}
        if soft_body is None:
            sim.scene_def = S.Scene(name="calib", case={}, floor=self.scene_def.floor, bodies=(),
                                    start=(0.0, 0.0, 0.0), start_z=start_z)
            sim.pose = (0.0, 0.0, 0.0)
        else:
            sb = soft_body
            sim._timeconst_soft = {sb.name: stc}
            sim.scene_def = S.Scene(name="calib", case={}, floor=self.scene_def.floor,
                                    bodies=(sb,), start=(sb.pos[0], sb.pos[1], 0.0),
                                    start_z=sb.soft["thickness"])
            sim.pose = (sb.pos[0], sb.pos[1], 0.0)
        sim._build(False)
        return sim

    def _probe(self, rtc, start_z=0.0, seconds=1.0, soft_body=None, stc=None, every=False,
               gscale: float = 1.0):
        """A calibration run: the Rover alone (or on one soft layer) at this
        point; its centre of mass's z at the end (every step with `every`)."""
        # the whole Rover's centre of mass in the body frame (P's com_x ahead of
        # the middle axle, at the CAD's height); link.get_pos() is the chassis
        # frame's origin (the body frame: E1's rays from it match the key)
        com = np.array([self.point["com_x"], 0.0, self.P["rover"]["chassis"]["com_z"]])
        sim = self._probe_sim(rtc, start_z=start_z, gscale=gscale, soft_body=soft_body, stc=stc)

        def com_z():
            ch = sim.chassis()
            return ch["z"] + float((C.quat_to_mat(ch["quat"]) @ com)[2])
        zs = []
        try:
            n = int(round(seconds / DT))
            if every:
                for _ in range(n):
                    sim.step(1)
                    zs.append(com_z())
            else:
                sim.step(n)
                zs.append(com_z())
        finally:
            sim.close()
        return np.array(zs)

    def _bisect(self, sink_of, target, lo=2 * DT, hi=5.0, iters=24):
        """Log bisection on the timeconst: the sink grows with it."""
        best = None
        for _ in range(iters):
            mid = math.sqrt(lo * hi)
            s = sink_of(mid)
            if best is None or abs(s - target) < abs(best[1] - target):
                best = (mid, s)
            if s < target:
                lo = mid
            else:
                hi = mid
            if abs(s - target) <= 0.03 * target:
                break
        if abs(best[1] - target) > CAL_TOLERANCE * target:
            raise CalibrationMiss(f"calibration missed: asked {1000 * target:.2f} mm, best "
                                  f"{1000 * best[1]:.2f} mm at timeconst {best[0]:.4f} s", best[1])
        return {"timeconst": best[0], "measured_m": best[1], "asked_m": target}

    def _settle_sink(self, rover_tc=None, soft=None) -> float:
        """The Rover's rest height on flat floor (or on a soft layer) against
        the rigid floor's, after 1 s at rest."""
        if soft is None:
            return self._rigid_rest() - self._probe(rover_tc)[-1]
        b, tc = soft
        # the centre of mass on the layer against where it would rest on a rigid
        # surface at the layer's top
        # (with the Rover's own compliance in both, so the layer's sink is the
        # layer's, not the tyres' sag too)
        return (self._rest_on_floor(self._timeconst_rover) + b.soft["thickness"]
                - self._probe(self._timeconst_rover, soft_body=b, stc=tc)[-1])

    # -- build -----------------------------------------------------------------------
    def _build(self, render):
        self._deform = {}
        xml = self._mjcf()
        self._xml = xml
        # the MJCF is scratch: written outside the repository, removed after the build
        fd, name = tempfile.mkstemp(prefix="r1-genesis-", suffix=".xml")
        os.close(fd)
        f = Path(name)
        f.write_text(xml)
        try:
            self.scene = gs.Scene(
                sim_options=gs.options.SimOptions(dt=DT, substeps=1, gravity=(0.0, 0.0, -self.P["gravity"])),
                rigid_options=gs.options.RigidOptions(
                    integrator=gs.integrator.implicitfast, constraint_solver=gs.constraint_solver.Newton,
                    friction_cone=gs.friction_cone.elliptic, constraint_timeconst=None,
                    iterations=100, ls_iterations=50, max_collision_pairs=4000,
                    enable_self_collision=True, enable_adjacent_collision=False),
                show_viewer=False, show_FPS=False)
            self.ent = self.scene.add_entity(spec=gs.entities.Rigid(
                morph=gs.morphs.MJCF(file=str(f), default_armature=0.0), use_visual_raycasting=True))
            self.cam = None
            if render:
                cam = C.camera(self.P, self.scene_def.target)
                self.cam = self.scene.add_camera(res=(cam["width"], cam["height"]), pos=cam["pos"],
                                                 lookat=cam["target"], fov=cam["fovy_deg"], GUI=False)
            self.scene.build()
        finally:
            f.unlink(missing_ok=True)
        self._index()
        self._servo()
        self._v_prev = None
        self._acc = np.zeros(3)
        self._alpha = np.zeros(3)
        self._raycaster = None

    def _index(self):
        ent = self.ent
        self.link = {l.name: l for l in ent.links}
        self.wheel_dof = {}
        for n in C.WHEELS:
            j = next(j for j in ent.joints if j.name == f"j{n}")
            self.wheel_dof[n] = j.dofs_idx_local[0]
        # every collision geom: (link, role, part, material, rigid)
        self.geom_info = {}
        for g in ent.geoms:
            ln = g.link.name
            if ln == "world" or ln.startswith("world"):
                lst = self._world_geoms
                k = sum(1 for gg in ent.geoms if gg.link.name == ln and gg.idx < g.idx)
            else:
                lst = self._geoms_for(ln)
                k = sum(1 for gg in g.link.geoms if gg.idx < g.idx)
            role, part, mat, rigid = lst[k]
            body = "floor" if ln.startswith("world") else ln.split("#")[0]
            self.geom_info[g.idx] = (body, role, part, mat, rigid)
        self.n_free_q = ent.n_qs
        self._rover_link = self.link["rover"]

    def _servo(self):
        ent, pt = self.ent, self.point
        dofs = [self.wheel_dof[n] for n in self.driven]
        free = [self.wheel_dof[n] for n in C.WHEELS if n not in self.driven]
        ent.set_dofs_kp(np.zeros(len(dofs)), dofs)
        ent.set_dofs_kv(np.full(len(dofs), float(pt["kv"])), dofs)
        ent.set_dofs_force_range(np.full(len(dofs), -float(pt["tau_max"])),
                                 np.full(len(dofs), float(pt["tau_max"])), dofs)
        ent.control_dofs_velocity(np.zeros(len(dofs)), dofs)
        self._driven_dofs = dofs
        self._free_dofs = free
        self._cmd = np.zeros(len(dofs))

    # -- ADAPTER.md ---------------------------------------------------------------
    def set_wheels(self, w_left, w_right):
        self._cmd = np.array([float(w_left if n[0] == "L" else w_right) for n in self.driven])
        self.ent.control_dofs_velocity(self._cmd, self._driven_dofs)

    def _kinematic_update(self, t):
        for b in self.scene_def.bodies:
            if b.kind != "kinematic":
                continue
            pos, quat, v, w = S.kinematic_pose(b, t)
            link = self.link[b.name]
            q0 = link.q_start
            self.ent.set_qpos(np.concatenate([pos, quat]), list(range(q0, q0 + 7)), zero_velocity=False)
            d0 = link.dof_start
            self.ent.set_dofs_velocity(np.concatenate([v, w]), list(range(d0, d0 + 6)))

    def step(self, n=1):
        for _ in range(int(n)):
            if any(b.kind == "kinematic" for b in self.scene_def.bodies):
                self._kinematic_update(self.time)
            v0, w0 = self._lin_vel(), self._ang_vel()
            self.scene.step()
            self.time += DT
            self._acc = (self._lin_vel() - v0) / DT
            self._alpha = (self._ang_vel() - w0) / DT

    def _ang_vel(self):
        return np.asarray(self._rover_link.get_ang(), dtype=float).reshape(3)

    def _lin_vel(self):
        return np.asarray(self._rover_link.get_vel(), dtype=float).reshape(3)

    def chassis(self):
        l = self._rover_link
        p = np.asarray(l.get_pos(), dtype=float).reshape(3)
        q = tuple(float(v) for v in np.asarray(l.get_quat(), dtype=float).reshape(4))
        v = self._lin_vel()
        w = np.asarray(l.get_ang(), dtype=float).reshape(3)
        r, pi, y = C.quat_to_rpy(q)
        return {"x": float(p[0]), "y": float(p[1]), "z": float(p[2]), "roll": r, "pitch": pi, "yaw": y,
                "quat": q, "vx": float(v[0]), "vy": float(v[1]), "vz": float(v[2]),
                "wx": float(w[0]), "wy": float(w[1]), "wz": float(w[2])}

    def _contacts_raw(self):
        c = self.scene.rigid_solver.collider.get_contacts()
        if c is None:                    # no detection since the last change (before a step)
            return []
        n = int(c["geom_a"].shape[0])
        if n == 0:
            return []
        ga = np.asarray(c["geom_a"]).astype(int)
        gb = np.asarray(c["geom_b"]).astype(int)
        pen = np.asarray(c["penetration"], dtype=float)
        pos = np.asarray(c["position"], dtype=float)
        nor = np.asarray(c["normal"], dtype=float)
        frc = c.get("force")
        if frc is None:
            raise RuntimeError("contact forces invalidated since the last step (a state was set "
                               "after it): read contacts right after step()")
        frc = np.asarray(frc, dtype=float)
        return list(zip(ga, gb, pen, pos, nor, frc))

    def contacts(self):
        out = []
        for ga, gb, pen, pos, nor, frc in self._contacts_raw():
            ia, ib = self.geom_info[ga], self.geom_info[gb]
            # Genesis's normal points from b to a; the Rover goes first
            if ib[1] == "self" and ia[1] != "self":
                ia, ib, nor = ib, ia, -nor
            if ia[1] != "self":
                continue
            fn = float(abs(np.dot(frc, nor)))
            soft = not (ia[4] and ib[4])
            b_name = ib[0] if ib[1] != "self" else f"rover/{ib[2]}"
            out.append({"a": f"rover/{ia[2]}", "b": b_name, "a_part": ia[2], "b_part": ib[2],
                        "pos": tuple(map(float, pos)), "normal": tuple(map(float, nor)),
                        "depth": float(pen), "force": fn, "rigid": not soft})
        return out

    def max_penetration(self):
        best = 0.0
        for ga, gb, pen, *_ in self._contacts_raw():
            if self.geom_info[ga][4] and self.geom_info[gb][4]:
                best = max(best, float(pen))
        return best

    def wheels(self):
        ent = self.ent
        idx = [self.wheel_dof[n] for n in C.WHEELS]
        ang = np.asarray(ent.get_dofs_position(idx), dtype=float).reshape(-1)
        spd = np.asarray(ent.get_dofs_velocity(idx), dtype=float).reshape(-1)
        tau = np.asarray(ent.get_dofs_control_force(idx), dtype=float).reshape(-1)
        normal = {n: 0.0 for n in C.WHEELS}
        for c in self.contacts():
            if c["a_part"] in normal:
                normal[c["a_part"]] += c["force"]
        return {n: {"angle": float(ang[i]), "speed": float(spd[i]),
                    "torque": float(tau[i]) if n in self.driven else 0.0,
                    "normal": normal[n], "driven": n in self.driven} for i, n in enumerate(C.WHEELS)}

    def imu(self):
        ch = self.chassis()
        Rb = C.quat_to_mat(ch["quat"])
        g = np.array([0.0, 0.0, -self.P["gravity"]])
        w = np.array([ch["wx"], ch["wy"], ch["wz"]])
        # the IMU's own acceleration: the body's plus alpha x r + w x (w x r), r its mount
        r = Rb @ np.asarray(self.P["rover"]["imu"]["pos"], dtype=float)
        a = self._acc + np.cross(self._alpha, r) + np.cross(w, np.cross(w, r))
        acc = Rb.T @ (a - g)
        return {"acc": tuple(map(float, acc)), "gyro": tuple(map(float, Rb.T @ w))}

    def body(self, name):
        b = self.scene_def.body(name)
        link = self.link[name if b.kind in ("free", "kinematic") else self._deform[name]["links"][0]]
        p = np.asarray(link.get_pos(), dtype=float).reshape(3)
        q = tuple(float(v) for v in np.asarray(link.get_quat(), dtype=float).reshape(4))
        r, pi, y = C.quat_to_rpy(q)
        return {"x": float(p[0]), "y": float(p[1]), "z": float(p[2]), "roll": r, "pitch": pi, "yaw": y,
                "quat": q}

    def points(self, name):
        info = self._deform[name]
        return np.array([np.asarray(self.link[n].get_pos(), dtype=float).reshape(3)
                         for n in info["links"]])

    def deform_info(self, name):
        info = self._deform[name]
        return {"model": info["model"], "resolution": float(info["resolution"])}

    # -- rays ------------------------------------------------------------------------
    def _rays(self):
        if self._raycaster is None:
            self._raycaster = _Caster(self)
        return self._raycaster

    def cast_rays(self, origins, dirs, max_range, include_self=False):
        return self._rays().cast(origins, dirs, max_range, include_self)

    def render(self, cam):
        if self.cam is None:
            raise RuntimeError("built without render=True")
        self.cam.set_pose(pos=cam["pos"], lookat=cam["target"])
        rgb = self.cam.render(rgb=True)[0]
        return np.asarray(rgb, dtype=np.uint8)

    def state_bytes(self):
        q = np.asarray(self.ent.get_qpos(), dtype=np.float64).reshape(-1)
        v = np.asarray(self.ent.get_dofs_velocity(), dtype=np.float64).reshape(-1)
        return struct.pack("<d", self.time) + q.tobytes() + v.tobytes()

    def settings(self):
        return {"engine": "genesis", "version": gs.__version__, "variant": self.variant, "dt": DT,
                "backend": "cpu", "precision": "64", "integrator": "implicitfast",
                "constraint_solver": "Newton", "iterations": 100, "ls_iterations": 50,
                "friction_cone": "elliptic", "constraint_timeconst": None,
                "rover_timeconst": self._timeconst_rover, "soft_timeconst": dict(self._timeconst_soft),
                "static_deflection_m": self.static_deflection,
                "calibrated_sink_mm": self.calibrated_sink_mm, "default_armature": 0.0,
                "servo": "set_dofs_kv + set_dofs_force_range + control_dofs_velocity (implicit kv)",
                "pair_friction": "max of the two geoms (Genesis); surface copies per object group",
                "rays": "custom kernel on Genesis's RaycastTarget, visual meshes",
                "imu": "finite difference of the chassis velocity over one step",
                "patch": self._patch_note, "deform": {k: v["model"] for k, v in self._deform.items()},
                "deterministic": bool(gs.use_deterministic_algorithms)}

    def close(self):
        try:
            self.scene.destroy()
        except Exception:  # noqa: BLE001 - best effort
            pass


class _Caster:
    """Genesis's own ray casting with the hit mesh per ray: a kernel that
    calls `RaycastTarget.cast` (the BVH walk the Raycaster sensor uses) on
    the visual meshes' targets, one query slot per ray, recording the closest
    target's mesh."""

    def __init__(self, sim: Sim):
        from genesis.utils.raycast_qd import RaycastResult, get_raycast_targets
        self.sim = sim
        self.cap = 1
        self.solver = sim.scene.rigid_solver
        self._RaycastResult = RaycastResult
        self._get = get_raycast_targets
        self._make(4096)

    def _make(self, cap):
        from genesis.engine.render_context import StaticMeshBatch
        from genesis.utils.raycast_qd import RaycastTarget
        self.cap = cap
        self.hits = self._RaycastResult(sizes=dict(envs=cap))
        self._vgeoms = {v.idx: v for v in self.sim.ent.vgeoms}
        ctxs = (self.solver.render_context, self.sim.scene.sim.kinematic_solver.render_context)
        # get_raycast_targets' own construction (raycast_qd.py), twice: every
        # visual mesh, and every one but the Rover's (include_self False)
        self.sets = {}
        for with_self in (True, False):
            targets, names = [], []
            for ctx in ctxs:
                for batch in ctx.get_shapes(debug_vis_mode=None):
                    if not isinstance(batch, StaticMeshBatch):
                        continue
                    geoms = tuple(g if (g.is_ray_target and (with_self or not self._is_self(g.seg_keys)))
                                  else None for g in batch.geometries)
                    if any(g is not None for g in geoms):
                        t = RaycastTarget(ctx, batch, geoms, True, self.hits)
                        targets.append(t)
                        names.append([self._name_of(k) for k in t.meshes_seg_keys])
            self.sets[with_self] = (targets, names)
        self._kernel = _cast_many

    def _is_self(self, key) -> bool:
        n = self._name_of(key)
        return n is not None and n[0] == "rover"

    def _name_of(self, key):
        """A mesh's segmentation key -> (body, rover part or None)."""
        if key is None:
            return None
        lk = key.link
        idx = lk.link if hasattr(lk, "link") else int(lk)
        ln = self.sim.ent.links[int(idx)].name
        if ln.startswith("world"):
            return ("floor", None)
        base = ln.split("#")[0]
        if base == "rover":
            vg = self._vgeoms.get(int(key.geom.geom)) if hasattr(key.geom, "geom") else None
            k = None if vg is None else [v.idx for v in vg.link.vgeoms].index(vg.idx)
            names = self.sim._rover_visual_parts
            return ("rover", "rover/" + (names[k] if k is not None and k < len(names) else "body"))
        if base in C.WHEELS:
            return ("rover", f"rover/{base}")
        return (base, None)

    def cast(self, origins, dirs, max_range, include_self):
        o = np.array(np.atleast_2d(origins), dtype=np.float64, order="C", copy=True)
        d = np.atleast_2d(np.asarray(dirs, dtype=np.float64))
        d = np.ascontiguousarray(d / np.linalg.norm(d, axis=1, keepdims=True))
        n = len(o)
        dist = np.full(n, np.inf)
        body = np.full(n, "", dtype=object)
        mat = np.full(n, "", dtype=object)
        dd, bb = self._cast_once(o, d, max_range, include_self)
        for i in range(n):
            b = bb[i]
            if not np.isfinite(dd[i]) or b is None:
                continue
            dist[i] = dd[i]
            if b[0] == "rover":
                body[i], mat[i] = b[1], "rover"
            else:
                body[i] = b[0]
                mat[i] = self._material(b[0], o[i] + dd[i] * d[i])
        return dist, body, mat

    def _material(self, body, p):
        sc = self.sim.scene_def
        if body == "floor":
            for pa in sc.patches:
                if pa.x0 <= p[0] <= pa.x1 and pa.y0 <= p[1] <= pa.y1:
                    return pa.material.name
            return sc.floor.name
        return sc.body(body).material.name

    def _cast_once(self, o, d, max_range, with_self):
        n = len(o)
        if n > self.cap:
            self._make(int(2 ** math.ceil(math.log2(n))))
        targets, names_of = self.sets[bool(with_self)]
        out_d = np.full(n, np.inf)
        out_t = np.full(n, -1, dtype=np.int32)
        out_m = np.full(n, -1, dtype=np.int32)
        for k, t in enumerate(targets):
            t.update()
            dk = np.zeros(n, dtype=np.float64)
            mk = np.zeros(n, dtype=np.int32)
            self._kernel(o, d, float(max_range), dk, mk, t)
            better = (mk >= 0) & (dk < out_d)
            out_d[better], out_t[better], out_m[better] = dk[better], k, mk[better]
        names = [None if tt < 0 else names_of[tt][mm] for tt, mm in zip(out_t, out_m)]
        out_d[out_t < 0] = np.inf
        return out_d, names


@qd.kernel
def _cast_many(starts: qd.types.ndarray(ndim=2), dirs: qd.types.ndarray(ndim=2), max_range: float,
               out_d: qd.types.ndarray(ndim=1), out_m: qd.types.ndarray(ndim=1), target: qd.template()):
    """Each ray i in query slot i: Genesis's BVH walk (RaycastTarget.cast),
    then the mesh its closest hit recorded (-1: none within max_range)."""
    for i in range(starts.shape[0]):
        target.hits.geom_idx[i] = -1
        s = qd.Vector([starts[i, 0], starts[i, 1], starts[i, 2]], dt=gs.qd_float)
        v = qd.Vector([dirs[i, 0], dirs[i, 1], dirs[i, 2]], dt=gs.qd_float)
        dist = target.cast(0, i, s, v, max_range)
        out_d[i] = dist
        out_m[i] = target.hits.geom_idx[i] if dist < max_range else -1
