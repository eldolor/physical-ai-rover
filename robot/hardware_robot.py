# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/hardware_robot.py

Phase R7 (`PLAN-ros-alignment.md` 3.16), redone for the UGV Rover in 3.25 --
the real robot's MOTORS, as a `RobotInterface` backend: the Rover's ESP32
board (the Waveshare **ROS Driver**, `ugv_base_ros`) over serial,
newline-delimited JSON at 115200 baud. The JSON is that firmware's; the line
is the ESP32's UART0, reached through the board's USB bridge (`/dev/ttyUSB*`)
or the header UART (`/dev/ttyTHS*`) -- `ROBOT_SERIAL` picks which
(`GUIDE-robot-base.md` section 1, "Layer 2 on the UGV Rover").

This is the backend `robot/factory.py`'s `mode: hardware` has pointed at
since Phase 0, and it is why hardware day is a config change: the robot
server, its safety vet, its watchdog and the whole ROS chain above it talk to
this exactly as they talk to `MockRobot`. The serial port belongs HERE, not
to a ROS plugin, so `robot/safety.py` stays the last word on every path
(3.15, 3.16).

**The board is the motors and the camera's pan-tilt** (3.220; only the
motors until then). Camera, lidar and depth are other devices;
until their drivers exist, `sensors` supplies them -- a real driver on the
robot, the simulated body in the sim (`sim/fake_esp32.py` turns that body's
wheels). With no `sensors` every sensing method answers the interface's
honest "unusable" default.

**What the firmware makes of this backend** (read from its source, 3.25):

* `T:1` is closed-loop wheel speed, m/s, in the Rover's stock mainType 2 --
  no firmware change (the General Driver R7 was first written against was
  open loop there).
* The `1001` frame, streamed at most every 50 ms, carries MEASURED wheel
  speeds and **`odl`/`odr`: each wheel's travel since the board booted, in
  whole centimetres**. Positions are the speeds integrated, then clamped
  into the centimetre each odometer allows (`_anchor()`): the integral alone
  drifts with every lost line and mistimed interval, the odometer alone is
  3.3 degrees of heading per centimetre, and together the error stays under
  a centimetre with sub-centimetre resolution.
* A reboot zeroes the odometers and forgets the host's set-up. Odometry by
  contract never jumps, so a jump in `odl`/`odr` is taken as a reboot: the
  origin moves to absorb it and the set-up is sent again.
* The board's own heartbeat (`T=136`) stops the motors when commands stop,
  independently of this process: set to `HEARTBEAT_MS`, four wheel periods,
  so a dead robot server's last setpoint runs for at most that long (3.216).

**No fresh feedback, no wheel motion** (3.34). With no frame for
`FEEDBACK_STALE_S` -- a dropped link, or a board that hears commands but
has stopped reporting -- the wheels and odometry answer "unusable", a
standing command is zeroed by this process, and a non-zero command or a
verb raises `WheelFeedbackLost`. The rule lives HERE, not in the safety
layer, because the safety layer reads usable wheels as "this body really
moves": answering unusable alone would have let commands through unvetted.
A zero command and `stop()` are never refused, and never raise on a dead
port -- the board's heartbeat is what stops it then.

**A board that cannot hear serial** (3.217, a stopgap): with `command_url`
set, every command goes to the board's web route through
`robot/board_http.py` instead of down the port; feedback still arrives on
the port. A route with a command undelivered for `COMMAND_STALE_S` refuses
motion exactly as stale feedback does.

**The camera's pan-tilt** (3.220, behind `gimbal`): the gimbal's two bus
servos hang off this board. A look sends one `T:133`; where the camera
points is the board's MEASURED angle (`pan`/`tilt` in the `1001` frame,
which the firmware reports only in module type 2 -- the set-up's `T:4`
turns that on for this boot, never rewriting the boot mission), never the
angle commanded. No fresh measured angle, or a goal not reached in
`PAN_SETTLE_TIMEOUT_S`, and the pan is unknown (`None`), never a guess.

**The frame log** (3.331.B, behind `frame_log`, `ROBOT_FRAME_LOG` in
`robot/factory.py`): every line read off the board (`rx`) and every command
sent (`tx`; under the web route also each request, `dl`) goes to
`robot/frame_log.py`, which only queues here; its own thread writes.
"""

import collections
import json
import math
import os
import select
import threading
import time
from typing import Optional

from robot.board_http import HttpCommandSender
from robot.frame_log import FrameLog, stamp
from robot.interface import (
    RobotInterface, WheelFeedbackLost, unusable_attitude, unusable_battery, unusable_grid,
    unusable_odometry, unusable_scan, unusable_wheels)
from robot.attitude import AttitudeEstimator, ImuAlive
from robot.serial_port import open_serial  # moved 3.266; tests import it from here too
from robot.body import BodyDescription, load_body, nominal as _nominal_body

# Y8 (3.278): the chassis numbers -- wheel radius, track, counts per rev,
# the verb step, the gimbal's limits -- are the body description's
# (bodies/rover/body.yaml: the Waveshare UGV Rover, PLAN-ros-alignment.md
# 3.21, the ROS Driver firmware's mainType 2 values, which the URDF carries
# too; 660 = 11 lines x 2 (half quad) x 30:1), read per instance from the
# description robot/factory.py hands `HardwareRobot(body=)` (else the
# nominal Rover's). Y7's module aliases are gone.
# The firmware's own window for a T:1 wheel speed (setGoalSpeed(): an input
# outside +/-2.0 m/s is DROPPED and the previous setpoint keeps running).
# The host scales into it rather than letting a command vanish (handoff 4j).
BOARD_MAX_WHEEL_M_S = 2.0
BATTERY_PLAUSIBLE_V = (6.0, 30.0)   # a pack's reading, 3S and up (3.76 K1)
# Odometers back at zero while the estimate is this far from them: a board
# that rebooted and started counting again (`_absorb_reboot()`).
REBOOT_JUMP_M = 0.03
# Two feedback intervals: a frame later than this is lost, not late, and the
# last speed is no longer a fair guess.
EXTRAPOLATE_MAX_S = 0.10
# 3.397: what the travel is carried forward on. The board's `L`/`R` are the
# firmware's `speedGetA`, the edges of ONE loop (~10 ms), so at 0.20 m/s they
# read 0.150, 0.187 or 0.225 (one edge a loop is 0.038 m/s): carried 50 ms,
# up to 2 mm a wheel. On the fork's tenth-millimetre odometers the travel
# over the last frame interval gives the speed to about 0.004 m/s. That figure is
# the interval's average, so it is used only while the speed holds: the same
# sign as the board's over this interval and the one before, within
# CARRY_AGREE_M_S of it (a steady 0.202 m/s wheel read as low as 0.150 on
# the fakes, 0.052 off; so a carried speed is never further from the
# board's than its own noise), within CARRY_STEADY_M_S of the interval
# before (a ramp gentler than that is carried at most ~1 mm off over
# EXTRAPOLATE_MAX_S), and over CARRY_MIN_DT_S to EXTRAPOLATE_MAX_S (two
# 0.1 mm buckets over a short interval are no speed; a long one, frames
# lost, is an average that no longer says what the wheel does now). Otherwise the speed is changing, a
# stop and a start included, and the board's newer figure is kept, as
# before 3.397.
CARRY_AGREE_M_S = 0.06
CARRY_STEADY_M_S = 0.02
CARRY_MIN_DT_S = 0.03
# The fastest a board crystal is taken to drift against the host (3.76 B7):
# ESP32 crystals are specified at tens of ppm; 200 ppm leaves room.
CLOCK_DRIFT_MAX = 200e-6
# The board stops its own motors after this much silence from THIS process:
# what stops the wheels when the robot server dies, hangs or loses the line.
# It is not ordered against the 1 s watchdog, which watches the brain: while
# the server lives it re-sends a standing command every 50 ms wheel period,
# so a brain silence never starves the board. Four periods (3.216: the
# longest gap between sends while moving was 52 ms in every kill sweep);
# 1.5 s until 3.216 let a kill mid-FORWARD drive 45 cm at 0.3 m/s into the
# wall. robot/safety.py's stop distance holds the travel it allows
# (`BOARD_HEARTBEAT_S`).
HEARTBEAT_MS = 200
# 3.34: no frame for this long and the wheels are no longer measured --
# five of the board's 50 ms feedback intervals, so bunched and dropped lines
# never trip it, and below the robot server's 1 s watchdog, so it acts
# first. It watches the board-to-host direction; the board's heartbeat
# watches host-to-board, so the two are not ordered (3.216).
FEEDBACK_STALE_S = 0.25
# 3.451: a reboot the clock and the odometers did not show. The firmware's
# setup() waits 1.2 s and 0.5 s before its first frame (ROS_Driver.ino at
# 2e7df97), so every real reboot is at least 1.7 s of silence: a frame after
# more than this much gets the set-up again (`_restore_set_up()`).
BOOT_SILENCE_S = 1.0
# ...and on the serial line, which never answers, the heartbeat and the lamps
# go again this often. Never faster than twice HEARTBEAT_MS (pinned): slower
# than the heartbeat, it could not hold the wheels on even if `T:136` fed the
# heartbeat, which by the source it does not.
SET_UP_REFRESH_S = 1.0
# A verb's speed: 2 moves per second at speed 100, as MockRobot's verbs; one
# move is the body's `verbs.step_m` (`self.move_m`, Y8).
MOVES_PER_SECOND_AT_FULL_SPEED = 2.0

# 3.220: the pan-tilt. A look's pan, as the simulator's (grid_world's
# PAN_ANGLE_RAD), so a peek means the same on both; it is also the URDF's
# `pan_limit`, set by the camera's cable, and no command goes past it.
# At +/-90 nothing touches and the cable stays slack, by eye on the board
# (3.220 criterion 6, 2026-11-26).
LOOK_PAN_DEG = 90.0
# The pan's limits are the description's gimbal (`self.pan_limits_deg`; the
# clamp takes both ends, review).
# Level: what the set-up and look-center send (3.220.C: left and right keep
# the tilt). Every tilt is clamped here: -30 is the firmware's own floor
# (gimbalCtrlSimple()); +30 clears the chassis by eye on the board (3.220
# criterion 6, 2026-11-26).
LOOK_TILT_DEG = 0.0
# The tilt's limits: the description's gimbal (`self.tilt_limits_deg`).
# The firmware's +Y is up: watched on the board, Y=+15 tilted the camera up
# (3.220 criterion 6, 2026-11-26). Commands only: reads wait on 3.223.
TILT_SIGN = 1
# How long a look at rest waits for the tilt to arrive, at most (never a
# fault: the tilt is reported, not judged). 5 deg takes the servo ~20 ms.
TILT_SETTLE_WAIT_S = 0.3
# The firmware's +X is clockwise (to the right), our `pan_deg`'s sense:
# watched on the board, X=+30 turned the camera right (3.220 criterion 6,
# 2026-11-26). Proven for commands only: the read side waits on 3.223.
PAN_SIGN = 1
# Measured within this of the goal: reached. The command is whole degrees
# (Arduino's map() truncates) and a servo tick is 0.088 deg.
PAN_SETTLED_DEG = 3.0
# A goal not reached in this long: the command was lost (a Wi-Fi request
# the board never ran) or the servo is not moving. A 90 deg swing takes the
# ST3215 about 0.35 s at its top speed; the rest is the route's retries.
PAN_SETTLE_TIMEOUT_S = 1.5
# The module type whose feedback carries the gimbal's angle (json_cmd.h
# CMD_MODULE_TYPE: 0 nothing, 1 RoArm, 2 Gimbal).
GIMBAL_MODULE = 2
# Frames without the angle this long, and T:4 is sent again (at most this
# often): what recovers a board reboot that the odometers did not show.
GIMBAL_MODULE_RESEND_S = 1.0


# 3.28-3.29: our firmware fork adds `odlt`/`odrt` (the odometers in whole
# tenths of a millimetre -- finer than one 0.38 mm encoder edge, so none is
# lost; 3.28's whole millimetres left the estimate at rest up to 1.3 deg out)
# and `ms` (the board's millis() when the frame was built). Stock frames
# lack them, and then everything below is exactly 3.25's.
TENTH_MM = 1e-4  # a unit, not a measurement (the wall linter looks for copied measurements)
CM = 0.01
MILLIS_WRAP = 1 << 32


def _bucket(odo: int, unit: float = CM):
    """The travel, m, a truncated whole-unit odometer reading allows:
    `(long)(x)` truncates toward zero, so n > 0 means [n, n+1), n < 0
    means (n-1, n], and 0 means (-1, 1) units."""
    if odo > 0:
        return odo * unit, (odo + 1) * unit
    if odo < 0:
        return (odo - 1) * unit, odo * unit
    return -unit, unit


def _bucket_centre(odo: int, unit: float = CM) -> float:
    lo, hi = _bucket(odo, unit)
    return (lo + hi) / 2.0


def _finite_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _fork_keys(frame: dict):
    """(odometers in tenths of a mm, ms) if the frame is the fork's, else
    None. All three or none: a partial set is treated as stock."""
    odo, ms = (frame.get("odlt"), frame.get("odrt")), frame.get("ms")
    if all(isinstance(v, int) and not isinstance(v, bool) for v in (*odo, ms)):
        return odo, ms
    return None


class HardwareRobot(RobotInterface):
    def __init__(self, port: str, sensors: Optional[RobotInterface] = None,
                 baud: int = 115200, track_scrub: float = 1.0, lidar=None, camera=None,
                 depth=None, command_url: Optional[str] = None, gimbal: bool = False,
                 camera_tilt_deg: Optional[float] = None,
                 body: Optional[BodyDescription] = None,
                 frame_log: Optional[FrameLog] = None, set_up_refresh: bool = True):
        self._set_up_refresh = bool(set_up_refresh)     # 3.451: ROBOT_SET_UP_REFRESH
        # 3.331.B: owned from here on, closed by close() or by a failed start.
        self._frame_log = frame_log
        try:
            self._init(port, sensors, baud, track_scrub, lidar, camera, depth, command_url,
                       gimbal, camera_tilt_deg, body)
        except BaseException:
            if frame_log is not None:
                frame_log.close()
            raise

    def _init(self, port, sensors, baud, track_scrub, lidar, camera, depth, command_url,
              gimbal, camera_tilt_deg, body):
        if not track_scrub > 0:
            raise ValueError(f"track_scrub must be positive, got {track_scrub!r}")
        # Y7 (3.277): the description `describe()` serves, calibrated for
        # this unit by robot/factory.py. Its track scrub must be the one this
        # backend turns with, or GET /body would describe another chassis.
        if body is not None and body.calibration.track_scrub != float(track_scrub):
            raise ValueError(f"track_scrub {track_scrub!r} disagrees with the body description's "
                             f"{body.calibration.track_scrub!r}")
        self._body = body
        # Y8 (3.278): the chassis numbers this instance runs with, from its
        # description (geometry is nominal: D-5 calibrates no geometry).
        chassis = body if body is not None else _nominal_body()
        diff = chassis.drive.diff
        self.wheel_radius_m = diff.wheel_radius_m
        self.counts_per_rev = diff.counts_per_rev
        self.move_m = chassis.verbs.step_m
        g = chassis.gimbal
        self.pan_limits_deg = (g.pan_min_deg, g.pan_max_deg)
        self.tilt_limits_deg = (g.tilt_min_deg, g.tilt_max_deg)
        # 3.239 (3.231's decided open-loop tilt): with the gimbal OFF, the
        # camera is pointed once -- pan 0, this tilt -- at set-up and after a
        # board reboot, and never read (module type 2's reads stall the
        # board, 3.223). Frames then carry the COMMANDED angle, said so.
        if camera_tilt_deg is not None:
            if gimbal:
                raise ValueError("camera_tilt_deg is the open-loop tilt for a gimbal that is off; "
                                 "with the gimbal on the looks point the camera (3.220)")
            t = float(camera_tilt_deg)
            lo, hi = self.tilt_limits_deg
            if not math.isfinite(t) or not lo <= t <= hi:
                raise ValueError(f"camera_tilt_deg must be within {self.tilt_limits_deg}, "
                                 f"got {camera_tilt_deg!r}")
            camera_tilt_deg = float(round(t))
        self.camera_tilt_deg = camera_tilt_deg
        self._tilt_sent = False
        self.port = port
        self.sensors = sensors
        # 3.42: the D500, read here rather than by ROS (`robot/lidar_ld19.py`):
        # when present it is THE scan, for the safety layer and for ROS
        # through the bridge alike. Without one the scan stays `sensors`'.
        self.lidar = lidar
        # 3.90 A: the camera as a stream (`robot/camera_stream.py`). When
        # present it is THE frame; without one the frame stays `sensors'`.
        self.camera = camera
        # 3.222: the OAK-D's depth (`robot/oakd_depth.py`). When present its
        # floor band and drop block are THE ones; without one the grid stays
        # `sensors'`.
        self.depth = depth
        # 3.42: (monotonic time, CCW heading in radians) per board frame, so
        # the turn since the lidar's scan was taken is the ENCODERS' answer,
        # not a rate times an age (which undercounts right after a turn slows).
        self._heading_hist = collections.deque(maxlen=60)    # 3 s at 20 Hz
        # 3.35: skid steer's EFFECTIVE track over the geometric one -- the
        # wheels scrub sideways on every turn, so the body turns less than
        # the geometric track predicts. A property of the real chassis
        # (TRACK_SCRUB / the unit's calibration file, resolved by robot/factory.py,
        # which pins it to 1.0 for the fake board's sim body). Every
        # conversion between wheel travel and body rotation here uses
        # `self._track_m`, and it is what `get_wheel_state()` publishes, so the
        # safety layer and the verb loop convert with the same number.
        # [PLACEHOLDER] 1.0 until measured on the Rover.
        self.track_scrub = float(track_scrub)
        self._track_m = diff.track_m * self.track_scrub
        # 3.217: commands over the board's web route; None is the serial line.
        self._http = (HttpCommandSender(command_url, on_event=(
            self._frame_log.put if self._frame_log is not None else None))
            if command_url else None)
        # 3.220: the pan-tilt, driven from here (off: the looks are `sensors'`).
        self.gimbal = bool(gimbal)
        self._pan_goal: Optional[float] = None      # deg, cw+, as last commanded
        self._tilt_goal = LOOK_TILT_DEG
        self._pan_goal_at: Optional[float] = None
        self._pan_reached = False
        self._pan_meas: Optional[float] = None      # deg, cw+, the board's measurement
        self._tilt_meas: Optional[float] = None
        self._pan_meas_at: Optional[float] = None
        self.gimbal_fault: Optional[str] = None
        self.gimbal_commands = 0
        self._module_sent_at = 0.0
        # 3.252.D: the front lights (T:132; IO4 base, IO5 head) as last
        # asked, and whether `_send` took it: written to the serial line, or
        # QUEUED on the web route (not proof the board obeyed). The firmware switches both
        # off at boot, so `_set_up()` sends them again after a reboot.
        self._lights_lock = threading.Lock()
        self._lights = (0, 0)
        self._lights_ok: Optional[bool] = None      # None: never sent
        self.lights_sets = 0
        try:
            self._fd = open_serial(port, baud)
        except BaseException:
            if self._http is not None:
                self._http.close()      # its thread, or it idles for good
            raise
        self._lock = threading.Lock()
        # 3.318: close() runs once. A second os.close(fd) would close whatever
        # file was handed that number since the first.
        self._closed = False
        self._close_lock = threading.Lock()
        # 3.76 B1: deciding a wheel command and writing it are one step, so
        # the board's last command is always `_cmd`. Taken before `_lock`.
        self._write_lock = threading.RLock()
        self._log_lock = threading.Lock()   # 3.331.B: a serial write and its log row
        self._cmd = (0.0, 0.0)          # rad/s, as last commanded
        # Each wheel's travel on the BOARD's odometer, m since it booted,
        # as estimated here; and what to add to make it travel since THIS
        # process started (moved, never jumped, by a board reboot).
        self._board_m = [0.0, 0.0]
        self._origin_m = [0.0, 0.0]
        self._speed = [0.0, 0.0]        # m/s, the board's last report
        self._carry = [0.0, 0.0]        # m/s, what `_travel_now_m()` carries on (3.397)
        self._moved = [None, None]      # m/s, the fork's odometers over the last interval
        # 3.70 E4: the battery, as the board's last frame put it -- the
        # firmware's `v` is `(int)(loadVoltage_V * 100)`, so centivolts.
        self._battery_v: Optional[float] = None
        # 3.247: the chassis' pitch and roll from the frame's raw IMU keys
        # (`ax`..`gz`), on the host (robot/attitude.py); `imu_frames` counts
        # the frames that carried a usable reading.
        self._attitude = AttitudeEstimator()
        self._imu_alive = ImuAlive()    # 3.461: an IMU can die while frames come
        self.imu_frames = 0
        self.imu_dropped = 0
        self.last_imu_drop: Optional[str] = None
        self._last_frame_at: Optional[float] = None
        # The fork's board clock (3.28): the last `ms`, board time unwrapped
        # since this process first heard the board (s), and the smallest
        # host-minus-board offset seen -- the one-way latency estimate a
        # delayed frame can only raise, never lower.
        self._last_ms: Optional[int] = None
        self._board_s = 0.0
        self._clock_offset: Optional[float] = None
        self.fork_frames = 0
        self.frames = 0
        self.frames_dropped = 0         # lines that were not a usable frame (3.76 B2)
        self.last_drop = None           # ...and why the last one was not
        self.board_reboots = 0          # odometer jumps taken as a reboot
        self.set_up_resends = 0         # 3.451: set-ups sent again after a silence
        self._refresh_at = math.inf     # ...and when the next refresh is due
        self.stale_zeroed = 0           # standing commands zeroed on stale feedback
        self.link_error: Optional[str] = None   # the serial line's last OSError
        self._path_m = 0.0
        self._running = True
        self._buf = b""
        self._reader_thread = threading.Thread(target=self._reader, daemon=True)
        self._reader_thread.start()
        self._set_up()

    def _set_up(self):
        """The heartbeat and continuous feedback -- sent at start, and again
        after the board reboots, which forgets both."""
        self._refresh_at = time.monotonic() + SET_UP_REFRESH_S
        self._send({"T": 136, "cmd": HEARTBEAT_MS})
        self._send({"T": 131, "cmd": 1})
        if self.gimbal:
            # 3.220: the angle in the feedback, for this boot only (T:4 is
            # RAM; T:900 would rewrite the boot mission), and the camera
            # level and ahead, so a restart never leaves it panned unknown.
            self._module_sent_at = time.monotonic()
            self._send({"T": 4, "cmd": GIMBAL_MODULE})
            self._point(0.0, tilt_deg=LOOK_TILT_DEG)
        elif self.camera_tilt_deg is not None:
            self._tilt_sent = False      # a reboot forgot it: frames carry no tilt until resent
            self._point_open_loop()
        with self._lights_lock:
            if self._lights != (0, 0) or not self._lights_sent():
                # 3.252.D: after a reboot, the boot switched them off and the
                # host still wants them. At start, off (Thermos): a server
                # that crashed with them lit must not report them off; and
                # an off the line refused, or the web route dropped, is
                # tried again (review, Thermos).
                self._lights_ok = self._send(self._lights_cmd(*self._lights))

    def _restore_set_up(self) -> None:
        """3.451: frames came back after a silence long enough to be a boot,
        or came for the first time (a set-up sent while the board boots is
        lost). What the board already holds changes nothing. Never `T:131`
        (a frame just came), nor the gimbal's centring: a silence that was
        only lost lines must not undo a look."""
        self._send_refresh()
        if self.camera_tilt_deg is not None:
            self._point_open_loop()

    def _send_refresh(self) -> None:
        """The heartbeat, which `T:136` sets and does not feed, and the
        lamps as last asked: under `_lights_lock`, as `set_lights()` sends,
        so an older value never follows a newer one."""
        self._refresh_at = time.monotonic() + SET_UP_REFRESH_S
        self._send({"T": 136, "cmd": HEARTBEAT_MS})
        with self._lights_lock:
            self._lights_ok = self._send(self._lights_cmd(*self._lights))

    def _refresh_if_due(self) -> None:
        """3.451, on the reader: the serial line only. The web route answers
        or tries again, and a request there could sit in front of a stop."""
        if (self._set_up_refresh and self._http is None and self._fresh()
                and time.monotonic() >= self._refresh_at):
            self._send_refresh()

    # ---------- the front lights (3.252.D) ----------

    @staticmethod
    def _lights_cmd(base: int, head: int) -> dict:
        return {"T": 132, "IO4": int(base), "IO5": int(head)}

    def set_lights(self, base: int, head: int) -> dict:
        """`T:132` through `_send`: the serial line, or 3.217's web route,
        where a stop submitted after it still goes first (board_http.py).
        The range is the caller's to check (the route refuses, 422)."""
        base, head = int(base), int(head)
        with self._lights_lock:
            ok = self._send(self._lights_cmd(base, head))
            self._lights, self._lights_ok = (base, head), ok
            self.lights_sets += 1
        out = {"ok": bool(ok), "base": base, "head": head}
        if not ok:
            out["reason"] = "not_sent"
        return out

    def _lights_sent(self) -> Optional[bool]:
        """Under `_lights_lock`. False when the web route dropped the newest
        light, this set's (Thermos; review): the lamps may not show it. An
        older light dropped behind it does not count."""
        if (self._lights_ok and self._http is not None
                and self._http.newest_light == "dropped"):
            return False
        return self._lights_ok

    def lights_status(self) -> dict:
        with self._lights_lock:
            return {"base": self._lights[0], "head": self._lights[1],
                    "sent": self._lights_sent(), "sets": self.lights_sets,
                    "route": "serial" if self._http is None else "http",
                    # 3.252.D (review): lights the web route gave up on
                    # unanswered; the lamps may not show `base`/`head`.
                    "dropped": 0 if self._http is None else self._http.lights_dropped}

    def _point_open_loop(self) -> bool:
        """3.239: one goal, no T:4 (the board obeys T:133 in any module type:
        sim/fake_esp32.py, from the firmware's source). Until a send has
        gone out, frames carry no tilt (review: never stamp a tilt the line
        refused); `get_camera_frame` tries again."""
        self.gimbal_commands += 1
        self._tilt_sent = bool(self._send({"T": 133, "X": 0,
                                           "Y": int(TILT_SIGN * self.camera_tilt_deg),
                                           "SPD": 0, "ACC": 0}))
        return self._tilt_sent

    # ---------- the wire ----------

    def _send(self, obj: dict) -> bool:
        """Write one command; False (never an exception) if the line is
        gone, so a stop on a dead port still returns -- the board's
        heartbeat stops the wheels then. Over the web route (3.217) it is
        False when the route is stale and `obj` was a non-zero wheel
        command: a zero went in its place."""
        if self._http is not None:
            ok = self._http.submit(obj)     # it logs its own tx, dl and gone rows (3.331.B)
            if not ok:
                self.link_error = ("the web route to the motor board is not delivering"
                                   + (f": {self._http.last_error}" if self._http.last_error else ""))
            return ok
        flog = self._frame_log
        if flog is None:
            return self._write_line(obj)
        # 3.331.B: the write, its id and its row in one step, so the log's
        # order is the wire's (the reader's sends take no `_write_lock`).
        # A leaf lock: nothing is taken inside it but the log's own.
        with self._log_lock:
            mono, wall = stamp()
            ok = self._write_line(obj)
            flog.put({"dir": "tx", "route": "serial", "mono": mono, "wall": wall,
                      "written": time.monotonic(), "id": flog.command_id(),
                      "cmd": dict(obj), "ok": ok})     # a copy: the writer serialises later
        return ok

    def _write_line(self, obj: dict) -> bool:
        try:
            os.write(self._fd, (json.dumps(obj) + "\n").encode())
            return True
        except OSError as e:
            self.link_error = str(e)
            return False

    def _fresh(self) -> bool:
        """Whether the wheels are being measured: a frame arrived within
        `FEEDBACK_STALE_S`. Arrival time, not the board's clock -- the
        question is whether the HOST is hearing the board."""
        return (self._last_frame_at is not None
                and time.monotonic() - self._last_frame_at <= FEEDBACK_STALE_S)

    def _zero_if_stale(self) -> None:
        """3.34: the body stops its own wheels when it stops hearing them.
        Run by the reader thread on every pass (at most 0.1 s apart), so a
        standing command outlives its feedback by at most that."""
        with self._write_lock:
            with self._lock:
                routed = self._http is None or not self._http.stale()
                if self._cmd == (0.0, 0.0) or (self._fresh() and routed):
                    return
                self._cmd = (0.0, 0.0)
                self.stale_zeroed += 1
            self._send({"T": 1, "L": 0.0, "R": 0.0})

    def feedback_status(self) -> dict:
        """The board link, for `/health` -- description, never a verdict
        (M5): a board can go quiet for reasons no release is to blame for."""
        with self._lock:
            age = (None if self._last_frame_at is None
                   else round(time.monotonic() - self._last_frame_at, 3))
            return {"fresh": self._fresh(), "age_s": age,
                    "stale_after_s": FEEDBACK_STALE_S, "frames": self.frames,
                    "board_reboots": self.board_reboots,
                    "set_up_resends": self.set_up_resends,      # 3.451
                    "set_up_refresh": self._set_up_refresh and self._http is None,
                    "stale_zeroed": self.stale_zeroed,
                    "frames_dropped": self.frames_dropped,
                    "last_drop": self.last_drop,
                    "fork_firmware": self._last_ms is not None,
                    "imu_frames": self.imu_frames,          # 3.247
                    "imu_dropped": self.imu_dropped,
                    "last_imu_drop": self.last_imu_drop,
                    "imu_deaths": self._imu_alive.deaths,   # 3.461
                    "track_scrub": self.track_scrub,
                    "link_error": self.link_error,
                    "command_route": "serial" if self._http is None else "http",
                    "gimbal": self._gimbal_locked(time.monotonic()) if self.gimbal else None,
                    "command": None if self._http is None else self._http.status(),
                    # 3.331.B: the frame log, or None when ROBOT_FRAME_LOG is unset.
                    "frame_log_dropped": (0 if self._frame_log is None
                                          else self._frame_log.dropped),
                    "frame_log": (None if self._frame_log is None
                                  else self._frame_log.status())}

    def _reader(self):
        # select() with a timeout rather than a bare blocking read: on macOS,
        # closing a pty while another thread sits in read() on it hangs the
        # close -- the first contract-suite run never got past teardown.
        while self._running:
            self._zero_if_stale()
            self._refresh_if_due()
            try:
                ready, _, _ = select.select([self._fd], [], [], 0.1)
                if not ready:
                    continue
                chunk = os.read(self._fd, 4096)
                heard = stamp()             # 3.331.B: the lines' arrival
            except (OSError, ValueError) as e:
                # The line is gone. No more frames, so the readings go stale
                # by themselves; what is left is to say why.
                self._link_lost(str(e))
                return
            if not chunk:
                # 3.76 B3: readable yet empty is a hung-up line (a USB unplug);
                # looping on it spins a core beside the wheel loop.
                self._link_lost("the serial line hung up (end of file)")
                return
            self._buf += chunk
            flog = self._frame_log
            while b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
                counted = self.frames
                try:
                    frame = json.loads(line)
                    if isinstance(frame, dict) and frame.get("T") == 1001:
                        self._on_base_feedback(frame)
                except Exception as e:  # noqa: BLE001 -- OverflowError, RecursionError too
                    # A partial line at start-up, noise, or a frame missing a
                    # field: dropped, and the last reason kept for /health.
                    # 3.76 B2: never the end of the reader.
                    self.frames_dropped += 1
                    self.last_drop = f"{type(e).__name__}: {e}"[:200]
                if flog is not None:
                    # Bytes: the writer thread decodes them (3.331.B B4). Put
                    # after the line is handled, so a command it caused (a
                    # reboot's set-up) can precede it in the file: `mono`
                    # orders them.
                    flog.put({"dir": "rx", "mono": heard[0], "wall": heard[1], "raw": line,
                              "frame": self.frames != counted})

    def _link_lost(self, why: str) -> None:
        """The reader is ending: say why, and zero a standing command now --
        `_zero_if_stale()` runs only on this thread, so after it nothing else
        would until the watchdog or the board's heartbeat (3.34, 3.76)."""
        self.link_error = why
        if not self._running:
            return                  # close() ended us: the fd may be gone, even reused
        with self._write_lock:
            with self._lock:
                self._cmd = (0.0, 0.0)
            self._send({"T": 1, "L": 0.0, "R": 0.0})

    def _on_base_feedback(self, frame: dict):
        now = time.monotonic()
        speed = [float(frame["L"]), float(frame["R"])]
        if not all(math.isfinite(v) for v in speed):
            # 3.76 B2: json.loads takes NaN and Infinity; one would poison
            # the integrated travel for good.
            raise ValueError(f"a non-finite wheel speed: {speed}")
        fork = _fork_keys(frame)
        if fork is not None:
            odo, unit = fork[0], TENTH_MM
        else:
            odo, unit = (frame.get("odl"), frame.get("odr")), CM
        anchored = all(isinstance(o, int) for o in odo)
        rebooted = False
        resend_module = False
        restore = False
        carry = list(speed)
        moved = [None, None]
        with self._lock:
            before = self._travel_m()
            board_before = list(self._board_m)
            if self._last_frame_at is None:
                restore = True
                if anchored:
                    self._board_m = [_bucket_centre(o, unit) for o in odo]
                    self._origin_m = [-b for b in self._board_m]
                if fork is not None:
                    self._track_board_clock(fork[1], now, first=True)
            else:
                dt = now - self._last_frame_at
                restore = dt > BOOT_SILENCE_S       # arrival times (3.451)
                clock_reset = False
                if fork is not None:
                    # The board's own clock: the time between the two
                    # MEASUREMENTS, not between their arrivals (3.25's
                    # failed turn criterion was that jitter).
                    board_dt, clock_reset = self._track_board_clock(fork[1], now)
                    if not clock_reset:
                        dt = board_dt
                if clock_reset:
                    # A fresh boot: the integral since the last frame spans
                    # an unknown gap; the odometers say where it is now.
                    rebooted = self._absorb_reboot(odo, unit, forced=True)
                else:
                    # Trapezoid over the two reports -- the interpolation
                    # the odometer's whole units cannot give.
                    for i in range(2):
                        self._board_m[i] += (self._speed[i] + speed[i]) / 2.0 * dt
                    if anchored:
                        rebooted = self._absorb_reboot(odo, unit)
                if anchored:
                    self._anchor(odo, unit)
                if (fork is not None and anchored and not clock_reset and not rebooted
                        and CARRY_MIN_DT_S <= dt <= EXTRAPOLATE_MAX_S):
                    # 3.397: the speed the fine odometers moved at over this
                    # interval, carried while the speed holds.
                    for i in range(2):
                        m = (self._board_m[i] - board_before[i]) / dt
                        moved[i] = m
                        prev = self._moved[i]
                        if (prev is not None and m * speed[i] > 0 and prev * speed[i] > 0
                                and abs(m - speed[i]) <= CARRY_AGREE_M_S
                                and abs(m - prev) <= CARRY_STEADY_M_S):
                            carry[i] = m
            self._moved = moved
            after = self._travel_m()
            self._heading_hist.append((now, (after[1] - after[0]) / self._track_m))
            # Path is the BODY's travel -- the wheels' average -- so a pivot
            # (wheels opposite) covers no ground, as MockRobot and
            # get_odometry()'s contract say.
            self._path_m += abs((after[0] + after[1]) / 2.0 - (before[0] + before[1]) / 2.0)
            self._speed = speed
            self._carry = carry
            v = frame.get("v")
            # A pack's reading or none (3.76 K1): a board on USB (about 5 V),
            # a failed INA219 read (0) or a bool is no 3S pack, and read as
            # one it ended every mission on the 10.5 V floor. Such a frame is
            # no reading (never the last good one kept: the floor's two-low-
            # readings rule would count one sag twice). Known limit: a sensor
            # failing on alternate frames resets that count.
            volts = v / 100.0 if isinstance(v, (int, float)) and not isinstance(v, bool) else None
            self._battery_v = (volts if volts is not None
                               and BATTERY_PLAUSIBLE_V[0] <= volts <= BATTERY_PLAUSIBLE_V[1] else None)
            # 3.247: a frame without a usable IMU reading still drives the
            # wheels; only its attitude is dropped (and counted).
            try:
                if self._attitude.update(frame, now, (speed[0] + speed[1]) / 2.0):
                    self.imu_frames += 1
                # 3.461: after the estimator, which gets every sample as before.
                self._imu_alive.feed(frame, now)
            except (KeyError, TypeError, ValueError, OverflowError) as e:
                self.imu_dropped += 1
                self.last_imu_drop = f"{type(e).__name__}: {e}"[:120]
            if self.gimbal:
                pan, tilt = frame.get("pan"), frame.get("tilt")
                if _finite_number(pan) and _finite_number(tilt):
                    self._pan_meas = PAN_SIGN * float(pan)
                    self._tilt_meas = TILT_SIGN * float(tilt)
                    self._pan_meas_at = now
                elif (now - max(self._pan_meas_at or 0.0, self._module_sent_at)
                      > GIMBAL_MODULE_RESEND_S):
                    # Frames without the angle: a reboot the odometers did
                    # not show (near the origin) lost T:4. Say it again.
                    self._module_sent_at = now
                    resend_module = True
            if restore and not rebooted and self._last_frame_at is not None:
                self.set_up_resends += 1        # a clean start reads 0
            self._last_frame_at = now
            self.frames += 1
            if fork is not None:
                self.fork_frames += 1
            else:
                self._last_ms = None        # back on stock: no board clock
        if rebooted:
            self._set_up()
            return
        if restore:
            self._restore_set_up()
        if resend_module:
            self._send({"T": 4, "cmd": GIMBAL_MODULE})

    def _track_board_clock(self, ms: int, now: float, first: bool = False):
        """Advance the unwrapped board clock to `ms`; return (dt, reset).

        `millis()` is an unsigned 32-bit count, so the step is taken modulo
        2^32 -- a wrap is a small step forward. A step "forward" of more
        than half the range is the clock going BACKWARDS: the board booted
        again. The host-minus-board offset keeps its minimum, which is the
        frame that met the least delay."""
        reset = False
        dt = 0.0
        if not first and self._last_ms is not None:
            step = (ms - self._last_ms) % MILLIS_WRAP
            if step > MILLIS_WRAP // 2:
                reset = True
            else:
                dt = step / 1000.0
        if reset or first or self._last_ms is None:
            # A new board epoch: re-anchor the clock map on this frame.
            self._clock_offset = None
        self._board_s += dt
        self._last_ms = ms
        offset = now - self._board_s
        if self._clock_offset is None or offset < self._clock_offset:
            self._clock_offset = offset
        else:
            # 3.76 B7: a board crystal running slow makes the offset grow;
            # a minimum held for good then ages every frame by the drift
            # (0.1 s after ~35 min at 50 ppm). Let it rise as fast as a
            # crystal can drift, and no faster, so it still keeps the least
            # delayed frame's latency.
            self._clock_offset = min(offset, self._clock_offset + CLOCK_DRIFT_MAX * dt)
        return dt, reset

    def _frame_age_s(self) -> float:
        """How old the last frame's MEASUREMENT is now: on the board clock
        when the fork's `ms` is there (arrival latency excluded), else since
        it arrived (3.25)."""
        if self._last_ms is not None and self._clock_offset is not None:
            return max(0.0, time.monotonic() - (self._board_s + self._clock_offset))
        return time.monotonic() - self._last_frame_at

    def _travel_m(self):
        return [self._board_m[i] + self._origin_m[i] for i in range(2)]

    def _travel_now_m(self):
        """The travel as of NOW rather than as of the last frame: up to one
        feedback interval (50 ms) old, which a verb closed on the encoders
        overshoots by. Carried forward on the last frame's speeds (the fork's
        odometers' over the interval while the speed holds, `CARRY_AGREE_M_S`
        and `CARRY_STEADY_M_S`), never further than `EXTRAPOLATE_MAX_S`."""
        travel = self._travel_m()
        if self._last_frame_at is None:
            return travel
        age = min(self._frame_age_s(), EXTRAPOLATE_MAX_S)
        return [travel[i] + self._carry[i] * age for i in range(2)]

    def _anchor(self, odo, unit: float = CM):
        """Clamp each wheel's estimate into the unit its odometer allows:
        `long int odl_cm = (en_odom_l * 100)` truncates toward zero, so n > 0
        means [n, n+1) cm, n < 0 means (n-1, n], and 0 means (-1, 1); the
        fork's `odlt` the same in tenths of a millimetre (3.29)."""
        for i in range(2):
            lo, hi = _bucket(odo[i], unit)
            self._board_m[i] = min(max(self._board_m[i], lo), hi)

    def _absorb_reboot(self, odo, unit: float = CM, forced: bool = False) -> bool:
        """A board that rebooted counts from zero again. Move the origin so
        the travel reported here carries on from where it was.

        Both odometers must read (near) zero: a far reading alone is not a
        reboot -- lost lines and frames arriving bunched let the odometer
        move several centimetres between two the host integrated (7 -> 11 cm
        was seen), and that is drift the clamp corrects, not a new origin.
        The board stops its motors as it boots, so its first frame does
        read zero.

        `forced`: the fork's clock went backwards (3.28) -- a reboot for
        certain, whatever the odometers read."""
        if not all(isinstance(o, int) for o in odo):
            return False
        if not forced:
            if not all(abs(o) * unit <= CM for o in odo):
                return False
            far = any(not (_bucket(o, unit)[0] - REBOOT_JUMP_M <= self._board_m[i]
                           <= _bucket(o, unit)[1] + REBOOT_JUMP_M) for i, o in enumerate(odo))
            if not far:
                return False
        self.board_reboots += 1
        for i in range(2):
            fresh = _bucket_centre(odo[i], unit)
            self._origin_m[i] += self._board_m[i] - fresh
            self._board_m[i] = fresh
        return True

    # ---------- wheels ----------

    def set_wheel_velocity(self, left_rad_s: float, right_rad_s: float) -> dict:
        if not (math.isfinite(left_rad_s) and math.isfinite(right_rad_s)):
            # A stop, never sent on (3.76 M1): `NaN > 2.0` is false, so it
            # reached the board's JSON, which drops it and keeps its last
            # setpoint. The route refuses one too; this is the car's own.
            left_rad_s = right_rad_s = 0.0
        # Both wheels by the same factor, so the ratio -- the turn -- holds.
        fastest = max(abs(left_rad_s), abs(right_rad_s)) * self.wheel_radius_m
        if fastest > BOARD_MAX_WHEEL_M_S:
            k = BOARD_MAX_WHEEL_M_S / fastest
            left_rad_s, right_rad_s = left_rad_s * k, right_rad_s * k
        with self._write_lock:
            moving = bool(left_rad_s or right_rad_s)
            with self._lock:
                fresh = self._fresh()
                self._cmd = (left_rad_s, right_rad_s) if fresh or not moving else (0.0, 0.0)
            if moving and not fresh:
                self._send({"T": 1, "L": 0.0, "R": 0.0})
                raise WheelFeedbackLost(self._no_feedback())
            # T=1 in closed-loop mode: wheel surface speeds, m/s.
            sent = self._send({"T": 1, "L": round(left_rad_s * self.wheel_radius_m, 5),
                               "R": round(right_rad_s * self.wheel_radius_m, 5)})
            if moving and not sent:
                with self._lock:
                    self._cmd = (0.0, 0.0)
                raise WheelFeedbackLost(
                    self.link_error if self._http is not None
                    else f"the serial line to the motor board failed: {self.link_error}")
        return {"left_rad_s": left_rad_s, "right_rad_s": right_rad_s}

    def _no_feedback(self) -> str:
        if self._last_frame_at is None:
            return "no feedback from the motor board yet -- the wheels are not measured"
        age = time.monotonic() - self._last_frame_at
        why = f" ({self.link_error})" if self.link_error else ""
        return (f"no feedback from the motor board for {age:.2f}s "
                f"(> {FEEDBACK_STALE_S}s){why} -- the wheels are not measured")

    def advance(self, dt: float) -> None:
        # The board integrates its own motors; the robot server's wheel loop
        # re-sends the standing command instead, which also feeds the
        # board's heartbeat.
        with self._write_lock:      # 3.76 B1: a stop cannot land between
            left, right = self._cmd
            if left or right:
                self.set_wheel_velocity(left, right)

    def get_wheel_state(self) -> dict:
        per_rad = self.counts_per_rev / (2 * math.pi)
        with self._lock:
            if not self._fresh():
                # This body HAS wheels; it cannot measure them right now --
                # no first frame yet, or the feedback went stale (3.34). Said
                # apart from "no wheels" so the ROS plugin activates and waits
                # rather than refusing for good (handoff 2a).
                return {**unusable_wheels(), "awaiting_feedback": True}
            pos = [m / self.wheel_radius_m for m in self._travel_now_m()]
            cmd = self._cmd
        return {"usable": True,
                "left": {"position_rad": pos[0], "velocity_rad_s": cmd[0],
                         "counts": int(round(pos[0] * per_rad))},
                "right": {"position_rad": pos[1], "velocity_rad_s": cmd[1],
                          "counts": int(round(pos[1] * per_rad))},
                "wheel_radius_m": self.wheel_radius_m, "track_width_m": self._track_m,
                "counts_per_rev": self.counts_per_rev}

    def get_battery(self) -> dict:
        """3.70 E4: the board's last `v`, while its frames are fresh. A stale
        reading is no reading: a board that went quiet says nothing about
        the battery now."""
        with self._lock:
            if not self._fresh() or self._battery_v is None:
                return unusable_battery()
            return {"usable": True, "v": round(self._battery_v, 2)}

    def get_attitude(self) -> dict:
        """3.247: pitch and roll from the board's IMU, while its frames are
        fresh; `age_s` since the frame it is from. A board with no IMU (its
        accelerometer reads no gravity) answers unusable. `dead` (3.461): why
        the IMU counts as dead though its frames still come, else None; the
        angle is still told, held or half live, for the tilt guard to judge."""
        with self._lock:
            out = (self._attitude.reading(time.monotonic(), FEEDBACK_STALE_S)
                   if self._fresh() else unusable_attitude())
            return {**out, "dead": self._imu_alive.why}

    def get_odometry(self) -> dict:
        with self._lock:
            if not self._fresh():
                return unusable_odometry()
            left, right = (m / self.wheel_radius_m for m in self._travel_now_m())
            # Encoders know how far the body has TURNED, not which way is
            # north: clockwise-positive from wherever it started, the
            # project's convention for every angle (a left turn is right
            # wheel ahead of left, counter-clockwise, so negated).
            turned_ccw = math.degrees((right - left) * self.wheel_radius_m / self._track_m)
            return {"usable": True, "distance_m": round(self._path_m, 4),
                    "heading_deg": round((-turned_ccw) % 360.0, 3)}

    # ---------- verbs, as timed wheel commands ----------

    def _run(self, left: float, right: float, seconds: float) -> None:
        # Only reached when a verb is called WITHOUT the safety layer (which
        # carries verbs out itself since 3.22, from `verb_plan()` below). It
        # still must not outlive a stop: it used to re-send its speed every
        # 50 ms regardless, so a /stop mid-verb was overwritten at once.
        stops = self.stop_count
        self.set_wheel_velocity(left, right)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            time.sleep(min(0.05, max(0.0, end - time.monotonic())))
            with self._write_lock:  # 3.76: no stop between the check and the write
                if self.stop_count != stops:
                    return
                self.set_wheel_velocity(left, right)     # feeds the heartbeat
        self.set_wheel_velocity(0.0, 0.0)

    def verb_plan(self, action: str, speed: int = 50, duration: float = 0.5,
                  angle: int = 90) -> Optional[dict]:
        """The verbs above, for the safety layer to carry out and re-vet
        every period (3.22) -- the same speeds and extents, on the wall
        clock.

        `settle` (3.29): whether the safety layer should look again once the
        wheels stop and correct what is left. Only on the fork's fine
        odometers -- on stock, the estimate at rest is itself off by ~1.5
        deg, so a correction chases noise and costs ~0.6 s a turn."""
        settle = self._last_ms is not None
        if action in ("FORWARD", "REVERSE", "LEFT", "RIGHT"):
            with self._lock:
                fresh = self._fresh()
            if not fresh:
                raise WheelFeedbackLost(self._no_feedback())
        if action in ("FORWARD", "REVERSE"):
            speed = max(0, min(100, speed))
            moves = (speed / 100.0) * MOVES_PER_SECOND_AT_FULL_SPEED * duration
            moves = max(1, round(moves)) if speed > 0 and duration > 0 else 0
            if not moves:
                return None
            sign = 1.0 if action == "FORWARD" else -1.0
            w = sign * speed / 100.0 * MOVES_PER_SECOND_AT_FULL_SPEED * self.move_m / self.wheel_radius_m
            return {"kind": "straight", "left_rad_s": w, "right_rad_s": w,
                    "target": moves * self.move_m, "wall_clock": True, "settle": settle,
                    "moves": sign * moves}
        if action in ("LEFT", "RIGHT"):
            if not angle:
                return None
            w = 1.2 * self._track_m / 2 / self.wheel_radius_m          # 1.2 rad/s body
            left, right = (w, -w) if action == "RIGHT" else (-w, w)
            return {"kind": "turn", "left_rad_s": left, "right_rad_s": right,
                    "target": float(abs(angle)), "wall_clock": True, "settle": settle}
        return None

    def verb_done(self, action: str, plan: dict, outcome: dict, **kwargs) -> dict:
        short = ({"stopped_short": outcome["ended"], "reason": outcome["reason"]}
                 if outcome["ended"] != "complete" else {})
        if plan["kind"] == "straight":
            sign = 1.0 if plan["moves"] > 0 else -1.0
            return {"action": "drive_forward" if action == "FORWARD" else "reverse",
                    "requested": plan["moves"],
                    "moved": sign * outcome["done"] / self.move_m, **short}
        turned = outcome["done"] if action == "RIGHT" else -outcome["done"]
        return {"action": "turn_right" if action == "RIGHT" else "turn_left",
                "turned_deg": turned, **short}

    def _move(self, sign: float, speed: int, duration: float) -> dict:
        speed = max(0, min(100, speed))
        moves = (speed / 100.0) * MOVES_PER_SECOND_AT_FULL_SPEED * duration
        moves = max(1, round(moves)) if speed > 0 and duration > 0 else 0
        v = max(1, speed) / 100.0 * MOVES_PER_SECOND_AT_FULL_SPEED * self.move_m
        w = sign * v / self.wheel_radius_m
        if moves:
            self._run(w, w, moves * self.move_m / v)
        return {"requested": sign * moves}

    def _pivot(self, degrees_right: float) -> dict:
        w = 1.2 * self._track_m / 2 / self.wheel_radius_m          # 1.2 rad/s body
        seconds = math.radians(abs(degrees_right)) / 1.2
        s = 1.0 if degrees_right > 0 else -1.0
        if seconds:                 # 3.76 B6: a zero turn sends no pulse
            self._run(s * w, -s * w, seconds)
        return {"turned_deg": degrees_right}

    def drive_forward(self, speed: int = 50, duration: float = 0.5) -> dict:
        return {"action": "drive_forward", **self._move(1.0, speed, duration)}

    def reverse(self, speed: int = 50, duration: float = 0.5) -> dict:
        return {"action": "reverse", **self._move(-1.0, speed, duration)}

    def turn_left(self, angle: int = 90) -> dict:
        return {"action": "turn_left", **self._pivot(-float(angle))}

    def turn_right(self, angle: int = 90) -> dict:
        return {"action": "turn_right", **self._pivot(float(angle))}

    # How many times `stop()` has been called: a verb in progress -- the
    # safety layer's loop, or `_run()` -- ends the moment it changes (3.22).
    stop_count = 0

    def stop(self) -> dict:
        with self._write_lock:
            self.stop_count += 1
            self.set_wheel_velocity(0.0, 0.0)      # never raises: see _send()
        return {"action": "stop"}

    # ---------- the pan-tilt (3.220) ----------

    def _gimbal_locked(self, now: float) -> dict:
        """Where the camera points, as the board MEASURED it -- under `_lock`.
        Settles the goal: reached, or a fault when a fresh measurement is
        still off the goal past `PAN_SETTLE_TIMEOUT_S` (a link outage is
        stale feedback, not a fault: the pan is unknown then anyway). Only
        the pan decides; the tilt is reported, not judged (its offset on the
        real board is unmeasured)."""
        fresh = (self._pan_meas_at is not None and self._fresh()
                 and now - self._pan_meas_at <= FEEDBACK_STALE_S)
        if self._pan_goal is not None and not self._pan_reached and fresh:
            if abs(self._pan_meas - self._pan_goal) <= PAN_SETTLED_DEG:
                self._pan_reached, self.gimbal_fault = True, None
            elif now - self._pan_goal_at > PAN_SETTLE_TIMEOUT_S and self.gimbal_fault is None:
                self.gimbal_fault = (
                    f"the camera did not reach pan {self._pan_goal:g} deg in "
                    f"{PAN_SETTLE_TIMEOUT_S:g} s (measured {self._pan_meas:.1f}): "
                    "a lost command or a servo that is not moving")
        known = fresh and self.gimbal_fault is None
        return {"pan_deg": round(self._pan_meas, 2) if known else None,
                "tilt_deg": round(self._tilt_meas, 2) if known else None,
                "measured": fresh,
                "goal_pan_deg": self._pan_goal,
                "goal_tilt_deg": self._tilt_goal,
                "settled": bool(known and self._pan_reached),
                "fault": self.gimbal_fault,
                "commands": self.gimbal_commands}

    def gimbal_status(self) -> Optional[dict]:
        """The camera's measured pan and tilt, or None with no gimbal."""
        if not self.gimbal:
            return None
        with self._lock:
            return self._gimbal_locked(time.monotonic())

    def _point(self, pan_deg: Optional[float], tilt_deg: Optional[float] = None,
               relative: bool = False, tilt_step: Optional[float] = None) -> bool:
        """Send one gimbal goal, clamped to the limits (whole degrees: the
        firmware truncates to them anyway). False if the line refused it.
        A new goal starts a new judgement: an old goal's fault is cleared.

        `pan_deg` None keeps the pan where it stands; with `relative` it is
        a step. `tilt_deg` None keeps the tilt (3.220.C: a pan step leaves
        it; every look verb levels it); `tilt_step` is a tilt step."""
        with self._write_lock:
            with self._lock:
                if pan_deg is None:
                    # A tilt only (3.220.C review): the pan goal is re-sent as
                    # it stands and its judgement (goal time, reached, fault)
                    # is left alone. With no pan goal at all, nothing is sent:
                    # X=0 would move a camera nobody asked to pan.
                    if self._pan_goal is None:
                        return False
                    pan = self._pan_goal
                else:
                    if relative:
                        # A step adds to the last goal while that goal stands
                        # (so a hold's steps add up as the servo catches up),
                        # else to where the camera was measured: a goal that
                        # faulted is not where the camera is (3.220.B
                        # review). Read and written under one lock, so two
                        # steps never share a base.
                        stands = self._pan_goal is not None and self.gimbal_fault is None
                        base = (self._pan_goal if stands
                                else self._pan_meas if self._pan_meas is not None else 0.0)
                        pan_deg = base + float(pan_deg)
                    pan = float(round(max(self.pan_limits_deg[0], min(self.pan_limits_deg[1], float(pan_deg)))))
                    self._pan_goal = pan
                    self._pan_goal_at = time.monotonic()
                    self._pan_reached = False
                    self.gimbal_fault = None
                # The tilt adds to its own last goal: it is never judged, so
                # no measured offset is ever folded into it.
                if tilt_step is not None:
                    tilt_deg = self._tilt_goal + float(tilt_step)
                elif tilt_deg is None:
                    tilt_deg = self._tilt_goal
                tilt = float(round(max(self.tilt_limits_deg[0],
                                       min(self.tilt_limits_deg[1], float(tilt_deg)))))
                self._tilt_goal = tilt
                self.gimbal_commands += 1
            return self._send({"T": 133, "X": int(PAN_SIGN * pan), "Y": int(TILT_SIGN * tilt),
                               "SPD": 0, "ACC": 0})

    def _look(self, action: str, side: int, pan_deg: Optional[float] = None,
              relative: bool = False, tilt_deg: Optional[float] = None,
              tilt_step: Optional[float] = None) -> dict:
        if not self.gimbal:
            if action in ("look_step", "tilt_step"):
                arg = pan_deg if action == "look_step" else tilt_step
                step = getattr(self.sensors, action, None) if self.sensors else None
                return step(arg) if step else getattr(RobotInterface, action)(self, arg)
            if self.sensors:
                return getattr(self.sensors, action)()
            # 3.293.B: the contract's dict names its action, here too (the
            # Rover's default: gimbal off, no camera driver).
            return {"action": action, "pan": None, "sent": False,
                    "reason": "no camera to pan: the gimbal is off and no camera driver"}
        # Sent whatever the feedback says (a centring matters most when the
        # angle is unknown); only the REPORTED angle is withheld then.
        if action == "tilt_step":
            sent = self._point(None, tilt_step=tilt_step)
        else:
            sent = self._point(side * LOOK_PAN_DEG if pan_deg is None else pan_deg,
                               tilt_deg=tilt_deg, relative=relative)
        if sent and self._cmd == (0.0, 0.0) and action == "tilt_step":
            # A tilt only: wait briefly for the tilt, never for the pan's
            # judgement (stale feedback would hold it the full pan timeout).
            until = time.monotonic() + TILT_SETTLE_WAIT_S
            while time.monotonic() < until:
                g = self.gimbal_status()
                if (g["tilt_deg"] is not None
                        and abs(g["tilt_deg"] - g["goal_tilt_deg"]) <= PAN_SETTLED_DEG):
                    break
                time.sleep(0.01)
        elif sent and self._cmd == (0.0, 0.0):
            # At rest, the look ends when the camera has (so the next frame
            # is the peek's, not mid-swing), bounded by the settle timeout.
            # Not while the wheels turn: the robot server holds motion_lock
            # over a verb, and the wheel loop's re-vet must not wait on it.
            deadline = time.monotonic() + PAN_SETTLE_TIMEOUT_S + FEEDBACK_STALE_S
            tilt_until = time.monotonic() + TILT_SETTLE_WAIT_S
            while time.monotonic() < deadline:
                g = self.gimbal_status()
                if g["fault"]:
                    break
                # The tilt is waited on briefly, never judged (its offset on
                # the real board is unmeasured): a stuck tilt cannot hold a look.
                tilt_there = (g["tilt_deg"] is not None and g["goal_tilt_deg"] is not None
                              and abs(g["tilt_deg"] - g["goal_tilt_deg"]) <= PAN_SETTLED_DEG)
                if g["settled"] and (tilt_there or time.monotonic() > tilt_until):
                    break
                time.sleep(0.01)
        g = self.gimbal_status()
        if (relative or action == "tilt_step") and sent and g["goal_pan_deg"] is not None:
            side = 0 if g["goal_pan_deg"] == 0 else (1 if g["goal_pan_deg"] > 0 else -1)
        out = {"action": action, "pan": side if sent else None, "sent": sent, **g}
        if not g["measured"]:
            out["reason"] = ("gimbal_unmeasured: the board is not reporting the camera's "
                             "angle (module type, or stale feedback)")
        return out

    # 3.220.C (review): every look verb levels the tilt, because the brain's
    # peeks assume a level camera; only the twin's pan steps keep it.
    def look_left(self) -> dict:
        return self._look("look_left", -1, tilt_deg=LOOK_TILT_DEG)

    def look_step(self, degrees: float) -> dict:
        """3.220.B: a step from the last goal sent (not the measured angle,
        so a hold's steps add up while the servo catches up), clamped."""
        return self._look("look_step", 0, float(degrees), relative=True)

    def look_right(self) -> dict:
        return self._look("look_right", 1, tilt_deg=LOOK_TILT_DEG)

    def look_center(self) -> dict:
        return self._look("look_center", 0, tilt_deg=LOOK_TILT_DEG)

    def tilt_step(self, degrees: float) -> dict:
        """3.220.C: tilt `degrees` (up positive) from the last tilt goal while
        it stands, else from the measured tilt; the pan stays."""
        return self._look("tilt_step", 0, tilt_step=float(degrees))

    def get_camera_frame(self) -> dict:
        if self.camera is not None:
            frame = self.camera.get_camera_frame()
        elif self.sensors is None:
            raise RuntimeError("no camera driver -- set ROBOT_CAMERA (3.90 A); "
                               "the board does not see")
        else:
            frame = self.sensors.get_camera_frame()
        g = self.gimbal_status()
        if g is not None:
            # 3.220: the measured angle -- never the commanded one. Unknown,
            # the frame is refused (a 503 at /frame, as a stale camera's):
            # every consumer reads a missing pan as dead ahead, which would
            # place a detection up to 90 deg off.
            if g["pan_deg"] is None:
                raise RuntimeError("the camera's pan is unknown -- "
                                   + (g["fault"] or "the board is not reporting its angle"))
            frame = {**frame, "pan_deg": g["pan_deg"], "tilt_deg": g["tilt_deg"]}
        elif self.camera_tilt_deg is not None and (self._tilt_sent or self._point_open_loop()):
            # 3.239: the open-loop tilt, as commanded (never measured); a
            # command the line refused leaves the frame without one.
            frame = {**frame, "pan_deg": 0.0, "tilt_deg": self.camera_tilt_deg,
                     "tilt_source": "commanded"}
        return frame

    # ---------- the sensors, which are not the board's ----------

    def get_distance(self) -> float:
        return self.sensors.get_distance() if self.sensors else 0.0

    def get_depth_grid(self) -> dict:
        grid = self.sensors.get_depth_grid() if self.sensors else unusable_grid()
        if self.depth is None:
            return grid
        # 3.222: the camera's two blocks beside the body's grid. A stale
        # camera's are present with every zone unusable, never absent.
        merged = {**grid, **self.depth.blocks()}
        if not getattr(self.depth, "drop", True):
            # Amendment 8: the drop guard off means off -- a body's own drop
            # block (the split simulator's) must not switch it back on.
            merged.pop("drop", None)
        return merged

    def scan_expected(self) -> bool:
        """3.274: True always. The Rover carries a D500; a car started with
        no lidar driver (`ROBOT_LIDAR` unset) has a lidar that is out, not
        none, and must not pivot unvetted."""
        return True

    def describe(self) -> BodyDescription:
        """Y7 (3.277): the description robot/factory.py calibrated for this
        unit. Built without one, the nominal-plus-env Rover carrying the
        numbers this instance actually runs with (its track scrub, its
        lidar's yaw), so it never describes another chassis (review)."""
        if self._body is not None:
            return self._body
        from dataclasses import replace
        body = load_body()
        cal = body.calibration
        yaw = getattr(self.lidar, "yaw_deg", None) if self.lidar is not None else None
        changes = {"track_scrub": self.track_scrub}
        if isinstance(yaw, (int, float)):
            changes["lidar_yaw_deg"] = float(yaw)
        moved = {k for k, v in changes.items() if getattr(cal, k) != v}
        if not moved:
            return body
        return replace(body, calibration=replace(
            cal, **changes, sources={**cal.sources, **{k: "constructor" for k in moved}}))

    def get_scan(self, max_range_m=None) -> dict:
        if self.lidar is not None:
            return self.lidar.get_scan(max_range_m=max_range_m)
        return self.sensors.get_scan(max_range_m=max_range_m) if self.sensors else unusable_scan()

    def sensor_age_s(self) -> Optional[float]:
        """How old the readings the safety layer vets on are -- the OLDER of
        the lidar's scan and the other sensors' bundle (3.36, 3.42): the vet
        subtracts the travel since from every clearance, so the conservative
        age is the larger one."""
        ages = []
        if self.lidar is not None:
            ages.append(self.lidar.sensor_age_s())
        if self.depth is not None:
            # 3.74 B4: the band's age, None while stale (its blocks are then
            # unusable and never compared).
            ages.append(self.depth.sensor_age_s())
        age_of = getattr(self.sensors, "sensor_age_s", None) if self.sensors else None
        if callable(age_of):
            ages.append(age_of())
        ages = [a for a in ages if a is not None]
        return max(ages) if ages else None

    def turn_since_scan(self) -> Optional[float]:
        """Radians the body has turned (CCW positive, REP-103) since the
        lidar's current scan began -- from the wheel encoders' heading
        history, on the same monotonic clock the lidar stamps with. None with
        no lidar, no fresh feedback, or a scan older than the history."""
        if self.lidar is None:
            return None
        t0 = self.lidar.scan_time()
        with self._lock:
            if t0 is None or not self._fresh() or not self._heading_hist:
                return None
            hist = list(self._heading_hist)
            travel = self._travel_now_m()
        now_heading = (travel[1] - travel[0]) / self._track_m
        if t0 < hist[0][0]:
            return None
        then = hist[-1][1]
        for (ta, ha), (tb, hb) in zip(hist, hist[1:]):
            if ta <= t0 <= tb:
                then = ha + (hb - ha) * ((t0 - ta) / (tb - ta) if tb > ta else 0.0)
                break
        return now_heading - then

    def lidar_status(self) -> Optional[dict]:
        """The lidar link, for `/health` -- description, never a verdict."""
        return self.lidar.status() if self.lidar is not None else None

    def camera_status(self) -> Optional[dict]:
        """The camera stream, for `/health` -- description, never a verdict."""
        return self.camera.status() if self.camera is not None else None

    def depth_status(self) -> Optional[dict]:
        """The depth camera (3.222), for `/health` -- description, never a verdict."""
        return self.depth.status() if self.depth is not None else None

    def close(self) -> None:
        """Stop the wheels, then release the line and the sensors. Safe to call
        twice (3.318): only the first call does anything, so the second neither
        raises nor touches the closed fd. An error closing one part never skips
        the rest."""
        # The lock is held for the whole teardown: a second caller (a signal
        # handler racing the shutdown) waits for the first, then returns.
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
            try:
                self.stop()
            finally:
                self._running = False
                try:
                    self._reader_thread.join(timeout=1.0)
                finally:
                    try:
                        if self._http is not None:
                            # The stop above and, after a failure, its repeats: a
                            # request given up on may still land after it. Past
                            # this the board's heartbeat is what stops the wheels.
                            self._http.flush(0.3, settled=True)
                            self._http.close()
                    finally:
                        # Poison the number BEFORE closing it: a late write or
                        # read now fails (caught), never landing on a file that
                        # was handed the number since.
                        fd, self._fd = self._fd, -1
                        try:
                            os.close(fd)
                        finally:
                            try:
                                if self.lidar is not None and hasattr(self.lidar, "close"):
                                    self.lidar.close()
                            finally:
                                try:
                                    if self.camera is not None:
                                        self.camera.close()
                                finally:
                                    try:
                                        if self.depth is not None:
                                            self.depth.close()
                                    finally:
                                        # 3.331.B: last, so the stop and its
                                        # delivery rows are in the file.
                                        if self._frame_log is not None:
                                            self._frame_log.close()

    def __getattr__(self, name):
        # The sim's body extras (`world`, for the world model's truth) when
        # the sensors ARE the simulated body.
        if name == "sensors":
            raise AttributeError(name)
        return getattr(self.sensors, name)
