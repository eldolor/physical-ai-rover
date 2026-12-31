# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AE: the page's own slow reads must not hold up a held press, nor pile up while a search is watched
(docs/plans/ros-alignment/3.399-twin-ux.md, "3.399.AE's design and bars"; each test names its bar).

The scene is 3.399.AD's (tests/stop_queue.py): every read is held at the real server. P1 and P2, and P3's time, are
judged against `dev`'s page or against quick reads by the count's judge, from the rows that `PICAR_AD_ROWS=file` keeps.
A run whose load was not there before the press is void, and made again once.
"""
import json
import threading
import time

import httpx
import pytest

pytest.importorskip("playwright")

from tests.stop_queue import (BAR, CODE, LEFT, REMAP, ZERO, Heading, most_open, now)  # noqa: E402
from tests.test_ui_stop_queue_3399 import (Void, chromium, ms, scene, search, the_stop_went, walk)  # noqa: E402,F401

PAD = "#joystick"
HOLD_S, WATCH_S, LONG_S, SETTLE_S = 8.0, 15.0, 30.0, 3.0
KINDS = ("/frame", "/depth", "/odometry", "/world/pose", "/battery", "/health")
# Standard mode with its joystick. Page(engineer=False) takes the wheels' size away, and the joystick with it.
STANDARD = "localStorage.setItem('vp_debug_readouts', '0')"
LEFT_AT = {"tab": "drive"}
JOY_AT = {"tab": "drive", "controls": "joystick"}
SEARCH = {"brain": True}
# name: servers, page, seconds that each read takes
HOLDS = {
    "left-r1": ({}, LEFT_AT, 1), "left-r2": ({}, LEFT_AT, 2), "left-r3": ({}, LEFT_AT, 3),
    "joy-r1": ({}, JOY_AT, 1), "joy-r2": ({}, JOY_AT, 2), "joy-r3": ({}, JOY_AT, 3),
    "joy-standard-r3": ({}, {**JOY_AT, "init": STANDARD}, 3),
    "left-h1-r3": ({"brain": True, "over": "h1"}, LEFT_AT, 3),
    "left-search-r1": (SEARCH, LEFT_AT, 1), "left-search-r2": (SEARCH, LEFT_AT, 2),
    "turn-remap-r3": ({}, LEFT_AT, 3),
    "left-quick": ({}, LEFT_AT, 0), "joy-quick": ({}, JOY_AT, 0),
    "left-h2-r3": ({"brain": True, "over": "h2"}, LEFT_AT, 3), "left-search-quick": (SEARCH, LEFT_AT, 0),
}
WATCHES = {"r1": (SEARCH, 1), "r2": (SEARCH, 2), "r3": (SEARCH, 3), "h1-r3": ({"brain": True, "over": "h1"}, 3), "quick": (SEARCH, 0)}


class Fired(threading.Thread):
    """Each time the robot server's watchdog stopped the motors, by its own record. As driver `ros`, which
    `held.py` neither slows nor lists."""

    def __init__(self, stack):
        super().__init__(daemon=True)
        self.s, self.at, self.off, self.fault = stack, [], threading.Event(), None
        self.start()

    def run(self):
        try:
            self._read()
        except Exception as e:                   # one that died has seen no stop, and "none" would pass
            self.fault = e

    def _read(self):
        with httpx.Client(base_url=self.s.robot, headers={"x-driver": "ros", "x-app-secret": CODE}, timeout=5) as c:
            while not self.off.wait(0.1):
                f = c.get("/health").json()["watchdog"]["last_fired"]
                if f and (not self.at or self.at[-1] != f["at"]):
                    self.at.append(f["at"])


def still_runs(p):
    """The search that is the load. One that ended by itself left no polls and no frames."""
    url = p.s.brain + ("/brain" if p.s.brain_url.endswith("/brain") else "") + "/mission/status"
    got = httpx.get(url, headers={"x-app-secret": CODE}, timeout=20).json()
    # Nobody has stopped it yet: if somebody did, it was the page, and that is no void run.
    assert got["running"] or got.get("outcome") != "cancelled", ("the page ended the search", got.get("end_reason"))
    if not got["running"]:
        raise Void(f"the search ended by itself: {got.get('outcome')}")


def slowed(p, r, **more):
    p.s.slow({**({"GET": float(r)} if r else {}), "/wheels": 0, **more})


def the_reads(p):
    """This page's reads, by the browser's record, without its files."""
    return [r for r in p.net.by.values() if r["m"] == "GET" and r.get("kind") == "Fetch"]


def places(rows, late=0.05):
    """The most open at once. A read that the page ends is over some 0.4 to 0.8 ms later in the browser's record, and
    the next one has gone by then, on a busy machine more: such an end counts 50 ms earlier."""
    return most_open([{"a": r["asked"], "b": ended(r, late)} for r in rows], "a", "b")


def allowance(rows):
    """How late, in ms, an end must be allowed to be told for no sixth to be there: the least of these."""
    return next((n for n in (0, 1, 2, 5, 10, 20, 50) if places(rows, n / 1000) <= 5), None)


def ended(r, late=0.05):
    return r["over"] and max(r["asked"], r["over"] - (late if r.get("failed") else 0))


def came(rows, a, b):
    """Of each kind: how many answers from `a` to `b`, and when the first one was."""
    got = {}
    for r in sorted((r for r in rows if r["over"] and not r.get("failed") and a <= r["over"] <= b), key=lambda r: r["over"]):
        one = got.setdefault(r["p"], [0, ms(r["over"], a)])
        one[0] += 1
    return got


def not_held(p, r, at):
    """At 1 s no read need be open at the very press, so: one that the server had before it was held."""
    if r and not [x for x in p.s.rows["robot"] if x["m"] == "GET" and x["t"] > at - SETTLE_S - 0.5 and x["t"] + 0.9 * r < x.get("end", 9e9)
                  and x["t"] < at]:
        raise Void("no read was held before the press")


def wheels(p, a):
    """The held press's posts from `a`: here (drive, zero), and at the server (drive, zero)."""
    here = sorted((r for r in p.net.by.values() if r["m"] == "POST" and r["p"] == "/wheels" and r["asked"] >= a), key=lambda r: r["asked"])
    there = p.had("/wheels", a)
    zero = lambda r: bool(ZERO.search(r.get("body") or ""))        # noqa: E731
    return ([r for r in here if not zero(r)], [r for r in here if zero(r)],
            [r for r in there if not zero(r)], [r for r in there if zero(r)])


def press(p, name, r):
    """The load, and then the finger down; when it began."""
    joy = p.page.evaluate("localStorage.getItem('vp_drive_controls')") == "joystick"
    on = PAD if joy else LEFT
    if joy:
        p.page.wait_for_function("() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'", timeout=20000)
    else:
        p.ready(LEFT)
    more = {}
    if "remap" in name:
        p.page.wait_for_function("() => { const b = document.getElementById('btn-remap'); return b.checkVisibility() && !b.disabled; }",
                                 timeout=30000)
        p.see(REMAP)
        more = {"/world/remap": 40.0}
        slowed(p, 0, **more)
        p.press(REMAP)                       # asked twice, on purpose
        p.page.wait_for_timeout(600)
        p.press(REMAP)
    p.see(on)
    p.page.wait_for_timeout(1500)
    slowed(p, r, **more)
    p.page.wait_for_timeout(1000 * SETTLE_S)
    p.tapped = None
    if "turn" in name:
        p.taps([LEFT])
        p.tapped = p.pressed[0]
    x, y = p.middle(on)
    n = p.page.evaluate("window.downs.length")
    p.down(9, (x, y))
    if joy:
        p.move(9, (x - 40, y - 2))
    a = p.began(n, "pointerdown")
    not_held(p, r, a)
    if more and not [x for x in p.open_at(a) if x["p"] == "/world/remap"]:
        raise Void("the re-map was not open")
    return a


# ---------- L1, with the numbers for P1 and P2 ----------

@pytest.mark.parametrize("name", HOLDS)
def test_a_held_press_refreshes(scene, name):  # noqa: F811
    """L1."""
    servers, page, r = HOLDS[name]

    def run(p):
        if "search" in name:
            search(p)
        fired = turned = None
        try:
            fired, turned = Fired(p.s), Heading(p.s)
            a = press(p, name, r)
            p.wait(a + HOLD_S)
            n = p.page.evaluate("window.downs.length")
            p.up(9)
            b = p.began(n, "pointerup")
            p.page.wait_for_timeout(1000)
            end = a + (LONG_S if r == 3 else HOLD_S)
            p.wait(end)
            if "search" in name:
                still_runs(p)
        finally:
            for t in (fired, turned):
                if t:
                    t.off.set()
                    t.join()
        assert fired.fault is None and turned.fault is None, (fired.fault, turned.fault)
        drive, _, had, _ = wheels(p, a)
        # behind a turn under way the server holds the first post itself, on any page: from its answer on
        since = max([a] + [x["end"] for x in p.had("/action", p.tapped or a) if x.get("end")]) if p.tapped else a
        assert not p.tapped or p.had("/action", p.tapped), "the turn never came"
        if p.tapped and since <= a:
            raise Void("the turn was over before the press")
        ts = [x["t"] for x in had if x["t"] >= since]
        assert drive and ts, "the held press sent no post"
        from_ = [since, *ts] if p.tapped else ts          # after a turn the gap counts from its answer
        row = {"waited": max(ms(x["left"], x["asked"]) for x in drive if x["left"]), "gap": max(ms(y, x) for x, y in zip(from_, [*from_[1:], b])),
               "first_post": ms(had[0]["t"], a),
               "watchdog": [ms(t, a) for t in fired.at if had[0]["t"] < t < b], "posts": len(had),
               "way": round(sum(abs(g - h) for (x, h), (_, g) in zip(turned.at, turned.at[1:]) if ts[0] <= x <= b), 1),
               "way_s": round(b - ts[0], 2), "came": came(the_reads(p), a, end),
               "lost": [w for _, w, *_ in p.said("line", a) if "Lost contact" in w][:1]}
        print(json.dumps(row))
        assert not [x for x in drive if x["left"] is None], ("a drive post never left", row)
        assert row["waited"] <= 200, row
        assert row["gap"] <= (600 if "search" in name else 500), row
        assert not row["watchdog"], row
        return row
    scene(run, servers, **page)


# ---------- F: a watched search ----------

@pytest.mark.parametrize("name", WATCHES)
def test_a_watched_search_piles_up_no_reads(scene, name):  # noqa: F811
    """F1."""
    servers, r = WATCHES[name]

    def run(p):
        search(p)
        p.page.wait_for_timeout(1500)
        slowed(p, r)
        p.page.wait_for_timeout(1000 * SETTLE_S)
        a = now()
        not_held(p, r, a)
        p.wait(a + (LONG_S if r == 3 else WATCH_S))
        b = now()
        still_runs(p)
        reads = [x for x in the_reads(p) if (x["over"] or 9e9) > a]
        polls = [x for x in reads if x["p"].endswith("/mission/status")]
        by = {at: [x for x in reads if x["at"] == at and x not in polls] for at in {x["at"] for x in reads}}
        most = {at: places(xs) for at, xs in by.items()}
        answers = [x["over"] for x in sorted(reads, key=lambda x: x["over"] or 9e9)
                   if x["p"].endswith("/mission/status") and x["over"] and not x.get("failed") and x["over"] <= a + WATCH_S]
        row = {"frames_open": places([x for x in reads if x["p"] == "/frame"]), "reads_open": sorted(most.values()),
               "polls_open": places(polls), "late_ends_ms": [allowance(xs) for xs in by.values()],
               "status": len(answers), "status_gap": max([ms(y, x) for x, y in zip(answers, answers[1:])] or [None]),
               "came": came(reads, a, b), "lost": [w for _, w, *_ in p.said("line", a) if "Lost contact" in w][:1]}
        # who was there when a sixth was, for the report of a run that fails
        for x in reads:
            there = [y for y in reads if y["at"] == x["at"] and y not in polls and y["asked"] <= x["asked"] < (ended(y) or 9e9)]
            if len(there) > 5:
                print("six at", ms(x["asked"], a), [(y["p"], ms(y["asked"], a), ms(y["over"], a), bool(y.get("failed"))) for y in there])
        print(json.dumps(row))
        assert row["frames_open"] <= 2, row
        assert row["reads_open"][-1] <= 5 and row["polls_open"] <= 1, row
        return row
    scene(run, servers, tab="home")


def test_the_ending_of_a_watched_search_is_told_in_time(scene):  # noqa: F811
    """F2."""
    def run(p):
        search(p)
        p.page.wait_for_timeout(1500)
        slowed(p, 3)
        p.page.wait_for_timeout(1000 * WATCH_S)
        still_runs(p)
        p.s.post("/mission/stop")                 # another phone's
        ended = now()
        said = lambda: next((x for x in p.rows("/mission/status", ended, "GET") if x["over"]), None)        # noqa: E731
        p.until(said, 10, "no status after the end")
        at = said()["over"]
        told = lambda: [x for x in p.said("toasts", at) if "Mission Cancelled" in x[1]]        # noqa: E731
        p.until(told, 60, "the ending was never told")
        t, words, *_ = told()[0]
        row = {"told": ms(t, at), "words": words}
        print(json.dumps(row))
        assert row["told"] <= 7000, row
        return row
    scene(run, SEARCH, tab="home")


# ---------- S ----------

@pytest.mark.parametrize("end", ["stop", "lift"])
def test_a_held_press_in_a_search_ends_at_once(scene, end):  # noqa: F811
    """S2."""
    def run(p):
        search(p)
        a = press(p, "left-search", 2)
        p.held = True
        p.wait(a + 4.0)
        still_runs(p)
        if end == "stop":
            p.see(BAR)
            assert p.page.evaluate("document.getElementById('btn-brain-mission').textContent === 'Stop'"), "the page lost the search"
            p.holding = True
            at = p.press(BAR, "touch")
            row = the_stop_went(p, at, brain=1)
            p.up(9)
            return row
        n = p.page.evaluate("window.downs.length")
        p.up(9)
        at = p.began(n, "pointerup")
        p.page.wait_for_timeout(4000)
        _, _, fast, zeros = wheels(p, at)
        row = {"zeros": [ms(x["t"], at) for x in zeros], "speeds": [ms(x["t"], at) for x in fast]}
        print(json.dumps(row))
        assert zeros and row["zeros"][0] <= 150 and not [t for t in row["speeds"] if t > row["zeros"][0]], row
        return row
    scene(run, SEARCH, tab="drive")


@pytest.mark.parametrize("r", [0, 3], ids=["quick", "r3"])
def test_a_press_that_is_not_refreshed_ends_by_the_watchdog(scene, r):  # noqa: F811
    """S3: the page stands still under the finger."""
    def run(p):
        a = press(p, "left", r)
        fired, turned = Fired(p.s), Heading(p.s)
        p.wait(a + 3.0)
        p.net.cdp.send("Debugger.enable")
        p.net.cdp.send("Debugger.pause")
        frozen = now()
        try:
            time.sleep(4.0)                      # nothing of the page's runs
            last = [x["t"] for x in p.had("/wheels", a) if not ZERO.search(x.get("body") or "")][-1]
            stopped = next((t for t in fired.at if t > last), None)
            row = {"last_post": ms(last, frozen), "stopped": ms(stopped, last), "posts_after": len(p.had("/wheels", frozen + 1.0))}
            row["moved_later"] = round(turned.moved(stopped + 0.5, now()), 2) if stopped else None
        finally:
            for t in (fired, turned):
                t.off.set()
                t.join()
            p.net.cdp.send("Debugger.resume")
            p.net.cdp.send("Debugger.disable")
            p.up(9)
        print(json.dumps(row))
        assert fired.fault is None, fired.fault
        assert last <= frozen + 0.5 and not row["posts_after"], ("the page was not still", row)
        assert row["stopped"] is not None and row["stopped"] <= 1300, row
        assert row["moved_later"] <= 0.5, row
        return row
    scene(run, {}, tab="drive")


# ---------- P3 ----------

@pytest.mark.parametrize("what,over", [("press", "h1"), ("press", "h2"), ("search", "h1"), ("search", "h2"), ("gone", "h1")])
def test_lost_contact_is_still_said(scene, what, over):  # noqa: F811
    """P3: every read hangs; `gone`: under a press, and its posts hang too, as a robot's that is really gone. `h1`: each
    server at its own port, over HTTP/1.1."""
    def run(p):
        if what == "search":
            search(p)
            p.page.wait_for_timeout(3000)
        else:
            press(p, "left", 0)
            p.page.wait_for_timeout(1000)
        at = now()
        slowed(p, 90, **({"/wheels": 90.0} if what == "gone" else {}))
        p.until(lambda: any("Lost contact" in w for _, w, *_ in p.said("line", at)), 40, "contact was never lost")
        t = next(t for t, w, *_ in p.said("line", at) if "Lost contact" in w)
        if what == "search":
            still_runs(p)
        assert what != "gone" or [r for r in p.net.by.values() if r["p"] == "/wheels" and r["m"] == "POST" and r["asked"] >= at - 0.3
                                   and (r["over"] or 9e9) - max(at, r["asked"]) > 0.5], "no post of the press was held"
        if what != "search":
            p.up(9)
        return {"lost_after": ms(t, at)}
    scene(run, {"brain": True, **({"over": "h2"} if over == "h2" else {})}, tab="home" if what == "search" else "drive")


# ---------- outside the count: the parts of the page that no bar above holds by itself ----------

ONE_PORT = {"brain": True, "over": "h1"}
MY_NET = ("js/net.js", "  return {\n    send: function (url, opts, how) {", "  return window.myNet = {\n    send: function (url, opts, how) {")


@pytest.mark.parametrize("over", ["h1", "h2"])
@pytest.mark.parametrize("what", ["GET", "POST"])
def test_five_that_hang_do_not_stop_the_reads(scene, what, over):  # noqa: F811
    """M186: five requests with no limit of their own hang, as every read does. Reads go again within 6 s, lost
    contact is said, and a held press's posts still go."""
    def run(p):
        p.ready(LEFT)
        p.page.wait_for_timeout(1500)
        press_now(p)                             # the wheels' size is in
        p.page.wait_for_timeout(800)
        p.up(9)
        slowed(p, 90, **{"/hang": 90.0})
        p.page.evaluate("(m) => { for (let i = 0; i < 5; i++) myNet.send(localStorage.getItem('vp_server_url') + '/hang',"
                        " {method: m, headers: {'x-app-secret': '%s'}}).catch(() => {}); }" % CODE, what)
        a = now()
        p.until(lambda: any("Lost contact" in w for _, w, *_ in p.said("line", a)), 20, "contact was never lost")
        p.wait(a + 7)
        went = [ms(r["asked"], a) for r in the_reads(p) if r["asked"] > a and r["p"] != "/hang"
                and r["at"] == p.s.robot_url.split("//")[1]]
        b = press_now(p)
        p.page.wait_for_timeout(3000)
        p.up(9)
        drive = wheels(p, b)[0]
        row = {"went": went[:5], "posts": len(drive), "waited": max([ms(r["left"] or now(), r["asked"]) for r in drive] or [None]), "lost": [ms(t, a) for t, w, *_ in p.said("line", a) if "Lost contact" in w][0]}
        print(json.dumps(row))
        assert went and went[0] <= 6000, row
        assert row["posts"] >= 9 and row["waited"] <= 200, row
        return row
    scene(run, {"brain": True, **({"over": "h2"} if over == "h2" else {})}, patch=MY_NET)


def test_a_press_in_a_search_at_one_address(scene):  # noqa: F811
    """Five slow reads and the status poll have all six places as the finger comes down. The post makes room, and while
    the press is held no poll takes the free place again: one round of reads is dropped, and no more. The poll waits
    before the other reads, so a status still comes."""
    def run(p):
        search(p)
        p.ready(LEFT)
        p.page.wait_for_timeout(1500)
        press_now(p)                             # the wheels' size is in
        p.page.wait_for_timeout(1000)
        p.up(9)
        p.s.slow({"GET": 3.0, "/wheels": 0}, {"GET": 3.0})
        p.until(lambda: sum(r["m"] == "GET" for r in p.open_at(now())) >= 6, 15, "the six places were never taken")
        p.held = True
        a = press_now(p)
        full = sum(r["m"] == "GET" and r["asked"] < a for r in p.open_at(a))
        p.wait(a + HOLD_S)
        n = p.page.evaluate("window.downs.length")
        p.up(9)
        b = p.began(n, "pointerup")
        drive = [r for r in wheels(p, a)[0] if r["asked"] < b]
        gone = sorted(r["over"] for r in the_reads(p) if r.get("failed") and r["over"] and a < r["over"] < b - 0.05
                      and r["p"] not in ("/health", "/battery"))
        rounds = sum(y - x > 0.3 for x, y in zip([0, *gone], gone))
        polls = [ms(r["asked"], a) for r in the_reads(p) if r["p"].endswith("/mission/status") and a < r["asked"] < b]
        row = {"full": full, "waited": max(ms(r["left"], r["asked"]) for r in drive if r["left"]), "rounds": rounds, "polls": polls,
               "first": ms(drive[0]["asked"], a), "posts": len(drive)}
        print(json.dumps(row))
        if full < 6:
            raise Void("a place was free")
        assert row["waited"] <= 200 and rounds <= 1, row
        assert len(polls) >= 2, row
        return row
    scene(run, ONE_PORT, tab="drive")


def press_now(p):
    x, y = p.middle(LEFT)
    n = p.page.evaluate("window.downs.length")
    p.down(9, (x, y))
    return p.began(n, "pointerdown")


def test_the_first_press_waits_for_no_slow_read(scene):  # noqa: F811
    """The press posts nothing until the wheels' size is in. That one read goes beside the five places."""
    def run(p):
        search(p)
        p.ready(LEFT)
        p.page.wait_for_timeout(1500)
        slowed(p, 3)
        p.until(lambda: p.counted()[1] > 0, 15, "no read ever waited")
        p.held = True
        a = press_now(p)
        waits = p.counted()[1]
        p.page.wait_for_timeout(1500)
        drive = wheels(p, a)[0]
        row = {"waits": waits, "first": ms(drive[0]["asked"], a) if drive else None}
        print(json.dumps(row))
        p.up(9)
        if not waits:
            raise Void("no read waited")
        assert drive and row["first"] <= 500, row
        return row
    scene(run, SEARCH, tab="drive")


HANG = ("() => { for (let i = 0; i < 5; i++) myNet.send(localStorage.getItem('vp_server_url') + '/hang',"
        " {headers: {'x-app-secret': '%s'}}).catch(() => {}); }" % CODE)


def test_a_start_asks_for_its_policy_at_once(scene):  # noqa: F811
    """`findPolicy()`: its 2 s are not for the list. Five hang as it asks."""
    asks = ("app.js", 'survey ? "explore" : await findPolicy();', 'survey ? "explore" : (window.hangFive(), await findPolicy());')

    def run(p):
        p.page.wait_for_timeout(3000)            # connected, and its first reads are in
        slowed(p, 0, **{"/hang": 90.0})
        p.page.evaluate("() => { window.hangFive = () => { (" + HANG + ")(); window.hung = performance.now(); }; }")
        p.page.fill("#brain-target", "unicorn")
        p.page.wait_for_function("() => !document.getElementById('btn-brain-mission').disabled", timeout=20000)
        p.page.click("#btn-brain-mission")
        p.page.wait_for_function("() => window.hung", timeout=20000)
        at = p.origin + p.page.evaluate("window.hung") / 1000
        p.page.wait_for_timeout(1500)
        went = [ms(r["asked"], at) for r in p.rows("/world/goal", at - 0.05, "GET")]      # two clocks
        row = {"open": p.counted()[0], "went": went}
        print(json.dumps(row))
        assert went and went[0] <= 300, row
        return row
    scene(run, SEARCH, tab="home", patch=[MY_NET, asks])


@pytest.mark.parametrize("what", ["walk", "search"])
def test_a_status_is_read_behind_slow_reads(scene, what):  # noqa: F811
    """`driveViaBrainStep()` and `pollBrainOnce()`, at one address."""
    def run(p):
        (walk if what == "walk" else search)(p)
        slowed(p, 0, **{"/hang": 90.0})
        p.page.evaluate(HANG)
        a = now()
        p.wait(a + 4)
        went = [ms(r["asked"], a) for r in the_reads(p) if r["p"].endswith("/mission/status") and a < r["asked"] < a + 4]
        row = {"waits": p.counted()[1], "went": went}
        print(json.dumps(row))
        assert len(went) >= 2, row
        return row
    scene(run, {"brain": True, "over": "h2", "phone": what == "walk"}, walk=what == "walk", patch=MY_NET)


def frames(p, since):
    return sorted((r for r in the_reads(p) if r["p"] == "/frame" and r["asked"] >= since), key=lambda r: r["asked"])


def test_the_next_frame_goes_as_one_is_in(scene):  # noqa: F811
    """A poll that found one out asked for it."""
    def run(p):
        search(p)
        slowed(p, 0, **{"/frame": 1.0})
        a = now()
        p.wait(a + 12)
        f = [r for r in frames(p, a) if r["over"]]
        row = {"between": [ms(y["asked"], x["over"]) for x, y in zip(f, f[1:])]}
        print(json.dumps(row))
        assert len(f) >= 8 and sorted(row["between"])[len(row["between"]) // 2] <= 100, row
        return row
    scene(run, SEARCH, tab="home")


@pytest.mark.parametrize("how", ["no-answer", "never-settles"])
def test_a_frame_that_hangs_makes_way(scene, how):  # noqa: F811
    """A followed frame is given up after 8 s. An iPhone's may never settle, even then (3.232.B)."""
    never = """(() => { const real = window.fetch; window.fetch = (u, o) => String(u).endsWith('/frame') && window.hangs
        ? (window.asked = (window.asked || []).concat(performance.now()), new Promise(() => {})) : real(u, o); })()"""

    def run(p):
        search(p)
        p.page.wait_for_timeout(1500)
        if how == "no-answer":
            slowed(p, 0, **{"/frame": 60.0})
        else:
            p.page.evaluate("window.hangs = true")
        a = now()
        p.wait(a + 13)
        at = [r["asked"] for r in frames(p, a)] if how == "no-answer" else \
            [p.origin + t / 1000 for t in p.page.evaluate("window.asked || []")]
        row = {"asked": [ms(t, a) for t in at]}
        print(json.dumps(row))
        assert len(at) >= 2 and 7500 <= ms(at[1], at[0]) <= 10000, row
        if how == "no-answer":                   # it is ended, and not only left behind
            assert frames(p, a)[0].get("failed") and ms(frames(p, a)[0]["over"], at[0]) <= 8400, row
        return row
    scene(run, SEARCH, tab="home", init=never)


def test_a_frame_waits_with_its_limit_standing(scene):  # noqa: F811
    """It waits 5 s behind five that hang and then takes 6: its 8 s are for the robot, not for the list."""
    def run(p):
        search(p)
        p.page.wait_for_timeout(1500)
        slowed(p, 0, **{"/hang": 90.0, "/frame": 6.0})
        p.page.evaluate(HANG)
        a = now()
        p.wait(a + 14)
        row = {"frames": [(ms(r["asked"], a), ms(r["over"], a), bool(r.get("failed"))) for r in frames(p, a)], "waits": p.counted()[1]}
        print(json.dumps(row))
        first = frames(p, a)[0]
        if first["asked"] < a + 3:
            raise Void("the first frame did not wait")
        assert first["over"] and not first.get("failed"), row
        return row
    scene(run, SEARCH, tab="home", patch=MY_NET)


def test_connecting_to_a_search_waits_for_no_frame(scene):  # noqa: F811
    """The robot is there already. The autopilot's status is read once, and then the poll starts: not behind a frame
    that hangs."""
    def run(p):
        p.page.wait_for_timeout(3000)
        mark = p.s.http.get("/health").json()["stop_mark"]
        p.s.post("/mission/start", target_object="unicorn", policy="frontier", stop_mark=mark, own_stops=[])
        slowed(p, 0, **{"/frame": 60.0})
        a = now()
        p.page.evaluate("(url) => { document.getElementById('cfg-brain-url').value = url; document.getElementById('btn-brain-connect').click(); }",
                        p.s.brain_url)
        p.page.wait_for_timeout(6000)
        went = [ms(r["asked"], a) for r in the_reads(p) if r["p"].endswith("/mission/status") and r["asked"] > a]
        row = {"went": went}
        print(json.dumps(row))
        assert len(went) >= 5, row
        return row
    scene(run, SEARCH, tab="home", init="localStorage.removeItem('vp_brain_url')")


def test_the_ending_shows_a_frame_from_after_it(scene):  # noqa: F811
    """The one that is out may be from before the ending."""
    def run(p):
        search(p)
        p.page.wait_for_timeout(1500)
        slowed(p, 0, **{"/frame": 2.0})
        p.until(lambda: frames(p, 0) and not frames(p, 0)[-1]["over"] and now() - frames(p, 0)[-1]["asked"] < 0.3, 10, "no frame was out")
        a = now()
        p.s.post("/mission/stop")
        ending = lambda: [x for x in p.said("toasts", a) if "Mission Cancelled" in x[1]]        # noqa: E731
        p.until(ending, 20, "the ending was never told")
        told = ending()[0][0]
        row = {"told": ms(told, a), "frames": [(ms(r["asked"], a), ms(r["over"], a)) for r in frames(p, a - 0.5)]}
        print(json.dumps(row))
        assert any(r["asked"] > a and r["over"] and r["over"] <= told + 0.05 for r in frames(p, a)), row
        return row
    scene(run, SEARCH, tab="home")
