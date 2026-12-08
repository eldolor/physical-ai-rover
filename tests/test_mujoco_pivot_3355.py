# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.355: the MuJoCo body's pivot structures (S1 the middle axle's load
share, S2 the crowned tyre, S3 lateral tyre compliance), each an option off
by default, and the record of fitting them to 3.352's hardwood runs
(`evaluations/mujoco-3329/fit/pivot_structure.py`)."""

from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path

import pytest

pytest.importorskip("mujoco")

from sim.mujoco_body import model as M  # noqa: E402
from sim.mujoco_body.params import load_fit, load_params  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIT_DIR = ROOT / "evaluations" / "mujoco-3329" / "fit"
RECORD_PATH = FIT_DIR / "results" / "pivot_structure.json"


def _harness():
    spec = importlib.util.spec_from_file_location("pivot_structure_3355", FIT_DIR / "pivot_structure.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_every_option_is_off_by_default():
    P = load_params()
    assert P.suspension["middle_load_share"] is None
    assert P.tyre["profile"] == "cylinder"
    assert P.tyre["lateral_stiffness_n_m"] is None
    for P in (load_params(), load_fit("hardwood_fit").params):
        xml = M.mjcf(P, M.Geometry(), visuals=False)
        assert "ellipsoid" not in xml and 'name="lat_' not in xml
        assert xml.count('type="cylinder" size="0.04 0.02125"') == 12   # six collision, six visual


def test_off_options_leave_the_springs_as_they_were():
    """S1 off is today's equal springs: the loads are a + b x."""
    P = load_params()
    mm = M.mass_model(P, M.Geometry())
    assert mm["springref"]["L1"] == pytest.approx(-0.010)


def test_middle_share_loads_balance_weight_and_moment():
    geo = M.Geometry()
    for share, com_x in ((0.2, 0.0), (0.5, 0.01), (0.6, -0.005)):
        loads = M.middle_share_loads(share, 20.0, com_x, geo)
        assert sum(loads.values()) == pytest.approx(20.0)
        assert loads["L1"] + loads["R1"] == pytest.approx(share * 20.0)
        moment = sum(loads[n] * geo.wheel_pos()[n][0] for n in M.WHEELS)
        assert moment == pytest.approx(20.0 * com_x)
    with pytest.raises(ValueError):
        M.middle_share_loads(1.0, 20.0, 0.0, geo)
    with pytest.raises(ValueError):
        M.middle_share_loads(0.5, 20.0, 0.2, geo)          # an outer wheel unloaded


def test_a_body_with_each_option_rests_level_at_mid_travel():
    from sim.mujoco_body.body import MujocoBody
    for opt in ({"suspension__middle_load_share": 0.5}, {"tyre__profile": "crowned"},
                {"tyre__lateral_stiffness_n_m": 5000.0}):
        b = MujocoBody(None, params=load_params(**opt))
        for n in M.WHEELS:
            q = b.d.qpos[b.m.jnt_qposadr[b.m.joint(f"susp_{n}").id]]
            assert abs(q) < 0.002, (opt, n, q)
        assert b.speed() < 1e-3


def test_options_refuse_what_they_cannot_build():
    geo = M.Geometry()
    with pytest.raises(ValueError):
        M.tyre_shape(load_params(tyre__profile="square"), geo)
    for k in (0.0, -5.0, math.inf):
        with pytest.raises(ValueError):
            M.tyre_shape(load_params(tyre__lateral_stiffness_n_m=k), geo)


# -- the record (pivot_structure.json) ------------------------------------------------

@pytest.fixture(scope="module")
def record():
    return json.loads(RECORD_PATH.read_text())


def _cond(s, name):
    return next(r for r in s["verdict"]["table"] if r["condition"] == name)


def test_each_structure_alone_failed_and_the_combination_met(record):
    S = record["structures"]
    expect = {"S1": (False, 0.255), "S2": (False, 0.145), "S3": (False, 0.213), "S1+S2+S3": (True, 0.071)}
    assert set(S) == set(expect)
    for k, (met, obj) in expect.items():
        assert S[k]["verdict"]["met"] is met, k
        assert S[k]["objective"] == pytest.approx(obj, abs=0.0006), k
        assert S[k]["settled"] is True, k
        assert S[k]["friction"] == 0.40, k                 # every one presses the floor
        assert S[k]["verdict"]["T2"] and S[k]["verdict"]["T3"], k
    assert S["S1"]["option"] == {"suspension__middle_load_share": 0.20}
    assert S["S3"]["option"] == {"tyre__lateral_stiffness_n_m": 1000.0}
    assert record["winner"] == "S1+S2+S3" and record["partial"] is False
    combo = S["S1+S2+S3"]
    assert combo["option"] == {"suspension__middle_load_share": 0.40, "tyre__profile": "crowned",
                               "tyre__lateral_stiffness_n_m": 1000.0}
    assert combo["route_latency_s"] == 0.085
    assert sorted(combo["at_bound"]) == ["friction", "tyre__lateral_stiffness_n_m"]


def test_the_combination_per_condition(record):
    s = record["structures"]["S1+S2+S3"]
    want = {"D1 HW 0.40": (0.0856, True), "D2 HW 90deg w5": (39.77, True), "D2 HW 180deg w2.5": (86.02, True)}
    for k, (v, inside) in want.items():
        r = _cond(s, k)
        assert r["status"] == "fit" and r["mujoco"] == pytest.approx(v, rel=1e-3) and r["inside"] is inside, k
    # The turn is matched by a chassis/wheels ratio above the Rover's (0.44-0.47).
    for k in ("D2 HW 90deg w5", "D2 HW 180deg w2.5"):
        assert 0.48 < s["conditions"][k]["ratio"] < 0.51


def test_the_v2_set_is_the_winner_and_reproduces_its_record(record):
    import sys
    fit = load_fit("hardwood_fit_v2")
    combo = record["structures"]["S1+S2+S3"]
    for k, v in combo["option"].items():
        assert fit.overrides[k] == v
    assert fit.overrides["tyre__friction"] == combo["friction"]
    assert fit.harness["route_latency_s"] == combo["route_latency_s"]
    got = _harness().measure_detail(fit.params, fit.harness["route_latency_s"])
    assert str(FIT_DIR) not in sys.path      # the harness leaves its directory off the path
    # 3.354's tolerances: contact-heavy runs drift in their last digits across builds.
    for k, c in combo["conditions"].items():
        assert got[k]["value"] == pytest.approx(c["value"], abs=1e-4 if "D2" not in k else 1e-2), k


def test_hardwood_fit_is_unchanged():
    fit = load_fit("hardwood_fit")
    assert fit.overrides["tyre__friction"] == 0.21 and fit.harness["route_latency_s"] == 0.055
    assert "suspension__middle_load_share" not in fit.overrides
