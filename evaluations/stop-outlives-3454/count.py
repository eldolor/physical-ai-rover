# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.454's harness (docs/plans/ros-alignment/3.454-stop-outlives-person-verb.md).

    python evaluations/stop-outlives-3454/count.py trial ROWS.jsonl --only page8,hang1 [--runs 1] [--lanes 2]
    python evaluations/stop-outlives-3454/count.py run ROWS.jsonl --dev /path/to/a/dev/checkout
    python evaluations/stop-outlives-3454/count.py judge ROWS.jsonl

One run: commands to the LEFT, one STOP, then one press (or goal) to the RIGHT, on `show.py`'s stack (the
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
SLOW_S = 0.8                    # inside the watchdog's 1 s
NAV2 = 1.0                      # the stub nav2's own pivot, wheel rad/s: slower than any press
HELD_POSTS, HELD_GAP_S = 4, 0.25        # a held press as the page sends it, then its zero
GOAL_S = 2.5                    # the new goal is watched this long, then ended
WELL_S = 15.0                   # the bridge well again: the robot rests and nav2's hold is let go within this
TAP_DOWN_S = 0.08               # shorter than the page's HOLD_START_MS (300 ms), so a tap

# drive: `direct`, `ros` (the actuator posts) or `fallback` (`drive: ros`, the actuator silent).
# bridge: `ok`, or from the first tap on `hang` (every route) or `slow` (`GET /goal` alone, SLOW_S
# late) or `slow1` (the first `GET /goal` alone, the first tap's). at: seconds of each LEFT; stop: of the STOP (None: no STOP); again: seconds from the STOP to the RIGHT press. wheels: the last LEFT is a held press's
# post, and the RIGHT is a held press. goal: the RIGHT is a person's goal, which nav2 drives. nav2: a
# goal is live and driving when the first tap lands.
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
    # the goal read alone is slow, so the late verb still has ROS to run through. Not a hang of 2 s: the
    # watchdog then cuts about one verb in four on dev (the section's "Found beside it")
    "page1-ros-slow": dict(drive="ros", page=True, bridge="slow", at=(0.0,), stop=0.4, again=5.0),
    "page8-ros-hang": dict(drive="ros", page=True, bridge="hang", nav2=True, at=[0.25 * i for i in range(8)],
                           stop=2.0, again=6.0),
    # the order at the server
    "queue2": dict(drive="direct", at=(0.0, 0.25), stop=0.6),
    "queue2-fallback": dict(drive="fallback", at=(0.0, 0.25), stop=0.6),
    "wheels-queue": dict(drive="direct", wheels=True, at=(0.0, 0.25), stop=0.6),
    # not asked to show the fault on dev: the watchdog hides it there but for a moment ("Found beside it")
    "wheels-hang": dict(drive="direct", bridge="hang", wheels=True, at=(0.0,), stop=0.6, again=3.0),
    # an older tap still reads the goal as a new one is taken: it must not end it
    "goal-after": dict(drive="ros", bridge="slow1", goal=True, at=(0.0,), stop=0.2, again=0.1),
    # no STOP: every tap is carried out
    "go1": dict(drive="direct", page=True, at=(0.0,), stop=None),
    "go8": dict(drive="direct", page=True, at=[0.25 * i for i in range(8)], stop=None),
    "go1-ros": dict(drive="ros", page=True, at=(0.0,), stop=None),
    "go8-ros": dict(drive="ros", page=True, at=[0.25 * i for i in range(8)], stop=None),
    "go-wheels": dict(drive="direct", wheels=True, at=(0.0,), stop=None),
}


class Faults(dict):
    """The stub's faults, with a log of every request it had and what it did to it."""

    def __init__(self):
        super().__init__()
        self.log, self.once = [], None

    def get(self, route, default=None):
        what = super().get(route, super().get("*", default))
        if route == "GET /goal" and self.once:
            what, self.once = self.once, None
        self.log.append((now(), route, what))
        return what


class Stack(show.Stack):
    def __init__(self, drive, repo):
        super().__init__("direct" if drive == "direct" else "ros", repo)
        self.bridge.faults, self.done, self.nav2_posts = Faults(), threading.Event(), 0
        self.nav2_side = -1                     # it pivots left for a goal; right for the one after the STOP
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
                side = 0 if self.bridge.goal is None else self.nav2_side
                left, right = side * NAV2, -side * NAV2
            try:
                got = c.post("/wheels", json={"left_rad_s": left, "right_rad_s": right}).json()
                self.nav2_posts += any((got.get("applied") or {}).values())
            except (httpx.HTTPError, ValueError):
                pass

    def close(self):
        if hasattr(self, "done"):
            self.done.set()
        super().close()

    def rested(self):
        """The bridge made well: is nav2 let go and are the wheels at rest within WELL_S?"""
        self.bridge.faults.clear()
        self.bridge.faults.once = None
        self.bridge.over.set()
        self.bridge.over = threading.Event()
        end = now() + WELL_S
        while now() < end:
            h = self.http.get(self.url + "/health").json()
            log = self.setpoints()
            still = not log or (not log[-1]["left"] and not log[-1]["right"] and now() - log[-1]["t"] > 1.2)
            if still and not h["nav2_hold"]["held"] and self.bridge.goal is None:
                return True
            time.sleep(0.05)
        return False


class Hands:
    """One person's thumb: on the page, or as posts."""

    def __init__(self, stack, page):
        self.stack, self.page, self.threads, self.sent = stack, page, [], 0

    def open(self):
        self.page.add_init_script("localStorage.setItem('vp_server_url', %s);"
                                  "localStorage.setItem('vp_active_tab', 'drive');"
                                  "localStorage.setItem('vp_debug_readouts', '1');"      # the D-pad, not the joystick
                                  "localStorage.setItem('vp_drive_controls', 'buttons');" % json.dumps(self.stack.url))
        self.page.goto(self.stack.url, wait_until="load")
        self.page.wait_for_function("() => { const b = document.getElementById('btn-left');"
                                    " return b && !b.disabled && b.getClientRects().length; }", timeout=20000)
        self.page.locator("#btn-left").scroll_into_view_if_needed()

    def _post(self, path, body, **head):
        def go():
            try:
                self.stack.http.post(self.stack.url + path, json=body, headers={**ME, **head})
            except httpx.HTTPError:
                pass                            # the server's own row says what became of it
        self.threads.append(threading.Thread(target=go, daemon=True))
        self.threads[-1].start()

    def wait(self, until):
        left = until - now()
        if left > 0:
            self.page.wait_for_timeout(left * 1000) if self.page else time.sleep(left)

    def hold(self, side):
        """A held press: its posts, then the zero of letting go."""
        for _ in range(HELD_POSTS):
            self._post("/wheels", {"left_rad_s": side * 2.0, "right_rad_s": side * -2.0})
            self.sent += 1
            self.wait(now() + HELD_GAP_S)
        self._post("/wheels", {"left_rad_s": 0.0, "right_rad_s": 0.0})
        self.sent += 1

    def tap(self, what, wheels=False):
        t = now()
        self.sent += 1
        if self.page:
            box = self.page.locator({"LEFT": "#btn-left", "RIGHT": "#btn-right", "STOP": "#btn-stop"}[what]).bounding_box()
            self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            t = now()
            self.page.mouse.down()
            self.page.wait_for_timeout(TAP_DOWN_S * 1000)
            self.page.mouse.up()
        elif what == "STOP":
            self._post("/stop", {}, **{"x-stop-tap": uuid.uuid4().hex})
        elif what == "GOAL":
            self.stack.nav2_side = 1
            self._post("/world/goal", {"x_m": 2.0, "y_m": 1.0})
        elif wheels:
            self._post("/wheels", {"left_rad_s": -2.0, "right_rad_s": 2.0})
        else:
            self._post("/action", show.LEFT if what == "LEFT" else RIGHT)
        return t


def one(stack, page, cell):
    c, n, begun = CELLS[cell], len(stack.rows), False
    try:
        if not stack.rested():
            raise RuntimeError("the robot was not at rest before the run")
        hands, stack.nav2_side = Hands(stack, page), -1
        if c.get("nav2"):
            got = stack.http.post(stack.url + "/world/goal", json={"x_m": 1.0, "y_m": 1.0}).json()
            assert got.get("accepted") or got.get("state"), f"no goal: {got}"
            time.sleep(1.0)
        log0 = stack.setpoints()
        seq = log0[-1]["seq"] if log0 else 0
        n, asked, posts = len(stack.rows), len(stack.bridge.faults.log), stack.nav2_posts
        truth, over = [], threading.Event()

        def poll():                             # the simulated body's true heading, 20 Hz
            h = httpx.Client(timeout=5)
            while not over.is_set():
                truth.append((now(), h.get(stack.body + "/truth").json()["heading_deg"]))
                over.wait(0.05)
        poller = threading.Thread(target=poll, daemon=True)
        poller.start()
        t0 = now() + 0.05
        if c.get("bridge"):
            stack.bridge.faults.update({"hang": {"*": "hang"}, "slow": {"GET /goal": SLOW_S}, "slow1": {}}[c["bridge"]])
            stack.bridge.faults.once = SLOW_S if c["bridge"] == "slow1" else None
        begun = c["stop"] is None
        for i, at in enumerate(c["at"]):
            hands.wait(t0 + at)
            if begun and c.get("wheels"):
                hands.hold(-1)
            else:
                hands.tap("LEFT", wheels=c.get("wheels") and i == len(c["at"]) - 1)
        stop_tap = None
        if c["stop"] is not None:
            hands.wait(t0 + c["stop"])
            begun = True
            stop_tap = hands.tap("STOP")
            hands.wait(stop_tap + c.get("again", 0.4))
            if c.get("wheels"):
                hands.hold(1)
            else:
                hands.tap("GOAL" if c.get("goal") else "RIGHT")

        def mine():
            return [r for r in stack.rows[n:] if r["p"].rsplit("/", 1)[-1] in ("action", "stop", "wheels", "goal")
                    and r["driver"] == "twin-dpad"]
        goal_lived = None
        if c.get("goal"):
            hands.wait(now() + GOAL_S)
            goal_lived = stack.bridge.goal is not None
            stack.http.delete(stack.url + "/world/goal", headers=ME)
        end = now() + 30
        while (len(mine()) < hands.sent or any(r["end"] is None and "raised" not in r for r in mine())) and now() < end:
            hands.wait(now() + 0.05)
        hands.wait(now() + 1.3)                 # an accepted wheel command ends at the watchdog's 1 s
        over.set()
        poller.join(5)
        row = facts(mine(), stack.setpoints(seq), stack.bridge.faults.log[asked:], t0, stop_tap, truth)
        return {"cell": cell, **row, "nav2_drove": stack.nav2_posts - posts,
                "goal_lived": goal_lived, "rested": stack.rested()}
    except Exception as e:  # noqa: BLE001 -- before the STOP's tap (no STOP: the first tap) it is void, after it counted
        begun = begun or any(ill(r) for r in stack.rows[n:])
        return {"cell": cell, "broke" if begun else "void": f"{type(e).__name__}: {e}"[:400]}


def ill(row):
    return "raised" in row or (row["status"] or 0) >= 500


def spans(log, side):
    """[from, to, rad/s] while the board's setpoints turned the body LEFT (`side` -1) or RIGHT (1)."""
    out = []
    for a, b in zip(log, [*log[1:], None]):
        if (a["left"] > 0) - (a["left"] < 0) == side and (a["right"] > 0) - (a["right"] < 0) == -side:
            out.append([a["t"], b["t"] if b else None, round(abs(a["left"]), 2)])
    return out


def merged(parts):
    """Spans that follow each other within 5 ms are one motion (under `drive: ros` each twist is a span)."""
    out = []
    for a, b in parts:
        if out and out[-1][1] is not None and a - out[-1][1] < 5:
            out[-1][1] = b
        else:
            out.append([a, b])
    return out


def turned(truth, since):
    """Degrees truly turned (left, right) after `since`."""
    left = right = 0.0
    for (_, a), (t, b) in zip(truth, truth[1:]):
        d = (b - a + 180) % 360 - 180
        if t > since:
            left, right = left + max(-d, 0.0), right + max(d, 0.0)
    return [round(left, 1), round(right, 1)]


def parsed(text):
    try:
        got = json.loads(text or "{}")
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


def named(path, body):
    """LEFT and WHEELS are what is older than the STOP; RIGHT and GOAL the press after it; ZERO its end."""
    if path.endswith("/goal"):
        return "GOAL"
    if path.endswith("/action"):
        return body.get("action")
    left = body.get("left_rad_s") or 0.0
    return "WHEELS" if left < 0 else "RIGHT" if left > 0 else "ZERO"


def facts(reqs, log, asked, t0, stop_tap, truth):
    """Every time in a row is ms from the moment the server had the STOP (no STOP: from the first tap)."""
    stop = next((r for r in reqs if r["p"].endswith("/stop")), None)
    zero = stop["t"] if stop else t0

    def ms(t):
        return None if t is None else round(1000 * (t - zero), 1)
    cmds = []
    for r in sorted((r for r in reqs if not r["p"].endswith("/stop")), key=lambda r: r["t"]):
        ans = parsed(r["answer"])
        got = ans.get("result") if isinstance(ans.get("result"), dict) else {}
        cmds.append({"what": named(r["p"], parsed(r["body"])), "on": r["p"].rsplit("/", 1)[-1], "t": ms(r["t"]),
                     "end": ms(r["end"]), "executed": ans.get("executed", ans.get("accepted")),
                     "reason": ans.get("reason"), "via": got.get("via"),
                     "superseded": got.get("superseded")})
    return {"tap_ms": ms(stop_tap), "stop_seen": stop is not None, "stop_end": ms(stop["end"]) if stop else None,
            "cmds": cmds, "ill": [f"{r['p']} {r.get('raised') or r['status']}" for r in reqs if ill(r)],
            "left": merged([[ms(a), ms(b)] for a, b, _ in spans(log, -1)]),
            "right": merged([[ms(a), ms(b)] for a, b, _ in spans(log, 1)]),
            "turned_after": turned(truth, (stop["end"] or stop["t"]) if stop else t0),
            "asked": collections.Counter(f"{r} {w or 'ok'}" for t, r, w in asked if t >= t0),
            "goal_reads": [[ms(t), w or "ok"] for t, r, w in asked if r == "GET /goal" and t >= t0]}


# ---------- the count and its bars (the section's "The bars") ----------
QUEUE = ("page8", "page8-fallback", "queue2", "queue2-fallback", "wheels-queue")    # a command waits behind a turn
HANG1 = ("page1-hang", "page1-ros-hang", "page1-ros-slow", "wheels-hang", "goal-after")        # one waits on the bridge
HANG8 = ("page8-hang", "page8-ros-hang")
FAULT = (*QUEUE, *HANG1, *HANG8)
SHOWS = tuple(c for c in FAULT if c != "wheels-hang")
CONTROL = ("page1", "page1-ros", "page8-ros")
GO = ("go1", "go8", "go1-ros", "go8-ros", "go-wheels")
RUNS = {**{("branch", c): 20 for c in FAULT}, **{("dev", c): 10 for c in FAULT},
        **{("branch", c): 10 for c in (*CONTROL, *GO)}, **{("dev", c): 5 for c in (*CONTROL, *GO)}}
TRIES, VOIDS = 3, 3             # attempts at one run; void attempts one cell of one arm may have
LATE_MS, LATE_DEG = 100.0, 8.0  # after the STOP's answer: the most an older command may still move
TAP_LATE_MS = 250.0             # the same from the STOP's tap, where the browser holds nothing back
SHOWN_MS, SHOWN = 200.0, 8      # on dev: moved this long after the STOP, in this many of 10
HELD_MS = {"hang": 1500.0, "slow": 600.0, "slow1": 600.0}       # the bridge held the first command at least this long
RIGHT_DEG, RIGHT_LATE_MS, GO_LATE_MS, GO_ROS_DEG = 12.0, 200.0, 50.0, 15.0
# the next press moves within its own bridge wait and 0.5 s; a goal 0.1 s after a STOP also waits out the
# server's STOP_HOLD_S (0.6 s)
RIGHT_MAX_MS = {None: 500.0, "slow1": 1000.0, "slow": 1300.0, "hang": 2500.0}
HELD_DEG = 30.0                 # the least a held press or a goal after the STOP turns
BLOCK = 5


def older(r):
    return [x for x in r["cmds"] if x["what"] in ("LEFT", "WHEELS")]


def newer(r):
    return [x for x in r["cmds"] if x["what"] in ("RIGHT", "GOAL")]


def why_void(r):
    """Only from what was true before the STOP reached the server, and never a run the server failed in."""
    c = CELLS[r["cell"]]
    if "void" in r:
        return r["void"]
    if "broke" in r or r["ill"] or (c["stop"] is not None and not r["stop_seen"]):
        return None
    if c["stop"] is None:
        want = HELD_POSTS if c.get("wheels") else len(c["at"])
        return None if len(older(r)) == want else "a tap never reached the server"
    if len([x for x in older(r) if x["t"] < 0]) != len(c["at"]):
        return "a tap never reached the server before the STOP"
    waiting = [x for x in older(r) if x["end"] is None or x["end"] > 0]
    if r["cell"] in QUEUE and (len(waiting) < 2 or not any(a <= 0 and (b is None or b >= 0) for a, b in r["left"])):
        return "no command waited behind a running one at the STOP"
    if r["cell"] in (*HANG1, *HANG8) and not waiting:
        return "no command waited on the bridge at the STOP"
    return None


def late(r):
    """ms after the STOP's answer that an older command (LEFT) still moved the robot. Under `drive: ros` a
    LEFT that starts after the RIGHT verb did is that verb's own correction; bar 4's degrees bound it."""
    corrects = CELLS[r["cell"]]["drive"] == "ros" and not CELLS[r["cell"]].get("goal")
    old = [b for a, b in r["left"] if not (corrects and r["right"]) or a < r["right"][0][0]]
    if r["stop_end"] is None or any(b is None for _, b in r["left"]):
        return math.inf
    return max([b - r["stop_end"] for b in old] + [0.0])


def right_wait(r):
    t = newer(r)[0]["t"] if newer(r) else math.inf
    return min((a - t for a, _ in r["right"] if a >= t), default=math.inf)


def judge(rows):
    """({bar: [what missed]}, {finding: value}). An empty list is a pass."""
    miss, found = {n: [] for n in range(1, 9)}, {}
    voided = [f"{r['arm']} {r['cell']} {r['run']}: {r['voided']}" for r in rows if r["voided"]]
    by = {k: [r for r in rows if (r["arm"], r["cell"]) == k and not r["voided"]] for k in RUNS}
    for k, n in RUNS.items():                                   # 1: every run is there
        ids = sorted(r["run"] for r in by[k])
        bad = sum(1 for r in rows if (r["arm"], r["cell"]) == k and r["voided"])
        if ids != list(range(n)) or bad > VOIDS:
            miss[1].append(f"{k}: {len(ids)} of {n} runs, {bad} void")
    for arm in ("dev", "branch"):
        shas = {r["sha"] for r in rows if r["arm"] == arm}
        if len(shas) != 1:
            miss[1].append(f"{arm} ran {shas}")

    def name(r):
        return f"{r['arm']} {r['cell']} {r['run']}"
    for r in (r for v in by.values() for r in v):               # 8: the server answers all, and is well after
        open_ = [] if "broke" in r else [x["what"] for x in r["cmds"] if x["end"] is None]
        if not open_ and "broke" not in r and r["stop_seen"] and r["stop_end"] is None:
            open_ = ["STOP"]
        if "broke" in r or r["ill"] or open_ or not r["rested"]:
            why = r.get("broke") or r["ill"] or (open_ and f"{open_} unanswered") or "never at rest"
            miss[8].append(f"{name(r)}: {why}")
    by = {k: [r for r in v if "broke" not in r] for k, v in by.items()}
    valid = [r for v in by.values() for r in v]
    for r in valid:                                             # 2: the fault that was meant is the one that ran
        c = CELLS[r["cell"]]
        kinds = {k.rsplit(" ", 1)[1] for k in r["asked"] if c.get("bridge") != "slow" or k.startswith("GET /goal")}
        meant = {"hang": {"hang"}, "slow": {str(SLOW_S)}, "slow1": {str(SLOW_S), "ok"}}.get(c.get("bridge"))
        first = older(r)[0] if older(r) else {"t": 0.0, "end": 0.0}
        if c.get("bridge"):
            reads = [w for t, w in r["goal_reads"] if t <= 0]
            if (kinds != meant or not reads or reads[0] == "ok"
                    or (first["end"] or math.inf) - first["t"] < HELD_MS[c["bridge"]]):
                miss[2].append(f"{name(r)}: bridge {kinds}, {len(reads)} goal reads before the STOP, first held "
                               f"{first['end'] and first['end'] - first['t']} ms")
        elif kinds - {"ok"}:
            miss[2].append(f"{name(r)}: bridge {kinds}")
        # and a move went the way the cell is for (a ROS that hangs whole falls back, so it is not asked)
        via = {"direct": None, "ros": "ros", "fallback": "direct-fallback"}[c["drive"]]
        if c.get("bridge") != "hang" and any(x["executed"] and x["on"] == "action" and x["via"] != via for x in r["cmds"]):
            miss[2].append(f"{name(r)}: carried out via {[x['via'] for x in r['cmds']]}")
    for c in SHOWS:                                             # 3: dev shows the fault
        n = sum(late(r) > SHOWN_MS for r in by["dev", c])
        if n < SHOWN:
            miss[3].append(f"{c}: moved after the STOP in {n} of {len(by['dev', c])}")
    stops = [r for r in valid if CELLS[r["cell"]]["stop"] is not None]
    for r in stops:                                             # 4: no older command moves it after the STOP
        if r["arm"] == "dev" and r["cell"] in FAULT:
            continue
        from_tap = late(r) + (r["stop_end"] or 0.0) - r["tap_ms"] if r["cell"] in (*HANG1, "page1", "page1-ros") else 0.0
        if late(r) > LATE_MS or r["turned_after"][0] > LATE_DEG or from_tap > TAP_LATE_MS:
            miss[4].append(f"{name(r)}: {late(r):.0f} ms, {r['turned_after'][0]} deg, {from_tap:.0f} ms from the tap")
    for r in valid:                                             # 5: what a dropped one is told, and only those
        if r["arm"] != "branch":
            continue
        told = [x for x in r["cmds"] if x["reason"] == "stopped"]
        wrong = [x for x in told if x["what"] not in ("LEFT", "WHEELS") or x["t"] >= 0 or CELLS[r["cell"]]["stop"] is None]
        ran = [x for x in older(r) if x["end"] is None or (x["end"] > 0 and x["executed"] and not x["superseded"])]
        if wrong or (r["cell"] in FAULT and (not told or len(ran) > (r["cell"] not in HANG1))):
            miss[5].append(f"{name(r)}: {len(told)} told stopped, {len(wrong)} of them wrongly, {len(ran)} say they ran")
    for r in stops:                                             # 6: the press after the STOP drives
        c, x, deg = CELLS[r["cell"]], newer(r), r["turned_after"][1]
        far = deg >= HELD_DEG and r.get("goal_lived") is not False if c.get("wheels") or c.get("goal") else abs(deg - 90) <= RIGHT_DEG
        if r["arm"] == "branch" and not (x and x[0]["executed"] and far and right_wait(r) <= RIGHT_MAX_MS[c.get("bridge")]):
            miss[6].append(f"{name(r)}: turned {deg} deg right after {right_wait(r)} ms, {x and x[0]['reason']}")
    for c in (*FAULT, *CONTROL):
        a, b = ([right_wait(r) for r in by[arm, c]] for arm in ("branch", "dev"))
        if not a or not b or statistics.median(a) > statistics.median(b) + RIGHT_LATE_MS:
            miss[6].append(f"{c}: the next press waited {a and statistics.median(a)} ms, dev {b and statistics.median(b)}")
    for c in GO:                                                # 7: with no STOP nothing changes
        n, direct = len(CELLS[c]["at"]), c in ("go1", "go8")
        for r in by["branch", c]:
            if not all(x["executed"] for x in r["cmds"]) or (direct and abs(r["turned_after"][0] - 90 * n) > 5 * n):
                miss[7].append(f"{name(r)}: turned {r['turned_after'][0]} deg, answers {[x['reason'] for x in r['cmds']]}")

        def med(arm, f):
            return statistics.median([f(r) for r in by[arm, c]] or [math.inf])
        for what, f, most in (("deg turned", lambda r: r["turned_after"][0], GO_ROS_DEG),
                              ("ms to the first motion", lambda r: (r["left"] or [[math.inf]])[0][0] - r["cmds"][0]["t"],
                               GO_LATE_MS)):
            a, b = med("branch", f), med("dev", f)
            if not abs(a - b) <= most:
                miss[7].append(f"{c}: {what}, medians {a:.0f} and dev {b:.0f}")
    found["voided attempts"] = voided
    for k, v in by.items():
        if v and CELLS[k[1]]["stop"] is not None:
            f = {"moved after the STOP": f"{sum(late(r) > LATE_MS for r in v)} of {len(v)}",
                 "ms after its answer": [late(r) for r in v], "deg": [r["turned_after"][0] for r in v],
                 "ms from its tap": [late(r) + (r["stop_end"] or 0) - r["tap_ms"] for r in v],
                 "STOP's tap to the server, ms": [-r["tap_ms"] for r in v],
                 "the next press's wait, ms": [right_wait(r) for r in v]}
            found[" ".join(k)] = {a: b if isinstance(b, str) else [round(statistics.median(b), 1), round(max(b), 1)
                                  if max(b) < math.inf else math.inf] for a, b in f.items()}
    return miss, found


def report(rows):
    miss, found = judge(rows)
    for k, v in found.items():
        print(f"{k}: {v}")
    for n, m in miss.items():
        print(f"bar {n}: {'PASS' if not m else f'MISS ({len(m)}) ' + '; '.join(m[:5])}")
    return any(miss.values())


def block(cell, repo, ids, tried):
    """The runs `ids` of one cell on one stack: a row for each attempt."""
    from playwright import sync_api
    stack, c = None, CELLS[cell]
    try:
        with sync_api.sync_playwright() as p:
            stack = Stack(c["drive"], repo)
            page = None
            if c.get("page"):
                page = p.chromium.launch().new_context(viewport={"width": 390, "height": 844}).new_page()
                Hands(stack, page).open()
            time.sleep(1.0)
            for i in ids:
                while tried[i] < TRIES:
                    r = one(stack, page, cell)
                    r = {**r, "run": i, "attempt": tried[i], "voided": why_void(r)}
                    tried[i] += 1
                    yield r
                    if not r.get("rested"):     # broke, or not at rest: the next run gets a stack of its own
                        return
                    if r["voided"] is None:
                        break
    except Exception as e:  # noqa: BLE001 -- the stack itself: the first run not yet made carries it
        i = next((i for i in ids if tried[i] < TRIES), None)
        if i is not None:
            tried[i] += 1
            why = f"{type(e).__name__}: {e}"[:400]
            yield {"cell": cell, "void": why, "voided": why, "run": i, "attempt": tried[i] - 1}
    finally:
        if stack is not None:
            stack.close()


def sha(repo):
    def git(*a):
        return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, check=True).stdout.strip()
    parts = ("robot", "control", "brain", "sim", "world", "config", "web-twin", "web-shared", "bodies")
    return git("log", "-1", "--format=%H", "--", *parts) + ("+edits" if git("status", "--porcelain", "--", *parts) else "")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["trial", "run", "judge"])
    ap.add_argument("rows")
    ap.add_argument("--only", default=",".join(CELLS))
    ap.add_argument("--runs", type=int, default=1, help="of a trial")
    ap.add_argument("--lanes", type=int, default=3)
    ap.add_argument("--dev", type=Path, help="the dev arm: a checkout of dev")
    a = ap.parse_args()
    if a.what == "judge":
        sys.exit(report([json.loads(x) for x in Path(a.rows).read_text().splitlines()]))
    out = Path(a.rows)
    have = [json.loads(x) for x in out.read_text().splitlines()] if out.exists() else []
    repos = {"dev": a.dev, "branch": REPO} if a.what == "run" else {"dev": a.dev or REPO}
    if a.what == "run" and not a.dev:
        ap.error("run needs --dev")
    shas, lock, todo = {k: sha(v) for k, v in repos.items()}, threading.Lock(), []
    for (arm, cell), n in RUNS.items():
        if a.what == "trial":
            n = a.runs if arm == "dev" and cell in a.only.split(",") else 0
        todo += [(at, arm, cell, range(at, min(at + BLOCK, n))) for at in range(0, n, BLOCK)]

    def lane(job):
        _, arm, cell, ids = job
        mine = [r for r in have if (r["arm"], r["cell"]) == (arm, cell)] if a.what == "run" else []
        tried = {i: TRIES if any(r["run"] == i and not r["voided"] for r in mine) else
                 sum(r["run"] == i for r in mine) for i in ids}
        while any(n < TRIES for n in tried.values()):
            done = set()
            for r in block(cell, repos[arm], [i for i in ids if tried[i] < TRIES], tried):
                row = {**r, "arm": arm, "sha": shas[arm], "counted": a.what == "run"}
                with lock, open(out, "a") as f:
                    f.write(json.dumps(row) + "\n")
                print(arm, cell, r["run"], r["voided"] and "void: " + r["voided"] or "ok", flush=True)
                if r["voided"] is None:
                    done.add(r["run"])
            tried.update(dict.fromkeys(done, TRIES))
    todo.sort(key=lambda j: j[0])                   # the arms and cells take turns
    with concurrent.futures.ThreadPoolExecutor(a.lanes) as x:
        for f in [x.submit(lane, j) for j in todo]:
            f.result()
