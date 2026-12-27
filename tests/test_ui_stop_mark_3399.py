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
import http.server
import json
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
from tests.test_ui_twin_status_3399 import CODE, RAW, START, _env, home  # noqa: F401,E402
from tests.test_ui_twin_stuck_3399 import (  # noqa: F401,E402
    HDR, Held, _connected_to, _servers, _status, quiet)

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


def test_a_stop_before_the_request_leaves_cancels_the_start(home, servers):  # noqa: F811
    """A4, a guard: the page still waits, so it posts nothing at all."""
    s = Scene(home, servers)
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
