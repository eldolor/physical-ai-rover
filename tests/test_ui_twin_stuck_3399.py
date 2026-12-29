# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.C: stuck, refused and out of contact, said on the page
(docs/plans/ros-alignment/3.399-twin-ux.md, criteria 3, 4 and 5; the Log says
how each is measured).

Against a live simulator robot server and autopilot that need a dummy code.
Each test was seen to fail on the page before 3.399.C, and
`evaluations/twin-ux-3399/C/mutants.py` puts each fix back.
"""

import contextlib
import json
import pathlib
import re
import time

import httpx
import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402

from tests.test_ui import browser, free_port, twin_server  # noqa: F401,E402
from tests.test_ui_operator_words import jargon_hits  # noqa: E402
from tests.test_ui_stage3b import _live  # noqa: E402
from tests.test_ui_twin_status_3399 import (  # noqa: F401,E402
    CODE, RAW, START, _env, card_says, home, plain_home)

expect = sync_api.expect
HDR = {"x-app-secret": CODE}
STUCK = r"hasn.t moved for \d+ s"
# The states a search stands still in on purpose, as the autopilot's status
# says them (control/mission_runner.py's status()).
EXCUSED = {
    "paused": {"paused": {"by": "twin-dpad", "reason": "a person drives", "for_s": 3, "detail": None}},
    "nav_starting": {"explore": {"goal_refused": "nav2_starting", "ask": None}},
    "charging": {"charge": {"state": "charging", "v": 11.1, "resume_v": 12.0, "cycles": 1, "history": []}},
    "returning": {"return": {"state": "returning", "reason": None}},
    "asking": {"explore": {"goal_refused": None, "ask": {"choice": 1}}},
    "route_hold": {"route_hold": {"for_s": 3.0}},
    "cloud_check": {"tier": {"in_flight": "arrival_confirmation", "holding": None, "stats": {}}},
}


@contextlib.contextmanager
def _servers(cwd, brain_app="control.brain_server:app", **sim_env):
    """A robot server and an autopilot of this test's own. Mid-test,
    `ends["brain"]()` kills the autopilot: it is gone and has said nothing, so
    the page can only find it lost. `ends["brain_told"]()` tells it to stop, as
    a restart does: it ends its search first, and a read it is serving then
    gets that end (3.399.V)."""
    rp, bp = free_port(), free_port()
    procs = []

    def kill():
        procs[0].kill()
        procs[0].wait()

    env = {**_env(cwd, rp), **sim_env}
    with _live("robot.server:app", rp, env, cwd) as robot:
        inner = contextlib.ExitStack()
        try:
            brain = inner.enter_context(_live(brain_app, bp, env, cwd, procs.append))
            yield robot, brain, {"brain": kill, "brain_told": inner.close}
            with contextlib.suppress(httpx.HTTPError):
                httpx.post(brain + "/mission/stop", headers=HDR, timeout=5)
        finally:
            inner.close()


@pytest.fixture
def servers(tmp_path):
    with _servers(tmp_path) as s:
        yield s


@pytest.fixture
def blocked(tmp_path):
    """A robot whose every FORWARD its safety refuses: a thing 20 cm ahead in
    each column of the simulator's floor band (3.252's phantom, at share 1).

    3.399.C's test relied on the rule-based scene asking for FORWARDs the veto
    refuses. 3.425 fixed that: the robot turns away instead, and is not stuck.
    `tests/insisting_brain.py` puts back that one comparison, so the page still
    meets a run of real refusals."""
    with _servers(tmp_path, brain_app="tests.insisting_brain:app", SIM_DEPTH_PHANTOM="1,20,20") as s:
        yield s


@pytest.fixture
def shut_down_in_a_read(tmp_path):
    """An autopilot that answers a status read made in a search only once the
    search has ended (`tests/late_status_brain.py`), and `held()`, which waits
    until it is serving one."""
    def held():
        end = time.monotonic() + 15
        while not (tmp_path / "status-held").exists():
            assert time.monotonic() < end, "the page read no status"
            time.sleep(0.02)
    with _servers(tmp_path, brain_app="tests.late_status_brain:app") as s:
        yield (*s, held)


def drive_into_a_wall(robot):
    """FORWARD until the robot's safety refuses it; the refusal's detail."""
    for _ in range(80):
        r = httpx.post(robot + "/action", json={"action": "FORWARD"},
                       headers={**HDR, "x-driver": "twin-dpad"}, timeout=10).json()
        if r.get("executed") is False and r.get("reason") == "safety_distance":
            return r.get("detail")
    pytest.fail("the robot never met a wall")


def start_search(page, target="red backpack"):
    page.fill("#brain-target", target)
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    page.click(START)
    expect(page.locator(START)).to_have_text("Stop", timeout=30000)


def odometry(robot):
    o = httpx.get(robot + "/odometry", headers=HDR, timeout=5).json()
    return o["distance_m"], o["heading_deg"]


def card(page):
    return page.locator("#mission-card").inner_text()


# ---------- criterion 3: stuck ----------

def quiet(handler):
    """A route handler that says nothing once its server has gone (teardown)."""
    def run(route):
        try:
            handler(route)
        except sync_api.Error:
            with contextlib.suppress(sync_api.Error):
                route.abort()
    return run


def _hold_odometry(page, robot, moved=None):
    """The robot's odometry as the page reads it, held at its first reading
    (the page's network); `moved["on"]` adds half a metre."""
    first = {}

    @quiet
    def held(route):
        if not first:
            first["body"] = route.fetch().json()
        body = dict(first["body"])
        if moved and moved.get("on"):
            body["distance_m"] = (body.get("distance_m") or 0) + 0.5
        route.fulfill(json=body)
    page.route(robot + "/odometry", held)


def _excuse(page, brain, fields):
    @quiet
    def patched(route):
        r = route.fetch()
        body = r.json()
        if body.get("running"):
            for k, v in fields.items():
                body[k] = {**(body.get(k) or {}), **v} if k == "explore" else v
        route.fulfill(response=r, json=body)
    page.route(brain + "/mission/status", patched)


def test_a_robot_whose_moves_are_refused_is_said_stuck_within_25_s(home, blocked):
    """Real refusals: the simulator's safety refuses every FORWARD of the search."""
    robot, brain, _ = blocked
    page = home((robot, brain))
    start_search(page)
    last, moved_at, said_at = odometry(robot), time.monotonic(), None
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        now = odometry(robot)
        if abs(now[0] - last[0]) >= 0.02 or abs((now[1] - last[1] + 180) % 360 - 180) >= 2:
            last, moved_at = now, time.monotonic()
        if re.search(STUCK, card(page)):
            said_at = time.monotonic()
            break
        page.wait_for_timeout(500)
    assert said_at is not None, card(page)
    assert said_at - moved_at <= 25, said_at - moved_at
    text = card(page)
    assert re.search("too close|in front", text) and "Tap STOP" in text, text
    expect(page.locator("#stop-bar")).to_be_visible()
    plain_home(page)


def test_a_robot_that_stops_moving_is_said_stuck_and_clears_when_it_moves(home, servers):
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")              # not in the house: the search runs on
    moved = {}
    _hold_odometry(page, robot, moved)
    held_at = time.monotonic()
    text = card_says(page, STUCK, timeout=30000)
    assert time.monotonic() - held_at <= 25
    assert "Tap STOP" in text and "Drive tab" in text, text
    expect(page.locator("#stop-bar")).to_be_visible()
    plain_home(page)
    moved["on"] = True
    card_says(page, "Searching for the unicorn", timeout=5000)


def test_no_stuck_report_while_it_waits_charges_asks_or_drives_home(home, servers):
    """Each excused state on its own page over a robot held still for 30 s,
    beside a control page that must say stuck."""
    robot, brain, _ = servers
    control = home((robot, brain))
    start_search(control, "unicorn")
    _hold_odometry(control, robot)
    pages = {}
    for name, fields in EXCUSED.items():
        p = home((robot, brain))
        _hold_odometry(p, robot)
        _excuse(p, brain, fields)
        pages[name] = p
    for p in pages.values():
        expect(p.locator(START)).to_have_text("Stop", timeout=20000)
    said = {}
    end = time.monotonic() + 30
    while time.monotonic() < end:
        for name, p in pages.items():
            if re.search(STUCK, card(p)):
                said.setdefault(name, card(p))
        time.sleep(0.5)
    assert said == {}, said
    assert re.search(STUCK, card(control)), card(control)


# ---------- criterion 4: contact lost ----------

def _seconds(page):
    m = re.search(r"(\d+) s ago", card(page))
    return int(m.group(1)) if m else None


def _rises(page):
    a = _seconds(page)
    page.wait_for_timeout(3000)
    b = _seconds(page)
    assert a is not None and b is not None and 2 <= b - a <= 4, (a, b, card(page))


def _cut(page, url):
    page.route(url + "/**", lambda route: route.abort())


def test_the_card_stays_when_the_autopilot_is_lost_mid_search(home, servers):
    robot, brain, ends = servers
    page = home((robot, brain))
    start_search(page)
    ends["brain"]()
    text = card_says(page, "Lost contact with the autopilot", timeout=15000)
    assert "searching for the red backpack" in text and "Tap STOP" in text, text
    _rises(page)
    expect(page.locator("#stop-bar")).to_be_visible()
    plain_home(page)


def test_your_own_stop_is_still_said_to_be_yours(home, servers):
    """Beside 3.399.V's two: a tap on Stop, over a live search."""
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page)
    card_says(page, "Searching for the red backpack")
    page.click(START)
    text = card_says(page, "you pressed Stop")
    assert "shut down" not in text, text
    expect(page.locator("#mission-return")).to_contain_text("you stopped the search")
    assert _status(brain)["end_via"] == "brain_stop"
    plain_home(page)


def test_a_status_cut_off_as_the_autopilot_dies_is_contact_lost(home, tmp_path):
    """3.399.V: the answer's first bytes came and the rest never did. The page
    read that as "nothing runs" and said Ready over a search under way."""
    with _servers(tmp_path, brain_app="tests.cut_status_brain:app") as (robot, brain, _):
        page = home((robot, brain))
        start_search(page)
        text = card_says(page, "Lost contact with the autopilot", timeout=15000)
        assert "searching for the red backpack" in text and "Tap STOP" in text, text
        _rises(page)
        expect(page.locator("#stop-bar")).to_be_visible()
        plain_home(page)


@pytest.mark.parametrize("engineer", [False, True])
def test_a_search_the_autopilot_ended_as_it_shut_down_is_not_said_to_be_your_stop(
        home, shut_down_in_a_read, engineer):
    """3.399.V: told to stop, the autopilot ends its search, and the page's
    read under way gets that end. It said "you pressed Stop", and nobody had."""
    robot, brain, ends, held = shut_down_in_a_read
    page = home((robot, brain), engineer=engineer)
    start_search(page)
    held()
    page.evaluate("""() => {
      window.__said = [];
      const see = () => { for (const id of ['mission-card', 'brain-tel-outcome', 'mission-return'])
        window.__said.push(document.getElementById(id).textContent);
        for (const el of document.querySelectorAll('.toast')) window.__said.push(el.textContent); };
      new MutationObserver(see).observe(document.body, {subtree: true, childList: true, characterData: true});
    }""")
    ends["brain_told"]()
    page.wait_for_function("() => window.__said.some((s) => /unreachable/.test(s))", timeout=10000)
    said = page.evaluate("() => [...new Set(window.__said)]")
    words = "the brain shut down" if engineer else "the autopilot shut down"
    assert any(words in s for s in said), said
    # Its end was read, so the search is over, not lost.
    assert not [s for s in said if re.search("pressed|you stopped|Lost contact with", s)], said
    expect(page.locator(START)).to_have_text("Start")
    if not engineer:
        for start in ("Stopped", "Didn't go back to the dock"):
            assert any(s.startswith(start) and s.endswith(words + ".") for s in said), (start, said)
        plain_home(page)


def test_the_card_stays_when_the_robot_is_lost_mid_search(home, servers):
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page)
    _cut(page, robot)
    text = card_says(page, "Lost contact with the robot", timeout=20000)
    assert "searching for the red backpack" in text, text
    _rises(page)
    expect(page.locator("#stop-bar")).to_be_visible()
    plain_home(page)


def test_a_stop_that_reaches_neither_says_what_to_do(home, servers):
    robot, brain, ends = servers
    page = home((robot, brain))
    start_search(page)
    _cut(page, robot)
    ends["brain"]()
    text = card_says(page, "Lost contact with the robot and the autopilot", timeout=20000)
    assert "switch it off" in text, text
    _rises(page)
    expect(page.locator("#stop-bar")).to_be_visible()
    page.click("#btn-stop-bar")
    expect(page.locator(".toast").last).to_contain_text("switch it off", timeout=10000)
    plain_home(page)


# The requests a STOP tap sends in each lost state, as the page before 3.399.C
# sent them (evaluations/twin-ux-3399/C/stop_requests.py records both pages).
STOP_SENDS = {
    "brain": [("POST", "robot", "/stop", "{}", "twin-dpad")],
    "robot": [("POST", "robot", "/stop", "{}", "twin-dpad"),
              ("POST", "brain", "/mission/stop", None, None)],
    "both": [("POST", "robot", "/stop", "{}", "twin-dpad")],
}


def stop_sends(page, robot, brain, tap):
    """Every request but a read that `tap()` sends, as (method, server, path,
    body, x-driver), each with this page's code."""
    sent = []

    def seen(r):
        who = "robot" if r.url.startswith(robot) else "brain" if r.url.startswith(brain) else None
        # The Find box's reading of a running target is no stop's (rules only).
        if who and r.method != "GET" and not r.url.endswith("/mission/request/parse"):
            sent.append((r.method, who, r.url[len(robot if who == "robot" else brain):],
                         r.post_data, r.headers.get("x-driver"), r.headers.get("x-app-secret")))
    page.on("request", seen)
    tap()
    page.wait_for_timeout(2500)
    page.remove_listener("request", seen)
    assert all(s[5] == CODE for s in sent), sent
    return [s[:5] for s in sent]


@pytest.mark.parametrize("lost", ["brain", "robot", "both"])
def test_stops_requests_are_the_same_in_each_lost_state(home, servers, lost):
    robot, brain, ends = servers
    page = home((robot, brain))
    start_search(page)
    if lost in ("robot", "both"):
        _cut(page, robot)
    if lost in ("brain", "both"):
        ends["brain"]()
    card_says(page, "Lost contact", timeout=20000)
    got = stop_sends(page, robot, brain, lambda: page.click("#btn-stop-bar"))
    assert got == STOP_SENDS[lost], got


def test_a_failed_mission_stop_says_what_to_do(home, servers):
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page)
    page.route(brain + "/mission/stop", lambda route: route.abort())
    page.click(START)
    toast = page.locator(".toast").last
    expect(toast).to_contain_text("Couldn't stop", timeout=10000)
    expect(toast).to_contain_text("switch it off")
    assert "—" not in toast.inner_text()
    plain_home(page)


# ---------- criterion 5: refusals ----------

NOTE = "#drive-note"


def drive_page(home, stack, engineer=False, buttons=True):
    """Drive. `buttons`: the buttons stand in for the joystick, as they do
    for an operator when GET /wheels does not answer (3.398.B)."""
    page = home(stack, engineer=engineer)
    if buttons and not engineer:
        page.route(stack[0] + "/wheels", lambda route: route.fulfill(status=404, json={"detail": "Not Found"})
                   if route.request.method == "GET" else route.continue_())
        page.reload(wait_until="load")             # the wheels are asked at load
        page.wait_for_function("() => !!document.body.dataset.tab")
    page.click("#tab-btn-drive")
    expect(page.locator("#btn-stop")).to_be_enabled(timeout=15000)
    if buttons:
        expect(page.locator("#btn-left")).to_be_visible(timeout=15000)
    return page


def press(page, sel="#btn-forward"):
    page.click(sel)
    page.wait_for_timeout(800)


def _joystick_hold(page, x, y, ms):
    page.wait_for_function(
        "() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'",
        timeout=10000)
    box = page.locator("#joystick").bounding_box()
    cx, cy, r = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, box["width"] / 2
    page.mouse.move(cx, cy)
    page.mouse.down()
    page.mouse.move(cx + x * r * 0.9, cy - y * r * 0.9, steps=4)
    page.wait_for_timeout(ms)
    page.mouse.up()
    page.wait_for_timeout(800)


def test_a_real_safety_refusal_is_said_in_words_and_clears_when_it_moves(home, servers):
    """An operator's joystick, pushed forward into a wall of the simulator."""
    robot, brain, _ = servers
    drive_into_a_wall(robot)
    page = drive_page(home, (robot, brain), engineer=False, buttons=False)
    _joystick_hold(page, 0, 1, 1200)
    expect(page.locator(NOTE)).to_be_visible(timeout=5000)
    said = page.locator(NOTE).inner_text()
    assert said.startswith("Can't drive: ") and "too close in front" in said, said
    assert jargon_hits(said) == [] and not RAW.search(said), said
    expect(page.locator("#tel-safety")).to_be_hidden()
    expect(page.locator("#log")).to_be_hidden()
    _joystick_hold(page, 1, 0, 1500)               # a turn, carried out
    expect(page.locator(NOTE)).to_be_hidden(timeout=5000)


def test_a_refusal_clears_when_another_driver_moves_the_robot(home, servers):
    robot, brain, _ = servers
    page = drive_page(home, (robot, brain))
    page.route(robot + "/action", lambda route: route.fulfill(json={
        "executed": False, "reason": "safety_distance",
        "detail": "Blocked FORWARD: distance=12.0cm < min=18cm (depth_grid)"}), times=1)
    press(page, "#btn-left")
    expect(page.locator(NOTE)).to_be_visible(timeout=5000)
    page.wait_for_timeout(1500)                    # the page's hold lapses
    r = httpx.post(robot + "/action", json={"action": "LEFT", "angle": 45},
                   headers={**HDR, "x-driver": "brain"}, timeout=10).json()
    assert r.get("executed") is not False, r
    expect(page.locator(NOTE)).to_be_visible()     # nothing read yet says it moved
    press(page, "#btn-look-center")                # a camera press: no move, but a frame and its odometry
    expect(page.locator(NOTE)).to_be_hidden(timeout=10000)


@pytest.mark.parametrize("reason,detail,words", [
    ("preempted", "brain is driving -- twin-dpad is lower priority and was refused",
     "another phone is driving"),
    ("no_feedback", "no wheel feedback for 0.6 s", "wheels aren't reporting"),
    ("safety_distance", "turn left clamped: a corner would come within 1.1cm < 1.3cm (scan_footprint)",
     "a corner is too close to turn"),
    ("safety_distance", "Blocked LEFT: something only a later server says", "something is too close"),
])
def test_other_refusals_are_said_in_words(home, servers, reason, detail, words):
    robot, brain, _ = servers
    page = drive_page(home, (robot, brain))
    page.route(robot + "/action", lambda route: route.fulfill(
        json={"executed": False, "reason": reason, "detail": detail}))
    press(page, "#btn-left")
    expect(page.locator(NOTE)).to_be_visible(timeout=5000)
    said = page.locator(NOTE).inner_text()
    assert said.startswith("Can't turn left: ") and words in said, said
    assert jargon_hits(said) == [] and not RAW.search(said), said


def test_engineer_safety_line_never_says_ok_unless_it_is(home, servers):
    robot, brain, _ = servers
    page = home((f"http://127.0.0.1:{free_port()}", brain), engineer=True, page_from=robot)
    page.click("#tab-btn-drive")
    page.wait_for_timeout(1500)
    assert "OK" not in page.locator("#tel-safety").inner_text(), page.locator("#tel-safety").inner_text()
    page = drive_page(home, (robot, brain), engineer=True)
    expect(page.locator("#tel-safety")).to_contain_text("OK", timeout=5000)
    page.route(robot + "/action", lambda route: route.fulfill(json={
        "executed": False, "reason": "safety_distance",
        "detail": "Blocked FORWARD: distance=12.0cm < min=18cm (depth_grid)"}), times=1)
    press(page)
    expect(page.locator("#tel-safety")).to_contain_text("VETOED", timeout=5000)
    page.wait_for_timeout(2000)                    # past the old flash
    expect(page.locator("#tel-safety")).to_contain_text("VETOED")
    assert "Blocked FORWARD" in page.locator(NOTE).inner_text()      # Engineer mode: the raw text
    press(page, "#btn-left")
    expect(page.locator("#tel-safety")).to_contain_text("OK", timeout=5000)
    page.route(robot + "/battery", lambda route: route.abort())     # it stops answering
    expect(page.locator("#tel-safety")).to_contain_text("not answering", timeout=30000)


def test_drive_says_when_the_robot_stops_answering_and_stop_stays(home, servers):
    robot, brain, _ = servers
    page = drive_page(home, (robot, brain), buttons=False)
    page.route(robot + "/battery", lambda route: route.abort())
    expect(page.locator(NOTE)).to_contain_text("Lost contact with the robot", timeout=30000)
    said = page.locator(NOTE).inner_text()
    assert "switch it off" in said and jargon_hits(said) == [], said
    stop = "#btn-joystick-stop" if page.locator("#joystick-wrap").is_visible() else "#btn-stop"
    expect(page.locator(stop)).to_be_visible()
    expect(page.locator(stop)).to_be_enabled()


def test_a_stop_bar_tap_that_can_reach_nothing_says_so(home, servers):
    """A page that never reached the robot, over a search started elsewhere,
    loses the autopilot: STOP tries the robot's address once, where nothing
    listens, and says so (3.399.R, M98)."""
    robot, brain, ends = servers
    httpx.post(brain + "/mission/start", headers=HDR, timeout=30,
               json={"target_object": "unicorn", "policy": "frontier"}).raise_for_status()
    dead = f"http://127.0.0.1:{free_port()}"
    page = home((dead, brain), page_from=robot)
    expect(page.locator("#stop-bar")).to_be_visible(timeout=20000)
    ends["brain"]()
    text = card_says(page, "Lost contact with the robot and the autopilot", timeout=15000)
    assert "switch it off" in text, text
    got = stop_sends(page, dead, brain, lambda: page.click("#btn-stop-bar"))
    assert got == [("POST", "robot", "/stop", "{}", "twin-dpad")], got
    expect(page.locator(".toast").last).to_contain_text("can't reach the robot or the autopilot")
    plain_home(page)


# ---------- 3.399.C's review ----------

def _settings_connect(page, which, url):
    """Point the page at another robot or autopilot, as Settings' Connect does."""
    field, code, button = {"robot": ("cfg-server-url", "cfg-server-secret", "btn-connect"),
                           "brain": ("cfg-brain-url", "cfg-brain-secret", "btn-brain-connect")}[which]
    page.evaluate("([f, c, b, url, code]) => { document.getElementById(f).value = url;"
                  " document.getElementById(c).value = code; document.getElementById(b).click(); }",
                  [field, code, button, url, CODE])


def test_drive_promises_no_self_stop_while_the_autopilot_drives(home, servers):
    """Review fix 1: a search keeps commanding the robot, so the watchdog's
    self-stop is no promise then."""
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    page.click("#tab-btn-drive")
    page.route(robot + "/battery", lambda route: route.abort())
    expect(page.locator(NOTE)).to_contain_text("Lost contact with the robot", timeout=30000)
    said = page.locator(NOTE).inner_text()
    assert "autopilot" in said and "stops by itself" not in said, said
    assert "STOP" in said and jargon_hits(said) == [], said


def test_drive_names_no_lapse_it_never_read(home, servers):
    """Review fix 1: no `watchdog_timeout_s` read, no seconds made up."""
    robot, brain, _ = servers
    page = drive_page(home, (robot, brain), buttons=False)

    @quiet
    def no_lapse(route):
        r = route.fetch()
        body = r.json()
        body.pop("watchdog_timeout_s", None)
        route.fulfill(response=r, json=body)
    page.route(robot + "/health", no_lapse)
    page.reload(wait_until="load")
    page.wait_for_function("() => !!document.body.dataset.tab")
    page.click("#tab-btn-drive")
    expect(page.locator("#btn-stop")).to_be_enabled(timeout=15000)
    page.route(robot + "/battery", lambda route: route.abort())
    expect(page.locator(NOTE)).to_contain_text("Lost contact with the robot", timeout=30000)
    said = page.locator(NOTE).inner_text()
    assert not re.search(r"after \d+ s", said) and "switch it off" in said, said


def test_a_robot_this_page_switched_off_is_not_said_lost(home, servers):
    """Review fix 2: the power-off is the page's own; its card says so."""
    robot, brain, _ = servers
    page = home((robot, brain), engineer=True)
    page.click("#btn-settings")
    expect(page.locator("#btn-shutdown")).to_be_enabled(timeout=10000)
    page.click("#btn-shutdown")
    page.click("#btn-shutdown-yes")
    page.route(robot + "/battery", lambda route: route.abort())
    page.click("#tab-btn-drive")
    page.wait_for_timeout(15000)                   # well past the quiet line
    expect(page.locator(NOTE)).to_be_hidden()
    line = page.locator("#tel-safety").inner_text()
    assert "not answering" not in line and "OK" not in line, line


def test_another_autopilot_is_not_said_lost_mid_search(home, servers):
    """Review fix 3: pointed at another autopilot, the last one's search is
    not this page's to report lost."""
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    _settings_connect(page, "brain", f"http://127.0.0.1:{free_port()}")
    page.click("#tab-btn-home")
    page.wait_for_timeout(8000)
    assert "Lost contact with the autopilot" not in card(page), card(page)


# ---------- 3.399.L: what the last autopilot still owes ----------
# Its answers can land after the page has turned to another one. Each test
# holds one back at the page's network until then, so the order is certain.

class Held:
    """Requests to `url` kept unanswered once `on`, until release() or drop().
    The server's own answer, if it gives one, is read before it is held;
    `patch(body)` changes it. One whose answer is still being read at the
    release is answered as soon as it is in. Every wait here has a limit."""

    def __init__(self, page, url, *, on=True, ask=True, patch=None):
        self.page, self.on, self.ask, self.patch, self.kept = page, on, ask, patch, []
        self.last, self.over = None, []
        page.on("requestfinished", lambda r: self.over.append(r))
        page.on("requestfailed", lambda r: self.over.append(r))
        page.route(url, quiet(self._meet))

    def _meet(self, route):
        if not self.on:
            route.continue_()
            return
        answer = None
        if self.ask:
            r = route.fetch()
            body = r.json()
            if self.patch:
                self.patch(body)
            answer = {"response": r, "json": body}
        if self.on:
            self.kept.append((route, answer))
        else:
            self._answer(route, answer)

    def _answer(self, route, answer):
        quiet(self.last or (lambda r: r.fulfill(**answer)))(route)

    def wait(self, timeout=15, n=1):
        end = time.monotonic() + timeout
        while len(self.kept) < n:
            assert time.monotonic() < end, "nothing to hold"
            self.page.wait_for_timeout(50)

    def _end(self, last, timeout=15):
        self.last, self.on = last, False
        kept, self.kept = self.kept, []
        for route, answer in kept:
            self._answer(route, answer)
        end = time.monotonic() + timeout           # each in the page, whole
        while left := [r.request.url for r, _ in kept if r.request not in self.over]:
            assert time.monotonic() < end, f"released, and never in the page: {left}"
            self.page.wait_for_timeout(50)
        self.page.wait_for_timeout(500)            # and read by it

    def release(self):
        self._end(None)

    def drop(self):
        self._end(lambda route: route.abort())


def _status(brain):
    return httpx.get(brain + "/mission/status", headers=HDR, timeout=5).json()


def _another(page, brain, **status):
    """Another autopilot, at an address of its own: it answers as `brain`
    does, but for a status with `status` over it."""
    url = f"http://127.0.0.1:{free_port()}"
    body = {**_status(brain), **status}

    @quiet
    def answer(route):
        path = route.request.url[len(url):]
        if path == "/mission/status":
            route.fulfill(json=body)
        else:
            route.fulfill(response=route.fetch(url=brain + path))
    page.route(url + "/**", answer)
    return url


def _connected_to(page, url):
    expect(page.locator("#brain-connection-status")).to_contain_text("Connected", timeout=10000)
    expect(page.locator("#brain-connection-status")).to_contain_text(url)


def _never_lost(page, for_ms=6000):
    end = time.monotonic() + for_ms / 1000
    while time.monotonic() < end:
        assert "Lost contact with the autopilot" not in card(page), card(page)
        page.wait_for_timeout(200)


def test_a_late_status_of_the_last_autopilot_starts_no_search(home, servers):
    """The cause of the test above failing now and then: a status poll out at
    the change of address set the last search running again, and the new,
    unreachable address was then reported lost."""
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    old = Held(page, brain + "/mission/status")
    old.wait()
    url = f"http://127.0.0.1:{free_port()}"
    new = Held(page, url + "/**", ask=False)       # no answer from it yet
    _settings_connect(page, "brain", url)
    page.click("#tab-btn-home")
    new.wait()
    old.release()
    new.drop()                                     # and now nobody is there
    _never_lost(page)
    expect(page.locator(START)).to_have_text("Start")


def test_another_autopilots_search_shows_while_the_last_never_answers(home, servers):
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    url = _another(page, brain, target_object="teapot")
    old = Held(page, brain + "/mission/status")
    old.wait()
    _settings_connect(page, "brain", url)
    page.click("#tab-btn-home")
    card_says(page, "teapot", timeout=5000)
    old.drop()
    assert "teapot" in card(page), card(page)


def test_a_lost_last_autopilot_is_not_said_of_the_next(home, servers):
    """The idle page's liveness ping, failing after the change of address."""
    robot, brain, _ = servers
    page = home((robot, brain))
    expect(page.locator(START)).to_have_text("Start", timeout=15000)
    _connected_to(page, brain)
    url = _another(page, brain)
    old = Held(page, brain + "/mission/status", ask=False)
    old.wait()
    _settings_connect(page, "brain", url)
    _connected_to(page, url)
    old.drop()
    _connected_to(page, url)
    assert "Lost the autopilot" not in page.evaluate("() => document.body.innerText")


def test_a_late_start_answer_starts_no_search_on_the_next_autopilot(home, servers):
    robot, brain, _ = servers
    page = home((robot, brain))
    old = Held(page, brain + "/mission/start")
    page.fill("#brain-target", "unicorn")
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    page.click(START)
    old.wait()
    url = f"http://127.0.0.1:{free_port()}"
    new = Held(page, url + "/**", ask=False)
    _settings_connect(page, "brain", url)
    page.click("#tab-btn-home")
    new.wait()
    old.release()
    expect(page.locator(".toast").last).to_contain_text("started on the autopilot this page was connected to before")
    assert jargon_hits(page.locator(".toast").last.inner_text()) == []
    new.drop()
    _never_lost(page)
    expect(page.locator(START)).to_have_text("Start")


def test_a_late_stop_answer_ends_no_search_of_the_next_autopilot(home, servers):
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    url = _another(page, brain, target_object="teapot")
    old = Held(page, brain + "/mission/stop")
    page.click(START)                              # Stop
    old.wait()
    _settings_connect(page, "brain", url)
    page.click("#tab-btn-home")
    card_says(page, "teapot", timeout=5000)
    new = Held(page, url + "/mission/status", ask=False)   # no later status puts it right
    new.wait()
    old.release()
    assert "teapot" in card(page), card(page)
    expect(page.locator(START)).to_have_text("Stop", timeout=1000)
    new.drop()


def test_a_late_failed_stop_polls_no_other_autopilot(home, servers):
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    old = Held(page, brain + "/mission/stop", ask=False)
    page.click(START)                              # Stop
    old.wait()
    url = f"http://127.0.0.1:{free_port()}"
    asked = []
    page.on("request", lambda r: r.url.startswith(url) and asked.append(r.url[len(url):]))
    new = Held(page, url + "/**", ask=False)
    _settings_connect(page, "brain", url)
    new.wait()
    old.drop()
    expect(page.locator(".toast").last).to_contain_text("Couldn't stop")     # the tap's own outcome, said
    page.wait_for_timeout(1500)
    assert "/mission/status" not in asked, asked
    new.drop()


def test_a_late_frame_ends_no_search_of_the_next_autopilot(home, servers):
    """The status that says a search ended waits for the robot's frame before
    its ending is told, and before the page stops watching."""
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    url = _another(page, brain, target_object="teapot")
    frame = Held(page, robot + "/frame")
    frame.wait()
    ended = {**_status(brain), "running": False, "outcome": "exhausted"}
    page.route(brain + "/mission/status", lambda route: route.fulfill(json=ended))
    expect(page.locator(START)).to_have_text("Start", timeout=5000)
    _settings_connect(page, "brain", url)
    page.click("#tab-btn-home")
    card_says(page, "teapot", timeout=5000)
    page.evaluate("() => document.querySelectorAll('.toast').forEach(el => el.remove())")
    frame.release()
    page.wait_for_timeout(500)
    assert page.locator(".toast").all_inner_texts() == []


def test_a_late_frame_ends_no_newer_search(home, servers):
    """L's review: the same, with the next search on the same autopilot."""
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    frame = Held(page, robot + "/frame")
    frame.wait()
    httpx.post(brain + "/mission/stop", headers=HDR, timeout=10)     # not by this page
    expect(page.locator(START)).to_have_text("Start", timeout=5000)
    start_search(page, "teapot")
    card_says(page, "teapot", timeout=5000)
    page.evaluate("() => document.querySelectorAll('.toast').forEach(el => el.remove())")
    asked = []
    page.on("request", lambda r: r.url == brain + "/mission/status" and asked.append(1))
    frame.release()
    assert page.locator(".toast").all_inner_texts() == []     # at once: a toast goes in seconds
    del asked[:]
    page.wait_for_timeout(2500)
    assert len(asked) >= 2, "the page stopped watching the newer search"
    expect(page.locator(START)).to_have_text("Stop")


def test_an_ending_is_told_though_contact_is_lost_before_the_frame(home, servers):
    """L's review: only another autopilot or another search leaves it unsaid."""
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    ended = {**_status(brain), "running": False, "outcome": "exhausted"}
    frame = Held(page, robot + "/frame")
    frame.wait()
    page.route(brain + "/mission/status", lambda route: route.fulfill(json=ended))
    expect(page.locator(START)).to_have_text("Start", timeout=5000)
    page.route(brain + "/**", lambda route: route.abort())
    expect(page.locator(".toast", has_text="Lost the autopilot")).to_be_visible(timeout=5000)
    frame.release()
    expect(page.locator(".toast", has_text="Looked everywhere")).to_be_visible(timeout=2000)


def test_a_late_report_of_the_last_autopilot_is_not_drawn(home, servers):
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    stop = Held(page, brain + "/mission/stop", patch=lambda b: b["status"].update(report=None))
    page.click(START)                              # Stop
    stop.wait()
    stop.release()
    report = Held(page, brain + "/mission/status", patch=lambda b: b.update(
        report={"rooms_entered": ["the pantry"], "mapped_free_m2": 3}))
    report.wait()
    url = _another(page, brain, outcome="idle", report=None)
    _settings_connect(page, "brain", url)
    _connected_to(page, url)
    report.release()
    assert "pantry" not in (page.locator("#brain-tel-report").text_content() or "")


def test_a_late_check_of_the_last_autopilot_is_not_said(home, servers):
    robot, brain, _ = servers
    page = home((robot, brain))
    _connected_to(page, brain)
    ended = dict(running=False, outcome="arrived_unconfirmed", target_object="unicorn")
    waits = _another(page, brain, **ended, late_confirmation={"state": "waiting"})
    _settings_connect(page, "brain", waits)
    _connected_to(page, waits)
    check = Held(page, waits + "/mission/status", ask=False)
    check.wait()                                   # its next look, 3 s on
    check.kept = [(route, {"json": {**_status(brain), **ended, "late_confirmation": {
        "state": "confirmed", "at": 1}}}) for route, _ in check.kept]
    url = _another(page, brain)
    _settings_connect(page, "brain", url)
    _connected_to(page, url)
    page.evaluate("() => document.querySelectorAll('.toast').forEach(el => el.remove())")
    check.release()
    assert page.locator(".toast").all_inner_texts() == []


# ---------- 3.399.M: a Start that still waits ----------

def _starts(page):
    """Every address a search's start is posted to, from now on."""
    sent = []
    page.on("request", lambda r: r.url.endswith("/mission/start") and sent.append(r.url))
    return sent


class Waits:
    """A Start held in one of its two waits, by the robot's own answers at the
    page's network: a person's hold on the robot, or the question which policy
    to send. Planted at once; nothing waits until `on`. The page gives that
    question up after 2 s (FIND_PROBE_MS); that limit is lifted here, so a slow
    desktop cannot send the Start before the address changes."""

    def __init__(self, page, robot, wait):
        self.page, self.wait, self.on = page, wait, False
        self.policy = Held(page, robot + "/world/goal", on=False)
        if wait == "policy":
            page.evaluate("() => { const real = window.setTimeout; window.setTimeout = (f, ms, ...a) =>"
                          " real.call(window, f, ms === 2000 ? 60000 : ms, ...a); }")
        page.route(robot + "/health", quiet(self._health))

    def _health(self, route):
        r = route.fetch()
        body = r.json()
        if self.on and self.wait == "hold":
            body["authority_holder"] = "twin-dpad"      # a person holds the robot
        route.fulfill(response=r, json=body)

    def tap(self):
        """Start, tapped, and now in the wait."""
        expect(self.page.locator(START)).to_be_enabled(timeout=15000)
        self.on, self.policy.on = True, self.wait == "policy"
        self.page.click(START)
        if self.wait == "hold":
            expect(self.page.locator(START)).to_contain_text("Waiting", timeout=5000)
        else:
            self.policy.wait()

    def end(self):
        self.on = False
        if self.wait == "policy":
            self.policy.release()                       # the simulator's 501


def _start_page(home, servers, wait):
    robot, brain, _ = servers
    page = home((robot, brain))
    waits = Waits(page, robot, wait)
    _connected_to(page, brain)
    page.fill("#brain-target", "unicorn")
    return page, brain, waits


def _said_canceled(page):
    toast = page.locator(".toast", has_text="Start canceled")
    expect(toast).to_be_visible(timeout=5000)
    assert jargon_hits(toast.inner_text()) == []


@pytest.mark.parametrize("wait", ["hold", "policy"])
def test_a_waiting_start_goes_to_no_other_autopilot(home, servers, wait):
    """The person tapped Start for the autopilot the page showed then."""
    page, brain, waits = _start_page(home, servers, wait)
    url = _another(page, brain)
    sent = _starts(page)
    waits.tap()
    _settings_connect(page, "brain", url)
    if wait == "hold":
        _said_canceled(page)                       # at once, though the hold goes on
    _connected_to(page, url)
    waits.end()
    page.click("#tab-btn-home")
    if wait == "policy":
        _said_canceled(page)
    page.wait_for_timeout(1500)
    assert sent == []
    assert _status(brain)["running"] is False
    expect(page.locator(START)).to_have_text("Start")
    expect(page.locator(START)).to_be_enabled()


@pytest.mark.parametrize("wait", ["hold", "policy"])
def test_only_a_reconnect_to_the_same_autopilot_keeps_a_waiting_start(home, servers, wait):
    """The same address again starts as before. Away and back again is a
    change, though the address is the tap's own in the end."""
    page, brain, waits = _start_page(home, servers, wait)
    url = _another(page, brain)
    sent = _starts(page)
    waits.tap()
    _settings_connect(page, "brain", brain)
    waits.end()
    page.click("#tab-btn-home")
    expect(page.locator(START)).to_have_text("Stop", timeout=10000)
    assert sent == [brain + "/mission/start"]
    page.click(START)                              # Stop
    expect(page.locator(START)).to_have_text("Start", timeout=15000)
    del sent[:]
    waits.tap()
    _settings_connect(page, "brain", url)
    _settings_connect(page, "brain", brain)
    waits.end()
    page.click("#tab-btn-home")
    _said_canceled(page)
    page.wait_for_timeout(1500)
    assert sent == []
    assert _status(brain)["running"] is False


def _just_after_a_ping(page, brain):
    """The idle page asks for the status every 5 s, by one timer for the
    page's life. `due()`: the seconds to that timer's next turn."""
    pings = []
    page.on("request", lambda r: r.url == brain + "/mission/status" and pings.append(time.monotonic()))
    page.wait_for_timeout(1500)                    # the connect's own are over
    del pings[:]
    end = time.monotonic() + 8
    while not pings:
        assert time.monotonic() < end, "no ping from an idle page"
        page.wait_for_timeout(50)
    at = pings[0]
    return lambda: 5 - (time.monotonic() - at) % 5


@pytest.mark.parametrize("frame_in", ["after the refusal", "before it"])
def test_a_refused_start_leaves_the_ending_it_met_said(home, servers, frame_in):
    """An ending waits for the robot's frame, and a Start is refused meanwhile.
    The ending is still told, and the page stops asking about it."""
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    ended = {**_status(brain), "running": False, "outcome": "exhausted",
             "report": {"rooms_entered": ["the pantry"], "mapped_free_m2": 3}}
    frame = Held(page, robot + "/frame")
    frame.wait()
    start = Held(page, brain + "/mission/start", ask=False)
    page.route(brain + "/mission/status", lambda route: route.fulfill(json=ended))
    expect(page.locator(START)).to_have_text("Start", timeout=5000)
    expect(page.locator(START)).to_be_enabled(timeout=5000)
    page.wait_for_timeout(2100)       # 3.399.AA: a tap within 2 s of the end is a Stop
    page.click(START)
    start.wait()
    if frame_in == "before it":
        frame.release()
    start._end(lambda route: route.fulfill(status=409, json={"detail": "the robot is busy"}))
    expect(page.locator(".toast", has_text="Couldn't start")).to_be_visible(timeout=8000)
    asked = []
    page.on("request", lambda r: r.url == brain + "/mission/status" and asked.append(1))
    if frame_in == "after the refusal":
        frame.release()
    expect(page.locator(".toast", has_text="Looked everywhere")).to_be_visible(timeout=2000)
    page.wait_for_timeout(1500)
    del asked[:]
    page.wait_for_timeout(4000)
    assert len(asked) <= 1, f"an idle poll goes on: {len(asked)} in 4 s"     # one ping in 5 s


def test_an_ending_waits_for_a_start_still_out(home, servers):
    """M's review: the last search's ending is not told over a newer one the
    autopilot has taken, whose Start is not yet answered."""
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    frame = Held(page, robot + "/frame")
    frame.wait()
    httpx.post(brain + "/mission/stop", headers=HDR, timeout=10)     # not by this page
    expect(page.locator(START)).to_have_text("Start", timeout=5000)
    page.evaluate("() => document.querySelectorAll('.toast').forEach(el => el.remove())")
    page.fill("#brain-target", "teapot")
    start = Held(page, brain + "/mission/start")
    expect(page.locator(START)).to_be_enabled(timeout=5000)
    page.wait_for_timeout(2100)       # 3.399.AA: a tap within 2 s of the end is a Stop
    page.click(START)
    start.wait()                                   # taken, and not yet answered
    frame.release()
    assert page.locator(".toast").all_inner_texts() == []
    start.release()
    expect(page.locator(START)).to_have_text("Stop", timeout=5000)
    said = page.locator(".toast").all_inner_texts()
    assert len(said) == 1 and "earch started" in said[0], said


def test_a_start_never_answered_keeps_no_ending_of_the_next_autopilot(home, servers):
    """M's review: only the autopilot that owes the answer is waited for."""
    robot, brain, _ = servers
    page = home((robot, brain))
    _connected_to(page, brain)
    url = _another(page, brain, running=True, outcome=None, target_object="teapot")
    old = Held(page, brain + "/mission/start", ask=False)
    page.fill("#brain-target", "unicorn")
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    page.click(START)
    old.wait()
    _settings_connect(page, "brain", url)
    page.click("#tab-btn-home")
    card_says(page, "teapot", timeout=5000)
    ended = {**_status(brain), "running": False, "outcome": "exhausted", "target_object": "teapot"}
    page.route(url + "/mission/status", lambda route: route.fulfill(json=ended))
    expect(page.locator(".toast", has_text="Looked everywhere")).to_be_visible(timeout=4000)
    old.drop()


def test_an_error_after_the_ending_is_told_leaves_it_be(home, servers):
    """M's review: the one look after an ending is the page's own, so an error
    there is not said over the ending, nor asked again and again."""
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    ended = {**_status(brain), "running": False, "outcome": "exhausted",
             "report": {"rooms_entered": ["the pantry"], "mapped_free_m2": 3}}
    told, failed = page.locator(".toast", has_text="Looked everywhere"), []     # the first failure is for good

    @quiet
    def answer(route):
        if failed or told.count():
            failed.append(1)
            route.fulfill(status=500, json={"detail": "a gremlin got in"})
        else:
            route.fulfill(json=ended)
    page.route(brain + "/mission/status", answer)
    expect(told).to_be_visible(timeout=8000)
    page.wait_for_timeout(4000)
    assert 1 <= len(failed) <= 2, f"{len(failed)} looks in 4 s"      # the look, and a ping's turn
    assert page.locator(".toast", has_text="error").count() == 0
    assert "gremlin" not in page.evaluate("() => document.body.textContent")


def test_a_search_started_elsewhere_while_an_ending_waits_is_watched(home, servers):
    """The ending told late does not stop the page watching the search that
    began since. Released just after a ping's turn, so the ping cannot help."""
    robot, brain, _ = servers
    page = home((robot, brain))
    _connected_to(page, brain)
    due = _just_after_a_ping(page, brain)
    start_search(page, "unicorn")
    frame = Held(page, robot + "/frame")
    frame.wait()
    httpx.post(brain + "/mission/stop", headers=HDR, timeout=10)     # not by this page
    expect(page.locator(START)).to_have_text("Start", timeout=5000)
    while not 4 < due() < 4.7:
        page.wait_for_timeout(50)
    httpx.post(brain + "/mission/start", headers=HDR, timeout=10,
               json={"target_object": "teapot", "policy": "frontier"}).raise_for_status()
    frame.release()                                # at least 0.5 s of it, waiting
    asked = []
    page.on("request", lambda r: r.url == brain + "/mission/status" and asked.append(1))
    page.wait_for_timeout(2000)
    left = due()
    assert len(asked) >= 2, f"{len(asked)} looks at the new search in 2 s, the ping {left:.1f} s off"
    card_says(page, "teapot", timeout=1000)
    expect(page.locator(START)).to_have_text("Stop")


# ---------- 3.399.P: Drive via brain's start, and a button the last autopilot holds ----------

# Planted before the page opens. `__hold(what)` keeps the answers of one kind
# from the page until `__open()`: the camera, or a fetch whose address ends in
# `what`. `__met` counts the answers kept.
GATE = """(() => {
  let what = null, gate = null, open = null;
  window.__met = 0; window.__cams = [];
  window.__hold = w => { what = w; window.__met = 0; gate = new Promise(r => { open = r; }); };
  window.__open = () => { what = null; open(); };
  const pass = async w => { if (what && w.endsWith(what)) { window.__met++; await gate; } };
  const real = window.fetch.bind(window);
  window.fetch = async (...a) => { const r = await real(...a); await pass(String(a[0])); return r; };
  const md = navigator.mediaDevices, cam = md.getUserMedia.bind(md);
  md.getUserMedia = async c => { const s = await cam(c); window.__cams.push(s); await pass("camera"); return s; };
})()"""
ON_RECORD = {"vp_drive_via_brain": "1", "vp_guide_onboarded": "1", "guidanceMode": "robot",
             "vp_record_walk": "1", "vp_drive_policy": "vision"}
WAITS_VIA_BRAIN = ["camera", "robot health", "first frame", "brain health"]


class Record:
    """The Record tab with Drive via brain on, against the live simulator and
    autopilot. The robot says it is a phone-camera one and takes its frames; a
    /mission/start is answered here, so no search runs unless a test asks."""

    def __init__(self, home, servers, start=True):
        self.robot, self.brain, _ = servers
        self.start, self.holder, self.posts = start, None, []
        self.page = home((self.robot, self.brain), seed=ON_RECORD, plant=self._plant)
        _connected_to(self.page, self.brain)
        expect(self.page.locator("#connection-status")).to_contain_text("Connected", timeout=10000)
        self.page.click("#tab-btn-record")

    def _plant(self, page):
        page.context.grant_permissions(["camera"])
        page.add_init_script(GATE)
        page.on("request", lambda r: r.method == "POST" and self.posts.append(r.url))
        self.serve(page, self.robot, self.robot, "robot")
        self.serve(page, self.brain, self.brain, "brain")

    def serve(self, page, url, real, which):
        """`url` answers as `real` does, but for what Drive via brain needs."""
        @quiet
        def answer(route):
            path, cors = route.request.url[len(url):], {"access-control-allow-origin": "*"}
            if path == "/teleop/frame":
                route.fulfill(json={"ok": True, "seq": 1}, headers=cors)
            elif path == "/mission/start" and self.start:
                route.fulfill(json={"started": True, "status": {"running": True}}, headers=cors)
            elif path == "/health":
                body = route.fetch(url=real + path).json()
                body.update({"mode": "teleop", "authority_holder": self.holder} if which == "robot"
                            else {"records_streams": True, "recording_allowed": True})
                route.fulfill(json=body, headers=cors)
            elif url == real:
                route.fallback()                   # to a route planted before (evaluations' oldpage.py)
            else:
                route.fulfill(response=route.fetch(url=real + path))
        page.route(url + "/**", answer)

    def other(self, which):
        url = f"http://127.0.0.1:{free_port()}"
        self.serve(self.page, url, self.robot if which == "robot" else self.brain, which)
        return url

    def tap(self, wait):
        """Start, tapped, and now in the wait."""
        what = {"camera": "camera", "robot health": self.robot + "/health", "first frame": "/teleop/frame",
                "brain health": self.brain + "/health"}[wait]
        self.page.evaluate("w => window.__hold(w)", what)
        self.page.click("#btn-guidance")
        # The page reads the robot's /health all the time; the start's own read
        # follows the camera's first picture.
        if wait == "robot health":
            self.page.wait_for_function("() => document.getElementById('guidance-video').videoWidth > 0", timeout=15000)
            self.page.wait_for_timeout(500)
        self.page.wait_for_function("() => window.__met > 0", timeout=10000)

    def go_on(self):
        self.page.evaluate("() => window.__open()")

    def starts(self):
        return [u for u in self.posts if u.endswith("/mission/start")]

    def put_back(self):
        """As Stop leaves it: no camera, no full screen, Start on the button."""
        expect(self.page.locator("#guide-fullscreen")).not_to_have_class(re.compile("active"))
        assert self.page.evaluate("() => window.__cams.flatMap(s => s.getTracks()).map(t => t.readyState)") == [
            "ended"] * self.page.evaluate("() => window.__cams.length")
        assert self.page.evaluate("() => document.getElementById('guidance-video').srcObject") is None
        expect(self.page.locator("#btn-guidance")).to_have_text("Start")
        frames = len([u for u in self.posts if u.endswith("/teleop/frame")])
        self.page.wait_for_timeout(1500)
        assert len([u for u in self.posts if u.endswith("/teleop/frame")]) == frames, "frames still go out"


@pytest.mark.parametrize("which", ["brain", "robot"])
@pytest.mark.parametrize("wait", WAITS_VIA_BRAIN)
def test_drive_via_brain_starts_no_other_address(home, servers, wait, which):
    """Tapped for the robot and the autopilot the page had then."""
    rec = Record(home, servers)
    url = rec.other(which)
    rec.tap(wait)
    _settings_connect(rec.page, which, url)
    rec.go_on()
    rec.page.wait_for_timeout(1000)
    assert rec.starts() == []
    _said_canceled(rec.page)
    rec.put_back()
    assert rec.starts() == []
    assert url + "/teleop/frame" not in rec.posts                           # nor shows it the camera
    assert [u for u in rec.posts if u.endswith("/mission/stop")] == []      # nor ends a search there


@pytest.mark.parametrize("which", ["brain", "robot"])
def test_only_a_reconnect_to_the_same_address_keeps_drive_via_brain(home, servers, which):
    rec = Record(home, servers)
    url, own = rec.other(which), rec.brain if which == "brain" else rec.robot
    rec.tap("first frame")
    _settings_connect(rec.page, which, own)
    rec.go_on()
    expect(rec.page.locator("#btn-guidance")).to_have_text("Stop", timeout=10000)
    assert rec.starts() == [rec.brain + "/mission/start"]
    rec.page.evaluate("() => document.getElementById('btn-guidance-close').click()")
    expect(rec.page.locator("#btn-guidance")).to_have_text("Start")
    del rec.posts[:]
    rec.tap("first frame")
    _settings_connect(rec.page, which, url)
    _settings_connect(rec.page, which, own)
    rec.go_on()
    _said_canceled(rec.page)
    rec.put_back()
    assert rec.starts() == []


@pytest.mark.parametrize("wait", WAITS_VIA_BRAIN)
def test_a_stop_cancels_drive_via_brains_waiting_start(home, servers, wait):
    """As it does Home's (3.132 F2). The STOP bar shows: a person holds the robot."""
    rec = Record(home, servers)
    rec.holder = "twin-dpad"
    expect(rec.page.locator("#btn-stop-bar")).to_be_visible(timeout=10000)
    rec.tap(wait)
    rec.page.click("#btn-stop-bar")
    rec.go_on()
    _said_canceled(rec.page)
    rec.put_back()
    assert rec.starts() == []
    assert rec.robot + "/stop" in rec.posts or rec.robot + "/action" in rec.posts, rec.posts


@pytest.mark.parametrize("frame_in", ["after the refusal", "before it"])
def test_drive_via_brains_refused_start_leaves_the_ending_it_met_said(home, servers, frame_in):
    rec = Record(home, servers, start=False)
    page, brain = rec.page, rec.brain
    page.click("#tab-btn-home")
    start_search(page, "unicorn")
    ended = {**_status(brain), "running": False, "outcome": "exhausted",
             "report": {"rooms_entered": ["the pantry"], "mapped_free_m2": 3}}
    frame = Held(page, rec.robot + "/frame")
    frame.wait()
    start = Held(page, brain + "/mission/start", ask=False)
    page.route(brain + "/mission/status", lambda route: route.fulfill(json=ended))
    expect(page.locator(START)).to_have_text("Start", timeout=5000)
    page.wait_for_timeout(2100)       # 3.399.AA: a tap within 2 s of the end is a Stop
    page.click("#tab-btn-record")
    page.click("#btn-guidance")
    start.wait()
    if frame_in == "before it":
        frame.release()
    start._end(lambda route: route.fulfill(status=409, json={"detail": "the robot is busy"}))
    expect(page.locator("#guide-start-error")).to_contain_text("the robot is busy", timeout=5000)
    if frame_in == "after the refusal":
        frame.release()
    expect(page.locator(".toast", has_text="Looked everywhere")).to_be_visible(timeout=2000)


BUSY = re.compile("is-busy")


@pytest.mark.parametrize("answer", ["taken", "failed"])
def test_a_start_never_answered_leaves_the_next_autopilots_button_working(home, servers, answer):
    robot, brain, _ = servers
    page = home((robot, brain))
    _connected_to(page, brain)
    url = _another(page, brain)
    old = Held(page, brain + "/mission/start", ask=False)
    new = Held(page, url + "/mission/start", ask=False)
    page.fill("#brain-target", "unicorn")
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    page.click(START)
    old.wait()
    _settings_connect(page, "brain", url)
    _connected_to(page, url)
    page.click("#tab-btn-home")
    page.click(START, timeout=1000)
    new.wait()                                     # that tap's own Start is out
    if answer == "taken":
        old._end(lambda route: route.fulfill(json={"started": True}))
        expect(page.locator(".toast", has_text="connected to before")).to_be_visible(timeout=2000)
    else:
        old.drop()
        expect(page.locator(".toast", has_text="didn't answer")).to_be_visible(timeout=2000)
    expect(page.locator(START)).to_have_class(BUSY)
    expect(page.locator(START)).to_contain_text("Starting")
    new._end(lambda route: route.fulfill(status=409, json={"detail": "the robot is busy"}))
    expect(page.locator(START)).not_to_have_class(BUSY)
    expect(page.locator(START)).to_have_text("Start")


@pytest.mark.parametrize("answer", ["taken", "failed"])
def test_a_stop_never_answered_leaves_the_next_autopilots_button_working(home, servers, answer):
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    url = _another(page, brain, target_object="teapot")
    old = Held(page, brain + "/mission/stop", ask=False)
    new = Held(page, url + "/mission/stop", ask=False)
    page.click(START)                              # Stop
    old.wait()
    _settings_connect(page, "brain", url)
    _connected_to(page, url)
    page.click("#tab-btn-home")
    card_says(page, "teapot", timeout=5000)
    expect(page.locator(START)).to_have_text("Stop", timeout=1000)
    page.click(START, timeout=1000)
    new.wait()                                     # that tap's own Stop is out
    if answer == "taken":
        old._end(lambda route: route.fulfill(json={"stopped": True}))
        expect(page.locator(".toast", has_text="topped")).to_be_visible(timeout=2000)      # read by the page
    else:
        old.drop()
        expect(page.locator(".toast", has_text="Couldn't stop")).to_be_visible(timeout=2000)
    expect(page.locator(START)).to_have_class(BUSY)
    expect(page.locator(START)).to_contain_text("Stopping")
    assert "teapot" in card(page), card(page)
    new.drop()
    expect(page.locator(START)).to_have_text("Stop", timeout=5000)


def test_a_canceled_start_frees_no_later_ones_button(home, servers):
    """Two Starts overlap: the first waits for the policy question, the page
    turns to another autopilot, and Enter starts there. The first one's cancel
    must leave the second's button busy, or a tap would post it twice."""
    page, brain, waits = _start_page(home, servers, "policy")
    url = _another(page, brain)
    new = Held(page, url + "/mission/start", ask=False)
    waits.tap()
    _settings_connect(page, "brain", url)
    _connected_to(page, url)
    page.click("#tab-btn-home")
    page.locator(START).press("Enter")
    waits.policy.wait(n=2)                         # both ask now, and the first is answered first
    waits.end()
    new.wait()
    _said_canceled(page)
    expect(page.locator(START)).to_have_class(BUSY)
    new.drop()


def test_a_start_a_silent_robot_holds_up_takes_no_tap_of_the_next_autopilots(home, servers):
    """The first Start waits for the robot's /health, which does not come. On
    the next autopilot the button's tap is a Start, not that one's cancel."""
    robot, brain, _ = servers
    page = home((robot, brain), plant=lambda p: p.add_init_script(GATE))
    _connected_to(page, brain)
    url = _another(page, brain)
    new = Held(page, url + "/mission/start", ask=False)
    page.fill("#brain-target", "unicorn")
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    page.evaluate("w => window.__hold(w)", robot + "/health")
    page.click(START)
    _settings_connect(page, "brain", url)
    _connected_to(page, url)
    page.click("#tab-btn-home")
    page.click(START, timeout=1000)
    page.evaluate("() => window.__open()")
    new.wait()
    new.drop()


def test_a_late_stop_answer_after_away_and_back_leaves_the_button_true(home, servers):
    """P's review: the button said Stop, and its tap would have started a search."""
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    url = _another(page, brain, running=False)
    old = Held(page, brain + "/mission/stop", ask=False)
    robots = Held(page, robot + "/stop", ask=False)      # 3.399.R: it would end the search too
    page.click(START)                              # Stop
    old.wait()
    _settings_connect(page, "brain", url)
    _connected_to(page, url)
    _settings_connect(page, "brain", brain)
    _connected_to(page, brain)
    page.click("#tab-btn-home")
    expect(page.locator(START)).to_have_text("Stop", timeout=5000)
    status = Held(page, brain + "/mission/status", ask=False)     # no later status puts it right
    status.wait()
    posts = []
    page.on("request", lambda r: r.method == "POST" and posts.append(r.url))
    old._end(lambda route: route.fulfill(json={"stopped": True}))
    expect(page.locator(".toast", has_text="topped")).to_be_visible(timeout=2000)          # read by the page
    expect(page.locator(START)).to_have_text("Stop")
    page.click(START, timeout=1000)
    page.wait_for_timeout(1000)
    assert brain + "/mission/stop" in posts and brain + "/mission/start" not in posts, posts
    status.drop()
    robots.drop()


def test_a_start_taken_after_away_and_back_is_said_and_watched(home, servers):
    """P's review: until the next status the button said Start, and its tap
    would have stopped the search."""
    robot, brain, _ = servers
    page = home((robot, brain))
    _connected_to(page, brain)
    url = _another(page, brain)
    old = Held(page, brain + "/mission/start", ask=False)
    page.fill("#brain-target", "unicorn")
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    page.click(START)
    old.wait()
    for turn in (url, brain):
        _settings_connect(page, "brain", turn)
        _connected_to(page, turn)
    page.click("#tab-btn-home")
    expect(page.locator(START)).to_have_text("Start")
    status = Held(page, brain + "/mission/status")               # before it runs: a ping would tell
    httpx.post(brain + "/mission/start", headers=HDR, timeout=10,
               json={"target_object": "unicorn", "policy": "frontier"}).raise_for_status()
    posts = []
    page.on("request", lambda r: r.method == "POST" and posts.append(r.url))
    old._end(lambda route: route.fulfill(json={"started": True}))
    expect(page.locator(".toast", has_text="earch started")).to_be_visible(timeout=2000)
    status.wait()
    expect(page.locator(START)).to_have_text("Start")
    page.click(START, timeout=1000)
    page.wait_for_timeout(500)
    assert brain + "/mission/stop" not in posts, posts
    status.release()
    card_says(page, "unicorn", timeout=3000)
    expect(page.locator(START)).to_have_text("Stop", timeout=3000)


def test_a_start_taken_after_away_and_back_leaves_no_idle_poll(home, servers):
    """P's review: that search may be over before its answer comes."""
    robot, brain, _ = servers
    page = home((robot, brain))
    _connected_to(page, brain)
    url = _another(page, brain)
    old = Held(page, brain + "/mission/start", ask=False)
    page.fill("#brain-target", "unicorn")
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    page.click(START)
    old.wait()
    for turn in (url, brain):
        _settings_connect(page, "brain", turn)
        _connected_to(page, turn)
    old._end(lambda route: route.fulfill(json={"started": True}))
    page.wait_for_timeout(2000)
    asked = []
    page.on("request", lambda r: r.url == brain + "/mission/status" and asked.append(1))
    page.wait_for_timeout(4000)
    assert len(asked) <= 1, f"an idle poll goes on: {len(asked)} in 4 s"     # one ping in 5 s


def test_a_new_search_lost_at_once_names_its_own_target(home, servers):
    """Review fix 3: the last search's words are not the next one's."""
    robot, brain, ends = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    card_says(page, "Searching for the unicorn", timeout=10000)
    page.click(START)                              # Stop
    expect(page.locator(START)).to_have_text("Start", timeout=15000)
    page.route(brain + "/mission/status", lambda route: route.abort())
    start_search(page, "teapot")
    text = card_says(page, "Lost contact with the autopilot", timeout=20000)
    assert "teapot" in text and "unicorn" not in text, text


def test_a_camera_refusal_clears_on_the_cameras_next_turn(home, servers):
    """Review fix 4: a parked robot's odometry never says the camera moved."""
    robot, brain, _ = servers
    page = drive_page(home, (robot, brain))
    page.route(robot + "/action", lambda route: route.fulfill(json={
        "executed": False, "reason": "no_feedback", "detail": "cannot pan: no servo answer"}), times=1)
    press(page, "#btn-look-left")
    expect(page.locator(NOTE)).to_contain_text("Can't turn the camera", timeout=5000)
    press(page, "#btn-look-center")
    expect(page.locator(NOTE)).to_be_hidden(timeout=5000)


def test_a_reconnect_starts_the_veto_count_afresh(home, servers):
    """Review fix 5: a robot connect (a switch, or this one again) starts the
    veto count afresh: a count first read after it is no rise, so a stuck
    report names no refusal from before."""
    robot, brain, _ = servers
    later = {}

    @quiet
    def counts(route):
        r = route.fetch()
        body = r.json()
        if later.get("on"):
            body["refusal_counts"] = {**(body.get("refusal_counts") or {}), "safety_distance": 7}
            body["last_refusal"] = {"reason": "safety_distance", "driver": "brain", "seconds_ago": 600.0,
                                    "detail": "Blocked FORWARD: distance=10.0cm < min=19.5cm (floor_band)"}
        route.fulfill(response=r, json=body)
    page = home((robot, brain))
    page.route(robot + "/health", counts)
    start_search(page, "unicorn")
    _hold_odometry(page, robot)
    page.wait_for_timeout(2000)                    # a count of 0 read
    page.unroute(robot + "/health")

    @quiet
    def after_reconnect(route):
        later["on"] = True
        counts(route)
    # The connect's own /health is the first the page reads afterwards.
    page.route(robot + "/health", after_reconnect)
    page.evaluate("() => document.getElementById('btn-connect').click()")
    text = card_says(page, STUCK, timeout=40000)
    assert "too close" not in text and "in front" not in text, text


# ---------- 3.399.J: the stuck card clears when the odometry read lands ----------

WATCH_STUCK = """() => {
  const c = document.getElementById('mission-card');
  const rx = /hasn.t moved for \\d+ s/;
  window.__said = rx.test(c.innerText);
  window.__cleared = null;
  new MutationObserver(() => {
    const now = rx.test(c.innerText);
    if (window.__said && !now) window.__cleared = Date.now();
    window.__said = now;
  }).observe(c, { childList: true, characterData: true, subtree: true });
}"""


def _stepped_odometry(page, robot, body):
    """The page's odometry, held at `body`. `s["arm"]`: half a metre is added
    from just after the next answer on, and `s["moved_at"]` is when (epoch ms).
    `s["t"]` keeps when each read came and `s["most_out"]` how many were ever
    out at once; `s["status"]` other than 200 fails the reads."""
    s = {"arm": False, "moved_at": None, "t": [], "status": 200}

    @quiet
    def stepped(route):
        s["t"].append(time.monotonic())
        if s["status"] != 200:
            return route.fulfill(status=s["status"], json={"detail": "no"})
        extra = 0.5 if s["moved_at"] else 0
        route.fulfill(json={**body, "distance_m": (body.get("distance_m") or 0) + extra})
        if s["arm"] and not s["moved_at"]:
            s["moved_at"] = time.time() * 1000
    page.route(robot + "/odometry", stepped)
    return s


def _reads_in(page, s, for_ms):
    """The page's odometry reads a second over the next `for_ms`."""
    n = len(s["t"])
    page.wait_for_timeout(for_ms)
    return (len(s["t"]) - n) / (for_ms / 1000)


def test_the_stuck_card_clears_within_1_s_of_a_move(home, servers):
    """Criterion 3's other half. Each page's odometry moves just after a read
    has landed, the longest it can go unseen, on four pages at once: the page
    before 3.399.J took 0.7 s to read it, and up to 0.7 s more to redraw."""
    robot, brain, _ = servers
    body = httpx.get(robot + "/odometry", headers=HDR, timeout=5).json()
    first = home((robot, brain))
    start_search(first, "unicorn")
    pages = [first] + [home((robot, brain)) for _ in range(3)]
    steps = [_stepped_odometry(p, robot, body) for p in pages]
    for p in pages:
        card_says(p, STUCK, timeout=40000)
        p.evaluate(WATCH_STUCK)
    for s in steps:
        s["arm"] = True
    took = []
    for p, s in zip(pages, steps):
        p.wait_for_function("() => window.__cleared", timeout=10000)
        took.append(round(p.evaluate("() => window.__cleared") - s["moved_at"]))
    assert max(took) <= 1000, took
    for p in pages:
        assert "Searching for the unicorn" in card(p), card(p)


def test_the_stuck_cards_odometry_reads_are_bounded(home, servers):
    """Quicker only while Home's card says stuck: one read out at a time,
    slower while the autopilot cools down and after 5 s of it, and back to the frame's own reads
    (about 1.4 a second) on another tab, on a hidden page, when reads fail,
    when the robot moves and when the search ends."""
    robot, brain, _ = servers
    body = httpx.get(robot + "/odometry", headers=HDR, timeout=5).json()
    page = home((robot, brain))
    start_search(page, "unicorn")
    cooling = home((robot, brain))
    _excuse(cooling, brain, {"cooling_down_s": 25.0, "stuck_episodes": 1})
    steps, cool = _stepped_odometry(page, robot, body), _stepped_odometry(cooling, robot, body)
    page.evaluate("""() => {           // how many odometry reads are out at once
      const real = window.fetch; window.__out = 0; window.__most = 0;
      window.fetch = function (url) {
        if (!String(url).endsWith('/odometry')) return real.apply(this, arguments);
        window.__most = Math.max(window.__most, ++window.__out);
        return real.apply(this, arguments).finally(() => { window.__out--; });
      };
    }""")
    page.wait_for_timeout(3000)
    before = _reads_in(page, steps, 4000)
    assert before <= 2.5, before             # not stuck yet: the frame's own reads
    card_says(page, STUCK, timeout=30000)
    card_says(cooling, STUCK, timeout=30000)
    fast, cooled = _reads_in(page, steps, 3000), _reads_in(cooling, cool, 4000)
    assert fast >= 6, fast
    assert 2.5 < cooled <= 6, cooled
    assert page.evaluate("() => window.__most") == 1
    page.wait_for_timeout(1000)
    slow = _reads_in(page, steps, 3000)
    assert 2.5 < slow <= 6, slow             # still stuck: quick for 5 s, no longer

    def back_to_the_frames_own(why):
        page.wait_for_timeout(300)
        rate = _reads_in(page, steps, 3000)
        assert rate <= 2.5, (why, rate)
    page.click("#tab-btn-drive")
    back_to_the_frames_own("another tab")
    page.click("#tab-btn-home")
    page.wait_for_timeout(1500)
    assert _reads_in(page, steps, 2000) >= 6                  # the card is seen again
    hide = """(on) => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => on });
                        document.dispatchEvent(new Event('visibilitychange')); }"""
    page.evaluate(hide, True)
    back_to_the_frames_own("a hidden page")
    page.evaluate(hide, False)
    page.wait_for_timeout(1500)
    assert _reads_in(page, steps, 1000) >= 6
    steps["status"] = 500
    page.wait_for_timeout(200)
    assert re.search(STUCK, card(page)), card(page)
    n = len(steps["t"])
    page.wait_for_timeout(1500)
    assert (len(steps["t"]) - n) / 1.5 <= 2.7, "failed reads"
    steps["status"] = 200
    card_says(page, STUCK, timeout=5000)
    steps["arm"] = True
    card_says(page, "Searching for the unicorn", timeout=5000)
    back_to_the_frames_own("the robot moved")
    # The other page is still stuck; the search ends under it.
    assert re.search(STUCK, card(cooling)), card(cooling)
    httpx.post(brain + "/mission/stop", headers=HDR, timeout=10)
    page.wait_for_timeout(2500)
    ended = _reads_in(cooling, cool, 3000)
    assert ended <= 2.5, ended


@pytest.mark.parametrize("run,false,least_chances", [
    ("dev-1", 0, 0), ("after-1", 0, 0),             # the criterion's run: no regression, no proof
    ("dev-insist", 11, 7), ("after-insist", 0, 6),  # with C's stand-stills back
    ("after2-1", 0, 0), ("after2-insist", 0, 6),    # again, on the page as it landed
])
def test_the_recorded_searches_have_no_false_stuck_report(run, false, least_chances):
    """3.399.J's numbers: C's `false_reports.py`, its 10 starts, on `dev`'s
    page and on J's. A chance is a stuck card that was up when the robot moved
    again; the after run needed at least 6, set before it ran."""
    here = pathlib.Path(__file__).parents[1] / "evaluations/twin-ux-3399/J"
    rows = [json.loads(x) for x in (here / f"false_reports-{run}.jsonl").read_text().splitlines()]
    searches, total = rows[:-1], rows[-1]
    timing = [json.loads(x) for x in (here / f"timing-{run}.jsonl").read_text().splitlines()]
    assert len(searches) == len(timing) == total["searches"] == 10
    assert sum(len(s["false"]) for s in searches) == total["false_reports"] == false
    assert sum(len(t["clear_ms"]) for t in timing) >= least_chances
    assert all(t["loop_s"]["p50"] < 0.3 and t["card_s"]["p50"] < 0.6 for t in timing)   # its sampling held


def test_no_quick_reads_for_a_card_not_seen_nor_a_silent_autopilot(home, servers):
    """3.399.J's Thermos pass. Engineer mode has no such card. And while the
    autopilot's status hangs the words go after 3 s, as before J: the quick
    reads must not keep them up over an old status."""
    robot, brain, _ = servers
    body = httpx.get(robot + "/odometry", headers=HDR, timeout=5).json()
    page = home((robot, brain))
    start_search(page, "unicorn")
    engineer = home((robot, brain), engineer=True)
    steps, eng = _stepped_odometry(page, robot, body), _stepped_odometry(engineer, robot, body)
    engineer.wait_for_timeout(2000)
    card_says(page, STUCK, timeout=40000)
    page.wait_for_timeout(1500)
    rate = _reads_in(engineer, eng, 3000)
    assert 0 < rate <= 2.5, rate
    held = []
    page.route(brain + "/mission/status", lambda route: held.append(route))   # never answered
    card_says(page, "Searching for the unicorn", timeout=5000)
    assert held and _reads_in(page, steps, 2000) <= 0.5
    for route in held:
        with contextlib.suppress(sync_api.Error):
            route.abort()


def test_a_short_gap_in_the_odometry_leaves_the_words_up(home, servers):
    """3.399.J's review: the real board's odometry reads unusable while its
    frames pause. The robot has not moved, so stuck stays said. With no usable
    reading for more than 3 s, whatever the reads answered, the words go and
    an unusable one does not bring them back."""
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    body, gap = httpx.get(robot + "/odometry", headers=HDR, timeout=5).json(), {"until": 0, "met": 0}

    @quiet
    def gaps(route):
        if gap.get("failing"):
            return route.fulfill(status=500, json={"detail": "no"})
        out = time.monotonic() < gap["until"]
        gap["met"] += out
        route.fulfill(json={"usable": False, "distance_m": None, "heading_deg": None} if out else body)
    page.route(robot + "/odometry", gaps)
    card_says(page, STUCK, timeout=40000)
    page.evaluate(WATCH_STUCK)
    gap["until"] = time.monotonic() + 1.0          # longer than a frame's wait
    page.wait_for_timeout(3000)
    assert gap["met"] and re.search(STUCK, card(page)), (gap, card(page))
    assert page.evaluate("() => window.__cleared") is None
    gap["failing"] = True                          # the autopilot's status still comes
    card_says(page, "Searching for the unicorn", timeout=6000)
    page.wait_for_timeout(1000)
    gap.update(until=time.monotonic() + 30, failing=False)
    end = time.monotonic() + 3
    while time.monotonic() < end:
        assert not re.search(STUCK, card(page)), card(page)
        page.wait_for_timeout(100)


def test_a_new_search_in_an_odometry_gap_is_not_said_stuck(home, servers):
    """3.399.J's review: the gap keeps one search's stand-still, not the next's."""
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    body, now = httpx.get(robot + "/odometry", headers=HDR, timeout=5).json(), {}
    page.route(robot + "/odometry", quiet(lambda route: route.fulfill(
        json={"usable": False, "distance_m": None, "heading_deg": None} if now else body)))
    card_says(page, STUCK, timeout=40000)
    now["gap"] = True
    _excuse(page, brain, {"mission_id": "another-search"})
    card_says(page, "Searching for the unicorn", timeout=2000)       # a gap alone would keep them 3 s


def test_a_slow_robot_is_not_read_without_a_pause(home, servers):
    """3.399.J's review: each odometry answer takes 0.4 s, longer than a
    cooldown's wait. The frame's own reads land in the middle of the stuck
    card's, and must not chain them back to back."""
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    _hold_odometry(page, robot)
    _excuse(page, brain, {"cooling_down_s": 25.0, "stuck_episodes": 1})
    page.evaluate("""() => {
      const real = window.fetch; window.__busy = 0;
      window.fetch = async function (url) {
        if (!String(url).endsWith('/odometry')) return real.apply(this, arguments);
        const t = performance.now();
        const r = await real.apply(this, arguments);
        await new Promise((ok) => setTimeout(ok, 400));
        window.__busy += performance.now() - t;
        return r;
      };
    }""")
    card_says(page, STUCK, timeout=40000)
    busy = page.evaluate("() => window.__busy")
    page.wait_for_timeout(8000)
    share = (page.evaluate("() => window.__busy") - busy) / 8000
    assert share <= 0.85, share


@pytest.mark.xfail(strict=True, reason="3.399.C review item 7, a known gap for 3.399.W: a back-off "
                   "of 2 cm or more between refused moves restarts the 20 s, so stuck is never said")
def test_a_robot_that_backs_off_between_refusals_is_said_stuck(home, servers):
    robot, brain, _ = servers
    page = home((robot, brain))
    start_search(page, "unicorn")
    t0, first = time.monotonic(), {}

    @quiet
    def backing(route):
        if not first:
            first["body"] = route.fetch().json()
        body = dict(first["body"])
        body["distance_m"] = (body.get("distance_m") or 0) + 0.03 * int((time.monotonic() - t0) // 8)
        route.fulfill(json=body)
    page.route(robot + "/odometry", backing)
    card_says(page, STUCK, timeout=30000)
