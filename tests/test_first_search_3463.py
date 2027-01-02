# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.463.B: why a first search never sights its target. SIMULATOR, with 3.460's
stand-in for the detector. The causes' order on made-up rows, and the run's own
numbers read off the committed rows; the harness is not run here."""
import importlib.util
import json
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1] / "evaluations" / "first-search-3463"
spec = importlib.util.spec_from_file_location("why_3463", HERE / "why.py")
why = importlib.util.module_from_spec(spec)
spec.loader.exec_module(why)


def made_up(known="...", seen="000", ended="exhausted", hit=(), viewing=((0, 0),), things=((1, 0),)):
    """A house of one row of cells."""
    return {"things": [list(t) for t in things], "map": known, "seen": seen, "outcome": ended,
            "viewing": [list(viewing)] + [[]] * (len(things) - 1),
            "frames": [[0.0, 0.0, 0.0, 0.0, 0.0, [], "a", "W"], [1.0, 0.0, 0.0, 0.0, 0.0, list(hit), "m", "W"]]}


TWO = ((0, 0), (2, 0))          # two things of the name: one on the map, one off it
# For each two causes that one find can fit: a row that fits both, and one that fits the later alone.
BOTH = {
    (why.MISSED, why.UNSEEABLE): (made_up(hit=[0], viewing=()), made_up(viewing=())),
    (why.MISSED, why.COUNTED): (made_up(hit=[0], seen="010"), made_up(seen="010")),
    (why.MISSED, why.GIVEN_UP): (made_up(hit=[0]), made_up()),
    (why.MISSED, why.OFF_MAP): (made_up(hit=[0], known=".?."), made_up(known=".?.")),
    (why.MISSED, why.TIME): (made_up(hit=[0], ended="out_of_budget"), made_up(ended="out_of_budget")),
    (why.UNSEEABLE, why.COUNTED): (made_up(viewing=(), seen="010"), made_up(seen="010")),
    (why.UNSEEABLE, why.GIVEN_UP): (made_up(viewing=()), made_up()),
    (why.UNSEEABLE, why.OFF_MAP): (made_up(viewing=(), known=".?."), made_up(known=".?.")),
    (why.UNSEEABLE, why.TIME): (made_up(viewing=(), ended="out_of_budget"), made_up(ended="out_of_budget")),
    (why.COUNTED, why.GIVEN_UP): (made_up(seen="100", things=TWO), made_up(things=TWO)),
    (why.COUNTED, why.OFF_MAP): (made_up(seen="100", known="..?", things=TWO), made_up(known="???", things=TWO)),
    (why.COUNTED, why.TIME): (made_up(seen="100", things=TWO, ended="out_of_budget"),
                              made_up(things=TWO, ended="out_of_budget")),
    (why.GIVEN_UP, why.OFF_MAP): (made_up(known="..?", things=TWO), made_up(known="???", things=TWO)),
}


@pytest.mark.parametrize("pair", BOTH, ids=lambda p: f"{p[0][0]}-{p[1][0]}")
def test_the_first_cause_that_fits_wins_and_the_order_is_what_decides(pair):
    both, later_alone = BOTH[pair]
    fits = why.answers(both)
    assert fits[pair[0]] and fits[pair[1]]
    assert why.cause(both) == pair[0]
    assert why.cause(both, order=pair[::-1]) == pair[1]         # the other way round
    alone = why.answers(later_alone)
    assert not alone[pair[0]] and why.cause(later_alone) == pair[1]


def test_given_up_and_out_of_time_never_fit_one_find_and_other_is_what_is_left():
    for known in ("...", ".?."):
        assert not why.answers(made_up(known=known))[why.TIME]
        over = why.answers(made_up(known=known, ended="out_of_budget"))
        assert over[why.TIME] and not over[why.GIVEN_UP] and not over[why.OFF_MAP]
    assert why.cause(made_up(ended="failed")) == why.OTHER


def test_a_cause_is_named_by_pair_of_house_and_target_not_by_find():
    spread = [((h, 0), why.OFF_MAP) for h in range(20)] + [((h, 1), why.TIME) for h in range(8)]
    assert why.named(spread)["named"] == why.OFF_MAP
    # The same counts, the larger cause from 2 pairs: a resample loses it too often.
    few = [((h % 2, 0), why.OFF_MAP) for h in range(20)] + [((h, 1), why.TIME) for h in range(8)]
    assert why.named(few)["named"] is None
    split = [((h, 0), c) for h in range(30) for c in (why.GIVEN_UP, why.OFF_MAP, why.TIME)]
    assert why.named(split)["named"] == "4 and 5, given up"
    even = [((h, 0), c) for h in range(30) for c in why.CAUSES[:6]]
    assert why.named(even)["named"] is None


def test_w1_gives_the_left_out_finds_to_the_named_cause_and_then_to_the_next():
    ranked = [why.OFF_MAP, why.GIVEN_UP, why.TIME, why.MISSED]
    assert why.given(why.OFF_MAP, ranked) == (why.OFF_MAP, why.GIVEN_UP)
    assert why.given(None, ranked) == (why.OFF_MAP, why.GIVEN_UP)
    assert why.given("4 and 5, given up", ranked) == (why.GIVEN_UP, why.TIME)
