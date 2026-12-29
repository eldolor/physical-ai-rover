# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AB, bar B9: how far beside a Stop control does Chromium still give it the
finger's press? And does a control's neighbor, tapped at its edge nearest the Stop,
keep its own press? Nothing is asserted, and no Stop is sent: the presses are read at
the window and go no further. Rows go into probe-near.txt.

    python -m pytest evaluations/twin-ux-3399/AB/probe_near.py -q -s -p no:cacheprovider
"""
import pytest

pytest.importorskip("playwright")

from tests.test_ui import browser, free_port, twin_server  # noqa: F401,E402
from tests.test_ui_second_tap_3399 import BAR, Fingers  # noqa: E402
from tests.test_ui_stop_mark_3399 import models, servers  # noqa: F401,E402
from tests.test_ui_stop_press_3399 import FIVE, ids, on  # noqa: E402
from tests.test_ui_twin_status_3399 import START, home  # noqa: F401,E402

READ = """() => { window.hit = null; for (const n of ['pointerdown', 'touchstart', 'click'])
  window.addEventListener(n, (e) => { if (n === 'pointerdown') window.hit = e.target;
    e.stopImmediatePropagation(); }, {capture: true, passive: true}); }"""
RECT = "(s) => { const r = document.querySelector(s).getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; }"
HIT = """(s) => { const e = window.hit, b = document.querySelector(s); window.hit = null;
  return [b.contains(e), e ? e.id || e.className || e.tagName : null]; }"""


def press(p, f, stop, x, y):
    f.down(0, x, y)
    p.page.wait_for_timeout(40)
    got = p.page.evaluate(HIT, stop)
    f.move(0, x, y - 60)                       # no click
    f.up(0)
    p.page.wait_for_timeout(60)
    return got


@pytest.mark.parametrize("stop", FIVE, ids=ids)
def test_near(home, servers, stop):  # noqa: F811
    p = on(home, servers, stop)
    p.page.evaluate(READ)
    f = Fingers(p.page)
    for side in ("above", "below", "left", "right"):
        for d in (6, 8, 10, 24):
            took, under = [], None
            for _ in range(3):
                left, top, right, bottom = p.page.evaluate(RECT, stop)
                x, y = {"above": ((left + right) / 2, top - d), "below": ((left + right) / 2, bottom + d),
                        "left": (left - d, (top + bottom) / 2), "right": (right + d, (top + bottom) / 2)}[side]
                if not (0 <= x < 390 and 0 <= y < 844):
                    continue
                under = p.page.evaluate("([x, y]) => { const e = document.elementFromPoint(x, y); return e.id || e.className || e.tagName; }", [x, y])
                took.append(press(p, f, stop, x, y)[0])
            said = f"{sum(took)} of {len(took)}" if took else "off the screen"
            print(f"\nNEAR {ids(stop)}, {side}, {d} px (over {under}): the Stop took {said}", flush=True)


@pytest.mark.parametrize("stop,neighbor", [(START, "#brain-target"), (BAR, "#tab-btn-drive"), (BAR, "#tab-btn-record")])
def test_a_neighbor(home, servers, stop, neighbor):  # noqa: F811
    p = on(home, servers, stop)
    p.page.evaluate(READ)
    f, got = Fingers(p.page), []
    off = p.page.locator(neighbor).is_disabled()
    for _ in range(3):
        a, b = p.page.evaluate(RECT, stop), p.page.evaluate(RECT, neighbor)
        x, y = (b[2] - 1, (b[1] + b[3]) / 2) if stop == START else ((max(a[0], b[0]) + min(a[2], b[2])) / 2, b[1] + 1)
        got.append(press(p, f, stop, x, y)[1])
    gap = a[0] - b[2] if stop == START else b[1] - a[3]
    print(f"\nNEIGHBOR {neighbor} ({'off' if off else 'on'}), {gap:.0f} px from {ids(stop)}, pressed 1 px inside its edge: {got}", flush=True)
