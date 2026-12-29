# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AA, the design's probes: on which buttons of the unchanged page does a
tap meant as a Stop send a start? Nothing is asserted: each probe prints one
line with the requests sent. Judged by the requests, not the button's words.

    python -m pytest evaluations/twin-ux-3399/AA/probe_buttons.py -q -s -p no:cacheprovider
"""
import json
import urllib.request

import pytest

pytest.importorskip("playwright")

from tests.test_ui import browser, free_port, twin_server  # noqa: F401,E402
from tests.test_ui_drive_via_brain_3399 import RECORD  # noqa: E402
from tests.test_ui_stop_mark_3399 import Scene, models, servers  # noqa: F401,E402
from tests.test_ui_twin_status_3399 import (  # noqa: F401,E402
    CODE, START, _posts, _search, _start_a_search, expect, home, own_stack)

PHONE_390 = {"width": 390, "height": 844}


PIN = """() => { const b = document.getElementById('btn-brain-mission'), r = b.getBoundingClientRect();
  Object.assign(b.style, {position: 'fixed', left: r.left + 'px', top: r.top + 'px', width: r.width + 'px',
                          height: r.height + 'px', zIndex: 5}); }"""       # Home's layout moves it up 69 px at the end


def say(name, **what):
    print("\nPROBE " + name + ": " + json.dumps(what), flush=True)


def other_phone_stops(brain):
    req = urllib.request.Request(brain + "/mission/stop", method="POST", data=b"", headers={"x-app-secret": CODE})
    urllib.request.urlopen(req, timeout=10).read()


def center(page, sel):
    b = page.locator(sel).bounding_box()
    return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2


def is_start(page, timeout=15000):
    expect(page.locator(START)).to_have_text("Start", timeout=timeout)
    expect(page.locator(START)).to_be_enabled(timeout=timeout)


def after(page, sent, ms=4000):
    page.wait_for_timeout(ms)
    return {"sent": list(sent), "start_sent": "/mission/start" in sent}


@pytest.mark.parametrize("job", ["find", "survey"])
def test_ended_by_another_phone_then_a_tap(home, servers, job):  # noqa: F811
    """The simulator runs a free search in the survey's place (Scene)."""
    s = Scene(home, servers, job, hold=False)
    s.tap_start(wait=False)
    expect(s.page.locator(START)).to_have_text("Stop", timeout=20000)
    other_phone_stops(s.brain)
    is_start(s.page)
    s.bodies.clear()
    sent = _posts(s.page)
    s.page.click(START)
    r = after(s.page, sent)
    say("home " + job + ": ended elsewhere, tap on the new Start", job=[b.get("job", "find") for b in s.bodies], **r)


@pytest.mark.parametrize("pinned", [False, True], ids=["moves", "stays"])
def test_a_double_tap_on_a_stop_that_works(home, own_stack, pinned):  # noqa: F811
    for gap in (150, 300, 600):
        page = home(own_stack)
        _start_a_search(page)
        if pinned:
            page.evaluate(PIN)
        sent = _posts(page)
        x, y = center(page, START)
        page.mouse.click(x, y)
        page.wait_for_timeout(gap)
        page.mouse.click(x, y)
        say("home: double tap, %d ms apart, both servers answer, the button %s"
            % (gap, "stays" if pinned else "moves"), **after(page, sent))
        other_phone_stops(own_stack[1])
        page.close()


@pytest.mark.parametrize("pinned", [False, True], ids=["moves", "stays"])
@pytest.mark.parametrize("how", ["mouse", "touch"])
def test_finger_down_on_stop_up_on_start(home, own_stack, how, pinned):  # noqa: F811
    page = home(own_stack)
    cdp = page.context.new_cdp_session(page)
    if how == "touch":
        cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True})
    _start_a_search(page)
    if pinned:
        page.evaluate(PIN)
    page.evaluate("""() => { window.__ev = []; const b = document.getElementById('btn-brain-mission');
        for (const n of ['pointerdown','touchstart','pointerup','click'])
          window.addEventListener(n, e => window.__ev.push(n + ':' + (e.target.id || e.target.tagName)
            + ':' + b.textContent + (b.disabled ? ':disabled' : '')), true); }""")
    x, y = center(page, START)
    sent = _posts(page)
    if how == "mouse":
        page.mouse.move(x, y)
        page.mouse.down()
    else:
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
    other_phone_stops(own_stack[1])
    is_start(page)
    moved = center(page, START)
    if how == "mouse":
        page.mouse.up()
    else:
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    r = after(page, sent)
    say("home: " + how + " down on Stop, up on Start, the button " + ("stays" if pinned else "moves"), moved=[x, y, *moved], events=page.evaluate("window.__ev"), **r)


@pytest.mark.parametrize("how", ["mouse", "touch"])
def test_down_while_stopping_up_on_start(home, own_stack, how):  # noqa: F811
    """The press begins while the button is off ("Stopping..."); the button is held in place."""
    page = home(own_stack)
    cdp = page.context.new_cdp_session(page)
    if how == "touch":
        cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True})
    _start_a_search(page)
    page.evaluate(PIN)
    kept = []
    page.route("**/mission/stop", lambda route: kept.append(route))
    x, y = center(page, START)
    page.mouse.click(x, y)
    page.wait_for_timeout(300)
    page.evaluate("""() => { window.__ev = []; const b = document.getElementById('btn-brain-mission');
        window.__off = b.disabled + '/' + getComputedStyle(b).pointerEvents;
        for (const n of ['pointerdown','touchstart','pointerup','click'])
          window.addEventListener(n, e => window.__ev.push(n + ':' + (e.target.id || e.target.tagName)), true); }""")
    sent = _posts(page)
    if how == "mouse":
        page.mouse.down()
    else:
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
    page.wait_for_timeout(100)
    kept[0].continue_()
    is_start(page)
    if how == "mouse":
        page.mouse.up()
    else:
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    r = after(page, sent)
    say("home: " + how + " down on Stopping, up on Start", off=page.evaluate("window.__off"),
        events=page.evaluate("window.__ev"), **r)


@pytest.mark.parametrize("key", ["Enter", "Space"])
def test_keyboard(home, own_stack, key):  # noqa: F811
    page = home(own_stack)
    _start_a_search(page)
    page.focus(START)
    sent = _posts(page)
    page.keyboard.down(key)                          # held: Enter clicks on each repeat
    if key == "Enter":
        for _ in range(60):
            page.keyboard.down(key)
            page.wait_for_timeout(33)
        page.keyboard.up(key)
    else:
        other_phone_stops(own_stack[1])
        is_start(page)
        page.keyboard.up(key)
    r = after(page, sent)
    say("home: " + key + " held over the change", focus=page.evaluate("document.activeElement.id"), **r)


def test_the_robots_stop_taken_the_autopilots_silent(home, own_stack):  # noqa: F811
    """/mission/stop hangs: is the button given back at all while it does?"""
    page = home(own_stack)
    _start_a_search(page)
    page.route("**/mission/stop", lambda route: None)
    sent = _posts(page)
    x, y = center(page, START)
    page.mouse.click(x, y)
    page.wait_for_timeout(6000)
    text = page.locator(START).inner_text()
    page.mouse.click(x, y)
    say("home: the autopilot never answers the Stop", at_6s=text, **after(page, sent))


def test_a_wait_that_gives_up_under_a_cancel(home, own_stack):  # noqa: F811
    """"Waiting for your last move": its tap cancels, until the wait gives up and says Start."""
    page = home(own_stack)
    page.route("**/health", lambda route: _as_held(route))
    page.fill("#brain-target", "red backpack")
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    sent = _posts(page)
    page.click(START)
    expect(page.locator(START)).to_contain_text("Waiting", timeout=5000)
    page.wait_for_timeout(300)
    is_start(page)                                   # HOLD_WAIT_MAX_MS, 10 s
    page.unroute("**/health")
    page.click(START)
    say("home: the wait gave up, the cancel tap lands on Start", **after(page, sent))


def _as_held(route):
    body = route.fetch().json()
    if "authority_holder" in body:
        body["authority_holder"] = "twin-dpad"
    route.fulfill(json=body)


UNDER = """([x, y]) => { const e = document.elementFromPoint(x, y);
  const b = e && e.closest('button, canvas, input, select, a, #joystick'); return b ? (b.id || b.className) : null; }"""


@pytest.mark.parametrize("tab", ["home", "drive", "record"])
def test_under_the_stop_bar(home, own_stack, tab):  # noqa: F811
    """What a second tap on the STOP bar meets once the bar has gone, at any scroll."""
    page = home(own_stack)
    page.set_viewport_size(PHONE_390)
    _start_a_search(page)
    page.click("#tab-btn-" + tab)
    expect(page.locator("#btn-stop-bar")).to_be_visible(timeout=10000)
    x, y = center(page, "#btn-stop-bar")
    other_phone_stops(own_stack[1])
    expect(page.locator("#btn-stop-bar")).to_be_hidden(timeout=15000)
    page.wait_for_timeout(500)
    met = {}
    top = page.evaluate("document.documentElement.scrollHeight - innerHeight")
    for s in range(0, max(top, 0) + 1, 10):
        page.evaluate("s => window.scrollTo(0, s)", s)
        got = page.evaluate(UNDER, [x, y])
        if got:
            met[got] = met.get(got, 0) + 1
    say("under the STOP bar on " + tab, scroll_px=top, met=met)


def test_a_double_tap_on_the_stop_bar_over_start(home, own_stack):  # noqa: F811
    page = home(own_stack)
    page.set_viewport_size(PHONE_390)
    _start_a_search(page)
    bar = center(page, "#btn-stop-bar")
    want = page.evaluate("""([sel, y]) => { const r = document.querySelector(sel).getBoundingClientRect();
        window.scrollBy(0, r.top + r.height / 2 - y); const q = document.querySelector(sel).getBoundingClientRect();
        return [q.left + q.width / 2, q.top + q.height / 2, scrollY]; }""", [START, bar[1]])
    sent = _posts(page)
    on = page.evaluate(UNDER, [want[0], bar[1]])
    page.mouse.click(want[0], bar[1])
    try:
        expect(page.locator("#btn-stop-bar")).to_be_hidden(timeout=5000)
        page.wait_for_timeout(100)
        then = page.evaluate(UNDER, [want[0], bar[1]])
        page.mouse.click(want[0], bar[1])
    except AssertionError as e:
        then = str(e)[:80]
    say("a double tap on the STOP bar over Home's Start", start_at=want, bar_at=bar, first=on, second=then,
        **after(page, sent))


def test_what_moves_under_homes_stop(home, own_stack):  # noqa: F811
    """Home's own layout at the end of a search: what comes to stand where Stop was."""
    page = home(own_stack)
    page.set_viewport_size(PHONE_390)
    _start_a_search(page)
    was = page.locator(START).bounding_box()
    other_phone_stops(own_stack[1])
    is_start(page)
    page.wait_for_timeout(1500)
    now = page.locator(START).bounding_box()
    say("home's layout", stop_was=was, start_is=now,
        under=page.evaluate(UNDER, [was["x"] + was["width"] / 2, was["y"] + was["height"] / 2]))


@pytest.mark.parametrize("control", ["close", "record stop (keyboard)", "stop bar"])
def test_drive_via_brain(home, servers, control):  # noqa: F811
    s = Scene(home, servers, "drive", hold=False)
    page = s.page
    page.set_viewport_size(PHONE_390)
    page.click(RECORD)
    expect(page.locator(RECORD)).to_have_text("Stop", timeout=15000)
    expect(page.locator("#guide-fullscreen")).to_be_visible()
    page.wait_for_timeout(1000)
    sent = _posts(page)
    focus = page.evaluate("document.activeElement.id")
    on_top = page.evaluate("s => { const r = document.querySelector(s).getBoundingClientRect();"
                           " const e = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);"
                           " return !!e && !!e.closest(s); }", RECORD)
    if control == "record stop (keyboard)":
        page.focus(RECORD)
        page.keyboard.press("Enter")
        page.wait_for_timeout(300)
        page.keyboard.press("Enter")
        say("drive via brain: " + control, focus_was=focus, stop_reachable_by_finger=on_top,
            **after(page, sent, 6000))
        return
    sel = "#btn-guidance-close" if control == "close" else "#btn-stop-bar"
    expect(page.locator(sel)).to_be_visible(timeout=10000)
    x, y = center(page, sel)
    page.mouse.click(x, y)
    page.wait_for_timeout(300)
    then = page.evaluate(UNDER, [x, y])
    page.mouse.click(x, y)
    r = after(page, sent, 6000)
    met = {}
    page.click("#tab-btn-record", force=True)
    if not page.locator("#guide-fullscreen").is_visible():
        top = page.evaluate("document.documentElement.scrollHeight - innerHeight")
        for px in range(0, max(top, 0) + 1, 10):
            page.evaluate("s => window.scrollTo(0, s)", px)
            got = page.evaluate(UNDER, [x, y])
            if got:
                met[got] = met.get(got, 0) + 1
    say("drive via brain: " + control, second_tap_met=then, at_any_scroll=met, **r)


@pytest.mark.parametrize("n", range(8))
def test_how_late_the_strict_xfails_tap_is(home, own_stack, n):  # noqa: F811
    """That test's own steps: from Start on the button, enabled, to the tap's pointerdown."""
    page = home(own_stack)
    _start_a_search(page)
    page.route("**/mission/stop", lambda route: route.abort())
    page.evaluate("""() => { const b = document.getElementById('btn-brain-mission'); window.__at = null;
        new MutationObserver(() => { const s = b.textContent === 'Start' && !b.disabled;
          if (!s) window.__at = null; else if (window.__at === null) window.__at = performance.now();
        }).observe(b, {childList: true, subtree: true, attributes: true, characterData: true});
        window.__late = [];
        window.addEventListener('pointerdown', e => window.__late.push(window.__at === null ? null
          : Math.round(e.timeStamp - window.__at)), true); }""")
    sent = _posts(page)
    page.click(START)
    expect(page.locator(".toast").last).to_contain_text("Couldn't stop", timeout=10000)
    is_start(page)
    page.click(START)
    r = after(page, sent, 1500)
    say("the strict xfail's tap comes this many ms after Start", late=page.evaluate("window.__late")[-1], **r)


RECTS = """() => { const o = {scroll: scrollY, bar: Math.round(document.getElementById('btn-stop-bar').getBoundingClientRect().top)};
  for (const i of ['joystick', 'btn-joystick-stop', 'btn-forward', 'btn-reverse', 'world-map']) {
    const e = document.getElementById(i), r = e.getBoundingClientRect();
    if (e.checkVisibility()) o[i] = [Math.round(r.top + scrollY), Math.round(r.bottom + scrollY)]; }
  return o; }"""


@pytest.mark.parametrize("controls", ["joystick", "buttons", "engineer buttons"])
@pytest.mark.parametrize("size", [(360, 640), (390, 844), (430, 932)], ids=lambda s: "%dx%d" % s)
def test_under_the_bar_on_drive_at_size(home, own_stack, size, controls):  # noqa: F811
    """Drive only: every 5 px of scroll, and five places across the bar. "buttons": what a
    person in standard mode gets where the joystick cannot drive (no /wheels)."""
    eng = controls.startswith("engineer")

    def plant(page):
        if controls == "buttons":
            page.route(own_stack[0] + "/wheels", lambda r: r.fulfill(status=404, json={"detail": "Not Found"}))
    page = home(own_stack, engineer=eng, seed={"vp_drive_controls": "buttons"} if eng else None, plant=plant)
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _start_a_search(page)
    page.click("#tab-btn-drive")
    expect(page.locator("#btn-stop-bar")).to_be_visible(timeout=10000)
    page.wait_for_timeout(1000)
    b = page.locator("#btn-stop-bar").bounding_box()
    rects = page.evaluate(RECTS)
    page.evaluate("""() => { window.__bar = []; const b = document.getElementById('stop-bar');
        let was = b.hidden; new MutationObserver(() => { if (b.hidden !== was) { was = b.hidden;
          window.__bar.push([was ? 'gone' : 'back', Math.round(performance.now())]); } })
        .observe(b, {attributes: true}); }""")
    other_phone_stops(own_stack[1])
    page.wait_for_timeout(7000)
    top = page.evaluate("document.documentElement.scrollHeight - innerHeight")
    bar = page.evaluate("window.__bar")
    met, steps = {}, range(0, max(top, 0) + 1, 5)
    for px in steps:
        page.evaluate("s => window.scrollTo(0, s)", px)
        for name in {page.evaluate(UNDER, [b["x"] + b["width"] * f, b["y"] + b["height"] / 2])
                     for f in (0.1, 0.3, 0.5, 0.7, 0.9)} - {None}:
            met[name] = met.get(name, 0) + 1
    say("under the STOP bar on Drive, %dx%d, %s" % (*size, controls), page_y=rects, bar=[
        [w, at - bar[0][1]] for w, at in bar], positions=len(steps), met=met)


@pytest.mark.parametrize("controls", ["joystick", "buttons"])
@pytest.mark.parametrize("size", [(360, 640), (390, 844), (430, 932), (844, 390), (640, 360)], ids=lambda s: "%dx%d" % s)
def test_under_the_bar_with_the_low_battery_banner(home, own_stack, size, controls):  # noqa: F811
    """The banner pushes Drive's controls down. Read while the bar is up: what lies in its place."""
    from tests.test_ui import _battery_reply, _route_battery

    def plant(page):
        if controls == "buttons":
            page.route(own_stack[0] + "/wheels", lambda r: r.fulfill(status=404, json={"detail": "Not Found"}))
    page = home(own_stack, plant=plant)
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _start_a_search(page)
    page.click("#tab-btn-drive")
    _route_battery(page, _battery_reply("low", 10.4))
    expect(page.locator("#battery-banner")).to_be_visible(timeout=15000)
    expect(page.locator("#btn-stop-bar")).to_be_visible(timeout=10000)
    page.wait_for_timeout(1000)
    rects = page.evaluate(RECTS)
    met = page.evaluate("""() => { const bar = document.getElementById('stop-bar'), out = {};
        const b = document.getElementById('btn-stop-bar').getBoundingClientRect(); bar.style.visibility = 'hidden';
        for (let s = 0; s <= document.documentElement.scrollHeight - innerHeight; s += 5) { window.scrollTo(0, s);
          const here = new Set();
          for (const fx of [.1, .3, .5, .7, .9]) for (const fy of [.1, .5, .9]) {
            const e = document.elementFromPoint(b.left + b.width * fx, b.top + b.height * fy);
            const c = e && e.closest('button, canvas, input, select, a, #joystick'); if (c) here.add(c.id || c.className); }
          for (const n of here) out[n] = (out[n] || 0) + 1; }
        bar.style.visibility = ''; return out; }""")
    say("in the STOP bar's place on Drive with the low-battery banner, %dx%d, %s" % (*size, controls),
        page_y=rects, met=met)


@pytest.mark.parametrize("sel", [START, "#btn-stop-bar", "#btn-joystick-stop"])
def test_two_quick_taps_on_a_stop(home, own_stack, sel):  # noqa: F811
    """Bar 14's number on this page: two taps 150 ms apart by the page's own clock, five times."""
    counts = []
    for _ in range(5):
        page = home(own_stack)
        page.set_viewport_size(PHONE_390)
        _start_a_search(page)
        if sel == START:
            page.evaluate(PIN)
        else:
            page.click("#tab-btn-drive")
            expect(page.locator(sel)).to_be_enabled(timeout=10000)
        page.evaluate("() => { window.__t = []; window.addEventListener('pointerdown', e => window.__t.push(e.timeStamp), true); }")
        sent = _posts(page)
        x, y = center(page, sel)
        page.mouse.click(x, y)
        page.wait_for_function("() => performance.now() - window.__t[0] >= 140")
        page.mouse.click(x, y)
        page.wait_for_timeout(3000)
        t = page.evaluate("window.__t")
        counts.append({"gap_ms": round(t[1] - t[0]), **{p: sent.count(p) for p in ("/stop", "/mission/stop", "/mission/start")}})
        other_phone_stops(own_stack[1])
        page.close()
    say("two quick taps on " + sel, runs=counts)
