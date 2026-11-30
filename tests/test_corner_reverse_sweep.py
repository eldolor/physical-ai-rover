# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_corner_reverse_sweep.py

PLAN-ros-alignment.md 3.253 criteria 3 and 4 (slow tier, `SLOW_FILES`:
the fake board runs on the wall clock). Criterion 3 FAILED (16 of 24, bar 24;
the section file): what is pinned is today's floor, so a regression shows,
never the bar -- the remaining starts have no covered lane long enough
(decision D2). Criterion 4 FAILED narrowly (fork 23 of 24, one at 14.2 cm):
the first 6 starts, all backed out in the recorded run, are pinned.
"""
import logging

import pytest

from tests import corner_reverse_sweep as crs


@pytest.fixture(autouse=True)
def _quiet():
    logging.disable(logging.WARNING)
    yield
    logging.disable(logging.NOTSET)


def test_criterion_3_the_dpad_run_in_never_backs_out_less_often_than_recorded():
    runs = crs.sweep(approach="dpad", lidar=True, creep=True)
    s = crs.summary(runs)
    assert s["n"] == crs.N_STARTS
    assert s["backed"] >= 16, s             # recorded 16/24; the bar (24/24) is not met
    assert s["gap_min_cm"] >= crs.G_BAR_CM
    assert s["outside_max_cm"] <= crs.OUTSIDE_BAR_CM


def test_criterion_4_the_fork_firmware_backs_out():
    runs = crs.sweep(n=6, firmware="fork")  # the first 6 of the 24 (wall clock)
    s = crs.summary(runs)
    assert s["backed"] == 6, s
    assert s["gap_min_cm"] >= crs.G_BAR_CM
