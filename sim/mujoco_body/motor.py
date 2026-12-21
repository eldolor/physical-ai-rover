# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The board's speed loop, as the design copies its structure (3.329 A.1).

Every `board_loop_s` (the firmware's ~100 Hz loop): a side's measured speed
from its encoder's whole counts in that loop, a PID on the speed error, a
PWM of +/-255 with the `THRESHOLD_PWM` deadband, the same PWM to both
driven wheels of the side. The PWM fraction drives `model.py`'s DC motors
(stall torque and back-EMF inside every physics step).

The PID's gains are the firmware's (3.402): kp 20, ki 2000, kd 0, from
`ugv_base_ros` @ `2e7df97` `ugv_config.h:315-317`, read 2026-12-06
(params.yaml). Its form -- a textbook PID with the integral clamped so the
output stays within +/-255 -- is still this module's, not read from the
firmware. PID_v2's sample time is unverified: the firmware never calls
`SetSampleTime`, and the library's default has not been checked; this loop
computes every `board_loop_s`.
The heartbeat is the host's setting (T:136) and is not modelled here: a
library caller stops the wheels by commanding zero.
"""

from __future__ import annotations

import math
import struct

PWM_MAX = 255.0


class BoardSpeedLoop:
    def __init__(self, P, wheel_r: float, counts_per_rev: int = 660):
        m = P.motor
        self.kp, self.ki, self.kd = float(m["pid_kp"]), float(m["pid_ki"]), float(m["pid_kd"])
        self.dt = float(m["board_loop_s"])
        self.threshold = float(m["threshold_pwm"])
        self.m_per_count = 2 * math.pi * wheel_r / counts_per_rev
        self.wheel_r = wheel_r
        self.last_counts = None
        self.integral = [0.0, 0.0]
        self.last_err = [0.0, 0.0]
        self.measured = [0.0, 0.0]       # m/s, the last loop's
        self.pwm = [0.0, 0.0]

    def tick(self, setpoint_rad_s: tuple, counts: tuple) -> tuple:
        """One loop: the setpoints (rad/s at the wheel) and each side's whole
        counts now; returns each side's PWM fraction in [-1, 1]."""
        if self.last_counts is None:
            self.last_counts = tuple(counts)
        out = []
        for s in (0, 1):
            meas = (counts[s] - self.last_counts[s]) * self.m_per_count / self.dt
            self.measured[s] = meas
            target = setpoint_rad_s[s] * self.wheel_r
            err = target - meas
            deriv = (err - self.last_err[s]) / self.dt
            self.last_err[s] = err
            self.integral[s] += err * self.dt
            if self.ki > 0:
                lim = PWM_MAX / self.ki
                self.integral[s] = max(-lim, min(lim, self.integral[s]))
            pwm = self.kp * err + self.ki * self.integral[s] + self.kd * deriv
            pwm = max(-PWM_MAX, min(PWM_MAX, pwm))
            if abs(pwm) < self.threshold:
                pwm = 0.0
            self.pwm[s] = pwm
            out.append(pwm / PWM_MAX)
        self.last_counts = tuple(counts)
        return tuple(out)

    def state_bytes(self) -> bytes:
        return struct.pack("<8d", *(self.last_counts or (0, 0)), *self.integral, *self.last_err,
                           *self.measured)
