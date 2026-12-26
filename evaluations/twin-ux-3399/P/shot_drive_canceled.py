# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.P: Drive via brain canceled because the page turned to another
autopilot, at 390 px, deviceScaleFactor 2. Chromium's fake camera.

    python -m pytest evaluations/twin-ux-3399/P/shot_drive_canceled.py -q
"""
from pathlib import Path

from playwright import sync_api

from tests import test_ui_twin_status_3399 as status
from tests.test_ui import browser, twin_server  # noqa: F401
from tests.test_ui_twin_stuck_3399 import (  # noqa: F401
    Record, _said_canceled, _settings_connect, home, servers)


def test_shot(home, servers, monkeypatch):  # noqa: F811
    monkeypatch.setattr(status, "PHONE", {"width": 390, "height": 740})
    real = sync_api.Browser.new_context
    monkeypatch.setattr(sync_api.Browser, "new_context",
                        lambda self, **k: real(self, **{**k, "device_scale_factor": 2}))
    rec = Record(home, servers)
    url = rec.other("brain")
    rec.tap("first frame")
    _settings_connect(rec.page, "brain", url)
    rec.go_on()
    _said_canceled(rec.page)
    rec.page.wait_for_timeout(400)                 # its fade in
    rec.page.screenshot(path=str(Path(__file__).parent / "drive-canceled-390.png"))
    assert rec.page.viewport_size["width"] == 390 and rec.page.evaluate("devicePixelRatio") == 2
