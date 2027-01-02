# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.247 T8: the tilt guard on the twin at 390 px -- a trip is shown on
every tab with Clear, and Clear clears it.

The real robot server and page (tests/test_ui.py's rig). The robot server's
`/health` is the real one with its `tilt` block set by the test (tripping
the real guard needs a chassis over an edge), and `POST /safety/tilt/clear`
is answered by the test, which records that it was asked by a person.

`UI_SHOTS=<dir>` keeps the phone-size screenshot.
"""

import json
import os
from pathlib import Path

import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402

from tests.conftest import TAP_MIN_PX  # noqa: E402
from tests.test_ui import browser, open_twin, twin_server  # noqa: F401,E402

HOLDING = {"state": "holding", "unusable": False, "trip_drop_cm": 0.6, "front_drop_cm": 0.1,
           "rear_drop_cm": -0.1, "baseline_pitch_deg": 0.0, "baseline_roll_deg": 0.0,
           "trips": 1, "clears": 0, "backoff_left_cm": None,
           "last_trip": {"end": "front", "drop_cm": 1.4, "pitch_deg": -9.4, "roll_deg": 0.2,
                         "baseline_pitch_deg": 0.0, "baseline_roll_deg": 0.0, "at": 12.0,
                         "held": "backed away 14.6cm"}}
WATCHING = {**HOLDING, "state": "watching", "clears": 1}


def _rig(page, holder, asked):
    def health(route):
        body = route.fetch().json()
        body["tilt"] = holder["now"]
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    page.route(lambda url: url.endswith("/health") and "brain" not in url, health)

    def clear(route):
        asked.append(route.request.headers.get("x-driver"))
        holder["now"] = WATCHING
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"cleared": True, "was": "holding", "tilt": WATCHING}))
    page.route("**/safety/tilt/clear", clear)


@pytest.mark.parametrize("tab", ["drive", "home"])
def test_a_trip_is_shown_with_clear_and_clear_clears_it(browser, twin_server, tab):
    holder, asked = {"now": dict(HOLDING)}, []
    page, errors = open_twin(browser, twin_server, engineer=False, tab=tab)
    _rig(page, holder, asked)
    alert = page.locator("#tilt-alert")
    sync_api.expect(alert).to_be_visible(timeout=5000)
    sync_api.expect(alert).to_contain_text("tipped down")
    sync_api.expect(alert).to_contain_text("tap Clear")
    btn = page.locator("#btn-tilt-clear")
    sync_api.expect(btn).to_be_visible()
    box = btn.bounding_box()
    assert box["height"] >= TAP_MIN_PX and box["width"] >= TAP_MIN_PX  # a finger's target
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    d = os.environ.get("UI_SHOTS")
    if d and tab == "drive":
        Path(d).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(d) / "twin-3.247-tilt.png"), full_page=False)
    btn.click()
    sync_api.expect(alert).to_be_hidden(timeout=5000)
    assert asked == ["twin-dpad"]                                    # a person's rank
    page.wait_for_timeout(1200)                                      # the next polls agree
    sync_api.expect(alert).to_be_hidden()
    assert errors == []
    page.close()


def test_a_dead_imu_is_said_and_goes_when_it_lives(browser, twin_server):
    """3.461, bar 10: the IMU is dead though its frames come. The sentence is the one of an IMU that stopped."""
    holder = {"now": {**WATCHING, "unusable": True, "dead": "accel_repeats"}}
    page, errors = open_twin(browser, twin_server, engineer=False, tab="drive")
    _rig(page, holder, [])
    alert = page.locator("#tilt-alert")
    sync_api.expect(alert).to_be_visible(timeout=5000)
    sync_api.expect(alert).to_contain_text("can't feel which way it's tipped right now, so it won't drive straight. It can still turn.")
    sync_api.expect(page.locator("#btn-tilt-clear")).to_be_hidden()  # nothing to clear: it comes back by itself
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    d = os.environ.get("UI_SHOTS")
    if d:
        Path(d).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(d) / "twin-3.461-dead-imu.png"), full_page=False)
    holder["now"] = {**WATCHING, "dead": None}
    sync_api.expect(alert).to_be_hidden(timeout=5000)
    assert errors == []
    page.close()


def test_backing_away_is_shown_too_and_watching_is_not(browser, twin_server):
    holder, asked = {"now": {**HOLDING, "state": "backing", "backoff_left_cm": 9.5}}, []
    page, errors = open_twin(browser, twin_server, engineer=False, tab="drive")
    _rig(page, holder, asked)
    alert = page.locator("#tilt-alert")
    sync_api.expect(alert).to_contain_text("backing away", timeout=5000)
    sync_api.expect(page.locator("#btn-tilt-clear")).to_be_hidden()   # Stop first, then Clear
    holder["now"] = dict(WATCHING)
    sync_api.expect(alert).to_be_hidden(timeout=5000)
    assert errors == []
    page.close()


# ---- 3.331.G: record mode is said on the twin ----

RECORDING = {**WATCHING, "record": True, "would_trips": 2, "hard_drop_cm": 2.0,
             "last_would_trip": {"end": "front", "drop_cm": 0.9, "record": True}}


@pytest.mark.parametrize("engineer", [False, True])
def test_record_mode_is_said_alone_and_beside_a_trip(browser, twin_server, engineer):
    holder, asked = {"now": dict(RECORDING)}, []
    page, errors = open_twin(browser, twin_server, engineer=engineer, tab="drive")
    _rig(page, holder, asked)
    alert = page.locator("#tilt-alert")
    sync_api.expect(alert).to_be_visible(timeout=5000)
    if engineer:
        sync_api.expect(alert).to_contain_text("RECORDING")
        sync_api.expect(alert).to_contain_text("2 would-be trips")
    else:
        sync_api.expect(alert).to_contain_text("Edge test")
        sync_api.expect(alert).to_contain_text("2 so far")
        sync_api.expect(alert).to_contain_text("2 cm or more")
    sync_api.expect(page.locator("#btn-tilt-clear")).to_be_hidden()      # nothing to clear
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    d = os.environ.get("UI_SHOTS")
    if d and not engineer:
        Path(d).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(d) / "twin-3.331G-recording.png"), full_page=False)
    # A hard-limit trip while recording: the trip's own text, recording beside it.
    holder["now"] = {**HOLDING, "record": True, "would_trips": 2, "hard_drop_cm": 2.0}
    sync_api.expect(alert).to_contain_text("[recording" if engineer else "recording small dips",
                                           timeout=5000)
    sync_api.expect(alert).to_contain_text("Clear" if engineer else "tap Clear")
    sync_api.expect(page.locator("#btn-tilt-clear")).to_be_visible()
    if d and not engineer:
        page.screenshot(path=str(Path(d) / "twin-3.331G-recording-holding.png"), full_page=False)
    # The orchestrator's review: a stale drop guard suspends record mode.
    holder["now"] = {**RECORDING, "record_active": False, "record_suspended": "depth stale"}
    sync_api.expect(alert).to_contain_text("SUSPENDED (depth stale)" if engineer
                                           else "Edge test paused", timeout=5000)
    if d and not engineer:
        page.screenshot(path=str(Path(d) / "twin-3.331G-recording-suspended.png"), full_page=False)
    holder["now"] = {**HOLDING, "record": True, "record_active": False,
                     "record_suspended": "depth stale"}
    sync_api.expect(alert).to_contain_text("[record suspended" if engineer
                                           else "Edge test paused: depth stale", timeout=5000)
    # Review: recording with no IMU reading says nothing trips.
    holder["now"] = {**RECORDING, "state": "no_imu"}
    sync_api.expect(alert).to_contain_text("no IMU reading" if engineer else "nothing will stop it",
                                           timeout=5000)
    sync_api.expect(alert).not_to_contain_text("[recording" if engineer else "recording small dips")
    holder["now"] = dict(WATCHING)                                        # record mode off
    sync_api.expect(alert).to_be_hidden(timeout=5000)
    assert errors == []
    page.close()


# ---- 3.390: the record state is always shown, off included ----

REFUSED = ("ROBOT_TILT_RECORD: no token at /home/user/.picar-tilt-record (spent by an earlier "
           "start: record mode ends on a restart; set it again with test_day)")


def _restart_rig(page, holder):
    """`/health` as `_rig`, and "down" answers nothing: the server restarting."""
    def health(route):
        if holder["now"] == "down":
            route.abort()
            return
        body = route.fetch().json()
        body["tilt"] = holder["now"]
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    page.route(lambda url: url.endswith("/health") and "brain" not in url, health)


@pytest.mark.parametrize("engineer", [False, True])
def test_a_restart_that_drops_record_mode_shows_off(browser, twin_server, engineer):
    """C4, the 2026-12-10 case: recording, the robot server restarts, its
    start finds the token spent, and record mode comes back off. The twin
    says off (and says it ended), on every tab, in both voices."""
    holder = {"now": {**RECORDING, "record_active": True, "record_suspended": None,
                      "trip_drop_cm": 0.6}}
    page, errors = open_twin(browser, twin_server, engineer=engineer, tab="drive")
    _restart_rig(page, holder)
    line = page.locator("#tilt-record-line")
    sync_api.expect(line).to_be_visible(timeout=5000)
    sync_api.expect(line).to_have_attribute("data-record", "on")
    sync_api.expect(line).to_contain_text("tilt record ON: 2 would-be trips" if engineer
                                          else "Edge test on")
    d = os.environ.get("UI_SHOTS")
    if d and not engineer:
        Path(d).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(d) / "twin-3.390-record-on.png"), full_page=False)
    holder["now"] = {**RECORDING, "record_active": False, "record_suspended": "depth stale",
                     "trip_drop_cm": 0.6}
    sync_api.expect(line).to_have_attribute("data-record", "suspended", timeout=5000)
    sync_api.expect(line).to_contain_text("SUSPENDED (depth stale): trips at 0.6 cm" if engineer
                                          else "Edge test paused (depth stale)")
    if d and not engineer:
        page.screenshot(path=str(Path(d) / "twin-3.390-record-suspended.png"), full_page=False)
    holder["now"] = {**RECORDING, "record_active": True, "record_suspended": None,
                     "trip_drop_cm": 0.6}
    sync_api.expect(line).to_have_attribute("data-record", "on", timeout=5000)
    holder["now"] = "down"                                           # the restart
    page.wait_for_timeout(1500)
    sync_api.expect(line).to_have_attribute("data-record", "on")    # the last answer kept
    holder["now"] = {**WATCHING, "record": False, "would_trips": 0, "record_active": False,
                     "record_suspended": None, "hard_drop_cm": None, "record_refused": REFUSED}
    sync_api.expect(line).to_have_attribute("data-record", "off", timeout=5000)
    sync_api.expect(line).to_contain_text("tilt record off (refused: ROBOT_TILT_RECORD: no token"
                                          if engineer else "Edge test off")
    sync_api.expect(page.locator("#toast-stack")).to_contain_text(
        "tilt record ended" if engineer else "Edge test ended")
    # 3.399.E (3.399 decision 4, amending 3.390's third criterion): off is
    # Engineer mode's line; standard mode has the toast, then no line.
    sync_api.expect(page.locator("#tilt-alert")).to_be_hidden()      # nothing tripped
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    if d and not engineer:                                           # with the toast: the moment
        page.screenshot(path=str(Path(d) / "twin-3.390-record-off.png"), full_page=False)
    for tab in ("home", "record", "drive"):                          # on every tab
        page.locator(f"#tab-btn-{tab}").click()
        if engineer:
            sync_api.expect(line).to_be_visible()
        else:
            sync_api.expect(line).to_be_hidden()
    assert errors == []
    page.close()


@pytest.mark.parametrize("engineer", [False, True])
def test_off_is_shown_from_the_first_poll_and_no_tilt_shows_nothing(browser, twin_server, engineer):
    """C3: a server that never recorded says off; one whose /health has no
    `tilt` (older than 3.247) shows no line. 3.399.E (decision 4): off is
    said in Engineer mode; standard mode shows no line until a test runs."""
    holder = {"now": dict(WATCHING)}
    page, errors = open_twin(browser, twin_server, engineer=engineer, tab="home")
    _restart_rig(page, holder)
    line = page.locator("#tilt-record-line")
    ended = "tilt record ended" if engineer else "Edge test ended"
    sync_api.expect(line).to_have_attribute("data-record", "off", timeout=5000)
    sync_api.expect(line).to_contain_text("tilt record off" if engineer else "Edge test off")
    if engineer:
        sync_api.expect(line).to_be_visible()
    else:
        sync_api.expect(line).to_be_hidden()
    sync_api.expect(page.locator("#toast-stack")).not_to_contain_text(ended)
    holder["now"] = None
    sync_api.expect(line).to_be_hidden(timeout=5000)
    sync_api.expect(page.locator("#toast-stack")).not_to_contain_text(ended)
    # Bug pass: recording, then /health without `tilt`: the line goes and the toast says so.
    holder["now"] = {**RECORDING, "record_active": True, "record_suspended": None}
    sync_api.expect(line).to_have_attribute("data-record", "on", timeout=5000)
    sync_api.expect(line).to_be_visible()
    holder["now"] = None
    sync_api.expect(line).to_be_hidden(timeout=5000)
    sync_api.expect(page.locator("#toast-stack")).to_contain_text(ended)
    assert errors == []
    page.close()
