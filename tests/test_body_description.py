# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_body_description.py

PLAN-body-agnostic.md Y7 (section 3.277): the Rover's `BodyDescription`.

* body.yaml holds today's numbers exactly, and every old constant name is an
  alias of the description (D-8: until Y8);
* the calibration precedence, env > the unit's file > body.yaml's nominal,
  for each of LIDAR_YAW_DEG, TRACK_SCRUB and ROBOT_LIDAR_SELF_BOX_CM, in the
  loader and at the consumer (criterion e);
* a real board with a missing unit file refuses to start, naming the path;
  the simulator, the fake board and teleop never read a unit file;
* `GET /body` and `RemoteRobot.describe()`;
* the moved config keys are refused by name.

The contract half (every backend answers `describe()`) is in
tests/test_robot_contract.py; body.yaml against the ROS side is
tests/test_wall_linters.py.
"""

import json
import shutil

import pytest
import yaml

import robot.body as body
from robot.body import BodyDescription, BodyError, load_body, nominal

ROVER_BOX = [-7.1, 3.2, -10.7, 8.5]        # tests/test_lidar_self_box.py's mast
ENV_KEYS = ("LIDAR_YAW_DEG", "TRACK_SCRUB", "ROBOT_LIDAR_SELF_BOX_CM", "PICAR_UNIT")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    yield
    body.nominal.cache_clear()


@pytest.fixture
def bodies(tmp_path, monkeypatch):
    """A copy of bodies/ the test may plant unit files in."""
    root = tmp_path / "bodies"
    shutil.copytree(body.ROOT / "bodies", root)
    monkeypatch.setattr(body, "BODIES_DIR", root)
    body.nominal.cache_clear()

    def plant(unit, **values):
        path = root / "rover" / "calibration" / f"{unit}.yaml"
        path.write_text(yaml.safe_dump({"unit": unit, **values}))
        return path
    return plant


# ---- today's numbers, exactly ----

def test_body_yaml_holds_todays_numbers_exactly():
    b = nominal()
    assert b.name == "rover"
    assert (b.footprint.length_m, b.footprint.width_m) == (0.253, 0.231)
    assert b.lidar.x_m == 0.040 and b.lidar.y_m == 0.0 and b.lidar.yaw_deg == -90.0
    assert b.drive.kind == "diff" and b.drive.max_v_m_s == 0.6
    assert (b.drive.diff.wheel_radius_m, b.drive.diff.track_m, b.drive.diff.counts_per_rev) == \
        (0.040, 0.172, 660)
    assert b.verbs.step_m == 0.30 and b.verbs.supported == ("FORWARD", "REVERSE", "LEFT", "RIGHT")
    assert (b.gimbal.pan_min_deg, b.gimbal.pan_max_deg) == (-90.0, 90.0)
    assert (b.gimbal.tilt_min_deg, b.gimbal.tilt_max_deg) == (-30.0, 30.0)
    assert b.cone_width_cm == 16.5
    assert (b.calibration.lidar_yaw_deg, b.calibration.track_scrub,
            b.calibration.lidar_self_box_cm) == (-90.0, 1.0, None)


# Y8 (3.278, D-8): the aliases are gone; each consumer reads the description.
Y7_ALIASES = {
    "robot.safety": ("MAX_LINEAR_M_S", "CHASSIS_WIDTH_CM", "LIDAR_X_M", "VERB_FULL_SPEED_M_S",
                     "LIDAR_TO_REAR_BUMPER_CM", "LIDAR_TO_FRONT_BUMPER_CM", "PATH_HALF_ANGLE_DEG"),
    "robot.motion": ("LIDAR_X_M", "VERB_FULL_SPEED_M_S"),
    "robot.hardware_robot": ("WHEEL_RADIUS_M", "TRACK_WIDTH_M", "COUNTS_PER_REV", "PAN_LIMIT_DEG",
                             "PAN_MIN_DEG", "TILT_LIMITS_DEG", "MOVE_M"),
    "robot.ros_drive": ("MOVE_M",),
    "robot.stairs_guard": ("LENGTH_M", "WIDTH_M"),
    "robot.mover_tracker": ("LIDAR_X_M",),
    "robot.tilt_guard": ("HALF_TRACK_M",),
    "robot.speed_limit": ("VERB_FULL_SPEED_M_S",),
    "world.nogo": ("HALF_WIDTH_M",),
    "brain.felt": ("FELT_AHEAD_M",),
    "brain.explore": ("VERB_STEP_M",),
}


def test_the_y7_aliases_and_copies_are_gone():
    """D-8, decided 2026-12-01: aliases until Y8, then removed (3.278)."""
    import importlib
    left = [f"{m}.{n}" for m, names in Y7_ALIASES.items()
            for n in names if hasattr(importlib.import_module(m), n)]
    assert not left, left


def test_the_two_reference_only_names_are_read_by_no_live_code():
    """3.278 decision 1 (the user, 2026-12-02): robot/safety.py keeps
    FOOTPRINT_LENGTH_M and FOOTPRINT_WIDTH_M for the frozen
    tests/pivot_reference.py alone; no module outside tests/ reads them."""
    import ast
    from robot import safety
    b = nominal()
    assert (safety.FOOTPRINT_LENGTH_M, safety.FOOTPRINT_WIDTH_M) == (
        b.footprint.length_m, b.footprint.width_m) == (0.253, 0.231)
    users = []
    for pkg in ("robot", "brain", "control", "world", "sim", "config", "service", "tools"):
        for path in sorted((body.ROOT / pkg).rglob("*.py")):
            rel = str(path.relative_to(body.ROOT))
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                name = (node.id if isinstance(node, ast.Name)
                        else node.attr if isinstance(node, ast.Attribute)
                        else node.name if isinstance(node, ast.alias) else None)
                if name in ("FOOTPRINT_LENGTH_M", "FOOTPRINT_WIDTH_M") and not (
                        rel == "robot/safety.py" and isinstance(node, ast.Name)
                        and isinstance(node.ctx, ast.Store)):
                    users.append(f"{rel}:{getattr(node, 'lineno', '?')}")
    assert not users, users


def test_the_cone_width_has_a_stated_source_and_is_kept():
    """Criterion f: the cone's width is body.yaml's `cone_width_cm`, KEPT at
    16.5 rather than derived from the footprint (23.1), which would widen
    the cone and change its answers. Y8: read per controller (Geometry)."""
    from robot import safety
    b = nominal()
    assert safety.Geometry(b).cone_width_cm == b.cone_width_cm == 16.5
    assert b.cone_width_cm != b.footprint.width_m * 100.0
    text = (body.ROOT / "bodies/rover/body.yaml").read_text()
    assert "cone_width_cm: 16.5" in text and "decision f" in text


def test_the_description_round_trips_as_json():
    b = load_body(unit="rover-1")
    again = BodyDescription.from_dict(json.loads(json.dumps(b.to_dict())))
    assert again == b
    assert b.to_dict()["footprint"]["polygon_m"] == [[0.1265, 0.1155], [-0.1265, 0.1155],
                                                     [-0.1265, -0.1155], [0.1265, -0.1155]]


def test_from_dict_refuses_what_is_not_a_body():
    with pytest.raises(BodyError):
        BodyDescription.from_dict({"name": "rover"})
    bad = nominal().to_dict()
    bad["footprint"]["length_m"] = -1
    with pytest.raises(BodyError, match="footprint.length_m"):
        BodyDescription.from_dict(bad)


# ---- calibration: env > the unit's file > nominal (criterion e) ----

CASES = [
    # key, env name, file value, env value, expected from env
    ("lidar_yaw_deg", "LIDAR_YAW_DEG", -88.5, "-91.25", -91.25),
    ("track_scrub", "TRACK_SCRUB", 1.3, "1.45", 1.45),
    ("lidar_self_box_cm", "ROBOT_LIDAR_SELF_BOX_CM", ROVER_BOX, "-6,2,-9,9", (-6.0, 2.0, -9.0, 9.0)),
]


@pytest.mark.parametrize("key, env, file_value, env_value, from_env", CASES)
def test_each_calibration_value_resolves_env_then_file_then_nominal(
        key, env, file_value, env_value, from_env, bodies, monkeypatch):
    bodies("unit-x", **{key: file_value})
    nominal_value = getattr(nominal().calibration, key)
    as_read = tuple(file_value) if isinstance(file_value, list) else file_value

    b = load_body()                                     # no unit: nominal
    assert getattr(b.calibration, key) == nominal_value and b.calibration.sources[key] == "nominal"
    b = load_body(unit="unit-x")                        # the unit's file
    assert getattr(b.calibration, key) == as_read and b.calibration.sources[key] == "calibration"
    monkeypatch.setenv(env, env_value)                  # env wins over the file ...
    b = load_body(unit="unit-x")
    assert getattr(b.calibration, key) == from_env and b.calibration.sources[key] == "env"
    b = load_body()                                     # ... and over nominal
    assert getattr(b.calibration, key) == from_env


@pytest.mark.parametrize("env", ["LIDAR_YAW_DEG", "TRACK_SCRUB"])
def test_an_empty_yaw_or_scrub_is_unset(env, bodies, monkeypatch):
    """3.76 N1, kept: "" falls through to the file."""
    bodies("unit-x", lidar_yaw_deg=-88.5, track_scrub=1.3)
    monkeypatch.setenv(env, "")
    b = load_body(unit="unit-x")
    assert b.calibration.sources == {"lidar_yaw_deg": "calibration", "track_scrub": "calibration",
                                     "lidar_self_box_cm": "nominal"}


def test_an_empty_self_box_switches_the_files_box_off(bodies, monkeypatch):
    """3.218's review, kept: "" switches a box off -- now the unit file's."""
    bodies("unit-x", lidar_self_box_cm=ROVER_BOX)
    assert load_body(unit="unit-x").calibration.lidar_self_box_cm == tuple(ROVER_BOX)
    monkeypatch.setenv("ROBOT_LIDAR_SELF_BOX_CM", "")
    b = load_body(unit="unit-x")
    assert b.calibration.lidar_self_box_cm is None and b.calibration.sources["lidar_self_box_cm"] == "env"


def test_the_shipped_unit_file_starts_with_todays_values_placeholders_kept():
    text = body.calibration_path("rover-1").read_text()
    assert text.count("[PLACEHOLDER]") == 3
    b = load_body(unit="rover-1")
    assert (b.calibration.lidar_yaw_deg, b.calibration.track_scrub,
            b.calibration.lidar_self_box_cm) == (-90.0, 1.0, None)


def test_a_unit_file_is_checked(bodies):
    bodies("unit-x", lidar_yaw_deg=-90.0, wheel_radius_m=0.05)
    with pytest.raises(BodyError, match="unknown calibration keys"):
        load_body(unit="unit-x")
    path = bodies("unit-y")
    path.write_text(yaml.safe_dump({"unit": "someone-else"}))
    with pytest.raises(BodyError, match="someone-else"):
        load_body(unit="unit-y")
    bodies("unit-z", track_scrub=0)
    with pytest.raises(BodyError, match="track_scrub"):
        load_body(unit="unit-z")


def test_picar_unit_wins_over_hardware_unit(monkeypatch):
    assert body.unit_from({"unit": "rover-1"}) == "rover-1"
    monkeypatch.setenv("PICAR_UNIT", "rover-2")
    assert body.unit_from({"unit": "rover-1"}) == "rover-2"
    monkeypatch.setenv("PICAR_UNIT", "")                 # "" is unset
    assert body.unit_from({"unit": "rover-1"}) == "rover-1"
    assert body.unit_from({}) is None and body.unit_from(None) is None


# ---- at the consumers: the factory, the lidar driver, the robot server ----

class _SpyHardware:
    def __init__(self, port, sensors=None, track_scrub=1.0, body=None, lidar=None, **kw):
        self.port, self.track_scrub, self.body, self.lidar = port, track_scrub, body, lidar

    def describe(self):
        return self.body


class _SpyLidar:
    def __init__(self, port, yaw_deg=None, **kw):
        self.port, self.yaw_deg = port, yaw_deg


@pytest.fixture
def real_board(monkeypatch):
    from robot import hardware_robot, lidar_ld19
    monkeypatch.setattr(hardware_robot, "HardwareRobot", _SpyHardware)
    monkeypatch.setattr(lidar_ld19, "Ld19Lidar", _SpyLidar)
    for k in ("SIM_MOTOR_BOARD", "ROBOT_CAMERA", "ROBOT_DEPTH", "ROBOT_COMMAND_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ROBOT_MODE", "hardware")
    monkeypatch.setenv("ROBOT_SERIAL", "/dev/picar-board")
    monkeypatch.setenv("ROBOT_LIDAR", "/dev/picar-lidar")

    def build():
        from robot.factory import get_robot
        return get_robot()
    return build


def test_a_real_board_runs_on_its_units_file_under_the_env(bodies, real_board, monkeypatch):
    bodies("unit-x", lidar_yaw_deg=-88.5, track_scrub=1.3, lidar_self_box_cm=ROVER_BOX)
    monkeypatch.setenv("PICAR_UNIT", "unit-x")
    bot = real_board()
    assert bot.lidar.yaw_deg == -88.5 and bot.track_scrub == 1.3
    assert bot.describe().calibration.lidar_self_box_cm == tuple(ROVER_BOX)
    assert bot.describe().calibration.unit == "unit-x"
    monkeypatch.setenv("LIDAR_YAW_DEG", "-91")
    monkeypatch.setenv("TRACK_SCRUB", "1.45")
    monkeypatch.setenv("ROBOT_LIDAR_SELF_BOX_CM", "")
    bot = real_board()
    assert bot.lidar.yaw_deg == -91.0 and bot.track_scrub == 1.45
    assert bot.describe().calibration.lidar_self_box_cm is None


def test_a_real_board_with_no_file_for_its_unit_refuses_naming_the_path(real_board, monkeypatch):
    monkeypatch.setenv("PICAR_UNIT", "no-such-rover")
    with pytest.raises(FileNotFoundError) as e:
        real_board()
    assert str(body.calibration_path("no-such-rover")) in str(e.value)


def test_a_real_board_with_no_unit_named_refuses(real_board, monkeypatch, tmp_path):
    cfg = yaml.safe_load((body.ROOT / "config/robot.yaml").read_text())
    del cfg["hardware"]["unit"]
    path = tmp_path / "robot.yaml"
    path.write_text(yaml.safe_dump(cfg))
    from robot.factory import get_robot
    with pytest.raises(ValueError, match="PICAR_UNIT or hardware.unit"):
        get_robot(str(path))


def test_the_shipped_config_names_a_unit_with_a_file():
    cfg = yaml.safe_load((body.ROOT / "config/robot.yaml").read_text())
    assert body.calibration_path(cfg["hardware"]["unit"]).is_file()


@pytest.mark.parametrize("mode", ["sim", "teleop"])
def test_the_simulator_and_teleop_never_read_a_unit_file(mode, monkeypatch):
    """Criterion e: sim and teleop use the nominal values -- even with a unit
    named whose file does not exist."""
    from robot.factory import get_robot
    monkeypatch.setenv("ROBOT_MODE", mode)
    monkeypatch.setenv("PICAR_UNIT", "no-such-rover")
    bot = get_robot()
    assert bot.describe() == nominal()


def test_the_fake_board_runs_on_nominal_values_and_no_scrub(monkeypatch):
    """The fake board is the simulator: no unit file, and track scrub 1.0
    whatever TRACK_SCRUB says (3.35) -- in what it turns with and in what it
    describes. The other env overrides still win."""
    from robot.factory import fake_board_body
    monkeypatch.setenv("PICAR_UNIT", "no-such-rover")
    monkeypatch.setenv("TRACK_SCRUB", "1.45")
    monkeypatch.setenv("LIDAR_YAW_DEG", "-91")
    b = fake_board_body()
    assert b.calibration.track_scrub == 1.0 and b.calibration.unit is None
    assert b.calibration.lidar_yaw_deg == -91.0


def test_hardware_robot_refuses_a_description_with_another_scrub():
    from dataclasses import replace
    from robot.hardware_robot import HardwareRobot
    b = nominal()
    other = replace(b, calibration=replace(b.calibration, track_scrub=1.3))
    with pytest.raises(ValueError, match="disagrees"):
        HardwareRobot("/dev/null-not-opened", track_scrub=1.0, body=other)


def _server(tmp_path, monkeypatch, robot):
    from fastapi.testclient import TestClient
    import robot.server as server
    cfg = yaml.safe_load((body.ROOT / "config/robot.yaml").read_text())
    cfg["mode"] = "sim"
    path = tmp_path / "robot.yaml"
    path.write_text(yaml.safe_dump(cfg))
    for k in ("ROBOT_MODE", "APP_SHARED_SECRET"):
        monkeypatch.delenv(k, raising=False)
    if robot is not None:
        monkeypatch.setattr(server, "get_robot", lambda cfg: robot)
    return TestClient(server.create_app(str(path)))


def test_the_robot_server_takes_its_self_box_from_the_bodys_description(tmp_path, monkeypatch):
    """The server's safety layer and GET /body are the body's description:
    a unit-calibrated box (as HardwareRobot would carry it) reaches /health
    and /body."""
    from dataclasses import replace
    from sim.maps import build_world
    from sim.mock_robot import MockRobot

    b = nominal()
    calibrated = replace(b, calibration=replace(b.calibration, unit="unit-x",
                                                lidar_self_box_cm=tuple(ROVER_BOX)))

    class Calibrated(MockRobot):
        def describe(self):
            return calibrated

    with _server(tmp_path, monkeypatch, Calibrated(build_world("starter_house"))) as client:
        assert client.get("/health").json()["lidar_self_box_cm"] == ROVER_BOX
        served = client.get("/body").json()
        assert BodyDescription.from_dict(served) == calibrated
        assert served["calibration"]["unit"] == "unit-x"


def test_get_body_serves_the_sim_rover_and_remote_robot_reads_it(tmp_path, monkeypatch):
    from control.remote_robot import RemoteRobot
    with _server(tmp_path, monkeypatch, None) as client:
        served = client.get("/body").json()
        assert BodyDescription.from_dict(served) == load_body()
        bot = RemoteRobot("http://testserver", client=client)
        assert bot.describe() == load_body()


def test_remote_robot_never_guesses_a_description():
    """A failed read raises and is asked again; a good one is kept."""
    from control.remote_robot import RemoteRobot, RobotTransportError
    bot = RemoteRobot("http://robot.test")
    calls = []

    def fail(method, path, json=None):
        calls.append(path)
        raise RobotTransportError("GET /body -> HTTP 404")
    bot._request = fail
    for _ in range(2):
        with pytest.raises(RobotTransportError):
            bot.describe()
    bot._request = lambda m, p, json=None: calls.append(p) or nominal().to_dict()
    assert bot.describe() == nominal() and bot.describe() == nominal()
    assert calls == ["/body"] * 3
    bot.close()


# ---- the config: the moved keys are refused by name ----

@pytest.mark.parametrize("block, key", [("hardware", "track_scrub"), ("safety", "lidar_self_box_cm")])
def test_a_moved_key_is_refused_naming_the_calibration_file(block, key, tmp_path):
    from config import schema
    cfg = yaml.safe_load((body.ROOT / "config/robot.yaml").read_text())
    cfg.setdefault(block, {})[key] = 1.0
    path = tmp_path / "robot.yaml"
    path.write_text(yaml.safe_dump(cfg))
    with pytest.raises(schema.ConfigError, match=r"bodies/rover/calibration/<unit>\.yaml"):
        schema.load(str(path))


# ---- review fixes (3.277) ----

@pytest.mark.parametrize("mode", ["sim", "teleop"])
def test_a_simulated_chassis_never_describes_an_env_scrub(mode, monkeypatch):
    """TRACK_SCRUB is for the car (and the ROS container): the sim does not
    scrub, so a sim or teleop body describes the nominal scrub, as the fake
    board does."""
    from robot.factory import get_robot
    monkeypatch.setenv("ROBOT_MODE", mode)
    monkeypatch.setenv("TRACK_SCRUB", "1.45")
    monkeypatch.setenv("LIDAR_YAW_DEG", "-91")
    cal = get_robot().describe().calibration
    assert cal.track_scrub == 1.0 and cal.sources["track_scrub"] == "nominal"
    assert cal.lidar_yaw_deg == -91.0                     # the other overrides still win


@pytest.mark.parametrize("env, raw", [("TRACK_SCRUB", "0"), ("TRACK_SCRUB", "-1"),
                                      ("TRACK_SCRUB", "inf"), ("TRACK_SCRUB", "abc"),
                                      ("LIDAR_YAW_DEG", "nan"), ("LIDAR_YAW_DEG", "abc")])
def test_an_env_override_is_held_to_the_files_checks(env, raw, monkeypatch):
    monkeypatch.setenv(env, raw)
    with pytest.raises(BodyError, match=env):
        load_body()


@pytest.mark.parametrize("unit", ["../../other/x", "a/b", "..", ".hidden", ""])
def test_a_unit_is_a_plain_name_never_a_path(unit):
    with pytest.raises(BodyError, match="plain name"):
        load_body(unit=unit)


def test_the_lidar_yaw_is_one_number_in_body_yaml():
    data = yaml.safe_load((body.ROOT / "bodies/rover/body.yaml").read_text())
    assert "lidar_yaw_deg" not in data["calibration"]
    assert nominal().calibration.lidar_yaw_deg == nominal().lidar.yaw_deg == -90.0


def test_a_hardware_robot_built_without_a_description_describes_what_it_runs():
    from robot.hardware_robot import HardwareRobot
    from sim.fake_esp32 import FakeEsp32
    from sim.maps import build_world
    from sim.mock_robot import MockRobot

    board = FakeEsp32(MockRobot(build_world("starter_house")))
    bot = HardwareRobot(board.path, track_scrub=1.3)
    try:
        cal = bot.describe().calibration
        assert cal.track_scrub == 1.3 and cal.sources["track_scrub"] == "constructor"
    finally:
        bot.close()
        board.close()


@pytest.mark.parametrize("key", ["lidar_yaw_deg", "track_scrub"])
def test_an_empty_yaw_or_scrub_line_in_a_unit_file_is_refused(key, bodies):
    bodies("unit-x", **{key: None})
    with pytest.raises(BodyError, match=key):
        load_body(unit="unit-x")


def test_an_empty_self_box_variable_keeps_the_server_from_asking_the_body(tmp_path, monkeypatch):
    """ROBOT_LIDAR_SELF_BOX_CM="" is "no box", so the controller must not
    fall back to the body's own `lidar_self_box_cm()`."""
    from sim.maps import build_world
    from sim.mock_robot import MockRobot

    class Boxed(MockRobot):
        def lidar_self_box_cm(self):
            return list(ROVER_BOX)

    with _server(tmp_path, monkeypatch, Boxed(build_world("starter_house"))) as client:
        assert client.get("/health").json()["lidar_self_box_cm"] == ROVER_BOX
    monkeypatch.setenv("ROBOT_LIDAR_SELF_BOX_CM", "")
    with _server(tmp_path, monkeypatch, Boxed(build_world("starter_house"))) as client:
        assert client.get("/health").json()["lidar_self_box_cm"] is None


def test_y8_the_cone_and_corridor_answers_are_dev_s():
    """3.278 criterion c: path_zone_indices() over 210 cases and the corridor
    rule over 2,080 points, with the body passed as Y8 passes it, give the
    digest measured on dev 1769fcf6 before Y8 (evaluations/body-y8-3278)."""
    import hashlib
    from robot import safety
    g = safety.Geometry(nominal())
    out = []
    for rows, cols in ((1, 8), (8, 8), (4, 16), (1, 64), (1, 360)):
        for fov in (None, 45.0, 60.0, 73.0, 120.0, 360.0):
            for pan in (None, -40.0, -15.0, 0.0, 7.5, 20.0, 90.0):
                out.append(safety.path_zone_indices(rows, cols, fov, pan, g.path_half_angle_deg))
    pts = [safety._corridor_room(-10.0 + i * 1.3, j * 0.9, g) for i in range(52) for j in range(40)]
    digest = hashlib.sha256(json.dumps([out, pts], sort_keys=True, default=repr).encode()).hexdigest()
    assert digest == "28fd425dc56dbf28f615857a7112a01a63a6e4b2dcb57a7dc048ffeb4eedfe22"
