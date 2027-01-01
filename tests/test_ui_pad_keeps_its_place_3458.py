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
    assert len(rows) == {"eng": 19, "std": 22, "joy": 23}[name.split("/")[1]] + 2 * name.endswith("up")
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


def test_the_judge_names_each_broken_bar():
    row = {"cell": "360/eng/top/up", "event": "x", "ids": ["btn-stop"], "n": {"frame": 20}, "missed": {"btn-stop -> btn-forward": 1},
           "worst": {"btn-stop": [1.5, "frame"]}, "pressed": False, "lost": ["pointercancel"],
           "over": {"bad": ["tilt-alert leaves the view", "Clear is small", "tilt-alert is over half of the picture"], "picture": 110}}
    assert set(hold.faults(row)) == {1, 2, 3, 4, 5, 6, 7}
