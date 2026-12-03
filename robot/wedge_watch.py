# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""wedge_watch -- when the safety layer keeps refusing nav2, say where.

PLAN-ros-alignment.md 3.68. nav2 plans with the bare chassis; the safety
layer (robot/safety.py) drives only with a side margin, so a passage a
little wider than the chassis is one nav2 will plan into and the robot
server will not let it drive. Nothing tells ROS about the refusal (the
ros2_control plugin ignores the reply to its wheel post), so nav2 keeps the
same plan until its goal times out -- 3.67's garage exit, 1,200 refusals a
run.

This watch is fed every wheel post from driver `ros` and decides, outside
ROS, when that has happened: a run of forward commands zeroed by the
safety layer, with no forward command executed in between and no gap
longer than GAP_S, lasting HOLD_S. The robot made no forward progress in
that run by definition; it can only have turned. The robot server then
marks a keepout spot ahead of the robot (`spot_ahead`, at the body's
`spot_ahead_m`) for nav2's planner.

Plain Python and clock-injected, so it is tested without a server.
"""

import math

HOLD_S = 3.0          # forward clamps this long, unbroken, is a wedge
GAP_S = 1.0           # a silence longer than this ends a run
SPOT_GAP_M = 0.02     # 3.316: the spot keeps this clear of the chassis' front
SPOT_REACH_M = 0.15   # 3.325: the spot's centre sits this far beyond SPOT_GAP_M past
                      # the chassis' front (`spot_ahead_m()`), so with its radius
                      # (`spot_r_m()`, 0.15 m) it covers the next ~0.30 m past the
                      # nose -- 3.68 amendment 1's shape (the Rover's centre's next
                      # 0.15-0.45 m)
SPOT_TTL_S = 300.0    # a wrong mark blocks a real passage only this long
MAX_SPOTS = 8         # the oldest is dropped first
# 3.83: a wedge whose spot is nearer a live one than two radii (the spots
# would overlap; 0.30 m on the Rover, 3.83's constant until 3.325) marks
# nothing -- 3.68 re-marked one spot up to 30 times. `SpotBook.dedupe_m`.


def spot_ahead_m(footprint) -> float:
    """3.325: the keepout spot's centre, ahead of the robot's centre -- the
    chassis' front (half the length) plus SPOT_GAP_M plus SPOT_REACH_M, UP
    to the centimetre (rounded to a micrometre first). The Rover's:
    0.1265 + 0.02 + 0.15 = 0.2965 -> 0.30 m, 3.68 amendment 1's constant.
    With it the spot's radius (`spot_r_m` at this ahead) is 0.15 m for every
    body, so no body is too long for a spot (3.316 kept 0.30 m fixed: past
    ~0.54 m long none fitted)."""
    return math.ceil(round((footprint.length_m / 2 + SPOT_GAP_M + SPOT_REACH_M) * 100.0, 6)) / 100.0


def spot_r_m(footprint, ahead_m: float) -> float:
    """3.316: the keepout spot's radius -- the spot (its centre `ahead_m`
    ahead of the robot's centre; 3.325: `spot_ahead_m()` of the body)
    reaches back to SPOT_GAP_M short of the chassis' front face, down to the
    centimetre, so nav2 never plans from inside it (the front is the
    outline's nearest point to a spot on the centre line; its corners are
    farther). The Rover's: 0.30 - 0.1265 - 0.02 -> 0.15 m; at the body's
    own ahead, 0.15 m for every body. Raises ValueError for an `ahead_m`
    whose spot centre lies within a centimetre and SPOT_GAP_M of the front:
    no spot fits there."""
    r = math.floor(round((ahead_m - footprint.length_m / 2 - SPOT_GAP_M) * 100.0, 6)) / 100.0
    if r < 0.01:
        raise ValueError(f"no wedge spot fits {ahead_m:g} m ahead of a body "
                         f"{footprint.length_m:g} m long")
    return r


def forward_clamped(left_cmd: float, right_cmd: float, reason) -> bool:
    """Did the safety layer zero a FORWARD command? `reason` is
    `vet_wheel_velocity`'s; it names a forward clamp in those words."""
    return bool(reason) and "forward clamped" in reason and (left_cmd + right_cmd) > 0


def blind(reason) -> bool:
    """Was it zeroed because nothing could see ahead (3.144's
    `ahead_not_observed`, 3.18's `path_not_observed`)? That says nothing
    about what is ahead: a stalled lidar must not mark a spot on free floor."""
    return bool(reason) and "_not_observed" in reason


class WedgeWatch:
    def __init__(self, hold_s: float = HOLD_S, gap_s: float = GAP_S):
        self.hold_s, self.gap_s = hold_s, gap_s
        self.run_start = None
        self.last_clamp = None

    def wheel(self, now: float, left_cmd: float, right_cmd: float, reason) -> bool:
        """One wheel post. True exactly when a wedge is declared; the watch
        then re-arms, so a robot still wedged HOLD_S later fires again.
        A blind clamp is neither a wedge nor progress: the run is left as it
        stands (and GAP_S ends it if the blindness lasts)."""
        if blind(reason):
            return False
        if forward_clamped(left_cmd, right_cmd, reason):
            if self.run_start is None or now - self.last_clamp > self.gap_s:
                self.run_start = now
            self.last_clamp = now
            if now - self.run_start >= self.hold_s - 1e-9:   # clock arithmetic
                self.run_start = now
                return True
            return False
        if (left_cmd + right_cmd) > 0:
            self.run_start = None        # a forward move went through: progress
        return False


def spot_ahead(x_m: float, y_m: float, heading_deg: float, ahead_m: float) -> tuple:
    """The point `ahead_m` in front of a pose, in the house frame (x east,
    y south; compass heading, 0 = north = -y, 90 = +x)."""
    h = math.radians(heading_deg)
    return x_m + ahead_m * math.sin(h), y_m - ahead_m * math.cos(h)


class SpotBook:
    """The live keepout spots: each with an expiry, at most MAX_SPOTS."""

    def __init__(self, r_m: float, ttl_s: float = SPOT_TTL_S, max_spots: int = MAX_SPOTS):
        """`r_m`: each spot's radius, the body's (`spot_r_m`, 3.316). A wedge
        whose spot lies within `dedupe_m`, two radii (3.325), of a live one
        marks nothing."""
        self.r_m, self.ttl_s, self.max_spots = r_m, ttl_s, max_spots
        self.dedupe_m = None if r_m is None else 2.0 * r_m
        self.spots = []                  # [{"x_m","y_m","r_m","until"}]
        self.session = None
        self._before = None              # the book before the last add, for drop_last

    def add(self, now: float, x_m: float, y_m: float, session=None):
        """Add one; return the live set as the bridge takes it, or None when
        a live spot already lies within `dedupe_m` (nothing to send: the
        robot still sitting at a marked spot is the brain's to back out of).
        A different `session` (a restarted bridge, 3.83 review) starts the
        book empty: the new bridge has none of the old marks."""
        before = (list(self.spots), self.session)
        if session != self.session:
            self.spots, self.session = [], session
        self.spots = [s for s in self.spots if s["until"] > now]
        if any(math.hypot(s["x_m"] - x_m, s["y_m"] - y_m) < self.dedupe_m for s in self.spots):
            return None
        self._before = before
        self.spots.append({"x_m": x_m, "y_m": y_m, "r_m": self.r_m, "until": now + self.ttl_s})
        self.spots = self.spots[-self.max_spots:]
        return self.live(now)

    def accepted(self) -> None:
        """The bridge took the last set: it can no longer be undone."""
        self._before = None

    def drop_last(self) -> None:
        """Undo the last add: the bridge did not take it, so a later wedge
        there must be able to mark it, and a spot it trimmed is kept -- and so is
        the session it replaced, when a stale mark had emptied the book (3.83)."""
        if self._before is not None:
            (self.spots, self.session), self._before = self._before, None

    def live(self, now: float) -> list:
        # A spot about to expire is sent with 0.1 s left, never 0: the bridge
        # refuses a ttl_s <= 0, and with it the whole set.
        return [{"x_m": round(s["x_m"], 3), "y_m": round(s["y_m"], 3), "r_m": s["r_m"],
                 "ttl_s": max(round(s["until"] - now, 1), 0.1)}
                for s in self.spots if s["until"] > now]


# 3.239: the brain's floor hazards, as nav2 keepout discs beside the wedge
# spots. Bounds on what a post may carry (the route refuses past them).
HAZARD_MAX_SPOTS = 64       # brain/hazards.py CAP
HAZARD_MAX_R_M = 0.5
HAZARD_MAX_TTL_S = 600.0
# 3.230.D: a disc may carry a CORE (`core_m`, a held mark's half-size). Over
# the robot it is then drawn at the robot's distance less INSIDE_CLEAR_M, so
# nav2 can plan out of it while the thing itself stays on its map; left out
# only when that would be smaller than the core. A disc without one keeps
# 3.239's rule (left out whole). Steering only, as every disc.
INSIDE_CLEAR_M = 0.08


def drawn_r(spot: dict, at=None):
    """The radius a disc is drawn at with the robot's centre at `at` (None:
    unknown), or None when it is left out: the whole disc with the robot
    outside it; with the robot inside, a disc with a `core_m` shrunk to the
    robot's distance less INSIDE_CLEAR_M, never under the core; any other
    left out (nav2 cannot plan from inside a keepout)."""
    r = spot["r_m"]
    if at is None:
        return r
    d = math.hypot(spot["x_m"] - at[0], spot["y_m"] - at[1])
    if d > r:
        return r
    core = spot.get("core_m")
    if core is None:
        return None
    shrunk = d - INSIDE_CLEAR_M
    return round(shrunk, 3) if shrunk >= core else None


class HazardSpots:
    """3.239: the brain's live floor hazards ({x_m, y_m, r_m, until}) and the
    SLAM session they were placed on. Each post replaces the set (the brain
    sends the whole list on every change). Not thread safe: the server holds
    its keepout lock around every use, as it does for `SpotBook`."""

    def __init__(self):
        self.spots = []
        self.session = None

    def replace(self, now: float, spots: list, session=None) -> None:
        self.session = session
        self.spots = [{"x_m": float(s["x_m"]), "y_m": float(s["y_m"]), "r_m": float(s["r_m"]),
                       "until": now + float(s["ttl_s"]),
                       **({"core_m": float(s["core_m"])} if s.get("core_m") is not None else {})}
                      for s in spots]

    def clear(self) -> int:
        n, self.spots = len(self.spots), []
        return n

    def live(self, now: float, session=None, at=None) -> list:
        """The live discs as the bridge takes them, only on `session` (a disc
        placed on another map would land in the wrong place), less any over
        `at` (the robot's centre, if known): nav2 cannot plan from inside a
        keepout (3.159's drop discs, the same rule). 3.230.D: a disc with a
        core is drawn smaller instead (`drawn_r`)."""
        if session != self.session:
            return []
        out = []
        for s in self.spots:
            r = drawn_r(s, at) if s["until"] > now else None
            if r is not None:
                out.append({"x_m": round(s["x_m"], 3), "y_m": round(s["y_m"], 3), "r_m": r,
                            "ttl_s": max(round(s["until"] - now, 1), 0.1)})
        return out


def hazard_spots_from(body) -> tuple:
    """A `PUT /world/hazards` body -> (spots, map_id); ValueError naming the
    first thing wrong. A spot may carry `core_m` (3.230.D): 0 < core_m < r_m."""
    if not isinstance(body, dict) or not isinstance(body.get("spots"), list):
        raise ValueError("the body is {spots: [{x_m, y_m, r_m, ttl_s}], map_id}")
    spots, map_id = body["spots"], body.get("map_id")
    if map_id is not None and not isinstance(map_id, str):
        raise ValueError("map_id is a string or null")
    if len(spots) > HAZARD_MAX_SPOTS:
        raise ValueError(f"at most {HAZARD_MAX_SPOTS} spots")
    out = []
    for i, s in enumerate(spots):
        try:
            x, y, r, ttl = (float(s[k]) for k in ("x_m", "y_m", "r_m", "ttl_s"))
        except (TypeError, KeyError, ValueError):
            raise ValueError(f"spot {i}: needs numbers x_m, y_m, r_m, ttl_s") from None
        if (not all(math.isfinite(v) for v in (x, y, r, ttl)) or not 0 < r <= HAZARD_MAX_R_M
                or not 0 < ttl <= HAZARD_MAX_TTL_S):
            raise ValueError(f"spot {i}: finite, 0 < r_m <= {HAZARD_MAX_R_M:g}, "
                             f"0 < ttl_s <= {HAZARD_MAX_TTL_S:g}")
        spot = {"x_m": x, "y_m": y, "r_m": r, "ttl_s": ttl}
        core = s.get("core_m")
        if core is not None:
            if isinstance(core, bool) or not isinstance(core, (int, float)) \
                    or not math.isfinite(core) or not 0 < core < r:
                raise ValueError(f"spot {i}: core_m is a number, 0 < core_m < r_m")
            spot["core_m"] = float(core)
        out.append(spot)
    return out, map_id
