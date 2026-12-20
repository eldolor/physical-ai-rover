# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.175.I: a history per place (seen, missed, not reached, unvisited; with the
mission, its time and the room), belief read from it, and a recall that does
not arrive is a cost on the recall order, never a miss
(docs/plans/ros-alignment/3.175-memory-when-things-move.md, "3.175.I criteria
and design, fixed")."""

import importlib.util
import json
from pathlib import Path

import pytest

from brain.explore import RECALL_MAX
from brain.inventory import (HISTORY_N, RECALL_LATER, RECALL_SKIP, REPORT_BELIEF,
                             Inventory, _history_belief, not_reached_cost)
from control.inventory_store import _for_s3
from tests.test_inventory import _scan
from tests.test_map_frame_carry import SAVED, _pose, _session_one
from tests.test_recall_3172 import _far_floor, _report, _row, _runner

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "evaluations/memory-moved-3175"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _stool(inv):
    return next(lm for lm in inv.landmarks if lm.label == "stool")


def _entry(seq, outcome, belief=0.98, t=None, room="kitchen", mission_id=None):
    return {"seq": seq, "mission_id": mission_id, "t": t, "room": room,
            "outcome": outcome, "belief": belief}


def _with_history(row, entries):
    return dict(row, history=entries)


def _old(saved):
    """`_session_one()`'s report as one saved before 3.175.I (no history)."""
    for d in saved["reported"] + saved["candidates"]:
        d.pop("history", None)
    return saved


# ---------- I6: an old report reads as dev read it ----------

def test_i6_two_hundred_old_reports_seed_as_dev_did():
    """I6: 200 reports saved before the history, seeded: every carried
    landmark and the recall list equal `dev` `15ebf960e`'s, frozen before any
    of 3.175.I's code."""
    old = _load("old_reports_3175i", EVAL / "old_reports.py")
    ref = json.loads((EVAL / "old-reports-ref-15ebf960e.json").read_text())
    got = [old.answer(r) for r in old.draw()]
    assert len(ref) == len(got) == 200
    assert sum(1 for x in ref if x["recall"]) == 91           # the draw recalls something
    differ = [i for i, (a, b) in enumerate(zip(got, ref)) if a != b]
    assert differ == []


def test_a_row_without_history_reads_as_one_unknown_entry_at_its_belief():
    inv = Inventory()
    inv.seed(SAVED, dict(_old(_session_one()), carry_seq=2))
    stool = _stool(inv)
    assert len(stool.history) == 1
    e = stool.history[0]
    assert e["outcome"] == "unknown" and e["belief"] == pytest.approx(stool.belief, abs=1e-9)
    assert e["seq"] == stool.seen_seq and stool.recall_cost == 0


# ---------- the history ----------

def test_each_mission_adds_one_entry_with_its_time_room_and_outcome():
    inv = Inventory()
    inv.seed(SAVED, dict(_old(_session_one()), carry_seq=2))      # this mission is 3
    inv.observe([{"label": "stool", "bearing_deg": 0.0}], _pose(), _scan({0: 2.0}),
                room="hallway")
    rep = inv.report(now=1_800_000_000.0, mission_id="m3")
    row = next(d for d in rep["reported"] if d["label"] == "stool")
    assert row["history"][-1] == _entry(3, "seen", round(_stool(inv).belief, 3),
                                        t=1_800_000_000.0, room="hallway", mission_id="m3")
    assert row["history"][0]["outcome"] == "unknown"
    box = next(d for d in rep["reported"] + rep["candidates"] if d["label"] == "box")
    assert box["history"][-1]["outcome"] == "unvisited"


def test_the_outcome_precedence_seen_missed_not_reached_unvisited():
    inv = Inventory()
    inv.seed(SAVED, dict(_session_one(), carry_seq=0))
    stool = _stool(inv)
    assert stool.outcome(inv.carry_seq) == "unvisited"
    assert inv.not_reached(stool.x, stool.y) == 1
    assert stool.outcome(inv.carry_seq) == "not_reached"
    inv.observe([], _pose(y=0.5), _scan({0: 3.0}))           # looked at, not there
    assert stool.outcome(inv.carry_seq) == "missed"
    inv.observe([{"label": "stool", "bearing_deg": 0.0}], _pose(x=2.0, y=-2.0, h=270.0),
                _scan({0: 2.0}))
    assert stool.outcome(inv.carry_seq) == "seen"


def test_the_history_keeps_the_newest_n():
    saved = _session_one()
    saved["carry_seq"] = 20
    for d in saved["reported"] + saved["candidates"]:
        d["history"] = [_entry(i, "seen") for i in range(12)]
    inv = Inventory()
    inv.seed(SAVED, saved)
    assert HISTORY_N == 8
    assert [e["seq"] for e in _stool(inv).history] == list(range(4, 12))
    row = next(d for d in inv.report()["reported"] if d["label"] == "stool")
    assert len(row["history"]) == HISTORY_N and row["history"][-1]["seq"] == 21


def test_bad_entries_are_dropped_and_none_left_reads_as_the_row():
    saved = _session_one()
    saved["carry_seq"] = 5
    stool_row = next(d for d in saved["reported"] if d["label"] == "stool")
    stool_row["history"] = [_entry(1, "teleported"), _entry(2, "seen", belief=1.0),
                            _entry(3, "seen", belief=float("nan")), "x",
                            _entry(4, "seen", belief=True)]
    inv = Inventory()
    inv.seed(SAVED, saved)
    assert [e["outcome"] for e in _stool(inv).history] == ["unknown"]
    stool_row["history"] = [_entry(2, "seen", belief=0.9, t=float("inf")),
                            _entry(99, "seen", belief=0.95)]     # seq past the head: None
    inv = Inventory()
    inv.seed(SAVED, saved)
    h = _stool(inv).history
    assert [(e["seq"], e["t"]) for e in h] == [(None, None), (2, None)]
    assert _stool(inv).belief == pytest.approx(0.9)            # the newest entry's


def test_belief_is_the_histories_not_the_rows():
    """The history governs: a carried landmark starts from its newest entry."""
    saved = _session_one()
    saved["carry_seq"] = 3
    for d in saved["reported"]:
        d["history"] = [_entry(2, "seen", 0.95), _entry(3, "unvisited", 0.85)]
    inv = Inventory()
    inv.seed(SAVED, saved)
    assert _stool(inv).belief == pytest.approx(0.85)
    assert _history_belief(_stool(inv).history) == pytest.approx(0.85)


def test_bug_pass_missions_that_never_went_there_keep_one_unvisited_entry():
    """Two not-reached, then six finds elsewhere: the skip still holds."""
    saved = _session_one()
    saved["carry_seq"] = 2
    stool_row = next(d for d in saved["reported"] if d["label"] == "stool")
    stool_row["history"] = [_entry(0, "seen"), _entry(1, "not_reached"), _entry(2, "not_reached")]
    for seq in range(3, 9):
        inv = Inventory()
        inv.seed(SAVED, saved)
        saved = dict(inv.report(), carry_seq=seq)
        stool_row = next(d for d in saved["reported"] if d["label"] == "stool")
    assert [e["outcome"] for e in stool_row["history"]] == ["seen", "not_reached", "not_reached",
                                                            "unvisited"]
    assert stool_row["history"][-1]["seq"] == 8
    assert not_reached_cost(stool_row["history"]) == RECALL_SKIP


def test_bug_pass_a_merge_keeps_unknown_over_unvisited():
    """As real data has it: the legacy entry has no mission id, the other part's has."""
    rows = [dict(_row("stool", 0.0, -2.0), history=[_entry(1, "not_reached", mission_id="m1"),
                                                     _entry(2, "unknown")]),
            dict(_row("stool", 0.3, -2.0), history=[_entry(1, "not_reached", mission_id="m1"),
                                                     _entry(2, "unvisited", mission_id="m2")])]
    inv = Inventory()
    inv.seed(SAVED, dict(_report(rows, SAVED), carry_seq=2))
    inv.observe([{"label": "stool", "bearing_deg": 0.0}], _pose(x=0.15), _scan({0: 2.0}))
    lm = inv.landmarks[0]
    assert [e["outcome"] for e in lm.history] == ["not_reached", "unknown"]
    assert lm.recall_cost == 0


def test_review_every_run_of_unvisited_folds_on_read_and_merge():
    saved = _session_one()
    saved["carry_seq"] = 9
    stool_row = next(d for d in saved["reported"] if d["label"] == "stool")
    outs = ["seen", "not_reached", "unvisited", "unvisited", "not_reached", "unvisited",
            "unvisited", "unvisited", "missed"]
    stool_row["history"] = [_entry(i, o) for i, o in enumerate(outs)]
    inv = Inventory()
    inv.seed(SAVED, saved)
    # Nine entries fold to six, so the sighting stays in the window.
    assert [(e["seq"], e["outcome"]) for e in _stool(inv).history] == [
        (0, "seen"), (1, "not_reached"), (3, "unvisited"), (4, "not_reached"), (7, "unvisited"),
        (8, "missed")]


def test_bug_pass_an_identical_entry_with_no_seq_is_kept_once():
    legacy = _entry(None, "unknown", 0.9)
    rows = [dict(_row("stool", 0.0, -2.0), history=[dict(legacy), _entry(1, "seen")]),
            dict(_row("stool", 0.3, -2.0), history=[dict(legacy), _entry(1, "seen")])]
    inv = Inventory()
    inv.seed(SAVED, dict(_report(rows, SAVED), carry_seq=1))
    inv.observe([{"label": "stool", "bearing_deg": 0.0}], _pose(x=0.15), _scan({0: 2.0}))
    assert [(e["seq"], e["outcome"]) for e in inv.landmarks[0].history] == [
        (None, "unknown"), (1, "seen")]


def test_a_merge_of_two_carried_parts_keeps_one_entry_per_mission():
    rows = [dict(_row("stool", 0.0, -2.0), history=[_entry(1, "seen", 0.9), _entry(2, "not_reached")]),
            dict(_row("stool", 0.3, -2.0), history=[_entry(1, "missed", 0.7), _entry(2, "seen")])]
    inv = Inventory()
    inv.seed(SAVED, dict(_report(rows, SAVED), carry_seq=2))
    assert len(inv.landmarks) == 2
    # A sighting between them bridges the two (single linkage).
    inv.observe([{"label": "stool", "bearing_deg": 0.0}], _pose(x=0.15), _scan({0: 2.0}))
    assert len(inv.landmarks) == 1
    lm = inv.landmarks[0]
    assert [(e["seq"], e["outcome"]) for e in lm.history] == [(1, "seen"), (2, "seen")]


# ---------- not reached is not a miss ----------

def test_a_recall_that_does_not_arrive_changes_no_belief_and_counts_as_a_cost():
    inv = Inventory()
    inv.seed(SAVED, dict(_session_one(), carry_seq=0))
    stool = _stool(inv)
    before = stool.belief
    assert inv.not_reached(stool.x + 0.04, stool.y) == 1
    assert inv.not_reached(stool.x + 0.2, stool.y) == 0          # another place
    assert stool.belief == before
    nxt = Inventory()
    nxt.seed(SAVED, dict(inv.report(), mission_id="m1"))
    s2 = _stool(nxt)
    assert s2.belief == pytest.approx(before, abs=1e-3) and s2.belief >= REPORT_BELIEF
    assert s2.recall_cost == RECALL_LATER


def test_the_cost_counts_not_reached_since_the_newest_sighting():
    assert not_reached_cost([]) == 0 and not_reached_cost(None) == 0
    h = [_entry(1, "not_reached"), _entry(2, "seen"), _entry(3, "not_reached"),
         _entry(4, "unvisited"), _entry(5, "missed"), _entry(6, "not_reached")]
    assert not_reached_cost(h) == 2
    assert not_reached_cost(h + [_entry(7, "seen")]) == 0
    assert not_reached_cost([_entry(1, "not_reached"), _entry(None, "unknown"),
                             _entry(2, "not_reached")]) == 1


def test_recall_order_cost_zero_first_one_after_frontiers_two_never():
    runner, _, _ = _runner("washer")
    rows = [_with_history(_row("washer", 1.0, 1.0), [_entry(1, "seen"), _entry(2, "not_reached")]),
            _with_history(_row("washer", 2.0, 2.0), [_entry(2, "seen")]),
            _with_history(_row("washer", 3.0, 3.0), [_entry(1, "seen"), _entry(2, "not_reached"),
                                                     _entry(3, "not_reached")]),
            _with_history(_row("washer", 4.0, 4.0), [_entry(0, "seen"), _entry(3, "unvisited")])]
    runner.inventory.seed("f1", dict(_report(rows), carry_seq=3))
    assert runner._recall_carried() == 2
    assert runner.agent.recall == [(2.0, 2.0), (4.0, 4.0)]
    assert runner.agent._recall_later == [(1.0, 1.0)]
    assert RECALL_SKIP == 2                                    # (3, 3): not recalled
    assert any("not reached last time" in line for line in runner._log)


def test_later_places_share_recall_max():
    runner, _, _ = _runner("washer")
    runner.agent.recall_from([(float(i), 0.0) for i in range(RECALL_MAX - 1)],
                             later=[(9.0, 9.0), (8.0, 8.0)])
    assert len(runner.agent.recall) + len(runner.agent._recall_later) == RECALL_MAX
    assert runner.agent._recall_later == [(9.0, 9.0)]


# ---------- the runner reads explore's goal ends ----------

def _carried_runner():
    runner, grid, nav = _runner("washer")
    runner.inventory.seed("f1", dict(_report([_row("washer", 1.0, 1.0)]), carry_seq=0))
    assert runner._recall_carried() == 1
    return runner


def _feed(runner, *events):
    runner.agent.events.extend(dict(e) for e in events)
    with runner._lock:
        runner._note_not_reached()


@pytest.mark.parametrize("state,counted", [
    ("aborted", True), ("stalled", True), ("rejected", True), ("timeout", True),
    ("succeeded", False), ("canceled", False), ("lost", False)])
def test_only_a_goal_that_did_not_arrive_marks_the_place(state, counted):
    runner = _carried_runner()
    _feed(runner, {"event": "goal_sent", "kind": "recall", "at": [1.0, 1.0]},
          {"event": "goal_ended", "kind": "recall", "state": state})
    lm = runner.inventory.landmarks[0]
    assert lm._not_reached is counted
    assert lm.belief >= REPORT_BELIEF                       # never a score change


def test_events_are_read_once_and_other_kinds_ignored():
    runner = _carried_runner()
    _feed(runner, {"event": "goal_sent", "kind": "frontier", "goal": [1.0, 1.0]},
          {"event": "goal_ended", "kind": "frontier", "state": "aborted"})
    assert not runner.inventory.landmarks[0]._not_reached
    _feed(runner, {"event": "goal_sent", "kind": "recall", "at": [1.0, 1.0]})
    _feed(runner, {"event": "goal_ended", "kind": "recall", "state": "succeeded"})
    _feed(runner)                                         # nothing new: nothing read twice
    assert not runner.inventory.landmarks[0]._not_reached
    # A goal_ended with no recall in flight (sent before the reader started).
    _feed(runner, {"event": "goal_ended", "kind": "recall", "state": "aborted"})
    assert not runner.inventory.landmarks[0]._not_reached


def test_review_a_look_again_goal_is_not_a_carried_place():
    """A 3.192.B look-again goal is a recall too; it goes to this mission's own
    sighting, never a place handed from the chain, and marks nothing -- even
    with a carried landmark's member (this mission's, not its anchor) there."""
    runner = _carried_runner()
    lm = runner.inventory.landmarks[0]
    lm.add(1.3, 1.0, "washer")                            # a point this mission added
    _feed(runner, {"event": "goal_sent", "kind": "recall", "at": [1.3, 1.0]},
          {"event": "goal_ended", "kind": "recall", "state": "aborted"})
    assert not lm._not_reached
    assert runner.inventory.not_reached(1.3, 1.0) == 0    # never by a member it added
    assert runner.inventory.not_reached(1.0, 1.0) == 1    # its anchor


def test_review_released_places_go_ahead_of_a_head_with_no_floor_yet():
    runner, _, _ = _runner("washer")
    # (99, 99) is off the map: kept at the head, never sent.
    runner.agent.recall_from([(99.0, 99.0)], later=[(1.0, 1.0)])
    out = None
    for _ in range(3000):
        if not runner.tick():
            break
        if any(e["event"] == "recall_later" for e in runner.agent.events):
            out = list(runner.agent.recall)
            break
    assert out is not None and out[0] == (1.0, 1.0)


def test_review_nothing_is_marked_once_the_mission_ended():
    """3.55's rule: once ended, the report is saved; a recall end a Stop
    overtook is not counted (a limit recorded in the plan)."""
    runner = _carried_runner()
    step = runner.agent.step

    def overtaken():
        out = step()
        runner.agent.events.extend([{"event": "goal_sent", "kind": "recall", "at": [1.0, 1.0]},
                                    {"event": "goal_ended", "kind": "recall", "state": "aborted"}])
        runner.stop()                             # landed while the step was in flight
        return out
    runner.agent.step = overtaken
    assert runner.tick() is False
    assert not runner.inventory.landmarks[0]._not_reached


class _AbortRecalls:
    """FakeNav's way, except every goal the runner's first recall sends aborts."""

    def __init__(self, nav):
        self.nav, self.first = nav, None

    def __getattr__(self, name):
        return getattr(self.nav, name)

    def set_goal(self, x_m, y_m):
        self.first = self.first or (x_m, y_m)
        return self.nav.set_goal(x_m, y_m)

    def get_goal(self):
        g = self.nav.goal
        if g and g["state"] == "active" and (g["x_m"], g["y_m"]) == self.first:
            g["state"] = "aborted"
            self.nav.robot.pass_time(2.0)
            return {"goal": g, "plan": []}
        return self.nav.get_goal()


def test_through_the_real_loop_an_aborted_recall_is_saved_as_not_reached():
    runner, grid, nav = _runner("washer")
    lx, ly = _far_floor(grid, nav)
    runner.agent.navigator = _AbortRecalls(nav)
    runner.inventory.seed("f1", dict(_report([_row("washer", lx, ly)]), carry_seq=0))
    assert runner._recall_carried() == 1
    for _ in range(200):
        runner.tick()
        if any(e["event"] == "goal_ended" and e["kind"] == "recall" for e in runner.agent.events):
            break
    runner.tick()
    lm = next(lm for lm in runner.inventory.landmarks if lm.carried)
    assert lm._not_reached and lm.belief >= REPORT_BELIEF
    row = next(d for d in runner.inventory_report()["reported"] if d["carried"])
    assert row["history"][-1]["outcome"] == "not_reached"
    assert row["history"][-1]["t"] is not None


def test_a_later_place_waits_for_frontiers_then_is_tried():
    runner, grid, nav = _runner("washer")
    lx, ly = _far_floor(grid, nav)
    runner.agent.recall_from([], later=[(lx, ly)])
    for _ in range(3000):
        if not runner.tick():
            break
        if any(k == "recall" for _, _, k in runner.agent.sent):
            break
    kinds = [k for _, _, k in runner.agent.sent]
    events = runner.agent.events
    assert "recall" in kinds and kinds.index("recall") > 0
    assert set(kinds[:kinds.index("recall")]) <= {"frontier", "view", "small_room", "room"}
    handed = next(i for i, e in enumerate(events) if e["event"] == "recall_later")
    sent = next(i for i, e in enumerate(events)
                if e["event"] == "goal_sent" and e["kind"] == "recall")
    assert handed < sent
    assert not any(e["event"] == "exhausted" for e in events[:sent])
    assert runner.agent._recall_later == []


# ---------- the S3 copy ----------

def test_the_s3_copy_keeps_no_history():
    inv = Inventory()
    inv.seed(SAVED, dict(_session_one(), carry_seq=0))
    inv.observe([{"label": "stool", "bearing_deg": 0.0}], _pose(), _scan({0: 2.0}), step=1)
    rep = inv.report(now=1.0, mission_id="m")
    assert all("history" in d for d in rep["reported"])
    up = _for_s3(rep)
    assert up["reported"] and all("history" not in d for d in up["reported"] + up["candidates"])
