# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.354: the MuJoCo body's hardwood fit (3.329 section E1, fit-only).

The bars and results are in docs/plans/ros-alignment/3.354-rover-e-fit.md;
the numbers were measured by `evaluations/mujoco-3329/fit/fit.py` into
`evaluations/mujoco-3329/fit/results/fit.json`. Pinned here: the fitted set
and the loader, params.yaml's defaults left as they were, the recorded
per-condition numbers and verdicts, a re-run of the fitted set reproducing
them, and the fit's optimum against its grid neighbours. Skipped cleanly
without MuJoCo.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FITDIR = ROOT / "evaluations" / "mujoco-3329" / "fit"
RECORD = json.loads((FITDIR / "results" / "fit.json").read_text())

from sim.mujoco_body.params import FITS, load_fit, load_params  # noqa: E402


def _fit_module():
    pytest.importorskip("mujoco", reason="MuJoCo is optional: requirements-mujoco.txt (3.329)")
    spec = importlib.util.spec_from_file_location("fit_3354", FITDIR / "fit.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# -- the fitted set and its loader (no MuJoCo needed) ------------------------------

def test_the_fitted_set_holds_the_recorded_values():
    fit = load_fit("hardwood_fit")
    assert fit.params.mass["whole_kg"] == 2.903
    assert (fit.params.motor["pid_kp"], fit.params.motor["pid_ki"], fit.params.motor["pid_kd"]) == (20.0, 2000.0, 0.0)
    assert fit.params.tyre["friction"] == 0.21
    assert fit.harness == {"route_latency_s": 0.055}
    assert RECORD["fit"]["friction"]["best"] == 0.21
    assert RECORD["fit"]["route_latency_s"]["best"] == 0.055
    assert RECORD["fitted_set"]["overrides"] == fit.overrides


def test_the_defaults_did_not_move():
    """The fit lives in its named set; params.yaml's mass and friction are
    what 3.329.C's predictions, 3.329.J and 3.351 were run on. Its PID gains
    are the firmware's since 3.402 (those runs used kp 200:
    `tests/mujoco_records.py`)."""
    P = load_params()
    assert P.mass["whole_kg"] == 4.0
    assert P.tyre["friction"] == 0.7
    assert (P.motor["pid_kp"], P.motor["pid_ki"], P.motor["pid_kd"]) == (20.0, 2000.0, 0.0)


def test_the_loader_refuses_what_it_cannot_read(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        load_fit("../params")
    import sim.mujoco_body.params as prm
    monkeypatch.setattr(prm, "FITS", tmp_path)
    cases = {
        "bad_key": "fit: bad_key\noverrides:\n  tyre:\n    grip: 1.0\n",
        "bad_harness": "fit: bad_harness\nharness:\n  lag_s: 0.1\n",
        "bad_top": "fit: bad_top\nextra: 1\n",
        "bad_name": "fit: other\n",
        "empty": "",
        "empty_section": "fit: empty_section\noverrides:\n  tyre:\n",
        "scalar_section": "fit: scalar_section\noverrides:\n  tyre: 0.5\n",
        "text_latency": "fit: text_latency\nharness:\n  route_latency_s: '0.05'\n",
        "negative_latency": "fit: negative_latency\nharness:\n  route_latency_s: -0.01\n",
        "inf_latency": "fit: inf_latency\nharness:\n  route_latency_s: .inf\n",
        "inf_value": "fit: inf_value\noverrides:\n  tyre:\n    friction: .inf\n",
        "list_value": "fit: list_value\noverrides:\n  tyre:\n    friction: [1]\n",
    }
    for name, text in cases.items():
        (tmp_path / f"{name}.yaml").write_text(text)
        with pytest.raises(ValueError):
            prm.load_fit(name)
    assert FITS.name == "fits"


# -- the recorded numbers ------------------------------------------------------------

ROVER = {"D1 HW 0.10": (0.0149, False), "D1 HW 0.40": (0.0858, True), "D1 HW 0.50": (0.1000, False),
         "D2 HW 90deg w2.5": (40.84, False), "D2 HW 90deg w5": (42.82, True),
         "D2 HW 180deg w2.5": (83.36, True), "D3 HW 0.20 2.00m": (0.1524, False)}
AFTER = {"D1 HW 0.10": 0.0155, "D1 HW 0.40": 0.0861, "D1 HW 0.50": 0.1211,
         "D2 HW 90deg w2.5": 35.03, "D2 HW 90deg w5": 33.10, "D2 HW 180deg w2.5": 73.57,
         "D3 HW 0.20 2.00m": 0.0}
VERDICT = {"D1 HW 0.40": "MET", "D2 HW 90deg w5": "FAILED", "D2 HW 180deg w2.5": "FAILED"}


def test_the_recorded_table():
    rows = {r["condition"]: r for r in RECORD["table"]}
    assert set(rows) == set(ROVER)
    for k, (rover, fit) in ROVER.items():
        r = rows[k]
        assert r["rover"] == pytest.approx(rover, abs=1e-4 if "D2" not in k else 1e-2), k
        assert (r["status"] == "fit") is fit, k
        assert r["mujoco_after"] == pytest.approx(AFTER[k], abs=1e-4 if "D2" not in k else 1e-2), k
        assert r["verdict"] == VERDICT.get(k, "data insufficient (not judged)"), k
    fit = RECORD["fit"]
    assert fit["settled"] is True and len(fit["rounds"]) == 2       # amendment 1
    assert fit["friction"]["latency_s"] == 0.055
    assert fit["friction"]["below_physical_floor"] is True
    assert fit["friction"]["objective"] == pytest.approx(0.2270, abs=1e-3)
    assert fit["friction"]["capped_rows"] == 0 and fit["route_latency_s"]["capped_rows"] == 0


def test_the_e5_proposal_is_recorded_not_applied():
    e5 = RECORD["e5"]
    assert e5["DECEL_M_S2"]["proposed"] == pytest.approx(0.932, abs=1e-3)     # gross (amendment 1)
    assert e5["track_scrub"]["proposed"] == pytest.approx(2.244, abs=1e-3)
    assert e5["HOLD_BELOW_M_S"]["proposed"] is None
    assert e5["DECEL_M_S2"]["n_conditions"] == 1 and e5["track_scrub"]["n_conditions"] == 2
    from robot.body import nominal
    from robot.safety import DECEL_M_S2
    from sim.mock_robot import HOLD_BELOW_M_S
    assert DECEL_M_S2 == 0.5 and HOLD_BELOW_M_S == 0.10
    assert nominal().calibration.track_scrub == 1.0


def test_d3_tape_notes_are_read_not_guessed():
    f = _fit_module()
    assert f.tape_lateral_m("6 in left") == pytest.approx(6 * 0.0254)
    assert f.tape_lateral_m("4 in right; wove left then right") == pytest.approx(-4 * 0.0254)
    assert f.tape_lateral_m("centred; wove") == 0.0
    with pytest.raises(ValueError):
        f.tape_lateral_m("about a foot left")


def test_the_rover_values_come_from_the_csv():
    f = _fit_module()
    rover = f.rover_conditions()
    for k, c in rover.items():
        assert c["value"] == pytest.approx(RECORD["rover"][k]["value"], rel=1e-12), k
        assert c["fit"] == RECORD["rover"][k]["fit"], k


# -- a re-run reproduces them (MuJoCo) --------------------------------------------------

def test_the_fitted_set_reproduces_the_record():
    f = _fit_module()
    fit = load_fit("hardwood_fit")
    after = f.measure(fit.params, fit.harness["route_latency_s"])
    rows = {r["condition"]: r for r in RECORD["table"]}
    for k, v in after.items():
        # MuJoCo is bit-for-bit on one build (B5); across builds a contact-rich
        # run may drift in its last digits, so the siblings' tolerances.
        assert v == pytest.approx(rows[k]["mujoco_after"], abs=1e-4 if "D2" not in k else 1e-2), k


def test_the_fit_is_the_grid_optimum_locally():
    """Step 3's friction (at step 4's latency, amendment 1) and step 4's
    latency each beat their grid neighbours."""
    f = _fit_module()
    rover = f.rover_conditions()
    pivots = [c for c in rover.values() if c["kind"] == "pivot" and c["fit"]]

    def friction_objective(mu):
        P = load_params(**f.SET_VALUES, tyre__friction=mu)
        return max(abs(f.run_pivot(P, c["angle_deg"], c["w_rad_s"], 0.055)["turn_deg"] - c["value"]) / c["value"]
                   for c in pivots)
    best = friction_objective(0.21)
    assert best == pytest.approx(RECORD["fit"]["friction"]["objective"], abs=1e-6)
    assert friction_objective(0.20) > best and friction_objective(0.22) > best
    stop = rover["D1 HW 0.40"]
    P = load_params(**f.SET_VALUES, tyre__friction=0.21)

    def latency_objective(lat):
        return abs(f.run_stop(P, stop["v_m_s"], lat)["stop_m"] - stop["value"])
    # The setpoint is read by the board loop every 10 ms, so latencies inside
    # one loop tie; the grid's tie-break takes the lower (0.055 = 0.060).
    best = latency_objective(0.055)
    assert latency_objective(0.050) > best
    assert latency_objective(0.060) == pytest.approx(best, abs=1e-6)
    assert latency_objective(0.045) > best and latency_objective(0.065) > best
