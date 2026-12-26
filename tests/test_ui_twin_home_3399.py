# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.E: Home's order after a search, and a one-line header
(docs/plans/ros-alignment/3.399-twin-ux.md, criterion 8; the Log says how it
is measured).

The endings are the autopilot's status, its debrief and the report store's
found picture, served by the page's network as tests/test_ui_debrief_3359.py
serves them, over the real simulator robot server; one live search on a
simulator robot and autopilot of its own is ended by the page's Stop. Each
test was seen to fail on the page before 3.399.E.
"""

import base64
import contextlib
import json

import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402

from brain import what_i_saw as wis  # noqa: E402
from brain.request import parse as parse_request  # noqa: E402
from tests.conftest import TAP_MIN_PX  # noqa: E402
from tests.test_ui import _json, browser, open_twin, twin_server  # noqa: F401,E402
from tests.test_ui_debrief_3359 import MID, _models_debrief, _serve, _sim_b64  # noqa: E402
from tests.test_ui_tilt import WATCHING  # noqa: E402
from tests.test_ui_twin_status_3399 import CODE, START  # noqa: E402
from tests.test_ui_twin_stuck_3399 import _servers, quiet  # noqa: E402

expect = sync_api.expect
SIZES = [(430, 740), (390, 664)]
THEMES = ["light", "dark"]
TABS = ["home", "drive", "record", "settings"]
HEADER_MAX_PX = 64
BOX = [0.35, 0.30, 0.65, 0.85]
ENDINGS = {
    "found": {"outcome": "found", "end_state": "found", "end_reason": "Found."},
    "failed": {"outcome": "failed", "end_state": "failed", "end_reason": None,
               "error": "brain loop hung: tick exceeded 3.0s"},
    "out_of_time": {"outcome": "out_of_budget", "end_state": "out_of_budget",
                    "end_reason": "max steps reached"},
}
# Where the box and Start are, against the header above and the tab bar
# (and the STOP bar, when it shows) below; scrolled to the top first.
PLACE = """() => {
  window.scrollTo(0, 0);
  const box = el => el.getBoundingClientRect();
  const vis = el => !!el && el.checkVisibility();
  const stop = document.getElementById('stop-bar');
  const floor = Math.min(box(document.querySelector('.tab-bar')).top,
                         vis(stop) ? box(stop).top : Infinity);
  const head = box(document.querySelector('header')).bottom;
  const out = {scrolled: window.scrollY, head: head, floor: floor};
  for (const id of ['brain-target', 'btn-brain-mission']) {
    const e = document.getElementById(id);
    out[id] = {top: box(e).top, bottom: box(e).bottom, shown: vis(e)};
  }
  return out;
}"""
# The header's height, what it says, and its visible status controls.
HEADER = """() => {
  const h = document.querySelector('header');
  const vis = el => el.checkVisibility();
  const dots = Array.from(h.querySelectorAll('.conn-dot')).filter(vis);
  return {height: h.getBoundingClientRect().height, text: h.innerText,
          dots: dots.map(d => d.innerText.trim()),
          dotHeights: dots.map(d => d.getBoundingClientRect().height),
          mode: (document.getElementById('header-mode') || {}).innerText || '',
          theme: !!h.querySelector('#theme-toggle'),
          sideways: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1};
}"""


def _status(debrief, ending):
    s = {"running": False, "job": "find", "target_object": "red backpack", "step": 12,
         "rooms_searched": ["kitchen"], "mission_id": MID, "debrief": debrief}
    s.update({k: v for k, v in ENDINGS[ending].items() if v is not None})
    return s


@pytest.fixture
def ended(tmp_path, twin_server):  # noqa: F811
    """A report store holding a found search's picture and debrief."""
    img = _sim_b64(twin_server)
    debrief, frames = _models_debrief(img)
    store = wis.ReportStore(tmp_path)
    store.save(MID, {"outcome": "found", "job": "find", "target": "red backpack"},
               found={"jpeg": base64.b64decode(img), "box": BOX, "confirmed": True})
    store.attach_debrief(MID, debrief, [(n, base64.b64decode(b)) for n, b in frames])
    return store, debrief


def _open(browser, twin_server, *, engineer, size, theme, store=None, status=None, tab="home"):  # noqa: F811
    page, errors = open_twin(browser, twin_server, engineer=engineer, tab=tab)
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.emulate_media(color_scheme=theme)
    if store is not None:
        _serve(page, store, status)
        # Board health in Engineer mode, as a real autopilot with no metrics
        # logger answers (the shots found it pushes the box down).
        page.route("**/brain-stub/metrics", lambda r: r.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"configured": False, "stale": True, "age_s": None})))
        page.click("#btn-settings")
        page.fill("#cfg-server-url", twin_server)
        page.click("#btn-connect")
        page.fill("#cfg-brain-url", twin_server + "/brain-stub")
        page.click("#btn-brain-connect")
        page.click('.tab-btn[data-tab="home"]')
    return page, errors


def _on_first_screen(page):
    g = page.evaluate(PLACE)
    assert g["scrolled"] == 0, g
    for id_ in ("brain-target", "btn-brain-mission"):
        r = g[id_]
        assert r["shown"], (id_, g)
        assert r["top"] >= g["head"] - 0.5 and r["bottom"] <= g["floor"] + 0.5, (id_, g)
    return g


def _header(page):
    return page.evaluate(HEADER)


def _tab(page, tab):
    page.click(f'.tab-btn[data-tab="{tab}"]')
    page.wait_for_function("t => document.body.dataset.tab === t", arg=tab)


# ---------- Home after a finished search ----------

@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
@pytest.mark.parametrize("engineer", [False, True], ids=["standard", "engineer"])
@pytest.mark.parametrize("ending", list(ENDINGS))
def test_after_a_search_the_box_and_start_are_on_the_first_screen(
        browser, twin_server, ended, ending, engineer, size, theme):  # noqa: F811
    store, debrief = ended
    page, errors = _open(browser, twin_server, engineer=engineer, size=size, theme=theme,
                         store=store, status=_status(debrief, ending))
    expect(page.locator("#debrief")).to_be_visible(timeout=8000)
    if ending == "found":
        expect(page.locator("#saw-found")).to_be_visible(timeout=8000)
        page.wait_for_function("() => document.getElementById('saw-found-img').complete"
                               " && document.getElementById('saw-found-img').naturalWidth > 0")
    # The result is said first: the card (standard) or the result line.
    result = page.locator("#eng-result" if engineer else "#mission-card")
    expect(result).to_be_visible(timeout=8000)
    if engineer:
        expect(page.locator("#board-health")).to_be_visible(timeout=8000)
    g = _on_first_screen(page)
    assert result.bounding_box()["y"] < g["brain-target"]["top"]
    if ending == "found":                    # the picture before the box
        assert page.locator("#saw-found").bounding_box()["y"] < g["brain-target"]["top"]
    # "How the search went" after the box, closed: one tap opens it.
    assert page.locator("#debrief").bounding_box()["y"] > g["btn-brain-mission"]["bottom"]
    expect(page.locator("#debrief-tiles")).to_be_hidden()
    expect(page.locator("#debrief-toggle")).to_have_attribute("aria-expanded", "false")
    page.click("#debrief-toggle")
    expect(page.locator("#debrief-tiles")).to_be_visible()
    expect(page.locator("#debrief-lines")).to_be_visible()
    h = _header(page)
    assert h["height"] <= HEADER_MAX_PX, h
    assert not h["sideways"], h
    assert not errors, errors
    page.context.close()


def test_the_standing_paragraph_hides_after_a_search_and_returns_for_another_autopilot(
        browser, twin_server, ended):  # noqa: F811
    """Review: the paragraph came back only with the next status; another
    autopilot's idle status brings it back, and so does its address alone."""
    store, debrief = ended
    lede = "#home-mission-panel .mission-lede.op-only"
    page, errors = _open(browser, twin_server, engineer=False, size=(390, 664), theme="light")
    expect(page.locator(lede)).to_be_visible(timeout=8000)
    _serve(page, store, _status(debrief, "found"))
    page.click("#btn-settings")
    page.fill("#cfg-brain-url", twin_server + "/brain-stub")
    page.click("#btn-brain-connect")
    _tab(page, "home")
    expect(page.locator("#mission-card")).to_contain_text("Found", timeout=8000)
    expect(page.locator(lede)).to_be_hidden()
    asked = []

    def idle(route):
        path = route.request.url.split("/brain-idle", 1)[1].split("?")[0]
        asked.append(path)
        if path == "/mission/status":
            return route.abort()                 # not answered yet: the address alone
        route.fulfill(status=200, content_type="application/json", body=json.dumps(
            {"status": "ok", "mission_running": False, "identity": {"git_revision": "t"}}))
    page.route("**/brain-idle/**", idle)
    page.click("#btn-settings")
    page.fill("#cfg-brain-url", twin_server + "/brain-idle")
    page.click("#btn-brain-connect")
    _tab(page, "home")
    expect(page.locator(lede)).to_be_visible(timeout=8000)
    assert "/mission/status" in asked, asked     # asked, and not answered
    assert not errors, errors
    page.context.close()


def test_the_standing_paragraph_shows_through_a_search_and_after_a_lost_autopilot(
        browser, twin_server, ended):  # noqa: F811
    """Review 3: it steps aside only for an ended search's result. A new
    search's start brings it back before its first status (that status held
    here), it stays while the search runs, and an autopilot lost after the
    ending brings it back."""
    store, debrief = ended
    lede = "#home-mission-panel .mission-lede.op-only"
    found = _status(debrief, "found")
    running = {"running": True, "outcome": "running", "job": "find", "target_object": "unicorn",
               "step": 3, "mission_id": "m-next", "rooms_searched": []}
    now = {"status": found, "mode": "answer"}
    held = []

    @quiet
    def brain(route):
        req = route.request
        path = req.url.split("/brain-stub", 1)[1].split("?")[0]
        if now["mode"] == "down":
            return route.abort()
        if path == "/mission/request/parse":         # read by the brain's own rules
            return route.fulfill(json={**parse_request(req.post_data_json["text"], []).to_dict(),
                                       "names_read": 0})
        if path == "/mission/start" and req.method == "POST":
            now["mode"] = "hold"
            return route.fulfill(json={"started": True})
        if path == "/mission/status":
            if now["mode"] == "hold":
                held.append(route)               # the first status after the start, not yet
                return None
            return route.fulfill(json=now["status"])
        if path == "/health":
            return route.fulfill(json={"status": "ok", "mission_running": bool(now["status"]["running"]),
                                       "identity": {"git_revision": "t"}})
        if path == "/mission/reports":
            return route.fulfill(json={"reports": store.list()})
        if path.startswith("/mission/reports/"):
            mid, _, name = path[len("/mission/reports/"):].partition("/")
            if name:
                return route.fulfill(status=200, content_type="image/jpeg", body=store.image(mid, name))
            return route.fulfill(json=store.get(mid))
        return route.fulfill(status=404, json={"detail": "x"})

    page, errors = _open(browser, twin_server, engineer=False, size=(390, 664), theme="light")
    page.route("**/brain-stub/**", brain)
    page.click("#btn-settings")
    page.fill("#cfg-server-url", twin_server)
    page.click("#btn-connect")
    page.fill("#cfg-brain-url", twin_server + "/brain-stub")
    page.click("#btn-brain-connect")
    _tab(page, "home")
    expect(page.locator("#mission-card")).to_contain_text("Found", timeout=8000)
    expect(page.locator(lede)).to_be_hidden()
    # A new search: back at the start, before any status says it runs.
    page.fill("#brain-target", "unicorn")
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    page.click(START)
    expect(page.locator(lede)).to_be_visible(timeout=3000)
    assert now["mode"] == "hold"
    # Running: it stays.
    now.update(status=running, mode="answer")
    for route in held:
        with contextlib.suppress(sync_api.Error):
            route.fulfill(json=running)
    expect(page.locator(START)).to_have_text("Stop", timeout=10000)
    expect(page.locator(lede)).to_be_visible()
    page.wait_for_timeout(1500)                  # more running statuses
    expect(page.locator(lede)).to_be_visible()
    # Ended: it steps aside; then the autopilot is lost: it comes back.
    now["status"] = {**found, "mission_id": "m-next", "target_object": "unicorn"}
    expect(page.locator(START)).to_have_text("Start", timeout=10000)
    expect(page.locator(lede)).to_be_hidden()
    now["mode"] = "down"
    expect(page.locator(lede)).to_be_visible(timeout=20000)
    assert not errors, errors
    page.context.close()


@pytest.fixture
def servers(tmp_path):
    with _servers(tmp_path) as s:
        yield s


def test_a_live_search_ended_by_stop_leaves_the_box_on_the_first_screen(browser, servers):  # noqa: F811
    robot, brain, _ = servers
    ctx = browser.new_context(viewport={"width": 390, "height": 664}, legacy_tab=None)
    seed = {"vp_active_tab": "home", "vp_debug_readouts": "0", "vp_server_url": robot,
            "vp_cfg_server_secret": CODE, "vp_brain_url": brain, "vp_cfg_brain_secret": CODE}
    ctx.add_init_script("(() => { const s = %s; for (const k in s) localStorage.setItem(k, s[k]); })()"
                        % _json(seed))
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(robot + "/", wait_until="load")
    page.fill("#brain-target", "unicorn")
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    page.click(START)
    expect(page.locator(START)).to_have_text("Stop", timeout=30000)
    page.wait_for_timeout(3000)
    page.click(START)
    expect(page.locator(START)).to_have_text("Start", timeout=30000)
    expect(page.locator("#mission-card")).to_be_visible()
    page.wait_for_timeout(2500)              # the report and debrief land after the end
    _on_first_screen(page)
    assert _header(page)["height"] <= HEADER_MAX_PX
    assert not errors, errors
    ctx.close()


# ---------- the header ----------

def _status_everywhere(page):
    """The header on each tab: at most 64 px, one status, the same words."""
    words = []
    for tab in TABS:
        _tab(page, tab)
        page.wait_for_timeout(150)
        h = _header(page)
        assert h["height"] <= HEADER_MAX_PX, (tab, h)
        assert len(h["dots"]) == 1, (tab, h)
        assert all(x >= TAP_MIN_PX for x in h["dotHeights"]), (tab, h)
        assert not h["theme"], (tab, h)
        assert "searched" not in h["text"].lower(), (tab, h)
        assert "connected" not in h["mode"].lower(), (tab, h)
        assert not h["sideways"], (tab, h)
        words.append(h["dots"][0])
    assert len(set(words)) == 1, dict(zip(TABS, words))
    return words[0]


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
@pytest.mark.parametrize("engineer", [False, True], ids=["standard", "engineer"])
def test_the_header_is_one_line_with_one_robot_status_on_every_tab(
        browser, twin_server, engineer, size, theme):  # noqa: F811
    page, errors = _open(browser, twin_server, engineer=engineer, size=size, theme=theme)
    expect(page.locator("#header-conn-text")).to_have_text("Connected", timeout=10000)
    assert _status_everywhere(page) == "Connected"
    # The longest word it has: connected once, not answering now.
    page.route("**/battery", lambda r: r.abort())
    expect(page.locator("#header-conn-text")).to_have_text("Not answering", timeout=20000)
    assert _status_everywhere(page) == "Not answering"
    assert not errors, errors
    page.context.close()
    # Not connected: a robot address that answers nothing.
    page, errors = _open(browser, twin_server, engineer=engineer, size=size, theme=theme,
                         tab="settings")
    page.fill("#cfg-server-url", "http://127.0.0.1:9")
    page.click("#btn-connect")
    expect(page.locator("#header-conn-text")).to_have_text("Not connected", timeout=10000)
    assert _status_everywhere(page) == "Not connected"
    assert not errors, errors
    page.context.close()


def test_theme_is_on_settings_and_the_rooms_line_is_gone(browser, twin_server):  # noqa: F811
    page, errors = _open(browser, twin_server, engineer=False, size=(390, 664), theme="light",
                         tab="settings")
    btn = page.locator("#tab-settings #theme-toggle")
    expect(btn).to_be_visible()
    assert btn.bounding_box()["height"] >= TAP_MIN_PX
    assert page.locator("header #theme-toggle").count() == 0
    assert page.locator("#mission-summary").count() == 0
    assert not errors, errors
    page.context.close()


def test_records_vision_words_are_on_record_and_the_header_keeps_the_robots(browser, twin_server):  # noqa: F811
    page, errors = _open(browser, twin_server, engineer=False, size=(390, 664), theme="light")
    page.route("**/vis/health", lambda r: r.abort())
    page.evaluate("() => { localStorage.setItem('vp_vision_url', location.origin + '/vis'); }")
    page.reload(wait_until="load")
    expect(page.locator("#header-conn-text")).to_have_text("Connected", timeout=10000)
    _tab(page, "record")
    expect(page.locator("#record-vision-text")).to_have_text("Not reachable", timeout=10000)
    expect(page.locator("#header-conn-text")).to_have_text("Connected")
    assert page.locator("#tab-record #record-vision-dot").is_visible()
    assert not errors, errors
    page.context.close()


# ---------- the edge test's line (decision 4) ----------

RECORDING = {**WATCHING, "record": True, "record_active": True, "record_suspended": None,
             "would_trips": 2, "hard_drop_cm": 1.2}
OFF = {**WATCHING, "record": False, "would_trips": 0, "record_active": False,
       "record_suspended": None, "hard_drop_cm": None}


def _tilt(page, holder):
    def health(route):
        body = route.fetch().json()
        body["tilt"] = holder["now"]
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    page.route(lambda url: url.endswith("/health") and "brain" not in url, health)


@pytest.mark.parametrize("engineer", [False, True], ids=["standard", "engineer"])
def test_the_edge_test_line_is_under_the_header_and_off_is_engineer_modes(
        browser, twin_server, engineer):  # noqa: F811
    holder = {"now": dict(OFF)}
    page, errors = _open(browser, twin_server, engineer=engineer, size=(390, 664), theme="light")
    _tilt(page, holder)
    line = page.locator("#tilt-record-line")
    assert page.locator("header #tilt-record-line").count() == 0
    expect(line).to_have_attribute("data-record", "off", timeout=8000)
    for tab in TABS:
        _tab(page, tab)
        if engineer:
            expect(line).to_be_visible()
        else:
            expect(line).to_be_hidden()
        assert _header(page)["height"] <= HEADER_MAX_PX
    holder["now"] = dict(RECORDING)
    expect(line).to_have_attribute("data-record", "on", timeout=8000)
    for tab in TABS:
        _tab(page, tab)
        expect(line).to_be_visible()
        assert _header(page)["height"] <= HEADER_MAX_PX
    holder["now"] = {**RECORDING, "record_active": False, "record_suspended": "depth stale"}
    expect(line).to_have_attribute("data-record", "suspended", timeout=8000)
    expect(line).to_be_visible()
    holder["now"] = dict(OFF)
    expect(line).to_have_attribute("data-record", "off", timeout=8000)
    expect(page.locator("#toast-stack")).to_contain_text(
        "tilt record ended" if engineer else "Edge test ended")
    if engineer:
        expect(line).to_be_visible()
    else:
        expect(line).to_be_hidden()
    assert not errors, errors
    page.context.close()
