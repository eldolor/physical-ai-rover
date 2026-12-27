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
import json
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
    for var in ("SIM_LIDAR_GRAZE",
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


def test_the_error_is_seeded(clean_env):
    def draws(seed):
        err = hc.build_hazard_course_world(seed=seed).camera_range_error
        return [err.cast(1.2) for _ in range(5)]
    assert draws(4) == draws(4) != draws(5)


def test_a_bad_sigma_is_refused():
    with pytest.raises(ValueError):
        CameraRangeError({"x"}, pitch_sigma_deg=-1.0)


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


# The A0 rows were recorded on `dev` before 3.358.B; that code is gone from
# this branch, so its replay is B's below (A0 stays pinned from its file).


# ---------- 3.358.B: the course measured (B1, recorded 2026-12-12, simulator) ----------

# Per start k, amendment 3's reading (`_b_run`): dumbbell hazards (E1, B1),
# E2's worst distance per dumbbell (None: never met at 1 m), turns' share of
# steps (E5), explore's own moves refused (B2), end distance to the shoes (A2).
B1_DUMBBELL_HAZARDS = [4, 4, 4, 4, 3, 3, 3, 4, 3, 4]
B1_FOUND = [3, 4, 5, 6, 8]
B1_WORST_M = [[0.137, 0.152, 0.106, 0.186], [0.091, 0.112, 0.136, 0.117],
              [0.134, 0.049, 0.081, 0.06], [None, 0.072, 0.064, 0.074],
              [None, None, 0.063, 0.084], [None, None, 0.034, 0.105],
              [None, None, 0.066, 0.092], [None, 0.095, 0.057, 0.095],
              [None, None, 0.111, 0.185], [0.066, 0.094, 0.046, 0.037]]
B1_TURN_SHARE = [0.255, 0.312, 0.356, 0.333, 0.326, 0.222, 0.278, 0.362, 0.273, 0.282]
B1_REFUSED = [2, 1, 7, 3, 7, 0, 0, 6, 0, 0]
B1_CONTACTS = [1, 0, 0, 0, 0, 0, 0, 0, 0, 1]   # E4 and A1: all the lying dumbbell (A0: 7, rack feet)
B1_END_M = [1.751, 2.058, 0.842, 0.348, 0.351, 0.347, 0.348, 0.581, 0.35, 0.243]


# 3.446's rerun of the ten starts: the simulator's row and scalar are measured to
# the bumper since. The base it was built on still gave every number above. The
# same criteria are met and failed; start 0 is found now, start 4 is not.
NOW_FOUND = [0, 3, 5, 6, 8]
NOW_ROWS = Path(__file__).resolve().parents[1] / "evaluations" / "sim-depth-bumper-3446" / "pins" / "hazard-course-b1.jsonl"


def _now():
    return [json.loads(line)[1] for line in NOW_ROWS.read_text().splitlines()]


def _worst(row):
    return [None if m is None else round(w, 3) for w, m in zip(row["worst_m"], row["met_s"])]


def _b_run(k):
    """3.358.A's sweep for start k on this branch's brain, E1 and E2 read
    as amendment 3 says: only the hazards labelled as the course reports a
    dumbbell. Returns the sweep's row plus `dumbbell_hazards`."""
    sweep = _sweep()
    held = {}

    class DumbbellPlacement(sweep.Placement):
        def sample(self):
            hz_list = getattr(self.agent_fn(), "hazards", None)
            if hz_list is None:
                return super().sample()
            held["hz"] = hz_list
            items = hz_list._items
            hz_list._items = [h for h in items if h[5] == hc.DETECTED_AS]
            try:
                return super().sample()
            finally:
                hz_list._items = items

    task = [t for t in sweep.tasks("B1") if t[1] == k][0]
    saved = sweep.Placement
    sweep.Placement = DumbbellPlacement
    try:
        row = sweep.run(task)
    finally:
        sweep.Placement = saved
        logging.disable(logging.NOTSET)       # the harness silences warnings for its worker
    assert not row.get("error"), row.get("error")
    row["dumbbell_hazards"] = held["hz"].added_labels.get(f"camera:{hc.DETECTED_AS}", 0)
    return row


def test_b1_meets_e1_a2_b2_and_fails_a1_e2_e3_e4_e5():
    """The pinned rows against 3.358.B's criteria (written before they were
    measured). A failed criterion is recorded as failed."""
    met = [w for row in B1_WORST_M for w in row if w is not None]
    # B1: E1 met (A0: 6 of 10 within); E2 failed, 27 of 30 within (A0: 3 of 21).
    assert all(n <= 6 for n in B1_DUMBBELL_HAZARDS)
    assert (len(met), sum(w <= 0.15 for w in met)) == (30, 27)
    assert statistics.median(met) == pytest.approx(0.0915, abs=1e-3) and max(met) == 0.186
    # B2: 26 of explore's own moves refused (bar 36; A0 361).
    assert sum(B1_REFUSED) == 26
    # B3: E3 failed, 5 of 10 (A0: 1); E5 failed, 5 of 10 under 30 % (A0: 2).
    assert len(B1_FOUND) == 5
    assert sum(v < 0.30 for v in B1_TURN_SHARE) == 5
    assert statistics.median(B1_TURN_SHARE) == pytest.approx(0.297, abs=1e-3)
    # A1 and E4 failed: 2 contacts, both the lying dumbbell (A0: 7, rack feet).
    assert sum(B1_CONTACTS) == 2
    # A2 met: median end distance 0.35 m (bar 0.5; A0 1.81).
    assert statistics.median(B1_END_M) == pytest.approx(0.3505, abs=1e-4)


def test_3446_the_course_again_meets_and_fails_the_same_criteria():
    rows = _now()
    met = [w for row in rows for w in _worst(row) if w is not None]
    assert [r["k"] for r in rows] == list(range(10))
    assert all(r["dumbbell_hazards"] <= 6 for r in rows)                          # E1 met
    assert (len(met), sum(w <= 0.15 for w in met), max(met)) == (30, 27, 0.186)   # E2 failed
    assert sum(r["hazard_moves_refused"] for r in rows) == 34                     # B2 met, bar 36 (26 before)
    assert [r["k"] for r in rows if r["outcome"] == "found"] == NOW_FOUND         # E3 failed, 5 of 10
    assert sum(r["turn_share"] < 0.30 for r in rows) == 6                         # E5 failed (5 before)
    assert sum(r["low_contacts"] + r["other_contacts"] for r in rows) == 2        # A1 and E4 failed
    assert statistics.median(r["end_target_m"] for r in rows) == pytest.approx(0.339, abs=1e-3)   # A2 met


def test_b1_replays_one_start_to_the_recorded_numbers(clean_env):
    """Start 8 again, in process, gives its recorded numbers: deterministic."""
    row, kept = _b_run(8), _now()[8]
    assert row["outcome"] == "found"
    for key in ("outcome", "dumbbell_hazards", "turn_share", "hazard_moves_refused", "end_target_m",
                "low_contacts", "other_contacts"):
        assert row[key] == kept[key], key
    assert _worst(row) == _worst(kept)


# ---------- 3.358.B part A: classes and sizes, the target by its noun ----------

from brain import hazards as hz          # noqa: E402 -- the B half of this file


@pytest.mark.parametrize("target,cls,named", [
    ("blue running shoes", "shoe", True),        # 12-09's find kept `shoe` as a hazard
    ("Blue running shoes", "shoe", True),
    ("socks", "sock", True),
    ("slippers", "slippers", True),
    ("dog bowl", "pet bowl", False),            # review: a shared head noun is not enough
    ("tennis ball", "exercise ball", False),
    ("paper plate", "weight plate", False),
    ("old weight plate", "weight plate", True),
    ("red toy car", "toy car", True),
    ("red toy car", "toy", False),               # by its noun, not by every word
    ("toy", "toy car", False),
    ("blue running shoes", "sock", False),
    ("", "shoe", False),
])
def test_the_target_names_a_class_by_its_noun(target, cls, named):
    assert hz.names_class(target, cls) is named


def test_a_find_for_running_shoes_drops_shoe_and_keeps_the_rest():
    kept = hz.classes_for_target(hz.HAZARD_CLASSES, "blue running shoes")
    assert "shoe" not in kept and set(hz.HAZARD_CLASSES) - set(kept) == {"shoe"}
    assert hz.classes_for_target(hz.HAZARD_CLASSES, None) == list(hz.HAZARD_CLASSES)


def test_every_class_has_a_size_and_the_gym_is_named():
    assert set(hz.CLASS_HALF_M) == set(hz.HAZARD_CLASSES)
    for c in ("dumbbell", "kettlebell", "weight plate", "exercise ball", "mat edge",
              "weight rack foot"):
        assert c in hz.HAZARD_CLASSES
    # The sim's labels keep the old square, which a 30 cm sim cell fills.
    assert all(hz.CLASS_HALF_M[c] == hz.HALF_M for c in hz.HAZARD_CLASSES[:8])
    assert all(hz.MIN_HALF_M <= v <= hz.HELD_MAX_R_M for v in hz.CLASS_HALF_M.values())
    # The course's rack foot is the class's label, word for word.
    assert "weight rack foot" in hc.OBJECTS.values()


POSE_E = {"usable": True, "x_m": 2.0, "y_m": 3.0, "heading_deg": 90.0}   # facing +x


def test_a_measured_width_sizes_a_hazard_and_the_prior_stands_in():
    frame = {"detections": [
        {"label": "dumbbell", "bearing_deg": 0.0, "distance_m": 1.0, "width_m": 0.12},
        {"label": "kettlebell", "bearing_deg": 0.0, "distance_m": 1.0},
        {"label": "toy", "bearing_deg": 0.0, "distance_m": 1.0, "width_m": 0.0}]}
    frame["detections"].append({"label": "kettlebell", "bearing_deg": 0.0, "distance_m": 1.0,
                                "width_m": 0.40})
    a, b, c, d = hz.detection_sightings(frame, POSE_E, 0.0)
    # A narrow box never shrinks a zone below its prior (review: an edge or
    # a half-hidden box reads narrow); a wide one grows it.
    assert a["half_m"] == hz.CLASS_HALF_M["dumbbell"] and a["measured"]
    assert b["half_m"] == hz.CLASS_HALF_M["kettlebell"] and not b["measured"]
    assert c["half_m"] == hz.HALF_M and not c["measured"]    # a zero width is no measurement
    assert d["half_m"] == pytest.approx(0.20)


def test_the_floor_eye_reports_a_box_width_and_its_range_error():
    """A box 0.3 m wide on the floor 0.8 m ahead: its corners' casts give the
    width; the cast carries its range error."""
    import base64
    from brain import floor_eye as fe
    from brain.perceive import Box, Detection

    def project(fwd, right, w=640, h=480, hfov=66.0, pitch=30.0, cam_h=0.21):
        f = (w / 2) / math.tan(math.radians(hfov) / 2)
        p = math.radians(pitch)
        z = fwd * math.cos(p) + cam_h * math.sin(p)
        y = -fwd * math.sin(p) + cam_h * math.cos(p)
        return w / 2 + f * right / z, h / 2 + f * y / z

    (ul, v), (ur, _) = project(0.8, -0.15), project(0.8, 0.15)

    class Backend:
        def detect_text(self, image, classes):
            return [Detection(box=Box(ul, v - 40, ur, v), label="dumbbell", confidence=0.7)]
    eye = fe.FloorEye(Backend(), height_m=0.21, ahead_m=0.04, mount_pitch_deg=15.0, hfov_deg=66.0,
                      max_range_m=1.8, size_fn=lambda img: (640.0, 480.0))
    try:
        frame = {"image_base64": base64.b64encode(b"\xff\xd8x").decode(), "tilt_deg": -15.0}
        (d,) = eye.detections(frame, classes=("dumbbell",))
    finally:
        eye.close()
    assert d["width_m"] == pytest.approx(0.30, abs=0.01)
    assert d["range_sigma_m"] == pytest.approx(hz.cast_sigma_m(d["distance_m"], 0.21), abs=1e-3)
    (s,) = hz.detection_sightings({"detections": [d]}, POSE_E, 0.0)
    assert s["half_m"] == pytest.approx(0.15, abs=0.005) and s["range_from"] == "floor_contact"


# ---------- 3.358.B part B: depth range, objects tracked, the robot's pose ----------

def test_a_cast_range_error_grows_with_range():
    """1 degree of pitch from 0.21 m: 2.4 cm at 0.5 m, 8.7 at 1 m, 27 at 1.8."""
    assert hz.cast_sigma_m(0.5) == pytest.approx(0.024, abs=1e-3)
    assert hz.cast_sigma_m(1.0) == pytest.approx(0.087, abs=1e-3)
    assert hz.cast_sigma_m(1.8) == pytest.approx(0.27, abs=0.005)
    assert hz.cast_sigma_m(0.05) == hz.SIGMA_FLOOR_M


def test_the_cast_height_is_the_brains():
    from control.brain_config import DEFAULTS
    assert hz.CAST_HEIGHT_M == DEFAULTS["hazard_camera_height_m"]


def test_a_sighting_is_long_along_its_ray():
    (s,) = hz.detection_sightings({"detections": [
        {"label": "toy car", "bearing_deg": 0.0, "distance_m": 1.5}]}, POSE_E, 0.0)
    xx, xy, yy = s["cov"]                              # the ray runs along x
    assert math.sqrt(xx) == pytest.approx(hz.cast_sigma_m(1.5), abs=1e-6)
    assert math.sqrt(yy) == pytest.approx(1.5 * math.radians(hz.BEARING_SIGMA_DEG), abs=1e-6)
    assert xy == pytest.approx(0.0, abs=1e-9)


def _band(dist_cm, status="range", cols=5, fov=70.0, pan=0.0):
    return {"cols": cols, "fov_deg": fov, "origin_x_cm": 6.5, "pan_deg": pan,
            "zones": [{"status": status, "distance_cm": dist_cm} for _ in range(cols)]}


def test_depth_ranges_a_detection_where_it_agrees_with_the_cast():
    det = {"label": "toy car", "bearing_deg": 0.0, "distance_m": 1.2}
    (d,) = hz.depth_ranged([det], _band(100.0), 0.0)
    assert d["range_from"] == "depth" and d["distance_m"] == pytest.approx(1.065, abs=1e-3)
    assert d["range_sigma_m"] == pytest.approx(hz.depth_sigma_m(1.065), abs=1e-4)
    (s,) = hz.detection_sightings({"detections": [d]}, POSE_E, 0.0)
    assert math.sqrt(s["cov"][0]) < hz.cast_sigma_m(1.2) / 2


def test_depth_that_disagrees_or_cannot_see_leaves_the_cast():
    det = {"label": "toy car", "bearing_deg": 0.0, "distance_m": 1.6}
    # Something 0.6 m in front of it: the nearest return in that column.
    assert hz.depth_ranged([det], _band(54.0), 0.0) == [det]
    assert hz.depth_ranged([det], _band(150.0, status="unusable"), 0.0) == [det]
    assert hz.depth_ranged([det], _band(None, status="no_target"), 0.0) == [det]
    near = {"label": "toy car", "bearing_deg": 0.0, "distance_m": 0.35}
    assert hz.depth_ranged([near], _band(28.0), 0.0) == [near]          # 3.252's near field
    wide = {"label": "toy car", "bearing_deg": 60.0, "distance_m": 1.0}
    assert hz.depth_ranged([wide], _band(93.0), 0.0) == [wide]          # outside the band
    assert hz.depth_ranged([det], None, 0.0) == [det]
    bad = {"label": "toy car", "bearing_deg": None, "distance_m": 1.0}
    assert hz.depth_ranged([bad], _band(93.0), 0.0) == [bad]


def _sight(x, y, r_along, r_across=0.03, label="toy car", half=0.15, heading=90.0):
    pose = {"heading_deg": heading}
    return {"label": label, "x": x, "y": y, "cov": hz._cov(pose, 0.0, r_along, r_across),
            "half_m": half, "measured": False, "range_m": 1.0, "range_from": "cast"}


def test_a_far_sighting_and_a_near_one_are_one_object_that_sharpens():
    """Seen at 1.8 m 0.4 m long, then at 0.5 m: one hazard, near the near
    sighting, and its zone shrinks as it does."""
    h = hz.HazardList()
    assert h.add_sighting(_sight(3.4, 3.0, hz.cast_sigma_m(1.8)), 0.0)
    (z0,) = h.zones(0.0)
    assert not h.add_sighting(_sight(3.0, 3.0, hz.cast_sigma_m(0.5)), 1.0)
    assert len(h) == 1 and h.joined == 1 and h.added["camera"] == 1
    (z1,) = h.zones(1.0)
    cx = (z1["x0"] + z1["x1"]) / 2
    assert abs(cx - 3.0) < 0.05
    assert z1["x1"] - z1["x0"] < z0["x1"] - z0["x0"]
    assert z1["id"] != z0["id"] and z1["id"].startswith(hz.ID_PREFIX)    # moved: a new id
    assert h.rev >= 2


def test_two_dumbbells_side_by_side_stay_two():
    """The course's row: 0.9 m apart centre to centre across the ray, each
    seen from 1.5 m."""
    h = hz.HazardList()
    s = hz.cast_sigma_m(1.5)
    assert h.add_sighting(_sight(3.5, 2.55, s, 0.05), 0.0)
    assert h.add_sighting(_sight(3.5, 3.45, s, 0.05), 0.0)
    for t in range(1, 6):
        h.add_sighting(_sight(3.5 + 0.1 * (-1) ** t, 2.55, s, 0.05), float(t))
        h.add_sighting(_sight(3.5 - 0.1 * (-1) ** t, 3.45, s, 0.05), float(t))
    assert len(h) == 2 and h.added["camera"] == 2


def test_a_zone_is_its_extent_plus_its_worst_sigma():
    h = hz.HazardList()
    h.add_sighting(_sight(3.0, 3.0, 0.1, 0.02, half=0.12), 0.0)
    (z,) = h.zones(0.0)
    assert (z["x1"] - z["x0"]) / 2 == pytest.approx(0.12 + 0.1)
    h2 = hz.HazardList()
    h2.add_sighting(_sight(3.0, 3.0, 2.0, 0.02), 0.0)
    (z2,) = h2.zones(0.0)
    assert (z2["x1"] - z2["x0"]) / 2 == pytest.approx(0.15 + hz.UNCERT_CAP_M)


def test_a_sighting_inside_an_untracked_square_refreshes_it():
    h = hz.HazardList(ttl_s=10.0)
    h.add(3.0, 3.0, 0.0, "floor_band")
    assert not h.add_sighting(_sight(3.05, 3.0, 0.05), 5.0)
    assert len(h) == 1 and h.live(5.0)[0][2] == pytest.approx(10.0)


def test_a_zone_that_would_hold_the_robots_pose_is_cut_to_clear_it():
    h = hz.HazardList()
    h.add_sighting(_sight(3.0, 3.0, 0.2), 0.0)
    before = h.zones(0.0)[0]
    assert h.clear_of(lambda x, y: 0.10) == 1 and h.shrunk == 1
    (z,) = h.zones(0.0)
    assert (z["x1"] - z["x0"]) / 2 == pytest.approx(0.10 / math.sqrt(2), abs=1e-4)
    assert z["id"] != before["id"]
    # A sighting keeps the cut (review: it was lifted, so the zone given out
    # held the robot again every tick the thing was in view).
    h.add_sighting(_sight(3.0, 3.0, 0.2), 1.0)
    assert h.clear_of(lambda x, y: 0.10) == 1
    assert (h.zones(1.0)[0]["x1"] - h.zones(1.0)[0]["x0"]) / 2 == pytest.approx(0.10 / math.sqrt(2),
                                                                              abs=1e-4)
    # At or just inside the outline: cut to the least half.
    assert h.clear_of(lambda x, y: -0.01) == 1
    assert (h.zones(1.0)[0]["x1"] - h.zones(1.0)[0]["x0"]) / 2 == pytest.approx(hz.MIN_HALF_M)
    # The robot leaves: the cut is worked out from the new pose and goes.
    assert h.clear_of(lambda x, y: 5.0) == 0
    assert (h.zones(1.0)[0]["x1"] - h.zones(1.0)[0]["x0"]) / 2 > 0.25


def test_a_sure_hazard_beside_the_robot_keeps_its_extent():
    """The pose rule rules out uncertainty: a place known to 3 cm that still
    reaches the chassis is a thing the robot touches (the course's lying
    dumbbell, start 6), and its zone keeps the thing's size."""
    h = hz.HazardList()
    h.add_sighting(_sight(3.0, 3.0, 0.03, 0.02, half=0.15), 0.0)
    assert h._sigma(h._items[0]) <= hz.SURE_SIGMA_M
    assert h.clear_of(lambda x, y: 0.08) == 1
    (z,) = h.zones(0.0)
    assert (z["x1"] - z["x0"]) / 2 == pytest.approx(0.15)


def test_a_sighting_of_another_label_is_its_own_hazard():
    """Review: a sock 25 cm from a tracked dumbbell joined it."""
    h = hz.HazardList()
    h.add_sighting(_sight(3.0, 3.0, 0.05, label="dumbbell"), 0.0)
    assert h.add_sighting(_sight(3.25, 3.0, 0.05, label="sock"), 0.0)
    assert sorted(x[5] for x in h._items) == ["dumbbell", "sock"]


def test_a_drop_inside_a_camera_zone_is_its_own_hazard():
    """Review: a confirmed drop inside a far camera zone only refreshed it."""
    h = hz.HazardList()
    h.add_sighting(_sight(3.0, 3.0, 0.3), 0.0)
    assert h.add(3.2, 3.0, 0.0, "drop", ttl_s=hz.DROP_TTL_S)
    assert sorted(x[4] for x in h._items) == ["camera", "drop"]
    assert [z.get("tracked", False) for z in h.zones(0.0)] == [True, False]


def test_depth_far_off_the_cast_never_agrees():
    """Review: at 1.5 m three sigmas is 0.6 m, so a chair leg at 1.0 m in the
    same column re-ranged a plate; DEPTH_AGREE_MAX_M bounds it."""
    det = {"label": "weight plate", "bearing_deg": 0.0, "distance_m": 1.5}
    assert hz.depth_ranged([det], _band(93.5), 0.0) == [det]


def test_an_untracked_source_keeps_its_square():
    h = hz.HazardList()
    h.add(3.0, 3.0, 0.0, "floor_band")
    assert h.clear_of(lambda x, y: 0.05, sources=("floor_band", "camera")) == 0
    (z,) = h.zones(0.0)
    assert z["x1"] - z["x0"] == pytest.approx(2 * hz.HALF_M)


def test_nav2_hears_each_hazards_own_size_never_past_the_servers_disc():
    from brain.explore import ExploreAgent
    from brain.memory import MissionMemory
    from sim.mock_robot import MockRobot

    posts = []

    class Nav:
        def set_hazards(self, spots, map_id=None):
            posts.append(spots)
            return {"accepted": True}

    world = build_world("hazard_course")
    agent = ExploreAgent(MockRobot(world, render=False), MissionMemory(mission="m", target_object="x"),
                         navigator=Nav(), clock=lambda: 0.0)
    agent.hazards = hz.HazardList()
    agent.hazards.add_sighting(_sight(1.0, 1.0, 0.02, half=0.05), 0.0)
    agent.hazards.add_sighting(_sight(2.5, 2.5, 2.0, half=0.33), 0.0)
    agent._tell_nav(0.0)
    small, big = sorted(posts[-1], key=lambda s: s["r_m"])
    assert small["r_m"] == pytest.approx(hz.keepout_r_m(agent.zone_grow_m, 0.05 + 0.03), abs=1e-3)
    assert big["r_m"] == hz.HELD_MAX_R_M


def test_explore_marks_no_hazard_for_the_targets_own_noun():
    """The 12-09 find's rule: a `shoe` detection is no hazard for "blue
    running shoes"; a `toy car` one still is."""
    from brain.explore import ExploreAgent
    from brain.memory import MissionMemory
    from sim.mock_robot import MockRobot

    from sim.mock_world import MockWorld

    world = build_world("hazard_course")
    agent = ExploreAgent(MockRobot(world, render=False),
                         MissionMemory(mission="m", target_object="blue running shoes"),
                         navigator=object(), clock=lambda: 0.0)
    agent.world = MockWorld(world)
    agent.hazards = hz.HazardList()
    agent.hazard_sources = ("camera",)
    frame = {"detections": [{"label": "shoe", "bearing_deg": 0.0, "distance_m": 1.0},
                            {"label": "toy car", "bearing_deg": 10.0, "distance_m": 1.0}]}
    agent._update_hazards(frame, 0.0)
    assert [h[5] for h in agent.hazards._items] == ["toy car"]


def test_b1_rows_in_git_give_the_pinned_numbers():
    """`results/B1.jsonl` (written by `sweep_b.py`) holds the pinned rows and
    judges as the section records."""
    spec = importlib.util.spec_from_file_location("sweep3358b", EVAL / "sweep_b.py")
    sb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sb)
    rows = [json.loads(line) for line in (EVAL / "results" / "B1.jsonl").open() if line.strip()]
    assert [r["dumbbell_hazards"] for r in rows] == B1_DUMBBELL_HAZARDS
    assert [r["k"] for r in rows if r["outcome"] == "found"] == B1_FOUND
    assert [r["turn_share"] for r in rows] == B1_TURN_SHARE
    assert [r["hazard_moves_refused"] for r in rows] == B1_REFUSED
    assert [r["low_contacts"] + r["other_contacts"] for r in rows] == B1_CONTACTS
    assert [r["end_target_m"] for r in rows] == B1_END_M
    _, verdict = sb.stats(rows)
    assert verdict == {"A1": False, "A2": True, "E1": True, "E2": False, "B2": True,
                       "E3": False, "E4": False, "E5": False}
