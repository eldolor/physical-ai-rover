# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
mission_runner.py

Phase B1 -- turn the mission loop inside out.

`ObjectSearchAgent.run_mission()` is a blocking `for` loop: it returns
only when the mission is over, so nothing outside it can start it, stop
it, or ask what it is doing. That is fine for a demo script and useless
for a service. `MissionRunner` owns the same mission -- target, step
budget, agent, memory -- but exposes it as `start()` / `tick()` /
`stop()` / `status()`, with the loop driven from outside.

**No decision logic moves.** The agent still decides; this file only
sequences it. That is deliberate: the frontier-exploration policy stays
exactly as validated in tests/demo_active_search.py, and
tests/test_mission_runner.py asserts a runner-driven mission takes the
identical number of steps as `run_mission()` does.

Phase B3.2 -- the AWS link failsafe -- also lives here, because this is
the only place that sees every vision call. The browser's autopilot logs
a /navigate error and schedules the next tick; a robot that keeps moving
while blind is the failure mode that matters on hardware. So a vision
call gets a timeout, and a run of consecutive failures ends the mission
with the robot stopped:

    vision raises/hangs  ->  STOP the car, count the failure
    N in a row           ->  STOP the car, mission ends "failed"
    any success          ->  counter resets

The timeout is enforced with a daemon thread rather than a signal or an
executor: a hung call must not be able to block interpreter exit, and
must not sit in a worker queue ahead of the next call.

One more thing the runner owes its caller: **once a mission is over, no
further movement command may reach the robot.** A tick already in flight
when stop() lands cannot be interrupted -- it is a blocking call on
another thread -- so instead the agent drives the robot through a gate
(`_HaltGate`) that refuses movement and pan commands as soon as the
mission ends. Without it, an operator's stop can be followed by the
motion command the last tick had already decided on. A command dispatched
in the microseconds *before* the stop is still possible; that residue is
what robot/server.py's watchdog (B3.1) exists to catch.
"""

import functools
import logging
import math
import re
import collections
import contextlib
import contextvars
import threading
from concurrent.futures import CancelledError
import time
from dataclasses import dataclass
from typing import Callable, Optional, Sequence, Tuple

from brain.agent import _held_no_route, _takes_local_ok
from brain.arrival import ARRIVAL_RADIUS_M, SOURCE_LOCAL
from brain.explore import OWN_GOAL_TOLERANCE_M  # one tolerance for both (3.76)
from brain.explore import Nav2Stuck, RosDown
from brain.explore_sight import NO_IDENTITY_TIER
from brain.felt import SlipWatch
from brain.hazards import DropConfirm, HazardList
from brain import reading as reading_mod      # 3.275
from brain.stairs import STAIRS_CLASSES, StairsWatch
from brain.tiered import candidate_refused
from brain.choice_log import BY_PERSON, GoalAsk
from brain import dock as docking
from control import mission_policies, nogo_store
from control.brain_config import DEFAULTS as BRAIN_DEFAULTS, HAZARD_SOURCES
from brain.floor_eye import floor_camera_of
from brain.intervention_log import (VIA_BRAIN_STOP, VIA_LOOP_CANCELLED, VIA_PREEMPTED,
                                    VIA_ROBOT_STOP)
from brain.goal_policy import coarse, goal_policy_for
from brain.goal_policy import rooms_prior_informative as flat_prior_ok
from brain.room_prior import valid_rates as valid_prior_rates
from brain import planner as planner_mod      # 3.307.B2
from brain.frontier import (RETRY_COOLDOWN_S, RETRY_LIMIT, SET_ASIDE_MIN_FAILURES, SET_ASIDE_MISSIONS,
                            pass_clearance_m)
from brain.inventory import MAX_RANGE_M as INVENTORY_RANGE_M
from brain.what_i_saw import MAX_THUMBS
from brain.inventory import (DEFAULT_FOV_DEG, EDGE_GAP_M, REPORT_BELIEF, Inventory,
                             SIGHT_PERCEPTION, _bearing_to, frame_detections, not_found_here,
                             read_perception)
from brain.watch_list import normalise as watch_list_normalise
from brain.watch_list import watch_block
from brain.memory import MissionMemory
from brain.mission_report import map_coverage
from control import debrief as debrief_mod     # 3.359
from brain.navigate import CloudUnavailable
from brain import room_names
from brain import room_labels as room_labels_mod
from brain.room_labels import RoomLabeller, frame_room
from brain.request import check_hint
from control.remote_robot import MissionHalted, RobotUnreachable
from control.remote_world import WorldUnreachable
from control.stop_sent import StopSent
from control.stream_recorder import TickReads
from robot.interface import (AUTONOMY_LAPSED, BATTERY_CHECK, BATTERY_POWEROFF, BATTERY_RESERVE,
                             DRIVER_MANUAL, PERSON_STOP,
                             AutonomyLapsed, BatteryReserve, Preempted, RobotInterface, StoppedByPerson,
                             driver_priority)
from robot.motion import SafetyViolation
from world import nogo
from world.interface import NullWorld, WorldInterface

logger = logging.getLogger("mission_runner")

# 3.272.B: how far the tiered policy's arrival-frame scan casts: the arrival
# rule reads only returns within ARRIVAL_RADIUS_M.
ARRIVAL_SCAN_RANGE_M = ARRIVAL_RADIUS_M + 0.5

# 3.50.D5: on frames with no detections, how often a pose is read to seed
# the inventory before the first usable one: once either the wall clock or
# the mission's clock has moved this far -- a simulated clock can stand still
# or run fast (reviews 3-4).
SEED_EVERY_S = 2.0
# 3.70 M1: reads made only to name the map stop after this much mission time.
NOTE_GIVE_UP_S = 120.0
# 3.373.B C2: the ticks whose times the status summarises.
TICK_TIMES_KEPT = 5000

# Deliberately NOT 30.0, which is exactly one grid cell.
#
# Against the noiseless sensor the two are indistinguishable: an exact
# get_distance() only ever returns a multiple of 30, so any threshold in
# (0, 30] blocks exactly the one case that matters -- a robot hard against a
# wall, reading 0.0. That is why 30.0 stood here unremarked for so long.
#
# Turn S5's sensor noise on and 30.0 becomes a coin flip. One cell of
# clearance reads 30 +/- 3cm, so the veto fires on roughly half of the
# perfectly legal moves; M1's closed-loop sim runs blocked FORWARDs at
# 28.0cm, 28.9cm and 27.7cm doing exactly this. 20.0 is 3.3 sigma clear of
# 30 and 6.7 sigma clear of 0, and it matches config/robot.yaml's
# safety.min_distance_cm, which robot/server.py has always used -- so the
# brain-side pre-check and the robot-side veto now agree on one number
# instead of two. tests/test_sensors.py pins the property.
DEFAULT_MIN_DISTANCE_CM = 5.0
# 3.176: the sentence a find was asked in, kept for the record (at most).
MAX_REQUEST_CHARS = 500
# The reference backpack hunt (tests/demo_active_search.py) takes 83 steps
# with the frontier policy, so a budget of 80 would end just short of it.
# Under a vision policy every step is a paid call and this wants to come
# back down -- see PLAN-sim-hardening.md's cost note in S2b.
#
# 3.70 E4: only the fallback for a runner built with no time limit (the
# in-process harnesses). The brain always passes one, and then the step
# count is `derived_max_steps()` of it -- a runaway backstop, not a budget.
DEFAULT_MAX_STEPS = 120
# 3.70 E4 (decided by the user 2026-10-11, conflict 3): the backstop is the
# time limit at one decision per photo, a photo every 0.5 s, times two -- so
# it can fire only if the clock check itself has failed.
STEP_BACKSTOP_FRAME_S = 0.5
STEP_BACKSTOP_FACTOR = 2
# 3.70 E4: how often the battery is read (on the mission's clock), and how
# many readings in a row must sit under the floor. One low reading is a
# motor's inrush sagging the pack, not an empty battery; two, half a second
# apart, end the mission well inside E4's 2 s.
BATTERY_CHECK_S = 0.5
BATTERY_LOW_READINGS = 2
# 3.76 M2.7 (the user, 2026-10-21: "two distinct samples"): the Rover's
# board measures its battery only every 10 s (`oled_ctrl.h`
# `inaDataUpdate()`) and repeats that value in every frame between, so two
# reads half a second apart can be one sample -- one sag counted twice. A
# low reading counts again only when its value differs from the last one
# counted, or when the same value is still there past one board refresh (a
# pack that reads, say, 10.40 V twice running). 12 s: the 10 s refresh plus
# the firmware loop's slack, so a repeat is always a later sample.
BATTERY_SAMPLE_S = 12.0
# 3.137: the robot server's ladder levels, as `GET /battery` names them
# (robot/battery_ladder.py; control/ may not import that module's server side).
BATTERY_LEVEL_RESERVE = "reserve"
BATTERY_LEVEL_POWEROFF = "poweroff"
DEFAULT_VISION_TIMEOUT_S = 20.0
# 3.56. The arrival confirmation's own deadline (the user's choice, "~8 s"):
# above the slowest cloud call ever recorded (6.78 s of 98), so a hanging
# cloud parks a robot at its target in about 25 s, not a minute. Never longer
# than `vision_timeout_s`.
DEFAULT_ARRIVAL_CONFIRM_TIMEOUT_S = 8.0
# The runner's guard sits this far above the confirmation's own HTTP deadline,
# so httpx ends a hang first (as CloudUnavailable) and an abandoned thread is
# the rare backstop: a quarter of the deadline, at most 2 s.
CONFIRM_GUARD_GRACE_MAX_S = 2.0
DEFAULT_MAX_VISION_FAILURES = 3
# 3.153: a camera read that fails (the robot server's /frame 503, a backend
# that stalled in a memory squeeze) is a transient fault with its own budget,
# like vision's (B3.2): this many consecutive failed ticks end the mission.
DEFAULT_MAX_CAMERA_FAILURES = 3
# ...and a failed read waits this long before the next tick (through
# `idle`), so a read that fails at once (the car's stale-frame 503,
# robot/camera_stream.py) cannot spend the budget in milliseconds.
CAMERA_RETRY_S = 0.5
# 3.208 (amendment 1): the robot LINK's budget. A request to the robot server
# that got no HTTP answer (`RobotUnreachable`, `WorldUnreachable`: reset,
# refused, timed out), on any route, is a transient fault; nothing retries
# it and a lost POST /action is NEVER re-sent (no idempotency key; the robot
# may have run it). A tick in which any robot request went unanswered sends
# no move (`LinkLost`), stops the car, records no step and idles
# LINK_RETRY_S; the next tick decides again from fresh sensing. The mission
# ends `failed` when no robot request has been answered for LINK_DEAD_S AND
# at least LINK_MIN_FAILED_TICKS ticks in a row failed so; or after
# LINK_MAX_FAILED_TICKS in a row whatever answered. An answer the robot
# server gave (a veto, a preemption, any status) is not this.
#
# LINK_DEAD_S: three times the robot watchdog's 1 s (B3.1), so by then the
# robot server has stopped the motors on its own; far above the gap between
# answers on a flaky link; below the 10 s request timeout, so a link that
# resets or refuses ends in about 3 s. 3.208's amendment 1 has the numbers.
LINK_DEAD_S = 3.0
LINK_MIN_FAILED_TICKS = 3
# A link answering reads but losing every POST would never fall silent, and
# a harness with no time limit would loop for ever (a failed tick records no
# step). At K7's model (5% of requests lost) a tick fails ~46%: 0.46^20 = 2e-7.
LINK_MAX_FAILED_TICKS = 20
# ...and waits this long first, so a refused connection (milliseconds) cannot
# spend the budget at once.
LINK_RETRY_S = 0.5
LINK_LOST = "robot link lost"
LINK_FAILING = "robot link failing"

LOG_TAIL_LINES = 20

# Which policy decides the moves: control/mission_policies.py's registry
# (3.295, Y16), where each policy says what it means to this loop. These two
# tuples are the BUILT-INS, copied from it at import: a policy registered
# later is not in them (tests/test_server_policies.py). MissionRunner and the
# brain server (3.317) ask the live registry instead; nothing in control/
# reads these.
POLICIES = mission_policies.names()

# The ones that hand the decision to a model (`needs_vision_fn`).
VISION_POLICIES = mission_policies.vision_policies()
# 3.80.G: who chooses where a `tiered` mission searches -- the cloud's
# direction (`cloud`, as before) or explore's nav2 goals (`explore`), with
# the tiers deciding identity and the last approach.
TIER_SEARCHES = ("cloud", "explore")

# 3.70 Part A: what a mission is for. `find` looks for a target (or goes to a
# room); `survey` (decided by the user 2026-10-11) has no target: explore's
# frontier loop maps the house and labels its rooms, and ends Exhausted --
# never Found, so it never asks the cloud to confirm a target.
JOBS = ("find", "survey")

# Mission outcomes. "running" is the only non-terminal one.
#
# 3.70 Part C (decided by the user 2026-10-11): a mission ENDS in one of four
# end states -- `END_STATES` -- or in a fault (or, for `room_reached`, goal)
# outcome kept beside them. docs/mission/ARCHITECTURE.md has the table.
RUNNING = "running"
IDLE = "idle"
FOUND = "found"
ROOM_REACHED = "room_reached"
FAILED = "failed"
# 3.70 E5. A person ended the mission from the phone: Stop (`cancelled_by:
# "stop"`), or a D-pad tap that took the robot from the brain (M4,
# `cancelled_by: "dpad"`). Deliberately NOT `failed`: nothing went wrong, and
# calling it a failure would put a normal human intervention in the same
# bucket as a dead AWS link. It is terminal all the same; a preempted brain
# does not get to argue. Replaces `stopped` and `preempted`.
CANCELLED = "cancelled"
# 3.70 E4. The mission's time limit or the battery floor was reached (or the
# step backstop derived from the time limit). Replaces `max_steps`.
OUT_OF_BUDGET = "out_of_budget"
# The way ahead is obstructed and the policy keeps asking to drive into it:
# `stuck_after` FORWARDs in a row refused by the safety layer. Found on the
# first watched R1 run, which aimed dead-centre at the backpack from a row
# whose straight line clips the kitchen door jamb, then spent its last 19
# steps -- and several paid cloud calls -- saying FORWARD into the jamb until
# the step budget ran out. Not `failed` (nothing broke; the collar did its
# job) and not `max_steps` (it was not still trying). Going AROUND is route
# planning, which is nav2's job at R6 -- and nav2 reports an unreachable goal
# the same way, which is why this is an outcome rather than a recovery.
BLOCKED = "blocked"
DEFAULT_STUCK_AFTER = 5
# 3.432: the other way to be stuck. `stuck_after` counts refused FORWARDs in a
# row, and any executed move between them, a STOP too, clears it: a robot
# boxed in on every side that stops, tries a turn and is refused again reached
# neither the back-off nor `blocked`, and stood there to its time limit. So:
# `boxed_in_s` seconds of the mission's clock in which the body's own path
# length grew under BOXED_IN_GAIN_M, with at least BOXED_IN_REFUSED moves
# refused in them. Off unless `boxed_in_s` is given (the brain passes
# `brain.boxed_in_s`), and only for a policy that says `ends_boxed_in`.
BOXED_IN_GAIN_M = 0.05
BOXED_IN_REFUSED = 10
# 3.31. The `explore` policy ran out of places to look: no reachable frontier
# left, nothing waiting out a cooldown and (3.70 E3) no labelled room left
# unentered. Not `blocked` -- it is a finding about the house ("looked
# everywhere it could reach; not there"), and a target that is absent should
# end here, never in a refusal. Was `searched` until 3.70 E1.
EXHAUSTED = "exhausted"
# 3.47. The robot reached what the local tier took for the target (the lidar
# arrival rule held) but the cloud never ANSWERED the identity question --
# B3.2's budget ran out on an unreachable cloud. Not `found`: since handoff
# 1a only a cloud yes makes `found`, and a local false positive looks exactly
# like this. Not `failed`: the robot did its part and is parked at it. A
# cloud that answers "no" is a refusal and never ends here.
ARRIVED_UNCONFIRMED = "arrived_unconfirmed"

# 3.252.J (amendment 5): the four spoken events, as `POST /sound`'s `say`
# names them; the robot server picks the words (robot/audio.py `LINES`).
SAY_START, SAY_FOUND, SAY_STUCK, SAY_LOW_BATTERY = "start", "found", "stuck", "low_battery"
# Before the first motion the mission waits at most this long for the start
# line to end, and only when it played (not on `no_audio` or `busy`).
SAY_START_WAIT_S = 4.0
# Held back from B3.3's hung-tick deadline: the wait is at most half of it
# less this (the say request's 2 s and one poll's 0.5 s deadlines), so a drill's
# short deadline (3 s) gets no wait at all.
SAY_CALL_MARGIN_S = 2.5
SAY_POLL_S = 0.05
# An end line that meets `busy` (the start line, a test tone) is asked again
# every SAY_RETRY_EVERY_S for at most SAY_END_RETRY_S, on its own thread.
SAY_END_RETRY_S = 5.0
SAY_RETRY_EVERY_S = 0.25

# 3.70: the four end states, in the order the phone lists them. Every other
# terminal outcome is a fault (`failed`, `blocked`, `arrived_unconfirmed`) or
# a goal reached (`room_reached`), shown in its own style; `end_state` is None
# for those. `arrived_unconfirmed` is never Found.
END_STATES = (FOUND, EXHAUSTED, OUT_OF_BUDGET, CANCELLED)
# 3.373.I: why a person canceled, as `POST /mission/stop?reason=` takes it.
CANCEL_REASONS = ("wrong place", "stuck", "unsafe", "test over", "other")
# The end states that carry a "where it looked" report (E3-E5).
REPORTED = (EXHAUSTED, OUT_OF_BUDGET, CANCELLED)
# 3.359: how long the debrief waits on the report's map read before it is
# built without the coverage figure.
DEBRIEF_REPORT_WAIT_S = 2.0

# 3.70 E1: the names written before 3.70, and what each is read as. Old
# records (mission logs, metrics rows, run JSON under `evaluations/`) are
# READ through `read_outcome()`, never rewritten.
_LEGACY_OUTCOMES = {
    "searched": (EXHAUSTED, None),
    "max_steps": (OUT_OF_BUDGET, None),
    "stopped": (CANCELLED, "stop"),
    "preempted": (CANCELLED, "dpad"),
}


def read_outcome(outcome: Optional[str],
                 cancelled_by: Optional[str] = None) -> tuple:
    """An outcome from any record, old or new, as `(outcome, cancelled_by)`
    in today's names. A record's own `cancelled_by` wins over the one a
    legacy name implies."""
    new, implied = _LEGACY_OUTCOMES.get(outcome, (outcome, None))
    return new, (cancelled_by or implied) if new == CANCELLED else None


# robot/server.py's refusal names the holder first: "<holder> is driving -- ...".
# "X is driving" (arbitration) or "X took over" (a verb cut off under
# drive: ros, 3.76 T1): X is who holds the robot now.
_PREEMPTED_BY = re.compile(r"^(\S+) (?:is driving|took over)\b")
# 3.434.F (M80): the robot server's own stop as it goes down latches autonomy
# as a person's Stop does (3.268), under this name (its DRIVER_SHUTDOWN).
SERVER_SHUTDOWN = "server-shutdown"
_STOPPED_BY = re.compile(r"(\S+) pressed Stop\b")
# 3.399.R: a tap that also goes to this brain's `/mission/stop` (Home's Stop,
# Record's Stop and Close). The robot server may refuse the mission's next
# command before that request lands; the end reads the same either way.
_STOPPED_SEARCH = re.compile(r"\S+ pressed Stop on the search\b")
# What the brain server's own end of a stopped loop says.
LOOP_CANCELLED_NOTE = "mission loop cancelled"


# 3.99: the intervention line's pose read waits this long, then the line is
# written without it.
POSE_READ_S = 2.0

# 3.194: a dock not known at the start (the pose not yet usable) is read
# again at most this often while the search runs, and once more when an end
# that goes home is decided. A start-pose dock read late counts only while
# the wheel odometry says the robot has not moved since the start.
LATE_DOCK_EVERY_S = 1.0
LATE_DOCK_MOVED_M = 0.05
LATE_DOCK_TURNED_DEG = 5.0

# 3.288.D: a hold that opened after the arrival's identity was confirmed
# sets the find aside; the arrival rule is judged afresh, and a re-arrival
# reuses the confirmed identity (no call) only within this of the confirmed
# arrival's point (house frame, when both poses are usable): the target's
# face from another side, plus the range's and the pose's error, still
# matches; a second object across the room does not.
REJUDGE_PLACE_M = 0.5
# 3.288.D: the confirmed verdict carries its arrival's house point under this
# key (`_judged_confirm`); a re-arrival that cannot be placed against it --
# no point then or now, or farther than REJUDGE_PLACE_M -- is not asked
# about (a re-ask is the user's call) and ends `arrived_unconfirmed` under
# this key (no late confirmation either: it reuses 3.227's untiered slot).
CONFIRMED_PLACE = "place"
REJUDGE_UNPLACED = "rejudge_unplaced"
# The place's pose read waits this long (a slow world bridge), else no place.
PLACE_READ_S = 0.5
# 3.104: the probe that hears a person's Stop before a mission is finished
# found waits this long; no answer keeps the found (logged).
PERSON_PROBE_S = 2.0
# The robot server's refusal while any nav2 goal is pending or active
# (robot/server.py); it names no owner.
GOAL_IN_PROGRESS = "a nav2 goal is "
# 3.288.B (the user, 2026-12-02: option 2): a person taking the robot (the
# D-pad, the phone's tap-to-goal) PAUSES the mission instead of ending it.
# While paused the brain sends no wheel command and no goal; it asks this
# often (runner clock) with the camera's centring -- a command that moves no
# wheel -- whether the person still holds the robot. The robot server
# refuses it `preempted` until the person's authority lapses on silence
# (M4, `watchdog_timeout_s`); the first one accepted resumes the mission,
# which then decides afresh from where the person left the robot. No time
# limit on a hold; only Stop ends the mission (3.84's latch, heard by the
# same probe).
HOLD_PROBE_S = 0.5
# 3.288.E (second opinion): a charger hold that hears Reserve ends the charge
# by the charge's own rule only once the robot has stood within this of one
# place for this long -- past the arbitration's 1 s lapse and a tap, so the
# end's stop never lands on a person still driving it.
RESERVE_STILL_M = 0.05
RESERVE_STILL_S = 3.0
HOLD_REASON = "you are driving"


def derived_max_steps(time_limit_s: Optional[float]) -> int:
    """3.70 E4's step backstop: `time_limit_s / 0.5 s x 2` (a 30 min limit
    gives 7,200). With no time limit, `DEFAULT_MAX_STEPS`."""
    if not time_limit_s or time_limit_s <= 0 or not math.isfinite(time_limit_s):
        return DEFAULT_MAX_STEPS
    return int(round(time_limit_s / STEP_BACKSTOP_FRAME_S * STEP_BACKSTOP_FACTOR))


def _link_failure(error: BaseException, world_on_link: bool = True) -> Optional[BaseException]:
    """3.208: the link failure in `error`'s chain of explicit causes -- a
    request with no answer (`RobotUnreachable`, `WorldUnreachable`) or the
    halt gate's `LinkLost` -- or None. Found through any wrapper, so a lost
    frame read (`CameraUnavailable`) or a lost scan inside a `vision_fn`
    (`VisionUnavailable`) lands in the link budget, not the camera's or
    vision's. A `WorldUnreachable` counts only when the world shares the
    robot's link (`world_on_link`); a world on its own server failing is the
    old fault (the mission ends), not the robot link's."""
    kinds = (RobotUnreachable, WorldUnreachable, LinkLost) if world_on_link \
        else (RobotUnreachable, LinkLost)
    seen = set()
    while error is not None and id(error) not in seen:
        if isinstance(error, kinds):
            return error
        seen.add(id(error))
        error = error.__cause__
    return None


def _caused_by(error: BaseException, kind: type) -> bool:
    """Is `kind` anywhere in the chain of EXPLICIT causes (`raise ... from`)?
    A wrapper added between the HTTP call and the runner changes nothing.
    `__context__` is not followed: a local error raised while a cloud error
    was being handled is not the cloud's."""
    seen = set()
    while error is not None and id(error) not in seen:
        if isinstance(error, kind):
            return True
        seen.add(id(error))
        error = error.__cause__
    return False


# 3.353.F: the route-health gate. The board's command route (its Wi-Fi web
# route, 3.217) delivers nothing: the robot server answers every /action, the
# verb moves nothing and comes back blocked, and the brain would spend steps
# on it. After a blocked step the runner reads the robot's /health once; a
# route that has answered nothing for ROUTE_DOWN_S holds the mission (no step,
# paused time) until it answers again, read every ROUTE_PROBE_S. In the 12-08
# gym log the longest gap between two answered commands outside the outage was
# 1.26 s (start-up), under 1.0 s while missions ran; in the outage, 65.5 s.
ROUTE_DOWN_S = 2.0
ROUTE_PROBE_S = 1.0
ROUTE_PROBE_TIMEOUT_S = 2.0
# A hold this long ends the mission `failed` (code ROUTE_DOWN): 2.7x the
# 110 s outage of 12-08, so a long blackout ends cleanly rather than hangs.
ROUTE_HOLD_MAX_S = 300.0
# ...and so does this much held time over the mission's holds together (review:
# a route that flaps never reaches one hold's limit, and held time is paused).
ROUTE_HELD_TOTAL_MAX_S = 2 * ROUTE_HOLD_MAX_S
ROUTE_DOWN = "route_down"
# A route is down only while its failures are this recent (review): a sender
# that stopped trying (an idle robot under drive: direct sends nothing once its
# repeats are spent, ~0.3 s) would otherwise read down for good, and a route
# that came back during a hold would never be seen to. Under drive: ros the
# controller posts zeros at 20 Hz, so a dead route fails every ~0.1-0.2 s.
ROUTE_FAIL_RECENT_S = 1.0


def _finite(v) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


def route_down_age(health) -> Optional[float]:
    """The seconds the board's command route has answered nothing, from a
    robot server's /health -- 0 when its latest attempt was answered (an
    idle route under drive: direct sends nothing and ages without fault) --
    or None when it does not say (no command route: a serial board, the
    simulator; an older robot server). A failure older than
    ROUTE_FAIL_RECENT_S is not read as a dead route: nothing has been tried
    since, so nothing says the route is still down."""
    if not isinstance(health, dict):
        return None
    board = health.get("motor_board")
    command = board.get("command") if isinstance(board, dict) else None
    if not isinstance(command, dict):
        return None
    age = _finite(command.get("last_delivered_age_s"))
    if age is None:
        return None
    failed = _finite(command.get("last_failed_age_s"))
    return age if failed is not None and failed <= min(age, ROUTE_FAIL_RECENT_S) else 0.0


class VisionUnavailable(RuntimeError):
    """A vision call failed or timed out. Counted against the failure
    budget by tick(); see B3.2 in PLAN-brain-relocation.md."""


class LateCallInFlight(Exception):
    """`late_ask()` sent nothing: an earlier confirmation is still out
    (3.76 G1). Not a failed attempt -- control/reconfirm.py probes on and
    asks once it has ended."""


class LateCallFailed(Exception):
    """A late call that outlived its guard has since ended in an error
    (3.76 G1). Already counted as a failed attempt when it timed out; this
    carries the real error, as `__cause__`."""


class CameraUnavailable(RuntimeError):
    """3.153: a frame read through the mission's gate raised. Counted against
    the camera's failure budget by tick(); the error read is `__cause__`."""


class LinkLost(RuntimeError):
    """3.208: raised by the halt gate (and the gated navigator) instead of a
    move, in a step tick in which a robot request went unanswered -- even a
    read some code swallowed. No decision is acted on from partial
    sensing; the tick counts against the link's budget. `never_sent`: the
    refused command never left the brain (brain/explore.py reads it
    duck-typed, as brain/ may not import control/)."""

    never_sent = True


# 3.136.B amendment 6: how many of the brain's own goal cancels status keeps.
CANCELS_KEPT = 64


def _close_quietly(obj) -> None:
    """Close what the mission owned; a close that fails never raises (3.55)."""
    close = getattr(obj, "close", None)
    if callable(close):
        try:
            close()
        except Exception as e:  # noqa: BLE001
            logger.warning("could not close %s: %s", type(obj).__name__, e)


class _GatedNavigator:
    """3.76 C1/C3/C4: the explore policy's nav2 goals, gated as `_HaltGate`
    gates its moves. No goal is sent once the mission has ended, and one
    accepted as it ended is cancelled at once. A goal refused because a
    PERSON holds the robot is a preemption, not a "wait and ask again".
    `cancel_own()` ends the mission's own goal at the mission's end -- the
    robot server spares a goal on the brain's stop (it reads one as a
    loser's teardown), and under explore the goal is the brain's -- but not
    a goal someone else has set since.

    3.156.E (D2): a mission that does not explore gets one too, for the trip
    home only: `goals_allowed` refuses every goal until the return phase
    (the search never sees it), and with `clears_keepout` off its end clears
    the robot server's keepout marks only if it sent a goal itself (review:
    the trip home's own goals can leave marks; a mission that never sent
    one did not make the marks on nav2's map and leaves them)."""

    def __init__(self, navigator, is_running: Callable[[], bool],
                 goals_allowed: Optional[Callable[[], bool]] = None,
                 clears_keepout: bool = True,
                 link_check: Optional[Callable[[str], None]] = None,
                 before_motion: Optional[Callable[[str], None]] = None):
        self._nav, self._is_running = navigator, is_running
        self._link_check = link_check           # 3.208, as _HaltGate's
        self._before_motion = before_motion     # 3.252.J, as _HaltGate's
        self._goals_allowed = goals_allowed
        self._clears_keepout = clears_keepout
        self._own: Optional[Tuple[float, float]] = None
        # 3.104: a goal was accepted, or its answer was lost (it may still be
        # driving, the mission's own -- explore's `_send`); a refusal is not.
        self._sent = False
        # The client is closed by whichever finishes last: `end()`, or a
        # goal still on its way when the mission ended -- which must still
        # be able to cancel itself -- or a cancel already past its running
        # check (amendment 6 review: never sent on a closed client).
        self._lock = threading.Lock()
        # 3.136.B amendment 6: every cancel this gate sent, as [n, the goal id
        # of the mission's last accepted goal (None if unknown), the wall time
        # just BEFORE it went out, whether the bridge answered `cancelled`] --
        # recorded once the call returned (one that raised is not counted:
        # whether it reached the bridge is unknown, so an abort after it reads
        # as nav2's, the side that invalidates). The harness judges from
        # nav2's own status whether that goal was still live then. The record
        # adds no read before a cancel (cancel_own's own goal check is 3.76's).
        self._own_id: Optional[str] = None
        self.cancels = collections.deque(maxlen=CANCELS_KEPT)
        self._cancels_n = 0
        self._in_flight = 0
        self._ending = False
        self._closed = False
        self._release_noted = False             # 3.452: in `cancels`, once
        self.done = threading.Event()           # 3.434.F: `_close_if_done` is through

    def set_goal(self, x_m: float, y_m: float) -> dict:
        if self._link_check is not None and self._is_running():
            self._link_check("set_goal")        # 3.208: raises LinkLost
        if (self._before_motion is not None and self._is_running()
                and (self._goals_allowed is None or self._goals_allowed())):
            self._before_motion("set_goal")     # 3.252.J: the start line, once
        with self._lock:
            if not self._is_running() or self._ending:
                return {"accepted": False, "reason": "mission_ended"}
            if self._goals_allowed is not None and not self._goals_allowed():
                return {"accepted": False, "reason": "not_returning"}
            self._in_flight += 1
        try:
            try:
                reply = self._nav.set_goal(x_m, y_m) or {}
            except Exception:
                self._sent = True               # the answer is lost, not the goal
                with self._lock:
                    self._own_id = None         # its id is unknown (amendment 6)
                raise
            if reply.get("accepted"):
                self._sent = True
                self._own = (x_m, y_m)
                with self._lock:
                    self._own_id = reply.get("goal_id")
                if not self._is_running():
                    self._end_own()             # the mission ended while it was on its way
        finally:
            with self._lock:
                self._in_flight -= 1
            self._close_if_done()
        if reply.get("reason") == PERSON_STOP and not reply.get("accepted"):
            # 3.84: a person's Stop latched autonomy off; the mission ends.
            raise StoppedByPerson(reply.get("detail") or "a person pressed Stop")
        if reply.get("reason") == AUTONOMY_LAPSED and not reply.get("accepted"):
            # 3.145: the robot server ended this brain's goal for its silence.
            raise AutonomyLapsed(f"{AUTONOMY_LAPSED}: {reply.get('detail') or ''}")
        if reply.get("reason") in (BATTERY_RESERVE, BATTERY_POWEROFF) and not reply.get("accepted"):
            # 3.137: the battery ladder took autonomy away; the mission ends.
            raise BatteryReserve(f"{reply['reason']}: {reply.get('detail') or ''}")
        if reply.get("reason") == "preempted" and not reply.get("accepted"):
            holder = _PREEMPTED_BY.match(reply.get("detail") or "")
            if holder and driver_priority(holder.group(1)) == DRIVER_MANUAL:
                raise Preempted(reply["detail"])
        return reply

    def get_goal(self) -> dict:
        return self._nav.get_goal()

    def set_hazards(self, spots: list, map_id=None) -> dict:
        """3.239: explore's floor hazards as nav2's keepout discs, while the
        mission runs; a navigator without the call (the sim's) has none."""
        send = getattr(self._nav, "set_hazards", None)
        if send is None:
            return {"accepted": False, "reason": "unsupported"}
        with self._lock:
            if not self._is_running() or self._ending:
                return {"accepted": False, "reason": "mission_ended"}
            self._in_flight += 1
        try:
            return send(spots, map_id=map_id)
        finally:
            with self._lock:
                self._in_flight -= 1
            self._close_if_done()

    def set_speed_limit(self, cap_m_s: float, ttl_s: float, reason: str = "") -> dict:
        """3.244: a speed cap on the chassis for `ttl_s`, while the mission
        runs; a navigator without the call (the sim's) has none."""
        send = getattr(self._nav, "set_speed_limit", None)
        if send is None:
            return {"accepted": False, "reason": "unsupported"}
        with self._lock:
            if not self._is_running() or self._ending:
                return {"accepted": False, "reason": "mission_ended"}
            self._in_flight += 1
        try:
            return send(cap_m_s, ttl_s, reason=reason)
        finally:
            with self._lock:
                self._in_flight -= 1
            self._close_if_done()

    def cancel_goal(self) -> dict:
        # As set_goal: checked and counted in flight under the lock, so the
        # gate's close (and its client's) waits for a cancel already past the
        # check, and none starts once the mission is ending.
        with self._lock:
            if not self._is_running() or self._ending:
                # The goal on the server may be a person's by now; the
                # mission's own is ended by cancel_own().
                return {"cancelled": False, "reason": "mission_ended"}
            self._in_flight += 1
        try:
            return self._sent_cancel()
        finally:
            with self._lock:
                self._in_flight -= 1
            self._close_if_done()

    def _sent_cancel(self) -> dict:
        """The cancel, and its record (amendment 6). Numbered as it is
        appended (in the order the calls returned), so a reader on another
        thread takes entries by number (as explore's `sent`)."""
        with self._lock:
            # Known limit: a send accepted between this read and the bridge
            # taking the cancel is the goal cancelled, recorded under the id
            # before it (the plan's amendment 6).
            gid = self._own_id
        t = round(time.time(), 6)
        reply = self._nav.cancel_goal()
        taken = isinstance(reply, dict) and reply.get("cancelled") is True
        with self._lock:                    # held briefly, never across an HTTP call
            self.cancels.append((self._cancels_n + 1, gid, t, taken))
            self._cancels_n += 1
        return reply

    def cancels_snapshot(self) -> dict:
        """The record, and whether the gate has closed: `end()` ran and no
        goal or cancel is still on its way (a goal's late answer cancels
        itself), so no further cancel can come and every one is recorded."""
        with self._lock:
            return {"cancels": [list(x) for x in self.cancels], "goal_end_done": self._closed}

    @property
    def sent_goal(self) -> bool:
        """3.104: this mission had a goal accepted or lost its answer (never
        cleared): one of its own may still hold the robot."""
        return self._sent

    def own_goal_live(self) -> bool:
        """3.288.B (Thermos): is the goal in progress on the server this
        mission's own last accepted one (`cancel_own`'s test)? A read that
        fails answers False: not known to be its own."""
        own = self._own
        if own is None:
            return False
        try:
            goal = (self._nav.get_goal() or {}).get("goal") or {}
        except Exception as e:  # noqa: BLE001 -- unknown is not its own
            logger.warning("could not read the nav2 goal: %s", e)
            return False
        return (goal.get("state") in ("pending", "active")
                and math.hypot(goal.get("x_m", math.inf) - own[0],
                               goal.get("y_m", math.inf) - own[1]) < OWN_GOAL_TOLERANCE_M)

    def cancel_own(self) -> None:
        own = self._own
        if own is None:
            return
        try:
            goal = (self._nav.get_goal() or {}).get("goal") or {}
            if (goal.get("state") in ("pending", "active")
                    and math.hypot(goal.get("x_m", math.inf) - own[0],
                                   goal.get("y_m", math.inf) - own[1]) < OWN_GOAL_TOLERANCE_M):
                self._sent_cancel()
        except Exception as e:  # noqa: BLE001 -- nothing on the way out may raise (3.55)
            logger.warning("could not end the mission's nav2 goal: %s", e)

    def _end_own(self) -> None:
        """3.452: the mission is over, so its lease is released first, before
        anything that waits on the ROS bridge: that ends its goal in the robot
        server. A cancel only if the lease id was not retired (an older robot
        server, one restarted since the goal, or no answer): it goes by the place alone, so a late one could
        end the next mission's goal there."""
        release = getattr(self._nav, "stop_heartbeat", None)
        t = round(time.time(), 6)
        try:
            retired = release is not None and release() is True
        except Exception as e:  # noqa: BLE001 -- nothing on the way out may raise (3.55)
            logger.warning("could not release the mission's goal lease: %s", e)
            retired = False
        if not retired:
            self.cancel_own()
            return
        with self._lock:
            if self._sent and not self._release_noted:
                self._release_noted = True      # it ended the goal, as a cancel does
                self.cancels.append((self._cancels_n + 1, self._own_id, t, True))
                self._cancels_n += 1

    def end(self) -> None:
        """The mission ended: its lease released and its own goal ended
        (`_end_own`), then the client closed once no goal is on its way. Run
        off the brain's event loop (a Stop runs `_finish` there): the marks'
        clear, and a cancel where one is sent, go through to the ROS bridge."""
        self._end_own()
        with self._lock:
            self._ending = True
        self._close_if_done()

    def _close_if_done(self) -> None:
        with self._lock:
            if not self._ending or self._in_flight or self._closed:
                return
            self._closed = True
        # 3.76 K5.3 (the user, 2026-10-21): the keepout marks the mission's
        # wedges left on nav2's map go with it. Here, by whichever finishes
        # last -- `end()` or a goal still on its way -- so it follows every
        # goal the mission sent, and no mark made under one is left behind.
        mine = self._clears_keepout or self._sent
        clear = getattr(self._nav, "clear_keepout", None) if mine else None
        if clear is not None:
            try:
                clear()
            except Exception as e:  # noqa: BLE001 -- nothing on the way out may raise (3.55)
                logger.warning("could not clear the mission's keepout marks: %s", e)
        closer = getattr(self._nav, "close", None)
        if closer is not None:
            try:
                closer()
            except Exception as e:  # noqa: BLE001
                logger.warning("closing the navigator failed: %s", e)
        self.done.set()


class _HaltGate(RobotInterface):
    """Wraps the robot the agent drives, and cuts movement off the moment
    the mission ends.

    Sensing and stop() always pass through: reading a sensor after the
    mission ends is harmless, and a gate that could block a stop command
    would be worse than no gate at all.
    """

    MOVEMENT = (
        "drive_forward", "reverse", "turn_left", "turn_right",
        "look_left", "look_right", "look_center", "set_wheel_velocity",
    )

    # 3.252.J: the moves that turn the wheels. The pan-tilt's looks move the
    # camera only, and come before the start line is needed.
    WHEELS = ("drive_forward", "reverse", "turn_left", "turn_right", "set_wheel_velocity")

    def __init__(self, robot: RobotInterface, is_running: Callable[[], bool],
                 on_frame: Optional[Callable[[dict], None]] = None,
                 link_check: Optional[Callable[[str], None]] = None,
                 before_motion: Optional[Callable[[str], None]] = None,
                 on_ask: Optional[Callable[[], None]] = None):
        self._robot = robot
        # 3.460.C: called just before a frame is asked for (None: nobody asks).
        self._on_ask = on_ask
        self._is_running = is_running
        # 3.208: raises LinkLost when this tick lost a robot request.
        self._link_check = link_check
        # 3.252.J: called before a wheel move (the runner's start line, which
        # speaks once and may wait); the mission is checked again after it.
        self._before_motion = before_motion
        # 3.46: called with every frame the agent takes, before the agent
        # sees it -- so the inventory reads the pose and scan of the moment
        # the frame was captured, not after the step's move.
        self._on_frame = on_frame

    def _guard(self, name: str):
        if not self._is_running():
            raise MissionHalted(f"mission is over -- refusing {name}")
        if self._link_check is not None:
            self._link_check(name)
        if self._before_motion is not None and name in self.WHEELS:
            self._before_motion(name)
            if not self._is_running():          # ended during the start line
                raise MissionHalted(f"mission is over -- refusing {name}")

    def drive_forward(self, speed: int = 50, duration: float = 0.5) -> dict:
        self._guard("drive_forward")
        return self._robot.drive_forward(speed, duration)

    def reverse(self, speed: int = 50, duration: float = 0.5) -> dict:
        self._guard("reverse")
        return self._robot.reverse(speed, duration)

    def turn_left(self, angle: int = 90) -> dict:
        self._guard("turn_left")
        return self._robot.turn_left(angle)

    def turn_right(self, angle: int = 90) -> dict:
        self._guard("turn_right")
        return self._robot.turn_right(angle)

    # 3.22's guarded verbs, through the gate (found 2026-10-01, PLAN 3.32):
    # without these the safety layer saw the gate's default `verb_plan()`
    # (None) and called the raw verb, so every IN-PROCESS mission ran turns
    # with no pivot vetting (3.19) and forwards checked once, not every
    # period. The deployed path was unaffected -- RemoteRobot has no plan
    # and the robot server guards its own verbs -- but the sim's mission
    # sweeps measured a weaker path than the car's. The loop's motion still
    # goes through `set_wheel_velocity()` below, so a mission that ends
    # mid-verb is still cut off.
    def verb_plan(self, action: str, speed: int = 50, duration: float = 0.5,
                  angle: int = 90):
        self._guard(action)
        return self._robot.verb_plan(action, speed=speed, duration=duration, angle=angle)

    def verb_done(self, action: str, plan: dict, outcome: dict, **kwargs) -> dict:
        return self._robot.verb_done(action, plan, outcome, **kwargs)

    @property
    def stop_count(self) -> int:
        """The body's stop count, so a verb in progress sees a stop() made
        through the gate (3.22's criterion 3)."""
        return getattr(self._robot, "stop_count", 0)

    def lidar_self_box_cm(self):
        """3.229 (3.228 F1): the wrapped body's lidar self box (3.218), so
        the agent's controller -- and `ReturnTrip`, built on it -- judges
        the scan as the robot server does. Without it `_body_self_box()`
        found no method on the gate, the brain's controller had no box, and
        on the Rover the mast read as an obstacle at 0.0 cm: every escape
        and back-off was refused in the brain. None when the body reports
        none (a read, so never gated); the controller still checks it (`SafetyController._set_body`, against the body's own outline)."""
        probe = getattr(type(self._robot), "lidar_self_box_cm", None)
        return self._robot.lidar_self_box_cm() if callable(probe) else None

    def vets_moves_on_server(self) -> bool:
        """3.228.B: the wrapped body's answer (`RemoteRobot`: True), so the
        agent's controller passes an `astern_occluded` REVERSE to the robot
        server that re-vets it. False for a body that does not say so."""
        probe = getattr(type(self._robot), "vets_moves_on_server", None)
        if not callable(probe):
            return False
        try:
            return self._robot.vets_moves_on_server() is True    # review: exactly True
        except Exception:  # noqa: BLE001 -- unknown: the brain refuses, as before
            return False

    def look_left(self) -> dict:
        self._guard("look_left")
        return self._robot.look_left()

    def look_right(self) -> dict:
        self._guard("look_right")
        return self._robot.look_right()

    def look_center(self) -> dict:
        self._guard("look_center")
        return self._robot.look_center()

    def stop(self) -> dict:
        return self._robot.stop()

    def get_camera_frame(self) -> dict:
        if self._on_ask is not None:
            self._on_ask()
        try:
            frame = self._robot.get_camera_frame()
        except (MissionHalted, Preempted):
            raise
        except Exception as e:  # noqa: BLE001 -- 3.153: a failed read is a budgeted fault
            raise CameraUnavailable(str(e)) from e
        if self._on_frame is not None:
            self._on_frame(frame)
        return frame

    def get_distance(self) -> float:
        return self._robot.get_distance()

    def get_depth_grid(self) -> dict:
        # Sensing passes through, same as the two above. Inheriting
        # RobotInterface's all-unusable default here instead would make
        # every mission report that its robot had no depth sensor,
        # whatever it was actually wrapping -- which is why the gate is
        # now one of the backends in tests/test_robot_contract.py.
        return self._robot.get_depth_grid()

    def get_odometry(self) -> dict:
        # Phase B, and the third sensing method to pass through here for
        # the same reason. A gate that inherited the honest no-op would
        # report "this robot cannot measure its own motion" while wrapping
        # one that can -- and a distance-based cold-search interval would
        # then simply never fire, on every mission, silently.
        return self._robot.get_odometry()

    def get_wheel_state(self) -> dict:
        # Phase R2 -- sensing passes through, for the reason every other
        # read above does: a gate that inherited the honest no-op would
        # report "no encoders" while wrapping a robot that has them.
        return self._robot.get_wheel_state()

    def get_scan(self, max_range_m=None) -> dict:
        return self._robot.get_scan(max_range_m=max_range_m)

    def scan_expected(self) -> bool:
        """3.274: the gated body's answer."""
        from robot.interface import scan_expected_of
        return scan_expected_of(self._robot)

    def describe(self):
        """Y7 (3.277): the gated body's description (Y8: the brain's robot is
        `RemoteRobot`, whose answer is `GET /body`; no import of robot.body)."""
        return self._robot.describe()

    def get_battery(self) -> dict:
        return self._robot.get_battery()

    def set_wheel_velocity(self, left_rad_s: float, right_rad_s: float) -> dict:
        # A MOVE, so gated like every other one: a mission that has ended
        # must not be able to start the wheels.
        self._guard("set_wheel_velocity")
        return self._robot.set_wheel_velocity(left_rad_s, right_rad_s)

    def advance(self, dt: float) -> None:
        return self._robot.advance(dt)


def call_with_timeout(fn: Callable, *args, timeout_s: Optional[float] = None,
                      on_start: Optional[Callable[[threading.Thread], None]] = None):
    """Run `fn(*args)`, raising TimeoutError if it outlasts `timeout_s`.

    The call runs on a daemon thread that is abandoned on timeout -- a
    blocking socket read cannot be interrupted from outside, and the
    alternative (leaving it in a pooled executor) would make the *next*
    call queue behind the hung one. Abandoned threads are bounded by the
    consecutive-failure budget, which ends the mission after a few.
    """
    if not timeout_s or timeout_s <= 0:
        return fn(*args)

    box: dict = {}

    def run():
        try:
            box["value"] = fn(*args)
        except BaseException as e:  # noqa: BLE001 -- re-raised on the caller's thread
            box["error"] = e

    # 3.208: the call runs in a copy of the caller's context, so a robot
    # request it makes is counted in the caller's tick (LinkHealth's tally).
    ctx = contextvars.copy_context()
    thread = threading.Thread(target=ctx.run, args=(run,), daemon=True, name="vision-call")
    thread.start()
    if on_start is not None:
        on_start(thread)  # 3.56: a caller that must not start a second call beside it
    thread.join(timeout_s)
    if thread.is_alive():
        raise TimeoutError(f"call exceeded {timeout_s}s")
    if "error" in box:
        raise box["error"]
    return box["value"]


# When the Turns readout calls a mission a spin: at least this many steps in,
# at least this share of them turns, and almost none reversing the one before
# -- i.e. rotating in one direction rather than correcting. Descriptive; it
# changes no decision. The first watched R1 run was 98 turns in 120 steps
# with 0 reversals.
SPIN_MIN_STEPS = 10
SPIN_TURN_SHARE = 0.75
SPIN_MAX_REVERSAL_SHARE = 0.1


LOOK_MATCH_DEG = 15.0    # 3.162: a detection this close to a landmark's bearing is a look at it


# 3.460.C (C1, C10 point 4): a served camera frame may be this old
# (`robot/camera_stream.py` DEFAULT_STALE_S), so the pose read with it is the
# frame's only if the robot has hardly moved since this long before it was asked
# for: at most this much turning (body and camera pan) and path, all counted. Chosen to stay
# under the inventory's MERGE_M with the range error; 3.460.E checks them.
FRAME_AGE_S = 0.5
SIGHT_TURNED_DEG = 5.0
SIGHT_MOVED_M = 0.20
SIGHT_ROUNDING = 1e-6      # 12.3 - 12.1 is over 0.20: takes up a float's rounding, no motion


@dataclass
class Capture:
    """3.460.C: a frame, and the pose and scan read as it was taken."""
    frame: dict
    pose: dict
    scan: dict
    lidar_x_m: float
    pan_deg: float
    step: int
    moving: bool


def _wrap_deg(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


def _look_box(bearing_deg: float, dist_m: float, fov_deg: float) -> list:
    """3.162: the part of a frame to crop for a landmark: fractions of the
    image around its camera bearing, as wide as a 0.5 m thing at its range
    and full height (the inventory has a bearing and a range, no box)."""
    span = 2 * math.tan(math.radians(fov_deg) / 2)
    cx = 0.5 + math.tan(math.radians(bearing_deg)) / span
    half = min(0.4, max(0.08, 0.25 / max(dist_m, 0.2) / span))
    return [round(max(0.0, cx - half), 4), 0.0, round(min(1.0, cx + half), 4), 1.0]


class MissionRunner:
    """One mission's lifecycle, driven a tick at a time from outside."""

    def __init__(
        self,
        robot: RobotInterface,
        target_object: Optional[str] = None,
        target_room: Optional[str] = None,
        mission: Optional[str] = None,
        max_steps: Optional[int] = None,
        min_distance_cm: float = DEFAULT_MIN_DISTANCE_CM,
        policy: str = "frontier",
        vision_fn: Optional[Callable[[dict], dict]] = None,
        vision_timeout_s: float = DEFAULT_VISION_TIMEOUT_S,
        arrival_confirm_timeout_s: float = DEFAULT_ARRIVAL_CONFIRM_TIMEOUT_S,
        max_vision_failures: int = DEFAULT_MAX_VISION_FAILURES,
        max_camera_failures: int = DEFAULT_MAX_CAMERA_FAILURES,
        link_dead_s: float = LINK_DEAD_S,
        link_min_failed_ticks: int = LINK_MIN_FAILED_TICKS,
        link_max_failed_ticks: int = LINK_MAX_FAILED_TICKS,
        world: Optional[WorldInterface] = None,
        stuck_after: Optional[int] = DEFAULT_STUCK_AFTER,
        boxed_in_s: Optional[float] = None,
        navigator=None,
        explore_goal_policy: str = "rule",
        tier_search: str = "cloud",
        clock: Optional[Callable[[], float]] = None,
        idle: Optional[Callable[[float], None]] = None,
        retry_cooldown_s: float = RETRY_COOLDOWN_S,
        retry_limit: int = RETRY_LIMIT,
        inventory: bool = True,
        detections_fn: Optional[Callable[[dict], Optional[list]]] = None,
        watch_list: Optional[Sequence[str]] = None,
        inventory_edge_gate: bool = False,
        inventory_sight: str = "off",
        mission_time_limit_s: Optional[float] = None,
        recharge_resume: bool = False,
        resume_v: float = docking.RESUME_V,
        mission_wall_limit_s: float = docking.WALL_LIMIT_S,
        charge_stall_s: float = docking.CHARGE_STALL_S,
        battery_floor_v: Optional[float] = None,
        vision_max_calls: Optional[int] = None,
        job: str = "find",
        room_label_fn: Optional[Callable[[dict], Optional[str]]] = None,
        room_label_max_calls: Optional[int] = None,
        room_label_mode: str = "spacing",
        room_label_doors: bool = False,
        room_label_timeout_s: Optional[float] = None,
        find_room_labels: bool = False,
        explore_ask_timeout_s: Optional[float] = None,
        explore_hazards: str = "off",
        hazard_eye=None,
        explore_drops: str = "off",
        explore_felt: str = "off",
        explore_floor_range: str = "off",
        floor_camera: Optional[dict] = None,
        arrival_low_target: str = "off",
        explore_held: str = "off",
        explore_climb: str = "off",
        explore_held_keep: str = "off",
        stairs_watch: str = "off",
        stairs_settings: Optional[dict] = None,
        stairs_vlm_fn=None,
        house: Optional[str] = None,
        return_to_dock: bool = False,
        return_wait_s: float = docking.RETURN_WAIT_S,
        room_hint: Optional[dict] = None,
        request: Optional[str] = None,
        room_prior: Optional[dict] = None,
        route_gate: bool = True,
        planner: str = planner_mod.DEFAULT_MODE,
        planner_executor=None,
        planner_fault: Optional[str] = None,
    ):
        if job not in JOBS:
            raise ValueError(f"Unknown job: {job!r}. Known: {', '.join(JOBS)}")
        if tier_search not in TIER_SEARCHES:
            raise ValueError(f"Unknown tier_search: {tier_search!r}. "
                             f"Known: {', '.join(TIER_SEARCHES)}")
        spec = mission_policies.policy_for(policy)    # an unknown name: ValueError
        if spec.needs_vision_fn and vision_fn is None:
            # The default vision_fn is the free sensor-built scene. Running
            # the vision policy on top of it would produce a mission that
            # looks like it used the model and did not.
            raise ValueError(
                f"The {policy} policy needs a vision_fn -- see brain/navigate.py's "
                "vision_fn_for(), which binds a target and the vision service URL"
                " (and brain/tiered.py's tiered_vision_fn_for(), which wraps one)."
            )
        if job == "survey":
            if not spec.runs_survey:
                raise ValueError("A survey runs explore's frontier loop: policy must be "
                                 f"{mission_policies.quoted('runs_survey')}, not {policy!r}")
            if target_object or target_room:
                raise ValueError("A survey has no target: it maps the house and labels "
                                 "its rooms, and never ends Found")
        elif not (target_object or "").strip() and not target_room:
            # 3.176: a blank target is no target (it would match every label
            # in the simulator's substring rule).
            raise ValueError(
                "A mission needs a target_object or a target_room -- otherwise "
                "MissionMemory.is_complete() is never true and it can only end "
                "out of budget."
            )
        if isinstance(target_object, str) and not target_object.strip():
            target_object = None              # beside a target_room: no target
        # 3.176: a find's room hint orders explore's goals by the room
        # policy's prior; never a survey's (no target), never `target_room`.
        room_hint = check_hint(room_hint)
        if room_hint is not None and job != "find":
            raise ValueError("room_hint is for a find (job 'find'), not a survey")

        # 3.190.C: a find's room prior as the brain's start found it
        # (`brain/room_prior.status()`): None with `find_prior_source` off.
        # Its rates sit under this target's key in this mission's own policy
        # object only: the cloud's or the cache's in place of none, or the
        # shipped rates themselves (the same values; a target typed with
        # edge or double spaces then reads them too, review round 2).
        if room_prior is not None:
            room_prior = dict(room_prior)
            if room_prior.get("source") in ("cloud", "cache", "shipped"):
                if job != "find" or not valid_prior_rates(room_prior.get("rates")):
                    raise ValueError("room_prior's rates are for a find, as four types in "
                                     f"[0, 1]; got {room_prior.get('rates')!r} on a {job}")

        self.robot = robot
        # 3.252.J: the spoken lines' record (description only), and the lock
        # that makes the start line once per mission.
        self.speech: dict = {"start": None, "end": None}
        self._say_lock = threading.Lock()
        self._start_said = False
        self._say_thread: Optional[threading.Thread] = None
        self._say_generation: Optional[int] = None
        self.room_hint = room_hint
        self.room_prior = room_prior
        # 3.307.B2: the deliberation tier (brain/planner.py). `off` (the
        # default) builds nothing and the mission is dev's. Built below for an
        # explore search only; `_planner_why` says why one was not.
        if planner not in planner_mod.MODES:
            raise ValueError(f"planner must be one of {planner_mod.MODES}; got {planner!r}")
        self.planner_mode = planner
        self._planner: Optional[planner_mod.Planner] = None
        self._planner_why: Optional[str] = None
        # 3.161: a person's no-go zones for the saved map the mission runs on
        # (house frame) and that map's frame_id; [] is off (`set_nogo`).
        self.nogo_zones: list = []
        self.nogo_frame: Optional[str] = None
        # 3.161.B part 2 (E4): the whole set as stored, and the ids left out
        # of `nogo_zones` for covering this mission's dock (logged once each).
        self._nogo_all: list = []
        self.nogo_dock_refused: list = []
        self._nogo_dock_logged: set = set()
        self._dock_clear: Optional[float] = None     # 3.312: the body's, once read
        self._dock_clear_retry_at = 0.0               # 3.312: a failed read is retried after
        self._dock_read: Optional[tuple] = None      # (dock, frame_id, saved) once `read_dock()` ran
        self._start_read: Optional[dict] = None      # 3.445: once `read_for_start()` ran
        self._dock_frame: Optional[str] = None       # the saved map `_dock` was read on
        self._dock_saved: Optional[dict] = None      # that saved map's own dock, if it names one
        # Review: where a frame's zones come from (the brain's store) and
        # where a set read mid-mission goes (the robot server). Explore asks
        # through `_nogo_lookup` when its pose names a saved map these zones
        # are not for -- a mission started before the pose was usable.
        self.nogo_source: Optional[Callable[[str], list]] = None
        self.nogo_sink: Optional[Callable[[str, list], None]] = None
        # 3.176: the sentence a person typed, kept for the record only.
        self.request = request.strip()[:MAX_REQUEST_CHARS] if isinstance(request, str) and request.strip() else None
        self._explore_policy_name = explore_goal_policy
        # 3.163.B: who started it: None for a person, "schedule:<id>" for a
        # schedule (set by the brain server before start()).
        self.started_by: Optional[str] = None
        # 3.171: the Start this runner was built for (`resume_autonomy()` runs
        # first). Read now: by this mission's end the next Start may have set it.
        self._mission_id = getattr(robot, "mission_id", None)
        self.job = job
        # 3.70 S2: a survey names rooms as it goes -- an ask every 2 m and
        # through every doorway (`spacing`), or one per room (`rooms`), at
        # most `room_label_max_calls` (brain/room_labels.py). The label
        # source defaults to the frame's own `room`, which only a simulated
        # frame carries; on the car it is the cloud (a paid call each).
        # 3.116 amendment 7: no labels for a find whose target's room prior is
        # flat (or missing): they cannot tell its rooms apart and cost it
        # metres, so it asks nothing -- no paid call -- and runs as with the
        # flag off. Decided before anything is built (review).
        self._labels_skipped: Optional[str] = (
            "flat_prior" if (find_room_labels and job == "find"
                             and explore_goal_policy == "rooms"
                             and not flat_prior_ok(target_object)) else None)
        if self._labels_skipped:
            logger.info("find_room_labels: no asks for %r (flat or no room prior)",
                        target_object)
        self.room_labeller = (RoomLabeller(room_label_fn or frame_room,
                                           max_calls=room_label_max_calls,
                                           mode=room_label_mode,
                                           doors=room_label_doors,
                                           clock=lambda: self.clock())
                              if job == "survey" or (find_room_labels and not self._labels_skipped)
                              else None)
        # 3.116.B: a find mission asks as a survey does, on the map coarsened
        # to the room policy's grid, and its labels feed that policy's room
        # types only (the agent's `goal_labels`, below). Useless to any other
        # chooser, and each ask may be a paid call, so refused without one.
        self.find_room_labels = bool(find_room_labels) and job == "find"
        # 3.160.D: a find with no labeller (the flag off, or skipped for a
        # flat prior) still reads the rooms a person named on the saved map,
        # for the same room types (`_name_labels`). Free: it asks nothing.
        self._names_only = (job == "find" and self.room_labeller is None
                            and explore_goal_policy == "rooms")
        self._names_layer: Optional[tuple] = None    # ((coarse key, frame_id, names), coarse map, layer)
        self._person_rooms_read = 0
        self._names_frame: Optional[str] = None      # the saved map last read
        self._names_error_logged = False
        self._goal_layer: Optional[tuple] = None     # ((map key, seeds), coarse map, layer)
        self._coarse_memo: Optional[tuple] = None    # (map key, coarse map)
        self._label_error_logged = False
        # A paid source's own timeout: an ask that could not finish inside
        # what is left of the tick's deadline waits for a later tick (review).
        self.room_label_timeout_s = room_label_timeout_s
        self._tick_began = time.monotonic()
        # WORLD state, and the first consumer `control/` has ever had for it
        # (`PLAN-mapping.md` N1 built the routes; nothing here read them).
        # Optional and defaulting to `NullWorld()` rather than None, so every
        # consumer gets the same honest `usable: False` shape instead of
        # having to branch on a missing object -- the same choice
        # `unusable_odometry()` makes one interface over.
        #
        # The body/world line is why this is a separate argument rather than
        # something read off `robot`: odometry is what the body says about
        # itself, pose is what the world says about the body, and at R5 the
        # two answers come from two different processes.
        self.world = world if world is not None else NullWorld()
        # See BLOCKED. 0 or None switches it off.
        self.stuck_after = stuck_after or 0
        self._refused_forwards = 0
        # 3.432: see BOXED_IN_GAIN_M. `_still_mark` is the (clock, paused, call
        # wait) the last judged step ended at, None after any tick that was no
        # judged step: a wait's time is then never counted as standing still.
        self.boxed_in_s = float(boxed_in_s or 0.0)
        self._still_mark: Optional[tuple] = None
        self._still_from_m: Optional[float] = None
        self._still_s = 0.0
        self._still_refused = 0
        self._call_wait_s = 0.0
        # 3.31: being stuck is retried before it is believed. A wall stays a
        # wall; a person in a doorway moves on. The clock a wait is measured
        # on comes from the robot when it has one -- a simulated body offers
        # `sim_clock()` and `pass_time()`, so an in-process mission waits on
        # sim time at no wall cost -- and is wall time otherwise, with a
        # short sleep per waiting tick (never longer than a tick interval,
        # well inside the brain server's hung-tick deadline). Duck-typed,
        # because `control/` may not import a backend.
        sim_clock = getattr(robot, "sim_clock", None)
        sim_idle = getattr(robot, "pass_time", None)
        simulated = sim_clock is not None and sim_idle is not None
        self.clock = clock or (sim_clock if simulated else time.monotonic)
        self.idle = idle or (sim_idle if simulated else time.sleep)
        self.retry_cooldown_s = retry_cooldown_s
        self.retry_limit = retry_limit
        self._stuck_episodes = 0
        self._cooldown_until: Optional[float] = None
        self._last_wait: Optional[str] = None
        # Metrics shipping. Off unless a URL is configured, which is what
        # keeps tests and laptop runs from POSTing anywhere.
        self.metrics_url = ""
        self.metrics_secret = ""
        self.metrics_config: dict = {}
        self.git_revision = ""
        # 3.46: every object the mission saw. Recorded and reported only --
        # no policy is handed it. `detections_fn` turns a frame into
        # `[{label, bearing_deg}]` or None (no detector ran); the default
        # reads what the frame carries, which today only a sim frame does.
        # `inventory_sink` is set by the brain server: called once with the
        # report when the mission ends, never allowed to fail it.
        # 3.204.B: `inventory_edge_gate` (OFF by default; the user's word
        # turns it on) leaves a detection whose range gate straddles a depth
        # edge unplaced instead of ranging it by the nearer edge.
        # 3.460.C: `on`, a find's inventory is fed by what its on-board
        # detector says of the target (`_hold_capture`, `_join_sight`) and the
        # frame's own detections are not read. Off, here and the brain's
        # default, and for a survey: the path before it, with no read added.
        if inventory_sight not in ("off", "on"):
            raise ValueError(f"inventory_sight must be 'off' or 'on'; got {inventory_sight!r}")
        self.inventory_sight = inventory_sight
        self._sight_on = (inventory_sight == "on" and inventory and job != "survey"
                          and bool(target_object))
        # The inventory's alone: explore's and arrival's switches decide theirs.
        self._sight_camera = ((dict(floor_camera) if floor_camera else floor_camera_of(BRAIN_DEFAULTS))
                              if self._sight_on else None)
        self._capture: Optional[Capture] = None
        self._sight_asked_at: Optional[float] = None     # when the last frame was asked for
        self._sight_odo: collections.deque = collections.deque()    # (clock, path m, heading, pan)
        self._sight_stamp = None                         # `captured_at` of the last frame joined
        self.sight_frames: collections.Counter = collections.Counter()   # what each frame came to
        self.inventory = (Inventory(edge_gap_m=EDGE_GAP_M if inventory_edge_gate else None,
                                    sight=SIGHT_PERCEPTION if self._sight_on else None)
                          if inventory else None)
        self.detections_fn = detections_fn or frame_detections
        # 3.178: the watch list (None: the default five; () : off). Read only
        # by the report's `watch` block: no policy sees it, and the car's
        # perception is not prompted with it until 3.178's B4-B6 are met.
        self.watch_list = watch_list_normalise(watch_list)
        self.inventory_sink: Optional[Callable[[dict], None]] = None
        self._inventory_error_logged = False
        # 3.175.H: whether this mission's inventory save landed, said by the
        # runner so a reader never infers it from the store. Its own lock: the
        # save thread's callback never waits on a tick.
        self._inventory_save = {"state": "none", "mission_id": None, "error": None}
        self._inventory_save_lock = threading.Lock()
        # 3.50.D5: set by the brain server -- the newest saved inventory on a
        # saved map (`InventoryStore.latest_for`), asked once, on the first
        # usable pose with a `frame_id`, to seed this mission's inventory.
        # None (sweeps, harnesses) carries nothing and reads nothing extra.
        self.inventory_prior: Optional[Callable[[str], Optional[dict]]] = None
        # 3.70 S4: the room labels saved with this map, in the inventory
        # report (one file under the saved map's `frame_id`): carried from
        # the chain's head when the inventory seeds, replaced by a survey's
        # own at its end. `inventory_sink_lazy` (the brain server's): the
        # sink takes a callable, so the survey's map read and cut run on the
        # save's thread, never on the event loop a Stop ends on.
        self._labels_block: Optional[dict] = None
        self._label_seen: Optional[tuple] = None    # (the labeller's last map, its frame_id)
        # 3.70 M1: the map this mission runs on, from its first usable pose:
        # the saved map's frame (`frame_id`, the bridge's map_id) and whether
        # it was RELOADED (the pose carries the saved dock only on a matched
        # reload, 3.156.E) or is a new map (a first visit or a fall-back).
        self._saved_map: Optional[dict] = None
        self._pose_read_error_logged = False
        self.inventory_sink_lazy = False
        self._inventory_seeded = False
        self._seed_read_at: Optional[tuple] = None   # (wall, mission clock) of the last read
        self.seed_wall_clock: Callable[[], float] = time.monotonic   # a test may replace it
        self._seed_error_logged = False
        self.policy = policy
        self.mission_policy = spec       # 3.295: what the policy means to this loop
        # 3.70 E4: the budget is a time limit (on `self.clock`, so sim time in
        # process) and a battery floor. The step count is only a backstop
        # derived from the time limit; an explicit `max_steps` (a harness,
        # a sweep) still sets it, and still ends Out of budget.
        if mission_time_limit_s is not None and not math.isfinite(mission_time_limit_s):
            raise ValueError("mission_time_limit_s must be a finite number of seconds")
        self.mission_time_limit_s = (mission_time_limit_s
                                     if mission_time_limit_s and mission_time_limit_s > 0
                                     else None)
        self.battery_floor_v = battery_floor_v if battery_floor_v else None
        # 3.156.B: the return to the dock (D1-D5). Off unless asked: D2's
        # default-on is the brain config's (`return_to_dock`), so every
        # in-process harness keeps today's end. `_dock` is recorded at
        # start; `_pending_end` holds the decided end while the robot drives
        # home (the outcome is decided first and never changed by the
        # return); `_return` is status's `return`.
        self.return_to_dock = bool(return_to_dock)
        self.return_wait_s = return_wait_s
        self._dock: Optional[dict] = None
        self._home: Optional[docking.HomeBudget] = None
        self._return: Optional[dict] = None
        self._return_trip: Optional[docking.ReturnTrip] = None
        self._pending_end: Optional[tuple] = None
        # 3.194: the dock read late. `_dock_odom0` is the odometry at the
        # start (a start-pose dock read later is the dock only while the
        # robot has not moved); `_dock_late_at` the clock of the last read.
        self._dock_odom0: Optional[dict] = None
        self._dock_late_at: Optional[float] = None
        self._dock_moved = False    # latched: a read once showed motion (review)
        # 3.156.D (D7): recharge and resume. Off unless asked (the config's
        # too). `_charging` is the wait on the dock; the decided end stays
        # in `_pending_end` until the pack reaches `resume_v`.
        self.recharge_resume = bool(recharge_resume)
        self.resume_v = resume_v
        self.mission_wall_limit_s = mission_wall_limit_s
        self.charge_stall_s = charge_stall_s
        self._charge_wanted = False
        self._charging: Optional[docking.Charge] = None
        self._charge: Optional[dict] = None     # status's `charge`
        self._charges = 0
        self._charged_s = 0.0
        self._charge_from: Optional[float] = None
        self._charge_probed_at: Optional[float] = None
        self.max_steps = max_steps or derived_max_steps(self.mission_time_limit_s)
        # Under `vision` every step is a paid /navigate call, and a time
        # limit is not a call limit: before 3.70 the 120-step cap bounded
        # both. Counted per call SENT (a failed one may still be billed).
        # `tiered` rations its own calls (`tier_max_calls`); no other policy
        # makes a paid call per step.
        self.vision_max_calls = (vision_max_calls
                                 if spec.paid_call_per_step and vision_max_calls else None)
        self._cloud_calls = 0
        self._started_clock: Optional[float] = None
        self._ended_clock: Optional[float] = None    # elapsed stops at the end
        self._battery_checked_at: Optional[float] = None
        self._battery_v: Optional[float] = None
        self._battery_level: Optional[str] = None
        self._battery_low = 0
        self._battery_low_v: Optional[float] = None     # the last low reading counted
        self._battery_low_at: Optional[float] = None    # ... and when
        # 3.302.B: reads taken (attempts, a failed one included), and the
        # count when the last low reading was counted -- equal means that
        # reading has not had its confirming read yet (`_battery_confirm_wait`).
        self._battery_reads = 0
        self._battery_low_read: Optional[int] = None
        self._battery_confirm_logged: Optional[int] = None
        self._battery_error_logged = False
        # None means "the agent's own sensor-built scene" -- resolved after
        # the agent exists, below, because that scene reads the agent's
        # SafetyController (`ConstrainedAgent.sensed_scene()`).
        self.vision_fn = vision_fn
        self.vision_timeout_s = vision_timeout_s
        self.arrival_confirm_timeout_s = arrival_confirm_timeout_s
        # 3.56: the confirmation thread last started, so a backstop timeout
        # never puts a second call to the cloud beside one still in flight.
        self._confirm_thread: Optional[threading.Thread] = None
        # 3.76 G1: the box a late call that outlived its guard answers into.
        # Its answer was paid for; the next late_ask() takes it rather than
        # paying again.
        self._late_box: Optional[dict] = None
        self.max_vision_failures = max_vision_failures
        self.max_camera_failures = max_camera_failures
        self.link_dead_s = link_dead_s
        self.link_min_failed_ticks = link_min_failed_ticks
        self.link_max_failed_ticks = link_max_failed_ticks
        # 3.88 A: who and where, on every recorded choice; the file is set by
        # the brain server (`choice_log`), and the records kept here as well.
        self.mission_id: Optional[str] = None
        self.house = house
        self.choice_log = None
        self.choices: list = []
        self._choice_error_logged = False
        # 3.99: one line at the mission's end -- did a person step in, and
        # what was it doing then. The file is set by the brain server
        # (`intervention_dir`); None writes nothing. `intervention_done` is
        # set once the line is down (or none is due).
        self.intervention_log = None
        self.intervention: Optional[dict] = None
        self.intervention_done = threading.Event()
        self._intervention_writer: Optional[threading.Thread] = None
        # Set by the brain server when its loop was cancelled by anything but
        # a person's Stop (the process shutting down): no intervention.
        self.loop_cancelled = False
        # A person's own stop of this search (`/mission/stop`, or 3.399.R's
        # same tap met first at the robot server): no late check after it.
        self.operator_stopped = False

        self.memory = MissionMemory(
            mission=mission or ("Survey the house." if job == "survey"
                                else self._default_mission(target_object, target_room)),
            target_object=target_object,
            target_room=target_room,
        )
        # The agent drives a gated robot; self.robot stays the raw one so
        # stop() is never gated. The policy decides which agent class runs;
        # everything else about the mission is identical either way.
        # 3.80.G: explore's goal loop also drives a tiered mission whose
        # search is explore's; its sightings then come from the tiers'
        # perception, never from the frame's simulator detections.
        self.tier_search = tier_search if spec.takes_tier_search else None
        self.explores = spec.explores(self.tier_search)
        if self.find_room_labels and (explore_goal_policy != "rooms" or not self.explores):
            raise ValueError("find_room_labels feeds explore_goal_policy 'rooms' only; "
                             f"got policy {policy!r}, tier_search {tier_search!r}, "
                             f"explore_goal_policy {explore_goal_policy!r}")
        agent_class = spec.agent_class(self.explores)
        extra = {}
        self._navigator: Optional[_GatedNavigator] = None
        if self.explores:
            if navigator is None:
                raise ValueError(f"The {policy} policy's explore search needs a navigator "
                                 "-- nav2's goals (control/remote_navigator.py), "
                                 "PLAN-ros-alignment.md 3.31")
            self._navigator = _GatedNavigator(navigator, self.is_running,
                                              link_check=self._check_link,
                                              before_motion=self._start_line)
            extra = {"navigator": self._navigator, "clock": self.clock,
                     # 3.65 phase 2: "rule" (None) or the learned goal choice.
                     "goal_policy": goal_policy_for(explore_goal_policy)}
            if (room_prior is not None and room_prior.get("rates") is not None
                    and room_prior.get("source") in ("cloud", "cache", "shipped")
                    and getattr(extra["goal_policy"], "rooms", False)):
                # Only goal order changes: the rates sit where the shipped
                # prior's would, and the label-asks rule above stays on the
                # shipped prior (3.190's scope).
                extra["goal_policy"].prior[(target_object or "").lower()] = dict(room_prior["rates"])
            if room_hint is not None:
                extra["room_hint"] = room_hint
            if self.find_room_labels and self.room_labeller is not None:
                extra["goal_labels"] = self._goal_labels
            elif self._names_only:
                extra["goal_labels"] = self._name_labels
            if explore_ask_timeout_s:
                if not spec.asks_by_goal:
                    # A tiered search's questions run on through a pause, and
                    # skipping them breaks its arrival (3.88 A review).
                    raise ValueError("explore_ask_timeout_s (ask mode) is for policy "
                                     f"{mission_policies.quoted('asks_by_goal')} only, "
                                     f"not {policy!r}")
                # 3.88 A: ask mode -- each goal choice waits for a person's
                # pick (POST /mission/explore/pick), and is recorded.
                extra["ask"] = GoalAsk(clock=lambda: self.clock(),
                                       timeout_s=explore_ask_timeout_s)
                extra["choice_sink"] = self._record_choice
            # 3.227 (explore's sightings from on-board perception) and
            # 3.80.G/O (a tiered search's: the tiers', and its tracking
            # switch by name): the policy says (control/mission_policies.py).
            extra.update(spec.explore_extras(vision_fn))
            if planner != "off":
                if "ask" in extra:
                    # A person picks each goal in ask mode: nothing to plan.
                    self._planner_why = "ask mode: a person picks each goal"
                else:
                    # 3.307.B2: a live brain's calls run on a daemon thread
                    # timed on the mission's clock, the one the deadline is
                    # read on (Thermos 5). The simulator's sweeps pass a
                    # SimExecutor; `planner_fault` is the drills' (A8).
                    executor = planner_executor if planner_executor is not None \
                        else planner_mod.ThreadExecutor(clock=lambda: self.clock())
                    self._planner = planner_mod.planner_for(planner, executor=executor,
                                                            fault=planner_fault)
                    extra["planner"] = self._planner
        elif navigator is not None and self.return_to_dock:
            # 3.156.E (D2): no explore search, so the navigator is the trip
            # home's alone: no goal before the return phase, the agent never
            # holds it, and the server's keepout marks are cleared at the end
            # only if the trip home sent a goal.
            self._navigator = _GatedNavigator(
                navigator, self.is_running,
                # The trip home is under way (built in _finish, dropped on a
                # resume): no string of status's to keep in step (review).
                goals_allowed=lambda: self._return_trip is not None,
                clears_keepout=False, link_check=self._check_link,
                before_motion=self._start_line)
        if planner != "off" and not self.explores:
            self._planner_why = "the policy does not search by explore"
        self._gated = _HaltGate(robot, self.is_running,
                                on_frame=self._observe if self.inventory else None,
                                link_check=self._check_link,
                                before_motion=self._start_line,
                                on_ask=self._note_ask if self._sight_on else None)
        self.agent = agent_class(
            self._gated,
            self.memory,
            **extra,
            min_distance_cm=min_distance_cm,
            vision_fn=self._guarded_vision,
            # Handoff 2026-10-02 1a: identity at arrival, under the same
            # B3.2 timeout and failure budget as every other cloud call.
            arrival_confirm_fn=self._judged_confirm,
            world=self.world,
        )
        if hasattr(self.agent, "zone_source"):
            self.agent.zone_source = self._nogo_lookup     # 3.161 review
        # 3.239: floor hazards steer explore (3.237's list and its escape
        # gate) and, through the navigator, nav2. `off` builds nothing, so
        # the mission is exactly what it was. A real camera's eye is owned
        # here from now on, and closed at the end with the policy.
        if explore_hazards not in HAZARD_SOURCES:
            raise ValueError(f"explore_hazards must be one of {tuple(HAZARD_SOURCES)}; "
                             f"got {explore_hazards!r}")
        self.explore_hazards = explore_hazards if self.explores else "off"
        # 3.244: the stairs watch rides on the same list and eye. `off`
        # builds nothing (F1); a VLM confirmer it will not use is closed.
        if stairs_watch not in ("off", "on"):
            raise ValueError(f"stairs_watch must be 'off' or 'on'; got {stairs_watch!r}")
        if explore_drops not in ("off", "on"):
            raise ValueError(f"explore_drops must be 'off' or 'on'; got {explore_drops!r}")
        self.stairs_watch = stairs_watch if self.explores else "off"
        if self.stairs_watch == "off":
            _close_quietly(stairs_vlm_fn)
            stairs_vlm_fn = None
        self.hazard_eye = (hazard_eye if self.explore_hazards in ("camera", "both")
                           or self.stairs_watch == "on" else None)
        if hazard_eye is not None and self.hazard_eye is None:
            _close_quietly(hazard_eye)
        if self.explore_hazards != "off" or self.stairs_watch == "on":
            self.agent.hazards = HazardList()
            self.agent.hazard_sources = HAZARD_SOURCES[self.explore_hazards]
            self.agent.hazard_eye = self.hazard_eye
        # 3.249: the depth camera's drop evidence as hazards (steering only).
        # `off` (this constructor's default: an in-process harness reads no
        # extra grid) builds nothing; the brain's config defaults it `on`.
        self.explore_drops = explore_drops if self.explores else "off"
        if self.explore_drops == "on":
            self.agent.drops = DropConfirm()
        # 3.263: stuck with the wheels turning, a felt obstacle marked and
        # worked around (steering only). `off` (this constructor's default:
        # every in-process harness is as it was) builds nothing; the brain's
        # config defaults it `on`.
        if explore_felt not in ("off", "on"):
            raise ValueError(f"explore_felt must be 'off' or 'on'; got {explore_felt!r}")
        self.explore_felt = explore_felt if self.explores else "off"
        if self.explore_felt == "on":
            self.agent.felt = SlipWatch()
        # 3.365: a target under the lidar's plane ranged by the camera's floor
        # contact, its sightings pinned, its arrival judged on that range.
        # `off` (here and the brain's default) changes nothing.
        if explore_floor_range not in ("off", "on"):
            raise ValueError(f"explore_floor_range must be 'off' or 'on'; got {explore_floor_range!r}")
        self.explore_floor_range = explore_floor_range if self.explores else "off"
        if self.explore_floor_range == "on":
            camera = dict(floor_camera) if floor_camera else floor_camera_of(BRAIN_DEFAULTS)
            logger.info("explore_floor_range on: camera geometry %s (%s)", camera,
                        "given" if floor_camera else "the brain's defaults")
            self.agent.floor_camera = camera
            if getattr(self.agent, "arrival", None) is not None:
                self.agent.arrival.floor_camera = camera
        # 3.374.B: arrival on a target at or under the lidar's height (B2-B5):
        # arrival reads the camera's floor range (not explore's pinning,
        # which stays `explore_floor_range`'s), close-in holds and steps small.
        if arrival_low_target not in ("off", "on"):
            raise ValueError(f"arrival_low_target must be 'off' or 'on'; got {arrival_low_target!r}")
        arrival = getattr(self.agent, "arrival", None)
        self.arrival_low_target = (arrival_low_target if self.explores and arrival is not None
                                   else "off")
        if self.arrival_low_target == "on":
            camera = dict(floor_camera) if floor_camera else floor_camera_of(BRAIN_DEFAULTS)
            logger.info("arrival_low_target on: camera geometry %s (%s)", camera,
                        "given" if floor_camera else "the brain's defaults")
            arrival.floor_camera = arrival.floor_camera or camera
            arrival.low_target = True
            arrival.mission_fn = lambda: self.mission_id or getattr(self, "report_id", None)
            self.agent.low_target = True
        # 3.230.C: driven and held (traction-stuck) read from the robot
        # server's `held`, and own straight moves the wheels did not carry
        # out, marked as felt obstacles. `off` (here and the brain's default)
        # builds nothing.
        if explore_held not in ("off", "on"):
            raise ValueError(f"explore_held must be 'off' or 'on'; got {explore_held!r}")
        self.explore_held = explore_held if self.explores else "off"
        if self.explore_held == "on":
            self.agent.held_on = True
        # 3.230.C: one bounded climb before the mark (needs explore_held).
        if explore_climb not in ("off", "on"):
            raise ValueError(f"explore_climb must be 'off' or 'on'; got {explore_climb!r}")
        self.explore_climb = explore_climb if self.explore_held == "on" else "off"
        if self.explore_climb == "on":
            self.agent.climb_on = True
        # 3.230.D: a held mark kept with the map (needs explore_held). The
        # brain server gives the agent its `held_sink`; without one nothing
        # is saved.
        if explore_held_keep not in ("off", "on"):
            raise ValueError(f"explore_held_keep must be 'off' or 'on'; got {explore_held_keep!r}")
        self.explore_held_keep = explore_held_keep if self.explore_held == "on" else "off"
        if self.explore_held_keep == "on":
            self.agent.held_keep = True
        self.stairs = None
        if self.stairs_watch == "on":
            self.stairs = StairsWatch(**(stairs_settings or {}), vlm_fn=stairs_vlm_fn)
            self.agent.stairs = self.stairs
            self.agent.stairs_classes = STAIRS_CLASSES
        if self.vision_fn is None:
            # The UNGATED agent method is fine here: a scene only reads
            # sensors, and `_HaltGate` exists to stop moves, not reads.
            self.vision_fn = self.agent.sensed_scene
        elif callable(getattr(self.vision_fn, "bind_base", None)):
            # 3.227: perception for plain explore adds to the agent's own
            # sensor scene, which exists only now (same reason as above).
            self.vision_fn.bind_base(self.agent.sensed_scene)
        # 3.227: an arrival plain explore cannot judge (no identity tier):
        # the readout and frame it ends `arrived_unconfirmed` on.
        self._untiered_arrival: Optional[tuple] = None

        self._lock = threading.RLock()
        self._running = False
        self._outcome = IDLE
        # 3.70: why it ended, who cancelled it, and where it looked.
        self._end_reason: Optional[str] = None
        # 3.105.B: a fault ending's name as a field, never only prose
        # (`nav2_stuck`); None for every other ending.
        self._end_code: Optional[str] = None
        self._cancelled_by: Optional[str] = None
        # 3.373.I: how a cancel reached the brain (`brain.intervention_log`'s
        # VIA_*), and the reason a person gave with it: `cancel_reason` is
        # the brain server's to set before its Stop, `_cancel_reason` the end's.
        self._end_via: Optional[str] = None
        self.cancel_reason: Optional[str] = None
        self._cancel_reason: Optional[str] = None
        # 3.373.I: each time a person stepped in, for the record's counts.
        self.interventions: list = []
        self._report: Optional[dict] = None
        self._last_tick_at = None
        self._ticks = 0
        self._started_at = None
        self._error: Optional[str] = None
        self._vision_failures = 0
        self._camera_failures = 0
        self._link_failures = 0
        # 3.208: the robot's LinkHealth (RemoteRobot's; None for an
        # in-process body, which has no link). Duck-typed: control/ reads it.
        self._link = getattr(robot, "link", None)
        self._link_tally = None                      # this step tick's LinkTally
        self._link_answers_seen: Optional[int] = None
        self._link_answered_at: Optional[float] = None
        self._link_paused_at: float = 0.0            # _paused_s() when that was set
        # 3.288.B: a person holding the robot (None when not paused): who,
        # since when (runner clock), the refusal's words. Closed holds add
        # to `_held_s`; `_holds` counts them, the open one included.
        self._held: Optional[dict] = None
        self._held_s = 0.0
        self._holds = 0
        self._held_probe_at = 0.0
        # 3.288.E: of `_held_s`, the holds opened on the charger (already
        # paused as the charge's time: counted once); the last closed hold.
        self._held_charging_s = 0.0
        self._last_hold_s = 0.0
        self._charge_again = False      # 3.288.E: the next charge is the cycle a hold interrupted
        self._reserve_hold: Optional[dict] = None    # 3.288.E: this hold's Reserve record
        # 3.353.F: the route-health gate (module constants above). Armed by a
        # step that came back not executed; `_route_hold` is the open hold
        # (since, probe_at, age) or None; closed holds add to `_route_held_s`.
        self.route_gate = bool(route_gate)
        self._route_get_health = getattr(robot, "get_health", None)
        self._route_armed = False
        self._route_hold: Optional[dict] = None
        self._route_held_s = 0.0
        self._route_holds = 0
        # 3.288.D: a hold opened once the find was confirmed (any so far, for
        # the status and the report); `_rejudge_due` until its release is
        # handled; `_rejudge` (the confirmed verdict, its place under
        # CONFIRMED_PLACE) while the arrival is judged afresh.
        self._held_since_confirm = False
        self._rejudge_due = False
        self._rejudge: Optional[dict] = None
        self._failed_arrival: Optional[dict] = None
        # 3.53: the frame that arrival was judged on, held with it, and kept
        # by _finish for a late confirmation (control/reconfirm.py).
        self._failed_arrival_frame: Optional[dict] = None
        self._arrival_frame: Optional[dict] = None
        # 3.162: what the mission saw, for its report. `saw_sink` is set by the
        # brain server and called once, at `_end`; unset (every in-process
        # harness) nothing is held. Frames are held by reference, MAX_THUMBS
        # at most: the best look at each landmark.
        self.saw_sink: Optional[Callable[[dict], None]] = None
        self.report_id: Optional[str] = None
        self._judged_frame: Optional[dict] = None
        self._last_seen_frame: Optional[dict] = None
        self._saw_looks: dict = {}
        self._late: Optional[dict] = None
        self._metrics_row: Optional[dict] = None
        self._metrics_thread: Optional[threading.Thread] = None
        self._late_ship_thread: Optional[threading.Thread] = None
        # Set as _finish's LAST act -- after the policy is closed and the
        # metrics row built -- so a late check never starts beside them.
        self.finished = threading.Event()
        # 3.448: how the END's `/stop` went. A stop in mid-mission writes nothing here.
        self.end_stop = StopSent()
        # 3.70: set once `status.report` is final (built, or none is due).
        self.report_done = threading.Event()
        # 3.359: the end-of-mission debrief. The recorder is built at start;
        # `debrief_done` is set once `status.debrief` is final (built, or the
        # mission never started); `debrief_sink(debrief, frames)` saves it.
        self._db: Optional[debrief_mod.DebriefRecorder] = None
        self._db_lock = threading.Lock()
        self._db_closed = False
        self._db_step: Optional[tuple] = None
        self._db_phase: Optional[str] = None
        self._db_error_logged = False
        self._debrief: Optional[dict] = None
        self.debrief_done = threading.Event()
        self.debrief_sink: Optional[Callable] = None
        self._last_action: Optional[str] = None
        # R1's readout (PLAN-ros-alignment.md). How many turns the mission
        # has made, how many REVERSED the one before (LEFT straight after
        # RIGHT or the reverse -- the flicker P25 measured by hand), and how
        # far the last one was sized to. Reversals and distance closed are
        # the honest pair; `median_command_run` alone rewards a spin.
        self._turns = 0
        self._reversals = 0
        self._last_turn: Optional[str] = None
        self._last_turn_deg: Optional[int] = None
        self._last_reasoning: Optional[str] = None
        # Phase P2's readouts, and the only thing in this file that knows
        # a tier exists at all. Both are whatever the last scene carried
        # under `_tier` / `_perception` -- copied, never computed here, so
        # `control/` stays free of perception logic (2.6) and a policy
        # that publishes neither simply leaves them null. `vision` does
        # exactly that, which is what makes an absent readout mean
        # "this policy has no perception tier" rather than "it failed".
        self._tier: Optional[dict] = None
        self._perception: Optional[dict] = None
        # 3.11's arrival readout -- the range at the target's bearing and the
        # streak -- copied from the scene like the two above.
        self._arrival: Optional[dict] = None
        self._last_frame_seq: Optional[int] = None
        # 3.275: what was read from the last analysed frame (brain/reading.py).
        self.reading = reading_mod.ReadingHolder()
        # 3.90 E: the decision taken on each recent frame, by the robot's
        # frame seq, for the stream recorder (control/stream_recorder.py) to
        # file beside the frame it was taken on. Bounded: a recorder more
        # than this many decisions behind files the rest as not perceived.
        self._decisions: "collections.OrderedDict[int, dict]" = collections.OrderedDict()
        self._decisions_lock = threading.Lock()
        self._last_decided = None          # (boot_id, seq) of the newest decision
        # 3.91 A: cloud answers taken at the end that no decision carried.
        self.unfiled_cloud_answers: list = []
        # 3.373.B: the mission's recorder (control/stream_recorder.py's
        # MissionRecorder), set by the brain before start; None records nothing.
        self.record_sink = None
        # 3.373.L: what the policy read this tick, for its step row. Put
        # around the agent's reads at the first tick with a recorder.
        self._reads: Optional[TickReads] = None
        self._reads_failed = False
        # Explore events already recorded, by identity; the list keeps them
        # alive, so an id is never reused while it is here (review: the
        # agent trims its own list, which lost the last-recorded marker).
        self._record_events: list = []
        # 3.373.I: the odometry this tick's vision call read (None: none), and
        # the pose dict last recorded (a stalled camera hands the same frame
        # back with the old one still on it).
        self._tick_odometry: Optional[dict] = None
        self._record_pose: Optional[dict] = None
        self._tick_times: collections.deque = collections.deque(maxlen=TICK_TIMES_KEPT)
        # 3.373.H: when the tick in flight began (None between ticks) and when
        # the mission ended, both monotonic and under `_lock`.
        self._tick_open: Optional[float] = None
        self._ended_mono: Optional[float] = None
        self._log: list = []
        self._camera_centred = False

    # ---------- lifecycle ----------

    def read_dock(self, pose: Optional[dict] = None) -> Optional[dict]:
        """The dock this mission's trip home will drive to, from `pose` (read
        now when not given), kept for `start()` (3.161.B part 2: the brain
        passes the pose it read the saved map's frame from, so the zones the
        robot server is sent at the start already leave out one over it).
        The saved map's dock is kept too, return or not (E2)."""
        found = None
        try:
            pose = self.world.get_pose() if pose is None else pose
            found = docking.dock_from_pose(pose)
        except Exception as e:  # noqa: BLE001 -- no dock pose: the return is skipped, never guessed
            logger.warning("dock pose not read at start: %s", e)
        frame = (pose or {}).get("frame_id") if found else None
        saved = found if found and found.get("source") == docking.SAVED_MAP else None
        dock = found if self.return_to_dock else None
        with self._lock:
            self._dock_read = (dock, frame, saved)
        if self._nogo_all:
            self._apply_nogo()
        return dock

    DOCK_CLEAR_RETRY_S = 5.0

    def _dock_clear_m(self) -> Optional[float]:
        """3.312: how far a zone must keep from the dock's last leg -- the
        body's circumscribed radius (`nogo.dock_clear_m`), its footprint read
        through `describe()` (`GET /body` on `RemoteRobot`) once and kept (a
        body does not change while it runs). Called outside `_lock` (a first
        read is a network call). None when the body cannot be read: no zone
        is then left out for the dock (as when no dock is known), so every
        zone a person drew stays in force; logged once, asked again at most
        every DOCK_CLEAR_RETRY_S (`_nogo_clear_retry()`, from the tick,
        splits the zones again once it is read)."""
        if self._dock_clear is None and time.monotonic() >= self._dock_clear_retry_at:
            try:
                self._dock_clear = nogo.dock_clear_m(self.robot.describe().footprint)
            except Exception as exc:  # noqa: BLE001 -- keep the zones, say so
                self._dock_clear_retry_at = time.monotonic() + self.DOCK_CLEAR_RETRY_S
                if not getattr(self, "_dock_clear_logged", False):
                    self._dock_clear_logged = True
                    self._log_line(f"no-go zones: the body's description cannot be read "
                                   f"({exc}); none is left out for the dock until it can be")
        return self._dock_clear

    def _nogo_clear_retry(self) -> None:
        """3.312 (review): zones applied while the body could not be read
        are split for the dock again once it can be, so a moment's outage at
        the start does not keep a zone over the dock in force all mission."""
        if self._dock_clear is None and self._nogo_all and self._dock_clear_m() is not None:
            self._log_line("no-go zones: the body's description is read; zones split "
                           "for the dock again")
            before = [z["id"] for z in self.nogo_zones]
            self._apply_nogo()
            if self.nogo_sink is not None and [z["id"] for z in self.nogo_zones] != before:
                self.nogo_sink(self.nogo_frame, list(self.nogo_zones))   # the robot server too

    def _nogo_dock(self) -> Optional[dict]:
        """E2/E4: the dock a zone must keep clear of -- the one the trip home
        drives to when it can run (the return on, a navigator to drive it),
        else the saved map's; and only for zones on the saved map it was read
        on (review: another frame is another map's coordinates)."""
        if self._outcome != IDLE:              # started: the dock it recorded
            dock, frame, saved = self._dock, self._dock_frame, self._dock_saved
        else:
            dock, frame, saved = self._dock_read or (None, None, None)
        if not self.return_to_dock or self._navigator is None:
            dock = saved
        if dock is None or self.nogo_frame is None or frame != self.nogo_frame:
            return None
        return dock

    def _odometry(self) -> Optional[dict]:
        """The wheel odometry when usable, else None (never raises)."""
        try:
            odo = self.robot.get_odometry() or {}
            if odo.get("usable") and odo.get("distance_m") is not None \
                    and odo.get("heading_deg") is not None:
                return {"distance_m": float(odo["distance_m"]),
                        "heading_deg": float(odo["heading_deg"])}
        except Exception as e:  # noqa: BLE001 -- no odometry: a start pose is never read late
            logger.warning("odometry not read: %s", e)
        return None

    def _not_moved(self) -> bool:
        """3.194: the robot is where it started -- under LATE_DOCK_MOVED_M of
        path and LATE_DOCK_TURNED_DEG of heading since `start()`, both read.
        Unknown counts as moved, and so does a path that shrank (the robot
        server restarted: its odometry starts again from 0). Once a read
        shows motion it stays moved (review: a restart after a move would
        otherwise read as never having left)."""
        if self._dock_moved:
            return False
        now, then = self._odometry(), self._dock_odom0
        if now is None or then is None:
            return False
        path = now["distance_m"] - then["distance_m"]
        turned = abs((now["heading_deg"] - then["heading_deg"] + 180.0) % 360.0 - 180.0)
        if path < 0 or path >= LATE_DOCK_MOVED_M or turned >= LATE_DOCK_TURNED_DEG:
            self._dock_moved = True
            return False
        return True

    def _late_dock(self, force: bool = False) -> None:
        """3.194: a dock the start could not read (the pose not usable yet),
        read now. The saved map's dock is the dock whenever it is read; a
        start pose only while the robot has not moved (`_not_moved`). Else
        nothing: the return stays `no_dock`, never guessed (D1). At most once
        a LATE_DOCK_EVERY_S unless `force` (an end that goes home: before the
        wheels stop, so it takes the saved map's dock only -- no odometry read
        -- review). Every pose read is bounded by POSE_READ_S, and each
        unforced try samples the odometry first, so motion latches
        `_dock_moved` within a try of happening (Thermos). With no
        navigator the return can only be `no_nav2`: nothing is read."""
        if not self.return_to_dock or self._dock is not None or self._pending_end is not None \
                or self._started_clock is None or self._navigator is None or not self._running \
                or self._ended():
            return
        now = self.clock()
        if not force and self._dock_late_at is not None \
                and now - self._dock_late_at < LATE_DOCK_EVERY_S:
            return
        self._dock_late_at = now
        if not force and not self._dock_moved:
            self._not_moved()           # Thermos: sample every try, so a move latches
        try:
            pose = call_with_timeout(self.world.get_pose, timeout_s=POSE_READ_S)
            found = docking.dock_from_pose(pose)
        except Exception as e:  # noqa: BLE001 -- unread (or timed out): try again later
            logger.warning("late dock: the pose was not read: %s", e)
            return
        if found is None:
            return
        saved = found if found.get("source") == docking.SAVED_MAP else None
        if saved is None and (force or not self._not_moved()):
            return                      # a start pose away from the start: not the dock
        frame = pose.get("frame_id")
        before = [z["id"] for z in self.nogo_zones]
        with self._lock:
            if self._dock is not None or self._pending_end is not None or self._ended():
                return
            late_s = round(now - self._started_clock, 1)
            dock = {**found, "late_s": late_s}
            self._dock, self._dock_frame, self._dock_saved = dock, frame, saved
            self._dock_read = (dock, frame, saved)
            self._home = docking.HomeBudget(dock, pass_m=self._pass_m)
            self._log_line(f"dock read late ({late_s:g} s after the start, source "
                           f"{found['source']}): the trip home drives to it")
        if self._nogo_all:
            self._apply_nogo()          # E4: the dock is known now
            if self.nogo_sink is not None and [z["id"] for z in self.nogo_zones] != before:
                self.nogo_sink(self.nogo_frame, list(self.nogo_zones))

    def read_for_start(self) -> None:
        """3.445: everything `start()` still needs from the robot server, asked
        here: the pose when none named a dock yet, the body when zones wait for
        it, the odometry when the dock is still unknown. The brain calls it off
        its event loop, and `start()` then asks nothing: a read that failed or
        timed out stays unread (the ticks ask for the pose and the body again;
        an odometry unread here leaves only a saved map's dock to be read
        late). A caller without an event loop need not call it."""
        before = [z["id"] for z in self.nogo_zones]
        read = self._dock_read
        if (self.return_to_dock and (read is None or read[0] is None)) or (
                read is None and self._nogo_all):
            self.read_dock()            # not read, or read unusable: once more
        elif self._nogo_all:
            self._dock_clear_m()        # `read_dock()` asks for it too
        dock = (self._dock_read or (None,))[0]
        self._start_read = {"before": before,
                            "odometry": self._odometry() if self._dock_is_late(dock) else None}

    def _dock_is_late(self, dock: Optional[dict]) -> bool:
        """3.194: a trip home is wanted and can be driven, its dock unknown."""
        return self.return_to_dock and dock is None and self._navigator is not None

    def start(self) -> None:
        if self._start_read is None:
            self.read_for_start()
        before = self._start_read["before"]
        dock, frame, saved = self._dock_read or (None, None, None)
        with self._lock:
            if self._running:
                raise RuntimeError("Mission already running")
            if self._outcome != IDLE:
                raise RuntimeError("A MissionRunner runs one mission; build a new one")
            self._running = True
            self._outcome = RUNNING
            self._started_at = time.monotonic()
            # 3.252.J (review): a newer start stops an older end line's retries.
            with MissionRunner._say_gen_lock:
                MissionRunner._say_gen += 1
                self._say_generation = MissionRunner._say_gen
            self._started_clock = self.clock()
            self._db_begin()
            # 3.208: the link's silence is counted from here at the latest.
            self._link_answered_at = self._started_clock
            self._link_paused_at = 0.0
            self._link_answers_seen = self._link.counts()[0] if self._link is not None else None
            self._last_tick_at = time.monotonic()
            limits = [f"step backstop {self.max_steps}"]
            if self.mission_time_limit_s:
                limits.insert(0, f"time limit {self.mission_time_limit_s:g} s")
            if self.battery_floor_v:
                limits.append(f"battery floor {self.battery_floor_v:g} V")
            if self.vision_max_calls:
                limits.append(f"cloud call cap {self.vision_max_calls}")
            self._dock, self._dock_frame, self._dock_saved = dock, frame, saved
            self._home = (docking.HomeBudget(dock, pass_m=self._pass_m)
                          if dock is not None else None)
            self._log_line(f"mission started: {self.memory.mission} ({', '.join(limits)})")
            if self._dock_is_late(dock):
                self._dock_odom0 = self._start_read["odometry"]
                self._dock_late_at = self.clock()
                self._log_line("dock not known at the start (no usable pose): "
                               "read again while the search runs")
        if self._nogo_all:
            self._apply_nogo(ask=False)     # E4: the dock is known now
            if self.nogo_sink is not None and [z["id"] for z in self.nogo_zones] != before:
                self.nogo_sink(self.nogo_frame, list(self.nogo_zones))   # the robot server too

    def tick(self) -> bool:
        """Advance the mission by one agent step. Returns True while the
        mission is still running, so a caller can `while runner.tick():`.
        3.156: an end that sends the robot home leaves it running (the
        return is the mission's last phase), so the answer is read after
        the step, not taken from the path that decided the end."""
        with self._lock:
            # 3.373.H: begun under the lock the end takes, so no tick begins
            # after the end and a tick in flight at the end is counted there.
            if not self._running:
                return False
            self._tick_began = self._tick_open = began = time.monotonic()
        # 3.359: what this tick is, read before it runs, for the time buckets.
        phase = (debrief_mod.CHARGING if self._charging is not None
                 else debrief_mod.RETURNING if self._pending_end is not None
                 else debrief_mod.HELD if self._held is not None
                 else debrief_mod.COOLDOWN if self._cooldown_until is not None else None)
        self._db_step = None
        try:
            return self._tick_body()
        finally:
            self._db_spend(phase)
            # 3.373.B C2: each tick's own time, recording on or off: every
            # tick (a hold's or a charge's too), from its own start, so a
            # tick abandoned as hung that returns late times itself (review).
            took = time.monotonic() - began
            with self._lock:
                self._tick_times.append(took)
                if self._tick_open == began:        # its own mark only (review)
                    self._tick_open = None

    def _tick_body(self) -> bool:
        if self._charging is not None:
            return self._charge_tick()
        if self._pending_end is not None:
            return self._return_tick()
        self._nogo_clear_retry()
        # 3.208: this step tick's own tally of unanswered robot requests (its
        # context: this thread and the vision call's). Only a step tick is
        # gated on it (the trip home and the charge wait are not).
        token = None
        if self._link is not None:
            self._link_tally, token = self._link.begin_tick()
        try:
            self._step_tick()
        finally:
            if self._reads is not None:
                self._reads.take()          # 3.373.L: a tick with no row leaves none open
            self._link_tally = None
            if token is not None:
                self._link.end_tick(token)
        return self._running

    def _complete(self) -> bool:
        """The target (or room) is reached: hear a person first (3.104),
        then end found. A person holding the robot pauses the end (3.288.B);
        it is decided again when they let go."""
        try:
            self._hear_a_person()
        except Preempted as e:
            self._finish_preempted(e)
            return False
        self._finish(FOUND if self.memory.found else ROOM_REACHED, self.memory.summary())
        return False

    def _still_reset(self) -> None:
        self._still_mark = self._still_from_m = None
        self._still_s, self._still_refused = 0.0, 0

    def _boxed_in(self, result, mark: Optional[tuple]) -> Optional[str]:
        """3.432: this step's part in the time the robot gained nothing, and
        the end's words once that is `boxed_in_s`; None while it is not.

        `mark` is where the last judged step ended, or None when a tick that
        was a wait on purpose lay between (a cooldown, a person's hold, the
        charger, a pick's question, a dead command route): that time is not
        counted. Nor is a WAIT (explore's nav2 goal, or its own cooldowns), a
        step with a cloud answer owed, one the server refused while it read
        the battery at rest, or the time a model call took.

        The odometry is read only on a refused step, which is the only one the
        rule ends on: the path length only grows, so a gain made since is seen
        there. A body with no odometry (a phone walk, a replay) is not judged:
        "did not move" cannot be told from "cannot say"."""
        if not self.boxed_in_s or not self.mission_policy.ends_boxed_in:
            return None
        detail = str(result.detail)
        if (result.action == "WAIT" or (self._tier or {}).get("in_flight")
                or detail.startswith(BATTERY_CHECK)):
            return None
        now, paused, calls = self.clock(), self._paused_s(), self._call_wait_s
        self._still_mark = (now, paused, calls)
        if mark is not None:
            self._still_s += max(0.0, now - mark[0] - (paused - mark[1]) - (calls - mark[2]))
        if result.executed:
            return None
        path = (self._odometry() or {}).get("distance_m")
        if path is None or not math.isfinite(path):
            return None             # one lost read is no gain: the next one tells
        gained = None if self._still_from_m is None else path - self._still_from_m
        if gained is None or not 0.0 <= gained < BOXED_IN_GAIN_M:
            # The first refusal, a gain, or a path that shrank (the robot
            # server restarted): the stretch begins here.
            self._still_from_m, self._still_s, self._still_refused = path, 0.0, 1
            return None
        self._still_refused += 1
        if self._still_s < self.boxed_in_s or self._still_refused < BOXED_IN_REFUSED:
            return None
        return (f"boxed in: nothing gained for {self._still_s:.0f} s (moved "
                f"{gained * 100:.0f} cm) while {self._still_refused} moves were refused; "
                f"the last was {result.action}: {detail}")

    def _step_tick(self) -> bool:
        # 3.432: only a judged step puts the mark back.
        still_mark, self._still_mark = self._still_mark, None
        if self._held is not None:
            # 3.288.B: before the budget, the dock and the cooldown -- a
            # paused mission is not timed (no limit on a hold) and sends the
            # robot nothing, not even the stop an end would send under the
            # person's hand.
            if not self._held_tick():
                return False
            if self._rejudge_due:
                # 3.288.D: held since the identity was confirmed -- the person
                # may have driven it away. The arrival is judged afresh (the
                # step runs now); a find no rule can re-judge ends as before.
                self._rejudge_due = False
                if not self._reopen_find():
                    return self._complete()
            elif self.memory.is_complete():
                return self._complete()

        # The step backstop is checked at the END of a tick, below, where
        # _finish() then sets _running False -- so a duplicate check here
        # could never fire, and a second copy of the rule is one that can
        # drift from the real one. Removed after coverage showed it
        # unreachable rather than untested.
        #
        # 3.70 E4: the time limit and the battery floor are checked here,
        # BEFORE a step, so a tick that starts past the limit moves nothing
        # -- and at the end as well, so the mission ends within one tick of it.
        if self._out_of_budget():
            return False
        if self._battery_confirm_wait():
            # 3.302.B: one low reading waits for its confirming read here,
            # moving nothing, rather than across a step (E4's 2 s).
            return self._running
        self._late_dock()
        if self._cooldown_until is not None:
            # 3.31: waiting out a stuck retry. Nothing moves; time passes.
            remaining = self._cooldown_until - self.clock()
            if remaining > 0:
                with self._lock:
                    self._last_tick_at = time.monotonic()
                self.idle(min(0.25, remaining))
                return self._running
            self._cooldown_until = None
            self._log_line(f"retrying after cooldown (episode {self._stuck_episodes} "
                           f"of {self.retry_limit})")
        if self._route_gate_holds():
            # 3.353.F: the board's command route delivers nothing: no step.
            return self._running

        try:
            if self._ticks == 0 and not self._camera_centred:
                # 3.20. A mission that ended mid-peek leaves the camera
                # panned, and this policy's first frame, depth grid and scene
                # would be cast 90 degrees off its heading. Centred here, on
                # the first tick and through the gate -- not at the end of the
                # last mission, which by then may no longer hold authority --
                # and not counted as a step: it is not a decision.
                # 3.208: marked done only once it returned, so a centring lost
                # to the link is tried on the next tick. An absolute pan, not
                # a decided move: sent twice it is the same as once.
                self._gated.look_center()
                self._camera_centred = True
            self._tick_odometry = None      # 3.373.I: this tick's own, or none
            self._begin_reads()
            result = self.agent.step()
        except MissionHalted:
            # stop()/abort() landed while this tick was in flight. The
            # gate refused the action, which is the point.
            return False
        except VisionUnavailable as e:
            if self._is_link_failure(e):     # 3.208: a lost robot read inside it
                return self._handle_link_failure(e)
            return self._handle_vision_failure(e)
        except CameraUnavailable as e:
            if self._is_link_failure(e):     # 3.208: no answer, not a 503
                return self._handle_link_failure(e)
            return self._handle_camera_failure(e)
        except Preempted as e:
            # Phase M4. Not counted against any budget and not retried:
            # a preemption is not a transient fault, it is the answer to
            # "who is driving", and it will keep being the answer for as
            # long as the person keeps tapping. 3.288.B: a PERSON's take-over
            # pauses the mission (`_hold`, no stop sent: the person is
            # driving); any other refusal of authority ends it, and _finish()
            # stops the car -- a stop from the loser of an arbitration is one
            # more command from a driver that has been outranked, and the
            # server refuses nobody's stop.
            self._finish_preempted(e)
            return False
        except (Nav2Stuck, RosDown) as e:
            # 3.105.B: nav2 never came up (or never came back); the bridge
            # said so after NAV2_STUCK_S. 3.385.E G3: or ROS is down by the
            # robot server's own pulse (3.24 G3), as a refused `/action`
            # ends it. Not a link failure, not a blip.
            self._finish(FAILED, f"{e.code}: {e}", code=e.code)
            return False
        except Exception as e:  # noqa: BLE001
            if self._is_link_failure(e):
                # 3.208: a robot request with no answer, or the gate's
                # refusal after one -- budgeted; nothing is re-sent.
                return self._handle_link_failure(e)
            # Anything else -- a dead robot link, a backend fault -- is a
            # reason to stop the car, not to keep looping blind.
            logger.exception("mission step failed")
            self._finish(FAILED, f"step failed: {e}")
            return False

        with self._lock:
            if not self._running:
                # stop()/abort() landed while the step was in flight.
                return False
            # Phase M5. When a tick last COMPLETED, which is what a health
            # verdict needs and what no other field here reports. `step`
            # advancing is the same fact, but only if you sample it twice
            # and know how long you waited; this is one number a health
            # check can compare against a deadline it already has.
            self._last_tick_at = time.monotonic()
            self._ticks += 1
            self._vision_failures = 0
            self._camera_failures = 0
            link_end = self._link_tick_done()
            self._failed_arrival = None
            self._failed_arrival_frame = None
            self._last_action = result.action
            self._last_reasoning = self._describe(result)
            if self.explores:
                # The explore policy's 'why' is its goal bookkeeping (sent,
                # reached, aborted and set aside, waiting on a cooldown), not
                # the scene -- 3.31's first house runs could not be read
                # without it.
                self._last_reasoning = f"{result.detail} -- {self._last_reasoning}"
            scene = result.scene or {}
            if result.action in ("LEFT", "RIGHT"):
                self._turns += 1
                if self._last_turn and self._last_turn != result.action:
                    self._reversals += 1
                self._last_turn = result.action
                # What was actually asked for: a bearing-sized turn, or None
                # for the executor's default quarter turn (a scan, a cloud
                # answer with nothing local to size it by).
                size = scene.get("turn_deg")
                # 3.80.G: explore's own turns are not the tiers' scene's.
                self._last_turn_deg = int(size) if size and not self.explores else None
            # Held rather than overwritten with None: a tiered mission's
            # counters must survive a frame whose scene arrived from
            # somewhere else, or 6.3's "single number" would blink out
            # exactly when something unusual happened.
            self._tier = scene.get("_tier") or self._tier
            self._perception = scene.get("_perception") or self._perception
            self._arrival = scene.get("_arrival") or self._arrival
            arrival_now = scene.get("_arrival") or {}
            ident_now = arrival_now.get("identity") or {}
            if ident_now.get(NO_IDENTITY_TIER) or ident_now.get(REJUDGE_UNPLACED):
                self._untiered_arrival = (arrival_now, result.frame)
            # WHICH frame this decision was made on.
            #
            # Under teleop the twin pushes frames on its own timer and polls
            # /mission/status separately, while the mission ticks on a third
            # clock -- measured at a median of 2.5 pushed frames per step,
            # range 1-10. So the status a recorder saves beside frame N
            # routinely describes a decision taken on some earlier frame, and
            # a walk scored per-frame from walk.jsonl is scored against the
            # wrong pixels. That nearly published a false finding on
            # 2026-09-08: two corroborated sightings looked like both tiers
            # confabulating, and were in fact correct answers filed against
            # frames captured seconds later.
            #
            # sim/teleop_robot.py already stamps every pushed frame with a
            # sequence number and echoes it to the pusher, so the id exists
            # on both ends and only had to be carried through. Absent for
            # every backend that does not stamp one, which is honest: a
            # walk that cannot say which frame a decision saw should say so
            # rather than imply an alignment it does not have.
            # The decision first, then the seq that says it exists (review:
            # a recorder reading between the two filed it as unperceived).
            self._note_decision(result)
            self._record_step(result)
            self._file_reading(result)
            self._db_note_step(result)
            self._last_frame_seq = (
                (result.frame or {}).get("metadata", {}).get("seq")
                if isinstance(result.frame, dict) else None
            ) or self._last_frame_seq
            if result.action != "WAIT":
                self._log_line(
                    f"step {result.step}: {result.action} "
                    f"({'ok' if result.executed else 'blocked'}) -- {self._last_reasoning}"
                )
                self._last_wait = None
            elif self._last_reasoning != self._last_wait:
                # The explore policy waits on nav2 several times a second;
                # log a wait only when what it is waiting on changes.
                self._log_line(f"waiting -- {self._last_reasoning}")
                self._last_wait = self._last_reasoning
            # Consecutive FORWARDs the safety layer refused. Any move that
            # went through resets it, so a robot that turns away and makes
            # progress is never called stuck.
            # 3.353.F: a step that did not happen may be the route; the next
            # tick asks the robot (one /health read) before it decides again.
            self._route_armed = (self.route_gate and self._route_get_health is not None
                                 and not result.executed and result.action != "WAIT")
            if result.action == "FORWARD" and not result.executed:
                # 3.137: a refusal while the robot server reads the battery
                # again at rest says nothing about the way ahead.
                if not str(result.detail).startswith(BATTERY_CHECK):
                    self._refused_forwards += 1
            elif result.executed:
                self._refused_forwards = 0

        # _finish() stops the car, which is an HTTP call when the robot is
        # remote -- so decide outside the lock rather than holding it across
        # the network.
        if self.memory.is_complete():
            return self._complete()
        if self._untiered_arrival is not None and link_end is None:
            # 3.227: the arrival rule held and nothing on this policy can say
            # whose object it is -- never `found` on perception alone (3.47).
            # No call was made, and none will be (late_confirmation_pending).
            readout, frame = self._untiered_arrival
            self._finish(ARRIVED_UNCONFIRMED, (
                f"arrived (lidar {readout.get('range_m')} m, streak "
                f"{readout.get('streak')}) but identity unconfirmed: "
                f"{(readout.get('identity') or {}).get('reason')}"),
                arrival={**readout, "state": "unconfirmed",
                         "reason": ("arrived again after a hold, not where its identity "
                                    "was confirmed; not asked (3.288.D)"
                                    if (readout.get("identity") or {}).get(REJUDGE_UNPLACED)
                                    else "arrived; this policy has no identity tier")},
                tier_stats=self._policy_stats(), arrival_frame=frame)
            return False
        if link_end is not None:
            # 3.208: a completed tick that lost a (swallowed) read spent the
            # link's budget. After a find: what it saw stands.
            self._finish(FAILED, link_end)
            return False
        blind = self._link_tally is not None and bool(self._link_tally.unanswered)
        if blind:
            # ...or it did not: the car is stopped and the tick paced like a
            # failed one, so reads that fail at once cannot run the count up
            # in milliseconds (Thermos 4, review 2).
            self._safe_stop()
            self.idle(LINK_RETRY_S)
        if self.room_labeller is not None and self.is_running():
            # The pose now, and -- only if it asks -- a frame taken now: the
            # step's own frame was taken before its move. A label is never
            # worth a survey: any error here (the pose, the frame, the label
            # source, the map cut) skips this step's label and is logged once.
            try:
                m = getattr(self.agent, "_last_map", None)
                rl = self.room_labeller
                if self.find_room_labels and m and "cells" in m:
                    # Nothing to coarsen for once asking has ended (review).
                    m = None if (rl.capped or rl.no_source) else self._coarse(m)
                pose = self.world.get_pose()
                if not self.find_room_labels and m and pose and pose.get("usable"):
                    # 3.70 S4: the map and its saved frame, kept for the end's
                    # saved block -- no map read or fine cut at the end.
                    self._label_seen = (m, pose.get("frame_id"))
                name = self.room_labeller.observe(m, pose, self._label_frame,
                                                  alive=self.is_running, fits=self._label_fits)
                if name is not None:
                    self._log_line(f"room label {self.room_labeller.calls}: {name}")
            except Exception:  # noqa: BLE001 -- see above
                if not self._label_error_logged:
                    logger.warning("room label skipped", exc_info=True)
                    self._label_error_logged = True
        if getattr(self.agent, "exhausted", False):
            self._finish(EXHAUSTED, self.agent.last_event or "no reachable frontier left")
            return False
        # 3.208: no stuck verdict and no back-off on a tick that lost a read --
        # already counted against the link, and the gate would refuse the
        # REVERSE (review 2); the next tick judges again.
        if self.stuck_after and self._refused_forwards >= self.stuck_after and not blind:
            if (self._arrival or {}).get("state") == "refused":
                # Not an obstacle: the robot reached what it was steering at
                # and the cloud said it is not the target (spec review 3,
                # fix 9). Backing off to approach the same object again would
                # only buy another paid confirmation of the same "no", so this
                # ends at once rather than through 3.31's retries -- and
                # blaming the path would point the operator at nav2.
                note = ((self._arrival.get("identity") or {}).get("reason")
                        or "the cloud did not confirm it")
                self._finish(BLOCKED, (
                    "stopped at an object whose identity the cloud did not confirm "
                    f"as the target ({note}); FORWARD then refused "
                    f"{self._refused_forwards} times by the safety layer"))
                return False
            self._stuck_episodes += 1
            if self._stuck_episodes >= self.retry_limit:
                self._finish(BLOCKED, (
                    f"FORWARD refused {self._refused_forwards} times in a row by the "
                    f"safety layer, {self._stuck_episodes} times over -- the way ahead "
                    "is obstructed. Going around it is route planning (nav2, "
                    "PLAN-ros-alignment.md R6)"))
                return False
            self._back_off()
            if not self._running:
                return False
        elif not blind:
            boxed = self._boxed_in(result, still_mark)
            if boxed is not None:
                self._finish(BLOCKED, boxed)
                return False
        if result.action == "WAIT":
            self.idle(0.25)
        if self._out_of_budget():
            return False
        if len(self.agent.history) >= self.max_steps:
            self._finish(OUT_OF_BUDGET, f"step backstop of {self.max_steps} reached"
                         + (f" (derived from the {self.mission_time_limit_s:g} s time limit)"
                            if self.mission_time_limit_s else ""))
            return False
        return True

    def _elapsed_s(self) -> Optional[float]:
        if self._started_clock is None:
            return None
        end = self._ended_clock if self._ended_clock is not None else self.clock()
        return end - self._started_clock

    def _out_of_budget(self) -> bool:
        """3.70 E4: end the mission Out of budget if its time limit has
        passed or the battery has read under its floor twice in a row. True
        when it has ended (by this or anything before it)."""
        if not self._running:
            return True
        elapsed = self._elapsed_s()
        # 3.88 A: time paused on a person's pick is not the search's.
        paused = self._paused_s()
        if (self.mission_time_limit_s and elapsed is not None
                and elapsed - paused >= self.mission_time_limit_s):
            self._finish(OUT_OF_BUDGET, f"time limit of {self.mission_time_limit_s:g} s "
                         f"reached ({elapsed - paused:.1f} s"
                         + (f", plus {paused:.1f} s paused)" if paused else ")"))
            return True
        if self._charges and elapsed is not None and elapsed >= self.mission_wall_limit_s:
            self._finish(OUT_OF_BUDGET, f"wall limit of {self.mission_wall_limit_s:g} s reached")
            return True
        if self.vision_max_calls and self._cloud_calls >= self.vision_max_calls:
            self._finish(OUT_OF_BUDGET, f"cloud call cap of {self.vision_max_calls} "
                         f"reached ({self._cloud_calls} calls)")
            return True
        if self.battery_floor_v and self._battery_spent():
            if self._battery_level in (BATTERY_LEVEL_RESERVE, BATTERY_LEVEL_POWEROFF):
                self._finish(OUT_OF_BUDGET, f"battery at {self._battery_level} "
                             f"({self._battery_v:.2f} V), as the robot server reads it",
                             battery=True)
                return True
            self._want_charge()
            self._finish(OUT_OF_BUDGET, f"battery at {self._battery_v:.2f} V, under the "
                         f"{self.battery_floor_v:g} V floor "
                         f"{BATTERY_LOW_READINGS} readings in a row", battery=True)
            return True
        why = self._return_reserve(elapsed, paused)
        if why:
            if why.startswith("battery"):
                self._want_charge()
            self._finish(OUT_OF_BUDGET, f"return reserve -- {why}",
                         battery=why.startswith("battery"))
            return True
        return False

    def _return_reserve(self, elapsed, paused) -> Optional[str]:
        """3.156 D3: end the search now if what is left of the time or the
        battery is less than the trip home is predicted to cost."""
        if self._home is None or self._navigator is None:
            return None
        try:
            pose = self.world.get_pose()
            now = self.clock()
        except Exception:  # noqa: BLE001 -- no pose this tick: no prediction, never an end
            return None
        self._home.observe_pose(pose, now)
        left = (self.mission_time_limit_s - (elapsed - paused)
                if self.mission_time_limit_s and elapsed is not None else None)
        v_now = self._battery_v if self.battery_floor_v else None
        safety = getattr(self.agent, "safety", None)
        is_wedged = (lambda: docking.wedged(safety)) if safety is not None else None
        return self._home.reserve_reason(self.world.get_map, pose, now, left, v_now,
                                         self.battery_floor_v, is_wedged=is_wedged)

    def _ask(self) -> Optional[GoalAsk]:
        return getattr(self.agent, "ask", None) if self.explores else None

    def _close_route_hold_locked(self) -> float:
        """3.353.F, under the lock: the open route hold ends; its seconds go
        to `_route_held_s`. 0 with none open."""
        hold = self._route_hold
        if hold is None:
            return 0.0
        span = max(0.0, self.clock() - hold["since"])
        self._route_held_s += span
        self._route_hold = None
        return span

    def _route_paused_s(self) -> float:
        """3.353.F: seconds held on a dead command route, the open hold included."""
        hold = self._route_hold
        open_s = max(0.0, self.clock() - hold["since"]) if hold is not None else 0.0
        return self._route_held_s + open_s

    def _route_status(self) -> Optional[dict]:
        hold = self._route_hold
        if hold is None and not self._route_holds:
            return None
        return {"holding": hold is not None,
                "held_s": (round(max(0.0, self.clock() - hold["since"]), 1)
                           if hold is not None else None),
                "route_age_s": hold["age"] if hold is not None else None,
                "holds": self._route_holds,
                "total_held_s": round(self._route_paused_s(), 1)}

    def _route_age(self) -> Optional[float]:
        """The route's no-answer age from the robot's /health, or None (no
        route described, or the read failed: the link's own budget judges a
        robot server that does not answer, 3.208)."""
        try:
            health = call_with_timeout(self._route_get_health, timeout_s=ROUTE_PROBE_TIMEOUT_S)
        except Exception:  # noqa: BLE001 -- unknown is never a hold
            return None
        return route_down_age(health)

    def _route_gate_holds(self) -> bool:
        """3.353.F: True while the mission holds for the command route (this
        tick takes no step). Reads /health only when armed by a blocked step
        or while a hold is open, and at most every ROUTE_PROBE_S."""
        if not self.route_gate or self._route_get_health is None:
            return False
        hold = self._route_hold
        if hold is None and not self._route_armed:
            return False
        now = self.clock()
        if hold is not None and now < hold["probe_at"]:
            with self._lock:
                self._last_tick_at = time.monotonic()     # M5: a held loop is alive
            self.idle(min(0.25, hold["probe_at"] - now))
            return True
        self._route_armed = False
        age = self._route_age()
        now = self.clock()
        down = age is not None and age > ROUTE_DOWN_S
        if hold is None:
            if not down:
                return False
            with self._lock:
                self._route_hold = {"since": now, "probe_at": now + ROUTE_PROBE_S,
                                    "age": round(age, 1)}
                self._route_holds += 1
                self._last_tick_at = time.monotonic()
                # The refusals that armed the gate were the route's, not the
                # way ahead's (review): they never count toward `stuck_after`.
                self._refused_forwards = 0
                self._still_reset()             # 3.432: nor toward `boxed_in_s`
            self._log_line(f"holding: the motor board's command route has answered nothing "
                           f"for {age:.1f} s -- no step until it does (3.353.F)")
            return True
        span = max(0.0, now - hold["since"])
        if down:
            total = self._route_held_s + span
            if span >= ROUTE_HOLD_MAX_S or total >= ROUTE_HELD_TOTAL_MAX_S:
                with self._lock:
                    self._close_route_hold_locked()
                self._finish(FAILED, (f"{ROUTE_DOWN}: the motor board's command route answered "
                                      f"nothing for {age:.0f} s (held {span:.0f} s, "
                                      f"{total:.0f} s over the mission; the limits are "
                                      f"{ROUTE_HOLD_MAX_S:g} s and {ROUTE_HELD_TOTAL_MAX_S:g} s)"),
                             code=ROUTE_DOWN)
                return True
            with self._lock:
                hold["probe_at"] = now + ROUTE_PROBE_S
                hold["age"] = round(age, 1)
                self._last_tick_at = time.monotonic()
            self.idle(min(0.25, ROUTE_PROBE_S))
            return True
        with self._lock:
            self._close_route_hold_locked()
        self._log_line(f"resuming: the command route answers again after a {span:.1f} s hold"
                       + ("" if age is not None else " (no answer age read; the step decides)"))
        return False

    def _paused_s(self) -> float:
        ask = self._ask()
        asked = ask.paused_s() if ask is not None else 0.0
        # 3.156.D7d: time on the charger is not the search's either.
        charging = max(0.0, self.clock() - self._charge_from) if self._charge_from is not None else 0.0
        total = (asked + self._charged_s + charging + self._person_held_s()
                 - self._held_charging_s - self._open_hold_s(charging_only=True)
                 + self._route_paused_s())      # 3.353.F
        # 3.288.B: a person's hold while a pick's question is open is both;
        # 3.288.E: one on the charger is the charge's time, counted there;
        # never more paused than elapsed.
        elapsed = self._elapsed_s()
        return min(total, elapsed) if elapsed is not None else total

    def _person_held_s(self) -> float:
        """3.288.B: time paused under a person's hand, the open hold included
        -- less what an open pick's question counted meanwhile (`ask0`)."""
        return self._held_s + self._open_hold_s()

    def _open_hold_s(self, charging_only: bool = False) -> float:
        """The open hold's paused seconds (none open: 0), less an open pick's
        question's; with `charging_only`, only a hold opened on the charger."""
        held = self._held
        if held is None or (charging_only and not held.get("charging")):
            return 0.0
        span = max(0.0, self.clock() - held["since"])
        ask = self._ask()
        asked = (ask.paused_s() - held["ask0"]) if ask is not None else 0.0
        return max(0.0, span - max(0.0, asked))

    def _close_hold_locked(self, resumed: bool = False) -> float:
        """3.288.B, under the lock: the open hold ends (the brain has the
        robot back, or the mission ended in it). Its seconds go to `_held_s`,
        and a pick's question open through it is deferred by them (review):
        its timeout and its paused time leave the hold out, counted once."""
        held = self._held
        if held is None:
            return 0.0
        span = max(0.0, self.clock() - held["since"])
        ask = self._ask()
        if ask is not None:
            ask.defer(span)
        self._held_s += span
        if held.get("charging"):
            self._held_charging_s += span
        self._held = None
        self._reserve_hold = None
        self._last_hold_s = span
        self._note_intervention({"kind": "dpad", "by": held["by"], "at": round(held["at"], 3),
                                 "held_s": round(span, 2), "refusals": held["refusals"],
                                 "resumed": resumed})
        return span

    def _note_intervention(self, event: dict) -> None:
        """3.373.I: a person stepped in: kept for the record's counts, and a
        row in its trace now, so a kill later does not lose it. Under the
        lock and before the stop: no I/O (the recorder's queue never
        blocks), and it never raises."""
        self.interventions.append(event)
        if self.record_sink is not None:
            try:
                self.record_sink.note("intervention", event=event)
            except Exception:  # noqa: BLE001 -- a record must not end a mission
                logger.debug("intervention not recorded", exc_info=True)

    def pick_goal(self, choice, candidate_id) -> tuple:
        """3.88 A: a person's pick among the open choice's candidates, from
        the brain's HTTP thread. (True, "") once taken; (False, why) when no
        mission runs, it does not ask, or the id is stale or unknown -- and
        then nothing is sent. The tick thread sends the pick."""
        with self._lock:
            if not self._running:
                return False, "no mission is running"
            ask = self._ask()
            if ask is None:
                return False, "this mission does not ask for goal picks"
            return ask.pick(choice, candidate_id)

    def _record_choice(self, rec: dict) -> None:
        """One decided choice: kept, and appended to the mission's file. A
        write that fails is logged once and never fails the mission."""
        full = {"mission_id": self.mission_id, "house": self.house, **rec}
        self.choices.append(full)
        if self.choice_log is None:
            return
        try:
            self.choice_log.append(full)
        except Exception as e:  # noqa: BLE001 -- a label lost, never the mission
            if not self._choice_error_logged:
                logger.warning("goal choice not recorded: %s", e)
                self._choice_error_logged = True

    def _battery_spent(self) -> bool:
        """Read the battery at most every `BATTERY_CHECK_S` of the mission's
        clock. A body with no reading, or a read that fails, never ends a
        mission: the floor guards a battery the brain can see. Low readings
        count only as distinct samples (`BATTERY_SAMPLE_S`, M2.7)."""
        now = self.clock()
        if (self._battery_checked_at is not None
                and now - self._battery_checked_at < BATTERY_CHECK_S):
            return False
        self._battery_checked_at = now
        self._battery_reads += 1
        try:
            reading = self.robot.get_battery() or {}
        except Exception as e:  # noqa: BLE001 -- see docstring
            if not self._battery_error_logged:
                self._battery_error_logged = True
                self._log_line(f"battery unreadable: {e}")
            return False
        v = reading.get("v") if reading.get("usable") else None
        if not isinstance(v, (int, float)):
            self._battery_low = 0
            return False
        self._battery_v = float(v)
        if self._home is not None:
            at_rest = reading.get("at_rest")         # 3.225: the robot server's word, or absent
            self._home.observe_battery(self._battery_v, now,
                                       at_rest if isinstance(at_rest, bool) else None)
        # 3.137: the robot server's ladder has already applied its own
        # distinct-samples rule; at Reserve or Power-off the mission ends now.
        self._battery_level = reading.get("level")
        if self._battery_level in (BATTERY_LEVEL_RESERVE, BATTERY_LEVEL_POWEROFF):
            return True
        if v >= self.battery_floor_v:
            self._battery_low = 0
            return False
        # Under the floor: a new sample, or the board's last one read again
        # (M2.7)? Only a new one adds to the count.
        if (self._battery_low == 0 or v != self._battery_low_v
                or now - self._battery_low_at >= BATTERY_SAMPLE_S):
            self._battery_low += 1
            self._battery_low_v, self._battery_low_at = float(v), now
            self._battery_low_read = self._battery_reads
        return self._battery_low >= BATTERY_LOW_READINGS

    def _battery_confirm_wait(self) -> bool:
        """3.302.B: True when this tick is the confirming wait -- no step,
        time passed. A low reading counted and not yet read again holds the
        next step until the next read is due (`BATTERY_CHECK_S` after it),
        in idle steps of at most 0.25 s so a Stop lands within one, and the
        read is taken in the same tick once due (brain_server sleeps
        `tick_interval_s` between ticks; a read left to the next tick would
        add it). Without it the confirming read waited out a whole step (a
        FORWARD is ~1.04 s on the hardware path), and a crossing just after
        a read ended the mission ~2.1 s on (3.302.A). Nothing is sent to the
        robot; a nav2 goal it already accepted drives on under nav2 and the
        robot server's safety, as through the cooldown. One confirming read
        per low sample: whatever it says (low again, the board's same sample
        repeated (M2.7), back over the floor, unreadable), the next tick
        steps or ends as before -- a repeated sample never stalls the robot.
        "Due" is `_battery_spent()`'s own test, so the two never disagree."""
        if not (self.battery_floor_v and 0 < self._battery_low < BATTERY_LOW_READINGS
                and self._battery_low_read == self._battery_reads):
            return False
        waited = self.clock() - self._battery_checked_at
        if waited < BATTERY_CHECK_S:
            if self._battery_confirm_logged != self._battery_reads:
                self._battery_confirm_logged = self._battery_reads
                self._log_line(f"battery {self._battery_v:.2f} V, under the "
                               f"{self.battery_floor_v:g} V floor once: reading it again "
                               "before the next move")
            with self._lock:
                self._last_tick_at = time.monotonic()     # M5: a waiting loop is alive
            self.idle(min(0.25, BATTERY_CHECK_S - waited))
            if not self._running or self.clock() - self._battery_checked_at < BATTERY_CHECK_S:
                return True
        # Due: read now; step on in this tick only if that did not end it.
        return self._out_of_budget()

    def _back_off(self) -> None:
        """3.31: one vetted REVERSE to give whatever is in the way room, then
        a cooldown before the policy is asked again. A refused REVERSE is
        fine -- the cooldown is the part that lets a person move on."""
        self._log_line(
            f"FORWARD refused {self._refused_forwards} times in a row; backing off "
            f"and retrying in {self.retry_cooldown_s:.0f} s (episode "
            f"{self._stuck_episodes} of {self.retry_limit})")
        self._refused_forwards = 0
        try:
            # 3.410: one that only lined up is not asked for again here: two in
            # one tick could reach B3.3's tick timeout. The next episode's
            # backs out from the heading this one left.
            self.agent.safety.check_and_execute("REVERSE")
        except MissionHalted:
            return          # 3.434.F: the door shut on it; the brain's stop ends the mission
        except SafetyViolation as e:
            self._log_line(f"back-off refused: {e}")
        except Preempted as e:
            self._finish_preempted(e)
            return
        except Exception as e:  # noqa: BLE001 -- same rule as a step that fails
            if self._is_link_failure(e):
                # 3.208: a lost REVERSE (or one refused after a lost read) is
                # a link failure like any other -- counted, never re-sent;
                # the cooldown still follows.
                if not self._handle_link_failure(e):
                    return
                self._cooldown_until = self.clock() + self.retry_cooldown_s
                return
            logger.exception("back-off failed")
            self._finish(FAILED, f"back-off failed: {e}")
            return
        self._cooldown_until = self.clock() + self.retry_cooldown_s

    def _hear_a_person(self) -> None:
        """3.104: the brain hears a person's Stop (3.84's latch) or take-over
        only as a refused verb, and the arrival's confirmation sends none, so
        one pressed while it waited was never heard and the mission read
        `found`. Ask once with 3.88's probe (LOOK_CENTER through the halt
        gate: nothing moves but the camera, and nothing once the mission has
        ended) and raise a person's refusal for `_finish_preempted`: the
        latch, a person holding the robot, a holder named by no one, or a
        goal in progress when this mission never sent one (the phone's
        tap-to-goal). A veto, a goal that may be the mission's own, an
        autonomous holder, or no answer keep the end as it was."""
        try:
            call_with_timeout(self._gated.look_center, timeout_s=PERSON_PROBE_S)
        except (SafetyViolation, MissionHalted):
            pass
        except BatteryReserve:
            pass                                # 3.137: a flat pack is no person's Stop
        except StoppedByPerson:
            raise                               # the latch, whatever its wording
        except Preempted as e:
            # The server's goal refusal names no owner: one this mission
            # sent may still hold the robot, so it is read as the mission's
            # own (`ros`'s lapsing authority after it is an autonomous holder).
            own = self._navigator is not None and self._navigator.sent_goal
            if own and str(e).startswith(GOAL_IN_PROGRESS):
                return
            holder = _PREEMPTED_BY.match(str(e))
            if holder and driver_priority(holder.group(1)) != DRIVER_MANUAL:
                logger.info("an autonomous holder at the end keeps it: %s", e)
                return
            raise
        except Exception as e:  # noqa: BLE001 -- an unheard Stop is no reason to fail a find
            logger.warning("could not ask the robot server for a person's Stop: %s", e)

    def _finish_preempted(self, error: Preempted) -> None:
        """3.70 E5: a refusal for authority ends the mission Cancelled by the
        operator -- a person at the D-pad, or the phone's tap-to-goal (a nav2
        goal in progress). One that names an AUTONOMOUS holder (another
        brain, the ROS stack) is no person's doing: an arbitration fault,
        `failed`. A refusal that names no holder reads as a person, as every
        preemption did before 3.70."""
        detail = str(error)
        if isinstance(error, BatteryReserve):
            # 3.137: the robot server's battery ladder refused autonomy
            # (Reserve, or a power-off under way): the battery is the budget.
            self._finish(OUT_OF_BUDGET, f"battery: the robot server refused autonomy ({detail})",
                         battery=True)
            return
        if isinstance(error, AutonomyLapsed):
            # 3.145: no person -- this brain went silent (frozen) with a goal
            # driving, and the robot server ended it: a fault, `failed`.
            self._finish(FAILED, f"the robot server ended autonomy: {detail}")
            return
        if isinstance(error, StoppedByPerson):
            # 3.84: the brain was refused because a person pressed Stop (the
            # D-pad's, not only the brain panel's): ended by that Stop.
            self._finish(CANCELLED, **self._stopped_by(detail))
            return
        holder = _PREEMPTED_BY.match(detail)
        if holder and driver_priority(holder.group(1)) != DRIVER_MANUAL:
            self._finish(FAILED, f"preempted by an autonomous driver: {detail}")
            return
        # 3.288.B: a person took the robot -- paused, not ended.
        self._hold(detail, holder.group(1) if holder else None)

    def _hold(self, detail: str, by: Optional[str]) -> None:
        """3.288.B: a person holds the robot. The mission pauses: no wheel
        command and no goal until the robot server gives the brain the robot
        back (`_held_tick`). Nothing is stopped: the person is driving."""
        with self._lock:
            if not self._running:
                return
            first = self._held is None
            if first:
                # 3.432: the person may clear the way without driving it 5 cm.
                self._still_reset()
                self._reserve_hold = None       # 3.288.E: each hold's Reserve record its own
                ask = self._ask()
                # `ask0`: a pick's question open meanwhile counts the same
                # seconds (`_person_held_s` leaves them to it until the close).
                self._held = {"by": by, "since": self.clock(), "detail": detail,
                              "at": time.time(), "refusals": 0,      # 3.373.I
                              "ask0": ask.paused_s() if ask is not None else 0.0,
                              "charging": self._charging is not None}
                self._holds += 1
                if self.memory.found and self._pending_end is None:
                    # 3.288.D: opened at the end's probe (or after): the
                    # identity was confirmed before this hold.
                    self._held_since_confirm = True
                    self._rejudge_due = True
                self._held_probe_at = self.clock() + HOLD_PROBE_S
            else:
                self._held["detail"] = detail
            self._held["refusals"] += 1
            self._last_reasoning = f"paused: {HOLD_REASON}"
        if first:
            self._log_line(f"paused: {by or 'a person'} is driving -- the mission resumes "
                           f"when they let go ({detail})")

    def _reopen_find(self) -> bool:
        """3.288.D: set a confirmed find aside after a hold that opened once it
        was confirmed, so the arrival rule (brain/arrival.py) is judged
        afresh from where the person left the robot. True when it was set
        aside; False when this find was not judged by the arrival rule
        (nothing here can judge it again: it ends as before)."""
        arrival = self._arrival or {}
        identity = arrival.get("identity") or {}
        check = getattr(self.agent, "arrival", None)
        if (arrival.get("state") != "arrived" or not identity.get("confirmed")
                or check is None or not callable(getattr(check, "reset", None))):
            return False
        with self._lock:
            if not self._running:
                return False
            self._rejudge = {"verdict": dict(identity)}
            self.memory.found = False
            self.memory.found_sighting = None
            self._arrival = {**arrival, "state": "rejudging",
                             "reason": "held since the identity was confirmed; "
                                       "judging the arrival again"}
        check.reset()
        self._log_line("re-judging the arrival: a person held the robot after its "
                       "identity was confirmed -- found only where the arrival "
                       "rule holds again")
        return True

    def _arrival_point_now(self) -> Optional[tuple]:
        """3.288.D: the house point of the arrival readout being judged (the
        agent's arrival check's last), or None (no check, no readout, no
        usable pose, or the world fails)."""
        check = getattr(self.agent, "arrival", None)
        point_of = getattr(self.agent, "_arrival_point", None)
        last = getattr(check, "last", None) if check is not None else None
        if not last or point_of is None:
            return None
        try:
            point = call_with_timeout(point_of, last, timeout_s=PLACE_READ_S)
        except Exception as e:  # noqa: BLE001 -- no place: the re-judge asks nothing
            logger.warning("could not place the arrival: %s", e)
            return None
        return tuple(point) if point is not None else None

    def _reused_identity(self, rejudge: dict) -> dict:
        """3.288.D: a re-arrival after a hold reuses the identity confirmed
        before it -- no call, local or cloud -- where it lands within
        REJUDGE_PLACE_M of the confirmed arrival's point. Elsewhere, or where
        either point is unknown, nothing is asked either: undecided, marked
        REJUDGE_UNPLACED, which ends the mission `arrived_unconfirmed`."""
        was = rejudge["verdict"]
        then, now = was.get(CONFIRMED_PLACE), self._arrival_point_now()
        with self._lock:
            running = self._running
        if not running:
            return {"confirmed": False, "undecided": True, "cloud_called": False,
                    "reason": "the mission ended during the identity check"}
        far = (math.dist(then, now) if then is not None and now is not None else None)
        if far is None or far > REJUDGE_PLACE_M:
            where = ("its place cannot be compared (no usable pose)" if far is None
                     else f"{far:.2f} m from where the identity was confirmed")
            return {"confirmed": False, "undecided": True, "cloud_called": False,
                    REJUDGE_UNPLACED: True,
                    "reason": f"arrived again after a hold, {where}; not asked again"}
        with self._lock:
            self._rejudge = None
        return {"confirmed": True, "cloud_called": False, "local_called": False,
                "tier": "reused", "reused_tier": was.get("reused_tier") or was.get("tier"),
                CONFIRMED_PLACE: now,
                "reason": "the arrival holds again where its identity was confirmed "
                          "before the hold; not asked again"}

    def _held_tick(self) -> bool:
        """3.288.B: one tick of a pause. True once the robot server accepted
        the brain's probe (the person let go: resumed, the step runs now);
        False while the person still holds it, or when the probe ended the
        mission (a person's Stop, the battery, an autonomous holder)."""
        now = self.clock()
        with self._lock:
            self._last_tick_at = time.monotonic()     # M5: a paused loop is alive
            wait = self._held_probe_at - now
        if wait > 0:
            self.idle(min(0.25, wait))
            return False
        try:
            call_with_timeout(self._gated.look_center, timeout_s=PERSON_PROBE_S)
        except MissionHalted:
            return False
        except BatteryReserve as e:
            if self._charging is None:
                if self._pending_end is not None:
                    self._phase_refused(e)
                else:
                    self._finish_preempted(e)
                return False
            # 3.288.E (review 2): on the charger Reserve is what charging is
            # for, and the robot server's ladder refuses autonomy at Reserve
            # whoever holds the robot -- so it says nothing of the person: no
            # answer. The hold stays open (its words say why) and is asked
            # again a probe on; a pack on the dock charges past Reserve.
            # Off the dock or off its contacts (second opinion; review) it
            # would never end -- nothing charges, and autonomy is refused, so
            # no drive back -- so the charge's own rule judges it here (the
            # battery and pose read, nothing sent): `left_dock` or
            # `no_charge` (no rise in the stall time, which also bounds an
            # unknown pose) end the charge as before E, once the robot has
            # stood still RESERVE_STILL_S (a person still driving it is not
            # stopped mid-drive by the end's stop).
            if self._reserve_hold_over(str(e)):
                return False
            with self._lock:
                if self._held is not None:
                    self._held["detail"] = str(e)
                self._held_probe_at = self.clock() + HOLD_PROBE_S
            return False
        except Preempted as e:
            # The goal in progress is the mission's own only if it is its
            # last accepted goal, read now (Thermos: `sent_goal` stays true
            # for good, and a person's tap-to-goal after it resumed and
            # re-paused the mission every probe).
            own = self._own_goal_refusal(e)
            if not own:
                with self._lock:
                    self._held_probe_at = self.clock() + HOLD_PROBE_S
                # A person still holding it stays paused (`_hold`); a Stop, the
                # battery, a lapse or an autonomous holder ends it, as before
                # -- on the trip home or the charger, that phase (3.288.E).
                if self._pending_end is not None:
                    self._phase_refused(e)
                else:
                    self._finish_preempted(e)
                return False
            # The goal in progress may be the mission's own (3.104's rule, as
            # `_hear_a_person` reads it): resumed, its policy watches it.
        except SafetyViolation:
            pass                    # a veto is no person's hand: the brain may drive
        except TimeoutError as e:
            # Thermos: call_with_timeout's own (the robot server slow past
            # PERSON_PROBE_S) -- no answer is no resume, and no fault: as
            # `_hear_a_person` reads it. Asked again a probe on.
            logger.warning("the pause's probe got no answer in time: %s", e)
            with self._lock:
                self._held_probe_at = self.clock() + HOLD_PROBE_S
            return False
        except Exception as e:  # noqa: BLE001 -- judged below
            if not self._is_link_failure(e):
                # As a step that raises (review): the robot is not answering
                # in a way a wait mends.
                logger.exception("the pause's probe failed")
                self._finish(FAILED, f"the pause's probe failed: {e}")
                return False
            # 3.208: counted against the link's budget -- but no stop is sent
            # (review): the person is driving.
            with self._lock:
                end = self._count_link_failure(e) if self._running else None
                self._held_probe_at = self.clock() + HOLD_PROBE_S
            if end is not None:
                self._finish(FAILED, end)
            return False
        with self._lock:
            if not self._running or self._held is None:
                return False
            by = self._held["by"]
            held = self._close_hold_locked(resumed=True)
            self._camera_centred = True
        self._log_line(f"resumed: {by or 'the person'} let go after {held:.1f} s -- "
                       "deciding again from here")
        return True

    def stop(self, reason: str = "stopped by operator") -> None:
        """Operator stop: ends the mission Cancelled, `cancelled_by: "stop"`
        (3.70 E5). Always stops the car as well as the loop -- stopping the
        thinking is not stopping the robot."""
        self._finish(CANCELLED, reason, cancelled_by="stop",
                     via=VIA_LOOP_CANCELLED if self.loop_cancelled else VIA_BRAIN_STOP)

    def abort(self, reason: str) -> None:
        """Failsafe stop (B3.3's hung-tick guard calls this). Same as
        stop(), but the mission ends failed rather than merely halted."""
        self._finish(FAILED, reason)

    def is_running(self) -> bool:
        return self._running

    @property
    def paused(self) -> bool:
        """3.288.B: a person's hand is on the robot and the mission waits."""
        return self._held is not None

    @property
    def goal_done(self) -> Optional[threading.Event]:
        """3.434.F: set once an ended mission's own nav2 goal is canceled, one
        still on its way included; None for a mission with no navigator."""
        return getattr(self._navigator, "done", None)

    # ---------- reporting ----------

    DECISIONS_KEPT = 256

    def _take_cloud_answers(self, final: bool = False) -> list:
        """3.91 A: the cloud answers the tiered policy holds, taken once.
        Any other policy has none."""
        take = getattr(getattr(self, "vision_fn", None), "take_cloud_answers", None)
        if take is None:
            return []
        try:
            answers = list((take(final=True) if final else take()) or [])
        except (Exception, CancelledError) as e:  # noqa: BLE001 -- a record never
            # costs a tick, nor the stop `_finish` runs it before (3.55); a
            # cancelled future's CancelledError is a BaseException (round 3)
            logger.warning("reading the cloud answers failed: %s", e)
            return []
        # 3.359: the ledger, after the take, so answers taken are never lost
        # to it (`_db_call` swallows its own errors; a bare caller has none).
        record = getattr(self, "_db_call", None)
        if answers and record is not None:
            record("cloud", answers)
        return answers

    # Scene keys a step row leaves out: the frame's own pixels, and what the
    # row carries under its own name.
    _RECORD_SCENE_SKIP = frozenset({"image_base64", "_perception", "_tier", "_arrival"})

    def _begin_reads(self) -> None:
        """3.373.L: this tick's reads are kept from here, with a recorder.
        Never raises: a record must not end a mission."""
        if self.record_sink is None or self._reads_failed:
            return
        try:
            if self._reads is None:
                self.use_reads(TickReads())
            self._reads.begin()
        except Exception as e:  # noqa: BLE001
            self._reads, self._reads_failed = None, True
            logger.warning("the policy's reads are not recorded: %s", e)

    def use_reads(self, reads) -> None:
        """3.373.L: `reads` keeps (or, in a replay, answers) what the agent
        reads. Once a mission."""
        self._reads = reads.install(self.agent, self._gated,
                                    self._navigator if self.explores else None)

    def _record_step(self, result) -> None:
        """3.373.B: this decided step, with the frame it used, to the
        mission's recorder. Built from what the tick already holds: no
        robot call. Never raises.

        3.373.I: `odometry` is the body's, read before the decision; `pose`
        the world's, read by the agent after the action. None when this tick
        read none, or a reading that said unusable."""
        sink = getattr(self, "record_sink", None)
        if sink is None:
            return
        try:
            frame = result.frame if isinstance(result.frame, dict) else None
            scene = result.scene if isinstance(result.scene, dict) else {}
            perception = scene.get("_perception")
            detail = result.detail
            if not isinstance(detail, (dict, list, int, float, bool, type(None))):
                detail = str(detail)[:2000]
            odo = getattr(self, "_tick_odometry", None) or {}
            pose = (frame or {}).get("pose")
            if pose is getattr(self, "_record_pose", None):
                pose = None             # the last tick's, on a frame seen again
            else:
                self._record_pose = pose
            row = {"kind": "step", "tick": self._ticks, "step": result.step,
                   "policy": self.policy, "action": result.action,
                   "executed": result.executed, "detail": detail,
                   "reasoning": self._last_reasoning,
                   "target_visible": ((perception or {}).get("status") == "detected"
                                      if perception else None),
                   "perception": perception, "tier": scene.get("_tier"),
                   "arrival": scene.get("_arrival"),
                   "scene": {k: v for k, v in scene.items()
                             if k not in self._RECORD_SCENE_SKIP},
                   "captured_at": (frame or {}).get("captured_at"),
                   "pan_deg": (frame or {}).get("pan_deg"),
                   "tilt_deg": (frame or {}).get("tilt_deg"),
                   "frame_meta": (frame or {}).get("metadata"),
                   "odometry": ({"distance_m": odo.get("distance_m"),
                                 "heading_deg": odo.get("heading_deg"),
                                 "read": "before_decision"} if odo.get("usable") else None),
                   "pose": {**pose, "read": "after_action"} if pose else None}
            if getattr(self, "_reads", None) is not None:
                # 3.373.L: what the policy itself read, before its choice and after.
                row["inputs"], row["inputs_after"] = self._reads.take()
            sink.note_step(frame, row)
            events = getattr(self.agent, "events", None) if self.explores else None
            if events:
                seen = {id(ev) for ev in getattr(self, "_record_events", ())}
                for ev in events:
                    if id(ev) not in seen:
                        sink.note("explore", event=ev)
                self._record_events = list(events)
        except Exception:  # noqa: BLE001 -- a record must not end a mission
            logger.debug("step not recorded", exc_info=True)

    def _file_reading(self, result) -> None:
        """3.275: keep what this step's frame read, for `GET /mission/reading`.
        Never raises: a readout must not end a mission."""
        try:
            perception = None
            tp = getattr(self.vision_fn, "_perception_this_frame", None)
            # Only the perception of THIS frame: the policy stamps the frame it
            # perceived (`_frame_stamp`); a different one's crops are not shown.
            cap = (result.frame or {}).get("captured_at") if isinstance(result.frame, dict) else None
            if (tp is not None and (result.scene or {}).get("_perception")
                    and getattr(self.vision_fn, "_frame_stamp", None) == cap):
                perception = tp
            reading = reading_mod.build(
                result, perception=perception, eye_read=getattr(self.hazard_eye, "last_read", None),
                hazard_list=getattr(self.agent, "hazards", None),
                step_now=reading_mod.now_wall())
            jpeg = (self.reading.snapshot()[1] if self.reading.holds(result.frame)
                    else reading_mod.thumbnail(result.frame))
            self.reading.put(reading, jpeg)
        except Exception:  # noqa: BLE001
            logger.debug("reading not filed", exc_info=True)

    def _note_decision(self, result) -> None:
        """3.90 E: what was decided on this tick's frame, kept by its seq."""
        # 3.91 A: every cloud answer that landed by this decision, including
        # one collected by the arrival's wait inside this tick, and any left
        # by a tick that ended before its decision was noted. Taken here, the
        # one place rows are filed from, so a scene thrown away loses none.
        meta = ((result.frame or {}).get("metadata") or {}) if isinstance(result.frame, dict) else {}
        seq = meta.get("seq")
        if not isinstance(seq, int):
            # No frame number, no row. A body that never numbers its frames
            # has no stream recorder: taken and dropped, so the queue never
            # grows for a record nobody files (review round 3). Once a
            # numbered frame was decided, they wait for the next (round 4).
            if self._last_decided is None:
                answers = self._take_cloud_answers()
                # 3.373.B: the mission's record files them as `cloud` rows.
                sink = getattr(self, "record_sink", None)
                if sink is not None:
                    for answer in answers or ():
                        sink.note("cloud", answer=answer)
            return
        boot = meta.get("boot_id")
        perception = self._perception or {}
        decision = {"action": result.action,
                    "reasoning": self._last_reasoning,
                    "target_visible": (perception.get("status") == "detected"
                                       if perception else None),
                    "_missionStatus": {"last_frame_seq": seq,
                                       "last_action": result.action,
                                       "perception": self._perception,
                                       "tier_trigger": (self._tier or {}).get("trigger")}}
        # A frame decided on again (the newest frame is taken, so a phone that
        # stalls repeats it) may already be filed by the recorder: it keeps
        # its first answers, and later ones wait for the next new frame
        # (review round 2). Taken once the row is built, and outside
        # `_decisions_lock`, which the recorder reads under (round 4). One
        # tick thread notes decisions, so the two reads cannot interleave.
        with self._decisions_lock:
            earlier = self._decisions.get((boot, seq))
        answers = (earlier.get("cloud_answers") if earlier is not None
                   else self._take_cloud_answers())
        sink = getattr(self, "record_sink", None)
        if sink is not None and earlier is None:
            # 3.373.B: the mission's record files them too (review: a numbered
            # frame's answers reached only the walk recorder's rows).
            for answer in answers or ():
                sink.note("cloud", answer=answer)
        with self._decisions_lock:
            if answers:
                decision["cloud_answers"] = answers
            self._decisions[(boot, seq)] = decision
            self._last_decided = (boot, seq)
            while len(self._decisions) > self.DECISIONS_KEPT:
                self._decisions.popitem(last=False)

    def decision_for(self, seq: int, boot_id=None) -> Optional[dict]:
        """3.90 E: the decision taken on the robot's frame `seq` of the
        body's life `boot_id`, or None if no tick took that frame (or it has
        aged out). Keyed by both, so a restarted body's seq 1 is never
        another life's seq 1 (review)."""
        with self._decisions_lock:
            return self._decisions.get((boot_id, seq))

    def decided_past(self, seq: int, boot_id=None) -> bool:
        """3.90 E: has a tick decided on this frame, or a later one of the
        same body's life? A frame never taken is then final."""
        with self._decisions_lock:
            last = self._last_decided
        return last is not None and last[0] == boot_id and last[1] >= seq

    def _tick_time_summary(self) -> Optional[dict]:
        """The last TICK_TIMES_KEPT ticks' times: n, p50, p90, max, in s.
        3.373.H: a tick still in flight when the mission ended counts as its
        time up to the end, until it returns with its full time, so an ended
        mission's n is final and never short of `ticks`."""
        with self._lock:
            kept = self._tick_times.copy()
            if self._ended_mono is not None and self._tick_open is not None:
                kept.append(self._ended_mono - self._tick_open)
        times = sorted(kept)
        if not times:
            return None
        def q(f):
            return round(times[min(len(times) - 1, int(f * len(times)))], 4)
        return {"n": len(times), "p50": q(0.5), "p90": q(0.9), "max": round(times[-1], 4)}

    @property
    def last_frame_seq(self) -> Optional[int]:
        return self._last_frame_seq

    def set_nogo(self, frame_id: Optional[str], zones, ask: bool = True) -> None:
        """3.161 (D2, D3): a person's zones for the saved map `frame_id`, at
        the start and on each edit. Explore reads them for its goal choice;
        the report's coverage counts floor outside them. 3.161.B part 2 (E4):
        a zone covering this mission's dock is left out (`nogo_zones` holds
        the ones in force) and reported. `ask=False`: `_apply_nogo()`'s."""
        with self._lock:
            self.nogo_frame, self._nogo_all = frame_id, list(zones or ())
        self._apply_nogo(ask)

    def _apply_nogo(self, ask: bool = True) -> None:
        """`ask=False` (3.445): the body's clearance as read so far, no request."""
        clear_m = self._dock_clear_m() if ask else self._dock_clear
        with self._lock:
            dock = self._nogo_dock() if clear_m is not None else None
            zones, refused = nogo_store.split_for_dock(self._nogo_all, dock, clear_m)
            self.nogo_zones, self.nogo_dock_refused = zones, refused
            fresh = [i for i in refused if i not in self._nogo_dock_logged]
            self._nogo_dock_logged.update(fresh)
            for i in fresh:
                self._log_line(f"no-go zone {i} covers the dock: left out, so the trip "
                               "home can reach it (a person deletes or redraws it)")
        set_zones = getattr(self.agent, "set_zones", None)
        if callable(set_zones):
            set_zones(zones)

    def _nogo_lookup(self, frame_id: str) -> None:
        if self.nogo_source is None or frame_id == self.nogo_frame:
            return
        self.set_nogo(frame_id, list(self.nogo_source(frame_id) or ()))
        if self.nogo_sink is not None:
            self.nogo_sink(frame_id, list(self.nogo_zones))     # E4: in force only

    def status(self) -> dict:
        with self._lock:
            elapsed = self._elapsed_s()
            return {
                "running": self._running,
                "outcome": self._outcome,
                # 3.70: one of END_STATES, or None (running, idle, or a
                # fault outcome); why it ended; who, if a person did.
                "end_state": self._outcome if self._outcome in END_STATES else None,
                "end_reason": self._end_reason,
                "end_code": self._end_code,                 # 3.105.B
                "cancelled_by": self._cancelled_by,
                "end_via": self._end_via,                   # 3.373.I
                "cancel_reason": self._cancel_reason,
                # Where it looked (E3-E5): set once the robot has stopped, so
                # None for a moment after `running` turns False.
                "report": dict(self._report) if self._report else None,
                # 3.359: the end-of-mission debrief, once built (control/debrief.py).
                "debrief": self._debrief,
                "budget": {
                    "time_limit_s": self.mission_time_limit_s,
                    "elapsed_s": (round(elapsed, 1) if elapsed is not None else None),
                    # 3.88 A: of which paused on a person's pick (not counted).
                    "paused_s": round(self._paused_s(), 1),
                    "battery_floor_v": self.battery_floor_v,
                    "battery_v": self._battery_v,
                    "home": dict(self._home.last) if self._home is not None else None,
                    "cloud_calls": (self._cloud_calls if self.mission_policy.paid_call_per_step
                                    else None),
                    "cloud_call_limit": self.vision_max_calls,
                },
                "error": self._error,
                # 3.288.B: a person holds the robot and the mission waits
                # (None otherwise); `holds`, every hold so far and their time.
                "paused": ({"by": self._held["by"], "reason": HOLD_REASON,
                            "for_s": round(max(0.0, self.clock() - self._held["since"]), 1),
                            "detail": self._held["detail"]}
                           if self._held is not None and self._running else None),
                "holds": {"count": self._holds, "held_s": round(self._person_held_s(), 1)},
                # 3.288.D: a hold opened after the arrival's identity was confirmed.
                "held_since_confirm": self._held_since_confirm,
                "dock": dict(self._dock) if self._dock else None,
                # 3.70 M1: the map it runs on (None before a usable pose).
                "saved_map": dict(self._saved_map) if self._saved_map else None,
                "return": dict(self._return) if self._return else None,
                "charge": ({**self._charge, "history": list(self._charge["history"])}
                           if self._charge else None),
                "policy": self.policy,
                "job": self.job,
                "started_by": self.started_by,
                # 3.70 S2: a survey's room labels -- how many asks, the cap,
                # whether it was reached, and the names so far.
                "survey": (self.room_labeller.status()
                           if self.room_labeller and not self.find_room_labels else None),
                # 3.116.B: a find mission's own asks, the same shape.
                # A skipped find keeps the count's key, at 0 (review).
                # 3.160.D: `person_rooms`, the named rooms it read, once any.
                "room_labels": self._room_labels_status(),
                # 3.176: the sentence typed (record only) and the room hint,
                # whether it can act, and the labelled cells it has so far.
                "request": self.request,
                "room_hint": self._room_hint_status(),
                # 3.190.C: the start's room prior (None with the key off).
                "room_prior": self._room_prior_status(),
                # 3.307.B2: the deliberation tier (None with the key off).
                "planner": self._planner_status(),
                # 3.162: the name its report is kept under (the twin's match).
                "mission_id": self.report_id,
                "mission": self.memory.mission,
                "target_object": self.memory.target_object,
                "target_room": self.memory.target_room,
                "step": len(self.agent.history),
                "max_steps": self.max_steps,
                "found": self.memory.found,
                "room_reached": self.memory.room_reached,
                "complete": self.memory.is_complete(),
                "last_action": self._last_action,
                "turns": self._turns_readout(),
                "last_reasoning": self._last_reasoning,
                "rooms_visited": sorted(self.memory.visited_rooms),
                "rooms_searched": sorted(self.memory.searched_rooms),
                "vision_failures": self._vision_failures,
                "camera_failures": self._camera_failures,
                "link_failures": self._link_failures,
                # Phase P2 / 6.3. `tier` carries the deliberation-call
                # counter -- *"that single number makes the whole
                # architecture watchable"* -- and the model names beside
                # it; `perception` is the tri-state and the CLIP margin
                # for the most recent frame. Null under every policy that
                # has no perception tier, which is all of them but one.
                "tier": self._tier,
                "perception": self._perception,
                "arrival": self._arrival,
                # 3.80.E: every decided arrival identity, with `verdict_s`.
                "arrival_verdicts": list(getattr(self.agent, "arrival_verdicts", ())),
                # 3.53: the cloud's answer to the identity question asked
                # AFTER an `arrived_unconfirmed` ending, once it was back.
                # Beside the outcome, never instead of it. None otherwise.
                "late_confirmation": dict(self._late) if self._late else None,
                # The teleop frame id the last decision was made on, so a
                # recorded walk can align decisions to pixels exactly instead
                # of by wall-clock coincidence. None for a backend that does
                # not stamp frames.
                "last_frame_seq": self._last_frame_seq,
                # Phase M5, all three description-only in themselves. The
                # verdict is built from them by control/health.py, which is
                # the only place that decides what "unhealthy" means.
                "ticks": self._ticks,
                "seconds_since_last_tick": (
                    round(time.monotonic() - self._last_tick_at, 2)
                    if self._last_tick_at is not None else None
                ),
                "tick_rate_hz": self._tick_rate_hz(),
                # 3.373.B C2: how long a tick takes (description only).
                "tick_time_s": self._tick_time_summary(),
                "sighting": self._sighting_dict(),
                # 3.31. The retry rule's state, and the explore policy's
                # goal counts -- absent (None) for a policy with no goals.
                "stuck_episodes": self._stuck_episodes,
                # 3.353.F: the route-health gate: the open hold's seconds and
                # the route's last answer age, or None; holds so far.
                "route_hold": self._route_status(),
                "cooling_down_s": (round(max(0.0, self._cooldown_until - self.clock()), 1)
                                   if self._cooldown_until is not None else None),
                "explore": ({"goals_sent": self.agent.goals_sent,
                             # 3.136.G: what each nav2 goal was, by its id.
                             # Copied in one call: the mission thread appends
                             # outside this lock.
                             "sent": [list(x) for x in list(self.agent.sent)],
                             # 3.136.B amendment 6: the cancels the brain sent, by id.
                             **(self._navigator.cancels_snapshot()
                                if isinstance(self._navigator, _GatedNavigator)
                                else {"cancels": [], "goal_end_done": True}),
                             "goals_failed": self.agent.goals_failed,
                             "last_event": self.agent.last_event,
                             # 3.105.B: why the last goal was refused, None once one is taken.
                             "goal_refused": getattr(self.agent, "goal_refused", None),
                             "camera_seen_m2": round(len(self.agent.seen)
                                                     * (self.agent.seen_res or 0) ** 2, 2),
                             # 3.77: goal-choice wall time, every choice.
                             "choice_ms": self.agent.choice_stats(),
                             # 3.88 A: ask mode, and the choice open now.
                             "asks": self._ask() is not None,
                             "ask": (self._ask().snapshot()
                                     if self._ask() is not None else None),
                             "choices": len(self.choices),
                             # 3.161: only with zones, so a plain mission's status is dev's.
                             **({"nogo": {"frame_id": self.nogo_frame,
                                          "zones": len(self.nogo_zones),
                                          "refused": getattr(self.agent, "zone_refusals", 0),
                                          "leaves": getattr(self.agent, "zone_leaves", 0),
                                          "dock_refused": list(self.nogo_dock_refused)}}
                                if self.nogo_zones or self.nogo_dock_refused else {}),
                             # 3.244: only with the stairs watch on (review).
                             **({"stairs": self.stairs.status()} if self.stairs is not None else {}),
                             # 3.263: only with felt obstacles on.
                             **({"felt": self.agent.felt_stats()}
                                if (getattr(self.agent, "felt", None) is not None
                                    or getattr(self.agent, "held_on", False)) else {})}
                            if self.explores else None),
                "tier_search": self.tier_search,
                # 3.46: counts only; the list is GET /mission/inventory.
                "inventory": (self.inventory.counts()
                              if self.inventory is not None else None),
                # 3.252.J: what the start and end lines got (no words).
                "speech": {k: (dict(v) if v else None) for k, v in self.speech.items()},
                "log_tail": self._log[-LOG_TAIL_LINES:],
            }

    # ---------- internal ----------

    def _turns_readout(self) -> dict:
        """R1's readout, with the reading that makes it honest.

        **Reversals alone reward a spin.** A robot turning RIGHT for ever
        never reverses, so "0 reversed" read as success on the first run
        anyone watched -- 98 turns in 120 steps, all one way, target never
        seen. That is `median_command_run`'s failure in new clothes, which
        this readout was introduced to avoid. So it also reports what SHARE
        of the mission's steps were turns, and names a spin when most steps
        were turns in one direction: the pair a person needs to tell "aimed
        and drove" from "stood still and rotated".

        The rule lives here, not in the page, so there is one definition and
        a test for it (M5's rule: the twin renders a verdict, never invents
        one).
        """
        steps = len(self.agent.history)
        share = (self._turns / steps) if steps else 0.0
        spinning = (steps >= SPIN_MIN_STEPS and share >= SPIN_TURN_SHARE
                    and self._reversals <= SPIN_MAX_REVERSAL_SHARE * self._turns)
        return {"count": self._turns, "reversals": self._reversals,
                "last_turn_deg": self._last_turn_deg,
                "share": round(share, 3), "spinning": spinning}

    def _guarded_vision(self, frame: dict) -> dict:
        """The agent's vision_fn, wrapped in B3.2's timeout. Raises
        VisionUnavailable, which tick() turns into the failure budget.

        Also where room-level step memory (docs/guides/AGENT-HARNESS.md section 10)
        reaches the vision call: if self.vision_fn carries a
        set_searched_rooms attribute (brain/navigate.py's vision_fn_for()
        does; the rule-based default does not), refresh it from
        MissionMemory right before every call. This lives here rather than
        in the agent because self.memory only exists on this side of the
        seam at call time -- vision_fn is bound before the mission's
        MissionMemory is constructed."""
        # 3.460.C: this call's own capture, spent whatever comes back.
        asked, (capture, self._capture) = frame, (self._capture, None)
        set_searched_rooms = getattr(self.vision_fn, "set_searched_rooms", None)
        if set_searched_rooms is not None:
            set_searched_rooms(sorted(self.memory.searched_rooms))
        # 3.272.B: the tiered policy reads the scan to know an arrival frame
        # before the agent judges it (its sighting then asks for no box);
        # only near returns matter, so the robot casts no farther.
        set_scan_reader = getattr(self.vision_fn, "set_scan_reader", None)
        if set_scan_reader is not None:
            read_scan = functools.partial(self.robot.get_scan, max_range_m=ARRIVAL_SCAN_RANGE_M)
            set_scan_reader(read_scan if self._reads is None else self._reads.tier_reader(read_scan),
                            getattr(self.robot, "describe", None))

        # Phase C's seam. Odometry rides IN THE FRAME, the way pan/tilt
        # already do (1.15.3), rather than being handed to the policy as a
        # second channel -- so a policy that wants it reads one dict and a
        # policy that does not is unchanged. It is attached here rather
        # than where the frame is built because this is the only place
        # that holds both the robot and the vision call.
        #
        # A backend with no encoders returns the honest no-op and the
        # frame carries `usable: False`, which the tiered policy reads as
        # "fall back to counting frames" -- never as "has not moved".
        # Failure to read it at all is non-fatal on purpose: odometry is
        # an input to a *pacing* decision, and a mission that died because
        # an encoder route 500'd would be a worse robot than one that
        # paced itself on frame count for a while.
        try:
            frame = {**frame, "odometry": self.robot.get_odometry()}
            self._tick_odometry = frame["odometry"]          # 3.373.I: the step row's
            self._db_call("odometry", frame["odometry"])     # 3.359: distance driven
            if self._sight_on:
                self._note_odometry(frame["odometry"], frame.get("pan_deg"))
        except Exception as e:  # noqa: BLE001
            logger.debug("odometry unavailable this frame: %s", e)
        if self.mission_policy.paid_call_per_step:
            with self._lock:
                self._cloud_calls += 1
        began, called = time.monotonic(), self.clock()
        try:
            with self._reads.quiet() if self._reads is not None else contextlib.nullcontext():
                scene = call_with_timeout(self.vision_fn, frame, timeout_s=self.vision_timeout_s)
        except TimeoutError as e:
            self._count_frame("no_answer")
            raise VisionUnavailable(f"vision timed out after {self.vision_timeout_s}s") from e
        except Exception as e:  # noqa: BLE001
            self._count_frame("no_answer")
            raise VisionUnavailable(f"vision call failed: {e}") from e
        finally:
            self._db_call("vision_wall", time.monotonic() - began)   # 3.359
            self._call_wait_s += max(0.0, self.clock() - called)     # 3.432
        if self._sight_on:
            self._join_sight(capture, asked, scene)
        return scene

    def confirm_timeout_s(self) -> float:
        """3.56: the arrival confirmation's own deadline, never longer than
        B3.2's (a drill's shortened `vision_timeout_s` shortens it too). The
        brain builds the confirmation's HTTP client with this deadline."""
        return min(self.arrival_confirm_timeout_s, self.vision_timeout_s)

    def confirm_guard_s(self) -> float:
        """The runner's backstop above `confirm_timeout_s()`."""
        t = self.confirm_timeout_s()
        return t + min(CONFIRM_GUARD_GRACE_MAX_S, 0.25 * t)

    def late_pending(self) -> Optional[str]:
        """3.76 G1: "out" while a confirmation (the mission's own, or a late
        one) is still in flight; "value" or "error" once a late call that
        outlived its guard has ended -- the next late_ask() returns that
        answer or raises LateCallFailed, sending nothing; else None."""
        if self._confirm_alive():
            return "out"
        box = self._late_box
        if box is None:
            return None
        return "value" if "value" in box else ("error" if "error" in box else None)

    def _confirm_alive(self) -> bool:
        t = self._confirm_thread
        return t is not None and t.is_alive()

    def _refresh_tier_stats(self) -> None:
        stats = self._policy_stats()
        with self._lock:
            if stats is not None and self._tier is not None:
                self._tier = {**self._tier, "stats": stats}

    def _set_confirm_thread(self, thread: threading.Thread) -> None:
        self._confirm_thread = thread

    def _cloud_only_confirmer(self, confirm):
        """3.80.O: the policy's cloud-only confirmer, else its
        `confirm_arrival` told to skip the local tier, else None (a confirmer
        that cannot skip it is not asked)."""
        only = getattr(self.vision_fn, "cloud_only_confirmer", None)
        if only is not None:
            return only()
        return functools.partial(confirm, local_ok=False) if _takes_local_ok(confirm) else None

    def _judged_confirm(self, frame: dict, local_ok: bool = True) -> dict:
        """3.162: `_guarded_confirm`, remembering the frame a yes was given on.
        3.288.D: after a hold since a confirmation, the confirmed identity is
        reused (`_reused_identity`), never asked again."""
        called = self.clock()
        try:
            return self._judge_identity(frame, local_ok)
        finally:
            self._call_wait_s += max(0.0, self.clock() - called)     # 3.432

    def _judge_identity(self, frame: dict, local_ok: bool) -> dict:
        with self._lock:
            rejudge = self._rejudge
        if rejudge is not None:
            verdict = self._reused_identity(rejudge)
        else:
            # The place it is asked about, before the call: a person may
            # drive the robot away while it is out.
            point = self._arrival_point_now()
            verdict = self._guarded_confirm(frame, local_ok)
            if isinstance(verdict, dict) and verdict.get("confirmed"):
                verdict = {**verdict, CONFIRMED_PLACE: point}
        if (isinstance(verdict, dict) and verdict.get("confirmed")
                and verdict.get("tier") != "reused"):
            # Thermos (3.288.D): a reused identity was put to no model; the
            # frame a yes was given on stays the confirmed one.
            with self._lock:
                if not self._ended():         # an abandoned tick's answer holds nothing
                    self._judged_frame = frame
        return verdict

    def _guarded_confirm(self, frame: dict, local_ok: bool = True) -> dict:
        """The policy's `confirm_arrival` (brain/tiered.py), wrapped in
        B3.2's timeout like `_guarded_vision`. A policy without one cannot
        confirm identity, so its arrivals are never confirmed (1a)."""
        confirm = getattr(self.vision_fn, "confirm_arrival", None)
        if confirm is None:
            return {"confirmed": False, "cloud_called": False,
                    "reason": "this policy has no cloud to confirm identity"}
        # 3.91.C, the tiers' order (the user, 2026-10-24): once the cloud has
        # spoken about the candidate in view, the local VLM may not overrule
        # it. Decided here, where the policy itself is in hand (the agent's
        # vision_fn is this runner's wrapper): a no the cloud holds refuses
        # the arrival free; otherwise the cloud alone is asked (3.80.O's path).
        judged, verdict = _held_no_route(self.vision_fn, frame)
        if judged is not None:
            # 3.91.D2: the sim's geometry over a held cloud no, free. A Stop
            # that landed first leaves it undecided, as every return below.
            with self._lock:
                running = self._running
            return judged if running else {
                "confirmed": False, "undecided": True, "cloud_called": False,
                "reason": "the mission ended during the identity check"}
        if verdict == "no":
            return {"confirmed": False, "cloud_called": False, "tier": "cloud",
                    "reason": "the cloud said this candidate is not the target; "
                              "not asked again"}
        if verdict == "wait":
            return {"confirmed": False, "undecided": True, "cloud_called": False,
                    "reason": "the cloud's no stands and the call cap is spent; "
                              "waiting for it to be released"}
        if verdict == "ask":
            local_ok = False
        # 3.56: the whole step -- waiting for calls still out, then the call
        # -- shares ONE deadline, B3.2's `vision_timeout_s`, as it did before
        # the confirmation had a deadline of its own. The arrival tick stays
        # bounded, so B3.3's tick deadline never aborts a mission that B3.2
        # should have counted.
        deadline = time.monotonic() + self.vision_timeout_s

        def left(what: str) -> float:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                # call_with_timeout(0) would run unbounded; never pass it.
                msg = f"{what}: no time left of {self.vision_timeout_s:g}s"
                raise VisionUnavailable(msg) from CloudUnavailable(msg)
            return remaining

        # 3.80.C: the local VLM first. A verdict -- yes, no or undecided --
        # ends the tick with no cloud call, and nothing waits on a cloud
        # trigger still out, which the local answer does not need. It may use
        # what is left of the step minus a cloud confirmation's guard (an
        # absent VLM hands the SAME frame to the cloud), or half of what is
        # left when B3.2's deadline is too short for both (a drill). A local
        # call that outlives that is an unable answer, never a cloud outage.
        local = getattr(self.vision_fn, "confirm_local", None)
        cloud = getattr(self.vision_fn, "confirm_cloud", None)
        if not local_ok:
            # 3.80.O: an arrival the local VLM's box led to; the cloud decides
            # (never the local tier, which would confirm its own sighting).
            confirm = self._cloud_only_confirmer(confirm)
            if confirm is None:
                return {"confirmed": False, "undecided": True, "cloud_called": False,
                        "reason": "no cloud-only confirmer for a local-led arrival"}
            free = getattr(self.vision_fn, "wait_local_free", None)
            remaining = left("the local question in flight")
            if free is not None and not free(max(remaining - self.confirm_guard_s(),
                                                  remaining / 2)):
                # A frame's question still holds the local VLM (review): not a
                # cloud outage -- undecided, asked again next frame.
                return {"confirmed": False, "undecided": True, "cloud_called": False,
                        "reason": "a local question is still in flight; asking again"}
            with self._lock:
                running = self._running
            if not running:
                # A Stop during that wait: nothing paid for an ended mission,
                # and nothing refused either (review).
                return {"confirmed": False, "undecided": True, "cloud_called": False,
                        "reason": "the mission ended during the identity check"}
        elif (local is not None and cloud is not None
                and getattr(self.vision_fn, "local_identity_fn", None) is not None):
            # Only with a local tier configured: without one the step is
            # exactly what it was before 3.80 (`confirm_arrival`).
            remaining = left("the local identity check")
            budget = max(remaining - self.confirm_guard_s(), remaining / 2)
            begin = getattr(self.vision_fn, "begin_local", None)
            call_id = begin() if begin is not None else None
            try:
                verdict = (call_with_timeout(local, frame, call_id, timeout_s=budget)
                           if call_id is not None
                           else call_with_timeout(local, frame, timeout_s=budget))
            except TimeoutError:
                abandon = getattr(self.vision_fn, "abandon_local", None)
                verdict = abandon(call_id) if abandon is not None else None
                logger.warning("the local identity check outlived %.1f s; counted unable",
                               budget)
            if verdict is not None:
                return verdict
            with self._lock:
                running = self._running
            if not running:
                # A Stop landed during the local check (close() drops the
                # client, which reads as absent): the cloud is not asked for
                # a mission that has ended (bug pass, 2026-10-14; 3.76 E's
                # class). Undecided, as the same returns around it (3.76 L2:
                # without it the agent recorded a refusal for a Stop).
                return {"confirmed": False, "undecided": True, "cloud_called": False,
                        "reason": "the mission ended during the identity check"}
            confirm = cloud

        # An async trigger call still out is waited for first (its deadline
        # is the triggers'); only then does the confirmation's own, shorter
        # clock start, so a healthy but slow trigger is never charged to it.
        settle = getattr(self.vision_fn, "wait_inflight", None)
        if settle is not None:
            try:
                call_with_timeout(settle, timeout_s=left("waiting for an earlier cloud call"))
            except TimeoutError as e:
                # Charged to B3.2 here, so the policy forgets that call:
                # its late failure must not be counted a second time.
                abandon = getattr(self.vision_fn, "abandon_inflight", None)
                if abandon is not None:
                    abandon()
                msg = f"an earlier cloud call outlived {self.vision_timeout_s:g}s"
                raise VisionUnavailable(msg) from CloudUnavailable(msg)
        prev = self._confirm_thread
        if prev is not None and prev.is_alive():
            # The last confirmation outlived its guard and is still out.
            # Another call beside it would break "one call in flight". Wait
            # for it (up to one guard) so the budget is spent at the cloud's
            # pace, not the tick's; still out, it is the same unreachable cloud.
            prev.join(min(self.confirm_guard_s(), left("waiting for a confirmation still out")))
            if prev.is_alive():
                msg = "the previous arrival confirmation is still in flight"
                raise VisionUnavailable(msg) from CloudUnavailable(msg)
        with self._lock:
            running = self._running
        if not running:
            # A Stop during the waits above pays nothing (3.80.O review; on
            # every path since 3.76 K2 -- the plain one bought a call).
            return {"confirmed": False, "undecided": True, "cloud_called": False,
                    "reason": "the mission ended during the identity check"}
        guard = min(self.confirm_guard_s(), left("the arrival confirmation"))
        try:
            return call_with_timeout(confirm, frame, timeout_s=guard,
                                     on_start=self._set_confirm_thread)
        except TimeoutError as e:
            # The confirmation waits only on cloud calls (brain/tiered.py
            # confirm_arrival), so its hang is the cloud's (3.47).
            msg = f"arrival confirmation timed out after {guard:g}s"
            raise VisionUnavailable(msg) from CloudUnavailable(msg)
        except Exception as e:  # noqa: BLE001
            raise VisionUnavailable(f"arrival confirmation failed: {e}") from e

    def _handle_vision_failure(self, error: Exception) -> bool:
        cloud = _caused_by(error, CloudUnavailable)
        with self._lock:
            running = self._running
            if running:
                self._vision_failures += 1
                failures, budget = self._vision_failures, self.max_vision_failures
                # 3.47. An arrival confirmation that raised carries THIS
                # tick's arrival readout (brain/agent.py); kept only when it
                # failed because the cloud was unreachable, and only for the
                # current run of failures -- a tick that succeeds clears it
                # with the count. No move executes on a failed tick, so it is
                # where the robot is.
                readout = getattr(error, "arrival_readout", None)
                if readout is not None:
                    # A confirmation that failed on OUR side (a 401) drops
                    # any readout held from earlier in the run.
                    self._failed_arrival = readout if cloud else None
                    self._failed_arrival_frame = (
                        getattr(error, "arrival_frame", None) if cloud else None)
                pending = self._failed_arrival
                pending_frame = self._failed_arrival_frame
                # Logged under the lock (the RLock _finish takes), so a
                # stop() can never put its end line before this one.
                self._log_line(f"vision failure {failures}/{budget}: {error}")
        if not running:
            # stop()/abort() already ended it and stopped the car. A late
            # failure does nothing at all: not counted, not logged, and no
            # stop -- this runner no longer owns the robot, and the server
            # refuses nobody's stop, so one now would halt a person at the
            # D-pad or the next mission (3.47, third review).
            return False
        # Stop the car on every blind step, not only on the last one.
        self._safe_stop()
        if failures < budget:
            return self._running
        # `arrived_unconfirmed` only when this run of failures includes an
        # arrival whose confirmation raised AND the failure that spends the
        # budget is the cloud being unreachable (brain/navigate.py raises
        # CloudUnavailable where the HTTP call is made). A local fault, or a
        # timeout nothing attributes to the cloud, still ends `failed`.
        if pending is not None and cloud:
            self._finish(ARRIVED_UNCONFIRMED, (
                f"arrived (lidar {pending.get('range_m')} m, streak "
                f"{pending.get('streak')}) but identity unconfirmed: vision "
                f"unavailable {failures} times in a row: {error}"),
                arrival={**pending, "state": "unconfirmed",
                         "reason": f"arrived, but the cloud could not be asked: {error}"},
                tier_stats=self._policy_stats(), arrival_frame=pending_frame)
            return False
        self._finish(FAILED, f"vision unavailable {failures} times in a row: {error}")
        return False

    def _handle_camera_failure(self, error: CameraUnavailable) -> bool:
        """3.153: a failed frame read. The tick took no action (every policy
        reads its frame first); the car is stopped, as on a blind vision
        tick, waits `CAMERA_RETRY_S` before the next one, and
        `max_camera_failures` in a row end the mission `failed`.
        A failure after stop()/abort() ended it does nothing, for the reason
        _handle_vision_failure gives."""
        with self._lock:
            running = self._running
            if running:
                self._camera_failures += 1
                failures, budget = self._camera_failures, self.max_camera_failures
                self._log_line(f"camera unavailable {failures}/{budget}: {error}")
        if not running:
            return False
        self._safe_stop()
        if failures < budget:
            self.idle(CAMERA_RETRY_S)
            return self._running
        self._finish(FAILED, f"camera unavailable {failures} times in a row: {error}")
        return False

    def _is_link_failure(self, error: BaseException) -> bool:
        """3.208: does this error end the tick as a robot-link failure?"""
        if self._link is None:
            return False
        shared = getattr(self.world, "link", None) is self._link
        return _link_failure(error, world_on_link=shared) is not None

    def _check_link(self, name: str) -> None:
        """3.208: the halt gate's question before a move -- did a robot
        request this step tick made go unanswered? If so, raise LinkLost: no
        move is made from partial sensing (a read some code swallowed counts
        too). Outside a step tick (no tally) it never refuses; requests from
        other threads are in no tick's tally."""
        tally = self._link_tally
        if tally is not None and tally.unanswered:
            raise LinkLost(f"a robot request went unanswered this tick "
                           f"({tally.last_error}); refusing {name}")

    def _note_link_answers(self) -> None:
        """3.208: if the link has answered anything since last looked at,
        it was alive then: its silence restarts now (runner clock), and time
        paused from here on is not silence. Under the lock."""
        if self._link is None:
            return
        answered = self._link.counts()[0]
        if answered != self._link_answers_seen:
            self._link_answers_seen = answered
            self._link_answered_at = self.clock()
            self._link_paused_at = self._paused_s()

    def _count_link_failure(self, error) -> Optional[str]:
        """3.208: one more link-failed tick. Under the lock. Returns the end
        reason when the budget is spent, else None."""
        self._note_link_answers()
        self._link_failures += 1
        failures = self._link_failures
        since = self._link_answered_at
        silent = 0.0
        if since is not None:
            silent = max(0.0, self.clock() - since - (self._paused_s() - self._link_paused_at))
        self._log_line(f"robot link {failures}/{self.link_max_failed_ticks}: {error} "
                       f"(no answer for {silent:.1f} s)")
        if failures >= self.link_max_failed_ticks:
            return (f"{LINK_FAILING}: {failures} ticks in a row with an "
                    f"unanswered request: {error}")
        if failures >= self.link_min_failed_ticks and silent >= self.link_dead_s:
            return (f"{LINK_LOST}: no answer for {silent:.1f} s, "
                    f"{failures} failed ticks in a row: {error}")
        return None

    def _link_tick_done(self) -> Optional[str]:
        """3.208: a step tick completed. Every request answered: the link's
        count resets. One went unanswered (a read swallowed; the gate made
        sure nothing moved): it is a link-failed tick all the same -- counted,
        and the end reason returned if that spends the budget. Under the
        lock; the caller finishes outside it."""
        self._note_link_answers()
        tally = self._link_tally
        if tally is not None and tally.unanswered:
            return self._count_link_failure(f"a robot request went unanswered "
                                            f"({tally.last_error})")
        self._link_failures = 0
        return None

    def _handle_link_failure(self, error: Exception) -> bool:
        """3.208: a step tick that a robot request with no answer ended
        (`_is_link_failure`). The tick records no step; the car is stopped (a
        stop is idempotent; the lost request itself is never sent again),
        and the next tick, after LINK_RETRY_S, decides afresh from new
        sensing. `_count_link_failure` says when the budget is spent. A
        failure after stop()/abort() ended it does nothing, for the reason
        _handle_vision_failure gives."""
        with self._lock:
            running = self._running
            end = self._count_link_failure(error) if running else None
        if not running:
            return False
        self._safe_stop()
        if end is not None:
            self._finish(FAILED, end)
            return False
        self.idle(LINK_RETRY_S)
        return self._running

    # ---------- 3.359: the end-of-mission debrief ----------

    def _db_begin(self) -> None:
        """At start, under `_lock`: the recorder, its clock mark set."""
        try:
            # The name is stored and reported, never branched on (3.295).
            named = {"policy": self.policy}
            self._db = debrief_mod.DebriefRecorder(
                target=self.memory.target_object, job=self.job,
                explores=bool(self.explores), **named)
            self._db.start(self.clock())
        except Exception as e:  # noqa: BLE001 -- a debrief never stops a mission
            logger.warning("debrief: recorder not started: %s", e)
            self._db = None

    def _db_call(self, name: str, *args) -> None:
        """One recorder call, timed and guarded: it never raises, and after
        the end only the build reads the recorder (3.359 D7)."""
        db = self._db
        if db is None:
            return
        t0 = time.perf_counter()
        try:
            with self._db_lock:
                if self._db_closed and name != "cloud":
                    return
                getattr(db, name)(*args)
                db.own_cost((time.perf_counter() - t0) * 1000.0)
        except Exception as e:  # noqa: BLE001
            if not self._db_error_logged:
                self._db_error_logged = True
                logger.warning("debrief: %s not recorded: %s", name, e)

    def _db_at(self) -> float:
        try:
            return float(self.clock() - (self._started_clock or 0.0))
        except Exception:  # noqa: BLE001
            return 0.0

    def _db_note_step(self, result) -> None:
        """The step hook, on the tick thread under `_lock`: the step, and a
        coverage sample from the explore agent's own map (no read)."""
        self._db_step = (result.action, bool(result.executed))
        at = self._db_at()
        self._db_call("step", result, at)
        if self.explores:
            self._db_call("coverage_from", at, self.agent)

    def _db_bucket(self, phase: Optional[str]) -> str:
        if phase in (debrief_mod.CHARGING, debrief_mod.RETURNING, debrief_mod.HELD):
            return phase
        if self._db_step is not None:
            action, executed = self._db_step
            return debrief_mod.bucket_for(action, executed, bool(self.explores))
        return phase or debrief_mod.OTHER

    def _db_spend(self, phase: Optional[str]) -> None:
        self._db_phase = phase
        if self._ended():
            return              # `_db_close` spends the last tick, to the end's clock
        self._db_call("spend", self._db_bucket(phase), self.clock())

    def _db_close(self, outcome: str) -> None:
        """At the end, with no I/O: the last tick's time, the find marked,
        and the recorder closed to every feed but late cloud answers."""
        if self._db is None:
            return
        try:
            end = self._ended_clock if self._ended_clock is not None else self.clock()
            self._db_call("spend", self._db_bucket(self._db_phase), end)
            if outcome == FOUND:
                self._db_call("found", float(end - (self._started_clock or 0.0)))
        except Exception as e:  # noqa: BLE001 -- a debrief never costs the end
            logger.warning("debrief: the end not recorded: %s", e)
        finally:
            with self._db_lock:
                self._db_closed = True

    def _debrief_in_background(self, outcome: str, note: str) -> None:
        """Build the debrief once the report (its map read) has landed, or
        DEBRIEF_REPORT_WAIT_S has passed; then `status.debrief` and the sink."""
        try:
            self.report_done.wait(DEBRIEF_REPORT_WAIT_S)
            with self._lock:
                report = dict(self._report) if self._report else {}
                rooms = set(self.memory.visited_rooms)
                rooms.update(getattr(self.agent, "rooms_entered", ()) or ())
                report.setdefault("rooms_entered", sorted(rooms))
                elapsed = self._elapsed_s()
                paused = self._paused_s()
                stats = self._policy_stats()
                if stats is None and self._tier:
                    stats = (self._tier or {}).get("stats")
                verdicts = list(getattr(self.agent, "arrival_verdicts", ()) or ())
                survey = (self.room_labeller.status()
                          if self.room_labeller and not self.find_room_labels else None)
                explore = ({"goals_sent": getattr(self.agent, "goals_sent", None),
                            "goals_failed": getattr(self.agent, "goals_failed", None),
                            "last_event": getattr(self.agent, "last_event", None)}
                           if self.explores else None)
                inv = None
                if self.inventory is not None:
                    rows = (self.inventory_report() or {}).get("reported") or []
                    inv = [{"label": r.get("label"), "belief": round(float(r.get("belief") or 0), 2),
                            "looks": r.get("hits"), "room": r.get("room")}
                           for r in sorted(rows, key=lambda r: -float(r.get("belief") or 0))[:12]]
                label_calls = getattr(self.room_labeller, "calls", None) if self.room_labeller else None
                vision_calls = self._cloud_calls if self.mission_policy.paid_call_per_step else None
                holds = {"count": self._holds, "held_s": round(self._person_held_s(), 1)}
            with self._db_lock:
                debrief = self._db.build(
                    outcome=outcome, end_reason=note, elapsed_s=elapsed, paused_s=paused,
                    tier_stats=stats, arrival_verdicts=verdicts, report=report,
                    vision_cloud_calls=vision_calls, survey=survey, explore=explore,
                    inventory=inv, room_label_calls=label_calls, holds=holds)
                frames = self._db.frames()
            debrief["mission_id"] = self.report_id
            with self._lock:
                self._debrief = debrief
            if self.debrief_sink is not None:
                self.debrief_sink(debrief, frames)
        except Exception as e:  # noqa: BLE001 -- a debrief lost, never the mission
            logger.warning("debrief not built: %s", e)
        finally:
            self.debrief_done.set()

    def _policy_stats(self) -> Optional[dict]:
        """The policy's own counters, or None. The held `_tier` is the last
        SUCCESSFUL tick's snapshot and predates the calls that raised. Never
        allowed to fail a finish. Safe under the runner's lock (an RLock;
        the policy's `as_dict()` takes none), where `_ship_late_metrics()`
        calls it so a row and its counters are read in one step."""
        as_dict = getattr(getattr(self.vision_fn, "stats", None), "as_dict", None)
        if as_dict is None:
            return None
        try:
            return as_dict()
        except Exception as e:  # noqa: BLE001
            logger.warning("reading the policy's stats failed: %s", e)
            return None

    # 3.156 D2: the ends that go home, and the ones that never do.
    RETURNS = (FOUND, ROOM_REACHED, EXHAUSTED, OUT_OF_BUDGET, ARRIVED_UNCONFIRMED, BLOCKED)

    def _return_wanted(self, outcome: str) -> Optional[str]:
        """"go", or why not (status's `skipped` reason). None: off."""
        if not self.return_to_dock:
            return None
        if outcome == CANCELLED:
            return "person"
        if outcome not in self.RETURNS:
            return "fault"
        if outcome == OUT_OF_BUDGET and self._battery_level in (BATTERY_LEVEL_RESERVE,
                                                                 BATTERY_LEVEL_POWEROFF):
            return "battery_reserve"
        if self._dock is None:
            return "no_dock"
        if self._navigator is None:
            return "no_nav2"
        return "go"

    def _finish(self, outcome: str, note: str, **kw) -> None:
        """Every end comes here. 3.156: an end D2 sends home first holds the
        decided outcome and starts the return (the mission runs on, driving
        home); an end that lands DURING the return (a person's Stop, B3.3's
        abort) ends the return there, and the mission with the outcome
        decided before it."""
        go = False
        interrupt = None
        if outcome in self.RETURNS:
            self._late_dock(force=True)     # 3.194: once more before `no_dock`
        with self._lock:
            if self._ended():
                return
            self._close_hold_locked()       # 3.288.B: ended in a hold (review)
            self._close_route_hold_locked()  # 3.353.F: ...or in a route hold (review)
            pending = self._pending_end
            if pending is None:
                why = self._return_wanted(outcome)
                if why == "go":
                    self._pending_end = (outcome, note, kw)
                    self._return_trip = self._new_return_trip()
                    self._return = {"state": "returning", "after": outcome,
                                    "decided_at_s": self._elapsed_s(),
                                    **self._return_trip.summary()}
                    self._log_line(f"{outcome}: {note} -- returning to the dock")
                    go = True
                elif why is not None:
                    self._return = {"state": docking.SKIPPED, "reason": why}
            elif self._charging is not None:
                # 3.156.D7f: a person's end, or B3.3's abort, on the charger.
                cancelled = outcome == CANCELLED
                self._charge_ended(docking.CANCELLED if cancelled else docking.FAILED,
                                   (kw.get("cancelled_by") or "stop") if cancelled else note)
                if cancelled:
                    interrupt = {"note": note, **{k: kw.get(k) for k in ("cancelled_by", "via", "by")}}
                else:
                    self._error = f"while charging: {note}"
            elif (self._return or {}).get("state") == "returning":
                cancelled = outcome == CANCELLED
                reason = (kw.get("cancelled_by") or "stop") if cancelled else note
                self._return = {**(self._return or {}),
                                **(self._return_trip.summary() if self._return_trip else {}),
                                "state": docking.CANCELLED if cancelled else docking.FAILED,
                                "reason": reason}
                if cancelled:
                    # 3.399.X: a shutdown's "stop" and a person's read the same.
                    self._return["via"] = kw.get("via")
                self._log_line(f"return {self._return['state']}: {reason}")
                if cancelled:
                    interrupt = {"note": note, **{k: kw.get(k) for k in ("cancelled_by", "via", "by")}}
                else:
                    self._error = f"during the return: {note}"     # B3.3's abort stays visible
        if go:
            self._safe_stop()
            if self._navigator is not None:
                # The search's own goal, which the brain's stop spares: ended
                # now, not when the return's first goal replaces it.
                self._navigator.cancel_own()
            return
        if pending is not None:
            outcome, note, kw = pending
            if interrupt is not None:
                kw = {**kw, "interrupt": interrupt}
        self._end(outcome, note, **kw)

    def _refusal(self, e: Exception) -> tuple:
        """What a refusal on the way home or on the charger means: the
        (state, reason) that ends the phase, and a person's intervention."""
        if isinstance(e, BatteryReserve):
            return (docking.FAILED, "battery_reserve"), None
        if isinstance(e, AutonomyLapsed):
            return (docking.FAILED, f"autonomy_lapsed: {e}"), None
        if isinstance(e, StoppedByPerson):
            return (docking.CANCELLED, f"stop: {e}"), self._stopped_by(str(e))
        holder = _PREEMPTED_BY.match(str(e))
        if holder and driver_priority(holder.group(1)) != DRIVER_MANUAL:
            # An autonomous holder took over: a fault, as _finish_preempted reads it.
            return (docking.FAILED, f"error: preempted by an autonomous driver: {e}"), None
        return (docking.CANCELLED, f"preempted: {e}"), {
            "note": str(e), "cancelled_by": "dpad", "via": VIA_PREEMPTED,
            "by": holder.group(1) if holder else None}

    def _stopped_by(self, detail: str) -> dict:
        """The end a latched Stop's refusal makes: a person's, or (M80) the
        robot server's own, which is no intervention (`_intervention_line`)."""
        if _STOPPED_SEARCH.match(detail):       # 3.399.R: as `/mission/stop` ends it
            self.operator_stopped = True
            return {"cancelled_by": "stop", "via": VIA_BRAIN_STOP, "note": LOOP_CANCELLED_NOTE}
        who = _STOPPED_BY.match(detail)
        server = who is not None and who.group(1) == SERVER_SHUTDOWN
        end = {"cancelled_by": "stop", "via": VIA_ROBOT_STOP}
        if server:
            return {**end, "note": f"the robot server is shutting down: {detail}", "by": SERVER_SHUTDOWN}
        return {**end, "note": f"stopped by a person: {detail}"}

    def _new_return_trip(self) -> docking.ReturnTrip:
        return docking.ReturnTrip(
            self._dock, self._navigator, self.agent.safety, self.world.get_pose,
            self.clock, wait_s=self.return_wait_s, idle=self.idle,
            get_map=self.world.get_map)

    @staticmethod
    def _person_holder(e: BaseException) -> Optional[tuple]:
        """3.288.E: (detail, by) when the refusal `e` is a person taking the
        robot -- a plain `Preempted` naming a MANUAL holder, or no holder
        (read as a person, as `_finish_preempted` reads it) -- else None: a
        Stop, the battery, a lapsed autonomy and an autonomous holder are no
        hold, and end the phase as `_refusal` says."""
        if not isinstance(e, Preempted) or isinstance(
                e, (StoppedByPerson, AutonomyLapsed, BatteryReserve)):
            return None
        detail = str(e)
        holder = _PREEMPTED_BY.match(detail)
        if holder and driver_priority(holder.group(1)) != DRIVER_MANUAL:
            return None
        return detail, (holder.group(1) if holder else None)

    def _own_goal_refusal(self, e: BaseException) -> bool:
        """The robot server's `a nav2 goal is ...` refusal while the goal in
        progress is this mission's own last accepted one (read now)."""
        return (isinstance(e, Preempted) and str(e).startswith(GOAL_IN_PROGRESS)
                and self._navigator is not None
                and callable(getattr(self._navigator, "own_goal_live", None))
                and self._navigator.own_goal_live())

    def _phase_refused(self, e: BaseException) -> None:
        """3.288.E: a refusal heard by the pause's probe on the trip home or
        the charger: a person still holding it keeps it paused; anything
        else ends that phase as a refusal of its own step would."""
        held = self._person_holder(e)
        if held is not None:
            self._hold(*held)
            return
        got, person = self._refusal(e)
        if self._charging is not None:
            self._charge_over(self._charging, got, person, self.clock())
        elif self._return_trip is not None:
            self._return_over(self._return_trip, got, person)

    def _resume_return(self, trip) -> None:
        """3.288.E: the person let go on the trip home. The trip's own goal,
        if still live, is ended, and the trip starts again from here."""
        if self._navigator is not None:
            self._navigator.cancel_own()
        trip.resume(self._last_hold_s)
        with self._lock:
            if self._running and self._return_trip is trip:
                self._return = {**(self._return or {}), **trip.summary()}

    def _reserve_hold_over(self, words: str) -> bool:
        """3.288.E (second opinion; reviews): a charger hold whose probe hears
        Reserve. Off the dock or off its contacts nothing charges and
        autonomy is refused (no drive back), so the hold would never end. Its
        own record (`_reserve_hold`, opened at the first such probe of this
        hold; `Charge` itself is not touched, so its samples and stall clock
        stay the wait's): the charge ends `left_dock` (a usable pose more
        than `LEFT_DOCK_M` off the dock) or `no_charge` (no rise of
        `CHARGE_RISE_V` in the charge's stall time since that first probe),
        with the decided outcome -- but only once the robot has stood within
        RESERVE_STILL_M for RESERVE_STILL_S since a usable pose last showed
        it moving (an unknown pose never counts as still moving or still
        standing: the clock runs on from the last one seen), so the end's
        stop never lands on a person still driving it. Reads only (bounded),
        nothing sent. True when it ended the charge."""
        charge, now = self._charging, self.clock()
        if charge is None:
            return False
        rec = self._reserve_hold
        if rec is None:
            rec = self._reserve_hold = {"v0": None, "rose_at": now, "xy": None, "still_at": now}
        try:
            reading = call_with_timeout(self.robot.get_battery, timeout_s=PERSON_PROBE_S) or {}
            v = reading.get("v") if reading.get("usable") else None
        except Exception:  # noqa: BLE001 -- no reading: no rise seen
            v = None
        if isinstance(v, (int, float)):
            self._battery_v, self._battery_level = float(v), reading.get("level")   # the status's
        try:
            pose = call_with_timeout(self.world.get_pose, timeout_s=POSE_READ_S) or {}
        except Exception:  # noqa: BLE001 -- no pose: the clocks run on
            pose = {}
        off = None
        if pose.get("usable"):
            xy = (pose["x_m"], pose["y_m"])
            if rec["xy"] is None or math.dist(xy, rec["xy"]) > RESERVE_STILL_M:
                # Moved (or first seen): stillness from now, and the voltage
                # judged afresh -- a pack sagging under the person's driving
                # recovers when it stops, which is no charge.
                rec.update(xy=xy, still_at=now, v0=None, rose_at=now)
            off = docking.pose_error(charge.dock, pose)[0]
        if isinstance(v, (int, float)):
            if rec["v0"] is None:
                rec["v0"] = v
            elif v >= rec["v0"] + docking.CHARGE_RISE_V:
                rec["v0"], rec["rose_at"] = v, now
        if now - rec["still_at"] < RESERVE_STILL_S:
            return False
        if off is not None and off > docking.LEFT_DOCK_M:
            got = ("left_dock", f"moved {off:.2f} m from the dock")
        elif now - rec["rose_at"] >= charge.stall_s:
            got = ("no_charge", f"no rise of {docking.CHARGE_RISE_V:g} V in {charge.stall_s:.0f} s")
        else:
            return False
        self._charge_over(charge, (got[0], f"{got[1]}, in a person's hold at Reserve: "
                                           f"no drive back ({words})"), None, now)
        return True

    def _charge_rehome(self, charge, reason: str) -> None:
        """3.288.E: a person held the robot on the charger and left it off
        the dock (`left_dock`): driven back -- a new trip home, and the
        charge begins again there, counted as the same cycle -- rather than
        ending the mission there."""
        with self._lock:
            if not self._running or self._charging is not charge:
                return
            self._charged_s += max(0.0, self.clock() - self._charge_from)
            self._charge_from = None
            self._charging = None
            self._charge_again = True           # the charge at the dock is this cycle (`_start_charge`)
            self._charge_wanted = True
            self._charge = {**self._charge, "state": "returning",
                            "reason": f"left the dock in a person's hold ({reason}); "
                                      "driving back to it"}
            self._return_trip = self._new_return_trip()
            self._return = {**(self._return or {}), "state": "returning", "reason": None,
                            **self._return_trip.summary()}
            self._log_line(f"a person left the robot off the dock ({reason}): "
                           "driving back to charge")

    # -- 3.156.D: recharge and resume (D7) --------------------------------

    def _want_charge(self) -> None:
        if self.recharge_resume and self._charges < docking.MAX_CHARGES:
            self._charge_wanted = True

    def _charge_record(self) -> dict:
        return self._charge or {"state": None, "reason": None, "cycles": 0,
                                "resume_v": self.resume_v, "v": None, "history": []}

    def _charge_refused(self, state: str, reason: str) -> Optional[dict]:
        """Why a docked (or not) return does not charge; None: it does."""
        if state != docking.DOCKED:
            return {"state": "not_docked", "reason": f"return {state}: {reason}"}
        if self.mission_time_limit_s:
            left = self.mission_time_limit_s - (self._elapsed_s() - self._paused_s())
            if left < docking.RESUME_MIN_S:
                return {"state": "no_time", "reason": f"{left:.0f} s of the limit left"}
        return None

    def _start_charge(self) -> None:
        now = self.clock()
        if self._charge_again:
            self._charge_again = False          # 3.288.E: driven back after a hold; the same cycle
        else:
            self._charges += 1
        self._charge_from, self._charge_probed_at = now, None
        self._still_reset()                 # 3.432: the search begins again after it
        self._charging = docking.Charge(self._dock, self.resume_v, now, self.charge_stall_s)
        self._charge = {**self._charge_record(), "state": "charging", "reason": None,
                        "cycles": self._charges}
        self._log_line(f"charging on the dock ({self._charges} of at most "
                       f"{docking.MAX_CHARGES}), resuming at {self.resume_v:g} V")

    def _charge_ended(self, state: str, reason: str) -> None:
        """Under the lock: the wait is over, the time on it counted."""
        self._charged_s += max(0.0, self.clock() - self._charge_from)
        self._charge_from = None
        self._charging = None
        self._charge = {**self._charge, "state": state, "reason": reason}
        self._log_line(f"charge {state}: {reason}")

    def _read_charge_v(self) -> Optional[float]:
        try:
            reading = self.robot.get_battery() or {}
        except Exception:  # noqa: BLE001 -- a lost reading; no rise, so the stall rule answers
            return None
        v = reading.get("v") if reading.get("usable") else None
        if not isinstance(v, (int, float)):
            return None
        self._battery_v = float(v)
        self._battery_level = reading.get("level")
        return float(v)

    def _charge_tick(self) -> bool:
        """One look at the charger. Nothing moves, so a person's Stop or
        D-pad has nothing to refuse: D7f's probe asks. A link lost for a
        moment is not an end (the stall rule bounds it)."""
        with self._lock:
            self._last_tick_at = time.monotonic()
        charge = self._charging
        if charge is None:
            return self._running
        if self._held is not None:
            # 3.288.E: a person holds the robot on the charger -- paused, as
            # the search is (B's probe); the wait goes on once they let go.
            if not self._held_tick():
                return self._running
            charge.held(self._last_hold_s)
        got = person = None
        now = self.clock()
        if self._charge_probed_at is None or now - self._charge_probed_at >= docking.CHARGE_PROBE_S:
            self._charge_probed_at = now
            try:
                self._gated.look_center()
            except MissionHalted:
                return False
            except BatteryReserve:
                pass        # the ladder at Reserve on the charger: what charging is for
            except (AutonomyLapsed, StoppedByPerson, Preempted) as e:
                held = self._person_holder(e)
                if held is not None:
                    self._hold(*held)           # 3.288.E: paused, not ended
                    return self._running
                got, person = self._refusal(e)
            except Exception as e:  # noqa: BLE001 -- see docstring
                logger.warning("charge probe failed: %s", e)
        if got is None:
            elapsed = self._elapsed_s()
            if elapsed is not None and elapsed >= self.mission_wall_limit_s:
                got = ("wall_limit", f"{self.mission_wall_limit_s:g} s, charges and all")
            else:
                v = self._read_charge_v()
                try:
                    pose = self.world.get_pose()
                except Exception:  # noqa: BLE001 -- no pose this tick decides nothing
                    pose = None
                got = charge.observe(v, pose, now)
        if got is None:
            with self._lock:
                if self._charging is not charge:
                    return self._running
                self._charge = {**self._charge, "v": charge.v, "from_v": charge.from_v,
                                "charging_s": round(now - charge.t0, 1)}
            self.idle(docking.CHARGE_POLL_S)
            return self._running
        if got[0] == "left_dock" and charge.holds:
            # 3.288.E: off the dock after a person's hold on it: back to it.
            self._charge_rehome(charge, got[1])
            return self._running
        return self._charge_over(charge, got, person, now)

    def _charge_over(self, charge, got: tuple, person: Optional[dict], now: float) -> bool:
        """The wait on the charger is over (`got`: its state and reason):
        resumed, or the mission ends with the outcome decided before it."""
        state, reason = got
        with self._lock:
            if self._charging is not charge:
                return self._running            # a Stop landed first and ended it
            if state == "resumed":
                self._charge["history"].append({
                    "from_v": charge.from_v, "to_v": charge.v,
                    "seconds": round(now - charge.t0, 1),
                    "at_s": round(self._elapsed_s(), 1),
                    "after": self._pending_end[1][:120]})
                self._charge_ended(state, reason)
                self._pending_end = None
                self._return_trip = None
                self._return = None
                self._battery_low = 0
                self._battery_checked_at = None
                self._cooldown_until = None
                self._home.recharged()
                self._log_line("resuming the mission")
                resumed = True
            else:
                resumed = False
                self._charge_ended(state, reason)
                if state == docking.FAILED and reason.startswith(("error", "autonomy_lapsed",
                                                                  "battery_reserve")):
                    self._error = f"while charging: {reason}"
                outcome, note, kw = self._pending_end
        if resumed:
            set_aside = getattr(self.agent, "set_aside", None)
            if set_aside is not None:
                set_aside()
            return self._running
        if person is not None:
            kw = {**kw, "interrupt": person}
        self._end(outcome, note, **kw)
        return False

    def _return_tick(self) -> bool:
        """One step of the drive home (3.156 D4). A person's Stop and the
        battery still win (D5): a refusal ends the return, never the
        decided outcome."""
        with self._lock:
            self._last_tick_at = time.monotonic()
        trip = self._return_trip
        if self._held is not None:
            # 3.288.E: a person holds the robot on the way home -- paused, as
            # the search is (B's probe); the trip starts again from where the
            # person leaves it.
            if not self._held_tick():
                return self._running
            self._resume_return(trip)
        person = None
        try:
            got = trip.step()
        except MissionHalted:
            return False
        except (BatteryReserve, AutonomyLapsed, StoppedByPerson, Preempted) as e:
            if self._own_goal_refusal(e):
                # 3.288.E (review): the trip's own goal still holds the robot
                # past `_approach`'s wait -- no person, no hold: it is cancelled
                # and the wait starts again where the trip is, at most
                # OWN_CANCELS_MAX times; then the return has failed.
                if trip.own_cancels >= docking.OWN_CANCELS_MAX:
                    return self._return_over(trip, (docking.FAILED, f"own_goal_held: {e}"), None)
                self._navigator.cancel_own()
                trip.own_goal_cancelled()
                return self._return_over(trip, None, None)
            held = self._person_holder(e)
            if held is not None:
                self._hold(*held)               # 3.288.E: paused, not ended
                with self._lock:
                    if self._running:
                        self._return = {**(self._return or {}), **trip.summary()}
                return self._running
            got, person = self._refusal(e)
        except Exception as e:  # noqa: BLE001 -- a fault on the way home ends the return
            logger.exception("return step failed")
            got = (docking.FAILED, f"error: {e}")
        return self._return_over(trip, got, person)

    def _return_over(self, trip, got: Optional[tuple], person: Optional[dict]) -> bool:
        """After one step of the drive home: under way (`got` None), or the
        return is over -- a charge begins, or the decided end is final."""
        with self._lock:
            if not self._running:
                return False
            self._return = {**(self._return or {}), **trip.summary()}
            if got is None:
                return True
            state, reason = got
            self._return.update(state=state, reason=reason)
            for line in trip.log[-3:]:
                self._log_line(f"return: {line}")
            self._log_line(f"return {state}: {reason}")
            if self._charge_wanted:
                self._charge_wanted = False
                why = self._charge_refused(state, reason)
                if why is None:
                    self._start_charge()
                    return True
                self._charge_again = False      # 3.288.E (review 2): no charge begins
                self._charge = {**self._charge_record(), **why}
                self._log_line(f"no charge: {why['state']}: {why['reason']}")
            outcome, note, kw = self._pending_end
            if state == docking.FAILED and reason.startswith(("error", "autonomy_lapsed",
                                                              "battery_reserve")):
                self._error = f"during the return: {reason}"
        if person is not None:
            kw = {**kw, "interrupt": person}
        # Not through _finish: the return has ended, the decided end is final
        # (a Stop landing now finds `return` no longer `returning`, and ends
        # the mission with the same decided outcome; `_end` runs once).
        self._end(outcome, note, **kw)
        return False

    # ---------- 3.252.J: spoken lines (amendment 5) ----------

    # The brain process's mission starts, counted (review): an end line still
    # asking again on `busy` gives up once a newer mission has started, so
    # it never speaks over, or into, the next mission.
    _say_gen = 0
    _say_gen_lock = threading.Lock()

    def _start_wait_s(self) -> float:
        """How long the start line may hold the first move: SAY_START_WAIT_S,
        less what B3.3's hung-tick deadline cannot spare."""
        deadline = getattr(self, "tick_timeout_s", None)
        if not deadline:
            return SAY_START_WAIT_S
        return max(0.0, min(SAY_START_WAIT_S, float(deadline) / 2.0 - SAY_CALL_MARGIN_S))

    def _start_line(self, move: str) -> None:
        """Before the mission's first wheel move (or nav2 goal): ask the
        robot server to speak the start line, once per mission, and wait for
        it to end -- at most `_start_wait_s()`, and not at all unless it
        played (`no_audio`, `busy` or no answer: on at once). A Stop during
        the wait ends it within a poll; the gate then refuses the move.
        Never raises: speech never ends a mission."""
        with self._say_lock:
            if self._start_said:
                return
            self._start_said = True
            began = time.monotonic()
            deadline = getattr(self, "tick_timeout_s", None)
            if deadline and float(deadline) / 2.0 < SAY_CALL_MARGIN_S:
                # A deadline this short (a drill's 3 s) cannot spare even the
                # say's own 2 s request: not asked (review).
                self.speech["start"] = {"event": SAY_START, "before": move, "ok": False,
                                        "reason": "tick_deadline", "waited_s": 0.0}
                return
            try:
                reply = self.robot.say(SAY_START) or {}
            except Exception as e:  # noqa: BLE001 -- speech never ends a mission
                reply = {"ok": False, "reason": f"error: {type(e).__name__}"}
            rec = {"event": SAY_START, "before": move, "ok": bool(reply.get("ok")),
                   "reason": reply.get("reason"), "waited_s": 0.0}
            sound_id = reply.get("id")
            if reply.get("ok") and sound_id is not None:
                deadline = began + self._start_wait_s()
                while self.is_running() and time.monotonic() < deadline:
                    try:
                        if not self.robot.sound_playing(sound_id):
                            break
                    except Exception:  # noqa: BLE001 -- unreadable: stop waiting
                        break
                    time.sleep(SAY_POLL_S)
                rec["waited_s"] = round(time.monotonic() - began, 3)
            self.speech["start"] = rec
            if rec["ok"]:
                self._log_line(f"said the start line before {move} "
                               f"(waited {rec['waited_s']:.1f} s)")

    @staticmethod
    def _end_event(outcome: str, battery: bool) -> Optional[str]:
        """The spoken event for an end, or None: `found` (never
        `arrived_unconfirmed`), `blocked`, and `out_of_budget` on the
        battery; every other end is silent (J1)."""
        if outcome == FOUND:
            return SAY_FOUND
        if outcome == BLOCKED:
            return SAY_STUCK
        if outcome == OUT_OF_BUDGET and battery:
            return SAY_LOW_BATTERY
        return None

    def _say_end(self, outcome: str, battery: bool) -> None:
        """The end's line, on a daemon thread of its own (an HTTP call, and
        `_end` may run on the brain's event loop). Never raises."""
        try:
            event = self._end_event(outcome, battery)
            if event is None:
                return
            target = self.memory.target_object if event == SAY_FOUND else None
            self._say_thread = threading.Thread(
                target=self._say_end_job, args=(event, target), daemon=True,
                name="mission-say")
            self._say_thread.start()
        except Exception as e:  # noqa: BLE001 -- speech never ends a mission badly
            logger.warning("the end's line was not asked: %s", e)

    def _say_end_job(self, event: str, target: Optional[str]) -> None:
        """Ask once; on `busy` again every SAY_RETRY_EVERY_S for at most
        SAY_END_RETRY_S (the start line may still be playing), unless a
        newer mission has started (`superseded`). Any other answer is
        final."""
        deadline = time.monotonic() + SAY_END_RETRY_S
        tries = 0
        while True:
            if tries and MissionRunner._say_gen != self._say_generation:
                reply = {"ok": False, "reason": "superseded"}     # a newer mission
                break
            tries += 1
            try:
                reply = self.robot.say(event, target) or {}
            except Exception as e:  # noqa: BLE001
                reply = {"ok": False, "reason": f"error: {type(e).__name__}"}
            if reply.get("reason") != "busy" or time.monotonic() + SAY_RETRY_EVERY_S > deadline:
                break
            time.sleep(SAY_RETRY_EVERY_S)
        self.speech["end"] = {"event": event, "ok": bool(reply.get("ok")),
                              "reason": reply.get("reason"), "tries": tries}

    def _end(self, outcome: str, note: str, arrival: Optional[dict] = None,
                tier_stats: Optional[dict] = None,
                arrival_frame: Optional[dict] = None,
                cancelled_by: Optional[str] = None, via: Optional[str] = None,
                by: Optional[str] = None, interrupt: Optional[dict] = None,
                code: Optional[str] = None, battery: bool = False) -> None:
        line = None     # 3.99: this end's intervention line, built below
        with self._lock:
            if self._ended():
                return
            # 3.288.E (review): a phase ended by the hold's probe comes here
            # without `_finish`; the hold ends with the mission either way.
            try:
                self._close_hold_locked()
            except Exception as e:  # noqa: BLE001 -- nothing before the stop may raise (3.55)
                logger.warning("the hold was not closed: %s", e)
            # 3.91 A: answers that landed after the last decision was noted
            # (an arrival's wait, the last frame's call). Taken before the
            # end is visible, so the stream recorder's finish can read them.
            self.unfiled_cloud_answers = self._take_cloud_answers(final=True)
            self.end_stop.begin()       # before a start can see this mission as over
            self._running = False
            self._ended_mono = time.monotonic()     # 3.373.H: `_tick_time_summary`
            self._outcome = outcome
            self._end_reason = note
            self._end_code = code
            self._cancelled_by = cancelled_by if outcome == CANCELLED else None
            # 3.373.I: a shutdown's cancel (`loop_cancelled`) is no person's.
            reason = self.cancel_reason if via != VIA_LOOP_CANCELLED else None
            if outcome == CANCELLED:
                self._end_via, self._cancel_reason = via, reason
            if self._started_clock is not None:
                try:
                    self._ended_clock = self.clock()
                except Exception:  # noqa: BLE001 -- nothing before the stop may raise (3.55)
                    pass
            ask = self._ask()
            if ask is not None:
                # 3.88 A: the pause ends with the mission; no pick lands after.
                try:
                    ask.end()
                except Exception:  # noqa: BLE001 -- nothing before the stop may raise
                    pass
            if self._planner is not None:
                # 3.307.B2 (A6): no call is made and no answer applied after this.
                try:
                    self._planner.close()
                except Exception:  # noqa: BLE001 -- nothing before the stop may raise
                    pass
            # 3.47: set with the outcome, in the same locked step, so a
            # stop() that wins the race never finds them rewritten.
            if arrival is not None:
                self._arrival = arrival
            if tier_stats is not None and self._tier is not None:
                self._tier = {**self._tier, "stats": tier_stats}
            if arrival_frame is not None:
                self._arrival_frame = arrival_frame
            if outcome == FAILED:
                self._error = note
            # 3.99: the end's line, its context taken now, in the same locked
            # step as the outcome; written after the stop (`_log_intervention`).
            # Nothing here may raise before the stop (3.55).
            try:
                line = self._intervention_line(outcome, note, cancelled_by, via, by)
                if interrupt is not None and line is not None:
                    # 3.156: a person's Stop or D-pad that ended the RETURN is
                    # an intervention all the same; the decided outcome stays.
                    own = self._intervention_line(CANCELLED, interrupt["note"],
                                                  interrupt.get("cancelled_by"),
                                                  interrupt.get("via"), interrupt.get("by"))
                    line["intervention"] = (own or {}).get("intervention")
                    line["return"] = "cancelled"
                own = (line or {}).get("intervention")
                if own is not None:
                    # 3.373.I: the same intervention, in the mission's record;
                    # 3.99's `stop` through the brain is the record's `cancel`.
                    self._note_intervention({
                        **own, "at": line["ended_at"], "reason": reason,
                        "kind": "cancel" if own["via"] == VIA_BRAIN_STOP else own["kind"]})
            except Exception as e:  # noqa: BLE001
                logger.warning("intervention line not built: %s", e)
            # 3.46: before the end line, which stays the log's last word --
            # the twin and the tests read the end reason off log_tail[-1].
            if self.inventory is not None:
                # 3.55: nothing on the way to `_safe_stop()` may raise. A
                # summary that failed here once skipped the stop, the
                # policy's close and the end line.
                try:
                    self._log_line(self.inventory.summary())
                except Exception as e:  # noqa: BLE001
                    logger.warning("inventory summary failed: %s", e)
            self._log_line(f"mission ended ({outcome}): {note}")
        if self._navigator is not None:
            # 3.76 C1: the mission's own nav2 goal, which the brain's stop
            # spares, is cancelled too -- started first, beside the stop, and
            # on a thread, because a Stop runs this on the brain's event loop
            # and these are calls through to the ROS bridge.
            threading.Thread(target=self._navigator.end, daemon=True,
                             name="mission-goal-end").start()
        # 3.171: first, so a stop that runs out its timeout cannot hold it past
        # the server's hang bar. On its own thread, and it reports only.
        self._close_mission()
        # Outside the lock: this is an HTTP call when the robot is remote.
        self._safe_stop(self.end_stop)
        self._db_close(outcome)     # 3.359: after the stop; no I/O, never raises
        # 3.252.J: after the stop; a thread, never raises. Silent when a
        # person's Stop or D-pad ended the trip home (Thermos): the decided
        # outcome stands, but a person who just stopped it hears nothing.
        if interrupt is None:
            self._say_end(outcome, battery)
        # 3.99: on a thread of its own, like the report below: the pose is an
        # HTTP read, and a Stop runs this on the brain's event loop.
        if line is not None and self.intervention_log is not None:
            # A restart straight after a Stop still writes the line (review
            # round 1): the brain's shutdown waits for `intervention_done`
            # (3.434.B), at most POSE_READ_S, the pose read's own deadline
            # (round 2). Not being a daemon does not do it: uvicorn raises a
            # SIGTERM again after its shutdown, and the process dies there. It
            # holds only for an exit through the interpreter (a SIGINT).
            self._intervention_writer = threading.Thread(
                target=self._log_intervention, args=(line,), daemon=False,
                name="mission-intervention")
            self._intervention_writer.start()
        else:
            self.intervention_done.set()
        # 3.70 E3-E5: where it looked -- after the stop, because it reads the
        # map (an HTTP call when the world is remote, up to its timeout) and
        # walks it. On a thread of its own: `_finish` also runs on the brain's
        # event loop (the loop's cancellation handler on a Stop), which must
        # never wait on a map. `report_done` is set when it lands.
        if outcome in REPORTED:
            threading.Thread(target=self._report_in_background, daemon=True,
                             name="mission-report").start()
        else:
            self.report_done.set()
        # Phase A. A policy that dispatches its cloud calls holds a worker
        # thread and may have one answer outstanding right now. Closing it
        # here bumps its epoch, so a late answer is dropped rather than
        # applied to a robot that has stopped -- the same orphaned-call
        # rule `guidanceEpoch` enforces in the twin. `getattr` because a
        # vision_fn is only a callable by contract: the rule-based default
        # is a plain function and must stay usable.
        closer = getattr(self.vision_fn, "close", None)
        if closer is not None:
            try:
                closer()
            except Exception as e:  # noqa: BLE001
                logger.warning("closing the vision policy failed: %s", e)
        _close_quietly(self.hazard_eye)      # 3.239: its model goes with the mission
        self.hazard_eye = self.agent.hazard_eye = None
        _close_quietly(self.stairs)          # 3.244: its VLM worker and client
        self._finish_inventory()
        self._finish_saw(outcome, note)
        # 3.359: after the saw's save is queued, so the debrief lands in its
        # directory; on a thread: it waits on the report's map read.
        if self._db is not None:
            # A restart straight after an end still saves it (at most
            # DEBRIEF_REPORT_WAIT_S and a build): the brain's shutdown waits
            # for `debrief_done` (3.434.B). For a SIGTERM that wait is all
            # there is; see `mission-intervention` above.
            threading.Thread(target=self._debrief_in_background, args=(outcome, note),
                             daemon=False, name="mission-debrief").start()
        else:
            self.debrief_done.set()
        # One metrics row per mission, on a daemon thread. Last, and
        # after the policy is closed, so the latency samples are complete.
        # It can never fail a mission -- control/metrics_client.py holds
        # that rule, the same one the odometry read above follows.
        self._ship_metrics()
        self.finished.set()

    def _intervention_line(self, outcome, note, cancelled_by, via, by) -> Optional[dict]:
        """3.99: the end's record, under `_lock`, or None for a mission that
        never started. Only a person's end (`cancelled`) carries an
        intervention; its pose is added after the stop."""
        if self._started_clock is None:
            return None
        elapsed = self._elapsed_s() or 0.0
        autonomous = max(0.0, elapsed - self._paused_s())
        ended_at = time.time()
        intervention = None
        if (outcome == CANCELLED and cancelled_by is not None and via != VIA_LOOP_CANCELLED
                and by != SERVER_SHUTDOWN):
            intervention = {
                "kind": cancelled_by, "via": via, "by": by, "detail": note,
                "at_s": round(autonomous, 2), "step": len(self.agent.history),
                "last_action": self._last_action,
                "explore_event": getattr(self.agent, "last_event", None) if self.explores else None,
            }
        return {
            "mission_id": self.mission_id, "house": self.house,
            "policy": self.policy, "job": self.job, "started_by": self.started_by,
            "target_object": self.memory.target_object, "target_room": self.memory.target_room,
            "started_at": round(ended_at - (time.monotonic() - self._started_at), 3),
            "ended_at": round(ended_at, 3),
            "autonomous_s": round(autonomous, 2),
            "outcome": outcome,
            "end_via": via,
            "person_picks": sum(1 for c in self.choices if c.get("by") == BY_PERSON),
            # 3.288.B: a person's D-pad holds that paused the mission, not ended it.
            "person_holds": self._holds,
            "held_s": round(self._person_held_s(), 2),
            # 3.288.D: a hold opened after the arrival's identity was confirmed.
            "held_since_confirm": self._held_since_confirm,
            "intervention": intervention,
        }

    def _pose_for_line(self) -> tuple:
        """3.99: (pose, why it is missing). The read is abandoned after
        `POSE_READ_S` (`call_with_timeout`'s daemon thread): the writer is not
        a daemon, and a hung world must not hold the process's exit for a
        client's whole timeout (review round 2)."""
        try:
            p = call_with_timeout(self.world.get_pose, timeout_s=POSE_READ_S)
        except TimeoutError:
            logger.warning("intervention pose read timed out after %g s", POSE_READ_S)
            return None, f"read timed out after {POSE_READ_S:g} s"
        except Exception as e:  # noqa: BLE001 -- the line without it
            logger.warning("intervention pose unreadable: %s", e)
            return None, f"read failed: {e}"
        if isinstance(p, dict) and p.get("usable"):
            return {k: p.get(k) for k in ("map_id", "x_m", "y_m", "heading_deg")}, None
        return None, "unusable" + (f": {p.get('reason')}" if isinstance(p, dict)
                                   and p.get("reason") else "")

    def _log_intervention(self, line: dict) -> None:
        """3.99: the pose after the stop, then the line. A read or a write
        that fails is logged and never reaches the mission."""
        try:
            if line["intervention"] is not None:
                pose, note = self._pose_for_line()
                line["intervention"]["pose_after_stop"] = pose
                line["intervention"]["pose_note"] = note
            self.intervention = line
            self.intervention_log.append(line)
        except Exception as e:  # noqa: BLE001 -- a record lost, never the mission
            logger.warning("mission end not recorded in the intervention log: %s", e)
        finally:
            self.intervention_done.set()

    def _report_in_background(self) -> None:
        try:
            report = self._build_report()
            with self._lock:
                self._report = report
        finally:
            self.report_done.set()

    def _build_report(self) -> dict:
        """3.70 E4/E5's "where it looked": the rooms the robot's centre
        entered, how much of the floor the map holds, the goals it reached,
        and the map it was on. Never allowed to fail a finish."""
        rooms = set(self.memory.visited_rooms)
        rooms.update(getattr(self.agent, "rooms_entered", ()) or ())
        report = {
            "rooms_entered": sorted(rooms),
            "goals_reached": [list(g) for g in getattr(self.agent, "goals_reached", ())],
            "coverage": None, "mapped_free_m2": None,
            # 3.50 saves maps; until it is built there is no saved version,
            # so this is the map the mission ran on, as the world names it.
            "map_id": None, "map_version": None,
        }
        if self.request or self.room_hint:
            # 3.176: only when given, so a plain find's report is dev's.
            report["request"] = self.request
            report["room_hint"] = self._room_hint_status()
        if self.room_prior is not None:
            # 3.190.C: only with the key on, so an off mission's report is dev's.
            report["room_prior"] = self._room_prior_status()
        if self.planner_mode != "off":
            # 3.307.B2: the same: only with the key on.
            report["planner"] = self._planner_status()
        try:
            m = self.world.get_map()
            report.update(map_coverage(m, self.nogo_zones))
            if self.nogo_zones:
                report["nogo_zones"] = len(self.nogo_zones)   # 3.161: coverage is outside them
            report["map_id"], report["map_version"] = m.get("map_id"), m.get("map_version")
        except Exception as e:  # noqa: BLE001 -- a report never fails a finish
            logger.warning("report: map unreadable: %s", e)
        return report

    def _ship_metrics(self) -> None:
        if not self.metrics_url:
            return
        try:
            from control.metrics_client import row_for, ship_run_async
            row = row_for(self.status(), git_revision=self.git_revision,
                          config=self.metrics_config)
            # Kept so a late confirmation (3.53) can re-send THIS row: the
            # same run_id and finished_at, so the same stored object.
            self._metrics_row = row
            # Kept so the late row can wait for this one to land first.
            self._metrics_thread = ship_run_async(self.metrics_url, row,
                                                  secret=self.metrics_secret)
        except Exception as e:  # noqa: BLE001
            logger.warning("metrics row not built: %s", e)

    # ---------- 3.53: asking again once the cloud is back ----------
    #
    # Driven by control/reconfirm.py after an `arrived_unconfirmed` ending.
    # Nothing here touches the robot: the mission is over and _finish has
    # stopped the car; a stop from here would halt whoever drives next.

    def late_confirmation_pending(self) -> bool:
        """An `arrived_unconfirmed` ending, fully finished, with a frame to
        ask about and no final late answer yet."""
        with self._lock:
            return (self.finished.is_set()
                    and self._outcome == ARRIVED_UNCONFIRMED
                    and self._arrival_frame is not None
                    # 3.227: an untiered arrival had no cloud to wait for.
                    and self._untiered_arrival is None
                    and (self._late is None or self._late["state"] == "waiting"))

    def late_update(self, **fields) -> Optional[dict]:
        """Merge `fields` into `late_confirmation`. A final state is never
        overwritten -- the first answer wins, as the outcome does. A runner
        that did not end `arrived_unconfirmed` with a frame has nothing to
        record and returns None."""
        with self._lock:
            if self._outcome != ARRIVED_UNCONFIRMED or self._arrival_frame is None:
                return None
            late = self._late or {"state": "waiting", "probes": 0, "paid_calls": 0}
            if late["state"] != "waiting":
                return dict(late)
            self._late = {**late, **fields, "at": time.time()}
            snapshot = dict(self._late)
            if snapshot["state"] != "waiting":
                self._log_line(f"late confirmation ({snapshot['state']}): "
                               f"{snapshot.get('reason', '')}")
        if snapshot["state"] != "waiting":
            self._ship_late_metrics(snapshot)
        return snapshot

    def late_ask(self) -> Optional[dict]:
        """At most ONE paid call: the policy's `confirm_arrival` on the
        stored arrival frame, under B3.2's timeout. Returns None without
        calling once the record is final (a cancel landed first). `paid_calls`
        counts a call that went out -- one that raised, or a verdict with
        `cloud_called` -- never a cap refusal that made none. A TimeoutError
        is raised ("the late confirmation hung") while the call is still in
        flight on its abandoned thread; its answer, if it comes, is returned
        by the next late_ask() without a new call. `LateCallInFlight` means
        nothing was sent: an earlier call is still out.

        Not `_guarded_confirm()`: that maps a timeout to VisionUnavailable
        for B3.2's budget, and the late path has no budget -- it needs to
        know a call is still outstanding, so it never sends a second one
        beside it (tiered.py: one call in flight at a time)."""
        # 3.76 G1: an earlier late call that outlived its guard may have
        # ended since. Its answer was paid for and IS the answer; its error
        # was already counted as a failed attempt when it timed out.
        landed = self._late_box
        if landed is not None and not self._confirm_alive():
            self._late_box = None
            if "value" in landed:
                with self._lock:
                    if (self._late or {"state": "waiting"})["state"] != "waiting":
                        return None
                return landed["value"]
            if "error" in landed:
                raise LateCallFailed(str(landed["error"])) from landed["error"]
        # 3.56: the mission's last arrival confirmation (or an earlier late
        # call) may have outlived its guard and still be out. Nothing is
        # sent beside it, and nothing waits for it here (3.76 G1: a join of
        # B3.2's timeout on every probe held the loop 35 s a cycle and a
        # cancel up to 20 s): the caller asks again on a later probe.
        if self._confirm_alive():
            raise LateCallInFlight("an earlier confirmation is still in flight")
        with self._lock:
            late = self._late or {"state": "waiting"}
            if late["state"] != "waiting":
                return None
            frame = self._arrival_frame
            confirm = getattr(self.vision_fn, "confirm_arrival", None)
            if confirm is not None and (self._arrival or {}).get("source") == SOURCE_LOCAL:
                # 3.80.O: an arrival the local VLM's box led to is confirmed by
                # the cloud alone, late as on time -- never by the local VLM.
                confirm = self._cloud_only_confirmer(confirm)
            if confirm is None or frame is None:
                return {"confirmed": False, "cloud_called": False,
                        "reason": "no confirmer or no arrival frame"}
            # Counted HERE, in the same locked step as the check: from now
            # on the call is committed, so a cancel that lands while it is
            # out ships a record (and metrics row) that already includes it.
            self._late = {**late, "paid_calls": late.get("paid_calls", 0) + 1}
        box: dict = {}

        def ask(f):
            try:
                box["value"] = confirm(f)
                return box["value"]
            except BaseException as e:  # noqa: BLE001 -- kept, and re-raised
                box["error"] = e
                raise
            finally:
                # Ended after its guard gave up on it: its counters (cloud_ms,
                # cloud_calls) are only in the policy now. A record a cancel
                # already made final is re-sent with them (3.76 G1), as the
                # call path's own `finally` does for a call that returned.
                self._refresh_tier_stats()
                with self._lock:
                    reship = (dict(self._late) if box.get("abandoned") and self._late
                              and self._late["state"] != "waiting" else None)
                if reship is not None:
                    self._ship_late_metrics(reship)
        self._late_box = box
        uncount = False
        try:
            try:
                verdict = call_with_timeout(ask, frame, timeout_s=self.vision_timeout_s,
                                            on_start=self._set_confirm_thread)
            except TimeoutError as e:
                with self._lock:
                    hung = self._confirm_alive()
                    box["abandoned"] = hung
                if hung:
                    # Out on its abandoned thread; its answer or error, when
                    # it comes, waits in `box` for the next late_ask().
                    raise TimeoutError(f"the late confirmation hung: {e}") from e
                # Ended between the guard's look and this one: its answer is
                # paid for and in the box -- used, never asked again.
                self._late_box = None
                if "value" not in box:
                    raise box.get("error") or e
                verdict = box["value"]
            except BaseException:
                self._late_box = None   # ended here; nothing left to settle
                raise
            self._late_box = None
            # A cap refusal made no call; take back the count (the policy
            # decides that locally, before any I/O).
            uncount = not verdict.get("cloud_called")
            return verdict
        finally:
            stats = self._policy_stats()
            reship = None
            with self._lock:
                final = self._late is not None and self._late["state"] != "waiting"
                if uncount and self._late is not None:
                    self._late = {**self._late,
                                  "paid_calls": max(0, self._late.get("paid_calls", 1) - 1)}
                if stats is not None and self._tier is not None:
                    self._tier = {**self._tier, "stats": stats}
                if final:
                    # A cancel shipped the record while this call was out:
                    # send it again, with the call counted (or taken back)
                    # and counters that include it.
                    reship = dict(self._late)
            if reship is not None:
                self._ship_late_metrics(reship)

    def _ship_late_metrics(self, late: dict) -> None:
        """Re-send the mission's own row (same run_id, so the same stored
        object) with the late verdict. Its counters come from the policy NOW,
        so the late call's cloud_calls and cloud_ms are in them; and it is
        sent only after the original row's ship has finished -- both write
        one key, and a late row landing first would be overwritten."""
        row = self._metrics_row
        if not self.metrics_url or row is None:
            return
        try:
            from control.metrics_client import ship_run

            def send(before, late_row):
                for t in before:
                    t.join(timeout=60)
                ship_run(self.metrics_url, late_row, secret=self.metrics_secret)
            # Built, chained and queued in ONE locked step, from the record
            # and counters as they are at that moment: a row queued later is
            # always at least as fresh as every row queued before it, and
            # lands after them (the original row, then earlier late rows).
            with self._lock:
                current = self._late or late
                stats = {**(row.get("stats") or {}), **(self._policy_stats() or {})}
                stats["late_confirmation"] = {k: current.get(k) for k in
                                              ("state", "probes", "paid_calls", "reason")}
                before = [t for t in (self._metrics_thread, self._late_ship_thread)
                          if t is not None]
                t = threading.Thread(target=send, args=(before, {**row, "stats": stats}),
                                     name="metrics-late", daemon=True)
                self._late_ship_thread = t
            t.start()
        except Exception as e:  # noqa: BLE001
            logger.warning("late metrics row not built: %s", e)

    def _tick_rate_hz(self):
        """Ticks per second since the mission started -- phase M5.

        **Description, never verdict**, and the reason is worth stating
        because the plan asked for a rate check. There is no knowable
        target to compare this against: a frontier tick is milliseconds of
        work plus `tick_interval_s`, and a vision tick is several seconds
        of a paid API call. The same number is healthy in one policy and
        alarming in the other, so a threshold on it would fire on the
        wrong thing. `seconds_since_last_tick` against the mission's own
        `tick_timeout_s` is the comparison that has a target, and that is
        what control/health.py uses. This is here to be read by a person.
        """
        if self._started_at is None or not self._ticks:
            return None
        elapsed = time.monotonic() - self._started_at
        return round(self._ticks / elapsed, 3) if elapsed > 0 else None

    def _ended(self) -> bool:
        """The mission has finished: stopped, with an outcome recorded. Not
        true before `start()` (outcome still IDLE). `_finish` and `_observe`
        share this one rule, so a frame is dropped exactly when the report
        it would change has already been saved."""
        return not self._running and self._outcome != IDLE

    def discard(self) -> None:
        """A runner built but never started (a Stop landed on its start,
        3.76 C2): let go of what it holds."""
        if self._navigator is not None:
            self._navigator.end()
        # The policy too: its perception models and the local VLM client, so
        # the next start's build is not beside them (review of the 3.80
        # rebase, 2026-10-17; 3.81.E's rule).
        close = getattr(self.vision_fn, "close", None)
        if callable(close):
            try:
                close()
            except Exception as e:  # noqa: BLE001 -- a discard never raises
                logger.warning(f"could not close a discarded runner's policy: {e}")
        _close_quietly(self.hazard_eye)      # 3.239
        self.hazard_eye = None
        _close_quietly(getattr(self, "stairs", None))    # 3.244

    def _safe_stop(self, sent: Optional[StopSent] = None) -> None:
        """`sent` (3.448): the end's own, told whether the robot server answered."""
        error: Optional[BaseException] = RuntimeError("the /stop was cut short")
        try:
            self.robot.stop()
            error = None
        except Exception as e:  # noqa: BLE001
            error = e
            # A failsafe that raises is not a failsafe.
            logger.error(f"could not stop the robot: {e}")
            self._log_line(f"WARNING: stop command failed: {e}")
        finally:
            if sent is not None:
                sent.settle(error)

    def _close_mission(self) -> None:
        """3.171: the robot server's record that this mission is over, on a
        thread, because a Stop runs `_end` on the brain's event loop and the
        close retries. Reports only: nothing here touches the failsafes."""
        close = getattr(self.robot, "close_mission", None)
        if close is None or self._mission_id is None:
            return
        threading.Thread(target=close, args=(self._mission_id,), daemon=True,
                         name="mission-close").start()

    def _observe(self, frame: dict) -> None:
        """3.46: one frame into the inventory, with the pose and scan read
        now. Two extra reads per frame, and only when the frame carries
        detections. Any failure is logged once and never reaches the agent:
        an inventory is a by-product of a search, never a reason it stops.

        3.55: the update runs under `self._lock`, the lock every reader
        (`status()`, `inventory_report()`, `_finish`) takes -- this runs on
        the tick thread, and a read in the middle of `observe()` saw a
        landmark with no points yet. The two reads stay outside the lock
        (HTTP calls on a remote robot). A frame that lands after the
        mission ended is dropped: the report has already been saved.

        3.460.C: with `inventory_sight` on, a find holds the frame's pose and
        scan for perception's answer instead (`_hold_capture`)."""
        if self._sight_on:
            self._hold_capture(frame)
            return
        try:
            if self.saw_sink is not None:
                with self._lock:
                    if not self._ended():
                        self._last_seen_frame = frame
            detections = self.detections_fn(frame)
            if self._ended():
                return                        # no reads once the mission has ended
            if detections is None:
                if ((self.inventory_prior is not None and not self._inventory_seeded)
                        or (self._saved_map is None and self._note_reads_due())):
                    # 3.50.D5: seed on the first usable pose even before the
                    # first detection -- a pose read for it at most every
                    # SEED_EVERY_S until then (a phone walk never has one).
                    now = (self.seed_wall_clock(), self.clock())
                    last = self._seed_read_at
                    if last is None or any(n - t >= SEED_EVERY_S for n, t in zip(now, last)):
                        self._seed_read_at = now
                        try:
                            pose = self.world.get_pose()
                        except Exception as e:  # noqa: BLE001 -- 3.70 M1 review 2: its own warning
                            if not self._pose_read_error_logged:
                                self._pose_read_error_logged = True
                                logger.warning("pose not read for the map's name or the seed: %s", e)
                            return
                        self._seed_inventory(pose)
                return
            pose = self.world.get_pose()
            self._seed_inventory(pose)
            scan = self.robot.get_scan(max_range_m=INVENTORY_RANGE_M + 0.5)
            lidar_x_m = self._lidar_x_m()       # Y8: GET /body, never under the lock (review)
            with self._lock:
                if self._ended():
                    return                    # ended meanwhile: the report is saved
                self.inventory.observe(
                    detections, pose, scan,
                    pan_deg=float(frame.get("pan_deg") or 0.0),
                    fov_deg=float(frame.get("fov_deg") or DEFAULT_FOV_DEG),
                    room=frame.get("room", "unknown"), step=self._ticks,
                    lidar_x_m=lidar_x_m)
                if self.saw_sink is not None:
                    self._keep_looks(frame, pose, detections)
        except Exception as e:  # noqa: BLE001
            if not self._inventory_error_logged:
                self._inventory_error_logged = True
                logger.warning("inventory: frame not recorded: %s", e)

    # ---------- 3.460.C: perception's answers on a find ----------

    def _note_ask(self) -> None:
        self._sight_asked_at = self.clock()

    def _note_odometry(self, odo, pan_deg=None) -> bool:
        """Keep one odometry read and the pan of the frame it was read with,
        stamped after it came back; False when it gives no measure of motion. Path that shrank is a robot server that
        started again: nothing before it compares."""
        odo = odo or {}
        path, heading = odo.get("distance_m"), odo.get("heading_deg")
        if not odo.get("usable") or path is None or heading is None:
            return False
        path, heading, pan = float(path), float(heading), float(pan_deg or 0.0)
        if not all(math.isfinite(v) for v in (path, heading, pan)):
            return False
        if self._sight_odo and path < self._sight_odo[-1][1]:
            self._sight_odo.clear()
        self._sight_odo.append((self.clock(), path, heading, pan))
        return True

    def _moved_since(self, asked_at: float) -> bool:
        """Whether the camera turned or the body drove too far, up to the last
        odometry read, since a read at least FRAME_AGE_S before `asked_at`.
        Turning is the body's and the pan's together (a served picture carries
        the pan of now, not of when it was taken). The motion between the reads
        is added up, so a turn and its way back both count when a read lies
        between them; wholly between two reads they do not show. No read old
        enough: unknown, so it counts as moved."""
        reads, oldest = self._sight_odo, asked_at - FRAME_AGE_S + 1e-6
        while len(reads) > 1 and reads[1][0] <= oldest:
            reads.popleft()                # a later frame is asked for later still
        if not reads or reads[0][0] > oldest:
            return True
        kept = list(reads)
        turned = sum(abs(_wrap_deg(b[2] - a[2])) + abs(b[3] - a[3]) for a, b in zip(kept, kept[1:]))
        return (turned > SIGHT_TURNED_DEG + SIGHT_ROUNDING
                or kept[-1][1] - kept[0][1] > SIGHT_MOVED_M + SIGHT_ROUNDING)

    def _apart_from_the_tick(self, fn: Callable):
        """`fn()` with its robot requests in a tally of their own (3.208): one
        of these unanswered is not the tick's lost link. Nothing it reads
        decides a move."""
        if self._link is None:
            return fn()
        ctx = contextvars.copy_context()
        ctx.run(self._link.begin_tick)
        return ctx.run(fn)

    def _hold_capture(self, frame: dict) -> None:
        """The pose and scan read as `frame` was taken, held for the answer
        about that same frame. Places nothing. Odometry last, so what
        `_moved_since` counts reaches past the pose. Never raises: a frame it
        could not read is no evidence."""
        self._capture = None
        try:
            if self.saw_sink is not None:
                with self._lock:
                    if not self._ended():
                        self._last_seen_frame = frame
            if self._ended():
                return                        # no reads once the mission has ended

            pan = float(frame.get("pan_deg") or 0.0)

            def read():
                scan = self.robot.get_scan(max_range_m=INVENTORY_RANGE_M + 0.5)
                x = self._lidar_x_m()
                return scan, x, self._note_odometry(self.robot.get_odometry(), pan)
            pose = self._apart_from_the_tick(self.world.get_pose)
            self._seed_inventory(pose)        # on the pose alone: no scan is no lost memory
            if not math.isfinite(pan):
                raise ValueError(f"the frame's pan is {pan}")
            scan, lidar_x_m, measured = self._apart_from_the_tick(read)
            self._capture = Capture(frame=frame, pose=pose, scan=scan, lidar_x_m=lidar_x_m,
                                    pan_deg=pan, step=self._ticks,
                                    moving=not measured or self._moved_since(self._sight_asked_at))
        except Exception as e:  # noqa: BLE001
            self._sight_failed(e)

    def _join_sight(self, capture: Optional[Capture], frame: dict, scene: dict) -> None:
        """Perception's answer about `frame` into the inventory, at the pose
        and scan held with that frame. Read from the returned scene alone:
        every kept copy of a perception may be another frame's. Counted once,
        by what it came to (`sight_frames`); never raises."""
        try:
            scene = scene if isinstance(scene, dict) else {}
            target = self.memory.target_object
            why, detections, asked = read_perception(scene.get("_perception"), target,
                                                     refused=candidate_refused(scene))
            stamp = frame.get("captured_at")
            if detections is None:
                pass
            elif capture is None or capture.frame is not frame:
                why, detections = "no_capture", None
            elif capture.moving:
                why, detections = "moving", None
            elif stamp is not None and stamp == self._sight_stamp:
                why, detections = "repeat", None         # the same picture, served twice
            with self._lock:
                if self._ended():
                    return                    # ended meanwhile: the report is saved
                if detections is None:
                    self.sight_frames[why] += 1
                    return
                self._sight_stamp = stamp
                before = self.inventory.frames
                self.inventory.observe(
                    detections, capture.pose, capture.scan, pan_deg=capture.pan_deg,
                    fov_deg=float(frame.get("fov_deg") or DEFAULT_FOV_DEG),
                    room=frame.get("room", "unknown"), step=capture.step,
                    lidar_x_m=capture.lidar_x_m, asked=asked, floor_camera=self._sight_camera)
                # Not taken: no usable pose, or one on another map.
                self.sight_frames[why if self.inventory.frames > before else "no_pose"] += 1
        except Exception as e:  # noqa: BLE001
            self._count_frame("failed")
            self._sight_failed(e)

    def _count_frame(self, why: str) -> None:
        """A frame that came to nothing; not one from after the end, whose
        report is saved."""
        with self._lock:
            if self._sight_on and not self._ended():
                self.sight_frames[why] += 1

    def _sight_failed(self, e: Exception) -> None:
        if not self._inventory_error_logged:
            self._inventory_error_logged = True
            logger.warning("inventory: frame not recorded: %s", e)

    def _note_reads_due(self) -> bool:
        """3.70 M1 (review): pose reads made only to name the map stop after
        NOTE_GIVE_UP_S of mission time -- a world that never answers a usable
        pose (a phone walk) is not polled for the whole mission."""
        elapsed = self._elapsed_s()
        if elapsed is None or self._started_at is None:
            return False               # no mission running: nothing to name
        # Either clock past the limit stops them (review 2): a simulated
        # clock can stand still.
        return elapsed < NOTE_GIVE_UP_S and time.monotonic() - self._started_at < NOTE_GIVE_UP_S

    def _note_map(self, pose: Optional[dict]) -> None:
        """3.70 M1: once, on the first usable pose, the map this mission
        STARTED on -- `status()['saved_map']` and a log line; like the
        inventory's seed it is not revised if SLAM restarts under the
        mission. Reads nothing more than the pose it is given."""
        if self._saved_map is not None or not pose or not pose.get("usable"):
            return
        frame_id = pose.get("frame_id")
        note = {"frame_id": frame_id, "map_id": pose.get("map_id"),
                "reloaded": bool(frame_id) and isinstance(pose.get("dock"), dict)}
        with self._lock:
            if self._saved_map is not None or self._ended():
                return
            self._saved_map = note
        if not frame_id:
            self._log_line("map: not on a saved map's frame (none kept, or not anchored on one)")
        elif note["reloaded"]:
            self._log_line(f"map: on the saved map {frame_id}, reloaded")
        else:
            self._log_line(f"map: a new map {frame_id} (not a matched reload)")

    def _pass_m(self) -> float:
        """3.316: the room the trip home's path passes through -- the body's
        (`frontier.pass_clearance_m` of its footprint), read where explore
        reads it: the agent's controller's body (`GET /body` through
        `RemoteRobot` in the brain; a duck-typed double is the simulated
        Rover), else the robot's `describe()`. A failure raises:
        `HomeBudget.path_m` then plans no path this time (the straight line,
        as for a lost map) and asks again at its next replan."""
        safety = getattr(self.agent, "safety", None)
        body = safety.body if safety is not None else self.robot.describe()
        return pass_clearance_m(body.footprint)

    def _lidar_x_m(self) -> float:
        """Y8 (3.278): the lidar's offset ahead of the centre on the robot's
        body -- `describe()` (`GET /body` through `RemoteRobot`), read once
        per mission and kept; a failure raises (the frame is not recorded,
        `inventory: frame not recorded`) and is asked again."""
        x = getattr(self, "_lidar_x", None)
        if x is None:
            x = self._lidar_x = self.robot.describe().lidar.x_m
        return x

    def _seed_inventory(self, pose: dict) -> None:
        """3.50.D5: once, on the first usable pose: the head of the chain
        saved on this pose's saved map (`frame_id`) seeds this inventory.
        The lookup reads files, so it runs outside the lock. A lookup that
        fails detaches the inventory from the saved map, so its report can
        never stand in for landmarks it could not read (review 1). It never
        gives up: until a usable pose comes nothing is recorded either, so
        nothing can be saved on the frame without first reading the chain
        (review 2)."""
        self._note_map(pose)
        if self.inventory_prior is None or self._inventory_seeded:
            return
        if not pose or not pose.get("usable"):
            return
        frame_id = pose.get("frame_id")
        prior, failed = None, False
        if frame_id:
            try:
                prior = self.inventory_prior(frame_id)
            except Exception as e:  # noqa: BLE001 -- a by-product never fails a mission
                failed = True
                if not self._seed_error_logged:
                    self._seed_error_logged = True
                    logger.warning("inventory: earlier landmarks not read, this mission's "
                                   "kept apart from them: %s", e)
        # 3.70 S4: the saved labels checked here, outside the lock (a decode).
        labels_ok = (room_labels_mod.read_saved(prior.get("room_labels"))
                     if isinstance(prior, dict) and prior.get("room_labels") is not None else None)
        with self._lock:
            if self._inventory_seeded or self._ended():
                return
            self._inventory_seeded = True
            if failed:
                self.inventory.detach()
            n = self.inventory.seed(frame_id, prior) if prior else 0
            if frame_id and not failed and not prior:
                self.inventory.adopt(pose)     # 3.70 S4: on the frame with nothing saved
            source = self.inventory.carried_from
            labels = self._carry_labels(frame_id, prior, labels_ok)
            aside = self._carry_set_aside(frame_id, prior)
            if n:
                self._mark_carried_map()       # 3.205: before the recall, under the same lock
            recalled = self._recall_carried() if n else 0
        if n:
            self._log_line(f"inventory: {n} landmarks carried from "
                           f"{source or 'an earlier mission'} on {frame_id}")
        if labels:
            self._log_line(f"room labels: {labels} rooms carried from "
                           f"{(prior or {}).get('room_labels', {}).get('mission_id') or 'a survey'} on {frame_id}")
        if aside:
            self._log_line(f"explore: {aside} stalled places set aside from earlier missions on {frame_id}")
        if recalled:
            self._log_line(f"explore: going first to {recalled} place(s) where earlier missions "
                           f"on {frame_id} saw the {self.memory.target_object}")

    def _carry_labels(self, frame_id, prior, got: Optional[dict]) -> int:
        """3.70 S4, under `_lock`, just seeded: the saved room labels of the
        chain's head, kept whole for this mission's report -- only on the
        frame the inventory took (another map's, or a detached inventory's,
        are never used), and only a block saved on that frame. `got` is
        `read_saved()` of it, run outside the lock; None (it did not read
        back whole) drops it. Returns how many rooms it names."""
        if (not frame_id or not isinstance(prior, dict) or prior.get("frame_id") != frame_id
                or self.inventory.frame_id != frame_id):
            return 0
        block = prior.get("room_labels")
        if block is None:
            return 0
        if got is None or got.get("frame_id") != frame_id:
            logger.warning("room labels saved on %s unreadable or another map's: not carried",
                           frame_id)
            return 0
        self._labels_block = block
        return len(got["names"])

    def _own_labels_due(self) -> bool:
        """A survey's labeller named at least one room: its layer is saved --
        over a carried block only when the survey ended `exhausted` (review
        2: a survey stopped or out of time saw part of the house, and must
        not wipe a whole earlier survey's labels)."""
        rl = self.room_labeller
        if (rl is None or self.find_room_labels
                or not any(n != room_labels_mod.UNCLEAR for _x, _y, n in rl.seeds)):
            return False
        return self._labels_block is None or self._outcome == EXHAUSTED

    def _own_label_block(self, snap: tuple) -> Optional[dict]:
        """3.70 S4: this survey's labels as the saved block -- the model's
        layer, not a person's names (3.160 keeps those in its own store) --
        cut on the last map the labeller saw, at the room policy's grid
        (`coarse()`, ROOM_RES_M: what a find's room goals read, and a cut of
        milliseconds, so the save stays far inside the next lookup's
        PENDING_WAIT_S). Only when that map's frame is the inventory's: a
        map of another frame (a SLAM restart onto a fresh map mid-survey) is
        never saved under this one. None, logged, on any error or a layer
        that names nothing: the inventory is saved without it, and a carried
        block stays."""
        try:
            seen, seeds, frame_id = snap
            if seen is None or not frame_id or seen[1] != frame_id:
                if seen is not None and seen[1] and frame_id:
                    logger.warning("room labels not saved: the map is on %s, the inventory on %s",
                                   seen[1], frame_id)
                return None
            m = coarse(seen[0])
            layer = self.room_labeller.model_layer(m, seeds)
            if not layer or not layer["names"]:
                return None
            return room_labels_mod.saved_block(layer, m, seeds,
                                               mode=self.room_labeller.mode,
                                               mission_id=self.mission_id, frame_id=frame_id)
        except Exception as e:  # noqa: BLE001 -- a label never costs the inventory
            logger.warning("room labels not saved: %s", e)
            return None

    def _with_own_labels(self, report: dict, snap: tuple) -> dict:
        block = self._own_label_block(snap)
        if block is not None:
            with self._lock:
                self._labels_block = block
            report["room_labels"] = block
        return report

    def _mark_carried_map(self) -> None:
        """3.205: landmarks were carried from the chain saved on this pose's
        saved map, so the map is carried, not discovered; told to the agent
        (`carried_map()`, explore's; an agent without it is not told). Under
        `_lock`, just seeded."""
        fn = getattr(self.agent, "carried_map", None)
        if fn is not None:
            fn()

    def _recall_carried(self) -> int:
        """3.172 F5: the carried landmarks named as the target (the found
        rule's match), believed at least `REPORT_BELIEF`, to explore --
        under `_lock`, just seeded. None for a survey. 3.175.B: newest
        sighting first (`seen_seq`; one that does not say, last), then by
        belief: a target moved and seen again is recalled where it went.
        3.460.C: one that two looks for this target already found empty, and
        not seen since, is passed over (`not_found_here`)."""
        fn = getattr(self.agent, "recall_from", None)
        if fn is None or not self.memory.target_object:
            return 0
        lms = sorted((lm for lm in self.inventory.landmarks
                      if lm.carried and lm.belief >= REPORT_BELIEF
                      and self.memory.names_target(lm.label)
                      and not not_found_here(lm.not_found, lm.seen_seq, self.memory.target_object)),
                     key=lambda lm: (-(lm.seen_seq if lm.seen_seq is not None else -1),
                                     -lm.belief))
        fn([(lm.x, lm.y) for lm in lms])
        return len(self.agent.recall)

    def _carry_set_aside(self, frame_id, prior) -> int:
        """3.172 F3: the places earlier missions on this saved map could not
        reach, under `_lock`. A by-product: bad rows are skipped."""
        book = getattr(self.agent, "retry", None)
        if book is None or not isinstance(prior, dict) or prior.get("frame_id") != frame_id:
            return 0
        rows = prior.get("set_aside")
        for r in rows if isinstance(rows, list) else []:
            try:
                book.set_aside.append((float(r["x_m"]), float(r["y_m"]), int(r["age"])))
            except (KeyError, TypeError, ValueError):
                continue
        return len(book.set_aside)

    def inventory_report(self) -> Optional[dict]:
        if self.inventory is None:
            return None
        with self._lock:      # 3.55: the list and the outcome from one moment
            report = self.inventory.report()
            report["mission"] = self.memory.mission
            report["mission_id"] = self.mission_id      # 3.50.D5: carried_from
            report["outcome"] = self._outcome
            if self._sight_on:
                report["sight_frames"] = dict(self.sight_frames)     # 3.460.C
            if self.watch_list:
                report["watch"] = watch_block(report, self.watch_list,
                                              self.memory.target_object)
            book = getattr(self.agent, "retry", None)
            if book is not None:
                report["set_aside"] = book.carry_out(SET_ASIDE_MIN_FAILURES, SET_ASIDE_MISSIONS)
            if self._labels_block is not None:
                report["room_labels"] = self._labels_block     # 3.70 S4
        return report

    def _keep_looks(self, frame: dict, pose: dict, detections: list) -> None:
        """3.162: this frame, by reference, as the best look at each landmark
        a detection in it matches, under `_lock`. At MAX_THUMBS held, a
        merged-away landmark's look goes first, then the least likely."""
        image = frame.get("image_base64")
        if not image:
            return
        pan, fov = float(frame.get("pan_deg") or 0.0), float(frame.get("fov_deg") or DEFAULT_FOV_DEG)
        looks, landmarks = self._saw_looks, self.inventory.landmarks
        for lm in landmarks:
            if lm.first_step is None or lm.last_step != self._ticks:
                continue
            bearing, dist = _bearing_to(pose, lm.x, lm.y)
            # A tick can hold several frames: only one that shows this thing,
            # under any name it has been voted (a relabel joins a landmark).
            votes = lm.votes
            seen = [float(d["bearing_deg"]) for d in detections
                    if d.get("bearing_deg") is not None and str(d.get("label", "")).strip().lower() in votes
                    and abs(_wrap_deg(pan + float(d["bearing_deg"]) - bearing)) <= LOOK_MATCH_DEG]
            if not seen:
                continue
            at = min(seen, key=abs)
            off = abs(at)
            belief = lm.belief
            have = looks.get(lm.id)
            if have is not None and (belief, -off) <= (have["belief"], -have["off"]):
                continue                      # beliefs saturate: then the most centred look
            if have is None and len(looks) >= MAX_THUMBS:
                live = {o.id for o in landmarks}
                for gone in [k for k in looks if k not in live]:
                    del looks[gone]
                if len(looks) >= MAX_THUMBS:
                    least = min(looks, key=lambda k: looks[k]["belief"])
                    if looks[least]["belief"] >= belief:
                        continue
                    del looks[least]
            looks[lm.id] = {"image_base64": image, "belief": belief, "off": off,
                            "box": _look_box(at, dist, fov)}

    def _finish_saw(self, outcome: str, note: str) -> None:
        """3.162: what the mission saw, handed once to `saw_sink`. Here because
        `_end` runs once, whichever way the mission ended: straight, after
        the return, or with a charge interrupted. Nothing here may raise, or
        wait: a Stop runs this on the brain's event loop."""
        if self.saw_sink is None or self._started_clock is None:
            return
        try:
            with self._lock:
                seen = self._last_seen_frame
                judged = self._arrival_frame if outcome == ARRIVED_UNCONFIRMED else self._judged_frame
                looks, self._saw_looks = self._saw_looks, {}
                self._last_seen_frame = self._judged_frame = None
                rooms = set(self.memory.visited_rooms)
                rooms.update(getattr(self.agent, "rooms_entered", ()) or ())
                report = {"outcome": outcome, "end_reason": note, "job": self.job,
                          "started_by": self.started_by,
                          "target": self.memory.target_object,
                          "step": len(self.agent.history), "ended": round(time.time(), 3),
                          "rooms_entered": sorted(rooms), "rooms_source": "model"}
                inventory = self.inventory_report() or {}
            found = None
            frame = judged or seen
            if outcome in (FOUND, ARRIVED_UNCONFIRMED) and frame and frame.get("image_base64"):
                found = {"image_base64": frame["image_base64"], "box": None,
                         "confirmed": outcome == FOUND}
            rows = [{"label": d["label"], "x_m": d["x_m"], "y_m": d["y_m"], "room": d["room"],
                     "belief": d["belief"], "looks": d["hits"],
                     **{k: v for k, v in looks.get(d["id"], {}).items() if k in ("image_base64", "box")},
                     } for d in inventory.get("reported", []) if d.get("first_step") is not None]
            report["frame_id"] = inventory.get("frame_id")
            self.saw_sink({"report": report, "found": found, "looks": rows})
        except Exception as e:  # noqa: BLE001 -- a report lost, never the mission
            logger.warning("what it saw not saved: %s", e)

    def inventory_save_state(self) -> dict:
        """3.175.H: `{state, mission_id, error}`. `state` is `none` (no save
        handed off yet), `pending` (handed to the sink, its local file not
        settled), `saved` (the local file is written) or `failed`."""
        with self._inventory_save_lock:
            return dict(self._inventory_save)

    def inventory_saved(self, mission_id, ok: bool, error: Optional[str] = None) -> None:
        """3.175.H: the sink's owner says the local file settled. Applies once,
        and only to this mission's pending save; never raises."""
        with self._inventory_save_lock:
            cur = self._inventory_save
            if cur["state"] != "pending" or cur["mission_id"] != mission_id:
                return
            self._inventory_save = {"state": "saved" if ok else "failed",
                                    "mission_id": mission_id,
                                    "error": None if ok else (str(error) if error else "not saved")}

    def _finish_inventory(self) -> None:
        if self.inventory is None or self.inventory_sink is None:
            return
        with self._inventory_save_lock:
            # Before the sink: its callback may fire before it returns.
            self._inventory_save = {"state": "pending", "mission_id": self.mission_id,
                                    "error": None}
        try:
            report = self.inventory_report()
            if self._own_labels_due():
                # 3.70 S4: the survey's labels join the same report. A lazy
                # sink builds them on its save thread (the save is counted
                # pending from now, so the next lookup waits for it), from
                # what the labeller holds now (review 2: a late step cannot
                # change it under the build).
                with self._lock:
                    snap = (self._label_seen, [list(sd) for sd in self.room_labeller.seeds],
                            self.inventory.frame_id)
                if self.inventory_sink_lazy:
                    self.inventory_sink(functools.partial(self._with_own_labels, report, snap))
                    return
                report = self._with_own_labels(report, snap)
            self.inventory_sink(report)
        except Exception as e:  # noqa: BLE001
            logger.warning("inventory not saved: %s", e)
            self.inventory_saved(self.mission_id, False, f"sink: {e}")

    def _log_line(self, line: str) -> None:
        self._log.append(line)
        logger.info(line)

    def _sighting_dict(self) -> Optional[dict]:
        s = self.memory.found_sighting
        if not s:
            return None
        return {
            "step": s.step,
            "object_name": s.object_name,
            "room": s.room,
            # A map-frame pose dict, or None -- see brain/memory.py's
            # Sighting. It was a grid cell until the ROS alignment.
            "position": s.position,
        }

    @staticmethod
    def _describe(result) -> str:
        """One line of 'why', for the status panel and the twin.

        The vision policy has an actual rationale, so it wins when present.
        The rule-based policy has none -- what it gets instead is the
        observation it acted on, which is the honest substitute."""
        frame, scene = result.frame, result.scene

        nav = scene.get("_navigate") or {}
        if nav.get("reasoning"):
            seen = (
                f"target {nav.get('target_direction')}"
                if nav.get("target_visible") else "target not visible"
            )
            if nav.get("target_reached"):
                seen = "target reached"
            # Under the tiered policy, whether this step cost money is the
            # single most useful thing the line can say -- the local
            # scene's own reasoning already announces itself, so this only
            # has to label the frames that DID call out. Absent for every
            # other policy, where every step calls out and a label saying
            # so would be noise.
            tier = scene.get("_tier") or {}
            if tier.get("identity_tier") == "local":
                paid = " + a cloud call" if tier.get("cloud_called") else ""
                return f"[local: {tier.get('trigger')}{paid}] {seen} -- {nav['reasoning']}"
            if tier.get("cloud_called"):
                return f"[cloud: {tier.get('trigger')}] {seen} -- {nav['reasoning']}"
            return f"{seen} -- {nav['reasoning']}"

        objects = ", ".join(scene.get("important_objects", [])) or "nothing of note"
        return (
            f"{frame.get('room', 'unknown')}, facing {frame.get('facing', '?')}, "
            f"free space {scene.get('free_space', '?')}, sees {objects}"
        )

    # Left of the tick's deadline beyond the label call's own timeout, for
    # the rest of the tick and the hung-tick guard's own polling.
    LABEL_TICK_MARGIN_S = 2.0

    def _label_fits(self) -> bool:
        """Whether a label call with its full timeout still ends inside
        brain_server's hung-tick deadline (B3.3, `tick_timeout_s`, set on the
        runner by brain_server -- a drill's shorter one too). The ask runs
        after the step in the same tick, so a long step (an escape's creeps)
        leaves less room. No timeout or no deadline: always."""
        deadline = getattr(self, "tick_timeout_s", None)
        if not self.room_label_timeout_s or not deadline:
            return True
        spent = time.monotonic() - self._tick_began
        return spent + self.room_label_timeout_s + self.LABEL_TICK_MARGIN_S <= deadline

    def _label_frame(self) -> Optional[dict]:
        """The frame a survey's room label is asked about, taken now -- or
        None once the mission has stopped, so a stop landing during the map
        cut asks nobody."""
        return self.robot.get_camera_frame() if self.is_running() else None

    def _coarse(self, m: dict) -> dict:
        """`m` at the room policy's grid, made once per map version."""
        key = RoomLabeller._key(m)
        if self._coarse_memo is None or self._coarse_memo[0] != key:
            self._coarse_memo = (key, coarse(m))
        return self._coarse_memo[1]

    def _goal_labels(self, m: dict) -> Optional[tuple]:
        """3.116.B: the find mission's label layer for the room goal
        policy's types, as (the coarse map it was cut on, the layer) -- the
        caller looks goals up on that map, by metres. Cut again only when
        the map or the answers change: a frontier goal sits on the newest
        floor, so an older cut would leave it untyped, and 3.116.A measured
        a cut at every choice. None before the first answer, or if the cut
        fails (a label is never worth a mission: no types)."""
        rl = self.room_labeller
        if rl is None or not rl.seeds:
            return None
        cm = self._coarse(m)
        key = (RoomLabeller._key(cm), rl.seeds_version)   # 3.70.S7: seeds can be dropped
        if self._goal_layer is None or self._goal_layer[0] != key:
            try:
                layer = rl.layer(cm)
            except Exception:  # noqa: BLE001 -- see above
                logger.warning("room label layer unavailable", exc_info=True)
                layer = None
            self._goal_layer = (key, cm, layer)
        _key, cm, layer = self._goal_layer
        return (cm, layer) if layer else None

    def _planner_status(self) -> Optional[dict]:
        """3.307.B2: the planner's mode, whether this mission built one (and
        why not), its counts (`PlannerStats.as_dict()`: calls, failures,
        goals, how they ended, `disabled`), the live goal and the wall time
        it added to the choices it saw. None with the key off."""
        if self.planner_mode == "off":
            return None
        out = {"mode": self.planner_mode, "built": self._planner is not None,
               "why_not": self._planner_why}
        p = self._planner
        if p is None:
            return out
        out.update(p.stats.as_dict())
        out["active"] = p.active
        g = p.goal                         # read once: the tick may end it meanwhile
        out["goal"] = ({"verb": g.verb, "candidate_id": g.candidate_id,
                        "place": [round(v, 2) for v in g.place], "why": g.why,
                        "trigger": g.trigger, "issued_at": round(g.issued_at, 2)}
                       if g is not None else None)
        cost = getattr(self.agent, "planner_cost", None)
        out["cost_ms"] = cost() if callable(cost) else None
        return out

    def _room_prior_status(self) -> Optional[dict]:
        """3.190.C: where this find's room prior came from (shipped, cloud,
        cache or none), why when none, its rates and the model; and whether
        it reaches a goal choice (`acts`), which needs explore's `rooms`
        policy. None with `find_prior_source` off."""
        if self.room_prior is None:
            return None
        out = dict(self.room_prior)
        out["rates"] = dict(out["rates"]) if out.get("rates") else None
        out["acts"] = bool(self.explores and self._explore_policy_name == "rooms"
                           and out.get("source") in ("cloud", "cache", "shipped"))
        return out

    def _room_hint_status(self) -> Optional[dict]:
        """3.176: the hint, whether it can act on this mission, why not, and
        the labelled cells in its room so far (None before a labelled map).
        Inert -- never refused -- without a room-label layer: it can only
        reorder goals that carry room types."""
        if self.room_hint is None:
            return None
        why = None
        if not self.explores:
            why = "no explore search"
        elif self._explore_policy_name != "rooms":
            why = "explore_goal_policy is not 'rooms'"
        elif not (self.find_room_labels and self.room_labeller is not None) and not self._names_only:
            why = "no room labels on a find"
        elif self._names_only and not self._person_rooms_read:
            # The names are read at each choice: none placed (yet), nothing typed.
            why = "no named rooms read on the saved map"
        return {"hint": dict(self.room_hint), "acts": why is None, "why": why,
                "cells": getattr(self.agent, "hint_cells", None) if why is None else None}

    def _name_labels(self, m: dict) -> Optional[tuple]:
        """3.160.D: a find with no labeller's layer for the room goal
        policy's types, as `_goal_labels` gives one: the rooms a person named
        on the saved map (the pose's `frame_id`, brain/room_names.py's store),
        every free cell of a named room carrying its name, on the coarse map.
        Cut again only when the map or the names change. None with no saved
        map, no named room, or a store that cannot be read: a name is never
        worth a mission, so the mission runs as with none."""
        try:
            if not m or "cells" not in m:
                return None
            # A pose that is momentarily unusable (stale SLAM) or whose
            # fetch fails keeps the saved map this mission last read (review).
            # Read as the agent's own (the same world): it is part of the goal
            # choice, so it is on the step row (3.373.L).
            try:
                pose = self.agent.world.get_pose() or {}
            except Exception:  # noqa: BLE001 -- a dropout, as unusable
                pose = {}
            frame_id = pose.get("frame_id") if pose.get("usable") else None
            frame_id = self._names_frame = frame_id or self._names_frame
            if not frame_id:
                return None
            doc = room_names.default_store().load(frame_id)
            rooms = [r for r in doc.get("rooms") or () if r.get("name") and r.get("_keys")]
            if not rooms:
                self._person_rooms_read = 0
                return None
            cm = self._coarse(m)
            key = (RoomLabeller._key(cm), frame_id, doc.get("rev"),
                   tuple((r["name"], len(r["_keys"])) for r in rooms))
            if self._names_layer is None or self._names_layer[0] != key:
                empty = {"names": [], "cells": [-1] * (int(cm["width"]) * int(cm["height"]))}
                self._names_layer = (key, cm, RoomLabeller._with_person(cm, empty, rooms))
            _key, cm, layer = self._names_layer
            # Counted as placed: a named room the live map cannot hold typed
            # nothing, so it was not read (Thermos).
            placed = set(layer["names"])
            self._person_rooms_read = sum(r["name"] in placed for r in rooms)
            return (cm, layer) if layer["names"] else None
        except Exception:  # noqa: BLE001 -- see above
            self._person_rooms_read = 0          # what the choice used: none (review)
            if not self._names_error_logged:
                logger.warning("room names unavailable to this find", exc_info=True)
                self._names_error_logged = True
            return None

    def _room_labels_status(self) -> Optional[dict]:
        s = ({"skipped": self._labels_skipped, "label_calls": 0} if self._labels_skipped
             else self.room_labeller.status() if self.find_room_labels else None)
        if self._names_only and self._person_rooms_read:
            s = {**(s or {"label_calls": 0}), "person_rooms": self._person_rooms_read}
        return s

    def room_labels(self) -> Optional[dict]:
        """3.70 S2: a survey's room labels as the map's `room_labels` block
        (`{"names", "cells"}`, what brain/explore.py reads), on the world's
        current map; None for a find mission or with no usable map. Saving
        it with the map is S4's (3.50's map store)."""
        if self.room_labeller is None or self.find_room_labels:
            return None
        try:
            return self.room_labeller.layer(self.world.get_map())
        except Exception:  # noqa: BLE001 -- a read, never fatal
            logger.warning("room labels unavailable", exc_info=True)
            return None

    @staticmethod
    def _default_mission(target_object: Optional[str], target_room: Optional[str]) -> str:
        if target_object and target_room:
            return f"Find the {target_object} in the {target_room}."
        if target_object:
            return f"Find the {target_object}."
        return f"Go to the {target_room}."
