# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.353.D: the tilt trip at rug edges (`docs/plans/ros-alignment/
3.353-find-gym-tuning.md`, section D). The user asked for the trip at 2.0 cm,
stepping down by 2 mm to a floor of 1.5 cm if a real drop stopped being
caught (T3). T3 failed at every value, so the trip stays at 0.6 cm. Pinned
here: the constants, the recorded verdict
(`evaluations/tilt-trip-3353D/verdict.json`), the gym's replay
(`replay.json`), and one simulated edge that shows why (caught at 0.6 cm,
over the edge at 2.0 cm).
"""

import json
from pathlib import Path

import pytest

from robot import tilt_guard
from tests import tilt_sweep as ts

EVAL = Path(__file__).resolve().parent.parent / "evaluations" / "tilt-trip-3353D"


def _load(name):
    return json.loads((EVAL / name).read_text())


def test_the_trip_stays_where_no_raise_passed_t3():
    assert tilt_guard.TRIP_DROP_M == 0.006
    assert tilt_guard.HARD_DROP_M == 0.020


@pytest.mark.parametrize("trip,falls,clean_falling,overrun", [
    ("2.0", 592, 62, 6.66), ("1.8", 562, 52, 6.36), ("1.6", 525, 44, 6.4), ("1.5", 511, 41, 6.4)])
def test_t3_failed_at_every_candidate_as_recorded(trip, falls, clean_falling, overrun):
    v = _load("verdict.json")[trip]["T3"]
    st = v["stairs"]
    assert v["T3"] is False
    assert st["falls_base"] == 324 and st["clean_cells_base"] == 102
    assert (st["falls"], st["clean_cells_now_falling"]) == (falls, clean_falling)
    assert st["overrun_base"]["max_cm"] == 5.16           # 0.6 cm: under T3b's 5.5 cm
    assert st["overrun"]["max_cm"] == overrun and st["T3b"] is False
    assert st["T3c"] is True                              # the back-off itself still recovers


def test_t2_the_gym_trips_peak_under_every_candidate():
    r = _load("replay.json")
    assert [e["logged_drop_cm"] for e in r["events"]] == [0.64, 0.67, 1.05]
    assert max(e["replay_peak_cm"] for e in r["events"]) < 1.5
    assert r["judged_excursions"]["1.5"] == 0 and r["judged_excursions"]["0.6"] >= 1


def _square_edge(trip_m):
    return ts.run("edge", "nominal", 0.05, 0, 0, 1, True, 1.0, depth_m=0.20, trip_m=trip_m,
                  axle=True)


def test_a_square_edge_at_a_crawl_is_caught_at_0_6_and_goes_over_at_2_0():
    """Ground truth (the sim's centre of mass and hubs), never the guard's
    own reading: the nominal body meeting a 20 cm drop square at 0.05 m/s."""
    low = _square_edge(0.006)
    assert low["tripped"] and not low["fell"]
    assert low["lead_axle_over_cm"] < 5.5                 # T3b's bar
    assert low["hub_over_at_end"] is False and low["end_gap_cm"] > 0
    high = _square_edge(0.020)
    assert high["fell"]


def test_t3_braking_at_an_edge_and_t4_rug_steps_as_recorded():
    v = _load("verdict.json")["1.5"]
    b = v["T3"]["brake"]
    assert (b["falls_base"], b["falls"], b["clean_cells_now_falling"]) == (1467, 2529, 3)
    assert v["T3"]["T3a"] is False
    t4 = v["T4"]
    assert t4["0.6"]["le_1.5_tripped_nominal"] == 253     # the rug-edge stops today
    assert t4["1.5"]["le_1.5_tripped_nominal"] == 0       # what the raise would have bought
    assert _load("verdict.json")["2.0"]["T4"]["2.0"]["le_1.5_tripped_nominal"] == 0
