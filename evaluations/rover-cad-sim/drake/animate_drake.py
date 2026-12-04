# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The same CAD Rover and the same script as animate_mujoco.py, in Drake.

Visuals: Waveshare's meshes (STL converted to OBJ). Collision: the same
primitives build_rover.py measured from the CAD. Wheels: velocity control via
Drake's implicit PD (kp 0, kd = KV), SAP contact, 1 ms step. Placeholders
(motor gain, torque, friction) are build_rover.py's."""
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pydrake.all import (AddMultibodyPlantSceneGraph, Box, CameraInfo, ClippingRange, ColorRenderCamera,
                         CoulombFriction, Cylinder, DepthRange, DepthRenderCamera, DiagramBuilder,
                         HalfSpace, MakeRenderEngineVtk, Parser, RenderCameraCore, RenderEngineVtkParams,
                         RevoluteJoint, RgbdSensor, RigidTransform, RollPitchYaw, RotationMatrix,
                         Simulator, SpatialInertia, UnitInertia, LightParameter,
                         DiscreteContactApproximation, FixedOffsetFrame, PdControllerGains,
                         ProximityProperties, AddCompliantHydroelasticProperties, AddRigidHydroelasticProperties,
                         AddContactMaterial)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build_rover as B                                        # noqa: E402  (shared placeholders and room)

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "out"
OUT.mkdir(exist_ok=True)
W, H, FPS = 1280, 720, 30
FONT = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 22)
SMALL = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 16)
TR = 0.17452
TYRE_E = 5e6
RUG_E = 2e5                    # [PLACEHOLDER] rug pile modulus, Pa: a rug compresses, a step does not                   # [PLACEHOLDER] tyre hydroelastic modulus, Pa

builder = DiagramBuilder()
plant, sg = AddMultibodyPlantSceneGraph(builder, time_step=0.001)
plant.set_discrete_contact_approximation(DiscreteContactApproximation.kSap)
rover = Parser(plant).AddModels(str(HERE / "ugv_rover_drake.urdf"))[0]
base = plant.GetBodyByName("base_link")
fr = CoulombFriction(B.FRICTION, B.FRICTION)
world = plant.world_body()


def col(body, name, shape, X=RigidTransform(), f=fr, hydro=None):
    if hydro is None:
        plant.RegisterCollisionGeometry(body, X, shape, name, f)
        return
    props = ProximityProperties()
    AddContactMaterial(friction=f, properties=props)
    if hydro == "rigid":
        AddRigidHydroelasticProperties(0.01, props)
    else:                                   # rubber tyre: compliant, a 5 mm resolution mesh
        AddCompliantHydroelasticProperties(0.005 if hydro >= 1e6 else 0.003, hydro, props)
    plant.RegisterCollisionGeometry(body, X, shape, name, props)


def vis(body, name, shape, rgba, X=RigidTransform()):
    plant.RegisterVisualGeometry(body, X, shape, name, np.array(rgba))


def box(body, name, x0, x1, y0, y1, z0, z1):
    col(body, name, Box(x1 - x0, y1 - y0, z1 - z0), RigidTransform([(x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2]))


zf = -0.08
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
        col(plant.GetBodyByName(f"{side}_{pos}_wheel_link"), f"c_{side}_{pos}", Cylinder(0.040, 0.0425), hydro=TYRE_E)
    y = 0.08726 if side == "left" else -0.08726
    mid = plant.AddRigidBody(f"{side}_mid_wheel_link", rover,
                             SpatialInertia(0.05, np.zeros(3), UnitInertia(4e-4, 4e-4, 8e-4)))
    X = RigidTransform(RotationMatrix.MakeXRotation(math.pi / 2), [0, y, -0.041212])
    j = plant.AddJoint(RevoluteJoint(f"{side}_mid_wheel_joint",
                                     plant.AddFrame(FixedOffsetFrame(
                                         f"{side}_mid_mount", base.body_frame(), X)),
                                     mid.body_frame(), np.array([0, 0, -1.0]), damping=0.0005))
    col(mid, f"c_{side}_mid", Cylinder(0.040, 0.0425), hydro=TYRE_E)
    vis(mid, f"v_{side}_mid", Cylinder(0.040, 0.0425), [0.12, 0.12, 0.13, 1])

acts = {}
for side in ("left", "right"):
    for pos in ("up", "down"):
        j = plant.GetJointByName(f"{side}_{pos}_wheel_link_joint")
        a = plant.AddJointActuator(f"m_{side}_{pos}", j, effort_limit=B.TAU)
        a.set_controller_gains(PdControllerGains(p=0, d=B.KV))
        acts[a.name()] = a
for jn, kp, kd, nm in (("pt_base_link_to_pt_link1", 3.0, 0.08, "servo_pan"), ("pt_link1_to_pt_link2", 2.0, 0.08, "servo_tilt")):
    j = plant.GetJointByName(jn)
    a = plant.AddJointActuator(nm, j, effort_limit=5.0)
    a.set_controller_gains(PdControllerGains(p=kp, d=kd))
    acts[nm] = a

# the room: the same as build_rover.room
col(world, "floor", HalfSpace(), RigidTransform(), hydro="rigid")
vis(world, "floor_v", Box(8, 4, 0.002), [0.60, 0.43, 0.27, 1], RigidTransform([1.5, 0, -0.001]))
rx0, rx1 = B.RUG_X
rug = Box(rx1 - rx0, 1.2, B.RUG_H)
col(world, "rug", rug, RigidTransform([(rx0 + rx1) / 2, 0, B.RUG_H / 2]), CoulombFriction(1.0, 1.0), hydro=RUG_E)
vis(world, "rug_v", rug, [0.35, 0.42, 0.55, 1], RigidTransform([(rx0 + rx1) / 2, 0, B.RUG_H / 2]))
board_model = plant.AddModelInstance("board")
board = plant.AddRigidBody("board", board_model, SpatialInertia(1.8, np.zeros(3), UnitInertia(0.02, 0.03, 0.05)))
deck = Box(0.6, 0.4, 0.018)
col(board, "board_deck", deck, RigidTransform([0, 0, 0.05]))
vis(board, "board_deck_v", deck, [0.85, 0.62, 0.32, 1], RigidTransform([0, 0, 0.05]))
for i, a in enumerate([-0.3, -0.15, 0.0, 0.15, 0.3]):
    x, z = 0.5 * math.sin(a), 0.041 - 0.5 * (1 - math.cos(a))
    X = RigidTransform(RollPitchYaw(0, -a, 0), [x * 0.55, 0, z - 0.019])
    col(board, f"rocker{i}", Box(0.08, 0.34, 0.04), X)
    vis(board, f"rocker{i}_v", Box(0.08, 0.34, 0.04), [0.55, 0.38, 0.2, 1], X)
for name, pos, size in (("wall_end", [3.3, 0, 0.25], [0.04, 2.4, 0.5]),
                        ("wall_l", [1.4, 1.2, 0.25], [3.8, 0.04, 0.5]),
                        ("wall_r", [1.4, -1.2, 0.25], [3.8, 0.04, 0.5])):
    col(world, name, Box(*size), RigidTransform(pos))
    vis(world, name + "_v", Box(*size), [0.93, 0.92, 0.89, 1], RigidTransform(pos))
plant.Finalize()

# rendering: a fixed overview camera and the pan-tilt camera
params = RenderEngineVtkParams()
params.lights = [LightParameter(type="directional", direction=[0.2, 0.3, -1], intensity=0.9, frame="world"),
                 LightParameter(type="directional", direction=[-0.4, -0.2, -1], intensity=0.4, frame="world")]
sg.AddRenderer("vtk", MakeRenderEngineVtk(params))


def camera(w, h, fovy_deg):
    core = RenderCameraCore("vtk", CameraInfo(w, h, math.radians(fovy_deg)), ClippingRange(0.01, 20), RigidTransform())
    return ColorRenderCamera(core, False), DepthRenderCamera(core, DepthRange(0.02, 10))


def look_at(eye, target):
    eye, target = np.array(eye, float), np.array(target, float)
    z = target - eye; z /= np.linalg.norm(z)                    # camera z: forward
    x = np.cross(z, [0, 0, 1.0]); x /= np.linalg.norm(x)         # camera x: right
    y = np.cross(z, x)                                           # camera y: down
    return RigidTransform(RotationMatrix(np.column_stack([x, y, z])), eye)


c, dp = camera(W, H, 48)
over = builder.AddSystem(RgbdSensor(sg.world_frame_id(), look_at([-0.25, -0.85, 0.55], [0.55, 0.05, 0.0]), c, dp))
builder.Connect(sg.get_query_output_port(), over.query_object_input_port())
c2, dp2 = camera(384, 216, 50)
ptb = plant.GetBodyByName("pt_camera_link")
# pt_camera_link: z ahead, -y up (see build_rover.py); Drake's camera: z ahead, y down, x right
X_pc = RigidTransform(RotationMatrix(np.column_stack([[1, 0, 0], [0, 1, 0], [0, 0, 1.0]])), [0, 0, 0.012])
ptcam = builder.AddSystem(RgbdSensor(plant.GetBodyFrameIdOrThrow(ptb.index()), X_pc, c2, dp2))
builder.Connect(sg.get_query_output_port(), ptcam.query_object_input_port())
diagram = builder.Build()
sim = Simulator(diagram)
ctx = sim.get_mutable_context()
pctx = plant.GetMyMutableContextFromRoot(ctx)

fb = plant.GetUniqueFloatingBaseBodyOrThrow(rover)
plant.SetFreeBodyPose(pctx, fb, RigidTransform([0, 0, 0.001]))
plant.SetFreeBodyPose(pctx, board, RigidTransform([2.35, 0, 0.002]))

order = [plant.get_joint_actuator(i).name() for i in plant.GetJointActuatorIndices(rover)]
nact = len(order)
ctrl = {n: (0.0, 0.0) for n in order}                          # name -> (q_desired, v_desired)
wheel_q = {n: 0.0 for n in order}
port = plant.get_desired_state_input_port(rover)


def pose():
    X = plant.EvalBodyPoseInWorld(pctx, fb)
    return X.translation(), RollPitchYaw(X.rotation()).yaw_angle()


def drive(v, w=0.0):
    vl, vr = v - w * TR / 2, v + w * TR / 2
    for n, val in (("m_left_up", vl), ("m_left_down", vl), ("m_right_up", vr), ("m_right_down", vr)):
        ctrl[n] = (0.0, val / 0.04)


def look(pan_deg, tilt_deg=0.0):
    ctrl["servo_pan"] = (math.radians(pan_deg), 0.0)
    ctrl["servo_tilt"] = (math.radians(tilt_deg), 0.0)


def push_ctrl():
    q = [ctrl[n][0] for n in order]
    v = [ctrl[n][1] for n in order]
    port.FixValue(pctx, np.array(q + v))


NOSE = 0.1226
stop_x = (2.35 - 0.30) - 0.18 - NOSE
state = {"phase": 0, "t0": 0.0, "x0": 0.0, "yaw0": 0.0}
LABELS = ["Settling on its six wheels", "Forward at 0.2 m/s over a 6 mm rug",
          "Stopped 18 cm short of the balance board", "Pan-tilt camera looks to each side: right, then left",
          "Reversing 0.30 m along its own track, camera sweeping", "Turning 90 degrees in place (closed loop on heading)",
          "Driving on", "Done"]


def nxt(t):
    p, yw = pose()
    state.update(phase=state["phase"] + 1, t0=t, x0=p[0], yaw0=yw)


def phase_logic(t):
    p, yw = pose()
    x, ph, s = p[0], state["phase"], t - state["t0"]
    if ph == 0:
        drive(0); look(0)
        if t > 1.0: nxt(t)
    elif ph == 1:
        drive(0.2); look(0)
        if x >= stop_x: nxt(t)
    elif ph == 2:
        drive(0); look(0)
        if s > 1.2: nxt(t)
    elif ph == 3:
        drive(0); look(90 if s < 1.4 else -90)
        if s > 2.8: nxt(t)
    elif ph == 4:
        look(90 * math.sin(s * 1.6)); drive(-0.1)
        if state["x0"] - x >= 0.30: nxt(t)
    elif ph == 5:
        look(0)
        err = (state["yaw0"] + math.pi / 2) - yw
        err = (err + math.pi) % (2 * math.pi) - math.pi
        drive(0, max(-1.6, min(1.6, 4.0 * err)))
        wz = plant.EvalBodySpatialVelocityInWorld(pctx, fb).rotational()[2]
        if abs(err) < math.radians(2) and abs(wz) < 0.05: nxt(t)
    elif ph == 6:
        drive(0.2); look(0)
        if s > 2.5: nxt(t)
    else:
        drive(0)
    # a velocity servo integrates its own position target; give the wheels q_desired = current (kp is 0 anyway)
    push_ctrl()


def main():
    mp4 = OUT / "drake_rover.mp4"
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-pix_fmt",
                           "yuv420p", "-movflags", "+faststart", "-crf", "22", str(mp4)], stdin=subprocess.PIPE)
    try:
        t, frame = run(ff)
    finally:
        if ff.stdin and not ff.stdin.closed:
            ff.stdin.close()
        ff.wait()
    p, yw = pose()
    print("frames", frame, "sim s", round(t, 2), "phase", state["phase"], "->", mp4)
    print("final x %.3f y %.3f yaw %.1f" % (p[0], p[1], math.degrees(yw)))
    if state["phase"] < 7:
        print(f"NOTE: the script ended in phase {state['phase']} of 7 (stuck or time limit), not done")


def run(ff):
    sim.Initialize()
    t, dt_ctrl, frame = 0.0, 0.005, 0
    next_frame = 0.0
    stuck = [0.0]
    while state["phase"] < 7 and t < 60 and stuck[0] < 5.0:
        phase_logic(t)
        t += dt_ctrl
        sim.AdvanceTo(t)
        if t + 1e-9 >= next_frame:
            next_frame += 1.0 / FPS
            octx = over.GetMyContextFromRoot(ctx)
            img = over.color_image_output_port().Eval(octx).data[:, :, :3].copy()
            inset = ptcam.color_image_output_port().Eval(ptcam.GetMyContextFromRoot(ctx)).data[:, :, :3].copy()
            im = Image.fromarray(img)
            im.paste(Image.fromarray(inset), (W - 400, 16))
            dr = ImageDraw.Draw(im)
            dr.rectangle([W - 400, 16, W - 16, 232], outline=(255, 255, 255), width=2)
            dr.text((W - 394, 236), "pan-tilt camera view", font=SMALL, fill=(255, 255, 255))
            p, yw = pose()
            v = plant.EvalBodySpatialVelocityInWorld(pctx, fb).translational()
            dr.rectangle([0, 0, 860, 92], fill=(16, 32, 29))
            lab = LABELS[min(state["phase"], 7)]
            if state["phase"] == 1 and t > 4.0 and abs(v[0]) < 0.03:
                stuck[0] += 1.0 / FPS
                lab = "Stuck: middle wheels on the rug edge, driven wheels spinning unloaded"
            else:
                stuck[0] = 0.0                      # 5 s stuck in a row, not in total
            dr.text((18, 12), lab, font=FONT, fill=(255, 255, 255))
            pan = plant.GetJointByName("pt_base_link_to_pt_link1").get_angle(pctx)
            dr.text((18, 50), f"t {t:4.1f} s   x {p[0]:.2f} m   speed {math.hypot(v[0], v[1]):.2f} m/s   "
                    f"heading {math.degrees(yw):+.0f} deg   pan {math.degrees(pan):+.0f} deg",
                    font=SMALL, fill=(200, 215, 210))
            dr.rectangle([0, H - 40, W, H], fill=(16, 32, 29))
            dr.text((18, H - 32), "Waveshare UGV Rover, CAD meshes (ugv_ws), the same script and collision shapes (no pan-tilt head collider) as "
                    "the MuJoCo clip. Drake (SAP, hydroelastic tyres, 1 ms).", font=SMALL, fill=(200, 215, 210))
            out = np.asarray(im)
            ff.stdin.write(out.tobytes())
            if frame % 150 == 0:
                Image.fromarray(out).save(OUT / f"drake_f{frame:04d}.jpg", quality=85)
            frame += 1
    return t, frame


if __name__ == "__main__":
    main()
