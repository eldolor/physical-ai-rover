# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_sim_stall_windows_3402.py

PLAN-ros-alignment.md 3.402.B: an in-process plan that carries
`sim_stall_windows` keeps the wall clock's two stall windows on SIMULATED
time (the sum of `advance()` steps): `VERB_START_STALL_S` before its first
progress, `VERB_STALL_S` from its last progress after. A plan without it
keeps the exact check ("the body did not move" after one step). No MuJoCo,
no wall clock: a fake body on its own simulated clock.
"""

import pytest

from robot.interface import (VERB_MAX_REASON, VERB_MAX_S, VERB_PERIOD_S,
                             VERB_START_STALL_S, VERB_STALL_S, VERB_TURN_STEP_DEG,
                             RobotInterface, carry_out_verb)


class _SimWheels(RobotInterface):
    """Wheels on a simulated clock: still until `start_at`, then turning as
    commanded until `stop_at`, then still however hard they are driven."""

    def __init__(self, start_at=0.0, stop_at=1e9):
        self.t = 0.0
        self.start_at, self.stop_at = start_at, stop_at
        self.cmd = (0.0, 0.0)
        self.pos = [0.0, 0.0]
        self.last_progress_t = None

    def advance(self, dt):
        t0, t1 = self.t, self.t + dt
        lo, hi = max(t0, self.start_at), min(t1, self.stop_at)
        if hi > lo and any(self.cmd):
            self.pos[0] += self.cmd[0] * (hi - lo)
            self.pos[1] += self.cmd[1] * (hi - lo)
            self.last_progress_t = hi
        self.t = t1

    def set_wheel_velocity(self, left, right):
        self.cmd = (left, right)
        return {}

    def get_wheel_state(self):
        return {"usable": True,
                "left": {"position_rad": self.pos[0], "velocity_rad_s": self.cmd[0]},
                "right": {"position_rad": self.pos[1], "velocity_rad_s": self.cmd[1]},
                "wheel_radius_m": 0.04, "track_width_m": 0.172}

    # the rest of the contract, unused here
    def drive_forward(self, speed=50, duration=0.5): return {}
    def reverse(self, speed=50, duration=0.5): return {}
    def turn_left(self, angle=90): return {}
    def turn_right(self, angle=90): return {}
    def stop(self): return {}
    def look_left(self): return {}
    def look_right(self): return {}
    def look_center(self): return {}
    def get_camera_frame(self): return {"image": b"", "media_type": "image/jpeg"}
    def get_distance(self): return 200.0


def _straight(target=0.10, windows=True):
    plan = {"kind": "straight", "left_rad_s": 5.0, "right_rad_s": 5.0,
            "target": target, "wall_clock": False}
    return {**plan, "sim_stall_windows": True} if windows else plan


def _turn(target=90.0, windows=True):
    plan = {"kind": "turn", "left_rad_s": 10.0, "right_rad_s": -10.0,
            "target": target, "wall_clock": False}
    return {**plan, "sim_stall_windows": True} if windows else plan


def test_without_the_flag_the_exact_check_is_unchanged():
    """A first step that moves nothing ends the verb at once, as before."""
    body = _SimWheels(start_at=0.3)
    out = carry_out_verb(body, _straight(windows=False))
    assert out["ended"] == "stalled" and out["reason"] == "the body did not move", out
    assert body.t <= VERB_PERIOD_S + 1e-9
    assert body.cmd == (0.0, 0.0)


def test_a_body_that_never_moves_ends_stalled_at_the_start_window():
    body = _SimWheels(start_at=1e9)
    out = carry_out_verb(body, _straight())
    assert out["ended"] == "stalled", out
    assert "never started" in out["reason"]
    assert VERB_START_STALL_S <= body.t <= VERB_START_STALL_S + VERB_PERIOD_S + 1e-9, body.t
    assert body.cmd == (0.0, 0.0)


@pytest.mark.parametrize("plan", [_straight(), _turn()], ids=["straight", "turn"])
def test_a_late_start_completes(plan):
    body = _SimWheels(start_at=0.3)
    out = carry_out_verb(body, plan)
    assert out["ended"] == "complete", out
    assert out["done"] == pytest.approx(plan["target"], abs=1e-6)


def test_a_turn_starting_just_inside_the_window_still_has_periods_left():
    """A turn advances less than VERB_PERIOD_S a period (VERB_TURN_STEP_DEG
    at the plan's rate): the budget is simulated time, so the start window
    is all there, however short the steps."""
    rate_deg_s = 20.0 * 0.04 / 0.172 * 180 / 3.141592653589793
    assert VERB_TURN_STEP_DEG / rate_deg_s < VERB_PERIOD_S     # the case this pins
    body = _SimWheels(start_at=VERB_START_STALL_S - 0.1)
    out = carry_out_verb(body, _turn())
    assert out["ended"] == "complete", out


def test_a_body_that_moves_then_stops_dead_ends_at_the_stall_window():
    body = _SimWheels(stop_at=0.2)
    out = carry_out_verb(body, _straight(target=0.50))
    assert out["ended"] == "stalled", out
    assert "never started" not in out["reason"]
    assert VERB_STALL_S <= body.t - body.last_progress_t <= VERB_STALL_S + VERB_PERIOD_S + 1e-9
    assert body.cmd == (0.0, 0.0)


def test_a_vet_that_shrinks_every_step_still_ends_stalled_not_timeout():
    """Code review, 3.402: a limit handing out a sliver of each period (a
    pivot slowed near a wall) must not run the loop out before the start
    window; the body never moves, so the verb ends 'stalled'."""
    body = _SimWheels(start_at=1e9)
    out = carry_out_verb(body, _turn(), limit=lambda amount: (amount * 0.01, "slowed"))
    assert out["ended"] == "stalled", out
    assert "never started" in out["reason"]
    assert VERB_START_STALL_S <= body.t <= VERB_START_STALL_S + VERB_PERIOD_S + 1e-9, body.t


def test_a_verb_is_capped_at_verb_max_s_of_simulated_time():
    """Code review, 3.402: the wall clock's VERB_MAX_S, on simulated time."""
    body = _SimWheels()
    out = carry_out_verb(body, _straight(target=10.0))      # 50 s at 0.2 m/s
    assert out["ended"] == "timeout" and out["reason"] == VERB_MAX_REASON, out
    assert VERB_MAX_S <= body.t <= VERB_MAX_S + VERB_PERIOD_S + 1e-9, body.t
    assert body.cmd == (0.0, 0.0)
