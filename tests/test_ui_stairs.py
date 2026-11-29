# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.243: the twin's Stairs tool and the stairs guard's state at 390 px
(S8 and S9 of docs/plans/ros-alignment/3.243-stairs-nogo.md).

Built on tests/test_ui_no_go.py's rig: the robot server's map and pose
stubbed with `home_first_floor` mapped as a SLAM map, every brain request
answered by the REAL brain app over a world on a saved map. The robot
server's `/health` is the real one with its `stairs` block set by the test
(the guard's states need a pose this rig does not have).

`UI_SHOTS=<dir>` keeps the phone-size screenshots (the simulator's house only).
"""

import json
import os
from pathlib import Path

import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402

from tests.test_ui import browser, twin_server  # noqa: F401,E402
from tests.test_ui_no_go import (  # noqa: E402
    _drag, _open, _seed, _stored, _to_px, _wait_stored, brain)
from tests.test_ui_room_names import _bars, _clean, _house  # noqa: E402


def _stairs_health(page, block):
    """The robot server's own /health, its `stairs` block replaced (the
    brain's /health, under /brain-stub, untouched). `block` is a dict
    holder, so a test can change it while the page polls."""
    def handler(route):
        body = route.fetch().json()
        body["stairs"] = dict(block["now"]) if block["now"] is not None else None
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    page.route(lambda url: url.endswith("/health") and "brain-stub" not in url, handler)


def _shot(page, name, anchor="#world-map"):
    d = os.environ.get("UI_SHOTS")
    if d:
        Path(d).mkdir(parents=True, exist_ok=True)
        page.evaluate("document.querySelectorAll('.toast').forEach(t => t.remove());"
                      f"document.querySelector('{anchor}').scrollIntoView({{block: 'center'}})")
        page.wait_for_timeout(200)
        page.screenshot(path=str(Path(d) / f"twin-3.243-{name}.png"), full_page=False)


def _pixel(page, m, x_m, y_m):
    """The map canvas' colour at a point of the house, as [r, g, b]."""
    return page.evaluate(
        """([x, y, m]) => { const c = document.getElementById('world-map');
             const s = c.width / (m.width * m.resolution_m);
             const d = c.getContext('2d').getImageData(Math.round((x - m.origin_x_m) * s),
                                                       Math.round((y - m.origin_y_m) * s), 1, 1).data;
             return [d[0], d[1], d[2]]; }""", [x_m, y_m, {k: m[k] for k in (
            "width", "resolution_m", "origin_x_m", "origin_y_m")}])


ARMED = {"state": "armed", "frame_id": "map-5161beef", "zones": 1, "damaged": False,
         "stored_maps": 1, "pose_age_s": 0.1, "margin_m": 0.15, "reach_m": None}


def test_stairs_are_drawn_in_three_taps_and_in_their_own_colour(browser, twin_server, brain):
    m = _house()
    page, errors, seen, _ = _open(browser, twin_server, brain(m), m)
    page.click("#btn-nogo")                                  # open the panel (not counted)
    sync_api.expect(page.locator("#nogo-stairs")).to_be_visible(timeout=5000)
    page.click("#nogo-stairs")                               # tap 1
    sync_api.expect(page.locator("#nogo-hint")).to_contain_text("over the stairs")
    _drag(page, m, (2.0, 2.0), (3.0, 2.8))                   # tap 2: the drag
    _wait_stored(page, 1)
    page.click("#nogo-done")                                 # tap 3
    z = _stored()[0]
    assert z["kind"] == "stairs" and z["by"] == "person"
    page.wait_for_timeout(300)
    # Drawn in --map-stairs (orange: more green than blue), not --map-nogo
    # (pink: more blue than green), over the map's floor.
    r, g, b = _pixel(page, m, 2.5, 2.4)
    assert g > b, (r, g, b)
    token = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--map-stairs')")
    assert token.strip().lower() == "#ff9f1c"
    _shot(page, "stairs")
    assert not errors, errors
    page.context.close()


def test_an_area_and_a_stairs_zone_are_told_apart_on_the_map(browser, twin_server, brain):
    m = _house()
    _seed([{"x0": 1.5, "y0": 2.0, "x1": 2.3, "y1": 2.8},
           {"x0": 2.6, "y0": 2.0, "x1": 3.4, "y1": 2.8, "kind": "stairs"}])
    page, errors, _, _ = _open(browser, twin_server, brain(m), m)
    page.click("#btn-nogo")
    sync_api.expect(page.locator("#nogo-hint")).to_contain_text("2 zones", timeout=5000)
    page.wait_for_timeout(300)
    area, stairs = _pixel(page, m, 1.9, 2.4), _pixel(page, m, 3.0, 2.45)
    assert area[2] > area[1] and stairs[1] > stairs[2], (area, stairs)
    assert not errors, errors
    page.context.close()


@pytest.mark.parametrize("state,words", [
    ("no_pose", "doesn't know where it is on the map yet"),
    ("not_current", "marked on another map"),
    ("stale", "won't drive toward the stairs"),
    ("lost", "won't drive toward the stairs"),
])
def test_stairs_not_in_force_are_said_with_the_panel_closed(browser, twin_server, brain, state, words):
    """S8: never paused silently -- the line under Drive's map, operator
    voice, the no-go panel closed; gone again when armed."""
    m = _house()
    block = {"now": dict(ARMED, state=state, reach_m=1.0 if state in ("stale", "lost") else None)}
    page, errors, _, _ = _open(browser, twin_server, brain(m), m)
    _stairs_health(page, block)
    sync_api.expect(page.locator("#nogo-panel")).to_be_hidden()
    sync_api.expect(page.locator("#stairs-state")).to_be_visible(timeout=6000)
    sync_api.expect(page.locator("#stairs-state")).to_contain_text(words)
    if state == "no_pose":
        bars = _bars(page)
        _shot(page, "not-in-force", anchor="#stairs-state")
        assert _clean(bars), bars
    block["now"] = ARMED
    sync_api.expect(page.locator("#stairs-state")).to_be_hidden(timeout=6000)
    assert not errors, errors
    page.context.close()


def test_nothing_is_said_with_no_stairs_marked(browser, twin_server, brain):
    m = _house()
    block = {"now": dict(ARMED, state="none", zones=0, stored_maps=0)}
    page, errors, _, _ = _open(browser, twin_server, brain(m), m)
    _stairs_health(page, block)
    page.wait_for_timeout(2600)
    sync_api.expect(page.locator("#stairs-state")).to_be_hidden()
    assert not errors, errors
    page.context.close()


def test_the_stairs_drawing_state_meets_3132s_bars(browser, twin_server, brain):
    m = _house()
    _seed([{"x0": 2.6, "y0": 2.0, "x1": 3.4, "y1": 2.8, "kind": "stairs"}])
    page, errors, _, _ = _open(browser, twin_server, brain(m), m)
    page.click("#btn-nogo")
    sync_api.expect(page.locator("#nogo-hint")).to_contain_text("1 zone", timeout=5000)
    page.click("#nogo-stairs")
    bars = _bars(page)
    assert _clean(bars), bars
    assert not errors, errors
    page.context.close()
