# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.371: the twin's theme control and its Lab link; the forced-light tokens
equal the system light tokens. The Lab's control: tests/test_ui_lab_theme_3371.py."""
import os
import re
from pathlib import Path

import pytest

from tests.test_ui import PHONE, browser, open_twin, twin_server  # noqa: F401

sync_api = pytest.importorskip("playwright.sync_api")
SHOTS = os.environ.get("PICAR_SHOTS_DIR")
UI_CSS = Path(__file__).resolve().parent.parent / "web-shared" / "ui.css"
DARK_BG, LIGHT_BG = "#12151A", "#F2F4F7"


def _decls(block: str) -> dict:
    return dict(re.findall(r"(--[\w-]+|color-scheme)\s*:\s*([^;]+);", block))


def test_forced_light_is_exactly_the_system_light():
    css = UI_CSS.read_text()
    system = re.search(r'@media \(prefers-color-scheme: light\) \{\s*:root:not\(\[data-theme="dark"\]\) \{(.*?)\n  \}\n\}', css, re.S)
    forced = re.search(r':root\[data-theme="light"\] \{(.*?)\n\}', css, re.S)
    assert system and forced
    a, b = _decls(system.group(1)), _decls(forced.group(1))
    assert len(a) > 20 and a == b


def _bg(page):
    return page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--bg').trim()").upper()


def test_the_twin_s_theme_control_overrides_the_system_and_is_kept(browser, twin_server):
    page, errors = open_twin(browser, twin_server, tab="settings")
    page.emulate_media(color_scheme="dark")
    btn = page.locator("#theme-toggle")
    sync_api.expect(btn).to_have_text("Theme: System")
    assert _bg(page) == DARK_BG
    btn.click()
    sync_api.expect(btn).to_have_text("Theme: Light")
    assert _bg(page) == LIGHT_BG                              # light over a dark system
    page.reload(wait_until="load")
    page.emulate_media(color_scheme="dark")
    sync_api.expect(page.locator("#theme-toggle")).to_have_text("Theme: Light")
    assert _bg(page) == LIGHT_BG                              # kept, and applied on load
    assert page.evaluate("document.documentElement.scrollWidth") <= PHONE["width"]
    if SHOTS:
        page.wait_for_timeout(800)                         # transitions and the tab's fade
        page.screenshot(path=os.path.join(SHOTS, "twin-3.371-light-390.png"))
    page.emulate_media(color_scheme="light")
    page.locator("#theme-toggle").click()
    sync_api.expect(page.locator("#theme-toggle")).to_have_text("Theme: Dark")
    assert _bg(page) == DARK_BG                               # dark over a light system
    if SHOTS:
        page.wait_for_timeout(800)                         # transitions and the tab's fade
        page.screenshot(path=os.path.join(SHOTS, "twin-3.371-dark-390.png"))
    page.locator("#theme-toggle").click()
    sync_api.expect(page.locator("#theme-toggle")).to_have_text("Theme: System")
    assert _bg(page) == LIGHT_BG                              # the system's again
    assert errors == []
    page.context.close()


def test_the_lab_link_is_engineer_mode_s_and_reaches_the_local_lab(browser, twin_server):
    page, errors = open_twin(browser, twin_server, tab="settings", engineer=False)
    link = page.locator("#lab-link")
    sync_api.expect(link).to_be_hidden()
    page.close()
    page, errors = open_twin(browser, twin_server, tab="settings")
    link = page.locator("#lab-link")
    sync_api.expect(link).to_be_visible()
    sync_api.expect(link).to_have_text("Lab console")
    port = re.search(r":(\d+)", twin_server.split("//", 1)[1]).group(1)
    assert port                                                # a local robot server
    assert link.get_attribute("href").endswith(":8002/lab")
    assert errors == []
    page.context.close()
