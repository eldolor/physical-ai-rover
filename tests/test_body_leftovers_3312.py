# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_body_leftovers_3312.py

3.312 (Y8's leftovers, PLAN-body-agnostic.md): the last Rover geometry copies
outside the description -- the tilt guard's and the simulated chassis' axles,
the hazards' keepout radius, the simulated gimbal's tilt limits and verb
travel, and the no-go zones' dock clearance -- now read the body.

* criterion b: on the Rover every answer is the one `dev` gave before (the
  digests pinned below, from evaluations/body-y8leftovers-3312/digest.py's
  method, run on dev a261e60b before any code);
* criterion c: a test body that differs in those numbers
  (tests/fixtures/bodies/not_simulable/other_axles) changes each consumer.
"""

import hashlib
import json
import math
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from brain import hazards as hz
from brain.explore import zone_grow_m
from control import nogo_store
from robot.body import BodyError, describe_file
from robot.tilt_guard import TiltGuard, dips
from sim.chassis_tilt import THRESHOLD, BodyParams, ChassisTilt, Terrain, add_bump
from sim.maps import build_world
from sim.mock_robot import MockRobot
from world import nogo
import tests.rover_geometry as rg

OTHER = describe_file(Path(__file__).resolve().parent
                      / "fixtures/bodies/not_simulable/other_axles/body.yaml")


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=repr).encode()).hexdigest()


class _Other(MockRobot):
    def describe(self):
        return OTHER


# ---------------- the description ----------------

def test_the_rover_s_axles_are_the_cad_s():
    d = rg.BODY.drive.diff
    assert d.axle_x_m == (0.0855, 0.0, -0.0855)
    assert (d.front_axle_x_m, d.rear_axle_x_m, d.wheelbase_m) == (0.0855, -0.0855, 0.171)
    assert rg.BODY.to_dict()["drive"]["diff"]["axle_x_m"] == [0.0855, 0.0, -0.0855]
    assert type(rg.BODY).from_dict(rg.BODY.to_dict()) == rg.BODY


@pytest.mark.parametrize("axles, why", [
    (None, "at least two"), ([0.1], "at least two"), ([0.0, 0.1], "front to rear"),
    ([0.1, 0.1], "front to rear"), (["a", 0.0], "number"),
])
def test_axles_that_do_not_describe_a_body_are_refused(axles, why):
    data = rg.BODY.to_dict()
    data["drive"]["diff"]["axle_x_m"] = axles
    with pytest.raises(BodyError, match=why):
        type(rg.BODY).from_dict(data)


# ---------------- criterion b: the Rover's answers are dev's ----------------
# Each digest below was printed by the same code on dev a261e60b, before 3.312.

def test_b_the_tilt_guard_s_dips_are_dev_s():
    grid = [dips(p * 0.5, r * 0.5, rg.HALF_TRACK_M, rg.AXLES_X_M)
            for p in range(-20, 21) for r in range(-20, 21)]
    # dev's dips(p, r, 0.172 / 2) over the same grid. The digest's whole
    # `tilt` part (with tests/tilt_sweep.py's 492 runs) is recorded in the
    # section file: too slow to pin here.
    assert _sha(grid) == "d200e1440aac1e4a7de14b6dbed3e7d16e1908018f513fe3abe3471bb19b2032"


def test_b_the_simulated_chassis_is_dev_s():
    world = build_world("starter_house")
    add_bump(world, (1.0, 0.5), (1.0, 2.0), **THRESHOLD)
    terrain = Terrain(world, 0.30)
    ch = ChassisTilt(BodyParams(), seed=3, noise=True)
    rows, x = [], 0.6
    for _ in range(400):
        x += 0.2 * 0.01
        ch.step(0.01, terrain, x, 1.2, 0.0, 0.2)
        rows.append([ch.truth(), ch.imu_sample()])
    assert _sha(rows) == "77a9a26a2436a474e9e60ba4a2f9828ed6140c735f9eb52c13e60c4a69ab6492"
    assert BodyParams() == BodyParams.from_body(rg.BODY)


def test_b_the_simulated_gimbal_and_verbs_are_dev_s():
    out = []
    r = MockRobot(build_world("scaled_house"), render=False)
    for d in (10, 25, -50, -10, 70, -90):
        out.append(r.tilt_step(d))
    for exact in (False, True):
        r = MockRobot(build_world("scaled_house"), render=False, exact_verbs=exact)
        for speed, dur in ((50, 0.5), (100, 0.5), (30, 0.8), (20, 0.2), (75, 1.0)):
            out.append(r.drive_forward(speed, dur))
            out.append(r.turn_left(37))
            out.append(r.reverse(speed, dur / 2))
            out.append(r.turn_right(90))
            w = r.world
            out.append([round(w.x, 9), round(w.y, 9), round(w.theta, 9)])
    assert _sha(out) == "5712594feb545f6898562f1d88b37b40b689d3a3f2952b2b57fe30a973786ef8"


def test_b_the_keepout_and_the_dock_clearance_are_dev_s():
    assert hz.keepout_r_m(zone_grow_m(rg.BODY.footprint)) == 0.27
    assert nogo.dock_clear_m(rg.BODY.footprint) == 0.18
    dock = {"x_m": 2.0, "y_m": 2.0, "theta": 1.0}
    out = []
    for i in range(20):
        for j in range(20):
            x0, y0 = 1.0 + i * 0.05, 1.0 + j * 0.05
            z = {"id": "z1", "x0": x0, "y0": y0, "x1": x0 + 0.3, "y1": y0 + 0.2}
            out.append(nogo_store.covers_dock(z, dock, nogo.dock_clear_m(rg.BODY.footprint)))
    assert _sha(out) == "0acf52760c05f41d3741679a91b4833969cce35ffb964d1f6db778d2aa3ddc12"


# ---------------- criterion c: another body changes each consumer ----------------

class _Tilting:
    """An attitude the test sets; wheels standing."""

    def __init__(self, body):
        self.body = body
        self.att = {"usable": True, "pitch_deg": 0.0, "roll_deg": 0.0,
                    "pitch_rate_dps": 0.0, "roll_rate_dps": 0.0, "age_s": 0.0}
        self.t = 0.0

    def describe(self):
        return self.body

    def get_attitude(self):
        return dict(self.att)

    def get_wheel_state(self):
        z = {"position_rad": 0.0, "velocity_rad_s": 0.0}
        return {"usable": True, "left": dict(z), "right": dict(z),
                "wheel_radius_m": 0.04, "track_width_m": 0.172}

    def clock(self):
        return self.t


@pytest.mark.parametrize("body, front_x", [(rg.BODY, 0.0855), (OTHER, 0.110)])
def test_c_the_tilt_guard_levers_on_the_body_s_axles(body, front_x):
    b = _Tilting(body)
    g = TiltGuard(b, clock=b.clock)
    assert g.axles_x_m == (front_x, -front_x)
    g.update(None)                                   # level: the baseline
    b.att["pitch_deg"], b.t = -2.0, 0.05              # nose down 2 degrees
    g.update(None)
    assert g.front_drop == pytest.approx(front_x * math.sin(math.radians(2.0)))
    assert g.rear_drop == pytest.approx(-front_x * math.sin(math.radians(2.0)))


def test_c_the_simulated_chassis_has_the_body_s_wheels_and_outline():
    rover, other = MockRobot(build_world("starter_house"), render=False), \
        _Other(build_world("starter_house"), render=False)
    assert len(rover.chassis.wheels) == 6 and rover.chassis.wheels_down == 6
    assert sorted(other.chassis.wheels) == [(-0.11, -0.1), (-0.11, 0.1), (0.11, -0.1), (0.11, 0.1)]
    assert other.chassis.wheels_down == 4
    p = other.chassis.p
    assert (p.wheel_r_m, p.half_len_m, p.half_wid_m) == (0.05, 0.16, 0.135)
    # Each wheel carries its share of the weight: the body rests level at its droop.
    assert other.chassis.k == pytest.approx(p.mass_kg * 9.80665 / 4 / p.travel_m, rel=1e-3)


def test_c_the_simulated_gimbal_tilts_within_the_body_s_limits():
    r = _Other(build_world("starter_house"), render=False)
    assert r.tilt_step(90)["tilt_deg"] == 45.0
    assert r.tilt_step(-200)["tilt_deg"] == -20.0
    rover = MockRobot(build_world("starter_house"), render=False)
    assert rover.tilt_step(90)["tilt_deg"] == 30.0


def test_c_a_verb_moves_the_body_s_step():
    for cls, step in ((MockRobot, 0.30), (_Other, 0.25)):
        r = cls(build_world("scaled_house"), render=False, exact_verbs=True)
        x0, y0 = r.world.x, r.world.y
        out = r.drive_forward(100, 0.5)                   # one move: half a second at 100
        moved_m = math.hypot(r.world.x - x0, r.world.y - y0) * 0.30   # the grid's cells
        assert out["requested"] == pytest.approx(1.0)
        assert moved_m == pytest.approx(step, abs=0.01), cls.__name__


def test_c_the_keepout_is_the_body_s():
    assert hz.keepout_r_m(zone_grow_m(OTHER.footprint)) == 0.29    # 0.15 + ceil(0.135, cm)


def test_c_explore_posts_the_body_s_keepout(monkeypatch):
    from tests.test_rover_hazard_kit import _mission
    monkeypatch.setattr(MockRobot, "describe", lambda self: OTHER)
    r, nav, _ = _mission(ticks=5, explore_hazards="both")
    agent = r.agent
    agent.hazards.add(5.0, 5.0, agent.clock(), "camera", "sock")
    agent._update_hazards({"detections": []}, agent.clock())
    # 3.358.B: the square added here keeps the body's 0.29; a tracked camera
    # hazard the mission saw posts its own size on the same body's grow.
    assert nav.posts and [s["r_m"] for s in nav.posts[-1] if (s["x_m"], s["y_m"]) == (5.0, 5.0)] == [0.29]


def test_c_the_dock_clearance_is_the_body_s():
    from tests.test_no_go_dock import CLEAR, DOCK            # a zone 0.19 m from the leg
    assert nogo.dock_clear_m(OTHER.footprint) == 0.21            # hypot(0.16, 0.135) up
    near = nogo.clean_zone(CLEAR)
    assert not nogo_store.covers_dock(near, DOCK, nogo.dock_clear_m(rg.BODY.footprint))
    assert nogo_store.covers_dock(near, DOCK, nogo.dock_clear_m(OTHER.footprint))


def test_c_the_runner_keeps_zones_off_the_dock_by_its_body():
    from control.mission_runner import MissionRunner
    for cls, want in ((MockRobot, 0.18), (_Other, 0.21)):
        runner = MissionRunner(cls(build_world("starter_house"), render=False),
                               target_object="purple elephant", policy="frontier")
        assert runner._dock_clear_m() == want


def test_a_body_that_cannot_be_read_leaves_no_zone_out_and_says_so():
    from control.mission_runner import MissionRunner

    robot = MockRobot(build_world("starter_house"), render=False)
    runner = MissionRunner(robot, target_object="purple elephant", policy="frontier")

    def mute():
        raise RuntimeError("no /body")
    robot.describe = mute                    # the server stops answering GET /body
    assert runner._dock_clear_m() is None
    runner.set_nogo("map-a", [{"id": "z1", "x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0}])
    assert [z["id"] for z in runner.nogo_zones] == ["z1"] and runner.nogo_dock_refused == []
    assert any("cannot be read" in line for line in runner._log)


def test_c_the_brain_server_judges_a_draw_by_the_robot_s_body(tmp_path, monkeypatch):
    """The route refuses a zone 0.19 m from the dock's leg for the larger
    body (0.21 m clearance) and takes it for the Rover (0.18 m); a body that
    cannot be read refuses the draw rather than guess (503)."""
    from tests.test_no_go_dock import CLEAR, FRAME, _World
    monkeypatch.setenv("NOGO_DIR", str(tmp_path))
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setattr(nogo_store, "_DEFAULT", None)
    from control import brain_server

    class Robot:
        def __init__(self, body):
            self.body = body

        def describe(self):
            if self.body is None:
                raise RuntimeError("no /body")
            return self.body

    for body, status in ((rg.BODY, 200), (OTHER, 409), (None, 503)):
        for f in tmp_path.glob("*.json"):
            f.unlink()
        c = TestClient(brain_server.create_app(robot_factory=lambda b=body: Robot(b),
                                               world_factory=lambda r: _World()))
        r = c.post("/mission/nogo", json={"frame_id": FRAME, "op": "add", "rev": 0,
                                          "zone": CLEAR})
        assert r.status_code == status, (body and body.name, r.text)


# ---------------- the review's fixes ----------------

def test_a_body_read_again_splits_the_zones_for_the_dock_again():
    """Zones applied while the body could not be read are split again once
    it can be (at most every DOCK_CLEAR_RETRY_S), from the tick."""
    from control.mission_runner import MissionRunner
    robot = MockRobot(build_world("starter_house"), render=False)
    runner = MissionRunner(robot, target_object="purple elephant", policy="frontier")
    real = robot.describe

    def mute():
        raise RuntimeError("no /body")
    robot.describe = mute
    runner.set_nogo("map-a", [{"id": "z1", "x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0}])
    assert runner._dock_clear is None and runner._dock_clear_retry_at > 0
    robot.describe = real
    runner._nogo_clear_retry()                       # within the back-off: not asked yet
    assert runner._dock_clear is None
    runner._dock_clear_retry_at = 0.0
    runner._nogo_clear_retry()
    assert runner._dock_clear == 0.18
    assert any("read; zones split" in line for line in runner._log)


@pytest.mark.parametrize("body", [rg.BODY, OTHER])
def test_the_chassis_rests_still_whatever_its_axles(body):
    """The resting pitch is the closed form for this body's springs: a body
    with its CoM off centre starts at rest, not rocking (review)."""
    world = build_world("starter_house")
    terrain = Terrain(world, 0.30)
    ch = ChassisTilt(BodyParams.from_body(body, com_x_m=0.02), seed=0, noise=False)
    p0 = ch.pitch
    for _ in range(50):
        ch.step(0.01, terrain, 1.2, 1.2, 0.0, 0.0)
    assert ch.pitch == pytest.approx(p0, abs=1e-7)
    n = len(ch.wheels)
    assert p0 == pytest.approx(-n * 0.02 * ch.p.travel_m / sum(x * x for x, _ in ch.wheels))


def test_a_stairs_zone_is_stored_while_the_body_cannot_be_read(tmp_path, monkeypatch):
    """A stairs zone is never left out for the dock (3.243 D1), so a draw of
    one is taken unjudged when the body cannot be read; an area is not (503);
    the warning is said once, not every call."""
    from tests.test_no_go_dock import FRAME, _World
    monkeypatch.setenv("NOGO_DIR", str(tmp_path))
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setattr(nogo_store, "_DEFAULT", None)
    from control import brain_server
    warned = []
    monkeypatch.setattr(brain_server.logger, "warning", lambda *a, **k: warned.append(a))

    class Mute:
        def describe(self):
            raise RuntimeError("no /body")
    c = TestClient(brain_server.create_app(robot_factory=lambda: Mute(),
                                           world_factory=lambda r: _World()))
    far = {"x0": 5.0, "y0": 5.0, "x1": 6.0, "y1": 6.0}
    assert c.post("/mission/nogo", json={"frame_id": FRAME, "op": "add", "rev": 0,
                                         "zone": far}).status_code == 503
    v = c.post("/mission/nogo", json={"frame_id": FRAME, "op": "add", "rev": 0,
                                      "zone": dict(far, kind="stairs")})
    assert v.status_code == 200 and v.json()["zones"][0]["kind"] == "stairs"
    assert v.json()["dock_known"] is True
    c.get("/mission/nogo")
    assert len([a for a in warned if "cannot be read" in a[0]]) == 1
