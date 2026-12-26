# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.M: a Start canceled because the page turned to another autopilot, at
390 px, deviceScaleFactor 2, over the simulator's house.

    python -m pytest evaluations/twin-ux-3399/M/shot_start_canceled.py -q
"""
from pathlib import Path

from playwright import sync_api

from tests import test_ui_twin_status_3399 as status
from tests.test_ui import browser, twin_server  # noqa: F401
from tests.test_ui_twin_stuck_3399 import (  # noqa: F401
    Waits, _another, _connected_to, _said_canceled, _settings_connect, home, servers)


def test_shot(home, servers, monkeypatch):  # noqa: F811
    monkeypatch.setattr(status, "PHONE", {"width": 390, "height": 740})
    real = sync_api.Browser.new_context
    monkeypatch.setattr(sync_api.Browser, "new_context",
                        lambda self, **k: real(self, **{**k, "device_scale_factor": 2}))
    robot, brain, _ = servers
    page = home((robot, brain))
    waits = Waits(page, robot, "hold")
    _connected_to(page, brain)
    page.fill("#brain-target", "unicorn")
    url = _another(page, brain)
    waits.tap()
    _settings_connect(page, "brain", url)
    waits.end()
    _said_canceled(page)
    page.wait_for_timeout(400)                     # its fade in
    page.screenshot(path=str(Path(__file__).parent / "start-canceled-390.png"))
    assert page.viewport_size["width"] == 390 and page.evaluate("devicePixelRatio") == 2
