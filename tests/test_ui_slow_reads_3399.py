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
from tests.test_ui_stop_queue_3399 import (Void, chromium, ms, scene, search, the_stop_went)  # noqa: E402,F401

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
        self.s, self.at, self.off = stack, [], threading.Event()
        self.start()

    def run(self):
        with httpx.Client(base_url=self.s.robot, headers={"x-driver": "ros", "x-app-secret": CODE}, timeout=5) as c:
            while not self.off.wait(0.1):
                f = c.get("/health").json()["watchdog"]["last_fired"]
                if f and (not self.at or self.at[-1] != f["at"]):
                    self.at.append(f["at"])


def slowed(p, r, **more):
    p.s.slow({**({"GET": float(r)} if r else {}), "/wheels": 0, **more})


def the_reads(p):
    """This page's reads, by the browser's record, without its files."""
    return [r for r in p.net.by.values() if r["m"] == "GET" and r.get("kind") == "Fetch"]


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
        finally:
            for t in (fired, turned):
                if t:
                    t.off.set()
                    t.join()
        drive, _, had, _ = wheels(p, a)
        # behind a turn under way the server holds the first post itself, on any page: from its answer on
        since = max([a] + [x["end"] for x in p.had("/action", p.tapped or a) if x.get("end")]) if p.tapped else a
        ts = [x["t"] for x in had if x["t"] >= since]
        assert drive and ts, "the held press sent no post"
        row = {"waited": max(ms(x["left"], x["asked"]) for x in drive if x["left"]), "gap": max(ms(y, x) for x, y in zip(ts, [*ts[1:], b])),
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
        reads = [x for x in the_reads(p) if (x["over"] or 9e9) > a]
        polls = [x for x in reads if x["p"].endswith("/mission/status")]
        most = {at: most_open([x for x in reads if x["at"] == at and x not in polls], "asked", "over") for at in {x["at"] for x in reads}}
        answers = [x["over"] for x in sorted(reads, key=lambda x: x["over"] or 9e9)
                   if x["p"].endswith("/mission/status") and x["over"] and x["over"] <= a + WATCH_S]
        row = {"frames_open": most_open([x for x in reads if x["p"] == "/frame"], "asked", "over"), "reads_open": sorted(most.values()),
               "polls_open": most_open(polls, "asked", "over"),
               "status": len(answers), "status_gap": max([ms(y, x) for x, y in zip(answers, answers[1:])] or [None]),
               "came": came(reads, a, b), "lost": [w for _, w, *_ in p.said("line", a) if "Lost contact" in w][:1]}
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
        p.s.post("/mission/stop")                 # another phone's
        ended = now()
        said = lambda: next((x for x in p.rows("/mission/status", ended, "GET") if x["over"]), None)        # noqa: E731
        p.until(said, 10, "no status after the end")
        at = said()["over"]
        p.until(lambda: p.said("toasts", at), 60, "the ending was never told")
        t, words, *_ = p.said("toasts", at)[0]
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
        if end == "stop":
            p.see(BAR)
            runs = p.page.evaluate("document.getElementById('btn-brain-mission').textContent === 'Stop'")
            p.holding = True
            at = p.press(BAR, "touch")
            row = the_stop_went(p, at, brain=int(runs))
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
        assert last <= frozen + 0.5 and not row["posts_after"], ("the page was not still", row)
        assert row["stopped"] is not None and row["stopped"] <= 1300, row
        assert row["moved_later"] <= 0.5, row
        return row
    scene(run, {}, tab="drive")


# ---------- P3 ----------

@pytest.mark.parametrize("over", ["h1", "h2"])
@pytest.mark.parametrize("what", ["press", "search"])
def test_lost_contact_is_still_said(scene, what, over):  # noqa: F811
    """P3: every read hangs. `h1`: each server at its own port, over HTTP/1.1."""
    def run(p):
        if what == "search":
            search(p)
            p.page.wait_for_timeout(3000)
        else:
            press(p, "left", 0)
            p.page.wait_for_timeout(1000)
        at = now()
        slowed(p, 90)
        p.until(lambda: any("Lost contact" in w for _, w, *_ in p.said("line", at)), 40, "contact was never lost")
        t = next(t for t, w, *_ in p.said("line", at) if "Lost contact" in w)
        if what == "press":
            p.up(9)
        return {"lost_after": ms(t, at)}
    scene(run, {"brain": True, **({"over": "h2"} if over == "h2" else {})}, tab="home" if what == "search" else "drive")
