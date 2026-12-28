# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.444.C's paired rises in contacts and caps (`evaluations/arrival-3374/rises.py`):
the formula, and that nothing is read before `judge` has given its verdict."""

import importlib.util
import json
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent / "evaluations" / "arrival-3374"
spec = importlib.util.spec_from_file_location("rises3444", HERE / "rises.py")
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)
w = r.wrong
NOW = {"wrong": "h"}


def row(low=0, target=0, capped=False, held=1):
    return {"low_contacts": low, "target_contacts": target, "capped": capped, "held_turns": held,
            "outcome": "exhausted", "path_ticks": 9, "arrived_wrong": 0, "last_arrival_wrong": False}


def test_the_rise_and_its_interval_by_hand():
    # x = 2, 0, 0, 0: mean 0.5, the root of the mean square about it 0.866, over sqrt(4)
    said = r.rise([(1, 3), (0, 0), (5, 5), (2, 2)])
    assert said == {"n": 4, "base": 8, "fix": 10, "more": 1, "fewer": 0, "rise": 0.5,
                    "lower": -0.3487, "upper": 1.3487, "above": False}


def test_it_is_3444bs_own_interval():
    """3.444.B recorded a rise of 0.4, -1.0 to 1.8, with 23 more and 20 fewer."""
    out = r.unused.OUT
    base, fix = (r.unused.rows_in(out / side, r.unused.ARM) for side in ("base", "fix"))
    hundred = json.loads((out / "pick.json").read_text())["first100"]
    said = r.rise([(base[k]["low_contacts"], fix[k]["low_contacts"]) for k in hundred])
    assert (said["n"], said["base"], said["fix"], said["more"], said["fewer"]) == (100, 580, 620, 23, 20)
    assert [round(said[f], 1) for f in ("rise", "lower", "upper")] == [0.4, -1.0, 1.8]


def test_an_interval_wholly_above_0_is_named_and_one_below_is_not():
    units = {str(i): (row(low=0, target=1), row(low=1 + i % 2, target=0, capped=i < 2)) for i in range(40)}
    said = r.rises(units)
    assert said["wholly_above_0"] == ["low_contacts"]
    assert said["target_contacts"]["upper"] < 0
    assert said["capped"]["base"] == 0 and said["capped"]["fix"] == 2 and said["capped"]["lower"] < 0


def test_the_lower_end_is_read_unrounded():
    # one mission of 1 against 0, among many: the interval touches 0 from below
    assert not r.rise([(0, 1)] + [(0, 0)] * 399)["above"]
    # 4 of 400: lower 0.0002 and over 0; 3 of 400: under it
    assert r.rise([(0, 1)] * 4 + [(0, 0)] * 396)["above"]
    assert not r.rise([(0, 1)] * 3 + [(0, 0)] * 397)["above"]


def test_a_pair_errored_twice_on_the_fix_is_left_out_and_listed():
    units = {"a": (row(low=1), row(low=2)), "b": (row(), {"outcome": "exception", "error": "x"})}
    said = r.rises(units)
    assert said["errored_on_the_fix"] == ["b"] and said["low_contacts"]["n"] == 1


def test_no_pair_at_all_is_no_rise():
    assert r.rises({})["wholly_above_0"] == []


@pytest.fixture
def judged(tmp_path, monkeypatch):
    """Two held missions, whole in one container, and a verdict on them."""
    starts = [["h0", 0.5, 1.5, 0], ["h1", 0.5, 1.5, 0]]
    monkeypatch.setattr(w, "harness", lambda: NOW)
    monkeypatch.setattr(w, "listed", lambda out: starts)
    monkeypatch.setattr(w.first_held, "__defaults__", (2,))
    monkeypatch.setattr(w, "judge", lambda out, is_committed: {"L1": "read"})
    store = w.Store(tmp_path, [w.key_of(s) for s in starts])
    for side, low in (("base", 1), ("again", 1), ("fix", 4)):
        for s in starts:
            store.add(("A2", side), {**row(low=low), "key": w.key_of(s), "ran": {
                "container": "one", "commit": w.FIX if side == "fix" else w.BASE, "harness": NOW,
                "phase": "pairs", "try": 1, "at": 1.0}})
    return tmp_path


def test_nothing_is_read_before_the_verdict(judged):
    with pytest.raises(SystemExit, match="no verdict yet"):
        r.main(judged, lambda p: True)
    (judged / "judge.json").write_text(json.dumps({"L1": "read"}))
    with pytest.raises(SystemExit, match="no verdict yet"):
        r.main(judged, lambda p: False)
    (judged / "judge.json").write_text(json.dumps({"L1": "other"}))
    with pytest.raises(SystemExit, match="not what the rows give"):
        r.main(judged, lambda p: True)


def test_judges_own_refusal_stands(judged, monkeypatch):
    (judged / "judge.json").write_text(json.dumps({"L1": "read"}))

    def refuses(out, is_committed):
        raise w.Refused("not every run is in, so nothing is read")
    monkeypatch.setattr(w, "judge", refuses)
    with pytest.raises(SystemExit, match="nothing is read"):
        r.main(judged, lambda p: True)


def test_after_the_verdict_it_reads_the_held_pairs(judged):
    (judged / "judge.json").write_text(json.dumps({"L1": "read"}))
    said = r.main(judged, lambda p: True)
    assert said["low_contacts"]["n"] == 2 and said["low_contacts"]["rise"] == 3.0
    assert said["wholly_above_0"] == ["low_contacts"]


def test_the_section_names_the_formula_and_this_very_file():
    text = (HERE.parents[1] / "docs/plans/ros-alignment/3.444-held-turn-unused.md").read_text()
    assert "1.96 * sqrt(sum((x - mean)^2) / n) / sqrt(n)" in text
    assert f"rises.py`, sha256 `{r.unused.sha(HERE / 'rises.py')}`" in text    # written before any row


def test_the_recorded_rises_are_what_the_rows_give(monkeypatch):
    """The counted runs of 2026-12-28 UTC (simulator, cloud container). Contacts
    with low things rose, and nothing lands on the bars alone (M99)."""
    ran = {"wrong": "d16daddff49237ff", "unused": "5b54941b533043be", "pair": "fa849fb80a3f19ec",
           "diagnose": "5da6c9fc6070c6b2", "list": "9c1b68f4ba47a934"}
    monkeypatch.setattr(w, "harness", lambda: ran)
    said = r.main(is_committed=lambda path: True)
    assert said == json.loads((w.OUT / "rises.json").read_text())
    assert said["wholly_above_0"] == ["low_contacts"] and said["errored_on_the_fix"] == []
    low, target, capped = said["low_contacts"], said["target_contacts"], said["capped"]
    assert (low["base"], low["fix"], low["rise"], low["lower"], low["upper"]) == (2244, 3058, 2.035, 1.15, 2.92)
    assert (target["base"], target["fix"], target["lower"], target["upper"]) == (594, 656, -0.1654, 0.4754)
    assert (capped["base"], capped["fix"], capped["upper"]) == (18, 0, -0.0247)
