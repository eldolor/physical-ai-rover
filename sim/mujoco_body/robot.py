# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""`mode: mujoco`: the MuJoCo body behind `RobotInterface` (3.329 B-2).

In process, as the user chose at 3.329.AU: the robot server's wheel loop
calls `set_wheel_velocity()` and `advance(dt)`, and `advance` runs whole
1 ms physics steps (`MujocoBody`, B-1), the board's speed loop every 10 ms
inside them and the sensors on the same stepped clock (design A.3):

* **The D500 scan**: point k cast at t0 + k/4500 s from the lidar site's
  pose in that step (one `mj_multiRay` call a step for the ~4.5 points due),
  in the chassis' plane, terrain and obstacles seen, the Rover never; a
  revolution assembled by the car's own driver code
  (`robot.lidar_ld19.bin_scan`: nearest per 1-degree bin). Its age is the
  oldest point's, on the sim clock (`sensor_age_s`).
* **The depth grid**, on call: the level row's 8 zones over 60 degrees from
  the lens (the xacro's camera, panned with the gimbal), level in the
  chassis' plane, obstacles only, as a range from the bumper line; and the
  floor band's 96 columns over 73 degrees from 6.5 cm ahead, at
  `floor_band_threshold_m` off the floor.
* **The encoders and odometry**: one encoder a side on its encoder wheel
  (`params.yaml`), whole counts at 660 a revolution; the odometers in
  0.1 mm (the firmware fork's), positions and odometry from them as
  `HardwareRobot` derives them, at body.yaml's nominal track (track_scrub
  1.0, A.3: no unit file for a simulated body).
* **The IMU**: MuJoCo's accelerometer and gyro at the IMU site, each sample
  the mean of its 50 ms of per-step readings, through `raw_from_body` and
  the same `AttitudeEstimator` the car's host runs.

What this body does NOT have yet, and refuses rather than fakes: movers
(a GridWorld person would walk through MuJoCo's walls), drop cells, low
steps and slip (C's terrain), sensor noise and odometry drift (each needs a
named seed, A.3). The camera's picture is the grid's render at the body's
pose (`MockRobot.get_camera_frame`): perception is not what 3.329 tests.

Everything that reads or steps the MuJoCo state holds one lock: the robot
server reads sensors on its threadpool while the wheel loop steps, and
`MjData` is not thread-safe.
"""

from __future__ import annotations

import math
import os
import threading
from typing import Optional

import mujoco
import numpy as np

from robot import interface
from robot.attitude import AttitudeEstimator, raw_from_body
from robot.interface import unusable_scan
from robot.lidar_ld19 import RANGE_MAX_M, RANGE_MIN_M, bin_points, bin_scan
from sim import renderer
from sim.grid_world import CELL_DROP
from sim.mock_robot import (FLOOR_BAND_COLS, FLOOR_BAND_FOV_DEG, FLOOR_BAND_MAX_CM,
                            FLOOR_BAND_MIN_CM, FLOOR_BAND_ORIGIN_X_CM, IMU_STALE_S,
                            MockRobot, phantom_setting)
from sim.mujoco_body import model as M
from sim.mujoco_body.body import COUNTS_PER_REV, MujocoBody
from sim.mujoco_body.params import Params, load_params

LIDAR_RATE_HZ = 10.0            # the D500 (sim/fake_lidar.py RATE_HZ)
LIDAR_POINTS_PER_S = 4500.0     # 450 points a revolution (sim/fake_lidar.py)
LIDAR_POINTS = int(round(LIDAR_POINTS_PER_S / LIDAR_RATE_HZ))
ODOMETER_M = 1e-4               # the fork's odometers: whole 0.1 mm (3.28-3.29)
DISTANCE_CAP_CM = 300.0         # MockRobot.get_distance(): distance_ahead()'s 10 cells x 30
LEVEL_REACH_M = renderer.FPV_MAX_DIST * 0.30    # the grid's level-row horizon, 4.2 m
FEEDBACK_S = 0.05               # the board's feedback frames, 20 Hz (A.3): odometry's path
# A verb carried out in process ends with the body at rest (`verb_done`):
# planar speed, yaw rate and both odometers still for REST_HOLD_S, within
# REST_MAX_S. The thresholds are this module's, stated here, not measured.
REST_SPEED_MM_S = 1.0
REST_YAW_DPS = 0.5
REST_HOLD_S = 0.05
REST_MAX_S = 1.0

# geomgroup inclusion masks (A.3): what each sensor sees. Never the Rover.
_MASK_LIDAR = np.array([1 if g in (M.G_TERRAIN, M.G_OBSTACLE) else 0 for g in range(6)], np.uint8)
_MASK_OBSTACLE = np.array([1 if g == M.G_OBSTACLE else 0 for g in range(6)], np.uint8)


def _body_dirs(bearings_rad) -> np.ndarray:
    """Unit vectors in the body frame (x ahead, y left) for bearings
    CLOCKWISE positive off ahead -- the project's convention."""
    b = np.asarray(bearings_rad, float)
    return np.stack([np.cos(b), -np.sin(b), np.zeros_like(b)], axis=1)


def refuse_grid_only(world) -> None:
    """What the grid world can carry and this body cannot (yet): refused by
    name, never half-modelled."""
    if world.movers or world.disc_movers:
        raise ValueError("mode: mujoco has no movers yet: a grid person would walk through "
                         "MuJoCo's walls (unset SIM_MOVERS)")
    if any(CELL_DROP in row for row in world.layout):
        raise ValueError("mode: mujoco has no drop geometry yet (3.329.C): this house has a drop")


class MujocoRobot(MockRobot):
    """`MockRobot`'s grid world, camera, gimbal and verbs; MuJoCo's motion,
    encoders, scan, depth grid and IMU. The `GridWorld` takes the body's pose
    after every advance, so `world.mode: sim` (MockWorld) maps the house from
    where the physics put the Rover (A.5)."""

    def __init__(self, world, realtime: bool = False, params: Optional[Params] = None,
                 render: bool = True, render_width: Optional[int] = None,
                 render_height: Optional[int] = None, battery=None, visuals: bool = False,
                 video_size=(960, 540)):
        refuse_grid_only(world)
        super().__init__(world, realtime=realtime, render=render, render_width=render_width,
                         render_height=render_height, battery=battery, drop_sensor=False,
                         drop_mode="off", imu_noise=False, slip_low=False, low_steps=False)
        self._lock = threading.RLock()
        self.P = params or load_params()
        desc = self.describe()
        self.wheel_r = desc.drive.diff.wheel_radius_m
        self.track_m = desc.drive.diff.track_m              # nominal: track_scrub 1.0 (A.3)
        self.lidar_yaw_deg = desc.calibration.lidar_yaw_deg
        # `visuals`: the CAD meshes, for a video only (no mass, no contact).
        self.body = MujocoBody(None, world=world, params=self.P,
                               pose=(world.x, world.y, world.theta), settle=False,
                               visuals=visuals, render_size=video_size)
        b, m = self.body, self.body.m
        self.ts = float(m.opt.timestep)
        self._chassis = b.chassis_id
        self._lidar_site = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, "lidar")
        self._accel_adr = m.sensor_adr[mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SENSOR, "imu_accel")]
        self._gyro_adr = m.sensor_adr[mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SENSOR, "imu_gyro")]
        self._enc_qadr = tuple(b.wheel_qadr[n] for n in b.encoder_wheels)
        # The lidar: point k's bearing in the body, clockwise (its own angle
        # k * 0.8 degrees plus the mounting yaw, as sim/fake_lidar.py casts).
        dev = np.arange(LIDAR_POINTS) * 360.0 / LIDAR_POINTS
        self._lidar_dev_deg = dev
        self._lidar_dirs = _body_dirs(np.radians(dev + self.lidar_yaw_deg))
        self._ray_id = np.zeros(LIDAR_POINTS, np.int32)
        self._ray_dist = np.zeros(LIDAR_POINTS, np.float64)
        # The camera (xacro): pan axis, lens ahead of it and above.
        self._pan_x = M.xacro_property("pan_x")
        self._cam_x = M.xacro_property("camera_x")
        self._lens_z = M.xacro_property("pan_z") + M.xacro_property("camera_up") + b.geo.wheel_r
        # The level row reads from the bumper line, as MockRobot's from its
        # cell's edge: the lens sits this far behind the front at pan 0.
        self.lens_to_bumper_m = b.geo.length / 2 - (self._pan_x + self._cam_x)
        sen = self.P.sensors
        self._imu_steps = max(1, int(round(float(sen["imu_window_s"]) / self.ts)))
        self._band_z = float(sen["floor_band_threshold_m"])
        self._frame_steps = max(1, int(round(FEEDBACK_S / self.ts)))
        # The settle (A.1), with every sensor running, then t = 0. The IMU is
        # stamped on the world's clock (get_attitude() reads world.sim_time):
        # the settle's samples fall before its 0, so the estimator has its
        # level by t = 0 and its clock never steps back.
        settle_steps = int(round(self.P.solver["settle_s"] / self.ts))
        self._world_t0 = self.world.sim_time
        b.t0 = b.d.time + settle_steps * self.ts
        self._attitude = AttitudeEstimator()
        self._reset_sensor_state()
        b.advance_steps(settle_steps, self._each_step)
        b.t0 = b.d.time
        self._sync_pose()
        self._enc0 = tuple(float(b.d.qpos[q]) for q in self._enc_qadr)
        self._counts0 = b.encoder_counts()
        self._odo_last = self._travel_m()
        self._path_m = 0.0
        self._carry_s = 0.0

    def _reset_sensor_state(self) -> None:
        self._lidar_t0 = self.body.d.time
        self._lidar_k = 0
        self._rev = []
        self._prev_bins = None
        self._scan = None
        self._scan_oldest = None
        self._imu_sum = np.zeros(6)
        self._imu_n = 0
        self._raw = None
        self._steps_since_loop = 0

    # ---------- the stepped clock ----------

    def _body_clock(self) -> float:
        """Seconds on the world's clock for the body's current time."""
        return self._world_t0 + (self.body.d.time - self.body.t0)

    def _each_step(self, body) -> None:
        """After every physics step: the lidar points now due, the IMU's
        window, and (each board loop) the odometers' path."""
        d, m = body.d, body.m
        # The lidar: every point whose instant has come, cast from the
        # site's pose in this step (fixed within it, A.3).
        due = int(math.floor((d.time - self._lidar_t0) * LIDAR_POINTS_PER_S + 1e-9))
        if due >= self._lidar_k:
            self._cast_lidar(self._lidar_k, due + 1)
        # The IMU: per-step readings into the window's mean.
        self._imu_sum[:3] += d.sensordata[self._accel_adr:self._accel_adr + 3]
        self._imu_sum[3:] += d.sensordata[self._gyro_adr:self._gyro_adr + 3]
        self._imu_n += 1
        if self._imu_n >= self._imu_steps:
            mean = self._imu_sum / self._imu_n
            f_g = tuple(float(v) / 9.81 for v in mean[:3])
            w_dps = tuple(math.degrees(float(v)) for v in mean[3:])
            self._raw = raw_from_body(f_g, w_dps)
            speed = (self.body.loop.measured[0] + self.body.loop.measured[1]) / 2.0
            self._attitude.update(self._raw, self._body_clock(), speed)
            self._imu_sum[:] = 0.0
            self._imu_n = 0
        # Path: the body's travel, the two odometers' mean, each feedback
        # frame (as HardwareRobot accumulates it, frame by frame).
        self._steps_since_loop += 1
        if self._steps_since_loop >= self._frame_steps and hasattr(self, "_odo_last"):
            self._steps_since_loop = 0
            now = self._travel_m()
            self._path_m += abs((now[0] + now[1]) / 2.0 - (self._odo_last[0] + self._odo_last[1]) / 2.0)
            self._odo_last = now

    def _cast_lidar(self, k0: int, k1: int) -> None:
        d, m = self.body.d, self.body.m
        n = k1 - k0
        idx = np.arange(k0, k1) % LIDAR_POINTS
        R = d.site_xmat[self._lidar_site].reshape(3, 3)
        vec = (self._lidar_dirs[idx] @ R.T).ravel()
        geomid = self._ray_id[:n]
        dist = self._ray_dist[:n]
        mujoco.mj_multiRay(m, d, d.site_xpos[self._lidar_site], vec, _MASK_LIDAR, 1, -1,
                           geomid, dist, None, n, RANGE_MAX_M)
        for j in range(n):
            k = k0 + j
            r = float(dist[j])
            mm = int(round(r * 1000.0)) if r >= 0.0 else 0
            self._rev.append((float(self._lidar_dev_deg[k % LIDAR_POINTS]), mm,
                              self._lidar_t0 + k / LIDAR_POINTS_PER_S))
            if k % LIDAR_POINTS == LIDAR_POINTS - 1:
                self._publish_scan()
        self._lidar_k = k1

    def _publish_scan(self) -> None:
        pts = self._rev
        self._rev = []
        scan = bin_scan(pts, self.lidar_yaw_deg, RANGE_MIN_M, RANGE_MAX_M, prev=self._prev_bins)
        self._prev_bins = bin_points(pts, self.lidar_yaw_deg, RANGE_MIN_M, RANGE_MAX_M)
        carried = scan.pop("carried", False)
        prev_oldest = getattr(self, "_rev_oldest", None)
        self._rev_oldest = pts[0][2]
        self.last_points = pts              # the revolution's raw points (truth about the sensor)
        if scan.get("ranges_m") is None:    # too much of the ring unseen: no scan (as the driver)
            self._scan, self._scan_oldest = None, None
            return
        self._scan = scan
        # Aged by the older revolution when a bin was carried from it, as
        # robot/lidar_ld19.py ages its scan (review).
        self._scan_oldest = prev_oldest if (carried and prev_oldest is not None) else pts[0][2]

    def _travel_m(self) -> tuple:
        """Each side's odometer: its encoder wheel's travel since start, in
        whole 0.1 mm toward zero (the fork's `odlt`/`odrt`)."""
        d = self.body.d
        enc0 = getattr(self, "_enc0", None)
        out = []
        for i, q in enumerate(self._enc_qadr):
            ang = float(d.qpos[q]) - (enc0[i] if enc0 else 0.0)
            out.append(math.trunc(ang * self.wheel_r / ODOMETER_M) * ODOMETER_M)
        return tuple(out)

    def _sync_pose(self) -> None:
        gx, gy, th = self.body.pose_grid()
        w = self.world
        w.x, w.y, w.theta = gx, gy, renderer.normalize_angle(th)

    # ---------- motion ----------

    def set_wheel_velocity(self, left_rad_s: float, right_rad_s: float) -> dict:
        with self._lock:
            super().set_wheel_velocity(left_rad_s, right_rad_s)
            self.body.set_wheel_velocity(self._cmd_left_rad_s, self._cmd_right_rad_s)
            return self.get_wheel_state()

    def stop(self) -> dict:
        """Zero the command, then say so. The body's setpoint is zeroed
        FIRST and without the lock (one attribute write, which the speed loop
        reads each 10 ms): `/stop` and the watchdog never wait behind a
        stepping wheel loop (reviews); so are the command and `stop_count`.
        `step()` zeroes the setpoint again whenever the command is zero, so a
        racing write cannot leave the wheels driving."""
        # Lock-free, in this order: the wheels, the command, and the count a
        # verb or the wheel loop checks after each write (3.22, 3.76 A2), so
        # a writer racing this stop sees it and zeroes its own write.
        self.body.setpoint = (0.0, 0.0)
        self._cmd_left_rad_s = 0.0
        self._cmd_right_rad_s = 0.0
        self.stop_count += 1
        # Nothing here touches MjData, so no lock at all (as MockRobot.stop).
        if self.battery is not None:
            self.battery.driving(False)
            self._update_charge()
        self.world._record("STOP")
        return {"action": "stop"}

    def drive_wheels(self, left_rad_s: float, right_rad_s: float, duration: float) -> dict:
        """`MockRobot`'s, ending through `set_wheel_velocity(0, 0)`: its own
        zeroes the command fields only, which left MuJoCo's setpoint standing
        (Thermos review)."""
        self.set_wheel_velocity(left_rad_s, right_rad_s)
        result = self.step(duration)
        self.set_wheel_velocity(0.0, 0.0)
        return result

    def step(self, dt: float) -> dict:
        """`dt` of physics under the standing command, in whole 1 ms steps.
        A remainder is carried to the next call; a positive `dt` under one
        step still runs one (borrowed from the next), so a verb's last
        sliver is never a step that did nothing."""
        with self._lock:
            if not (dt > 0):
                return self.get_wheel_state()
            # The body's setpoint follows a ZERO command, structurally: a
            # path that zeroed the command fields alone (or a write racing a
            # lock-free stop()) cannot leave it driving. Only ever toward zero.
            if self._cmd_left_rad_s == 0.0 and self._cmd_right_rad_s == 0.0:
                self.body.set_wheel_velocity(0.0, 0.0)
            x0, y0, th0 = self.world.x, self.world.y, self.world.theta
            self._carry_s += dt
            n = int(math.floor(self._carry_s / self.ts + 1e-9))
            if n < 1:
                n = 1
            self._carry_s -= n * self.ts
            self.body.advance_steps(n, self._each_step)
            self._sync_pose()
            self.world.advance_time(n * self.ts)
            if self.battery is not None:
                self._update_charge()
            moved = math.hypot(self.world.x - x0, self.world.y - y0) * 0.30
            return {"moved_m": moved, "moved_cells": moved / 0.30,
                    "turned_deg": math.degrees(renderer.normalize_angle(self.world.theta - th0)),
                    "blocked": False, **self.get_wheel_state()}

    def advance(self, dt: float) -> None:
        self.step(dt)

    def pass_time(self, dt: float) -> None:
        """The server's idle ticks: physics runs on with the command at
        zero, so a body coasting after a stop keeps coasting (MockRobot's
        stops dead)."""
        if dt > 0:
            self.step(dt)

    def verb_plan(self, action: str, speed: int = 50, duration: float = 0.5,
                  angle: int = 90) -> Optional[dict]:
        """`MockRobot`'s plan, asking `carry_out_verb` for the stall windows
        on simulated time (3.402.B): this body's wheels lag the command (the
        board PID's integral must build past `THRESHOLD_PWM` before a wheel
        turns), so a first step that moves nothing is a slow start, not a
        stall."""
        plan = super().verb_plan(action, speed=speed, duration=duration, angle=angle)
        return None if plan is None else {**plan, "sim_stall_windows": True}

    def verb_done(self, action: str, plan: dict, outcome: dict, **kwargs) -> dict:
        """A verb's report, after the body has come to rest: in process
        nobody passes time between two verbs (the server's idle ticks do it
        on the wall clock), so a coast left running would be counted by the
        next verb's encoders -- `carry_out_verb` measures |progress|, and a
        coast the other way reads as progress. The stop is physics under a
        zero command, as the board brakes; `rest_s` says how long it took."""
        rest = self._come_to_rest()
        out = super().verb_done(action, plan, outcome, **kwargs)
        out["rest_s"] = rest
        return out

    def _come_to_rest(self) -> float:
        """Run physics under the standing command (zero after a verb) until
        the body is still (REST_*), at most REST_MAX_S; the seconds run."""
        with self._lock:
            if self._cmd_left_rad_s or self._cmd_right_rad_s:
                return 0.0
            ran, still = 0.0, 0.0
            last = self._travel_m()
            while ran < REST_MAX_S - 1e-9:
                self.step(self.ts * 10)
                ran += self.ts * 10
                now = self._travel_m()
                w = self.body.d.qvel[self.body.root_vadr + 5]
                if (self.body.speed() * 1000.0 < REST_SPEED_MM_S and abs(math.degrees(w)) < REST_YAW_DPS
                        and now == last):
                    still += self.ts * 10
                    if still >= REST_HOLD_S - 1e-9:
                        break
                else:
                    still = 0.0
                last = now
            return round(ran, 3)

    def _ride(self, dt: float, speed_m_s: float) -> None:     # the grid's chassis: not this body's
        return None

    def _imu_tick(self, now: float) -> None:                   # the IMU is stepped in _each_step
        return None

    def load_house(self, world) -> None:
        raise NotImplementedError("mode: mujoco builds its house once; restart the server")

    # ---------- readings ----------

    def scan_expected(self) -> bool:
        """3.274: the D500 is cast every step -- a lidar body."""
        return True

    def get_wheel_state(self) -> dict:
        with self._lock:
            travel = self._travel_m()
            counts = self.body.encoder_counts()
            c0 = getattr(self, "_counts0", (0, 0))
            pos = [t / self.wheel_r for t in travel]
        return {"usable": True,
                "left": {"position_rad": pos[0], "velocity_rad_s": self._cmd_left_rad_s,
                         "counts": int(counts[0] - c0[0])},
                "right": {"position_rad": pos[1], "velocity_rad_s": self._cmd_right_rad_s,
                          "counts": int(counts[1] - c0[1])},
                "wheel_radius_m": self.wheel_r, "track_width_m": self.track_m,
                "counts_per_rev": COUNTS_PER_REV}

    def get_odometry(self) -> dict:
        """As `HardwareRobot.get_odometry()`: path from the odometers' mean,
        heading turned since start from the two sides at the nominal track,
        clockwise positive."""
        with self._lock:
            left, right = self._travel_m()
            turned_ccw = math.degrees((right - left) / self.track_m)
            return {"usable": True, "distance_m": round(self._path_m, 4),
                    "heading_deg": round((-turned_ccw) % 360.0, 4) % 360.0}

    def get_scan(self, max_range_m: Optional[float] = None) -> dict:
        """The last whole revolution (`max_range_m` ignored, as the car's
        lidar ignores it: the interface allows either)."""
        with self._lock:
            if self._scan is None:
                return unusable_scan()
            return dict(self._scan, ranges_m=list(self._scan["ranges_m"]))

    def sensor_age_s(self) -> Optional[float]:
        """How old the scan's oldest point is, on the sim clock: the safety
        layer takes the travel since off every clearance (`_aged`, 3.36)."""
        with self._lock:
            if self._scan_oldest is None:
                return None
            return max(0.0, self.body.d.time - self._scan_oldest)

    def get_attitude(self) -> dict:
        with self._lock:
            return self._attitude.reading(self.world.sim_time, IMU_STALE_S)

    def imu_raw(self) -> dict:
        return dict(self._raw) if getattr(self, "_raw", None) else {}

    def com_xy_m(self) -> tuple:
        """The Rover's centre of mass over the floor in the grid's frame,
        metres (MuJoCo's truth)."""
        with self._lock:
            c = self.body.d.subtree_com[self._chassis]
            return float(c[0]), float(-c[1])

    def _cast(self, origin_body, bearings_rad, mask, cutoff) -> np.ndarray:
        """Rays from a point in the body frame, level in the chassis' plane,
        at clockwise bearings; distances (-1: nothing within `cutoff`)."""
        d, m = self.body.d, self.body.m
        R = d.xmat[self._chassis].reshape(3, 3)
        pnt = d.xpos[self._chassis] + R @ np.asarray(origin_body, float)
        dirs = _body_dirs(bearings_rad) @ R.T
        n = len(dirs)
        geomid = np.zeros(n, np.int32)
        dist = np.zeros(n, np.float64)
        mujoco.mj_multiRay(m, d, pnt, dirs.ravel(), mask, 1, -1, geomid, dist, None, n, cutoff)
        return dist

    def _lens(self, pan_rad: float) -> tuple:
        return (self._pan_x + self._cam_x * math.cos(pan_rad),
                -self._cam_x * math.sin(pan_rad), self._lens_z)

    def get_depth_grid(self) -> dict:
        """The level row (8 zones over 60 degrees along the camera) and the
        floor band (3.74), cast in MuJoCo's geometry now."""
        cols = interface.DEPTH_COLS_DEFAULT
        fov = renderer.FPV_FOV
        pan = float(self.world.pan) * math.pi / 2          # clockwise, as view_angle()
        with self._lock:
            rel = [-fov / 2 + fov * (i + 0.5) / cols for i in range(cols)]
            dist = self._cast(self._lens(pan), [pan + r for r in rel], _MASK_OBSTACLE,
                              LEVEL_REACH_M)
            zones = []
            for r in dist:
                if r < 0:
                    zones.append({"status": interface.ZONE_NO_TARGET, "distance_cm": None})
                else:
                    clear = max(0.0, float(r) - self.lens_to_bumper_m) * 100.0
                    zones.append({"status": interface.ZONE_RANGE, "distance_cm": round(clear, 1)})
            band = (self._mj_floor_band() if os.environ.get("SIM_FLOOR_BAND", "1") != "0" else None)
        self.world._record(f"DEPTH view_deg={math.degrees(self.world.view_angle() + math.pi / 2) % 360:.1f} "
                           f"cols={cols}")
        return {"rows": 1, "cols": cols, "pan_deg": round(math.degrees(pan), 4),
                "fov_deg": math.degrees(fov), "zones": zones,
                **({"floor": band} if band is not None else {})}

    def _mj_floor_band(self) -> dict:
        fov = math.radians(FLOOR_BAND_FOV_DEG)
        cols = FLOOR_BAND_COLS
        rel = [-fov / 2 + fov * (i + 0.5) / cols for i in range(cols)]
        origin = (FLOOR_BAND_ORIGIN_X_CM / 100.0, 0.0, self._band_z)
        dist = self._cast(origin, rel, _MASK_OBSTACLE, FLOOR_BAND_MAX_CM / 100.0 + 0.01)
        zones = []
        for r, b in zip(dist, rel):
            cm = float(r) * 100.0
            if r < 0 or cm > FLOOR_BAND_MAX_CM:
                zones.append({"status": interface.ZONE_NO_TARGET, "distance_cm": None})
            elif cm < FLOOR_BAND_MIN_CM:
                zones.append({"status": interface.ZONE_UNUSABLE, "distance_cm": None})
            else:
                zones.append({"status": interface.ZONE_RANGE, "distance_cm": round(cm, 1),
                              "bearing_deg": round(math.degrees(b), 3) + 0.0})
        phantom = phantom_setting(os.environ.get("SIM_DEPTH_PHANTOM", ""))
        if phantom is not None:
            self._add_phantoms(zones, cols, *phantom)
        return {"cols": cols, "fov_deg": FLOOR_BAND_FOV_DEG, "pan_deg": 0.0,
                "origin_x_cm": FLOOR_BAND_ORIGIN_X_CM, "min_range_cm": FLOOR_BAND_MIN_CM,
                "max_range_cm": FLOOR_BAND_MAX_CM, "zones": zones}

    def get_distance(self) -> float:
        """The level row's centre, as `MockRobot` reads it: centimetres from
        the bumper line along the camera, capped at its 300."""
        pan = float(self.world.pan) * math.pi / 2
        with self._lock:
            r = float(self._cast(self._lens(pan), [pan], _MASK_OBSTACLE, LEVEL_REACH_M)[0])
        if r < 0:
            return DISTANCE_CAP_CM
        return round(min(DISTANCE_CAP_CM, max(0.0, r - self.lens_to_bumper_m) * 100.0), 1)
