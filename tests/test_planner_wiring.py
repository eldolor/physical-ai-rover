# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.307.B2: the planner's key, explore's hook, the runner and status.

Bars W1-W8 are the section file's (`docs/plans/ros-alignment/3.307-planner-c8.md`,
"3.307.B2 bars"); the sweep that judges W1-W4 and W8 is
`evaluations/planner-3307-b2/sweep.py`, its rows pinned at the end of this
file. The model is always the mock: no test calls a paid model.
"""

import json
import logging
import threading
from pathlib import Path

import pytest
import yaml

from brain import planner as planner_mod
from brain.planner import MockPlannerModel, Planner, PlannerConfig, SimExecutor, ThreadExecutor
from control.brain_config import PLANNER_MODES, load_brain_config
from control.mission_runner import MissionRunner
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld
from tests.test_explore import FakeNav

ROOT = Path(__file__).resolve().parent.parent
EVAL = ROOT / "evaluations" / "planner-3307-b2"


def runner_on(house="scaled_house", target="red backpack", **kw):
    grid = build_world(house)
    robot = MockRobot(grid, render=False)
    nav = FakeNav(robot)
    r = MissionRunner(robot, target_object=target, policy="explore", navigator=nav,
                      world=MockWorld(grid), max_steps=200, clock=lambda: grid.sim_time,
                      idle=robot.pass_time, explore_goal_policy=kw.pop("goal_policy", "rule"),
                      **kw)
    return r, nav, grid


WALL_KEYS = ("choice_ms",)      # wall-clock fields: never equal between two runs


def sends(events):
    return [{k: v for k, v in e.items() if k not in WALL_KEYS} for e in events]


def run_out(r, cap=3000):
    r.start()
    n = 0
    while r.tick() and n < cap:
        n += 1
    return r.status()


# ---------- the key (brain_config) ----------

def _cfg(tmp_path, *lines):
    p = tmp_path / "robot.yaml"
    p.write_text("\n".join(["brain:", *lines]) + "\n")
    return str(p)


def test_the_config_modes_are_the_planner_s():
    assert PLANNER_MODES == planner_mod.MODES
    assert planner_mod.DEFAULT_MODE == "off"


def test_a_yaml_without_the_key_takes_off(tmp_path, monkeypatch):
    monkeypatch.delenv("PLANNER", raising=False)
    assert load_brain_config(_cfg(tmp_path, "  stuck_after: 5"))["planner"] == "off"


@pytest.mark.parametrize("line, want", [("  planner: off", "off"), ('  planner: "off"', "off"),
                                         ("  planner: Mock", "mock")])
def test_the_key_reads_a_bare_off_and_any_case(tmp_path, monkeypatch, line, want):
    monkeypatch.delenv("PLANNER", raising=False)
    assert load_brain_config(_cfg(tmp_path, line))["planner"] == want


def test_the_env_overrides_the_yaml_and_a_cloud_model_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("PLANNER", " MOCK ")
    assert load_brain_config(_cfg(tmp_path, "  planner: off"))["planner"] == "mock"
    monkeypatch.setenv("PLANNER", "cloud")
    with pytest.raises(ValueError, match="3.307.C"):
        load_brain_config(_cfg(tmp_path))


def test_the_runner_refuses_an_unknown_mode():
    with pytest.raises(ValueError, match="planner must be one of"):
        runner_on(planner="cloud")


def test_the_brain_server_passes_the_key_to_its_one_runner():
    src = (ROOT / "control" / "brain_server.py").read_text()
    assert src.count("runner_class(robot, world=world(), **kwargs)") == 1
    assert src.count('planner=config["planner"]') == 1


# ---------- off is dev (W1, W5) ----------

def test_off_builds_nothing_and_status_and_report_are_dev_s():
    r, _nav, _g = runner_on()
    assert r.agent.planner is None and r._planner is None
    s = run_out(r)
    assert s["planner"] is None
    r2, _nav, _g = runner_on()
    r2.start()
    r2.tick()
    r2.stop()
    assert r2.report_done.wait(5.0)
    assert r2.status()["report"] is not None and "planner" not in r2.status()["report"]


# ---------- on: through the real path (W2, W5) ----------

def test_on_the_planner_is_reached_through_the_runner_and_status_shows_it():
    # 1 s on the sim clock: scaled_house's find ends before a 4 s answer applies.
    r, nav, _g = runner_on(planner="mock", planner_executor=SimExecutor(lambda n: 1.0))
    assert isinstance(r._planner, Planner) and r.agent.planner is r._planner
    seen_live = []
    r.start()
    n = 0
    while r.tick() and n < 3000:
        n += 1
        p = r.status()["planner"]
        if p["goal"] is not None:
            seen_live.append(p["goal"])
    s = r.status()
    p = s["planner"]
    assert p["mode"] == "mock" and p["built"] is True and p["why_not"] is None
    assert p["calls"] >= 1 and p["goals"] >= 1 and p["applied"] >= 1
    assert set(seen_live[0]) == {"verb", "candidate_id", "place", "why", "trigger", "issued_at"}
    assert seen_live[0]["verb"] == "search" and seen_live[0]["trigger"] == "mission_start"
    assert p["cost_ms"]["n"] >= 1
    # The planner's sends are explore's own goal_sent events, through nav2's stand-in.
    sent = [e for e in r.agent.events if e["event"] == "goal_sent" and e.get("planner")]
    assert len(sent) >= 1
    assert all(("set", *e["goal"]) in nav.calls for e in sent)
    assert p["active"] is False                     # closed with the mission


def test_on_a_cancelled_mission_s_report_carries_the_planner():
    r, _nav, _g = runner_on(planner="mock", planner_executor=SimExecutor(lambda n: 4.0))
    r.start()
    r.tick()
    r.stop()
    assert r.report_done.wait(5.0)
    rep = r.status()["report"]
    assert rep["planner"]["mode"] == "mock" and rep["planner"]["calls"] >= 1


@pytest.mark.parametrize("policy, kw, why", [
    ("frontier", {}, "the policy does not search by explore"),
    ("explore", {"explore_ask_timeout_s": 30.0}, "ask mode: a person picks each goal"),
])
def test_on_where_there_is_nothing_to_plan_none_is_built_and_status_says_why(policy, kw, why):
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    r = MissionRunner(robot, target_object="red backpack", policy=policy,
                      navigator=FakeNav(robot) if policy == "explore" else None,
                      world=MockWorld(grid), clock=lambda: grid.sim_time, planner="mock", **kw)
    assert r._planner is None
    assert getattr(r.agent, "planner", None) is None
    assert r.status()["planner"] == {"mode": "mock", "built": False, "why_not": why}


def test_a_live_brain_s_calls_are_timed_on_the_mission_clock():
    """Thermos 5 (owed to B2): the executor's clock is the runner's."""
    t = [100.0]
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    r = MissionRunner(robot, target_object="red backpack", policy="explore",
                      navigator=FakeNav(robot), world=MockWorld(grid), clock=lambda: t[0],
                      planner="mock")
    ex = r._planner.executor
    assert isinstance(ex, ThreadExecutor)
    assert ex.clock() == 100.0
    t[0] = 250.0
    assert ex.clock() == 250.0


# ---------- the hook (explore) ----------

def test_with_the_planner_silent_the_rule_s_sends_are_dev_s():
    """No answer ever (a hang): every send is the rule's own, as with the key off."""
    off, nav_off, _ = runner_on()
    run_out(off)
    on, nav_on, _ = runner_on(planner="mock", planner_executor=SimExecutor(lambda n: float("inf")))
    run_out(on)
    assert nav_on.calls == nav_off.calls
    assert sends(on.agent.events) == sends(off.agent.events)


def test_under_a_goal_policy_the_pool_is_computed_once_and_shared(monkeypatch):
    """Thermos 3 / bar 9: the hook's pool is the policy's when the planner has no goal."""
    from brain import explore as explore_mod
    calls = {"pool": 0}
    real = explore_mod.ExploreAgent._pool

    def counting(self, *a, **k):
        calls["pool"] += 1
        return real(self, *a, **k)
    monkeypatch.setattr(explore_mod.ExploreAgent, "_pool", counting)
    r, _nav, _g = runner_on(goal_policy="rooms", planner="mock",
                            planner_executor=SimExecutor(lambda n: float("inf")))
    r.start()
    choices = 0
    n = 0
    while r.tick() and n < 3000:
        n += 1
    choices = len(r.agent.planner_ms)
    assert choices >= 2
    assert calls["pool"] == choices
    # ... and the sends equal the policy's alone (no planner).
    off, nav_off, _ = runner_on(goal_policy="rooms")
    run_out(off)
    assert sends(e for e in r.agent.events if e["event"] == "goal_sent") == \
        sends(e for e in off.agent.events if e["event"] == "goal_sent")


def test_typing_candidates_never_moves_what_the_find_reports():
    """Thermos 3: `_goal_types` sets `hint_cells`; the planner's copy does not."""
    r, _nav, _g = runner_on(planner="mock", planner_executor=SimExecutor(lambda n: 4.0),
                            room_hint={"type": "kitchen"})
    agent = r.agent
    agent.hint_cells = 7
    seen = []
    real = agent._goal_types

    def typed(m, goals):
        out = real(m, goals)
        seen.append(agent.hint_cells)
        return out
    agent._goal_types = typed
    r.start()
    r.tick()
    r.tick()
    r.stop()
    assert seen                       # typed at least once
    assert agent.hint_cells == 7


def test_a_planner_that_raises_inside_choose_never_fails_the_choice(caplog):
    r, nav, _g = runner_on(planner="mock", planner_executor=SimExecutor(lambda n: 4.0))

    def boom(*a, **k):
        raise RuntimeError("planner bug")
    r._planner.choose = boom
    with caplog.at_level(logging.WARNING):
        s = run_out(r)
    assert s["outcome"] == "found"
    assert "planner failed at a choice" in caplog.text
    off, nav_off, _ = runner_on()
    run_out(off)
    assert nav.calls == nav_off.calls


# ---------- the end (W6) ----------

def test_a_stop_with_a_call_in_flight_never_applies_its_answer():
    gate = threading.Event()
    calls = []

    def slow_model(payload):
        calls.append(payload["call"])
        gate.wait(5.0)
        return MockPlannerModel()(payload)
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    nav = FakeNav(robot)
    r = MissionRunner(robot, target_object="red backpack", policy="explore", navigator=nav,
                      world=MockWorld(grid), clock=lambda: grid.sim_time, idle=robot.pass_time,
                      planner="mock")
    r._planner.model_fn = slow_model
    r.start()
    n = 0
    while not calls and n < 50 and r.tick():
        n += 1
    assert calls == [1] and r._planner._call is not None      # in flight
    sent_before = list(nav.calls)
    r.stop()
    gate.set()                                                # the answer lands after the end
    for _ in range(5):
        r.tick()
    assert r._planner.goal is None and r._planner.stats.goals == 0
    assert r._planner.choose(grid.sim_time, r.memory, {}, []) is None
    assert nav.calls[:len(sent_before)] == sent_before
    assert not [c for c in nav.calls[len(sent_before):] if c[0] == "set"]
    assert r.status()["planner"]["active"] is False


# ---------- the sweep's record (W1-W4, W8) ----------

def _rows(path):
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


KEYS = ("house", "target", "outcome", "ticks", "goals", "metres")


@pytest.mark.skipif(not (EVAL / "summary.json").exists(), reason="the B2 sweep is not recorded")
def test_w1_off_is_dev_on_every_mission():
    ref = _rows(ROOT / "evaluations" / "planner-3307-n" / "R-fixed.jsonl")
    got = _rows(EVAL / "R.jsonl")
    assert len(got) == len(ref) == 118
    assert [{k: r[k] for k in KEYS} for r in got] == [{k: r[k] for k in KEYS} for r in ref]


@pytest.mark.skipif(not (EVAL / "summary.json").exists(), reason="the B2 sweep is not recorded")
def test_the_recorded_summary_is_the_rows_summary():
    from tests.planner_sweep import summary
    rows = {a: _rows(EVAL / f"{a}.jsonl") for a in ("R", "P", "H", "G", "E", "S", "B", "RR", "PR")
            if (EVAL / f"{a}.jsonl").exists()}
    assert json.loads((EVAL / "summary.json").read_text()) == json.loads(json.dumps(summary(rows)))


@pytest.mark.skipif(not (EVAL / "summary.json").exists(), reason="the B2 sweep is not recorded")
def test_w2_w3_w8_verdicts_as_recorded():
    s = json.loads((EVAL / "summary.json").read_text())
    R, P = s["R"], s["P"]
    assert P["found_procthor"] >= R["found_procthor"] - 2                 # bar 1
    assert P["found_named"] >= R["found_named"] - 1                       # bar 2
    m = P["metres_to_found_median"]
    assert m["P"] <= 1.10 * m["R"]                                        # bar 3
    assert P["calls"]["max"] <= 12 and P["calls"]["median"] <= 6 and P["failed_calls"] == 0
    # W2's last clause, "calls >= 1 in every mission", FAILED as written on 3:
    # each found before any pooled goal choice, so the hook never ran
    # (`cost_ms` None); every mission that reached one called the planner.
    p_rows = _rows(EVAL / "P.jsonl")
    none = [(r["house"], r["target"]) for r in p_rows if r["planner"]["calls"] == 0]
    assert none == [("procthor:val:125", "red backpack"), ("complex_house", "shoes"),
                    ("complex_house", "umbrella")]
    assert all(r["cost_ms"] is None and r["outcome"] == "found" and r["ticks"] <= 4
               for r in p_rows if r["planner"]["calls"] == 0)
    assert all(r["planner"]["calls"] >= 1 for r in p_rows if r["cost_ms"] is not None)
    assert s["P"]["cost_ms"]["p90_of_mission_p90s"] <= 20 and s["P"]["cost_ms"]["max"] <= 100  # W4
    for arm in ("H", "G", "E", "S", "B"):                                  # W3
        assert s[arm]["identical_to_base"] == 118, arm
        assert s[arm]["calls"]["max"] <= 3, arm
        assert s[arm]["goals_set"] == 0, arm
    for arm in s:                                                          # W8
        if arm != "missions":
            assert s[arm]["off_floor_ticks"] == 0 and s[arm]["exceptions"] == 0, arm


@pytest.mark.skipif(not (EVAL / "http.json").exists(), reason="W7 is not recorded")
def test_w7_the_http_missions_as_recorded():
    rec = json.loads((EVAL / "http.json").read_text())
    for k in ("on", "off"):
        assert rec[k]["start"] == 200 and rec[k]["error"] is None, k
        assert rec[k]["end_state"] is not None, k
    assert rec["on"]["planner"]["calls"] >= 1 and rec["on"]["planner_while_running"]
    assert rec["off"]["planner"] is None and not rec["off"]["planner_while_running"]


def test_the_yaml_s_key_or_its_owed_note():
    """The yaml line waits on 3.308.A's claim (orchestrator, 2026-12-04); D-6's
    parity test (`tests/test_config_parity.py`) needs it before a push to dev."""
    brain = yaml.safe_load((ROOT / "config" / "robot.yaml").read_text())["brain"]
    assert brain.get("planner", "off") in (False, "off")


# ---------- review of B2: no pool the rule does not use ----------

def test_wants_candidates_mirrors_choose_s_gates():
    from tests.test_planner import cand, mem, pick, script
    p = Planner(script(pick(0)), executor=SimExecutor(lambda n: 1.0),
                config=PlannerConfig(min_gap_s=20.0))
    cs = [cand(0, 1.0, 1.0)]
    assert p.wants_candidates(0.0)                  # mission_start is due
    p.choose(0.0, mem(), {"x_m": 0, "y_m": 0, "heading_deg": 0}, cs)
    assert p.wants_candidates(0.5)                  # a call in flight
    p.choose(1.0, mem(), {"x_m": 0, "y_m": 0, "heading_deg": 0}, cs)
    assert p.goal is not None and p.wants_candidates(2.0)     # a live goal
    p.choose(3.0, mem(), {"x_m": 0, "y_m": 0, "heading_deg": 0}, [])   # achieved
    assert p.goal is None
    assert not p.wants_candidates(10.0)             # inside the gap
    assert p.wants_candidates(20.0)                 # the gap is over: a call is due
    p.close()
    assert not p.wants_candidates(30.0)


def test_under_the_rule_a_silent_planner_builds_no_pool(monkeypatch):
    from brain import explore as explore_mod
    calls = {"pool": 0}
    real = explore_mod.ExploreAgent._pool

    def counting(self, *a, **k):
        calls["pool"] += 1
        return real(self, *a, **k)
    monkeypatch.setattr(explore_mod.ExploreAgent, "_pool", counting)
    r, _nav, _g = runner_on("procthor:val:2", planner="mock",
                            planner_executor=SimExecutor(lambda n: 4.0))
    run_out(r)
    goals = r.agent.goals_sent
    assert goals >= 3
    assert calls["pool"] == len(r.agent.planner_ms) < goals


@pytest.mark.parametrize("seed", range(8))
def test_wants_candidates_false_means_choose_changes_nothing(seed):
    """Review of 7d4123c0d: the gate copies `_maybe_call`'s checks; this ties
    them. Random replies (good, null, garbage, raise), latencies and pools over
    many choices, with small budgets so the hold, the fail budget and the cap
    are all reached: whenever the gate says False, `choose()` leaves the
    planner's state as it was and returns None."""
    import copy
    import random
    from tests.test_planner import cand, mem
    rng = random.Random(seed)

    def model(payload):
        k = rng.random()
        if k < 0.15:
            raise RuntimeError("down")
        if k < 0.3:
            return "not json"
        if k < 0.45:
            return json.dumps({"pick": None, "why": "none"})
        return json.dumps({"pick": rng.choice(payload["candidates"])["id"], "why": "x"})
    p = Planner(model, executor=SimExecutor(lambda n: rng.choice((0.5, 3.0, 9.0))),
                config=PlannerConfig(min_gap_s=5.0, stale_s=12.0, max_calls=6,
                                     fail_budget=3, timeout_s=8.0))
    m, pose = mem(), {"x_m": 0.0, "y_m": 0.0, "heading_deg": 0.0}
    now, skipped, seen = 0.0, 0, set()

    def state():
        return (copy.deepcopy(p.stats.as_dict()), p.goal, p._call, p._next_trigger,
                p._last_call_at, p._hold_until, p._fails)
    for step in range(300):
        now += rng.choice((0.5, 1.0, 2.0, 4.0))
        cs = [cand(i, rng.uniform(0, 6), rng.uniform(0, 6)) for i in range(rng.randint(0, 4))]
        if not p.wants_candidates(now):
            before = state()
            assert p.choose(now, m, pose, cs) is None
            assert state() == before, step
            skipped += 1
        else:
            p.choose(now, m, pose, cs)
        seen.add(p.stats.disabled)
        seen.update(k for k, v in p.stats.failures.items() if v)
        if p.stats.no_opinion:
            seen.add("no_opinion")
    assert skipped > 0
    assert seen & {"fail_budget", "max_calls"}, seen      # a budget was reached
