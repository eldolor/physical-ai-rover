# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1I smoke test: one engine loads the CAD Rover, drives it on a flat
floor for 2 s of simulated time, renders one 640x480 frame, and prints what
the round needs to know the install works.

    .engines/venv-<engine>/bin/python evaluations/engine-reeval-3332/smoke.py <mujoco|drake|genesis|chrono>

Writes <engine>/smoke.png and <engine>/smoke.json. Drive: 0.2 m/s forward
(the same wheel-speed law as rover-cad-sim's animate scripts, kv 10 and torque
2 from build_rover.py, which are [PLACEHOLDER]s). Nothing here is a verdict
on an engine: a smoke test says the install and the render work.

Run it as `python smoke.py`, not `python -m`: the engine's own library is
imported inside a function so that this file loads in any venv."""
import importlib.metadata
import json
import math
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CAD = HERE.parent / "rover-cad-sim"
W, H = 640, 480
SIM_S = 2.0
V = 0.2                      # m/s, forward
WHEEL_R = 0.04
sys.path.insert(0, str(CAD))


def save_png(rgb, path):
    from PIL import Image
    Image.fromarray(rgb).save(path)


def to_np(a):
    return a.cpu().numpy() if hasattr(a, "cpu") else __import__("numpy").asarray(a)


def mujoco_run():
    os.environ.setdefault("MUJOCO_GL", "egl")
    import mujoco
    import build_rover as B

    spec = B.rover_spec()
    spec.worldbody.add_geom(name="floor", type=mujoco.mjtGeom.mjGEOM_PLANE, size=[4, 4, 0.1],
                            rgba=[0.62, 0.45, 0.29, 1], friction=[B.FRICTION, 0.005, 0.0001])
    spec.worldbody.add_light(pos=[1, -1, 2.5], dir=[0, 0.3, -1], diffuse=[0.8, 0.8, 0.8])
    spec.visual.headlight.ambient = [0.4, 0.4, 0.4]
    m = spec.compile()
    d = mujoco.MjData(m)
    mass = float(sum(m.body_mass[1:]))
    for n in ("m_left_up", "m_left_down", "m_right_up", "m_right_down"):
        d.ctrl[m.actuator(n).id] = V / WHEEL_R
    t0 = time.perf_counter()
    while d.time < SIM_S:
        mujoco.mj_step(m, d)
    wall = time.perf_counter() - t0
    x = float(d.qpos[0])
    r = mujoco.Renderer(m, H, W)
    cam = mujoco.MjvCamera()
    cam.type = mujoco.mjtCamera.mjCAMERA_TRACKING
    cam.trackbodyid = m.body("base_link").id
    cam.distance, cam.elevation, cam.azimuth = 1.0, -25, 35
    r.update_scene(d, cam)
    return {"engine": "mujoco", "version": mujoco.__version__, "dt": m.opt.timestep,
            "mass_kg": mass, "sim_s": d.time, "sim_wall_s": wall, "x_m": x,
            "timed_span": "mj_step loop only"}, r.render()


def drake_run():
    import numpy as np
    from pydrake.all import (AddMultibodyPlantSceneGraph, Box, CameraInfo, ClippingRange, ColorRenderCamera,
                             CoulombFriction, Cylinder, DepthRange, DepthRenderCamera, DiagramBuilder,
                             DiscreteContactApproximation, FixedOffsetFrame, HalfSpace, LightParameter,
                             MakeRenderEngineVtk, Parser, PdControllerGains, RenderCameraCore,
                             RenderEngineVtkParams, RevoluteJoint, RgbdSensor, RigidTransform,
                             RotationMatrix, Simulator, SpatialInertia, UnitInertia)
    import build_rover as B

    b = DiagramBuilder()
    plant, sg = AddMultibodyPlantSceneGraph(b, time_step=0.001)
    plant.set_discrete_contact_approximation(DiscreteContactApproximation.kSap)
    rover = Parser(plant).AddModels(str(CAD / "drake" / "ugv_rover_drake.urdf"))[0]
    base = plant.GetBodyByName("base_link")
    fr = CoulombFriction(B.FRICTION, B.FRICTION)

    def col(body, name, shape, X=RigidTransform()):
        plant.RegisterCollisionGeometry(body, X, shape, name, fr)

    def box(body, name, x0, x1, y0, y1, z0, z1):
        col(body, name, Box(x1 - x0, y1 - y0, z1 - z0),
            RigidTransform([(x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2]))

    zf = -0.08                    # the same measured collision shapes as build_rover.py
    box(base, "belly", -0.08, 0.08, -0.066, 0.066, zf + 0.0234, zf + 0.092)
    box(base, "deck", -0.08, 0.08, -0.1152, 0.1152, zf + 0.092, zf + 0.120)
    box(base, "nose", 0.08, 0.1226, -0.1152, 0.1152, zf + 0.0376, zf + 0.0528)
    box(base, "tail", -0.1226, -0.08, -0.1152, 0.1152, zf + 0.0376, zf + 0.0528)
    for s in (1, -1):
        y0, y1 = sorted((s * 0.066, s * 0.1152))
        box(base, f"shell_{s}", -0.1226, 0.1226, y0, y1, zf + 0.080, zf + 0.092)
    col(base, "lidar_c", Cylinder(0.018, 0.035), RigidTransform([0.0398, 0, 0.0575]))
    box(base, "pt_column", -0.052, 0.012, -0.021, 0.021, 0.04, 0.088)
    for side in ("left", "right"):
        for pos in ("up", "down"):
            col(plant.GetBodyByName(f"{side}_{pos}_wheel_link"), f"c_{side}_{pos}", Cylinder(0.040, 0.0425))
        y = 0.08726 if side == "left" else -0.08726
        mid = plant.AddRigidBody(f"{side}_mid_wheel_link", rover,
                                 SpatialInertia(0.05, np.zeros(3), UnitInertia(4e-4, 4e-4, 8e-4)))
        X = RigidTransform(RotationMatrix.MakeXRotation(math.pi / 2), [0, y, -0.041212])
        plant.AddJoint(RevoluteJoint(f"{side}_mid_wheel_joint",
                                     plant.AddFrame(FixedOffsetFrame(f"{side}_mid_mount", base.body_frame(), X)),
                                     mid.body_frame(), np.array([0, 0, -1.0]), damping=0.0005))
        col(mid, f"c_{side}_mid", Cylinder(0.040, 0.0425))
        plant.RegisterVisualGeometry(mid, RigidTransform(), Cylinder(0.040, 0.0425), f"v_{side}_mid",
                                     np.array([0.12, 0.12, 0.13, 1]))
    for side in ("left", "right"):
        for pos in ("up", "down"):
            j = plant.GetJointByName(f"{side}_{pos}_wheel_link_joint")
            a = plant.AddJointActuator(f"m_{side}_{pos}", j, effort_limit=B.TAU)
            a.set_controller_gains(PdControllerGains(p=0, d=B.KV))
    plant.RegisterCollisionGeometry(plant.world_body(), RigidTransform(), HalfSpace(), "floor", fr)
    plant.RegisterVisualGeometry(plant.world_body(), RigidTransform([1.5, 0, -0.001]), Box(8, 4, 0.002),
                                 "floor_v", np.array([0.60, 0.43, 0.27, 1]))
    plant.Finalize()
    mass = sum(plant.get_body(i).default_mass() for i in plant.GetBodyIndices(rover))

    params = RenderEngineVtkParams()
    params.lights = [LightParameter(type="directional", direction=[0.2, 0.3, -1], intensity=0.9, frame="world"),
                     LightParameter(type="directional", direction=[-0.4, -0.2, -1], intensity=0.4, frame="world")]
    sg.AddRenderer("vtk", MakeRenderEngineVtk(params))
    core = RenderCameraCore("vtk", CameraInfo(W, H, math.radians(48)), ClippingRange(0.01, 20), RigidTransform())
    eye, target = np.array([-0.05, -0.75, 0.45]), np.array([0.4, 0.0, 0.08])
    z = target - eye; z /= np.linalg.norm(z)
    x = np.cross(z, [0, 0, 1.0]); x /= np.linalg.norm(x)
    yy = np.cross(z, x)
    cam = b.AddSystem(RgbdSensor(sg.world_frame_id(), RigidTransform(RotationMatrix(np.column_stack([x, yy, z])), eye),
                                 ColorRenderCamera(core, False), DepthRenderCamera(core, DepthRange(0.02, 10))))
    b.Connect(sg.get_query_output_port(), cam.query_object_input_port())
    diagram = b.Build()
    sim = Simulator(diagram)
    ctx = sim.get_mutable_context()
    pctx = plant.GetMyMutableContextFromRoot(ctx)
    fb = plant.GetUniqueFloatingBaseBodyOrThrow(rover)
    plant.SetFreeBodyPose(pctx, fb, RigidTransform([0, 0, 0.001]))
    order = [plant.get_joint_actuator(i).name() for i in plant.GetJointActuatorIndices(rover)]
    vdes = [V / WHEEL_R if n.startswith("m_") else 0.0 for n in order]
    plant.get_desired_state_input_port(rover).FixValue(pctx, np.array([0.0] * len(order) + vdes))
    sim.Initialize()
    t0 = time.perf_counter()
    sim.AdvanceTo(SIM_S)
    wall = time.perf_counter() - t0
    xm = float(plant.EvalBodyPoseInWorld(pctx, fb).translation()[0])
    img = cam.color_image_output_port().Eval(cam.GetMyContextFromRoot(ctx)).data[:, :, :3]
    return {"engine": "drake", "version": importlib.metadata.version("drake"), "dt": 0.001, "mass_kg": float(mass),
            "sim_s": SIM_S, "sim_wall_s": wall, "x_m": xm,
            "timed_span": "Simulator.AdvanceTo after Initialize"}, np.ascontiguousarray(img)


def genesis_run():
    os.environ.setdefault("PYOPENGL_PLATFORM", "egl")
    import re
    import genesis as gs
    import numpy as np
    import build_rover as B

    gs.init(backend=gs.cpu, logging_level="warning")
    # Genesis resolves mesh paths itself: write a copy of the URDF with absolute STL paths
    # (the file in rover-cad-sim says meshdir="meshes" for MuJoCo's compiler block).
    urdf = (CAD / "ugv_rover_local.urdf").read_text()
    urdf = re.sub(r'filename="(?:meshes/)?([^"]+\.stl)"', lambda m: f'filename="{CAD / "meshes" / m.group(1)}"', urdf)
    tmp = HERE / ".engines" / "rover_genesis.urdf"
    tmp.parent.mkdir(exist_ok=True)
    tmp.write_text(urdf)

    sc = gs.Scene(sim_options=gs.options.SimOptions(dt=0.001), show_viewer=False,
                  renderer=gs.renderers.Rasterizer())
    sc.add_entity(gs.morphs.Plane())
    rover = sc.add_entity(gs.morphs.URDF(file=str(tmp), pos=(0, 0, 0.02)))
    cam = sc.add_camera(res=(W, H), pos=(-0.05, -0.75, 0.45), lookat=(0.4, 0, 0.08), fov=48, GUI=False)
    sc.build()
    wheels = [rover.get_joint(n).dofs_idx_local[0] for n in
              ("left_up_wheel_link_joint", "left_down_wheel_link_joint",
               "right_up_wheel_link_joint", "right_down_wheel_link_joint")]
    rover.set_dofs_kv(np.full(len(wheels), B.KV), wheels)
    rover.set_dofs_force_range(np.full(len(wheels), -B.TAU), np.full(len(wheels), B.TAU), wheels)
    # the CAD URDF has no middle wheels (MuJoCo and Drake add them): mass is the CAD's 3.92 kg
    mass = float(np.sum(to_np(rover.get_links_mass())))
    n = int(round(SIM_S / 0.001))
    t0 = time.perf_counter()
    for _ in range(n):
        rover.control_dofs_velocity(np.full(len(wheels), V / WHEEL_R), wheels)
        sc.step()
    wall = time.perf_counter() - t0
    x = float(to_np(rover.get_pos()).reshape(-1)[0])
    rgb = cam.render()[0]
    rgb = np.ascontiguousarray(np.asarray(rgb)[:, :, :3])
    return {"engine": "genesis", "version": gs.__version__, "dt": 0.001, "mass_kg": mass,
            "sim_s": SIM_S, "sim_wall_s": wall, "x_m": x,
            "timed_span": "control_dofs_velocity + scene.step, per step, first step included (kernel compile)"}, rgb


def chrono_run():
    """DRAFT, UNTESTED: written without a pychrono to run it against (the cloud install is
    blocked, see chrono/SETUP.md). Run from the desktop through micromamba's env:
      .engines/mamba/micromamba run -r .engines/mamba/root -n chrono python smoke.py chrono
    Expect to fix API names (Chrono 10: ChVector3d, ChFramed, ChParserURDF in pychrono.parsers).
    Chrono renders through Irrlicht/VSG (a display) or its sensor module (a GPU), neither of
    which a cloud container has; the frame here is a matplotlib projection of the STL meshes
    at the poses Chrono computed, NOT a Chrono render, and is labelled so."""
    import re
    import numpy as np
    import pychrono as chrono
    import pychrono.parsers as parsers
    import build_rover as B

    urdf = (CAD / "ugv_rover_local.urdf").read_text()
    urdf = re.sub(r'filename="(?:meshes/)?([^"]+\.stl)"', lambda m: f'filename="{CAD / "meshes" / m.group(1)}"', urdf)
    tmp = HERE / ".engines" / "rover_chrono.urdf"
    tmp.parent.mkdir(exist_ok=True)
    tmp.write_text(urdf)

    sys_ = chrono.ChSystemNSC()
    sys_.SetGravitationalAcceleration(chrono.ChVector3d(0, 0, -9.81))
    mat = chrono.ChContactMaterialNSC()
    mat.SetFriction(B.FRICTION)
    floor = chrono.ChBodyEasyBox(8, 8, 0.1, 1000, True, True, mat)
    floor.SetPos(chrono.ChVector3d(0, 0, -0.05))
    floor.SetFixed(True)
    sys_.Add(floor)
    parser = parsers.ChParserURDF(str(tmp))
    parser.SetRootInitPose(chrono.ChFramed(chrono.ChVector3d(0, 0, 0.02), chrono.QUNIT))
    for n in ("left_up_wheel_link_joint", "left_down_wheel_link_joint",
              "right_up_wheel_link_joint", "right_down_wheel_link_joint"):
        parser.SetJointActuationType(n, parsers.ChParserURDF.ActuationType_SPEED)
    parser.PopulateSystem(sys_)
    root = parser.GetRootChBody()
    mass = sum(b.GetMass() for b in sys_.GetBodies() if not b.IsFixed())
    for n in ("left_up_wheel_link_joint", "left_down_wheel_link_joint",
              "right_up_wheel_link_joint", "right_down_wheel_link_joint"):
        parser.GetChMotor(n).SetSpeedFunction(chrono.ChFunctionConst(V / WHEEL_R))
    dt = 0.001
    t0 = time.perf_counter()
    while sys_.GetChTime() < SIM_S:
        sys_.DoStepDynamics(dt)
    wall = time.perf_counter() - t0
    x = float(root.GetPos().x)
    rgb = _pose_preview(sys_, root)
    return {"engine": "chrono", "version": getattr(chrono, "CHRONO_VERSION", "?"), "dt": dt,
            "mass_kg": float(mass), "sim_s": sys_.GetChTime(), "sim_wall_s": wall, "x_m": x,
            "timed_span": "DoStepDynamics loop only, NSC",
            "frame_note": "matplotlib projection of body poses, not a Chrono render"}, rgb


def _pose_preview(sys_, root):
    """640x480 scatter of each body's position at its Chrono pose (a stand-in for a render)."""
    import io
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from PIL import Image
    fig = plt.figure(figsize=(6.4, 4.8), dpi=100)
    ax = fig.add_subplot(projection="3d")
    for b in sys_.GetBodies():
        p = b.GetPos()
        ax.scatter([p.x], [p.y], [p.z], s=20)
    c = root.GetPos()
    ax.set_xlim(c.x - 0.5, c.x + 0.5); ax.set_ylim(-0.5, 0.5); ax.set_zlim(0, 0.4)
    ax.set_title("Chrono body positions (not a render)")
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return np.asarray(Image.open(buf).convert("RGB"))


RUNNERS = {"mujoco": mujoco_run, "drake": drake_run, "genesis": genesis_run, "chrono": chrono_run}


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in RUNNERS:
        sys.exit(__doc__)
    eng = sys.argv[1]
    out = HERE / eng
    out.mkdir(exist_ok=True)
    t0 = time.perf_counter()
    res, rgb = RUNNERS[eng]()
    res["total_wall_s"] = time.perf_counter() - t0
    res["rtf"] = res["sim_s"] / res["sim_wall_s"]
    res["frame"] = f"{rgb.shape[1]}x{rgb.shape[0]}"
    save_png(rgb, out / "smoke.png")
    (out / "smoke.json").write_text(json.dumps(res, indent=2) + "\n")
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
