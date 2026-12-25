# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.L: the room names panel's line at 390 px, deviceScaleFactor 2, over
the simulator's `home_first_floor` with no room named.

    python -m pytest evaluations/twin-ux-3399/L/shot_room_hint.py -q
"""
from pathlib import Path

from playwright import sync_api

from tests.test_ui import browser, twin_server  # noqa: F401
from tests.test_ui_room_names import _house, _open, brain  # noqa: F401


def test_shot(browser, twin_server, brain, monkeypatch):  # noqa: F811
    real = sync_api.Browser.new_context
    monkeypatch.setattr(sync_api.Browser, "new_context",
                        lambda self, **k: real(self, **{**k, "device_scale_factor": 2}))
    m = _house()
    page, errors, _ = _open(browser, twin_server, brain(m), m)
    page.click("#btn-rooms")
    sync_api.expect(page.locator("#rooms-list li").first).to_be_visible(timeout=5000)
    page.wait_for_function("() => !document.querySelector('#toast-stack .toast')", timeout=12000)
    page.locator("#rooms-hint").evaluate("el => el.scrollIntoView({block: 'center'})")
    page.screenshot(path=str(Path(__file__).parent / "room-hint-390.png"))
    assert page.viewport_size["width"] == 390 and page.evaluate("devicePixelRatio") == 2
    assert not errors, errors
