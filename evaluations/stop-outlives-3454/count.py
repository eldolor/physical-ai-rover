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
SLOW_S = 0.8                    # inside the watchdog's 1 s
NAV2 = 1.0                      # the stub nav2's own pivot, wheel rad/s: slower than any press
TAP_DOWN_S = 0.08               # shorter than the page's HOLD_START_MS (300 ms), so a tap

# drive: `direct`, `ros` (the actuator posts) or `fallback` (`drive: ros`, the actuator silent).
# bridge: `ok`, or from the first tap on `hang` (every route) or `slow` (`GET /goal` alone, SLOW_S late). at: seconds of each LEFT; stop: of the STOP (None: no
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
    # the goal read alone is slow, so the late verb still has ROS to run through. Not a hang of 2 s: the
    # watchdog then cuts about one verb in four on dev (the section's "Found beside it")
    "page1-ros-slow": dict(drive="ros", page=True, bridge="slow", at=(0.0,), stop=0.4, again=5.0),
    "page8-ros-hang": dict(drive="ros", page=True, bridge="hang", nav2=True, at=[0.25 * i for i in range(8)],
                           stop=2.0, again=6.0),
    # the order at the server
    "queue2": dict(drive="direct", at=(0.0, 0.25), stop=0.6),
    "queue2-fallback": dict(drive="fallback", at=(0.0, 0.25), stop=0.6),
    "wheels-queue": dict(drive="direct", wheels=True, at=(0.0, 0.25), stop=0.6),
    # no STOP: every tap is carried out
    "go1": dict(drive="direct", page=True, at=(0.0,), stop=None),
    "go8": dict(drive="direct", page=True, at=[0.25 * i for i in range(8)], stop=None),
    "go1-ros": dict(drive="ros", page=True, at=(0.0,), stop=None),
    "go8-ros": dict(drive="ros", page=True, at=[0.25 * i for i in range(8)], stop=None),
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
                                  "localStorage.setItem('vp_active_tab', 'drive');"
                                  "localStorage.setItem('vp_debug_readouts', '1');"      # the D-pad, not the joystick
                                  "localStorage.setItem('vp_drive_controls', 'buttons');" % json.dumps(self.stack.url))
        self.page.goto(self.stack.url, wait_until="load")
        self.page.wait_for_function("() => { const b = document.getElementById('btn-left');"
                                    " return b && !b.disabled && b.getClientRects().length; }", timeout=20000)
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
        truth, over = [], threading.Event()

        def poll():                             # the simulated body's true heading, 20 Hz
            c = httpx.Client(timeout=5)
            while not over.is_set():
                truth.append((now(), c.get(stack.body + "/truth").json()["heading_deg"]))
                over.wait(0.05)
        poller = threading.Thread(target=poll, daemon=True)
        poller.start()
        t0 = now() + 0.05
        if c.get("bridge"):
            stack.bridge.faults.update({"*": "hang"} if c["bridge"] == "hang" else {"GET /goal": SLOW_S})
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
        over.set()
        poller.join(5)
        return {"cell": cell, **facts(c, mine(), stack.setpoints(seq), stack.bridge.faults.log[asked:], t0,
                                      stop_tap, truth), "nav2_drove": stack.nav2_posts - posts}
    except Exception as e:  # noqa: BLE001 -- a void row says why
        return {"cell": cell, "void": f"{type(e).__name__}: {e}"[:400]}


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


def facts(c, reqs, log, asked, t0, stop_tap, truth):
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
            "left": merged([[ms(a), ms(b)] for a, b, _ in spans(log, -1)]),
            "right": merged([[ms(a), ms(b)] for a, b, _ in spans(log, 1)]),
            "turned_after": turned(truth, stop["end"] if stop else t0),
            "asked": collections.Counter(f"{r} {w or 'ok'}" for t, r, w in asked if t >= t0),
            "goal_reads": [[ms(t), w or "ok"] for t, r, w in asked if r == "GET /goal" and t >= t0]}


# ---------- the count and its bars (the section's "The bars") ----------
QUEUE = ("page8", "page8-fallback", "queue2", "queue2-fallback", "wheels-queue")    # a command waits behind a turn
HANG1, HANG8 = ("page1-hang", "page1-ros-hang", "page1-ros-slow"), ("page8-hang", "page8-ros-hang")   # it waits on the bridge
FAULT = (*QUEUE, *HANG1, *HANG8)
CONTROL = ("page1", "page1-ros", "page8-ros")
GO = ("go1", "go8", "go1-ros", "go8-ros")
RUNS = {**{("branch", c): 20 for c in FAULT}, **{("dev", c): 10 for c in FAULT},
        **{("branch", c): 10 for c in (*CONTROL, *GO)}, **{("dev", c): 5 for c in (*CONTROL, *GO)}}
TRIES, VOIDS = 3, 3             # attempts at one run; void attempts one cell of one arm may have
LATE_MS, LATE_DEG = 100.0, 8.0  # after the STOP's answer: the most an older command may still move
TAP_LATE_MS = 250.0             # the same from the STOP's tap, where the browser holds nothing back
SHOWN_MS, SHOWN = 200.0, 8      # on dev: moved this long after the STOP, in this many of 10
HELD_MS = {"hang": 1500.0, "slow": 600.0}       # the bridge held the first command at least this long
RIGHT_DEG, RIGHT_LATE_MS, GO_LATE_MS, GO_ROS_DEG = 12.0, 200.0, 50.0, 15.0
BLOCK = 5


def older(r):
    return [x for x in r["cmds"] if x["what"] != "RIGHT"]


def why_void(r):
    """Only from what was true before the STOP reached the server, which the fix cannot change."""
    c = CELLS[r["cell"]]
    if "void" in r:
        return r["void"]
    if c["stop"] is None:
        return None if len(older(r)) == len(c["at"]) else "a tap never reached the server"
    if r["stop_end"] is None and not any(x["t"] < 0 for x in older(r)):
        return "the STOP never reached the server"
    if len([x for x in older(r) if x["t"] < 0]) != len(c["at"]):
        return "a tap never reached the server before the STOP"
    waiting = [x for x in older(r) if x["end"] is None or x["end"] > 0]
    if r["cell"] in QUEUE and (len(waiting) < 2 or not any(a <= 0 and (b is None or b >= 0) for a, b in r["left"])):
        return "no command waited behind a running one at the STOP"
    if r["cell"] in (*HANG1, *HANG8) and not waiting:
        return "no command waited on the bridge at the STOP"
    return None


def late(r):
    """ms after the STOP's answer that an older command (LEFT) still moved the robot. A LEFT that starts
    after the RIGHT did is that press's own correction under `drive: ros`; bar 4's degrees bound it."""
    old = [b for a, b in r["left"] if not r["right"] or a < r["right"][0][0]]
    if r["stop_end"] is None or any(b is None for _, b in r["left"]):
        return math.inf
    return max([b - r["stop_end"] for b in old] + [0.0])


def right_wait(r):
    x = next((x for x in r["cmds"] if x["what"] == "RIGHT"), None)
    return r["right"][0][0] - x["t"] if x and r["right"] else math.inf


def judge(rows):
    """({bar: [what missed]}, {finding: value}). An empty list is a pass."""
    miss, found = {n: [] for n in range(1, 8)}, {}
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
    valid = [r for v in by.values() for r in v]

    def name(r):
        return f"{r['arm']} {r['cell']} {r['run']}"
    for r in valid:                                             # 2: the fault that was meant is the one that ran
        c = CELLS[r["cell"]]
        kinds = {k.rsplit(" ", 1)[1] for k in r["asked"] if c.get("bridge") != "slow" or k.startswith("GET /goal")}
        first = older(r)[0]
        if c.get("bridge"):
            reads = [t for t, w in r["goal_reads"] if t <= 0]
            if (kinds != {"hang" if c["bridge"] == "hang" else str(SLOW_S)} or not reads
                    or (first["end"] or math.inf) - first["t"] < HELD_MS[c["bridge"]]):
                miss[2].append(f"{name(r)}: bridge {kinds}, {len(reads)} goal reads before the STOP, first held "
                               f"{first['end'] and first['end'] - first['t']} ms")
        elif kinds - {"ok"}:
            miss[2].append(f"{name(r)}: bridge {kinds}")
        # and a move went the way the cell is for (a ROS that hangs whole falls back, so it is not asked)
        via = {"direct": None, "ros": "ros", "fallback": "direct-fallback"}[c["drive"]]
        if c.get("bridge") != "hang" and any(x["executed"] and x["what"] != "WHEELS" and x["via"] != via for x in r["cmds"]):
            miss[2].append(f"{name(r)}: carried out via {[x['via'] for x in r['cmds']]}")
    for c in FAULT:                                             # 3: dev shows the fault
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
        wrong = [x for x in told if x["what"] == "RIGHT" or x["t"] >= 0 or CELLS[r["cell"]]["stop"] is None]
        ran = [x for x in older(r) if x["end"] is None or (x["end"] > 0 and x["executed"] and not x["superseded"])]
        if wrong or (r["cell"] in FAULT and (not told or len(ran) > (r["cell"] not in HANG1))):
            miss[5].append(f"{name(r)}: {len(told)} told stopped, {len(wrong)} of them wrongly, {len(ran)} say they ran")
    for r in stops:                                             # 6: the press after the STOP drives
        x = [x for x in r["cmds"] if x["what"] == "RIGHT"]
        if r["arm"] == "branch" and not (x and x[0]["executed"] and abs(r["turned_after"][1] - 90) <= RIGHT_DEG):
            miss[6].append(f"{name(r)}: turned {r['turned_after'][1]} deg right, {x and x[0]['reason']}")
    for c in (*FAULT, *CONTROL):
        a, b = ([right_wait(r) for r in by[arm, c]] for arm in ("branch", "dev"))
        if not a or not b or statistics.median(a) > statistics.median(b) + RIGHT_LATE_MS:
            miss[6].append(f"{c}: the next press waited {a and statistics.median(a)} ms, dev {b and statistics.median(b)}")
    for c in GO:                                                # 7: with no STOP nothing changes
        n, direct = len(CELLS[c]["at"]), CELLS[c]["drive"] == "direct"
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
