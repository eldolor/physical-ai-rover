# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.A1: Genesis (genesis-world 1.5.0, CPU backend) behind the bake-off's
adapter API (ADAPTER.md).

Setup, as Genesis's own documentation and docstrings recommend it (recorded,
with the reasons and the deviations, in ../genesis/SETUP.md):
* `gs.init(backend=gs.cpu, precision="64")`; the rigid solver alone at the
  documented default step `SimOptions(dt=0.01)`, one substep, the default
  `RigidOptions()` (approximate_implicitfast, Newton, pyramidal cone,
  constraint_timeconst 0.01 floored at 2 dt = 0.02);
* the Rover as a URDF the adapter writes (Genesis loads articulated robots
  from URDF/MJCF; an MJCF's contype masks only apply inside the MJCF, a URDF's
  apply scene-wide), `default_armature=None` so the wheels carry params.json's
  inertia and no invented rotor inertia;
* the motor law as Genesis's native velocity control (`set_dofs_kv(kv)`,
  `set_dofs_force_range(+/-tau_max)`, `control_dofs_velocity`): force =
  clip(kv (w_cmd - w)), every step, kv folded into the implicit integration.
  Genesis adds h*kv to the wheel's inertia even while the force is clamped
  (SETUP.md: a deviation; the explicit law is unstable at this step). The
  middle wheels in force mode at zero (free);
* friction: Genesis takes the pair's MAXIMUM of the two geoms' coefficients
  (collider/contact.py). Every Rover, floor, lip and patch geom carries the
  run's friction; the board's geoms carry 0.01 (Genesis's own floor on a
  pair), so Rover-board is the run's. Genesis has no per-pair override, so
  the board stands on its own coincident floor plane carrying board.friction,
  the two floors split by contype/conaffinity bitmasks;
* the board: one Mesh morph from an OBJ of two convex parts (deck box,
  rocker), one density;
* the patch: the rigid solver's soft contact (per-geom `sol_params`,
  MuJoCo-style timeconst/dampratio/solimp). Genesis AVERAGES the two geoms'
  sol_params on a contact, so the patch geom carries dampratio
  2*0.7 - 1.0 = 0.4 (the pair's mean is params' 0.7) and its timeconst is
  bisected so the Rover at rest sinks the asked depth; cached in
  ../genesis/patch_calibration.json;
* scan: Genesis's Lidar sensor (BVH ray casting against the collision geoms)
  on a fixed, collision-free mount moved to the asked pose, one scene step to
  refresh it;
* render: Genesis's rasterizer camera (`scene.add_camera`), off-screen (EGL).
"""

from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path

import numpy as np

os.environ.setdefault("PYOPENGL_PLATFORM", "egl")

import common as C  # noqa: E402

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "genesis"
ROUND = os.environ.get("BAKEOFF_ROUND", "1")
# Round 1: SimOptions' documented default step. Round 2 (amendment 6, the
# user): 1 ms, the patch recalibrated in its own cache.
CAL = OUT / ("patch_calibration.json" if ROUND == "1" else "patch_calibration_r2.json")
DT = 0.01 if ROUND == "1" else 0.001  # round 1: hello_genesis, control_your_robot
ROVER_DR = 1.0            # the default dampratio every unsoftened geom carries
SOLIMP = (0.9, 0.95, 0.001, 0.5, 2.0)   # Genesis's default impedance (gu.default_solver_params)

# contact bitmasks. Genesis applies an MJCF's masks to its own geoms only
# (rigid_entity.py, is_local_collision_mask), so the Rover is a URDF (its
# geoms parse as contype = conaffinity = 1) and the board a Mesh morph, both
# global. The pair rule is (ct_a & ca_b) | (ct_b & ca_a).
CT_FLOOR, CA_FLOOR = 1, 0      # meets the Rover (1, 1) and the lip-less rest; not the board
CT_BFLOOR, CA_BFLOOR = 2, 2    # the board's own floor: meets the board, not the Rover
CT_BOARD, CA_BOARD = 1, 2      # meets the Rover and its own floor, not the Rover's floor

_gs = None
BUILD_LOG = []            # (scene, seconds) per scene.build(), for SETUP.md's K7 note


def _genesis():
    global _gs
    if _gs is None:
        import genesis as gs
        gs.init(backend=gs.cpu, precision="64", logging_level="warning", seed=0)
        _gs = gs
    return _gs


def _quat_rpy(q):
    w, x, y, z = q
    roll = math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y))
    pitch = math.asin(max(-1.0, min(1.0, 2 * (w * y - z * x))))
    yaw = math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
    return roll, pitch, yaw


def _yaw_quat(yaw):
    return (math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2))


def _np(t):
    return np.asarray(t.detach().cpu().numpy() if hasattr(t, "detach") else t, dtype=np.float64)


# -- the models ----------------------------------------------------------------

def _box_inertia(m, a, b, c):
    return (m * (b * b + c * c) / 12, m * (a * a + c * c) / 12, m * (a * a + b * b) / 12)


def rover_urdf(P) -> Path:
    """The Rover at the origin (the morph's pos/quat place it): a chassis box,
    six wheel cylinders on continuous joints about the chassis' y axis, a
    visual-only stripe on each wheel and a nose marker. Inertias are the
    solids' (uniform density). Parent-child contacts are excluded by
    Genesis's default (enable_adjacent_collision=False)."""
    ch, wh = P["chassis"], P["wheel"]
    cz = C.chassis_centre_z(P)
    L, W, H = ch["length"], ch["width"], ch["height"]
    ix, iy, iz = _box_inertia(ch["mass"], L, W, H)
    r, w, m = wh["radius"], wh["width"], wh["mass"]
    i_ax = 0.5 * m * r * r                       # about the axle (y)
    i_tr = m * (3 * r * r + w * w) / 12          # across it
    parts = [f"""  <link name="chassis">
    <inertial><origin xyz="0 0 0"/><mass value="{ch['mass']}"/>
      <inertia ixx="{ix}" iyy="{iy}" izz="{iz}" ixy="0" ixz="0" iyz="0"/></inertial>
    <collision><geometry><box size="{L} {W} {H}"/></geometry></collision>
    <visual><geometry><box size="{L} {W} {H}"/></geometry><material name="blue"><color rgba=".2 .45 .8 1"/></material></visual>
    <visual><origin xyz="{L / 2 - 0.03} 0 {H / 2}"/><geometry><box size="0.06 0.06 0.02"/></geometry>
      <material name="red"><color rgba=".9 .2 .2 1"/></material></visual>
  </link>"""]
    for i, (side, x, y) in enumerate(C.wheel_positions(P)):
        name = f"w{side}{i % 3}"
        parts.append(f"""  <link name="{name}">
    <inertial><origin xyz="0 0 0"/><mass value="{m}"/>
      <inertia ixx="{i_tr}" iyy="{i_ax}" izz="{i_tr}" ixy="0" ixz="0" iyz="0"/></inertial>
    <collision><origin rpy="1.5707963267948966 0 0"/><geometry><cylinder radius="{r}" length="{w}"/></geometry></collision>
    <visual><origin rpy="1.5707963267948966 0 0"/><geometry><cylinder radius="{r}" length="{w}"/></geometry>
      <material name="tyre"><color rgba=".15 .15 .15 1"/></material></visual>
    <visual><geometry><box size="{2 * r * 0.95} {w + 0.001} 0.008"/></geometry>
      <material name="stripe"><color rgba="1 .85 .1 1"/></material></visual>
  </link>
  <joint name="j{name}" type="continuous">
    <parent link="chassis"/><child link="{name}"/>
    <origin xyz="{x} {y} {r - cz}"/><axis xyz="0 1 0"/>
  </joint>""")
    xml = '<?xml version="1.0"?>\n<robot name="rover">\n' + "\n".join(parts) + "\n</robot>\n"
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "rover.urdf"
    if not path.exists() or path.read_text() != xml:
        path.write_text(xml)
    return path


def board_obj(P) -> tuple[Path, float]:
    """The board as one OBJ of two convex parts (the deck box and the rocker,
    common.board_arc_vertices), loaded as one Mesh morph: one link, one geom
    per part. Returns the file and the one density that gives params' mass
    (so the centre of mass is the solid's)."""
    B = P["board"]
    rv = C.board_arc_vertices(P)
    rf = C._hull_faces(rv)
    hx, hy, t = B["deck_length"] / 2, B["deck_width"] / 2, B["deck_thickness"]
    dv = [(sx * hx, sy * hy, z) for z in (0.0, t) for sy in (-1, 1) for sx in (-1, 1)]
    # deck faces (outward): bottom, top, -y, +y, -x, +x over the 8 corners above
    df = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
          (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    lines = ["o deck"] + [f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in dv]
    lines += [f"f {a + 1} {b + 1} {c + 1}" for a, b, c in df]
    lines += ["o rocker"] + [f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in rv]
    lines += [f"f {a + 9} {b + 9} {c + 9}" for a, b, c in rf]
    text = "\n".join(lines) + "\n"
    path = OUT / "board.obj"
    OUT.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.read_text() != text:
        path.write_text(text)
    deck_vol = B["deck_length"] * B["deck_width"] * B["deck_thickness"]
    R, c = B["arc_radius"], B["arc_chord"]
    th = 2 * math.asin(c / 2 / R)
    rock_vol = 0.5 * R * R * (th - math.sin(th)) * B["deck_width"]
    return path, B["mass"] / (deck_vol + rock_vol)


def _patch_sol(tc):
    return np.array([tc, 2 * P_DAMP[0] - ROVER_DR, *SOLIMP])


P_DAMP = [0.7]   # set from params at build


# -- the patch's calibration ---------------------------------------------------

def _rover_default_tc(sim):
    """The Rover's geoms' resolved timeconst (the solver's default, floored at
    2 dt), read back from Genesis."""
    return float(_np(sim.rover.geoms[0].get_sol_params())[0])


def calibrate(P, sink_mm, friction):
    """The patch geom's timeconst giving the asked rest sinkage, found by
    bisection in ONE built scene (sol_params set at run time, state reset)."""
    table = json.loads(CAL.read_text()) if CAL.exists() else {}
    key = f"{sink_mm:.3f}"
    if key in table:
        return table[key]["patch_timeconst"], table[key]["measured_mm"]
    x = P["patch"]["x0"] + 1.0
    sim = Sim(P, "patch", friction=friction, pose=(x, 0.0, 0.0), _patch_tc=None)
    tc_rover = _rover_default_tc(sim)
    geom = sim.patch.geoms[0]

    def rest_z(sol):
        sim.scene.reset()
        geom.set_sol_params(sol)
        sim.set_wheels(0.0, 0.0)
        sim.scene.step()
        for _ in range(int(round(2.0 / DT)) - 1):
            sim.scene.step()
        return float(_np(sim.rover.get_pos())[2])

    # the rigid reference: the patch carrying the Rover's own parameters
    rigid = rest_z(np.array([tc_rover, ROVER_DR, *SOLIMP]))
    lo, hi = tc_rover, 2.0
    best = None
    for _ in range(40):
        tc = math.sqrt(lo * hi)
        sink = (rigid - rest_z(_patch_sol(tc))) * 1000
        best = (tc, sink)
        if abs(sink - sink_mm) < 0.05:
            break
        if sink < sink_mm:
            lo = tc
        else:
            hi = tc
    table[key] = {"patch_timeconst": best[0], "measured_mm": best[1], "rigid_ref_z": rigid,
                  "rover_timeconst": tc_rover, "pair_timeconst": 0.5 * (best[0] + tc_rover),
                  "pair_dampratio": P_DAMP[0], "patch_dampratio": 2 * P_DAMP[0] - ROVER_DR}
    OUT.mkdir(parents=True, exist_ok=True)
    CAL.write_text(json.dumps(table, indent=1, sort_keys=True) + "\n")
    return best


# -- the adapter -----------------------------------------------------------------

class Sim:
    dt = DT

    def __init__(self, P, scene, *, friction, sink_mm=None, pose=(0.0, 0.0, 0.0),
                 render=False, _patch_tc="calibrate"):
        gs = _genesis()
        self.P, self.scene_name = P, scene
        P_DAMP[0] = P["patch"]["damping_ratio"]
        self.calibrated_sink_mm = None
        patch_tc = None
        if scene == "patch" and _patch_tc == "calibrate":
            sk = sink_mm if sink_mm is not None else P["patch"]["sink_mm_default"]
            patch_tc, self.calibrated_sink_mm = calibrate(P, sk, friction)
        cam_cfg = P["camera"]
        sc = gs.Scene(
            sim_options=gs.options.SimOptions(dt=DT, gravity=(0.0, 0.0, -P["gravity"])),
            rigid_options=gs.options.RigidOptions(),
            vis_options=gs.options.VisOptions(show_world_frame=False),
            show_viewer=False,
        )
        self.scene = sc
        mu = friction
        self.rover = self.patch = self.board_ent = self.mount = None
        self.lidar = None
        self._lidar_n = None
        if scene != "walls":
            sc.add_entity(gs.morphs.Plane(contype=CT_FLOOR, conaffinity=CA_FLOOR),
                          material=gs.materials.Rigid(friction=mu))
        if scene == "lip":
            L = P["lip"]
            sc.add_entity(gs.morphs.Box(pos=(L["x0"] + L["length"] / 2, 0.0, L["height"] / 2),
                                        size=(L["length"], L["width"], L["height"]), fixed=True),
                          material=gs.materials.Rigid(friction=mu),
                          surface=gs.surfaces.Default(color=(0.55, 0.4, 0.3)))
        if scene == "patch":
            Pa = P["patch"]
            self.patch = sc.add_entity(
                gs.morphs.Box(pos=(Pa["x0"] + Pa["length"] / 2, 0.0, Pa["thickness"] / 2),
                              size=(Pa["length"], Pa["width"], Pa["thickness"]), fixed=True),
                material=gs.materials.Rigid(friction=mu),
                surface=gs.surfaces.Default(color=(0.75, 0.7, 0.55)))
        if scene == "board":
            B = P["board"]
            # the board's own floor: coincident, 0.6, seen by the board alone
            sc.add_entity(gs.morphs.Plane(contype=CT_BFLOOR, conaffinity=CA_BFLOOR, visualization=False),
                          material=gs.materials.Rigid(friction=B["friction"]))
            obj, dens = board_obj(P)
            self.board_ent = sc.add_entity(
                gs.morphs.Mesh(file=str(obj), pos=(B["near_edge_x"] + B["deck_length"] / 2, 0.0,
                                                   C.board_sagitta(P)),
                               file_meshes_are_zup=True, decimate=False,
                               contype=CT_BOARD, conaffinity=CA_BOARD),
                material=gs.materials.Rigid(rho=dens, friction=0.01),
                surface=gs.surfaces.Default(color=(0.85, 0.6, 0.3)))
        if scene == "walls":
            W = C.walls()
            for (a, b, c, d) in W["boxes"]:
                sc.add_entity(gs.morphs.Box(pos=((a + c) / 2, (b + d) / 2, W["height"] / 2),
                                            size=(c - a, d - b, W["height"]), fixed=True),
                              surface=gs.surfaces.Default(color=(0.8, 0.8, 0.8)))
            self.mount = sc.add_entity(gs.morphs.Box(size=(0.01, 0.01, 0.01), pos=(0.0, 0.0, 0.0),
                                                     fixed=True, collision=False))
            S = P["scan"]
            self._add_lidar(S["rays"], S["max_range"])
        else:
            x0, y0, yaw0 = pose
            base_z = 0.0
            if scene == "patch" and x0 >= P["patch"]["x0"]:
                base_z = P["patch"]["thickness"]
            self.rover = sc.add_entity(
                gs.morphs.URDF(file=str(rover_urdf(P)), pos=(x0, y0, C.chassis_centre_z(P) + base_z),
                               quat=_yaw_quat(yaw0), default_armature=None),
                material=gs.materials.Rigid(friction=mu))
        self.cam = None
        if render:
            self.cam = sc.add_camera(res=(cam_cfg["width"], cam_cfg["height"]), pos=(1.0, -1.0, 1.0),
                                     lookat=(0.0, 0.0, 0.0), fov=cam_cfg["fovy_deg"], GUI=False)
        t0 = time.perf_counter()
        sc.build()
        BUILD_LOG.append((scene, time.perf_counter() - t0))
        self.build_s = BUILD_LOG[-1][1]
        self._t = 0.0
        if self.rover is not None:
            names = {j.name: j for j in self.rover.joints}
            driven = P["wheel"]["driven_axles"]
            self.dof = {s: [names[f"jw{s}{a}"].dofs_idx_local[0] for a in driven] for s in "LR"}
            self.free_dofs = [names[f"jw{s}{a}"].dofs_idx_local[0] for s in "LR"
                              for a in range(3) if a not in driven]
            self.drive_dofs = self.dof["L"] + self.dof["R"]
            mo = P["motor"]
            n = len(self.drive_dofs)
            self.rover.set_dofs_kp(np.zeros(n), self.drive_dofs)
            self.rover.set_dofs_kv(np.full(n, mo["kv"]), self.drive_dofs)
            self.rover.set_dofs_force_range(np.full(n, -mo["tau_max"]), np.full(n, mo["tau_max"]),
                                            self.drive_dofs)
            self.rover.set_dofs_kv(np.zeros(len(self.free_dofs)), self.free_dofs)
            self.rover.control_dofs_force(np.zeros(len(self.free_dofs)), self.free_dofs)
            self.set_wheels(0.0, 0.0)
        if self.patch is not None:
            self.patch_gidx = {g.idx for g in self.patch.geoms}
            if patch_tc is not None:
                self.patch.geoms[0].set_sol_params(_patch_sol(patch_tc))
        else:
            self.patch_gidx = set()

    # -- the API ---------------------------------------------------------------

    def set_wheels(self, w_left, w_right):
        self._wcmd = np.array([w_left] * len(self.dof["L"]) + [w_right] * len(self.dof["R"]), dtype=float)
        self.rover.control_dofs_velocity(self._wcmd, self.drive_dofs)

    def step(self, n=1):
        for _ in range(n):
            self.scene.step()
        self._t += n * DT

    def chassis(self):
        pos = _np(self.rover.get_pos())
        q = _np(self.rover.get_quat())
        v = _np(self.rover.get_vel())
        w = _np(self.rover.get_ang())
        roll, pitch, yaw = _quat_rpy(q)
        return {"x": float(pos[0]), "y": float(pos[1]), "z": float(pos[2]), "roll": roll,
                "pitch": pitch, "yaw": yaw, "vx": float(v[0]), "vy": float(v[1]), "wz": float(w[2])}

    def wheel_angle_sum(self):
        q = _np(self.rover.get_dofs_position(self.drive_dofs))
        k = len(self.dof["L"])
        return (float(np.mean(q[:k])), float(np.mean(q[k:])))

    def max_penetration(self):
        c = self.scene.sim.rigid_solver.collider.get_contacts(as_tensor=True, to_torch=True)
        if c is None:
            return 0.0
        pen = _np(c["penetration"]).reshape(-1)
        if pen.size == 0:
            return 0.0
        if self.patch_gidx:
            ga = _np(c["geom_a"]).reshape(-1).astype(int)
            gb = _np(c["geom_b"]).reshape(-1).astype(int)
            keep = np.array([(a not in self.patch_gidx) and (b not in self.patch_gidx)
                             for a, b in zip(ga, gb)], dtype=bool)
            pen = pen[keep]
        return float(pen.max()) if pen.size else 0.0

    def board(self):
        pos = _np(self.board_ent.get_pos())
        q = _np(self.board_ent.get_quat())
        roll, pitch, yaw = _quat_rpy(q)
        B = self.P["board"]
        w, x, y, z = q
        R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                      [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                      [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])
        hx, hy, t = B["deck_length"] / 2, B["deck_width"] / 2, B["deck_thickness"]
        top = max(float((pos + R @ np.array([sx * hx, sy * hy, t]))[2])
                  for sx in (-1, 1) for sy in (-1, 1))
        return {"x": float(pos[0]), "y": float(pos[1]), "z": float(pos[2]), "roll": roll,
                "pitch": pitch, "yaw": yaw, "deck_top_max_z": top}

    def state_bytes(self):
        parts = [np.asarray([self._t], dtype=np.float64).tobytes()]
        for e in self.scene.entities:
            if getattr(e, "n_qs", 0):
                parts.append(_np(e.get_qpos()).astype(np.float64).tobytes())
            if getattr(e, "n_dofs", 0):
                parts.append(_np(e.get_dofs_velocity()).astype(np.float64).tobytes())
        return b"".join(parts)

    def _add_lidar(self, n, max_range):
        gs = _gs
        angles = [k * 360.0 / n for k in range(n)]
        self.lidar = self.scene.add_sensor(gs.sensors.Lidar(
            entity_idx=self.mount.idx, link_idx_local=0,
            pattern=gs.sensors.SphericalPattern(angles=(angles, [0.0])),
            max_range=max_range, no_hit_value=-1.0, return_world_frame=False))
        self._lidar_n = n

    def scan(self, x, y, yaw, z, n, max_range):
        if n != self._lidar_n or max_range != self.P["scan"]["max_range"]:
            raise ValueError("the lidar is built for params' scan (rays, max_range)")
        self.mount.set_pos(np.array([x, y, z], dtype=float))
        self.mount.set_quat(np.array(_yaw_quat(yaw), dtype=float))
        self.scene.step()
        d = _np(self.lidar.read().distances).reshape(-1)
        d = d.copy()
        d[(d < 0) | (d > max_range)] = np.inf
        return d

    def render(self, cam):
        if self.cam is None:
            raise RuntimeError("Sim was built with render=False")
        self.cam.set_pose(pos=np.asarray(cam["pos"], dtype=float),
                          lookat=np.asarray(cam["target"], dtype=float), up=np.array([0.0, 0.0, 1.0]))
        rgb = self.cam.render(rgb=True)[0]
        return np.ascontiguousarray(_np(rgb).astype(np.uint8)[..., :3])
