# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.376.A: reversing refused, the Rover's commonest stall, in the simulator
(`docs/plans/ros-alignment/3.376-reverse-refused.md`).

Two halves. The cause, pinned on open floor with the server's own vet:
nav2's BackUp comes right after its Spin, and a spin in place empties the
only room a reverse has on a body whose lidar cannot see astern (the
retrace track and its covered floor), though the floor behind is truly
clear. And the recorded sweep (`evaluations/reverse-refused-376/`), its
verdicts pinned, with one run re-run so a change in behaviour fails here.
"""

import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "evaluations" / "reverse-refused-376"
sys.path.insert(0, str(EVAL))

PERIOD_S = 0.05
TRACK_M = 0.172


def _open_floor():
    from tests.drop_sweep import world_of
    layout = ["#" * 20] + ["#" + "." * 18 + "#" for _ in range(18)] + ["#" * 20]
    return world_of(layout, 10.0, 10.0, 0.0)


def _rover(world):
    from robot.safety import SafetyController
    from tests.tight_home_sweep import rover_mock_class
    robot = rover_mock_class()(world, render=False, exact_verbs=True)
    return robot, SafetyController(robot, 20.0)


def _twist(robot, safety, v, w):
    """One wheel-loop period: the server's vet, then the body moves."""
    from sim.mock_robot import WHEEL_RADIUS_M
    half = w * TRACK_M / 2.0
    left, right, reason = safety.vet_wheel_velocity((v - half) / WHEEL_RADIUS_M,
                                                    (v + half) / WHEEL_RADIUS_M)
    robot.set_wheel_velocity(left, right)
    robot.advance(PERIOD_S)
    safety._retrace_sample()
    return left, right, reason


def _backup(robot, safety, seconds=3.0):
    """nav2's BackUp: 0.05 m/s astern. (cm moved, reasons of refused twists)."""
    w = robot.world
    x0, y0 = w.x, w.y
    reasons = []
    for _ in range(int(seconds / PERIOD_S)):
        left, right, reason = _twist(robot, safety, -0.05, 0.0)
        if not (left or right):
            reasons.append(str(reason))
    return math.hypot(w.x - x0, w.y - y0) * 30.0, reasons


def _drive(robot, safety, metres):
    for _ in range(int(metres / 0.2 / PERIOD_S)):
        _twist(robot, safety, 0.2, 0.0)


def _spin(robot, safety, rad=1.57):
    for _ in range(int(rad / 1.0 / PERIOD_S)):
        _twist(robot, safety, 0.0, 1.0)


def _true_free_cm(world):
    from tests.footprint_sweep import truth
    return truth(world, -1)[0]


def test_backup_straight_back_after_a_straight_drive_moves():
    # The control: nav2 drove 40 cm straight, then backs up. The retrace
    # track (3.224) gives room straight back, and the reverse runs.
    world = _open_floor()
    robot, safety = _rover(world)
    _drive(robot, safety, 0.40)
    moved, _ = _backup(robot, safety)
    assert moved >= 10.0, moved


def test_backup_after_nav2s_spin_is_refused_though_the_floor_behind_is_clear():
    # The cause: the same drive, then nav2's Spin (1.57 rad), then BackUp, as
    # Humble's round robin runs them. Every BackUp twist is refused as
    # `retrace` or `astern_occluded`, with the floor behind truly clear.
    world = _open_floor()
    robot, safety = _rover(world)
    _drive(robot, safety, 0.40)
    _spin(robot, safety)
    free = _true_free_cm(world)
    moved, reasons = _backup(robot, safety)
    assert free >= 20.0, free
    assert moved < 1.0, moved
    assert len(reasons) == 60
    assert all("retrace" in r or "astern_occluded" in r for r in reasons), set(reasons)


def test_backup_after_turning_in_place_only_is_refused_astern_occluded():
    # The Rover's 12-09 mission began with turns in place and almost no
    # travel: a body whose track holds only a spin has no room astern at all.
    world = _open_floor()
    robot, safety = _rover(world)
    _spin(robot, safety)
    _spin(robot, safety)
    free = _true_free_cm(world)
    moved, reasons = _backup(robot, safety)
    assert free >= 20.0, free
    assert moved < 1.0, moved
    assert reasons and all("astern_occluded" in r or "retrace" in r for r in reasons), set(reasons)


def _recorded():
    return json.loads((EVAL / "today.json").read_text())


def test_the_recorded_sweep_reproduces_the_stall():
    # Simulator, 2026-12-12, 40 explore finds on complex_house (the section's
    # Results). Criteria 1-4 met; the numbers as recorded.
    v = _recorded()["verdict"]
    assert v["runs"] == 40 and v["capped"] == 0 and v["contacts"] == 0
    assert (v["c1_backup_twists"], v["c1_astern_refused"]) == (23661, 22530)
    assert v["c1_share"] >= 0.80 and v["c1_met"]
    assert (v["c2_episodes"], v["c2_under_2cm"]) == (459, 435)
    assert v["c2_share"] >= 0.80 and v["c2_met"]
    assert v["c3_runs_with_backup"] == 37 and v["c3_met"]
    assert (v["c4_reverse_verbs"], v["c4_refused_astern"]) == (586, 315)
    assert v["c4_met"] and v["reproduced"]
    # Criterion 5, the cause: most refusals held a robot with clear floor
    # behind it, right after a turn.
    assert (v["c5_refused_episodes"], v["c5_true_free_ge_20cm"], v["c5_turned_ge_10deg"]) == (771, 668, 725)
    # Criterion 6, the progress pair.
    assert v["c6_found"] == 6 and v["c6_stalled_goals"] == 245


def test_one_run_of_the_sweep_still_reproduces_it(monkeypatch):
    # The recorded run 0, re-run in process for its first 60 s of simulated
    # time (the whole 300 s takes about a minute), so a change in the vet or
    # the harness shows here. The retrace track times itself on the wall clock, so the counts
    # vary a little between runs; the shape is pinned, not the numbers.
    import logging
    import sweep
    monkeypatch.setattr(sweep, "LIMIT_S", 60.0)
    logging.disable(logging.WARNING)
    try:
        row = sweep.run_one((0, sweep.starts(1)[0]))
    finally:
        logging.disable(logging.NOTSET)
    assert row["episodes"], "no BackUp episode: the harness no longer provokes nav2's recovery"
    assert row["twists_astern"] / row["twists"] >= 0.80
    assert sum(e["moved_cm"] < 2.0 for e in row["episodes"]) / len(row["episodes"]) >= 0.80
