# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""PLAN-ros-alignment.md 3.360.A: the localization scorer
(evaluations/localization-3360/scorer.py) and its simulator record."""

import importlib.util
import json
import math
import pathlib
import random

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
DIR = ROOT / "evaluations" / "localization-3360"


def _load():
    spec = importlib.util.spec_from_file_location("scorer_3360", DIR / "scorer.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sc = _load()


def _truth_error(est, truth):
    return (math.hypot(est[0] - truth[0], est[1] - truth[1]),
            sc.wrap_deg(math.degrees(est[2] - truth[2])))


# ---------- the tape ----------

@pytest.mark.parametrize("seed", range(20))
def test_noise_free_tape_recovers_the_true_error_in_any_frame(seed):
    """The map frame is an arbitrary rigid transform of the truth's; the
    scorer never sees it, yet its error equals the true error."""
    rng = random.Random(seed)
    frame = (rng.uniform(-5, 5), rng.uniform(-5, 5), rng.uniform(-math.pi, math.pi))
    mark = (rng.uniform(0, 3), rng.uniform(0, 3), rng.uniform(-math.pi, math.pi))
    body0 = sc.compose(sc.compose(mark, (0.02, -0.01, 0.03)), sc.inverse(sc.LIDAR))
    pose0 = sc.compose(frame, body0)                # SLAM starts on the truth
    r0 = sc.simulate_tape(mark, body0, rng, 0.0, 0.0)
    m = sc.mark_from(pose0, r0)
    for _ in range(5):
        body = (rng.uniform(-2, 2), rng.uniform(-2, 2), rng.uniform(-3, 3))
        err = (rng.uniform(-0.3, 0.3), rng.uniform(-0.3, 0.3), rng.uniform(-0.2, 0.2))
        pose = sc.compose(sc.compose(frame, body), err)
        e, h = sc.check_error(m, pose, sc.simulate_tape(mark, body, rng, 0.0, 0.0))
        te, th = _truth_error(pose, sc.compose(frame, body))
        assert e == pytest.approx(te, abs=2e-4)     # the reading is rounded to 0.1 mm
        assert h == pytest.approx(th, abs=2e-3)


def test_the_reading_is_of_the_lidar_centre_not_the_body():
    """A robot turned 90 degrees on the spot moves its lidar 4 cm sideways
    and 4 cm back: the reading says so, and the error stays zero."""
    mark = (0.0, 0.0, 0.0)
    body0 = sc.compose(mark, sc.inverse(sc.LIDAR))
    r0 = sc.simulate_tape(mark, body0, random.Random(0), 0.0, 0.0)
    assert (r0["dx_m"], r0["dy_m"], r0["dth_deg"]) == (0.0, 0.0, 0.0)
    turned = (body0[0], body0[1], math.pi / 2)
    r1 = sc.simulate_tape(mark, turned, random.Random(0), 0.0, 0.0)
    assert r1["dx_m"] == pytest.approx(-0.04, abs=1e-4)
    assert r1["dy_m"] == pytest.approx(0.04, abs=1e-4)
    m = sc.mark_from(body0, r0)
    assert sc.check_error(m, turned, r1)[0] == pytest.approx(0.0, abs=2e-4)


def test_simulated_noise_is_seeded_and_bounded():
    a = [sc.simulate_tape((0, 0, 0), (1, 1, 1), random.Random(5)) for _ in range(3)]
    assert a[0] == a[1] == a[2]
    rng = random.Random(9)
    truth = sc.between((0, 0, 0), sc.compose((1, 1, 1), sc.LIDAR))
    for _ in range(500):
        r = sc.simulate_tape((0, 0, 0), (1, 1, 1), rng)
        assert abs(r["dx_m"] - truth[0]) <= 0.01 + 1e-4
        assert abs(r["dy_m"] - truth[1]) <= 0.01 + 1e-4
        assert abs(sc.wrap_deg(r["dth_deg"] - math.degrees(truth[2]))) <= 1.0 + 1e-3


def test_ours_to_ros_inverts_the_bridge_convention():
    """world/ros_world.py: ours = (x, -y, 90 - deg(yaw))."""
    x, y, yaw = 1.2, -3.4, 0.7
    ours = (x, -y, (90.0 - math.degrees(yaw)) % 360.0)
    back = sc.ours_to_ros(*ours)
    assert back[0] == pytest.approx(x) and back[1] == pytest.approx(y)
    assert sc.wrap_deg(math.degrees(back[2] - yaw)) == pytest.approx(0.0, abs=1e-9)


def test_score_checks_gives_odometry_alone_the_same_arithmetic():
    mark = (0.0, 0.0, 0.0)
    body0 = sc.compose(mark, sc.inverse(sc.LIDAR))
    rng = random.Random(1)
    c0 = {"t": 0.0, "pose": body0, "odom": body0,
          "reading": sc.simulate_tape(mark, body0, rng, 0, 0)}
    body1 = (0.5, 0.0, 0.0)
    c1 = {"t": 600.0, "pose": (0.52, 0.0, 0.0), "odom": (0.8, 0.0, 0.0),
          "reading": sc.simulate_tape(mark, body1, rng, 0, 0)}
    s = sc.score_checks([c0, c1])
    assert s[0]["error_m"] == pytest.approx(0.0, abs=2e-4)
    assert s[1]["error_m"] == pytest.approx(0.02, abs=2e-4)
    assert s[1]["odom_error_m"] == pytest.approx(0.30, abs=2e-4)


def test_slope():
    assert sc.slope_per_h([0, 1800, 3600], [0.0, 0.05, 0.10]) == pytest.approx(0.10)
    assert sc.slope_per_h([0], [1.0]) is None
    assert sc.slope_per_h([5, 5], [1.0, 2.0]) is None


# ---------- jumps ----------

def _drive(n, v=0.25, jump_at=None, jump=(0.0, 0.0), dt=1.0):
    """A straight drive at v m/s, sampled every dt; the map frame shifts by
    `jump` at sample `jump_at` (a loop closure moving the map under the robot)."""
    out, shift = [], (0.0, 0.0)
    for k in range(n):
        if jump_at is not None and k == jump_at:
            shift = jump
        odom = (v * k * dt, 0.0, 0.0)
        out.append((k * dt, (odom[0] + shift[0], shift[1], 0.0), odom))
    return out


def test_a_jump_while_driving_is_found_the_literal_rule_would_miss_it():
    s = sc.steps(_drive(20, jump_at=10, jump=(0.0, 0.6)))
    j = sc.jumps(s)
    assert len(j) == 1 and j[0]["t"] == 10.0
    assert j[0]["residual_m"] == pytest.approx(0.6, abs=1e-3)
    assert j[0]["literal"] is False                 # odometry moved 0.25 m in that second


def test_a_jump_at_rest_is_literal():
    j = sc.jumps(sc.steps(_drive(20, v=0.0, jump_at=5, jump=(0.7, 0.0))))
    assert len(j) == 1 and j[0]["literal"] is True


def test_driving_is_not_a_jump_and_small_steps_are_listed_not_counted():
    assert sc.steps(_drive(50, v=0.4)) == []
    s = sc.steps(_drive(20, jump_at=4, jump=(0.3, 0.0)))
    assert len(s) == 1 and sc.jumps(s) == []


def test_turning_in_place_with_the_lidar_offset_is_not_a_step():
    """Odometry's step is composed in the body frame: a pivot plus a drive,
    reproduced exactly by the map pose, leaves no residual."""
    samples, p = [], (0.0, 0.0, 0.0)
    for k in range(30):
        samples.append((float(k), p, p))
        p = sc.compose(p, (0.2, 0.0, 0.5))
    assert sc.steps(samples, list_m=0.001) == []


def test_samples_too_far_apart_or_missing_are_skipped():
    s = _drive(4, v=0.0, jump_at=2, jump=(1.0, 0.0), dt=3.0)
    assert sc.steps(s) == []
    s = _drive(4, v=0.0, jump_at=2, jump=(1.0, 0.0))
    s[2] = (s[2][0], None, s[2][2])
    assert sc.steps(s) == []


def test_truth_jumps_are_3_38s_metric():
    series = [(0, 0.1), (1, 0.2), (2, 0.75), (3, 0.2), (6, 1.5), (7, None), (8, 2.4)]
    assert [j["t"] for j in sc.truth_jumps(series)] == [2]


def test_match_pairs_within_two_seconds():
    found = [{"t": 10.0}, {"t": 50.0}]
    truth = [{"t": 11.0}, {"t": 30.0}]
    m = sc.match(found, truth)
    assert [p[0]["t"] for p in m["matched"]] == [11.0]
    assert [x["t"] for x in m["missed"]] == [30.0]
    assert [x["t"] for x in m["extra"]] == [50.0]


# ---------- B's report ----------

def _checks(errs, every_s=600.0):
    mark = (0.0, 0.0, 0.0)
    body0 = sc.compose(mark, sc.inverse(sc.LIDAR))
    rng = random.Random(3)
    rows = []
    for k, e in enumerate(errs):
        rows.append({"t": k * every_s, "pose": (body0[0] + e, body0[1], 0.0),
                     "odom": (body0[0] + 3 * e, body0[1], 0.0),
                     "reading": sc.simulate_tape(mark, body0, rng, 0, 0)})
    return sc.score_checks(rows)


def test_report_meets_criteria_3_to_6_on_a_good_session():
    rep = sc.report(_checks([0, 0.02, 0.03, 0.02, 0.04, 0.03, 0.05]), _drive(10),
                    missions=[{"outcome": "exhausted"}], distance_m=250.0,
                    rooms={"a", "b", "c"}, contact_samples=0, pose_delay_s=[0.01, 0.02, 0.03],
                    cpu_pct=[50.0, 70.0], cores=8)
    assert rep["criterion_3"]["met"] and rep["criterion_4"]["met"] and rep["criterion_6"]["met"]
    assert rep["criterion_3"]["checks"] == 6 and rep["criterion_3"]["span_min"] == 60.0
    assert rep["criterion_5"] == {"slam_final_m": pytest.approx(0.05, abs=2e-4),
                                  "odom_final_m": pytest.approx(0.15, abs=2e-4),
                                  "odom_max_m": pytest.approx(0.15, abs=2e-4),
                                  "tested_correction": False, "met": None}
    assert rep["criterion_7"]["pose_delay_p50_ms"] == 20.0
    assert rep["criterion_7"]["ros_cpu_pct_mean"] == 60.0


def test_report_fails_each_bar_it_should():
    rep = sc.report(_checks([0, 0.02, 0.2, 0.02, 0.04, 0.03, 0.05]),
                    _drive(10, jump_at=5, jump=(0.6, 0.0)),
                    missions=[{"outcome": None}], distance_m=150.0,
                    rooms={"a"}, contact_samples=1)
    assert not rep["criterion_3"]["met"]            # 0.20 m at one check
    assert not rep["criterion_4"]["met"]            # one jump
    assert rep["criterion_5"]["tested_correction"] and rep["criterion_5"]["met"]
    assert not rep["criterion_6"]["met"]
    short = sc.report(_checks([0, 0.01, 0.01]), [], missions=[], distance_m=0, rooms=set(),
                      contact_samples=0)
    assert not short["criterion_3"]["met"]          # 20 min, 2 checks


def test_report_without_odometry_says_so():
    rows = _checks([0, 0.01])
    for r in rows:
        r.pop("odom_error_m", None)
    rep = sc.report(rows, [], missions=[], distance_m=0, rooms=set(), contact_samples=0)
    assert rep["criterion_5"]["met"] is None


# ---------- the record (criteria 1-2, simulator on the desktop) ----------

RECORD = DIR / "record.json"


def _summarize():
    spec = importlib.util.spec_from_file_location("summarize_3360", DIR / "summarize.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_record_holds_numbers_only():
    rec = json.loads(RECORD.read_text())
    text = RECORD.read_text()
    assert "cells" not in text and "frame" not in text.lower().replace("frames", "")
    assert "series" not in text
    assert rec["source"].startswith("simulator")
    for run in rec["runs"]:
        assert run["env_start"]["ros_distro"] == "jazzy"
        assert run["env_start"]["image_id"] == "sha256:8c303b29eb1e"


def test_the_record_re_judges_to_its_own_verdicts():
    rec = json.loads(RECORD.read_text())
    assert _summarize().judge(rec["runs"]) == rec["verdicts"]


def test_criterion_1_failed_on_the_tape_and_met_on_jumps():
    c1 = json.loads(RECORD.read_text())["verdicts"]["criterion_1"]
    assert c1["met"] is False
    assert c1["houses"] == ["home_first_floor", "scaled_house"]
    assert (c1["checks"], c1["checks_out_of_bar"]) == (14, 7)
    assert c1["max_d_pos_cm"] == 2.14 and c1["max_d_head_deg"] == 1.477
    # The jump half: 3.38's original slam.yaml, three valid runs, every truth
    # jump found and nothing extra.
    assert (c1["jump_runs_valid"], c1["truth_jumps"], c1["missed"], c1["extra"]) == (3, 3, 0, 0)
    assert c1["nothing_to_find"] is False


def test_the_tape_arithmetic_is_exact_without_noise():
    rec = json.loads(RECORD.read_text())
    for run in rec["runs"]:
        if run["mode"] == "soak":
            tape = run["criterion_1_tape"]
            assert tape["noise_free_max_d_pos_cm"] <= 0.01
            assert tape["noise_free_max_d_head_deg"] <= 0.001


def test_criterion_2_met_on_a_60_minute_home_soak():
    c2 = json.loads(RECORD.read_text())["verdicts"]["criterion_2"]
    assert c2["met"] is True
    assert c2["runs"] == [{"minutes": 60.0, "checks": 6, "missing": [], "met": True}]
