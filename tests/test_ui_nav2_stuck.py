# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.105.B criterion B4: the twin names a mission held on nav2's start and
one nav2 never came up for -- "nav2 starting" and "nav2 stuck" in Engineer
mode, plain words in Operator mode -- never ROS DOWN. Written before the
change and seen to fail (docs/plans/ros-alignment/3.105-nav2-ready-gate.md).

`UI_SHOTS=<dir>` keeps the phone-size screenshots (deviceScaleFactor 2).
"""

import json
import os

import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402

from tests.test_ui import TIERED_BRAIN_HEALTH, browser, open_twin, twin_server  # noqa: F401,E402
from tests.test_ui_hold_labels import _tap_refused  # noqa: E402


def _json(obj):
    return json.dumps(obj)


def explore_status(*, running=True, goal_refused=None, outcome=None, end_code=None,
                   end_reason=None):
    """A /mission/status body shaped as control/mission_runner.py emits one
    for an explore find."""
    return {
        "running": running, "outcome": outcome or ("running" if running else "failed"),
        "job": "find", "policy": "explore", "mission": "Find the red backpack.",
        "target_object": "red backpack", "target_room": None,
        "step": 40, "max_steps": 4800, "last_action": "WAIT",
        "last_reasoning": "goal refused: " + (goal_refused or "none"), "vision_failures": 0,
        "rooms_searched": [], "log_tail": [], "tier": None, "perception": None,
        "end_state": None, "cancelled_by": None, "end_reason": end_reason,
        "end_code": end_code, "error": end_reason if not running else None,
        "explore": {"goals_sent": 0, "goals_failed": 0, "sent": [], "cancels": [],
                    "goal_end_done": True, "last_event": "goal refused: " + (goal_refused or "-"),
                    "goal_refused": goal_refused, "camera_seen_m2": 0.0, "asks": False},
    }


HELD = dict(goal_refused="nav2_starting")
STUCK = dict(running=False, goal_refused="nav2_stuck", end_code="nav2_stuck",
             end_reason="nav2_stuck: the ROS bridge did not take the goal: the ROS bridge "
                        "answered 503 to POST /goal: nav2 is stuck: not active for 120 s "
                        "while SLAM was ready")


def _open(browser, twin_server, status, engineer):
    page, errors = open_twin(browser, twin_server, mode="guide", engineer=engineer)
    page.route("**/brain-stub/health", lambda route: route.fulfill(
        status=200, content_type="application/json", body=_json(TIERED_BRAIN_HEALTH)))
    page.route("**/brain-stub/mission/status", lambda route: route.fulfill(
        status=200, content_type="application/json", body=_json(status)))
    page.click("#btn-settings")
    page.fill("#cfg-brain-url", twin_server + "/brain-stub")
    page.click("#btn-brain-connect")
    page.wait_for_timeout(600)
    page.click('.tab-btn[data-tab="home"]')
    return page, errors


def _no_ros_down(page):
    body = page.locator("body").inner_text()
    assert "ROS DOWN" not in body and "ROS is down" not in body, body[:400]


def _shot(page, name):
    where = os.environ.get("UI_SHOTS")
    if where:
        os.makedirs(where, exist_ok=True)
        page.wait_for_timeout(3600)        # the "Connected" toast leaves first
        page.screenshot(path=os.path.join(where, name), full_page=False)


@pytest.fixture
def phone2x(browser, monkeypatch):
    """Screenshots a person sees at deviceScaleFactor 2 (CLAUDE.md 7)."""
    if os.environ.get("UI_SHOTS"):
        made = browser.new_context

        def new_context(**kw):
            kw.setdefault("device_scale_factor", 2)
            return made(**kw)
        monkeypatch.setattr(browser, "new_context", new_context)
    return browser


# ---------- Engineer mode: the brain's readout ----------

def test_engineer_a_mission_held_on_nav2s_start_says_nav2_starting(phone2x, twin_server):
    """Red on dev 1591f76d4: "running", the hold unnamed."""
    page, errors = _open(phone2x, twin_server, explore_status(**HELD), engineer=True)
    out = page.locator("#brain-tel-outcome")
    sync_api.expect(out).to_contain_text("nav2 starting", timeout=5000)
    assert "warn" in (out.get_attribute("class") or "").split()
    _no_ros_down(page)
    out.scroll_into_view_if_needed()
    _shot(page, "3105b-engineer-nav2-starting.png")
    assert not errors, errors
    page.context.close()


def test_engineer_a_mission_nav2_never_came_up_for_says_nav2_stuck(phone2x, twin_server):
    """Red on dev: "failed", with only the end's prose to read."""
    page, errors = _open(phone2x, twin_server, explore_status(**STUCK), engineer=True)
    out = page.locator("#brain-tel-outcome")
    sync_api.expect(out).to_contain_text("nav2 stuck", timeout=5000)
    _no_ros_down(page)
    out.scroll_into_view_if_needed()
    _shot(page, "3105b-engineer-nav2-stuck.png")
    assert not errors, errors
    page.context.close()


# ---------- Operator mode: the mission card ----------

def test_operator_card_says_navigation_is_starting(phone2x, twin_server):
    page, errors = _open(phone2x, twin_server, explore_status(**HELD), engineer=False)
    card = page.locator("#mission-card")
    sync_api.expect(card).to_contain_text("navigation to start", timeout=5000)
    assert card.get_attribute("data-state") == "warn"
    assert "nav2" not in card.inner_text()
    _no_ros_down(page)
    _shot(page, "3105b-operator-nav2-starting.png")
    assert not errors, errors
    page.context.close()


def test_operator_card_says_navigation_never_started(phone2x, twin_server):
    page, errors = _open(phone2x, twin_server, explore_status(**STUCK), engineer=False)
    card = page.locator("#mission-card")
    sync_api.expect(card).to_contain_text("navigation never started", timeout=5000)
    assert card.get_attribute("data-state") == "warn"
    _no_ros_down(page)
    _shot(page, "3105b-operator-nav2-stuck.png")
    assert not errors, errors
    page.context.close()


def test_a_held_mission_without_the_field_reads_as_before(browser, twin_server):
    """A brain older than 3.105.B sends no `goal_refused`: plain running."""
    status = explore_status(**HELD)
    del status["explore"]["goal_refused"]
    page, errors = _open(browser, twin_server, status, engineer=True)
    out = page.locator("#brain-tel-outcome")
    sync_api.expect(out).to_have_text("running", timeout=5000)
    assert not errors, errors
    page.context.close()


# ---------- a map tap refused nav2_stuck ----------

def test_a_map_tap_refused_nav2_stuck_is_its_own_warning(browser, twin_server):
    """Red on dev: the generic error toast quoting the bridge's 503."""
    page, errors = _tap_refused(browser, twin_server, {
        "accepted": False, "reason": "nav2_stuck", "retryable": True, "bridge_status": 503,
        "detail": "the ROS bridge did not take the goal: the ROS bridge answered 503 to "
                  "POST /goal: nav2 is stuck: not active for 120 s while SLAM was ready"})
    toast = page.locator(".toast.warn", has_text="nav2 stuck")
    sync_api.expect(toast).to_have_count(1, timeout=3000)
    assert page.locator(".toast.err").count() == 0, page.locator(".toast.err").all_text_contents()
    assert "503" not in toast.text_content()
    assert not errors, errors
    page.context.close()
