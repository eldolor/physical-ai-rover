# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.Q: a search's start that is answered late, or never
(docs/plans/ros-alignment/3.399-twin-ux.md, row 3.399.Q's criteria), and what
3.399.T adds (its row's).

The page is the real one against a live simulator robot server and autopilot.
Each test holds `/mission/start` at the page's network, so the order of what
the page meets is certain. Each was seen to fail on the page before its step.
"""
import json
import re
import time

import httpx
import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402

from tests.test_ui import browser, free_port, twin_server  # noqa: F401,E402
from tests.test_ui_operator_words import jargon_hits  # noqa: E402
from tests.ui_waits import past_the_stop  # noqa: E402
from tests.test_ui_twin_status_3399 import CODE, RAW, START, home  # noqa: F401,E402
from tests.test_ui_twin_stuck_3399 import (  # noqa: F401,E402
    HDR, Held, Record, _another, _connected_to, _settings_connect, _status, quiet, servers)

expect = sync_api.expect
RECORD, LINE = "#btn-guidance", "#guide-start-error"
HOME_LINE = "#brain-start-error"                   # 3.399.T
TAKEN = {"started": True, "status": {"running": True}}
NOTHING_STARTED = re.compile(r"couldn.t start|could not start|didn.t start|not started|nothing (was )?started|"
                             r"start canceled", re.I)
START_LIMIT_MS, STOP_LIMIT_MS = 65000, 8000


def said(page, words, timeout=5000):
    """The one toast with `words`, in plain words."""
    toast = page.locator(".toast", has_text=re.compile(words, re.I))
    expect(toast).to_have_count(1, timeout=timeout)
    text = toast.inner_text()
    assert jargon_hits(text) == [] and not RAW.search(text), text
    return text


def shorten(page, limit, ms=1500):
    """The page's wait of `limit` ms ends after `ms`; `__asked` counts them."""
    page.evaluate("([limit, ms]) => { const real = window.setTimeout.bind(window); window.__asked = 0;"
                  " window.setTimeout = (f, d, ...a) => { if (d === limit) { window.__asked++; d = ms; }"
                  " return real(f, d, ...a); }; }", [limit, ms])


class Late:
    """A search whose start is held: Home's, or Record's Drive via brain's."""

    def __init__(self, home, servers, via="drive"):
        self.via, self.rec, self.posts, self.reads = via, None, [], []
        self.robot, self.brain, _ = servers
        if via == "drive":
            self.rec = Record(home, servers)
            self.page = self.rec.page
        else:
            self.page = home((self.robot, self.brain))
            _connected_to(self.page, self.brain)
        self.page.on("request", self._note)
        self.start = Held(self.page, self.brain + "/mission/start", ask=False)

    def _note(self, r):
        (self.posts if r.method == "POST" else self.reads).append((time.monotonic(), r.url))

    def tap_start(self):
        if self.via == "drive":
            self.page.click(RECORD)
        else:
            self.page.fill("#brain-target", "unicorn")
            expect(self.page.locator(START)).to_be_enabled(timeout=15000)
            self.page.click(START)
        self.start.wait()

    def tap_stop(self):
        page = self.page
        if self.via == "drive":
            self.rec.holder = "twin-dpad"          # a person holds the robot, so the STOP bar shows
            expect(page.locator("#btn-stop-bar")).to_be_visible(timeout=10000)
            page.click("#btn-stop-bar")
        else:
            page.click("#tab-btn-drive")
            page.click("#btn-joystick-stop:visible, #btn-stop:visible")
        self.wait_for(self.robot + "/stop")

    def another(self):
        """The page turned to another autopilot, through Settings' Connect."""
        url = self.rec.other("brain") if self.rec else _another(self.page, self.brain)
        _settings_connect(self.page, "brain", url)
        _connected_to(self.page, url)
        return url

    def another_robot(self):
        url = self.rec.other("robot")
        _settings_connect(self.page, "robot", url)
        expect(self.page.locator("#connection-status")).to_contain_text(url, timeout=10000)
        return url

    @property
    def line(self):
        return self.page.locator(LINE if self.via == "drive" else HOME_LINE)

    def take(self):
        """The held start, answered as accepted; when."""
        at = time.monotonic()
        self.start._end(lambda route: route.fulfill(json=TAKEN))
        return at

    def sent(self, url, since=0.0):
        return [at for at, u in self.posts if u == url and at >= since]

    def wait_for(self, url, since=0.0, timeout=5):
        end = time.monotonic() + timeout
        while not self.sent(url, since):
            assert time.monotonic() < end, f"nothing posted to {url}"
            self.page.wait_for_timeout(20)

    def shows_no_search(self, for_ms=0):
        end = time.monotonic() + for_ms / 1000
        while True:
            expect(self.page.locator(START)).to_have_text("Start", timeout=2000)
            expect(self.page.locator(RECORD)).to_have_text("Start", timeout=2000)
            expect(self.page.locator("#guide-fullscreen")).not_to_have_class(re.compile("active"))
            if time.monotonic() >= end:
                return
            self.page.wait_for_timeout(200)


# ---------- criteria 1 and 2: the autopilot's address changed ----------

def test_a_start_the_last_autopilot_took_is_said_and_goes_no_further(home, servers):  # noqa: F811
    late = Late(home, servers)
    late.tap_start()
    url = late.another()
    at = late.take()
    text = said(late.page, "connected to before")
    assert "may still be running there" in text and "STOP" in text and "stop the robot" in text, text
    assert not NOTHING_STARTED.search(text), text
    expect(late.page.locator(LINE)).to_be_hidden()
    late.page.wait_for_timeout(4000)
    # The page's own ping reads the status once in 5 s; a walk reads it twice a second.
    assert len([t for t, u in late.reads if u == url + "/mission/status" and t >= at + 0.2]) <= 1
    late.rec.put_back()                            # and no frame goes out from here on
    late.page.evaluate("() => document.getElementById('btn-guidance-close').click()")
    late.tap_stop()
    late.page.wait_for_timeout(1000)
    assert late.sent(url + "/mission/stop") == late.sent(late.brain + "/mission/stop") == []
    assert late.sent(url + "/mission/start") == [] and len(late.sent(late.brain + "/mission/start")) == 1
    late.shows_no_search()


def test_stop_is_not_promised_for_a_robot_the_page_has_left(home, servers):  # noqa: F811
    """STOP goes to the page's robot. With both addresses changed, that is not
    the one the last autopilot drives."""
    late = Late(home, servers)
    late.tap_start()
    robot = late.rec.other("robot")
    _settings_connect(late.page, "robot", robot)
    expect(late.page.locator("#connection-status")).to_contain_text(robot, timeout=10000)
    late.another()
    late.take()
    text = said(late.page, "connected to before")
    assert "now goes to another robot" in text and "Tap STOP to stop the robot" not in text, text


# ---------- criterion 3: no answer ----------

def _real_search(route):
    """The held start goes to the real autopilot, as the free rule-based search."""
    route.continue_(post_data=json.dumps({"target_object": "unicorn", "policy": "frontier"}))


def test_a_start_never_answered_gives_records_start_back(home, servers):  # noqa: F811
    late = Late(home, servers)
    late.rec.start = False                         # the real autopilot answers a start
    page, line = late.page, late.page.locator(LINE)
    shorten(page, START_LIMIT_MS)
    late.tap_start()
    expect(line).to_be_visible(timeout=6000)
    assert page.evaluate("() => window.__asked") == 1
    text = line.inner_text()
    assert "didn't answer" in text and "may be running there" in text and "stop the robot" in text, text
    assert not NOTHING_STARTED.search(text) and jargon_hits(text) == [], text
    late.rec.put_back()
    # Taken after all: a search runs, and only the line says so.
    # The page's own status read, every 5 s, is held: once it sees that search,
    # the line goes (3.399.T), and this test reads the line before that.
    status = Held(page, late.brain + "/mission/status", ask=False)
    before = page.locator("#tab-record").inner_text().replace(text, "")
    late.start._end(_real_search)
    expect(line).to_contain_text("answered late and took the start")
    now = line.inner_text()
    assert "may be running there" in now and jargon_hits(now) == [], now
    assert page.locator("#tab-record").inner_text().replace(now, "") == before
    expect(page.locator(".toast")).to_have_count(0)
    expect(page.locator(RECORD)).to_have_text("Start")
    assert late.sent(late.brain + "/mission/stop") == []
    mission = _status(late.brain)
    assert mission["running"] is True
    # A second tap while it runs: the autopilot's own refusal, no second search.
    page.click(RECORD)
    expect(line).to_contain_text("already running", timeout=10000)
    assert len(late.sent(late.brain + "/mission/start")) == 2
    status._end(lambda route: route.continue_())
    after = _status(late.brain)
    assert after["running"] is True and after["mission_id"] == mission["mission_id"]
    late.rec.put_back()


def test_a_start_refused_after_the_limit_says_why(home, servers):  # noqa: F811
    """An answer that says no: only then does the line say nothing started. It
    shows also when a change of mode had hidden the line."""
    late = Late(home, servers)
    line = late.page.locator(LINE)
    shorten(late.page, START_LIMIT_MS)
    late.tap_start()
    expect(line).to_be_visible(timeout=6000)
    late.page.evaluate("() => { document.getElementById('guide-start-error').style.display = 'none'; }")
    late.start._end(lambda route: route.fulfill(status=409, json={"detail": "the robot is busy"}))
    expect(line).to_have_text("Couldn't start: the robot is busy")
    late.rec.put_back()


def test_a_start_taken_after_the_limit_is_stopped_if_stop_was_tapped(home, servers):  # noqa: F811
    late = Late(home, servers)
    shorten(late.page, START_LIMIT_MS, 6000)
    late.tap_start()
    late.tap_stop()
    expect(late.page.locator(LINE)).to_be_visible(timeout=10000)
    at = late.take()
    said(late.page, "^Stopped")
    assert late.sent(late.brain + "/mission/stop", at)[0] - at < 1
    expect(late.page.locator(LINE)).to_be_hidden()
    late.shows_no_search()


@pytest.mark.parametrize("running", ["second", "first"])
def test_a_late_starts_stop_meets_its_own_search_only(home, servers, running):  # noqa: F811
    """The autopilot took a second start from this page. The first one's late
    answer stops nothing while the second one's search runs. If the first
    reached the autopilot last, its own search runs, and it is stopped."""
    late = Late(home, servers)
    shorten(late.page, START_LIMIT_MS, 6000)
    late.tap_start()
    late.tap_stop()
    expect(late.page.locator(LINE)).to_be_visible(timeout=10000)
    first = late.start.kept.pop()
    now = {"mission_id": "second", "running": True}
    late.page.route(late.brain + "/mission/status", lambda route: route.fulfill(json=now))
    late.page.click(RECORD)
    late.start.wait()
    late.start._end(lambda route: route.fulfill(json={"started": True, "status": now}))
    expect(late.page.locator(RECORD)).to_have_text("Stop", timeout=5000)
    at = time.monotonic()
    now["mission_id"] = running
    first[0].fulfill(json={"started": True, "status": {"mission_id": "first", "running": True}})
    late.page.wait_for_timeout(1500)
    assert len(late.sent(late.brain + "/mission/stop", at)) == (1 if running == "first" else 0)


def test_a_late_stop_leaves_when_the_status_read_before_it_hangs(home, servers):  # noqa: F811
    """A later start was taken, so the page reads the status first. No answer
    to that read: the stop still leaves within 1 s of the late one (review)."""
    late = Late(home, servers)
    shorten(late.page, START_LIMIT_MS, 6000)
    late.tap_start()
    late.tap_stop()
    expect(late.page.locator(LINE)).to_be_visible(timeout=10000)
    first = late.start.kept.pop()
    late.page.click(RECORD)
    late.start.wait()
    late.start._end(lambda route: route.fulfill(json={"started": True,
                                                     "status": {"mission_id": "second", "running": True}}))
    expect(late.page.locator(RECORD)).to_have_text("Stop", timeout=5000)
    status = Held(late.page, late.brain + "/mission/status", ask=False)
    at = time.monotonic()
    first[0].fulfill(json={"started": True, "status": {"mission_id": "first", "running": True}})
    late.wait_for(late.brain + "/mission/stop", at, timeout=12)
    took = late.sent(late.brain + "/mission/stop", at)[0] - at
    assert took < 1 and status.kept, took
    status.drop()


# ---------- criterion 7: a STOP while the start is out ----------

@pytest.mark.parametrize("moved", [False, True], ids=["same autopilot", "another autopilot"])
@pytest.mark.parametrize("via", ["home", "drive"])
def test_a_start_taken_after_a_stop_is_stopped_where_it_was_taken(home, servers, via, moved):  # noqa: F811
    late = Late(home, servers, via)
    late.tap_start()
    late.tap_stop()
    url = late.another() if moved else None
    assert late.sent(late.brain + "/mission/stop") == []      # the STOP reached the robot only
    at = late.take()
    said(late.page, "^Stopped")
    stops = late.sent(late.brain + "/mission/stop", at)
    assert len(stops) == 1 and stops[0] - at < 1, [s - at for s in stops]
    assert url is None or late.sent(url + "/mission/stop") == []
    expect(late.page.locator(".toast", has_text="started")).to_have_count(0)
    late.shows_no_search(for_ms=1500)


def test_close_stops_the_autopilot_that_took_the_start(home, servers):  # noqa: F811
    late = Late(home, servers)
    late.tap_start()
    url = late.another()
    late.page.evaluate("() => document.getElementById('btn-guidance-close').click()")
    late.wait_for(late.brain + "/mission/stop")               # at once, as before 3.399.Q
    at = late.take()
    said(late.page, "^Stopped")
    assert late.sent(late.brain + "/mission/stop", at)[0] - at < 1
    assert late.sent(url + "/mission/stop") == []
    late.shows_no_search()


def test_a_late_stop_carries_the_code_for_its_address(home, servers):  # noqa: F811
    """The code changed for the autopilot that took the start: Close's stop and
    the late one carry the present code. Changed with another address: both
    carry the tap's, and that code goes nowhere else (review)."""
    late = Late(home, servers)
    new, codes = "dummy-changed-0000", []

    @quiet
    def stopped(route):
        codes.append(route.request.headers.get("x-app-secret"))
        route.fulfill(json={}, headers={"access-control-allow-origin": "*"})
    late.page.route(late.brain + "/mission/stop", stopped)

    def connect(url, code):
        late.page.evaluate("([url, code]) => { document.getElementById('cfg-brain-url').value = url;"
                           " const field = document.getElementById('cfg-brain-secret'); field.value = code;"
                           " field.dispatchEvent(new Event('input'));"     # typed: not the robot's copy
                           " document.getElementById('btn-brain-connect').click(); }", [url, code])

    def close_then_take(change):
        del codes[:]
        late.start.on = True                       # a release lets later ones through
        late.tap_start()
        change()
        with late.page.expect_response(late.robot + "/stop") as robot:      # "so is the robot" needs its answer
            late.page.evaluate("() => document.getElementById('btn-guidance-close').click()")
        robot.value.finished()
        late.wait_for(late.brain + "/mission/stop")
        late.take()
        said(late.page, "^Stopped")
        expect(late.page.locator(RECORD)).to_have_text("Start", timeout=5000)
        return list(codes)

    assert close_then_take(lambda: connect(late.brain, new)) == [new, new]
    past_the_stop(late.page)
    connect(late.brain, CODE)
    _connected_to(late.page, late.brain)
    other = late.rec.other("brain")
    assert close_then_take(lambda: connect(other, new)) == [CODE, CODE]
    assert late.sent(other + "/mission/stop") == []


@pytest.mark.parametrize("answer", ["refused", "none"])
@pytest.mark.parametrize("via", ["home", "drive"])
def test_a_late_starts_stop_that_fails_is_said(home, servers, via, answer):  # noqa: F811
    late = Late(home, servers, via)
    stop = Held(late.page, late.brain + "/mission/stop", ask=False)
    shorten(late.page, STOP_LIMIT_MS)
    late.tap_start()
    late.tap_stop()
    # Every failure toast as it is added: the same words again replace the last.
    late.page.evaluate("() => { window.__said = 0; new MutationObserver(all => { for (const m of all)"
                       " for (const n of m.addedNodes) if (/may still be running there/.test(n.textContent))"
                       " window.__said++; }).observe(document.getElementById('toast-stack'), {childList: true}); }")
    late.take()
    stop.wait()
    # A start sent now could meet this stop, so the button waits for it.
    if answer == "none":
        expect(late.page.locator(START if via == "home" else RECORD)).to_contain_text("Stopping", timeout=1000)
    if answer == "refused":
        stop._end(lambda route: route.fulfill(status=500, json={"detail": "Internal Server Error"}))
    text = said(late.page, "may still be running there")
    assert "Tap STOP to stop the robot" in text and "switch it off" in text, text
    expect(late.page.locator(".toast", has_text=re.compile("^Stopped"))).to_have_count(0)
    late.shows_no_search()
    if answer == "none":
        stop.drop()                                # it fails after its limit was said
    assert late.page.evaluate("() => window.__said") == 1


def test_record_shows_no_search_once_a_stop_ended_it_before_the_answer(home, servers):  # noqa: F811
    """The autopilot took the start before the STOP; only its answer is late."""
    late = Late(home, servers)
    page, kept = late.page, []

    @quiet
    def taken(route):
        kept.append((route, route.fetch(post_data=json.dumps({"target_object": "unicorn", "policy": "frontier"}))))
    page.route(late.brain + "/mission/start", taken)
    page.click(RECORD)
    end = time.monotonic() + 15
    while not kept:
        assert time.monotonic() < end, "no start went out"
        page.wait_for_timeout(50)
    assert _status(late.brain)["running"] is True
    late.tap_stop()
    kept[0][0].fulfill(response=kept[0][1])
    late.wait_for(late.brain + "/mission/stop")
    page.wait_for_timeout(1000)
    late.shows_no_search(for_ms=6000)              # past the 5 s ping
    assert _status(late.brain)["running"] is False


@pytest.mark.parametrize("then", ["stop", "another autopilot"])
def test_a_taken_start_still_checking_the_recording_is_let_go(home, servers, then):  # noqa: F811
    """Taken, and the page asks the autopilot whether it records: the walk has
    not begun, so a STOP or another address there ends it as before the answer."""
    late = Late(home, servers)
    page = late.page
    late.tap_start()
    page.evaluate("w => window.__hold(w)", late.brain + "/health")
    late.take()
    page.wait_for_function("() => window.__met > 0", timeout=5000)
    if then == "stop":
        late.tap_stop()
        url = None
    else:
        url = late.rec.other("brain")
        _settings_connect(page, "brain", url)
        _connected_to(page, url)
    page.evaluate("() => window.__open()")
    said(page, "^Stopped" if then == "stop" else "connected to before")
    late.rec.put_back()
    late.shows_no_search()
    assert len(late.sent(late.brain + "/mission/stop")) == (1 if then == "stop" else 0)
    assert url is None or late.sent(url + "/mission/stop") == []


def test_the_body_stands_still_after_a_late_home_start(home, servers):  # noqa: F811
    """End to end, on the simulator's true pose. Until December 27, 2026 the
    autopilot took this start and the page stopped it again. Since 3.399.R the
    robot refuses it: no mission is made, the page sends no stop for it, and the
    body moves under 2 cm from the STOP on, the whole time. A start taken before
    the STOP is tests/test_ui_stop_mark_3399.py's."""
    late = Late(home, servers, "home")
    answers = []
    late.page.on("response", lambda r: r.url.endswith("/mission/start") and answers.append(r.status))

    def body():
        pose = httpx.get(late.robot + "/world/pose", headers=HDR, timeout=5).json()
        path = httpx.get(late.robot + "/odometry", headers=HDR, timeout=5).json()["distance_m"]
        return pose["x_m"], pose["y_m"], path

    def still(for_s):
        end = time.monotonic() + for_s
        while time.monotonic() < end:
            x, y, path = body()
            assert ((x - first[0]) ** 2 + (y - first[1]) ** 2) ** 0.5 < 0.02 and path - first[2] < 0.02
            late.page.wait_for_timeout(100)
    late.tap_start()
    first = body()
    late.tap_stop()
    still(1)
    late.start._end(lambda route: route.continue_())          # to the real autopilot, which asks the robot
    still(2)
    said(late.page, "^Stop came after", timeout=10000)
    assert answers == [409]
    still(10)
    after = _status(late.brain)
    assert after["running"] is False and not after.get("mission_id"), after
    assert late.sent(late.brain + "/mission/stop") == []
    late.shows_no_search()


# ---------- 3.399.T: what 3.399.Q left ----------

def no_answer_words(text):
    assert "didn't answer" in text and "may be running there" in text and "stop the robot" in text, text
    assert not NOTHING_STARTED.search(text) and jargon_hits(text) == [] and not RAW.search(text), text


@pytest.mark.parametrize("answer", ["in time", "after the limit", "its stop refused"])
def test_a_start_for_a_robot_the_page_has_left_is_stopped(home, servers, answer):  # noqa: F811
    """Criterion 1: only the robot's address changed. The camera would go to the
    new robot, and the search drives the last one."""
    late = Late(home, servers)
    if answer == "after the limit":
        shorten(late.page, START_LIMIT_MS, 6000)
    stop = Held(late.page, late.brain + "/mission/stop", ask=False, on=answer == "its stop refused")
    late.tap_start()
    url = late.another_robot()
    if answer == "after the limit":
        expect(late.line).to_be_visible(timeout=10000)
        assert "now goes to another robot" in late.line.inner_text()
    at = late.take()
    if answer == "its stop refused":
        stop.wait()
        stop._end(lambda route: route.fulfill(status=500, json={"detail": "Internal Server Error"}))
        text = said(late.page, "turned to another robot")
        assert "may still be running there" in text and "now goes to another robot" in text, text
        assert "Tap STOP to stop the robot" not in text and "switch it off" in text, text
    else:
        text = said(late.page, "turned to another robot")
        assert "was stopped" in text, text
    late.page.wait_for_timeout(1500)
    stops = late.sent(late.brain + "/mission/stop", at)
    assert len(stops) == 1 and stops[0] - at < 1, [s - at for s in stops]
    assert late.sent(url + "/teleop/frame") == [] and url + "/teleop/frame" not in late.rec.posts
    expect(late.page.locator(".toast", has_text=re.compile("^Stopped"))).to_have_count(0)
    late.rec.put_back()
    late.shows_no_search()


def test_homes_start_never_answered_is_given_back(home, servers):  # noqa: F811
    """Criterion 2: at Record's limit, in Record's words; a late yes changes
    the line and nothing else."""
    late = Late(home, servers, "home")
    page = late.page
    shorten(page, START_LIMIT_MS)
    late.tap_start()
    expect(late.line).to_be_visible(timeout=6000)
    assert page.evaluate("() => window.__asked") == 1
    text = late.line.inner_text()
    no_answer_words(text)
    assert text == "The autopilot didn't answer. A search may be running there. Tap STOP to stop the robot."
    expect(page.locator(START)).to_have_text("Start")
    expect(page.locator(START)).to_be_enabled()
    before = page.locator("#tab-home").inner_text().replace(text, "")
    late.take()
    expect(late.line).to_contain_text("answered late and took the start")
    now = late.line.inner_text()
    assert "may be running there" in now and jargon_hits(now) == [], now
    assert page.locator("#tab-home").inner_text().replace(now, "") == before
    expect(page.locator(".toast")).to_have_count(0)
    assert late.sent(late.brain + "/mission/stop") == []
    page.click(START)                              # and the next tap clears it
    expect(late.line).to_be_hidden()


def test_homes_line_goes_once_the_page_shows_that_search(home, servers):  # noqa: F811
    late = Late(home, servers, "home")
    shorten(late.page, START_LIMIT_MS)
    late.tap_start()
    expect(late.line).to_be_visible(timeout=6000)
    late.start._end(_real_search)
    expect(late.page.locator(START)).to_have_text("Stop", timeout=15000)       # the page's own ping
    expect(late.line).to_be_hidden()
    late.page.click(START)
    said(late.page, "^Stopped", timeout=10000)
    assert _status(late.brain)["running"] is False


@pytest.mark.parametrize("when", ["before the limit", "after it"])
def test_homes_start_taken_after_the_limit_is_stopped_if_stop_was_tapped(home, servers, when):  # noqa: F811
    late = Late(home, servers, "home")
    shorten(late.page, START_LIMIT_MS, 6000)
    late.tap_start()
    if when == "before the limit":
        late.tap_stop()
        # The line is on Home, and the person on Drive: said there too.
        no_answer_words(said(late.page, "didn't answer", timeout=10000))
        late.page.click("#tab-btn-home")
    expect(late.line).to_be_visible(timeout=10000)
    if when == "after it":
        late.tap_stop()
        late.page.click("#tab-btn-home")
    at = late.take()
    said(late.page, "^Stopped")
    stops = late.sent(late.brain + "/mission/stop", at)
    assert len(stops) == 1 and stops[0] - at < 1, [s - at for s in stops]
    expect(late.line).to_be_hidden()
    late.shows_no_search()


LOST = {"network": lambda route: route.abort(),
        "502": lambda route: route.fulfill(status=502, body="<html>Bad Gateway</html>"),
        "504": lambda route: route.fulfill(status=504, body="<html>Gateway Timeout</html>")}


@pytest.mark.parametrize("how", list(LOST))
@pytest.mark.parametrize("via", ["home", "drive"])
def test_a_start_whose_answer_is_lost_may_have_been_taken(home, servers, via, how):  # noqa: F811
    """Criterion 3. The autopilot's own refusals keep their words, also the
    one it gives with a 503."""
    late = Late(home, servers, via)
    late.tap_start()
    late.start._end(LOST[how])
    expect(late.line).to_be_visible(timeout=3000)
    no_answer_words(late.line.inner_text())
    expect(late.page.locator(".toast")).to_have_count(0)
    late.shows_no_search()
    assert late.sent(late.brain + "/mission/stop") == []
    words = "couldn't start" if via == "home" else "could not start"
    for status, why in ((409, "the robot is busy"), (503, "The brain is shutting down.")):
        late.start.on = True
        late.tap_start()
        late.start._end(lambda route: route.fulfill(status=status, json={"detail": why}))
        told = late.page.locator(".toast", has_text=why) if via == "home" else late.line
        expect(told).to_contain_text(re.compile(words + ".*" + re.escape(why), re.I))
        if via == "home":
            expect(late.line).to_be_hidden()


def test_a_start_lost_after_close_is_said(home, servers):  # noqa: F811
    """Criteria 3 and 4: after Close, Start says why it is off while the start
    is out, and a lost answer is told though the walk is closed."""
    late = Late(home, servers)
    button = late.page.locator(RECORD)
    late.tap_start()
    late.page.evaluate("() => document.getElementById('btn-guidance-close').click()")
    expect(button).to_have_text("Waiting for the autopilot\u2026", timeout=1000)
    expect(button).to_have_attribute("aria-busy", "true")
    late.page.wait_for_timeout(1000)
    expect(button).to_contain_text("Waiting for the autopilot")
    late.start.drop()
    expect(late.line).to_be_visible(timeout=3000)
    no_answer_words(late.line.inner_text())
    expect(button).to_have_text("Start")
    assert button.get_attribute("aria-busy") is None


@pytest.mark.parametrize("where", ["same autopilot", "another autopilot"])
@pytest.mark.parametrize("refused", ["once", "always"])
def test_a_stop_refused_for_its_code_goes_once_more_with_the_taps(home, servers, where, refused):  # noqa: F811
    """Criterion 5: Close's stop, then the late one. Each goes to the start's
    autopilot only, at most twice, the second time with the code of the tap."""
    late = Late(home, servers)
    new, codes = "dummy-mistyped-0000", []

    @quiet
    def stopped(route):
        codes.append(route.request.headers.get("x-app-secret"))
        bad = refused == "always" or len(codes) % 2 == 1
        route.fulfill(status=401 if bad else 200, json={"detail": "bad code"} if bad else {},
                      headers={"access-control-allow-origin": "*"})
    late.page.route(late.brain + "/mission/stop", stopped)
    url = late.brain if where == "same autopilot" else late.rec.other("brain")
    late.tap_start()
    late.page.evaluate("([url, code]) => { document.getElementById('cfg-brain-url').value = url;"
                       " const field = document.getElementById('cfg-brain-secret'); field.value = code;"
                       " field.dispatchEvent(new Event('input'));"
                       " document.getElementById('btn-brain-connect').click(); }", [url, new])
    first = new if where == "same autopilot" else CODE
    late.page.evaluate("() => document.getElementById('btn-guidance-close').click()")
    late.page.wait_for_timeout(1000)
    assert codes == [first, CODE]
    late.take()
    said(late.page, "^Stopped" if refused == "once" else "may still be running there")
    late.page.wait_for_timeout(1000)
    assert codes == [first, CODE] * 2
    assert url == late.brain or late.sent(url + "/mission/stop") == []


@pytest.mark.parametrize("how", ["limit", "network"])
def test_records_line_says_a_lost_start_after_another_autopilot(home, servers, how):  # noqa: F811
    """The page has turned meanwhile: the line names the last autopilot, and
    the late yes is still told (review)."""
    late = Late(home, servers)
    if how == "limit":
        shorten(late.page, START_LIMIT_MS, 6000)
    late.tap_start()
    late.another()
    if how == "network":
        late.start.drop()
    expect(late.line).to_contain_text("connected to before didn't answer", timeout=10000)
    text = late.line.text_content()
    assert "may be running there" in text and "stop the robot" in text, text
    if how == "limit":
        late.take()
        expect(late.line).to_contain_text("The search started on the autopilot this page was connected to before")


def test_the_line_says_what_stop_reaches_after_the_address_changes(home, servers):  # noqa: F811
    """The line stays up, so its words follow the page to another robot (review)."""
    late = Late(home, servers, "home")
    late.rec = Record.__new__(Record)              # for another robot's address only
    late.rec.robot, late.rec.brain, late.rec.page, late.rec.holder = late.robot, late.brain, late.page, None
    late.tap_start()
    late.start.drop()
    expect(late.line).to_contain_text("Tap STOP to stop the robot")
    late.another_robot()
    expect(late.line).to_contain_text("now goes to another robot")
    assert "Tap STOP to stop the robot" not in late.line.text_content()
    _settings_connect(late.page, "robot", late.robot)
    expect(late.line).to_contain_text("Tap STOP to stop the robot")


def test_a_search_from_elsewhere_shows_its_target_after_homes_limit(home, servers):  # noqa: F811
    """The start this page gave up on is not the search it meets next (review)."""
    late = Late(home, servers, "home")
    page = late.page
    shorten(page, START_LIMIT_MS)
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    page.click(START)                              # nothing typed: typed words are never replaced
    late.start.wait()
    expect(late.line).to_be_visible(timeout=6000)
    late.start._end(lambda route: route.fulfill(status=409, json={"detail": "the robot is busy"}))
    runs = {**_status(late.brain), "running": True, "outcome": "running", "target_object": "blue mug",
            "mission_id": "elsewhere", "job": "find"}
    page.route(late.brain + "/mission/status", lambda route: route.fulfill(json=runs))
    expect(page.locator(START)).to_have_text("Stop", timeout=15000)
    expect(page.locator("#brain-target")).to_have_value("blue mug", timeout=5000)


def test_an_old_starts_late_answer_does_not_bring_its_line_back(home, servers):  # noqa: F811
    """The first start got no answer, and the second one's walk is over. The
    first one's late refusal is not said over it (review)."""
    late = Late(home, servers)
    shorten(late.page, START_LIMIT_MS, 6000)
    late.tap_start()
    expect(late.line).to_be_visible(timeout=10000)
    first = late.start.kept.pop()
    runs = {**_status(late.brain), "running": True, "outcome": "running"}
    late.page.route(late.brain + "/mission/status", lambda route: route.fulfill(json=runs))
    late.page.click(RECORD)
    late.start.wait()
    late.take()
    expect(late.page.locator(RECORD)).to_have_text("Stop", timeout=5000)
    late.page.evaluate("() => document.getElementById('btn-guidance-close').click()")
    expect(late.page.locator(RECORD)).to_have_text("Start")
    first[0].fulfill(status=409, json={"detail": "the robot is busy"})
    late.page.wait_for_timeout(1000)
    expect(late.line).to_be_hidden()


# ---------- 3.399.T: the line says "Tap STOP", so a STOP is there ----------

BAR = "#btn-stop-bar"


def clear_of_the_bar(late):
    """No scroll of the test's own: the line and Start, as the page stands."""
    bar = late.page.locator("#stop-bar").bounding_box()
    for part in (late.line, late.page.locator(RECORD if late.via == "drive" else START)):
        box = part.bounding_box()
        assert box["y"] >= 0 and box["y"] + box["height"] <= bar["y"], (box, bar)


def unanswered(home, servers, via, height=844):  # noqa: F811
    """A start with no answer: its line, and no robot held by anyone."""
    late = Late(home, servers, via)
    late.page.set_viewport_size({"width": 390, "height": height})
    expect(late.page.locator(BAR)).to_be_hidden()
    late.tap_start()
    late.start.drop()
    expect(late.line).to_contain_text("Tap STOP to stop the robot", timeout=5000)
    return late


@pytest.mark.parametrize("height", [844, 664])
@pytest.mark.parametrize("via", ["home", "drive"])
def test_the_stop_the_line_names_is_on_the_screen(home, servers, via, height):  # noqa: F811
    late = unanswered(home, servers, via, height)
    bar = late.page.locator(BAR)
    expect(bar).to_be_visible(timeout=2000)
    clear_of_the_bar(late)
    at = time.monotonic()
    bar.click()
    late.wait_for(late.robot + "/stop", at)
    late.page.wait_for_timeout(3000)               # past the person's hold on the robot
    expect(bar).to_be_visible()                    # the start may still be taken
    expect(bar).to_be_enabled()
    assert late.sent(late.brain + "/mission/stop") == []


@pytest.mark.parametrize("gone", ["refused late", "another robot", "the next Start"])
@pytest.mark.parametrize("via", ["home", "drive"])
def test_the_stop_bar_goes_with_the_line(home, servers, via, gone):  # noqa: F811
    late = Late(home, servers, via)
    shorten(late.page, START_LIMIT_MS)
    late.tap_start()
    expect(late.line).to_be_visible(timeout=6000)
    bar = late.page.locator(BAR)
    expect(bar).to_be_visible(timeout=2000)
    if gone == "refused late":
        late.start._end(lambda route: route.fulfill(status=409, json={"detail": "the robot is busy"}))
        expect(late.line).to_contain_text("robot is busy")
    elif gone == "another robot":
        if late.rec is None:
            late.rec = Record.__new__(Record)      # for another robot's address only
            late.rec.robot, late.rec.brain, late.rec.page, late.rec.holder = late.robot, late.brain, late.page, None
        late.another_robot()
        expect(late.line).to_contain_text("now goes to another robot")
    else:
        kept = late.start.kept.pop()               # noqa: F841: the first one stays out
        late.page.click(RECORD if via == "drive" else START)
        late.start.wait()
        expect(late.line).to_be_hidden()
    expect(bar).to_be_hidden(timeout=3000)


@pytest.mark.parametrize("via", ["home", "drive"])
def test_a_refused_start_shows_no_stop_bar(home, servers, via):  # noqa: F811
    late = Late(home, servers, via)
    late.tap_start()
    late.start._end(lambda route: route.fulfill(status=409, json={"detail": "the robot is busy"}))
    told = late.line if via == "drive" else late.page.locator(".toast", has_text="robot is busy")
    expect(told).to_contain_text("robot is busy")
    expect(late.page.locator(BAR)).to_be_hidden()


def test_retries_do_not_pull_the_page_back_to_the_line(home, servers):  # noqa: F811
    """Each connect attempt redraws the line in the same words. A person who
    scrolled away stays there (review)."""
    late = unanswered(home, servers, "home", 400)
    page, tries = late.page, []
    page.on("request", lambda r: r.url == late.brain + "/health" and tries.append(r.url))
    page.route(late.brain + "/**", lambda route: route.abort())

    def retries(count):
        end, upto = time.monotonic() + 60, len(tries) + count
        while len(tries) < upto:
            assert time.monotonic() < end, f"{len(tries)} connect attempts"
            page.wait_for_timeout(100)

    retries(1)                                     # the autopilot is given up: retries from here
    page.wait_for_timeout(500)
    page.evaluate("() => window.scrollTo(0, 0)")
    assert late.line.bounding_box()["y"] + late.line.bounding_box()["height"] > \
        page.locator("#stop-bar").bounding_box()["y"]          # a pull back would move the page
    retries(2)
    page.wait_for_timeout(500)
    assert page.evaluate("() => window.scrollY") == 0


def test_records_line_goes_once_its_search_is_seen(home, servers):  # noqa: F811
    """A lost start's search, seen running and then ended: its words and the
    bar do not outlive it (review)."""
    late = unanswered(home, servers, "drive")
    runs = {**_status(late.brain), "running": True, "outcome": "running"}
    late.page.route(late.brain + "/mission/status", lambda route: route.fulfill(json=runs))
    expect(late.line).to_be_hidden(timeout=15000)
    runs.update(running=False, outcome="stopped")
    expect(late.page.locator(BAR)).to_be_hidden(timeout=15000)
    expect(late.line).to_be_hidden()
