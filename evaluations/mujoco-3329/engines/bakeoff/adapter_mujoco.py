# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.A1: MuJoCo behind the bake-off's adapter API (ADAPTER.md).

The reference adapter. Setup, as MuJoCo's documentation recommends it
(recorded in ../mujoco/SETUP.md):
* timestep 2 ms (the default) with the `implicitfast` integrator, which the
  documentation recommends for most models;
* the motor law as a native `velocity` actuator (force = kv (ctrl - qvel),
  clamped by forcerange), so it runs inside every step at no Python cost;
* friction: every Rover, floor and lip geom carries the run's friction
  (MuJoCo takes the pair's maximum); the board's geoms carry 0, so the
  Rover-board pair is the run's; board-floor and Rover-patch are explicit
  `<pair>`s (their dynamic contacts `<exclude>`d), which set friction and
  softness for exactly that pair (a geom `priority` would take softness
  from the Rover's side too);
* the patch: a static body, its Rover pairs with soft contact (solref
  timeconst, damping ratio; solimp's default), the timeconst found by
  bisection so the Rover at rest sinks the asked depth; the result cached
  in ../mujoco/patch_calibration.json.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

import numpy as np

os.environ.setdefault("MUJOCO_GL", "egl")
import mujoco  # noqa: E402

import common as C  # noqa: E402

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "mujoco"
ROUND = os.environ.get("BAKEOFF_ROUND", "1")
# Round 1: MuJoCo's defaults. Round 2 (amendment 6, the user): the elliptic
# cone, impratio 10, a 1 ms step; the patch recalibrated in its own cache.
CAL = OUT / ("patch_calibration.json" if ROUND == "1" else "patch_calibration_r2.json")
DT = 0.002 if ROUND == "1" else 0.001
SOLVER = "" if ROUND == "1" else ' cone="elliptic" impratio="10"'
PATCH_DAMP = None   # set from params at build


def _quat_rpy(q):
    w, x, y, z = q
    roll = math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y))
    pitch = math.asin(max(-1.0, min(1.0, 2 * (w * y - z * x))))
    yaw = math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
    return roll, pitch, yaw


def _yaw_quat(yaw):
    return f"{math.cos(yaw / 2):.9f} 0 0 {math.sin(yaw / 2):.9f}"


def build_xml(P, scene, friction, pose, patch_tc=None, render=False):
    ch, wh, mo = P["chassis"], P["wheel"], P["motor"]
    cz = C.chassis_centre_z(P)
    x0, y0, yaw0 = pose
    base_z = 0.0
    if scene == "patch" and x0 >= P["patch"]["x0"]:
        base_z = P["patch"]["thickness"]
    mu = friction
    fr = f"{mu} 0.005 0.0001"
    rover = []
    if scene != "walls":
        wheels, acts = [], []
        for i, (side, x, y) in enumerate(C.wheel_positions(P)):
            axle = i % 3
            name = f"w{side}{axle}"
            wheels.append(f"""
      <body name="{name}" pos="{x} {y} {wh['radius'] - cz}">
        <joint name="j{name}" type="hinge" axis="0 1 0"/>
        <geom name="g{name}" type="cylinder" size="{wh['radius']} {wh['width'] / 2}"
              euler="90 0 0" mass="{wh['mass']}" friction="{fr}" rgba=".15 .15 .15 1"/>
        <geom type="box" size="{wh['radius'] * 0.95} 0.004 {wh['width'] / 2 + 0.0005}" euler="90 0 0"
              contype="0" conaffinity="0" density="0" rgba="1 .85 .1 1"/>
      </body>""")
            if axle in wh["driven_axles"]:
                acts.append(f'<velocity name="m{name}" joint="j{name}" kv="{mo["kv"]}" '
                            f'forcelimited="true" forcerange="{-mo["tau_max"]} {mo["tau_max"]}"/>')
        rover.append(f"""
    <body name="chassis" pos="{x0} {y0} {cz + base_z}" quat="{_yaw_quat(yaw0)}">
      <freejoint name="root"/>
      <geom name="gchassis" type="box" size="{ch['length'] / 2} {ch['width'] / 2} {ch['height'] / 2}"
            mass="{ch['mass']}" friction="{fr}" rgba=".2 .45 .8 1"/>
      <geom type="box" size="0.03 0.03 0.01" pos="{ch['length'] / 2 - 0.03} 0 {ch['height'] / 2}"
            contype="0" conaffinity="0" density="0" rgba=".9 .2 .2 1"/>
      {''.join(wheels)}
    </body>""")
    else:
        acts = []
    world = [f'<geom name="floor" type="plane" size="20 20 0.1" friction="{fr}" material="grid"/>']
    contact = []
    if scene == "lip":
        L = P["lip"]
        world.append(f'<geom name="lip" type="box" pos="{L["x0"] + L["length"] / 2} 0 {L["height"] / 2}" '
                     f'size="{L["length"] / 2} {L["width"] / 2} {L["height"] / 2}" friction="{fr}" rgba=".55 .4 .3 1"/>')
    if scene == "patch":
        Pa = P["patch"]
        world.append(f'<body name="patchbody" pos="{Pa["x0"] + Pa["length"] / 2} 0 {Pa["thickness"] / 2}">'
                     f'<geom name="patch" type="box" size="{Pa["length"] / 2} {Pa["width"] / 2} {Pa["thickness"] / 2}" '
                     f'friction="{fr}" rgba=".75 .7 .55 1"/></body>')
        rover_geoms = ["gchassis"] + [f"gw{sd}{a}" for sd in "LR" for a in range(3)]
        rover_bodies = ["chassis"] + [f"w{sd}{a}" for sd in "LR" for a in range(3)]
        contact += [f'<exclude body1="patchbody" body2="{b}"/>' for b in rover_bodies]
        contact += [f'<pair geom1="patch" geom2="{g}" condim="3" friction="{mu} {mu} 0.005 0.0001 0.0001" '
                    f'solref="{patch_tc} {Pa["damping_ratio"]}" solimp="0.9 0.95 0.001"/>' for g in rover_geoms]
    if scene == "walls":
        W = C.walls()
        for k, (a, b, c, d) in enumerate(W["boxes"]):
            world.append(f'<geom name="wall{k}" type="box" group="2" pos="{(a + c) / 2} {(b + d) / 2} {W["height"] / 2}" '
                         f'size="{(c - a) / 2} {(d - b) / 2} {W["height"] / 2}" rgba=".8 .8 .8 1"/>')
    asset_mesh = ""
    if scene == "board":
        B = P["board"]
        OUT.mkdir(parents=True, exist_ok=True)
        obj = C.write_obj(OUT / "rocker.obj", C.board_arc_vertices(P))
        asset_mesh = f'<mesh name="rocker" file="{obj}"/>'
        s = C.board_sagitta(P)
        # one density for deck and rocker, so the centre of mass is the solid's
        deck_vol = B["deck_length"] * B["deck_width"] * B["deck_thickness"]
        R, c = B["arc_radius"], B["arc_chord"]
        th = 2 * math.asin(c / 2 / R)
        seg_area = 0.5 * R * R * (th - math.sin(th))
        rock_vol = seg_area * B["deck_width"]
        dens = B["mass"] / (deck_vol + rock_vol)
        bfr = "0 0.005 0.0001"   # the pair's maximum: the Rover's own, the run's
        bf = B["friction"]
        contact += ['<exclude body1="world" body2="board"/>']
        contact += [f'<pair geom1="floor" geom2="{g}" condim="3" friction="{bf} {bf} 0.005 0.0001 0.0001"/>'
                    for g in ("deck", "rocker")]
        world.append(f"""
    <body name="board" pos="{B['near_edge_x'] + B['deck_length'] / 2} 0 {s}">
      <freejoint name="broot"/>
      <geom name="deck" type="box" pos="0 0 {B['deck_thickness'] / 2}"
            size="{B['deck_length'] / 2} {B['deck_width'] / 2} {B['deck_thickness'] / 2}"
            density="{dens}" friction="{bfr}" rgba=".85 .6 .3 1"/>
      <geom name="rocker" type="mesh" mesh="rocker" density="{dens}" friction="{bfr}" rgba=".6 .4 .2 1"/>
    </body>""")
    cam = P["camera"]
    return f"""
<mujoco model="bakeoff-{scene}">
  <compiler angle="degree"/>
  <option timestep="{DT}" integrator="implicitfast"{SOLVER} gravity="0 0 {-P['gravity']}"/>
  <visual><global offwidth="{cam['width']}" offheight="{cam['height']}" fovy="{cam['fovy_deg']}"/>
          <quality shadowsize="2048"/></visual>
  <asset>
    <texture name="grid" type="2d" builtin="checker" width="512" height="512" rgb1=".92 .92 .9" rgb2=".82 .82 .8"/>
    <material name="grid" texture="grid" texrepeat="10 10" texuniform="true"/>
    {asset_mesh}
  </asset>
  <worldbody>
    <light pos="0 -1 3" dir="0 0.3 -1" directional="true"/>
    {''.join(world)}
    {''.join(rover)}
  </worldbody>
  <contact>{''.join(contact)}</contact>
  <actuator>{''.join(acts)}</actuator>
</mujoco>"""


def _rest_z(P, scene, friction, pose, tc):
    m = mujoco.MjModel.from_xml_string(build_xml(P, scene, friction, pose, tc))
    d = mujoco.MjData(m)
    for _ in range(int(2.0 / DT)):
        mujoco.mj_step(m, d)
    return float(d.qpos[m.joint("root").qposadr[0] + 2])


def calibrate(P, sink_mm, friction):
    """The patch's solref timeconst that gives the asked rest sinkage."""
    table = json.loads(CAL.read_text()) if CAL.exists() else {}
    key = f"{sink_mm:.3f}"
    if key in table:
        return table[key]["timeconst"], table[key]["measured_mm"]
    x = P["patch"]["x0"] + 1.0
    rigid = _rest_z(P, "patch", friction, (x, 0, 0), 0.004)   # 2 dt: as stiff as it goes
    lo, hi = 0.004, 1.0
    best = None
    for _ in range(30):
        tc = math.sqrt(lo * hi)
        sink = (rigid - _rest_z(P, "patch", friction, (x, 0, 0), tc)) * 1000
        best = (tc, sink)
        if abs(sink - sink_mm) < 0.05:
            break
        if sink < sink_mm:
            lo = tc
        else:
            hi = tc
    table[key] = {"timeconst": best[0], "measured_mm": best[1], "rigid_ref_z": rigid}
    OUT.mkdir(parents=True, exist_ok=True)
    CAL.write_text(json.dumps(table, indent=1, sort_keys=True) + "\n")
    return best


class Sim:
    dt = DT

    def __init__(self, P, scene, *, friction, sink_mm=None, pose=(0.0, 0.0, 0.0), render=False):
        self.P, self.scene = P, scene
        tc = None
        self.calibrated_sink_mm = None
        if scene == "patch":
            sk = sink_mm if sink_mm is not None else P["patch"]["sink_mm_default"]
            tc, self.calibrated_sink_mm = calibrate(P, sk, friction)
        self.m = mujoco.MjModel.from_xml_string(build_xml(P, scene, friction, pose, tc, render))
        self.d = mujoco.MjData(self.m)
        mujoco.mj_forward(self.m, self.d)
        self._renderer = None
        if scene != "walls":
            self.cid = self.m.body("chassis").id
            self.cq = self.m.joint("root").qposadr[0]
            self.cv = self.m.joint("root").dofadr[0]
            self.qadr = {}
            for side in "LR":
                self.qadr[side] = [self.m.joint(f"jw{side}{a}").qposadr[0]
                                   for a in P["wheel"]["driven_axles"]]
            self.act = {side: [self.m.actuator(f"mw{side}{a}").id for a in P["wheel"]["driven_axles"]]
                        for side in "LR"}
        self.patch_gid = self.m.geom("patch").id if scene == "patch" else -1
        if scene == "board":
            self.bid = self.m.body("board").id
            self.bq = self.m.joint("broot").qposadr[0]
            self.deck_gid = self.m.geom("deck").id

    def set_wheels(self, w_left, w_right):
        for i in self.act["L"]:
            self.d.ctrl[i] = w_left
        for i in self.act["R"]:
            self.d.ctrl[i] = w_right

    def step(self, n=1):
        mujoco.mj_step(self.m, self.d, nstep=n)

    def chassis(self):
        q = self.d.qpos[self.cq:self.cq + 7]
        v = self.d.qvel[self.cv:self.cv + 6]
        roll, pitch, yaw = _quat_rpy(q[3:7])
        wz = float((self.d.xmat[self.cid].reshape(3, 3) @ v[3:6])[2])
        return {"x": float(q[0]), "y": float(q[1]), "z": float(q[2]), "roll": roll,
                "pitch": pitch, "yaw": yaw, "vx": float(v[0]), "vy": float(v[1]), "wz": wz}

    def wheel_angle_sum(self):
        return tuple(float(np.mean([self.d.qpos[a] for a in self.qadr[s]])) for s in "LR")

    def max_penetration(self):
        deepest = 0.0
        for k in range(self.d.ncon):
            c = self.d.contact[k]
            if self.patch_gid >= 0 and (c.geom1 == self.patch_gid or c.geom2 == self.patch_gid):
                continue
            deepest = max(deepest, -float(c.dist))
        return deepest

    def board(self):
        q = self.d.qpos[self.bq:self.bq + 7]
        roll, pitch, yaw = _quat_rpy(q[3:7])
        B = self.P["board"]
        R = self.d.geom_xmat[self.deck_gid].reshape(3, 3)
        c = self.d.geom_xpos[self.deck_gid]
        hx, hy, hz = B["deck_length"] / 2, B["deck_width"] / 2, B["deck_thickness"] / 2
        top = max(float((c + R @ np.array([sx * hx, sy * hy, hz]))[2])
                  for sx in (-1, 1) for sy in (-1, 1))
        return {"x": float(q[0]), "y": float(q[1]), "z": float(q[2]), "roll": roll,
                "pitch": pitch, "yaw": yaw, "deck_top_max_z": top}

    def state_bytes(self):
        return (np.asarray([self.d.time]).tobytes() + self.d.qpos.tobytes()
                + self.d.qvel.tobytes() + self.d.act.tobytes())

    def scan(self, x, y, yaw, z, n, max_range):
        a = yaw + np.arange(n) * (2 * math.pi / n)
        vec = np.stack([np.cos(a), np.sin(a), np.zeros(n)], axis=1).reshape(-1)
        dist = np.empty(n)
        gid = np.empty(n, dtype=np.int32)
        group = np.array([0, 0, 1, 0, 0, 0], dtype=np.uint8)   # the walls only
        mujoco.mj_multiRay(self.m, self.d, np.array([x, y, z], dtype=float), vec, group,
                           1, -1, gid, dist, None, n, max_range)
        dist[(gid < 0) | (dist < 0) | (dist > max_range)] = np.inf
        return dist

    def render(self, cam):
        if self._renderer is None:
            self._renderer = mujoco.Renderer(self.m, cam["height"], cam["width"])
            self._cam = mujoco.MjvCamera()
            pos, tgt = np.array(cam["pos"]), np.array(cam["target"])
            f = tgt - pos
            dist = float(np.linalg.norm(f))
            f /= dist
            self._cam.lookat[:] = tgt
            self._cam.distance = dist
            self._cam.azimuth = math.degrees(math.atan2(f[1], f[0]))
            self._cam.elevation = math.degrees(math.asin(f[2]))
        self._renderer.update_scene(self.d, self._cam)
        return self._renderer.render()
