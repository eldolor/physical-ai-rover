# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AB and 3.399.AC: a Stop goes as the finger lands, once, whatever other
fingers do; and a search that runs comes before the cancel of a start that waits
(docs/plans/ros-alignment/3.399-twin-ux.md, "3.399.AB and 3.399.AC: the design and
bars"; each test names its bar). B1 is in tests/test_ui_second_tap_3399.py, whose
scene and helpers these are, and B7 in tests/test_ui_dpad_hold.py and
tests/test_ui_joystick_3335.py. Judged by the requests the page sends.
"""
import json
import time
import urllib.request

import pytest

pytest.importorskip("playwright")

from tests.test_ui import browser, free_port, twin_server  # noqa: F401,E402
from tests.test_ui_drive_via_brain_3399 import RECORD  # noqa: E402
from tests.test_ui_second_tap_3399 import (  # noqa: E402
    BAR, CODE, DRIVE_STOP, GOAL, MAP, MS, MST, PIN, S, WAS_STOP, WATCH, Fingers, Page, Scene, _status, driven,
    end, expect, fail_once, no_driver, other_phone_stops, pytest_generate_tests, quiet, searching, shot, slam)  # noqa: F401
from tests.test_ui_stop_mark_3399 import models, servers  # noqa: F401,E402
from tests.test_ui_twin_status_3399 import START, home  # noqa: F401,E402

PAD_STOP, CLOSE = "#btn-stop", "#btn-guidance-close"
SLID = "Your finger was on STOP"
DRIVES = (PAD_STOP, DRIVE_STOP)            # they ask the robot alone
FIVE = [PAD_STOP, DRIVE_STOP, BAR, START, CLOSE]
NAMES = {PAD_STOP: "drive", DRIVE_STOP: "joystick", BAR: "stop-bar", START: "home", CLOSE: "close", RECORD: "record"}


def ids(stop):
    return NAMES[stop]


def once(stop):
    return (0, 1, 0 if stop in DRIVES else 1)


def buttons_drive(p):
    """A robot with no wheel geometry: the D-pad stands in for the joystick."""
    p.page.route(p.s.robot + "/wheels", quiet(lambda r: r.fulfill(status=404, json={"detail": "Not Found"})
                                              if r.request.method == "GET" else r.continue_()))
    p.page.reload(wait_until="load")
    p.page.evaluate(WATCH)
    expect(p.page.locator(START)).to_have_text("Stop", timeout=20000)
    p.forget()                     # it showed Start until its first status: no end of a search


def on(home, servers, stop):  # noqa: F811
    """A search under way, with this Stop control on the screen."""
    p = searching(home, servers, "drive" if stop in (CLOSE, RECORD) else "find")
    if stop == PAD_STOP:
        buttons_drive(p)
    if stop in (PAD_STOP, DRIVE_STOP, BAR):
        p.page.click("#tab-btn-drive")
    if stop != RECORD:                     # under the camera view: a keyboard reaches it
        expect(p.page.locator(stop)).to_be_visible(timeout=15000)
    expect(p.page.locator(stop)).to_be_enabled(timeout=15000)
    p.page.wait_for_timeout(300)
    p.forget()
    return p


class Press:
    """One finger, or the mouse."""

    def __init__(self, p, finger):
        self.p, self.touch = p, Fingers(p.page) if finger == "touch" else None

    def down(self, x, y):
        if self.touch:
            self.touch.down(0, x, y)
        else:
            self.p.page.mouse.move(x, y)
            self.p.page.mouse.down()
        return self.p.page.evaluate("window.downs.at(-1)")

    def up(self):
        self.touch.up(0) if self.touch else self.p.page.mouse.up()


# ---------- B2: on the press, not the lift ----------

@pytest.mark.parametrize("finger", ["touch", "mouse"])
@pytest.mark.parametrize("stop", FIVE, ids=ids)
def test_a_stop_goes_as_the_finger_lands(home, servers, stop, finger):  # noqa: F811
    p = on(home, servers, stop)
    press = Press(p, finger)
    began = press.down(*p.center(stop))
    p.page.wait_for_timeout(1000)
    assert p.count(MST, S, MS) == once(stop), p.sent
    asked = [n["at"] - began for path in (S, MS)[:1 if stop in DRIVES else 2] for n in p.net(path, began)]
    assert max(asked) <= 300, asked
    press.up()
    p.page.wait_for_timeout(4000)
    assert p.count(MST, S, MS) == once(stop), p.sent
    assert _status(p.s.brain)["running"] is False or stop in DRIVES


# ---------- B3: what lies under the finger by the lift ----------

@pytest.mark.parametrize("finger", ["mouse", "touch"])
def test_the_lift_on_start_after_the_presss_stop(home, servers, finger):  # noqa: F811
    p = on(home, servers, START)
    p.page.evaluate(PIN, "btn-brain-mission")
    press = Press(p, finger)
    press.down(*p.center(START))
    p.left("btn-brain-mission")
    press.up()
    p.page.wait_for_timeout(4000)
    assert p.count(MST, S, MS) == (0, 1, 1), p.sent
    assert p.said(WAS_STOP) == []


def test_the_lift_on_the_map_after_the_bars_stop(home, servers):  # noqa: F811
    p = searching(home, servers)
    slam(p)
    expect(p.page.locator(BAR)).to_be_visible(timeout=10000)
    no_driver(p)
    p.page.wait_for_timeout(2500)              # past the next reading
    at = p.center(BAR)
    p.page.evaluate("""([sel, y]) => { const r = document.querySelector(sel).getBoundingClientRect();
        window.scrollBy(0, r.top + r.height / 2 - y); }""", [MAP, at[1]])
    p.forget()
    press = Press(p, "touch")
    press.down(*at)
    p.left("bar")
    assert p.page.evaluate("([x, y]) => document.elementFromPoint(x, y).id", list(at)) == "world-map"
    press.up()
    p.page.wait_for_timeout(4000)
    assert p.count(MST, GOAL, S, MS) == (0, 0, 1, 1), p.sent
    assert p.said(WAS_STOP) == []


def test_the_lift_on_record_after_closes_stop(home, servers):  # noqa: F811
    p = on(home, servers, CLOSE)
    x, y = p.center(CLOSE)
    p.page.evaluate("""([x, y]) => { const b = document.getElementById('btn-guidance');
        Object.assign(b.style, {position: 'fixed', left: (x - 60) + 'px', top: (y - 30) + 'px', width: '120px',
                                height: '60px', zIndex: 5}); }""", [x, y])
    press = Press(p, "mouse")
    press.down(x, y)
    p.left("btn-guidance")
    press.up()
    p.page.wait_for_timeout(4000)
    assert p.count(MST, S, MS) == (0, 1, 1), p.sent
    assert p.said(WAS_STOP) == []


# ---------- B4: no press ----------

@pytest.mark.parametrize("how", ["click()", "Enter", "Space"])
@pytest.mark.parametrize("stop", FIVE + [RECORD], ids=ids)
def test_a_stop_with_no_press(home, servers, stop, how):  # noqa: F811
    p = on(home, servers, stop)
    if how == "click()":
        p.page.evaluate("(s) => document.querySelector(s).click()", stop)
    else:
        p.page.focus(stop)
        p.page.keyboard.press(how)
    p.page.wait_for_timeout(3000)
    assert p.count(MST, S, MS) == once(stop), p.sent


@pytest.mark.parametrize("stop", [PAD_STOP, DRIVE_STOP, BAR], ids=ids)
def test_enter_held_is_one_stop(home, servers, stop):  # noqa: F811
    """B4b."""
    p = on(home, servers, stop)
    p.page.focus(stop)
    t0 = time.monotonic()
    p.page.keyboard.down("Enter")
    while time.monotonic() - t0 < 2:
        p.page.wait_for_timeout(33)
        p.page.keyboard.down("Enter")
    p.page.keyboard.up("Enter")
    p.page.wait_for_timeout(1500)
    assert p.count(MST, S) == (0, 1), p.sent


# ---------- B5: a press that becomes a scroll ----------

@pytest.mark.parametrize("stop", FIVE, ids=ids)
def test_a_press_that_scrolls_is_a_stop_and_says_so(home, servers, stop):  # noqa: F811
    p = on(home, servers, stop)
    x, y = p.center(stop)
    f = Fingers(p.page)
    f.down(0, x, y)
    began = p.page.evaluate("window.downs.at(-1)")
    for step in range(1, 11):
        p.page.wait_for_timeout(16)
        f.move(0, x, y - 20 * step)
    f.up(0)
    if stop == PAD_STOP:                       # no scroll begins there
        p.page.wait_for_timeout(3000)
        assert p.said(SLID) == []
    else:
        p.words(SLID, began)
        if stop == START:
            shot(p, "stop-slid-390.png")
        p.page.wait_for_timeout(3000)
    assert p.count(MST, S, MS) == once(stop), p.sent


# ---------- B6: another finger scrolls ----------

@pytest.mark.parametrize("stop", [START, BAR], ids=ids)
def test_a_second_finger_while_the_first_scrolls(home, servers, stop):  # noqa: F811
    p = on(home, servers, stop)
    p.page.evaluate("""() => { window.kinds = []; for (const n of ['pointerdown', 'pointercancel', 'touchstart'])
        window.addEventListener(n, () => window.kinds.push(n), {capture: true, passive: true}); }""")
    f = Fingers(p.page)
    f.down(0, 6, 160)
    for step in range(1, 11):
        p.page.wait_for_timeout(16)
        f.move(0, 6, 160 - 12 * step)
    assert p.page.evaluate("window.kinds.splice(0)")[-1] == "pointercancel", "the page did not take a scroll"
    at = p.center(stop)
    f.tap(1, *at)
    p.page.wait_for_timeout(3000)
    assert p.page.evaluate("window.kinds") == ["touchstart"]       # else this is B1 again
    assert p.count(MST, S, MS) == (0, 1, 1), p.sent
    f.up(0)


# ---------- found in review: a short press, then a STOP, then the lift ----------

@pytest.mark.parametrize("button", ["#btn-forward", "#btn-look-left", "#btn-look-center"],
                         ids=["forward", "look", "center"])
def test_a_short_press_that_lifts_after_a_stop_moves_nothing(home, servers, button):  # noqa: F811
    """The press is no hold yet (300 ms). The STOP is the mouse's: after a second finger
    Chromium gives the first one no click."""
    p = on(home, servers, PAD_STOP)
    p.page.locator(button).scroll_into_view_if_needed()
    moved = []
    p.page.on("request", lambda r: moved.append(r.post_data) if r.method == "POST" and r.url.endswith("/action") else None)
    at, stop, f = p.center(button), p.center(PAD_STOP), Fingers(p.page)
    p.page.evaluate("() => { window.clicks = 0; window.addEventListener('click', () => { window.clicks++; }, true); }")
    f.down(0, *at)
    p.page.mouse.click(*stop)
    p.page.wait_for_timeout(100)
    f.up(0)
    p.page.wait_for_timeout(1500)
    assert p.sent.count(S) == 1 and moved == [], (p.sent, moved)
    assert p.page.evaluate("window.clicks") == 2, "the finger's lift made no click"


def test_a_press_on_the_map_that_lifts_after_a_stop_sends_no_goal(home, servers):  # noqa: F811
    """A tap on the SLAM map sends the robot there. With no Stop between, it does."""
    p = Page(Scene(home, servers, "find", hold=False))
    slam(p, lambda: driven(p))
    p.page.locator(MAP).scroll_into_view_if_needed()
    at, f, stops = p.center(MAP), Fingers(p.page), p.sent.count(S)
    f.down(0, *at)
    p.page.evaluate("(s) => document.querySelector(s).click()", DRIVE_STOP)
    p.page.wait_for_timeout(100)
    f.up(0)
    p.page.wait_for_timeout(1000)
    assert p.count(GOAL, S) == (0, stops + 1), p.sent
    p.page.wait_for_timeout(2100)                      # past the time a tap is meant as a Stop
    f.tap(0, *at)
    p.page.wait_for_timeout(1000)
    assert p.count(GOAL) == (1,), "the next tap sends no goal: the scene proves nothing"


# ---------- B8: two quick taps by touch ----------

@pytest.mark.parametrize("stop,least", [(START, 1), (BAR, 1), (DRIVE_STOP, 2)], ids=["home", "stop-bar", "drive"])
def test_two_quick_taps_by_touch(home, servers, stop, least):  # noqa: F811
    p = on(home, servers, stop)
    if stop == START:
        p.page.evaluate(PIN, "btn-brain-mission")
    x, y = p.center(stop)
    f = Fingers(p.page)
    f.tap(0, x, y)
    first = p.page.evaluate("window.downs.at(-1)")
    p.press_at(first, 150, lambda: f.tap(0, x, y), late=150)
    p.page.wait_for_timeout(4000)
    assert p.sent.count(MST) == 0 and p.sent.count(S) >= least, p.sent


# ---------- B9: no Stop meant ----------

CANCELS = "() => { window.cancels = 0; window.addEventListener('pointercancel', () => { window.cancels++; }, true); }"


def scrolled(p):
    """The browser took the finger for a scroll."""
    assert p.page.evaluate("window.cancels") == 1, "the browser took no scroll: the scene proves nothing"


def ready_to_start(home, servers):  # noqa: F811
    """The search has ended long ago, and the button says Start."""
    p = searching(home, servers)
    since = end(p, "elsewhere")
    p.page.wait_for_function("(t) => performance.now() >= t", arg=since + 2100)
    p.forget()
    return p


def test_a_finger_down_on_start_that_scrolls(home, servers):  # noqa: F811
    p = ready_to_start(home, servers)
    x, y = p.center(START)
    f = Fingers(p.page)
    p.page.evaluate(CANCELS)
    f.down(0, x, y)
    p.page.wait_for_timeout(1000)
    for step in range(1, 11):
        f.move(0, x, y - 20 * step)
        p.page.wait_for_timeout(16)
    f.up(0)
    p.page.wait_for_timeout(2000)
    scrolled(p)
    assert p.sent == [] and p.said(SLID) == []


def test_a_scroll_that_begins_beside_stop(home, servers):  # noqa: F811
    p = on(home, servers, START)
    p.page.evaluate(PIN, "btn-brain-mission")      # the page above it may grow
    b = p.page.locator(START).bounding_box()
    x, y = b["x"] + b["width"] / 2, b["y"] - 24       # Chromium gives the button a finger up to 8 px off it
    f = Fingers(p.page)
    p.page.evaluate(CANCELS)
    f.down(0, x, y)
    for step in range(1, 11):
        f.move(0, x, y + 10 * step)            # over the button
        p.page.wait_for_timeout(16)
    f.up(0)
    p.page.wait_for_timeout(2000)
    scrolled(p)
    assert p.sent == [], p.sent


def test_the_mouses_right_button_on_stop(home, servers):  # noqa: F811
    p = on(home, servers, DRIVE_STOP)
    p.page.mouse.click(*p.center(DRIVE_STOP), button="right")
    p.page.wait_for_timeout(2000)
    assert p.sent == [], p.sent


@pytest.mark.parametrize("stop,neighbor", [(START, "#brain-target"), (BAR, "#tab-btn-record")], ids=["search-box", "tab"])
def test_a_tap_on_a_stops_neighbor(home, servers, stop, neighbor):  # noqa: F811
    """At its edge nearest the Stop (M155)."""
    p = on(home, servers, stop)
    a, b = p.page.locator(stop).bounding_box(), p.page.locator(neighbor).bounding_box()
    if stop == START:
        assert b["x"] + b["width"] <= a["x"]
        x, y = b["x"] + b["width"] - 1, b["y"] + b["height"] / 2
    else:
        assert a["y"] + a["height"] <= b["y"]
        x, y = b["x"] + b["width"] / 2, b["y"] + 1
    p.page.evaluate("() => window.addEventListener('pointerdown', (e) => { window.hit = '#' + e.target.id; }, true)")
    assert p.page.evaluate("([x, y]) => '#' + document.elementFromPoint(x, y).id", [x, y]) == neighbor
    Fingers(p.page).tap(0, x, y)
    p.page.wait_for_timeout(2000)
    assert p.page.evaluate("window.hit") == neighbor
    assert p.sent == [], p.sent
    if stop == BAR:
        expect(p.page.locator(neighbor)).to_have_attribute("aria-selected", "true")


def test_a_tap_on_start_starts_at_the_lift(home, servers):  # noqa: F811
    p = ready_to_start(home, servers)
    press = Press(p, "touch")
    press.down(*p.center(START))
    p.page.wait_for_timeout(500)
    assert p.sent == [], p.sent
    press.up()
    p.page.wait_for_timeout(4000)
    assert p.count(MST, S, MS) == (1, 0, 0), p.sent


# ---------- B11: a fault before the requests have gone ----------

THROW = """([at, times]) => {
  window.thrown = 0;
  const once = () => { if (window.thrown >= times) return; window.thrown++; throw new Error('planted'); };
  if (at === 'handler') { const real = crypto.getRandomValues.bind(crypto);
    crypto.getRandomValues = (a) => { once(); return real(a); }; return; }
  const real = window.fetch;
  window.fetch = (url, o) => { if (o && o.method === 'POST' && new URL(url, location.href).pathname === at) once();
    return real(url, o); };
}"""


@pytest.mark.parametrize("stop,at", [(START, "handler"), (BAR, "handler"), (DRIVE_STOP, "handler"), (START, S), (START, MS),
                                     (BAR, S), (BAR, MS), (CLOSE, MS)],
                         ids=["home", "stop-bar", "joystick", "home-stop", "home-mission-stop",
                              "stop-bar-stop", "stop-bar-mission-stop", "close-mission-stop"])
def test_a_press_whose_handler_throws_stops_as_it_lifts(home, servers, stop, at):  # noqa: F811
    p = on(home, servers, stop)
    p.page.evaluate(THROW, [at, 1])
    press = Press(p, "mouse")
    press.down(*p.center(stop))
    p.page.wait_for_timeout(300)
    assert p.page.evaluate("window.thrown"), "the press did not act, or the fault was not planted"
    assert at not in p.sent, p.sent
    if at == "handler":                        # else the request that did not throw has gone
        assert p.sent == [], p.sent
        assert p.page.errors.pop() == "planted"
    press.up()
    p.page.wait_for_timeout(3000)
    assert p.sent.count(S) >= 1 and p.sent.count(MST) == 0, p.sent
    if stop not in DRIVES:
        assert p.sent.count(MS) >= 1, p.sent
    assert _status(p.s.brain)["running"] is False


@pytest.mark.parametrize("stop,at", [(START, "handler"), (CLOSE, MS)], ids=["home", "close-mission-stop"])
def test_a_press_and_a_lift_that_throw_leave_the_stop_to_the_click(home, servers, stop, at):  # noqa: F811
    """Home's button is still a Stop then. Close has gone with the camera's view, and
    its click lands on what lies under it."""
    p = on(home, servers, stop)
    p.page.evaluate(THROW, [at, 2])
    press = Press(p, "mouse")
    press.down(*p.center(stop))
    p.page.wait_for_timeout(300)
    assert at not in p.sent and p.page.evaluate("window.thrown") == 1, p.sent
    press.up()
    p.page.wait_for_timeout(3000)
    assert p.page.evaluate("window.thrown") == 2, "the lift did not try"
    if at == "handler":
        assert [p.page.errors.pop() for _ in range(2)] == ["planted"] * 2
        assert p.count(MST, S, MS) == (0, 1, 1), p.sent
    assert p.sent.count(MST) == 0 and p.sent.count(S) >= 1 and p.sent.count(MS) == 1, p.sent
    assert _status(p.s.brain)["running"] is False


def test_the_bar_stays_on_while_a_stop_has_not_gone(home, servers):  # noqa: F811
    """A key has no lift that tries again. The robot's request meets the fault, and the
    autopilot is slow: a second Enter, inside the 4 s that the bar can be off, stops."""
    p = on(home, servers, BAR)
    p.page.evaluate(THROW, [S, 1])
    held = []
    p.page.route(p.s.brain + MS, quiet(lambda r: held.append(r) if r.request.method == "POST" else r.fallback()))
    p.page.locator(BAR).focus()
    p.page.keyboard.press("Enter")
    p.page.wait_for_timeout(500)
    assert p.page.evaluate("window.thrown") == 1 and S not in p.sent and held, p.sent
    p.page.locator(BAR).press("Enter", timeout=1000)
    p.page.wait_for_timeout(500)
    assert p.sent.count(S) == 1, p.sent


def test_a_second_finger_whose_press_throws_stops_as_it_lifts(home, servers):  # noqa: F811
    """It has no click. Its `pointerdown` and its `touchstart` both meet the fault."""
    p = on(home, servers, BAR)
    f = Fingers(p.page)
    f.down(0, *p.center("#joystick"))
    p.page.wait_for_timeout(200)
    p.forget()
    p.page.evaluate(THROW, ["handler", 2])
    f.down(1, *p.center(BAR))
    p.page.wait_for_timeout(300)
    assert p.sent == [] and p.page.evaluate("window.thrown") == 2, p.sent
    assert [p.page.errors.pop() for _ in range(2)] == ["planted"] * 2
    f.up(1)
    p.page.wait_for_timeout(3000)
    assert p.count(MST, S, MS) == (0, 1, 1), p.sent
    assert _status(p.s.brain)["running"] is False
    f.up(0)


# ---------- B12: one click dropped for one press ----------

@pytest.mark.parametrize("how", ["click()", "no pointer"])
def test_a_click_with_no_press_after_a_tap_stops_too(home, servers, how):  # noqa: F811
    p = on(home, servers, DRIVE_STOP)
    p.tap(DRIVE_STOP)
    p.page.evaluate("""([sel, how]) => { const b = document.querySelector(sel);
        if (how === 'click()') b.click(); else b.dispatchEvent(new MouseEvent('click', {bubbles: true, detail: 1})); }""",
                    [DRIVE_STOP, how])
    p.page.wait_for_timeout(1500)
    assert p.count(MST, S) == (0, 2), p.sent


# ---------- 3.399.AC: a start that waits, and another phone's search ----------

# Which reads of the robot's /health are the waiting start's own, not the page's every 2 s.
HOLDER = """() => { window.holder = 0; Error.stackTraceLimit = 50; const real = window.fetch;
  window.fetch = (url, o) => { if (String(url).endsWith('/health') && /personHolder/.test(new Error().stack)) window.holder++;
    return real(url, o); }; }"""
LOOK = "() => document.getElementById('btn-brain-mission').textContent"


class Waiting:
    """Home's Start asks who holds the robot. `says`: it already says "Waiting...",
    since a person drives. The robot's next /health is held until `answer()`."""

    def __init__(self, home, servers, says=False, first=lambda p: None):  # noqa: F811
        self.p = p = searching(home, servers)
        first(p)
        self.late, self.health, self.free, self.held = [], [], not says, False
        self.hold_status = False
        p.page.route(p.s.brain + "/mission/status", quiet(self._status))
        since = end(p, "elsewhere")
        self.hold_status = True                    # the page's next look is still out
        p.page.wait_for_function("(t) => performance.now() >= t", arg=since + 2300)
        assert self.late, "no status is out"
        self.held = not says
        p.page.route(p.s.robot + "/health", quiet(self._health))
        p.forget()
        p.page.evaluate(HOLDER)
        p.tap(START)
        if says:
            expect(p.page.locator(START)).to_contain_text("Waiting", timeout=5000)
            self.held = True
        p.page.wait_for_timeout(400)
        assert p.sent == [], p.sent
        assert p.page.evaluate("window.holder"), "the tap started no wait"
        if not says:
            assert self.health, "the start does not wait: no /health is held"

    def _status(self, route):
        self.late.append(route) if self.hold_status else route.fallback()

    def _health(self, route):
        if self.held:
            self.health.append(route)
            return
        body = route.fetch().json()
        if not self.free:
            body["authority_holder"] = "twin-dpad"
        route.fulfill(json=body)

    def another_search(self):
        """Another phone starts a search, and the late status says so."""
        body = json.dumps({"target_object": "unicorn", "policy": "frontier"}).encode()
        urllib.request.urlopen(urllib.request.Request(
            self.p.s.brain + MST, method="POST", data=body,
            headers={"x-app-secret": CODE, "content-type": "application/json"}), timeout=10).read()
        self.hold_status = False
        late, self.late = self.late, []
        for route in late:
            route.fallback()

    def says_stop(self, within=1000):
        self.p.page.wait_for_function("() => document.getElementById('btn-brain-mission').textContent === 'Stop'",
                                      timeout=within)

    def answer(self):
        """/health answers, and says that nobody holds the robot."""
        self.held, self.free = False, True
        out, self.health = self.health, []
        for route in out:
            body = route.fetch().json()
            body["authority_holder"] = None
            route.fulfill(json=body)


def ended(brain):
    end_ = time.monotonic() + 5
    while _status(brain)["running"]:
        assert time.monotonic() < end_, "the search runs on"
        time.sleep(0.05)


def stopped(w, act):
    p = w.p
    p.sent.clear()
    act()
    p.page.wait_for_timeout(1000)
    assert p.count(MST, S, MS) == (0, 1, 1), p.sent
    ended(p.s.brain)
    w.answer()
    p.page.wait_for_timeout(5000)
    assert p.count(MST, S, MS) == (0, 1, 1), p.sent


@pytest.mark.parametrize("by", ["mouse", "second finger", "Enter"])
def test_a_tap_on_stop_while_a_start_waits_is_a_stop(home, servers, by):  # noqa: F811
    """C1."""
    w = Waiting(home, servers)
    p = w.p
    w.another_search()
    w.says_stop()
    if by == "mouse":
        shot(p, "stop-while-a-start-waits-390.png")
        stopped(w, lambda: p.tap(START))
    elif by == "Enter":
        p.page.focus(START)
        stopped(w, lambda: p.page.keyboard.press("Enter"))
    else:
        f = Fingers(p.page)
        f.down(0, 40, 60)
        stopped(w, lambda: f.tap(1, *p.center(START)))
        f.up(0)


def test_waiting_becomes_stop_when_a_search_runs(home, servers):  # noqa: F811
    """C2, and the words' way back."""
    w = Waiting(home, servers, says=True)
    w.another_search()
    w.says_stop()
    stopped(w, lambda: w.p.tap(START))


def test_the_button_says_waiting_again_once_that_search_ends(home, servers):  # noqa: F811
    """Rule 2 of 3.399.AC."""
    w = Waiting(home, servers, says=True)
    w.another_search()
    w.says_stop()
    other_phone_stops(w.p.s.brain)
    expect(w.p.page.locator(START)).to_contain_text("Waiting", timeout=5000)
    w.p.tap(START)
    w.p.page.wait_for_timeout(1000)
    assert w.p.sent == [], w.p.sent


@pytest.mark.parametrize("how", ["tap", "long press"])
def test_waiting_with_no_search_only_cancels(home, servers, how):  # noqa: F811
    """C3."""
    w = Waiting(home, servers, says=True)
    p = w.p
    before = len(p.page.evaluate("window.said"))
    press = Press(p, "touch")
    began = press.down(*p.center(START))
    if how == "long press":
        p.page.wait_for_timeout(1000)
    press.up()
    p.words("Start canceled", began)
    p.page.wait_for_timeout(1000)
    w.answer()
    p.page.wait_for_timeout(3000)
    assert p.sent == [], p.sent
    assert len(p.page.evaluate("window.said")) - before == 1, p.page.evaluate("window.said")


def test_the_canceled_start_leaves_stopping_alone(home, servers):  # noqa: F811
    """C4."""
    w = Waiting(home, servers)
    p, out = w.p, []
    w.another_search()
    w.says_stop()
    p.page.route(p.s.brain + MS, quiet(out.append))
    p.sent.clear()
    p.page.evaluate("""() => { window.texts = []; const b = document.getElementById('btn-brain-mission');
        let pressed = false;             // a status poll redraws the button before the tap too
        window.addEventListener('pointerdown', () => { pressed = true; }, true);
        const note = () => { if (pressed) window.texts.push(b.textContent); };
        window.addEventListener('click', () => setTimeout(note), true);
        new MutationObserver(note).observe(b, {childList: true, subtree: true, characterData: true, attributes: true}); }""")
    p.tap(START)
    p.page.wait_for_timeout(700)
    w.answer()
    p.page.wait_for_timeout(800)
    texts = p.page.evaluate("[...window.texts, document.getElementById('btn-brain-mission').textContent]")
    assert len(texts) > 1 and all("Stopping" in text for text in texts), texts
    p.page.unroute(p.s.brain + MS)
    out[0].fallback()
    expect(p.page.locator(START)).to_have_text("Start", timeout=5000)
    p.page.wait_for_timeout(5000)
    assert p.count(MST, S, MS) == (0, 1, 1), p.sent
    assert _status(p.s.brain)["running"] is False


@pytest.mark.parametrize("stop", [BAR, DRIVE_STOP, PAD_STOP], ids=ids)
def test_the_other_stops_while_a_start_waits(home, servers, stop):  # noqa: F811
    """C5."""
    w = Waiting(home, servers, first=buttons_drive if stop == PAD_STOP else lambda p: None)
    p = w.p
    w.another_search()
    w.says_stop()
    p.page.click("#tab-btn-drive")
    expect(p.page.locator(stop)).to_be_visible(timeout=5000)
    p.sent.clear()
    p.tap(stop)
    p.page.wait_for_timeout(1000)
    assert p.count(MST, S, MS) == once(stop), p.sent
    w.answer()
    p.page.wait_for_timeout(5000)
    assert p.count(MST, S, MS) == once(stop), p.sent


def test_a_wanted_start_after_that_stop(home, servers):  # noqa: F811
    """C6."""
    w = Waiting(home, servers)
    p = w.p
    w.another_search()
    w.says_stop()
    p.page.evaluate("() => { window.left = {}; }")
    p.tap(START)
    since = p.left("btn-brain-mission")
    w.answer()
    p.sent.clear()
    p.press_at(since, 2100, lambda: p.tap(START))
    p.page.wait_for_timeout(4000)
    assert p.count(MST, S, MS) == (1, 0, 0), p.sent


@pytest.mark.parametrize("finger", ["touch", "mouse", "Space"])
def test_waiting_turns_to_stop_under_a_press(home, servers, finger):  # noqa: F811
    """C7 (M153, condition 4)."""
    w = Waiting(home, servers, says=True)
    p = w.p
    press = None if finger == "Space" else Press(p, finger)
    if press:
        press.down(*p.center(START))
    else:
        p.page.focus(START)
        p.page.keyboard.down("Space")
    p.page.wait_for_timeout(200)
    w.another_search()
    w.says_stop(within=3000)
    p.page.wait_for_timeout(200)
    press.up() if press else p.page.keyboard.up("Space")
    p.page.wait_for_timeout(1000)
    w.answer()
    p.page.wait_for_timeout(5000)
    assert p.sent.count(MST) == 0, p.sent
    if not press:
        assert p.count(S, MS) == (1, 1), p.sent


@pytest.mark.parametrize("finger", ["touch", "mouse", "Space"])
def test_the_waiting_start_meets_a_press(home, servers, finger):  # noqa: F811
    """C7: the robot is free while the press on "Waiting..." is down. A finger's and the mouse's
    has canceled the start as it landed, so none goes. A key acts at its lift: the start
    goes under it, and the lift stops that search."""
    w = Waiting(home, servers, says=True)
    p, w.hold_status = w.p, False
    for route in w.late:
        route.fallback()
    press = None if finger == "Space" else Press(p, finger)
    if press:
        press.down(*p.center(START))
    else:
        p.page.focus(START)
        p.page.keyboard.down("Space")
    p.page.wait_for_timeout(200)
    w.answer()
    p.page.wait_for_timeout(1500)
    assert p.count(MST, S, MS) == ((0 if press else 1), 0, 0), p.sent
    press.up() if press else p.page.keyboard.up("Space")
    p.page.wait_for_timeout(5000)
    assert p.count(MST, S, MS) == ((0, 0, 0) if press else (1, 1, 1)), p.sent
    assert _status(p.s.brain)["running"] is False
