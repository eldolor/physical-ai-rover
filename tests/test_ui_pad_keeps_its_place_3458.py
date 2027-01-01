# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.458.B: on Drive neither the pad nor a STOP moves when a banner comes or goes (docs/plans/ros-alignment/3.458-moving-pad.md).
The Look buttons are held upright only, and nothing is held on an upright screen of 420 px or less (3.458.C).

The judge is `evaluations/moving-pad-3458/hold.py`, at every animation frame; here are 4 of its 36 cells, one of
each kind that broke alone while the page was built. Each is red on the page before (`hold.py --page old`).
"""
import importlib.util
import json
from pathlib import Path

import pytest

pytest.importorskip("playwright")

from tests.test_ui import browser  # noqa: F401,E402

HERE = Path(__file__).resolve().parents[1] / "evaluations/moving-pad-3458"
spec = importlib.util.spec_from_file_location("hold_3458", HERE / "hold.py")
hold = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hold)


@pytest.fixture(scope="module")
def stack():
    from tests import stop_queue
    s = stop_queue.Stack()
    yield s
    s.close()


@pytest.mark.parametrize("name", ["360/std/top/up", "390/eng/scrolled/down", "430/joy/scrolled/down", "430/eng/top/up", "844/joy/scrolled/up", "640/eng/top/up", "turn/std/top/up"])
def test_no_control_moves_at_any_frame(browser, stack, name):  # noqa: F811
    rows = hold.cell(stack, browser, name, old=False)
    assert len(rows) == (7 if "turn" in name else {"eng": 19, "std": 22, "joy": 23}[name.split("/")[1]] + 4 * name.endswith("up"))
    assert min(sum(r["n"].values()) for r in rows) >= hold.LEAST_FRAMES, "too few samples to judge"
    assert {r["event"]: hold.faults(r) for r in rows if hold.faults(r)} == {}


def test_all_of_the_alerts_at_once_are_whole_and_cover_no_control(browser, stack):  # noqa: F811
    """M203: at 360 x 640 in Engineer mode they may take all of the picture, if each can be read and no control is covered."""
    rows = hold.cell(stack, browser, "360/eng/top/up", old=False)
    row = next(r for r in rows if r["event"] == "contact lost under battery and holding comes")
    d = row["detail"]
    assert d["whole"] == dict.fromkeys(["#drive-note", "#tilt-alert-text", "#battery-title", "#tilt-record-line"], True), d
    assert d["hits"] == {"btn-stop": ["btn-stop"] * 9, "btn-tilt-clear": ["btn-tilt-clear"] * 9}
    assert "Lost contact" in d["words"]["#drive-note"] and "shutting down" in d["words"]["#battery-title"]
    for part in ("tilt-alert", "drive-note", "battery-banner", "tilt-record-line"):
        a = d["boxes"][part]
        for control in hold.ARROWS:
            b = d["boxes"][control]
            assert min(a[2], b[2]) <= max(a[0], b[0]) or min(a[3], b[3]) <= max(a[1], b[1]), (part, control)
    assert {r["event"]: hold.faults(r) for r in rows if hold.faults(r)} == {}


def test_the_alerts_keep_their_words_their_roles_and_clear(browser, stack):  # noqa: F811
    from tests import stop_queue as q
    p = q.Page(stack, browser, controls="joystick", engineer=False, init=";localStorage.setItem('vp_debug_readouts', '0')")
    page, cleared = p.page, []

    def answer(route, request):
        kind = request.url.split("?")[0].rsplit("/", 1)[1]
        if kind == "clear":
            cleared.append(request.headers.get("x-driver"))
            return route.fulfill(json={"cleared": True, "tilt": {"state": "ok"}})
        if request.method != "GET":
            return route.continue_()
        got = route.fetch()
        body = got.json()
        if kind == "health" and not cleared:
            body["tilt"] = {**(body.get("tilt") or {}), **hold.HOLDING}
        if kind == "battery":
            body = {"usable": True, "v": 9.9, "level": "reserve", "ladder": {"level": "reserve", "poweroff_in_s": 250.0, "reserve_speed": 20}}
        route.fulfill(response=got, body=json.dumps(body))
    for path in ("**/health", "**/battery", "**/safety/tilt/clear"):
        page.route(path, answer)
    banner, body = page.locator("#battery-banner"), page.locator("#battery-body")
    over = "(id) => !!document.getElementById(id).closest('#drive-over')"
    page.get_by_role("alert").filter(has_text="Check the floor ahead").wait_for(timeout=15000)
    banner.wait_for(timeout=15000)
    assert page.evaluate(over, "tilt-alert") and page.evaluate(over, "battery-banner")
    assert "shutting down in" in banner.inner_text() and not body.is_visible()
    assert "shut down in" in page.locator("#battery-announce").text_content()
    for tab in ("home", "record"):               # the whole text, at the top, in the page's order
        p.tab(tab)
        assert body.is_visible() and page.locator("#tilt-alert").is_visible()
        at = page.evaluate("""() => { const top = [...document.querySelector('.wrap').children].map((e) => e.id || e.tagName);
            return ['battery-banner', 'tilt-alert', 'HEADER', 'tilt-record-line'].map((x) => top.indexOf(x)); }""")
        assert -1 not in at and at == sorted(at), at
        assert not page.evaluate(over, "battery-banner")
    page.click("#tab-btn-drive")
    page.click("#btn-tilt-clear")
    page.locator("#tilt-alert").wait_for(state="hidden", timeout=15000)
    assert cleared == ["twin-dpad"]
    page.unroute_all(behavior="ignoreErrors")
    assert not p.errors
    p.ctx.close()


# Found by the two reviews: lost contact lay under the alerts, a shutdown lost its warning, and a short screen cut Clear off.
@pytest.mark.parametrize("size", [(360, 640), (320, 390), (568, 320)])
def test_lost_contact_a_shutdown_and_clear_can_be_reached(browser, stack, size):  # noqa: F811
    """Clear is seen at once; the others at once or after a scroll. That all are seen at 360 x 640 is the test of M203."""
    from tests import stop_queue as q
    p = q.Page(stack, browser, controls="joystick", engineer=False, init=";localStorage.setItem('vp_debug_readouts', '0')")
    page = p.page
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.wait_for_timeout(700)
    page.evaluate("""() => { (window.plant = () => { for (const [id, words] of [['tilt-alert-text', 'The robot stopped because its front tipped down, as if over an edge. Check the floor ahead, then tap Clear to drive again.'],
            ['drive-note', 'Lost contact with the robot 2 s ago. If it is still moving, go to it and switch it off.'], ['battery-title', 'The robot is shutting down']]) {
            const e = document.getElementById(id); e.textContent = words; }
        for (const id of ['tilt-alert', 'btn-tilt-clear', 'drive-note', 'battery-banner']) document.getElementById(id).hidden = false;
        document.getElementById('battery-body').textContent = "Don't switch the Rover off until the light on its computer is out.";
        document.getElementById('battery-banner').dataset.shutdown = 'failed'; })(); }""")
    page.wait_for_timeout(300)
    got = page.evaluate("""() => { plant(); const view = document.querySelector('.drive-view').getBoundingClientRect();
        const hit = (id) => { const e = document.getElementById(id), r = e.getBoundingClientRect(); const h = document.elementFromPoint((r.left + r.right) / 2, r.top + 12); return e.contains(h) && r.top + 12 < view.bottom; };
        const out = {clear: hit('btn-tilt-clear')};
        for (const id of ['drive-note', 'battery-body']) { if (!hit(id)) document.getElementById(id).scrollIntoView({block: 'nearest'}); out[id] = hit(id); }
        return out; }""")
    assert got == {"clear": True, "drive-note": True, "battery-body": True}
    p.ctx.close()


def test_a_hold_that_comes_with_the_column_scrolled_shows_clear(browser, stack):  # noqa: F811
    from tests import stop_queue as q
    p = q.Page(stack, browser, controls="joystick", engineer=False, init=";localStorage.setItem('vp_debug_readouts', '0')")
    page, tilt = p.page, {"state": "ok", "unusable": True}

    def answer(route, request):
        if request.method != "GET":
            return route.continue_()
        got = route.fetch()
        body = got.json()
        if request.url.split("?")[0].endswith("health"):
            body["tilt"] = {**(body.get("tilt") or {}), "record": False, **tilt}
        else:
            body = {"usable": True, "v": 9.9, "level": "reserve", "ladder": {"level": "reserve", "poweroff_in_s": 250.0, "reserve_speed": 20}}
        route.fulfill(response=got, json=body)
    page.route("**/health", answer)
    page.route("**/battery", answer)
    page.set_viewport_size({"width": 320, "height": 390})
    page.locator("#tilt-alert").wait_for(state="visible", timeout=15000)
    page.locator("#battery-banner").wait_for(state="visible", timeout=15000)
    assert page.evaluate("() => { const c = document.getElementById('drive-over'); c.scrollTop = 999; return c.scrollTop; }") > 10
    tilt.update({**hold.HOLDING, "unusable": False})
    page.locator("#btn-tilt-clear").wait_for(state="visible", timeout=15000)
    assert page.evaluate("""() => { const r = document.getElementById('btn-tilt-clear').getBoundingClientRect();
        return [document.getElementById('drive-over').scrollTop, document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2).id]; }""") == [0, "btn-tilt-clear"]
    page.unroute_all(behavior="ignoreErrors")
    p.ctx.close()


def test_the_judge_sees_one_alert_on_another(browser, stack):  # noqa: F811
    """The battery banner takes no tap, so a hit test does not see what lies on it."""
    from tests import stop_queue as q
    p = q.Page(stack, browser, controls="buttons", engineer=True, init=hold.WATCH)
    seen = p.page.evaluate("""() => { const put = (id, top) => { const e = document.getElementById(id); e.hidden = false; e.style.cssText = `position: fixed; left: 30px; top: ${top}px; width: 200px; height: 30px`; };
        document.getElementById('battery-title').textContent = 'Battery low'; put('tilt-alert', 200); put('battery-banner', 240); const near = [held.meets([]), held.detail([]).whole['#battery-title']];
        put('battery-banner', 260); return [near, held.meets([])]; }""")
    assert seen == [[[["battery-banner", "tilt-alert"]], False], []]
    p.ctx.close()


def test_the_judge_names_each_broken_bar():
    row = {"cell": "360/eng/top/up", "event": "x", "ids": ["btn-stop"], "n": {"frame": 20}, "missed": {"btn-stop -> btn-forward": 1},
           "worst": {"btn-stop": [1.5, "frame"]}, "pressed": False, "lost": ["pointercancel"],
           "over": {"bad": ["tilt-alert leaves the view", "Clear is small", "tilt-alert is over half of the picture"], "picture": 110}}
    assert set(hold.faults(row)) == {1, 2, 3, 4, 5, 6, 7}


@pytest.mark.parametrize("size", [(568, 320), (640, 360)])
def test_on_its_side_the_alerts_reach_neither_the_stop_bar_nor_lost_contact(browser, stack, size):  # noqa: F811
    """A tilt hold, a shutdown's words and the environment banner at once, page scrolled: the tallest column there is."""
    from tests import stop_queue as q
    p = q.Page(stack, browser, controls="joystick", engineer=False, init=hold.WATCH)
    page = p.page
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.wait_for_timeout(500)
    page.evaluate("""() => { held.env(); (window.plant = () => { const put = (id, words) => { const e = document.getElementById(id); e.textContent = words; };
        put('tilt-alert-text', 'The robot stopped because its front tipped down, as if over an edge. Check the floor ahead, then tap Clear to drive again.');
        put('battery-title', "The robot's computer is off. Now switch off the Rover");
        put('battery-body', "It shut down and has stayed quiet since. This phone can't see the power itself, so if the light on the robot's computer is still on, wait for it to go out first.");
        document.getElementById('battery-banner').dataset.shutdown = 'safe';
        for (const id of ['tilt-alert', 'btn-tilt-clear', 'battery-banner']) document.getElementById(id).hidden = false; })(); }""")
    page.locator("#env-banner").wait_for(state="visible")
    page.evaluate("document.getElementById('btn-stop-bar').closest('.stop-bar').hidden = false")
    page.evaluate("document.getElementById('btn-stop-bar').closest('.stop-bar').style.display = 'block'")
    page.wait_for_timeout(300)
    hits = """() => { plant(); const r = document.getElementById('btn-stop-bar').getBoundingClientRect(), c = document.getElementById('btn-tilt-clear').getBoundingClientRect();
        const at = (x, y) => { const e = document.elementFromPoint(x, y); return e && e.id; };
        return [[0.02, 0.15, 0.3, 0.5, 0.98].flatMap((k) => [r.top + 3, (r.top + r.bottom) / 2].map((y) => at(r.left + k * r.width, y))), at((c.left + c.right) / 2, (c.top + c.bottom) / 2)]; }"""
    for y in (0, 60, 200):
        page.evaluate("(y) => window.scrollTo(0, y)", y)
        page.wait_for_timeout(100)
        assert page.evaluate(hits) == [["btn-stop-bar"] * 10, "btn-tilt-clear"], y
    # Lost contact under one alert, the page scrolled while the view is still on the screen.
    page.evaluate("""() => { const all = plant; window.plant = () => { all(); document.getElementById('battery-banner').hidden = true; window.scrollTo(0, 30);
        const e = document.getElementById('drive-note'); e.textContent = 'Lost contact with the robot 2 s ago.'; e.hidden = false; }; plant(); }""")
    page.wait_for_timeout(300)
    assert page.evaluate("""() => { plant(); const r = document.getElementById('drive-note').getBoundingClientRect(), a = document.getElementById('tilt-alert').getBoundingClientRect(),
        v = document.querySelector('.drive-view').getBoundingClientRect(); return v.bottom - a.bottom < r.height || r.top >= a.bottom - 0.5; }""")
    p.ctx.close()
