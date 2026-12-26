# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.431: the veto's memory of a low thing in the floor band's blind strip
(`robot/blind_strip.py`, `SafetyController.blind_strip_*`)."""

import math

import numpy as np
import pytest

from robot import blind_strip as bs
from robot.safety import SafetyController


# ---------------- the memory alone ----------------

FOV, COLS, ORIGIN, MIN_CM, MAX_CM = 73.0, 96, 6.5, 20.0, 150.0
CENTRES = [-FOV / 2 + FOV * (i + 0.5) / COLS for i in range(COLS)]


def band(hits=(), unusable=()):
    """96 zones: `hits` {column: range cm}, `unusable` columns, else no target."""
    z = []
    hits = dict(hits)
    for i in range(COLS):
        if i in hits:
            z.append({"status": "range", "distance_cm": hits[i], "bearing_deg": CENTRES[i]})
        elif i in unusable:
            z.append({"status": "unusable", "distance_cm": None})
        else:
            z.append({"status": "no_target", "distance_cm": None})
    return z


def see(mem, w, h, zones, age=None):
    mem.observe((w, h), zones, CENTRES, FOV, 0.0, ORIGIN, MIN_CM, MAX_CM, age_s=age)


MID = COLS // 2          # a column just right of straight ahead (0.38 deg)


def test_a_thing_closing_on_the_lens_binds_and_is_kept_inside_the_blind_range():
    mem = bs.BlindStripMemory()
    for k in range(10):                     # drive 1 cm a frame at a sock 40 cm from the lens
        see(mem, float(k), 0.0, band({MID: 40.0 - k}))
    xs, ys = mem.points((9.0, 0.0))
    assert len(xs) >= 1
    # Now 12 cm more: the sock is 19 cm from the lens, inside the minimum.
    for k in range(10, 22):
        see(mem, float(k), 0.0, band(unusable={MID - 1, MID, MID + 1}))
    xs, ys = mem.points((21.0, 0.0))
    near = float(np.min(xs))
    assert near == pytest.approx(ORIGIN + 40.0 - 21.0, abs=1.0)    # carried by the wheels
    assert abs(float(ys[np.argmin(xs)])) < 1.0


def test_a_range_that_rides_with_the_body_never_binds():
    """3.252's phantoms: a near range that keeps its distance while driving."""
    mem = bs.BlindStripMemory()
    for k in range(40):
        see(mem, float(k), 0.0, band({MID: 21.0 + (k % 3)}))
    assert len(mem.points((39.0, 0.0))[0]) == 0
    assert mem.stats()["bound"] == 0


def test_noise_on_a_robot_standing_still_never_binds():
    mem = bs.BlindStripMemory()
    for k in range(20):
        see(mem, 0.0, 0.0, band({MID: 30.0 + (k % 7)}))     # a 6 cm spread, no motion
    assert mem.stats()["bound"] == 0


def _bound_ahead(mem):
    for k in range(10):
        see(mem, float(k), 0.0, band({MID: 40.0 - k}))
    assert mem.stats()["bound"] >= 1


def test_seen_clear_twice_in_a_row_forgets_once_does_not():
    mem = bs.BlindStripMemory()
    _bound_ahead(mem)
    see(mem, 9.0, 0.0, band())                     # nothing there now: one clear look
    assert mem.stats()["bound"] >= 1
    see(mem, 9.0, 0.0, band())                     # the same image again: counts once
    assert mem.stats()["bound"] >= 1
    see(mem, 9.5, 0.0, band())                     # another pose: the second
    assert mem.stats()["bound"] == 0


def test_a_hit_between_two_clear_looks_resets_the_count():
    mem = bs.BlindStripMemory()
    _bound_ahead(mem)
    see(mem, 9.0, 0.0, band())
    see(mem, 9.2, 0.0, band({MID: 40.0 - 9.2}))
    see(mem, 9.4, 0.0, band())
    assert mem.stats()["bound"] >= 1


def test_unusable_is_no_evidence_either_way():
    mem = bs.BlindStripMemory()
    _bound_ahead(mem)
    for k in range(5):
        see(mem, 9.0 + 0.1 * k, 0.0, band(unusable=set(range(COLS))))
    assert mem.stats()["bound"] >= 1


def test_moved_away_forgets():
    mem = bs.BlindStripMemory()
    _bound_ahead(mem)
    # Reverse 80 cm in 2 cm steps (no reset): the sock ends > KEEP_CM away.
    for k in range(40):
        mem.points((9.0 - 2.0 * (k + 1), 0.0))
    assert mem.stats()["cells"] == 0
    assert mem.forgot["moved_away"] >= 1


def test_unread_pose_keeps_the_points_where_they_were():
    mem = bs.BlindStripMemory()
    _bound_ahead(mem)
    before = mem.points((9.0, 0.0))
    after = mem.points(None)
    assert np.allclose(before[0], after[0]) and np.allclose(before[1], after[1])
    assert mem.unread == 1


def test_an_odometry_reset_is_not_a_move():
    mem = bs.BlindStripMemory()
    _bound_ahead(mem)
    before = mem.points((9.0, 0.0))[0].copy()
    after = mem.points((-500.0, 170.0))[0]          # a board that rebooted
    assert mem.resets == 1
    assert np.allclose(before, after)
    later = mem.points((-499.0, 170.0))[0]          # and 1 cm on from the new reference
    assert np.allclose(before - 1.0, later)


def test_a_turn_carries_the_points_round_the_body():
    """Heading is clockwise-positive; a point ahead ends on the LEFT (y > 0)
    after a right turn of 90 degrees."""
    mem = bs.BlindStripMemory()
    _bound_ahead(mem)
    xs0, _ = mem.points((9.0, 0.0))
    for deg in range(3, 91, 3):                    # read every 3 degrees, as the vets do
        xs, ys = mem.points((9.0, float(deg)))
    assert mem.resets == 0
    assert np.allclose(np.abs(xs), 0.0, atol=1.5)
    assert np.allclose(ys, xs0, atol=1.5)


def test_an_image_read_late_is_placed_at_the_pose_it_was_taken():
    clock = [0.0]
    mem = bs.BlindStripMemory()
    mem.clock = lambda: clock[0]
    for k in range(10):
        clock[0] = 0.1 * k
        see(mem, float(k), 0.0, band())
    # An image 0.5 s old (taken at w = 4): a thing 30 cm from the lens then.
    clock[0] = 1.0
    for k in range(3):
        see(mem, 10.0, 0.0, band({MID: 30.0 - k * 3.0}), age=0.5)
    xs, _ = mem.points((10.0, 0.0))
    # Placed at w = 5 (0.5 s ago at 10 cm/s), the nearest hit (24 cm from the
    # lens) is 24 + 6.5 - 5 = 25.5 cm ahead now, not 30.5.
    assert len(xs) == 0 or float(np.min(xs)) < 27.0
    assert mem.stats()["cells"] >= 1
    c = next(iter(mem._cells.values()))
    assert c.x < 10.0 + ORIGIN + 30.0 - 3.0


def test_setting_parses_and_refuses_a_typo(monkeypatch):
    monkeypatch.delenv(bs.ENV, raising=False)
    assert bs.setting() is False and bs.resolved(True) is True and bs.resolved(False) is False
    monkeypatch.setenv(bs.ENV, "1")
    assert bs.setting() is True and bs.resolved(False) is True
    monkeypatch.setenv(bs.ENV, "0")
    assert bs.resolved(True) is False
    monkeypatch.setenv(bs.ENV, "yes")
    with pytest.raises(ValueError):
        bs.setting()


def test_the_config_key_is_typed_and_off():
    from config import schema
    assert schema.SafetyConfig().blind_strip_memory is False
    cfg = schema.load_robot_config() if hasattr(schema, "load_robot_config") else None
    if cfg is not None:
        assert cfg.safety.blind_strip_memory is False


# ---------------- through the veto ----------------

class _Remote:
    def vets_moves_on_server(self):
        return True


def test_off_by_default_and_none_on_a_body_the_server_vets(monkeypatch):
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    monkeypatch.delenv(bs.ENV, raising=False)
    robot = MockRobot(build_world("home_first_floor"), render=False)
    assert SafetyController(robot).blind_strip is None
    assert SafetyController(robot, blind_strip_memory=True).blind_strip is not None
    shared = bs.BlindStripMemory()
    a = SafetyController(robot, blind_strip_memory=shared)
    b = SafetyController(robot, blind_strip_memory=shared)
    assert a.blind_strip is shared and b.blind_strip is shared
    remote = type("R", (_Remote, MockRobot), {})(build_world("home_first_floor"), render=False)
    assert SafetyController(remote, blind_strip_memory=True).blind_strip is None


def _bound_controller(points_left):
    """A controller whose memory answers fixed body points (x ahead, y left)."""
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    s = SafetyController(MockRobot(build_world("home_first_floor"), render=False),
                         blind_strip_memory=True)
    P = np.array(points_left, dtype=float).reshape(-1, 2)
    s.blind_strip.points = lambda pose, moving=False: (P[:, 0], P[:, 1])
    return s


def test_a_remembered_point_ahead_binds_forward_and_astern_by_the_corridor():
    s = _bound_controller([(12.65 + 8.0, 2.0)])
    assert s.blind_strip_clearance(+1) == (8.0, "blind_strip_memory")
    assert s.blind_strip_clearance(-1) == (None, "blind_strip_no_target")
    s = _bound_controller([(-(12.65 + 5.0), 0.0)])
    assert s.blind_strip_clearance(-1) == (5.0, "blind_strip_memory")
    s = _bound_controller([(12.65 + 8.0, 11.55 + 3.0 + 1.0)])     # beside the corridor
    assert s.blind_strip_clearance(+1)[0] is None


def test_forward_clearance_takes_the_memory_in_series():
    s = _bound_controller([(12.65 + 4.0, 0.0)])
    room, source = s.forward_clearance()
    assert (room, source) == (4.0, "blind_strip_memory")


def test_a_turn_toward_a_remembered_point_by_a_corner_is_refused_away_is_not():
    # A point 0.8 cm ahead of the front edge, near the front-RIGHT corner
    # (y left, so y < 0): a LEFT turn (CCW, omega > 0) swings that corner
    # forward into it; a RIGHT turn swings it back.
    s = _bound_controller([(12.65 + 0.8, -10.0)])
    assert "blind_strip_memory" in (s.blind_strip_pivot_blocked(+1.0) or "")
    assert s.blind_strip_pivot_blocked(-1.0) is None


def test_a_point_inside_the_front_half_never_holds_a_turn_or_a_reverse():
    s = _bound_controller([(5.0, 0.0)])
    assert s.blind_strip_clearance(+1)[0] == 0.0
    assert s.blind_strip_clearance(-1)[0] is None
    assert s.blind_strip_pivot_blocked(+1.0) is None and s.blind_strip_pivot_blocked(-1.0) is None


def test_a_memory_that_fails_refuses():
    s = _bound_controller([])

    def boom(pose, moving=False):
        raise RuntimeError("x")
    s.blind_strip.points = boom
    assert s.blind_strip_clearance(+1) == (0.0, "blind_strip_failed")
    assert "blind_strip_failed" in s.blind_strip_pivot_blocked(1.0)


# ---------------- 3.431's sweep, a pinned sample (seed 0, development starts) ----------------

def _sample(arm, kind, min_cm, n=6, speed=25):
    from tests import blind_strip_sweep as sweep
    return [sweep.run(arm, float(min_cm), kind, speed, *st) for st in sweep.starts(kind, 0, n)]


@pytest.mark.parametrize("min_cm", [5, 20])
def test_seen_then_blind_reproduces_off_and_holds_on(min_cm):
    off = _sample("OFF", "approach", min_cm) + _sample("OFF", "pivot", min_cm)
    on = _sample("ON", "approach", min_cm) + _sample("ON", "pivot", min_cm)
    assert sum(r["contact"] or r["pushed"] > 0 for r in off) >= 6       # the gap, on dev's code
    assert all(r["seen_before_contact"] for r in off)
    assert sum(r["contact"] for r in on) == 0 and sum(r["pushed"] for r in on) == 0
    assert all(r["plan_done"] for r in on)


def test_a_big_step_across_an_unread_stretch_forgets_everything():
    # Review: a reset between two reads in a row keeps the cells (the body
    # stayed put); the same step across a gap could be a real move, so no
    # frame places them and the memory answers what the band alone would.
    mem = bs.BlindStripMemory()
    _bound_ahead(mem)
    mem.points(None, moving=True)                    # the heading unread, the wheels read
    x, _y = mem.points((9.0, 60.0))                  # then 60 degrees on
    assert len(x) == 0 and mem.stats()["cells"] == 0
    assert mem.forgot["lost_pose"] >= 1
    mem2 = bs.BlindStripMemory()
    _bound_ahead(mem2)
    mem2.points(None, moving=True)
    x, _y = mem2.points((9.0, 3.0))                  # a small step across a gap is a move
    assert len(x) >= 1 and mem2.forgot["lost_pose"] == 0


def test_a_corrective_line_up_the_memory_would_refuse_is_skipped():
    # Review: the dry run before a corrective line-up asks every turn vet,
    # the memory's too, so the room already won is kept.
    s = _bound_controller([(12.65 + 0.8, 10.0)])   # by the front-LEFT corner: a RIGHT turn closes
    s._line_up_turn = lambda need, gains: 20.0       # RIGHT 20
    s.tilt_refusal = lambda verb: None
    s.pivot_scale = lambda omega: (1.0, None)
    s.drop_pivot_blocked = lambda omega: None
    s.stairs_pivot_blocked = lambda omega: None
    ran = []
    s._check_and_execute = lambda *a, **k: ran.append(a) or {}
    assert s._line_up_for_reverse(10.0, corrective=True) == (None, None)
    assert ran == []
    s.blind_strip.points = lambda pose, moving=False: (np.zeros(0), np.zeros(0))
    s._line_up_for_reverse(10.0, corrective=True)
    assert ran


def test_one_frame_read_twice_from_a_moved_pose_is_one_clear_look():
    # Review: on the car the wheel loop and /depth read one depth frame
    # more than once while the wheels move on; numbered, it counts once.
    mem = bs.BlindStripMemory()
    _bound_ahead(mem)
    mem.observe((9.0, 0.0), band(), CENTRES, FOV, 0.0, ORIGIN, MIN_CM, MAX_CM, frame=7)
    mem.observe((9.3, 0.0), band(), CENTRES, FOV, 0.0, ORIGIN, MIN_CM, MAX_CM, frame=7)
    assert mem.stats()["bound"] >= 1
    mem.observe((9.5, 0.0), band(), CENTRES, FOV, 0.0, ORIGIN, MIN_CM, MAX_CM, frame=8)
    assert mem.stats()["bound"] == 0


def test_the_camera_floor_view_bounds_what_is_seen_clear():
    # Review: a real camera's lowest ray meets the floor past its minimum
    # range, so a low thing nearer reads no target. The OAK-D's band says
    # where (`floor_from_cm`), and the controller sees clear only past it;
    # the band's own age and frame number place and count it.
    from tests.test_oakd_depth import GEOM, render
    floor = GEOM.blocks(render())["floor"]
    assert floor["floor_from_cm"] >= floor["min_range_cm"]
    s = _bound_controller([])
    got = {}
    s.blind_strip.observe = lambda *a, **k: got.update(args=a, kw=k)
    s.robot.sensor_age_s = lambda: 0.3
    base = {"min_range_cm": 20.0, "max_range_cm": 150.0}
    s._blind_strip_observe({**base, "floor_from_cm": 26.0, "age_s": 0.05, "frame": 12},
                           band(), FOV, 0.0, ORIGIN)
    assert got["args"][6] == 26.0
    assert got["kw"]["age_s"] == 0.05 and got["kw"]["frame"] == 12
    s._blind_strip_observe(base, band(), FOV, 0.0, ORIGIN)
    assert got["args"][6] == 20.0 and got["kw"]["frame"] is None and got["kw"]["age_s"] == 0.3
    # An edge it cannot read forgets nothing by sight.
    s._blind_strip_observe({**base, "floor_from_cm": float("inf")}, band(), FOV, 0.0, ORIGIN)
    assert got["args"][6] is None and got["args"][7] is None


def test_a_reboot_with_the_wheels_unread_keeps_the_points():
    # Review: a reboot leaves the wheels unread (no motion, 3.34), then
    # restarts the odometers: a re-zero, not a move.
    mem = bs.BlindStripMemory()
    _bound_ahead(mem)
    before = mem.points((9.0, 0.0))[0].copy()
    mem.points(None)                                 # wheels unread
    after = mem.points((-500.0, 170.0))[0]           # the board's new counters
    assert mem.resets == 1 and mem.forgot["lost_pose"] == 0
    assert np.allclose(before, after)


# ---------------- 3.431's counted runs (seed 1), pinned by start ----------------

def _start(kind, i, min_cm, arm="ON", enc=1.0, speed=25):
    from tests import blind_strip_sweep as sweep
    return sweep.run(arm, float(min_cm), kind, speed, *sweep.starts(kind, 1, i + 1)[i], enc)


@pytest.mark.parametrize("kind,min_cm", [("reverse", 5), ("reverse", 20), ("removed", 20),
                                         ("approach-wheels", 5)])
def test_counted_samples_hold_and_drive_on(kind, min_cm):
    # Bars 10, 11 and 14 (met): the first four counted starts, memory on.
    for i in range(4):
        r = _start(kind, i, min_cm)
        assert not r["contact"] and r["pushed"] == 0
        if kind == "removed":
            assert r["after_travel"] >= 30.0
        if kind == "reverse":
            assert r["G_end"] <= 6.0


def test_counted_failures_stay_as_recorded():
    # Bar 10 FAILED: wheel-loop pivot start 22 pushes in both arms (the
    # sock beside the pass spans 1 cm of lens range and never binds).
    on, off = _start("pivot-wheels", 22, 5), _start("pivot-wheels", 22, 5, arm="OFF")
    assert on["pushed"] > 0 and off["pushed"] == on["pushed"] and on["sock_span_cm"] < 5.0
    # Bar 1 FAILED: encoders 5% over, pivot start 36 touches with the memory on.
    assert _start("pivot", 36, 20, enc=1.05)["contact"]
    # M40 (b): a box about 30 cm behind, the sock gone: the memory holds the robot.
    r = _start("removed-behind", 0, 20)
    assert r["after_travel"] < 30.0 and not r["contact"]


def test_the_pose_and_whether_the_wheels_read_come_from_one_wheel_read():
    # Thermos: one read answers both, so a board's first fresh frame cannot
    # land between two reads and call a re-zero a move.
    s = _bound_controller([])
    reads = []
    real = s.robot.get_wheel_state
    s.robot.get_wheel_state = lambda: reads.append(1) or real()
    pose, moving = s._blind_strip_pose()
    assert pose is not None and moving is False and len(reads) == 1
    s.robot.get_odometry = lambda: {"usable": False}
    assert s._blind_strip_pose() == (None, True) and len(reads) == 2
    s.robot.get_wheel_state = lambda: {"usable": False}
    assert s._blind_strip_pose() == (None, False)
