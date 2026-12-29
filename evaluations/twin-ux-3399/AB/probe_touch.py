# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AB, before any page code: (1) which events does a second finger give once the
first one scrolls the page; (2) on which Stop controls does a finger's slide begin a
scroll, that is, which give `pointercancel`. Nothing is asserted: each probe prints
its events and the requests sent. Both kinds of context, as in AA/probe_two_fingers.py.

    python -m pytest evaluations/twin-ux-3399/AB/probe_touch.py -q -s -p no:cacheprovider
"""
import pytest

pytest.importorskip("playwright")

from tests.test_ui import browser, free_port, twin_server  # noqa: F401,E402
from tests.test_ui_second_tap_3399 import BAR, DRIVE_STOP, WATCH, Fingers, expect, quiet, searching  # noqa: E402
from tests.test_ui_stop_mark_3399 import models, servers  # noqa: F401,E402
from tests.test_ui_twin_status_3399 import START, home  # noqa: F401,E402

KINDS = {"phone": {"has_touch": True, "is_mobile": True}, "desktop": {}}
CLOSE, PAD_STOP = "#btn-guidance-close", "#btn-stop"
LOG = """(sel) => { const b = document.querySelector(sel); window.seen = [];
  const say = (n, id, e) => { const last = window.seen.at(-1), at = b.contains(e.target) ? 'on it' : 'elsewhere';
    const one = `${n} ${id} ${at}`; if (last !== one) window.seen.push(one); };
  for (const n of ['pointerdown', 'pointerup', 'pointercancel', 'click'])
    window.addEventListener(n, (e) => say(n, e.pointerId, e), true);
  for (const n of ['touchstart', 'touchend', 'touchcancel'])
    window.addEventListener(n, (e) => { for (const t of e.changedTouches) say(n, 't' + t.identifier, e); }, {capture: true, passive: true});
  window.addEventListener('scroll', (e) => { if (window.seen.at(-1) !== 'scroll') window.seen.push('scroll'); }, true); }"""
GAP = """(sel) => { window.pairs = []; let p = null;
  window.addEventListener('pointerdown', (e) => { p = e; }, true);
  window.addEventListener('touchstart', (e) => { const t = e.changedTouches[0];
    if (p) window.pairs.push([+(e.timeStamp - p.timeStamp).toFixed(2), +(t.clientX - p.clientX).toFixed(2), +(t.clientY - p.clientY).toFixed(2)]);
    p = null; }, {capture: true, passive: true}); }"""


def scene(browser, home, servers, monkeypatch, kind, stop):  # noqa: F811
    real = browser.new_context
    monkeypatch.setattr(browser, "new_context", lambda **k: real(**{**k, **KINDS[kind]}))
    p = searching(home, servers, "drive" if stop == CLOSE else "find")
    if stop == PAD_STOP:
        p.page.route(p.s.robot + "/wheels", quiet(lambda r: r.fulfill(status=404, json={"detail": "Not Found"})
                                                  if r.request.method == "GET" else r.continue_()))
        p.page.reload(wait_until="load")
        p.page.evaluate(WATCH)
    if stop in (PAD_STOP, DRIVE_STOP, BAR):
        p.page.click("#tab-btn-drive")
    expect(p.page.locator(stop)).to_be_visible(timeout=15000)
    expect(p.page.locator(stop)).to_be_enabled(timeout=15000)
    p.page.locator(stop).scroll_into_view_if_needed()
    p.page.wait_for_timeout(500)
    p.page.evaluate(LOG, stop)
    p.page.evaluate(GAP, stop)
    p.sent.clear()
    return p


def slide(p, f, i, x, y, by):
    f.down(i, x, y)
    for step in range(1, 11):
        p.page.wait_for_timeout(16)
        f.move(i, x, y + by * step / 10)


def room(p):
    """How far the page can still scroll: down, up."""
    return p.page.evaluate("() => { const d = document.scrollingElement;"
                           " return [d.scrollHeight - d.clientHeight - d.scrollTop, d.scrollTop]; }")


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("stop", [START, BAR])
@pytest.mark.parametrize("still", [100, 1500], ids=["100ms", "1500ms"])
def test_a_second_finger_while_the_first_scrolls(browser, home, servers, stop, kind, still, monkeypatch):  # noqa: F811
    p = scene(browser, home, servers, monkeypatch, kind, stop)
    down, up = room(p)
    by = -120 if down >= up else 120
    # plain page beside every control: a control may keep the finger for itself
    at = p.page.evaluate("""() => { for (let y = 160; y < innerHeight - 160; y += 8) for (const x of [6, 14, 195, 376]) {
        const e = document.elementFromPoint(x, y);
        if (e && !e.closest('button, input, select, textarea, canvas, a, #joystick, #stop-bar, nav, label')) return [x, y]; } }""")
    f = Fingers(p.page)
    slide(p, f, 0, *at, by)
    p.page.wait_for_timeout(still)
    before = p.page.evaluate("window.seen.splice(0)")
    f.tap(1, *p.center(stop))
    p.page.wait_for_timeout(1500)
    print(f"\nPROBE 1, {kind}, a finger scrolls from {at} by {by}, {still} ms later a second taps {stop}: "
          f"first {before}, then {p.page.evaluate('window.seen')}, room {down, up} -> {room(p)}, sent {p.sent}", flush=True)
    f.up(0)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("by", [-200, 200], ids=["up", "down"])
@pytest.mark.parametrize("stop", [START, BAR, DRIVE_STOP, CLOSE, PAD_STOP])
def test_a_slide_that_begins_on_a_stop(browser, home, servers, stop, by, kind, monkeypatch):  # noqa: F811
    p = scene(browser, home, servers, monkeypatch, kind, stop)
    was, f = room(p), Fingers(p.page)
    slide(p, f, 0, *p.center(stop), by)
    f.up(0)
    p.page.wait_for_timeout(1500)
    print(f"\nPROBE 2, {kind}, a slide of {by} px that begins on {stop}: events {p.page.evaluate('window.seen')}, "
          f"touchstart after pointerdown [ms, px, px] {p.page.evaluate('window.pairs')}, "
          f"room {was} -> {room(p)}, sent {p.sent}", flush=True)
