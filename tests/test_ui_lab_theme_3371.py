# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.371: the Lab's theme control (the twin's: tests/test_ui_theme_3371.py)."""
import os

import pytest

from tests.conftest import TAP_MIN_PX
from tests.test_ui_admin import PHONE, admin_server, browser  # noqa: F401

sync_api = pytest.importorskip("playwright.sync_api")
SHOTS = os.environ.get("PICAR_SHOTS_DIR")
DARK_BG, LIGHT_BG = "#12151A", "#F2F4F7"


def _bg(page):
    return page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--bg').trim()").upper()


def test_the_lab_s_theme_control_overrides_the_system_and_is_kept(browser, admin_server):
    context = browser.new_context(viewport=PHONE, color_scheme="dark")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(admin_server + "/lab", wait_until="load")
    btn = page.locator("#theme-toggle")
    sync_api.expect(btn).to_have_text("Theme: System")
    assert _bg(page) == DARK_BG
    btn.click()
    assert _bg(page) == LIGHT_BG
    page.reload(wait_until="load")
    sync_api.expect(page.locator("#theme-toggle")).to_have_text("Theme: Light")
    assert _bg(page) == LIGHT_BG
    assert page.evaluate("document.documentElement.scrollWidth") <= PHONE["width"]
    # 3.132's 44 px target (3.385.H: it was 32 px tall).
    assert page.locator("#theme-toggle").bounding_box()["height"] >= TAP_MIN_PX
    if SHOTS:
        page.wait_for_timeout(800)                         # transitions and the tab's fade
        page.screenshot(path=os.path.join(SHOTS, "lab-3.371-light-390.png"))
    page.locator("#theme-toggle").click()
    sync_api.expect(page.locator("#theme-toggle")).to_have_text("Theme: Dark")
    page.emulate_media(color_scheme="light")
    assert _bg(page) == DARK_BG
    if SHOTS:
        page.wait_for_timeout(800)                         # transitions and the tab's fade
        page.screenshot(path=os.path.join(SHOTS, "lab-3.371-dark-390.png"))
    assert errors == []
    context.close()
