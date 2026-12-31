# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AD: a STOP must not wait in the browser behind a person's own open requests
(docs/plans/ros-alignment/3.399-twin-ux.md, "3.399.AD's design and bars"; each test names its bar).

At most 2 taps are open to the robot at once, and one over that is not sent and says so. A STOP makes itself
room among the page's reads. The scene is tests/stop_queue.py's. A run whose load was not there before the press is
void (`Void`): it is made again once, and says so.

`PICAR_AD_ROWS=file` appends each case's numbers there, for the count and for `dev`'s medians.
"""
import json
import os
import re
import time

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import sync_playwright  # noqa: E402

from tests.stop_queue import (  # noqa: E402
    BAR, CLOSE, DRIVE, FORWARD, HOME, LEFT, LOOK, MAP, PAD, RECORD, REMAP, SLOW, ZERO, Heading, Page, Stack, ROOT,
    is_tap, most_open, now)

LINE = "Still waiting on your last taps. That tap wasn't sent."
SHOTS = os.environ.get("PICAR_AD_SHOTS")
SEARCHES = (HOME, BAR)


class Void(Exception):
    """What the bar speaks of was not there before the press."""


# ---------- the servers and the page ----------

_kept = {}


@pytest.fixture(scope="module")
def chromium():
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])
        yield b
        b.close()
    while _kept:
        _kept.popitem()[1].close()


def stack(**shape):
    key = json.dumps(shape, sort_keys=True)
    if key not in _kept:
        while _kept:
            _kept.popitem()[1].close()
        _kept[key] = Stack(**shape)
    return _kept[key]


@pytest.fixture
def scene(chromium, request):
    """`scene(run, servers, **page)` runs `run(page)`, once more if it was void."""
    open_ = []

    def go(run, servers=None, **page):
        for again in (True, False):
            p = Page(stack(**(servers or {})), chromium, **page)
            open_.append(p)
            try:
                row = {**(run(p) or {}), "taps_made_room": made_room(p)}
                keep(request.node.name, row)
                assert p.errors == []
                return row
            except Void as why:
                keep(request.node.name, {"void": str(why)})
                if not again:
                    raise
            finally:
                open_.pop().rest()
    yield go


def made_room(p):
    """The taps whose going out dropped the page's own reads."""
    ended = [r["over"] for r in p.net.by.values() if r["m"] == "GET" and r.get("failed") and r["over"]]
    return sum(any(0 <= t - r["asked"] <= 0.15 for t in ended) for r in p.sent_taps())


def keep(name, row):
    if os.environ.get("PICAR_AD_ROWS"):
        with open(os.environ["PICAR_AD_ROWS"], "a") as f:
            f.write(json.dumps({"case": name.split("[", 1)[-1].rstrip("]") if "[" in name else name, "test": name, **row}) + "\n")
    print(json.dumps(row))


def shot(p, name):
    if SHOTS:
        p.page.screenshot(path=os.path.join(SHOTS, name))


def search(p):
    """A search runs, and the page has seen it."""
    mark = p.s.http.get("/health").json()["stop_mark"]
    got = p.s.post("/mission/start", target_object="unicorn", policy="frontier", stop_mark=mark, own_stops=[]).json()
    assert got.get("status", got).get("running"), got
    try:
        p.page.wait_for_function("() => document.getElementById('btn-brain-mission').textContent === 'Stop'", timeout=20000)
    except Exception:
        got = p.page.evaluate("fetch(document.getElementById('cfg-brain-url').value + '/mission/status', {headers:"
                              " {'x-app-secret': document.getElementById('cfg-brain-secret').value}}).then((r) => r.json())")
        if got["running"]:
            raise
        raise Void(f"the search ended by itself: {got.get('outcome')}") from None


def ms(t, since):
    return None if t is None else round(1000 * (t - since), 1)


# ---------- the loads: what is open at the STOP ----------

def turns(p, n=8, how="mouse", bridge=None, then=None):
    p.ready(LEFT)
    p.see(DRIVE)
    p.page.wait_for_timeout(1500)
    if bridge:
        p.s.bridge.faults["GET /goal"] = bridge
    t0 = p.taps([then if then and i > 1 else LEFT for i in range(n)], how=how)
    p.wait(t0 + n * 0.25)
    p.eight = n == 8 and not then
    if p.eight:
        two_open(p, how)


def two_open(p, how="mouse"):
    """With the cap one tap can end between the last press and the STOP, and one is open. So
    one more follows the next answer: then one turn has just begun and one waits."""
    if not CAPPED():
        return
    end = now() + 4
    while sum(map(is_tap, p.open_at(now()))) >= 2 and now() < end:
        p.page.wait_for_timeout(20)
    if now() < end:
        had = p.pressed
        p.taps([LEFT], how=how)
        p.pressed = had + p.pressed
        p.page.wait_for_timeout(50)


def goals(p, n=8):
    p.ready(LEFT)
    p.page.wait_for_function("() => document.getElementById('btn-remap').checkVisibility()", timeout=30000)
    p.see(MAP)
    p.page.wait_for_timeout(1000)
    p.s.bridge.faults["POST /goal"] = "hang"
    x, y = p.middle(MAP)
    p.wait(p.taps([(x - 40 + 10 * i, y) for i in range(n)]) + n * 0.25)
    p.eight = True


def hold(p, slow=True, wait=4.0, on=LEFT):
    joy = on == "#joystick"
    if joy:
        p.page.wait_for_function("() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'", timeout=20000)
    else:
        p.ready(on)
        p.see(DRIVE)
    p.page.wait_for_timeout(1500)
    if slow:
        p.s.slow(SLOW)
    x, y = p.middle(on)
    p.down(9, (x, y))
    if joy:
        p.move(9, (x - 40, y - 20))
    p.held = True
    p.page.wait_for_timeout(1000 * wait)


def full(p):
    """Until five are open: 3.399.AE's page has no more reads than that out, and often fewer. Else it is void."""
    try:
        p.until(lambda: len(p.open_at(now())) >= 5, 12)
    except AssertionError:
        raise Void("five requests were never open") from None


def watched(p):
    p.page.wait_for_timeout(1500)
    p.s.slow({"GET": 3.0})
    p.slow = True
    p.page.wait_for_timeout(8000)
    full(p)


def worst(p):
    """A re-map that hangs, 8 turns, a held press under another finger, and every read at 3 s."""
    p.page.wait_for_function("() => { const b = document.getElementById('btn-remap'); return b.checkVisibility() && !b.disabled; }",
                             timeout=30000)
    p.see(REMAP)
    p.s.slow({"/world/remap": 25.0})       # the robot server gives the bridge up after 2 s
    p.press(REMAP)
    p.page.wait_for_timeout(600)
    p.press(REMAP)
    p.ready(LEFT)
    p.see(DRIVE)
    p.s.slow({**SLOW, "/world/remap": 25.0})
    p.page.wait_for_timeout(1500)
    p.taps([LEFT] * 8)
    two_open(p)
    p.down(9, p.middle(FORWARD))
    p.held = p.slow = p.remap = p.eight = True
    p.until(lambda: [r for r in p.net.by.values() if r["p"] == "/wheels" and r["m"] == "POST"], 3, "the held press sent no post")


def walk(p):
    p.ready(RECORD)
    p.page.click(RECORD)
    p.page.wait_for_function("() => document.getElementById('btn-guidance').textContent === 'Stop'", timeout=20000)
    p.page.wait_for_timeout(4000)


def slow_brain(p):
    p.page.wait_for_timeout(1500)
    p.s.slow({}, {"GET": 3.0})
    p.page.wait_for_timeout(6000)


def slow_walk(p):
    walk(p)
    p.s.slow({"GET": 3.0}, {"GET": 3.0, "/recording/frame": 3.0})
    p.page.wait_for_timeout(8000)


def turn_behind_reads(p):
    p.page.click("#tab-btn-drive")
    p.ready(LEFT)
    p.see(LEFT)
    watched(p)
    p.taps([LEFT])
    p.wait(p.pressed[0] + 0.3 - 0.02)


# ---------- the STOP, and what it must do ----------

CAP_LOADS = ("eight", "remap")


def void_unless(p, at):
    """Judged from before the press alone."""
    there, taps_ = p.open_at(at), [r for r in p.open_at(at) if is_tap(r)]
    ours = CAPPED()
    if getattr(p, "eight", False):
        if len(p.pressed) < 8:
            raise Void(f"the page had {len(p.pressed)} of 8 presses")
        if len(taps_) < (2 if ours else 5):          # more than 2 is a failure, S3's
            raise Void(f"{len(taps_)} taps were open")
    if getattr(p, "slow", False) and len(there) < 5 and not p.waiting:
        raise Void(f"{len(there)} requests were open behind slow reads")
    if getattr(p, "held", False) and not [r for r in p.net.by.values() if r["p"] == "/wheels" and r["m"] == "POST"]:
        raise Void("the held press sent no post")
    if getattr(p, "remap", False) and not [r for r in there if r["p"] == "/world/remap"]:
        raise Void("the re-map was not open")


def CAPPED():
    """Whether the page under test has the cap: `dev`'s has not."""
    return "tap.overCap" in (ROOT / "web-twin/strings.js").read_text()


def stop(p, sel, how="mouse", press=None):
    """A press on this Stop control; when it began."""
    if sel == PAD:
        if not p.page.locator(PAD).is_visible():
            p.page.click('[data-drive-mode="joystick"]')
    if sel == HOME:
        p.tab("home")
    p.see(sel)
    p.ready(sel)
    p.waiting = p.counted()[1] if CAPPED() else 0
    p.holding = getattr(p, "held", False) and sel != HOME      # another tab ends a held press
    return press(sel, how) if press else p.press(sel, how)


DRIVE_POST_S = 0.010


def drive_posts(p, at, first):
    """Amendment 16: the posts with a speed that the page asked for before its first `/stop` (at `first`), over
    no earlier than 10 ms before the press. The 10 ms: over by the browser's record, and its answer not yet handled."""
    return [r for r in p.net.by.values() if r["p"] == "/wheels" and r["m"] == "POST" and not ZERO.search(r["body"])
            and r["asked"] < first and (r["over"] or 9e9) >= at - DRIVE_POST_S]


def each_of(rows, posts):
    """Whether each of the server's `rows` is a request of its own among the browser's `posts`."""
    left = list(posts)
    for row in rows:
        mine = next((r for r in left if r["asked"] - 0.002 <= row["t"] <= (r["over"] or 9e9) + 0.002), None)
        if not mine:
            return False
        left.remove(mine)
    return True


def the_stop_went(p, at, brain=0, first="POST", within=100.0, had=150.0):
    """S1 and S2, of a press at `at`."""
    p.until(lambda: len(p.rows("/stop", at)) and all(r["over"] for r in p.rows("/stop", at)), 30, "the STOP is not answered")
    p.page.wait_for_timeout(1500)
    robots = [r for r in p.rows("/stop", at) if not r["p"].endswith("/mission/stop")]
    brains = p.rows("/mission/stop", at)
    server = [r for r in p.had("/stop", at) if not r["p"].endswith("/mission/stop")]
    row = {"stops": [ms(r["left"], at) for r in robots], "had": [ms(r["t"], at) for r in server],
           "mission_stops": [ms(r["left"], at) for r in brains],
           "mission_had": [ms(r["t"], at) for r in p.had("/mission/stop", at, who="brain")],
           "open": len(p.open_at(at)), "taps_open": sum(map(is_tap, p.open_at(at)))}
    asked = robots[0]["asked"]
    drive = drive_posts(p, at, asked)
    row["drive_posts"] = [[ms(r["asked"], at), ms(r["over"], at)] for r in drive]       # asked, over
    row["needs_the_10_ms"] = len(robots) == 2 and bool(drive) and all((r["over"] or 9e9) <= at for r in drive)
    print(json.dumps(row))
    late = [r for r in p.net.by.values() if is_tap(r) and r["asked"] < at and (r["left"] or 9e9) > at]
    assert robots[0]["left"] - at <= within / 1000 and server[0]["t"] - at <= had / 1000, row
    assert len(robots) == 1 or (len(robots) == 2 and drive), ("a second /stop with no drive post", row)
    if getattr(p, "holding", False) and any((r["over"] or 9e9) > asked for r in drive):
        assert len(robots) == 2, ("an open drive post and no second /stop", row)
    if len(robots) == 2:
        assert robots[1]["left"] - max(r["over"] for r in drive) <= within / 1000, row
    assert len(brains) == brain, row
    if brain:
        assert row["mission_stops"][0] <= within and row["mission_had"][0] <= had, row
    # S2
    after = [r for r in p.s.rows["robot"] if r["t"] > server[0]["t"] and r["driver"] == "twin-dpad" and r["m"] == "POST"]
    assert [r["p"] for r in after if r["p"] in ("/action", "/world/goal")] == [], (row, len(late))
    fast = [r for r in after if r["p"] == "/wheels" and not ZERO.search(r.get("body", ""))]
    assert each_of(fast, drive), ("a speed after the STOP that is no post on the list", row)
    if fast:
        assert server[-1]["end"] > fast[-1]["end"], row
    return row


def capped(p):
    """S3: never more than 2 taps open, here or at the server."""
    here = most_open(p.sent_taps(), "asked", "over")
    there = most_open([r for r in p.s.rows["robot"] if is_tap(r) and r["t"] >= p.t0 and r["driver"] == "twin-dpad"], "t", "end")
    assert here <= 2 and there <= 2, (here, there)
    return {"most_open": here, "most_at_the_server": there}


# name: the servers, the page, the load, the control, how, S8 too
FAULT = {
    "drive-touch": ({}, {}, lambda p: turns(p, how="touch"), DRIVE, "touch", True),
    "drive-mouse": ({}, {}, turns, DRIVE, "mouse", True),
    "drive-key": ({}, {}, lambda p: turns(p, how="key"), DRIVE, "key", True),
    "joystick": ({}, {}, turns, PAD, "mouse", True),
    "bar": ({}, {}, turns, BAR, "mouse", True),
    "bar-search": ({"brain": True}, {}, turns, BAR, "mouse", False),
    "home-touch": ({"brain": True}, {}, turns, HOME, "touch", False),
    "home-key": ({"brain": True}, {}, turns, HOME, "key", False),
    "looks": ({}, {}, lambda p: turns(p, then=LOOK), DRIVE, "mouse", False),
    "goals": ({}, {}, goals, DRIVE, "mouse", False),
    "hung": ({}, {}, lambda p: turns(p, bridge="hang"), DRIVE, "mouse", False),
    "hold-slow": ({}, {}, hold, DRIVE, "touch", False),
    "joystick-slow": ({}, {"controls": "joystick"}, lambda p: hold(p, on="#joystick"), PAD, "touch", False),
    "watched-bar": ({"brain": True}, {}, watched, BAR, "mouse", False),
    "watched-home": ({"brain": True}, {}, watched, HOME, "mouse", False),
    "watched-bar-touch": ({"brain": True}, {}, watched, BAR, "touch", False),
    "watched-home-touch": ({"brain": True}, {}, watched, HOME, "touch", False),
    "worst-bar": ({"brain": True}, {}, worst, BAR, "mouse", False),
    "worst-home": ({"brain": True}, {}, worst, HOME, "mouse", False),
    "turn-behind-reads": ({"brain": True}, {}, turn_behind_reads, BAR, "mouse", False),
}
GUARD = {
    "three-turns": ({}, {}, lambda p: turns(p, 3), DRIVE, "mouse", False),
    "turns-then-hold": ({}, {}, lambda p: (turns(p, 2), hold(p, slow=False, wait=1.0)), DRIVE, "mouse", False),
    "close": ({"brain": True, "phone": True}, {"walk": True}, walk, CLOSE, "mouse", False),
    "close-slow": ({"brain": True, "phone": True}, {"walk": True}, slow_walk, CLOSE, "mouse", False),
    "record-key": ({"brain": True, "phone": True}, {"walk": True}, walk, RECORD, "key", False),
    "home-slow-brain": ({"brain": True}, {}, slow_brain, HOME, "mouse", False),
}


# Amendment 16's forced runs. `quiet`: the held press's 250 ms timer posts nothing by itself. `side` A: it posts once as
# the STOP's press reaches the window, before the page's own handler. `hold`: the next drive post's answer is in,
# and the page gets it only once the next press's handlers are done.
FORCE = """(() => { const F = window.force = {side: null, quiet: false, hold: false, answered: false, tick: null, go: null};
  const every = window.setInterval, ask = window.fetch;
  window.setInterval = (fn, wait, ...rest) => {
    if (typeof fn !== 'function' || !String(fn).includes('holdPost(gen, body)')) return every(fn, wait, ...rest);
    F.tick = fn;
    return every(() => { if (!F.quiet) fn(); }, wait); };
  window.addEventListener('pointerdown', () => {
    if (F.side === 'A') F.tick();
    if (F.go) setTimeout(F.go, 0); }, true);
  window.fetch = (u, o) => { const got = ask(u, o);
    if (!F.hold || !String(u).endsWith('/wheels') || !o || o.method !== 'POST') return got;
    F.hold = false;
    return got.then(async (r) => { await r.clone().text(); F.answered = true; await new Promise((go) => { F.go = go; }); return r; }); };
})()"""


def wheels(p):
    return [r for r in p.net.by.values() if r["p"] == "/wheels" and r["m"] == "POST"]


def force(p, side):
    if side in ("A", "quiet"):
        p.page.evaluate("force.quiet = true")
        p.until(lambda: all(r["over"] for r in wheels(p)), 3, "a drive post is still open")
        p.page.wait_for_timeout(30)
        p.page.evaluate("(s) => { force.side = s; }", side)


def press_as_it_is_answered(p, sel, how):
    """Side B. The press is the browser's own, and its time is given: 4 ms after the drive post was over."""
    x, y = p.middle(sel)
    if how == "mouse":
        p.page.mouse.move(x, y)
    n, before = p.page.evaluate("window.downs.length"), len(wheels(p))
    p.page.evaluate("force.hold = true")
    end = now() + 3
    while not p.page.evaluate("force.answered") or not wheels(p)[-1]["over"]:
        assert now() < end, "no drive post was answered"
    assert len(wheels(p)) > before
    when = {"timestamp": time.time() - now() + wheels(p)[-1]["over"] + 0.004}
    if how == "mouse":
        mouse = {"x": x, "y": y, "button": "left", "clickCount": 1}
        p.net.cdp.send("Input.dispatchMouseEvent", {"type": "mousePressed", **mouse, **when})
        p.page.wait_for_timeout(60)
        p.net.cdp.send("Input.dispatchMouseEvent", {"type": "mouseReleased", **mouse})
    else:
        p.fingers[1] = (x, y)
        p.net.cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", **when, "touchPoints": [
            {"x": a, "y": b, "id": i} for i, (a, b) in p.fingers.items()]})
        p.page.wait_for_timeout(60)
        p.up(1)
    return p.began(n, "pointerdown")


def void_unless_forced(p, at, side):
    """From before the press alone."""
    before = [r for r in wheels(p) if r["asked"] < at]
    if side in ("A", "quiet") and any((r["over"] or 9e9) >= at - DRIVE_POST_S for r in before):
        raise Void("a drive post was open at the press already")
    if side == "B" and not 0 < at - (before[-1]["over"] or 9e9) <= DRIVE_POST_S:
        raise Void(f"the last drive post was over {ms(at, before[-1]['over'] or at)} ms before the press")


def one_stop(name, scene, patch=None, also=None, side=None):
    servers, page, load, sel, how, s8 = {**FAULT, **GUARD}[name]
    page = {**page, "init": FORCE} if side else page
    walks = page.get("walk")

    def run(p):
        if servers.get("brain") and not walks:
            search(p)
        load(p)
        head = Heading(p.s) if s8 else None
        if head:
            p.page.wait_for_timeout(50)
        force(p, side)
        at = stop(p, sel, how, press=(lambda s, h: press_as_it_is_answered(p, s, h)) if side == "B" else None)
        void_unless(p, at)
        void_unless_forced(p, at, side)
        if s8 and not head.moved(at - 0.05, at):
            raise Void("no tap turned the robot at the press")
        row = the_stop_went(p, at, brain=int(bool(servers.get("brain"))))
        if side in ("A", "B"):
            assert len(row["stops"]) == 2, row
            assert side == "B" or any(asked >= 0 for asked, _ in row["drive_posts"]), ("nothing was forced", row)
        if getattr(p, "held", False):
            p.up(9)
        p.idle()
        if s8:
            p.page.wait_for_timeout(600)
            head.off.set()
            answered = p.had("/stop", at)[0]["end"]
            row["turned_after"] = round(head.moved(answered, now()), 1)
            row["later_than_100"] = round(head.moved(answered + 0.1, now()), 1)
            assert row["turned_after"] <= 8 and row["later_than_100"] <= 0.5, row
        if CAPPED() or name in FAULT:
            row.update(capped(p))
        if also:
            also(p, at)
        return row
    return scene(run, servers, patch=patch, **page)


@pytest.mark.parametrize("name", FAULT)
def test_the_stop_goes_at_once(scene, name):
    """S1, S2 and S3; S8 in the first five."""
    one_stop(name, scene)


@pytest.mark.parametrize("name", GUARD)
def test_a_stop_that_never_waited_still_goes_at_once(scene, name):
    """S1's guards."""
    one_stop(name, scene)


# ---------- S1's check, after the count: amendment 16 ----------

@pytest.mark.parametrize("name", ["hold-slow", "turns-then-hold"])
@pytest.mark.parametrize("side", ["A", "B"])
def test_a_drive_post_at_the_press_has_its_second_stop(scene, side, name):
    """Outside the count. A: it goes out between the press and the page's handler. B: its answer is not handled yet."""
    one_stop(name, scene, side=side)


@pytest.mark.parametrize("plant", ["always", "never"])
def test_the_check_fails_a_page_that(scene, plant, request):
    """Outside the count. The two plants."""
    side, instead, said = {"always": ("quiet", "true", "a second /stop with no drive post"),
                           "never": ("A", "false", "an open drive post and no second /stop")}[plant]
    old = "if (hold.inFlight > 0) {\n        tap.out++;"
    with pytest.raises(AssertionError, match=said) as got:
        one_stop("turns-then-hold", scene, patch=("app.js", old, old.replace("hold.inFlight > 0", instead)), side=side)
    keep(request.node.name, {"the_check_said": str(got.value)[:900]})


# ---------- S4: one address, a page from another origin, its first STOP ----------

@pytest.mark.parametrize("load", ["turns", "hold"])
@pytest.mark.parametrize("over", ["h1", "h2"])
def test_the_first_stop_over_one_address(scene, over, load):
    """S4: the permission leaves at once, and the STOP as it is given."""
    def run(p):
        search(p)
        if load == "turns":
            turns(p)
        else:
            hold(p)
        at = stop(p, BAR if load == "turns" else DRIVE, "mouse" if load == "turns" else "touch")
        void_unless(p, at)
        p.until(lambda: p.rows("/stop", at) and all(r["over"] for r in p.rows("/stop", at)), 30)
        row = {}
        for path, name in (("/stop", "stop"), ("/mission/stop", "mission_stop"))[:2 if load == "turns" else 1]:
            asks = [r for r in p.rows(path, at, "OPTIONS") if load == "turns" or path == r["p"]]
            posts = [r for r in p.rows(path, at) if name == "mission_stop" or not r["p"].endswith("/mission/stop")]
            asks = [r for r in asks if name == "mission_stop" or not r["p"].endswith("/mission/stop")]
            row[name] = {"asked": ms(asks[0]["left"], at), "allowed": ms(asks[0]["over"], at), "left": ms(posts[0]["left"], at),
                         "posts": len(posts), "proto": posts[0].get("proto")}
        print(json.dumps(row))
        for one in row.values():
            assert one["asked"] <= 100 and one["left"] - one["allowed"] <= 100, row
        if load == "hold":
            p.up(9)
        p.idle()
        return {**row, **(capped(p) if load == "turns" else {})}
    scene(run, {"brain": True, "over": over})


# ---------- S5: letting go of a held press ----------

# 3.399.AE's two parts that keep a drive post from waiting in the browser, taken out.
POSTS_WAIT = [("js/net.js", "export const PLACES_FOR_READS = 5;", "export const PLACES_FOR_READS = 99;"),
              ("app.js", ', "/wheels": FOR_TAP };', " };")]


@pytest.mark.parametrize("load", ["places-taken", "post-waits"])
@pytest.mark.parametrize("end", ["lift", "joystick", "hidden"])
def test_the_zero_of_letting_go_waits_for_no_read(scene, end, load):
    """S5 is `post-waits`: a drive post waits in the browser, on a page without 3.399.AE's two parts, so the room at
    the end is judged alone. `places-taken`: the page as it ships, with every place for reads taken. Both are counted."""
    def run(p):
        hold(p, on="#joystick" if end == "joystick" else LEFT)
        posts = lambda: [r for r in p.net.by.values() if r["p"] == "/wheels" and r["m"] == "POST"]    # noqa: E731
        taken = lambda t: sum(r["m"] == "GET" for r in p.open_at(t))        # noqa: E731
        ready = {"places-taken": lambda: taken(now()) >= 5 and p.counted()[1] > 0,
                 "post-waits": lambda: any(r["over"] is None and r["left"] is None and now() - r["asked"] > 0.1 for r in posts())}
        try:
            p.until(ready[load], 12)
        except AssertionError:
            raise Void("not loaded: " + load) from None
        n = p.page.evaluate("window.downs.length")
        if end == "hidden":
            at = p.origin + p.page.evaluate("""() => { const t = performance.now();
                Object.defineProperty(document, 'hidden', {value: true, configurable: true});
                Object.defineProperty(document, 'visibilityState', {value: 'hidden', configurable: true});
                document.dispatchEvent(new Event('visibilitychange')); return t; }""") / 1000
        else:
            p.up(9)
            at = p.began(n, "pointerup")
        if load == "places-taken" and taken(at) < 5:
            raise Void("a place for reads was free")
        p.page.wait_for_timeout(5000)
        # It waited still, and was not only open: the page had sent more than the server had by the end.
        # Of this page's: the server of a run that is made again had the first page's too.
        first = min(r["asked"] for r in posts()) - 0.001
        if load == "post-waits" and sum(r["asked"] < at - 0.05 for r in posts()) <= sum(r["t"] < at for r in p.had("/wheels", first)):
            raise Void("no drive post waited at the end")
        after = [r for r in p.had("/wheels", at)]
        zeros = [ms(r["t"], at) for r in after if ZERO.search(r.get("body", ""))]
        fast = [ms(r["t"], at) for r in after if not ZERO.search(r.get("body", ""))]
        row = {"zeros": zeros, "speeds": fast}
        assert zeros and zeros[0] <= 150 and not [t for t in fast if t > zeros[0]], row
        if end == "hidden":
            p.fingers.clear()
        return row
    scene(run, {}, controls="joystick" if end == "joystick" else "buttons", patch=POSTS_WAIT if load == "post-waits" else None)


# ---------- S6: a fault in the new steps cannot lose the STOP ----------

NET = "js/net.js"
FAULTS = {"room": (NET, "one.drop = function () {",
                   "one.drop = function () { if (Array.from(o.open).find((r) => r.drop) === one) throw new Error('planted');"),
          "count": (NET, "function opened(o, one) {", "function opened(o, one) { throw new Error('planted');")}


@pytest.mark.parametrize("fault,name", [("room", "worst-home"), ("count", "bar-search")])
def test_a_fault_in_making_room_loses_no_stop(scene, fault, name):
    """S6. The first read cannot be dropped, or nothing is counted. With no count there is
    no room made, so that case has turns alone."""
    def also(p, at):
        said = [w for _, w, *_ in p.said("toasts", at) if re.search(r"didn't reach|not reach|failed|Couldn't", w)]
        assert said == []
    one_stop(name, scene, patch=FAULTS[fault], also=also)


def test_with_no_room_at_all_the_stop_is_late_and_not_lost(scene):
    """Outside the count: the whole step fails. There is no room to be had, so no 100 ms."""
    def run(p):
        worst(p)
        at = stop(p, DRIVE)
        void_unless(p, at)
        p.up(9)
        p.until(lambda: p.had("/stop", at), 15, "the STOP was lost")
        assert not [w for _, w, *_ in p.said("toasts", at) if re.search(r"reach|failed|Couldn't", w)]
        assert len(p.rows("/stop", at)) <= 2           # the second behind the held press's post
    scene(run, {}, patch=(NET, "function dropReads(o) {", "function dropReads(o) { throw new Error('planted');"))


def test_a_fault_in_a_taps_room_loses_neither_it_nor_the_next_stop(scene):
    """Outside the count (M165). Both go late, since no read is dropped, and nothing is said to have failed."""
    def run(p):
        search(p)
        turn_behind_reads(p)
        tap = p.sent_taps()[0]
        assert len(p.open_at(tap["asked"] - 0.001)) >= 6
        p.until(lambda: p.had("/action", tap["asked"]), 15, "the tap was lost")
        at = stop(p, BAR)
        p.until(lambda: p.had("/stop", at) and p.had("/mission/stop", at, who="brain"), 15, "the STOP was lost")
        p.page.wait_for_timeout(1000)
        assert not [w for w, _ in entries(p) if "NOT SENT" in w or "FAILED" in w.upper()], entries(p)
        assert not [w for _, w, *_ in p.said("toasts") if re.search(r"reach|failed|Couldn't", w)]
    scene(run, {"brain": True}, patch=(NET, "function dropReads(o) {", "function dropReads(o) { throw new Error('planted');"))


def test_a_stop_by_finger_that_is_to_go_again_keeps_its_click(scene):
    """Outside the count. A touch whose STOP dropped reads has its default prevented, and so no
    click. One with a fault goes again, also at the click if all before it failed."""
    def run(p):
        search(p)
        watched(p)
        stop(p, DRIVE, "touch")        # the bar goes with the search, before the click
        p.page.wait_for_timeout(500)
        assert p.page.evaluate("window.tries") == 4        # as it lands, twice, at the lift and at the click
    scene(run, {"brain": True}, patch=("app.js", "if (!did || stopsHanded >= stopsMeant) press.retry = null;",
                                       "window.tries = (window.tries || 0) + 1; if (window.tries > 3) press.retry = null;"))


# ---------- S7: a second phone's STOP ----------

@pytest.mark.parametrize("drive", ["direct", "ros"])
def test_nothing_goes_out_after_another_phones_stop(scene, drive):
    """S7."""
    def run(p):
        turns(p, bridge=0.8 if drive == "ros" else None)
        at = now()
        if len(p.pressed) < 8 or p.pressed[-1] > at:
            raise Void("not every press was before that STOP")
        head = {"x-stop-tap": f"other-{time.monotonic_ns()}"}
        p.s.http.post("/stop", json={}, headers=head)
        p.page.wait_for_timeout(20000)
        had = next(r["t"] for r in p.s.rows["robot"] if r["p"] == "/stop" and r["t"] >= at)
        late = [ms(r["left"], had) for r in p.sent_taps() if (r["left"] or 9e9) > had]
        late += [ms(r["t"], had) for r in p.s.rows["robot"] if is_tap(r) and r["driver"] == "twin-dpad" and r["t"] > had + 0.1]
        assert late == []
        p.s.bridge.faults = {}
        head = Heading(p.s)
        p.page.wait_for_timeout(100)
        one = now()
        p.taps([LEFT])
        p.page.wait_for_timeout(4000)
        turned = head.moved(one, now())
        head.off.set()
        assert len(p.had("/action", one)) == 1 and abs(turned - 90) <= 8, turned
        return {"late": late, "turned": round(turned, 1), **capped(p)}
    scene(run, {} if drive == "direct" else {"drive": "ros"})


# ---------- R: the reads that were dropped ----------

LOST = re.compile(r"unreachable|lost contact|can't reach|no answer|battery (is )?(unknown|not known)", re.I)


@pytest.mark.parametrize("stops", ["one", "five", "hangs"])
def test_dropped_reads_come_back(scene, stops):
    """R, behind a watched search's reads: since 3.399.AE the worst load leaves fewer than five open."""
    def run(p):
        search(p)
        p.ready(LEFT)
        p.page.wait_for_timeout(1500)
        p.s.slow(SLOW)
        p.slow = True
        full(p)
        if stops == "hangs":
            p.s.slow({**SLOW, "/stop": 25.0})
        p.see(DRIVE)
        p.waiting = 0
        at = p.press(DRIVE)
        void_unless(p, at)
        for i in range(4 if stops == "five" else 0):
            p.wait(at + 0.7 * (i + 1))
            p.press(DRIVE)
        p.s.slow({"/stop": 25.0} if stops == "hangs" else {})
        quick = now()
        dropped = {r["p"] for r in p.net.by.values() if r["m"] == "GET" and at <= (r["over"] or 0) <= quick and r.get("failed")}
        p.page.wait_for_timeout(3500)
        back = {q: min([r["over"] - quick for r in p.rows(q, 0, "GET") if r["over"] and r["over"] > at and not r.get("failed")], default=None)
                for q in dropped}
        row = {"dropped": sorted(dropped), "back_s": {k: v and round(v, 2) for k, v in back.items()}}
        assert all(v is not None and v <= 3.0 for v in back.values()), row
        assert not CAPPED() or dropped, "nothing was dropped"
        assert not CAPPED() or p.counted()[1] == 0, "a read still waits to be asked again"
        words = [w for what in ("line", "toasts") for _, w, *_ in p.said(what, at) if LOST.search(w)]
        assert words == [] or stops == "hangs" and all("STOP" in w for w in words), words
        if CAPPED():
            p.until(lambda: p.counted() == [0, 0], 30, "its count of open requests stays up")
        return row
    scene(run, {"brain": True})


# ---------- W: the words ----------

def words(p, action="LEFT 90\u00b0", engineer=True, n=2):
    return f"{action} not sent: {n} commands are still open." if engineer else LINE


def stood(p, tapped, text, for_s=3.0):
    """These words beside the controls within 100 ms of the tap, and gone after 3 s."""
    p.until(lambda: any(w == text for _, w, *_ in p.said("line", tapped)), 3, f"never said: {p.said('line', tapped)}")
    at, _, kind = next(x for x in p.said("line", tapped) if x[1] == text)
    assert at - tapped <= 0.1 and kind == "calm", (at - tapped, kind)
    if for_s:
        p.until(lambda: any(t > at and w != text for t, w, *_ in p.said("line", tapped)), for_s + 1.5, "the words stay")
        gone = next(t for t, w, *_ in p.said("line", tapped) if t > at and w != text)
        assert for_s - 0.2 <= gone - at <= for_s + 0.5, gone - at
    return at


def entries(p, since=0.0):
    return [(w.split("\u2192 ")[1], c) for _, w, c in p.said("logged", since) if "\u2192 " in w]


def not_sent(p, since=0.0):
    return [x for x in entries(p, since) if x[0].endswith("[NOT SENT]") and "alert" not in x[1] and "warn" not in x[1]]


@pytest.mark.parametrize("engineer", [False, True], ids=["standard", "engineer"])
@pytest.mark.parametrize("server", ["now", "before-3454"])
def test_each_of_eight_taps_is_told_once(scene, server, engineer):
    """W1 to W4."""
    def run(p):
        turns(p)
        at = stop(p, DRIVE)
        void_unless(p, at)
        p.idle()
        p.page.wait_for_timeout(1500)
        told = [x for x in entries(p) if x[0].startswith("LEFT 90\u00b0")]
        assert len(told) == len(p.pressed), told
        assert len(not_sent(p)) == len(p.pressed) - len(p.sent_taps()), told
        assert any(w == words(p, engineer=engineer) for _, w, *_ in p.said("line"))
        assert p.said("toasts") == [] and p.page.evaluate("window.flash") == []
        return {"told": told}
    scene(run, {"old": True} if server != "now" else {}, engineer=engineer)


def test_a_stop_with_no_tap_over_the_cap_says_nothing_new(scene):
    """W5."""
    def run(p):
        turns(p, 1)
        stop(p, DRIVE)
        p.idle()
        p.page.wait_for_timeout(1000)
        assert not_sent(p) == [] and not [w for _, w, *_ in p.said("line") if "sent" in w]
        assert len(entries(p)) == 2 and p.said("toasts") == []
    scene(run)


@pytest.mark.parametrize("engineer", [False, True], ids=["standard", "engineer"])
@pytest.mark.parametrize("how", ["touch", "mouse", "key"])
def test_a_tap_over_the_cap_is_said_beside_the_controls(scene, how, engineer):
    """W6 to W11."""
    def run(p):
        p.ready(LEFT)
        p.see(DRIVE)
        p.page.wait_for_timeout(1000)
        p.taps([LEFT] * 3, how=how)
        assert len(p.sent_taps()) == 2
        stood(p, p.pressed[2], words(p, engineer=engineer), 0)
        shot(p, f"over-the-cap-{how}-{'engineer' if engineer else 'standard'}-390.png")
        stood(p, p.pressed[2], words(p, engineer=engineer))
        p.idle()
        assert len(not_sent(p)) == 1 and p.said("toasts") == [] and p.page.evaluate("window.flash") == []
    scene(run, engineer=engineer)


@pytest.mark.parametrize("engineer", [False, True], ids=["standard", "engineer"])
def test_a_tap_after_a_stop_while_an_older_one_is_open(scene, engineer):
    """W12 and W13."""
    def run(p):
        turns(p, 2, bridge="hang")
        stop(p, DRIVE)
        p.page.wait_for_timeout(200)
        p.taps([LEFT])
        if sum(map(is_tap, p.open_at(p.pressed[0] - 0.01))) != 2:
            raise Void("the older taps were answered")
        stood(p, p.pressed[0], words(p, engineer=engineer), 0)
        shot(p, f"after-a-stop-{'engineer' if engineer else 'standard'}-390.png")
        assert len(p.sent_taps()) == 2
    scene(run, engineer=engineer)


VETO = {"executed": False, "reason": "safety_distance", "detail": "path blocked at 18.0 cm"}


def answer_a_tap(p, nth, body, after=0.0):
    """The robot's answer to this page's nth tap, for its words alone."""
    seen = []

    def answer(route):
        if route.request.method != "POST":
            return route.fallback()
        seen.append(1)
        if len(seen) != nth:
            return route.fallback()
        p.page.wait_for_timeout(1000 * after)
        route.fulfill(json=body, headers={"access-control-allow-origin": "*"})
    p.page.route("**/action", answer)


def test_a_refusal_that_stood_there_comes_back(scene):
    """W14."""
    def run(p):
        p.ready(LEFT)
        p.see(DRIVE)
        answer_a_tap(p, 1, VETO)
        p.taps([FORWARD])
        p.until(lambda: p.said("line")[-1][1].startswith("Can't go forward"), 5)
        refusal = p.said("line")[-1][1]
        p.s.slow({"/action": 8.0})
        p.taps([LEFT] * 3)
        at = stood(p, p.pressed[2], words(p))
        assert next(w for t, w, *_ in p.said("line", p.pressed[2]) if t > at) == refusal
        shot(p, "the-refusal-is-back-390.png")
    scene(run)


def test_a_veto_takes_the_line_from_these_words(scene):
    """W15."""
    def run(p):
        p.ready(LEFT)
        p.see(DRIVE)
        p.page.wait_for_timeout(1000)
        p.s.slow({"/action": 6.0})
        got = []

        def answer(route):
            got.append(route)
            if len(got) != 1:
                route.fallback()
        p.page.route("**/action", answer)
        p.taps([FORWARD, LEFT, LEFT])
        at = stood(p, p.pressed[2], words(p), 0)
        p.wait(at + 1.0)
        got[0].fulfill(json=VETO, headers={"access-control-allow-origin": "*"})
        p.page.wait_for_timeout(500)
        t, said = next((t, w) for t, w, *_ in p.said("line", at) if w != words(p))
        assert said.startswith("Can't go forward") and t - at < 1.6, (t - at, said)
        p.page.wait_for_timeout(3000)
        assert p.said("line")[-1][1] == said
    scene(run)


def test_lost_contact_stays_before_these_words(scene):
    """W16."""
    def run(p):
        p.ready(LEFT)
        p.see(DRIVE)
        p.s.slow({"GET": 90.0, "/action": 20.0})
        p.until(lambda: "Lost contact" in p.said("line")[-1][1], 60, "contact was not lost")
        p.taps([LEFT] * 3)
        p.page.wait_for_timeout(3500)
        assert len(p.sent_taps()) == 2 and len(not_sent(p)) == 1
        assert not [w for _, w, *_ in p.said("line", p.pressed[0]) if "sent" in w]
    scene(run)


# ---------- P: what a tap still does ----------

def turned_by(r):
    got = re.search(r'"turned_deg":\s*(-?[\d.]+)', r.get("answer") or "")
    return abs(float(got.group(1))) if got else None


def judge_taps(p, asked, within=5.0):
    """Which taps went, by the page's clock and the browser's record. `asked`: [(action, degrees or None)]."""
    p.idle()
    p.page.wait_for_timeout(500)
    went = p.sent_taps()
    row = {"pressed": len(p.pressed), "sent": len(went)}
    if CAPPED():
        for c in p.pressed:
            before = [r for r in went if r["asked"] < c - 0.001 and (r["over"] or 9e9) > c]
            if any(abs((r["over"] or 9e9) - c) < 0.04 for r in went):
                continue                           # ended at the tap itself: either is right
            mine = [r for r in went if 0 <= r["asked"] - c <= 0.1]
            assert bool(mine) == (len(before) < 2), (ms(c, p.pressed[0]), len(before), len(mine))
        assert len(not_sent(p)) == len(p.pressed) - len(went), entries(p)
        assert not not_sent(p) or [w for _, w, *_ in p.said("line") if "not sent" in w]
        row.update(capped(p))
    served = [r for r in p.s.rows["robot"] if r["p"] == "/action" and r["m"] == "POST" and r["driver"] == "twin-dpad" and r["t"] >= p.t0]
    assert len(served) == len(went)
    for r in served:
        body = json.loads(r["body"])
        assert '"executed":true' in r["answer"].replace(" ", ""), r
        if within and body["action"] in ("LEFT", "RIGHT"):
            assert abs(turned_by(r) - body["angle"]) <= within, r
    assert [round(a["t"], 4) for a in served] == sorted(round(a["t"], 4) for a in served)
    row["done_ms"] = [ms(r["end"], p.pressed[0]) for r in served]
    row["left_ms"] = [ms(r["left"], r["asked"]) for r in went]
    return row


def drive_taps(p, sels, drive_ros=False, bridge=None, slow=False):
    p.ready(LEFT)
    p.see(DRIVE)
    p.page.wait_for_timeout(1500)
    if bridge:
        p.s.bridge.faults["GET /goal"] = bridge
    if slow:
        p.s.slow(SLOW)
        p.page.wait_for_timeout(1000)
    head = Heading(p.s)
    p.page.wait_for_timeout(100)
    p.taps(sels)
    row = judge_taps(p, sels, within=0 if drive_ros else 5.0)
    if drive_ros:
        p.page.wait_for_timeout(1500)
    head.off.set()
    began = head.first_motion(p.pressed[0])
    row.update(first_motion_ms=ms(began, p.pressed[0]), turned=round(head.at[-1][1] - head.when(p.pressed[0]), 1))
    return row


P1 = {"one": ([LEFT], 90), "six-of-15": ([LEFT] * 6, 15), "eight": ([LEFT] * 8, 90),
      "mixed": ([LEFT, LEFT, LOOK, LOOK, FORWARD, FORWARD, "#btn-right", "#btn-right"], 90)}


@pytest.mark.parametrize("name", P1)
def test_what_a_tap_does_direct(scene, name):
    """P1."""
    sels, step = P1[name]

    def run(p):
        row = drive_taps(p, sels)
        assert name != "six-of-15" or row["sent"] == 6, row
        return row
    scene(run, {}, step=step)


@pytest.mark.parametrize("name", ["one", "six-of-15", "eight"])
def test_what_a_tap_does_through_ros(scene, name):
    """P2."""
    sels, step = P1[name]

    def run(p):
        row = drive_taps(p, sels, drive_ros=True)
        assert name != "six-of-15" or row["sent"] == 6, row
        return row
    scene(run, {"drive": "ros"}, step=step)


@pytest.mark.parametrize("load", ["hung", "slow-reads"])
def test_taps_on_a_bad_day(scene, load):
    """P3."""
    def run(p):
        row = drive_taps(p, [LEFT] * 8, bridge="hang" if load == "hung" else None, slow=load != "hung")
        assert row["done_ms"][-1] <= 20000, row
        if CAPPED():
            assert max(row["left_ms"]) <= 100, row
        n = len(p.sent_taps())
        p.taps([LEFT])
        assert len(p.sent_taps()) == n + 1
        p.idle()
        return row
    scene(run)


@pytest.mark.parametrize("what", ["alone", "after-turns", "joystick", "look"])
def test_a_held_press_is_not_under_the_cap(scene, what):
    """P4."""
    def run(p):
        p.ready(LEFT)
        p.see(DRIVE)
        p.page.wait_for_timeout(1500)
        if what != "alone":
            p.taps([LEFT, LEFT])
        if what == "joystick":
            p.page.click('[data-drive-mode="joystick"]')
            p.page.wait_for_function("() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'", timeout=20000)
        sel = {"joystick": "#joystick", "look": LOOK}.get(what, "#btn-right")
        x, y = p.middle(sel)
        head = Heading(p.s)
        p.page.wait_for_timeout(50)
        n = p.page.evaluate("window.downs.length")
        p.down(9, (x, y))
        if what == "joystick":
            p.move(9, (x + 40, y))
        at = p.began(n, "pointerdown")
        if what != "alone" and not any(is_tap(r) for r in p.open_at(at)):
            raise Void("no turn was open")
        p.wait(at + 2.3)
        p.up(9)
        lift = p.began(n, "pointerup")
        path = "/action" if what == "look" else "/wheels"
        posts = [r for r in p.rows(path, at) if r["asked"] <= lift + 0.01 and not ZERO.search(r["body"])]
        assert posts, "the held press sent nothing"
        p.idle()
        p.page.wait_for_timeout(800)
        head.off.set()
        row = {"first_post_ms": ms(posts[0]["asked"], at), "posts": len(posts), "last_before_lift_ms": ms(lift, posts[-1]["asked"]),
               "turned": round(head.moved(at, now()), 1)}
        if what == "look":
            pans = re.findall(r'"goal_pan_deg":\s*(-?[\d.]+)', " ".join(r.get("answer") or "" for r in p.had("/action", at)))
            row["pan"] = float(pans[-1])
            assert most_open(p.rows("/action", at), "asked", "over") <= 1
        assert not [w for _, w, *_ in p.said("line", at) if "not sent" in w], row
        return row
    scene(run)


@pytest.mark.parametrize("bridge", ["healthy", "hung"])
def test_a_tap_and_a_stop_soon_after_a_stop(scene, bridge):
    """P5, the first two."""
    def run(p):
        turns(p, bridge="hang" if bridge == "hung" else None)
        at = stop(p, DRIVE)
        void_unless(p, at)
        p.wait(at + 0.5)
        before = p.sent_taps()
        p.taps([LEFT])
        c = p.pressed[0]
        still = sum(1 for r in before if r["over"] is None or r["over"] > c)
        p.wait(at + 1.0)
        again = stop(p, DRIVE)
        row = the_stop_went(p, again)
        mine = [r for r in p.sent_taps(c - 0.001)]
        row.update(open_at_the_tap=still, sent=len(mine))
        assert bool(mine) == (still < 2) and (mine or not_sent(p, c)), row
        if mine:
            assert mine[0]["left"] - c <= 0.1, row
        assert bridge != "healthy" or mine, row
        return row
    scene(run)


def test_two_taps_that_fail_leave_room_for_the_next(scene):
    """P5, the third."""
    def run(p):
        p.ready(LEFT)
        p.see(DRIVE)
        n = []

        def fail(route):
            n.append(1)
            if len(n) == 1:
                route.fulfill(status=500, json={"detail": "planted"})
            elif len(n) == 2:
                route.abort()
            else:
                route.fallback()
        p.page.route("**/action", fail)
        p.taps([LEFT, LEFT])
        p.page.wait_for_timeout(500)
        since = now()
        p.taps([LEFT])
        assert len(p.sent_taps(since)) == 1
        p.idle()
        assert '"executed":true' in p.had("/action", since)[0]["answer"].replace(" ", "")
    scene(run)


def test_taps_that_are_never_answered_are_given_up(scene):
    """P5, the fourth."""
    def run(p):
        p.ready(LEFT)
        p.see(DRIVE)
        p.page.wait_for_timeout(1000)
        p.s.slow({"/action": 120.0})
        t0 = p.taps([LEFT, LEFT])
        for when, sent in ((5.0, 0), (91.5, 1)):
            p.wait(t0 + when)
            p.taps([LEFT])
            assert len(p.sent_taps(p.pressed[0] - 0.001)) == sent, when
        assert sum(map(is_tap, p.open_at(now()))) == 1, "a request that was given up is still open"
        told = [x[0] for x in entries(p)]
        assert len([w for w in told if "NO ANSWER" in w]) == 2 and len(not_sent(p)) == 1, told
        assert [w for _, w, *_ in p.said("toasts") if "sent" in w] == []
        p.wait(t0 + 92.5)
        return the_stop_went(p, stop(p, DRIVE))
    scene(run)


def test_another_robots_address_counts_for_itself(scene):
    """P5, the last."""
    other = Stack()

    def run(p):
        turns(p, 2, bridge="hang")
        p.s.slow({"/action": 8.0})
        p.taps([LEFT, LEFT] if len(p.open_at(now())) < 2 else [LEFT])
        p.page.evaluate("""([url, code]) => { document.getElementById('cfg-server-url').value = url;
            document.getElementById('cfg-server-secret').value = code; document.getElementById('btn-connect').click(); }""",
                        [other.robot, probe_code()])
        host = other.robot.split("//")[1]
        p.until(lambda: any(r["at"] == host and r["p"] == "/frame" and r["over"] for r in p.net.by.values()), 20)
        p.ready(LEFT)
        there = lambda: [r for r in p.sent_taps() if r["at"] == host]        # noqa: E731
        if not [r for r in p.sent_taps() if r["at"] != host and r["over"] is None]:
            raise Void("the first robot had answered")
        p.taps([LEFT])
        assert len(there()) == 1
        p.s.bridge.over.set()
        p.idle()
        p.taps([LEFT] * 4)
        p.idle()
        assert most_open(there(), "asked", "over") <= 2
        assert len(there()) >= 3
    try:
        scene(run)
    finally:
        other.close()


def probe_code():
    from tests.stop_queue import CODE
    return CODE


def test_a_start_after_a_stop_waits_only_for_the_open_taps(scene):
    """P6."""
    def run(p):
        p.page.evaluate("() => { const b = document.getElementById('brain-target'); b.value = 'unicorn';"
                        " b.dispatchEvent(new Event('input', {bubbles: true})); }")
        turns(p)
        at = stop(p, DRIVE)
        void_unless(p, at)
        p.tab("home")
        p.ready(HOME)
        p.page.wait_for_timeout(max(0, 1000 * (at + 2.1 - now())))      # past 3.399.AA's 2 s
        p.press(HOME)
        p.until(lambda: p.rows("/mission/start", at), 40, "no start went")
        p.page.wait_for_timeout(2500)
        start, last = p.rows("/mission/start", at), max(r["over"] for r in p.sent_taps())
        row = {"starts": len(start), "after_the_taps_ms": ms(start[0]["asked"], max(last, p.rows("/stop", at)[0]["over"])),
               "after_the_stop_ms": ms(start[0]["asked"], at)}
        assert len(start) == 1 and -1 <= row["after_the_taps_ms"] <= 2500, row
        return row
    scene(run, {"brain": True})


def test_three_goals_arrive_in_order(scene):
    """P7."""
    def run(p):
        p.page.wait_for_function("() => document.getElementById('btn-remap').checkVisibility()", timeout=30000)
        p.see(MAP)
        p.page.wait_for_timeout(1000)
        x, y = p.middle(MAP)
        p.s.bridge.goals = []
        p.taps([(x - 40 + 40 * i, y) for i in range(3)], gap=1.0)
        p.idle()
        want = [json.loads(r["body"])["x_m"] for r in p.sent_taps()]
        # the bridge has them in its own frame: apart by the same steps, and the last one is live
        got = [(g["x_m"], g["y_m"]) for g in p.s.bridge.goals]
        assert len(want) == 3 and len(got) == 3 and len(set(got)) == 3, (want, got)
        assert (p.s.bridge.goal["x_m"], p.s.bridge.goal["y_m"]) == got[-1]
    scene(run)


# ---------- outside the count ----------

def test_a_look_pressed_again_waits_for_its_last_step(scene):
    """One held look's step is out at a time, also over five presses on a link that hangs."""
    def run(p):
        p.ready(LEFT)
        p.see(DRIVE)
        p.s.slow({"/action": 12.0})
        for _ in range(5):
            p.down(9, p.middle(LOOK))
            p.page.wait_for_timeout(700)
            p.up(9)
            p.page.wait_for_timeout(150)
        out = p.rows("/action", p.t0)
        assert len(out) == (1 if CAPPED() else 5), len(out)
        if CAPPED():
            assert len(not_sent(p)) == 4 and len([1 for w, _ in entries(p) if "LOOK_LEFT held" in w]) == 1, entries(p)
            assert any(w == "LOOK_LEFT not sent: the last camera step is still open." for _, w, *_ in p.said("line"))
            p.page.wait_for_timeout(3500)
            p.down(9, p.middle(LOOK))
            p.page.wait_for_timeout(700)
            at = p.press(DRIVE, "touch")           # those words would read as this STOP's
            p.page.wait_for_timeout(500)
            p.up(9)
            assert not [w for _, w, *_ in p.said("line", at) if w and "not sent" in w] and p.had("/stop", at)
        p.s.slow({})
        p.page.wait_for_timeout(6000)
        p.down(9, p.middle(LOOK))
        p.page.wait_for_timeout(1500)
        p.up(9)
        assert len(p.rows("/action", p.t0)) >= 3, "the look is stuck"
    scene(run)


SHORT = ("app.js", "const TAP_ANSWER_MS = 90000;", "const TAP_ANSWER_MS = 3000;")


@pytest.mark.parametrize("what", ["goal", "look", "start", "dead"])
def test_what_is_given_up_leaves_its_place(scene, what):
    """A map goal and a held look's step too, and a Start waits for them no longer. "dead": the
    browser never settles the request, not even once it is ended (an iPhone, 3.232.B)."""
    def run(p):
        if what == "goal":
            p.ready(LEFT)
            p.page.wait_for_function("() => document.getElementById('btn-remap').checkVisibility()", timeout=30000)
            p.see(MAP)
        else:
            p.page.evaluate("() => { const b = document.getElementById('brain-target'); b.value = 'unicorn';"
                            " b.dispatchEvent(new Event('input', {bubbles: true})); }")
            p.ready(LEFT)
            p.see(DRIVE)
        p.s.slow({"/action": 60.0, "/world/goal": 60.0})
        if what == "dead":
            p.page.evaluate("""() => { window.real = window.fetch; window.fetch = (url, opts) =>
                String(url).endsWith("/action") ? new Promise(() => {}) : window.real(url, opts); }""")
        since = now()
        if what == "goal":
            p.taps([MAP, MAP])
        elif what == "look":
            p.down(9, p.middle(LOOK))
            p.page.wait_for_timeout(700)
            p.up(9)
        else:
            p.taps([LEFT, LEFT])
        n = 1 if what == "look" else 2
        p.until(lambda: len([w for w, _ in entries(p) if "NO ANSWER" in w]) == n, 6, f"not said: {entries(p)}")
        over = now()
        told = [w for _, w, *_ in p.said("toasts", since)]
        assert over - since < 4.5 and len(told) == n and all("may have been" in w for w in told), told
        assert not [w for _, w, *_ in p.said("line", since) if w and w.startswith("Can't")], "it may have been done"
        shot(p, f"no-answer-{what}-390.png")
        p.s.slow({})
        if what == "goal":
            p.taps([MAP])
            p.until(lambda: p.had("/world/goal", over), 5, "the next goal did not go")
        elif what == "look":
            p.down(9, p.middle(LOOK))
            p.until(lambda: p.had("/action", over), 3, "the next look did not go")
            p.up(9)
        elif what == "dead":
            p.page.evaluate("() => { window.fetch = window.real; }")
            assert p.counted()[0] < 5
            p.taps([LEFT])
            p.until(lambda: p.had("/action", over), 3, "the next tap did not go")
        else:
            p.tab("home")
            p.ready(HOME)
            p.press(HOME)
            p.until(lambda: p.rows("/mission/start", over), 3, "the Start waits")
    scene(run, {"brain": True} if what == "start" else {}, patch=SHORT)


def test_a_goal_over_the_cap_is_said_at_the_map(scene):
    """Drive's line is over the camera view, off the screen from here."""
    def run(p):
        p.ready(LEFT)
        p.page.wait_for_function("() => document.getElementById('btn-remap').checkVisibility()", timeout=30000)
        p.see(MAP)
        p.s.slow({"/world/goal": 60.0})
        since = now()
        p.taps([MAP, MAP, MAP])
        p.until(lambda: p.said("toasts", since), 1, "the third goal is not named")
        assert [w for _, w, *_ in p.said("toasts", since)] == [words(p, "GOAL")] and len(p.sent_taps(since)) == 2
    scene(run)


def test_a_health_read_that_hangs_in_its_body_is_given_up(scene):
    """A Stop may drop it there, and its second asking may hang: the 500 ms read goes on."""
    def run(p):
        p.ready(LEFT)
        p.page.evaluate("""() => { const real = window.fetch; window.health = 0; window.fetch = (url, opts) => {
            if (!String(url).endsWith("/health")) return real(url, opts);
            window.health++;
            return Promise.resolve(new Response(new ReadableStream({ start(c) {
              if (opts.signal) opts.signal.addEventListener("abort", () => c.error(new Error("ended"))); } }), { status: 200 })); }; }""")
        p.page.wait_for_timeout(2000)
        n = p.page.evaluate("window.health")
        p.until(lambda: p.page.evaluate("window.health") > n, 3, "no more reads")
    scene(run)


def test_a_stop_among_reads_of_two_seconds_loses_no_robot(scene):
    """Each read is answered in time. Dropped and asked again it is still no silence of the
    robot's, and two missed battery reads in a row would say "Lost contact"."""
    def run(p):
        p.ready(LEFT)
        p.see(DRIVE)
        p.s.slow({"GET": 2.0, "/battery": 2.8})
        p.page.wait_for_timeout(5000)
        since = now()
        for _ in range(16):
            p.down(9, p.middle(FORWARD))
            p.page.wait_for_timeout(700)
            p.press(DRIVE)
            p.up(9)
            p.page.wait_for_timeout(900)
        dropped = {r["p"] for r in p.net.by.values() if r["m"] == "GET" and r.get("failed") and r["asked"] > since - 3}
        assert "/health" in dropped, dropped
        said = [w for _, w, *_ in p.said("line", since) if LOST.search(w)] + p.page.evaluate("window.lost")
        assert said == []
    def watch(p):
        p.page.evaluate("""() => { window.lost = []; const el = document.getElementById('brain-tel-watchdog');
            new MutationObserver(() => { if (/unreachable/i.test(el.textContent)) window.lost.push(el.textContent); })
              .observe(el, {childList: true, subtree: true, characterData: true}); }""")
        run(p)
    scene(watch)


def test_a_tap_goes_at_once_behind_slow_reads(scene):
    """With every place taken by reads, a tap waits for none of them."""
    def run(p):
        search(p)
        turn_behind_reads(p)
        tap = p.sent_taps()[0]
        there = p.open_at(tap["asked"] - 0.001)
        if len(there) < 6:
            raise Void(f"{len(there)} requests were open")
        p.until(lambda: tap["left"], 5, "the tap waits")
        assert tap["left"] - tap["asked"] <= 0.1, (len(there), ms(tap["left"], tap["asked"]))
        assert not CAPPED() or made_room(p) == 1
        p.idle()
    scene(run, {"brain": True})
