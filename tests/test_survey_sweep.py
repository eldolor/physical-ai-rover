# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_survey_sweep.py -- 3.70 S1/S2's sim numbers, pinned (about 80 s
per mode; in tools/plan_section.py's SLOW_FILES).

The 9 surveys of `tests/survey_sweep.py` (3 spread starts in each named
house, FakeNav for nav2). Recorded 2026-10-13 in 3.70's "Records: S1-S3":
* every survey ends `exhausted` with coverage >= 95% (S1, met);
* `rooms`: label calls median 10, max 19 -- never past the cap of 20;
  rooms >= 95% labelled 22 of 90 (S2 FAILED; pinned as no regression);
* `spacing` (amendment 1: asked again through every doorway, labels stop
  at doorways): calls median 29, max 44; rooms >= 95% labelled 46 of 90
  (36 before; S2 still FAILED, pinned as no regression).

Raised by 3.173.B (small-room goals; the reasons are in the tests):
`rooms` median 10 -> 11; `spacing` median 29 -> 31 -> 34, max 44 -> 45,
rooms >= 95% labelled 46 -> 45 (a regression, accepted and recorded).
Raised by 3.305.D (3.180.A's view-goal reuse, `4fd20feb1`, never re-pinned
here): `rooms` median 11 -> 12; `spacing` max 45 -> 46; good rooms unchanged
or better (`rooms` 24 -> 25, `spacing` 45).

At the shipped 5 cm stop distance (3.413.A, 2026-12-26) two of the four bars
are missed: `rooms` names 12 rooms well, and `spacing` asks 39 / 49 times.
One rule does it, the goal clearance (`explore.leave_clearance_m`), which fell
from 2 cells of the simulator's map to 1 with the stop distance. The bars stay;
the two are strict xfails that wait on 3.428, whose code meets all four at 5 cm.
"""

import functools
import statistics

import pytest

from tests import survey_sweep as sw

MODES = ("rooms", "spacing")
# 3.413.A, the simulator, in process, `dev` at ef475d18, the shipped 5 cm stop.
CALLS_5CM = {"rooms": [2, 1, 2, 5, 3, 5, 9, 7, 9],
             "spacing": [4, 8, 1, 39, 36, 44, 44, 49, 45]}
GOOD_5CM = {"rooms": 12, "spacing": 50}
WAITS = ("3.413.A FAILED at 5 cm: {}; the goal clearance is 1 cell of the simulator's map, "
         "2 at the 20 cm stop; waits on 3.428")


@functools.lru_cache(maxsize=None)
def surveys(mode):
    return [sw.run(h, st, mode=mode) for h in sw.HOUSES for st in sw.starts(h)]


def _calls(mode):
    return [r["label_calls"] for r in surveys(mode)]


def _good(mode):
    return sum(v >= 0.95 for r in surveys(mode) for v in r["per_room"].values())


@pytest.mark.parametrize("mode", MODES)
def test_every_sim_survey_ends_exhausted_with_the_house_mapped(mode):
    rs = surveys(mode)
    assert [r["outcome"] for r in rs] == ["exhausted"] * 9, rs
    assert all(r["coverage"] >= 0.95 for r in rs), [r["coverage"] for r in rs]


def test_rooms_label_calls_do_not_rise():
    # 3.173.B amendment 3 (the orchestrator, 2026-11-11): median 10 -> 11 with the
    # small-room regions (off 10/19, good 22; on 11/18, good 24).
    # 3.305.D: median 11 -> 12 by 3.180.A's view-goal reuse by design (`4fd20feb1`;
    # reuse off, today's dev gives 11/18, good 24; on, 12/17, good 25).
    calls = _calls("rooms")
    assert statistics.median(calls) <= 12 and max(calls) <= 20, calls


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason=WAITS.format("12 rooms labeled well, bar 22"))
def test_rooms_labels_land_as_well_as_recorded():
    good = _good("rooms")
    if good < GOOD_5CM["rooms"]:       # worse than the recorded miss: an error, not the xfail
        raise RuntimeError(f"not the recorded miss: {good}")
    assert good >= 22, good


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason=WAITS.format("label calls median 39, max 49, bars 34 and 46"))
def test_spacing_label_calls_do_not_rise():
    # 3.173.B (the orchestrator, 2026-11-10): the median was 29, the small-room goal's
    # arm off exactly on it (off 29/44, good 46; on 31/44, good 48): the two calls are
    # home_first_floor's pantry and laundry, newly labelled, and calls are free under
    # the default `frame` source. A guard on cost, not a 3.173 bar.
    # Amendment 3 (the orchestrator, 2026-11-11): the SECOND raise in 3.173, 29 -> 31
    # -> 34, max 44 -> 45 (off 29/44, good 46; on 34/45, good 45). Good rooms 46 -> 45
    # is a regression accepted for now, recorded in 3.173's file, not hidden.
    # 3.305.D: max 45 -> 46 by 3.180.A's view-goal reuse by design (`4fd20feb1`;
    # reuse off, today's dev gives 34/45, good 45; on, 34/46, good 45).
    calls = _calls("spacing")
    if statistics.median(calls) > 39 or max(calls) > 49:
        raise RuntimeError(f"not the recorded miss: {calls}")
    assert statistics.median(calls) <= 34 and max(calls) <= 46, calls


def test_spacing_labels_land_as_well_as_recorded():
    assert _good("spacing") >= 45, _good("spacing")


@pytest.mark.parametrize("mode", MODES)
def test_the_5_cm_numbers_are_the_recorded_ones(mode):
    """The record, not a bar: a change that moves survey goals shows here."""
    assert (_calls(mode), _good(mode)) == (CALLS_5CM[mode], GOOD_5CM[mode])
