# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Y2 (PLAN-body-agnostic.md; PLAN-ros-alignment.md 3.269): one strict, typed
loader for config/robot.yaml, `config/schema.py`.

Criteria, from the section file:
  a. a misspelled key in each block, and at top level, raises at start,
     naming the key;
  b. `min_distance_cm` outside [5, 100] and `watchdog_timeout_s` outside
     (0, 5] raise;
  c. the shipped robot.yaml loads unchanged;
  d. robot/server.py's duplicate fallbacks are gone (a grep returns 0).
"""

import copy
import math
import re

import pytest
import yaml

from config import schema
from tests.conftest import REPO_ROOT

SHIPPED = REPO_ROOT / "config" / "robot.yaml"


def _shipped() -> dict:
    return yaml.safe_load(SHIPPED.read_text())


def _write(tmp_path, data) -> str:
    path = tmp_path / "robot.yaml"
    path.write_text(yaml.safe_dump(data))
    return str(path)


# --- a. a misspelled key, every block -------------------------------------------
# One misspelling per block the plan names, each a real key with one letter off.
MISSPELLED = {
    "safety": ("safety", "min_distanse_cm"),
    "sim": ("sim", "realtme"),
    "hardware": ("hardware", "track_scrubb"),
    "battery": ("battery", "low_vv"),
    "server": ("server", "allowed_origin"),
    "drive": ("drive", "brige_url"),
    "world": ("world", "mdoe"),
    "teleop": ("teleop", "stall_timout_s"),
    "top level": (None, "sim_mapp"),
}


@pytest.mark.parametrize("label", list(MISSPELLED))
def test_a_a_misspelled_key_raises_naming_it(label, tmp_path):
    block, key = MISSPELLED[label]
    data = _shipped()
    if block is None:
        data[key] = "starter_house"
        dotted = key
    else:
        data.setdefault(block, {})
        data[block] = dict(data[block] or {}, **{key: 1})
        dotted = f"{block}.{key}"
    with pytest.raises(schema.ConfigError, match=re.escape(f"'{dotted}'")):
        schema.load(_write(tmp_path, data))


@pytest.mark.parametrize("label", list(MISSPELLED))
def test_a_the_robot_server_refuses_to_start_on_it(label, tmp_path):
    """"At start": create_app() is what `uvicorn robot.server:app` runs."""
    from robot.server import create_app

    block, key = MISSPELLED[label]
    data = _shipped()
    if block is None:
        data[key] = "starter_house"
    else:
        data[block] = dict(data.get(block) or {}, **{key: 1})
    with pytest.raises(ValueError, match=re.escape(key)):
        create_app(_write(tmp_path, data))


def test_a_a_nested_misspelling_names_its_full_path(tmp_path):
    data = _shipped()
    data["sim"]["sensor_noise"]["stdev_cm"] = 3.0
    with pytest.raises(schema.ConfigError, match=re.escape("'sim.sensor_noise.stdev_cm'")):
        schema.load(_write(tmp_path, data))
    data = _shipped()
    data["hardware"]["depth_mount"] = {"hieght_cm": 14.0}
    with pytest.raises(schema.ConfigError, match=re.escape("'hardware.depth_mount.hieght_cm'")):
        schema.load(_write(tmp_path, data))


def test_a_the_drop_guard_cannot_be_switched_off_from_yaml(tmp_path):
    """Amendment 8 (3.222): ROBOT_DEPTH_DROP is env only. A yaml key for it
    used to be ignored; now it is refused by name."""
    data = _shipped()
    data["hardware"]["depth_drop"] = "off"
    with pytest.raises(schema.ConfigError, match="'hardware.depth_drop'"):
        schema.load(_write(tmp_path, data))


@pytest.mark.parametrize("dotted,value", [
    ("safety.min_distance_cm", "20"), ("safety.watchdog_timeout_s", True),
    ("safety.sensor_to_bumper_cm", float("nan")), ("drive.mode", 3),
    ("drive.bridge_url", ""), ("world.bridge_url", "  "), ("server.allowed_origins", "*"),
    ("sim.realtime", "yes"), ("battery.reserve_speed", [30]), ("teleop.stall_timeout_s", "15"),
    ("mode", 1), ("brain.tick_timeout_s", 0),
])
def test_a_a_value_of_the_wrong_type_raises_naming_it(dotted, value, tmp_path):
    data = _shipped()
    *blocks, key = dotted.split(".")
    target = data
    for b in blocks:
        target = target.setdefault(b, {})
    target[key] = value
    with pytest.raises(schema.ConfigError, match=re.escape(dotted)):
        schema.load(_write(tmp_path, data))


def test_a_the_top_level_and_blocks_must_be_mappings(tmp_path):
    with pytest.raises(schema.ConfigError, match="top level"):
        schema.from_dict(["mode", "sim"])
    with pytest.raises(schema.ConfigError, match="`safety`"):
        schema.from_dict({"safety": 20})


# --- b. the safety bounds -------------------------------------------------------
@pytest.mark.parametrize("value,ok", [
    (4.999, False), (5, True), (20, True), (100, True), (100.001, False), (0, False),
    (-20, False), (float("inf"), False),
])
def test_b_min_distance_cm_is_in_5_to_100(value, ok):
    data = {"safety": {"min_distance_cm": value}}
    if ok:
        assert schema.from_dict(data).safety.min_distance_cm == value
    else:
        with pytest.raises(schema.ConfigError, match="safety.min_distance_cm"):
            schema.from_dict(data)


@pytest.mark.parametrize("value,ok", [
    (0, False), (-1, False), (0.001, True), (1.0, True), (5, True), (5.001, False),
    (60, False), (float("nan"), False),
])
def test_b_watchdog_timeout_s_is_in_0_to_5(value, ok):
    data = {"safety": {"watchdog_timeout_s": value}}
    if ok:
        assert schema.from_dict(data).safety.watchdog_timeout_s == value
    else:
        with pytest.raises(schema.ConfigError, match="safety.watchdog_timeout_s"):
            schema.from_dict(data)


def test_b_the_bounds_are_the_ones_written_in_the_section_file():
    text = (REPO_ROOT / "docs/plans/ros-alignment/3.269-y2-config-schema.md").read_text()
    assert "**[5, 100]**" in text and "**(0, 5]**" in text
    assert schema.MIN_DISTANCE_CM_BOUNDS == (5.0, 100.0)
    assert schema.WATCHDOG_TIMEOUT_S_BOUNDS == (0.0, 5.0)


@pytest.mark.parametrize("value,ok", [
    (-10, False), (-10.0, False), (-0.1, False), (0, True), (0.0, True), (8.65, True)])
def test_3442_sensor_to_bumper_cm_is_not_under_zero(value, ok):
    """3.442 bar 4: a negative one adds room to a safety reading."""
    data = {"safety": {"sensor_to_bumper_cm": value}}
    if ok:
        assert schema.from_dict(data).safety.sensor_to_bumper_cm == value
    else:
        with pytest.raises(schema.ConfigError, match="`safety.sensor_to_bumper_cm` must be 0 cm or more"):
            schema.from_dict(data)


def test_3442_an_old_config_loads_the_same(tmp_path):
    """3.442 bar 5: a file with the key at 0.0 and one without it agree."""
    data = _shipped()
    assert data["safety"]["sensor_to_bumper_cm"] == 0.0
    with_key = schema.load(_write(tmp_path, data)).safety
    del data["safety"]["sensor_to_bumper_cm"]
    assert schema.load(_write(tmp_path, data)).safety == with_key == schema.load(SHIPPED).safety


def test_b_the_robot_server_refuses_an_out_of_range_watchdog(tmp_path):
    from robot.server import create_app

    data = _shipped()
    data["safety"]["watchdog_timeout_s"] = 60
    with pytest.raises(ValueError, match="watchdog_timeout_s"):
        create_app(_write(tmp_path, data))


# --- c. the shipped file -----------------------------------------------------------
def test_c_the_shipped_yaml_loads_unchanged():
    raw = _shipped()
    cfg = schema.load(SHIPPED)
    assert dict(cfg.raw) == raw                       # nothing added, dropped or coerced
    assert cfg.mode == raw["mode"]
    assert cfg.safety.min_distance_cm == raw["safety"]["min_distance_cm"]
    assert cfg.safety.watchdog_timeout_s == raw["safety"]["watchdog_timeout_s"]
    assert cfg.safety.sensor_to_bumper_cm == raw["safety"]["sensor_to_bumper_cm"]
    assert cfg.drive.mode == raw["drive"]["mode"]
    assert cfg.drive.bridge_url == raw["drive"]["bridge_url"]
    assert cfg.world.mode == raw["world"]["mode"]
    assert list(cfg.server.allowed_origins) == raw["server"]["allowed_origins"]
    assert cfg.brain_tick_timeout_s == raw["brain"]["tick_timeout_s"]


def test_c_the_shipped_yaml_passes_with_its_brain_block_delegated():
    from control.brain_config import load_brain_config

    cfg = schema.load(SHIPPED, brain=True)
    assert cfg.brain_validated
    assert dict(cfg.brain) == load_brain_config(SHIPPED)


def test_c_the_brain_block_keeps_its_own_validation(tmp_path):
    data = _shipped()
    data["brain"]["tick_timout_s"] = 30.0
    path = _write(tmp_path, data)
    schema.load(path)                                 # the robot side does not read it
    with pytest.raises(ValueError, match="tick_timout_s"):
        schema.load(path, brain=True)


def test_c_the_check_command(tmp_path, capsys):
    assert schema.main([str(SHIPPED)]) == 0
    data = _shipped()
    data["safety"]["min_distance_cm"] = 2
    assert schema.main([_write(tmp_path, data)]) == 1
    assert "safety.min_distance_cm" in capsys.readouterr().err


def test_c_a_minimal_file_takes_the_schema_defaults(tmp_path):
    cfg = schema.from_dict(yaml.safe_load("mode: teleop\n"))
    assert cfg.safety == schema.SafetyConfig()
    assert (cfg.drive.mode, cfg.world.mode, cfg.server.allowed_origins) == ("direct", "none", ("*",))
    assert schema.from_dict(None).mode == "sim"
    assert schema.from_dict({"sim": None, "safety": None}).safety.min_distance_cm == 20.0


# --- d. one definition --------------------------------------------------------------
def test_d_the_robot_servers_fallbacks_are_gone():
    """The plan's lines 553-556 at f570d6a: `.get(..., 1.0)`, `.get(..., 30.0)`,
    `.get(..., 20.0)` and `.get(..., 0.0)` off the config dict."""
    src = (REPO_ROOT / "robot" / "server.py").read_text()
    hits = re.findall(r'config\.get\("(?:safety|brain|server)"[^\n]*\.get\("[a-z_]+",', src)
    hits += re.findall(r'config\.get\("mode", "sim"\)', src)
    assert hits == []


def test_d_the_factories_have_no_fallbacks_of_their_own():
    for rel in ("robot/factory.py", "world/factory.py"):
        src = (REPO_ROOT / rel).read_text()
        assert '"http://127.0.0.1:8090"' not in src, rel
        assert '.get("mode", ' not in src, rel


def test_d_the_robot_side_tick_default_is_the_brains():
    """The one brain key the robot server reads keeps a second definition,
    pinned here, because the robot server may not import control/
    (tests/test_offline_mode.py criterion 1). Y3 (3.273) kept it two:
    tests/test_config_parity.py has the reason and pins the yaml's too."""
    from control.brain_config import DEFAULTS

    assert schema.BRAIN_TICK_TIMEOUT_S == DEFAULTS["tick_timeout_s"]
    assert schema.from_dict({}).brain_tick_timeout_s == DEFAULTS["tick_timeout_s"]


def test_d_the_typed_defaults_reproduce_the_old_fallbacks():
    """No behaviour change (the plan's non-goal): the schema's defaults are
    the numbers the deleted fallbacks used."""
    s = schema.SafetyConfig()
    assert (s.watchdog_timeout_s, s.min_distance_cm, s.sensor_to_bumper_cm) == (1.0, 20.0, 0.0)
    assert schema.DriveConfig() == schema.DriveConfig("direct", "http://127.0.0.1:8090")
    assert schema.WorldConfig().mode == "none"
    assert schema.ServerConfig().allowed_origins == ("*",)
    assert schema.RobotConfig(raw={}).mode == "sim"


def test_the_loaded_config_is_read_only():
    cfg = schema.load(SHIPPED)
    with pytest.raises(TypeError):
        cfg.raw["mode"] = "hardware"
    with pytest.raises(Exception):
        cfg.safety.min_distance_cm = 5        # frozen
    assert not math.isnan(cfg.safety.min_distance_cm)
    assert copy.deepcopy(dict(cfg.raw)) == _shipped()


# --- review (3.269): an empty value is not a silent default -------------------------
@pytest.mark.parametrize("dotted", [
    "safety.min_distance_cm", "safety.watchdog_timeout_s", "safety.sensor_to_bumper_cm",
    "brain.tick_timeout_s", "battery.low_v", "sim.odom_drift.left_scale",
    "sim.sensor_noise.min_range_cm", "teleop.stall_timeout_s", "hardware.track_scrub",
    "drive.bridge_url", "server.allowed_origins", "mode",
])
def test_review_a_key_left_empty_is_refused_by_name(dotted, tmp_path):
    data = _shipped()
    *blocks, key = dotted.split(".")
    target = data
    for b in blocks:
        target = target.setdefault(b, {}) or {}
    target[key] = None
    with pytest.raises(schema.ConfigError, match=re.escape(f"`{dotted}`")):
        schema.load(_write(tmp_path, data))


def test_review_keys_whose_consumer_reads_empty_as_unset_stay_allowed():
    # (safety.lidar_self_box_cm moved to a unit's calibration file in Y7;
    # hardware.unit, which replaced it in the yaml, reads None as unnamed.)
    cfg = schema.from_dict({"sim_map": None, "world": {"bridge_url": None},
                            "battery": {"poweroff_cmd": None, "shutdown_steps": None},
                            "hardware": {"serial_port": None, "gimbal": None, "unit": None,
                                         "depth_mount": {"height_cm": None}}})
    assert cfg.world.bridge_url is None and cfg.raw["hardware"]["unit"] is None


@pytest.mark.parametrize("block", ["sim", "teleop", "battery", "hardware", "safety", "world"])
def test_review_an_empty_block_starts_the_robot_server(block, tmp_path, monkeypatch):
    """`sim:` with nothing under it used to reach `None.get` in the factory."""
    from fastapi.testclient import TestClient

    from robot.server import create_app

    monkeypatch.delenv("ROBOT_MODE", raising=False)
    data = _shipped()
    data[block] = None
    cfg = schema.load(_write(tmp_path, data))
    assert cfg.raw[block] == {}
    with TestClient(create_app(_write(tmp_path, data))) as client:
        assert client.get("/health").status_code == 200


def test_review_a_whole_number_float_reserve_speed_is_accepted():
    """battery_settings() reads it through int(), as before."""
    assert schema.from_dict({"battery": {"reserve_speed": 30.0}}).raw["battery"]["reserve_speed"] == 30.0


def test_review_config_is_a_regular_package():
    import config

    assert config.__file__ is not None and config.__file__.endswith("__init__.py")


@pytest.mark.parametrize("origins", [[], [""], ["  "], "*", [1], None])
def test_allowed_origins_are_refused_as_the_brain_refuses_them(origins, tmp_path):
    """Y19 (3.267): both servers read `server.allowed_origins`; both refuse the
    same values (the accepting half is the test below)."""
    from control.brain_config import load_allowed_origins

    data = _shipped()
    data["server"]["allowed_origins"] = origins
    path = _write(tmp_path, data)
    with pytest.raises(schema.ConfigError, match="server.allowed_origins"):
        schema.load(path)
    with pytest.raises(ValueError):
        load_allowed_origins(path)


@pytest.mark.parametrize("server", [{"allowed_origins": ["*"]},
                                    {"allowed_origins": ["http://a", "https://b.example"]},
                                    None, {}])
def test_allowed_origins_are_accepted_as_the_brain_accepts_them(server, tmp_path):
    from control.brain_config import load_allowed_origins

    data = _shipped()
    data["server"] = server
    path = _write(tmp_path, data)
    assert list(schema.load(path).server.allowed_origins) == load_allowed_origins(path)


def test_a_tuple_of_origins_is_refused_as_the_brain_refuses_it():
    """A yaml never parses to a tuple, but a dict handed to from_dict can: the
    brain's check is `isinstance(origins, list)`, so is the schema's."""
    with pytest.raises(schema.ConfigError, match="server.allowed_origins"):
        schema.from_dict({"server": {"allowed_origins": ("*",)}})
