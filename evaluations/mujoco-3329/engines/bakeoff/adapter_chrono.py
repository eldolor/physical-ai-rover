# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.A1: Project Chrono (PyChrono 10.0.0) behind the bake-off's adapter
API (ADAPTER.md).

Setup, as Chrono's own documentation and demos recommend it for a small
wheeled robot on rigid ground (recorded in ../chrono/SETUP.md):
* NSC (non-smooth, complementarity) contact, as in Chrono's own rigid
  wheeled-robot demos (demo_ROBOT_Curiosity_Rigid / Viper_Rigid /
  Turtlebot_Rigid): Bullet collision, 2.5 mm envelope and margin; their
  step is 1 ms, but this adapter runs 0.1 ms (DT below): the motor law,
  applied explicitly, is unstable over about 0.13 ms (SETUP.md);
  the solver and integrator SetChronoSolver.py recommends for NSC
  (Barzilai-Borwein, 100 iterations; Euler implicit linearized);
* the motor law from Python before every physics step: a
  ChLinkMotorRotationTorque per driven wheel whose constant torque is set
  to clip(kv (w_cmd - w), +/-tau_max) from the wheel's relative speed at
  the start of the step; middle wheels on plain revolute joints;
* friction: Chrono combines a pair's friction as the MINIMUM of the two
  materials', so every Rover, floor, lip and patch material carries the
  run's friction (pair = run's); in the board scene the floor-board pair
  is set to board.friction per contact by an AddContactCallback (the
  documented way, demo_MBS_callbackNSC), since no pair of per-material
  values gives min() = 0.6 for board-floor and the run's for Rover-board;
* the patch: NSC's own contact compliance (ChContactMaterialNSC
  SetCompliance, m/N; pair compliance = the SUM, the Rover's is 0) with
  Rayleigh damping SetDampingF = 2 zeta sqrt(sink / g) (critical damping of
  a mass on the spring that deflects `sink` under its weight); the
  compliance found by bisection so the Rover at rest sinks the asked
  depth, cached in ../chrono/patch_calibration.json;
* render: Chrono's Irrlicht visual system in an Xvfb window (Mesa llvmpipe
  OpenGL); Irrlicht's own WriteImageToFile reads back black under Xvfb, so
  each frame is copied from the X server's framebuffer (ffmpeg x11grab).
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np
import pychrono as ch

import common as C

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "chrono"
CAL = OUT / "patch_calibration.json"
DT = 1e-4
ENVELOPE = 0.0025
MARGIN = 0.0025
SOLVER_ITERS = 100
ROVER_FAMILY = 2

ch.ChCollisionModel.SetDefaultSuggestedEnvelope(ENVELOPE)
ch.ChCollisionModel.SetDefaultSuggestedMargin(MARGIN)


def _quat_rpy(q):
    w, x, y, z = q.e0, q.e1, q.e2, q.e3
    roll = math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y))
    pitch = math.asin(max(-1.0, min(1.0, 2 * (w * y - z * x))))
    yaw = math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
    return roll, pitch, yaw


def _v(x, y, z):
    return ch.ChVector3d(float(x), float(y), float(z))


def _material(mu, compliance=0.0, dampingf=0.0):
    m = ch.ChContactMaterialNSC()
    m.SetFriction(float(mu))          # static and sliding alike
    m.SetRestitution(0.0)
    m.SetCompliance(float(compliance))
    m.SetDampingF(float(dampingf))
    return m


def _fixed_box(sys, mat, size, pos, color, collide=True, texture=None, envelope=None):
    b = ch.ChBody()
    b.SetFixed(True)
    b.SetPos(_v(*pos))
    if collide:
        b.AddCollisionShape(ch.ChCollisionShapeBox(mat, *size))
        if envelope is not None:
            b.GetCollisionModel().SetEnvelope(envelope)
        b.EnableCollision(True)
    vs = ch.ChVisualShapeBox(*size)
    vs.SetColor(ch.ChColor(*color))
    if texture:
        vs.SetTexture(ch.GetChronoDataFile(texture), 100.0, 100.0)
    b.AddVisualShape(vs)
    sys.Add(b)
    return b


def _board_mass_props(P):
    """Mass, centre of mass and inertia (about the COM, board axes) of the
    deck and the rocker's hull at one density, in the board's frame (origin
    at the deck's underside centre)."""
    B = P["board"]
    L, W, T = B["deck_length"], B["deck_width"], B["deck_thickness"]
    v = C.board_arc_vertices(P)
    n = len(v) // 2
    poly = v[:n][:, [0, 2]]            # the x-z cross-section (convex)
    xs, zs = poly[:, 0], poly[:, 1]
    x1, z1 = np.roll(xs, -1), np.roll(zs, -1)
    cr = xs * z1 - x1 * zs
    A = cr.sum() / 2.0
    cx = ((xs + x1) * cr).sum() / (6 * A)
    cz = ((zs + z1) * cr).sum() / (6 * A)
    ixx2 = ((xs * xs + xs * x1 + x1 * x1) * cr).sum() / 12.0   # int x^2 dA
    izz2 = ((zs * zs + zs * z1 + z1 * z1) * cr).sum() / 12.0   # int z^2 dA
    A, ixx2, izz2 = abs(A), abs(ixx2), abs(izz2)
    rock_vol = A * W
    deck_vol = L * W * T
    rho = B["mass"] / (deck_vol + rock_vol)
    m_d, m_r = rho * deck_vol, rho * rock_vol
    # second moments about the board origin
    y2_r = m_r * W * W / 12.0
    x2_r, z2_r = rho * W * ixx2, rho * W * izz2
    x2_d, y2_d = m_d * L * L / 12.0, m_d * W * W / 12.0
    z2_d = m_d * (T * T / 12.0 + (T / 2.0) ** 2)
    m = m_d + m_r
    com = np.array([(m_r * cx) / m, 0.0, (m_d * T / 2.0 + m_r * cz) / m])
    x2, y2, z2 = x2_d + x2_r, y2_d + y2_r, z2_d + z2_r
    # parallel axis back to the COM (x-z product vanishes by symmetry)
    x2 -= m * com[0] ** 2
    z2 -= m * com[2] ** 2
    inertia = (y2 + z2, x2 + z2, x2 + y2)
    return m, com, inertia


class _PenReporter(ch.ReportContactCallback):
    """The deepest contact now, rigid contacts only (the patch excluded)."""

    def __init__(self, skip_id):
        super().__init__()
        self.skip = skip_id
        self.deepest = 0.0

    def OnReportContact(self, pA, pB, plane_coord, distance, eff_radius, cforce,
                        ctorque, modA, modB, cnstr_offset):
        if self.skip is not None:
            a = modA.GetPhysicsItem().GetIdentifier()
            b = modB.GetPhysicsItem().GetIdentifier()
            if a == self.skip or b == self.skip:
                return True
        if -distance > self.deepest:
            self.deepest = -distance
        return True


class _BoardFloorFriction(ch.AddContactCallback):
    """Sets the floor-board pair's friction to board.friction (Chrono's own
    min() rule cannot give it and the Rover-board pair at once)."""

    def __init__(self, floor_id, board_id, mu):
        super().__init__()
        self.pair = {floor_id, board_id}
        self.mu = float(mu)

    def OnAddContact(self, info, material):
        a = info.modelA.GetContactable().GetPhysicsItem().GetIdentifier()
        b = info.modelB.GetContactable().GetPhysicsItem().GetIdentifier()
        if {a, b} == self.pair:
            m = ch.CastToChContactMaterialCompositeNSC(material)
            m.static_friction = self.mu
            m.sliding_friction = self.mu


def _rover(sys, P, mat, pose, base_z):
    ch_, wh = P["chassis"], P["wheel"]
    cz = C.chassis_centre_z(P)
    x0, y0, yaw0 = pose
    qyaw = ch.QuatFromAngleZ(float(yaw0))
    rot = ch.ChMatrix33d(qyaw)
    org = np.array([x0, y0, cz + base_z])

    def world(p):
        r = rot * _v(*p)
        return _v(org[0] + r.x, org[1] + r.y, org[2] + r.z)

    L, W, H = ch_["length"], ch_["width"], ch_["height"]
    chassis = ch.ChBodyEasyBox(L, W, H, ch_["mass"] / (L * W * H), True, True, mat)
    chassis.SetPos(world((0, 0, 0)))
    chassis.SetRot(qyaw)
    chassis.GetVisualShape(0).SetColor(ch.ChColor(0.2, 0.45, 0.8))
    nose = ch.ChVisualShapeBox(0.06, 0.06, 0.02)
    nose.SetColor(ch.ChColor(0.9, 0.2, 0.2))
    chassis.AddVisualShape(nose, ch.ChFramed(_v(L / 2 - 0.03, 0, H / 2)))
    chassis.GetCollisionModel().SetFamily(ROVER_FAMILY)
    chassis.GetCollisionModel().DisallowCollisionsWith(ROVER_FAMILY)
    sys.Add(chassis)

    r, w = wh["radius"], wh["width"]
    dens = wh["mass"] / (math.pi * r * r * w)
    # joint frames: z along the chassis' y axis (positive spin rolls forward)
    qj = qyaw * ch.QuatFromAngleX(-math.pi / 2)
    motors = {"L": [], "R": []}
    funcs = {"L": [], "R": []}
    wheels = []
    for i, (side, x, y) in enumerate(C.wheel_positions(P)):
        axle = i % 3
        wb = ch.ChBodyEasyCylinder(ch.ChAxis_Y, r, w, dens, True, True, mat)
        p = world((x, y, r - cz))
        wb.SetPos(p)
        wb.SetRot(qyaw)
        wb.GetVisualShape(0).SetColor(ch.ChColor(0.15, 0.15, 0.15))
        stripe = ch.ChVisualShapeBox(2 * r * 0.95, w + 0.001, 0.008)
        stripe.SetColor(ch.ChColor(1.0, 0.85, 0.1))
        wb.AddVisualShape(stripe)
        wb.GetCollisionModel().SetFamily(ROVER_FAMILY)
        wb.GetCollisionModel().DisallowCollisionsWith(ROVER_FAMILY)
        sys.Add(wb)
        wheels.append(wb)
        if axle in wh["driven_axles"]:
            m = ch.ChLinkMotorRotationTorque()
            m.Initialize(wb, chassis, ch.ChFramed(p, qj))
            f = ch.ChFunctionConst(0.0)
            m.SetTorqueFunction(f)
            sys.Add(m)
            motors[side].append(m)
            funcs[side].append(f)
        else:
            j = ch.ChLinkLockRevolute()
            j.Initialize(wb, chassis, ch.ChFramed(p, qj))
            sys.Add(j)
    return chassis, wheels, motors, funcs


def _build(P, scene, friction, pose, patch=None):
    """The system for one scene. patch = (compliance, dampingf) or None."""
    sys = ch.ChSystemNSC()
    sys.SetCollisionSystemType(ch.ChCollisionSystem.Type_BULLET)
    sys.SetGravitationalAcceleration(_v(0, 0, -P["gravity"]))
    sys.SetNumThreads(1, 1, 1)
    sys.SetTimestepperType(ch.ChTimestepper.Type_EULER_IMPLICIT_LINEARIZED)
    sys.SetSolverType(ch.ChSolver.Type_BARZILAIBORWEIN)
    sys.GetSolver().AsIterative().SetMaxIterations(SOLVER_ITERS)
    damp = patch[1] if patch else 0.0
    mat = _material(friction, 0.0, damp)     # every Rover, floor and lip material
    h = {"sys": sys, "mat": mat, "patch_id": None, "floor_id": None, "board": None,
         "chassis": None}
    if scene == "walls":
        W = C.walls()
        wm = _material(friction)
        for (a, b, c, d) in W["boxes"]:
            _fixed_box(sys, wm, (c - a, d - b, W["height"]),
                       ((a + c) / 2, (b + d) / 2, W["height"] / 2), (0.8, 0.8, 0.8),
                       envelope=0.0)
        # the walls never touch anything: no contact envelope, so a ray meets
        # the wall's own faces (Bullet's ray test sees the envelope-inflated
        # shape); the collision system is set up here, without a step
        sys.GetCollisionSystem().Initialize()
        sys.ComputeCollisions()
        return h
    floor = _fixed_box(sys, mat, (40.0, 40.0, 1.0), (0.0, 0.0, -0.5), (0.82, 0.82, 0.8))
    h["floor_id"] = floor.GetIdentifier()
    base_z = 0.0
    if scene == "lip":
        L = P["lip"]
        _fixed_box(sys, mat, (L["length"], L["width"], L["height"]),
                   (L["x0"] + L["length"] / 2, 0.0, L["height"] / 2), (0.55, 0.4, 0.3))
    if scene == "patch":
        Pa = P["patch"]
        pm = _material(friction, patch[0], patch[1])
        pb = _fixed_box(sys, pm, (Pa["length"], Pa["width"], Pa["thickness"]),
                        (Pa["x0"] + Pa["length"] / 2, 0.0, Pa["thickness"] / 2),
                        (0.75, 0.7, 0.55))
        h["patch_id"] = pb.GetIdentifier()
        if pose[0] >= Pa["x0"]:
            base_z = Pa["thickness"]
    if scene == "board":
        B = P["board"]
        OUT.mkdir(parents=True, exist_ok=True)
        obj = C.write_obj(OUT / "rocker.obj", C.board_arc_vertices(P))
        mass, com, inertia = _board_mass_props(P)
        bd = ch.ChBodyAuxRef()
        bd.SetFrameCOMToRef(ch.ChFramed(_v(*com), ch.QUNIT))
        bd.SetMass(mass)
        bd.SetInertiaXX(_v(*inertia))
        bd.SetFrameRefToAbs(ch.ChFramed(
            _v(B["near_edge_x"] + B["deck_length"] / 2, 0.0, C.board_sagitta(P)), ch.QUNIT))
        bmat = _material(friction)          # Rover-board: min(run, run) = run
        T = B["deck_thickness"]
        bd.AddCollisionShape(ch.ChCollisionShapeBox(bmat, B["deck_length"], B["deck_width"], T),
                             ch.ChFramed(_v(0, 0, T / 2), ch.QUNIT))
        pts = ch.vector_ChVector3d([_v(*p) for p in C.board_arc_vertices(P)])
        bd.AddCollisionShape(ch.ChCollisionShapeConvexHull(bmat, pts))
        bd.EnableCollision(True)
        dv = ch.ChVisualShapeBox(B["deck_length"], B["deck_width"], T)
        dv.SetColor(ch.ChColor(0.85, 0.6, 0.3))
        bd.AddVisualShape(dv, ch.ChFramed(_v(0, 0, T / 2), ch.QUNIT))
        mesh = ch.ChTriangleMeshConnected.CreateFromWavefrontFile(str(obj), True, False)
        rv = ch.ChVisualShapeTriangleMesh()
        rv.SetMesh(mesh)
        rv.SetColor(ch.ChColor(0.6, 0.4, 0.2))
        bd.AddVisualShape(rv)
        sys.Add(bd)
        h["board"] = bd
        cb = _BoardFloorFriction(h["floor_id"], bd.GetIdentifier(), B["friction"])
        sys.GetContactContainer().RegisterAddContactCallback(cb)
        h["board_cb"] = cb
    h["chassis"], h["wheels"], h["motors"], h["funcs"] = _rover(sys, P, mat, pose, base_z)
    return h


# -- the patch's calibration ---------------------------------------------------

def _damping_f(P, sink_mm):
    return 2.0 * P["patch"]["damping_ratio"] * math.sqrt((sink_mm / 1000.0) / P["gravity"])


def _rest_z(P, friction, x, compliance, dampf):
    s = Sim(P, "patch", friction=friction, pose=(x, 0.0, 0.0),
            _patch=(compliance, dampf))
    s.set_wheels(0.0, 0.0)
    s.step(int(round(2.0 / DT)))
    return s.chassis()["z"]


def calibrate(P, sink_mm, friction):
    """The patch's compliance (m/N) that gives the asked rest sinkage."""
    table = C.cal_load(CAL, P)
    key = f"{sink_mm:.3f}"
    if key in table:
        e = table[key]
        return e["compliance"], e["dampingf"], e["measured_mm"]
    x = P["patch"]["x0"] + 1.0
    df = _damping_f(P, sink_mm)
    rigid = _rest_z(P, friction, x, 0.0, df)
    lo, hi = 1e-7, 1e-2
    best = None
    for _ in range(40):
        c = math.sqrt(lo * hi)
        sink = (rigid - _rest_z(P, friction, x, c, df)) * 1000
        if best is None or abs(sink - sink_mm) < abs(best[1] - sink_mm):
            best = (c, sink)
        if abs(sink - sink_mm) < 0.05:
            break
        if sink < sink_mm:
            lo = c
        else:
            hi = c
    table[key] = {"compliance": best[0], "dampingf": df, "measured_mm": best[1],
                  "rigid_ref_z": rigid, "friction": friction, "dt": DT}
    OUT.mkdir(parents=True, exist_ok=True)
    C.cal_save(CAL, P, table)
    return best[0], df, best[1]


# -- the off-screen renderer ---------------------------------------------------

_XVFB = {}


def _display(w, h):
    """An Xvfb display for Irrlicht's window (started once per process)."""
    if "disp" in _XVFB:
        return _XVFB["disp"]
    for n in range(90, 140):
        if not Path(f"/tmp/.X{n}-lock").exists():
            break
    disp = f":{n}"
    # Xvfb ends with this process (PR_SET_PDEATHSIG), after Irrlicht has
    # closed its window: an atexit kill would come first and crash the X
    # client on the way out
    def _die_with_parent():
        import ctypes
        import signal
        ctypes.CDLL("libc.so.6").prctl(1, signal.SIGTERM)
    subprocess.Popen(["Xvfb", disp, "-screen", "0", f"{w}x{h}x24", "-nolisten", "tcp"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     preexec_fn=_die_with_parent)
    for _ in range(100):
        if Path(f"/tmp/.X11-unix/X{n}").exists():
            break
        time.sleep(0.05)
    _XVFB["disp"] = disp
    return disp


# -- the adapter ---------------------------------------------------------------

class Sim:
    dt = DT

    def __init__(self, P, scene, *, friction, sink_mm=None, pose=(0.0, 0.0, 0.0),
                 render=False, _patch=None):
        self.P, self.scene = P, scene
        self.calibrated_sink_mm = None
        patch = None
        if scene == "patch":
            if _patch is not None:
                patch = _patch
            else:
                sk = sink_mm if sink_mm is not None else P["patch"]["sink_mm_default"]
                comp, df, self.calibrated_sink_mm = calibrate(P, sk, friction)
                patch = (comp, df)
        self.h = _build(P, scene, friction, pose, patch)
        self.sys = self.h["sys"]
        self.mo = P["motor"]
        self.cmd = {"L": 0.0, "R": 0.0}
        self._pen = _PenReporter(self.h["patch_id"])
        self._vis = None

    # -- driving
    def set_wheels(self, w_left, w_right):
        self.cmd["L"], self.cmd["R"] = float(w_left), float(w_right)

    def step(self, n=1):
        kv, tm = self.mo["kv"], self.mo["tau_max"]
        motors, funcs, sys = self.h.get("motors"), self.h.get("funcs"), self.sys
        for _ in range(n):
            if motors:
                for side in "LR":
                    wc = self.cmd[side]
                    for m, f in zip(motors[side], funcs[side]):
                        tau = kv * (wc - m.GetMotorAngleDt())
                        f.SetConstant(tm if tau > tm else (-tm if tau < -tm else tau))
            sys.DoStepDynamics(DT)

    # -- readouts
    def chassis(self):
        b = self.h["chassis"]
        p, v = b.GetPos(), b.GetPosDt()
        roll, pitch, yaw = _quat_rpy(b.GetRot())
        return {"x": p.x, "y": p.y, "z": p.z, "roll": roll, "pitch": pitch, "yaw": yaw,
                "vx": v.x, "vy": v.y, "wz": b.GetAngVelParent().z}

    def wheel_angle_sum(self):
        return tuple(float(np.mean([m.GetMotorAngle() for m in self.h["motors"][s]]))
                     for s in "LR")

    def max_penetration(self):
        self._pen.deepest = 0.0
        self.sys.GetContactContainer().ReportAllContacts(self._pen)
        return self._pen.deepest

    def board(self):
        bd = self.h["board"]
        fr = bd.GetFrameRefToAbs()
        p = fr.GetPos()
        roll, pitch, yaw = _quat_rpy(fr.GetRot())
        B = self.P["board"]
        hx, hy, T = B["deck_length"] / 2, B["deck_width"] / 2, B["deck_thickness"]
        top = max(fr.TransformPointLocalToParent(_v(sx * hx, sy * hy, T)).z
                  for sx in (-1, 1) for sy in (-1, 1))
        return {"x": p.x, "y": p.y, "z": p.z, "roll": roll, "pitch": pitch, "yaw": yaw,
                "deck_top_max_z": top}

    def state_bytes(self):
        vals = [self.sys.GetChTime()]
        for b in self.sys.GetBodies():
            p, q, v, w = b.GetPos(), b.GetRot(), b.GetPosDt(), b.GetAngVelParent()
            vals += [p.x, p.y, p.z, q.e0, q.e1, q.e2, q.e3, v.x, v.y, v.z, w.x, w.y, w.z]
        return np.asarray(vals, dtype=np.float64).tobytes()

    def scan(self, x, y, yaw, z, n, max_range):
        cs = self.sys.GetCollisionSystem()
        res = ch.ChRayhitResult()
        out = np.full(n, np.inf)
        frm = _v(x, y, z)
        for i in range(n):
            a = yaw + i * (2 * math.pi / n)
            to = _v(x + max_range * math.cos(a), y + max_range * math.sin(a), z)
            if cs.RayHit(frm, to, res) and res.hit:
                hp = res.abs_hitPoint
                d = math.hypot(hp.x - x, hp.y - y)
                if d <= max_range:
                    out[i] = d
        return out

    def render(self, cam):
        import pychrono.irrlicht as irr
        W, H = cam["width"], cam["height"]
        if self._vis is None:
            os.environ["DISPLAY"] = _display(W, H)
            vis = irr.ChVisualSystemIrrlicht()
            vis.AttachSystem(self.sys)
            vis.SetWindowSize(W, H)
            vis.SetWindowTitle("bakeoff-chrono")
            vis.SetCameraVertical(ch.CameraVerticalDir_Z)
            vis.Initialize()
            vis.AddCamera(_v(*cam["pos"]), _v(*cam["target"]))
            vis.GetActiveCamera().setFOV(math.radians(cam["fovy_deg"]))
            vis.GetActiveCamera().setNearValue(0.01)
            vis.AddLightDirectional(55, 210, ch.ChColor(0.45, 0.45, 0.45),
                                    ch.ChColor(0.05, 0.05, 0.05), ch.ChColor(0.6, 0.6, 0.6))
            # a 10 cm grid on the floor, so travel is visible
            vis.AddGrid(0.1, 0.1, 60, 30, ch.ChCoordsysd(_v(1.0, 0.0, 0.0005), ch.QUNIT),
                        ch.ChColor(0.45, 0.45, 0.45))
            self._vis = vis
            self._ffmpeg = shutil.which("ffmpeg")
        vis = self._vis
        vis.Run()
        vis.BeginScene()
        vis.Render()
        vis.EndScene()
        raw = subprocess.run(
            [self._ffmpeg, "-loglevel", "error", "-f", "x11grab", "-draw_mouse", "0",
             "-video_size", f"{W}x{H}", "-i", f"{os.environ['DISPLAY']}+0,0",
             "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            capture_output=True, check=True).stdout
        return np.frombuffer(raw, dtype=np.uint8).reshape(H, W, 3)
