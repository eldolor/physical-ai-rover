# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.279: `felt_sweep.mission` must not leak `SIM_FLOOR_BAND` into later tests."""

import os

import pytest

from tests import felt_sweep


@pytest.mark.parametrize("before", [None, "1"])
@pytest.mark.parametrize("raises", [False, True])
def test_mission_restores_sim_floor_band(monkeypatch, before, raises):
    if before is None:
        monkeypatch.delenv("SIM_FLOOR_BAND", raising=False)
    else:
        monkeypatch.setenv("SIM_FLOOR_BAND", before)
    seen = []

    def fake(args):
        seen.append(os.environ.get("SIM_FLOOR_BAND"))
        if raises:
            raise RuntimeError("boom")
        return {}

    monkeypatch.setattr(felt_sweep, "_mission", fake)
    if raises:
        with pytest.raises(RuntimeError):
            felt_sweep.mission(())
    else:
        felt_sweep.mission(())
    assert seen == ["0"]                      # the survey still runs with the band withheld
    assert os.environ.get("SIM_FLOOR_BAND") == before
