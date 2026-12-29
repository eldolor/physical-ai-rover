# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.R: a start tapped before a person's latest Stop, and arriving after
it, is refused, so the Stop holds (docs/plans/ros-alignment/3.399-twin-ux.md,
"3.399.R's bars" and their amendment; the numbers below are its bars').

The page is the real one against a live simulator robot server and autopilot.
A start is held at the page's network, so the order of what the robot server
meets is certain. A search that is let go to the autopilot is changed to the
free rule-based one, because the simulator's world takes no goals and no model
may be called: what the page asked for is checked before that. "Still" is under
2 cm and 2 degrees of the simulator's true pose and odometry in 20 s.
"""
import contextlib
import datetime
import http.server
import json
import os
import re
import threading
import time

import httpx
import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402

from tests.test_ui import browser, free_port, twin_server  # noqa: F401,E402
from tests.test_ui_drive_via_brain_3399 import HOME_LINE, LINE, RECORD, Late, said, shorten  # noqa: E402
from tests.test_ui_operator_words import jargon_hits  # noqa: E402
from tests.test_ui_stage3b import _live  # noqa: E402
from tests.test_ui_survey import takes_goals  # noqa: E402
from tests.ui_waits import past_the_stop  # noqa: E402
from tests.test_ui_twin_status_3399 import CODE, RAW, START, _env, home  # noqa: F401,E402
from tests.test_ui_twin_stuck_3399 import (  # noqa: F401,E402
    HDR, Held, _another, _connected_to, _servers, _settings_connect, _status, quiet)

expect = sync_api.expect
WATCH_S, STILL_CM, STILL_DEG = 20.0, 2.0, 2.0
STOP_AFTER = r"Stop came after"
DPAD_STOP = "#btn-joystick-stop:visible, #btn-stop:visible"


# ---------- what a run is judged by ----------

class Models(http.server.ThreadingHTTPServer):
    """The vision service's address. It counts what is asked of it."""

    def __init__(self):
        self.asked = []

        class Answer(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.server.asked.append(self.path)
                self.send_error(503)

            def log_message(self, *a):
                pass
        super().__init__(("127.0.0.1", 0), Answer)
        threading.Thread(target=self.serve_forever, daemon=True).start()


@pytest.fixture
def models():
    server = Models()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def servers(tmp_path, models):  # noqa: F811
    with _servers(tmp_path, VISION_URL=f"http://127.0.0.1:{models.server_port}") as s:
        yield s


def health(url):
    return httpx.get(url + "/health", timeout=5).json()


def latch(robot):
    return health(robot)["autonomy_latch"]


def mark(robot):
    return health(robot).get("stop_mark")


def truth(robot):
    pose = httpx.get(robot + "/world/pose", headers=HDR, timeout=5).json()
    odo = httpx.get(robot + "/odometry", headers=HDR, timeout=5).json()
    assert pose["x_m"] is not None and odo["usable"], (pose, odo)
    return pose["x_m"], pose["y_m"], pose["heading_deg"], odo["distance_m"]


def moved(a, b):
    """(cm, degrees): the larger of the true shift and the path driven."""
    cm = max(100 * ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5, 100 * abs(a[3] - b[3]))
    return cm, abs((a[2] - b[2] + 180) % 360 - 180)


def stays_still(page, robot, since, for_s=WATCH_S):
    end = time.monotonic() + for_s
    while time.monotonic() < end:
        cm, deg = moved(since, truth(robot))
        assert cm < STILL_CM and deg < STILL_DEG, f"the body moved {cm:.1f} cm and {deg:.1f} degrees"
        page.wait_for_timeout(200)


def another_phone_stops(robot):
    r = httpx.post(robot + "/stop", json={}, timeout=5,
                   headers={**HDR, "x-driver": "twin-dpad", "x-stop-tap": f"other-{time.monotonic_ns()}"})
    assert r.json()["executed"] is True


def a_start(brain, robot, held, timeout=30):
    """Another page's start, by hand, with the mark it held at its tap."""
    body = {"target_object": "unicorn", "policy": "frontier"}
    if held is not None:
        body.update(stop_mark=held, own_stops=[])
    return httpx.post(brain + "/mission/start", json=body, headers=HDR, timeout=timeout)


def search(page, brain, running, timeout=20):
    """Waits, with the page alive, until the autopilot's search runs or is over."""
    end = time.monotonic() + timeout
    while (st := _status(brain))["running"] is not running:
        assert time.monotonic() < end, (running, st["outcome"], st.get("end_reason"))
        page.wait_for_timeout(50)
    return st


def until(page, what, timeout=30):
    end = time.monotonic() + timeout
    while not what():
        assert time.monotonic() < end, "it never came"
        page.wait_for_timeout(200)


def runs_on(page, brain, for_s=1.5):
    """A search runs, and still does after every Stop has been answered."""
    search(page, brain, True)
    page.wait_for_timeout(1000 * for_s)
    st = _status(brain)
    assert st["running"] is True, (st["outcome"], st.get("end_reason"))
    return st


class Scene(Late):
    """A search started from this page: "find" or "survey" on Home, or "drive"
    (Drive via brain) on Record. Its start is held at the page's network."""

    def __init__(self, home, servers, via="find", hold=True):
        self.job = via
        super().__init__(home, servers, "drive" if via == "drive" else "home")
        self.answers, self.bodies = [], []
        if via == "drive":
            self.rec.start = False                     # the real autopilot answers it
        if via == "survey":
            takes_goals(self.page)
            self.page.select_option("#brain-job", "survey")
        self.start.on = hold
        if not hold:
            self.page.route(self.brain + "/mission/start", quiet(self._pass))

    def free_search(self, route):
        """What the page asked for, kept, then the free search in its place."""
        body = json.loads(route.request.post_data)
        self.bodies.append(body)
        assert body.get("job", "find") == ("survey" if self.job == "survey" else "find")
        kept = {k: body[k] for k in ("stop_mark", "own_stops") if k in body}
        return json.dumps({"target_object": "unicorn", "policy": "frontier", **kept})

    def _pass(self, route, lose=False):
        r = route.fetch(post_data=self.free_search(route), timeout=60000)
        self.answers.append((r.status, r.json()))
        route.abort() if lose else route.fulfill(response=r)

    def tap_start(self, wait=True):
        if self.via == "drive":
            self.page.click(RECORD)
        else:
            if self.job == "find":
                self.page.fill("#brain-target", "unicorn")
            expect(self.page.locator(START)).to_be_enabled(timeout=15000)
            expect(self.page.locator(START)).to_have_text("Start")
            self.page.click(START)
        if wait:
            self.start.wait()

    def let_go(self, lose=False):
        """The held start reaches the autopilot; (status, body) of its answer."""
        self.start._end(lambda route: self._pass(route, lose))
        return self.answers[-1]

    def stop(self, who):
        """A person's Stop, answered by the robot server."""
        before = len(self.stops_over())
        if who == "another":
            another_phone_stops(self.robot)
            return
        self.tap_stop()
        end = time.monotonic() + 10
        while len(self.stops_over()) == before:
            assert time.monotonic() < end, "the Stop was not answered"
            self.page.wait_for_timeout(20)

    def stops_over(self):
        return [r for r in self.start.over if r.url == self.robot + "/stop"]

    def drive_tab_stop(self):
        self.page.click("#tab-btn-drive")
        self.page.click(DPAD_STOP)

    def back(self):
        if self.via == "drive":
            self.page.click("#tab-btn-record")
        else:
            self.page.click("#tab-btn-home")

    def words(self, rx, timeout=8000):
        """What the page says, on its line or in a toast, in plain words."""
        place = self.page.locator(f".toast, {LINE}, {HOME_LINE}").filter(
            has_text=re.compile(rx, re.I), visible=True).first
        expect(place).to_be_visible(timeout=timeout)
        text = place.inner_text()
        assert jargon_hits(text) == [] and not RAW.search(text), text
        return text

    def refused(self, answer, models):
        """Bar 1's refusal: 409, no search, no model asked."""
        status, body = answer
        assert status == 409, f"the start was accepted: {status} {body}"
        st = _status(self.brain)
        assert st["running"] is False and st.get("mission_id") is None, st
        assert models.asked == []


# ---------- bar 1: the fault ----------

@pytest.mark.parametrize("via,who,earlier", [
    ("find", "this", False), ("find", "another", False), ("find", "this", True), ("find", "another", True),
    ("survey", "this", False), ("survey", "another", False),
    ("drive", "this", False), ("drive", "another", False), ("drive", "another", True)])
def test_a_start_that_arrives_after_a_stop_is_refused(home, servers, models, via, who, earlier):  # noqa: F811
    """`earlier`: this page also tapped a Stop before its Start, which must
    neither save the start nor be blamed."""
    s = Scene(home, servers, via)
    if earlier:
        s.drive_tab_stop()
        s.wait_for(s.robot + "/stop")
        s.back()
    s.tap_start()
    s.stop(who)
    before, at = latch(s.robot), truth(s.robot)
    assert before == {"by": "twin-dpad", "lapsed": False}
    s.refused(s.let_go(), models)
    text = s.words(STOP_AFTER)
    assert "tap Start again" in text, text
    stays_still(s.page, s.robot, at)
    assert latch(s.robot) == before
    s.refused(s.answers[-1], models)
    s.shows_no_search()


@pytest.mark.parametrize("via", ["find", "survey"])
def test_a_stop_before_the_request_leaves_cancels_the_start(home, servers, via):  # noqa: F811
    """A4, a guard: the page still waits, so it posts nothing at all."""
    s = Scene(home, servers, via)
    hold = Held(s.page, s.robot + "/health")
    s.tap_start(wait=False)
    hold.wait()
    s.page.wait_for_timeout(300)
    s.drive_tab_stop()
    s.wait_for(s.robot + "/stop")
    hold.release()
    said(s.page, "Start canceled")
    s.page.wait_for_timeout(1500)
    assert s.sent(s.brain + "/mission/start") == [] and _status(s.brain)["running"] is False


CONTROLS = ["stop bar", "buttons", "joystick", "drive screen", "home stop", "record stop", "close"]


def tap_control(s, control):
    page = s.page
    if control == "stop bar":
        expect(page.locator("#btn-stop-bar")).to_be_visible(timeout=10000)
        page.click("#btn-stop-bar")
    elif control == "drive screen":                # over Drive via brain's full screen
        expect(page.locator("#guide-fullscreen")).to_have_class(re.compile("active"))
        expect(page.locator("#btn-stop-bar")).to_be_visible(timeout=10000)
        page.click("#btn-stop-bar")
    elif control in ("buttons", "joystick"):
        page.click("#tab-btn-drive")
        page.click("#btn-stop" if control == "buttons" else "#btn-joystick-stop")
    elif control == "home stop":
        page.click(START)
    elif control == "record stop":                 # under the full screen, for a keyboard or a reader
        page.evaluate("() => document.getElementById('btn-guidance').click()")
    else:
        page.click("#btn-guidance-close")


def scene_for(home, servers, control):
    """A search under way on the tab that has this control."""
    s = Scene(home, servers, "drive" if control in ("drive screen", "record stop", "close") else "find", hold=False)
    if control == "buttons":
        s.page.route(s.robot + "/wheels", quiet(
            lambda r: r.fulfill(status=404, json={"detail": "Not Found"}) if r.request.method == "GET"
            else r.continue_()))
        s.page.reload(wait_until="load")
        _connected_to(s.page, s.brain)
    s.tap_start(wait=False)
    runs_on(s.page, s.brain, 0.5)
    if s.via == "home":
        expect(s.page.locator(START)).to_have_text("Stop", timeout=10000)
    else:
        expect(s.page.locator(RECORD)).to_have_text("Stop", timeout=10000)
    return s


@pytest.mark.parametrize("control", CONTROLS)
def test_a_tap_on_any_stop_counts(home, servers, control):  # noqa: F811
    """Another page's start, tapped before this tap and arriving after it."""
    s = scene_for(home, servers, control)
    held, since = mark(s.robot), time.monotonic()
    tap_control(s, control)
    search(s.page, s.brain, False)
    s.page.wait_for_timeout(1000)
    r = a_start(s.brain, s.robot, held)
    assert r.status_code == 409, f"the start was accepted: {r.text}"
    assert len(s.sent(s.robot + "/stop", since)) == 1
    assert mark(s.robot)["count"] == held["count"] + 1       # one tap, one Stop
    assert latch(s.robot) == {"by": "twin-dpad", "lapsed": False}


# ---------- bar 2: a lost answer ----------

@pytest.mark.parametrize("via", ["find", "drive"])
def test_a_refused_start_whose_answer_is_lost_moves_nothing(home, servers, models, via):  # noqa: F811
    s = Scene(home, servers, via)
    s.tap_start()
    s.stop("this")
    before, at = latch(s.robot), truth(s.robot)
    s.refused(s.let_go(lose=True), models)
    stays_still(s.page, s.robot, at)
    assert latch(s.robot) == before


@pytest.mark.parametrize("via", ["find", "drive"])
def test_a_stop_holds_over_a_start_whose_answer_was_lost(home, servers, via):  # noqa: F811
    """Accepted before the Stop, its answer lost: the Stop ends it, as today."""
    s = Scene(home, servers, via)
    s.tap_start()
    assert s.let_go(lose=True)[0] == 200
    runs_on(s.page, s.brain, 0.3)
    s.stop("another")
    search(s.page, s.brain, False)
    stays_still(s.page, s.robot, truth(s.robot))
    assert latch(s.robot) == {"by": "twin-dpad", "lapsed": False}


@pytest.mark.parametrize("via", ["find", "drive"])
def test_a_start_taken_before_the_stop_and_heard_after_it_is_stopped_again(home, servers, via):  # noqa: F811
    """3.399.Q's criterion 7, on servers that keep the mark: the autopilot took
    this start before the STOP, and only its answer is late. The STOP ends the
    search at the robot. The page still sends its own stop within 1 s of the
    answer, and the body stays where the STOP left it."""
    s = Scene(home, servers, via)
    late = []

    def take(route):                               # run by the autopilot; its answer kept
        late.append((route, route.fetch(post_data=s.free_search(route), timeout=60000)))
    s.page.unroute(s.brain + "/mission/start")
    s.page.route(s.brain + "/mission/start", quiet(take))
    s.start.wait = lambda: until(s.page, lambda: late)
    s.tap_start()
    assert late[0][1].status == 200
    runs_on(s.page, s.brain, 0.5)
    s.stop("this")
    search(s.page, s.brain, False)
    at = truth(s.robot)
    assert latch(s.robot) == {"by": "twin-dpad", "lapsed": False}
    before = s.sent(s.brain + "/mission/stop")     # the STOP bar's own, if it showed a search
    t0 = time.monotonic()
    late[0][0].fulfill(response=late[0][1])
    s.wait_for(s.brain + "/mission/stop", t0, timeout=1)
    s.words("^Stopped")
    stays_still(s.page, s.robot, at)
    assert len(s.sent(s.brain + "/mission/stop")) == len(before) + 1
    assert _status(s.brain)["running"] is False and latch(s.robot)["by"] == "twin-dpad"
    s.shows_no_search()


# ---------- bar 3: a restart of the robot server ----------

class Restartable:
    """A robot server that can be ended and begun again at its own address."""

    def __init__(self, cwd, models):
        self.port, bp = free_port(), free_port()
        self.cwd, self.up = cwd, contextlib.ExitStack()
        self.env = {**_env(cwd, self.port), "VISION_URL": f"http://127.0.0.1:{models.server_port}"}
        self.robot = self.up.enter_context(_live("robot.server:app", self.port, self.env, cwd))
        self.end_brain = contextlib.ExitStack()
        self.brain = self.end_brain.enter_context(_live("control.brain_server:app", bp, self.env, cwd))

    def restart(self):
        self.up.close()
        self.up.enter_context(_live("robot.server:app", self.port, self.env, self.cwd))

    def __iter__(self):
        return iter((self.robot, self.brain, {"brain": self.end_brain.close}))

    def close(self):
        self.end_brain.close()
        self.up.close()


@pytest.fixture
def restartable(tmp_path, models):
    stack = Restartable(tmp_path, models)
    yield stack
    stack.close()


@pytest.mark.parametrize("via", ["find", "drive"])
def test_a_start_tapped_before_a_restart_is_refused_and_the_next_goes(home, restartable, models, via):  # noqa: F811
    s = Scene(home, restartable, via)
    another_phone_stops(s.robot)                   # counts 1; the new run's count is lower
    s.page.wait_for_timeout(3000)                  # the page has read it
    s.tap_start()
    old = json.loads(s.start.kept[0][0].request.post_data).get("stop_mark")
    restartable.restart()
    s.refused(s.let_go(), models)
    assert old["count"] == 1
    assert s.answers[-1][1]["refused"] == "restarted"
    assert "robot restarted" in s.words("restarted")
    s.page.route(s.brain + "/mission/start", quiet(s._pass))
    s.page.wait_for_timeout(500)
    s.tap_start(wait=False)
    runs_on(s.page, s.brain)
    assert s.bodies[-1]["stop_mark"]["run"] != old["run"]


class Marks:
    """The robot's /health, with the mark a test says; one can be held back."""

    def __init__(self, page, robot):
        self.run, self.count, self.hold, self.kept = "r1", 3, False, []
        self.latch = None
        page.route(robot + "/health", quiet(self._answer))
        self.page = page

    def _answer(self, route):
        body = route.fetch().json()
        body["autonomy_latch"] = self.latch
        body["stop_mark"] = None if self.run is None else {"run": self.run, "count": self.count}
        if self.hold:
            self.hold = False
            self.kept.append((route, body))
        else:
            route.fulfill(json=body, headers={"access-control-allow-origin": "*"})

    def say(self, run, count, wait=True):
        self.run, self.count = run, count
        if wait:
            self.read()

    def read(self, n=2):
        """Two reads begun after now have been answered."""
        for _ in range(n):
            with self.page.expect_response("**/health", timeout=15000):
                pass
        self.page.wait_for_timeout(100)

    def hold_one(self):
        self.hold = True
        end = time.monotonic() + 15
        while not self.kept:
            assert time.monotonic() < end, "no /health to hold"
            self.page.wait_for_timeout(20)

    def let_go(self):
        [(route, body)] = self.kept
        route.fulfill(json=body, headers={"access-control-allow-origin": "*"})
        self.page.wait_for_timeout(300)


def sent_mark(s):
    """What the page's Start carries now; the Start itself is refused here."""
    s.start.on = True
    s.tap_start()
    body = json.loads(s.start.kept[0][0].request.post_data)
    s.start._end(lambda route: route.fulfill(status=409, json={"detail": "a test"}))
    s.page.wait_for_timeout(300)
    return body.get("stop_mark")


@pytest.fixture
def marks(home, servers):  # noqa: F811
    """The scene, its robot's marks said by the test."""
    s = Scene(home, servers)
    m = Marks(s.page, s.robot)
    m.read()
    yield s, m


def test_an_older_answer_never_lowers_the_mark(marks):
    s, m = marks
    m.say("r2", 0)                                 # the robot restarted
    assert sent_mark(s) == {"run": "r2", "count": 0}
    m.say("r2", 5)
    assert sent_mark(s) == {"run": "r2", "count": 5}
    m.say("r2", 4)                                 # an older answer of the same run
    assert sent_mark(s) == {"run": "r2", "count": 5}


def test_a_late_answer_of_an_earlier_run_never_replaces_the_new_one(marks):
    """A6: a read of /health that is out since before the restart. It is the one
    the page sends once a Start is refused, which has no time limit, so the page
    does take its late answer."""
    s, m = marks
    s.tap_start()
    m.read(1)                                      # the next 2 s read is not due yet
    m.hold = True
    s.start._end(lambda route: route.fulfill(status=409, json={
        "detail": "a test", "refused": "stopped_since", "stop_mark": {"run": "r1", "count": 3}}))
    [(route, body)] = m.kept
    assert body["stop_mark"]["run"] == "r1"
    m.say("r2", 1)
    s.page.wait_for_timeout(4000)                  # longer than any limit on a read
    with s.page.expect_event("requestfinished", lambda r: r == route.request, timeout=5000):
        m.let_go()                                 # taken by the page, not aborted before
    assert sent_mark(s) == {"run": "r2", "count": 1}


# ---------- bar 5: a true first tap starts ----------

@pytest.mark.parametrize("control", CONTROLS)
def test_the_first_start_after_ones_own_stop_goes(home, servers, control):  # noqa: F811
    s = scene_for(home, servers, control)
    tap_control(s, control)
    search(s.page, s.brain, False)
    s.back()
    if s.via == "drive":
        expect(s.page.locator(RECORD)).to_have_text("Start", timeout=10000)
        expect(s.page.locator(RECORD)).to_be_enabled(timeout=10000)
    else:
        expect(s.page.locator(START)).to_have_text("Start", timeout=10000)
    past_the_stop(s.page)
    s.tap_start(wait=False)
    runs_on(s.page, s.brain)
    assert s.answers[-1][0] == 200 and len(s.answers) == 2, s.answers
    assert latch(s.robot) is None


@pytest.mark.parametrize("via", ["find", "survey", "drive"])
def test_with_no_stop_the_first_tap_starts(home, servers, via):  # noqa: F811
    s = Scene(home, servers, via, hold=False)
    s.tap_start(wait=False)
    runs_on(s.page, s.brain)
    assert [a[0] for a in s.answers] == [200] and s.bodies[0]["stop_mark"] == mark(s.robot)


@pytest.mark.parametrize("via", ["find", "drive"])
def test_a_start_waits_for_the_answer_to_ones_own_stop(home, servers, via):  # noqa: F811
    s = Scene(home, servers, via, hold=False)
    stop = Held(s.page, s.robot + "/stop")
    s.drive_tab_stop()
    stop.wait()
    s.back()
    s.tap_start(wait=False)
    s.page.wait_for_timeout(1500)
    assert s.answers == [], "it did not wait for its own Stop"
    if via == "find":
        expect(s.page.locator(START)).to_contain_text("Waiting for your Stop")
    stop.release()
    runs_on(s.page, s.brain)
    assert [a[0] for a in s.answers] == [200] and len(s.bodies[0]["own_stops"]) == 1


@pytest.mark.parametrize("via", ["find", "drive"])
def test_a_stop_with_no_answer_in_4_s_cancels_the_start(home, servers, via):  # noqa: F811
    s = Scene(home, servers, via, hold=False)
    stop = Held(s.page, s.robot + "/stop")
    s.drive_tab_stop()
    stop.wait()
    s.back()
    t0 = time.monotonic()
    s.tap_start(wait=False)
    s.words("hasn't answered your Stop yet, so nothing started", timeout=10000)
    assert 3.5 < time.monotonic() - t0 < 8.0
    stop.release()
    s.page.wait_for_timeout(1500)
    assert s.answers == [] and _status(s.brain)["running"] is False
    s.shows_no_search()
    s.tap_start(wait=False)
    runs_on(s.page, s.brain)


def test_go_check_carries_the_mark_of_its_tap(home, servers):  # noqa: F811
    """The third way to start a search from this page, "Where did you last see
    it?", lost its start altogether in this step's first version."""
    s = Scene(home, servers, "find")
    s.page.route(re.compile(re.escape(s.brain) + r"/mission/last-seen"), quiet(lambda route: route.fulfill(json={
        "status": "seen", "name": "unicorn", "place": {"x_m": 1.0, "y_m": 1.0}, "doubtful": False,
        "when": {"ended": time.time()}, "places": 1, "frame_id": "map-ui", "source": "report"})))
    s.page.fill("#brain-target", "unicorn")
    s.page.click("#btn-last-seen")
    held = mark(s.robot)
    s.page.click("#btn-last-seen-go", timeout=10000)
    s.start.wait()
    another_phone_stops(s.robot)
    at = truth(s.robot)
    assert s.let_go()[0] == 409, "the start was accepted"
    assert s.bodies[0]["stop_mark"] == held
    stays_still(s.page, s.robot, at, for_s=5)


@pytest.mark.parametrize("older", [True, False])
def test_a_422_drops_the_mark_only_if_the_autopilot_is_older(home, servers, older):  # noqa: F811
    """Review: one put back to an older version refuses the mark's fields so."""
    s = Scene(home, servers, "find")
    s.tap_start()
    if older:
        s.page.route(s.brain + "/health", quiet(lambda route: route.fulfill(json={
            k: v for k, v in route.fetch().json().items() if k != "stop_mark"})))
    s.start._end(lambda route: route.fulfill(status=422, json={"detail": "Extra inputs are not permitted"}))
    expect(s.page.locator(START)).to_be_enabled(timeout=10000)
    s.page.wait_for_timeout(1000)
    s.start.on = True
    s.tap_start()
    [body] = [json.loads(route.request.post_data) for route, _ in s.start.kept]
    s.start.drop()
    assert ("stop_mark" in body, "own_stops" in body) == (not older, not older), body


@pytest.mark.parametrize("first", ["answered", "lost"])
def test_a_start_after_the_stop_of_a_held_drive_goes(home, servers, first):  # noqa: F811
    """STOP with a drive post still out sends a second stop behind it. A5: both
    carry the tap's one ID, so they count once, also with the first one lost."""
    s = Scene(home, servers, hold=False)
    page = s.page
    wheels = Held(page, s.robot + "/wheels", on=False)
    page.route(s.robot + "/wheels", quiet(lambda r: r.fallback() if r.request.method == "POST" else r.continue_()))
    page.click("#tab-btn-drive")
    page.wait_for_function("() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'",
                           timeout=10000)
    held = mark(s.robot)
    box = page.locator("#joystick").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    wheels.on = True
    page.mouse.move(x, y - box["height"] * 0.4, steps=4)
    wheels.wait()
    ids = []

    def stop(route):
        ids.append(route.request.headers.get("x-stop-tap"))
        if first == "lost" and len(ids) == 1:
            route.fetch()
            route.abort()
        else:
            route.continue_()
    page.route(s.robot + "/stop", quiet(stop))
    page.evaluate("() => document.getElementById('btn-stop').click()")
    page.mouse.up()
    page.wait_for_timeout(300)
    s.back()
    page.fill("#brain-target", "unicorn")
    t0 = time.monotonic()
    s.tap_start(wait=False)
    page.wait_for_timeout(700)                     # the drive post is still out, so the second stop is too
    assert s.sent(s.brain + "/mission/start", t0) == []
    wheels.release()
    runs_on(page, s.brain)
    assert len(ids) == 2 and ids[0] == ids[1], ids
    assert mark(s.robot)["count"] == held["count"] + 1
    assert [a[0] for a in s.answers] == [200], s.answers


@pytest.mark.parametrize("via", ["find", "drive"])
def test_a_stop_this_page_has_not_heard_of_refuses_the_first_tap_only(home, servers, models, via):  # noqa: F811
    s = Scene(home, servers, via)
    seen = Marks(s.page, s.robot) if via == "find" else None
    if seen:                                       # the page's reads stand still at what it knew
        m = mark(s.robot) or {"run": None, "count": 0}
        seen.say(m["run"], m["count"])
    s.tap_start()
    another_phone_stops(s.robot)
    s.refused(s.let_go(), models)
    s.words(STOP_AFTER)
    if seen:
        s.page.unroute(s.robot + "/health")
    s.page.route(s.brain + "/mission/start", quiet(s._pass))
    s.tap_start(wait=False)
    runs_on(s.page, s.brain)
    assert latch(s.robot) is None


# ---------- bar 6: fixed at the tap ----------

def test_a_stop_after_the_tap_counts_however_long_the_page_waits(home, servers, models):  # noqa: F811
    """The page reads a new mark between the tap and its request, and does not send it."""
    s = Scene(home, servers, hold=False)
    goal = Held(s.page, s.robot + "/world/goal", ask=False)
    at_tap = mark(s.robot)
    s.tap_start(wait=False)
    goal.wait()
    another_phone_stops(s.robot)
    s.page.wait_for_timeout(1500)                  # under the 2 s this read may take
    goal._end(lambda route: route.fulfill(status=501, json={"detail": "no goals"}))
    end = time.monotonic() + 10
    while not s.answers:
        assert time.monotonic() < end
        s.page.wait_for_timeout(50)
    s.refused(s.answers[-1], models)
    assert s.bodies[-1]["stop_mark"] == at_tap


@pytest.mark.parametrize("since", ["another phone's Stop", "this page's own"])
def test_drive_via_brains_mark_and_stops_are_those_of_its_tap(home, servers, models, since):  # noqa: F811
    """The same on Record, where the page reads the robot's /health and sends it a
    frame between the tap and the start. This page's own later Stop cancels it."""
    s = Scene(home, servers, "drive", hold=False)
    s.drive_tab_stop()                             # one Stop of its own before the tap
    s.wait_for(s.robot + "/stop")
    s.page.wait_for_timeout(2500)                  # and its mark read
    s.back()
    at_tap = mark(s.robot)
    frame = Held(s.page, s.robot + "/teleop/frame", ask=False)
    s.tap_start(wait=False)
    frame.wait()
    if since == "this page's own":
        s.page.evaluate("() => document.getElementById('btn-stop').click()")
        until(s.page, lambda: mark(s.robot)["count"] == at_tap["count"] + 1, 5)
    else:
        another_phone_stops(s.robot)
    s.page.wait_for_timeout(2500)                  # the page has read the new mark
    frame._end(lambda route: route.fallback())
    if since == "this page's own":
        said(s.page, "Start canceled")
        s.page.wait_for_timeout(1000)
        assert s.answers == [] and _status(s.brain)["running"] is False
        return
    until(s.page, lambda: s.answers, 10)
    s.refused(s.answers[-1], models)
    assert s.bodies[-1]["stop_mark"] == at_tap and len(s.bodies[-1]["own_stops"]) == 1


# ---------- bars 7 and 8: a page, an autopilot or a robot that is older ----------

def test_a_start_with_no_mark_says_what_to_do_and_the_next_goes(home, servers, models):  # noqa: F811
    s = Scene(home, servers)
    m = Marks(s.page, s.robot)
    m.say(None, 0)                                 # the page holds no mark
    another_phone_stops(s.robot)
    s.tap_start()
    assert "stop_mark" not in json.loads(s.start.kept[0][0].request.post_data)
    s.refused(s.let_go(), models)
    assert s.answers[-1][1]["refused"] == "no_mark"
    assert "reload the page" in s.words("Someone pressed Stop")
    s.page.unroute(s.robot + "/health")
    s.page.route(s.brain + "/mission/start", quiet(s._pass))
    s.page.wait_for_timeout(2500)
    s.tap_start(wait=False)
    runs_on(s.page, s.brain)


def older_brain(s):
    """The autopilot's /health without the field, as an older one's is."""
    def answer(route):
        body = route.fetch().json()
        body.pop("stop_mark", None)
        if s.via == "drive":
            body.update(records_streams=True, recording_allowed=True)
        route.fulfill(json=body, headers={"access-control-allow-origin": "*"})
    s.old = quiet(answer)
    s.page.route(s.brain + "/health", s.old)
    s.page.reload(wait_until="load")
    _connected_to(s.page, s.brain)
    s.back()


@pytest.mark.parametrize("via", ["find", "drive"])
def test_an_older_autopilot_under_a_stop_is_named_and_works_once_updated(home, servers, via):  # noqa: F811
    s = Scene(home, servers, via, hold=False)
    older_brain(s)
    another_phone_stops(s.robot)
    s.page.wait_for_timeout(2500)
    s.tap_start(wait=False)
    text = s.words("too old")
    assert "Update the autopilot" in text and "by hand" in text
    assert s.sent(s.brain + "/mission/start") == [] and _status(s.brain)["running"] is False
    assert latch(s.robot)["by"] == "twin-dpad"
    r = httpx.post(s.robot + "/action", json={"action": "LEFT", "angle": 15}, timeout=10,
                   headers={**HDR, "x-driver": "twin-dpad"})
    assert r.json()["executed"] is True            # by hand it still drives
    s.page.wait_for_timeout(1500)                  # that press's hold runs out
    s.page.unroute(s.brain + "/health", s.old)     # updated under the page
    s.tap_start(wait=False)
    runs_on(s.page, s.brain)


def test_an_older_autopilot_with_no_stop_starts_as_today(home, servers):  # noqa: F811
    s = Scene(home, servers, hold=False)
    older_brain(s)
    s.tap_start(wait=False)
    runs_on(s.page, s.brain)
    assert "stop_mark" not in s.bodies[0] and "own_stops" not in s.bodies[0]
    expect(s.page.locator(".toast", has_text="too old")).to_have_count(0)


def test_a_robot_server_with_no_mark_starts_as_today(home, servers):  # noqa: F811
    s = Scene(home, servers, hold=False)
    Marks(s.page, s.robot).say(None, 0)
    s.tap_start(wait=False)
    runs_on(s.page, s.brain)
    assert "stop_mark" not in s.bodies[0]


# ---------- A1, bar 9: the page's words ----------

REFUSALS = {"stopped_since": "Stop came after", "restarted": "robot restarted", "no_mark": "pressed Stop",
            "no_answer": "didn't answer the autopilot", "waiting": "waiting for the robot"}


@pytest.mark.parametrize("via", ["find", "drive"])
def test_each_refusal_is_said_in_plain_words(home, servers, via):  # noqa: F811
    s = Scene(home, servers, via)
    for refused, rx in REFUSALS.items():
        s.start.on = True
        s.tap_start()
        s.start._end(lambda route, r=refused: route.fulfill(
            status=503 if r in ("no_answer", "waiting") else 409,
            json={"detail": "RAW detail_" + r, "refused": r, "stop_mark": None}))
        text = s.words(rx)
        assert "tap Start again" in text.replace("Tap", "tap") and "RAW" not in text, text
        s.shows_no_search()


# ---------- A3: Home's Stop, Record's Stop and Close reach both ----------

BOTH = ["home stop", "record stop", "close"]


@pytest.mark.parametrize("control", BOTH)
@pytest.mark.parametrize("side", ["robot", "brain"])
@pytest.mark.parametrize("how", ["held", "fails"])
def test_neither_request_of_a_stop_waits_for_the_other(home, servers, control, side, how):  # noqa: F811
    s = scene_for(home, servers, control)
    url = s.robot + "/stop" if side == "robot" else s.brain + "/mission/stop"
    other = s.brain + "/mission/stop" if side == "robot" else s.robot + "/stop"
    stuck = Held(s.page, url, ask=False)
    t0 = time.monotonic()
    tap_control(s, control)
    if how == "fails":
        stuck.wait()
        stuck.drop()
    s.wait_for(other, t0, timeout=2)
    search(s.page, s.brain, False, timeout=5)      # the other one ends it
    if how == "held":
        stuck.wait()
    s.page.wait_for_timeout(500)
    if side == "robot":
        assert latch(s.robot) is None              # this Stop never got there
        if how == "fails":
            text = s.words("didn't reach the robot")
            assert "switch it off" in text
    else:
        assert latch(s.robot) == {"by": "twin-dpad", "lapsed": False}
        assert _status(s.brain)["end_via"] == "brain_stop"
    if how == "held":
        stuck._end(lambda route: route.continue_())
    assert len(s.sent(s.robot + "/stop", t0)) == 1


@pytest.mark.parametrize("first", ["robot", "brain"])
def test_the_card_reads_the_same_whichever_side_the_stop_reached_first(home, servers, first):  # noqa: F811
    s = scene_for(home, servers, "home stop")
    late = Held(s.page, s.brain + "/mission/stop" if first == "robot" else s.robot + "/stop", ask=False)
    tap_control(s, "home stop")
    late.wait()
    search(s.page, s.brain, False, timeout=5)
    late._end(lambda route: route.continue_())
    expect(s.page.locator(START)).to_have_text("Start", timeout=10000)
    st = _status(s.brain)
    assert (st["outcome"], st["end_via"], st["end_reason"]) == ("cancelled", "brain_stop", "mission loop cancelled")
    assert "stopped" in s.page.locator("#mission-card").inner_text().lower()


@pytest.mark.parametrize("how", ["no search", "search over"])
def test_a_close_with_no_search_latches_nothing(home, servers, how):  # noqa: F811
    s = Scene(home, servers, "drive", hold=False)
    if how == "no search":                         # Robot view, not driven by the autopilot
        s.page.evaluate("() => { const b = document.getElementById('cfg-drive-via-brain');"
                        " if (b.checked) b.click(); }")
        s.page.click(RECORD)
        expect(s.page.locator("#guide-fullscreen")).to_have_class(re.compile("active"), timeout=15000)
    else:
        s.tap_start(wait=False)
        runs_on(s.page, s.brain, 0.5)
        ended_elsewhere(s)
    held = mark(s.robot)
    s.page.click("#btn-guidance-close")
    s.page.wait_for_timeout(1000)
    assert latch(s.robot) is None and mark(s.robot) == held
    assert s.sent(s.robot + "/stop") == []


def ended_elsewhere(s):
    """The walk's search is ended by another page, and this one has read it."""
    httpx.post(s.brain + "/mission/stop", headers=HDR, timeout=10)
    expect(s.page.locator("#btn-guidance-resume")).to_have_class(re.compile("visible"), timeout=15000)


def test_records_stop_counts_once_the_walks_search_ended_elsewhere(home, servers):  # noqa: F811
    """Second opinion: only Close is let off then (A3). Stop is a Stop."""
    s = scene_for(home, servers, "record stop")
    ended_elsewhere(s)
    held = mark(s.robot)
    tap_control(s, "record stop")
    s.page.wait_for_timeout(1000)
    r = a_start(s.brain, s.robot, held)
    assert r.status_code == 409, f"the start was accepted: {r.text}"
    assert mark(s.robot)["count"] == held["count"] + 1
    assert latch(s.robot) == {"by": "twin-dpad", "lapsed": False}


def test_a_close_counts_when_only_another_autopilot_has_no_search(home, servers):  # noqa: F811
    """The page has turned to another autopilot, whose status says no search. The
    walk's own still runs one, so its Close is a Stop."""
    s = scene_for(home, servers, "close")
    other = _another(s.page, s.brain, running=False, outcome="cancelled")
    _settings_connect(s.page, "brain", other)
    _connected_to(s.page, other)
    expect(s.page.locator("#btn-guidance-resume")).to_have_class(re.compile("visible"), timeout=15000)
    assert _status(s.brain)["running"] is True
    held = mark(s.robot)
    tap_control(s, "close")
    s.page.wait_for_timeout(1000)
    r = a_start(s.brain, s.robot, held)
    assert r.status_code == 409, f"the start was accepted: {r.text}"
    assert mark(s.robot)["count"] == held["count"] + 1


def no_video(page):
    """The camera's picture never comes, as while it still loads."""
    page.evaluate("""() => {
        Object.defineProperty(HTMLVideoElement.prototype, 'videoWidth', {get: () => 0});
        window.addEventListener('loadedmetadata', (e) => e.stopImmediatePropagation(), true); }""")


def test_a_close_while_the_camera_still_loads_counts(home, servers):  # noqa: F811
    """Second opinion: a walk tapped with Drive via brain on is starting from its
    tap. Nothing was asked of the autopilot yet, so the Stop says it ends no
    search. Record's own button still reads Start then, so Close is the control."""
    s = Scene(home, servers, "drive", hold=False)
    no_video(s.page)
    asked = []
    s.page.on("request", lambda r: asked.append(r.headers)
              if r.method == "POST" and r.url == s.robot + "/stop" else None)
    s.tap_start(wait=False)
    expect(s.page.locator("#guide-fullscreen")).to_have_class(re.compile("active"), timeout=15000)
    s.page.wait_for_timeout(500)
    expect(s.page.locator(RECORD)).to_have_text("Start")
    held = mark(s.robot)
    s.page.click("#btn-guidance-close")
    s.page.wait_for_timeout(1000)
    r = a_start(s.brain, s.robot, held)
    assert r.status_code == 409, f"the start was accepted: {r.text}"
    assert mark(s.robot)["count"] == held["count"] + 1
    assert len(asked) == 1 and "x-stop-ends" not in asked[0], asked
    assert s.answers == [] and s.sent(s.brain + "/mission/stop") == []
    s.shows_no_search()


def link_down(s):
    """One failed connect marks the robot's link down. Its other routes answer."""
    frames = quiet(lambda route: route.abort())
    s.page.route(s.robot + "/frame*", frames)
    _settings_connect(s.page, "robot", s.robot)
    expect(s.page.locator("#connection-status")).not_to_contain_text("Connected", timeout=15000)
    s.page.wait_for_timeout(1000)


def test_homes_stop_is_sent_with_the_robot_link_marked_down(home, servers):  # noqa: F811
    """Review: one failed connect marks the link down, and a Stop may still get
    through. It is sent, and counts."""
    s = scene_for(home, servers, "home stop")
    held = mark(s.robot)
    link_down(s)
    tap_control(s, "home stop")
    s.wait_for(s.robot + "/stop")
    search(s.page, s.brain, False)
    assert latch(s.robot) == {"by": "twin-dpad", "lapsed": False}
    assert mark(s.robot)["count"] == held["count"] + 1


# ---------- M97: the STOP bar with the robot's link marked down ----------

def bar_scene(home, servers, up):
    """The bar is up with the link marked down, for each thing that brings it:
    a search, Drive via brain, or a line that says to tap STOP (no search)."""
    if up == "line":
        s = Scene(home, servers)
        s.tap_start()
        s.start.drop()
        expect(s.line).to_contain_text("Tap STOP to stop the robot", timeout=5000)
    else:
        s = scene_for(home, servers, "stop bar" if up == "search" else "drive screen")
    link_down(s)
    watch_the_bar(s)
    return s


def watch_the_bar(s):
    """From here: each /stop's headers, and by the page's own clock each toast,
    each request and the moment the bar's button is back."""
    expect(s.page.locator("#btn-stop-bar")).to_be_visible(timeout=5000)
    watch(s, "#btn-stop-bar")


def watch(s, button):
    s.stop_asked = []
    s.page.on("request", lambda r: s.stop_asked.append(r.headers)
              if r.method == "POST" and r.url == s.robot + "/stop" else None)
    s.page.evaluate("""(button) => { window.said = []; window.asked = []; window.backAt = null;
        const own = window.fetch, btn = document.getElementById('btn-stop-bar');
        window.fetch = function (url, how) {
            window.asked.push([performance.now(), String(url)]); return own.call(window, url, how); };
        new MutationObserver(() => { if (!btn.disabled) window.backAt = performance.now(); })
            .observe(btn, {attributes: true, attributeFilter: ['disabled']});
        new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach(
            (n) => window.said.push([performance.now(), n.textContent]))))
            .observe(document.getElementById('toast-stack'), {childList: true});
        // 3.399.AB: a Stop goes on the press. A click is a tap only if no pointer made it.
        const tapped = (e) => { if (e.type === 'pointerdown' || e.detail === 0) window.tappedAt = e.timeStamp; };
        document.querySelectorAll(button).forEach((b) => { b.addEventListener('pointerdown', tapped, true);
            b.addEventListener('click', tapped, true); }); }""", button)


def toasts(s):
    """[(ms after the tap, words)] of every toast since the tap."""
    return [(at, words) for at, words in s.page.evaluate(
        "() => window.said.map(([at, w]) => [at - window.tappedAt, w])") if at >= 0]


@pytest.mark.parametrize("up", ["search", "drive", "line"])
def test_a_stop_bar_tap_counts_with_the_robot_link_marked_down(home, servers, models, up):  # noqa: F811
    """A start tapped before it is refused, and the body stays. One tap, one ID,
    one post, which says that it ends a search only if there is one."""
    s = bar_scene(home, servers, up)
    held, t0 = mark(s.robot), time.monotonic()
    s.page.click("#btn-stop-bar")
    search(s.page, s.brain, False)
    s.page.wait_for_timeout(1000)
    at = truth(s.robot)
    asked = list(models.asked)
    r = a_start(s.brain, s.robot, held)
    assert r.status_code == 409, f"the start was accepted: {r.text}"
    stays_still(s.page, s.robot, at, 5)
    assert mark(s.robot)["count"] == held["count"] + 1
    assert latch(s.robot) == {"by": "twin-dpad", "lapsed": False}
    assert len(s.stop_asked) == 1 and s.stop_asked[0]["x-stop-tap"], s.stop_asked
    assert s.stop_asked[0].get("x-stop-ends") == (None if up == "line" else "search")
    assert len(s.sent(s.brain + "/mission/stop", t0)) == (0 if up == "line" else 1)
    said = [w for _, w in toasts(s)]
    assert not [w for w in said if "nothing was stopped" in w or "switch it off" in w], said
    assert models.asked == asked


@pytest.mark.parametrize("robot_is", ["silent", "gone"])
@pytest.mark.parametrize("up", ["search", "drive"])
def test_the_autopilots_stop_waits_for_no_robot_and_the_bar_comes_back(home, servers, up, robot_is):  # noqa: F811
    """The robot never answers, or cannot be reached. The autopilot's stop goes
    at once and ends the search, and one message is said about both."""
    s = bar_scene(home, servers, up)
    s.page.route(s.robot + "/stop", quiet(lambda route: route.abort() if robot_is == "gone" else None))
    t0 = time.monotonic()
    s.page.click("#btn-stop-bar")
    s.wait_for(s.brain + "/mission/stop", t0)
    search(s.page, s.brain, False)
    s.page.wait_for_function("() => window.backAt !== null", timeout=15000)
    asked, back = s.page.evaluate("""(url) => [window.asked.find(([at, u]) => at >= window.tappedAt && u === url)[0]
        - window.tappedAt, window.backAt - window.tappedAt]""", s.brain + "/mission/stop")
    assert asked < 100 and back < 4500, (asked, back)
    s.page.wait_for_timeout(1000)
    said = [w for _, w in toasts(s) if "frames recorded" not in w]         # the walk's own line
    assert len(said) == 1 and "switch it off" in said[0], said
    assert "so is the robot" not in said[0] and "nothing was stopped" not in said[0], said
    assert len(s.stop_asked) == 1


@pytest.mark.parametrize("robot_is", ["silent", "gone"])
@pytest.mark.parametrize("up,autopilot_is", [
    ("search", "silent"), ("search", "gone"), ("drive", "silent"), ("drive", "gone"), ("line", "not asked")])
def test_a_stop_bar_tap_that_neither_takes_says_so_within_4_s(home, servers, up, robot_is, autopilot_is):  # noqa: F811
    s = bar_scene(home, servers, up)
    for url, how in ((s.robot + "/stop", robot_is), (s.brain + "/mission/stop", autopilot_is)):
        s.page.route(url, quiet(lambda route, how=how: route.abort() if how == "gone" else None))
    s.page.click("#btn-stop-bar")
    after_tap(s, 4000)                             # a toast goes by itself after 5.2 s
    showing = shown(s, "switch it off"), shown(s, "hasn't answered your Stop|didn't reach the robot")
    after_tap(s, 5000)
    said = [(at, w) for at, w in toasts(s) if "frames recorded" not in w]     # the walk's own line
    # An autopilot that fails says so at once, and the message about both replaces it (M104).
    assert len(said) == (2 if autopilot_is == "gone" else 1), said
    assert said[-1][0] < 4000 and all("switch it off" in w for _, w in said), said
    assert showing == (1, 1), said
    assert ("failed too" in said[-1][1]) == (autopilot_is == "gone"), said
    assert not [w for _, w in said if "nothing was stopped" in w]         # the autopilot is connected
    assert s.page.locator("#btn-stop-bar").is_enabled()


def test_a_slow_robot_that_takes_the_stop_is_never_said_to_have_missed_it(home, servers):  # noqa: F811
    """Its answer comes after the page has spoken. The Stop is not taken back:
    it counts, the words give way, and nothing said "nothing was stopped"."""
    s = bar_scene(home, servers, "line")
    held, out = mark(s.robot), []
    s.page.route(s.robot + "/stop", quiet(out.append))
    s.page.click("#btn-stop-bar")
    s.words("hasn't answered your Stop", timeout=4000)
    s.page.wait_for_timeout(2000)
    assert mark(s.robot)["count"] == held["count"]
    quiet(lambda route: route.continue_())(out[0])
    until(s.page, lambda: mark(s.robot)["count"] == held["count"] + 1, 5)
    s.page.wait_for_timeout(500)
    said = [w for _, w in toasts(s)]
    assert len(said) == 2 and "may not have arrived" in said[0], said
    assert said[1] == GOT_IT, said


# ---------- M101: a Stop with no answer is said within 4 s, with the link marked up ----------

BUTTONS = {"stop bar": "#btn-stop-bar", "drive screen": "#btn-stop-bar", "buttons": "#btn-stop",
           "joystick": "#btn-joystick-stop", "home stop": START, "record stop": RECORD, "close": "#btn-guidance-close"}
GOT_IT, NO_ANSWER = "The robot got your Stop after all, and stopped.", "hasn't answered your Stop"


def up_scene(home, servers, control):
    """A search under way, the link marked up, and this control watched."""
    s = scene_for(home, servers, control)
    expect(s.page.locator("#connection-status")).to_contain_text("Connected", timeout=10000)
    watch(s, BUTTONS[control])
    s.held = []                                    # the robot's /stop, unanswered
    s.page.route(s.robot + "/stop", quiet(s.held.append))
    return s


def shot(page, name):
    """Evidence at 390 px, only when asked for."""
    if folder := os.environ.get("UI_SHOTS"):
        page.set_viewport_size({"width": 390, "height": 844})
        page.screenshot(path=f"{folder}/{name}")


def after_tap(s, ms):
    """Waits until `ms` after the tap by the page's own clock."""
    s.page.wait_for_function("(ms) => performance.now() - window.tappedAt >= ms", arg=ms, timeout=ms + 5000)


def shown(s, rx):
    return s.page.locator(".toast:not(.leaving)", has_text=re.compile(rx)).count()


@pytest.mark.parametrize("control", CONTROLS)
def test_a_stop_that_neither_answers_is_said_within_4_s(home, servers, control):  # noqa: F811
    s = up_scene(home, servers, control)
    s.page.route(s.brain + "/mission/stop", quiet(lambda route: None))
    tap_control(s, control)
    after_tap(s, 5000)
    said = [(at, w) for at, w in toasts(s) if "frames recorded" not in w]     # the walk's own line
    assert said and said[0][0] < 4000 and NO_ANSWER in said[0][1] and "switch it off" in said[0][1], said
    assert len(said) == 1 and len(s.stop_asked) == 1, (said, s.stop_asked)
    if control in ("stop bar", "close"):
        shot(s.page, f"stop-no-answer-link-up-{control.replace(' ', '-')}-390.png")


@pytest.mark.parametrize("control", CONTROLS)
def test_a_stop_answered_at_5_s_replaces_the_words_and_counts(home, servers, control):  # noqa: F811
    """The request is neither canceled nor sent again. The autopilot stays silent."""
    s = up_scene(home, servers, control)
    s.page.route(s.brain + "/mission/stop", quiet(lambda route: None))
    held = mark(s.robot)
    tap_control(s, control)
    after_tap(s, 5000)
    assert shown(s, "The robot " + NO_ANSWER) == 1 and mark(s.robot) == held, toasts(s)
    [route] = s.held
    quiet(lambda r: r.continue_())(route)
    now = GOT_IT if control in ("buttons", "joystick") else "The robot has stopped, but the autopilot"
    expect(s.page.locator(".toast", has_text=now)).to_be_visible(timeout=2000)
    assert shown(s, "The robot " + NO_ANSWER) == 0, "the page still says that it had no answer"
    assert mark(s.robot)["count"] == held["count"] + 1 and len(s.stop_asked) == 1
    assert latch(s.robot) == {"by": "twin-dpad", "lapsed": False}
    r = a_start(s.brain, s.robot, held)
    assert r.status_code == 409, f"the start was accepted: {r.text}"
    if control == "joystick":
        shot(s.page, "stop-answered-late-390.png")


@pytest.mark.parametrize("control", ["stop bar", "home stop"])
@pytest.mark.parametrize("robot_is", ["silent", "gone"])
def test_so_is_the_robot_is_said_only_once_the_robot_answered(home, servers, control, robot_is):  # noqa: F811
    """The autopilot stopped the search and says so, over a robot that has not
    answered the Stop: that word on a STOP would be a false one."""
    s = up_scene(home, servers, control)
    if robot_is == "gone":
        s.page.route(s.robot + "/stop", quiet(lambda route: route.abort()))
    tap_control(s, control)
    search(s.page, s.brain, False)
    after_tap(s, 5000)
    said = [w for _, w in toasts(s)]
    assert len(said) == 1 and "so is the robot" not in said[0] and "switch it off" in said[0], said
    assert "The search has stopped." in said[0], said
    if robot_is == "silent":
        quiet(lambda r: r.continue_())(s.held[0])
        expect(s.page.locator(".toast", has_text="Stopped — and so is the robot.")).to_be_visible(timeout=2000)
        assert shown(s, NO_ANSWER) == 0


@pytest.mark.parametrize("status", [504, 401])
def test_a_late_failure_leaves_the_advice(home, servers, status):  # noqa: F811
    """Review: the request fails after the page has spoken. The robot never said
    that it stopped, so the advice to switch it off stays; a refusal is said too,
    also once the first words have gone by themselves."""
    s = up_scene(home, servers, "buttons")
    tap_control(s, "buttons")
    after_tap(s, 3600 if status == 504 else 9000)
    quiet(lambda r: r.fulfill(status=status, body="<html>tunnel</html>"))(s.held[0])
    s.page.wait_for_timeout(700)
    now = NO_ANSWER if status == 504 else "The robot refused your Stop"
    assert shown(s, now + ".*switch it off") == 1, "the advice is gone"
    assert len(toasts(s)) == (1 if status == 504 else 2), toasts(s)


@pytest.mark.parametrize("control", ["home stop", "stop bar", "close"])
@pytest.mark.parametrize("robot_is", ["gone", "refuses", "refuses late", "silent"])
def test_a_silent_autopilot_is_said_over_a_robot_that_failed(home, servers, control, robot_is):  # noqa: F811
    """Review: one message says both, on time and after a late refusal, and the
    autopilot's own late answer is said too."""
    s = up_scene(home, servers, control)
    refuse = quiet(lambda r: r.fulfill(status=401, json={"detail": "Wrong header."}))
    if robot_is in ("gone", "refuses"):
        s.page.unroute(s.robot + "/stop")
        s.page.route(s.robot + "/stop", refuse if robot_is == "refuses" else quiet(lambda r: r.abort()))
    stop = Held(s.page, s.brain + "/mission/stop", ask=False)
    tap_control(s, control)
    after_tap(s, 3900)
    if robot_is == "refuses late":
        assert shown(s, "The robot " + NO_ANSWER + ".*autopilot hasn't answered,") == 1, toasts(s)
        refuse(s.held[0])
        s.page.wait_for_timeout(500)
    robot = {"gone": "didn't reach the robot", "silent": "The robot " + NO_ANSWER}.get(robot_is, "The robot refused")
    assert shown(s, robot + ".*switch it off.*autopilot hasn't answered,") == 1, toasts(s)
    assert shown(s, "hasn't answered") == 1, toasts(s)
    if control == "home stop" and robot_is == "refuses late":
        shot(s.page, f"stop-both-{robot_is}-{control}-390.png".replace(" ", "-"))
    stop._end(lambda route: route.continue_())
    expect(s.page.locator(".toast", has_text="The search has stopped.")).to_be_visible(timeout=4000)
    assert shown(s, "so is the robot") == 0, toasts(s)
    assert shown(s, robot + ".*switch it off") == 1 and shown(s, "may still be running") == 0, toasts(s)
    if robot_is == "silent":
        quiet(lambda r: r.continue_())(s.held[0])
        expect(s.page.locator(".toast", has_text="so is the robot")).to_be_visible(timeout=3000)
        assert shown(s, "The robot " + NO_ANSWER) == 0, toasts(s)


def failed_both(s, control, robot_is):
    """The autopilot's stop fails at once, and the robot's part as `robot_is`."""
    if robot_is != "silent":
        s.page.unroute(s.robot + "/stop")
        s.page.route(s.robot + "/stop", quiet(lambda r: r.abort() if robot_is == "gone"
                                              else r.fulfill(status=401, json={"detail": "Wrong header."})))
    s.page.route(s.brain + "/mission/stop", quiet(lambda r: r.fulfill(status=500, json={"detail": "It broke."})))
    tap_control(s, control)


FAILED_TOO = "The autopilot's stop failed too: It broke. The search may still be running."


@pytest.mark.parametrize("control", ["home stop", "stop bar", "close"])
@pytest.mark.parametrize("robot_is", ["refuses", "gone", "silent"])
def test_a_failed_autopilot_and_a_robot_that_did_not_stop_are_one_message(home, servers, control, robot_is):  # noqa: F811
    """M104: both are said, within 4 s, and what to do is the robot's part: the
    autopilot's own words alone hid that the robot did not take the tap."""
    s = up_scene(home, servers, control)
    failed_both(s, control, robot_is)
    after_tap(s, 3900)
    robot = {"refuses": "The robot refused your Stop", "gone": "Stop didn't reach the robot",
             "silent": "The robot " + NO_ANSWER}[robot_is]
    now = [w for w in s.page.locator(".toast:not(.leaving)").all_text_contents() if "frames recorded" not in w]
    assert len(now) == 1 and robot in now[0] and FAILED_TOO in now[0], (now, toasts(s))
    assert now[0].count("switch it off") == 1 and "Tap STOP again" not in now[0], now
    assert "stopped" not in now[0] and jargon_hits(now[0]) == [], now
    assert len(s.stop_asked) == 1
    if control == "stop bar" and robot_is == "silent":
        shot(s.page, "stop-both-failed-stop-bar-390.png")


@pytest.mark.parametrize("late", ["answer", "refusal"])
def test_a_late_robot_leaves_the_autopilots_failure_said(home, servers, late):  # noqa: F811
    """M104: the one message goes with the robot's late answer, and the search may
    still be running, so the autopilot's own words come back. A late refusal
    says both again."""
    s = up_scene(home, servers, "home stop")
    failed_both(s, "home stop", "silent")
    after_tap(s, 3900)
    assert shown(s, NO_ANSWER + ".*" + FAILED_TOO) == 1, toasts(s)
    quiet(lambda r: r.continue_() if late == "answer"
          else r.fulfill(status=401, json={"detail": "Wrong header."}))(s.held[0])
    s.page.wait_for_timeout(700)
    assert shown(s, NO_ANSWER) == 0 and shown(s, "so is the robot") == 0, toasts(s)
    assert shown(s, "Couldn't stop: It broke. .*Tap STOP again") == (late == "answer"), toasts(s)
    assert shown(s, GOT_IT) == (late == "answer"), toasts(s)
    assert shown(s, "The robot refused your Stop.*switch it off.*" + FAILED_TOO) == (late == "refusal"), toasts(s)


@pytest.mark.parametrize("again_ms,late", [(1000, "answer"), (3600, "answer"), (3600, "refusal")])
def test_a_second_tap_that_ends_the_search_is_not_talked_over(home, servers, again_ms, late):  # noqa: F811
    """Review: the first tap's autopilot part failed, the person taps Stop again,
    as the page says to, and the search ends. The first tap's failure is not said
    again after that, before or after the first message."""
    s = up_scene(home, servers, "home stop")
    n = []

    def stop(route):
        n.append(route)
        route.fulfill(status=500, json={"detail": "It broke."}) if len(n) == 1 else route.continue_()
    s.page.route(s.brain + "/mission/stop", quiet(stop))
    tap_control(s, "home stop")
    after_tap(s, again_ms)
    assert shown(s, "It broke") == 1, toasts(s)
    expect(s.page.locator(START)).to_have_text("Stop")
    s.page.evaluate("() => { window.said.length = 0; }")
    tap_control(s, "home stop")                    # `tappedAt` is this tap's from here
    after_tap(s, 3700)
    assert shown(s, NO_ANSWER + ".*The search has stopped") == 1, toasts(s)
    if again_ms == 1000:                           # the first tap's 4 s hold too
        assert [at for at, w in toasts(s) if NO_ANSWER in w][0] < 3000 - 100, toasts(s)
    if late == "refusal":
        quiet(lambda r: r.fulfill(status=401, json={"detail": "Wrong header."}))(s.held[0])
        expect(s.page.locator(".toast", has_text="The robot refused your Stop")).to_be_visible(timeout=3000)
    else:
        for route in s.held:
            quiet(lambda r: r.continue_())(route)
        expect(s.page.locator(".toast", has_text="so is the robot")).to_be_visible(timeout=3000)
    s.page.wait_for_timeout(300)
    assert len(n) == 2 and not [w for _, w in toasts(s) if "It broke" in w], toasts(s)


IT_BROKE = quiet(lambda r: r.fulfill(status=500, json={"detail": "It broke."}))
WRONG_CODE = quiet(lambda r: r.fulfill(status=401, json={"detail": "Wrong header."}))
MAY_RUN = "search may still be running"


def up_now(s):
    """The words of the toasts that show, without the walk's own line."""
    return [w for w in s.page.locator(".toast:not(.leaving)").all_text_contents() if "frames recorded" not in w]


def one_tap_each(s, taps=1):
    assert len(s.stop_asked) == taps and len(s.sent(s.brain + "/mission/stop")) == taps, s.posts


def fails_late(s, control, robot_is, at_ms=3500):
    """The autopilot's stop fails `at_ms` after the tap, once the page has spoken."""
    if robot_is != "silent":
        s.page.unroute(s.robot + "/stop")
        s.page.route(s.robot + "/stop", WRONG_CODE if robot_is == "refuses" else quiet(lambda r: r.abort()))
    out = []
    s.page.route(s.brain + "/mission/stop", quiet(out.append))
    tap_control(s, control)
    after_tap(s, 3300)
    assert len(up_now(s)) == 1 and "The autopilot hasn't answered" in up_now(s)[0], toasts(s)
    after_tap(s, at_ms)
    IT_BROKE(out[0])
    s.page.wait_for_timeout(500)


@pytest.mark.parametrize("control", ["home stop", "stop bar", "close"])
@pytest.mark.parametrize("robot_is", ["refuses", "gone", "silent"])
def test_an_autopilot_that_fails_after_the_page_has_spoken_is_one_message(home, servers, control, robot_is):  # noqa: F811
    """3.399.U, x1: "hasn't answered" is no longer true then, and "tap STOP
    again" would stand beside "switch it off"."""
    s = up_scene(home, servers, control)
    fails_late(s, control, robot_is)
    now = up_now(s)
    robot = {"refuses": "The robot refused your Stop", "gone": "Stop didn't reach the robot",
             "silent": "The robot " + NO_ANSWER}[robot_is]
    assert len(now) == 1 and robot in now[0] and FAILED_TOO in now[0], (now, toasts(s))
    assert now[0].count("switch it off") == 1 and "Tap STOP again" not in now[0], now
    assert "autopilot hasn't answered" not in now[0] and "stopped" not in now[0], now
    assert jargon_hits(now[0]) == [], now
    one_tap_each(s)
    if control == "home stop":
        shot(s.page, f"stop-autopilot-fails-late-{robot_is}-390.png")


@pytest.mark.parametrize("late", ["answer", "refusal"])
def test_a_late_robot_after_a_late_failure_leaves_it_said(home, servers, late):  # noqa: F811
    """3.399.U, x1: as after a failure in the first 3 s (M104)."""
    s = up_scene(home, servers, "home stop")
    fails_late(s, "home stop", "silent")
    (WRONG_CODE if late == "refusal" else quiet(lambda r: r.continue_()))(s.held[0])
    s.page.wait_for_timeout(700)
    now = up_now(s)
    assert shown(s, NO_ANSWER) == 0 and shown(s, "so is the robot") == 0, now
    assert shown(s, "Couldn't stop: It broke. .*Tap STOP again") == (late == "answer"), now
    assert shown(s, GOT_IT) == (late == "answer"), now
    assert shown(s, "The robot refused your Stop.*switch it off.*" + FAILED_TOO) == (late == "refusal"), now
    one_tap_each(s)


def test_an_autopilot_that_fails_once_the_words_are_gone_speaks_for_itself(home, servers):  # noqa: F811
    s = up_scene(home, servers, "home stop")
    fails_late(s, "home stop", "silent", at_ms=9000)
    [now] = up_now(s)
    assert now.startswith("Couldn't stop: It broke.") and "switch it off" in now, now
    one_tap_each(s)


@pytest.mark.parametrize("second", ["hangs", "is taken", "fails"])
def test_the_search_is_said_while_a_second_tap_is_out(home, servers, second):  # noqa: F811
    """3.399.U, x2: the first tap's autopilot part failed, the robot is silent,
    and the person taps again just before the page speaks of the first tap."""
    s = up_scene(home, servers, "home stop")
    n = []

    def stop(route):
        n.append(route)
        if len(n) == 1:
            IT_BROKE(route)
    s.page.route(s.brain + "/mission/stop", quiet(stop))
    tap_control(s, "home stop")
    after_tap(s, 1000)
    expect(s.page.locator(START)).to_have_text("Stop")
    s.page.evaluate("""() => { const first = window.tappedAt; window.reads = [];
        setInterval(() => window.reads.push([performance.now() - first,
            [...document.querySelectorAll('.toast:not(.leaving)')].map((n) => n.textContent)]), 100); }""")
    after_tap(s, 2850)
    tap_control(s, "home stop")                    # `tappedAt` is this tap's from here
    until(s.page, lambda: len(n) == 2, 5)

    def silent_reads(start=3200):
        reads = [(at, up) for at, up in s.page.evaluate("() => window.reads") if at >= start]
        assert len(reads) >= 3, reads
        return [(at, up) for at, up in reads if not any(MAY_RUN in w for w in up)]
    if second == "hangs":
        after_tap(s, 1000)
        shot(s.page, "stop-second-tap-out-390.png")
        after_tap(s, 4000)
        assert silent_reads() == []
    else:
        after_tap(s, 1000)
        assert silent_reads() == []
    if second == "fails":
        IT_BROKE(n[1])
        s.page.wait_for_timeout(500)
        assert silent_reads() == [], toasts(s)
        assert shown(s, "Couldn't stop: It broke.") == 1 and shown(s, "autopilot hasn't answered") == 0, up_now(s)
    else:
        quiet(lambda r: r.continue_())(n[1])
        search(s.page, s.brain, False)
        s.page.wait_for_timeout(500)
        assert shown(s, MAY_RUN) == 0 and shown(s, "The robot " + NO_ANSWER + ".*switch it off") == 1, up_now(s)
        # Review: the words change where they stand; no old alarm comes up anew.
        if second == "is taken":
            assert len([w for _, w in toasts(s) if NO_ANSWER in w]) == 1, toasts(s)
    assert "so is the robot" not in str(toasts(s))
    one_tap_each(s, 2)


def test_a_late_failure_never_takes_a_later_taps_failure_away(home, servers):  # noqa: F811
    """3.399.U, review: both taps fail at the autopilot with the same words, the
    later one first, and the robot took the later one. The search may still be
    running, and nothing else on the page would say so."""
    s = up_scene(home, servers, "home stop")
    out = []
    s.page.route(s.brain + "/mission/stop", quiet(out.append))
    tap_control(s, "home stop")
    after_tap(s, 3300)
    s.page.click("#btn-stop-bar")
    until(s.page, lambda: len(out) == 2 and len(s.held) == 2, 5)
    IT_BROKE(out[1])
    s.held[1].fulfill(json={"executed": True, "action": "STOP"})
    s.page.wait_for_timeout(300)
    IT_BROKE(out[0])
    s.page.wait_for_timeout(500)
    assert shown(s, "Couldn't stop: It broke. The " + MAY_RUN) == 1, up_now(s)


def test_the_words_of_a_message_long_gone_do_not_come_back(home, servers):  # noqa: F811
    """3.399.U, review: the robot takes the Stop long after both failures were
    read, and by then the search may be over."""
    s = up_scene(home, servers, "home stop")
    fails_late(s, "home stop", "silent")
    after_tap(s, 9800)
    assert up_now(s) == []
    s.page.evaluate("() => { window.said.length = 0; }")
    quiet(lambda r: r.continue_())(s.held[0])
    expect(s.page.locator(".toast", has_text=GOT_IT)).to_be_visible(timeout=3000)
    assert not [w for _, w in toasts(s) if "It broke" in w], toasts(s)


def test_any_later_taps_answer_ends_may_still_be_running(home, servers):  # noqa: F811
    """3.399.U, review: the second tap hangs and the third is taken."""
    s = up_scene(home, servers, "home stop")
    out = []

    def stop(route):
        out.append(route)
        if len(out) == 1:
            IT_BROKE(route)
    s.page.route(s.brain + "/mission/stop", quiet(stop))
    tap_control(s, "home stop")
    after_tap(s, 1000)
    s.page.evaluate("() => { window.first = window.tappedAt; }")
    tap_control(s, "home stop")
    until(s.page, lambda: len(out) == 2, 5)
    s.page.click("#btn-stop-bar")
    until(s.page, lambda: len(out) == 3, 5)
    s.page.wait_for_function("() => performance.now() - window.first >= 3200")
    assert shown(s, NO_ANSWER + ".*" + MAY_RUN) == 1, up_now(s)
    quiet(lambda r: r.continue_())(out[2])
    search(s.page, s.brain, False)
    s.page.wait_for_timeout(300)
    assert shown(s, MAY_RUN) == 0 and shown(s, NO_ANSWER) == 1, up_now(s)


def two_taps_and_a_late_robot(s, first_fails):
    """The first tap's autopilot part fails, a second tap's is out, and the
    robot has taken neither. The second tap's request to the autopilot."""
    out = []

    def stop(route):
        out.append(route)
        if len(out) == 1 and first_fails == "early":
            IT_BROKE(route)
    s.page.route(s.brain + "/mission/stop", quiet(stop))
    tap_control(s, "home stop")
    after_tap(s, 1000 if first_fails == "early" else 3500)
    if first_fails == "early":
        expect(s.page.locator(START)).to_have_text("Stop")
        after_tap(s, 2700)
    else:
        IT_BROKE(out[0])
        s.page.wait_for_timeout(300)
        assert shown(s, NO_ANSWER + ".*" + FAILED_TOO) == 1, up_now(s)
    s.page.click("#btn-stop-bar")
    until(s.page, lambda: len(out) == 2 and len(s.held) == 2, 5)
    return out[1]


@pytest.mark.parametrize("first_fails", ["early", "late"])
def test_a_robot_that_takes_the_first_stop_leaves_the_search_said(home, servers, first_fails):  # noqa: F811
    """3.399.U, second opinion: the message that said it goes, and the second
    tap has not spoken yet. Its answer ends those words."""
    s = up_scene(home, servers, "home stop")
    second = two_taps_and_a_late_robot(s, first_fails)
    s.page.wait_for_timeout(700)
    quiet(lambda r: r.continue_())(s.held[0])
    expect(s.page.locator(".toast", has_text=GOT_IT)).to_be_visible(timeout=3000)
    assert shown(s, MAY_RUN) == 1 and shown(s, NO_ANSWER) == 0, up_now(s)
    quiet(lambda r: r.continue_())(second)
    s.page.wait_for_timeout(500)
    assert shown(s, MAY_RUN) == 0, up_now(s)
    one_tap_each(s, 2)


@pytest.mark.parametrize("first_fails", ["early", "late"])
def test_the_old_failure_does_not_come_back_once_the_second_tap_was_taken(home, servers, first_fails):  # noqa: F811
    s = up_scene(home, servers, "home stop")
    second = two_taps_and_a_late_robot(s, first_fails)
    quiet(lambda r: r.continue_())(second)
    search(s.page, s.brain, False)
    s.page.wait_for_timeout(300)
    s.page.evaluate("() => { window.said.length = 0; }")
    quiet(lambda r: r.continue_())(s.held[0])
    expect(s.page.locator(".toast", has_text=GOT_IT)).to_be_visible(timeout=5000)
    s.page.wait_for_timeout(300)
    assert not [w for _, w in toasts(s) if "It broke" in w or MAY_RUN in w], toasts(s)
    assert shown(s, MAY_RUN) == 0, up_now(s)
    one_tap_each(s, 2)


def test_a_second_tap_does_not_bring_back_a_failure_already_read(home, servers):  # noqa: F811
    """3.399.U, review: the first tap's message had gone before the second tap."""
    s = up_scene(home, servers, "home stop")
    out = []

    def stop(route):
        out.append(route)
        if len(out) == 1:
            IT_BROKE(route)
    s.page.route(s.brain + "/mission/stop", quiet(stop))
    tap_control(s, "home stop")
    after_tap(s, 9000)
    assert up_now(s) == [], toasts(s)
    s.page.evaluate("() => { window.said.length = 0; }")
    s.page.click("#btn-stop-bar")
    until(s.page, lambda: len(out) == 2 and len(s.held) == 2, 5)
    quiet(lambda r: r.continue_())(s.held[0])
    expect(s.page.locator(".toast", has_text=GOT_IT)).to_be_visible(timeout=3000)
    assert not [w for _, w in toasts(s) if "It broke" in w], toasts(s)
    one_tap_each(s, 2)


def test_a_stop_bar_tap_whose_mission_and_walk_stops_both_fail_is_one_message(home, servers):  # noqa: F811
    """3.399.U, x4: the page knows of the walk's search as a mission too, so the
    bar asks the autopilot twice, and both failures go into the one message."""
    s = up_scene(home, servers, "drive screen")
    _settings_connect(s.page, "brain", s.brain)    # reads the search as any page would
    until(s.page, lambda: up_now(s) == [], 15)     # Connect's own words have gone
    s.page.route(s.brain + "/mission/stop", IT_BROKE)
    tap_control(s, "drive screen")
    after_tap(s, 1000)
    own = up_now(s)
    assert len(own) == 2 and all("Couldn't stop" in w and "It broke" in w for w in own), own
    after_tap(s, 3900)
    now = up_now(s)
    assert len(now) == 1 and NO_ANSWER in now[0] and now[0].count(FAILED_TOO) == 1, now
    assert now[0].count("switch it off") == 1 and "stopped" not in now[0], now
    assert len(s.stop_asked) == 1 and len(s.sent(s.brain + "/mission/stop")) == 2, s.posts


@pytest.mark.parametrize("connected", ["robot", "autopilot"])
def test_the_stop_bar_over_a_phones_own_walk_with_one_server_connected(home, servers, connected):  # noqa: F811
    """3.399.U, x4: the walk is this phone's own, another page's search runs, and
    this page is connected to only one of the two servers. The tap reaches the
    robot either way, and the walk goes on."""
    s = Scene(home, servers, "drive", hold=False)
    page = s.page
    page.evaluate("() => { const b = document.getElementById('cfg-drive-via-brain'); if (b.checked) b.click(); }")
    page.route("http://127.0.0.1:8080/**", quiet(lambda r: r.fulfill(status=503, json={"detail": "busy"})))
    page.click(RECORD)
    expect(page.locator(RECORD)).to_have_text("Stop", timeout=10000)
    a_start(s.brain, s.robot, mark(s.robot)).raise_for_status()
    search(page, s.brain, True)
    if connected == "robot":
        page.route(s.brain + "/**", quiet(lambda route: route.abort()))
        _settings_connect(page, "brain", s.brain)
        expect(page.locator("#brain-connection-status")).to_contain_text("Not connected", timeout=15000)
        until(page, lambda: health(s.robot)["authority_holder"] == "brain", 5)
        s.rec.holder = "brain"                     # the page reads it through the fixture
    else:
        link_down(s)
    watch_the_bar(s)
    held = mark(s.robot)
    page.click("#btn-stop-bar")
    until(page, lambda: mark(s.robot)["count"] == held["count"] + 1, 5)
    search(page, s.brain, False)
    after_tap(s, 4000)
    said = [w for _, w in toasts(s)]
    assert len(s.stop_asked) == 1 and latch(s.robot) == {"by": "twin-dpad", "lapsed": False}
    assert s.stop_asked[0].get("x-stop-ends") == (None if connected == "robot" else "search")
    assert len(s.sent(s.brain + "/mission/stop")) == (0 if connected == "robot" else 1), s.posts
    assert not [w for w in said if "nothing was stopped" in w or "switch it off" in w or NO_ANSWER in w], said
    assert len([w for w in said if "so is the robot" in w]) == (0 if connected == "robot" else 1), said
    expect(page.locator("#guide-fullscreen")).to_have_class(re.compile("active"))


def test_a_drive_stop_after_it_does_not_silence_the_autopilots_failure(home, servers):  # noqa: F811
    """Review: that STOP asks only the robot, so nobody else says it."""
    s = up_scene(home, servers, "home stop")
    failed_both(s, "home stop", "silent")
    after_tap(s, 3500)
    s.drive_tab_stop()
    until(s.page, lambda: len(s.held) == 2, 5)
    for route in s.held:
        quiet(lambda r: r.continue_())(route)
    expect(s.page.locator(".toast", has_text="Couldn't stop: It broke.")).to_be_visible(timeout=2000)
    assert shown(s, GOT_IT) == 1 and shown(s, NO_ANSWER) == 0, toasts(s)


@pytest.mark.parametrize("late", ["refusal", "answer"])
def test_a_late_robot_is_told_apart_from_its_autopilot(home, servers, late):  # noqa: F811
    """Review: the autopilot stopped the search and the robot then refuses, or the
    autopilot failed and the robot then answers. Each is said as it was."""
    s = up_scene(home, servers, "home stop")
    stop = None if late == "refusal" else Held(s.page, s.brain + "/mission/stop", ask=False)
    tap_control(s, "home stop")
    after_tap(s, 3600)
    assert shown(s, "The robot " + NO_ANSWER) == 1, toasts(s)
    if late == "refusal":
        quiet(lambda r: r.fulfill(status=401, json={"detail": "Wrong header."}))(s.held[0])
    else:
        stop._end(lambda r: r.fulfill(status=500, body="broken"))
        s.page.wait_for_timeout(300)
        quiet(lambda r: r.continue_())(s.held[0])
    s.page.wait_for_timeout(1000)
    assert shown(s, "The robot refused your Stop.*[^.][.] If.*switch it off") == (late == "refusal"), toasts(s)
    assert shown(s, GOT_IT) == (late == "answer"), toasts(s)
    assert shown(s, "so is the robot") == 0, toasts(s)


def test_a_tunnels_own_answer_is_a_stop_that_was_lost(home, servers):  # noqa: F811
    s = up_scene(home, servers, "buttons")
    s.page.route(s.robot + "/stop", quiet(lambda r: r.fulfill(status=502, body="<html>tunnel</html>")))
    tap_control(s, "buttons")
    assert "switch it off" in s.words("didn't reach the robot")


@pytest.mark.parametrize("control", ["stop bar", "home stop", "close"])
def test_a_silent_autopilot_is_said_over_a_robot_that_stopped(home, servers, control):  # noqa: F811
    """Review: the robot answers and the autopilot does not. Its late answer
    replaces those words."""
    s = up_scene(home, servers, control)
    s.page.unroute(s.robot + "/stop")
    stop = Held(s.page, s.brain + "/mission/stop", ask=False)
    tap_control(s, control)
    after_tap(s, 4000)
    words = "The robot has stopped, but the autopilot hasn't answered"
    assert shown(s, words) == 1 and shown(s, "The robot hasn't answered") == 0, toasts(s)
    if control == "stop bar":
        shot(s.page, "stop-autopilot-silent-390.png")
    stop._end(lambda route: route.continue_())
    assert shown(s, words) == 0
    assert shown(s, "so is the robot") == 1, toasts(s)


def test_with_no_robot_address_a_silent_autopilot_is_said(home, servers):  # noqa: F811
    robot, brain, _ = servers
    a_start(brain, robot, mark(robot)).raise_for_status()
    page = with_no_robot(home, robot, brain)
    expect(page.locator(START)).to_have_text("Stop", timeout=20000)
    stop = Held(page, brain + "/mission/stop", ask=False)
    page.click(START)
    told = page.locator(".toast", has_text="The autopilot hasn't answered your Stop")
    expect(told).to_contain_text("switch it off", timeout=4000)
    stop._end(lambda route: route.continue_())
    expect(page.locator(".toast", has_text="The search has stopped.")).to_be_visible(timeout=3000)
    expect(told).to_have_count(0)


def test_a_held_drives_second_stop_keeps_the_page_from_saying_it_was_lost(home, servers):  # noqa: F811
    """The tap's first request is lost and its second gets through: the robot has
    the Stop, so nobody is sent to switch it off."""
    s = Scene(home, servers, hold=False)
    page = s.page
    wheels = Held(page, s.robot + "/wheels", on=False)
    page.route(s.robot + "/wheels", quiet(lambda r: r.fallback() if r.request.method == "POST" else r.continue_()))
    page.click("#tab-btn-drive")
    page.wait_for_function("() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'",
                           timeout=10000)
    watch(s, "#btn-joystick-stop, #btn-stop")
    box = page.locator("#joystick").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    wheels.on = True
    page.mouse.move(x, y - box["height"] * 0.4, steps=4)
    wheels.wait()
    held, n = mark(s.robot), []

    def stop(route):
        n.append(route)
        route.abort() if len(n) == 1 else route.continue_()
    page.route(s.robot + "/stop", quiet(stop))
    page.evaluate("() => document.getElementById('btn-stop').click()")
    page.mouse.up()
    page.wait_for_timeout(500)
    wheels.release()
    until(page, lambda: mark(s.robot)["count"] == held["count"] + 1, 5)
    page.wait_for_timeout(500)
    said = [w for _, w in toasts(s)]
    assert len(n) == 2 and not [w for w in said if "switch it off" in w], said


def test_nothing_was_stopped_is_not_said_over_a_walk_the_autopilot_stopped(home, servers):  # noqa: F811
    """Review: the autopilot takes the stop and is then lost, before the robot's
    part has failed."""
    s = bar_scene(home, servers, "drive")
    s.page.evaluate("""() => { const own = window.setTimeout;     // the 3 s words, kept out of this
        window.setTimeout = (f, ms, ...a) => own(f, ms === 3000 ? 60000 : ms, ...a); }""")
    out = []
    s.page.route(s.robot + "/stop", quiet(out.append))
    s.page.click("#btn-stop-bar")
    search(s.page, s.brain, False)
    s.page.route(s.brain + "/**", quiet(lambda route: route.abort()))
    _settings_connect(s.page, "brain", s.brain)
    expect(s.page.locator("#brain-connection-status")).to_contain_text("Not connected", timeout=15000)
    quiet(lambda route: route.abort())(out[0])
    s.page.wait_for_timeout(1500)
    said = [w for _, w in toasts(s)]
    assert [w for w in said if "didn't reach the robot" in w], said
    assert not [w for w in said if "nothing was stopped" in w], said


def test_a_walk_the_autopilot_does_not_drive_asks_only_the_robot(home, servers):  # noqa: F811
    """Review: Robot view started with the autopilot away, and it came back. The
    bar is up, but this tap ends no search, and only the robot's words can be said."""
    s = Scene(home, servers, "drive", hold=False)
    page = s.page
    away = quiet(lambda route: route.abort())
    page.route("http://127.0.0.1:8080/**", quiet(lambda route: route.fulfill(status=503, json={"detail": "busy"})))
    page.route(s.brain + "/**", away)
    expect(page.locator("#brain-connection-status")).not_to_contain_text("Connected", timeout=20000)
    page.click(RECORD)
    expect(page.locator(RECORD)).to_have_text("Stop", timeout=10000)
    page.unroute(s.brain + "/**", away)
    _connected_to(page, s.brain)
    link_down(s)
    watch_the_bar(s)
    page.route(s.robot + "/stop", quiet(lambda route: route.abort()))
    page.click("#btn-stop-bar")
    page.wait_for_timeout(1500)
    assert len(s.stop_asked) == 1 and "x-stop-ends" not in s.stop_asked[0], s.stop_asked
    assert s.sent(s.brain + "/mission/stop") == []
    assert [w for _, w in toasts(s) if "didn't reach the robot" in w and "switch it off" in w], toasts(s)


def test_the_stop_bar_over_a_phones_own_walk_ends_another_pages_search(home, servers):  # noqa: F811
    """M104: Record's Stop and Close end such a walk and send the robot nothing, so
    the bar must be there over the full screen, and its tap must reach the robot."""
    s = Scene(home, servers, "drive", hold=False)
    page = s.page
    page.set_viewport_size({"width": 390, "height": 844})
    page.evaluate("() => { const b = document.getElementById('cfg-drive-via-brain'); if (b.checked) b.click(); }")
    page.route("http://127.0.0.1:8080/**", quiet(lambda r: r.fulfill(status=503, json={"detail": "busy"})))
    page.click(RECORD)
    expect(page.locator(RECORD)).to_have_text("Stop", timeout=10000)
    expect(page.locator("#guide-fullscreen")).to_have_class(re.compile("active"))
    a_start(s.brain, s.robot, mark(s.robot)).raise_for_status()
    search(page, s.brain, True)
    watch_the_bar(s)
    page.wait_for_timeout(500)
    bar = page.locator("#btn-stop-bar").bounding_box()
    on_top = page.evaluate("([x, y]) => document.elementFromPoint(x, y).closest('button')?.id",
                           [bar["x"] + bar["width"] / 2, bar["y"] + bar["height"] / 2])
    assert on_top == "btn-stop-bar"
    shot(page, "stop-bar-over-own-walk-390.png")
    held = mark(s.robot)
    page.click("#btn-stop-bar")
    search(page, s.brain, False)
    until(page, lambda: mark(s.robot)["count"] == held["count"] + 1, 5)
    assert len(s.stop_asked) == 1 and latch(s.robot) == {"by": "twin-dpad", "lapsed": False}
    expect(page.locator("#guide-fullscreen")).to_have_class(re.compile("active"))      # the walk goes on


def test_records_stop_reaches_the_same_robot_at_a_new_address(home, servers):  # noqa: F811
    """Review: from the Wi-Fi's address to the tunnel's, say. The page cannot
    tell it from another robot, and a Stop too many is the safe side."""
    s = scene_for(home, servers, "record stop")
    held = mark(s.robot)
    new = s.robot.replace("127.0.0.1", "localhost")
    s.page.evaluate("""([url, code]) => {              // the address, then its code, as typed
        const by = (id) => document.getElementById(id);
        by('cfg-server-url').value = url;
        by('cfg-server-url').dispatchEvent(new Event('change'));
        by('cfg-server-secret').value = code;
        by('cfg-server-secret').dispatchEvent(new Event('input'));
        by('cfg-server-secret').dispatchEvent(new Event('change'));
        by('btn-connect').click(); }""", [new, CODE])
    expect(s.page.locator("#connection-status")).to_contain_text(new, timeout=10000)
    s.page.wait_for_timeout(500)
    tap_control(s, "record stop")
    s.wait_for(new + "/stop")
    search(s.page, s.brain, False)
    s.page.wait_for_timeout(500)
    assert mark(s.robot)["count"] == held["count"] + 1
    assert latch(s.robot) == {"by": "twin-dpad", "lapsed": False}


def with_no_robot(home, robot, brain):
    """A page as a static host serves it, opened by a setup link that carries
    the autopilot's address alone."""
    def plant(page):
        page.add_init_script("""(() => { const own = Document.prototype.querySelector;
            Document.prototype.querySelector = function (q) {
                return q.includes('picar-robot-origin') ? null : own.call(this, q); }; })()""")
    page = home((robot, brain), page_from=f"{robot}/?brainUrl={brain}", seed={"vp_server_url": ""}, plant=plant)
    assert page.input_value("#cfg-server-url") == ""
    _connected_to(page, brain)
    return page


def test_with_no_robot_address_a_start_after_a_stop_says_what_it_needs(home, servers):  # noqa: F811
    """Review: that page never reads a mark, so no next tap and no reload helps."""
    robot, brain, _ = servers
    page = with_no_robot(home, robot, brain)
    another_phone_stops(robot)
    page.fill("#brain-target", "unicorn")
    page.click(START)
    told = page.locator(f".toast, {HOME_LINE}").filter(has_text="Someone pressed Stop", visible=True).first
    expect(told).to_contain_text("Add it in Settings", timeout=8000)
    assert "reload" not in told.inner_text()
    assert _status(brain)["running"] is False


def test_with_no_robot_address_homes_stop_speaks_only_of_the_search(home, servers):  # noqa: F811
    """That page asked the robot nothing, so it does not say how the robot is."""
    robot, brain, _ = servers
    a_start(brain, robot, mark(robot)).raise_for_status()
    page = with_no_robot(home, robot, brain)
    expect(page.locator(START)).to_have_text("Stop", timeout=20000)
    page.click(START)
    expect(page.locator(".toast", has_text="The search has stopped.")).to_be_visible(timeout=8000)
    expect(page.locator(".toast", has_text="so is the robot")).to_have_count(0)


@pytest.mark.parametrize("robot_is", ["answers", "gone"])
def test_a_late_start_stopped_again_says_the_robot_stopped_only_if_it_did(home, servers, robot_is):  # noqa: F811
    """The start was taken before the STOP and is heard of after it (3.399.Q)."""
    s = Scene(home, servers)
    s.tap_start()
    taken = Held(s.page, s.brain + "/mission/stop", ask=False)
    if robot_is == "gone":
        s.page.route(s.robot + "/stop", quiet(lambda route: route.abort()))
    s.tap_stop()
    s.page.wait_for_timeout(500)
    s.take()
    taken.wait()
    taken._end(lambda route: route.fulfill(json={"stopped": True, "status": _status(s.brain)}))
    text = said(s.page, "stopped")
    assert ("so is the robot" in text) == (robot_is == "answers"), text


def test_with_no_robot_address_a_stop_bar_tap_says_so_at_once(home, servers):  # noqa: F811
    """As before M97: a page with no robot address, over a search started
    elsewhere, loses the autopilot. Nothing to ask, so nothing is asked."""
    robot, brain, ends = servers
    a_start(brain, robot, mark(robot)).raise_for_status()
    page = with_no_robot(home, robot, brain)
    expect(page.locator("#btn-stop-bar")).to_be_visible(timeout=20000)
    ends["brain"]()
    page.wait_for_function("() => /Lost contact/.test(document.getElementById('mission-card').textContent)",
                           timeout=20000)
    posts = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" and r.url.endswith("/stop") else None)
    page.click("#btn-stop-bar")
    expect(page.locator(".toast", has_text="nothing was stopped")).to_be_visible(timeout=700)
    assert posts == []


@pytest.mark.parametrize("control", ["stop bar", *BOTH])
def test_a_schedule_waits_after_the_stop_and_home_says_why(home, tmp_path, models, control):  # noqa: F811
    """A3: these Stops hold the schedules until the next Start, and Home says so
    as it does after the STOP bar. The brain's clock is moved past the due time."""
    clock = tmp_path / "clock"
    clock.write_text("0")
    with _servers(tmp_path, VISION_URL=f"http://127.0.0.1:{models.server_port}", SCHEDULE_DIR=str(tmp_path / "sched"),
                  SCHEDULE_CLOCK_FILE=str(clock)) as servers:
        s = scene_for(home, servers, control)
        tap_control(s, control)
        search(s.page, s.brain, False)
        due = datetime.datetime.now() + datetime.timedelta(minutes=2)
        row = {"id": "a", "job": "find", "target": "unicorn", "days": list(range(7)), "at": due.strftime("%H:%M"),
               "enabled": True}
        r = httpx.put(s.brain + "/schedules", json={"enabled": True, "schedules": [row]}, headers=HDR, timeout=10)
        assert r.status_code == 200, r.text
        def schedules():
            return httpx.get(s.brain + "/schedules", headers=HDR, timeout=10).json()
        clock.write_text("150")
        until(s.page, lambda: [w["reason"] for w in schedules()["waiting"]] == ["person_stop_latched"])
        clock.write_text("800")                            # and past its 10 minutes of grace
        until(s.page, lambda: [r["reason"] for r in schedules()["runs"]] == ["person_stop_latched"])
        s.page.reload(wait_until="load")                   # Home reads them as it connects
        _connected_to(s.page, s.brain)
        s.page.click("#tab-btn-home")
        expect(s.page.locator("#mission-schedule")).to_contain_text("someone had pressed Stop", timeout=10000)
        assert _status(s.brain)["running"] is False and latch(s.robot)["by"] == "twin-dpad"
        if os.environ.get("UI_SHOTS"):
            s.page.wait_for_timeout(5000)                  # the toasts go
            s.page.set_viewport_size({"width": 390, "height": 844})
            s.page.locator("#mission-schedule").scroll_into_view_if_needed()
            shot(s.page, f"home-schedule-waits-after-{control.replace(' ', '-')}-390.png")
        s.page.fill("#brain-target", "unicorn")
        expect(s.page.locator(START)).to_be_enabled(timeout=15000)
        s.page.click(START)
        search(s.page, s.brain, True)
        assert latch(s.robot) is None
