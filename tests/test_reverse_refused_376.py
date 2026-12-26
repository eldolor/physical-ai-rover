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


def _sweep():
    """The harness under a name of its own: many evaluation folders ship a
    `sweep.py` (review)."""
    import importlib.util
    if "sweep_376" not in sys.modules:
        spec = importlib.util.spec_from_file_location("sweep_376", EVAL / "sweep.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["sweep_376"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["sweep_376"]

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


@pytest.mark.timing
def test_backup_straight_back_after_a_straight_drive_moves():
    # Timing: the retrace track is timed on the wall clock (GAP_S 0.5 s), so a
    # stall between samples under load drops it (review).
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
    assert v["track_drops"] == {} and v["episodes_without_twists"] == 0
    assert (v["c1_backup_twists"], v["c1_astern_refused"]) == (23801, 22726)
    assert v["c1_share"] >= 0.80 and v["c1_met"]
    assert (v["c2_episodes"], v["c2_under_2cm"]) == (460, 437)
    assert v["c2_share"] >= 0.80 and v["c2_met"]
    assert v["c3_runs_with_backup"] == 37 and v["c3_met"]
    assert (v["c4_reverse_verbs"], v["c4_refused_astern"]) == (575, 324)
    assert v["c4_met"] and v["reproduced"]
    # Criterion 5, the cause: most refusals held a robot with clear floor
    # behind it, right after a turn.
    assert (v["c5_refused_episodes"], v["c5_true_free_ge_20cm"], v["c5_turned_ge_10deg"]) == (782, 694, 726)
    # Criterion 6, the progress pair.
    assert v["c6_found"] == 6 and v["c6_stalled_goals"] == 277


@pytest.mark.timing
def test_one_run_of_the_sweep_still_reproduces_it(monkeypatch):
    # The recorded run 0, re-run in process for its first 60 s of simulated
    # time (the whole 300 s takes about a minute), so a change in the vet or
    # the harness shows here. The retrace track times itself on the wall clock, so the counts
    # vary a little between runs; the shape is pinned, not the numbers.
    import logging
    sweep = _sweep()
    monkeypatch.setattr(sweep, "LIMIT_S", 60.0)
    logging.disable(logging.WARNING)
    try:
        row = sweep.run_one((0, sweep.starts(1)[0]))
    finally:
        logging.disable(logging.NOTSET)
    assert row["episodes"], "no BackUp episode: the harness no longer provokes nav2's recovery"
    assert row["twists"] > 0, "BackUp episodes opened but no reverse twist was ever sent"
    assert row["twists_astern"] / row["twists"] >= 0.80
    assert sum(e["moved_cm"] < 2.0 for e in row["episodes"]) / len(row["episodes"]) >= 0.80


def _arm_376b(name):
    return json.loads((EVAL / f"{name}-376b.json").read_text())["verdict"]


def test_step_b_recorded_arms():
    # 3.376.B (the section's "Step B results"): simulator, 2026-12-20, 40
    # explore finds per arm on complex_house with the mast cast. Criteria 1,
    # 2, 3 (any step) and 5 FAILED; 3 (backing up) and 4 met. The seen-floor
    # code is not merged (the user, 2026-12-21); the numbers as recorded.
    today, c, b2 = _arm_376b("today"), _arm_376b("C"), _arm_376b("B2")
    for v in (today, c, b2):
        assert v["runs"] == 40 and v["capped"] == 0 and v["track_drops"] == {}
    assert (today["b1_free_ge_30cm_episodes"], today["b1_under_2cm"]) == (344, 322)
    assert (c["b1_free_ge_30cm_episodes"], c["b1_under_2cm"]) == (325, 167)
    assert not c["b1_met"]
    assert (today["b2_reverse_verbs"], today["b2_refused_astern"]) == (589, 344)
    assert (c["b2_reverse_verbs"], c["b2_refused_astern"]) == (554, 388)
    assert not c["b2_met"]
    assert c["b3_rev_steps"] == 6949 and c["b3_rev_min_gap_cm"] >= 1.0
    assert c["b3_rev_contact_steps"] == {"plane": 0, "low": 0}
    assert c["b3_contact_steps"] == {"plane": 4807, "low": 0}
    assert today["b3_contact_steps"] == {"plane": 3666, "low": 0}
    assert (c["b4_seen_cells_checked"], c["b4_seen_cells_bad"]) == (147786, 0)
    assert (c["c6_found"], c["c6_stalled_goals"]) == (4, 255)
    assert (today["c6_found"], today["c6_stalled_goals"]) == (4, 248)
    assert (b2["b1_free_ge_30cm_episodes"], b2["b1_under_2cm"], b2["c6_found"]) == (707, 621, 8)
    assert (today["b3reach_refused_episodes"], today["b3reach_line_up_available"]) == (457, 124)
