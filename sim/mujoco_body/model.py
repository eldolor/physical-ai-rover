# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The MuJoCo model of the Rover in a house, as MJCF text (3.329 design A.1).

Geometry comes from where it already lives:
* `bodies/rover/body.yaml` (through `robot.body.nominal()`): footprint
  0.253 x 0.231 m, wheel radius 0.040, track 0.172, axles at x +/-0.0855 and 0;
* the xacro (`picar.urdf.xacro`): wheel width 0.0425 and the chassis box
  (`deck_height` 0.040 thick, its underside one wheel radius up), copied
  into `XACRO` below and pinned against the file by the tests;
* the CAD (`evaluations/rover-cad-sim/drake/`, Waveshare's ugv_rover URDF):
  the massless top plate, lidar puck and pan-tilt shapes and the visual meshes.
Every other physical value is `params.yaml`'s.

Frames. World: x east, y north, z up, metres. The grid (sim/grid_world.py)
has y growing DOWNWARD in cells, with `theta` clockwise; so a grid point
(gx, gy) is world (gx * cell, -gy * cell) and a grid theta is world yaw
-theta. `grid_to_world` / `world_to_grid` are the only conversion.
Body: x ahead, y left, z up; the origin on the plane of the wheel bottoms,
under the middle axle, with every suspension joint at 0 (mid-travel).
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import quoteattr

import numpy as np

from sim.mujoco_body.params import Params, ROOT, load_params

# Geom groups (A.3: an inclusion mask per sensor names what it sees).
G_TERRAIN, G_ROVER_VIS, G_OBSTACLE, G_ROVER_COL = 0, 1, 2, 3

XACRO = ROOT / "service/slam/src/picar_description/urdf/picar.urdf.xacro"
CAD_URDF = ROOT / "evaluations/rover-cad-sim/drake/ugv_rover_drake.urdf"

# The CAD's massless shapes [CAD: evaluations/engine-reeval-3332/harness/params.json
# rover.collision, from build_rover.py], in the body frame: (name, min, max) boxes and
# the lidar cylinder (centre, radius, length).
CAD_BOXES = (
    ("top_plate", (-0.08, -0.1152, 0.092), (0.08, 0.1152, 0.12)),
    ("pt_column", (-0.052, -0.021, 0.12), (0.012, 0.021, 0.168)),
    ("pt_head", (-0.035, -0.03, 0.168), (0.07, 0.03, 0.23)),
)
CAD_LIDAR = ((0.0398, 0.0, 0.1375), 0.018, 0.035)

# Wheel names: L = +y, index 0 the front axle (as A1).
WHEELS = ("L0", "L1", "L2", "R0", "R1", "R2")
DRIVEN = ("L0", "L2", "R0", "R2")        # the outer axles (xacro, A1)
CAD_WHEEL_LINKS = {"left_up_wheel_link": "L0", "left_down_wheel_link": "L2",
                   "right_up_wheel_link": "R0", "right_down_wheel_link": "R2"}


def xacro_property(name: str) -> float:
    m = re.search(rf'name="{name}"\s+value="([-0-9.e]+)"', XACRO.read_text())
    if not m:
        raise ValueError(f"{name} not in {XACRO.name}")
    return float(m.group(1))


def grid_to_world(gx: float, gy: float, theta: float, cell_m: float) -> tuple:
    return gx * cell_m, -gy * cell_m, -theta


def world_to_grid(x: float, y: float, yaw: float, cell_m: float) -> tuple:
    return x / cell_m, -y / cell_m, -yaw


def _f(v) -> str:
    return " ".join(repr(float(x)) for x in v)


class Geometry:
    """The Rover's geometry from body.yaml and the xacro."""

    def __init__(self):
        from robot.body import nominal
        body = nominal()
        diff = body.drive.diff
        self.wheel_r = diff.wheel_radius_m
        self.track = diff.track_m
        self.axle_x = tuple(diff.axle_x_m)
        self.length = body.footprint.length_m
        self.width = body.footprint.width_m
        self.wheel_w = xacro_property("wheel_width")
        self.deck_h = xacro_property("deck_height")
        lidar = next(s for s in body.sensors if s.kind == "lidar2d")
        self.lidar_x = lidar.x_m

    def wheel_pos(self) -> dict:
        """Each wheel's centre in the body frame at mid-travel."""
        out = {}
        for i, ax in enumerate(self.axle_x):
            out[f"L{i}"] = (ax, self.track / 2, self.wheel_r)
            out[f"R{i}"] = (ax, -self.track / 2, self.wheel_r)
        return out


def mass_model(P: Params, geo: Geometry) -> dict:
    """The chassis' mass, centre of mass and inertia (the whole Rover less its
    six wheels), and each wheel's spring (A.1 "The springs' numbers")."""
    wm = P.mass["wheel_kg"]
    whole = P.mass["whole_kg"]
    sprung = whole - 6 * wm
    wp = geo.wheel_pos()
    com = np.array([P.mass["com_x_m"], 0.0, P.mass["com_z_m"]])
    wsum = sum(np.array(p) * wm for p in wp.values())
    ch_com = (whole * com - wsum) / sprung
    h = P.mass["inertia_box_height_m"]
    L, W = geo.length, geo.width
    inertia = (sprung * (W ** 2 + h ** 2) / 12, sprung * (L ** 2 + h ** 2) / 12,
               sprung * (L ** 2 + W ** 2) / 12)
    g = 9.81
    travel = P.suspension["travel_m"]
    k = sprung * g / 6 / travel
    c = 2 * P.suspension["damping_ratio"] * math.sqrt(k * sprung / 6)
    # Static load share per wheel with the centre of mass at com_x: equal
    # springs on three axles make the load linear in x (a + b x).
    xs = [wp[n][0] for n in WHEELS]
    a = sprung * g / 6
    sxx = sum(x * x for x in xs)
    b = sprung * g * (ch_com[0]) / sxx if sxx else 0.0
    loads = {n: a + b * wp[n][0] for n in WHEELS}
    share = P.suspension.get("middle_load_share")
    if share is not None:
        loads = middle_share_loads(float(share), sprung * g, ch_com[0], geo)
    r = geo.wheel_r
    spin = wm * r * r / 2
    radial = wm * (3 * r * r + geo.wheel_w ** 2) / 12
    return {"sprung": sprung, "com": tuple(ch_com), "inertia": inertia, "k": k, "c": c,
            "springref": {n: -loads[n] / k for n in WHEELS}, "wheel_mass": wm,
            "wheel_inertia": (radial, spin, radial)}


def middle_share_loads(share: float, weight_n: float, com_x: float, geo: Geometry) -> dict:
    """3.355 S1: each wheel's static load with `share` of `weight_n` on the
    middle axle and the rest on the outer two, split front/rear so the loads'
    moment still balances the centre of mass at `com_x` (as the equal-spring
    split does). Needs the outer axles symmetric about the middle one; a
    share that leaves an outer wheel unloaded is refused."""
    front, mid, rear = geo.axle_x
    if mid != 0.0 or abs(front + rear) > 1e-12:
        raise ValueError("middle_load_share needs axles at +x, 0, -x")
    if not 0.0 <= share < 1.0:
        raise ValueError(f"middle_load_share {share} not in [0, 1)")
    per_mid = share * weight_n / 2
    outer = (1 - share) * weight_n / 2               # front + rear, one side
    diff = weight_n * com_x / (2 * front)            # front - rear, one side
    f, r = (outer + diff) / 2, (outer - diff) / 2
    if f <= 0 or r <= 0:
        raise ValueError(f"middle_load_share {share}: an outer wheel would carry no load")
    loads = {}
    for side in "LR":
        loads[f"{side}0"], loads[f"{side}1"], loads[f"{side}2"] = f, per_mid, r
    return loads


def _rpy_mat(r, p, y):
    cr, sr, cp, sp, cy, sy = (math.cos(r), math.sin(r), math.cos(p), math.sin(p),
                              math.cos(y), math.sin(y))
    return np.array([[cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
                     [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr],
                     [-sp, cp * sr, cp * cr]])


def _mat_quat(R) -> tuple:
    R = np.asarray(R, float)
    t = np.trace(R)
    if t > 0:
        s = math.sqrt(t + 1.0) * 2
        q = (0.25 * s, (R[2, 1] - R[1, 2]) / s, (R[0, 2] - R[2, 0]) / s, (R[1, 0] - R[0, 1]) / s)
    elif R[0, 0] > R[1, 1] and R[0, 0] > R[2, 2]:
        s = math.sqrt(1.0 + R[0, 0] - R[1, 1] - R[2, 2]) * 2
        q = ((R[2, 1] - R[1, 2]) / s, 0.25 * s, (R[0, 1] + R[1, 0]) / s, (R[0, 2] + R[2, 0]) / s)
    elif R[1, 1] > R[2, 2]:
        s = math.sqrt(1.0 + R[1, 1] - R[0, 0] - R[2, 2]) * 2
        q = ((R[0, 2] - R[2, 0]) / s, (R[0, 1] + R[1, 0]) / s, 0.25 * s, (R[1, 2] + R[2, 1]) / s)
    else:
        s = math.sqrt(1.0 + R[2, 2] - R[0, 0] - R[1, 1]) * 2
        q = ((R[1, 0] - R[0, 1]) / s, (R[0, 2] + R[2, 0]) / s, (R[1, 2] + R[2, 1]) / s, 0.25 * s)
    return q


def cad_visuals(geo: Geometry) -> list:
    """The CAD URDF's visual meshes in the body frame (base_footprint lowered
    to the wheel bottoms' plane): [{link, file, pos, quat, wheel}]. A wheel
    mesh's pose is about its wheel's centre. Visual only: no mass, no contact."""
    root = ET.parse(CAD_URDF).getroot()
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
        if link not in memo:
            if link not in joints:
                memo[link] = np.eye(4)
            else:
                parent, T, _ = joints[link]
                memo[link] = world(parent) @ T
        return memo[link]
    wheel_z = next(world(l)[2, 3] for l, (_, _, t) in joints.items()
                   if t == "continuous" and "wheel" in l)
    lift = geo.wheel_r - wheel_z
    out = []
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
            wheel = CAD_WHEEL_LINKS.get(name)
            if wheel is not None:
                Mw = world(name)
                pos = M[:3, 3] - (Mw[:3, 3] + (0, 0, lift))
            else:
                pos = M[:3, 3]
            out.append({"link": name, "file": str((CAD_URDF.parent / mesh.get("filename")).resolve()),
                        "pos": tuple(pos), "quat": _mat_quat(M[:3, :3]), "wheel": wheel})
    return out


def house_boxes(world, P: Params, cell_m: float) -> list:
    """The grid house as boxes in the world frame: each row's run of wall
    cells is one box (A1's export_walls.py), and each object one cell, tall
    unless the house gives it a 3.74 height. Doors are the gaps the grid
    leaves. [(name, class, centre, half_size)]."""
    from sim.grid_world import CELL_WALL
    rows = world.layout if isinstance(world.layout, list) else world.layout.splitlines()
    wall_h = P.house["wall_height_m"]
    out = []
    for j, row in enumerate(rows):
        i = 0
        while i < len(row):
            if row[i] == CELL_WALL:
                k = i
                while k < len(row) and row[k] == CELL_WALL:
                    k += 1
                cx, cy = (i + k) / 2 * cell_m, -(j + 0.5) * cell_m
                out.append((f"wall_{j}_{i}", "obstacle", (cx, cy, wall_h / 2),
                            ((k - i) * cell_m / 2, cell_m / 2, wall_h / 2)))
                i = k
            else:
                i += 1
    heights = getattr(world, "object_heights", {}) or {}
    for (ox, oy), label in sorted(world.objects.items(), key=lambda kv: kv[0]):
        h = heights.get(label, P.house["tall_object_height_m"])
        name = "obj_" + re.sub(r"[^A-Za-z0-9]+", "_", label)
        out.append((f"{name}_{ox}_{oy}", "obstacle", ((ox + 0.5) * cell_m, -(oy + 0.5) * cell_m, h / 2),
                    (cell_m / 2, cell_m / 2, h / 2)))
    return out


def tyre_shape(P: Params, geo: Geometry) -> tuple:
    """The tyre's collision geom and lateral spring (3.355 options S2, S3):
    (MJCF type, size, lateral stiffness or None). Off by default: a cylinder
    whose size text is B's to the byte, and no lateral joint."""
    r = geo.wheel_r
    profile = P.tyre.get("profile", "cylinder")
    if profile == "cylinder":
        kind, size = "cylinder", (r, geo.wheel_w / 2)
    elif profile == "crowned":
        kind, size = "ellipsoid", (r, r, geo.wheel_w / 2)
    else:
        raise ValueError(f"tyre.profile {profile!r}: cylinder or crowned")
    k = P.tyre.get("lateral_stiffness_n_m")
    if k is not None:
        k = float(k)
        if not (math.isfinite(k) and k > 0):
            raise ValueError(f"tyre.lateral_stiffness_n_m {k}: a positive number or null")
    return kind, size, k


def mjcf(P: Params, geo: Geometry, *, boxes=(), floor=(0.0, 0.0, 10.0, 10.0), pose=(0.0, 0.0, 0.0),
         visuals: bool = True, render_size=(960, 540), scene=None, start_z: float = 0.0) -> str:
    """The whole model as MJCF. `floor` is the floor plane's centre and half
    extents (x, y, hx, hy); `pose` the chassis' world (x, y, yaw) at start,
    `start_z` the height of its origin (the wheel bottoms' plane: a start on
    a layer). `scene` (3.329.C, `sim.mujoco_body.scenes`) adds MJCF text:
    {"asset": ..., "world": ..., "contact": ...}, each geom in it classed by
    its group (terrain or obstacle) as `boxes` are."""
    scene = scene or {}
    mm = mass_model(P, geo)
    S = P.solver
    mu = P.tyre["friction"]
    vis = cad_visuals(geo) if visuals else []
    out = []
    a = out.append
    a('<mujoco model="rover_mujoco_body">')
    a('<compiler angle="radian" autolimits="true"/>')
    a(f'<option timestep="{S["timestep_s"]}" integrator="{S["integrator"]}" cone="{S["cone"]}" '
      f'impratio="{S["impratio"]}" solver="Newton" gravity="0 0 -9.81"/>')
    a(f'<visual><global offwidth="{max(render_size[0], 1280)}" offheight="{max(render_size[1], 960)}"/>'
      '<quality shadowsize="2048"/><headlight ambient="0.4 0.4 0.4" diffuse="0.5 0.5 0.5"/></visual>')
    a('<asset>')
    a('<texture name="t_floor" type="2d" builtin="checker" rgb1="0.62 0.52 0.40" '
      'rgb2="0.58 0.48 0.37" width="300" height="300"/>')
    a('<material name="mat_floor" texture="t_floor" texrepeat="1 1" texuniform="true"/>')
    a('<material name="mat_wall" rgba="0.86 0.85 0.80 1"/>')
    a('<material name="mat_object" rgba="0.75 0.25 0.20 1"/>')
    a('<material name="mat_rover" rgba="0.80 0.82 0.84 1"/>')
    a('<material name="mat_tyre" rgba="0.12 0.12 0.13 1"/>')
    a('<material name="mat_col" rgba="0.3 0.6 0.9 0.4"/>')
    for v in vis:
        a(f'<mesh name="m_{v["link"]}" file={quoteattr(v["file"])}/>')
    if scene.get("asset"):
        a(scene["asset"])
    a('</asset>')
    a('<worldbody>')
    a('<light pos="0 0 6" dir="0 0 -1" directional="true" diffuse="0.5 0.5 0.5"/>')
    fcx, fcy, fx, fy = floor
    # The floor is terrain. Its friction is the tyre's (MuJoCo takes the max
    # of a pair; the wheels carry the same value).
    a(f'<geom name="floor" type="plane" size="{fx} {fy} 0.1" pos="{fcx} {fcy} 0" '
      f'material="mat_floor" group="{G_TERRAIN}" contype="0" conaffinity="1" friction="{mu} 0.005 0.0001"/>')
    for name, cls, c, hs in boxes:
        if cls not in ("obstacle", "terrain"):
            raise ValueError(f"{name}: a geom needs a class (A.1)")
        grp = G_OBSTACLE if cls == "obstacle" else G_TERRAIN
        mat = "mat_object" if name.startswith("obj_") else "mat_wall"
        a(f'<geom name="{name}" type="box" pos="{_f(c)}" size="{_f(hs)}" group="{grp}" '
          f'contype="0" conaffinity="1" material="{mat}"/>')
    if scene.get("world"):
        a(scene["world"])
    x, y, yaw = pose
    z = "0" if start_z == 0 else repr(float(start_z))      # "0": B's text to the byte (3.329.C)
    a(f'<body name="chassis" pos="{x} {y} {z}" quat="{math.cos(yaw / 2)} 0 0 {math.sin(yaw / 2)}">')
    a('<freejoint name="root"/>')
    a(f'<inertial pos="{_f(mm["com"])}" mass="{mm["sprung"]}" diaginertia="{_f(mm["inertia"])}"/>')
    r = geo.wheel_r
    # The chassis box: the xacro's base_link collision (footprint by deck_height,
    # underside one wheel radius up) -- 3.247's belly.
    belly = (0.0, 0.0, r + geo.deck_h / 2)
    a(f'<geom name="rover/chassis" type="box" pos="{_f(belly)}" size="{_f((geo.length / 2, geo.width / 2, geo.deck_h / 2))}" '
      f'group="{G_ROVER_COL}" contype="1" conaffinity="0" density="0" material="mat_col"/>')
    for nm, lo, hi in CAD_BOXES:
        lo, hi = np.array(lo), np.array(hi)
        a(f'<geom name="rover/{nm}" type="box" pos="{_f((lo + hi) / 2)}" size="{_f((hi - lo) / 2)}" '
          f'group="{G_ROVER_COL}" contype="1" conaffinity="0" density="0" material="mat_col"/>')
    lc, lr, ll = CAD_LIDAR
    a(f'<geom name="rover/lidar" type="cylinder" pos="{_f(lc)}" size="{lr} {ll / 2}" '
      f'group="{G_ROVER_COL}" contype="1" conaffinity="0" density="0" material="mat_col"/>')
    for v in vis:
        if v["wheel"] is None:
            a(f'<geom name="vis/{v["link"]}" type="mesh" mesh="m_{v["link"]}" pos="{_f(v["pos"])}" '
              f'quat="{_f(v["quat"])}" group="{G_ROVER_VIS}" contype="0" conaffinity="0" density="0" '
              f'material="mat_rover"/>')
    a(f'<site name="lidar" pos="{geo.lidar_x} 0 {xacro_property("laser_z") + r}" size="0.004"/>')
    # 3.329 A.3 (B-2): the board's IMU, its axes the body's (forward, left,
    # up). A site and two sensors: no mass, no contact, so the physics is
    # B-1's to the bit.
    sen = P.sensors
    a(f'<site name="imu" pos="{sen["imu_x_m"]} 0 {sen["imu_z_m"]}" size="0.004"/>')
    stop = P.suspension
    axis_q = (math.cos(math.pi / 4), math.sin(math.pi / 4), 0.0, 0.0)   # cylinder z along body y
    tyre_type, tyre_size, k_lat = tyre_shape(P, geo)
    for n, (wx, wy, wz) in geo.wheel_pos().items():
        a(f'<body name="wheel_{n}" pos="{wx} {wy} {wz}">')
        a(f'<joint name="susp_{n}" type="slide" axis="0 0 1" stiffness="{mm["k"]}" damping="{mm["c"]}" '
          f'springref="{mm["springref"][n]}" range="{-stop["travel_m"]} {stop["travel_m"]}" '
          f'solreflimit="{stop["stop_solref_s"]} {stop["stop_damping_ratio"]}"/>')
        if k_lat is not None:
            # 3.355 S3: the whole wheel (hub, hinge, tyre) slides along its axle on
            # a spring, critically damped: a lumped tyre-and-mount compliance, not
            # a separate carcass. No range: it stands for small deflections only.
            c_lat = 2 * math.sqrt(k_lat * mm["wheel_mass"])
            a(f'<joint name="lat_{n}" type="slide" axis="0 1 0" stiffness="{k_lat}" damping="{c_lat}"/>')
        damp = 0.0 if n in DRIVEN else P.tyre["middle_free_damping"]
        a(f'<joint name="wheel_{n}" type="hinge" axis="0 1 0" damping="{damp}"/>')
        a(f'<inertial pos="0 0 0" mass="{mm["wheel_mass"]}" diaginertia="{_f(mm["wheel_inertia"])}"/>')
        a(f'<geom name="rover/{n}" type="{tyre_type}" size="{_f(tyre_size)}" quat="{_f(axis_q)}" '
          f'group="{G_ROVER_COL}" contype="1" conaffinity="0" density="0" friction="{mu} 0.005 0.0001" '
          f'material="mat_col"/>')
        mesh = [v for v in vis if v["wheel"] == n]
        if mesh:
            v = mesh[0]
            a(f'<geom name="vis/{n}" type="mesh" mesh="m_{v["link"]}" pos="{_f(v["pos"])}" '
              f'quat="{_f(v["quat"])}" group="{G_ROVER_VIS}" contype="0" conaffinity="0" density="0" '
              f'material="mat_tyre"/>')
        else:
            a(f'<geom name="vis/{n}" type="cylinder" size="{r} {geo.wheel_w / 2}" quat="{_f(axis_q)}" '
              f'group="{G_ROVER_VIS}" contype="0" conaffinity="0" density="0" material="mat_tyre"/>')
        a('</body>')
    a('</body>')
    a('</worldbody>')
    if scene.get("contact"):
        a(f'<contact>{scene["contact"]}</contact>')
    tau = P.motor["stall_torque_n_m"]
    w_nl = P.motor["no_load_wheel_m_s"] / r
    a('<actuator>')
    for n in DRIVEN:
        # A DC motor: torque = tau_s u - (tau_s / w_nl) w, clamped to +/- tau_s (A.1).
        a(f'<general name="motor_{n}" joint="wheel_{n}" ctrlrange="-1 1" forcerange="{-tau} {tau}" '
          f'gainprm="{tau}" biastype="affine" biasprm="0 0 {-tau / w_nl}"/>')
    a('</actuator>')
    a('<sensor><accelerometer name="imu_accel" site="imu"/><gyro name="imu_gyro" site="imu"/></sensor>')
    a('</mujoco>')
    return "\n".join(out)
