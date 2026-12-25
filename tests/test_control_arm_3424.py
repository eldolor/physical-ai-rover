# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.424.C's harness, with no stack: what it changes of `survey.py`, and that
the 5 cm arm is not touched by it."""
import json
import sys
from pathlib import Path

import pytest

DIR = Path(__file__).resolve().parents[1] / "evaluations" / "live-surveys-5cm-3424"
START = "0.5 WARNING identity mission=- vision-picar brain server starting -- version=1 git=x executable=p config={}\n"
GOAL = '2.0 INFO explore mission=m explore {{"event": "{}", "kind": "small_room"}}\n'
OFF = ("1.0 WARNING explore mission=m small rooms: off for this body (clearance 0.25 m is not below "
       "the goal clearance 0.1765 m)\n")


@pytest.fixture
def mods(monkeypatch):
    """Fresh modules, so nothing patched here reaches another test."""
    names = ("truth", "survey", "arm_20cm")
    for n in names:
        monkeypatch.delitem(sys.modules, n, raising=False)
    monkeypatch.syspath_prepend(str(DIR))
    import arm_20cm
    import survey
    import truth
    yield survey, truth, arm_20cm
    for n in names:
        sys.modules.pop(n, None)


def test_no_harness_file_hides_a_product_package():
    """`survey.py` puts this folder first on sys.path."""
    root = DIR.parents[1]
    assert not [p.name for p in DIR.glob("*.py") if (root / p.stem).is_dir()]


def test_the_config_differs_from_the_shipped_one_in_the_two_stops_only(mods, tmp_path):
    _, _, arm = mods
    shipped = arm.SHIPPED.read_text()
    text = arm.config_text(shipped)
    changed = [(a, b) for a, b in zip(shipped.splitlines(), text.splitlines()) if a != b]
    assert len(changed) == 2 and all("min_distance_cm: 20.0" in b for _, b in changed)
    path = tmp_path / "c.yaml"
    path.write_text(text)
    assert arm.config_fault(path) is None
    path.write_text(shipped)
    assert "5" in arm.config_fault(path)


def test_the_config_check_asks_the_brains_own_goal_rule(mods, tmp_path, monkeypatch):
    from brain import explore
    _, _, arm = mods
    path = tmp_path / "c.yaml"
    path.write_text(arm.config_text(arm.SHIPPED.read_text()))
    monkeypatch.setattr(explore, "goal_cells", lambda body, res: 5)
    assert "5 cells" in arm.config_fault(path)


def test_a_config_with_other_stops_is_refused(mods):
    survey, _, arm = mods
    with pytest.raises(survey.Refused):
        arm.config_text("safety:\n  min_distance_cm: 5\n")


@pytest.mark.parametrize("said, why", [
    (GOAL.format("goal_sent"), None), (GOAL.format("goal_refused"), None),
    (OFF, "off"), ("", "nothing shows")])
def test_check_8_wants_the_small_room_goal_on(mods, tmp_path, said, why):
    _, _, arm = mods
    log = tmp_path / "b.log"
    log.write_text(START.format(arm.CONFIG) + said)
    got = arm.small_room_fault(*arm.small_rooms(log))
    assert got is None if why is None else why in got


def test_check_8_wants_the_controls_config(mods, tmp_path):
    _, _, arm = mods
    log = tmp_path / "b.log"
    log.write_text(START.format("(default)") + GOAL.format("goal_sent"))
    assert "(default)" in arm.small_room_fault(*arm.small_rooms(log))


def test_it_runs_after_the_five_on_their_build_with_its_own_book(mods, tmp_path, monkeypatch):
    survey, _, arm = mods
    monkeypatch.setattr(arm, "B_ROWS", tmp_path / "b.jsonl")
    monkeypatch.setattr(arm, "OUT", tmp_path / "c.jsonl")
    arm.arm()

    def b_rows(n):
        arm.B_ROWS.write_text("".join(json.dumps(
            {"run": str(k), "status": "begun", "build": "b"}) + "\n" for k in range(n)))
    b_rows(4)
    assert "after the five" in survey.book_blocks([], "b")
    b_rows(5)
    assert survey.book_blocks([], "b") is None and "build" not in (survey.book_blocks([], "b") or "")
    assert "five surveys'" in survey.book_blocks([], "other")
    for k in range(3):
        for status in ("started", "begun", "counted"):
            survey.add_row({"run": f"c{k}", "status": status, "build": "b", "stack_s": 1800})
    rows = survey.read_rows()
    assert all(r["arm"] == "stop20" for r in rows) and len(arm.B_ROWS.read_text().splitlines()) == 5
    assert "3 surveys have counted" in survey.book_blocks(rows, "b")
    assert "cap" in survey.book_blocks(rows[:6] + [{"run": "x", "status": "invalid", "stack_s": 1800}], "b")


def test_loading_it_changes_nothing_until_it_is_armed(mods):
    survey, _, arm = mods
    assert (survey.STOP_CM, survey.SURVEYS, survey.OUT.name) == (5.0, 5, "surveys.jsonl")
    arm.arm()
    assert survey.server_fault({"min_distance_cm": 5.0}, {}, {}, 12.0).endswith("not 20.0")
    for name in ("book_blocks", "set_environment", "add_row", "small_room_fault"):
        assert getattr(survey, name) is getattr(arm, name)
    assert (survey.OUT, survey.CAP_S, survey.SURVEYS) == (arm.OUT, 7200, 3)


def test_the_scorer_judges_no_bar_on_the_arm(mods, monkeypatch, capsys):
    monkeypatch.delitem(sys.modules, "score", raising=False)
    import score
    score.report([{"run": "r", "status": "invalid", "arm": "stop20", "stack_s": 60}])
    out = capsys.readouterr().out
    assert "no bar is judged" in out and "L1" not in out
    sys.modules.pop("score", None)


def test_the_environment_carries_the_override(mods, tmp_path, monkeypatch):
    survey, truth, arm = mods
    monkeypatch.setattr(survey, "RAW", tmp_path)
    monkeypatch.setattr(arm, "CONFIG", tmp_path / "c.yaml")
    monkeypatch.setattr(arm.os, "environ", {"ROBOT_CONFIG_PATH": "/elsewhere", "HOME": "/h"})
    monkeypatch.setattr(arm, "_set_environment", lambda: arm.os.environ.pop("ROBOT_CONFIG_PATH"))
    arm.set_environment()
    assert arm.os.environ["ROBOT_CONFIG_PATH"] == str(tmp_path / "c.yaml")
    assert "brain-state-control" in arm.os.environ["INVENTORY_DIR"]
    assert truth.small_rooms is arm.small_rooms
