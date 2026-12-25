# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.335.C: the Drive tab's joystick drives with smooth wheel commands and
stops on every way a drag can end (docs/plans/ros-alignment/
3.335-teleop-demos.md, step C, bars 1-4, 6 and 7; bar 5 is
tests/test_person_wheels_ends_goal.py).

A real Chromium at a 390 px phone viewport drives a live robot server (the
simulator), as tests/test_ui_dpad_hold.py does for 3.219's held press, whose
helpers these are. "Wheels zero" is the robot's own `GET /wheels`, polled
every 20 ms from here.

`UI_SHOTS=<dir>` keeps the phone-size screenshot of the joystick held.
"""

import json
import math
import os
import tempfile
import time
from unittest import mock

import httpx
import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402,F401

from robot import demo_recorder  # noqa: E402
from tests.conftest import TAP_MIN_PX  # noqa: E402
from tests.test_ui import PHONE, _live_twin_server, browser, private_twin_server  # noqa: F401,E402
from tests.test_ui_dpad_hold import (  # noqa: E402
    STOP_BOUND_S, WATCHDOG_BOUND_S, _bound, _moving, _odometry, _open, _posts, _record,
    _touch, _until_moving, _until_zero)

HOLD_S = 2.0
STRAIGHT_M_S, TURN_RAD_S = 0.30, 1.2          # the verbs' speeds (3.219)
JOY = "#joystick"


def _geometry(url):
    w = httpx.get(url + "/wheels", timeout=2).json()
    return w["wheel_radius_m"], w["track_width_m"]


def _cap(url):
    """The faster verb's wheel rate: no post may ask for more (bar 1d)."""
    r, track = _geometry(url)
    return max(STRAIGHT_M_S / r, TURN_RAD_S * track / 2 / r)


def _wheel_posts(seen, after=0.0):
    return [s for s in seen if s["route"] == "/wheels" and s["t"] > after]


def _drive_posts(seen, after=0.0):
    return [s for s in _wheel_posts(seen, after)
            if s["body"].get("left_rad_s") or s["body"].get("right_rad_s")]


def _assert_capped(page, url):
    cap = _cap(url) * (1 + 1e-9)
    over = [p for p in _wheel_posts(_posts(page))
            if max(abs(p["body"]["left_rad_s"]), abs(p["body"]["right_rad_s"])) > cap]
    assert not over, f"posts above the verbs' wheel rate {cap:.3f}: {over}"


def _joystick(page):
    page.click('.drive-mode-btn[data-drive-mode="joystick"]')
    page.wait_for_function(
        "() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'",
        timeout=8000)
    page.eval_on_selector(JOY, "d => d.scrollIntoView({block: 'center'})")
    box = page.locator(JOY).bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, box["width"] / 2


def _joy_open(browser, url, touch=False, scale=1):
    page, errors = _open(browser, url, touch=touch, scale=scale)
    cx, cy, radius = _joystick(page)
    return page, errors, cx, cy, radius


def _press(page, cx, cy, x, y, radius):
    """The mouse down at the pad's centre, then to (x, y) of the radius
    (right and up)."""
    page.mouse.move(cx, cy)
    page.mouse.down()
    page.mouse.move(cx + x * radius, cy - y * radius, steps=4)


def _held(browser, url, x=0.0, y=1.0):
    page, errors, cx, cy, radius = _joy_open(browser, url)
    _record(page)
    _press(page, cx, cy, x, y, radius)
    assert _until_moving(url), "the joystick never drove the wheels"
    return page, errors, cx, cy, radius


def _turned(h0, h1):
    return (h1 - h0 + 540) % 360 - 180


# ---- bar 1: proportional, inside the verbs' speeds ----

def test_full_forward_covers_ground_through_the_vetting_route(browser, private_twin_server):
    url = private_twin_server
    page, errors, cx, cy, radius = _joy_open(browser, url)
    _record(page)
    answers = []
    page.on("response", lambda r: answers.append(r.json()) if r.url.endswith("/wheels")
            and r.request.method == "POST" else None)
    odo0 = _odometry(url)
    _press(page, cx, cy, 0.0, 1.0, radius)
    time.sleep(HOLD_S)
    page.mouse.up()
    _until_zero(url, time.monotonic(), page=page)
    odo1 = _odometry(url)
    seen = _posts(page)
    posts = _drive_posts(seen)
    gaps = [b["t"] - a["t"] for a, b in zip(posts, posts[1:])]
    dist = odo1["distance_m"] - odo0["distance_m"]
    print(f"\n[3.335.C bar 1a/2] posts={len(posts)} max_gap_ms={max(gaps):.0f} dist_m={dist:.3f}")
    assert dist >= 0.40, (odo0, odo1)
    assert all(p["driver"] == "twin-dpad" for p in _wheel_posts(seen))
    assert max(gaps) <= 400, gaps
    assert not [s for s in seen if s["route"] == "/action"], "the joystick sent a verb"
    drive_answers = [a for a in answers if a.get("applied", {}).get("left_rad_s")]
    assert drive_answers and all(a.get("executed") is True for a in drive_answers), answers
    _assert_capped(page, url)
    assert "JOYSTICK held" in page.locator("#log").inner_text()
    assert not errors, errors
    page.close()


def test_full_left_turns_the_robot_left(browser, private_twin_server):
    url = private_twin_server
    page, errors, cx, cy, radius = _joy_open(browser, url)
    _record(page)
    h0 = _odometry(url)["heading_deg"]
    _press(page, cx, cy, -1.0, 0.0, radius)
    time.sleep(HOLD_S)
    page.mouse.up()
    _until_zero(url, time.monotonic(), page=page)
    turned = _turned(h0, _odometry(url)["heading_deg"])
    print(f"\n[3.335.C bar 1a] full left turned_deg={turned:.1f}")
    assert turned <= -60, turned          # a left turn: the compass heading falls
    # 3.219's LEFT signs: the left wheel back, the right forward.
    posts = _drive_posts(_posts(page))
    assert all(p["body"]["left_rad_s"] < 0 < p["body"]["right_rad_s"] for p in posts), posts
    _assert_capped(page, url)
    assert not errors, errors
    page.close()


def test_half_forward_asks_half_the_rate(browser, private_twin_server):
    url = private_twin_server
    page, errors, cx, cy, radius = _held(browser, url, 0.0, 0.5)
    time.sleep(1.0)
    page.mouse.up()
    _until_zero(url, time.monotonic(), page=page)
    r, _ = _geometry(url)
    full = STRAIGHT_M_S / r
    rates = [p["body"]["left_rad_s"] / full for p in _drive_posts(_posts(page))[1:]]
    print(f"\n[3.335.C bar 1b] half forward / full: {min(rates):.3f}-{max(rates):.3f}")
    assert rates and all(0.4 <= k <= 0.6 for k in rates), rates
    assert not errors, errors
    page.close()


def test_an_arc_both_travels_and_turns_left(browser, private_twin_server):
    url = private_twin_server
    page, errors, cx, cy, radius = _joy_open(browser, url)
    _record(page)
    odo0 = _odometry(url)
    _press(page, cx, cy, -0.7071, 0.7071, radius)
    time.sleep(HOLD_S)
    page.mouse.up()
    _until_zero(url, time.monotonic(), page=page)
    odo1 = _odometry(url)
    dist = odo1["distance_m"] - odo0["distance_m"]
    turned = _turned(odo0["heading_deg"], odo1["heading_deg"])
    posts = _drive_posts(_posts(page))
    print(f"\n[3.335.C bar 1c] arc dist_m={dist:.3f} turned_deg={turned:.1f}")
    assert dist >= 0.20, (odo0, odo1)
    assert turned <= -20, turned          # turned left
    assert all(0 < p["body"]["left_rad_s"] < p["body"]["right_rad_s"] for p in posts), posts
    _assert_capped(page, url)
    assert not errors, errors
    page.close()


def test_the_worst_angle_is_held_to_the_verbs_wheel_rate(browser, private_twin_server):
    """Bar 1d where it bites: at the knob angle (-b, a) / |(a, b)|, with
    a = 0.30 m/s and b = 1.2 rad/s x track / 2, an uncapped command asks the
    right wheel for |(a, b)| / r, always above the faster verb's rate."""
    url = private_twin_server
    r, track = _geometry(url)
    a, b = STRAIGHT_M_S, TURN_RAD_S * track / 2
    n = (a * a + b * b) ** 0.5
    page, errors, cx, cy, radius = _held(browser, url, -b / n, a / n)
    time.sleep(0.6)
    page.mouse.up()
    _until_zero(url, time.monotonic(), page=page)
    posts = _drive_posts(_posts(page))
    peak = max(max(abs(p["body"]["left_rad_s"]), abs(p["body"]["right_rad_s"])) for p in posts)
    print(f"\n[3.335.C bar 1d] worst angle: peak {peak:.3f} rad/s, cap {_cap(url):.3f}, "
          f"uncapped {n / r:.3f}")
    assert peak >= 0.95 * _cap(url), (peak, _cap(url))      # the knob was really out there
    _assert_capped(page, url)
    assert not errors, errors
    page.close()


def test_inside_the_deadzone_nothing_is_posted(browser, private_twin_server):
    url = private_twin_server
    page, errors, cx, cy, radius = _joy_open(browser, url)
    _record(page)
    page.mouse.move(cx, cy)
    page.mouse.down()
    for dx, dy in ((0.1, 0.0), (0.0, 0.1), (-0.08, -0.08), (0.05, 0.1)):
        page.mouse.move(cx + dx * radius, cy - dy * radius)
        page.wait_for_timeout(200)
    page.mouse.up()
    page.wait_for_timeout(400)
    assert not _wheel_posts(_posts(page)), _posts(page)
    assert not _moving(url)
    assert not errors, errors
    page.close()


# ---- bar 2: posts ----

_MOVE = """([x, y]) => {
    const t = performance.now();
    document.getElementById('joystick').dispatchEvent(new PointerEvent('pointermove',
        {pointerId: 1, clientX: x, clientY: y, bubbles: true}));
    return t;
}"""


def test_a_knob_move_shows_in_a_post_within_150_ms(browser, private_twin_server):
    url = private_twin_server
    page, errors, cx, cy, radius = _held(browser, url, 0.0, 1.0)
    lags = []
    for x, y in ((0.5, 0.8), (-0.6, 0.6), (0.0, 0.4), (0.3, -0.7), (0.0, 1.0)):
        page.wait_for_timeout(330)                 # off the 250 ms refresh's beat
        t_move = page.evaluate(_MOVE, [cx + x * radius, cy - y * radius])
        page.wait_for_timeout(300)
        after = _wheel_posts(_posts(page), after=t_move)
        assert after, "no post after a knob move"
        lags.append(after[0]["t"] - t_move)
    page.mouse.up()
    print(f"\n[3.335.C bar 2] move->post ms: {[round(v) for v in lags]}")
    assert max(lags) <= 150, lags
    assert not errors, errors
    page.close()


def test_a_wiggle_posts_at_most_ten_a_second(browser, private_twin_server):
    url = private_twin_server
    page, errors, cx, cy, radius = _held(browser, url, 0.0, 1.0)
    page.evaluate("""([cx, cy, r]) => new Promise(done => {
        const el = document.getElementById('joystick'), t0 = performance.now();
        const id = setInterval(() => {
            const a = (performance.now() - t0) / 150;
            el.dispatchEvent(new PointerEvent('pointermove', {pointerId: 1, bubbles: true,
                clientX: cx + Math.sin(a) * 0.8 * r, clientY: cy - (0.3 + 0.6 * Math.abs(Math.cos(a))) * r}));
            if (performance.now() - t0 > 2500) { clearInterval(id); done(); }
        }, 8);
    })""", [cx, cy, radius])
    page.mouse.up()
    page.wait_for_timeout(300)
    ts = [p["t"] for p in _wheel_posts(_posts(page))]
    worst = max(sum(1 for u in ts if t <= u < t + 1000) for t in ts)
    distinct = len({(p["body"]["left_rad_s"], p["body"]["right_rad_s"])
                    for p in _drive_posts(_posts(page))})
    print(f"\n[3.335.C bar 2] posts={len(ts)} worst_1s={worst} distinct={distinct}")
    assert worst <= 10, worst
    assert distinct >= 5, distinct
    _assert_capped(page, url)
    assert not errors, errors
    page.close()


# ---- bar 3: every end stops the wheels ----

def test_release_stops_the_wheels(browser, private_twin_server):
    page, errors, cx, cy, radius = _held(browser, private_twin_server)
    time.sleep(0.5)
    t0 = time.monotonic()
    page.mouse.up()
    _bound("release", _until_zero(private_twin_server, t0), STOP_BOUND_S, private_twin_server)
    knob = page.eval_on_selector("#joystick-knob", "k => k.style.transform")
    assert knob in ("translate(0px, 0px)", "translate(0px,0px)"), knob   # sprang back
    assert not errors, errors
    page.close()


def test_pointer_cancel_stops_the_wheels(browser, private_twin_server):
    page, errors, cx, cy, radius = _held(browser, private_twin_server)
    time.sleep(0.5)
    t0 = time.monotonic()
    page.evaluate("""() => document.getElementById('joystick').dispatchEvent(
        new PointerEvent('pointercancel', {pointerId: 1, bubbles: true}))""")
    _bound("pointercancel", _until_zero(private_twin_server, t0), STOP_BOUND_S, private_twin_server)
    page.mouse.up()
    page.close()


def test_back_in_the_deadzone_stops_and_out_again_drives(browser, private_twin_server):
    url = private_twin_server
    page, errors, cx, cy, radius = _held(browser, url)
    time.sleep(0.5)
    t0 = time.monotonic()
    page.mouse.move(cx, cy, steps=3)
    _bound("deadzone while held", _until_zero(url, t0), STOP_BOUND_S, url)
    t_idle = page.evaluate("() => performance.now()")
    page.wait_for_timeout(600)
    assert not _wheel_posts(_posts(page), after=t_idle + 50), "posts while idle in the deadzone"
    page.mouse.move(cx, cy - radius, steps=3)
    assert _until_moving(url), "out of the deadzone again did not drive"
    page.mouse.up()
    assert _until_zero(url, time.monotonic(), page=page) <= STOP_BOUND_S
    assert not errors, errors
    page.close()


def test_hiding_the_page_stops_the_wheels(browser, private_twin_server):
    page, errors, cx, cy, radius = _held(browser, private_twin_server)
    time.sleep(0.5)
    t0 = time.monotonic()
    page.evaluate("""() => {
        Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'hidden'});
        document.dispatchEvent(new Event('visibilitychange'));
    }""")
    _bound("page hidden", _until_zero(private_twin_server, t0), STOP_BOUND_S, private_twin_server)
    zeros = [p for p in _wheel_posts(_posts(page)) if p["keepalive"]
             and not (p["body"].get("left_rad_s") or p["body"].get("right_rad_s"))]
    assert zeros, _posts(page)
    page.close()


def test_closing_the_tab_stops_the_wheels(browser, private_twin_server):
    page, errors, cx, cy, radius = _held(browser, private_twin_server)
    time.sleep(0.5)
    t0 = time.monotonic()
    page.close(run_before_unload=True)
    _bound("tab closed", _until_zero(private_twin_server, t0), STOP_BOUND_S, private_twin_server)


def test_switching_tabs_stops_the_wheels(browser, private_twin_server):
    page, errors, cx, cy, radius = _held(browser, private_twin_server)
    time.sleep(0.5)
    t0 = time.monotonic()
    page.evaluate("() => document.querySelector('.tab-btn[data-tab=\"home\"]').click()")
    _bound("tab switched", _until_zero(private_twin_server, t0), STOP_BOUND_S, private_twin_server)
    page.mouse.up()
    assert not errors, errors
    page.close()


@pytest.mark.parametrize("stop", ["#btn-joystick-stop", "#btn-stop-bar"])
def test_stop_wins_at_once_and_nothing_drives_after(browser, private_twin_server, stop):
    page, errors, cx, cy, radius = _held(browser, private_twin_server)
    time.sleep(0.6)
    t0 = time.monotonic()
    # A second finger on STOP: the joystick's own pointer never lifts.
    t_stop = page.evaluate(
        "(sel) => { const t = performance.now(); document.querySelector(sel).click(); return t; }",
        stop)
    elapsed = _until_zero(private_twin_server, t0)
    time.sleep(0.6)
    _bound(f"STOP ({stop})", elapsed, STOP_BOUND_S)
    seen = _posts(page)
    assert _drive_posts(seen), seen
    assert not _drive_posts(seen, after=t_stop), _drive_posts(seen, after=t_stop)
    page.mouse.move(cx + 0.5 * radius, cy - 0.9 * radius)   # the finger still dragging
    page.wait_for_timeout(500)
    assert not _drive_posts(_posts(page), after=t_stop), "a drag after STOP drove"
    assert not _moving(private_twin_server)
    page.mouse.up()
    assert not errors, errors
    page.close()


def test_a_dropped_network_is_stopped_by_the_watchdog(browser, private_twin_server):
    page, errors, cx, cy, radius = _held(browser, private_twin_server)
    time.sleep(0.5)
    t0 = time.monotonic()
    page.context.set_offline(True)
    _bound("network dropped", _until_zero(private_twin_server, t0), WATCHDOG_BOUND_S,
           private_twin_server)
    page.mouse.up()
    page.context.set_offline(False)
    page.close()


def test_dragging_off_the_pad_keeps_driving(browser, private_twin_server):
    """The pad captures the pointer: off the pad, the knob stays on the rim
    and the robot keeps driving; bar 1a's progress is still met."""
    url = private_twin_server
    page, errors, cx, cy, radius = _joy_open(browser, url)
    odo0 = _odometry(url)
    _press(page, cx, cy, 0.0, 1.0, radius)
    time.sleep(HOLD_S / 2)
    page.mouse.move(cx, cy - 2.6 * radius, steps=4)       # well off the pad, above it
    assert _moving(url)
    time.sleep(HOLD_S / 2)
    assert _moving(url), "the drive ended when the finger left the pad"
    page.mouse.up()
    _until_zero(url, time.monotonic(), page=page)
    dist = _odometry(url)["distance_m"] - odo0["distance_m"]
    print(f"\n[3.335.C bar 3] off the pad half the time: dist_m={dist:.3f}")
    assert dist >= 0.40, dist
    assert not errors, errors
    page.close()


# ---- bar 4: off where it cannot drive; the buttons unchanged ----

def _no_drive(page, errors, cx, cy, radius, reason_word):
    _record(page)
    assert page.get_attribute(JOY, "aria-disabled") == "true"
    reason = page.locator("#joystick-reason")
    assert reason.is_visible() and reason_word in reason.inner_text().lower(), reason.inner_text()
    _press(page, cx, cy, 0.0, 1.0, radius)
    page.wait_for_timeout(800)
    page.mouse.up()
    page.wait_for_timeout(300)
    assert not _wheel_posts(_posts(page)), _posts(page)
    assert not errors, errors


def _pad(page):
    page.eval_on_selector(JOY, "d => d.scrollIntoView({block: 'center'})")
    box = page.locator(JOY).bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, box["width"] / 2


def _ros_health(route):
    response = route.fetch()
    health = response.json()
    health["drive"] = {**(health.get("drive") or {}), "mode": "ros"}
    route.fulfill(response=response, body=json.dumps(health))


def test_under_drive_ros_the_joystick_is_off(browser, private_twin_server):
    url = private_twin_server
    page, errors = _open(browser, url)
    page.route(url + "/health", _ros_health)      # 3.398: the page asks :8001 too
    page.click('.drive-mode-btn[data-drive-mode="joystick"]')
    page.wait_for_function(
        "() => document.getElementById('joystick-reason').textContent.length > 0", timeout=8000)
    _no_drive(page, errors, *_pad(page), "joystick")
    assert not _moving(url)
    page.close()


def test_a_body_with_no_wheel_geometry_gets_no_joystick(browser, private_twin_server):
    url = private_twin_server
    page, errors = _open(browser, url)
    page.route("**/wheels", lambda r: r.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"usable": False})) if r.request.method == "GET" else r.continue_())
    # A restarted connection reads the geometry again.
    page.click("#btn-settings")
    page.click("#btn-connect")
    page.click('.tab-btn[data-tab="drive"]')
    page.click('.drive-mode-btn[data-drive-mode="joystick"]')
    page.wait_for_function(
        "() => document.getElementById('joystick-reason').textContent.length > 0", timeout=8000)
    _no_drive(page, errors, *_pad(page), "joystick")
    page.close()


def test_disconnected_the_joystick_is_off(browser, private_twin_server):
    """Connected first, then pointed at an address nothing answers: the
    page that served it connects to its own origin by itself."""
    page, errors = _open(browser, private_twin_server)
    page.click("#btn-settings")
    page.fill("#cfg-server-url", "http://127.0.0.1:9")
    page.click("#btn-connect")
    page.click('.tab-btn[data-tab="drive"]')
    page.click('.drive-mode-btn[data-drive-mode="joystick"]')
    page.wait_for_function(
        "() => document.getElementById('joystick-reason').textContent.length > 0", timeout=8000)
    _no_drive(page, errors, *_pad(page), "connect")
    page.close()


def test_the_buttons_come_back_and_the_choice_survives_a_reload(browser, private_twin_server):
    url = private_twin_server
    page, errors, cx, cy, radius = _joy_open(browser, url)
    assert not page.locator("#btn-forward").is_visible()
    page.reload(wait_until="load")
    page.wait_for_function("() => !!document.body.dataset.tab")
    page.click('.tab-btn[data-tab="drive"]')          # open_twin seeds its own tab on each load
    assert page.locator(JOY).is_visible(), "the joystick choice did not survive a reload"
    page.click('.drive-mode-btn[data-drive-mode="buttons"]')
    assert page.locator("#btn-forward").is_visible() and not page.locator(JOY).is_visible()
    assert not errors, errors
    page.close()


# ---- bar 6: recorded ----

def test_a_joystick_drive_is_recorded_post_for_post(browser):
    with tempfile.TemporaryDirectory() as demos, \
            mock.patch.dict(os.environ, {"DEMO_RECORD": "1", "DEMO_DIR": demos}), \
            _live_twin_server() as url:
        page, errors, cx, cy, radius = _joy_open(browser, url)
        _record(page)
        page.mouse.move(cx, cy)
        page.mouse.down()
        t0 = time.monotonic()
        while time.monotonic() - t0 < 10.0:
            a = (time.monotonic() - t0) / 1.6
            x, y = 0.8 * math.sin(a), 0.35 + 0.55 * abs(math.cos(a))
            page.mouse.move(cx + x * radius, cy - y * radius)
            page.wait_for_timeout(60)
        page.mouse.up()
        _until_zero(url, time.monotonic(), page=page)
        page.wait_for_timeout(800)                   # the next samples take the last answers
        sent = _wheel_posts(_posts(page))
        page.close()
        eps = demo_recorder.episodes(demos)
        assert eps, "no episode was written"
        samples = [s for ep in eps for s in demo_recorder.read_episode(ep)["samples"]]
        rec = [c for s in samples for c in s["commands"]
               if c["kind"] == "wheels" and c["driver"] == "twin-dpad"]
        seqs = [c["seq"] for c in rec]
        pairs_sent = sorted((p["body"]["left_rad_s"], p["body"]["right_rad_s"]) for p in sent)
        pairs_rec = sorted((c.get("left_rad_s", 0.0), c.get("right_rad_s", 0.0)) for c in rec)
        distinct = len({p for p in pairs_rec if p != (0.0, 0.0)})
        print(f"\n[3.335.C bar 6] sent={len(sent)} recorded={len(rec)} "
              f"duplicated={len(seqs) - len(set(seqs))} distinct={distinct} samples={len(samples)}")
        assert len(seqs) == len(set(seqs)), "a post was recorded twice"
        assert pairs_rec == pairs_sent, "the recorded commands are not the posts the page sent"
        assert all("outcome" in c and "fate" in c for c in rec), rec[:3]
        assert distinct >= 5, distinct
        assert not errors, errors


# ---- bar 7: on a phone ----

def test_a_touch_drag_drives_and_lifting_the_finger_stops(browser, private_twin_server):
    url = private_twin_server
    page, errors, cx, cy, radius = _joy_open(browser, url, touch=True)
    cdp = page.context.new_cdp_session(page)
    _touch(cdp, "touchStart", [{"x": cx, "y": cy, "id": 1}])
    for k in (0.3, 0.6, 0.9):
        _touch(cdp, "touchMove", [{"x": cx, "y": cy - k * radius, "id": 1}])
    assert _until_moving(url), "a touch drag did not drive"
    _touch(cdp, "touchMove", [{"x": cx, "y": cy - 2.2 * radius, "id": 1}])   # off the pad
    time.sleep(0.4)
    assert _moving(url), "a finger off the pad ended the touch drive"
    t0 = time.monotonic()
    _touch(cdp, "touchEnd", [])
    _bound("touch end", _until_zero(url, t0), STOP_BOUND_S, url)
    assert not errors, errors
    page.close()


def test_the_pad_is_built_for_a_drag_on_a_phone(browser, private_twin_server):
    page, errors, cx, cy, radius = _joy_open(browser, private_twin_server, touch=True)
    css = page.eval_on_selector(JOY, """b => { const s = getComputedStyle(b);
        return [s.touchAction, s.userSelect || s.webkitUserSelect, s.webkitTouchCallout || ''] }""")
    assert css[0] == "none" and css[1] == "none", css
    prevented = page.eval_on_selector(JOY, """b => !b.dispatchEvent(
        new MouseEvent('contextmenu', {bubbles: true, cancelable: true}))""")
    assert prevented, "a long press would open a context menu"
    box = page.locator(JOY).bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= PHONE["width"], box
    stop = page.locator("#btn-joystick-stop").bounding_box()
    assert stop["height"] >= TAP_MIN_PX, stop
    assert not errors, errors
    page.close()


@pytest.mark.skipif(not os.environ.get("UI_SHOTS"), reason="UI_SHOTS=<dir> keeps the screenshot")
def test_screenshot_of_the_joystick_held_on_a_phone(browser, private_twin_server):
    url = private_twin_server
    page, errors, cx, cy, radius = _joy_open(browser, url, touch=True, scale=2)
    page.wait_for_timeout(4000)        # the connect toast fades
    cx, cy, radius = _pad(page)
    cdp = page.context.new_cdp_session(page)
    _touch(cdp, "touchStart", [{"x": cx, "y": cy, "id": 1}])
    _touch(cdp, "touchMove", [{"x": cx - 0.45 * radius, "y": cy - 0.7 * radius, "id": 1}])
    assert _until_moving(url)
    time.sleep(0.8)
    assert "holding" in page.get_attribute(JOY, "class")
    os.makedirs(os.environ["UI_SHOTS"], exist_ok=True)
    page.screenshot(path=os.path.join(os.environ["UI_SHOTS"], "joystick-390.png"))
    _touch(cdp, "touchEnd", [])
    assert _until_zero(url, time.monotonic()) <= STOP_BOUND_S
    page.close()


# ---- review (Thermos bug pass, 2026-12-20) ----

def test_a_pointer_the_pad_cannot_capture_never_drives(browser, private_twin_server):
    """The capture is what ends a drag that leaves the pad: a pointer it
    cannot capture must not start a drive that nothing would end."""
    url = private_twin_server
    page, errors, cx, cy, radius = _joy_open(browser, url)
    page.evaluate("""() => { document.getElementById('joystick').setPointerCapture =
        () => { throw new DOMException('no capture (test)', 'NotFoundError'); }; }""")
    _record(page)
    _press(page, cx, cy, 0.0, 1.0, radius)
    page.wait_for_timeout(700)
    page.mouse.up()
    page.wait_for_timeout(300)
    assert not _wheel_posts(_posts(page)), _posts(page)
    assert not _moving(url)
    assert not errors, errors
    page.close()
