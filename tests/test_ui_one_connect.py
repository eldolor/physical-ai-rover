# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.398: one address, one access code, one Connect
(docs/plans/ros-alignment/3.398-one-connect.md, criteria 1-10).

Against a live robot server and brain that need a code; the autopilot's
guessed `:8001` is routed to the test's own brain port. The page is opened
on `localhost` and the robot is 127.0.0.1, so it is one the robot did not
serve, unless a test says otherwise. Each was seen to fail with its bug put
back (the section file's table).
"""

import contextlib
import os
from urllib.parse import urlsplit

import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402

from tests.conftest import REPO_ROOT, TAP_MIN_PX  # noqa: E402
from tests.test_ui import (MODELS_REPLY, PHONE, TIERED_BRAIN_HEALTH, _json, browser,  # noqa: F401,E402
                           free_port, tiered_status)
from tests.test_ui_operator_words import jargon_hits  # noqa: E402
from tests.test_ui_stage3b import _live  # noqa: E402

CODE = "dummy-code-1234"
OTHER = "dummy-other-5678"
OK = "() => document.getElementById('%s').classList.contains('is-ok')"
expect = sync_api.expect


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    """A robot server and a brain that need CODE. No paid service."""
    cwd = tmp_path_factory.mktemp("one-connect")
    rp, bp = free_port(), free_port()
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT), "APP_SHARED_SECRET": CODE,
           "ROBOT_URL": f"http://127.0.0.1:{rp}", "VISION_URL": "http://127.0.0.1:9",
           "VISION_SHARED_SECRET": "", "INTERVENTION_DIR": str(cwd / "interventions")}
    with _live("robot.server:app", rp, env, cwd) as robot:
        with _live("control.brain_server:app", bp, env, cwd) as brain:
            yield robot, brain


class Phone:
    """One phone: its storage survives a reload, and every request that
    carries a code is written down as (host, path, code)."""

    def __init__(self, browser, stack, seed=None, page_host="localhost", brain_up=True):
        self.robot, self.brain = stack
        self.port = urlsplit(self.robot).port
        self.origin = f"http://{page_host}:{self.port}"
        self.guess = "http://127.0.0.1:8001"
        self.brain_up = brain_up
        self.ctx = browser.new_context(viewport=PHONE, legacy_tab=None, first_run=True)
        # Seeded once, on an empty phone: a reload must find what the page saved.
        self.ctx.add_init_script(
            "(() => { if (localStorage.length) return; const s = %s;"
            " for (const k in s) localStorage.setItem(k, s[k]); })()" % _json(seed or {}))
        self.page = self.ctx.new_page()
        self.errors, self.sent = [], []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("request", self._note)
        self.page.route("http://127.0.0.1:8001/**", self._to_brain)

    def _note(self, request):
        code = request.headers.get("x-app-secret")
        if code:
            u = urlsplit(request.url)
            self.sent.append((u.netloc, u.path, code))

    def _to_brain(self, route):
        if not self.brain_up:
            route.abort()
            return
        with contextlib.suppress(sync_api.Error):
            route.fulfill(response=route.fetch(url=route.request.url.replace(self.guess, self.brain)))

    def open(self, path="/"):
        self.page.goto(self.origin + path, wait_until="load")
        self.page.wait_for_function("() => !!document.body.dataset.tab")
        return self.page

    def settings(self, code=CODE, tap=True):
        self.page.click("#btn-settings")
        self.page.fill("#cfg-server-url", self.robot)
        self.page.fill("#cfg-server-secret", code)
        if tap:
            self.page.click("#btn-connect")

    def green(self, which="connection-status", timeout=15000):
        self.page.wait_for_function(OK % which, timeout=timeout)

    def saved(self, key):
        return self.page.evaluate("(k) => localStorage.getItem(k)", key)

    def close(self):
        assert not self.errors, self.errors
        self.page.unroute_all(behavior="ignoreErrors")
        self.ctx.close()


@pytest.fixture
def phone(browser, stack):  # noqa: F811
    made = []

    def make(**kw):
        made.append(Phone(browser, stack, **kw))
        return made[-1]
    yield make
    for p in made:
        p.close()


SAVED = {"vp_active_tab": "settings"}


def saved_robot(stack, **more):
    return {**SAVED, "vp_server_url": stack[0], "vp_cfg_server_secret": CODE, **more}


# ---------- 1-3: one tap ----------

def test_one_tap_connects_the_robot_and_the_autopilot(phone):
    p = phone(seed=SAVED)
    page = p.open()
    p.settings()
    p.green("connection-status")
    p.green("brain-connection-status")
    assert not page.locator("#cfg-brain-url").is_visible()       # Advanced was never opened
    expect(page.locator(".toast").last).to_contain_text("robot and its autopilot")
    panel = page.locator("#tab-settings .panel").first.inner_text()
    assert jargon_hits(panel) == [], jargon_hits(panel)


def test_a_wrong_code_is_said_on_both_lines(phone):
    """The brain's /health is open: it read Connected with a wrong code."""
    p = phone(seed=SAVED)
    page = p.open()
    p.settings(code="dummy-wrong")
    for line in ("#connection-status", "#brain-connection-status"):
        expect(page.locator(line + " .conn-status-label")).to_have_text("Wrong access code", timeout=15000)
    page.wait_for_timeout(5600)                   # a liveness period: it does not keep trying
    asks = [s for s in p.sent if s[1] == "/mission/status"]
    assert len(asks) == 1, asks
    # Put right, one tap connects both.
    p.settings()
    p.green("connection-status")
    p.green("brain-connection-status")


def test_an_autopilot_that_is_down_leaves_the_robot_connected(phone):
    p = phone(seed=SAVED, brain_up=False)
    page = p.open()
    p.settings()
    p.green("connection-status")
    expect(page.locator("#brain-connection-status .conn-status-label")).to_have_text("Not connected")
    expect(page.locator(".toast").last).to_contain_text("The autopilot didn't answer")
    page.click('.tab-btn[data-tab="drive"]')
    expect(page.locator("#btn-forward")).to_be_enabled()
    # 6: it is found without a tap, here and after a reload.
    p.brain_up = True
    page.reload(wait_until="load")
    p.green("connection-status")
    p.green("brain-connection-status")


def test_an_autopilot_that_never_answers_does_not_hold_the_tap(phone):
    p = phone()
    p.page.route("http://127.0.0.1:8001/**", lambda route: None)        # held for good
    page = p.open()
    page.fill("#wiz-robot-url", p.robot)
    page.fill("#wiz-robot-secret", CODE)
    page.click("#btn-wiz-connect")
    expect(page.locator("#first-run")).to_be_hidden(timeout=12000)


# ---------- 4-5: the person's own autopilot, and where a code may go ----------

def _custom_brain(p, base, need):
    """An autopilot at `base` that wants the code `need`."""
    def answer(route):
        path = urlsplit(route.request.url).path
        ok = path.endswith("/health") or route.request.headers.get("x-app-secret") == need
        body = TIERED_BRAIN_HEALTH if path.endswith("/health") else tiered_status(running=False)
        route.fulfill(status=200 if ok else 401, content_type="application/json",
                      headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*"},
                      body=_json(body if ok else {"detail": "Missing or invalid x-app-secret header."}))
    p.page.route(base + "/**", answer)


@pytest.mark.parametrize("how", ["saved", "setup link"])
def test_a_custom_autopilot_is_used_and_kept(phone, stack, how):
    custom = "http://autopilot.test:9001"
    if how == "saved":
        p = phone(seed=saved_robot(stack, vp_brain_url=custom, vp_cfg_brain_secret=OTHER))
        path = "/"
    else:
        p = phone(seed=SAVED)
        path = (f"/?serverUrl={stack[0]}&robotSecret={CODE}&brainUrl={custom}&brainSecret={OTHER}")
    _custom_brain(p, custom, OTHER)
    page = p.open(path)
    p.green("brain-connection-status")
    p.settings()
    p.green("connection-status")
    page.wait_for_timeout(300)
    p.green("brain-connection-status")
    assert (p.saved("vp_brain_url"), p.saved("vp_cfg_brain_secret")) == (custom, OTHER)
    assert page.input_value("#cfg-brain-url") == custom
    hosts = {(h, c) for h, _, c in p.sent}
    assert ("autopilot.test:9001", CODE) not in hosts and ("127.0.0.1:8001", CODE) not in hosts, hosts


def test_a_custom_code_at_the_guessed_address_is_kept(phone, stack):
    p = phone(seed=saved_robot(stack, vp_brain_url="http://127.0.0.1:8001", vp_cfg_brain_secret=OTHER))
    _custom_brain(p, "http://127.0.0.1:8001", OTHER)
    p.open()
    p.settings()
    p.green("connection-status")
    p.green("brain-connection-status")
    assert p.saved("vp_cfg_brain_secret") == OTHER


def test_the_robots_code_is_never_sent_to_an_autopilot_elsewhere(phone, stack):
    """One tap first shares the code with the robot's own autopilot; an
    address typed for another host must not inherit that copy."""
    p = phone(seed=SAVED)
    page = p.open()
    _custom_brain(p, "http://elsewhere.test", OTHER)
    p.settings()
    p.green("brain-connection-status")
    page.click("#connection-advanced > summary")
    page.fill("#cfg-brain-url", "http://elsewhere.test")
    page.click("#btn-brain-connect")
    expect(page.locator("#brain-connection-status .conn-status-label")).to_have_text(
        "Needs its access code", timeout=10000)
    page.click("#btn-connect")
    page.wait_for_timeout(1500)
    assert not [s for s in p.sent if s[0] == "elsewhere.test"], p.sent
    page.fill("#cfg-brain-secret", OTHER)              # its own, typed for it
    page.click("#btn-brain-connect")
    p.green("brain-connection-status")


@pytest.mark.parametrize("how", ["typed", "setup link"])
def test_a_new_robot_address_does_not_take_the_old_ones_code(phone, stack, how):
    p = phone(seed=saved_robot(stack))
    p.page.route("http://new-robot.test:8000/**", lambda route: route.abort())
    p.page.route("http://new-robot.test:8001/**", lambda route: route.abort())
    if how == "typed":
        page = p.open()
        p.green("connection-status")
        page.fill("#cfg-server-url", "http://new-robot.test:8000")
        page.click("#btn-connect")
        expect(page.locator(".toast").filter(has_text="New address for the robot")).to_be_visible()
    else:
        page = p.open("/?serverUrl=http://new-robot.test:8000")
    page.wait_for_timeout(1500)
    assert not [s for s in p.sent if s[0].startswith("new-robot.test")], p.sent
    assert page.input_value("#cfg-server-secret") == ""
    # One typed for the new address goes to it, and to its own autopilot only.
    page.fill("#cfg-server-secret", OTHER)
    page.click("#btn-connect")
    page.wait_for_timeout(1000)
    new = {s[0] for s in p.sent if s[2] == OTHER}
    assert new <= {"new-robot.test:8000", "new-robot.test:8001"} and new, new


def test_a_code_typed_before_its_address_is_kept(phone):
    p = phone(seed=SAVED)
    page = p.open()
    page.fill("#cfg-server-secret", CODE)
    page.fill("#cfg-server-url", p.robot)
    page.click("#btn-connect")
    p.green("connection-status")


def test_the_notice_never_moves_connect_from_under_the_tap(phone):
    """The address field's own notice appears as the tap takes the focus: above
    the button, it moved Connect away between the press and the release."""
    p = phone(seed=SAVED, page_host="vision-picar.test")
    page = p.open()
    page.fill("#cfg-server-url", "http://elsewhere.test:8000")
    before = page.locator("#btn-connect").bounding_box()
    page.dispatch_event("#cfg-server-url", "change")
    expect(page.locator("#cfg-server-url-mismatch")).to_be_visible()
    assert abs(page.locator("#btn-connect").bounding_box()["y"] - before["y"]) < 2


def test_an_address_with_no_http_is_the_robots_not_this_pages(phone):
    """fetch() reads "192.168.1.20:8000" as a path on the page's own server,
    which would have been sent the code."""
    p = phone(seed=SAVED)
    page = p.open()
    page.fill("#cfg-server-url", p.robot.replace("http://", ""))
    page.fill("#cfg-server-secret", CODE)
    page.click("#btn-connect")
    p.green("connection-status")
    assert page.input_value("#cfg-server-url") == p.robot
    assert not [s for s in p.sent if s[0].startswith("localhost")], p.sent


@pytest.mark.parametrize("typed, scheme", [
    ("robot.example.com:8000", "https"), ("robot.example.com", "https"), ("8.8.8.8:8000", "https"),
    ("172.32.0.1:8000", "https"), ("10.0.0.1.example.com:8000", "https"), ("134744072:8000", "https"),
    ("127.0.0.1:8000", "http"), ("[::1]:8000", "http"), ("localhost:8000", "http"), ("10.1.2.3:8000", "http"),
    ("192.168.1.20:8000", "http"), ("172.31.0.9", "http"), ("robot.local:8000", "http"), ("robot:8000", "http"),
])
def test_only_a_nearby_address_is_http(phone, typed, scheme):
    """With no scheme typed, a name on the internet would have been sent the
    code in the clear."""
    p = phone(seed=SAVED)
    page = p.open()
    page.route(lambda u: "localhost" not in u and "127.0.0.1" not in u, lambda r: r.abort())
    page.fill("#cfg-server-url", typed)
    page.click("#btn-connect")
    assert page.input_value("#cfg-server-url") == scheme + "://" + typed


# ---------- 6: a reload ----------

def test_a_reload_reconnects_both(phone):
    p = phone(seed=SAVED)
    page = p.open()
    p.settings()
    p.green("brain-connection-status")
    page.reload(wait_until="load")
    p.green("connection-status")
    p.green("brain-connection-status")


# ---------- 7: the first-run card ----------

@pytest.mark.parametrize("brain_up", [True, False])
def test_the_first_run_card_is_one_tap_and_closes_by_itself(phone, brain_up):
    p = phone(brain_up=brain_up)
    page = p.open()
    expect(page.locator("#first-run")).to_be_visible()
    page.evaluate("() => { window.notReloaded = true; }")
    page.fill("#wiz-robot-url", p.robot)
    page.fill("#wiz-robot-secret", CODE)
    page.click("#btn-wiz-connect")
    expect(page.locator("#first-run")).to_be_hidden(timeout=15000)
    expect(page.locator("#btn-brain-mission")).to_be_visible()
    if brain_up:
        expect(page.locator("#btn-brain-mission")).to_be_enabled()
    else:
        expect(page.locator(".toast").last).to_contain_text("The autopilot didn't answer")
        expect(page.locator("#brain-connect-hint")).to_contain_text("Autopilot unreachable")
    assert page.evaluate("() => window.notReloaded") is True
    assert (p.saved("vp_server_url"), p.saved("vp_cfg_server_secret")) == (p.robot, CODE)


def test_the_first_run_card_says_a_wrong_code_and_stays(phone):
    p = phone()
    page = p.open()
    page.fill("#wiz-robot-url", p.robot)
    page.fill("#wiz-robot-secret", "dummy-wrong")
    page.click("#btn-wiz-connect")
    expect(page.locator("#wiz-robot-status")).to_contain_text("didn't accept that access code", timeout=15000)
    expect(page.locator("#first-run")).to_be_visible()
    page.fill("#wiz-robot-secret", CODE)
    page.click("#btn-wiz-connect")
    expect(page.locator("#first-run")).to_be_hidden(timeout=15000)


# ---------- 8: the vision service ----------

def test_repeated_tries_do_not_stack_toasts(phone):
    """The card says it on its own line, so it raises no toast; in Settings the
    same words replace the last ones."""
    p = phone(seed={})
    page = p.open()
    page.fill("#wiz-robot-url", p.robot)
    page.fill("#wiz-robot-secret", "dummy-wrong")
    for _ in range(3):
        page.click("#btn-wiz-connect")
        expect(page.locator("#wiz-robot-status")).to_contain_text("didn't accept that access code",
                                                                  timeout=15000)
        expect(page.locator("#btn-wiz-connect")).to_be_enabled()
    assert page.locator(".toast").count() == 0
    p.settings(code="dummy-wrong")
    for _ in range(2):
        page.wait_for_function("() => !document.getElementById('btn-connect').classList.contains('is-busy')")
        page.click("#btn-connect")
    page.wait_for_function("() => !document.getElementById('btn-connect').classList.contains('is-busy')")
    texts = page.locator(".toast").all_inner_texts()
    assert texts and len(texts) == len(set(texts)), texts


@pytest.mark.parametrize("body, word", [
    (None, "Not reachable"), ({"status": "ok", "env_label": "", "mode": "sim"}, "Not reachable"),
    ({"status": "ok", "env_label": ""}, "Ready")])
def test_records_vision_line_is_ready_only_when_the_vision_service_answered(phone, body, word):
    """It was a green "Ready" for any address in the box, with everything down.
    3.399.E: Record's own line, no longer the header's."""
    p = phone(seed={"vp_active_tab": "home", "vp_server_url": "http://127.0.0.1:9"})
    p.page.add_init_script("localStorage.setItem('vp_vision_url', '%s/vis');" % p.origin)
    p.page.route("**/vis/health", lambda r: r.abort() if body is None else r.fulfill(
        status=200, content_type="application/json", body=_json(body)))
    page = p.open()
    page.click('.tab-btn[data-tab="record"]')
    expect(page.locator("#record-vision-text")).to_have_text(word)
    green = "connected" in page.locator("#record-vision-dot").get_attribute("class").split()
    assert green == (word == "Ready")


@pytest.mark.parametrize("which", ["robot", "brain", "walks", "vision"])
def test_only_the_vision_services_own_health_reads_as_connected(phone, stack, which):
    """The robot's and the brain's answers are the live servers' own."""
    import httpx
    body = {"robot": lambda: httpx.get(stack[0] + "/health").json(),
            "brain": lambda: httpx.get(stack[1] + "/health").json(),
            "walks": lambda: {"status": "ok", "recording_dir": "x", "recording_dir_exists": True,
                              "env_label": ""},
            "vision": lambda: {"status": "ok", "env_label": ""}}[which]()
    p = phone(seed=saved_robot(stack))
    p.page.route(p.origin + "/svc/health", lambda route: route.fulfill(
        status=200, content_type="application/json", body=_json(body)))
    page = p.open()
    page.click("#connection-advanced > summary")
    page.fill("#cfg-url", p.origin + "/svc")
    page.click("#btn-vision-connect")
    label = page.locator("#vision-connection-status .conn-status-label")
    expect(label).to_have_text("Connected" if which == "vision" else "Not the vision service",
                               timeout=10000)


def test_the_vision_health_the_page_looks_for_is_what_the_service_sends():
    src = (REPO_ROOT / "service" / "vision_analyze" / "app.py").read_text()
    body = src[src.index('@app.get("/health")'):src.index('@app.post("/analyze")')]
    assert '"env_label"' in body
    assert not [k for k in ('"mode"', '"robot_url"', '"recording_dir"', '"identity"') if k in body]


def test_a_page_the_robot_serves_asks_for_no_vision_address(phone, stack):
    p = phone(seed=saved_robot(stack), page_host="127.0.0.1")
    page = p.open()
    assert page.input_value("#cfg-url") == ""
    note = page.locator("#vision-cloud-note")
    expect(note).to_be_visible()
    expect(note).to_contain_text("cloud-hosted page")
    assert jargon_hits(note.inner_text()) == []
    page.click('.tab-btn[data-tab="record"]')
    expect(page.locator("#record-vision-text")).to_have_text("No cloud answers")
    assert "actionable" not in page.locator("#record-vision-dot").get_attribute("class")


def test_the_robots_code_never_goes_to_the_vision_service(phone, stack):
    p = phone(seed={**saved_robot(stack), "vp_vision_url": "http://vision.test"})
    p.page.route("http://vision.test/**", lambda route: route.fulfill(
        status=200, content_type="application/json", body=_json(MODELS_REPLY)))
    page = p.open()
    p.settings()
    p.green("connection-status")
    assert page.input_value("#cfg-secret") == ""
    assert not [s for s in p.sent if s[0] == "vision.test"], p.sent


# ---------- 9: masked ----------

def test_every_code_is_masked_until_show_is_tapped(phone, stack):
    p = phone(seed=saved_robot(stack))
    page = p.open()
    fields = ["cfg-server-secret", "cfg-brain-secret", "cfg-secret", "wiz-robot-secret"]
    kind = "(id) => document.getElementById(id).type"
    assert [page.evaluate(kind, f) for f in fields] == ["password"] * 4
    show = page.locator('[data-code="cfg-server-secret"]')
    box = show.bounding_box()
    assert box["height"] >= TAP_MIN_PX and box["width"] >= TAP_MIN_PX, box
    show.click()
    assert page.evaluate(kind, "cfg-server-secret") == "text"
    expect(show).to_have_text("Hide")
    page.click('.tab-btn[data-tab="home"]')           # leaving the tab masks it again
    page.click("#btn-settings")
    assert page.evaluate(kind, "cfg-server-secret") == "password"
    assert page.evaluate("() => document.documentElement.scrollWidth - innerWidth") <= 0


# ---------- 10: behind a tunnel or the tailnet ----------

def test_a_page_with_no_port_finds_its_autopilot_under_brain(phone, stack):
    p = phone()
    p.origin = "http://rover.test"

    def proxy(route):
        url = route.request.url
        to = url.replace(p.origin + "/brain", p.brain) if "/brain/" in url \
            else url.replace(p.origin, p.robot)
        with contextlib.suppress(sync_api.Error):
            route.fulfill(response=route.fetch(url=to))
    p.page.route(p.origin + "/**", proxy)
    page = p.open()
    assert page.input_value("#cfg-brain-url") == p.origin + "/brain"
    expect(page.locator("#wiz-robot-status")).to_contain_text("needs its access code", timeout=10000)
    page.fill("#wiz-robot-secret", CODE)
    page.click("#btn-wiz-connect")
    expect(page.locator("#first-run")).to_be_hidden(timeout=15000)
    p.green("brain-connection-status")


# ---------- review of 3.398.A ----------

# Holds the page's own requests to addresses that start with a prefix, for
# `ms`, or until they are aborted (ms = null).
SLOW = """(() => { const real = window.fetch, slow = %s;
    window.fetch = function (url, opts) {
        const hit = Object.keys(slow).find(p => String(url).startsWith(p)), args = arguments;
        if (!hit) return real.apply(this, args);
        return new Promise((ok, no) => {
            const s = opts && opts.signal;
            if (s) s.addEventListener('abort', () => no(new DOMException('aborted', 'AbortError')));
            if (slow[hit] !== null) setTimeout(() => real.apply(window, args).then(ok, no), slow[hit]);
        });
    }; })();"""


def test_a_slow_answer_for_an_old_address_never_wins(phone):
    """Connect again with another address while the first is still asked: the
    first's late answer read Connected and saved the old address."""
    p = phone(seed=SAVED)
    p.page.add_init_script(SLOW % _json({p.robot + "/frame": 2500}))
    page = p.open()
    p.settings()
    page.fill("#cfg-server-url", "http://127.0.0.1:9")
    page.press("#cfg-server-url", "Tab")
    page.evaluate("() => document.getElementById('btn-connect').click()")
    label = page.locator("#connection-status .conn-status-label")
    expect(label).to_have_text("Not connected", timeout=2000)
    page.wait_for_timeout(3500)                      # the old answer has landed
    expect(label).to_have_text("Not connected")
    assert p.saved("vp_server_url") != p.robot
    assert page.evaluate("() => document.getElementById('btn-stop').disabled")


def test_an_old_failure_does_not_undo_a_newer_connect(phone):
    p = phone(seed=SAVED)
    p.page.add_init_script(SLOW % _json({"http://127.0.0.1:9/": 2500}))
    page = p.open()
    page.fill("#cfg-server-url", "http://127.0.0.1:9")
    page.click("#btn-connect")
    page.fill("#cfg-server-url", p.robot)
    page.fill("#cfg-server-secret", CODE)
    page.evaluate("() => document.getElementById('btn-connect').click()")
    p.green()
    page.wait_for_timeout(3500)
    assert page.evaluate(OK % "connection-status")
    assert not page.evaluate("() => document.getElementById('btn-stop').disabled")


def test_an_overtaken_connect_does_not_close_the_card_for_a_newer_one(phone):
    """Two under way: the first to end took the newer one's wait for the
    autopilot with it, so the card closed before that was known."""
    p = phone()
    p.page.add_init_script(SLOW % _json({"http://127.0.0.1:9/": 1000, p.robot + "/frame": 2500, p.guess: None}))
    page = p.open()
    page.wait_for_timeout(1000)                      # the load's own, refused
    tap = """([url, code]) => { document.getElementById('cfg-server-url').value = url;
        document.getElementById('cfg-server-secret').value = code;
        document.getElementById('btn-connect').click(); }"""
    page.evaluate(tap, ["http://127.0.0.1:9", ""])
    page.evaluate(tap, [p.robot, CODE])
    page.wait_for_function("() => !document.getElementById('btn-stop').disabled", timeout=8000)
    page.wait_for_timeout(1000)
    assert not page.evaluate("() => document.getElementById('first-run').hidden"), "closed before the autopilot was heard"
    page.wait_for_function("() => document.getElementById('first-run').hidden", timeout=8000)


def test_an_autopilot_that_answers_late_corrects_the_toast(phone):
    p = phone(seed=SAVED)
    p.page.add_init_script(SLOW % _json({p.guess + "/health": 6500}))
    page = p.open()
    p.settings()
    stale = page.locator(".toast", has_text="autopilot did")
    expect(stale).to_have_count(1, timeout=9000)
    p.green("brain-connection-status")
    expect(stale).to_have_count(0, timeout=500)
    expect(page.locator(".toast").last).to_contain_text("robot and its autopilot")


def test_a_vision_service_that_never_answers_is_said(phone):
    p = phone(seed={"vp_active_tab": "home", "vp_server_url": "http://127.0.0.1:9"})
    p.page.add_init_script("localStorage.setItem('vp_vision_url', '%s/vis');" % p.origin)
    p.page.add_init_script(SLOW % _json({p.origin + "/vis": None}))
    page = p.open()
    page.click('.tab-btn[data-tab="record"]')
    expect(page.locator("#record-vision-text")).to_have_text("Checking…")
    expect(page.locator("#record-vision-text")).to_have_text("Not reachable", timeout=12000)
