# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
brain/felt.py -- stuck with the wheels turning: the wheels against the world
(PLAN-ros-alignment.md 3.263).

On the Rover, 2026-12-01, the tracks slipped on shag carpet against a balance
board lying under the lidar's plane: the wheel odometry claimed 0.458 m of a
0.300 m FORWARD while the pose moved 1 cm, and a nav2 goal pushed the board
for 20 s. 3.35's stall rule compares the wheels with the command, so a wheel
that turns while the body stays passes it. This compares the wheels with the
WORLD:

* the wheels' claim is `RobotInterface.get_odometry()` `distance_m`, the
  path length the encoders count (body state);
* the world's answer is `WorldInterface.get_pose()`, the SLAM pose (world
  state, rule 2); each is read through its own interface and only compared
  here.

**Net displacement, not the pose's path.** The SLAM pose is `map->odom`
(scan-matched, every `minimum_travel_distance` of claimed travel, 5 cm)
composed with the wheels' own `odom->base_link`, so under slip it rides
forward with the wheels and snaps back at each match. Summed step by step it
would grow with the slip; net over the window it does not.

What is found steers and never vetoes (rule 4): explore marks a hazard where
the bumper was held (`felt_point()`), source `felt`. The robot server's
safety layer never reads it.
"""

import math
from collections import deque
from typing import Optional

# The window the wheels' claim and the pose's net displacement are compared
# over, and how much of it must be sampled before a verdict.
SLIP_WINDOW_S = 4.0
SLIP_SPAN_S = 2.0
# Stuck with the wheels turning: they claim at least SLIP_WHEEL_M of path in
# the window while the pose's net displacement is under SLIP_RATIO of the
# claim and under SLIP_WORLD_MAX_M. The absolute cap keeps a loop closure
# that happens to cancel real travel from reading as slip.
SLIP_WHEEL_M = 0.20
SLIP_RATIO = 0.30
SLIP_WORLD_MAX_M = 0.12
# A verdict stands only when this many samples in a row read stuck.
SLIP_CONFIRM = 2
# A stretch in which the pose's heading strayed more than this from where it
# began is not judged (a drive out, a turn about and a drive back).
SLIP_TURN_MAX_DEG = 45.0
# One of explore's own straight moves is judged by the same ratio over its
# whole extent, from SLIP_VERB_WHEEL_M of claimed travel: a short creep
# (about 10 cm) never counts, the SLAM lag being near its size.
SLIP_VERB_WHEEL_M = 0.20
# The mark: a hazard zone whose centre is `felt_ahead_m()` ahead of the pose
# (astern for a reverse) -- its near face at the bumper, `brain/hazards.py`
# HALF_M (0.15 m) each way: 0.30 m across, wider than the 0.231 m chassis.
FELT_HALF_M = 0.15
# How long a felt mark lives (`brain/hazards.py` NAV_MAX_TTL_S: nav2's
# longest keepout), and how long it is fresh: a goal that ended felt is not
# sent again across a mark this young (`ExploreAgent._send`).
# A felt point within this of a live felt mark refreshes that one rather than
# adding another (about a mark's half-width and a margin: the same thing met
# again; a contact farther off is a mark of its own -- the live run, 3.263).
FELT_MERGE_M = 0.20
FELT_TTL_S = 600.0
FELT_FRESH_S = 120.0
SOURCE = "felt"


def _num(v) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def slipped(wheel_m: float, world_m: float, floor_m: float = SLIP_WHEEL_M) -> bool:
    """The rule: the wheels claimed at least `floor_m` and the world saw less
    than SLIP_RATIO of it, and less than SLIP_WORLD_MAX_M, as net travel."""
    return (wheel_m >= floor_m and world_m < SLIP_RATIO * wheel_m
            and world_m < SLIP_WORLD_MAX_M)


class SlipWatch:
    """Samples of (time, wheel path, pose) while a goal drives; `sample()`
    answers a verdict dict once the window says stuck with the wheels
    turning, else None. Anything unusable -- odometry, pose, a new map, a
    wheel count that went backwards (a board reboot) -- starts it again."""

    def __init__(self, window_s: float = SLIP_WINDOW_S, span_s: float = SLIP_SPAN_S):
        self.window_s, self.span_s = window_s, span_s
        self._samples: deque = deque()     # (t, wheel_m, x, y, heading)
        self._map = None
        self._run = 0                      # samples in a row that read stuck

    def reset(self) -> None:
        self._samples.clear()
        self._map = None
        self._run = 0

    def sample(self, t: float, odometry: Optional[dict], pose: Optional[dict]) -> Optional[dict]:
        odometry, pose = odometry or {}, pose or {}
        wheel = _num(odometry.get("distance_m")) if odometry.get("usable") else None
        x = _num(pose.get("x_m")) if pose.get("usable") else None
        y = _num(pose.get("y_m")) if pose.get("usable") else None
        if wheel is None or x is None or y is None or _num(t) is None:
            self.reset()
            return None
        if pose.get("map_id") != self._map or (self._samples and (
                wheel < self._samples[-1][1] or t < self._samples[-1][0])):
            self.reset()
            self._map = pose.get("map_id")
        h = _num(pose.get("heading_deg"))
        self._samples.append((t, wheel, x, y, h))
        while self._samples and t - self._samples[0][0] > self.window_s:
            self._samples.popleft()
        # Every stretch from an earlier sample to now that spans at least
        # span_s, the shortest first: the travel before the contact sits in
        # the longer ones, so the shortest says it soonest. A stretch in
        # which the body turned more than SLIP_TURN_MAX_DEG is not judged: a
        # drive out, a turn about and a drive back nets nothing too.
        verdict = None
        turned = 0.0
        for t0, w0, x0, y0, h0 in reversed(self._samples):
            if h is None or h0 is None:
                break
            turned = max(turned, abs((h - h0 + 180.0) % 360.0 - 180.0))
            if turned > SLIP_TURN_MAX_DEG:
                break
            span = t - t0
            if span < self.span_s:
                continue
            wheel_m = wheel - w0
            world_m = math.hypot(x - x0, y - y0)
            if slipped(wheel_m, world_m):
                verdict = {"wheel_m": round(wheel_m, 3), "world_m": round(world_m, 3),
                           "span_s": round(span, 2)}
                break
        # SLIP_CONFIRM samples in a row: one pose's jitter or one SLAM snap
        # at the stretch's end never decides alone.
        self._run = self._run + 1 if verdict is not None else 0
        return verdict if self._run >= SLIP_CONFIRM else None


def verb_slip(odo_before: Optional[dict], odo_after: Optional[dict],
              pose_before: Optional[dict], pose_after: Optional[dict]) -> Optional[dict]:
    """One straight move judged whole: a verdict dict, or None when it did
    not slip or anything needed is unusable (or the map changed under it)."""
    vals = []
    for o in (odo_before, odo_after):
        o = o or {}
        vals.append(_num(o.get("distance_m")) if o.get("usable") else None)
    ps = []
    for p in (pose_before, pose_after):
        p = p or {}
        ps.append((_num(p.get("x_m")), _num(p.get("y_m"))) if p.get("usable") else (None, None))
    if None in vals or None in ps[0] or None in ps[1]:
        return None
    if (pose_before or {}).get("map_id") != (pose_after or {}).get("map_id"):
        return None
    wheel_m = vals[1] - vals[0]
    world_m = math.hypot(ps[1][0] - ps[0][0], ps[1][1] - ps[0][1])
    if wheel_m < 0 or not slipped(wheel_m, world_m, SLIP_VERB_WHEEL_M):
        return None
    return {"wheel_m": round(wheel_m, 3), "world_m": round(world_m, 3)}


def felt_ahead_m(length_m: float) -> float:
    """How far ahead of the pose a felt mark's centre sits: half the body's
    footprint length (`length_m`, Y8: from the robot server's `GET /body`)
    to the bumper, then the mark's half-size."""
    return length_m / 2.0 + FELT_HALF_M


def felt_point(pose: dict, sign: float, ahead_m: float) -> tuple:
    """The felt mark's centre: `ahead_m` (`felt_ahead_m()`) ahead of the
    pose along its heading (astern for `sign` -1), in the house frame
    (compass heading, 0 = -y, as `brain/hazards.py` `_point`)."""
    h = math.radians(pose["heading_deg"])
    d = ahead_m * (1.0 if sign >= 0 else -1.0)
    return pose["x_m"] + d * math.sin(h), pose["y_m"] - d * math.cos(h)


def crosses(a: tuple, b: tuple, centre: tuple, half_m: float, grow_m: float) -> bool:
    """Whether the segment a-b passes within `grow_m` of the square of
    half-size `half_m` at `centre` (the straight route through a mark)."""
    lo_x, hi_x = centre[0] - half_m - grow_m, centre[0] + half_m + grow_m
    lo_y, hi_y = centre[1] - half_m - grow_m, centre[1] + half_m + grow_m
    # Liang-Barsky against the grown box (a conservative square corner).
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] - lo_x), (dx, hi_x - a[0]), (-dy, a[1] - lo_y), (dy, hi_y - a[1])):
        if p == 0:
            if q < 0:
                return False
            continue
        r = q / p
        if p < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 > t1:
            return False
    return True
