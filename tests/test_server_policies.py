# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.317 (Y16's follow-up): the brain server asks the policy registry.

Criterion a: no policy-name list or comparison is left in
`control/brain_server.py`. Criterion b: a toy policy registered in a test is
accepted by `POST /mission/start` and runs end to end -- the paid toy and the
explore toy were refused on dev (no `vision_fn` built, no navigator).
Criterion d: `control.mission_runner`'s import-time tuples are the built-ins
only, and the server reads the live registry instead.
"""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import control.brain_server as bs
from brain.explore import ExploreAgent
from control import mission_policies
from control.mission_policies import BuiltinPolicy
from control.mission_runner import POLICIES, VISION_POLICIES
from tests.conftest import RecordingRobot, fresh_mock_robot, mock_world_for
from tests.test_brain_server import wait_until_finished
from tests.test_policy_registry import ToyAgent

ROOT = Path(__file__).resolve().parent.parent

SCENE = {"obstacles_ahead": [], "free_space": "clear", "doorway_visible": False,
         "important_objects": [], "safest_direction": "FORWARD"}


@pytest.fixture
def registered():
    """Registers what a test hands it; unregisters all of it afterwards."""
    names = []

    def add(policy):
        mission_policies.register(policy)
        names.append(policy.name)
        return policy
    try:
        yield add
    finally:
        for n in names:
            mission_policies.unregister(n)


def _config(tmp_path, *lines):
    config = tmp_path / "robot.yaml"
    config.write_text("\n".join(["brain:", "  tick_interval_s: 0.0", *lines]) + "\n")
    return str(config)


def _app(config):
    return bs.create_app(config_path=config,
                         robot_factory=lambda: RecordingRobot(fresh_mock_robot()),
                         world_factory=mock_world_for)


# ---------- b: toy policies through POST /mission/start ----------

def test_a_plain_toy_policy_is_accepted_and_runs_to_found(tmp_path, registered):
    ToyAgent.steps = 0
    registered(BuiltinPolicy("toy", ToyAgent))
    with TestClient(_app(_config(tmp_path))) as client:
        r = client.post("/mission/start", json={"target_object": "red backpack",
                                                "policy": "toy", "max_steps": 150})
        assert r.status_code == 200, r.text
        s = wait_until_finished(client)
    assert s["policy"] == "toy"
    assert s["outcome"] == "found", s.get("log_tail")
    assert ToyAgent.steps == s["step"] > 0


def test_a_paid_toy_policy_gets_its_vision_fn_and_the_cloud_watch(tmp_path, registered,
                                                                  monkeypatch):
    """Refused on dev: the server built a vision_fn for CLOUD_POLICIES only,
    so the runner said "The toy-paid policy needs a vision_fn"."""
    ToyAgent.steps = 0
    registered(BuiltinPolicy("toy-paid", ToyAgent, needs_vision_fn=True,
                             paid_call_per_step=True))
    calls, built = [], []

    def fake_vision_fn_for(target, **kw):
        built.append(target)

        def scene(frame):
            calls.append(1)
            return dict(SCENE)
        return scene
    monkeypatch.setattr(bs, "vision_fn_for", fake_vision_fn_for)
    monkeypatch.setattr(bs, "_validate_navigate_choices", lambda *a, **k: None)
    started = []
    monkeypatch.setattr(bs.CloudWatch, "start", lambda self: started.append(1) or self)
    app = _app(_config(tmp_path, "  vision_url: http://vision.invalid",
                       "  vision_max_calls: 3", "  cloud_probe_s: 5"))
    with TestClient(app) as client:
        r = client.post("/mission/start", json={"target_object": "red backpack",
                                                "policy": "toy-paid", "max_steps": 20})
        assert r.status_code == 200, r.text
        s = wait_until_finished(client)
    assert built == ["red backpack"]          # one client: no tier, so no confirm client
    assert started == [1]                     # the cloud watch is started for it
    assert s["policy"] == "toy-paid"
    assert s["budget"]["cloud_calls"] == len(calls) == 3, s.get("log_tail")
    assert "cloud call" in s["end_reason"]


def test_a_paid_toy_policy_is_refused_as_vision_is_without_a_vision_service(tmp_path,
                                                                           registered):
    registered(BuiltinPolicy("toy-paid", ToyAgent, needs_vision_fn=True))
    with TestClient(_app(_config(tmp_path))) as client:
        r = client.post("/mission/start", json={"target_object": "x", "policy": "toy-paid"})
    assert r.status_code == 400
    assert "The toy-paid policy needs a vision service" in r.text


def test_an_explore_toy_policy_asks_for_nav2_as_explore_does(tmp_path, registered,
                                                            monkeypatch):
    """Refused on dev for the wrong reason: no navigator was built for it."""
    registered(BuiltinPolicy("toy-explore", ExploreAgent, runs_survey=True,
                             asks_by_goal=True, always_explores=True))

    class NoNav2:
        base_url = "http://robot.invalid"
        closed = False

        def available(self):
            return False

        def close(self):
            NoNav2.closed = True
    monkeypatch.setattr(bs, "_new_navigator", lambda *a, **k: NoNav2())
    with TestClient(_app(_config(tmp_path))) as client:
        r = client.post("/mission/start", json={"target_object": "x",
                                                "policy": "toy-explore"})
        ask = client.post("/mission/start", json={"target_object": "x", "policy": "frontier",
                                                  "explore_ask": True})
    assert r.status_code == 400
    assert "The toy-explore policy needs nav2" in r.text
    assert NoNav2.closed
    # Ask mode's refusal names every policy that takes it.
    assert ask.status_code == 400
    assert "it needs policy 'explore' or 'toy-explore'" in ask.text


def test_a_plain_explore_policy_that_asks_the_model_keeps_its_client(tmp_path, registered,
                                                                     monkeypatch):
    """Review: explore's on-board sight (3.227) replaced the vision_fn of a
    policy that both explores and asks the model, leaking its client."""
    from tests.test_explore import FakeNav
    registered(BuiltinPolicy("toy-cloud-explore", ExploreAgent, needs_vision_fn=True,
                             paid_call_per_step=True, always_explores=True))
    built = []
    monkeypatch.setattr(bs, "vision_fn_for",
                        lambda target, **kw: built.append(target) or (lambda f: dict(SCENE)))
    monkeypatch.setattr(bs, "_validate_navigate_choices", lambda *a, **k: None)
    monkeypatch.setattr(bs, "_frame_source", lambda robot: "real")
    monkeypatch.setattr(bs, "_explore_sight_fn",
                        lambda *a, **k: pytest.fail("explore's sight replaced the client"))

    class Nav(FakeNav):
        base_url = "http://robot.invalid"

        def available(self):
            return True

        def close(self):
            pass
    monkeypatch.setattr(bs, "_new_navigator", lambda config, robot, secret: Nav(robot.delegate))
    seen = {}
    real_apply = bs.drills.apply

    def spy(fault, kwargs, config):
        seen.update(kwargs)
        return real_apply(fault, kwargs, config)
    monkeypatch.setattr(bs.drills, "apply", spy)
    app = _app(_config(tmp_path, "  vision_url: http://vision.invalid",
                       "  explore_sight: perception"))
    with TestClient(app) as client:
        r = client.post("/mission/start", json={"target_object": "red backpack",
                                                "policy": "toy-cloud-explore"})
        client.post("/mission/stop")
    assert r.status_code == 200, r.text
    assert built == ["red backpack"]
    assert seen["vision_fn"] is not None and seen["navigator"] is not None


def test_an_unknown_policy_is_refused_before_anything_is_built(tmp_path, monkeypatch):
    monkeypatch.setattr(bs, "_new_navigator",
                        lambda *a, **k: pytest.fail("a navigator was built"))
    with TestClient(_app(_config(tmp_path))) as client:
        r = client.post("/mission/start", json={"target_object": "x", "policy": "nope"})
    assert r.status_code == 400
    assert "Unknown policy: 'nope'. Known: frontier, vision, tiered, explore" in r.text


# ---------- a: no policy name is compared in the server ----------

def test_no_policy_name_list_or_comparison_is_left_in_the_brain_server():
    src = (ROOT / "control" / "brain_server.py").read_text()
    code = [ln for ln in src.splitlines() if not ln.lstrip().startswith("#")]
    names = "|".join(mission_policies.names())
    compare = re.compile(r"""\bpolicy\b["']?\]?\)?\s*(?:==|!=|\bnot in\b|\bin\b)"""
                         r"|(?:==|!=)\s*\S*\bpolicy\b")
    # A built-in's name compared to anything but a tier_search value.
    named = re.compile(rf"""(?:==|!=)\s*["'](?:{names})["']|["'](?:{names})["']\s*(?:==|!=)""")
    bad = [ln for ln in code if compare.search(ln)
           or (named.search(ln) and "tier_search" not in ln)]
    assert bad == [], bad
    # No tuple or set of policy names, and no copy of the runner's.
    listed = re.compile(rf"""\(\s*["'](?:{names})["']\s*,""")
    assert [ln for ln in code if listed.search(ln)] == []
    assert "CLOUD_POLICIES" not in src and "VISION_POLICIES" not in src


# ---------- d: the runner's tuples are the built-ins at import ----------

def test_a_tier_search_policy_must_ask_the_model():
    """Review: the tiers wrap the model client; without one a tier search is blind."""
    with pytest.raises(ValueError, match="takes a tier search but needs no vision_fn"):
        mission_policies.register(BuiltinPolicy("blind-tier", ToyAgent, takes_tier_search=True))
    assert "blind-tier" not in mission_policies.names()


def test_the_runner_s_policy_tuples_are_the_builtins_and_the_server_reads_the_registry(
        registered):
    builtins = tuple(p.name for p in mission_policies.BUILTINS)
    registered(BuiltinPolicy("toy-paid", ToyAgent, needs_vision_fn=True))
    assert POLICIES == builtins                        # a snapshot of the built-ins
    assert VISION_POLICIES == ("vision", "tiered")
    assert "toy-paid" in mission_policies.vision_policies()   # the live registry
    assert bs._policy_needs_cloud("toy-paid") is True
    assert bs._policy_needs_cloud("frontier") is False
    assert bs._policy_needs_cloud("nope") is False     # unknown: never a cloud mission
    assert bs._policy_needs_cloud(None) is False
