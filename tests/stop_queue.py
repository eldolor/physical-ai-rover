# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AD's scene, for tests/test_ui_stop_queue_3399.py: the real page in Chromium over real servers, and
what each request of it did by the browser's own clock and by the server's.

The servers are `evaluations/twin-ux-3399/AD/probe.py`'s: the robot server on the fake motor board (a turn of 90
degrees takes 1.3 s) over a stub ROS bridge, and the autopilot, both under `held.py`, which slows their reads. A
load is always held there and never with `page.route()`: a request that Playwright holds takes no connection.
Chromium's clock and `time.monotonic()` are one clock here. Every time in this file is in seconds of it.
"""
import importlib.util
import functools
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
AD = ROOT / "evaluations/twin-ux-3399/AD"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, AD / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


probe = _load("probe")
foreign = _load("foreign")           # it imports probe by that name
CODE, GAP_S, now = probe.CODE, probe.GAP_S, time.monotonic
LEFT, RIGHT, FORWARD, LOOK, TILT = "#btn-left", "#btn-right", "#btn-forward", "#btn-look-left", "#btn-tilt-up"
DRIVE, BAR, HOME, CLOSE, RECORD = probe.DRIVE, probe.BAR, probe.HOME, probe.CLOSE, probe.RECORD
PAD = "body.drive-joystick #btn-stop"            # 3.458.C: the one STOP, in the joystick's view; the probe has the name of before
MAP, REMAP = "#world-map", "#btn-remap"
SLOW = {"GET": 3.0, "/wheels": 0}
ZERO = re.compile(r'"left_rad_s":\s*-?0(\.0)?,\s*"right_rad_s":\s*-?0(\.0)?\}')


class Bridge(foreign.Bridge):
    """With a map, so that a tap on it is a goal and a re-map is offered."""
    WIDE = 80

    def act(self, route, body):
        if route == "GET /slam/map":
            return {"session": "s1", "version": 1, "resolution_m": 0.1, "width": self.WIDE, "height": self.WIDE,
                    "origin_x_m": -4.0, "origin_y_m": -4.0, "origin_yaw_rad": 0.0, "data": [0] * self.WIDE ** 2}
        if route == "POST /goal":
            self.goals = getattr(self, "goals", []) + [json.loads(body)]
        return super().act(route, body)


class Stack(probe.Stack):
    _actuator = foreign.Stack._actuator

    def __init__(self, brain=False, over=None, phone=False, drive="direct", old=False):
        os.environ["AD_BEFORE_3454"] = "1" if old else ""     # read by held.py
        try:
            super().__init__(brain, over, phone, drive, Bridge)
        finally:
            del os.environ["AD_BEFORE_3454"]
        for _ in range(100):                   # the static site of `over` starts by itself
            try:
                httpx.get(self.page_url, timeout=2)
                break
            except httpx.HTTPError:
                time.sleep(0.05)
        self.http = httpx.Client(base_url=self.robot, timeout=60, headers={"x-app-secret": CODE, "x-driver": "twin-dpad"})
        self.done = threading.Event()
        if drive == "ros":
            w = self.http.get("/wheels").json()
            threading.Thread(target=self._actuator, args=(w["wheel_radius_m"], w["track_width_m"]), daemon=True).start()
            time.sleep(1.0)

    def close(self):
        if hasattr(self, "done"):
            self.done.set()
        super().close()

    def truth(self):
        return httpx.get(self.body + "/truth", headers={"x-app-secret": CODE}, timeout=5).json()


class Heading(threading.Thread):
    """The simulator's true heading, unwrapped, read all the time: [(t, degrees)]."""

    def __init__(self, stack):
        super().__init__(daemon=True)
        self.s, self.at, self.off, self.fault = stack, [], threading.Event(), None
        self.start()

    def run(self):
        try:
            self._read()
        except Exception as e:                   # one that died has seen nothing, and "it stood still" would pass
            self.fault = e

    def _read(self):
        c = httpx.Client(headers={"x-app-secret": CODE}, timeout=5)
        last, total = None, 0.0
        while not self.off.wait(0.01):
            h = c.get(self.s.body + "/truth").json()["heading_deg"]
            total += 0.0 if last is None else (h - last + 180) % 360 - 180
            last = h
            self.at.append((now(), total))

    def when(self, t):
        assert self.fault is None, ("the heading was not read", self.fault)
        return next((h for x, h in self.at if x >= t), self.at[-1][1])

    def moved(self, a, b):
        """The largest way from where it stood at `a`, until `b`."""
        there = self.when(a)
        return max([abs(h - there) for x, h in self.at if a <= x <= b] or [0.0])

    def first_motion(self, since):
        there = self.when(since)
        return next((x for x, h in self.at if x >= since and abs(h - there) > 0.5), None)


# What the page says, by its own clock (ms): the line beside the controls, the log, the toasts.
SAYS = """() => {
  window.line = []; window.logged = []; window.toasts = []; window.flash = [];
  const note = document.getElementById('drive-note'), log = document.getElementById('log');
  const read = () => { const l = window.line, x = note.hidden ? '' : note.textContent, k = note.hidden ? '' : note.dataset.kind;
    if (!l.length || l[l.length - 1][1] !== x) l.push([performance.now(), x, k]); };
  read();
  new MutationObserver(read).observe(note, {childList: true, characterData: true, subtree: true, attributes: true});
  new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach((n) => { if (n.nodeType === 1 && n.matches('.entry'))
    window.logged.push([performance.now(), n.textContent, n.className]); }))).observe(log, {childList: true});
  new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach((n) => { if (n.nodeType === 1 && n.matches('.toast'))
    window.toasts.push([performance.now(), n.textContent]); }))).observe(document.getElementById('toast-stack'), {childList: true});
  const safe = document.getElementById('tel-safety');
  new MutationObserver(() => { if (/VETO/i.test(safe.textContent)) window.flash.push(performance.now()); })
    .observe(safe, {childList: true, characterData: true, subtree: true});
}"""


class Net(probe.Net):
    """With who drove, and what was posted."""

    def _on(self, name, e):
        super()._on(name, e)
        if name == "requestWillBeSent" and e["requestId"] in self.by:
            q = e["request"]
            self.by[e["requestId"]].update(body=q.get("postData") or "",
                                           driver={k.lower(): v for k, v in q["headers"].items()}.get("x-driver", ""))


def is_tap(r):
    """A request that a tap sends: a verb, a camera's step, or a goal."""
    return r["m"] == "POST" and r["p"] in ("/action", "/world/goal")


def most_open(rows, start, end):
    marks = []
    for r in rows:
        marks += [(r[start], 1), (r.get(end) or 9e9, -1)]
    most = n = 0
    for _, d in sorted(marks):
        n += d
        most = max(most, n)
    return most


def planted(body, route):
    route.fulfill(body=body, content_type="application/javascript")


class Page:
    def __init__(self, stack, browser, tab="drive", controls="buttons", walk=False, engineer=True, step=90, patch=None, init=None):
        self.s = stack
        self.ctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, ignore_https_errors=True,
                                       device_scale_factor=2)
        seed = {"vp_server_url": stack.robot_url, "vp_active_tab": "record" if walk else tab, "vp_debug_readouts": "1" if engineer else "0",
                "vp_drive_controls": controls, "vp_guide_onboarded": "1", "guidanceMode": "robot", "vp_cfg_server_secret": CODE,
                "vp_record_walk": "1" if walk else "0", "vp_drive_via_brain": "1" if walk else "0", "vp_turn_step_deg": str(step)}
        if stack.brain:
            seed.update(vp_brain_url=stack.brain_url, vp_cfg_brain_secret=CODE)
        self.ctx.add_init_script("(() => { const s = %s; for (const k in s) localStorage.setItem(k, s[k]); })()" % json.dumps(seed))
        self.ctx.add_init_script(probe.SEE)
        if init:
            self.ctx.add_init_script(init)
        self.page = self.ctx.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.net = Net(self.page)
        # A fault planted in the page's own file, or a list of them, each in another file.
        for name, old, new in [patch] if isinstance(patch, tuple) else patch or []:
            text = (ROOT / "web-twin" / name).read_text()
            assert text.count(old) == 1, (name, old, text.count(old))
            self.page.route("**/" + name, functools.partial(planted, text.replace(old, new)))
        if not engineer:                       # the arrows are Engineer mode's, and stand in for a joystick with no wheels
            self.page.route("**/wheels", lambda r: r.fulfill(status=404, json={"detail": "Not Found"})
                            if r.request.method == "GET" else r.continue_())
        self.page.goto(stack.page_url, wait_until="load")
        self.page.evaluate(SAYS)
        self.origin, self.fingers, self.t0 = self.net.origin(), {}, now()
        self.net.cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 5})

    # ---------- the hands ----------
    def ready(self, sel):
        self.page.wait_for_function("(s) => { const b = document.querySelector(s); return b && !b.disabled && b.checkVisibility(); }",
                                    arg=sel, timeout=30000)

    def middle(self, sel):
        b = self.page.locator(sel).bounding_box()
        return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2

    def wait(self, until):
        if until > now():
            self.page.wait_for_timeout((until - now()) * 1000)

    def _touch(self, kind, on):
        self.net.cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [
            {"x": x, "y": y, "id": i} for i, (x, y) in on.items()]})

    def down(self, i, at):
        self.fingers[i] = at
        self._touch("touchStart", self.fingers)

    def move(self, i, at):
        self.fingers[i] = at
        self._touch("touchMove", self.fingers)

    def up(self, i):
        at = self.fingers.pop(i)
        self._touch("touchEnd", {i: at} if self.fingers else {})

    def press(self, sel, how="mouse", at=None):
        """One tap or key on it; when the page saw it begin."""
        n = self.page.evaluate("window.downs.length")
        if how == "key":
            self.page.focus(sel)
            self.page.keyboard.press("Enter")
        elif how == "touch":
            self.down(1, at or self.middle(sel))
            self.page.wait_for_timeout(1000 * probe.TAP_DOWN_S)
            self.up(1)
        else:
            self.page.mouse.move(*(at or self.middle(sel)))
            self.page.mouse.down()
            self.page.wait_for_timeout(1000 * probe.TAP_DOWN_S)
            self.page.mouse.up()
        kind = "keydown" if how == "key" else "pointerdown"
        return self.began(n, kind)

    def began(self, n, kind):
        self.page.wait_for_function("([n, k]) => window.downs.slice(n).some((d) => d[0] === k)", arg=[n, kind], timeout=5000)
        at = self.page.evaluate("([n, k]) => window.downs.slice(n).find((d) => d[0] === k)[1]", [n, kind])
        return self.origin + at / 1000

    def taps(self, sels, gap=GAP_S, how="mouse"):
        """One after the other, `gap` apart. The clicks' own times: a tap acts at its click."""
        n, t0, spots = self.page.evaluate("window.downs.length"), now(), {s: self.middle(s) for s in set(sels) if isinstance(s, str)}
        for i, sel in enumerate(sels):
            self.wait(t0 + i * gap)
            self.press(sel if isinstance(sel, str) else MAP, how, spots.get(sel) if isinstance(sel, str) else sel)
        self.pressed = [self.origin + d[1] / 1000 for d in self.page.evaluate("(n) => window.downs.slice(n)", n)
                        if d[0] == ("keydown" if how == "key" else "click")]
        return t0

    def tab(self, name):
        self.page.click("#tab-btn-" + name)

    def see(self, sel):
        self.page.locator(sel).scroll_into_view_if_needed()

    # ---------- what happened ----------
    def rows(self, path, since, method="POST"):
        return [r for r in self.net.by.values() if r["p"].endswith(path) and r["m"] == method and r["asked"] >= since - 0.001]

    def had(self, path, since, method="POST", who="robot", driver="twin-dpad"):
        return [r for r in self.s.rows[who] if r["p"].endswith(path) and r["m"] == method and r["t"] >= since - 0.001
                and (who == "brain" or r["driver"] == driver)]

    def open_at(self, t, robot_only=True):
        return [r for r in self.net.open_at(t) if r["at"] == self.s.robot_url.split("//")[1]]

    def counted(self):
        """The page's own count: [open, reads that wait]."""
        return self.page.evaluate("() => { const d = {}; document.dispatchEvent("
                                  "new CustomEvent('picar:open-requests', {detail: d})); return d.open; }")

    def sent_taps(self, since=0.0):
        return [r for r in self.net.by.values() if is_tap(r) and r["asked"] >= since]

    def said(self, what, since=0.0):
        """[(t, words, kind or class)] of `line`, `logged` or `toasts`."""
        return [(self.origin + x[0] / 1000, *x[1:]) for x in self.page.evaluate("(w) => window[w]", what)
                if self.origin + x[0] / 1000 >= since]

    def until(self, what, timeout=30.0, why="it never came"):
        end = now() + timeout
        while not what():
            assert now() < end, why
            self.page.wait_for_timeout(50)

    def idle(self, timeout=60.0):
        """Every tap and every Stop of this page is over."""
        self.until(lambda: all(r["over"] for r in self.net.by.values() if r["m"] == "POST"), timeout, "a request is still open")

    def rest(self):
        """Every request over, the robot still, the search ended."""
        self.s.well()
        end = now() + 40
        busy = ("robot", "brain")
        while now() < end and any("end" not in r and "hung_up" not in r for k in busy for r in self.s.rows[k]):
            self.page.wait_for_timeout(100)
        self.ctx.close()
        if self.s.brain:
            self.s.post("/mission/stop")
        self.s.post("/stop")
        self.s.bridge.goal = None
