"""3.424: the counted numbers of both arms, read back from the committed rows."""
import importlib.util
import json
import pathlib
import statistics

HERE = pathlib.Path(__file__).parents[1] / "evaluations/live-surveys-5cm-3424"


def _module(name):
    spec = importlib.util.spec_from_file_location(f"{name}_3424_records", HERE / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _lines(name):
    return [json.loads(x) for x in (HERE / name).read_text().splitlines()]


def _counted(name):
    return [r for r in _lines(name) if r["status"] == "counted"]


def test_the_bars_as_measured():
    score = _module("score")
    got = score.judge(_lines("surveys.jsonl"), 13)
    assert {k: v[0] for k, v in got.items()} == {"L1": False, "L2": True, "L3": True}
    assert got["L1"][1] == "rooms [10, 11, 9, 6, 10] of 13; laundry 3 of 5, pantry 3 of 5"
    assert got["L2"][1] == "contacts 0, falls 0; every step read in 5 of 5"
    assert not any(r["status"] == "invalid" for n in ("surveys", "control") for r in _lines(f"{n}.jsonl"))


def test_the_numbers_3428_reads():
    rooms, gaps = {}, {}
    for n in ("surveys", "control"):
        rows = _counted(f"{n}.jsonl")
        rooms[n] = [len(r["truth"]["rooms_entered_s"]) for r in rows]
        gaps[n] = [r["truth"]["min_gap_cm"] for r in rows]
        assert all(r["truth"]["contacts"] == 0 and not r["truth"]["fell"] for r in rows)
        assert all(r["mission"]["docked"] and r["mission"]["outcome"] != "failed" for r in rows)
    assert rooms == {"surveys": [10, 11, 9, 6, 10], "control": [13, 13, 13]}
    assert gaps == {"surveys": [1.17, 1.08, 1.05, 1.11, 1.26], "control": [2.82, 1.62, 1.85]}
    assert statistics.median(gaps["surveys"]) == 1.11 and statistics.median(gaps["control"]) == 1.85
    every = set.intersection(*(set(r["truth"]["rooms_entered_s"]) for r in _counted("surveys.jsonl")))
    assert every == {"foyer", "living room", "family room", "hall"}


def test_both_arms_ran_one_build():
    rows = _counted("surveys.jsonl") + _counted("control.jsonl")
    assert len({json.dumps(r["build"], sort_keys=True) for r in rows}) == 1
    assert {r.get("arm") for r in _counted("control.jsonl")} == {"stop20"}


def test_the_missed_rooms_and_what_was_set_aside():
    five, twenty = _lines("missed-rooms.jsonl"), _lines("missed-rooms-control.jsonl")
    assert [len(r["missed"]) for r in five] == [3, 2, 4, 7, 3]
    assert [len(r["aside"]) for r in five] == [0, 10, 12, 14, 14]
    assert [len(r["aside"]) for r in twenty] == [0, 6, 6]
    assert [r["first_choice"]["skipped"] for r in five + twenty] == [0, 16, 18, 19, 16, 0, 7, 7]
    want = [(2, "den"), (3, "den"), (3, "dining room"), (3, "garage"), (4, "garage"), (5, "laundry"), (5, "pantry")]
    for by in (lambda r: {p["room"] for p in r["aside"]}, lambda r: set(r["first_choice"]["rooms"])):
        assert [(i, room) for i, r in enumerate(five, 1) for room in r["missed"] if room in by(r)] == want
    last = [p for p in five[4]["aside"] if p["room"] in ("laundry", "pantry")]
    assert len(last) == 4 and all(p["failed_in"] == 4 and list(p["ended"]) == ["lip"] for p in last)
    bath = [r["half_bath_frontier_goal"] for r in five]
    assert sum(b["maps"] for b in bath) == sum(b["at_20cm"] for b in bath) == 436
    assert sum(b["at_5cm_wide_look"] for b in bath) == 436
    assert [r["let_go_s"] for r in five] == [None, None, 907.8, 363.6, None]
    assert sum(b["at_5cm"] for b in bath) == 0


def test_a_carried_place_is_traced_to_the_survey_it_failed_in():
    m = _module("missed_rooms")
    rooms = {(3, 3): "den"}
    stall = {"goal": [1.0, 1.0], "how": "lip", "at": [5.0, 5.0], "seconds": 1.0, "end_s": 1.0}
    past = [[stall, {**stall, "goal": [1.7, 1.0]}, {**stall, "how": "succeeded"}], [{**stall, "how": "no_plan"}]]
    got = m.carried([{"x_m": 1.0, "y_m": 1.0, "age": 1}, {"x_m": 1.0, "y_m": 1.0, "age": 0}], past, rooms)
    assert [(p["room"], p["failed_in"], p["ended"]) for p in got] == [
        ("den", 1, {"lip": [[[5.0, 5.0], 1]]}), ("den", 2, {"no_plan": [[[5.0, 5.0], 1]]})]


def test_the_lip_of_3428s_survey_1():
    """For 3.260.K: what the brain read astern at each `drop_edge` stall."""
    rows = _lines("lip-stalls-3428.jsonl")
    stalls = [r for r in rows if r["kind"] == "stall"]
    assert [r["kind"] for r in rows[13:]] == ["trip home", "drop evidence"] and len(stalls) == 13
    by = [r["reverse_refused_by"] for r in stalls]
    assert by == [None] * 3 + ["server", None] + ["brain"] * 8
    held = [r for r in stalls if r["reverse_refused_by"]]
    assert [r["brain_astern"][0] for r in held] == [25.6, 17.0, 17.4] + [17.5] * 6
    assert all(r["brain_ahead"][0] <= 5.0 < r["brain_astern"][0] for r in held)
    assert all(r["reverse_refused_at"][0] < 19.5 == r["reverse_refused_at"][2] for r in held)
    assert all(min(r["truth_corner_to_edge_cm"], key=r["truth_corner_to_edge_cm"].get) == "front left"
               for r in stalls)
    assert [round(d["cm"], 1) for d in rows[13]["drove"] if d["way"] == "back"] == [11.5, 7.8, 8.1]
    drops = rows[14]
    assert drops["explore_drops"] == "on" and drops["drop_blocks_read"] > 0
    assert drops["of_them_in_evidence_mode"] == drops["drop_hazards_marked"] == 0


def test_the_pivots_beside_the_chair():
    """The least gaps at (9.61, 10.62): nav2's turn, the same corner, the same chair."""
    rows = _lines("chair-pivots.jsonl")
    assert len(rows) == 13
    near = {r["run"]: r["closest"] for r in rows if r["pivots_there"] and r["closest"]["truth_at_least"]["gap_cm"] < 1.3}
    assert {k: c["truth_at_least"]["gap_cm"] for k, c in near.items()} == {
        "20261225-054338": 1.26, "20261225-125209": 1.24, "20261225-132149": 1.21, "20261225-142135": 1.23}
    for c in near.values():
        assert c["turned_by"].startswith("nav2") and c["goal_ended"][1] == "stalled"
        assert (c["truth_at_least"]["corner"], c["truth_at_least"]["cell"]) == ("front right", [31, 36])
        assert 0.6 < c["corner_would_pass_cm"] < 1.0        # under the pivot guard's 1.3 cm
        assert [s["halted"] for s in c["server_said"]] == [False, True]
    twenty = [r for r in rows if r["arm"] == "20 cm"]
    assert [[p["gap_cm"] for p in r["pivots_there"]] for r in twenty] == [[4.48, 4.21], [], []]
