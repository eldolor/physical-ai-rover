# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
Config and backend-selection edge cases.

Small, unglamorous branches that nothing else reached: the environment
overrides the brain reads at startup (they are how the ECS deployment is
configured at all -- config/robot.yaml in the image is the same for every
task), the rejection of an unknown config key, and robot/factory.py's
refusal to pretend it can build a backend it does not have.

The factory ones matter more than their size suggests: `mode: hardware` is
the setting the whole project is aiming at, and until robot/hardware_robot.py
exists the only correct behaviour is a clear refusal rather than a confusing
ImportError on hardware day.
"""

import pytest

from control.brain_config import load_brain_config


def write(tmp_path, body="brain:\n  stuck_after: 5\n"):
    p = tmp_path / "robot.yaml"
    p.write_text(body)
    return str(p)


def test_an_unknown_key_in_the_brain_block_is_refused(tmp_path):
    """A typo in config must not silently do nothing -- these keys are the
    only difference between brain-on-Pi and brain-on-Fargate."""
    path = write(tmp_path, "brain:\n  robot_urls: http://oops\n")
    with pytest.raises(ValueError) as e:
        load_brain_config(path)
    assert "robot_urls" in str(e.value)


@pytest.mark.parametrize("env,key,value,expected", [
    ("ROBOT_URL", "robot_url", "http://pi.local:8000", "http://pi.local:8000"),
    ("VISION_URL", "vision_url", "http://vision.internal", "http://vision.internal"),
    ("NAVIGATE_MODEL_ID", "navigate_model_id", "qwen.qwen3-vl-235b-a22b",
     "qwen.qwen3-vl-235b-a22b"),
    ("RECORDING_PROXY_URL", "recording_proxy_url", "http://peer", "http://peer"),
    ("RECORDING_PROXY_SECRET", "recording_proxy_secret", "s3cret", "s3cret"),
])
def test_the_environment_overrides_the_file(tmp_path, monkeypatch, env, key, value, expected):
    """How every ECS task is configured: one image, one config/robot.yaml,
    differing only by environment."""
    monkeypatch.setenv(env, value)
    assert load_brain_config(write(tmp_path))[key] == expected


# An empty value is not an override at all -- brain_config only reads the
# variable when it is set to something -- so it is not in this table.
@pytest.mark.parametrize("raw,expected", [("1", True), ("true", True), ("YES", True),
                                          ("0", False), ("false", False)])
def test_allow_recording_reads_as_a_flag_not_a_string(tmp_path, monkeypatch, raw, expected):
    """"false" is a non-empty string and would be truthy read naively -- which
    would turn recording ON for a brain configured to refuse it."""
    monkeypatch.setenv("ALLOW_RECORDING", raw)
    assert load_brain_config(write(tmp_path))["allow_recording"] is expected


# ---------- robot/factory.py ----------


def test_hardware_mode_without_a_port_refuses_clearly(tmp_path, monkeypatch):
    """R7 built robot/hardware_robot.py; the rule this test pinned while it
    was missing still holds. `mode: hardware` with no serial port named must
    say so plainly -- guessing /dev/ttyUSB0 would pick the lidar on a robot
    with two CP210x devices (HARDWARE-BOM.md 4.2)."""
    from robot.factory import get_robot

    monkeypatch.delenv("ROBOT_SERIAL", raising=False)
    monkeypatch.delenv("SIM_MOTOR_BOARD", raising=False)
    path = tmp_path / "robot.yaml"
    path.write_text("mode: hardware\n")
    with pytest.raises(ValueError) as e:
        get_robot(str(path))
    assert "ROBOT_SERIAL" in str(e.value)


def test_hardware_mode_runs_against_the_fake_board(tmp_path, monkeypatch, sim_programs):
    from robot.factory import get_robot
    from robot.hardware_robot import HardwareRobot

    sim_programs().apply(monkeypatch)            # 3.36: the split simulator
    monkeypatch.delenv("ROBOT_MODE", raising=False)
    path = tmp_path / "robot.yaml"
    path.write_text("mode: hardware\n")
    robot = get_robot(str(path))
    try:
        assert isinstance(robot, HardwareRobot)
        assert robot.world is not None, "the sim body's world, for the truth"
        assert robot.world.get_truth()["usable"]
    finally:
        robot.close()
        robot.sensors.close()


def test_an_unknown_mode_names_itself(tmp_path):
    from robot.factory import get_robot

    path = tmp_path / "robot.yaml"
    path.write_text("mode: submarine\n")
    with pytest.raises(ValueError) as e:
        get_robot(str(path))
    assert "submarine" in str(e.value)


def test_sensor_noise_is_wired_in_only_when_enabled(tmp_path):
    """S5's model is opt-in: with it off, get_distance() keeps the exact
    multiples-of-30 behaviour every older test was written against."""
    from robot.factory import get_robot

    off = tmp_path / "off.yaml"
    off.write_text("mode: sim\n")
    assert get_robot(str(off)).sensor is None

    on = tmp_path / "on.yaml"
    on.write_text("mode: sim\nsim:\n  sensor_noise:\n    enabled: true\n")
    assert get_robot(str(on)).sensor is not None


# ---------- world/factory.py (N1) ----------
#
# robot/factory.py's sibling, and the same three cases matter for the same
# reasons: the default is honest, an unbuilt backend refuses by name, and
# an unknown mode says what it did not understand.


def test_world_defaults_to_no_mapper(tmp_path):
    """Nothing in this project can build a map yet, so `none` is not a
    fallback -- it is the accurate description of every deployment that
    exists. A config with no `world:` block at all must land there."""
    from world.factory import get_world
    from world.interface import NullWorld

    path = tmp_path / "robot.yaml"
    path.write_text("mode: sim\n")
    world = get_world(str(path))
    assert isinstance(world, NullWorld)
    assert world.get_pose()["usable"] is False
    assert world.get_map()["usable"] is False


def test_the_shipped_config_maps_the_sim():
    """config/robot.yaml ships `mode: sim` on both sides, so the map is
    watchable in the twin out of the box -- which is what section 7 asks
    of every phase. A default of `none` would have made N1 something you
    could only see by editing a config first."""
    from robot.factory import get_robot
    from sim.mock_world import MockWorld
    from world.factory import get_world

    world = get_world(robot=get_robot())
    assert isinstance(world, MockWorld)
    assert world.get_pose()["usable"] is True


def test_a_ros_world_with_no_bridge_says_so_rather_than_downgrading(tmp_path, monkeypatch):
    """R5 built world/ros_world.py; the rule this test pinned while it was
    missing still holds. A silent downgrade to "no map" looks exactly like a
    mapper that has not converged -- so with no bridge answering, every
    route says `usable: false`, and never shows a map of anything."""
    from world.factory import get_world
    from world.ros_world import RosWorld

    monkeypatch.setenv("ROS_BRIDGE_URL", "http://127.0.0.1:9")   # nothing listens
    path = tmp_path / "robot.yaml"
    path.write_text("world:\n  mode: ros\n")
    world = get_world(str(path))
    assert isinstance(world, RosWorld)
    assert world.get_pose()["usable"] is False
    assert world.get_map()["usable"] is False
    assert world.get_truth()["usable"] is False, "no sim robot, so no truth"


def test_sim_world_refuses_a_robot_it_cannot_map(tmp_path):
    """`mode: teleop` with `world.mode: sim` lands here, and should: a
    phone on a wheeled rig has no grid world. Refusing by name beats
    returning a correct map of a house the robot is not in."""
    from world.factory import get_world

    path = tmp_path / "robot.yaml"
    path.write_text("world:\n  mode: sim\n")
    with pytest.raises(ValueError) as e:
        get_world(str(path), robot=None)
    assert "GridWorld" in str(e.value)


def test_sim_world_and_sim_body_share_one_grid(tmp_path):
    """The one thing the sim branch exists to guarantee. Two GridWorlds
    would give a plausible-looking map of the wrong house."""
    from robot.factory import get_robot
    from world.factory import get_world

    path = tmp_path / "robot.yaml"
    path.write_text("mode: sim\nworld:\n  mode: sim\n")
    robot = get_robot(str(path))
    world = get_world(str(path), robot=robot)

    before = world.get_pose()["x_m"]
    robot.world.robot_x += 1
    assert world.get_pose()["x_m"] != before


def test_an_unknown_world_mode_names_itself(tmp_path):
    from world.factory import get_world

    path = tmp_path / "robot.yaml"
    path.write_text("world:\n  mode: atlas\n")
    with pytest.raises(ValueError) as e:
        get_world(str(path))
    assert "atlas" in str(e.value)


def test_the_environment_overrides_the_world_block(tmp_path, monkeypatch):
    """WORLD_MODE beside ROBOT_MODE, for the same deployment reason: one
    generic image, per-environment mode from the task's env vars."""
    from world.factory import get_world

    path = tmp_path / "robot.yaml"
    path.write_text("world:\n  mode: none\n")
    monkeypatch.setenv("WORLD_MODE", "atlas")
    with pytest.raises(ValueError) as e:
        get_world(str(path))
    assert "atlas" in str(e.value)


# ---------- handoff 4f: the yaml's sim_map key is read ----------
# It was read by nothing: SIM_MAP picked the house and the key (a stale
# path) sat in config/robot.yaml looking authoritative. Now it names a map,
# as SIM_MAP does, and the environment still overrides the file.

def test_the_yaml_sim_map_picks_the_house(tmp_path, monkeypatch):
    from robot.factory import get_robot

    monkeypatch.delenv("SIM_MAP", raising=False)
    monkeypatch.delenv("ROBOT_MODE", raising=False)
    path = tmp_path / "robot.yaml"
    path.write_text("mode: sim\nsim_map: scaled_house\n")
    assert get_robot(str(path)).world.map_name == "scaled_house"


def test_sim_map_in_the_environment_overrides_the_yaml(tmp_path, monkeypatch):
    from robot.factory import get_robot

    monkeypatch.setenv("SIM_MAP", "starter_house")
    monkeypatch.delenv("ROBOT_MODE", raising=False)
    path = tmp_path / "robot.yaml"
    path.write_text("mode: sim\nsim_map: scaled_house\n")
    assert get_robot(str(path)).world.map_name == "starter_house"


def test_the_shipped_yaml_names_a_real_map():
    import yaml

    from sim.maps import build_world

    shipped = yaml.safe_load(open("config/robot.yaml"))["sim_map"]
    build_world(shipped)          # raises on an unknown map name


# ---------------------------------------------------------------------------
# Y2 (3.269): every factory reads config/schema.py's checked config, so a
# typo outside the brain block is refused too, by whichever entry point loads
# the file first (tests/test_config_schema.py has the block-by-block cases).

@pytest.mark.parametrize("body,key", [
    ("mode: sim\nsim:\n  realtme: true\n", "sim.realtme"),
    ("mode: sim\ndrive:\n  mdoe: ros\n", "drive.mdoe"),
    ("mode: sim\nsafety:\n  min_distanse_cm: 2\n", "safety.min_distanse_cm"),
])
def test_get_robot_refuses_a_misspelled_key(tmp_path, monkeypatch, body, key):
    from robot.factory import get_robot

    monkeypatch.delenv("ROBOT_MODE", raising=False)
    with pytest.raises(ValueError, match=key.replace(".", r"\.")):
        get_robot(write(tmp_path, body))


@pytest.mark.parametrize("body,key", [
    ("world:\n  mode: sim\n  bridge: http://x\n", "world.bridge"),
    ("mode: sim\nworlds:\n  mode: sim\n", "worlds"),
])
def test_get_world_refuses_a_misspelled_key(tmp_path, monkeypatch, body, key):
    from world.factory import get_world

    monkeypatch.delenv("WORLD_MODE", raising=False)
    with pytest.raises(ValueError, match=key.replace(".", r"\.")):
        get_world(write(tmp_path, body))


def test_the_body_servers_loader_is_checked_too(tmp_path):
    """sim/body_server.py builds the fake board's body from
    robot.factory.load_config(), which now goes through the schema."""
    from robot.factory import load_config

    with pytest.raises(ValueError, match=r"sim\.odom_drift\.left_scal"):
        load_config(write(tmp_path, "mode: sim\nsim:\n  odom_drift:\n    left_scal: 1.0\n"))
    assert load_config(write(tmp_path, "mode: sim\n")) == {"mode": "sim"}


def test_the_factories_take_one_loaded_config(tmp_path, monkeypatch):
    """The robot server reads the file once and hands the same RobotConfig
    to both factories."""
    from config.schema import load
    from robot.factory import get_robot
    from world.factory import get_world

    for var in ("ROBOT_MODE", "WORLD_MODE", "SIM_MAP", "ROBOT_DRIVE"):
        monkeypatch.delenv(var, raising=False)
    cfg = load(write(tmp_path, "mode: sim\nsim_map: scaled_house\nworld:\n  mode: sim\n"))
    robot = get_robot(cfg)
    assert robot.world.map_name == "scaled_house"
    assert type(get_world(cfg, robot=robot)).__name__ == "MockWorld"


def test_a_test_dict_handed_to_the_backend_is_checked(monkeypatch):
    from robot.factory import _backend

    monkeypatch.delenv("ROBOT_MODE", raising=False)
    with pytest.raises(ValueError, match=r"teleop\.stall_timeout"):
        _backend({"mode": "teleop", "teleop": {"stall_timeout": 3}})


# ---------- 3.308.A: the simulated camera's picture size ----------

def _frame_size(robot):
    import base64
    import io

    from PIL import Image

    return Image.open(io.BytesIO(base64.b64decode(robot.get_camera_frame()["image_base64"]))).size


def test_sim_render_unset_keeps_the_default_picture(monkeypatch):
    from robot.factory import get_robot

    monkeypatch.delenv("SIM_RENDER", raising=False)
    monkeypatch.delenv("ROBOT_MODE", raising=False)
    assert _frame_size(get_robot()) == (320, 200)


def test_sim_render_sizes_the_picture(monkeypatch):
    from robot.factory import get_robot

    monkeypatch.setenv("SIM_RENDER", "1280x720")
    monkeypatch.delenv("ROBOT_MODE", raising=False)
    robot = get_robot()
    assert _frame_size(robot) == (1280, 720)
    # Cast at the default's 320 columns and scaled up (amendment 1).
    assert robot.get_camera_frame()["metadata"]["render"] == {"w": 1280, "h": 720,
                                                             "cast": [320, 180]}


def test_a_default_size_picture_is_cast_as_it_is(monkeypatch):
    from sim.maps import build_world
    from sim.mock_robot import MockRobot

    monkeypatch.delenv("SIM_RENDER", raising=False)
    robot = MockRobot(build_world("starter_house"))
    assert robot.render_cast is None
    assert robot.get_camera_frame()["metadata"]["render"] == {"w": 320, "h": 200}


def test_a_scaled_picture_shows_the_cast_one(monkeypatch):
    import base64
    import io

    from PIL import Image, ImageChops

    from sim import renderer
    from sim.maps import build_world
    from sim.mock_robot import MockRobot

    monkeypatch.setenv("SIM_RENDER", "1280x720")
    robot = MockRobot(build_world("starter_house"))
    big = Image.open(io.BytesIO(base64.b64decode(robot.get_camera_frame()["image_base64"])))
    small = renderer.render_world_image(robot.world, 320, 180).convert("RGB")
    diff = ImageChops.difference(big.convert("RGB").resize((320, 180), Image.BILINEAR), small)
    # The same view, not another pose or a blank: JPEG and resampling only.
    assert max(hi for _, hi in diff.getextrema()) < 120
    assert sum(diff.convert("L").getdata()) / (320 * 180) < 8


def test_sim_render_reaches_the_fake_boards_body(monkeypatch):
    from robot.factory import build_fake_body, load_config

    monkeypatch.setenv("SIM_RENDER", "1280x720")
    body, board = build_fake_body(load_config())
    try:
        assert _frame_size(body) == (1280, 720)
    finally:
        board.close()                    # else its loop runs on for the whole suite (3.396.J)


def test_sim_render_reaches_the_sensor_servers_replica(monkeypatch):
    from pathlib import Path

    from sim.maps import build_world
    from sim.mock_robot import MockRobot

    # The replica is built with no size, so the setting decides; a size
    # passed there would cut the board's frames back to 320x200. (Read as
    # text: importing the module builds its app, which needs a body.)
    source = (Path(__file__).resolve().parents[1] / "sim" / "sensor_server.py").read_text()
    assert "MockRobot(build_world(" in source and "render_width" not in source
    monkeypatch.setenv("SIM_RENDER", "1280x720")
    assert _frame_size(MockRobot(build_world("starter_house"))) == (1280, 720)


def test_a_size_passed_wins_over_sim_render(monkeypatch):
    from sim.maps import build_world
    from sim.mock_robot import MockRobot

    monkeypatch.setenv("SIM_RENDER", "1280x720")
    robot = MockRobot(build_world("starter_house"), render_width=160, render_height=100)
    assert _frame_size(robot) == (160, 100)


@pytest.mark.parametrize("raw", ["720p", "1280", "1280x", "x720", "1280x720x3", "-1x720",
                                 "0x0", "63x720", "1280x1921", "1e3x720"])
def test_an_unusable_sim_render_is_refused(raw, monkeypatch):
    from sim.mock_robot import render_setting

    with pytest.raises(ValueError, match="SIM_RENDER"):
        render_setting(raw)


def test_bad_sim_render_does_not_stop_a_robot_that_does_not_need_it(monkeypatch):
    """3.308.A code review: SIM_RENDER is read only where a size is needed."""
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    monkeypatch.setenv("SIM_RENDER", "720p")
    world = build_world("starter_house")
    assert MockRobot(world, render=False).render_width == 320
    assert MockRobot(world, render_width=160, render_height=100).render_width == 160
