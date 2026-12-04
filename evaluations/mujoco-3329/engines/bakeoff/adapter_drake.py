# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.A1: Drake (pydrake 1.58) behind the bake-off's adapter API (ADAPTER.md).

Setup, as Drake's documentation recommends it (recorded, with the doc
pages, in ../drake/SETUP.md):
* a discrete MultibodyPlant from MultibodyPlantConfig's defaults: time_step
  1 ms ("a reasonably conservative estimate that works in many cases"),
  contact model `hydroelastic_with_fallback`, discrete approximation
  `lagged` (the doc's preferred one when strong transients need not be
  resolved); point stiffness (1e6 N/m), Hunt-Crossley dissipation (50 s/m)
  and the hydroelastic modulus (1e7 Pa) where not set here come from
  geometry::DefaultProximityProperties;
* the motor law as Drake's own PD-controlled joint actuators: Kp = 0,
  Kd = motor.kv, effort_limit = motor.tau_max. The contact solver applies
  u = clip(-Kd (v - vd), +/-e) implicitly inside every discrete step, so no
  Python runs per step for it;
* hydroelastic contact (the tutorial: "In general, consider using
  compliant-hydroelastic geometries"): the wheels are compliant at Drake's
  default modulus 1e7 Pa (a hard wheel; resting sink about 0.15 mm), every
  other geometry rigid-hydroelastic, so wheel-floor/lip/board/patch are
  hydroelastic and rigid-rigid pairs (chassis-lip, board-floor) fall back to
  point contact. Point contact on the wheels was tried first and rejected:
  its cylinder-box query returns the box's face normal at the lip's corner
  and the rear wheels tunnel into the lip. The patch is a compliant box; its
  modulus is bisected so the Rover at rest sinks the asked depth (cached in
  ../drake/patch_calibration.json);
* friction: Drake combines two geometries' coefficients by
  mu = 2 mu1 mu2 / (mu1 + mu2), so equal coefficients give the pair that
  value. Every Rover, floor, lip and patch geometry carries the run's
  friction. The board scene needs board-floor = board.friction and
  Rover-board = the run's: the floor and the board's geometries are each
  registered twice (one copy per partner, the other filtered out), which
  is what MuJoCo's explicit <pair>s do;
* scan: Drake's own renderer. Four 90-degree depth cameras (RenderEngineGl
  under a private Xvfb; RenderEngineVtk if GL cannot start)
  rendered through QueryObject::RenderDepthImage at the scan's pose, one
  image row each; range = depth / cos(ray angle), inverse depth
  interpolated between the two columns either side of the ray;
* render: RenderEngineVtk (EGL, off-screen) colour camera at the look-at
  pose; save_extra writes the Meshcat recording as a static HTML page.
"""

from __future__ import annotations

import json
import math
import os
import shutil
from pathlib import Path

import numpy as np

from pydrake.geometry import (AddCompliantHydroelasticProperties, AddContactMaterial,
                              DefaultProximityProperties,
                              AddRigidHydroelasticProperties, Box, ClippingRange,
                              CollisionFilterDeclaration, ColorRenderCamera, Convex,
                              Cylinder, DepthRange, DepthRenderCamera, GeometrySet,
                              HalfSpace, LightParameter, MakeRenderEngineGl, MakeRenderEngineVtk,
                              RenderEngineGlParams, kHasRenderEngineGl, ProximityProperties,
                              RenderCameraCore, RenderEngineVtkParams, Rgba)
from pydrake.math import RigidTransform, RollPitchYaw, RotationMatrix
from pydrake.multibody.plant import (AddMultibodyPlant, CoulombFriction,
                                     MultibodyPlantConfig)
from pydrake.multibody.tree import (FixedOffsetFrame, PdControllerGains, RevoluteJoint, SpatialInertia,
                                    UnitInertia)
from pydrake.systems.analysis import Simulator
from pydrake.systems.framework import DiagramBuilder
from pydrake.systems.sensors import CameraInfo

import common as C

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "drake"
CAL = OUT / "patch_calibration.json"
DT = 0.001                 # MultibodyPlantConfig's default time_step
RENDERER = "vtk"           # the colour camera: RenderEngineVtk over EGL (no display)
SCAN_RENDERER = "scan"     # the depth cameras: RenderEngineGl (GLX), else Vtk
SCAN_ENGINE = None         # which one the scan got, recorded by the caller
WHEEL_RES_HINT = 0.005     # m: the wheels' tessellation (about 50 facets round the rim)
WHEEL_E = DefaultProximityProperties().hydroelastic_modulus   # Drake's default, 1e7 Pa
SCAN_W = 512               # px per 90-degree depth camera


_XVFB = None


def _ensure_display():
    """RenderEngineGl needs an X display (GLX). Without one, start a private
    Xvfb for this process; `-terminate` ends it when this process's GL
    connection closes."""
    global _XVFB
    if os.environ.get("DISPLAY") or _XVFB is not None:
        return
    import subprocess
    import time
    for n in range(91, 140):
        if Path(f"/tmp/.X11-unix/X{n}").exists() or Path(f"/tmp/.X{n}-lock").exists():
            continue
        _XVFB = subprocess.Popen(["Xvfb", f":{n}", "-screen", "0", "64x64x24", "-nolisten", "tcp",
                                  "-terminate"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            if Path(f"/tmp/.X11-unix/X{n}").exists():
                break
            time.sleep(0.02)
        os.environ["DISPLAY"] = f":{n}"
        return


def _scan_engine():
    global SCAN_ENGINE
    if kHasRenderEngineGl and (shutil.which("Xvfb") or os.environ.get("DISPLAY")):
        _ensure_display()
        SCAN_ENGINE = "RenderEngineGl"
        return MakeRenderEngineGl(RenderEngineGlParams())
    SCAN_ENGINE = "RenderEngineVtk(EGL)"
    return MakeRenderEngineVtk(RenderEngineVtkParams(backend="EGL"))


def _config():
    return MultibodyPlantConfig(time_step=DT, discrete_contact_approximation="lagged",
                                contact_model="hydroelastic_with_fallback")


def _props(mu, *, compliant=None, res_hint=1.0, dissipation=None):
    """Proximity properties: friction always; hydroelastic rigid unless a
    modulus is given (then compliant). Stiffness and dissipation not given
    here come from Drake's DefaultProximityProperties."""
    p = ProximityProperties()
    AddContactMaterial(dissipation=dissipation, point_stiffness=None,
                       friction=CoulombFriction(mu, mu), properties=p)
    if compliant is None:
        AddRigidHydroelasticProperties(res_hint, p)
    else:
        AddCompliantHydroelasticProperties(res_hint, compliant, p)
    return p


def _polygon_moments(pts):
    """Area, first and second moments of a closed polygon in the (x, z)
    plane: A, Sx = int x, Sz = int z, Ixx = int x^2, Izz = int z^2, Ixz = int xz."""
    x, z = pts[:, 0], pts[:, 1]
    x1, z1 = np.roll(x, -1), np.roll(z, -1)
    cr = x * z1 - x1 * z
    A = cr.sum() / 2
    Sx = ((x + x1) * cr).sum() / 6
    Sz = ((z + z1) * cr).sum() / 6
    Ixx = ((x * x + x * x1 + x1 * x1) * cr).sum() / 12
    Izz = ((z * z + z * z1 + z1 * z1) * cr).sum() / 12
    Ixz = ((x * z1 + 2 * x * z + 2 * x1 * z1 + x1 * z) * cr).sum() / 24
    if A < 0:
        A, Sx, Sz, Ixx, Izz, Ixz = -A, -Sx, -Sz, -Ixx, -Izz, -Ixz
    return A, Sx, Sz, Ixx, Izz, Ixz


def board_inertia(P):
    """The board as one solid of uniform density (deck box plus the rocker's
    arc segment, the same vertices the collision hull uses), about the body
    origin (the deck's underside, centre)."""
    B = P["board"]
    L, Wd, T = B["deck_length"], B["deck_width"], B["deck_thickness"]
    v = C.board_arc_vertices(P)
    half = v[: len(v) // 2]                       # one cap: (x, y=-wy, z)
    seg = np.stack([half[:, 0], half[:, 2]], axis=1)
    deck = np.array([[-L / 2, 0], [L / 2, 0], [L / 2, T], [-L / 2, T]])
    tot = np.zeros(6)
    for poly in (seg, deck):
        tot += np.array(_polygon_moments(poly))
    A, Sx, Sz, Ixx2, Izz2, Ixz2 = tot
    rho = B["mass"] / (A * Wd)
    m = B["mass"]
    com = np.array([Sx / A, 0.0, Sz / A])
    # about the origin; y spans the width, centred
    Iy2 = A * Wd ** 2 / 12 * Wd   # int y^2 dV = A * w^3 / 12
    Ixx = rho * (Wd * Izz2 + Iy2)
    Iyy = rho * Wd * (Ixx2 + Izz2)
    Izz = rho * (Wd * Ixx2 + Iy2)
    Ixz = -rho * Wd * Ixz2
    G = UnitInertia(Ixx / m, Iyy / m, Izz / m, 0.0, Ixz / m, 0.0)
    return SpatialInertia(m, com, G)


def look_at(pos, target):
    """X_WC for a Drake camera (Cz forward, Cx right, Cy down) at pos looking at target."""
    pos, tgt = np.asarray(pos, float), np.asarray(target, float)
    z = tgt - pos
    z /= np.linalg.norm(z)
    x = np.cross(z, [0.0, 0.0, 1.0])
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    return RigidTransform(RotationMatrix(np.stack([x, y, z], axis=1)), pos)


def build(P, scene, friction, pose, patch_E=None, patch_d=None, render=False, meshcat=None):
    ch, wh, mo = P["chassis"], P["wheel"], P["motor"]
    mu = friction
    builder = DiagramBuilder()
    plant, sg = AddMultibodyPlant(_config(), builder)
    if render:
        lights = [LightParameter(type="directional", frame="world", direction=[0.3, 0.4, -1.0],
                                 intensity=0.8),
                  LightParameter(type="directional", frame="camera", direction=[0, 0, 1],
                                 intensity=0.4)]
        sg.AddRenderer(RENDERER, MakeRenderEngineVtk(RenderEngineVtkParams(
            backend="EGL", lights=lights)))
    if scene == "walls":
        sg.AddRenderer(SCAN_RENDERER, _scan_engine())
    world = plant.world_body()
    g = {"rover": [], "floor_r": [], "floor_b": [], "board_r": [], "board_f": [],
         "patch": []}

    # the floor (twice in the board scene: one copy per partner)
    if scene != "walls":
        g["floor_r"].append(plant.RegisterCollisionGeometry(
            world, RigidTransform(), HalfSpace(), "floor", _props(mu)))
        plant.RegisterVisualGeometry(world, RigidTransform([0, 0, -0.005]), Box(20, 20, 0.01),
                                     "floor_v", np.array([0.88, 0.88, 0.85, 1.0]))
        # a faint grid so motion reads in the video
        for k in range(-10, 11):
            plant.RegisterVisualGeometry(world, RigidTransform([k * 0.5, 0, 0.0002]),
                                         Box(0.004, 20, 0.0004), f"gx{k}",
                                         np.array([0.7, 0.7, 0.68, 1.0]))
            plant.RegisterVisualGeometry(world, RigidTransform([0, k * 0.5, 0.0002]),
                                         Box(20, 0.004, 0.0004), f"gy{k}",
                                         np.array([0.7, 0.7, 0.68, 1.0]))
    if scene == "lip":
        L = P["lip"]
        X = RigidTransform([L["x0"] + L["length"] / 2, 0, L["height"] / 2])
        shape = Box(L["length"], L["width"], L["height"])
        g["floor_r"].append(plant.RegisterCollisionGeometry(world, X, shape, "lip", _props(mu)))
        plant.RegisterVisualGeometry(world, X, shape, "lip_v", np.array([0.55, 0.4, 0.3, 1.0]))
    if scene == "patch":
        Pa = P["patch"]
        # A compliant box whose top is the patch's unloaded surface and whose
        # rigid core (medial surface) is `thickness` below it: Drake's box
        # pressure field is then p = E d / thickness near the top, the same
        # law Drake uses for a compliant slab of that thickness. The part
        # below z = 0 is inside the floor and never touched.
        h = Pa["thickness"]
        X = RigidTransform([Pa["x0"] + Pa["length"] / 2, 0, 0.0])
        shape = Box(Pa["length"], Pa["width"], 2 * h)
        g["patch"].append(plant.RegisterCollisionGeometry(
            world, X, shape, "patch", _props(mu, compliant=patch_E, dissipation=patch_d)))
        plant.RegisterVisualGeometry(world, RigidTransform([Pa["x0"] + Pa["length"] / 2, 0, h / 2]),
                                     Box(Pa["length"], Pa["width"], h), "patch_v",
                                     np.array([0.75, 0.7, 0.55, 1.0]))
    if scene == "walls":
        W = C.walls()
        for k, (a, b, c, d) in enumerate(W["boxes"]):
            plant.RegisterVisualGeometry(
                world, RigidTransform([(a + c) / 2, (b + d) / 2, W["height"] / 2]),
                Box(c - a, d - b, W["height"]), f"wall{k}", np.array([0.8, 0.8, 0.8, 1.0]))

    board = None
    if scene == "board":
        B = P["board"]
        obj = C.write_obj(OUT / "rocker.obj", C.board_arc_vertices(P))
        board = plant.AddRigidBody("board", board_inertia(P))
        Xd = RigidTransform([0, 0, B["deck_thickness"] / 2])
        deck = Box(B["deck_length"], B["deck_width"], B["deck_thickness"])
        rock = Convex(str(obj))
        for tag, m in (("r", mu), ("f", B["friction"])):
            g[f"board_{tag}"].append(plant.RegisterCollisionGeometry(
                board, Xd, deck, f"deck_{tag}", _props(m)))
            g[f"board_{tag}"].append(plant.RegisterCollisionGeometry(
                board, RigidTransform(), rock, f"rocker_{tag}", _props(m)))
        plant.RegisterVisualGeometry(board, Xd, deck, "deck_v", np.array([0.85, 0.6, 0.3, 1.0]))
        plant.RegisterVisualGeometry(board, RigidTransform(), rock, "rocker_v",
                                     np.array([0.6, 0.4, 0.2, 1.0]))
        # the board's own floor copy, board.friction
        g["floor_b"].append(plant.RegisterCollisionGeometry(
            world, RigidTransform(), HalfSpace(), "floor_b", _props(B["friction"])))

    rover = None
    if scene != "walls":
        cz = C.chassis_centre_z(P)
        Ib = UnitInertia.SolidBox(ch["length"], ch["width"], ch["height"])
        rover = plant.AddRigidBody("chassis", SpatialInertia(ch["mass"], np.zeros(3), Ib))
        cbox = Box(ch["length"], ch["width"], ch["height"])
        g["rover"].append(plant.RegisterCollisionGeometry(
            rover, RigidTransform(), cbox, "chassis", _props(mu, res_hint=ch["height"])))
        plant.RegisterVisualGeometry(rover, RigidTransform(), cbox, "chassis_v",
                                     np.array([0.2, 0.45, 0.8, 1.0]))
        plant.RegisterVisualGeometry(rover, RigidTransform([ch["length"] / 2 - 0.03, 0, ch["height"] / 2]),
                                     Box(0.06, 0.06, 0.02), "nose_v", np.array([0.9, 0.2, 0.2, 1.0]))
        Rx = RotationMatrix.MakeXRotation(math.pi / 2)      # cylinder axis z -> y
        Iw = UnitInertia.SolidCylinder(wh["radius"], wh["width"], [0, 1, 0])
        acts = {"L": [], "R": []}
        joints = {"L": [], "R": []}
        for i, (side, x, y) in enumerate(C.wheel_positions(P)):
            axle = i % 3
            name = f"w{side}{axle}"
            wb = plant.AddRigidBody(name, SpatialInertia(wh["mass"], np.zeros(3), Iw))
            cyl = Cylinder(wh["radius"], wh["width"])
            g["rover"].append(plant.RegisterCollisionGeometry(
                wb, RigidTransform(Rx), cyl, f"g{name}",
                _props(mu, compliant=WHEEL_E, res_hint=WHEEL_RES_HINT)))
            plant.RegisterVisualGeometry(wb, RigidTransform(Rx), cyl, f"v{name}",
                                         np.array([0.15, 0.15, 0.15, 1.0]))
            stripe = Box(wh["radius"] * 1.9, wh["width"] + 0.001, 0.008)
            plant.RegisterVisualGeometry(wb, RigidTransform(), stripe, f"s{name}",
                                         np.array([1.0, 0.85, 0.1, 1.0]))
            F = plant.AddFrame(FixedOffsetFrame(f"a{name}", rover.body_frame(),
                                                RigidTransform([x, y, wh["radius"] - cz])))
            j = plant.AddJoint(RevoluteJoint(f"j{name}", F, wb.body_frame(), [0.0, 1.0, 0.0]))
            if axle in wh["driven_axles"]:
                a = plant.AddJointActuator(f"m{name}", j, effort_limit=mo["tau_max"])
                a.set_controller_gains(PdControllerGains(p=0.0, d=mo["kv"]))
                acts[side].append(a)
                joints[side].append(j)
        rover = {"body": rover, "acts": acts, "joints": joints}

    plant.Finalize()

    # pairings: each copy meets only its own partner
    fm = sg.collision_filter_manager()
    rov = GeometrySet(g["rover"])
    fm.Apply(CollisionFilterDeclaration().ExcludeWithin(rov))
    if scene == "board":
        fm.Apply(CollisionFilterDeclaration()
                 .ExcludeBetween(rov, GeometrySet(g["floor_b"] + g["board_f"]))
                 .ExcludeBetween(GeometrySet(g["board_r"]), GeometrySet(g["floor_r"] + g["floor_b"]))
                 .ExcludeBetween(GeometrySet(g["board_f"]), GeometrySet(g["floor_r"])))

    vis = None
    if meshcat is not None:
        from pydrake.geometry import MeshcatVisualizer, MeshcatVisualizerParams
        vis = MeshcatVisualizer.AddToBuilder(builder, sg, meshcat,
                                             MeshcatVisualizerParams(publish_period=1 / 30))
    diagram = builder.Build()
    return diagram, plant, sg, g, rover, board, vis


def _rest_sink(P, friction, E, d, x):
    """The Rover's rest sinkage (mm) on the patch for modulus E: 2 s at rest."""
    sim = Sim(P, "patch", friction=friction, pose=(x, 0.0, 0.0), _patch=(E, d))
    sim.set_wheels(0.0, 0.0)
    sim.step(int(round(2.0 / DT)))
    z = sim.chassis()["z"]
    return (P["patch"]["thickness"] - (z - C.chassis_centre_z(P))) * 1000


def patch_dissipation(P, sink_mm):
    """Hunt-Crossley dissipation (s/m) equal to the asked damping ratio at
    the rest point. A rigid cylinder pressed into a Winkler layer
    (p = E d / h, Drake's slab law) carries F ~ d^1.5, so its stiffness at
    rest is k = 1.5 W / x0; H&C damping there is c = k x0 dHC, and
    zeta = c / (2 sqrt(k m)) gives dHC = 2 zeta / sqrt(1.5 g x0)."""
    x0 = sink_mm / 1000
    return 2 * P["patch"]["damping_ratio"] / math.sqrt(1.5 * P["gravity"] * x0)


def calibrate(P, sink_mm, friction):
    table = json.loads(CAL.read_text()) if CAL.exists() else {}
    key = f"{sink_mm:.3f}"
    if key in table:
        e = table[key]
        return e["hydroelastic_modulus"], e["dissipation"], e["measured_mm"]
    d = patch_dissipation(P, sink_mm)
    x = P["patch"]["x0"] + 1.0
    lo, hi = 1e3, 1e10
    best, trace = None, []
    for _ in range(40):
        E = math.sqrt(lo * hi)
        s = _rest_sink(P, friction, E, d, x)
        trace.append([E, s])
        best = (E, s)
        if abs(s - sink_mm) < 0.02 * sink_mm:
            break
        if s > sink_mm:
            lo = E
        else:
            hi = E
    table[key] = {"hydroelastic_modulus": best[0], "dissipation": d,
                  "measured_mm": best[1], "bisection": trace}
    OUT.mkdir(parents=True, exist_ok=True)
    CAL.write_text(json.dumps(table, indent=1, sort_keys=True) + "\n")
    return best[0], d, best[1]


class Sim:
    dt = DT

    def __init__(self, P, scene, *, friction, sink_mm=None, pose=(0.0, 0.0, 0.0),
                 render=False, _patch=None):
        self.P, self.scene = P, scene
        OUT.mkdir(parents=True, exist_ok=True)
        self.calibrated_sink_mm = None
        E = d = None
        if scene == "patch":
            if _patch is not None:
                E, d = _patch
            else:
                sk = sink_mm if sink_mm is not None else P["patch"]["sink_mm_default"]
                E, d, self.calibrated_sink_mm = calibrate(P, sk, friction)
        self.meshcat = None
        if render:
            from pydrake.geometry import Meshcat
            self.meshcat = Meshcat()
        (self.diagram, self.plant, self.sg, self.g, self.rover, self.board_body,
         self.vis) = build(P, scene, friction, pose, E, d, render, self.meshcat)
        self.context = self.diagram.CreateDefaultContext()
        self.pc = self.plant.GetMyMutableContextFromRoot(self.context)
        self.sgc = self.sg.GetMyContextFromRoot(self.context)
        pl = self.plant
        nu = pl.num_actuators()
        pl.get_actuation_input_port().FixValue(self.pc, np.zeros(nu))
        self._xd = np.zeros(2 * nu)
        if self.rover is not None:
            self._act_idx = {s: [int(a.index()) for a in self.rover["acts"][s]] for s in "LR"}
            # desired-state port order: increasing JointActuatorIndex
            order = [int(i) for i in pl.GetJointActuatorIndices()]
            self._pos = {i: k for k, i in enumerate(order)}
            self._xd_port = pl.get_desired_state_input_port(
                pl.GetModelInstanceByName("DefaultModelInstance"))
            self._xd_port.FixValue(self.pc, self._xd)
            x0, y0, yaw0 = pose
            base = 0.0
            if scene == "patch" and x0 >= P["patch"]["x0"]:
                base = P["patch"]["thickness"]
            X = RigidTransform(RollPitchYaw(0, 0, yaw0), [x0, y0, C.chassis_centre_z(P) + base])
            pl.SetFreeBodyPose(self.pc, self.rover["body"], X)
        if self.board_body is not None:
            B = P["board"]
            pl.SetFreeBodyPose(self.pc, self.board_body, RigidTransform(
                [B["near_edge_x"] + B["deck_length"] / 2, 0.0, C.board_sagitta(P)]))
        self.sim = Simulator(self.diagram, self.context)
        if self.vis is not None:
            self.vis.StartRecording(False)   # the whole run, replayed by save_extra
        self.sim.Initialize()
        self.k = 0
        self.patch_ids = set(self.g["patch"])
        ins = self.sg.model_inspector()
        self.wheel_ids = {i for i in self.g["rover"] if ins.GetName(i).startswith("gw")}

    # -- driving ----------------------------------------------------------
    def set_wheels(self, w_left, w_right):
        nu = self.plant.num_actuators()
        for s, w in (("L", w_left), ("R", w_right)):
            for i in self._act_idx[s]:
                self._xd[nu + self._pos[i]] = w
        self._xd_port.FixValue(self.pc, self._xd)

    def step(self, n=1):
        self.k += n
        self.sim.AdvanceTo(self.k * DT)

    # -- read-outs --------------------------------------------------------
    def chassis(self):
        pl, b = self.plant, self.rover["body"]
        X = pl.EvalBodyPoseInWorld(self.pc, b)
        V = pl.EvalBodySpatialVelocityInWorld(self.pc, b)
        rpy = RollPitchYaw(X.rotation())
        p, v, w = X.translation(), V.translational(), V.rotational()
        return {"x": float(p[0]), "y": float(p[1]), "z": float(p[2]),
                "roll": float(rpy.roll_angle()), "pitch": float(rpy.pitch_angle()),
                "yaw": float(rpy.yaw_angle()), "vx": float(v[0]), "vy": float(v[1]),
                "wz": float(w[2])}

    def wheel_angle_sum(self):
        return tuple(float(np.mean([j.get_angle(self.pc) for j in self.rover["joints"][s]]))
                     for s in "LR")

    def contact_results(self):
        return self.plant.get_contact_results_output_port().Eval(self.pc)

    def max_penetration(self):
        """The deepest rigid interpenetration now, m, from the contact results:
        * point pairs (rigid-rigid, e.g. chassis-lip, board-floor): their depth;
        * hydroelastic pairs of a wheel (compliant, 1e7 Pa) with rigid
          geometry: the contact surface lies on the rigid surface, inside the
          wheel; the depth is the deepest surface vertex's distance inside
          the wheel's cylinder, i.e. how far the rigid body is into the wheel.
        The patch's pairs (its designed sinkage) are skipped."""
        cr = self.contact_results()
        deepest = 0.0
        for i in range(cr.num_point_pair_contacts()):
            pp = cr.point_pair_contact_info(i).point_pair()
            if pp.id_A in self.patch_ids or pp.id_B in self.patch_ids:
                continue
            deepest = max(deepest, float(pp.depth))
        nh = cr.num_hydroelastic_contacts()
        if nh:
            qo = self.sg.get_query_output_port().Eval(self.sgc)
            r = self.P["wheel"]["radius"]
            hw = self.P["wheel"]["width"] / 2
            for i in range(nh):
                cs = cr.hydroelastic_contact_info(i).contact_surface()
                ids = (cs.id_M(), cs.id_N())
                if ids[0] in self.patch_ids or ids[1] in self.patch_ids:
                    continue
                wid = [g for g in ids if g in self.wheel_ids]
                if not wid:
                    continue
                mesh = cs.poly_mesh_W() if not cs.is_triangle() else cs.tri_mesh_W()
                V = np.array([mesh.vertex(k) for k in range(mesh.num_vertices())])
                X = qo.GetPoseInWorld(wid[0]).inverse()
                Vg = (X.rotation().matrix() @ V.T).T + X.translation()
                d = np.minimum(r - np.hypot(Vg[:, 0], Vg[:, 1]), hw - np.abs(Vg[:, 2]))
                deepest = max(deepest, float(d.max()))
        return deepest

    def board(self):
        pl, b = self.plant, self.board_body
        X = pl.EvalBodyPoseInWorld(self.pc, b)
        rpy = RollPitchYaw(X.rotation())
        p = X.translation()
        B = self.P["board"]
        hx, hy, T = B["deck_length"] / 2, B["deck_width"] / 2, B["deck_thickness"]
        top = max(float((X @ np.array([sx * hx, sy * hy, T]))[2])
                  for sx in (-1, 1) for sy in (-1, 1))
        return {"x": float(p[0]), "y": float(p[1]), "z": float(p[2]),
                "roll": float(rpy.roll_angle()), "pitch": float(rpy.pitch_angle()),
                "yaw": float(rpy.yaw_angle()), "deck_top_max_z": top}

    def state_bytes(self):
        """Time, then the plant's full state vector [q, v] as float64."""
        return (np.asarray([self.context.get_time()]).tobytes()
                + np.asarray(self.plant.GetPositionsAndVelocities(self.pc),
                             dtype=np.float64).tobytes())

    # -- the scan: four depth cameras ---------------------------------------
    def _scan_setup(self, max_range):
        W = SCAN_W
        f = W / 2.0                                   # 90 degrees across W pixels
        info = CameraInfo(W, 1, f, f, W / 2.0, 0.5)
        core = RenderCameraCore(SCAN_RENDERER, info, ClippingRange(0.01, max_range + 1.0),
                                RigidTransform())
        self._dcam = DepthRenderCamera(core, DepthRange(0.011, max_range + 0.5))
        self._scan_range = max_range

    def scan(self, x, y, yaw, z, n, max_range):
        if getattr(self, "_scan_range", None) != max_range:
            self._scan_setup(max_range)
        qo = self.sg.get_query_output_port().Eval(self.sgc)
        wf = self.sg.world_frame_id()
        W = SCAN_W
        f = W / 2.0
        out = np.full(n, np.inf)
        ang = (np.arange(n) * (2 * math.pi / n))          # from yaw, CCW
        for q in range(4):
            heading = yaw + q * math.pi / 2
            zc = np.array([math.cos(heading), math.sin(heading), 0.0])
            xc = np.array([math.sin(heading), -math.cos(heading), 0.0])
            yc = np.array([0.0, 0.0, -1.0])
            X = RigidTransform(RotationMatrix(np.stack([xc, yc, zc], axis=1)), [x, y, z])
            img = qo.RenderDepthImage(self._dcam, wf, X)
            depth = np.array(img.data, dtype=float).reshape(-1)[:W]
            rel = (ang - q * math.pi / 2 + math.pi) % (2 * math.pi) - math.pi
            sel = np.where((rel >= -math.pi / 4) & (rel < math.pi / 4))[0]
            phi = rel[sel]                               # CCW = toward -Cx
            u = W / 2.0 - f * np.tan(phi)                # image coordinate
            c = u - 0.5                                  # pixel i's centre is at u = i + 0.5
            i0 = np.clip(np.floor(c).astype(int), 0, W - 1)
            i1 = np.clip(i0 + 1, 0, W - 1)
            t = np.clip(c - i0, 0.0, 1.0)
            d0, d1 = depth[i0], depth[i1]
            with np.errstate(divide="ignore", invalid="ignore"):
                inv0, inv1 = 1.0 / d0, 1.0 / d1
                inv = inv0 * (1 - t) + inv1 * t
                dz = 1.0 / inv
                # a depth edge between the two columns: take the nearer column
                edge = ~np.isfinite(d0) | ~np.isfinite(d1) | (np.abs(d0 - d1) > 0.02 * np.minimum(d0, d1) + 0.01)
                dz = np.where(edge, np.where(t < 0.5, d0, d1), dz)
                r = dz / np.cos(phi)
            r[~np.isfinite(r) | (r > max_range) | (r <= 0)] = np.inf
            out[sel] = r
        return out

    # -- rendering ----------------------------------------------------------
    def render(self, cam):
        if getattr(self, "_ccam", None) is None:
            info = CameraInfo(cam["width"], cam["height"], math.radians(cam["fovy_deg"]))
            core = RenderCameraCore(RENDERER, info, ClippingRange(0.01, 50.0), RigidTransform())
            self._ccam = ColorRenderCamera(core, False)
            self._X_WC = look_at(cam["pos"], cam["target"])
        qo = self.sg.get_query_output_port().Eval(self.sgc)
        img = qo.RenderColorImage(self._ccam, self.sg.world_frame_id(), self._X_WC)
        return np.array(img.data, dtype=np.uint8)[:, :, :3]

    def save_extra(self, outdir, scene):
        if self.vis is None:
            return {}
        self.vis.StopRecording()
        self.vis.PublishRecording()
        path = Path(outdir) / f"meshcat-{scene}.html"
        path.write_text(self.meshcat.StaticHtml())
        return {"meshcat_html": str(path)}
