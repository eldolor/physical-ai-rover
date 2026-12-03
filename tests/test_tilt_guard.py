# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.247: the tilt guard -- the attitude from the board's IMU
(`robot/attitude.py`), the simulated chassis (`sim/chassis_tilt.py`), the
veto and its back-off (`robot/tilt_guard.py`) on every path, and the
recorded sweep's numbers (`evaluations/tilt-3247/summary.json`).
"""

import json
import math
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from robot import server
from robot.attitude import AttitudeEstimator, body_reading, raw_from_body
from robot.hardware_robot import HardwareRobot
from robot.interface import RobotInterface, unusable_attitude
from robot.safety import SafetyController, SafetyViolation
from robot.tilt_guard import BACKING, BACKOFF_M_S, BRAKE_ALLOW_M_PER_M_S, \
    BRAKE_ALLOW_MAX_M, BRAKE_HOLD_S, BRAKE_TRAVEL_M, HOLDING, OFF, TRIP_DROP_M, WATCHING, \
    TiltGuard, dips
from sim.chassis_tilt import BodyParams, ChassisTilt, Terrain, add_bump
from sim.fake_esp32 import FakeEsp32
from sim.grid_world import GridWorld
from sim.maps import build_world
from sim.mock_robot import MockRobot
import tests.rover_geometry as rg

SUMMARY = Path(__file__).resolve().parent.parent / "evaluations" / "tilt-3247" / "summary.json"
G = 9.80665


# ---------------- the attitude from raw counts ----------------

def _raw(pitch_deg, roll_deg, a_fwd=0.0, w_pitch_dps=0.0):
    p, r = math.radians(pitch_deg), math.radians(roll_deg)
    f = ((G * math.sin(p) + a_fwd * math.cos(p)) / G, math.sin(r) * math.cos(p),
         (math.cos(p) * math.cos(r) * G - a_fwd * math.sin(p)) / G)
    return raw_from_body(f, (0.0, -w_pitch_dps, 0.0))


def test_raw_counts_round_trip_in_the_firmwares_units():
    raw = raw_from_body((0.1, -0.2, 0.97), (3.0, -1.5, 0.5))
    assert set(raw) == {"ax", "ay", "az", "gx", "gy", "gz"}
    assert all(isinstance(v, int) for v in raw.values())
    assert raw["az"] == round(0.97 * 8192)                  # /8192 per g (3.26)
    f, w = body_reading(raw)
    assert f == pytest.approx((0.1, -0.2, 0.97), abs=2e-4)
    assert w == pytest.approx((3.0, -1.5, 0.5), abs=0.07)   # /16.4 per deg/s


@pytest.mark.parametrize("pitch,roll", [(0, 0), (-10, 0), (0, 8), (-10, 8), (6, -5)])
def test_a_still_chassis_reads_its_tilt_within_half_a_degree(pitch, roll):
    est = AttitudeEstimator()
    for i in range(20):
        est.update(_raw(pitch, roll), i * 0.05)
    got = est.reading(0.95, 0.5)
    assert got["usable"]
    assert got["pitch_deg"] == pytest.approx(pitch, abs=0.5)
    assert got["roll_deg"] == pytest.approx(roll, abs=0.5)


def test_braking_is_not_read_as_the_nose_lifting():
    """The wheels' own deceleration comes off the forward reading."""
    est = AttitudeEstimator()
    v = 0.6
    for i in range(40):
        t = i * 0.05
        v = max(0.0, 0.6 - 0.5 * t)
        a = -0.5 if v > 0 else 0.0
        est.update(_raw(0, 0, a_fwd=a), t, v)
    assert abs(est.reading(1.95, 0.5)["pitch_deg"]) < 0.5


def test_the_gyro_carries_a_fast_dip_the_accelerometer_lags():
    est = AttitudeEstimator()
    for i in range(10):
        est.update(_raw(0, 0), i * 0.05)
    # 0.1 s of a 100 deg/s nose-down rate, with the accelerometer still level.
    est.update(_raw(0, 0, w_pitch_dps=-100), 0.55)
    est.update(_raw(0, 0, w_pitch_dps=-100), 0.60)
    assert est.reading(0.60, 0.5)["pitch_deg"] < -7.0


def test_no_gravity_is_no_attitude_and_stale_is_unusable():
    est = AttitudeEstimator()
    zeros = {k: 0 for k in ("ax", "ay", "az", "gx", "gy", "gz")}
    assert est.update(zeros, 0.0) is False                # a bench board: no IMU
    assert est.reading(0.0, 0.5) == unusable_attitude()
    est.update(_raw(0, 0), 1.0)
    assert est.reading(1.2, 0.5)["usable"]
    assert est.reading(1.6, 0.5) == unusable_attitude()   # older than stale_after_s


def test_the_interface_default_is_honest():
    class Bare(RobotInterface):
        def drive_forward(self, *a): ...
        def reverse(self, *a): ...
        def turn_left(self, *a): ...
        def turn_right(self, *a): ...
        def stop(self): ...
        def look_left(self): ...
        def look_right(self): ...
        def look_center(self): ...
        def get_distance(self): ...
        def get_camera_frame(self): ...
    att = Bare().get_attitude()
    assert att == unusable_attitude() and att["usable"] is False and att["pitch_deg"] is None


# ---------------- the simulated chassis ----------------

def _flat(n=10):
    w = GridWorld(["." * n for _ in range(5)], {"room": set()})
    w.bumps = []
    return w


def test_level_floor_reads_level_and_costs_nothing():
    robot = MockRobot(_flat(), render=False)
    robot.set_wheel_velocity(5.0, 5.0)
    for _ in range(60):
        robot.advance(0.05)        # 3 s: the start's pitch has died away
    att = robot.get_attitude()
    assert att["usable"] and abs(att["pitch_deg"]) < 0.5 and abs(att["roll_deg"]) < 0.1


def test_a_book_under_the_rear_wheels_tips_the_nose_down():
    w = _flat()
    add_bump(w, (1.5, 0.0), (1.5, 1.5), 0.06, 0.03)          # across, under the rear axle only
    ch = ChassisTilt(BodyParams())
    t = Terrain(w)
    x = 1.20
    while x < 1.5 + 0.0855:                                    # roll on until the rear axle is on it
        x += 0.001
        ch.step(0.01, t, x, 0.75, 0.0, 0.1)
    for _ in range(200):
        ch.step(0.01, t, x, 0.75, 0.0, 0.0)
    pitch = math.degrees(ch.pitch)
    assert -16.0 < pitch < -6.0, pitch                         # nose down, springs taking some


def test_the_front_wheels_over_an_edge_dip_the_nose():
    w = _flat()
    w.layout = ["....." + "vvvvv" for _ in range(5)]          # the edge at x = 1.5 m
    ch = ChassisTilt(BodyParams())
    t = Terrain(w)
    for _ in range(100):
        ch.step(0.01, t, 1.40, 0.75, 0.0, 0.0)                # front axle at 1.4855: on the floor
    assert abs(math.degrees(ch.pitch)) < 0.1
    for _ in range(100):
        ch.step(0.01, t, 1.45, 0.75, 0.0, 0.0)                # front axle 3.55 cm past it
    assert math.degrees(ch.pitch) < -2.0


def test_a_centre_of_mass_off_the_middle_axle_starts_settled():
    for cx in (-0.02, 0.02):
        ch = ChassisTilt(BodyParams(com_x_m=cx))
        p0 = ch.pitch
        for _ in range(200):
            ch._substep(0.002, Terrain(_flat()), 1.0, 0.75, 0.0, True)
        assert ch.pitch == pytest.approx(p0, abs=math.radians(0.05))


def test_a_soft_edge_rises_over_its_bevel_and_a_hard_one_at_once():
    """3.315: a carpet's tapered edge (`bevel_m`)."""
    w = _flat()
    add_bump(w, (0.0, 1.0), (3.0, 1.0), 0.40, 0.015, "carpet", bevel_m=0.03)
    add_bump(w, (0.0, 2.0), (3.0, 2.0), 0.40, 0.015, "carpet")
    t = Terrain(w)
    assert t.height(1.0, 0.79) == 0.0
    assert t.height(1.0, 0.815) == pytest.approx(0.0075)     # half way up the taper
    assert t.height(1.0, 0.85) == pytest.approx(0.015)
    assert t.height(1.0, 1.185) == pytest.approx(0.0075)     # and down the far one
    assert t.height(1.0, 1.81) == pytest.approx(0.015)       # hard: full height at the lip


def test_a_world_may_set_its_drops_depth():
    """3.315's C3: a 15 cm stair; a world that says nothing (or None) keeps
    20 cm; read when asked, so a depth set after the terrain is built holds,
    and 0 is a flush cell, not the default (review)."""
    w = _flat()
    w.layout = ["....." + "vvvvv" for _ in range(5)]
    t = Terrain(w)
    assert t.height(1.6, 0.75) == pytest.approx(-0.20)
    w.drop_depth_m = None
    assert t.height(1.6, 0.75) == pytest.approx(-0.20)
    w.drop_depth_m = 0.15
    assert t.height(1.6, 0.75) == pytest.approx(-0.15)
    w.drop_depth_m = 0.0
    assert t.height(1.6, 0.75) == 0.0


def test_a_taper_wider_than_half_the_strip_is_refused():
    w = _flat()
    with pytest.raises(ValueError):
        add_bump(w, (0.0, 1.0), (3.0, 1.0), 0.04, 0.015, "carpet", bevel_m=0.03)


def test_a_wheel_on_a_slope_rests_on_the_slope_and_on_a_step_at_its_corner():
    """3.315: the support between two samples is the floor's own height at
    the point found, so a slope (a soft edge) adds nothing past the profile,
    and a step's corner is exact (the old rule's answer, unchanged)."""
    ch = ChassisTilt(BodyParams())
    r = ch.p.wheel_r_m

    def exact(t, hx):
        return max(t.height(hx + u, 0.75) + math.sqrt(max(0.0, r * r - u * u))
                   for u in (-r + 2 * r * k / 20000 for k in range(20001)))
    soft, hard = _flat(), _flat()
    add_bump(soft, (1.6, 0.0), (1.6, 1.5), 0.20, 0.015, "carpet", bevel_m=0.03)   # x 1.5-1.7
    add_bump(hard, (1.6, 0.0), (1.6, 1.5), 0.20, 0.015, "carpet")
    for hx in (1.47, 1.49, 1.505, 1.515, 1.53, 1.55):
        t = Terrain(hard)
        assert ch._support(t, hx, 0.75, 1.0, 0.0, r) == pytest.approx(exact(t, hx), abs=2e-5)
        # On the slope the disc is sampled every 5 mm: never above the
        # profile, and within 0.2 mm under it.
        t = Terrain(soft)
        got, want = ch._support(t, hx, 0.75, 1.0, 0.0, r), exact(t, hx)
        assert want - 2e-4 <= got <= want + 1e-6, (hx, got, want)


# ---------------- the guard on a stand-in body ----------------

class Body:
    """Attitude and wheels set by the test."""

    def __init__(self):
        self.att = {"usable": True, "pitch_deg": 0.0, "roll_deg": 0.0,
                    "pitch_rate_dps": 0.0, "roll_rate_dps": 0.0, "age_s": 0.0}
        self.pos = 0.0
        self.t = 0.0
        self.v = 0.0                    # the applied (standing) command, m/s

    def get_attitude(self):
        return dict(self.att)

    def get_wheel_state(self):
        r = self.pos / 0.04
        w = self.v / 0.04
        return {"usable": True, "left": {"position_rad": r, "velocity_rad_s": w},
                "right": {"position_rad": r, "velocity_rad_s": w},
                "wheel_radius_m": 0.04, "track_width_m": 0.172}

    def clock(self):
        return self.t


def _dip_deg(drop_m):
    return -math.degrees(math.asin(drop_m / rg.HALF_BASE_M))


def _guard():
    b = Body()
    return b, TiltGuard(b, clock=b.clock)


def test_the_dip_is_a_corner_wheels_drop():
    front, rear = dips(_dip_deg(0.01), 0.0, rg.HALF_TRACK_M, rg.AXLES_X_M)
    assert front == pytest.approx(0.01) and rear == pytest.approx(-0.01)
    front, rear = dips(0.0, 5.0, rg.HALF_TRACK_M, rg.AXLES_X_M)                              # one side down: both ends' corners
    assert front == pytest.approx(rear) and front > 0.007


def test_a_front_dip_trips_forward_and_a_rear_dip_does_not():
    b, g = _guard()
    assert g.update(1) == WATCHING
    b.att["pitch_deg"] = -_dip_deg(TRIP_DROP_M * 1.5)        # nose UP: the rear dips
    assert g.update(1) == WATCHING
    b.att["pitch_deg"] = _dip_deg(TRIP_DROP_M * 1.5)         # nose down
    assert g.update(1) == BACKING and g.trips == 1


def test_reversing_trips_on_the_tail_dipping():
    b, g = _guard()
    g.update(-1)
    b.att["pitch_deg"] = -_dip_deg(TRIP_DROP_M * 1.5)
    assert g.update(-1) == BACKING and g.last_trip["end"] == "rear"


# ---- 3.315: the climb latch (steps up) ----

def _roll_deg(side_m):
    """The roll that puts a corner `side_m` below the centre's level."""
    return math.degrees(math.asin(side_m / rg.HALF_TRACK_M))


def test_a_climb_does_not_trip_the_tail_on_a_pivot_but_a_tail_dropping_past_it_does():
    b, g = _guard()
    g.update(1)
    b.att["pitch_deg"] = -_dip_deg(0.012)        # the nose 1.2 cm up: a carpet's edge
    assert g.update(1) == WATCHING and g.climb_latched()
    assert g.update(0) == WATCHING              # dev: the tail "dips" 1.2 cm, a trip
    assert g.rear_drop == pytest.approx(0.0, abs=1e-6)
    b.att["pitch_deg"] = -_dip_deg(0.012 + TRIP_DROP_M * 1.2)    # the tail really going down
    assert g.update(0) == BACKING and g.last_trip["end"] == "rear"


def test_the_leading_ends_pitch_is_never_softened_by_a_climb():
    b, g = _guard()
    g.update(1)
    b.att["pitch_deg"] = -_dip_deg(0.012)
    g.update(1)
    assert g.climb_latched()
    b.att["pitch_deg"] = _dip_deg(TRIP_DROP_M * 1.2)             # the nose below level
    assert g.update(1) == BACKING and g.last_trip["end"] == "front"


def test_a_lip_under_one_side_is_no_dip_but_the_other_side_dropping_past_it_is():
    b, g = _guard()
    g.update(1)
    b.att["roll_deg"] = _roll_deg(0.0075)        # one side up a 1.5 cm lip: dev reads 0.75 cm
    assert g.update(1) == WATCHING and g.climb_latched()
    assert g.front_drop == pytest.approx(0.0, abs=1e-6)
    # The other side's corner going down by the trip, past the lip's roll,
    # nose down with it (the corner leading over a slanted edge).
    b.att["roll_deg"] = _roll_deg(0.0075 + 0.004)
    b.att["pitch_deg"] = _dip_deg(0.003)
    assert g.update(1) == BACKING and g.last_trip["end"] == "front"
    assert g.last_trip["drop_cm"] == pytest.approx(0.7, abs=0.02)


def test_a_nose_down_is_never_a_climb():
    """A roll that comes with the leading end's centre down is a corner
    going over: no latch, judged as on dev."""
    b, g = _guard()
    g.update(1)
    b.att["pitch_deg"] = _dip_deg(0.0035)
    b.att["roll_deg"] = _roll_deg(0.003)
    assert g.update(1) == BACKING and not g.climb_latched()


def test_a_roll_on_a_pivot_latches_only_with_both_ends_level():
    b, g = _guard()
    g.update(0)
    b.att["roll_deg"] = _roll_deg(0.0075)
    assert g.update(0) == WATCHING and g.climb_latched()
    b2, g2 = _guard()
    g2.update(0)
    b2.att["roll_deg"] = _roll_deg(0.0075)
    b2.att["pitch_deg"] = _dip_deg(0.0025)       # a corner going over pitches it: no latch
    assert g2.update(0) == BACKING and not g2.climb_latched()


def test_the_latch_expires_by_travel_by_time_and_on_a_clear_or_a_trip():
    b, g = _guard()
    g.update(1)
    b.att["pitch_deg"] = -_dip_deg(0.012)
    g.update(1)
    b.att["pitch_deg"] = 0.0
    b.v = 0.1
    for _ in range(40):                          # 40 cm driven, level: no new climb
        b.pos += 0.01
        b.t += 0.1
        g.update(1)
    assert not g.climb_latched()
    b.att["pitch_deg"] = -_dip_deg(0.012)
    g.update(1)
    assert g.climb_latched()
    b.att["pitch_deg"] = 0.0
    b.t += 10.5                                  # standing: time
    g.observe()
    assert not g.climb_latched()
    b.att["pitch_deg"] = -_dip_deg(0.012)
    g.update(1)
    b.att["pitch_deg"] = _dip_deg(TRIP_DROP_M * 1.5)
    g.update(1)                                  # a trip ends it
    assert g.trips == 1 and not g.climb_latched()


# ---- 3.276: the braking allowance ----

def _drive_then(b, g, v_from, v_to, direction, dip_end, drop_m, travel_m=0.0):
    """Drive at `v_from` for 1 s (the guard reading every 50 ms), change the
    applied command to `v_to`, travel `travel_m`, then dip `dip_end` by
    `drop_m` and read once with `direction`."""
    b.v = v_from
    for _ in range(20):
        g.update(direction)
        b.t += 0.05
        b.pos += v_from * 0.05
    b.v = v_to
    b.pos += travel_m
    b.t += 0.1
    deg = _dip_deg(drop_m)
    b.att["pitch_deg"] = deg if dip_end == "front" else -deg
    return g.update(direction)


def test_a_braking_dip_does_not_trip_and_the_same_dip_at_a_steady_speed_does():
    # The Rover, 2026-12-01: a forward clamp stops the wheels, the nose
    # reads 0.82 cm, the driver is still asking forward.
    b, g = _guard()
    assert _drive_then(b, g, 0.3, 0.0, 1, "front", 0.0082) == WATCHING
    assert g.front_allow == pytest.approx(BRAKE_ALLOW_MAX_M)
    b, g = _guard()                                          # no speed change: an edge
    assert _drive_then(b, g, 0.3, 0.3, 1, "front", 0.0082) == BACKING
    assert g.last_trip["allow_cm"] == 0.0


def test_the_allowance_is_in_proportion_and_capped():
    b, g = _guard()                                          # 0.1 m/s change: 0.3 cm more
    assert _drive_then(b, g, 0.2, 0.1, 1, "front", TRIP_DROP_M + 0.002) == WATCHING
    b, g = _guard()
    assert _drive_then(b, g, 0.2, 0.1, 1, "front", TRIP_DROP_M + 0.0035) == BACKING
    b, g = _guard()                                          # 0.6 m/s: capped at 0.9 cm more
    assert _drive_then(b, g, 0.3, -0.3, 1, "front",
                       TRIP_DROP_M + BRAKE_ALLOW_MAX_M + 0.0005) == BACKING


def test_reversing_stopped_allows_the_tail_and_only_the_tail():
    b, g = _guard()                                          # a reverse stopped: the rear
    assert _drive_then(b, g, -0.3, 0.0, -1, "rear", 0.0075) == WATCHING
    assert g.rear_allow > 0 and g.front_allow == 0.0
    b, g = _guard()                                          # a forward stop allows no rear
    assert _drive_then(b, g, 0.3, 0.0, -1, "rear", 0.0075) == BACKING
    b, g = _guard()                                          # nor a reverse stop the front
    assert _drive_then(b, g, -0.3, 0.0, 1, "front", 0.0075) == BACKING


def test_the_allowance_ends_after_its_time_and_its_travel():
    b, g = _guard()
    _drive_then(b, g, 0.3, 0.0, 1, "front", 0.0)
    b.t += BRAKE_HOLD_S + 0.1                                # standing past the window
    b.att["pitch_deg"] = _dip_deg(0.0075)
    assert g.update(1) == BACKING
    b, g = _guard()                                          # a slowdown that drives on
    assert _drive_then(b, g, 0.3, 0.1, 1, "front", 0.0075,
                       travel_m=BRAKE_TRAVEL_M + 0.005) == BACKING


def test_a_jittering_command_earns_no_allowance():
    # Review (3.276): nav2's twists wobble; a wobble is not a brake.
    b, g = _guard()
    for i in range(40):
        b.v = 0.30 if i % 2 else 0.27
        g.update(1)
        b.t += 0.05
        b.pos += b.v * 0.05
    assert g.front_allow == 0.0 and g.rear_allow == 0.0


def test_a_brake_after_a_slowdown_is_judged_on_the_recent_drop():
    # Review (3.276): 0.3 -> 0.2 m/s held 10 cm, then a clamp stops it.
    b, g = _guard()
    _drive_then(b, g, 0.3, 0.2, 1, "front", 0.0)
    for _ in range(10):
        g.update(1)
        b.t += 0.05
        b.pos += 0.01
    b.v = 0.0
    b.t += 0.05
    b.att["pitch_deg"] = _dip_deg(0.0075)
    assert g.update(1) == WATCHING
    assert g.front_allow == pytest.approx(BRAKE_ALLOW_M_PER_M_S * 0.2)


def test_coasting_to_a_halt_does_not_use_the_travel_but_a_pivot_does():
    b, g = _guard()
    _drive_then(b, g, 0.3, 0.0, 1, "front", 0.0)
    b.pos += 0.06                              # the chassis rolls on under a zero command
    g.observe()
    b.t += 0.05
    assert g.front_allow > 0
    b.v = 0.0
    g.observe()
    pivot = Body.get_wheel_state

    def turning(self=b):                       # a pivot: the wheels turn opposite ways
        w = pivot(self)
        w["left"] = dict(w["left"], velocity_rad_s=-2.5, position_rad=-self.pos / 0.04)
        w["right"] = dict(w["right"], velocity_rad_s=2.5)
        return w
    b.get_wheel_state = turning
    g.update(0)
    b.pos += BRAKE_TRAVEL_M + 0.005
    b.t += 0.05
    g.update(0)
    b.att["pitch_deg"] = _dip_deg(0.0075)
    b.t += 0.05
    assert g.update(0) == BACKING


def test_a_resume_after_a_stop_ends_the_allowance():
    # 3.276 amendment 2 (C4 run 1: stop-then-resume at an edge fell more).
    b, g = _guard()
    _drive_then(b, g, 0.3, 0.0, 1, "front", 0.0)
    assert g.front_allow > 0                                 # stopped: allowed
    b.v = 0.05                                               # the resume
    b.t += 0.05
    b.att["pitch_deg"] = _dip_deg(0.0075)
    assert g.update(1) == BACKING and g.last_trip["allow_cm"] == 0.0


def test_confirm_keeps_the_allowance_for_a_held_clamp_and_drops_it_on_a_resume():
    # 3.276.C: the final vetted speed decides (C4 run 2's first resume tick).
    b, g = _guard()
    assert _drive_then(b, g, 0.3, 0.0, 1, "front", 0.0075) == WATCHING
    assert g.confirm(0.0) is None and g.state == WATCHING        # the clamp still holds
    why = g.confirm(0.05)                                         # the resume
    assert g.state == BACKING and "on a resume" in why
    assert g.last_trip["end"] == "front" and g.last_trip["allow_cm"] == 0.0
    assert g.last_trip["resume"] is True and g.last_trip["allow_withdrawn_cm"] > 0
    b, g = _guard()                                               # a slowdown held: kept
    assert _drive_then(b, g, 0.3, 0.1, 1, "front", 0.0075) == WATCHING
    assert g.confirm(0.1) is None and g.state == WATCHING
    b, g = _guard()                                               # a reverse resumed: the rear
    assert _drive_then(b, g, -0.3, 0.0, -1, "rear", 0.0075) == WATCHING
    assert g.confirm(-0.05) and g.last_trip["end"] == "rear"
    b, g = _guard()                                               # review: a reverse slowing
    assert _drive_then(b, g, 0.0, -0.3, -1, "front", 0.0075) == WATCHING   # nose dips on it
    b.v = -0.1
    assert g.front_allow > 0 and g.confirm(-0.1) is None and g.state == WATCHING
    b, g = _guard()                                               # under the trip: nothing
    assert _drive_then(b, g, 0.3, 0.0, 1, "front", 0.004) == WATCHING
    assert g.confirm(0.3) is None and g.state == WATCHING


def test_a_resume_through_vet_wheel_velocity_is_judged_without_the_allowance():
    robot, safety = _sim()
    w = 0.3 / 0.04
    for _ in range(20):
        robot.set_wheel_velocity(*safety.vet_wheel_velocity(w, w)[:2])
        robot.advance(0.05)
    robot.set_wheel_velocity(0.0, 0.0)                            # stopped
    safety.tilt.observe()
    robot.advance(0.05)
    _tip(robot, 0.0075)                                           # the braking dip
    safety.tilt.observe()
    assert safety.tilt.state == WATCHING and safety.tilt.front_allow > 0
    slow = 0.05 / 0.04
    left, right, why = safety.vet_wheel_velocity(slow, slow)      # the resume
    assert (left, right) == (0.0, 0.0) and "on a resume" in why
    assert safety.tilt.state == BACKING


def test_a_straight_verb_after_a_braking_stop_is_judged_as_a_resume():
    robot, safety = _sim()
    w = 0.3 / 0.04
    for _ in range(20):
        robot.set_wheel_velocity(*safety.vet_wheel_velocity(w, w)[:2])
        robot.advance(0.05)
    robot.set_wheel_velocity(0.0, 0.0)
    safety.tilt.observe()
    robot.advance(0.05)
    _tip(robot, 0.0075)
    assert "on a resume" in safety.tilt_refusal("FORWARD")
    assert safety.tilt.state == BACKING


def test_no_wheels_no_allowance():
    b, g = _guard()
    b.get_wheel_state = lambda: {"usable": False}
    b.v = 0.3
    g.update(1)
    b.t += 0.1
    b.att["pitch_deg"] = _dip_deg(0.0075)
    assert g.update(1) == HOLDING and g.trips == 1 and g.front_allow == 0.0   # no travel: holds


def test_backing_allows_only_a_slow_straight_retreat_then_holds():
    b, g = _guard()
    g.update(1)
    b.att["pitch_deg"] = _dip_deg(0.02)
    g.update(1)
    assert g.limit(0.3, 0.0)[:2] == (0.0, 0.0)                # forward refused
    assert g.limit(0.0, 1.0)[:2] == (0.0, 0.0)                # turning refused
    v, w, why = g.limit(-0.4, 0.5)
    assert v == -BACKOFF_M_S and w == 0.0 and "backing" in why
    assert g.backoff_command(b.get_wheel_state()) == (-BACKOFF_M_S / 0.04,) * 2
    b.pos = -(g.backoff_m - 0.005)
    assert g.limit(-0.05, 0.0)[:2] == (0.0, 0.0) and g.state == HOLDING
    assert g.limit(-0.05, 0.0)[:2] == (0.0, 0.0)              # holding: nothing
    assert g.refuses_verb()
    assert g.clear()["cleared"] and g.state == WATCHING
    b.att["pitch_deg"] = 0.0
    assert g.limit(0.3, 0.0)[0] == 0.3


def test_a_back_off_the_reverse_vet_refuses_holds_in_time():
    b, g = _guard()
    g.update(1)
    b.att["pitch_deg"] = _dip_deg(0.02)
    g.update(1)
    b.t = 9.0
    g.update(-1)
    assert g.limit(-0.05, 0.0)[:2] == (0.0, 0.0) and g.state == HOLDING
    assert "time allowed" in g.last_trip["held"]


def test_a_persons_stop_ends_the_back_off():
    b, g = _guard()
    g.update(1)
    b.att["pitch_deg"] = _dip_deg(0.02)
    g.update(1)
    assert g.clear()["cleared"] is False and g.state == BACKING       # not while backing
    assert g.stop_backoff("pressed Stop") and g.state == HOLDING


def test_no_imu_is_off_and_a_quiet_imu_refuses_straight_moves():
    b, g = _guard()
    b.att = unusable_attitude()
    assert g.update(1) == OFF and g.limit(0.3, 0.0) == (0.3, 0.0, None)
    b.att = {"usable": True, "pitch_deg": 0.0, "roll_deg": 0.0}
    g.update(1)
    b.att = unusable_attitude()
    b.t = 1.0
    v, w, why = g.limit(0.3, 0.5)
    assert v == 0.0 and w == 0.5 and why.startswith("tilt_unusable")


def test_the_baseline_follows_a_ramp_slowly_and_freezes_on_a_dip():
    b, g = _guard()
    g.update(1)
    for i in range(1, 200):
        b.t = i * 0.05
        b.att["pitch_deg"] = min(3.0, i * 0.005)             # a ramp, slowly
        g.update(1)
    assert g.state == WATCHING and g.base_pitch == pytest.approx(min(3.0, 199 * 0.005), abs=0.6)


# ---------------- the safety layer's paths ----------------

def _sim(drop=False):
    rows = ["#" * 12] + ["#" + "." * 10 + "#" for _ in range(10)] + ["#" * 12]
    world = GridWorld(rows, {"room": set()})
    world.x, world.y, world.theta = 5.5, 5.5, 0.0
    robot = MockRobot(world, render=False, drop_sensor=False)
    safety = SafetyController(robot, 20.0)
    safety.tilt = TiltGuard(robot)
    safety.tilt.observe()              # level, standing: as the wheel loop's idle ticks
    return robot, safety


def _tip(robot, drop_m=0.02):
    robot.get_attitude = lambda: {"usable": True, "pitch_deg": _dip_deg(drop_m), "roll_deg": 0.0,
                                  "pitch_rate_dps": 0.0, "roll_rate_dps": 0.0, "age_s": 0.0}


def test_vet_wheel_velocity_clamps_on_a_trip():
    robot, safety = _sim()
    w = 0.2 / 0.04
    assert safety.vet_wheel_velocity(w, w)[2] is None
    _tip(robot)
    left, right, why = safety.vet_wheel_velocity(w, w)
    assert (left, right) == (0.0, 0.0) and "tilt" in why
    left, right, why = safety.vet_wheel_velocity(-w, -w)
    assert left == pytest.approx(-BACKOFF_M_S / 0.04) and "tilt" in why


def test_a_verb_is_refused_once_tripped():
    robot, safety = _sim()
    _tip(robot)
    safety.vet_wheel_velocity(5.0, 5.0)                       # trips
    for action in ("FORWARD", "REVERSE", "LEFT", "RIGHT"):
        with pytest.raises(SafetyViolation, match="tilt"):
            safety.check_and_execute(action)


def test_a_dip_mid_verb_ends_it():
    robot, safety = _sim()
    calls = {"n": 0}
    real = robot.get_attitude

    def later():
        calls["n"] += 1
        if calls["n"] > 4:
            return {"usable": True, "pitch_deg": _dip_deg(0.02), "roll_deg": 0.0}
        return real()
    robot.get_attitude = later
    x0 = robot.world.x
    try:
        safety.check_and_execute("FORWARD", speed=50, duration=2.0)
    except SafetyViolation as e:      # only if it was cut before the verb's minimum
        assert "tilt" in str(e)
    assert (robot.world.x - x0) * 30 < 15.0                   # cut short, not 60 cm
    assert safety.tilt.state in (BACKING, HOLDING) and safety.tilt.trips == 1


def test_no_guard_means_no_change():
    robot, safety = _sim()
    safety.tilt = None
    _tip(robot)
    assert safety.vet_wheel_velocity(5.0, 5.0) == (5.0, 5.0, None)


# ---------------- T7: the board ----------------

def test_the_fake_boards_imu_reaches_hardware_robot_within_half_a_degree():
    world = build_world("scaled_house")
    world.bumps = []
    body = MockRobot(world, render=False)
    x, y = world.x * 0.3, world.y * 0.3
    th = world.theta
    # A strip under the rear axle and the left side: nose down and left up.
    back = (x - 0.0855 * math.cos(th), y - 0.0855 * math.sin(th))
    left = (math.sin(th), -math.cos(th))
    add_bump(world, (back[0] - 0.2 * left[0], back[1] - 0.2 * left[1]),
             (back[0] + 0.2 * left[0], back[1] + 0.2 * left[1]), 0.05, 0.02)
    board = FakeEsp32(body)
    robot = HardwareRobot(board.path, sensors=body)
    try:
        end = time.monotonic() + 3.0
        while time.monotonic() < end:
            time.sleep(0.1)
        att = robot.get_attitude()
        truth = body.chassis.truth()
        assert att["usable"], robot.feedback_status()
        assert truth["pitch_deg"] < -3.0
        assert att["pitch_deg"] == pytest.approx(truth["pitch_deg"], abs=0.5)
        assert att["roll_deg"] == pytest.approx(truth["roll_deg"], abs=0.5)
        assert 0.0 <= att["age_s"] <= 0.2
        assert robot.feedback_status()["imu_frames"] > 10
    finally:
        robot.close()
        board.close()
    time.sleep(0.6)
    assert robot.get_attitude()["usable"] is False              # stale frames: unusable


# ---------------- T6: every path through the robot server ----------------

@pytest.fixture
def tilt_server(monkeypatch):
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setenv("SIM_MAP", "scaled_house")
    real_get_robot, built = server.get_robot, {}

    def placed(*a, **kw):
        robot = real_get_robot(*a, **kw)
        built["robot"] = robot
        return robot
    monkeypatch.setattr(server, "get_robot", placed)

    def make():
        app = server.create_app()
        return app, built["robot"]
    return make


def _inner(robot):
    return getattr(robot, "inner", robot)


def test_every_path_is_refused_after_a_trip_five_of_five(tilt_server):
    w = 0.2 / 0.04
    outcomes = {}
    app, robot = tilt_server()
    c = TestClient(app)
    app.state.tilt_guard.observe()     # level, standing (the wheel loop's idle ticks)
    assert c.get("/health").json()["tilt"]["state"] == "watching"
    _tip(_inner(robot))
    r = c.post("/action", json={"action": "FORWARD"}, headers={"x-driver": "brain"}).json()
    outcomes["action-brain"] = r.get("reason") == "safety_distance" and "tilt" in r["detail"]
    tilt = c.get("/health").json()["tilt"]
    outcomes["tripped"] = tilt["state"] in ("backing", "holding") and tilt["trips"] == 1
    for driver in ("twin-dpad",):
        r = c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w},
                   headers={"x-driver": driver}).json()
        outcomes[f"wheels-{driver}"] = (r.get("reason") == "tilt" or (
            r.get("applied") == {"left_rad_s": 0.0, "right_rad_s": 0.0}
            and "tilt" in (r.get("clamped") or ""))) or r
    r = c.post("/action", json={"action": "FORWARD"}, headers={"x-driver": "twin-dpad"}).json()
    outcomes["action-dpad"] = r.get("reason") == "safety_distance" and "tilt" in r["detail"]
    # nav2's actuator, on its own server (one autonomous writer at a time).
    app2, robot2 = tilt_server()
    c2 = TestClient(app2)
    app2.state.tilt_guard.observe()
    _tip(_inner(robot2))
    r = c2.post("/wheels", json={"left_rad_s": w, "right_rad_s": w}, headers={"x-driver": "ros"}).json()
    outcomes["wheels-ros"] = (r.get("applied") == {"left_rad_s": 0.0, "right_rad_s": 0.0}
                              and "tilt" in (r.get("clamped") or "")) or r
    assert all(v is True for v in outcomes.values()), outcomes


def test_the_wheel_loop_trips_backs_away_and_holds(tilt_server):
    """The fifth path, on wall-clock time: a standing command the loop
    re-vets; the trip, the server's own back-off, the hold, the clear."""
    app, robot = tilt_server()
    inner = _inner(robot)
    w = 0.1 / 0.04
    with TestClient(app) as c:
        c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w}, headers={"x-driver": "twin-dpad"})
        time.sleep(0.3)
        pos0 = inner.get_wheel_state()["left"]["position_rad"]
        _tip(inner)
        end = time.monotonic() + 8.0
        while time.monotonic() < end and c.get("/health").json()["tilt"]["state"] != "holding":
            c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w},
                   headers={"x-driver": "twin-dpad"})
            time.sleep(0.1)
        tilt = c.get("/health").json()["tilt"]
        assert tilt["state"] == "holding", tilt
        backed = (pos0 - inner.get_wheel_state()["left"]["position_rad"]) * 0.04
        assert 0.10 <= backed <= 0.20, backed
        r = c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w},
                   headers={"x-driver": "twin-dpad"}).json()
        assert r.get("applied") == {"left_rad_s": 0.0, "right_rad_s": 0.0} and "tilt" in r["clamped"]
        assert c.post("/safety/tilt/clear", headers={"x-driver": "brain"}).status_code == 403
        inner.get_attitude = type(inner).get_attitude.__get__(inner)
        r = c.post("/safety/tilt/clear", headers={"x-driver": "twin-dpad"}).json()
        assert r["cleared"] and r["tilt"]["state"] == "watching"
        r = c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w},
                   headers={"x-driver": "twin-dpad"}).json()
        assert r["applied"]["left_rad_s"] > 0
        c.post("/stop")


def test_a_persons_stop_during_the_back_off_holds(tilt_server):
    app, robot = tilt_server()
    inner = _inner(robot)
    with TestClient(app) as c:
        time.sleep(0.2)                # the idle ticks learn level
        _tip(inner)
        c.post("/wheels", json={"left_rad_s": 2.5, "right_rad_s": 2.5}, headers={"x-driver": "twin-dpad"})
        assert c.get("/health").json()["tilt"]["state"] == "backing"
        c.post("/stop", headers={"x-driver": "twin-dpad"})
        tilt = c.get("/health").json()["tilt"]
        assert tilt["state"] == "holding" and "Stop" in tilt["last_trip"]["held"]


# ---------------- the recorded sweep ----------------

def _summary():
    return json.loads(SUMMARY.read_text())


def test_the_recorded_sweep_is_the_guard_as_shipped():
    s = _summary()
    assert s["trip_drop_cm"] == pytest.approx(TRIP_DROP_M * 100)
    assert not s["quick"]


def test_the_recorded_numbers_hold_where_they_were_met():
    """Pinned as recorded (3.247.A): what was met stays met, and what
    FAILED is pinned at its number, so a regression either way shows."""
    s = _summary()
    t3 = s["T3"]
    assert t3["backed_13_to_17cm"] == t3["tripped_not_fallen"]
    assert t3["held_refuses_all"] == t3["tripped_not_fallen"] >= 400
    assert t3["forward_after_clear"][0] == t3["forward_after_clear"][1]
    assert s["T4"]["level_floor_false_stops"] == 0 and s["T4"]["level_floor_minutes"] >= 59.0
    assert s["T5"]["identical"] == s["T5"]["missions"] == 10 and s["T5"]["trips"] == 0
    # FAILED as recorded: no band clean on the nominal body at 0.5 m/s^2
    # braking; 0.05 m/s clean from 1.0 m/s^2; the corner never caught.
    assert s["T1"]["highest_clean_band_straight_nominal"] is None
    assert s["T1_braking"]["1.0"]["highest_clean_band_nominal"] == 0.05
    assert all(d["falls"] == d["runs"] for b in s["T1"]["corner"].values() for d in b.values())
    assert s["T4"]["worst_nominal_up_to_0.3_per_10_min"] == 60.0


# ---------------- 3.315: floor edges (recorded) ----------------

EDGES = SUMMARY.parent.parent / "tilt-edges-3315"


def _edges(name):
    return json.loads((EDGES / name).read_text())


def test_3315_the_before_run_is_dev_as_recorded_by_3247_and_3276():
    """3.315.A's before run on dev (C2's baseline) equals the records it
    is judged against: 3.247's T1-T5 as 3.276 left them, and 3.276's C4."""
    before = _edges("before/summary.json")
    after_3276 = json.loads((SUMMARY.parent.parent / "tilt-brake-3276" / "after"
                             / "summary.json").read_text())
    for k in ("T1", "T1_braking", "T2", "T3", "T4", "T5"):
        assert before[k] == after_3276[k], k
    brake = _edges("before/brake.json")["summary"]
    assert brake["C4_total"] == {"runs": 3584, "falls": 1467}
    assert brake["C2_total"] == {"runs": 720, "trips": 0}


def test_3315_a_later_trip_costs_falls_at_a_real_edge():
    """Option 1 on data (`options.py`): 3.247's T1 and T2 rows, the same
    seeds, falls per cell. The 0.6 cm control equals the before run; every
    later trip adds falls (C2 FAILED for any of them)."""
    t = _edges("options.json")["totals"]
    assert t["0.6"]["falls"] == 879 and t["0.6"]["cells_worse_than_0.6"] == 0
    assert (t["0.8"]["falls"], t["0.8"]["cells_worse_than_0.6"]) == (924, 13)
    assert (t["0.9"]["falls"], t["0.9"]["cells_worse_than_0.6"]) == (949, 16)
    assert (t["1.3"]["falls"], t["1.3"]["cells_worse_than_0.6"]) == (1029, 29)


def test_3315_floor_steps_on_dev_as_recorded():
    """C1's rows on dev (`before/c1.json`, one seed per cell: `--quick`):
    NOT met (the bar is 0 trips at steps <= 1.5 cm), pinned at its number."""
    s = _edges("before/c1.json")["summary"]
    assert s["quick"] and s["runs"] == 3840
    assert (s["trips_le_1.5cm"], s["runs_le_1.5cm"], s["trips_2.0cm"]) == (1012, 3072, 578)
    h = s["by_height"]
    assert h["1.5cm down"]["tripped"] == 384 and h["1.0cm down"]["tripped"] == 357
    assert h["0.3cm up"]["tripped"] == h["0.3cm down"]["tripped"] == 0


def test_3315_the_stairwell_on_dev_as_recorded():
    """C3's baseline: the cells dev catches in every run are the bar."""
    s = _edges("before/c3.json")["summary"]
    assert (s["runs"], s["falls"]) == (768, 324)
    assert len(s["cells_all_caught"]) == 102


def test_3315_a_step_down_reads_as_a_drop_until_its_wheels_land():
    """The finding (`trace.py`), re-run live: the same body, speed and noise
    seed straight onto a 20 cm drop and off a 1.5 cm carpet give the guard
    the same front dip (within 0.01 cm), sample for sample, until the step's
    wheels land; the step itself then reads past 0.8 cm. So a rule that lets
    the step pass trips at the drop no sooner than a plain trip at 0.8 cm
    would -- which already costs falls (above)."""
    import importlib.util
    import sys
    path = list(sys.path)
    try:                                    # trace.py puts the repo root on sys.path
        spec = importlib.util.spec_from_file_location("trace3315", EDGES / "trace.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path[:] = path
    _, cliff = mod.trace(("cliff", 0, "nominal", 0.1, 0, 1))
    _, step = mod.trace(("down", 0.015, "nominal", 0.1, 0, 1))
    same = 0
    for a, b in zip(cliff, step):
        if abs(a[2] - b[2]) > 0.01:
            break
        same += 1
    assert same < len(cliff), "the drop and the step never parted"
    assert cliff[same][2] > step[same][2]               # the drop keeps falling
    assert 0.8 <= max(r[2] for r in step) < 1.0         # the step settles, past 0.8 cm
    first_08 = next((i for i, r in enumerate(cliff) if r[2] >= 0.8), None)
    assert first_08 is not None and first_08 <= same    # a 0.8 cm trip is no later
