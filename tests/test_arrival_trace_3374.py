# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.374.E, E8: the trace's stored rows give the numbers the plan quotes, and its
table takes the first row that fits. Reads the rows; runs no find."""
import importlib.util
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent / "evaluations" / "arrival-3374"
spec = importlib.util.spec_from_file_location("trace_3374", HERE / "trace.py")
trace = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trace)


def stand(**kw):
    return {"why": "goal", "dropped_run": 2, "detected": 4, "panned": 0, "in_range": 4, "centred": 4,
            "verbs": 4, "held": 0, **kw}


def row(*stands, end="exhausted"):
    return {"end_reason": end, "stands": list(stands)}


def test_the_plans_numbers():
    got = trace.score(trace.read(HERE / "trace-e8.jsonl"))
    assert (got["near"], got["same_path"], got["same_outcome"], got["void"]) == (156, 156, 156, False)
    assert list(got["causes"].values()) == [5, 94, 13, 23, 5, 16]
    assert list(got["occurred_in"].values()) == [0, 128, 36, 71, 19, 3]
    assert got["F_stops"] is False and got["no_stand"] == 16
    assert got["sent_off_stands"] == {
        "all": 333, "with_a_streak": 76, "one_or_two_detections": 211,
        "the_cause_under_it": {"range": 217, "off center": 76, "turn or step held": 27, "sent off": 13}}
    assert got["causes_if_sent_off_came_last"]["sent off"] == 1
    assert got["causes_if_sent_off_came_last"]["range"] == 99
    assert (got["came_back"]["stood_again"], got["came_back"]["finds_sent_off"]) == (98, 128)


@pytest.mark.parametrize("want, kw", [
    (trace.VISION, {"why": "vision", "held": 4}),
    (trace.SENT, {"held": 4, "in_range": 0}),
    (trace.OTHER, {"dropped_run": 3}),
    (trace.OTHER, {"dropped_run": 0}),
    (trace.HELD, {"why": "gave up"}),
    (trace.HELD, {"why": "find ended", "verbs": 3, "held": 1, "in_range": 0}),
    (trace.RANGE, {"why": "find ended", "in_range": 1, "centred": 0}),
    (trace.OFF, {"why": "find ended", "in_range": 2, "centred": 1}),
    (trace.OTHER, {"why": "find ended", "in_range": 1, "centred": 1, "panned": 2}),
])
def test_a_stand_takes_the_first_row_that_fits(want, kw):
    assert trace.cause(stand(**kw)) == want


def test_a_tie_goes_against_sent_off():
    held = stand(why="gave up")
    assert trace.find_cause(row(stand(), held)) == trace.HELD
    assert trace.find_cause(row(stand(), stand(), held)) == trace.SENT
    assert trace.find_cause(row()) == trace.OTHER
    assert trace.find_cause(row(stand(), end="vision unavailable: 3 running")) == trace.VISION


def test_a_place_given_up_opens_no_stand_until_it_is_read_again():
    rec = trace.Recorder()
    seen, det = (1.0, 1.0), {"status": "detected", "bearing_deg": 0.0}
    arr = {"range_m": 0.3, "reason": "", "streak": 1}
    rec.tick(0.0, seen, seen, None, arr, det, False, None)
    rec.verb("LEFT", ("LEFT", False, ""), 0.0, 0.0)
    rec.tick(0.3, seen, None, None, arr, det, False, "gave up")
    rec.tick(0.6, seen, None, None, arr, det, False, None)
    assert rec.now is None and [(s["why"], s["held"], s["verbs"]) for s in rec.stands] == [("gave up", 1, 1)]
    rec.tick(0.9, seen, seen, None, arr, det, False, None)
    assert rec.now is not None
