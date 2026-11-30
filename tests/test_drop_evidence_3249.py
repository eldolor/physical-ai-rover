# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.249 (`docs/plans/ros-alignment/3.249-depth-drop-zones.md`): drop zones
from positive evidence. The driver's evidence block on synthetic stereo
frames (E1, E2 pinned slices), the drop guard's evidence mode (E3), the
simulator's evidence block, the brain's drop hazards, and the switches."""

import json
import math
import os
import random

import numpy as np
import pytest

from robot import drop_guard
from robot.drop_guard import CANDIDATE_FRAMES, CONFIRM_BASE_CM, EDGE, DropGuard
from robot.interface import ZONE_NO_TARGET, ZONE_RANGE, ZONE_UNUSABLE
from robot.oakd_depth import EVIDENCE_FAR_CM, DepthCamera, DepthGeometry, Tuning, unusable_blocks
from tests import drop_evidence_synth as synth

HERE = os.path.dirname(os.path.abspath(__file__))
RECORD = os.path.join(HERE, "..", "evaluations", "drops-3249")
COLS, FOV, LENS = 96, 73.0, 9.5
MARGIN = 17.0


class Body:
    """A body that drives straight ahead along its compass heading."""

    def __init__(self, heading_deg=0.0):
        self.pos = 0.0            # wheel angle, rad (radius 0.04 m)
        self.heading = heading_deg

    def move_cm(self, cm):
        self.pos += cm / 100.0 / 0.04

    def get_wheel_state(self):
        return {"usable": True, "left": {"position_rad": self.pos},
                "right": {"position_rad": self.pos}, "wheel_radius_m": 0.04}

    def get_odometry(self):
        return {"usable": True, "heading_deg": self.heading}


def bearing(k):
    return -FOV / 2.0 + FOV * (k + 0.5) / COLS


def ev_block(zone_of):
    return {"mode": "evidence", "cols": COLS, "fov_deg": FOV, "pan_deg": 0.0,
            "origin_x_cm": LENS, "near_cm": 26.0, "far_cm": EVIDENCE_FAR_CM,
            "zones": [zone_of(k) for k in range(COLS)]}


def lip_at(d_cm):
    """Evidence along every column whose ray meets a square lip `d_cm`
    ahead of the lens (within 200 cm)."""
    def zone(k):
        c = math.cos(math.radians(bearing(k)))
        r = d_cm / c
        if r <= EVIDENCE_FAR_CM:
            return {"status": ZONE_RANGE, "distance_cm": round(r, 1), "kind": "edge", "below": True}
        return {"status": ZONE_NO_TARGET, "distance_cm": None}
    return ev_block(zone)


NOTHING = ev_block(lambda k: {"status": ZONE_NO_TARGET, "distance_cm": None})
STALE = ev_block(lambda k: {"status": ZONE_UNUSABLE, "distance_cm": None})


def guard():
    return DropGuard(12.65, 11.55, 3.0)


# -- the driver -----------------------------------------------------------------


def _frame(z):
    return np.where(np.isfinite(z) & (z >= synth.MIN_Z_CM), np.round(z * 10.0), 0).astype(np.uint16)


def test_flat_floor_has_no_evidence_and_says_no_target_not_floor():
    m = synth.mount_at(2.3)
    b = DepthGeometry(synth.BOARD, m).evidence(_frame(synth.depth_cm(m)))
    assert b["mode"] == "evidence" and b["far_cm"] == EVIDENCE_FAR_CM
    assert not any(z["status"] == ZONE_RANGE for z in b["zones"])
    assert sum(z["status"] == ZONE_NO_TARGET for z in b["zones"]) > 80   # columns with floor


@pytest.mark.parametrize("lip", [60.0, 100.0, 150.0])
def test_a_lip_reads_evidence_at_the_lip_or_a_row_past_it(lip):
    m = synth.mount_at(2.3)
    g = DepthGeometry(synth.BOARD, m)
    zones = g.evidence(_frame(synth.depth_cm(m, lip_cm=lip)))["zones"]
    truth = synth.lip_columns(g, lip, 0.0)
    good = sum(1 for k, r in truth.items() if zones[k]["status"] == ZONE_RANGE
               and r - 5.0 <= zones[k]["distance_cm"] <= r + synth.row_step(g, r) + 5.0)
    assert good >= 0.8 * len(truth)
    assert all(z.get("below") is True and z["kind"] == "edge"
               for z in zones if z["status"] == ZONE_RANGE)


def test_e1_slice_flat_noisy_frames_give_no_evidence():
    """E1 pinned (run 3 met it over 1,500 frames): 40 noisy frames a pitch."""
    rng = np.random.default_rng(7)
    for pitch in synth.PITCHES:
        m = synth.mount_at(pitch)
        g, z = DepthGeometry(synth.BOARD, m), synth.depth_cm(m)
        for _ in range(40):
            zones = g.evidence(synth.noisy_mm(z, rng))["zones"]
            assert not any(zz["status"] == ZONE_RANGE for zz in zones), pitch


def test_the_count_rule_alone_fires_on_mismatches():
    """Amendment 1's why: without the share, scattered mismatches read as a
    drop on flat floor (red on the first rule)."""
    rng = np.random.default_rng(7)
    m = synth.mount_at(5.0)
    g = DepthGeometry(synth.BOARD, m, Tuning(evidence_share=0.0))
    z = synth.depth_cm(m)
    hits = sum(any(zz["status"] == ZONE_RANGE for zz in g.evidence(synth.noisy_mm(z, rng))["zones"])
               for _ in range(30))
    assert hits > 0


def test_a_covered_lens_is_unusable_not_nothing():
    """Review: fresh frames of zeros are a camera that cannot see; every
    column unusable, which the guard reads as blind."""
    m = synth.mount_at(2.3)
    g = DepthGeometry(synth.BOARD, m)
    zones = g.evidence(np.zeros((480, 640), np.uint16))["zones"]
    assert all(z["status"] == ZONE_UNUSABLE for z in zones)
    gd, body = guard(), Body()
    gd.update(body, {"drop": g.evidence(np.zeros((480, 640), np.uint16))})
    assert gd.clearance(+1, MARGIN) == (0.0, "drop_unusable")


def test_blocks_by_mode():
    m = synth.mount_at(2.3)
    g = DepthGeometry(synth.BOARD, m)
    d = _frame(synth.depth_cm(m, lip_cm=100.0))
    assert set(g.blocks(d, drop="off")) == {"floor"}
    assert g.blocks(d, drop="evidence")["drop"]["mode"] == "evidence"
    assert "mode" not in g.blocks(d)["drop"]                       # "on": 3.222's walk


def test_a_stale_evidence_camera_publishes_unusable_evidence():
    b = unusable_blocks(synth.mount_at(2.3), drop="evidence")
    assert b["drop"]["mode"] == "evidence" and set(b) == {"floor", "drop"}
    assert all(z["status"] == ZONE_UNUSABLE for z in b["drop"]["zones"])
    assert "mode" not in unusable_blocks(synth.mount_at(2.3))["drop"]


class _Source:
    decimation = 1

    def __init__(self, frame):
        self.frame = frame

    def intrinsics(self):
        return synth.BOARD

    def read(self):
        import time
        time.sleep(0.01)
        return self.frame, time.monotonic()

    def close(self):
        pass


def test_the_camera_in_evidence_mode():
    import time
    m = synth.mount_at(2.3)
    cam = DepthCamera(lambda: _Source(_frame(synth.depth_cm(m, lip_cm=100.0))), mount=m,
                      drop="evidence")
    try:
        end = time.monotonic() + 5.0
        while cam.status()["frames"] < 1 and time.monotonic() < end:
            time.sleep(0.02)
        b = cam.blocks()
        assert b["drop"]["mode"] == "evidence" and cam.status()["drop"] == "evidence"
        assert any(z["status"] == ZONE_RANGE for z in b["drop"]["zones"])
    finally:
        cam.close()
    with pytest.raises(ValueError):
        DepthCamera(lambda: _Source(None), drop="maybe")


def test_the_factory_reads_evidence(monkeypatch):
    from robot import factory, oakd_depth
    made = {}

    class Cam:
        def __init__(self, source, mount, drop=True):
            made["drop"] = drop

    monkeypatch.setattr(oakd_depth, "DepthCamera", Cam)
    monkeypatch.setenv("ROBOT_DEPTH", "oakd")
    monkeypatch.setenv("ROBOT_DEPTH_DROP", "Evidence")
    factory._depth({})
    assert made["drop"] == "evidence"
    monkeypatch.delenv("ROBOT_DEPTH")
    with pytest.raises(ValueError, match="does nothing"):
        factory._depth({})


def test_sim_drop_env(monkeypatch):
    from robot import factory
    monkeypatch.delenv("SIM_DROP", raising=False)
    assert factory._sim_drop_mode() == "on"
    monkeypatch.setenv("SIM_DROP", " evidence ")
    assert factory._sim_drop_mode() == "evidence"
    monkeypatch.setenv("SIM_DROP", "yes")
    with pytest.raises(ValueError, match="SIM_DROP"):
        factory._sim_drop_mode()


# -- the guard (E3) ---------------------------------------------------------------


def test_unseen_floor_ahead_is_never_a_veto_in_evidence_mode():
    g, body = guard(), Body()
    g.update(body, {"drop": NOTHING})
    assert g.mode == drop_guard.EVIDENCE
    assert g.clearance(+1, MARGIN) == (None, "drop_evidence_clear")
    assert g.pivot_blocked(2.0) is None and g.pivot_blocked(-2.0) is None


def test_a_stale_evidence_camera_refuses_forward_until_it_sees_again():
    """Review (both reviewers): a block with no usable zone is a camera that
    cannot see, not evidence of nothing (M3)."""
    g, body = guard(), Body()
    g.update(body, {"drop": STALE})
    assert g.clearance(+1, MARGIN) == (0.0, "drop_unusable")
    assert g.pivot_blocked(2.0) is None
    g.update(body, {"drop": NOTHING})
    assert g.clearance(+1, MARGIN) == (None, "drop_evidence_clear")


@pytest.mark.parametrize("heading", [0.0, 10.0, 30.0, 45.0, 90.0, 137.0])
def test_astern_only_over_floor_the_body_stood_on(heading):
    """Review: the camera never looks astern. A back-out along the track just
    driven (3.248's) is allowed at any heading (second review: diagonals
    left cells unmarked); past the start, unseen floor is refused."""
    g, body = guard(), Body(heading)
    g.update(body, {"drop": NOTHING})
    room0, why0 = g.clearance(-1, MARGIN)
    assert why0 == "drop_unseen_astern" and room0 < 5.0      # the dock's 30 cm disc only
    for _ in range(40):                                        # 80 cm ahead, 2 cm a step
        body.move_cm(2.0)
        g.update(body, {"drop": NOTHING})
    assert g.clearance(-1, MARGIN) == (None, "drop_evidence_clear")   # 60 cm of track behind


def test_a_grid_without_the_block_is_blind_in_evidence_mode():
    """Second review: the split simulator's stale bundle has no `drop`."""
    g, body = guard(), Body()
    g.update(body, {"drop": NOTHING})
    g.update(body, {"zones": []})
    assert g.clearance(+1, MARGIN) == (0.0, "drop_unusable")
    g.update(body, None)                                  # no frame at all: says nothing new
    g.update(body, {"drop": NOTHING})
    assert g.clearance(+1, MARGIN) == (None, "drop_evidence_clear")


def test_the_sensor_process_follows_sim_drop(monkeypatch):
    """Both reviewers: the split simulator's depth came from a replica in
    mode `on`."""
    import importlib
    import sys

    from fastapi.testclient import TestClient
    from sim import body_state

    class Reader:
        def __init__(self, name):
            pass

        def read(self):
            return {"house": "scaled_house_stairs", "x": 3.5, "y": 11.5, "theta": 0.0, "pan": 0.0,
                    "sim_time": 0.0, "objects": {}, "seq": 2}

    # The module builds its app at import, so the reader is patched first.
    monkeypatch.setattr(body_state, "StateReader", Reader)
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setenv("SIM_DROP", "evidence")
    # Third review: the module re-imported under the fake reader must not
    # outlive the test; whatever stood in sys.modules before is put back.
    import sim
    before = sys.modules.get("sim.sensor_server")
    sys.modules.pop("sim.sensor_server", None)
    try:
        sensor_server = importlib.import_module("sim.sensor_server")
        drop = TestClient(sensor_server.create_app()).get("/depth").json()["drop"]
    finally:
        if before is not None:
            sys.modules["sim.sensor_server"] = before
            sim.sensor_server = before
        else:
            sys.modules.pop("sim.sensor_server", None)
            if hasattr(sim, "sensor_server"):
                delattr(sim, "sensor_server")
    assert drop["mode"] == "evidence"
    assert any(z["status"] == ZONE_RANGE for z in drop["zones"])


def test_sim_drop_blank_is_unset(monkeypatch):
    from robot import factory
    monkeypatch.setenv("SIM_DROP", "  ")
    assert factory._sim_drop_mode() == "on"


def test_the_sim_block_carries_a_frame_at_15_fps():
    robot = _sim("evidence")
    a = robot.get_depth_grid()["drop"]["frame"]
    assert robot.get_depth_grid()["drop"]["frame"] == a      # the same instant: one frame
    robot.world.sim_time += 1.0
    assert robot.get_depth_grid()["drop"]["frame"] == a + 15


def test_a_featureless_floor_is_unseen_not_blind():
    """Third review: the floor returns nothing, the walls and furniture above
    the horizon do -- no evidence, never blind."""
    m = synth.mount_at(2.3)
    g = DepthGeometry(synth.BOARD, m)
    d = np.zeros((480, 640), np.uint16)
    d[:200, :] = 3000                                    # the room above the floor, 3 m off
    zones = g.evidence(d)["zones"]
    assert all(z["status"] == ZONE_NO_TARGET for z in zones)
    gd, body = guard(), Body()
    gd.update(body, {"drop": g.evidence(d)})
    assert gd.clearance(+1, MARGIN) == (None, "drop_evidence_clear")


@pytest.mark.parametrize("below,blind", [(True, True), (False, False)])
def test_the_blind_share_boundary(below, blind):
    """Fourth and fifth reviews: BLIND_SHARE pinned one pixel either side."""
    from robot.oakd_depth import BLIND_SHARE
    m = synth.mount_at(2.3)
    g = DepthGeometry(synth.BOARD, m)
    s = g._s
    h, w = -(-480 // s), -(-640 // s)
    edge = BLIND_SHARE * h * w
    n = math.ceil(edge) - 1 if below else math.ceil(edge)
    strided = np.zeros(h * w, np.uint16)
    strided[:n] = 3000
    d = np.zeros((480, 640), np.uint16)
    d[::s, ::s] = strided.reshape(h, w)
    zones = g.evidence(d)["zones"]
    assert all(z["status"] == (ZONE_UNUSABLE if blind else ZONE_NO_TARGET) for z in zones)


def test_older_and_frameless_stale_blocks_age_nothing():
    """Fourth review: an older frame id is not refolded and a stale camera's
    frameless unusable blocks do not age candidates."""
    g, body = guard(), Body()
    g.update(body, {"drop": dict(lip_at(40.0), frame=10)})
    for _ in range(CANDIDATE_FRAMES * 3):
        g.update(body, {"drop": dict(NOTHING, frame=9)})
        g.update(body, {"drop": STALE})
    g.update(body, {"drop": dict(NOTHING, frame=11)})
    assert g.clearance(+1, MARGIN)[1] == "drop_seen"


def test_a_restarted_counter_is_folded_and_a_float_id_is_a_frame():
    """Fifth review: a frame number that goes back (a restarted body) is a
    new frame, and an int-valued float or numpy id is not skipped."""
    g, body = guard(), Body()
    g.update(body, {"drop": dict(NOTHING, frame=450)})
    g.update(body, {"drop": dict(lip_at(40.0), frame=0)})
    assert g.clearance(+1, MARGIN)[1] == "drop_seen"
    g2 = guard()
    g2.update(body, {"drop": dict(lip_at(40.0), frame=np.int64(12))})
    assert g2.clearance(+1, MARGIN)[1] == "drop_seen"
    g3 = guard()
    g3.update(body, {"drop": dict(lip_at(40.0), frame=12.0)})
    assert g3.clearance(+1, MARGIN)[1] == "drop_seen"


def test_a_repeated_frame_after_a_missing_block_is_not_blind():
    g, body = guard(), Body()
    g.update(body, {"drop": dict(NOTHING, frame=5)})
    g.update(body, {"zones": []})
    assert g.clearance(+1, MARGIN)[1] == "drop_unusable"
    g.update(body, {"drop": dict(NOTHING, frame=5)})
    assert g.clearance(+1, MARGIN) == (None, "drop_evidence_clear")


def test_candidates_age_by_the_frames_that_passed():
    """Third review: one fold after a 0.5 s verb is 7 frames, not 1."""
    g, body = guard(), Body()
    g.update(body, {"drop": dict(lip_at(40.0), frame=10)})
    g.update(body, {"drop": dict(NOTHING, frame=10 + CANDIDATE_FRAMES + 1)})
    assert g.clearance(+1, MARGIN) == (None, "drop_evidence_clear")


def test_the_same_frame_folded_twice_ages_nothing():
    """Review: a candidate's life is counted in frames, not calls."""
    g, body = guard(), Body()
    seen = dict(lip_at(40.0), frame=1)
    g.update(body, {"drop": seen})
    for _ in range(CANDIDATE_FRAMES * 3):
        g.update(body, {"drop": dict(NOTHING, frame=2)})      # one frame, many calls
    assert g.clearance(+1, MARGIN)[1] == "drop_seen"
    for f in range(3, CANDIDATE_FRAMES + 4):
        g.update(body, {"drop": dict(NOTHING, frame=f)})
    assert g.clearance(+1, MARGIN)[1] == "drop_evidence_clear"


def test_a_live_candidate_stops_a_straight_move_and_lapses():
    g, body = guard(), Body()
    g.update(body, {"drop": lip_at(40.0)})
    room, why = g.clearance(+1, MARGIN)
    assert why == "drop_seen" and room is not None
    # Lens 9.5 + 40 ahead, the bumper at 12.65, less the margin and a step.
    assert room <= 9.5 + 40.0 - 12.65 - MARGIN + 0.1
    assert g.pivot_blocked(2.0) is None                  # never a turn
    for _ in range(CANDIDATE_FRAMES + 1):
        g.update(body, {"drop": NOTHING})
    assert g.clearance(+1, MARGIN) == (None, "drop_evidence_clear")
    assert not any(v[0] == EDGE for v in g._cells.values())


def test_a_lip_seen_from_one_spot_is_never_confirmed():
    g, body = guard(), Body()
    for _ in range(200):
        g.update(body, {"drop": lip_at(80.0)})
    assert g.confirmed == 0 and not any(v[0] == EDGE for v in g._cells.values())


def test_a_lip_seen_from_two_spots_is_a_sticky_edge():
    g, body = guard(), Body()
    g.update(body, {"drop": lip_at(80.0)})
    body.move_cm(CONFIRM_BASE_CM + 1.0)
    g.update(body, {"drop": lip_at(80.0 - CONFIRM_BASE_CM - 1.0)})
    assert g.confirmed > 40
    for _ in range(CANDIDATE_FRAMES + 2):
        g.update(body, {"drop": NOTHING})              # out of view: still there
    room, why = g.clearance(+1, MARGIN)
    assert why == "drop_edge"
    assert room <= 9.5 + 80.0 - CONFIRM_BASE_CM - 1.0 - 12.65 - MARGIN + 0.1


def test_a_reflection_that_moves_with_the_camera_is_never_confirmed():
    """3.222 a7 (d): evidence at a fixed range AHEAD of a moving robot lands
    somewhere new every frame."""
    g, body = guard(), Body()
    for _ in range(60):
        g.update(body, {"drop": lip_at(55.0)})
        body.move_cm(1.0)
    assert g.confirmed == 0


def test_e3_slice_flat_noisy_frames_while_moving_confirm_nothing():
    """E3 pinned: 60 noisy flat frames through the driver, the robot moving
    2 cm a frame (`e3.json` holds the 500-frame run)."""
    rng = np.random.default_rng(11)
    m = synth.mount_at(2.3)
    geom, z = DepthGeometry(synth.BOARD, m), synth.depth_cm(m)
    g, body = guard(), Body()
    for _ in range(60):
        g.update(body, {"drop": geom.blocks(synth.noisy_mm(z, rng), drop="evidence")["drop"]})
        assert g.clearance(+1, MARGIN)[1] == "drop_evidence_clear"
        body.move_cm(2.0)
    assert g.confirmed == 0


def test_a_block_without_mode_keeps_3159s_rules():
    """No `mode`: unseen floor still refuses (M3 as 3.159 reads it)."""
    g, body = guard(), Body()
    plain = {k: v for k, v in NOTHING.items() if k != "mode"}
    plain["zones"] = [{"status": ZONE_UNUSABLE, "distance_cm": None}] * COLS
    plain["far_cm"] = 70.0
    g.update(body, {"drop": plain})
    assert g.mode == "" and g.clearance(+1, MARGIN)[1].startswith("drop_unseen")


# -- the simulator ------------------------------------------------------------------


def _sim(drop_mode, facing_well=True):
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    world = build_world("scaled_house_stairs")
    # A free cell west of the stairwell (cells 6-8 x 10-12), facing it (east).
    world.x, world.y, world.theta = 3.5, 11.5, 0.0
    return MockRobot(world, render=False, drop_mode=drop_mode)


def test_the_sim_evidence_block_sees_the_stairwell():
    from sim.maps import build_world
    world = build_world("scaled_house_stairs")
    assert world.layout[11][6] == "v" and world.layout[11][3] == "."
    b = _sim("evidence").get_depth_grid()["drop"]
    assert b["mode"] == "evidence"
    seen = [z for z in b["zones"] if z["status"] == ZONE_RANGE]
    assert seen and all(z["below"] is True for z in seen)
    # Exact sensor: the lip, 2.5 cells from the centre, less the lens's 6.5 cm.
    assert min(z["distance_cm"] for z in seen) == pytest.approx(30.0 * 2.5 - 6.5, abs=0.5)


def test_sim_drop_modes():
    assert "mode" not in _sim("on").get_depth_grid()["drop"]
    assert "drop" not in _sim("off").get_depth_grid()
    with pytest.raises(ValueError):
        _sim("sometimes")


# -- the brain ----------------------------------------------------------------------


def test_drop_points_are_evidence_only_in_the_house_frame():
    from brain.hazards import drop_points
    pose = {"x_m": 1.0, "y_m": 2.0, "heading_deg": 90.0}         # facing +x (east)
    pts = drop_points(lip_at(100.0), pose)
    assert len(pts) == COLS
    mid = pts[COLS // 2]
    assert mid[0] == pytest.approx(1.0 + 0.095 + 1.0 / math.cos(math.radians(bearing(COLS // 2))),
                                   abs=0.02)
    assert drop_points({k: v for k, v in lip_at(100.0).items() if k != "mode"}, pose) == []
    assert drop_points(NOTHING, pose) == [] and drop_points(None, pose) == []


def test_drop_confirm_needs_a_second_spot():
    from brain.hazards import DROP_BASE_M, DropConfirm
    c = DropConfirm()
    assert not c.see(2.0, 0.0, (0.0, 0.0), 0.0)
    assert not c.see(2.01, 0.0, (0.05, 0.0), 0.5)               # same spot
    assert c.see(2.02, 0.0, (DROP_BASE_M + 0.01, 0.0), 1.0)
    assert not c.see(2.02, 0.0, (0.5, 0.0), 30.0)                # forgotten, pending again


def test_explore_drops_switch():
    from control.brain_config import load_brain_config
    cfg = load_brain_config()
    assert cfg["explore_drops"] == "on"
    os.environ["EXPLORE_DROPS"] = "off"
    try:
        assert load_brain_config()["explore_drops"] == "off"
        os.environ["EXPLORE_DROPS"] = "maybe"
        with pytest.raises(ValueError, match="explore_drops"):
            load_brain_config()
    finally:
        del os.environ["EXPLORE_DROPS"]


def test_a_mission_marks_drop_zones_and_explore_keeps_out():
    """Through MissionRunner: the robot facing the stairwell in evidence mode,
    a few ticks of explore, then drop hazards exist and explore's zones hold
    them (steering); with the switch off, none."""
    from control.mission_runner import MissionRunner
    from sim.mock_world import MockWorld
    from tests.drop_sweep import _vetted_nav_class
    for on in ("on", "off"):
        robot = _sim("evidence")
        nav = _vetted_nav_class()(robot)
        runner = MissionRunner(robot, policy="explore", navigator=nav, world=MockWorld(robot.world),
                               mission_time_limit_s=120.0, clock=lambda: robot.world.sim_time,
                               idle=robot.pass_time, job="survey", explore_drops=on)
        runner.start()
        for _ in range(40):
            if not runner.tick():
                break
        hz = runner.agent.hazards
        n = 0 if hz is None else hz.added.get("drop", 0)
        if on == "on":
            assert n > 0
            assert any(z.get("source") == "drop" for z in runner.agent.zones)
            assert nav.hazard_spots                              # nav2 told
        else:
            assert n == 0 and runner.agent.drops is None
    with pytest.raises(ValueError, match="explore_drops"):
        MissionRunner(robot, policy="explore", navigator=nav, job="survey", explore_drops="maybe")


# -- the records ----------------------------------------------------------------------


def _record(name):
    path = os.path.join(RECORD, name)
    if not os.path.exists(path):
        pytest.skip(f"{name} not recorded yet")
    with open(path) as f:
        return json.load(f)


def test_e1_e2_record():
    e1 = _record("e1-run3.json")["e1"]
    assert all(v["4.0"]["columns"] == 0 for v in e1.values())
    e2 = _record("e2-run3.json")["e2"]
    for key, v in e2.items():
        if not key.startswith("190"):
            assert v["min_columns_a_frame"] >= 5 and v["share_within"] >= 0.8, key


def test_s5_record():
    """3.249.C: S5, one explore survey over nav2 (`live_s5.py`)."""
    r = _record("live-s5.json")
    assert r["S5_met"] and r["drop_mode_in_depth"] == "evidence"
    assert r["ended_on_own"] and r["outcome"] in ("exhausted", "out_of_budget")
    assert r["drop_hazard_events"] >= 1 and r["drop_hazards_in_v_cells"] == r["drop_hazard_events"]
    assert r["poses_on_v"] == 0 and r["truth_on_v"] == 0 and r["poses"] > 0
    assert not any(r["error_lines"].values())
