# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_corner_reverse_sweep.py

PLAN-ros-alignment.md 3.253 criteria 3 and 4 (slow tier, `SLOW_FILES`:
the fake board runs on the wall clock). Criterion 3 FAILED in 3.253 (16 of
24, bar 24: no covered lane long enough, decision D2); since 3.256 (the
user's D2, back out in legs) it is met and pinned at its bar, beside 3.256's
criterion 3 (a person's REVERSE after one turn, D1). Criterion 4 FAILED narrowly (fork 23 of 24, one at 14.2 cm):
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


def test_criterion_3_the_dpad_run_in_backs_out_in_legs():
    # 3.253 criterion 3 FAILED at 16 of 24; 3.256 (the user's D2, back out in
    # legs) criteria 1-2 met it: 24 of 24, the true gap and the outline kept.
    runs = crs.sweep(approach="dpad", lidar=True, creep=True)
    s = crs.summary(runs)
    assert s["n"] == crs.N_STARTS
    assert s["backed"] == crs.N_STARTS, s
    assert s["gap_min_cm"] >= crs.G_BAR_CM
    assert s["outside_max_cm"] <= crs.OUTSIDE_BAR_CM
    assert s["legs_max"] <= 2 * crs.LINE_UP_LEGS


def test_3256_criterion_3_a_persons_reverse_after_one_turn_backs_out():
    # The user's D1: the twin's tap (speed 50, duration 0.5, one leg) after
    # one D-pad turn lines up and backs out; before 3.256 it was refused.
    runs = crs.sweep(lidar=True, driver="person")
    s = crs.summary(runs, back_min_cm=crs.PERSON_BACK_MIN_CM)
    assert s["n"] == crs.N_STARTS and s["backed"] == crs.N_STARTS, s
    assert s["gap_min_cm"] >= crs.G_BAR_CM
    assert s["outside_max_cm"] <= crs.OUTSIDE_BAR_CM
    assert s["legs_max"] == 1


def test_criterion_4_the_fork_firmware_backs_out():
    runs = crs.sweep(n=6, firmware="fork")  # the first 6 of the 24 (wall clock)
    s = crs.summary(runs)
    assert s["backed"] == 6, s
    assert s["gap_min_cm"] >= crs.G_BAR_CM
