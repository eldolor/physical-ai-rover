# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.374.E, E9: the wait as `wait.py` has it, against E3's words, its scoring, and
the plan's numbers from the stored rows. A hand-built agent; runs no find."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent.parent / "evaluations" / "arrival-3374"
spec = importlib.util.spec_from_file_location("wait_3374", HERE / "wait.py")
wait = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wait)


class Agent:
    """At (0, 0) facing north, the target 0.5 m ahead (y grows south)."""

    def __init__(self):
        self._last_seen, self._goal, self._ticks, self._sighting_memo = (0.0, -0.5), None, 0, None
        self._floor_sighted, self._scene, self.pan, self.lidar = [(0.0, -0.5, 0.0)], {}, 0.0, None
        self.at, self.heading, self.open = (0.0, 0.0), 0.0, True
        self.retry = SimpleNamespace(dropped=lambda x, y: False, available=lambda *a, **kw: self.open)

    def _pose(self):
        return {"usable": True, "x_m": self.at[0], "y_m": self.at[1], "heading_deg": self.heading}

    def _pan(self):
        return self.pan

    def _lidar_range(self, bearing):
        return self.lidar


def test_the_plans_numbers():
    got = wait.score(wait.trace.read(HERE / "wait-e9.jsonl"))
    rows = ("all", "first", "second", "second_target_held", "second_target_not_held")
    assert [[got[r][f] for f in ("finds", "off", "on", "gained", "lost")] for r in rows] == [
        [480, 97, 147, 69, 19], [360, 64, 109, 57, 12], [120, 33, 38, 12, 7], [57, 25, 26, 6, 5], [63, 8, 12, 6, 2]]
    assert got["wrong_found"] == {"off": 0, "on": 1}
    assert got["blocked_turns"] == {"off": {"finds": 142, "turns": 43068}, "on": {"finds": 121, "turns": 38516}}
    assert (got["no_wait"], got["no_wait_but_not_as_stored"], got["left_out"], got["void"]) == (231, [], [], False)
    assert got["off_first_finds_again"] == [120, 120]
    assert (got["waits"]["finds_with_one"], got["waits"]["waits"]) == (249, 1200)
    assert got["net_gain"] == 50 and got["F_stays_planned"] is False


def tick(w, agent, now, seen=False, given_up=False):
    """One choice: a sighting, or the place where explore would forget."""
    agent._ticks += 1
    agent._sighting_memo = (agent._ticks, None, None, (0.0, -0.5) if seen else None)
    held = False if seen else w.holds(agent, now)
    w.chosen(agent, now, given_up)
    return held


def test_it_waits_three_seconds_from_the_first_dropped_tick():
    w, a = wait.Wait(True), Agent()
    assert [tick(w, a, t) for t in (10.0, 11.0, 12.9, 13.0)] == [True, True, True, False]
    assert (w.waits, dict(w.ends), w.waited_s) == (1, {"ran out": 1}, 3.0)


def test_a_sighting_ends_the_wait_and_the_next_one_is_new():
    w, a = wait.Wait(True), Agent()
    assert [tick(w, a, 0.0), tick(w, a, 2.0, seen=True), tick(w, a, 2.5), tick(w, a, 5.0)] == [True, False, True, True]
    assert w.waits == 2 and dict(w.ends) == {"seen": 1}


def test_no_wait_starts_after_20_s_at_one_place():
    w, a = wait.Wait(True), Agent()
    for t in range(0, 20, 2):
        assert tick(w, a, float(t)) and not tick(w, a, t + 1.0, seen=True)
    assert not tick(w, a, 20.0) and w.capped == 1


@pytest.mark.parametrize("clear", ["goal", "given up", "left"])
def test_what_clears_the_20_s(clear):
    w, a = wait.Wait(True), Agent()
    assert tick(w, a, 0.0)
    if clear == "goal":
        a._goal = {"kind": "frontier"}
    if clear == "left":
        a.at = (0.0, 0.3)
    tick(w, a, 1.0, seen=True, given_up=clear == "given up")
    a._goal, a.at = None, (0.0, 0.0)
    assert tick(w, a, 25.0)


@pytest.mark.parametrize("change", [
    {"heading": 31.0}, {"heading": -31.0}, {"pan": 15.0}, {"at": (0.0, 0.3)}, {"_last_seen": None}, {"open": False},
    {"_goal": {"kind": "view"}}, {"_floor_sighted": [], "lidar": 0.81}])
def test_no_wait(change):
    w, a = wait.Wait(True), Agent()
    for k, v in change.items():
        setattr(a, k, v)
    assert not tick(w, a, 0.0) and w.waits == 0


@pytest.mark.parametrize("change", [
    {"heading": 29.0}, {"lidar": 3.0}, {"_floor_sighted": [], "lidar": 0.79}, {"_floor_sighted": [], "lidar": None}])
def test_still_a_wait(change):
    w, a = wait.Wait(True), Agent()
    for k, v in change.items():
        setattr(a, k, v)
    assert tick(w, a, 0.0)


def test_off_does_nothing():
    w, a = wait.Wait(False), Agent()
    assert not tick(w, a, 0.0) and w.waits == 0 and w.place is None


def pair(k, off, on, find="first", **kw):
    old = {"outcome": "found" if off else "exhausted", "wrong_found": False, "turning_contacts": 0,
           "carried_target": k % 2}
    return {**old, "seed": 4620, "house": "h", "k": k, "find": find, "outcome": "found" if on else "exhausted",
            "on": True, "waits": 1, "waited_s": 1.0, "no_range": 0, "capped": 0, "ends": {}, "same": off == on,
            "off": old, **kw}


def again(k, same=True):
    return {**pair(k, False, False), "on": False, "same": same}


def sample(gained, lost=0, **kw):
    """360 first and 120 second pairs; the first `gained` and the next `lost` change."""
    rows = [pair(k, gained <= k < gained + lost, k < gained) for k in range(360)]
    return rows + [pair(k, False, False, "second") for k in range(120)] + [again(k) for k in range(120)]


@pytest.mark.parametrize("gained, lost, stays", [(24, 0, True), (23, 0, False), (40, 16, True), (40, 17, False)])
def test_the_rule_is_net_and_at_least_24(gained, lost, stays):
    got = wait.score(sample(gained, lost))
    assert (got["all"]["gained"], got["all"]["lost"]) == (gained, lost)
    assert got["F_stays_planned"] is stays and not got["void"]


def test_one_wrong_found_stops_f():
    rows = sample(60)
    rows[0]["wrong_found"] = True
    assert wait.score(rows)["F_stays_planned"] is False


def test_a_pair_whose_first_find_did_not_repeat_is_left_out():
    rows = sample(30)
    rows[-1] = again(119, same=False)
    got = wait.score(rows)
    assert got["left_out"] == [[4620, "h", 119, "second"]] and got["all"]["finds"] == 479


def test_over_five_finds_that_changed_with_no_wait_void_it():
    rows = sample(30)
    for r in rows[40:46]:
        r.update(waits=0, same=False)
    got = wait.score(rows)
    assert len(got["no_wait_but_not_as_stored"]) == 6 and got["void"] and got["F_stays_planned"] is None
    rows[40]["waits"] = 1
    assert not wait.score(rows)["void"]


def test_off_finds_that_did_not_repeat_count_toward_the_five():
    rows = sample(30)
    rows[-6:] = [again(k, same=False) for k in range(114, 120)]
    got = wait.score(rows)
    assert len(got["left_out"]) == 6 and got["void"]


def test_the_checks_rows_do_not_change_the_score():
    rows = sample(30)
    assert wait.score(rows + [{**again(0), "find": "second"}]) == wait.score(rows)


def test_the_check_never_writes_over_a_file(tmp_path, monkeypatch):
    monkeypatch.setattr(wait, "_stored", lambda tree, rows: {})
    out = tmp_path / "rows.jsonl"
    out.write_text("kept")
    with pytest.raises(SystemExit):
        wait.check(out, "tree", [])
    assert out.read_text() == "kept"


def test_the_sign_test():
    assert wait.sign_test(0, 0) == 1.0 and wait.sign_test(5, 5) == 1.0
    assert wait.sign_test(6, 0) == pytest.approx(2 / 64) and wait.sign_test(1, 5) == pytest.approx(14 / 64)
