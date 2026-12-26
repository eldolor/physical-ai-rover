"""3.424: the rule for turns held back at a goal, on made-up logs."""
import json
import sys
from pathlib import Path

import pytest

DIR = Path(__file__).parents[1] / "evaluations/live-surveys-5cm-3424"
T = 1700000100.0


@pytest.fixture
def mod(monkeypatch):
    names = ("truth", "lost_time", "turns_at_goal")
    for n in names:
        monkeypatch.delitem(sys.modules, n, raising=False)
    monkeypatch.syspath_prepend(str(DIR))
    import turns_at_goal
    yield turns_at_goal
    for n in names:
        sys.modules.pop(n, None)


def rec(t, detail="turn left clamped: a corner would come within 1.1cm < 1.3cm (scan_footprint)",
        halted=True, driver="ros"):
    return json.dumps({"wall": t, "driver": driver, "detail": detail, "halted": halted})


def test_a_stretch_is_refused_only_when_every_command_stopped_the_wheels(mod):
    got = mod.stretches(mod.held_back(
        [rec(T), rec(T + 0.05), rec(T + 2), rec(T + 2.05, halted=False),
         rec(T + 2.1, "turn right clamped: scan_unusable")]))
    assert [(s["side"], s["n"], s["halted"]) for s in got] == [
        ("turn left", 2, True), ("turn left", 2, False), ("turn right", 1, True)]


def test_only_held_back_turns_of_the_wheel_commands_are_read(mod):
    lines = [rec(T, "forward clamped: 10.0cm <= 12cm (drop_edge)"),
             rec(T, "Blocked LEFT: stopped after 0.0deg through ROS", driver="brain"),
             rec(T, driver="brain"), rec(T, driver="twin-dpad"),
             rec(T, "forward clamped: 3cm <= 5cm (scan_footprint); turn left clamped: a corner"),
             rec(T + 1, "pivot clamped (drop_edge)")]
    assert [r[1] for r in mod.held_back(lines)] == ["turn left", "pivot"]


def verb(executed, detail, angle=90, **kw):
    return (T, {"event": "verb", "action": "LEFT", "angle": angle, "executed": executed,
                "waited": False, "detail": detail, **kw})


@pytest.mark.parametrize("event, kind", [
    (verb(False, "Blocked LEFT: stopped after 0.0deg through ROS"), "refused"),
    (verb(False, "Blocked LEFT: stopped after 30.5deg through ROS"), "cut short"),
    (verb(True, "{'action': 'turn_left', 'turned_deg': -67.91}"), "cut short"),
    (verb(True, "{'action': 'turn_left', 'turned_deg': -89.63}"), None),
    (verb(True, "{'action': 'turn_left'}"), "unknown"),
    (verb(False, "waiting", waited=True), None)])
def test_a_verb_is_refused_or_cut_short_by_what_it_turned(mod, event, kind):
    assert [k for _, k in mod.verbs([event])] == ([] if kind is None else [kind])


def test_the_goal_in_force_an_earlier_one_or_neither(mod):
    cell = 0.3
    steps = [(T + k, x / cell, 1.0 / cell, 0.0, 0) for k, x in enumerate((1.0, 1.0, 1.0, 5.0))]
    events = [(T, {"event": "goal_sent", "goal": [1.1, 1.0]}), (T + 2, {"event": "goal_sent", "goal": [9.0, 1.0]})]
    track = mod.Track(steps, events)
    assert [track.where(T + k) for k in (0, 1, 2, 3)] == ["at goal", "at goal", "earlier goal", "elsewhere"]
    assert track.where(T - 1) == "elsewhere"          # no goal sent yet


def test_seconds_and_places(mod):
    got = mod.summed([("at goal", (1.0, 1.0), "refused", 3.0), ("at goal", (1.2, 1.0), "refused", 1.0),
                      ("elsewhere", (1.0, 1.0), "clamped", 2.0)], ("refused", "clamped"))
    assert got["at goal"]["refused"] == {"n": 2, "seconds": 4.0}
    assert got["at goal"]["places"] == [{"at": [1.0, 1.0], "refused": {"n": 2, "seconds": 4.0}}]
    assert got["elsewhere"]["clamped"]["n"] == 1


def test_a_whole_survey_from_its_files(mod, monkeypatch, tmp_path):
    """The stretch is judged where it began, and one record alone lasts a period."""
    import truth
    cell = 0.3
    home = tmp_path / "missions" / "m1-survey"
    home.mkdir(parents=True)
    (tmp_path / "raw").mkdir()
    monkeypatch.setattr(mod, "RAW", tmp_path)
    monkeypatch.setitem(mod.STATE, "stop5", tmp_path)
    monkeypatch.setattr(truth, "read_steps", lambda p: [
        (T, 1.0 / cell, 1.0 / cell, 0.0, 0), (T + 10.1, 5.0 / cell, 1.0 / cell, 0.0, 0)])
    say = lambda t, **e: f"{t:.3f} INFO explore mission=m1-survey explore {json.dumps(e)}"
    (tmp_path / "raw" / "explore_brain.log").write_text("\n".join([
        f"{T:.3f} INFO mission_runner mission=m1-survey mission started: Survey the house.",
        say(T + 1, event="goal_sent", kind="view", goal=[1.1, 1.0]),
        say(T + 5, **verb(False, "Blocked LEFT: stopped after 0.0deg")[1])]))
    (home / "meta.json").write_text('{"target_object": null}')
    (home / "robot.jsonl").write_text("\n".join(
        [rec(T + 5)] + [rec(T + 10 + k * 0.11, halted=k != 3) for k in range(5)]))
    got = mod.survey({"run": "r", "raw": "raw"})
    here = got["wheel_stretches"]["at goal"]
    assert here["refused"] == {"n": 1, "seconds": 0.1}
    assert here["clamped"] == {"n": 1, "seconds": 0.5}
    assert here["places"][0]["at"] == [1.0, 1.0] and got["wheel_stretches"]["elsewhere"]["clamped"]["n"] == 0
    assert got["turn_verbs"]["at goal"]["refused"]["n"] == 1
    assert (got["target"], got["approach_goals"], got["arm"]) == (None, 0, "stop5")
