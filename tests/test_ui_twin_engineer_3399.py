# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.D: Engineer mode's result line, and Copy debug info that diagnoses
(docs/plans/ros-alignment/3.399-twin-ux.md, criteria 6 and 7; the Log says how
each is measured, and its amendment 1 the words of a count the page cannot
vouch for).

Against a live simulator robot server and autopilot that need a dummy code.
Pages open in Engineer mode; the operator test passes `engineer=False`. Each
test was seen to fail on the page before 3.399.D, and
`evaluations/twin-ux-3399/D/mutants.py` puts each part back out.
"""

import base64
import contextlib
import json
import re
import time

import httpx
import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402

from tests.test_ui import _json, browser, free_port, twin_server  # noqa: F401,E402
from tests.test_ui_operator_words import jargon_hits  # noqa: E402
from tests.test_ui_twin_status_3399 import CODE, START  # noqa: E402
from tests.test_ui_twin_stuck_3399 import _servers, drive_into_a_wall, quiet  # noqa: E402
from tests.test_ui_twin_stuck_3399 import start_search as _start  # noqa: E402

expect = sync_api.expect
HDR = {"x-app-secret": CODE}
SIZES = [(430, 740), (390, 664)]
VISION_CODE = "dummy-vision-code-9876"
LINK_CODE = "dummy-link-code-5555"
MAP_MARK = "plantedmapmarker"
PIC_MARK = "PLANTEDPICTUREMARKER"
# Every time the copy is asked for, the text goes here instead of the
# clipboard; `window.__refuse` makes the write fail as a phone's can.
CLIPBOARD = """(() => {
  window.__copied = [];
  const clip = { writeText: t => window.__refuse ? Promise.reject(new Error('denied'))
                                                : (window.__copied.push(t), Promise.resolve()) };
  Object.defineProperty(navigator, 'clipboard', { value: clip, configurable: true });
})()"""
FIRST_SCREEN = """() => {
  const box = el => el.getBoundingClientRect();
  const line = document.getElementById('eng-result');
  const stop = document.getElementById('stop-bar');
  const floor = Math.min(box(document.querySelector('.tab-bar')).top,
                         stop && !stop.hidden && stop.checkVisibility() ? box(stop).top : Infinity);
  const r = box(line);
  return {top: r.top, bottom: r.bottom, header: box(document.querySelector('header')).bottom,
          floor: floor, scrolled: window.scrollY};
}"""


@pytest.fixture
def servers(tmp_path):
    with _servers(tmp_path) as s:
        yield s


@pytest.fixture
def twin(browser):  # noqa: F811
    made = []

    def open_(robot, brain, *, size=(430, 740), engineer=True, tab="home", query=""):
        ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, legacy_tab=None)
        seed = {"vp_active_tab": tab, "vp_debug_readouts": "1" if engineer else "0",
                "vp_server_url": robot, "vp_cfg_server_secret": CODE,
                "vp_brain_url": brain, "vp_cfg_brain_secret": CODE, "vp_cfg_secret": VISION_CODE}
        ctx.add_init_script("(() => { const s = %s; for (const k in s) localStorage.setItem(k, s[k]); })()"
                            % _json(seed))
        ctx.add_init_script(CLIPBOARD)
        page = ctx.new_page()
        page.errors = []
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        page.goto(robot + "/" + query, wait_until="load")
        page.wait_for_function("() => !!document.body.dataset.tab")
        made.append((ctx, page))
        return page
    yield open_
    for ctx, page in made:
        assert not page.errors, page.errors
        ctx.close()


def start_search(page, target="unicorn"):
    """A find for a thing not in the house: it runs until it is ended."""
    _start(page, target)


def status(brain):
    return httpx.get(brain + "/mission/status", headers=HDR, timeout=5).json()


def line(page):
    loc = page.locator("#eng-result")
    expect(loc).to_be_visible(timeout=20000)
    return page.locator("#eng-result-head").inner_text(), page.locator("#eng-result-meta").inner_text()


def line_says(page, pattern, timeout=30000):
    end = time.monotonic() + timeout / 1000
    while True:
        head, meta = line(page)
        if re.search(pattern, head + " | " + meta):
            return head, meta
        if time.monotonic() > end:
            pytest.fail(f"no {pattern!r} in {head!r} | {meta!r}")
        page.wait_for_timeout(300)


def in_first_screen(page):
    page.evaluate("() => window.scrollTo(0, 0)")
    g = page.evaluate(FIRST_SCREEN)
    assert g["scrolled"] == 0, g
    assert g["top"] >= g["header"] - 0.5 and g["bottom"] <= g["floor"] + 0.5, g


def patch_status(page, brain, fields):
    """The autopilot's live status with `fields` over it while
    `fields["on"]` is true (the page's network)."""
    @quiet
    def patched(route):
        r = route.fetch()
        body = r.json()
        if fields.get("on"):
            body.update({k: v for k, v in fields.items() if k != "on"})
        route.fulfill(response=r, json=body)
    page.route(brain + "/mission/status", patched)


def copied(page, button="#btn-copy-debug"):
    before = page.evaluate("() => window.__copied.length")
    if button == "#btn-copy-debug" and page.evaluate("() => document.body.dataset.tab") != "settings":
        page.click("#btn-settings")
    page.click(button)
    page.wait_for_function("n => window.__copied.length > n", arg=before, timeout=15000)
    return page.evaluate("() => window.__copied[window.__copied.length - 1]")


# ---------- criterion 6: the result line ----------

@pytest.mark.parametrize("size", SIZES, ids=["430x740", "390x664"])
def test_a_running_mission_is_on_the_first_screen_with_the_brains_policy(twin, servers, size):
    """The plain simulator takes no goals, so the page falls back to the
    rule-based search from the picker's explore (3.364): the line names the
    policy that ran."""
    robot, brain, _ = servers
    page = twin(robot, brain, size=size)
    start_search(page)
    head, meta = line_says(page, r"step [1-9]")
    s = status(brain)
    assert head.startswith("running"), head
    assert s["policy"] == "frontier", s["policy"]
    assert "frontier (picker: explore)" in meta, meta
    assert "mission " + s["mission_id"] in meta, meta
    assert re.search(r"step \d+/%d" % s["max_steps"], meta), meta
    assert "this mission" in meta, meta
    in_first_screen(page)


@pytest.mark.parametrize("size", SIZES, ids=["430x740", "390x664"])
def test_a_stopped_mission_says_who_stopped_it(twin, servers, size):
    robot, brain, _ = servers
    page = twin(robot, brain, size=size)
    start_search(page)
    line_says(page, "running")
    page.click(START)
    head, meta = line_says(page, r"^cancelled")
    s = status(brain)
    assert head == "cancelled (stop) — " + s["end_reason"], head
    assert "frontier" in meta and "mission " + s["mission_id"] in meta and "step %d/" % s["step"] in meta, meta
    in_first_screen(page)


@pytest.mark.parametrize("size", SIZES, ids=["430x740", "390x664"])
def test_a_failed_mission_names_its_error(twin, servers, size):
    """The brain-loop-hang drill: the autopilot's own dead-man ends it."""
    robot, brain, _ = servers
    page = twin(robot, brain, size=size)
    page.select_option("#brain-fault", "tick_hang")
    start_search(page)
    head, meta = line_says(page, r"^failed", timeout=60000)
    s = status(brain)
    assert s["outcome"] == "failed" and s["error"], s
    assert head == "failed — " + s["error"], head
    assert "mission " + s["mission_id"] in meta, meta
    assert page.locator("#eng-result").get_attribute("data-kind") == "alert"
    in_first_screen(page)


@pytest.mark.parametrize("size", SIZES, ids=["430x740", "390x664"])
def test_a_found_mission_gives_its_reason(twin, servers, size):
    robot, brain, _ = servers
    page = twin(robot, brain, size=size)
    found = {"running": False, "outcome": "found", "found": True,
             "end_reason": "Found red backpack in kitchen."}
    patch_status(page, brain, found)
    start_search(page)
    line_says(page, "running")
    found["on"] = True
    head, meta = line_says(page, r"^found")
    assert head == "found — Found red backpack in kitchen.", head
    assert "mission " + status(brain)["mission_id"] in meta, meta
    assert page.locator("#eng-result").get_attribute("data-kind") == "safe"
    in_first_screen(page)


def test_the_policy_is_the_one_the_brain_reports(twin, servers):
    """A mission the autopilot says runs under vision, whatever this page sent."""
    robot, brain, _ = servers
    page = twin(robot, brain)
    patch_status(page, brain, {"on": True, "policy": "vision"})
    start_search(page)
    _, meta = line_says(page, "running")
    assert meta.startswith("vision (picker: explore)"), meta
    page.unroute(brain + "/mission/status")
    patch_status(page, brain, {"on": True, "policy": "explore"})
    _, meta = line_says(page, r"\| explore \u00b7")
    assert "picker" not in meta, meta


def test_the_refusal_count_is_this_missions(twin, servers):
    """Planted counts: 7 vetoes and 3 Stops before the search, one veto while
    it starts, 2 more vetoes and a fault after; Stops and the watchdog are
    not counted."""
    robot, brain, _ = servers
    page = twin(robot, brain)
    counts = {"safety_distance": 7, "stopped": 3, "watchdog": 5}

    @quiet
    def planted(route):
        r = route.fetch()
        body = r.json()
        body["refusal_counts"] = dict(counts)
        route.fulfill(response=r, json=body)

    @quiet
    def starting(route):
        r = route.fetch()
        counts["safety_distance"] = 8          # refused while the start is answered
        page.wait_for_timeout(700)
        route.fulfill(response=r)
    page.route(robot + "/health", planted)
    page.route(brain + "/mission/start", starting)
    page.wait_for_timeout(1500)
    start_search(page)
    line_says(page, r"\b1 refused this mission")
    counts.update(safety_distance=10, no_feedback=1, stopped=9, watchdog=40)
    line_says(page, r"\b4 refused this mission")


def test_earlier_refusals_are_not_this_missions(twin, servers):
    """Live: the robot's safety refuses moves into a wall, then a search starts."""
    robot, brain, _ = servers
    drive_into_a_wall(robot)
    for _ in range(4):
        httpx.post(robot + "/action", json={"action": "FORWARD"},
                   headers={**HDR, "x-driver": "twin-dpad"}, timeout=10)
    before = httpx.get(robot + "/health", headers=HDR, timeout=5).json()["refusal_counts"]
    assert before.get("safety_distance", 0) >= 5, before
    page = twin(robot, brain)
    page.wait_for_timeout(1500)
    start_search(page)
    _, meta = line_says(page, r"\d+ refused this mission")
    n = int(re.search(r"(\d+) refused this mission", meta).group(1))
    after = httpx.get(robot + "/health", headers=HDR, timeout=5).json()["refusal_counts"]
    gained = sum(v for k, v in after.items() if k not in ("stopped", "person_stop", "watchdog", "preempted")) \
        - sum(v for k, v in before.items() if k not in ("stopped", "person_stop", "watchdog", "preempted"))
    assert n <= gained, (n, before, after)


def test_the_log_button_jumps_to_the_log(twin, servers):
    robot, brain, _ = servers
    page = twin(robot, brain, size=(390, 664))
    start_search(page)
    line_says(page, "running")
    page.evaluate("() => window.scrollTo(0, 0)")
    expect(page.locator("#brain-log")).not_to_be_in_viewport()
    page.click("#btn-result-log")
    expect(page.locator("#brain-log")).to_be_in_viewport(timeout=5000)
    assert page.evaluate("() => document.activeElement.id") == "brain-log"


def test_a_page_that_joins_a_running_mission_does_not_claim_its_count(twin, servers):
    robot, brain, _ = servers
    httpx.post(brain + "/mission/start", headers=HDR, timeout=10,
               json={"target_object": "unicorn", "policy": "frontier"}).raise_for_status()
    page = twin(robot, brain)
    _, meta = line_says(page, "while this page watched")
    assert "this mission" not in meta, meta


# ---------- criterion 7: Copy debug info ----------

def test_debug_info_has_what_diagnoses(twin, servers):
    robot, brain, _ = servers
    drive_into_a_wall(robot)
    page = twin(robot, brain)
    start_search(page)
    line_says(page, r"step [1-9]")
    info = json.loads(copied(page, "#btn-result-debug"))
    s = status(brain)
    rh = httpx.get(robot + "/health", timeout=5).json()["identity"]
    bh = httpx.get(brain + "/health", timeout=5).json()["identity"]
    assert info["twin"]["version"] == "unversioned" and info["twin"]["mode"] == "engineer", info["twin"]
    assert info["robot"]["health"] == "ok" and info["robot"]["revision"] == rh["git_revision"], info["robot"]
    assert info["robot"]["version"] == rh["version"] and info["robot"]["mode"] == "sim", info["robot"]
    assert info["autopilot"]["health"] == "ok" and info["autopilot"]["revision"] == bh["git_revision"], info
    picked = {"address", "health", "problem", "version", "revision", "mode"}
    assert set(info["robot"]) <= picked and set(info["autopilot"]) <= picked, (info["robot"], info["autopilot"])
    m = info["mission"]
    assert m["policy"] == "frontier" and m["picker_policy"] == "explore", m
    assert m["mission_id"] == s["mission_id"] and m["running"] is True, m
    assert re.match(r"\d+ refused this mission", m["refusals"]), m
    assert info["last_refusal"] and info["last_refusal"]["reason"], info["last_refusal"]
    assert 1 <= len(info["log"]) <= 50 and info["log"][-1] in status(brain)["log_tail"], info["log"]
    # The Settings button copies the same fields.
    again = json.loads(copied(page))
    assert set(again) == set(info) and again["mission"]["mission_id"] == s["mission_id"]


def test_debug_info_keeps_the_last_50_log_lines(twin, servers):
    """One status with an 80-line tail, then tails of 20 sliding over 80 more."""
    robot, brain, _ = servers
    page = twin(robot, brain)
    lines = ["step %d: FORWARD (ok) -- planted" % i for i in range(80)]
    fields = {"log_tail": lines}
    patch_status(page, brain, fields)
    start_search(page)
    fields["on"] = True
    page.wait_for_timeout(2000)
    assert json.loads(copied(page))["log"] == lines[-50:]
    more = ["step %d: LEFT (ok) -- sliding" % i for i in range(80)]
    for i in range(0, 61, 10):
        fields["log_tail"] = more[i:i + 20]
        page.wait_for_timeout(1000)
    assert json.loads(copied(page))["log"] == (lines + more)[-50:]


def test_debug_info_has_no_code_map_or_picture(twin, servers):
    robot, brain, _ = servers
    seen = {"map": 0, "frame": 0}
    pic = {}

    @quiet
    def planted_map(route):
        r = route.fetch()
        body = r.json()
        body["map_id"] = MAP_MARK
        body["cells"] = [MAP_MARK] * 50
        seen["map"] += 1
        route.fulfill(response=r, json=body)

    @quiet
    def planted_frame(route):
        r = route.fetch()
        body = r.json()
        raw = base64.b64decode(body.get("image_base64") or "") + PIC_MARK.encode() * 20
        body["image_base64"] = base64.b64encode(raw).decode()
        pic["b64"] = body["image_base64"]
        seen["frame"] += 1
        route.fulfill(response=r, json=body)
    # A setup link's code, and an error that carried a code and a picture.
    err = [{"t": "2026-12-23T00:00:00Z", "type": "error",
            "message": "failed with x-app-secret %s on data:image/jpeg;base64,%s" % (CODE, "A" * 300)},
           {"t": "2026-12-23T00:00:01Z", "type": "error", "message": "bad frame " + "QUJD" * 80}]
    page = twin(robot, brain, tab="drive", query="?secret=" + LINK_CODE)
    @quiet
    def planted_health(route):
        r = route.fetch()
        body = r.json()
        body["sim_map"] = MAP_MARK                 # what a whole answer would carry
        route.fulfill(response=r, json=body)
    page.route(robot + "/health", planted_health)
    page.route(robot + "/world/map", planted_map)
    page.route(robot + "/frame", planted_frame)
    page.evaluate("e => localStorage.setItem('vp_debug_log', JSON.stringify(e))", err)
    end = time.monotonic() + 20
    while (not seen["map"] or not seen["frame"]) and time.monotonic() < end:
        page.wait_for_timeout(300)
    assert seen["map"] and seen["frame"], seen
    start_search_from_home(page)
    text = copied(page)
    for planted in (CODE, VISION_CODE, LINK_CODE, MAP_MARK, PIC_MARK):
        assert planted not in text, planted
    assert pic["b64"][:60] not in text
    assert "data:image" not in text
    assert not re.search(r"[A-Za-z0-9+/=]{200,}", text)
    info = json.loads(text)
    assert info["errors"] and "[access code]" in info["errors"][0]["message"], info["errors"]


def start_search_from_home(page):
    page.click("#tab-btn-home")
    start_search(page)


@pytest.mark.parametrize("button,box", [("#btn-copy-debug", "#copy-debug-text"),
                                        ("#btn-result-debug", "#eng-result-text")],
                         ids=["settings", "result-line"])
def test_a_refused_clipboard_shows_the_text_to_select(twin, servers, button, box):
    robot, brain, _ = servers
    page = twin(robot, brain)
    start_search(page)
    line_says(page, "running")
    page.evaluate("() => { window.__refuse = true; }")
    if button == "#btn-copy-debug":
        page.click("#btn-settings")
    page.click(button)
    expect(page.locator(box)).to_be_visible(timeout=15000)
    got = page.evaluate("""sel => { const b = document.querySelector(sel);
      return {value: b.value, start: b.selectionStart, end: b.selectionEnd, focused: document.activeElement === b}; }""",
                        box)
    info = json.loads(got["value"])
    assert info["mission"]["mission_id"] == status(brain)["mission_id"], info["mission"]
    assert got["start"] == 0 and got["end"] == len(got["value"]) and got["focused"], got
    if button == "#btn-copy-debug":
        expect(page.locator("#copy-debug-status")).to_contain_text("Select the text below")


def test_standard_mode_copies_the_same_in_plain_words(twin, servers):
    robot, brain, _ = servers
    page = twin(robot, brain, engineer=False, tab="settings")
    info = json.loads(copied(page))
    assert info["twin"]["mode"] == "standard", info["twin"]
    assert info["robot"]["health"] == "ok" and info["autopilot"]["health"] == "ok", info
    assert {"mission", "last_refusal", "log", "errors"} <= set(info), sorted(info)
    expect(page.locator("#copy-debug-status")).to_contain_text("No access codes, maps or pictures")
    panel = page.locator("#btn-copy-debug").locator("xpath=ancestor::div[contains(@class,'panel')]")
    text = panel.inner_text()
    assert jargon_hits(text) == [], (jargon_hits(text), text)
    assert not page.locator("#eng-result").is_visible()
