# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.373.F part 2: a recorded mission's steps put to another policy.

The records are written by hand in 3.373.L's shape, small enough that the
other policy's first choice at each step is known, and so is every input the
row does not hold.
"""

import importlib
import json
import socket
import sys
import types

import pytest

from control import mission_replay as mr
from control import mission_replay_other as other
from tests.test_mission_replay_3373 import ABSENT, EVIDENCE, NO, SEEN, T0, _hashes, _meta, _step, _write

CELLS = 80                                      # 4 m square, 5 cm cells


def _room(root, policy, **meta):
    """A half-known room: walls on three sides, unknown floor to the east."""
    d = root / f"{policy}-find"
    (d / "sensors").mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps(_meta(policy, **meta)))
    cells = [-1] * (CELLS * CELLS)
    for j in range(20, 60):
        for i in range(20, 50):
            cells[j * CELLS + i] = 100 if j in (20, 59) or i == 20 else 0
    snap = {"seq": 0, "t": T0, "map": {
        "usable": True, "map_id": "m", "map_version": 1, "resolution_m": 0.05, "width": CELLS,
        "height": CELLS, "origin_x_m": 0.0, "origin_y_m": 0.0, "cells": cells},
        "pose": {"usable": True, **_at(90.0)}}
    (d / "sensors" / "map-0000.json").write_text(json.dumps(snap))
    _write(d / "sensors" / "scan.jsonl", [])
    return d


def _at(heading, x=1.5, y=2.0):
    return {"x_m": x, "y_m": y, "heading_deg": heading, "map_id": "m", "frame_id": "map"}


def _scan(range_m):
    return {"t": T0, "a0": -180.0, "da": 1.0, "r": [range_m] * 360}


def tiered_find(root, **meta):
    """1: nothing in view. 2: the target in view, straight ahead, 1.0 m away.
    3: three of them. 4: after a move, where no map was read. 5: the same
    place, the target in view."""
    d = _room(root, "tiered", **meta)
    models = {"models": {"detector": "sim ground truth"}}
    rows = [{"kind": "start", "t": T0}, {"kind": "map", "t": T0, "file": "sensors/map-0000.json"}]

    def add(tick, action, perception, before, after, **k):
        row = _step(tick, action, perception=perception, landed=NO if tick > 1 else None, **k)
        row["tier"].update(models)
        row.update(inputs=before, inputs_after={"pose": [after]}, target_visible=perception is not ABSENT,
                   odometry={"distance_m": 0.0, "heading_deg": 0.0})
        rows.append(row)
    ahead = {"scan": [_scan(1.0)]}
    add(1, "RIGHT", ABSENT, {}, _at(90.0), turn=45)
    add(2, "FORWARD", SEEN, ahead, _at(90.0))
    add(3, "FORWARD", {**SEEN, "candidates": 3}, ahead, _at(90.0, x=1.8))
    add(4, "RIGHT", ABSENT, {}, _at(90.0, x=1.8), turn=45)
    add(5, "FORWARD", SEEN, ahead, _at(90.0, x=1.8))
    _write(d / "trace.jsonl", rows)
    return d


def explore_find(root, **meta):
    """1: a frontier goal, nothing in view. 2: on its way, the target 30
    degrees to the right. 3: straight ahead. 4: in view with no scan read.
    5: detections not read."""
    d = _room(root, "explore", **meta)
    rows = [{"kind": "start", "t": T0}, {"kind": "map", "t": T0, "file": "sensors/map-0000.json"}]
    red = lambda b: [[{"label": "red backpack", "bearing_deg": b, "distance_m": 1.0}]]  # noqa: E731

    def add(tick, action, reads, detail):
        row = _step(tick, action, detail=detail, executed=action == "GOAL")
        row.update(inputs={"clock": [50.0 + tick], "pose": [_at(90.0)], "grid": [{"pan_deg": 0.0}],
                           **reads},
                   inputs_after={}, odometry={"distance_m": 0.0, "heading_deg": 0.0})
        rows.append(row)
    add(1, "GOAL", {"detections": [[]]}, "goal sent (frontier) to (2.47, 2.0)")
    rows.append({"kind": "explore", "t": T0 + 1, "event": {
        "event": "goal_sent", "t": 51.0, "kind": "frontier", "goal": [2.47, 2.0], "pose": [1.5, 2.0, 90.0]}})
    add(2, "WAIT", {"detections": red(30.0), "scan": [_scan(1.0)]}, "nav2 active: frontier")
    add(3, "WAIT", {"detections": red(0.0), "scan": [_scan(1.0)]}, "nav2 active: frontier")
    add(4, "WAIT", {"detections": red(0.0)}, "nav2 active: frontier")
    add(5, "WAIT", {}, "nav2 active: frontier")
    _write(d / "trace.jsonl", rows)
    return d


def _ask(d, policy):
    return other.replay_other(mr.load_record(d), policy)["steps"]


# ---------- what each policy answers ----------

def test_explore_put_down_on_a_tiered_record(tmp_path):
    s = _ask(tiered_find(tmp_path), "explore")
    assert [x["missing"] for x in s] == [[], [], ["detections"], ["map"], ["map"]]
    assert [x["answered"] for x in s] == [True, True, False, False, False]
    assert s[0]["other"][:2] == ["goal", "frontier"] and s[0]["other"][2] > 1.8     # east, the open side
    assert s[1]["other"][:2] == ["goal", "approach"]
    assert s[1]["other"][2] > 1.5 and s[1]["other"][3] == pytest.approx(2.0, abs=0.25)
    assert [(x["recorded_kind"], x["other_kind"]) for x in s[:2]] == [
        ("search", "search"), ("to the target", "to the target")]
    assert [x["in_view"] for x in s] == [False, True, None, False, True]


def test_tiered_put_down_on_an_explore_record(tmp_path):
    s = _ask(explore_find(tmp_path), "tiered")
    assert [x["missing"] for x in s] == [[], [], [], ["scan"], ["detections"]]
    assert s[0]["other"] == ["verb", "RIGHT", 45] and s[0]["other_kind"] == "search"
    assert s[1]["other"] == ["verb", "RIGHT", 30] and s[2]["other"][:2] == ["verb", "FORWARD"]
    assert [x["recorded_kind"] for x in s] == ["search"] * 5        # it waits on a frontier goal
    assert [x["other_kind"] for x in s[1:3]] == ["to the target"] * 2


def test_the_map_the_recorder_would_have_to_add_makes_the_step_held(tmp_path):
    """A tiered row with the map and the pose read at the step is answered
    wherever it stands: what the section asks the recorder for."""
    d = tiered_find(tmp_path)
    rows = [json.loads(x) for x in (d / "trace.jsonl").read_text().splitlines()]
    for r in rows:
        if r["kind"] == "step" and r["tick"] in (4, 5):
            r["inputs"].update(map=["sensors/map-0000.json"], pose=[_at(90.0, x=1.8)])
    _write(d / "trace.jsonl", rows)
    assert [x["missing"] for x in _ask(d, "explore")] == [[], [], ["detections"], [], []]


def test_the_tiers_own_short_scan_is_not_held_for_explore(tmp_path):
    d = tiered_find(tmp_path)
    rows = [json.loads(x) for x in (d / "trace.jsonl").read_text().splitlines()]
    seen = next(r for r in rows if r.get("tick") == 2)
    seen["inputs"]["tier_scan"] = seen["inputs"].pop("scan")
    _write(d / "trace.jsonl", rows)
    assert _ask(d, "explore")[1]["missing"] == ["scan"]


def test_a_glimpse_with_the_camera_panned_is_a_move_at_the_target(tmp_path):
    d = tiered_find(tmp_path)
    rows = [json.loads(x) for x in (d / "trace.jsonl").read_text().splitlines()]
    next(r for r in rows if r.get("tick") == 2)["pan_deg"] = 45.0
    _write(d / "trace.jsonl", rows)
    got = _ask(d, "explore")[1]
    assert got["other"][:2] == ["verb", "LOOK_CENTER"] and got["other_kind"] == other.TARGET


# ---------- nothing is copied, nothing is asked ----------

@pytest.mark.parametrize("make, policy", [(tiered_find, "explore"), (explore_find, "tiered")])
def test_the_answer_does_not_follow_the_recorded_choice(tmp_path, make, policy):
    d = make(tmp_path)
    before = [(x["other"], x["missing"]) for x in _ask(d, policy)]
    rows = [json.loads(x) for x in (d / "trace.jsonl").read_text().splitlines()]
    for r in rows:
        if r["kind"] == "step":
            r.update(action="REVERSE", reasoning="a lie", detail="a lie", executed=False)
            r["scene"].update(safest_direction="LEFT", turn_deg=17, _navigate={"action": "LEFT"})
        elif r["kind"] == "explore":
            r["event"].update(kind="approach", goal=[9.0, 9.0])
    _write(d / "trace.jsonl", rows)
    after = _ask(d, policy)
    assert [(x["other"], x["missing"]) for x in after] == before
    assert after[1]["recorded"][:2] != before[1][0][:2]


@pytest.mark.parametrize("make, policy", [(tiered_find, "explore"), (explore_find, "tiered")])
def test_no_model_and_no_robot_is_reached_and_the_record_is_unchanged(tmp_path, monkeypatch, make, policy):
    def refuse(*a, **k):
        raise AssertionError("a replay opened a socket")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    d = make(tmp_path)
    before = _hashes(d)
    _ask(d, policy)
    assert _hashes(d) == before


def test_what_is_refused(tmp_path):
    tiered, explore = tiered_find(tmp_path), explore_find(tmp_path)
    survey = _room(tmp_path / "s", "explore", kind="survey", job="survey", target_object=None)
    _write(survey / "trace.jsonl", [json.loads(x) for x in (explore / "trace.jsonl").read_text().splitlines()])
    sync = explore_find(tmp_path / "sync", brain_config={**_meta("explore")["brain_config"],
                                                        "tier_async_cloud": False})
    for d, policy, why in ((tiered, "tiered", "own policy"), (survey, "tiered", "survey"),
                           (explore, "vision", "no replay"), (sync, "tiered", "tier_async_cloud")):
        with pytest.raises(mr.Unsupported, match=why):
            _ask(d, policy)
    rows = [json.loads(x) for x in (tiered / "trace.jsonl").read_text().splitlines()]
    for r in rows[2:]:
        r["tier"]["models"]["detector"] = "yoloe"
    _write(tiered / "trace.jsonl", rows)
    with pytest.raises(mr.Unsupported, match="detector"):
        _ask(tiered, "explore")
    for r in rows[2:]:
        del r["inputs"], r["inputs_after"]
    _write(tiered / "trace.jsonl", rows)
    with pytest.raises(mr.Unsupported, match="3.373.L"):
        _ask(tiered, "explore")


# ---------- the command ----------

def test_the_command_writes_beside_never_inside(tmp_path, capsys):
    tiered_find(tmp_path / "r")
    explore_find(tmp_path / "r")
    out, side = tmp_path / "counts.json", tmp_path / "side"
    before = _hashes(tmp_path / "r")
    assert other.main([str(tmp_path / "r"), "--policy", "explore", "--out", str(out), "--write", str(side)]) == 0
    got = json.loads(out.read_text())
    assert got["refused"] == [] and got["total"]["missions"] == 1         # its own policy's is left out
    assert (got["total"]["steps"], got["total"]["answered"], got["total"]["in_view_answered"]) == (5, 2, 1)
    assert got["total"]["lacking"] == {"map": 2, "detections": 1}
    one = json.loads((side / "tiered-find" / "replay-explore.json").read_text())
    assert one["question"] == "put down here" and one["first_difference"] == 1 and len(one["steps"]) == 5
    with pytest.raises(SystemExit):
        other.main([str(tmp_path / "r" / "tiered-find"), "--policy", "explore", "--write", str(tmp_path / "r")])
    assert _hashes(tmp_path / "r") == before
    # A record that cannot be put to the policy is said, and the exit code too.
    assert other.main([str(tmp_path / "r" / "tiered-find"), "--policy", "tiered"]) == 1
    assert "own policy" in capsys.readouterr().out


def test_counting_what_is_held_shows_no_choice(tmp_path, capsys):
    tiered_find(tmp_path / "r")
    out = tmp_path / "held.json"
    assert other.main([str(tmp_path / "r"), "--policy", "explore", "--held", "--out", str(out)]) == 0
    said = capsys.readouterr().out + out.read_text()
    assert '"answered": 2' in said
    assert not any(w in said for w in ("goal", "to the target", "same_kind", "first_difference"))


def test_the_same_place_asked_twice_is_one_situation(tmp_path):
    d = tiered_find(tmp_path)
    rows = [json.loads(x) for x in (d / "trace.jsonl").read_text().splitlines()]
    again = json.loads(json.dumps(rows[2]))
    again.update(tick=2, t=T0 + 1.5)
    rows.insert(3, again)
    _write(d / "trace.jsonl", rows)
    s = other.summarize([other.replay_other(mr.load_record(d), "explore")])
    assert (s["steps"], s["answered"], s["situations"]) == (6, 3, 2)


# ---------- the course ----------

@pytest.fixture(scope="module")
def course():
    """other_course.py, as run by hand."""
    sys.path.insert(0, str(EVIDENCE))
    try:
        yield importlib.import_module("other_course")
    finally:
        sys.path.remove(str(EVIDENCE))


def test_the_course_is_the_same_starts_under_both_policies(course):
    every = course.course()
    jobs = [j for j in every if not j.get("again")]
    assert [j["id"] for j in every[180:]] == [f"again-{j['id']}" for j in jobs[:8]]
    assert len(jobs) == len({j["id"] for j in jobs}) == 180
    each = {p: [(j["house"], j["target"], j["k"], tuple(j["start"])) for j in jobs if j["policy"] == p]
            for p in course.POLICIES}
    assert each["tiered"] == each["explore"] and len(set(each["tiered"])) == 90


def test_a_course_mission_replays_and_its_other_answer_is_the_policys_own(course, tmp_path):
    """One real explore mission from a start that is not the course's: its
    record reproduces itself, and tiered, started for real where the replay
    put it down, makes the choice the replay gave. Then the other way round,
    on explore's own map."""
    from tests.dock_sweep import spread_starts
    start = list(spread_starts("scaled_house", 2, seed=99)[1])
    job = {"id": "m", "house": "scaled_house", "target": "bed", "k": 0, "start": start, "policy": "explore"}
    row = course.run_job(job, tmp_path)
    assert course.reached(row) and row["rows_dropped"] == 0
    rec = mr.load_record(tmp_path / "m")
    assert all(s["reproduced"] for s in mr.replay_record(rec)["steps"])
    got = other.replay_other(rec, "tiered")
    assert all(s["answered"] for s in got["steps"]) and course.says(got["steps"]) == "goes"
    at = next(i for i, s in enumerate(got["steps"]) if s["in_view"])
    pose = other._pose(rec, at)
    put = {**job, "start": [pose["x_m"] / course.CELL, pose["y_m"] / course.CELL, pose["heading_deg"]]}
    assert course.first_choice({**put, "policy": "tiered"})["first"] == got["steps"][at]["other"]
    # Explore asked of its own first step, on the map that step was chosen on.
    cells = mr.unpack_map(mr._read_map(tmp_path / "m", rec.steps[0].inputs.reads["map"][0]))["cells"]
    assert mr.same_choice(tuple(course.first_choice({**job, "cells": cells})["first"]),
                          mr.recorded_choice(rec, 0))


def test_a_stopped_course_takes_up_where_it_stopped(course, tmp_path, monkeypatch):
    class Now:
        def __init__(self, *a, **k):
            pass
        __enter__ = lambda self: self       # noqa: E731
        __exit__ = lambda self, *a: None    # noqa: E731

        def apply_async(self, fn, args):
            got = fn(*args)
            return types.SimpleNamespace(ready=lambda: True, get=lambda: got)
    ran = []
    monkeypatch.setattr(course, "Pool", Now)
    monkeypatch.setattr(course, "_job", lambda a: ran.append(a[0]["id"]) or {"id": a[0]["id"]})
    jobs, out = [{"id": k} for k in "abc"], tmp_path / "course.jsonl"
    _write(out, [{"id": "a"}])
    (tmp_path / "b").mkdir()                # cut half way: kept, under another name
    assert course.go(jobs, out, tmp_path, 1, minutes=0) == 2 and ran == []
    assert course.go(jobs, out, tmp_path, 1, minutes=5) == 0 and ran == ["b", "c"]
    assert not (tmp_path / "b").exists() and len(list(tmp_path.glob("cut-*-b"))) == 1


def _case(course, k, tiered, explore, view=True, goes=True):
    """One pair: did each reach it, and what tiered is said to do on
    explore's record."""
    row = lambda p, ok: {"id": f"{k}-{p}", "house": "h", "target": "t", "k": k, "policy": p,  # noqa: E731
                         "outcome": "found" if ok else "out_of_budget", "end_to_target_m": 0.5,
                         "start_to_target_m": 3.0, "reached_s": 10.0 if ok else None, "metres": 1.0, "rooms": 1, "contacts": 0, "refused": 0, "still_s": 0.0}
    step = {"answered": True, "in_view": view, "other_kind": other.TARGET if goes else other.SEARCH,
            "other": ["verb", "RIGHT", 45], "place": "p"}
    return ([row("tiered", tiered), row("explore", explore)],
            {f"{k}-explore": {"steps": [step]}, f"{k}-tiered": {"steps": [dict(step)]}})


def _judged(course, cases, branches=()):
    rows, sides = [], {}
    for k, c in enumerate(cases):
        r, s = _case(course, k, *c)
        rows += r
        sides.update(s)
    return rows, course.judge(rows, sides, list(branches))


def test_the_judge_counts_what_the_replay_said_against_what_was_reached(course):
    rows, got = _judged(course, [(True, True)] * 3 + [(False, True)] * 6 + [(True, True, False)] * 1)
    a = got["tiered_asked"]
    assert (a["goes_reached"], a["goes_not_reached"], a["no_sight_reached"]) == (3, 6, 1)
    assert (a["right_share"], a["constant_share"], a["says_reached"], a["reached"]) == (0.3, 0.6, 9, 4)
    pairs = got["pairs"]
    assert (pairs["n"], pairs["both"], pairs["explore_only"], pairs["tiered_only"]) == (10, 4, 6, 0)
    assert (pairs["starts"], pairs["starts_explore_won"], pairs["p"]) == (10, 6, 0.03125)
    assert pairs["reaches_more"] == "explore"
    rows[0]["start_to_target_m"] = 0.8      # there already: the pair is left out
    sides = {r["id"]: {"steps": []} for r in rows}
    left = course.judge(rows, sides, [])
    assert (left["near_starts_left_out"], left["pairs"]["n"], left["tiered_asked"]["no_answer_reached"]) == (1, 9, 3)


def test_the_bars_as_the_section_writes_them(course):
    at = {"policy": "tiered", "house": "h", "target": "t", "k": 0, "from": "0-explore", "step": 0}
    first = [{**at, "one_tick": True, "at": n, "first": ["verb", "RIGHT", 45]} for n in ("start", "sight")] * 50
    short = [{**at, "at": "sight", "start_to_target_m": 2.0, "reached_s": 5.0}] * 20
    blind = [{**at, "at": "middle", "start_to_target_m": 2.0, "reached_s": None}] * 20
    _, got = _judged(course, [(True, True)] * 9 + [(False, True, False)] * 11, first + short + blind)
    got.update(missions=188, of=188, rows_dropped=0, not_the_same_twice=0,
               own_policy={p: {"share": 1.0} for p in course.POLICIES})
    v = course.verdict(got)
    assert v["B1"] and v["B2 tiered"] and v["B3 tiered"] and v["B4 tiered"]
    assert v["B2 explore"] is v["B3 explore"] is None                   # too few to say
    assert v["B4 explore"] is None                                      # always reached: a constant is right
    a = got["tiered_asked"]
    a["from_no_sight"]["share"] = 0.8               # as good from anywhere: the sight says nothing
    a["first_choice"]["sight"]["share"] = 0.94      # hidden in the pool of easy ones
    v = course.verdict(got)
    assert v["B3 tiered"] is False and v["B2 tiered"] is False
    assert course.verdict({**got, "not_the_same_twice": 1}) == {"B1": False}        # nothing else is scored


def test_reached_is_one_rule_for_both_policies(course):
    """In view and within 1.0 m, by the simulator's own places and the very
    name: a desk chair is not the desk."""
    grid = types.SimpleNamespace(x=0.5, y=0.5, sim_time=7.0, objects={(2, 0): "desk chair", (9, 0): "desk"})
    seen = [{"label": "desk chair"}, {"label": "desk"}]
    robot = types.SimpleNamespace(get_camera_frame=lambda: {"detections": seen})
    near = course.drawn(robot, grid, "desk")
    assert robot.get_camera_frame()["metadata"] == {"source": "sim"} and near == []
    grid.x = 6.5
    robot.get_camera_frame()
    assert near == [7.0]
    seen.pop()
    robot.get_camera_frame()
    assert near == [7.0]
