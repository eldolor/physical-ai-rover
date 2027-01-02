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


def test_counted_as_seen_is_asked_only_of_a_find_with_no_frame_of_the_target():
    assert why.cause(made_up(seen="010")) == why.COUNTED
    assert not why.answers(made_up(hit=[0], seen="010"))[why.COUNTED]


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


# ---------- the run's numbers, off the committed rows ----------

@pytest.fixture(scope="module")
def rows():
    return why.read(HERE / "why-rows.jsonl.gz")


@pytest.fixture(scope="module")
def got(rows):
    return why.score(rows)


def test_the_committed_score_is_the_rows_own(got):
    assert json.loads((HERE / "score.json").read_text()) == json.loads(json.dumps(got))


def test_w1_and_w2_every_find_repeats_and_the_log_changes_nothing(rows, got):
    assert len(rows) == len({why.key(r) for r in rows}) == 177
    assert got["W1"]["met"] and got["W1"]["same"] == got["W1"]["judged"] == 116
    same = json.loads((HERE / "same.json").read_text())
    assert same["W2_met"] and len(same["rows"]) == 12
    assert all(r["on"] == r["off"] == r["stored"] and r["whole_row_same"] for r in same["rows"])


def test_w3_a_fresh_readers_own_code_gives_the_same_cause_for_all_116(rows):
    theirs = {why.key(r): r for r in json.loads((HERE / "reader.json").read_text())}
    judged = {why.key(r): r for r in rows if r["set"] == "judged"}
    assert theirs.keys() == judged.keys() and len(judged) == 116
    for i, r in judged.items():
        assert int(why.cause(r)[0]) == theirs[i]["cause"]
        assert [int(c[0]) for c in why.CAUSES[:6] if why.answers(r)[c]] == theirs[i]["fits"]


def test_w4_names_given_up_off_the_map(got):
    w4 = got["W4"]
    assert w4["named"] == why.OFF_MAP and w4["pairs"] == 25
    assert list(w4["counts"].values()) == [5, 0, 0, 3, 71, 37, 0]
    assert w4["largest_in_resamples"][why.OFF_MAP] == 1.0
    assert {h: (c[why.OFF_MAP], c[why.TIME], sum(c.values())) for h, c in got["by_house"].items()} == {
        "complex_house_hazards": (42, 20, 64), "home_first_floor": (11, 17, 33), "scaled_house": (18, 0, 19)}
    assert got["apart"]["same"] == 44 and list(got["apart"]["causes"].values()) == [0, 0, 0, 6, 27, 11, 0]


def test_w5_every_second_finds_target_can_be_seen_and_reached():
    w5 = json.loads((HERE / "ceiling.json").read_text())
    assert w5["W5_met"] and w5["own_check"] == {"found": 97, "pass": 97, "met": True}
    assert (w5["can_be_seen_and_reached"], w5["second_finds"]) == (120, 120)


def test_the_time_left_and_where_the_robot_stood_when_its_goals_failed(rows, got):
    left = got["time_left"]
    assert (left[why.GIVEN_UP]["middle_s"], left[why.OFF_MAP]["middle_s"]) == (716.7, 832.0)
    after = got["afterwards"]["all"]
    assert (after["least_m"], after["middle_m_from_the_goal_at_the_nearest_failure"]) == (0.77, 2.51)
    assert (after["held_by_the_veto"], after["failures_charged"]) == (1931, 1972)
    assert (after["middle_m_farthest_from_the_start"], after["out_of_time_finds_by_then_m"]) == (3.3, 6.6)
    assert got["afterwards"][why.FIXED]["another_find_stood_on_its_goal_cell"] == 35
    room = json.loads((HERE / "room.json").read_text())
    off = {why.key(r): r for r in rows if r["set"] == "judged" and why.cause(r) == why.OFF_MAP}
    assert {tuple(r["find"]) for r in room["rows"]} == off.keys() and room["finds"] == len(off) == 71
    assert [sum(r["from_the_start"][i] for r in room["rows"]) for i in (0, 1)] == [69, 2]
    each = [w for r in room["rows"] for w in r["from_each_failure"]]
    assert [len(each), *(sum(w[i] for w in each) for i in (0, 1))] == [216, 210, 0]
    assert room["from_each_failure"] == {"failures": 216, "a_path": 210, "a_path_with_room": 0}


def _recount():
    at = importlib.util.spec_from_file_location("recount_3463", HERE / "recount.py")
    mod = importlib.util.module_from_spec(at)
    at.loader.exec_module(mod)
    return mod


def test_a_way_is_tight_where_a_cell_beside_it_is_full():
    """3.463.C: a corridor one cell wide is tight all along, and three wide has room in its middle."""
    way = _recount().best_way
    box = {(i, j) for i in range(-1, 8) for j in range(-1, 4) if i in (-1, 7) or j in (-1, 3)}
    assert way(box, (1, 1), (5, 1)) == ([], 5)
    narrow = box | {(3, 0), (3, 2)}
    assert way(narrow, (1, 1), (5, 1)) == ([1, 2, 3], 5)
    assert way(box | {(3, 0), (3, 1), (3, 2)}, (1, 1), (5, 1)) is None


def test_the_recount_and_the_harnesss_rate_of_far_holds():
    """3.463.C's own count of B's rows (simulator, in process)."""
    mod = _recount()
    rows = mod.judged()
    got = mod.room([r for r in rows if mod.gave_up_off_the_map(r)])
    assert (got["finds"], got["failures"], got["a_path"], got["with_room"]) == (71, 216, 210, 0)
    assert got["robot_beside_something"] == 178
    assert got["with_room_but_for_n_cells_at_each_end"] == {1: 3, 2: 37, 3: 69}
    rate = mod.far_holds(rows)
    assert (rate["an_hour"], rate["lost_an_hour"]) == (181, 44)


def test_recorded_live_runs_say_nav2_is_held_far_less_than_the_harness():
    """3.463.C: recorded live simulator runs through real nav2, 20 cm stop, no map at the start."""
    spec_ = importlib.util.spec_from_file_location("live_read_3463", HERE / "live_read.py")
    mod = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(mod)
    kept = json.loads((HERE / "live.json").read_text())
    like = [mod.read(*x) for x in mod.LIKE]
    assert like == kept["like_runs"]
    for house, goals, far, held in ((mod.HOME, 687, 16, 98), (mod.COMPLEX, 201, 0, 31)):
        got = mod.pooled([r for r in like if r["house"] == house])
        assert (got["goals"], got["far_holds"]["n"], got["held_at_all"]["n"]) == (goals, far, held)
        harness = kept["harness"][{mod.COMPLEX: "complex_house_hazards"}.get(house, house)]
        assert got["held_at_all"]["at_most_an_hour"] <= harness["an_hour"] / 4          # (b)'s test, at its hardest
        assert got["lost_to_far_holds"]["at_most_an_hour"] <= harness["lost_an_hour"] / 4
    assert mod.upper(0) == pytest.approx(3.689, abs=0.001)


def test_a_wall_hold_needs_three_seconds_without_a_gap():
    spec_ = importlib.util.spec_from_file_location("live_read_3463", HERE / "live_read.py")
    mod = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(mod)
    assert mod.runs([0, .9, 1.8, 2.7]) == []
    assert mod.runs([0, .9, 1.8, 2.7, 3.1]) == [[0, 3.1]]
    assert mod.runs([0, .9, 1.8, 2.9, 3.8]) == []
    at = [{"goal": [0, 0]}, {"goal": [0.5, 0]}, {"goal": [0, 0.5]}]
    assert mod.lost(at) == 1 and mod.lost(at[:2]) == 0


def _module(name):
    spec_ = importlib.util.spec_from_file_location(f"{name}_3463", HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(mod)
    return mod


def test_half_of_the_held_places_are_at_a_cells_corner():
    """3.463.C: B's rows (simulator, in process), beside the frames that are not at a held place."""
    mod = _module("corners")
    assert mod.at_corner(0.60, 0.95) and not mod.at_corner(0.60, 0.75)
    got = mod.main().values()
    assert (sum(v["spots"] for v in got), sum(v["at_a_corner"] for v in got)) == (2300, 1222)
    assert (sum(v["frames"] for v in got), sum(v["frames_at_a_corner"] for v in got)) == (28624, 3327)


def test_the_pilots_table_is_its_rows():
    """3.463.C's pilot (simulator, in process, no bar): only the plan on 5 cm cells drives like nav2."""
    mod, kept = _module("pilot"), json.loads((HERE / "pilot.json").read_text())
    assert mod.table(kept["rows"]) == kept["table"]
    got = {(r["arm"], r["house"]): (r["reached_percent"], round(r["held_an_hour"])) for r in kept["table"]}
    assert len(kept["rows"]) == 2 * kept["starts"] * len(mod.ARMS) == 128
    told = {"today": ((6, 348), (9, 325)), "nav2's own plan on 5 cm cells": ((84, 28), (76, 39)),
            "nav2's own plan on 5 cm cells, 5 cm stop": ((29, 109), (46, 88)),
            "nav2's own plan, 5 cm stop, explore's stop 20": ((67, 63), (79, 34))}
    for arm, numbers in told.items():
        assert tuple(got[arm, h] for h in mod.HOUSES) == numbers


def test_the_pilots_plan_keeps_off_a_wall_and_ends_within_nav2s_tolerance():
    import numpy as np
    mod = _module("pilot")
    price = np.ones((20, 40))
    price[:, 20] = np.inf
    price[15:, 20] = 1.0
    way = mod.fine_way(price, (5, 5), (35, 5))
    assert way[0] == (5, 5) and way[-1] == (35, 5) and all(y >= 15 for x, y in way if x == 20)
    price[5, 35] = np.inf
    x, y = mod.fine_way(price, (5, 5), (35, 5))[-1]
    assert 0 < (x - 35) ** 2 + (y - 5) ** 2 <= 4
    price[:, 20] = np.inf
    assert mod.fine_way(price, (5, 5), (35, 5)) is None


def test_the_drive_between_ticks_takes_the_turn_out_and_the_seen_floor_never_had_it():
    """3.463.C, M5 (simulator, in process, the pilot's missions)."""
    rows = json.loads((HERE / "frame_age.json").read_text())
    pilot = {(r["arm"], r["house"], r["start"]): r for r in json.loads((HERE / "pilot.json").read_text())["rows"]}
    names = {"today": "today", "M3": "nav2's own plan on 5 cm cells"}
    turned = {}
    for r in rows:
        if r["arm"] in names:                                   # the log steers nothing
            old = pilot[names[r["arm"]], r["house"], r["start"]]
            assert all(r[k] == old[k] for k in ("goals", "reached", "held", "far", "outcome"))
        a = turned.setdefault((r["arm"], r["house"]), [0, 0])
        a[0], a[1] = a[0] + r["turned_over_5_deg"], a[1] + r["live_ticks"]
    assert [round(100 * a / b) for a, b in turned.values()] == [37, 40, 61, 61, 0, 0]
    between = [r for r in rows if r["arm"] == "M3 and M5"]
    assert all((r["most_deg"], r["most_m"]) == (0, 0) for r in between) and sum(r["live_ticks"] for r in between) == 3944
    assert sum(r["seen_writes_off"] for r in rows) == 0


def test_the_mends_plan_on_all_the_starts_it_was_tried_on():
    """3.463.C: the pilot's four starts a house and the second review's fourteen (simulator, in process)."""
    mod, name = _module("pilot"), "nav2's own plan on 5 cm cells"
    more = [r for r in json.loads((HERE / "pilot_more.json").read_text())["rows"] if r["variant"] == "base"]
    rows = [r for r in json.loads((HERE / "pilot.json").read_text())["rows"] if r["arm"] == name] + more
    got = [(r["reached_percent"], round(r["held_an_hour"])) for r in mod.table(rows)]
    assert len(rows) == 36 and got == [(78, 39), (79, 33)]
