# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.A: the design, as a trial. No file of the robot's has it.

`ImuAlive.feed(frame, t)` answers why the IMU is dead, or None. Dead: for `DEAD_S`, and for at least `DEAD_FRAMES` frames, no
frame brought (a) a new accelerometer triple, (b) a new gyro triple, (c) a plausible gravity. Any one of the three is enough.
Alive again: for `ALIVE_S`, none of the three was missing for `DEAD_S / 2` or longer. An IMU that never gave a plausible gravity
is no IMU, not a dead one.

`patch()` puts it in: `HardwareRobot` feeds the estimator exactly as before, and its `get_attitude()` also says `dead`. The guard
judges the angle as before, and then refuses a straight move while the IMU is dead. While it is dead there is no braking allowance
(3.276): the stop that the refusal makes would earn one, and raise the trip just then."""
import math
import time

from robot.attitude import ACCEL_LSB_PER_G, PLAUSIBLE_G

DEAD_S, DEAD_FRAMES, ALIVE_S = 0.40, 5, 1.50
RULES = ("accel_repeats", "gyro_repeats", "no_gravity")
SAYS = "tilt_unusable: the IMU is dead ({})"


class ImuAlive:
    def __init__(self, dead_s=DEAD_S, dead_frames=DEAD_FRAMES, alive_s=ALIVE_S):
        self.dead_s, self.dead_frames, self.alive_s = dead_s, dead_frames, alive_s
        self.good = None                         # rule -> [time of the last frame that met it, frames since]
        self.last, self.why, self.ok_since = {}, None, None

    def feed(self, raw, t):
        a, g = tuple(raw[k] for k in ("ax", "ay", "az")), tuple(raw[k] for k in ("gx", "gy", "gz"))
        gravity = PLAUSIBLE_G[0] <= math.sqrt(sum(x * x for x in a)) / ACCEL_LSB_PER_G <= PLAUSIBLE_G[1]
        if self.good is None:
            if not gravity:
                return None
            self.good = {rule: [t, 0] for rule in RULES}
        met = {"accel_repeats": a != self.last.get("a"), "gyro_repeats": g != self.last.get("g"), "no_gravity": gravity}
        self.last = {"a": a, "g": g}
        bad, late = None, False
        for rule in RULES:
            at = self.good[rule]
            if met[rule]:
                at[:] = [t, 0]
            else:
                at[1] += 1
                late = late or t - at[0] >= self.dead_s / 2
                if t - at[0] >= self.dead_s and at[1] >= self.dead_frames:
                    bad = bad or rule
        if bad:
            self.why, self.ok_since = bad, None
        elif self.why is not None:
            self.ok_since = None if late else t if self.ok_since is None else self.ok_since
            if self.ok_since is not None and t - self.ok_since >= self.alive_s:
                self.why = None
        return self.why


def dead(guard):
    """Why the body says its IMU is dead, for a guard that has known it alive; else None."""
    return guard.robot.get_attitude().get("dead") if guard._last_usable_at is not None else None


def patch(kept=False):
    from robot.hardware_robot import HardwareRobot
    from robot.safety import FORWARD_ACTIONS, REVERSE_ACTIONS, SafetyController
    feed, answer = HardwareRobot._on_base_feedback, HardwareRobot.get_attitude
    refusal = SafetyController.tilt_refusal

    def feedback(self, frame):
        if not hasattr(self, "_alive"):
            self._alive = ImuAlive()
        try:
            self._alive.feed(frame, time.monotonic())
        except (KeyError, TypeError):            # a frame without an IMU: the body's own rule speaks
            pass
        return feed(self, frame)

    def get_attitude(self):
        return {**answer(self), "dead": getattr(self, "_alive", None) and self._alive.why}

    def tilt_refusal(self, action):
        why = refusal(self, action)
        if why is None and self.tilt is not None and (action in FORWARD_ACTIONS or action in REVERSE_ACTIONS):
            gone = dead(self.tilt)
            why = SAYS.format(gone) if gone else None
        return why

    HardwareRobot._on_base_feedback, HardwareRobot.get_attitude = feedback, get_attitude
    SafetyController.tilt_refusal = tilt_refusal
    import robot.tilt_guard as module            # before robot/server.py takes the name from it
    module.TiltGuard = design(module.TiltGuard, kept)


def design(base, kept=False):
    """The guard with the design in it. `kept`: with the braking allowance also while the IMU is dead."""

    class Design(base):
        def _allowances(self, now, wheels):
            out = super()._allowances(now, wheels)          # its history goes on
            return (0.0, 0.0) if not kept and dead(self) else out

        def limit(self, v_m_s, omega):
            out = super().limit(v_m_s, omega)
            gone = dead(self) if out[2] is None and v_m_s else None
            return (0.0, omega, SAYS.format(gone)) if gone else out

        def status(self):
            out, gone = super().status(), dead(self)
            return {**out, "unusable": True, "dead": gone} if gone else out

    return Design
