# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.409: 3.329's harnesses re-recording at the firmware's kp 20, beside the
kp 200 records (docs/plans/ros-alignment/3.409-mujoco-kp20-rerecord.md).

Step A: every harness stamps the PID gains it ran on, writes where it is
told, and B-4's judge survives a lag sweep with no failing run (amendment
(a)). Step C: the kp 20 records pinned, and a prefix of each re-run on
the defaults, without `recorded_gains` (criteria 1, 3, 4, 5).
"""

from __future__ import annotations

import gzip
import importlib.util
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("mujoco", reason="MuJoCo is optional: requirements-mujoco.txt (3.329)")

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "evaluations" / "mujoco-3329"
sys.path.insert(0, str(ROOT))

FIRMWARE_PID = {"kp": 20.0, "ki": 2000.0, "kd": 0.0}       # ugv_config.h:315-317 (3.402)


def _load(rel):
    spec = importlib.util.spec_from_file_location("h3409_" + rel.replace("/", "_")[:-3], EVAL / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("rel", ["B/bars.py", "B2/bars.py", "B3/b4_sweep.py", "C/runs.py", "C2/runs.py"])
def test_every_harness_stamps_the_gains_it_runs_on(rel):
    assert _load(rel).provenance()["_pid"] == FIRMWARE_PID


def test_the_stamp_reads_the_params_the_run_builds(monkeypatch):
    """C's stamp follows `runs.params()`, so a run on other gains says so."""
    runs = _load("C/runs.py")
    from sim.mujoco_body.params import load_params
    runs.params.cache_clear()
    monkeypatch.setattr(runs, "params", lambda: load_params(tyre__friction=1.0, motor__pid_kp=200.0))
    assert runs.provenance()["_pid"]["kp"] == 200.0


def test_b4_lag_reads_and_writes_the_folder_it_is_given(tmp_path):
    lag = _load("B3/b4_lag.py")
    assert lag.OUT == EVAL / "B3" / "results" / "b4-lag"          # the default is unchanged
    lag.use_results(tmp_path)
    assert lag.OUT == tmp_path / "b4-lag"
    assert lag.B3_RUNS == tmp_path / "b4-runs-lag@40.json.gz"


def _age_record(folder, failing):
    """A minimal `age` record: one sampled run, and `failing` failing ones."""
    run = {"b3_failing": False, "T_after_move": 25.0, "b3_T_after_move": 25.0,
           "ages_moving_s": [0.1, 0.25], "ages_full_s": [0.25], "scan_parts_full_s": [0.1]}
    bad = dict(run, b3_failing=True, T_after_move=17.9, b3_T_after_move=17.86,
               ages_moving_s=[0.1, 0.3], ages_full_s=[0.3])
    (folder / "b4-lag").mkdir(parents=True)
    with gzip.open(folder / "b4-lag" / "runs-age.json.gz", "wt") as f:
        f.write(json.dumps([bad] * failing + [run]))
    (folder / "b4-lag" / "b4-lag.json").write_text(json.dumps({"age": {}}))


def test_a1_with_no_failing_runs_is_not_judged_and_does_not_crash(tmp_path):
    """Amendment (a): at kp 20 the lag sweep may have no run under 18 cm."""
    lag = _load("B3/b4_lag.py")
    _age_record(tmp_path, failing=0)
    lag.use_results(tmp_path)
    out = lag.judge()
    assert out["A1"]["judged"] is False and out["A_reproduced"] is None
    assert out["S1"] == {"admits": False, "sensor_stale_s": out["S1"]["sensor_stale_s"],
                         "max_total_age_s": 0.25}


def test_a1_with_failing_runs_is_judged_as_written(tmp_path):
    lag = _load("B3/b4_lag.py")
    _age_record(tmp_path, failing=2)
    lag.use_results(tmp_path)
    out = lag.judge()
    assert out["A1"]["confirmed"] is True and out["A1"]["failing_max_s"] == 0.3
    assert out["A_reproduced"]["ok"] is True
    assert "judged" not in out["A1"]


@pytest.mark.parametrize("rel,argv", [
    ("B/bars.py", ["--only"]),
    ("B/drive.py", ["--no-video"]),
    ("B2/bars.py", ["--only"]),
    ("B3/b4_sweep.py", ["--starts", "0"]),
    ("B3/b4_lag.py", ["age"]),
    ("C/runs.py", ["--only", "c1"]),
    ("C2/runs.py", ["--only", "r1"]),
])
def test_no_harness_writes_kp20_into_the_kp200_folder(rel, argv, monkeypatch):
    """Thermos: every harness still defaults to `results/`, the frozen kp 200
    records; a run on the kp 20 defaults that forgets the folder is refused
    before it runs or writes anything."""
    h = EVAL / rel
    before = {p: p.read_bytes() for p in (h.parent / "results").rglob("*") if p.is_file()}
    mod = _load(rel)
    monkeypatch.setattr(sys, "argv", [str(h), *argv])
    with pytest.raises(SystemExit, match="kp 200 records"):
        mod.main()
    after = {p: p.read_bytes() for p in (h.parent / "results").rglob("*") if p.is_file()}
    assert after == before


def test_the_guard_lets_the_kp20_folder_through(tmp_path):
    bars = _load("B/bars.py")
    bars.refuse_frozen(tmp_path, FIRMWARE_PID)
    bars.refuse_frozen(EVAL / "B" / "results", dict(FIRMWARE_PID, kp=200.0))


# -- step C: the kp 20 records, pinned ------------------------------------------
#
# Every test below runs on the defaults (params.yaml's kp 20), never on
# `recorded_gains`: criterion 5. Numbers are the records' own, cloud
# container, MuJoCo 4.1.0; tolerances as 3.329's pins, for another CPU.

KP20 = {
    "B": ["bars.json", "drive.json"],
    "B2": ["bars.json"],
    "C": ["c1.json", "c2_board.json", "c3_edges.json", "shag.json", "corner.json"],
    "C2": ["r1_rest.json", "c2_board_rocked.json", "c2_board_rug.json"],
}
C_COMMIT = "08d82292f"           # C's five and C2's three: one commit each (criterion 1)


def _kp20(part, name):
    return json.loads((EVAL / part / "results-kp20" / name).read_text())


def _stamps(rec):
    """Every provenance stamp in a record: its top level, or each bar's."""
    if "_pid" in rec:
        return [rec]
    return [v for v in rec.values() if isinstance(v, dict) and "_pid" in v]


@pytest.mark.parametrize("part,name", [(p, n) for p, ns in KP20.items() for n in ns])
def test_every_kp20_record_is_stamped_clean_at_the_firmware_gains(part, name):
    stamps = _stamps(_kp20(part, name))
    assert stamps
    for s in stamps:
        assert s["_pid"] == FIRMWARE_PID
        assert "+dirty" not in s["_commit"]


def test_the_b3_records_are_stamped_clean_at_the_firmware_gains():
    b4 = json.loads((EVAL / "B3" / "results-kp20" / "b4.json").read_text())
    lag = json.loads((EVAL / "B3" / "results-kp20" / "b4-lag" / "b4-lag.json").read_text())
    assert sorted(b4) == ["lag@40", "lidar@40", "main@40", "unclamped@40"]
    assert len(lag) == 14          # age, instant3 and the curve's 12 points
    for s in [*b4.values(), *lag.values()]:
        assert s["_pid"] == FIRMWARE_PID and "+dirty" not in s["_commit"]


def test_c_and_c2_each_share_one_commit():
    assert {_kp20("C", n)["_commit"] for n in KP20["C"]} == {C_COMMIT}
    assert {_kp20("C2", n)["_commit"] for n in KP20["C2"]} == {C_COMMIT}


# -- B and B2: the verdicts as recorded, and a prefix re-run ---------------------

def test_b_bars_recorded_at_kp20():
    b = _kp20("B", "bars.json")
    assert b["s1"]["met"] and b["s1"]["max_displacement_m"] < 1e-6
    ok = sum(s["pos_err_m"] <= 0.02 and s["yaw_err_deg"] <= 2.0 for s in b["b2"]["sequences"])
    assert ok == 12 and len(b["b2"]["sequences"]) == 50              # B2 NOT MET, as at kp 200
    assert b["b2"]["track_scrub"] == pytest.approx(4.297, abs=0.001)
    assert b["b5"]["met"] and b["b5"]["same"] == 10
    d = _kp20("B", "drive.json")["summary"]
    assert d["frames_with_contact"] == 0 and d["ended_in_kitchen"]
    assert d["end_error_m"] == pytest.approx(0.4009, abs=1e-4)


def test_b2_bars_recorded_at_kp20():
    b = _kp20("B2", "bars.json")
    assert not b["b1"]["met"] and b["b1"]["contract_passed"] == 24
    assert {h: r["share"] for h, r in b["b3"]["houses"].items()} == {
        "starter_house": 0.9632, "scaled_house": 0.9220, "home_first_floor": 0.8265, "complex_house": 0.8519}
    assert b["b6"]["met"]


def _bars():
    sys.path.insert(0, str(EVAL / "B"))
    return _load("B/bars.py")


def test_the_b2_scrub_fit_reruns_at_kp20():
    from sim.mujoco_body.params import load_params
    bars = _bars()
    cal = bars.fit_scrub(load_params(tyre__friction=bars.B2_FRICTION))
    assert cal["track_scrub"] == pytest.approx(4.297, abs=0.05)


B2_KP20 = {3329000: (10.48, 4.53), 3329001: (1.58, 1.39), 3329007: (0.19, 0.54),
           3329013: (0.82, 0.99), 3329019: (18.25, 8.37)}


@pytest.mark.parametrize("seed", sorted(B2_KP20))
def test_b2_sequences_rerun_at_kp20(seed):
    import math
    from sim.mujoco_body import model as M
    from sim.mujoco_body.params import load_params
    bars = _bars()
    params = load_params(tyre__friction=bars.B2_FRICTION)
    assert params.motor["pid_kp"] == FIRMWARE_PID["kp"]
    g = M.Geometry()
    body, ref = bars.run_sequence(bars.sequence(seed, g.wheel_r, g.track), params, 4.297416137840954)
    x, y, yaw = body.pose_world()
    cm, deg = B2_KP20[seed]
    assert math.hypot(x - ref.x, y - ref.y) * 100 == pytest.approx(cm, abs=0.3)
    assert abs(math.degrees(bars.wrap(yaw - ref.yaw))) == pytest.approx(deg, abs=0.2)


# -- B4 and B-4 ------------------------------------------------------------------

def _b4(name):
    return _load(f"B3/{name}.py")


def _seeded(house, x, y):
    import math
    import tests.footprint_sweep as fs
    sx, sy = min(fs.starts(house, 40, 0), key=lambda p: math.hypot(p[0] - x, p[1] - y))
    assert math.hypot(sx - x, sy - y) < 1e-3, "footprint_sweep's seeded starts moved: re-measure B4"
    return sx, sy


def test_b4_verdicts_recorded_at_kp20():
    """main and the D500 scan MET, lag NOT MET (1 run), the control fails
    (criterion 4): as at kp 200, with lag's count down from 4."""
    b4 = json.loads((EVAL / "B3" / "results-kp20" / "b4.json").read_text())
    stop = {k: v["verdicts"]["1 stopping distance"] for k, v in b4.items()}
    assert stop["main@40"]["met"] and stop["lidar@40"]["met"]
    assert not stop["lag@40"]["met"] and stop["lag@40"]["detail"].startswith("1/5760 ")
    assert not stop["unclamped@40"]["met"] and stop["unclamped@40"]["detail"].startswith("2257/5760 ")
    for k in ("main@40", "lidar@40", "lag@40"):
        assert all(v["met"] for n, v in b4[k]["verdicts"].items() if not n.startswith("1 "))


def test_b4_main_worst_run_reruns_at_kp20():
    """kp 20 moved main's worst run: 18.28 cm (kp 200's worst was 18.78 cm
    from another start)."""
    b4 = _b4("b4_sweep")
    sx, sy = _seeded("starter_house", 5.8756, 5.8288)
    r = b4.run("starter_house", sx, sy, 60, -1)
    assert r["T_after_move"] == pytest.approx(18.275, abs=0.3) and r["T_after_move"] >= 18.0
    assert r["contact_steps"] == 0 and r["max_P"] == 0.0


def test_b4_lag_failing_run_reruns_at_kp20():
    b4 = _b4("b4_sweep")
    sx, sy = _seeded("starter_house", 6.8603, 4.7628)
    r = b4.run("starter_house", sx, sy, 210, -1, lag=b4.LAG)
    assert r["T_after_move"] == pytest.approx(17.975, abs=0.3) and r["contact_steps"] == 0


def _judge_kp20():
    lag = _b4("b4_lag")
    lag.use_results(EVAL / "B3" / "results-kp20")
    return lag, lag.judge()


def test_b4lag_judged_at_kp20():
    """A reproduces, A1 confirmed (0.3 s on the 1 failing run), S1 does not
    admit 0.3 s, L1 NOT MET: 9 of 5,760 under 18 cm (MET at kp 200)."""
    _, j = _judge_kp20()
    assert j["A_reproduced"]["ok"]
    assert j["A1"]["confirmed"] and j["A1"]["failing_max_s"] == pytest.approx(0.3)
    assert not j["S1"]["admits"] and j["S1"]["max_total_age_s"] == pytest.approx(0.3)
    assert not j["L1"]["met"] and j["L1"]["under_18"] == 9
    assert j["L1"]["worst_T_cm"] == pytest.approx(17.74)


def test_b4lag_worst_runs_rerun_at_kp20():
    lag = _b4("b4_lag")
    r = lag.run_one("starter_house", 6.8603, 4.7628, 210, -1, "aged", 3)
    assert r["T_after_move"] == pytest.approx(17.97, abs=0.05)
    assert r["age_at_worst_s"] == pytest.approx(0.30) and r["scan_part_at_worst_s"] == pytest.approx(0.15)
    r = lag.run_one("starter_house", 5.8756, 5.8288, 60, -1, "instant", 3)
    assert r["T_after_move"] == pytest.approx(17.74, abs=0.05)


@pytest.mark.parametrize("name,under", [
    ("curve-instant-0@10", 0), ("curve-instant-1@10", 0), ("curve-instant-2@10", 0),
    ("curve-instant-3@10", 0), ("curve-instant-4@10", 0), ("curve-instant-6@10", 11),
    ("curve-instant-8@10", 70), ("curve-aged-0@10", 0), ("curve-aged-1@10", 0),
    ("curve-aged-2@10", 0), ("curve-aged-3@10", 0), ("curve-aged-4@10", 0)])
def test_b4lag_curve_recorded_at_kp20(name, under):
    r = json.loads((EVAL / "B3" / "results-kp20" / "b4-lag" / "b4-lag.json").read_text())[name]
    assert r["runs"] == 1440 and r["under_18"] == under and r["runs_with_contact_steps"] == 0


# -- C and C2: the bars, the tables' outcomes, a prefix re-run -------------------

def test_c1_r1_r2_recorded_at_kp20():
    assert all(r["met"] for r in _kp20("C", "c1.json")["rows"])
    assert _kp20("C2", "r1_rest.json")["_r1_met"]
    q = _kp20("C2", "c2_board_rocked.json")["_r2"]
    assert q["met"] and q["worst_tilt_error_deg"] <= 1.0 and q["least_near_underside_over_plate_at_start_m"] > 0


def test_the_c_tables_outcomes_at_kp20():
    assert {r["outcome"] for r in _kp20("C", "c3_edges.json")["rows"]} == {"crossed"}
    assert all(r["completed"] for r in _kp20("C", "shag.json")["rows"])
    assert all(r["stalled_at_step"] for r in _kp20("C", "corner.json")["rows"])
    assert {r["response"] for r in _kp20("C2", "c2_board_rocked.json")["rows"]} == {"slides"}


@pytest.fixture
def c_runs():
    sys.path.insert(0, str(EVAL / "C"))
    runs = _load("C/runs.py")
    runs.params.cache_clear()
    assert runs.params().motor["pid_kp"] == FIRMWARE_PID["kp"]
    yield runs
    runs.params.cache_clear()


def _same(row, rec, skip=("placement",)):
    for k, v in rec.items():
        if k in skip:
            continue
        if isinstance(v, float) and row[k] is not None:
            assert row[k] == pytest.approx(v, rel=1e-3, abs=1e-4), k
        else:
            assert row[k] == v, k


def _c1_job(x):
    arg = None
    if x["scene"].startswith("edge-"):
        _, kind, mm = x["scene"].split("-")
        arg = (kind, int(mm[:-2]) / 1000)
    return ("c1", (x["scene"], arg, x["house"]))


_C_PREFIX = [   # 3.329's prefix, the same rows of the kp 20 records
    ("c1.json", _c1_job, 22),
    ("c3_edges.json", lambda x: ("c3", (x["edge"], x["height_m"], x["angle_deg"], x["speed_m_s"], x["i"])), 0),
    ("c3_edges.json", lambda x: ("c3", (x["edge"], x["height_m"], x["angle_deg"], x["speed_m_s"], x["i"])), 387),
    ("c2_board.json", lambda x: ("c2", (x["speed_m_s"], x["i"])), 0),
    ("c2_board.json", lambda x: ("c2", (x["speed_m_s"], x["i"])), 5),
    ("shag.json", lambda x: ("shag", (x["floor"], x["test"], x["angle_deg"], x["speed_m_s"], x["i"])), 15),
    ("corner.json", lambda x: ("corner", (x["speed_m_s"], x["i"])), 7),
]


@pytest.mark.parametrize("name,job_of,i", _C_PREFIX)
def test_a_prefix_of_each_c_record_reruns_at_kp20(c_runs, name, job_of, i):
    rec = _kp20("C", name)["rows"][i]
    row = c_runs.run_job(job_of(rec))
    _same(row, rec)
    assert row["placement"]["cell"] == rec["placement"]["cell"]


@pytest.fixture
def c2_runs():
    runs2 = _load("C2/runs.py")
    runs2.C.params.cache_clear()
    assert runs2.C.params().motor["pid_kp"] == FIRMWARE_PID["kp"]
    yield runs2
    runs2.C.params.cache_clear()


@pytest.mark.parametrize("name,i", [("c2_board_rocked.json", 0), ("c2_board_rug.json", 14)])
def test_c2_rows_rerun_at_kp20(c2_runs, name, i):
    rec = _kp20("C2", name)["rows"][i]
    row = c2_runs.run_job(("c2v", (rec["speed_m_s"], rec["i"], rec["variant"])))
    _same(row, rec)


def test_an_r1_row_reruns_at_kp20(c2_runs):
    rec = _kp20("C2", "r1_rest.json")["rows"][2]
    _same(c2_runs.run_job(("r1", (rec["scene"], rec["preferred_house"]))), rec)
