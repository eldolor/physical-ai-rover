# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The MuJoCo body: the Rover stepped on the sim clock, its board's speed
loop, and the ground truth a test reads (3.329 B-1).

A library, not a backend: nothing in robot/ uses it yet (B-2 wires
`mode: mujoco`). One thread, a fixed step and seeded noise only, so the same
seed gives the same trajectory to the bit (B5).
"""

from __future__ import annotations

import math

import mujoco
import numpy as np

from sim.mujoco_body import model as M
from sim.mujoco_body.motor import BoardSpeedLoop
from sim.mujoco_body.params import Params, load_params

COUNTS_PER_REV = 660            # body.yaml drive.diff.counts_per_rev (the firmware's)


class MujocoBody:
    """One Rover in one scene.

    `house`: a `sim.maps` name, or None for an open floor (no walls); `world`
    a GridWorld to build from instead (its walls and objects as they are). `pose`
    is (gx, gy, theta) in the grid's frame; None takes the house's own start.
    `scene` and `start_z` go to `model.mjcf` (3.329.C: a scene's MJCF, and a
    start on a layer).
    Every run settles `params.solver.settle_s` at rest before `t` = 0 (A.1)."""

    def __init__(self, house: str | None = "scaled_house", *, params: Params | None = None,
                 pose: tuple | None = None, visuals: bool = False, settle: bool = True,
                 render_size=(960, 540), world=None, scene=None, start_z: float = 0.0):
        self.P = params or load_params()
        self.geo = M.Geometry()
        self.house = house
        from sim.grid_world import OUTLINE_CELL_M
        self.cell_m = OUTLINE_CELL_M
        boxes = []
        floor = (0.0, 0.0, 10.0, 10.0)
        if house is not None or world is not None:
            # `world`: a GridWorld already built (B-2's backend shares its
            # robot's), else the house `house` names.
            if world is None:
                from sim.maps import build_world
                world = build_world(house)
            w = world
            self.world = w
            boxes = M.house_boxes(w, self.P, self.cell_m)
            W, H = w.width * self.cell_m, w.height * self.cell_m
            floor = (W / 2, -H / 2, W / 2 + 0.5, H / 2 + 0.5)
            if pose is None:
                pose = (w.x, w.y, w.theta)
        else:
            self.world = None
        if pose is None:
            pose = (0.0, 0.0, 0.0)
        self.start_grid = tuple(pose)
        wpose = M.grid_to_world(*pose, self.cell_m)
        self.xml = M.mjcf(self.P, self.geo, boxes=boxes, floor=floor, pose=wpose,
                          visuals=visuals, render_size=render_size, scene=scene, start_z=start_z)
        self.m = mujoco.MjModel.from_xml_string(self.xml)
        self.d = mujoco.MjData(self.m)
        self._ids()
        self.loop = BoardSpeedLoop(self.P, self.geo.wheel_r)
        self._steps_per_loop = int(round(self.P.motor["board_loop_s"] / self.m.opt.timestep))
        if self._steps_per_loop < 1:
            raise ValueError("the board loop is shorter than a physics step")
        self._step_count = 0
        self.setpoint = (0.0, 0.0)          # rad/s, left and right
        mujoco.mj_forward(self.m, self.d)
        if settle:
            self.advance(self.P.solver["settle_s"])
        self.t0 = self.d.time

    # -- indices ---------------------------------------------------------------

    def _ids(self):
        m = self.m
        self.chassis_id = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "chassis")
        self.root_qadr = m.jnt_qposadr[mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, "root")]
        self.root_vadr = m.jnt_dofadr[mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, "root")]
        self.wheel_qadr = {n: m.jnt_qposadr[mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, f"wheel_{n}")]
                           for n in M.WHEELS}
        self.wheel_vadr = {n: m.jnt_dofadr[mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, f"wheel_{n}")]
                           for n in M.WHEELS}
        self.act = {n: mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_ACTUATOR, f"motor_{n}")
                    for n in M.DRIVEN}
        self.rover_geoms = set()
        self.obstacle_geoms = set()
        for g in range(m.ngeom):
            if m.geom_group[g] == M.G_ROVER_COL:
                self.rover_geoms.add(g)
            elif m.geom_group[g] == M.G_OBSTACLE:
                self.obstacle_geoms.add(g)
        enc = self.P.motor["encoder_wheel"]
        idx = {"front": 0, "rear": len(self.geo.axle_x) - 1}[enc]
        self.encoder_wheels = (f"L{idx}", f"R{idx}")

    # -- commands and time -----------------------------------------------------

    def set_wheel_velocity(self, left_rad_s: float, right_rad_s: float) -> None:
        """A standing command, as the board's T:1 sets its PID targets. Both
        wheels are scaled by one factor into the board's per-wheel limit, so
        the turn holds (as `robot/hardware_robot.py` and `MockRobot` do)."""
        from sim.mock_robot import BOARD_MAX_WHEEL_M_S
        left, right = float(left_rad_s), float(right_rad_s)
        if not (math.isfinite(left) and math.isfinite(right)):
            left = right = 0.0
        fastest = max(abs(left), abs(right)) * self.geo.wheel_r
        if fastest > BOARD_MAX_WHEEL_M_S:
            k = BOARD_MAX_WHEEL_M_S / fastest
            left, right = left * k, right * k
        self.setpoint = (left, right)

    def encoder_counts(self) -> tuple:
        """Whole encoder counts, one encoder a side (A.3)."""
        per_rad = COUNTS_PER_REV / (2 * math.pi)
        return tuple(math.floor(self.d.qpos[self.wheel_qadr[n]] * per_rad) for n in self.encoder_wheels)

    def step(self) -> None:
        """One physics step; the board loop runs every `board_loop_s`."""
        if self._step_count % self._steps_per_loop == 0:
            u_left, u_right = self.loop.tick(self.setpoint, self.encoder_counts())
            for n in M.DRIVEN:
                self.d.ctrl[self.act[n]] = u_left if n.startswith("L") else u_right
        mujoco.mj_step(self.m, self.d)
        self._step_count += 1

    def advance(self, seconds: float, each_step=None) -> None:
        """`seconds` of physics, rounded to whole steps; a positive time
        shorter than half a step is refused rather than silently skipped."""
        n = int(round(seconds / self.m.opt.timestep))
        if seconds > 0 and n == 0:
            raise ValueError(f"advance({seconds}): under half a {self.m.opt.timestep} s step")
        self.advance_steps(n, each_step)

    def advance_steps(self, n: int, each_step=None) -> None:
        for _ in range(int(n)):
            self.step()
            if each_step is not None:
                each_step(self)

    @property
    def time(self) -> float:
        """Seconds since the settle ended."""
        return self.d.time - getattr(self, "t0", 0.0)

    # -- ground truth (A.4) ----------------------------------------------------

    def pose_world(self) -> tuple:
        """The chassis' (x, y, yaw) in the world frame, from the free joint."""
        q = self.d.qpos[self.root_qadr:self.root_qadr + 7]
        w, x, y, z = q[3:7]
        yaw = math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
        return float(q[0]), float(q[1]), yaw

    def pose_grid(self) -> tuple:
        return M.world_to_grid(*self.pose_world(), self.cell_m)

    def body_positions(self) -> np.ndarray:
        """Every body's world position (for the at-rest check)."""
        return np.array(self.d.xpos, copy=True)

    def wheel_angles(self) -> dict:
        return {n: float(self.d.qpos[self.wheel_qadr[n]]) for n in M.WHEELS}

    def speed(self) -> float:
        v = self.d.qvel[self.root_vadr:self.root_vadr + 3]
        return float(math.hypot(v[0], v[1]))

    def contacts(self) -> list:
        """Rover-obstacle contacts (A.4): [(rover geom, obstacle geom, dist)]."""
        out = []
        for i in range(self.d.ncon):
            c = self.d.contact[i]
            g1, g2 = int(c.geom1), int(c.geom2)
            if c.dist > 0:
                continue
            if g1 in self.rover_geoms and g2 in self.obstacle_geoms:
                out.append((self.m.geom(g1).name, self.m.geom(g2).name, float(c.dist)))
            elif g2 in self.rover_geoms and g1 in self.obstacle_geoms:
                out.append((self.m.geom(g2).name, self.m.geom(g1).name, float(c.dist)))
        return out

    def max_penetration(self) -> float:
        """The deepest interpenetration over every contact pair, metres (K2's
        quantity: any rigid pair, the floor's included)."""
        worst = 0.0
        for i in range(self.d.ncon):
            worst = max(worst, -float(self.d.contact[i].dist))
        return worst

    def state_bytes(self) -> bytes:
        """The full physics state plus the board loop's, for B5's bit-for-bit check."""
        spec = mujoco.mjtState.mjSTATE_FULLPHYSICS
        buf = np.empty(mujoco.mj_stateSize(self.m, spec))
        mujoco.mj_getState(self.m, self.d, buf, spec)
        return buf.tobytes() + self.loop.state_bytes()
