# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.453's harness (docs/plans/ros-alignment/3.453-used-up-thread-pool.md).

    python evaluations/thread-pool-3453/pool.py trial ROWS.jsonl --only hang,drip [--press 20] [--lanes 1]
    python evaluations/thread-pool-3453/pool.py run ROWS.jsonl        # the count, about 35 minutes
    python evaluations/thread-pool-3453/pool.py judge ROWS.jsonl

One run: the real robot server (`watched.py`), the real brain server with an `explore` search, the
real page in Chromium, each a process of its own, over a stub ROS bridge that misbehaves from `t0`
on. A thread here plays nav2's plugin (one `/wheels` post at a time, 20 Hz) and one plays the
bridge's scan poll (10 Hz). At `press` seconds a real tap lands on the page's STOP bar.
"""
import argparse
import collections
import concurrent.futures
import importlib.util
import json
import math
import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))
_spec = importlib.util.spec_from_file_location("fault_3452", REPO / "evaluations/goal-lease-3452/fault.py")
fault = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fault)
from sim.maps import build_world  # noqa: E402
from sim.mock_world import MockWorld  # noqa: E402

READS = ("GET /slam/pose", "GET /slam/map", "GET /goal")
ALL = (*READS, "POST /goal", "DELETE /goal", "POST /nav/keepout", "POST /nav/zones", "POST /cmd_vel", "GET /health")
WHEEL_R_M, HALF_TRACK_M, TWIST_S = 0.04, 0.09, 0.25
HOUSE, SEEN_M = "scaled_house", 2.5
now = time.monotonic
FULL_S = 1.0        # the pool is full once every thread has been in use this long
# A cell that ends in `@ros` is the same under `drive: ros`.
# cell: (the bridge's faults from t0 on, waiting requests added on purpose, D-pad taps before the
# STOP, seconds from the last of them to the STOP)
TAP_EVERY_S, TAP_DOWN_S = 0.25, 0.08        # a tap is shorter than the page's HOLD_START_MS (300 ms)
CELLS = {
    "healthy": ({}, 0),
    "hang": (dict.fromkeys(ALL, "hang"), 0),
    "hang-place": (dict.fromkeys(("GET /slam/pose", "GET /slam/map"), "hang"), 0),
    "hang-goal": (dict.fromkeys(("GET /goal", "POST /goal", "DELETE /goal"), "hang"), 0),
    "slow": (dict.fromkeys(ALL, 1.8), 0),
    "refuse": ("refuse", 0),
    "drip": (dict.fromkeys(ALL, "drip"), 0),
    "healthy-taps": ({}, 0, 8, TAP_EVERY_S),
    "hang-taps": (dict.fromkeys(ALL, "hang"), 0, 8, TAP_EVERY_S),
    "hang-tap1": (dict.fromkeys(ALL, "hang"), 0, 1, 1.0),
    **{f"fill-{n}": (dict.fromkeys(ALL, "hang"), n) for n in (30, 34, 38, 60, 240)},
}


class Bridge(fault.Bridge):
    """3.452's stub, with a map, a pose that follows the body, and a refusal to connect."""

    def __init__(self):
        super().__init__()
        self.twist = (0.0, 0.0, 0.0)        # a person's, under `drive: ros`: linear, angular, when
        self.body = None                    # the newest truth of the watched server
        w = build_world(HOUSE)
        full = MockWorld(w).get_map()
        self.start = (w.x * full["resolution_m"], w.y * full["resolution_m"])
        res, k = full["resolution_m"], 3
        cols, rows, data = full["width"] * k, full["height"] * k, []
        for j in range(rows):               # ROS's rows run north, ours south
            for i in range(cols):
                x, y = (i + 0.5) * res / k, (rows - j - 0.5) * res / k
                cell = full["cells"][int(y / res) * full["width"] + int(x / res)]
                near = math.hypot(x - self.start[0], y - self.start[1]) < SEEN_M
                data.append((100 if cell == 1 else 0) if near else -1)
        self.map = {"session": "s1", "version": 1, "resolution_m": res / k, "width": cols, "height": rows,
                    "origin_x_m": -self.start[0], "origin_y_m": self.start[1] - rows * res / k,
                    "origin_yaw_rad": 0.0, "data": data}

    def act(self, route, body):
        if route == "GET /slam/map":
            return self.map
        if route == "GET /slam/pose":
            b, r = self.body, 0.3
            at = {"x_m": 0.0, "y_m": 0.0, "yaw_rad": 0.0, "age_s": 0.02}
            if b:
                at.update(x_m=b["x"] * r - self.start[0], y_m=self.start[1] - b["y"] * r,
                          yaw_rad=math.radians(90.0 - b["h"]))
            return {"session": "s1", "map": at, "odom": at, "at": time.time(),
                    "start_truth": {"x_m": self.start[0], "y_m": self.start[1], "heading_deg": 90.0}}
        if route == "POST /cmd_vel":
            t = json.loads(body)
            if t.get("driver") != "brain":
                self.twist = (t.get("linear_m_s", 0.0), t.get("angular_rad_s", 0.0), now())
            return {"ok": True}
        return super().act(route, body)


def clean_env(**more):
    drop = ("PICAR_", "ROBOT_", "ROS_", "SIM_", "WORLD_", "BRAIN_", "APP_SHARED", "VISION_")
    return {**{k: v for k, v in os.environ.items() if not k.startswith(drop)}, **more}


def until(cond, seconds, what):
    end = now() + seconds
    while not cond():
        if now() > end:
            raise TimeoutError(what)
        time.sleep(0.01)


class Watched:
    """The robot server's process and what it says of itself."""

    def __init__(self, port, bridge, log, **env):
        self.bridge = bridge
        self.rows = {k: [] for k in ("req", "job", "pool", "body", "arrive")}
        self.p = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "watched:app", "--app-dir", str(HERE), "--host", "127.0.0.1",
             "--port", str(port), "--log-level", "warning"], cwd=REPO, stdout=subprocess.PIPE, stderr=log, text=True,
            env=clean_env(ROBOT_MODE="sim", WORLD_MODE="ros", SIM_MAP=HOUSE, PYTHONPATH=str(REPO),
                          ROS_BRIDGE_URL=f"http://127.0.0.1:{bridge.server.server_port}", **env))
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            if line.startswith("{"):
                r = json.loads(line)
                if r.get("k") in self.rows:
                    self.rows[r["k"]].append(r)
                    if r["k"] == "body":
                        self.bridge.body = r


def serve_brain(port, robot, cwd, log):
    return subprocess.Popen([sys.executable, "-m", "uvicorn", "control.brain_server:app", "--host", "127.0.0.1",
                             "--port", str(port), "--log-level", "warning"], cwd=cwd, stdout=log, stderr=log,
                            env=clean_env(PYTHONPATH=str(REPO), ROBOT_URL=robot, VISION_URL="http://127.0.0.1:9",
                                          INTERVENTION_DIR=cwd, WHAT_I_SAW_DIR=cwd, NOGO_DIR=cwd))


def answers(url):
    def ask():
        try:
            return httpx.get(url + "/health", timeout=2).status_code == 200
        except httpx.HTTPError:
            return False
    return ask


# The page's own clock on every /stop it sends, and on the tap itself. It changes no request.
LISTEN = """(() => { const s = %s; for (const k in s) localStorage.setItem(k, s[k]);
  const at = () => performance.timeOrigin + performance.now();
  window.__stops = []; window.__taps = [];
  addEventListener("pointerdown", () => window.__taps.push(at()), true);
  const real = window.fetch;
  window.fetch = function (u, o) {
    const out = real.apply(this, arguments);
    if (!String(u).endsWith("/stop") || String(u).includes("mission")) return out;
    const row = { sent: at(), answered: null, status: null }; window.__stops.push(row);
    out.then(r => { row.answered = at(); row.status = r.status; }, e => { row.answered = at(); row.status = String(e); });
    return out; };
})();"""


def one(cell, press_s, watch_s=8.0, keep=None, blind=False, long=False):
    from playwright import sync_api
    faults, fill, *tapped = CELLS[cell.split("@")[0]]
    bridge, done, port, bport = Bridge(), threading.Event(), fault.free_port(), fault.free_port()
    log, brain_log = tempfile.TemporaryFile("w+"), tempfile.TemporaryFile("w+")
    url, burl = f"http://127.0.0.1:{port}", f"http://127.0.0.1:{bport}"
    robot = Watched(port, bridge, log, WATCH="0" if blind else "1", **({"ROBOT_DRIVE": "ros"} if cell.endswith("@ros") else {}))
    brain = None
    with tempfile.TemporaryDirectory(prefix="pool-3453-") as cwd, sync_api.sync_playwright() as p:
        try:
            until(answers(url), 60, "the robot server never answered")
            brain = serve_brain(bport, url, cwd, brain_log)
            until(answers(burl), 60, "the brain never answered")
            posts, drives = [], []

            def plugin():
                c = httpx.Client(base_url=url, timeout=5)
                while not done.wait(0.05):
                    v, w, at = bridge.twist
                    if now() - at < TWIST_S:                # twist_mux: a person over nav2
                        left, right = (v - w * HALF_TRACK_M) / WHEEL_R_M, (v + w * HALF_TRACK_M) / WHEEL_R_M
                    elif bridge.goal is not None:
                        left, right = 1.0, -1.0
                    elif cell.endswith("@ros"):
                        left = right = 0.0                  # the plugin posts every cycle
                    else:
                        continue
                    t = now()
                    try:
                        got = c.post("/wheels", json={"left_rad_s": left, "right_rad_s": right},
                                     headers={"x-driver": "ros"}).json().get("applied") or {}
                    except httpx.HTTPError:
                        got = {}
                    posts.append((t, now()))
                    if any(got.values()):
                        drives.append(now())

            def scans():
                c = httpx.Client(base_url=url, timeout=0.5, headers={"x-harness": "scan"})
                while not done.wait(0.1):
                    try:
                        c.get("/scan")
                    except httpx.HTTPError:
                        pass
            for fn in (plugin, scans):
                threading.Thread(target=fn, daemon=True).start()

            browser = p.chromium.launch()
            page = browser.new_context(viewport={"width": 390, "height": 844}).new_page()
            page.add_init_script(LISTEN % json.dumps({"vp_server_url": url, "vp_brain_url": burl,
                                                      "vp_debug_readouts": "1", "vp_active_tab": "home"}))
            page.goto(url, wait_until="load")
            page.wait_for_function("() => !!document.body.dataset.tab")
            got = httpx.post(burl + "/mission/start", timeout=30, json={"target_object": "red backpack",
                                                                        "policy": "explore"})
            assert got.status_code == 200, f"VOID the search never started: {got.text[:300]}"
            until(lambda: len(drives) > 20, 60, "VOID nav2 never drove")
            page.locator("#stop-bar").wait_for(state="visible", timeout=15000)
            page.wait_for_timeout(5000)
            t0 = now()
            if faults == "refuse":
                bridge.server.shutdown()
                bridge.server.server_close()
            else:
                bridge.faults = dict(faults)

            def wait_here():
                c = httpx.Client(base_url=url, timeout=30, headers={"x-harness": "fill"})
                while not done.is_set():
                    try:
                        c.get("/world/pose")
                    except httpx.HTTPError:
                        pass
            for _ in range(fill):
                threading.Thread(target=wait_here, daemon=True).start()
            starts, asking = [], []

            def again():                        # a person starts the search again when it has ended
                try:
                    c = httpx.Client(base_url=burl, timeout=60)
                    if not c.get("/mission/status").json().get("running"):
                        starts.append([round(now() - t0, 1), c.post("/mission/start", json={
                            "target_object": "red backpack", "policy": "explore"}).status_code])
                except httpx.HTTPError as e:
                    starts.append([round(now() - t0, 1), type(e).__name__])
                time.sleep(5)

            def full():
                return full_since(robot.rows["pool"][-200:]) is not None
            while now() - t0 < press_s and not (long and full()):
                page.wait_for_timeout(50)
                if long and not any(x.is_alive() for x in asking):
                    asking = [threading.Thread(target=again, daemon=True)]
                    asking[0].start()
            if long:
                page.wait_for_timeout(3000)             # full, and still full: then the STOP
            if tapped:                              # a person on the Drive tab, as fast as a thumb
                page.click('.tab-btn[data-tab="drive"]')
                left = page.locator("#btn-left")
                left.scroll_into_view_if_needed()
                for i in range(tapped[0]):          # real pointer taps: down, up, and the click they make
                    at = left.bounding_box()
                    page.mouse.move(at["x"] + at["width"] / 2, at["y"] + at["height"] / 2)
                    page.mouse.down()
                    page.wait_for_timeout(TAP_DOWN_S * 1000)
                    page.mouse.up()
                    page.wait_for_timeout(((TAP_EVERY_S if i + 1 < tapped[0] else tapped[1]) - TAP_DOWN_S) * 1000)
            running = httpx.get(burl + "/mission/status", timeout=30).json()
            goal = bridge.goal is not None
            a, epoch = now(), page.evaluate("() => performance.timeOrigin + performance.now()")
            b = now()
            zero = (a + b) / 2 - epoch / 1000.0        # page clock -> ours
            bar = page.locator("#btn-stop-bar")
            if long and not bar.is_visible():       # no search runs: the Drive tab's own STOP
                page.click('.tab-btn[data-tab="drive"]')
                bar = page.locator("#btn-stop")
            box = bar.bounding_box() if bar.is_visible() and bar.is_enabled() else None
            page.evaluate("() => { window.__taps = []; window.__stops = []; }")
            if box:
                page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                page.wait_for_timeout(watch_s * 1000)
            while box and now() - b < 40 and not page.evaluate("() => window.__stops.length && window.__stops[0].answered"):
                page.wait_for_timeout(250)
            page.wait_for_timeout(3000)             # an older command that still runs is seen
            taps, stops = page.evaluate("() => [window.__taps, window.__stops]")
            done.set()
            time.sleep(0.2)
            r = robot.rows
            if keep:
                Path(keep).write_text(json.dumps({"t0": t0, "rows": r, "posts": posts}))
            tap = taps[0] / 1000 + zero if box else b
            return {"cell": cell, "press_s": press_s, "clock_err_ms": round((b - a) * 500, 1),
                    "search": running.get("outcome"), "goal_live": goal, "started_again": starts,
                    "stop": "nothing to press" if not box else "not sent" if not stops else
                            "no answer" if not stops[0]["answered"] else str(stops[0]["status"]),
                    **judge_run(r, t0, tap, [(s["sent"] / 1000 + zero, s["answered"] and s["answered"] / 1000 + zero,
                                              s["status"]) for s in stops], posts)}
        except Exception as e:  # noqa: BLE001 -- a void row says why
            log.seek(0)
            brain_log.seek(0)
            return {"cell": cell, "press_s": press_s, "void": f"{type(e).__name__}: {e}"[:500],
                    "log": log.read()[-500:], "brain_log": brain_log.read()[-500:]}
        finally:
            done.set()
            bridge.over.set()
            for proc in (robot.p, brain):
                if proc is not None:
                    proc.kill()
                    proc.wait()
            if faults != "refuse":
                bridge.server.shutdown()


def full_since(pool):
    """When every thread came into use and stayed so for `FULL_S`; None if it never did. One sample is
    not enough: 39 held and one quick request passing through is 40 for an instant, with room for a STOP."""
    since = None
    for p in pool:
        if p["used"] < p["size"]:
            since = None
        else:
            since = p["t"] if since is None else since
            if p["t"] - since >= FULL_S:
                return since


def judge_run(r, t0, tap, stops, posts):
    def ms(v):
        return None if v is None else round(v * 1000, 1)
    pool = [p for p in r["pool"] if t0 <= p["t"] <= tap]
    jobs = [j for j in r["job"] if j["asked"] >= t0 and j["asked"] <= tap]
    held, waits = collections.defaultdict(list), sorted(j["began"] - j["asked"] for j in jobs)
    paths = {a["rid"]: a for a in r["arrive"]}
    for j in jobs:
        a = paths.get(j["rid"])
        if a:
            held[f"{a['who']} {a['m']} {a['p']}"].append(j["ended"] - j["began"])
    span = tap - t0
    filled = full_since(pool)
    rate = collections.Counter(f"{a['who']} {a['m']} {a['p']}" for a in r["arrive"] if t0 <= a["t"] <= tap)
    # the wheels: the last moment the simulated body's true pose changed, after the tap
    b = r["body"]
    turns = [q["t"] for p, q in zip(b, b[1:]) if (p["x"], p["y"], p["h"]) != (q["x"], q["y"], q["h"])]
    before = [t for t in turns if tap - 0.3 <= t <= tap]
    after = [t for t in turns if t > tap]
    mine = [a for a in r["arrive"] if a["who"] == "page" and a["p"].endswith("/stop") and a["t"] >= tap - 0.05]
    stop_jobs = [j for j in r["job"] if mine and j["rid"] == mine[0]["rid"]]
    gaps = [y[1] - x[1] for x, y in zip(posts, posts[1:]) if t0 <= y[1] <= tap]
    ran = max(j["began"] for j in stop_jobs) if stop_jobs else None
    over = {q["rid"]: q for q in r["req"]}
    return {
        "taps": [[ms(a["t"] - tap), ms(over[a["rid"]]["over"] - tap) if a["rid"] in over else None]
                 for a in r["arrive"] if a["who"] == "page" and a["p"].endswith("/action") and a["t"] >= t0],
        "after_ran_ms": None if ran is None else ms(max(0.0, after[-1] - ran)) if after else 0.0,
        "size": pool[-1]["size"] if pool else None, "used_max": max((p["used"] for p in pool), default=None),
        "used_p50": statistics.median([p["used"] for p in pool]) if pool else None,
        "waiting_max": max((p["waiting"] for p in pool), default=None),
        "pool_by_30s": [max(p["used"] for p in pool if k <= (p["t"] - t0) // 30 < k + 1) for k in sorted({(p["t"] - t0) // 30 for p in pool})],
        "samples": round(len(pool) / max(span / 0.021, 1), 2), "filled_at_s": filled and round(filled - t0, 1),
        "full_s": round(sum(p["used"] >= p["size"] for p in pool) * 0.02, 2),
        "loop_late_max_ms": ms(max((p["late"] for p in pool), default=None)),
        "job_wait_max_ms": ms(waits[-1]) if waits else None,
        "sent_ms": ms(stops[0][0] - tap) if stops else None,
        "arrived_ms": ms(mine[0]["t"] - tap) if mine else None,
        "stop_ran_ms": ms(max(j["began"] for j in stop_jobs) - tap) if stop_jobs else None,
        "stop_jobs": len(stop_jobs), "stop_queued_ms": ms(sum(j["began"] - j["asked"] for j in stop_jobs)),
        "answer_ms": ms(stops[0][1] - tap) if stops and stops[0][1] else None,
        "answer": stops[0][2] if stops else None,
        "moving_at_tap": bool(before), "wheels_ms": ms(after[-1] - tap) if after else 0.0,
        "wheel_posts_gap_max_ms": ms(max(gaps)) if gaps else None,
        "moved_s": round(len({round(t, 1) for t in turns if t0 <= t <= tap}) / 10, 1), "span_s": round(span, 1),
        "routes": {k: [round(n / span, 2), len(held[k]) and round(max(held[k]), 2)] for k, n in rate.most_common(40)}}


# ---------- the count and its bars (the section's "The bars") ----------
HUNG = ("hang", "hang-place", "hang-goal", "slow", "hang@ros")
MAIN = (*HUNG, "refuse")
TAPS = ("hang-taps", "hang-taps@ros", "hang-tap1", "hang-tap1@ros")
FULL = ("fill-60", "fill-240")
RUNS = {**dict.fromkeys((*MAIN, *TAPS, "healthy", "healthy-blind", "fill-60"), 10),
        **dict.fromkeys(("healthy@ros", "healthy-taps", "fill-240", "fill-34"), 5)}
LONG = {"hang-long": (2, 300.0), "drip-long": (2, 600.0)}
FLOOR = {"page GET /health": 1.5, "page GET /frame": 0.8, "brain POST /autonomy/heartbeat": 3.0, "scan GET /scan": 6.0}
WHEELS_FLOOR, HELD_S, CONTROL_USED, CONTROL_S, REST_MS, WATCH_MS = 12.0, 1.5, 10, 0.25, 150.0, 20.0
FIX_S, FIX_AFTER_S = 0.5, 0.2       # what would call for a fix row
TRIES = 3


def plan():
    short = [(c, i) for i in range(10) for c, n in RUNS.items() if i < n]
    return short, [(c, i) for c, (n, _s) in LONG.items() for i in range(n)]


def why_void(c, r):
    if "void" in r:
        return r["void"]
    if c != "healthy-blind" and r["samples"] < 0.8:
        return "the pool was not sampled"
    if c not in LONG and r["search"] != "running":
        return f"the search had ended ({r['search']}) before the tap"
    if c in (*MAIN, "healthy", "healthy@ros", "healthy-blind") and not (r["goal_live"] and r["moving_at_tap"]):
        return "nothing drove at the tap"


def counted(job, tried):
    """Every attempt at one run as a row of its own, until one is not void or `TRIES` are made."""
    c, i = job
    for attempt in range(tried, TRIES):
        if c in LONG:
            r = one(c[:-5], LONG[c][1], long=True)
        else:
            r = one(c.replace("-blind", ""), 8 + 1.1 * i, blind=c.endswith("-blind"))
        why = why_void(c, r)
        yield {**r, "cell": c, "run": i, "attempt": attempt, "voided": why, "counted": True}
        if why is None:
            return


def answer(r):
    """The STOP's lateness. One that got no answer, was not sent, or met no STOP to press is a counted
    row and worse than any limit."""
    return r["answer_ms"] if r["stop"] == "200" else math.inf


def judge(rows):
    """({bar: [what missed]}, {finding: value}). An empty list is a pass."""
    by, miss = collections.defaultdict(list), collections.defaultdict(list)
    for r in rows:
        by[r["cell"]].append(r)
    for n in range(1, 9):
        miss[n] = []
    wanted = {**RUNS, **{c: n for c, (n, _s) in LONG.items()}}
    for c, n in wanted.items():             # 1: every run is there
        ids = sorted(r["run"] for r in by[c] if not r["voided"])
        if ids != list(range(n)):
            miss[1].append(f"{c}: runs {ids}, not 0..{n - 1}")
    voided = [f"{r['cell']} {r['run']}, attempt {r['attempt']}: {r['voided']}" for r in rows if r["voided"]]
    rows = [r for r in rows if not r["voided"]]
    by = {c: [r for r in rows if r["cell"] == c] for c in wanted}
    seen = [r for r in rows if r["cell"] != "healthy-blind"]
    sizes = {r["size"] for r in seen}
    if len(sizes) != 1 or None in sizes:    # 2: the size, read in the process
        miss[2].append(f"sizes {sizes}")
    for c in (*MAIN, *TAPS, "healthy", "healthy@ros"):          # 3: the load is the real one
        for r in by[c]:
            rate = {k: v[0] for k, v in r["routes"].items()}
            low = [k for k, v in FLOOR.items() if rate.get(k, 0) < v]
            if rate.get("nav2 POST /wheels", 0) < WHEELS_FLOOR and c not in TAPS and not r["full_s"]:
                low.append("nav2 POST /wheels")
            for who in ("page", "brain") if c in HUNG else ():
                if not any(k.startswith(who) and "/world/" in k and v[1] >= HELD_S for k, v in r["routes"].items()):
                    low.append(f"no {who} thread held {HELD_S} s")
            if low:
                miss[3].append(f"{c} {r['run']}: {low}")
    for c in (*TAPS, "healthy-taps"):       # and every tap of the person came through
        miss[3] += [f"{c} {r['run']}: {len(r['taps'])} taps reached the server" for r in by[c]
                    if len(r["taps"]) != CELLS[c.split("@")[0]][2]]
    for c in FULL:                          # 4: a full pool is seen
        miss[4] += [f"{c} {r['run']}: full {r['full_s']} of {r['span_s']} s" for r in by[c]
                    if r["used_max"] != r["size"] or r["full_s"] < 0.8 * (r["span_s"] - 2)]
    q = [r["stop_queued_ms"] if r["stop"] == "200" else math.inf for r in by["fill-60"]]
    if not q or statistics.median(q) < 200:
        miss[4].append(f"fill-60: the STOP's median wait in the queue is {q and statistics.median(q)} ms")
    miss[4] += [f"fill-240 {r['run']}: answered in {r['answer_ms']} ms" for r in by["fill-240"] if answer(r) < 2000]
    miss[4] += [f"fill-34 {r['run']}: {r['used_max']} in use" for r in by["fill-34"] if r["used_max"] < 34]
    for c in ("healthy", "healthy@ros", "healthy-taps"):        # 5: the control
        miss[5] += [f"{c} {r['run']}: used {r['used_max']}, answer {answer(r)} ms, wheels {r['wheels_ms']} ms"
                    for r in by[c] if r["used_max"] > CONTROL_USED or max(answer(r), r["wheels_ms"]) > CONTROL_S * 1000]
    for r in seen:                          # 6: the lateness is accounted for
        if r["stop"] == "200":
            rest = r["answer_ms"] - r["arrived_ms"] - r["stop_queued_ms"]
            if r["stop_jobs"] != 2 or rest > REST_MS:
                miss[6].append(f"{r['cell']} {r['run']}: {r['stop_jobs']} jobs, {rest:.0f} ms unexplained")
    a, b = ([answer(r) for r in by[c]] for c in ("healthy", "healthy-blind"))
    if not a or not b or not abs(statistics.median(a) - statistics.median(b)) <= WATCH_MS:       # 7: watching costs nothing
        miss[7].append(f"medians {a and statistics.median(a)} and {b and statistics.median(b)} ms")
    for r in by["drip-long"]:               # 8: the long runs ran long enough to say
        if r["filled_at_s"] is None and r["span_s"] < LONG["drip-long"][1]:
            miss[8].append(f"drip-long {r['run']}: not full, {r['span_s']} s")
    miss[8] += [f"hang-long {r['run']}: {r['span_s']} s" for r in by["hang-long"]
                if r["filled_at_s"] is None and r["span_s"] < LONG["hang-long"][1]]

    def most(cells, key):
        return max((r[key] for c in cells for r in by[c] if r[key] is not None), default=None)
    one_each = (*MAIN, "hang-long")
    peak, size = most(one_each, "used_max"), next(iter(sizes), None)
    found = {"size": size, "most in use, one twin and one brain": peak,
             "fills": None if peak is None or size is None else "yes" if peak >= size else "close" if peak > 0.75 * size else "no",
             "with a tapping person": most(TAPS, "used_max"),
             "drip fills at s": [r["filled_at_s"] for r in by["drip-long"]],
             "STOP with no answer (inf below)": [f"{r['cell']} {r['run']}: {r['stop']}" for r in rows if r["stop"] != "200"],
             "voided attempts": voided}
    for c in wanted:
        if by[c]:
            v = {k: sorted(r[k] for r in by[c] if r[k] is not None) for k in ("wheels_ms", "after_ran_ms")}
            v = {"answer_ms": sorted(map(answer, by[c])), **v}
            if c in (*TAPS, "healthy-taps"):    # the two halves apart: the browser's, then the server's
                came = [math.inf if r["arrived_ms"] is None else r["arrived_ms"] for r in by[c]]
                v["in the browser, tap to server, ms"] = sorted(came)
                v["at the server, arrival to answer, ms"] = sorted(
                    math.inf if r["stop"] != "200" else round(answer(r) - r["arrived_ms"], 1) for r in by[c])
            found[c] = {k: [statistics.median(x), x[-1]] for k, x in v.items() if x}
            found[c]["used_max"] = max((r["used_max"] or 0 for r in by[c]))
    late = [f"{r['cell']} {r['run']}" for c in (*MAIN, *TAPS, *LONG) for r in by[c]
            if max(answer(r), r["wheels_ms"]) > FIX_S * 1000 or (r["after_ran_ms"] or 0) > FIX_AFTER_S * 1000]
    found["calls for a fix row"] = late
    return dict(miss), found


def report(rows):
    miss, found = judge(rows)
    for k, v in found.items():
        print(f"{k}: {v}")
    for n, m in sorted(miss.items()):
        print(f"bar {n}: {'PASS' if not m else 'MISS ' + '; '.join(m[:6])}")
    return any(miss.values())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["trial", "run", "judge"])
    ap.add_argument("rows")
    ap.add_argument("--only", default="")
    ap.add_argument("--press", default="20")
    ap.add_argument("--lanes", type=int, default=1)
    ap.add_argument("--keep")
    ap.add_argument("--long", action="store_true", help="start the search again when it ends; stop once full")
    a = ap.parse_args()
    if a.what == "judge":
        sys.exit(report([json.loads(x) for x in Path(a.rows).read_text().splitlines()]))
    if a.what == "run":
        have = [json.loads(x) for x in Path(a.rows).read_text().splitlines()] if Path(a.rows).exists() else []
        lock = threading.Lock()

        def lane(job):
            mine = [r for r in have if (r["cell"], r["run"]) == job]
            if any(not r["voided"] for r in mine):
                return
            for row in counted(job, len(mine)):
                with lock, open(a.rows, "a") as f:
                    f.write(json.dumps(row) + "\n")
                print(row["cell"], row["run"], "void: " + row["voided"] if row["voided"] else "ok", flush=True)
        short, long = plan()
        with concurrent.futures.ThreadPoolExecutor(3) as x, concurrent.futures.ThreadPoolExecutor(1) as y:
            for f in [*(x.submit(lane, j) for j in short), *(y.submit(lane, j) for j in long)]:
                f.result()
        sys.exit(0)
    todo = [(c, float(s)) for c in a.only.split(",") for s in a.press.split(",")]
    with concurrent.futures.ThreadPoolExecutor(a.lanes) as ex, open(a.rows, "a") as f:
        for row in ex.map(lambda t: one(*t, long=a.long, keep=a.keep and f"{a.keep}-{t[0]}-{t[1]:g}.json"), todo):
            f.write(json.dumps({**row, "counted": False}) + "\n")
            f.flush()
            print(json.dumps(row), flush=True)
