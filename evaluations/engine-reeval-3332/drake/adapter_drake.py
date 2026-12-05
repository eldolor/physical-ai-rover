# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (section 3.337): Drake 1.58 behind R1's adapter contract
(harness/ADAPTER.md). Every setting and its documentation is in SETTINGS.md
next to this file; in short:

* a discrete MultibodyPlant, 1 ms, SAP with the `lagged` approximation;
* two variants (F1): "point" (point contact everywhere) and "hydroelastic"
  (`hydroelastic_with_fallback`: compliant tyres, everything else rigid,
  rigid-rigid pairs falling back to point contact);
* the motor (F2): a PD-controlled JointActuator per driven wheel, Kp 0,
  Kd = kv, effort limit tau_max, applied implicitly inside the step;
* P's compliance axis: "rigid" is Drake's default stiffness; any other value
  names a static deflection under the Rover's own weight
  (params.json), mapped by bisection on the tyres' stiffness and cached;
* friction: Drake combines a pair's coefficients as 2 a b / (a + b). The
  Rover's geometries carry BIG_MU and every surface a Rover-facing copy at
  half its material's coefficient, so the pair gets the material's; objects
  get an object-facing copy at half their floor pair's coefficient against
  floor and static copies at BIG_MU (scenes.pair_friction);
* rays (E1, E7): Drake has no ray-cast query, so `cast_rays` renders depth
  and label images (RenderEngineVtk) through the rays and reads each ray's
  pixel (RAYS = "rendered_depth");
* cloth: a comb of rigid tiles on ball joints; cables: a chain of capsules on
  ball joints (F3); kinematic bodies: heavy free bodies whose pose and
  velocity are set every step.
"""

from __future__ import annotations

import math
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

from pydrake.geometry import (AddCompliantHydroelasticProperties, AddContactMaterial,
                              AddRigidHydroelasticProperties, Box, Capsule, ClippingRange,
                              CollisionFilterDeclaration, ColorRenderCamera, Convex, Cylinder,
                              DefaultProximityProperties, DepthRange, DepthRenderCamera,
                              GeometryInstance, GeometrySet, HalfSpace, IllustrationProperties,
                              LightParameter, MakeRenderEngineVtk, Mesh, PerceptionProperties,
                              ProximityProperties, RenderCameraCore, RenderEngineVtkParams,
                              RenderLabel, Rgba, Sphere)
from pydrake.math import RigidTransform, RollPitchYaw, RotationMatrix
from pydrake.common.eigen_geometry import Quaternion
from pydrake.multibody.plant import AddMultibodyPlant, CoulombFriction, MultibodyPlantConfig
from pydrake.multibody.tree import (BallRpyJoint, CalcSpatialInertia, FixedOffsetFrame,
                                    LinearBushingRollPitchYaw, PdControllerGains, RevoluteJoint,
                                    RotationalInertia, SpatialInertia, UnitInertia)
from pydrake.systems.analysis import Simulator
from pydrake.systems.framework import DiagramBuilder
from pydrake.systems.sensors import CameraInfo

import common as C
import scenes as S

HERE = Path(__file__).resolve().parent
_DEF = DefaultProximityProperties()
DT = 1e-3                                  # MultibodyPlantConfig's documented default time_step
APPROX = "lagged"                          # MultibodyPlantConfig's default approximation
MODELS = {"point": "point", "hydroelastic": "hydroelastic_with_fallback"}
K_POINT = _DEF.point_stiffness             # 1e6 N/m, Drake's default
HC = _DEF.hunt_crossley_dissipation        # 50 s/m, Drake's default
COMPLIANT_HC = 1.0                         # s/m: point contact's compliant Rover geometry (amendment 10)
E_RIGID = _DEF.hydroelastic_modulus        # 1e7 Pa, Drake's default ("a hard wheel")
TYRE_RES = 0.005                           # m: the tyres' tessellation (A1 measured the ripple)
BIG_MU = 1e4                               # the Rover's own coefficient: 2ab/(a+b) -> 2b
KIN_MASS = 1e5                             # kg: a kinematic body's mass (pose reset every step)
FLOOR_HALF = 30.0                          # m: the floor's half extent where it is boxes
PIX_RAD = math.radians(0.05)               # a ray camera's pixel: 1 cm at 11.5 m
RAY_MAX_PX = 2048                          # a ray camera's largest side
RAY_SPLIT_RAD = math.radians(50.0)         # a ray cluster wider than this is split
SETTLE_CAL_S = 2.0                         # s at rest for a calibration
SOFT_TOL = 0.02                            # a soft layer's sink within 2 % (ADAPTER: 30 %)
DEF_TOL = 0.02                             # the compliant deflection within 2 %
CLOTH_TILE_M = 0.05                        # m: Drake's cloth tile (at the 0.05 m bound; SETTINGS.md section 9)
CABLE_SEG_M = 0.02                         # m: Drake's cable segment (under the 0.03 m bound; SETTINGS.md section 9)
_UNIT = (1.0, 0.0, 0.0, 0.0)


# -- small helpers ----------------------------------------------------------------

def _X(pos=(0.0, 0.0, 0.0), quat=_UNIT):
    w, x, y, z = quat
    n = math.sqrt(w * w + x * x + y * y + z * z)
    return RigidTransform(Quaternion(w / n, x / n, y / n, z / n), np.asarray(pos, float))


def _shape(sh):
    if sh.kind == "box":
        return Box(*sh.size)
    if sh.kind == "cylinder":
        return Cylinder(sh.size[0], sh.size[1])
    if sh.kind == "capsule":
        return Capsule(sh.size[0], sh.size[1])
    if sh.kind == "sphere":
        return Sphere(sh.size[0])
    if sh.kind == "convex":
        return Convex(np.asarray(sh.vertices, float).T.copy(order="F"), "hull")
    raise ValueError(sh.kind)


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
    return float(CalcSpatialInertia(_shape(sh), 1.0).get_mass())


def _body_inertia(body) -> SpatialInertia:
    """Uniform density over the body's shapes (their overlaps counted twice,
    as for the board's deck and rocker; recorded in SETTINGS.md)."""
    vol = sum(_volume(sh) for sh in body.shapes)
    rho = body.mass / vol
    M = SpatialInertia.Zero()
    for sh in body.shapes:
        Mi = CalcSpatialInertia(_shape(sh), rho)
        Mi = Mi.ReExpress(_X(sh.pos, sh.quat).rotation()).Shift(-np.asarray(sh.pos, float))
        M += Mi
    return M


def _res(shape) -> float:
    """A rigid-hydroelastic primitive's tessellation: Drake's 2 cm default,
    finer for a small round shape (a 1 cm pen, a 3.5 mm cable)."""
    if isinstance(shape, (Cylinder, Capsule)):
        return max(0.001, min(0.02, shape.radius() / 2))
    if isinstance(shape, Sphere):
        return max(0.001, min(0.02, shape.radius() / 2))
    return 0.02


def _props(mu, *, hydro=None, modulus=None, res=None, k=None, d=None):
    """Proximity properties. hydro: None (point only), "rigid" or "compliant"."""
    p = ProximityProperties()
    AddContactMaterial(dissipation=HC if d is None else d,
                       point_stiffness=K_POINT if k is None else k,
                       friction=CoulombFriction(mu, mu), properties=p)
    if hydro == "rigid":
        AddRigidHydroelasticProperties(res or 0.02, p)
    elif hydro == "compliant":
        AddCompliantHydroelasticProperties(res or 0.02, modulus, p)
    return p


_ACCEPT: dict = {}


def _accepting(renderers) -> PerceptionProperties:
    """PerceptionProperties naming the renderers that draw a geometry
    (("renderer", "accepting"), a std::set<std::string> that pydrake 1.58
    cannot build). Drake's parser builds it from <drake:accepting_renderer>,
    so a one-visual SDF is parsed into a scratch plant once per set and its
    properties copied."""
    key = tuple(sorted(renderers))
    if key not in _ACCEPT:
        from pydrake.multibody.parsing import Parser
        tags = "".join(f"<drake:accepting_renderer>{r}</drake:accepting_renderer>" for r in key)
        sdf = ('<?xml version="1.0"?><sdf version="1.9" xmlns:drake="http://drake.mit.edu">'
               '<model name="m"><link name="l"><visual name="v"><geometry><box><size>1 1 1</size>'
               f'</box></geometry>{tags}</visual></link></model></sdf>')
        b = DiagramBuilder()
        plant, sg = AddMultibodyPlant(MultibodyPlantConfig(time_step=DT), b)
        Parser(plant).AddModelsFromString(sdf, "sdf")
        plant.Finalize()
        ins = sg.model_inspector()
        gid = next(g for g in ins.GetAllGeometryIds() if ins.GetPerceptionProperties(g) is not None)
        _ACCEPT[key] = PerceptionProperties(ins.GetPerceptionProperties(gid))
    return PerceptionProperties(_ACCEPT[key])


def _set(props, group, name, value):
    if props.HasProperty(group, name):
        props.UpdateProperty(group, name, value)
    else:
        props.AddProperty(group, name, value)


def _perception(label: int, rgba, renderers):
    pp = _accepting(renderers)
    _set(pp, "phong", "diffuse", Rgba(*rgba))
    _set(pp, "label", "id", RenderLabel(label))
    return pp


def _look_at(pos, target):
    pos, tgt = np.asarray(pos, float), np.asarray(target, float)
    z = tgt - pos
    z /= np.linalg.norm(z)
    x = np.cross(z, [0.0, 0.0, 1.0])
    if np.linalg.norm(x) < 1e-9:
        x = np.array([1.0, 0.0, 0.0])
    x /= np.linalg.norm(x)
    return RigidTransform(RotationMatrix(np.stack([x, np.cross(z, x), z], axis=1)), pos)


def _resample(path, seg):
    """Points along a polyline at equal arc length, the fewest segments of
    at most `seg` (chords of a curve are no longer than its arc), ends kept."""
    d = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
    n = max(1, int(math.ceil(d[-1] / seg - 1e-9)))
    ts = np.linspace(0.0, d[-1], n + 1)
    return np.stack([np.interp(ts, d, path[:, k]) for k in range(3)], axis=1)


def _lattice(tx, ty):
    """(f, W, H, cx, cy) when the rays' pinhole coordinates form a regular,
    square-pixel grid (a depth or camera image cast as rays), else None: the
    camera that puts each ray exactly on a pixel centre."""
    ux = np.unique(np.round(tx, 10))
    uy = np.unique(np.round(ty, 10))
    if len(ux) < 2 or len(ux) > RAY_MAX_PX or len(uy) > RAY_MAX_PX or len(ux) * len(uy) < len(tx):
        return None
    dx = np.diff(ux)
    step = float(dx.mean())
    if step <= 0 or np.abs(dx - step).max() > 1e-6 * step:
        return None
    if len(uy) > 1:
        dy = np.diff(uy)
        if np.abs(dy - step).max() > 1e-6 * step:
            return None
    f = 1.0 / step
    W, H = len(ux), len(uy)
    return f, W, H, 0.5 - float(ux[0]) * f, 0.5 - float(uy[0]) * f


def _floor_cells(patches):
    """The floor as boxes around the patches: (x0, x1, y0, y1, patch or None)."""
    xs = sorted({-FLOOR_HALF, FLOOR_HALF, *[p.x0 for p in patches], *[p.x1 for p in patches]})
    ys = sorted({-FLOOR_HALF, FLOOR_HALF, *[p.y0 for p in patches], *[p.y1 for p in patches]})
    out = []
    for x0, x1 in zip(xs[:-1], xs[1:]):
        for y0, y1 in zip(ys[:-1], ys[1:]):
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            hit = next((p for p in patches if p.x0 <= cx <= p.x1 and p.y0 <= cy <= p.y1), None)
            out.append((x0, x1, y0, y1, hit))
    return out


def _urdf_visuals(P):
    """The URDF's visual meshes at the zero pose, in the R1 body frame
    (base_footprint lowered to the wheel-bottom plane): {link: (X_BV, file)};
    the wheel links' poses are relative to their wheel's centre."""
    urdf = C.repo_path(P["rover"]["urdf"])
    root = ET.parse(urdf).getroot()

    def origin(el):
        o = el.find("origin") if el is not None else None
        xyz = [float(v) for v in (o.get("xyz", "0 0 0").split() if o is not None else [0, 0, 0])]
        rpy = [float(v) for v in (o.get("rpy", "0 0 0").split() if o is not None else [0, 0, 0])]
        return RigidTransform(RollPitchYaw(*rpy), xyz)
    parent, X_PJ = {}, {}
    for j in root.findall("joint"):
        c = j.find("child").get("link")
        parent[c] = j.find("parent").get("link")
        X_PJ[c] = origin(j)

    def X_F(link):                 # pose in base_footprint at q = 0
        X = RigidTransform()
        while link in parent:
            X = X_PJ[link] @ X
            link = parent[link]
        return X
    r = P["rover"]["wheel"]["radius"]
    X_wheel_centre = X_F("left_up_wheel_link").translation()[2]
    drop = RigidTransform([0.0, 0.0, r - X_wheel_centre])     # footprint 1.2 mm above the wheel bottoms
    out = {}
    for link in root.findall("link"):
        v = link.find("visual")
        if v is None:
            continue
        m = v.find("geometry/mesh")
        if m is None:
            continue
        name = link.get("name")
        X_BV = drop @ X_F(name) @ origin(v)
        out[name] = (X_BV, urdf.parent / m.get("filename"))
    return out


_CAMERA_LINKS = ("pt_link2", "pt_camera_link")      # move with the lens (harness reference.py)
_WHEEL_LINK = {"L0": "left_up_wheel_link", "L2": "left_down_wheel_link",
               "R0": "right_up_wheel_link", "R2": "right_down_wheel_link"}


def _deflection_target(P, point):
    """The static deflection (m) the point's compliance asks for
    (common.static_deflection, params.json P.compliance.static_deflection),
    or None at the rigid end."""
    t = float(C.static_deflection(P, point))
    if t == 0.0:
        return None
    if not t > 0:
        raise ValueError(f"compliance {point['compliance']!r}: deflection {t} must be positive")
    return t


# -- the calibration (soft layers and the compliant tyre) ---------------------------

_CAL_CACHE: dict = {}


def _cal_path(variant):
    return C.results_dir("drake") / f"calib-{variant}.json"


def _cal_get(P, variant, key):
    ck = (variant, C.params_fingerprint(P, None, variant))
    t = _CAL_CACHE.get(ck)
    if t is None or key not in t:
        with _cal_lock(variant):
            t = C.cal_load(_cal_path(variant), P, None, variant)
        _CAL_CACHE[ck] = t
    return t.get(key)


class _cal_lock:
    """An exclusive flock beside the cache: grid workers in parallel
    processes read-modify-write the same file."""

    def __init__(self, variant):
        self.path = _cal_path(variant).with_suffix(".lock")

    def __enter__(self):
        import fcntl
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, "w")
        fcntl.flock(self.f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        import fcntl
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def _cal_put(P, variant, key, entry):
    import json
    import os
    path = _cal_path(variant)
    with _cal_lock(variant):
        t = C.cal_load(path, P, None, variant)   # re-read: another process may have added
        t[key] = entry
        t["_params"] = C.params_fingerprint(P, None, variant)   # common.cal_save's format, written atomically
        tmp = path.with_suffix(f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(t, indent=1, sort_keys=True) + "\n")
        os.replace(tmp, path)
    _CAL_CACHE[(variant, C.params_fingerprint(P, None, variant))] = t


def _rest_z(P, scene, point, variant, tyre=None, soft=None):
    sim = Sim(P, scene, point, variant=variant, pose=scene.start, _cal={"tyre": tyre, "soft": soft})
    sim.set_wheels(0.0, 0.0)
    sim.step(int(round(SETTLE_CAL_S / DT)))
    z = sim.chassis()["z"]
    sim.close()
    return z


def _bisect(f, target, lo, hi, tol, iters=40):
    """f decreasing in log(param) (a stiffer param, a smaller sink).
    Returns (param, value, trace)."""
    trace = []
    best = None
    for _ in range(iters):
        mid = math.sqrt(lo * hi)
        val = f(mid)
        trace.append([mid, val])
        if best is None or abs(val - target) < abs(best[1] - target):
            best = (mid, val)
        if abs(val - target) <= tol * target:
            break
        if val > target:
            lo = mid
        else:
            hi = mid
    return best[0], best[1], trace


def _flat(P, point):
    return S.build("H0", P, point, {"layout": "open"})


def _mass_key(point):
    return f"mass={point['mass']}|com_x={point['com_x']}"


def tyre_calibration(P, point, variant):
    """The tyre stiffness (Pa or N/m) that gives P's compliant deflection;
    None at the rigid end. Cached per variant, mass and centre of mass."""
    target = _deflection_target(P, point)
    if target is None:
        return None
    key = f"tyre|{_mass_key(point)}|target={target}"
    hit = _cal_get(P, variant, key)
    if hit:
        return hit
    flat = _flat(P, point)
    rigid_pt = dict(point, compliance="rigid")
    z_rigid = _rest_z(P, flat, rigid_pt, variant)
    lo, hi = ((1e3, E_RIGID) if variant == "hydroelastic" else (1e2, K_POINT))

    def defl(param):
        return z_rigid - _rest_z(P, flat, point, variant, tyre=param)
    param, got, trace = _bisect(defl, target, lo, hi, DEF_TOL)
    if abs(got - target) > 0.10 * target:
        raise RuntimeError(f"tyre calibration did not converge: {got:.5f} m for {target:.5f} m ({variant})")
    entry = {"parameter": "hydroelastic_modulus_Pa" if variant == "hydroelastic" else "point_stiffness_N_per_m",
             "value": param, "target_m": target, "measured_m": got, "z_rigid": z_rigid,
             "bisection": trace}
    _cal_put(P, variant, key, entry)
    return entry


def slope_calibration(P, point, variant, tyre_value):
    """Amendment 8: the quasi-static slope dF/dx of one wheel's floor contact
    at 1x and 4x its weight share, from rest runs at 0.9x/1.1x and 3.6x/4.4x
    the Rover's mass with this tyre stiffness, the rigid run's own give at
    the same loads subtracted. Cached per variant, mass, centre of mass and
    tyre value."""
    key = f"slopes|{_mass_key(point)}|compliance={point['compliance']}|tyre={tyre_value!r}"
    hit = _cal_get(P, variant, key)
    if hit:
        return hit
    m, g = point["mass"], P["gravity"]

    def z(scale, tyre):
        p = dict(point, mass=m * scale)
        if tyre is None:
            p["compliance"] = "rigid"
        return _rest_z(P, _flat(P, p), p, variant, tyre=tyre)
    out = {}
    for name, s in (("1x", 1.0), ("4x", 4.0)):
        lo, hi = 0.9 * s, 1.1 * s
        give = (z(lo, tyre_value) - z(hi, tyre_value)) - (z(lo, None) - z(hi, None))
        out[name] = (hi - lo) * m * g / 6 / give
    _cal_put(P, variant, key, out)
    return out


def drop_calibration(P, point, variant, tyre_value):
    """Amendment 10: the Rover dropped level from compliance_check.drop_gap
    (wheel bottoms that far above a flat floor) at this point's mass and
    com_x; each wheel's depth (its centre's drop below its radius) sampled
    every 1 ms step; the deepest wheel's FIRST peak, its time, and the time
    the chassis settles within 0.1 mm of where it ends (2 s). Cached."""
    key = (f"drop|{_mass_key(point)}|compliance={point['compliance']}|tyre={tyre_value!r}"
           f"|hc={COMPLIANT_HC}|gap={P['compliance_check']['drop_gap']}")
    hit = _cal_get(P, variant, key)
    if hit:
        return hit
    h = P["compliance_check"]["drop_gap"]
    sim = Sim(P, _flat(P, point), point, variant=variant, pose=(0.0, 0.0, 0.0),
              _cal={"tyre": tyre_value, "soft": None})
    sim.plant.SetFreeBodyPose(sim.pc, sim.chassis_body, RigidTransform([0.0, 0.0, h]))
    sim._cl_key = None
    r = P["rover"]["wheel"]["radius"]
    first = {n: None for n in C.WHEELS}
    prev = {n: -h for n in C.WHEELS}
    t_peak = {}
    deepest = {n: (0.0, 0.0) for n in C.WHEELS}     # (depth, t): a monotone (overdamped) approach
    zs = []
    for k in range(int(round(2.0 / DT))):
        sim.step(1)
        for n, wb in sim.wheel_bodies.items():
            d = r - sim.plant.EvalBodyPoseInWorld(sim.pc, wb).translation()[2]
            if first[n] is None and d > 0 and d < prev[n]:
                first[n], t_peak[n] = prev[n], sim.time - DT
            if d > deepest[n][0]:
                deepest[n] = (d, sim.time)
            prev[n] = d
        zs.append(sim.chassis()["z"])
    sim.close()
    monotone = [n for n in C.WHEELS if first[n] is None]
    for n in monotone:            # never turned back within 2 s: its peak is its deepest
        first[n], t_peak[n] = deepest[n]
    wheel = max(first, key=lambda n: first[n])
    zs = np.asarray(zs)
    off = np.where(np.abs(zs - zs[-1]) >= 1e-4)[0]
    settle_t = float((off[-1] + 2) * DT) if len(off) else DT
    entry = {"p": float(first[wheel]), "wheel": wheel, "peak_t": float(t_peak[wheel]),
             "settle_t": settle_t,
             "peaks_mm": {n: v * 1000 for n, v in first.items()}, "monotone": monotone}
    _cal_put(P, variant, key, entry)
    return entry


def soft_calibration(P, scene, body, point, variant, tyre_value):
    """The soft layer's stiffness (Pa or N/m) so the Rover at rest on it sinks
    soft.sink_mm (wheel bottoms below the layer's unloaded top, net of the
    tyres' own deflection on hard floor)."""
    s = body.soft
    key = (f"soft|{scene.name}|{body.name}|sink={s['sink_mm']}|th={s['thickness']}|"
           f"{_mass_key(point)}|compliance={point['compliance']}")
    if variant == "point":
        key += "|box=2th"       # 3.337: the 2*th box (_add_soft); older point entries are not reused
    hit = _cal_get(P, variant, key)
    if hit:
        return hit
    z_flat = _rest_z(P, _flat(P, point), point, variant, tyre=tyre_value)
    # the Rover on the layer, the rest of the scene removed (A1: rest on the patch)
    only = S.Scene(name=scene.name, case=scene.case, floor=scene.floor, bodies=(body,),
                   start=_soft_start(scene, body),
                   start_z=body.pos[2] + body.shapes[0].size[2] / 2, pairs=scene.pairs)
    target = s["sink_mm"] / 1000.0
    top = only.start_z
    d = None

    def sink(param):
        nonlocal d
        d = _soft_dissipation(variant, param, target, s.get("damping_ratio", 0.7), P)
        return (top - _rest_z(P, only, point, variant, tyre=tyre_value, soft=(param, d))) - (0.0 - z_flat)
    lo, hi = ((1e2, 1e9) if variant == "hydroelastic" else (1e1, 1e7))
    param, got, trace = _bisect(sink, target, lo, hi, SOFT_TOL)
    if abs(got - target) > 0.30 * target:      # ADAPTER.md: within 30 %
        raise RuntimeError(f"{body.name}: sink {got * 1000:.2f} mm for {s['sink_mm']} mm ({variant})")
    d = _soft_dissipation(variant, param, target, s.get("damping_ratio", 0.7), P)
    entry = {"parameter": "hydroelastic_modulus_Pa" if variant == "hydroelastic" else "point_stiffness_N_per_m",
             "value": param, "dissipation_s_per_m": d, "asked_mm": s["sink_mm"],
             "measured_mm": got * 1000.0, "bisection": trace}
    _cal_put(P, variant, key, entry)
    return entry


def _soft_start(scene, body):
    """The Rover's start on the layer: the scene's own (H2's shag start is
    on it), or the cushion's centre."""
    if body.name == "shag":
        return scene.start
    return (body.pos[0], body.pos[1], 0.0)


def _soft_dissipation(variant, param, sink, zeta, P):
    """Hunt-Crossley dissipation (s/m) giving damping ratio zeta at the rest
    point: hydroelastic (a cylinder in a Winkler layer, F ~ d^1.5) A1's
    2 zeta / sqrt(1.5 g x0); point (F ~ d) 2 zeta / sqrt(g x0)."""
    g = P["gravity"]
    if variant == "hydroelastic":
        return 2 * zeta / math.sqrt(1.5 * g * sink)
    return 2 * zeta / math.sqrt(g * sink)


# -- the adapter ----------------------------------------------------------------------

class Sim:
    ENGINE = "drake"
    VARIANTS = ("point", "hydroelastic")
    COMPLIANT = True
    # Amendment 8 (the compliance key is a linear contact, k = load / deflection):
    # only point contact meets it. A cylinder in hydroelastic contact carries
    # F ~ d^1.5 (slopes +45 %/+96 % at 1.5 mm, +39 %/+44 % at 3 mm, at 1x/4x the
    # load), so the hydroelastic variant runs the rigid end only (the
    # orchestrator, 2026-12-05; P: "Engines without compliant contact run rigid only").
    COMPLIANT_VARIANTS = ("point",)
    NOT_COMPLIANT_WHY = {"hydroelastic": "not representable as amendment 8's linear contact "
                                         "(F ~ d^1.5; slopes +45%/+96% and +39%/+44%)"}
    CAN_RENDER = True
    CAN_DEPTH = True
    RAYS = "rendered_depth"
    dt = DT

    def __init__(self, P, scene, point, *, variant, pose=(0.0, 0.0, 0.0), seed=0, render=False,
                 _cal=None):
        if variant not in self.VARIANTS:
            raise ValueError(f"variant {variant!r} not in {self.VARIANTS}")
        if point["compliance"] != "rigid" and variant not in self.COMPLIANT_VARIANTS:
            raise ValueError(f"{variant}: compliance {point['compliance']!r} is "
                             f"{self.NOT_COMPLIANT_WHY[variant]}; this variant runs 'rigid' only")
        self.P, self.scene, self.point, self.variant = P, scene, point, variant
        self.seed, self.render_on = seed, render
        self._sensors = _cal is None          # calibration runs need no renderer
        self.calibrated_sink_mm = None
        self.calibration = {}
        if _cal is None:
            cal = tyre_calibration(P, point, variant)
            self.tyre_value = None if cal is None else cal["value"]
            self.calibration["tyre"] = cal
            self.calibrated_deflection = None if cal is None else cal["measured_m"]
            self.static_deflection = 0.0 if cal is None else float(cal["measured_m"])
        else:
            self.tyre_value = _cal["tyre"]
            self.calibrated_deflection = None
            self.static_deflection = 0.0
        self._soft_override = None if _cal is None else _cal["soft"]
        self._build(pose)
        self.time = 0.0

    # -- building ---------------------------------------------------------------
    def _tyre_props(self, mu):
        hydro = self.variant == "hydroelastic"
        if self.tyre_value is None:
            return _props(mu, hydro="compliant" if hydro else None, modulus=E_RIGID, res=TYRE_RES)
        if hydro:
            return _props(mu, hydro="compliant", modulus=self.tyre_value, res=TYRE_RES)
        return _props(mu, k=self.tyre_value, d=COMPLIANT_HC)

    def _chassis_props(self, mu):
        hydro = self.variant == "hydroelastic"
        if self.tyre_value is None:
            return _props(mu, hydro="rigid" if hydro else None)
        if hydro:
            return _props(mu, hydro="compliant", modulus=self.tyre_value, res=0.01)
        return _props(mu, k=self.tyre_value, d=COMPLIANT_HC)

    def _rigid_props(self, mu, res=None):
        return _props(mu, hydro="rigid" if self.variant == "hydroelastic" else None, res=res)

    def _build(self, pose):
        P, sc = self.P, self.scene
        builder = DiagramBuilder()
        plant, sg = AddMultibodyPlant(MultibodyPlantConfig(
            time_step=DT, discrete_contact_approximation=APPROX,
            contact_model=MODELS[self.variant]), builder)
        self.plant, self.sg = plant, sg
        if self._sensors:
            sg.AddRenderer("rays", MakeRenderEngineVtk(RenderEngineVtkParams()))
            sg.AddRenderer("rays_self", MakeRenderEngineVtk(RenderEngineVtkParams()))
        if self.render_on:
            lights = [LightParameter(type="directional", frame="world",
                                     direction=[0.3, 0.4, -1.0], intensity=0.8),
                      LightParameter(type="directional", frame="camera",
                                     direction=[0, 0, 1], intensity=0.4)]
            for li in sc.lights:
                lights.append(LightParameter(type="point", frame="world", position=list(li.pos),
                                             intensity=float(li.intensity)))
            sg.AddRenderer("video", MakeRenderEngineVtk(RenderEngineVtkParams(lights=lights)))
        self._labels = {}                 # RenderLabel value -> (body name, material name)
        self._gid = {}                    # GeometryId -> (owner, part, rigid)
        self._next_label = 1
        groups = {"rover": [], "rf": [], "of_static": [], "of_dyn": [], "kin_of": []}
        self._groups = groups
        self._dyn_bodies = {}             # body name -> [GeometryId] of one deformable or free body
        world = plant.world_body()

        # -- the floor (Rover-facing and object-facing copies), patches cut out
        floor = sc.floor
        if sc.patches:
            for k, (x0, x1, y0, y1, patch) in enumerate(_floor_cells(sc.patches)):
                m = patch.material if patch else floor
                X = RigidTransform([(x0 + x1) / 2, (y0 + y1) / 2, -0.05])
                shp = Box(x1 - x0, y1 - y0, 0.1)
                self._static_geom(world, X, shp, f"floor{k}", m, "floor")
        else:
            self._static_geom(world, RigidTransform(), HalfSpace(), "floor", floor, "floor",
                              vis=(RigidTransform([0, 0, -0.01]), Box(2 * FLOOR_HALF, 2 * FLOOR_HALF, 0.02)))

        # -- scene bodies
        self._free, self._kin, self._chains = {}, {}, {}
        for b in sc.bodies:
            getattr(self, f"_add_{b.kind}")(b)

        # -- the Rover
        self._add_rover()
        plant.Finalize()
        self._filters()
        self.diagram = builder.Build()
        self.context = self.diagram.CreateDefaultContext()
        self.pc = plant.GetMyMutableContextFromRoot(self.context)
        self.sgc = sg.GetMyContextFromRoot(self.context)
        plant.get_actuation_input_port().FixValue(self.pc, np.zeros(plant.num_actuated_dofs()))
        self._xd_port = plant.get_desired_state_input_port(self.rover_mi)
        self._xd = np.zeros(self._xd_port.size())
        self._xd_port.FixValue(self.pc, self._xd)
        x, y, yaw = pose
        plant.SetFreeBodyPose(self.pc, self.chassis_body,
                              RigidTransform(RollPitchYaw(0, 0, yaw), [x, y, sc.start_z]))
        for name, (body, b) in self._free.items():
            plant.SetFreeBodyPose(self.pc, body, _X(b.pos, b.quat))
        self._set_chains()
        self._set_kinematic(0.0)
        self.sim = Simulator(self.diagram, self.context)
        self.sim.Initialize()
        self.k = 0
        self._net_port = plant.get_net_actuation_output_port()
        self._acc_port = plant.get_body_spatial_accelerations_output_port()

    def _label(self, body_name, mat_name):
        lab = self._next_label
        self._next_label += 1
        self._labels[lab] = (body_name, mat_name)
        return lab

    def _visual(self, body, X, shape, name, rgba, renderers, label):
        gi = GeometryInstance(X, shape, name)
        ip = IllustrationProperties()
        ip.AddProperty("phong", "diffuse", Rgba(*rgba))
        gi.set_illustration_properties(ip)
        gi.set_perception_properties(_perception(label, rgba, renderers))
        return self.plant.RegisterVisualGeometry(body, gi)

    def _sensed(self, body, X, shape, name, rgba, label, video=True):
        """The geometry the rays see (and the video, unless replaced by meshes)."""
        rs = []
        if self._sensors:
            rs += ["rays", "rays_self"]
        if self.render_on and video:
            rs += ["video"]
        if rs:
            self._visual(body, X, shape, name + "_p", rgba, rs, label)

    def _static_geom(self, body, X, shape, name, mat, owner, vis=None):
        """A static surface: a Rover-facing copy (half the material's friction:
        the Rover's BIG_MU makes the pair the material's) and an object-facing
        copy (BIG_MU: an object's own copy sets its floor pair)."""
        pl = self.plant
        g1 = pl.RegisterCollisionGeometry(body, X, shape, name + "_rf",
                                          self._rigid_props(mat.friction / 2, _res(shape)))
        g2 = pl.RegisterCollisionGeometry(body, X, shape, name + "_of", self._rigid_props(BIG_MU, _res(shape)))
        self._groups["rf"].append(g1)
        self._groups["of_static"].append(g2)
        self._gid[g1] = (owner, name, True)
        self._gid[g2] = (owner, name, True)
        lab = self._label(owner, mat.name)
        Xv, sv = vis if vis is not None else (X, shape)
        self._sensed(body, Xv, sv, name, mat.rgba, lab)

    def _add_static(self, b):
        world = self.plant.world_body()
        Xb = _X(b.pos, b.quat)
        for i, sh in enumerate(b.shapes):
            self._static_geom(world, Xb @ _X(sh.pos, sh.quat), _shape(sh), f"{b.name}_{i}",
                              b.material, b.name)

    def _dyn_geoms(self, body, b, shapes_X, rover_mu, obj_mu, rigid=True):
        pl = self.plant
        lab = self._label(b.name, b.material.name)
        ids = []
        for i, (X, shp, part) in enumerate(shapes_X):
            g1 = pl.RegisterCollisionGeometry(body, X, shp, f"{part}_rf", self._rigid_props(rover_mu, _res(shp)))
            g2 = pl.RegisterCollisionGeometry(body, X, shp, f"{part}_of", self._rigid_props(obj_mu, _res(shp)))
            self._groups["rf"].append(g1)
            self._groups["of_dyn"].append(g2)
            self._gid[g1] = (b.name, part, rigid)
            self._gid[g2] = (b.name, part, rigid)
            ids += [g1, g2]
            self._sensed(body, X, shp, part, b.material.rgba, lab)
        self._dyn_bodies.setdefault(b.name, []).extend(ids)
        return ids

    def _obj_mu(self, b):
        return S.pair_friction(self.scene, b.material, self.scene.floor) / 2

    def _add_free(self, b):
        body = self.plant.AddRigidBody(b.name, _body_inertia(b))
        self._free[b.name] = (body, b)
        self._dyn_geoms(body, b, [(_X(sh.pos, sh.quat), _shape(sh), f"{b.name}_{i}")
                                  for i, sh in enumerate(b.shapes)],
                        b.material.friction / 2, self._obj_mu(b))

    def _add_kinematic(self, b):
        vol = sum(_volume(sh) for sh in b.shapes)
        M = SpatialInertia.Zero()
        for sh in b.shapes:
            M += CalcSpatialInertia(_shape(sh), KIN_MASS / vol).ReExpress(
                _X(sh.pos, sh.quat).rotation()).Shift(-np.asarray(sh.pos, float))
        body = self.plant.AddRigidBody(b.name, M)
        self._kin[b.name] = (body, b)
        ids = self._dyn_geoms(body, b, [(_X(sh.pos, sh.quat), _shape(sh), f"{b.name}_{i}")
                                        for i, sh in enumerate(b.shapes)],
                              b.material.friction / 2, self._obj_mu(b))
        self._groups["kin_of"] += ids[1::2]          # the object-facing copies

    def _add_soft(self, b):
        """A compliant layer: hydroelastic, a compliant box whose medial
        surface lies `thickness` below its top (pressure E d / thickness, A1's
        construction); point, the same box with a soft point stiffness.
        Calibrated to soft.sink_mm (soft_calibration)."""
        world = self.plant.world_body()
        sh = b.shapes[0]
        lx, ly, lz = sh.size
        top = b.pos[2] + lz / 2
        th = b.soft["thickness"]
        if self._soft_override is not None:
            param, d = self._soft_override
        else:
            cal = soft_calibration(self.P, self.scene, b, self.point, self.variant, self.tyre_value)
            param, d = cal["value"], cal["dissipation_s_per_m"]
            self.calibrated_sink_mm = cal["measured_mm"]
            self.calibration[f"soft:{b.name}"] = cal
        mu = b.material.friction / 2
        # Both variants: a 2*th box whose top is the layer's top. Point contact
        # measures a box's depth to its NEAREST face, so the layer's own box
        # (H2's 20 mm shag) flipped its normal once the tyre sank past half its
        # thickness and dropped the wheel to the floor (3.337, H2-point.error.json).
        X = _X(b.pos, b.quat) @ RigidTransform([0.0, 0.0, lz / 2 - th])   # in the body's own frame
        shp = Box(lx, ly, 2 * th)
        if self.variant == "hydroelastic":
            props = _props(mu, hydro="compliant", modulus=param, res=min(0.02, th), d=d)
        else:
            props = _props(mu, k=param, d=d)
        g = self.plant.RegisterCollisionGeometry(world, X, shp, b.name + "_rf", props)
        self._groups["rf"].append(g)
        self._gid[g] = (b.name, b.name, False)
        self._sensed(world, _X(b.pos, b.quat), Box(lx, ly, lz), b.name,
                     b.material.rgba, self._label(b.name, b.material.name))

    def _chain_joint(self, mi, name, parent, X_P, child, X_C, damping, R_J=None):
        """A ball joint (BallRpyJoint: singular at pitch +/-90 degrees; Drake 1.58's
        pydrake has no BallQuaternionJoint). R_J turns both joint frames so the
        rotation the piece can make largest is never the joint's pitch: a
        cable's twist is the roll, a cloth tile's in-plane shear the pitch."""
        pl = self.plant
        if R_J is not None:
            X_P, X_C = X_P @ RigidTransform(R_J), X_C @ RigidTransform(R_J)
        Fp = pl.AddFrame(FixedOffsetFrame(name + "_p", parent.body_frame(), X_P))
        Fc = pl.AddFrame(FixedOffsetFrame(name + "_c", child.body_frame(), X_C))
        pl.AddJoint(BallRpyJoint(name, Fp, Fc, damping=damping))
        return Fp, Fc

    def _add_cloth(self, b):
        """F3: a sheet as a comb of rigid tiles (a spine along x, ribs along
        y) on ball joints, joint damping deform.damping, bending stiffness
        deform.bend_stiffness as a rotational bushing; a ball as one sphere."""
        pl = self.plant
        mi = pl.AddModelInstance(b.name)
        dfm = b.deform
        rov_mu, obj_mu = b.material.friction / 2, self._obj_mu(b)
        if dfm["form"] == "ball":
            body = pl.AddRigidBody(b.name, mi, _body_inertia(b))
            self._free[b.name] = (body, b)
            self._dyn_geoms(body, b, [(RigidTransform(), _shape(b.shapes[0]), b.name)],
                            rov_mu, obj_mu, rigid=False)
            self._chains[b.name] = {"kind": "ball", "bodies": [body], "resolution": 2 * b.shapes[0].size[0]}
            return
        lx, ly, t = b.shapes[0].size
        res = min(CLOTH_TILE_M, dfm["max_resolution"])
        nx, ny = max(1, int(math.ceil(lx / res - 1e-9))), max(1, int(math.ceil(ly / res - 1e-9)))
        sx, sy = lx / nx, ly / ny
        m = b.mass / (nx * ny)
        G = UnitInertia.SolidBox(sx, sy, t)
        tiles = {}
        j0 = ny // 2
        for i in range(nx):
            for j in range(ny):
                tb = pl.AddRigidBody(f"{b.name}_t{i}_{j}", mi, SpatialInertia(m, np.zeros(3), G))
                tiles[i, j] = tb
                self._dyn_geoms(tb, b, [(RigidTransform(), Box(sx, sy, t), f"{b.name}_t{i}_{j}")],
                                rov_mu, obj_mu, rigid=False)
        kb = dfm.get("bend_stiffness", 0.0)
        damp = dfm.get("damping", 0.0)
        for i in range(nx):
            for j in range(ny):
                if (i, j) == (0, j0):
                    continue
                # The joint's axes: x the bend, y the tile's normal (in-plane
                # shear, which cloth hardly makes, takes the singular pitch),
                # z the twist about the strip (3.337.G: the twist on the pitch
                # reached 90 degrees)
                if j == j0:      # a spine joint (strip along x) bends about the tile's y
                    par, X_P, X_C = tiles[i - 1, j], RigidTransform([sx / 2, 0, 0]), RigidTransform([-sx / 2, 0, 0])
                    R_J = RotationMatrix(np.array([[0.0, 0, 1], [1, 0, 0], [0, 1, 0]]))
                else:            # a rib joint (strip along y) bends about the tile's x
                    if j > j0:
                        par, X_P, X_C = tiles[i, j - 1], RigidTransform([0, sy / 2, 0]), RigidTransform([0, -sy / 2, 0])
                    else:
                        par, X_P, X_C = tiles[i, j + 1], RigidTransform([0, -sy / 2, 0]), RigidTransform([0, sy / 2, 0])
                    R_J = RotationMatrix.MakeXRotation(math.pi / 2)
                Fp, Fc = self._chain_joint(mi, f"{b.name}_j{i}_{j}", par, X_P, tiles[i, j], X_C, damp, R_J)
                if kb > 0:
                    pl.AddForceElement(LinearBushingRollPitchYaw(Fp, Fc, [kb, kb, kb], [0, 0, 0],
                                                                 [0, 0, 0], [0, 0, 0]))
        Rb = C.quat_to_mat(b.quat)
        root = np.asarray(b.pos, float) + Rb @ np.array([-lx / 2 + sx / 2, -ly / 2 + sy / 2 + j0 * sy, 0.0])
        self._chains[b.name] = {"kind": "sheet", "tiles": tiles, "root": tiles[0, j0],
                                "resolution": max(sx, sy),
                                "root_X": _X(root, b.quat)}

    def _add_cable(self, b):
        """F3: a chain of capsules along deform.path on ball joints, joint
        damping deform.damping, bending and twist stiffness as a bushing."""
        pl = self.plant
        mi = pl.AddModelInstance(b.name)
        dfm = b.deform
        pts = _resample(np.asarray(dfm["path"], float), min(CABLE_SEG_M, dfm["max_segment"]))
        r = dfm["diameter"] / 2
        segs = list(zip(pts[:-1], pts[1:]))
        m = b.mass / len(segs)
        rov_mu, obj_mu = b.material.friction / 2, self._obj_mu(b)
        bodies, Xs, lens = [], [], []
        for k, (a, c) in enumerate(segs):
            L = float(np.linalg.norm(c - a))
            ax = (c - a) / L
            # the capsule's frame: z along the segment, origin at its middle
            zc = ax
            xc = np.cross([0, 0, 1.0], zc)
            xc = xc / np.linalg.norm(xc) if np.linalg.norm(xc) > 1e-9 else np.array([1.0, 0, 0])
            R = RotationMatrix(np.stack([xc, np.cross(zc, xc), zc], axis=1))
            Xs.append(RigidTransform(R, (a + c) / 2))
            G = UnitInertia.SolidCapsule(r, L, [0, 0, 1.0])
            cb = pl.AddRigidBody(f"{b.name}_s{k}", mi, SpatialInertia(m, np.zeros(3), G))
            bodies.append(cb)
            lens.append(L)
            self._dyn_geoms(cb, b, [(RigidTransform(), Capsule(r, L), f"{b.name}_s{k}")],
                            rov_mu, obj_mu, rigid=True)      # ADAPTER.md: only soft and cloth are not rigid
        kb, kt = dfm.get("bend_stiffness", 0.0), dfm.get("twist_stiffness", 0.0)
        for k in range(1, len(bodies)):
            # the joint at the shared end: the parent's +z end, the child's -z end,
            # the child frame turned to the parent's at the zero pose
            X_P = RigidTransform([0, 0, lens[k - 1] / 2])
            X_rel = Xs[k - 1].InvertAndCompose(Xs[k])           # child in parent
            X_C = RigidTransform(X_rel.rotation().inverse(), [0, 0, -lens[k] / 2])
            # the joint's x the segment's axis (z): twist is the roll, which has
            # no singularity; y the segment's x, horizontal for a cable on the
            # floor: the out-of-plane bend, which gravity and the floor resist,
            # is the pitch; z the segment's y: the in-plane bend is the yaw
            # (3.337.G: with the twist on the pitch, a wheel rolling the cable
            # twisted two segments 90 degrees apart and the joint locked)
            R_J = RotationMatrix(np.array([[0.0, 1, 0], [0, 0, 1], [1, 0, 0]]))
            Fp, Fc = self._chain_joint(mi, f"{b.name}_j{k}", bodies[k - 1], X_P, bodies[k], X_C,
                                       dfm.get("damping", 0.0), R_J)
            if kb > 0 or kt > 0:
                pl.AddForceElement(LinearBushingRollPitchYaw(Fp, Fc, [kt, kb, kb], [0, 0, 0],
                                                             [0, 0, 0], [0, 0, 0]))
        self._chains[b.name] = {"kind": "cable", "bodies": bodies, "root": bodies[0], "root_X": Xs[0],
                                "lens": lens, "resolution": max(lens)}

    def _add_rover(self):
        P, pt, pl = self.P, self.point, self.plant
        R = P["rover"]
        mm = C.mass_model(P, pt)
        self.rover_mi = pl.AddModelInstance("rover")
        ch = mm["chassis"]
        Ic = RotationalInertia(*ch["inertia"])
        self.chassis_body = pl.AddRigidBody("chassis", self.rover_mi,
                                            SpatialInertia.MakeFromCentralInertia(ch["mass"], ch["com"], Ic))
        cb = self.chassis_body
        lab = self._label("rover", "rover")
        self._rover_labels = {}
        self._part_shape = {}            # Rover GeometryId -> (kind, dims) for hydroelastic depths
        for part in R["collision"]:
            if part["type"] == "box":
                lo, hi = np.array(part["min"]), np.array(part["max"])
                X, shp = RigidTransform((lo + hi) / 2), Box(*(hi - lo))
            else:
                X, shp = RigidTransform(part["centre"]), Cylinder(part["radius"], part["length"])
            g = pl.RegisterCollisionGeometry(cb, X, shp, "rover_" + part["name"], self._chassis_props(BIG_MU))
            self._part_shape[g] = (("box", tuple((hi - lo) / 2)) if part["type"] == "box"
                                   else ("cylinder", (part["radius"], part["length"] / 2)))
            self._groups["rover"].append(g)
            self._gid[g] = ("rover", part["name"], True)
        # The Rover as rays (include_self) and the video see it: the URDF's
        # visual CAD meshes (the orchestrator, 2026-12-05: E1b's key is the
        # meshes), each link its own label `rover/<link>`; the two links that
        # move with the lens are `rover/pt_head`, which the sensor layer
        # looks through (sensors.SELF_SKIP, reference.CAMERA_LINKS).
        self_r = (["rays_self"] if self._sensors else []) + (["video"] if self.render_on else [])
        vis = _urdf_visuals(P) if self_r else {}
        for link, (X_BV, f) in vis.items():
            if "wheel" in link:
                continue
            part = "pt_head" if link in _CAMERA_LINKS else link
            plab = self._label(f"rover/{part}", "rover")
            self._rover_labels[plab] = part
            # The links that move with the lens are drawn for the video only: the
            # sensor layer looks through them (sensors.SELF_SKIP, re-casting each
            # ray from past the hit) and reference.py leaves them out, so a ray
            # that never meets them gives the same answer without the re-casts,
            # whose every-ray-its-own-origin made the camera cast 35 s a frame.
            rs = [r for r in self_r if r != "rays_self"] if link in _CAMERA_LINKS else self_r
            if rs:
                self._visual(cb, X_BV, Mesh(str(f)), "mesh_" + link, (0.25, 0.25, 0.28, 1.0), rs, plab)
        w = R["wheel"]
        driven = C.driven_wheels(pt)
        self._acts, self._wjoints, self.wheel_bodies = {}, {}, {}
        self._free_acts = {}
        self._wheel_gid = {}
        for n, (x, y, z) in C.wheel_positions(P).items():
            wm = mm["wheels"][n]
            Iw = RotationalInertia(wm["inertia_radial"], wm["inertia_spin"], wm["inertia_radial"])
            wb = pl.AddRigidBody(f"wheel_{n}", self.rover_mi,
                                 SpatialInertia.MakeFromCentralInertia(wm["mass"], np.zeros(3), Iw))
            self.wheel_bodies[n] = wb
            Xc = RigidTransform(RotationMatrix.MakeXRotation(math.pi / 2))     # cylinder axis z -> y
            cyl = Cylinder(w["radius"], w["width"])
            g = pl.RegisterCollisionGeometry(wb, Xc, cyl, f"tyre_{n}", self._tyre_props(BIG_MU))
            self._groups["rover"].append(g)
            self._gid[g] = ("rover", n, True)
            self._wheel_gid[g] = n
            self._part_shape[g] = ("cylinder", (w["radius"], w["width"] / 2))
            if self_r:
                plab = self._label(f"rover/{n}", "rover")
                self._rover_labels[plab] = n
                if n in _WHEEL_LINK and _WHEEL_LINK[n] in vis:
                    X_BV, f = vis[_WHEEL_LINK[n]]
                    X_WV = RigidTransform(X_BV.rotation(), X_BV.translation() - np.array([x, y, z]))
                    self._visual(wb, X_WV, Mesh(str(f)), f"mesh_{n}", (0.12, 0.12, 0.13, 1.0), self_r, plab)
                else:        # the middle wheels: the CAD fuses them; cylinders, as reference.py
                    self._visual(wb, Xc, cyl, f"mesh_{n}", (0.12, 0.12, 0.13, 1.0), self_r, plab)
            if self.render_on:
                self._visual(wb, RigidTransform(), Box(w["radius"] * 1.6, w["width"] + 0.002, 0.008),
                             f"stripe_{n}", (1.0, 0.85, 0.1, 1.0), ["video"], lab)
            F = pl.AddFrame(FixedOffsetFrame(f"axle_{n}", cb.body_frame(), RigidTransform([x, y, z])))
            j = pl.AddJoint(RevoluteJoint(f"joint_{n}", F, wb.body_frame(), [0.0, 1.0, 0.0],
                                          damping=0.0 if n in driven else w["free_damping"]))
            self._wjoints[n] = j
            arm = wm["armature"]                  # amendment 12: common.mass_model (0 on an undriven wheel)
            if n in driven:
                a = pl.AddJointActuator(f"motor_{n}", j, effort_limit=pt["tau_max"])
                a.set_controller_gains(PdControllerGains(p=0.0, d=pt["kv"]))
                self._acts[n] = a
                if arm > 0:
                    # amendment 12: on DRIVEN wheels only (an undriven wheel keeps its bare
                    # inertia and free_damping). Drake's reflected inertia rho^2 I_r on the
                    # joint, in the mass matrix (JointActuator::reflected_inertia); params
                    # gives it at the wheel, so rho = 1
                    a.set_default_rotor_inertia(arm)
                    a.set_default_gear_ratio(1.0)

    def _filters(self):
        g = self._groups
        fm = self.sg.collision_filter_manager()
        rover = GeometrySet(g["rover"])
        rf = GeometrySet(g["rf"])
        ofs, ofd = GeometrySet(g["of_static"]), GeometrySet(g["of_dyn"])
        decl = (CollisionFilterDeclaration()
                .ExcludeWithin(rover)
                .ExcludeWithin(rf)
                .ExcludeWithin(ofs)
                .ExcludeBetween(rover, GeometrySet(g["of_static"] + g["of_dyn"]))
                .ExcludeBetween(rf, GeometrySet(g["of_static"] + g["of_dyn"])))
        if g["kin_of"]:
            decl.ExcludeBetween(GeometrySet(g["kin_of"]), ofs)
        fm.Apply(decl)
        # a deformable body never collides with itself
        for name, ids in self._dyn_bodies.items():
            if name in self._chains and self._chains[name]["kind"] != "ball":
                fm.Apply(CollisionFilterDeclaration().ExcludeWithin(GeometrySet(ids)))

    def _set_chains(self):
        pl = self.plant
        for name, c in self._chains.items():
            if c["kind"] == "ball":
                b = self.scene.body(name)
                pl.SetFreeBodyPose(self.pc, c["bodies"][0], _X(b.pos, b.quat))
            else:
                pl.SetFreeBodyPose(self.pc, c["root"], c["root_X"])

    def _set_kinematic(self, t):
        self._cl_key = None              # the state changes outside a step: no cached contacts
        pl = self.plant
        from pydrake.multibody.math import SpatialVelocity
        for name, (body, b) in self._kin.items():
            pos, quat, v, w = S.kinematic_pose(b, t)
            pl.SetFreeBodyPose(self.pc, body, _X(pos, quat))
            pl.SetFreeBodySpatialVelocity(self.pc, body,
                                          SpatialVelocity(np.asarray(w, float), np.asarray(v, float)))

    # -- ADAPTER.md: driving ------------------------------------------------------
    def set_wheels(self, w_left, w_right):
        # the desired-state port spans every actuator of the instance, in
        # JointActuatorIndex order (the gearbox-only ones' entries are unused)
        order = sorted(list(self._acts.items()) + list(self._free_acts.items()),
                       key=lambda kv: int(kv[1].index()))
        na = len(order)
        for k, (n, _a) in enumerate(order):
            if n in self._acts:
                self._xd[na + k] = float(w_left if n[0] == "L" else w_right)
        self._xd_port.FixValue(self.pc, self._xd)

    def step(self, n=1):
        n = int(n)
        if self._kin:
            for _ in range(n):
                self._set_kinematic(self.k * DT)
                self.k += 1
                self.sim.AdvanceTo(self.k * DT)
        else:
            self.k += n
            self.sim.AdvanceTo(self.k * DT)
        self.time = self.k * DT

    # -- ADAPTER.md: getters --------------------------------------------------------
    def _pose(self, body):
        X = self.plant.EvalBodyPoseInWorld(self.pc, body)
        q = X.rotation().ToQuaternion()
        rpy = RollPitchYaw(X.rotation())
        p = X.translation()
        return X, {"x": float(p[0]), "y": float(p[1]), "z": float(p[2]),
                   "roll": float(rpy.roll_angle()), "pitch": float(rpy.pitch_angle()),
                   "yaw": float(rpy.yaw_angle()),
                   "quat": (float(q.w()), float(q.x()), float(q.y()), float(q.z()))}

    def chassis(self):
        _, d = self._pose(self.chassis_body)
        V = self.plant.EvalBodySpatialVelocityInWorld(self.pc, self.chassis_body)
        v, w = V.translational(), V.rotational()
        d.update(vx=float(v[0]), vy=float(v[1]), vz=float(v[2]),
                 wx=float(w[0]), wy=float(w[1]), wz=float(w[2]))
        return d

    def _normals(self):
        nf = {n: 0.0 for n in C.WHEELS}
        for c in self._contact_list():
            if c["a_part"] in nf:
                nf[c["a_part"]] += c["force"]
        return nf

    def wheels(self):
        u = self._net_port.Eval(self.pc)
        nf = self._normals()
        out = {}
        for n in C.WHEELS:
            j = self._wjoints[n]
            a = self._acts.get(n)
            out[n] = {"angle": float(j.get_angle(self.pc)), "speed": float(j.get_angular_rate(self.pc)),
                      "torque": float(u[a.input_start()]) if a is not None else 0.0,
                      "normal": float(nf[n]), "driven": a is not None}
        return out

    def imu(self):
        """The solver's own acceleration of the chassis (the plant's body
        spatial accelerations port), carried to rover.imu.pos; specific force
        and rate in the body frame."""
        b = self.chassis_body
        A = self._acc_port.Eval(self.pc)[int(b.index())]
        X = self.plant.EvalBodyPoseInWorld(self.pc, b)
        V = self.plant.EvalBodySpatialVelocityInWorld(self.pc, b)
        R = X.rotation().matrix()
        r = R @ np.asarray(self.P["rover"]["imu"]["pos"], float)
        w, al, a0 = V.rotational(), A.rotational(), A.translational()
        a = a0 + np.cross(al, r) + np.cross(w, np.cross(w, r))
        g = np.array([0.0, 0.0, -self.P["gravity"]])
        f = R.T @ (a - g)
        gy = R.T @ w
        return {"acc": tuple(float(v) for v in f), "gyro": tuple(float(v) for v in gy)}

    def _contact_list(self):
        """Every contact now. Cached per step (contacts(), wheels()' normal
        forces and max_penetration() all read it each step; the contact
        results change only when the state does, and the state changes only in
        step() or before the first one)."""
        key = (self.k, self.context.get_time())
        if getattr(self, "_cl_key", None) == key:
            return self._cl
        self._cl = self._contact_list_now()
        self._cl_key = key
        return self._cl

    def _contact_list_now(self):
        cr = self.plant.get_contact_results_output_port().Eval(self.pc)
        out = []
        for i in range(cr.num_point_pair_contacts()):
            info = cr.point_pair_contact_info(i)
            pp = info.point_pair()
            A, B = self._gid.get(pp.id_A), self._gid.get(pp.id_B)
            if A is None or B is None:
                continue
            f = np.asarray(info.contact_force())            # on B, in W
            n_BA = np.asarray(pp.nhat_BA_W)
            fn = abs(float(f @ n_BA))
            out.append(self._contact(A, B, info.contact_point(), n_BA, float(pp.depth), fn))
        nh = cr.num_hydroelastic_contacts()
        if nh:
            qo = self.sg.get_query_output_port().Eval(self.sgc)
            for i in range(nh):
                info = cr.hydroelastic_contact_info(i)
                cs = info.contact_surface()
                M, N = self._gid.get(cs.id_M()), self._gid.get(cs.id_N())
                if M is None or N is None:
                    continue
                F = info.F_Ac_W()                            # on M's body, at the centroid
                f = np.asarray(F.translational())
                mesh = cs.tri_mesh_W() if cs.is_triangle() else cs.poly_mesh_W()
                # the faces' normals point out of N into M (ContactSurface)
                nrm = sum(mesh.area(k) * np.asarray(mesh.face_normal(k)) for k in range(mesh.num_faces()))
                nrm = np.asarray(nrm, float) / (np.linalg.norm(nrm) + 1e-300)
                fn = abs(float(f @ nrm))
                depth = self._hydro_depth(qo, cs, mesh)
                out.append(self._contact(M, N, cs.centroid(), nrm, depth, fn))
        return out

    def _hydro_depth(self, qo, cs, mesh):
        """A tyre (compliant) against rigid geometry: the contact surface lies
        inside the tyre; its depth is the deepest surface vertex inside the
        tyre's cylinder. Compliant-compliant (a soft layer) pairs are not
        rigid and report their deepest vertex the same way where a tyre is
        one side, else 0."""
        ids = (cs.id_M(), cs.id_N())
        own = [g for g in ids if g in self._part_shape]
        if not own:
            return 0.0
        V = np.array([mesh.vertex(k) for k in range(mesh.num_vertices())])
        X = qo.GetPoseInWorld(own[0]).inverse()
        Vg = (X.rotation().matrix() @ V.T).T + X.translation()
        kind, dims = self._part_shape[own[0]]
        if kind == "cylinder":          # axis z in the geometry frame
            r, hl = dims
            d = np.minimum(r - np.hypot(Vg[:, 0], Vg[:, 1]), hl - np.abs(Vg[:, 2]))
        else:                           # a box, half extents
            d = np.min(np.asarray(dims)[None, :] - np.abs(Vg), axis=1)
        return float(max(0.0, d.max()))

    @staticmethod
    def _contact(A, B, pos, n_BA, depth, fn):
        """One contact, the Rover's side as `a` when it is one side."""
        (oa, pa, ra), (ob, pb, rb) = A, B
        n = np.asarray(n_BA, float)
        if ob == "rover" and oa != "rover":
            (oa, pa, ra), (ob, pb, rb), n = (ob, pb, rb), (oa, pa, ra), -n
        name_a = f"rover/{pa}" if oa == "rover" else oa
        name_b = f"rover/{pb}" if ob == "rover" else ob
        return {"a": name_a, "b": name_b, "a_part": pa, "b_part": pb,
                "pos": tuple(float(v) for v in pos), "normal": tuple(float(v) for v in n),
                "depth": float(depth), "force": float(fn), "rigid": bool(ra and rb)}

    def contacts(self):
        return [dict(c) for c in self._contact_list() if c["a"].startswith("rover/")]   # copies: the cache stays the cache

    def max_penetration(self):
        return max((c["depth"] for c in self._contact_list() if c["rigid"]), default=0.0)

    def body(self, name):
        if name in self._free:
            return self._pose(self._free[name][0])[1]
        if name in self._kin:
            return self._pose(self._kin[name][0])[1]
        if name in self._chains:
            c = self._chains[name]
            return self._pose(c.get("root") or c["bodies"][0])[1]
        raise KeyError(name)

    def points(self, name):
        c = self._chains[name]
        pl = self.plant
        if c["kind"] == "sheet":
            return np.array([pl.EvalBodyPoseInWorld(self.pc, tb).translation()
                             for _, tb in sorted(c["tiles"].items())])
        if c["kind"] == "ball":
            return np.array([pl.EvalBodyPoseInWorld(self.pc, c["bodies"][0]).translation()])
        pts = []
        for k, (cb, L) in enumerate(zip(c["bodies"], c["lens"])):
            X = pl.EvalBodyPoseInWorld(self.pc, cb)
            if k == 0:
                pts.append(X @ np.array([0, 0, -L / 2]))
            pts.append(X @ np.array([0, 0, L / 2]))
        return np.array(pts)

    def contact_slopes(self):
        """Amendment 8: {"1x", "4x"} N/m, one wheel's floor contact at 1x and 4x
        its weight share (slope_calibration); None on a rigid run."""
        if self.tyre_value is None:
            return None
        return dict(slope_calibration(self.P, self.point, self.variant, self.tyre_value))

    def drop_peak(self):
        """Amendment 10: {"p", "wheel", "peak_t", "settle_t"} (drop_calibration);
        None on a rigid run."""
        if self.tyre_value is None:
            return None
        e = drop_calibration(self.P, self.point, self.variant, self.tyre_value)
        return {k: e[k] for k in ("p", "wheel", "peak_t", "settle_t")}

    def deform_info(self, name):
        c = self._chains[name]
        model = {"sheet": "comb of rigid tiles on BallRpyJoints (F3 approximation)",
                 "ball": "one rigid sphere (F3 approximation of a balled sock)",
                 "cable": "chain of capsules on BallRpyJoints (F3 approximation)"}[c["kind"]]
        return {"model": model, "resolution": round(float(c["resolution"]), 9)}   # arc-length float noise

    # -- rays, depth, render ----------------------------------------------------------
    def _camera(self, renderer, W, H, f, near, far, cx=None, cy=None):
        # pixel i spans [i, i + 1): checked against analytic rays
        info = CameraInfo(W, H, f, f, W / 2.0 if cx is None else cx, H / 2.0 if cy is None else cy)
        core = RenderCameraCore(renderer, info, ClippingRange(near * 0.5, far + 1.0), RigidTransform())
        return DepthRenderCamera(core, DepthRange(near, far)), ColorRenderCamera(core, False)

    def _clusters(self, D, idx, depth=0):
        """Split rays (unit dirs) from one origin into groups each within
        RAY_SPLIT_RAD of its mean direction."""
        m = D[idx].mean(axis=0)
        nm = np.linalg.norm(m)
        if nm > 1e-6:
            m = m / nm
            ang = np.arccos(np.clip(D[idx] @ m, -1, 1))
            if ang.max() <= RAY_SPLIT_RAD or len(idx) == 1:
                return [(m, idx)]
        if depth > 6:
            return [(D[i], np.array([i])) for i in idx]
        # split by the dominant axis of their spread
        spread = D[idx].max(axis=0) - D[idx].min(axis=0)
        k = int(np.argmax(spread))
        mid = np.median(D[idx, k])
        a, b = idx[D[idx, k] <= mid], idx[D[idx, k] > mid]
        if len(a) == 0 or len(b) == 0:
            a, b = idx[: len(idx) // 2], idx[len(idx) // 2:]
        return self._clusters(D, a, depth + 1) + self._clusters(D, b, depth + 1)

    def cast_rays(self, origins, dirs, max_range, include_self=False):
        """Drake's own ray casting: depth and label images rendered through
        the rays (RenderEngineVtk on the CPU). Each group of rays from one
        origin is split into cones of at most RAY_SPLIT_RAD; each cone is one
        pinhole camera on its mean direction with PIX_RAD pixels (capped at
        RAY_MAX_PX a side). A ray reads its pixel: range = depth / cos(angle
        off the axis), inverse depth interpolated bilinearly between the four
        pixels around it when they lie on one surface (exact for a plane),
        else the nearest pixel's. The label image names the hit body and its
        material."""
        o = np.atleast_2d(np.asarray(origins, float))
        d = np.atleast_2d(np.asarray(dirs, float))
        d = d / np.linalg.norm(d, axis=1, keepdims=True)
        n = len(o)
        dist = np.full(n, np.inf)
        body = np.array([""] * n, dtype=object)
        mat = np.array([""] * n, dtype=object)
        if n == 0:
            return dist, body, mat
        renderer = "rays_self" if include_self else "rays"
        qo = self.sg.get_query_output_port().Eval(self.sgc)
        wf = self.sg.world_frame_id()
        near, far = 0.002, float(max_range) + 0.5
        keys = np.round(o, 7)
        _, inv = np.unique(keys, axis=0, return_inverse=True)
        inv = np.asarray(inv).reshape(-1)
        for g in range(inv.max() + 1):
            gi = np.where(inv == g)[0]
            origin = o[gi[0]]
            for axis, ids in self._clusters(d, gi):
                zc = axis
                up = np.array([0.0, 0.0, 1.0]) if abs(zc[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
                xc = np.cross(zc, up)
                xc /= np.linalg.norm(xc)
                yc = np.cross(zc, xc)
                Dz = d[ids] @ zc
                tx, ty = (d[ids] @ xc) / Dz, (d[ids] @ yc) / Dz
                lat = _lattice(tx, ty)
                if lat is not None:
                    # the rays are a pinhole grid on this axis: a camera with exactly
                    # that grid, so every ray passes through a pixel centre, where the
                    # rasteriser samples (a silhouette edge is then the ray's own)
                    f, W, H, cx, cy = lat
                else:
                    f = 1.0 / math.tan(PIX_RAD)
                    mx, my = float(np.abs(tx).max()), float(np.abs(ty).max())
                    lim = (RAY_MAX_PX - 4) / 2.0
                    if f * max(mx, my) > lim:
                        f = lim / max(mx, my)
                    W = 2 * int(math.ceil(f * mx)) + 4
                    H = 2 * int(math.ceil(f * my)) + 4
                    cx, cy = W / 2.0, H / 2.0
                dc, cc = self._camera(renderer, W, H, f, near, far, cx, cy)
                X = RigidTransform(RotationMatrix(np.stack([xc, yc, zc], axis=1)), origin)
                depth = np.array(qo.RenderDepthImage(dc, wf, X).data, dtype=float)[:, :, 0]
                label = np.array(qo.RenderLabelImage(cc, wf, X).data)[:, :, 0]
                u = f * tx + cx - 0.5                 # continuous pixel coordinates (centres at ints)
                v = f * ty + cy - 0.5
                i0 = np.clip(np.floor(u).astype(int), 0, W - 2)
                j0 = np.clip(np.floor(v).astype(int), 0, H - 2)
                a, b = np.clip(u - i0, 0, 1), np.clip(v - j0, 0, 1)
                q = np.stack([depth[j0, i0], depth[j0, i0 + 1], depth[j0 + 1, i0], depth[j0 + 1, i0 + 1]], 1)
                L = np.stack([label[j0, i0], label[j0, i0 + 1], label[j0 + 1, i0], label[j0 + 1, i0 + 1]], 1)
                ni = np.clip(np.rint(u).astype(int), 0, W - 1)
                nj = np.clip(np.rint(v).astype(int), 0, H - 1)
                zn = depth[nj, ni]
                ln = label[nj, ni]
                with np.errstate(divide="ignore", invalid="ignore"):
                    ok = (np.all(np.isfinite(q) & (q > 0), axis=1) & np.all(L == L[:, :1], axis=1)
                          & ((q.max(1) - q.min(1)) < 0.05 * q.min(1) + 0.02))
                    w4 = np.stack([(1 - a) * (1 - b), a * (1 - b), (1 - a) * b, a * b], 1)
                    zi = 1.0 / np.sum(w4 / q, axis=1)
                z = np.where(ok, zi, zn)
                z = np.where(z == 0, near, z)           # nearer than the near plane
                rng = z / Dz
                hit = np.isfinite(rng) & (rng <= max_range)
                for k, ri, hi, lab in zip(ids, rng, hit, ln):
                    if not hi:
                        continue
                    nm = self._labels.get(int(lab))
                    if nm is None:
                        continue
                    if nm[0] == "rover" and not include_self:
                        continue
                    dist[k] = ri
                    body[k], mat[k] = nm
        return dist, body, mat

    def depth_image(self, pos, rot, hfov_deg, width, height, near, far):
        """Native depth: RenderDepthImage from a pinhole at pos, rot's columns
        ahead, left, up; m along the optical axis, inf outside near..far
        (Drake reports nearer than `near` as 0: turned to inf here). The
        Rover is not in this renderer, as in cast_rays without include_self."""
        rot = np.asarray(rot, float)
        ahead, left, upv = rot[:, 0], rot[:, 1], rot[:, 2]
        X = RigidTransform(RotationMatrix(np.stack([-left, -upv, ahead], axis=1)), np.asarray(pos, float))
        f = width / 2.0 / math.tan(math.radians(hfov_deg) / 2)
        dc, _ = self._camera("rays", int(width), int(height), f, near, far)
        qo = self.sg.get_query_output_port().Eval(self.sgc)
        img = np.array(qo.RenderDepthImage(dc, self.sg.world_frame_id(), X).data, dtype=np.float32)[:, :, 0]
        img[(img <= 0) | ~np.isfinite(img)] = np.inf
        return img

    def render(self, cam):
        if not self.render_on:
            raise RuntimeError("built without render=True")
        key = (cam["width"], cam["height"], cam["fovy_deg"])
        if getattr(self, "_ccam_key", None) != key:
            info = CameraInfo(cam["width"], cam["height"], math.radians(cam["fovy_deg"]))
            core = RenderCameraCore("video", info, ClippingRange(0.01, 50.0), RigidTransform())
            self._ccam, self._ccam_key = ColorRenderCamera(core, False), key
        qo = self.sg.get_query_output_port().Eval(self.sgc)
        img = qo.RenderColorImage(self._ccam, self.sg.world_frame_id(), _look_at(cam["pos"], cam["target"]))
        return np.array(img.data, dtype=np.uint8)[:, :, :3].copy()

    # -- the rest ------------------------------------------------------------------------
    def state_bytes(self):
        return (struct.pack("<d", self.context.get_time())
                + np.asarray(self.plant.GetPositionsAndVelocities(self.pc), dtype=np.float64).tobytes())

    def settings(self):
        tyre = self.calibration.get("tyre")
        return {"engine": "drake", "variant": self.variant, "dt": DT, "drake": _drake_version(),
                "contact_model": MODELS[self.variant], "discrete_contact_approximation": APPROX,
                "solver": "SAP", "point_stiffness": K_POINT, "hunt_crossley_dissipation": HC,
                "tyre_hydroelastic_modulus_rigid": E_RIGID, "tyre_resolution_hint": TYRE_RES,
                "compliance": self.point["compliance"],
                "compliant_variants": list(self.COMPLIANT_VARIANTS),
                "not_compliant": self.NOT_COMPLIANT_WHY,
                "tyre_parameter": None if tyre is None else tyre["parameter"],
                "tyre_value": self.tyre_value,
                "compliant_hunt_crossley_dissipation": COMPLIANT_HC if self.tyre_value is not None
                and self.variant == "point" else None,
                "compliant_deflection_m": self.calibrated_deflection,
                "calibrated_sink_mm": self.calibrated_sink_mm,
                "motor": "JointActuator PD (Kp 0, Kd kv, effort limit tau_max), implicit in SAP",
                "friction": "pair = 2ab/(a+b); Rover BIG_MU, surfaces' Rover copies at mu/2",
                "big_mu": BIG_MU, "kinematic_mass": KIN_MASS,
                "rays": "RenderEngineVtk depth + label images", "ray_pixel_deg": math.degrees(PIX_RAD),
                "cloth": "comb of rigid tiles on BallRpyJoints (F3 approximation)",
                "cable": "chain of capsules on BallRpyJoints (F3 approximation)",
                "imu": "plant body spatial accelerations (the solver's)", "threads": 1}

    def close(self):
        self.sim = None
        self.diagram = None


def _drake_version():
    try:
        from importlib.metadata import version
        return version("drake")
    except Exception:       # pragma: no cover
        return "unknown"
