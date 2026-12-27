# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.Q's new lines at 390 px, deviceScaleFactor 2. Chromium's fake camera.

    python -m pytest evaluations/twin-ux-3399/Q/shot_late_start.py -q
"""
from pathlib import Path

import pytest
from playwright import sync_api

from tests import test_ui_twin_status_3399 as status
from tests.test_ui import browser, twin_server  # noqa: F401
from tests.test_ui_drive_via_brain_3399 import (  # noqa: F401
    LINE, START_LIMIT_MS, TAKEN, Held, Late, home, said, servers, shorten)

expect = sync_api.expect


@pytest.mark.parametrize("name", ["record-no-answer", "record-taken-late", "record-elsewhere",
                                  "record-stop-failed", "home-stop-failed", "home-elsewhere"])
def test_shot(home, servers, monkeypatch, name):  # noqa: F811
    monkeypatch.setattr(status, "PHONE", {"width": 390, "height": 740})
    real = sync_api.Browser.new_context
    monkeypatch.setattr(sync_api.Browser, "new_context",
                        lambda self, **k: real(self, **{**k, "device_scale_factor": 2}))
    via, what = name.split("-", 1)
    late = Late(home, servers, "drive" if via == "record" else "home")
    page = late.page
    if what in ("no-answer", "taken-late"):
        shorten(page, START_LIMIT_MS)
        late.tap_start()
        expect(page.locator(LINE)).to_be_visible(timeout=6000)
        if what == "taken-late":
            late.take()
            expect(page.locator(LINE)).to_contain_text("answered late")
    else:
        stop = Held(page, late.brain + "/mission/stop", ask=False)
        late.tap_start()
        if what == "elsewhere":
            late.another()
            late.start._end(lambda route: route.fulfill(json=TAKEN))
            said(page, "connected to before")
        else:
            late.tap_stop()
            late.start._end(lambda route: route.fulfill(json=TAKEN))
            stop.wait()
            stop._end(lambda route: route.fulfill(status=500, json={"detail": "x"}))
            said(page, "may still be running there")
        page.click(f"#tab-btn-{via}")
    if what in ("no-answer", "taken-late"):
        page.locator(LINE).scroll_into_view_if_needed()
    page.wait_for_timeout(400)
    page.screenshot(path=str(Path(__file__).parent / f"{name}-390.png"))
    assert page.viewport_size["width"] == 390 and page.evaluate("devicePixelRatio") == 2
