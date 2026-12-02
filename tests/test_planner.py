# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.307.B: brain/planner.py -- the deliberation tier's contract, budget,
deadlines and failsafes, its honest mock, and a mission with it installed
(tests/planner_sweep.py). The sweep's numbers are the section file's."""

import json
import math
import threading
import time

import pytest

from brain.memory import MissionMemory
from brain.planner import (CANDIDATE_KEYS, DEFAULT_MODE, FAIL_DEADLINE, FAIL_INVALID,
                           FAIL_RAISED, GOAL_ACHIEVED, GOAL_IMPOSSIBLE, MISSION_START,
                           PAYLOAD_KEYS, POSE_KEYS, SIGHTING_KEYS, STALE, Goal,
                           MockPlannerModel, Planner, PlannerConfig, SimExecutor,
                           ThreadExecutor, build_payload, parse_reply, planner_for)

POSE = {"x_m": 1.0, "y_m": 2.0, "heading_deg": 90.0}


def cand(i, x, y, **kw):
    c = {"id": f"1.{i}", "kind": "frontier", "x_m": x, "y_m": y, "path_m": 1.0,
         "size_m": 1.0, "area_m2": 0.0, "unknown_near": 0.5, "unseen_near": 0.0,
         "failed": 0, "reached": 0, "room_type": None}
    c.update(kw)
    return c


def mem(target="red backpack"):
    return MissionMemory(f"Find a {target}.", target_object=target)


def script(*replies):
    """A model that answers from a list, in order (a reply may be a callable
    of the payload); records every payload."""
    seen = []
    it = iter(replies)

    def model(payload):
        seen.append(payload)
        r = next(it)
        return r(payload) if callable(r) else r
    model.seen = seen
    return model


def pick(i):
    return lambda p: json.dumps({"pick": p["candidates"][i]["id"], "why": "test"})


# ---------- the key, the config, the goal type ----------

def test_the_key_defaults_off_and_refuses_a_cloud_model_until_step_c():
    assert DEFAULT_MODE == "off"
    assert planner_for("off") is None
    assert isinstance(planner_for("mock"), Planner)
    with pytest.raises(ValueError, match="spending"):
        planner_for("cloud")


@pytest.mark.parametrize("bad", [dict(timeout_s=0), dict(timeout_s=math.inf),
                                 dict(max_calls=0), dict(fail_budget=True),
                                 dict(place_m=-1), dict(min_gap_s="20")])
def test_config_refuses_nonsense(bad):
    with pytest.raises(ValueError):
        PlannerConfig(**bad)


def test_a_goal_has_one_verb_and_a_finite_place():
    Goal("search", "1.0", (1.0, 2.0), "", MISSION_START, 0.0)
    with pytest.raises(ValueError, match="verb"):
        Goal("explore", "1.0", (1.0, 2.0), "", MISSION_START, 0.0)
    with pytest.raises(ValueError, match="place"):
        Goal("search", "1.0", (math.nan, 2.0), "", MISSION_START, 0.0)
    with pytest.raises(ValueError, match="trigger"):
        Goal("search", "1.0", (1.0, 2.0), "", "every_step", 0.0)


# ---------- the reply contract ----------

def test_parse_reply_takes_exactly_the_contract():
    assert parse_reply('{"pick": "1.0", "why": "x"}', {"1.0"}) == ("1.0", "x")
    assert parse_reply('{"pick": null, "why": ""}', {"1.0"}) == (None, "")
    for bad in ("go left", '["1.0"]', '{"pick": "1.0"}', '{"pick": "1.0", "why": "x", "z": 1}',
                '{"pick": "9.9", "why": "x"}', '{"pick": 1, "why": "x"}',
                '{"pick": "1.0", "why": 3}', json.dumps({"pick": "1.0", "why": "w" * 201}), None):
        with pytest.raises(ValueError):
            parse_reply(bad, {"1.0"})


# ---------- the payload (criterion 8) ----------

def test_the_payload_carries_only_the_contract_s_keys_as_plain_json():
    m = mem()
    m.record_observation(0, {"room": "kitchen", "pose": {"x_m": 1.23, "y_m": 4.56,
                                                         "heading_deg": 0, "map_id": "a"}},
                         {"important_objects": ["sofa"]})
    p = build_payload(3, m, POSE, [cand(0, 2.0, 2.0, room_type="bedroom")],
                      rooms_entered=["bedroom 1"])
    assert set(p) == PAYLOAD_KEYS
    assert set(p["pose"]) == set(POSE_KEYS)
    assert all(set(s) == SIGHTING_KEYS for s in p["sightings"])
    assert all(set(c) <= CANDIDATE_KEYS for c in p["candidates"])
    assert json.loads(json.dumps(p)) == p
    assert p["sightings"] == [{"object": "sofa", "x_m": 1.2, "y_m": 4.6}]
    assert p["rooms_entered"] == ["bedroom 1"]
    assert p["context"].startswith("MISSION: Find a red backpack.")
    assert "MEMORY: Bedroom 1 searched." in p["context"]
    assert "AVAILABLE TOOLS: 1.0()" in p["context"]


def test_the_frames_rooms_never_reach_the_payload():
    """The simulator's frame["room"] is the TRUE room under the robot (a real
    frame has none): memory's visited/searched rooms and a sighting's room
    must not reach the model; rooms come only from the robot's map."""
    m = mem()
    m.record_observation(0, {"room": "Bathroom", "pose": None}, {"important_objects": ["towel"]})
    m.mark_room_searched("Bathroom")
    m.visited_rooms.add("Secret Pantry")
    text = json.dumps(build_payload(1, m, POSE, [cand(0, 1, 1)]))
    assert "Bathroom" not in text and "Secret Pantry" not in text, text


def test_the_payload_refuses_a_candidate_key_outside_the_contract():
    with pytest.raises(ValueError, match="outside the contract"):
        build_payload(1, mem(), POSE, [cand(0, 1, 1, true_room="kitchen")])


# ---------- the mock: a rule over the payload alone ----------

def test_the_mock_prefers_the_likeliest_room_type_not_yet_entered():
    cands = [cand(0, 1, 1, room_type="bathroom", path_m=0.5),
             cand(1, 3, 3, room_type="bedroom", path_m=4.0),
             cand(2, 5, 5, room_type="kitchen", path_m=1.0)]
    model = MockPlannerModel()
    # The shipped prior ranks bathroom first for a hamper ...
    reply = json.loads(model(build_payload(1, mem("laundry hamper"), POSE, cands)))
    assert reply["pick"] == "1.0", reply
    # ... and once a bathroom was entered (by the map), the next type leads;
    # a bathroom candidate is not dropped (a house may have two) ...
    reply = json.loads(model(build_payload(1, mem("laundry hamper"), POSE, cands,
                                           rooms_entered=["bathroom 1"])))
    assert reply["pick"] != "1.0", reply
    only = [cand(0, 1, 1, room_type="bathroom")]
    reply = json.loads(model(build_payload(1, mem("laundry hamper"), POSE, only,
                                           rooms_entered=["bathroom 1"])))
    assert reply["pick"] == "1.0"
    # ... but an entered type never beats a larger unknown area by type alone.
    mixed = [cand(0, 1, 1, room_type="bathroom", unknown_near=0.1),
             cand(1, 3, 3, room_type=None, unknown_near=0.9)]
    reply = json.loads(model(build_payload(1, mem("laundry hamper"), POSE, mixed,
                                           rooms_entered=["bathroom 1"])))
    assert reply["pick"] == "1.1", reply


def test_the_context_keeps_a_room_goal_judged_by_the_map_only():
    m = MissionMemory("Go to the bedroom.", target_room="bedroom")
    for rooms in ([], ["hallway"]):
        p = build_payload(1, m, POSE, [cand(0, 1, 1)], rooms_entered=rooms)
        assert "Bedroom not reached yet." in p["context"], p["context"]
    # The frames said "bedroom" (the sim's true room): not the map's word.
    m.record_observation(0, {"room": "bedroom"}, {})
    assert m.room_reached
    p = build_payload(1, m, POSE, [cand(0, 1, 1)], rooms_entered=[])
    assert "Bedroom not reached yet." in p["context"] and "Reached" not in p["context"]
    p = build_payload(1, m, POSE, [cand(0, 1, 1)], rooms_entered=["bedroom 2"])
    assert "Reached bedroom." in p["context"]


def test_a_nested_choose_from_a_callback_changes_nothing():
    holder = {}

    def blocked(x, y):
        assert holder["pl"].choose(9.0, mem(), POSE, [cand(0, 9, 9)]) is None
        return False
    pl = planner(script(pick(0)), latency=1.0)
    holder["pl"] = pl
    pl.choose(0.0, mem(), POSE, [cand(0, 0, 0)])
    assert pl.choose(1.0, mem(), POSE, [cand(0, 0, 0)]) == "1.0"
    calls = pl.stats.calls
    assert pl.choose(2.0, mem(), POSE, [], blocked) is None
    assert pl.stats.ended[GOAL_ACHIEVED] == 1 and pl.stats.calls == calls


def test_summary_needs_no_r_rows():
    from tests.planner_sweep import summary
    row = {"house": "h", "target": "t", "outcome": "found", "off_floor_ticks": 0}
    assert summary({"RR": [row]})["missions"] == 1


def test_the_mock_falls_back_to_unknown_floor_for_the_distance_on_an_unlabelled_map():
    cands = [cand(0, 1, 1, unknown_near=0.2, path_m=1.0),
             cand(1, 3, 3, unknown_near=0.9, path_m=2.0),
             cand(2, 5, 5, unknown_near=0.9, path_m=9.0)]
    reply = json.loads(MockPlannerModel()(build_payload(1, mem(), POSE, cands)))
    assert reply["pick"] == "1.1"


def test_the_mock_has_no_opinion_only_without_candidates():
    assert json.loads(MockPlannerModel()(build_payload(1, mem(), POSE, [])))["pick"] is None


def test_the_mock_s_faults():
    p = build_payload(1, mem(), POSE, [cand(0, 1, 1)])
    with pytest.raises(RuntimeError):
        MockPlannerModel("raise")(p)
    with pytest.raises(ValueError):
        parse_reply(MockPlannerModel("garbage")(p), {"1.0"})
    with pytest.raises(ValueError):
        parse_reply(MockPlannerModel("bad_id")(p), {"1.0"})
    with pytest.raises(ValueError):
        MockPlannerModel("hang")


# ---------- the planner: triggers, goals, budget, deadlines ----------

def planner(model, latency=1.0, **cfg):
    return Planner(model, executor=SimExecutor(lambda n: latency), config=PlannerConfig(**cfg))


def test_a_goal_is_set_from_the_answer_and_applied_until_its_region_is_gone():
    pl = planner(script(pick(1)), latency=2.0)
    cands = [cand(0, 0, 0), cand(1, 4, 0)]
    assert pl.choose(0.0, mem(), POSE, cands) is None        # the call goes out; the rule picks
    assert pl.stats.calls == 1 and pl.goal is None
    assert pl.choose(1.0, mem(), POSE, cands) is None        # not answered yet
    assert pl.choose(2.0, mem(), POSE, cands) == "1.1"       # answered: the goal decides
    assert pl.goal.trigger == MISSION_START and pl.goal.place == (4, 0)
    moved = [dict(cand(0, 0, 0), id="2.0"), dict(cand(1, 4.5, 0.5), id="2.1")]
    assert pl.choose(3.0, mem(), POSE, moved) == "2.1"       # the nearest within place_m
    assert pl.choose(4.0, mem(), POSE, [cand(0, 0, 0)]) is None
    assert pl.stats.ended[GOAL_ACHIEVED] == 1 and pl.goal is None


def test_a_goal_whose_place_failed_is_impossible_and_the_next_call_waits_for_the_gap():
    pl = planner(script(pick(1), pick(0)), latency=1.0, min_gap_s=20.0)
    cands = [cand(0, 0, 0), cand(1, 4, 0)]
    pl.choose(0.0, mem(), POSE, cands)
    assert pl.choose(1.0, mem(), POSE, cands) == "1.1"
    assert pl.choose(5.0, mem(), POSE, [cand(0, 0, 0)], blocked=lambda x, y: x == 4) is None
    assert pl.stats.ended[GOAL_IMPOSSIBLE] == 1
    assert pl.stats.calls == 1                               # inside the 20 s gap
    pl.choose(19.9, mem(), POSE, [cand(0, 0, 0)])
    assert pl.stats.calls == 1
    pl.choose(20.0, mem(), POSE, [cand(0, 0, 0)])
    assert pl.stats.calls == 2
    assert pl.stats.log[-1]["trigger"] == GOAL_IMPOSSIBLE


def test_a_goal_older_than_stale_s_is_re_planned():
    pl = planner(script(pick(0), pick(0)), latency=1.0, stale_s=30.0, min_gap_s=5.0)
    cands = [cand(0, 0, 0)]
    pl.choose(0.0, mem(), POSE, cands)
    assert pl.choose(1.0, mem(), POSE, cands) == "1.0"
    assert pl.choose(30.9, mem(), POSE, cands) == "1.0"
    assert pl.choose(31.0, mem(), POSE, cands) is None
    assert pl.stats.ended[STALE] == 1 and pl.stats.calls == 2


def test_no_call_without_candidates_and_never_two_in_flight():
    pl = planner(script(pick(0)), latency=100.0, timeout_s=200.0)
    pl.choose(0.0, mem(), POSE, [])
    assert pl.stats.calls == 0
    pl.choose(1.0, mem(), POSE, [cand(0, 0, 0)])
    assert pl.stats.calls == 1
    for t in (2.0, 50.0, 99.0):
        pl.choose(t, mem(), POSE, [cand(0, 0, 0)])
    assert pl.stats.calls == 1


def test_a_hang_is_a_deadline_failure_and_three_in_a_row_switch_the_planner_off():
    model = script(pick(0), pick(0), pick(0), pick(0))
    pl = planner(model, latency=math.inf, timeout_s=8.0, min_gap_s=20.0)
    c = [cand(0, 0, 0)]
    t = 0.0
    while pl.active and t < 1000:
        assert pl.choose(t, mem(), POSE, c) is None
        t += 1.0
    assert pl.stats.failures[FAIL_DEADLINE] == 3
    assert pl.stats.disabled == "fail_budget" and pl.stats.calls == 3
    assert pl.choose(t + 100, mem(), POSE, c) is None and pl.stats.calls == 3


def test_an_answer_released_after_the_deadline_is_late_even_if_read_later():
    pl = planner(script(pick(0)), latency=9.0, timeout_s=8.0)
    c = [cand(0, 0, 0)]
    pl.choose(0.0, mem(), POSE, c)
    assert pl.choose(30.0, mem(), POSE, c) is None           # first poll after both
    assert pl.stats.failures[FAIL_DEADLINE] == 1 and pl.goal is None


@pytest.mark.parametrize("fault,why", [("raise", FAIL_RAISED), ("garbage", FAIL_INVALID),
                                       ("bad_id", FAIL_INVALID)])
def test_a_failing_model_never_sets_a_goal_and_spends_the_budget(fault, why):
    pl = planner(MockPlannerModel(fault), latency=1.0, min_gap_s=20.0)
    c = [cand(0, 0, 0)]
    for t in range(0, 200):
        assert pl.choose(float(t), mem(), POSE, c) is None
    assert pl.stats.failures[why] == 3 and pl.stats.goals == 0
    assert pl.stats.disabled == "fail_budget"


def test_a_success_resets_the_consecutive_failure_count():
    pl = planner(script("x", "x", pick(0), "x", "x"), latency=1.0, min_gap_s=1.0)
    c = [cand(0, 0, 0)]
    for t in range(0, 6):
        pl.choose(float(t), mem(), POSE, c)
    assert pl.goal is not None and pl.stats.disabled is None


def test_the_call_cap_is_the_cost_cap():
    pl = planner(script(*[pick(0)] * 20), latency=1.0, min_gap_s=1.0, stale_s=1.0,
                 max_calls=4)
    c = [cand(0, 0, 0)]
    for t in range(0, 100):
        pl.choose(float(t), mem(), POSE, c)
    assert pl.stats.calls == 4 and pl.stats.disabled == "max_calls"


def test_an_answer_for_a_place_already_gone_is_stale_not_a_failure():
    pl = planner(script(pick(1)), latency=1.0)
    pl.choose(0.0, mem(), POSE, [cand(0, 0, 0), cand(1, 4, 0)])
    assert pl.choose(1.0, mem(), POSE, [cand(0, 0, 0)]) is None
    assert pl.stats.stale_answers == 1 and pl.goal is None
    assert sum(pl.stats.failures.values()) == 0


def test_no_opinion_leaves_the_rule_and_asks_again_only_once_stale():
    pl = planner(script('{"pick": null, "why": ""}', pick(0)), latency=1.0,
                 min_gap_s=5.0, stale_s=60.0)
    c = [cand(0, 0, 0)]
    pl.choose(0.0, mem(), POSE, c)
    assert pl.choose(1.0, mem(), POSE, c) is None
    assert pl.stats.no_opinion == 1
    pl.choose(30.0, mem(), POSE, c)
    assert pl.stats.calls == 1
    pl.choose(61.0, mem(), POSE, c)
    assert pl.stats.calls == 2


def test_close_discards_an_answer_in_flight():
    pl = planner(script(pick(0)), latency=1.0)
    c = [cand(0, 0, 0)]
    pl.choose(0.0, mem(), POSE, c)
    pl.close()
    assert pl.choose(5.0, mem(), POSE, c) is None
    assert pl.goal is None and pl.stats.goals == 0 and not pl.active


def test_a_failed_first_call_is_retried_only_after_the_gap():
    pl = planner(MockPlannerModel("garbage"), latency=0.2, min_gap_s=20.0)
    c = [cand(0, 0, 0)]
    for t in (0.0, 0.5, 1.0, 2.0, 3.0, 19.9):
        pl.choose(t, mem(), POSE, c)
    assert pl.stats.calls == 1 and pl.stats.disabled is None
    pl.choose(20.0, mem(), POSE, c)
    assert pl.stats.calls == 2


def test_a_deeply_nested_reply_is_invalid_not_a_crash():
    pl = planner(script("[" * 100000), latency=1.0)
    c = [cand(0, 0, 0)]
    pl.choose(0.0, mem(), POSE, c)
    assert pl.choose(1.0, mem(), POSE, c) is None
    assert pl.stats.failures[FAIL_INVALID] == 1


# ---------- a live brain's executor: a hung call holds only its thread ----------

def test_a_hung_thread_call_never_blocks_choose_and_fails_at_its_deadline():
    release = threading.Event()

    def hang(payload):
        release.wait(30)
        return json.dumps({"pick": payload["candidates"][0]["id"], "why": "late"})
    clock = [0.0]
    pl = Planner(hang, executor=ThreadExecutor(), config=PlannerConfig(timeout_s=8.0))
    c = [cand(0, 0, 0)]
    try:
        for t in range(0, 12):
            clock[0] = float(t)
            t0 = time.perf_counter()
            assert pl.choose(clock[0], mem(), POSE, c) is None
            assert time.perf_counter() - t0 < 0.5
        assert pl.stats.failures[FAIL_DEADLINE] == 1
    finally:
        release.set()


def test_a_thread_answer_in_time_sets_the_goal():
    pl = Planner(script(pick(0)), executor=ThreadExecutor())
    c = [cand(0, 0, 0)]
    pl.choose(0.0, mem(), POSE, c)
    deadline = time.monotonic() + 5
    while pl._call is not None and not pl._call.handle.done(0) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert pl.choose(1.0, mem(), POSE, c) == "1.0"


def test_a_thread_answer_that_took_past_the_deadline_is_late_whenever_it_is_read():
    clock = [0.0]

    def slow(payload):
        clock[0] = 40.0                          # the call "took" 40 s by its clock
        return json.dumps({"pick": payload["candidates"][0]["id"], "why": "late"})
    pl = Planner(slow, executor=ThreadExecutor(clock=lambda: clock[0]),
                 config=PlannerConfig(timeout_s=8.0))
    c = [cand(0, 0, 0)]
    pl.choose(0.0, mem(), POSE, c)
    h = pl._call.handle
    deadline = time.monotonic() + 5
    while not h.done(0) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert pl.choose(5.0, mem(), POSE, c) is None    # read "in time" by the mission clock
    assert pl.stats.failures[FAIL_DEADLINE] == 1 and pl.goal is None


def test_close_from_another_thread_waits_for_choose_and_nothing_applies_after():
    pl = planner(script(pick(0)), latency=1.0)
    c = [cand(0, 0, 0)]
    pl.choose(0.0, mem(), POSE, c)
    with pl._lock:                               # a choose() in progress
        t = threading.Thread(target=pl.close, daemon=True)
        t.start()
        time.sleep(0.05)
        assert not pl._closed                    # close waits for it
    t.join(2)
    assert pl._closed and pl.choose(5.0, mem(), POSE, c) is None


def test_a_close_from_inside_choose_does_not_deadlock():
    holder = {}

    def blocked(x, y):
        holder["pl"].close()                     # e.g. a callback that ends the mission
        return False
    pl = planner(script(pick(0)), latency=1.0)
    holder["pl"] = pl
    pl.choose(0.0, mem(), POSE, [cand(0, 0, 0)])
    assert pl.choose(1.0, mem(), POSE, [cand(0, 0, 0)]) == "1.0"
    t = threading.Thread(target=pl.choose, args=(2.0, mem(), POSE, [], blocked), daemon=True)
    t.start()
    t.join(2)
    assert not t.is_alive() and pl._closed


# ---------- a mission with the planner installed (the sweep's harness) ----------

def test_a_mission_with_the_honest_mock_calls_it_and_its_payloads_hold_only_the_contract():
    from tests.planner_sweep import run
    payloads = []
    row = run("procthor:val:0", "red backpack", "P", payloads=payloads)
    assert row["outcome"] != "exception", row
    assert row["planner"]["calls"] >= 1 and row["planner"]["goals"] >= 1
    assert row["off_floor_ticks"] == 0
    assert payloads
    for p in payloads:
        assert set(p) == PAYLOAD_KEYS
        # An unlabelled map (no survey): the robot knows no room by its map,
        # so none reaches the model -- though the frames named the true ones.
        assert p["rooms_entered"] == []
        assert all(c["room_type"] is None for c in p["candidates"])
        assert all(set(c) <= CANDIDATE_KEYS for c in p["candidates"])
        assert json.loads(json.dumps(p)) == p


@pytest.mark.parametrize("arm", ["H", "G"])
def test_a_planner_that_never_answers_well_leaves_the_mission_exactly_as_the_rule(arm):
    from tests.planner_sweep import run
    keys = ("outcome", "ticks", "goals", "metres")
    r = run("procthor:val:0", "red backpack", "R")
    d = run("procthor:val:0", "red backpack", arm)
    assert {k: d[k] for k in keys} == {k: r[k] for k in keys}
    assert d["planner"]["goals"] == 0 and d["planner"]["calls"] <= 3


def test_the_hook_keeps_the_configured_goal_policy_when_the_planner_has_no_goal():
    from tests.planner_sweep import run
    keys = ("outcome", "ticks", "goals", "metres")
    r = run("procthor:val:0", "red backpack", "RR")
    d = run("procthor:val:0", "red backpack", "PR")
    assert d["outcome"] != "exception", d
    # a hanging planner under `rooms` must leave the rooms policy choosing
    from tests import planner_sweep as ps
    real = ps.planner_for_arm
    try:
        ps.planner_for_arm = lambda arm, payloads=None: real("H", payloads)
        h = run("procthor:val:0", "red backpack", "PR")
    finally:
        ps.planner_for_arm = real
    assert {k: h[k] for k in keys} == {k: r[k] for k in keys}
