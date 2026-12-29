# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AA: a tap meant as a Stop never starts anything, and a person who means
Start gets one (docs/plans/ros-alignment/3.399-twin-ux.md, "3.399.AA's design and
bars"; each test names its bar).

The page is the real one against a live simulator robot server and autopilot.
Each test is judged by the requests the page sends. When a press began is read
from its own event, against the page's own clock. A press outside its window is
`PressMissed`, raised before any request is looked at: that run says nothing
about the page. A missed test runs again here, at most twice (`RunMissedAgain`);
the counted run turns that off and keeps its own rule (at most 2 of 20).
What fails on the page before 3.399.AA: `evaluations/twin-ux-3399/AA/dev-red.txt`.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from urllib.parse import urlsplit

import pytest

pytest.importorskip("playwright")

from _pytest.runner import runtestprotocol  # noqa: E402

from tests.test_ui import _battery_reply, _route_battery, browser, free_port, twin_server  # noqa: F401,E402
from tests.test_ui_drive_via_brain_3399 import RECORD  # noqa: E402
from tests.test_ui_last_seen import ASK_BTN  # noqa: E402
from tests.test_ui_operator_words import jargon_hits  # noqa: E402
from tests.test_ui_stop_mark_3399 import Scene, expect, models, servers  # noqa: F401,E402
from tests.test_ui_twin_status_3399 import CODE, RAW, START, home  # noqa: F401,E402
from tests.test_ui_twin_stuck_3399 import _another, _connected_to, _settings_connect, _status, quiet  # noqa: E402

BAR, GO, DRIVE_STOP, MAP = "#btn-stop-bar", "#btn-last-seen-go", "#btn-joystick-stop", "#world-map"
S, MS, MST, GOAL = "/stop", "/mission/stop", "/mission/start", "/world/goal"
SIZE = {"width": 390, "height": 844}
WAS_STOP = "STOP was here a moment ago"
WAIT_OVER = "That start had already ended"


class PressMissed(Exception):
    """The press did not begin in its window. Not a word about the page."""


AGAIN, ONCE = 2, "PICAR_PRESS_ONCE"     # ONCE set: no test runs again (count_bars.py)


class RunMissedAgain:
    """A test that ends in PressMissed, and in nothing else, runs again from new
    fixtures. Each miss is a warning, which pytest-xdist prints too. Another
    failure, or the miss after the last try, stands."""

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_makereport(self, item, call):
        report = yield
        report.press_missed = call.excinfo is not None and call.excinfo.type is PressMissed
        return report

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_protocol(self, item, nextitem):
        if getattr(item.module, "pytest_generate_tests", None) is not pytest_generate_tests or os.environ.get(ONCE):
            return None
        item.ihook.pytest_runtest_logstart(nodeid=item.nodeid, location=item.location)
        for miss in range(1, AGAIN + 2):
            reports = runtestprotocol(item, log=False, nextitem=nextitem)
            bad = [r for r in reports if r.failed]
            if miss > AGAIN or not bad or not all(r.press_missed for r in bad):
                break
            item.warn(pytest.PytestWarning(f"PressMissed, run again {miss} of {AGAIN}: {item.nodeid}"))
            item._initrequest()             # new fixtures: a new page, new servers
        for report in reports:
            item.ihook.pytest_runtest_logreport(report=report)
        item.ihook.pytest_runtest_logfinish(nodeid=item.nodeid, location=item.location)
        return True


def pytest_generate_tests(metafunc):
    """Called for each test of a module that has it, before any runs: the one place a
    test file can hand pytest a hook."""
    plugins = metafunc.config.pluginmanager
    if not plugins.has_plugin("second-tap-again"):
        plugins.register(RunMissedAgain(), "second-tap-again")


# When a control became Start, or went, by the page's own clock; each press; and
# each request: when it was asked, when its answer (or its failure) came, and
# whether a status said that a search runs.
WATCH = """() => {
  window.left = {}; window.downs = []; window.said = []; window.net = [];
  const real = window.fetch;
  window.fetch = (url, o) => {
    const one = {at: performance.now(), path: new URL(url, location.href).pathname, over: null, running: null};
    window.net.push(one);
    return real(url, o).then((r) => { one.over = performance.now();
      if (one.path === '/mission/status') r.clone().json().then((b) => { one.running = b.running; }, () => {});
      return r; }, (e) => { one.over = performance.now(); throw e; });
  };
  const starts = (id) => { const b = document.getElementById(id);
    return b.textContent === 'Start' && !b.disabled && !b.classList.contains('is-busy'); };
  const was = {};
  const look = () => { for (const id of ['btn-brain-mission', 'btn-guidance']) {
      const now = starts(id); if (now && was[id] === false) window.left[id] = performance.now(); was[id] = now; }
    const bar = document.getElementById('stop-bar').hidden;
    if (bar && was.bar === false) window.left.bar = performance.now(); was.bar = bar; };
  look();
  new MutationObserver(look).observe(document.body, {subtree: true, childList: true, characterData: true,
    attributes: true, attributeFilter: ['hidden', 'class', 'disabled']});
  for (const n of ['pointerdown', 'keydown'])
    window.addEventListener(n, (e) => { if (!e.repeat) window.downs.push(e.timeStamp); }, true);
  const heard = (n) => window.said.push([performance.now(), n.textContent]);
  new MutationObserver((ms) => ms.forEach((m) => { m.addedNodes.forEach((n) => n.nodeType === 1 && n.matches('.toast') && heard(n));
      const t = m.target.closest ? m.target.closest('.toast') : null; if (t) heard(t); }))
    .observe(document.getElementById('toast-stack'), {childList: true, subtree: true});
}"""
PIN = """(id) => { const b = document.getElementById(id), r = b.getBoundingClientRect();
  Object.assign(b.style, {position: 'fixed', left: r.left + 'px', top: r.top + 'px', width: r.width + 'px',
                          height: r.height + 'px', zIndex: 5}); }"""


class Page:
    """A Scene with what these tests read of it."""

    def __init__(self, scene):
        self.s, self.page, self.sent, self.answers = scene, scene.page, [], []
        self.page.set_viewport_size(SIZE)
        self.page.on("request", self._note)
        self.page.on("response", lambda r: self.answers.append((urlsplit(r.url).path, r.status)))
        self.page.evaluate(WATCH)

    def _note(self, r):
        path = urlsplit(r.url).path
        if r.method == "POST" and path in (S, MS, MST, GOAL):
            self.sent.append(path)

    def count(self, *paths):
        return tuple(self.sent.count(p) for p in paths)

    def center(self, sel):
        b = self.page.locator(sel).bounding_box()
        return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2

    def now(self):
        return self.page.evaluate("performance.now()")

    def left(self, what, timeout=20000):
        """Waits until this control has become Start, or the bar has gone; when."""
        self.page.wait_for_function("(w) => window.left[w]", arg=what, timeout=timeout)
        return self.page.evaluate("(w) => window.left[w]", what)

    def forget(self):
        """Only what comes from here on counts."""
        self.sent.clear()
        self.answers.clear()
        self.page.evaluate("() => { window.left = {}; }")

    def press_at(self, since, ms, do, late=400):
        """`do()` presses `ms` after `since`. Its own event says when it began."""
        self.page.wait_for_function("(t) => performance.now() >= t", arg=since + ms, polling=10)
        n = self.page.evaluate("window.downs.length")
        do()
        downs = self.page.evaluate("window.downs")
        gap = downs[n] - since if len(downs) > n else None
        print(f"PRESS asked {ms} began {gap}")
        if gap is None or not ms <= gap <= ms + late:
            raise PressMissed(f"asked for {ms} ms, began at {gap}")
        return since + gap

    def tap(self, sel):
        self.page.mouse.click(*self.center(sel))

    def net(self, path, since):
        return [n for n in self.page.evaluate("window.net") if n["path"] == path and n["at"] >= since]

    def starts_within(self, press, within=1000):
        """Bar 11: no added wait. The first /mission/start after this press."""
        asked = self.net(MST, press)
        assert asked and asked[0]["at"] - press <= within, [n["at"] - press for n in asked]

    def when(self, rx, since, timeout=10000):
        """When the page first said it, after `since`."""
        self.page.wait_for_function("([rx, t]) => window.said.some(([at, w]) => at >= t && new RegExp(rx).test(w))",
                                    arg=[rx, since], timeout=timeout)
        return next(a for a, w in self.page.evaluate("window.said") if a >= since and re.search(rx, w))

    def words(self, rx, since, within=1000):
        """The page says it no later than `within` ms after `since`; in plain words."""
        self.page.wait_for_function("([rx, t]) => window.said.some(([at, w]) => at >= t && new RegExp(rx).test(w))",
                                    arg=[rx, since], timeout=within + 4000)
        at, text = next((a, w) for a, w in self.page.evaluate("window.said") if a >= since and re.search(rx, w))
        assert at - since <= within, (at - since, text)
        assert jargon_hits(text) == [] and not RAW.search(text), text
        return text

    def said(self, rx):
        return [w for _, w in self.page.evaluate("window.said") if re.search(rx, w)]


def other_phone_stops(brain):
    req = urllib.request.Request(brain + MS, method="POST", data=b"", headers={"x-app-secret": CODE})
    urllib.request.urlopen(req, timeout=10).read()


def searching(home, servers, via="find", start=None):  # noqa: F811
    """A search that this page started, under way."""
    s = Scene(home, servers, via, hold=False)
    p = Page(s)
    s.tap_start(wait=False)
    expect(s.page.locator(RECORD if via == "drive" else START)).to_have_text("Stop", timeout=20000)
    if via == "drive":
        expect(s.page.locator("#guide-fullscreen")).to_be_visible()
    s.page.wait_for_timeout(300)
    p.forget()
    return p


def end(p, how, via="find"):
    """The search ends; when the button became Start. "failed": the robot takes the Stop,
    the autopilot's is lost once."""
    button = "btn-guidance" if via == "drive" else "btn-brain-mission"
    if how == "elsewhere":
        other_phone_stops(p.s.brain)
        if via == "drive":             # the walk then waits under the camera view, till the person closes it
            expect(p.page.locator("#btn-guidance-resume")).to_be_visible(timeout=10000)
            p.tap("#btn-guidance-close")
    else:
        if how == "failed":
            fail_once(p)
        if via == "drive":
            p.tap("#btn-guidance-close")
            if how == "failed":        # Start until the autopilot's Stop has failed, then a Stop that stands
                expect(p.page.locator(RECORD)).to_have_text("Stop", timeout=5000)
                p.page.evaluate("() => { delete window.left['btn-guidance']; }")
        else:
            p.tap(START)
    return p.left(button)


def fail_once(p):
    lost = []

    def stop(route):
        if lost:
            route.fallback()
        else:
            lost.append(route)
            route.abort()
    p.page.route(p.s.brain + MS, quiet(stop))


def slam(p, moves=lambda: None):
    """The simulator's map, called a SLAM map, on a robot that takes goals. `moves`: what
    makes the page read the map again, if nothing moves yet."""
    robot = p.s.robot
    grid = json.loads(urllib.request.urlopen(urllib.request.Request(
        robot + "/world/map", headers={"x-app-secret": CODE})).read())
    grid["map_id"] = "slam-test"
    p.page.route(robot + "/world/map", quiet(lambda r: r.fulfill(json=grid)))
    p.page.route(robot + GOAL, quiet(lambda r: r.fulfill(
        json={"accepted": True} if r.request.method == "POST" else {"goal": None})))
    p.page.click("#tab-btn-drive")
    moves()
    p.page.wait_for_function("() => { const r = document.querySelector('.remap-row');"
                             " return r && r.style.display !== 'none'; }", timeout=15000)


def map_under(p, at):
    """Scrolls so that the map lies at `at` on the screen."""
    p.page.evaluate("""([sel, y]) => { const r = document.querySelector(sel).getBoundingClientRect();
        window.scrollBy(0, r.top + r.height / 2 - y); }""", [MAP, at[1]])
    on = p.page.evaluate("([x, y]) => document.elementFromPoint(x, y).id", list(at))
    assert on == "world-map", on


def shot(p, name):
    if folder := os.environ.get("UI_SHOTS"):
        p.page.screenshot(path=f"{folder}/{name}")


# ---------- bar 2: just after the end ----------

@pytest.mark.parametrize("ms", [0, 500, 1500])
@pytest.mark.parametrize("how", ["elsewhere", "own"])
@pytest.mark.parametrize("via", ["find", "survey"])
def test_a_tap_just_after_the_end_is_a_stop(home, servers, via, how, ms):  # noqa: F811
    p = searching(home, servers, via)
    since = end(p, how)
    p.sent.clear()
    began = p.press_at(since, ms, lambda: p.tap(START))
    p.page.wait_for_timeout(4000)
    assert p.count(MST, S, MS) == (0, 1, 1), p.sent
    p.words(WAS_STOP, began)
    if (via, how, ms) == ("find", "elsewhere", 500):
        shot(p, "tap-was-stop-390.png")


# ---------- bar 3: the change comes under the finger ----------

@pytest.mark.parametrize("finger", ["mouse", "touch"])
def test_down_on_stop_up_on_start(home, servers, finger):  # noqa: F811
    p = searching(home, servers)
    p.page.evaluate(PIN, "btn-brain-mission")
    touch = Fingers(p.page) if finger == "touch" else None
    x, y = p.center(START)
    if touch:
        touch.down(0, x, y)
    else:
        p.page.mouse.move(x, y)
        p.page.mouse.down()
    other_phone_stops(p.s.brain)
    p.left("btn-brain-mission")
    if touch:
        touch.up(0)
    else:
        p.page.mouse.up()
    p.page.wait_for_timeout(4000)
    assert p.count(MST, S, MS) == (0, 1, 1), p.sent


def test_down_on_stopping_up_on_start(home, servers):  # noqa: F811
    """A busy button takes no pointer: the press is reported on the field under it."""
    p = searching(home, servers)
    p.page.evaluate(PIN, "btn-brain-mission")
    kept = []
    p.page.route(p.s.brain + MS, quiet(lambda r: r.fallback() if kept else kept.append(r)))
    p.tap(START)
    expect(p.page.locator(START)).to_contain_text("Stopping")
    touch = Fingers(p.page)
    touch.down(0, *p.center(START))
    p.page.wait_for_timeout(100)
    kept[0].continue_()
    p.left("btn-brain-mission")
    p.sent.clear()
    touch.up(0)
    p.page.wait_for_timeout(4000)
    assert p.count(MST, S, MS) == (0, 1, 1), p.sent


class Fingers:
    """More than one finger on the screen, through the browser's own input."""

    def __init__(self, page):
        self.cdp, self.on = page.context.new_cdp_session(page), {}
        self.cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 5})

    def _send(self, kind, on=None):
        self.cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [
            {"x": x, "y": y, "id": i} for i, (x, y) in (self.on if on is None else on).items()]})

    def down(self, i, x, y):
        self.on[i] = (x, y)
        self._send("touchStart")

    def move(self, i, x, y):
        self.on[i] = (x, y)
        self._send("touchMove")

    def up(self, i):
        at = self.on.pop(i)            # a touchEnd names the finger that lifts, or none for the last
        self._send("touchEnd", {i: at} if self.on else {})

    def tap(self, i, x, y):
        self.down(i, x, y)
        self.up(i)


# ---------- bar 4: the keyboard ----------

def test_enter_held_on_stop_is_one_stop(home, servers):  # noqa: F811
    p = searching(home, servers)
    p.page.focus(START)
    t0 = time.monotonic()
    p.page.keyboard.down("Enter")
    while time.monotonic() - t0 < 2:
        p.page.wait_for_timeout(33)
        p.page.keyboard.down("Enter")
    p.page.keyboard.up("Enter")
    p.page.wait_for_timeout(4000)
    assert p.count(MST, S, MS) == (0, 1, 1), p.sent


def test_space_down_on_stop_up_on_start(home, servers):  # noqa: F811
    p = searching(home, servers)
    p.page.focus(START)
    p.page.keyboard.down("Space")
    other_phone_stops(p.s.brain)
    p.left("btn-brain-mission")
    p.page.keyboard.up("Space")
    p.page.wait_for_timeout(4000)
    assert p.count(MST, S, MS) == (0, 1, 1), p.sent


# ---------- bar 5: Record's button, by keyboard ----------

@pytest.mark.parametrize("autopilot", ["answers", "fails once"])
def test_records_button_twice_by_keyboard(home, servers, autopilot):  # noqa: F811
    p = searching(home, servers, "drive")
    if autopilot == "fails once":
        fail_once(p)
    p.page.focus(RECORD)
    p.page.keyboard.press("Enter")
    first = p.page.evaluate("window.downs.at(-1)")
    p.press_at(first, 300, lambda: p.page.keyboard.press("Enter"))
    p.page.wait_for_timeout(5000)
    assert p.count(MST, S, MS) == (0, 2, 2), p.sent
    assert (MS, 200) in p.answers, p.answers
    assert _status(p.s.brain)["running"] is False


# ---------- bar 6: where the STOP bar was ----------

def no_driver(p):
    """The robot names no driver, so that the search alone keeps the bar up. Else a
    reading just after the end may name the autopilot still, and the bar comes back."""
    def nobody(route):
        body = route.fetch().json()
        body["authority_holder"] = None
        route.fulfill(json=body)
    p.page.route(p.s.robot + "/health", quiet(nobody))


def test_a_tap_where_the_stop_bar_was_is_no_goal(home, servers):  # noqa: F811
    p = searching(home, servers)
    slam(p)
    expect(p.page.locator(BAR)).to_be_visible(timeout=10000)
    at = p.center(BAR)
    no_driver(p)
    p.page.wait_for_timeout(2500)              # past the next reading
    p.forget()
    other_phone_stops(p.s.brain)
    since = p.left("bar")
    map_under(p, at)
    began = p.press_at(since, 500, lambda: p.page.mouse.click(*at))
    p.page.wait_for_timeout(2000)
    assert p.count(GOAL, S) == (0, 1), p.sent
    p.words(WAS_STOP, began)


# ---------- bar 6b: guards ----------

def health_held(p):
    """The robot says that a person drives it."""
    def held(route):
        body = route.fetch().json()
        body["authority_holder"] = "twin-dpad"
        route.fulfill(json=body)
    p.page.route(p.s.robot + "/health", quiet(held))


def waiting_gave_up(p, first=lambda p: None):
    """A Start that waits for another driver, until it gives up (10 s); when."""
    health_held(p)
    p.page.fill("#brain-target", "unicorn")
    expect(p.page.locator(START)).to_be_enabled(timeout=15000)
    p.page.wait_for_timeout(300)
    first(p)
    p.forget()
    p.tap(START)
    expect(p.page.locator(START)).to_contain_text("Waiting", timeout=5000)
    since = p.left("btn-brain-mission")
    p.page.unroute(p.s.robot + "/health")
    return since


def ask_where(p):
    """"Where did you last see it?", asked and answered. Whatever the answer, it offers Go check."""
    expect(p.page.locator(ASK_BTN)).to_be_enabled(timeout=5000)
    p.tap(ASK_BTN)
    expect(p.page.locator(GO)).to_be_visible(timeout=3000)


def test_go_check_after_a_wait_gave_up_starts_nothing(home, servers):  # noqa: F811
    p = Page(Scene(home, servers, "find", hold=False))
    since = waiting_gave_up(p, ask_where)

    def press():
        expect(p.page.locator(GO)).to_be_enabled(timeout=100)
        p.tap(GO)
    began = p.press_at(since, 500, press)
    p.words(WAIT_OVER, began)
    p.page.wait_for_timeout(3000)
    assert p.count(MST, S, MS) == (0, 0, 0), p.sent


DPAD = ("forward", "reverse", "left", "right", "stop")


@pytest.mark.parametrize("controls", ["joystick", "buttons"])
@pytest.mark.parametrize("size", [(360, 640), (390, 844), (430, 932), (844, 390), (640, 360)],
                         ids=lambda s: "%dx%d" % s)
def test_no_drive_control_lies_in_the_bars_place(home, servers, size, controls):  # noqa: F811
    s = Scene(home, servers, "find", hold=False)
    if controls == "buttons":
        s.page.route(s.robot + "/wheels", quiet(lambda r: r.fulfill(status=404, json={"detail": "Not Found"})
                                                if r.request.method == "GET" else r.continue_()))
        s.page.reload(wait_until="load")
    p = Page(s)
    p.page.set_viewport_size({"width": size[0], "height": size[1]})
    s.tap_start(wait=False)
    p.page.click("#tab-btn-drive")
    expect(p.page.locator(BAR)).to_be_visible(timeout=20000)
    for control in ["#joystick"] if controls == "joystick" else [f"#btn-{c}" for c in DPAD]:
        expect(p.page.locator(control)).to_be_visible(timeout=5000)
    for banner in (False, True):
        if banner:
            _route_battery(p.page, _battery_reply("low", 10.4))
            expect(p.page.locator("#battery-banner")).to_be_visible(timeout=15000)
        p.page.wait_for_timeout(700)
        met = p.page.evaluate("""() => { const bar = document.getElementById('stop-bar'), out = {};
            const b = document.getElementById('btn-stop-bar').getBoundingClientRect(); bar.style.visibility = 'hidden';
            const top = document.documentElement.scrollHeight - innerHeight;
            for (let s = 0; s <= top; s += 5) { window.scrollTo(0, s);
              for (const fx of [.02, .25, .5, .75, .98]) for (const fy of [.02, .5, .98]) {
                const e = document.elementFromPoint(b.left + b.width * fx, b.top + b.height * fy);
                const c = e && e.closest('#joystick, .dpad button, #btn-joystick-stop, #world-map');
                if (c) out[c.id] = (out[c.id] || 0) + 1; } }
            bar.style.visibility = ''; window.scrollTo(0, 0); return out; }""")
        assert met.pop("world-map", 0) > 0, "the look at the bar's place saw no map: it looks at nothing"
        assert met == {}, (banner, met)


# ---------- bar 7: the robot took the Stop, the autopilot did not ----------

ENDED_TOO = r"The robot has stopped and the search has ended\. Couldn't stop the autopilot"


@pytest.mark.parametrize("again", [START, BAR], ids=["home", "stop-bar"])
def test_a_second_stop_reaches_the_autopilot(home, servers, again):  # noqa: F811
    p = searching(home, servers)
    fail_once(p)
    p.tap(START)
    first = p.page.evaluate("window.downs.at(-1)")
    message = p.when("Couldn't stop", first)
    both = p.when(r"The robot has stopped.*Couldn't stop the autopilot", first)
    later = max(p.net(path, first)[0]["over"] for path in (S, MS))
    text = p.words(r"The robot has stopped.*Couldn't stop the autopilot", first, 5000)
    assert both - later <= 1000, (later, both)
    assert "HTTP" not in text
    shot(p, "robot-stopped-autopilot-not-390.png")
    p.words(ENDED_TOO, first, 5000)
    over = next(n["over"] for n in p.net("/mission/status", first) if n["running"] is False)
    assert p.when(ENDED_TOO, first) - over <= 1000, (over, p.when(ENDED_TOO, first))
    shot(p, "robot-stopped-search-ended-390.png")
    p.sent.clear()
    p.answers.clear()

    def press():
        expect(p.page.locator(again)).to_be_visible(timeout=500)
        p.tap(again)
    p.press_at(message, 3000, press)
    p.page.wait_for_timeout(4000)
    assert p.count(MST, MS) == (0, 1), p.sent
    assert (MS, 200) in p.answers, p.answers
    assert p.sent.count(S) == 1, p.sent


# ---------- bar 8: a cancel, once the wait has given up ----------

def test_a_cancel_after_the_wait_gave_up_starts_nothing(home, servers):  # noqa: F811
    p = Page(Scene(home, servers, "find", hold=False))
    since = waiting_gave_up(p)
    began = p.press_at(since, 500, lambda: p.tap(START))
    p.words(WAIT_OVER, began)
    shot(p, "start-had-ended-390.png")
    p.page.wait_for_timeout(3000)
    assert p.count(MST, S, MS) == (0, 0, 0), p.sent


# ---------- bar 9: a person who means Start gets one ----------

def late_for(how):
    """After a failed Stop the bar gives 7.5 s from the message, which stands 5.2 s
    of them. A press later than this is the test's own lateness, not the page's."""
    return 150 if how == "failed" else 400


def soon_after_the_message(p, how, stop, began):
    if how == "failed":
        message = p.when("Couldn't stop", stop)
        print(f"FAILED STOP: pressed {began - message} after its message")
        assert began - message <= 7500, (began, message)


@pytest.mark.parametrize("via,how", [("find", "elsewhere"), ("find", "own"), ("find", "failed"),
                                     ("survey", "elsewhere"), ("survey", "own"), ("survey", "failed"),
                                     ("drive", "elsewhere"), ("drive", "own"), ("drive", "failed")])
def test_a_wanted_start_goes_after_two_seconds(home, servers, via, how):  # noqa: F811
    p = searching(home, servers, via)
    since = end(p, how, via)
    stop = p.page.evaluate("window.downs.at(-1)")
    button = RECORD if via == "drive" else START
    p.sent.clear()
    began = p.press_at(since, 2100, lambda: p.tap(button), late=late_for(how))
    p.page.wait_for_timeout(5000)
    assert p.count(MST, S, MS) == (1, 0, 0), p.sent
    assert p.said(WAS_STOP) == []
    soon_after_the_message(p, how, stop, began)


@pytest.mark.parametrize("how", ["elsewhere", "own", "failed"])
def test_a_wanted_go_check_goes_after_two_seconds(home, servers, how):  # noqa: F811
    p = searching(home, servers)
    since = end(p, how)
    stop = p.page.evaluate("window.downs.at(-1)")
    ask_where(p)
    p.sent.clear()
    began = p.press_at(since, 2100, lambda: p.tap(GO), late=late_for(how))
    p.page.wait_for_timeout(4000)
    assert p.count(MST, S, MS) == (1, 0, 0), p.sent
    soon_after_the_message(p, how, stop, began)


@pytest.mark.parametrize("how", ["elsewhere", "own", "failed"])
def test_a_wanted_goal_where_the_bar_was_goes_after_two_seconds(home, servers, how):  # noqa: F811
    p = searching(home, servers)
    slam(p)
    at = p.center(BAR)
    no_driver(p)
    p.page.wait_for_timeout(2500)              # past the next reading
    p.forget()
    if how == "elsewhere":
        other_phone_stops(p.s.brain)
    else:
        if how == "failed":
            fail_once(p)
        p.tap(BAR)
    stop = p.page.evaluate("window.downs.at(-1)")
    since = p.left("bar")
    map_under(p, at)
    p.sent.clear()
    began = p.press_at(since, 2100, lambda: p.page.mouse.click(*at), late=late_for(how))
    p.page.wait_for_timeout(1500)
    assert p.page.evaluate("window.left.bar") == since, "the bar came back"
    assert p.count(GOAL, S, MS) == (1, 0, 0), p.sent
    soon_after_the_message(p, how, stop, began)


# ---------- bar 10: too early, told, and then ----------

@pytest.mark.parametrize("via", ["find", "survey"])
def test_a_start_too_early_is_told_and_the_next_one_goes(home, servers, via):  # noqa: F811
    p = searching(home, servers, via)
    since = end(p, "elsewhere")
    p.forget()
    began = p.press_at(since, 500, lambda: p.tap(START))
    p.words(WAS_STOP, began)
    since = p.left("btn-brain-mission")
    assert MST not in p.sent, p.sent
    p.press_at(since, 2100, lambda: p.tap(START))
    p.page.wait_for_timeout(4000)
    assert p.count(MST, S, MS) == (1, 1, 1), p.sent


# ---------- bar 11: no search has just ended ----------

@pytest.mark.parametrize("via", ["find", "survey", "drive"])
def test_the_first_tap_on_a_fresh_page_starts(home, servers, via):  # noqa: F811
    p = Page(Scene(home, servers, via, hold=False))
    p.s.tap_start(wait=False)
    p.page.wait_for_timeout(5000)
    assert p.count(MST, S, MS) == (1, 0, 0), p.sent
    p.starts_within(p.page.evaluate("window.downs.at(-1)"))


def test_a_tap_after_a_refused_start_starts(home, servers):  # noqa: F811
    p = Page(Scene(home, servers, "find", hold=False))
    n = []

    def refuse(route):
        n.append(route)
        route.fulfill(status=409, json={"detail": "the robot is busy"}) if len(n) == 1 else route.fallback()
    p.page.route(p.s.brain + MST, quiet(refuse))
    p.page.fill("#brain-target", "unicorn")
    expect(p.page.locator(START)).to_be_enabled(timeout=15000)
    p.forget()
    p.tap(START)
    since = p.left("btn-brain-mission")
    began = p.press_at(since, 0, lambda: p.tap(START))
    p.page.wait_for_timeout(4000)
    assert p.count(MST, S, MS) == (2, 0, 0), p.sent
    p.starts_within(began)


CLICK = "() => document.getElementById('btn-brain-mission').click()"


def test_a_click_with_no_press_starts(home, servers):  # noqa: F811
    p = Page(Scene(home, servers, "find", hold=False))
    p.page.fill("#brain-target", "unicorn")
    expect(p.page.locator(START)).to_be_enabled(timeout=15000)
    clicked = p.now()
    p.page.evaluate(CLICK)
    p.page.wait_for_timeout(4000)
    assert p.count(MST, S, MS) == (1, 0, 0), p.sent
    p.starts_within(clicked)


# ---------- bar 11b: plain driving ----------

def driven(p):
    """This phone's own drive, let go; when the bar went for good."""
    p.page.click("#tab-btn-drive")
    pad = p.page.locator("#joystick")
    expect(pad).to_have_attribute("aria-disabled", "false", timeout=15000)
    x, y = p.center("#joystick")
    p.page.mouse.move(x, y)
    p.page.mouse.down()
    p.page.mouse.move(x, y - 60, steps=4)
    expect(p.page.locator(BAR)).to_be_visible(timeout=10000)
    p.forget()
    p.page.mouse.up()
    return p.left("bar")


def test_a_start_after_driving_goes(home, servers):  # noqa: F811
    p = Page(Scene(home, servers, "find", hold=False))
    p.page.fill("#brain-target", "unicorn")
    expect(p.page.locator(START)).to_be_enabled(timeout=15000)
    since = driven(p)
    p.page.click("#tab-btn-home")
    p.press_at(since, 500, lambda: p.tap(START))
    p.page.wait_for_timeout(6000)
    assert p.count(MST, S, MS) == (1, 0, 0), p.sent
    assert p.said(WAS_STOP) == []


def test_a_goal_after_driving_goes(home, servers):  # noqa: F811
    p = Page(Scene(home, servers, "find", hold=False))
    slam(p, lambda: driven(p))
    p.page.evaluate("window.scrollTo(0, 0)")
    since = driven(p)
    map_under(p, (195, 400))
    p.press_at(since, 500, lambda: p.page.mouse.click(195, 400))
    p.page.wait_for_timeout(1500)
    assert p.count(GOAL, S, MST) == (1, 0, 0), p.sent
    assert p.said(WAS_STOP) == []


# ---------- bar 11c: an old press judges nothing ----------

@pytest.mark.parametrize("old", ["scroll", "typed"])
def test_an_old_press_does_not_judge_a_later_click(home, servers, old):  # noqa: F811
    p = searching(home, servers)
    if old == "scroll":
        f = Fingers(p.page)
        f.down(0, 100, 600)
        for y in range(590, 380, -20):
            f.move(0, 100, y)
        f.up(0)
    else:
        p.page.click("#tab-btn-record")        # Home's own box is off while a search runs
        p.page.fill("#guidance-target", "")
        p.page.focus("#guidance-target")
        p.page.keyboard.type("red backpack")
        assert p.page.input_value("#guidance-target") == "red backpack"
        assert p.page.evaluate("document.activeElement.id") == "guidance-target"
        p.page.focus("#tab-btn-home")
        p.page.evaluate("() => document.getElementById('tab-btn-home').click()")      # no press of its own
    assert p.count(S, MS) == (0, 0) and _status(p.s.brain)["running"] is True, p.sent
    other_phone_stops(p.s.brain)
    p.left("btn-brain-mission")
    p.page.wait_for_timeout(10000)
    p.sent.clear()
    p.page.evaluate(CLICK)
    p.page.wait_for_timeout(4000)
    assert p.count(MST, S, MS) == (1, 0, 0), p.sent


# ---------- bar 13: a finger at rest, and another pointer ----------

@pytest.mark.parametrize("rests", ["joystick", "home"])
def test_a_resting_finger_is_not_another_ones_press(home, servers, rests):  # noqa: F811
    """The second pointer is the mouse (amended, M147): Chromium sends no click for a second finger."""
    p = searching(home, servers)
    f = Fingers(p.page)
    if rests == "joystick":
        p.page.click("#tab-btn-drive")
        expect(p.page.locator("#joystick")).to_have_attribute("aria-disabled", "false", timeout=15000)
        f.down(0, *p.center("#joystick"))
        stop = DRIVE_STOP
    else:
        f.down(0, 40, 60)
        stop = START
    p.page.wait_for_timeout(200)
    p.tap(stop)
    p.page.wait_for_timeout(1000)
    assert p.count(MST, S) == (0, 1), p.sent
    since = p.left("btn-brain-mission")
    if rests == "joystick":
        p.tap("#tab-btn-home")
        expect(p.page.locator(START)).to_be_visible()
    p.sent.clear()
    p.press_at(since, max(2100, p.now() - since + 50), lambda: p.tap(START))
    p.page.wait_for_timeout(5000)
    assert p.count(MST, S, MS) == (1, 0, 0), p.sent
    f.up(0)


# ---------- 3.399.AB: by touch, with another finger down ----------

class StopNotSent(Exception):
    """Row 3.399.AB's fault, and nothing else, so no other failure hides under its xfail."""


def two_fingers(home, servers, stop):  # noqa: F811
    """One finger down, a second taps the Stop control: (the page, its events, the POSTs)."""
    p = searching(home, servers, "drive" if stop == "#btn-guidance-close" else "find")
    if stop == "#btn-stop":
        p.page.route(p.s.robot + "/wheels", quiet(lambda r: r.fulfill(status=404, json={"detail": "Not Found"})
                                                  if r.request.method == "GET" else r.continue_()))
        p.page.reload(wait_until="load")
        p.page.evaluate(WATCH)
    if stop in ("#btn-stop", DRIVE_STOP, BAR):
        p.page.click("#tab-btn-drive")
        rest = "#btn-forward" if stop == "#btn-stop" else "#joystick"
        expect(p.page.locator(rest)).to_be_visible(timeout=15000)
        if rest == "#joystick":
            expect(p.page.locator(rest)).to_have_attribute("aria-disabled", "false", timeout=15000)
        at = p.center(rest)
    else:
        at = (40, 60) if stop == START else (195, 600)
    expect(p.page.locator(stop)).to_be_visible(timeout=15000)
    expect(p.page.locator(stop)).to_be_enabled(timeout=15000)
    p.page.evaluate("""(sel) => { window.seen = []; const b = document.querySelector(sel);
        for (const n of ['pointerdown', 'pointerup', 'pointercancel', 'click'])
          window.addEventListener(n, (e) => window.seen.push(n + (b.contains(e.target) ? ' on it' : ' elsewhere')), true); }""", stop)
    f = Fingers(p.page)
    f.down(0, *at)
    p.page.wait_for_timeout(200)
    p.sent.clear()
    f.tap(1, *p.center(stop))
    p.page.wait_for_timeout(1500)
    sent, seen = list(p.sent), p.page.evaluate("window.seen")
    f.up(0)
    return p, seen, sent


@pytest.mark.xfail(strict=True, raises=StopNotSent,
                   reason="3.399.AB: by touch, a tap on a Stop control sends nothing while another finger is down")
@pytest.mark.parametrize("stop", ["#btn-stop", DRIVE_STOP, BAR, START, "#btn-guidance-close"],
                         ids=["drive", "joystick", "stop-bar", "home", "close"])
def test_a_second_finger_on_a_stop_stops(home, servers, stop):  # noqa: F811
    """Record's own Stop lies under the camera view while a walk runs: no finger reaches it, so Close stands for both."""
    _, seen, sent = two_fingers(home, servers, stop)
    assert "pointerdown on it" in seen, seen
    if S not in sent:
        raise StopNotSent(f"{seen} sent {sent}")


# ---------- bar 14: two quick taps ----------

@pytest.mark.parametrize("sel,least", [(START, 1), (BAR, 1), (DRIVE_STOP, 2)], ids=["home", "stop-bar", "drive"])
def test_two_quick_taps_on_a_stop(home, servers, sel, least):  # noqa: F811
    """`least`: what dev's page sent for the same taps (evaluations/twin-ux-3399/AA/probe.txt)."""
    p = searching(home, servers)
    if sel == START:
        p.page.evaluate(PIN, "btn-brain-mission")
    else:
        p.page.click("#tab-btn-drive")
        expect(p.page.locator(sel)).to_be_enabled(timeout=15000)
        expect(p.page.locator(sel)).to_be_visible()
    x, y = p.center(sel)
    p.page.mouse.click(x, y)
    first = p.page.evaluate("window.downs.at(-1)")
    p.press_at(first, 150, lambda: p.page.mouse.click(x, y), late=150)
    p.page.wait_for_timeout(4000)
    assert p.sent.count(MST) == 0 and p.sent.count(S) >= least, p.sent


# ---------- found in review: each of these failed on d6ed65725 ----------

def walk_stop_failed(p):
    """Close over Drive via brain, whose Stop the autopilot does not take: Record's stands."""
    fail_once(p)
    p.tap("#btn-guidance-close")
    expect(p.page.locator(RECORD)).to_have_text("Stop", timeout=5000)


def test_another_autopilots_address_ends_the_rule(home, servers):  # noqa: F811
    p = searching(home, servers, "drive")
    url = _another(p.page, p.s.brain, running=False, outcome="idle")
    p.page.route(url + MST, quiet(lambda r: r.fulfill(json={"started": True})))
    p.page.evaluate("() => { document.getElementById('brain-target').value = 'unicorn'; }")
    walk_stop_failed(p)
    p.sent.clear()
    _settings_connect(p.page, "brain", url)
    p.page.click("#tab-btn-home")
    p.page.wait_for_function("() => { const b = document.getElementById('btn-brain-mission');"
                             " return !b.disabled && b.textContent === 'Start'; }", timeout=1500, polling=10)
    p.tap(START)
    p.page.wait_for_timeout(3000)
    assert p.said(WAS_STOP) == [] and p.count(MS) == (0,), p.sent


def test_stop_again_asks_the_autopilot_after_contact_is_lost(home, servers):  # noqa: F811
    """The page said "Tap STOP again": both controls still ask it."""
    for again in (BAR, START):
        p = searching(home, servers)
        p.page.route(p.s.brain + "/**", quiet(lambda r: r.abort()))
        p.tap(START)
        p.page.wait_for_function("() => window.said.some(([, w]) => /Tap STOP again/.test(w))", timeout=5000)
        p.page.wait_for_timeout(1500)
        p.sent.clear()
        expect(p.page.locator(again)).to_be_enabled(timeout=500)
        p.tap(again)
        p.page.wait_for_timeout(500)
        assert p.count(S, MS, MST) == (1, 1, 0), (again, p.sent)
        other_phone_stops(p.s.brain)


def test_a_stop_asked_with_contact_lost_keeps_the_page_from_nothing(home, servers):  # noqa: F811
    """Its request hangs: the page reconnects as always, and says how the search is."""
    p = searching(home, servers)
    p.page.route(p.s.brain + "/**", quiet(lambda r: r.abort()))
    p.tap(START)
    p.page.wait_for_function("() => window.said.some(([, w]) => /Tap STOP again/.test(w))", timeout=5000)
    p.page.wait_for_timeout(1500)
    p.page.unroute(p.s.brain + "/**")
    kept, asked = [], []
    p.page.route(p.s.brain + MS, quiet(kept.append))
    p.tap(BAR)
    expect(p.page.locator("#brain-connection-status")).to_contain_text("Connected", timeout=8000)
    assert len(kept) == 1
    expect(p.page.locator(START)).to_have_text("Start", timeout=8000)      # the robot's Stop ended it
    expect(p.page.locator(START)).to_be_enabled()
    assert "is-busy" not in p.page.locator(START).get_attribute("class")
    p.page.on("request", lambda r: r.method == "GET" and r.url.startswith(p.s.brain)
              and asked.append(urlsplit(r.url).path))
    kept[0].continue_()
    p.page.wait_for_timeout(6000)
    assert 1 <= asked.count("/mission/status") <= 2, asked      # one ping in 5 s


def test_a_newer_failed_stop_keeps_standing(home, servers):  # noqa: F811
    """Close failed, then Home's Stop. The first tap's robot fails late: its words do not take Home's Stop away."""
    p = searching(home, servers, "drive")
    kept = []
    p.page.route(p.s.robot + S, quiet(lambda r: r.fallback() if kept else kept.append(r)))
    p.page.route(p.s.brain + MS, quiet(lambda r: r.abort()))
    p.tap("#btn-guidance-close")
    p.page.click("#tab-btn-home")
    expect(p.page.locator(START)).to_have_text("Stop", timeout=10000)
    expect(p.page.locator(START)).to_be_enabled()
    p.tap(START)
    p.page.wait_for_function("() => window.said.some(([, w]) => /The robot has stopped/.test(w))", timeout=5000)
    p.page.wait_for_timeout(3000)
    expect(p.page.locator(START)).to_have_text("Stop")
    said = p.now()
    p.forget()
    kept[0].fulfill(status=500, json={"detail": "no"}, headers={"access-control-allow-origin": "*"})
    assert p.left("btn-brain-mission") - said >= 5000, "the words showed longer than the Stop"


def test_a_key_on_stopping_is_a_stop(home, servers):  # noqa: F811
    """The search is over by a status, its Stop still unanswered: the button keeps "Stopping..."."""
    p = searching(home, servers)
    kept = []
    p.page.route(p.s.brain + MS, quiet(kept.append))
    p.tap(START)
    p.page.wait_for_timeout(500)
    _settings_connect(p.page, "brain", p.s.brain)          # reads the status
    p.page.wait_for_timeout(1500)
    assert _status(p.s.brain)["running"] is False
    assert p.page.locator(START).inner_text() == "Stopping\u2026"
    p.sent.clear()
    p.page.evaluate("() => { const b = document.getElementById('btn-brain-mission'); b.disabled = false; b.focus(); }")
    p.page.keyboard.press("Enter")
    p.page.wait_for_timeout(500)
    assert p.count(MST, S) == (0, 1), p.sent

def test_where_the_bar_stood_for_a_failed_stop_the_autopilot_is_asked(home, servers):  # noqa: F811
    p = searching(home, servers)
    slam(p)
    at = p.center(BAR)
    fail_once(p)
    p.page.click("#tab-btn-home")
    p.tap(START)
    p.page.wait_for_function("() => window.said.some(([, w]) => /the search has ended/.test(w))", timeout=5000)
    p.page.click("#tab-btn-drive")
    p.forget()
    since = p.left("bar")
    map_under(p, at)
    p.press_at(since, 500, lambda: p.page.mouse.click(*at))
    p.page.wait_for_timeout(1500)
    assert p.count(GOAL, S, MS) == (0, 1, 1), p.sent


def test_a_failed_stop_said_again_stands_again(home, servers):  # noqa: F811
    """The autopilot failed at once, the robot answers after 10 s: "Couldn't stop" comes back, and so does Stop."""
    p = searching(home, servers)
    kept = []
    p.page.route(p.s.robot + S, quiet(lambda r: r.fallback() if kept else kept.append(r)))
    fail_once(p)
    p.tap(START)
    p.page.wait_for_timeout(1000)
    other_phone_stops(p.s.brain)
    p.page.wait_for_timeout(9000)
    expect(p.page.locator(START)).to_have_text("Start")
    p.sent.clear()
    kept[0].continue_()
    expect(p.page.locator(".toast", has_text="Couldn't stop")).to_be_visible(timeout=3000)
    expect(p.page.locator(START)).to_have_text("Stop", timeout=500)
    p.tap(START)
    p.page.wait_for_timeout(1500)
    assert p.count(MST, MS) == (0, 1), p.sent


def test_a_press_outlasts_a_bar_that_comes_back(home, servers):  # noqa: F811
    """The bar goes, comes back and goes again under one press: still a Stop."""
    scene = Scene(home, servers, "find", hold=False)
    # The robot's health every 0.4 s, not every 2 s (4 turns of a 500 ms timer), so
    # that the bar is back in time.
    scene.page.add_init_script("""(() => { const set = window.setInterval;
        window.setInterval = (f, ms, ...a) => ms !== 500 ? set(f, ms, ...a)
          : ((n) => set(() => { if (window.fast || ++n % 5 === 0) f(); }, 100))(0); })();""")
    scene.page.reload(wait_until="load")
    _connected_to(scene.page, scene.brain)
    p = Page(scene)
    slam(p, lambda: driven(p))
    holder = {"is": "twin-dpad"}

    def health(route):
        body = route.fetch().json()
        body["authority_holder"] = holder["is"]
        route.fulfill(json=body)
    p.page.route(p.s.robot + "/health", quiet(health))
    expect(p.page.locator(BAR)).to_be_visible(timeout=5000)
    p.page.wait_for_timeout(500)
    at = p.center(BAR)
    p.page.evaluate("() => { window.fast = true; }")
    p.forget()
    holder["is"] = None
    p.left("bar")
    p.page.mouse.move(*at)
    p.page.mouse.down()
    holder["is"] = "twin-dpad"
    expect(p.page.locator(BAR)).to_be_visible(timeout=5000)
    p.forget()
    holder["is"] = None
    p.left("bar")
    p.sent.clear()
    p.page.mouse.up()
    p.page.wait_for_timeout(1000)
    assert p.count(GOAL, S) == (0, 1), p.sent


def test_the_bars_place_is_where_it_was_over_the_camera(home, servers):  # noqa: F811
    """Over the camera view it is at the screen's foot. Closing the view must not move the place."""
    p = searching(home, servers, "drive")

    no_driver(p)
    p.page.wait_for_timeout(5000)
    expect(p.page.locator(BAR)).to_be_visible()
    p.forget()
    p.tap(BAR)
    since = p.left("bar")
    foot = p.page.evaluate("document.querySelector('.tab-btn').getBoundingClientRect().top")
    p.sent.clear()
    p.press_at(since, 500, lambda: p.page.mouse.click(195, foot - 35))
    p.page.wait_for_timeout(1000)
    assert p.count(S, MS) == (0, 0) and p.said(WAS_STOP) == [], p.sent


def test_a_walks_failed_stop_leaves_a_waiting_start_its_words_and_its_tap_cancels_it(home, servers):  # noqa: F811
    p = searching(home, servers, "drive")
    kept = []

    def lost(route):                   # the first is taken, and its answer never comes
        if kept:
            route.fallback()
        else:
            route.fetch()
            kept.append(route)
    p.page.route(p.s.brain + MS, quiet(lost))
    p.tap("#btn-guidance-close")
    p.page.wait_for_timeout(2300)
    health_held(p)
    p.page.click("#tab-btn-home")
    p.page.fill("#brain-target", "unicorn")
    p.page.wait_for_timeout(600)
    expect(p.page.locator(START)).to_be_enabled(timeout=5000)
    p.tap(START)
    expect(p.page.locator(START)).to_contain_text("Waiting", timeout=5000)
    kept[0].abort()
    p.page.wait_for_function("() => window.said.some(([, w]) => /Couldn't stop the autopilot/.test(w))", timeout=5000)
    p.page.wait_for_timeout(300)
    assert "Waiting" in p.page.locator(START).inner_text()
    p.page.click("#tab-btn-record")
    p.tap(RECORD)
    p.page.wait_for_function("() => window.said.some(([, w]) => /Start canceled/.test(w))", timeout=3000)
    p.page.unroute(p.s.robot + "/health")
    p.page.wait_for_timeout(3000)
    assert p.count(MST) == (0,), p.sent


def test_a_press_from_before_the_bar_is_no_stop(home, servers):  # noqa: F811
    """A finger already on the map when another driver brings the bar up over it."""
    p = Page(Scene(home, servers, "find", hold=False))
    slam(p, lambda: driven(p))
    p.page.wait_for_timeout(2100)
    foot = p.page.evaluate("document.querySelector('.tab-btn').getBoundingClientRect().top")
    spot = (195, foot - 35)
    map_under(p, spot)
    p.page.mouse.move(*spot)
    p.page.mouse.down()
    health_held(p)
    expect(p.page.locator(BAR)).to_be_visible(timeout=5000)
    p.forget()
    p.page.unroute(p.s.robot + "/health")
    p.left("bar")
    p.page.mouse.up()
    p.page.wait_for_timeout(1500)
    assert p.count(S) == (0,) and p.said(WAS_STOP) == [], p.sent


# ---------- the rule itself (js/press.js): the event's time, and a hidden page ----------

IN_PAGE = """async (body) => { const m = await import(new URL('js/press.js', document.baseURI));
  return await (new Function('m', 'return (async () => {' + body + '})()'))(m); }"""
FAKE = """const win = new EventTarget(), doc = new EventTarget(); doc.hidden = false; let t = 5000;
  const now = () => t, presses = m.createPresses(win, doc, now), clock = m.createClock(doc, now);
  const ev = (type, o) => { const e = new Event(type); for (const k in o) Object.defineProperty(e, k, {value: o[k]}); return e; };
  const press = (o) => win.dispatchEvent(ev('pointerdown', Object.assign({pointerId: 1, clientX: 1, clientY: 1}, o)));
  const click = (o) => presses.of(ev('click', Object.assign({pointerId: 1, detail: 1, clientX: 1, clientY: 1}, o)));
"""


@pytest.fixture
def rule(home, servers):  # noqa: F811
    page = home((servers[0], servers[1]))
    return lambda body: page.evaluate(IN_PAGE, FAKE + body)


@pytest.mark.parametrize("stamp", ["undefined", "NaN", "0", "-1", "5001", "1798515269289"])
def test_an_event_time_that_cannot_be_is_the_handlers(rule, stamp):
    """Session management's condition 3: missing, 0 or later than the page's own clock."""
    assert rule(f"press({{timeStamp: {stamp}}}); t = 5200; return click({{timeStamp: 5200}}).at;") == 5000
    assert rule(f"return click({{timeStamp: {stamp}}}).at;") == 5000
    assert rule("press({timeStamp: 4900}); return click({timeStamp: 5000}).at;") == 4900


def test_the_two_seconds_are_one_constant(rule):
    assert rule("return m.STOP_MEANT_MS;") == 2000
    assert rule("clock.start('x'); return [clock.at(5000 + m.STOP_MEANT_MS - 1), clock.at(5000 + m.STOP_MEANT_MS),"
                " clock.at(10)];") == ["x", None, "x"]


def test_a_press_from_before_the_stop_was_there_is_not_for_it(rule):
    assert rule("clock.start('x', 4000); return [clock.at(3999), clock.at(4000)];") == [None, "x"]


def test_a_change_on_a_hidden_page_counts_from_when_it_shows(rule):
    assert rule("doc.hidden = true; clock.start('x'); t = 60000; doc.hidden = false;"
                " doc.dispatchEvent(new Event('visibilitychange')); return clock.at(61000);") == "x"
    assert rule("clock.start('x'); t = 60000; doc.hidden = true; doc.dispatchEvent(new Event('visibilitychange'));"
                " doc.hidden = false; doc.dispatchEvent(new Event('visibilitychange')); return clock.at(61000);") is None


@pytest.mark.parametrize("end", ["win.dispatchEvent(ev('pointercancel', {pointerId: 1}));",
                                 "doc.hidden = true; doc.dispatchEvent(new Event('visibilitychange'));",
                                 "win.dispatchEvent(ev('pointerup', {pointerId: 1})); t += 1001;",
                                 "win.dispatchEvent(ev('pointerup', {pointerId: 1})); click({timeStamp: t});"],
                         ids=["canceled", "hidden", "lifted 1 s ago", "clicked"])
def test_a_press_is_used_up(rule, end):
    """And a click with an ID, or with none (an older WebKit), does not find it."""
    for who in ("", "pointerId: undefined, "):
        assert rule(f"press({{timeStamp: 4000}}); {end} t += 500; const tap = click({{{who}timeStamp: t}});"
                    " return [tap.at === t, tap.again];") == [True, False]


@pytest.mark.parametrize("lost", [False, True], ids=["keyup", "keyup lost"])
def test_a_held_keys_press_ends_at_its_keyup(rule, lost):
    """Its repeats are one tap; a screen reader's click right after it is another, and may be a Stop."""
    assert rule("const b = document.getElementById('btn-brain-mission');"
                " const key = (type, repeat) => win.dispatchEvent(ev(type, {target: b, key: 'Enter', timeStamp: 4900, repeat}));"
                " const tap = () => presses.of(ev('click', {target: b, detail: 0, timeStamp: t}));"
                " key('keydown', false); const first = tap(); t += 30; key('keydown', true); const second = tap();"
                " if (LOST) t += 0; else key('keyup'); t += 30;".replace("LOST", "true" if lost else "false") +
                " const other = tap(); return [first.at, first.again, second.again, other.at, other.again];"
                ) == [4900, False, True, 5060, False]


def test_a_repeat_that_clicked_nothing_ends_at_its_keyup(rule):
    """A screen reader's click right after it may be a Stop."""
    assert rule("const b = document.getElementById('btn-brain-mission');"
                " const key = (type, repeat) => win.dispatchEvent(ev(type, {target: b, key: 'Enter', timeStamp: t, repeat}));"
                " const tap = () => presses.of(ev('click', {target: b, detail: 0, timeStamp: t}));"
                " key('keydown', false); tap(); t += 30; key('keydown', true); t += 30; key('keyup', false); t += 30;"
                " return tap().again;") is False


def test_a_key_whose_keyup_was_lost_judges_nothing_later(rule):
    """The window lost the focus. A repeat with no press on record is still no new press."""
    key = ("const b = document.getElementById('btn-brain-mission'); const key = (repeat) =>"
           " win.dispatchEvent(ev('keydown', {target: b, key: ' ', timeStamp: t, repeat}));"
           " const tap = () => presses.of(ev('click', {target: b, detail: 0, timeStamp: t}));"
           " key(false); win.dispatchEvent(new Event('blur')); t += 5000; ")
    assert rule(key + "const c = tap(); return [c.at === t, c.again];") == [True, False]
    assert rule(key + "key(true); return tap().again;") is False      # its first click, by its own time
    space = key + "key(true); win.dispatchEvent(ev('keyup', {target: b, key: ' ', timeStamp: t})); "
    assert rule(space + "const c = tap(); return [c.at === t - 5000, c.again];") == [True, False]


# A space typed in the target box, long before: another press.
TYPED = {"none": "", "typed": "win.dispatchEvent(ev('keydown', {target: b, key: ' ', timeStamp: t}));"
                              " win.dispatchEvent(ev('keyup', {target: b, key: ' ', timeStamp: t}));"
                              " t += 9000; win.dispatchEvent(new Event('blur'));"}


@pytest.mark.parametrize("typed", TYPED)
@pytest.mark.parametrize("name, again", [("Enter", True), (" ", False)], ids=["enter", "space"])
def test_a_repeat_with_no_press_on_record(rule, name, again, typed):
    """The key went down in another window. Enter clicks at each repeat, Space once at its keyup."""
    keyup = "" if again else "win.dispatchEvent(ev('keyup', {target: b, key: NAME, timeStamp: t}));"
    assert rule(("const b = document.getElementById('btn-brain-mission'); "
                 + TYPED[typed] + " const from = t; win.dispatchEvent(ev('keydown', {target: b, key: NAME, timeStamp: t, repeat: true})); t += 900; "
                 + keyup + " const c = presses.of(ev('click', {target: b, detail: 0, timeStamp: t}));"
                 " return [c.at === from, c.again];").replace("NAME", json.dumps(name))) == [True, again]


def test_a_key_pressed_elsewhere_is_not_a_buttons_press(rule):
    """A target typed with a space in it, or another button's Enter, just before a screen reader's click."""
    for other in ("brain-target", "tab-btn-home"):
        assert rule("const el = (id) => document.getElementById(id);"
                    f" win.dispatchEvent(ev('keydown', {{target: el('{other}'), key: ' ', timeStamp: 4900}}));"
                    " win.dispatchEvent(ev('keyup', {key: ' '})); t += 200;"
                    " return presses.of(ev('click', {target: el('btn-brain-mission'), detail: 0, timeStamp: t})).at;") == 5200


@pytest.mark.parametrize("who", ["undefined", "99"])
def test_a_click_without_an_id_takes_the_finger_that_lifted(rule, who):
    """WebKit's click may name no pointer: the resting finger, still down, is not it."""
    assert rule("press({pointerId: 7, timeStamp: 1000}); press({pointerId: 8, timeStamp: 4900});"
                " win.dispatchEvent(ev('pointerup', {pointerId: 8}));"
                f" return click({{pointerId: {who}, timeStamp: 5000}}).at;") == 4900


# ---------- a missed press runs again, and nothing else does ----------

FORCED = """
import pathlib, pytest
from tests.test_ui_second_tap_3399 import PressMissed, pytest_generate_tests
LOG = pathlib.Path(__file__).with_name("log")

@pytest.fixture
def fresh(request):
    note = lambda w: LOG.open("a").write(request.node.name + " " + w + "\\n")
    note("up"); yield note; note("down")

def tries(): return LOG.read_text().count(" ran")

def test_miss(fresh): fresh("ran"); raise PressMissed("late")
def test_good_after_a_miss(fresh):
    fresh("ran")
    if tries() == 1: raise PressMissed("late")
def test_assertion(fresh): fresh("ran"); assert False
def test_timeout(fresh): fresh("ran"); raise TimeoutError("slow")
def test_a_fault_after_a_miss(fresh):
    fresh("ran")
    if tries() == 1: raise PressMissed("late")
    assert False
"""


@pytest.mark.parametrize("name,once,runs,word", [
    ("test_miss", "", 3, "failed"), ("test_good_after_a_miss", "", 2, "passed"), ("test_assertion", "", 1, "failed"),
    ("test_timeout", "", 1, "failed"), ("test_a_fault_after_a_miss", "", 2, "failed"), ("test_miss", "1", 1, "failed")])
def test_only_a_missed_press_runs_again(tmp_path, name, once, runs, word):
    (tmp_path / "test_forced.py").write_text(FORCED)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run([sys.executable, "-m", "pytest", f"{tmp_path}/test_forced.py::{name}", "-q", "-p", "no:cacheprovider"],
                       cwd=root, env={**os.environ, ONCE: once}, capture_output=True, text=True, timeout=60)
    assert (tmp_path / "log").read_text().split("\n")[:-1] == [f"{name} {w}" for w in ("up", "ran", "down")] * runs, r.stdout
    assert re.search(rf"^1 {word}", r.stdout, re.M) and r.returncode == (word == "failed"), r.stdout
    said = len(re.findall("PressMissed, run again", r.stdout))
    assert said == (0 if once else min(runs - 1, AGAIN)), r.stdout
