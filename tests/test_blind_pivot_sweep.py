# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_blind_pivot_sweep.py

What a pivot costs when its scan drops out part-way, on ground truth
(`tests/blind_pivot_sweep.py`). `PLAN-ros-alignment.md` 3.271 (Y1B of
`PLAN-body-agnostic.md`) measured it with blind pivots allowed: contact on 518
of 600 runs. 3.274 (Y1C) made a body that expects a scan refuse a turn while
its scan is unusable, and re-pinned these numbers. The sweep is
deterministic (seeded starts, seeded dropouts, a static house), so any change
to the veto or the simulator that moves them fails here and must be recorded
in its own section.

**3.274's bar is met:** no contact on any of the 600 dropout runs, and the
true gap kept at `min(G0, 1.0 cm)` on all of them. **Its progress pair is
met:** of 3.19 criterion 3's starts (gap under 3 cm, 30 degrees of room one
way), as many turn 30 degrees away once the scan is back as with it never
lost (91 of 100); all 100 are held still while it is out.

A measurement sweep (~75 s): in `tools/plan_section.py`'s `SLOW_FILES`, so it
runs nightly and under `ready --full`, not in the push gate's fast tier.
"""

import pytest

from tests import blind_pivot_sweep as bps

# 3.274's record, 2026-12-01: 3 houses x 100 starts x both ways, seed 0.
DROPOUT = {"runs": 600, "contact": 0, "kept": 190, "literal_kept": 116,
           "eligible": 146, "completed": 138, "kept_bar": 600}
CONTROL = {"runs": 600, "contact": 0, "kept": 183, "literal_kept": 109,
           "eligible": 146, "completed": 144, "kept_bar": 600}
BLIND = {"runs": 600, "contact": 0, "kept": 600, "literal_kept": 522,
         "eligible": 146, "completed": 0, "kept_bar": 600}
MIN_TRUE_GAP_CM = 1.0145         # every arm's closest approach (the control's, 3.271)
# 3.271's dropout arm before 3.274, for the record: contact 518, kept 3,
# completed 146 of 146 (nothing stopped a blind turn).

# The progress pair (3.274): 3.19 criterion 3's starts.
ESCAPE = {"starts": 100, "freed": 91, "held": 100, "contact": 0}
ESCAPE_CONTROL = {"starts": 100, "freed": 91, "contact": 0}


@pytest.fixture(scope="module")
def dropout():
    return bps.sweep("dropout")


@pytest.fixture(scope="module")
def control():
    return bps.sweep("control")


def _counts(s, keys):
    return {k: s[k] for k in keys}


def test_the_dropout_arm_is_the_recorded_one(dropout):
    s = bps.summary(dropout)
    assert _counts(s, DROPOUT) == DROPOUT
    assert s["min_G"] == pytest.approx(MIN_TRUE_GAP_CM, abs=1e-4)


def test_the_y1c_bar_is_met(dropout):
    """3.274's bar: no contact on any run, and min(G0, 1.0 cm) kept on 100%."""
    s = bps.summary(dropout)
    assert s["contact"] == 0
    assert all(bps.kept_bar(r) for r in dropout)
    assert s["y1c_met"]


def test_no_turn_is_made_blind(dropout):
    """The rule itself, seen from the sweep: not one degree turned in a
    period whose scan was unusable (3.271: from 0.1 s blind, 518 touches)."""
    assert max(r["blind_turned"] for r in dropout) == 0.0


def test_the_control_arm_never_touches(control):
    """The same runs with the scan always usable: the guard 3.19 pinned,
    unchanged by 3.274. Its true gap ends under 1.3 cm on most runs (the
    margin is kept against 1-degree scan returns, not the true rectangle),
    which is why 3.274's bar is written against 1.0 cm."""
    s = bps.summary(control)
    assert _counts(s, CONTROL) == CONTROL
    assert s["min_G"] == pytest.approx(MIN_TRUE_GAP_CM, abs=1e-4)


def test_a_dropout_run_never_ends_closer_than_its_control_twin(dropout, control):
    """Same starts, same order: refusing blind turns only ever holds a turn,
    so no dropout run comes closer to anything than its never-blind twin."""
    for r, c in zip(dropout, control):
        assert (r["x"], r["y"], r["theta"], r["dir"]) == (c["x"], c["y"], c["theta"], c["dir"])
        assert r["min_G"] >= c["min_G"] - 1e-9, (r, c)


def test_blind_throughout_holds_still():
    """The model's worst case: the scan out for the whole run. Before 3.274,
    596 of 600 touched; now none turns at all."""
    runs = bps.sweep("blind")
    s = bps.summary(runs)
    assert _counts(s, BLIND) == BLIND
    assert max(r["turned"] for r in runs) == 0.0


def test_the_progress_pair():
    """Can a robot close to something still turn away from it? Once the scan
    is back, as often as with it never lost; while it is out, never."""
    blind_first = bps.escape_summary(bps.escape_sweep(bps.ESCAPE_BLIND_PERIODS))
    never_blind = bps.escape_summary(bps.escape_sweep(0))
    assert _counts(blind_first, ESCAPE) == ESCAPE
    assert _counts(never_blind, ESCAPE_CONTROL) == ESCAPE_CONTROL
    # P1's bar, and the turn-away decision's number: >= the control's share.
    assert blind_first["freed_share"] >= never_blind["freed_share"]
