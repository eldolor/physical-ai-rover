# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
mock_robot.py

Implements the exact function signatures that brain/ will call, backed by
GridWorld instead of GPIO/motors. This is the Phase 0 deliverable from the
build plan: the brain layer should never need to know whether it's talking
to this or to real hardware.

Speed/duration/angle are simulation-time-only concepts here -- they're
converted into wheel velocities and integrated. That conversion is the only
thing that will differ from the real hardware backend; the function
signatures and return shapes stay identical.

**Phase R0 (`PLAN-ros-alignment.md`) put real kinematics underneath them.**
`set_wheel_velocity()` / `step()` / `get_wheel_state()` are the primitive:
left and right wheel angular velocities in, an integrated continuous pose
and encoder positions out, with collision checked against the same
raycaster that draws the picture. The four discrete verbs are now thin
wrappers over that one path.

Wheel velocities rather than a `Twist`, and that choice is the phase: on the
real robot `diff_drive_controller` owns the twist-to-wheels conversion, and
a simulator that accepted a twist would leave that conversion -- and the two
chassis constants it is parameterised by -- unexercised until the day the
wheels are real. R4 plugs `hardware_interface::SystemInterface` into exactly
these three methods.

Two optional, opt-in behaviors, both Phase S4/S5 of
PLAN-sim-hardening.md and both off by default so the unit suite and every
existing demo stay exactly as fast and as exact as they always were:

- `realtime=True` makes `_settle()` actually sleep for a move's declared
  `duration` (config/robot.yaml's `sim.realtime`) -- see `_settle()`'s own
  docstring for why this matters and what it does not change.
- `sensor=` accepts a `sim.sensors.DistanceSensorModel` for noisy/lossy
  distance readings (config/robot.yaml's `sim.sensor_noise`) -- see that
  module's docstring for why `min_distance_cm` is otherwise never crossed
  at anything but exactly 0.0cm.
"""

import logging
import math
import os
import time
from typing import Optional

from robot import interface
from sim.grid_world import (
    CELL_DROP,
    MAX_SUBSTEP_CELLS,
    MAX_SUBSTEP_RAD,
    ROBOT_HALF_CELL,
    GridWorld,
)
from sim.sensors import DistanceSensorModel
from sim import renderer
from robot.interface import RobotInterface, carry_out_verb
from robot.body import nominal as _nominal_body
from robot.attitude import AttitudeEstimator, raw_from_body
from sim.chassis_tilt import BodyParams, ChassisTilt, Terrain

logger = logging.getLogger("mock_robot")

# Simulation conversion constants (tune freely; only affects sim realism)
CELLS_PER_SECOND_AT_FULL_SPEED = 2.0  # at speed=100
# `DEGREES_PER_TURN` is gone with R0: the verbs no longer round an angle
# up to a whole quarter-turn, they turn the angle they were given.
# What get_distance() has always multiplied a cell count by, and what
# sim/sensors.py defaults its own `cell_cm` to. Named here because
# get_depth_grid() needs the same number and two copies of a constant
# is how the grid and the scalar would start disagreeing about the same
# wall.
DEFAULT_CELL_CM = 30.0
DEFAULT_CELL_M = DEFAULT_CELL_CM / 100.0
CHARGE_PAD_M = 0.30            # 3.156.D: the charge stand-in's pad radius
# 3.247: the board's IMU arrives in its 1001 frames, every 50 ms (20 Hz).
IMU_PERIOD_S = 0.05
# ...and an attitude older than this is no reading (the car's
# FEEDBACK_STALE_S, robot/hardware_robot.py).
IMU_STALE_S = 0.5

# ---------- the chassis, phase R0 (PLAN-ros-alignment.md) ----------
#
# These are the numbers that will SHIP, and that is the whole point of
# taking wheel velocities rather than a twist: `diff_drive_controller` will
# be configured with exactly these, so R4 puts its kinematics under test
# against parameters that have already been exercised here.
#
# **The chassis is the Waveshare UGV Rover since 2026-09-27**
# (`PLAN-ros-alignment.md` 3.21; it replaced the 2WD Yahboom build these
# were first read from). All three are the stock firmware's own values for
# this robot -- `ROS_Driver/movtion_module.h`, `mm_settings()`, mainType 2,
# "UGV Rover" (`waveshareteam/ugv_base_ros`, the board the kit ships, 3.25)
# -- and the tyre agrees with the product page:
# Y8 (3.278): the three chassis numbers are the body description's
# (bodies/rover/body.yaml's `drive.diff`), no longer copies here.
_BODY = _nominal_body()
WHEEL_RADIUS_M = _BODY.drive.diff.wheel_radius_m  # 80mm tyres [V]
BOARD_MAX_WHEEL_M_S = 2.0  # the board's per-wheel limit, as robot/hardware_robot.py
# ONE_CIRCLE_PLUSES for mainType 2 [V]: 11 lines x 2 (half quad) x 30:1, and
# Waveshare support says the same. The General Driver's 1650, carried until
# 3.25, was a stale constant that firmware never used for control.
ENCODER_COUNTS_PER_REV = _BODY.drive.diff.counts_per_rev
# The firmware's TRACK_WIDTH for mainType 2 [V]. This was a flagged
# PLACEHOLDER while the chassis was the Yahboom's -- Waveshare's number,
# "the right shape and the wrong robot". It is the right robot now. What is
# still unmeasured is skid steer's EFFECTIVE track, which is wider than the
# geometric one because the wheels scrub on every turn: that is
# `wheel_separation_multiplier` in controllers.yaml, set on the car (R8).
# It scales pivot rate only (a straight line does not depend on it).
TRACK_WIDTH_M = _BODY.drive.diff.track_m
# The lidar's offset ahead of the rotation centre (3.27): the description's
# `lidar.x_m` (the xacro's laser_x; Y8 -- it was robot.safety's alias).
LIDAR_OFFSET_M = _BODY.lidar.x_m

# What speed=100 means at the wheel. Derived from the cell rate the verbs
# have always used rather than from the motor's datasheet rpm, so that
# `drive_forward(100, 1.0)` still covers the same ground it did before R0 --
# a change in how far a command travels would have silently re-tuned every
# recorded demo and every step budget in the suite. The implied 176 rpm sits
# between the motor's rated 150 and no-load 300 (4.3), so it is also a
# number the real part can actually produce.
# The lidar's rated range -- the RPLidar C1's and the UGV Rover kit's D500
# (LDROBOT STL-19P) alike, 12 m; the sim's scan casts this far.
LIDAR_RANGE_M = 12.0

# The OAK-D Lite's floor band (3.74, from section 6.8's vendor reading; `[V]`
# Luxonis, `[CAD]` Waveshare's URDF -- measure both on the car). The camera
# is fixed to the chassis and level, 6.5 cm ahead of `base_link`, so the
# band is cast from there along the BODY, not the pan-tilt, and its ranges
# are from the lens: the block publishes `origin_x_cm` so a consumer can put
# each return in the body frame, as the lidar's offset does for the scan. Its
# horizontal field is 73 deg. Its minimum depth is ~20 cm at 400P with
# extended disparity (about 14 cm past the bumper): nearer zones read
# UNUSABLE, never clear (M3). The 29 deg half-angle down from ~10.2 cm sees
# a 5 cm object from ~9 cm, inside MinZ, so MinZ is the binding limit and
# elevation is not modelled. Beyond 1.5 m the band reports nothing (stereo
# on a grazing floor is the noisiest there is; it is a near-field guard,
# not a map).
FLOOR_BAND_FOV_DEG = 73.0
# Columns, one exact ray each, 0.76 deg apart. One ray per 9-degree zone let
# a sock's near corner fall between rays (3.74 B1: two of 100 runs stopped
# at 17.7 cm); the nearest of several rays per zone let a nearer return
# just outside the corridor hide a farther one inside it (3.74 review).
# A single ray hides only what the camera could not see either.
FLOOR_BAND_COLS = 96
FLOOR_BAND_RAYS_PER_COL = 1
FLOOR_BAND_ORIGIN_X_CM = 6.5
FLOOR_BAND_MIN_CM = 20.0
FLOOR_BAND_MAX_CM = 150.0
# 3.252: SIM_DEPTH_PHANTOM="<share>[,<near_cm>,<far_cm>]" adds the Rover's
# near-field garbage (D-4, 2026-11-30: things read 20-23 cm from the OAK-D's
# lens on open floor): each frame, each band column, with probability
# `share`, reads a thing at a range drawn in [near, far] (default 20-23.5),
# riding with the body. A real thing nearer in that column wins, and an
# unusable zone stays unusable. Its own
# seeded stream, so the rest of the sim repeats with it on. Unset: no change.
PHANTOM_NEAR_CM, PHANTOM_FAR_CM = 20.0, 23.5


def phantom_setting(raw: Optional[str]) -> Optional[tuple]:
    """(share, near_cm, far_cm) from SIM_DEPTH_PHANTOM, or None when unset
    or 0. A value it cannot read is refused, never guessed."""
    if raw is None or not raw.strip():
        return None
    try:
        parts = [float(v) for v in raw.split(",")]
        share, near, far = (parts + [PHANTOM_NEAR_CM, PHANTOM_FAR_CM])[:3] if len(parts) in (1, 3) \
            else (math.nan,) * 3
    except ValueError:
        share = near = far = math.nan
    if not (0.0 <= share <= 1.0 and FLOOR_BAND_MIN_CM <= near <= far <= FLOOR_BAND_MAX_CM):
        raise ValueError(f"SIM_DEPTH_PHANTOM {raw!r}: '<share 0-1>[,<near_cm>,<far_cm>]' "
                         f"with {FLOOR_BAND_MIN_CM:g} <= near <= far <= {FLOOR_BAND_MAX_CM:g}")
    return (share, near, far) if share > 0 else None
# 3.159's drop block: the same camera (lens, field, columns), floor seen
# from its MinZ out to 1 m -- the grazing floor's reach is step C's to
# measure on the car (D4).
DROP_FOV_DEG = FLOOR_BAND_FOV_DEG
DROP_COLS = FLOOR_BAND_COLS
DROP_ORIGIN_X_CM = FLOOR_BAND_ORIGIN_X_CM
DROP_NEAR_CM = FLOOR_BAND_MIN_CM
DROP_FAR_CM = 100.0
# 3.249's evidence block: a lip met along a column within this range is seen
# as points below the floor (3.249 E2: a stairwell seen from its side gives
# evidence to ~1.5 m, not 2), placed where the grazing ray crosses the floor
# -- the lip, plus up to a row step: (d^2 + H^2) * stride / (H * fy) with the
# OAK-D's lens 13.6 cm up, fy 459.3, stride 2.
DROP_EVIDENCE_REACH_CM = 150.0
DROP_EVIDENCE_LENS_H_CM = 13.6
DROP_EVIDENCE_ROW = 2.0 / 459.3
DROP_MODES = ("on", "off", "evidence")
# 3.249 (review): the evidence block's `frame`, the OAK-D's 15 fps on the
# simulator's clock, so the drop guard ages its candidates as on the car.
DROP_EVIDENCE_FPS = 15.0

# 3.230.B: the low step. A low cell marked as a step holds a translation
# whose speed at contact is under its `hold_below_m_s`, and lets one at or
# above it across (3.230.A2: 0 of 5 creeps at 0.03 m/s crossed the mat's
# lip; 7 of 7 speed-50 forwards, setpoint up to 0.30 m/s, did). Off unless a
# body is given steps (`low_steps`, or SIM_LOW_STEP). [PLACEHOLDER] anywhere
# in 0.03-0.30 m/s until the Rover's 3.230.E0 measures it; nothing should
# read a narrower bound from this number.
HOLD_BELOW_M_S = 0.10
# What counts toward `step_hold_s`: a translation slower than the verb floor
# (robot.ros_drive.MIN_LINEAR_M_S) is not a push (3.230.A's MIN_V_M_S).
STEP_MIN_V_M_S = 0.02


def low_step_setting(raw: Optional[str]) -> Optional[float]:
    """The threshold SIM_LOW_STEP gives every low cell, or None when unset
    (no steps; '0' and 'off' too). '1' or 'on' is HOLD_BELOW_M_S, 'inf' a step that never
    yields, a number a threshold in m/s. A value it cannot read is refused,
    never guessed."""
    if raw is None or raw.strip().lower() in ("", "0", "off"):
        return None
    raw = raw.strip().lower()
    if raw in ("1", "on"):
        return HOLD_BELOW_M_S
    try:
        v = float(raw)
    except ValueError:
        v = math.nan
    if not (v > 0):                     # NaN, zero or negative
        raise ValueError(f"SIM_LOW_STEP {raw!r}: '1', 'on', 'inf' or a threshold in m/s (> 0)")
    return v


def _without(solid: frozenset, cells) -> frozenset:
    """`solid` less `cells`, keeping a disc mover's discs (3.234.A)."""
    rest = frozenset(solid) - frozenset(cells)
    discs = getattr(solid, "discs", None)
    return renderer.SolidWithDiscs(rest, discs) if discs else rest


WHEEL_MAX_RAD_S = (
    CELLS_PER_SECOND_AT_FULL_SPEED * DEFAULT_CELL_M / WHEEL_RADIUS_M
)

# There used to be a `_HEADING_DEG` table here, so `get_odometry()` could
# report an angle rather than a name. **Gone as of R0**: the heading is a
# float on the world now, `GridWorld.heading_deg` is the one place the
# theta-to-compass conversion happens, and a lookup table keyed by cardinal
# could not have expressed 45 degrees anyway.
# `ROBOT_HALF_CELL` is imported from sim/grid_world.py as of R0 -- the
# footprint is a fact about the thing in the world, and the mover
# (`GridWorld.translate()`) and `get_distance()` below must agree about it.
# The depth row starts at the described body's bumper instead (3.446).


RENDER_MIN_PX, RENDER_MAX_PX = 64, 1920


def render_setting(raw: str) -> tuple:
    """SIM_RENDER as (width, height): `1280x720`, or "" for the renderer's
    default. Anything else raises, never guessed (3.308.A)."""
    text = raw.strip().lower()
    if not text:
        return renderer.DEFAULT_WIDTH, renderer.DEFAULT_HEIGHT
    width, x, height = text.partition("x")
    ok = x and width.isascii() and height.isascii() and width.isdigit() and height.isdigit()
    if not ok or not all(RENDER_MIN_PX <= int(v) <= RENDER_MAX_PX for v in (width, height)):
        raise ValueError(f"SIM_RENDER {raw!r}: WIDTHxHEIGHT, "
                         f"{RENDER_MIN_PX}-{RENDER_MAX_PX} px each, as 1280x720")
    return int(width), int(height)


def render_cast_size(width: int, height: int) -> Optional[tuple]:
    """The size a `width` x `height` picture is cast at before it is scaled
    up, or None when it is cast as it is (no wider than the default)."""
    if width <= renderer.DEFAULT_WIDTH:
        return None
    return renderer.DEFAULT_WIDTH, max(1, round(height * renderer.DEFAULT_WIDTH / width))


def _render_scaled_base64(world, width: int, height: int, cast: tuple) -> str:
    import base64
    import io

    from PIL import Image

    image = renderer.render_world_image(world, *cast).resize((width, height), Image.BILINEAR)
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=renderer.JPEG_QUALITY)
    return base64.b64encode(buf.getvalue()).decode()


class MockRobot(RobotInterface):
    """Drop-in backend for robot/ during the simulation-only phase."""

    def __init__(
        self,
        world: GridWorld,
        realtime: bool = False,
        sensor: Optional[DistanceSensorModel] = None,
        render: bool = True,
        render_width: Optional[int] = None,
        render_height: Optional[int] = None,
        encoder_scale: tuple = (1.0, 1.0),
        battery=None,
        drop_sensor: Optional[bool] = None,
        exact_verbs: bool = False,
        drop_mode: str = "on",
        imu_noise: Optional[bool] = None,
        imu_seed: int = 0,
        body_params: Optional[BodyParams] = None,
        slip_low: Optional[bool] = None,
        low_steps=None,
        wheel_spin: Optional[bool] = None,
    ):
        self.world = world
        # 3.252.D: the front lights as last set (base IO4, head IO5): the
        # simulator has no lamps, so they are kept and reported, nothing more.
        self._lights = (0, 0)
        self.lights_sets = 0
        # 3.263: tracks slipping against a low thing (`SIM_SLIP_LOW=1`, or
        # `slip_low`). None reads the env; off keeps every house's encoders
        # exactly as they were. `slip_m` / `slip_s` are the truth a sweep
        # judges by: commanded travel the body did not make, and the time it
        # was held so.
        if slip_low is None:
            slip_low = os.environ.get("SIM_SLIP_LOW", "") == "1"
        self.slip_low = bool(slip_low)
        self.slip_m = 0.0
        self.slip_s = 0.0
        self.slip_fwd_m = 0.0          # signed: forward slip less reverse slip
        # 3.252.H: the wheels turn and the body does not move, anywhere
        # (`SIM_WHEEL_SPIN=1`, or `wheel_spin`): every translation counts its
        # commanded travel on the encoders and moves the body none of it (a
        # chassis lifted off the floor, or tracks spinning on a rug). Turns
        # are untouched. Off: every house as it was. Counted in `slip_m`.
        if wheel_spin is None:
            wheel_spin = os.environ.get("SIM_WHEEL_SPIN", "") == "1"
        self.wheel_spin = bool(wheel_spin)
        # 3.230.B: the low step (HOLD_BELOW_M_S). `low_steps` is a threshold
        # in m/s for every low cell, or {cell: threshold} for those cells
        # alone (a cell must also be low to be a step); None reads
        # SIM_LOW_STEP (False ignores it), and unset is no step: every house as it was. The
        # truth a sweep judges by: `step_hold_s` (time a translation of at
        # least STEP_MIN_V_M_S was held by a step), `step_crossings` (steps
        # mounted by a push at or above the threshold).
        if low_steps is None:
            low_steps = low_step_setting(os.environ.get("SIM_LOW_STEP", ""))
        elif low_steps is False:            # off, whatever SIM_LOW_STEP says
            low_steps = None
        elif low_steps is True:             # on, as SIM_LOW_STEP=1 (bug pass: not 1.0 m/s)
            low_steps = HOLD_BELOW_M_S
        if isinstance(low_steps, dict):
            low_steps = {tuple(c): float(t) for c, t in low_steps.items()}
            if any(not (t > 0) for t in low_steps.values()):
                raise ValueError("low_steps: every threshold must be > 0 m/s")
        elif low_steps is not None:
            low_steps = float(low_steps)
            if not (low_steps > 0):
                raise ValueError(f"low_steps {low_steps!r}: a threshold > 0 m/s")
        self.low_steps = low_steps
        self._mounted = []             # steps (cell sets) the body is on, crossed by a push
        self.step_hold_s = 0.0
        self.step_crossings = 0
        # 3.159: whether the depth grid carries the `drop` block. None (the
        # default) means "when the house has a drop cell", so every house
        # without one senses exactly what it did (`tests/test_sim_fingerprint.py`);
        # a sweep on flat floor turns it on to cost what it costs there.
        self.drop_sensor = (any(CELL_DROP in row for row in world.layout)
                            if drop_sensor is None else bool(drop_sensor))
        # 3.249: which drop block that is -- "on" (3.159's: floor seen and
        # what ended it), "evidence" (only a lip seen as points below the
        # floor, as `ROBOT_DEPTH_DROP=evidence` on the car) or "off" (none).
        if drop_mode not in DROP_MODES:
            raise ValueError(f"drop_mode {drop_mode!r}: one of {DROP_MODES}")
        self.drop_mode = drop_mode
        if drop_mode == "off":
            self.drop_sensor = False
        # 3.252 (bug pass): a SIM_DEPTH_PHANTOM it cannot read fails here, at
        # start, not on every band read (where explore's hazard path would
        # swallow it). The band still reads the env per call.
        phantom_setting(os.environ.get("SIM_DEPTH_PHANTOM", ""))
        # 3.137: a `sim/battery.py` pack on the simulator's clock, or None
        # (the default): no battery to report, as before. The factory gives
        # one only when SIM_BATTERY_V is set, so the plain simulator can run
        # the battery ladder in process.
        self.battery = battery
        # 3.156.D: the charge stand-in's pad, where this body began (D7h).
        self._charge_pad = (world.x, world.y)
        # 3.156.B: a straight verb moves the distance its speed and duration
        # ask for, as the car's do, not whole cells (the legacy rounding every
        # other harness keeps): a final approach closes on centimetres.
        self.exact_verbs = exact_verbs
        # 3.312: what the body description says of the verbs and the gimbal
        # (read once: a body does not change while it runs). A verb's move is
        # `verbs.step_m` (was DEFAULT_CELL_M, the grid's cell: equal on the
        # Rover), at speed 100 two moves a second.
        _desc = self.describe()
        self.verb_step_m = _desc.verbs.step_m
        # 3.446: centre to front bumper, where both distance readings start.
        self._half_length_cm = _desc.footprint.length_m * 50.0
        # The radius the integrator turns wheel speed into travel with
        # (WHEEL_RADIUS_M, the simulated Rover's: Y13 makes the sim's
        # kinematics the body's), so a move is verb_step_m (review).
        self._verb_wheel_max_rad_s = (CELLS_PER_SECOND_AT_FULL_SPEED * self.verb_step_m
                                      / WHEEL_RADIUS_M)
        self.tilt_limits_deg = ((_desc.gimbal.tilt_min_deg, _desc.gimbal.tilt_max_deg)
                                if _desc.gimbal is not None else (0.0, 0.0))
        if body_params is None:
            body_params = BodyParams.from_body(_desc)
        self.realtime = realtime
        # R5's opt-in odometry drift (`sim.odom_drift`): what each ENCODER
        # reports, as a multiple of what its wheel actually turned. The robot
        # moves truly; only the report is wrong -- exactly what a wheel whose
        # radius was measured 3% short does on hardware, and what makes
        # diff_drive_controller's odometry drift for SLAM to correct.
        # (1.0, 1.0) is exact, and the default.
        self.encoder_scale = (float(encoder_scale[0]), float(encoder_scale[1]))
        # Path length, in METRES, actually covered -- see get_odometry().
        # Counted here rather than read off the world because the world
        # knows only where the robot IS, and odometry is about where it
        # has BEEN. Metres rather than the cells this used to hold because
        # R0 integrates a wheel velocity and a wheel radius is in metres;
        # a cell count would have to be un-rounded to get back here.
        self._path_m = 0.0
        # Odometry heading is degrees turned since START, clockwise-positive
        # (handoff 2d): the same convention as the car's board, which knows
        # how far it has turned and not which way is north. The compass
        # bearing is the WORLD's answer (get_pose()), not the body's.
        self._heading0 = self.world.heading_deg
        # Phase R0: the standing wheel command, and the integrated wheel
        # positions the encoders are read off. Two separate things on
        # purpose -- `ros2_control` writes the first and reads the second,
        # once per control cycle, and conflating them is how a controller
        # ends up reading back its own setpoint instead of the robot.
        self._cmd_left_rad_s = 0.0
        self._cmd_right_rad_s = 0.0
        self._left_rad = 0.0
        self._right_rad = 0.0
        # Phase S2. On by default because the pixels are now part of the
        # RobotInterface contract -- the conformance suite asserts every
        # backend returns a decodable image. `render=False` is the
        # free/offline path: no raycast, no JPEG encode, and
        # get_camera_frame() collapses back to frame_description(). Worth
        # having because a render is ~7ms and the rule-based policy, which
        # is most of the suite, has no use for the picture.
        self.render = render
        # 3.308: SIM_RENDER=WxH sizes the picture where no size was passed;
        # read here so sim/sensor_server.py's replica (the split body's
        # camera) follows it too. Unset: the renderer's own 320x200.
        # Parsed only when a size is needed, so a bad value cannot stop a
        # robot that does not render or was given its size (code review).
        env_width, env_height = renderer.DEFAULT_WIDTH, renderer.DEFAULT_HEIGHT
        if self.render and (render_width is None or render_height is None):
            env_width, env_height = render_setting(os.environ.get("SIM_RENDER", ""))
        self.render_width = env_width if render_width is None else render_width
        self.render_height = env_height if render_height is None else render_height
        # A picture wider than the renderer's default is cast at the default's
        # columns and scaled up: a ray per column at 1280 is ~0.3-0.5 s a
        # frame, over the brain's 0.25 s tick (3.308.A, amendment 1). The
        # VLM gets the size's image tokens; the detail is a 320-column one.
        self.render_cast = render_cast_size(self.render_width, self.render_height)
        # None (the default) keeps get_distance()'s exact, noiseless,
        # always-30cm-multiple behavior every existing test depends on --
        # see sim/sensors.py's own docstring for why that is a real gap,
        # not just a simplification, and why closing it is opt-in.
        self.sensor = sensor
        # 3.247: the chassis on six sprung wheels over the floor's height
        # (`sim/chassis_tilt.py`) and the IMU the board reads off it, through
        # the same filter the car's host runs (`robot/attitude.py`). Noise is
        # opt-in (`imu_noise`, or SIM_IMU_NOISE=1), as the distance sensor's is.
        if imu_noise is None:
            imu_noise = os.environ.get("SIM_IMU_NOISE", "") == "1"
        self.chassis = ChassisTilt(body_params, seed=imu_seed, noise=bool(imu_noise))
        self._terrain = Terrain(world, DEFAULT_CELL_M)
        self._attitude = AttitudeEstimator()
        self._imu_next = self.world.sim_time
        self._speed_m_s = 0.0
        self._imu_tick(self.world.sim_time)

    def load_house(self, world: GridWorld) -> None:
        """Put this body in another house, at its start (3.72's randomizer):
        the motors stopped, and odometry zeroed -- a new placement, as if
        freshly switched on there. Only the robot server's sim-only route
        calls it, never while anything drives."""
        self.stop()
        world.camera_tilt_deg = self.world.camera_tilt_deg    # 3.237.A: the tilt stays put
        self.world = world
        self._path_m = 0.0
        self._heading0 = world.heading_deg
        self._cmd_left_rad_s = self._cmd_right_rad_s = 0.0
        self._left_rad = self._right_rad = 0.0
        self._mounted = []
        self._terrain = Terrain(world, DEFAULT_CELL_M)
        self.chassis.reset()
        self._attitude = AttitudeEstimator()
        self._imu_next = world.sim_time
        self._speed_m_s = 0.0
        self._imu_tick(world.sim_time)

    # ---------- the chassis' attitude (3.247) ----------

    def _ride(self, dt: float, speed_m_s: float) -> None:
        """Let the chassis ride `dt` of motion at `speed_m_s`, then take the
        IMU samples due by the end of it."""
        w = self.world
        self.chassis.step(dt, self._terrain, w.x * DEFAULT_CELL_M, w.y * DEFAULT_CELL_M,
                          w.theta, speed_m_s)
        # 3.261: the wheels' reported speed is the chassis' ramped one, so
        # the estimator subtracts the acceleration the IMU actually felt.
        self._speed_m_s = self.chassis.speed_m_s
        self._imu_tick(w.sim_time + dt)

    def _imu_tick(self, now: float) -> None:
        while self._imu_next <= now + 1e-9:
            self._attitude.update(self.imu_raw(), self._imu_next, self._speed_m_s)
            self._imu_next += IMU_PERIOD_S

    def imu_raw(self) -> dict:
        """The IMU's reading now, as the board's raw counts (`ax`..`gz`):
        what the fake board (`sim/fake_esp32.py`) puts in its frames."""
        return raw_from_body(*self.chassis.imu_sample())

    def get_attitude(self) -> dict:
        """The chassis' pitch and roll from its IMU, as the car's host
        computes them (3.247). Age on the simulator's clock."""
        return self._attitude.reading(self.world.sim_time, IMU_STALE_S)

    def com_xy_m(self) -> tuple:
        """Ground truth for 3.247's sweeps: the centre of mass over the
        floor, metres."""
        w = self.world
        return self.chassis.com_xy(w.x * DEFAULT_CELL_M, w.y * DEFAULT_CELL_M, w.theta)

    # ---------- wheels: the primitive everything else is built on (R0) ----------
    #
    # `PLAN-ros-alignment.md` R0. Left/right wheel angular velocities rather
    # than a `Twist`, deliberately: `diff_drive_controller` owns the
    # twist-to-wheels conversion on the real robot, so a simulator that took
    # a twist would leave exactly that conversion -- and the two chassis
    # constants it is parameterised by -- untested until hardware day. The
    # seam R4 plugs into is `hardware_interface::SystemInterface`, whose
    # `write()` sets wheel velocity commands and whose `read()` returns wheel
    # positions, which is the shape of the three methods below.
    #
    # On `RobotInterface` since R2, with an honest "this backend has no
    # wheels to report" default, as `get_depth_grid()` and `get_odometry()`
    # both carry; served as GET/POST `/wheels`.

    def set_wheel_velocity(self, left_rad_s: float, right_rad_s: float) -> dict:
        """Command both wheels, in rad/s. Positive is forward on both.

        Standing command: it persists until changed, exactly as a motor
        driver does, and `step()` is what makes time pass. That is why
        `stop()` has to zero it -- a stop that only halted the current move
        would leave the robot rolling on the next tick.
        """
        left, right = float(left_rad_s), float(right_rad_s)
        if not (math.isfinite(left) and math.isfinite(right)):
            left = right = 0.0          # NaN raised on every tick (3.76 M1)
        # As the car's board (robot/hardware_robot.py): both wheels by one
        # factor into BOARD_MAX_WHEEL_M_S, so the turn holds. Unbounded, a
        # large command ran its substeps on the event loop /stop needs.
        fastest = max(abs(left), abs(right)) * WHEEL_RADIUS_M
        if fastest > BOARD_MAX_WHEEL_M_S:
            k = BOARD_MAX_WHEEL_M_S / fastest
            left, right = left * k, right * k
        self._cmd_left_rad_s = left
        self._cmd_right_rad_s = right
        if self.battery is not None:
            self.battery.driving(left != 0 or right != 0)
            self._update_charge()
        return self.get_wheel_state()

    def get_battery(self) -> dict:
        """The simulated pack (3.137), when this body was given one."""
        if self.battery is None:
            return super().get_battery()
        self._update_charge()
        return {"usable": True, "v": round(self.battery.read(), 2)}

    def _update_charge(self) -> None:
        b = self.battery
        if b is None or not getattr(b, "charge_v_per_s", 0):
            return
        off = math.hypot(self.world.x - self._charge_pad[0], self.world.y - self._charge_pad[1])
        b.charging(off * DEFAULT_CELL_M <= CHARGE_PAD_M and not b.is_driving)

    def step(self, dt: float) -> dict:
        """Integrate the standing wheel command for `dt` seconds.

        The whole of the continuous stack is this function. Exact
        differential-drive kinematics, sub-stepped so that a curved path is
        checked against the raycaster more than once:

            v     = (v_right + v_left) / 2          metres/second
            omega = (v_right - v_left) / track      radians/second, CCW+

        **The sign of `omega` is the one thing here worth reading twice.**
        `omega` above is REP-103's body yaw rate -- counter-clockwise
        positive, which is a turn to the robot's LEFT -- because that is what
        `diff_drive_controller` and every ROS message mean by it. The grid's
        `theta` increases CLOCKWISE (see `sim/grid_world.py`'s module
        docstring: y grows downward). So the conversion carries a minus sign,
        and it happens here and nowhere else.

        Encoder positions are advanced from what the body ACHIEVED, not from
        what was commanded, which is the same choice `get_odometry()` has
        always made about a blocked move: an encoder measures the wheel, and
        a wheel that is against a wall is not turning. **Slip is not
        modelled, with one opt-in exception** -- a real wheel spinning against
        a blocked chassis counts up and this one does not. That is
        `PLAN-ros-alignment` section 4's listed residue ("wheel slip
        magnitude ... the coefficient is not known"), left for R8
        calibration rather than guessed at here. The exception (3.263,
        `slip_low`): a translation held by a LOW cell (under the lidar's
        plane) counts the commanded travel on the encoders, all of it -- the
        Rover's tracks on shag carpet against a balance board, 2026-12-01.
        A wall or a tall thing still stops the encoders.
        """
        if dt <= 0:
            return self.get_wheel_state()

        v_left = self._cmd_left_rad_s * WHEEL_RADIUS_M
        v_right = self._cmd_right_rad_s * WHEEL_RADIUS_M
        v = (v_right + v_left) / 2.0
        omega = (v_right - v_left) / TRACK_WIDTH_M
        # 3.369.A: a lost command period is a tick with no command: nothing
        # moves, and nothing was in the way (never `blocked`, a slip or a
        # step's hold). The clock moves only below, so one answer serves
        # every sub-step.
        drop = getattr(self.world, "command_drop", None)
        if drop is not None and (v or omega) and drop.dropped(self.world.sim_time):
            v = omega = 0.0

        # One sub-step per MAX_SUBSTEP_CELLS of travel and per
        # MAX_SUBSTEP_RAD of rotation, whichever is stricter.
        travel_cells = abs(v) * dt / DEFAULT_CELL_M
        substeps = max(
            1,
            math.ceil(travel_cells / MAX_SUBSTEP_CELLS) if travel_cells else 1,
            math.ceil(abs(omega) * dt / MAX_SUBSTEP_RAD) if omega else 1,
        )
        dt_i = dt / substeps

        moved_m = 0.0
        turned_rad = 0.0
        blocked = False
        for _ in range(substeps):
            # 3.230.B: which solid set this sub-step moves against. None (no
            # step in this house, the default) is the world's own answer.
            steps = self._steps()
            want_cells = v * dt_i / DEFAULT_CELL_M
            rot_solid = trans_solid = sets = None
            if steps:
                sets = self._step_solids(steps, abs(v), want_cells)
                rot_solid, trans_solid = sets["rot"], sets["trans"]
            # Rotate first, then translate along the new heading -- the
            # standard explicit integration of a unicycle, and at these
            # sub-step sizes the difference from an exact arc is far below
            # the raycaster's own FPV_STEP resolution.
            d_theta_body = omega * dt_i
            # CCW body -> theta decreasing. What the world ALLOWED (3.19: a
            # pivot can now be stopped by a corner), so the encoders count
            # the turn that happened, as they do a blocked translation.
            got = -self.world.rotate(-d_theta_body, solid=rot_solid)
            if abs(got) < abs(d_theta_body) - 1e-12:
                blocked = True
            d_theta_body = got
            turned_rad += d_theta_body

            # 3.230.B: a step a turn put the chassis over caps a slow push.
            move_cells = want_cells
            if sets is not None and sets["cap"] is not None and abs(want_cells) > sets["cap"]:
                move_cells = math.copysign(sets["cap"], want_cells)
            got_cells = (0.0 if self.wheel_spin
                         else self.world.translate(move_cells, solid=trans_solid))
            short = abs(got_cells) < abs(want_cells) - 1e-12
            if short:
                blocked = True
            got_m = got_cells * DEFAULT_CELL_M
            moved_m += got_m
            held_by_step = False
            if steps:
                held_by_step = self._step_after(steps, sets, want_cells, short)
                if held_by_step and abs(v) >= STEP_MIN_V_M_S:
                    self.step_hold_s += dt_i
            # 3.263: held by a low cell, the tracks slip -- the encoders
            # count what was commanded, the body stays. Not by a step
            # (3.230.B): a step holds the wheels, and the encoders stop.
            counted_m = got_m
            if self.wheel_spin and want_cells:
                counted_m = want_cells * DEFAULT_CELL_M      # 3.252.H: all of it, nowhere
                self.slip_m += abs(counted_m - got_m)
                self.slip_fwd_m += counted_m - got_m
                self.slip_s += dt_i
            elif (self.slip_low and short and not held_by_step
                    and self._held_by_low(want_cells)):
                counted_m = want_cells * DEFAULT_CELL_M
                self.slip_m += abs(counted_m - got_m)
                self.slip_fwd_m += counted_m - got_m
                self.slip_s += dt_i
            self._path_m += abs(counted_m)

            # Inverse kinematics, so the encoders describe the motion that
            # actually happened. This is the exact inverse of the forward
            # pair above, which is what makes a round trip through
            # `get_odometry()` consistent with `get_wheel_state()`.
            half = d_theta_body * TRACK_WIDTH_M / 2.0
            self._left_rad += (counted_m - half) / WHEEL_RADIUS_M
            self._right_rad += (counted_m + half) / WHEEL_RADIUS_M

        # 3.247: the chassis rides the motion that happened.
        self._ride(dt, moved_m / dt)
        # 3.30: the world's clock follows the robot's. AFTER the motion, so a
        # mover that hops lands where the next vet will see it, never under
        # a move that was vetted before it was there.
        self.world.advance_time(dt)

        return {
            "moved_m": moved_m,
            "moved_cells": moved_m / DEFAULT_CELL_M,
            "turned_deg": math.degrees(turned_rad),
            "blocked": blocked,
            **self.get_wheel_state(),
        }

    def _steps(self) -> dict:
        """3.230.B: {cell: hold_below_m_s} for the steps in the world now --
        empty with no `low_steps` (the default). A step is a low cell: a
        dict's cell that is not (or no longer) low is no step."""
        spec = self.low_steps
        if spec is None:
            return {}
        low = self.world.low_cells
        if not low:
            return {}
        if isinstance(spec, dict):
            return {c: t for c, t in spec.items() if c in low}
        return dict.fromkeys(low, spec)

    def _overlapped(self, cells) -> set:
        """Which of `cells` the chassis rectangle overlaps where it stands."""
        w = self.world
        # A cell whose centre is 2 cells off cannot meet the chassis (its
        # half-diagonal and a cell's are under 1.4 together): skipped cheaply.
        return {c for c in cells
                if abs(c[0] + 0.5 - w.x) < 2.0 and abs(c[1] + 0.5 - w.y) < 2.0
                and w.footprint_overlaps(w.x, w.y, solid=frozenset((c,)), walls=False)}

    def _component(self, cell: tuple, steps: dict) -> frozenset:
        """The step `cell` belongs to: its 4-connected step cells holding the
        same object (review: a mat over three cells is one lip, not three)."""
        objects = self.world.objects
        name = objects.get(cell)
        seen, todo = {cell}, [cell]
        while todo:
            x, y = todo.pop()
            for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if n in steps and n not in seen and objects.get(n) == name:
                    seen.add(n)
                    todo.append(n)
        return frozenset(seen)

    def _step_solids(self, steps: dict, speed_m_s: float, want_cells: float) -> dict:
        """This sub-step's sets. `rot`: what a turn moves against -- a turn
        never meets a step (the Rover's turns at the mat ran; a pivot scrubs
        its wheels at the lip and does not climb it). `trans`: what a
        translation does -- without the steps it may pass (`passable`: one
        it is on, mounted by an earlier push while any cell of it is under
        the chassis, or one it meets at or above its threshold) and without
        those a turn swung the chassis over (`touching`), so the rectangle
        still meets walls and tall things from there (review). `cap`: a
        touching step still holds a slow push, by the head-on ray from the
        centre (`GridWorld.translate()`'s own rule), so the push goes no
        deeper than the front reaches. `before`: the passable steps already
        under the chassis, so a crossing is counted once, when a push makes
        it."""
        self._mounted = [m for m in self._mounted if self._overlapped(m)]
        on = set().union(*self._mounted) if self._mounted else set()
        # At or above: 1e-9 m/s absorbs the round trip through wheel rad/s.
        passable = {c for c, t in steps.items() if c in on or speed_m_s >= t - 1e-9}
        touching = self._overlapped(set(steps) - passable)
        solid = self.world.solid_cells
        out = {"rot": _without(solid, steps), "passable": passable,
               "trans": _without(solid, passable | touching) if passable or touching else solid,
               "cap": None, "before": self._overlapped(passable) if passable else set()}
        if touching and want_cells:
            w = self.world
            angle = w.theta if want_cells > 0 else renderer.normalize_angle(w.theta + math.pi)
            out["cap"] = max(0.0, renderer.cast_ray(w.layout, w.x, w.y, angle,
                                                    solid=frozenset(touching)) - ROBOT_HALF_CELL)
        return out

    def _step_after(self, steps: dict, sets: dict, want_cells: float, short: bool) -> bool:
        """After a translation: count the steps a push has just mounted, and
        say whether a step held it -- with every step taken away the body
        could have gone further (STEP_PROBE_CELLS) without a wall, a tall
        thing or a low cell that is not a step in the way."""
        passable = sets["passable"]
        if passable:
            on = set().union(*self._mounted) if self._mounted else set()
            # A step under the chassis from before this push (a turn swung
            # it there) is mounted now, but no push climbed it: no crossing.
            for c in self._overlapped(passable - on):
                if not any(c in m for m in self._mounted):
                    self._mounted.append(self._component(c, steps))
                    self.step_crossings += c not in sets["before"]
        if not short:
            return False
        w = self.world
        free = _without(w.solid_cells, steps)
        angle = w.theta if want_cells > 0 else renderer.normalize_angle(w.theta + math.pi)
        probe = self.STEP_PROBE_CELLS
        room = renderer.cast_ray(w.layout, w.x, w.y, angle, solid=free) - ROBOT_HALF_CELL
        if room < probe:
            return False
        return not w.footprint_overlaps(w.x + math.cos(angle) * probe,
                                        w.y + math.sin(angle) * probe, solid=free)

    # 3.230.B: as SLIP_PROBE_CELLS, for a step.
    STEP_PROBE_CELLS = 0.02

    # 3.263: how much further a held translation must be able to go with the
    # low cells taken away for the holder to count as low (6 mm).
    SLIP_PROBE_CELLS = 0.02

    def _held_by_low(self, want_cells: float) -> bool:
        """3.263: whether what holds this translation is a low cell -- with
        every low cell taken away, the body could go SLIP_PROBE_CELLS further
        along the centre line and the chassis would not touch a wall or a
        tall thing there. Against both at once it is a stall, not slip."""
        w = self.world
        if not w.low_cells:
            return False
        angle = w.theta if want_cells > 0 else renderer.normalize_angle(w.theta + math.pi)
        tall = w.lidar_solid_cells
        probe = self.SLIP_PROBE_CELLS
        room = renderer.cast_ray(w.layout, w.x, w.y, angle, solid=tall) - ROBOT_HALF_CELL
        if room < probe:
            return False
        return not w.footprint_overlaps(w.x + math.cos(angle) * probe,
                                        w.y + math.sin(angle) * probe, solid=tall)

    def sim_clock(self) -> float:
        """The simulator's own time, in seconds (3.31): what a mission's
        cooldowns and timeouts are measured on in process, so waiting costs
        no wall time and a person keeps walking while the robot waits."""
        return self.world.sim_time

    def pass_time(self, dt: float) -> None:
        """Let `dt` elapse with the robot standing still (3.30): the robot
        server's wheel loop calls this on idle ticks, so a person keeps
        walking while the robot waits. Moves nothing of the robot's."""
        if dt > 0:
            self._ride(dt, 0.0)
            self.world.advance_time(dt)

    def advance(self, dt: float) -> None:
        """The robot server's control loop lets time pass here (R2b): the
        simulator has no clock of its own, so a standing wheel command only
        moves the robot when someone integrates it."""
        self.step(dt)

    def get_wheel_state(self) -> dict:
        """Per-wheel position, velocity and encoder count.

        Positions in radians and velocities in rad/s because that is what
        `hardware_interface` exchanges; the counts are the same positions in
        the units the ESP32 counts in (660 per revolution, the ROS
        Driver firmware's figure for the UGV Rover), so R7's fake board has
        something to serialise and R2 has something to publish.
        """
        per_rad = ENCODER_COUNTS_PER_REV / (2 * math.pi)
        # What the encoders REPORT -- see `encoder_scale` (R5's drift).
        left = self._left_rad * self.encoder_scale[0]
        right = self._right_rad * self.encoder_scale[1]
        return {
            "usable": True,
            "left": {"position_rad": left,
                     "velocity_rad_s": self._cmd_left_rad_s,
                     "counts": int(round(left * per_rad))},
            "right": {"position_rad": right,
                      "velocity_rad_s": self._cmd_right_rad_s,
                      "counts": int(round(right * per_rad))},
            "wheel_radius_m": WHEEL_RADIUS_M,
            "track_width_m": TRACK_WIDTH_M,
            "counts_per_rev": ENCODER_COUNTS_PER_REV,
        }

    def drive_wheels(self, left_rad_s: float, right_rad_s: float,
                     duration: float) -> dict:
        """Command both wheels and let `duration` elapse. Convenience, and
        the one the discrete verbs below are written in terms of -- so there
        is exactly one path from a command to a change in the pose."""
        self.set_wheel_velocity(left_rad_s, right_rad_s)
        result = self.step(duration)
        self._cmd_left_rad_s = self._cmd_right_rad_s = 0.0
        return result

    # ---------- driving ----------
    #
    # The discrete verb layer, unchanged in signature and in what it
    # commands, but now REALISED through the wheels above rather than by
    # teleporting a cell at a time. A verb still means what it meant: a
    # default `drive_forward()` covers one cell, and `turn_left()` a quarter
    # turn, because `/action` is a verb API and every step budget, demo and
    # recorded walk in this repo was measured against that. What changed is
    # that `turn_left(45)` now turns 45 degrees instead of rounding up to 90
    # -- which is the point of R0, and what makes P25's A/B runnable.

    # Since 3.22 these go through `carry_out_verb()` -- the same loop the
    # safety layer runs a guarded verb through, with no limit -- so a verb
    # called here and the same verb through `robot/safety.py` are the same
    # motion to the last bit whenever nothing is in the way.

    def _verb(self, action: str, **kwargs) -> Optional[dict]:
        plan = self.verb_plan(action, **kwargs)
        if plan is None:
            return None
        return self.verb_done(action, plan, carry_out_verb(self, plan), **kwargs)

    def drive_forward(self, speed: int = 50, duration: float = 0.5) -> dict:
        return (self._verb("FORWARD", speed=speed, duration=duration)
                or {"action": "drive_forward", "speed": speed, "duration": duration,
                    "requested": 0, "moved": 0.0})

    def reverse(self, speed: int = 50, duration: float = 0.5) -> dict:
        return (self._verb("REVERSE", speed=speed, duration=duration)
                or {"action": "reverse", "speed": speed, "duration": duration,
                    "requested": 0, "moved": 0.0})

    def turn_left(self, angle: int = 90) -> dict:
        return (self._verb("LEFT", angle=angle)
                or {"action": "turn_left", "angle": angle, **self._pivot(0.0)})

    def turn_right(self, angle: int = 90) -> dict:
        return (self._verb("RIGHT", angle=angle)
                or {"action": "turn_right", "angle": angle, **self._pivot(0.0)})

    # ---------- the same verbs, for the safety layer to carry out (3.22) ----------
    #
    # Exactly the wheel speeds and extents the verbs have always used,
    # so a verb the safety layer runs covers what the verb above covers
    # whenever the way is clear -- what changes is that it is re-vetted every
    # period and stops at the line instead of at the sim's half-cell cap.

    def verb_plan(self, action: str, speed: int = 50, duration: float = 0.5,
                  angle: int = 90) -> Optional[dict]:
        if action in ("FORWARD", "REVERSE"):
            if self.exact_verbs:
                cells = (max(0, min(100, speed)) / 100.0 * CELLS_PER_SECOND_AT_FULL_SPEED
                         * duration if speed > 0 and duration > 0 else 0)
            else:
                cells = self._speed_duration_to_cells(speed, duration)
            if cells == 0:
                return None
            w = max(1, min(100, speed)) / 100.0 * self._verb_wheel_max_rad_s
            sign = 1.0 if action == "FORWARD" else -1.0
            return {"kind": "straight", "left_rad_s": sign * w, "right_rad_s": sign * w,
                    "target": cells * self.verb_step_m, "wall_clock": False,
                    "cells": sign * cells, "path_m0": self._path_m}
        if action in ("LEFT", "RIGHT"):
            if not angle:
                return None
            w = WHEEL_MAX_RAD_S
            # RIGHT: left wheel forward (theta increases to the right).
            left, right = (w, -w) if action == "RIGHT" else (-w, w)
            return {"kind": "turn", "left_rad_s": left, "right_rad_s": right,
                    "target": float(abs(angle)), "wall_clock": False}
        return None

    def verb_done(self, action: str, plan: dict, outcome: dict, **kwargs) -> dict:
        short = ({"stopped_short": outcome["ended"], "reason": outcome["reason"]}
                 if outcome["ended"] != "complete" else {})
        if plan["kind"] == "straight":
            sign = 1.0 if plan["cells"] > 0 else -1.0
            moved_cells = sign * (self._path_m - plan["path_m0"]) / self.verb_step_m
            self.world._record(
                f"MOVE requested={plan['cells']:g} moved={moved_cells:.3f} "
                f"pos=({self.world.x:.2f},{self.world.y:.2f}) "
                f"cell=({self.world.robot_x},{self.world.robot_y}) "
                f"heading_deg={self.world.heading_deg:.1f}"
                + (f" SHORT ({outcome['ended']})" if short else ""))
            duration = kwargs.get("duration", 0.5)
            self._settle(duration)
            return {"action": "drive_forward" if action == "FORWARD" else "reverse",
                    "speed": kwargs.get("speed", 50), "duration": duration,
                    "requested": plan["cells"], "moved": moved_cells, **short}
        angle = kwargs.get("angle", 90)
        degrees = float(angle) if action == "RIGHT" else -float(angle)
        self.world._record(
            f"TURN {degrees:+.1f}deg heading={self.world.heading.name} "
            f"heading_deg={self.world.heading_deg:.1f}"
            + (f" SHORT ({outcome['ended']})" if short else ""))
        return {"action": "turn_right" if action == "RIGHT" else "turn_left", "angle": angle,
                "heading": self.world.heading.name, "heading_deg": self.world.heading_deg,
                **short}

    # How many times `stop()` has been called -- the safety layer's verb loop
    # ends a verb the moment this changes (3.22), whoever called it.
    stop_count = 0

    def stop(self) -> dict:
        """Zero the standing wheel command, then say so.

        Before R0 this was a log line and nothing else, because there was no
        velocity to cancel -- a move was instantaneous. Now there is, and
        every failsafe in `control/` (B3.1-B3.3) depends on `stop()` really
        stopping: a robot with a standing command and a hung brain would
        keep integrating forward on the next tick.
        """
        self._cmd_left_rad_s = 0.0
        self._cmd_right_rad_s = 0.0
        if self.battery is not None:
            self.battery.driving(False)
            self._update_charge()
        self.stop_count += 1
        self.world._record("STOP")
        return {"action": "stop"}

    # ---------- camera pan ----------

    # 3.220.C: every look verb levels the tilt, as on the car.
    def look_left(self) -> dict:
        self.tilt_deg = 0.0
        return {"action": "look_left", **self.world.look_left()}

    def look_right(self) -> dict:
        self.tilt_deg = 0.0
        return {"action": "look_right", **self.world.look_right()}

    def look_center(self) -> dict:
        self.tilt_deg = 0.0
        return {"action": "look_center", **self.world.look_center()}

    # 3.220.C: the sim camera's tilt. The renderer draws no tilt, so the
    # picture stays level; within the car's limits. 3.237.A: the tilt lives
    # on the world (`GridWorld.camera_tilt_deg`), whose detections of low
    # things honour it (`GridWorld.floor_in_view()`).
    @property
    def tilt_deg(self) -> float:
        return self.world.camera_tilt_deg

    @tilt_deg.setter
    def tilt_deg(self, degrees: float) -> None:
        self.world.camera_tilt_deg = float(degrees)

    def tilt_step(self, degrees: float) -> dict:
        lo, hi = self.tilt_limits_deg          # 3.312: the description's gimbal
        self.tilt_deg = max(lo, min(hi, self.tilt_deg + float(degrees)))
        self.world._record(f"TILT_STEP {degrees:+g}")
        pan = round(float(self.world.pan) * 90.0, 4)
        return {"action": "tilt_step", "pan": self.world.pan, "pan_deg": pan,
                "goal_pan_deg": pan, "tilt_deg": self.tilt_deg,
                "goal_tilt_deg": self.tilt_deg, "settled": True}

    def look_step(self, degrees: float) -> dict:
        """3.220.B: the pan by a step, within the same +/-90 deg the looks
        reach (grid_world's pan is in 90-degree units)."""
        pan = max(-1.0, min(1.0, float(self.world.pan) + float(degrees) / 90.0))
        self.world.pan = pan
        self.world._record(f"LOOK_STEP {degrees:+g}")
        return {"action": "look_step", "pan": pan, "pan_deg": round(pan * 90.0, 4),
                "goal_pan_deg": round(pan * 90.0, 4), "settled": True}

    # ---------- sensing ----------

    def get_camera_frame(self) -> dict:
        """Grid facts *and* real pixels -- phase S2.

        Until S2 this returned a structured description and nothing else,
        which is what stopped the vision policy driving the simulator at
        all (`PLAN-sim-hardening.md` 2.1 -- the one blocker that would
        have forced `RobotInterface` to change when hardware landed).
        `sim/renderer.py` now supplies `image_base64`/`media_type` in the
        same shape `ReplayRobot` and `TeleopRobot` already return, so all
        four backends answer this call the same way.

        **There are no grid facts here any more** (`PLAN-ros-alignment.md`).
        `position`, `facing`, `free_space_cells` and `doorway_ahead` were
        removed with the cell layer: the frontier policy reads its pose from
        `WorldInterface` and its clearance from `get_depth_grid()`, the two
        places a real robot gets them. What remains beside the pixels is
        `room` and `objects_visible` -- simulated PERCEPTION, standing in
        for the detector that 1.12 forbids running on a render. See
        `GridWorld.frame_description()`.

        `frame_description()` remains the free/offline path: no render and
        no JPEG encode, the same dict minus the three keys added here.
        """
        frame = self.world.frame_description()
        if not self.render:
            return frame
        # Added *after* frame_description(), which logs the dict it built.
        # A base64 JPEG in the log would bury every other line in it.
        frame["image_base64"] = (
            renderer.render_world_base64(self.world, self.render_width, self.render_height)
            if self.render_cast is None else
            _render_scaled_base64(self.world, self.render_width, self.render_height,
                                  self.render_cast))
        frame["media_type"] = renderer.MEDIA_TYPE
        # 3.220.C: the tilt, a reading (the render is level). Only beside the
        # picture: render=False keeps the grid facts exactly as they were.
        frame["tilt_deg"] = self.tilt_deg
        frame["metadata"] = {
            "source": "sim",
            "render": {"w": self.render_width, "h": self.render_height,
                       **({"cast": list(self.render_cast)} if self.render_cast else {})},
        }
        return frame

    def get_depth_grid(self) -> dict:
        """Depth zones across the field of view, phase M2 -- cast over the
        same cells the camera frame is drawn from.

        Two things make this worth having before any sensor is bought.
        It is the seam M1 argued for (`PLAN-microduck-transplants.md`
        section 2: the camera answers *which way*, a sensor answers *how
        far*), and it is exercisable here: the grid world already knows
        where its walls are, so the sim can stand in for a ToF while the
        consumer that will read it (`robot/safety.py`, M3) is written.

        **`rows: 1`, and that is the honest number.** The raycaster has no
        elevation and the grid world has no floor or ceiling geometry, so
        there is no second row to report. Publishing eight identical copies
        of one row would look like a matrix and be a fiction; the shape
        travels in the data precisely so this can be said out loud.

        Three details behind the numbers:

        * **The view heading, not the body heading**, matching
          `renderer.render_world_image()`. `look_left()` swings the strip
          the same way it swings the picture -- which is the point of a
          peek, and what `MissionAgent.decide()` already assumes about
          `get_distance()`.
        * **Zone rays are the centres of `cols` equal slices of the FOV**,
          so the strip lines up column-for-column with the frame above it.
          With an even `cols` no ray points exactly ahead; the two centre
          zones straddle the axis by half a slice, which is what M3's
          "reduce the centre zones to one scalar" is for.
        * **A zone tells the room to the front bumper** (3.446): the exact
          range from the rotation centre, projected, less half the
          described body's length, rounded down. For a zone within 30 deg
          of the body's nose the projection is on the nose, where a
          straight move meets the thing; for the others (a peek) it is on
          the camera's axis, the room there would be after facing that way.

        What it promises with no sensor model (one adds its noise and a 2 cm
        floor), and `tests/test_sim_depth_to_bumper_3446.py` pins:

        1. Neither this nor `get_distance()` is above the room to the bumper
           along its own ray. A zone is ONE ray, so it can miss a corner
           between two; the lidar's swept corridor covers that (3.18).
        2. With the camera centred, the zones that land on one wall square
           to the nose agree within 0.1 cm.
        3. There, `get_distance()`, whole cells rounded down, is at most the
           centre zones and, inside its 300 cm cap, never more than 32.4 cm
           under them. Swung, it is the room along the camera's axis, and
           may be on either side of a zone projected on the nose.

        A ray that reaches `FPV_MAX_DIST` without meeting a wall is
        `ZONE_NO_TARGET` -- nothing within range, which is information, and
        deliberately not the same answer as `ZONE_UNUSABLE`.

        **`ZONE_UNUSABLE` comes from `sim.sensor_noise`'s dropout, per zone
        (phase M3).** With no sensor model configured -- the default -- the
        grid is exact and no zone is ever unusable, which is the same
        promise `get_distance()` makes. With one configured, each zone
        draws its own dropout and its own noise, because the zones of a
        real sensor fail independently. That is what gives the tri-state
        something to distinguish in the sim rather than only on hardware,
        and what lets `robot/safety.py` show the property M3 is for: one
        blind zone is not a blind robot.
        """
        cols = interface.DEPTH_COLS_DEFAULT
        cell_cm = self.sensor.cell_cm if self.sensor else DEFAULT_CELL_CM
        base_angle = self.world.view_angle()
        px, py = self.world.x, self.world.y

        # The level row sees what the lidar's plane sees: a camera looking
        # level from above a sock does not range it (3.74), nor the top of
        # a thing at the plane (3.374.A, `SIM_LIDAR_GRAZE`).
        level = self.world.camera_level_cells
        zones = []
        for i in range(cols):
            t = (i + 0.5) / cols
            rel = renderer.FPV_FOV * (t - 0.5)
            angle = base_angle + rel
            # Exact (3.446, fault b): the march read far where it slipped
            # between two diagonal cells.
            dist_cells = renderer.cast_ray_exact(self.world.layout, px, py, angle,
                                                 solid=level)
            beyond_range = dist_cells >= renderer.FPV_MAX_DIST
            # The room to the front bumper (3.446, fault a). Projected before
            # the body comes off: a zone 11 deg off the nose ranges further
            # than a straight move has room for.
            off_nose = renderer.normalize_angle(angle - self.world.theta)
            along = off_nose if abs(off_nose) <= renderer.FPV_FOV / 2 else rel
            clearance = max(0.0, dist_cells * cell_cm * math.cos(along) - self._half_length_cm)

            if self.sensor is None:
                # Exact, as everywhere else in this backend by default.
                zones.append(
                    {"status": interface.ZONE_NO_TARGET, "distance_cm": None}
                    if beyond_range else
                    # Down, never up: a safety veto reads this.
                    {"status": interface.ZONE_RANGE,
                     "distance_cm": math.floor(clearance * 10.0 + 1e-6) / 10.0}
                )
                continue

            # Phase M3. Each zone draws its own dropout, exactly as the
            # zones of a real VL53L5CX fail independently -- one zone's
            # status byte says nothing about its neighbour's. This is what
            # makes the grid degrade where the scalar cannot: a dropped
            # beam blinds get_distance() completely, while a dropped zone
            # leaves seven others to answer with.
            reading = self.sensor.read_zone_cm(clearance)
            if reading is None:
                zones.append({"status": interface.ZONE_UNUSABLE, "distance_cm": None})
            elif beyond_range:
                zones.append({"status": interface.ZONE_NO_TARGET, "distance_cm": None})
            else:
                zones.append({"status": interface.ZONE_RANGE, "distance_cm": reading})

        self.world._record(
            f"DEPTH view_deg={math.degrees(base_angle + math.pi / 2) % 360:.1f} "
            f"cols={cols}")
        # `fov_deg` is the render's own field of view, and it must be: the
        # zones above are cast on `renderer.FPV_FOV`, so publishing anything
        # else would point `robot/safety.py`'s path cone somewhere the rays
        # never went.
        # `pan_deg`: where the grid points relative to the body (3.18 part
        # 2). It is cast along the camera, so a peek swings it -- and the
        # safety layer must know, or it reads a side wall as the way ahead.
        pan_deg = math.degrees(renderer.normalize_angle(base_angle - self.world.theta))
        return {"rows": 1, "cols": cols, "pan_deg": round(pan_deg, 4),
                "fov_deg": math.degrees(renderer.FPV_FOV), "zones": zones,
                # 3.237.A: SIM_FLOOR_BAND=0 withholds the band, as a body
                # without a depth driver does (the Rover today: `no_floor_band`).
                **({"floor": self._floor_band(FLOOR_BAND_COLS, cell_cm)}
                   if os.environ.get("SIM_FLOOR_BAND", "1") != "0" else {}),
                **({"drop": self._drop_block(cell_cm)} if self.drop_sensor else {})}

    def _floor_sensor(self):
        """S5's sensor model for the floor band, with its OWN random stream
        (3.74 review). Drawing from the level row's would shift every later
        level-row and scalar reading, so a seeded noisy run in a house with
        no heights would stop repeating. Same settings, fixed seed."""
        if getattr(self, "_floor_model", None) is None:
            import dataclasses
            import random
            self._floor_model = dataclasses.replace(self.sensor, rng=random.Random(374))
        return self._floor_model

    def _floor_band(self, cols: int, cell_cm: float) -> dict:
        """The depth camera's floor band (3.74 part A): per zone, the
        nearest thing of ANY height -- a sock as much as a wall -- along the
        body's heading, as a range from the lens (`origin_x_cm` ahead of the
        centre), the march's overshoot taken off so it never overstates.

        A separate block, not a second row of `zones`: it is another sensor
        at another pose (body-fixed, 73 deg), and a row would claim the
        level row's `pan_deg` and `fov_deg`. Its zones keep the tri-state:
        nearer than `min_range_cm` is UNUSABLE (inside the stereo's MinZ),
        nothing within `max_range_cm` is NO_TARGET, and S5's sensor model,
        when configured, drops and perturbs each zone independently."""
        fov = math.radians(FLOOR_BAND_FOV_DEG)
        solid = self.world.solid_cells
        theta = self.world.theta
        off = FLOOR_BAND_ORIGIN_X_CM / cell_cm
        px = self.world.x + off * math.cos(theta)
        py = self.world.y + off * math.sin(theta)
        max_cells = FLOOR_BAND_MAX_CM / cell_cm + 0.01
        zones = []
        k = FLOOR_BAND_RAYS_PER_COL
        for i in range(cols):
            # `cast_ray_exact()`: never further than the march, and cheaper
            # (3.18). The zone publishes its nearest ray's bearing with its
            # range -- where in the zone the thing is: a range placed at the
            # zone's centre put a wall just outside the corridor inside it
            # (3.74 B2 pilot).
            rel_rays = [-fov / 2 + fov * (i + (j + 0.5) / k) / cols for j in range(k)]
            dist_cells, rel = min(
                (renderer.cast_ray_exact(self.world.layout, px, py, theta + r,
                                         solid=solid, max_dist=max_cells), r)
                for r in rel_rays)
            clearance = dist_cells * cell_cm
            # A ray that reached its own horizon met nothing: that is not a
            # range of exactly `max_range_cm`.
            if dist_cells >= max_cells or clearance > FLOOR_BAND_MAX_CM:
                zones.append({"status": interface.ZONE_NO_TARGET, "distance_cm": None})
                continue
            reading = clearance if self.sensor is None else self._floor_sensor().read_zone_cm(clearance)
            if reading is not None and reading > FLOOR_BAND_MAX_CM:
                # Noise may not carry a reading past the reach this block
                # declares.
                zones.append({"status": interface.ZONE_NO_TARGET, "distance_cm": None})
            elif reading is None or reading < FLOOR_BAND_MIN_CM:
                zones.append({"status": interface.ZONE_UNUSABLE, "distance_cm": None})
            else:
                zones.append({"status": interface.ZONE_RANGE, "distance_cm": round(reading, 1),
                              "bearing_deg": round(math.degrees(rel), 3) + 0.0})   # never -0.0 (ARM)
        phantom = phantom_setting(os.environ.get("SIM_DEPTH_PHANTOM", ""))
        if phantom is not None:
            self._add_phantoms(zones, cols, *phantom)
        return {"cols": cols, "fov_deg": FLOOR_BAND_FOV_DEG, "pan_deg": 0.0,
                "origin_x_cm": FLOOR_BAND_ORIGIN_X_CM, "min_range_cm": FLOOR_BAND_MIN_CM, "max_range_cm": FLOOR_BAND_MAX_CM,
                "zones": zones}

    def _add_phantoms(self, zones: list, cols: int, share: float, near: float, far: float) -> None:
        """3.252: the Rover's near-field garbage, on its own seeded stream."""
        rng = getattr(self, "_phantom_rng", None)
        if rng is None:
            import random
            rng = self._phantom_rng = random.Random(3252)
        for i in range(cols):
            hit, d = rng.random() < share, rng.uniform(near, far)
            z = zones[i]
            # A real thing nearer wins, and an unusable zone stays unusable:
            # a thing inside MinZ or a dropout is not a range (code review).
            if (not hit or z["status"] == interface.ZONE_UNUSABLE
                    or (z["status"] == interface.ZONE_RANGE and z["distance_cm"] <= d)):
                continue
            bearing = -FLOOR_BAND_FOV_DEG / 2 + FLOOR_BAND_FOV_DEG * (i + 0.5) / cols
            zones[i] = {"status": interface.ZONE_RANGE, "distance_cm": round(d, 1),
                        "bearing_deg": round(bearing, 3) + 0.0}

    def _drop_sensor_model(self):
        """S5's sensor model for the drop block, on its own seeded stream
        (as `_floor_sensor()`, 3.74 review): drawing from another block's
        would shift every later reading of that block."""
        if getattr(self, "_drop_model", None) is None:
            import dataclasses
            import random
            self._drop_model = dataclasses.replace(self.sensor, rng=random.Random(3159))
        return self._drop_model

    def _drop_block(self, cell_cm: float) -> dict:
        if self.drop_mode == "evidence":
            return self._drop_evidence_block(cell_cm)
        return self._drop_walk_block(cell_cm)

    def _drop_evidence_block(self, cell_cm: float) -> dict:
        """3.249: the drop block in evidence mode. Per column, a drop cell
        (`v`) met along the ray within `DROP_EVIDENCE_REACH_CM`, before a
        wall or a solid thing, is evidence (`kind: edge`, `below: true`) at
        the lip; with the S5 noise on, plus up to a row step (where the
        nearest crossing of a pixel past the lip falls) and the S5 noise and
        dropout. Anything else is NO_TARGET: no evidence, never floor seen."""
        fov = math.radians(DROP_FOV_DEG)
        theta = self.world.theta
        off = DROP_ORIGIN_X_CM / cell_cm
        px = self.world.x + off * math.cos(theta)
        py = self.world.y + off * math.sin(theta)
        max_cells = DROP_EVIDENCE_REACH_CM / cell_cm + 0.01
        h = DROP_EVIDENCE_LENS_H_CM
        zones = []
        for i in range(DROP_COLS):
            rel = -fov / 2 + fov * (i + 0.5) / DROP_COLS
            kind, dist_cells = renderer.cast_ray_drop(self.world.layout, px, py, theta + rel,
                                                      solid=self.world.solid_cells,
                                                      max_dist=max_cells)
            end = dist_cells * cell_cm
            reading = None
            if kind == "edge" and DROP_NEAR_CM <= end <= DROP_EVIDENCE_REACH_CM:
                reading = end
                if self.sensor is not None or getattr(self, "_drop_model", None) is not None:
                    model = self._drop_sensor_model()
                    reading = model.read_zone_cm(end)
                    if reading is not None:
                        reading += model.rng.uniform(0.0, (end * end + h * h) * DROP_EVIDENCE_ROW / h)
            if reading is None or reading < DROP_NEAR_CM:
                zones.append({"status": interface.ZONE_NO_TARGET, "distance_cm": None})
            else:
                zones.append({"status": interface.ZONE_RANGE, "distance_cm": round(reading, 1),
                              "kind": "edge", "below": True})
        return {"mode": "evidence", "cols": DROP_COLS, "fov_deg": DROP_FOV_DEG, "pan_deg": 0.0,
                "origin_x_cm": DROP_ORIGIN_X_CM, "near_cm": DROP_NEAR_CM,
                "far_cm": DROP_EVIDENCE_REACH_CM, "zones": zones,
                "frame": int(self.world.sim_time * DROP_EVIDENCE_FPS)}

    def _drop_walk_block(self, cell_cm: float) -> dict:
        """The depth camera's `drop` block (3.159 D1): per column, how far
        from the lens the floor is seen without a break, and what ended it
        -- `kind: "edge"` (the floor drops away: a `v` cell) or `"thing"` (a
        wall or an object, the other blocks' business). Floor to the reach
        is NO_TARGET; an end inside the stereo's MinZ, or a dropout, is
        UNUSABLE (M3). The floor band's lens, field and columns: one camera."""
        fov = math.radians(DROP_FOV_DEG)
        theta = self.world.theta
        off = DROP_ORIGIN_X_CM / cell_cm
        px = self.world.x + off * math.cos(theta)
        py = self.world.y + off * math.sin(theta)
        max_cells = DROP_FAR_CM / cell_cm + 0.01
        zones = []
        for i in range(DROP_COLS):
            rel = -fov / 2 + fov * (i + 0.5) / DROP_COLS
            kind, dist_cells = renderer.cast_ray_drop(self.world.layout, px, py, theta + rel,
                                                      solid=self.world.solid_cells,
                                                      max_dist=max_cells)
            end = dist_cells * cell_cm
            if kind is None or end > DROP_FAR_CM:
                zones.append({"status": interface.ZONE_NO_TARGET, "distance_cm": None})
                continue
            reading = end if self.sensor is None else self._drop_sensor_model().read_zone_cm(end)
            if reading is not None and reading > DROP_FAR_CM:
                zones.append({"status": interface.ZONE_NO_TARGET, "distance_cm": None})
            elif reading is None or reading < DROP_NEAR_CM:
                zones.append({"status": interface.ZONE_UNUSABLE, "distance_cm": None})
            else:
                zones.append({"status": interface.ZONE_RANGE, "distance_cm": round(reading, 1),
                              "kind": kind})
        return {"cols": DROP_COLS, "fov_deg": DROP_FOV_DEG, "pan_deg": 0.0,
                "origin_x_cm": DROP_ORIGIN_X_CM, "near_cm": DROP_NEAR_CM, "far_cm": DROP_FAR_CM,
                "zones": zones}

    def scan_expected(self) -> bool:
        """3.274: the simulator casts a scan every call -- a lidar body."""
        return True

    def set_lights(self, base: int, head: int) -> dict:
        """3.252.D: kept, as the Rover's board keeps them; nothing is lit."""
        self._lights = (int(base), int(head))
        self.lights_sets += 1
        return {"ok": True, "base": self._lights[0], "head": self._lights[1]}

    def lights_status(self) -> dict:
        return {"base": self._lights[0], "head": self._lights[1],
                "sets": self.lights_sets, "route": "sim"}

    def get_scan(self, max_range_m: Optional[float] = None) -> dict:
        """A 360-degree scan cast from the robot's own position -- R2.

        One beam per degree off the BODY heading, clockwise-positive with 0
        dead ahead: the lidar is on the deck and does not pan, so this uses
        `theta`, never `view_angle()` -- the opposite choice from
        `get_depth_grid()`, which is the camera's field. Ranges come from
        `renderer.cast_ray()`, the geometry the picture is drawn from and
        the ring `MockWorld` builds its map out of, measured from the
        LIDAR's position, `LIDAR_OFFSET_M` ahead of the centre --
        the URDF's `laser` frame (3.27). Consumers that judge distance to
        the chassis move returns into the body frame
        (`robot.safety.scan_points_cm()`).

        **`range_max_m` is the RPLidar C1's 12 m** (`LIDAR_RANGE_M`). It
        was the camera renderer's 4.2 m horizon until a house at real size
        exposed the gap: from the user's own foyer SLAM mapped almost nothing
        and nav2 refused every goal as "off the global costmap". A beam that
        reaches the range has no return and reads None, which is information
        about empty space. **`max_range_m` is honoured** (3.18): beams stop
        there and read None beyond it, while `range_max_m` still states the
        sensor's own 12 m -- the hint trims this call, not the sensor. The
        safety layer asks for ~0.6 m; SLAM asks for everything. A hinted
        beam is also cast exactly rather than by the march (never further,
        see `renderer.cast_ray_exact()`). The first-step
        overshoot is reported at its upper bound here, unlike the depth
        grid: a scan feeds a MAP, which wants the wall where it is, not the
        safety veto, which wants it where it might be.
        """
        rays = 360
        reach_m = LIDAR_RANGE_M if max_range_m is None else min(LIDAR_RANGE_M, max_range_m)
        max_cells = reach_m / DEFAULT_CELL_M
        # A range-hinted scan is the safety layer's, and is cast EXACTLY
        # (`renderer.cast_ray_exact()`): never further than the march, and
        # ~5x cheaper, which matters at one scan per control period. The full
        # scan -- SLAM's -- keeps the march its map is pinned to.
        cast = renderer.cast_ray if max_range_m is None else renderer.cast_ray_exact
        # The lidar's plane only: a sock is under every beam (3.74).
        solid = self.world.lidar_solid_cells
        # 3.374.A: a thing whose top meets the plane returns on some beams
        # of some scans (`SIM_LIDAR_GRAZE`); None: every beam sees `solid`.
        beam_solid = self.world.lidar_beam_solid()
        # Cast from the LIDAR, not the centre: it sits `LIDAR_OFFSET_M` ahead of
        # the rotation centre on the Rover (3.27), which is where the URDF's
        # `laser` frame puts every beam SLAM and the safety layer read.
        ox = self.world.x + LIDAR_OFFSET_M / DEFAULT_CELL_M * math.cos(self.world.theta)
        oy = self.world.y + LIDAR_OFFSET_M / DEFAULT_CELL_M * math.sin(self.world.theta)
        ranges = []
        for i in range(rays):
            rel = math.radians(-180 + i)
            dist = cast(self.world.layout, ox, oy, self.world.theta + rel,
                        solid=solid if beam_solid is None else beam_solid(),
                        max_dist=max_cells)
            ranges.append(None if dist >= max_cells
                          else round(dist * DEFAULT_CELL_M, 4))
        return {"usable": True, "angle_min_deg": -180.0, "angle_increment_deg": 1.0,
                "range_min_m": 0.0, "range_max_m": LIDAR_RANGE_M,
                "ranges_m": ranges}

    def get_odometry(self) -> dict:
        """Real odometry, because the grid world knows where it put us.

        Path length rather than displacement, per the interface: every
        metre actually covered adds to it, including a reverse, and a move
        that was BLOCKED adds nothing because the robot did not go
        anywhere. `step()` accumulates what `GridWorld.translate()` really
        managed, so this is a sum of truths rather than of intentions --
        which is what an encoder measures and a commanded distance is not.

        **As of R0 it is integrated from the wheels rather than counted in
        cells**, and that is the point rather than a refactor: a cell count
        could only ever report multiples of 30cm, so a policy pacing itself
        on distance travelled (`brain/tiered.py`'s cold-search interval)
        could not see a 4cm nudge at all. `get_wheel_state()` publishes the
        same motion per wheel, and the two agree by construction -- one is
        the forward kinematics of the other.

        Heading is the body heading, never the view heading: a pan changes
        what the camera sees and moves no wheels. `get_depth_grid()` casts
        off the VIEW angle and this reports the BODY one, and the two
        differing is correct rather than an inconsistency. Continuous now,
        so a 45-degree turn reports 45 degrees.
        """
        return {
            "usable": True,
            "distance_m": round(self._path_m, 4),
            "heading_deg": round((self.world.heading_deg - self._heading0) % 360.0, 4) % 360.0,
        }

    def get_distance(self) -> float:
        """Distance in cm, matching the real ultrasonic sensor's units.
        Grid cells are treated as ~30cm for rough realism.

        With no sensor model configured (the default), this is exactly
        `cells * 30.0`, always a multiple of 30 and never above the room to
        the bumper (3.446). With one configured, the reading goes
        through `DistanceSensorModel.read()` instead -- see that class's
        docstring for the noise/dropout/range/latency it adds."""
        cell_cm = self.sensor.cell_cm if self.sensor else DEFAULT_CELL_CM
        cells = self.world.distance_ahead(
            front_cells=max(ROBOT_HALF_CELL, self._half_length_cm / cell_cm))
        if self.sensor is None:
            return round(cells * cell_cm, 1)
        if self.realtime and self.sensor.read_latency_s:
            time.sleep(self.sensor.read_latency_s)
        return self.sensor.read(cells)

    # ---------- internal ----------

    def _speed_duration_to_cells(self, speed: int, duration: float) -> int:
        speed = max(0, min(100, speed))
        cells = (speed / 100.0) * CELLS_PER_SECOND_AT_FULL_SPEED * duration
        return max(1, round(cells)) if speed > 0 and duration > 0 else 0

    def _pivot(self, degrees: float) -> dict:
        """Turn in place by `degrees` -- positive to the robot's right --
        through counter-rotating wheels.

        A pivot rather than an arc, which is correct for the differential
        chassis chosen in `PLAN-onboard-perception.md` 1.1 and is the whole
        reason S6's Ackermann half could be retired. Zero net travel, so
        `get_odometry()`'s `distance_m` does not move -- a property
        `tests/test_robot_contract.py` pins directly.
        """
        if degrees == 0:
            return {"heading": self.world.heading.name,
                    "heading_deg": self.world.heading_deg}
        w = WHEEL_MAX_RAD_S
        # omega_body = (v_right - v_left) / track, with v_left = -v_right.
        # At full wheel speed on the placeholder track width that is ~400
        # deg/s, so a quarter-turn verb occupies ~0.23s. Faster than the real
        # chassis will pivot, and deliberately not tuned here: the verb layer
        # is instantaneous as far as every existing caller is concerned
        # (`_settle()` sleeps the declared `duration`, not this), and picking
        # a turn rate is a calibration question for a measured track width
        # rather than a guess to bake in now.
        omega = 2 * w * WHEEL_RADIUS_M / TRACK_WIDTH_M
        dt = math.radians(abs(degrees)) / omega
        # theta increases to the RIGHT; the body turns left (omega positive,
        # right wheel forward) when theta should decrease.
        sign = -1.0 if degrees > 0 else 1.0
        self.drive_wheels(-sign * w, sign * w, dt)
        self.world._record(
            f"TURN {degrees:+.1f}deg heading={self.world.heading.name} "
            f"heading_deg={self.world.heading_deg:.1f}"
        )
        return {"heading": self.world.heading.name,
                "heading_deg": self.world.heading_deg}

    def _settle(self, duration: float):
        """No-op unless self.realtime is set (config/robot.yaml's
        sim.realtime, Phase S4). Before this, PLAN-sim-hardening.md
        section 3.1 was literally true: "the watchdog's async loop is
        never executed by any test" -- there was no way for an action to
        occupy any wall-clock time at all, sim or live. Enabling this
        makes a move actually take its declared duration, which is what
        lets robot/server.py's watchdog readout climb mid-move instead of
        only between moves, and what stops speed/duration from being
        decorative. Off by default so the unit suite (and every
        tests/demo_*.py script) stays exactly as fast as it always was --
        this is a live/manual-testing and integration-test knob, not
        something the automated suite should pay for by default."""
        if self.realtime and duration > 0:
            time.sleep(duration)
