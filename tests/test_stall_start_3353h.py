# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_stall_start_3353h.py

PLAN-ros-alignment.md 3.353.H: the stall timer starts at the first board
motion, not the first command. Before a verb's first encoder progress the
window is `VERB_START_STALL_S` (1.5 s) from its first command; from the
first progress on it is `VERB_STALL_S` (0.6 s) from the last progress, as
3.35 had it. Both wall-clock paths: `carry_out_verb()` (direct) and
`RosDriveRobot._run()` (drive: ros, the path the 12-08 gym ran).

H1 (the gym's 7 slow starts replayed) needs the desktop's logs:
`evaluations/find-gym-3353/stall_replay.py`, its numbers in the section file.
"""

import threading
import time
from unittest import mock

import pytest

from robot import ros_drive
from robot.interface import VERB_START_STALL_S, VERB_STALL_S, carry_out_verb
from tests.test_stall_and_scrub import _SnaggingWheels

# Wall-clock bars: run in `ready`'s serial timing pass, not beside xdist workers.
_timing = pytest.mark.timing


def test_the_start_window_is_longer_than_the_stall_window():
    assert VERB_START_STALL_S == 1.5
    assert VERB_START_STALL_S > VERB_STALL_S == 0.6


# ---- direct mode: carry_out_verb() on the wall clock ------------------------

class _LateWheels(_SnaggingWheels):
    """Wheels that do not move until `start_after_s`, then turn as commanded
    (a slow start: the command is on its way, the board has not begun)."""

    def __init__(self, start_after_s):
        super().__init__(snag_after_s=1e9)
        self.start_at = time.monotonic() + start_after_s

    def _advance(self):
        now = time.monotonic()
        if now < self.start_at:
            self.at = now
            return
        self.at = max(self.at, self.start_at)
        super()._advance()


def _straight(target=0.10):
    return {"kind": "straight", "left_rad_s": 5.0, "right_rad_s": 5.0,
            "target": target, "wall_clock": True}


@_timing
def test_h2_direct_a_board_that_never_moves_ends_stalled_at_the_cap():
    body = _SnaggingWheels(snag_after_s=0.0)          # never advances
    started = time.monotonic()
    out = carry_out_verb(body, _straight())
    took = time.monotonic() - started
    assert out["ended"] == "stalled", out
    assert "never started" in out["reason"]
    assert VERB_START_STALL_S - 0.05 <= took <= VERB_START_STALL_S + 0.2, took
    assert body.cmd == (0.0, 0.0)


@_timing
def test_h1_direct_a_slow_start_is_not_a_stall():
    body = _LateWheels(start_after_s=1.0)              # past 0.6 s, inside 1.5 s
    out = carry_out_verb(body, _straight())            # 0.5 s of motion once begun
    assert out["ended"] == "complete", out


@_timing
def test_h3_direct_a_verb_that_moved_then_snagged_keeps_the_short_window():
    body = _SnaggingWheels(snag_after_s=0.3)
    out = carry_out_verb(body, _straight(target=0.30))
    ended_at = time.monotonic()
    assert out["ended"] == "stalled", out
    assert "never started" not in out["reason"]
    assert ended_at - body.last_progress_at <= VERB_STALL_S + 0.2


# ---- drive: ros: RosDriveRobot._run() ---------------------------------------

class _Stub:
    """Just what `_run()` uses of a `RosDriveRobot`."""

    def __init__(self):
        self._generation = 1
        self._send_lock = threading.Lock()
        self.sent = []

    def _superseded(self, gen):
        return False

    def _send(self, linear, angular):
        self.sent.append((linear, angular))


def _run_turn(progress_at):
    """A 45-degree RIGHT through `_run()`; `progress_at(elapsed)` is the
    encoders' heading. Returns (stall time or None, done, stub)."""
    stub, log = _Stub(), []
    t0 = time.monotonic()
    with mock.patch.object(ros_drive.logger, "info",
                           side_effect=lambda msg, *a: log.append((time.monotonic() - t0, msg % a))):
        done, _ = ros_drive.RosDriveRobot._run(
            stub, 1, -0.7854, ros_drive.TURN_RATE_RAD_S, ros_drive.MIN_ANGULAR_RAD_S,
            ros_drive.ANGULAR_TOLERANCE_RAD, lambda: progress_at(time.monotonic() - t0),
            linear=False, gain=ros_drive.ANGULAR_GAIN_PER_S)
    stall = next((t for t, m in log if "stalled" in m), None)
    return stall, done, stub


@_timing
def test_h2_ros_a_board_that_never_moves_ends_stalled_at_the_cap():
    stall, done, stub = _run_turn(lambda t: 0.0)
    assert stall is not None
    assert VERB_START_STALL_S - 0.05 <= stall <= VERB_START_STALL_S + 0.2, stall
    assert done == 0.0
    assert stub.sent[-1] == (0.0, 0.0)


@_timing
def test_h1_ros_a_slow_start_is_not_a_stall():
    # No motion for 1.0 s, then 1.2 rad/s: the turn completes.
    stall, done, _ = _run_turn(lambda t: -min(0.7854, max(0.0, t - 1.0) * 1.2))
    assert stall is None
    assert abs(done + 0.7854) <= ros_drive.ANGULAR_TOLERANCE_RAD


@_timing
def test_h3_ros_a_turn_that_moved_then_snagged_keeps_the_short_window():
    # Turns for 0.3 s, then held: the stall is 0.6 s after the last progress.
    stall, done, _ = _run_turn(lambda t: -min(t, 0.3) * 1.2)
    assert stall is not None
    assert 0.3 + VERB_STALL_S - 0.05 <= stall <= 0.3 + VERB_STALL_S + 0.2, stall


@_timing
def test_a_plan_may_keep_the_short_start_window():
    """The settle's floor-rate corrections (`robot/safety.py` `_settle`) pass
    `start_stall_s=VERB_STALL_S`: three of them cannot add 3 x 1.5 s."""
    body = _SnaggingWheels(snag_after_s=0.0)
    started = time.monotonic()
    out = carry_out_verb(body, {**_straight(), "start_stall_s": VERB_STALL_S})
    took = time.monotonic() - started
    assert out["ended"] == "stalled", out
    assert VERB_STALL_S - 0.05 <= took <= VERB_STALL_S + 0.2, took


@_timing
def test_a_blip_the_wrong_way_does_not_end_the_start_window():
    # 0.02 rad the WRONG way (a coast or backlash) at 0.1 s, then nothing:
    # still the 1.5 s window, not 0.6 s from the blip.
    stall, _, _ = _run_turn(lambda t: 0.02 if t > 0.1 else 0.0)
    assert stall is not None
    assert VERB_START_STALL_S - 0.05 <= stall <= VERB_START_STALL_S + 0.2, stall


@_timing
@pytest.mark.parametrize("left,right", [(-5.0, -5.0), (-5.0, 5.0), (5.0, -5.0)])
def test_h1_direct_a_slow_start_backwards_or_turning_is_not_a_stall(left, right):
    """The plan's way is signed per kind (reverse, left, right): a late start
    each way still counts as the first motion."""
    body = _LateWheels(start_after_s=1.0)
    turn = left != right
    plan = {"kind": "turn" if turn else "straight", "left_rad_s": left, "right_rad_s": right,
            "target": 30.0 if turn else 0.10, "wall_clock": True}
    out = carry_out_verb(body, plan)
    assert out["ended"] == "complete", out


class _BlipWheels(_SnaggingWheels):
    """Wheels that slip `blip_rad` the WRONG way at 0.1 s, then never move."""

    def __init__(self, blip_rad):
        super().__init__(snag_after_s=0.0)
        self.blip_at = time.monotonic() + 0.1
        self.blip_rad = blip_rad
        self.blipped = False

    def _advance(self):
        super()._advance()
        if not self.blipped and time.monotonic() >= self.blip_at:
            self.pos[0] += self.blip_rad
            self.pos[1] += self.blip_rad
            self.blipped = True


@_timing
def test_a_blip_the_wrong_way_does_not_end_the_start_window_direct():
    body = _BlipWheels(blip_rad=-0.1)                   # 4 mm backwards, past the 1 mm budge
    started = time.monotonic()
    out = carry_out_verb(body, _straight())             # commanded forwards
    took = time.monotonic() - started
    assert body.blipped
    assert out["ended"] == "stalled" and "never started" in out["reason"], out
    assert VERB_START_STALL_S - 0.05 <= took <= VERB_START_STALL_S + 0.2, took


@_timing
def test_a_blip_the_wrong_way_does_not_end_the_start_window_ros_reverse():
    # A reverse (negative target) through `_run(linear=True)`: 1 cm FORWARD
    # at 0.1 s, then nothing -- still the 1.5 s window.
    stub, log = _Stub(), []
    t0 = time.monotonic()
    with mock.patch.object(ros_drive.logger, "info",
                           side_effect=lambda msg, *a: log.append((time.monotonic() - t0, msg % a))):
        ros_drive.RosDriveRobot._run(
            stub, 1, -0.30, 0.3, ros_drive.MIN_LINEAR_M_S, ros_drive.LINEAR_TOLERANCE_M,
            lambda: 0.01 if time.monotonic() - t0 > 0.1 else 0.0,
            linear=True, gain=ros_drive.LINEAR_GAIN_PER_S)
    stall = next((t for t, m in log if "stalled" in m), None)
    assert stall is not None
    assert VERB_START_STALL_S - 0.05 <= stall <= VERB_START_STALL_S + 0.2, stall
