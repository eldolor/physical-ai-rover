# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_ui_lab.py

3.132 Stage 4: the Lab console -- the walks console and the metrics console
as one page (control/lab.html), in a real browser at a 390 px phone width.
Each test pins one of the stage's criteria
(`docs/plans/ros-alignment/3.132-ux-redesign.md`) and was seen to fail on
`dev` before the page was built. Routes are stubbed as in
`tests/test_ui_admin.py`, so nothing here makes a paid call.
"""

import json
import os
import time

import pytest

from tests.conftest import TAP_MIN_PX
from tests.test_ui_admin import (  # noqa: F401  (fixtures)
    MODELS, PHONE, WALKS, admin_server, browser, confirm, open_metrics)

sync_api = pytest.importorskip("playwright.sync_api")

PAID = ("/evaluation", "/evaluate", "/replay")
UNSCORED = "red-backpack-qwen3-vl-235b-a22b-20260830-104120"
ESTIMATE = {"walk": "w", "action": "score", "calls": 12, "navigate_calls": 0,
            "judge_calls": 12, "judge_enabled": True, "upper_bound": False,
            "model_id": None, "judge_model_id": "us.anthropic.claude-opus-4-5-20251101-v1:0",
            "tokens_per_call": {"input": 1700, "output": 100, "recorded": False},
            "usd": 0.1452}


def _json(route, body, status=200):
    route.fulfill(status=status, content_type="application/json", body=json.dumps(body))


def _walks(**unscored):
    """WALKS with its second walk finished and not scored -- the walk that
    opening the console used to score by itself."""
    walks = json.loads(json.dumps(WALKS))
    walks["walks"][1].update(eval=None, finished=True, **unscored)
    return walks


def _lab(browser, admin_server, *, walks=None, path="/admin", secret="test", estimate=ESTIMATE,
         viewport=PHONE, routes=()):
    context = browser.new_context(viewport=viewport)
    if secret is not None:
        context.add_init_script(
            '(() => { try { localStorage.setItem("vp_admin_secret", %s); } catch (e) {} })();'
            % json.dumps(secret))
    page = context.new_page()
    requests = []
    page.on("request", lambda r: requests.append(r.method + " " + r.url))
    walks = walks or _walks()
    page.route("**/recording/models", lambda r: _json(r, MODELS))
    page.route("**/recording/walks", lambda r: _json(r, walks))
    page.route("**/recording/summary", lambda r: _json(r, {"rows": []}))
    page.route("**/stats", lambda r: _json(r, {"walks": 2, "frames": 53, "bytes": 1}))
    page.route("**/estimate*", lambda r: (
        _json(r, estimate) if isinstance(estimate, dict) else _json(r, {"detail": "x"}, 500)))
    page.route("**/metrics/summary*", lambda r: _json(r, {"runs": [], "days": 14}))
    for pattern, handler in routes:
        page.route(pattern, handler)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(admin_server + path, wait_until="load")
    return page, requests, errors


def _paid(requests):
    return [r for r in requests if any(r.split("?")[0].endswith(p) for p in PAID)]


# ---------- criteria 4 and 5: nothing paid without a click and a confirm ----------


def test_opening_the_console_spends_nothing(browser, admin_server):
    """Criterion 4. Red on dev: the console scored every finished, unscored
    walk on opening (a paid judge run each, Stage 0's M6 = 1)."""
    page, requests, errors = _lab(browser, admin_server)
    page.wait_for_selector(".walk", timeout=10_000)
    page.wait_for_timeout(2500)
    assert _paid(requests) == []
    sync_api.expect(page.locator("#pending-bar")).to_contain_text("1 finished walk")
    sync_api.expect(page.locator(".walk", has_text=UNSCORED).locator(".score-badge")).to_have_text(
        "not scored")
    assert errors == []
    page.context.close()


def test_score_them_asks_with_the_cost_and_cancel_sends_nothing(browser, admin_server):
    page, requests, _ = _lab(browser, admin_server, routes=[
        ("**/evaluation", lambda r: _json(r, {"score": 44, "verdict": "mixed", "flags": []}))])
    page.wait_for_selector(".walk", timeout=10_000)
    page.click("#btn-score-pending")
    body = page.locator("#confirm-body")
    sync_api.expect(body).to_contain_text("12 paid calls")
    sync_api.expect(body).to_contain_text("$0.15")
    page.click("#confirm-cancel")
    page.wait_for_timeout(500)
    assert _paid(requests) == []
    page.click("#btn-score-pending")
    confirm(page)
    sync_api.expect(page.locator(".walk", has_text=UNSCORED).locator(".score-badge")).to_contain_text("44")
    assert len([r for r in _paid(requests) if UNSCORED in r]) == 1
    page.context.close()


@pytest.mark.parametrize("walk,label", [(UNSCORED, "Evaluate"), (WALKS["walks"][0]["walk"], "Re-score")])
def test_score_and_rescore_ask_first(browser, admin_server, walk, label):
    posted = []

    def evaluate(route):
        posted.append(route.request.url)
        _json(route, {"score": 51, "verdict": "mixed", "flags": []})

    page, requests, _ = _lab(browser, admin_server, routes=[("**/evaluate", evaluate)])
    row = page.locator(".walk", has_text=walk)
    row.locator("button", has_text=label).click()
    sync_api.expect(page.locator("#confirm-title")).to_contain_text("Score this walk")
    sync_api.expect(page.locator("#confirm-body")).to_contain_text(walk)
    page.click("#confirm-cancel")
    page.wait_for_timeout(400)
    assert posted == []
    row.locator("button", has_text=label).click()
    confirm(page)
    sync_api.expect(row.locator(".score-badge")).to_contain_text("51")
    assert len(posted) == 1
    page.context.close()


def test_a_replay_pick_asks_first(browser, admin_server):
    """Red on dev: the replay started the moment the pick changed."""
    sent = []
    est = dict(ESTIMATE, action="replay", calls=26, navigate_calls=14, judge_calls=12,
               upper_bound=True, model_id=MODELS["models"][2]["id"], usd=None)
    page, requests, _ = _lab(browser, admin_server, estimate=est, routes=[
        ("**/replays", lambda r: _json(r, {"replays": []})),
        ("**/replay", lambda r: (sent.append(r.request.url), _json(r, {
            "model_id": MODELS["models"][2]["id"], "prompt_variant": "default", "score": 30,
            "verdict": "poor", "agreement": 0.4, "errors": 0, "flags": []}))),
    ])
    sel = page.locator(".replay-select").first
    sync_api.expect(sel.locator("option")).to_have_count(len(MODELS["models"]) + 1)
    sel.select_option(MODELS["models"][2]["id"] + "|default")
    body = page.locator("#confirm-body")
    sync_api.expect(body).to_contain_text("Up to 26 paid calls")
    sync_api.expect(body).to_contain_text("Price unknown")
    page.click("#confirm-cancel")
    page.wait_for_timeout(400)
    assert sent == []
    sel.select_option(MODELS["models"][2]["id"] + "|default")
    confirm(page)
    sync_api.expect(page.locator(".walk").first).to_contain_text("score 30")
    assert len(sent) == 1
    page.context.close()


def test_an_estimate_that_fails_still_asks(browser, admin_server):
    """The estimate is advice; when it cannot be had the confirm says so and
    still waits for a person."""
    posted = []
    page, _, _ = _lab(browser, admin_server, estimate=None, routes=[
        ("**/evaluate", lambda r: (posted.append(1), _json(r, {"score": 1})))])
    page.locator(".walk", has_text=UNSCORED).locator("button", has_text="Evaluate").click()
    sync_api.expect(page.locator("#confirm-body")).to_contain_text("could not be worked out")
    page.wait_for_timeout(300)
    assert posted == []
    page.context.close()


def test_a_newer_question_replaces_an_older_one_and_stays(browser, admin_server):
    """Both reviews of Stage 4: replacing an open question closed the dialog,
    and the close event, firing later, cancelled the newer question too."""
    page, _, _ = _lab(browser, admin_server)
    page.wait_for_selector(".walk", timeout=10_000)
    page.evaluate("""() => {
      window.__answers = [];
      Lab.confirm("first", ["a"]).then(a => window.__answers.push(["first", a]));
      Lab.confirm("second", ["b"]).then(a => window.__answers.push(["second", a]));
    }""")
    page.wait_for_timeout(400)
    sync_api.expect(page.locator("#confirm")).to_be_visible()
    sync_api.expect(page.locator("#confirm-title")).to_have_text("second")
    assert page.evaluate("window.__answers") == [["first", False]]
    page.click("#confirm-ok")
    assert page.evaluate("window.__answers") == [["first", False], ["second", True]]
    page.context.close()


def test_a_second_click_while_the_estimate_loads_asks_once(browser, admin_server):
    """Review of Stage 4: nothing marked Evaluate busy while its estimate
    was out, so a second click raced a second question for the dialog."""
    held, posted = [], []
    page, _, _ = _lab(browser, admin_server, routes=[
        ("**/estimate*", lambda r: held.append(r)),
        ("**/evaluate", lambda r: (posted.append(1), _json(r, {"score": 5, "verdict": "poor", "flags": []}))),
    ])
    btn = page.locator(".walk", has_text=UNSCORED).locator("button", has_text="Evaluate")
    btn.click()
    sync_api.expect(btn).to_be_disabled()
    btn.click(force=True)
    page.wait_for_timeout(300)
    assert len(held) == 1
    _json(held[0], ESTIMATE)
    sync_api.expect(page.locator("#confirm")).to_be_visible()
    page.wait_for_timeout(400)
    sync_api.expect(page.locator("#confirm")).to_be_visible()
    confirm(page)
    sync_api.expect(page.locator(".walk", has_text=UNSCORED).locator(".score-badge")).to_contain_text("5")
    assert posted == [1]
    page.context.close()


def test_a_free_score_says_why(browser, admin_server):
    """Review of Stage 4: 0 calls read "the judge is off" even with it on."""
    est = dict(ESTIMATE, calls=0, judge_calls=0, usd=0.0)
    page, _, _ = _lab(browser, admin_server, estimate=est)
    page.locator(".walk", has_text=UNSCORED).locator("button", has_text="Evaluate").click()
    sync_api.expect(page.locator("#confirm-body")).to_contain_text("no frame here for the judge")
    page.context.close()


# ---------- criterion 3: one secret ----------


def test_a_secret_saved_by_the_metrics_console_connects_both_tabs(browser, admin_server):
    context = browser.new_context(viewport=PHONE)
    context.add_init_script(
        '(() => { try { localStorage.setItem("vp_metrics_secret", "m-secret"); } catch (e) {} })();')
    page = context.new_page()
    seen = []

    def walks(route):
        if route.request.headers.get("x-app-secret") == "m-secret":
            _json(route, WALKS)
        else:
            _json(route, {"detail": "Missing or invalid x-app-secret header."}, 401)

    def summary(route):
        seen.append(route.request.headers.get("x-app-secret"))
        _json(route, {"runs": [], "days": 14})

    page.route("**/recording/walks", walks)
    page.route("**/recording/models", lambda r: _json(r, MODELS))
    page.route("**/recording/summary", lambda r: _json(r, {"rows": []}))
    page.route("**/stats", lambda r: _json(r, {"walks": 2}))
    page.route("**/metrics/summary*", summary)
    page.goto(admin_server + "/admin")
    sync_api.expect(page.locator(".walk")).to_have_count(len(WALKS["walks"]))
    page.click("#tab-metrics")
    sync_api.expect(page.locator("#runs")).to_contain_text("No runs")
    assert seen == ["m-secret"]
    assert page.evaluate("localStorage.getItem('vp_admin_secret')") == "m-secret"
    context.close()


def test_a_pasted_secret_line_is_cleaned(browser, admin_server):
    page, _, _ = _lab(browser, admin_server, secret=None)
    page.fill("#secret", 'WALKS_SECRET="abc123"\n')
    page.click("#btn-connect")
    sync_api.expect(page.locator("#secret")).to_have_value("abc123")
    page.context.close()


def test_each_old_address_opens_its_own_tab(browser, admin_server):
    page, _, _ = _lab(browser, admin_server, path="/metrics")
    sync_api.expect(page.locator("#tab-metrics")).to_have_attribute("aria-selected", "true")
    sync_api.expect(page.locator("#panel-walks")).to_be_hidden()
    page.goto(admin_server + "/admin")
    sync_api.expect(page.locator("#tab-walks")).to_have_attribute("aria-selected", "true")
    sync_api.expect(page.locator("#panel-metrics")).to_be_hidden()
    page.context.close()


# ---------- criterion 9: the Stage 0 bugs ----------


def _frames_route(name, n=2):
    return (f"**/recording/walks/{name}", lambda r: _json(r, {
        "walk": name, "frames": [{"file": f"frame-{i:04d}.jpg", "bytes": 1000} for i in range(n)],
        "entries": [{"seq": i, "file": f"frame-{i:04d}.jpg", "navigate": {"action": "FORWARD"}}
                    for i in range(n)]}))


def test_typing_in_the_search_keeps_an_open_walk_open(browser, admin_server):
    """Red on dev: every keystroke rebuilt the rows, and an open walk closed."""
    name = WALKS["walks"][0]["walk"]
    page, _, _ = _lab(browser, admin_server, routes=[
        _frames_route(name),
        ("**/frames/*", lambda r: r.fulfill(status=200, content_type="image/jpeg", body=b"\xff\xd8\xff\xd9")),
    ])
    page.locator(".walk-name", has_text=name).click()
    sync_api.expect(page.locator(".frame")).to_have_count(2)
    page.fill("#search", "red-back")
    sync_api.expect(page.locator(".frame")).to_have_count(2)
    sync_api.expect(page.locator(".walk", has_text=name).locator(".walk-head-main")).to_have_attribute(
        "aria-expanded", "true")
    page.context.close()


def test_a_walks_name_is_a_button_the_keyboard_reaches(browser, admin_server):
    """Red on dev: the name was a div only a mouse could open."""
    name = WALKS["walks"][0]["walk"]
    page, _, _ = _lab(browser, admin_server, routes=[_frames_route(name)])
    head = page.locator(".walk", has_text=name).locator(".walk-head-main")
    sync_api.expect(head).to_have_attribute("aria-expanded", "false")
    assert head.evaluate("el => el.tagName") == "BUTTON"
    head.focus()
    page.keyboard.press("Enter")
    sync_api.expect(page.locator(".frame")).to_have_count(2)
    sync_api.expect(head).to_have_attribute("aria-expanded", "true")
    page.context.close()


def test_metrics_with_no_secret_asks_to_connect_and_shows_no_error(browser, admin_server):
    """Red on dev: a first open showed an error naming WALKS_SECRET."""
    def refuse(route):
        if route.request.headers.get("x-app-secret"):
            _json(route, WALKS)
        else:
            _json(route, {"detail": "Missing or invalid x-app-secret header."}, 401)

    page, _, _ = _lab(browser, admin_server, path="/metrics", secret=None,
                      routes=[("**/recording/walks", refuse),
                              ("**/metrics/summary*", lambda r: _json(r, {"detail": "no"}, 401))])
    sync_api.expect(page.locator("#metrics-prompt")).to_be_visible()
    page.wait_for_timeout(500)
    sync_api.expect(page.locator("#error")).to_be_hidden()
    assert "WALKS_SECRET" not in page.locator("body").inner_text()
    assert "err" not in (page.locator("#conn-status").get_attribute("class") or "")
    page.context.close()


def test_every_walk_control_has_a_name(browser, admin_server):
    page, _, _ = _lab(browser, admin_server)
    page.wait_for_selector(".walk", timeout=10_000)
    for name in (w["walk"] for w in WALKS["walks"]):
        sync_api.expect(page.get_by_role("checkbox", name="Select " + name)).to_have_count(1)
        sync_api.expect(page.get_by_role("combobox", name="Label for " + name)).to_have_count(1)
        sync_api.expect(page.get_by_role("combobox", name="Replay " + name, exact=False)).to_have_count(1)
    for sel in ("#search", "#sort", "#filter-label", "#filter-score", "#secret"):
        assert page.locator(sel).evaluate(
            "el => !!(el.labels && el.labels.length) || !!el.getAttribute('aria-label')"), sel
    page.context.close()


# ---------- criterion 10: the slideshow is a dialog ----------


def test_the_slideshow_keeps_focus_and_gives_it_back(browser, admin_server):
    name = WALKS["walks"][0]["walk"]
    page, _, _ = _lab(browser, admin_server, routes=[
        _frames_route(name),
        ("**/frames/*", lambda r: r.fulfill(status=200, content_type="image/jpeg", body=b"\xff\xd8\xff\xd9")),
    ])
    page.locator(".walk-name", has_text=name).click()
    opener = page.locator(".frame-open").nth(1)
    opener.click()
    show = page.locator("#slideshow")
    sync_api.expect(show).to_have_attribute("role", "dialog")
    sync_api.expect(show).to_have_attribute("aria-modal", "true")
    inside = "() => document.getElementById('slideshow').contains(document.activeElement)"
    assert page.evaluate(inside)
    for _ in range(8):
        page.keyboard.press("Tab")
        assert page.evaluate(inside)
    page.keyboard.press("Shift+Tab")
    assert page.evaluate(inside)
    page.keyboard.press("Escape")
    sync_api.expect(show).not_to_have_class("slideshow show")
    assert opener.evaluate("el => el === document.activeElement")
    page.context.close()


# ---------- criterion 11: filters ----------


def test_the_walks_filter_by_label_and_by_score(browser, admin_server):
    walks = _walks(label="bad")
    page, _, _ = _lab(browser, admin_server, walks=walks)
    sync_api.expect(page.locator(".walk")).to_have_count(2)
    page.select_option("#filter-score", "unscored")
    sync_api.expect(page.locator(".walk")).to_have_count(1)
    sync_api.expect(page.locator(".walk")).to_contain_text(UNSCORED)
    page.select_option("#filter-score", "")
    page.select_option("#filter-label", "none")
    sync_api.expect(page.locator(".walk")).to_have_count(1)
    sync_api.expect(page.locator(".walk")).to_contain_text(WALKS["walks"][0]["walk"])
    page.select_option("#filter-label", "bad")
    sync_api.expect(page.locator(".walk")).to_contain_text(UNSCORED)
    page.select_option("#filter-label", "good")
    sync_api.expect(page.locator(".walk")).to_have_count(0)
    sync_api.expect(page.locator("#walks")).to_contain_text("No walk matches")
    page.context.close()


# ---------- criterion 8: metrics at phone width ----------


def test_the_runs_are_cards_on_a_phone(browser, admin_server):
    """Red on dev: the table scrolled sideways inside its own region."""
    runs = [{"run_id": f"r{i}", "finished_at": 1760000000 + i, "policy": "tiered",
             "outcome": "found", "steps": 30, "target_object": "red backpack",
             "git_revision": "0123456789", "config": {"tier_cold_search_after": 6,
                                                      "tier_local_vlm_url": "http://127.0.0.1:8005"},
             "stats": {"cloud_ms": {"n": 4, "p50": 2100, "p90": 3300, "p99": 3900},
                       "perception_ms": {"p50": 61}, "cloud_calls": 4, "frames": 30}}
            for i in range(3)]
    page = open_metrics(browser, admin_server, lambda r: _json(r, {"runs": runs, "days": 14}))
    sync_api.expect(page.locator("td .pill")).to_have_count(3, timeout=5000)
    wrap = page.locator("#runs-wrap")
    assert wrap.evaluate("el => el.scrollWidth - el.clientWidth") <= 1
    overflow = page.evaluate(
        "() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 1
    cell = page.locator("#runs td[data-label='Config']").first
    box = cell.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= PHONE["width"] + 1, box
    label = cell.evaluate("el => getComputedStyle(el, '::before').content")
    assert "Config" in label, label
    page.context.close()


def _contrast(rgb_a, rgb_b):
    def lum(rgb):
        c = [x / 255 for x in rgb]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    lo, hi = sorted([lum(rgb_a), lum(rgb_b)])
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_a_walks_details_stay_readable_under_the_pointer(browser, admin_server, scheme):
    """Red before the fix: the Stage 4 harness found the grey details line
    at 4.2:1 on the hover background of a walk just opened (a phone keeps
    the hover after a tap). AA asks 4.5:1 for text this size."""
    name = WALKS["walks"][0]["walk"]
    page, _, _ = _lab(browser, admin_server, routes=[_frames_route(name)])
    page.emulate_media(color_scheme=scheme)
    head = page.locator(".walk", has_text=name).locator(".walk-head-main")
    head.click()
    sync_api.expect(page.locator(".frame")).to_have_count(2)
    head.hover()
    page.wait_for_timeout(300)  # any background transition
    fg, bg = head.evaluate("""el => {
        const rgb = s => s.match(/\\d+(\\.\\d+)?/g).slice(0, 3).map(Number);
        return [rgb(getComputedStyle(el.querySelector('.walk-meta')).color),
                rgb(getComputedStyle(el).backgroundColor)];
    }""")
    assert _contrast(fg, bg) >= 4.5, (scheme, fg, bg)
    page.context.close()


# ---------- 3.330: the Evaluations tab ----------

EVALUATIONS = {"location": "s3://bucket/evaluations/", "truncated": False, "objects": [
    {"key": "evaluations/mujoco-3329/videos/drake/board.mp4", "folder": "evaluations/mujoco-3329/videos/drake",
     "name": "board.mp4", "size": 2400000, "modified": 1764800000, "kind": "video"},
    {"key": "evaluations/mujoco-3329/videos/drake/meshcat-board.html",
     "folder": "evaluations/mujoco-3329/videos/drake", "name": "meshcat-board.html",
     "size": 900000, "modified": 1764800000, "kind": "page"},
    {"key": "evaluations/inventory-namers-2026-10-10/full-res/frame1.jpg",
     "folder": "evaluations/inventory-namers-2026-10-10/full-res", "name": "frame1.jpg",
     "size": 259047, "modified": 1760088166, "kind": "image"},
]}


def _evaluation_routes(admin_server, asked):
    def link(route):
        key = route.request.url.split("key=", 1)[1]
        asked.append(key)
        _json(route, {"url": admin_server + "/health?obj=" + key, "expires_in": 900})
    return [("**/recording/evaluations", lambda r: _json(r, EVALUATIONS)),
            ("**/recording/evaluations/url*", link)]


def test_the_evaluations_tab_lists_by_folder_and_fetches_nothing_before_it_opens(
        browser, admin_server):
    """3.330 criterion 5. Red on dev: the console had no Evaluations tab."""
    asked = []
    page, requests, errors = _lab(browser, admin_server,
                                  routes=_evaluation_routes(admin_server, asked))
    sync_api.expect(page.locator("#conn-status")).to_have_text("Connected.")
    assert not [r for r in requests if "/recording/evaluations" in r]
    page.locator("#tab-evaluations").click()
    sync_api.expect(page.locator(".ev-folder")).to_have_count(2)
    # Newest folder first, and open.
    first = page.locator(".ev-folder").first
    sync_api.expect(first.locator(".ev-folder-name")).to_have_text("mujoco-3329/videos/drake")
    assert first.evaluate("el => el.open")
    sync_api.expect(page.locator("#ev-stats")).to_contain_text("3 file(s)")
    assert asked == []                                   # listing mints no link
    assert errors == []
    page.context.close()


def test_folders_with_something_to_watch_come_before_newer_raw_data(browser, admin_server):
    """3.330.C. Red before it: 3.329's result JSON, uploaded after its
    videos, became the newest folder, so the tab opened a folder of JSON
    and the videos sat closed below it (the user, 2026-12-04)."""
    listing = dict(EVALUATIONS, objects=EVALUATIONS["objects"] + [
        {"key": "evaluations/mujoco-3329/results/mujoco/k1.json",
         "folder": "evaluations/mujoco-3329/results/mujoco", "name": "k1.json",
         "size": 600, "modified": 1764900000, "kind": "text"}])
    asked = []
    routes = _evaluation_routes(admin_server, asked)
    routes[0] = ("**/recording/evaluations", lambda r: _json(r, listing))
    page, _, errors = _lab(browser, admin_server, path="/admin#evaluations", routes=routes)
    names = page.locator(".ev-folder-name")
    sync_api.expect(names).to_have_count(3)
    # Media first (newest of those first), raw data last; only the first open.
    assert names.all_inner_texts() == ["mujoco-3329/videos/drake",
                                       "inventory-namers-2026-10-10/full-res",
                                       "mujoco-3329/results/mujoco"]
    assert page.locator(".ev-folder").evaluate_all("els => els.map(e => e.open)") == [
        True, False, False]
    assert errors == []
    page.context.close()


def test_a_video_plays_in_place_from_a_fresh_link(browser, admin_server):
    """3.330 criterion 5: tapping Play asks for that object's link and puts
    a <video> with it in the row."""
    asked = []
    page, _, errors = _lab(browser, admin_server, path="/admin#evaluations",
                           routes=_evaluation_routes(admin_server, asked))
    row = page.locator(".ev-item", has_text="board.mp4")
    row.get_by_role("button", name="Play").click()
    video = row.locator("video")
    sync_api.expect(video).to_have_count(1)
    key = "evaluations%2Fmujoco-3329%2Fvideos%2Fdrake%2Fboard.mp4"
    assert asked[0] == key
    assert video.get_attribute("src").endswith("obj=" + key)
    # The stub's link is not a video, so the player errors: as with an
    # expired link it asks for one fresh link, once, never in a loop. 3.385:
    # wait for the second request (up to 5 s; it came 52-132 ms after the first
    # on the Jetson, but the board suite once missed a fixed 1,500 ms wait),
    # then hold 1,500 ms more: still exactly two.
    deadline = time.monotonic() + 5.0
    while len(asked) < 2 and time.monotonic() < deadline:
        page.wait_for_timeout(50)       # route handlers run while Playwright waits
    assert asked == [key, key], asked
    page.wait_for_timeout(1500)
    assert asked == [key, key], asked
    assert errors == []
    page.context.close()


def test_an_html_replay_opens_in_a_new_tab(browser, admin_server):
    """3.330 criterion 5: a Meshcat page is not put inside the console."""
    asked = []
    page, _, _ = _lab(browser, admin_server, path="/admin#evaluations",
                      routes=_evaluation_routes(admin_server, asked))
    row = page.locator(".ev-item", has_text="meshcat-board.html")
    with page.context.expect_page() as new:
        row.get_by_role("button", name="Open").click()
    tab = new.value
    tab.wait_for_url("**/health?obj=*")
    assert "meshcat-board.html" in tab.url
    assert row.locator("video, iframe").count() == 0
    page.context.close()


def test_the_evaluations_tab_fits_a_phone(browser, admin_server, tmp_path):
    """3.330 criteria 5 and 6: no sideways scroll with a folder open and a
    video in place; the screenshot is criterion 6's evidence."""
    asked = []
    page, _, _ = _lab(browser, admin_server, path="/admin#evaluations",
                      routes=_evaluation_routes(admin_server, asked))
    page.locator(".ev-item", has_text="board.mp4").get_by_role("button", name="Play").click()
    sync_api.expect(page.locator(".ev-view video")).to_have_count(1)
    overflow = page.evaluate(
        "() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 1
    page.screenshot(path=str(tmp_path / "evaluations-tab.png"), full_page=True)
    page.context.close()


# ---------- 3.373.E, criterion C6: a mission's judges, kept apart ----------

MISSION = "20261223T223016.088462Z-red_backpack"       # made up; no record is read
OPUS, ASTRA = "us.anthropic.claude-opus-5-5", "us.openai.gpt-6-astra"
JUDGE_CHOICES = [{"id": OPUS, "label": "Claude Opus 5.5"}, {"id": ASTRA, "label": "GPT-6 Astra"}]


def _judge(model, said, **kw):
    """One model's record: `said` is its answer per step, None where it gave none."""
    steps = [{"seq": 10 * i, "file": f"frame-{i:04d}.jpg", "action": "RIGHT",
              **({"error": "ReadTimeoutError"} if s is None else
                 {"sensible": s, "better_action": None, "why": f"step {i} by {model[-5:]}"})}
             for i, s in enumerate(said)]
    whole = None not in said
    score = round(100 * sum(said) / len(said)) if whole else None
    return {"version": 1, "model_id": model, "asked": len(said),
            "answered": sum(s is not None for s in said), "sensible": sum(bool(s) for s in said),
            "score": score, "verdict": None if score is None else "good" if score >= 70 else
            "mixed" if score >= 45 else "poor", "sample": [s["seq"] for s in steps],
            "steps": steps, "stale": False, "judged_at": 1.0, **kw}


def _mission_state(*judges, agreement=(), **kw):
    return {"mission": MISSION, "steps": 8, "judge_enabled": True, "choices": JUDGE_CHOICES,
            "card": {"score": 91, "verdict": "good", "not_scored": None, "basis": "no-judge"},
            "judges": list(judges), "agreement": list(agreement), **kw}


def _estimate_of(model, usd):
    return {"action": "judge", "calls": 8, "navigate_calls": 0, "judge_calls": 8,
            "judge_enabled": True, "upper_bound": False, "model_id": None,
            "judge_model_id": model, "usd": usd}


BOTH = (_judge(OPUS, [True] * 6 + [False] * 2), _judge(ASTRA, [True] * 3 + [False] * 5))
AGREED = {"models": [OPUS, ASTRA], "compared": 8, "agreed": 5, "both_sensible": 3,
          "both_not": 2, "share": 0.625}


def _judges_card(browser, admin_server, state, *, answer=None, posted=None):
    """The card drawn in an element of its own, as 3.373.G will place it."""
    current = {"state": state}

    def judges(route):
        if route.request.method == "GET":
            return _json(route, current["state"])
        posted.append(route.request.post_data_json)
        return answer(route, current)

    page, requests, errors = _lab(browser, admin_server, routes=[
        ("**/recording/missions/*/judges", judges),
        ("**/recording/missions/*/judges/estimate?*", lambda r: _json(r, {
            "mission": MISSION, "steps": 8, "calls": 16,
            "estimates": [_estimate_of(OPUS, 0.19), _estimate_of(ASTRA, 0.475)]}))])
    page.wait_for_selector(".walk", timeout=10_000)
    page.evaluate("""(id) => {
      const el = document.createElement("section");
      el.className = "panel"; el.id = "judged";
      document.querySelector("#panel-walks").prepend(el);
      Lab.missionJudges(el, id);
    }""", MISSION)
    card = page.locator("#judged")
    sync_api.expect(card).to_contain_text("no model", timeout=10_000)
    return page, card, requests, errors


def _pick_both_and_ask(card):
    card.locator(f"input[value='{OPUS}']").check()
    card.locator(f"input[value='{ASTRA}']").check()
    card.locator(".btn-judge").click()


def test_mission_judges_name_models_calls_and_cost_and_cancel_spends_nothing(browser, admin_server):
    """C6: the cost was named before the call, and Cancel spent nothing."""
    posted = []

    def answer(route, current):
        current["state"] = _mission_state(*BOTH, agreement=[AGREED])
        _json(route, current["state"])

    page, card, requests, errors = _judges_card(browser, admin_server, _mission_state(),
                                                answer=answer, posted=posted)
    assert card.locator(".btn-judge").is_disabled()      # nothing picked
    _pick_both_and_ask(card)
    body = page.locator("#confirm-body")
    sync_api.expect(body).to_contain_text(
        "16 paid calls: 8 to the judge (opus-5-5), 8 to the judge (gpt-6-astra)")
    sync_api.expect(body).to_contain_text("$0.67")
    page.click("#confirm-cancel")
    page.wait_for_timeout(500)
    assert posted == [] and not [r for r in requests if r.startswith("POST")]
    sync_api.expect(card.locator(".judge-row")).to_have_count(0)

    _pick_both_and_ask(card)
    confirm(page)
    sync_api.expect(card.locator(".judge-row")).to_have_count(2)
    assert posted == [{"model_ids": [OPUS, ASTRA], "calls": 16}]
    assert errors == []
    page.context.close()


def test_mission_judges_scores_stay_apart_beside_the_no_model_score(browser, admin_server):
    """C6: each score is shown apart, and the agreement is shown."""
    page, card, _, errors = _judges_card(
        browser, admin_server, _mission_state(*BOTH, agreement=[AGREED]))
    rows = card.locator(".judge-row")
    sync_api.expect(rows).to_have_count(2)
    sync_api.expect(rows.nth(0)).to_contain_text("opus-5-5")
    sync_api.expect(rows.nth(0).locator(".score-badge")).to_have_text("75 good")
    sync_api.expect(rows.nth(1)).to_contain_text("gpt-6-astra")
    sync_api.expect(rows.nth(1).locator(".score-badge")).to_have_text("38 poor")
    sync_api.expect(card.locator(".no-model-row .score-badge")).to_have_text("91 good")
    sync_api.expect(card.locator(".agreement-line")).to_have_text(
        "opus-5-5 and gpt-6-astra agreed on 5 of 8 steps (63%): both sensible on 3, both not on 2.")
    # The mean of the two (56) is nobody's score.
    assert "56" not in card.inner_text()
    assert page.evaluate("document.documentElement.scrollWidth") <= PHONE["width"]
    for i in range(card.locator("button:visible, summary:visible, input:visible").count()):
        box = card.locator("button:visible, summary:visible, input:visible").nth(i).bounding_box()
        assert box["height"] >= TAP_MIN_PX, box
    shot = os.environ.get("PICAR_SHOT_DIR")
    if shot:
        rows.nth(1).locator("summary").click()
        card.screenshot(path=os.path.join(shot, "3373e-judges-390.png"))
    assert errors == []
    page.context.close()


def test_the_pick_says_ask_again_beside_a_score_that_exists(browser, admin_server):
    """An unticked model and a grey "Judge" beside its own score read as if
    it had not been asked."""
    page, card, _, _ = _judges_card(browser, admin_server, _mission_state(BOTH[0]))
    sync_api.expect(card.locator(".judge-ask")).to_have_text("Ask again, or ask another model")
    choices, button = card.locator(".judge-choice"), card.locator(".btn-judge")
    sync_api.expect(choices.nth(0)).to_contain_text("Claude Opus 5.5: asked above, tick to ask again")
    sync_api.expect(choices.nth(1)).not_to_contain_text("asked above")
    sync_api.expect(button).to_have_text("Tick a model to ask")
    card.locator(f"input[value='{OPUS}']").check()
    sync_api.expect(button).to_have_text("Judge again…")
    button.click()
    replaced = "A full new answer replaces the score of opus-5-5."
    sync_api.expect(page.locator("#confirm-body")).to_contain_text(replaced)
    page.click("#confirm-cancel")
    card.locator(f"input[value='{ASTRA}']").check()
    sync_api.expect(button).to_have_text("Judge…")
    page.context.close()
    page, card, _, _ = _judges_card(browser, admin_server, _mission_state())
    sync_api.expect(card.locator(".judge-ask")).to_have_text("Ask a model to judge")
    page.context.close()


def test_a_mission_judge_that_missed_steps_shows_no_score(browser, admin_server):
    """A model that fails or answers for some steps is shown as that."""
    some = _judge(OPUS, [True] * 5 + [None] * 3)
    none = _judge(ASTRA, [None] * 8)
    page, card, _, _ = _judges_card(browser, admin_server, _mission_state(some, none, agreement=[
        {"models": [OPUS, ASTRA], "compared": 0, "agreed": 0, "both_sensible": 0, "both_not": 0,
         "share": None, "why": "no step answered by both"}]))
    rows = card.locator(".judge-row")
    sync_api.expect(rows.nth(0).locator(".score-badge")).to_have_text("no score")
    sync_api.expect(rows.nth(0)).to_contain_text("answered 5 of 8 steps")
    sync_api.expect(rows.nth(1)).to_contain_text("answered 0 of 8 steps")
    sync_api.expect(rows.nth(1)).to_contain_text("ReadTimeoutError")
    sync_api.expect(card.locator(".agreement-line")).to_contain_text("no step answered by both")
    page.context.close()


def test_a_lost_answer_waits_for_the_stored_one_and_does_not_ask_again(browser, admin_server):
    """The gateway gives up at 30 s and the calls go on: the card waits for
    the stored files, so a person is not led to pay twice."""
    posted = []

    def answer(route, current):
        route.fulfill(status=504, content_type="application/json", body="{}")
        new = [dict(j, judged_at=2.0) for j in BOTH]
        current["state"] = _mission_state(*new, agreement=[AGREED])

    page, card, _, _ = _judges_card(browser, admin_server, _mission_state(*BOTH, agreement=[AGREED]),
                                    answer=answer, posted=posted)
    page.evaluate("window.LAB_JUDGE_POLL_MS = 200")
    _pick_both_and_ask(card)
    confirm(page)
    sync_api.expect(card.locator(".status")).to_contain_text("Judged")
    sync_api.expect(card.locator(".judge-row")).to_have_count(2)
    assert len(posted) == 1
    page.context.close()


def test_a_lost_answer_that_stored_one_model_shows_that_one(browser, admin_server):
    """Found by the bug pass: the stored model stayed hidden, so a person
    could pay for it again."""
    posted = []

    def answer(route, current):
        route.fulfill(status=504, content_type="application/json", body="{}")
        current["state"] = _mission_state(BOTH[0])

    page, card, requests, _ = _judges_card(browser, admin_server, _mission_state(), answer=answer, posted=posted)
    reads = []

    def flaky(route):                    # the stored file is seen once, then every read fails
        if route.request.method != "GET" or not posted:
            return route.fallback()
        reads.append(1)
        return route.fallback() if len(reads) == 1 else route.abort()
    page.route("**/recording/missions/*/judges", flaky)
    page.evaluate("() => { window.LAB_JUDGE_POLL_MS = 100; window.LAB_JUDGE_POLL_FOR_MS = 400; }")
    _pick_both_and_ask(card)
    confirm(page)
    sync_api.expect(card.locator(".status")).to_contain_text("may have been made and billed")
    sync_api.expect(card.locator(".judge-row")).to_have_count(1)
    sync_api.expect(card.locator(f"input[value='{OPUS}']")).not_to_be_checked()
    sync_api.expect(card.locator(f"input[value='{ASTRA}']")).to_be_checked()
    assert len(posted) == 1 and len(reads) > 1
    page.context.close()


def test_a_refused_judge_request_says_why(browser, admin_server):
    page, card, _, _ = _judges_card(
        browser, admin_server, _mission_state(), posted=[],
        answer=lambda route, _: _json(route, {"detail": "This would make 14 calls, not the 16 "
                                                        "confirmed. Ask again."}, 409))
    _pick_both_and_ask(card)
    confirm(page)
    sync_api.expect(card.locator(".status")).to_contain_text("14 calls, not the 16")
    sync_api.expect(card.locator(".btn-judge")).to_be_enabled()
    page.context.close()
