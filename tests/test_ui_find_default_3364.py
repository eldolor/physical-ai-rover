# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.364: a Find on a phone with no saved policy runs the explore policy,
in Operator and Engineer mode; a saved policy is still honoured; Operator
mode shows no policy dropdown; a robot with no nav2 goals gets the
rule-based search and says so (criteria E1-E3, E6 of
docs/plans/ros-alignment/3.364-find-explore-default.md).

The brain is a stub that records `POST /mission/start`. The robot is the
real simulator, which takes no nav2 goals (GET /world/goal answers 501);
`goals=True` stubs that route as a ROS world's 200.
"""

import json

import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402

from tests.test_ui import TIERED_BRAIN_HEALTH, browser, open_twin, twin_server  # noqa: F401,E402

IDLE = {"running": False, "outcome": None, "job": "find", "policy": "explore",
        "step": 0, "log_tail": [], "tier": None, "perception": None}
START = "#btn-brain-mission"


def _open(browser, twin_server, *, engineer, saved=None, goals=True):
    page, errors = open_twin(browser, twin_server, engineer=engineer, tab="home")
    if goals:
        page.route("**/world/goal", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps({"goal": None})))
    if saved:
        page.evaluate("p => localStorage.setItem('vp_brain_policy', p)", saved)
        page.reload(wait_until="load")
        page.wait_for_function("() => !!document.body.dataset.tab")
        page.wait_for_timeout(500)
    box = {"status": dict(IDLE), "start": []}

    def stub(route):
        path = route.request.url.split("/brain-stub", 1)[1].split("?")[0]
        if path == "/health":
            body = {**TIERED_BRAIN_HEALTH, "stop_mark": True}
        elif path == "/mission/status":
            body = box["status"]
        elif path == "/mission/start":
            req = route.request.post_data_json
            box["start"].append(req)
            box["status"] = dict(IDLE, running=True, outcome="running", step=1,
                                 policy=req.get("policy"), target_object=req.get("target_object"))
            body = {"started": True, "status": box["status"]}
        else:
            return route.fulfill(status=404, content_type="application/json",
                                 body=json.dumps({"detail": "Not Found"}))
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    page.route("**/brain-stub/**", stub)
    page.click("#btn-settings")
    page.fill("#cfg-brain-url", twin_server + "/brain-stub")
    page.click("#btn-brain-connect")
    page.wait_for_timeout(600)
    page.click('.tab-btn[data-tab="home"]')
    return page, errors, box


def _find(page, box):
    page.fill("#brain-target", "red backpack")
    page.click(START)
    sync_api.expect(page.locator(START)).to_have_text("Stop", timeout=5000)
    return box["start"][0]


def test_e1_e3_an_operators_find_runs_explore_and_shows_no_picker(browser, twin_server):
    page, errors, box = _open(browser, twin_server, engineer=False)
    sync_api.expect(page.locator("#brain-policy-row")).to_be_hidden()
    body = _find(page, box)
    assert body["policy"] == "explore", body
    assert not errors, errors
    page.context.close()


def test_e1_e2_engineer_mode_shows_explore_selected_and_sends_it(browser, twin_server):
    page, errors, box = _open(browser, twin_server, engineer=True)
    sync_api.expect(page.locator("#brain-policy")).to_have_value("explore")
    body = _find(page, box)
    assert body["policy"] == "explore", body
    assert not errors, errors
    page.context.close()


def test_e2_a_saved_policy_is_still_honoured(browser, twin_server):
    page, errors, box = _open(browser, twin_server, engineer=True, saved="frontier")
    sync_api.expect(page.locator("#brain-policy")).to_have_value("frontier")
    body = _find(page, box)
    assert body["policy"] == "frontier", body
    assert not errors, errors
    page.context.close()


def test_e6_a_robot_with_no_nav2_goals_gets_the_rule_based_search_and_says_so(browser, twin_server):
    page, errors, box = _open(browser, twin_server, engineer=False, goals=False)
    page.fill("#brain-target", "find my red backpack in the kitchen")
    page.wait_for_timeout(800)
    body = _find(page, box)
    assert body["policy"] == "frontier" and "room_hint" not in body, body
    sync_api.expect(page.locator(".toast").last).to_contain_text("no map to plan on")
    assert not errors, errors
    page.context.close()


def test_e6_a_picked_explore_is_sent_even_without_nav2(browser, twin_server):
    """A person's own pick is never overridden: the brain refuses it, with its reason."""
    page, errors, box = _open(browser, twin_server, engineer=True, saved="explore", goals=False)
    page.fill("#brain-target", "red backpack")
    page.click(START)
    page.wait_for_timeout(1000)
    assert box["start"] and box["start"][0]["policy"] == "explore", box["start"]
    page.context.close()


def test_e6_a_stop_during_the_robots_check_cancels_the_start(browser, twin_server):
    """Review: the check may hang (a stalled bridge); a STOP meanwhile starts nothing."""
    page, errors, box = _open(browser, twin_server, engineer=False, goals=False)
    page.route("**/world/goal", lambda route: None)        # never answered: the 2 s timeout ends it
    page.fill("#brain-target", "red backpack")
    page.click(START)
    page.wait_for_timeout(300)
    # The STOP bar shows only once something moves; in this window a person's
    # STOP is the D-pad's (the same `personStops` count F2's wait reads).
    page.evaluate("() => document.getElementById('btn-stop').click()")
    page.wait_for_timeout(2500)
    assert box["start"] == [], box["start"]
    sync_api.expect(page.locator(START)).to_have_text("Start")
    page.context.close()


def test_e6_no_answer_from_the_robot_sends_explore(browser, twin_server):
    page, errors, box = _open(browser, twin_server, engineer=False, goals=False)
    page.route("**/world/goal", lambda route: None)
    page.fill("#brain-target", "red backpack")
    page.click(START)
    sync_api.expect(page.locator(START)).to_have_text("Stop", timeout=6000)
    assert box["start"][0]["policy"] == "explore", box["start"]
    page.context.close()
