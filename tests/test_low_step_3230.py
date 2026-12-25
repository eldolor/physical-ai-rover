# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.230.B: the simulator's low step (`sim/mock_robot.py` `low_steps`,
`SIM_LOW_STEP`). A low cell marked as a step holds a push under its
`hold_below_m_s` and lets one at or above it across; a turn is never held.

B1 (off by default, nothing moves) is the rest of the suite and the frozen
references, unedited. B2 and B3 are `tests/low_step_sweep.py`; B4 is
`evaluations/mat-stall-3230/held_baseline.py --steps inf`. The recorded
runs are `evaluations/mat-stall-3230/b-low-step.json` and
`b4-steps-inf.json`, pinned here; a seeded part of each is re-run."""

import json
import math
import os

import pytest

from sim.grid_world import GridWorld
from sim.mock_robot import (HOLD_BELOW_M_S, TRACK_WIDTH_M, WHEEL_RADIUS_M, MockRobot,
                            low_step_setting)
from tests import low_step_sweep as sweep
from tests.stop_distance import RECORDED_CM, SHIPPED_CM

EVAL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "evaluations", "mat-stall-3230")
ROOM = ["#" * 12] + ["#" + "." * 10 + "#" for _ in range(10)] + ["#" * 12]


def _load(name):
    with open(os.path.join(EVAL, name)) as fh:
        return json.load(fh)


def _room(steps, height=0.02, slip=False):
    w = GridWorld(ROOM, {"r": set()}, objects={(7, 5): "mat"}, object_heights={"mat": height})
    w.x, w.y, w.theta = 5.5, 5.5, 0.0      # facing east; the chassis meets the mat at x 6.5
    return w, MockRobot(w, render=False, low_steps=steps, slip_low=slip)


def _push(r, v, seconds):
    r.set_wheel_velocity(v / WHEEL_RADIUS_M, v / WHEEL_RADIUS_M)
    for _ in range(int(seconds / 0.05)):
        r.advance(0.05)
    r.set_wheel_velocity(0.0, 0.0)


# ---------------- the switch ----------------

def test_off_unless_asked(monkeypatch):
    monkeypatch.delenv("SIM_LOW_STEP", raising=False)
    assert MockRobot(GridWorld(ROOM, {"r": set()}), render=False).low_steps is None
    monkeypatch.setenv("SIM_LOW_STEP", "1")
    assert MockRobot(GridWorld(ROOM, {"r": set()}), render=False).low_steps == HOLD_BELOW_M_S
    assert MockRobot(GridWorld(ROOM, {"r": set()}), render=False, low_steps=False).low_steps is None
    monkeypatch.delenv("SIM_LOW_STEP")
    assert MockRobot(GridWorld(ROOM, {"r": set()}), render=False,
                     low_steps=True).low_steps == HOLD_BELOW_M_S


def test_the_setting_is_read_or_refused():
    assert low_step_setting(None) is None and low_step_setting("") is None
    assert low_step_setting("0") is None and low_step_setting("off") is None
    assert low_step_setting("on") == HOLD_BELOW_M_S
    assert low_step_setting("inf") == math.inf
    assert low_step_setting("0.25") == 0.25
    for bad in ("fast", "-0.1", "nan"):
        with pytest.raises(ValueError):
            low_step_setting(bad)
    with pytest.raises(ValueError):
        MockRobot(GridWorld(ROOM, {"r": set()}), render=False, low_steps={(1, 1): 0.0})


def test_the_placeholder_sits_inside_a2s_range():
    # 3.230.A2: held at 0.03 m/s, crossed at setpoints up to 0.30 m/s.
    assert 0.03 < HOLD_BELOW_M_S < 0.30


# ---------------- the model ----------------

def test_a_creep_is_held_and_its_encoders_stop():
    for slip in (False, True):                              # a step ignores 3.263's slip
        w, r = _room(0.10, slip=slip)
        _push(r, 0.03, 15.0)
        assert w.x < 7.0 - 0.3 and r.step_crossings == 0
        assert r.step_hold_s > 4.0
        assert r.get_odometry()["distance_m"] == pytest.approx((w.x - 5.5) * 0.3, abs=1e-6)
        assert r.slip_m == 0.0


def test_a_push_at_or_above_the_threshold_crosses():
    for v in (0.10, 0.30):
        w, r = _room(0.10)
        _push(r, v, 4.0 / v * 0.3)                          # four cells' travel
        assert w.x > 8.0 + 0.3 and r.step_crossings == 1 and r.step_hold_s == 0.0


def test_on_the_step_a_slow_push_carries_on():
    w, r = _room(0.10)
    _push(r, 0.30, 1.3)                                     # onto it, and stop there
    assert w.footprint_overlaps(w.x, w.y, solid=frozenset({(7, 5)}), walls=False)
    x = w.x
    _push(r, 0.03, 10.0)
    assert w.x > x + 0.5 and r.step_crossings == 1


def test_a_turn_at_the_lip_is_not_held():
    w, r = _room(0.10)
    _push(r, 0.03, 15.0)
    assert r.step_hold_s > 0.0
    th = w.theta
    r.set_wheel_velocity(-2.0, 2.0)
    for _ in range(10):
        r.advance(0.05)
    turned = math.degrees(th - w.theta)
    assert turned == pytest.approx(math.degrees(2 * 2.0 * WHEEL_RADIUS_M / TRACK_WIDTH_M * 0.5), rel=1e-6)


def test_a_step_that_never_yields_and_a_tall_thing_both_hold():
    w, r = _room(math.inf)
    _push(r, 0.6, 3.0)
    assert w.x < 7.0 - 0.3 and r.step_crossings == 0
    w, r = _room(0.10, height=0.5)                          # a tall thing is no step
    _push(r, 0.6, 3.0)
    assert w.x < 7.0 - 0.3 and r.step_hold_s == 0.0


def test_a_dict_names_its_own_steps():
    w, r = _room({(7, 5): 0.05})
    _push(r, 0.08, 6.0)
    assert r.step_crossings == 1
    w, r = _room({(1, 1): 0.05})                            # the mat is no step: held
    _push(r, 0.6, 3.0)
    assert w.x < 7.0 - 0.3 and r.step_hold_s == 0.0


# ---------------- B2, B3: the sweeps ----------------

def test_b2_recorded_200_of_200():
    v = _load("b-low-step.json")["mock"]["verdict"]
    assert v["approaches"] == 200 and v["agree"] == 200 and v["disagree"] == []
    assert v["held_encoder_excess_mm_max"] == 0.0 and v["held_ends"] == ["stalled"]
    assert v["held_turned_deg_min"] >= sweep.TURN_DEG - 0.5 and v["held_turn_ends"] == ["complete"]
    assert v["across_margin_cells_min"] >= 0.0


def test_b2_rerun_in_process_matches_the_record():
    rows = sweep.sweep("mock", 200)
    assert sweep.verdict(rows) == _load("b-low-step.json")["mock"]["verdict"]


def test_b3_recorded_the_two_bodies_agree():
    rec = _load("b-low-step.json")
    assert rec["b3"]["same_answer"] == rec["b3"]["of"] == 200
    assert rec["b3"]["held_stalled_both"] == rec["mock"]["verdict"]["expected_held"]
    assert rec["fake"]["verdict"]["agree"] == 200


@pytest.mark.timing          # 3.255: on the wall clock, through a pty
def test_b3_a_seeded_few_through_the_fake_board():
    # Two held and two across from the recorded sweep, on the wall clock.
    rows = _load("b-low-step.json")["mock"]["rows"]
    held = [r for r in rows if r["expected"] == "held"][:2]
    across = [r for r in rows if r["expected"] == "across" and r["speed"] >= 0.3][:2]
    keys = ("k", "speed", "threshold", "off_deg", "side", "gap", "slip_low", "turn_sign")
    for row in held + across:
        got = sweep.run({k: row[k] for k in keys}, body="fake")
        assert got["got"] == row["got"], (row["k"], got)
        assert sweep.agrees(got), (row["k"], got)


# ---------------- review: a mat over cells, a turn onto a lip ----------------

def test_a_mat_over_three_cells_is_one_lip():
    w = GridWorld(ROOM, {"r": set()}, objects={(7, 5): "mat", (8, 5): "mat", (9, 5): "mat"},
                  object_heights={"mat": 0.02})
    w.x, w.y, w.theta = 5.5, 5.5, 0.0
    r = MockRobot(w, render=False, low_steps=0.10)
    _push(r, 0.30, 1.3)                                     # onto the first cell
    _push(r, 0.03, 35.0)                                    # then slowly over the rest
    assert w.x > 9.5 and r.step_crossings == 1 and r.step_hold_s == 0.0


def test_a_turn_onto_the_lip_does_not_let_a_creep_climb():
    w, r = _room(0.10)
    _push(r, 0.03, 15.0)                                    # held at the lip
    r.set_wheel_velocity(-2.0, 2.0)                         # ~21 degrees: a corner over the mat
    for _ in range(8):
        r.advance(0.05)
    assert w.footprint_overlaps(w.x, w.y, solid=frozenset({(7, 5)}), walls=False)
    x = w.x
    _push(r, 0.03, 10.0)
    # The head-on ray's rule: the front goes no deeper than the lip.
    assert w.x - x < 0.05 and r.step_crossings == 0 and r.step_hold_s > 5.0


def test_a_turn_onto_the_lip_keeps_the_walls():
    # The mat against the north wall: a corner swung over it must not
    # switch the chassis' check off against the wall (review).
    w = GridWorld(ROOM, {"r": set()}, objects={(7, 1): "mat"}, object_heights={"mat": 0.02})
    w.x, w.y, w.theta = 5.5, 1.5, 0.0
    r = MockRobot(w, render=False, low_steps=0.10)
    _push(r, 0.03, 15.0)
    r.set_wheel_velocity(-2.0, 2.0)
    for _ in range(8):
        r.advance(0.05)
    for _ in range(200):
        r.set_wheel_velocity(0.6 / WHEEL_RADIUS_M, 0.6 / WHEEL_RADIUS_M)
        r.advance(0.05)
        assert not w.footprint_overlaps(w.x, w.y, solid=frozenset()), (w.x, w.y)


def test_a_turn_then_a_fast_push_is_no_crossing():
    w, r = _room(0.10)
    _push(r, 0.03, 15.0)
    r.set_wheel_velocity(-2.0, 2.0)
    for _ in range(8):
        r.advance(0.05)
    _push(r, 0.30, 2.0)
    assert r.step_crossings == 0 and w.x > 7.0


# ---------------- B4: the "before" on B's model ----------------

def _b4_row(house, seed, name="b4-steps-inf.json"):
    return next(r for r in _load(name)["rows"] if r["house"] == house and r["seed"] == seed)


def test_b4_recorded_failed_and_why():
    # B4's bars against A's run (held-baseline.json): FAILED on the two time
    # totals, met on the felt marks and the floor; the turns-held arm gives
    # A's numbers back, so the gap is B2's turn rule alone.
    a = _load("held-baseline.json")["verdict"]
    b4 = _load("b4-steps-inf.json")["verdict"]
    diag = _load("b4-diag-turns-held.json")["verdict"]
    assert b4["episode_s_total"] == 2911.5 and b4["hold_s_total"] == 2346.5
    assert abs(b4["episode_s_total"] / a["episode_s_total"] - 1) > 0.05        # FAILED
    assert abs(b4["hold_s_total"] / a["hold_s_total"] - 1) > 0.05              # FAILED
    assert b4["felt_events"] == 0                                               # met
    assert abs(b4["free_m2_mean"] / a["free_m2_mean"] - 1) <= 0.05              # met
    for k in ("episode_s_total", "hold_s_total"):
        assert abs(diag[k] / a[k] - 1) < 0.001
    assert diag["episodes"] == a["episodes"] and diag["returns"] == a["returns"]


B4_KEYS = ("episodes", "episode_s", "hold_s", "returns", "felt_events", "free_m2",
           "goals_reached", "ticks")


def _b4_again(seed, stop_cm, monkeypatch):
    """The recorded survey's start again, brain and nav stand-in at `stop_cm`."""
    from tests.stop_distance import set_stop
    monkeypatch.setenv("SIM_FLOOR_BAND", "0")      # mission() sets it; restored after
    monkeypatch.delenv("SIM_LOW_STEP", raising=False)
    monkeypatch.syspath_prepend(EVAL)
    set_stop(monkeypatch.setattr, stop_cm)
    import held_baseline
    rec = _b4_row("scaled_house", seed)
    return held_baseline.mission((rec["house"], rec["x"], rec["y"], rec["heading"], rec["seed"],
                                  math.inf))


@pytest.mark.parametrize("house,seed", [("scaled_house", 11), ("scaled_house", 4)])
def test_b4_two_seeded_missions_repeat_at_the_recorded_20cm(house, seed, monkeypatch):
    """`b4-steps-inf.json` was made at a 20 cm stop distance (before 3.370): proof
    of the code against its record, no 5 cm measurement (3.427)."""
    row, rec = _b4_again(seed, RECORDED_CM, monkeypatch), _b4_row(house, seed)
    assert {k: row[k] for k in B4_KEYS} == {k: rec[k] for k in B4_KEYS}


# 3.427: the same start at the shipped 5 cm stop distance.
B4_SEED_4_AT_5CM = {"episodes": [[6.65, 2.4, [18, 11]], [93.33, 14.5, [7, 10]]], "episode_s": 16.9,
                    "hold_s": 13.6, "returns": 0, "felt_events": 0, "free_m2": 23.85,
                    "goals_reached": 2, "ticks": 252}


@pytest.mark.parametrize("house,seed", [
    pytest.param("scaled_house", 11, marks=pytest.mark.xfail(
        strict=True, raises=AssertionError,
        reason="3.427 case 9 FAILED at 5 cm: known floor 18.9 m^2, bar 23.85; the small-room "
               "goal is off, and it ends behind a board that never yields; waits on 3.424")),
    ("scaled_house", 4)])
def test_b4_two_seeded_missions_repeat(house, seed, monkeypatch):
    """At the shipped stop distance; the bars are 3.427's cases 9 and 10."""
    row = _b4_again(seed, SHIPPED_CM, monkeypatch)
    # Every bar but the floor's raises an error, and so does less floor than 3.427
    # measured: seed 11's xfail is the recorded loss alone.
    if (row["outcome"] != "exhausted" or row["felt_events"] or row["blocked_other_s"]
            or not row["episodes"] or row["free_m2"] < 18.9):
        raise RuntimeError(f"not the recorded miss: {row}")
    assert row["free_m2"] >= 23.85
    if seed == 4:
        assert {k: row[k] for k in B4_KEYS} == B4_SEED_4_AT_5CM
