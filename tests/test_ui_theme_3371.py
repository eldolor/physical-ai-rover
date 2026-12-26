# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.371: the twin's theme control and its Lab link; the forced-light tokens
equal the system light tokens. The Lab's control: tests/test_ui_lab_theme_3371.py."""
import os
import re
from pathlib import Path

import pytest

from tests.conftest import TAP_MIN_PX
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
    colours = page.evaluate("[...document.querySelectorAll('meta[name=theme-color]')].map(m => m.content.toUpperCase())")
    assert colours and set(colours) == {LIGHT_BG}             # the browser's bar too
    assert page.evaluate("document.documentElement.scrollWidth") <= PHONE["width"]
    # 3.132's 44 px target (3.385.H: it was 32 px tall).
    assert page.locator("#theme-toggle").bounding_box()["height"] >= TAP_MIN_PX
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


def _as_deployed(page, twin_server):
    """Serve the twin as the static host does: without the robot server's marker."""
    def strip(route):
        resp = route.fetch()
        html = resp.text().replace('<meta name="picar-robot-origin" content="1">', "")
        route.fulfill(response=resp, body=html)
    page.route(twin_server.rstrip("/") + "/", strip)


def test_the_lab_link_is_the_deployed_site_s_in_engineer_mode(browser, twin_server):
    """Amended criterion 3: a robot-served twin cannot know where a Lab runs."""
    page, errors = open_twin(browser, twin_server, tab="settings")
    sync_api.expect(page.locator("#lab-link")).to_be_hidden()          # robot-served, Engineer mode
    _as_deployed(page, twin_server)
    page.reload(wait_until="load")
    link = page.locator("#lab-link")
    sync_api.expect(link).to_be_visible()
    sync_api.expect(link).to_have_text("Lab console")
    assert link.get_attribute("href") == "/lab"
    page.locator('label[for="cfg-debug-readouts"]').click()             # Engineer mode off
    sync_api.expect(page.locator("#cfg-debug-readouts")).not_to_be_checked()
    sync_api.expect(page.locator("#lab-link")).to_be_hidden()          # deployed, Engineer mode off
    assert errors == []
    page.context.close()


def test_both_pages_load_the_one_theme_script_in_the_head():
    """Review of A: one copy, not two (an inline script per page also broke
    the rule that a page carries no inline script), and in the head, so the
    choice is on <html> before first paint."""
    root = UI_CSS.parent.parent
    for p in ("web-twin/index.html", "control/lab.html"):
        html = (root / p).read_text()
        head = html[:html.index("</head>")]
        assert head.count('<script src="%s"></script>' % ("js/theme.js" if "twin" in p else "theme.js")) == 1, p
        assert "<script>" not in html, p
    for p in ("web-twin/app.js", "control/lab.js"):
        assert "vp_theme" not in (root / p).read_text(), p
