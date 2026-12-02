"""3.293.B (3.282's finding 2): the fake D500 mounts itself at the yaw the
driver de-rotates by.

The robot server's driver takes its yaw from the body's calibration, which
`LIDAR_YAW_DEG` overrides (`robot/body.py` `load_body()`, Y7).
`sim/fake_lidar.py`'s `world_caster()` emitted at the module's nominal
-90 whatever the override said, so under `SIM_LIDAR=fake` with the override
set the scan came out rotated by the difference."""

from robot.body import sim_body
from robot.lidar_ld19 import LIDAR_YAW_DEG
from sim.fake_lidar import world_caster
from sim.maps.starter_house import build_starter_world

ANGLES = range(0, 360, 5)


def _ranges(cast):
    return [cast(a, 0.0) for a in ANGLES]


def test_the_fake_emits_at_the_overridden_yaw(monkeypatch):
    monkeypatch.setenv("LIDAR_YAW_DEG", "-80")
    assert sim_body().calibration.lidar_yaw_deg == -80.0
    world = build_starter_world()
    default = _ranges(world_caster(world))
    assert default == _ranges(world_caster(world, yaw_deg=-80.0))
    assert default != _ranges(world_caster(world, yaw_deg=LIDAR_YAW_DEG)), \
        "the check needs a pose where 10 degrees of yaw changes some range"


def test_without_the_override_the_fake_keeps_the_nominal_yaw(monkeypatch):
    monkeypatch.delenv("LIDAR_YAW_DEG", raising=False)
    world = build_starter_world()
    assert _ranges(world_caster(world)) == _ranges(world_caster(world, yaw_deg=LIDAR_YAW_DEG))
