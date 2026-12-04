# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The Waveshare UGV Rover as a MuJoCo model, from Waveshare's own URDF and CAD
meshes (waveshareteam/ugv_ws @ 2680d2d, Apache-2.0), plus a small room.

Looks: Waveshare's STL meshes, unchanged. Physics: simple shapes measured from
those meshes (ray casts against the STLs; the measuring script was not kept): six wheel cylinders (r 40 mm,
42.5 mm wide, at x 0 / +/-85.5 mm, y +/-87.26 mm), a belly 23.4 mm off the
floor rising to 37.6 mm at the sloped nose and tail, the deck top at 120 mm,
the wheel shells, the lidar puck and the pan-tilt column. The outer four wheels
are driven (velocity servos), the middle pair spins free (as the project's docs
say; the CAD fuses the middle wheels into the chassis mesh). Masses and
inertias are Waveshare's (3.92 kg in all), plus 0.05 kg for each free middle
wheel, which the CAD already counts inside the chassis: the model weighs 4.02 kg
(double-counted by 0.1 kg, kept so the recorded clips stay reproducible). Motor gain and torque, friction and
contact softness are [PLACEHOLDER]s until 3.329.D measures them.
"""
import math
from pathlib import Path

import mujoco

HERE = Path(__file__).resolve().parent
URDF = HERE / "ugv_rover_local.urdf"

# [PLACEHOLDER]s
KV, TAU = 10.0, 2.0           # wheel servo gain (N m per rad/s) and torque limit
FRICTION = 0.8                # rubber on hardwood
RUG_H = 0.006                 # a 6 mm rug


def rover_spec():
    spec = mujoco.MjSpec.from_file(str(URDF))
    spec.option.timestep = 0.001
    spec.option.cone = mujoco.mjtCone.mjCONE_ELLIPTIC
    spec.option.impratio = 10
    spec.option.integrator = mujoco.mjtIntegrator.mjINT_IMPLICITFAST
    spec.compiler.inertiafromgeom = mujoco.mjtInertiaFromGeom.mjINERTIAFROMGEOM_AUTO

    grey, dark = [0.80, 0.82, 0.84, 1], [0.12, 0.12, 0.13, 1]
    # drop the URDF's mesh colliders (convex hulls would put the shells on the floor)
    for g in list(spec.geoms):
        if g.contype != 0 or g.conaffinity != 0:
            spec.delete(g)
        else:
            g.group = 1
            g.rgba = dark if "wheel" in g.meshname else grey
            if g.meshname in ("base_lidar_link",):
                g.rgba = [0.15, 0.15, 0.17, 1]
            if g.meshname.startswith("pt_"):
                g.rgba = [0.25, 0.26, 0.28, 1]

    foot = spec.body("base_footprint")
    foot.add_freejoint(name="root")
    base = spec.body("base_link")      # 0.08 m above the floor

    def box(body, name, x0, x1, y0, y1, z0, z1, rgba=(1, 0.3, 0.2, 0.35)):
        body.add_geom(name=name, type=mujoco.mjtGeom.mjGEOM_BOX,
                      pos=[(x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2],
                      size=[(x1 - x0) / 2, (y1 - y0) / 2, (z1 - z0) / 2],
                      friction=[FRICTION, 0.005, 0.0001], density=0, group=3, rgba=list(rgba))

    zf = -0.08                         # the floor in base_link's frame
    box(base, "belly", -0.08, 0.08, -0.066, 0.066, zf + 0.0234, zf + 0.092)
    box(base, "deck", -0.08, 0.08, -0.1152, 0.1152, zf + 0.092, zf + 0.120)
    box(base, "nose", 0.08, 0.1226, -0.1152, 0.1152, zf + 0.0376, zf + 0.0528)
    box(base, "tail", -0.1226, -0.08, -0.1152, 0.1152, zf + 0.0376, zf + 0.0528)
    for s in (1, -1):
        y0, y1 = sorted((s * 0.066, s * 0.1152))
        box(base, f"shell_{'l' if s > 0 else 'r'}", -0.1226, 0.1226, y0, y1, zf + 0.080, zf + 0.092)
    base.add_geom(name="lidar_c", type=mujoco.mjtGeom.mjGEOM_CYLINDER, pos=[0.0398, 0, 0.04 + 0.0175],
                  size=[0.018, 0.0175], density=0, group=3, rgba=[1, 0.3, 0.2, 0.35])
    box(base, "pt_column", -0.052, 0.012, -0.021, 0.021, 0.04, 0.088)
    box(base, "pt_head", -0.035, 0.07, -0.03, 0.03, 0.088, 0.15)

    def wheel_collider(body, name):
        body.add_geom(name=name, type=mujoco.mjtGeom.mjGEOM_CYLINDER, size=[0.040, 0.02125],
                      friction=[FRICTION, 0.005, 0.0001], density=0, group=3,
                      rgba=[0.2, 0.6, 1, 0.35], condim=3)

    for side in ("left", "right"):
        for pos in ("up", "down"):
            wheel_collider(spec.body(f"{side}_{pos}_wheel_link"), f"c_{side}_{pos}")
        y = 0.08726 if side == "left" else -0.08726
        mid = base.add_body(name=f"{side}_mid_wheel_link", pos=[0, y, -0.041212],
                            quat=[0.707105, 0.707108, 0, 0], mass=0.05,  # double-counts: the CAD chassis mass already holds the fused middle wheels
                            inertia=[0.00002, 0.00002, 0.00004])
        mid.add_joint(name=f"{side}_mid_wheel_joint", axis=[0, 0, -1], damping=[0.0005, 0, 0])
        wheel_collider(mid, f"c_{side}_mid")

    for side in ("left", "right"):
        for pos in ("up", "down"):
            j = f"{side}_{pos}_wheel_link_joint"
            a = spec.add_actuator(name=f"m_{side}_{pos}", target=j,
                                  trntype=mujoco.mjtTrn.mjTRN_JOINT)
            a.set_to_velocity(kv=KV)
            a.forcerange = [-TAU, TAU]
            a.forcelimited = True
    for j, kp, rng in (("pt_base_link_to_pt_link1", 3.0, (-3.14, 3.14)),
                       ("pt_link1_to_pt_link2", 2.0, (-0.52, 1.57))):
        spec.joint(j).damping = [0.08, 0, 0]
        spec.joint(j).armature = 0.002
        a = spec.add_actuator(name="servo_" + ("pan" if "link1" in j and "link2" not in j else "tilt"),
                              target=j, trntype=mujoco.mjtTrn.mjTRN_JOINT)
        a.set_to_position(kp=kp)
        a.ctrlrange = list(rng)
        a.ctrllimited = True
    # sites for the sensors
    base.add_site(name="lidar", pos=[0.0398, 0, 0.04], size=[0.004] * 3)
    spec.body("pt_camera_link").add_camera(name="pt_cam", pos=[0, 0, 0.012], fovy=50,
                                           xyaxes=[1, 0, 0, 0, -1, 0])  # the link frame: z ahead, -y up
    return spec


RUG_X = (0.45, 1.25)          # the rug's near and far edge, m


def room(spec):
    w = spec.worldbody
    spec.add_texture(name="wood", type=mujoco.mjtTexture.mjTEXTURE_2D,
                     builtin=mujoco.mjtBuiltin.mjBUILTIN_CHECKER,
                     rgb1=[0.62, 0.45, 0.29], rgb2=[0.58, 0.41, 0.26], width=512, height=512)
    spec.add_material(name="floor", textures=["", "wood"], texrepeat=[8, 8], reflectance=0.15)
    w.add_geom(name="floor", type=mujoco.mjtGeom.mjGEOM_PLANE, size=[4, 2, 0.1], material="floor",
               pos=[1.5, 0, 0], friction=[FRICTION, 0.005, 0.0001])
    # a 6 mm rug
    w.add_geom(name="rug", type=mujoco.mjtGeom.mjGEOM_BOX, pos=[sum(RUG_X) / 2, 0, RUG_H / 2],
               size=[(RUG_X[1] - RUG_X[0]) / 2, 0.6, RUG_H / 2], rgba=[0.35, 0.42, 0.55, 1], friction=[1.0, 0.005, 0.0001])
    # a balance board: deck on a curved rocker, sloped near edge
    b = w.add_body(name="board", pos=[2.35, 0, 0])
    b.add_freejoint(name="board_root")
    b.add_geom(name="board_deck", type=mujoco.mjtGeom.mjGEOM_BOX, pos=[0, 0, 0.05], size=[0.30, 0.20, 0.009],
               rgba=[0.85, 0.62, 0.32, 1], mass=1.4)
    # rocker as a capsule-like arc: a few boxes on an arc of radius 0.5
    for i, a in enumerate([-0.3, -0.15, 0.0, 0.15, 0.3]):
        x, z = 0.5 * math.sin(a), 0.041 - 0.5 * (1 - math.cos(a))
        b.add_geom(name=f"rocker{i}", type=mujoco.mjtGeom.mjGEOM_BOX, pos=[x * 0.55, 0, z - 0.019],
                   size=[0.04, 0.17, 0.02], euler=[0, -a, 0], rgba=[0.55, 0.38, 0.2, 1], mass=0.08)
    # walls
    for name, pos, size in (("wall_end", [3.3, 0, 0.25], [0.02, 1.2, 0.25]),
                            ("wall_l", [1.4, 1.2, 0.25], [1.9, 0.02, 0.25]),
                            ("wall_r", [1.4, -1.2, 0.25], [1.9, 0.02, 0.25])):
        w.add_geom(name=name, type=mujoco.mjtGeom.mjGEOM_BOX, pos=pos, size=size, rgba=[0.93, 0.92, 0.89, 1])
    w.add_light(pos=[1.2, -0.6, 2.5], dir=[0, 0.2, -1], diffuse=[0.75, 0.75, 0.75], castshadow=True)
    w.add_light(pos=[0.0, 1.0, 2.0], dir=[0.3, -0.4, -1], diffuse=[0.35, 0.35, 0.35], castshadow=False)
    spec.visual.headlight.ambient = [0.35, 0.35, 0.35]
    spec.visual.global_.offwidth = 1920
    spec.visual.global_.offheight = 1080
    spec.visual.quality.shadowsize = 4096


def build():
    spec = rover_spec()
    room(spec)
    return spec


if __name__ == "__main__":
    spec = build()
    m = spec.compile()
    (HERE / "rover_room.xml").write_text(spec.to_xml())
    print("bodies", m.nbody, "geoms", m.ngeom, "actuators", m.nu, "mass", round(sum(m.body_mass[1:]), 3))
