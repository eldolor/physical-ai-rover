# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.T's new lines at 390 px, deviceScaleFactor 2. Chromium's fake camera.

    python -m pytest evaluations/twin-ux-3399/T/shot_lines.py -q
"""
from pathlib import Path

import pytest
from playwright import sync_api

from tests import test_ui_twin_status_3399 as status
from tests.test_ui import browser, twin_server  # noqa: F401
from tests.test_ui_drive_via_brain_3399 import (  # noqa: F401
    START_LIMIT_MS, TAKEN, Held, Late, home, servers, shorten)

expect = sync_api.expect
CLOSE = "() => document.getElementById('btn-guidance-close').click()"


@pytest.mark.parametrize("engineer", [False, True], ids=["standard", "engineer"])
@pytest.mark.parametrize("name", ["home-no-answer", "home-taken-late", "home-no-answer-elsewhere", "record-lost",
                                  "record-waits", "record-robot-moved", "record-robot-moved-stop-failed"])
def test_shot(home, servers, monkeypatch, name, engineer):  # noqa: F811
    monkeypatch.setattr(status, "PHONE", {"width": 390, "height": 740})
    real = sync_api.Browser.new_context
    monkeypatch.setattr(sync_api.Browser, "new_context",
                        lambda self, **k: real(self, **{**k, "device_scale_factor": 2}))
    via, what = name.split("-", 1)
    late = Late(lambda *a, **k: home(*a, **{**k, "engineer": engineer}), servers, "drive" if via == "record" else "home")
    page, on = late.page, None
    if what.startswith(("no-answer", "taken")):
        shorten(page, START_LIMIT_MS, 9000 if "elsewhere" in what else 1500)
        late.tap_start()
        if "elsewhere" in what:
            late.another()
            page.click("#tab-btn-home")
        on = late.line
        expect(on).to_be_visible(timeout=12000)
        if what == "taken-late":
            late.take()
    elif what == "lost":
        late.tap_start()
        late.start.drop()
        on = late.line
        expect(on).to_be_visible(timeout=5000)
    elif what == "waits":
        late.tap_start()
        page.evaluate(CLOSE)
        on = page.locator("#btn-guidance")
    else:
        stop = Held(page, late.brain + "/mission/stop", ask=False, on="failed" in what)
        late.tap_start()
        late.another_robot()
        late.start._end(lambda route: route.fulfill(json=TAKEN))
        if "failed" in what:
            stop.wait()
            stop._end(lambda route: route.fulfill(status=500, json={"detail": "x"}))
        page.click("#tab-btn-record")
        on = page.locator(".toast").last
    on.scroll_into_view_if_needed()
    page.wait_for_timeout(400)
    page.screenshot(path=str(Path(__file__).parent / f"{name}{'-engineer' if engineer else ''}-390.png"))
    assert page.viewport_size["width"] == 390 and page.evaluate("devicePixelRatio") == 2
