# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (section 3.347): Project Chrono 10.0.0 (conda-forge's `pychrono`,
core API only) behind R1's adapter contract (harness/ADAPTER.md). Every
setting and its documentation is in SETTINGS.md next to this file; in short:

* two variants, each a separate recorded run (3.332's departure on F1):
  `nsc` (non-smooth contact: complementarity, the solver Barzilai-Borwein,
  rigid) and `smc` (smooth contact: a penalty force, the Hooke model);
* the Rover is seven `ChBody`s built from params.json through common.py:
  the chassis, six wheels each on a `ChLinkLockRevolute` about the body's y;
* the motor (F2): per driven wheel a `ChLinkRSDA` whose torque functor the
  ENGINE calls inside every step: tau = clip(kv (w_target - w), +/- tau_max).
  It is an explicit servo (Chrono's RSDA carries no Jacobian for a functor),
  so the step is chosen from the chatter margin h < (I + armature) / kv;
* P's compliance axis: the Rover's contact material is calibrated so the
  Rover at rest sinks params.json's static deflection (SMC: Kn of the Hooke
  model, NSC: the material's compliance), cached;
* rays (E1, E7): `ChCollisionSystem.RayHit`, the engine's own ray test;
  `include_self` hits a fixed "ghost" body carrying the URDF's CAD meshes;
* cloth: a grid of thin boxes joined by `ChLinkTSDA`s; cables: a chain of
  capsules on spherical joints; a kinematic body: a heavy body set to
  scenes.kinematic_pose (pose and velocity) before every step.
No number in this file is one params.json holds: everything is read from it.
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

import pychrono.core as ch  # noqa: E402

import common as C  # noqa: E402
import scenes as S  # noqa: E402

HERE = Path(__file__).resolve().parent
ENGINE = "chrono"
V = ch.ChVector3d

# -- the engine's own settings (SETTINGS.md section 1-2; none is a params.json number) ----
STEP_LADDER = (1e-4, 5e-5, 2e-5, 1e-5, 5e-6)   # the servo's chatter margin picks from it
STEP_FRACTION = 0.5            # h <= this x (I + armature) / kv, the lightest driven wheel
ENVELOPE, MARGIN = 1e-3, 5e-4  # m: Chrono's collision envelope and margin, tuned to mm features
NSC_SOLVER_ITERS = 200
NSC_RECOVERY_SPEED = 5.0       # m/s: SetMaxPenetrationRecoverySpeed (Chrono's default 0.6 caps a compliant
                               # contact's force: a soft layer crept to the floor under it)
BIG_MU = 1e4                   # the Rover's own coefficient: Chrono composes friction by min,
                               # so a tyre's pair is the surface's coefficient
KN_RIGID = 1e7                 # N/m: SMC's "rigid" Hooke stiffness (0.6 microns of sink a wheel)
GN_RIGID = 2000.0              # N s/m
KN_SOFT_FLEX = 2e5             # N/m: a flex piece's own (cloth cells, cable links) Hooke stiffness
GN_SOFT_FLEX = 50.0
ZETA_RET = 0.3                 # SMC compliant contact's damping ratio (amendment 10, one value)
PROBE_DAMP = 0.25              # a probe's wheel damper, as a fraction of the chatter margin
ZETA_CAL = 3.0                 # a calibration's damping ratio: a static sink needs no rock
SETTLE_CAL_S = 2.5             # s at rest for a calibration
CAL_DT = 1e-4                  # s: a probe at rest with the servos idle needs no chatter margin
DEF_TOL = 0.02
FLOOR_HALF = 15.0
FLOOR_THICK = 1.0
HEAVY_KG = 1000.0              # a kinematic body's mass (it is reset every step)
_IDQ = (1.0, 0.0, 0.0, 0.0)
_S2 = math.sqrt(0.5)
RX_NEG90 = (_S2, -_S2, 0.0, 0.0)   # rotates z to +y: Chrono's cylinder/capsule axis is its z
FAM_ROVER, FAM_FLEX, FAM_GHOST = 1, 2, 3
GHOST_OFFSET = np.array([0.0, 0.0, 1000.0])   # m: where the CAD-mesh ghost lives (include_self rays)
WHEEL_LINKS = {"left_up_wheel_link": "L0", "left_down_wheel_link": "L2",
               "right_up_wheel_link": "R0", "right_down_wheel_link": "R2"}
HEAD_LINKS = ("pt_link2", "pt_camera_link")


def _q(q):
    w, x, y, z = q
    n = math.sqrt(w * w + x * x + y * y + z * z)
    return (w / n, x / n, y / n, z / n)


def _qmul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (aw * bw - ax * bx - ay * by - az * bz, aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw)


def _cq(q):
    return ch.ChQuaterniond(*_q(q))


def _frame(pos, quat=_IDQ):
    return ch.ChFramed(V(*pos), _cq(quat))


def _v3(v) -> np.ndarray:
    return np.array([v.x, v.y, v.z])


def _qtuple(rot) -> tuple:
    return (rot.e0, rot.e1, rot.e2, rot.e3)


# -- the shapes' mass properties (uniform density) --------------------------------------

def _hull_facets(pts: np.ndarray):
    """The triangular facets of a small convex hull, by brute force: each
    supporting plane's coplanar vertices ordered around the facet and fanned,
    outward orientation: [(i, j, k)]."""
    n = len(pts)
    ctr = pts.mean(axis=0)
    seen, out = set(), []
    for i in range(n):
        for j in range(i + 1, n):
            for k in range(j + 1, n):
                nrm = np.cross(pts[j] - pts[i], pts[k] - pts[i])
                ln = np.linalg.norm(nrm)
                if ln < 1e-12:
                    continue
                nrm = nrm / ln
                d = (pts - pts[i]) @ nrm
                if (d > 1e-9).any() and (d < -1e-9).any():
                    continue
                on = np.nonzero(abs(d) <= 1e-9)[0]
                key = tuple(on)
                if key in seen:
                    continue
                seen.add(key)
                if (pts[i] - ctr) @ nrm < 0:
                    nrm = -nrm
                c = pts[on].mean(axis=0)
                u = pts[on[0]] - c
                u = u / np.linalg.norm(u)
                w = np.cross(nrm, u)
                ang = np.arctan2((pts[on] - c) @ w, (pts[on] - c) @ u)
                ring = on[np.argsort(ang)]            # counter-clockwise about the outward normal
                for t in range(1, len(ring) - 1):
                    out.append((int(ring[0]), int(ring[t]), int(ring[t + 1])))
    return out


def _tet_props(a, b, c, d):
    """(volume, centroid, inertia about the origin) of one tetrahedron."""
    M = np.array([a - d, b - d, c - d])
    vol = abs(np.linalg.det(M)) / 6.0
    cen = (a + b + c + d) / 4.0
    pts = np.array([a, b, c, d])
    # second moments: vol/20 (sum_i x_i x_i^T + (sum x)(sum x)^T)
    s = pts.sum(axis=0)
    cov = vol / 20.0 * (pts.T @ pts + np.outer(s, s))
    I = np.eye(3) * np.trace(cov) - cov
    return vol, cen, I


def _shape_props(sh) -> tuple:
    """(volume, centroid, inertia tensor about the centroid at density 1) of a
    scenes.Shape in its own frame."""
    if sh.kind == "box":
        lx, ly, lz = sh.size
        v = lx * ly * lz
        return v, np.zeros(3), np.diag([ly * ly + lz * lz, lx * lx + lz * lz, lx * lx + ly * ly]) * v / 12.0
    if sh.kind == "sphere":
        r = sh.size[0]
        v = 4 / 3 * math.pi * r ** 3
        return v, np.zeros(3), np.eye(3) * 0.4 * v * r * r
    if sh.kind == "cylinder":
        r, L = sh.size
        v = math.pi * r * r * L
        return v, np.zeros(3), np.diag([v * (3 * r * r + L * L) / 12.0] * 2 + [v * r * r / 2.0])
    if sh.kind == "capsule":
        r, L = sh.size
        vc, vs = math.pi * r * r * L, 4 / 3 * math.pi * r ** 3
        v = vc + vs
        izz = vc * r * r / 2.0 + vs * 0.4 * r * r
        ixx = (vc * (3 * r * r + L * L) / 12.0 + vs * (0.4 * r * r + (L / 2.0) ** 2 * 0.0)
               + vs * (L * L / 4.0 + 3 * L * r / 8.0))
        return v, np.zeros(3), np.diag([ixx, ixx, izz])
    pts = np.asarray(sh.vertices, dtype=float)
    ctr = pts.mean(axis=0)
    vol, mom, I0 = 0.0, np.zeros(3), np.zeros((3, 3))
    for i, j, k in _hull_facets(pts):
        v, c, I = _tet_props(pts[i] - ctr, pts[j] - ctr, pts[k] - ctr, np.zeros(3))
        vol += v
        mom += v * c
        I0 += I
    cen = mom / vol
    Ic = I0 - vol * (np.dot(cen, cen) * np.eye(3) - np.outer(cen, cen))
    return vol, cen + ctr, Ic


def _rot(q) -> np.ndarray:
    return C.quat_to_mat(q)


def _compose_inertia(body):
    """A free body's (mass, COM in the body frame, inertia about the COM in
    the body frame) for uniform density over its shapes."""
    props = []
    for sh in body.shapes:
        v, cen, I = _shape_props(sh)
        R = _rot(sh.quat)
        props.append((v, np.asarray(sh.pos) + R @ cen, R @ I @ R.T))
    vol = sum(p[0] for p in props)
    com = sum(p[0] * p[1] for p in props) / vol
    dens = body.mass / vol
    I = np.zeros((3, 3))
    for v, c, Ic in props:
        d = c - com
        I += dens * (Ic + v * (np.dot(d, d) * np.eye(3) - np.outer(d, d)))
    return body.mass, com, I


# -- the CAD meshes (the include_self rays) ----------------------------------------------

def _rpy_mat(r, p, y):
    return C.quat_to_mat(C.rpy_to_quat(r, p, y))


def cad_visuals(P: dict) -> list[dict]:
    """The URDF's visual meshes at the zero pose in the BODY frame
    (base_footprint lowered to the wheel bottoms' plane, ADAPTER.md):
    [{link, file, pos, rot (3x3), wheel}], a wheel mesh in the world frame
    of the Rover at rest (it is not turned with the wheel: the ghost is rigid)."""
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
        M = np.eye(4) if link not in joints else world(joints[link][0]) @ joints[link][1]
        memo[link] = M
        return M
    wheel_z = next(world(l)[2, 3] for l, (_, _, t) in joints.items()
                   if t == "continuous" and "wheel" in l)
    lift = R["wheel"]["radius"] - wheel_z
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
            out.append({"link": name, "file": str((base / mesh.get("filename")).resolve()),
                        "pos": M[:3, 3].copy(), "rot": M[:3, :3].copy(),
                        "wheel": WHEEL_LINKS.get(name)})
    return out


def read_stl(path) -> tuple:
    """(vertices (N,3), triangles (M,3) int) of a Wavefront OBJ (the URDF's
    meshes are .obj, or .stl in the upstream Rover repo: binary or ASCII)."""
    path = Path(path)
    if path.suffix.lower() == ".obj":
        verts, tris = [], []
        for ln in path.read_text().splitlines():
            t = ln.split()
            if not t:
                continue
            if t[0] == "v":
                verts.append([float(x) for x in t[1:4]])
            elif t[0] == "f":
                idx = [int(x.split("/")[0]) for x in t[1:]]
                idx = [i - 1 if i > 0 else len(verts) + i for i in idx]
                for k in range(1, len(idx) - 1):
                    tris.append([idx[0], idx[k], idx[k + 1]])
        return np.asarray(verts, dtype=float), np.asarray(tris, dtype=int)
    data = path.read_bytes()
    tris = None
    if len(data) >= 84:
        n = struct.unpack("<I", data[80:84])[0]
        if 84 + 50 * n == len(data):
            rec = np.frombuffer(data[84:], dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)),
                                                           ("a", "<u2")]))
            tris = rec["v"].astype(float)
    if tris is None:
        vs = [[float(t) for t in ln.split()[1:4]] for ln in data.decode().splitlines()
              if ln.strip().startswith("vertex")]
        tris = np.array(vs, dtype=float).reshape(-1, 3, 3)
    flat = tris.reshape(-1, 3)
    uniq, inv = np.unique(np.round(flat, 7), axis=0, return_inverse=True)
    return uniq, inv.reshape(-1, 3)


# -- the servo functor (called by the engine inside every step) ------------------------------

class Servo(ch.TorqueFunctor):
    """One wheel's joint torque. Driven: the native velocity servo
    tau = clip(kv (target - speed), +/- tau_max) (F2). Undriven: free
    damping. The angle is unwrapped here (the encoder)."""

    def __init__(self, kv, tau_max, damping):
        super().__init__()
        self.kv, self.tau_max, self.damping = kv, tau_max, damping
        self.target = 0.0
        self.last = 0.0
        self.angle = 0.0
        self._raw = None

    def evaluate(self, time, rest_angle, angle, vel, link):
        if not (math.isfinite(angle) and math.isfinite(vel)):
            self.last = 0.0               # a blown-up state: the harness sees it in chassis(), not a raise
            return 0.0
        if self._raw is None:
            self.angle = angle
        else:
            d = angle - self._raw
            d -= 2 * math.pi * round(d / (2 * math.pi))
            self.angle += d
        self._raw = angle
        if self.kv > 0.0:
            t = self.kv * (self.target - vel)
            t = max(-self.tau_max, min(self.tau_max, t))
        else:
            t = -self.damping * vel
        self.last = t
        return t


class _Report(ch.ReportContactCallback):
    def __init__(self):
        super().__init__()
        self.items = []

    def OnReportContact(self, pA, pB, plane, distance, eff_radius, forces, torques, a, b, off):
        self.items.append((np.array([pA.x, pA.y, pA.z]), np.array([pB.x, pB.y, pB.z]),
                           np.array([plane[0, 0], plane[1, 0], plane[2, 0]]), float(distance),
                           float(forces.x), ch.CastToChBody(a).GetName(), ch.CastToChBody(b).GetName()))
        return True


class _Pairs(ch.AddContactCallback):
    """Chrono's documented extension point for a contact's composite material
    (ChContactContainer::AddContactCallback): called by the engine for every
    contact before the solver. It sets, per pair, (1) the pair friction: the
    Rover's tyre takes the other surface's own coefficient and an object
    pair params.json overrides takes scenes.pair_friction exactly; (2) the
    contact's softness: the two bodies' compliances in series (a rigid body's
    is the engine's rigid default), the Rover's from P's compliance axis and
    a soft layer's from its calibration; (3) SMC's damping from a damping
    ratio on a wheel's share of the Rover's mass."""

    def __init__(self, sim):
        super().__init__()
        self.sim = sim
        self.error = None
        self._mu = {}
        self.cnt_prev, self.cnt_now = {}, {}      # contact points per body pair: last step, this step

    def new_step(self):
        self.cnt_prev, self.cnt_now = self.cnt_now, {}

    def OnAddContact(self, ci, mat):
        try:
            sim = self.sim
            na = ch.CastToChBody(ci.modelA.GetContactable()).GetName()
            nb = ch.CastToChBody(ci.modelB.GetContactable()).GetName()
            ma, mb = sim.meta[na], sim.meta[nb]
            key = (na, nb)
            mu = self._mu.get(key)
            if mu is None:
                if ma["kind"] == "rover" and mb["kind"] != "rover":
                    mu = mb["mat"].friction if mb["mat"] is not None else BIG_MU
                elif mb["kind"] == "rover" and ma["kind"] != "rover":
                    mu = ma["mat"].friction if ma["mat"] is not None else BIG_MU
                elif ma["mat"] is not None and mb["mat"] is not None:
                    mu = S.pair_friction(sim.scene, ma["mat"], mb["mat"])
                else:
                    mu = BIG_MU
                self._mu[key] = mu
            ca = sim._c_rigid if ma["c"] is None else ma["c"]
            cb = sim._c_rigid if mb["c"] is None else mb["c"]
            c = ca + cb
            if ma["c"] is not None or mb["c"] is not None:
                # a pair's compliance is the pair's, not each contact point's: Bullet gives a
                # cylinder on a plane 2 to 4 points that come and go, and a spring per point
                # would change the pair's stiffness with them. The pair's stiffness is shared
                # over the points it had the step before (SETTINGS.md).
                self.cnt_now[key] = self.cnt_now.get(key, 0) + 1
                c = c * max(1, self.cnt_prev.get(key, 3))
            if sim.smc:
                m = ch.CastToChContactMaterialCompositeSMC(mat)
                m.mu_eff = mu
                kn = 1.0 / c
                soft = ma["c"] is not None or mb["c"] is not None
                if soft:
                    zeta = max(z for z in (ma["zeta"], mb["zeta"]) if z is not None) \
                        if (ma["zeta"] is not None or mb["zeta"] is not None) else 1.0
                    if ma["kind"] in ("cloth", "cable") or mb["kind"] in ("cloth", "cable"):
                        gn = GN_SOFT_FLEX
                    else:
                        gn = 2.0 * zeta * math.sqrt(kn * sim.point["mass"] / len(C.WHEELS))
                else:
                    gn = GN_RIGID
                m.kn, m.gn, m.kt, m.gt = kn, gn, 0.4 * kn, 0.5 * gn
            else:
                m = ch.CastToChContactMaterialCompositeNSC(mat)
                m.static_friction = m.sliding_friction = mu
                if c > 0.0 and (ma["c"] is not None or mb["c"] is not None):
                    zeta = max(z for z in (ma["zeta"], mb["zeta"]) if z is not None) \
                        if (ma["zeta"] is not None or mb["zeta"] is not None) else 1.0
                    m.compliance = m.complianceT = c
                    # NSC's damping is Rayleigh-like (R = alpha K, alpha in s): a ratio zeta
                    # on a wheel's share of the mass is alpha = 2 zeta sqrt(m c)
                    m.dampingf = 2.0 * zeta * math.sqrt(sim.point["mass"] / len(C.WHEELS) * c)
        except Exception as e:      # a director cannot raise into the step
            self.error = self.error or e


# -- the Sim -----------------------------------------------------------------------------------

class Sim:
    ENGINE = ENGINE
    VARIANTS = ("nsc", "smc")
    COMPLIANT = True
    COMPLIANT_VARIANTS = ("smc",)
    NOT_COMPLIANT_WHY = {"nsc": "Chrono's NSC contact compliance is a constraint softness (a cfm "
                                "term with Rayleigh-like damping), not a linear spring: at a fixed "
                                "c the Rover's sink changes with the step h (a probe: 10 mm at "
                                "1e-4 s, 4.9 mm at 5e-5 s), and under Chrono's default penetration "
                                "recovery speed (0.6 m/s) it crept without bound. A per-step "
                                "calibration worked for a soft layer (section 2) but was not done "
                                "for the tyres, whose probes (amendments 8 and 10) would be needed "
                                "for each of the ladder's steps; NSC runs rigid only (SETTINGS.md)"}
    CAN_RENDER = False          # pychrono.core has no renderer on conda-forge (no irrlicht, vsg, sensor)
    CAN_DEPTH = False           # the sensor layer casts rays (RayHit)
    RAYS = "cast"

    def __init__(self, P, scene, point, *, variant="nsc", pose=(0.0, 0.0, 0.0), seed=0,
                 render=False, _cal=None):
        if variant not in self.VARIANTS:
            raise ValueError(f"unknown variant {variant!r}")
        self.P, self.scene, self.point, self.variant, self.seed = P, scene, point, variant, seed
        self.smc = variant == "smc"
        if point["compliance"] != "rigid" and not C.compliant_variant(type(self), variant):
            raise ValueError(f"variant {variant!r} runs rigid only: {self.NOT_COMPLIANT_WHY[variant]}")
        self.calibration = {}
        self.calibrated_sink_mm = None
        self.mm = C.mass_model(P, point)
        self.step_within_margin = True
        self.probe = _cal is not None             # a calibration or probe Sim (no servo, no ghost)
        self.dt = self._pick_dt() if _cal is None else _cal.get("dt", CAL_DT)
        if _cal is not None:                      # a calibration run: no recursion
            self.tyre_p = _cal["tyre"]
            self.soft_p = dict(_cal["soft"])
            self.zeta_ret = _cal.get("zeta", ZETA_RET)
            self.static_deflection = 0.0
        else:
            self.zeta_ret = ZETA_RET
            cal = tyre_calibration(P, point, variant)
            self.tyre_p = None if cal is None else cal["value"]
            self.static_deflection = 0.0 if cal is None else float(cal["measured_m"])
            if cal is not None:
                self.calibration["tyre"] = cal
            self.soft_p = {}
            if sum(b.kind == "soft" for b in scene.bodies) > 1:
                raise ValueError("one soft layer a scene (calibrated_sink_mm is one number)")
            for b in scene.bodies:
                if b.kind == "soft":
                    sc = soft_calibration(P, scene, b, point, variant, self.tyre_p,
                                          self.static_deflection, dt=None if self.smc else self.dt)
                    self.soft_p[b.name] = sc["value"]
                    self.calibration[f"soft:{b.name}"] = sc
                    self.calibrated_sink_mm = 1000.0 * sc["measured_m"]
        self._deform = {}
        self._slopes = None
        self._drop = None
        self._build(pose)

    # -- step ----------------------------------------------------------------------------

    def _pick_dt(self) -> float:
        """The largest step on the ladder under the servo's chatter margin
        (I + armature) / kv of the lightest driven wheel (ADAPTER.md F2)."""
        pt, mm = self.point, self.mm
        if pt["kv"] <= 0:
            return STEP_LADDER[0]
        margin = min((mm["wheels"][n]["inertia_spin"] + mm["wheels"][n]["armature"]) / pt["kv"]
                     for n in C.driven_wheels(pt))
        for h in STEP_LADDER:
            if h <= STEP_FRACTION * margin:
                return h
        self.step_within_margin = False        # no ladder step fits: recorded in settings()
        return STEP_LADDER[-1]

    # -- materials ------------------------------------------------------------------------

    def _material(self, mu: float):
        """A contact material of friction mu. Stiffness, damping and the pair
        friction are applied per contact by _Pairs (Chrono composes two
        materials by an arithmetic mean of Kn and the minimum friction; the
        engine's own AddContactCallback replaces that composition, below)."""
        if self.smc:
            m = ch.ChContactMaterialSMC()
            m.SetFriction(mu)
            m.SetRestitution(0.0)
            m.SetYoungModulus(1e8)
            m.SetPoissonRatio(0.3)
            m.SetKn(KN_RIGID)
            m.SetGn(GN_RIGID)
            m.SetKt(0.4 * KN_RIGID)
            m.SetGt(0.5 * GN_RIGID)
            return m
        m = ch.ChContactMaterialNSC()
        m.SetFriction(mu)
        m.SetRestitution(0.0)
        return m

    # -- the model --------------------------------------------------------------------------

    def _build(self, pose):
        P, sc, pt, mm = self.P, self.scene, self.point, self.mm
        s = ch.ChSystemSMC() if self.smc else ch.ChSystemNSC()
        self.sys = s
        s.SetGravitationalAcceleration(V(0.0, 0.0, -P["gravity"]))
        s.SetCollisionSystemType(ch.ChCollisionSystem.Type_BULLET)
        s.SetNumThreads(1, 1, 1)
        ch.ChCollisionModel.SetDefaultSuggestedEnvelope(ENVELOPE)
        ch.ChCollisionModel.SetDefaultSuggestedMargin(MARGIN)
        if self.smc:
            s.SetContactForceModel(ch.ChSystemSMC.Hooke)
            s.UseMaterialProperties(False)        # Kn, Gn as set, not derived from E and nu
        else:
            s.SetSolverType(ch.ChSolver.Type_BARZILAIBORWEIN)
            sol = ch.CastToChIterativeSolverVI(s.GetSolver())
            sol.SetMaxIterations(NSC_SOLVER_ITERS)
            sol.EnableWarmStart(True)
            s.SetMaxPenetrationRecoverySpeed(NSC_RECOVERY_SPEED)
        self._c_rigid = 0.5 / KN_RIGID if self.smc else 0.0   # series: two rigid bodies make KN_RIGID
        self._c_flex = 1.0 / KN_SOFT_FLEX if self.smc else None
        self.meta = {}                 # body name -> dict(label, material, kind, rigid, shapes)
        self.dyn = []                  # bodies whose state is hashed
        self.kin = []                  # (scenes.Body, ChBody)
        self.names = {}
        self._cell_mats = {}
        # the floor (boxes around a patch, so no step is introduced; the plane is a thick box)
        mats = {sc.floor.name: sc.floor}
        if sc.patches:
            F = FLOOR_HALF
            for p in sc.patches[:1]:
                pieces = [("floor_s", sc.floor, (-F, F, -F, p.y0)), ("floor_n", sc.floor, (-F, F, p.y1, F)),
                          ("floor_w", sc.floor, (-F, p.x0, p.y0, p.y1)),
                          ("floor_e", sc.floor, (p.x1, F, p.y0, p.y1)),
                          ("patch0", p.material, (p.x0, p.x1, p.y0, p.y1))]
                for nm, mt, (a0, a1, b0, b1) in pieces:
                    self._fixed_box(nm, "floor", mt, ((a0 + a1) / 2, (b0 + b1) / 2, -FLOOR_THICK / 2),
                                    (a1 - a0, b1 - b0, FLOOR_THICK))
        else:
            self._fixed_box("floor", "floor", sc.floor, (0.0, 0.0, -FLOOR_THICK / 2),
                            (2 * FLOOR_HALF, 2 * FLOOR_HALF, FLOOR_THICK))
        for b in sc.bodies:
            if b.kind in ("static", "soft"):
                self._static_body(b)
            elif b.kind == "free":
                self._free_body(b)
            elif b.kind == "kinematic":
                self._kinematic_body(b)
        for b in sc.bodies:
            if b.kind == "cloth":
                self._cloth(b)
            elif b.kind == "cable":
                self._cable(b)
        self._rover(pose)
        self._ghost = None
        self._ghost_on = False
        if not self.probe:
            self._ghost_body()
        self._ray_bias = 0.0
        self._prev = None
        self._rep = _Report()
        self._pairs = _Pairs(self)
        s.GetContactContainer().RegisterAddContactCallback(self._pairs)
        s.Setup()
        s.Update()
        # Chrono's ray test meets a shape inflated by the collision envelope: measure the
        # bias with one ray straight down onto the floor (its true height is 0)
        coll = s.GetCollisionSystem()
        res = ch.ChRayhitResult()
        if coll.RayHit(V(-FLOOR_HALF / 2, -FLOOR_HALF / 2, 0.5), V(-FLOOR_HALF / 2, -FLOOR_HALF / 2, -0.5), res) \
                and res.hit:
            self._ray_bias = 0.5 - res.dist_factor * 1.0

    def _add_meta(self, body, label, material, kind="scene", rigid=True, shapes=None, c=None,
                  zeta=None, mat=None):
        """c: the body's contact compliance (m/N) in series with its partner's;
        None is the engine's rigid default. zeta: its damping ratio."""
        body.SetName(f"{label}#{len(self.meta)}" if kind in ("cloth", "cable") else label)
        nm = body.GetName()
        assert nm not in self.meta, nm
        self.meta[nm] = {"label": label, "material": material, "kind": kind, "rigid": rigid,
                         "shapes": shapes or [], "body": body, "c": c, "zeta": zeta, "mat": mat}

    def _fixed_box(self, name, label, mat, pos, size):
        b = ch.ChBody()
        b.SetFixed(True)
        b.SetPos(V(*pos))
        b.EnableCollision(True)
        b.AddCollisionShape(ch.ChCollisionShapeBox(self._material(mat.friction), *size), ch.ChFramed())
        b.GetCollisionModel().SetEnvelope(0.0)     # a static shape: no envelope, so a ray meets its surface
        self.sys.Add(b)
        self._add_meta(b, name, mat.name, shapes=[(name, "box", np.asarray(pos), np.eye(3), tuple(size))],
                       mat=mat)
        self.meta[name]["label"] = label

    def _shape(self, mat_ch, sh, pos_rel, quat_rel):
        """Add-on: the Chrono collision shape of a scenes.Shape and its frame
        (Chrono's cylinder and capsule axis is z, as the scene's)."""
        if sh.kind == "box":
            return ch.ChCollisionShapeBox(mat_ch, *sh.size)
        if sh.kind == "cylinder":
            return ch.ChCollisionShapeCylinder(mat_ch, sh.size[0], sh.size[1])
        if sh.kind == "capsule":
            return ch.ChCollisionShapeCapsule(mat_ch, sh.size[0], sh.size[1])
        if sh.kind == "sphere":
            return ch.ChCollisionShapeSphere(mat_ch, sh.size[0])
        pts = ch.vector_ChVector3d()
        for p in sh.vertices:
            pts.push_back(V(*p))
        return ch.ChCollisionShapeConvexHull(mat_ch, pts)

    def _shape_entry(self, i, b, sh, pos, rot):
        return (f"{b.name}:{i}", sh.kind, np.asarray(pos, float), np.asarray(rot, float),
                tuple(sh.size) if sh.kind != "convex" else tuple(np.asarray(sh.vertices).ravel()))

    def _static_body(self, b):
        soft = b.kind == "soft"
        mu = b.material.friction
        mat_ch = self._material(mu)
        body = ch.ChBody()
        body.SetFixed(True)
        body.SetPos(V(*b.pos))
        body.SetRot(_cq(b.quat))
        body.EnableCollision(True)
        entries = []
        for i, sh in enumerate(b.shapes):
            body.AddCollisionShape(self._shape(mat_ch, sh, sh.pos, sh.quat), _frame(sh.pos, sh.quat))
            entries.append(self._shape_entry(i, b, sh, sh.pos, _rot(sh.quat)))
        body.GetCollisionModel().SetEnvelope(0.0)  # a static shape: no envelope (the Rover's has one)
        self.sys.Add(body)
        self._add_meta(body, b.name, b.material.name, rigid=not soft, shapes=entries, mat=b.material,
                       c=self.soft_p.get(b.name) if soft else None,
                       zeta=b.soft["damping_ratio"] if soft else None)
        self.meta[b.name]["kind"] = "soft" if soft else "scene"

    def _free_body(self, b):
        mass, com, I = _compose_inertia(b)
        body = ch.ChBody()
        body.SetMass(mass)
        Rb = _rot(b.quat)
        m33 = ch.ChMatrix33d()
        for r in range(3):
            for c in range(3):
                m33[r, c] = float(I[r, c])
        body.SetInertia(m33)
        body.SetPos(V(*(np.asarray(b.pos) + Rb @ com)))
        body.SetRot(_cq(b.quat))
        body.EnableCollision(True)
        mat_ch = self._material(b.material.friction)
        entries = []
        for i, sh in enumerate(b.shapes):
            p = np.asarray(sh.pos) - com
            body.AddCollisionShape(self._shape(mat_ch, sh, p, sh.quat), _frame(p, sh.quat))
            entries.append(self._shape_entry(i, b, sh, p, _rot(sh.quat)))
        self.sys.Add(body)
        self._add_meta(body, b.name, b.material.name, shapes=entries, mat=b.material)
        self.meta[b.name]["com"] = com
        self.dyn.append(body)

    def _kinematic_body(self, b):
        body = ch.ChBody()
        body.SetMass(HEAVY_KG)
        body.SetInertiaXX(V(HEAVY_KG * 0.1, HEAVY_KG * 0.1, HEAVY_KG * 0.1))
        pos, quat, _, _ = S.kinematic_pose(b, 0.0)
        body.SetPos(V(*pos))
        body.SetRot(_cq(quat))
        body.EnableCollision(True)
        mat_ch = self._material(b.material.friction)
        entries = []
        for i, sh in enumerate(b.shapes):
            body.AddCollisionShape(self._shape(mat_ch, sh, sh.pos, sh.quat), _frame(sh.pos, sh.quat))
            entries.append(self._shape_entry(i, b, sh, sh.pos, _rot(sh.quat)))
        self.sys.Add(body)
        self._add_meta(body, b.name, b.material.name, shapes=entries, mat=b.material)
        self.meta[b.name]["com"] = np.zeros(3)
        self.kin.append((b, body))
        self.dyn.append(body)

    # cloth and cables: documented approximations (F3)

    def _flex_family(self, body):
        m = body.GetCollisionModel()
        m.SetFamily(FAM_FLEX)
        m.DisallowCollisionsWith(FAM_FLEX)

    def _cloth(self, b):
        dm = b.deform
        res_max = dm["max_resolution"]
        mt = b.material
        if dm["form"] == "ball":
            r = b.shapes[0].size[0]
            body = ch.ChBody()
            body.SetMass(b.mass)
            body.SetInertiaXX(V(*([0.4 * b.mass * r * r] * 3)))
            body.SetPos(V(*b.pos))
            body.EnableCollision(True)
            body.AddCollisionShape(ch.ChCollisionShapeSphere(self._material(mt.friction), r),
                                   ch.ChFramed())
            self.sys.Add(body)
            self._add_meta(body, b.name, mt.name, kind="cloth", rigid=False, mat=mt, c=self._c_flex)
            self.meta[body.GetName()]["label"] = b.name
            self.dyn.append(body)
            self._deform[b.name] = {"model": "one rigid sphere (a balled sock's deformation is "
                                             "not represented)", "resolution": 2 * r}
            self._flex_pts = getattr(self, "_flex_pts", {})
            self._flex_pts[b.name] = [body]
            return
        lx, ly, t = b.shapes[0].size
        nx = max(1, int(math.ceil(lx / res_max - 1e-9)))
        ny = max(1, int(math.ceil(ly / res_max - 1e-9)))
        cx, cy = lx / nx, ly / ny
        cell = ch.ChContactMaterialSMC if self.smc else ch.ChContactMaterialNSC
        m_cell = b.mass / (nx * ny)
        Rb = _rot(b.quat)
        bodies = {}
        for i in range(nx):
            for j in range(ny):
                loc = np.array([-lx / 2 + (i + 0.5) * cx, -ly / 2 + (j + 0.5) * cy, 0.0])
                body = ch.ChBody()
                body.SetMass(m_cell)
                body.SetInertiaXX(V(m_cell * (cy * cy + t * t) / 12, m_cell * (cx * cx + t * t) / 12,
                                    m_cell * (cx * cx + cy * cy) / 12))
                body.SetPos(V(*(np.asarray(b.pos) + Rb @ loc)))
                body.SetRot(_cq(b.quat))
                body.EnableCollision(True)
                body.AddCollisionShape(ch.ChCollisionShapeBox(self._material(mt.friction),
                                                              cx, cy, t), ch.ChFramed())
                self.sys.Add(body)
                self._flex_family(body)
                self._add_meta(body, b.name, mt.name, kind="cloth", rigid=False, mat=mt, c=self._c_flex)
                bodies[(i, j)] = (body, loc)
                self.dyn.append(body)
        k = dm["stretch_stiffness"]
        c = dm["damping"] * 100.0
        links = 0
        for (i, j), (b1, l1) in bodies.items():
            for di, dj, w in ((1, 0, 1.0), (0, 1, 1.0), (1, 1, 0.5), (1, -1, 0.5), (2, 0, 0.25),
                              (0, 2, 0.25)):
                other = bodies.get((i + di, j + dj))
                if other is None:
                    continue
                b2, l2 = other
                tsda = ch.ChLinkTSDA()
                tsda.Initialize(b1, b2, False, b1.GetPos(), b2.GetPos())
                tsda.SetRestLength(float(np.linalg.norm(l2 - l1)))
                tsda.SetSpringCoefficient(k * w / max(1.0, math.hypot(di, dj)))
                tsda.SetDampingCoefficient(c * w)
                self.sys.Add(tsda)
                links += 1
        self._flex_pts = getattr(self, "_flex_pts", {})
        self._flex_pts[b.name] = [bodies[key][0] for key in sorted(bodies)]
        self._deform[b.name] = {"model": f"grid of {nx * ny} thin boxes on {links} ChLinkTSDA "
                                         "(stretch, shear, skip-one), bend free",
                                "resolution": max(cx, cy)}

    def _cable(self, b):
        dm = b.deform
        path = np.asarray(dm["path"], float)
        d = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
        seg_max = dm["max_segment"]
        n = max(1, int(math.ceil(d[-1] / seg_max * (1.0 + 1e-6))))   # strictly under the bound
        s = np.linspace(0.0, d[-1], n + 1)
        pts = np.stack([np.interp(s, d, path[:, k]) for k in range(3)], axis=1)
        r = dm["diameter"] / 2.0
        mt = b.material
        mat_ch = self._material(mt.friction)
        m_seg = b.mass / n
        bodies = []
        for i in range(n):
            a, c = pts[i], pts[i + 1]
            L = float(np.linalg.norm(c - a))
            axis = (c - a) / L
            z = np.array([0.0, 0.0, 1.0])
            ax = np.cross(z, axis)
            ang = math.atan2(np.linalg.norm(ax), z @ axis)
            if np.linalg.norm(ax) < 1e-9:
                q = _IDQ if axis[2] > 0 else (0.0, 1.0, 0.0, 0.0)
            else:
                ax = ax / np.linalg.norm(ax)
                q = (math.cos(ang / 2),) + tuple(math.sin(ang / 2) * ax)
            body = ch.ChBody()
            body.SetMass(m_seg)
            izz = 0.5 * m_seg * r * r
            ixx = m_seg * (3 * r * r + L * L) / 12.0
            body.SetInertiaXX(V(ixx, ixx, izz))
            body.SetPos(V(*((a + c) / 2)))
            body.SetRot(_cq(q))
            body.EnableCollision(True)
            body.AddCollisionShape(ch.ChCollisionShapeCapsule(mat_ch, r, L), ch.ChFramed())
            self.sys.Add(body)
            self._flex_family(body)
            self._add_meta(body, b.name, mt.name, kind="cable", rigid=True, mat=mt, c=self._c_flex)
            bodies.append(body)
            self.dyn.append(body)
        for i in range(n - 1):
            j = ch.ChLinkLockSpherical()
            j.Initialize(bodies[i], bodies[i + 1], ch.ChFramed(V(*pts[i + 1]), ch.ChQuaterniond(1, 0, 0, 0)))
            self.sys.Add(j)
        self._flex_pts = getattr(self, "_flex_pts", {})
        self._flex_pts[b.name] = bodies
        self._cable_pts = getattr(self, "_cable_pts", {})
        self._cable_pts[b.name] = pts
        self._deform[b.name] = {"model": f"chain of {n} capsules on ChLinkLockSpherical joints "
                                         "(bending free: a limp cable)",
                                "resolution": float(max(np.linalg.norm(np.diff(pts, axis=0), axis=1)))}

    # the Rover

    def _rover(self, pose):
        P, pt, mm = self.P, self.point, self.mm
        R = P["rover"]
        x, y, yaw = pose
        z = self.scene.start_z
        qy = C.rpy_to_quat(0.0, 0.0, yaw)
        Ry = _rot(qy)
        origin = np.array([x, y, z])
        ch_m = mm["chassis"]
        com = np.asarray(ch_m["com"], float)
        self.com = com
        mat = self._material(BIG_MU)
        body = ch.ChBody()
        body.SetMass(ch_m["mass"])
        body.SetInertiaXX(V(*ch_m["inertia"]))
        body.SetPos(V(*(origin + Ry @ com)))
        body.SetRot(_cq(qy))
        body.EnableCollision(True)
        parts = []
        for c in R["collision"]:
            nm = c["name"]
            if c["type"] == "box":
                lo, hi = np.array(c["min"]), np.array(c["max"])
                ctr = (hi + lo) / 2
                body.AddCollisionShape(ch.ChCollisionShapeBox(mat, *(hi - lo)), _frame(ctr - com))
                parts.append((nm, "box", ctr - com, np.eye(3), tuple(hi - lo)))
            elif c["type"] == "cylinder":
                ctr = np.array(c["centre"])
                body.AddCollisionShape(ch.ChCollisionShapeCylinder(mat, c["radius"], c["length"]),
                                       _frame(ctr - com))
                parts.append((nm, "cylinder", ctr - com, np.eye(3), (c["radius"], c["length"])))
            else:
                raise ValueError(c["type"])
        m = body.GetCollisionModel()
        m.SetFamily(FAM_ROVER)
        m.DisallowCollisionsWith(FAM_ROVER)
        self.sys.Add(body)
        self._add_meta(body, "rover/chassis", "rover", kind="rover", shapes=parts, c=self.tyre_p,
                       zeta=self.zeta_ret)
        self.chassis_body = body
        self.dyn.append(body)
        w = R["wheel"]
        self.servo, self.wbody, self.wlink = {}, {}, {}
        for n, wp in C.wheel_positions(P).items():
            wm = mm["wheels"][n]
            wpos = origin + Ry @ np.asarray(wp)
            wb = ch.ChBody()
            wb.SetMass(wm["mass"])
            wb.SetInertiaXX(V(wm["inertia_radial"], wm["inertia_spin"] + wm["armature"], wm["inertia_radial"]))
            wb.SetPos(V(*wpos))
            wb.SetRot(_cq(qy))
            wb.EnableCollision(True)
            wb.AddCollisionShape(ch.ChCollisionShapeCylinder(mat, w["radius"], w["width"]),
                                 _frame((0, 0, 0), RX_NEG90))
            mdl = wb.GetCollisionModel()
            mdl.SetFamily(FAM_ROVER)
            mdl.DisallowCollisionsWith(FAM_ROVER)
            self.sys.Add(wb)
            self._add_meta(wb, f"rover/{n}", "rover", kind="rover", c=self.tyre_p, zeta=self.zeta_ret,
                           shapes=[(n, "wheel", np.zeros(3), np.eye(3), (w["radius"], w["width"]))])
            self.dyn.append(wb)
            fr = ch.ChFramed(V(*wpos), _cq(_qmul(qy, RX_NEG90)))
            j = ch.ChLinkLockRevolute()
            j.Initialize(body, wb, fr)
            self.sys.Add(j)
            r = ch.ChLinkRSDA()
            r.Initialize(body, wb, fr)
            drv = n in C.driven_wheels(pt)
            if self.probe:
                # a calibration or probe Sim, at CAL_DT, holds every wheel with the same light
                # damper (a quarter of the chatter margin, so it cannot chatter at any kv): the
                # static numbers do not depend on the point's motor, and a free wheel rocks
                f = Servo(PROBE_DAMP * wm["inertia_spin"] / CAL_DT, 1e3, w["free_damping"])
            else:
                f = Servo(pt["kv"] if drv else 0.0, pt["tau_max"], w["free_damping"])
            r.RegisterTorqueFunctor(f)
            self.sys.Add(r)
            self.servo[n], self.wbody[n], self.wlink[n] = f, wb, r
        self.driven = set(C.driven_wheels(pt))
        self.left = [n for n in self.driven if n[0] == "L"]
        self.right = [n for n in self.driven if n[0] == "R"]
        for n, f in self.servo.items():
            f._raw = None

    # -- the interface ---------------------------------------------------------------------

    @property
    def time(self) -> float:
        return float(self.sys.GetChTime())

    def set_wheels(self, w_left, w_right):
        for n in self.left:
            self.servo[n].target = float(w_left)
        for n in self.right:
            self.servo[n].target = float(w_right)

    def step(self, n=1):
        s, dt = self.sys, self.dt
        for i in range(int(n)):
            if i == int(n) - 1:
                self._prev = (self.chassis_body.GetPosDt().x, self.chassis_body.GetPosDt().y,
                              self.chassis_body.GetPosDt().z) + tuple(_v3(self.chassis_body.GetAngVelParent()))
            for b, body in self.kin:
                pos, quat, vel, wv = S.kinematic_pose(b, s.GetChTime())
                body.SetPos(V(*pos))
                body.SetRot(_cq(quat))
                body.SetPosDt(V(*vel))
                body.SetAngVelParent(V(*wv))
            self._pairs.new_step()
            s.DoStepDynamics(dt)
            if self._pairs.error is not None:
                raise RuntimeError(f"contact callback: {self._pairs.error!r}")

    def _origin_state(self):
        b = self.chassis_body
        q = _qtuple(b.GetRot())
        R = _rot(q)
        com = _v3(b.GetPos())
        origin = com - R @ self.com
        w = _v3(b.GetAngVelParent())
        v = _v3(b.GetPosDt()) + np.cross(w, origin - com)
        return origin, q, R, v, w

    def chassis(self) -> dict:
        origin, q, R, v, w = self._origin_state()
        roll, pitch, yaw = C.quat_to_rpy(q)
        return {"x": float(origin[0]), "y": float(origin[1]), "z": float(origin[2]), "roll": roll,
                "pitch": pitch, "yaw": yaw, "quat": tuple(float(t) for t in q),
                "vx": float(v[0]), "vy": float(v[1]), "vz": float(v[2]),
                "wx": float(w[0]), "wy": float(w[1]), "wz": float(w[2])}

    def _raw_contacts(self) -> list:
        self._rep.items = []
        self.sys.GetContactContainer().ReportAllContacts(self._rep)
        return self._rep.items

    def wheels(self) -> dict:
        normals = {n: 0.0 for n in C.WHEELS}
        for _, _, _, dist, fn, na, nb in self._raw_contacts():
            for nm in (na, nb):
                if nm.startswith("rover/") and nm[6:] in normals:
                    normals[nm[6:]] += abs(fn)
        out = {}
        for n in C.WHEELS:
            r = self.wlink[n]
            out[n] = {"angle": float(self.servo[n].angle), "speed": float(r.GetVelocity()),
                      "torque": float(self.servo[n].last) if n in self.driven else 0.0,
                      "normal": normals[n], "driven": n in self.driven}
        return out

    def imu(self) -> dict:
        origin, q, R, v, w = self._origin_state()
        dt = self.dt
        if self._prev is None:
            a_com, alpha = np.zeros(3), np.zeros(3)
        else:
            b = self.chassis_body
            a_com = (_v3(b.GetPosDt()) - np.array(self._prev[:3])) / dt
            alpha = (w - np.array(self._prev[3:])) / dt
        r_w = R @ (np.asarray(self.P["rover"]["imu"]["pos"], float) - self.com)
        a = a_com + np.cross(alpha, r_w) + np.cross(w, np.cross(w, r_w))
        up = np.array([0.0, 0.0, self.P["gravity"]])
        acc = R.T @ (a + up)
        gyr = R.T @ w
        return {"acc": tuple(float(t) for t in acc), "gyro": tuple(float(t) for t in gyr)}

    def _part(self, nm, p_world):
        """The shape of body nm nearest to a world point (a collision's part name)."""
        m = self.meta.get(nm)
        if m is None:
            return nm
        shapes = m["shapes"]
        if len(shapes) <= 1:
            return shapes[0][0] if shapes else nm
        body = m["body"]
        R = _rot(_qtuple(body.GetRot()))
        pl = R.T @ (np.asarray(p_world) - _v3(body.GetPos()))
        best, bn = 1e18, shapes[0][0]
        for name, kind, c, Rs, size in shapes:
            q = Rs.T @ (pl - c)
            if kind == "box":
                dd = np.maximum(np.abs(q) - np.asarray(size) / 2, 0.0)
                d = float(np.linalg.norm(dd))
            elif kind in ("cylinder", "capsule"):
                d = float(max(math.hypot(q[0], q[1]) - size[0], abs(q[2]) - size[1] / 2, 0.0))
            elif kind == "sphere":
                d = float(max(np.linalg.norm(q) - size[0], 0.0))
            else:
                d = float(np.linalg.norm(q))
            if d < best:
                best, bn = d, name
        return bn

    def contacts(self) -> list:
        out = []
        for pA, pB, n, dist, fn, na, nb in self._raw_contacts():
            ma, mb = self.meta.get(na), self.meta.get(nb)
            if ma is None or mb is None:
                continue
            if ma["kind"] == "rover":
                a_, b_, sign, p_a, p_b = (na, ma), (nb, mb), -1.0, pA, pB
            elif mb["kind"] == "rover":
                a_, b_, sign, p_a, p_b = (nb, mb), (na, ma), 1.0, pB, pA
            else:
                continue
            if dist > 1e-7 and abs(fn) < 1e-9:
                continue                      # an envelope contact the solver holds no force on
            soft = b_[1]["kind"] == "cloth" or not b_[1]["rigid"]
            a_part = self._part(a_[0], p_a)
            out.append({"a": f"rover/{a_part}",
                        "b": b_[1]["label"], "a_part": a_part, "b_part": self._part(b_[0], p_b),
                        "pos": tuple(float(t) for t in (p_a + p_b) / 2),
                        "normal": tuple(float(t) for t in sign * n), "depth": float(max(0.0, -dist)),
                        "force": abs(fn), "rigid": not soft})
        return out

    def max_penetration(self) -> float:
        best = 0.0
        for pA, pB, n, dist, fn, na, nb in self._raw_contacts():
            ma, mb = self.meta.get(na), self.meta.get(nb)
            if ma is None or mb is None or not (ma["rigid"] and mb["rigid"]):
                continue
            best = max(best, -dist)
        return float(best)

    def body(self, name) -> dict:
        m = self.meta[name]
        b = m["body"]
        q = _qtuple(b.GetRot())
        R = _rot(q)
        pos = _v3(b.GetPos()) - R @ np.asarray(m.get("com", np.zeros(3)))
        r, pi, y = C.quat_to_rpy(q)
        return {"x": float(pos[0]), "y": float(pos[1]), "z": float(pos[2]), "roll": r, "pitch": pi,
                "yaw": y, "quat": tuple(float(t) for t in q)}

    def points(self, name):
        pts = self._flex_pts[name]
        return np.array([_v3(b.GetPos()) for b in pts])

    def deform_info(self, name) -> dict:
        return dict(self._deform[name])

    # -- rays ------------------------------------------------------------------------------

    def _ghost_body(self):
        """The Rover's CAD meshes, one fixed body in family FAM_GHOST, built
        with the system (a body added after the first step is not in Bullet's
        world): not in a calibration probe, which never casts a ray."""
        if self._ghost is not None:
            return self._ghost
        mat = ch.ChContactMaterialNSC() if not self.smc else ch.ChContactMaterialSMC()
        g = ch.ChBody()
        g.SetFixed(True)
        g.SetPos(V(*GHOST_OFFSET))
        g.EnableCollision(True)
        for v in cad_visuals(self.P):
            verts, tri = read_stl(v["file"])
            mesh = ch.ChTriangleMeshConnected()
            pv, pi = mesh.GetCoordsVertices(), mesh.GetIndicesVertexes()
            # the mesh baked into the ghost's frame (Chrono ignores a static mesh shape's frame)
            for p in verts @ v["rot"].T + v["pos"]:
                pv.push_back(V(*p))
            for t in tri:
                pi.push_back(ch.ChVector3i(int(t[0]), int(t[1]), int(t[2])))
            g.AddCollisionShape(ch.ChCollisionShapeTriangleMesh(mat, mesh, True, False, 0.0),
                                ch.ChFramed())
        w = self.P["rover"]["wheel"]
        for n in ("L1", "R1"):                  # the URDF has no mesh for the middle pair (as MuJoCo's)
            g.AddCollisionShape(ch.ChCollisionShapeCylinder(mat, w["radius"], w["width"]),
                                _frame(C.wheel_positions(self.P)[n], RX_NEG90))
        m = g.GetCollisionModel()
        m.SetFamily(FAM_GHOST)
        # family 0 stays allowed: a ray carries Bullet's default group (the ghost, GHOST_OFFSET
        # above the world, touches nothing)
        m.DisallowCollisionsWith(FAM_ROVER)
        m.DisallowCollisionsWith(FAM_FLEX)
        m.DisallowCollisionsWith(FAM_GHOST)
        self.sys.Add(g)
        self._add_meta(g, "ghost", "rover", kind="ghost")
        self._ghost = g
        return g

    def _set_ghost(self, on: bool):
        if on:
            g = self._ghost_body()
            origin, q, R, v, w = self._origin_state()
            g.SetPos(V(*(origin + GHOST_OFFSET)))
            g.SetRot(_cq(q))
            g.SyncCollisionModels()
            coll = self.sys.GetCollisionSystem()
            coll.PreProcess()                # Bullet takes the ghost's new pose and AABB here
            coll.Run()

    def cast_rays(self, origins, dirs, max_range, include_self=False):
        o = np.asarray(origins, dtype=float).reshape(-1, 3)
        v = np.asarray(dirs, dtype=float).reshape(-1, 3)
        n = len(o)
        dist = np.full(n, np.inf)
        body = np.full(n, "", dtype=object)
        mat = np.full(n, "", dtype=object)
        if n == 0:
            return dist, body, mat
        v = v / np.linalg.norm(v, axis=1, keepdims=True)
        if include_self and self._ghost is None:
            raise RuntimeError("a calibration probe has no CAD ghost (include_self rays)")
        self._set_ghost(include_self)
        coll = self.sys.GetCollisionSystem()
        s = self.sys
        s.Update()
        res = ch.ChRayhitResult()
        for k in range(n):
            start, traveled = o[k], 0.0
            for _ in range(8):
                remaining = max_range - traveled
                if remaining <= 0:
                    break
                end = start + v[k] * remaining
                if not coll.RayHit(V(*start), V(*end), res) or not res.hit:
                    break
                nm = ch.CastToChBody(res.hitModel.GetContactable()).GetName()
                m = self.meta.get(nm)
                d = traveled + res.dist_factor * remaining
                if m is None:
                    break
                if m["kind"] in ("rover", "ghost"):      # the Rover is transparent to the scene's cast
                    traveled = d + 1e-6
                    start = o[k] + v[k] * traveled
                    continue
                # RayHit meets the shape inflated by the collision envelope (a bias of the
                # envelope along the normal, read at build from a ray at the floor): move the
                # hit back to the surface
                cos = abs(float(v[k] @ np.array([res.abs_hitNormal.x, res.abs_hitNormal.y,
                                                 res.abs_hitNormal.z])))
                d += self._ray_bias / max(cos, 0.02)
                if d > max_range:
                    break
                dist[k], body[k], mat[k] = d, m["label"], m["material"]
                break
            if include_self:                              # the CAD meshes, nearest of the two
                reach = min(max_range, dist[k])
                a0 = o[k] + GHOST_OFFSET        # the ghost sits GHOST_OFFSET above the world: only it is there
                if coll.RayHit(V(*a0), V(*(a0 + v[k] * reach)), res) and res.hit:
                    dg = res.dist_factor * reach
                    if dg < dist[k]:
                        dist[k], body[k], mat[k] = dg, f"rover/{self._ghost_part(res)}", "rover"
        return dist, body, mat

    def _ghost_part(self, res) -> str:
        """The Rover part a ghost hit belongs to: the nearest collision shape
        to the hit point, in the chassis frame (wheels by their own position)."""
        p = np.array([res.abs_hitPoint.x, res.abs_hitPoint.y, res.abs_hitPoint.z]) - GHOST_OFFSET
        origin, q, R, v, w = self._origin_state()
        pl = R.T @ (p - origin)
        best, bn = 1e18, "belly"
        for n, wp in C.wheel_positions(self.P).items():
            d = float(np.linalg.norm(pl - np.asarray(wp)))
            if d < self.P["rover"]["wheel"]["radius"] * 1.05 and d < best:
                best, bn = d, n
        if bn in C.WHEELS:
            return bn
        return self._part("rover/chassis", p)

    # -- calibration probes -----------------------------------------------------------------

    def _probe(self, gravity_scale=1.0, gap=None, static=True):
        flat = S.build("H0", self.P, self.point, {"layout": "open"})
        z = flat.start_z if gap is None else gap
        sc = S.Scene(name=flat.name, case=flat.case, floor=flat.floor, bodies=(),
                     start=flat.start, start_z=z, pairs=flat.pairs)
        sim = Sim(self.P, sc, self.point, variant=self.variant, pose=sc.start,
                  _cal={"tyre": self.tyre_p, "soft": {}, "zeta": ZETA_CAL if static else self.zeta_ret})
        sim.sys.SetGravitationalAcceleration(V(0.0, 0.0, -self.P["gravity"] * gravity_scale))
        return sim

    def _cache_key(self, what: str) -> str:
        return f"{what}|{self.point['compliance']}|{self.point['mass']}|{self.point['com_x']}"

    def contact_slopes(self) -> dict:
        """Amendment 8: one wheel's quasi-static floor-contact slope dF/dx at 1x
        and 4x its weight share. Fresh probe Sims (every wheel on the same light
        damper, so the numbers do not depend on the point's motor and are cached
        by compliance, mass and com_x): the Rover parked on H0's flat floor
        with gravity scaled over 0.8-1.2 and 3.2-4.8 of g, five scales each;
        the slope is the least-squares fit of the six wheels' summed normal
        force (mean over 0.3 s) against the chassis' height (its mean over 0.3 s;
        the chassis is level and rigid, so every wheel sinks alike), over six."""
        if self._slopes is None:
            key = self._cache_key("slopes")
            hit = _cal_get(self.P, self.variant, key, 0.0)
            if hit:
                self._slopes = dict(hit["value"])
                return dict(self._slopes)

            def at(scale):
                sim = self._probe(scale)
                sim.step(int(round(SETTLE_CAL_S / sim.dt)))
                Fs, zs, touching = [], [], set()
                for _ in range(30):                  # the means over 0.3 s
                    sim.step(int(round(0.01 / sim.dt)))
                    zs.append(sim.chassis()["z"])
                    F = 0.0
                    for c in sim.contacts():
                        w = c["a"][len("rover/"):]
                        if c["b"] == "floor" and w in C.WHEELS:
                            F += c["force"]
                            touching.add(w)
                    Fs.append(F)
                sim.close()
                if touching != set(C.WHEELS):
                    raise RuntimeError(f"contact_slopes: wheels {sorted(touching)} on the floor "
                                       f"at {scale} g, wanted all six")
                return float(np.mean(Fs)), float(np.mean(zs))
            out = {}
            for name, scales in (("1x", (0.8, 0.9, 1.0, 1.1, 1.2)), ("4x", (3.2, 3.6, 4.0, 4.4, 4.8))):
                pts = [at(sc) for sc in scales]
                F = np.array([p[0] for p in pts])
                sink = -np.array([p[1] for p in pts])         # the sink is the fall of z
                out[name] = float(np.polyfit(sink, F, 1)[0] / len(C.WHEELS))
            self._slopes = out
            _cal_put(self.P, self.variant, key, {"value": out, "target_m": 0.0,
                                                 "parameter": "contact slopes (N/m)"})
        return dict(self._slopes)

    def drop_peak(self) -> dict:
        """Amendment 10: the Rover dropped level from drop_gap onto H0's flat
        floor in its own model; the deepest wheel's FIRST peak depth."""
        if self._drop is None:
            key = self._cache_key("drop")
            hit = _cal_get(self.P, self.variant, key, 0.0)
            if hit:
                self._drop = dict(hit["value"])
                return dict(self._drop)
            gap = self.P["compliance_check"]["drop_gap"]
            sim = self._probe(1.0, gap, static=False)
            t_fall = math.sqrt(2.0 * gap / self.P["gravity"])
            sim.step(int(max(0, round((t_fall - 0.01) / sim.dt))))
            first, best = {}, {n: (0.0, 0.0) for n in C.WHEELS}
            t0 = sim.time
            settle_t = None                      # unscored (ADAPTER.md): not measured here
            sample = max(1, int(round(2e-4 / sim.dt)))
            for _ in range(int(round(0.35 / (sim.dt * sample)))):
                sim.step(sample)
                depth = {w: 0.0 for w in C.WHEELS}
                for c in sim.contacts():
                    w = c["a"][len("rover/"):]
                    if c["b"] == "floor" and w in depth:
                        depth[w] = max(depth[w], c["depth"])
                for w in C.WHEELS:
                    if w in first:
                        continue
                    if depth[w] >= best[w][0]:
                        best[w] = (depth[w], sim.time - t0)
                    elif best[w][0] > 0.0 and depth[w] < best[w][0] - 1e-6:
                        first[w] = best[w]
                if len(first) == len(C.WHEELS):
                    break
            sim.close()
            for w in C.WHEELS:
                first.setdefault(w, best[w])
            wheel = max(first, key=lambda w: first[w][0])
            self._drop = {"p": float(first[wheel][0]), "wheel": wheel,
                          "peak_t": float(first[wheel][1]), "settle_t": settle_t}
            _cal_put(self.P, self.variant, key, {"value": self._drop, "target_m": 0.0,
                                                 "parameter": "the 5 cm drop's first peak"})
        return dict(self._drop)

    # -- state and settings -------------------------------------------------------------------

    def state_bytes(self) -> bytes:
        out = []
        for b in self.dyn:
            out += [*_v3(b.GetPos()), *_qtuple(b.GetRot()), *_v3(b.GetPosDt()), *_v3(b.GetAngVelParent())]
        for n in C.WHEELS:
            out.append(self.servo[n].angle)
        return np.asarray(out, dtype="<f8").tobytes()

    def settings(self) -> dict:
        s = {"engine": ENGINE, "version": _version(), "variant": self.variant, "dt": self.dt,
             "step_within_servo_margin": self.step_within_margin,
             "timestepper": "EULER_IMPLICIT_LINEARIZED (Chrono's default)",
             "collision": "Bullet", "envelope_m": ENVELOPE, "margin_m": MARGIN,
             "rover_friction": BIG_MU,
             "servo": {"type": "ChLinkRSDA with a torque functor the engine calls every step "
                               "(explicit): clip(kv (target - speed), +/- tau_max)",
                       "kv": self.point["kv"], "forcerange": self.point["tau_max"],
                       "driven": sorted(self.driven),
                       "step_fraction_of_chatter_margin": STEP_FRACTION},
             "compliance": self.point["compliance"], "tyre_parameter": self.tyre_p,
             "static_deflection_m": self.static_deflection,
             "calibrated_sink_mm": self.calibrated_sink_mm, "calibration": self.calibration,
             "deform": dict(self._deform),
             "kinematic": f"a {HEAVY_KG:g} kg body set to scenes.kinematic_pose (pose and velocity) "
                          "before every step",
             "imu": "finite difference of the chassis' velocity over the last step, carried to rover.imu.pos",
             "rays": "ChCollisionSystem.RayHit (Bullet); include_self: the CAD meshes on a fixed ghost body"}
        if self.smc:
            s.update({"force_model": "Hooke", "kn_rigid": KN_RIGID, "gn_rigid": GN_RIGID,
                      "tangential": "kt = 0.4 kn, gt = 0.5 gn (OneStep displacement model)"})
        else:
            s.update({"solver": "Barzilai-Borwein", "iterations": NSC_SOLVER_ITERS,
                      "max_penetration_recovery_speed": NSC_RECOVERY_SPEED})
        return s

    def close(self):
        self._ghost = None
        self.sys = None
        self.meta = {}


def _version() -> str:
    try:
        import pychrono
        return str(getattr(pychrono, "__version__", "10.0.0"))
    except Exception:
        return "10.0.0"


def _mat_quat(R) -> tuple:
    R = np.asarray(R, float)
    tr = R[0, 0] + R[1, 1] + R[2, 2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        return _q((0.25 * s, (R[2, 1] - R[1, 2]) / s, (R[0, 2] - R[2, 0]) / s, (R[1, 0] - R[0, 1]) / s))
    i = int(np.argmax(np.diag(R)))
    if i == 0:
        s = math.sqrt(1.0 + R[0, 0] - R[1, 1] - R[2, 2]) * 2
        return _q(((R[2, 1] - R[1, 2]) / s, 0.25 * s, (R[0, 1] + R[1, 0]) / s, (R[0, 2] + R[2, 0]) / s))
    if i == 1:
        s = math.sqrt(1.0 + R[1, 1] - R[0, 0] - R[2, 2]) * 2
        return _q(((R[0, 2] - R[2, 0]) / s, (R[0, 1] + R[1, 0]) / s, 0.25 * s, (R[1, 2] + R[2, 1]) / s))
    s = math.sqrt(1.0 + R[2, 2] - R[0, 0] - R[1, 1]) * 2
    return _q(((R[1, 0] - R[0, 1]) / s, (R[0, 2] + R[2, 0]) / s, (R[1, 2] + R[2, 1]) / s, 0.25 * s))


# -- the calibration cache and the two calibrations ---------------------------------------------

def _cal_path(variant: str) -> Path:
    return C.results_dir(ENGINE) / f"calib-{variant}.json"


def _solver_fp() -> str:
    """What a calibration also depends on beyond params_fingerprint: Chrono's
    version and this adapter's numerical settings."""
    keep = ["pair-compliance-v3", _version(), CAL_DT, ENVELOPE, MARGIN, BIG_MU, KN_RIGID, GN_RIGID, ZETA_CAL,
            NSC_SOLVER_ITERS, NSC_RECOVERY_SPEED, SETTLE_CAL_S]
    return hashlib.sha256(json.dumps(keep).encode()).hexdigest()[:16]


def _cal_get(P, variant, key, target):
    hit = C.cal_load(_cal_path(variant), P, None, variant).get(key)
    if hit and hit.get("solver") == _solver_fp() and abs(hit.get("target_m", -1) - target) < 1e-12:
        return hit
    return None


def _cal_put(P, variant, key, entry):
    t = C.cal_load(_cal_path(variant), P, None, variant)
    t[key] = dict(entry, solver=_solver_fp())
    C.cal_save(_cal_path(variant), P, t, None, variant)


def _secant(measure, target, x0, tol, scale=10.0, iters=12):
    """Solve measure(x) = target for a monotone, nearly power-law x (a
    stiffness: the sink falls as it rises; a compliance: the sink rises).
    Returns (x, measured). Geometric secant on log x."""
    pts = []
    x = x0
    for _ in range(iters):
        y = measure(x)
        pts.append((x, y))
        if abs(y - target) <= tol * target:
            return x, y
        if len(pts) == 1:
            x = x * (target / y) ** (1.0 if y > 0 else 1.0) if y > 0 else x * scale
        else:
            (xa, ya), (xb, yb) = pts[-2], pts[-1]
            if ya <= 0 or yb <= 0 or ya == yb or xa == xb:
                x = xb * (scale if yb < target else 1.0 / scale)
            else:
                p = math.log(yb / ya) / math.log(xb / xa)
                if p < 0.1:                       # a flat or non-monotone pair: step a decade instead
                    x = xb * (scale if yb < target else 1.0 / scale)
                else:
                    x = xb * min(scale, max(1.0 / scale, (target / yb) ** (1.0 / p)))
    best = min(pts, key=lambda t: abs(t[1] - target))
    return best


def _rest_z(P, point, scene, variant, tyre, soft=None, dt=None):
    cal = {"tyre": tyre, "soft": soft or {}, "zeta": ZETA_CAL}
    if dt is not None:
        cal["dt"] = dt
    sim = Sim(P, scene, point, variant=variant, pose=scene.start, _cal=cal)
    sim.set_wheels(0.0, 0.0)
    sim.step(int(round(SETTLE_CAL_S / sim.dt)))
    zs = []
    for _ in range(30):                      # the mean over 0.3 s: what is left of a rock
        sim.step(int(round(0.01 / sim.dt)))
        zs.append(sim.chassis()["z"])
    sim.close()
    return float(np.mean(zs))


def _param_name(variant):
    return "contact compliance c (m/N; SMC: Kn = 1/c per contact, NSC: the material's compliance)"


def _start_val(variant, target_m, tyre=True):
    """A first guess of the softness parameter: SMC's stiffness (small = soft),
    NSC's compliance (large = soft)."""
    return 5e-4


def tyre_calibration(P, point, variant):
    """P's compliance axis: the Rover's contact softness giving the static
    deflection params.json names against the rigid run; cached per mass and
    centre of mass."""
    target = C.static_deflection(P, point)
    if target <= 0:
        return None
    key = f"tyre|{point['compliance']}|{point['mass']}|{point['com_x']}"
    hit = _cal_get(P, variant, key, target)
    if hit:
        return hit
    flat = S.build("H0", P, point, {"layout": "open"})
    z0 = _rest_z(P, point, flat, variant, None)

    def sink(x):
        return z0 - _rest_z(P, point, flat, variant, x)
    x, got = _secant(sink, target, _start_val(variant, target), DEF_TOL)
    if abs(got - target) > DEF_TOL * 2 * target:
        raise RuntimeError(f"tyre calibration did not converge: {got:.5f} m for {target:.5f} m")
    entry = {"parameter": _param_name(variant), "value": x, "target_m": target,
             "measured_m": got, "rigid_rest_z": z0}
    _cal_put(P, variant, key, entry)
    return dict(entry, solver=_solver_fp())


def soft_calibration(P, scene, body, point, variant, tyre, tyre_def, dt=None):
    """A soft layer's softness (damping ratio from params.json) for the asked
    rest sink, net of the tyres' own deflection on hard floor."""
    target = body.soft["sink_mm"] / 1000.0
    key = (f"soft|{scene.name}|{body.name}|{body.soft['sink_mm']}|{point['compliance']}|"
           f"{point['mass']}|{point['com_x']}|{tyre}" + ("" if dt is None else f"|dt{dt}"))
    hit = _cal_get(P, variant, key, target)
    if hit:
        return hit
    top = body.pos[2] + body.shapes[0].size[2] / 2.0
    lone = S.Scene(name=scene.name, case=scene.case, floor=scene.floor, bodies=(body,),
                   start=(body.pos[0], body.pos[1], 0.0), start_z=top, pairs=scene.pairs)

    def sink(x):
        return top - _rest_z(P, point, lone, variant, tyre, {body.name: x}, dt) - (tyre_def or 0.0)
    x, got = _secant(sink, target, _start_val(variant, target), DEF_TOL)
    if abs(got - target) > 0.3 * target:
        raise RuntimeError(f"soft calibration of {body.name} did not converge: {got:.5f} m")
    entry = {"parameter": f"{_param_name(variant)} of {body.name}, damping ratio "
                          f"{body.soft['damping_ratio']}", "value": x, "target_m": target,
             "measured_m": got}
    _cal_put(P, variant, key, entry)
    return dict(entry, solver=_solver_fp())
