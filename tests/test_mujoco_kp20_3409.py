# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.409: 3.329's harnesses re-recording at the firmware's kp 20, beside the
kp 200 records (docs/plans/ros-alignment/3.409-mujoco-kp20-rerecord.md).

Step A: every harness stamps the PID gains it ran on, writes where it is
told, and B-4's judge survives a lag sweep with no failing run (amendment
(a)). The kp 20 records' own pins are step C's.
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
