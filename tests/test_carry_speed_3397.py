# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_carry_speed_3397.py

`PLAN-ros-alignment.md` 3.397: what `HardwareRobot._travel_now_m()` carries
the last frame forward on. The board's `L`/`R` count the edges of one ~10 ms
loop, so a steady 0.202 m/s wheel reads 0.150, 0.187 or 0.225; on the fork's
tenth-millimetre odometers the host carries on the speed they moved over the
last frame interval, unless the board's figure says the speed changed inside
it (`CARRY_AGREE_M_S`, `CARRY_STEADY_M_S`, `CARRY_MIN_DT_S`). Stock frames carry on `L`/`R` as before.

The frames are fed straight to the reader's handler, so nothing here is timed.
"""

import os

import pytest

from robot import hardware_robot
from robot.hardware_robot import HardwareRobot

V = 0.202                         # m/s, the wheels' true speed
QUANTIZED = (0.187, 0.225, 0.150, 0.187, 0.225, 0.187)   # what one loop's edges read
DT_MS = 50
AGE_S = 0.05


@pytest.fixture
def robot():
    master, slave = os.openpty()
    r = HardwareRobot(os.ttyname(slave))
    yield r
    r.close()
    os.close(master)


def fork_frames(speeds, v=V, start_ms=1000, moved=None):
    """A pivot's frames: left back, right ahead. Each frame's `L`/`R` from
    `speeds`; the odometers at `v` throughout, or at `moved[k]` over the
    interval ending at frame k."""
    out = []
    travel = 0.0
    for k, s in enumerate(speeds):
        if k:
            travel += (v if moved is None else moved[k]) * DT_MS / 1000
        tenth = int(travel * 10000)
        out.append({"T": 1001, "L": -s, "R": s, "odl": -tenth // 100, "odr": tenth // 100,
                    "odlt": -tenth, "odrt": tenth, "ms": start_ms + DT_MS * k})
    return out


def carried(r, monkeypatch):
    """How far `_travel_now_m()` carries each wheel past the last frame, at AGE_S."""
    monkeypatch.setattr(r, "_frame_age_s", lambda: AGE_S)
    now = r._travel_now_m()
    at = r._travel_m()
    return [now[i] - at[i] for i in range(2)]


def test_a_steady_fork_wheel_is_carried_on_its_odometers_speed(robot, monkeypatch):
    for f in fork_frames(QUANTIZED):
        robot._on_base_feedback(f)
    assert robot.fork_frames == len(QUANTIZED)
    left, right = carried(robot, monkeypatch)
    # The last frame's L/R read 0.187: carried on that, 0.75 mm short a wheel.
    assert right == pytest.approx(V * AGE_S, abs=0.0002), right
    assert left == pytest.approx(-V * AGE_S, abs=0.0002), left


def test_every_quantized_reading_is_carried_the_same(robot, monkeypatch):
    """Whichever edge count the last loop read, the carry is the odometers'."""
    seen = []
    for k, f in enumerate(fork_frames(QUANTIZED * 2)):
        robot._on_base_feedback(f)
        if k >= 2:          # the first interval has none before it to hold against
            seen.append(carried(robot, monkeypatch)[1])
    assert max(seen) - min(seen) < 0.0003, seen


def test_a_speed_change_inside_the_interval_keeps_the_boards_figure(robot, monkeypatch):
    """The board read zero edges in its last loop although the odometers moved:
    the wheels stopped inside the interval. Nothing is carried."""
    frames = fork_frames(QUANTIZED)
    last = dict(frames[-1], L=0.0, R=0.0)
    for f in frames[:-1] + [last]:
        robot._on_base_feedback(f)
    assert carried(robot, monkeypatch) == [0.0, 0.0]


def test_a_ramp_keeps_the_boards_figure(robot, monkeypatch):
    """A start that ramps inside the band: the odometers' 0.075 average of an
    interval that ended at 0.150 is not carried, and neither is the next."""
    speeds = [0.0, 0.0, 0.150, 0.187]
    moved = [0.0, 0.0, 0.075, 0.170]
    seen = []
    for f in fork_frames(speeds, moved=moved):
        robot._on_base_feedback(f)
        seen.append(carried(robot, monkeypatch)[1])
    assert seen[2] == pytest.approx(0.150 * AGE_S) and seen[3] == pytest.approx(0.187 * AGE_S), seen


def test_a_slow_stop_is_not_carried(robot, monkeypatch):
    """At 0.06 m/s, under the band: the board's zero still ends the carry."""
    speeds = [0.06] * 5 + [0.0]
    for f in fork_frames(speeds, v=0.06):
        robot._on_base_feedback(f)
    assert carried(robot, monkeypatch) == [0.0, 0.0]


def test_a_start_from_rest_carries_the_boards_figure(robot, monkeypatch):
    """The board counted edges in its last loop; the odometers have not moved
    yet: the board's figure, as before 3.397."""
    speeds = [0.0, 0.0, 0.0, 0.038]
    for f in fork_frames(speeds, moved=[0.0] * 4):
        robot._on_base_feedback(f)
    assert carried(robot, monkeypatch) == pytest.approx([-0.038 * AGE_S, 0.038 * AGE_S])


def test_the_agreement_band_holds_the_quantized_readings_and_not_a_stop():
    per_edge = hardware_robot.math.pi * 0.08 / 660 / 0.010     # m/s, one edge in a 10 ms loop
    assert hardware_robot.CARRY_AGREE_M_S > per_edge
    assert all(abs(q - V) <= hardware_robot.CARRY_AGREE_M_S for q in QUANTIZED)
    assert V > hardware_robot.CARRY_AGREE_M_S


def test_stock_frames_carry_on_the_boards_speed(robot, monkeypatch):
    """Centimetre odometers give no speed worth the name: L/R as before."""
    for k, s in enumerate(QUANTIZED):
        cm = int(V * DT_MS / 1000 * k * 100)
        robot._on_base_feedback({"T": 1001, "L": s, "R": s, "odl": cm, "odr": cm})
    assert robot.fork_frames == 0
    assert carried(robot, monkeypatch) == pytest.approx([QUANTIZED[-1] * AGE_S] * 2)


def test_a_rebooted_fork_board_carries_on_the_boards_speed(robot, monkeypatch):
    """The clock went backwards: the interval is unknown, so is its speed."""
    frames = fork_frames(QUANTIZED)
    for f in frames:
        robot._on_base_feedback(f)
    robot._on_base_feedback({"T": 1001, "L": 0.187, "R": 0.187, "odl": 0, "odr": 0,
                             "odlt": 0, "odrt": 0, "ms": 5})
    assert robot.board_reboots == 1
    assert carried(robot, monkeypatch) == pytest.approx([0.187 * AGE_S] * 2)


# ---------- each guard decides a case on its own (the review of round 2) ----------

def _last_carry(robot, monkeypatch, speeds, moved, dt_ms=DT_MS):
    out, travel = [], 0.0
    for k, s in enumerate(speeds):
        if k:
            travel += moved[k] * dt_ms / 1000
        tenth = int(round(travel * 10000))
        out.append({"T": 1001, "L": -s, "R": s, "odl": -tenth // 100, "odr": tenth // 100,
                    "odlt": -tenth, "odrt": tenth, "ms": 1000 + dt_ms * k})
    for f in out:
        robot._on_base_feedback(f)
    return carried(robot, monkeypatch)[1] / AGE_S


def test_the_interval_before_must_move_the_same_way(robot, monkeypatch):
    """A reversal: the interval before went back, this one forward. Steady and
    in the band, so only the sign of the interval before refuses it."""
    got = _last_carry(robot, monkeypatch, [0.0, -0.04, 0.04], [0.0, -0.005, 0.005])
    assert got == pytest.approx(0.04), got


@pytest.mark.parametrize("moved,carry", [(0.185, 0.185), (0.175, 0.187)])
def test_a_slowdown_past_the_steady_band_keeps_the_boards_figure(robot, monkeypatch, moved, carry):
    """0.200 then 0.185 (0.015, held) is carried; 0.200 then 0.175 (0.025) is
    a slowdown, and the board's 0.187 is kept. Both are inside the agreement band."""
    got = _last_carry(robot, monkeypatch, [0.2, 0.2, 0.2, 0.187], [0.0, 0.2, 0.2, moved])
    assert got == pytest.approx(carry, abs=0.003), got


@pytest.mark.parametrize("board,carry", [(0.150, 0.202), (0.135, 0.135)])
def test_the_agreement_band_decides_alone(robot, monkeypatch, board, carry):
    """Steady at 0.202 on the odometers: the board's 0.150 (0.052 off) is
    noise, its 0.135 (0.067 off) a change."""
    got = _last_carry(robot, monkeypatch, [0.2, 0.2, 0.2, board], [0.0, 0.202, 0.202, 0.202])
    assert got == pytest.approx(carry, abs=0.003), got


def test_a_short_interval_gives_no_speed(robot, monkeypatch):
    """Frames 10 ms apart: two 0.1 mm buckets over that are no speed."""
    got = _last_carry(robot, monkeypatch, [0.2, 0.2, 0.2, 0.187], [0.0, 0.2, 0.2, 0.2], dt_ms=10)
    assert got == pytest.approx(0.187), got


def test_this_interval_must_move_the_boards_way(robot, monkeypatch):
    """The odometers went back a little while the board reads forward: steady,
    in the band, and the interval before agreed; only this interval's sign refuses it."""
    got = _last_carry(robot, monkeypatch, [0.0, 0.03, 0.03], [0.0, 0.005, -0.01])
    assert got == pytest.approx(0.03), got


def test_a_long_interval_gives_no_speed(robot, monkeypatch):
    """Frames 150 ms apart (two lost): their average is no speed for now."""
    got = _last_carry(robot, monkeypatch, [0.2, 0.2, 0.2, 0.187], [0.0, 0.2, 0.2, 0.2], dt_ms=150)
    assert got == pytest.approx(0.187), got
