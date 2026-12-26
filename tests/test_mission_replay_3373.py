# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.373.F: a recorded mission replayed through the policy's own code.

The records here are written by hand, small enough that the right choice at
each step is known without running the policy. The scores over C1's missions
are pinned from `evaluations/mission-record-3373/f-c4.json`.
"""

import hashlib
import importlib
import json
import logging
import os
import socket
import sys
import types
from pathlib import Path

import pytest

from control import mission_replay as mr
from control.brain_config import load_brain_config

T0 = 1000.0
EVIDENCE = Path(__file__).parents[1] / "evaluations" / "mission-record-3373"


def _write(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def _meta(policy, **over):
    config = {**load_brain_config(), "tier_local_vlm_url": "http://127.0.0.1:9", "tier_search": "cloud"}
    return {"policy": policy, "kind": "find", "job": "find", "target_object": "red backpack",
            "body": "sim", "identity": {"git_revision": "abc123def"}, "brain_config": config, **over}


def _step(tick, action, *, executed=True, detail=None, turn=None, perception=None, landed=None,
          identity=None, objects=()):
    return {"kind": "step", "t": T0 + tick, "tick": tick, "action": action, "executed": executed,
            "detail": detail, "pan_deg": 0.0, "tilt_deg": 0.0, "captured_at": None,
            "frame_meta": {"source": "sim"}, "perception": perception,
            "tier": {"local_landed": landed}, "arrival": {"identity": identity} if identity else None,
            "scene": {"obstacles_ahead": [], "free_space": "clear", "doorway_visible": False,
                      "important_objects": list(objects), "safest_direction": action,
                      "turn_deg": turn, "_navigate": {"action": action}}}


ABSENT = {"status": "absent", "crop_source": "frame_reported", "synthesised": True, "candidates": 0}
SEEN = {"status": "detected", "crop_source": "frame_reported", "synthesised": True, "candidates": 1,
        "bearing_deg": 0.5, "label": "red backpack", "match_probability": 1.0, "match_margin": 1.0,
        "similarity": 1.0}
NO = {"answer": "no", "score": 0.05}


def _scan(wall, range_m):
    return {"mono": wall, "wall": wall, "usable": True, "a0": -180.0, "da": 1.0, "r": [range_m] * 360}


def tiered_record(root):
    """Four scan turns with nothing in view, two moves at the target, and a
    stop with it centered at 0.35 m for a second frame."""
    d = root / "tiered"
    (d / "sensors").mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps(_meta("tiered")))
    snap = {"seq": 0, "t": T0, "map": {"usable": False}, "pose": {
        "usable": True, "map_id": "m", "frame_id": "map", "x_m": 1.0, "y_m": 1.0, "heading_deg": 0.0}}
    (d / "sensors" / "map-0000.json").write_text(json.dumps(snap))      # one at every start
    rows = [{"kind": "start", "t": T0}, {"kind": "map", "t": T0, "file": "sensors/map-0000.json"}]
    for k in range(1, 5):
        rows.append(_step(k, "RIGHT", turn=45, perception=ABSENT, landed=NO if k > 1 else None,
                          detail={"action": "turn_right", "turned_deg": 45, "heading_deg": 45.0 * k}))
    rows.append(_step(5, "FORWARD", perception=SEEN, detail={"action": "forward", "moved": 1}))
    rows.append(_step(6, "FORWARD", perception=SEEN, detail={"action": "forward", "moved": 1}))
    rows.append(_step(7, "STOP", perception=SEEN, detail={"action": "stop"}, objects=["red backpack"],
                      identity={"local_status": "answered", "local_score": 0.9, "confirmed": True}))
    _write(d / "trace.jsonl", rows)
    _write(d / "sensors" / "scan.jsonl",
           [_scan(T0 + k, 2.0) for k in range(5)] + [_scan(T0 + k, 0.35) for k in (5, 6, 7)])
    return d


def explore_record(root, **meta):
    """A survey: one frontier goal sent on a small half-known map, two ticks
    on the way, and its end."""
    d = root / "explore"
    (d / "sensors").mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps(_meta("explore", **{
        "kind": "survey", "job": "survey", "target_object": None, **meta})))
    w = h = 80                                       # 4 m square, 5 cm cells
    cells = [-1] * (w * h)
    for j in range(20, 60):
        for i in range(20, 50):
            cells[j * w + i] = 100 if j in (20, 59) or i == 20 else 0
    snap = {"seq": 0, "t": T0 + 1, "map": {
        "usable": True, "map_id": "m", "map_version": 1, "resolution_m": 0.05, "width": w,
        "height": h, "origin_x_m": 0.0, "origin_y_m": 0.0, "cells": cells},
        "pose": {"usable": True, "map_id": "m", "frame_id": "map", "x_m": 1.5, "y_m": 2.0,
                 "heading_deg": 90.0}}
    (d / "sensors" / "map-0000.json").write_text(json.dumps(snap))
    pose = [1.5, 2.0, 90.0]
    ev = lambda tick, event, **k: {"kind": "explore", "t": T0 + tick, "event": {  # noqa: E731
        "event": event, "t": 50.0 + tick, "pose": pose, **k}}
    rows = [{"kind": "start", "t": T0},
            _step(1, "GOAL", detail="goal sent (frontier) to (2.47, 2.0)"),
            {"kind": "map", "t": T0 + 1, "file": "sensors/map-0000.json"},
            ev(1, "goal_sent", kind="frontier", goal=[2.47, 2.0]),
            _step(2, "WAIT", executed=False, detail="nav2 active: frontier"),
            _step(3, "WAIT", executed=False, detail="nav2 active: frontier")]
    _write(d / "trace.jsonl", rows)
    return d


def _rewrite(d, change):
    rows = [json.loads(x) for x in (d / "trace.jsonl").read_text().splitlines()]
    for r in rows:
        change(r)
    _write(d / "trace.jsonl", rows)


def _hashes(d):
    return {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(d).rglob("*") if p.is_file()}


def _choices(d):
    return mr.Replay(mr.load_record(d)).run()


# ---------- tiered ----------

def test_the_tiered_policy_reproduces_a_short_find(tmp_path):
    got = mr.replay_record(mr.load_record(tiered_record(tmp_path)))
    assert [s["replayed"][:2] for s in got["steps"]] == [["verb", "RIGHT"]] * 4 + [
        ["verb", "FORWARD"]] * 2 + [["verb", "STOP"]]
    assert all(s["reproduced"] for s in got["steps"]), got["steps"]
    assert got["answers_unmatched"] == 0


def test_the_replayed_choice_does_not_follow_the_recorded_one(tmp_path):
    """No peeking: every field that carries the recorded choice is changed,
    and the replay chooses exactly what it chose before."""
    d = tiered_record(tmp_path)
    before = _choices(d)

    def lie(r):
        if r["kind"] == "step":
            r.update(action="REVERSE", reasoning="a lie")
            r["scene"].update(safest_direction="LEFT", turn_deg=17, _navigate={"action": "LEFT"})
    _rewrite(d, lie)
    assert _choices(d) == before
    got = mr.replay_record(mr.load_record(d))
    assert not any(s["equal"] for s in got["steps"])


def test_the_replayed_choice_does_follow_the_inputs(tmp_path):
    """The other half: the same test would pass on a replay that ignores its
    inputs. Take the target out of view and the approach goes away."""
    d = tiered_record(tmp_path)
    before = _choices(d)
    _rewrite(d, lambda r: r.update(perception=ABSENT) if r["kind"] == "step" else None)
    after = _choices(d)
    assert after[:4] == before[:4]
    assert [c[1] for c, _ in after[4:]] == ["RIGHT"] * 3


def test_the_reply_is_given_only_after_the_choice(tmp_path):
    """A refusal recorded on a step cannot change that step's choice."""
    d = tiered_record(tmp_path)
    before = _choices(d)

    def refuse(r):
        if r.get("tick") == 5:
            r.update(executed=False, detail="Blocked FORWARD: stopped after 0.0cm")
    _rewrite(d, refuse)
    assert _choices(d)[4] == before[4]


def test_an_arrival_with_no_recorded_verdict_is_not_reproduced(tmp_path):
    d = tiered_record(tmp_path)
    _rewrite(d, lambda r: r.update(arrival=None) if r.get("tick") == 7 else None)
    last = mr.replay_record(mr.load_record(d))["steps"][-1]
    assert mr.M_IDENTITY in last["missing"] and not last["reproduced"]


def test_an_answer_with_no_open_question_is_counted(tmp_path):
    d = tiered_record(tmp_path)
    _rewrite(d, lambda r: r["tier"].update(local_landed=NO) if r.get("tick") == 1 else None)
    assert mr.replay_record(mr.load_record(d))["answers_unmatched"] == 1


def test_a_recorded_yes_lands_with_its_own_bearing(tmp_path):
    """The record keeps the bearing the tier worked out, not the model's box:
    the box given back must work out to that bearing again, and the search
    turns toward it."""
    d = tiered_record(tmp_path)
    before = _choices(d)
    _rewrite(d, lambda r: r["tier"].update(local_landed={
        "answer": "yes", "score": 0.9, "bearing_deg": -20.0}) if r.get("tick") == 3 else None)
    replay, scenes = mr.Replay(mr.load_record(d)), []
    step = replay.agent.step
    replay.agent.step = lambda: scenes.append(step()) or scenes[-1]
    after = replay.run()
    landed = scenes[2].scene["_tier"]["local_landed"]
    assert landed["answer"] == "yes" and landed["bearing_deg"] == pytest.approx(-20.0, abs=0.2)
    assert after[:2] == before[:2] and after[2][0][1] == "LEFT"


def test_a_replay_opens_no_connection_and_asks_no_model(tmp_path, monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("the replay opened a connection")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    assert mr.replay_record(mr.load_record(tiered_record(tmp_path)))["steps"][-1]["reproduced"]


def _config(d, **over):
    meta = json.loads((d / "meta.json").read_text())
    meta["brain_config"].update(over)
    (d / "meta.json").write_text(json.dumps(meta))


@pytest.mark.parametrize("on_a_worker", [False, True])
def test_a_question_for_the_cloud_is_named_not_asked(tmp_path, on_a_worker):
    """With no local tier the policy's questions go to the cloud: the replay
    refuses them, and that step and every later one lacks the answer. On the
    tier's worker (the default) the question once waited forever, unnamed."""
    d = tiered_record(tmp_path)
    _config(d, tier_local_vlm_url="", tier_async_cloud=on_a_worker)
    got = _choices(d)
    asked = [mr.M_CLOUD in missing for _, missing in got]
    assert True in asked and all(asked[asked.index(True):])


@pytest.mark.parametrize("confirmed, action", [(True, "STOP"), (False, "FORWARD")])
def test_the_simulators_own_verdict_is_taken_from_the_record(tmp_path, confirmed, action):
    """A default simulator find has no local model: its geometry judges the
    arrival, from detections no record holds. The verdict is recorded."""
    d = tiered_record(tmp_path)
    _rewrite(d, lambda r: r["arrival"]["identity"].update(
        tier="sim", confirmed=confirmed, local_status=None, local_score=None)
        if r.get("tick") == 7 else None)
    choice, missing = _choices(d)[-1]
    assert (choice[1], missing) == (action, [])


def test_a_records_own_odometry_is_used(tmp_path):
    d = tiered_record(tmp_path)
    _rewrite(d, lambda r: r.update(odometry={"heading_deg": 200.0 + r["tick"], "distance_m": 3.0})
             if r["kind"] == "step" else None)
    replay, seen = mr.Replay(mr.load_record(d)), []
    step = replay.agent.step
    replay.agent.step = lambda: seen.append(replay.agent.robot.get_odometry()) or step()
    replay.run()
    assert [o["heading_deg"] for o in seen] == [200.0 + k for k in range(1, 8)]


def test_a_scan_from_another_time_is_not_held(tmp_path):
    d = tiered_record(tmp_path)
    _write(d / "sensors" / "scan.jsonl", [_scan(T0, 2.0)])      # the file stopped early
    got = _choices(d)
    assert mr.M_SCAN in got[-1][1]


def test_strict_reads_nothing_from_after_the_step_began(tmp_path):
    """The rule takes the nearest scan, which can be one from after the
    choice; `strict` shows how much of a score leans on that."""
    d = tiered_record(tmp_path)
    _write(d / "sensors" / "scan.jsonl", [_scan(T0 + k + 0.1, 2.0) for k in range(4)]
           + [_scan(T0 + k + 0.1, 0.35) for k in (4, 5, 6)])        # each just after a step began
    for strict, want in ((False, 0.35), (True, 2.0)):
        replay = mr.Replay(mr.load_record(d), strict)
        replay.stage.enter(4)
        assert replay.agent.robot.get_scan()["ranges_m"][0] == want


def test_strict_with_nothing_earlier_names_the_input(tmp_path):
    """The first map is filed after the first goal here: strict once planned
    on it and counted the step."""
    d = explore_record(tmp_path)
    first = mr.replay_record(mr.load_record(d), strict=True)["steps"][0]
    assert mr.M_MAP in first["missing"] and not first["reproduced"]
    d = tiered_record(tmp_path)
    _write(d / "sensors" / "scan.jsonl", [_scan(T0 + 6.1, 0.35)])
    last = mr.replay_record(mr.load_record(d), strict=True)["steps"][-1]
    assert mr.M_SCAN in last["missing"] and not last["reproduced"]


def test_a_question_the_cloud_took_over_is_named(tmp_path):
    """The local model did not take it, so the row has `cloud_landed` and no
    `local_landed`: the held question once stayed open with nothing named."""
    d = tiered_record(tmp_path)
    _rewrite(d, lambda r: r["tier"].update(local_landed=None, cloud_landed=r["tick"] == 3)
             if r["kind"] == "step" and r["tick"] in (2, 3) else None)
    assert [mr.M_CLOUD in missing for _, missing in _choices(d)] == [False] * 2 + [True] * 5


@pytest.mark.parametrize("next_row_says_no", [True, False])
def test_an_answer_taken_inside_the_arrival_check_is_the_next_rows(tmp_path, next_row_says_no):
    """The geometry says no at tick 7 with a local question out. The live
    check took that answer, and the next row reports it."""
    d = tiered_record(tmp_path)
    rows = [json.loads(x) for x in (d / "trace.jsonl").read_text().splitlines()]
    rows[-1]["arrival"]["identity"].update(tier="sim", confirmed=False, local_status=None,
                                           local_score=None)
    rows.append(_step(8, "FORWARD", perception=SEEN, detail={"action": "forward", "moved": 1},
                      landed=NO if next_row_says_no else None,
                      identity={"tier": "sim", "confirmed": False}))
    _write(d / "trace.jsonl", rows)
    replay = mr.Replay(mr.load_record(d))
    asked = []
    drop = replay.questions.drop
    replay.questions.drop = lambda: asked.append(replay.questions.open is not None) or drop()
    last = replay.run()[-1][1]
    assert asked[0], "no question was out: the test shows nothing"
    assert (mr.M_LOCAL in last) is not next_row_says_no
    assert replay.stage.unmatched == 0


@pytest.mark.parametrize("identity", [{"tier": "cloud", "confirmed": True},
                                      {"undecided": True, "confirmed": False}])
def test_a_verdict_it_cannot_give_is_named(tmp_path, identity):
    d = tiered_record(tmp_path)
    _rewrite(d, lambda r: r["arrival"].update(identity=identity) if r.get("tick") == 7 else None)
    assert mr.M_IDENTITY in _choices(d)[-1][1]


def test_odometry_recorded_as_unusable_stays_unusable(tmp_path):
    d = tiered_record(tmp_path)
    _rewrite(d, lambda r: r.update(odometry=None) if r.get("tick") == 3 else None)
    replay = mr.Replay(mr.load_record(d))
    usable = []
    step = replay.agent.step
    replay.agent.step = lambda: usable.append(replay.agent.robot.get_odometry()["usable"]) or step()
    replay.run()
    assert usable == [True, True, False, True, True, True, True]


def test_another_revisions_broken_record_is_not_this_ones(tmp_path):
    tiered_record(tmp_path).rename(tmp_path / "good")
    other = tiered_record(tmp_path)
    meta = json.loads((other / "meta.json").read_text())
    (other / "meta.json").write_text(json.dumps({**meta, "identity": {"git_revision": "other"}}))
    (other / "trace.jsonl").write_text('{"kind": "st')
    assert mr.main([str(tmp_path), "--revision", "abc123def"]) == 0


def test_an_absent_local_model_is_named_from_then_on(tmp_path):
    d = tiered_record(tmp_path)
    _rewrite(d, lambda r: r["tier"].update(local_landed={"answer": "absent"})
             if r.get("tick") == 2 else None)
    assert [mr.M_LOCAL in missing for _, missing in _choices(d)] == [False] + [True] * 6


# ---------- explore ----------

def test_explore_chooses_a_goal_from_the_recorded_map(tmp_path):
    got = mr.replay_record(mr.load_record(explore_record(tmp_path)))
    first, *rest = got["steps"]
    assert first["replayed"][:2] == ["goal", "frontier"] and first["missing"] == []
    for s in rest:      # on the way: nav2's state is in no C1 record
        assert s["equal"] and mr.M_GOAL in s["missing"] and not s["reproduced"]


def test_explores_goal_does_not_follow_the_recorded_goal(tmp_path):
    d = explore_record(tmp_path)
    before = _choices(d)

    def lie(r):
        if r["kind"] == "explore":
            r["event"].update(goal=[1.2, 1.2], kind="view")
        if r.get("tick") == 1:
            r.update(action="WAIT", detail="nav2 active: view")
    _rewrite(d, lie)
    assert _choices(d) == before
    # Nor the fact that a goal was sent: the first tick's inputs do not hang on it.
    rows = [json.loads(x) for x in (d / "trace.jsonl").read_text().splitlines()]
    _write(d / "trace.jsonl", [r for r in rows if r["kind"] != "explore"])
    assert _choices(d)[0][0][:2] == before[0][0][:2] == ("goal", "frontier")
    _write(d / "trace.jsonl", rows)
    assert not mr.replay_record(mr.load_record(d))["steps"][0]["equal"]


def test_a_find_that_reads_the_frames_detections_holds_no_step(tmp_path):
    d = explore_record(tmp_path, kind="find", job="find", target_object="red backpack")
    got = mr.replay_record(mr.load_record(d))
    assert all(mr.M_DETECTIONS in s["missing"] for s in got["steps"])
    assert not any(s["reproduced"] for s in got["steps"])


# ---------- the rules ----------

@pytest.mark.parametrize("a, b, same", [
    (("goal", "frontier", 1.0, 1.0), ("goal", "frontier", 1.04, 1.0), True),
    (("goal", "frontier", 1.0, 1.0), ("goal", "frontier", 1.06, 1.0), False),
    (("goal", "frontier", 1.0, 1.0), ("goal", "view", 1.0, 1.0), False),
    (("verb", "RIGHT", 45), ("verb", "RIGHT", 45), True),
    (("verb", "RIGHT", 45), ("verb", "RIGHT", 20), False),
    (("wait", "goal"), ("wait", "other"), False),
])
def test_when_two_choices_are_the_same(a, b, same):
    assert mr.same_choice(a, b) is same


def test_every_step_is_in_the_denominator():
    steps = [{"recorded": ["wait", "goal"], "replayed": ["wait", "goal"], "equal": True,
              "missing": missing, "reproduced": not missing} for missing in ([], ["pose"], [])]
    steps.append({"recorded": ["stop"], "replayed": ["wait", "goal"], "equal": False, "missing": [],
                  "reproduced": False})
    s = mr.summarize([{"steps": steps}])
    assert (s["steps"], s["reproduced"], s["share"]) == (4, 2, 0.5)
    assert (s["not_held"], s["held_but_different"], s["equal_with_stand_ins"]) == (1, 1, 3)
    assert s["best_constant"] == {"choice": "wait goal", "steps": 3, "share": 0.75}


def test_just_under_the_bar_is_not_met():
    """The share is rounded for reading; the verdict is not."""
    step = {"recorded": ["stop"], "replayed": ["stop"], "equal": True, "missing": [], "reproduced": True}
    miss = {**step, "equal": False, "reproduced": False}
    run = {"record": "r", "policy": "tiered", "kind": "find", "body": "sim", "revision": "r",
           "answers_unmatched": 0}
    got = mr.c4([{**run, "steps": [step] * 47499 + [miss] * 2501}])
    assert got["total"]["share"] == 0.95 and got["met"] is False
    assert mr.c4([{**run, "steps": [step] * 95 + [miss] * 5}])["met"] is True


def test_a_record_that_cannot_be_replayed_is_listed_not_dropped(tmp_path):
    records = tmp_path / "records"
    for name in ("good", "cut", "empty", "drill"):
        tiered_record(records / name).rename(records / f"{name}-1")
        (records / name).rmdir()
    with open(records / "cut-1" / "trace.jsonl", "a") as f:
        f.write('{"kind": "st')
    _write(records / "empty-1" / "trace.jsonl", [{"kind": "start", "t": T0}])
    meta = json.loads((records / "drill-1" / "meta.json").read_text())
    (records / "drill-1" / "meta.json").write_text(json.dumps({**meta, "fault": "hung_tick"}))
    out = tmp_path / "c4.json"
    assert mr.main([str(records), "--out", str(out)]) == 1
    got = json.loads(out.read_text())
    assert [r["record"] for r in got["refused"]] == ["cut-1", "drill-1", "empty-1"]
    assert got["total"]["reproduced"] == got["total"]["steps"] == 7 and got["met"] is False


@pytest.mark.parametrize("key, value", [("arrival_low_target", "on"), ("explore_floor_range", "on"),
                                        ("tier_local_direction", True)])
def test_a_setting_the_replay_does_not_play_is_refused(tmp_path, key, value):
    d = tiered_record(tmp_path)
    _config(d, **{key: value})
    with pytest.raises(mr.Unsupported):
        mr.Replay(mr.load_record(d))


def test_a_record_it_cannot_play_faithfully_is_refused(tmp_path):
    d = tiered_record(tmp_path)
    _rewrite(d, lambda r: r.update(frame_meta={"source": "teleop"}) if r["kind"] == "step" else None)
    with pytest.raises(mr.Unsupported):
        mr.Replay(mr.load_record(d))
    d = explore_record(tmp_path)
    meta = json.loads((d / "meta.json").read_text())
    meta["brain_config"]["planner"] = "on"
    (d / "meta.json").write_text(json.dumps(meta))
    with pytest.raises(mr.Unsupported):
        mr.Replay(mr.load_record(d))


# ---------- a reader ----------

def test_a_run_leaves_the_log_as_it_found_it(tmp_path):
    tiered_record(tmp_path)
    before = logging.root.manager.disable
    mr.main([str(tmp_path)])
    assert logging.root.manager.disable == before


def test_the_record_is_not_changed_and_the_replay_goes_where_told(tmp_path):
    records = tmp_path / "records"
    records.mkdir()
    tiered_record(records)
    explore_record(records)
    before = _hashes(records)
    out = tmp_path / "out"
    assert mr.main([str(records), "--write", str(out), "--out", str(tmp_path / "c4.json")]) == 0
    assert _hashes(records) == before
    assert sorted(p.name for p in out.rglob("*.json")) == ["replay-explore.json", "replay-tiered.json"]
    got = json.loads((tmp_path / "c4.json").read_text())
    assert got["met"] is True and got["total"]["steps"] == 7 and got["surveys"]["steps"] == 3


@pytest.mark.parametrize("where", ["records", "records/tiered", "records/tiered/deeper"])
def test_nothing_is_written_inside_a_record(tmp_path, where):
    """`--write` at the folder that holds the records would land in each."""
    records = tmp_path / "records"
    records.mkdir()
    tiered_record(records)
    before = _hashes(records)
    with pytest.raises(SystemExit):
        mr.main([str(records), "--write", str(tmp_path / where)])
    assert _hashes(records) == before


# ---------- C4 as measured ----------

def test_c4_as_measured():
    got = json.loads((EVIDENCE / "f-c4.json").read_text())
    assert got["met"] is False
    total, tiered, explore = got["total"], got["by_policy"]["tiered"], got["by_policy"]["explore"]
    assert (total["missions"], total["reproduced"], total["steps"]) == (20, 9325, 12685)
    assert (tiered["reproduced"], tiered["steps"], tiered["not_held"]) == (9325, 9328, 0)
    assert (explore["reproduced"], explore["steps"], explore["not_held"]) == (0, 3357, 3357)
    assert explore["equal_with_stand_ins"] == 3273
    assert (got["surveys"]["reproduced"], got["surveys"]["steps"]) == (142, 3532)
    assert sum(m["steps"] for m in got["by_mission"]) == 12685 + 3532
    assert got["strict"] is False


def test_c4_with_no_reading_from_after_a_step_began():
    """Tiered holds; the surveys' goals lean on a map filed just after the
    choice (84 of 118 by the rule)."""
    got = json.loads((EVIDENCE / "f-c4-strict.json").read_text())
    assert got["strict"] is True and got["met"] is False
    tiered, explore = got["by_policy"]["tiered"], got["by_policy"]["explore"]
    assert (tiered["reproduced"], tiered["steps"]) == (9321, 9328)
    assert (explore["reproduced"], explore["equal_with_stand_ins"]) == (0, 3059)
    assert (got["surveys"]["reproduced"], got["surveys"]["steps"]) == (74, 3532)
    assert got["surveys"]["by_recorded_choice"]["goal frontier"]["reproduced"] == 18


# ---------- C4 again: the 25 missions and their scorer ----------

@pytest.fixture(scope="module")
def f2():
    """f2_live.py and f2_score.py, as run by hand."""
    sys.path.insert(0, str(EVIDENCE))
    try:
        yield importlib.import_module("f2_live"), importlib.import_module("f2_score")
    finally:
        sys.path.remove(str(EVIDENCE))


def test_the_missions_are_c1s_own_list(f2):
    """The same policies, houses and targets as C1's 25; five tiered finds
    have a local model that says yes to a frame."""
    c1 = [json.loads(x) for x in (EVIDENCE / "c1.jsonl").read_text().splitlines()]
    mine = [m[:3] for m in f2[0].MISSIONS]
    assert sorted(mine, key=str) == sorted(((r["kind"], r["house"], r["target"]) for r in c1), key=str)
    says = [m[3] for m in f2[0].MISSIONS]
    assert (says.count("no"), says.count("yes"), says.count("no,no,yes")) == (5, 3, 2)
    assert says[10:] == [None] * 15


def test_the_stand_in_answers_a_frame_in_turn_and_an_arrival_yes(f2, monkeypatch):
    from service.local_vlm import driver, server
    asked, made = [], []
    monkeypatch.setattr(driver.EdgeDriver, "ask",
                        lambda self, jpeg, words, deadline_s, box=False: asked.append(words))
    monkeypatch.setattr(server, "create_app", lambda make: made.append(make))
    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(run=lambda *a, **k: None))
    monkeypatch.setattr(sys, "argv", ["-c", "1", "yes", "no,no,yes"])
    space = {}
    exec(compile(f2[0].SERVICE, "service", "exec"), space)      # noqa: S102 -- the harness's own program
    vlm = object.__new__(space["Driver"])
    for box in (True, True, True, False, True):
        vlm.ask(b"", "bed", 1.0, box=box)
    assert asked == ["plain thing", "plain thing", "yes thing", "yes thing", "plain thing"]


def test_a_mission_is_run_again_only_if_it_wrote_no_step(f2):
    none, some = {"n": 3, "wrote_steps": 0}, {"n": 3, "wrote_steps": 5, "whole": False}
    assert f2[0].to_run([], 3) and f2[0].to_run([none], 3) and f2[0].to_run([some], 4)
    assert not f2[0].to_run([some], 3) and not f2[0].to_run([none, some], 3)
    assert not f2[0].to_run([none, none], 3)
    assert f2[1].last_tries([{"n": 0}, {**none, "n": 2}, none, some]) == [{**none, "n": 2}, some]


@pytest.fixture
def harness(f2, tmp_path, monkeypatch):
    """f2_live's own loop over two missions; `plan` says how each try ends."""
    live = f2[0]
    root, out, tries, plan = tmp_path / "records", tmp_path / "f2-live.jsonl", [], {}
    root.mkdir()
    monkeypatch.setenv("PICAR_ROS_NETWORK", "host")
    for name in [k for k in os.environ if k.startswith("SIM_")]:
        monkeypatch.delenv(name)
    monkeypatch.setattr(live, "MISSIONS", live.MISSIONS[:2])

    class Killed(BaseException):
        """The mission's process ends here, whatever it was doing."""

    def mission(m, where):
        n = live.MISSIONS.index(m) + 1
        steps = plan.get(n, 4)
        (where / f"rec-{n}-{len(tries)}").mkdir()
        _write(where / f"rec-{n}-{len(tries)}" / "trace.jsonl", [{"kind": "step"}] * abs(steps))
        if steps < 0:
            raise Killed
        return {"whole": True, "record": f"rec-{n}-{len(tries)}", "wrote_steps": steps}
    monkeypatch.setattr(live, "run_one", mission)

    def run(argv):
        monkeypatch.setattr(sys, "argv", ["f2_live.py", "--records", str(root), "--out", str(out), *argv])
        return live.main()

    def child(cmd, **_):
        n = cmd[cmd.index("--one") + 1]
        if plan.get("refused"):
            return                                  # the lock said no: nothing began
        tries.append(int(n))
        try:
            run(["--one", n])
        except Killed:
            pass
    monkeypatch.setattr(live.subprocess, "run", child)
    monkeypatch.setattr(live, "alive", lambda begun: False, raising=False)
    return types.SimpleNamespace(run=run, tries=tries, plan=plan, live=live,
                                 rows=lambda: live.rows_of(out))


def test_a_killed_mission_is_recorded_as_cut_and_not_started_again(harness):
    harness.plan[1] = -3                            # killed after three steps
    assert harness.run([]) == 1                     # it stops there, and says so
    assert harness.run([]) == 0                     # started again: on to the next mission
    assert harness.run([]) == 0
    assert harness.tries == [1, 2]
    cut, whole = harness.rows()
    assert (cut["n"], cut["cut"], cut["whole"], cut["wrote_steps"]) == (1, True, False, 3)
    assert cut["record"] == "rec-1-1" and cut["kind"] == "tiered" and "cut" not in whole


def test_a_mission_killed_with_the_loop_or_before_its_first_step_is_cut_too(harness, monkeypatch):
    harness.plan[1] = -3

    def both(cmd, **_):
        child(cmd)
        raise KeyboardInterrupt                     # the loop died with it
    child = harness.live.subprocess.run
    monkeypatch.setattr(harness.live.subprocess, "run", both)
    with pytest.raises(KeyboardInterrupt):
        harness.run([])
    monkeypatch.setattr(harness.live.subprocess, "run", child)
    monkeypatch.setattr(harness.live, "steps_in", lambda record: [])        # not one step written
    assert harness.run([]) == 0 and harness.tries == [1, 2]
    assert [(r["n"], bool(r.get("cut")), r["wrote_steps"]) for r in harness.rows()] == [
        (1, True, 0), (2, False, 4)]


def test_a_refused_lock_is_not_a_cut_and_a_live_mission_is_left_alone(harness, monkeypatch):
    harness.plan["refused"] = True
    assert harness.run([]) == 1 and harness.rows() == []
    harness.plan.update({"refused": False, 1: -3})
    monkeypatch.setattr(harness.live, "alive", lambda begun: True)
    assert harness.run([]) == 1 and harness.rows() == []     # its process still runs
    assert harness.run([]) == 1 and harness.tries == [1]
    harness.plan.clear()
    monkeypatch.setattr(harness.live, "alive", lambda begun: False)
    assert harness.run([]) == 0 and harness.tries == [1, 2]


def test_the_verdict_needs_every_mission_whole_and_played(f2):
    kinds = ["tiered"] * 10 + ["explore"] * 10 + ["survey"] * 5
    live = [{"n": n, "kind": k, "whole": True, "dirty": False} for n, k in enumerate(kinds, 1)]
    c4 = {"met": True, "refused": [], "by_policy": {
        "tiered": {"missions": 10, "steps": 100, "reproduced": 95},
        "explore": {"missions": 10, "steps": 100, "reproduced": 94}}}
    got = f2[1].verdict(live, c4)
    assert got["c4_met"] and got["trusted_alone"] == ["tiered"]
    cut = f2[1].verdict(live[:23] + live[24:], c4)          # killed as it ran: no row
    assert not cut["c4_met"] and cut["not_whole"] == [24] and cut["trusted_alone"] == ["tiered"]
    assert f2[1].verdict([{**live[0], "dirty": True}, *live[1:]], c4)["not_whole"] == [1]
    assert not f2[1].verdict([{**live[0], "whole": False}, *live[1:]], c4)["c4_met"]
    assert not f2[1].verdict([*live[:24], {**live[24], "whole": False}], c4)["c4_met"]
    assert not f2[1].verdict(live, {**c4, "met": False})["c4_met"]
    assert f2[1].verdict([{**live[0], "whole": False}, *live[1:]], c4)["trusted_alone"] == []
    c4["by_policy"]["tiered"]["missions"] = 9               # one of its records was refused
    assert f2[1].verdict(live, c4)["trusted_alone"] == []


@pytest.mark.parametrize("make", [tiered_record, explore_record])
def test_the_peeking_check_catches_a_replay_that_copies(f2, tmp_path, make):
    d = make(tmp_path)
    before = _hashes(d)
    got = f2[1].peeking(d, tmp_path / "lie")
    assert got["replay_moved"] == 0 and got["changed"] == got["steps"] == got["copycat_moved"] > 0
    assert _hashes(d) == before


def test_a_goal_is_moved_in_the_event_and_in_nav2s_reply_alike(f2):
    """Else the reply would read as someone else's goal, and the check would
    fail for a reason that is not peeking."""
    step = {"kind": "step", "action": "WAIT", "scene": {}}
    trace = [{**step, "action": "GOAL"},
             {"kind": "explore", "event": {"event": "goal_sent", "kind": "frontier", "goal": [1.0, 2.0]}},
             {**step, "inputs": {"goal": [{"state": "active", "x_m": 1.01, "y_m": 2.0},
                                          {"state": "active", "x_m": 5.0, "y_m": 5.0}, None]}}]
    f2[1].lie(trace)
    assert trace[1]["event"]["goal"] == pytest.approx([1.7, 1.4])
    own, other, none = trace[2]["inputs"]["goal"]
    assert (own["x_m"], own["y_m"]) == pytest.approx((1.71, 1.4)) and other["x_m"] == 5.0 and none is None


def test_the_old_stand_ins_score_is_the_record_without_its_inputs(f2, tmp_path):
    d = explore_record(tmp_path)
    rows = f2[1].rows(d)
    for r in rows:
        if r["kind"] == "step":
            r["inputs"], r["inputs_after"] = {"clock": [1.0]}, {}
    _write(d / "trace.jsonl", rows)
    old = f2[1].copy_with(d, f2[1].no_inputs, tmp_path / "old")
    assert all(s.inputs.reads is not None for s in mr.load_record(d).steps)
    assert all(s.inputs.reads is None for s in mr.load_record(old).steps)


def test_a_record_with_no_row_is_listed(f2, tmp_path):
    d = tiered_record(tmp_path)
    (tmp_path / "f2.jsonl").write_text("")                  # a file beside the records is not one
    assert f2[1].left_over(tmp_path, [{"record": d.name}]) == []
    assert [(r["record"], r["steps"]) for r in f2[1].left_over(tmp_path, [{"record": "x"}])] == [(d.name, 7)]


def test_no_policy_is_trusted_when_a_check_failed(f2):
    checks = {"verdict": {"c4_met": True, "trusted_alone": ["tiered"]}, "records_unchanged": True,
              "no_peeking": [{"steps": 5, "replay_moved": 0, "copycat_moved": 5}],
              "own_revision": [{"different": 0, "records": 2, "of": 2}]}
    assert f2[1].with_checks(checks)["verdict"] == {
        "c4_met": True, "trusted_alone": ["tiered"], "checks_clean": True}
    for bad in ({"records_unchanged": False},
                {"no_peeking": [{"steps": 5, "replay_moved": 1, "copycat_moved": 5}]},
                {"no_peeking": [{"steps": 5, "replay_moved": 0, "copycat_moved": 0}]},
                {"own_revision": [{"different": 1, "records": 2, "of": 2}]},
                {"own_revision": [{"different": 0, "records": 1, "of": 2}]}):
        assert f2[1].with_checks({**checks, **bad})["verdict"] == {
            "c4_met": False, "trusted_alone": [], "checks_clean": False}


def _f2(name):
    return json.loads((EVIDENCE / f"f2-{name}.json").read_text())


def test_c4_again_is_failed_on_the_cut_survey():
    """Decided before any score (`3.373-mission-recording.md`): survey 24 was
    killed from outside, so C4 is failed, whatever the finds' share."""
    live, checks = _f2("live"), _f2("checks")
    assert [r["n"] for r in live["tries"]] == [n for n in range(1, 26) if n != 24]
    assert all(r["whole"] and r["dirty"] is False and r["git_revision"] == "f4c79c37c"
               and r["steps_with_inputs"] == r["step_rows"] for r in live["tries"])
    assert [(r["steps"], r["unfinished"]) for r in live["left_no_row"]] == [(663, True)]
    assert checks["verdict"]["c4_met"] is False and checks["verdict"]["not_whole"] == [24]
    assert checks["verdict"]["checks_clean"] is True


@pytest.mark.parametrize("name", ["c4", "c4-strict"])
def test_c4_again_each_policy_alone(name):
    """Each policy's own answer on its ten finds: every step held and equal."""
    got = _f2(name)
    assert got["strict"] is (name == "c4-strict") and got["refused"] == [] and "met" not in got
    for policy, steps in (("tiered", 11772), ("explore", 3652)):
        s = got["by_policy"][policy]
        assert (s["missions"], s["steps"], s["reproduced"], s["not_held"]) == (10, steps, steps, 0)
    assert (got["total"]["reproduced"], got["total"]["steps"]) == (15424, 15424)
    assert (got["surveys"]["missions"], got["surveys"]["reproduced"], got["surveys"]["steps"]) == (
        4, 3086, 3086)
    assert _f2("checks")["verdict"]["trusted_alone"] == ["explore", "tiered"]


def test_what_the_missions_with_a_yes_did():
    """How thin the evidence for a yes is: three of the five never moved, and
    no yes came with the target in view."""
    tries = _f2("live")["tries"]
    yes = {r["n"]: r for r in tries if r["frame_question"] in ("yes", "no,no,yes")}
    assert sorted(yes) == [2, 5, 7, 8, 9] and not any(r["target_detected"] for r in yes.values())
    assert [set(yes[n]["actions"]) for n in (5, 7, 9)] == [{"LEFT", "RIGHT"}] * 3
    assert sum(yes[n]["wrote_steps"] for n in (5, 7, 9)) == 5807
    assert sum(yes[n]["actions"]["FORWARD"] for n in (2, 8)) == 186
    assert [r["n"] for r in tries if r["actions"].get("STOP") and r["kind"] == "tiered"] == [1, 3, 4, 10]
    felt = [(r["kind"], r["felt"]) for r in tries if r["felt"]]
    assert sum(n for k, n in felt if k == "explore") == 3 and sum(n for k, n in felt if k == "survey") == 7
    assert not any(r["hazard_refused"] for r in tries)


def test_what_the_recorded_inputs_changed():
    """The same records with 3.373.L's inputs taken away: explore holds no
    step and 138 of its choices differ; tiered misses two stops."""
    old = _f2("c4-old")
    tiered, explore = old["by_policy"]["tiered"], old["by_policy"]["explore"]
    assert (tiered["reproduced"], tiered["equal_with_stand_ins"]) == (11770, 11770)
    assert (explore["reproduced"], explore["equal_with_stand_ins"]) == (0, 3514)
    assert explore["other_steps"] == {"steps": 404, "reproduced": 0, "equal_with_stand_ins": 297}
    assert explore["by_recorded_choice"]["goal approach"]["equal_with_stand_ins"] == 0
    assert (old["surveys"]["reproduced"], old["surveys"]["equal_with_stand_ins"]) == (131, 2931)


def test_c4_agains_checks():
    got = _f2("checks")
    assert got["held_but_different"] == [] and got["records_unchanged"] is True
    peek = got["no_peeking"]
    assert len(peek) == 24 and sum(p["steps"] for p in peek) == 18510
    assert all(p["replay_moved"] == 0 and p["changed"] == p["copycat_moved"] == p["steps"] for p in peek)
    assert [(r["revision"], r["records"], r["steps"], r["different"]) for r in got["own_revision"]] == [
        ("f4c79c37c", 24, 18510, 0)]
    split = got["tiered_by_frame_answer"]
    assert [(k, v["missions"], v["steps"], v["reproduced"]) for k, v in split.items()] == [
        ("always no", 5, 2042, 2042), ("some or all yes", 5, 9730, 9730)]
