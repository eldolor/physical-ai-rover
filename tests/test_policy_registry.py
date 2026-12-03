# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.295 (Y16 of PLAN-body-agnostic.md): the mission policy registry.

Criterion b: a toy policy registered here runs a mission end to end through
`MissionRunner`. Criterion c: `POLICIES` is derived from the registry and no
`policy` string comparison is left in `control/mission_runner.py`.
Criterion f: what a caller is told for a bad policy is unchanged (the
strings below were taken from the base, f575202f, before any code).
"""
import logging
import re
from pathlib import Path

import pytest

from brain.agent import ObjectSearchAgent
from brain.explore import ExploreAgent
from brain.vision_agent import VisionAgent
from control import mission_policies
from control.mission_policies import BuiltinPolicy, MissionPolicy
from control.mission_runner import FOUND, POLICIES, VISION_POLICIES, MissionRunner
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld
from tests.test_explore import FakeNav

ROOT = Path(__file__).resolve().parent.parent


class ToyAgent(ObjectSearchAgent):
    """The rule-based search, counting its steps: proof the runner built
    the class the toy policy named and drove it."""

    steps = 0

    def step(self, *a, **kw):
        ToyAgent.steps += 1
        return super().step(*a, **kw)


@pytest.fixture
def toy():
    ToyAgent.steps = 0
    policy = mission_policies.register(BuiltinPolicy("toy", ToyAgent))
    try:
        yield policy
    finally:
        mission_policies.unregister("toy")


def _runner(house="starter_house", target="red backpack", nav=False, **kw):
    grid = build_world(house)
    robot = MockRobot(grid, render=False)
    if nav:
        kw["navigator"] = FakeNav(robot)
    runner = MissionRunner(robot, target_object=target, world=MockWorld(grid),
                           clock=lambda: grid.sim_time, idle=robot.pass_time, **kw)
    return runner, robot, grid


# ---------- b: a toy policy runs a mission end to end ----------

def test_a_toy_policy_registered_in_a_test_runs_a_mission_end_to_end(toy, caplog):
    caplog.set_level(logging.WARNING)
    runner, robot, grid = _runner(policy="toy", mission_time_limit_s=600)
    assert type(runner.agent) is ToyAgent
    assert runner.mission_policy is toy
    runner.start()
    ticks = 0
    while runner.tick():
        ticks += 1
        assert ticks < 5000
    runner.report_done.wait(10)
    s = runner.status()
    assert s["policy"] == "toy"
    assert s["outcome"] == FOUND, s["log_tail"]
    assert ToyAgent.steps == s["step"] > 0
    # Not a paid-call policy: no cloud count, no cap; no tier search.
    assert s["budget"]["cloud_calls"] is None and s["budget"]["cloud_call_limit"] is None
    assert s["tier_search"] is None
    w = robot.get_wheel_state()
    assert w["left"]["velocity_rad_s"] == 0 and w["right"]["velocity_rad_s"] == 0


def test_an_unregistered_toy_is_an_unknown_policy_again(toy):
    _runner(policy="toy")
    mission_policies.unregister("toy")
    with pytest.raises(ValueError, match=r"^Unknown policy: 'toy'\. Known: frontier, vision, "
                                         r"tiered, explore$"):
        _runner(policy="toy")
    mission_policies.register(toy)      # the fixture unregisters it


def test_a_registered_policy_answers_every_question_the_runner_asks(toy):
    """The toy's answers drive the runner, not its name: a toy that needs a
    vision_fn and counts paid calls is refused without one and counts with one."""
    mission_policies.register(BuiltinPolicy("toy-paid", ToyAgent, needs_vision_fn=True,
                                            paid_call_per_step=True))
    try:
        with pytest.raises(ValueError, match="The toy-paid policy needs a vision_fn"):
            _runner(policy="toy-paid")
        calls = []

        def scene(frame):
            calls.append(frame)
            return {"obstacles_ahead": [], "free_space": "clear", "doorway_visible": False,
                    "important_objects": [], "safest_direction": "FORWARD"}
        runner, _, _ = _runner(policy="toy-paid", vision_fn=scene, max_steps=4,
                               vision_max_calls=3)
        assert runner.vision_max_calls == 3
        runner.start()
        while runner.tick():
            pass
        s = runner.status()
        assert s["budget"]["cloud_calls"] == len(calls) == 3
        assert "cloud call" in s["end_reason"]
    finally:
        mission_policies.unregister("toy-paid")


def test_a_survey_or_ask_mode_policy_must_run_explore_s_goal_loop():
    for flag in ("runs_survey", "asks_by_goal"):
        with pytest.raises(ValueError, match="explore's goal loop"):
            mission_policies.register(BuiltinPolicy("bad", ToyAgent, **{flag: True}))
    assert "bad" not in mission_policies.names()


def test_the_refusals_name_every_policy_that_takes_a_survey_or_ask_mode(toy):
    mission_policies.register(BuiltinPolicy("explore2", ExploreAgent, runs_survey=True,
                                            always_explores=True))
    try:
        with pytest.raises(ValueError, match="policy must be 'explore' or 'explore2', "
                                             "not 'frontier'"):
            _runner(policy="frontier", job="survey", target=None)
    finally:
        mission_policies.unregister("explore2")


def test_registering_refuses_a_taken_name_a_non_policy_and_unregistering_a_builtin(toy):
    with pytest.raises(ValueError, match="already registered"):
        mission_policies.register(BuiltinPolicy("frontier", ToyAgent))
    with pytest.raises(ValueError, match="already registered"):
        mission_policies.register(BuiltinPolicy("toy", ToyAgent))
    with pytest.raises(TypeError):
        mission_policies.register(object())
    with pytest.raises(ValueError, match="non-empty name"):
        mission_policies.register(BuiltinPolicy("", ToyAgent))
    for name in POLICIES:
        with pytest.raises(ValueError, match="built-in"):
            mission_policies.unregister(name)
    assert mission_policies.names()[:4] == POLICIES


# ---------- c: POLICIES derived; no string comparison left ----------

def test_policies_and_vision_policies_are_derived_from_the_registry():
    assert POLICIES == ("frontier", "vision", "tiered", "explore")
    assert POLICIES == tuple(p.name for p in mission_policies.BUILTINS)
    assert VISION_POLICIES == ("vision", "tiered") == tuple(
        p.name for p in mission_policies.BUILTINS if p.needs_vision_fn)
    for p in mission_policies.BUILTINS:
        assert isinstance(p, MissionPolicy)


def test_the_builtins_answer_as_the_runner_s_old_comparisons_did():
    """The truth table of the twelve sites they replaced (base f575202f)."""
    f, v, t, e = (mission_policies.policy_for(n) for n in POLICIES)
    assert [p.needs_vision_fn for p in (f, v, t, e)] == [False, True, True, False]
    assert [p.paid_call_per_step for p in (f, v, t, e)] == [False, True, False, False]
    assert [p.runs_survey for p in (f, v, t, e)] == [False, False, False, True]
    assert [p.takes_tier_search for p in (f, v, t, e)] == [False, False, True, False]
    assert [p.asks_by_goal for p in (f, v, t, e)] == [False, False, False, True]
    assert [p.explores(None) for p in (f, v, t, e)] == [False, False, False, True]
    assert [p.explores("cloud") for p in (t, e)] == [False, True]
    assert t.explores("explore") is True
    assert [p.agent_class(False) for p in (f, v, t)] == [ObjectSearchAgent, VisionAgent,
                                                         VisionAgent]
    assert all(p.agent_class(True) is ExploreAgent for p in (f, v, t, e))

    class Fn:
        explore_sight_from = "perception"

        def set_local_track(self, on):
            pass
    fn = Fn()
    assert e.explore_extras(fn) == {"sight_from": "perception"}
    assert e.explore_extras(lambda frame: {}) == {}
    assert t.explore_extras(fn) == {"sight_from": "perception",
                                    "local_track_fn": fn.set_local_track}
    assert t.explore_extras(lambda frame: {}) == {"sight_from": "perception",
                                                  "local_track_fn": None}
    assert f.explore_extras(fn) == {} and v.explore_extras(fn) == {}


def test_no_policy_string_comparison_is_left_in_the_mission_runner():
    """The base (f575202f) has twelve such lines; this scan finds all twelve there."""
    src = (ROOT / "control" / "mission_runner.py").read_text()
    lines = [(i, line) for i, line in enumerate(src.splitlines(), 1)
             if not line.lstrip().startswith("#")]
    compare = re.compile(r"\b(?:self\.)?policy\s*(?:==|!=|\bnot in\b|\bin\b)"
                         r"|(?:==|!=)\s*(?:self\.)?policy\b")
    assert [f"{i}: {line.strip()}" for i, line in lines if compare.search(line)] == []
    # Nor any other branch on the name (`match`, `.startswith`, a dict keyed
    # by it): the name is only stored and reported.
    stored = re.compile(r"self\.policy = policy$|[\"']policy[\"']: self\.policy\b")
    reads = [f"{i}: {line.strip()}" for i, line in lines
             if re.search(r"\bself\.policy\b", line) and not stored.search(line.strip())]
    assert reads == []
    # And no built-in's name as a string literal but the constructor's default.
    names = re.compile(r"""(?<![\w'])["'](?:frontier|vision|tiered)["']""")
    default = re.compile(r'^policy: str = "frontier",$')
    assert [f"{i}: {line.strip()}" for i, line in lines
            if names.search(line) and not default.match(line.strip())] == []


def test_the_runner_s_agent_and_status_follow_the_policy():
    def scene(frame):
        return {"obstacles_ahead": [], "free_space": "clear", "doorway_visible": False,
                "important_objects": [], "safest_direction": "FORWARD"}
    cases = [(dict(policy="frontier"), ObjectSearchAgent, None),
             (dict(policy="vision", vision_fn=scene), VisionAgent, None),
             (dict(policy="tiered", vision_fn=scene), VisionAgent, "cloud"),
             (dict(policy="tiered", vision_fn=scene, tier_search="explore", nav=True),
              ExploreAgent, "explore"),
             (dict(policy="explore", nav=True), ExploreAgent, None),
             (dict(policy="frontier", tier_search="explore"), ObjectSearchAgent, None)]
    for kw, agent, tier_search in cases:
        runner, _, _ = _runner(**kw)
        assert type(runner.agent) is agent, kw
        assert runner.tier_search == tier_search, kw
        assert runner.explores == (agent is ExploreAgent), kw


# ---------- f: the messages a caller sees are the base's ----------

BASE_MESSAGES = {
    "unknown": "Unknown policy: 'toy'. Known: frontier, vision, tiered, explore",
    "vision": "The vision policy needs a vision_fn -- see brain/navigate.py's vision_fn_for(), "
              "which binds a target and the vision service URL (and brain/tiered.py's "
              "tiered_vision_fn_for(), which wraps one).",
    "tiered": "The tiered policy needs a vision_fn -- see brain/navigate.py's vision_fn_for(), "
              "which binds a target and the vision service URL (and brain/tiered.py's "
              "tiered_vision_fn_for(), which wraps one).",
    "survey": "A survey runs explore's frontier loop: policy must be 'explore', not 'frontier'",
    "ask": "explore_ask_timeout_s (ask mode) is for policy 'explore' only, not 'tiered'",
    "unhashable": "Unknown policy: ['x']. Known: frontier, vision, tiered, explore",
}


@pytest.mark.parametrize("case,kw", [
    ("unknown", dict(policy="toy")),
    ("vision", dict(policy="vision")),
    ("tiered", dict(policy="tiered")),
    ("survey", dict(policy="frontier", job="survey", target=None)),
    ("ask", dict(policy="tiered", tier_search="explore", nav=True,
                 vision_fn=lambda f: {}, explore_ask_timeout_s=5)),
    ("unhashable", dict(policy=["x"])),
])
def test_a_bad_policy_is_refused_with_the_base_s_message(case, kw):
    with pytest.raises(ValueError) as e:
        _runner(**kw)
    assert str(e.value) == BASE_MESSAGES[case]
