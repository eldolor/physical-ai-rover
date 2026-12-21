# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.398.B: the Drive tab on one phone screen, joystick only for an operator
(docs/plans/ros-alignment/3.398-one-connect.md, B's criteria 1-9; criterion 10
is tests/test_ui_dpad_hold.py and tests/test_ui_joystick_3335.py).

A real Chromium against a live simulator robot server. Each was seen to fail
on the page before, or with its rule taken out (the section file's table).
"""

import contextlib
import json
import time

import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402

from tests.test_ui import _json, browser, private_twin_server  # noqa: F401,E402
from tests.test_ui_dpad_hold import _moving, _until_moving, _until_zero  # noqa: E402
from tests.test_ui_operator_words import jargon_hits  # noqa: E402

expect = sync_api.expect
SIZES = [(390, 664), (430, 740)]
LANDSCAPE = (814, 380)
PAD, BUTTONS = "#joystick", "#btn-forward"
CONTROLS = {"pad": (PAD, "#btn-joystick-stop"),
            "buttons": (BUTTONS, "#btn-left", "#btn-stop", "#btn-right", "#btn-reverse")}


class Robot:
    """What the robot server's /health and /wheels say, changeable live."""

    def __init__(self, page, url):
        self.ros, self.wheels = False, True
        page.route(url + "/health", self._health)
        page.route(url + "/wheels", self._wheels)

    def _health(self, route):
        with contextlib.suppress(sync_api.Error):
            r = route.fetch()
            body = r.json()
            body["drive"] = {**(body.get("drive") or {}), "mode": "ros" if self.ros else "direct"}
            route.fulfill(response=r, body=json.dumps(body))

    def _wheels(self, route):
        with contextlib.suppress(sync_api.Error):
            if route.request.method == "GET" and not self.wheels:
                route.fulfill(status=200, content_type="application/json", body='{"usable": false}')
            else:
                route.continue_()


@pytest.fixture
def drive(browser, private_twin_server):  # noqa: F811
    """drive(size, ros=, wheels=, engineer=, saved=) -> (page, robot, url)."""
    pages = []

    def open_(size=SIZES[0], ros=False, wheels=True, engineer=False, saved=None, control="pad"):
        ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, legacy_tab=None)
        seed = {"vp_active_tab": "drive", "vp_debug_readouts": "1" if engineer else "0", **(saved or {})}
        ctx.add_init_script("(() => { const s = %s; for (const k in s)"
                            " if (localStorage.getItem(k) === null) localStorage.setItem(k, s[k]); })()"
                            % _json(seed))
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        robot = Robot(page, private_twin_server)
        robot.ros, robot.wheels = ros, wheels
        page.goto(private_twin_server, wait_until="load")
        pages.append((page, errors))
        page.wait_for_function("() => !document.getElementById('btn-stop').disabled", timeout=15000)
        expect(page.locator(CONTROLS[control][0])).to_be_visible(timeout=15000)
        if control == "pad":
            expect(page.locator(PAD)).to_have_attribute("aria-disabled", "false", timeout=15000)
        page.wait_for_function("() => !document.getElementById('map-inset').hidden", timeout=15000)
        page.wait_for_timeout(300)
        return page, robot, private_twin_server
    yield open_
    for page, errors in pages:
        with contextlib.suppress(sync_api.Error):
            page.mouse.up()
        page.unroute_all(behavior="ignoreErrors")
        page.context.close()
        assert not errors, errors


BOX = """(sel) => { const r = document.querySelector(sel).getBoundingClientRect();
    return {left: r.left, top: r.top, right: r.right, bottom: r.bottom, w: r.width, h: r.height}; }"""


def _on_screen(page, *sels):
    """Each part wholly above the tab bar and inside the width, at the top of
    the page, all in one reading."""
    page.evaluate("() => window.scrollTo(0, 0)")
    limit = page.evaluate(BOX, ".tab-bar")["top"]
    width = page.evaluate("() => document.documentElement.clientWidth")
    for sel in sels:
        b = page.evaluate(BOX, sel)
        assert b["h"] > 0, (sel, "is not on screen")
        assert b["top"] >= 0 and b["bottom"] <= limit + 0.5, (sel, b, "tab bar at", limit)
        assert b["left"] >= 0 and b["right"] <= width + 0.5, (sel, b)
    assert page.evaluate("() => document.documentElement.scrollWidth") <= width


def _hold_left(page):
    b = page.locator(PAD).bounding_box()
    cx, cy = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
    page.mouse.move(cx, cy)
    page.mouse.down()
    page.mouse.move(cx - 0.9 * b["width"] / 2, cy, steps=3)


# ---- 1, 2: one screen, and it moves ----

@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("control", ["pad", "buttons"])
def test_the_view_the_map_and_the_controls_share_one_screen(drive, size, control):
    page, _, _ = drive(size, ros=control == "buttons", control=control)
    _on_screen(page, "#fpv-canvas", "#map-inset", *CONTROLS[control])
    assert page.evaluate(BOX, "#fpv-canvas")["w"] >= 200
    if control == "pad":
        assert page.evaluate(BOX, PAD)["w"] >= 200
    for sel in CONTROLS[control]:
        assert page.evaluate(BOX, sel)["h"] >= 44, sel


def test_a_battery_banner_shrinks_the_view_and_keeps_stop_on_screen(drive):
    page, _, url = drive()
    before = page.evaluate(BOX, "#fpv-canvas")["w"]
    page.route(url + "/battery", lambda r: r.fulfill(
        status=200, content_type="application/json", body=_json(
            {"usable": True, "v": 10.18, "level": "reserve",
             "ladder": {"reserve_s": 10.0, "poweroff_in_s": 110.0, "reserve_speed": 20}})))
    expect(page.locator("#battery-banner")).to_be_visible(timeout=15000)
    page.wait_for_timeout(300)
    _on_screen(page, "#fpv-canvas", *CONTROLS["pad"])
    assert page.evaluate(BOX, "#fpv-canvas")["w"] < before


@pytest.mark.parametrize("size", SIZES)
def test_the_picture_and_the_map_move_during_a_held_turn(drive, size):
    page, _, url = drive(size)
    shot = "() => ['fpv-canvas', 'map-inset'].map(id => document.getElementById(id).toDataURL())"
    before = page.evaluate(shot)
    _hold_left(page)
    assert _until_moving(url)
    during = before
    for _ in range(40):
        page.wait_for_timeout(100)
        during = page.evaluate(shot)
        if during[0] != before[0] and during[1] != before[1]:
            break
    assert _moving(url), "the turn had ended"
    # While held, with the STOP bar up, everything is still in view.
    _on_screen(page, "#fpv-canvas", "#map-inset", *CONTROLS["pad"])
    page.mouse.up()
    changed = [a != b for a, b in zip(before, during)]
    assert changed[0], "the camera view did not change"
    assert changed[1], "the map inset did not change"


def test_the_view_is_read_one_at_a_time_and_only_while_driving(drive):
    page, _, url = drive()
    out, worst, asked = [0], [0], [0]

    def frame(route):
        with contextlib.suppress(sync_api.Error):
            route.continue_()

    def sent(r):
        if "/frame" in r.url:
            asked[0] += 1
            out[0] += 1
            worst[0] = max(worst[0], out[0])

    def done(r):
        if "/frame" in r.url:
            out[0] -= 1
    page.route(url + "/frame*", frame)
    page.on("request", sent)
    page.on("requestfinished", done)
    page.on("requestfailed", done)
    _hold_left(page)
    page.wait_for_timeout(2000)
    held = asked[0]
    page.mouse.up()
    page.wait_for_timeout(1000)
    after = asked[0]
    page.wait_for_timeout(1000)
    assert 3 <= held <= 7, held                 # 400 ms apart
    assert after - held <= 2 and asked[0] == after, (held, after, asked[0])
    assert worst[0] == 1, worst[0]


# ---- 3, 7: the switch ----

@pytest.mark.parametrize("saved", [None, "buttons", "joystick"])
def test_an_operator_has_the_joystick_and_no_switch(drive, saved):
    page, _, _ = drive(saved={"vp_drive_controls": saved} if saved else None)
    assert page.locator(PAD).is_visible()
    for sel in (".drive-mode-row", ".dpad", ".turn-step-row"):
        assert not page.locator(sel).is_visible(), sel
    assert page.evaluate("() => localStorage.getItem('vp_drive_controls')") == saved


def test_engineer_mode_keeps_the_switch_the_buttons_and_the_turn_sizes(drive):
    page, _, _ = drive(engineer=True, control="buttons")
    for sel in (".drive-mode-row", ".dpad", ".turn-step-row"):
        assert page.locator(sel).is_visible(), sel
    page.click('.drive-mode-btn[data-drive-mode="joystick"]')
    assert page.locator(PAD).is_visible() and not page.locator(".dpad").is_visible()
    page.reload(wait_until="load")
    expect(page.locator(PAD)).to_be_visible()
    page.click('.drive-mode-btn[data-drive-mode="buttons"]')
    assert page.locator(".dpad").is_visible()
    # Off: the operator's joystick at once. On again: the saved buttons.
    flip = "() => document.getElementById('cfg-debug-readouts').click()"
    page.evaluate(flip)
    assert page.locator(PAD).is_visible() and not page.locator(".drive-mode-row").is_visible()
    page.evaluate(flip)
    assert page.locator(".dpad").is_visible()


# ---- 4, 5: where the joystick cannot drive ----

@pytest.mark.parametrize("why", ["ros", "wheels"])
def test_the_buttons_stand_in_say_why_and_drive(drive, why):
    page, robot, url = drive(ros=why == "ros", wheels=why != "wheels", control="buttons")
    assert not page.locator(PAD).is_visible()
    reason = page.locator("#dpad-reason")
    assert "joystick can't drive" in reason.inner_text() and jargon_hits(reason.inner_text()) == []
    posts = []
    page.on("request", lambda r: posts.append(r.post_data_json) if r.url.endswith("/action") else None)
    page.click("#btn-left")
    expect(page.locator("#log .entry").first).to_be_visible(timeout=5000)
    assert posts and posts[0]["action"] == "LEFT", posts
    # It can drive again: the pad comes back by itself.
    robot.ros, robot.wheels = False, True
    expect(page.locator(PAD)).to_be_visible(timeout=12000)
    assert not reason.is_visible()


@pytest.mark.parametrize("control", ["pad", "buttons"])
def test_losing_the_robot_never_flips_the_control(drive, control):
    page, _, url = drive(ros=control == "buttons", control=control)
    page.evaluate("""() => { window.__flips = 0; new MutationObserver(m => window.__flips++)
        .observe(document.getElementById('joystick-wrap'), {attributes: true, attributeFilter: ['hidden']}); }""")
    page.route(url + "/frame*", lambda r: r.abort())
    connect = "() => document.getElementById('btn-connect').click()"
    page.evaluate(connect)
    page.wait_for_function("() => document.getElementById('btn-stop').disabled")
    sel = CONTROLS[control][0]
    assert page.locator(sel).is_visible()
    if control == "pad":
        assert page.locator(PAD).get_attribute("aria-disabled") == "true"
        assert "Connect" in page.locator("#joystick-reason").inner_text()
    page.unroute(url + "/frame*")
    page.evaluate(connect)
    page.wait_for_function("() => !document.getElementById('btn-stop').disabled", timeout=15000)
    page.wait_for_timeout(1500)
    assert page.locator(sel).is_visible()
    assert page.evaluate("() => window.__flips") == 0


def test_a_page_with_no_robot_shows_the_pad_off(browser, private_twin_server):  # noqa: F811
    ctx = browser.new_context(viewport={"width": 390, "height": 664}, legacy_tab=None)
    ctx.add_init_script("localStorage.setItem('vp_active_tab', 'drive');"
                        "localStorage.setItem('vp_server_url', 'http://127.0.0.1:9');")
    page = ctx.new_page()
    page.goto(private_twin_server.replace("127.0.0.1", "localhost"), wait_until="load")
    expect(page.locator("#joystick-reason")).to_contain_text("Connect to the robot")
    assert page.locator(PAD).get_attribute("aria-disabled") == "true"
    _on_screen(page, "#fpv-canvas", *CONTROLS["pad"])
    ctx.close()


# ---- 6: never under a finger ----

def test_the_pad_is_not_swapped_under_a_finger(drive):
    page, robot, url = drive()
    _hold_left(page)
    assert _until_moving(url)
    robot.ros = True                       # /health now says ROS drives
    page.wait_for_timeout(1800)            # three polls and more
    assert page.locator(PAD).is_visible(), "the pad went while a finger was on it"
    page.mouse.up()
    expect(page.locator(BUTTONS)).to_be_visible(timeout=3000)
    assert _until_zero(url, time.monotonic(), page=page) < 1.5


def test_the_buttons_are_not_swapped_under_a_finger(drive):
    page, robot, _ = drive(ros=True, control="buttons")
    b = page.locator("#btn-left").bounding_box()
    page.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
    page.mouse.down()
    robot.ros = False
    page.wait_for_timeout(1800)
    assert page.locator("#btn-left").is_visible(), "the buttons went while one was pressed"
    page.mouse.up()
    expect(page.locator(PAD)).to_be_visible(timeout=3000)


# ---- 8: STOP on a phone on its side ----

@pytest.mark.parametrize("engineer", [False, True])
@pytest.mark.parametrize("control", ["pad", "buttons"])
def test_stop_is_clear_of_the_tab_bar_in_landscape(drive, engineer, control):
    page, _, _ = drive(LANDSCAPE, ros=control == "buttons" and not engineer, engineer=engineer,
                       saved={"vp_drive_controls": "joystick" if control == "pad" else "buttons"},
                       control=control)
    _on_screen(page, "#fpv-canvas", *CONTROLS[control])


# ---- 9: the words ----

@pytest.mark.parametrize("control, words", [("pad", "with the joystick"), ("buttons", "with the arrow buttons")])
def test_the_battery_message_names_the_control_on_screen(drive, control, words):
    page, robot, url = drive(ros=control == "buttons", control=control)
    page.route(url + "/battery", lambda r: r.fulfill(
        status=200, content_type="application/json", body=_json(
            {"usable": True, "v": 10.18, "level": "reserve",
             "ladder": {"reserve_s": 10.0, "poweroff_in_s": 110.0, "reserve_speed": 20}})))
    expect(page.locator("#battery-body")).to_contain_text(words, timeout=15000)
    if control == "buttons":               # and follows it
        robot.ros = False
        expect(page.locator("#battery-body")).to_contain_text("with the joystick", timeout=8000)


def test_no_operator_text_says_d_pad():
    """An operator has a joystick; the stand-in's buttons have arrows."""
    from tests.test_twin_strings import table
    said = {k: v for k, v in table()["op"].items()
            if "d-pad" in v.lower() or "arrows" in v.lower()}
    assert not said, said
