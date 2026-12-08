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
