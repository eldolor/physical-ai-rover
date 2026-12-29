# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
factory.py

Single place that decides which backend implements RobotInterface.
brain/ should only ever call get_robot() -- never import sim.mock_robot
or a future robot.hardware_robot directly. This is what makes the
Phase 11 hardware swap-in a config change instead of a code change.
"""

import functools
import math
import os
from pathlib import Path

from config.schema import DEFAULT_PATH as _DEFAULT_CONFIG
from config.schema import RobotConfig, from_dict, load
from robot.interface import RobotInterface


def load_config(config_path: str | Path = _DEFAULT_CONFIG) -> dict:
    """config/robot.yaml as a dict, checked by config/schema.py first (Y2,
    3.269): an unknown key or an out-of-range safety number raises here."""
    return dict(load(config_path).raw)


def _checked(config) -> RobotConfig:
    """A loaded RobotConfig as it is; a dict (a test's, or load_config()'s)
    checked by the schema."""
    return config if isinstance(config, RobotConfig) else from_dict(config)


def robot_mode(config) -> str:
    """The body's mode: ROBOT_MODE over the yaml's `mode` (whose default is
    the schema's). The robot server reports the same resolution in /health."""
    return os.environ.get("ROBOT_MODE") or _checked(config).mode


def _lidar(config: dict, body):
    """3.42: the D500 on its serial device, read by the robot server. On the
    car `ROBOT_LIDAR` (or `hardware.lidar_port`) is its udev name; in the
    simulator `SIM_LIDAR=fake` and `service/tunnel/run.sh` points
    `ROBOT_LIDAR` at `sim/fake_lidar.py`'s pty. None: no lidar driver, and
    the scan stays whatever the body supplies (the sim's, or unusable).
    Its yaw is the body description's calibrated one (Y7: LIDAR_YAW_DEG >
    the unit's file > body.yaml's nominal)."""
    port = os.environ.get("ROBOT_LIDAR") or (config.get("hardware") or {}).get("lidar_port")
    if not port:
        return None
    from robot.lidar_ld19 import Ld19Lidar

    return Ld19Lidar(port, yaw_deg=body.calibration.lidar_yaw_deg)


def _camera(config: dict):
    """3.90 A: the car's camera as a stream (`robot/camera_stream.py`). On
    the car `ROBOT_CAMERA` (or `hardware.camera_device`) is its device, a
    udev name or an index. None: no camera driver, and the frame stays
    whatever the body supplies (the sim's, or the board's honest refusal).
    `SIM_CAMERA=fake` stands sim/fake_camera.py in for the camera."""
    from robot.camera_stream import CameraStream, OpenCvSource, encode_jpeg

    if os.environ.get("SIM_CAMERA") == "fake":
        # 3.90 A: a 30 fps stand-in (sim/fake_camera.py), for the stream's
        # own measurements. Its pictures are noise: a mission sees nothing.
        from sim.fake_camera import DEFAULT_FPS, FakeCameraSource

        fps = float(os.environ.get("SIM_CAMERA_FPS") or DEFAULT_FPS)
        return CameraStream(lambda: FakeCameraSource(fps), name="camera")
    device = os.environ.get("ROBOT_CAMERA") or (config.get("hardware") or {}).get("camera_device")
    if not device:
        return None

    return CameraStream(lambda: OpenCvSource(device), encode=encode_jpeg, name="camera")


def _depth(config: dict):
    """3.222: the OAK-D Lite's depth as the floor band and the drop block
    (`robot/oakd_depth.py`). `ROBOT_DEPTH=oakd` (or `hardware.depth`) turns
    it on; the mount is `hardware.depth_mount`, each field overridable by
    env. None: no depth driver, and the grid stays whatever the body
    supplies (the sim's, or unusable)."""
    hw = config.get("hardware") or {}
    kind = os.environ.get("ROBOT_DEPTH") or hw.get("depth")
    # Amendment 8: the drop block off for attended K1-K3 runs; env only, never
    # yaml, so a config file can never switch the drop guard off. Checked
    # before anything else, so a typo never passes silently (review).
    # 3.249: `evidence`, a drop only where points are seen below the floor.
    drop_raw = os.environ.get("ROBOT_DEPTH_DROP") or "on"
    drop_got = drop_raw.strip().lower()
    if drop_got not in ("on", "off", "evidence"):
        raise ValueError(f"ROBOT_DEPTH_DROP {drop_raw!r}: 'on', 'off' or 'evidence' (env only)")
    if not kind:
        if drop_got != "on":
            raise ValueError(f"ROBOT_DEPTH_DROP={drop_got} without ROBOT_DEPTH=oakd does nothing: "
                             "there is no depth driver to switch")
        return None
    if kind != "oakd":
        raise ValueError(f"unknown depth camera {kind!r} (ROBOT_DEPTH / hardware.depth): "
                         "the one driver is 'oakd'")
    from robot.oakd_depth import DepthCamera, Mount, OakdSource, check_depth_setting

    given = hw.get("depth_mount") or {}
    fields = {"height_cm": "DEPTH_HEIGHT_CM", "pitch_deg": "DEPTH_PITCH_DEG",
              "x_cm": "DEPTH_X_CM", "lateral_cm": "DEPTH_LATERAL_CM"}
    # "" is unset (3.76 N1), and so is a yaml key left empty (None).
    mount = Mount(**{k: float(os.environ.get(env) or (given.get(k) if given.get(k) is not None
                                                      else getattr(Mount, k)))
                     for k, env in fields.items()})
    # Amendment 2 (3.222): 15 fps, decimated on the device; "" is unset.
    def setting(env, key, default):
        got = os.environ.get(env) or hw.get(key)
        return default if got is None or got == "" else got

    fps_got = setting("ROBOT_DEPTH_FPS", "depth_fps", 15.0)
    dec_got = setting("ROBOT_DEPTH_DECIMATE", "depth_decimate", 1)   # amendment 5: 2 needs rectified_right
    try:
        fps = float(fps_got)
        decimation = {"1": 1, "2": 2}[str(dec_got).strip()]   # 1.9, 2.0 or true are refused
    except (TypeError, ValueError, KeyError):
        fps, decimation = math.nan, None
    if isinstance(fps_got, bool) or not (math.isfinite(fps) and 1.0 <= fps <= 30.0) or decimation is None:
        raise ValueError(f"unusable depth rate: fps {fps_got!r} (1-30), "
                         f"decimation {dec_got!r} (1 or 2)")
    align = str(setting("ROBOT_DEPTH_ALIGN", "depth_align", "right")).strip()
    check_depth_setting(decimation, align)      # amendment 5; refused, never guessed
    return DepthCamera(functools.partial(OakdSource, fps=fps, decimation=decimation, align=align),
                       mount=mount, drop={"on": True, "off": False}.get(drop_got, drop_got))


def _close_all(*devices) -> None:
    """A failed HardwareRobot leaves the camera and lidar readers it was
    given holding their devices; close them, each on its own."""
    for device in devices:
        if device is not None and hasattr(device, "close"):
            try:
                device.close()
            except Exception:  # noqa: BLE001 -- already failing; best-effort
                pass


def real_board_body(config: dict):
    """Y7 (3.277, D-5): the Rover described for the unit on a REAL board:
    its calibration file (`bodies/rover/calibration/<unit>.yaml`), the unit
    named by PICAR_UNIT or `hardware.unit`, under the env overrides
    (LIDAR_YAW_DEG, TRACK_SCRUB, ROBOT_LIDAR_SELF_BOX_CM). Raises when no
    unit is named, and FileNotFoundError naming the path when the unit has
    no file (criterion e): a real chassis never runs on numbers measured on
    another. The track scrub replaces 3.35's `hardware.track_scrub` (the ROS
    container still reads TRACK_SCRUB at launch -- set both)."""
    from robot.body import calibration_path, load_body, unit_from

    unit = unit_from(config.get("hardware"))
    if unit is None:
        raise ValueError("mode: hardware on a real board needs its unit named: set PICAR_UNIT "
                         "or hardware.unit (its measurements are in "
                         f"{calibration_path('<unit>')}; D-5, PLAN-body-agnostic.md Y7)")
    return load_body(unit=unit)


def fake_board_body():
    """Y7: the fake board's body is the simulator's: nominal values under the
    env overrides, and track scrub 1.0 whatever the setting -- the sim body
    does not scrub, so the car's correction would make it turn wrong (3.35)."""
    from robot.body import sim_body

    return sim_body()


def _gimbal(config: dict, default: bool) -> bool:
    """3.220: whether the robot server drives the pan-tilt through the board.
    ROBOT_GIMBAL ("1"/"0") wins over `hardware.gimbal`; "" is unset."""
    raw = os.environ.get("ROBOT_GIMBAL") or None
    if raw is None:
        raw = (config.get("hardware") or {}).get("gimbal")
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"ROBOT_GIMBAL / hardware.gimbal must be on or off, got {raw!r}")


def _set_up_refresh() -> bool:
    """3.451: whether the motor board's heartbeat and lamps are sent again
    once a second on the serial line. On unless ROBOT_SET_UP_REFRESH=off, for
    a board that fails the Rover's check; env only, and a typo refuses the
    start (as ROBOT_DEPTH_DROP)."""
    raw = os.environ.get("ROBOT_SET_UP_REFRESH") or "on"
    got = raw.strip().lower()
    if got not in ("on", "off"):
        raise ValueError(f"ROBOT_SET_UP_REFRESH {raw!r}: 'on' or 'off' (env only)")
    return got == "on"


def _camera_tilt(config: dict):
    """3.239: the open-loop tilt (degrees, up positive) the robot server points
    the pan-tilt camera at once, with the gimbal off. ROBOT_CAMERA_TILT_DEG
    wins over `hardware.camera_tilt_deg`; unset ("" too) is None: no command,
    frames as before."""
    raw = os.environ.get("ROBOT_CAMERA_TILT_DEG") or None
    if raw is None:
        raw = (config.get("hardware") or {}).get("camera_tilt_deg")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"ROBOT_CAMERA_TILT_DEG / hardware.camera_tilt_deg must be a number, "
                         f"got {raw!r}") from None


def get_robot(config_path: str | Path | RobotConfig = _DEFAULT_CONFIG) -> RobotInterface:
    """The body. `config_path` may be an already-loaded RobotConfig, so the
    robot server reads the file once (Y2)."""
    cfg = config_path if isinstance(config_path, RobotConfig) else load(config_path)
    return _with_drive(_backend(cfg), cfg)


def _with_drive(robot: RobotInterface, cfg: RobotConfig) -> RobotInterface:
    """R4 (PLAN-ros-alignment.md 3.13): under `drive: ros` every verb is
    executed as velocities through the ROS container, which becomes the one
    writer to the wheels. `direct` (the default) leaves the backend as it is.
    ROBOT_DRIVE overrides the yaml, as ROBOT_MODE does."""
    mode = os.environ.get("ROBOT_DRIVE") or cfg.drive.mode
    if mode == "direct":
        return robot
    if mode == "ros":
        from robot.ros_drive import RosDriveRobot

        url = os.environ.get("ROS_BRIDGE_URL") or cfg.drive.bridge_url
        return RosDriveRobot(robot, url, secret=os.environ.get("APP_SHARED_SECRET", ""))
    raise ValueError(f"Unknown drive mode in config: {mode!r} (direct | ros)")


def build_fake_body(config: dict):
    """The fake motor board's simulated body and the board turning it
    (R7). One function for both places it runs: in this process, and in
    sim/body_server.py's (3.36) -- so the two cannot drift apart."""
    from sim.fake_esp32 import FakeEsp32
    from sim.mock_robot import MockRobot

    body = MockRobot(_sim_world(config), drop_mode=_sim_drop_mode())
    return body, FakeEsp32(body)


def _sim_drop_mode() -> str:
    """3.249: SIM_DROP picks the simulated depth camera's drop block, as
    ROBOT_DEPTH_DROP does the car's: `on` (unset; 3.159's block), `evidence`
    (only points seen below the floor), `off` (no block). "" is unset."""
    raw = os.environ.get("SIM_DROP") or ""
    got = raw.strip().lower() or "on"
    if got not in ("on", "off", "evidence"):
        raise ValueError(f"SIM_DROP {raw!r}: 'on', 'off' or 'evidence'")
    return got


def _sim_world(config: dict):
    """The house SIM_MAP names -- else config/robot.yaml's `sim_map`, else
    the starter house (handoff 4f: the yaml key used to be read by nothing)
    -- with the people and pets SIM_MOVERS names, if any
    (PLAN-ros-alignment.md 3.30)."""
    from sim.maps import build_movers, build_world

    house = os.environ.get("SIM_MAP") or config.get("sim_map") or "starter_house"
    world = build_world(house)
    if os.environ.get("SIM_MOVERS"):
        from sim.movers import DiscMover
        movers = build_movers(house, os.environ["SIM_MOVERS"])
        # 3.234.A: a disc mover lives in this process's world only -- the
        # split body's sensor programs and the fake lidar read a replica
        # that carries cells, not discs, so the veto would be blind to an
        # obstacle the body stops at. Refused rather than half-seen.
        if (any(isinstance(m, DiscMover) for m in movers)
                and (os.environ.get("SIM_MOTOR_BOARD") == "fake"
                     or os.environ.get("SIM_LIDAR") == "fake")):
            raise ValueError(f"SIM_MOVERS={os.environ['SIM_MOVERS']!r}: disc movers run in "
                             "one process only, not with SIM_MOTOR_BOARD=fake or SIM_LIDAR=fake")
        for mover in movers:
            world.add_mover(mover)
    return world


def _mujoco_body(config: dict) -> RobotInterface:
    """3.329.B-2: the MuJoCo body (`sim/mujoco_body/`), in process as the
    user chose at 3.329.AU, in the house SIM_MAP (or `sim_map`) names.
    MuJoCo is optional (requirements-mujoco.txt): without it this mode
    refuses by name. The grid's opt-in realism it does not model yet --
    sensor noise and odometry drift (each needs a named seed, A.3) and
    movers -- is refused rather than silently dropped; `sim.realtime` and
    SIM_BATTERY_V are kept, as under `mode: sim`."""
    import importlib.util

    if importlib.util.find_spec("mujoco") is None:
        raise ValueError("mode: mujoco needs MuJoCo: pip install -r requirements-mujoco.txt")
    sim_config = config.get("sim", {}) or {}
    if (sim_config.get("sensor_noise") or {}).get("enabled", False):
        raise ValueError("mode: mujoco has no sensor noise yet (sim.sensor_noise.enabled)")
    if (sim_config.get("odom_drift") or {}).get("enabled", False) or os.environ.get("SIM_ODOM_DRIFT"):
        raise ValueError("mode: mujoco has no odometry drift yet (sim.odom_drift, SIM_ODOM_DRIFT)")
    for name in ("SIM_SLIP_LOW", "SIM_LOW_STEP", "SIM_IMU_NOISE"):
        if os.environ.get(name):
            raise ValueError(f"mode: mujoco does not model {name} yet: unset it (3.329.C, A.3)")
    from sim.mujoco_body.robot import MujocoRobot

    body = MujocoRobot(_sim_world(config), realtime=bool(sim_config.get("realtime", False)))
    if os.environ.get("SIM_BATTERY_V"):
        from sim.battery import SimBattery
        body.battery = SimBattery.from_env(clock=lambda: body.world.sim_time)
    return body


def _backend(config) -> RobotInterface:
    # ROBOT_MODE overrides the yaml, the same pattern control/brain_config.py
    # already uses for ROBOT_URL/VISION_URL: a deployed image stays generic
    # (one ECR image, per-environment mode from the ECS task's env vars)
    # instead of needing a config/robot.yaml baked per deployment target --
    # see cloudformation/teleop-robot.yaml. Unset by default, so local dev
    # and the test suite are unaffected.
    cfg = _checked(config)
    mode = robot_mode(cfg)
    config = dict(cfg.raw)          # the blocks still read as dicts below, checked

    if mode == "sim":
        from sim.mock_robot import MockRobot
        from sim.sensors import DistanceSensorModel

        # SIM_MAP picks the house (sim/maps/__init__.py); the starter house
        # is the default and what every existing test was measured on.
        world = _sim_world(config)
        sim_config = config.get("sim", {})
        realtime = bool(sim_config.get("realtime", False))

        # Phase S5. Both defaults (enabled: false, and every value below
        # it) reproduce MockRobot's pre-S5 exact behavior exactly -- see
        # sim/sensors.py's own docstring for what turning this on changes
        # and why it's opt-in.
        noise_config = sim_config.get("sensor_noise", {}) or {}
        sensor = None
        if noise_config.get("enabled", False):
            sensor = DistanceSensorModel(
                min_range_cm=noise_config.get("min_range_cm", 2.0),
                max_range_cm=noise_config.get("max_range_cm", 400.0),
                noise_stddev_cm=noise_config.get("stddev_cm", 0.0),
                dropout_rate=noise_config.get("dropout_rate", 0.0),
                read_latency_s=noise_config.get("read_latency_s", 0.0),
            )

        # R5 (PLAN-ros-alignment.md 3.14): encoders that misreport, so
        # odometry drifts for SLAM to correct. Off by default.
        drift = sim_config.get("odom_drift", {}) or {}
        scale = ((float(drift.get("left_scale", 1.0)), float(drift.get("right_scale", 1.0)))
                 if drift.get("enabled", False) else (1.0, 1.0))
        # SIM_ODOM_DRIFT="left,right" overrides the yaml, as ROBOT_DRIVE does.
        if os.environ.get("SIM_ODOM_DRIFT"):
            left, right = os.environ["SIM_ODOM_DRIFT"].split(",")
            scale = (float(left), float(right))
        # 3.137: a simulated pack only when a run asks for one (SIM_BATTERY_V),
        # on the simulator's own clock, so the battery ladder runs in process.
        # (Known limit: a house swap, 3.72, restarts the simulator's clock,
        # and with it the drain.)
        body = MockRobot(world, realtime=realtime, sensor=sensor, encoder_scale=scale,
                         drop_mode=_sim_drop_mode())
        if os.environ.get("SIM_BATTERY_V"):
            from sim.battery import SimBattery
            body.battery = SimBattery.from_env(clock=lambda: body.world.sim_time)
        return body

    if mode == "mujoco":
        return _mujoco_body(config)

    if mode == "teleop":
        from sim.teleop_robot import TeleopRobot, DEFAULT_STALL_TIMEOUT_S

        stall_timeout_s = config.get("teleop", {}).get(
            "stall_timeout_s", DEFAULT_STALL_TIMEOUT_S
        )
        return TeleopRobot(stall_timeout_s=stall_timeout_s)

    if mode == "hardware":
        # R7 (PLAN-ros-alignment.md 3.16): the real motors, over the ESP32
        # driver board's serial line. ROBOT_SERIAL names the port (a udev
        # symlink on the car -- HARDWARE-BOM.md 4.2: never /dev/ttyUSB0 by
        # order). SIM_MOTOR_BOARD=fake runs the SAME backend against
        # sim/fake_esp32.py on a pseudo-terminal, turning a sim body's wheels
        # -- so the whole stack exercises the hardware code path without a
        # board. The camera and lidar are not the board's: until their
        # drivers exist, the sim body stands in for them in the fake variant,
        # and on the car they answer "unusable".
        from robot.hardware_robot import HardwareRobot
        from robot.frame_log import from_env as frame_log_from_env

        refresh = _set_up_refresh()          # 3.451: a typo refuses, before any device

        if os.environ.get("SIM_MOTOR_BOARD") == "fake":
            # 3.36: the fake board, its simulated body and the body's sensors
            # run as their own programs -- sim/body_server.py (physics, the
            # board, the truth) and sim/sensor_server.py (the sensors, several
            # workers) -- and NEVER in this process: the robot server opens
            # the board's pty as a serial device and reads the sensors over
            # HTTP, which is what it does on the car. service/tunnel/run.sh
            # starts them; tests/conftest.py's `sim_programs` does in tests.
            # track_scrub 1.0 whatever the setting: the sim body does not
            # scrub, so the car's correction would make it turn wrong (3.35;
            # `fake_board_body()`).
            body_url = os.environ.get("SIM_BODY_URL", "")
            sensors_url = os.environ.get("SIM_SENSORS_URL", "")
            if not (body_url and sensors_url):
                raise ValueError(
                    "SIM_MOTOR_BOARD=fake runs the simulated body as separate programs "
                    "(PLAN-ros-alignment.md 3.36): set SIM_BODY_URL and SIM_SENSORS_URL "
                    "and start sim/body_server.py and sim/sensor_server.py -- "
                    "service/tunnel/run.sh does all of it")
            from sim.body_client import SimBodyClient

            body = fake_board_body()         # before the client opens: nothing to close
            sensors = SimBodyClient(body_url, sensors_url,
                                    secret=os.environ.get("APP_SHARED_SECRET", ""))
            lidar = _lidar(config, body)
            camera = _camera(config)
            depth = None
            try:
                depth = _depth(config)       # inside: a bad setting closes the others (review)
                # 3.220: the fake board models the gimbal, so the sim drives
                # it the car's way unless ROBOT_GIMBAL=0 says otherwise.
                gimbal = _gimbal(config, default=True)
                # 3.331.B: last before the body, which owns and closes it;
                # nothing that can raise runs between them (review).
                flog = frame_log_from_env()
                return HardwareRobot(sensors.board_path, sensors=sensors, track_scrub=1.0,
                                     body=body,
                                     **({"frame_log": flog} if flog else {}),
                                     gimbal=gimbal,
                                     **({} if refresh else {"set_up_refresh": False}),
                                     **({"lidar": lidar} if lidar else {}),
                                     **({"camera": camera} if camera else {}),
                                     **({"depth": depth} if depth else {}))
            except Exception:
                _close_all(depth, camera, lidar)
                raise
        port = os.environ.get("ROBOT_SERIAL") or (config.get("hardware") or {}).get("serial_port")
        if not port:
            raise ValueError("mode: hardware needs ROBOT_SERIAL (or hardware.serial_port) "
                             "-- the ESP32 driver board's serial device")
        # 3.217, a stopgap: a board whose serial receive is dead takes its
        # commands over its web route instead; feedback stays on `port`.
        command_url = (os.environ.get("ROBOT_COMMAND_URL")
                       or (config.get("hardware") or {}).get("command_url"))
        body = real_board_body(config)       # before any device is opened: nothing to close
        lidar = _lidar(config, body)
        camera = _camera(config)
        depth = None
        try:
            depth = _depth(config)           # inside: a bad setting closes the others (review)
            # 3.220: off on a real board until its step (criterion 6) is run.
            tilt = _camera_tilt(config)
            gimbal = _gimbal(config, default=False)
            # 3.331.B: last before the body, which owns and closes it;
            # nothing that can raise runs between them (review).
            flog = frame_log_from_env()
            return HardwareRobot(port, track_scrub=body.calibration.track_scrub, body=body,
                                 **({"frame_log": flog} if flog else {}),
                                 **({"gimbal": True} if gimbal else {}),
                                 **({} if refresh else {"set_up_refresh": False}),
                                 **({"camera_tilt_deg": tilt} if tilt is not None else {}),
                                 **({"command_url": command_url} if command_url else {}),
                                 **({"lidar": lidar} if lidar else {}),
                                 **({"camera": camera} if camera else {}),
                                 **({"depth": depth} if depth else {}))
        except Exception:
            _close_all(depth, camera, lidar)     # their readers hold the devices (review)
            raise

    raise ValueError(f"Unknown robot mode in config: {mode!r}")


class NoOtherHouse(LookupError):
    """3.279: no usable house other than the current one to swap to."""


class PlainSimHouseSwapper:
    """3.266 / Y5 (audit L1): the `/sim/house/random` route's sim half, kept
    here beside the other backend choices so `robot/server.py` imports no
    `sim.*`. Built only by `plain_sim_house_swapper`."""

    def __init__(self, robot, world_model):
        self._robot = robot
        self._world_model = world_model

    @property
    def current(self):
        return self._robot.world.map_name

    def pick(self, count: int) -> str:
        """A random ProcTHOR house among the first `count` usable ones, not
        the current one. Raises `NoOtherHouse` when there is none (3.279: it
        was an `IndexError`, a 500)."""
        import random
        from sim.maps.procthor import usable
        choices = [f"procthor:val:{i}" for i in usable()[:count]]
        others = [c for c in choices if c != self.current]
        if not others:
            raise NoOtherHouse(f"no usable house other than {self.current!r}")
        return random.choice(others)

    def build(self, name: str):
        """The new house's grid, with `SIM_MOVERS` applied. Slow: call it
        before taking any lock."""
        from sim.maps import build_movers, build_world
        grid = build_world(name)
        movers = os.environ.get("SIM_MOVERS", "")
        if movers:
            for mover in build_movers(name, movers):
                grid.add_mover(mover)
        return grid

    def load(self, grid) -> None:
        self._robot.load_house(grid)
        self._world_model.load_house(grid)


def plain_sim_house_swapper(robot, world_model):
    """A `PlainSimHouseSwapper` if `robot` and `world_model` are the plain
    in-process simulator sharing one world, else None."""
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    if (type(robot) is MockRobot and isinstance(world_model, MockWorld)
            and world_model.world is robot.world):
        return PlainSimHouseSwapper(robot, world_model)
    return None
