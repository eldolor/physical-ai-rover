# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/attitude.py -- 3.247: the chassis' pitch and roll from the board's IMU.

The Rover's motor board (the ROS Driver firmware, `ugv_base_ros`) puts its
IMU's RAW readings in every `T:1001` frame: `ax ay az` (accelerometer),
`gx gy gz` (gyro), `mx my mz` (magnetometer). It sends no angles (the
General Driver's `r`/`p`/`y` keys are not in this firmware), so the angles
are made here, on the host.

**A complementary filter.** The gyro is good over a fraction of a second
and drifts over minutes. Gravity, seen by the accelerometer, is good over
minutes and is upset by every bump and every change of speed. So each new
sample moves the angle by the gyro's rate, and pulls it a little toward the
accelerometer's angle (`FILTER_TAU_S`). The accelerometer's forward reading
has the wheels' own acceleration taken off first (`a_forward_m_s2`, from the
measured wheel speeds), so braking does not read as the nose lifting.

**Conventions** (the project's, said once): pitch is positive NOSE UP, roll
positive LEFT SIDE UP, in degrees; rates in degrees per second. The body
axes are forward, left, up. How the board's axes map onto them is
`IMU_AXES`, measured on the Rover's board by hand tilts (3.247.B,
2026-11-30 and 2026-12-08). The simulator's fake board writes its readings through the
same map, so the sim and this module can never disagree about it.

Pure Python, no I/O: `robot/hardware_robot.py` feeds it from the frames and
`sim/mock_robot.py` from the simulated chassis.
"""

from __future__ import annotations

import math
from collections import deque
from typing import Optional

from robot.interface import unusable_attitude  # noqa: F401 -- re-exported

# Scales, from Waveshare's own ROS node (3.26: accel /8192 per g, gyro /16.4
# per deg/s; `[V]` from their code, to confirm against the ICM-20948's
# configuration on the car).
ACCEL_LSB_PER_G = 8192.0
GYRO_LSB_PER_DPS = 16.4
G_M_S2 = 9.80665

# Which board axis is each body axis, and its sign: (key suffix, sign).
# Measured on the Rover's board by hand tilts (3.247.B): 2026-11-30 (signs, raw
# serial) and 2026-12-08 against a phone level (nose down 6.6 vs 6 deg, left up
# 6.2 vs 5 deg; the left pose 0.2 deg past the 1 deg bar, the user's call to
# mark it measured). /health's `tilt.imu_axes_measured` reports this flag.
IMU_AXES = {"forward": ("x", 1.0), "left": ("y", 1.0), "up": ("z", 1.0)}
IMU_AXES_MEASURED = True

# How fast the angle follows the accelerometer: a time constant. Shorter
# lets bumps and braking in; longer lets the gyro's bias drift further.
FILTER_TAU_S = 0.5
# A sample whose acceleration is outside this (in g) is no gravity reading:
# a board on the bench with no IMU (zeros), a hard knock. The gyro alone
# moves the angle for that sample.
PLAUSIBLE_G = (0.6, 1.4)
# A gap longer than this between samples restarts the filter from the
# accelerometer: the gyro's integral over an unknown gap is no estimate.
MAX_GAP_S = 0.5
# The wheels' acceleration is the change in the measured speed over this
# window: the board's speeds are whole encoder edges per 10 ms loop (3.8 cm/s
# steps), so a derivative over one 50 ms frame would be mostly that step.
ACCEL_WINDOW_S = 0.25
ACCEL_CLAMP_M_S2 = 1.5
# 3.461: an IMU that dies while the board's frames go on. The stock firmware
# sends the last sample again when a read fails, and nothing in the frame says
# how old it is. So: dead when for this long, and for at least this many
# frames, no frame brought a new accelerometer triple, or a new gyro triple, or
# a plausible gravity.
DEAD_S = 0.40                  # [PLACEHOLDER] until the Rover's recording (3.461, bar 11)
DEAD_FRAMES = 5
# Alive again after this long in which none of the three was missing for
# ALIVE_GAP_S: three times FILTER_TAU_S, so the angle held while it was dead
# has faded to 5%. The gap is over the 0.2 s that one repeated or late sample
# makes: two gyro samples in a row are equal by chance now and then.
ALIVE_S = 1.5
ALIVE_GAP_S = 0.25             # [PLACEHOLDER] as DEAD_S
DEAD_RULES = ("accel_repeats", "gyro_repeats", "no_gravity")


def _axis(raw: dict, prefix: str, body_axis: str) -> float:
    key, sign = IMU_AXES[body_axis]
    return sign * float(raw[prefix + key])


def body_reading(raw: dict) -> tuple:
    """A raw frame's (forward, left, up) specific force in g and (forward,
    left, up) rotation rate in deg/s. Raises on a missing or non-numeric
    key (the caller drops that frame's IMU, not the frame)."""
    f = tuple(_axis(raw, "a", a) / ACCEL_LSB_PER_G for a in ("forward", "left", "up"))
    w = tuple(_axis(raw, "g", a) / GYRO_LSB_PER_DPS for a in ("forward", "left", "up"))
    if not all(math.isfinite(v) for v in f + w):
        raise ValueError("a non-finite IMU reading")
    return f, w


def raw_from_body(f_g: tuple, w_dps: tuple) -> dict:
    """The inverse of `body_reading()`: body-frame specific force (g) and
    rates (deg/s) as the board's integer counts. The fake board writes its
    frames with this."""
    out = {}
    for prefix, vals, scale in (("a", f_g, ACCEL_LSB_PER_G), ("g", w_dps, GYRO_LSB_PER_DPS)):
        for axis, v in zip(("forward", "left", "up"), vals):
            key, sign = IMU_AXES[axis]
            out[prefix + key] = int(round(sign * v * scale))
    return out


class ImuAlive:
    """3.461: does the IMU still measure? It looks at the same raw samples as
    the estimator and never changes them. `why` is None, or the rule of
    `DEAD_RULES` that says dead. An IMU that never gave a plausible gravity is
    no IMU, not a dead one. One thread feeds it; the caller holds its own lock."""

    def __init__(self, dead_s: float = DEAD_S, dead_frames: int = DEAD_FRAMES,
                 alive_s: float = ALIVE_S, alive_gap_s: float = ALIVE_GAP_S):
        self.dead_s, self.dead_frames, self.alive_s = dead_s, dead_frames, alive_s
        self.alive_gap_s = alive_gap_s
        self.why: Optional[str] = None
        self.deaths = 0
        self._good: Optional[dict] = None      # rule -> [t of the last frame that met it, frames since]
        self._accel: Optional[tuple] = None
        self._gyro: Optional[tuple] = None
        self._ok_since: Optional[float] = None

    def feed(self, raw: dict, t: float) -> Optional[str]:
        """Look at one frame's IMU fields, taken at `t` (the estimator's
        clock). Raises on what `body_reading()` raises on."""
        accel = tuple(float(raw[k]) for k in ("ax", "ay", "az"))
        gyro = tuple(float(raw[k]) for k in ("gx", "gy", "gz"))
        norm = math.sqrt(sum(a * a for a in accel)) / ACCEL_LSB_PER_G
        gravity = PLAUSIBLE_G[0] <= norm <= PLAUSIBLE_G[1]
        if self._good is None:
            if not gravity:
                return None
            self._good = {rule: [t, 0] for rule in DEAD_RULES}
        met = {"accel_repeats": accel != self._accel, "gyro_repeats": gyro != self._gyro,
               "no_gravity": gravity}
        self._accel, self._gyro = accel, gyro
        # How long each was missing up to this frame, also if this frame brings
        # it: so a silence between two frames is missing time too.
        missing = any(t - at >= self.alive_gap_s for at, _ in self._good.values())
        bad = None
        for rule in DEAD_RULES:
            good = self._good[rule]
            if met[rule]:
                good[:] = [t, 0]
                continue
            good[1] += 1
            if bad is None and t - good[0] >= self.dead_s and good[1] >= self.dead_frames:
                bad = rule
        if bad:
            self.deaths += self.why is None
            self.why, self._ok_since = bad, None
        elif self.why is not None:
            if missing:
                self._ok_since = t if all(met.values()) else None
            elif self._ok_since is None:
                self._ok_since = t
            if self._ok_since is not None and t - self._ok_since >= self.alive_s:
                self.why = None
        return self.why


class AttitudeEstimator:
    """Pitch and roll from a stream of raw IMU samples. One thread feeds it
    (`update`), any reads it (`reading`): the caller holds its own lock."""

    def __init__(self, tau_s: float = FILTER_TAU_S):
        self.tau_s = tau_s
        self.pitch: Optional[float] = None     # degrees, nose up
        self.roll: Optional[float] = None      # degrees, left up
        self.pitch_rate = 0.0
        self.roll_rate = 0.0
        self.last_t: Optional[float] = None
        self.samples = 0
        self.rejected = 0                      # samples with no plausible gravity
        self._speeds: deque = deque()          # (t, forward speed m/s)

    def wheel_accel(self, t: float, speed_m_s: Optional[float]) -> float:
        """The body's forward acceleration from the measured speed, over
        `ACCEL_WINDOW_S`, clamped. 0 with no speed."""
        if speed_m_s is None or not math.isfinite(speed_m_s):
            return 0.0
        self._speeds.append((t, float(speed_m_s)))
        while len(self._speeds) > 2 and t - self._speeds[1][0] >= ACCEL_WINDOW_S:
            self._speeds.popleft()
        t0, v0 = self._speeds[0]
        if t - t0 <= 1e-6:
            return 0.0
        a = (speed_m_s - v0) / (t - t0)
        return max(-ACCEL_CLAMP_M_S2, min(ACCEL_CLAMP_M_S2, a))

    def update(self, raw: dict, t: float, speed_m_s: Optional[float] = None) -> bool:
        """Fold one raw sample taken at `t` (seconds, any monotonic clock).
        Returns whether the angle is now known."""
        f, w = body_reading(raw)
        a_fwd = self.wheel_accel(t, speed_m_s) / G_M_S2
        fx, fy, fz = f[0] - a_fwd, f[1], f[2]
        norm = math.sqrt(f[0] * f[0] + f[1] * f[1] + f[2] * f[2])
        plausible = PLAUSIBLE_G[0] <= norm <= PLAUSIBLE_G[1]
        # Body rates: nose up is a rotation about LEFT that is negative by
        # the right-hand rule; left up is positive about FORWARD.
        self.pitch_rate, self.roll_rate = -w[1], w[0]
        if not plausible:
            self.rejected += 1
        acc_pitch = math.degrees(math.atan2(fx, math.hypot(fy, fz))) if plausible else None
        acc_roll = math.degrees(math.atan2(fy, fz)) if plausible else None
        gap = None if self.last_t is None else t - self.last_t
        if self.pitch is None or gap is None or gap <= 0 or gap > MAX_GAP_S:
            if acc_pitch is None:
                self.pitch = self.roll = None      # nothing to start from
                self.last_t = t
                return False
            self.pitch, self.roll = acc_pitch, acc_roll
        else:
            pitch = self.pitch + self.pitch_rate * gap
            roll = self.roll + self.roll_rate * gap
            if acc_pitch is not None:
                k = self.tau_s / (self.tau_s + gap)
                pitch = k * pitch + (1.0 - k) * acc_pitch
                roll = k * roll + (1.0 - k) * acc_roll
            self.pitch, self.roll = pitch, roll
        self.last_t = t
        self.samples += 1
        return True

    def reading(self, now: float, stale_after_s: float) -> dict:
        """The attitude as `RobotInterface.get_attitude()` answers it, with
        `age_s` the time since the last sample on the same clock as `now`;
        unusable when none, or older than `stale_after_s`."""
        if self.pitch is None or self.last_t is None:
            return unusable_attitude()
        age = max(0.0, now - self.last_t)
        if age > stale_after_s:
            return unusable_attitude()
        return {"usable": True, "pitch_deg": round(self.pitch, 3),
                "roll_deg": round(self.roll, 3),
                "pitch_rate_dps": round(self.pitch_rate, 2),
                "roll_rate_dps": round(self.roll_rate, 2),
                "age_s": round(age, 3)}
