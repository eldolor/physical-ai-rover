# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
explore.py -- the `explore` mission policy (PLAN-ros-alignment.md 3.31): a
search that uses the map.

Each step reads SLAM's map and pose, and does exactly one of these:

* **the target is in sight** -- send nav2 a goal just short of it, along the
  bearing the camera saw it on, at the range the LIDAR reads there (never
  the detector's own distance, the same rule as `brain/arrival.py`);
* **no goal is live** -- pick the best reachable frontier
  (`brain/frontier.py`) and send nav2 there;
* **a goal is live** -- let it drive, and keep looking;
* **a goal ended** -- on arrival look left and right before moving on (the
  camera sees 60 degrees; the lidar sees 360, so the MAP fills in faster
  than the camera looks); on a failure, set the place aside on the retry
  rule;
* **the map is done but the camera is not** -- the lidar sees 360 degrees
  and the camera 60, so the map runs out of frontiers before the camera has
  looked at every floor; go and look at the largest patch of known floor
  the camera has not seen (`find_view_gaps`), and turn to face it;
* **a labelled room not yet entered** (3.70 E3) -- where the map carries
  room labels (a survey's, S2), go into each labelled room the robot's
  centre has not been inside yet;
* **nothing left** -- no reachable frontier, no unseen floor, no labelled
  room left to enter, and nothing waiting out a cooldown: the mission ends
  `exhausted` (3.70 E1; `searched` before it).

**No verb is ever sent while a goal is live.** Since 3.23 a goal is an
autonomous driver and the robot server refuses every other autonomous
`/action` while one is pending or active, which `MissionRunner` would read
as a preemption. The camera pans happen between goals.

The brain reaches nav2 through a `Navigator` it declares here, not through
`WorldInterface`, whose contract says a world model is never asked to drive.
`control/remote_navigator.py` implements it over `/world/goal`.
"""

import collections
import json
import logging
import math
import re
import statistics

import httpx
import numpy as np
import threading
import time
from typing import Callable, Optional, Protocol, Union

from brain.agent import MissionAgent, StepResult
from brain.arrival import (APPROACHING, ARRIVED, CHECKING, FLOOR_PAST_M, LOCAL_FRESH_S, REFUSED,
                           ArrivalCheck)
from brain.floor_eye import target_floor_range
from brain.perceive import DETECTED
from brain.tiered import STEER_BAND_DEG, located_local_bearing, turn_for
from brain.tiered import candidate_refused as _refused
from brain.frontier import (CAMERA_FOV_DEG, Reach, RetryBook, camera_seen, find_frontiers,
                            find_view_gaps, goal_clearance_m, known_near, pass_clearance_m, reach,
                            reachable)
from brain.room_labels import clearance, segment
from brain.choice_log import BY_RULE_TIMEOUT, GoalAsk
from brain.goal_policy import FEATURES as GOAL_FEATURES
from brain.goal_policy import LinearGoalPolicy
from brain.goal_policy import features as goal_features
from brain.goal_policy import goal_context
from brain.goal_policy import ROOM_FEATURES, ROOM_RES_M, RoomGoalPolicy, hint_matches, room_type
from brain import felt as felt_mod
from brain import lips as lips_mod
from brain import hazards as hazards_mod
from brain.memory import MissionMemory
from robot.interface import (DRIVER_MANUAL, ZONE_UNUSABLE, AutonomyLapsed,
                             BatteryReserve, Preempted, RobotInterface, StoppedByPerson,
                             cut_by_time, driver_priority, only_lined_up)
from robot.motion import CREEP_M_S, CREEP_MARGIN_CM, SafetyViolation, verb_speed_m_s
from world.bridge_faults import (NAV2_STUCK, fault_from_headers, response_detail,
                                 ros_silent_from_headers, setup_fault_message)
from world import nogo
from world.interface import CELL_FREE, CELL_OCCUPIED, CELL_UNKNOWN

logger = logging.getLogger("explore")

# nav2's goal states, as `/world/goal` reports them.
ACTIVE_STATES = ("pending", "active")
TERMINAL_STATES = ("succeeded", "aborted", "canceled", "rejected")
# 3.288.G: the holder a refusal names (the robot server's words, as the
# runner reads them: `<driver> is driving ...` or `<driver> took over ...`);
# kept equal to control/mission_runner.py's `_PREEMPTED_BY` (brain/ may not
# import control/; tests/test_mission_pause_3288.py pins the two equal).
_HOLDER = re.compile(r"^(\S+) (?:is driving|took over)\b")
# A goal nav2 has been driving for this long is treated as failed: the 3.30
# standoff showed nav2 will wait on a person indefinitely.
GOAL_TIMEOUT_S = 120.0
# How far short of a sighted target to stop: inside the sim's 0.9 m
# "found" radius with the target ahead, outside the 0.40 m arrival radius
# so the last metres are judged, not driven blind.
APPROACH_STANDOFF_M = 0.5
# Where to stand, if not on the straight line: the reachable floor nearest
# the robot within this band of the target. The straight-line point lands
# between chair legs often enough that nav2 refused it in the furnished
# home's dining room; floor the chassis can reach is what nav2 can plan to.
APPROACH_NEAR_M, APPROACH_FAR_M = 0.35, 0.6
# A sighting this far from the last approach point is a new one.
APPROACH_MOVED_M = 0.5
# 3.213.B: a place's support is the mission's sightings within this of it. A
# new place replaces a LIVE approach only if it is better supported (strictly):
# a true detection ranged on a wall or furniture past or short of the target
# replaced a good approach in about half of 180 ProcTHOR finds (3.213.A), and
# a good place is seen again far more often than such a false one.
SUPPORT_M = 0.5
# 3.213.B review: the sightings support is counted over, newest kept. A
# ProcTHOR find made at most 192 (3.213.A), so the cap changes no measured row
# and bounds `_keeps_approach`'s scan on a long mission.
SIGHTED_MAX = 1000
# 3.365: the pinned estimate of a target is the median of the best-supported
# cluster among this many latest sightings (bounds the per-tick scan).
PIN_WINDOW = 200
# 3.374.B (3.365's Thermos finding 3): a floor-ranged sighting older than this
# no longer votes for the pin, so after the target moves the old cluster
# stops winning (200 sightings at the brain's 4 Hz are 50 s).
PIN_MAX_AGE_S = 60.0
# 3.69 B: a turn to face the target that the pivot guard refuses is tried
# again at half the angle, down to this, before the robot backs off.
FACE_MIN_TURN_DEG = 10
# Camera pans after a goal succeeds.
LOOK_AROUND = ("LOOK_LEFT", "LOOK_RIGHT", "LOOK_CENTER")
# A goal that fails with the robot no further than this from where it was
# sent is the ROBOT's problem (wedged in furniture), not the place's.
STUCK_MOVED_M = 0.15
NEAR_ZONE_M = 0.5               # 3.196 D2: an unmoved abort this near a zone is charged at once (3.192 F10)
# 3.83: a goal during which the robot has moved less than STALL_M over the
# last STALL_S is ended as `stalled` and backed out of. Wedged under the
# dining table, every goal ran its full GOAL_TIMEOUT_S: 14 in a row, 28 min.
# A keepout spot reroutes the planner but cannot free a robot the
# controller keeps pushing forward; backing out can (3.68's record).
STALL_S = 20.0
STALL_M = 0.15
# 3.245: a goal the robot server reports its safety has been refusing nav2's
# twists for this long (`GET /world/goal` `vetoed`), with no STALL_M of
# progress meanwhile, is stalled at once -- the 20 s above was the only
# signal, and the Rover sat against a stair for it (the 2026-11-29 test day).
VETO_STALL_S = 3.0
# A run whose start (now - age_s - for_s) moved by more than this is a new
# one. A new run starts over the server's 1 s gap after the last one's last
# refusal, so at least 1 s after its start; with age_s counted, a poll's
# jitter is the request's latency (reviews).
VETO_RESTART_S = 0.75
# 3.230.C: the bounded climb (`explore_climb`, off by default). A traction
# hold facing open floor gets ONE straight push at CLIMB_SPEED (verb speed;
# 50 is 0.30 m/s, under the ~0.34 m/s at which tests/footprint_sweep.py's
# 18 cm stopping distance holds on ground truth -- faster waits on 3.236's
# measured braking) for CLIMB_DURATION_S (one 0.30 m verb step: at most
# 0.45 m and 2.0 s, C6), through the safety layer like every move (rule 4).
# It is sent only with the forward clearance open past the bar at that speed
# plus CLIMB_LENGTH_M (C7), and at most once within CLIMB_PLACE_M of any
# earlier climb in the mission (C6). Crossed: the wheels carried it at least
# CLIMB_CROSSED_M and the verb was not stalled. Otherwise the place is
# marked and backed out of, as with the climb off.
CLIMB_SPEED = 50
CLIMB_DURATION_S = 0.5
CLIMB_LENGTH_M = 0.30
CLIMB_PLACE_M = 0.45
CLIMB_CROSSED_M = 0.10
CLIMB_AT_M = 0.10            # a queued climb runs only this near where it was queued
# 3.260.E: a goal that ends without succeeding while the robot server reports
# nav2 pressing a CONFIRMED drop edge (`vetoed` with source `drop_edge`, a run
# at least EDGE_PRESS_S long, last seen within EDGE_RECENT_S of the end) has
# its place set aside for the mission: the edge is sticky and nav2 already plans with
# the keepout discs, so a retry is spent on a known answer (3.249.C sent one
# frontier three times to the same lip). OFF by default (None; the
# orchestrator, approved by the user, 2026-12-01): its bar E3 FAILED in process
# (2 of 7 places it would set aside were reached later from another start) and
# a policy rule does not ship on a failed bar (3.237). EDGE_PRESS_ON_S is the
# value measured; the tests and the sweep's after arm set it. Only for the goals that explore the map: a sighted or
# remembered target (approach, recall) keeps its three tries, and a
# leave_zone goal is a way out, not a place to see.
EDGE_PRESS_ON_S = 1.0
EDGE_PRESS_S: Optional[float] = None
EDGE_RECENT_S = 2.0
EDGE_SOURCE = "drop_edge"
EDGE_KINDS = ("frontier", "view", "small_room", "room")
# Ends that are the place's: a cancel (someone else's) or a lost goal is not.
EDGE_STATES = ("stalled", "aborted", "timeout")
EDGE_RUNS_KEPT = 8          # a goal's latest drop_edge runs (each judged on its own)
# 3.260.F: a first press says only that the route nav2 chose from THAT start
# meets the drop (E3: 2 of 7 places set aside at once were reached later by
# another route). The place is set aside at a second press at the same place
# from a start at least EDGE_RETRY_FROM_M from an earlier press's start; until
# then the press is kept (`edge_pressed`) and the goal ends as with the rule
# off. An unknown start is never a different one. None: 3.260.E's rule (set
# aside at the first press), kept so E's record reproduces.
EDGE_RETRY_FROM_M: Optional[float] = 1.0
# 3.260.G: F3 FAILED because the "other start" was the lip itself -- the
# second goal was sent from where the first had stalled, 1 s after, and drove
# the same route. On, a press's start is measured from where an earlier press
# ENDED (the robot's pose at the goal's end, at the lip), not from where it
# set off; an unknown end is never a different one. False: F's rule.
EDGE_RETRY_FROM_END = False
# 3.260.H: a place charged to RETRY_LIMIT at a WALL press (a goal of
# EDGE_KINDS ending in EDGE_STATES through `_vetoed_stall` with one of
# WALL_SOURCES, 3.260.D's walls) is held, not dropped: one more goal, past its
# cooldown, only while the robot stands at least WALL_RETRY_FROM_M from every
# wall-press end kept at that place (G's measure: where a press ENDED; an
# unknown end or pose never qualifies). D6 dropped all 11 of its places after
# presses sent from inside one 2 x 1 m patch. None: dropped at the limit.
WALL_RETRY_FROM_M: Optional[float] = None
WALL_RETRY_ON_M = 1.0
WALL_SOURCES = ("depth_grid", "scan_footprint", "floor_band")
WALL_PRESS_S = 1.0          # a wall run live at the end this long is a press (E's 1.0 s)
WALL_ENDS_LOGGED = 8        # a `wall_held` event names at most this many ends


def _start_cm(g: dict) -> Optional[tuple]:
    """3.260.F: a goal's start (`from`) to the centimetre, as logged."""
    f = g.get("from")
    return (round(f[0], 2), round(f[1], 2)) if f else None


def _pose_cm(pose: dict) -> Optional[tuple]:
    """3.260.G: a usable pose to the centimetre, as logged; else None."""
    if not pose or not pose.get("usable"):
        return None
    try:
        x, y = float(pose["x_m"]), float(pose["y_m"])
    except (KeyError, TypeError, ValueError):
        return None
    return (round(x, 2), round(y, 2)) if math.isfinite(x) and math.isfinite(y) else None

# 3.85: the escape's FORWARD is queued only with this much to gain.
FORWARD_GAIN_CM = 5.0
# Escapes tried before a search may conclude, while boxed in.
MAX_ESCAPES = 3
# An escape's turn sizes, each tried on the roomier side and then the other,
# until the pivot guard lets one through (3.43).
OPEN_ANGLES = (90, 45, 20, 10, 5)
# 3.237.E: with a hazard list on, a move explore makes itself (an escape's
# REVERSE, CREEP or turn, a FACE turn) whose swept chassis would come nearer
# than HAZARD_MARGIN_M to a live hazard's zone (its centre within the zone's
# half-width + the margin) -- and nearer than it already
# is, so a robot touching one may still move away -- is refused here as the
# safety layer refuses one, and the escape's fallbacks run. The sweep is
# sampled every HAZARD_STEP_DEG of a turn and HAZARD_STEP_M of a straight
# move, which runs its whole plan: whole verb steps (the body's
# `verbs.step_m`, Y8), at least one, a creep
# and a nudge included (both bodies' `verb_plan`).
HAZARD_MARGIN_M = 0.15            # a listed point may sit anywhere in its thing's zone (val:4: 15 cm off)
# 3.358.B: a camera hazard's zone is its extent plus its place's sigma
# (`hazards.HazardList`), so its margin is amendment 1's 3 cm alone.
TRACKED_MARGIN_M = 0.03
HAZARD_STEP_DEG = 5.0
# 3.252: a body cannot overlap a real obstacle. A low thing whose point lies
# this far inside the chassis outline is not there (a phantom of the sensor's,
# or a flat thing the robot is already on): it is never marked, and a live
# one the chassis covers is dropped. The inset leaves a point at the bumper
# to the pose's error. The camera's, the band's and (3.263) a felt mark's
# only -- the chassis on a felt place is the evidence nothing is there now,
# the lidar's free never is (its plane passes over a low thing): a drop or
# stairs strip keeps its own rules (`DROP_TTL_S`).
SELF_INSET_M = 0.03
SWEPT_SOURCES = ("camera", "floor_band", felt_mod.SOURCE)
HAZARD_STEP_M = 0.02
# 3.44: a verb asked this slowly (0-100; 0.03 m/s = robot.motion.CREEP_M_S)
# needs only CREEP_MARGIN_CM (3 cm) of room, so a robot wedged at 19 cm can
# still creep out. The escape creeps only toward an end the full bar
# already refuses -- at most 17 cm to the 3 cm line, ~6 s at the asked speed
# (a creep verb plans a whole cell). 3.89: not always at the asked speed --
# under `drive: ros` nav2's collision_monitor halves a forward twist with
# something 13-33 cm ahead, and the creep took 10-12 s, past RemoteRobot's
# 10 s request timeout. A wall-clock verb now ends at robot.interface's
# VERB_MAX_S (7 s) and says `stopped_short: "timeout"` with VERB_MAX_TAG in
# its reason; such a creep (only the cap's cut, not a board verb that ran
# out its periods) is followed by another the same way, up to CREEP_PIECES in all, so it still
# reaches the line.
CREEP_SPEED = 5
CREEP_PIECES = 3
CREEP_ROOM_CM = 1.0
# 3.410: an escape's REVERSE its time ran out on, having backed out less than
# this (half of the 0.15 m a default verb asks for), spent it lining up.
REVERSE_SHORT_M = 0.075
# 3.172 F1: the REVERSE refused and the front not open enough for 3.85's
# FORWARD: one creep forward of about 10 cm (0.03 m/s), under the same vet.
# Bounded on purpose: at 3.158.B's trap 3-15 cm freed a full swing and 20 cm
# or more closed it again. Once per NUDGE_PLACE_M of the mission's track.
NUDGE_S = 3.3
NUDGE_PLACE_M = 0.30
# 3.172 F5: a find goes first to where earlier missions on the saved map put
# the target -- at most this many carried landmarks, one goal each.
RECALL_MAX = 3
RESEEN_ROUNDS = 2               # 3.192.B: an exhausted find looks again where it saw the target
# 3.70.M3: a find handed a recall whose search would end `exhausted` with known
# floor the camera never saw searches once more, that floor read as unknown so
# frontiers lead the camera to it. Cells this near the robot stay known (the
# camera looks ahead; the floor under and behind it is where it stands).
SIGHT_KEEP_M = 0.6
# 3.173.B: a survey's goal into a room of its map that holds no cell at the
# goal clearance (laundry and pantry: 0.366 m on truth, the goal's 0.35 m on
# SLAM's map) may stand at a smaller clearance, `small_room_clearance_m()`:
# 3.173 A3's floor -- the body's half-diagonal plus SMALL_ROOM_BODY_GAP_M, at
# which it touches nothing at any heading (the Rover's 0.181 m) -- plus
# SMALL_ROOM_MARGIN_M, fitted to one house's laundry and pantry on SLAM's map
# (not a body fact), down to the centimetre: the Rover's 0.25 m (3.325; the
# constant until then). SMALL_ROOMS False switches the goal off (the 3.173
# sweeps' "off"). The cut runs at most every SMALL_ROOM_S.
SMALL_ROOMS = True
SMALL_ROOM_BODY_GAP_M = 0.01
SMALL_ROOM_MARGIN_M = 0.07
SMALL_ROOM_S = 5.0
# A piece of the cut smaller than this is a gap between furniture, not a room:
# in-process (0.30 m cells) the pantry's piece is 0.72-0.90 m2 and the laundry's
# 1.08, the dining chairs' and kitchen's gaps 0.09-0.63 (on truth: 1.53, 1.98).
SMALL_ROOM_MIN_M2 = 0.7
SMALL_ROOM_REFUSED = 3              # review: refusals of one room's goal before it is given up
# 3.172.E: live, every small-room goal was refused `preempted` (the mission's own
# last verb still held authority) and counted toward SMALL_ROOM_REFUSED. Such a
# refusal is waited through as every other kind's is: the pick is sent again
# each choice, uncounted, for up to this long; then it counts as one refusal.
SMALL_ROOM_HELD_S = 10.0
STOOD_M = 0.10                      # the grid the robot's own track is kept on
# 3.172.D: a goal_sent names at most this many of the places a choice skipped
# because earlier missions set them aside (so a rehearsal can say where).
SET_ASIDE_LOGGED = 20
# Review: refusals in a row (authority, a hold), over at least RECALL_REFUSED_S
# (round 2: a verb's own hold refuses for about a second), before a place gives
# way to frontiers.
RECALL_REFUSED = 5
RECALL_REFUSED_S = 10.0
# Review 3: a refusal more than this after the last one starts the row again.
RECALL_REFUSED_GAP_S = 3.0
# "Boxed in": fewer reachable stopping places than this around the robot.
BOXED_CELLS = 40
# 3.70 E3: a room goal aims at least this far inside the room's label where
# it can -- nav2's xy goal tolerance (nav2.yaml, 0.10 m) -- so arriving within
# tolerance still puts the robot's centre in the room. In metres, not cells:
# the sim's map is 30 cm a cell and SLAM's 5 cm.
ROOM_INSET_M = 0.10
# 3.96: the trail a room-feature goal policy reads keeps one point per
# TRAIL_M square, so standing still adds nothing and it grows with the floor
# covered, not with time.
TRAIL_M = 0.05
# The robot server's refusal when the mission's OWN goal still holds the
# robot (3.23) -- not a person taking over. A move refused for this waits.
OWN_GOAL_REFUSAL = "nav2 goal is active"
# 3.76 C5: just after the mission's own goal ends, `ros` still holds the
# robot until its authority lapses (watchdog_timeout_s after nav2's last
# wheel post). A move refused for that waits too.
OWN_GOAL_HOLDER = "ros is driving"


def is_own_goal_refusal(exc: Exception) -> bool:
    """A refusal because the mission's own nav2 goal (or `ros`'s lapsing
    authority after it) still holds the robot -- not a person taking over."""
    return OWN_GOAL_REFUSAL in str(exc) or str(exc).startswith(OWN_GOAL_HOLDER)
# A goal read back through the SLAM anchor (world/ros_world.py) comes back a
# little moved; within this it is still the mission's own (3.76).
OWN_GOAL_TOLERANCE_M = 0.05
# 3.80.G: where sightings come from. `frame`: the frame's `detections`,
# which only the simulator provides (the explore policy). `perception`: the
# tiered policy's own perception on the scene (`_perception`), which is what
# a real camera has -- and found then comes only from the arrival rule and
# the tiers' identity verdict.
SIGHT_FROM = ("frame", "perception")
# Refused close-in FORWARDs in a row before the sighting counts a failure.
CLOSE_IN_REFUSED = 3
# 3.374.B, B4 (`arrival_low_target`): inside CLOSE_IN_NEAR_M (the arrival
# readout's lidar or floor range, the shorter) close-in's FORWARD is a
# CLOSE_IN_STEP_M step, not the body's full step: a 30 cm step (about 3 s
# under drive: ros) landed between the frame that started the streak and
# the one that would finish it, and two put the Rover onto the shoes.
CLOSE_IN_NEAR_M = 0.6
CLOSE_IN_STEP_M = 0.08
# 3.80.O amendment 1: a sighting only the local VLM made, further off centre
# than this, is faced before it is ranged.
LOCAL_FACE_DEG = 15.0
# 3.80.O review: the longest it waits a stretch for the local VLM's next
# answer with no ranged sighting (two of its answer windows).
LOCAL_WAIT_MAX_S = 6.0
# 3.88 A: while paused on a person's pick, the camera is centred this often
# (sim or wall seconds) -- a command that moves nothing, so a person's Stop
# or D-pad meanwhile is heard as dev's next command hears it (3.84: refused
# by name, the mission ends `cancelled`), not after the pause.
ASK_PROBE_S = 1.0
# Transient goal-call failures in a row before the search gives up (3.76):
# about ten seconds of ticks.
BRIDGE_BLIPS_MAX = 40
# 3.385.E G3 review: ROS counts as dead for a mission only when the robot
# server reports its actuator silent for at least this long on this many
# failed goal calls in a row. Apart from the server's ROS_SILENCE_S (0.5 s),
# which refuses verbs: one failed call in a stall that silenced the pulse
# (a robot server stalled on the Jetson can give both at once) is a wait.
ROS_DOWN_END_S = 1.0
ROS_DOWN_CALLS = 2
# Second review: a later call counts toward the same outage only if its
# silence covers the earlier one's plus the wall time between them, less
# this much. Third review: 1.0 s, because the two replies' latencies differ
# on a loaded server by more than 0.3 s; outages far apart are minutes apart.
ROS_DOWN_TOLERANCE_S = 1.0


def _setup_fault(what: str, reply: dict) -> RuntimeError:
    """3.82: a bridge fault no wait mends, as the error that ends the
    mission `failed` with its status named."""
    return RuntimeError(setup_fault_message(what, reply, reply.get("detail")))


class Nav2Stuck(RuntimeError):
    """3.105.B: the robot server refused a goal `nav2_stuck` -- the bridge
    has seen nav2 inactive for NAV2_STUCK_S of SLAM-ready time, which no
    wait mends. MissionRunner ends the mission `failed` with `end_code`
    `nav2_stuck`; before this explore waited on it to its time limit."""

    code = NAV2_STUCK


class RosDown(RuntimeError):
    """3.385.E G3: ROS_DOWN_CALLS goal calls in a row failed while the robot
    server said ROS's actuator had been silent at least ROS_DOWN_END_S
    (`x-ros-silent-s` on a read, a refused goal's `ros_silent_s`) -- the
    container is dead, as 3.24 G3 counts it. MissionRunner ends the mission `failed` with `end_code`
    `ros_unavailable`, as a refused `/action` ends it; before this the goal
    route's 503 was a blip (3.76) and explore waited BRIDGE_BLIPS_MAX ticks."""

    code = "ros_unavailable"

    def __init__(self, silent_s: float, what: str, detail=None):
        # A string, never the live httpx error (second review): it is what
        # __reduce__ pickles.
        detail = str(detail) if detail is not None else None
        self.silent_s, self.what, self.detail = silent_s, what, detail
        super().__init__(f"ROS is down: the robot server has heard nothing from its actuator "
                         f"for {silent_s} s, and {what} failed"
                         + (f" ({detail})" if detail else ""))

    def __reduce__(self):
        # Review: pickling (and copy) rebuild from the constructor's own
        # arguments, not from the formatted message.
        return (type(self), (self.silent_s, self.what, self.detail))


# 3.180.A: a view goal's spot may be used again only to face more than this
# far from every way the camera already faced there -- half the field of view,
# so the new look does not repeat the old one's middle.
VIEW_REUSE_DEG = CAMERA_FOV_DEG / 2
# 3.180.A amendment 2: a bearing whose target lies closer than this to its
# origin says nothing about direction and is not compared.
VIEW_BEARING_MIN_M = 0.3
# Amendment 2: view goals a mission may send from a spot already used (each
# spot takes one), at most -- under A6's 6, and the most S7's three traced
# finds needed (1, 1 and 4).
VIEW_REUSE_BUDGET = 4


def _num_or(v, default: float) -> float:
    """A finite float from `v`, else `default`."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def _is_hazard(z: dict) -> bool:
    """3.231.C1: a zone `brain/hazards.py` made, not a person's."""
    return str(z.get("id", "")).startswith(hazards_mod.ID_PREFIX)


def _chassis(x: float, y: float, heading_deg: float, footprint) -> tuple:
    """3.237.E: the chassis outline (the body's `footprint`, Y8: from the
    robot server's `GET /body`) at a pose, in the house frame. Heading 0
    faces -y, 90 faces +x (FACE's rule)."""
    fx, fy = math.sin(math.radians(heading_deg)), -math.cos(math.radians(heading_deg))
    lx, ly = -fy, fx
    a, b = footprint.length_m / 2.0, footprint.width_m / 2.0
    return tuple((x + fx * u + lx * v, y + fy * u + ly * v)
                 for u, v in ((a, b), (a, -b), (-a, -b), (-a, b)))


def _point_gap(c: tuple, poly: tuple) -> float:
    """3.237.E: a point's distance to a convex polygon's outline, negative
    inside it (so it still falls as a move goes deeper)."""
    def seg(a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = max(0.0, min(1.0, ((c[0] - a[0]) * dx + (c[1] - a[1]) * dy) / (dx * dx + dy * dy)))
        return math.hypot(a[0] + t * dx - c[0], a[1] + t * dy - c[1])
    n = len(poly)
    d = min(seg(poly[k], poly[(k + 1) % n]) for k in range(n))
    sides = [(poly[(k + 1) % n][0] - poly[k][0]) * (c[1] - poly[k][1])
             - (poly[(k + 1) % n][1] - poly[k][1]) * (c[0] - poly[k][0]) for k in range(n)]
    inside = all(v >= 0 for v in sides) or all(v <= 0 for v in sides)
    return -d if inside else d


def zone_grow_m(footprint) -> float:
    """D3 (3.161): how far a no-go zone is grown before a candidate is
    dropped -- the body's half-width rounded UP to the centimetre (the
    Rover's 0.1155 m: 0.12 m, the constant world/nogo.py held until Y8, 3.278,
    which reads it from the description; world/ may not import robot/)."""
    # Rounded to a micrometre before the ceil, so a width a whole number of
    # centimetres wide is not pushed up one by binary floating point (0.28 m:
    # 14.000000000000002 -> 15; review).
    return math.ceil(round(footprint.width_m * 50.0, 6)) / 100.0


def small_room_clearance_m(footprint) -> float:
    """3.325: the room a survey's small-room goal keeps (3.173.B) -- the
    footprint's half-diagonal plus SMALL_ROOM_BODY_GAP_M plus
    SMALL_ROOM_MARGIN_M, DOWN to the centimetre (rounded to a micrometre
    first, as `frontier._ceil_cm`): the Rover's 0.1713 + 0.08 -> 0.25 m.
    Down, not up: it stays at least A3's floor plus 0.06 m, and the Rover's
    stays 3.173.B's measured 0.25 m."""
    return math.floor(round((math.hypot(footprint.length_m, footprint.width_m) / 2
                             + SMALL_ROOM_BODY_GAP_M + SMALL_ROOM_MARGIN_M) * 100.0, 6)) / 100.0


def leave_clearance_m(min_distance_cm: float, length_m: float) -> float:
    """3.45: the room a frontier or view goal keeps from anything occupied on
    the map -- the chassis' half-length plus the safety layer's stopping
    distance. Stood there, at ANY heading, the move straight ahead and the
    one straight back each have the full bar, so the robot can always drive
    away. 3.31's 0.22 m (`frontier.goal_clearance_m`, the Rover's) was sized to clear
    nav2's 0.12 m inflation, not the 20 cm bar: on the furnished-home maps
    explore really had, only 36% of the goals it chose could be left at
    every heading on ground truth, and 0.30 m still only 52% (0.33 m rounds
    up to the map's next 5 cm cell, 0.35 m: 98%). `evaluations/slam-345/goal_sweep.py`.
    Approach points toward a seen target keep 0.22 m: they are judged by
    the arrival rule, at the lidar's 0.40 m, not left again. `length_m`:
    the body's footprint length (Y8: from `GET /body`)."""
    return length_m / 2 + min_distance_cm / 100.0


# 3.45: decisions kept for a run's record (`events`), newest last.
MAX_EVENTS = 5000
# 3.136.G: the accepted sends kept with the bridge's goal id, for a reader
# that must know what each nav2 goal was (status.explore.sent).
SENT_IDS_KEPT = 64
# 3.77: goal-choice times kept for `choice_stats()`.
CHOICE_TIMES_KEPT = 5000


class Navigator(Protocol):
    """What the explore policy needs from a planner. House frame, metres."""

    def set_goal(self, x_m: float, y_m: float) -> dict:
        """{"accepted": bool, "reason"?: str}"""

    def get_goal(self) -> dict:
        """{"goal": {"state": str, "x_m": float, "y_m": float} | None, "plan": [...]}"""

    def cancel_goal(self) -> dict:
        """Cancel a live goal; harmless with none."""


class ExploreAgent(MissionAgent):
    """Frontier search over nav2. See the module docstring."""

    @property
    def zone_grow_m(self) -> float:
        """D3: a no-go zone grown by the body's half-width (`zone_grow_m()`)."""
        return zone_grow_m(self.body.footprint)

    @property
    def pass_m(self) -> float:
        """3.316: room to pass through on the way to a goal -- the body's
        (`frontier.pass_clearance_m`; the Rover's 0.15 m)."""
        return pass_clearance_m(self.body.footprint)

    @property
    def small_room_m(self) -> Optional[float]:
        """3.325: the clearance a survey's small-room goal keeps -- the
        body's (`small_room_clearance_m`; the Rover's 0.25 m) -- or None when
        it is not below the goal clearance (`leave_clearance_m`): such a
        goal could stand nowhere a goal stop cannot, so the small-room goal
        is off for this body, said once (at the survey's first small-room
        choice: the body is read lazily, over GET /body in the brain)."""
        small = small_room_clearance_m(self.body.footprint)
        leave = leave_clearance_m(self.safety.min_distance_cm, self.body.footprint.length_m)
        if small < leave:
            return small
        if not self._small_off_logged:
            self._small_off_logged = True
            logger.warning("small rooms: off for this body (clearance %.2f m is not below "
                           "the goal clearance %.4f m)", small, leave)
        return None

    def __init__(
        self,
        robot: RobotInterface,
        memory: MissionMemory,
        navigator: Optional[Navigator] = None,
        clock: Callable[[], float] = time.monotonic,
        goal_timeout_s: float = GOAL_TIMEOUT_S,
        retry: Optional[RetryBook] = None,
        goal_policy: Optional[Union[LinearGoalPolicy, RoomGoalPolicy]] = None,
        sight_from: str = "frame",
        local_track_fn: Optional[Callable[[bool], None]] = None,
        ask: Optional[GoalAsk] = None,
        choice_sink: Optional[Callable[[dict], None]] = None,
        goal_labels: Optional[Callable[[dict], Optional[dict]]] = None,
        room_hint: Optional[dict] = None,
        planner=None,
        **kwargs,
    ):
        super().__init__(robot, memory, **kwargs)
        # 3.307.B2: the deliberation tier (brain/planner.py), built by
        # MissionRunner from the `planner` key; None (the default, key `off`)
        # changes nothing. It sits in front of the goal policy at the pooled
        # choice (`_planner_goal`); `planner_ms`, the wall time it adds to
        # each choice it sees (the pool, its candidates and `choose`).
        self.planner = planner
        self.planner_ms: collections.deque = collections.deque(maxlen=CHOICE_TIMES_KEPT)
        self._planner_choice = 0
        self._pool_types: Optional[list] = None
        # 3.176: a find's room hint ({"type": t} or {"name": n}), read by the
        # room goal policy only, as that room's prior 1.0. It orders goals; it
        # never ends a search by itself (3.176.B S7 measured 3 `exhausted`
        # ends of 400 hinted missions, not traced). `hint_cells`: the labelled cells (on the map
        # the last choice was typed on) in the hinted room -- None before any
        # labelled map, 0 while none carries it (not "absent": the map is
        # discovered).
        self.room_hint = room_hint
        self.hint_cells: Optional[int] = None
        # 3.161 (D3, D4): a person's no-go zones on the saved map, in the
        # house frame (`world/nogo.py`); [] is off and changes nothing. Set by
        # MissionRunner at the start (and on each edit). Explore never picks a
        # goal inside one; a robot that starts inside one is first sent out.
        self.zones: list = []
        self.zone_refusals = 0         # goals kept out of a zone at the send (D3's last check)
        self.zone_leaves = 0           # leave_zone goals sent (D4)
        self._zones_rev = 0            # bumped by each set_zones (a cache key)
        self._masked = None            # (map_id, map_version, zones_rev, masked map)
        # 3.231.C1 / 3.237 (amendment 2): low things on the floor as short-
        # lived zones beside the person's (`brain/hazards.py`). None is off and
        # changes nothing; `hazard_sources` names what feeds the list:
        # "camera" (detections of a hazard class) and/or "floor_band".
        self.hazards: Optional[hazards_mod.HazardList] = None
        self.hazard_sources: tuple = ()
        self.hazard_classes: tuple = hazards_mod.HAZARD_CLASSES
        self._user_zones: list = []
        self._hazard_zones: list = []      # the tick thread's last copy (review: set_zones runs elsewhere)
        self._hazard_rev = None
        self.hazard_refusals = 0           # goals refused beside a hazard, apart from zone_refusals
        self.hazard_moves_refused = 0      # 3.237.E: own moves refused onto a known hazard
        self.hazards_inside = 0            # 3.252: points refused inside the chassis outline
        self.hazards_swept = 0             # 3.252: live hazards dropped under the chassis
        self.hazards_depth_ranged = 0      # 3.358.B: camera sightings the OAK-D's depth ranged
        self._hazard_failed = False
        self._hazard_blind = False
        # 3.239: a real camera's eye (brain/floor_eye.py), set by MissionRunner
        # when the frames are pixels only; None reads the frame's own
        # `detections` (the simulator's). And what nav2 last heard of the
        # hazards (`_tell_nav`), so it is told only when the set changes.
        self.hazard_eye = None
        # 3.244: stairs seen by the eye (brain/stairs.py `StairsWatch`): None
        # is off. On, it marks strips in `hazards` and opens a slow window;
        # `_stairs_react` asks the navigator's speed cap or holds still.
        self.stairs = None
        self.stairs_classes: tuple = ()
        self._stairs_cap_warned = False
        # 3.249: the depth camera's drop evidence (`explore_drops`): None is
        # off. On, evidence confirmed from a second spot becomes a long-lived
        # hazard (source "drop"); the hazard list is made at the first one.
        self.drops: Optional[hazards_mod.DropConfirm] = None
        self._drop_map = None
        # 3.263: stuck with the wheels turning (`brain/felt.py`, `explore_felt`):
        # None is off and nothing below runs. On, a goal whose wheels claim
        # travel the pose does not show ends `stalled` at once, and one of
        # explore's own straight moves that slipped is noted; either marks a
        # hazard (source "felt") where the bumper was held -- the hazard list
        # is made at the first one.
        self.felt: Optional[felt_mod.SlipWatch] = None
        self.felt_marks = 0                # new felt hazards
        self.felt_events = 0               # verdicts (a mark inside a live one refreshes it)
        self.felt_resends_refused = 0      # goals not sent across a fresh mark (`_send`)
        self._felt_goals: list = []        # [goal x, goal y, mark x, mark y, t]: goals that ended felt
        # 3.230.C: driven and held (`explore_held`; `robot/hold_run.py`): False
        # is off and nothing below runs. On, a goal the robot server reports
        # `held` (traction: the setpoint delivered, the wheels still) ends
        # `stalled` at once, and one of explore's own straight moves that the
        # wheels did not carry out with the way open is noted; either is marked
        # as a felt obstacle (3.263's mark, `cause` "held").
        self.held_on = False
        self.held_events = 0               # traction verdicts acted on (goals and own moves)
        self.held_faults = 0               # holds reported not delivered: a fault, never marked
        # 3.230.C: the bounded climb (`explore_climb`; needs `held_on`). False
        # is off. `_climbs`: [x, y, t, crossed (None while queued)] per climb.
        self.climb_on = False
        self._climbs: list = []
        # 3.230.D: a held mark saved with the map. `held_sink(frame_id,
        # add=[(x, y)], drop=[zone ids], reach_m=...)` (the held disc's radius
        # for this body; `keep_held`'s keywords) keeps robot-made zones in the brain's
        # per-map store (`control/nogo_store.py` `keep_held`); None (and
        # `held_on` False) saves nothing. Saved zones come back as zones
        # (`set_zones`) on the next mission on that map; one the chassis
        # covers is dropped from the store.
        # `held_keep` (off) turns all of 3.230.D on, under `held_on`: off, a held
        # mark is 3.230.C's exactly (its disc, never saved).
        self.held_keep = False
        self.held_sink: Optional[Callable] = None
        self._held_saved: list = []        # (x, y) saved this mission
        self.held_saved = 0                # held marks saved (new zones)
        self.held_save_failed = 0
        self.held_zones_dropped = 0        # saved zones the chassis covered
        # held discs the last post was made from inside: (x, y, the robot's
        # distance then), so a move deeper into the shrunk disc posts again too
        self._nav_from_inside: list = []
        self._held_dropped: set = set()    # saved zones already dropped this mission
        self._held_covered: set = set()    # covered on the last tick: dropped on a second (bug pass)
        self._held_drop_retry_at = -math.inf
        self._drop_failed = False
        # 3.260.L: a lip the robot was refused at (`brain/lips.py`,
        # `explore_lip_marks`): False is off and nothing below runs.
        self.lips_on = False
        self.lip_events = 0                # refusals judged for a mark, and releases (each may post)
        self.lip_marks = 0                 # new lip hazards
        self.lip_none = 0                  # refusals with no edge remembered: nothing marked
        self.lip_aside_n = 0               # goals not sent into a mark
        self.lip_free_escapes = 0          # no-plan wedges not charged to MAX_ESCAPES
        self.lip_released = 0              # times every lip was dropped so the robot could go on
        self._lips_let_go = False          # the search's one release is spent
        self._lip_charged: list = []       # places charged for a goal with no plan while marks were up
        self._nav_lost = False             # the last post was not taken (kept only with lips on)
        self._home_lips = None             # the trip home: None, "fresh", "refused" or "released"
        self._nav_from_lips: list = []     # lips the last post was made from inside: (x, y, d, r)
        # The places a lip's disc must stay clear of (the runner's: the dock
        # and its staging point), read at each post.
        self.lip_clear_of: Optional[Callable] = None
        self._hazard_map = None
        self._nav_hazard_rev = None
        self._nav_told_at = -math.inf
        self._nav_hazard_warned = False
        self.hazard_nav_sends = 0
        # set_zones runs on MissionRunner's HTTP thread, the hazards' publish
        # on the tick's: both compose `zones` under this (bug pass).
        self._zones_lock = threading.Lock()
        self._floor_of = None          # 3.192: (this choice's masked map, its floor map)
        self._floor_grid = None        # 3.192: (key, floor cells, int8 grid), one per map
        self._no_way_out = False       # zone_no_way_out logged for this stretch
        # Review: called with the pose's frame_id when it is a saved map's and
        # not the one the zones were last asked for (MissionRunner loads them
        # from the brain's store), so a mission started before the pose was
        # usable still gets its zones.
        self.zone_source: Optional[Callable[[str], None]] = None
        self._zone_frame_asked: Optional[str] = None
        # 3.116.B: a find mission's own room labels (`find_room_labels`),
        # read for the room goal policy's types only -- never as the map's
        # `room_labels`, so 3.70 E3's room goals stay off. Called with this
        # tick's map; returns (the map the layer was cut on, the layer) --
        # goals are looked up on that map by metres -- or None.
        self.goal_labels = goal_labels
        if navigator is None:
            raise ValueError("the explore policy needs a Navigator (nav2's goals)")
        if sight_from not in SIGHT_FROM:
            raise ValueError(f"sight_from must be one of {SIGHT_FROM}; got {sight_from!r}")
        self.sight_from = sight_from
        if sight_from == "perception":
            # 3.80.O: the local VLM's located yes is a source of the arrival
            # bearing too (brain/arrival.py), timed by this clock.
            self.arrival = ArrivalCheck(clock=clock)
        # 3.80.O: the latest sighting came from the local VLM alone (perception
        # silent), and when its last located yes landed.
        self._sighted_by_local = False
        self._local_yes_at: Optional[float] = None
        self._tracking = False
        self._local_wait_since: Optional[float] = None
        self._sighting_memo: Optional[tuple] = None
        # 3.365: the camera's floor-contact geometry (`floor_eye.floor_camera_of`)
        # when `explore_floor_range` is on (MissionRunner sets it); None: off.
        self.floor_camera: Optional[dict] = None
        # 3.365: the sightings the floor contact ranged (it was the shorter
        # or the only range), one a tick as `_sighted`; `_pinned` prefers them.
        self._floor_sighted = collections.deque(maxlen=PIN_WINDOW)
        self._floor_ranged = False      # this tick's `_sighting_now` used the floor contact
        # 3.374.B: `arrival_low_target` on (MissionRunner sets it): close-in
        # holds on a frame that counts toward the streak and steps small
        # near the target (B4).
        self.low_target = False
        self._pan_memo: Optional[tuple] = None
        self._ticks = 0
        self._local_track_fn = local_track_fn   # the tier's `set_local_track`
        self.close_ins = 0             # 3.80.G: last-approach verbs executed
        self._close_in_refused = 0
        # 3.106: ticks in a row, at one place, in the band with the target in
        # sight, nothing to close in with, and still not found.
        self._in_sight_unfound = 0
        self._in_sight_at: Optional[tuple] = None     # where the run started
        self._in_sight_tick = -1                      # the last tick counted
        self._refusal_noted = False
        self._scene: dict = {}         # 3.80.G: this step's scene (sight_from perception)
        self.navigator = navigator
        self.clock = clock
        # 3.373.L: told when the frame's detections are read and when the
        # choice is made (the mission's record); None: nothing listens.
        self.reads = None
        self.goal_timeout_s = goal_timeout_s
        self.retry = retry or RetryBook()
        # 3.65 phase 2: None is the rule; a policy ranks the same candidates.
        self.goal_policy = goal_policy
        # 3.88 A: ask mode. None is off. Else each goal choice pauses on this
        # question until a person picks (or it times out to the rule's pick),
        # and every choice so made goes to `choice_sink` (brain/choice_log.py).
        self.ask = ask
        self.choice_sink = choice_sink
        self._asked: Optional[dict] = None   # the open choice's own pool, frozen
        self._ask_touched = False
        self._pended = False
        self.exhausted = False         # read by MissionRunner: ends `exhausted`
        # 3.70 E3: labelled rooms the robot's centre has been inside, by the
        # map's own room labels; and how often a room goal arrived without
        # that (twice and the room is given up, as a frontier is).
        self.rooms_entered: set = set()
        self._room_goals_reached: dict = {}
        # ...and how often one FAILED: a room nav2 keeps refusing is given up
        # after the retry limit, by name -- not attacked cell by cell.
        self._room_goals_failed: dict = {}
        # 3.96: where the robot has stood (map frame, kept once per TRAIL_M
        # square), read by a goal policy with room features (`rooms`). Begun
        # again when the pose's map_id changes: old points are in another frame.
        self._trail: list = []
        self._trail_keys: set = set()
        self._trail_map: Optional[str] = None
        # 3.70 E4/E5's report: every goal reached, as [x_m, y_m, kind].
        self.goals_reached: list = []
        self._last_map: Optional[dict] = None
        self._goal: Optional[dict] = None   # {"x_m","y_m","kind","sent_at"}
        self._last_sent: Optional[tuple] = None   # the last goal it sent, live or not (3.76)
        self._attempts = collections.deque(maxlen=4)   # goals it tried to send, answered or not
        self._blips = 0
        self._ros_silent_calls = 0          # 3.385.E G3: failed goal calls in a row with ROS silent
        self._ros_silent_last: Optional[tuple] = None    # (wall time, silence) of the last
        self._wall = time.monotonic         # the clock the server's silence is measured on
        self._pending: list = []
        self._approach: Optional[tuple] = None
        # Where the target was last seen, kept after it leaves view: the den
        # run saw the backpack, lost the approach to an escape, and spent the
        # rest of its half hour in the garage.
        self._last_seen: Optional[tuple] = None
        # Floor the camera has had a clear look at, as house-frame cell
        # centres -- not map indices, because a SLAM map grows and its
        # origin moves.
        self.seen: set = set()
        self._looked: list = []        # view-gap centres already visited
        self._backed_off: list = []    # targets a refused face has backed off from (3.69)
        self._nudged: list = []             # 3.172: where the robot stood at each nudge
        self._reverse_repeat = False        # 3.410: the REVERSE queued next is the one repeat
        self._reverse_refused = False       # 3.172: this escape's REVERSE was refused
        self.recall: list = []              # 3.172 F5: carried places of the target, best first
        self._recalled = False              # 3.70.M3: a recall was handed to this mission
        self._carried_map = False           # 3.205: the runner carried landmarks on this saved map
        self.resight = False                # 3.70.M3: searching the known map by sight
        self._seen_at: list = []            # 3.192.B: where it saw the target, not yet looked again (3.210)
        self._sighted = collections.deque(maxlen=SIGHTED_MAX)   # 3.213.B: sightings read, one a tick
        self._reseen = 0                    # 3.192.B: rounds of looking at them again
        self._left_out: list = []           # 3.210: places a round did not hand up; the next one's first
        self._carried: list = []            # 3.192.B: the recall's carried places (`recall_from`)
        self._refused_at: list = []         # 3.192.B: places whose identity the cloud refused
        self._recall_refused = 0            # refusals in a row of recall[0]
        self._recall_refused_at = None      # when that row began
        self._recall_refused_last = None    # its latest refusal
        self._aside_at: list = []           # 3.172.D: this choice's skips for a carried set-aside
        self._stood: set = set()            # 3.173.B: where the robot has stood, STOOD_M squares
        self._stood_in: set = set()         # Thermos 1: those once inside a small-room region
        self._small_tried: list = []        # 3.173.B: small-room goals sent
        self._small_at: Optional[float] = None
        self._small_refused: collections.Counter = collections.Counter()
        self._small_held = None             # 3.172.E: (pick, info, first held refusal's time)
        self._small_none_on = None          # review: the map a cut last found nothing on
        self._small_error_logged = False
        self._small_off_logged = False      # 3.325: said once, `small_room_m`
        self._glimpse_backoffs: list = []   # where the robot stood when a glimpse did
        self._glimpse_spent: list = []      # where a glimpse's turns were given up (3.80.O)
        # Frontier goals already reached, with how often. A frontier still
        # there after the robot has stood at it TWICE cannot be cleared from
        # there -- the unknown under a table, behind a sofa -- and
        # nearest-first would send it straight back (the first house run made
        # 50 goals at 0.36 m apiece). Once is not enough to give up: a
        # doorway is still a frontier the first time it is reached, and
        # dropping it then cut a later run off from the den.
        self._reached: list = []
        self._view_goals: list = []    # where view goals have stood the robot
        # 3.180.A: each view goal's spot and the bearing the camera faced from
        # it (to the gap's `face`, else its centre), and how many view goals
        # stood at a spot already used (for another direction).
        self._view_looks: list = []    # [(x_m, y_m, bearing_deg, target_x_m, target_y_m)]
        self.view_reuses = 0
        # 3.31's furnished-home runs: wedged between a sofa and a coffee
        # table, every goal aborted, the places were set aside one by one,
        # and the search ended (`searched`, now `exhausted`) with the robot
        # simply stuck.
        self.escapes = 0
        # Escapes charged to the boxed-in budget (MAX_ESCAPES). A back-out
        # after a stall cut is not (3.83 review): under the dining table
        # three of them would have ended the search `exhausted` while boxed in.
        self.escapes_charged = 0
        self._wedged: list = []        # goals that failed without the robot moving
        # 3.260.F/G: [(x, y, from or None, end or None)] pressed, not yet set aside
        self._edge_presses: list = []
        self.seen_res: Optional[float] = None
        self._seen_lattice: Optional[tuple] = None   # the first map's origin (3.76 L2)
        self.goals_sent = 0
        self.sent = collections.deque(maxlen=SENT_IDS_KEPT)   # [(n, goal_id or None, kind)]
        # 3.77: a goal choice's wall time, from the start of `_next_frontier`
        # to its decision -- before the navigator is asked or an escape move
        # runs. Logged as `choice_ms` on the goal it sends, and every
        # choice's (sent, waiting, boxed or exhausted) kept for
        # `choice_stats()`.
        self._choice_t0: Optional[float] = None
        self._choice_ms: Optional[float] = None
        self.choice_times_ms: collections.deque = collections.deque(maxlen=CHOICE_TIMES_KEPT)
        self.goals_failed = 0
        self.last_event = ""
        # 3.105.B: the robot server's reason for refusing the last goal sent
        # (`nav2_starting`, ...), None once one is taken; the twin shows a
        # mission held on nav2's start by it.
        self.goal_refused: Optional[str] = None
        # 3.45: every goal, its end and every escape or pan, as structured
        # records -- logged at INFO as `explore {json}` and kept here. 3.44's
        # live runs could not say whether an escape ran, or what explore
        # chose before a stall, because nothing reached the brain's log.
        self.events: list = []

    def _event(self, name: str, pose: Optional[dict] = None, **fields) -> None:
        pose = pose if pose is not None else self._pose()
        rec = {"event": name, "t": round(self.clock(), 2), **fields}
        if pose.get("usable"):
            rec["pose"] = [round(pose["x_m"], 2), round(pose["y_m"], 2),
                           round(pose["heading_deg"], 1)]
        self.events.append(rec)
        del self.events[:-MAX_EVENTS]
        logger.info("explore %s", json.dumps(rec, default=str))

    # ---------- one step ----------

    def step(self) -> StepResult:
        frame = self.robot.get_camera_frame()
        scene = self._review_scene(self.vision_fn(frame), frame)
        action, executed, detail = self._choose(frame, scene)
        if self.reads is not None:
            self.reads.chosen()
        self._update_track()
        result = StepResult(step=len(self.history), frame=frame, scene=scene,
                            action=action, executed=executed, detail=detail)
        # A GOAL (or the final STOP) is a decision and spends the step
        # budget; waiting on nav2 and the camera pans after an arrival do
        # not -- the first house run spent 150 of its 200 steps on pans.
        if action in ("GOAL", "STOP"):
            self.history.append(result)
        pose = self._pose()
        if pose.get("usable"):
            frame["pose"] = {k: pose[k] for k in ("x_m", "y_m", "heading_deg", "map_id")}
            self._note_room(pose)
        self.memory.record_observation(result.step, frame, scene)
        room = frame.get("room", "unknown")
        self.memory.mark_room_searched(room)
        if action != "WAIT":
            self.memory.record_action(result.step, room, action, executed)
        return result

    def _choose(self, frame: dict, scene: dict):
        # 3.88 A: an open question survives a tick that does not come back to
        # the goal choice only if that tick was idle: it waited, ran nothing
        # queued and left nothing queued, and saw no target. Otherwise the
        # choice is over and the pause ends there.
        self._ask_touched = self._pended = False
        out = self._choose_tick(frame, scene)
        if (self._asked is not None and not self._ask_touched
                and (out[0] != "WAIT" or self._pended or self._pending
                     or self._sighting(frame) is not None)):
            # (A plain wait elsewhere leaves the question and its ids
            # standing: review rounds 1, 4 and 5.)
            self._withdraw_ask(f"superseded: {out[2]}")
        return out

    def _choose_tick(self, frame: dict, scene: dict):
        self._ticks += 1
        now = self.clock()
        # 3.80.G: the tiers' scene, for sightings read from their perception
        # (set first: the found tick's `_update_track` reads it, review).
        self._scene = scene
        if self.sight_from == "perception" and located_local_bearing(scene) is not None:
            # 3.80.O review: a located yes counts as seen even on a tick an
            # escape or a goal keeps from reading it as a sighting.
            self._sighted_by_local = True
            self._local_yes_at = now
        if self.memory.is_complete():
            try:
                self._cancel()
            except Preempted:
                pass        # 3.76: found is found; a goal that is not ours is not ours to end
            return "STOP", True, "target found"
        self._note_seen()
        if self.drops is not None:
            self._update_drops(now)
        if self.hazards is not None:
            self._update_hazards(frame, now)
        if self.stairs is not None:
            held = self._stairs_hold(now, frame)
            if held is not None:
                return held
        # 3.70 E3: the room it stands in counts as entered BEFORE it chooses,
        # or its first room goal would be the room it is already in.
        pose = self._pose()
        # 3.260.H: where a held place's one retry is judged from (read live,
        # as EDGE_PRESS_S is; nothing held, nothing reads it).
        self.retry.wall_retry_m = WALL_RETRY_FROM_M
        self.retry.here = (pose["x_m"], pose["y_m"]) if pose.get("usable") else None
        if pose.get("usable"):
            self._note_room(pose)
            self._stood.add((round(pose["x_m"] / STOOD_M), round(pose["y_m"] / STOOD_M)))
            # 3.80.O: a place where a glimpse's turns were given up stays given
            # up only while the robot is still there (review).
            self._glimpse_spent = [
                (bx, by) for bx, by in self._glimpse_spent
                if math.hypot(pose["x_m"] - bx, pose["y_m"] - by) < APPROACH_MOVED_M]

        state = self._goal_state()
        ended = None
        if self._goal is not None and state == "unreadable":
            self._goal["gap"] = True        # 3.83: an outage is not a stall
        if self._goal is not None:
            if state == "canceled":
                # 3.288.G: not this mission's cancel (`_cancel()` forgets the
                # goal first): another hand's. A person's raises from here,
                # the goal set aside unjudged; anything else is judged below.
                self._ask_who_canceled(now)
            if state in TERMINAL_STATES or state is None:
                self._goal_ended(state or "lost", now)
                ended = self.last_event
            elif state != "unreadable" and (self._vetoed_stall(pose, now)
                                            or self._held_stall(pose, now)
                                            or self._felt_stall()
                                            or self._stalled(pose, now)):
                self._goal_ended("stalled", now)
                try:
                    self.navigator.cancel_goal()
                except Exception:  # noqa: BLE001 -- best effort, as for a timeout
                    logger.warning("goal cancel failed", exc_info=True)
            elif state != "unreadable" and now - self._goal["sent_at"] > self.goal_timeout_s:
                # (3.76: not while the bridge is unreadable -- an outage is
                # not the place's failure.)
                # Record the failure first (it reads the goal), then cancel.
                self._goal_ended("timeout", now)
                try:
                    self.navigator.cancel_goal()
                except Exception:  # noqa: BLE001 -- best effort, as in _cancel()
                    logger.warning("goal cancel failed", exc_info=True)

        # 3.69 A: the target glimpsed on a pan cannot be approached (a
        # panned bearing is not a body bearing), so turn the BODY to where
        # it was and look again centred; the next frame decides.
        # Never over an escape still queued: a wedged robot backs out first.
        escaping = any(p == "REVERSE" or (isinstance(p, tuple) and p[0] in ("OPEN", "CREEP", "CLIMB"))
                       for p in self._pending)
        self._note_refusal(scene)
        glimpse = self._glimpse(frame) if self._goal is None and not escaping else None
        if glimpse is not None:
            self._pending = ["LOOK_CENTER", ("FACE", glimpse, 90, False, "glimpse")]
            self._event("glimpse", toward=[round(glimpse[0], 2), round(glimpse[1], 2)])

        if (glimpse is None and self._goal is None and self.sight_from == "perception"
                and located_local_bearing(scene) is not None
                and self._pending and all(p in LOOK_AROUND for p in self._pending)
                and abs(self._pan()) <= 1.0
                and self._sighting(frame) is not None):
            # 3.80.O amendment 1: the local VLM's yes lands on one frame only
            # (perception's sighting is there on every frame); a look-around
            # queued after a goal must not spend it. Acted on now -- only when
            # it is a sighting this frame (review: else both were lost).
            self._pending = []
        # A look queued after an arrival goes first: no goal is live then.
        if self._pending and self._goal is None:
            return self._do_pending()

        sighting = self._sighting(frame)
        if sighting is not None:
            tx, ty = self._pinned(sighting)
            self._last_seen = (tx, ty)
            self._note_seen_at(tx, ty)
            moved = (self._approach is None
                     or math.hypot(tx - self._approach[0], ty - self._approach[1]) > APPROACH_MOVED_M)
            if moved and self._keeps_approach(tx, ty):
                # 3.213.B: the live approach is better supported; wait on it
                # (below) as for a sighting that has not moved. Kept as seen.
                moved = False
            if (moved and self.retry.available(tx, ty, now, approach=True)
                    and not self.retry.is_lip_aside(tx, ty)):       # 3.260.L
                return self._send_approach(tx, ty, now, scene)
            if (self._goal is None and self._at_target(tx, ty)
                    and self.retry.available(tx, ty, now, approach=True)):
                # 3.80.G: here already, and still in sight -- close in.
                closed = self._close_in(scene, (tx, ty))
                if closed is not None:
                    return closed
                # 3.106: nothing closes in (the frame's sightings) and it is
                # still not found -- in the simulator, a target whose centre
                # something hides from the found rule (house train:1395, a
                # table leg). Faced first (below), then at CLOSE_IN_REFUSED
                # such ticks a failure and a back-off, as close-in does: a
                # WAIT passes no simulated time, so nothing else ended it.
                # Ticks in a row at one place: any tick between (a queued
                # look, a missed frame, a goal, close-in acting) starts it
                # again. Not on the tick found is recorded (after this, from
                # this scene: `MissionMemory.record_observation`).
                if not any(self.memory.names_target(o)
                           for o in scene.get("important_objects") or ()):
                    here = (self._in_sight_at is not None and math.hypot(
                        tx - self._in_sight_at[0], ty - self._in_sight_at[1]) <= APPROACH_MOVED_M)
                    if here and self._in_sight_tick == self._ticks - 1:
                        self._in_sight_unfound += 1
                    else:                                 # anchored where the run starts
                        self._in_sight_unfound, self._in_sight_at = 1, (tx, ty)
                    self._in_sight_tick = self._ticks
                    if self._in_sight_unfound >= CLOSE_IN_REFUSED:
                        self._give_up_sighting(tx, ty, now)
                        return self._do_pending()

        if self._goal is not None:
            return "WAIT", True, f"nav2 {state}: {self._goal['kind']}"
        waiting = (sighting is None and self.sight_from == "perception"
                   and self._local_yes_recent(now))
        if not waiting:
            self._local_wait_since = None   # the cap runs a stretch at a time
        if waiting and self._local_wait_ok(now):
            # Capped near the target too (review): a ranged sighting each
            # answer restarts the stretch, so only an unranged park runs out.
            # 3.80.O: closing in on the local VLM's box, which lands about
            # once a second: the frames between its answers wait for the next
            # one rather than read "here and not seeing it".
            return "WAIT", True, "closing in: waiting for the local tier's next answer"

        remembered = self._back_to_sighting(now)
        if remembered is None:
            remembered = self._recall_goal(now)
        if remembered is not None:
            action, executed, detail = remembered
        else:
            action, executed, detail = self._next_frontier(now)
        if ended:
            detail = f"{ended}; {detail}"
        return action, executed, detail

    # ---------- goals ----------

    def _goal_state(self) -> Optional[str]:
        if self._goal is None:
            return None
        try:
            reply = self.navigator.get_goal() or {}
            g = reply.get("goal") or {}
        except Exception as exc:  # noqa: BLE001 -- judged by _bridge_blip
            self._bridge_blip(exc)
            return "unreadable"
        self._blips = 0
        self._ros_silent_calls = 0
        self._ros_silent_last = None
        # 3.245: the robot server's word that its safety is refusing nav2's
        # twists right now (absent when it is not, or from an older server).
        vetoed = reply.get("vetoed")
        self._goal["vetoed"] = vetoed if isinstance(vetoed, dict) else None
        # 3.230.C: and its word that the wheels are driven and held.
        held = reply.get("held")
        self._goal["held"] = held if isinstance(held, dict) else None
        self._note_edge_press(self._goal["vetoed"])
        # 3.76 round 7: a goal with no house position (RosWorld's
        # `unanchored`) is never the mission's own -- its goals are sent on
        # an anchored session whose anchor never changes -- so it is treated
        # as any goal that is not ours (E9). `_is_own` is False without x_m.
        if g.get("state") and not self._is_own(g):
            # 3.76: a goal someone else set (a tap on the map) replaced the
            # mission's -- live, or already finished between polls. It used
            # to be taken for the mission's own: waited on, then recorded as
            # the mission's place reached or failed.
            # 3.288.G (review): forgotten first, as `_cancel()` does -- kept,
            # every resume after the person's pause read the same goal again
            # and paused again, for good.
            self._set_aside_for_person("replaced", self.clock())
            raise Preempted(f"a nav2 goal set by someone else replaced the mission's "
                            f"({g.get('x_m')}, {g.get('y_m')})")
        return g.get("state")

    def _bridge_blip(self, exc: Exception) -> None:
        """3.76: a goal call that failed TRANSIENTLY -- the transport, a 5xx
        (the robot server's 503 `ros_unavailable`) -- is a wait, as a map
        outage is; one failed read used to end the whole search `failed`.
        Anything else (a 401, a bug), or more than BRIDGE_BLIPS_MAX in a
        row, still raises: a goal route that never answers is not a search."""
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
        # 3.82: the robot server says, in a header, whether its bridge's
        # error can pass; else world/bridge_faults.py's one rule decides.
        fault = fault_from_headers(getattr(response, "headers", None))
        if fault is not None and not fault["retryable"]:
            # Named as the setup fault it is, not as the robot server's 503.
            raise _setup_fault("a goal call",
                               {**fault, "detail": response_detail(response)}) from exc
        # 3.385.E G3: the robot server's own word that ROS is dead ends the
        # search on the second such failure of one outage (_ros_silent). A
        # failure the robot server did not answer -- no response (the
        # brain's client timed out), or one without its fault headers (a 502
        # or 504 from ngrok or a proxy) -- says nothing about ROS: the count
        # is left as it is (second and third reviews).
        if fault is not None:
            self._ros_silent(ros_silent_from_headers(getattr(response, "headers", None)),
                             "a goal call", response_detail(response) or exc)
        transient = (isinstance(exc, (httpx.TransportError, ConnectionError, TimeoutError))
                     or (status is not None and status >= 500))
        self._blips += 1
        if not transient or self._blips > BRIDGE_BLIPS_MAX:
            raise exc
        logger.warning("goal call failed (%d in a row), waiting: %s", self._blips, exc)

    def _ros_silent(self, silent, what: str, detail) -> None:
        """3.385.E G3: one rule for a failed goal read and a refused goal.
        `silent` is the robot server's seconds of actuator silence, which it
        sends only beside an outage of its bridge (never a hold, a stuck
        nav2 or a setup fault). At least ROS_DOWN_END_S on ROS_DOWN_CALLS
        failed calls of one unbroken outage raises RosDown, as a refused
        `/action` ends a mission (3.24 G3); calls with no answer from the
        robot server are skipped (never passed here); anything less is
        counted and waited on (3.76). One unbroken outage: a later silence
        covers the earlier one plus the wall time between them, less
        ROS_DOWN_TOLERANCE_S, or the count starts again at 1. A ROS that
        comes back after it died still ended the mission: G3."""
        try:
            silent = float(silent) if silent is not None else None
        except (TypeError, ValueError):
            silent = None
        if silent is None or silent < ROS_DOWN_END_S:
            self._ros_silent_calls = 0
            self._ros_silent_last = None
            return
        now = self._wall()
        last = self._ros_silent_last
        same = (last is not None
                and silent >= last[1] + (now - last[0]) - ROS_DOWN_TOLERANCE_S)
        self._ros_silent_calls = self._ros_silent_calls + 1 if same else 1
        self._ros_silent_last = (now, silent)
        if self._ros_silent_calls >= ROS_DOWN_CALLS:
            raise RosDown(silent, what, detail)
        logger.warning("goal call failed with ROS silent for %.2f s (%d of %d), waiting",
                       silent, self._ros_silent_calls, ROS_DOWN_CALLS)

    def _is_own(self, g: dict, own: Optional[tuple] = None) -> bool:
        """Is this live goal the mission's own -- the one it holds, or any it
        recently tried to send? Read back through the SLAM anchor a goal
        comes back a little moved (`OWN_GOAL_TOLERANCE_M`)."""
        if g.get("x_m") is None or g.get("y_m") is None:
            return False
        mine = list(self._attempts)
        if own is not None:
            mine.append(own)
        if self._goal is not None:
            mine.append((self._goal["x_m"], self._goal["y_m"]))
        if self._last_sent is not None:
            mine.append(self._last_sent)
        return any(math.hypot(g["x_m"] - x, g["y_m"] - y) < OWN_GOAL_TOLERANCE_M for x, y in mine)

    def _send(self, x_m: float, y_m: float, kind: str, now: float, **info):
        if getattr(self, "lips_on", False) and kind != "leave_zone" and self._in_lip(x_m, y_m):
            # 3.260.L: refused, not moved (the nearest side that reads free is
            # the stairwell), and never charged: held aside until no mark covers it.
            self._lip_hold(x_m, y_m, x_m, y_m)
            self.lip_aside_n += 1
            self.last_event = f"goal not sent ({kind}): inside a lip mark"
            self._event("goal_at_lip", kind=kind, goal=[round(x_m, 2), round(y_m, 2)])
            return "WAIT", False, self.last_event
        if getattr(self, "zones", None) and kind != "leave_zone":   # (a bare agent has none)
            moved = self._out_of_zones(x_m, y_m)
            if moved is None:
                # 3.161 D3: no goal into a zone, whatever chose it (an approach,
                # a recall, a room goal). The place counts as failed, so it is
                # not offered again at once.
                z = nogo.zone_at(self.zones, x_m, y_m, self.zone_grow_m)
                hazard = z is not None and _is_hazard(z)
                if hazard:
                    self.hazard_refusals += 1        # 3.231.C1: apart from a person's (review)
                else:
                    self.zone_refusals += 1
                self.retry.fail(x_m, y_m, now)
                self.last_event = (f"goal not sent ({kind}): "
                                   f"{'beside a hazard' if hazard else 'inside a no-go zone'}")
                self._event("goal_at_hazard" if hazard else "goal_in_zone", kind=kind,
                            goal=[round(x_m, 2), round(y_m, 2)])
                return "WAIT", False, self.last_event
            if moved != (x_m, y_m):
                info["moved_from_zone"] = [round(x_m, 2), round(y_m, 2)]
                x_m, y_m = moved
        if getattr(self, "_felt_goals", None) and kind != "leave_zone":
            mark = self._through_felt(x_m, y_m, now)
            if mark is not None:
                # 3.263: the goal that ended felt, again, straight across the
                # fresh mark: not sent. A failure of the place (the retry book
                # bounds it) -- but never the one that drops it (review): one
                # failure short of the limit the place only cools again,
                # uncharged, until the mark is no longer fresh. nav2 and the
                # reach plan around the mark for any other goal.
                self.felt_resends_refused += 1
                if self._felt_charge_ok(x_m, y_m):
                    self.retry.fail(x_m, y_m, now, known=self._known_at)
                else:
                    self._felt_cool(x_m, y_m, now)
                self.last_event = f"goal not sent ({kind}): straight across a fresh felt obstacle"
                self._event("goal_through_felt", kind=kind, goal=[round(x_m, 2), round(y_m, 2)],
                            mark=[round(mark[0], 3), round(mark[1], 3)])
                return "WAIT", False, self.last_event
        if self._choice_t0 is not None:
            info["choice_ms"] = self._decided()
        if self._aside_at:
            info["set_aside_at"] = self._aside_at[:SET_ASIDE_LOGGED]
        # 3.76: remembered BEFORE the call. A send whose answer is lost (a
        # read timeout after the bridge took the goal) leaves that goal
        # driving; it is still the mission's own, never "someone else's".
        held = list(self._attempts)
        self._attempts.append((x_m, y_m))
        self.goal_refused = None           # 3.105.B (review): only this send's refusal is kept
        try:
            reply = self.navigator.set_goal(x_m, y_m) or {}
        except Preempted:
            raise
        except Exception as exc:  # noqa: BLE001 -- judged by _bridge_blip
            if getattr(exc, "never_sent", False):
                # 3.208: refused before it left the brain (the runner's link
                # gate): not an attempt, so no goal there is the mission's,
                # and not a bridge blip either -- the runner budgets it.
                self._attempts.clear()
                self._attempts.extend(held)       # as it was, an evicted one kept
                raise
            # Recorded before it is judged (3.385.E review): a call that
            # ends the mission is still in the mission's record.
            self.last_event = f"goal not sent: {exc}"
            self._event("goal_refused", kind=kind, goal=[round(x_m, 2), round(y_m, 2)],
                        reason=f"error: {exc}"[:120])
            self._bridge_blip(exc)
            return "WAIT", False, self.last_event
        if not reply.get("accepted"):
            # Refused before nav2 saw it -- most often authority still held by
            # this mission's own last verb (it lapses on silence). Not a
            # failure of the place: wait and ask again.
            self.last_event = f"goal refused: {reply.get('reason')}"
            self.goal_refused = reply.get("reason")
            self._event("goal_refused", kind=kind, goal=[round(x_m, 2), round(y_m, 2)],
                        reason=reply.get("reason"))
            if reply.get("reason") == "no_go_zone":
                # 3.161 review: defensive -- the robot server refuses only a
                # person's goal for a zone (D5) today; were it to refuse this
                # mission's, the place counts as failed, or it is chosen again.
                self.retry.fail(x_m, y_m, now)
            if reply.get("reason") == NAV2_STUCK:
                # 3.105.B: no place failed and no wait mends it: the mission ends.
                raise Nav2Stuck(reply.get("detail") or "nav2 never became active")
            if reply.get("retryable") is False:
                # 3.82: the robot server says no wait mends it -- its bridge
                # refused the goal for how the two are set up (a 401 for a
                # mismatched secret). Waited on, the robot sat still for the
                # whole time limit.
                raise _setup_fault("the goal", reply)
            # 3.385.E G3: refused while ROS is down by the robot server's own
            # pulse: the same rule as a goal read (any other refusal resets it).
            self._ros_silent(reply.get("ros_silent_s"), "the goal", reply.get("detail"))
            return "WAIT", False, self.last_event
        pose = self._pose()
        self._blips = 0
        self._ros_silent_calls = 0
        self._ros_silent_last = None
        self._last_sent = (x_m, y_m)
        self._goal = {"x_m": x_m, "y_m": y_m, "kind": kind, "sent_at": now,
                      "from": (pose["x_m"], pose["y_m"]) if pose.get("usable") else None}
        if getattr(self, "felt", None) is not None:
            self.felt.reset()              # 3.263: each goal's window is its own
        # The robot drives off: refusals counted before belong to where it
        # was (3.76 K3: a target reached by a frontier goal began at the
        # last one's count). Not by the target's estimate, which can flip.
        self._close_in_refused = 0
        self._reset_in_sight()             # 3.106: as close-in's (a goal tick is never counted)
        # 3.136.G: the bridge names the goal it gave nav2 (an older bridge
        # does not: None). Numbered, and appended before the count rises, so
        # a reader on another thread takes entries by number, never by count.
        self.sent.append((self.goals_sent + 1, reply.get("goal_id"), kind))
        self.goals_sent += 1
        if kind in EDGE_KINDS and self.retry.failures_near(x_m, y_m) >= self.retry.limit:
            # 3.260.H: a place at the retry limit, sent: only a held place's
            # one retry should be (`wall_retry`); the sweeps count the rest.
            info["at_limit"] = True
            if self.retry.spend_hold(x_m, y_m):
                info["wall_retry"] = True
        self.last_event = f"goal sent ({kind}) to ({x_m:.2f}, {y_m:.2f})"
        self._event("goal_sent", kind=kind, goal=[round(x_m, 2), round(y_m, 2)], **info)
        return "GOAL", True, self.last_event

    def _out_of_zones(self, x_m: float, y_m: float) -> Optional[tuple]:
        """3.161 D3: the goal itself when it is clear of every zone grown by
        the robot's half-width; else the nearest point just outside the one
        it is in, if that point is clear of every zone; else None."""
        grow = self.zone_grow_m
        z = nogo.zone_at(self.zones, x_m, y_m, grow)
        if z is None:
            return (x_m, y_m)
        out = grow + 0.05
        # The four ways out of the rectangle grown by `out`, nearest first.
        ways = sorted([(x_m - (z["x0"] - out), (z["x0"] - out, y_m)),
                       ((z["x1"] + out) - x_m, (z["x1"] + out, y_m)),
                       (y_m - (z["y0"] - out), (x_m, z["y0"] - out)),
                       ((z["y1"] + out) - y_m, (x_m, z["y1"] + out))])
        # The map WITHOUT the zones (review 2): the point has passed the grown
        # zone check; the mask's own band would refuse a third of them.
        m = self._masked[4] if self._masked is not None else None
        for _, (px, py) in ways:
            if nogo.zone_at(self.zones, px, py, grow) is None and self._free_at(m, px, py):
                return (round(px, 3), round(py, 3))
        return None

    @staticmethod
    def _free_at(m: Optional[dict], x_m: float, y_m: float) -> bool:
        """Review: a moved goal must land on mapped floor (the last map
        explore chose on); with no map yet there is nothing to check."""
        if not m or not m.get("usable") or not m.get("resolution_m"):
            return True
        res = m["resolution_m"]
        i = int(math.floor((x_m - m["origin_x_m"]) / res))
        j = int(math.floor((y_m - m["origin_y_m"]) / res))
        if not (0 <= i < m["width"] and 0 <= j < m["height"]):
            return False
        return m["cells"][j * m["width"] + i] == CELL_FREE

    def set_zones(self, zones) -> None:
        """3.161: the zones for the map the robot is on (house frame). With
        hazards on (3.231.C1), the live hazards' zones ride beside them."""
        with self._zones_lock:
            self._user_zones = list(zones or ())
            self._compose_zones()

    def _compose_zones(self) -> None:
        """A person's zones and the tick thread's last copy of the hazards'
        (the runner's thread never touches the list itself, review); under
        `_zones_lock`."""
        self.zones = self._user_zones + list(self._hazard_zones)
        self._zones_rev += 1
        self._masked = None

    def _update_hazards(self, frame: dict, now: float) -> None:
        """3.231.C1 / 3.237: feed the hazard list from this tick's sources
        and, when its set changed (a hazard added or expired), put its zones
        beside the person's. Steers only: nothing here moves the robot, and
        a reading that cannot be used marks nothing this tick (review)."""
        new = []
        stairs_seen = []
        pose = self._pose()
        if pose.get("usable") and pose.get("map_id") != self._hazard_map:
            # 3.239: a new map (a new SLAM session): the old points lie in
            # another frame, so the list starts again.
            if self._hazard_map is not None:
                old_list = self.hazards
                self.hazards = hazards_mod.HazardList(
                    ttl_s=old_list.ttl_s, half_m=old_list.half_m,
                    merge_m=old_list.merge_m, cap=old_list.cap)
                self.hazards.added = dict(old_list.added)     # the report's counts carry on
                self.hazards.added_labels = dict(old_list.added_labels)
                for k in ("sightings", "joined", "shrunk"):
                    setattr(self.hazards, k, getattr(old_list, k))
                self.hazards.rev = old_list.rev + 1           # the set changed: zones and nav2 follow
                self._event("hazards_reset", map_id=pose.get("map_id"), dropped=len(old_list))
                if self.stairs is not None:
                    self.stairs.reset()                       # 3.244 (review): same frame rule
                # 3.230.D (bug pass): what was saved, dropped or covered lay in
                # the old frame; the new map starts its own.
                self._held_saved, self._held_dropped, self._held_covered = [], set(), set()
                self._nav_from_inside = []
            self._hazard_map = pose.get("map_id")
        if pose.get("usable"):
            try:
                body = _chassis(pose["x_m"], pose["y_m"], pose["heading_deg"],
                                self.body.footprint)
                # 3.252: what the chassis now covers was not there to hit.
                swept = self.hazards.drop_where(
                    lambda hx, hy, src: (src is None or src in SWEPT_SOURCES)
                    and self._under_body(hx, hy, body))
                if swept:
                    self.hazards_swept += len(swept)
                    self._event("hazards_swept", ids=swept[:16], n=len(swept))
                want_stairs = self.stairs is not None
                if "camera" in self.hazard_sources or want_stairs:
                    # The target is never its own hazard (review: a find for
                    # slippers would wall off what it came for). 3.358.B: by
                    # its noun, so "blue running shoes" leaves out "shoe".
                    target = (self.memory.target_object or "").strip().lower()
                    classes = (hazards_mod.classes_for_target(self.hazard_classes, target)
                               if "camera" in self.hazard_sources else [])
                    # 3.244: the stairs prompts ride in the same call.
                    stairs_cls = hazards_mod.classes_for_target(self.stairs_classes, target)
                    seen = frame
                    if self.hazard_eye is not None:
                        # 3.239: a real camera -- YOLOE's boxes, floor-placed;
                        # [] whenever the eye cannot answer (never raises).
                        seen = {"detections": self.hazard_eye.detections(
                            frame, classes + (stairs_cls if want_stairs else []))}
                    elif "detections" not in frame and not self._hazard_blind:
                        # Bug pass: a frame with no detections (3.227's
                        # perception frames) feeds no camera hazard; said once.
                        self._hazard_blind = True
                        self._event("hazard_camera_blind", sight_from=self.sight_from)
                    pan = self._pan()
                    band = self._grid().get("floor") if "camera" in self.hazard_sources else None
                    if isinstance(band, dict) and seen.get("detections"):
                        # 3.358.B: the OAK-D's depth ranges a detection where
                        # it reaches and agrees with the cast.
                        seen = {**seen, "detections": hazards_mod.depth_ranged(
                            seen["detections"], band, pan, height_m=self._cast_height_m())}
                    for s in hazards_mod.detection_sightings(seen, pose, pan, classes,
                                                             height_m=self._cast_height_m()):
                        x, y, label = s["x"], s["y"], s["label"]
                        if self._under_body(x, y, body):
                            self.hazards_inside += 1
                            continue
                        if s["range_from"] == "depth":
                            self.hazards_depth_ranged += 1
                        if self.hazards.add_sighting(s, now, "camera"):
                            new.append(("camera", label, x, y))
                    if want_stairs:
                        stairs_dets = [d for d in seen.get("detections") or ()
                                       if isinstance(d, dict) and d.get("label") in stairs_cls]
                        stairs_seen = self.stairs.observe(stairs_dets, pose, self._pan(),
                                                          now, self.hazards)
                if "floor_band" in self.hazard_sources:
                    band = self._grid().get("floor")
                    # A hinted scan: the band reaches 1.5 m, and the hint's
                    # exact cast never overstates a range (review).
                    scan = (self.robot.get_scan(max_range_m=hazards_mod.SCAN_HINT_M)
                            if band else None)
                    for x, y in hazards_mod.band_points(band, scan, pose,
                                                        self.body.lidar.x_m):
                        if self._under_body(x, y, body):
                            self.hazards_inside += 1
                            continue
                        if self.hazards.add(x, y, now, "floor_band", confirm=True):
                            new.append(("floor_band", "", x, y))
                # 3.358.B: a camera hazard whose zone would reach the chassis
                # is cut to clear it (the robot stands there touching
                # nothing); after the sightings, so the zones given out this
                # tick are the cut ones (review). Counted, not logged.
                self.hazards.clear_of(lambda hx, hy: _point_gap((hx, hy), body))
            except Exception as exc:  # noqa: BLE001 -- steering only: no mark this tick
                if not self._hazard_failed:
                    self._hazard_failed = True
                    logger.warning("hazards: a reading could not be used (%s); none marked", exc)
                    self._event("hazard_error", reason=str(exc)[:120])
        for source, label, x, y in new:
            self._event("hazard", source=source, label=label, x_m=round(x, 3), y_m=round(y, 3))
        # 3.244: outside the try above, so a Preempted from the cancel is not
        # read as a sensor reading that could not be used.
        for kind, strip in stairs_seen:
            self._stairs_seen(kind, strip, frame, now)
        if pose.get("usable"):
            self._drop_covered_held(pose, now)
        self._publish_hazards(now, pose)

    def _publish_hazards(self, now: float, pose: Optional[dict] = None) -> None:
        """The hazard list's zones beside the person's when its set changed,
        and nav2 told on a change or every NAV_RESEND_S (3.239). Each tick's
        `_update_hazards` ends here, and (3.263) a felt mark runs it at once.
        3.230.D: and again once the robot has left a held disc the last post
        was made from inside (the robot server drew it shrunk to its core)."""
        # Expiry also changes the set, with or without a pose (review).
        zones = self.hazards.zones(now)
        if self.hazards.rev != self._hazard_rev:
            self._hazard_rev = self.hazards.rev
            with self._zones_lock:           # a person's zones as they are now (bug pass)
                self._hazard_zones = zones
                self._compose_zones()
            if self.retry.lip_aside:         # 3.260.L: held only while a mark covers the goal
                self.retry.lip_aside = [p for p in self.retry.lip_aside if self._in_lip(p[2], p[3])]
        # Out of a disc posted from inside, or (review) deeper into it than
        # half the server's clearance: the disc it drew no longer fits.
        left = bool(self._nav_from_inside) and pose is not None and pose.get("usable") and any(
            (d := math.hypot(pose["x_m"] - x, pose["y_m"] - y)) > self._held_r_m()
            or d < d0 - hazards_mod.HELD_INSIDE_CLEAR_M / 2.0 for x, y, d0 in self._nav_from_inside)
        if not left and self._nav_from_lips and pose is not None and pose.get("usable"):
            left = any((d := math.hypot(pose["x_m"] - x, pose["y_m"] - y)) > r       # 3.260.L
                       or d < d0 - hazards_mod.HELD_INSIDE_CLEAR_M / 2.0
                       for x, y, d0, r in self._nav_from_lips)
        if (self._nav_hazard_rev != self.hazards.rev or left
                or (self._nav_lost and now - self._nav_told_at >= lips_mod.REPOST_S)   # 3.260.L
                or (len(self.hazards) and now - self._nav_told_at >= hazards_mod.NAV_RESEND_S)):
            # Also again every NAV_RESEND_S while any live (review): a hazard
            # seen again lives on here but nav2 holds its first post's
            # expiry, and a disc held back over the robot is drawn once the
            # robot has moved off it.
            self._tell_nav(now, pose)

    @staticmethod
    def _under_body(x: float, y: float, body: tuple) -> bool:
        """3.252: (x, y) lies more than SELF_INSET_M inside the outline."""
        return _point_gap((x, y), body) < -SELF_INSET_M

    def _cast_height_m(self) -> float:
        """3.358.B: the pan-tilt lens over the floor, for a cast's range
        error: the floor camera's (3.365) when given, else the Rover's."""
        cam = self.floor_camera
        return float(cam["height_m"]) if cam else hazards_mod.CAST_HEIGHT_M

    def _update_drops(self, now: float) -> None:
        """3.249: the depth camera's drop evidence, confirmed from a second
        spot, as hazards (source "drop", `DROP_TTL_S`) that explore and nav2
        then keep out of, by 3.239's path (`_update_hazards`, `_tell_nav`).
        Steers only: the veto is the drop guard's in the robot server."""
        pose = self._pose()
        if not pose.get("usable"):
            return
        if pose.get("map_id") != self._drop_map:
            self.drops.reset()                # another frame: pending points lie elsewhere
            self._drop_map = pose.get("map_id")
        try:
            points = hazards_mod.drop_points(self._grid().get("drop"), pose)
        except Exception as exc:  # noqa: BLE001 -- steering only: no mark this tick
            if not self._drop_failed:
                self._drop_failed = True
                logger.warning("drops: a reading could not be used (%s); none marked", exc)
                self._event("hazard_error", reason=str(exc)[:120])
            return
        here = (pose["x_m"], pose["y_m"])
        for x, y in points:
            if not self.drops.see(x, y, here, now):
                continue
            if self.hazards is None:
                self.hazards = hazards_mod.HazardList()
            if self.hazards.add(x, y, now, "drop", ttl_s=hazards_mod.DROP_TTL_S):
                self._event("hazard", source="drop", label="", x_m=round(x, 3), y_m=round(y, 3))

    def _stairs_seen(self, kind: str, strip: dict, frame: dict, now: float) -> None:
        """3.244: a stairs strip marked ("new"), seen again ("seen") or
        confirmed. A new one opens the slow window: the navigator's speed cap
        if it serves one, else the mission's own goal is cancelled and
        explore holds still for `hold_s` (the local VLM, if configured, asked
        meanwhile). A confirming look must come from another spot, so the
        hold itself never confirms. While the flight stays in view the window
        runs on: the cap renewed, or, with none, the stop and hold again once
        a window."""
        st = self.stairs
        if kind != "seen":
            self._event("stairs", kind=kind, strip=strip["id"], x_m=round(strip["cx"], 3),
                        y_m=round(strip["cy"], 3), points=len(strip["points"]),
                        confirmed=strip["confirmed"])
        st.slow_until = max(st.slow_until, now + st.slow_s)
        if kind != "new":
            # Still in view (bug pass): the window runs on. A served cap is
            # asked again before it lapses; with none served (or the renewal
            # refused) the stop and hold come again, once a window (review).
            if st.cap_ok:
                if now - st.cap_asked_at < st.slow_s / 2:
                    return
                if self._ask_cap(now, renew=True).get("accepted"):
                    return
            elif now - st.held_at < st.slow_s:
                return
        else:
            reply = self._ask_cap(now)
            if reply.get("accepted"):
                self._event("stairs_slow", how="cap", cap_m_s=st.cap_m_s, for_s=st.slow_s)
        if not st.cap_ok:
            if not self._stairs_cap_warned:
                self._stairs_cap_warned = True
                logger.warning("stairs: no speed cap served (%s); stopping and holding "
                               "instead (said once)", st.cap_reason)
            st.hold_until = max(st.hold_until, now + st.hold_s)
            st.held_at = now
            st.counts["holds"] += 1
            self._event("stairs_slow", how="hold", for_s=st.hold_s,
                        reason=str(st.cap_reason)[:120])
            if self._goal is not None:
                self._cancel()          # the mission's own goal only (3.76); raises Preempted otherwise
        if kind == "new" and st.ask_vlm(strip, frame):
            self._event("stairs_vlm_asked", strip=strip["id"])

    def _ask_cap(self, now: float, renew: bool = False) -> dict:
        """3.244: the navigator's speed cap for the slow window; never raises.
        Its answer is kept (`cap_ok`, `cap_reason`): the hold follows a refusal."""
        st = self.stairs
        st.cap_asked_at = now
        reply = {"accepted": False, "reason": "unsupported"}
        send = getattr(self.navigator, "set_speed_limit", None)
        if send is not None:
            try:
                reply = send(st.cap_m_s, st.slow_s, reason="stairs") or {}
            except Exception as exc:  # noqa: BLE001 -- steering only: fall back to a hold
                reply = {"accepted": False, "reason": str(exc)[:120]}
        st.cap_ok = bool(reply.get("accepted"))
        st.cap_reason = reply.get("reason")
        if renew:
            st.counts["cap_renewed" if st.cap_ok else "cap_renew_refused"] += 1
        else:
            st.counts["cap_accepted" if st.cap_ok else "cap_refused"] += 1
        return reply

    def _stairs_hold(self, now: float, frame: Optional[dict] = None):
        """3.244: the VLM's late answers (and an ask for a strip refused one
        while another was out, if it is in this frame), then a WAIT while
        the hold lasts."""
        st = self.stairs
        for kind, strip in st.poll_vlm(now, self.hazards):
            self._event("stairs_vlm", answer=kind, strip=strip["id"],
                        confirmed=strip["confirmed"])
        if frame is not None:
            for strip in st.unasked(now)[:1]:
                if st.ask_vlm(strip, frame):
                    self._event("stairs_vlm_asked", strip=strip["id"])
        if now < st.hold_until:
            return "WAIT", True, "stairs ahead: held still for a second look"
        return None

    def _tell_nav(self, now: float, pose: Optional[dict] = None) -> None:
        """3.239: nav2 plans around the live hazards as keepout discs, through
        the robot server (the navigator's `set_hazards`; rule 3). The whole
        set on every change, each with its time left; a navigator without
        the call (the sim's) or a refusal changes nothing else (F4). An empty
        set is sent only once something was (no post for a list never used)."""
        send = getattr(self.navigator, "set_hazards", None)
        live = self.hazards.live(now)
        if send is None or (not live and self._nav_hazard_rev is None and not self.hazard_nav_sends):
            self._nav_hazard_rev = self.hazards.rev
            self._nav_told_at = now
            self._nav_from_inside = []       # nothing posted, nothing posted from inside
            self._nav_from_lips = []
            return
        self._nav_hazard_rev = self.hazards.rev
        self._nav_told_at = now
        # 3.230.D: a held mark (under `held_on`) with a turning chassis' reach
        # and its core (`robot/wedge_watch.py` `drawn_r`); every other as before.
        held = self._keeping()
        spots = []
        inside = []
        lips_in = []
        clear = self._lip_clear_points()
        for x, y, left, label, half in self.hazards.live_sized(now):
            # 3.312: the body's grow; 3.358.B: each zone's own half, never
            # past the disc the robot server takes (a wider one refuses the post).
            r_m = min(hazards_mod.keepout_r_m(self.zone_grow_m, half), hazards_mod.HELD_MAX_R_M)
            spot = {"x_m": round(x, 3), "y_m": round(y, 3), "r_m": r_m,
                    "ttl_s": min(max(round(left, 1), 0.1), hazards_mod.NAV_MAX_TTL_S)}
            if held and label == hazards_mod.HELD_LABEL:
                spot.update(r_m=self._held_r_m(), core_m=hazards_mod.HELD_CORE_M)
                if pose is not None and pose.get("usable"):
                    d = math.hypot(pose["x_m"] - x, pose["y_m"] - y)
                    if d <= self._held_r_m():
                        inside.append((x, y, d))
            if label == hazards_mod.LIP_SOURCE:
                if any(math.hypot(px - x, py - y) <= r_m + lips_mod.CLEAR_TOL_M for px, py in clear):
                    continue                 # 3.260.L: never over the dock or its staging point
                spot["core_m"] = hazards_mod.LIP_HALF_M
                if pose is not None and pose.get("usable"):
                    d = math.hypot(pose["x_m"] - x, pose["y_m"] - y)
                    if d <= r_m:
                        lips_in.append((x, y, d, r_m))
            spots.append(spot)
        self._nav_from_inside = inside
        self._nav_from_lips = lips_in
        try:
            reply = send(spots, map_id=self._hazard_map) or {}
        except Exception as exc:  # noqa: BLE001 -- steering only: nav2 not told this time
            reply = {"accepted": False, "reason": str(exc)[:120]}
        self.hazard_nav_sends += 1
        # 3.260.L (review): a release that is lost would leave nav2 the marks.
        self._nav_lost = bool(getattr(self, "lips_on", False)) and not reply.get("accepted")
        if not reply.get("accepted") and not self._nav_hazard_warned:
            self._nav_hazard_warned = True
            logger.warning("hazards: nav2 not told (%s); explore still avoids them (said once)",
                           reply.get("reason"))
            self._event("hazard_nav_refused", reason=str(reply.get("reason"))[:120])

    def _leave_zone(self, m: dict, pose: dict, now: float, leave: float):
        """3.161 D4: the robot stands in a zone (grown by its half-width) --
        placed there, or a re-map moved the map under it. Its first goal is
        the nearest place it can stop, along the floor, that is LEAVE_GOAL_M
        clear of every zone (the bridge draws a zone again once the robot is
        LEAVE_M clear of it), found on the map WITHOUT the zones."""
        rch = reach(m, pose["x_m"], pose["y_m"], clearance_m=leave, pass_m=self.pass_m)
        res, ox, oy, w = m["resolution_m"], m["origin_x_m"], m["origin_y_m"], m["width"]
        if len(rch):
            by = np.argsort(rch.dist, kind="stable")
            order = rch.order[by]
            cx = ox + (order % w + 0.5) * res
            cy = oy + (order // w + 0.5) * res
            near = np.full(order.size, np.inf)
            for z in self.zones:             # vectorised (review): no per-cell Python
                dx = np.maximum(np.maximum(z["x0"] - cx, 0.0), cx - z["x1"])
                dy = np.maximum(np.maximum(z["y0"] - cy, 0.0), cy - z["y1"])
                near = np.minimum(near, np.hypot(dx, dy))
            for k in np.flatnonzero(near >= nogo.LEAVE_GOAL_M).tolist():
                gx, gy = float(cx[k]), float(cy[k])
                if not self.retry.available(gx, gy, now, held_ok=False):   # 3.260.H
                    continue
                self.zone_leaves += 1
                self._no_way_out = False
                return self._send(gx, gy, "leave_zone", now,
                                  zone=nogo.zone_at(self.zones, pose["x_m"], pose["y_m"],
                                                    self.zone_grow_m)["id"])
        if not self._no_way_out:             # once a stretch (review)
            self._no_way_out = True
            self._event("zone_no_way_out", reachable_cells=len(rch))
        return None

    def _floor(self, m: dict) -> dict:
        """3.192: the map without the zones for `m`, this choice's masked
        map; any other map is its own floor (no zones, or not this choice's)."""
        f = getattr(self, "_floor_of", None)
        return f[1] if f is not None and f[0] is m else m

    def _frontiers(self, m: dict, floor: dict, pose: dict, leave: float, rch) -> list:
        """Frontiers for this choice. With no zones, `find_frontiers` on the
        map, as on `dev`. With zones (3.192, amending 3.161 D3): a frontier's
        cells, pieces, middle and size are read off `floor`, the map without
        the zones -- a zone is not a wall, and cutting the frontier at it
        moved goals far from any zone -- while its goal cell comes only from
        `rch`, the masked map's reach, so it never lies in a zone grown by the
        half-width; a frontier whose cells all lie in grown zones is dropped."""
        if floor is m:
            return find_frontiers(m, pose["x_m"], pose["y_m"], clearance_m=leave,
                                  reach_map=rch, pass_m=self.pass_m)
        w, h = floor["width"], floor["height"]
        key = (id(floor["cells"]), floor.get("map_version"))
        if self._floor_grid is None or self._floor_grid[0] != key \
                or self._floor_grid[1] is not floor["cells"]:
            grid = np.fromiter(floor["cells"], dtype=np.int8, count=w * h).reshape(h, w)
            self._floor_grid = (key, floor["cells"], grid)     # review: once per map
        both = Reach(rch.w, rch.h, rch.start, rch.need, rch.order, rch.dist,
                     grid=self._floor_grid[2], pass_need=rch.pass_need)
        out = find_frontiers(floor, pose["x_m"], pose["y_m"], clearance_m=leave,
                             reach_map=both, pass_m=self.pass_m)
        masked = (rch.grid if rch.grid is not None
                  else np.asarray(m["cells"]).reshape(h, w)) == nogo.CELL_NOGO
        return [f for f in out if not all(masked[y, x] for x, y in f.cells)]

    def _zone_map(self, m: dict, zones: list) -> dict:
        """The map with `zones`' cells occupied, cached by the map's version
        and the zones' revision (review: one copy a map, not a choice)."""
        key = (m.get("map_id"), m.get("map_version"), self._zones_rev,
               tuple(z["id"] for z in zones))         # which zones, not how many (review 2)
        if self._masked is not None and self._masked[:4] == key and m.get("map_version") is not None:
            return self._masked[5]
        out = nogo.masked_map(m, zones, nogo.CELL_NOGO, grow=self.zone_grow_m)
        # 3.196 D1: and no diagonal step past a zone's corner (a gap of no
        # width: val:15's reach went round a zone that filled the only door).
        out = nogo.close_pinches(out, zones, nogo.CELL_NOGO, free=CELL_FREE,
                                  occupied=CELL_OCCUPIED, floor=m)
        if out is m:
            out = dict(m)
        out["nogo_rev"] = self._zones_rev
        self._masked = (*key, m, out)                 # [4]: the map without the zones
        return out

    def _note_refusal(self, scene: dict) -> None:
        """3.80.G: an arrival whose identity was refused is at an object that
        is not the target. Explore drops that place for good -- never
        approached, closed in on or gone back to again -- and searches on:
        approaching it again would only ask (and perhaps pay for) the same
        question (review, 2026-10-16). Once per refusal."""
        if self.sight_from != "perception":
            return
        arrival = scene.get("_arrival") or {}
        if arrival.get("state") != REFUSED:
            self._refusal_noted = False
            return
        if self._refusal_noted:
            return
        self._refusal_noted = True
        place = self._last_seen or self._approach
        if self._approach is not None and self._at_target(*self._approach):
            # 3.213.B review 2: a sighting `_keeps_approach` withheld is still
            # `_last_seen`, so standing at the approach kept, the refused
            # object is the approach's, not the far place last seen.
            place = self._approach
        if place is None and self._reseen and self._goal is not None:
            place = self._goal.get("recall")      # 3.192.B review: a look-again's own place
        if place is None:
            return
        while not self.retry.dropped(*place):
            self.retry.fail(place[0], place[1], self.clock(), known=self._known_at)
        self.retry.spend_hold(*place)       # 3.260.H (bug pass): a held place is not retried
        self._event("identity_refused", target=[round(place[0], 2), round(place[1], 2)])
        # 3.192.B: not the target -- never looked at again, nor any place of a
        # look-again round already handed to the recall (a carried place stays).
        far = lambda p: math.hypot(p[0] - place[0], p[1] - place[1]) > self.retry.radius_m  # noqa: E731
        self._refused_at.append(tuple(place))
        self._seen_at = [p for p in self._seen_at if far(p)]
        # 3.213.B review: a refused place supports nothing (a sighting near it
        # must not out-vote a live approach on the refused object's ticks).
        self._sighted = collections.deque((p for p in self._sighted if far(p)), maxlen=SIGHTED_MAX)
        self._floor_sighted = collections.deque((p for p in self._floor_sighted if far(p)),
                                                maxlen=PIN_WINDOW)     # 3.365 review
        if self._reseen:
            self.recall = [p for p in self.recall if far(p) or p in self._carried]
        self._last_seen = None
        self._approach = None
        self._close_in_refused = 0

    def _at_target(self, tx: float, ty: float) -> bool:
        """Anywhere an approach could have stood the robot -- the band
        `_back_to_sighting` calls "here" (3.69 B). 3.80.G's first live run
        stood 0.6 m out, in sight, and the narrower standoff test sent it to
        "here and not seeing it" on every frame."""
        pose = self._pose()
        return bool(pose.get("usable")) and math.hypot(
            tx - pose["x_m"], ty - pose["y_m"]) <= APPROACH_FAR_M + 0.1

    def _local_wait_ok(self, now: float) -> bool:
        """3.80.O review: waiting for the local VLM's next answer away from a
        sighting is capped at LOCAL_WAIT_MAX_S a stretch -- a yes the lidar
        cannot range (through a doorway, behind a jamb), renewed every second,
        must not park the search for the whole time limit."""
        if self._local_wait_since is None:
            self._local_wait_since = now
        return now - self._local_wait_since <= LOCAL_WAIT_MAX_S

    def _local_yes_recent(self, now: float) -> bool:
        return self._local_yes_at is not None and now - self._local_yes_at <= LOCAL_FRESH_S

    def _update_track(self) -> None:
        """3.80.O: tell the tier whether to ask the local VLM on every frame:
        for LOCAL_FRESH_S after any located yes (amendment 1: a yes that
        lands on a panned frame or at the frame's edge is a turn or a look,
        and the next question must follow it, not wait for cold_search), and
        while no goal is live and the robot stands within the approach band
        of a sighting only the local VLM made."""
        fresh = self._local_yes_recent(self.clock())
        near = (self._sighted_by_local and self._goal is None and self._last_seen is not None
                and self._at_target(*self._last_seen))
        arriving = (self._scene.get("_arrival") or {}).get("state") in (ARRIVED, CHECKING, REFUSED)
        # Off while an arrival is judged (review): the identity is the
        # cloud's, and a tracking question would only make it wait.
        track = self.sight_from == "perception" and (fresh or near) and not arriving
        if track != self._tracking:
            self._tracking = track
            setter = self._local_track_fn or getattr(self.vision_fn, "set_local_track", None)
            if setter is not None:
                setter(track)
            self._event("local_track", on=track)

    def _close_in(self, scene: dict, target: tuple):
        """3.80.G: the last half metre. With sightings from the tiers'
        perception, explore's approach stops up to 0.6 m short and the
        arrival rule wants 0.40 m, centred: turn by perception's measured
        bearing (`brain/tiered.py`'s `turn_for`, outside `STEER_BAND_DEG`),
        FORWARD when centred -- computed here from the bearing, never the
        scene's direction, which on a frame the cloud answered is the
        cloud's. Through the safety layer like every verb. None when not in
        that mode or the target is not detected this frame.

        A verb that waits (the mission's own goal still holds the robot) is
        dropped, not queued: the next frame decides afresh, sized by its own
        bearing. A refused verb counts toward CLOSE_IN_REFUSED; a refused
        turn of more than FACE_MIN_TURN_DEG also becomes explore's FACE
        toward the target (smaller turns, then back off once, 3.69 B). At
        CLOSE_IN_REFUSED in a row the sighting counts a failure and the
        robot backs off (the in-process sweep, 2026-10-16: a refused verb
        passes no time, and one house turned, refused, 7,894 times)."""
        if self.sight_from != "perception":
            return None
        if (scene.get("_arrival") or {}).get("state") in (ARRIVED, CHECKING, REFUSED):
            # Arrived: identity is being (or was) judged on this spot. Hold
            # still -- on the frame it is confirmed, memory records found only
            # after this step.
            return "WAIT", True, "arrived; holding for the identity check"
        arrival = scene.get("_arrival") or {}
        if (getattr(self, "low_target", False) and arrival.get("state") == APPROACHING
                and 1 <= (arrival.get("streak") or 0) < self.arrival.frames):
            # B4: this frame counted toward the streak; the next one judges
            # it from the same place, not from a step further on.
            return "WAIT", True, "holding for the arrival's next frame"
        perception = scene.get("_perception") or {}
        bearing = perception.get("bearing_deg")
        if perception.get("status") == DETECTED and bearing is not None and not _refused(scene):
            bearing = float(bearing) - float(perception.get("pan_deg") or 0.0)
        else:
            # 3.80.O: the local VLM's located yes on this frame, already a
            # body bearing (brain/tiered.py `_bearing_of`).
            bearing = located_local_bearing(scene)
            if bearing is None:
                return None
        kwargs = {}
        if abs(bearing) > STEER_BAND_DEG:
            action = "LEFT" if bearing < 0 else "RIGHT"
            kwargs["angle"] = turn_for(bearing)
        else:
            action = "FORWARD"
            near = [v for v in (arrival.get("range_m"), arrival.get("floor_m"))
                    if isinstance(v, (int, float))]
            if getattr(self, "low_target", False) and near and min(near) <= CLOSE_IN_NEAR_M:
                # B4: a small step inside CLOSE_IN_NEAR_M, at the verb's speed.
                kwargs["duration"] = round(
                    CLOSE_IN_STEP_M / verb_speed_m_s(50, self.body.verbs.step_m), 3)
        out = self._verb(action, gate=False, **kwargs)   # 3.237.E: the target may be listed
        self.close_ins += bool(out[1])
        if out[0] == "WAIT":
            if self._pending and self._pending[0] == action:
                self._pending.pop(0)      # _verb queued it bare; the next frame re-sizes it
            return out
        if out[1]:
            self._close_in_refused = 0
            return out[0], out[1], f"closing in: {out[2]}"
        self._close_in_refused += 1
        if self._close_in_refused >= CLOSE_IN_REFUSED:
            self._close_in_refused = 0
            self._give_up_sighting(target[0], target[1], self.clock())
        elif action != "FORWARD" and kwargs["angle"] > FACE_MIN_TURN_DEG:
            self._pending.insert(0, ("FACE", target, max(FACE_MIN_TURN_DEG, kwargs["angle"] / 2),
                                     False, True))
        return out[0], out[1], f"closing in: {out[2]}"

    def _give_up_sighting(self, tx: float, ty: float, now: float) -> None:
        """The sighting counts one failure on the retry rule, is forgotten,
        and the robot backs off (close-in's refusals, 3.80.G; 3.106's
        in-sight-but-never-found ticks)."""
        self.retry.fail(tx, ty, now, known=self._known_at)
        self._last_seen = None
        self._approach = None
        self._close_in_refused = 0
        self._reset_in_sight()
        self._pending.insert(0, "REVERSE")

    def _note_seen_at(self, tx: float, ty: float) -> None:
        """3.192.B: a sighting's place, one per retry radius (the latest)."""
        r = self.retry.radius_m
        if any(math.hypot(p[0] - tx, p[1] - ty) <= r for p in self._refused_at):
            return                  # review: the refused object, seen again, is still not it
        self._seen_at = [p for p in self._seen_at if math.hypot(p[0] - tx, p[1] - ty) > r]
        self._seen_at.append((tx, ty))

    def _keeps_approach(self, tx: float, ty: float) -> bool:
        """3.213.B: whether a live approach goal stays, rather than be replaced
        by a sighting at (tx, ty) -- unless that place has strictly more of
        the sightings read (`_sighted`) within SUPPORT_M than the live
        approach's own place. No live approach goal, nothing kept.

        Support counts ticks on which a sighting was read (`_sighting()`, once
        a tick), not distinct views: a place the robot dwells in sight of
        gains weight with every tick (both reviews). Measured as built, in the
        simulator only; its tick rate and noise-free lidar are not the car's
        (3.213.B known limit)."""
        g = self._goal
        if g is None or g.get("kind") != "approach" or not g.get("target"):
            return False

        # 3.365 review: with floor-ranged sightings, support is counted over
        # those alone, as `_pinned` does -- the lidar's wall-behind sightings
        # from before the first floor reading would outvote the pinned place.
        # 3.374.B review: the same floor points `_pinned` votes with (aged
        # out past PIN_MAX_AGE_S), and only for a floor-ranged sighting; one
        # the lidar ranged is weighed over every sighting, as `_pinned` gives
        # it its own place.
        pts = self._sighted
        if self.floor_camera is not None and getattr(self, "_floor_ranged", True):
            now = self.clock()
            fresh = [p for p in self._floor_sighted if len(p) < 3 or now - p[2] <= PIN_MAX_AGE_S]
            if fresh:
                pts = fresh

        def support(p):
            return sum(1 for q in pts
                       if math.hypot(q[0] - p[0], q[1] - p[1]) <= SUPPORT_M)
        return support((tx, ty)) <= support(g["target"])

    def _reseen_places(self, pose: dict) -> list:
        """3.192.B: the places of a look-again round -- latest first, at most
        RECALL_MAX, each with reachable floor beside it now (review: one with
        none would hold the recall, and the round, on it). 3.210: places an
        earlier round left out go first (latest first, then the rest latest
        first), so the false places that round looked at, seen again there,
        cannot crowd them out a second time; with none left out the order is
        3.192.B's."""
        r = self.retry.radius_m
        left = [p for p in reversed(self._seen_at)
                if any(math.hypot(p[0] - q[0], p[1] - q[1]) <= r for q in self._left_out)]
        out = []
        for p in left + [p for p in reversed(self._seen_at) if p not in left]:
            if len(out) == RECALL_MAX:
                break
            if self._band_point(pose, p[0], p[1]) is not None:
                out.append(p)
        return out

    def _reset_in_sight(self) -> None:
        self._in_sight_unfound, self._in_sight_at, self._in_sight_tick = 0, None, -1

    def _send_approach(self, tx: float, ty: float, now: float, scene: Optional[dict] = None):
        pose = self._pose()
        if not pose.get("usable"):
            return "WAIT", False, "no pose to approach from"
        d = math.hypot(tx - pose["x_m"], ty - pose["y_m"])
        if d <= APPROACH_STANDOFF_M + 0.05:
            # Already as close as the approach would bring it; the found
            # rule decides from here. 3.76: and a frontier or view goal still
            # live would drive it away from the target before arrival fires.
            self._cancel()
            self._approach = (tx, ty)
            closed = self._close_in(scene or {}, (tx, ty))
            if closed is not None:
                return closed
            return "WAIT", True, "at the target; looking"
        gx, gy = self._approach_point(pose, tx, ty, d)
        # 3.154: no cancel before the approach -- the new goal supersedes the
        # live one (the bridge holds it live until nav2 ends it). A DELETE
        # right before the send halted nav2's tree and nav2 ended the
        # approach itself ABORTED. The ownership check still runs.
        prev = self._goal
        self._cancel(send=False)
        try:
            out = self._send(gx, gy, "approach", now)
        except BaseException:
            if self._goal is None:
                self._goal = prev          # review 2: still tracked, never left untracked
            raise
        if out[0] != "GOAL" and prev is not None:
            # Review: no goal superseded the old one, so it is tracked again.
            # Refused by an answer (a hold, authority): end it now, through
            # the ownership check. A failed call may have reached the bridge
            # with its answer lost, and a cancel would end that approach in
            # the switch (review 2): kept tracked only, as on any blip.
            self._goal = prev
            if self.last_event.startswith("goal refused"):
                self._cancel()
        if out[0] != "GOAL" and getattr(self, "lips_on", False) and self._in_lip(gx, gy):
            self._lip_hold(tx, ty, gx, gy)     # 3.260.L: the sighting with its goal
        if out[0] == "GOAL":
            # Only an approach nav2 took counts as made (3.85): one refused
            # `preempted` and recorded anyway kept every later sighting of
            # the spot from re-sending it -- 3.83's pantry run faced the
            # target from outside the door for 1,145 s.
            self._approach = (tx, ty)
            self._goal["target"] = (tx, ty)
            self._close_in_refused = 0
        elif self.sight_from == "perception" and self._at_target(tx, ty):
            # 3.85 at merge: in the band, 3.80.G's close-in takes over on the
            # next frame, as on dev before 3.85 -- on record, the sighting
            # is not re-sent every frame. (Its CLOSE_IN_REFUSED bounds it.)
            self._approach = (tx, ty)
        else:
            # Nor does an older one stay on record: its goal was ended above
            # (the send failed), so a sighting back near it must be approached again.
            self._approach = None
        return out

    def _back_to_sighting(self, now: float):
        """Return to where the target was last seen, before any frontier --
        under the same retry rule as a place, so an unreachable sighting
        costs at most RETRY_LIMIT tries."""
        if self._last_seen is None:
            return None
        tx, ty = self._last_seen
        if self.retry.dropped(tx, ty):
            self._last_seen = None
            return None
        if not self.retry.available(tx, ty, now, approach=True):
            return None
        pose = self._pose()
        # "Here" is anywhere an approach could have stood it (3.69 B): a
        # spot the approach left 0.6 m out, once more, sent the same goal
        # again and again -- reached at once, never facing it -- until the
        # step budget ran out.
        if self._at_target(tx, ty):
            # Here and not seeing it: look once, then let it go. A fresh
            # sighting brings it back.
            self._last_seen = None
            self._pending = [("FACE", (tx, ty), 90, False, True)]
            return self._do_pending()
        if self.retry.is_lip_aside(tx, ty):
            return None                   # 3.260.L: held until no mark covers its goal
        out = self._send_approach(tx, ty, now)
        if out[0] == "GOAL":
            out = (out[0], out[1], f"back to the last sighting; {out[2]}")
        return out

    def recall_from(self, places) -> None:
        """3.172 F5: where earlier missions on this saved map put the target
        (the runner's carried landmarks of its name, best first)."""
        self.recall = [(float(x), float(y)) for x, y in places][:RECALL_MAX]
        self._carried = list(self.recall)
        self._recalled = bool(self.recall)
        if self.recall:
            self._event("recall_set", places=[[round(x, 2), round(y, 2)] for x, y in self.recall])

    def carried_map(self) -> None:
        """3.205: the runner seeded this mission's inventory with landmarks
        an earlier mission saved on this saved map, so the map is carried, not
        discovered: the re-search by sight (3.70.M3) may fire with no recall."""
        self._carried_map = True

    def _recall_goal(self, now: float):
        """3.172 F5: with nothing of this mission's in sight or remembered, go
        to the first carried place of the target and face it: one try each,
        dropped once a goal to it is taken, reached or not. A place set aside
        never blocks it (it is where the target was, as an approach)."""
        if not self.recall or (self._last_seen is not None
                               and not self.retry.is_lip_aside(*self._last_seen)):    # 3.260.L: not one held
            return None             # review: this mission's own sighting, even cooling, comes first
        pose = self._pose()
        if not pose.get("usable"):
            return None
        tx, ty = self.recall[0]
        if self._at_target(tx, ty):
            self.recall.pop(0)
            self._recall_refused, self._recall_refused_at = 0, None
            self._pending = [("FACE", (tx, ty))]
            self._event("recall", pose=pose, at=[round(tx, 2), round(ty, 2)], here=True)
            return self._do_pending()
        spot = self._band_point(pose, tx, ty)
        if spot is None:
            # Review: no reachable floor beside it on this map yet. Kept, not
            # spent on a straight-line goal through walls: frontiers grow the
            # map, and the next choice asks again.
            return None
        if getattr(self, "lips_on", False) and self._in_lip(*spot):
            return None                   # 3.260.L: kept, not spent, until no mark covers it
        out = self._send(spot[0], spot[1], "recall", now, at=[round(tx, 2), round(ty, 2)])
        if out[0] == "GOAL":
            self.recall.pop(0)
            self._recall_refused, self._recall_refused_at = 0, None
            self._goal["recall"] = (tx, ty)
        else:
            last, self._recall_refused_last = self._recall_refused_last, now
            if self._recall_refused_at is None or (
                    last is not None and now - last > RECALL_REFUSED_GAP_S):
                self._recall_refused, self._recall_refused_at = 0, now   # a new row
            self._recall_refused += 1
            span = now - self._recall_refused_at
            if self._recall_refused >= RECALL_REFUSED and span >= RECALL_REFUSED_S:
                # Review: refused again and again, it gives way (frontiers too
                # would be refused by a hold, but never forever by one place).
                self.recall.pop(0)
                self._event("recall_dropped", at=[round(tx, 2), round(ty, 2)],
                            refused=self._recall_refused, span_s=round(span, 1))
                self._recall_refused, self._recall_refused_at = 0, None
        return out

    def _band_point(self, pose: dict, tx: float, ty: float) -> Optional[tuple]:
        """Reachable floor within APPROACH_NEAR_M..APPROACH_FAR_M of the
        target, nearest the robot by path; None if the map offers none."""
        try:
            m = self.world.get_map()
        except Exception:  # noqa: BLE001
            m = {}
        steps, start, _need = reachable(m, pose["x_m"], pose["y_m"],      # 3.316: the body's
                                        goal_clearance_m(self.body.footprint), self.pass_m)
        if start is None:
            return None
        res = m["resolution_m"]
        best = None
        lips_on = getattr(self, "lips_on", False)
        for (cx, cy), n in steps.items():
            px = m["origin_x_m"] + (cx + 0.5) * res
            py = m["origin_y_m"] + (cy + 0.5) * res
            if APPROACH_NEAR_M <= math.hypot(px - tx, py - ty) <= APPROACH_FAR_M:
                if (best is None or n < best[0]) and not (lips_on and self._in_lip(px, py)):
                    best = (n, px, py)
        return None if best is None else (best[1], best[2])

    def _approach_point(self, pose: dict, tx: float, ty: float, d: float) -> tuple:
        """Reachable floor within APPROACH_NEAR_M..APPROACH_FAR_M of the
        target, nearest the robot by path; the straight-line standoff point
        if the map offers none."""
        best = self._band_point(pose, tx, ty)
        if best is not None:
            return best
        k = (d - APPROACH_STANDOFF_M) / d
        return pose["x_m"] + (tx - pose["x_m"]) * k, pose["y_m"] + (ty - pose["y_m"]) * k

    def _known_at(self, x_m: float, y_m: float) -> int:
        """How much of the map is known around a place now -- recorded with
        a failure, so `RetryBook.available()` can try it again early once the
        map has grown there (3.76: never passed, so that rule never ran)."""
        m = self._last_map                # this tick's map (`_note_seen`): no second fetch
        if not m or not m.get("usable"):
            return 0
        return known_near(m, x_m, y_m, self.retry.radius_m)

    def _next_frontier(self, now: float):
        if self.ask is not None:
            self._ask_touched = True
            if self._asked is not None:
                return self._answer_ask(now)
        self._choice_t0, self._choice_ms = time.perf_counter(), None
        self._aside_at = []
        try:
            return self._choose_next(now)
        finally:
            self.choice_times_ms.append(self._decided())
            self._choice_t0 = None
            self._aside_at = []

    def _decided(self) -> float:
        """The current choice's time up to its decision, fixed the first
        time it is asked for."""
        if self._choice_ms is None:
            self._choice_ms = round((time.perf_counter() - self._choice_t0) * 1000, 1)
        return self._choice_ms

    def choice_stats(self) -> Optional[dict]:
        """3.77: how long goal choices took, wall clock, from the pose and map
        fetch to the decision -- the navigator call or escape move that
        follows excluded: count, p50, p90 and max over the last
        CHOICE_TIMES_KEPT (more than a mission's choices). p90 is
        `sorted[int(0.9 n)]`, as `evaluations/goal-choice-377/bench.py` and
        3.65's `time_choice.py` take it: never below nearest-rank, and the
        maximum when n is 10 or fewer."""
        xs = sorted(self.choice_times_ms)
        if not xs:
            return None
        return {"n": len(xs), "p50_ms": round(xs[len(xs) // 2], 1),
                "p90_ms": round(xs[min(len(xs) - 1, int(0.9 * len(xs)))], 1),
                "max_ms": round(xs[-1], 1)}

    def _choose_next(self, now: float):
        self._floor_of = None           # 3.192: this choice's (masked, floor) pair, set below
        pose = self._pose()
        try:
            m = self.world.get_map()
        except Exception as exc:  # noqa: BLE001 -- a map outage is a wait, not an end
            return "WAIT", False, f"map unreachable: {exc}"
        if not m.get("usable") and m.get("retryable") is False:
            # 3.82: no map because the bridge refuses the robot server (a
            # 401 for mismatched secrets), not because none is built yet.
            raise _setup_fault("the map", m)
        if not pose.get("usable") or not m.get("usable"):
            return "WAIT", False, "no map yet"
        leave = leave_clearance_m(self.safety.min_distance_cm, self.body.footprint.length_m)
        frame = pose.get("frame_id")
        if (getattr(self, "zone_source", None) is not None and frame
                and frame != self._zone_frame_asked):
            try:
                self.zone_source(frame)
                self._zone_frame_asked = frame      # only once read (review 2: a failure asks again)
            except Exception:  # noqa: BLE001 -- no zones read: the choice goes on without
                logger.warning("no-go zones unreadable for %s", frame, exc_info=True)
        raw = m
        if self.resight:
            # 3.70.M3: the floor the camera never saw reads as unknown, for
            # every step below (frontiers, reach and the zones' mask alike) --
            # but the retry book's growth (`known`), which is the map's.
            try:
                m = self._sight_map(m, pose)
            except Exception:  # noqa: BLE001 -- coverage is advisory: the map as it is
                logger.warning("sight map failed; choosing on the map", exc_info=True)
        floor = m
        if getattr(self, "zones", None):
            # 3.161 D3/D4: out of a zone first; then every goal below is
            # chosen on the map with the zones' cells masked -- no goal and
            # no reachable path inside one. 3.192: a zone is a wall for
            # reach only; frontiers' cells, the small-room cut, the goal and
            # room features (and the find's room labels source) and
            # `known_near` read `floor`, the map without the zones.
            zones = self.zones
            if self._hazard_zones:
                # 3.231.C1 (review): a hazard the robot already stands near
                # (the band marks from 20 cm) is left off the mask, never a
                # leave_zone goal: a person's zones alone send it out.
                zones = [z for z in zones if not (
                    _is_hazard(z) and nogo.inside(z, pose["x_m"], pose["y_m"], self.zone_grow_m))]
            if nogo.zone_at(zones, pose["x_m"], pose["y_m"], self.zone_grow_m) is not None:
                out = self._leave_zone(m, pose, now, leave)
                if out is not None:
                    return out
                # No way out (review): the zone it stands in is left off the
                # mask, so it is not boxed in by its own zone; the others hold.
                zones = [z for z in zones
                         if not nogo.inside(z, pose["x_m"], pose["y_m"], self.zone_grow_m)]
            else:
                self._no_way_out = False
            m = self._zone_map(m, zones)
            if m is not floor:
                self._floor_of = (m, floor)

        def known(x, y):
            # 3.70.M3 review: the map's own cells, not the sight map's (a
            # look must not release a failed place early).
            return known_near(raw, x, y, self.retry.radius_m)

        # One reachability search per choice, shared by every step below (3.77).
        rch = reach(m, pose["x_m"], pose["y_m"], clearance_m=leave, pass_m=self.pass_m)
        frontiers = self._frontiers(m, floor, pose, leave, rch)
        skipped = {"reached twice": 0, "set aside": 0}
        small = self._small_room_goal(m, pose, rch, now)
        if small is not None:
            return small
        pooled = self.goal_policy is not None or self.ask is not None
        if self.ask is not None:
            out = self._open_ask(m, pose, frontiers, leave, known, now, skipped, rch)
            if out is not None:
                return out
        elif self.planner is not None and self.planner.active:
            # 3.307.B2: the planner's standing goal, else the policy or the
            # rule below, exactly as without it.
            out = self._planner_goal(m, pose, frontiers, leave, known, now, skipped, rch)
            if out is not None:
                return out
        elif self.goal_policy is not None:
            out = self._learned_goal(m, pose, frontiers, leave, known, now, skipped, rch)
            if out is not None:
                return out
        for rank, f in enumerate(frontiers if not pooled else ()):
            if sum(math.hypot(f.goal[0] - rx, f.goal[1] - ry) < self.retry.radius_m
                   for rx, ry in self._reached) >= 2:
                skipped["reached twice"] += 1
                continue
            if self.retry.available(f.goal[0], f.goal[1], now, known):
                return self._send(f.goal[0], f.goal[1], "frontier", now, rank=rank,
                                  candidates=len(frontiers), path_m=round(f.distance_m, 2),
                                  size_m=round(f.size_m, 2), score=round(f.score, 2),
                                  skipped=dict(skipped))
            skipped["set aside"] += 1
            self._note_aside(f.goal)
        seen_cells = {self._to_cell(m, c) for c in self.seen}
        for g in find_view_gaps(m, pose["x_m"], pose["y_m"], seen_cells, clearance_m=leave,
                                reach_map=rch, pass_m=self.pass_m):
            if not self._view_allowed(g):
                continue
            if not self.retry.available(g.goal[0], g.goal[1], now, known):
                self._note_aside(g.goal)          # review 3: view gaps too
            else:
                out = self._send(g.goal[0], g.goal[1], "view", now,
                                 look_at=[round(g.centre[0], 2), round(g.centre[1], 2)],
                                 area_m2=round(g.area_m2, 2), path_m=round(g.distance_m, 2))
                if out[0] == "GOAL":
                    self._goal["look_at"] = g.centre
                    self._goal["face"] = g.face
                    self._note_view(g)
                return out
        # "Boxed in" is counted at the clearance goals need (3.45 review):
        # counted at 0.22 m, a nook with room for nav2 but none to leave by
        # found no goal, yet read as roomy -- and ended the search (then
        # `searched`) without backing out.
        room_goal = self._room_goal(m, rch, now, known)
        if room_goal is not None:
            return room_goal
        if len(rch) < BOXED_CELLS and self.escapes_charged < MAX_ESCAPES:
            if self._let_go_lips("boxed", now):       # 3.260.L: the marks may be the box
                return "WAIT", True, self.last_event
            # Nowhere reachable to stop -- from HERE. Boxed in, not done.
            self._decided()             # the escape move is not choice time
            self._queue_escape("boxed", reachable_cells=len(rch))
            return self._do_pending()
        if self.retry.cooling(now):
            return "WAIT", True, (f"no frontier ready; retrying in "
                                  f"{self.retry.next_ready_in(now):.0f} s")
        if self._let_go_lips("exhausted", now):       # 3.260.L: before the search ends
            return "WAIT", True, self.last_event
        if self.retry.set_aside:
            # 3.172 F3 review: tried last, not never. Nothing else is left, and a
            # place set aside may have cleared since (a person in a doorway).
            self._event("set_aside_released", places=len(self.retry.set_aside))
            self.retry.set_aside = []
            return "WAIT", True, "nothing else left; trying the places set aside"
        if ((self._recalled or self._carried_map) and not self.resight and not self._survey()
                and self._unseen_floor(m, pose)):
            # 3.70.M3: the search ran out on a map it did not discover. On a
            # carried map the floor the camera never saw is one patch, looked
            # at once from its middle (the giant view gap), so the search would
            # end with most of the house unseen. Once, it searches again with
            # that floor unknown. 3.205: on any carried map, recall or not.
            self.resight = True
            self._event("resight", frontiers=len(frontiers), seen=len(self.seen),
                        recalled=self._recalled)
            self.last_event = ("the remembered place was out of date; searching the map by sight"
                               if self._recalled else
                               "the saved map ran out of frontiers; searching it by sight")
            return "WAIT", True, self.last_event
        again = self._reseen_places(pose) \
            if self._reseen < RESEEN_ROUNDS and self._seen_at and not self._survey() else []
        if again:
            # 3.192.B: the target was seen this mission and lost (its sighting
            # given up or dropped by the retry rule), and the search ran out.
            # The places it was seen are looked at again from beside it, latest
            # first, as a carried place is (`_recall_goal`); a second round
            # only on sightings made during the first, or on places the first
            # left out (3.210: at RECALL_MAX a round, later false sightings
            # crowded out the one true place). A carried place not yet
            # reached stays after them.
            self._reseen += 1
            self.recall = again + [p for p in self.recall if p not in again]
            self._event("reseen", round=self._reseen, kept_of=len(self._seen_at),
                        places=[[round(x, 2), round(y, 2)] for x, y in again])
            self._seen_at = [p for p in self._seen_at if p not in again]   # 3.210: kept, not lost
            self._left_out = list(self._seen_at)
            self.last_event = "the search ran out; looking again where the target was seen"
            return "WAIT", True, self.last_event
        self.exhausted = True
        self.last_event = (f"no reachable frontier left ({len(frontiers)} on the map: "
                           f"{skipped['reached twice']} reached twice, "
                           f"{skipped['set aside']} set aside or dropped)")
        self._event("exhausted", frontiers=len(frontiers), skipped=skipped,
                    rooms_entered=sorted(self.rooms_entered))
        return "STOP", True, self.last_event

    def _survey(self) -> bool:
        return not (self.memory.target_object or self.memory.target_room)

    def _sight_mask(self, m: dict, pose: dict) -> np.ndarray:
        """3.70.M3: True on the map's free cells the camera has not seen this
        mission, except within SIGHT_KEEP_M of the robot."""
        res, w, h = m["resolution_m"], m["width"], m["height"]
        cells = np.asarray(m["cells"]).reshape(h, w)
        mask = cells == CELL_FREE
        if self.seen:
            # `_to_cell` over every centre, vectorised (review: a SLAM map's
            # seen set runs to tens of thousands, every choice).
            c = np.asarray(list(self.seen), dtype=float)
            xy = np.floor(np.column_stack(((c[:, 0] - m["origin_x_m"]) / res,
                                           (c[:, 1] - m["origin_y_m"]) / res))).astype(np.int64)
            on = (xy[:, 0] >= 0) & (xy[:, 0] < w) & (xy[:, 1] >= 0) & (xy[:, 1] < h)
            mask[xy[on, 1], xy[on, 0]] = False
        cx, cy = self._to_cell(m, (pose["x_m"], pose["y_m"]))
        r = int(math.ceil(SIGHT_KEEP_M / res))
        if cx + r < 0 or cy + r < 0 or cx - r >= w or cy - r >= h:
            return mask                       # review: the robot off this map keeps nothing
        ys, xs = np.ogrid[-r:r + 1, -r:r + 1]
        disk = xs * xs + ys * ys <= r * r
        y0, x0 = cy - r, cx - r
        sy, sx = slice(max(0, y0), min(h, cy + r + 1)), slice(max(0, x0), min(w, cx + r + 1))
        mask[sy, sx] &= ~disk[sy.start - y0:sy.stop - y0, sx.start - x0:sx.stop - x0]
        return mask

    def _unseen_floor(self, m: dict, pose: dict) -> bool:
        """3.70.M3: any free cell of the map the camera has not seen."""
        try:
            return bool(self._sight_mask(m, pose).any())
        except Exception:  # noqa: BLE001 -- coverage is advisory: no re-search
            return False

    def _sight_map(self, m: dict, pose: dict) -> dict:
        """3.70.M3: `m` with the free cells the camera has not seen made
        unknown. Its `map_version` also names the seen set's size (which only
        grows) and the robot's cell (the kept disk moves with it, review), so
        a cache keyed on the map's version (`_zone_map`, the cut's) never
        serves another; a map with no version keeps none (those caches are
        then off, as for the map itself)."""
        mask = self._sight_mask(m, pose)
        cells = np.asarray(m["cells"]).reshape(m["height"], m["width"]).copy()
        cells[mask] = CELL_UNKNOWN
        v = m.get("map_version")
        return dict(m, cells=cells.ravel().tolist(),
                    map_version=None if v is None else (v, "sight", len(self.seen),
                                                         self._to_cell(m, (pose["x_m"], pose["y_m"]))))

    def _small_room_goal(self, m: dict, pose: dict, rch, now: float):
        """3.173.B: a survey's goal into a region of the map no goal stop
        reaches (amendment 3, `_small_regions`: per piece of `segment`'s cut,
        as SLAM's cut puts small rooms in one piece with a bigger one) that the
        robot has not stood in, at the most open cell in it that keeps
        `small_room_m` (the body's) and that passes reach; the nearest such
        region first, each once. Only a goal: nav2 plans it and the robot
        server vets every move."""
        if not self._survey() or not SMALL_ROOMS:
            return None
        small_m = self.small_room_m
        if small_m is None:
            return None
        res = m.get("resolution_m")
        leave = leave_clearance_m(self.safety.min_distance_cm, self.body.footprint.length_m)
        if res and math.ceil(small_m / res) >= math.ceil(leave / res):
            # Review (3.325): reach counts both clearances in whole cells
            # (`frontier.reach`'s need); on this map they are the same need,
            # so the cut could find nothing a goal stop does not reach.
            if not self._small_off_logged:
                self._small_off_logged = True
                logger.warning("small rooms: off on this map (%.2f m and the goal clearance "
                               "%.4f m are the same %g m cells)", small_m, leave, res)
            return None
        t = self.clock()
        if self._small_held is not None:
            (gx, gy), info, since = self._small_held
            return self._send_small(gx, gy, now, info, since)
        if self._small_at is not None and t - self._small_at < SMALL_ROOM_S:
            return None
        self._small_at = t
        key = (m.get("map_id"), m.get("map_version"), m.get("nogo_rev"))   # 3.161: and the zones
        if key[1] is not None and key == self._small_none_on:
            return None                     # review: nothing found on this very map
        try:
            floor = self._floor(m)
            seg, d = segment(floor)               # 3.192: a zone is not a wall to the cut
            if floor is not m:
                # Review: but a goal is ranked by openness on the masked map,
                # so it sits in open floor, not on a zone's edge.
                cells = np.asarray(m["cells"]).reshape(m["height"], m["width"])
                d = clearance(cells == CELL_FREE,
                              (cells == CELL_OCCUPIED) | (cells == nogo.CELL_NOGO))
            small = reach(m, pose["x_m"], pose["y_m"], clearance_m=small_m,
                          pass_m=self.pass_m)
        except Exception:  # noqa: BLE001 -- a by-product never ends a survey
            if not self._small_error_logged:
                self._small_error_logged = True
                logger.warning("small-room cut failed", exc_info=True)
            return None
        w, h, res = m["width"], m["height"], m["resolution_m"]
        x0, y0 = m["origin_x_m"], m["origin_y_m"]
        reg = self._small_regions(m, seg, rch)
        flat_reg = reg.ravel()
        free = np.asarray(m["cells"]).reshape(h, w) == CELL_FREE
        stood = set()
        for kx, ky in self._stood:
            i, j = self._to_cell(m, (kx * STOOD_M, ky * STOOD_M))
            if 0 <= i < w and 0 <= j < h:
                if reg[j, i] >= 0:
                    stood.add(int(reg[j, i]))
                    self._stood_in.add((kx, ky))
                elif (kx, ky) in self._stood_in:
                    # Thermos 1: a stop now reaches where it stood inside a
                    # region; the rest of that room is still the room it stood
                    # in. Only such cells: most of its path is reached floor,
                    # and passing a room's door is not standing in it (review).
                    stood |= self._regions_near(m, reg, free, i, j)
        # Review: a region is tried if a goal sent before reaches it -- any of
        # its cells within the reach radius of that goal through free floor
        # connected to the goal (never through a wall: review round 2, rooms
        # back to back) -- not only the region now under the goal's cell, which
        # a grown map's stops may since have reached.
        tried = set()
        for gx, gy in self._small_tried:
            i, j = self._to_cell(m, (gx, gy))
            if 0 <= i < w and 0 <= j < h:
                tried |= self._regions_near(m, reg, free, i, j)
        best = {}
        flat_d = d.ravel()
        area = np.bincount(flat_reg[flat_reg >= 0]) * res * res
        for cell, n in zip(small.order.tolist(), small.dist.tolist()):
            r = int(flat_reg[cell])
            if r < 0 or r in stood or r in tried or area[r] < SMALL_ROOM_MIN_M2:
                continue
            rank = (-flat_d[cell], n)                # the most open cell, then the nearer
            if r not in best or rank < best[r][0]:
                best[r] = (rank, n, cell)
        # The nearest room by path whose cell the retry book allows (review:
        # a place that failed, or one set aside by earlier missions, waits as
        # any goal's would).
        pick = None
        for r in sorted(best, key=lambda k: best[k][1]):
            cell = best[r][2]
            gx, gy = x0 + (cell % w + 0.5) * res, y0 + (cell // w + 0.5) * res
            if self.retry.available(gx, gy, now):
                pick = (r, cell, gx, gy)
                break
        if pick is None:
            if not best:
                self._small_none_on = key
            return None
        r, cell, gx, gy = pick
        return self._send_small(gx, gy, now, {"open_m": round(float(flat_d[cell]) * res, 2),
                                              "area_m2": round(float(area[r]), 2), "rooms": len(best)})

    def _regions_near(self, m: dict, reg, free, i: int, j: int) -> set:
        """The regions of `reg` with a cell within the reach radius of cell
        (i, j), through free floor connected to it. A cell no longer free (the
        map shifted or inflated under it: Thermos 2) starts from the nearest
        free cell within that radius; none there, no region."""
        from scipy import ndimage
        h, w = free.shape
        need = max(1, int(math.ceil(leave_clearance_m(
            self.safety.min_distance_cm, self.body.footprint.length_m) / m["resolution_m"])))
        j0, j1, i0, i1 = max(0, j - need), min(h, j + need + 1), max(0, i - need), min(w, i + need + 1)
        jj, ii = np.mgrid[j0:j1, i0:i1]
        d2 = (jj - j) ** 2 + (ii - i) ** 2
        disc = free[j0:j1, i0:i1] & (d2 <= need * need)
        if not disc.any():
            return set()
        lab, _ = ndimage.label(disc, structure=np.ones((3, 3), dtype=bool))
        seed = np.unravel_index(np.argmin(np.where(disc, d2, np.iinfo(d2.dtype).max)), disc.shape)
        sub = reg[j0:j1, i0:i1]
        return set(np.unique(sub[(lab == lab[seed]) & (sub >= 0)]).tolist())

    def _small_regions(self, m: dict, seg, rch):
        """Amendment 3: the candidate regions, an int array (-1 off them): in
        each piece of `seg`, the free cells no goal stop reaches -- none within
        `need * res` of a stop of `rch`, centre to centre, `need` the cells
        `reach` itself keeps clear -- split 8-connected."""
        from scipy import ndimage
        w, h, res = m["width"], m["height"], m["resolution_m"]
        need = max(1, int(math.ceil(leave_clearance_m(
            self.safety.min_distance_cm, self.body.footprint.length_m) / res)))
        stops = np.zeros(w * h, dtype=bool)
        if len(rch):
            stops[rch.order] = True
        stops = stops.reshape(h, w)
        reached = (ndimage.distance_transform_edt(~stops) <= need) if stops.any() else stops
        cand = (np.asarray(m["cells"]).reshape(h, w) == CELL_FREE) & ~reached & (seg >= 0)
        lab, _ = ndimage.label(cand, structure=np.ones((3, 3), dtype=bool))
        reg = np.full((h, w), -1, dtype=int)
        if cand.any():
            # A region crossing two pieces is two regions.
            _, reg[cand] = np.unique(lab[cand].astype(np.int64) * (int(seg.max()) + 1) + seg[cand],
                                     return_inverse=True)
        return reg

    def _send_small(self, gx: float, gy: float, now: float, info: dict, since=None):
        self._small_held = None
        out = self._send(gx, gy, "small_room", now, **info)
        if out[0] == "GOAL":
            self._small_tried.append((gx, gy))
            return out
        t = self.clock()
        if out[2] == "goal refused: preempted" and (since is None or t - since < SMALL_ROOM_HELD_S):
            # 3.172.E: the mission's own hold: waited through, not counted.
            self._small_held = ((gx, gy), info, t if since is None else since)
        else:
            # Review: refused (an inflated cell, or held past SMALL_ROOM_HELD_S):
            # up to SMALL_ROOM_REFUSED tries, each a cut apart, then the room is
            # given up.
            place = (round(gx, 1), round(gy, 1))
            self._small_refused[place] += 1
            if self._small_refused[place] >= SMALL_ROOM_REFUSED:
                self._small_tried.append((gx, gy))
        return out

    @staticmethod
    def _look_target(g) -> tuple:
        """Where the camera points from a view gap's goal: its `face` (the
        part seen from there), else its centre."""
        return g.face if g.face is not None else g.centre

    @staticmethod
    def _look_bearing(g) -> float:
        """The angle (deg, atan2(dy, dx): counter-clockwise from +x, not a
        compass bearing) the camera faces from a view gap's goal: to its
        `face` (the part seen from there), else its centre. Only differences
        of these are used."""
        tx, ty = ExploreAgent._look_target(g)
        return math.degrees(math.atan2(ty - g.goal[1], tx - g.goal[0]))

    def _view_allowed(self, g) -> bool:
        """A view gap may be sent unless (1) its centre is within the retry
        radius of a patch already looked at; or its goal is within that
        radius of an earlier view goal's spot (a reuse, 3.180.A) and (2) that
        spot was already used twice, or the mission has spent
        VIEW_REUSE_BUDGET reuses, or (3) the camera would face within
        VIEW_REUSE_DEG of the way an earlier look there faced, measured from
        the new goal or from that spot, a bearing whose target lies within
        VIEW_BEARING_MIN_M of its origin not used (amendment 2). Before
        3.180.A any earlier view goal there refused it, whichever way it had
        looked, and a target beside a spot once used to look elsewhere was
        never looked at (3.176.B S7). (2) and (3) are the den guard: a patch
        drifting from one spot gets at most two looks (the den run sent
        twelve view goals to one spot)."""
        r = self.retry.radius_m
        if any(math.hypot(g.centre[0] - lx, g.centre[1] - ly) < r for lx, ly in self._looked):
            return False
        near = [v for v in getattr(self, "_view_looks", ())
                if math.hypot(g.goal[0] - v[0], g.goal[1] - v[1]) < r]
        if not near:
            return True                       # a new spot: no reuse, no budget
        # Amendment 2: one reuse per spot, and a budget of reuses a mission.
        if len(near) >= 2 or getattr(self, "view_reuses", 0) >= VIEW_REUSE_BUDGET:
            return False
        tx, ty = self._look_target(g)
        for vx, vy, vb, ox, oy in near:
            if math.hypot(ox - vx, oy - vy) < VIEW_BEARING_MIN_M:
                continue                      # that look's own bearing is noise
            for px, py in (g.goal, (vx, vy)):  # from either origin
                if math.hypot(tx - px, ty - py) < VIEW_BEARING_MIN_M:
                    continue
                b = math.degrees(math.atan2(ty - py, tx - px))
                if abs((b - vb + 180.0) % 360.0 - 180.0) <= VIEW_REUSE_DEG:
                    return False
        return True

    def _note_view(self, g) -> None:
        """A view goal was sent for gap `g`: its spot, and the way it faced.
        Tolerates an agent built without `__init__` (tests do), as
        `_view_allowed` does."""
        looks = self.__dict__.setdefault("_view_looks", [])
        if any(math.hypot(g.goal[0] - vx, g.goal[1] - vy) < self.retry.radius_m
               for vx, vy, *_rest in looks):
            self.view_reuses = getattr(self, "view_reuses", 0) + 1
        self._view_goals.append(g.goal)
        tx, ty = self._look_target(g)
        looks.append((g.goal[0], g.goal[1], self._look_bearing(g), tx, ty))

    def _note_aside(self, goal) -> None:
        """3.172.D: a skipped candidate that a carried set-aside place holds
        (not this mission's cooldown), for its choice's goal_sent."""
        if self.retry.is_set_aside(goal[0], goal[1]):
            self._aside_at.append([round(goal[0], 2), round(goal[1], 2)])

    def _pool(self, m, pose, frontiers, leave, known, now, skipped, rch=None):
        """3.65 phase 2: every frontier and view gap the rule would send, as
        `[(kind, candidate, rank)]` with their features -- frontiers first, in
        the rule's order, then view gaps in theirs. The rule's own pick is the
        first (3.88 A's default)."""
        r = self.retry.radius_m
        self._pool_types = None             # 3.307.B2: the pool's room types, when typed below
        seen_cells = {self._to_cell(m, c) for c in self.seen}
        fm = self._floor(m)                 # 3.192: the features read the map without the zones
        ctx = goal_context(fm, seen_cells)  # 3.109: once per choice, not per candidate
        pool, feats = [], []
        for rank, f in enumerate(frontiers):
            reached = sum(math.hypot(f.goal[0] - rx, f.goal[1] - ry) < r
                          for rx, ry in self._reached)
            if reached >= 2:
                skipped["reached twice"] += 1
                continue
            if not self.retry.available(f.goal[0], f.goal[1], now, known):
                skipped["set aside"] += 1
                self._note_aside(f.goal)
                continue
            pool.append(("frontier", f, rank))
            feats.append(goal_features(fm, pose, f.goal, kind="frontier", path_m=f.distance_m,
                                       size_m=f.size_m, seen_cells=seen_cells,
                                       failures=self.retry.failures_near(*f.goal),
                                       reached=reached, goals_sent=self.goals_sent, ctx=ctx))
        for g in find_view_gaps(m, pose["x_m"], pose["y_m"], seen_cells, clearance_m=leave,
                                reach_map=rch, pass_m=self.pass_m):
            if not self._view_allowed(g):
                continue
            if not self.retry.available(g.goal[0], g.goal[1], now, known):
                self._note_aside(g.goal)          # review 3: view gaps too
                continue
            pool.append(("view", g, None))
            feats.append(goal_features(fm, pose, g.goal, kind="view", path_m=g.distance_m,
                                       area_m2=g.area_m2, seen_cells=seen_cells,
                                       failures=self.retry.failures_near(*g.goal),
                                       goals_sent=self.goals_sent, ctx=ctx))
        if getattr(self.goal_policy, "rooms", False):
            goals = [c.goal for _, c, _ in pool]
            room_hint = getattr(self, "room_hint", None)
            hint = {"hint": room_hint} if room_hint else {}
            types = self._goal_types(fm, goals)
            self._pool_types = types
            feats = self.goal_policy.extend(fm, pose, goals, feats, trail=self._trail,
                                            types=types,
                                            target=self.memory.target_object, ctx=ctx,
                                            **hint)
        return pool, feats

    def _goal_types(self, m: dict, goals: list) -> list:
        """3.96: each goal's room type by the map's room labels ('bedroom 2'
        -> 'bedroom'), from its cell or the nearest labelled cell in the
        square ROOM_RES_M to each side, whatever this map's resolution
        (training's stand-in labeller looked one 0.30 m house cell around,
        first match in a fixed order: the two differ only at room edges);
        None off every labelled room, and for all of them on a map with no
        labels (a find mission without a survey)."""
        labels = self._labels(m)
        source = getattr(self, "goal_labels", None)
        if labels is None and source is not None:
            got = source(m)
            if got is not None:
                m = got[0]
                labels = self._labels({**m, "room_labels": got[1]})
        room_hint = getattr(self, "room_hint", None)
        if labels is None:
            if room_hint:
                self.hint_cells = None        # no labelled map this choice: not stale
            return [None] * len(goals)
        w, h, names = m["width"], m["height"], labels["names"]
        if room_hint:
            hit = {k for k, n in enumerate(names) if hint_matches(room_type(n), room_hint)}
            self.hint_cells = sum(1 for k in labels["cells"] if k in hit) if hit else 0
        r = max(1, int(round(ROOM_RES_M / m["resolution_m"])))
        ring = sorted(((di, dj) for di in range(-r, r + 1) for dj in range(-r, r + 1)),
                      key=lambda d: d[0] * d[0] + d[1] * d[1])
        out = []
        for x, y in goals:
            i, j = self._to_cell(m, (x, y))
            name = None
            for di, dj in ring:
                a, b = i + di, j + dj
                if 0 <= a < w and 0 <= b < h:
                    k = labels["cells"][b * w + a]
                    if 0 <= k < len(names):
                        name = names[k]
                        break
            out.append(room_type(name) if name else None)
        return out

    def _send_pooled(self, kind, c, rank, now, n, skipped, **info):
        """Send one pooled candidate as the rule's own send would."""
        if kind == "frontier":
            return self._send(c.goal[0], c.goal[1], "frontier", now, rank=rank,
                              candidates=n, path_m=round(c.distance_m, 2),
                              size_m=round(c.size_m, 2), score=round(c.score, 2),
                              skipped=dict(skipped), **info)
        out = self._send(c.goal[0], c.goal[1], "view", now,
                         look_at=[round(c.centre[0], 2), round(c.centre[1], 2)],
                         area_m2=round(c.area_m2, 2), path_m=round(c.distance_m, 2),
                         candidates=n, **info)
        if out[0] == "GOAL":
            self._goal["look_at"] = c.centre
            self._goal["face"] = c.face
            self._note_view(c)
        return out

    def _learned_goal(self, m, pose, frontiers, leave, known, now, skipped, rch=None):
        """3.65 phase 2: pool every frontier and view gap the rule would
        send, and send the one the policy scores highest. None when the rules
        allow none -- the caller then decides boxed, cooling or exhausted,
        exactly as under the rule."""
        pool, feats = self._pool(m, pose, frontiers, leave, known, now, skipped, rch)
        i = self.goal_policy.best(feats)
        if i is None:
            return None
        kind, c, rank = pool[i]
        score = round(self.goal_policy.score(feats[i]), 3)
        return self._send_pooled(kind, c, rank, now, len(pool), skipped, learned=score)

    # ---------- 3.307.B2: the planner's hook ----------

    def _planner_candidates(self, m, pool, feats) -> list:
        """The pool as the planner's candidate dicts (`brain/planner.py`
        CANDIDATE_KEYS): the features `_pool()` computed, unscaled, and each
        goal's room type where the robot's own map has labels. Ids are minted
        per choice (`<choice>.<index>`), so an answer names one call's pool."""
        types = self._pool_types
        if types is None and pool:
            # Not typed by the pool (no room policy): typed here without
            # touching what the find reports (`hint_cells`, Thermos 3).
            kept = self.hint_cells
            try:
                types = self._goal_types(self._floor(m), [c.goal for _, c, _ in pool])
            finally:
                self.hint_cells = kept
        fi = {k: GOAL_FEATURES.index(k) for k in ("unknown_near", "unseen_near", "failed",
                                                  "reached")}
        out = []
        for i, ((kind, c, _rank), f) in enumerate(zip(pool, feats)):
            out.append({
                "id": f"{self._planner_choice}.{i}", "kind": kind,
                "x_m": round(c.goal[0], 2), "y_m": round(c.goal[1], 2),
                "path_m": round(c.distance_m, 2),
                "size_m": round(getattr(c, "size_m", 0.0), 2) if kind == "frontier" else 0.0,
                "area_m2": round(getattr(c, "area_m2", 0.0), 2) if kind == "view" else 0.0,
                "unknown_near": round(f[fi["unknown_near"]], 3),
                "unseen_near": round(f[fi["unseen_near"]], 3),
                "failed": int(round(f[fi["failed"]] * 2)),
                "reached": int(round(f[fi["reached"]] * 2)),
                "room_type": types[i] if types else None,
            })
        return out

    def _planner_goal(self, m, pose, frontiers, leave, known, now, skipped, rch=None):
        """3.307.B2 (design A5/A7): the pool computed once; the planner
        names a candidate while its goal is live, and it is sent through
        `_send_pooled` (the retry book, zones, nav2 and the robot server's
        safety are untouched). With no planner goal the configured policy
        chooses over the same pool, as `_learned_goal` would; under the rule
        this returns None and the rule's own loop runs, as without a planner.
        The planner never blocks (its call runs elsewhere) and never fails a
        choice (an exception from it is logged and the choice goes on)."""
        if self.goal_policy is None and not self.planner.wants_candidates(now):
            # Under the rule with nothing for the planner to read: no pool is
            # built (the rule's loop below builds its own), and choose() would
            # change nothing (review of 3.307.B2).
            return None
        t0 = time.perf_counter()
        scratch = {"reached twice": 0, "set aside": 0}
        aside = list(self._aside_at)
        pool, feats = self._pool(m, pose, frontiers, leave, known, now, scratch, rch)
        pick = None
        cands: list = []
        try:
            self._planner_choice += 1
            cands = self._planner_candidates(m, pool, feats)
            retry = self.retry
            pick = self.planner.choose(
                now, self.memory, pose, cands,
                blocked=lambda x, y: retry.failures_near(x, y) > 0 or retry.is_set_aside(x, y),
                rooms_entered=sorted(self.rooms_entered))
        except Exception:  # noqa: BLE001 -- the planner is advisory: the choice goes on
            logger.warning("planner failed at a choice; the rule chooses", exc_info=True)
            pick = None
        finally:
            self.planner_ms.append(round((time.perf_counter() - t0) * 1000.0, 2))
        i = next((k for k, c in enumerate(cands) if c["id"] == pick), None) \
            if pick is not None else None
        if i is not None:
            skipped.update(scratch)
            kind, c, rank = pool[i]
            return self._send_pooled(kind, c, rank, now, len(pool), skipped, planner=pick)
        if self.goal_policy is not None:
            skipped.update(scratch)
            j = self.goal_policy.best(feats)
            if j is None:
                return None
            kind, c, rank = pool[j]
            score = round(self.goal_policy.score(feats[j]), 3)
            return self._send_pooled(kind, c, rank, now, len(pool), skipped, learned=score)
        self._aside_at = aside          # the rule's own loop notes them, as without a planner
        return None

    def planner_cost(self) -> Optional[dict]:
        """3.307.B2: the wall time the planner's hook added to the choices it
        saw, as `choice_stats` gives a choice's (p90 = sorted[int(0.9 n)])."""
        xs = sorted(self.planner_ms)
        if not xs:
            return None
        return {"n": len(xs), "p50_ms": round(xs[len(xs) // 2], 2),
                "p90_ms": round(xs[min(len(xs) - 1, int(0.9 * len(xs)))], 2),
                "max_ms": round(xs[-1], 2)}

    # ---------- 3.88 A: ask mode ----------

    def _open_ask(self, m, pose, frontiers, leave, known, now, skipped, rch=None):
        """Pause on the pool: publish it and wait for a pick. None when the
        rules allow no candidate -- then nothing is asked, and the caller
        decides room, boxed, cooling or exhausted as without ask mode."""
        pool, feats = self._pool(m, pose, frontiers, leave, known, now, skipped, rch)
        if not pool:
            return None
        default = 0 if self.goal_policy is None else self.goal_policy.best(feats)
        self._decided()                 # choice time ends here; the pause is not choice time
        candidates = []
        # Under a room-feature policy each candidate has the seven room
        # features too: name them all, so the choice log keeps them (3.96).
        names = GOAL_FEATURES + (ROOM_FEATURES if getattr(self.goal_policy, "rooms", False)
                                 else ())
        for i, ((kind, c, rank), f) in enumerate(zip(pool, feats)):
            candidates.append({
                "kind": kind,
                "x_m": round(c.goal[0], 3), "y_m": round(c.goal[1], 3),
                "path_m": round(c.distance_m, 2), "rank": rank,
                "features": {k: round(v, 4) for k, v in zip(names, f)}})
        got = self.ask.open(candidates, default)       # ids minted there
        if got is None:
            return "WAIT", False, "the mission ended while choosing"
        opened, candidates = got
        self._asked = {"choice": opened, "pool": pool, "candidates": candidates,
                       "default": candidates[default]["id"],
                       "skipped": dict(skipped), "answer": None,
                       "pose": [round(pose["x_m"], 3), round(pose["y_m"], 3),
                                round(pose["heading_deg"], 1)],
                       "step": len(self.history)}
        self._event("ask_opened", pose, choice=opened, candidates=len(pool),
                    default=candidates[default]["id"])
        self.last_event = f"waiting for a pick among {len(pool)} goals (choice {opened})"
        return "WAIT", True, self.last_event

    def _answer_ask(self, now: float):
        """The open choice, on a later tick: still waiting, or decided -- a
        person's pick or the rule's at the timeout -- and then sent."""
        a = self._asked
        if a["answer"] is None:
            got = self.ask.poll()
            if got is None:
                if now - a.get("probed_at", -math.inf) >= ASK_PROBE_S:
                    a["probed_at"] = now
                    self._probe_authority()
                snap = self.ask.snapshot() or {}
                return "WAIT", True, (f"waiting for a pick among {len(a['pool'])} goals "
                                      f"({snap.get('remaining_s', 0):.0f} s left)")
            by, cid = got
            i = next(k for k, c in enumerate(a["candidates"]) if c["id"] == cid)
            a["waited"] = self.ask.close()
            a["answer"] = (by, i)
        by, i = a["answer"]
        kind, c, rank = a["pool"][i]
        # Never sends what the rules exclude: nothing they read changes while
        # paused (no goal is live, nothing moves), but a refused send below
        # retries on later ticks, and those are checked again here.
        if not self.retry.available(c.goal[0], c.goal[1], now, self._known_at):
            self._withdraw_ask("the picked goal is set aside now")
            return "WAIT", True, "the picked goal is set aside now; choosing again"
        out = self._send_pooled(kind, c, rank, now, len(a["pool"]), a["skipped"],
                                picked_by=by, pick=a["candidates"][i]["id"])
        if out[0] == "GOAL":
            # Recorded once sent: a record is a choice explore carried out
            # (review: a pick withdrawn after its decision was a label too).
            self._asked = None
            self._record_choice(a, by, a["candidates"][i]["id"], a.get("waited"))
        # Refused before nav2 saw it (this mission's own authority still
        # held): the same pick is sent again next tick, as the rule's would be.
        return out

    def _probe_authority(self) -> None:
        """Centre the camera (it already is: a choice follows the look-around's
        LOOK_CENTER). Nothing moves; the point is the answer. A person's Stop
        latch or a person holding the robot is refused by name and raises, as
        it would on the goal after the pause; the mission's own goal still
        holding the robot, or a veto, is not a person and is ignored."""
        try:
            self.robot.look_center()
        except SafetyViolation:
            pass
        except Preempted as exc:
            if not is_own_goal_refusal(exc):
                raise

    def _ask_who_canceled(self, now: float) -> None:
        """3.288.G: the live goal reads `canceled`, and explore did not cancel
        it. A person's D-pad press (3.97) or tap-to-goal ends nav2's goal --
        the place did not fail and the robot is not wedged -- so before the
        end is judged, the authority probe asks (LOOK_CENTER, nothing moves).
        Refused by a person (a MANUAL holder, or one named by no one, as the
        runner reads it): the goal is set aside as ended by that person --
        no `goals_failed`, no retry failure, no wedge, no escape -- and the
        refusal is raised for the runner, which pauses (3.288.B). Accepted, or
        refused by the mission's own goal, judged by the caller as before."""
        try:
            self._probe_authority()
        except (StoppedByPerson, AutonomyLapsed, BatteryReserve):
            raise                       # the mission's end, as on the next command
        except Preempted as exc:
            holder = _HOLDER.match(str(exc))
            if holder and driver_priority(holder.group(1)) != DRIVER_MANUAL:
                raise                   # an autonomous holder: the runner's fault, as before
            self._set_aside_for_person("canceled", now)
            raise
        except Exception as exc:  # noqa: BLE001 -- review: no answer is no person; judged as before
            logger.warning("who canceled the goal was not answered (%s); judged as before", exc)

    def _set_aside_for_person(self, state: str, now: float) -> None:
        """3.288.G: the live goal was ended by a person (their press
        canceled it, or their tap-to-goal replaced it): forgotten unjudged --
        no failure, wedge or escape -- as `set_aside()` forgets a goal a
        charge trip ended: an approach's record cleared (so the sighting
        sends it again), a recall's place put back first."""
        g, self._goal = self._goal, None
        if g is None:
            return
        pose = self._pose()
        moved = (round(math.hypot(pose["x_m"] - g["from"][0], pose["y_m"] - g["from"][1]), 2)
                 if g.get("from") and pose.get("usable") else None)
        self._event("goal_ended", pose=pose, kind=g["kind"], state=state, by="person",
                    goal=[round(g["x_m"], 2), round(g["y_m"], 2)],
                    seconds=round(now - g["sent_at"], 1), moved_m=moved)
        if g["kind"] == "approach":
            self._approach = None
        place = g.get("recall")
        if place is not None and place not in self.recall and not any(
                math.hypot(place[0] - q[0], place[1] - q[1]) <= self.retry.radius_m
                for q in self._refused_at):
            self.recall.insert(0, place)
        self.last_event = (f"{g['kind']} goal {state} by a person taking the robot; "
                           "not the place's failure")
        logger.info(self.last_event)

    def _record_choice(self, a: dict, by: str, cid: str, waited: Optional[float]) -> None:
        rec = {"choice": a["choice"], "step": a["step"], "pose": a["pose"],
               "candidates": [{k: c[k] for k in ("id", "kind", "x_m", "y_m", "rank",
                                                 "features")}
                              for c in a["candidates"]],
               "default": a["default"], "pick": cid, "by": by,
               "waited_s": round(waited or 0.0, 1)}
        self._event("goal_picked", choice=a["choice"], pick=cid, by=by,
                    default=rec["default"], waited_s=rec["waited_s"])
        if self.choice_sink is not None:
            self.choice_sink(rec)

    def _withdraw_ask(self, why: str) -> None:
        """Drop the open choice unrecorded (it was never decided, or its pick
        can no longer be sent); the pause ends."""
        a, self._asked = self._asked, None
        if a is None:
            return
        if a["answer"] is None:
            self.ask.close()
        self._event("ask_withdrawn", choice=a["choice"], why=why[:120])

    # ---------- 3.70 E3: labelled rooms ----------

    @staticmethod
    def _labels(m: dict) -> Optional[dict]:
        """The map's room-label layer, if it has a usable one: `{"names":
        [...], "cells": [index into names, or -1, per map cell]}`."""
        labels = (m or {}).get("room_labels") or None
        if (not labels or not labels.get("names")
                or len(labels.get("cells") or ()) != m.get("width", 0) * m.get("height", 0)):
            return None
        return labels

    def _note_room(self, pose: dict) -> None:
        """Record the labelled room under the robot's centre, if any, and
        (under a room-feature goal policy) the point on the trail."""
        if getattr(self.goal_policy, "rooms", False):
            if pose.get("map_id") != self._trail_map:
                self._trail_map = pose.get("map_id")
                self._trail, self._trail_keys = [], set()
            key = (round(pose["x_m"] / TRAIL_M), round(pose["y_m"] / TRAIL_M))
            if key not in self._trail_keys:
                self._trail_keys.add(key)
                self._trail.append((pose["x_m"], pose["y_m"]))
        m = self._last_map
        labels = self._labels(m) if m else None
        if labels is None:
            return
        i, j = self._to_cell(m, (pose["x_m"], pose["y_m"]))
        if 0 <= i < m["width"] and 0 <= j < m["height"]:
            k = labels["cells"][j * m["width"] + i]
            if 0 <= k < len(labels["names"]):
                self.rooms_entered.add(labels["names"][k])

    def _room_goal(self, m: dict, rch, now: float, known):
        """A goal into the nearest labelled room not yet entered: the
        reachable cell of it the robot can reach soonest, preferring cells
        whose neighbours within ROOM_INSET_M carry the same label -- so
        nav2's arrival tolerance cannot leave the robot's centre in the
        doorway, outside the room. None when the map has no labels, or every
        labelled room is entered, given up (reached twice without entering,
        or failed `retry.limit` times), set aside, or out of reach."""
        labels = self._labels(m)
        if labels is None:
            return None
        steps = rch.steps
        w, h, res = m["width"], m["height"], m["resolution_m"]
        cells, names = labels["cells"], labels["names"]
        n = max(1, int(math.ceil(ROOM_INSET_M / res)))

        def inset(i, j, k):
            return all(0 <= i + di < w and 0 <= j + dj < h
                       and cells[(j + dj) * w + i + di] == k
                       for di in range(-n, n + 1) for dj in range(-n, n + 1))

        best = {}
        for (i, j), d in steps.items():
            k = cells[j * w + i]
            if not 0 <= k < len(names):
                continue
            name = names[k]
            if (name in self.rooms_entered or self._room_goals_reached.get(name, 0) >= 2
                    or self._room_goals_failed.get(name, 0) >= self.retry.limit):
                continue
            rank = (0 if inset(i, j, k) else 1, d)
            if name not in best or rank < best[name][0]:
                x = m["origin_x_m"] + (i + 0.5) * res
                y = m["origin_y_m"] + (j + 0.5) * res
                if self.retry.available(x, y, now, known):
                    best[name] = (rank, x, y)
        if not best:
            return None
        name, ((_, d), x, y) = min(best.items(), key=lambda kv: kv[1][0][1])
        out = self._send(x, y, "room", now, room=name, path_m=round(d * res, 2))
        if out[0] == "GOAL":
            self._goal["room"] = name
        return out

    def _note_edge_press(self, v: Optional[dict]) -> None:
        """3.260.E: keep the goal's `drop_edge` runs, each as [start, end]:
        the end is its last refusal (the poll's time less the report's
        `age_s`), the start that less `for_s`. A report whose start lies
        within VETO_RESTART_S of a kept run's is that run growing; any
        other is a new run. They outlive the poll that ends the goal (a
        terminal reply carries no `vetoed`), and `_edge_press` judges them
        each on its own (reviews: a long press is not hidden by a short run
        after it, nor kept fresh by later brushes). An unreadable report
        keeps nothing."""
        # 3.260.H: a wall's runs are kept alike, apart (`wall_runs`).
        key = ("edge_runs" if v and v.get("source") == EDGE_SOURCE else
               "wall_runs" if v and v.get("source") in WALL_SOURCES else None)
        if key is None:
            return
        try:
            for_s = float(v["for_s"])
            age_s = float(v.get("age_s") or 0.0)
        except (KeyError, TypeError, ValueError):
            return
        if not (math.isfinite(for_s) and math.isfinite(age_s)) or for_s < 0:
            return
        end = self.clock() - max(0.0, age_s)
        start = end - for_s
        # A wall run keeps its source (3.260.H review), and runs of two
        # sources are never one run.
        src = v.get("source") if key == "wall_runs" else None
        runs = self._goal.setdefault(key, [])
        for run in runs:
            if abs(run[0] - start) <= VETO_RESTART_S and (src is None or run[2] == src):
                run[0], run[1] = min(run[0], start), max(run[1], end)
                return
        runs.append([start, end] if src is None else [start, end, src])
        del runs[:-EDGE_RUNS_KEPT]

    def _edge_press(self, g: dict, at: float, key: str = "edge_runs") -> Optional[tuple]:
        """3.260.E: (press_s, age_s) of the goal's longest `drop_edge` run
        whose own last refusal is within EDGE_RECENT_S of `at`, counted from
        no earlier than the goal's send (review: a run left over from the
        last goal is not this one's); else the latest run's, for the log;
        None with none. 3.260.H: `key` "wall_runs", the same of a wall's."""
        runs = g.get(key)
        if not runs:
            return None
        sent = g.get("sent_at", float("-inf"))
        # (A wall run carries its source third: returned third, 3.260.H.)
        press = [(max(0.0, r[1] - max(r[0], sent)), at - r[1], *r[2:]) for r in runs]
        recent = [p for p in press if p[1] <= EDGE_RECENT_S]
        return max(recent) if recent else max(press, key=lambda p: -p[1])

    def _edge_set_aside(self, g: dict, state: str, press: Optional[tuple],
                        end: Optional[tuple] = None) -> bool:
        """3.260.E: did this unsuccessful goal end pressing a confirmed drop
        edge (`press`, `_edge_press` at the end: EDGE_PRESS_S long, its last
        refusal within EDGE_RECENT_S)? Only `EDGE_KINDS` and `EDGE_STATES`: a
        sighted or remembered target keeps 3.85's three tries, a way out is
        not a place to see, a cancel is not the place's. 3.260.F: the place
        is set aside for the mission (`RetryBook.edge_set_aside`: no
        frontier, view or room goal there again) only when an earlier press
        at the same place was sent from a start at least EDGE_RETRY_FROM_M
        from this goal's; else this press is kept (`edge_pressed`) and False.
        3.260.G: with EDGE_RETRY_FROM_END, from where the earlier press
        ENDED (`end`, the robot's pose at its goal's end, cm) instead.
        The retry book's own entries are charged as before, so a target
        sighted near the place is still approached (review)."""
        if (EDGE_PRESS_S is None or press is None or state not in EDGE_STATES
                or g["kind"] not in EDGE_KINDS or g.get("recall")
                or press[0] < EDGE_PRESS_S or press[1] > EDGE_RECENT_S):
            return False
        place = (g["x_m"], g["y_m"])
        # Compared as logged (cm), so the sweep's shadow, reading `edge_from`
        # off `goal_ended`, decides exactly as this does (review).
        start = _start_cm(g)
        info = {}
        if EDGE_RETRY_FROM_M is not None:
            # The place too as logged (review of G), so the shadow pairs alike.
            at = (round(place[0], 2), round(place[1], 2))
            here = [(f, e) for x, y, f, e in self._edge_presses
                    if math.hypot(x - at[0], y - at[1]) <= self.retry.radius_m]
            refs = [e if EDGE_RETRY_FROM_END else f for f, e in here]
            far = [math.dist(start, r) for r in refs if r is not None and start is not None
                   and math.dist(start, r) >= EDGE_RETRY_FROM_M]
            if not far:
                self._edge_presses.append((at[0], at[1], start, end))
                self._event("edge_pressed", goal=[round(place[0], 2), round(place[1], 2)],
                            kind=g["kind"], state=state, press_s=round(press[0], 2),
                            **({"from": list(start)} if start is not None else {}),
                            **({"end": list(end)} if end is not None else {}))
                return False
            # Under G the distance is this start to an earlier END (review).
            info = {"presses": len(here) + 1, "from_end": bool(EDGE_RETRY_FROM_END),
                    ("start_to_end_m" if EDGE_RETRY_FROM_END else "starts_apart_m"):
                        round(max(far), 2)}
        self.retry.edge_set_aside(*place)
        self._event("edge_set_aside", goal=[round(place[0], 2), round(place[1], 2)],
                    kind=g["kind"], state=state, press_s=round(press[0], 2), **info)
        return True

    def _vetoed_stall(self, pose: dict, now: float) -> bool:
        """3.245: the robot server has been refusing nav2's twists for
        VETO_STALL_S (one unbroken run, counted from no earlier than this
        goal's send), and the robot has not made STALL_M of progress since
        the run began or it last moved. A new run (its start moved by more
        than VETO_RESTART_S) starts the check again; no run, an unusable pose
        or an unreadable `for_s` decides nothing."""
        g = self._goal
        v = g.get("vetoed")
        try:
            for_s = float(v["for_s"]) if v else None
            age_s = float(v.get("age_s") or 0.0) if v else 0.0
        except (AttributeError, KeyError, TypeError, ValueError):
            for_s = None
        if (for_s is None or not math.isfinite(for_s) or not math.isfinite(age_s)
                or not pose.get("usable")):
            g.pop("veto_anchor", None)
            return False
        start = now - age_s - for_s
        # (x, y, the run's start, since when it has made no progress). Never
        # before this goal was sent: a run older than the goal is not its
        # own (review: a goal sent within a second of the last one's refusals).
        anchor = g.get("veto_anchor")
        if anchor is None or abs(anchor[2] - start) > VETO_RESTART_S:
            since = max(start, g.get("sent_at", start))
            anchor = g["veto_anchor"] = (pose["x_m"], pose["y_m"], start, since)
        if math.hypot(pose["x_m"] - anchor[0], pose["y_m"] - anchor[1]) >= STALL_M:
            g["veto_anchor"] = (pose["x_m"], pose["y_m"], anchor[2], now)   # it moved: from here
            return False
        if now - anchor[3] < VETO_STALL_S:
            return False
        g["veto_why"] = f"refused {for_s:.1f} s ({v.get('source') or 'safety'})"
        g["veto_source"] = v.get("source")          # 3.260.H: a wall press?
        self._event("veto_stall", for_s=round(for_s, 2), source=v.get("source"),
                    n=v.get("n"), pose=pose)
        return True

    def _felt_stall(self) -> bool:
        """3.263: the wheels claim travel the pose does not show
        (`brain/felt.py` `SlipWatch`, over this goal's ticks): stuck against
        something the lidar passes over. Marks it ahead of the bumper (nav2
        does not reverse: `allow_reversing: false`) and ends the goal
        `stalled` at once. Off, or odometry the body cannot give, decides
        nothing."""
        if getattr(self, "felt", None) is None:
            return False
        # The wheels and the world read together, now: the tick's own pose
        # was read before the goal poll, which can be a second old (the
        # sweep's nav2 drives inside that poll; review of the first runs).
        odo, pose = self._odo_pose()
        now = self.clock()
        verdict = self.felt.sample(now, odo, pose)
        if verdict is None:
            return False
        g = self._goal
        mark = self._mark_felt(pose, self._travel_sign(), now, during="goal", **verdict)
        g["felt"] = mark
        g["veto_why"] = (f"felt: the wheels {verdict['wheel_m']:.2f} m, the pose "
                         f"{verdict['world_m']:.2f} m in {verdict['span_s']:.1f} s")
        return True

    def _held_stall(self, pose: dict, now: float) -> bool:
        """3.230.C: the robot server reports this goal's wheels driven and
        held (`held`, `robot/hold_run.py`): a setpoint delivered, the wheels
        still, for HOLD_S. Traction, so a place, not a fault: marked as a felt
        obstacle ahead of the bumper (astern for a held backup) and the goal
        ended `stalled` at once. A hold the route did not deliver is a fault:
        recorded once, never marked, and left to the other rules. Off, an
        unusable pose or no report decides nothing."""
        if not getattr(self, "held_on", False):
            return False
        g = self._goal
        h = g.get("held")
        if not h or not pose.get("usable"):
            return False
        if h.get("verdict") != "traction" or not h.get("delivered", True):
            if not g.get("held_fault"):
                g["held_fault"] = True
                self.held_faults += 1
                self._event("held_fault", verdict=h.get("verdict"), held=h, pose=pose)
                logger.warning("held: the wheels are held but the setpoint was not "
                               "delivered (%s): a fault, not marked", h.get("verdict"))
            return False
        sign = -1.0 if (_num_or(h.get("setpoint_m_s"), 1.0) < 0) else 1.0
        if self._held_at_target(pose, sign):
            return False         # what holds it may be the target: left to the other rules
        self.held_events += 1
        if sign > 0 and self._climb_ok(pose):
            # 3.230.C: one climb before the mark; `_goal_ended` queues it.
            g["climb"] = self._climb_queue(pose, now, during="goal", held=h)
            g["veto_why"] = (f"held: setpoint {h.get('setpoint_m_s')} m/s delivered, the "
                             f"wheels {h.get('wheel_m')} m in {h.get('for_s')} s; one climb")
            return True
        mark = self._mark_felt(pose, sign, now, during="goal", cause="held",
                               for_s=h.get("for_s"), setpoint_m_s=h.get("setpoint_m_s"),
                               wheel_m=h.get("wheel_m"), clearance_cm=h.get("clearance_cm"),
                               clearance_source=h.get("clearance_source"))
        g["felt"] = mark
        g["veto_why"] = (f"held: setpoint {h.get('setpoint_m_s')} m/s delivered, the wheels "
                         f"{h.get('wheel_m')} m in {h.get('for_s')} s")
        return True

    def _verb_held(self, action: str, result=None, refusal: Optional[str] = None,
                   speed=50) -> None:
        """3.230.C: one of explore's own straight moves the wheels did not
        carry out -- the body's verb ended `stalled` (3.35, direct), or the
        ROS path's "the wheels did not carry it out" -- with the way it went
        open past the bar the safety layer vetted it at (its own speed's)
        plus FORWARD_GAIN_CM now (a vet stop leaves it under that, C4 (ii)):
        marked ahead (astern for a REVERSE). Never raises."""
        if getattr(self, "_climbing", False):
            return                             # 3.230.C: `_do_climb` judges its own push
        try:
            stalled = (isinstance(result, dict) and result.get("stopped_short") == "stalled")
            ros = bool(refusal) and "did not carry it out" in refusal
            if not (stalled or ros):
                return
            cm, source = (self.safety.forward_clearance() if action == "FORWARD"
                          else self.safety.reverse_clearance())
            v = verb_speed_m_s(speed, self.body.verbs.step_m)
            bar = self.safety.required_clearance_cm(v, v <= CREEP_M_S)
            if cm is not None and cm < max(bar, self.safety.min_distance_cm) + FORWARD_GAIN_CM:
                return                         # near the vet's line: the vet's, not a hold
            pose = self._pose()
            if not pose.get("usable"):
                return
            if self._held_at_target(pose, 1.0 if action == "FORWARD" else -1.0):
                return
            self.held_events += 1
            if action == "FORWARD" and self._climb_ok(pose):
                # 3.230.C: one climb before the mark, ahead of what was queued.
                info = self._climb_queue(pose, self.clock(), during=action)
                self._pending.insert(0, ("CLIMB", None, None, info))
                return
            self._mark_felt(pose, 1.0 if action == "FORWARD" else -1.0, self.clock(),
                            during=action, cause="held", clearance_cm=cm,
                            clearance_source=source, by="stalled" if stalled else "ros")
        except Exception:  # noqa: BLE001 -- steering only
            logger.warning("held: a straight move could not be judged", exc_info=True)

    def _held_way_open(self, action: str, speed=50) -> bool:
        """Whether the way `action` goes is open past the bar at its speed
        plus FORWARD_GAIN_CM now (`_verb_held`'s test). Asked before the move
        too (bug pass): something that crossed ahead, stopped the move and
        left reads open only after it, never before AND after."""
        try:
            cm, _ = (self.safety.forward_clearance() if action == "FORWARD"
                     else self.safety.reverse_clearance())
            v = verb_speed_m_s(speed, self.body.verbs.step_m)
            bar = self.safety.required_clearance_cm(v, v <= CREEP_M_S)
        except Exception:  # noqa: BLE001 -- unknown: not open
            return False
        return cm is None or cm >= max(bar, self.safety.min_distance_cm) + FORWARD_GAIN_CM

    def _held_at_target(self, pose: dict, sign: float) -> bool:
        """3.230.C (review): the place a hold would be marked is within
        APPROACH_STANDOFF_M of the target's live sighting or approach: a
        low target (a slipper) may be what holds the wheels, and neither a
        mark over it nor a climb onto it is wanted."""
        try:
            x, y = felt_mod.felt_point(pose, sign, felt_mod.felt_ahead_m(self.body.footprint.length_m))
        except (KeyError, TypeError, ValueError):
            return False
        for t in (self._approach, self._last_seen):
            if t is not None and math.hypot(t[0] - x, t[1] - y) <= APPROACH_STANDOFF_M:
                return True
        return False

    def _climb_ok(self, pose: dict) -> bool:
        """3.230.C: a climb may be queued here -- on, the pose usable, no
        climb before within CLIMB_PLACE_M this mission (C6), and the way
        ahead open past the bar at the climb's speed plus CLIMB_LENGTH_M
        (C7; the safety layer vets the move itself again)."""
        if not (getattr(self, "climb_on", False) and pose.get("usable")):
            return False
        here = (pose["x_m"], pose["y_m"])
        if any(math.hypot(here[0] - c[0], here[1] - c[1]) < CLIMB_PLACE_M for c in self._climbs):
            return False
        return self._climb_clear()

    def _climb_clear(self) -> bool:
        """C7: the forward clearance unbounded or at least the bar at the
        climb's speed plus CLIMB_LENGTH_M."""
        try:
            cm, _ = self.safety.forward_clearance()
            bar = self.safety.required_clearance_cm(verb_speed_m_s(CLIMB_SPEED, self.body.verbs.step_m))
        except Exception:  # noqa: BLE001 -- unknown: no climb on a guess
            return False
        return cm is None or cm >= bar + CLIMB_LENGTH_M * 100.0

    def _climb_queue(self, pose: dict, now: float, **info) -> dict:
        """Record a climb at this place (the place is spent now, whatever
        follows) and return what the CLIMB item carries."""
        self._climbs.append([pose["x_m"], pose["y_m"], now, None])
        self._event("climb_queued", pose=pose, n=len(self._climbs), **info)
        return {"n": len(self._climbs) - 1, "pose": pose, **info}

    def _do_climb(self, item):
        """3.230.C: the one push (`CLIMB_SPEED`, `CLIMB_DURATION_S`) through
        `_verb` -- the hazard gate and the safety layer as any move. Crossed,
        the robot goes on; not, the hold is marked (ahead), a goal's place
        charged as 3.263's felt goal is, and the escape queued."""
        _tag, target, kind, info = item
        odo0, p0 = self._odo_pose()
        start = info.get("pose") or p0
        # Review: only from the lip it was queued at, and only with the way
        # still open (C7); else no push, and the hold is marked as below.
        here_ok = (p0.get("usable") and start.get("usable") and math.hypot(
            p0["x_m"] - start["x_m"], p0["y_m"] - start["y_m"]) <= CLIMB_AT_M)
        if here_ok and self._climb_clear():
            self._climbing = True          # the climb is judged here, not by _verb_held
            try:
                out = self._verb("FORWARD", speed=CLIMB_SPEED, duration=CLIMB_DURATION_S)
            finally:
                self._climbing = False
            if out[0] == "WAIT":
                self._requeue("FORWARD", item)
                return out
        else:
            out = ("FORWARD", False, "climb not sent: moved off the lip or the way closed")
        odo1, pose = self._odo_pose()
        try:
            moved = float(odo1["distance_m"]) - float(odo0["distance_m"])
        except (KeyError, TypeError, ValueError):
            moved = 0.0
        # Review: wheels spinning on the lip count path the body never made;
        # the world's pose must move too (half the bar: SLAM lags), when usable.
        world_m = (math.hypot(pose["x_m"] - p0["x_m"], pose["y_m"] - p0["y_m"])
                   if pose.get("usable") and p0.get("usable") else None)
        stalled = isinstance(out[2], dict) and out[2].get("stopped_short") == "stalled"
        crossed = (bool(out[1]) and not stalled and moved >= CLIMB_CROSSED_M
                   and (world_m is None or world_m >= CLIMB_CROSSED_M / 2.0))
        rec = self._climbs[info["n"]] if 0 <= info.get("n", -1) < len(self._climbs) else None
        if rec is not None:
            rec[3] = crossed
        self._event("climb", crossed=crossed, executed=bool(out[1]), moved_m=round(moved, 3),
                    stalled=stalled, during=info.get("during"), pose=pose,
                    detail=str(out[2])[:120])
        logger.info("climb: %s (%.3f m%s)", "crossed" if crossed else "held",
                    moved, ", stalled" if stalled else "")
        if crossed:
            self.last_event = "held at a low step; one climb crossed it"
            return out
        now = self.clock()
        mark = None
        at = start if start.get("usable") else pose     # the lip, where it was held
        if at.get("usable"):
            mark = self._mark_felt(at, 1.0, now, during="climb", cause="held", climbed=True)
        goal = info.get("goal")
        if target is not None:
            # Charged as 3.263's felt goal is (`_goal_ended`): the place, its
            # held book, the room; `_felt_goals` keyed on the GOAL's point
            # (an approach's standoff), which `_through_felt` compares.
            self.retry.fail(target[0], target[1], now, known=self._known_at)
            self._wedged.append(target)
            self._note_held(target, False)
            if goal is not None:
                self._room_failed(goal)
                if mark is not None:
                    self._felt_goals.append([goal["x_m"], goal["y_m"], *mark, now])
        self._queue_escape("held", charged=True, climbed=True)
        self.last_event = "held at a low step; the climb did not cross; marked, backing out"
        return out

    def _travel_sign(self) -> float:
        """-1 when the wheels turn backwards now (nav2's BackUp recovery
        drives astern inside a goal; review), else +1 -- forward is nav2's
        only way otherwise (`allow_reversing: false`), and a body that
        cannot say is taken as forward."""
        try:
            ws = self.robot.get_wheel_state() or {}
            v = (float(ws["left"]["velocity_rad_s"]) + float(ws["right"]["velocity_rad_s"])
                 if ws.get("usable") else 0.0)
        except Exception:  # noqa: BLE001 -- unknown: forward
            v = 0.0
        return -1.0 if v < 0 else 1.0

    def _mark_felt(self, pose: dict, sign: float, now: float, **info) -> tuple:
        """3.263: a hazard (source "felt", `felt_mod.FELT_TTL_S`) just ahead
        of the bumper, astern for `sign` -1, published to explore's zones and
        nav2 at once (an escape's moves this tick consult it). Steers only."""
        x, y = felt_mod.felt_point(pose, sign, felt_mod.felt_ahead_m(self.body.footprint.length_m))
        if self.hazards is None:
            self.hazards = hazards_mod.HazardList()
        if self._hazard_map is None:
            self._hazard_map = pose.get("map_id")     # the frame this mark is in (nav2's post)
        zones = self.hazards.zones(now)
        centre = lambda z: ((z["x0"] + z["x1"]) / 2.0, (z["y0"] + z["y1"]) / 2.0)
        # Another source's hazard already over the point holds it, its life
        # left alone (review: a refresh would stretch a 300 s sock to 600).
        other = next((centre(z) for z in zones
                      if z.get("source") not in (felt_mod.SOURCE, hazards_mod.LIP_SOURCE)
                      and z["x0"] <= x <= z["x1"] and z["y0"] <= y <= z["y1"]), None)
        # The same thing felt again from another side refreshes the felt mark
        # it already has (FELT_MERGE_M): marks spread across a bumper's width
        # each would close a passage one mark leaves open (the sweep's first
        # runs: three marks round one board walled off scaled_house's middle).
        near = [centre(z) for z in zones if z.get("source") == felt_mod.SOURCE
                and math.hypot(centre(z)[0] - x, centre(z)[1] - y) <= felt_mod.FELT_MERGE_M]
        if other is not None:
            x, y = other
            new = False
        else:
            if near:
                x, y = min(near, key=lambda p: math.hypot(p[0] - x, p[1] - y))
            # 3.230.D: a held verdict's mark is labelled so (nav2's wider disc);
            # one on a slip mark already there upgrades it.
            label = (hazards_mod.HELD_LABEL if info.get("cause") == "held"
                     and self._keeping() else "felt")
            new = self.hazards.add(x, y, now, felt_mod.SOURCE, label, ttl_s=felt_mod.FELT_TTL_S)
            if not new and label == hazards_mod.HELD_LABEL:
                self.hazards.relabel(x, y, label, source=felt_mod.SOURCE)
        self.felt_events += 1
        self.felt_marks += int(new)
        self._event("felt", x_m=round(x, 3), y_m=round(y, 3), new=new,
                    way="ahead" if sign >= 0 else "astern", pose=pose, **info)
        logger.info("felt: stuck with the wheels %s (%s); marked (%.2f, %.2f)",
                    "held" if info.get("cause") == "held" else "turning",
                    ", ".join(f"{k} {v}" for k, v in info.items()), x, y)
        if info.get("cause") == "held":
            self._save_held(x, y, pose)
        self._publish_hazards(now, pose)
        return (x, y)

    # ---------- 3.260.L: the lip the robot was refused at ----------

    def _in_lip(self, x_m: float, y_m: float) -> bool:
        """Is this place inside a live lip mark's zone, grown by the half-width?"""
        return any(z.get("source") == hazards_mod.LIP_SOURCE
                   and nogo.inside(z, x_m, y_m, self.zone_grow_m) for z in self._hazard_zones)

    def _lip_hold(self, x_m: float, y_m: float, gx: float, gy: float) -> None:
        self.retry.lip_aside_m = lips_mod.ASIDE_M
        if (x_m, y_m, gx, gy) not in self.retry.lip_aside:
            self.retry.lip_aside.append((x_m, y_m, gx, gy))

    def _lips_live(self) -> bool:
        return self.hazards is not None and self.hazards.has(hazards_mod.LIP_SOURCE)

    def _lip_clear_points(self) -> list:
        if self.lip_clear_of is None:
            return []
        try:
            return list(self.lip_clear_of() or ())
        except Exception:  # noqa: BLE001 -- no dock known: nothing to keep clear of
            return []

    def _mark_lip(self, press_s: float, now: float) -> int:
        """Mark the remembered edge the robot is refused at as lip hazards and
        tell explore's zones and nav2 at once, as a felt mark does. 1 when the
        edge ahead was not marked, 0 when it was (a live lip within STEP_M of
        its nearest point; refreshed); -1 when the brain's floor memory holds no edge ahead, or
        cannot be read (nothing marked, logged). Steers only."""
        pose = self._pose()
        try:
            points = lips_mod.edge_points(self.safety, pose) if pose.get("usable") else []
        except Exception as exc:  # noqa: BLE001 -- steering only: no mark
            logger.warning("lips: the floor memory could not be read (%s); none marked", exc)
            points = []
        if not points:
            self.lip_none += 1
            self._event("lip_none", pose=pose, press_s=round(press_s, 2))
            logger.info("lips: refused at a drop's edge with no edge remembered; none marked")
            return -1
        if self.hazards is None:
            self.hazards = hazards_mod.HazardList()
        if self._hazard_map is None:
            self._hazard_map = pose.get("map_id")
        known = any(math.hypot((z["x0"] + z["x1"]) / 2.0 - points[0][0],
                               (z["y0"] + z["y1"]) / 2.0 - points[0][1]) <= lips_mod.STEP_M
                    for z in self.hazards.zones(now) if z["source"] == hazards_mod.LIP_SOURCE)
        new = sum(self.hazards.add_lip(x, y, now)
                  for x, y in reversed(points[:hazards_mod.LIP_CAP]))   # the nearest last: kept longest
        self.lip_marks += new
        self.lip_events += 1
        self._event("lip", pose=pose, press_s=round(press_s, 2), new=new, n=len(points),
                    points=[[round(x, 2), round(y, 2)] for x, y in points[:hazards_mod.LIP_CAP]])
        self._publish_hazards(now, pose)
        return 0 if known else 1

    def _drop_lips(self, why: str, now: float) -> bool:
        """Drop every lip mark and post the set; False with none alive."""
        if not self._lips_live():
            return False
        gone = self.hazards.drop_where(lambda x, y, src: src == hazards_mod.LIP_SOURCE)
        self.retry.lip_aside = []
        for x, y in self._lip_charged:       # review: or the places stay dropped for the marks' sake
            self.retry.forgive(x, y)
        self._lip_charged = []
        self.lip_released += 1
        self.lip_events += 1
        self._event("lips_released", why=why, n=len(gone))
        self._publish_hazards(now, self._pose())
        return True

    def _let_go_lips(self, why: str, now: float) -> bool:
        """Before a search ends, or an escape is charged as boxed in: once a
        mission the marks go, so none of them ends a search that would go on."""
        if not self.lips_on or self._lips_let_go or not self._drop_lips(why, now):
            return False
        self._lips_let_go = True
        self.last_event = f"{why} with lip marks up; dropped them, searching on"
        return True

    def lips_go_home(self) -> None:
        """The runner: a trip home begins (`agent.step()` does not run in it).
        The marks stay. Called under the runner's lock: nothing is read or sent."""
        if self.lips_on:
            self._home_lips = "fresh"
            self._nav_lost = self._lips_live()      # posted again on the first step, clear of the dock

    def lips_home_step(self) -> None:
        """Each step of the trip home: the brain's floor memory kept at the
        robot's pose, and nav2's set posted again when it is due (the robot
        out of a disc it stood in, a lost post, every NAV_RESEND_S)."""
        try:
            self.safety.drop_clearance(+1)
        except Exception as exc:  # noqa: BLE001 -- steering only: the memory waits for the next read
            logger.debug("lips: the floor memory not read on the way home: %s", exc)
        if self.hazards is not None and (len(self.hazards) or self._nav_lost):
            self._publish_hazards(self.clock(), self._pose())

    def lips_home_failed(self, press_s: float) -> bool:
        """A goal of the trip home failed, after `press_s` seconds of
        `drop_edge` refusals (0: none). The trip's first refusal at an edge
        not yet marked marks it; one with no edge remembered marks nothing and
        drops nothing. Any other failure, or a second refusal, posts the set
        without lips, once a trip. True when the marks were dropped."""
        if not self.lips_on or self._home_lips not in ("fresh", "refused"):
            return False
        now = self.clock()
        if press_s >= lips_mod.PRESS_S and self._home_lips == "fresh":
            self._home_lips = "refused"
            if self._mark_lip(press_s, now) != 0:
                return False              # marked, or no edge remembered: not the marks' failure
        self._home_lips = "released"
        return self._drop_lips("home", now)

    def lip_stats(self) -> Optional[dict]:
        """3.260.L's counts for the mission's status, or None when off."""
        if not getattr(self, "lips_on", False):
            return None
        return {"marks": self.lip_marks, "none": self.lip_none, "aside": self.lip_aside_n,
                "released": self.lip_released, "free_escapes": self.lip_free_escapes}

    def _held_r_m(self) -> float:
        """3.230.D: a held disc's radius for this body (`hazards.held_keepout_r_m`)."""
        return hazards_mod.held_keepout_r_m(self.body.footprint)

    def _keeping(self) -> bool:
        """3.230.D is on: `held_keep` under `held_on`."""
        return bool(getattr(self, "held_on", False) and getattr(self, "held_keep", False))

    def _save_held(self, x: float, y: float, pose: dict) -> None:
        """3.230.D: a held mark saved with the map the pose names (its
        `frame_id`), once a place a mission, through `held_sink`. No sink, no
        saved map or `held_on` off: nothing. A failure is logged once a
        mission and changes nothing else (the mark still steers this one)."""
        sink = self.held_sink
        frame = pose.get("frame_id")
        if sink is None or not self._keeping() or not frame:
            return
        if any(math.hypot(x - a, y - b) <= felt_mod.FELT_MERGE_M for a, b in self._held_saved):
            return
        try:
            reply = sink(frame, add=[(x, y)], drop=[], reach_m=self._held_r_m()) or {}
        except Exception as exc:  # noqa: BLE001 -- steering only: the mark lives this mission
            self.held_save_failed += 1
            if self.held_save_failed == 1:
                logger.warning("held: mark at (%.2f, %.2f) not saved with %s (%s)", x, y, frame, exc)
            self._event("held_not_saved", x_m=round(x, 3), y_m=round(y, 3), reason=str(exc)[:120])
            return
        self._held_saved.append((x, y))
        added = list(reply.get("added") or ())
        self.held_saved += len(added)
        self._event("held_saved", x_m=round(x, 3), y_m=round(y, 3), frame_id=frame, added=added,
                    capped=list(reply.get("capped") or ()))

    def _drop_covered_held(self, pose: dict, now: float) -> None:
        """3.230.D (D4): a zone the robot saved that the chassis now covers
        (its centre under the body, 3.252's rule) was not there to hold the
        wheels: dropped from the store, so the next mission on the map has
        it no more. This mission keeps it, as the runner's set, the robot
        server's copy and the bridge do (review: dropped here alone, explore
        and nav2 would disagree about it). A failed drop is tried again after
        NAV_RESEND_S, warned once a mission."""
        sink = self.held_sink
        if (sink is None or not self._keeping() or not pose.get("frame_id")
                or now < self._held_drop_retry_at):
            return
        with self._zones_lock:
            robots = [z for z in self._user_zones
                      if z.get("by") == "robot" and z["id"] not in self._held_dropped]
        if not robots:
            return
        body = _chassis(pose["x_m"], pose["y_m"], pose["heading_deg"], self.body.footprint)
        covered = {z["id"] for z in robots
                   if self._under_body((z["x0"] + z["x1"]) / 2.0, (z["y0"] + z["y1"]) / 2.0, body)}
        # Two ticks running (bug pass): one bad pose must not delete a saved zone.
        gone = sorted(covered & self._held_covered)
        self._held_covered = covered
        if not gone:
            return
        try:
            sink(pose["frame_id"], add=[], drop=gone)
        except Exception as exc:  # noqa: BLE001 -- tried again after NAV_RESEND_S
            self._held_drop_retry_at = now + hazards_mod.NAV_RESEND_S
            self.held_save_failed += 1
            if self.held_save_failed == 1:
                logger.warning("held: covered zone(s) %s not dropped (%s)", gone, exc)
            return
        self._held_dropped.update(gone)
        self.held_zones_dropped += len(gone)
        self._event("held_zone_dropped", ids=gone, pose=pose)

    def _felt_live(self, x: float, y: float, now: float) -> bool:
        """A felt mark at (x, y) is still on the list (not expired, not swept)."""
        return self.hazards is not None and any(
            abs(hx - x) < 1e-6 and abs(hy - y) < 1e-6 for hx, hy, _ in self.hazards.live(now))

    def _felt_entry(self, x_m: float, y_m: float):
        return next((e for e in self.retry.entries
                     if math.hypot(e.x_m - x_m, e.y_m - y_m) <= self.retry.radius_m), None)

    def _felt_charge_ok(self, x_m: float, y_m: float) -> bool:
        """Review: the re-send refusal may charge the place a failure only
        while that charge would not reach the retry limit."""
        e = self._felt_entry(x_m, y_m)
        return (e.failures if e is not None else 0) + 1 < self.retry.limit

    def _felt_cool(self, x_m: float, y_m: float, now: float) -> None:
        """The place cools again from now, its failures unchanged."""
        e = self._felt_entry(x_m, y_m)
        if e is not None:
            e.last_t = now

    def _through_felt(self, x_m: float, y_m: float, now: float) -> Optional[tuple]:
        """3.263: the fresh felt mark a goal at (x_m, y_m) would be sent
        straight across -- the goal within the retry radius of one that ended
        felt, its segment from the robot within the chassis' half-width of
        that goal's mark, the mark younger than FELT_FRESH_S and still live --
        or None."""
        self._felt_goals = [f for f in self._felt_goals if now - f[4] < felt_mod.FELT_FRESH_S]
        if not self._felt_goals:
            return None
        pose = self._pose()
        if not pose.get("usable"):
            return None
        here = (pose["x_m"], pose["y_m"])
        for gx, gy, mx, my, _t in self._felt_goals:
            if (math.hypot(x_m - gx, y_m - gy) <= self.retry.radius_m
                    and self._felt_live(mx, my, now)
                    and felt_mod.crosses(here, (x_m, y_m), (mx, my), self.hazards.half_m,
                                         self.body.footprint.width_m / 2.0)):
                return (mx, my)
        return None

    def felt_stats(self) -> Optional[dict]:
        """3.263's counts for the mission's status, or None when off (both
        3.263's slip and 3.230.C's hold)."""
        held = getattr(self, "held_on", False)
        if getattr(self, "felt", None) is None and not held:
            return None
        return {"events": self.felt_events, "marks": self.felt_marks,
                "resends_refused": self.felt_resends_refused,
                **({"held": self.held_events, "held_faults": self.held_faults} if held else {})}

    def _stalled(self, pose: dict, now: float) -> bool:
        """3.83: no STALL_M of progress over the last STALL_S of this goal.
        The anchor moves on whenever the robot gets STALL_M from it, so a
        slow goal that keeps moving is never cut; an unusable pose decides
        nothing."""
        g = self._goal
        if not pose.get("usable"):
            g["gap"] = True
            return False
        if g.pop("gap", False):
            # Back from a bridge or pose outage (3.83 review): the window
            # starts again here, or a gap over STALL_S would read as a wedge.
            g["anchor"] = (pose["x_m"], pose["y_m"], now)
            return False
        anchor = g.get("anchor")
        if anchor is None:
            # From where and when the goal began; without a start pose, now.
            anchor = g["anchor"] = ((*g["from"], g["sent_at"]) if g.get("from")
                                    else (pose["x_m"], pose["y_m"], now))
        if math.hypot(pose["x_m"] - anchor[0], pose["y_m"] - anchor[1]) >= STALL_M:
            g["anchor"] = (pose["x_m"], pose["y_m"], now)
            return False
        return now - anchor[2] >= STALL_S

    def set_aside(self) -> None:
        """3.156.D7e: the mission went to charge and comes back. The goal it
        was on was ended by that, not by the place: forgotten, uncounted;
        everything learned stays."""
        g, self._goal = self._goal, None
        place = (g or {}).get("recall")
        if place is not None and place not in self.recall and not any(
                math.hypot(place[0] - q[0], place[1] - q[1]) <= self.retry.radius_m
                for q in self._refused_at):
            # 3.175.E review: a recall goal ended by charging is uncounted too;
            # its place was popped on send, so it goes back first.
            self.recall.insert(0, place)
        self._approach = None           # or a re-sighting there sends no approach goal
        self._pending = []
        self._local_wait_since = None
        self._withdraw_ask("superseded: the robot went to charge")

    def _goal_ended(self, state: str, now: float) -> None:
        g, self._goal = self._goal, None
        pose = self._pose()
        moved = (round(math.hypot(pose["x_m"] - g["from"][0], pose["y_m"] - g["from"][1]), 2)
                 if g.get("from") and pose.get("usable") else None)
        # 3.260.E: judged on the clock now, not the tick's `now`: the last
        # press was read by this tick's poll, after it (review).
        press = self._edge_press(g, self.clock())
        end = _pose_cm(pose)
        # 3.260.H: ended pressing a wall -- through a veto stall at one, or
        # with a wall run of WALL_PRESS_S live at the end (E's press test: a
        # navigator that aborts its own goal while the wall holds it).
        wall_press = self._edge_press(g, self.clock(), "wall_runs")
        wall = (state in EDGE_STATES and g["kind"] in EDGE_KINDS and not g.get("recall")
                and (g.get("veto_source") in WALL_SOURCES
                     or (wall_press is not None and wall_press[0] >= WALL_PRESS_S
                         and wall_press[1] <= EDGE_RECENT_S)))
        self._event("goal_ended", pose=pose, kind=g["kind"], state=state,
                    goal=[round(g["x_m"], 2), round(g["y_m"], 2)],
                    seconds=round(now - g["sent_at"], 1), moved_m=moved,
                    **({"wall_press": (g.get("veto_source") if g.get("veto_source") in WALL_SOURCES
                                       else wall_press[2]),
                        "wall_end": (list(end) if end is not None else None)} if wall else {}),
                    **({"edge_press_s": round(press[0], 2),
                        "edge_press_age_s": round(press[1], 2),
                        # 3.260.F: the goal's start, so a reader shadows the rule
                        "edge_from": (list(_start_cm(g)) if g.get("from") else None),
                        # 3.260.G: where it ended (the lip), so a reader shadows G
                        "edge_end": (list(end) if end is not None else None)}
                       if press else {}))
        pressed = press is not None and press[0] >= lips_mod.PRESS_S and press[1] <= EDGE_RECENT_S
        if getattr(self, "lips_on", False) and pressed and state != "succeeded":
            self._mark_lip(press[0], now)      # 3.260.L: before the next goal is chosen
        if g.get("look_at"):
            # Looked for or not, a patch is visited once: an unseen corner
            # the camera cannot get a line to must not loop the search.
            self._looked.append(g["look_at"])
        if state == "succeeded":
            self.last_event = f"reached {g['kind']} goal"
            self.goals_reached.append([round(g["x_m"], 2), round(g["y_m"], 2), g["kind"]])
            if g.get("room"):
                if pose.get("usable"):
                    self._note_room(pose)
                if g["room"] not in self.rooms_entered:
                    self._room_goals_reached[g["room"]] = (
                        self._room_goals_reached.get(g["room"], 0) + 1)
            if g["kind"] == "frontier":
                self._reached.append((g["x_m"], g["y_m"]))
                self._pending = list(LOOK_AROUND)
            elif g["kind"] == "small_room":
                self._pending = list(LOOK_AROUND)       # 3.173.B: looked at as a frontier is
            elif g["kind"] == "approach" and g.get("target"):
                # nav2 takes no heading: turn to face what we came for. And if
                # that still does not settle it, the next sighting may send
                # another approach from here.
                self._pending = [("FACE", g["target"], 90, False, True)]
                self._approach = None
                if g.get("from") and pose.get("usable") and math.hypot(
                        pose["x_m"] - g["from"][0], pose["y_m"] - g["from"][1]) < STUCK_MOVED_M:
                    # 3.191: reached without leaving -- the band cell was the
                    # robot's own. Uncharged, 3.70.M2's k 19 sent it again
                    # every other tick, 4,657 times.
                    if self._at_target(*g["target"]):
                        # In the band: kept on record, as `_send_approach`
                        # keeps a sighting inside the standoff, so the next
                        # frame takes that same path -- close-in (3.80.G) or
                        # in sight and unfound (3.106) -- rather than a goal again.
                        self._approach = g["target"]
                    else:
                        # Just outside it (k 19: 0.70 m): no progress, so a
                        # retry failure of the sighting (cooled, dropped at
                        # RETRY_LIMIT).
                        self.retry.fail(g["target"][0], g["target"][1], now, known=self._known_at)
            elif g.get("recall"):
                # 3.172 F5: a remembered place, not a sighting: a refused turn
                # gives up the look, never counts against the place.
                self._pending = [("FACE", g["recall"])]
            elif g.get("look_at"):
                self._pending = [("FACE", g.get("face") or g["look_at"])]
            return
        target = g.get("target") or (g["x_m"], g["y_m"])
        self.goals_failed += 1
        no_plan = (getattr(self, "lips_on", False) and not pressed
                   and state in ("aborted", "rejected") and self._lips_live())    # 3.260.L
        if g.get("climb"):
            # 3.230.C: held at a low step with the way open: one climb first;
            # its failure charges the place and backs out (`_do_climb`).
            if g["kind"] == "approach":
                self._approach = None
            self._pending = [("CLIMB", target, g["kind"], {**g["climb"], "goal": g})]
            self.last_event = f"{g['kind']} goal held at a low step; one climb"
            logger.info(self.last_event)
            return
        edge = self._edge_set_aside(g, state, press, end)
        if wall and WALL_RETRY_FROM_M is not None:
            self.retry.note_wall_end(target[0], target[1], end)
        # 3.85 at merge: with 3.80.G's close-in (perception sightings), an
        # approach stalled with the robot already in the band is a plain
        # failure (one retry failure), as its timeout was before the stall
        # cut -- not the escape, which backs and turns it away from the
        # target. Unless known never to have left: one wedged at its start
        # still backs out (dev's never-left rule, below; an unknown start is
        # not read as never-left, as there).
        never_left = bool(g.get("from") and pose.get("usable") and math.hypot(
            pose["x_m"] - g["from"][0], pose["y_m"] - g["from"][1]) < STUCK_MOVED_M)
        in_band = (state == "stalled" and g["kind"] == "approach" and not never_left
                   and not g.get("felt")                     # 3.263: held by a thing: back out
                   and self.sight_from == "perception" and self._at_target(*target))
        if not in_band and (state == "stalled" or (g.get("from") and pose.get("usable") and math.hypot(
                pose["x_m"] - g["from"][0], pose["y_m"] - g["from"][1]) < STUCK_MOVED_M)):
            # It never left (or, 3.83, stopped making progress on the way):
            # the robot is wedged, not the place unreachable.
            # Do not hold it against the place -- once. A place that wedges
            # it AGAIN is one the robot cannot leave for: 3.38's acceptance
            # run sent one living-room goal eleven times, each wedged against
            # an armchair, until the mission's time ran out.
            again = any(math.hypot(target[0] - wx, target[1] - wy) < self.retry.radius_m
                        for wx, wy in self._wedged)
            # 3.85: a stall after the robot got under way is the place's
            # failure at once -- the breakfast trap frontier was sent three
            # times under the first-wedge forgiveness. Never-left keeps it.
            left = (g.get("from") is not None and pose.get("usable") and math.hypot(
                pose["x_m"] - g["from"][0], pose["y_m"] - g["from"][1]) >= STUCK_MOVED_M)
            again = again or (state == "stalled" and left)
            # 3.260.E: set aside at its drop edge -- the place's failure, not
            # a wedge to forgive (review: the room is charged too).
            again = again or edge
            # 3.196 D2: refused at once beside a zone, unmoved, is the place
            # the navigator cannot plan to (val:15: three places round one
            # zone, each forgiven once as a wedge), not a wedge.
            again = again or (state in ("aborted", "rejected") and not left
                              and self._near_zone(g["x_m"], g["y_m"], pose))
            if g.get("felt"):
                # 3.263: held by something the lidar passes over: the place
                # failed at once, however far the robot got, and it is not
                # sent straight across that mark while the mark is fresh.
                again = True
                self._felt_goals.append([g["x_m"], g["y_m"], *g["felt"], now])
            self._wedged.append(target)
            if g["kind"] == "approach":
                self._approach = None
            if again or g["kind"] == "approach":
                # (An approach wedging at all counts: a sighting that wedges
                # the robot every time must still run out of tries.)
                self.retry.fail(target[0], target[1], now, known=self._known_at, wall=wall)
                if no_plan:
                    self._lip_charged.append(target)
                self._note_held(target, wall)
                self._room_failed(g)
            charged = state != "stalled"
            if (charged and no_plan and never_left
                    and self.lip_free_escapes < lips_mod.FREE_ESCAPES):
                # 3.260.L: nav2 had no plan round the marks: no wedge.
                self.lip_free_escapes += 1
                charged = False
            self._queue_escape("wedged", charged=charged,
                               goal=[round(g["x_m"], 2), round(g["y_m"], 2)], again=again)
            why = f", {g['veto_why']}" if g.get("veto_why") else ""      # 3.245
            self.last_event = ((f"{g['kind']} goal stalled ({moved} m from its start{why}); backing out"
                                if moved is not None else f"{g['kind']} goal stalled{why}; backing out")
                               if state == "stalled" else
                               f"{g['kind']} goal {state} without moving; backing out")
            logger.info(self.last_event)
            return
        n = self.retry.fail(target[0], target[1], now, known=self._known_at, wall=wall)
        if no_plan:
            self._lip_charged.append(target)
        self._note_held(target, wall)
        self._room_failed(g)
        if g["kind"] == "approach":
            self._approach = None
        self.last_event = f"{g['kind']} goal {state}; set aside (failure {n})"
        logger.info(self.last_event)

    def _note_held(self, target, wall: bool) -> None:
        """3.260.H: the event for a place this wall press held (not dropped)."""
        if wall and self.retry.held_at(target[0], target[1]):
            r = self.retry
            ends = [list(end) if end is not None else None for x, y, end in r.wall_ends
                    if math.hypot(x - target[0], y - target[1]) <= r.radius_m]
            # The latest WALL_ENDS_LOGGED in the event (review: bounded); the
            # rule reads them all.
            self._event("wall_held", goal=[round(target[0], 2), round(target[1], 2)],
                        ends=ends[-WALL_ENDS_LOGGED:], n_ends=len(ends),
                        retry_from_m=r.wall_retry_m)

    def _near_zone(self, x_m: float, y_m: float, pose: dict) -> bool:
        """3.196 D2: within `NEAR_ZONE_M` of a zone (3.192 F10's distance),
        leaving out a zone the robot itself stands in (grown by the
        half-width): that one is suspended, not a wall (review)."""
        zones = getattr(self, "zones", None)
        if not zones:
            return False
        here = ((pose["x_m"], pose["y_m"]) if pose.get("usable") else None)
        return any(nogo.distance(z, x_m, y_m) <= NEAR_ZONE_M for z in zones
                   if here is None or nogo.distance(z, *here) > self.zone_grow_m)

    def _room_failed(self, g: dict) -> None:
        """A room goal's failure counts against the room only when it counts
        against the place: the first wedge is forgiven, as for any goal."""
        if g.get("room"):
            self._room_goals_failed[g["room"]] = self._room_goals_failed.get(g["room"], 0) + 1

    def _cancel(self, send: bool = True) -> None:
        """End the mission's own live goal. `send=False` (3.154): only check
        it is still the mission's own and forget it, because a new goal is
        about to supersede it."""
        if self._goal is not None:
            # 3.76: only the mission's own -- DELETE is not arbitrated, and
            # the live goal may be a person's tap that replaced it.
            try:
                live = (self.navigator.get_goal() or {}).get("goal") or {}
            except Exception:  # noqa: BLE001 -- cancel blind, as before
                live = None
            if live and live.get("state") and not self._is_own(live):   # round 7: unplaced too
                self._goal = None
                raise Preempted(f"a nav2 goal set by someone else replaced the mission's "
                                f"({live.get('x_m')}, {live.get('y_m')})")
            if send:
                try:
                    self.navigator.cancel_goal()
                except Exception:  # noqa: BLE001 -- best effort; the goal times out anyway
                    logger.warning("goal cancel failed", exc_info=True)
            self._goal = None

    def _queue_escape(self, why: str, charged: bool = True, **info) -> None:
        self.escapes += 1
        if charged:
            self.escapes_charged += 1
        self._event("escape", why=why, n=self.escapes, **info)
        self._reverse_refused = False
        self._reverse_repeat = False
        self._pending = ["REVERSE", ("CREEP",), ("OPEN",)]

    def _do_pending(self):
        self._pended = True            # 3.88 A: this tick ran a queued verb
        item = self._pending.pop(0)
        if item != "REVERSE":
            self._reverse_repeat = False      # 3.410: the repeat goes in front; it was dropped
        if isinstance(item, tuple) and item[0] == "OPEN":
            # Turn towards whichever side the lidar finds more room: a
            # quarter first. 3.43: if the pivot guard refuses it, the next
            # ticks try the OTHER side, then 45 and 20 degrees each way --
            # 2026-10-06's wedged runs asked for the same refused side every
            # time while the other was free (escape_sweep: 59% freed).
            attempts = item[1] if len(item) > 1 else None
            if attempts is None:
                try:
                    scan = self.robot.get_scan()
                except Exception:  # noqa: BLE001
                    scan = {}
                side = "RIGHT"
                if scan.get("usable"):
                    start, inc = scan["angle_min_deg"], scan["angle_increment_deg"]
                    def room(lo, hi):
                        return sum(min(r if r is not None else 12.0, 3.0)
                                   for i, r in enumerate(scan["ranges_m"])
                                   if lo <= start + i * inc <= hi)
                    side = "LEFT" if room(-120, -30) > room(30, 120) else "RIGHT"
                other = "LEFT" if side == "RIGHT" else "RIGHT"
                attempts = [(s, a) for a in OPEN_ANGLES for s in (side, other)]
            turned = item[2] if len(item) > 2 else 0
            side, angle = attempts[0]
            out = self._verb(side, angle=angle)
            if out[0] == "WAIT":
                self._requeue(side, ("OPEN", attempts, turned))
            elif not out[1]:
                if len(attempts) > 1:
                    self._pending.insert(0, ("OPEN", attempts[1:], turned))
            elif self._still_wedged() and turned + angle < 360:
                # A turn went through but the robot still cannot drive
                # either way: keep turning the same way, smaller if need be,
                # before swinging back (alternating rocked it in place).
                other = "LEFT" if side == "RIGHT" else "RIGHT"
                self._pending.insert(0, ("OPEN", [(side, a) for a in OPEN_ANGLES]
                                         + [(other, a) for a in OPEN_ANGLES], turned + angle))
            return out
        if isinstance(item, tuple) and item[0] == "CLIMB":
            return self._do_climb(item)
        if isinstance(item, tuple) and item[0] == "CREEP":
            # 3.44: still wedged after the reverse -- creep toward the
            # roomier end (the other if that is refused), which frees the
            # far end and changes what the corners can swing past.
            ends = item[1] if len(item) > 1 else self._creep_ends()
            piece = item[2] if len(item) > 2 else 1
            if len(item) == 1 and not ends and self._reverse_refused and NUDGE_S > 0 and self._nudge_here():
                # 3.172 F1: too little in front for 3.85's FORWARD, too much
                # for _creep_ends: a short creep, then the turns from there.
                ends, item = ["FORWARD"], ("CREEP", ["FORWARD"], CREEP_PIECES, NUDGE_S)
                piece = CREEP_PIECES           # one creep: a piece more would pass the bound
            self._reverse_refused = False
            if not ends:                 # the reverse freed it: on to the turn
                return self._do_pending() if self._pending else ("WAIT", True, "not wedged")
            seen = self._creep_readings()
            timed = {"duration": item[3]} if len(item) > 3 else {}
            out = self._verb(ends[0], speed=CREEP_SPEED, **timed)
            # 3.74: how often a creep runs, and whether the depth camera's
            # floor band had something ahead just before -- the car's numbers
            # decide whether the band's blind range needs closing (a forward
            # creep can carry a sock inside it). A record, no behaviour.
            # 3.89: cut by the body's VERB_MAX_S, by its reason -- the real
            # board also ends 'timeout' when a verb runs out its own periods.
            cut = out[0] != "WAIT" and out[1] and cut_by_time(out[2])
            self._event("creep", way=ends[0], executed=bool(out[1]),
                        waited=out[0] == "WAIT", piece=piece, cut_by_time=cut,
                        nudge=bool(timed), **seen)
            if out[0] == "WAIT":
                self._requeue(ends[0], ("CREEP", ends, piece, *item[3:]))
            elif cut and (piece < CREEP_PIECES and self._creep_room(ends[0])
                          or piece == 1 and ends[0] == "REVERSE"
                          and only_lined_up(out[2], REVERSE_SHORT_M)):
                # 3.89: its time ran out short of the line -- on, the same way
                # (only that way: the other end would give back what it gained).
                # 3.410: a first creep back that only lined up is asked for once
                # more; the brain's own rear reading is 0 in a nook.
                self._pending.insert(0, ("CREEP", ends[:1], piece + 1, *item[3:]))
            elif not out[1] and len(ends) > 1:
                self._pending.insert(0, ("CREEP", ends[1:], piece))
            return out
        if isinstance(item, tuple) and item[0] == "FACE":
            pose = self._pose()
            if not pose.get("usable"):
                return "WAIT", False, "no pose to turn from"
            tx, ty = item[1]
            # ("FACE", point, cap, backed, kind): the cap a refusal set,
            # whether this turn comes after backing off, and what the point
            # is -- True: the TARGET's place; "glimpse": only a direction to
            # it (1 m out, not where it is); absent: an unseen patch.
            cap = item[2] if len(item) > 2 else 90
            backed = len(item) > 3 and item[3]
            kind = item[4] if len(item) > 4 else None
            want = math.degrees(math.atan2(tx - pose["x_m"], -(ty - pose["y_m"])))
            turn = (want - pose["heading_deg"] + 180.0) % 360.0 - 180.0
            if abs(turn) < 5:
                return "WAIT", True, "already facing it"
            if abs(turn) > cap:
                # A verb turns at most a quarter (or the cap a refusal set);
                # queue the rest.
                self._pending.insert(0, item)
                turn = math.copysign(cap, turn)
            action = "RIGHT" if turn > 0 else "LEFT"
            # 3.237.E: a turn to the target (or its glimpse) is not gated: the
            # floor band may list the target itself, and a refusal here
            # charges the sighting a retry failure.
            out = self._verb(action, gate=kind is None, angle=int(round(abs(turn))))
            if out[0] == "WAIT":
                self._requeue(action, item)      # retry the look itself, not a bare turn
            elif not out[1]:
                # No room to turn here (3.19's pivot guard). 3.69 B: the
                # target was often already inside the found radius, just not
                # in view -- so try smaller turns, then (toward the target
                # only, once per place) back off and try again.
                self._pending = [p for p in self._pending if p is not item]
                tried = min(cap, abs(turn))
                if tried > FACE_MIN_TURN_DEG:
                    self._pending.insert(0, ("FACE", (tx, ty), tried / 2, backed, kind))
                elif kind is None:
                    pass                          # an unseen patch: give up the look
                elif kind == "glimpse":
                    # Back off and turn once more -- once per place the robot
                    # stands; never a retry failure or a forgotten sighting:
                    # the point is made up, 1 m out.
                    here = (pose["x_m"], pose["y_m"])
                    again = any(math.hypot(here[0] - bx, here[1] - by) < APPROACH_MOVED_M
                                for bx, by in self._glimpse_backoffs)
                    if backed or again:
                        if "FORWARD" in self._pending:
                            self._pending.remove("FORWARD")
                        # 3.80.O: given up here; a local VLM's next yes must
                        # not start the turns again (in-process val 3: 19,968
                        # refused turns, the clock never moving).
                        self._glimpse_spent.append(here)
                    else:
                        self._glimpse_backoffs.append(here)
                        self._pending[0:0] = ["REVERSE", ("FACE", (tx, ty), 90, True, kind),
                                              "FORWARD"]
                elif backed or any(math.hypot(tx - bx, ty - by) < APPROACH_MOVED_M
                                   for bx, by in self._backed_off):
                    # The turn after backing off failed too: the forward
                    # queued to come back in facing it would go anywhere --
                    # and the sighting counts a failure, so going back to it
                    # runs out of tries (house 319 sat beside the backpack
                    # turning, refused, until the tick cap).
                    if "FORWARD" in self._pending:
                        self._pending.remove("FORWARD")
                    self.retry.fail(tx, ty, self.clock(), known=self._known_at)
                else:
                    # Back off, turn to it with the room that gives, and come
                    # back in facing it (the guarded verb stops at the bar):
                    # re-approaching would stand it where it cannot turn.
                    self._backed_off.append((tx, ty))
                    self._pending[0:0] = ["REVERSE", ("FACE", (tx, ty), 90, True, True),
                                          "FORWARD"]
                    # If that does not show it, let the sighting go (a fresh
                    # one brings it back) -- going back to it stood the robot
                    # where it could not turn, again and again, until the
                    # step budget ran out (house 36).
                    self._last_seen = None
            return out
        out = self._verb(item)
        if item == "REVERSE" and out[0] != "WAIT":
            # 3.410: its time went on lining up -- asked for once more, before
            # what was queued behind it (the CREEP, a FACE).
            again, self._reverse_repeat = self._reverse_repeat, False
            if not again and out[1] and only_lined_up(out[2], REVERSE_SHORT_M):
                self._reverse_repeat = True
                self._pending.insert(0, "REVERSE")
        if (item == "REVERSE" and out[0] != "WAIT" and not out[1]
                and self._pending and self._pending[0] == ("CREEP",)):
            if self._front_open():
                # 3.85: the escape's REVERSE refused with the front open -- drive
                # out ahead first. 3.83's breakfast pocket left 1.3 cm behind and
                # about 30 cm ahead, and REVERSE, CREEP, OPEN never tried ahead.
                self._pending.insert(0, "FORWARD")
            else:
                self._reverse_refused = True   # 3.172 F1: the CREEP below may nudge
        return out

    def _nudge_here(self) -> bool:
        """3.172 F1: room for a creep ahead, and none made from this place
        yet (a refused or useless one must not walk the robot on, 10 cm a
        round, into the far end of the gap)."""
        pose = self._pose()
        if not pose.get("usable") or not self._creep_room("FORWARD"):
            return False
        here = (pose["x_m"], pose["y_m"])
        if any(math.hypot(here[0] - x, here[1] - y) < NUDGE_PLACE_M for x, y in self._nudged):
            return False
        self._nudged.append(here)
        return True

    def _front_open(self) -> bool:
        """Room ahead for the escape's FORWARD to gain at least
        FORWARD_GAIN_CM over the bar the safety layer vets it against at its
        own speed (3.44's speed-dependent stop) -- not merely past it, where
        it moves half a centimetre (3.85 review)."""
        try:
            f, _ = self.safety.forward_clearance()
            bar = self.safety.required_clearance_cm(verb_speed_m_s(50, self.body.verbs.step_m))
        except Exception:  # noqa: BLE001 -- unknown: not open
            return False
        return f is not None and f >= bar + FORWARD_GAIN_CM

    def _creep_readings(self) -> dict:
        """What the safety layer read just before a creep (3.74), off ONE
        depth grid: the forward veto and the floor band, each as (cm,
        source), and `floor_blind` -- how many band zones read unusable,
        which is what a sock inside the band's minimum range looks like
        (the band's own answer then reads clear). Nothing on failure -- a
        record must never stop the escape."""
        out = {}
        try:
            grid = self.robot.get_depth_grid()
        except Exception:  # noqa: BLE001
            return out
        for key, read in (("forward", "forward_clearance"), ("floor", "floor_clearance")):
            try:
                cm, source = getattr(self.safety, read)(grid)
                out[key] = [cm, source]
            except Exception:  # noqa: BLE001 -- a log line, not a decision
                pass
        band = (grid or {}).get("floor") or {}
        out["floor_blind"] = sum(z.get("status") == ZONE_UNUSABLE for z in band.get("zones") or [])
        return out

    def _creep_ends(self) -> list:
        """The straight moves `min_distance_cm` refuses, roomier end first --
        empty when either end is over it, or a clearance is unknown. At a
        5 cm stop a default verb is refused under 19.5 cm: that line here
        and in `_still_wedged()`, changed together, freed 2.4 points more
        poses, under the 5-point bar (3.425)."""
        try:
            f, _ = self.safety.forward_clearance()
            b, _ = self.safety.reverse_clearance()
        except Exception:  # noqa: BLE001 -- unknown: do not creep on a guess
            return []
        lim = self.safety.min_distance_cm
        if f is None or b is None or f > lim or b > lim:
            return []
        return ["REVERSE", "FORWARD"] if b >= f else ["FORWARD", "REVERSE"]

    def _creep_room(self, way: str) -> bool:
        """3.89: room left past a creep's 3 cm line that way -- more than
        CREEP_ROOM_CM over it -- so a creep its time cut short goes on only
        if it really stopped short (one that reached the line in the last
        moments before the cut reads as cut too)."""
        try:
            cm, _ = (self.safety.forward_clearance() if way == "FORWARD"
                     else self.safety.reverse_clearance())
        except Exception:  # noqa: BLE001 -- unknown: no further creep on a guess
            return False
        return cm is not None and cm > CREEP_MARGIN_CM + CREEP_ROOM_CM

    def _still_wedged(self) -> bool:
        """Forward AND reverse both at or under `min_distance_cm` -- the
        robot cannot drive out either way (3.43; the line as in
        `_creep_ends()`)."""
        try:
            f, _ = self.safety.forward_clearance()
            b, _ = self.safety.reverse_clearance()
        except Exception:  # noqa: BLE001 -- unknown: do not keep turning on a guess
            return False
        lim = self.safety.min_distance_cm
        return f is not None and f <= lim and b is not None and b <= lim

    def _requeue(self, action: str, item) -> None:
        """After a move waited: put the composite step back, once."""
        if self._pending and self._pending[0] == action:
            self._pending.pop(0)
        if not (self._pending and self._pending[0] is item):
            self._pending.insert(0, item)

    def _to_cell(self, m: dict, centre: tuple) -> tuple:
        res = m["resolution_m"]
        return (int(math.floor((centre[0] - m["origin_x_m"]) / res)),
                int(math.floor((centre[1] - m["origin_y_m"]) / res)))

    def _note_seen(self) -> None:
        """Add what the camera can see right now to `seen`."""
        pose = self._pose()
        if not pose.get("usable"):
            return
        try:
            m = self.world.get_map()
            pan = self._pan()
        except Exception:  # noqa: BLE001 -- coverage is advisory
            return
        if not m.get("usable"):
            return
        self._last_map = m
        res = m["resolution_m"]
        self.seen_res = res
        if self._seen_lattice is None:
            self._seen_lattice = (m["origin_x_m"], m["origin_y_m"])
        lx, ly = self._seen_lattice
        kx = round((m["origin_x_m"] - lx) / res)
        ky = round((m["origin_y_m"] - ly) / res)
        for c in camera_seen(m, pose["x_m"], pose["y_m"], pose["heading_deg"] + pan):
            # On the first map's own lattice (3.76 L2): a SLAM map's origin
            # moves by fractions of a cell as it grows, and centres worked out
            # from each origin put the same floor in the set again after
            # every shift. A later map is placed on it by its offset rounded
            # to whole cells. The first map's cells -- every map's, in the
            # simulator -- are their own centres (a lattice at the house's 0
            # put them on cell borders for a half-cell origin); a later map
            # shifted by nearly half a cell can still read a cell as its
            # neighbour, for that map version.
            self.seen.add((round(lx + (kx + c[0] + 0.5) * res, 3),
                           round(ly + (ky + c[1] + 0.5) * res, 3)))

    def _verb(self, action: str, gate: bool = True, **kwargs):
        """A camera pan or an escape move, between goals. Any goal still live
        on the server is cancelled first: the agent can think a goal over
        (a reply that briefly showed none) while the robot server still
        holds it, and since 3.23 that refuses every autonomous move -- which
        ended one house run `preempted`. A refusal for the mission's OWN goal
        waits and tries again; one for anything else (a person at the D-pad)
        still ends the mission."""
        # 3.76: only the mission's OWN goal (the last one it sent). A goal
        # someone else set is theirs: cancelling it (DELETE is not
        # arbitrated) deleted a person's tap; it ends the mission instead.
        try:
            live = (self.navigator.get_goal() or {}).get("goal") or {}
        except Exception:  # noqa: BLE001 -- best effort; the refusal path covers it
            live = {}
        if live.get("state") in ("pending", "active"):
            # Before this mission sent any goal, a live one is a leftover (a
            # previous mission's that its end could not cancel): cancelled,
            # as before.
            if self._last_sent is not None and not self._is_own(live, self._last_sent):
                raise Preempted(f"a nav2 goal set by someone else is live "
                                f"({live.get('x_m')}, {live.get('y_m')})")
            try:
                self.navigator.cancel_goal()
            except Exception:  # noqa: BLE001 -- best effort; the refusal path covers it
                pass
        if (self.stairs is not None and action in ("FORWARD", "REVERSE")
                and self.stairs.slowed(self.clock())):
            # 3.244: stairs seen lately -- explore's own straight moves go no
            # faster than the watch's verb speed (a cap only ever lowers).
            asked = float(kwargs.get("speed", 50))
            if asked > self.stairs.verb_speed:
                kwargs["speed"] = self.stairs.verb_speed
        open_before = None                 # 3.230.C: set just before the move
        try:
            refused = self._onto_hazard(action, kwargs) if gate else None
        except (KeyError, TypeError, ValueError):  # a reading it cannot use: the safety layer still vets
            refused = None
        try:
            if refused:
                # 3.237.E: refused as the safety layer refuses a move, so the
                # escape's fallbacks (the other side, smaller turns, ahead
                # before astern) run unchanged.
                self.hazard_moves_refused += 1
                raise SafetyViolation(refused)
            straight = getattr(self, "felt", None) is not None and action in ("FORWARD", "REVERSE")
            before = self._odo_pose() if straight else None
            judged = getattr(self, "held_on", False) and gate and action in ("FORWARD", "REVERSE")
            open_before = self._held_way_open(action, kwargs.get("speed", 50)) if judged else None
            out = action, True, self.safety.check_and_execute(action, **kwargs)
            if straight:
                self._verb_felt(action, before, self._odo_pose())
            if judged and open_before:
                # 3.230.C (not a close-in's move, gate off: the target itself may hold it)
                self._verb_held(action, result=out[2], speed=kwargs.get("speed", 50))
        except SafetyViolation as exc:
            out = action, False, str(exc)
            if open_before:
                self._verb_held(action, refusal=str(exc), speed=kwargs.get("speed", 50))
        except Preempted as exc:
            if not is_own_goal_refusal(exc):
                raise
            self._pending.insert(0, action)
            out = "WAIT", False, f"{action} waits: the mission's own goal still holds the robot"
        self._event("verb", action=action, **kwargs, executed=out[1],
                    waited=out[0] == "WAIT", detail=str(out[2])[:160])
        return out

    def _odo_pose(self) -> tuple:
        """(the body's odometry, the world's pose), each through its own
        interface (rule 2); an odometry that cannot be read is None."""
        try:
            odo = self.robot.get_odometry()
        except Exception:  # noqa: BLE001 -- unknown: this move is not judged
            odo = None
        return odo, self._pose()

    def _verb_felt(self, action: str, before: tuple, after: tuple) -> None:
        """3.263: one of explore's own straight moves whose wheels claimed
        travel the pose does not show (`felt_mod.verb_slip`) marks what held
        it, ahead for a FORWARD, astern for a REVERSE. Never raises: a record
        and a steer, not a decision about this move."""
        try:
            verdict = felt_mod.verb_slip(before[0], after[0], before[1], after[1])
            if verdict is not None:
                self._mark_felt(after[1], 1.0 if action == "FORWARD" else -1.0, self.clock(),
                                during=action, **verdict)
        except Exception:  # noqa: BLE001 -- steering only
            logger.warning("felt: a straight move could not be judged", exc_info=True)

    def _onto_hazard(self, action: str, kwargs: dict) -> Optional[str]:
        """3.237.E: why this move of explore's own would drive the chassis
        onto a known low thing, or None. Only with a hazard list on, only
        for wheel moves, and only against hazards' zones (a person's zones
        are goals' business). The chassis is the URDF rectangle centred on
        the pose; a move is refused when, somewhere along its sweep, the
        rectangle comes within a zone's half-width + HAZARD_MARGIN_M of the
        zone's centre AND nearer than it is now (moving away from a thing it
        touches is always allowed). A
        pose it cannot read refuses nothing: the safety layer still vets."""
        if (self.hazards is None or action not in ("FORWARD", "REVERSE", "LEFT", "RIGHT")
                or not self._hazard_zones):
            return None
        # (3.260.L: a lip gates none of explore's own moves; the drop guard does.)
        boxes = [z for z in self._hazard_zones
                 if _is_hazard(z) and z.get("source") != hazards_mod.LIP_SOURCE]
        pose = self._pose()
        if not boxes or not pose.get("usable"):
            return None
        x, y, h = pose["x_m"], pose["y_m"], pose["heading_deg"]
        if action in ("LEFT", "RIGHT"):
            turn = float(kwargs.get("angle", 90)) * (1 if action == "RIGHT" else -1)
            n = max(1, int(math.ceil(abs(turn) / HAZARD_STEP_DEG)))
            path = [(x, y, h + turn * k / n) for k in range(1, n + 1)]
        else:
            # Both bodies' straight verbs plan whole steps (`verbs.step_m`), at
            # least one, at 2 steps a second at full speed (MockRobot's and
            # HardwareRobot's verb_plan); the safety layer stops them short,
            # but not for a low thing its lidar cannot see.
            speed = max(0.0, min(100.0, float(kwargs.get("speed", 50))))
            if speed <= 0 or float(kwargs.get("duration", 0.5)) <= 0:
                return None                    # a verb that plans no move
            steps = max(1, round(speed / 100.0 * 2.0 * float(kwargs.get("duration", 0.5))))
            dist = steps * self.body.verbs.step_m
            sign = 1.0 if action == "FORWARD" else -1.0
            fx, fy = math.sin(math.radians(h)), -math.cos(math.radians(h))
            n = max(1, int(math.ceil(dist / HAZARD_STEP_M)))
            path = [(x + sign * fx * dist * k / n, y + sign * fy * dist * k / n, h)
                    for k in range(1, n + 1)]
        footprint = self.body.footprint
        here = _chassis(x, y, h, footprint)
        for z in boxes:
            if action in ("LEFT", "RIGHT") and z.get("source") == felt_mod.SOURCE:
                # 3.263: a felt mark gates straight moves only. It is placed
                # from a contact on the centre line, its sideways extent a
                # guess; a pivot moves a front corner at most 4.4 cm forward,
                # and refusing turns would leave no way out when the retrace
                # refuses the REVERSE (the Rover, 2026-12-01 t 1377).
                continue
            if z.get("source") in SWEPT_SOURCES and self._under_body(
                    (z["x0"] + z["x1"]) / 2.0, (z["y0"] + z["y1"]) / 2.0, here):
                continue                       # 3.252: under the body, so not there
            # The zone's centre is the low thing's place, its half-width its
            # reach: the chassis may come no nearer than half + margin, nor
            # nearer than it is.
            cx, cy = (z["x0"] + z["x1"]) / 2.0, (z["y0"] + z["y1"]) / 2.0
            # 3.358.B: a camera hazard's zone already holds its place's
            # uncertainty, so it keeps TRACKED_MARGIN_M (amendment 1's 3 cm).
            margin = TRACKED_MARGIN_M if z.get("tracked") else HAZARD_MARGIN_M
            reach = (z["x1"] - z["x0"]) / 2.0 + margin
            now = _point_gap((cx, cy), here)
            worst = min(_point_gap((cx, cy), _chassis(*p, footprint)) for p in path)
            if worst < reach and worst < now - 1e-3:
                self._event("hazard_move_refused", action=action, hazard=z.get("id"),
                            gap_cm=round(worst * 100, 1), now_cm=round(now * 100, 1))
                return (f"{action} refused by explore: it would bring a known low thing "
                        f"({z.get('id')}) within {worst * 100:.1f} cm of the chassis")
        return None

    # ---------- perception ----------

    def _hits(self, frame: dict) -> list:
        """The target's in-frame bearings this frame, as `[{"bearing_deg"}]`.
        `frame`: the simulator's detections. `perception` (3.80.G): the
        tiers' perception, when it detected the target -- its bearing less
        the pan it carries (a real pipeline's bearing includes the pan; the
        simulator's report carries pan 0 and an in-frame bearing), so the
        caller adds the camera's pan as it does for a detection."""
        target = self.memory.target_object
        if not target:
            return []
        if self.sight_from == "perception":
            scene = self._scene or {}
            p = scene.get("_perception") or {}
            if (p.get("status") == DETECTED and p.get("bearing_deg") is not None
                    and not _refused(scene)):
                self._sighted_by_local = False
                return [{"bearing_deg": float(p["bearing_deg"]) - float(p.get("pan_deg") or 0.0)}]
            # The local VLM's located yes, on the frame it landed: a BODY
            # bearing now (brain/tiered.py `_bearing_of`), so less the
            # camera's pan here. It can bring the robot near a target
            # perception cannot name; arrival still needs perception's
            # detection (3.80.D's known limit).
            located = located_local_bearing(scene)
            if located is not None:
                self._sighted_by_local = True
                self._local_yes_at = self.clock()
                pan = self._pan()
                return [{"bearing_deg": located - float(pan)}]
            return []
        if getattr(self, "reads", None) is not None:
            self.reads.detections(frame)
        return [d for d in frame.get("detections") or ()
                if d.get("label") == target and d.get("bearing_deg") is not None]

    def _glimpse(self, frame: dict) -> Optional[tuple]:
        """A point 1 m out along where a PANNED camera saw the target, in
        the house frame -- a direction to turn the body to, never a place
        to drive to (no range: the lidar does not look where the camera
        pans). None if the camera is centred or the target is not in view,
        or if this glimpse's turn is already queued."""
        hits = self._hits(frame)
        if not hits or any(isinstance(p, tuple) and p[0] == "FACE" for p in self._pending):
            return None
        pan = self._pan()
        pose = self._pose()
        if not pose.get("usable"):
            return None
        if self._sighted_by_local and self._glimpse_spent:
            return None     # turning to it was given up here; move first
        if abs(pan) <= 1.0 and not (
                # 3.80.O amendment 1: the local VLM's yes well off centre (where
                # the lidar's beam at its bearing may hit something else: dev
                # house val 6 ranged a frame-edge yes at 1.55 m, the target
                # 2.7 m), or with no range: turn the body to it and ask again,
                # centred, as for a panned glimpse. Perception sees every frame
                # and corrects itself; the local VLM answers about once a second.
                self._sighted_by_local and abs(hits[0]["bearing_deg"]) > STEER_BAND_DEG
                and (abs(hits[0]["bearing_deg"]) > LOCAL_FACE_DEG
                     or self._sighting(frame) is None)):
            return None
        a = math.radians(pose["heading_deg"] + pan + hits[0]["bearing_deg"])
        return pose["x_m"] + math.sin(a), pose["y_m"] - math.cos(a)

    def _sighting(self, frame: dict) -> Optional[tuple]:
        """`_sighting_now`, once per tick (3.80.O review: `_glimpse`, the
        look-around pre-empt and `_choose` all ask; each read is an HTTP
        round trip live)."""
        m = self._sighting_memo
        if m is None or m[0] != self._ticks or m[1] is not frame or m[2] is not self._scene:
            # The objects themselves are held, so a later tick's frame can
            # never be mistaken for this one's.
            self._sighting_memo = m = (self._ticks, frame, self._scene, self._sighting_now(frame))
            if m[3] is not None:
                self._sighted.append(m[3])      # 3.213.B: counted once a tick it is read
                if self._floor_ranged:
                    # (x, y, when): `_pinned` ages them out (PIN_MAX_AGE_S).
                    self._floor_sighted.append((*m[3], self.clock()))
        return m[3]

    def _pan(self) -> float:
        """The camera's pan, read once a tick (3.80.O review: each read is an
        HTTP round trip live). Read before this tick's verbs, which is when
        every caller asks."""
        m = self._pan_memo
        if m is None or m[0] != self._ticks:
            grid = self.robot.get_depth_grid() or {}
            self._pan_memo = m = (self._ticks, grid.get("pan_deg") or 0.0, grid)
        return m[1]

    def _grid(self) -> dict:
        """This tick's depth grid, the one `_pan()` read (3.237 review: one
        read a tick, live each is an HTTP round trip)."""
        self._pan()
        return self._pan_memo[2]

    def _sighting_now(self, frame: dict) -> Optional[tuple]:
        """The target's position in the house frame, if the camera sees it
        dead ahead enough to approach: its bearing from the detection, its
        range from the lidar at that bearing. Camera centred only -- a
        panned bearing is not a body bearing (R3)."""
        hits = self._hits(frame)
        if not hits:
            return None
        if abs(self._pan()) > 1.0:
            return None
        bearing = hits[0]["bearing_deg"]
        if self._sighted_by_local and abs(bearing) > LOCAL_FACE_DEG:
            return None     # faced first (`_glimpse`), ranged once centred
        r = self._lidar_range(bearing)
        floor = self._floor_range(hits[0])
        self._floor_ranged = floor is not None and (r is None or r > floor + FLOOR_PAST_M)
        if self._floor_ranged:
            # 3.365: a lidar range well past the floor contact's (arrival's
            # FLOOR_PAST_M) is the wall behind a target under its plane. One
            # near it is the target itself, a shorter one something in front:
            # the lidar's, as before.
            r = floor
        pose = self._pose()
        if r is None or not pose.get("usable"):
            return None
        a = math.radians(pose["heading_deg"] + bearing)
        return pose["x_m"] + r * math.sin(a), pose["y_m"] - r * math.cos(a)

    def _floor_range(self, hit: dict) -> Optional[float]:
        """3.365: the camera's floor-contact range of this tick's sighting, or
        None (off, no box, no floor within reach). The simulator's detection
        carries its stand-in (`floor_range_m`, `sim/grid_world.py`); a real
        frame's comes from perception's box (`floor_eye.target_floor_range`).
        The local VLM's yes has no box: none."""
        if self.floor_camera is None:
            return None
        if hit.get("floor_range_m") is not None:
            return float(hit["floor_range_m"])
        if self.sight_from != "perception" or self._sighted_by_local:
            return None
        p = (self._scene or {}).get("_perception") or {}
        return target_floor_range(p, self.floor_camera)

    def _pinned(self, sighting: tuple) -> tuple:
        """3.365: with the floor range on, the target's one estimate -- the
        median of the sightings near the best-supported one of the latest
        PIN_WINDOW floor-ranged sightings (SUPPORT_M; ties to the newest) --
        rather than this tick's sighting. Floor-ranged ones only: a lidar
        range at a low target's bearing (past the camera's reach) is the wall
        behind it and would outvote the true place, and a tall or moved
        target ranged by the lidar keeps today's behaviour (review). No
        floor-ranged sighting yet, or off: the sighting itself, as before."""
        if self.floor_camera is None or not self._floor_sighted:
            return sighting
        now = self.clock()
        pts = [p for p in self._floor_sighted if len(p) < 3 or now - p[2] <= PIN_MAX_AGE_S]
        if not pts:
            return sighting
        best, best_n = None, -1
        for p in pts:                                   # oldest first: ties go to the newest
            n = sum(1 for q in pts if math.hypot(q[0] - p[0], q[1] - p[1]) <= SUPPORT_M)
            if n >= best_n:
                best, best_n = p, n
        near = [q for q in pts if math.hypot(q[0] - best[0], q[1] - best[1]) <= SUPPORT_M]
        pin = statistics.median(q[0] for q in near), statistics.median(q[1] for q in near)
        if (not self._floor_ranged
                and math.hypot(sighting[0] - pin[0], sighting[1] - pin[1]) > SUPPORT_M):
            # 3.374.B (3.365's Thermos finding 1): a sighting the lidar ranged
            # away from the pin (a moved target, a second one) is its own.
            return sighting
        return pin

    def _lidar_range(self, bearing: float) -> Optional[float]:
        """The lidar's range at `bearing` (3.69 C's two-surface rule), or
        None: no scan, or no range this frame."""
        try:
            scan = self.robot.get_scan()
        except Exception:  # noqa: BLE001 -- no scan, no range
            return None
        if not scan.get("usable"):
            return None
        lidar_x_m = self.body.lidar.x_m
        window = ArrivalCheck._window(scan, bearing, lidar_x_m)
        if ArrivalCheck._is_edge(window):
            # 3.69 C: returns that disagree are two surfaces -- something in
            # front of the target and the wall behind it -- and the median
            # took the wall (house 125: 3.76 m for a backpack at 2.7). The
            # nearest return is short of the target, never past it, so the
            # approach only brings the robot closer to look again.
            # Within the approach band, though: if the median is there too,
            # most beams are on the near surface -- the target that close,
            # one beam slipping past it -- so take the median. If only the
            # nearest is, no range at all: it may be a jamb at arm's length
            # (read as "at the target", no approach sent) and the median the
            # wall behind. Another frame decides.
            band = APPROACH_FAR_M + 0.1
            finite = [x for x in window if not math.isinf(x)]
            near = min(finite) if finite else None
            middle = ArrivalCheck._range_at(scan, bearing, lidar_x_m)
            if near is None:
                return None
            if near > band:
                return round(near, 4)
            if middle is not None and middle <= band:
                return middle
            return None
        return ArrivalCheck._range_at(scan, bearing, lidar_x_m)
