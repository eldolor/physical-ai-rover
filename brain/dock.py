# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
brain/dock.py -- 3.156.B: the return to the dock
(`docs/plans/ros-alignment/3.156-return-to-dock.md`, design D1-D6).

* `dock_from_pose()`: the saved map's dock when the pose names one (3.156.E,
  D1's `saved_map` source: under ROS a matched reload's `dock_pose`, the same
  point every mission on that map), else where the mission started (`start`:
  in the simulator the start pose is the dock stand-in; a fresh map's start
  is its best guess, so it is never called verified).
* `HomeBudget`: D3's return reserve. `T_home = K * L_home / v_obs + T_DOCK_S`,
  `L_home` the path length home on the brain's own map (`brain/frontier.py`'s
  `reach`, from the dock), `v_obs` this mission's own driving speed; the
  battery predicted at the dock from this mission's drain rate.
* `ReturnTrip`: D2/D4's phase, one action a tick: a nav2 goal to a staging
  point `STAGING_M` behind the dock along its heading, then a turn to face
  the dock, a creep on guarded verbs (every one through `robot/safety.py`),
  and a final turn to the dock's heading. Docked: the pose within
  `DOCK_TOL_M` and `DOCK_TOL_DEG`.
* `Charge`: 3.156.D's wait on the dock (D7d): rising to `resume_v`, or why not.

Headings are compass bearings (clockwise from north, `get_pose()`'s
`heading_deg`); a robot facing `h` moves along (sin h, -cos h) in (x_m, y_m).
"""

import logging
import math
from typing import Callable, Optional

from brain.frontier import CELL_FREE, _cell_of, _grid, reach

logger = logging.getLogger(__name__)

# D3's design constants (held to the data by C4/C5).
K = 1.5
T_DOCK_S = 30.0
V_FLOOR_M_S = 0.05
V_EARLY_M_S = 0.10
EARLY_DRIVE_S = 30.0
DRAIN_SPAN_S = 60.0
# 3.225: a motor's sag only ever lowers a reading, so the pack's own voltage
# over a window is the window's highest sample.
REST_WINDOW_S = 60.0
BATTERY_MARGIN_V = 0.1
REPLAN_M = 0.5
REPLAN_S = 30.0
MOVED_M = 0.01              # a tick that moved less did not drive
MAX_GAP_S = 10.0            # one read's share of driving time, at most (a verb runs <= 7 s)
# D4. 0.30 m, not the design's 0.40 (amended before any measurement, the
# section's B notes): the simulator's straight verbs move whole 0.30 m cells
# (`MockRobot._speed_duration_to_cells`), so a 0.40 m creep cannot close
# there; on the car the verbs are continuous and step C may restore it.
STAGING_M = 0.30
STAGING_CLEAR_M = 0.25      # free map around the staging point, or straight to the dock
DOCK_TOL_M = 0.10
DOCK_TOL_DEG = 10.0
TURN_TOL_DEG = 3.0
CREEP_TOL_M = 0.03
CREEP_SPEED = 20            # a straight verb's 0-100 speed for the creep
CREEP_VERB_MAX_S = 1.5
MAX_ACTIONS = 40            # verbs in the final approach, then `not_aligned`
MAX_REFUSED = 3             # consecutive vetoed verbs, then `vetoed`
GOAL_TRIES = 2              # nav2 goals per target (staging, then the dock), a back-off between
BACK_OFF_S = 0.75           # the back-off: one guarded REVERSE at creep speed
RETURN_WAIT_S = 30.0        # D2: nav2's hold never clears -> skipped, no_nav2
GOAL_RETRY_S = 1.0          # between refused goals (through the runner's idle)
POLL_S = 0.5                # between polls of a goal under way
RETURN_MAX_S = 600.0        # a return that never ends is a failed one
OWN_CANCELS_MAX = 2         # 3.288.E: own goals cancelled past the wait, then `failed`
# 3.172 F2. nav2 driving less than STUCK_M in STUCK_S is a stall: cancel, back
# off (a refused back-off: explore's bounded creep forward), send the goal again.
# STUCK_ROUNDS shifts that leave it within STUCK_PLACE_M end the return at the next
# stall, 3.158.B's trap having waited out RETURN_MAX_S. One creep per STUCK_PLACE_M.
STUCK_S = 45.0
STUCK_M = 0.05
STUCK_PLACE_M = 0.30
STUCK_ROUNDS = 3
# 3.260.J. The robot server's word that its safety has refused nav2's twists
# for VETO_STALL_S (`GET /world/goal` `vetoed`, explore's 3.245 rule) with the
# robot not STUCK_M on since the run began is a stall too, given up through the
# same `_unstick` at once rather than at STUCK_S (3.260.I: D6's return held
# each wedged goal 30-45 s). No `vetoed` read: STUCK_S as before. The values
# are explore's (`brain/explore.py`), copied: this module does not import explore
# at load time; `tests/test_dock_veto_3260j.py` holds them equal.
VETO_STALL_S = 3.0
VETO_RESTART_S = 0.75
NUDGE_SPEED = 5             # 0.03 m/s: the creep bar
NUDGE_S = 3.3               # about 10 cm: brain/explore.py's NUDGE_S, and why
MAX_HOLDS = 20              # polls a move waits for the mission's own cancelled goal to let go
# 3.228.B (F4). A trip home that starts wedged, or whose goal is aborted with
# the robot unmoved, first backs out: up to ESCAPE_BACKS guarded REVERSEs of
# ESCAPE_BACK_S at NUDGE_SPEED (the creep bar, 3 cm; ~0.10 m each), while it
# stays wedged. On the Rover the robot server passes a REVERSE only along its
# own retrace track (3.224), so this backs the robot out the way it drove in
# (3.229.B: every plan failed from such a start, 5 of 6 spins exited
# `Collision Ahead`). At creep speed because a track is short: a nook entered
# to the 20 cm bar leaves ~10 cm of it, which a REVERSE at CREEP_SPEED (20,
# 0.12 m/s: a 20 cm bar) can never use (3.229.B: refused at 0.7 cm `retrace`).
# Wedged: no room to turn -- a scan return within the chassis' corner radius
# plus TURN_MARGIN_CM of its centre -- AND forward under the safety bar; or
# (3.418) forward under WEDGED_AHEAD_CM and the turn room under CANNOT_TURN_CM.
# The bar alone was enough at 20 cm (3.228.B). 3.370 made it 5 and robots
# boxed in with 6-9 cm ahead went to nav2, which could not turn them. 20 is
# what a FORWARD at the usual speed needs (the server's
# `required_clearance_cm`, 19.5; `tests/test_wedged_bar_3418.py` holds the two
# within 1 cm). At 20 cm the full turn margin escapes twice as often as it
# needs to (3.418's first results), so there the corners must really not
# clear: the pivot guard's 1.3 cm (3.19) and the scan's noise. The
# escape then backs out while there is no room to turn.
# 0 turns the escape off (and its reserve). ESCAPE_RESERVE_S: what the time
# reserve adds for it when the robot is wedged at the decision.
ESCAPE_BACKS = 3
ESCAPE_BACK_S = 3.3          # NUDGE_S's ~10 cm at NUDGE_SPEED
DROP_RECENT_S = 2.0         # 3.260.L: a goal ended at a drop's edge if refused there this lately
ESCAPE_SHORT_M = 0.05       # 3.410: an escape REVERSE cut by time under half its ~0.10 m
WEDGED_AHEAD_CM = 20.0
CANNOT_TURN_CM = 2.0
TURN_MARGIN_CM = 10.0       # 5 before the 8-seed smoke run (section B's amendment 1)
UNMOVED_M = 0.15            # an abort with the robot moved less is the start's problem
ESCAPE_RESERVE_S = 15.0
# 3.198 D2. A residual the creep's moves cannot close (under `drive: ros` a
# straight verb is whole 0.30 m moves) is closed by a nav2 goal aimed past the
# dock by how short of its last goal nav2 stopped, at most FINE_AIM_MAX_M; at
# most FINE_TRIES of them, then `not_aligned` with its numbers.
FINE_TRIES = 2
FINE_AIM_MAX_M = 0.20
# A creep that moved this much more than it asked shows a body whose moves come
# whole; on such a body a docked error over FINE_ABOVE_M is corrected too, so
# the dock is not passed by margin (3.195: 0.088-0.103 m, against 0.10).
QUANTUM_EXCESS_M = 0.05
FINE_ABOVE_M = 0.05
_NOT_OURS = ("StoppedByPerson", "AutonomyLapsed", "BatteryReserve", "Preempted", "MissionHalted")
# 3.156.D (D7d). `RESUME_V` is a placeholder until 3.137.E.
RESUME_V = 11.8
WALL_LIMIT_S = 4 * 3600.0   # the whole mission, charges and all
CHARGE_STALL_S = 300.0      # no rise of CHARGE_RISE_V in this long: no charger
CHARGE_RISE_V = 0.05
CHARGE_SAMPLE_S = 10.0      # a repeated reading this old is a new sample (3.137)
LEFT_DOCK_M = 0.25
RESUME_MIN_S = 120.0        # less of the limit left on arrival: not worth a charge
MAX_CHARGES = 3
CHARGE_POLL_S = 1.0
CHARGE_PROBE_S = 2.0        # D7f: how often a person's Stop or D-pad is looked for

DOCKED, FAILED, CANCELLED, SKIPPED = "docked", "failed", "cancelled", "skipped"


def wrap_deg(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


def ahead(heading_deg: float) -> tuple:
    h = math.radians(heading_deg)
    return math.sin(h), -math.cos(h)


SAVED_MAP, START = "saved_map", "start"


def dock_from_pose(pose: Optional[dict], source: str = START) -> Optional[dict]:
    """The dock, from the pose at the mission's start: its `dock` (3.156.E)
    when it carries a readable one, else the pose itself as `source`."""
    if not pose or not pose.get("usable"):
        return None
    saved = pose.get("dock")
    if isinstance(saved, dict):
        try:
            d = {"x_m": float(saved["x_m"]), "y_m": float(saved["y_m"]),
                 "theta": float(saved["heading_deg"]), "source": SAVED_MAP}
            if all(math.isfinite(d[k]) for k in ("x_m", "y_m", "theta")):
                return d
        except (KeyError, TypeError, ValueError):
            pass                        # unreadable: the start pose, as before
    try:
        return {"x_m": float(pose["x_m"]), "y_m": float(pose["y_m"]),
                "theta": float(pose["heading_deg"]), "source": source}
    except (KeyError, TypeError, ValueError):
        return None


def staging_point(dock: dict, back_m: float = STAGING_M) -> tuple:
    fx, fy = ahead(dock["theta"])
    return dock["x_m"] - back_m * fx, dock["y_m"] - back_m * fy


def pose_error(dock: dict, pose: dict) -> tuple:
    """(metres, degrees) between a pose and the dock."""
    return (math.hypot(pose["x_m"] - dock["x_m"], pose["y_m"] - dock["y_m"]),
            abs(wrap_deg(pose["heading_deg"] - dock["theta"])))


def clear_on_map(m: dict, x_m: float, y_m: float, radius_m: float = STAGING_CLEAR_M) -> bool:
    """Every map cell within `radius_m` of (x, y) is known free."""
    if not m or not m.get("usable") or not m.get("resolution_m"):
        return False
    cells = _grid(m)
    cx, cy = _cell_of(m, x_m, y_m)
    r = int(math.ceil(radius_m / m["resolution_m"]))
    h, w = cells.shape
    if not (r <= cx < w - r and r <= cy < h - r):
        return False
    return bool((cells[cy - r:cy + r + 1, cx - r:cx + r + 1] == CELL_FREE).all())


def home_path_m(m: dict, dock: dict, x_m: float, y_m: float,
                pass_m: float) -> Optional[float]:
    """The path length from (x, y) to the dock on the map (from the dock's
    side: `reach` keeps where a robot can be), or None if the map does not
    connect them. `pass_m`: the body's pass clearance
    (`frontier.pass_clearance_m` of its footprint, 3.316), kept both to pass
    and to stand."""
    r = reach(m, dock["x_m"], dock["y_m"], clearance_m=pass_m, pass_m=pass_m)
    if not len(r):
        return None
    cx, cy = _cell_of(m, x_m, y_m)
    d = r.dense
    best = math.inf
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            x, y = cx + dx, cy + dy
            if 0 <= x < r.w and 0 <= y < r.h and not math.isnan(d[y, x]):
                best = min(best, d[y, x] + math.hypot(dx, dy))
    return None if best == math.inf else best * m["resolution_m"]


def turn_room_cm(safety) -> Optional[float]:
    """3.228.B: how far the nearest scan return lies beyond the circle the
    chassis' corners sweep in a turn on the spot, in cm (the self box's own
    returns left out). None: no usable scan."""
    from robot.motion import scan_points_cm
    try:
        scan = safety.robot.get_scan() or {}
        # Y8 (3.278): the body's footprint and lidar, the controller's (in
        # the brain, the robot server's `GET /body`), never a constant.
        body = safety.body
    except Exception:  # noqa: BLE001 -- unknown: not judged wedged on a guess
        return None
    if not scan.get("usable"):
        return None
    corner = math.hypot(body.footprint.length_m * 50.0, body.footprint.width_m * 50.0)
    box = getattr(safety, "self_box_cm", None)
    near = None
    try:
        for x, y in scan_points_cm(scan, body.lidar.x_m):
            if box is not None and box[0] <= x <= box[1] and box[2] <= y <= box[3]:
                continue
            d = math.hypot(x, y)
            near = d if near is None or d < near else near
    except Exception:  # noqa: BLE001 -- a malformed scan (review): unknown, never an end
        return None
    return None if near is None else near - corner


def no_turn_room(safety) -> bool:
    """3.228.B: a scan return inside the corner radius plus TURN_MARGIN_CM
    (room for a turn and a drive out to the side). False when unknown."""
    room = turn_room_cm(safety)
    return room is not None and room < TURN_MARGIN_CM


def wedged(safety) -> bool:
    """3.228.B: boxed in, a start nav2 may not plan or turn from. Forward
    under the safety bar AND no room to turn on the spot (`no_turn_room`);
    or (3.418) forward under WEDGED_AHEAD_CM, where a usual FORWARD is
    refused, and under CANNOT_TURN_CM of turn room. Always both, so a wall
    beside the body or a narrow corridor alone is not wedged (review).
    False when either reading is unknown."""
    try:
        f, source = safety.forward_clearance()
        bar = safety.min_distance_cm
    except Exception:  # noqa: BLE001 -- unknown: not wedged on a guess
        return False
    if source in ("ahead_not_observed", "path_not_observed"):
        return False    # bug pass: a blind reading is not a measured wall ahead
    if f is None or f >= max(bar, WEDGED_AHEAD_CM):
        return False
    room = turn_room_cm(safety)
    return room is not None and room < (TURN_MARGIN_CM if f < bar else CANNOT_TURN_CM)


def _asked(is_wedged) -> bool:
    try:
        return is_wedged() is True
    except Exception:  # noqa: BLE001 -- review: an unknown is not wedged, never an end
        return False


class HomeBudget:
    """D3: what the trip home is predicted to cost, and whether the search
    must end now to afford it."""

    def __init__(self, dock: dict, pass_m: Callable[[], float]):
        """`pass_m`: asked for the body's pass clearance when the path home
        is planned (3.316: `MissionRunner._pass_m`, the agent's body). A
        failure plans no path this time: the straight line, as for a lost
        map."""
        self.dock = dock
        self.pass_m = pass_m
        self._pass_warned = False        # 3.316: a failed body read, said once a streak
        self.metres = 0.0
        self.driving_s = 0.0
        self._last = None               # (x, y, t)
        self._samples = []              # distinct (t, v, at_rest) battery samples
        self._path = None               # (L_home, x, y, t)
        self.last = {}
        self._prior_r = 0.0             # 3.156.D: the rate known before a charge

    def observe_pose(self, pose: dict, t: float) -> None:
        if not pose or not pose.get("usable"):
            return
        x, y = pose["x_m"], pose["y_m"]
        if self._last is not None:
            d = math.hypot(x - self._last[0], y - self._last[1])
            if d >= MOVED_M:
                self.metres += d
                # A pause between reads (a cooldown, a pick) is not driving.
                self.driving_s += min(MAX_GAP_S, max(0.0, t - self._last[2]))
        self._last = (x, y, t)

    def observe_battery(self, v: float, t: float, at_rest: Optional[bool] = None) -> None:
        """A distinct sample (3.137's rule: a repeated reading is the board's
        last one again, not a new measurement). `at_rest` (3.225): the robot
        server's word that no wheel turned for 0.5 s before it was read;
        None from a body that does not say. A repeat that arrives at rest is
        still dropped: it is the board's earlier measurement, which may have
        been taken while the wheels turned."""
        if self._samples and self._samples[-1][1] == v:
            return
        self._samples.append((t, float(v), at_rest))

    def v_obs(self) -> float:
        if self.driving_s < EARLY_DRIVE_S:
            return V_EARLY_M_S
        return max(V_FLOOR_M_S, self.metres / self.driving_s)

    @staticmethod
    def _highest(samples):
        """The highest sample, the earliest of equals: a sag only lowers a
        reading, so this is the nearest to the pack's own voltage."""
        return max(samples, key=lambda s: (s[1], -s[0]))

    def _ends(self, pool, now: float):
        """`a`, the highest of `pool`'s first REST_WINDOW_S, and `b`, the
        highest of its last REST_WINDOW_S before `now` (its latest, when none
        is that recent)."""
        t0 = pool[0][0]
        a = self._highest([s for s in pool if s[0] < t0 + REST_WINDOW_S])
        recent = [s for s in pool if s[0] > now - REST_WINDOW_S]
        return a, (self._highest(recent) if recent else pool[-1])

    def _pools(self, t: Optional[float]):
        """3.225: (pools to measure a drain within, `now` for each window).
        A body that reports `at_rest`: the readings at rest, and apart from
        them the readings while moving -- a drain is measured only within
        one kind (rest against rest, loaded against loaded), never across,
        where the sag would read as drain. A body that does not say: every
        reading, its windows ending at the last one (a repeat dropped as the
        same measurement is no new time)."""
        flagged = any(s[2] is not None for s in self._samples)
        if not flagged:
            return [self._samples], (self._samples[-1][0] if self._samples else None)
        now = max(t, self._samples[-1][0]) if t is not None else self._samples[-1][0]
        return ([[s for s in self._samples if s[2] is True],
                 [s for s in self._samples if s[2] is False]], now)

    def drain_v_s(self, t: Optional[float] = None) -> float:
        """V/s between two of one kind's readings (3.225), `a` and `b` of
        `_ends()`, at least DRAIN_SPAN_S apart; of the kinds that have one,
        the rate whose `b` is the more recent. Before any, the rate known
        before the last charge (none: 0). Raw first-to-last read a motor's
        sag as drain (3.140's two first surveys)."""
        if len(self._samples) < 2:
            return self._prior_r
        pools, now = self._pools(t)
        best = None
        for pool in pools:
            if len(pool) < 2:
                continue
            a, b = self._ends(pool, now)
            if b[0] - a[0] < DRAIN_SPAN_S:
                continue
            if best is None or b[0] > best[0]:
                best = (b[0], max(0.0, (a[1] - b[1]) / (b[0] - a[0])))
        return self._prior_r if best is None else best[1]

    def rested_v(self, t: Optional[float] = None) -> Optional[float]:
        """3.225: the pack's voltage at `t`. With readings at rest, the
        latest rested one carried forward by the drain; otherwise (none at
        rest yet, or a body that does not say) the window's highest reading,
        unprojected: projecting a sagged one would read its sag twice, and
        it errs low. None before any sample."""
        if not self._samples:
            return None
        pools, now = self._pools(t)
        rest = pools[0]
        if len(pools) == 2 and rest:
            _, b = self._ends(rest, now)
            return b[1] - self.drain_v_s(t) * max(0.0, now - b[0])
        pool = pools[0] if len(pools) == 1 else pools[1]
        return self._ends(pool, now)[1][1]

    def recharged(self) -> None:
        """3.156.D7g: the charge is not a drain; the rate stands until a new
        span exists. The drive so far and its speed are kept."""
        self._prior_r = self.drain_v_s()
        self._samples = []
        self._last = None
        self._path = None

    def path_m(self, get_map: Callable[[], dict], pose: dict, t: float) -> float:
        x, y = pose["x_m"], pose["y_m"]
        p = self._path
        if p is None or math.hypot(x - p[1], y - p[2]) >= REPLAN_M or t - p[3] >= REPLAN_S:
            L = None
            try:
                m = get_map()
                if m and m.get("usable"):
                    try:
                        pass_m = self.pass_m()
                    except Exception as e:  # noqa: BLE001 -- the straight line, said once
                        if not self._pass_warned:
                            self._pass_warned = True
                            logger.warning("trip home: the body's pass clearance cannot be "
                                           "read (%s); planning on the straight line until "
                                           "it can be", e)
                        raise
                    self._pass_warned = False
                    L = home_path_m(m, self.dock, x, y, pass_m=pass_m)
            except Exception:  # noqa: BLE001 -- a map read lost, the straight line kept
                L = None
            if L is None:
                L = K * math.hypot(x - self.dock["x_m"], y - self.dock["y_m"])
            self._path = p = (L, x, y, t)
        return p[0]

    def t_home(self, L: float) -> float:
        return K * L / self.v_obs() + T_DOCK_S

    def reserve_reason(self, get_map, pose: dict, t: float, left_s: Optional[float],
                       v_now: Optional[float], floor_v: Optional[float],
                       is_wedged: Optional[Callable[[], bool]] = None) -> Optional[str]:
        """Why the search must end now to get home, or None. `is_wedged`
        (3.228.B): asked only when the time left is within ESCAPE_RESERVE_S
        of the trip; wedged, the trip home's escape is counted too."""
        if not pose or not pose.get("usable"):
            return None
        L = self.path_m(get_map, pose, t)
        if math.hypot(pose["x_m"] - self.dock["x_m"], pose["y_m"] - self.dock["y_m"]) < REPLAN_M:
            self.last = {"l_home_m": round(L, 2), "at_dock": True}
            return None     # at the dock: nothing to drive home (a short limit is not a reserve)
        th = self.t_home(L)
        r = self.drain_v_s(t)
        self.last = {"l_home_m": round(L, 2), "t_home_s": round(th, 1),
                     "v_obs_m_s": round(self.v_obs(), 3), "drain_v_s": round(r, 5)}
        if left_s is not None and th > left_s:
            return f"time: {left_s:.0f} s left, the trip home {th:.0f} s ({L:.1f} m)"
        if (left_s is not None and ESCAPE_BACKS > 0 and is_wedged is not None
                and th + ESCAPE_RESERVE_S > left_s and _asked(is_wedged)):
            self.last["escape_s"] = ESCAPE_RESERVE_S
            return (f"time: {left_s:.0f} s left, the trip home {th:.0f} s ({L:.1f} m) "
                    f"plus {ESCAPE_RESERVE_S:.0f} s to back out first (wedged)")
        if v_now is not None and floor_v:
            rested = self.rested_v(t)
            v_now = rested if rested is not None else v_now     # 3.225: not a sagged reading
            at_dock = v_now - K * r * th
            self.last["v_at_dock"] = round(at_dock, 2)
            if at_dock < floor_v + BATTERY_MARGIN_V:
                return (f"battery: {v_now:.2f} V now, {at_dock:.2f} V predicted at the "
                        f"dock (floor {floor_v:g} V + {BATTERY_MARGIN_V:g})")
        return None


class Charge:
    """3.156.D7d: waiting on the dock. `observe()` returns None while
    charging, else (state, reason): `resumed`, `no_charge` or `left_dock`."""

    def __init__(self, dock: dict, resume_v: float, t0: float, stall_s: float = CHARGE_STALL_S):
        self.dock, self.resume_v, self.t0, self.stall_s = dock, resume_v, t0, stall_s
        self.from_v = None
        self.v = None
        self._at = None
        self._anchor_v = None
        self._rose_at = t0
        self.over = 0
        self.holds = 0                  # 3.288.E: a person's holds during this wait

    def held(self, span_s: float) -> None:
        """3.288.E: a person held the robot for `span_s` during the wait. The
        stall clock moves on by it (no rise is looked for under a person's
        hand); the voltage samples stand."""
        self.holds += 1
        self._rose_at += max(0.0, span_s)

    def observe(self, v: Optional[float], pose: Optional[dict], now: float) -> Optional[tuple]:
        if pose and pose.get("usable") and pose_error(self.dock, pose)[0] > LEFT_DOCK_M:
            return "left_dock", f"moved {pose_error(self.dock, pose)[0]:.2f} m from the dock"
        if v is not None and (v != self.v or now - self._at >= CHARGE_SAMPLE_S):
            self.v, self._at = v, now
            if self.from_v is None:
                self.from_v = self._anchor_v = v
            if v >= self._anchor_v + CHARGE_RISE_V:
                self._anchor_v, self._rose_at = v, now
            self.over = self.over + 1 if v >= self.resume_v else 0
            if self.over >= 2:
                return "resumed", f"{v:.2f} V, resume at {self.resume_v:g} V"
        if now - self._rose_at >= self.stall_s:
            return "no_charge", f"no rise of {CHARGE_RISE_V:g} V in {self.stall_s:.0f} s"
        return None


class ReturnTrip:
    """D2/D4: the drive home, one action per `step()`. `step()` returns None
    while under way, else (state, reason). Exceptions from the navigator or a
    verb (a person's Stop, a preemption, the battery's Reserve) propagate to
    the runner, which owns what they mean."""

    def __init__(self, dock: dict, navigator, safety, get_pose: Callable[[], dict],
                 clock: Callable[[], float], wait_s: float = RETURN_WAIT_S,
                 max_s: float = RETURN_MAX_S, idle: Optional[Callable[[float], None]] = None,
                 get_map: Optional[Callable[[], dict]] = None,
                 goal_failed: Optional[Callable[[float], bool]] = None,
                 each_step: Optional[Callable[[], None]] = None):
        # 3.260.L: run at every step of the trip (the brain's floor memory and
        # nav2's marks are kept up by explore's tick, which does not run now).
        self.each_step = each_step
        # 3.260.L: `goal_failed(seconds pressed at a drop's edge)`, called when
        # a goal of the trip fails, before the back-off; True when it dropped
        # the lip marks (a goal nav2 would not take is then asked for again).
        self.goal_failed = goal_failed
        self._drop_run = None           # (seconds, the clock at its last refusal) under this goal
        self.dock, self.nav, self.safety = dock, navigator, safety
        self.get_pose, self.clock = get_pose, clock
        self.wait_s, self.max_s = wait_s, max_s
        self.idle = idle
        self.get_map = get_map
        self._staging_checked = False
        self.t0 = clock()
        self.state = "goal"
        self.target = staging_point(dock)
        self.direct = False             # the staging point refused: a goal to the dock itself
        self.tries = 0                  # goals sent to the current target
        self.goal_sent_at = None
        self.actions = 0
        self.refused = 0
        self.reversals = 0
        self.metres = 0.0
        self._last_xy = None
        self.goal_id = None
        self.log = []
        self.steps = 0                  # approach steps, acting or not (a loop with no verb ends)
        self._last_along = None         # the creep's remaining distance before its last verb
        self._step_m = None             # what that verb closed
        self._moves = []                # 3.172: "back" or "nudge", one a step
        self._nudged = []               # where each creep was made from
        self._holds = 0                 # polls in a row the cancelled goal held a move
        self._wait_from = self.t0       # 3.172: when this wait for nav2 to take a goal began
        self._still = None              # (xy, t) the pose last moved from
        self._veto_anchor = None        # 3.260.J: (x, y, the run's start, still since)
        self._veto_why = None           # set when a `vetoed` run ends a goal
        self._stuck_at = None           # where the current run of stalls began
        self.stuck_rounds = 0
        self.fine = False               # 3.198 D2: the current goal closes the last residual
        self.fine_tries = 0
        self._fine_refused = 0          # refusals of the current correcting goal on an unmoving clock
        self._fine_clock = None
        self._nav_stop_m = None         # how far from its goal nav2 ended the last one
        self._asked_m = None            # what the last creep asked for
        self._quantum_m = None          # a creep's whole move, once one moved more than asked
        self._escape_checked = ESCAPE_BACKS <= 0   # 3.228.B: the start's wedge check, once
        self._escaping = 0              # escape REVERSEs left to try
        self._back_again = False        # 3.410: this back-off is the one repeat
        self._last_result = None        # the last verb's answer
        self._escape_again = False      # 3.410: the escape's one uncounted repeat, spent or not
        self.escapes = 0                # escapes begun (the start's and after unmoved aborts)
        self._goal_from = None          # where the current goal was sent from
        self.holds = 0                  # 3.288.E: a person's holds during the trip
        self.own_cancels = 0            # 3.288.E: own goals cancelled past the approach's wait
        self._act0 = 0                  # `actions` when the current approach began (a hold restarts it)

    def summary(self) -> dict:
        return {"phase": self.state, "actions": self.actions, "reversals": self.reversals,
                "metres": round(self.metres, 2), "elapsed_s": round(self.clock() - self.t0, 1),
                "goal_id": self.goal_id, "direct": self.direct, "fine_goals": self.fine_tries,
                "escapes": self.escapes, "holds": self.holds}

    def _pose(self) -> dict:
        p = self.get_pose() or {}
        if p.get("usable"):
            xy = (p["x_m"], p["y_m"])
            if self._last_xy is not None:
                self.metres += math.hypot(xy[0] - self._last_xy[0], xy[1] - self._last_xy[1])
            self._last_xy = xy
        return p

    def resume(self, held_s: float) -> None:
        """3.288.E: a person held the robot for `held_s` (the runner paused
        the trip: no goal, no verb) and has let go. The person may have
        driven it anywhere, so the trip starts again from here: queued moves
        and the escape dropped, every stall, refusal and approach count
        cleared, and a goal to the current target -- the staging point, or
        the dock once the staging point was given up (`direct`). The hold is
        not the trip's time (`max_s`). The runner has ended the trip's own
        goal, if one was still live."""
        self.holds += 1
        self.t0 += max(0.0, held_s)
        self._last_xy = None            # what the person drove is not the trip's metres (Thermos)
        self.target = (self.dock["x_m"], self.dock["y_m"]) if self.direct else staging_point(self.dock)
        self.state, self.tries, self.fine, self.fine_tries = "goal", 0, False, 0
        self._moves, self._escaping, self._holds = [], 0, 0
        self._back_again = False
        self.refused, self._fine_refused, self._fine_clock = 0, 0, None
        self._still = self._veto_anchor = self._veto_why = self._stuck_at = None
        self.stuck_rounds = 0
        self._last_along = self._asked_m = None
        self._nudged = []
        self.goal_id = self.goal_sent_at = self._goal_from = None
        self.steps, self._act0 = 0, self.actions
        # The start's wedge check is not run again: the goal goes first (a
        # wedged robot's unmoved abort still backs out, `_driving`).
        self._wait_from = self.clock()
        self.log.append(f"a person held the robot {held_s:.1f} s; a goal from here")

    def own_goal_cancelled(self) -> None:
        """3.288.E (review): the trip's own goal held the robot past the
        approach's MAX_HOLDS wait and the runner cancelled it: the wait
        starts again where the trip is (its approach, target and budgets
        kept). `own_cancels` counts them; the runner bounds them."""
        self.own_cancels += 1
        self._holds = 0
        self.log.append("the trip's own goal held the robot past its wait; cancelled")

    def step(self) -> Optional[tuple]:
        if self.clock() - self.t0 > self.max_s:
            return FAILED, f"timeout: not docked in {self.max_s:.0f} s"
        if self.nav is None:
            return SKIPPED, "no_nav2"
        if self.each_step is not None:
            self.each_step()
        if not self._escape_checked and self.state == "goal":
            self._escape_checked = True
            if wedged(self.safety):
                self._begin_escape("wedged at the start")
        if self._escaping > 0 and not self._moves:
            return self._escape_step()
        if self._moves:
            if self._moves.pop(0) == "back":
                self._back_off()
            else:
                self._move("nudge", "FORWARD", speed=NUDGE_SPEED, duration=NUDGE_S)
            return None
        if self.state == "goal":
            return self._goal()
        if self.state == "driving":
            return self._driving()
        return self._approach()

    def _goal(self):
        if not self.direct and not self._staging_checked:
            self._staging_checked = True
            try:
                tight = self.get_map is not None and not clear_on_map(self.get_map(), *self.target)
            except Exception:  # noqa: BLE001 -- no map: the staging point is tried as planned
                tight = False
            if tight:
                self._to_dock("the staging point is tight on the map")
        try:
            reply = self.nav.set_goal(*self.target) or {}
        except Exception as e:  # noqa: BLE001 -- a hold or a lost answer; re-raised below if not
            if type(e).__name__ in _NOT_OURS:
                raise
            reply = {"accepted": False, "reason": f"error: {e}"}
        if reply.get("accepted"):
            self.tries += 1
            self.goal_id = reply.get("goal_id")
            p = self._pose()
            self._goal_from = (p["x_m"], p["y_m"]) if p.get("usable") else None
            self.state, self.goal_sent_at = "driving", self.clock()
            # 3.172: this goal's own stall clock; a refusal before it says nothing of the turns after.
            self._still, self.refused, self._holds, self._wait_from = None, 0, 0, self.clock()
            self._veto_anchor = None    # 3.260.J: a run is judged against this goal only
            self._drop_run = None
            self.log.append(f"goal to ({self.target[0]:.2f}, {self.target[1]:.2f}) accepted")
            return None
        if self.fine:
            # Counted only while the clock stands still: such a clock must not
            # hold the approach forever (a test's, or an idle that never waits).
            now = self.clock()
            self._fine_refused = self._fine_refused + 1 if now == self._fine_clock else 0
            self._fine_clock = now
        if (self.clock() - self._wait_from >= self.wait_s
                or self._fine_refused > self.wait_s / GOAL_RETRY_S):
            if self.fine:
                # The trip home ran: the judge decides on the pose as it is
                # (docked if within the tolerance), the correcting goals spent.
                self.log.append(f"correcting goal not taken in {self.wait_s:.0f} s "
                                f"({reply.get('reason')})")
                self.fine, self.fine_tries, self.state = False, FINE_TRIES, "final"
                return None
            if self.goal_failed is not None and self.goal_failed(0.0):
                self.log.append("goal not taken; the lip marks dropped, asking again")
                self._wait_from = self.clock()
                return None
            return SKIPPED, f"no_nav2: goal not taken in {self.wait_s:.0f} s ({reply.get('reason')})"
        if self.idle is not None:
            self.idle(GOAL_RETRY_S)
        return None

    def _driving(self):
        pose = self._pose()             # metres home are counted on nav2's leg too (C4)
        reply = self.nav.get_goal() or {}
        goal = reply.get("goal") or {}
        st = goal.get("state")
        if st in ("pending", "active", None) and goal:
            # 3.260.J: the server's `vetoed` first; `_stalled`'s STUCK_S backs it.
            # Not under a correcting goal: it closes 5-20 cm beside the dock,
            # where a pivot under clamped forward moves is its work, not a
            # wedge, and J's data has no such goal (review).
            self._note_drop_run(reply.get("vetoed"))
            vetoed = not self.fine and self._vetoed_stall(pose, reply.get("vetoed"))
            if vetoed or self._stalled(pose):
                if self.fine:
                    # No back-off beside the dock: the goal is given up, the judge decides.
                    try:
                        self.nav.cancel_goal()
                    except Exception as e:  # noqa: BLE001 -- the judge runs regardless
                        if type(e).__name__ in _NOT_OURS:
                            raise
                    self.log.append("correcting goal stalled")
                    self.fine, self.state = False, "final"
                    return None
                self._tell_failed()
                return self._unstick(pose)
            if self.idle is not None:
                self.idle(POLL_S)
            return None
        fine, self.fine = self.fine, False
        if st == "succeeded":
            end = self._pose()          # read after the goal's state: where nav2 ended it
            if end.get("usable") and not fine:      # a trip goal's: nav2's own stop error
                self._nav_stop_m = math.hypot(end["x_m"] - self.target[0], end["y_m"] - self.target[1])
            # 3.198: after the correcting goal, the dock's heading and the judge.
            self.state = "final" if fine else "turn"
            return None
        if fine:
            # Not a trip to recover (no back-off beside the dock): the judge decides.
            self.log.append(f"correcting goal {st or 'lost'}")
            self.state = "final"
            return None
        # aborted, canceled or gone: back off (the runner's 3.31 move, as
        # nav2's own recovery would) and try again; the staging point twice,
        # then the dock itself twice.
        self._tell_failed()
        if self.tries >= GOAL_TRIES:
            if self.direct:
                return FAILED, f"nav2_{st or 'lost'}"
            self._to_dock(f"staging goal {st}")
        else:
            self.log.append(f"goal {st}; backing off and trying again")
            self.state = "goal"
        if self._unmoved(pose) and wedged(self.safety):
            # 3.228.B: the goal never got the robot going and it is wedged:
            # back out (the escape) rather than one short back-off.
            self._begin_escape(f"goal {st} with the robot unmoved")
            return None
        self._back_off()
        return None

    def _note_drop_run(self, v) -> None:
        """3.260.L: the live goal's latest run of `drop_edge` refusals, counted
        from no earlier than its send (a terminal reply carries no `vetoed`)."""
        if self.goal_failed is None or not isinstance(v, dict) or v.get("source") != "drop_edge":
            return
        try:
            for_s, age_s = float(v["for_s"]), float(v.get("age_s") or 0.0)
        except (KeyError, TypeError, ValueError):
            return
        last = self.clock() - age_s
        for_s = min(for_s, last - self.goal_sent_at)
        if math.isfinite(for_s) and for_s > 0:
            self._drop_run = (for_s, last)

    def _tell_failed(self) -> None:
        if self.goal_failed is None:
            return
        run, self._drop_run = self._drop_run, None
        fresh = run is not None and self.clock() - run[1] <= DROP_RECENT_S
        if self.goal_failed(run[0] if fresh else 0.0):
            # The marks may have failed it: this try is not counted (once a trip).
            self.tries, self.stuck_rounds = max(0, self.tries - 1), max(0, self.stuck_rounds - 1)
            self.log.append("the lip marks dropped")

    def _unmoved(self, pose: dict) -> bool:
        if ESCAPE_BACKS <= 0 or self._goal_from is None or not pose.get("usable"):
            return False
        return math.hypot(pose["x_m"] - self._goal_from[0],
                          pose["y_m"] - self._goal_from[1]) < UNMOVED_M

    def _begin_escape(self, why: str) -> None:
        self.escapes += 1
        self._escaping, self._escape_again = ESCAPE_BACKS, True
        self.log.append(f"{why}; backing out before the goal")

    def _escape_step(self) -> None:
        """One REVERSE of the escape, while the robot stays wedged. Ends at
        the first refusal (the server's retrace track used up, or something
        astern) or once the robot is free; the goal follows either way."""
        if not no_turn_room(self.safety):
            self._escaping = 0
            self.log.append("free to turn: on to the goal")
            return None
        from robot.interface import only_lined_up
        before, self._last_result = self.refused, None
        if not self._move("escape", "REVERSE", speed=NUDGE_SPEED, duration=ESCAPE_BACK_S):
            # Held by the mission's own cancelled goal: `_move` queued it by
            # name; the escape's count retries it instead, MAX_HOLDS polls at most.
            self._moves = [m for m in self._moves if m != "escape"]
            if self._holds > MAX_HOLDS:
                self._escaping = self._holds = 0     # review: the next move waits afresh
            return None
        self.reversals += 1
        if self.refused > before:
            first = self._escaping == ESCAPE_BACKS
            self._escaping = 0
            self.log.append("escape REVERSE refused: on to the goal from here")
            if first and NUDGE_S > 0 and self._ahead_under_bar() and self._nudge_here():
                # Bug pass: as `_back_off`'s refusal, one bounded creep forward
                # (once per place) before the goal is sent again. 3.418 (review):
                # not with more ahead than the safety bar. Up to 3 cm of room it
                # is a wiggle; at 5-20 cm it drives on into the dead end.
                self._moves.append("nudge")
        elif self._escape_again and only_lined_up(self._last_result, ESCAPE_SHORT_M):
            # 3.410: once per escape the back-out is asked for again.
            self._escape_again = False
            self.log.append("escape REVERSE ran out of time lining up: again")
        else:
            self._escaping -= 1
        return None

    def _ahead_under_bar(self) -> bool:
        try:
            f, _ = self.safety.forward_clearance()
            return f is not None and f < self.safety.min_distance_cm
        except Exception:  # noqa: BLE001 -- unknown: no creep forward on a guess
            return False

    def _back_off(self) -> None:
        from robot.interface import only_lined_up
        before, self._last_result = self.refused, None
        if not self._move("back", "REVERSE", speed=CREEP_SPEED, duration=BACK_OFF_S):
            return
        self.reversals += 1
        again, self._back_again = self._back_again, False
        if not again and only_lined_up(self._last_result, ESCAPE_SHORT_M):
            self._back_again = True         # 3.410: once more, before the goal
            self._moves.insert(0, "back")
            return
        if NUDGE_S > 0 and self.refused > before and self._nudge_here():
            self._moves.append("nudge")

    def _move(self, name: str, action: str, **kw) -> bool:
        """False when the mission's own just-cancelled goal still holds the
        robot: that is a wait (`is_own_goal_refusal`, as explore's `_verb`), not a
        person's preemption and not a refusal; the move is queued again, for a while."""
        from brain.explore import is_own_goal_refusal
        from robot.interface import Preempted
        # After a verb the brain holds the robot until it lapses, so nav2's
        # next goal can come back `preempted`: that wait starts here (A6, live).
        self._wait_from = self.clock()
        try:
            self._act(action, **kw)
        except Preempted as e:
            if not is_own_goal_refusal(e):
                raise
            self.actions -= 1
            self._holds += 1
            if self._holds <= MAX_HOLDS:
                self._moves.insert(0, name)
                if self.idle is not None:
                    self.idle(POLL_S)
            return False
        self._holds = 0
        return True

    def _nudge_here(self) -> bool:
        """One creep per place: repeated, it would walk the robot on into
        the far end of the gap (brain/explore.py's `_nudge_here`)."""
        p = self._pose()
        if not p.get("usable"):
            return False
        xy = (p["x_m"], p["y_m"])
        if any(math.hypot(xy[0] - x, xy[1] - y) < STUCK_PLACE_M for x, y in self._nudged):
            return False
        self._nudged.append(xy)
        return True

    def _stalled(self, pose: dict) -> bool:
        """3.172 F2: nav2 has held a goal for STUCK_S with the robot not
        going anywhere. Translation only: a pivot that swings and is refused
        (3.158.B's trap) looks busy."""
        if STUCK_S <= 0 or not pose.get("usable"):
            self._still = None
            return False
        xy, now = (pose["x_m"], pose["y_m"]), self.clock()
        if self._still is None or math.hypot(xy[0] - self._still[0][0], xy[1] - self._still[0][1]) > STUCK_M:
            self._still = (xy, now)
            return False
        return now - self._still[1] >= STUCK_S

    def _vetoed_stall(self, pose: dict, v) -> bool:
        """3.260.J: the robot server reports a run of refused nav2 twists
        (`vetoed`) at least VETO_STALL_S long, counted from no earlier than
        this goal's send, and the robot has made under STUCK_M since the run
        began or it last moved: explore's `_vetoed_stall` (3.245), on this
        trip's own clock and STUCK_M. A run whose start moved by more than
        VETO_RESTART_S is a new one; no run, a run under VETO_STALL_S, an
        unusable pose or an unreadable `for_s` decides nothing (`_stalled`
        still runs)."""
        try:
            for_s = float(v["for_s"]) if isinstance(v, dict) else None
            age_s = float(v.get("age_s") or 0.0) if isinstance(v, dict) else 0.0
        except (AttributeError, KeyError, TypeError, ValueError):
            for_s = None
        if (for_s is None or not math.isfinite(for_s) or not math.isfinite(age_s)
                or not pose.get("usable")):
            self._veto_anchor = None
            return False
        now = self.clock()
        start = now - age_s - for_s
        a = self._veto_anchor
        if a is None or abs(a[2] - start) > VETO_RESTART_S:
            sent = self.goal_sent_at if self.goal_sent_at is not None else start
            a = self._veto_anchor = (pose["x_m"], pose["y_m"], start, max(start, sent))
        if math.hypot(pose["x_m"] - a[0], pose["y_m"] - a[1]) >= STUCK_M:
            self._veto_anchor = (pose["x_m"], pose["y_m"], a[2], now)    # it moved: from here
            return False
        if for_s < VETO_STALL_S or now - a[3] < VETO_STALL_S:
            return False
        self._veto_why = f"refused {for_s:.1f} s ({v.get('source') or 'safety'})"
        return True

    def _unstick(self, pose: dict) -> Optional[tuple]:
        """Give up the goal and shift the robot, or end the return."""
        xy = (pose["x_m"], pose["y_m"])
        if (self._stuck_at is None
                or math.hypot(xy[0] - self._stuck_at[0], xy[1] - self._stuck_at[1]) > STUCK_PLACE_M):
            self._stuck_at, self.stuck_rounds = xy, 0
        self.stuck_rounds += 1
        why = self._veto_why
        self._veto_why = None
        if self.stuck_rounds > STUCK_ROUNDS:
            last = f" (the last: vetoed, {why})" if why else ""
            return FAILED, f"no_motion: still stalled at one place after {STUCK_ROUNDS} shifts{last}"
        try:
            self.nav.cancel_goal()
        except Exception as e:  # noqa: BLE001 -- the back-off is refused while it holds; the next round retries
            if type(e).__name__ in _NOT_OURS:
                raise
        held = f"vetoed: {why}" if why else f"stalled {STUCK_S:.0f} s"
        self.log.append(f"{held} at ({xy[0]:.2f}, {xy[1]:.2f}); shifting and trying again")
        self.state, self.tries, self._still, self._veto_anchor = "goal", 0, None, None
        self._back_off()
        return None

    def _to_dock(self, why: str) -> None:
        self.direct, self.tries, self.refused, self.fine = True, 0, 0, False
        self._wait_from = self.clock()  # the turns before it can outlast the wait
        self.target, self.state = (self.dock["x_m"], self.dock["y_m"]), "goal"
        self.log.append(f"{why}; a goal to the dock itself")

    def _act(self, action: str, **kw) -> None:
        from robot.motion import SafetyViolation
        self.actions += 1
        try:
            self._last_result = self.safety.check_and_execute(action, **kw)
            self.refused = 0
        except SafetyViolation as e:
            self.refused += 1
            self.log.append(f"{action} refused: {e}")

    def _turn_to(self, pose: dict, bearing: float) -> bool:
        """One turn toward `bearing`; False when already within tolerance."""
        d = wrap_deg(bearing - pose["heading_deg"])
        if abs(d) <= TURN_TOL_DEG:
            return False
        self._act("RIGHT" if d > 0 else "LEFT", angle=max(1, int(round(abs(d)))))
        return True

    def _approach(self):
        """Thermos 3: a verb refused because the mission's own goal (just
        cancelled or ended) still holds the robot is a wait, as `_move`'s:
        at most MAX_HOLDS polls, not counted as an action."""
        from brain.explore import is_own_goal_refusal
        from robot.interface import Preempted
        try:
            out = self._approach_step()
        except Preempted as e:
            if not is_own_goal_refusal(e) or self._holds >= MAX_HOLDS:
                raise
            self.actions -= 1
            self._holds += 1
            if self.idle is not None:
                self.idle(POLL_S)
            return None
        self._holds = 0
        return out

    def _approach_step(self):
        self.steps += 1
        if self.actions - self._act0 >= MAX_ACTIONS or self.steps >= 3 * MAX_ACTIONS:
            return FAILED, "not_aligned"
        if self.refused >= MAX_REFUSED:
            if not self.direct:
                # The staging point is too tight to turn in (the pivot guard
                # refused): nav2 goals to the dock itself, where the robot
                # started and so has turned before, then the final turn there.
                self._to_dock("turns refused at the staging point")
                return None
            return FAILED, "vetoed"
        pose = self._pose()
        if not pose.get("usable"):
            return FAILED, "no_pose"
        dx, dy = self.dock["x_m"] - pose["x_m"], self.dock["y_m"] - pose["y_m"]
        dist = math.hypot(dx, dy)
        if self.state == "turn":
            # Face the dock (its bearing from here; its heading once close).
            bearing = (math.degrees(math.atan2(dx, -dy)) % 360.0
                       if dist > CREEP_TOL_M + 0.02 else self.dock["theta"])
            if not self._turn_to(pose, bearing):
                self.state = "creep" if dist > CREEP_TOL_M else "final"
            return None
        if self.state == "creep":
            fx, fy = ahead(pose["heading_deg"])
            along = dx * fx + dy * fy
            if self._last_along is not None:
                moved = abs(self._last_along - along)
                self._step_m = moved or self._step_m
                if self._asked_m is not None and moved > self._asked_m + QUANTUM_EXCESS_M:
                    self._quantum_m = moved             # 3.198: moves come whole
            self._asked_m = None
            if (dist <= CREEP_TOL_M or (abs(along) <= CREEP_TOL_M and dist <= DOCK_TOL_M)
                    or (self._step_m and abs(along) < 0.5 * self._step_m)):
                # Close enough, or the next verb would overshoot by more than
                # it closes (a body whose verbs move in steps, as the sim's).
                self.state = "final"
                self._last_along = None
                return None
            off = abs(wrap_deg(math.degrees(math.atan2(dx, -dy)) - pose["heading_deg"]))
            if along > 0 and off > 15.0 and dist > DOCK_TOL_M:
                self.state = "turn"
                return None
            from robot.motion import verb_speed_m_s
            v = verb_speed_m_s(CREEP_SPEED, self.safety.body.verbs.step_m)
            dur = round(min(CREEP_VERB_MAX_S, abs(along) / v), 2)
            self._last_along = along
            before = self.refused
            if along > 0:
                self._act("FORWARD", speed=CREEP_SPEED, duration=dur)
            else:
                self.reversals += 1
                self._act("REVERSE", speed=CREEP_SPEED, duration=dur)
            # Judged at the next creep only, and only for a creep that ran.
            self._asked_m = v * dur if self.refused == before else None
            return None
        # final: the dock's heading, then judge.
        if self._turn_to(pose, self.dock["theta"]):
            return None
        m, deg = pose_error(self.dock, pose)
        # Whole moves seen, and the residual under half the last one (a move
        # cut short or doubled is still the size the next one may take).
        whole = bool(self._quantum_m) and bool(self._step_m) and dist < 0.5 * self._step_m
        if whole and m > FINE_ABOVE_M and self.fine_tries < FINE_TRIES:
            # 3.198 D2: under whole moves the creep cannot close this; nav2 can.
            return self._fine(pose, dist, m, deg)
        if m <= DOCK_TOL_M and deg <= DOCK_TOL_DEG:
            return DOCKED, f"{m:.3f} m, {deg:.1f} deg from the dock"
        if dist > DOCK_TOL_M:
            if self._step_m and dist < 0.5 * self._step_m:
                # 3.198 D1: the creep's guard would skip the move (it would
                # overshoot by more than it closes), so turning back to the
                # dock only pivots at one place: c-1's 40 verbs.
                if whole:
                    return self._fine(pose, dist, m, deg)   # D2, and once spent, the end
                # Moves that come as asked: the step was the last creep's
                # size, not the body's; forget it and creep what is left.
                self._step_m = None
            self.state = "turn"
            return None
        return FAILED, f"not_aligned: {m:.3f} m, {deg:.1f} deg"

    def _error(self) -> str:
        p = self.get_pose() or {}
        if not p.get("usable"):
            return "no pose"
        m, deg = pose_error(self.dock, p)
        return f"{m:.3f} m, {deg:.1f} deg"

    def _fine(self, pose: dict, dist: float, m: float, deg: float) -> Optional[tuple]:
        """3.198 D2: one nav2 goal past the dock, on the line from the robot
        through it, by how short of its last goal nav2 stopped: its goal
        checker then ends the goal on the dock. A nav2 goal like the trip's
        own (arbitrated, refused while the brain's last verb holds the robot,
        retried), never a motion of its own."""
        if self.fine_tries >= FINE_TRIES:
            return FAILED, f"not_aligned: {m:.3f} m, {deg:.1f} deg"
        self.fine_tries += 1
        aim = min(max(self._nav_stop_m or 0.0, 0.0), FINE_AIM_MAX_M)
        ux, uy = (self.dock["x_m"] - pose["x_m"]) / dist, (self.dock["y_m"] - pose["y_m"]) / dist
        self.target = (self.dock["x_m"] + aim * ux, self.dock["y_m"] + aim * uy)
        self.fine, self.tries, self.state, self._fine_refused = True, 0, "goal", 0
        self._wait_from, self._still, self._last_along = self.clock(), None, None
        self.log.append(f"{m:.3f} m off, under one move: a goal {aim:.3f} m past the dock "
                        f"({self.fine_tries} of {FINE_TRIES})")
        return None
