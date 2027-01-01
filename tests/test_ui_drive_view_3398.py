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

from tests.conftest import TAP_MIN_PX  # noqa: E402
from tests.test_ui import _json, browser, private_twin_server  # noqa: F401,E402
from tests.test_ui_dpad_hold import _moving, _posts, _record, _until_moving, _until_zero  # noqa: E402
from tests.test_ui_operator_words import jargon_hits  # noqa: E402

expect = sync_api.expect
SIZES = [(390, 664), (430, 740)]
LANDSCAPE = (814, 380)
PAD, BUTTONS = "#joystick", "#btn-forward"
CONTROLS = {"pad": (PAD, "#btn-joystick-stop"),
            "buttons": (BUTTONS, "#btn-left", "#btn-stop", "#btn-right", "#btn-reverse")}


RESERVE = {"usable": True, "v": 10.18, "level": "reserve",
           "ladder": {"reserve_s": 10.0, "poweroff_in_s": 110.0, "reserve_speed": 20}}


class Robot:
    """What the robot server's /health and /wheels say, changeable live."""

    def __init__(self, page, url):
        self.ros, self.wheels = False, True       # wheels: True, False (no geometry), a status, None (no answer)
        self.tilt, self.env, self.battery, self.pose = False, False, False, {}
        page.route(url + "/health", self._health)
        page.route(url + "/wheels", self._wheels)
        page.route(url + "/battery", self._battery)
        page.route(url + "/world/pose", self._pose)

    def _health(self, route):
        with contextlib.suppress(sync_api.Error):
            r = route.fetch()
            body = r.json()
            body["drive"] = {**(body.get("drive") or {}), "mode": "ros" if self.ros else "direct"}
            if self.tilt:
                body["tilt"] = {"state": "holding", "last_trip": {"end": "front", "drop_cm": 3.1}}
            if self.env:
                body["env_label"] = "staging"
            route.fulfill(response=r, body=json.dumps(body))

    def _battery(self, route):
        with contextlib.suppress(sync_api.Error):
            if self.battery:
                route.fulfill(status=200, content_type="application/json", body=_json(RESERVE))
            else:
                route.continue_()

    def _pose(self, route):
        with contextlib.suppress(sync_api.Error):
            if self.pose:
                r = route.fetch()
                pose = {**r.json(), **self.pose}
                route.fulfill(response=r, body=json.dumps({k: v for k, v in pose.items() if v != "missing"}))
            else:
                route.continue_()

    def _wheels(self, route):
        with contextlib.suppress(sync_api.Error):
            if route.request.method == "GET" and self.wheels is None:
                return
            if route.request.method == "GET" and self.wheels not in (True, False):
                route.fulfill(status=self.wheels, content_type="application/json", body='{"detail": "x"}')
            elif route.request.method == "GET" and not self.wheels:
                route.fulfill(status=200, content_type="application/json", body='{"usable": false}')
            else:
                route.continue_()


@pytest.fixture
def drive(browser, private_twin_server):  # noqa: F811
    """drive(size, ros=, wheels=, engineer=, saved=) -> (page, robot, url)."""
    pages = []

    def open_(size=SIZES[0], ros=False, wheels=True, engineer=False, saved=None, control="pad", env=False):
        ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, legacy_tab=None)
        seed = {"vp_active_tab": "drive", "vp_debug_readouts": "1" if engineer else "0", **(saved or {})}
        ctx.add_init_script("(() => { const s = %s; for (const k in s)"
                            " if (localStorage.getItem(k) === null) localStorage.setItem(k, s[k]); })()"
                            % _json(seed))
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        robot = Robot(page, private_twin_server)
        robot.ros, robot.wheels, robot.env = ros, wheels, env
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
        assert page.evaluate(BOX, sel)["h"] >= TAP_MIN_PX, sel


def test_a_battery_banner_leaves_the_view_and_stop_as_they_were(drive):
    page, _, url = drive()
    before = page.evaluate(BOX, "#fpv-canvas")["w"]
    page.route(url + "/battery", lambda r: r.fulfill(
        status=200, content_type="application/json", body=_json(
            {"usable": True, "v": 10.18, "level": "reserve",
             "ladder": {"reserve_s": 10.0, "poweroff_in_s": 110.0, "reserve_speed": 20}})))
    expect(page.locator("#battery-banner")).to_be_visible(timeout=15000)
    page.wait_for_timeout(300)
    _on_screen(page, "#fpv-canvas", *CONTROLS["pad"])
    assert page.evaluate(BOX, "#fpv-canvas")["w"] == before      # 3.458.B: it lies over the view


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
    expect(page.locator("#log .entry").first).to_be_attached(timeout=5000)   # Engineer mode's log (3.399.C)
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


# ---- 11: GET /wheels that fails or never answers ----

@pytest.mark.parametrize("wheels", [404, 500, None])
def test_the_buttons_stand_in_when_the_wheels_do_not_answer(drive, wheels):
    page, robot, _ = drive(wheels=wheels, control="buttons")
    said = page.locator("#dpad-reason").inner_text()
    assert "didn't answer" in said and jargon_hits(said) == [], said
    posts = []
    page.on("request", lambda r: posts.append(r.post_data_json) if r.url.endswith("/action") else None)
    page.click("#btn-left")
    expect(page.locator("#log .entry").first).to_be_attached(timeout=5000)   # Engineer mode's log (3.399.C)
    assert posts and posts[0]["action"] == "LEFT", posts
    # A later read is good, while a button is pressed: only on release.
    b = page.locator("#btn-stop").bounding_box()
    page.mouse.move(b["x"] + 20, b["y"] + 20)
    page.mouse.down()
    robot.wheels = True
    page.wait_for_function("() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'",
                           timeout=15000)
    assert page.locator("#btn-stop").is_visible(), "swapped under a finger"
    page.mouse.up()
    expect(page.locator(PAD)).to_be_visible(timeout=3000)


# ---- 12: nothing covers a control ----

# Points on each control's own edge (the pad's rim, a button inside its
# rounded corners) and what a finger there would touch. Toasts pass by
# themselves and are taken out; the STOP bar is put up and down by hand, in
# the same reading, so its own poll cannot undo it.
COVERED = """([sels, bar]) => {
  document.querySelectorAll('.toast').forEach(t => t.remove());
  const stop = document.getElementById('stop-bar'), was = stop.hidden;
  stop.hidden = !bar; document.body.classList.toggle('stop-bar-on', bar);
  window.scrollTo(0, 0);
  const bad = [];
  for (const sel of sels) {
    const e = document.querySelector(sel), r = e.getBoundingClientRect(), pts = [];
    if (!r.width) { bad.push([sel, 'not shown']); continue; }
    const cx = (r.left + r.right) / 2, cy = (r.top + r.bottom) / 2;
    if (sel === '#joystick') for (let i = 0; i < 16; i++)
      pts.push([cx + (r.width / 2 - 2) * Math.cos(i * Math.PI / 8), cy + (r.height / 2 - 2) * Math.sin(i * Math.PI / 8)]);
    else { const c = Math.max(2, parseFloat(getComputedStyle(e).borderTopLeftRadius) / 2);
      for (const x of [r.left + c, cx, r.right - c]) for (const y of [r.top + c, cy, r.bottom - c]) pts.push([x, y]); }
    for (const [x, y] of pts) { const hit = document.elementFromPoint(x, y);
      if (!hit || !e.contains(hit)) bad.push([sel, Math.round(x), Math.round(y), hit ? (hit.id || hit.className) : 'off screen']); }
  }
  stop.hidden = was; document.body.classList.toggle('stop-bar-on', !was);
  return bad; }"""
# A held look button brings the bar up: over the button, it ended the hold.
IN_THE_ROW = """() => { const stop = document.getElementById('stop-bar'), was = stop.hidden;
  stop.hidden = false; const bar = stop.getBoundingClientRect(); stop.hidden = was;
  return [...document.querySelectorAll('#tab-drive button')].filter(b => { const r = b.getBoundingClientRect();
    return r.height && r.bottom > bar.top + 1 && r.top < bar.bottom - 1; }).map(b => b.id); }"""
ALL_SIZES = [LANDSCAPE, (430, 740), (390, 664), (360, 560)]


def _banners(page, robot, battery, tilt):
    robot.battery, robot.tilt = battery, tilt
    page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")      # both polls, now
    for sel, on in (("#battery-banner", battery), ("#tilt-alert", tilt)):
        loc = expect(page.locator(sel))
        (loc.to_be_visible if on else loc.to_be_hidden)(timeout=15000)
    page.wait_for_timeout(200)


@pytest.mark.parametrize("size", ALL_SIZES)
@pytest.mark.parametrize("control", ["pad", "buttons"])
@pytest.mark.parametrize("env", [False, True])
def test_no_banner_or_bar_covers_a_control(drive, size, control, env):
    page, robot, _ = drive(size, ros=control == "buttons", control=control, env=env)
    if env:
        expect(page.locator("#env-banner")).to_be_visible()
    bad, tops = {}, set()
    for battery, tilt in ((False, False), (True, False), (False, True), (True, True)):
        _banners(page, robot, battery, tilt)
        for bar in (False, True):
            covered = page.evaluate(COVERED, [list(CONTROLS[control]), bar])
            if covered:
                bad[(battery, tilt, bar)] = covered[:3]
        tops.add(page.evaluate(BOX, CONTROLS[control][0])["top"])
        assert page.evaluate(IN_THE_ROW) == [], (battery, tilt)
        assert page.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth")
    assert not bad, bad
    assert max(tops) - min(tops) <= 1, ("a banner moved the control", tops)
    if control == "pad":
        assert page.evaluate(BOX, PAD)["w"] >= 200
    # The banners' own way out is on screen too.
    assert page.evaluate(COVERED, [["#btn-tilt-clear"], True]) == []


@pytest.mark.parametrize("size", ALL_SIZES)
def test_a_banner_mid_hold_moves_nothing_under_the_finger(drive, size):
    page, robot, url = drive(size)
    _hold_left(page)
    assert _until_moving(url)
    expect(page.locator("#stop-bar")).to_be_visible(timeout=5000)
    before = page.evaluate(BOX, PAD)
    _banners(page, robot, True, False)
    assert _moving(url), "the turn had ended"
    after = page.evaluate(BOX, PAD)
    assert max(abs(before[k] - after[k]) for k in before) <= 1, (before, after)
    assert page.evaluate(COVERED, [list(CONTROLS["pad"]), True]) == []


# ---- 19: a still finger never gains speed ----

@pytest.mark.parametrize("size", [(430, 932), LANDSCAPE])
@pytest.mark.parametrize("change", ["banners", "scroll"])
def test_a_layout_change_mid_hold_is_no_new_command(drive, size, change):
    page, robot, url = drive(size)
    posts = []
    page.on("request", lambda r: posts.append(r.post_data_json)
            if r.method == "POST" and r.url.endswith("/wheels") else None)

    def command():
        page.wait_for_timeout(700)                   # the newest is posted every 250 ms
        return posts[-1]["left_rad_s"], posts[-1]["right_rad_s"]

    def apart(a, b):
        return max(abs(x - y) for x, y in zip(a, b))
    b = page.evaluate(BOX, PAD)
    x, y = b["left"] + b["w"] / 2 - 50, b["top"] + b["h"] / 2          # half a left turn
    page.mouse.move(x + 50, y)
    page.mouse.down()
    page.mouse.move(x, y, steps=3)
    assert _until_moving(url)
    first = command()
    page.mouse.move(x, y - 1)
    second = command()
    pixel = apart(first, second)
    assert pixel > 0
    pad, knob = page.evaluate(BOX, PAD), page.evaluate(BOX, "#joystick-knob")
    if change == "banners":
        _banners(page, robot, True, True)
    else:
        page.evaluate("() => window.scrollTo(0, 60)")
        page.wait_for_timeout(200)
        assert page.evaluate("() => window.scrollY") > 30
    assert apart(command(), second) < 1e-9, "a still finger's command changed"
    page.mouse.move(x, y - 2)
    third = command()
    assert _moving(url), "the hold had ended"
    assert apart(second, third) <= pixel * 1.05, (second, third, "a pixel is", pixel)
    now, dot = page.evaluate(BOX, PAD), page.evaluate(BOX, "#joystick-knob")
    assert max(abs(now[k] - pad[k]) for k in pad) <= 1, (pad, now)
    assert max(abs(dot[k] - knob[k]) for k in knob) <= 2, (knob, dot)
    page.mouse.up()
    assert _until_zero(url, time.monotonic(), page=page) < 1.5
    page.wait_for_timeout(300)
    assert page.evaluate("() => document.getElementById('drive-controls').style.transform") == ""
    assert page.evaluate(COVERED, [list(CONTROLS["pad"]), True]) == []
    # Settled: what a page opened with these banners has.
    settled = page.evaluate(BOX, PAD)
    page.evaluate("() => window.dispatchEvent(new Event('resize'))")
    assert page.evaluate(BOX, PAD) == settled


# ---- 20, 21: what ends a hold ----

# A finger on LEFT. A mouse gets a pointerleave when the button moves away from
# under it, which ends the hold by itself; a finger lying still does not.
FINGER = """types => types.forEach(type => document.getElementById('btn-left').dispatchEvent(new PointerEvent(type,
    {pointerId: 7, pointerType: 'touch', isPrimary: true, button: 0, detail: type === 'click' ? 1 : 0,
     bubbles: true, cancelable: true})))"""


@pytest.mark.parametrize("control", ["pad", "buttons"])
@pytest.mark.parametrize("quick", [False, True])
def test_turning_the_phone_ends_the_hold(drive, control, quick):
    page, _, url = drive((430, 932), engineer=control == "buttons", control=control)
    _record(page)

    def press():
        if control == "pad":
            _hold_left(page)
            return
        page.evaluate(FINGER, ["pointerdown"])
    press()
    if not quick:                          # quick: turned before the press has driven
        page.wait_for_timeout(700)         # its posts pass through this test's own route
        assert _until_moving(url)
    page.set_viewport_size({"width": 932, "height": 430})
    assert _until_zero(url, time.monotonic(), page=page) < 1.5
    page.wait_for_timeout(300)
    posts = _posts(page)
    if posts:
        assert posts[-1]["route"] == "/wheels" and not any(posts[-1]["body"].values()), posts[-1]
    # The finger is still down, moves, and is lifted: nothing more is sent.
    x, y = page.evaluate("() => [innerWidth / 2, innerHeight / 2]")
    page.mouse.move(x, y, steps=4)
    page.wait_for_timeout(600)
    if control == "pad":
        page.mouse.up()
    else:
        page.evaluate(FINGER, ["pointerup", "click"])
    page.wait_for_timeout(300)
    assert len(_posts(page)) == len(posts), _posts(page)[len(posts):]
    page.evaluate("() => window.scrollTo(0, 0)")
    press()
    page.wait_for_timeout(700)
    assert _until_moving(url), "a new press does not drive"
    if control == "buttons":
        page.evaluate(FINGER, ["pointerup"])


@pytest.mark.parametrize("to", ["same", "another"])
@pytest.mark.parametrize("wheels", [500, None])
def test_only_another_address_ends_a_hold_when_the_wheels_do_not_answer(drive, to, wheels):
    page, robot, url = drive()
    other = url.replace("127.0.0.1", "localhost")
    page.route(other + "/wheels", robot._wheels)
    _hold_left(page)
    assert _until_moving(url)
    robot.wheels = wheels
    page.evaluate("""u => { document.getElementById('cfg-server-url').value = u;
        document.getElementById('btn-connect').click(); }""", url if to == "same" else other)
    page.wait_for_timeout(4500)
    held = "holding" in page.get_attribute(PAD, "class")
    assert held == (to == "same")
    if to == "same":
        assert _moving(url) and page.locator(PAD).is_visible()
        # Lost, it ends.
        page.route(url + "/frame*", lambda r: r.abort())
        page.evaluate("() => document.getElementById('btn-connect').click()")
        page.wait_for_function("() => !document.getElementById('joystick').classList.contains('holding')", timeout=5000)
    assert _until_zero(url, time.monotonic(), page=page) < 1.5


# ---- 13-16: the reads behind the view ----

# window.__net.late[path] = ms: asked at once, answered that much later.
# null: never answered. It keeps how many of each path were out at once.
NET = """() => { const real = window.fetch, net = window.__net = {late: {}, asked: {}, out: {}, worst: {}};
  window.fetch = function (url, opts) {
    const u = new URL(url, location.href), p = u.pathname, s = opts && opts.signal;
    net.asked[p] = (net.asked[p] || 0) + 1;
    net.out[p] = (net.out[p] || 0) + 1;
    net.worst[p] = Math.max(net.worst[p] || 0, net.out[p]);
    const late = net.late[p];
    const ended = new Promise((_, no) => { if (s) s.addEventListener('abort', () => no(new DOMException('aborted', 'AbortError'))); });
    const answer = late === null ? new Promise(() => {}) : real.apply(window, arguments).then(r =>
      late ? new Promise(ok => setTimeout(() => ok(r), late)) : r);
    return Promise.race([answer, ended]).finally(() => { net.out[p]--; });
  }; }"""
LATE = "([p, ms]) => { window.__net.late[p] = ms; }"
ASKED = "p => window.__net.asked[p] || 0"


def test_a_press_during_the_last_read_is_followed(drive):
    page, _, url = drive()
    page.evaluate(NET)
    page.evaluate(LATE, ["/frame", 1200])
    _hold_left(page)
    assert _until_moving(url)
    page.wait_for_timeout(1000)
    page.mouse.up()
    page.wait_for_timeout(1300)              # the last read is out now
    assert page.evaluate("() => window.__net.out['/frame']") == 1, "no last read to press during"
    _hold_left(page)
    page.evaluate(LATE, ["/frame", 0])
    page.wait_for_timeout(1500)              # that read ends
    before = page.evaluate(ASKED, "/frame")
    page.wait_for_timeout(1500)
    assert _moving(url)
    assert page.evaluate(ASKED, "/frame") - before >= 2, "the second hold was not followed"


def test_slow_side_reads_do_not_pile_up(drive):
    page, _, _ = drive()
    page.evaluate(NET)
    paths = ["/depth", "/odometry", "/world/pose"]
    for p in paths:
        page.evaluate(LATE, [p, 1500])
    _hold_left(page)
    page.wait_for_timeout(4000)
    page.mouse.up()
    worst = page.evaluate("() => window.__net.worst")
    assert {p: worst[p] for p in paths} == dict.fromkeys(paths, 1), worst
    # What was asked for while one was out is read once it is in.
    held = {p: page.evaluate(ASKED, p) for p in paths}
    page.wait_for_timeout(4000)
    more = {p: page.evaluate(ASKED, p) - held[p] for p in paths}
    assert all(1 <= n <= 2 for n in more.values()), more


def test_a_frame_that_never_answers_does_not_end_the_following(drive):
    page, _, url = drive()
    page.evaluate(NET)
    page.evaluate(LATE, ["/frame", None])
    _hold_left(page)
    assert _until_moving(url)
    page.wait_for_timeout(500)
    page.evaluate(LATE, ["/frame", 0])
    before = page.evaluate(ASKED, "/frame")
    page.wait_for_function("n => window.__net.asked['/frame'] >= n + 2", arg=before, timeout=12000)
    assert _moving(url)


def test_an_older_frame_never_draws_over_a_newer_one(drive):
    page, _, _ = drive(engineer=True, control="buttons")
    shot = "() => document.getElementById('fpv-canvas').toDataURL()"
    before = page.evaluate(shot)
    page.click("#btn-left")
    page.wait_for_function("([f, was]) => eval(f)() !== was", arg=[shot, before])
    turned = page.evaluate(shot)
    page.evaluate(NET)
    # Back to `before`, its picture held up; then `turned` again, at once.
    page.evaluate(LATE, ["/frame", 2500])
    page.click("#btn-right")
    page.wait_for_function("() => window.__net.out['/frame'] === 1")
    page.wait_for_timeout(300)
    page.evaluate(LATE, ["/frame", 0])
    page.click("#btn-left")
    page.wait_for_function("() => window.__net.asked['/frame'] === 2 && window.__net.out['/frame'] === 1")
    page.wait_for_function("() => window.__net.out['/frame'] === 0")
    page.wait_for_timeout(500)
    assert page.evaluate(shot) == turned, "the older picture came back"


def test_a_late_frame_is_not_a_second_sighting(drive):
    page, _, url = drive(engineer=True, control="buttons")

    def with_a_mug(route):
        with contextlib.suppress(sync_api.Error):
            r = route.fetch()
            route.fulfill(response=r, body=json.dumps({**r.json(), "objects_visible": ["mug"]}))
    page.route(url + "/frame", with_a_mug)
    page.evaluate(NET)
    seen = "async () => (await import('./js/state.js')).state.sightings.length"
    before = page.evaluate(seen)
    page.evaluate(LATE, ["/frame", 2000])
    page.evaluate("() => document.getElementById('btn-connect').click()")        # its frame comes last
    page.evaluate(LATE, ["/frame", 0])
    page.click("#btn-left")
    page.wait_for_function("() => window.__net.asked['/frame'] === 2 && window.__net.out['/frame'] === 1")
    page.wait_for_function("() => window.__net.out['/frame'] === 0")
    page.wait_for_timeout(300)
    assert page.evaluate(seen) - before == 1
    # The connect that got it still connects.
    assert page.evaluate("() => document.getElementById('connection-status').classList.contains('is-ok')")


@pytest.mark.parametrize("its_frame", ["answers", "is still out"])
def test_another_robots_late_pose_is_not_drawn(drive, its_frame):
    """With its first frame still out, the new robot has started no read of
    its own to end the old one's."""
    page, _, url = drive(engineer=True, control="buttons")
    other = url.replace("127.0.0.1", "localhost")
    page.route(other + "/world/pose", lambda r: r.fulfill(
        status=200, content_type="application/json", body='{"usable": false}'))
    page.evaluate(NET)
    page.evaluate(LATE, ["/world/pose", 2500])
    page.click("#btn-left")
    page.wait_for_function("() => window.__net.out['/world/pose'] >= 1")
    page.evaluate(LATE, ["/world/pose", 0])
    if its_frame == "is still out":
        page.evaluate(LATE, ["/frame", None])
    page.evaluate("""u => { document.getElementById('cfg-server-url').value = u;
        document.getElementById('btn-connect').click(); }""", other)
    if its_frame == "is still out":
        page.wait_for_function("() => window.__net.out['/world/pose'] === 0", timeout=5000)
        page.wait_for_timeout(500)
        assert page.evaluate("async () => (await import('./js/state.js')).state.lastPose") is None
        return
    page.wait_for_function("() => document.getElementById('map-inset').hidden", timeout=5000)
    page.wait_for_timeout(3000)
    assert page.locator("#map-inset").is_hidden(), "the other robot's place was drawn"


def test_a_reconnect_does_not_wait_for_the_last_ones_reads(drive):
    page, _, _ = drive(engineer=True, control="buttons")
    page.evaluate(NET)
    page.evaluate(LATE, ["/world/pose", None])
    page.click("#btn-look-center")
    page.wait_for_function("() => window.__net.out['/world/pose'] === 1")
    page.evaluate(LATE, ["/world/pose", 0])
    page.evaluate("() => document.getElementById('btn-connect').click()")       # the same address
    page.wait_for_function("() => window.__net.asked['/world/pose'] >= 2", timeout=5000)
    page.wait_for_function("() => !document.getElementById('map-inset').hidden", timeout=5000)


# ---- 17: the inset ----

def test_the_inset_goes_when_the_robot_does(drive):
    page, _, url = drive()
    page.route(url + "/frame*", lambda r: r.abort())
    page.evaluate("() => document.getElementById('btn-connect').click()")
    page.wait_for_function("() => document.getElementById('btn-stop').disabled")
    page.wait_for_timeout(500)
    assert page.locator("#map-inset").is_hidden()


def test_a_pose_with_no_heading_draws_no_arrow(drive):
    page, robot, _ = drive(engineer=True, control="buttons")
    shot = "() => ['map-inset', 'world-map'].map(id => document.getElementById(id).toDataURL())"
    shots = {}
    for heading in (0.0, 90.0, None, "missing"):
        robot.pose = {"heading_deg": heading}
        page.click("#btn-look-center")
        page.wait_for_timeout(1500)
        assert page.locator("#map-inset").is_visible()
        shots[heading] = page.evaluate(shot)
    assert shots[None] == shots["missing"]
    for i, where in enumerate(("the inset", "the map")):
        assert shots[None][i] not in (shots[0.0][i], shots[90.0][i]), "no heading was drawn as one on " + where


@pytest.mark.parametrize("odometry", [{"usable": True, "distance_m": 1.5}, {"usable": True, "distance_m": 1.5, "heading_deg": None},
                                      {"usable": True, "heading_deg": 90.0}])
def test_the_odometry_line_never_says_nan(drive, odometry):
    page, _, url = drive(engineer=True, control="buttons")
    page.route(url + "/odometry", lambda r: r.fulfill(
        status=200, content_type="application/json", body=_json(odometry)))
    page.click("#btn-look-center")
    line = page.locator("#odometry-readout")
    expect(line).to_contain_text("not reported", timeout=5000)
    said = line.inner_text()
    assert "NaN" not in said and "undefined" not in said, said


# 3.408.B: the STOP bar sits on the tab bar whatever height the system font
# gives it. The tab bar is 62 px with a 12 px label line (Liberation), 63
# with DejaVu Sans, 64 with Inter (3.408.A measured all three). Inter is not
# on every machine, so its 14 px line is forced: the same 64 px bar.
@pytest.mark.parametrize("css", ["", ".tab-btn{font-family:'DejaVu Sans'}", ".tab-btn{line-height:14px}"],
                         ids=["as-served", "dejavu", "inter-height"])
@pytest.mark.parametrize("size", ALL_SIZES)
def test_stop_bar_sits_on_the_tab_bar_in_any_font(drive, size, css):
    page, robot, _ = drive(size, control="pad")
    if css:
        page.add_style_tag(content=css)
        page.set_viewport_size({"width": size[0], "height": size[1] + 1})      # a resize, as a late font gives
        page.set_viewport_size({"width": size[0], "height": size[1]})
        page.wait_for_timeout(400)
    got = page.evaluate("""() => { const t = document.querySelector('.tab-bar').getBoundingClientRect();
      const s = document.getElementById('stop-bar'), was = s.hidden; s.hidden = false;
      const b = s.getBoundingClientRect(); s.hidden = was; return {tab_top: t.top, bar_bottom: b.bottom}; }""")
    assert abs(got["bar_bottom"] - got["tab_top"]) <= 1, got
    assert page.evaluate(IN_THE_ROW) == []


@pytest.mark.parametrize("size", ALL_SIZES)
def test_stop_bar_follows_a_late_font_with_no_resize(drive, size):
    """The ResizeObserver on .tab-bar alone: the style arrives after load and
    the viewport is never touched, so no window resize fires."""
    page, robot, _ = drive(size, control="pad")
    before = page.evaluate("() => document.querySelector('.tab-bar').getBoundingClientRect().height")
    page.add_style_tag(content=".tab-btn{line-height:20px}")
    page.wait_for_function("""() => { const t = document.querySelector('.tab-bar').getBoundingClientRect();
      return t.height > %s + 3 && parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--tab-bar-h')) === t.height; }""" % before,
                           timeout=5000)
    got = page.evaluate("""() => { const t = document.querySelector('.tab-bar').getBoundingClientRect();
      const s = document.getElementById('stop-bar'), was = s.hidden; s.hidden = false;
      const b = s.getBoundingClientRect(); s.hidden = was; return {tab_top: t.top, bar_bottom: b.bottom}; }""")
    assert abs(got["bar_bottom"] - got["tab_top"]) <= 1, got
