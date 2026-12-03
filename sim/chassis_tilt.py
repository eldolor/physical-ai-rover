# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
sim/chassis_tilt.py -- 3.247: how the Rover's chassis sits on the floor.

Until 3.247 the simulated body was a point on a flat plane: it could roll
its centre over a stairwell (`CELL_DROP`) and stay level. This gives it a
**rigid chassis on six sprung wheels**, so the nose dips when the front
wheels lose the floor and lifts when they climb a doormat, and so the IMU
the Rover carries (on its motor board) has something true to read.

* **Geometry** is the body description's (3.312, `BodyParams.from_body`;
  the Rover's by default): a wheel of `drive.diff.wheel_radius_m` either
  side (half the `track_m`) of each axle in `drive.diff.axle_x_m` -- the
  Rover's six of 0.04 m at x = +0.0855, 0, -0.0855 m and y = +/-0.086 m --
  and the belly plate at `belly_z` over the footprint (0.253 x 0.231 m).
* **What is integrated:** heave, pitch and roll of the centre of mass, at
  `SUBSTEP_S`. The horizontal motion is the sim body's own kinematics
  (`sim/mock_robot.py`), unchanged: this rides on it.
* **The contacts.** Each wheel is a disc against the floor under it,
  sampled across the disc, so a wheel rolls over a corner and drops off an
  edge only when its hub passes it. A wheel pushes up through a spring with
  `travel_m` of droop and as much bump travel, then a stiff stop; it never
  pulls. The belly is three lines (both sides and the centre) of points
  every 1 cm, stiff, frictionless: what the chassis rests on when it
  high-centres on an edge.
* **The floor's height** (`terrain_height()`): 0 on floor, `-DROP_DEPTH_M`
  over a `v` cell (a stair), plus any bump strips laid on the world
  (`world.bumps`, `add_bump()`): a door threshold, a doormat's lips and top,
  a cable.
* **The IMU** (`imu_sample()`): the specific force (gravity and the body's
  own acceleration) and the rotation rate, in the body's axes, with noise --
  what the board's ICM-20948 reads. `robot/attitude.py`'s `raw_from_body()`
  turns it into the frame's integer counts.

**Placeholders** (each `[PLACEHOLDER]` below is a Rover measurement, 3.247
step B): the mass, the centre of mass, the suspension's travel, the belly
clearance and the IMU's noise. The centre of mass's x decides most of the
result: ahead of the middle axle, the nose dips as soon as the front wheels
lose the floor; behind it, the chassis stays level on the middle and rear
wheels until the middle axle reaches the edge.

Pure Python, deterministic for a seed. Flat floor takes a fast path (no
sampling), so a house with no drop and no bump costs almost nothing.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Optional

G = 9.80665
CELL_DROP = "v"
# A stair's rise and more: deep enough that a wheel over it finds nothing.
DROP_DEPTH_M = 0.20
SUBSTEP_S = 0.002
# The board's PID ramps the wheels; the ideal sim body changes speed in one
# step. The chassis' own speed ramps toward the body's at this (3.261), and
# `MockRobot` reports that speed as the wheels' to the attitude estimator,
# so the IMU and the wheels describe one motion
# [PLACEHOLDER: the board's ramp, with 6.9 (d)'s braking]. Per chassis as
# `accel_max_m_s2`: a harness whose car brakes harder sets its own.
DRIVE_ACCEL_MAX_M_S2 = 1.0
# ... and follows that ramp through a first-order lag, so the felt
# acceleration rises and falls with this time constant rather than
# switching at once (3.261 amendment 2: an instant switch rocked the sprung
# chassis harder than a PID would) [PLACEHOLDER: the board's PID response].
# Per chassis as `lag_s`: a harness whose car already shapes the body's
# speed (tests/tilt_sweep.py) sets 0, so it is not smoothed twice.
DRIVE_LAG_S = 0.10
# How far round the body the floor is looked at to decide it is flat.
FLAT_REACH_M = 0.25
K_STOP_N_M = 20000.0
# Pitched or rolled past this the chassis has gone over: the model (small
# contact geometry, no wall faces) stops there rather than spin.
FALLEN_RAD = math.radians(60.0)
K_BELLY_POINT_N_M = 5000.0


@dataclass
class BodyParams:
    """A body as the chassis model sees it. The geometry (`wheel_r_m`,
    `axle_x_m`, `wheel_y_m`, `half_len_m`, `half_wid_m`) is the body
    description's (3.312): left None it is the Rover's nominal body
    (bodies/rover/body.yaml); `from_body()` takes another's. The rest are the
    chassis model's own (mass, springs, noise), not in the description."""
    mass_kg: float = 4.0                    # [PLACEHOLDER] Rover + Jetson + pack
    com_x_m: float = 0.0                    # [PLACEHOLDER] ahead of the middle axle
    com_z_m: float = 0.10                   # [PLACEHOLDER] above the floor
    travel_m: float = 0.010                 # [PLACEHOLDER] suspension droop = bump travel
    belly_z_m: float = 0.040                # [PLACEHOLDER] the xacro's deck_height
    wheel_r_m: Optional[float] = None       # drive.diff.wheel_radius_m
    axle_x_m: Optional[tuple] = None        # drive.diff.axle_x_m, front to rear
    wheel_y_m: Optional[float] = None       # drive.diff.track_m / 2
    half_len_m: Optional[float] = None      # footprint.length_m / 2
    half_wid_m: Optional[float] = None      # footprint.width_m / 2
    damping_ratio: float = 0.3              # [PLACEHOLDER]
    accel_noise_g: float = 0.03             # [PLACEHOLDER] driving; sd per sample
    gyro_noise_dps: float = 1.5             # [PLACEHOLDER] driving
    rest_accel_noise_g: float = 0.004       # [PLACEHOLDER] standing
    rest_gyro_noise_dps: float = 0.1        # [PLACEHOLDER] standing

    def __post_init__(self):
        if None in (self.wheel_r_m, self.axle_x_m, self.wheel_y_m, self.half_len_m,
                    self.half_wid_m):
            from robot.body import nominal
            geo = _geometry(nominal())
            for k, v in geo.items():
                if getattr(self, k) is None:
                    setattr(self, k, v)

    @classmethod
    def from_body(cls, body, **kw) -> "BodyParams":
        """This body's geometry (a `robot.body.BodyDescription`, diff drive),
        the model's own numbers as given in `kw` or their defaults."""
        return cls(**{**_geometry(body), **kw})

    def inertia(self) -> tuple:
        """Pitch and roll moments of a box over the outline, 0.12 m tall."""
        h2 = 0.12 ** 2
        L2, W2 = (2 * self.half_len_m) ** 2, (2 * self.half_wid_m) ** 2
        return self.mass_kg * (L2 + h2) / 12.0, self.mass_kg * (W2 + h2) / 12.0


def _geometry(body) -> dict:
    """The chassis model's geometry fields from a body description."""
    diff = body.drive.diff
    if diff is None:
        raise ValueError(f"the chassis model needs a diff drive; {body.name!r} has "
                         f"{body.drive.kind!r}")
    return {"wheel_r_m": diff.wheel_radius_m, "axle_x_m": tuple(diff.axle_x_m),
            "wheel_y_m": diff.track_m / 2, "half_len_m": body.footprint.length_m / 2,
            "half_wid_m": body.footprint.width_m / 2}


@dataclass
class Bump:
    """A strip on the floor: centred on the segment p0-p1 (metres, world),
    `width_m` across it, `height_m` high, flat topped. 3.315: `bevel_m` > 0
    is a soft edge (a carpet's tapered pile, a bevelled lip): the height
    rises linearly over that much of the width at each side, inside it."""
    p0: tuple
    p1: tuple
    width_m: float
    height_m: float
    kind: str = "bump"
    bevel_m: float = 0.0
    _ux: float = field(default=0.0, repr=False)
    _uy: float = field(default=0.0, repr=False)
    _len: float = field(default=0.0, repr=False)

    def __post_init__(self):
        dx, dy = self.p1[0] - self.p0[0], self.p1[1] - self.p0[1]
        self._len = math.hypot(dx, dy)
        self._ux, self._uy = (dx / self._len, dy / self._len) if self._len else (1.0, 0.0)
        if not 0.0 <= self.bevel_m <= self.width_m / 2.0:
            # A taper wider than half the strip never reaches its height.
            raise ValueError(f"bevel_m {self.bevel_m} must be 0..width_m/2 ({self.width_m / 2})")

    def height(self, x: float, y: float) -> float:
        rx, ry = x - self.p0[0], y - self.p0[1]
        along = rx * self._ux + ry * self._uy
        if along < 0.0 or along > self._len:
            return 0.0
        across = abs(-rx * self._uy + ry * self._ux)
        half = self.width_m / 2.0
        if across > half:
            return 0.0
        if self.bevel_m > 0.0 and across > half - self.bevel_m:
            return self.height_m * (half - across) / self.bevel_m
        return self.height_m

    def near(self, x: float, y: float, reach: float) -> bool:
        rx, ry = x - self.p0[0], y - self.p0[1]
        along = rx * self._ux + ry * self._uy
        if along < -reach or along > self._len + reach:
            return False
        return abs(-rx * self._uy + ry * self._ux) <= self.width_m / 2.0 + reach


# The bumps 3.247 measures false stops on (T4).
THRESHOLD = {"width_m": 0.05, "height_m": 0.020, "kind": "threshold"}
CABLE = {"width_m": 0.010, "height_m": 0.010, "kind": "cable"}
MAT_LIP = {"width_m": 0.02, "height_m": 0.015, "kind": "mat"}


def add_bump(world, p0, p1, width_m, height_m, kind="bump", bevel_m=0.0) -> None:
    """Lay a strip on `world` (metres in the world's frame); `bevel_m` > 0
    softens its edges (3.315)."""
    if not hasattr(world, "bumps") or world.bumps is None:
        world.bumps = []
    world.bumps.append(Bump(tuple(p0), tuple(p1), width_m, height_m, kind, bevel_m))


def add_doormat(world, p0, p1, depth_m=0.60, height_m=0.015) -> None:
    """A doormat whose CENTRE LINE is the segment p0-p1, `depth_m` across
    it, `height_m` thick: its two lips are a step up and a step down."""
    add_bump(world, p0, p1, depth_m, height_m, "doormat")


class Terrain:
    """The floor's height over a grid world, metres (x east, y south)."""

    def __init__(self, world, cell_m: float = 0.30):
        self.world = world
        self.cell_m = cell_m

    def bumps(self):
        return getattr(self.world, "bumps", None) or ()

    def height(self, x: float, y: float) -> float:
        layout = self.world.layout
        cx, cy = math.floor(x / self.cell_m), math.floor(y / self.cell_m)
        h = 0.0
        if 0 <= cy < len(layout) and 0 <= cx < len(layout[cy]) and layout[cy][cx] == CELL_DROP:
            # 3.315: a world may set its drops' depth (a 15 cm stair), read
            # here so it holds whenever it is set; None: DROP_DEPTH_M.
            depth = getattr(self.world, "drop_depth_m", None)
            h = -(DROP_DEPTH_M if depth is None else float(depth))
        for b in self.bumps():
            bh = b.height(x, y)
            if bh:
                h = max(h, bh) if h >= 0 else h
        return h

    def flat_near(self, x: float, y: float, reach: float = FLAT_REACH_M) -> bool:
        """Nothing but floor within `reach` of (x, y)."""
        layout = self.world.layout
        c = self.cell_m
        for cy in range(math.floor((y - reach) / c), math.floor((y + reach) / c) + 1):
            for cx in range(math.floor((x - reach) / c), math.floor((x + reach) / c) + 1):
                if 0 <= cy < len(layout) and 0 <= cx < len(layout[cy]) \
                        and layout[cy][cx] == CELL_DROP:
                    return False
        return not any(b.near(x, y, reach) for b in self.bumps())


def terrain_height(world, x: float, y: float) -> float:
    return Terrain(world).height(x, y)


class ChassisTilt:
    """The chassis' heave, pitch and roll over a world's floor."""

    WHEEL_SAMPLES = 17
    BELLY_STEP_M = 0.01

    def __init__(self, params: Optional[BodyParams] = None, seed: int = 0,
                 noise: bool = False):
        self.p = params or BodyParams()
        p = self.p
        self.ip, self.ir = p.inertia()
        self.wheels = [(ax, s * p.wheel_y_m) for ax in p.axle_x_m for s in (1.0, -1.0)]
        # Per wheel: the stiffness that carries its share of the weight (a
        # sixth on the Rover) at exactly its droop, so the chassis rests at
        # the nominal geometry.
        n_wheels = float(len(self.wheels))
        self.k = p.mass_kg * G / n_wheels / p.travel_m
        self.c = 2.0 * p.damping_ratio * math.sqrt(self.k * p.mass_kg / n_wheels)
        # The bump stop (rubber) and the belly (per 1 cm point: a line
        # across all three rows is ~15 kN/m) -- both kept below what the
        # 2 ms substep integrates stably (the chassis' tests are in
        # tests/test_tilt_guard.py; none pins that bound by itself).
        self.k_stop = K_STOP_N_M
        self.k_belly = K_BELLY_POINT_N_M
        self.c_belly = 2.0 * 0.5 * math.sqrt(self.k_belly * p.mass_kg / 6.0)
        n = int(round(2 * p.half_len_m / self.BELLY_STEP_M))
        xs = [-p.half_len_m + i * 2 * p.half_len_m / n for i in range(n + 1)]
        self.belly = [(x, y) for y in (p.half_wid_m, 0.0, -p.half_wid_m) for x in xs]
        self.noise = noise
        self.accel_max_m_s2 = DRIVE_ACCEL_MAX_M_S2
        self.lag_s = DRIVE_LAG_S
        self.rng = random.Random(seed)
        self.reset()

    def reset(self) -> None:
        # At rest on level floor: the springs' static answer (small angles),
        # so a centre of mass off the middle axle starts settled, not
        # rocking. Six equal springs at x = +a, 0, -a: the pitch is
        # -1.5 * com_x * travel / a^2, and the heave com_x times it.
        self.zc, pitch0 = self._rest()   # centre of mass height (m), pitch
        self.vz = 0.0
        self.pitch = pitch0               # rad, nose up
        self.wp = 0.0
        self.roll = 0.0                   # rad, left up
        self.wr = 0.0
        self.az = 0.0                     # last vertical acceleration of the CoM
        self.a_fwd = 0.0                  # the drive's acceleration, m/s^2
        self._v = 0.0                     # its own forward speed: a body starts at rest
        self._vr = 0.0                    # the ramp it follows (3.261)
        self.belly_load = 0.0
        self.wheels_down = len(self.wheels)
        self.fallen = False

    # -- geometry --------------------------------------------------------

    def _z(self, bx: float, by: float, bz: float) -> float:
        """World height of a body point (bx ahead of, by left of the
        rotation centre; bz above the floor at rest)."""
        p = self.p
        return (self.zc + (bx - p.com_x_m) * math.sin(self.pitch)
                + by * math.sin(self.roll)
                + (bz - p.com_z_m) * math.cos(self.pitch) * math.cos(self.roll))

    def _vz_at(self, bx: float, by: float) -> float:
        """Vertical speed of a body point (rates' small cross terms out)."""
        return (self.vz + (bx - self.p.com_x_m) * math.cos(self.pitch) * self.wp
                + by * math.cos(self.roll) * self.wr)

    def com_xy(self, x: float, y: float, theta: float) -> tuple:
        """The centre of mass over the floor (metres), the base at (x, y)
        heading `theta` (the grid's: clockwise, y south). Pitched nose down
        it moves AHEAD by its height times the sine."""
        p = self.p
        along = p.com_x_m * math.cos(self.pitch) - p.com_z_m * math.sin(self.pitch)
        return x + along * math.cos(theta), y + along * math.sin(theta)

    # -- the integration -------------------------------------------------

    def step(self, dt: float, terrain: Terrain, x: float, y: float, theta: float,
             speed_m_s: float) -> None:
        """Advance `dt` seconds with the base at (x, y) metres heading
        `theta`, driving at `speed_m_s` (forward +)."""
        if dt <= 0:
            return
        # 3.261: a ramp moves toward the body's speed at no more than
        # `accel_max_m_s2`, as the board's wheels do (a change within it lands
        # this step exactly), and the chassis' own speed follows the ramp
        # through a DRIVE_LAG_S first-order lag (amendment 2). A step is felt
        # whole, with finite jerk, never one clamped tick with the rest
        # dropped.
        vr0 = self._vr
        dv = speed_m_s - vr0
        reach = self.accel_max_m_s2 * dt
        vr1 = speed_m_s if abs(dv) <= reach else vr0 + math.copysign(reach, dv)
        self._vr = vr1
        if self.fallen:
            self._v = self._vr = speed_m_s
            self.a_fwd = 0.0
            return                  # past FALLEN_RAD: off the edge, nothing left to model
        flat = terrain.flat_near(x, y)
        if self._v == vr1 == vr0:
            self.a_fwd = 0.0
            if flat and self._settled():
                return              # level floor, at rest on its springs: nothing moves
        n = max(1, int(math.ceil(dt / SUBSTEP_S - 1e-9)))
        h = dt / n
        for i in range(n):
            if self._v != vr1 or vr0 != vr1:
                vr = vr0 + (vr1 - vr0) * (i + 1) / n
                if self.lag_s > 0:
                    self.a_fwd = (vr - self._v) / self.lag_s
                    self._v += self.a_fwd * h
                else:
                    self.a_fwd = (vr - self._v) / h
                    self._v = vr
            self._substep(h, terrain, x, y, theta, flat)
        if abs(self._v - vr1) < 1e-6:
            self._v = vr1           # settled on the ramp: the next step may rest

    @property
    def speed_m_s(self) -> float:
        """The chassis' own forward speed (the ramp, lagged), m/s: what the
        board's wheels would report (3.261). A body starts at rest."""
        return self._v

    def _rest(self) -> tuple:
        p = self.p
        # Equal springs at droop: the static pitch that moves the load centre
        # onto the CoM is -n com_x travel / sum(x_i^2) over the wheels. As
        # coef / a^2 (a: the farthest axle), so the Rover's 6 / 4 = 1.5 is
        # exactly the closed form this held before 3.312 (review).
        a = max(abs(x) for x in p.axle_x_m)
        coef = len(self.wheels) / sum((x / a) ** 2 for x, _ in self.wheels)
        pitch0 = -coef * p.com_x_m * p.travel_m / (a * a)
        return p.com_z_m + p.com_x_m * pitch0, pitch0

    def _support(self, terrain: Terrain, hx: float, hy: float, c: float, s: float,
                 r: float) -> float:
        """The lowest a wheel's hub may sit: the floor under the disc, its
        hub at (hx, hy), rolling along (c, s). Sampled across the disc, and
        exact at each step corner between two samples (found by bisection),
        so the support moves continuously as a corner passes: a sampled
        support jumps, and a stiff spring turned the jump into a launch."""
        n = self.WHEEL_SAMPLES
        us = [-r + 2.0 * r * k / (n - 1) for k in range(n)]
        hs = [terrain.height(hx + u * c, hy + u * s) for u in us]
        ground = max(h + math.sqrt(max(0.0, r * r - u * u)) for h, u in zip(hs, us))
        for k in range(n - 1):
            if hs[k] == hs[k + 1]:
                continue
            lo, hi, h_lo = us[k], us[k + 1], hs[k]
            for _ in range(12):                      # to r/8/4096: well under a micron
                mid = 0.5 * (lo + hi)
                if terrain.height(hx + mid * c, hy + mid * s) == h_lo:
                    lo = mid
                else:
                    hi = mid
            # The floor either side of the change, at the point found: at a
            # step, its high side is the corner (exactly the old `top` at
            # `lo` or `hi`); on a slope (3.315's soft edges) the two agree and
            # nothing is added past the samples.
            for u in (lo, hi):
                h = terrain.height(hx + u * c, hy + u * s)
                ground = max(ground, h + math.sqrt(max(0.0, r * r - u * u)))
        return ground

    def _settled(self) -> bool:
        """At rest on level floor (within a micron and a micro-radian of the
        springs' static answer): snapped exactly there, so level floor costs
        nothing and reads the same every time."""
        z0, p0 = self._rest()
        if (abs(self.zc - z0) < 1e-6 and abs(self.vz) < 1e-5
                and abs(self.pitch - p0) < 1e-6 and abs(self.wp) < 1e-5
                and abs(self.roll) < 1e-6 and abs(self.wr) < 1e-5):
            self.zc, self.vz, self.pitch, self.wp, self.roll, self.wr = z0, 0, p0, 0, 0, 0
            self.az = 0.0
            return True
        return False

    def _substep(self, h: float, terrain: Terrain, x: float, y: float, theta: float,
                 flat: bool) -> None:
        p = self.p
        c, s = math.cos(theta), math.sin(theta)
        lx, ly = s, -c                    # left of the heading (y south)
        cp = math.cos(self.pitch)
        fz = 0.0
        tp = 0.0
        tr = 0.0
        down = 0
        r = p.wheel_r_m
        for i, (bx, by) in enumerate(self.wheels):
            hub_z = self._z(bx, by, r)
            if flat:
                ground = r
            else:
                along = bx * cp - r * math.sin(self.pitch)
                hx, hy = x + along * c + by * lx, y + along * s + by * ly
                ground = self._support(terrain, hx, hy, c, s, r)
            comp = ground - hub_z           # + when the floor pushes the hub up
            ext = p.travel_m + comp
            if ext <= 0.0:
                continue
            # Damped on the hub's own vertical speed, never on the
            # compression's change: a step in the floor is not a speed.
            f = self.k * ext - self.c * self._vz_at(bx, by)
            if comp > p.travel_m:
                f += self.k_stop * (comp - p.travel_m)
            f = max(0.0, f)
            down += 1
            fz += f
            tp += f * (bx - p.com_x_m)
            tr += f * by
        belly = 0.0
        if not flat or self.zc < p.com_z_m - 0.5 * p.travel_m:
            for j, (bx, by) in enumerate(self.belly):
                z = self._z(bx, by, p.belly_z_m)
                if flat:
                    floor = 0.0
                else:
                    along = bx * cp - p.belly_z_m * math.sin(self.pitch)
                    floor = terrain.height(x + along * c + by * lx, y + along * s + by * ly)
                pen = floor - z
                if pen <= 0.0:
                    continue
                f = max(0.0, self.k_belly * pen - self.c_belly * self._vz_at(bx, by))
                belly += f
                fz += f
                tp += f * (bx - p.com_x_m)
                tr += f * by
        # The drive's acceleration acts at the floor, below the centre of
        # mass: braking pitches the nose down.
        tp += p.mass_kg * self.a_fwd * p.com_z_m
        self.az = fz / p.mass_kg - G
        self.vz += self.az * h
        self.zc += self.vz * h
        self.wp += tp / self.ip * h
        self.pitch += self.wp * h
        self.wr += tr / self.ir * h
        self.roll += self.wr * h
        self.belly_load = belly
        self.wheels_down = down
        if abs(self.pitch) > FALLEN_RAD or abs(self.roll) > FALLEN_RAD:
            self.fallen = True

    # -- what the IMU reads ----------------------------------------------

    def imu_sample(self) -> tuple:
        """(specific force in g, rotation rate in deg/s), each (forward,
        left, up) in the body's axes, with noise when on."""
        sp, cp = math.sin(self.pitch), math.cos(self.pitch)
        sr, cr = math.sin(self.roll), math.cos(self.roll)
        # Gravity's reaction (world up) and the CoM's acceleration, in body
        # axes (small cross terms of the rates are left out).
        up_acc = G + self.az
        f_fwd = (up_acc * sp + self.a_fwd * cp) / G
        f_left = up_acc * sr * cp / G
        f_up = (up_acc * cp * cr - self.a_fwd * sp) / G
        w_fwd = math.degrees(self.wr)          # left up is + about forward
        w_left = -math.degrees(self.wp)        # nose up is - about left
        w_up = 0.0
        if self.noise:
            moving = abs(self._v or 0.0) > 1e-3
            an = self.p.accel_noise_g if moving else self.p.rest_accel_noise_g
            gn = self.p.gyro_noise_dps if moving else self.p.rest_gyro_noise_dps
            g = self.rng.gauss
            f_fwd, f_left, f_up = f_fwd + g(0, an), f_left + g(0, an), f_up + g(0, an)
            w_fwd, w_left, w_up = w_fwd + g(0, gn), w_left + g(0, gn), w_up + g(0, gn)
        return (f_fwd, f_left, f_up), (w_fwd, w_left, w_up)

    def truth(self) -> dict:
        return {"pitch_deg": math.degrees(self.pitch), "roll_deg": math.degrees(self.roll),
                "belly_load_n": self.belly_load, "wheels_down": self.wheels_down}


__all__ = ["BodyParams", "Bump", "ChassisTilt", "Terrain", "add_bump", "add_doormat",
           "THRESHOLD", "CABLE", "MAT_LIP", "DROP_DEPTH_M"]

