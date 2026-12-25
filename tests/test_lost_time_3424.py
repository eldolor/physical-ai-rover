"""3.424: the rule for a survey's lost time, on made-up logs."""
import importlib.util
import json
import pathlib

PATH = pathlib.Path(__file__).parents[1] / "evaluations/live-surveys-5cm-3424/lost_time.py"
_spec = importlib.util.spec_from_file_location("lost_time_3424", PATH)
L = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(L)


def line(t, **e):
    return f"{t:.3f} INFO explore mission=m explore {json.dumps(e)}"


def end(t, state, seconds, at=(1.0, 1.0)):
    return line(t, event="goal_ended", state=state, seconds=seconds, pose=[*at, 0.0])


def score(brain, failures=()):
    ros = [f"\x1b[33m[planner] [WARN] [{t:.6f}] [planner_server]: GridBased plugin failed to plan"
           for t in failures]
    return L.lost(L.goals(L.brain_events(brain), L.plan_failures(ros), 1700000000.0))


T = 1700000100.0


def test_the_last_refusal_of_the_goal_itself_says_if_it_is_the_lip():
    got = score([line(T - 50, event="veto_stall", source="drop_edge"),      # an earlier goal's
                 line(T, event="veto_stall", source="scan_footprint"), end(T, "stalled", 5.0),
                 line(T + 9, event="veto_stall", source="scan_footprint"),
                 line(T + 10, event="veto_stall", source="drop_edge"), end(T + 10, "stalled", 6.0)])
    assert (got["lip"]["goals"], got["lip"]["seconds"]) == (1, 6.0)
    assert got["other_stalled"]["goals"] == 1
    # A goal with no refusal of its own does not take an earlier goal's.
    got = score([line(T - 50, event="veto_stall", source="drop_edge"), end(T, "stalled", 5.0)])
    assert (got["lip"]["goals"], got["other_stalled"]["goals"]) == (0, 1)


def test_a_timeout_is_no_plan_from_the_second_failure_inside_it():
    brain = [end(T, "timeout", 50.0)]
    assert score(brain, [T - 60, T - 40])["other_timeout"]["goals"] == 1
    got = score(brain, [T - 60, T - 40, T - 20])["no_plan"]
    assert (got["goals"], got["seconds"], got["plan_failures"]) == (1, 50.0, 2)


def test_failures_in_a_goal_that_was_reached_are_not_lost_time():
    got = score([end(T, "succeeded", 50.0)], [T - 40, T - 20])
    assert all(got[k]["goals"] == 0 for k in got)


def test_places_are_half_a_meter_apart():
    brain = []
    for i, x in enumerate((1.0, 1.4, 3.0)):
        brain += [line(T + 10 * i, event="veto_stall", source="drop_edge"),
                  end(T + 10 * i, "stalled", 5.0, (x, 1.0))]
    assert [(p["goals"], p["seconds"]) for p in score(brain)["lip"]["places"]] == [(2, 10.0), (1, 5.0)]


def test_the_escape_after_a_lip_goal():
    lip = lambda t, x: [line(t - 1, event="veto_stall", source="drop_edge"),
                        end(t, "stalled", 5.0, (x, 1.0))]
    back = lambda t, ok: line(t, event="verb", action="REVERSE", executed=ok, waited=False)
    creep = lambda t, ok, waited=False: line(t, event="creep", way="REVERSE", executed=ok, waited=waited)
    sent = lambda t: line(t, event="goal_sent")
    got = L.escapes(L.brain_events(
        [*lip(T, 1.0), back(T + 1, False), creep(T + 2, False, True), creep(T + 3, True), sent(T + 4),
         *lip(T + 20, 1.2), back(T + 21, True), sent(T + 22), creep(T + 23, True),
         *lip(T + 40, 3.0)]), 1700000000.0)
    assert [(g["reverse"], g["creeps"], g["left"]) for g in got] == [
        ("refused", [["REVERSE", "ran"]], False), ("ran", [], True), (None, [], None)]
