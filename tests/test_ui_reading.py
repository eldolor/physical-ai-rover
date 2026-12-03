# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.275: the Drive tab's "What the robot read" under the camera frame, at the
390 px phone viewport. `UI_SHOTS=<dir>` keeps the screenshots."""

import base64
import io
import json
import os
from pathlib import Path
from urllib.parse import parse_qs

import pytest

pytest.importorskip("playwright")
from playwright import sync_api  # noqa: E402

from brain import reading as R  # noqa: E402
from tests.test_perceive import FakeDetector, FakeScorer, det  # noqa: E402
from tests.test_reading_real_3275 import sight_reading  # noqa: E402
from tests.test_ui import TIERED_BRAIN_HEALTH, browser, open_twin, twin_server  # noqa: F401,E402

IDLE = {"running": False, "outcome": None, "job": "find", "policy": "tiered",
        "step": 0, "log_tail": [], "tier": None, "perception": None}


def _jpeg():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (96, 72), (30, 90, 200)).save(buf, "JPEG")
    return buf.getvalue()


def _b64():
    return base64.b64encode(_jpeg()).decode()


def _reading(step, *, age=2.0, state="reading", stale=False, label="mug", perception=None, picture=None):
    return {"state": state, "age_s": age, "stale": stale, "stale_after_s": 10.0, "has_image": True,
            "picture_id": picture or f"p-{step}", "image_jpeg_base64": _b64(),
            "reading": {"step": step, "read_by": "local_vlm",
                        "frame": {"seq": step * 3, "captured_at": 10.0},
                        "perception": perception or {
                            "status": "detected",
                            "candidates": [{"label": label, "confidence": 0.91, "p": 0.82,
                                            "box": [1, 2, 3, 4]}]},
                        "hazards": [{"id": "hazard-4", "label": "sock", "source": "camera"}],
                        "hazard_boxes": [], "says": "a mug ahead",
                        "did": {"action": "FORWARD", "executed": True, "detail": "ok"}}}


def _open(browser, twin_server, payload, *, connect=True):
    page, errors = open_twin(browser, twin_server, engineer=False, tab="settings")
    calls = {"reading": 0, "haves": []}
    box = {"payload": payload, "hang": False, "held": []}

    def stub(route):
        full = route.request.url.split("/brain-stub", 1)[1]
        path, _, query = full.partition("?")
        if path == "/health":
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps(TIERED_BRAIN_HEALTH))
        if path == "/mission/status":
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(IDLE))
        if path == "/mission/reading":
            calls["reading"] += 1
            if box["hang"]:
                box["held"].append(route)           # never answered: a stalled tunnel
                return None
            have = (parse_qs(query).get("have") or [""])[0]
            calls["haves"].append(have)
            answer = dict(box["payload"])
            if have and have == answer.get("picture_id"):
                answer.pop("image_jpeg_base64", None)
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(answer))
        route.fulfill(status=404, content_type="application/json", body='{"detail":"Not Found"}')

    page.route("**/brain-stub/**", stub)
    if connect:
        page.fill("#cfg-brain-url", twin_server + "/brain-stub")
        page.click("#btn-brain-connect")
        page.wait_for_timeout(600)
    page.click('.tab-btn[data-tab="drive"]')
    return page, errors, calls, box


def _shot(page, name):
    out = os.environ.get("UI_SHOTS")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        page.locator("#reading").scroll_into_view_if_needed()
        page.screenshot(path=str(Path(out) / f"twin-3.275-{name}.png"))


def test_a_reading_is_worded_with_its_own_frames_picture(browser, twin_server):
    page, errors, calls, box = _open(browser, twin_server, _reading(5))
    text = page.locator("#reading-text")
    sync_api.expect(text).to_contain_text("mug 82%", timeout=6000)
    sync_api.expect(text).to_contain_text("hazard-4 (sock)")
    sync_api.expect(text).to_contain_text("Then it did: FORWARD")
    img = page.locator("#reading-img")
    sync_api.expect(img).to_be_visible(timeout=5000)
    assert img.get_attribute("src").startswith("data:image/jpeg;base64,")
    assert page.evaluate("() => document.documentElement.scrollWidth") <= 390
    _shot(page, "reading")
    # The picture it holds is not sent again, and stays on screen.
    page.wait_for_timeout(2600)
    assert calls["haves"][-1] == "p-5", calls
    sync_api.expect(img).to_be_visible()
    # A newer reading brings its words and its picture in one answer, even on a
    # repeated step number.
    box["payload"] = _reading(5, label="cup", picture="p-new")
    sync_api.expect(text).to_contain_text("cup 82%", timeout=6000)
    page.wait_for_timeout(2600)
    assert calls["haves"][-1] == "p-new", calls
    assert not errors, errors
    page.context.close()


def test_a_detected_target_with_no_candidate_list_is_still_said(browser, twin_server):
    """Plain explore's sight hands over the verdict, not the detector's crops."""
    page, errors, calls, box = _open(browser, twin_server, _reading(
        2, perception={"status": "detected", "label": "mug", "match_probability": 0.9,
                       "candidates": []}))
    sync_api.expect(page.locator("#reading-text")).to_contain_text("Saw: mug 90%", timeout=6000)
    box["payload"] = _reading(3, perception={"status": "unavailable", "label": "mug",
                                             "reason": "the scorer failed", "candidates": []})
    text = page.locator("#reading-text")
    sync_api.expect(text).to_contain_text("Couldn't check this picture", timeout=6000)
    sync_api.expect(text).not_to_contain_text("nothing that looks like")
    assert not errors, errors
    page.context.close()


def test_plain_explores_real_readings_are_worded(browser, twin_server):
    """The payloads are the brain's own: the real sight over a real pipeline."""
    def answer(reading, n):
        holder = R.ReadingHolder()
        holder.put(reading, _jpeg())
        return dict(holder.view(running=True, ended=False, now_wall=reading["read_at"]),
                    picture_id=f"real-{n}")
    good = sight_reading(FakeDetector([det("backpack")]), FakeScorer({"_default": (0.9, 0.01)}))
    page, errors, calls, box = _open(browser, twin_server, answer(good, 1))
    text = page.locator("#reading-text")
    sync_api.expect(text).to_contain_text("Saw: backpack", timeout=6000)
    box["payload"] = answer(sight_reading(FakeDetector(fail=RuntimeError("cuda gone"))), 2)
    sync_api.expect(text).to_contain_text("Couldn't check this picture", timeout=6000)
    sync_api.expect(text).not_to_contain_text("nothing that looks like")
    sync_api.expect(text).not_to_contain_text("cuda gone")        # Engineer mode's, not an operator's
    assert not errors, errors
    page.context.close()


def test_coming_back_to_drive_does_not_show_an_old_reading_as_fresh(browser, twin_server):
    page, errors, calls, box = _open(browser, twin_server, _reading(5))
    text = page.locator("#reading-text")
    sync_api.expect(text).to_contain_text("mug 82%", timeout=6000)
    page.click('.tab-btn[data-tab="settings"]')
    page.wait_for_timeout(9000)
    box["hang"] = True
    page.click('.tab-btn[data-tab="drive"]')
    page.wait_for_timeout(500)
    assert "mug 82%" not in text.inner_text()
    sync_api.expect(page.locator("#reading-img")).to_be_hidden()
    page.context.close()


def test_unhiding_the_page_does_not_show_an_old_reading_as_fresh(browser, twin_server):
    """A phone locked on Drive and unlocked later: no wait for the next tick."""
    page, errors, calls, box = _open(browser, twin_server, _reading(5))
    text = page.locator("#reading-text")
    sync_api.expect(text).to_contain_text("mug 82%", timeout=6000)
    page.evaluate("""() => { window.__hidden = true;
        Object.defineProperty(document, 'hidden', { configurable: true, get: () => window.__hidden }); }""")
    page.wait_for_timeout(9000)
    box["hang"] = True
    seen = page.evaluate("""() => { window.__hidden = false;
        document.dispatchEvent(new Event('visibilitychange'));
        return document.getElementById('reading-text').innerText; }""")      # in the same task
    assert "mug 82%" not in seen
    page.context.close()


def test_a_reply_to_a_poll_older_than_the_dropped_reading_is_not_drawn(browser, twin_server):
    """Dropping an old reading also drops the poll in flight: its late reply
    carries the old words, and no picture (the page had named it)."""
    page, errors, calls, box = _open(browser, twin_server, _reading(5))
    text = page.locator("#reading-text")
    sync_api.expect(text).to_contain_text("mug 82%", timeout=6000)
    box["hang"] = True
    for _ in range(60):
        if box["held"]:
            break
        page.wait_for_timeout(100)
    # The reading becomes older than the limit while its poll is still young
    # (the page's clock jumps, as a frozen phone's does).
    page.evaluate("""() => { const real = Date.now.bind(Date); Date.now = () => real() + 9000;
        document.dispatchEvent(new Event('visibilitychange')); }""")
    late = _reading(5)
    late.pop("image_jpeg_base64")
    try:
        box["held"][0].fulfill(status=200, content_type="application/json", body=json.dumps(late))
    except Exception:  # noqa: BLE001 -- the page aborted it: that is the fix
        pass
    page.wait_for_timeout(300)
    assert "mug 82%" not in text.inner_text()
    page.context.close()


def test_a_stalled_poll_does_not_leave_the_panel_looking_fresh(browser, twin_server):
    page, errors, calls, box = _open(browser, twin_server, _reading(5))
    text = page.locator("#reading-text")
    sync_api.expect(text).to_contain_text("mug 82%", timeout=6000)
    aborted = []
    page.on("requestfailed", lambda req: aborted.append(req.url) if "/mission/reading" in req.url else None)
    box["hang"] = True
    sync_api.expect(text).to_contain_text("Couldn't get the robot's reading", timeout=14000)
    page.wait_for_timeout(300)
    assert aborted, "the abandoned request was left open"
    sync_api.expect(page.locator("#reading-img")).to_be_hidden()
    box["hang"] = False                                    # and it comes back by itself,
    sync_api.expect(text).to_contain_text("mug 82%", timeout=13000)   # at worst the 8 s limit and a tick
    sync_api.expect(page.locator("#reading-img")).to_be_visible()
    for route in box["held"]:
        try:
            route.abort()
        except Exception:  # noqa: BLE001 -- already gone with its page
            pass
    page.context.close()


def test_a_stale_reading_is_marked_stale(browser, twin_server):
    page, errors, calls, box = _open(browser, twin_server, _reading(5, age=42.0, stale=True))
    sync_api.expect(page.locator("#reading-text")).to_contain_text("Out of date", timeout=6000)
    sync_api.expect(page.locator("#reading")).to_have_class(__import__("re").compile(r"\bstale\b"))
    _shot(page, "stale")
    page.context.close()


def test_nothing_analysing_says_why_and_shows_no_old_picture(browser, twin_server):
    page, errors, calls, box = _open(browser, twin_server, {"state": "none", "reading": None})
    sync_api.expect(page.locator("#reading-text")).to_contain_text("no search is running", timeout=6000)
    sync_api.expect(page.locator("#reading-img")).to_be_hidden()
    _shot(page, "none")
    page.context.close()


def test_no_brain_connected_says_so_and_asks_nothing(browser, twin_server):
    page, errors, calls, box = _open(browser, twin_server, _reading(1), connect=False)
    sync_api.expect(page.locator("#reading-text")).to_contain_text("brain isn't connected", timeout=6000)
    page.wait_for_timeout(2500)
    assert calls["reading"] == 0, calls
    page.context.close()
