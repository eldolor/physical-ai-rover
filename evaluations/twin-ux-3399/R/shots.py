# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.R's new words at 390 px, deviceScaleFactor 2, light and dark, plain and
Engineer mode. The refusals are the live servers' own; `waiting` is a made one.

    python -m pytest evaluations/twin-ux-3399/R/shots.py -q
"""
from pathlib import Path

import pytest
from playwright import sync_api

from tests import test_ui_twin_status_3399 as status
from tests.test_ui import browser, twin_server  # noqa: F401
from tests.test_ui_stop_mark_3399 import (RECORD, START, Scene, another_phone_stops, expect, home,  # noqa: F401
                                          latch, models, older_brain, runs_on, search, servers)


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("engineer", [False, True], ids=["plain", "engineer"])
@pytest.mark.parametrize("name", ["home-refused", "home-stopped-latched", "home-old-autopilot", "home-waiting",
                                  "record-refused"])
def test_shot(home, servers, monkeypatch, name, engineer, scheme):  # noqa: F811
    monkeypatch.setattr(status, "PHONE", {"width": 390, "height": 740})
    real = sync_api.Browser.new_context
    monkeypatch.setattr(sync_api.Browser, "new_context", lambda self, **k: real(
        self, **{**k, "device_scale_factor": 2, "color_scheme": scheme}))
    via, what = name.split("-", 1)
    s = Scene(lambda *a, **k: home(*a, **{**k, "engineer": engineer}), servers,
              "drive" if via == "record" else "find", hold=what in ("refused", "waiting"))
    page = s.page
    if what == "refused":
        s.tap_start()
        another_phone_stops(s.robot)
        assert s.let_go()[0] == 409
        on = page.locator(".toast").last if via == "home" else s.line
    elif what == "waiting":
        s.tap_start()
        s.start._end(lambda route: route.fulfill(status=503, json={
            "detail": "x", "refused": "waiting", "stop_mark": None}))
        on = page.locator(".toast").last
    elif what == "old-autopilot":
        older_brain(s)
        another_phone_stops(s.robot)
        page.wait_for_timeout(2500)
        s.tap_start(wait=False)
        on = page.locator(".toast").last
    else:
        s.tap_start(wait=False)
        runs_on(page, s.brain, 0.5)
        expect(page.locator(START)).to_have_text("Stop", timeout=10000)
        page.click(START)
        search(page, s.brain, False)
        page.wait_for_timeout(6000)            # the toasts have gone; what stays is the page
        assert latch(s.robot)["by"] == "twin-dpad"
        on = page.locator("#brain-target-row" if engineer else "#mission-card")
    expect(on).to_be_visible(timeout=8000)
    on.scroll_into_view_if_needed()
    page.wait_for_timeout(400)
    page.screenshot(path=str(Path(__file__).parent
                             / f"{name}-{'engineer' if engineer else 'plain'}-{scheme}-390.png"))
    assert page.viewport_size["width"] == 390 and page.evaluate("devicePixelRatio") == 2
