"""A speed cap on the chassis, for a while -- PLAN-ros-alignment.md 3.250.

The brain asks for it (3.244: stairs ahead) through `PUT /world/speed_limit`;
`robot/safety.py` applies it, so it rides the one speed path every move
already takes (rule 4). This module only keeps the cap and its clock.

* A cap bounds the chassis' LINEAR speed |v| in m/s. `scale_wheels()` scales
  a wheel command whole, so an arc keeps its curvature and a pivot in place
  (v = 0) is untouched; `cap_verb()` lowers a straight verb's speed (0-100)
  and stretches its duration by the same factor, so the verb is slower, not
  shorter.
* It lapses `ttl_s` after the last `set()`, read off the clock at each use:
  no timer, nothing to forget to cancel. A re-send replaces it.
* It only ever lowers a speed. Nothing here can raise one.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Callable, Optional, Tuple

# The longest a cap may be asked for: the hazards' own limit (3.239), so the
# brain's renewal is what keeps a long one alive.
MAX_TTL_S = 600.0
# A straight verb's speed 100 is the body's: 2 moves of `verbs.step_m` a
# second (`robot.motion.verb_speed_m_s`), passed to `cap_verb()` by its caller
# (Y8, 3.278: was a copy, 0.60).
# The slowest cap accepted: `drive: ros`'s own floor for a verb's twist
# (`robot.ros_drive.MIN_LINEAR_M_S`), below which motors sit in their
# deadband and nav2's progress checker aborts a goal instead of slowing it
# (code review). A lower cap is refused, so the brain falls back to its hold.
# 0.024: the slowest whole verb step (4 of 100) at or over that floor, so a
# capped verb is never slower than it either (bug pass: 0.02 gave step 3).
MIN_CAP_M_S = 0.024
# The longest a capped verb is stretched to: verbs are cut at
# `robot.interface.VERB_MAX_S` (7 s) on a wall clock and under `drive: ros`,
# so a stretch past this covers less ground, and says so (code review).
VERB_STRETCH_MAX_S = 5.0
REASON_MAX = 80


def parse(body: dict) -> Tuple[float, float, str]:
    """`(cap_m_s, ttl_s, reason)` from a request body; ValueError (a 422)
    when a number is missing, not finite, not positive, or the ttl is over
    `MAX_TTL_S`."""
    if not isinstance(body, dict):
        raise ValueError("the body is a JSON object: {cap_m_s, ttl_s, reason}")
    out = []
    for key in ("cap_m_s", "ttl_s"):
        v = body.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"{key} must be a number")
        v = float(v)
        if not math.isfinite(v) or v <= 0:
            raise ValueError(f"{key} must be finite and > 0")
        out.append(v)
    if out[1] > MAX_TTL_S:
        raise ValueError(f"ttl_s is at most {MAX_TTL_S:g} s (the brain renews a longer cap)")
    reason = body.get("reason", "")
    if not isinstance(reason, str):
        raise ValueError("reason must be a string")
    return out[0], out[1], reason[:REASON_MAX]


def scale_wheels(v: float, omega: float, cap: Optional[float]) -> Tuple[float, float]:
    """A body motion (v m/s, omega rad/s) under `cap`: both scaled by
    `min(1, cap / |v|)`. No cap, a pivot, or a slower motion: unchanged."""
    if cap is None or abs(v) <= cap:
        return v, omega
    k = cap / abs(v)
    return v * k, omega * k


def cap_verb(speed: int, duration: float, cap: Optional[float],
             full_speed_m_s: float) -> Tuple[int, float]:
    """A straight verb's `(speed, duration)` under `cap`, on a body whose
    speed 100 is `full_speed_m_s` (2 x `verbs.step_m`): the speed lowered to
    the fastest whole step at or under the cap, the duration stretched so it
    covers the same ground -- up to `VERB_STRETCH_MAX_S`, past which it
    covers less. Unchanged when already at or under it."""
    asked = max(0, min(100, int(speed)))
    if cap is None or asked == 0 or asked / 100.0 * full_speed_m_s <= cap:
        return speed, duration
    capped = max(1, int(math.floor(cap / full_speed_m_s * 100.0 + 1e-9)))
    if capped >= asked:
        return speed, duration
    stretched = duration * asked / capped
    return capped, max(float(duration), min(stretched, VERB_STRETCH_MAX_S))


class SpeedLimit:
    """The live cap: at most one, replaced by every `set()`."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._cap: Optional[float] = None
        self._until = 0.0
        self._reason = ""
        self._set_at = 0.0
        self.sets = 0
        self.clears = 0

    def set(self, cap_m_s: float, ttl_s: float, reason: str = "") -> float:
        """Hold the chassis at or under `cap_m_s` for `ttl_s` from now.
        Returns the clock time it lapses at."""
        with self._lock:
            now = self._clock()
            self._cap, self._until, self._reason, self._set_at = (
                float(cap_m_s), now + float(ttl_s), reason, now)
            self.sets += 1
            return self._until

    def clear(self) -> bool:
        """End it now. True if one was live."""
        with self._lock:
            live = self._cap is not None and self._clock() < self._until
            self._cap, self._until, self._reason = None, 0.0, ""
            self.clears += live
            return live

    def cap(self) -> Optional[float]:
        """The cap in m/s while it is live, else None."""
        with self._lock:
            if self._cap is None:
                return None
            if self._clock() >= self._until:
                self._cap, self._reason = None, ""
                return None
            return self._cap

    def status(self) -> dict:
        """One snapshot, under one hold of the lock (code review)."""
        with self._lock:
            now = self._clock()
            live = self._cap is not None and now < self._until
            return {"cap_m_s": self._cap if live else None,
                    "left_s": round(self._until - now, 3) if live else None,
                    "reason": self._reason if live else None,
                    "sets": self.sets, "clears": self.clears}
