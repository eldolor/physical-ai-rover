"""3.428's bar 4: the third arm of 3.424's harness, with no stack."""
import datetime
import json
import sys
from pathlib import Path

import pytest

DIR = Path(__file__).resolve().parents[1] / "evaluations" / "live-surveys-5cm-3424"
GOAL = '2.0 INFO explore mission=m explore {{"event": "{}", "kind": "small_room"}}\n'
OFF = "1.0 WARNING explore mission=m small rooms: off on this map (0.25 m is no fewer 0.05 m cells\n"


@pytest.fixture
def mods(monkeypatch):
    names = ("truth", "survey", "arm_3428")
    for n in names:
        monkeypatch.delitem(sys.modules, n, raising=False)
    monkeypatch.syspath_prepend(str(DIR))
    import arm_3428
    import survey
    yield survey, arm_3428
    for n in names:
        sys.modules.pop(n, None)


def test_the_build_is_3428s_as_shipped(mods, monkeypatch):
    _, arm = mods
    assert arm.build_fault() is None
    monkeypatch.setattr(arm, "MAP_RES_M", 0.30)
    assert "wants 2 cells, not 7" in arm.build_fault()


@pytest.mark.parametrize("text, why", [
    (GOAL.format("goal_sent"), None), (GOAL.format("goal_refused"), None), (OFF, "is off"),
    (GOAL.format("goal_sent") + OFF, "is off"), ("", "nothing shows"),
    ('2.0 INFO explore mission=m explore {"event": "goal_sent", "kind": "frontier"}\n', "nothing shows")])
def test_check_8_wants_the_small_room_goal_on(mods, tmp_path, text, why):
    _, arm = mods
    (tmp_path / "b.log").write_text(text)
    got = arm.small_room_fault(*arm.small_rooms(tmp_path / "b.log"))
    assert got is None if why is None else why in got


def test_the_state_is_empty_before_the_first_and_only_then(mods, tmp_path):
    _, arm = mods
    done, state = [{"status": "counted"}], tmp_path / "s"
    assert arm.state_fault([], state) is None
    assert "is empty" in arm.state_fault(done, state)
    (state / "inventory").mkdir(parents=True)
    assert arm.state_fault([], state) is None
    (state / "inventory" / "a.json").write_text("{}")
    assert "not empty" in arm.state_fault([], state) and arm.state_fault(done, state) is None


def test_armed_it_keeps_its_own_book_and_checks(mods, tmp_path, monkeypatch):
    S, arm = mods
    monkeypatch.setattr(arm, "OUT", tmp_path / "a.jsonl")
    assert S.OUT.name == "surveys.jsonl"
    arm.arm()
    build = {"trees": arm.TREES, "image": "i"}
    assert S.book_blocks([], build) is None
    assert "not 3.428's build" in S.book_blocks([], {"trees": {**arm.TREES, "brain": "x"}, "image": "i"})
    for k in range(5):
        for status in ("started", "begun", "counted"):
            S.add_row({"run": str(k), "status": status, "build": build, "stack_s": 1800})
    rows = S.read_rows()
    assert all(r["arm"] == "goal3428" for r in rows)
    assert "5 surveys have counted" in S.book_blocks(rows, build)
    assert S.server_fault({"min_distance_cm": 20.0}, {}, {}, 12.0).endswith("not 5.0")
    at = lambda *t: datetime.datetime(2026, 12, 25, *t, tzinfo=S.CENTRAL)
    line = "2026-12-25 03:00 PASS"
    assert S.nightly_blocks(at(21, 44), line) is None and "9:45 PM" in S.nightly_blocks(at(21, 45), line)
    assert S.nightly_blocks(at(0, 30), line) is not None
    assert json.loads(arm.OUT.read_text().splitlines()[0])["status"] == "started"


def test_the_environment_carries_its_own_state_and_no_override(mods, tmp_path, monkeypatch):
    S, arm = mods
    monkeypatch.setattr(S, "RAW", tmp_path)
    monkeypatch.setattr(S, "OUT", tmp_path / "none.jsonl")
    monkeypatch.setattr(arm.os, "environ", {"ROBOT_CONFIG_PATH": "/elsewhere", "HOME": "/h"})
    monkeypatch.setattr(sys, "path", list(sys.path))
    arm.set_environment()
    env = arm.os.environ
    assert "ROBOT_CONFIG_PATH" not in env
    for k in ("INVENTORY_DIR", "SCHEDULE_DIR", "MISSION_RECORD_DIR", "INTERVENTION_DIR", "EXPLORE_CHOICE_DIR"):
        assert "/brain-state-3428/" in env[k]
    import truth
    assert truth.small_rooms is arm.small_rooms
