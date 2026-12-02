# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.275: the Drive tab's "What the robot read" under the camera frame, at the
390 px phone viewport. `UI_SHOTS=<dir>` keeps the screenshots."""

import io
import json
import os
from pathlib import Path

import pytest

pytest.importorskip("playwright")
from playwright import sync_api  # noqa: E402

from tests.test_ui import TIERED_BRAIN_HEALTH, browser, open_twin, twin_server  # noqa: F401,E402

IDLE = {"running": False, "outcome": None, "job": "find", "policy": "tiered",
        "step": 0, "log_tail": [], "tier": None, "perception": None}


def _jpeg():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (96, 72), (30, 90, 200)).save(buf, "JPEG")
    return buf.getvalue()


def _reading(step, *, age=2.0, state="reading", stale=False, label="mug"):
    return {"state": state, "age_s": age, "stale": stale, "stale_after_s": 10.0, "has_image": True,
            "reading": {"step": step, "read_by": "local_vlm",
                        "frame": {"seq": step * 3, "captured_at": 10.0},
                        "perception": {"status": "detected",
                                       "candidates": [{"label": label, "confidence": 0.91, "p": 0.82,
                                                       "box": [1, 2, 3, 4]}]},
                        "hazards": [{"id": "hazard-4", "label": "sock", "source": "camera"}],
                        "hazard_boxes": [], "says": "a mug ahead",
                        "did": {"action": "FORWARD", "executed": True, "detail": "ok"}}}


def _open(browser, twin_server, payload, *, connect=True):
    page, errors = open_twin(browser, twin_server, engineer=False, tab="settings")
    calls = {"reading": 0, "frames": []}
    box = {"payload": payload}

    def stub(route):
        full = route.request.url.split("/brain-stub", 1)[1]
        path = full.split("?")[0]
        if path == "/health":
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps(TIERED_BRAIN_HEALTH))
        if path == "/mission/status":
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(IDLE))
        if path == "/mission/reading":
            calls["reading"] += 1
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps(box["payload"]))
        if path == "/mission/reading/frame":
            calls["frames"].append(full)
            return route.fulfill(status=200, content_type="image/jpeg", body=_jpeg())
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
    sync_api.expect(page.locator("#reading-img")).to_be_visible(timeout=5000)
    assert calls["frames"] == ["/mission/reading/frame?step=5"], calls
    assert page.evaluate("() => document.documentElement.scrollWidth") <= 390
    _shot(page, "reading")
    # A newer reading brings ITS frame's picture and words together.
    box["payload"] = _reading(6, label="cup")
    sync_api.expect(text).to_contain_text("cup 82%", timeout=6000)
    page.wait_for_timeout(300)
    assert calls["frames"][-1] == "/mission/reading/frame?step=6", calls
    assert not errors, errors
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
    assert calls["reading"] == 0 and calls["frames"] == [], calls
    page.context.close()
