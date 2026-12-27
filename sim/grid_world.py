# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
grid_world.py

A minimal 2D grid-world simulator standing in for the physical house.
This is intentionally simple: fast to build, fast to iterate, good enough
for testing agent decision-making, mission memory, and room recognition
logic before any hardware exists (see build plan, Phase 0.5).

Grid convention:
    - (0, 0) is top-left.
    - x increases to the right (East), y increases downward (South).
    - Headings: N, E, S, W (compass-style, matches turn_left/turn_right).

**The pose is CONTINUOUS as of phase R0** (`PLAN-ros-alignment.md`, which
merges C2 of `PLAN-onboard-perception.md` with 1.14's continuous motion).
The state of record is `x`, `y` (cell units, fractional) and `theta`
(radians), and the integer cell / cardinal `Heading` view of it is a
derived convenience that still works everywhere it always did.

Three reasons this had to happen before any ROS package is installed:

  * **nav2 cannot drive integer cells.** Its local controller emits
    `cmd_vel` continuously at ~20Hz; a pose that can only ever be a cell
    centre and a multiple of 90 degrees has nothing to receive that.
  * **A SLAM pose is not quantisable.** `PLAN-mapping.md` N1 shipped
    `MockWorld.get_pose()` against a quantised pose deliberately, noting
    that `x_m` was already a float and C2 would make the motion smooth
    "with nothing changing on either side of the wall". This is that, and
    that prediction held: `sim/mock_world.py` gained no new concept.
  * **P25 could not run.** `brain/goal_pose.py` ships default OFF because
    the sim turned in 90-degree quanta against a 10-degree centre band, so
    a target off a cardinal direction could never be centred and both arms
    of the A/B just alternated LEFT/RIGHT. A discrete action space cannot
    track a continuous bearing; this removes the last discrete thing in
    the stack.

**Angle convention, and it is the one bug worth being explicit about.**
`theta` is the RAY angle the renderer casts on: 0 is +x (East) and it
increases toward +y (South). Because y grows downward, that is CLOCKWISE
on screen, which on a north-up map is a turn to the robot's RIGHT. So
`theta` increases when the robot turns right, while REP-103's body yaw
rate (`omega`, used by `sim/mock_robot.py`'s wheel kinematics) is
counter-clockwise-positive and therefore carries the opposite sign. The
conversion happens in exactly one place -- `MockRobot.step()` -- and
`tests/test_world_contract.py` already warns why: "two headings in two
rotational senses is the harder bug, because it looks right at 0 and 180".

`compass_deg`/`heading_deg` remain what every other angle in this project
uses: clockwise from north, positive to the robot's right. That is
`theta` plus 90 degrees, and `Heading.angle_rad()` is the inverse.
"""

from enum import Enum
import collections
import logging
import math
import os
from typing import Optional

# The raycaster the twin draws with, reused here so that the geometry a
# move is checked against is the SAME geometry the picture is drawn from.
# Two collision models -- one for the mover, one for the renderer -- is
# how a robot starts driving through a wall it can see.
from sim import renderer
from robot.body import nominal as _nominal_body
from sim.movers import DiscMover, MOVER_KEEPOUT_M, point_to_cell_cells as movers_point_to_cell

logger = logging.getLogger("grid_world")

# The event log's last lines (3.76 M1): tests read it, nothing else.
LOG_KEEP = 2000


class Heading(Enum):
    N = (0, -1)
    E = (1, 0)
    S = (0, 1)
    W = (-1, 0)

    # `turn_left()` / `turn_right()` used to live here, rotating one cardinal
    # to the next. **Deleted at R0**, because turning is an operation on an
    # angle now (`GridWorld.rotate()`) and `_nearest_cardinal()` is the only
    # place an angle becomes a cardinal. Keeping them would have left a second
    # way to turn that quietly re-quantised whatever it was given -- which is
    # exactly the bug R0 exists to remove.

    def compass_deg(self) -> int:
        """This heading as a compass bearing -- clockwise from north,
        positive to the robot's right.

        The convention every angle in this project uses: `get_odometry()`'s
        `heading_deg`, `get_pose()`'s, 1.15.3's pan and the depth grid's
        columns. Lives on `Heading` rather than in a backend because both
        `sim/mock_robot.py` (body) and `sim/mock_world.py` (world) need it
        and two copies of a mapping is how they would start disagreeing.

        NOT `sim/renderer.py`'s `HEADING_ANGLE`, which is a maths-convention
        angle in radians (+x is 0, y grows downward). That one stays where
        it is: it is the renderer's own internal geometry, and converting
        at that boundary is exactly what a backend is for.
        """
        return {"N": 0, "E": 90, "S": 180, "W": 270}[self.name]

    def angle_rad(self) -> float:
        """This heading as a `theta` -- the ray angle the renderer casts on.

        The inverse of `compass_deg()`, and deliberately derived from it
        rather than written out as a second table: `sim/renderer.py`'s
        `HEADING_ANGLE` is the third statement of this mapping already, and
        it is kept only because it is a line-for-line port of the
        JavaScript. `tests/test_continuous_pose.py` pins this against it, so
        a fourth copy cannot quietly disagree with the picture.
        """
        return math.radians(self.compass_deg() - 90)


CELL_WALL = "#"
CELL_FLOOR = "."
CELL_DOOR = "D"
# 3.159: a drop -- a stairwell or a sunken floor. Open space to the lidar,
# the discovered map and nav2 (they see no wall, as on the car), never
# solid, and never floor: `translate()` lets the chassis roll over one, as
# the car would, and only the depth camera's `drop` block sees it
# (`MockRobot._drop_block()`). Not passable, so no object or mover stands
# on one.
CELL_DROP = "v"

# How far the robot's own body reaches ahead of its centre, in cells. The
# grid world's robot occupies its cell, so a move is capped where the
# FRONT of the robot meets the wall rather than where its centre does --
# the same correction `MockRobot.get_depth_grid()` applies to a reported
# clearance, which is why the constant lives here (the footprint is a fact
# about the thing in the world) and is imported there rather than restated.
ROBOT_HALF_CELL = 0.5

# The chassis as the thing that COLLIDES, since 3.18 (PLAN-ros-alignment):
# the URDF rectangle `robot/safety.py` vets with, in cells. Before this a
# translation was checked by one ray from the centre, so a corner could pass
# into furniture the centre-line missed -- the sim said nothing about the
# very escape 3.17 found, and a clamp-less standing twist drove the chassis
# up to 2.7cm deep into the dining chairs. The ray above still caps travel
# head-on (its half cell, 15cm, is further forward than the chassis' front
# edge -- 11.4cm on the 2WD build, 12.65cm on the UGV Rover since 3.21 -- so
# every existing head-on stop is unchanged); the rectangle adds the corners
# and sides.
#
# Less a 0.2cm skin. It was sized for the 2WD chassis, whose corner radius
# (15.1cm) grazed both walls of a 30cm gap by 0.1cm when pivoting at a cell
# centre -- and a pose already in contact is exempt below, which would have
# switched the check off there. The UGV Rover's corner radius is 17.1cm, so
# in a 30cm gap it cannot pivot at all and no skin pretends otherwise: the
# pivot stops where the corner touches, which is the truth.
# Y8 (3.278): the outline is the body description's footprint (the simulated
# Rover, robot/body.py), no longer robot.safety's alias; the names were
# footprint-prefixed until then.
_OUTLINE = _nominal_body().footprint
OUTLINE_CELL_M = 0.30
OUTLINE_SKIN_CM = 0.2
OUTLINE_HALF_LENGTH = (_OUTLINE.length_m * 50.0 - OUTLINE_SKIN_CM) / (OUTLINE_CELL_M * 100)
OUTLINE_HALF_WIDTH = (_OUTLINE.width_m * 50.0 - OUTLINE_SKIN_CM) / (OUTLINE_CELL_M * 100)
# Longest stretch checked at its end only. A rectangle translating along its
# own axis sweeps exactly the union of where it starts and ends, so the end
# pose is the whole test -- as long as the stretch is shorter than the
# rectangle. Half a cell is well inside its ~0.75.
OUTLINE_CHECK_CELLS = 0.5

# What `look_left()` / `look_right()` swing the camera by. Ninety degrees
# because that is what the pan has always been worth here -- `pan` was a
# tri-state that used to turn the whole cardinal heading. R3
# replaces this with a revolute joint in the URDF and a real ST3215 range;
# until then it is one constant with one meaning rather than a `turn_left()`
# call that pretends the body moved.
PAN_ANGLE_RAD = math.pi / 2

# Sub-step limits for continuous integration. A translation is checked
# against the raycaster once per sub-step, so these bound how far the robot
# may advance, and how far it may turn, between two collision checks. Both
# are far below one cell / one FOV slice, which is what keeps an arc from
# cutting a corner it should have hit.
MAX_SUBSTEP_CELLS = 0.1
MAX_SUBSTEP_RAD = math.radians(5)

# A move short of what was asked by less than this is not "blocked", it is
# floating point. `renderer.cast_ray()` marches in `FPV_STEP` increments
# and returns the first step already inside the wall, so the clearance it
# reports is up to one step LONG; the slack here is what stops an ordinary
# one-cell step into the last free cell from being logged as a collision.
TRAVEL_EPS = renderer.FPV_STEP

# How close an object must be to count as FOUND by the rule-based policy
# (`objects_visible`), in cells. Three because that is what the cell walk
# this replaced looked along, so that policy's step counts stay comparable.
# It is an arrival radius, NOT a detection range: `detections` reports
# everything the picture shows, out to the renderer's horizon, because that
# is what a detector does (R1 learned this the hard way -- see below). Field
# of view and occlusion come from the renderer either way, so neither can
# report something the picture hides.
SIM_PERCEPTION_RANGE_CELLS = 3.0

# The lidar's scan plane above the floor, in metres: the xacro's `laser_z`
# (0.080 m above `base_link`, 0.120 m off the floor, from Waveshare's CAD,
# 3.27). An object lower than this is under every beam (3.74). Measure it
# on the car with the rest of the xacro's `[CAD]` values.
LIDAR_Z_M = 0.120

# 3.237.A: the pan-tilt camera's vertical view, which decides whether a LOW
# thing is in the picture (a tall one reaches past the horizon, so some of
# it is in any view the tilt range allows). Lens height: the xacro's
# `pan_z` + `camera_up` over base_link at `wheel_radius` (CAD), 0.210 m off the floor. Mount pitch: the
# xacro's `camera_pitch`, a 15 deg downward wedge, [PLACEHOLDER] ("10-20
# deg, unmodelled"). Vertical field: the sim camera's 60 deg horizontal
# (`renderer.FPV_FOV`) on a 4:3 frame, [PLACEHOLDER] until 3.231.A1.
CAMERA_Z_M = 0.210
# The lens's place: the pan axis `pan_x` (-0.009 m) behind the centre, the
# lens `camera_x` (0.048 m) ahead of that axis along the camera (both CAD).
CAMERA_PAN_X_M = -0.009
CAMERA_LENS_X_M = 0.048
CAMERA_MOUNT_PITCH_DEG = 15.0
CAMERA_VFOV_DEG = 2.0 * math.degrees(math.atan(math.tan(math.radians(30.0)) * 3.0 / 4.0))
# 3.365: the camera's floor-contact range reaches this far (config/robot.yaml
# `hazard_camera_max_range_m`, the brain's floor eye).
FLOOR_RANGE_REACH_M = 1.8

# 3.374.B: `SIM_DETECTION_BOX=on` gives each detection a pixel box, cast from
# the geometry through the camera above (a pinhole pitched the mount less the
# tilt, square pixels, SIM_BOX_IMAGE), and the frame its `image_size`: the
# box's bottom is the floor under the object's nearest point, clamped to the
# frame (an object nearer than the nearest floor in view reaches the bottom
# edge), its top the object's height there, its sides the visible bearing
# plus or minus the cell's half-width. Off: frames as before. An object with
# no height is SIM_BOX_DEFAULT_H_M tall; a grazing label is LIDAR_Z_M. A sim
# object fills its 30 cm cell, so its boxes are larger than a shoe's.
SIM_BOX_IMAGE = (640, 480)
SIM_BOX_DEFAULT_H_M = 0.30


def detection_box_on() -> bool:
    """3.374.B: whether `SIM_DETECTION_BOX` asks for pixel boxes."""
    raw = (os.environ.get("SIM_DETECTION_BOX") or "").strip().lower()
    if raw in ("", "off"):
        return False
    if raw == "on":
        return True
    raise ValueError(f"SIM_DETECTION_BOX must be 'on' or 'off'; got {raw!r}")


# 3.374.A: a target whose top meets the lidar's plane (the Rover's running
# shoes, 2026-12-10): its returns hit and miss frame to frame. Off unless
# `SIM_LIDAR_GRAZE` names the labels ("shoes,red backpack"); a named label
# stands at the plane (never low, whatever `object_heights` says). Per scan
# its top is in the plane with probability GRAZE_SCAN_P; on such a scan each
# beam that reaches it returns with GRAZE_BEAM_P, else passes over to what
# stands behind. Seeded (`SIM_LIDAR_GRAZE_SEED`, default 0). A stand-in, not
# the Rover's rates (3.374 known limits): chosen so that a whole-target
# dropout (about half the scans) and a window that mixes hits and misses
# (most in-plane scans, over five beams) both occur, as the 01:02Z log shows.
GRAZE_SCAN_P = 0.5
GRAZE_BEAM_P = 0.7
_GRAZE_PARSED: dict = {}


class LowObjectDetector:
    """A stand-in for the hazard detector (3.74 part A): the sim's
    detections are ground truth (1.12), and a real detector is not. For
    objects under the lidar's plane only, each sighting survives with
    probability `recall`, and each frame carries one spurious low-object
    detection with probability `false_positive` -- at a random bearing in
    the field and 0.5-1.5 m out, labelled like a real hazard, because a
    false box looks like a true one. Seeded, so a sweep repeats.

    The rates are C1's measurement once it exists (3.74); until then 0.8
    and 0.05, the plan's stated placeholder."""

    def __init__(self, recall: float = 0.8, false_positive: float = 0.05,
                 labels=("cable", "sock", "shoe", "toy"), seed: int = 0):
        import random
        self.recall, self.false_positive = float(recall), float(false_positive)
        self.labels = tuple(labels)
        self._rng = random.Random(seed)
        self.missed = self.spurious = 0

    def keep(self) -> bool:
        if self._rng.random() < self.recall:
            return True
        self.missed += 1
        return False

    def spurious_detection(self, fov_rad: float):
        """One false box for this frame, or None."""
        if self._rng.random() >= self.false_positive:
            return None
        self.spurious += 1
        half = math.degrees(fov_rad) / 2
        return {"label": self._rng.choice(self.labels),
                "bearing_deg": round(self._rng.uniform(-half, half), 2) + 0.0,   # never -0.0
                "distance_m": round(self._rng.uniform(0.5, 1.5), 3)}


class CameraRangeError:
    """3.358.A: the camera's floor-cast range error, as a stated model. On
    the Rover a hazard's place is its box's bottom cast onto the floor plane
    from the commanded, unmeasured pitch (`brain/floor_eye.py`), so an error
    of a degree in pitch moves a point at 2-3 m by tens of centimetres and a
    point at 0.5 m by a few. Here each frame's detection of a named label
    gets its true range re-cast through a pitch error drawn from N(0,
    `pitch_sigma_deg`): r' = h / tan(atan(h / r) - e). A cast that meets no
    floor (at or above the horizon) or lands past `max_range_m` is not
    reported, as the floor eye reports none. Seeded; drawn in call order, so
    an in-process sweep repeats and a live robot server, whose frames are
    asked for by more than one caller, does not (as `lidar_beam_solid`).

    Simplified: the range is cast from the robot's centre, not the lens a
    few centimetres ahead of it. The sigma is a stand-in, not the Rover's:
    3.357's recorded gym frames measure it once they exist (3.358 part E)."""

    def __init__(self, labels, pitch_sigma_deg: float = 1.0, height_m: float = None,
                 max_range_m: float = None, seed: int = 0):
        import random
        sigma = float(pitch_sigma_deg)
        if not (math.isfinite(sigma) and sigma >= 0.0):
            raise ValueError(f"pitch_sigma_deg must be finite and >= 0; got {pitch_sigma_deg!r}")
        self.labels = frozenset(labels)
        self.pitch_sigma_deg = sigma
        self.height_m = CAMERA_Z_M if height_m is None else float(height_m)
        self.max_range_m = FLOOR_RANGE_REACH_M if max_range_m is None else float(max_range_m)
        self._rng = random.Random(f"camera-range-{seed}")
        self.cast_n = self.dropped = 0

    def cast(self, true_m: float) -> Optional[float]:
        """The range a floor cast reports for a thing `true_m` away, or None."""
        e = math.radians(self._rng.gauss(0.0, self.pitch_sigma_deg)) if self.pitch_sigma_deg else 0.0
        depression = math.atan2(self.height_m, max(true_m, 1e-6)) - e
        self.cast_n += 1
        if depression <= 0.0:
            self.dropped += 1
            return None
        r = self.height_m / math.tan(depression)
        if r > self.max_range_m:
            self.dropped += 1
            return None
        return round(r, 3)


class CommandDrop:
    """3.369.A: lost motion commands, as a stated model. Sim time is cut into
    `period_s` windows (the robot server's 20 Hz wheel loop); in a window
    drawn as dropped, with probability `p`, the body neither drives nor
    turns, as if that period's command never reached the board. Each
    window's draw is seeded by its index, so it is the same however often,
    and by whom, the world is moved within it.

    A stand-in: the rate is not the Rover's (nothing has measured it), and
    a lost frame on the Rover leaves the previous setpoint running until the
    next frame or the 200 ms heartbeat, where here the body holds still.
    `MockRobot.step()` asks once a step, at the step's start, and treats a
    lost period as a tick with no command: the encoders count nothing, and
    that step's result is not `blocked`, a slip (`slip_low`) or a step's hold.

    That holds for `step()` only. **Known fault (3.369.J):** a lost period
    ends a whole verb. `carry_out_verb()` (`robot/interface.py`) reads one
    period without motion as `stalled`, "the body did not move", on the
    simulator's path, where the Rover's gives it a 0.6 s window."""

    def __init__(self, p: float, period_s: float = 0.05, seed: int = 0):
        p, period_s = float(p), float(period_s)
        if not (math.isfinite(p) and 0.0 <= p <= 1.0):
            raise ValueError(f"a drop probability is in [0, 1]; got {p!r}")
        if not (math.isfinite(period_s) and period_s > 0.0):
            raise ValueError(f"a drop period is finite and > 0; got {period_s!r}")
        self.p, self.period_s, self.seed = p, period_s, seed
        self._last = None             # (window, dropped)
        self.dropped_windows = 0

    def dropped(self, sim_time: float) -> bool:
        window = int(math.floor(sim_time / self.period_s + 1e-9))
        last = self._last
        if last is not None and last[0] == window:
            return last[1]
        import random
        out = self.p > 0.0 and random.Random(f"command-drop-{self.seed}-{window}").random() < self.p
        self._last = (window, out)
        if out:
            self.dropped_windows += 1
        return out


def _nearest_cardinal(angle_rad: float) -> Heading:
    """The cardinal `Heading` closest to a `theta`.

    Only the `heading` convenience property reads it now -- nothing that
    DECIDES anything rounds an angle to a compass point any more.
    """
    compass = math.degrees(angle_rad + math.pi / 2) % 360.0
    return [Heading.N, Heading.E, Heading.S, Heading.W][int(round(compass / 90.0)) % 4]


class GridWorld:
    """
    A small labeled house. `layout` is a list of strings, one per row.
    `rooms` maps a room name to the set of (x, y) floor cells that belong
    to it. `objects` maps (x, y) -> object label (e.g. "red backpack").

    **No longer a dataclass, as of R0**, because `robot_x`, `robot_y` and
    `heading` are now *views* of the continuous pose rather than the state
    itself -- and a field and a property cannot share a name. The
    constructor signature is unchanged, so every caller and every test
    that builds a world by cell and cardinal heading still does.
    """

    # The chassis rectangle this world collides, half-length and half-width
    # in cells less the skin: the simulated Rover's (module constants) unless
    # `set_outline()` gives this world another body's (Y9, 3.294: the
    # conformance suite simulates a test body at its TRUE size).
    outline_half_length = OUTLINE_HALF_LENGTH
    outline_half_width = OUTLINE_HALF_WIDTH

    def set_outline(self, length_m: float, width_m: float) -> None:
        """Collide a chassis of this outer size from now on (the same skin
        and cell as the Rover's). Only for a world nothing else is stepping:
        a test harness's, before its first move. A size that is not finite
        or not larger than the skin each way is refused: it would invert the
        rectangle, and a body that cannot touch anything tests nothing."""
        for v in (length_m, width_m):
            if not (math.isfinite(v) and v * 100.0 > 2 * OUTLINE_SKIN_CM):
                raise ValueError(f"an outline is finite and larger than its skin, got "
                                 f"{length_m!r} x {width_m!r} m")
        self.outline_half_length = (length_m * 50.0 - OUTLINE_SKIN_CM) / (OUTLINE_CELL_M * 100)
        self.outline_half_width = (width_m * 50.0 - OUTLINE_SKIN_CM) / (OUTLINE_CELL_M * 100)

    def __init__(
        self,
        layout: list,
        rooms: dict,
        objects: dict = None,
        robot_x: int = 1,
        robot_y: int = 1,
        heading: Heading = Heading.N,
        pan: int = 0,  # -1 = looking left, 0 = center, 1 = looking right
        log: list = None,
        x: float = None,
        y: float = None,
        theta: float = None,
        movers: list = None,
        object_heights: dict = None,
    ):
        self.layout = layout
        self.rooms = rooms
        self.objects = {} if objects is None else objects
        # 3.74: label -> height in metres, for the objects that have one.
        # By LABEL, not by cell, so `move_object()` and the split sim's
        # shared state (which carries cells and labels) need not know.
        # A label with no height is tall, as every object was before.
        self.object_heights = dict(object_heights or {})
        # 3.74: a `LowObjectDetector`, or None for ground truth (the default).
        self.low_detector = None
        # 3.358.A: label -> the label the detector reports for it (the gym's
        # dumbbells read as "toy car"), and a `CameraRangeError` for the
        # labels it names. Empty and None (the default): detections as before.
        self.detect_as = {}
        self.camera_range_error = None
        # 3.369.A: the body turns `turn_shortfall` of what its wheels count
        # (1.0, the default: all of it), and a `CommandDrop` loses whole
        # command periods (None, the default: none). Both off: motion as
        # before, to the bit.
        self.turn_shortfall = 1.0
        self.command_drop = None
        # 3.30: the sim's own clock, in seconds, advanced by whoever lets
        # time pass (`MockRobot.step()`, the robot server's idle ticks).
        # Nothing reads it but the movers, so a world without movers is
        # unchanged by it to the last bit.
        self.sim_time = 0.0
        self.movers = []
        # 3.234.A: continuous disc movers (`sim.movers.DiscMover`), opt-in
        # and apart from `movers`/`objects`. `_discs` is their placed discs
        # as one tuple, REBOUND (never mutated) by `advance_time()`, for the
        # same reason as `objects`: the scan reads it from another thread.
        self.disc_movers = []
        self._discs = ()
        # Bounded (3.76 M1): every depth grid, distance read and frame lands
        # here -- 20 Hz under the wheel loop's vet, for the life of a robot
        # server -- and only tests read it.
        self.log = collections.deque(maxlen=LOG_KEEP) if log is None else log
        self.pan = pan
        self.height = len(self.layout)
        self.width = len(self.layout[0])

        # The state of record. Cell units and radians, both continuous.
        # `robot_x`/`robot_y`/`heading` seed them through the compatibility
        # properties below, so "cell 2" means "the centre of cell 2" and a
        # cardinal heading means its exact angle -- which is what keeps a
        # world built the old way bit-identical to the one this replaces.
        self.robot_x = robot_x
        self.robot_y = robot_y
        self.heading = heading

        # ...and the continuous overrides win, for a caller that has a real
        # pose and should not have to round it to say so.
        if x is not None:
            self.x = x
        if y is not None:
            self.y = y
        if theta is not None:
            self.theta = renderer.normalize_angle(theta)

        for mover in movers or ():
            self.add_mover(mover)

    def __repr__(self):  # pragma: no cover - debugging convenience
        return (f"GridWorld({self.width}x{self.height}, x={self.x:.3f}, "
                f"y={self.y:.3f}, heading_deg={self.heading_deg:.1f}, "
                f"pan={self.pan})")

    # ---------- the pose, both ways of reading it ----------
    #
    # `x`/`y`/`theta` are the truth. The three properties below are the
    # cell-and-cardinal view of it, kept because a great deal of this
    # project legitimately thinks in cells: `sim/maps/starter_house.py`
    # places the robot in one, `brain/agent.py`'s frontier preference reads
    # `position`/`facing` off the frame (and `PLAN-sim-hardening.md` 2.2
    # says to leave that alone), `room_at()` is keyed by cell, and
    # `MockWorld`'s occupancy grid has cells for its whole reason to exist.
    #
    # The getters FLOOR and the setters snap to the centre of the named
    # cell, which is lossy on purpose: `world.robot_x += 1` is a statement
    # about cells and has no opinion about where in the cell to land, so
    # the only non-arbitrary answer is the middle of it.

    @property
    def robot_x(self) -> int:
        return int(math.floor(self.x))

    @robot_x.setter
    def robot_x(self, cell: int):
        self.x = cell + 0.5

    @property
    def robot_y(self) -> int:
        return int(math.floor(self.y))

    @robot_y.setter
    def robot_y(self, cell: int):
        self.y = cell + 0.5

    @property
    def heading(self) -> Heading:
        """The nearest cardinal heading to `theta`.

        Lossy, and every consumer of it is a consumer that was already
        cardinal-only. Anything that wants the real answer reads
        `heading_deg` or `theta` -- `MockWorld.get_pose()` and
        `MockRobot.get_odometry()` both now do.
        """
        return _nearest_cardinal(self.theta)

    @heading.setter
    def heading(self, heading: Heading):
        self.theta = heading.angle_rad()

    @property
    def heading_deg(self) -> float:
        """The body heading as a compass bearing in [0, 360) -- the
        convention every other angle in this project uses."""
        return math.degrees(self.theta + math.pi / 2) % 360.0

    @property
    def solid_cells(self) -> frozenset:
        """Cells an object stands in -- obstacles to anything that senses or
        moves, since 2026-09-26 (`PLAN-ros-alignment.md` 3.9: "objects must
        be treated as solid to emulate the real world"). A real backpack
        stops a robot and returns a lidar beam; until then the robot drove
        onto it and lost it under its own footprint.

        3.234.A: with a disc mover placed, the set also carries its disc
        (`renderer.SolidWithDiscs`), which every ray cast and the chassis
        check stop at. With none, the plain frozenset, to the bit."""
        discs = self._discs
        if discs:
            return renderer.SolidWithDiscs(self.objects, discs)
        return frozenset(self.objects)

    # 3.237.A: the commanded tilt (up positive, 3.220.C; `MockRobot.tilt_deg`
    # reads and writes it here) and the mount's pitch, down positive.
    camera_tilt_deg = 0.0
    camera_mount_pitch_deg = CAMERA_MOUNT_PITCH_DEG

    def floor_in_view(self, px: float, py: float) -> bool:
        """Whether the floor point (`px`, `py`), in cells, is inside the
        camera's vertical field at its pitch (the mount less the tilt). For
        a pitched pinhole camera a floor point's vertical angle off the axis
        is atan(h / f) - pitch, where f is its distance from the lens ALONG
        the camera's horizontal axis -- the sideways offset does not enter
        (review). Nearer than the field's lower edge, or past its upper edge
        when that edge points below the horizon, the floor is not in the
        picture, and neither is a low thing lying there (3.237.A)."""
        cell_m = 0.30
        body, view = self.theta, self.view_angle()
        lx = (self.x + CAMERA_PAN_X_M / cell_m * math.cos(body)
              + CAMERA_LENS_X_M / cell_m * math.cos(view))
        ly = (self.y + CAMERA_PAN_X_M / cell_m * math.sin(body)
              + CAMERA_LENS_X_M / cell_m * math.sin(view))
        forward_m = ((px - lx) * math.cos(view) + (py - ly) * math.sin(view)) * cell_m
        if forward_m <= 0.0:
            return False                     # behind the lens
        depression = math.degrees(math.atan2(CAMERA_Z_M, forward_m))
        pitch = self.camera_mount_pitch_deg - self.camera_tilt_deg
        half = CAMERA_VFOV_DEG / 2.0
        return pitch - half <= depression <= pitch + half

    @property
    def low_cells(self) -> frozenset:
        """Cells holding an object lower than the lidar's plane (3.74): a
        shoe, a sock, a cable. Solid to the body -- driving onto one is a
        contact -- but under every beam, so the scan, the map built from it
        and the camera's level row do not see it. Only the depth camera's
        floor band (`MockRobot.get_depth_grid()["floor"]`) does."""
        heights = self.object_heights
        if not heights:
            return frozenset()
        # Cached against the dict itself: `objects` is replaced, never
        # mutated (3.30), so the same dict means the same cells. The fake
        # lidar asks once per beam, 4,500 times a second (3.74 review).
        objects = self.objects
        graze = self._graze_labels()
        cached = getattr(self, "_low_cache", None)
        if cached is None or cached[0] is not objects or cached[3] != graze:
            # 3.374.A: a grazing label stands at the plane, so it is not low.
            low = frozenset(cell for cell, name in objects.items()
                            if heights.get(name, math.inf) < LIDAR_Z_M and name not in graze)
            cached = self._low_cache = (objects, low, frozenset(objects) - low, graze)
        return cached[1]

    @staticmethod
    def _graze_labels() -> frozenset:
        """3.374.A: the labels `SIM_LIDAR_GRAZE` names (empty: off). Parsed
        once per value: `low_cells` asks on every beam of the fake lidar."""
        raw = os.environ.get("SIM_LIDAR_GRAZE") or ""
        got = _GRAZE_PARSED.get(raw)
        if got is None:
            got = _GRAZE_PARSED[raw] = frozenset(s.strip() for s in raw.split(",") if s.strip())
        return got

    @property
    def graze_cells(self) -> frozenset:
        """3.374.A: cells holding an object whose top meets the lidar's plane
        (`SIM_LIDAR_GRAZE`): solid to the body and the planner, flickering
        in the scan (`lidar_beam_solid`), and under the camera's level row."""
        graze = self._graze_labels()
        if not graze:
            return frozenset()
        return frozenset(c for c, n in self.objects.items() if n in graze)

    def lidar_beam_solid(self):
        """3.374.A: for one scan, a callable giving each beam's solid set in
        turn, or None when no grazing object stands in the world (every
        beam sees `lidar_solid_cells`, as before, and no draw is made). Per
        scan each grazing cell's top is in the plane with GRAZE_SCAN_P; per
        beam an in-plane cell returns with GRAZE_BEAM_P. Seeded and held on
        the world, drawn in call order: an in-process sweep (one thread)
        repeats; a robot server's scans, read from its threadpool, do not
        (review). The SLAM ring (`MockWorld`) does not flicker: its map
        holds the cell solid (3.374 known limits)."""
        graze = self.graze_cells
        if not graze:
            return None
        import random
        seed = os.environ.get("SIM_LIDAR_GRAZE_SEED") or "0"
        held = getattr(self, "_graze_rng", None)
        if held is None or held[0] != seed:
            held = self._graze_rng = (seed, random.Random(f"lidar-graze-{seed}"))
        rng = held[1]
        full = self.lidar_solid_cells
        cells = sorted(graze)
        in_plane = [c for c in cells if rng.random() < GRAZE_SCAN_P]
        discs = self._discs
        base = frozenset(full) - graze
        memo = {}

        def beam():
            hits = tuple(c for c in in_plane if rng.random() < GRAZE_BEAM_P)
            got = memo.get(hits)
            if got is None:
                got = base | frozenset(hits)
                if discs:
                    got = renderer.SolidWithDiscs(got, discs)
                memo[hits] = got
            return got
        return beam

    @property
    def camera_level_cells(self) -> frozenset:
        """What the depth camera's level row ranges: the lidar's plane less
        a grazing object (3.374.A: the lens is above its top). The same set
        as `lidar_solid_cells` when `SIM_LIDAR_GRAZE` is off."""
        graze = self.graze_cells
        if not graze:
            return self.lidar_solid_cells
        full = self.lidar_solid_cells
        discs = self._discs
        kept = frozenset(full) - graze
        return renderer.SolidWithDiscs(kept, discs) if discs else kept

    @property
    def lidar_solid_cells(self) -> frozenset:
        """`solid_cells` less `low_cells`: what a beam in the lidar's plane
        can hit (3.74). The same set as `solid_cells` in a house with no
        heights, which is every house but `complex_house_hazards`."""
        if not self.low_cells:
            return self.solid_cells
        discs = self._discs
        if discs:
            return renderer.SolidWithDiscs(self._low_cache[2], discs)
        return self._low_cache[2]

    # ---------- things that move (PLAN-ros-alignment.md 3.30) ----------
    #
    # `objects` is REPLACED, never mutated in place: the robot server reads
    # the scan on its threadpool while the wheel loop steps the world, and
    # iterating a dict another thread is resizing raises. Rebinding an
    # attribute is atomic, so a reader holds either the old dict or the new.

    def _turning_circle_cells(self) -> float:
        return math.hypot(self.outline_half_length, self.outline_half_width)

    def describe_objects(self) -> dict:
        """Every object, movers marked, and the sim clock -- what
        `GET /sim/objects` serves. Here rather than in the route so the
        body served from another process (`sim/body_server.py`, 3.36)
        answers with the same code."""
        objects, movers = self.objects, {m.cell for m in self.movers}
        return {
            "sim_time_s": round(self.sim_time, 3),
            "objects": [{"x": x, "y": y, "name": name, "mover": (x, y) in movers}
                        for (x, y), name in sorted(objects.items())],
        }

    def move_object(self, src, dst) -> None:
        """Move the object at cell `src` to cell `dst` -- furniture someone
        rearranged. Seen by everything at once: there is nothing to refresh.

        Refused (ValueError) onto a wall, onto another object, onto the
        robot's turning circle (that would put the robot inside it), or for
        a mover, which walks its own path."""
        src, dst = tuple(src), tuple(dst)
        if src not in self.objects:
            raise ValueError(f"no object at {src}")
        if any(m.cell == src for m in self.movers):
            raise ValueError(f"{self.objects[src]!r} at {src} is a mover; it walks its own path")
        if not self._is_passable(*dst):
            raise ValueError(f"{dst} is not floor")
        if dst in self.objects:
            raise ValueError(f"{dst} already holds {self.objects[dst]!r}")
        if movers_point_to_cell(self.x, self.y, dst) < self._turning_circle_cells():
            raise ValueError(f"{dst} is inside the robot's turning circle")
        objects = dict(self.objects)
        objects[dst] = objects.pop(src)
        self.objects = objects
        self._record(f"MOVED {objects[dst]} {src} -> {dst}")

    def add_mover(self, mover) -> None:
        """Put a `sim.movers.Mover` at the start of its path -- or a
        `sim.movers.DiscMover` (3.234.A), which places itself at its first
        leg."""
        if isinstance(mover, DiscMover):
            self.disc_movers.append(mover)
            return
        for cell in mover.path:
            if not self._is_passable(*cell):
                raise ValueError(f"mover {mover.name!r}: {cell} is not floor")
        if mover.cell in self.objects:
            raise ValueError(f"mover {mover.name!r}: {mover.cell} already holds "
                             f"{self.objects[mover.cell]!r}")
        # The keep-out holds from the first instant, not only from the first
        # hop: a mover placed on the robot would leave it inside an obstacle
        # (found by the 3.30 sweep, which started one there).
        keepout = self._turning_circle_cells() + MOVER_KEEPOUT_M / OUTLINE_CELL_M
        if movers_point_to_cell(self.x, self.y, mover.cell) < keepout:
            raise ValueError(f"mover {mover.name!r}: {mover.cell} is inside the keep-out "
                             "around the robot")
        objects = dict(self.objects)
        objects[mover.cell] = mover.name
        self.objects = objects
        mover.next_hop_at = self.sim_time + mover.start_s + mover.hop_s
        self.movers.append(mover)

    def advance_time(self, dt: float) -> None:
        """Let `dt` seconds of sim time pass: every mover takes the hops
        that fell due. A mover whose next cell is blocked, or inside the
        keep-out around the robot, waits and tries again at its next hop."""
        self.sim_time += dt
        for mover in self.movers:
            while not mover.done and mover.next_hop_at <= self.sim_time + 1e-9:
                mover.next_hop_at += mover.hop_s
                self._hop(mover)
        if self.disc_movers:
            for mover in self.disc_movers:
                mover.advance(self, dt)
            self._discs = tuple(d for d in (m.disc() for m in self.disc_movers) if d)

    def _hop(self, mover) -> None:
        dst = mover.next_cell
        keepout = self._turning_circle_cells() + MOVER_KEEPOUT_M / OUTLINE_CELL_M
        # Never CLOSER to the robot than the keep-out -- or than it already
        # is, when the robot came nearer itself. Stepping past at the same
        # distance, or away, is allowed: the first version waited whenever
        # the next cell was inside the keep-out at all, and a person beside a
        # doorway then froze for good with nav2 waiting on them (3.30's
        # second live run, 5/6). A person keeps walking.
        floor = min(keepout, movers_point_to_cell(self.x, self.y, mover.cell))
        if (dst in self.objects or not self._is_passable(*dst)
                or movers_point_to_cell(self.x, self.y, dst) < floor - 1e-9
                # Not under the chassis either (3.76 M1): a cell no nearer
                # the centre can lie under a corner of the rectangle, and an
                # overlapping pose switches the footprint's checks off.
                or self._footprint_covers(dst)):
            mover.waits += 1
            return
        objects = dict(self.objects)
        del objects[mover.cell]
        objects[dst] = mover.name
        self.objects = objects
        mover.index = (mover.index + 1) % len(mover.path)
        mover.hops += 1

    def view_angle(self) -> float:
        """The angle the CAMERA points along, in `theta`'s convention.

        Body heading plus the pan. The render, the depth grid, the distance
        reading and simulated perception are all cast from this one angle,
        so none of them can disagree about which way the camera points.
        """
        return renderer.normalize_angle(self.theta + self.pan * PAN_ANGLE_RAD)

    # ---------- internal helpers ----------

    def _cell(self, x: int, y: int) -> str:
        if 0 <= y < self.height and 0 <= x < self.width:
            return self.layout[y][x]
        return CELL_WALL

    def _is_passable(self, x: int, y: int) -> bool:
        return self._cell(x, y) in (CELL_FLOOR, CELL_DOOR)

    def room_at(self, x: int, y: int) -> str:
        for room, cells in self.rooms.items():
            if (x, y) in cells:
                return room
        return "unknown"

    def _record(self, event: str):
        self.log.append(event)
        # Y18 (3.309): the servers log INFO always now, and the wheel loop's
        # STOP alone was ~9 lines a second on an idle sim robot server, so
        # the routine events are DEBUG. A contact (BLOCKED) or a moved object
        # (MOVED) is rare and is what a person reads a live run's log for:
        # those stay INFO. `self.log` is the record; no tool parses these.
        logger.log(logging.INFO if event.startswith(("BLOCKED", "MOVED")) else logging.DEBUG,
                   event)

    # ---------- movement ----------

    def translate(self, cells: float, solid: Optional[frozenset] = None) -> float:
        """Drive `cells` along the body heading -- negative is backwards --
        and return how far it actually got, signed, in cells.

        `solid` (3.230.B) replaces `solid_cells` for this one move: the
        simulator's low step passes a set without the steps a push may cross.
        None, every caller but that one, is the long-standing answer.

        **The primitive the whole continuous stack stands on.** `move()`
        below is a thin wrapper for the discrete verb layer, and
        `MockRobot.step()` calls this once per integration sub-step.

        Collision is a single ray in the direction of travel, capped where
        the robot's own front meets the wall:

            allowed = cast_ray(direction) - ROBOT_HALF_CELL

        which is exact enough to be worth stating precisely, because the
        discrete version it replaces had a different failure mode. The old
        one asked "is the next CELL passable", so it could not represent
        being 4cm from a wall at all -- the robot was either in a cell or
        not in it. This one is continuous, and it is deliberately NOT
        `get_depth_grid()`'s conservative reduction (which subtracts a
        further `FPV_STEP` because it is feeding a safety veto and must
        never overstate clearance). Here the same subtraction would leave
        every ordinary one-cell step 1.5cm short of the cell it was aiming
        for and log a collision that did not happen, so instead the
        `TRAVEL_EPS` slack absorbs the ray's overshoot. The robot's CENTRE
        still stops half a cell from the wall face either way, which is the
        invariant that matters: `floor(x), floor(y)` is never a wall.

        **Since 3.18 the chassis rectangle is checked too**
        (`_footprint_limit()`): the ray caps travel head-on, the rectangle
        catches a corner or a side the centre-line misses.
        """
        if cells == 0:
            return 0.0
        if self.command_drop is not None and self.command_drop.dropped(self.sim_time):
            return 0.0                     # 3.369.A: this period's command was lost
        sign = 1.0 if cells > 0 else -1.0
        angle = self.theta if sign > 0 else renderer.normalize_angle(self.theta + math.pi)
        want = abs(cells)
        solid = self.solid_cells if solid is None else solid
        room = renderer.cast_ray(self.layout, self.x, self.y, angle,
                                 solid=solid) - ROBOT_HALF_CELL
        allowed = max(0.0, min(want, room))
        allowed = self._footprint_limit(angle, allowed, solid)
        self.x += math.cos(angle) * allowed
        self.y += math.sin(angle) * allowed
        if allowed < want - TRAVEL_EPS:
            self._record(
                f"BLOCKED at ({self.x:.2f},{self.y:.2f}) after {allowed:.2f} of "
                f"{want:.2f} cells while moving "
                f"{'forward' if sign > 0 else 'backward'}"
            )
        return sign * allowed

    def _footprint_covers(self, cell: tuple) -> bool:
        """Whether the chassis, where it stands, would overlap `cell` were it
        solid (a mover's next hop, 3.76 M1). Never by swapping `objects`:
        the scan reads it from another thread."""
        # Walls left out (round 1): a chassis clipping one (a pivot into a
        # corner) read every cell as covered, and froze every mover.
        return self.footprint_overlaps(self.x, self.y, solid=frozenset((cell,)), walls=False)

    def footprint_overlaps(self, x: float, y: float,
                           solid: Optional[frozenset] = None, walls: bool = True) -> bool:
        """Whether the chassis rectangle, at (x, y) and the current heading,
        overlaps a wall (unless `walls` is False) or a solid object (`solid`,
        default every object's cell) -- separating axes, touching allowed."""
        ux, uy = math.cos(self.theta), math.sin(self.theta)
        nx, ny = -uy, ux
        hl, hw = self.outline_half_length, self.outline_half_width
        corners = [(x + ux * a + nx * b, y + uy * a + ny * b)
                   for a, b in ((hl, hw), (hl, -hw), (-hl, -hw), (-hl, hw))]
        xs = [c[0] for c in corners]
        ys = [c[1] for c in corners]
        c_u, c_n = x * ux + y * uy, x * nx + y * ny
        solid = self.solid_cells if solid is None else solid
        # 3.234.A: a disc mover's disc, against the same rectangle.
        for px, py, r in getattr(solid, "discs", ()):
            a, b = (px - x) * ux + (py - y) * uy, (px - x) * nx + (py - y) * ny
            if math.hypot(max(abs(a) - hl, 0.0), max(abs(b) - hw, 0.0)) < r:
                return True
        for cy in range(math.floor(min(ys)), math.floor(max(ys)) + 1):
            for cx in range(math.floor(min(xs)), math.floor(max(xs)) + 1):
                if (cx, cy) not in solid and not (
                        walls and renderer._cell_at(self.layout, cx, cy) == CELL_WALL):
                    continue
                if max(xs) <= cx or min(xs) >= cx + 1 or max(ys) <= cy or min(ys) >= cy + 1:
                    continue
                square = ((cx, cy), (cx + 1, cy), (cx + 1, cy + 1), (cx, cy + 1))
                pu = [px * ux + py * uy for px, py in square]
                pn = [px * nx + py * ny for px, py in square]
                if max(pu) <= c_u - hl or min(pu) >= c_u + hl:
                    continue
                if max(pn) <= c_n - hw or min(pn) >= c_n + hw:
                    continue
                return True
        return False

    def _footprint_limit(self, angle: float, allowed: float,
                         solid: Optional[frozenset] = None) -> float:
        """Cap a translation of `allowed` cells along `angle` where the
        chassis rectangle would first touch something.

        **A pose already overlapping is exempt** -- a map that starts the
        robot inside furniture, or a pivot into a corner (rotation is never
        blocked), must not freeze it for good. It can always move; the
        rectangle only refuses motion from a clean pose into contact.
        """
        if allowed <= 0 or self.footprint_overlaps(self.x, self.y, solid=solid):
            return allowed
        dx, dy = math.cos(angle), math.sin(angle)
        done = 0.0
        while done < allowed:
            step_to = min(allowed, done + OUTLINE_CHECK_CELLS)
            if self.footprint_overlaps(self.x + dx * step_to, self.y + dy * step_to, solid=solid):
                lo, hi = done, step_to
                for _ in range(16):
                    mid = (lo + hi) / 2
                    if self.footprint_overlaps(self.x + dx * mid, self.y + dy * mid, solid=solid):
                        hi = mid
                    else:
                        lo = mid
                return lo
            done = step_to
        return allowed

    def rotate(self, delta_rad: float, solid: Optional[frozenset] = None) -> float:
        """Pivot in place by `delta_rad`, and return it.

        Positive is a turn to the robot's RIGHT -- see the module docstring
        on why that is `theta` increasing on a y-down grid. Returns what
        was actually turned: since 3.19 a pivot stops where the chassis
        rectangle would first touch something (its corners sweep beyond its
        sides -- "pivots within its own footprint" was true of a circle).
        `solid` as in `translate()` (3.230.B: a turn is never held by a
        low step).
        """
        if delta_rad == 0:
            return 0.0
        if self.command_drop is not None and self.command_drop.dropped(self.sim_time):
            return 0.0                     # 3.369.A: this period's command was lost
        k = self.turn_shortfall
        if k != 1.0:
            # 3.369.A: the body turns k of the asked turn; the wheels count
            # all of it (the Rover turns about 0.45 of what they report).
            return self._turn(delta_rad * k, solid) / k
        return self._turn(delta_rad, solid)

    def _turn(self, delta_rad: float, solid: Optional[frozenset]) -> float:
        """`rotate()`'s pivot itself: turn the body by `delta_rad`, stopped
        where the chassis would first touch; return what it turned."""
        # 3.19: the rectangle's corners reach past its sides, so a pivot
        # CAN hit something. From a clean pose, stop where it would first
        # touch; a pose already in contact is exempt, as in translate().
        if not self.footprint_overlaps(self.x, self.y, solid=solid):
            start = self.theta
            self.theta = renderer.normalize_angle(start + delta_rad)
            if self.footprint_overlaps(self.x, self.y, solid=solid):
                lo, hi = 0.0, 1.0
                for _ in range(16):
                    mid = (lo + hi) / 2
                    self.theta = renderer.normalize_angle(start + delta_rad * mid)
                    if self.footprint_overlaps(self.x, self.y, solid=solid):
                        hi = mid
                    else:
                        lo = mid
                self.theta = renderer.normalize_angle(start + delta_rad * lo)
                self._record(f"BLOCKED turning at ({self.x:.2f},{self.y:.2f}) after "
                             f"{math.degrees(delta_rad * lo):.1f} of {math.degrees(delta_rad):.1f} deg")
                return delta_rad * lo
            return delta_rad
        self.theta = renderer.normalize_angle(self.theta + delta_rad)
        return delta_rad

    # `move(cells)` used to live here and is **deleted at R0** for the same
    # reason as `Heading.turn_left()` above: `MockRobot` reaches the pose
    # through `translate()` one integration sub-step at a time, so a
    # whole-cells wrapper was a second path from a command to a position with
    # nobody calling it. The MOVE log line it wrote is now written by
    # `MockRobot.verb_done()`, which is where the request it reports
    # originates.

    def turn_left(self, degrees: float = 90.0) -> dict:
        """Pivot left. Defaults to the cardinal 90 every caller used before
        R0, so a world driven a quarter-turn at a time still lands exactly
        on a cardinal heading and `heading` stays lossless there."""
        self.rotate(-math.radians(degrees))
        self._record(f"TURN_LEFT degrees={degrees} heading={self.heading.name} "
                     f"heading_deg={self.heading_deg:.1f}")
        return {"heading": self.heading.name, "heading_deg": self.heading_deg}

    def turn_right(self, degrees: float = 90.0) -> dict:
        self.rotate(math.radians(degrees))
        self._record(f"TURN_RIGHT degrees={degrees} heading={self.heading.name} "
                     f"heading_deg={self.heading_deg:.1f}")
        return {"heading": self.heading.name, "heading_deg": self.heading_deg}

    # ---------- camera pan ----------

    def look_left(self) -> dict:
        self.pan = -1
        self._record("LOOK_LEFT")
        return {"pan": self.pan}

    def look_right(self) -> dict:
        self.pan = 1
        self._record("LOOK_RIGHT")
        return {"pan": self.pan}

    def look_center(self) -> dict:
        self.pan = 0
        self._record("LOOK_CENTER")
        return {"pan": self.pan}

    # ---------- sensing ----------

    def distance_ahead(self, max_range: int = 10, front_cells: float = ROBOT_HALF_CELL) -> int:
        """Cells of free space in the direction the camera/sensor is
        currently facing (`view_angle()`), capped at max_range and rounded
        DOWN: never more room than there is (3.446, fault c; it was rounded
        to the nearest, and read up to 30 cm far).

        `front_cells` is how far ahead of the robot's centre the count
        starts: its own half cell, or half the body's length if that is more
        (`MockRobot.get_distance()`).

        A ray now, not a cell walk -- otherwise a robot standing at 47
        degrees would be answered about a cardinal direction it is not
        facing, which is exactly the mismatch that made `brain/goal_pose.py`
        untestable (P25). The answer is still an integer number of cells,
        because `get_distance()` has always spoken in cells x 30cm and the
        safety collar's thresholds were measured against that.

        The cast is `get_depth_grid()`'s, for the reason that matters most
        about these two numbers: they are the two candidates
        `robot/safety.py`'s veto chooses between (M3). That docstring says
        how far apart they may be. On an axis-aligned wall from a cell
        centre this returns exactly the free-cell count the old walk did.
        """
        raw = renderer.cast_ray_exact(self.layout, self.x, self.y, self.view_angle(),
                                      solid=self.camera_level_cells)
        # 1e-9: a wall exactly n cells off stays n, whatever the last float bit.
        dist = max(0, min(int(max_range), math.floor(raw - front_cells + 1e-9)))
        view_deg = math.degrees(self.view_angle() + math.pi / 2) % 360.0
        self._record(f"DISTANCE view_deg={view_deg:.1f} dist={dist}")
        return dist

    def frame_description(self) -> dict:
        """What the simulated camera PERCEIVES, as opposed to what it shows.

        Two fields, and both are the simulator standing in for perception
        that a real robot gets from a model:

        * `room` -- the room the robot is standing in. `MissionMemory` keys
          its room bookkeeping off this and the contract requires it
          (`tests/test_robot_contract.py`). A camera-only backend answers
          "unknown" and a vision policy backfills a guess; the sim knows.
        * `objects_visible` -- what a detector would report in this frame.
          `PLAN-onboard-perception.md` 1.12 forbids running the real
          detector on a raycaster render, so the sim reports ground truth
          instead -- the same move `MockWorld` makes for the lidar.

        **What used to be here and is gone** (`PLAN-ros-alignment.md`):
        `position` (a grid cell), `facing` (a cardinal letter),
        `free_space_cells` and `doorway_ahead` (a cell walk along that
        cardinal). All four were answers a real robot cannot give in that
        form. The pose now comes from `WorldInterface.get_pose()` in metres
        and degrees, and clearance from `get_depth_grid()` in centimetres --
        the two places a real robot will get them from.

        **Visibility is continuous and range-limited.** The old version
        looked exactly three cells straight down a cardinal direction, so an
        object at 45 degrees was invisible from every pose. This asks the
        renderer which objects are inside the field of view and not behind
        a wall -- the same test that decides whether they are DRAWN -- and
        keeps those within `SIM_PERCEPTION_RANGE_CELLS`. A picture that
        shows the backpack and a perception field that denies it would be
        exactly the disagreement the renderer was ported to Python to end.
        """
        # Everything in the picture, beyond the robot's own footprint (an
        # object sharing its cell is underneath it, and the renderer's own
        # test -- angle to a point at distance zero -- calls it dead ahead).
        # 3.237.A: a low thing only where the camera's view meets the floor,
        # as in `detections` (review).
        low = self.low_cells
        in_view = [
            obj
            for obj in reversed(renderer._visible_objects(
                self.layout, self.objects, self.x, self.y, self.view_angle()))
            if ROBOT_HALF_CELL < obj["dist"] <= renderer.FPV_MAX_DIST
            and (obj["cell"] not in low
                 or self.floor_in_view(obj["cell"][0] + 0.5, obj["cell"][1] + 0.5))
        ]
        frame = {
            "room": self.room_at(self.robot_x, self.robot_y),
            # Where the camera points relative to the body, clockwise -- the
            # field a real frame carries (1.15.3) and `get_depth_grid()`
            # already publishes. `detections` bearings are off the CAMERA
            # axis, so without this a peek's detections read as if dead
            # ahead of the body (3.46: the inventory placed them 90 deg off).
            "pan_deg": round(math.degrees(self.pan * PAN_ANGLE_RAD), 4),
            # Close enough to count as FOUND -- the rule-based policy's
            # arrival test, see SIM_PERCEPTION_RANGE_CELLS.
            "objects_visible": [obj["name"] for obj in in_view
                                if obj["dist"] <= SIM_PERCEPTION_RANGE_CELLS],
            # Every object IN THE PICTURE with where it is (R1): bearing off
            # the camera axis, positive to the right, and range in metres.
            # Out to the renderer's own horizon rather than the 3-cell
            # "found" radius above -- a detector reports what the frame
            # shows, and the corpus walks detect targets from across a room,
            # not from 90cm. The first cut used the 3-cell cap and the tier
            # never saw a target it had to approach. This
            # is 1.12's "the sim synthesises detections from grid truth",
            # built at last -- what a detector's box would give the tier on
            # a real frame, read off the geometry the picture was drawn from
            # so the two cannot disagree. `brain/perceive.py`'s
            # `FrameReportedPipeline` is the only consumer; nothing on the
            # hardware path reads it, because nothing there has it.
            # 3.32: the bearing is the centre of what the camera can SEE of
            # the object (`renderer.visible_bearing`), as a detector's box
            # would be, and an object no ray reaches is not reported.
            "detections": self._detections(),
        }
        # 3.374.A: `SIM_OBJECTS_VISIBLE=off` empties the 0.9 m "found" list,
        # as a real camera has none, so a live find ends `found` only by
        # arrival (the first live run ended `found` 3.2 m off by it).
        if detection_box_on():
            frame["image_size"] = [float(SIM_BOX_IMAGE[0]), float(SIM_BOX_IMAGE[1])]
        shown = (os.environ.get("SIM_OBJECTS_VISIBLE") or "").strip().lower()
        if shown == "off":
            frame["objects_visible"] = []
        elif shown not in ("", "on"):
            # Review: a misspelt value would silently keep the 0.9 m rule.
            raise ValueError(f"SIM_OBJECTS_VISIBLE must be 'on' or 'off'; got {shown!r}")
        self._record(f"FRAME {frame}")
        return frame

    def _floor_range_m(self, true_m: float) -> Optional[float]:
        """3.365: a stand-in for the camera's floor-contact range
        (`brain/floor_eye.py` `floor_contact`) of a thing under the lidar's
        plane: the true range times (1 + N(0, sigma)), seeded, nothing past
        the camera's floor reach. Off (None) unless `SIM_FLOOR_RANGE_SIGMA`
        is set, so every other run's frames are as before. The sigma is a
        stand-in, not the Rover's (3.365 known limits)."""
        import os
        raw = os.environ.get("SIM_FLOOR_RANGE_SIGMA") or None
        if raw is None or true_m > FLOOR_RANGE_REACH_M:
            return None
        held = getattr(self, "_floor_rng", None)
        if held is None or held[0] != raw:
            import random
            try:
                sigma = float(raw)
            except ValueError:
                raise ValueError(f"SIM_FLOOR_RANGE_SIGMA must be a number; got {raw!r}") from None
            held = self._floor_rng = (raw, sigma, random.Random(
                f"floor-range-{os.environ.get('SIM_FLOOR_RANGE_SEED') or '0'}"))
        return round(max(0.0, true_m * (1.0 + held[2].gauss(0.0, held[1]))), 3)

    def _detection_box(self, cell: tuple, name: str, bearing_rad: float) -> list:
        """3.374.B: the pixel box (x1, y1, x2, y2) a detector would draw round
        the object in `cell`, seen at `bearing_rad` off the camera's axis
        (SIM_DETECTION_BOX's note)."""
        cell_m = 0.30
        w, h = SIM_BOX_IMAGE
        f = (w / 2.0) / math.tan(renderer.FPV_FOV / 2.0)
        body, view = self.theta, self.view_angle()
        lx = (self.x + CAMERA_PAN_X_M / cell_m * math.cos(body)
              + CAMERA_LENS_X_M / cell_m * math.cos(view))
        ly = (self.y + CAMERA_PAN_X_M / cell_m * math.sin(body)
              + CAMERA_LENS_X_M / cell_m * math.sin(view))
        nx = min(max(lx, cell[0]), cell[0] + 1.0)
        ny = min(max(ly, cell[1]), cell[1] + 1.0)
        near_m = math.hypot(nx - lx, ny - ly) * cell_m
        forward_m = ((nx - lx) * math.cos(view) + (ny - ly) * math.sin(view)) * cell_m
        if name in self._graze_labels():
            height = LIDAR_Z_M
        else:
            height = float((self.object_heights or {}).get(name, SIM_BOX_DEFAULT_H_M))
        p = math.radians(self.camera_mount_pitch_deg - self.camera_tilt_deg)

        def row(drop_m: float) -> float:
            """The image row of a point `drop_m` below the lens at the near face."""
            z = forward_m * math.cos(p) + drop_m * math.sin(p)
            y = -forward_m * math.sin(p) + drop_m * math.cos(p)
            if z <= 1e-6:
                return float(h) if y > 0 else 0.0
            return min(float(h), max(0.0, h / 2.0 + f * y / z))
        def row_at(fwd: float, drop_m: float) -> float:
            nonlocal forward_m
            keep, forward_m = forward_m, fwd
            try:
                return row(drop_m)
            finally:
                forward_m = keep
        bottom = row(CAMERA_Z_M) if forward_m > 0.0 else float(h)
        # The top: the object's top face reaches back to the cell's farthest
        # corner, which sits highest in the picture (a lens over the near
        # edge sees the top face, not the near face).
        far_m = max(((cx - lx) * math.cos(view) + (cy - ly) * math.sin(view)) * cell_m
                    for cx in (cell[0], cell[0] + 1.0) for cy in (cell[1], cell[1] + 1.0))
        top = min(row(CAMERA_Z_M - height), row_at(far_m, CAMERA_Z_M - height), bottom)
        half = math.atan2(cell_m / 2.0, max(near_m, 0.05))
        x1 = min(float(w), max(0.0, w / 2.0 + f * math.tan(max(bearing_rad - half, -1.5))))
        x2 = min(float(w), max(0.0, w / 2.0 + f * math.tan(min(bearing_rad + half, 1.5))))
        return [round(x1, 1), round(top, 1), round(x2, 1), round(bottom, 1)]

    def _detections(self) -> list:
        """What a detector would report on this frame -- PLAN 3.32. Every
        object in range whose face some ray reaches past the walls, at the
        bearing of the centre of its VISIBLE part (`renderer.visible_bearing`),
        nearest first. Unlike the picture's billboard rule (one ray to the
        object's centre), an object half behind a door jamb is reported, at
        the bearing of the half that shows; one wholly behind it is not."""
        out = []
        view = self.view_angle()
        boxes = detection_box_on()
        # A low object hides nothing behind it from a camera above it (3.74).
        low = self.low_cells
        for cell, name in self.objects.items():
            dist = math.hypot(cell[0] + 0.5 - self.x, cell[1] + 0.5 - self.y)
            if not ROBOT_HALF_CELL < dist <= renderer.FPV_MAX_DIST:
                continue
            others = {c for c in self.objects if c != cell and c not in low}
            b = renderer.visible_bearing(self.layout, self.x, self.y, view, cell, solid=others)
            # 3.237.A: a low thing only where the camera's view meets the
            # floor -- judged after the stand-in detector's draw, so its
            # seeded stream is the same as before the gate (review).
            if b is not None and (self.low_detector is None or cell not in low
                                  or self.low_detector.keep()) and (
                    cell not in low or self.floor_in_view(cell[0] + 0.5, cell[1] + 0.5)):
                # `+ 0.0`: a bearing that rounds to zero is 0.0, never -0.0.
                # ARM's libm lands a hair below zero where x86 lands above,
                # and -0.0 changed the sim's fingerprint on the Jetson.
                det = {"label": self.detect_as.get(name, name),
                       "bearing_deg": round(math.degrees(b), 2) + 0.0,
                       "distance_m": round(dist * 0.30, 3)}
                err = self.camera_range_error
                key = dist
                if err is not None and name in err.labels:
                    # 3.358.A: placed by a floor cast with a pitch error; the
                    # one range it reports (nearest first by it, and no
                    # second floor range beside it: review).
                    cast = err.cast(dist * 0.30)
                    if cast is None:
                        continue
                    det["distance_m"] = cast
                    key = cast / 0.30
                elif cell in low:
                    floor = self._floor_range_m(dist * 0.30)
                    if floor is not None:
                        det["floor_range_m"] = floor
                if boxes:
                    det["box"] = self._detection_box(cell, name, b)
                out.append((key, det))
        if self.low_detector is not None:
            extra = self.low_detector.spurious_detection(renderer.FPV_FOV)
            if extra is not None:
                out.append((extra["distance_m"] / 0.30, extra))
        return [d for _, d in sorted(out, key=lambda t: t[0])]
