# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (section 3.341): MuJoCo 4.1.0 behind R1's adapter contract
(harness/ADAPTER.md). Every setting and its documentation is in SETTINGS.md
next to this file; in short:

* 1 ms steps, Newton, elliptic cones with impratio 10, solmix "series",
  fricmix "min" (MuJoCo 4.1.0's "Tuning defaults" table); `implicitfast`,
  or `discrete` in a scene holding a flex (cloth, cable), which MuJoCo
  requires for flex elasticity;
* the motor (F2): a native `velocity` actuator per driven wheel, gain kv,
  forcerange +/- tau_max, integrated implicitly inside the step;
* P's compliance axis: "rigid" is solref (0.004, 1) on every geom; a
  compliant value gives the Rover's WHEELS (3.351 J2: the chassis stays
  rigid) impedance 0.1 and bisects their
  solref time constant until the Rover at rest sinks params.json's static
  deflection (a linear spring statically and dynamically, amendment 8),
  cached;
* friction: fricmix "min" with the Rover's geoms at BIG_MU, so a tyre's
  pair is the surface's coefficient; an object whose floor pair params.json
  overrides gets explicit <pair>s with exactly scenes.pair_friction;
* rays (E1, E7): mj_multiRay / mj_ray (RAYS = "cast"); `include_self` hits
  the Rover's visual CAD meshes (geom group 1), never its collision boxes;
* cloth: a 2D flexcomp shell; the balled sock a 3D trilinear flexcomp;
  cables: a 1D flexcomp rod (DER) with inextensible edges (F3, all native);
  kinematic bodies: mocap bodies set to scenes.kinematic_pose every step.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import quoteattr

import numpy as np

os.environ.setdefault("MUJOCO_GL", "egl")
import mujoco  # noqa: E402

import common as C  # noqa: E402
import scenes as S  # noqa: E402

HERE = Path(__file__).resolve().parent
ENGINE = "mujoco"
DT = 0.0001                   # s: F1's revision (SETTINGS.md "Revision"): the wheel servo clean at P's kv
SOLREF_RIGID = (0.004, 1.0)   # the docs' recommended 0.004-0.01 for rigid contact, >= 2 dt
SOLIMP = (0.9, 0.95, 0.001, 0.5, 2.0)   # MuJoCo's default, kept (the docs: "Keep")
# P's compliance (amendment 8, the orchestrator 2026-12-05, before any run): on a
# compliant run the Rover's geoms take impedance d0 = dw = 0.1 with their solref
# time constant bisected, so the contact is a linear spring of k = load /
# deflection statically and dynamically (MuJoCo's equilibrium d k r = (1 - d) g
# makes its dynamic stiffness (1 - d) of the static one; SETTINGS.md section 2)
SOLIMP_ROVER = (0.1, 0.1, 0.001, 0.5, 2.0)
ROVER_DAMPRATIO = 0.3         # solref's damping ratio on a compliant run (amendment 10; SETTINGS.md 2)
IMPRATIO = 10.0
ITERATIONS, TOLERANCE = 100, 1e-8        # Newton's defaults (the docs)
BIG_MU = 1e4                  # the Rover's own coefficient: fricmix "min" picks the surface's
TORSION, ROLLING = 0.005, 0.0001         # MuJoCo's geom defaults (condim 3: unused)
G_SCENE, G_ROVER_VIS, G_FLEX, G_ROVER_COL = 0, 1, 2, 3
SETTLE_CAL_S = 4.0            # s at rest for a calibration (rest within 0.1 % by 4 s; probe)
DEF_TOL = 0.02                # compliant deflection within 2 %
SOFT_TOL = 0.02               # a soft layer's sink within 2 % (ADAPTER: 30 %)
# F3's resolutions, per piece, by the common rule (SETTINGS.md section 5: the
# finest step of the ladder, down to the piece's own thickness or diameter,
# whose untimed RTF for the piece alone is >= 0.1, at or under the bounds)
CLOTH_TILE_M = {"towel": 0.04, "sock_flat": 0.015}
BALL_SPACING_M = 0.005        # the balled sock's surface points
CABLE_SEG_M = {"cord": 0.01, "charger": 0.005}
FLOOR_HALF = 15.0             # m: the floor's half extent where it is boxes (H7's patch)
_IDQ = (1.0, 0.0, 0.0, 0.0)
WHEEL_LINKS = {"left_up_wheel_link": "L0", "left_down_wheel_link": "L2",
               "right_up_wheel_link": "R0", "right_down_wheel_link": "R2"}
HEAD_LINKS = ("pt_link2", "pt_camera_link")   # move with the lens: named rover/pt_head


def _f(v) -> str:
    return " ".join(repr(float(x)) for x in v)


def _q(q) -> tuple:
    w, x, y, z = q
    n = math.sqrt(w * w + x * x + y * y + z * z)
    return (w / n, x / n, y / n, z / n)


# -- the CAD meshes (visuals and include_self rays) ------------------------------

def _rpy_mat(r, p, y):
    return C.quat_to_mat(C.rpy_to_quat(r, p, y))


def _mat_quat(R) -> tuple:
    q = np.empty(4)
    mujoco.mju_mat2Quat(q, np.asarray(R, dtype=float).reshape(9))
    return tuple(q)


def cad_visuals(P: dict) -> list[dict]:
    """The URDF's visual meshes as placed at the zero pose in the BODY frame
    (base_footprint lowered to the wheel bottoms' plane, as ADAPTER.md and
    the sensor layer's key define it): [{link, file, pos, quat, wheel}].
    A wheel mesh's pose is in its wheel body's frame (centre, axes as the
    body's), so it turns with the wheel."""
    R = P["rover"]
    urdf = C.repo_path(R["urdf"])
    root = ET.parse(urdf).getroot()
    joints = {}
    for j in root.findall("joint"):
        o = j.find("origin")
        xyz = [float(v) for v in (o.get("xyz", "0 0 0").split() if o is not None else (0, 0, 0))]
        rpy = [float(v) for v in (o.get("rpy", "0 0 0").split() if o is not None else (0, 0, 0))]
        T = np.eye(4)
        T[:3, :3], T[:3, 3] = _rpy_mat(*rpy), xyz
        joints[j.find("child").get("link")] = (j.find("parent").get("link"), T, j.get("type"))
    memo = {}

    def world(link):
        if link in memo:
            return memo[link]
        if link not in joints:
            M = np.eye(4)
        else:
            parent, T, _ = joints[link]
            M = world(parent) @ T
        memo[link] = M
        return M
    wheel_z = next(world(l)[2, 3] for l, (_, _, t) in joints.items()
                   if t == "continuous" and "wheel" in l)
    lift = R["wheel"]["radius"] - wheel_z           # 1.2 mm on this URDF
    out = []
    base = urdf.parent
    for link in root.findall("link"):
        name = link.get("name")
        for v in link.findall("visual"):
            mesh = v.find("geometry/mesh")
            if mesh is None:
                continue
            o = v.find("origin")
            xyz = [float(t) for t in (o.get("xyz", "0 0 0").split() if o is not None else (0, 0, 0))]
            rpy = [float(t) for t in (o.get("rpy", "0 0 0").split() if o is not None else (0, 0, 0))]
            Tv = np.eye(4)
            Tv[:3, :3], Tv[:3, 3] = _rpy_mat(*rpy), xyz
            M = world(name) @ Tv
            M[2, 3] += lift
            wheel = WHEEL_LINKS.get(name)
            if wheel is not None:
                centre = np.array(C.wheel_positions(P)[wheel])
                Mw = world(name).copy()
                Mw[2, 3] += lift
                pos = M[:3, 3] - Mw[:3, 3]           # the mesh about its wheel's centre
                rot = M[:3, :3]
                # the wheel body sits at params' centre; the mesh keeps the URDF's
                # offset from its own link origin, which is the URDF wheel centre
                pos = pos + (Mw[:3, 3] - centre)
            else:
                pos, rot = M[:3, 3], M[:3, :3]
            out.append({"link": name, "file": str((base / mesh.get("filename")).resolve()),
                        "pos": tuple(pos), "quat": _mat_quat(rot), "wheel": wheel})
    return out


def rover_part_of_link(link: str) -> str:
    if link in WHEEL_LINKS:
        return WHEEL_LINKS[link]
    if link in HEAD_LINKS:
        return "pt_head"
    return link


# -- the calibration cache ---------------------------------------------------------

def _cal_path(variant: str) -> Path:
    """R1's cache, or R1_MUJOCO_CALIB_DIR's (3.351's re-runs keep their own,
    so R1's committed entries are never overwritten)."""
    alt = os.environ.get("R1_MUJOCO_CALIB_DIR")
    if alt:
        return Path(alt) / f"calib-{variant}.json"
    # since 3.351 J2 the fingerprint differs from R1's: a new file, so R1's
    # committed calib-<variant>.json is never overwritten
    return C.results_dir(ENGINE) / f"calib-{variant}-j2.json"


class _cal_lock:
    """An exclusive flock beside the cache (grid workers in parallel)."""

    def __init__(self, variant):
        self.path = _cal_path(variant).with_suffix(".lock")

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, "w")
        fcntl.flock(self.f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def _solver_fp() -> str:
    """What a calibration also depends on beyond params_fingerprint (which
    covers gravity, the Rover, H2 and the variant): MuJoCo's version and this
    adapter's numerical settings. An entry made under others is not reused."""
    keep = [mujoco.__version__, DT, SOLREF_RIGID, SOLIMP, SOLIMP_ROVER, ROVER_DAMPRATIO, IMPRATIO,
            ITERATIONS, TOLERANCE, SETTLE_CAL_S,
            # 3.351 J2: the chassis rigid (a soft layer the belly touches, the
            # cushion, calibrates differently): R1's entries are not reused
            "J2 rigid chassis"]
    return hashlib.sha256(json.dumps(keep).encode()).hexdigest()[:16]


def _cal_get(P, variant, key, target):
    """A cached entry for key, only if it was made for this target under
    these settings."""
    with _cal_lock(variant):
        hit = C.cal_load(_cal_path(variant), P, None, variant).get(key)
    if hit and hit.get("solver") == _solver_fp() and abs(hit.get("target_m", -1) - target) < 1e-12:
        return hit
    return None


def _cal_put(P, variant, key, entry):
    path = _cal_path(variant)
    with _cal_lock(variant):
        t = C.cal_load(path, P, None, variant)
        t[key] = dict(entry, solver=_solver_fp())
        t["_params"] = C.params_fingerprint(P, None, variant)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(t, indent=1, sort_keys=True) + "\n")
        os.replace(tmp, path)


def _bisect(measure, target, lo, hi, tol, iters=40):
    """Log-space bisection of a time constant: a larger value sinks more.
    Returns (value, measured)."""
    best = None
    for _ in range(iters):
        mid = math.sqrt(lo * hi)
        got = measure(mid)
        if best is None or abs(got - target) < abs(best[1] - target):
            best = (mid, got)
        if abs(got - target) <= tol * target:
            return mid, got
        lo, hi = (mid, hi) if got < target else (lo, mid)
    return best


def _rest_z(P, point, scene, variant, tyre_tau, soft=None):
    """The chassis z after SETTLE_CAL_S at rest (wheels held at 0)."""
    sim = Sim(P, scene, point, variant=variant, pose=scene.start, _cal={"tyre_tau": tyre_tau,
                                                                      "soft": soft or {}})
    sim.set_wheels(0.0, 0.0)
    sim.step(int(round(SETTLE_CAL_S / sim.dt)))
    z = sim.chassis()["z"]
    sim.close()
    return z


def tyre_calibration(P, point, variant):
    """P's compliance axis: the Rover's solref time constant giving the
    static deflection params.json names, against the rigid run; cached per
    mass and centre of mass."""
    target = C.static_deflection(P, point)
    if target <= 0:
        return None
    key = f"tyre|d{SOLIMP_ROVER[0]}|{point['compliance']}|{point['mass']}|{point['com_x']}"
    hit = _cal_get(P, variant, key, target)
    if hit:
        return hit
    flat = S.build("H0", P, point, {"layout": "open"})
    z0 = _rest_z(P, point, flat, variant, None)

    def sink(tau):
        return z0 - _rest_z(P, point, flat, variant, tau)
    tau, got = _bisect(sink, target, 0.002, 2.0, DEF_TOL)
    if abs(got - target) > DEF_TOL * target:
        raise RuntimeError(f"tyre calibration did not converge: {got:.5f} m for {target:.5f} m")
    entry = {"parameter": f"solref[0] of every Rover geom (time constant, s; dampratio {ROVER_DAMPRATIO}), "
                          f"solimp {list(SOLIMP_ROVER)}",
             "value": tau, "target_m": target, "measured_m": got, "rigid_rest_z": z0}
    _cal_put(P, variant, key, entry)
    return dict(entry, solver=_solver_fp())


def soft_calibration(P, scene, body, point, variant, tyre_tau, tyre_def):
    """A soft layer's solref time constant (dampratio from params.json) for
    the asked rest sink, net of the tyres' own deflection on hard floor."""
    target = body.soft["sink_mm"] / 1000.0
    key = (f"soft|{scene.name}|{body.name}|{body.soft['sink_mm']}|{point['compliance']}|"
           f"{point['mass']}|{point['com_x']}|{tyre_tau}")
    hit = _cal_get(P, variant, key, target)
    if hit:
        return hit
    top = body.pos[2] + body.shapes[0].size[2] / 2.0
    # the Rover stood on the layer's centre (H2's shag starts there; the
    # cushion lies ahead of the start)
    lone = S.Scene(name=scene.name, case=scene.case, floor=scene.floor, bodies=(body,),
                   start=(body.pos[0], body.pos[1], 0.0), start_z=top, pairs=scene.pairs)

    def sink(tau):
        return top - _rest_z(P, point, lone, variant, tyre_tau, {body.name: tau}) - (tyre_def or 0.0)
    tau, got = _bisect(sink, target, 0.004, 5.0, SOFT_TOL)
    if abs(got - target) > 0.3 * target:
        raise RuntimeError(f"soft calibration of {body.name} did not converge: {got:.5f} m")
    entry = {"parameter": f"solref[0] of {body.name} (time constant, s; dampratio "
                          f"{body.soft['damping_ratio']}); solimp width = its thickness",
             "value": tau, "target_m": target, "measured_m": got}
    _cal_put(P, variant, key, entry)
    return dict(entry, solver=_solver_fp())


# -- the model -----------------------------------------------------------------------

def _volume(sh) -> float:
    if sh.kind == "box":
        return float(np.prod(sh.size))
    if sh.kind == "cylinder":
        return math.pi * sh.size[0] ** 2 * sh.size[1]
    if sh.kind == "capsule":
        r, L = sh.size
        return math.pi * r * r * L + 4 / 3 * math.pi * r ** 3
    if sh.kind == "sphere":
        return 4 / 3 * math.pi * sh.size[0] ** 3
    # a convex hull's volume: MuJoCo's own, at density 1
    xml = (f'<mujoco><asset><mesh name="h" vertex="{_f(np.asarray(sh.vertices).ravel())}"/></asset>'
           '<worldbody><body><freejoint/><geom type="mesh" mesh="h" density="1"/></body>'
           '</worldbody></mujoco>')
    return float(mujoco.MjModel.from_xml_string(xml).body_mass[1])


def _piece(name: str) -> str:
    """A cloth's or cable's kind from its body name: H5's and H6's names, or
    H11's numbered copies (its cables are H6's charger loop)."""
    base = name.rstrip("0123456789")
    return "charger" if base == "cable" else base


def _resample(path, seg):
    """A polyline resampled at equal arc length, every segment <= seg."""
    p = np.asarray(path, dtype=float)
    d = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
    n = max(1, int(math.ceil(d[-1] / seg - 1e-9)))
    s = np.linspace(0.0, d[-1], n + 1)
    return np.stack([np.interp(s, d, p[:, k]) for k in range(3)], axis=1)


class Sim:
    RIGID_CHASSIS = True        # 3.351 J2: only the wheels are compliant (ADAPTER.md)
    ENGINE = ENGINE
    VARIANTS = ("default",)
    COMPLIANT = True
    CAN_RENDER = True
    CAN_DEPTH = True
    RAYS = "cast"

    def __init__(self, P, scene, point, *, variant="default", pose=(0.0, 0.0, 0.0), seed=0,
                 render=False, _cal=None):
        if variant not in self.VARIANTS:
            raise ValueError(f"unknown variant {variant!r}")
        self.P, self.scene, self.point, self.variant, self.seed = P, scene, point, variant, seed
        self.dt = DT
        self.calibration = {}
        self.calibrated_sink_mm = None
        self._renderers = {}
        self._render = render
        self.has_flex = any(b.kind in ("cloth", "cable") for b in scene.bodies)
        self.integrator = "discrete" if self.has_flex else "implicitfast"
        if _cal is not None:                      # a calibration run: no recursion
            self.tyre_tau = _cal["tyre_tau"]
            soft_tau = dict(_cal["soft"])
            self.static_deflection = 0.0
        else:
            cal = tyre_calibration(P, point, variant)
            self.tyre_tau = None if cal is None else cal["value"]
            self.static_deflection = 0.0 if cal is None else float(cal["measured_m"])
            if cal is not None:
                self.calibration["tyre"] = cal
            soft_tau = {}
            if sum(b.kind == "soft" for b in scene.bodies) > 1:
                raise ValueError("one soft layer a scene (calibrated_sink_mm is one number)")
            for b in scene.bodies:
                if b.kind == "soft":
                    sc = soft_calibration(P, scene, b, point, variant, self.tyre_tau,
                                          self.static_deflection)
                    soft_tau[b.name] = sc["value"]
                    self.calibration[f"soft:{b.name}"] = sc
                    self.calibrated_sink_mm = 1000.0 * sc["measured_m"]
        self.soft_tau = soft_tau
        self._deform = {}
        self._slopes = None
        self._drop = None
        xml = self._mjcf(pose)
        self.xml = xml
        self.spec = mujoco.MjSpec.from_string(xml)
        self.m = self.spec.compile()
        ext = self.m.stat.extent                # MuJoCo's clip planes are relative to it
        self.m.vis.map.znear, self.m.vis.map.zfar = 0.001 / ext, 200.0 / ext   # 1 mm, 200 m
        self.d = mujoco.MjData(self.m)
        mujoco.mj_forward(self.m, self.d)
        self._index()

    # -- MJCF ----------------------------------------------------------------------

    def _solref_rover(self):
        return SOLREF_RIGID if self.tyre_tau is None else (self.tyre_tau, ROVER_DAMPRATIO)

    def _mjcf(self, pose) -> str:
        P, sc, pt = self.P, self.scene, self.point
        R = P["rover"]
        mm = C.mass_model(P, pt)
        self._geom_meta = {}           # geom name -> (body label, material, part, rigid, kind)
        self._world_sol = {}           # a soft world geom's (solref, solimp), for explicit pairs
        self._mats = {}
        out = []
        a = out.append
        a('<mujoco model="r1">')
        a('<compiler angle="radian" inertiafromgeom="auto" autolimits="true"/>')
        a(f'<option timestep="{DT}" integrator="{self.integrator}" cone="elliptic" '
          f'impratio="{IMPRATIO}" solver="Newton" iterations="{ITERATIONS}" tolerance="{TOLERANCE}" '
          f'solmix="series" fricmix="min" gravity="0 0 {-P["gravity"]}"/>')
        a('<size memory="200M"/>')
        rw, rh = P["render"]["width"], P["render"]["height"]
        a(f'<visual><global offwidth="{max(rw, 1280)}" offheight="{max(rh, 960)}" '
          f'fovy="{P["render"]["fovy_deg"]}"/><map/>'
          '<quality shadowsize="2048"/><headlight ambient="0.35 0.35 0.35" diffuse="0.5 0.5 0.5"/>'
          '</visual>')
        a('<asset>')
        for v in cad_visuals(P):
            a(f'<mesh name="m_{v["link"]}" file={quoteattr(v["file"])}/>')
        convex_assets = []
        for b in sc.bodies:
            for i, sh in enumerate(b.shapes):
                if sh.kind == "convex":
                    nm = f"cv_{b.name}_{i}"
                    convex_assets.append(nm)
                    a(f'<mesh name="{nm}" vertex="{_f(np.asarray(sh.vertices).ravel())}"/>')
        mats = {sc.floor.name: sc.floor}
        for b in sc.bodies:
            mats[b.material.name] = b.material
        for p in sc.patches:
            mats[p.material.name] = p.material
        for name, mt in mats.items():
            a(f'<material name="mat_{name}" rgba="{_f(mt.rgba)}" emission="{mt.emissive}" '
              f'specular="{0.2 + 0.6 * mt.gloss:.3f}" shininess="{0.1 + 0.8 * mt.gloss:.3f}" '
              f'reflectance="{0.3 * mt.gloss:.3f}"/>')
        a('<material name="mat_rover" rgba="0.80 0.82 0.84 1"/>')
        a('<material name="mat_tyre" rgba="0.12 0.12 0.13 1"/>')
        a('</asset>')
        a('<default>')
        a(f'<geom solref="{_f(SOLREF_RIGID)}" solimp="{_f(SOLIMP)}" condim="3"/>')
        a('</default>')
        a('<worldbody>')
        for i, li in enumerate(sc.lights):
            a(f'<light name="scene_light{i}" pos="{_f(li.pos)}" dir="0 0 -1" directional="false" '
              f'diffuse="{_f([0.6 * li.intensity] * 3)}" castshadow="false"/>')
        if not sc.lights:
            a('<light name="key" pos="0.5 -1.0 3.0" dir="0 0.3 -1" diffuse="0.7 0.7 0.7" castshadow="true"/>')
        # the floor
        world_geoms = []
        if sc.patches:
            self._floor_boxes(sc, a, world_geoms)
        else:
            a(self._geom("floor", "floor", sc.floor, "plane", size=(0, 0, 0.05), pos=(0, 0, 0),
                         group=G_SCENE, contype=2, conaffinity=3, world=True))
            world_geoms.append(("floor", sc.floor))
        # static and soft bodies (the world body), then free and kinematic bodies
        for b in sc.bodies:
            if b.kind in ("static", "soft"):
                for i, sh in enumerate(b.shapes):
                    gname = f"{b.name}:{i}"
                    pos, quat = self._compose(b.pos, b.quat, sh.pos, sh.quat)
                    extra = {}
                    if b.kind == "soft":
                        tau = self.soft_tau.get(b.name)
                        zeta = b.soft["damping_ratio"]
                        if tau is not None:
                            extra["solref"] = (tau, zeta)
                            extra["solimp"] = (SOLIMP[0], SOLIMP[1], b.soft["thickness"],
                                               SOLIMP[3], SOLIMP[4])
                    a(self._shape_geom(gname, b, sh, i, pos, quat, contype=2, conaffinity=3,
                                       world=True, soft=b.kind == "soft", **extra))
                    world_geoms.append((gname, b.material))
                    if extra:
                        self._world_sol[gname] = (extra["solref"], extra["solimp"])
        pair_lines = []
        exclude_lines = []
        for b in sc.bodies:
            if b.kind == "free":
                self._free_body(b, a, world_geoms, pair_lines, exclude_lines)
            elif b.kind == "kinematic":
                kp = S.kinematic_pose(b, 0.0)
                a(f'<body name="{b.name}" mocap="true" pos="{_f(kp[0])}" quat="{_f(_q(kp[1]))}">')
                for i, sh in enumerate(b.shapes):
                    a(self._shape_geom(f"{b.name}:{i}", b, sh, i, sh.pos, sh.quat,
                                       contype=2, conaffinity=1))
                a('</body>')
        # cloth and cables
        for b in sc.bodies:
            if b.kind == "cloth":
                self._cloth(b, a)
            elif b.kind == "cable":
                self._cable(b, a)
        # the Rover
        self._rover(a, pose, mm)
        a('</worldbody>')
        if pair_lines or exclude_lines:
            a('<contact>')
            out.extend(exclude_lines)
            out.extend(pair_lines)
            a('</contact>')
        a('<actuator>')
        for n in C.driven_wheels(pt):
            a(f'<velocity name="motor_{n}" joint="wheel_{n}" kv="{pt["kv"]}" '
              f'forcerange="{-pt["tau_max"]} {pt["tau_max"]}"/>')
        a('</actuator>')
        a('<sensor>')
        a('<accelerometer name="imu_acc" site="imu"/><gyro name="imu_gyro" site="imu"/>')
        a('</sensor>')
        a('</mujoco>')
        return "\n".join(out)

    @staticmethod
    def _compose(bpos, bquat, spos, squat):
        Rb = C.quat_to_mat(bquat)
        pos = np.asarray(bpos) + Rb @ np.asarray(spos)
        q = np.empty(4)
        mujoco.mju_mulQuat(q, np.asarray(_q(bquat), float), np.asarray(_q(squat), float))
        return tuple(pos), tuple(q)

    def _geom(self, gname, label, mat, gtype, *, size, pos, quat=_IDQ, group, contype, conaffinity,
              world=False, mesh=None, friction=None, part=None, rigid=True, density=None,
              solref=None, solimp=None, kind="scene"):
        fr = mat.friction if friction is None else friction
        self._geom_meta[gname] = {"label": label, "material": mat.name if mat else "rover",
                                  "part": part or gname, "rigid": rigid, "kind": kind}
        attrs = [f'name="{gname}"', f'type="{gtype}"', f'pos="{_f(pos)}"', f'quat="{_f(_q(quat))}"',
                 f'group="{group}"', f'contype="{contype}"', f'conaffinity="{conaffinity}"',
                 f'friction="{fr} {TORSION} {ROLLING}"']
        if mesh:
            attrs.append(f'mesh="{mesh}"')
        else:
            attrs.append(f'size="{_f(size)}"')
        if mat is not None:
            attrs.append(f'material="mat_{mat.name}"')
        if density is not None:
            attrs.append(f'density="{density!r}"')
        if solref is not None:
            attrs.append(f'solref="{_f(solref)}"')
        if solimp is not None:
            attrs.append(f'solimp="{_f(solimp)}"')
        return "<geom " + " ".join(attrs) + "/>"

    def _shape_geom(self, gname, b, sh, i, pos, quat, *, contype, conaffinity, world=False,
                    soft=False, density=None, solref=None, solimp=None):
        if sh.kind == "box":
            gtype, size = "box", tuple(s / 2.0 for s in sh.size)
        elif sh.kind == "cylinder":
            gtype, size = "cylinder", (sh.size[0], sh.size[1] / 2.0)
        elif sh.kind == "capsule":
            gtype, size = "capsule", (sh.size[0], sh.size[1] / 2.0)
        elif sh.kind == "sphere":
            gtype, size = "sphere", (sh.size[0],)
        elif sh.kind == "convex":
            return self._geom(gname, b.name, b.material, "mesh", size=(), pos=pos, quat=quat,
                              group=G_SCENE, contype=contype, conaffinity=conaffinity,
                              mesh=f"cv_{b.name}_{i}", part=f"{b.name}:{i}", rigid=not soft,
                              density=density, solref=solref, solimp=solimp)
        else:
            raise ValueError(sh.kind)
        return self._geom(gname, b.name, b.material, gtype, size=size, pos=pos, quat=quat,
                          group=G_SCENE, contype=contype, conaffinity=conaffinity,
                          part=f"{b.name}:{i}", rigid=not soft, density=density,
                          solref=solref, solimp=solimp)

    def _floor_boxes(self, sc, a, world_geoms):
        """H7's patch: the floor as boxes (top at z = 0) around the patch, and
        the patch a box of its own material, so no step is introduced."""
        th = 0.1
        F = FLOOR_HALF
        for k, p in enumerate(sc.patches):
            x0, x1, y0, y1 = p.x0, p.x1, p.y0, p.y1
            pieces = [("floor_s", sc.floor, (-F, F, -F, y0)), ("floor_n", sc.floor, (-F, F, y1, F)),
                      ("floor_w", sc.floor, (-F, x0, y0, y1)), ("floor_e", sc.floor, (x1, F, y0, y1)),
                      (f"patch{k}", p.material, (x0, x1, y0, y1))]
            for nm, mt, (a0, a1, b0, b1) in pieces:
                label = "floor"            # the patch is floor, of its own material
                a(self._geom(nm, label, mt, "box", size=((a1 - a0) / 2, (b1 - b0) / 2, th / 2),
                             pos=((a0 + a1) / 2, (b0 + b1) / 2, -th / 2), group=G_SCENE,
                             contype=2, conaffinity=3, world=True))
                world_geoms.append((nm, mt))
            break                       # one patch per scene (H7)

    def _free_body(self, b, a, world_geoms, pair_lines, exclude_lines):
        vol = sum(_volume(sh) for sh in b.shapes)
        dens = b.mass / vol
        a(f'<body name="{b.name}" pos="{_f(b.pos)}" quat="{_f(_q(b.quat))}">')
        a(f'<freejoint name="{b.name}_root"/>')
        names = []
        for i, sh in enumerate(b.shapes):
            gname = f"{b.name}:{i}"
            names.append(gname)
            a(self._shape_geom(gname, b, sh, i, sh.pos, sh.quat, contype=2, conaffinity=3,
                               density=dens))
        a('</body>')
        # objects whose pair with a world surface params.json overrides: explicit
        # pairs with exactly scenes.pair_friction against every world geom
        if any(f"{'|'.join(sorted((b.material.name, wm.name)))}" in self.scene.pairs
               for _, wm in world_geoms):
            exclude_lines.append(f'<exclude body1="world" body2="{b.name}"/>')
            for g in names:
                for wg, wm in world_geoms:
                    mu = S.pair_friction(self.scene, b.material, wm)
                    # a soft layer keeps its own calibrated softness (series
                    # mixing lets the softer surface dominate)
                    sref, simp = self._world_sol.get(wg, (SOLREF_RIGID, SOLIMP))
                    pair_lines.append(
                        f'<pair geom1="{g}" geom2="{wg}" condim="3" '
                        f'friction="{mu} {mu} {TORSION} {ROLLING} {ROLLING}" '
                        f'solref="{_f(sref)}" solimp="{_f(simp)}"/>')

    def _cloth(self, b, a):
        """F3: native cloth. A sheet is a 2D flexcomp grid (a shell); a balled
        sock is a 3D trilinear flexcomp sphere."""
        dm = b.deform
        mt = b.material
        self._geom_meta[f"flex:{b.name}"] = {"label": b.name, "material": mt.name,
                                             "part": b.name, "rigid": False, "kind": "cloth"}
        if dm["form"] == "ball":
            r = b.shapes[0].size[0]
            n = max(1, int(math.ceil(2 * r / BALL_SPACING_M - 1e-9)))
            res = 2 * r / n
            E = dm["stretch_stiffness"] / (2 * r)
            a(f'<flexcomp name="{b.name}" type="ellipsoid" dim="3" dof="trilinear" '
              f'count="{n + 1} {n + 1} {n + 1}" spacing="{res} {res} {res}" '
              f'pos="{_f(b.pos)}" scale="1 1 1" mass="{b.mass}" radius="0.001" '
              f'rgba="{_f(mt.rgba)}" group="{G_FLEX}">')
            a(f'<contact condim="3" selfcollide="none" contype="2" conaffinity="3" '
              f'friction="{mt.friction} {TORSION} {ROLLING}" solref="{_f(SOLREF_RIGID)}" '
              f'solimp="{_f(SOLIMP)}"/>')
            a(f'<elasticity young="{E}" poisson="0.3" damping="{dm["damping"]}"/>')
            a('</flexcomp>')
            self._deform[b.name] = {"model": "MuJoCo flexcomp 3D trilinear ellipsoid (native)",
                                    "resolution": res}
            return
        lx, ly, t = b.shapes[0].size
        tile = CLOTH_TILE_M[_piece(b.name)]
        nx = max(2, int(math.ceil(lx / tile - 1e-9)) + 1)
        ny = max(2, int(math.ceil(ly / tile - 1e-9)) + 1)
        sx, sy = lx / (nx - 1), ly / (ny - 1)
        # the shell's elastic thickness te and modulus E meet both placeholders:
        # membrane E te = stretch_stiffness, bending E te^3 / 12 (1 - nu^2) = bend
        nu = 0.3
        ks, kb = dm["stretch_stiffness"], dm["bend_stiffness"]
        te = math.sqrt(12 * (1 - nu * nu) * kb / ks)
        E = ks / te
        a(f'<flexcomp name="{b.name}" type="grid" dim="2" count="{nx} {ny} 1" '
          f'spacing="{sx} {sy} 0.01" pos="{_f(b.pos)}" quat="{_f(_q(b.quat))}" mass="{b.mass}" '
          f'radius="{t / 2}" rgba="{_f(mt.rgba)}" group="{G_FLEX}">')
        a(f'<contact condim="3" selfcollide="none" contype="2" conaffinity="3" '
          f'friction="{mt.friction} {TORSION} {ROLLING}" solref="{_f(SOLREF_RIGID)}" '
          f'solimp="{_f(SOLIMP)}"/>')
        a(f'<elasticity young="{E}" poisson="{nu}" thickness="{te}" damping="{dm["damping"]}" '
          'elastic2d="both"/>')
        a('</flexcomp>')
        self._deform[b.name] = {"model": "MuJoCo flexcomp 2D shell (native)",
                                "resolution": max(sx, sy)}

    def _cable(self, b, a):
        """F3: a native rod, a 1D flexcomp (discrete elastic rod) with
        inextensible edges, along the path resampled at CABLE_SEG_M."""
        dm = b.deform
        mt = b.material
        self._geom_meta[f"flex:{b.name}"] = {"label": b.name, "material": mt.name,
                                             "part": b.name, "rigid": True, "kind": "cable"}
        pts = _resample(dm["path"], CABLE_SEG_M[_piece(b.name)])
        seg = float(np.max(np.linalg.norm(np.diff(pts, axis=0), axis=1)))
        r = dm["diameter"] / 2.0
        I = math.pi * r ** 4 / 4.0
        E = dm["bend_stiffness"] / I
        G = dm["twist_stiffness"] / (2 * I)
        elem = " ".join(f"{i} {i + 1}" for i in range(len(pts) - 1))
        a(f'<flexcomp name="{b.name}" type="direct" dim="1" point="{_f(pts.ravel())}" '
          f'element="{elem}" mass="{b.mass}" radius="{r}" rgba="{_f(mt.rgba)}" group="{G_FLEX}">')
        a(f'<contact condim="3" selfcollide="none" contype="2" conaffinity="3" '
          f'friction="{mt.friction} {TORSION} {ROLLING}" solref="{_f(SOLREF_RIGID)}" '
          f'solimp="{_f(SOLIMP)}"/>')
        a('<edge equality="true"/>')
        a(f'<elasticity young="{E}" shear="{G}" section="circle" damping="{dm["damping"]}"/>')
        a('</flexcomp>')
        self._deform[b.name] = {"model": "MuJoCo flexcomp 1D rod (discrete elastic rod, native)",
                                "resolution": seg}

    def _rover(self, a, pose, mm):
        P, pt = self.P, self.point
        R = P["rover"]
        x, y, yaw = pose
        z = self.scene.start_z
        ch = mm["chassis"]
        sr = self._solref_rover()
        si = SOLIMP_ROVER if (self.tyre_tau is not None and SOLIMP_ROVER) else None
        a(f'<body name="chassis" pos="{_f((x, y, z))}" quat="{_f(_q(C.rpy_to_quat(0, 0, yaw)))}">')
        a('<freejoint name="root"/>')
        a(f'<inertial pos="{_f(ch["com"])}" mass="{ch["mass"]}" diaginertia="{_f(ch["inertia"])}"/>')
        # 3.351 J2: the chassis is rigid on every point (the tyre is the
        # Rover's only compliance): its shapes keep the default class's rigid
        # solref/solimp; only the wheels take the compliant mapping
        for c in R["collision"]:
            nm = c["name"]
            if c["type"] == "box":
                lo, hi = np.array(c["min"]), np.array(c["max"])
                a(self._geom(f"rover/{nm}", f"rover/{nm}", None, "box", size=tuple((hi - lo) / 2),
                             pos=tuple((hi + lo) / 2), group=G_ROVER_COL, contype=1, conaffinity=0,
                             friction=BIG_MU, part=nm, kind="rover", density=0))
            elif c["type"] == "cylinder":
                a(self._geom(f"rover/{nm}", f"rover/{nm}", None, "cylinder",
                             size=(c["radius"], c["length"] / 2), pos=tuple(c["centre"]),
                             group=G_ROVER_COL, contype=1, conaffinity=0, friction=BIG_MU,
                             part=nm, kind="rover", density=0))
            else:
                raise ValueError(c["type"])
        vis = cad_visuals(P)
        for v in vis:
            if v["wheel"] is None:
                part = rover_part_of_link(v["link"])
                a(f'<geom name="vis/{v["link"]}" type="mesh" mesh="m_{v["link"]}" pos="{_f(v["pos"])}" '
                  f'quat="{_f(v["quat"])}" group="{G_ROVER_VIS}" contype="0" conaffinity="0" '
                  f'density="0" material="mat_rover"/>')
                self._geom_meta[f"vis/{v['link']}"] = {"label": f"rover/{part}", "material": "rover",
                                                       "part": part, "rigid": True, "kind": "vis"}
        a(f'<site name="imu" pos="{_f(R["imu"]["pos"])}" size="0.004"/>')
        w = R["wheel"]
        axis_q = _q(C.rpy_to_quat(math.pi / 2, 0, 0))      # a cylinder's z along body y
        for n, (wx, wy, wz) in C.wheel_positions(P).items():
            wm = mm["wheels"][n]
            a(f'<body name="wheel_{n}" pos="{_f((wx, wy, wz))}">')
            damp = 0.0 if n in C.driven_wheels(pt) else w["free_damping"]
            # amendment 12: a driven wheel's joint carries the motor's reflected
            # inertia (common.mass_model's per-wheel armature; 0 when undriven)
            a(f'<joint name="wheel_{n}" type="hinge" axis="0 1 0" damping="{damp}" '
              f'armature="{wm["armature"]}"/>')
            a(f'<inertial pos="0 0 0" mass="{wm["mass"]}" '
              f'diaginertia="{_f((wm["inertia_radial"], wm["inertia_spin"], wm["inertia_radial"]))}"/>')
            a(self._geom(f"rover/{n}", f"rover/{n}", None, "cylinder",
                         size=(w["radius"], w["width"] / 2), pos=(0, 0, 0), quat=axis_q,
                         group=G_ROVER_COL, contype=1, conaffinity=0, friction=BIG_MU, part=n,
                         kind="rover", solref=sr, solimp=si, density=0))
            mesh = [v for v in vis if v["wheel"] == n]
            if mesh:
                v = mesh[0]
                a(f'<geom name="vis/{n}" type="mesh" mesh="m_{v["link"]}" pos="{_f(v["pos"])}" '
                  f'quat="{_f(v["quat"])}" group="{G_ROVER_VIS}" contype="0" conaffinity="0" '
                  f'density="0" material="mat_tyre"/>')
            else:                       # the middle pair: no mesh in the URDF
                a(f'<geom name="vis/{n}" type="cylinder" size="{w["radius"]} {w["width"] / 2}" '
                  f'quat="{_f(axis_q)}" group="{G_ROVER_VIS}" contype="0" conaffinity="0" '
                  f'density="0" material="mat_tyre"/>')
            self._geom_meta[f"vis/{n}"] = {"label": f"rover/{n}", "material": "rover", "part": n,
                                           "rigid": True, "kind": "vis"}
            a('</body>')
        a('</body>')

    # -- indices -------------------------------------------------------------------

    def _index(self):
        m = self.m
        self._gmeta = []
        for g in range(m.ngeom):
            self._gmeta.append(self._geom_meta.get(m.geom(g).name))
        self._ray_label = np.array([("" if gm is None else gm["label"]) for gm in self._gmeta]
                                   + [""], dtype=object)
        self._ray_mat = np.array([("" if gm is None else gm["material"]) for gm in self._gmeta]
                                 + [""], dtype=object)
        self.chassis_id = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "chassis")
        root = m.joint("root").id
        self._root_q, self._root_v = m.jnt_qposadr[root], m.jnt_dofadr[root]
        self._stale = False
        self.wheel_jnt = {n: m.joint(f"wheel_{n}").id for n in C.WHEELS}
        self.wheel_qadr = {n: m.jnt_qposadr[j] for n, j in self.wheel_jnt.items()}
        self.wheel_vadr = {n: m.jnt_dofadr[j] for n, j in self.wheel_jnt.items()}
        self.wheel_geom = {n: m.geom(f"rover/{n}").id for n in C.WHEELS}
        self.act = {n: m.actuator(f"motor_{n}").id for n in C.driven_wheels(self.point)}
        self.driven = set(C.driven_wheels(self.point))
        self.left = [self.act[n] for n in self.act if n[0] == "L"]
        self.right = [self.act[n] for n in self.act if n[0] == "R"]
        self.mocap = []
        for b in self.scene.bodies:
            if b.kind == "kinematic":
                bid = m.body(b.name).id
                self.mocap.append((b, m.body_mocapid[bid]))
        self.flex_ids = {}
        for b in self.scene.bodies:
            if b.kind in ("cloth", "cable"):
                self.flex_ids[b.name] = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_FLEX, b.name)
        self.flex_label = {fid: name for name, fid in self.flex_ids.items()}
        self.state_spec = mujoco.mjtState.mjSTATE_FULLPHYSICS
        self._state = np.empty(mujoco.mj_stateSize(m, self.state_spec))
        self._cf = np.zeros(6)
        self._grp_scene = np.array([1, 0, 1, 0, 0, 0], dtype=np.uint8)
        self._grp_self = np.array([1, 1, 1, 0, 0, 0], dtype=np.uint8)

    # -- the interface ---------------------------------------------------------------

    @property
    def time(self) -> float:
        return float(self.d.time)

    def set_wheels(self, w_left, w_right):
        for i in self.left:
            self.d.ctrl[i] = w_left
        for i in self.right:
            self.d.ctrl[i] = w_right

    def step(self, n=1):
        m, d = self.m, self.d
        for _ in range(int(n)):
            for b, mid in self.mocap:
                pos, quat, _, _ = S.kinematic_pose(b, d.time)
                d.mocap_pos[mid] = pos
                d.mocap_quat[mid] = _q(quat)
            mujoco.mj_step(m, d)
        self._stale = True

    def _fresh(self):
        """mj_step leaves the Cartesian quantities (xpos, geom poses, flex
        vertices) from its start, before it integrates; recompute them from
        the current qpos for poses and rays. Pure: mj_step recomputes them
        anyway, so the trajectory does not depend on it. Mocap bodies are put
        where the next step will put them (kinematic_pose at d.time)."""
        if not self._stale:
            return
        m, d = self.m, self.d
        for b, mid in self.mocap:
            pos, quat, _, _ = S.kinematic_pose(b, d.time)
            d.mocap_pos[mid] = pos
            d.mocap_quat[mid] = _q(quat)
        mujoco.mj_kinematics(m, d)
        if self.flex_ids:
            mujoco.mj_flex(m, d)
        self._stale = False

    def chassis(self) -> dict:
        """The body-frame origin's state now, from the free joint: qpos is the
        origin and orientation, qvel[0:3] the origin's velocity in the world,
        qvel[3:6] the angular velocity in the body frame."""
        d = self.d
        a, v = self._root_q, self._root_v
        p = d.qpos[a:a + 3]
        q = tuple(float(x) for x in d.qpos[a + 3:a + 7])
        roll, pitch, yaw = C.quat_to_rpy(q)
        w = C.quat_to_mat(q) @ np.asarray(d.qvel[v + 3:v + 6])
        return {"x": float(p[0]), "y": float(p[1]), "z": float(p[2]), "roll": roll, "pitch": pitch,
                "yaw": yaw, "quat": q, "vx": float(d.qvel[v]), "vy": float(d.qvel[v + 1]),
                "vz": float(d.qvel[v + 2]), "wx": float(w[0]), "wy": float(w[1]), "wz": float(w[2])}

    def _normals(self) -> dict:
        out = {n: 0.0 for n in C.WHEELS}
        gid = {g: n for n, g in self.wheel_geom.items()}
        d = self.d
        for k in range(d.ncon):
            c = d.contact[k]
            for g in (c.geom[0], c.geom[1]):
                if g in gid:
                    mujoco.mj_contactForce(self.m, d, k, self._cf)
                    out[gid[g]] += float(self._cf[0])
        return out

    def wheels(self) -> dict:
        d = self.d
        normals = self._normals()
        out = {}
        for n in C.WHEELS:
            tq = float(d.actuator_force[self.act[n]]) if n in self.act else 0.0
            out[n] = {"angle": float(d.qpos[self.wheel_qadr[n]]),
                      "speed": float(d.qvel[self.wheel_vadr[n]]),
                      "torque": tq, "normal": normals[n], "driven": n in self.driven}
        return out

    def imu(self) -> dict:
        d = self.d
        acc = d.sensor("imu_acc").data
        gyr = d.sensor("imu_gyro").data
        return {"acc": tuple(float(v) for v in acc), "gyro": tuple(float(v) for v in gyr)}

    def _side(self, k, side):
        """(label, part, material, rigid, kind) of one side of contact k."""
        c = self.d.contact[k]
        g = c.geom[side]
        if g >= 0:
            gm = self._gmeta[g]
            if gm is None:
                return ("?", "?", "", True, "?")
            return (gm["label"], gm["part"], gm["material"], gm["rigid"], gm["kind"])
        f = c.flex[side]
        name = self.flex_label.get(f, "?")
        gm = self._geom_meta.get(f"flex:{name}", {})
        return (name, f"{name}:{c.elem[side] if c.elem[side] >= 0 else c.vert[side]}",
                gm.get("material", ""), gm.get("rigid", False), gm.get("kind", "cloth"))

    def contacts(self) -> list:
        d = self.d
        out = []
        for k in range(d.ncon):
            c = d.contact[k]
            s0, s1 = self._side(k, 0), self._side(k, 1)
            if s0[4] == "rover":
                a_, b_, sign = s0, s1, -1.0      # frame normal points geom1 -> geom2
            elif s1[4] == "rover":
                a_, b_, sign = s1, s0, 1.0
            else:
                continue
            mujoco.mj_contactForce(self.m, d, k, self._cf)
            nrm = sign * np.asarray(c.frame[:3])
            soft = b_[4] == "cloth" or not b_[3]       # a soft layer or a cloth
            out.append({"a": a_[0], "b": b_[0],
                        "a_part": a_[1], "b_part": b_[1], "pos": tuple(float(v) for v in c.pos),
                        "normal": tuple(float(v) for v in nrm), "depth": float(-c.dist),
                        "force": float(self._cf[0]), "rigid": not soft})
        return out

    def max_penetration(self) -> float:
        d = self.d
        best = 0.0
        for k in range(d.ncon):
            s0, s1 = self._side(k, 0), self._side(k, 1)
            if not (s0[3] and s1[3]):
                continue
            best = max(best, float(-d.contact[k].dist))
        return best

    def body(self, name) -> dict:
        self._fresh()
        i = self.m.body(name).id
        p = self.d.xpos[i]
        q = tuple(float(v) for v in self.d.xquat[i])
        r, pi, y = C.quat_to_rpy(q)
        return {"x": float(p[0]), "y": float(p[1]), "z": float(p[2]), "roll": r, "pitch": pi,
                "yaw": y, "quat": q}

    def points(self, name):
        self._fresh()
        f = self.flex_ids[name]
        a0, n = self.m.flex_vertadr[f], self.m.flex_vertnum[f]
        return np.array(self.d.flexvert_xpos[a0:a0 + n])

    def contact_slopes(self) -> dict:
        """Amendment 8: one wheel's quasi-static floor-contact slope dF/dx at 1x
        and 4x its weight share, {"1x", "4x"} in N/m. Measured on fresh probe
        Sims (this run is not touched): the Rover parked on H0's flat floor at
        this point, gravity scaled to 0.9/1.1 and 3.6/4.4 of g, SETTLE_CAL_S at
        rest each; the slope is the six wheels' summed normal-force change over
        six times the change in their mean floor-contact depth (the chassis is
        level and rigid, so every wheel's depth moves alike)."""
        if self._slopes is None:
            flat = S.build("H0", self.P, self.point, {"layout": "open"})

            def at(scale):
                sim = Sim(self.P, flat, self.point, variant=self.variant, pose=flat.start,
                          _cal={"tyre_tau": self.tyre_tau, "soft": {}})
                sim.m.opt.gravity[2] *= scale
                sim.set_wheels(0.0, 0.0)
                sim.step(int(round(SETTLE_CAL_S / sim.dt)))
                F, depth, touching = 0.0, [], set()
                for c in sim.contacts():      # a lying cylinder meets a plane at 2 points
                    w = c["a"][len("rover/"):]
                    if c["b"] == "floor" and w in C.WHEELS:
                        F += c["force"]
                        depth.append(c["depth"])
                        touching.add(w)
                sim.close()
                if touching != set(C.WHEELS):
                    raise RuntimeError(f"contact_slopes: wheels {sorted(touching)} on the floor "
                                       f"at {scale} g, wanted all six")
                return F, float(np.mean(depth))
            out = {}
            for key, (lo, hi) in (("1x", (0.9, 1.1)), ("4x", (3.6, 4.4))):
                (f0, x0), (f1, x1) = at(lo), at(hi)
                out[key] = (f1 - f0) / (len(C.WHEELS) * (x1 - x0))
            self._slopes = out
        return dict(self._slopes)

    def drop_peak(self) -> dict:
        """Amendment 10: the Rover dropped level from params' drop_gap of
        wheel-to-floor gap onto H0's flat floor at this point's mass and com_x
        (a fresh probe Sim; this run is not touched). Returns the deepest single
        wheel's FIRST peak contact depth (m) against the floor, the wheel, the
        time of that peak from release and the settling time (unscored: when
        the chassis' vertical speed stays under 1 mm/s for 0.1 s), sampled
        every step."""
        if self._drop is None:
            flat = S.build("H0", self.P, self.point, {"layout": "open"})
            gap = self.P["compliance_check"]["drop_gap"]
            sc = S.Scene(name=flat.name, case=flat.case, floor=flat.floor, bodies=(),
                         start=flat.start, start_z=gap, pairs=flat.pairs)
            sim = Sim(self.P, sc, self.point, variant=self.variant, pose=sc.start,
                      _cal={"tyre_tau": self.tyre_tau, "soft": {}})
            sim.set_wheels(0.0, 0.0)
            first = {}                     # wheel -> (peak depth, its time) once it falls back
            best = {n: (0.0, 0.0) for n in C.WHEELS}
            quiet_since, settle_t = None, None
            n = int(round(1.5 / sim.dt))
            for _ in range(n):
                sim.step(1)
                depth = {w: 0.0 for w in C.WHEELS}
                for c in sim.contacts():
                    w = c["a"][len("rover/"):]
                    if c["b"] == "floor" and w in depth:
                        depth[w] = max(depth[w], c["depth"])
                for w in C.WHEELS:
                    if w in first:
                        continue
                    if depth[w] >= best[w][0]:
                        best[w] = (depth[w], sim.time)
                    elif best[w][0] > 0.0 and depth[w] < best[w][0] - 1e-7:
                        first[w] = best[w]
                if abs(sim.chassis()["vz"]) < 1e-3:
                    quiet_since = sim.time if quiet_since is None else quiet_since
                    if settle_t is None and sim.time - quiet_since >= 0.1:
                        settle_t = quiet_since
                else:
                    quiet_since = None
            sim.close()
            for w in C.WHEELS:
                first.setdefault(w, best[w])
            wheel = max(first, key=lambda w: first[w][0])
            self._drop = {"p": float(first[wheel][0]), "wheel": wheel,
                          "peak_t": float(first[wheel][1]),
                          "settle_t": None if settle_t is None else float(settle_t)}
        return dict(self._drop)

    def deform_info(self, name) -> dict:
        return dict(self._deform[name])

    def cast_rays(self, origins, dirs, max_range, include_self=False):
        o = np.asarray(origins, dtype=float).reshape(-1, 3)
        v = np.asarray(dirs, dtype=float).reshape(-1, 3)
        n = len(o)
        v = v / np.linalg.norm(v, axis=1, keepdims=True)
        dist = np.full(n, np.inf)
        gid = np.full(n, -1, dtype=np.int32)
        fid = np.full(n, -1, dtype=np.int32)
        grp = self._grp_self if include_self else self._grp_scene
        self._fresh()
        m, d = self.m, self.d
        if n == 0:
            return dist, np.array([], dtype=object), np.array([], dtype=object)
        uniq, inv = np.unique(o, axis=0, return_inverse=True)
        inv = inv.reshape(-1)
        shells: dict = {}                  # each cloth shell's faces, once this call
        for k, org in enumerate(uniq):
            idx = np.nonzero(inv == k)[0]
            vec = np.ascontiguousarray(v[idx]).reshape(-1)
            gg = np.full(len(idx), -1, dtype=np.int32)
            dd = np.full(len(idx), -1.0)
            mujoco.mj_multiRay(m, d, np.ascontiguousarray(org), vec, grp, 1, -1, gg, dd, None,
                               len(idx), float(max_range))
            dd = np.where(dd < 0, np.inf, dd)
            dist[idx], gid[idx] = dd, gg
            # cloth and cables: mj_multiRay casts against geoms only, so each
            # flex is cast with mj_rayFlex, for the rays that reach its box
            for f in self.flex_ids.values():
                for j in self._near_flex(f, org, v[idx], np.minimum(dd, max_range)):
                    if f not in shells:
                        shells[f] = self._shell_faces(f)
                    faces = shells[f]
                    ray = idx[j]
                    t = mujoco.mj_rayFlex(m, d, 0, 1, 1, 1, 0, f, org, v[ray], None, None)
                    t = self._face_lift(faces, org, v[ray], t)
                    if 0 <= t < dist[ray]:
                        dist[ray], gid[ray], fid[ray] = t, -1, f
        dist[dist > max_range] = np.inf
        hit = np.isfinite(dist)
        body = self._ray_label[np.where(hit, gid, -1)].astype(object)
        mat = self._ray_mat[np.where(hit, gid, -1)].astype(object)
        for name, f in self.flex_ids.items():
            on = hit & (fid == f)
            body[on] = name
            mat[on] = self._geom_meta[f"flex:{name}"]["material"]
        return dist, body, mat

    def _shell_faces(self, f):
        """A cloth shell's faces now: (corner a, edges b - a and c - a, unit
        normal, radius), degenerate (collapsed) faces left out; None for a 1D
        or 3D flex."""
        m, d = self.m, self.d
        if m.flex_dim[f] != 2:
            return None
        a0 = m.flex_vertadr[f]
        e0, ne = m.flex_elemdataadr[f], m.flex_elemnum[f]
        tri = d.flexvert_xpos[a0 + m.flex_elem[e0:e0 + 3 * ne].reshape(ne, 3)]   # (ne, 3, 3)
        a, e1, e2 = tri[:, 0], tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
        nrm = np.cross(e1, e2)
        ln = np.linalg.norm(nrm, axis=1)
        ok = ln > 1e-12
        return a[ok], e1[ok], e2[ok], nrm[ok] / ln[ok, None], float(m.flex_radius[f])

    @staticmethod
    def _face_lift(faces, org, vec, t):
        """3.341.B-E1F (the orchestrator's ruling, 2026-12-05): mj_rayFlex
        casts a 2D flex's triangle faces at the mid-surface and ignores its
        radius there; only its vertex spheres and edge capsules carry it
        (SETTINGS.md, engine limit 6). The shell's surface is those spheres
        and capsules plus each face offset by the radius on both sides, so
        the hit is the nearer of mj_rayFlex's answer and the first crossing
        of a face's offset plane (on the ray's side) inside that face; a
        crossing is taken even where mj_rayFlex reports a miss (-1)."""
        if faces is None:
            return t
        reach = t if t >= 0 else np.inf
        a, e1, e2, nrm, r = faces
        h = np.einsum("ij,ij->i", org - a, nrm)
        cos = nrm @ vec
        side = np.sign(h)
        toward = (side != 0) & (side * cos < -1e-12)       # heading at the face from its side
        if not toward.any():
            return t
        a, e1, e2, nrm, h, cos, side = (x[toward] for x in (a, e1, e2, nrm, h, cos, side))
        t2 = (side * r - h) / cos
        q = org + t2[:, None] * vec - side[:, None] * r * nrm - a   # the crossing, in the face's plane
        d00, d01, d11 = (np.einsum("ij,ij->i", x, y) for x, y in ((e1, e1), (e1, e2), (e2, e2)))
        d20, d21 = np.einsum("ij,ij->i", q, e1), np.einsum("ij,ij->i", q, e2)
        den = d00 * d11 - d01 * d01
        bv = (d11 * d20 - d01 * d21) / den
        bw = (d00 * d21 - d01 * d20) / den
        tol = 1e-7                     # a shared edge counts for both faces; the minimum is taken
        hit = (t2 >= 0) & (t2 < reach) & (bv >= -tol) & (bw >= -tol) & (bv + bw <= 1 + tol)
        return float(t2[hit].min()) if hit.any() else t

    def _near_flex(self, f, org, dirs, reach):
        """The rays (indices into dirs) whose segment org + t dir, t <= reach,
        meets the flex's current bounding box grown by its radius."""
        m, d = self.m, self.d
        a0, n = m.flex_vertadr[f], m.flex_vertnum[f]
        pts = d.flexvert_xpos[a0:a0 + n]
        pad = m.flex_radius[f] + 1e-4
        lo, hi = pts.min(axis=0) - pad, pts.max(axis=0) + pad
        with np.errstate(divide="ignore", invalid="ignore"):
            t0 = (lo - org) / dirs
            t1 = (hi - org) / dirs
        tmin = np.nanmax(np.minimum(t0, t1), axis=1)
        tmax = np.nanmin(np.maximum(t0, t1), axis=1)
        inside = np.all((org >= lo) & (org <= hi))
        ok = (tmax >= np.maximum(tmin, 0.0)) & (tmin <= reach)
        if inside:
            ok |= True
        return np.nonzero(ok)[0]

    def _renderer(self, w, h):
        key = (w, h)
        if key not in self._renderers:
            self._renderers[key] = mujoco.Renderer(self.m, height=h, width=w)
        return self._renderers[key]

    def _scene_opt(self, with_rover: bool):
        opt = mujoco.MjvOption()
        opt.geomgroup[:] = 0
        opt.geomgroup[G_SCENE] = 1
        opt.geomgroup[G_FLEX] = 1
        opt.flexgroup[:] = 0
        opt.flexgroup[G_FLEX] = 1
        if with_rover:
            opt.geomgroup[G_ROVER_VIS] = 1
        return opt

    def depth_image(self, pos, rot, hfov_deg, width, height, near, far):
        self._fresh()
        r = self._renderer(width, height)
        cam = self._free_cam(pos, rot)
        fovy = 2 * math.degrees(math.atan(math.tan(math.radians(hfov_deg) / 2) * height / width))
        old = self.m.vis.global_.fovy
        self.m.vis.global_.fovy = fovy
        try:
            r.update_scene(self.d, camera=cam, scene_option=self._scene_opt(False))
            r.enable_depth_rendering()
            img = np.array(r.render(), dtype=np.float32)
            r.disable_depth_rendering()
        finally:
            self.m.vis.global_.fovy = old
        img[(img < near) | (img > far)] = np.inf
        return img

    @staticmethod
    def _free_cam(pos, rot):
        """A free camera at pos looking along rot's first column (no roll)."""
        R = np.asarray(rot, dtype=float)
        ahead = R[:, 0]
        cam = mujoco.MjvCamera()
        cam.type = mujoco.mjtCamera.mjCAMERA_FREE
        dist = 1.0
        cam.lookat[:] = np.asarray(pos) + dist * ahead
        cam.distance = dist
        cam.azimuth = math.degrees(math.atan2(ahead[1], ahead[0]))
        cam.elevation = math.degrees(math.asin(max(-1.0, min(1.0, ahead[2]))))
        return cam

    def render(self, cam):
        self._fresh()
        r = self._renderer(cam["width"], cam["height"])
        pos, tgt = np.asarray(cam["pos"], float), np.asarray(cam["target"], float)
        v = tgt - pos
        c = mujoco.MjvCamera()
        c.type = mujoco.mjtCamera.mjCAMERA_FREE
        c.lookat[:] = tgt
        c.distance = float(np.linalg.norm(v))
        c.azimuth = math.degrees(math.atan2(v[1], v[0]))
        c.elevation = math.degrees(math.asin(v[2] / np.linalg.norm(v)))
        old = self.m.vis.global_.fovy
        self.m.vis.global_.fovy = cam["fovy_deg"]
        try:
            r.update_scene(self.d, camera=c, scene_option=self._scene_opt(True))
            return np.array(r.render(), dtype=np.uint8)
        finally:
            self.m.vis.global_.fovy = old

    def state_bytes(self) -> bytes:
        mujoco.mj_getState(self.m, self.d, self._state, self.state_spec)
        return self._state.tobytes()

    def settings(self) -> dict:
        s = {"engine": ENGINE, "version": mujoco.__version__, "variant": self.variant, "dt": DT,
             "integrator": self.integrator, "cone": "elliptic", "impratio": IMPRATIO,
             "solver": "Newton", "iterations": ITERATIONS, "tolerance": TOLERANCE,
             "solmix": "series", "fricmix": "min", "solref_rigid": list(SOLREF_RIGID),
             "solimp": list(SOLIMP), "condim": 3, "rover_friction": BIG_MU,
             "servo": {"type": "velocity actuator", "kv": self.point["kv"],
                       "forcerange": self.point["tau_max"], "driven": sorted(self.driven)},
             "compliance": self.point["compliance"],
             "rover_solref": list(self._solref_rover()),
             "rover_solimp": list(SOLIMP_ROVER if self.tyre_tau is not None else SOLIMP),
             "static_deflection_m": self.static_deflection,
             "calibrated_sink_mm": self.calibrated_sink_mm,
             "calibration": self.calibration,
             "deform": dict(self._deform),
             "kinematic": "mocap bodies (pose set every step)",
             "imu": "accelerometer and gyro sensors at rover.imu.pos (solver accelerations)",
             "rays": "mj_multiRay on geoms; include_self: the CAD visual meshes (group 1)"}
        return s

    def close(self):
        for r in self._renderers.values():
            r.close()
        self._renderers = {}

