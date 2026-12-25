# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
safety.py

Local safety layer. Sits between the AI's chosen action and the robot
backend. Works identically against MockRobot and (later) the real
hardware backend, because it only ever calls RobotInterface methods.

Hierarchy (see build plan Phase 3 / Phase 7):

    Emergency stop
         v
    Ultrasonic / simulated-distance safety   <-- this module
         v
    Robot controller
         v
    AI decision

The AI proposes an action; this layer can veto it. It never trusts the
AI's own claims about distance -- it always re-checks the sensor itself.

Since phase M3 that re-check prefers `get_depth_grid()`'s path zones and
falls back to the scalar `get_distance()`; `path_clearance()` below is
the whole of that decision, and it is deliberately the only place in the
project that decides what "the path" means. Under `/navigate`'s
`bearing-only` wording this layer is the ONLY obstacle logic left on the
hardware path (M1), which is the argument for keeping it a number
against a threshold rather than anything cleverer.
"""

import contextlib
import logging
import math
import os
import threading
import time
from typing import Optional, Tuple

import numpy as np

from robot.interface import (
    DEPTH_COLS_DEFAULT,
    REQUEST_DEADLINE,
    RobotInterface,
    VERB_MAX_REASON,
    VERB_MAX_S,
    VERB_PERIOD_S,
    VERB_STALL_S,
    WheelFeedbackLost,
    carry_out_verb,
    cut_by_time,
    scan_expected_of,
    verb_stop_baseline,
    ZONE_NO_TARGET,
    ZONE_RANGE,
    ZONE_UNUSABLE,
)

# 3.270 / Y6: the types the brain and control share live in robot/motion.py;
# re-exported here so every `robot.safety.X` still names the same object.
from robot.motion import (  # noqa: E402,F401
    CREEP_M_S,
    CREEP_MARGIN_CM,
    SafetyViolation,
    scan_points_cm,
    verb_speed_m_s,
)

from robot.body import description_of, nominal as _nominal_body  # noqa: E402

logger = logging.getLogger("safety")

# The actions the forward pre-move check below applies to. Turns are not in
# it because the chassis is differential drive (the PiCar-X's Ackermann arc
# was retired, PLAN-onboard-perception.md 1.1): a turn pivots in place, and
# what it can still hit -- a corner swinging into furniture -- is vetted by
# pivot_scale() (3.19), reverse by reverse_clearance() (3.18).
FORWARD_ACTIONS = {"FORWARD"}
# R2b: checked against the lidar's REAR beams, by the user's decision
# (PLAN-ros-alignment.md 3.10). Every way of backing up -- /action REVERSE
# and a negative /wheels velocity alike.
REVERSE_ACTIONS = {"REVERSE"}
# The verbs `run_verb()` carries out (3.22).
_VERBS = {"FORWARD", "REVERSE", "LEFT", "RIGHT"}

# Where the lidar sits (3.27): the body description's `lidar.x_m` (the
# xacro's laser_x), read per controller from its robot (`Geometry` below).

# ---- the chassis FOOTPRINT, and the corridor it sweeps (PLAN-ros-alignment 3.18) ----
#
# The URDF's body (picar_description's xacro): the chassis' OUTER length by
# its outer width, centred on the rotation centre. Since 3.21 that is the
# Waveshare UGV Rover's 253 x 231 mm (product page [V]; it was the 2WD
# build's 228 x 198) -- the shell, not the wheels, sets the width. The same
# rectangle nav2 plans with and collision_monitor checks.
# `tests/test_wall_linters.py` keeps these in step with the xacro.
#
# Why this exists: the path cone below (`Geometry.path_half_angle_deg`) is sized for
# one 30cm move, so inside ~30cm it is NARROWER than the chassis. An
# obstacle off a front corner is outside it -- 3.17 watched a standing twist
# in the furnished home drive the chassis into the dining furniture while
# the cone read 40-80cm the whole way. The corridor check reads the
# 360-degree scan instead and asks the question the cone only approximates:
# is anything in the strip the chassis will sweep, within `min_distance_cm`
# of its leading edge? It runs in SERIES with the cone (whichever reads
# less decides), so nothing the cone caught before is released by it.
# Y8 (3.278): the rectangle is the body description's `footprint`, read per
# controller from its robot (`SafetyController.geometry`); the brain's
# controller reads the robot server's over `GET /body`. Y7's aliases are gone.
# The two names below are NOT read by any live code: the frozen
# `tests/pivot_reference.py` imports them and is never edited (the user's
# decision, 2026-12-02; 3.278 decision 1). tests/test_body_description.py
# pins that nothing else reads them.
FOOTPRINT_LENGTH_M = _nominal_body().footprint.length_m      # pivot_reference only
FOOTPRINT_WIDTH_M = _nominal_body().footprint.width_m        # pivot_reference only
# Lateral room the corridor keeps beyond each side of the chassis. Returns
# BESIDE the body (not ahead of the leading edge) never stop a straight
# move -- a straight move cannot close on them, and treating them as
# blockers is R6's stop-polygon failure, frozen against a jamb. The margin
# is small because the starter house's doors are 30cm against a 23.1cm
# chassis (3.45cm a side; 5.1 on the old 19.8cm one); 3cm less the sim's
# 1.5cm ray-march over-read leaves 1.5cm that a converging wall can never
# close. Any larger and the corridor would refuse every starter-house door
# (`tests/chassis_fit.py` measures that edge at +3.5cm). The car's lidar is
# rated +/-3cm (RPLidar C1), so this is a hardware-day calibration item
# alongside the cone's width -- R8, with the chassis in hand.
CORRIDOR_SIDE_MARGIN_CM = 3.0
# 3.370 (the user, 2026-12-10): the drop guard's margin from an edge or unseen
# floor, its own number. It was `min_distance_cm - CREEP_MARGIN_CM` (17 cm at
# 20); when the stop distance went to 5 cm that would have left 2 cm from a
# stair lip, so the user set the edge margin apart, at 10 cm.
DROP_MARGIN_CM = 10.0
# 3.218: a self box -- the part of the robot the lidar sees (the Rover's
# pan-tilt mast, right behind it) -- must lie inside the chassis outline by
# at least this much on every side, or it could hide a real obstacle at the
# edge of the body.
SELF_BOX_EDGE_MIN_CM = 0.5
# 3.430: a depth reading this much nearer than the lidar's is a thing the lidar
# does not see, and keeps the open line. Under it, both see the same thing (the
# simulator's cone measures 2.35 cm nearer than the bumper).
TIGHT_DEPTH_SLACK_CM = 3.0
# A blind floor-band zone is a wall's when a lidar return lies this near its
# bearing: two beams of a 1-degree scan, seen from the camera's place.
TIGHT_BLIND_DEG = 3.0
# Slow to the next band's speed this far before a band's line: at 0.05 m/s that is
# longer than the earning, so the robot does not stop between bands.
TIGHT_STEP_DOWN_CM = 3.0
# How far the safety layer asks the scan to look (a HINT: a real lidar
# ignores it, the sim stops casting there). The corridor only needs the
# leading edge plus `min_distance_cm` (~34cm to the corridor's far corner),
# the rear cone ~35cm; 60cm is headroom over both, and grows with
# `min_distance_cm` (see `_scan()`).
# Without the hint a sim scan casts 360 rays to 12m -- ~13ms in the
# furnished home, every control period, holding the GIL the wheel loop
# shares (3.17's second finding is about exactly that loop).
SAFETY_SCAN_RANGE_M = 0.6


# ---- the stop distance follows speed (PLAN-ros-alignment.md 3.44, 6.9) ----
#
# `min_distance_cm` (20 cm) is a STOPPING distance for a moving robot, and
# until 3.44 it held every straight move whatever its speed -- so a robot
# wedged with 19 cm behind it could not back out even at a crawl (3.43's
# furnished-home stalls). Now a straight move needs
#     CREEP_MARGIN_CM                       if ASKED at <= CREEP_M_S, and
#     max(min_distance_cm, stop_distance)   otherwise,
# so today's speeds keep exactly 20 cm (stop_distance is 10-17 cm up to
# 0.3 m/s), a creep needs 3 cm, and a faster robot (6.9) needs more.
# "Asked": a verb requested at creep speed (`check_and_execute(speed=)`), so
# neither the vet's own slowing near the line nor a verb executor's ramp-down
# ever earns the small margin -- nav2's twists never do.
# CREEP_M_S and CREEP_MARGIN_CM: robot/motion.py (Y8 moved them so the brain
# reads them without this module), re-exported above: one object each.
# Body-independent, like the margins here (3.420; robot/motion.py says why).
# Reaction time in the stopping distance -- the longer of two blind times:
#   * the live veto's (`LIVE_REACT_S`): one control period (0.05 s) plus the actuator path
#     (R4's bridge -> controller -> wheels chain, 40-150 ms; 0.10);
#   * a dead robot server's (3.216): nothing vets a move then, and the board
#     drives its last setpoint until its own heartbeat zeroes it, at most
#     `BOARD_HEARTBEAT_S` after the last send, which was at most one period
#     before the death. A kill mid-FORWARD under the old 1.5 s heartbeat ran
#     the chassis into the wall (3.202's K3, soak3).
# NOT the sensor's age: `_aged()` already takes v x `sensor_age_s()` off
# every clearance (the lidar's 0.15-0.2 s on the car), and counting it twice
# would stop the robot further out than needed (the 2026-10-07 handoff).
# `robot/hardware_robot.py`'s HEARTBEAT_MS, copied rather than imported (this
# module imports no backend); tests/test_kill_stop.py keeps them equal.
LIVE_REACT_S = 0.15
# 3.276.C: the speed a straight verb's start is judged at by the tilt
# guard's resume check (`TiltGuard.confirm()`): any start from standing.
VERB_RESUME_M_S = 0.05
BOARD_HEARTBEAT_S = 0.20
T_REACT_S = max(LIVE_REACT_S, BOARD_HEARTBEAT_S + VERB_PERIOD_S)
DECEL_M_S2 = 0.5            # [PLACEHOLDER] braking, until 6.9(d) measures it on the car
# The chassis cap (controllers.yaml), for the scan hint: the body's
# `drive.max_v_m_s` (`Geometry.max_v_m_s`).


def stop_distance_cm(v_m_s: float) -> float:
    """Clearance a straight move at `v_m_s` needs to stop short of contact,
    sensor age excluded (`_aged()` owns that)."""
    v = abs(v_m_s)
    return CREEP_MARGIN_CM + 100.0 * (v * T_REACT_S + v * v / (2.0 * DECEL_M_S2))


# ---- pivots (PLAN-ros-alignment.md 3.19) ----
#
# A rectangle does not pivot within its own footprint: its corners sit
# 17.1cm from the rotation centre, its sides 11.55cm, so a turn sweeps a
# ring beyond the sides (15.1 and 9.9 on the old 2WD chassis). A turn is
# refused when the chassis, rotated by what it
# would turn before the next vet, would come within
# `PIVOT_MARGIN_CM` of a scan return AND that direction closes on it --
# turning AWAY is never refused, which is what lets a robot pinned against
# furniture free itself (R2b's "pivot away from a wall"). With no usable scan
# on a body that expects one, every turn is refused (3.274): nothing sees it.
# 1.2 when 3.19 set it, with the lidar at the centre (closest pivot then
# 1.02 cm). 3.27 put the lidar 4 cm ahead, so the REAR corners are read from
# ~4 cm farther and adjacent 1-degree beams land ~0.07 cm further apart
# there; one guarded turn then came to 0.96 cm. 1.3 = 1.2 plus that spacing,
# rounded up -- moved after seeing the data, and recorded as such in 3.27.
PIVOT_MARGIN_CM = 1.3
PIVOT_LOOKAHEAD_S = 0.05         # one wheel-loop period; scales with the turn rate
PIVOT_MIN_LOOKAHEAD_DEG = 1.0
PIVOT_AGE_SAMPLES = 4           # 3.42: points checked across the turn a scan has missed
# 3.253: after a line-up turn the REVERSE is judged again only on readings
# cast wholly after the body stopped turning: the heading still (within
# LINE_UP_STILL_DEG) for LINE_UP_STILL_S, and `sensor_age_s()` younger than
# that stillness. On the car a scan is 0-100 ms old and part of it is cast
# during the turn; the side wall, seen from headings just left, lands in the
# corridor astern and refused the REVERSE (D-4, 2026-11-30). Waited for at
# most LINE_UP_SETTLE_MAX_S (a D500 revolution is 0.1 s), polling every
# LINE_UP_POLL_S; past it the vet judges what it has.
LINE_UP_STILL_S = 0.1
LINE_UP_STILL_DEG = 0.3
LINE_UP_SETTLE_MAX_S = 0.5
LINE_UP_POLL_S = 0.02
# 3.256: the legs of one REVERSE (D2) share one verb's time, VERB_MAX_S (7 s,
# set so a creep stays inside the brain's 10 s RemoteRobot request, 3.89): a
# later leg starts only with at least LEG_OVERHEAD_S (its wait and turns) to
# spare, and goes no farther than the asked speed covers in the rest. One cut
# by this ends `stopped_short: "timeout"` with VERB_MAX_REASON, as a verb cut
# at VERB_MAX_S does, so explore follows it with another piece.
LEGS_MAX_S = VERB_MAX_S
LEG_OVERHEAD_S = 2.0
# 3.410: that time is the whole request's (`interface.REQUEST_DEADLINE`), the
# first leg's turns and waits included, and a turn's end leaves the back-out to
# the next request when under LEG_OVERHEAD_S is left. A verb that starts this
# much into it was not given a whole verb's time.
LATE_START_S = 1.0
# 3.141: a return farther than this from the chassis NOW is never looked
# ahead for (`_PivotRows`, as `pivot_blocked()`'s loop skipped it before).
PIVOT_NEAR_CM = PIVOT_MARGIN_CM + 20.0
# 3.141: the slack of `_PivotRows`' numpy pre-filter. It only picks
# which returns to re-check with the exact expression; a float's rounding
# (~1e-15 cm here) is far inside it, so it can never hide a blocking one.
PIVOT_FILTER_SLACK_CM = 1e-9

# ---- guarded verbs (PLAN-ros-alignment.md 3.22, PLAN-guarded-verbs.md) ----
#
# Under `drive: direct` a verb used to be vetted once, at its start, and then
# left to drive blind: a FORWARD allowed at 20cm covered 30cm, which on the
# car is up to 10cm past a wall (the sim hid it behind its half-cell cap).
# Now a verb whose backend can say what it means (`verb_plan()`) is carried
# out by `run_verb()` below, in periods of one wheel-loop tick
# (`robot.interface.carry_out_verb()`, whose VERB_PERIOD_S equals
# PIVOT_LOOKAHEAD_S above), each one re-reading the clearances
# `vet_wheel_velocity()` reads. `drive: ros` never reaches this: its wrapper
# has no plan, because the ROS chain already vets every period.
# Decision 1 (3.22): a move cut short is EXECUTED and says so; one that
# managed less than this was refused in all but name, and is reported as a
# refusal -- so R1b's stuck detector still ends a pinned robot `blocked`.
VERB_MIN_MOVE_M = 0.01
VERB_MIN_TURN_DEG = 0.5

# ---- the settle pass (PLAN-ros-alignment.md 3.29) ----
#
# On a real board (a plan on the wall clock) a verb's stop lands a little
# late -- 0.7 degrees per 10 ms at 1.2 rad/s -- and no feedback field can
# remove that. So after a verb that ended `complete`, wait for the wheels to
# stop and for fresh feedback, look again, and correct what is left SLOWLY,
# as a small verb of its own through `run_verb()`: vetted exactly as a move
# is, in whichever direction the error points. The ROS path has done this
# since 3.24 (robot/ros_drive.py), with the same tolerances. The sim's
# verbs (`advance()`, not the wall clock) are exact and never settle.
SETTLE_TOLERANCE_DEG = 0.5
SETTLE_TOLERANCE_M = 0.003
SETTLE_TURN_RAD_S = 0.1        # body yaw while correcting: 10 ms late = 0.06 deg
SETTLE_LINEAR_M_S = 0.02       # 10 ms late = 0.2 mm
SETTLE_WAIT_S = 0.15           # wheels stopped, and three 50 ms feedback frames
SETTLE_PASSES = 3

# What counts as "the path the next move crosses" -- phase M3, reworked by
# PLAN-onboard-perception.md section 5.1. The reason is geometry rather
# than taste, and the geometry is an ANGLE.
#
# The rule: a zone is in the path if its bearing is within
# +/-atan(half the chassis width / one move's travel) of straight ahead.
# That is the cone the chassis sweeps crossing the ground the next move
# covers, so the veto refuses what the robot would hit and nothing else.
#
# The two failure modes either side of it are both real and both
# observable in the grid world. Too WIDE and the outermost rays of a
# 60-degree cone read the side walls of a 30cm corridor at ~18cm, so the
# robot is permanently vetoed in every corridor it is supposed to drive
# down. Too NARROW and it degenerates to the single centre ray
# `get_distance()` already was, looking straight through a doorway while
# the frame is about to catch the chassis.
#
# **Why this is an angle and not a fraction of the columns.** It used to
# be `PATH_FRACTION = 0.5`, the middle half of the columns, which was a
# sound proxy while every sensor considered had a narrow forward field --
# 60 degrees in the sim, 45 on a VL53L5CX. On a 360-degree lidar the
# middle half of the columns is +/-90 degrees: the entire forward
# hemisphere, which is precisely the permanently-vetoed-in-every-corridor
# failure above. The grid carried `rows`/`cols` but never the angular span
# they cover, because with every sensor so far that span was implicit and
# similar. A 360-degree sensor makes the omission load-bearing, so
# `get_depth_grid()` now carries `fov_deg` and this selects on it.
#
# On the sim's 60-degree/8-column grid the two rules pick the same four
# zones, which is what makes this a change of input rather than of
# behaviour. On a 45-degree ToF the angular rule picks six columns where
# the fraction picked four -- the fraction's +/-11.25 degrees spans 12cm at
# one move's travel, which does NOT bracket a 16.5cm chassis. The old
# comment claimed it did. It was arithmetic that happened to land close
# enough on the one sensor it was checked against.
#
# The cone's width (`cone_width_cm`) is the PiCar-X's 16.5cm. It was kept on the belief that
# it over-states the differential chassis (148mm) and so errs wide -- but
# 148mm is the DECK. Across the wheels the old chassis was 19.8cm, and the
# UGV Rover is 23.1cm (the description's footprint, the xacro, nav2's
# footprint), so this cone errs NARROW by ~6.6cm. The corridor check above
# is what covers the gap
# (3.18); this cone alone does not. **Re-measure it on the real chassis**
# -- a hardware-day pre-flight item, not a guess to leave standing.
#
# Y7 (3.277, criterion f): its source is now the body description's
# `cone_width_cm` (bodies/rover/body.yaml), KEPT at 16.5 rather than derived
# from the footprint: derived (23.1) it would widen the cone and change its
# answers, which Y7 must not. Y8 (3.278): read per controller
# (`Geometry.cone_width_cm`); the module alias is gone.

# How far the range sensor sits BEHIND the leading edge of the chassis.
# Subtracted from every measured clearance, so `min_distance_cm` means
# what everyone reads it as: room between the *bumper* and the obstacle,
# not between the sensor and the obstacle.
#
# **0.0 is correct for every backend that exists today and will be wrong
# the day a lidar is fitted.** The PiCar-X's ultrasonic points forward from
# the front of the chassis, so sensor origin and bumper coincide and the
# term vanishes; the sim's rays are cast from a robot that is a point and
# has no bumper at all. A 360-degree lidar moves the origin to the middle
# of a ~228 x 148mm deck -- roughly 11-14cm back -- at which point a
# reading of "20cm" is 6-9cm of actual gap, inside the travel of the
# compliant bumper that is supposed to be the last resort.
#
# That is why this exists now rather than on hardware day: the number is
# currently zero, so nothing changes, but the *meaning* of the comparison
# at `check_and_execute()` is pinned before a sensor move can alter it
# silently. Measure it on the real chassis and set
# `safety.sensor_to_bumper_cm` -- a hardware-day pre-flight item alongside
# the cone's width above.
#
# One offset, applied to both the grid and the scalar, because today one
# sensor answers both. A robot carrying a deck-centre lidar AND a
# front-mounted ToF has two different mounts and needs the offset to ride
# on the grid the way `fov_deg` does (PLAN-onboard-perception.md 5.1 is
# the precedent for exactly that move). Don't infer a second copy here --
# publish it from the backend when that day comes.
SENSOR_TO_BUMPER_CM = 0.0

# How far ahead the cone is required to bracket the chassis: one move's
# travel, since that is the ground `path_zone_indices()` is asked about.
# One grid cell in the sim, and what the original arithmetic used.
PATH_REFERENCE_CM = 30.0
# The cone's half-angle is `Geometry.path_half_angle_deg`:
# atan(cone width / 2 / PATH_REFERENCE_CM).


class Geometry:
    """Y8 (3.278): the numbers this module judges a body by, from its
    description (`robot/body.py`): the footprint, the lidar's offset, the
    cone's width, the chassis cap, the verb step, and what follows from
    them. One per controller (`SafetyController.geometry`, from its robot's
    `describe()`); the module functions take one, the nominal Rover's when
    a frozen reference calls them without. Every derived number is the
    expression the module constants used before Y8, so the answers are
    bit-identical (3.278 criterion c)."""

    __slots__ = ("length_m", "width_m", "lidar_x_m", "cone_width_cm", "max_v_m_s", "step_m",
                 "half_len_cm", "half_wid_cm", "lidar_to_rear_bumper_cm",
                 "lidar_to_front_bumper_cm", "path_half_angle_deg")

    def __init__(self, body):
        self.length_m = body.footprint.length_m
        self.width_m = body.footprint.width_m
        lidar = body.lidar
        # A body with no 2-D lidar has no usable scan, so the offset is never
        # applied to one; 0.0 keeps the arithmetic defined.
        self.lidar_x_m = lidar.x_m if lidar is not None else 0.0
        self.cone_width_cm = body.cone_width_cm
        self.max_v_m_s = body.drive.max_v_m_s
        self.step_m = body.verbs.step_m
        self.half_len_cm = self.length_m * 50.0
        self.half_wid_cm = self.width_m * 50.0
        # How far the lidar sits from the REAR bumper: half the chassis plus
        # its offset ahead of the centre. Subtracted from a rear range before
        # it is compared with `min_distance_cm`. (Was 15.0 -- half the old
        # sim's 30 cm robot -- until 3.27 derived it from the chassis.)
        self.lidar_to_rear_bumper_cm = self.length_m * 50.0 + self.lidar_x_m * 100.0
        # 3.42: and to the front bumper -- the lidar is 4 cm ahead of the
        # centre, so the front edge is nearer to it than the rear.
        self.lidar_to_front_bumper_cm = self.length_m * 50.0 - self.lidar_x_m * 100.0
        self.path_half_angle_deg = math.degrees(
            math.atan(self.cone_width_cm / 2 / PATH_REFERENCE_CM))

    def __eq__(self, other):
        return isinstance(other, Geometry) and all(
            getattr(self, k) == getattr(other, k) for k in self.__slots__)

    __hash__ = None

    def __repr__(self):
        return (f"Geometry(length_m={self.length_m}, width_m={self.width_m}, "
                f"lidar_x_m={self.lidar_x_m}, cone_width_cm={self.cone_width_cm})")


# What the module functions use when called without a geometry: the frozen
# references alone (`tests/vet_reference.py` calls `_corridor_room(along,
# lateral)`). Live code passes its controller's (tests/test_layering.py).
_NOMINAL_GEOMETRY = Geometry(_nominal_body())

# The pre-5.1 rule, still used for a grid that does not declare `fov_deg`.
# Correct for the narrow forward sensors that are the only ones able to
# omit it (see `path_zone_indices()`), and wrong for a wide one -- which is
# why omitting it is warned about rather than silently accepted.
PATH_FRACTION = 0.5

# Above how many columns an undeclared field of view is treated as a
# mistake rather than as a narrow sensor. `DEPTH_COLS_DEFAULT` is what a
# VL53L5CX gives per row and what every backend here publishes today, so
# anything wider is a sensor this module has not been told the geometry of.
_WIDE_GRID_COLS = DEPTH_COLS_DEFAULT

# One warning per process, not per call: this is on the veto's hot path.
_warned_missing_fov = False


def _zone_bearings_deg(cols: int, fov_deg: float) -> list:
    """The bearing of each column's centre, left to right, relative to
    straight ahead.

    Matches how the zones are cast in the first place -- `MockRobot`'s
    `get_depth_grid()` and `sim/renderer.py`'s ray loop both walk
    `-fov/2 + fov * (i + 0.5) / cols`. Two copies of that convention is
    how the strip and the veto would start disagreeing about which
    direction a zone points.
    """
    return [-fov_deg / 2 + fov_deg * (i + 0.5) / cols for i in range(cols)]


def path_zone_indices(rows: int, cols: int, fov_deg=None, pan_deg=None,
                      half_angle_deg: Optional[float] = None) -> list:
    """Which zones of a `rows` x `cols` grid the next move crosses.

    `fov_deg` is the grid's own horizontal field of view, straight out of
    `get_depth_grid()`. Given one, the path is every column whose bearing
    is within `half_angle_deg` of ahead (the body's cone,
    `Geometry.path_half_angle_deg`; the nominal Rover's when not given).
    Without one, it falls back to
    the middle `PATH_FRACTION` of the columns.

    **The fallback is for narrow sensors only, and says so out loud.** A
    backend that reports real ranges over a wide field and omits `fov_deg`
    gets the pre-5.1 behaviour, which on a 360-degree unit selects the
    whole forward hemisphere and vetoes everything. That is a silent
    fallback of exactly the kind M7 exists to remove, so it warns.

    **`pan_deg` is where the grid points, relative to the BODY** (3.18 part
    2), published by a backend whose depth sensor pans with the camera --
    the sim's does. Zones are chosen by their bearing relative to the body,
    because the path is where the chassis goes, not where the camera looks.
    A grid panned off the path returns NO zones, and `path_clearance()` says
    so rather than reading a side wall as the way ahead: 3.17's "flaky"
    18.0 cm was exactly that, a camera left panned by a preempted mission.

    Rows are not narrowed here: the sim publishes `rows: 1` (`cast_ray()`
    has no elevation), and on a real sensor the rows that matter are
    decided by M8's floor rejection, which is geometry this layer does not
    have. Taking all rows until then is the conservative reading -- a floor
    return would veto a legal move rather than hide a real one.
    """
    global _warned_missing_fov
    if cols <= 0:
        return []
    half = _NOMINAL_GEOMETRY.path_half_angle_deg if half_angle_deg is None else half_angle_deg

    pan = float(pan_deg or 0.0)
    if fov_deg and fov_deg > 0:
        bearings = [(b + pan + 180.0) % 360.0 - 180.0
                    for b in _zone_bearings_deg(cols, float(fov_deg))]
        chosen = [c for c, b in enumerate(bearings) if abs(b) <= half]
        if not chosen:
            # Slices wider than the cone itself -- a coarse 360-degree grid.
            # Keep the column(s) pointing most nearly ahead rather than
            # returning nothing and falling through to the scalar, which is
            # the same `max(1, ...)` promise the fraction branch makes --
            # but only a slice that actually COVERS ahead. A grid panned
            # off the path has none, and says so by returning nothing.
            nearest = min(abs(b) for b in bearings)
            if nearest <= float(fov_deg) / cols / 2 + 1e-9:
                chosen = [c for c, b in enumerate(bearings)
                          if abs(abs(b) - nearest) < 1e-9]
    elif abs(pan) > half:
        # No geometry, and pointed away: nothing in it is the path.
        chosen = []
    else:
        if cols > _WIDE_GRID_COLS and not _warned_missing_fov:
            _warned_missing_fov = True
            logger.warning(
                "depth grid reports %d columns but no fov_deg -- falling back to "
                "the middle %.0f%% of columns, which is only correct for a narrow "
                "forward sensor. A wide sensor must declare fov_deg "
                "(PLAN-onboard-perception.md 5.1).", cols, PATH_FRACTION * 100)
        span = max(1, round(cols * PATH_FRACTION))
        first = (cols - span) // 2
        chosen = list(range(first, first + span))

    return [r * cols + c for r in range(rows) for c in chosen]


def _corridor_room(along_cm: float, lateral_cm: float,
                   geom: Optional[Geometry] = None) -> Optional[float]:
    """How far the chassis can travel before its leading edge reaches a
    point `along_cm` ahead of `base_link` (in the direction of travel) and
    `lateral_cm` off the centre-line -- 3.18's swept corridor, the one rule
    the scan (`footprint_clearance()`) and the floor band
    (`floor_clearance()`) are both judged by. Ahead of the edge and within
    half the width plus `CORRIDOR_SIDE_MARGIN_CM`: its distance past the
    edge. Beside the body, only within the outline's own width: 0.0 (the
    body is on it). Anything else never stops a straight move (R6's
    stop-polygon froze the robot against a jamb): None. `geom`: the body's
    (`SafetyController.geometry`); the nominal Rover's when not given."""
    g = _NOMINAL_GEOMETRY if geom is None else geom
    half_len = g.half_len_cm
    half_wid = g.half_wid_cm
    if along_cm > half_len and lateral_cm <= half_wid + CORRIDOR_SIDE_MARGIN_CM:
        return along_cm - half_len
    if 0.0 < along_cm <= half_len and lateral_cm <= half_wid:
        return 0.0
    return None


def _corridor_rooms(along, lateral, geom: Optional[Geometry] = None):
    """`_corridor_room()` over arrays (3.141.E): the room for each point, inf
    where it never stops a straight move. The same products, differences
    and comparisons, so the same numbers; `tests/test_vet_cost_3141.py` pins
    the two equal."""
    g = _NOMINAL_GEOMETRY if geom is None else geom
    half_len = g.half_len_cm
    half_wid = g.half_wid_cm
    ahead = (along > half_len) & (lateral <= half_wid + CORRIDOR_SIDE_MARGIN_CM)
    beside = (0.0 < along) & (along <= half_len) & (lateral <= half_wid)
    return np.where(ahead, along - half_len, np.where(beside, 0.0, np.inf))


class _ScanPoints:
    """3.141.E: a scan's returns in the body frame, computed once for every
    vet stage that reads the same scan contents (`scan_points_cm()`'s exact
    Python arithmetic, so every later answer is the per-point loop's): the
    corridor, the turn guard, and the robot server's two vets of one tick
    (the wheel loop's and `/wheels`'). The last scan's contents are kept,
    read-only; a different scan (or lidar offset) replaces them. Only the key
    and the arrays are held, never the caller's scan."""

    _last = None                       # (key, (X, Y))

    @classmethod
    def of(cls, scan: dict, lidar_x_m: float) -> tuple:
        """`(X, Y)`: the points, in scan order, as read-only numpy arrays,
        the lidar `lidar_x_m` ahead of base_link (the body's). Keyed by the
        scan's contents and the offset every time (no identity shortcut: a
        scan changed in place must never get its old points)."""
        key = (scan["angle_min_deg"], scan["angle_increment_deg"], lidar_x_m,
               tuple(scan["ranges_m"]))   # a scan without them raises, as before
        last = cls._last
        if last is not None and last[0] == key:
            return last[1]
        a = np.array(list(scan_points_cm(scan, lidar_x_m)), dtype=float).reshape(-1, 2)
        xs, ys = a[:, 0].copy(), a[:, 1].copy()
        xs.setflags(write=False)
        ys.setflags(write=False)
        cls._last = (key, (xs, ys))    # one assignment: old or new, never half
        return xs, ys


class _PivotRows:
    """A scan's returns as `pivot_blocked()` looks at them, built once for
    all of `pivot_scale()`'s passes (3.141.B), in one numpy pass from the
    scan's exact body-frame points (3.141.E: `_ScanPoints`).

    Each return is rotated across the aged arc of `missed` radians (3.42: a
    real lidar's points are up to ~150 ms old and the body may have been
    turning since, so each point's bearing NOW lies on an arc between where
    the scan put it and that turn later). The rows are every `(x, y)` of
    those whose distance to the chassis rectangle now is within
    `PIVOT_NEAR_CM`, in scan order (point by point, the arc in order) -- the
    ones the per-point loop before 3.141 went on to look ahead for.

    `first_blocking(c, s)` answers one pass: the distance after the turn
    (cos `c`, sin `s`) of the first row in scan order that ends under
    `PIVOT_MARGIN_CM` AND closes, or None. The rotations are numpy's (the
    same IEEE products and differences as Python's); the distances are
    numpy's `hypot`, which may differ from `math.hypot` in the last bit, so
    they are a filter only, with `PIVOT_FILTER_SLACK_CM` to spare: every row
    it passes is decided in order by the exact expressions the loop used --
    its distance now (a row the loop would not have kept is skipped) and
    after -- so the first blocking row and its number are the loop's."""

    def __init__(self, scan: dict, missed: float, geom: Geometry):
        self.scan, self.missed = scan, missed
        arc = [missed * k / PIVOT_AGE_SAMPLES for k in range(PIVOT_AGE_SAMPLES + 1)] \
            if missed else [0.0]
        rots = [(math.cos(-a), math.sin(-a)) for a in arc]
        self._hl, self._hw = geom.half_len_cm, geom.half_wid_cm
        # A return farther from base_link than this cannot come within
        # PIVOT_NEAR_CM of the chassis at any rotation: never rotated.
        reach = PIVOT_NEAR_CM + math.hypot(self._hl, self._hw) + PIVOT_FILTER_SLACK_CM
        x0, y0 = _ScanPoints.of(scan, geom.lidar_x_m)
        keep = np.hypot(x0, y0) <= reach
        x0, y0 = x0[keep], y0[keep]
        # One column per point of the arc, so a row-major flatten is the
        # loop's order: point by point, the arc in order.
        if len(x0):
            xs = np.stack([ca * x0 - sa * y0 for ca, sa in rots], axis=1).ravel()
            ys = np.stack([sa * x0 + ca * y0 for ca, sa in rots], axis=1).ravel()
        else:
            xs = ys = np.zeros(0)
        nows = self._ndist(xs, ys)
        near = nows <= PIVOT_NEAR_CM + PIVOT_FILTER_SLACK_CM
        self._xs, self._ys, self._nows = xs[near], ys[near], nows[near]

    def _dist(self, x: float, y: float) -> float:
        return math.hypot(max(abs(x) - self._hl, 0.0), max(abs(y) - self._hw, 0.0))

    def _ndist(self, xs, ys):
        return np.hypot(np.maximum(np.abs(xs) - self._hl, 0.0),
                        np.maximum(np.abs(ys) - self._hw, 0.0))

    def first_blocking(self, c: float, s: float) -> Optional[float]:
        xs, ys, nows = self._xs, self._ys, self._nows
        if not len(xs):
            return None
        after = self._ndist(c * xs - s * ys, s * xs + c * ys)
        slack = PIVOT_FILTER_SLACK_CM
        for i in np.flatnonzero((after < PIVOT_MARGIN_CM + slack)
                                & (after < nows - 1e-6 + slack)).tolist():
            x, y = float(xs[i]), float(ys[i])
            now = self._dist(x, y)
            if now > PIVOT_NEAR_CM:
                continue
            after_i = self._dist(c * x - s * y, s * x + c * y)
            if after_i < PIVOT_MARGIN_CM and after_i < now - 1e-6:
                return after_i
        return None


def _body_vets_moves(robot) -> bool:
    """3.228.B: True only when the body says it vets every move again behind
    this controller (`vets_moves_on_server()`: `RemoteRobot`, whose moves the
    robot server re-vets). Anything else, or a failure to ask, is False: the
    controller then refuses as it always did."""
    probe = getattr(type(robot), "vets_moves_on_server", None)
    if not callable(probe):
        return False
    try:
        return robot.vets_moves_on_server() is True
    except Exception:  # noqa: BLE001 -- unknown: refuse here, as before
        return False


def _body_self_box(robot):
    """The self box a body reports (`lidar_self_box_cm()`), or None when it
    reports none, cannot be asked, or reports something that is not a valid
    box: the controller then sees the whole scan, which refuses more, never
    less."""
    probe = getattr(type(robot), "lidar_self_box_cm", None)
    if not callable(probe):
        return None
    try:
        # Its shape only: the outline check is against the controller's own
        # body (`SafetyController._set_body`), never the nominal Rover's (Y8 review).
        return _parse_self_box(robot.lidar_self_box_cm())
    except Exception:  # noqa: BLE001 -- an unreadable box is no box
        return None


def _parse_self_box(value) -> Optional[Tuple[float, float, float, float]]:
    """`self_box()`'s shape checks alone (four finite numbers, a real box);
    None for None or "". The outline check is `_self_box_inside()`."""
    if value is None or value == "":
        return None
    parts = value.split(",") if isinstance(value, str) else list(value)
    if len(parts) != 4:
        raise ValueError(f"a lidar self box is x_min,x_max,y_min,y_max in cm, got {value!r}")
    x0, x1, y0, y1 = (float(v) for v in parts)
    if not all(math.isfinite(v) for v in (x0, x1, y0, y1)) or not (x0 < x1 and y0 < y1):
        raise ValueError(f"a lidar self box needs x_min < x_max and y_min < y_max, got {value!r}")
    return (x0, x1, y0, y1)


def _self_box_inside(box, geom: "Geometry", value=None) -> None:
    """Raises ValueError unless `box` lies inside `geom`'s outline by
    `SELF_BOX_EDGE_MIN_CM` on every side and not ahead of its lidar."""
    value = box if value is None else value
    x0, x1, y0, y1 = box
    hl = geom.half_len_cm - SELF_BOX_EDGE_MIN_CM
    hw = geom.half_wid_cm - SELF_BOX_EDGE_MIN_CM
    if not (-hl <= x0 and x1 <= hl and -hw <= y0 and y1 <= hw):
        raise ValueError(f"the lidar self box {value!r} is not inside the chassis outline "
                         f"by {SELF_BOX_EDGE_MIN_CM} cm (x within +/-{hl:.2f}, y within +/-{hw:.2f})")
    if x1 > geom.lidar_x_m * 100.0:
        raise ValueError(f"the lidar self box {value!r} reaches ahead of the lidar "
                         f"(x_max must be <= {geom.lidar_x_m * 100.0:.1f} cm)")


def self_box(value, geom: Optional[Geometry] = None) -> Optional[Tuple[float, float, float, float]]:
    """3.218: `(x_min, x_max, y_min, y_max)` in cm, body frame (x ahead,
    y left), from a list or a "x0,x1,y0,y1" string; None for None or "".
    Raises ValueError unless it is a real box inside the chassis outline by
    `SELF_BOX_EDGE_MIN_CM` on every side, and not ahead of the lidar: the
    box is for what the lidar sees BEHIND it, so it can never mask the front
    half of the body (review, 3.218). `geom`: the body's outline and lidar
    (`SafetyController.geometry`); the nominal Rover's when not given."""
    box = _parse_self_box(value)
    if box is not None:
        _self_box_inside(box, _NOMINAL_GEOMETRY if geom is None else geom, value)
    return box



# ---------------- 3.252.H: the band hold ----------------
#
# The Rover's near-field phantoms ride with the body: a range in the floor
# band's bottom rows that stays put while the body drives. A real thing ahead
# closes by the distance the body drives. `_BandHold` passes, for one frame,
# a band zone nearer than BAND_HOLD_NEAR_CM only when both of these hold over
# the last BAND_HOLD_CM of forward travel, the travel confirmed by the lidar:
#
# * its column's near readings stayed within BAND_HOLD_TOL_CM (the
#   phantoms' spread; 3.5 cm in the simulator); and
# * projected back along the travel (BAND_HOLD_EVIDENCE_CM or more ago), the
#   point it names was seen empty in at least BAND_HOLD_ABSENT_MIN frames and
#   seen occupied in none. The band's columns are 0.76 deg wide, so a real
#   thing off the centre line sweeps across columns as the body closes and is
#   fresh in each; the first check alone would pass it. A world-fixed thing
#   was seen where it now projects; a phantom was not.
#
# Travel counts only when the lidar's straight-ahead returns, predicted
# through the odometry (turns included), agree within BAND_HOLD_LIDAR_TOL_CM.
# A disagreement (wheels turning, body still: slip or a stall the encoders
# count), a reverse, or unreadable wheels void everything held. Off unless
# ROBOT_BAND_HOLD=1 (or `band_hold=True`). PLAN-ros-alignment 3.252.H.
BAND_HOLD_ENV = "ROBOT_BAND_HOLD"
BAND_HOLD_NEAR_CM = 35.0           # brain/hazards.py BAND_NEAR_CM: the near field
BAND_HOLD_TOL_CM = 3.5             # the simulator's phantom spread (20-23.5 cm)
BAND_HOLD_CM = 8.0                 # confirmed travel a column must hold over (>= 2 x tol)
BAND_HOLD_SLACK_CM = 10.0          # frames kept past BAND_HOLD_CM (a column read in them holds)
BAND_HOLD_EVIDENCE_CM = 7.0        # back-projection only from frames this far back
BAND_HOLD_EVIDENCE_TOL_CM = 1.5    # a reading this near the projected range: occupied
BAND_HOLD_ABSENT_MIN = 3           # frames that must have seen the point empty
BAND_HOLD_LIDAR_TOL_CM = 2.0       # the lidar's closing against the wheels'
BAND_HOLD_LIDAR_HALF_DEG = 3.0     # "straight ahead" for the lidar
BAND_HOLD_LIDAR_MIN_RETURNS = 3
BAND_HOLD_PENDING_CM = 2.0         # wheel travel past the last lidar confirmation
BAND_HOLD_TURN_DEG = 20.0          # heading spread over the frames kept
BAND_HOLD_BACK_CM = 0.5            # a reverse farther than this voids
BAND_HOLD_SCAN_RANGE_M = 8.0       # the confirmation scan's reach (the D500 reads to 12 m)
BAND_HOLD_MERGE_CM = 0.25          # frames nearer than this (and 1 deg) merge
BAND_HOLD_MERGE_DEG = 1.0
BAND_HOLD_MAX_FRAMES = 256
BAND_HOLD_MAX_READINGS = 6         # per column per frame
BAND_HOLD_LOG_S = 10.0             # the INFO summary's period
BAND_HOLD_STALE_CM = 6.0           # the same band this far of travel: a stale grid, void


def band_hold_setting(value=None) -> bool:
    """`band_hold=` as given, else ROBOT_BAND_HOLD ("1" on; unset or "0"
    off). Anything else raises: a typo must not read as off."""
    if value is not None:
        return bool(value)
    raw = os.environ.get(BAND_HOLD_ENV, "").strip()
    if raw in ("", "0"):
        return False
    if raw == "1":
        return True
    raise ValueError(f"{BAND_HOLD_ENV}={raw!r}: expected 1 or 0")


class _HoldFrame:
    __slots__ = ("w", "X", "Y", "h", "ranges", "absent", "pts", "fwd", "band", "ok", "n")

    def __init__(self, w, X, Y, h, band, pts, fwd):
        self.w, self.X, self.Y, self.h = w, X, Y, h     # cm, cm, cm, deg (unwrapped, CW+)
        self.band = band                 # (cols, fov, pan, origin, min_cm, max_cm)
        self.ranges = {}                 # column -> ranges read there (cm)
        self.absent = set()              # columns that read nothing in range
        self.pts = pts                   # the lidar's forward sector, body cm (x, y right)
        self.fwd = fwd                   # median x straight ahead, or None
        self.ok = None                   # confirmed against which base frame (its `n`)
        self.n = 0                       # its serial, set by the hold


class _BandHold:
    """3.252.H's state, one per controller, every read and write under one
    lock (the wheel loop, a verb's thread and `/depth` all vet). It only ever
    PASSES a zone: anything it cannot judge is vetted as before."""

    def __init__(self):
        self._lock = threading.Lock()
        self._frames = []
        self._w_max = None
        self._serial = 0
        self.passed = 0                  # zones passed, over the controller's life
        self.voids = {}                  # reason -> count
        self.last_passed = frozenset()   # the columns passed on the latest vet
        self._logged = (time.monotonic(), 0, {})     # (when, passed, voids) at the last summary
        self._image = None               # (the band's contents, wheel travel when first read)
        self._recent = {}                # column -> wheel travel when it was last passed

    # -- state --
    def _void(self, why: str) -> None:
        if self._frames:
            self.voids[why] = self.voids.get(why, 0) + 1
            logger.debug("band hold voided: %s", why)
        self._frames = []
        self._w_max = None

    @staticmethod
    def _pose(robot) -> Optional[Tuple[float, float]]:
        """(signed mean wheel travel cm, odometry heading deg) or None."""
        try:
            w = robot.get_wheel_state() or {}
            o = robot.get_odometry() or {}
            if not (w.get("usable") and w.get("left") and w.get("right")
                    and o.get("usable") and o.get("heading_deg") is not None):
                return None
            travel = ((float(w["left"]["position_rad"]) + float(w["right"]["position_rad"]))
                      / 2.0 * float(w["wheel_radius_m"]) * 100.0)
            heading = float(o["heading_deg"])
        except Exception:  # noqa: BLE001 -- unread is unknown motion
            return None
        if not (math.isfinite(travel) and math.isfinite(heading)):
            return None
        return travel, heading

    @staticmethod
    def _sector(robot, lidar_x_cm: float):
        """The lidar's returns within BAND_HOLD_TURN_DEG + a margin of
        straight ahead, body cm (x ahead, y RIGHT), and their median x within
        BAND_HOLD_LIDAR_HALF_DEG; (None, None) when there is no scan."""
        get_scan = getattr(robot, "get_scan", None)
        if get_scan is None:
            return None, None
        try:
            scan = get_scan(max_range_m=BAND_HOLD_SCAN_RANGE_M)
            if not scan or not scan.get("usable", True):
                return None, None
            pts = np.array(list(scan_points_cm(scan, lidar_x_cm / 100.0)),
                           dtype=float).reshape(-1, 2)
        except Exception:  # noqa: BLE001 -- no confirmation, never an exception
            return None, None
        if not len(pts):
            return None, None
        xs, ys = pts[:, 0], -pts[:, 1]          # y LEFT -> y right
        bear = np.degrees(np.arctan2(ys, xs - lidar_x_cm))
        keep = (np.abs(bear) <= BAND_HOLD_TURN_DEG + BAND_HOLD_LIDAR_HALF_DEG + 5.0) & (
            xs > lidar_x_cm) & np.isfinite(xs) & np.isfinite(ys)
        sx, sy = xs[keep], ys[keep]
        return (sx, sy), _BandHold._fwd(sx, sy, lidar_x_cm)

    @staticmethod
    def _fwd(xs, ys, lidar_x_cm: float) -> Optional[float]:
        if xs is None or not len(xs):
            return None
        near = np.abs(np.degrees(np.arctan2(ys, xs - lidar_x_cm))) <= BAND_HOLD_LIDAR_HALF_DEG
        if int(near.sum()) < BAND_HOLD_LIDAR_MIN_RETURNS:
            return None
        return float(np.median(xs[near]))

    @staticmethod
    def _to(frame, X, Y):
        """World (dead-reckoned) cm -> `frame`'s body cm (x ahead, y right)."""
        h = math.radians(frame.h)
        dx, dy = X - frame.X, Y - frame.Y
        return dx * math.cos(h) + dy * math.sin(h), -dx * math.sin(h) + dy * math.cos(h)

    @staticmethod
    def _world(frame, x, y):
        h = math.radians(frame.h)
        return (frame.X + x * math.cos(h) - y * math.sin(h),
                frame.Y + x * math.sin(h) + y * math.cos(h))

    def _agrees(self, base, f, lidar_x_cm) -> Optional[bool]:
        """Does `f`'s straight-ahead return sit where `base`'s returns,
        carried through the odometry, say it should? None: cannot tell."""
        if f.fwd is None or base.pts is None:
            return None
        bx, by = base.pts
        h0, h1 = math.radians(base.h), math.radians(f.h)
        WX = base.X + bx * math.cos(h0) - by * math.sin(h0)
        WY = base.Y + bx * math.sin(h0) + by * math.cos(h0)
        dx, dy = WX - f.X, WY - f.Y
        px = dx * math.cos(h1) + dy * math.sin(h1)
        py = -dx * math.sin(h1) + dy * math.cos(h1)
        pred = self._fwd(px, py, lidar_x_cm)
        if pred is None:
            return None
        return abs(pred - f.fwd) <= BAND_HOLD_LIDAR_TOL_CM

    # -- one vet --
    def judge(self, robot, band: tuple, zones: list, cands: list, lidar_x_cm: float) -> frozenset:
        """Record this frame and answer the candidates' columns it passes.
        `band`: (cols, fov, pan, origin, min_cm, max_cm); `zones`: the band's
        zones; `cands`: [(column, distance_cm, bearing_deg incl. pan)] --
        the zones nearer than BAND_HOLD_NEAR_CM inside the corridor."""
        with self._lock:
            out = self._judge(robot, band, zones, cands, lidar_x_cm)
            self.last_passed = out
            self.passed += len(out)
            self._summary()
            return out

    def went_blind(self, robot, zones: list) -> frozenset:
        """The columns passed within the last BAND_HOLD_CM of travel (by the
        wheels, either way) that, or a neighbour of which, now read
        unusable: a passed thing that came inside the band's minimum range.
        They bind at the band's blind edge (Thermos: a thing that arrived
        at the phantoms' ranges is passed until it goes blind). Unread
        wheels: every recent column."""
        with self._lock:
            if not self._recent:
                return frozenset()
            pose = self._pose(robot)
            if pose is not None:
                self._recent = {c: w0 for c, w0 in self._recent.items()
                                if abs(pose[0] - w0) <= BAND_HOLD_CM}
            out = set()
            for c in self._recent:
                if not 0 <= c < len(zones):
                    continue                 # a band with fewer columns now
                for n in (c - 1, c, c + 1):
                    z = zones[n] if 0 <= n < len(zones) else None
                    if isinstance(z, dict) and z.get("status") == ZONE_UNUSABLE:
                        out.add(c)
            return frozenset(out)

    def _summary(self) -> None:
        """At most every BAND_HOLD_LOG_S, and only when something changed:
        the zones passed and the voids since the last line (INFO)."""
        now = time.monotonic()
        when, passed, voids = self._logged
        if now - when < BAND_HOLD_LOG_S:
            return
        new_voids = {k: v - voids.get(k, 0) for k, v in self.voids.items() if v != voids.get(k, 0)}
        if self.passed != passed or new_voids:
            logger.info("band hold: %d zones passed, voids %s in the last %.0f s",
                        self.passed - passed, new_voids or "{}", now - when)
        self._logged = (now, self.passed, dict(self.voids))

    def _judge(self, robot, band, zones, cands, lidar_x_cm) -> frozenset:
        if not cands and not self._frames:
            return frozenset()
        pose = self._pose(robot)
        if pose is None:
            self._void("wheels_unread")
            return frozenset()
        w, heading = pose
        if self._w_max is not None and w < self._w_max - BAND_HOLD_BACK_CM:
            self._void("reverse")
        # The same band again (code review): a grid that has not updated
        # names the pose it was taken at, never this one, so it is never
        # recorded again. Its answer stands for BAND_HOLD_STALE_CM of travel
        # (a camera slower than the vets), then everything held is void.
        # Nor after a void: the image keeps its pose until the band changes.
        image = tuple((z.get("status"), z.get("distance_cm")) if isinstance(z, dict) else None
                      for z in zones)
        if self._image is not None and self._image[0] == image:
            moved = abs(w - self._image[1])
            if moved > BAND_HOLD_STALE_CM and self._frames:
                self._void("stale_grid")
                return frozenset()
            if moved >= BAND_HOLD_MERGE_CM:
                if not self._frames:
                    return frozenset()
                return self.last_passed & frozenset(c[0] for c in cands)
        else:
            self._image = (image, w)
        last = self._frames[-1] if self._frames else None
        if last is not None:
            dh = (heading - last.h + 180.0) % 360.0 - 180.0
            h = last.h + dh
            dw = w - last.w
            mid = math.radians(last.h + dh / 2.0)
            X, Y = last.X + dw * math.cos(mid), last.Y + dw * math.sin(mid)
        else:
            h, X, Y = heading, 0.0, 0.0
        self._w_max = w if self._w_max is None else max(self._w_max, w)
        if (last is not None and abs(w - last.w) < BAND_HOLD_MERGE_CM
                and abs(h - last.h) < BAND_HOLD_MERGE_DEG and last.band == band):
            frame = last                 # the same place: one frame, more readings
        else:
            pts, fwd = self._sector(robot, lidar_x_cm)
            frame = _HoldFrame(w, X, Y, h, band, pts, fwd)
            self._serial += 1
            frame.n = self._serial
            self._frames.append(frame)
        for i, z in enumerate(zones):
            if not isinstance(z, dict):
                continue
            st = z.get("status")
            if st == ZONE_NO_TARGET:
                frame.absent.add(i)
            elif st == ZONE_RANGE and z.get("distance_cm") is not None:
                try:
                    d = float(z["distance_cm"])
                except (TypeError, ValueError, OverflowError):
                    continue
                if math.isfinite(d):
                    got = frame.ranges.setdefault(i, [])
                    got.append(d)
                    if len(got) > BAND_HOLD_MAX_READINGS:
                        del got[0]           # the latest kept (Thermos: a thing that came later)
        # Keep the window (and the frame just before it), at most MAX frames.
        floor_w = w - BAND_HOLD_CM - BAND_HOLD_SLACK_CM
        keep = [f for f in self._frames if f.w >= floor_w]
        if len(keep) > BAND_HOLD_MAX_FRAMES:
            keep = keep[-BAND_HOLD_MAX_FRAMES:]
        self._frames = keep
        if not cands:
            return frozenset()
        # Travel confirmed by the lidar, against the window's first frame.
        base = next((f for f in keep if f.pts is not None), None)
        if base is None:
            return frozenset()
        confirmed = None
        for f in keep:
            if f is base:
                continue
            if f.ok != base.n:
                agree = self._agrees(base, f, lidar_x_cm)
                if agree is False:
                    self._void("slip")
                    return frozenset()
                if agree is None:
                    continue
                f.ok = base.n
            confirmed = f.w if confirmed is None else max(confirmed, f.w)
        if confirmed is None or w - confirmed > BAND_HOLD_PENDING_CM:
            return frozenset()
        if base.w > confirmed - BAND_HOLD_CM:
            return frozenset()
        hs = [f.h for f in keep]
        if max(hs) - min(hs) > BAND_HOLD_TURN_DEG:
            return frozenset()
        here = keep[-1]
        out = set()
        for col, d, bdeg in cands:
            if self._passes(keep, here, col, d, bdeg, band, confirmed):
                out.add(col)
                self._recent[col] = w
        return frozenset(out)

    def _passes(self, keep, here, col, d, bdeg, band, confirmed) -> bool:
        # 1. the column held its range over the confirmed travel
        early = late = False
        lo = hi = d
        for f in keep:
            near = [r for r in f.ranges.get(col, ()) if r < BAND_HOLD_NEAR_CM]
            if not near:
                continue
            if f.w <= confirmed - BAND_HOLD_CM:
                early = True
            late = True
            lo, hi = min(lo, *near), max(hi, *near)
            if hi - lo > BAND_HOLD_TOL_CM:
                return False
        if not (early and late):
            return False
        # 2. projected back, the point was seen empty and never occupied
        origin = band[3]
        b = math.radians(bdeg)
        WX, WY = self._world(here, origin + d * math.cos(b), d * math.sin(b))
        absent = 0
        for f in keep:
            if here.w - f.w < BAND_HOLD_EVIDENCE_CM:
                continue
            cols, fov, pan, f_origin, min_cm, max_cm = f.band
            x, y = self._to(f, WX, WY)
            dk = math.hypot(x - f_origin, y)
            bk = math.degrees(math.atan2(y, x - f_origin)) - pan
            c = int(math.floor((bk + fov / 2.0) / fov * cols))
            if not (0 <= c < cols) or not (min_cm <= dk <= max_cm):
                continue                 # it could not have been seen there
            past = {}
            for n in (c - 1, c, c + 1):
                got = f.ranges.get(n, ())
                if any(abs(r - dk) <= BAND_HOLD_EVIDENCE_TOL_CM for r in got):
                    return False         # seen there: world-fixed
                past[n] = n in f.absent or any(r > dk + BAND_HOLD_EVIDENCE_TOL_CM for r in got)
            # Seen past by the column itself; or, where only a nearer reading
            # hid it there, by both neighbours. An unusable or unread column
            # is no evidence (Thermos).
            hidden = bool(f.ranges.get(c)) and not past[c]
            absent += past[c] or (hidden and past[c - 1] and past[c + 1])
        return absent >= BAND_HOLD_ABSENT_MIN


def _rear_unseen_shortfall(source: str) -> bool:
    """3.248: a reverse short of room because of what the lidar cannot see
    astern -- no track (`astern_occluded`), the track's own end (`retrace`)
    -- or a return it does see in the corridor astern (`scan_footprint
    (retrace)`), which the line-up re-judges at the new heading. Never a
    drop or a stairs zone: those are not the unseen rear."""
    return source in ("astern_occluded", "retrace") or source.startswith("scan_footprint")


class SafetyController:
    # 3.253: the clock and sleep the post-line-up wait runs on (class
    # defaults, so a controller built without __init__ has them); a
    # simulator whose scan has its own clock replaces both on the instance.
    settle_clock = staticmethod(lambda: time.monotonic())     # looked up at call time
    settle_sleep = staticmethod(lambda dt: time.sleep(dt))
    # 3.256: the clock the legs' time budget (LEGS_MAX_S) runs on -- the
    # request's real time, which RemoteRobot's timeout counts.
    legs_clock = staticmethod(lambda: time.monotonic())

    def __init__(self, robot: RobotInterface, min_distance_cm: float = 20.0,
                 sensor_to_bumper_cm: float = SENSOR_TO_BUMPER_CM, self_box_cm=None,
                 body=None, band_hold: Optional[bool] = None, dynamic_margin: bool = False):
        self.robot = robot
        # 3.430: in a tight spot the robot slows and may then keep a smaller
        # line, ahead (and astern where the lidar sees). None: off, and nothing
        # below differs from a controller built before it.
        self.tight = None
        if dynamic_margin:
            from robot.tight_spot import TightSpot     # lazy: the brain's imports are pinned
            self.tight = TightSpot()
        # 3.252.H: the floor band passes a near thing that keeps its range
        # while the body drives (`_BandHold`). None reads ROBOT_BAND_HOLD
        # (off unless "1"); a bad value raises here, at start.
        # A controller whose body vets every move again on the robot server
        # (`RemoteRobot`, the brain's) keeps no hold: it defers those zones
        # to the server's, which has the last word (rule 4), and reads
        # nothing more over HTTP (code review).
        hold_on = band_hold_setting(band_hold)
        self._band_defer = hold_on and _body_vets_moves(robot)
        self._band_hold = _BandHold() if hold_on and not self._band_defer else None
        # Y8 (3.278): the body this controller judges by -- its robot's
        # `describe()` (in the brain, `RemoteRobot`'s `GET /body`), read on
        # first use and kept (`body` / `geometry` below); `body=` names one.
        self._bg = None                           # (body, Geometry), one write
        self.min_distance_cm = min_distance_cm
        self.sensor_to_bumper_cm = sensor_to_bumper_cm
        # 3.218: the part of the robot its own lidar sees. Returns in it are
        # not obstacles to a FORWARD move, and with one configured the lidar
        # cannot see behind the body: every reverse is `astern_occluded`.
        # None: no such part. Unnamed here, the body is asked: the brain's
        # controller reaches the robot server's box through `RemoteRobot`
        # (review: it refused every forward move the server allowed).
        from_body = self_box_cm is None
        self._box_from_body = from_body
        if from_body:
            self_box_cm = _body_self_box(robot)
        self.self_box_cm = _parse_self_box(self_box_cm)      # a bad shape raises here
        # Y8 (3.278): its place inside the outline is checked against THIS
        # body's outline, here when the body can be read -- named (`body=`,
        # the robot server's), or asked of the robot -- and never as a reason
        # a controller cannot be built: a body that cannot be read now (the
        # brain's `GET /body` failing, review) defers the check to first use
        # (`_set_body`). Without a box the body is not asked here at all.
        if body is None and self.self_box_cm is not None:
            try:
                body = description_of(robot)
            except Exception:  # noqa: BLE001 -- unread now: checked on first use
                body = None
        if body is not None:
            self._set_body(body)
        # 3.224: with the rear hidden, the body's own recent track is the
        # only ground known clear astern (robot/retrace.py). Kept only with
        # a self box: without one nothing about reverse changes. 3.311: its
        # outline is this controller's body's; a body not read yet hands it
        # over on first use (`_set_body`, from any vet's `geometry`), and until
        # then no floor is covered (never the Rover's guessed).
        self._retrace = None
        if self.self_box_cm is not None:
            from robot.retrace import RetraceTrack     # lazy: the brain's imports are pinned
            track = RetraceTrack(None)
            bg = getattr(self, "_bg", None)
            if bg is not None:
                try:
                    track.set_body(bg[0])
                except ValueError as e:           # a duck-typed body's bad footprint
                    logger.warning("retrace: no covered floor for this body (%s)", e)
            self._retrace = track
        self._sample_lock = threading.Lock()
        # 3.286: whose track this is, for the drop log ("server": the robot
        # server's, the one every REVERSE is finally vetted against;
        # "fallback": its non-ROS twin; "local": any other controller, the
        # brain's included, whose track a body that vets again behind it
        # makes advisory).
        self.track_name = "local"
        # 3.228.B (3.229 follow-up (d)): a body that vets every move again
        # behind this controller (the robot server over HTTP, `RemoteRobot`)
        # is handed an `astern_occluded` REVERSE instead of having it refused
        # here: the server samples its retrace track at 20 Hz, this controller
        # only per vet, so a retrace the server allows was refused here. Only
        # that one refusal; the server keeps the last word (rule 4).
        self.defer_astern_occluded = _body_vets_moves(robot)
        # The straight verb in progress, as ASKED (3.44): its speed, and
        # whether it was asked at creep speed. The wheel loop reads these on
        # another thread; plain attribute reads, set before the verb runs.
        self._asked_v_m_s: Optional[float] = None
        self._creep_asked = False
        # 3.243: the stairs a person marked on the saved map
        # (`robot/stairs_guard.py`), a hard stop judged on the pose. Set by
        # the robot server; None (every other controller): no stairs veto.
        self.stairs = None
        # 3.247: the chassis' attitude (`robot/tilt_guard.py`): a dip over an
        # edge stops every motion but the back-off. Set by the robot server;
        # None (every other controller): no tilt veto.
        self.tilt = None
        # 3.250: the live speed cap, a callable answering m/s or None (no cap
        # for the move being vetted: none set, lapsed, or a person driving).
        # Set by the robot server; None (every other controller): no cap.
        # It only ever slows a move, and never changes a bar (see
        # vet_wheel_velocity and check_and_execute).
        self.speed_cap = None
        self._cap_bar_v: Optional[float] = None

    def _set_body(self, body) -> None:
        geometry = Geometry(body)                 # raises before anything is kept
        # 3.311: the retrace track's outline is checked here too, before
        # anything is kept (review); handed over below.
        retrace = getattr(self, "_retrace", None)
        outline = None
        if retrace is not None:
            from robot.retrace import outline_of
            outline = outline_of(body)
        box = getattr(self, "self_box_cm", None)
        if box is not None:
            try:
                _self_box_inside(box, geometry)
            except ValueError as e:
                if not getattr(self, "_box_from_body", False):
                    raise                         # a named box outside the outline: refused
                # A box the body reported that does not fit its outline is no
                # box -- the whole scan is seen, which refuses more (3.218) --
                # at build or on a deferred first use alike (review), said so.
                logger.warning("lidar self box %s reported by the body does not fit its "
                               "outline (%s): this controller runs without one", box, e)
                # One attribute write; the retrace track is left alone (it is
                # read only while a box is set), so a thread already past its
                # `is not None` check never meets a None (Thermos review).
                self.self_box_cm = None
        if retrace is not None:
            retrace.set_outline(outline)          # 3.311: the covered floor's outline
        self._bg = (body, geometry)               # one write: no half-set pair (review)

    @property
    def body(self):
        """Y8 (3.278): the `robot.body.BodyDescription` this controller
        judges by: its robot's `describe()`, asked once, on first use, and
        kept (a body does not change while its server runs). A failure (the
        brain's `RemoteRobot` cannot reach `GET /body`) raises and is asked
        again next time: the geometry is never guessed. A duck-typed double
        with no `describe()` is the simulated Rover (`description_of`)."""
        bg = getattr(self, "_bg", None)
        if bg is None:
            self._set_body(description_of(getattr(self, "robot", None)))
            bg = self._bg
        return bg[0]

    @property
    def geometry(self) -> Geometry:
        """The numbers `body` gives this module (`Geometry`)."""
        bg = getattr(self, "_bg", None)
        if bg is None:
            self.body
            bg = self._bg
        return bg[1]

    def required_clearance_cm(self, v_m_s: Optional[float], creep: bool = False,
                              tight: bool = False) -> float:
        """The clearance a straight move at `v_m_s` must keep (3.44). `creep`
        says it was ASKED that slowly; a move only slowed to it keeps the
        full bar. Unknown speed: the full bar. `tight` (3.430): the lidar's
        line in a tight spot that earned it, by `robot.tight_spot.BANDS`; it is
        never over the open one, nor under the stopping distance."""
        if tight and v_m_s is not None and not (creep and abs(v_m_s) <= CREEP_M_S):
            from robot.tight_spot import BANDS, SPEED_EPS
            for cap, line in reversed(BANDS):
                if abs(v_m_s) <= cap + SPEED_EPS:
                    return max(min(line, float(self.min_distance_cm)),
                               round(stop_distance_cm(v_m_s), 1))
        if v_m_s is None:
            return float(self.min_distance_cm)
        if creep and abs(v_m_s) <= CREEP_M_S:
            return CREEP_MARGIN_CM
        return max(float(self.min_distance_cm), round(stop_distance_cm(v_m_s), 1))

    def _to_bumper(self, distance_cm: float) -> float:
        """A sensor-frame range as clearance ahead of the bumper.

        Clamped at zero: a negative clearance means the obstacle is already
        inside the chassis outline, and `0.0` is the reading that always
        vetoes. Rounded because the subtraction otherwise turns the sim's
        exact multiples of 30 into binary noise in the log line.
        """
        return round(max(0.0, distance_cm - self.sensor_to_bumper_cm), 6)

    def path_clearance(self, grid: Optional[dict] = None, scan: Optional[dict] = None
                       ) -> Tuple[Optional[float], str]:
        """How much room the next forward move has, and where that came
        from -- phase M3.

        Returns `(centimetres, source)`. **`None` centimetres does not mean
        "unknown"**; it means the sensor reports nothing within range along
        the path, which is a fact about the room and never a veto. The
        cases it cannot answer at all resolve to the scalar instead, so
        there is no third meaning to get wrong.

        **Centimetres are measured from the bumper, not from the sensor**
        -- `SENSOR_TO_BUMPER_CM` is subtracted from every real range (see
        that constant for why, and why it is 0.0 today). `None` is left
        alone: there is no distance to a thing that is not there.

        Three outcomes, in the order they are tried:

        1. **`depth_grid`** -- at least one path zone returned a real
           range. The clearance is the nearest of them. Side zones are
           informational and are not compared: in a 30cm corridor the
           outermost rays of a 60-degree cone read the walls beside the
           robot at ~18cm, and a veto that read those would refuse every
           move down every corridor.
        2. **`depth_grid_no_target`** -- every path zone answered, and
           none of them found anything within range. Clearance is `None`
           and the move proceeds.
        2b. **`depth_grid_facing_away`** -- the grid is panned off the path
           (3.18 part 2), so it has no opinion about the way ahead.
           Clearance is `None` here, and `forward_clearance()` refuses a
           FORWARD when nothing else -- the scan -- can see the path either.
        2c. **`scan_path`** / **`scan_path_no_target`** -- the grid cannot
           see the path but a lidar scan is usable (3.42): its beams within
           the cone ahead, minus the lidar's distance to the front bumper,
           the forward twin of `rear_clearance()`.
        3. **`distance_sensor`** -- there is no grid (or every path zone
           was unusable) and no usable scan. Falls back to `get_distance()`, which is exactly
           the pre-M3 veto: the scalar keeps its `0.0`-on-dropout collapse
           and so a fully blind grid still fails toward stop.

        **A failed zone never enters the comparison in either direction**,
        which is the rule this phase exists for. Reading `ZONE_UNUSABLE`
        as a distance would stop the robot constantly (`sim/sensors.py`
        would have handed it `0.0`); reading it as clear would drive
        through whatever the sensor could not see. It is dropped, and if
        that leaves nothing, case 3 answers.
        """
        # Duck-typed rather than an isinstance check: the safety layer is
        # handed test doubles and wrappers as well as real backends, and a
        # robot with no depth sensor at all is the normal case, not an
        # error.
        get_grid = getattr(self.robot, "get_depth_grid", None)
        if grid is None and get_grid is not None:
            grid = get_grid()
        if grid is not None:
            zones = grid.get("zones") or []
            indices = path_zone_indices(int(grid.get("rows", 1)),
                                        int(grid.get("cols", 0)),
                                        grid.get("fov_deg"), grid.get("pan_deg"),
                                        self.geometry.path_half_angle_deg)
            if not indices and zones and grid.get("pan_deg"):
                # Pointed off the path (3.18 part 2). NOT the scalar: on
                # every backend here it looks where the camera looks too.
                return None, "depth_grid_facing_away"
            path = [zones[i] for i in indices if i < len(zones)]
            measured = [
                z["distance_cm"] for z in path
                if z.get("status") == ZONE_RANGE and z.get("distance_cm") is not None
            ]
            if measured:
                return self._to_bumper(min(measured)), "depth_grid"
            if path and not all(z.get("status") == ZONE_UNUSABLE for z in path):
                return None, "depth_grid_no_target"

        # 2c (3.42). The grid cannot see the path, but the lidar can: its
        # beams within the cone ahead, as `rear_clearance()` reads astern.
        # Without this a lidar-only car (the Rover until its depth camera
        # has a driver) fell to the scalar, which HardwareRobot answers
        # 0.0 with no sensor -- FORWARD refused forever.
        scan = self._scan() if scan is None else scan
        if scan and scan.get("usable"):
            a0, inc = scan["angle_min_deg"], scan["angle_increment_deg"]
            geom = self.geometry
            ahead = [r for i, r in enumerate(scan["ranges_m"])
                     if r is not None
                     and abs((a0 + i * inc + 180.0) % 360.0 - 180.0) <= geom.path_half_angle_deg]
            if not ahead:
                return None, "scan_path_no_target"
            return max(0.0, round(min(ahead) * 100.0 - geom.lidar_to_front_bumper_cm, 1)), "scan_path"

        return self._to_bumper(self.robot.get_distance()), "distance_sensor"

    def rear_clearance(self, scan: Optional[dict] = None) -> Tuple[Optional[float], str]:
        """How much room is behind the robot, from the lidar's rear beams --
        phase R2b, by the user's decision.

        The beams within the same half-angle as the forward path cone
        (`Geometry.path_half_angle_deg`) either side of dead astern, nearest
        return, minus `Geometry.lidar_to_rear_bumper_cm`. A beam with no return is clear. A
        backend with no usable scan answers `(None, "no_rear_sensor")`;
        `reverse_clearance()` then refuses the reverse if the body has
        wheels to move (2026-10-02) and lets it through if it has none. With
        a lidar fitted, this is what stands between a reverse and whatever
        is behind.
        """
        scan = self._scan() if scan is None else scan
        if not scan or not scan.get("usable"):
            return None, "no_rear_sensor"
        a0, inc = scan["angle_min_deg"], scan["angle_increment_deg"]
        geom = self.geometry
        rear = []
        for i, r in enumerate(scan["ranges_m"]):
            if r is None:
                continue
            angle = (a0 + i * inc + 180.0) % 360.0 - 180.0   # -180..180, 0 ahead
            if 180.0 - abs(angle) <= geom.path_half_angle_deg:
                rear.append(r)
        if not rear:
            return None, "scan_rear_no_target"
        return max(0.0, round(min(rear) * 100.0 - geom.lidar_to_rear_bumper_cm, 1)), "scan_rear"

    def _scan(self) -> Optional[dict]:
        """One scan for one decision, looking only as far as safety needs.
        None for a robot with no scan at all (a test double, a wrapper)."""
        get_scan = getattr(self.robot, "get_scan", None)
        if get_scan is None:
            return None
        # 3.44: the hint covers the largest clearance any speed can require.
        # The simulator reports beams past the hint as None ("nothing there");
        # a real lidar ignores it -- so a hint shorter than the bar would make
        # the SIMULATOR blind where the car can see (the 2026-10-07 handoff).
        return get_scan(max_range_m=max(SAFETY_SCAN_RANGE_M, self.scan_hint_m()))

    def scan_hint_m(self) -> float:
        """How far the safety scan must look: half the chassis plus 1.5x
        the clearance the fastest straight move needs."""
        geom = self.geometry
        need = self.required_clearance_cm(geom.max_v_m_s)
        hint = geom.length_m / 2 + 1.5 * need / 100.0
        if self.tight is not None:                # 3.430: a tight spot is judged farther out
            from robot.tight_spot import SCAN_M
            return max(hint, SCAN_M)
        return hint

    def footprint_clearance(self, direction: int = 1, scan: Optional[dict] = None,
                            mask_self_box: bool = False
                            ) -> Tuple[Optional[float], str]:
        """Room in the corridor the chassis sweeps -- 3.18.

        `direction` +1 is forward, -1 is astern. Every scan return is put in
        the body frame (`scan_points_cm()`: the lidar sits the body's
        `lidar.x_m` ahead of `base_link`, 3.27); a return counts if it lies within
        half the chassis width plus `CORRIDOR_SIDE_MARGIN_CM` of the
        centre-line AND beyond the leading edge in the direction of travel.
        The clearance is its distance past that edge -- how far the chassis
        can move before the leading edge reaches it, the same meaning the
        cone's number has. A return INSIDE the outline's width and within
        its length (the body is already on it) reads 0.0.

        `(None, "no_scan")` for a backend with no usable scan: the cone and
        the scalar still answer, exactly as before 3.18. `(None,
        "scan_footprint_no_target")` when the corridor is empty.
        """
        scan = self._scan() if scan is None else scan
        if not scan or not scan.get("usable"):
            return None, "no_scan"
        # 3.141.E: `_corridor_room()` over every return at once. Its steps
        # are a product, differences and comparisons -- the same IEEE
        # operations in numpy as in Python, so the same numbers.
        geom = self.geometry
        xs, ys = _ScanPoints.of(scan, geom.lidar_x_m)
        if (direction > 0 or mask_self_box) and self.self_box_cm is not None:
            # 3.218: the robot's own mast is behind the lidar and moves with
            # the body; it is never in a forward corridor. 3.224: astern too
            # when retracing, so a return the lidar DOES see behind or
            # beside the body still binds, and the mast itself does not.
            outside = ~self._in_self_box(xs, ys)
            xs, ys = xs[outside], ys[outside]
        if not len(xs):
            return None, "scan_footprint_no_target"
        best = float(_corridor_rooms(direction * xs, np.abs(ys), geom).min())
        if best == math.inf:
            return None, "scan_footprint_no_target"
        return round(best, 1), "scan_footprint"

    def _in_self_box(self, xs, ys):
        x0, x1, y0, y1 = self.self_box_cm
        return (xs >= x0) & (xs <= x1) & (ys >= y0) & (ys <= y1)

    def pivot_scale(self, omega_rad_s: float, scan: Optional[dict] = None
                    ) -> Tuple[float, Optional[str]]:
        """How much of a turn at `omega_rad_s` may go ahead -- 3.19.

        `(1.0, None)` when all of it may. Otherwise the largest fraction
        (to 1/64) whose look-ahead keeps every closing return outside
        `PIVOT_MARGIN_CM`, and the reason; `0.0` stops the turn. Scaling
        rather than zeroing lets a turn slow into the margin: zeroing it
        stopped robots a whole control period (~3 degrees at 1 rad/s)
        short of where they could safely have turned.

        3.141: the search's passes share one `_PivotRows`: the wheel loop
        vets on its event loop, and redoing the scan's points in every pass
        cost a turn beside furniture ~22 ms on the board. So the turn the
        scan has missed (`_turn_since_scan()`) is read once for the whole
        search; each pass read it again before, and on a live body the
        reading can move between passes. For a given reading the answer is
        the per-pass loop's exactly.
        """
        scan = self._scan() if scan is None else scan
        rows = (_PivotRows(scan, self._turn_since_scan(), self.geometry)
                if omega_rad_s != 0 and scan and scan.get("usable") else None)
        why = self.pivot_blocked(omega_rad_s, scan, _rows=rows)
        if why is None:
            return 1.0, None
        if rows is None:
            # 3.274: refused blind (an expected scan is unusable). No
            # fraction of a turn nobody can see is vetted: nothing to search.
            return 0.0, why
        lo, hi = 0.0, 1.0
        for _ in range(6):
            mid = (lo + hi) / 2
            if self.pivot_blocked(omega_rad_s * mid, scan, exact=True, _rows=rows) is None:
                lo = mid
            else:
                hi = mid
        # The asked turn's reason, from the same rows: the pass after the
        # search asked exactly it again.
        return lo, why

    def pivot_blocked(self, omega_rad_s: float, scan: Optional[dict] = None,
                      exact: bool = False, _rows: Optional["_PivotRows"] = None) -> Optional[str]:
        """Why a turn at `omega_rad_s` (CCW positive, REP-103) must be
        refused, or None -- 3.19. `exact` drops the minimum look-ahead,
        for `pivot_scale()`'s search over slower turns.

        Every scan return is put in the body frame (x ahead, y left) and its
        distance to the chassis rectangle compared now and after the turn
        the next vet could not see. Refused only if that distance ends under
        `PIVOT_MARGIN_CM` AND shrinks.

        **No usable scan** (3.274, Y1C): refused, `turn {side} clamped:
        scan_unusable`, when the body `scan_expected()` -- it carries a
        lidar, so the sensor is out, and the scan is the only one that sees
        the ring a pivot sweeps (3.271: 518 of 600 pivots touched with the
        scan dropped mid-turn). Turning away is refused too: what it turns
        away from is the last scan, and the house may have moved since. A
        body that expects none (a phone, a replay) keeps the pre-3.19 rule:
        never refused.

        `_rows` is `pivot_scale()`'s `_PivotRows` of this same scan (3.141):
        the returns, aged and filtered once for the whole search. Rows built
        from another scan object are not used: this scan's are built. Rows
        live for one `pivot_scale()` call only (a new call builds new rows,
        so a scan changed in place between calls is read afresh).
        """
        if omega_rad_s == 0:
            return None
        scan = self._scan() if scan is None else scan
        if not scan or not scan.get("usable"):
            if not scan_expected_of(self.robot):
                return None
            side = "left" if omega_rad_s > 0 else "right"
            return f"turn {side} clamped: scan_unusable"
        rows = (_rows if _rows is not None and _rows.scan is scan
                else _PivotRows(scan, self._turn_since_scan(), self.geometry))
        d = omega_rad_s * PIVOT_LOOKAHEAD_S
        if not exact and abs(d) < math.radians(PIVOT_MIN_LOOKAHEAD_DEG):
            d = math.copysign(math.radians(PIVOT_MIN_LOOKAHEAD_DEG), d)
        after = rows.first_blocking(math.cos(-d), math.sin(-d))   # the world turns the other way
        if after is None:
            return None
        side = "left" if omega_rad_s > 0 else "right"
        missed = rows.missed
        return (f"turn {side} clamped: a corner would come within "
                f"{after:.1f}cm < {PIVOT_MARGIN_CM}cm (scan_footprint"
                + (f", aged {math.degrees(missed):.1f} deg)" if missed else ")"))

    def _turn_since_scan(self) -> float:
        """Radians the body has turned (CCW positive, REP-103) since the scan
        was taken: the measured yaw rate times `sensor_age_s()` -- the
        rotational twin of `_aged()` (3.42). 0.0 for a backend whose readings
        have no age (every in-process one) or a body that is not turning.

        A body that knows its own heading history (`turn_since_scan()`:
        `HardwareRobot` with a lidar, from its encoders) answers that
        directly, and its answer is used. Rate x age is the fallback: it
        undercounts right after a turn slows, which is exactly when the
        guard has started clamping."""
        turn_of = getattr(self.robot, "turn_since_scan", None)
        if callable(turn_of):
            turned = turn_of()
            if turned is not None:
                return turned
        age_of = getattr(self.robot, "sensor_age_s", None)
        if age_of is None:
            return 0.0
        age = age_of()
        if not age:
            return 0.0
        try:
            w = self.robot.get_wheel_state()
        except Exception:  # noqa: BLE001 -- no rate to age by
            return 0.0
        if not w.get("usable"):
            return 0.0
        yaw = ((w["right"]["velocity_rad_s"] - w["left"]["velocity_rad_s"])
               * w["wheel_radius_m"] / w["track_width_m"])
        return yaw * age

    @staticmethod
    def _nearer(*readings) -> Tuple[Optional[float], str]:
        """The reading that binds: the least centimetres among those that
        found something. All clear -> the first one's (clear) answer."""
        found = [r for r in readings if r[0] is not None]
        return min(found, key=lambda r: r[0]) if found else readings[0]

    def floor_clearance(self, grid: Optional[dict] = None) -> Tuple[Optional[float], str]:
        """Room ahead of anything BELOW the lidar's plane -- 3.74 part B.

        The depth camera's floor band (`grid["floor"]`, a block of its own:
        body-fixed, its own field and minimum range; fields in
        `RobotInterface.get_depth_grid()`) sees a sock, a cable or a shoe
        the scan passes over. Each zone that returned a range is a point in
        the body frame: `distance_cm` from the band's origin (`origin_x_cm`
        ahead of `base_link`, the lens) along the zone's `bearing_deg` when
        it publishes one, else the zone's centre. It is judged exactly as
        `footprint_clearance()` judges a scan return: ahead of the front
        edge and within half the width plus `CORRIDOR_SIDE_MARGIN_CM`, the
        room is its distance past the edge; beside the body, only inside
        the outline's own width (0.0); anything else never stops a straight
        move. Forward only: the band does not see the sides of a pivot, or
        astern.

        **Inside its minimum range it is blind**, and nothing is carried
        across it: a creep (3 cm bar, 3.44) after the band stopped the robot
        can drive a sock into that range and on into it. Before 3.74 nothing
        saw the sock at all; a hold carried by the wheels was built and
        removed after review (one hold per controller, three controllers,
        and a race with `/depth`). PLAN 3.74 records the gap.

        M3's rule holds: an unusable zone -- a dropout, or a thing inside
        the stereo's minimum range -- never enters the comparison.
        `(None, "no_floor_band")` for a backend without a band (a real body
        without a depth driver, 3.222); `(None, "floor_band_no_target")` when the corridor is
        clear; `(None, "floor_band_unusable")` when no zone could be read
        (3.76 K1: blind is not clear) or the band itself cannot be."""
        if grid is None:
            get_grid = getattr(self.robot, "get_depth_grid", None)
            grid = get_grid() if get_grid is not None else None
        band = (grid or {}).get("floor")
        if band is not None and not isinstance(band, dict):
            return None, "floor_band_unusable"      # 3.76 K1: never an exception
        try:
            fov = float(band["fov_deg"]) if band else 0.0
        except (TypeError, ValueError, KeyError, OverflowError):
            fov = 0.0
        if not band or not band.get("zones") or not fov > 0:
            return None, "no_floor_band"
        # 3.76 K1: a band this cannot read is unusable, never an exception --
        # one raised out of forward_clearance() made every FORWARD a 400 and
        # skipped the wheel loop's re-vet, so a standing command ran on. Its
        # zones' centres need its own `cols`, so a band that lost a zone is
        # unusable too. As M3: an unusable band (or zone) never compares,
        # and the cone and the corridor go on vetting.
        zones = band["zones"]
        try:
            pan = float(band.get("pan_deg") or 0.0)
            origin = float(band.get("origin_x_cm") or 0.0)
            cols = band.get("cols")
            if not (math.isfinite(pan) and math.isfinite(origin) and isinstance(zones, list)):
                return None, "floor_band_unusable"      # a NaN origin read as clear
            if cols is not None and int(cols) != len(zones):
                return None, "floor_band_unusable"
        except (TypeError, ValueError, OverflowError):
            return None, "floor_band_unusable"
        best, seen = None, False
        # 3.252.H: with the hold on, a zone nearer than BAND_HOLD_NEAR_CM in
        # the corridor waits for the hold's answer; every other zone binds
        # as before.
        hold = getattr(self, "_band_hold", None)
        defer = getattr(self, "_band_defer", False)
        cands = []
        for col, (zone, centre) in enumerate(zip(zones, _zone_bearings_deg(len(zones), fov))):
            if not isinstance(zone, dict):
                continue
            status = zone.get("status")
            if status == ZONE_NO_TARGET and abs(centre + pan) <= self.geometry.path_half_angle_deg:
                # Nothing in range straight ahead: seen, and clear. Open floor
                # only to the sides says nothing about the corridor (round 3).
                seen = True
                continue
            if status != ZONE_RANGE or zone.get("distance_cm") is None:
                continue
            try:
                bearing = zone.get("bearing_deg")
                b = math.radians((centre if bearing is None else float(bearing)) + pan)
                d = float(zone["distance_cm"])
            except (TypeError, ValueError, OverflowError):
                continue                     # unreadable: as unusable (M3)
            if not (math.isfinite(b) and math.isfinite(d)):
                continue
            seen = True
            room = _corridor_room(origin + d * math.cos(b), abs(d * math.sin(b)), self.geometry)
            if room is not None and (defer or hold is not None) and d < BAND_HOLD_NEAR_CM:
                cands.append((col, d, math.degrees(b), room))
            elif room is not None:
                best = room if best is None else min(best, room)
        if hold is not None or defer:
            # 3.252.H: a passed zone (or, in a controller that defers, every
            # such zone) binds at the band's blind edge along its bearing plus
            # the creep margin, never at nothing: a real thing taken for a
            # phantom is next seen there, going unusable, and the robot must
            # stop inside that (Thermos). A recently passed column that went
            # unusable binds at the edge itself.
            centres = _zone_bearings_deg(len(zones), fov)
            try:
                min_cm = float(band["min_range_cm"])     # missing: no edge known (bug pass)
                max_cm = float(band.get("max_range_cm") or math.inf)
                if not (math.isfinite(min_cm) and min_cm >= 0.0):
                    raise ValueError(min_cm)
            except (KeyError, TypeError, ValueError, OverflowError):
                min_cm, max_cm = None, None

            def edge(bdeg: float) -> Optional[float]:
                if min_cm is None:
                    return None              # no edge known: a zone binds at its own reading
                r = math.radians(bdeg)
                return _corridor_room(origin + min_cm * math.cos(r), abs(min_cm * math.sin(r)),
                                      self.geometry)
            passed, blind = frozenset(cands and [c[0] for c in cands]) if defer else frozenset(), frozenset()
            if hold is not None and min_cm is not None:     # no edge known: nothing passes
                try:
                    passed = hold.judge(self.robot, (len(zones), fov, pan, origin, min_cm, max_cm),
                                        zones, [c[:3] for c in cands],
                                        self.geometry.lidar_x_m * 100.0)
                    blind = hold.went_blind(self.robot, zones)
                except Exception:  # noqa: BLE001 -- the hold only passes: failing, it passes nothing
                    logger.exception("band hold failed")
                    passed = frozenset()
            for col, _d, bdeg, room in cands:
                if col in passed:
                    e = edge(bdeg)
                    room = room if e is None else max(room, e + CREEP_MARGIN_CM)
                best = room if best is None else min(best, room)
            for col in blind:
                if not 0 <= col < len(centres):
                    continue
                e = edge(centres[col] + pan)
                if e is not None:
                    seen = True
                    best = e if best is None else min(best, e)
        if not seen:
            return None, "floor_band_unusable"      # blind, which is not clear (K1)
        if best is None:
            return None, "floor_band_no_target"
        return round(best, 1), "floor_band"

    def forward_clearance(self, grid: Optional[dict] = None) -> Tuple[Optional[float], str]:
        """What a FORWARD is vetted against: the cone (`path_clearance()`),
        the swept corridor (`footprint_clearance()`) and, since 3.74, the
        depth camera's floor band (`floor_clearance()`), in series,
        off ONE depth grid and ONE scan.

        **If neither the cone nor the scan can see the path, the answer is
        0.0** (3.18 part 2): a camera panned away and no scan means nothing
        observes the ground the move crosses, and unobserved must not read
        as clear -- M3's rule, one level up. The band does not lift that:
        it sees only the near floor.

        **A body that really moves and has no usable scan does not go
        forward either** (3.144, 3.135.B's FMEA row F9): `(0.0,
        "ahead_not_observed")` whatever the cone says, as
        `reverse_clearance()` refuses astern. With the lidar stopped and the
        camera ahead, the cone alone let the car drive 101-105 cm blind on
        the board: the cone cannot see the chassis' corners or what is
        under its view. So `path_not_observed` is now a body WITHOUT wheels'
        answer only (one whose FORWARD moves nothing, or a person)."""
        return self._forward_readings(grid)[0]

    def _forward_readings(self, grid: Optional[dict] = None) -> tuple:
        """`forward_clearance()`, and what 3.430 judges apart: `(answer, lidar,
        other, scan)`, the lidar's own reading and the rest's, aged alike. With
        the setting off, or nothing to judge, the last three are None."""
        self._retrace_sample()
        if grid is None:
            get_grid = getattr(self.robot, "get_depth_grid", None)
            grid = get_grid() if get_grid is not None else None
        scan = self._scan()
        if self._blind(scan):
            return (0.0, "ahead_not_observed"), None, None, None
        cone, corridor = self.path_clearance(grid, scan), self.footprint_clearance(+1, scan)
        if cone[1] == "depth_grid_facing_away" and corridor[1] == "no_scan":
            return (0.0, "path_not_observed"), None, None, None
        # The stairs reading is not aged: its position is already carried to
        # now by the wheels (review: aging it again stopped it early).
        floor, drop = self.floor_clearance(grid), self.drop_clearance(+1, grid)
        stairs = self.stairs_clearance(+1)
        answer = self._nearer(self._aged(self._nearer(cone, corridor, floor, drop), +1), stairs)
        if self.tight is None or not (scan and scan.get("usable")):
            return answer, None, None, None
        lidar, other = [corridor], [drop]
        if floor[0] is not None and (corridor[0] is None
                                     or floor[0] < corridor[0] - TIGHT_DEPTH_SLACK_CM):
            other.append(floor)     # a low thing; a wall reads on the band too
        elif self._band_blind_alone(grid, scan):
            other.append((0.0, "floor_band_blind"))
        if cone[1].startswith("scan_path"):
            lidar.append(cone)
        elif cone[0] is None or (corridor[0] is not None
                                 and cone[0] >= corridor[0] - TIGHT_DEPTH_SLACK_CM):
            pass                    # the camera sees nothing the lidar does not
        else:
            other.append(cone)      # nearer than the lidar's: a thing it cannot see
        return (answer, self._aged(self._nearer(*lidar), +1),
                self._nearer(self._aged(self._nearer(*other), +1), stairs), scan)

    def reverse_clearance(self) -> Tuple[Optional[float], str]:
        """What a reverse is vetted against: the rear cone and the swept
        corridor astern, in series, off one scan.

        **If nothing can see astern and the body really moves, the answer is
        0.0** (decided by the user 2026-10-02, docs-review/SPEC-REVIEW.md
        finding 3): FORWARD's rule from 3.18 part 2, applied to backing up.
        "Really moves" means its wheel encoders report -- the real car
        before its lidar driver lands, which until now reversed blind. A
        body with no wheels to read (a phone walk, a replay, a test double)
        keeps the old answer, `(None, "no_rear_sensor")`: its REVERSE moves
        nothing, or moves a person who can see. Turns were allowed blind until
        3.274; on a body that expects a scan they are now refused too
        (`pivot_blocked()`)."""
        scan = self._scan()
        if self._blind(scan):
            return 0.0, "astern_not_observed"
        if self.self_box_cm is not None:
            # 3.218: the body's own mast hides what is behind it, in every
            # scan, whether or not this one caught a return off it (review:
            # a revolution that missed the mast read the shadow as clear).
            # Refused as what it is, not as an obstacle at a distance --
            # unless the body just drove over the ground behind it (3.224):
            # then that track's length is the room, a wall at its end.
            room = self._retrace_room()
            if room <= 0.0:
                return 0.0, "astern_occluded"
            # What the lidar does see astern still binds (review): the
            # corridor astern with the mast's own returns masked. The track
            # has no sensor age, so the room is not aged; the corridor is.
            corridor = self._aged(self.footprint_clearance(-1, scan, mask_self_box=True), -1)
            near, source = self._nearer((room, "retrace"), corridor, self.drop_clearance(-1),
                                        self.stairs_clearance(-1))
            # Tagged whichever is nearer: the move is a retrace into the
            # unseen rear either way, and the speed cap keys on the tag.
            return near, source if source == "retrace" else f"{source} (retrace)"
        return self._rear_readings(scan)[0]

    def _band_blind_alone(self, grid: Optional[dict], scan: dict) -> bool:
        """3.430: whether a floor-band zone in the corridor is blind and the
        lidar does not say why. A thing inside the band's minimum range blinds
        its zone: a wall, which the lidar shows on that bearing, or a low thing,
        which nothing shows. No band at all (no depth driver): False, as today's
        vet. A band that cannot be read: True."""
        band = (grid or {}).get("floor")
        if not band:
            return False
        try:
            fov = float(band["fov_deg"])
            pan, origin = float(band.get("pan_deg") or 0.0), float(band.get("origin_x_cm") or 0.0)
            near = float(band["min_range_cm"])
            zones = band["zones"]
            bearings = np.array([b + pan for b in _zone_bearings_deg(len(zones), fov)])
            blind = np.array([not isinstance(z, dict) or z.get("status") == ZONE_UNUSABLE
                              for z in zones], dtype=bool)
            if not np.isfinite([fov, pan, origin, near]).all():
                return True
        except (KeyError, TypeError, ValueError, OverflowError):
            return True
        half = self.geometry.half_wid_cm + CORRIDOR_SIDE_MARGIN_CM
        blind &= np.abs(near * np.sin(np.radians(bearings))) <= half
        if not blind.any():
            return False
        xs, ys = _ScanPoints.of(scan, self.geometry.lidar_x_m)
        dx = xs - origin
        close = np.hypot(dx, ys) <= near + TIGHT_DEPTH_SLACK_CM
        if not close.any():
            return True
        seen = np.degrees(np.arctan2(ys[close], dx[close]))
        off = np.abs(bearings[blind][:, None] - seen[None, :]).min(axis=1)
        return bool((off > TIGHT_BLIND_DEG).any())

    def _rear_readings(self, scan: Optional[dict]) -> tuple:
        """`_forward_readings()` astern, for a body whose lidar sees there."""
        rear, corridor = self.rear_clearance(scan), self.footprint_clearance(-1, scan)
        drop, stairs = self.drop_clearance(-1), self.stairs_clearance(-1)
        answer = self._nearer(self._aged(self._nearer(rear, corridor, drop), -1), stairs)
        if self.tight is None or not (scan and scan.get("usable")):
            return answer, None, None, None
        return (answer, self._aged(self._nearer(rear, corridor), -1),
                self._nearer(self._aged(drop, -1), stairs), scan)

    # ---- the margin follows the room (3.430) ----

    def _tight_reads(self, direction: int) -> bool:
        """Whether 3.430 judges a move that way: the setting on, and never
        astern of a body whose own mast hides it (3.218)."""
        return self.tight is not None and (direction > 0 or self.self_box_cm is None)

    def _tight_judge(self, direction: int, v_m_s: float, bar_v_m_s: float) -> tuple:
        """One vet of a straight move at |v| `v_m_s`, asked at `bar_v_m_s`:
        `(speed, room_cm, reason)`. `speed` is the most it may go now, `room_cm`
        what is left before the line that holds it (None: nothing in the way),
        `reason` the refusal's words. Tight and earned: the lidar is held to the
        slowed speed's line, everything else to the open one. Else: slowed while
        tight or just out of it, at the line of the asked speed. `tight.note()`
        is the caller's."""
        from robot.tight_spot import BANDS
        if direction > 0:
            answer, lidar, other, scan = self._forward_readings()
        else:
            scan = self._scan()
            blind = self._blind(scan)
            answer, lidar, other, scan = (((0.0, "astern_not_observed"), None, None, None)
                                          if blind else self._rear_readings(scan))
        way, v = "forward" if direction > 0 else "reverse", abs(v_m_s)
        self.tight.used = False
        if scan is None:
            self.tight.lost()
        else:
            xs, ys = _ScanPoints.of(scan, self.geometry.lidar_x_m)
            if self.self_box_cm is not None:
                outside = ~self._in_self_box(xs, ys)
                xs, ys = xs[outside], ys[outside]
            tight = self.tight.read(self.robot.get_wheel_state(), xs, ys, self.geometry,
                                    direction, lidar[0])
            if tight:
                blocker = self._blocker(xs, ys, direction) if lidar[0] is not None else None
                open_line = self.required_clearance_cm(BANDS[0][0])
                for i, (cap, _line) in enumerate(BANDS):
                    if not self.tight.earned(cap, blocker):
                        continue
                    self.tight.used = True
                    slowed = min(v, cap)
                    line = self.required_clearance_cm(cap, tight=True)
                    rooms = [(r[0] - need, r, need) for r, need in ((lidar, line), (other, open_line))
                             if r[0] is not None]
                    if not rooms:
                        return slowed, None, None
                    room, (cm, source), need = min(rooms, key=lambda x: x[0])
                    if room > 0:
                        if i + 1 < len(BANDS) and room < TIGHT_STEP_DOWN_CM:
                            slowed = min(slowed, BANDS[i + 1][0])
                        return slowed, room, None
                    if cap == BANDS[-1][0]:
                        return slowed, room, f"{way} clamped: {cm}cm <= {need:g}cm ({source}, tight)"
        if self.tight.slow():
            v = min(v, BANDS[0][0])
        clearance, source = answer
        if clearance is None:
            return v, None, None
        need = self.required_clearance_cm(bar_v_m_s)
        return v, clearance - need, f"{way} clamped: {clearance}cm <= {need:g}cm ({source})"

    def _tight_verb(self, direction: int) -> bool:
        """Whether a verb that way is 3.430's: a creep keeps its own 3 cm."""
        return self._tight_reads(direction) and not self._creep_asked

    def _blocker(self, xs, ys, direction: int) -> Optional[Tuple[float, float]]:
        """The return the swept corridor that way ends at, body frame, cm."""
        rooms = _corridor_rooms(direction * xs, np.abs(ys), self.geometry)
        i = int(np.argmin(rooms))
        return (float(xs[i]), float(ys[i])) if rooms[i] != math.inf else None

    def _tight_wait(self, direction: int) -> Optional[float]:
        """At rest, up to EARN_S and a little: the fastest band speed a verb may
        go on at that way, or None when the way stays shut."""
        from robot.tight_spot import BANDS, EARN_S
        end = self.tight.clock() + EARN_S + 3 * VERB_PERIOD_S
        while True:
            with self.tight.lock:
                speed, room, _why = self._tight_judge(direction, BANDS[0][0], BANDS[0][0])
                tight = self.tight.tight
                self.tight.note(0.0)
            if not tight:
                return None         # an open room: the asked line stands
            if room is None or room > VERB_MIN_MOVE_M * 100.0:
                return speed
            if self.tight.clock() >= end or self._request_spare_s() <= 0:
                return None
            self.settle_sleep(VERB_PERIOD_S)

    def _run_tight_verb(self, plan: dict, forward: bool) -> dict:
        """3.430: a straight verb with the setting on: `carry_out_verb()` in
        parts, each at one wheel speed, slower where the spot asks for it and
        never faster again. The parts share one verb's time."""
        way = 1 if forward else -1
        radius = float(self.robot.get_wheel_state().get("wheel_radius_m") or 0.0)
        full = abs(plan["left_rad_s"] + plan["right_rad_s"]) / 2.0 * radius
        if full <= 0:
            return carry_out_verb(self.robot, plan, lambda amount: (amount, None))
        asked = max(full, abs(self._asked_v_m_s or 0.0))
        rate, total, slower, waits = full, 0.0, [None], 0
        stops0 = verb_stop_baseline(self.robot)

        def limit(amount: float):
            tilt = self.tilt_refusal("FORWARD" if forward else "REVERSE")
            if tilt:
                return 0.0, tilt
            with self.tight.lock:
                speed, room, why = self._tight_judge(way, rate, asked if rate == full else rate)
                if speed < rate - 1e-9:
                    slower[0] = speed
                    self.tight.note(rate)
                    return 0.0, "a tight spot: slower"
                left = amount if room is None else max(0.0, room / 100.0)
                self.tight.note(rate if left > 0 else 0.0)
                return left, why

        ends = REQUEST_DEADLINE.get()
        last = time.monotonic() + VERB_MAX_S
        token = REQUEST_DEADLINE.set(last if ends is None else min(ends, last))
        try:
            while True:
                k = rate / full
                slower[0] = None
                out = carry_out_verb(self.robot, dict(
                    plan, left_rad_s=plan["left_rad_s"] * k, right_rad_s=plan["right_rad_s"] * k,
                    target=plan["target"] - total), limit)
                total += out["done"]
                if (out["ended"] != "clamped" or plan["target"] - total <= VERB_MIN_MOVE_M
                        or getattr(self.robot, "stop_count", 0) != stops0):
                    break
                if slower[0] is not None:
                    rate = slower[0]
                    continue
                # At a line. A slower band may go on, once it is earned.
                if waits >= 2 or not self.tight.tight or self.tilt_refusal(
                        "FORWARD" if forward else "REVERSE"):
                    break
                waits += 1
                speed = self._tight_wait(way)
                if speed is None:
                    break
                rate = min(rate, speed)
        finally:
            REQUEST_DEADLINE.reset(token)
        return dict(out, done=total)

    def _retrace_sample(self) -> None:
        """3.224: one sample of the body's track (signed wheel travel and
        heading), with a self box only. Unusable wheels or odometry drop
        the track: an unknown motion cannot be retraced."""
        if self._retrace is None:
            return
        # One sample at a time (Thermos review): the wheel loop and a verb's
        # thread both sample now, and a reading taken first but applied
        # second would read as a step backwards.
        with self._sample_lock:
            self._retrace_sample_locked()

    def _retrace_sample_locked(self) -> None:
        # Duck-typed bodies (test doubles) may lack either: unusable, as the
        # interface's defaults answer. Any failure to read them (a remote
        # body's lost request, a malformed reading) is an unknown motion:
        # the track is dropped, and the clearance that asked goes on as it
        # did before 3.224 (review: it must never raise from here).
        travel = heading = None
        try:
            get_wheels = getattr(self.robot, "get_wheel_state", None)
            get_odo = getattr(self.robot, "get_odometry", None)
            wheels = (get_wheels() if get_wheels is not None else None) or {}
            odo = (get_odo() if get_odo is not None else None) or {}
            if wheels.get("usable") and wheels.get("left") and wheels.get("right"):
                travel = ((float(wheels["left"]["position_rad"])
                           + float(wheels["right"]["position_rad"])) / 2.0
                          * float(wheels["wheel_radius_m"]))
            if odo.get("usable") and odo.get("heading_deg") is not None:
                heading = float(odo["heading_deg"])
        except Exception:
            travel = heading = None
        drops = self._retrace.drops
        self._retrace.update(time.monotonic(), travel, heading)
        if self._retrace.drops != drops:
            # 3.253: a silent drop empties the floor a REVERSE may use; say so.
            # 3.286: and whose track, and after how long a silence. A
            # controller whose body vets again behind it (the brain's, over
            # HTTP, sampled only per vet) is advisory: its drops are DEBUG.
            gap = self._retrace.last_gap_s
            log = (logger.debug if self.defer_astern_occluded and self.track_name == "local"
                   else logger.info)
            log("retrace track dropped: %s [%s%s]", self._retrace.last_drop[1],
                self.track_name, f", gap {gap:.2f} s" if gap is not None else "")

    def _retrace_room(self) -> float:
        """3.224: how far back the body may go on its own track, cm -- since
        3.248 the larger of that and the floor its outline covered
        (`RetraceTrack.covered_room_cm()`), so never less than 3.224's."""
        if self._retrace is None:
            return 0.0
        self._retrace_sample()
        now = time.monotonic()
        return max(self._retrace.room_cm(now), self._retrace.covered_room_cm(now))

    def _line_up_turn(self, need: float, gains: Tuple[float, ...] = ()) -> Optional[float]:
        """3.248 (design A): a turn in place, degrees clockwise (RIGHT
        positive) -- the middle of the nearest band of such turns
        (`RetraceTrack.line_up_deg()`) -- after which a straight reverse would have room
        above `need` plus a gain both on the floor the outline covered and in the
        corridor astern the lidar does see (its own mast masked); None if
        there is none within `LINE_UP_MAX_DEG`. Only with a track. The gain
        is `LINE_UP_GAIN_CM`; 3.256: then each of `gains` in turn (a leg's
        smaller `LEG_GAIN_CM`), the first that finds a turn answering."""
        if self._retrace is None:
            return None
        from robot.retrace import LINE_UP_GAIN_CM
        self._retrace_sample()
        scan = self._scan()
        if not scan or not scan.get("usable"):
            return None
        xs, ys = _ScanPoints.of(scan, self.geometry.lidar_x_m)
        if self.self_box_cm is not None:
            outside = ~self._in_self_box(xs, ys)
            xs, ys = xs[outside], ys[outside]
        rooms = {}

        def seen_room(turn_deg: float) -> float:
            # A clockwise turn by t carries a world-fixed point to R(+t) p in
            # the new body frame (x ahead, y left): ahead becomes left.
            if turn_deg not in rooms:
                if not len(xs):
                    rooms[turn_deg] = math.inf
                else:
                    t = math.radians(turn_deg)
                    c, s_ = math.cos(t), math.sin(t)
                    rx, ry = c * xs - s_ * ys, s_ * xs + c * ys
                    rooms[turn_deg] = float(_corridor_rooms(-rx, np.abs(ry), self.geometry).min())
            return rooms[turn_deg]

        for gain in (LINE_UP_GAIN_CM,) + tuple(g for g in gains if g < LINE_UP_GAIN_CM):
            want = need + gain
            turn = self._retrace.line_up_deg(time.monotonic(), want, on_cover=True,
                                             also=lambda t, w=want: seen_room(t) > w)
            if turn is not None:
                return turn
        return None

    def _heading_now(self) -> Optional[float]:
        try:
            odo = self.robot.get_odometry() or {}
        except Exception:  # noqa: BLE001 -- no heading: never still
            return None
        if not odo.get("usable") or odo.get("heading_deg") is None:
            return None
        return float(odo["heading_deg"])

    def _settle_after_line_up(self) -> Optional[float]:
        """3.253: wait, moving nothing, until the heading has been still for
        `LINE_UP_STILL_S` and the readings (`sensor_age_s()`) are younger than
        that stillness -- a scan cast wholly after the line-up turn -- for at
        most `LINE_UP_SETTLE_MAX_S`. Seconds waited; None for a body whose
        readings have no age (every in-process one: nothing to wait for)."""
        age_of = getattr(self.robot, "sensor_age_s", None)
        if not callable(age_of):
            return None
        from robot.interface import verb_stop_baseline
        clock, sleep = self.settle_clock, self.settle_sleep
        longest = min(LINE_UP_SETTLE_MAX_S, self._request_spare_s())     # 3.410
        stops0 = verb_stop_baseline(self.robot)     # the request's: an earlier stop ends it too
        t0 = clock()
        ever_heading = False
        still_since, h0 = t0, self._heading_now()
        while True:
            # The track is watched through the wait: a body still settling
            # after the turn, unsampled for over GAP_S, read as motion nobody
            # watched and wiped the track (the fake board, criterion 4).
            self._retrace_sample()
            now = clock()
            if getattr(self.robot, "stop_count", 0) != stops0:
                return now - t0             # a stop: the caller reads it (review)
            h = self._heading_now()
            ever_heading = ever_heading or h is not None
            # No heading: stillness is judged on the readings' age alone
            # (review: an unusable odometry reset it every poll).
            if h is not None and (h0 is None
                                  or abs((h - h0 + 180.0) % 360.0 - 180.0) > LINE_UP_STILL_DEG):
                still_since, h0 = now, h
            try:
                age = age_of()
            except Exception:  # noqa: BLE001 -- no age: not fresh
                age = None
            still = now - still_since
            if age is not None and still >= LINE_UP_STILL_S and age < still:
                return now - t0
            if now - t0 >= longest:
                logger.info("line-up: no reading cast after the turn within %.2g s "
                            "(age %s s, still %.2f s, heading %s); the REVERSE is judged on "
                            "what there is", max(0.0, longest),
                            None if age is None else round(age, 3), still,
                            "never usable" if not ever_heading else
                            ("unusable at the end" if h is None else "usable"))
                return now - t0
            sleep(LINE_UP_POLL_S)

    def _rear_diagnosis(self) -> str:
        """3.253: the track's state, appended to an unseen-rear REVERSE
        refusal so a run's log says why there was no room: poses, covered
        cells, the oldest cell's age, the best covered lane within
        `LINE_UP_MAX_DEG`, the readings' age, and the last drop."""
        if self._retrace is None:
            return ""
        try:
            now = time.monotonic()
            d = self._retrace.describe(now)
            lane, turn = self._retrace.best_lane(now)
            age_of = getattr(self.robot, "sensor_age_s", None)
            age = age_of() if callable(age_of) else None
        except Exception:  # noqa: BLE001 -- a diagnosis never fails the refusal
            logger.exception("rear diagnosis failed")
            return ""
        parts = [f"track {d['poses']} poses, {d['cells']} cells"
                 + (f" (oldest {d['oldest_s']:g}s)" if d["oldest_s"] is not None else ""),
                 f"best lane {lane:g}cm at {turn:+g}deg"]
        if age is not None:
            parts.append(f"scan {age * 1000:.0f}ms old")
        if d["last_drop"]:
            ago = d["last_drop_ago_s"]
            parts.append(f"last drop: {d['last_drop']}"
                         + (f" {ago:g}s ago" if ago is not None else ""))
        return " [" + "; ".join(parts) + "]"

    def _line_up_for_reverse(self, need: float, corrective: bool = False,
                             gains: Tuple[float, ...] = ()
                             ) -> Tuple[Optional[str], Optional[dict]]:
        """3.248: turn to `_line_up_turn()`'s heading with an ordinary turn
        verb, vetted as every turn is. Returns `(note, cut)`: `note` says
        what was done (None if no turn was found, needed, or -- for a
        `corrective` one, after a line-up already gave the reverse room --
        would be clamped: it is then skipped, never refused, so the room
        already won is kept; review). `note` starts "line-up" when the turn
        was refused. `cut` is the turn's own result when a stop cut it short
        or another driver's verb superseded it (drive: ros): no REVERSE
        follows. Never raises a refusal: the caller decides."""
        from robot.interface import verb_stop_baseline
        turn = self._line_up_turn(need, gains)
        if turn is None or turn == 0.0:
            return None, None
        verb = "RIGHT" if turn > 0 else "LEFT"
        angle = max(1, int(math.floor(abs(turn) + 0.5)))   # half up: round(30.5) is 30
        if corrective:
            # Every vet the turn would meet, over its whole angle, without
            # moving: one that would refuse it skips the correction (a
            # refusal stops the robot, and the room already won is lost).
            omega = math.radians(angle) / PIVOT_LOOKAHEAD_S * (-1.0 if turn > 0 else 1.0)
            if (self.tilt_refusal(verb) or self.pivot_scale(omega)[0] < 1.0
                    or self.drop_pivot_blocked(omega) or self.stairs_pivot_blocked(omega)):
                return None, None
        # The baseline the turn itself is ended against (the server's, read
        # when the request began), so a stop that landed before it counts.
        stops0 = verb_stop_baseline(self.robot)
        try:
            result = self._check_and_execute(verb, None, angle=angle)
        except SafetyViolation as e:
            # The refusal stops the robot itself (one stop). Past that, a
            # stop landed first -- a person's -- and cut the turn short: it
            # reads as stopped, never as a veto (review).
            if getattr(self.robot, "stop_count", stops0) - stops0 <= 1:
                return f"line-up {verb} {angle} deg refused ({e})", None
            result = None
        if not (isinstance(result, dict) and result.get("superseded")) and (
                getattr(self.robot, "stop_count", stops0) == stops0):
            # 3.253: judge the REVERSE on a scan cast after the turn.
            self._settle_after_line_up()
        stopped = getattr(self.robot, "stop_count", stops0) != stops0
        if isinstance(result, dict) and result.get("superseded"):
            return f"line-up {verb} {angle} deg superseded", result
        if stopped:
            # Mid-turn or just after: the REVERSE never runs, and says so.
            turned = result.get("turned_deg") if isinstance(result, dict) else None
            out = {"action": "reverse", "moved_m": 0.0, "stopped_short": "stopped",
                   "reason": "stop() was called during the REVERSE's line-up turn",
                   "line_up_turned_deg": turned}
            return f"line-up {verb} {angle} deg cut short", out
        if cut_by_time(result):             # 3.410: the caller ends the request here
            logger.info("REVERSE line-up cut by time: %s %s of %d deg", verb,
                        result.get("turned_deg", "part"), angle)
            return f"turned {verb} part of {angle} deg", None
        logger.info("REVERSE lined up: %s %d deg onto the floor it covered", verb, angle)
        return f"lined up {verb} {angle} deg", None

    def _drop_guard(self):
        # Imported here: the brain process imports this module, and its
        # allowed modules are pinned (tests/test_brain_server.py).
        from robot import drop_guard
        geom = self.geometry
        return drop_guard.guard_for(self.robot, geom.half_len_cm,
                                    geom.half_wid_cm, CORRIDOR_SIDE_MARGIN_CM)

    def drop_clearance(self, direction: int, grid: Optional[dict] = None
                       ) -> Tuple[Optional[float], str]:
        """Room before a drop or before floor not seen -- 3.159
        (`robot/drop_guard.py`). The depth camera's `drop` block is folded
        into the robot's floor memory, then the swept corridor ahead
        (`direction` +1) or astern (-1) is followed over it: an edge is a
        wall at the end of seen floor, and floor never seen is never clear
        (M3). The room is less a margin (the full bar less the creep bar),
        so no move keeps less than the full bar from a drop. `(None,
        "no_drop_sensor")` for a backend that has never published a block:
        a real body without a depth driver (3.222), and every house
        without a drop."""
        guard = self._drop_guard()
        if grid is None:
            # Astern too: the camera looks ahead, but a first move that is a
            # reverse must still find the memory switched on (and refuse).
            # A body that showed no block the first time is not asked again
            # astern: every house without a drop senses exactly as before.
            if guard.probed and not guard.active:
                return None, "no_drop_sensor"
            get_grid = getattr(self.robot, "get_depth_grid", None)
            grid = get_grid() if get_grid is not None else None
        # Only a grid answers the probe: a missing frame says nothing.
        guard.probed = guard.probed or isinstance(grid, dict)
        guard.update(self.robot, grid)
        return guard.clearance(direction, DROP_MARGIN_CM)

    def stairs_clearance(self, direction: int) -> Tuple[Optional[float], str]:
        """Room before the line round a stairs zone a person marked -- 3.243
        (`robot/stairs_guard.py`): the outline's travel to the zone grown by
        its margin, plus the creep bar, judged on the pose carried forward by
        the wheels. In series with every other reading; it replaces none (the
        drop guard included). `(None, "no_stairs")` without a guard. A guard
        that fails refuses: a veto never fails open."""
        if self.stairs is None:
            return None, "no_stairs"
        try:
            return self.stairs.clearance(direction, CREEP_MARGIN_CM)
        except Exception:  # noqa: BLE001 -- see the docstring
            logger.exception("stairs guard failed")
            return 0.0, "stairs guard failed"

    def stairs_pivot_blocked(self, omega_rad_s: float, exact: bool = False) -> Optional[str]:
        """A turn at `omega_rad_s` (CCW positive) that would bring a corner
        closer than the line round a stairs zone -- 3.243. Turning away is
        never refused. The look-ahead is `pivot_blocked()`'s."""
        if self.stairs is None or omega_rad_s == 0:
            return None
        d = omega_rad_s * PIVOT_LOOKAHEAD_S
        if not exact and abs(d) < math.radians(PIVOT_MIN_LOOKAHEAD_DEG):
            d = math.copysign(math.radians(PIVOT_MIN_LOOKAHEAD_DEG), d)
        try:
            return self.stairs.pivot_blocked(d)
        except Exception:  # noqa: BLE001 -- a veto never fails open
            logger.exception("stairs guard failed")
            return "stairs guard failed"

    def drop_pivot_blocked(self, omega_rad_s: float, folded: bool = False) -> Optional[str]:
        """A turn that would carry a corner of the chassis off remembered
        floor or across an edge (3.159). Turning away -- a corner already off
        floor, or one coming back -- is never refused, 3.19's rule. Kept out
        of `pivot_scale()`, whose answers `tests/pivot_reference.py` freezes.
        `folded`: this tick's frame is already in memory (a clearance just
        folded it, by the guard's own count), so it is not fetched twice."""
        guard = self._drop_guard()
        # A first move that is a turn probes for a block too.
        if omega_rad_s == 0 or (guard.probed and not guard.active):
            return None
        if not folded or not guard.active:
            get_grid = getattr(self.robot, "get_depth_grid", None)
            grid = get_grid() if get_grid is not None else None
            guard.probed = guard.probed or isinstance(grid, dict)
            guard.update(self.robot, grid)
        return guard.pivot_blocked(omega_rad_s)

    def _aged(self, result: Tuple[Optional[float], str], direction: int
              ) -> Tuple[Optional[float], str]:
        """A reading taken `sensor_age_s()` ago, less the way covered since
        (3.36). The look-ahead (3.24 G2) stops a move AT the line only if the
        clearance is the clearance NOW; a lidar scan is 0-100 ms old when it
        is read on the car, and the split simulator's bundle up to
        `SENSOR_STALE_S`. Moving toward the obstacle at v for that long ate
        v x age of it. A robot that cannot say how old its readings are
        (every in-process backend: they read on demand) is unchanged."""
        clearance, source = result
        age_of = getattr(self.robot, "sensor_age_s", None)
        if clearance is None or clearance <= 0 or age_of is None:
            return result
        age = age_of()
        if not age:
            return result
        try:
            w = self.robot.get_wheel_state()
        except Exception:  # noqa: BLE001 -- no speed to age by
            return result
        if not w.get("usable"):
            return result
        v = (w["left"]["velocity_rad_s"] + w["right"]["velocity_rad_s"]) / 2.0 * w["wheel_radius_m"]
        toward = max(0.0, direction * v)
        if toward == 0:
            return result
        return (max(0.0, round(clearance - toward * age * 100.0, 1)),
                f"{source}, aged {age * 1000:.0f} ms")

    def _blind(self, scan: Optional[dict]) -> bool:
        """No usable scan on a body that really moves: the one rule that
        refuses a straight move ahead (3.144) and astern (2026-10-02)."""
        return not (scan and scan.get("usable")) and self._has_wheels()

    def _has_wheels(self) -> bool:
        get_wheel_state = getattr(self.robot, "get_wheel_state", None)
        if get_wheel_state is None:
            return False
        try:
            return bool(get_wheel_state().get("usable"))
        except Exception:  # noqa: BLE001 -- a body that cannot say has none to vet
            return False


    def vet_wheel_velocity(self, left_rad_s: float, right_rad_s: float, revet: bool = False):
        """`_vet_wheel_velocity()`, and with 3.430's setting on, the speed it let
        through remembered: what the smaller line is earned by."""
        if self.tight is None:
            return self._vet_wheel_velocity(left_rad_s, right_rad_s, revet)
        with self.tight.lock:
            self.tight.begin()
            out = self._vet_wheel_velocity(left_rad_s, right_rad_s, revet)
            if self.tight.open_vet:
                radius = self.robot.get_wheel_state().get("wheel_radius_m") or 0.0
                self.tight.note((out[0] + out[1]) / 2.0 * radius)
            return out

    def _vet_wheel_velocity(self, left_rad_s: float, right_rad_s: float, revet: bool = False):
        """Clamp a wheel-velocity command the way `check_and_execute()` vets
        a verb -- phase R2b.

        Decomposes the command into body velocity `v` and yaw rate `omega`
        with the chassis constants the robot publishes, zeroes `v` if it
        points into no more than `required_clearance_cm()` (3.44) of clearance (ahead from
        `forward_clearance()`, behind from `reverse_clearance()`), and
        recomposes. **Rotation is clamped only when it closes on something**
        (`pivot_blocked()`, 3.19): turning away is always allowed while the
        scan is usable (3.274: with an expected scan unusable, no turn is), which is
        the property that lets a robot facing a wall turn away from it. Returns `(left, right, reason)`; `reason` is
        None when nothing was clamped.

        **A translation LOOKS AHEAD (3.24, G2):** it may cover at most the room
        left before the line in the one period until the next vet, so it is
        SLOWED as the line nears and stops at it, rather than clamped only
        once already past it. Direct mode's verbs have done this since 3.22;
        the ROS path did not, and at 0.6 m/s (3 cm a period) one verb in the
        G2 sweep ended under 3.18's 18 cm bar. Slowing is not refusing:
        `reason` stays None when the command was only slowed, and the
        returned wheel speeds are what to apply either way.

        **Raises `WheelFeedbackLost`** (3.265) for a non-zero command when the
        body's wheel state is unusable and it is not `awaiting_feedback`: with
        no wheel state there is nothing to vet against, so it does not move.
        A zero always passes. A body that is `awaiting_feedback` is passed
        through unchanged: it has wheels and refuses motion itself (3.34).
        """
        wheels = self.robot.get_wheel_state()
        if not wheels.get("usable"):
            # 3.265 (Y1): no wheel state, no vet -- so no motion. A body that
            # is `awaiting_feedback` has wheels it cannot measure yet and
            # refuses motion itself (3.34, with its own reason); one that is
            # not cannot be vetted at all, and was driven unvetted. A stop
            # always passes. Raised, not clamped, so `/wheels` answers
            # `no_feedback` (or `unsupported` for a body with no motors).
            if (left_rad_s or right_rad_s) and not wheels.get("awaiting_feedback"):
                raise WheelFeedbackLost(
                    f"{type(self.robot).__name__} reports no wheel state, so a wheel "
                    "velocity cannot be vetted -- refused (3.265)")
            return left_rad_s, right_rad_s, None
        # 3.248: every tick, turns included: a pivot asks no straight
        # clearance, and a turn longer than GAP_S unsampled read as motion
        # nobody watched and wiped the track (and the floor it covered).
        self._retrace_sample()
        radius, track = wheels["wheel_radius_m"], wheels["track_width_m"]
        v = (left_rad_s + right_rad_s) / 2.0 * radius
        omega = (right_rad_s - left_rad_s) * radius / track
        reason = None
        v_asked = v
        omega_asked = omega
        # 3.247: the tilt guard first -- a dip refuses all but the back-off,
        # and what it allows is vetted by everything below as any move is.
        v, omega, reason = self._tilt_limit(v, omega)
        # 3.250: a speed cap scales the motion whole (an arc keeps its
        # curvature, a pivot is untouched). The bar below stays the one the
        # command was sent at: a cap slows a move, it never lowers a bar.
        v_bar = v
        cap = self._speed_cap()
        if v == 0 or (cap is None and not revet):
            self._cap_bar_v = None
        if cap is not None and v != 0:
            from robot.speed_limit import scale_wheels     # lazy: the brain's imports are pinned
            v, omega = scale_wheels(v, omega, cap)
            v_bar = self._capped_bar_v(v_bar, cap, revet)
        elif revet and self._cap_bar_v is not None:
            # The cap lapsed or was cleared under a standing capped command:
            # its re-vets keep the asked bar until a new command (review).
            v_bar = self._capped_bar_v(v_bar, math.inf, True)
        folds = self._drop_guard().folds
        if v != 0 and not self._creep_asked and self._tight_reads(1 if v > 0 else -1):
            # 3.430: slowed whole (an arc keeps its curvature), then the
            # look-ahead below onto the line that holds it.
            speed, room, why = self._tight_judge(1 if v > 0 else -1, v, v_bar)
            if room is not None and room <= 0:
                v, reason = 0.0, why if reason is None else f"{reason}; {why}"
            else:
                omega *= speed / abs(v)
                v = math.copysign(speed, v)
                if room is not None:
                    v = math.copysign(min(abs(v), room / 100.0 / VERB_PERIOD_S), v)
        elif v != 0:
            clearance, source = self.forward_clearance() if v > 0 else self.reverse_clearance()
            way = "forward" if v > 0 else "reverse"
            # 3.44: the bar follows the commanded speed; the creep margin
            # only while a verb ASKED at creep speed is the one driving.
            need = self.required_clearance_cm(v_bar, creep=self._creep_asked)
            # AT the line is clamped too: no room left means the command is
            # refused, and a refusal is recorded -- slowing to zero is not a
            # silent "slow" (R2b's reverse test caught exactly that).
            if clearance is not None and clearance <= need:
                clamp = f"{way} clamped: {clearance}cm <= {need:g}cm ({source})"
                v, reason = 0.0, clamp if reason is None else f"{reason}; {clamp}"
            elif clearance is not None:
                room_m_s = (clearance - need) / 100.0 / VERB_PERIOD_S
                if abs(v) > room_m_s:
                    v = math.copysign(room_m_s, v)
                if v < 0 and "retrace" in source:
                    from robot.retrace import RETRACE_V_M_S
                    v = max(v, -RETRACE_V_M_S)       # 3.224: backing out slowly
        scale, pivot = self.pivot_scale(omega)
        if pivot:
            omega *= scale
            reason = pivot if reason is None else f"{reason}; {pivot}"
        # Folded only if a clearance really folded this tick's frame: a blind
        # lidar returns before it, and a stale pose must not judge the turn.
        drop = (self.drop_pivot_blocked(omega, folded=self._drop_guard().folds != folds)
                if omega else None)
        if drop:
            omega = 0.0
            pivot = f"pivot clamped ({drop})"
            reason = pivot if reason is None else f"{reason}; {pivot}"
        stairs = self.stairs_pivot_blocked(omega) if omega else None     # 3.243
        if stairs:
            omega = 0.0
            pivot = f"pivot clamped ({stairs})"
            reason = pivot if reason is None else f"{reason}; {pivot}"
        if v != 0 and self.tilt is not None:
            # 3.276.C: the final speed decides whether the tilt guard's
            # braking allowance stands: a resume toward the dipped end is
            # judged without it. A failed guard refuses, as in _tilt_limit.
            try:
                why = self.tilt.confirm(v)
            except Exception:  # noqa: BLE001
                logger.exception("tilt guard failed")
                why = "tilt guard failed"
            if why:
                return 0.0, 0.0, why if reason is None else f"{reason}; {why}"
        if reason is None and v == v_asked and omega == omega_asked:
            return left_rad_s, right_rad_s, None
        half = omega * track / 2.0
        return (v - half) / radius, (v + half) / radius, reason

    def _tilt_limit(self, v: float, omega: float) -> tuple:
        """3.247: the tilt guard's say on a body motion (v m/s, omega
        rad/s): (v, omega, reason). It reads the attitude, so a dip trips
        here, on whichever path asks first."""
        if self.tilt is None or (v == 0 and omega == 0):
            return v, omega, None
        try:
            self.tilt.update(1 if v > 0 else (-1 if v < 0 else 0))
            return self.tilt.limit(v, omega)
        except Exception:  # noqa: BLE001 -- a failed guard refuses, never waves through
            logger.exception("tilt guard failed")
            return 0.0, 0.0, "tilt guard failed"

    def _capped_bar_v(self, v: float, cap: float, revet: bool) -> float:
        """3.250: the speed a move under a live cap is barred at -- never the
        capped one (code review). A NEW command is barred at its own asked
        speed, which is remembered when the cap binds it; the wheel loop's
        re-vet (`revet`) of the capped command it reads back keeps that
        remembered speed while the direction holds. A held verb's asked
        speed (`_asked_v_m_s`: under `drive: ros` a capped verb's twists come
        back slow) bars it too. A new command under the cap forgets the
        memory, so a planner slowing near its goal gets its own, lower bar
        (bug pass: a memory that only rose clamped it and marked wedges)."""
        mem = self._cap_bar_v if revet else None
        if mem is not None and (mem > 0) != (v > 0):
            mem = None
        asked = abs(v) if mem is None else max(abs(v), abs(mem))
        # Kept by a re-vet while the direction holds, even under a cap raised
        # past it (review); a new command keeps it only when the cap binds.
        self._cap_bar_v = (math.copysign(asked, v) if (asked > cap or mem is not None)
                           else None)
        if self._asked_v_m_s is not None:
            asked = max(asked, abs(self._asked_v_m_s))
        return math.copysign(asked, v)

    def forget_cap_bar(self) -> None:
        """3.250: the wheels are at rest (a stop, a verb's end): the next
        move is a new one, barred at its own speed."""
        self._cap_bar_v = None

    def _speed_cap(self) -> Optional[float]:
        """3.250: the cap on this move, m/s, or None. A cap that cannot be
        read is no cap: it only ever slows a move, so losing it costs speed
        control, never a veto (every bar is computed without it)."""
        if self.speed_cap is None:
            return None
        try:
            cap = self.speed_cap()
        except Exception:  # noqa: BLE001 -- see the docstring
            logger.exception("speed cap failed")
            return None
        return float(cap) if cap is not None and cap > 0 else None

    def tilt_refusal(self, action: str) -> Optional[str]:
        """3.247: why a motion verb may not start (or go on) now: tripped,
        or the IMU quiet for a straight one. None to go ahead."""
        if self.tilt is None or action not in _VERBS:
            return None
        straight = action in FORWARD_ACTIONS or action in REVERSE_ACTIONS
        try:
            self.tilt.update(0 if not straight else (1 if action in FORWARD_ACTIONS else -1))
            why = self.tilt.refuses_verb()
            if why is None and straight:
                # 3.276.C: a straight verb is a move toward its leading end,
                # judged as a resume would be (review: verbs skipped it).
                why = self.tilt.confirm(VERB_RESUME_M_S if action in FORWARD_ACTIONS
                                        else -VERB_RESUME_M_S)
            if why is None and straight and self.tilt.unusable():
                why = "tilt_unusable: the IMU stopped reporting"
            return why
        except Exception:  # noqa: BLE001
            logger.exception("tilt guard failed")
            return "tilt guard failed"

    def check_and_execute(self, action: str, **kwargs) -> dict:
        """
        Validates `action` against current sensor readings before
        executing it. Returns the backend's result dict. Raises
        SafetyViolation if the action is blocked -- callers (the agent
        loop) should catch this and treat it as an implicit STOP.

        A straight verb's `speed` sets the clearance it must keep (3.44):
        asked at creep speed it needs `CREEP_MARGIN_CM`, otherwise
        `required_clearance_cm()`. The asked speed is held for the verb's
        whole run, so the wheel loop vets the ROS path's twists against the
        same bar -- and cleared after, so nothing else inherits it.
        """
        # 3.248: the robot server asks for the line-up on a REVERSE (3.256,
        # D1: any driver's), and (3.256, D2) for the legs on driver `brain`'s;
        # neither is ever passed on to the body.
        line_up = bool(kwargs.pop("line_up", False))
        legs = max(1, int(kwargs.pop("legs", 1) or 1))
        # 3.250: the robot server's speed cap for THIS verb's driver (None for
        # a person's); never passed on to the body.
        cap_m_s = kwargs.pop("cap_m_s", None)
        # 3.410: when the request arrived, for an autonomous driver's: every
        # part of it shares VERB_MAX_S from then. None for a person's: no
        # budget. Legs are the brain's alone, so they always have one.
        arrived_at = kwargs.pop("arrived_at", None)
        if arrived_at is None and legs > 1:
            arrived_at = self.legs_clock()
        token = REQUEST_DEADLINE.set(None if arrived_at is None else arrived_at + LEGS_MAX_S)
        try:
            return self._check_and_execute_asked(action, line_up, legs, cap_m_s, **kwargs)
        finally:
            REQUEST_DEADLINE.reset(token)

    def _request_spare_s(self) -> float:
        """3.410: what is left of this request's time; inf without a budget."""
        ends = REQUEST_DEADLINE.get()
        return math.inf if ends is None else ends - self.legs_clock()

    def _check_and_execute_asked(self, action: str, line_up: bool, legs: int,
                                 cap_m_s: Optional[float], **kwargs) -> dict:
        """`check_and_execute()` inside the request's budget."""
        straight = action in FORWARD_ACTIONS or action in REVERSE_ACTIONS
        if not straight:
            return self._check_and_execute(action, None, **kwargs)
        v = verb_speed_m_s(kwargs.get("speed", 50), self.geometry.step_m)
        if cap_m_s is not None:
            # Slower for longer, the same ground; the bar stays the asked v's.
            from robot.speed_limit import cap_verb         # lazy: the brain's imports are pinned
            kwargs["speed"], kwargs["duration"] = cap_verb(
                kwargs.get("speed", 50), kwargs.get("duration", 0.5), cap_m_s,
                2.0 * self.geometry.step_m)
        with self._asking(v):
            return self._check_and_execute(action, self.required_clearance_cm(v, v <= CREEP_M_S),
                                           line_up=line_up, legs=legs, **kwargs)

    @contextlib.contextmanager
    def _asking(self, v_m_s: float):
        """Hold a straight verb's ASKED speed for its whole run (3.44), so
        `run_verb()` and the wheel loop's `vet_wheel_velocity()` keep the bar
        it was asked at -- and clear it after, so nothing else inherits it."""
        self._asked_v_m_s, self._creep_asked = v_m_s, abs(v_m_s) <= CREEP_M_S
        try:
            yield
        finally:
            self._asked_v_m_s, self._creep_asked = None, False

    def _check_and_execute(self, action: str, need: Optional[float], line_up: bool = False,
                           legs: int = 1, **kwargs) -> dict:
        if (line_up and legs > 1 and action in REVERSE_ACTIONS and need is not None
                and self._retrace is not None):
            return self._reverse_in_legs(action, need, legs, **kwargs)
        return self._check_and_execute_leg(action, need, line_up=line_up, **kwargs)

    def _wheel_travel_m(self) -> Optional[float]:
        """The signed mean wheel travel since start, m; None when the wheels
        are not measured (or cannot be read)."""
        try:
            w = self.robot.get_wheel_state() or {}
            if not (w.get("usable") and w.get("left") and w.get("right")):
                return None
            return ((float(w["left"]["position_rad"]) + float(w["right"]["position_rad"]))
                    / 2.0 * float(w["wheel_radius_m"]))
        except Exception:  # noqa: BLE001 -- unmeasured: no further leg
            return None

    def _asked_reverse_m(self, action: str, kwargs: dict) -> Optional[float]:
        """How far a straight verb asks to go, m: its plan's target, or (a
        body without plans, the ROS path) speed times duration."""
        speed, duration = kwargs.get("speed", 50), kwargs.get("duration", 0.5)
        plan_for = getattr(self.robot, "verb_plan", None)
        if plan_for is not None:
            try:
                plan = plan_for(action, speed=speed, duration=duration,
                                angle=kwargs.get("angle", 90))
            except Exception:  # noqa: BLE001 -- no plan: the speed and duration
                plan = None
            if plan is not None:
                return float(plan["target"])
        try:
            return verb_speed_m_s(speed, self.geometry.step_m) * float(duration)
        except (TypeError, ValueError):
            return None

    def _reverse_in_legs(self, action: str, need: float, legs: int, **kwargs) -> dict:
        """3.256 (D2, the user's "back out in legs"): a lined-up REVERSE whose
        covered lane ends before the distance it asked for lines up again
        with the next part of the track and backs out again -- each leg the
        same REVERSE, through `_check_and_execute_leg()` with every vet and
        the same bar, for only the distance left -- at most `legs` legs. Every
        leg's line-up, the first's too, may settle for `LEG_GAIN_CM` above the
        bar when `LINE_UP_GAIN_CM` finds no turn (short lanes are what legs
        are for). The first leg refuses as any REVERSE does; a later one that
        is refused (no lane worth a turn, a turn or reverse vetoed) ends the
        escape with what was won and raises no refusal. `WheelFeedbackLost`
        from any leg propagates: the next move cannot be closed either (3.34),
        and the caller must hear it. A stop, a superseding verb, unmeasured
        wheels, or a leg that did not end at its lane's end (room above the
        bar plus `LEG_GAIN_CM`, or a seen obstacle / drop / stairs) ends them.
        3.410: the first leg's turns, waits and back-out share that time too.
        The result is the last leg's, with `legs` (how many ran) and
        `backed_m` (the wheels' travel back over all of them). All legs share
        `LEGS_MAX_S` from the request's start: a later leg starts only with
        `LEG_OVERHEAD_S` to spare, and its back-out is cut to what the asked
        speed covers before that deadline, measured after its own line-up
        (review: the line-up's turns and waits can outlast the overhead)."""
        from robot.interface import verb_stop_baseline
        from robot.retrace import LEG_GAIN_CM
        stops0 = verb_stop_baseline(self.robot)
        ends = REQUEST_DEADLINE.get()       # 3.410: the request's, set by check_and_execute()
        asked = self._asked_reverse_m(action, kwargs)
        v_m_s = verb_speed_m_s(kwargs.get("speed", 50), self.geometry.step_m)
        s0 = self._wheel_travel_m()
        timed_out = False
        result = self._check_and_execute_leg(action, need, line_up=True,
                                             gains=(LEG_GAIN_CM,), **kwargs)
        ran = 1
        while ran < legs:
            if (not isinstance(result, dict) or result.get("superseded")
                    or getattr(self.robot, "stop_count", 0) != stops0):
                break
            s = self._wheel_travel_m()
            if s is None or s0 is None or asked is None:
                break
            left_m = asked - (s0 - s)
            if left_m * 100.0 < LEG_GAIN_CM:
                break                       # (almost) all it asked for: done
            spare_s = self._request_spare_s() - LEG_OVERHEAD_S
            if spare_s * v_m_s * 100.0 < LEG_GAIN_CM:
                timed_out = True            # no time for a leg worth its turn
                break
            left_m = min(left_m, spare_s * v_m_s)
            distance, source = self.reverse_clearance()
            if (distance is None or distance >= need + LEG_GAIN_CM
                    or not _rear_unseen_shortfall(source)):
                break                       # not the lane's end that stopped it
            try:
                nxt = self._check_and_execute_leg(
                    action, need, line_up=True, gains=(LEG_GAIN_CM,), leg_trigger_cm=LEG_GAIN_CM,
                    leg_target_m=left_m, leg_deadline=ends, **kwargs)
            except SafetyViolation as e:
                logger.info("REVERSE leg %d refused; the escape keeps the %.1f cm backed out (%s)",
                            ran + 1, (s0 - s) * 100.0, e)
                break
            if cut_by_time(nxt) and nxt.get("moved_m") == 0.0:
                timed_out = True            # its line-up took the time: the last leg's answer stands
                break
            ran += 1
            result = nxt
            logger.info("REVERSE leg %d: %.1f cm left of %.1f cm asked, at the bar %g cm",
                        ran, left_m * 100.0, asked * 100.0, need)
        if isinstance(result, dict):
            result = dict(result, legs=ran)
            if timed_out:
                result.update(stopped_short="timeout", reason=VERB_MAX_REASON)
            s = self._wheel_travel_m()
            if s is not None and s0 is not None:
                result["backed_m"] = round(s0 - s, 4)
        return result

    def _check_and_execute_leg(self, action: str, need: Optional[float], line_up: bool = False,
                               gains: Tuple[float, ...] = (), leg_trigger_cm: float = 0.0,
                               leg_target_m: Optional[float] = None,
                               leg_deadline: Optional[float] = None, **kwargs) -> dict:
        """One vetted verb (for a REVERSE, one leg of `_reverse_in_legs()`).
        `gains`: the line-up's smaller gains after `LINE_UP_GAIN_CM`.
        `leg_trigger_cm` (a later leg): line up while the room is short of
        the bar by less than this too. `leg_target_m`: a later leg backs out
        at most this far, and (`leg_deadline`, on `legs_clock`) no farther
        than its asked speed covers before then, judged after its line-up."""
        tilt = self.tilt_refusal(action)           # 3.247
        if tilt:
            from robot.tilt_guard import BACKING      # lazy: the brain's imports are pinned
            if getattr(self.tilt, "state", None) != BACKING:
                # Never while backing: a stop would cut the guard's own
                # back-off short (the wheel loop owns the wheels then).
                self.robot.stop()
            msg = f"Blocked {action}: {tilt}"
            logger.warning(msg)
            raise SafetyViolation(msg)
        if action in FORWARD_ACTIONS:
            distance, source = self.forward_clearance()
            if (distance is not None and distance < need
                    and not (self._tight_verb(+1) and self._tight_wait(+1) is not None)):
                self.robot.stop()
                msg = (
                    f"Blocked {action}: distance={distance}cm < "
                    f"min={need:g}cm ({source})"
                )
                logger.warning(msg)
                raise SafetyViolation(msg)

        if action in REVERSE_ACTIONS:
            distance, source = self.reverse_clearance()
            lined = None
            if (line_up and distance is not None and distance < need + leg_trigger_cm
                    and self._retrace is not None and _rear_unseen_shortfall(source)):
                # 3.248: short of room because the rear is unseen: turn onto
                # the floor the body covered, then judge the reverse again,
                # exactly as before.
                from robot.retrace import LINE_UP_GAIN_CM, LINE_UP_TRIES
                from robot.interface import verb_stop_baseline
                notes = []
                stops0 = verb_stop_baseline(self.robot)      # the request's (review)
                if self._retrace.describe(time.monotonic())["poses"] and (
                        self._settle_after_line_up() is not None):
                    # 3.253: first on a scan cast after any turn just made (the
                    # corridor astern, and the line-up's own search, read it):
                    # a REVERSE asked right after a turn read the smear.
                    if getattr(self.robot, "stop_count", 0) != stops0:
                        return {"action": "reverse", "moved_m": 0.0, "stopped_short": "stopped",
                                "reason": "stop() was called before the REVERSE's line-up"}
                    distance, source = self.reverse_clearance()
                for attempt in range(LINE_UP_TRIES):
                    if attempt == 0 and (distance is None or distance >= need + leg_trigger_cm
                                         or not _rear_unseen_shortfall(source)):
                        break           # the fresh scan gave it room: no turn
                    if self._request_spare_s() < LEG_OVERHEAD_S:
                        return self._out_of_time(action, "before a line-up turn")
                    done, cut = self._line_up_for_reverse(
                        need, corrective=attempt > 0 and distance is not None and distance >= need,
                        gains=gains)
                    if done is None:
                        break
                    notes.append(done)
                    if cut is not None:
                        # Superseded by another driver's verb (drive: ros), or
                        # stopped mid-turn: the turn's own result is this
                        # REVERSE's, and no REVERSE runs (reviews).
                        return cut
                    if done.startswith("line-up"):
                        # Refused: the refusal stopped the robot, and a REVERSE
                        # dispatched after that would end at once yet read as
                        # done (review).
                        self.robot.stop()
                        msg = f"Blocked {action}: {'; '.join(notes)}"
                        logger.warning(msg)
                        raise SafetyViolation(msg)
                    if self._request_spare_s() < LEG_OVERHEAD_S:
                        # 3.410: the next request goes on from this heading.
                        return self._out_of_time(action, "; ".join(notes))
                    distance, source = self.reverse_clearance()
                    if (distance is None or distance >= need + LINE_UP_GAIN_CM
                            or not _rear_unseen_shortfall(source)):
                        break
                lined = "; ".join(notes) or None
            if (self.defer_astern_occluded and self.self_box_cm is not None
                    and distance is not None and distance < need
                    and _rear_unseen_shortfall(source)):
                # 3.248: a `retrace` or seen-corridor shortfall too -- the
                # server's track is sampled at 20 Hz and it may line up; it
                # re-vets either way (rule 4).
                logger.info("%s %s here: passed to the robot server, "
                            "which vets it against its own retrace track", action, source)
            elif (distance is not None and distance < need
                    and not (self._tight_verb(-1) and self._tight_wait(-1) is not None)):
                self.robot.stop()
                why = self._rear_diagnosis() if _rear_unseen_shortfall(source) else ""
                msg = (f"Blocked {action}: rear clearance={distance}cm < "
                       f"min={need:g}cm ({source})" + (f"; {lined}" if lined else "") + why)
                logger.warning(msg)
                raise SafetyViolation(msg)

        # Duck-typed test robots have no `verb_plan` at all; that means no
        # plan, exactly as the interface's default does.
        if leg_target_m is not None and leg_deadline is not None:
            spare_s = max(0.0, leg_deadline - self.legs_clock())
            leg_target_m = min(leg_target_m, spare_s * verb_speed_m_s(kwargs.get("speed", 50), self.geometry.step_m))
        plan_for = getattr(self.robot, "verb_plan", None) if action in _VERBS else None
        if plan_for is not None:
            plan = plan_for(action, speed=kwargs.get("speed", 50),
                            duration=kwargs.get("duration", 0.5), angle=kwargs.get("angle", 90))
            if plan is not None:
                if leg_target_m is not None and plan["kind"] == "straight":
                    # 3.256: a later leg goes only the distance left.
                    plan = dict(plan, target=min(float(plan["target"]), leg_target_m))
                return self._guarded(action, plan, **kwargs)
        if leg_target_m is not None and action in REVERSE_ACTIONS:
            # 3.256: no plan (the ROS path): the distance left as a duration.
            asked = self._asked_reverse_m(action, kwargs)
            if asked:
                kwargs = dict(kwargs, duration=float(kwargs.get("duration", 0.5))
                              * min(1.0, leg_target_m / asked))
        # 3.410: a verb that began with part of its request's time gone and was
        # cut by the rest had no fair chance to move: executed, never a refusal.
        # A REVERSE's only: explore reads a turn's answer as a turn made.
        late = action in REVERSE_ACTIONS and self._request_spare_s() < LEGS_MAX_S - LATE_START_S
        result = self._dispatch(action, **kwargs)
        if (action in _VERBS and getattr(self.robot, "drives_by_velocity", False)
                and not (late and cut_by_time(result))):
            self._refuse_if_nothing_achieved(action, result)
        return result

    @staticmethod
    def _out_of_time(action: str, at: str) -> dict:
        """3.410: a REVERSE its request's time ran out on before a back-out:
        an executed move of nothing, nothing moving, never a refusal."""
        logger.info("%s out of time before its back-out (%s)", action, at)
        return {"action": "reverse", "moved_m": 0.0, "stopped_short": "timeout",
                "reason": VERB_MAX_REASON}

    def _refuse_if_nothing_achieved(self, action: str, result: dict) -> None:
        """The ROS path's half of 3.22's decision 1 (3.24, G2): a verb the
        vet stopped before it achieved the minimum is a REFUSAL, exactly as
        `_guarded()` reports one in direct mode -- so a pinned robot ends
        `blocked` on both paths. `robot.ros_drive` reports what it covered
        (`moved_m`, `turned_deg`); it cannot know why it stopped, so the
        verdict is made here, beside the direct one."""
        if result.get("superseded"):
            # 3.76 T1: cut off by a newer verb or a stop, not held by the
            # wheels; a stop() here would cut off that newer verb too.
            return
        straight = action in ("FORWARD", "REVERSE")
        if straight and "moved_m" in result:
            got, least, unit = abs(result["moved_m"]), VERB_MIN_MOVE_M, "cm"
        elif not straight and "turned_deg" in result:
            got, least, unit = abs(result["turned_deg"]), VERB_MIN_TURN_DEG, "deg"
        else:
            return
        if got >= least:
            return
        self.robot.stop()
        shown = got * 100 if unit == "cm" else got
        msg = (f"Blocked {action}: stopped after {shown:.1f}{unit} through ROS -- the wheels did "
               "not carry it out (the safety vet, or the chain, held them)")
        logger.warning(msg)
        raise SafetyViolation(msg)

    def _guarded(self, action: str, plan: dict, **kwargs) -> dict:
        """Carry out a verb as a standing wheel command, re-vetted every
        period -- 3.22. Returns the backend's result; raises SafetyViolation
        if the verb achieved (almost) nothing because the way was shut."""
        outcome = self.run_verb(plan)
        if outcome["ended"] == "no_feedback":
            # 3.34: not a veto -- the next move cannot be closed either.
            self.robot.stop()
            msg = f"{action} ended: {outcome['reason']}"
            logger.warning(msg)
            raise WheelFeedbackLost(msg)
        straight = plan["kind"] == "straight"
        done, least = outcome["done"], (VERB_MIN_MOVE_M if straight else VERB_MIN_TURN_DEG)
        if outcome["ended"] == "clamped" and done < least:
            self.robot.stop()
            unit = "cm" if straight else "deg"
            got = done * 100 if straight else done
            msg = f"Blocked {action}: stopped after {got:.1f}{unit} -- {outcome['reason']}"
            logger.warning(msg)
            raise SafetyViolation(msg)
        return self.robot.verb_done(action, plan, outcome, **kwargs)

    def run_verb(self, plan: dict) -> dict:
        """Carry out a backend's `verb_plan()`, re-vetting every period with
        the clearances `vet_wheel_velocity()` reads -- the loop itself is
        `robot.interface.carry_out_verb()`; this supplies its limit.

        **A translation looks ahead:** it may cover at most (clearance - the
        bar it was asked at) this period, so it stops AT the line rather than
        one period past it (3 cm at a verb's 0.6 m/s). **A turn is checked
        step by step** with `pivot_scale()`, at a look-ahead equal to exactly
        the step it is about to make.
        """
        straight = plan["kind"] == "straight"
        forward = (plan["left_rad_s"] + plan["right_rad_s"]) > 0
        ccw = plan["right_rad_s"] > plan["left_rad_s"]

        def limit(amount: float):
            # 3.247: every period; a dip mid-verb ends it here.
            tilt = self.tilt_refusal(("FORWARD" if forward else "REVERSE") if straight
                                     else "LEFT")
            if tilt:
                return 0.0, tilt
            if straight:
                clearance, source = (self.forward_clearance() if forward
                                     else self.reverse_clearance())
                if clearance is None:
                    return amount, None
                need = self.required_clearance_cm(self._asked_v_m_s, self._creep_asked)
                room_m = (clearance - need) / 100.0
                return max(0.0, room_m), (
                    f"{'forward' if forward else 'rear'} clearance {clearance}cm "
                    f"reached min={float(need)}cm ({source})")
            self._retrace_sample()      # 3.248: a turn keeps the track (see vet_wheel_velocity)
            omega = math.copysign(math.radians(amount) / PIVOT_LOOKAHEAD_S, 1.0 if ccw else -1.0)
            scale, why = self.pivot_scale(omega)
            drop = self.drop_pivot_blocked(omega) if scale > 0 else None
            if drop:
                return 0.0, f"pivot refused ({drop})"
            stairs = self.stairs_pivot_blocked(omega * scale, exact=True) if scale > 0 else None
            if stairs:
                return 0.0, f"pivot refused ({stairs})"
            return amount * scale, why

        # 3.29: a backend whose estimate at rest is good enough asks for a
        # settle (`plan["settle"]`); only a real board's wall-clock plans
        # ever do. A correction's own plan never carries it.
        tight = straight and self._tight_verb(1 if forward else -1)       # 3.430
        if not (plan.get("wall_clock") and plan.get("settle")):
            return (self._run_tight_verb(plan, forward) if tight
                    else carry_out_verb(self.robot, plan, limit))
        start = self.robot.get_wheel_state()
        stops0 = verb_stop_baseline(self.robot)        # 3.84
        outcome = (self._run_tight_verb(plan, forward) if tight
                   else carry_out_verb(self.robot, plan, limit))
        if outcome["ended"] == "complete":
            outcome = self._settle(plan, start, stops0, outcome)
        return outcome

    def _progress(self, plan: dict, start: dict) -> float:
        """Signed progress since `start` ALONG the plan: metres for a
        straight, degrees for a turn, positive the way the plan goes."""
        w = self.robot.get_wheel_state()
        r, track = w["wheel_radius_m"], w["track_width_m"]
        dl = w["left"]["position_rad"] - start["left"]["position_rad"]
        dr = w["right"]["position_rad"] - start["right"]["position_rad"]
        if plan["kind"] == "straight":
            sign = 1.0 if plan["left_rad_s"] + plan["right_rad_s"] > 0 else -1.0
            return sign * (dl + dr) / 2.0 * r
        sign = 1.0 if plan["right_rad_s"] > plan["left_rad_s"] else -1.0
        return sign * math.degrees((dr - dl) * r / track)

    def _settle(self, plan: dict, start: dict, stops0: int, outcome: dict) -> dict:
        """3.29: look again once the wheels have stopped, and correct what is
        left slowly, in either direction, through `run_verb()` -- so the
        correction is vetted as a move is. A `stop()` ends it at once."""
        straight = plan["kind"] == "straight"
        tol = SETTLE_TOLERANCE_M if straight else SETTLE_TOLERANCE_DEG
        w = self.robot.get_wheel_state()
        if not w.get("usable"):
            return {"done": outcome["done"], "ended": "no_feedback",
                    "reason": "the wheels stopped being measured before settling"}
        r, track = w["wheel_radius_m"], w["track_width_m"]
        wheel = (SETTLE_LINEAR_M_S / r if straight
                 else SETTLE_TURN_RAD_S * track / 2.0 / r)
        ended, reason = outcome["ended"], outcome["reason"]
        for _ in range(SETTLE_PASSES):
            if self._request_spare_s() < SETTLE_WAIT_S:
                break                       # 3.410: the request's time is up; as it stands
            time.sleep(SETTLE_WAIT_S)
            if getattr(self.robot, "stop_count", 0) != stops0:
                ended, reason = "stopped", "stop() was called while settling"
                break
            if not self.robot.get_wheel_state().get("usable"):
                # 3.34: nothing left to settle against.
                return {"done": outcome["done"], "ended": "no_feedback",
                        "reason": "the wheels stopped being measured while settling"}
            err = plan["target"] - self._progress(plan, start)
            if abs(err) <= tol:
                break
            # The plan's own wheel directions at the floor rate, reversed
            # when the verb overshot.
            way = 1.0 if err > 0 else -1.0
            sl = way * math.copysign(wheel, plan["left_rad_s"])
            sr = way * math.copysign(wheel, plan["right_rad_s"])
            fix = self.run_verb({"kind": plan["kind"], "left_rad_s": sl, "right_rad_s": sr,
                                 "target": abs(err), "wall_clock": True,
                                 # 3.353.H: a correction keeps the short window
                                 # (3 passes x 1.5 s could outlast the brain's read).
                                 "start_stall_s": VERB_STALL_S})
            if fix["ended"] == "stopped":
                ended, reason = "stopped", fix["reason"]
                break
            if fix["ended"] == "no_feedback":
                return {"done": outcome["done"], "ended": "no_feedback", "reason": fix["reason"]}
            if fix["ended"] == "clamped":
                reason = f"settle refused: {fix['reason']}"
                break
        if not self.robot.get_wheel_state().get("usable"):
            return {"done": outcome["done"], "ended": "no_feedback",
                    "reason": "the wheels stopped being measured while settling"}
        return {"done": self._progress(plan, start), "ended": ended, "reason": reason}

    def _dispatch(self, action: str, **kwargs) -> dict:
        dispatch_table = {
            "FORWARD": lambda: self.robot.drive_forward(
                kwargs.get("speed", 50), kwargs.get("duration", 0.5)
            ),
            "REVERSE": lambda: self.robot.reverse(
                kwargs.get("speed", 50), kwargs.get("duration", 0.5)
            ),
            "LEFT": lambda: self.robot.turn_left(kwargs.get("angle", 90)),
            "RIGHT": lambda: self.robot.turn_right(kwargs.get("angle", 90)),
            "STOP": lambda: self.robot.stop(),
            "LOOK_LEFT": lambda: self.robot.look_left(),
            "LOOK_RIGHT": lambda: self.robot.look_right(),
            "LOOK_CENTER": lambda: self.robot.look_center(),
            # 3.220.B: the twin's look hold; `angle` is the signed step.
            "LOOK_STEP": lambda: self.robot.look_step(kwargs.get("angle", 0)),
            # 3.220.C: `angle` the signed tilt step, up positive.
            "TILT_STEP": lambda: self.robot.tilt_step(kwargs.get("angle", 0)),
        }
        if action not in dispatch_table:
            raise ValueError(f"Unknown action: {action!r}")
        return dispatch_table[action]()
