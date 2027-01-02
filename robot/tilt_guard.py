# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/tilt_guard.py -- 3.247: the IMU stops and backs away when the nose
dips over an edge.

The Rover has no cliff sensor, the depth camera's drop guard (3.159) is
blind on glossy floors in daylight, and a stairs zone (3.243) needs a known
pose. This is the last line: the chassis' own attitude
(`RobotInterface.get_attitude()`, from the motor board's IMU). When the front
wheels go over an edge the nose dips, while the middle wheels are still on
the floor.

**The dip** is how far a leading corner wheel sits below where it sat on
level floor: half the wheelbase times the sine of the pitch below the
baseline, plus half the track times the sine of the roll off it (a slanted
approach drops one corner first). Forward and turning, the front's dip
counts; reversing, the rear's.

**The baseline** is a slow average of the attitude (`BASELINE_TAU_S`),
updated only while the reading is close to it and nearly still: it follows
a ramp and freezes during an event.

**A trip** (`TRIP_DROP_M`): every motion is refused at once, in every vet,
and the robot server backs the robot away by itself (`backoff_command()`):
straight away from the dip, at `BACKOFF_M_S`, for `backoff_m`, vetted like
any move. Then it holds: nothing moves until a person clears it on the twin
(`clear()`). Not cleared by itself when level: the lidar does not see the
edge and neither does the brain, so an auto-clear would let autonomy drive
back into the same edge. The back-off is not judged on the attitude: a
chassis coming back level rebounds past it, which reads as the far end
dipping. It retraces ground the wheels just crossed, and the reverse vet
(the lidar astern, or 3.224's retrace track) still applies.

**Braking** (3.276). Stopping hard dips the nose on the springs and in
the estimator (it takes the wheels' acceleration off the accelerometer over
0.25 s, clamped); stopping a reverse dips the tail. On the Rover's flat
floors that read 0.6-0.9 cm. So for `BRAKE_HOLD_S` after the applied wheel
command changes, the end that change dips (a drop in the signed forward
speed: the front; a rise: the rear) may dip further before it trips, in
proportion to the change (`BRAKE_ALLOW_M_PER_M_S`, at most
`BRAKE_ALLOW_MAX_M`), and only for `BRAKE_TRAVEL_M` driven since: a
slowdown or a resume that keeps driving gets it for a few centimetres. An
end with no speed change of `BRAKE_MIN_CHANGE_M_S` or more in the window,
as at a real edge met at a steady speed, trips exactly as before. A
command that speeds back up toward the dipped end (a resume after a stop)
is judged without the allowance (`confirm()`, asked by
`SafetyController.vet_wheel_velocity()` after every clamp; 3.276.C).

**Unusable** (M3). A body with no IMU: the guard is off and says `no_imu`.
An IMU that has reported and stops: straight moves are refused
(`tilt_unusable`), turns are not -- as for a blind lidar.

**Dead** (3.461). An IMU can die while its frames still come (`dead` in the
attitude, `robot/attitude.py`'s `ImuAlive`). Its angle is judged all the same,
so what it still feels trips as before, on a turn too. Then straight moves are
refused as above, and there is no braking allowance: the stop that the refusal
makes would earn one and raise the trip just then.

**Record mode** (3.331.G, the user 2026-12-04: "Record below 2 cm hard
limit"), for the attended edge runs only. A second threshold,
`HARD_DROP_M` (2.0 cm). A read that would trip as above but whose dipped
end is under it is a **would-be trip**: logged and counted
(`would_trips`, `last_would_trip`), not acted on -- no refusal, no
back-off, no hold. A dip at or over the hard limit trips exactly as
above. An end counts once until its dip falls back under `trip_drop_m`.
Set only at the robot server's start (`record_at_start()`: the
`ROBOT_TILT_RECORD` key with its one-shot token, `mode: hardware`, the
IMU's axes measured, the OAK-D drop guard armed); never in config, never by a route; off by default.

**What it cannot do** (3.247's numbers): a chassis whose centre of mass is
behind the middle axle stays level on its middle and rear wheels until the
middle axle reaches the edge, and a 2 cm door threshold dips the nose as far
as an edge does before the centre of mass gets there. So this is a
last-ditch guard for slow speeds, not a cliff sensor.

Pure Python. The robot server builds one and hands it to its controllers
(`SafetyController.tilt`); a controller with none (the brain's, a test's)
has no tilt veto. It imports nothing of the robot server.
"""

from __future__ import annotations

import itertools
import json
import logging
import math
import os
import secrets
import threading
import time
from collections import deque
from typing import Optional

from robot import attitude

logger = logging.getLogger(__name__)

# The geometry is the body description's: the half-track `drive.diff.track_m
# / 2` (Y8, 3.278; it was HALF_TRACK_M = 0.086) and the front and rear axles'
# x, `drive.diff.axle_x_m` (3.312; it was HALF_BASE_M = 0.171 / 2, the
# Rover's axles at +/-0.0855).
# A trip: a leading corner wheel this far below level -- 3.247.A's
# amendment 1, chosen from the sim's trade-off before the bar run: low
# enough to catch a straight edge at 0.05 m/s on every body but the stiff
# one, at the cost of stopping on most door thresholds and doormats (a
# person present clears it with one tap). No climb exemption: it let a
# threshold just before an edge through.
TRIP_DROP_M = 0.006
# 3.276: the braking allowance. An end's trip is raised by this much per
# m/s the applied command changed in the dipping sense within BRAKE_HOLD_S
# (the sim's braking dip: ~3 cm per m/s, back at the noise floor by 0.5 s),
# at most BRAKE_ALLOW_MAX_M (so never above 1.5 cm), and only while the
# wheels have been DRIVEN at most BRAKE_TRAVEL_M since the change (either
# wheel's travel, so a pivot counts; ticks under a zero command do not, so
# coasting to a halt does not use it up). A change under BRAKE_MIN_CHANGE_M_S
# is a command's jitter, not a brake: no allowance.
BRAKE_HOLD_S = 1.0
BRAKE_ALLOW_M_PER_M_S = 0.03
BRAKE_ALLOW_MAX_M = 0.009
BRAKE_TRAVEL_M = 0.02                  # amendment 2: was 4 cm
BRAKE_MIN_CHANGE_M_S = 0.05
# A change counts only from a sample after which the command never moved
# back past the speed now by more than this (3.276 amendment 2): a stop
# then a resume gets no allowance once the resume starts.
BRAKE_BACK_TOL_M_S = 0.02
# The level baseline.
BASELINE_TAU_S = 5.0
BASELINE_FOLLOW_DEG = 1.0      # updated only within this of it...
BASELINE_STILL_DPS = 5.0       # ...and turning slower than this
# The back-off: past the farther axle's distance from the centre (half the
# wheelbase on a symmetric body), so the axle that dipped is back on the floor,
# plus BACKOFF_MARGIN_M, up to the centimetre (`backoff_m()`: the Rover's
# 0.0855 + 0.06 -> 0.15 m; 3.316, it was the constant BACKOFF_M), at a crawl.
BACKOFF_MARGIN_M = 0.06
BACKOFF_M_S = 0.05
BACKOFF_TOL_M = 0.01           # held this close: the chain's lag carries ~0.5 cm more
# A back-off that has not finished in this long (the reverse vet refused it:
# a wall astern, a blind rear) holds where it stands.
BACKOFF_MAX_S = 8.0
# A body that has gone this long without a usable attitude after having
# one is `tilt_unusable` (a few frames: one missed frame is not blindness).
UNUSABLE_AFTER_S = 0.3

# 3.331.G: record mode's hard limit. Under it a dip that would trip is a
# would-be trip (logged, counted, not acted on); at or over it the guard
# trips as without record mode. Above the most the braking allowance can
# raise the trip (TRIP_DROP_M + BRAKE_ALLOW_MAX_M, 1.5 cm), so at the hard
# limit every trip is the one without record mode.
HARD_DROP_M = 0.020
# An end's would-be trip is counted again only once its dip has fallen under
# this fraction of the trip (review: a dip wobbling about the trip on shag
# would count each wobble).
REARM_FRACTION = 0.5
# Record mode is suspended at once when its drop-guard gate fails, and
# resumes only after the gate has answered yes this long without a break
# (review: a camera flapping about its 0.5 s staleness flapped the mode).
RECORD_RESUME_S = 1.0
RESUME_WAIT = "waiting 1 s after the drop guard came back"
# Record mode's start key and its one-shot token (`record_at_start()`).
RECORD_KEY = "ROBOT_TILT_RECORD"
RECORD_TOKEN_PATH = "~/.picar-tilt-record"

OFF, WATCHING, BACKING, HOLDING = "no_imu", "watching", "backing", "holding"


def drop_guard_armed(robot) -> tuple:
    """3.331.G (the orchestrator's review): (armed, why not) for record
    mode at run time -- the body's depth driver present, its drop block
    "on" and its frames fresh, read from `depth_status()` (in memory, no
    I/O). Anything else, a raise included, is not armed: record mode is
    suspended and the guard trips as without it."""
    try:
        get = getattr(robot, "depth_status", None)
        st = get() if callable(get) else None
    except Exception:  # noqa: BLE001 -- a failing driver is no drop guard
        return False, "depth status failed"
    if not isinstance(st, dict):
        return False, "no depth driver"
    if st.get("drop") != "on":
        return False, f"drop guard {st.get('drop')!r}"
    if st.get("fresh") is not True:
        return False, "depth stale"
    return True, None


def record_at_start(mode: str, environ=None, token_path: Optional[str] = None) -> tuple:
    """3.331.G: (record, refused) for a robot server starting now. Record
    mode only when `RECORD_KEY` is set (by `test_day board --tilt-record`
    in the `/run` drop-in), its value matches the one-shot token file
    `test_day` wrote beside it, the body is `mode: hardware`, the OAK-D
    drop guard is armed (`ROBOT_DEPTH=oakd` in the environment, as test_day
    sends it -- stricter than the factory, which also reads the yaml -- and
    `ROBOT_DEPTH_DROP` unset or on), and the IMU's axes are measured
    (3.247.B). The token file is removed on every read
    with the key set, so a restart of the server with the same drop-in
    comes back with the guard as without record mode: record mode ends on
    any restart, a reboot (the drop-in is in /run) and putback. `refused`:
    why a set key was not honoured, else None. Unset: (False, None) and the
    token file is not touched."""
    if environ is None:
        # Literal names, so tools/env_registry.py sees both reads (review).
        token = os.environ.get("ROBOT_TILT_RECORD", "").strip()
        drop = os.environ.get("ROBOT_DEPTH_DROP", "")
        depth = os.environ.get("ROBOT_DEPTH", "")
    else:
        token = (environ.get(RECORD_KEY) or "").strip()
        drop = environ.get("ROBOT_DEPTH_DROP") or ""
        depth = environ.get("ROBOT_DEPTH") or ""
    if not token:
        return False, None
    path = os.path.expanduser(token_path or RECORD_TOKEN_PATH)
    held = None
    try:
        with open(path) as f:
            held = f.read().strip()
    except OSError:
        pass
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        return False, f"{RECORD_KEY}: its token {path} could not be removed ({e}); not recording"
    if mode != "hardware":
        return False, f"{RECORD_KEY}: honoured in mode hardware only (this is {mode!r})"
    # The user, 2026-12-04: "Require the drop guard" -- record mode protects
    # nothing at a drop, so the OAK-D's drop block must be armed: its driver
    # on (env, as test_day sends it) and its block "on" (unset is on, as
    # robot/factory.py reads it; "off" and 3.249's weaker "evidence" refused).
    if depth != "oakd" or (drop.strip().lower() or "on") != "on":    # depth as the factory
        return False, (f"{RECORD_KEY}: needs the drop guard armed (ROBOT_DEPTH=oakd, "
                       f"ROBOT_DEPTH_DROP on, in the environment; this start has ROBOT_DEPTH={depth!r}, "
                       f"ROBOT_DEPTH_DROP={drop.strip() or 'on'!r})")
    if not attitude.IMU_AXES_MEASURED:
        return False, f"{RECORD_KEY}: the IMU's axes are not measured (3.247.B)"
    if not held:
        return False, (f"{RECORD_KEY}: no token at {path} (spent by an earlier start: "
                       "record mode ends on a restart; set it again with test_day)")
    if not secrets.compare_digest(held.encode(), token.encode()):   # bytes: never raises
        return False, f"{RECORD_KEY}: the token at {path} does not match the key"
    return True, None


def half_track_m(body) -> float:
    """Half the body's track (`drive.diff.track_m`), metres."""
    return body.drive.diff.track_m / 2


def axles_x_m(body) -> tuple:
    """(front, rear) axle x of the body (`drive.diff.axle_x_m`), metres
    ahead of the rotation centre (the rear's is negative)."""
    return body.drive.diff.front_axle_x_m, body.drive.diff.rear_axle_x_m


def backoff_m(body) -> float:
    """3.316: how far the back-off drives -- the farther axle's distance from
    the centre (`axles_x_m()`) plus BACKOFF_MARGIN_M, up to the centimetre
    (rounded to a micrometre first). The Rover's: 0.15 m."""
    front, rear = axles_x_m(body)
    return math.ceil(round((max(front, -rear) + BACKOFF_MARGIN_M) * 100.0, 6)) / 100.0


def dips(pitch_dev_deg: float, roll_dev_deg: float, half_track: float, axles: tuple) -> tuple:
    """(front, rear) corner-wheel drop below level, metres, for an attitude
    this far off the baseline (pitch nose up, roll left up positive), on a
    body whose wheels sit `half_track` either side (`half_track_m()`) on
    front and rear axles at `axles` = (front x, rear x) (`axles_x_m()`). An
    axle at x drops by -x sin(pitch) (3.312: the Rover's +/-0.0855 give
    exactly what HALF_BASE_M did)."""
    side = half_track * abs(math.sin(math.radians(roll_dev_deg)))
    s = math.sin(math.radians(pitch_dev_deg))
    front_x, rear_x = axles
    return -(front_x * s) + side, -(rear_x * s) + side


def _dead_now(att: dict, kept: Optional[str]) -> Optional[str]:
    """3.461: why the IMU is dead, after the body answered `att`. Only a
    usable answer that says nothing of a death takes one back: a read that
    failed or is unusable never does."""
    return att.get("dead") or (None if att.get("usable") is True else kept)


class TiltGuard:
    """The attitude veto. One per robot server, shared by its controllers;
    the wheel loop and a verb read it from two threads, so every read and
    write holds `_lock`."""

    def __init__(self, robot, trip_drop_m: float = TRIP_DROP_M, clock=None, record: bool = False,
                 record_gate=None):
        self.robot = robot
        from robot.body import description_of
        body = description_of(robot)
        self.half_track_m = half_track_m(body)      # Y8: the body's
        self.axles_x_m = axles_x_m(body)            # 3.312: the body's
        self.backoff_m = backoff_m(body)            # 3.316: the body's
        self.trip_drop_m = float(trip_drop_m)
        self._clock = clock or getattr(robot, "sim_clock", None) or time.monotonic
        self._lock = threading.Lock()
        self.state = OFF
        self.base_pitch: Optional[float] = None
        self.base_roll: Optional[float] = None
        self._base_at: Optional[float] = None
        self._last_usable_at: Optional[float] = None
        self.front_drop = 0.0
        self.rear_drop = 0.0
        self.trips = 0
        self.clears = 0
        self.last_trip: Optional[dict] = None
        self._away = 0                     # back-off direction: +1 forward, -1 reverse
        self._trip_travel: Optional[float] = None
        self._trip_at = 0.0
        self._backed_m = 0.0
        self._speeds: deque = deque()      # 3.276: (t, applied forward m/s, driven m)
        self._last_wheels = None           # (t, left rad, right rad, commanded?, radius)
        self._driven_m = 0.0
        self.front_allow = 0.0
        self.rear_allow = 0.0
        self._last_att: Optional[tuple] = None   # (pitch, roll) of the last usable read
        self._dead: Optional[str] = None         # 3.461: why the IMU is dead, by the last read
        # 3.331.G: record mode (`record_at_start()`); off, none of it acts.
        self.record = bool(record)
        self.hard_drop_m = HARD_DROP_M
        self.would_trips = 0
        self.last_would_trip: Optional[dict] = None
        self.record_refused: Optional[str] = None   # the server's, when a set key was refused
        self._log_lines: list = []         # trip lines, written after `_lock` is released
        self._would = {"front": False, "rear": False}   # an end counted, until its dip falls
        # Record mode applies only while `record_gate()` answers (True, None)
        # -- the robot server's: the drop guard armed and fresh -- read on
        # every update; else it is suspended and the guard trips as without
        # it. None (a guard on its own, the sweeps): always applies.
        self._record_gate = record_gate
        # With a gate, suspended until it is first read (review).
        self.record_active = self.record and record_gate is None
        self.record_suspended: Optional[str] = (
            "not checked yet" if self.record and record_gate is not None else None)
        self._gate_seq = itertools.count(1)   # read order: an older answer never overwrites
        self._gate_seen = 0
        self._gate_ok_since: Optional[float] = None
        self._logged_why: Optional[str] = None

    # -- reading ---------------------------------------------------------

    def _travel_m(self) -> Optional[float]:
        try:
            w = self.robot.get_wheel_state()
        except Exception:  # noqa: BLE001 -- no wheels to measure
            return None
        if not w.get("usable"):
            return None
        return (w["left"]["position_rad"] + w["right"]["position_rad"]) / 2.0 * w["wheel_radius_m"]

    def _wheels(self) -> Optional[tuple]:
        """(applied left, right rad/s; measured left, right rad; radius m),
        or None."""
        try:
            w = self.robot.get_wheel_state()
        except Exception:  # noqa: BLE001 -- no wheels to measure
            return None
        if not w.get("usable"):
            return None
        try:
            out = (float(w["left"]["velocity_rad_s"]), float(w["right"]["velocity_rad_s"]),
                   float(w["left"]["position_rad"]), float(w["right"]["position_rad"]),
                   float(w["wheel_radius_m"]))
        except (KeyError, TypeError, ValueError):
            return None
        return out if all(math.isfinite(x) for x in out) else None

    def _allowances(self, now: float, wheels: Optional[tuple]) -> tuple:
        """3.276: (front, rear) braking allowance, metres. Caller holds
        `_lock`. No wheels: none, and the history is dropped."""
        if wheels is None:
            self._speeds.clear()
            self._last_wheels = None
            return 0.0, 0.0
        wl, wr, pl, pr, r = wheels
        last = self._last_wheels
        if last is not None and now < last[0]:
            # A read from another thread that lost the race for the lock:
            # out of order, so not recorded (a later read follows).
            return self.front_allow, self.rear_allow
        if last is not None and last[3]:
            # Driven since the last read (under a non-zero command): either
            # wheel's travel, so a pivot counts.
            self._driven_m += max(abs(pl - last[1]), abs(pr - last[2])) * r
        self._last_wheels = (now, pl, pr, wl != 0 or wr != 0, r)
        v = (wl + wr) / 2.0 * r
        self._speeds.append((now, v, self._driven_m))
        while self._speeds and now - self._speeds[0][0] > BRAKE_HOLD_S:
            self._speeds.popleft()
        drop = rise = 0.0
        lo_after = hi_after = v                 # the extremes of the samples after each
        for _t, vs, driven in reversed(self._speeds):
            if self._driven_m - driven > BRAKE_TRAVEL_M:
                break                           # driven too far since this one, and all older
            if lo_after >= v - BRAKE_BACK_TOL_M_S:
                drop = max(drop, vs - v)        # never back below now since it
            if hi_after <= v + BRAKE_BACK_TOL_M_S:
                rise = max(rise, v - vs)
            lo_after, hi_after = min(lo_after, vs), max(hi_after, vs)

        def allow(change: float) -> float:
            if change < BRAKE_MIN_CHANGE_M_S:
                return 0.0
            return min(BRAKE_ALLOW_MAX_M, BRAKE_ALLOW_M_PER_M_S * change)
        return allow(drop), allow(rise)

    def observe(self) -> str:
        """Read the attitude and move the baseline, never tripping: the
        robot server's wheel loop calls this on its idle ticks, so the guard
        knows level before the first move."""
        return self.update(None)

    def update(self, direction: Optional[int]) -> str:
        """`_update()`, then any trip line written outside `_lock`."""
        state = self._update(direction)
        if self._log_lines:
            self._flush_log()
        return state

    def _gate(self) -> tuple:
        """(active, reason): is record mode to apply to the read that
        follows, and if not, why. Its gate is read before `_lock` is taken
        (it reads the depth driver's own lock), and the caller decides on
        THIS answer, never on another thread's (review). A no suspends at
        once and always wins; a yes resumes after `RECORD_RESUME_S` of yeses,
        and a yes read before one already written never overwrites it. Every
        change clears the would-be latches, so the first event after it
        counts; the first suspension and every change of its reason log one
        line (the wait to resume does not, so a flapping camera stays quiet)."""
        if not self.record:
            return False, None
        if self._record_gate is None:
            return True, None
        seq = next(self._gate_seq)
        try:
            ok, why = self._record_gate()
        except Exception:  # noqa: BLE001 -- fails closed
            ok, why = False, "record gate failed"
        ok = bool(ok)
        now = self._clock()
        line = None
        with self._lock:
            if ok and seq < self._gate_seen:
                # An older yes: never overwrites, and never counts as one.
                return self.record_active, self.record_suspended
            self._gate_seen = max(self._gate_seen, seq)
            if not ok:
                self._gate_ok_since = None
                active, reason = False, why
            else:
                if self._gate_ok_since is None:
                    self._gate_ok_since = now
                active = now - self._gate_ok_since >= RECORD_RESUME_S
                reason = None if active else RESUME_WAIT
            if active != self.record_active:
                self._would = {"front": False, "rear": False}
                if active:
                    line = "tilt guard recording active"
            if not ok and why != self._logged_why:
                line = f"tilt guard recording SUSPENDED ({why}): it trips as always"
            if not ok or active:
                self._logged_why = None if active else why
            self.record_active, self.record_suspended = active, reason
        if line:                             # outside the lock, as the trip lines
            logger.warning(line)
        return active, reason

    def _update(self, direction: Optional[int]) -> str:
        """Read the attitude, move the baseline, and trip if the leading end
        (`direction`: +1 forward, -1 reverse, 0 turning in place; None:
        standing, no trip) has dipped. Returns the state."""
        active, reason = self._gate()
        try:
            att = self.robot.get_attitude()
        except Exception:  # noqa: BLE001 -- a body that cannot say has none
            att = {"usable": False}
        wheels = self._wheels()
        now = self._clock()
        with self._lock:
            self._dead = _dead_now(att, self._dead)
            allow = self._allowances(now, wheels)          # its history goes on when dead (3.461)
            self.front_allow, self.rear_allow = (0.0, 0.0) if self._dead else allow
            if not att.get("usable"):
                return self.state
            self._last_usable_at = now
            pitch, roll = float(att["pitch_deg"]), float(att["roll_deg"])
            self._last_att = (pitch, roll)
            if self.state == OFF:
                self.state = WATCHING
            if self.base_pitch is None:
                self.base_pitch, self.base_roll, self._base_at = pitch, roll, now
            dp, dr = pitch - self.base_pitch, roll - self.base_roll
            self.front_drop, self.rear_drop = dips(dp, dr, self.half_track_m, self.axles_x_m)
            rate = max(abs(att.get("pitch_rate_dps") or 0.0), abs(att.get("roll_rate_dps") or 0.0))
            if self.state == WATCHING:
                if (abs(dp) <= BASELINE_FOLLOW_DEG and abs(dr) <= BASELINE_FOLLOW_DEG
                        and rate <= BASELINE_STILL_DPS and self._base_at is not None):
                    k = min(1.0, max(0.0, now - self._base_at) / BASELINE_TAU_S)
                    self.base_pitch += k * dp
                    self.base_roll += k * dr
                self._base_at = now
                front = direction is not None and direction >= 0 \
                    and self.front_drop >= self.trip_drop_m + self.front_allow
                rear = direction is not None and direction <= 0 \
                    and self.rear_drop >= self.trip_drop_m + self.rear_allow
                if active:
                    front, rear = self._record(front, rear, pitch, roll, now)
                if front or rear:
                    self._trip("front" if front else "rear", pitch, roll, now, active, reason)
                    self._log_trip()
            return self.state

    def confirm(self, v_m_s: float) -> Optional[str]:
        """`_confirm()`, then any trip line written outside `_lock`."""
        why = self._confirm(v_m_s)
        if self._log_lines:
            self._flush_log()
        return why

    def _confirm(self, v_m_s: float) -> Optional[str]:
        """3.276.C: the final vetted forward speed of a wheel command (after
        every clamp), judged against the applied one this guard last read.
        A command that speeds the robot up toward the end that dipped -- a
        resume after a stop, a clamp let go -- is a new move into whatever
        is there, so that end is judged WITHOUT its braking allowance. A
        command that holds or lowers the speed (a clamp still holding, a
        slowdown) keeps it. Returns the refusal on a trip, else None."""
        active, reason = self._gate()
        wheels = self._wheels()                 # the applied command now, fresh
        if wheels is None or self.unusable():
            return None                         # no allowance / limit()'s tilt_unusable
        applied = (wheels[0] + wheels[1]) / 2.0 * wheels[4]
        with self._lock:
            if self.state != WATCHING or self._last_att is None:
                return None
            end = None
            # Toward the dipped end only: a reverse slowing is not a resume
            # toward the front (review).
            if (v_m_s > 0 and v_m_s > applied + BRAKE_BACK_TOL_M_S and self.front_allow > 0
                    and self.front_drop >= self.trip_drop_m):
                end = "front"
            elif (v_m_s < 0 and v_m_s < applied - BRAKE_BACK_TOL_M_S and self.rear_allow > 0
                    and self.rear_drop >= self.trip_drop_m):
                end = "rear"
            if end is None:
                return None
            withdrawn = self.front_allow if end == "front" else self.rear_allow
            drop = self.front_drop if end == "front" else self.rear_drop
            if active and drop < self.hard_drop_m:
                # 3.331.G: under the hard limit a resume's trip is a would-be
                # one too: logged, the allowance and the command untouched.
                if not self._would[end]:
                    self._would[end] = True
                    self._would_trip(end, self._last_att[0], self._last_att[1], self._clock(),
                                     resume=True, allow_withdrawn_cm=round(100 * withdrawn, 2))
                return None
            self.front_allow = self.rear_allow = 0.0        # judged without it
            self._trip(end, self._last_att[0], self._last_att[1], self._clock(), active, reason)
            self.last_trip["resume"] = True
            self.last_trip["allow_withdrawn_cm"] = round(100 * withdrawn, 2)
            self._log_trip()
            return f"tilt: backing away ({self._why()}, on a resume)"

    def _trip(self, end: str, pitch: float, roll: float, now: float,
              record_active: bool = False, record_reason: Optional[str] = None) -> None:
        self.trips += 1
        self.state = BACKING
        self._away = -1 if end == "front" else 1
        self._trip_travel = self._travel_m()
        self._trip_at = now
        self._backed_m = 0.0
        self.last_trip = {"end": end, "drop_cm": round(100 * max(self.front_drop, self.rear_drop), 2),
                          "pitch_deg": round(pitch, 2), "roll_deg": round(roll, 2),
                          "baseline_pitch_deg": round(self.base_pitch, 2),
                          "baseline_roll_deg": round(self.base_roll, 2),
                          "allow_cm": round(100 * (self.front_allow if end == "front"
                                                   else self.rear_allow), 2),
                          "at": round(now, 3), "held": None}
        if self.record:
            # The record says which threshold tripped it (review): the hard
            # limit while recording, dev's while suspended.
            if record_active:
                self.last_trip["hard_limit_cm"] = round(100 * self.hard_drop_m, 2)
            else:
                self.last_trip["record_suspended"] = record_reason    # the caller's own read
            self._would = {"front": False, "rear": False}
        if self._trip_travel is None:
            # No wheels to measure a back-off by: hold where it stands.
            self.state = HOLDING
            self.last_trip["held"] = "no wheel travel to measure a back-off"

    def _log_trip(self) -> None:
        """3.331.G: one line a trip, the record /health keeps; a would-be
        trip logs the same line with `record` (`_would_trip()`). Queued
        under `_lock`, written by `_flush_log()` after it is released, so a
        slow log never holds the wheel loop (review). Two threads flushing
        at once may write two lines out of order; each carries its guard
        clock `at`, which orders them."""
        self._log_lines.append(json.dumps(self.last_trip, sort_keys=True))

    def _flush_log(self) -> None:
        with self._lock:
            lines, self._log_lines = self._log_lines, []
        for line in lines:
            logger.warning("tilt trip %s", line)

    def _record(self, front: bool, rear: bool, pitch: float, roll: float, now: float) -> tuple:
        """3.331.G, record mode, caller holds `_lock`: (front, rear) that
        trip for real -- those at or over the hard limit. An end that would
        trip under it is a would-be trip, counted once until its dip falls
        back under `REARM_FRACTION` of `trip_drop_m`; both ends new at one
        read are one would-be trip naming both (`ends`)."""
        for end, drop in (("front", self.front_drop), ("rear", self.rear_drop)):
            if self._would[end] and drop < REARM_FRACTION * self.trip_drop_m:
                self._would[end] = False
        hard_f = front and self.front_drop >= self.hard_drop_m
        hard_r = rear and self.rear_drop >= self.hard_drop_m
        new = [end for end, would, hard in (("front", front, hard_f), ("rear", rear, hard_r))
               if would and not hard and not self._would[end]]
        for end in new:
            self._would[end] = True
        if new and not (hard_f or hard_r):
            self._would_trip(new[0], pitch, roll, now, ends=new)
        return hard_f, hard_r

    def _would_trip(self, end: str, pitch: float, roll: float, now: float, **extra) -> None:
        """3.331.G: a would-be trip's record -- the trip's own (`_trip()`),
        with `record` -- counted and logged. Caller holds `_lock`."""
        self.would_trips += 1
        self.last_would_trip = {
            "end": end, "drop_cm": round(100 * max(self.front_drop, self.rear_drop), 2),
            "pitch_deg": round(pitch, 2), "roll_deg": round(roll, 2),
            "baseline_pitch_deg": round(self.base_pitch, 2),
            "baseline_roll_deg": round(self.base_roll, 2),
            "allow_cm": round(100 * (self.front_allow if end == "front" else self.rear_allow), 2),
            "at": round(now, 3), "held": None, **extra,
            "record": True, "would_trip": self.would_trips,
            "front_drop_cm": round(100 * self.front_drop, 2),
            "rear_drop_cm": round(100 * self.rear_drop, 2),
            "hard_limit_cm": round(100 * self.hard_drop_m, 2)}
        self._log_lines.append(json.dumps(self.last_would_trip, sort_keys=True))

    def unusable(self) -> bool:
        """An IMU that reported and has gone quiet (`UNUSABLE_AFTER_S`)."""
        with self._lock:
            return (self._last_usable_at is not None
                    and self._clock() - self._last_usable_at > UNUSABLE_AFTER_S)

    def straight_refusal(self) -> Optional[str]:
        """Why a straight move is refused though nothing tripped: the IMU
        went quiet, or it is dead though its frames come (3.461, by the last
        read: every vet reads first). None: it may go."""
        if self.unusable():
            return "tilt_unusable: the IMU stopped reporting"
        with self._lock:
            if self._dead and self._last_usable_at is not None:
                return f"tilt_unusable: the IMU is dead ({self._dead})"
        return None

    # -- the veto --------------------------------------------------------

    def _backoff_left_m(self) -> float:
        travel = self._travel_m()
        if travel is not None and self._trip_travel is not None:
            self._backed_m = max(0.0, (travel - self._trip_travel) * self._away)
        return max(0.0, self.backoff_m - self._backed_m)

    def limit(self, v_m_s: float, omega: float) -> tuple:
        """(v, omega, reason): what a motion may do now. Watching: as asked
        (or a straight move refused if the IMU went quiet or died). Backing: only a
        straight move away from the dip, at most `BACKOFF_M_S` and what is
        left of `backoff_m` in one period. Holding: nothing."""
        gone = self.straight_refusal()
        with self._lock:
            state = self.state
            if state in (OFF, WATCHING):
                if gone and v_m_s:
                    return 0.0, omega, gone
                return v_m_s, omega, None
            why = self._why()
            if state == HOLDING:
                return 0.0, 0.0, f"tilt hold ({why}); clear it on the twin"
            left = self._backoff_left_m()
            late = self._clock() - self._trip_at > BACKOFF_MAX_S
            if left <= BACKOFF_TOL_M or late:
                self.state = HOLDING
                self.last_trip["held"] = (f"backed away {self._backed_m * 100:.1f}cm"
                                          + (f" in {BACKOFF_MAX_S:g}s, the time allowed" if late
                                             and left > BACKOFF_TOL_M else ""))
                return 0.0, 0.0, f"tilt hold ({why}); clear it on the twin"
        # Only the back-off's own direction, and straight.
        if v_m_s * self._away <= 0:
            v_m_s = 0.0
        if abs(v_m_s) > BACKOFF_M_S:
            v_m_s = math.copysign(BACKOFF_M_S, v_m_s)
        return v_m_s, 0.0, f"tilt: backing away ({why})"

    def refuses_verb(self) -> Optional[str]:
        """A verb is refused while tripped: the server's own back-off is the
        only move until a person clears it."""
        with self._lock:
            if self.state in (BACKING, HOLDING):
                return f"tilt {self.state} ({self._why()}); clear it on the twin"
        return None

    def _why(self) -> str:
        t = self.last_trip or {}
        return f"the {t.get('end', '?')} dipped {t.get('drop_cm', '?')}cm"

    def backoff_command(self, wheels: dict) -> Optional[tuple]:
        """The robot server's own back-off: wheel speeds (rad/s) while
        backing, else None. Vetted by the caller like any standing command."""
        with self._lock:
            if self.state != BACKING:
                return None
        if not wheels.get("usable"):
            return None
        w = self._away * BACKOFF_M_S / wheels["wheel_radius_m"]
        return w, w

    def stop_backoff(self, why: str) -> bool:
        """A person's Stop during the back-off ends it: the guard holds."""
        with self._lock:
            if self.state != BACKING:
                return False
            self.state = HOLDING
            self.last_trip["held"] = why
            return True

    def clear(self) -> dict:
        """A person clears a HOLDING guard (the twin). Not while backing: the
        back-off is still carrying the nose off the edge (a person's Stop
        ends it, then Clear). The baseline is kept, so clearing with the
        nose still over the edge trips again on the first move."""
        with self._lock:
            was = self.state
            if self.state != HOLDING:
                return {"cleared": False, "was": was}
            self.state = WATCHING
            self.clears += 1
            self._trip_travel = None
            return {"cleared": True, "was": was}

    def status(self) -> dict:
        """What `/health` tells. 3.459: while a camera step holds the robot
        server's `motion_lock` nothing reads this guard, so its own clock says
        quiet though the IMU reports. When that clock says quiet, and only
        then, the body is asked too: an attitude it can give now is no quiet
        IMU. Asked outside `_lock`, as `_update()` does, so a slow body holds
        no vet. Writes nothing: the veto asks `unusable()`, which still counts
        from the guard's own last read. 3.461: `dead` names the rule by which
        the IMU is dead though its frames come, and then `unusable` is True. It
        is the guard's last read's, or the body's when the body is asked."""
        with self._lock:
            left = None
            if self.state == BACKING:
                left = round(100 * max(0.0, self.backoff_m - self._backed_m), 1)
            unusable = (self._last_usable_at is not None
                        and self._clock() - self._last_usable_at > UNUSABLE_AFTER_S)
            known = self._last_usable_at is not None       # else there is no IMU, and none to be dead
            told = {"state": self.state, "unusable": unusable,
                    "dead": self._dead if known else None,
                    # The board's axis map is a placeholder until 3.247.B
                    # reads it off the Rover: a wrong sign misses a dip.
                    "imu_axes_measured": attitude.IMU_AXES_MEASURED,
                    "trip_drop_cm": round(100 * self.trip_drop_m, 2),
                    "front_drop_cm": round(100 * self.front_drop, 2),
                    "rear_drop_cm": round(100 * self.rear_drop, 2),
                    "front_allow_cm": round(100 * self.front_allow, 2),    # 3.276
                    "rear_allow_cm": round(100 * self.rear_allow, 2),
                    "baseline_pitch_deg": None if self.base_pitch is None else round(self.base_pitch, 2),
                    "baseline_roll_deg": None if self.base_roll is None else round(self.base_roll, 2),
                    "trips": self.trips, "clears": self.clears,
                    "backoff_left_cm": left, "last_trip": dict(self.last_trip) if self.last_trip else None,
                    # 3.331.G: record mode (attended edge runs); off on every
                    # start but test_day's --tilt-record.
                    "record": self.record, "would_trips": self.would_trips,
                    "record_active": self.record_active,
                    "record_suspended": self.record_suspended,
                    "hard_drop_cm": round(100 * self.hard_drop_m, 2) if self.record else None,
                    "last_would_trip": dict(self.last_would_trip) if self.last_would_trip else None,
                    "record_refused": self.record_refused}
        if unusable:
            try:
                att = self.robot.get_attitude()
                told["unusable"] = att.get("usable") is not True
                told["dead"] = _dead_now(att, told["dead"])
            except Exception:  # noqa: BLE001 -- a body that cannot say: the guard's clock stands
                pass
        if told["dead"]:
            told["unusable"] = True
        return told
