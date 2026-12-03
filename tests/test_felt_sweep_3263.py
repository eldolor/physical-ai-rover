# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.263: one paired start of the felt sweep (`tests/felt_sweep.py`), re-run
through the real path -- a regression of the felt obstacle shows as a push
that lasts, a re-send across a fresh mark, or less floor than today's code.
The recorded 24-pair and level runs are pinned in `tests/test_felt_3263.py`
from `evaluations/felt-3263/`. A measurement sweep: in SLOW_FILES."""

from tests import felt_sweep


def test_one_paired_start_felt_beats_today(monkeypatch):
    # `mission()` sets SIM_FLOOR_BAND=0 in os.environ and never restores it; under
    # xdist the next test on this worker (`test_near_field_3252`) then ran with no
    # floor band. Setting it through monkeypatch first has it put back at teardown.
    monkeypatch.setenv("SIM_FLOOR_BAND", "0")
    args = [a for a in felt_sweep.paired_args(12) if a[0] == "home_first_floor" and a[7] == 1]
    rows = {a[4]: felt_sweep.mission(a) for a in args}
    today, felt = rows[False], rows[True]
    assert today["push_s"] > 60.0                    # the board is met, and pushed, today
    assert felt["felt_marks"] >= 1
    assert all(e[1] <= 8.0 and e[2] <= 1.0 for e in felt["episodes"])
    assert felt["resends"] == 0
    assert felt["push_s"] <= 0.5 * today["push_s"]
    assert felt["free_m2"] >= today["free_m2"]
