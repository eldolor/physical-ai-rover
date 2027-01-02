# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.A: the design, as a trial. No file of the robot's has it. `ImuAlive.feed(frame, t)` says whether the IMU lives.

Dead: for `DEAD_S`, and for at least `DEAD_FRAMES` frames, no frame brought (a) a new accelerometer triple, (b) a new gyro triple,
(c) a plausible gravity. Any one of the three is enough. Alive again: all three, without such a spell, for `ALIVE_S`."""
import math

from robot.attitude import ACCEL_LSB_PER_G, PLAUSIBLE_G

DEAD_S, DEAD_FRAMES, ALIVE_S = 0.40, 5, 0.50
RULES = ("accel_repeats", "gyro_repeats", "no_gravity")


class ImuAlive:
    def __init__(self, dead_s=DEAD_S, dead_frames=DEAD_FRAMES, alive_s=ALIVE_S):
        self.dead_s, self.dead_frames, self.alive_s = dead_s, dead_frames, alive_s
        self.good = {}                           # rule -> [time of the last frame that met it, frames since]
        self.last, self.why, self.ok_since = {}, None, None

    def feed(self, raw, t):
        a, g = tuple(raw[k] for k in ("ax", "ay", "az")), tuple(raw[k] for k in ("gx", "gy", "gz"))
        norm = math.sqrt(sum(x * x for x in a)) / ACCEL_LSB_PER_G
        met = {"accel_repeats": a != self.last.get("a"), "gyro_repeats": g != self.last.get("g"),
               "no_gravity": PLAUSIBLE_G[0] <= norm <= PLAUSIBLE_G[1]}
        self.last = {"a": a, "g": g}
        bad = None
        for rule in RULES:
            at = self.good.setdefault(rule, [t, 0])
            if met[rule]:
                at[:] = [t, 0]
            else:
                at[1] += 1
                if t - at[0] >= self.dead_s and at[1] >= self.dead_frames:
                    bad = bad or rule
        if bad:
            self.why, self.ok_since = bad, None
        elif self.why is not None:
            self.ok_since = t if self.ok_since is None else self.ok_since
            if t - self.ok_since >= self.alive_s:
                self.why = None
        return self.why is None
