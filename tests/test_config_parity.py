# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Y3 (3.273) criterion a: the yaml `brain:` block against
control/brain_config.DEFAULTS, and the other values written in two places.

D-6 (the user, 2026-12-01): the yaml `brain:` block stays FULL, pinned equal
to DEFAULTS; a deliberate difference is listed by name in DIVERGENCES with
its reason, and the test fails on one that is not listed (or listed and no
longer different).
"""

import math
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent

# The deliberate yaml/default differences, each with its reason.
DIVERGENCES = {
    "tick_interval_s": (
        "0.25 in the yaml (what runs: every stack loads the shipped yaml) paces a simulated "
        "mission so the twin can show it, MockRobot._settle() being a no-op; 0.0 in code so "
        "the suite's own configs are not slowed by a display concern (3.273)."),
}


def _yaml_brain():
    return yaml.safe_load((ROOT / "config" / "robot.yaml").read_text())["brain"]


def _same(a, b) -> bool:
    """Equal as config values: numbers by value (int 1200 == float 1200.0),
    a bool never a number, containers element by element."""
    def num(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if num(a) and num(b):
        return a == b or (math.isnan(a) and math.isnan(b))
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


def test_a_the_yaml_brain_block_is_full():
    from control.brain_config import DEFAULTS
    brain = _yaml_brain()
    assert sorted(set(DEFAULTS) - set(brain)) == [], "D-6: every DEFAULTS key is in the yaml"
    assert sorted(set(brain) - set(DEFAULTS)) == []


def test_a_every_divergence_is_listed_with_its_reason():
    from control.brain_config import DEFAULTS
    brain = _yaml_brain()
    differ = sorted(k for k in DEFAULTS if k in brain and not _same(brain[k], DEFAULTS[k]))
    unexplained = [f"{k}: yaml {brain[k]!r}, code {DEFAULTS[k]!r}"
                   for k in differ if k not in DIVERGENCES]
    assert unexplained == [], unexplained
    stale = [k for k in DIVERGENCES if k not in differ]
    assert stale == [], f"listed but no longer different: {stale}"
    assert all(len(reason) > 40 for reason in DIVERGENCES.values())


def test_a_tick_interval_runs_at_the_yamls_value():
    """What runs is the yaml's: load_brain_config() with no path reads it."""
    from control.brain_config import DEFAULTS, load_brain_config
    assert load_brain_config()["tick_interval_s"] == 0.25
    assert DEFAULTS["tick_interval_s"] == 0.0


@pytest.mark.parametrize("a, b, same", [
    (1200, 1200.0, True), (0, 0.0, True), (True, 1, False), (["a"], ["a"], True),
    ("", None, False), ({"x": 1}, {"x": 1.0}, True),
])
def test_a_values_compare_as_config(a, b, same):
    assert _same(a, b) is same


# --- the pairs written in two files (each pinned, values unchanged) --------------
def test_pair_brain_tick_timeout_default():
    """Y2's item 1, kept as two definitions: one would make control/ import
    config/ (a package cycle with config -> control, and config/ in the walks
    Lambda's package). Also pinned, from the robot side, by
    tests/test_config_schema.py (Y2's criterion d)."""
    from config import schema
    from control.brain_config import DEFAULTS
    assert schema.BRAIN_TICK_TIMEOUT_S == DEFAULTS["tick_timeout_s"]
    assert _yaml_brain()["tick_timeout_s"] == DEFAULTS["tick_timeout_s"]


def test_pair_move_m_in_both_drivers():
    """A verb's quantum is the same in direct mode and through ROS: both read
    the body description's `verbs.step_m` (Y8, 3.278: no copy in either)."""
    import robot.hardware_robot as hw
    import robot.ros_drive as rd
    from robot.body import nominal
    assert not hasattr(hw, "MOVE_M") and not hasattr(rd, "MOVE_M")
    assert nominal().verbs.step_m == 0.30
    assert hw.MOVES_PER_SECOND_AT_FULL_SPEED == rd.MOVES_PER_SECOND_AT_FULL_SPEED == 2.0


def _app_js_number(name: str) -> float:
    text = (ROOT / "web-twin" / "app.js").read_text()
    found = re.findall(rf"\bconst {name} = ([0-9.]+);", text)
    assert len(found) == 1, f"{name} defined {len(found)} times in app.js"
    return float(found[0])


def test_pair_the_dpad_hold_speeds_are_the_verbs():
    """web-twin/app.js drives a held D-pad press at a verb's own speeds:
    FORWARD at speed 50 and a turn at ros_drive's pivot rate."""
    import robot.ros_drive as rd
    from robot.body import nominal
    straight = 50 / 100.0 * rd.MOVES_PER_SECOND_AT_FULL_SPEED * nominal().verbs.step_m
    assert _app_js_number("HOLD_STRAIGHT_M_S") == pytest.approx(straight, abs=1e-12)
    assert _app_js_number("HOLD_TURN_RAD_S") == rd.TURN_RATE_RAD_S


# --- Y2's item 4: the brain's server.allowed_origins edge cases ---------------------
def _write(tmp_path, server):
    path = tmp_path / "robot.yaml"
    path.write_text(yaml.safe_dump({"server": server}))
    return path


@pytest.mark.parametrize("server", [["*"], "*", 5])
def test_y2_4_a_non_mapping_server_block_is_a_value_error(server, tmp_path):
    from control.brain_config import load_allowed_origins
    with pytest.raises(ValueError, match="server"):
        load_allowed_origins(_write(tmp_path, server))


@pytest.mark.parametrize("origin", [" https://a.example", "https://a.example ",
                                    "\thttps://a.example"])
def test_y2_4_an_origin_with_whitespace_is_refused_by_both_servers(origin, tmp_path):
    from config import schema
    from control.brain_config import load_allowed_origins
    path = _write(tmp_path, {"allowed_origins": ["https://b.example", origin]})
    with pytest.raises(ValueError, match="allowed_origins"):
        load_allowed_origins(path)
    with pytest.raises(schema.ConfigError, match="allowed_origins"):
        schema.load(path)


@pytest.mark.parametrize("origins", [["*"], ["https://a.example", "http://127.0.0.1:8000"]])
def test_y2_4_both_servers_accept_the_same(origins, tmp_path):
    from config import schema
    from control.brain_config import load_allowed_origins
    path = _write(tmp_path, {"allowed_origins": origins})
    assert load_allowed_origins(path) == origins
    assert list(schema.load(path).server.allowed_origins) == origins


def test_y2_4_no_stale_allowed_origins_comment():
    """Nothing reads ALLOWED_ORIGINS; the comment that said it overrides the
    robot server's config is gone."""
    assert "ALLOWED_ORIGINS" not in (ROOT / "control" / "brain_config.py").read_text()


@pytest.mark.parametrize("text", ["- server\n", "just a string\n"])
def test_y2_4_a_non_mapping_file_is_a_value_error(text, tmp_path):
    """Review (3.273): a file whose top level is not a mapping."""
    from control.brain_config import load_allowed_origins
    path = tmp_path / "robot.yaml"
    path.write_text(text)
    with pytest.raises(ValueError, match="mapping"):
        load_allowed_origins(path)


# --- 3.267 item 3: one reader of server.allowed_origins, one path rule ---------------
def _shipped_with(tmp_path, origins):
    data = yaml.safe_load((ROOT / "config" / "robot.yaml").read_text())
    data["server"] = {**(data.get("server") or {}), "allowed_origins": origins}
    path = tmp_path / "robot.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


@pytest.mark.parametrize("origins", [[], "*", [1], [" https://a.example"], None, [""]])
def test_3267_3_a_malformed_list_fails_both_start_ups_with_the_same_error(origins, tmp_path):
    """Both create_app()s refuse it, with the same exception type and text:
    one parser (config/schema.allowed_origins), not two that agree."""
    from config import schema
    from control import brain_server
    from robot import server

    path = _shipped_with(tmp_path, origins)
    with pytest.raises(schema.ConfigError) as robot_err:
        server.create_app(str(path))
    with pytest.raises(schema.ConfigError) as brain_err:
        brain_server.create_app(str(path))
    assert str(robot_err.value) == str(brain_err.value)
    assert "server.allowed_origins" in str(brain_err.value)


def test_3267_3_the_brain_parses_the_list_with_the_schemas_parser(monkeypatch, tmp_path):
    """The brain's reader IS the schema's: replacing the schema's parser
    replaces the brain's answer."""
    from config import schema
    from control.brain_config import load_allowed_origins

    path = _shipped_with(tmp_path, ["https://a.example"])
    monkeypatch.setattr(schema, "allowed_origins", lambda data, path=None: ["sentinel"])
    assert load_allowed_origins(path) == ["sentinel"]


_PREFLIGHT = """
import sys
from fastapi.testclient import TestClient
import importlib
app = importlib.import_module(sys.argv[1]).app
c = TestClient(app)
for origin in sys.argv[2:]:
    r = c.options("/health", headers={"Origin": origin, "Access-Control-Request-Method": "GET"})
    print(origin, r.headers.get("access-control-allow-origin"))
"""


def _module_app(module, env_path, *origins):
    import os
    import subprocess
    import sys
    env = {k: v for k, v in os.environ.items()
           if k not in ("APP_SHARED_SECRET", "ROBOT_CONFIG_PATH", "UVICORN_HOST")}
    if env_path is not None:
        env["ROBOT_CONFIG_PATH"] = env_path
    return subprocess.run([sys.executable, "-c", _PREFLIGHT, module, *origins], cwd=ROOT,
                          env=env, capture_output=True, text=True, timeout=120)


@pytest.mark.parametrize("module", ["robot.server", "control.brain_server"])
def test_3267_3_both_module_apps_take_robot_config_path(module, tmp_path):
    """The rule, the same on both sides: the module-level app loads
    ROBOT_CONFIG_PATH when it is set and non-empty, else the shipped yaml."""
    path = _shipped_with(tmp_path, ["https://only.example"])
    ran = _module_app(module, str(path), "https://only.example", "https://evil.example")
    assert ran.returncode == 0, ran.stderr[-2000:]
    assert "https://only.example https://only.example" in ran.stdout
    assert "https://evil.example None" in ran.stdout
    # "" is unset: the shipped ["*"] answers any origin.
    ran = _module_app(module, "", "https://evil.example")
    assert ran.returncode == 0, ran.stderr[-2000:]
    assert "https://evil.example None" not in ran.stdout


def test_3267_3_a_malformed_list_stops_both_module_apps_alike(tmp_path):
    path = _shipped_with(tmp_path, "*")
    errs = []
    for module in ("robot.server", "control.brain_server"):
        ran = _module_app(module, str(path))
        assert ran.returncode != 0
        errs.append([ln for ln in ran.stderr.splitlines() if "ConfigError" in ln][-1])
    assert errs[0] == errs[1] and "server.allowed_origins" in errs[0]


@pytest.mark.parametrize("text", ["- a\n- b\n", "just a string\n"])
def test_3267_3_a_non_mapping_file_fails_both_start_ups_alike(text, tmp_path):
    """Review: the brain reads the origins first, so a file that is not a
    mapping is the robot server's ConfigError, not an AttributeError."""
    from config import schema
    from control import brain_server
    from robot import server

    path = tmp_path / "robot.yaml"
    path.write_text(text)
    with pytest.raises(schema.ConfigError) as robot_err:
        server.create_app(str(path))
    with pytest.raises(schema.ConfigError) as brain_err:
        brain_server.create_app(str(path))
    assert str(robot_err.value) == str(brain_err.value)


def test_3267_3_the_robot_server_parses_server_with_the_same_function(monkeypatch):
    """Review: from_dict() builds `server` through the one helper
    allowed_origins() uses, so a check added there binds both servers."""
    from config import schema

    calls = []
    real = schema._server
    monkeypatch.setattr(schema, "_server", lambda d, w: calls.append(w) or real(d, w))
    schema.from_dict({"server": {"allowed_origins": ["*"]}})
    schema.allowed_origins({"server": {"allowed_origins": ["*"]}})
    assert len(calls) == 2


def test_3267_3_a_robot_only_file_warns_the_brain(tmp_path, caplog):
    """Review: ROBOT_CONFIG_PATH at a file with no brain: block runs every
    brain key at its default; the brain says so."""
    import logging
    from control import brain_server

    path = tmp_path / "robot.yaml"
    path.write_text("mode: sim\n")
    with caplog.at_level(logging.WARNING, logger="brain_server"):
        brain_server.create_app(str(path))
    assert any("no brain: block" in r.getMessage() for r in caplog.records)
