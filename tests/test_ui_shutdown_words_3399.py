# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.X: a shutdown is not said to be a person's Stop, in a search, on the
way back to the dock and on the charger; and an answer a proxy cuts off cleanly
is not "nothing runs" (docs/plans/ros-alignment/3.399-twin-ux.md, row X).

Against a live simulator robot server and autopilot. The robot server's own Stop
is posted under its name, the call its signal handler makes: after a real signal
the port closes before most commands can be refused."""

import contextlib
import http.server
import re
import threading
import time

import httpx
import pytest

pytest.importorskip("playwright")

from tests.test_ui import browser, twin_server  # noqa: F401,E402
from tests.test_ui_twin_status_3399 import (  # noqa: F401,E402
    CODE, START, card_says, home, plain_home)
from tests.test_ui_twin_stuck_3399 import HDR, _rises, _servers, expect, quiet, start_search  # noqa: E402

PHASES = ["search", "returning", "charging"]
NOT_YOURS = re.compile("you pressed|you stopped|Stop pressed|you took over", re.I)
WATCH = """() => {
  window.__said = [];
  const see = () => { for (const id of ['mission-card', 'brain-tel-outcome', 'mission-return'])
    window.__said.push(document.getElementById(id).textContent);
    for (const el of document.querySelectorAll('.toast')) window.__said.push(el.textContent); };
  new MutationObserver(see).observe(document.body, {subtree: true, childList: true, characterData: true});
}"""


class Stack:
    def __init__(self, robot, brain, ends, cwd):
        self.robot, self.brain, self.ends, self.cwd = robot, brain, ends, cwd

    def to(self, what):
        httpx.post(f"{self.brain}/test/phase", params={"to": what}, headers=HDR, timeout=10).raise_for_status()

    def status(self):
        return httpx.get(self.brain + "/mission/status", headers=HDR, timeout=5).json()

    def page_in(self, home, phase, engineer=False, plant=None):  # noqa: F811
        """A page watching a search, the way back or the charge."""
        page = home((self.robot, self.brain), engineer=engineer, plant=plant)
        start_search(page, "unicorn")              # not in the house
        if phase != "search":
            self.to(phase)
            expect(page.locator("#mission-return")).to_have_text(
                re.compile("Going back to the dock|Charging on the dock"), timeout=15000)
        return page

    def shut_down(self, page, who, phase):
        if who == "brain":
            self.to("hold")                        # the page's read gets the end
            end = time.monotonic() + 15
            while not (self.cwd / "status-held").exists():
                assert time.monotonic() < end, "the page read no status"
                page.wait_for_timeout(20)          # a routed read is answered meanwhile
            self.ends["brain_told"]()
            return
        httpx.post(self.robot + "/stop", headers={**HDR, "x-driver": "server-shutdown"}, timeout=5).raise_for_status()
        if phase == "returning":
            self.to("goal_ended")


@pytest.fixture
def homing(tmp_path):
    with _servers(tmp_path, brain_app="tests.homing_brain:app") as s:
        yield Stack(*s, tmp_path)


def _said(page, words):
    page.wait_for_function("(w) => window.__said.some((s) => s.includes(w))", arg=words, timeout=10000)
    return page.evaluate("() => [...new Set(window.__said)]")


NAMES = {"brain": "the autopilot shut down", "robot": "the robot shut down"}
ENGINEER = {"brain": "Cancelled — the brain shut down", "robot": "Cancelled — the robot server shut down"}


def _dock_line(who, phase):
    return {"search": f"Didn't go back to the dock — {NAMES[who]}.",
            "returning": f"Stopped going back to the dock — {NAMES[who]}.",
            "charging": "Back on the dock."}[phase]


@pytest.mark.parametrize("engineer", [False, True], ids=["standard", "engineer"])
@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("who", ["brain", "robot"])
def test_a_shutdown_is_not_said_to_be_your_stop(home, homing, who, phase, engineer):  # noqa: F811
    page = homing.page_in(home, phase, engineer)
    page.evaluate(WATCH)
    homing.shut_down(page, who, phase)
    said = _said(page, _dock_line(who, phase))
    if phase == "search":
        assert any((ENGINEER[who] if engineer else "Stopped — " + NAMES[who]) in s for s in said), said
    if who == "robot":
        page.wait_for_timeout(1500)                # the ending's toast and a later read
    said = page.evaluate("() => [...new Set(window.__said)]")
    assert not [s for s in said if NOT_YOURS.search(s)], said
    if not engineer:
        plain_home(page)


@pytest.mark.parametrize("tap", [START, "#btn-stop-bar"], ids=["home", "stop-bar"])
@pytest.mark.parametrize("phase", PHASES)
def test_your_own_stop_stays_yours(home, homing, phase, tap):  # noqa: F811
    page = homing.page_in(home, phase)
    page.evaluate(WATCH)
    page.click(tap)
    said = _said(page, {"search": "Didn't go back to the dock — you stopped the search.",
                        "returning": "Stopped going back to the dock — you pressed Stop.",
                        "charging": "Back on the dock."}[phase])
    if phase == "search":
        assert any("Stopped — you pressed Stop" in s for s in said), said
    said = _said(page, "Stopped — and so is the robot.")
    assert not [s for s in said if re.search("shut down|told to stop", s)], said
    plain_home(page)


@pytest.mark.parametrize("phase", ["search", "returning"])
def test_your_stop_stays_yours_when_the_robot_server_then_shuts_down(home, homing, phase):  # noqa: F811
    """The shutdown writes its name over the tap's, and the refusal the autopilot
    hears first is "server-shutdown pressed Stop on the search": the tap's words."""
    page = homing.page_in(home, phase)
    page.evaluate(WATCH)
    httpx.post(homing.robot + "/stop", timeout=5, headers={
        **HDR, "x-driver": "twin-dpad", "x-stop-ends": "search"}).raise_for_status()
    homing.shut_down(page, "robot", phase)
    said = _said(page, {"search": "Didn't go back to the dock — you stopped the search.",
                        "returning": "Stopped going back to the dock — you pressed Stop."}[phase])
    assert not [s for s in said if "shut down" in s], said


@pytest.mark.parametrize("phase", PHASES)
def test_the_d_pad_pauses_and_is_no_stop(home, homing, phase):  # noqa: F811
    page = homing.page_in(home, phase)
    page.route(homing.robot + "/wheels", lambda route: route.fulfill(status=404, json={"detail": "Not Found"})
               if route.request.method == "GET" else route.continue_())
    page.reload(wait_until="load")
    page.wait_for_function("() => !!document.body.dataset.tab")
    page.click("#tab-btn-drive")
    expect(page.locator("#btn-left")).to_be_visible(timeout=15000)
    page.evaluate(WATCH)
    end = time.monotonic() + 15
    if phase == "returning":
        page.click("#btn-left")
        homing.to("goal_ended")
    while not page.evaluate("() => window.__said.some((s) => s.startsWith('Paused while you drive'))"):
        assert time.monotonic() < end, page.evaluate("() => [...new Set(window.__said)]")
        page.click("#btn-left")
        page.wait_for_timeout(200)
    while homing.status()["paused"]:
        assert time.monotonic() < end + 10
        page.wait_for_timeout(200)
    page.wait_for_timeout(1500)
    s = homing.status()
    assert s["running"], s
    said = page.evaluate("() => [...new Set(window.__said)]")
    assert not [x for x in said if re.search("pressed|you stopped|shut down|told to stop", x)], said


# ---------- the page beside an older autopilot ----------

def _older(brain):
    """The board's autopilot (`6f37788e0`): no `return.via`, and the robot
    server's own Stop called a person's in `end_reason`."""
    @quiet
    def patched(route):
        r = route.fetch()
        body = r.json()
        for s in (body, body.get("status") if isinstance(body.get("status"), dict) else {}):
            if s.get("return"):
                s["return"].pop("via", None)
            if s.get("end_reason"):
                s["end_reason"] = s["end_reason"].replace("the robot server is shutting down: ",
                                                          "stopped by a person: ")
        route.fulfill(response=r, json=body)

    def plant(page):
        page.route(brain + "/mission/status", patched)
        page.route(brain + "/mission/stop", patched)
    return plant


@pytest.mark.parametrize("ended_by", ["brain", "home"])
def test_an_older_autopilots_stop_on_the_way_back_names_nobody(home, homing, ended_by):  # noqa: F811
    page = homing.page_in(home, "returning", plant=_older(homing.brain))
    page.evaluate(WATCH)
    if ended_by == "home":
        page.click(START)
    else:
        homing.shut_down(page, "brain", "returning")
    said = _said(page, "Stopped going back to the dock — it was told to stop.")
    assert not [s for s in said if NOT_YOURS.search(s) or "shut down" in s], said
    plain_home(page)


def test_a_via_the_page_does_not_know_names_nobody(home, homing):  # noqa: F811
    @quiet
    def later(route):
        r = route.fetch()
        body = r.json()
        for s in (body, body.get("status") if isinstance(body.get("status"), dict) else {}):
            if (s.get("return") or {}).get("via"):
                s["return"]["via"] = "a_later_word"
        route.fulfill(response=r, json=body)

    def plant(page):
        page.route(homing.brain + "/mission/status", later)
        page.route(homing.brain + "/mission/stop", later)
    page = homing.page_in(home, "returning", plant=plant)
    page.evaluate(WATCH)
    page.click(START)
    said = _said(page, "Stopped going back to the dock — it was told to stop.")
    assert not [s for s in said if NOT_YOURS.search(s) or "shut down" in s], said


@pytest.mark.parametrize("phase", ["search", "returning"])
def test_an_older_autopilots_words_for_the_robot_server_are_read_too(home, homing, phase):  # noqa: F811
    page = homing.page_in(home, phase, plant=_older(homing.brain))
    page.evaluate(WATCH)
    homing.shut_down(page, "robot", phase)
    said = _said(page, _dock_line("robot", phase))
    assert not [s for s in said if NOT_YOURS.search(s)], said


def test_a_goal_ended_before_the_trip_sent_it_is_ended_all_the_same(home, homing):  # noqa: F811
    """The order that failed the first count: the page says the robot is going
    back, and the stop comes, before the trip's first goal."""
    homing.to("late_goal")
    page = homing.page_in(home, "returning")
    page.evaluate(WATCH)
    homing.shut_down(page, "robot", "returning")
    said = _said(page, _dock_line("robot", "returning"))
    assert not [s for s in said if NOT_YOURS.search(s)], said


# ---------- an answer cut off cleanly ----------

@contextlib.contextmanager
def _proxy(up):
    """A proxy in front of the autopilot. `cut(n, then_gone)`: the next status of
    a running search is ended cleanly after its first `n` bytes, and with
    `then_gone` every later request gets 502; `body` answers it whole instead."""
    todo = {"n": None, "gone": False, "then_gone": False, "body": None, "cuts": 0}
    lock = threading.Lock()

    class Handler(http.server.BaseHTTPRequestHandler):
        def _go(self):
            sent = self.rfile.read(int(self.headers.get("content-length") or 0))
            code, headers, out = 502, {"access-control-allow-origin": "*"}, b""
            if not todo["gone"]:
                with contextlib.suppress(httpx.HTTPError):
                    r = httpx.request(self.command, up + self.path, content=sent, timeout=20, headers={
                        k: v for k, v in self.headers.items() if k.lower() not in ("host", "accept-encoding")})
                    code, headers, out = r.status_code, dict(r.headers), r.content
                    with lock:
                        if (todo["n"] is not None and (self.command, self.path) == ("GET", "/mission/status")
                                and r.json().get("running")):
                            out = todo["body"] if todo["body"] is not None else out[:todo["n"]]
                            todo["n"], todo["gone"] = None, todo["then_gone"]
                            todo["cuts"] += 1
            self.send_response(code)
            for k, v in headers.items():
                if k.lower() not in ("content-length", "transfer-encoding", "connection", "date", "server"):
                    self.send_header(k, v)
            self.send_header("content-length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
        do_GET = do_POST = do_PUT = do_DELETE = do_OPTIONS = _go

        def log_message(self, *a):
            pass

    def cut(n, then_gone=False, body=None):
        todo.update(then_gone=then_gone, body=body, n=n)
        return todo
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", cut
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("then", ["gone", "alive"])
@pytest.mark.parametrize("n", [0, 20])
def test_a_status_a_proxy_cuts_off_cleanly_is_no_answer(home, tmp_path, n, then):  # noqa: F811
    with _servers(tmp_path) as (robot, brain, _), _proxy(brain) as (url, cut):
        page = home((robot, url))
        start_search(page, "unicorn")
        card_says(page, "Searching for the unicorn")
        page.evaluate(WATCH)
        todo = cut(n, then_gone=then == "gone")
        if then == "gone":
            text = card_says(page, "Lost contact with the autopilot", timeout=15000)
            assert "searching for the unicorn" in text and "Tap STOP" in text, text
            _rises(page)
        else:
            page.wait_for_timeout(4000)
            card_says(page, "Searching for the unicorn")
        expect(page.locator("#stop-bar")).to_be_visible()
        said = page.evaluate("() => [...new Set(window.__said)]")
        assert todo["cuts"] == 1
        assert not [s for s in said if "no longer has" in s], said
        # Contact is lost, never "Ready" in its place. The reconnect draws "Ready"
        # for one request, as after any lost read: 3.399.Z.
        first = next(s for s in said if re.search("Ready|Lost contact", s))
        assert first.startswith("Lost contact"), said
        plain_home(page)


def test_a_whole_answer_that_is_not_json_stays_an_answer(home, tmp_path):  # noqa: F811
    with _servers(tmp_path) as (robot, brain, _), _proxy(brain) as (url, cut):
        page = home((robot, url))
        start_search(page, "unicorn")
        card_says(page, "Searching for the unicorn")
        page.evaluate(WATCH)
        todo = cut(0, body=b"<html><body>another page</body></html>")
        said = _said(page, "no longer has the search")
        assert todo["cuts"] == 1 and not [s for s in said if "Lost" in s], said
