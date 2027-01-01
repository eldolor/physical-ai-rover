# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.458.B: on Drive no control moves when a banner comes or goes (docs/plans/ros-alignment/3.458-moving-pad.md).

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


@pytest.mark.parametrize("name", ["360/std/top/up", "390/eng/scrolled/down", "430/joy/scrolled/down", "430/eng/top/up"])
def test_no_control_moves_at_any_frame(browser, stack, name):  # noqa: F811
    rows = hold.cell(stack, browser, name, old=False)
    assert len(rows) == {"eng": 19, "std": 22, "joy": 23}[name.split("/")[1]] + 4 * name.endswith("up")
    assert min(sum(r["n"].values()) for r in rows) >= hold.LEAST_FRAMES, "too few samples to judge"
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
def test_lost_contact_a_shutdown_and_clear_are_never_hidden(browser, stack, size):  # noqa: F811
    from tests import stop_queue as q
    p = q.Page(stack, browser, controls="joystick", engineer=False, init=";localStorage.setItem('vp_debug_readouts', '0')")
    page = p.page
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.wait_for_timeout(700)
    page.evaluate("""() => { for (const [id, words] of [['tilt-alert-text', 'The robot stopped because its front tipped down, as if over an edge. Check the floor ahead, then tap Clear to drive again.'],
            ['drive-note', 'Lost contact with the robot 2 s ago. If it is still moving, go to it and switch it off.'], ['battery-title', 'The robot is shutting down']]) {
            const e = document.getElementById(id); e.textContent = words; }
        for (const id of ['tilt-alert', 'btn-tilt-clear', 'drive-note', 'battery-banner']) document.getElementById(id).hidden = false;
        document.getElementById('battery-body').textContent = "Don't switch the Rover off until the light on its computer is out.";
        document.getElementById('battery-banner').dataset.shutdown = 'failed'; }""")
    got = page.evaluate("""() => { const view = document.querySelector('.drive-view').getBoundingClientRect();
        const hit = (id) => { const e = document.getElementById(id), r = e.getBoundingClientRect(); const h = document.elementFromPoint((r.left + r.right) / 2, r.top + 12); return e.contains(h) && r.top + 12 < view.bottom; };
        const out = {clear: hit('btn-tilt-clear')};
        for (const id of ['drive-note', 'battery-body']) { document.getElementById(id).scrollIntoView({block: 'nearest'}); out[id] = hit(id); }
        return out; }""")
    assert got == {"clear": True, "drive-note": True, "battery-body": True}
    p.ctx.close()


def test_the_judge_names_each_broken_bar():
    row = {"cell": "360/eng/top/up", "event": "x", "ids": ["btn-stop"], "n": {"frame": 20}, "missed": {"btn-stop -> btn-forward": 1},
           "worst": {"btn-stop": [1.5, "frame"]}, "pressed": False, "lost": ["pointercancel"],
           "over": {"bad": ["tilt-alert leaves the view", "Clear is small", "tilt-alert is over half of the picture"], "picture": 110}}
    assert set(hold.faults(row)) == {1, 2, 3, 4, 5, 6, 7}
