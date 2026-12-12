# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_hazard_course_3358.py

3.358 (`docs/plans/ros-alignment/3.358-hazard-course.md`): through a course
of low hazards. On the Rover (2026-12-09) four dumbbells read as "toy car"
became 17 camera hazards and the find stood inside its own keep-outs.

Step A: the course in the simulator (`SIM_MAP=hazard_course`), its two
camera stand-ins (the mislabel, `GridWorld.detect_as`; the floor cast's range
error, `sim.grid_world.CameraRangeError`), and `dev`'s baseline against
E1-E5 pinned from the recorded sweep (`evaluations/hazard-course-3358/`).
"""

import importlib.util
import logging
import math
import statistics
import sys
from pathlib import Path

import pytest

from sim import grid_world
from sim.grid_world import CameraRangeError, GridWorld
from sim.maps import build_world
from sim.maps import hazard_course as hc

ROOT = Path(__file__).resolve().parent.parent
EVAL = ROOT / "evaluations" / "hazard-course-3358"
CELL_M = 0.30


def _sweep():
    if "sweep3358" in sys.modules:
        return sys.modules["sweep3358"]
    spec = importlib.util.spec_from_file_location("sweep3358", EVAL / "sweep.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sweep3358"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def clean_env(monkeypatch):
    for var in ("SIM_CAMERA_PITCH_SIGMA_DEG", "SIM_CAMERA_PITCH_SEED", "SIM_LIDAR_GRAZE",
                "SIM_LOW_SCATTER", "SIM_START_TURN_DEG", "SIM_FLOOR_RANGE_SIGMA",
                "SIM_OBJECTS_VISIBLE"):
        monkeypatch.delenv(var, raising=False)


# ---------- the course ----------

def test_sim_map_builds_the_course(clean_env):
    w = build_world("hazard_course")
    assert w.map_name == "hazard_course"
    assert (w.x, w.y) == hc.START and w.heading_deg == 0.0
    assert [w.objects[c] for c in hc.dumbbell_cells()].count(hc.DUMBBELL) == 3
    assert w.objects[hc.SHOES] == hc.TARGET


def test_every_way_across_passes_a_gap_of_the_course(clean_env):
    """The row spans wall to wall; every opening in it, between dumbbells or
    to a wall, is 60 cm edge to edge (the description's 50-70 cm)."""
    w = build_world("hazard_course")
    row = hc.ROW_Y
    xs = sorted(x for x, y in w.objects if y == row)
    assert xs == list(hc.DUMBBELL_X)
    edges = [0] + xs + [len(w.layout[0]) - 1]          # the walls' cells
    gaps_m = [(b - a - 1) * CELL_M for a, b in zip(edges, edges[1:])]
    assert gaps_m == pytest.approx([0.60] * 5)
    assert all(0.50 <= g <= 0.70 for g in gaps_m)
    # Wider than the chassis' width plus 10 cm (amendment 1's least gap, 33.1 cm).
    assert min(gaps_m) > 0.331


def test_three_dumbbells_stand_above_the_lidar_and_one_lies_under_it(clean_env):
    w = build_world("hazard_course")
    low = w.low_cells
    cells = hc.dumbbell_cells()
    assert [c in low for c in cells] == [True, False, False, False]
    assert hc.SHOES not in low                    # at the plane: the lidar sees them


def test_the_shoes_lie_1_5_to_2_m_beyond_the_row(clean_env):
    beyond_m = (hc.ROW_Y - hc.SHOES[1]) * CELL_M
    assert 1.5 <= beyond_m <= 2.0
    assert (hc.SHOES[0], hc.SHOES[1] - 1) in hc.OBJECTS     # the armchair behind them


def test_the_start_is_beside_the_right_hand_dumbbell_and_clear(clean_env):
    sweep = _sweep()
    right = hc.dumbbell_cells()[-1]
    radius = math.hypot(0.253, 0.231) / 2.0
    for _, x, y, _ in sweep.starts():
        near = math.hypot(max(right[0] - x, 0, x - right[0] - 1),
                          max(right[1] - y, 0, y - right[1] - 1)) * CELL_M
        assert radius < near < 0.35
    assert len(sweep.starts()) == sweep.STARTS == 10


# ---------- the camera's stand-ins ----------

def test_a_dumbbell_is_reported_as_a_toy_car(clean_env):
    w = build_world("hazard_course")
    w.camera_range_error = None
    labels = {d["label"] for d in w.frame_description()["detections"]}
    assert "toy car" in labels and hc.DUMBBELL not in labels


def test_other_houses_report_as_before(clean_env):
    w = build_world("starter_house")
    assert w.detect_as == {} and w.camera_range_error is None


def test_no_pitch_error_reports_the_true_range():
    err = CameraRangeError({"x"}, pitch_sigma_deg=0.0)
    assert err.cast(1.234) == pytest.approx(1.234, abs=1e-3)


def test_the_range_error_grows_with_range():
    """A degree of pitch is a few cm at 0.5 m and tens of cm at 1.5 m."""
    def spread(r):
        err = CameraRangeError({"x"}, pitch_sigma_deg=1.0, max_range_m=99.0, seed=3)
        got = [err.cast(r) for _ in range(400)]
        return statistics.pstdev([g for g in got if g is not None])
    near, far = spread(0.5), spread(1.5)
    assert near < 0.04 and far > 0.15


def test_a_cast_past_the_reach_or_the_horizon_is_not_reported():
    err = CameraRangeError({"x"}, pitch_sigma_deg=0.0)
    assert err.cast(grid_world.FLOOR_RANGE_REACH_M + 0.1) is None
    tilted = CameraRangeError({"x"}, pitch_sigma_deg=30.0, max_range_m=99.0, seed=1)
    got = [tilted.cast(3.0) for _ in range(200)]
    assert None in got and tilted.dropped == got.count(None)


def test_the_error_is_seeded(clean_env, monkeypatch):
    def draws(seed):
        monkeypatch.setenv("SIM_CAMERA_PITCH_SEED", seed)
        err = build_world("hazard_course").camera_range_error
        return [err.cast(1.2) for _ in range(5)]
    assert draws("4") == draws("4") != draws("5")


def test_a_bad_sigma_is_refused(clean_env, monkeypatch):
    with pytest.raises(ValueError):
        CameraRangeError({"x"}, pitch_sigma_deg=-1.0)
    monkeypatch.setenv("SIM_CAMERA_PITCH_SIGMA_DEG", "one")
    with pytest.raises(ValueError, match="SIM_CAMERA_PITCH_SIGMA_DEG"):
        build_world("hazard_course")


def test_only_the_named_labels_carry_the_error(clean_env):
    """The target and the furniture keep their true range."""
    w = build_world("hazard_course")
    w.x, w.y, w.theta = 8.5, 6.5, -math.pi / 2          # facing the shoes, 0.9 m off
    w.camera_range_error = CameraRangeError(hc.DUMBBELL_LABELS, pitch_sigma_deg=5.0, seed=2)
    shoes = [d for d in w.frame_description()["detections"] if d["label"] == hc.TARGET]
    assert shoes and shoes[0]["distance_m"] == pytest.approx(0.9, abs=1e-3)


# ---------- the baseline (A0, recorded 2026-12-12, simulator) ----------

# Per start k: camera hazards (E1), and the starts that ended found (E3).
A0_HAZARDS = [17, 18, 5, 7, 4, 5, 6, 5, 5, 24]
A0_FOUND = [6]


def _a0():
    sweep = _sweep()
    rows = sweep.rows_of("A0")
    assert rows is not None, "results/A0.jsonl is the recorded baseline"
    return sweep, rows


def test_a0_fails_e1_to_e5_as_the_gym_did():
    """`dev` on the course: every criterion fails (simulator, 10 starts).
    A failed criterion is recorded as failed (CLAUDE.md section 7)."""
    sweep, rows = _a0()
    st, verdict = sweep.stats(rows)
    assert verdict == {"E1": False, "E2": False, "E3": False, "E4": False, "E5": False}
    assert st["n"] == 10 and st["errors"] == 0
    assert [r["camera_hazards"] for r in rows] == A0_HAZARDS
    assert st["camera_hazards"]["missions_within"] == 6
    assert (st["e2_pairs_met"], st["e2_pairs_within"]) == (21, 3)
    assert st["e2_worst_m_median"] == pytest.approx(0.222, abs=1e-3)
    assert [r["k"] for r in rows if r["outcome"] == "found"] == A0_FOUND
    assert st["outcomes"] == {"exhausted": 9, "found": 1}
    assert (st["contacts"], st["low_contacts"]) == (7, 7)
    assert {t for r in rows for t in r["touched"]} == {"weight rack foot"}
    assert st["turn_share"]["median"] == pytest.approx(0.455, abs=1e-3)
    assert st["turn_share"]["missions_under"] == 2
    assert st["hazard_moves_refused"] == 361


def test_a0_replays_one_start_to_the_recorded_row(clean_env):
    """The harness is deterministic in process: start 6 again gives its row."""
    sweep, rows = _a0()
    task = [t for t in sweep.tasks("A0") if t[1] == 6][0]
    try:
        got = sweep.run(task)
    finally:
        logging.disable(logging.NOTSET)       # the harness silences warnings for its worker
    want = [r for r in rows if r["k"] == 6][0]
    for key in ("outcome", "camera_hazards", "actions", "worst_m", "met_s", "low_contacts",
                "hazard_moves_refused", "casts", "casts_dropped"):
        assert got[key] == want[key], key
