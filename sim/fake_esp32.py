# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# Reimplements behaviour of Waveshare's ugv_base_ros firmware (GPL-3.0),
# read from its source at commit 2e7df97; see THIRD_PARTY_NOTICES.md.
"""
sim/fake_esp32.py

Phase R7 (`PLAN-ros-alignment.md` 3.16), redone for the UGV Rover in 3.25 --
the Rover's ESP32 motor board, the Waveshare **ROS Driver for Robots**,
faked on a pseudo-terminal.

The real board speaks newline-delimited JSON over USB serial at 115200 baud.
This fake speaks the same thing on a pty, so the host code that will talk to
the real board -- `robot/hardware_robot.py` -- is written and tested against
a serial line before any board exists.

**It follows the firmware's SOURCE, not a belief about it.** Each rule below
cites the file and function in `waveshareteam/ugv_base_ros`, `ROS_Driver/`
(read at commit `2e7df97`) that it mirrors; `tests/test_fake_esp32.py` and
`tests/test_ros_driver_board.py` pin them. A fake that behaves better than
the board hides exactly what it exists to find -- which is why the odometer
is whole centimetres and the feedback arrives at 20 Hz, not every loop.

Until 3.25 this faked the General Driver (`ugv_base_general`), the board R7
was written for, where `T:1` in the Rover's mainType 2 was open-loop PWM. The
ROS Driver is closed loop in every mainType and reports what the encoders
measured; that is the board the Rover ships with (Waveshare, 2026-09-30).

What it models: the host commands T=0 / 1 / 11 / 13 / 130 / 131 / 136 /
142 / 900; the pan-tilt (3.220: T=4 / 133 / 134 / 135 / 137, the module
type, the servos' travel and the angle in the feedback); the heartbeat; the 1001 base-feedback frame with measured
speeds and the `odl`/`odr` odometers; integer encoder counts; a reboot
(`reboot()`); a lossy wire (`drop_rate`). What it does not: the PID's
dynamics (it is ideal: the wheel reaches its setpoint within one board loop)
including its `THRESHOLD_PWM` deadband, the magnetometer (zeros), the OLED, the arm's servos.
Since 3.247 the accelerometer and gyro read the simulated chassis
(`MockRobot.imu_raw()`, `sim/chassis_tilt.py`): a body without one sends zeros.
Its battery (3.70 E4) holds 12.00 V unless given a drain: a straight line
in time, not a discharge curve -- enough to cross a mission's floor -- and,
since 3.137, optionally the board's 10 s refresh and a sag under motor
start (`sim/battery.py`).

The wheels it turns are a `MockRobot`'s: the body the rest of the sim sees.

`FakeEsp32Http` (3.217) is the board's web route on the same firmware
model: `GET /js?json=<command>` runs the command handler the serial line
does (`http_server.h` hands the query to `jsonCmdReceiveHandler()`).
"""

import collections
import http.server
import json
import math
import os
import random
import select
import socket
import threading
import time
import tty
import urllib.parse
from typing import Optional

from sim.battery import SimBattery

BOARD_LOOP_S = 0.01            # the firmware's loop() runs at ~100 Hz and above
SETPOINT_LOG_MAX = 10000       # setpoint transitions kept (3.257)
# Motor model for T:11 (raw PWM, the one open-loop command left): the UGV
# Rover's rated top speed, 1.3 m/s (Waveshare product page [V]), taken as the
# surface speed at full PWM [I] -- the motor's own rpm is not published.
NO_LOAD_WHEEL_M_S = 1.3

# movtion_module.h mm_settings(): (WHEEL_D, ONE_CIRCLE_PLUSES, TRACK_WIDTH)
# per mainType. 2 is the UGV Rover; its pulse count is commented
# "1650(v=0.90) -> 660(v>=0.93)" -- 660 is 11 lines x 2 (half quad) x 30:1.
MAIN_TYPES = {
    1: (0.0800, 2100, 0.125),   # RaspRover
    2: (0.0800, 660, 0.172),    # UGV Rover
    3: (0.0523, 1092, 0.141),   # UGV Beast
}
# ugv_config.h: int HEART_BEAT_DELAY = 3000; int feedbackFlowExtraDelay = 50;
DEFAULT_HEARTBEAT_MS = 3000
# "stock" is ugv_base_ros @ 2e7df97; "fork" adds firmware/ugv_base_ros/'s
# patch (3.28).
FIRMWARES = ("stock", "fork")

# 3.220, gimbal_module.h. The bus servos' ticks: 4096 a turn, 2047 centred
# (gimbalCtrlSimple(): pos = 2047 + map(X, 0, 360, 0, 4095)).
SERVO_CENTRE = 2047
SERVO_TICKS = 4095
GIMBAL_X_RANGE = (-180, 180)     # constrainFloat(Xinput, -180, 180)
GIMBAL_Y_RANGE = (-30, 90)       # constrainFloat(Yinput, -30, 90)
STEADY_Y_RANGE = (-45, 90)       # gimbalSteadySet()
# How fast a gimbal servo travels: the ST3215's no-load 0.222 s per 60 deg
# at 12 V [V, Feetech's sheet] is 270 deg/s; SPD 0 is its top speed. [I]
# that the camera's small load leaves it there.
GIMBAL_DEG_PER_S = 270.0
# json_cmd.h CMD_MODULE_TYPE: 0 nothing, 1 RoArm-M2, 2 Gimbal. This
# project's Rover boots in 0 (its saved boot mission: {"T":900,"main":2,
# "module":0}); SIM_BOARD_MODULE sets another.
MODULE_GIMBAL = 2


def _arduino_map(x, in_min, in_max, out_min, out_max) -> int:
    """Arduino's `long map(long x, ...)`: the float argument is converted to
    a long (truncated toward zero) and the division is C's (also toward
    zero) -- so a goal is whole degrees, and not quite a tick per degree."""
    num = (int(x) - in_min) * (out_max - out_min)
    den = in_max - in_min
    q = abs(num) // abs(den)
    return (q if (num >= 0) == (den > 0) else -q) + out_min


def _pan_angle(pos: float) -> float:
    """panAngleCompute(): mapFloat(pos - 2047, 0, 4095, 0, 360)."""
    return (pos - SERVO_CENTRE) * 360.0 / SERVO_TICKS


def _tilt_angle(pos: float) -> float:
    """tiltAngleCompute(): mapFloat(2047 - pos, 0, 4095, 0, 360)."""
    return (SERVO_CENTRE - pos) * 360.0 / SERVO_TICKS
DEFAULT_FEEDBACK_INTERVAL_MS = 50
# The board's side of the wire: what may wait, unread by the host, before
# whole lines start being lost (a USB-serial bridge's buffer, roughly).
OUT_BUFFER_BYTES = 4096



def _number(v) -> bool:
    """ArduinoJson's `is<float>()`: a number, never `true` (3.76 M2:
    `isinstance(True, int)` let a boolean speed through)."""
    return isinstance(v, (int, float)) and not isinstance(v, bool)

class FakeEsp32:
    """One board: a pty, a firmware loop, and the body whose wheels it turns.

    `path` is the serial device the host opens. `main_type` picks the
    constants the firmware holds (`MAIN_TYPES`); the Rover's is 2, and a
    board set to another type reports odometry in that type's units, as the
    real one would. `drop_rate` loses that share of the board's lines on the
    wire, seeded by `seed`.

    `firmware` is "stock" -- `ugv_base_ros` @ 2e7df97 -- or "fork", the same
    plus this project's patch (`firmware/ugv_base_ros/`, 3.28-3.29):
    `odlt`/`odrt`, the odometers in whole tenths of a millimetre (finer than
    one encoder edge), and `ms`, the board's `millis()` when
    the frame was built. `millis_at_boot` starts the board clock somewhere
    other than zero on the FIRST boot only (a reboot restarts it at zero) --
    to drive through `millis()`'s 2^32 wrap without waiting 49.7 days.
    """

    def __init__(self, body, main_type: int = 2, drop_rate: float = 0.0,
                 seed: int = 0, firmware: Optional[str] = None, millis_at_boot: int = 0,
                 battery_v: Optional[float] = None, drain_v_per_s: Optional[float] = None,
                 module_type: Optional[int] = None):
        # Unnamed, the firmware is SIM_BOARD_FIRMWARE's (default "stock"), so
        # any suite that builds a board can be re-run over the fork (3.28).
        firmware = firmware or os.environ.get("SIM_BOARD_FIRMWARE") or "stock"
        if firmware not in FIRMWARES:
            raise ValueError(f"firmware must be one of {FIRMWARES}")
        self.body = body
        self.firmware = firmware
        # 3.70 E4: the pack's voltage at power-up and a straight-line drain,
        # in volts per second of wall time. SIM_BATTERY_V and
        # SIM_BATTERY_DRAIN_V_PER_S set them for a server run (the board
        # lives in sim/body_server.py's process there).
        # 3.137: plus SIM_BATTERY_REFRESH_S (the board's 10 s refresh; 0, the
        # default, measures every frame) and a sag under motor start
        # (SIM_BATTERY_SAG_V, SIM_BATTERY_SAG_S): `sim/battery.py`.
        self.battery = SimBattery.from_env(v0=battery_v, drain_v_per_s=drain_v_per_s)
        self._battery_since = self.battery.since
        self._millis_start = int(millis_at_boot)
        self.drop_rate = drop_rate
        self._rng = random.Random(seed)
        self.lines_in = 0
        self.lines_refused = 0          # lines whose handling raised (3.76 M2)
        self.advance_errors = 0         # a body step that raised before a command (3.397)
        self.last_advance_error = None
        self.frames_out = 0
        self.frames_dropped = 0
        self.frames_overflowed = 0
        self.reboots = 0
        # A board that stays silent this long after power-up (handoff 2a):
        # the start-up race a ROS container that comes up first must ride
        # out. SIM_BOARD_SILENT_S sets it for a server run; 0 = streams at once.
        self.silent_until = time.monotonic() + float(
            os.environ.get("SIM_BOARD_SILENT_S") or 0)
        # What the board's encoders were at the frames it actually sent:
        # (left_m, right_m) of the body's wheels, for tests to judge against.
        self.sent_truth = []
        # 3.257: every setpoint transition, (seq, monotonic time, (left,
        # right), cause), so a test judges the order of what the board did
        # rather than sampling `setpoint` at wall-clock moments. Bounded: a
        # body-server board lives for a whole mission.
        self.setpoint_log = collections.deque(maxlen=SETPOINT_LOG_MAX)
        self._setpoint_seq = 0
        self._cause = "boot"            # what is setting the setpoint now
        self.setpoint = [0.0, 0.0]
        self.lock = threading.Lock()
        self._raw_counts_at_boot = [0, 0]
        self._load_main_type(main_type)
        # 3.220: the module type in the boot mission (T:900 writes it; T:4
        # changes only the running one), and the gimbal's two servos, which
        # are not the ESP32: a board reboot leaves them where they are.
        self.saved_module = int(module_type if module_type is not None
                                else os.environ.get("SIM_BOARD_MODULE") or 0)
        self.servo_pos = [float(SERVO_CENTRE), float(SERVO_CENTRE)]    # [pan, tilt]
        self.servo_goal = [SERVO_CENTRE, SERVO_CENTRE]
        self.gimbal_commands = []       # every gimbal command handled, for tests
        self.light_commands = []        # every T:132 handled, for tests (3.252.D)
        # Whether a gimbal command has moved the servos since this board was
        # made: only then does the board own the body's camera pan (before,
        # the body server's /look still sets it, as it did before 3.220).
        self.gimbal_driven = False
        self._advanced_at = time.monotonic()   # 3.397: the body's time, under `lock`
        self._stopped = False                  # closed: the body's time no longer runs
        self._radius = body.get_wheel_state()["wheel_radius_m"]
        self._boot()
        self._drive()           # the body runs at the new board's setpoint, not a leftover
        self._master, slave = os.openpty()
        tty.setraw(slave)
        # The board streams whether or not anyone reads, and a USB-serial
        # bridge drops what the host leaves unread; it never stalls the
        # firmware. A blocking write here would, while holding `lock`.
        os.set_blocking(self._master, False)
        self._out = b""
        self.path = os.ttyname(slave)
        self._slave = slave
        self._running = True
        self._buf = b""
        self._threads = [threading.Thread(target=self._reader, daemon=True),
                         threading.Thread(target=self._loop, daemon=True)]
        for t in self._threads:
            t.start()

    def _load_main_type(self, main_type: int):
        """movtion_module.h mm_settings(); the type is kept in NVS, so it
        survives a reboot."""
        self.main_type = main_type
        self.wheel_d, self.pulses, self.track = MAIN_TYPES[main_type]

    def _boot(self):
        """setup(): everything a power cycle resets. The encoder counters are
        zeroed (initEncoders() -> setCount(0)), so the odometers restart at 0."""
        self.heartbeat_ms = DEFAULT_HEARTBEAT_MS
        self.heartbeat_stopped = False
        self.last_cmd_at = time.monotonic()
        self.feedback_continuous = True           # bool baseFeedbackFlow = 1;
        self.feedback_interval_ms = DEFAULT_FEEDBACK_INTERVAL_MS
        self._last_feedback_at = -math.inf
        self._imu_flip = 0                       # 3.461: a live IMU's last count
        self._note_setpoint(0.0, 0.0, "boot")
        self.setpoint = [0.0, 0.0]                # m/s, the PID's targets
        self.battery.driving(False)
        self.pwm = [0, 0]
        self.use_pid = True                       # bool usePIDCompute = true;
        self.measured = [0.0, 0.0]                # speedGetA / speedGetB
        self.module_type = self.saved_module      # setup(): mm_settings(mainType, moduleType)
        self.steady = False                       # bool steadyMode = false;
        self.steady_y = 0.0
        # 3.252.D: ROS_Driver.ino setup() -> led_pwm_ctrl(0, 0): both lamps off.
        self.lights = [0, 0]                      # [IO4, IO5]
        raw = self._raw_counts()
        self._raw_counts_at_boot = raw
        self._last_counts = [0, 0]
        self._measured_at = time.monotonic()   # 3.397: when `_last_counts` was read
        self._booted_at = time.monotonic()

    def battery_v(self) -> float:
        """The pack's voltage as the board measures it now (its refresh and a
        motor-start sag included). A reboot does not recharge it."""
        return self.battery.read()

    def millis(self) -> int:
        """millis(): ms since boot, an unsigned long -- it wraps at 2^32."""
        ms = int((time.monotonic() - self._booted_at) * 1000) + self._millis_start
        return ms & 0xFFFFFFFF

    def reboot(self):
        """A power cycle -- a brownout when the motors stall, a USB reset.
        The motors stop, the counters restart from zero and the host's
        set-up (heartbeat, feedback interval) is lost."""
        with self.lock:
            self._advance_guarded()
            self.reboots += 1
            self._millis_start = 0
            self._boot()
            self._drive()

    # ---------- the encoders ----------

    def _raw_counts(self):
        """The body's wheels as an encoder sees them: whole edges. Positions
        come from `get_wheel_state()`, so `MockRobot.encoder_scale` (R5's
        drift) misleads the board exactly as it would a real one."""
        w = self.body.get_wheel_state()
        r = w["wheel_radius_m"]
        k = self.pulses / (math.pi * self.wheel_d)
        return [int(w[s]["position_rad"] * r * k) for s in ("left", "right")]

    @property
    def counts(self):
        """encoderA.getCount() / encoderB.getCount(): edges since boot."""
        raw = self._raw_counts()
        return [raw[0] - self._raw_counts_at_boot[0], raw[1] - self._raw_counts_at_boot[1]]

    def _odometers_cm(self, counts):
        """getLeftSpeed(): en_odom_l = (pulses / ONE_CIRCLE_PLUSES) * WHEEL_D * PI;
        baseInfoFeedback(): long int odl_cm = (en_odom_l * 100); -- a C cast,
        so truncated toward zero."""
        return [int(c / self.pulses * self.wheel_d * math.pi * 100) for c in counts]

    def _odometers_tenth_mm(self, counts):
        """The fork's `long int odl_tenth_mm = (en_odom_l * 10000);` -- the
        same float, truncated toward zero at a tenth of a millimetre (3.29;
        3.28 sent whole millimetres, which lost up to 2.6 edges)."""
        return [int(c / self.pulses * self.wheel_d * math.pi * 10000) for c in counts]

    # ---------- the serial side ----------

    def _reader(self):
        # select() with a timeout rather than a bare blocking read: on macOS,
        # closing a pty while another thread sits in read() on it hangs the
        # close -- the first contract-suite run never got past teardown.
        while self._running:
            try:
                ready, _, _ = select.select([self._master], [], [], 0.1)
                if not ready:
                    continue
                chunk = os.read(self._master, 4096)
            except (OSError, ValueError):
                return
            if not chunk:
                continue
            self._buf += chunk
            while b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
                try:
                    self._handle(line.strip())
                except Exception:  # noqa: BLE001 -- the firmware never stops parsing
                    # 3.76 M2: one bad field (int("x"), an unknown main type)
                    # ended this thread for good; ArduinoJson reads it as 0.
                    self.lines_refused += 1

    def _write(self, obj: dict) -> bool:
        """Queue one line for the wire. Lines are lost WHOLE -- to `drop_rate`,
        or because the host has left `OUT_BUFFER_BYTES` unread -- never cut,
        so a lost line cannot garble the one after it."""
        if self.drop_rate and self._rng.random() < self.drop_rate:
            self.frames_dropped += 1
            return False
        # ArduinoJson's serializeJson() writes compact JSON -- no spaces.
        line = (json.dumps(obj, separators=(",", ":")) + "\n").encode()
        if len(self._out) + len(line) > OUT_BUFFER_BYTES:
            self.frames_overflowed += 1       # nobody reading: lost, as on the wire
            return False
        self._out += line
        self.frames_out += 1
        self._flush()
        return True

    def _flush(self):
        try:
            while self._out:
                n = os.write(self._master, self._out)
                self._out = self._out[n:]
        except (BlockingIOError, OSError):
            pass

    def _handle(self, line: bytes):
        """uart_ctrl.h jsonCmdReceiveHandler(): one JSON command per line."""
        try:
            cmd = json.loads(line)
        except ValueError:
            return            # the firmware's deserializeJson() fails quietly too
        if not isinstance(cmd, dict):
            return            # `[1]`: no "T" to dispatch on (3.76 M2)
        self.lines_in += 1
        t = cmd.get("T")
        with self.lock:
            wheels = t in (0, 1, 11, 13)
            if wheels:
                self._advance_guarded()      # a stop lands whatever the physics does
            self._cause = f"T:{t}"
            if t == 0:
                # CMD_EMERGENCY_STOP: ... setGoalSpeed(0, 0);
                self._set_goal_speed(0.0, 0.0)
            elif t == 1 and _number(cmd.get("L")) and _number(cmd.get("R")):
                # CMD_SPEED_CTRL: heartbeatStopFlag = false; lastCmdRecvTime = millis();
                self._touch()
                self._set_goal_speed(float(cmd["L"]), float(cmd["R"]))
            elif t == 11:
                # CMD_PWM_INPUT: usePIDCompute = false; heartbeat...; leftCtrl(L); rightCtrl(R);
                self.use_pid = False
                self._touch()
                self.pwm = [max(-255, min(255, int(cmd.get("L", 0)))),
                            max(-255, min(255, int(cmd.get("R", 0))))]
            elif t == 13:
                # CMD_ROS_CTRL -> rosCtrl(): setpointA = X - Z*TRACK_WIDTH/2 ...
                # and NOTHING about the heartbeat: only T:1 and T:11 feed it.
                x, z = float(cmd.get("X", 0.0)), float(cmd.get("Z", 0.0))
                self._set_goal_speed(x - z * self.track / 2.0, x + z * self.track / 2.0)
            elif t == 130:
                self._feedback()              # baseInfoFeedback(), once
            elif t == 131:
                self.feedback_continuous = bool(cmd.get("cmd"))
            elif t == 136:
                # CMD_HEART_BEAT_SET -> changeHeartBeatDelay(): HEART_BEAT_DELAY = cmd
                self.heartbeat_ms = int(cmd.get("cmd", DEFAULT_HEARTBEAT_MS))
            elif t == 142:
                # CMD_FEEDBACK_FLOW_INTERVAL: feedbackFlowExtraDelay = abs(cmd)
                self.feedback_interval_ms = abs(int(cmd.get("cmd", DEFAULT_FEEDBACK_INTERVAL_MS)))
            elif t == 900:
                # CMD_MM_TYPE_SET -> mm_settings(main, module); saveMainTypeModuleTpye()
                self._load_main_type(int(cmd.get("main", self.main_type)))
                self.module_type = self.saved_module = int(cmd.get("module", 0))
            elif t == 4:
                # CMD_MODULE_TYPE -> changeModuleType(): RAM only, lost on reboot
                self.module_type = int(cmd.get("cmd", 0))
            elif t in (133, 134):
                # CMD_GIMBAL_CTRL_SIMPLE / _MOVE: obeyed in any module type
                # (uart_ctrl.h dispatches them unconditionally).
                self.gimbal_commands.append(cmd)
                self._gimbal_goal(cmd.get("X", 0), cmd.get("Y", 0))
            elif t == 135:
                # CMD_GIMBAL_CTRL_STOP -> gimbalCtrlStop(): torque off 3 ms,
                # then on -- a servo re-enabled holds where it is.
                self.gimbal_commands.append(cmd)
                self.servo_goal = [round(p) for p in self.servo_pos]
            elif t == 132:
                # 3.252.D: CMD_LED_CTRL -> led_pwm_ctrl(IO4, IO5). A missing
                # key reads 0 (ArduinoJson). The range is not checked here:
                # the host refuses anything outside 0-255 before it sends.
                self.lights = [int(cmd.get("IO4", 0)), int(cmd.get("IO5", 0))]
                self.light_commands.append(cmd)
            elif t == 137:
                # CMD_GIMBAL_STEADY -> gimbalSteadySet(s, y)
                self.steady = bool(cmd.get("s"))
                self.steady_y = max(STEADY_Y_RANGE[0], min(STEADY_Y_RANGE[1],
                                                           float(cmd.get("y", 0))))
            if wheels:
                self._drive()

    def _gimbal_goal(self, x, y):
        """gimbalCtrlSimple() / gimbalCtrlMove(): clamp, then map to ticks.
        ArduinoJson reads a missing or non-number field as 0."""
        x = float(x) if _number(x) else 0.0
        y = float(y) if _number(y) else 0.0
        x = max(GIMBAL_X_RANGE[0], min(GIMBAL_X_RANGE[1], x))
        y = max(GIMBAL_Y_RANGE[0], min(GIMBAL_Y_RANGE[1], y))
        self.servo_goal = [SERVO_CENTRE + _arduino_map(x, 0, 360, 0, SERVO_TICKS),
                           SERVO_CENTRE - _arduino_map(y, 0, 360, 0, SERVO_TICKS)]
        self.gimbal_driven = True

    @property
    def gimbal_angles(self):
        """(pan, tilt) in degrees as the firmware computes them from the
        servos' positions: the truth the feedback reports."""
        return _pan_angle(self.servo_pos[0]), _tilt_angle(self.servo_pos[1])

    def _servos(self, dt: float):
        """The two servos travel toward their goals at GIMBAL_DEG_PER_S, and
        the body's camera follows the pan servo (the firmware's +X taken as
        clockwise, as `robot/hardware_robot.py`'s PAN_SIGN)."""
        if self.module_type == MODULE_GIMBAL and self.steady:
            # ROS_Driver.ino moduleType_Gimbal() -> gimbalSteady(): the IMU's
            # pitch is zero here.
            self._gimbal_goal(0, self.steady_y)
        step = GIMBAL_DEG_PER_S * dt * SERVO_TICKS / 360.0
        for i in range(2):
            gap = self.servo_goal[i] - self.servo_pos[i]
            self.servo_pos[i] += max(-step, min(step, gap))
        world = getattr(self.body, "world", None)
        if self.gimbal_driven and world is not None and hasattr(world, "pan"):
            # grid_world's pan is in units of PAN_ANGLE_RAD (90 deg).
            world.pan = self.gimbal_angles[0] / 90.0

    def _touch(self):
        self.heartbeat_stopped = False
        self.last_cmd_at = time.monotonic()

    # ---------- the firmware ----------

    def _set_goal_speed(self, left: float, right: float):
        """movtion_module.h setGoalSpeed(): closed loop in every mainType."""
        self.use_pid = True
        # if(inputLeft < -2.0 || inputLeft > 2.0) return;  (and right)
        if not (-2.0 <= left <= 2.0) or not (-2.0 <= right <= 2.0):
            return
        self._note_setpoint(left, right, self._cause)
        self.setpoint = [left, right]
        self.battery.driving(left != 0 or right != 0)

    def _note_setpoint(self, left: float, right: float, cause: str):
        """Append a transition to `setpoint_log` (3.257); a setpoint set to
        what it already is is not one."""
        if [left, right] == self.setpoint:
            return
        self._setpoint_seq += 1
        self.setpoint_log.append((self._setpoint_seq, time.monotonic(),
                                  (left, right), cause))

    def setpoint_history(self):
        """A copy of `setpoint_log`, taken under the board's lock: other
        threads append to it while a test reads."""
        with self.lock:
            return list(self.setpoint_log)

    def _heartbeat(self):
        """movtion_module.h heartBeatCtrl()."""
        if (time.monotonic() - self.last_cmd_at) * 1000 > self.heartbeat_ms:
            if not self.heartbeat_stopped:
                self.heartbeat_stopped = True
                self._cause = "heartbeat"
                self._set_goal_speed(0.0, 0.0)
                self._cause = None

    def _wheel_speeds(self):
        """What the wheels actually do this loop, m/s."""
        if self.use_pid:
            return list(self.setpoint)           # an ideal PID
        return [p / 255.0 * NO_LOAD_WHEEL_M_S for p in self.pwm]

    def _feedback(self):
        """ugv_advance.h baseInfoFeedback(): rate-limited to one frame per
        feedbackFlowExtraDelay ms, whether streamed or asked for (T:130)."""
        now = time.monotonic()
        if now < self.silent_until:
            return
        if (now - self._last_feedback_at) * 1000 < self.feedback_interval_ms:
            return
        self._last_feedback_at = now
        odl, odr = self._odometers_cm(self.counts)
        frame = {"T": 1001, "L": round(self.measured[0], 4), "R": round(self.measured[1], 4),
                 "ax": 0, "ay": 0, "az": 0, "gx": 0, "gy": 0, "gz": 0,
                 "mx": 0, "my": 0, "mz": 0,
                 "odl": odl, "odr": odr,
                 "v": int(self.battery_v() * 100)}   # int v_int = (int)(loadVoltage_V * 100);
        imu_raw = getattr(self.body, "imu_raw", None)
        if imu_raw is not None:
            # 3.247: the ICM-20948's raw counts off the simulated chassis
            # (gravity, the body's own acceleration, rotation), in the board's
            # axes; the magnetometer stays zero (nothing reads it).
            frame.update(imu_raw())
            if frame["ax"] or frame["ay"] or frame["az"]:
                # 3.461: a live IMU never sends one sample twice for long. The
                # simulated one without noise does, standing, and would count
                # as dead. One count of `az` is 1/8192 g; nothing reads `gz`'s.
                self._imu_flip ^= 1
                frame["az"] += self._imu_flip
                frame["gz"] += self._imu_flip
        if self.module_type == MODULE_GIMBAL:
            # baseInfoFeedback(): case 2: pan/tilt from the servos' positions
            pan, tilt = self.gimbal_angles
            frame["pan"], frame["tilt"] = round(pan, 4), round(tilt, 4)
        if self.firmware == "fork":
            frame["odlt"], frame["odrt"] = self._odometers_tenth_mm(self.counts)
            frame["ms"] = self.millis()               # last_feedback_time = millis();
        w = self.body.get_wheel_state()
        truth = (w["left"]["position_rad"] * w["wheel_radius_m"],
                 w["right"]["position_rad"] * w["wheel_radius_m"])
        if self._write(frame):
            self.sent_truth.append(truth)

    def _advance_to_now(self):
        """3.397: let the body's wheels run at the speeds in force up to
        now. Called under `lock` before anything changes them, so a command
        takes effect when it arrives: set at the next loop and integrated
        over the whole interval, a stop wiped out the travel before it
        (up to 2.7 mm at 0.2 m/s on the fakes, more when host load
        stretched the loop)."""
        if self._stopped:
            return
        now = time.monotonic()
        if now > self._advanced_at:
            self.body.advance(now - self._advanced_at)
        self._advanced_at = now

    def _advance_guarded(self):
        """`_advance_to_now()` for a caller whose own work must still happen
        (a command, a reboot, a close): the body's physics raising costs
        that interval's travel, counted, never the caller's work."""
        try:
            self._advance_to_now()
        except Exception as e:  # noqa: BLE001
            self.advance_errors += 1
            self.last_advance_error = f"{type(e).__name__}: {e}"[:200]
            self._advanced_at = time.monotonic()

    def _drive(self):
        """Give the body this loop's wheel speeds, from now on (under `lock`)."""
        if self._stopped:
            return
        speeds = self._wheel_speeds()
        self.body.set_wheel_velocity(speeds[0] / self._radius, speeds[1] / self._radius)

    def _loop(self):
        last = time.monotonic()
        while self._running:
            time.sleep(BOARD_LOOP_S)
            now = time.monotonic()
            dt, last = now - last, now
            with self.lock:
                self._flush()
                self._advance_to_now()
                self._servos(dt)
                # getLeftSpeed(): speedGetA = plusesRate * (count - lastCount) / dt
                # -- MEASURED, so a whole number of edges per loop.
                counts = self.counts
                per_count = math.pi * self.wheel_d / self.pulses
                # 3.397: over the time these counts cover, the body's, not the
                # sleep's (a wait on `lock` would otherwise read as speed).
                mdt = self._advanced_at - self._measured_at
                self._measured_at = self._advanced_at
                if mdt > 0:
                    self.measured = [(counts[i] - self._last_counts[i]) * per_count / mdt
                                     for i in range(2)]
                self._last_counts = counts
                if self.feedback_continuous:
                    self._feedback()
                self._heartbeat()
                self._drive()

    def close(self):
        self._running = False
        with self.lock:
            # 3.397: the body's time ends here. A command that still reaches
            # `_handle()` (a held web request, a reader past its join) moves
            # nothing: no running firmware would.
            self._advance_guarded()
            self._stopped = True
        for t in self._threads:
            t.join(timeout=1.0)
        for fd in (self._master, self._slave):
            try:
                os.close(fd)
            except OSError:
                pass


class FakeEsp32Http:
    """The board's web route (3.217): `GET /js?json=<command>` on a local
    port, into the same `_handle()` the pty feeds.

    `delay_s` holds every reply (a number, or a callable giving one per
    request). `lose_next(n, hang_s)` loses the next `n` requests on the way:
    the board never sees them and the client hears nothing for `hang_s` --
    what a dropped Wi-Fi exchange looks like from the host. That the real
    board's lost requests ARE lost on the way, not a busy board, is not
    known (3.217 step B measures it). `late_next(n, late_s)` is the other
    way a request goes wrong: the board acts on it, `late_s` late, after the
    host has given up. With `behind` (a predicate on a command, 3.257) the
    late request is instead held until the board has handled a command
    `behind` accepts, then applied before any request after that one: an
    order, not a race against the host's timeout (at most `HOLD_MAX_S`).
    `refuse()` closes the port.

    `received` is (monotonic time, command) for every command handled.
    """

    HOLD_MAX_S = 5.0

    def __init__(self, board: FakeEsp32, delay_s=0.0):
        self.board = board
        self.delay_s = delay_s
        self.received = []
        self.requests = 0
        self._lose = 0
        self._hang_s = 0.0
        self._late = 0
        self._late_s = 0.0
        self._behind = None
        self._held = 0              # late requests waiting on `_behind`
        self._released = False      # ...and a command `_behind` accepts was handled
        self._conns = set()
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        face = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            # Headers and body in one segment: written apart they wait out
            # Nagle against the client's delayed ACK, 40 ms a reply.
            wbufsize = 65536

            def setup(self):
                super().setup()
                with face._lock:
                    face._conns.add(self.connection)

            def finish(self):
                with face._lock:
                    face._conns.discard(self.connection)
                super().finish()

            def do_GET(self):  # noqa: N802 -- http.server's name
                url = urllib.parse.urlsplit(self.path)
                line = urllib.parse.parse_qs(url.query).get("json", [""])[0]
                with face._lock:
                    face.requests += 1
                    lost = face._lose > 0
                    if lost:
                        face._lose -= 1
                    hang = face._hang_s
                    late = face._late > 0
                    if late:
                        face._late -= 1
                    late_s = face._late_s
                    held = late and not lost and face._behind is not None
                    if held:
                        face._held += 1
                if held:
                    with face._cond:
                        face._cond.wait_for(lambda: face._released or not face._open,
                                            timeout=face.HOLD_MAX_S)
                        if not face._open:
                            # The port closed while it waited: it never lands.
                            face._held -= 1
                            face._released = face._released and face._held > 0
                            face._cond.notify_all()
                            self.close_connection = True
                            return
                elif late:
                    time.sleep(late_s)
                if lost:
                    time.sleep(hang)
                    self.close_connection = True
                    return
                delay = face.delay_s() if callable(face.delay_s) else face.delay_s
                if delay:
                    time.sleep(delay)
                if url.path != "/js":
                    if held:
                        with face._cond:
                            face._held -= 1
                            face._released = face._released and face._held > 0
                            face._cond.notify_all()
                    self.send_error(404)
                    return
                try:
                    cmd = json.loads(line)
                except ValueError:
                    cmd = None
                with face._cond:
                    if not held:
                        # A held request, once released, goes before this one.
                        face._cond.wait_for(lambda: not (face._released and face._held),
                                            timeout=face.HOLD_MAX_S)
                    # One at a time, as the board's single web task.
                    face.board._handle(line.encode())
                    face.received.append((time.monotonic(), cmd))
                    if held:
                        face._held -= 1
                        if not face._held:
                            face._released = False
                    elif (face._held and face._behind is not None and isinstance(cmd, dict)
                          and face._behind(cmd)):
                        face._released = True
                    face._cond.notify_all()
                body = b"{}"
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                    self.wfile.flush()
                except OSError:
                    self.close_connection = True    # the host gave up on this one

            def log_message(self, *args):
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._open = True
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()

    def lose_next(self, n: int = 1, hang_s: float = 1.0) -> None:
        with self._lock:
            self._lose, self._hang_s = n, hang_s

    def late_next(self, n: int = 1, late_s: float = 0.15, behind=None) -> None:
        with self._lock:
            if self._held:
                raise RuntimeError("a held request is still waiting on the last `behind`")
            self._late, self._late_s, self._behind = n, late_s, behind

    def wheel_commands(self):
        with self._lock:
            return [(t, c) for t, c in self.received
                    if isinstance(c, dict) and c.get("T") == 1]

    def refuse(self) -> None:
        """Close the port and every open connection: a kept-alive one dies
        and a new one is refused from here on."""
        if self._open:
            with self._cond:
                self._open = False
                self._cond.notify_all()         # a held request is let go
            self._server.shutdown()
            self._server.server_close()
            self._thread.join(timeout=1.0)
            with self._lock:
                conns = list(self._conns)
            for conn in conns:
                try:
                    conn.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def close(self) -> None:
        self.refuse()
