# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.170: the twin's Shut down, at a phone's width, in the operator's view.
Criteria 6 and 7, docs/plans/ros-alignment/3.170-twin-shutdown-button.md; each
seen to fail on the page before the change.

`GET /battery` is stubbed per state (the live phases are
evaluations/shutdown-3170/run.py); every test runs in operator mode, with no
brain connected unless it says so.
"""

import json
import os
import time

import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402

from tests.test_ui import (_battery_page, _battery_reply, _battery_shot, _json,  # noqa: F401,E402
                           _route_battery, browser, tiered_status, twin_server)
from tests.test_ui_operator_words import jargon_hits  # noqa: E402
from tests.test_ui_stage3 import _connect_brain  # noqa: E402

IDLE = _battery_reply("ok", 12.0, request=None)


def reply(phase, settle_s=30.0):
    return _battery_reply("ok", 12.0, request={"by": "twin-dpad", "seconds_ago": 1.0,
                                               "phase": phase, "settle_s": settle_s})


def _page(browser, twin_server, battery=IDLE, status=200, detail="", answer=None):  # noqa: F811
    """The twin, its robot connected, on Settings. Returns the POSTs seen."""
    page, errors = _battery_page(browser, twin_server, battery)
    posts = []

    def handle(route):
        posts.append(route.request.post_data)
        route.fulfill(status=status, content_type="application/json",
                      body=_json({"detail": detail} if status != 200
                                 else {"started": True, "request": answer}))
    page.route("**/power/shutdown", handle)
    page.click("#btn-settings")
    if battery is IDLE:     # under way, the button is rightly off
        sync_api.expect(page.locator("#btn-shutdown")).to_be_enabled(timeout=6000)
    return page, errors, posts


def _shut_down(page):
    page.click("#btn-shutdown")
    page.click("#btn-shutdown-yes")


def _banner(page, text, timeout=6000):
    banner = page.locator("#battery-banner")
    sync_api.expect(banner).to_be_visible(timeout=timeout)
    sync_api.expect(page.locator("#battery-title")).to_contain_text(text, timeout=timeout)
    return banner.inner_text()


def _not_safe(text):
    assert "now switch off" not in text.lower(), text


def test_an_operator_is_asked_first_and_cancel_sends_nothing(browser, twin_server):  # noqa: F811
    page, errors, posts = _page(browser, twin_server)
    confirm = page.locator("#shutdown-confirm")
    sync_api.expect(page.locator("#btn-shutdown")).to_be_visible()
    sync_api.expect(confirm).to_be_hidden()
    page.click("#btn-shutdown")
    sync_api.expect(confirm).to_be_visible()
    sync_api.expect(page.locator("#shutdown-confirm-text")).to_contain_text("Shut down the robot")
    assert not jargon_hits(confirm.inner_text()), confirm.inner_text()
    _battery_shot(page, "shutdown-confirm-390.png")
    assert posts == []
    page.click("#btn-shutdown-cancel")
    sync_api.expect(confirm).to_be_hidden()
    page.wait_for_timeout(300)
    assert posts == [] and not errors, (posts, errors)
    page.context.close()


def test_a_double_tap_sends_one_request(browser, twin_server):  # noqa: F811
    page, errors, posts = _page(browser, twin_server, answer=reply("stopping")["ladder"]["request"])
    page.click("#btn-shutdown")
    _route_battery(page, reply("stopping"))
    page.dblclick("#btn-shutdown-yes", force=True)
    page.wait_for_timeout(500)
    assert len(posts) == 1, posts
    sync_api.expect(page.locator("#btn-shutdown")).to_be_disabled()
    assert not errors, errors
    page.context.close()


def test_a_confirmation_names_the_live_mission(browser, twin_server):  # noqa: F811
    page, errors, posts = _page(browser, twin_server)
    status = {"body": tiered_status(running=False)}
    page.click("#connection-advanced > summary")      # 3.398
    _connect_brain(page, twin_server, status)
    status["body"] = tiered_status(running=True)
    page.click('.tab-btn[data-tab="home"]')
    page.fill("#brain-target", "red backpack")
    page.click("#btn-brain-mission")
    page.wait_for_function(
        "document.getElementById('btn-brain-mission').textContent.trim() === 'Stop'", timeout=5000)
    page.click("#btn-settings")
    page.click("#btn-shutdown")
    text = page.locator("#shutdown-confirm-text")
    sync_api.expect(text).to_contain_text("red backpack")
    sync_api.expect(text).to_contain_text("end")
    _battery_shot(page, "shutdown-confirm-mission-390.png")
    assert posts == [] and not errors, (posts, errors)
    page.context.close()


def test_a_mission_only_the_robot_knows_of_is_named_too(browser, twin_server):  # noqa: F811
    """The brain is out of reach: `/health` still says a mission is live. The
    page reads it by itself, so nobody has to open Advanced (3.398)."""
    page, errors, posts = _page(browser, twin_server)
    health = page.request.get(twin_server + "/health").json()
    health["watchdog"] = {"mission_live": True, "trip": None, "trip_after_s": 24.0, "last_fired": None}
    reads = []

    def live(route):
        reads.append(route.request.url)
        route.fulfill(status=200, content_type="application/json", body=_json(health))
    page.route("**/health", live)
    # Reads are one at a time, so a second one means the first was taken in.
    until = time.monotonic() + 15
    while reads.count(twin_server + "/health") < 2 and time.monotonic() < until:
        page.wait_for_timeout(100)
    assert reads.count(twin_server + "/health") >= 2, reads
    assert not page.evaluate("() => document.getElementById('connection-advanced').open")
    page.click("#btn-shutdown")
    sync_api.expect(page.locator("#shutdown-confirm-text")).to_contain_text("search", timeout=3000)
    assert not errors, errors
    page.context.close()


def test_while_it_answers_it_is_not_safe(browser, twin_server):  # noqa: F811
    page, errors, posts = _page(browser, twin_server, answer=reply("stopping")["ladder"]["request"])
    _shut_down(page)
    _route_battery(page, reply("stopping"))
    text = _banner(page, "don't switch the Rover off")
    _not_safe(text)
    assert not jargon_hits(text), text
    _battery_shot(page, "shutdown-stopping-390.png")
    _route_battery(page, reply("powering_off"))
    sync_api.expect(page.locator("#battery-title")).to_contain_text("Powering off", timeout=12000)
    _not_safe(page.locator("#battery-banner").inner_text())
    # Every tab shows it.
    page.click('.tab-btn[data-tab="drive"]')
    sync_api.expect(page.locator("#battery-banner")).to_be_visible()
    assert posts and not errors, (posts, errors)
    page.context.close()


def test_quiet_after_the_power_off_waits_then_names_the_light(browser, twin_server):  # noqa: F811
    page, errors, _ = _page(browser, twin_server, battery=reply("powering_off", settle_s=6.0))
    _banner(page, "Powering off")
    _route_battery(page, None)
    text = _banner(page, "wait")
    _not_safe(text)
    # 3.137.C review: through the settle it is "Powering off", never "Shut down" yet.
    status = page.locator("#connection-status .conn-status-label")
    sync_api.expect(status).to_have_text("Powering off", timeout=4000)
    assert "wait" in page.locator("#battery-title").inner_text()
    text = _banner(page, "Now switch off the Rover", timeout=12000)
    assert "light" in text and "can't see" in text, text
    assert not jargon_hits(text), text
    # 3.137.C: after its own power-off, Settings says "Shut down", not an alarm.
    sync_api.expect(page.locator("#connection-status .conn-status-label")).to_have_text(
        "Shut down", timeout=3000)
    _battery_shot(page, "shutdown-safe-390.png")
    page.click('.tab-btn[data-tab="home"]')
    sync_api.expect(page.locator("#header-conn-text")).to_have_text("Shut down")
    assert "quiet" not in (page.locator("#header-conn-dot").get_attribute("class") or "")
    assert not errors, errors
    page.context.close()


def test_a_reload_keeps_what_it_knew(browser, twin_server):  # noqa: F811
    """And, 3.137.C review: with the board off its connect() fails, yet the
    header says "Shut down" (not a red "Not connected"); when the robot is
    back, the page reconnects by itself."""
    page, errors, _ = _page(browser, twin_server, battery=reply("powering_off", settle_s=1.0))
    _banner(page, "Powering off")
    _route_battery(page, None)
    _banner(page, "Now switch off the Rover", timeout=8000)
    page.route("**/frame", lambda route: route.abort())
    page.reload(wait_until="networkidle")
    _banner(page, "Now switch off the Rover", timeout=8000)
    page.click('.tab-btn[data-tab="home"]')
    sync_api.expect(page.locator("#header-conn-text")).to_have_text("Shut down", timeout=8000)
    page.unroute("**/frame")
    _route_battery(page, IDLE)                 # switched back on: a fresh boot
    sync_api.expect(page.locator("#header-conn-text")).to_have_text("Connected", timeout=20000)
    sync_api.expect(page.locator("#battery-banner")).to_be_hidden()
    assert not errors, errors
    page.context.close()


def test_quiet_before_the_power_off_says_it_cannot_know(browser, twin_server):  # noqa: F811
    page, errors, _ = _page(browser, twin_server, battery=reply("stopping", settle_s=1.0))
    _banner(page, "don't switch the Rover off")
    _route_battery(page, None)
    text = _banner(page, "Can't tell")
    assert "light" in text, text
    page.wait_for_timeout(2500)      # well past settle_s: time proves nothing here
    text = page.locator("#battery-banner").inner_text()
    assert "Can't tell" in text, text
    _not_safe(text)
    _battery_shot(page, "shutdown-unknown-390.png")
    assert not errors, errors
    page.context.close()


def test_a_failed_power_off_says_it_is_still_on(browser, twin_server):  # noqa: F811
    page, errors, _ = _page(browser, twin_server, battery=reply("failed"))
    text = _banner(page, "couldn't power itself off")
    assert "still on" in text and "without a clean shutdown" in text, text
    _not_safe(text)
    assert not jargon_hits(text), text
    _battery_shot(page, "shutdown-failed-390.png")
    assert not errors, errors
    page.context.close()


def test_the_stub_says_to_press_the_power_button_then_sees_it_go_quiet(browser, twin_server):  # noqa: F811
    """3.232 criteria 1-2: the stub's robot is still on (the board runs
    `mode: sim` and is a real computer), so the card says what to do, then
    changes once the power button has been pressed and the robot is quiet."""
    page, errors, _ = _page(browser, twin_server, battery=reply("stub"))
    text = _banner(page, "switch the Rover off")
    assert "still on" in text and "simulator" not in text.lower(), text
    _not_safe(text)
    assert not jargon_hits(text), text
    _battery_shot(page, "shutdown-stub-390.png")
    _route_battery(page, None)
    text = _banner(page, "stopped answering")
    assert "light" in text, text
    _not_safe(text)
    assert not jargon_hits(text), text
    _battery_shot(page, "shutdown-gone-390.png")
    assert not errors, errors
    page.context.close()


def test_one_dropped_request_does_not_flip_the_stub(browser, twin_server):  # noqa: F811
    """3.232 review: one miss over a tunnel flipped "switch the Rover off"
    to "stopped answering" and back; the card counts two, as the header.
    The title is sampled from the drop until a later answer has landed."""
    page, errors, _ = _page(browser, twin_server, battery=reply("stub"))
    _banner(page, "switch the Rover off")
    seen = {"dropped": False, "served_after": 0}
    page.unroute("**/battery")

    def handle(route):
        if not seen["dropped"]:
            seen["dropped"] = True
            route.abort()
            return
        seen["served_after"] += 1
        route.fulfill(status=200, content_type="application/json", body=_json(reply("stub")))
    page.route("**/battery", handle)
    titles = []
    for _ in range(120):                      # up to ~6 s
        titles.append(page.locator("#battery-title").inner_text())
        if seen["served_after"] >= 2:         # a second answer after the drop
            break
        page.wait_for_timeout(50)
    assert seen["dropped"] and seen["served_after"] >= 2, seen
    assert all("switch the Rover off" in x for x in titles), set(titles)
    assert not errors, errors
    page.context.close()


# 3.232.B: the live failure (an iPhone, the board powered off) was a card that
# never turned. Every test above makes the dead robot's request FAIL; a robot
# that goes away mid-request may instead leave it hanging.
QUIET_WITHIN_S = 8.0      # the amended bar after a stub shutdown, written before the run
HEADER_QUIET_WITHIN_S = 15.0   # a connected robot, no shutdown (review)

NEVER_SETTLES = """() => {
  const real = window.fetch;
  window.fetch = function (url, opts) {
    if (String(url).indexOf('/battery') >= 0) return new Promise(function () {});
    return real.call(this, url, opts);
  };
}"""


def _sees_it_go_quiet_within(page, t0):
    """The stub card and the header both say so within the bar of `t0`."""
    _banner(page, "stopped answering", timeout=int(QUIET_WITHIN_S * 1000) + 1000)
    took = time.monotonic() - t0
    assert took <= QUIET_WITHIN_S, took
    page.click('.tab-btn[data-tab="home"]')     # Settings hides the header's robot
    sync_api.expect(page.locator("#header-conn-text")).to_have_text(
        "Not answering", timeout=500)
    return took


def test_the_stub_turns_when_its_requests_hang(browser, twin_server):  # noqa: F811
    """3.232.B: the robot gone, its requests answered by nothing at all (the
    page's own limit ends each); the card and header still turn."""
    page, errors, _ = _page(browser, twin_server, battery=reply("stub"))
    _banner(page, "switch the Rover off")
    t0 = time.monotonic()
    page.unroute("**/battery")
    page.route("**/battery", lambda route: None)     # never answered
    print("quiet after %.1f s" % _sees_it_go_quiet_within(page, t0))
    assert not errors, errors
    page.context.close()


def test_the_stub_turns_when_a_request_never_settles(browser, twin_server):  # noqa: F811
    """3.232.B: a phone resumed with a request to a dead host in flight may
    never settle it, even when it is aborted. The poll must not wait on it:
    one such request froze the card and the header for good."""
    page, errors, _ = _page(browser, twin_server, battery=reply("stub"))
    _banner(page, "switch the Rover off")
    t0 = time.monotonic()
    page.evaluate(NEVER_SETTLES)
    print("quiet after %.1f s" % _sees_it_go_quiet_within(page, t0))
    _battery_shot(page, "shutdown-gone-hung-390.png")
    assert not errors, errors
    page.context.close()


def test_a_connected_robot_whose_request_never_settles_is_not_answering(browser, twin_server):  # noqa: F811
    """3.232.B review: the header's own path (no shutdown, the 3 s limit)
    must not freeze on a request that never settles either."""
    page, errors, _ = _page(browser, twin_server)
    sync_api.expect(_robot_status(page)).to_have_text("Connected", timeout=6000)
    t0 = time.monotonic()
    page.evaluate(NEVER_SETTLES)
    sync_api.expect(_robot_status(page)).to_have_text(
        "Not answering", timeout=int(HEADER_QUIET_WITHIN_S * 1000) + 1000)
    took = time.monotonic() - t0
    assert took <= HEADER_QUIET_WITHIN_S, took
    print("not answering after %.1f s" % took)
    page.click('.tab-btn[data-tab="home"]')
    sync_api.expect(page.locator("#header-conn-text")).to_have_text("Not answering")
    assert not errors, errors
    page.context.close()


def test_a_robot_back_after_requests_that_never_settled_is_heard(browser, twin_server):  # noqa: F811
    """3.232.B Thermos: requests left unsettled are capped; the cap must lapse,
    or a robot that comes back is never asked again and reads "Not
    answering" until a reload."""
    page, errors, _ = _page(browser, twin_server)
    sync_api.expect(_robot_status(page)).to_have_text("Connected", timeout=6000)
    page.evaluate("""() => {
      window.__realFetch = window.fetch;
      window.fetch = function (url, opts) {
        if (String(url).indexOf('/battery') >= 0) return new Promise(function () {});
        return window.__realFetch.call(this, url, opts);
      };
    }""")
    sync_api.expect(_robot_status(page)).to_have_text("Not answering", timeout=16000)
    page.wait_for_timeout(9000)                       # past the cap: two left unsettled
    page.evaluate("() => { window.fetch = window.__realFetch; }")
    sync_api.expect(_robot_status(page)).to_have_text("Connected", timeout=30000)
    assert not errors, errors
    page.context.close()


def test_a_failed_power_off_gone_quiet_still_says_it_is_on(browser, twin_server):  # noqa: F811
    """3.232 review: a failed power-off's robot is running; a quiet phone may
    only have lost it, so the card never says "most likely off"."""
    page, errors, _ = _page(browser, twin_server, battery=reply("failed"))
    _banner(page, "couldn't power itself off")
    _route_battery(page, None)
    sync_api.expect(_robot_status(page)).to_have_text("Not answering", timeout=8000)
    text = page.locator("#battery-banner").inner_text()
    assert "couldn't power itself off" in text and "most likely off" not in text, text
    assert not errors, errors
    page.context.close()


def test_a_reload_with_the_robot_off_still_sees_it_go_quiet(browser, twin_server):  # noqa: F811
    """3.232 review: after a reload with the robot off, connect() fails; the
    stub card must still turn to "stopped answering"."""
    page, errors, _ = _page(browser, twin_server, battery=reply("stub"))
    _banner(page, "switch the Rover off")
    _route_battery(page, None)
    page.route("**/frame", lambda route: route.abort())
    page.reload(wait_until="networkidle")
    text = _banner(page, "stopped answering", timeout=10000)
    assert "light" in text, text
    # Thermos: connect() failed, so Settings keeps its own failure words.
    page.click("#btn-settings")
    status = _robot_status(page).inner_text()
    assert status != "Not answering", status
    assert not errors, errors
    page.context.close()


def _robot_status(page):
    return page.locator("#connection-status .conn-status-label")


def test_a_robot_that_stops_answering_says_so_and_comes_back(browser, twin_server):  # noqa: F811
    """3.232 criterion 3: "Connected" was set once, at Connect, and never
    taken back. A tunnel's offline page (HTML, not the robot) is no answer."""
    page, errors, _ = _page(browser, twin_server)
    sync_api.expect(_robot_status(page)).to_have_text("Connected", timeout=6000)
    page.unroute("**/battery")
    page.route("**/battery", lambda route: route.fulfill(
        status=404, content_type="text/html", body="<html>endpoint offline</html>"))
    sync_api.expect(_robot_status(page)).to_have_text("Not answering", timeout=8000)
    detail = page.locator("#connection-status .conn-status-detail").inner_text()
    assert "last answered at" in detail and "switched off" in detail, detail
    _battery_shot(page, "robot-quiet-settings-390.png")
    page.click('.tab-btn[data-tab="home"]')
    sync_api.expect(page.locator("#header-conn-text")).to_have_text("Not answering")
    _battery_shot(page, "robot-quiet-header-390.png")
    _route_battery(page, IDLE)
    sync_api.expect(page.locator("#header-conn-text")).to_have_text("Connected", timeout=20000)
    page.click("#btn-settings")
    sync_api.expect(_robot_status(page)).to_have_text("Connected")
    assert not errors, errors
    page.context.close()


def test_a_reconnect_from_not_answering_says_connecting(browser, twin_server):  # noqa: F811
    """3.232 review: Connect pressed while "Not answering" read "Not
    answering" in the header for the whole attempt."""
    page, errors, _ = _page(browser, twin_server)
    _route_battery(page, None)
    sync_api.expect(_robot_status(page)).to_have_text("Not answering", timeout=8000)
    held = []
    page.route("**/frame", lambda route: held.append(route))      # answered later
    page.click("#btn-connect")
    page.click('.tab-btn[data-tab="home"]')
    sync_api.expect(page.locator("#header-conn-text")).to_have_text("Connecting\u2026",
                                                                   timeout=3000)
    for route in held:
        route.abort()
    assert not errors, errors
    page.context.close()


@pytest.mark.parametrize("status,ctype,body", [
    (401, "application/json", '{"detail": "Missing or invalid x-app-secret header."}'),
    (500, "text/plain; charset=utf-8", "Internal Server Error"),     # Starlette's own
])
def test_a_robot_that_refuses_is_still_answering(browser, twin_server, status, ctype, body):  # noqa: F811
    """3.232 criterion 4: a 401 (a wrong code), or the server's own
    plain-text 500, is the robot answering."""
    page, errors, _ = _page(browser, twin_server)
    page.unroute("**/battery")
    page.route("**/battery", lambda route: route.fulfill(
        status=status, content_type=ctype, body=body))
    page.wait_for_timeout(8000)       # two misses would have shown by now
    sync_api.expect(_robot_status(page)).to_have_text("Connected")
    assert not errors, errors
    page.context.close()


def test_a_fresh_boot_clears_it(browser, twin_server):  # noqa: F811
    page, errors, _ = _page(browser, twin_server, battery=reply("powering_off"))
    _banner(page, "Powering off")
    _route_battery(page, None)
    _banner(page, "wait")
    _route_battery(page, IDLE)
    sync_api.expect(page.locator("#battery-banner")).to_be_hidden(timeout=6000)
    sync_api.expect(page.locator("#btn-shutdown")).to_be_enabled(timeout=3000)
    assert not errors, errors
    page.context.close()


def test_a_reload_during_the_request_does_not_stick(browser, twin_server):  # noqa: F811
    """Review: the phone slept mid-POST. The robot says no shutdown (or a fresh
    boot), and the record saved as still sending must not hold the banner."""
    page, errors, _ = _page(browser, twin_server)
    url = page.input_value("#cfg-server-url")
    page.evaluate("""(url) => localStorage.setItem('vp_shutdown', JSON.stringify({
        url: url, phase: 'stopping', settleS: 30, quietAt: null, confirmed: true,
        sending: true, steps: []}))""", url)
    page.reload(wait_until="networkidle")
    page.click("#btn-settings")
    sync_api.expect(page.locator("#battery-banner")).to_be_hidden(timeout=6000)
    sync_api.expect(page.locator("#btn-shutdown")).to_be_enabled(timeout=3000)
    assert not errors, errors
    page.context.close()


def test_a_tunnel_error_is_not_a_refusal(browser, twin_server):  # noqa: F811
    """Review: a 502 may come after the request reached the robot; the phone
    keeps watching, and then cannot know."""
    page, errors, posts = _page(browser, twin_server, status=502, detail="bad gateway")
    page.click("#btn-shutdown")
    _route_battery(page, None)
    page.click("#btn-shutdown-yes")
    text = _banner(page, "Can't tell")
    _not_safe(text)
    sync_api.expect(page.locator("#shutdown-error")).to_have_text("")
    assert len(posts) == 1 and not errors, (posts, errors)
    page.context.close()


@pytest.mark.parametrize("status,detail,words", [
    (401, "Missing or invalid x-app-secret header.", "access code"),
    (403, "shutdown_no_secret: set APP_SHARED_SECRET on this robot", "access code"),
    # 3.292 B: 3.268's window -- the server is already going down.
    (409, "server_restarting: the robot server is shutting down -- ask again once it is back", "restarting"),
])
def test_a_refused_request_says_why_and_the_button_stays(browser, twin_server, status, detail, words):  # noqa: F811
    page, errors, posts = _page(browser, twin_server, status=status, detail=detail)
    _shut_down(page)
    err = page.locator("#shutdown-error")
    sync_api.expect(err).to_contain_text(words, timeout=4000)
    assert not jargon_hits(err.inner_text()), err.inner_text()
    sync_api.expect(page.locator("#battery-banner")).to_be_hidden()
    sync_api.expect(page.locator("#btn-shutdown")).to_be_enabled()
    assert len(posts) == 1 and json.loads(posts[0]) == {}, posts
    assert "409" not in err.inner_text() and "error" not in err.inner_text().lower(), err.inner_text()
    if status == 409:
        page.screenshot(path=os.path.join(os.environ.get("UI_SHOTS", "/tmp"), "shutdown-restarting-390.png"))
    page.context.close()


# 3.399.O: the question opens below Shut down, which can sit just above the
# tab bar: the page must bring all of it into view, or Yes is under the bar.
_BARS_TOP = """() => Math.min(...['.tab-bar', '#stop-bar']
    .map(s => document.querySelector(s))
    .filter(e => !e.hidden).map(e => e.getBoundingClientRect().top))"""


def _settled_settings(browser, twin_server, height, stop_bar):  # noqa: F811
    page, errors, posts = _page(browser, twin_server, answer=reply("stopping")["ladder"]["request"])
    page.set_viewport_size({"width": 390, "height": height})
    if stop_bar:      # someone holds the robot, so the STOP bar shows
        health = page.request.get(twin_server + "/health").json()
        health["authority_holder"] = "brain"
        page.route("**/health", lambda route: route.fulfill(
            status=200, content_type="application/json", body=_json(health)))
        sync_api.expect(page.locator("#stop-bar")).to_be_visible(timeout=20000)
    page.wait_for_timeout(1000)     # past the tab's 250 ms opening fade
    return page, errors, posts


@pytest.mark.parametrize("stop_bar", [False, True], ids=["tab-bar", "stop-bar"])
@pytest.mark.parametrize("height", [844, 664])
def test_the_question_opens_above_the_bars(browser, twin_server, height, stop_bar):  # noqa: F811
    page, errors, posts = _settled_settings(browser, twin_server, height, stop_bar)
    # Shut down sits just above the bars, as it does unscrolled at 844.
    page.evaluate("""(top) => window.scrollBy(0,
        document.getElementById('btn-shutdown').getBoundingClientRect().bottom - top + 4)""",
                  page.evaluate(_BARS_TOP))
    page.click("#btn-shutdown")
    sync_api.expect(page.locator("#shutdown-confirm")).to_be_visible()
    _route_battery(page, reply("stopping"))
    top = page.evaluate(_BARS_TOP)
    for sel in ("#shutdown-confirm", "#btn-shutdown-yes", "#btn-shutdown-cancel"):
        box = page.locator(sel).bounding_box()
        assert box["y"] >= 0 and box["y"] + box["height"] <= top + 0.5, (sel, box, top)
    yes = page.locator("#btn-shutdown-yes").bounding_box()
    x, y = yes["x"] + yes["width"] / 2, yes["y"] + yes["height"] / 2
    assert page.evaluate("([x, y]) => (document.elementFromPoint(x, y) || {}).id",
                         [x, y]) == "btn-shutdown-yes"
    page.mouse.dblclick(x, y)
    page.wait_for_timeout(500)
    assert len(posts) == 1 and not errors, (posts, errors)
    page.context.close()


def test_a_question_already_in_view_leaves_the_page_where_it_is(browser, twin_server):  # noqa: F811
    page, errors, _ = _settled_settings(browser, twin_server, 844, False)
    page.evaluate("() => document.getElementById('btn-shutdown').scrollIntoView({block: 'center'})")
    before = page.evaluate("() => window.scrollY")
    page.click("#btn-shutdown")
    sync_api.expect(page.locator("#shutdown-confirm")).to_be_visible()
    assert page.evaluate("() => window.scrollY") == before and not errors, errors
    page.context.close()


@pytest.mark.parametrize("across,answer", [(0.75, "btn-shutdown-yes"), (0.25, "btn-shutdown-cancel")],
                         ids=["yes", "cancel"])
@pytest.mark.parametrize("height", [844, 664])
def test_a_double_tap_on_shut_down_does_not_answer_the_question(browser, twin_server, height,  # noqa: F811
                                                                across, answer):
    """3.399.O review: the scroll puts Yes where Shut down was, so the second
    tap of a double tap would power the robot off with the question unread."""
    page, errors, posts = _settled_settings(browser, twin_server, height, False)
    page.evaluate("""(top) => window.scrollBy(0,
        document.getElementById('btn-shutdown').getBoundingClientRect().bottom - top + 4)""",
                  page.evaluate(_BARS_TOP))
    button = page.locator("#btn-shutdown").bounding_box()
    x, y = button["x"] + button["width"] * across, button["y"] + button["height"] / 2
    _route_battery(page, reply("stopping"))
    page.mouse.dblclick(x, y)
    page.wait_for_timeout(500)
    at_finger = page.evaluate("([x, y]) => (document.elementFromPoint(x, y) || {}).id", [x, y])
    assert posts == [], posts
    sync_api.expect(page.locator("#shutdown-confirm")).to_be_visible()
    assert at_finger == answer, at_finger          # the case is the real one
    page.wait_for_timeout(300)
    page.mouse.click(x, y)                      # read, then answered: it counts
    page.wait_for_timeout(500)
    sync_api.expect(page.locator("#shutdown-confirm")).to_be_hidden()
    assert len(posts) == (answer == "btn-shutdown-yes") and not errors, (posts, errors)
    page.context.close()
