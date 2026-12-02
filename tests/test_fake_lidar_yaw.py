"""3.293.B (3.282's finding 2): the fake D500 program mounts itself at the
yaw the robot server's driver de-rotates by.

Under the fake board the driver takes its yaw from the simulated body's
calibration (`robot/factory.py` `fake_board_body()` -> `robot.body.sim_body()`),
which `LIDAR_YAW_DEG` overrides. `python -m sim.fake_lidar` emitted at the
module's nominal -90 whatever the override said, so under `SIM_LIDAR=fake`
with the override set the scan came out rotated by the difference.

`world_caster()`'s own default stays nominal: the in-process decoders it is
paired with (`Ld19Lidar`, `bin_scan`) default to the nominal yaw too, and
`tests/sim_fingerprint.py`'s pins must not follow the environment."""

import types

import pytest

import sim.body_state
import sim.fake_lidar as fake_lidar
from robot.factory import fake_board_body
from robot.lidar_ld19 import LIDAR_YAW_DEG


class _Stop(Exception):
    pass


def _run_main_until_the_caster(monkeypatch, tmp_path):
    """Run `fake_lidar.main()` up to the moment it builds its caster, with
    the pty and the shared memory faked; returns the yaw it asked for. Its
    own `--link` (main() unlinks it on the way out; the default is a live
    sim's `/tmp/picar-lidar`)."""
    asked = {}

    class Reader:
        def __init__(self, _name):
            pass

        def read(self):
            return {"house": "starter_house", "objects": [], "x": 5.0, "y": 5.0, "theta": 0.0}

    def caster(_world, yaw_deg=LIDAR_YAW_DEG, pose_at=None):
        asked["yaw_deg"] = yaw_deg
        raise _Stop

    monkeypatch.setattr(fake_lidar, "open_pty", lambda link: (-1, -1, "/dev/null"))
    monkeypatch.setattr(sim.body_state, "StateReader", Reader)
    monkeypatch.setattr(fake_lidar, "world_caster", caster)
    with pytest.raises(_Stop):
        fake_lidar.main(["--link", str(tmp_path / "lidar"), "--shm", "unused"])
    return asked["yaw_deg"]


def test_the_program_emits_at_the_overridden_yaw(monkeypatch, tmp_path):
    monkeypatch.setenv("LIDAR_YAW_DEG", "-80")
    driver_yaw = fake_board_body().calibration.lidar_yaw_deg
    assert driver_yaw == -80.0
    assert _run_main_until_the_caster(monkeypatch, tmp_path) == driver_yaw


def test_without_the_override_the_program_keeps_the_nominal_yaw(monkeypatch, tmp_path):
    monkeypatch.delenv("LIDAR_YAW_DEG", raising=False)
    assert _run_main_until_the_caster(monkeypatch, tmp_path) == LIDAR_YAW_DEG


def test_a_bad_override_fails_before_the_pty_opens(monkeypatch, tmp_path):
    monkeypatch.setenv("LIDAR_YAW_DEG", "abc")
    opened = []
    monkeypatch.setattr(fake_lidar, "open_pty", lambda link: opened.append(link))
    with pytest.raises(ValueError):
        fake_lidar.main(["--link", str(tmp_path / "lidar"), "--shm", "unused"])
    assert opened == []


def test_the_casters_own_default_stays_nominal(monkeypatch):
    """The in-process pairs (fake caster, nominal decoder) must agree
    whatever the environment says (`/code-review` on 3.293.B): under an
    override, a caster built with no yaw still casts at the nominal one."""
    from sim.maps.starter_house import build_starter_world
    monkeypatch.setenv("LIDAR_YAW_DEG", "-80")
    world = build_starter_world()

    def ranges(cast):
        return [cast(a, 0.0) for a in range(0, 360, 5)]

    default = ranges(fake_lidar.world_caster(world))
    assert default == ranges(fake_lidar.world_caster(world, yaw_deg=LIDAR_YAW_DEG))
    assert default != ranges(fake_lidar.world_caster(world, yaw_deg=-80.0)), \
        "the check needs a pose where 10 degrees of yaw changes some range"


def test_a_house_change_recasts_against_the_new_house(monkeypatch, tmp_path):
    """3.297.4 (3.282's finding): `main()` built its emitter once, so after a
    house change (`POST /sim/house/random`, 3.72/3.266) the program kept
    casting against the first house. The emitter must cast against the
    world of the house the body state names NOW."""
    houses = ["starter_house", "scaled_house", "scaled_house"]
    emitters, built = [], {}

    class Reader:
        def __init__(self, _name):
            pass

        def read(self):
            if not houses:
                raise _Stop
            return {"house": houses.pop(0), "objects": [], "x": 5.0, "y": 5.0, "theta": 0.0}

    class RecordingEmitter(fake_lidar.Emitter):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            emitters.append(self)

        def due(self, t):
            return []

    def build(name):
        built[name] = types.SimpleNamespace(name=name)
        return built[name]

    def caster(world, yaw_deg=LIDAR_YAW_DEG, pose_at=None):
        return lambda _angle, _t: world

    import sim.maps
    monkeypatch.setattr(fake_lidar, "open_pty", lambda link: (-1, -1, "/dev/null"))
    monkeypatch.setattr(sim.body_state, "StateReader", Reader)
    monkeypatch.setattr(sim.maps, "build_world", build)
    monkeypatch.setattr(fake_lidar, "world_caster", caster)
    monkeypatch.setattr(fake_lidar, "Emitter", RecordingEmitter)
    with pytest.raises(_Stop):
        fake_lidar.main(["--link", str(tmp_path / "lidar"), "--shm", "unused"])
    assert len(emitters) == 1, "one emitter: its clock and point count run on"
    assert emitters[0].cast_mm(0.0, 0.0) is built["scaled_house"]
