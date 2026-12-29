# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.454's harness (docs/plans/ros-alignment/3.454-stop-outlives-person-verb.md).

    python evaluations/stop-outlives-3454/count.py trial ROWS.jsonl --only page8,hang1 [--runs 1] [--lanes 2]
    python evaluations/stop-outlives-3454/count.py run ROWS.jsonl --dev /path/to/a/dev/checkout
    python evaluations/stop-outlives-3454/count.py judge ROWS.jsonl

One run: commands to the LEFT, one STOP, then one press to the RIGHT, on `show.py`'s stack (the
real robot server on the fake motor board, 3.452's stub bridge). In a `page` cell each is a real
pointer tap on the real page in Chromium; in the others an HTTP post, where the order at the server
matters. LEFT and RIGHT are told apart by the sign of the board's own wheel setpoints.
"""
import argparse
import collections
import concurrent.futures
import json
import math
import statistics
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import httpx
import show
from show import ME, REPO, now

RIGHT = {"action": "RIGHT", "angle": 90}
NAV2 = 1.0                      # the stub nav2's own pivot, wheel rad/s: slower than any press
TAP_DOWN_S = 0.08               # shorter than the page's HOLD_START_MS (300 ms), so a tap

# drive: `direct`, `ros` (the actuator posts) or `fallback` (`drive: ros`, the actuator silent).
# bridge: `ok`, or `hang` from the first tap on. at: seconds of each LEFT; stop: of the STOP (None: no
# STOP); again: seconds from the STOP to the RIGHT press. wheels: the last LEFT is a held press's
# post. nav2: a goal is live and driving when the first tap lands.
CELLS = {
    # the real page
    "page1": dict(drive="direct", page=True, at=(0.0,), stop=0.6),
    "page8": dict(drive="direct", page=True, at=[0.25 * i for i in range(8)], stop=2.0),
    "page1-ros": dict(drive="ros", page=True, at=(0.0,), stop=0.6),
    "page8-ros": dict(drive="ros", page=True, at=[0.25 * i for i in range(8)], stop=2.0),
    "page8-fallback": dict(drive="fallback", page=True, at=[0.25 * i for i in range(8)], stop=2.0),
    "page1-hang": dict(drive="direct", page=True, bridge="hang", at=(0.0,), stop=0.6),
    "page8-hang": dict(drive="direct", page=True, bridge="hang", at=[0.25 * i for i in range(8)], stop=2.0),
    "page1-ros-hang": dict(drive="ros", page=True, bridge="hang", nav2=True, at=(0.0,), stop=0.6, again=3.5),
    "page8-ros-hang": dict(drive="ros", page=True, bridge="hang", nav2=True, at=[0.25 * i for i in range(8)],
                           stop=2.0, again=6.0),
    # the order at the server
    "queue2": dict(drive="direct", at=(0.0, 0.25), stop=0.6),
    "queue2-fallback": dict(drive="fallback", at=(0.0, 0.25), stop=0.6),
    "wheels-queue": dict(drive="direct", wheels=True, at=(0.0, 0.25), stop=0.6),
    "wheels-hang": dict(drive="direct", wheels=True, bridge="hang", at=(0.0,), stop=0.6),
    # no STOP: every tap is carried out
    "go1": dict(drive="direct", page=True, at=(0.0,), stop=None),
    "go4": dict(drive="direct", page=True, at=[0.25 * i for i in range(4)], stop=None),
    "go1-ros": dict(drive="ros", page=True, at=(0.0,), stop=None),
    "go4-ros": dict(drive="ros", page=True, at=[0.25 * i for i in range(4)], stop=None),
}


class Faults(dict):
    """The stub's faults, with a log of every request it had and what it did to it."""

    def __init__(self):
        super().__init__()
        self.log = []

    def get(self, route, default=None):
        what = super().get(route, super().get("*", default))
        self.log.append((now(), route, what))
        return what


class Stack(show.Stack):
    def __init__(self, drive, repo):
        super().__init__("direct" if drive == "direct" else "ros", repo)
        self.bridge.faults, self.done, self.nav2_posts = Faults(), threading.Event(), 0
        if drive == "ros":
            w = self.http.get(self.url + "/wheels").json()
            threading.Thread(target=self._actuator, args=(w["wheel_radius_m"], w["track_width_m"]),
                             daemon=True).start()

    def _actuator(self, r, track):
        """ROS's wheel plugin: a post every 50 ms, a person's twist over nav2's."""
        c = httpx.Client(base_url=self.url, timeout=5, headers={"x-driver": "ros"})
        while not self.done.wait(0.05):
            v, w, at = self.bridge.twist
            if now() - at < 0.25:
                left, right = (v - w * track / 2) / r, (v + w * track / 2) / r
            else:
                left, right = (-NAV2, NAV2) if self.bridge.goal is not None else (0.0, 0.0)
            try:
                got = c.post("/wheels", json={"left_rad_s": left, "right_rad_s": right}).json()
                self.nav2_posts += any((got.get("applied") or {}).values())
            except (httpx.HTTPError, ValueError):
                pass

    def close(self):
        if hasattr(self, "done"):
            self.done.set()
        super().close()

    def ready(self):
        """The bridge well again, nav2 let go, the wheels at rest: the next run starts as the first."""
        self.bridge.faults.clear()
        self.bridge.over.set()
        self.bridge.over = threading.Event()
        end = now() + 15
        while now() < end:
            h = self.http.get(self.url + "/health").json()
            log = self.setpoints()
            still = not log or (not log[-1]["left"] and not log[-1]["right"] and now() - log[-1]["t"] > 1.2)
            if still and not h["nav2_hold"]["held"] and self.bridge.goal is None:
                return
            time.sleep(0.05)
        raise RuntimeError("VOID the robot never came to rest before the run")


class Hands:
    """One person's thumb: on the page, or as posts."""

    def __init__(self, stack, page):
        self.stack, self.page, self.threads = stack, page, []

    def open(self):
        self.page.add_init_script("localStorage.setItem('vp_server_url', %s);"
                                  "localStorage.setItem('vp_active_tab', 'drive');" % json.dumps(self.stack.url))
        self.page.goto(self.stack.url, wait_until="load")
        self.page.wait_for_function("() => { const b = document.getElementById('btn-left');"
                                    " return b && !b.disabled && b.offsetParent; }", timeout=20000)
        self.page.locator("#btn-left").scroll_into_view_if_needed()

    def _post(self, path, body, **head):
        def go():
            self.stack.http.post(self.stack.url + path, json=body, headers={**ME, **head})
        self.threads.append(threading.Thread(target=go))
        self.threads[-1].start()

    def wait(self, until):
        left = until - now()
        if left > 0:
            self.page.wait_for_timeout(left * 1000) if self.page else time.sleep(left)

    def tap(self, what, wheels=False):
        t = now()
        if self.page:
            box = self.page.locator({"LEFT": "#btn-left", "RIGHT": "#btn-right", "STOP": "#btn-stop"}[what]).bounding_box()
            self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            t = now()
            self.page.mouse.down()
            self.page.wait_for_timeout(TAP_DOWN_S * 1000)
            self.page.mouse.up()
        elif what == "STOP":
            self._post("/stop", {}, **{"x-stop-tap": uuid.uuid4().hex})
        elif wheels:
            self._post("/wheels", {"left_rad_s": -2.0, "right_rad_s": 2.0})
        else:
            self._post("/action", show.LEFT if what == "LEFT" else RIGHT)
        return t


def one(stack, page, cell):
    c = CELLS[cell]
    try:
        stack.ready()
        hands = Hands(stack, page)
        if c.get("nav2"):
            got = stack.http.post(stack.url + "/world/goal", json={"x_m": 1.0, "y_m": 1.0}).json()
            assert got.get("accepted") or got.get("state"), f"VOID no goal: {got}"
            time.sleep(1.0)
        log0 = stack.setpoints()
        seq = log0[-1]["seq"] if log0 else 0
        n, asked, posts = len(stack.rows), len(stack.bridge.faults.log), stack.nav2_posts
        h0 = stack.heading()
        t0 = now() + 0.05
        if c.get("bridge"):
            stack.bridge.faults["*"] = c["bridge"]
        for i, at in enumerate(c["at"]):
            hands.wait(t0 + at)
            hands.tap("LEFT", wheels=c.get("wheels") and i == len(c["at"]) - 1)
        stop_tap = None
        if c["stop"] is not None:
            hands.wait(t0 + c["stop"])
            stop_tap = hands.tap("STOP")
            hands.wait(stop_tap + c.get("again", 0.4))
            hands.tap("RIGHT")
        want = len(c["at"]) + (2 if c["stop"] is not None else 0)

        def mine():
            return [r for r in stack.rows[n:] if r["p"].rsplit("/", 1)[-1] in ("action", "stop", "wheels")
                    and r["driver"] == "twin-dpad"]
        end = now() + 30
        while len(mine()) < want and now() < end:
            hands.wait(now() + 0.05)
        hands.wait(now() + 1.3)                 # an accepted wheel command ends at the watchdog's 1 s
        for t in hands.threads:
            t.join(5)
        return {"cell": cell, "stop_tap": stop_tap, "h0": h0, "h1": stack.heading(),
                **facts(c, mine(), stack.setpoints(seq), stack.bridge.faults.log[asked:], t0, stop_tap),
                "nav2_drove": stack.nav2_posts - posts}
    except Exception as e:  # noqa: BLE001 -- a void row says why
        return {"cell": cell, "void": f"{type(e).__name__}: {e}"[:400]}


def spans(log, side):
    """[from, to, rad/s] while the board's setpoints turned the body LEFT (`side` -1) or RIGHT (1)."""
    out = []
    for a, b in zip(log, [*log[1:], None]):
        if (a["left"] > 0) - (a["left"] < 0) == side and (a["right"] > 0) - (a["right"] < 0) == -side:
            out.append([a["t"], b["t"] if b else None, round(abs(a["left"]), 2)])
    return out


def facts(c, reqs, log, asked, t0, stop_tap):
    """Every time in a row is ms from the moment the server had the STOP (no STOP: from the first tap)."""
    stop = next((r for r in reqs if r["p"].endswith("/stop")), None)
    zero = stop["t"] if stop else t0

    def ms(t):
        return None if t is None else round(1000 * (t - zero), 1)
    cmds = []
    for r in sorted((r for r in reqs if not r["p"].endswith("/stop")), key=lambda r: r["t"]):
        body = json.loads(r["body"] or "{}")
        ans = json.loads(r["answer"] or "{}")
        got = ans.get("result") if isinstance(ans.get("result"), dict) else {}
        cmds.append({"what": body.get("action") or "WHEELS", "t": ms(r["t"]), "end": ms(r["end"]),
                     "executed": ans.get("executed"), "reason": ans.get("reason"), "via": got.get("via"),
                     "superseded": got.get("superseded")})
    return {"tap_ms": ms(stop_tap), "stop_end": ms(stop["end"]) if stop else None, "cmds": cmds,
            "left": [[ms(a), ms(b), v] for a, b, v in spans(log, -1)],
            "right": [[ms(a), ms(b), v] for a, b, v in spans(log, 1)],
            "asked": collections.Counter(f"{r} {w or 'ok'}" for t, r, w in asked if t >= t0),
            "goal_reads": [[ms(t), w or "ok"] for t, r, w in asked if r == "GET /goal" and t >= t0]}


def block(cell, repo, runs, lane=0):
    """`runs` runs of one cell on one stack, a row each."""
    from playwright import sync_api
    stack = None
    c = CELLS[cell]
    try:
        with sync_api.sync_playwright() as p:
            stack = Stack(c["drive"], repo)
            page = None
            if c.get("page"):
                page = p.chromium.launch().new_context(viewport={"width": 390, "height": 844}).new_page()
                Hands(stack, page).open()
            time.sleep(1.0)
            for _ in range(runs):
                yield one(stack, page, cell)
    except Exception as e:  # noqa: BLE001
        yield {"cell": cell, "void": f"{type(e).__name__}: {e}"[:400]}
    finally:
        if stack is not None:
            stack.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["trial"])
    ap.add_argument("rows")
    ap.add_argument("--only", default=",".join(CELLS))
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--lanes", type=int, default=2)
    a = ap.parse_args()
    lock = threading.Lock()

    def lane(cell):
        for row in block(cell, REPO, a.runs):
            with lock, open(a.rows, "a") as f:
                f.write(json.dumps({**row, "arm": "dev", "counted": False}) + "\n")
                print(json.dumps(row), flush=True)
    with concurrent.futures.ThreadPoolExecutor(a.lanes) as x:
        for f in [x.submit(lane, c) for c in a.only.split(",")]:
            f.result()
