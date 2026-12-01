# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_blind_pivot_sweep.py

`PLAN-ros-alignment.md` 3.271 (Y1B of `PLAN-body-agnostic.md`): what a pivot
costs when its scan drops out part-way, on ground truth
(`tests/blind_pivot_sweep.py`). The numbers are the 2026-12-01 run's, pinned
exactly: the sweep is deterministic (seeded starts, seeded dropouts, a static
house), so any change to the veto or the simulator that moves them fails here
and must be recorded in its own section.

**The bar was NOT met** (no contact on any start; clearance kept on >= 95%):
blind pivots touch on 518 of 600 runs. The follow-up that refuses them is
proposed in the section file; when it lands it re-pins these numbers.

A measurement sweep (~55 s): in `tools/plan_section.py`'s `SLOW_FILES`, so it
runs nightly and under `ready --full`, not in the push gate's fast tier.
"""

import pytest

from tests import blind_pivot_sweep as bps

# 3.271's record, 2026-12-01: 3 houses x 100 starts x both ways, seed 0.
DROPOUT = {"runs": 600, "contact": 518, "kept": 3, "literal_kept": 3,
           "eligible": 146, "completed": 146}
CONTROL = {"runs": 600, "contact": 0, "kept": 183, "literal_kept": 109,
           "eligible": 146, "completed": 144}
SHORTEST_TOUCHING_WINDOW = 3      # periods: a 0.15 s dropout was enough to touch
EARLIEST_TOUCH_PERIOD = 2         # ... in its 2nd blind period (0.1 s blind)


@pytest.fixture(scope="module")
def dropout():
    return bps.sweep("dropout")


@pytest.fixture(scope="module")
def control():
    return bps.sweep("control")


def _counts(s):
    return {k: s[k] for k in DROPOUT}


def test_the_dropout_arm_is_the_recorded_one(dropout):
    s = bps.summary(dropout)
    assert _counts(s) == DROPOUT
    assert s["min_G"] == 0.0


def test_the_bar_is_not_met(dropout):
    """3.271's verdict: FAILED on both parts. If this starts passing, blind
    pivots changed -- record it in that change's section, not here."""
    s = bps.summary(dropout)
    assert s["contact"] > 0
    assert s["kept_share"] < bps.CLEARANCE_SHARE_BAR
    assert not s["met"]


def test_a_short_dropout_is_enough_to_touch(dropout):
    touched = [r for r in dropout if bps.touched(r)]
    windows = [min(r["length"], bps.PERIODS - r["onset"]) for r in touched]
    assert min(windows) == SHORTEST_TOUCHING_WINDOW


def test_the_control_arm_never_touches(control):
    """The same runs with the scan always usable: the guard 3.19 pinned.
    Its true gap ends under 1.3 cm on most runs (the margin is kept against
    1-degree scan returns, not the true rectangle), which is why the bar's
    second part fails without any dropout too (the section file's record)."""
    s = bps.summary(control)
    assert _counts(s) == CONTROL
    assert s["min_G"] >= 1.0


def test_every_touch_came_from_turning_blind(dropout, control):
    """Same starts, same order: every dropout run that touched first touched
    in a period whose scan was unusable, and its control twin never touched
    (bug pass: `blind_turned > 0` alone did not place the touch)."""
    for r, c in zip(dropout, control):
        assert (r["x"], r["y"], r["theta"], r["dir"]) == (c["x"], c["y"], c["theta"], c["dir"])
        if bps.touched(r):
            assert r["first_touch"] is not None and r["touch_blind"], r
            assert not bps.touched(c)
    touched = [r for r in dropout if bps.touched(r)]
    assert min(r["first_touch"] - r["onset"] + 1 for r in touched) == EARLIEST_TOUCH_PERIOD
