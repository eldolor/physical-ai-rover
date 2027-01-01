# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.458.C: Drive has one STOP, and a swap of joystick and arrows does not move it (docs/plans/ros-alignment/3.458-moving-pad.md).

The judge is `evaluations/moving-pad-3458/one_place.py`; here are 5 of its 52 cells, and its presses and short screens. Each is
red on the page before (`one_place.py --page today`), but for the presses, which a planted fault breaks (`--plant "no wait"`).
"""
import importlib.util
import re
from pathlib import Path

import pytest

pytest.importorskip("playwright")

from tests.test_ui import browser  # noqa: F401,E402

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("one_place_3458", ROOT / "evaluations/moving-pad-3458/one_place.py")
judge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(judge)
PAGE = "new"


@pytest.fixture(scope="module")
def stack():
    from tests import stop_queue
    s = stop_queue.Stack()
    yield s
    s.close()


def found(rows):
    return [(r["cell"], r.get("event"), r.get("to"), judge.faults(r)) for r in rows if judge.faults(r)]


# The picture's height at 360 x 640 under the environment banner: as with the joystick before this step, and 13 px more than with the arrows.
@pytest.mark.parametrize("name, events, picture", [("360/std/top/env", 6, 152), ("390/eng/scrolled/plain", 2, 210), ("844/std/scrolled/plain", 6, 161),
                                                   ("320x390/eng/top/plain", 2, 0), ("360x440/eng/top/env", 2, 0)])
def test_a_swap_leaves_stop_in_its_place_and_it_stops(browser, stack, name, events, picture):  # noqa: F811
    rows = judge.cell(stack, browser, name, PAGE)
    if any(judge.void(r) for r in rows):        # a late first tap or a dead server judges nothing: once more, as in a counted run
        rows = judge.cell(stack, browser, name, PAGE)
    assert found(rows) == [] and not [judge.void(r) for r in rows if judge.void(r)]
    assert len(rows) == events and min(r["n"] for r in rows) >= judge.LEAST, "too few swaps or samples to judge"
    assert {r["size"]["picture"] for r in rows} == {picture}


def test_a_finger_that_is_down_holds_the_swap_back(browser, stack):  # noqa: F811
    rows = judge.held(stack, browser, "360", PAGE)
    assert found(rows) == [] and len(rows) == 4


def test_on_a_very_short_screen_every_alert_can_be_read(browser, stack):  # noqa: F811
    rows = judge.short(stack, browser, "320", PAGE)
    assert found(rows) == [] and len(rows) == 2
    assert all(r["scrolled"] > 10 for r in rows), "the column was not scrolled when the alert came"


def test_on_a_folded_view_the_battery_shows_under_lost_contact_and_a_new_size_keeps_the_place_read(browser, stack):  # noqa: F811
    from tests import stop_queue as q
    s = judge.one_stop
    p = q.Page(stack, browser, controls="joystick", engineer=True)
    g = p.page
    g.set_viewport_size({"width": 320, "height": 390})
    p.ready("#btn-look-left")
    for polled in ("**/health", "**/battery"):
        g.route(polled, lambda r: r.abort())
    g.wait_for_timeout(300)
    seen = g.evaluate("(w) => { (%s)(w); return (%s)(); }" % (s.PUT, s.SEE), {"note": s.LOST, "battery": s.BATTERY})
    assert seen["battery-title"]["seen"] >= 0.5, seen
    alone = g.evaluate("(w) => { (%s)(w); return (%s)(); }" % (s.PUT, s.SEE), {"note": s.LOST})
    assert alone["drive-note"]["seen"] >= 2.8, alone
    scrolled = "(y) => { const c = document.getElementById('drive-over'); if (y) c.scrollTop = y; return c.scrollTop; }"
    g.evaluate("(w) => (%s)(w)" % s.PUT, {"note": s.LOST, "tilt": s.TILT, "clear": True})
    at = g.evaluate(scrolled, 30)
    g.set_viewport_size({"width": 320, "height": 392})
    g.wait_for_timeout(400)
    assert at > 10 and g.evaluate(scrolled, 0) == at
    p.ctx.close()


@pytest.mark.parametrize("engineer", [True, False])
def test_stop_stays_also_where_the_picture_is_folded(browser, stack, engineer):  # noqa: F811
    from tests import stop_queue as q
    w = judge.Swapped(q, stack, browser, "360", "eng" if engineer else "std", False, PAGE, None, False)
    heights, tops = (390, 420, 440, 460, 500), []        # the view is at its lowest up to 460 px: nothing takes up a lower control there
    for joystick in (True, False):
        w.cause("the switch" if engineer else "drive", joystick)
        w.shown(joystick)                                # Standard mode follows the robot, not the switch
        tops.append([])
        for height in heights:
            w.page.set_viewport_size({"width": 360, "height": height})
            w.page.wait_for_timeout(250)
            tops[-1].append(w.page.evaluate("scrollTo(0, 0), document.getElementById('btn-stop').getBoundingClientRect().top"))
    w.close()
    assert all(abs(a - b) <= 1 for a, b in zip(*tops)), tops


def test_the_judge_calls_a_page_that_stalls_a_miss_and_a_dead_server_a_void(browser, stack, monkeypatch):  # noqa: F811
    rows = judge.cell(stack, browser, "360/std/top/plain", PAGE, "asleep")
    assert [(judge.void(r), sorted(judge.faults(r))) for r in rows] == [(None, []), (None, [0])], "what it saw before is kept"
    monkeypatch.setattr(judge, "answers", lambda s: False)
    rows = judge.cell(stack, browser, "360/std/top/plain", PAGE, "asleep")
    assert [bool(judge.void(r)) for r in rows] == [False, True]


@pytest.mark.parametrize("width", [320, 359, 360])
def test_the_reason_stands_clear_of_the_arrows(browser, stack, width):  # noqa: F811
    from tests import stop_queue as q
    p = q.Page(stack, browser, controls="joystick", engineer=False, init=";localStorage.setItem('vp_debug_readouts', '0')")
    p.page.set_viewport_size({"width": width, "height": 568})
    p.page.locator("#dpad-reason").wait_for(state="visible", timeout=15000)
    for key in ("dpad.noWheels", "dpad.rosDrive", "dpad.noAnswer"):
        gap = p.page.evaluate("""(words) => { const e = document.getElementById('dpad-reason'); e.textContent = words;
            return document.getElementById('btn-forward').getBoundingClientRect().top - e.getBoundingClientRect().bottom; }""", judge.words()[key])
        assert gap >= 0, (key, gap)
    p.ctx.close()


def test_drive_has_one_stop():
    html, script = (judge.source(PAGE, n) for n in ("index.html", "app.js"))
    controls = html[html.index('id="drive-controls"'):html.index('id="btn-look-left"')]
    assert re.findall(r"<button id=\"([\w-]*stop[\w-]*)\"", controls) == ["btn-stop"]
    assert "btn-joystick-stop" not in html + script + judge.source(PAGE, "twin.css")
