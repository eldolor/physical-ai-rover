# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AA, for 3.399.AB: does a second finger's tap click, while another finger is
down? On a page with one button, then on the twin's five Stop controls. Nothing is
asserted: each probe prints its events and the requests sent. Both kinds of context:
"phone" (has_touch, is_mobile) and "desktop" with touch switched on.

    python -m pytest evaluations/twin-ux-3399/AA/probe_two_fingers.py -q -s -p no:cacheprovider
"""
import pytest

pytest.importorskip("playwright")

from tests.test_ui import browser, free_port, twin_server  # noqa: F401,E402
from tests.test_ui_second_tap_3399 import BAR, DRIVE_STOP, Fingers, two_fingers  # noqa: E402
from tests.test_ui_stop_mark_3399 import models, servers  # noqa: F401,E402
from tests.test_ui_twin_status_3399 import START, home  # noqa: F401,E402

BARE = """<meta name="viewport" content="width=device-width">
<div id="pad" style="touch-action: none; width: 200px; height: 200px">pad</div>
<button id="b" style="margin-top: 200px; width: 200px; height: 60px">B</button>
<script>window.log = []; for (const n of ['pointerdown', 'pointerup', 'pointercancel', 'click'])
  addEventListener(n, (e) => log.push(n + ' ' + e.pointerId + ' ' + (e.target.id || '-')), true);</script>"""
KINDS = {"phone": {"has_touch": True, "is_mobile": True}, "desktop": {}}


@pytest.mark.parametrize("kind", KINDS)
def test_a_bare_page(browser, kind):  # noqa: F811
    page = browser.new_context(viewport={"width": 390, "height": 844}, legacy_tab=None, **KINDS[kind]).new_page()
    page.set_content(BARE)
    b = page.locator("#b").bounding_box()
    at, f = (b["x"] + 50, b["y"] + 20), Fingers(page)

    def say(what):
        page.wait_for_timeout(500)
        print(f"\nPROBE bare page, {kind}, {what}: {page.evaluate('log.splice(0)')}", flush=True)
    f.tap(1, *at)
    say("one finger taps B")
    f.down(0, 100, 100)
    page.wait_for_timeout(300)
    f.tap(1, *at)
    say("a finger rests on the pad, a second taps B")
    page.mouse.click(*at)
    say("a finger rests on the pad, the mouse clicks B")


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("stop", ["#btn-stop", DRIVE_STOP, BAR, START, "#btn-guidance-close"])
def test_the_twins_stop_controls(browser, home, servers, stop, kind, monkeypatch):  # noqa: F811
    real = browser.new_context
    monkeypatch.setattr(browser, "new_context", lambda **k: real(**{**k, **KINDS[kind]}))
    _, seen, sent = two_fingers(home, servers, stop)
    print(f"\nPROBE the twin, {kind}, a finger down and a second taps {stop}: events {seen}, sent {sent}", flush=True)
