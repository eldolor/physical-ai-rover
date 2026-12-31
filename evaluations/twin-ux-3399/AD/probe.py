# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AD, stage 1: how long a STOP waits in the browser behind the page's own open requests.
Trials, uncounted. No page and no server code is changed.

    python evaluations/twin-ux-3399/AD/probe.py ROWS.jsonl --only taps8,taps8-hang [--runs 3] [--lanes 3]

The page is the real one, in Chromium. The robot server is the real one on the fake motor board, so a
90 degree turn takes 1.3 s, over 3.452's stub ROS bridge; the autopilot is the real one. Both run under
`held.py`, which only watches, or slows the reads. `Stack` and the taps come from
`evaluations/stop-outlives-3454/show.py` and `count.py` on `origin/plan/3.454-stop-outlives-person-verb` at
`c85e9e6e2`.

A row's times are ms from the `pointerdown` (or `keydown`) on the Stop control. `asked`: the page called fetch().
`left`: the browser began to send the request (Chromium's own `sendStart`). `had`: the server had it. Chromium's
clock and `time.monotonic()` are one clock here.
"""
import argparse
import collections
import concurrent.futures
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
_spec = importlib.util.spec_from_file_location("fault_3452", REPO / "evaluations/goal-lease-3452/fault.py")
fault = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fault)
now = time.monotonic
DRIVE, PAD, BAR, HOME, CLOSE, RECORD = ("#btn-stop", "#btn-joystick-stop", "#btn-stop-bar", "#btn-brain-mission",
                                        "#btn-guidance-close", "#btn-guidance")
CODE = "ad-399"                 # both servers ask for it, as behind the tunnel
GAP_S = 0.25                    # between two taps, as 3.454's
TAP_DOWN_S = 0.08               # shorter than the page's HOLD_START_MS

# load: what is open at the STOP. stop: the control; how: mouse, touch, key. bridge: `hang` from the first tap
# on. slow: `held.py`'s, robot and brain, from just before the load. mission: a search runs. over: None (the
# page and both servers at their own ports), or `h1` / `h2`: a page of another origin, both servers behind the
# tunnel's proxy at one address, over that protocol. late: seconds from the load's last act to the STOP.
def taps(n, what="#btn-left", **k):
    return {"load": "taps", "n": n, "what": what, "stop": DRIVE, **k}


CELLS = {
    # D-pad taps, Drive's STOP
    **{f"taps{n}": taps(n) for n in (1, 3, 4, 5, 6, 8)},
    "taps8-hang": taps(8, bridge="hang"),
    "taps8-touch": taps(8, how="touch"),
    "taps8-key": taps(8, how="key"),
    # the camera
    "look8": taps(8, what="#btn-look-left"),
    "tilt8": taps(8, what="#btn-tilt-up"),
    "look8-hang": taps(8, what="#btn-look-left", bridge="hang"),
    "turn2-look6": taps(8, then="#btn-look-left"),       # two turns, then six looks
    # a held press, or no press, with reads that take long
    "hold": {"load": "hold", "stop": DRIVE},
    "hold-slow1": {"load": "hold", "stop": DRIVE, "slow": {"GET": 1.0, "/wheels": 0}, "late": 3.0},
    "hold-slow2": {"load": "hold", "stop": DRIVE, "slow": {"GET": 2.0, "/wheels": 0}, "late": 4.0},
    "hold-slow3": {"load": "hold", "stop": DRIVE, "slow": {"GET": 3.0, "/wheels": 0}, "late": 4.0},
    "joy-slow3": {"load": "joystick", "stop": PAD, "slow": {"GET": 3.0, "/wheels": 0}, "late": 4.0},
    "reads-slow3": {"load": "none", "stop": DRIVE, "slow": {"GET": 3.0}, "late": 4.0},
    # letting go of a held press: its zero, not a /stop
    "release": {"load": "hold", "stop": None},
    "release-slow3": {"load": "hold", "stop": None, "slow": {"GET": 3.0, "/wheels": 0}, "late": 4.0},
    # the other controls behind eight taps
    "joy-stop": taps(8, stop=PAD),
    "bar": taps(8, stop=BAR),
    "bar-mission": taps(8, stop=BAR, mission=True),
    "home": taps(8, stop=HOME, mission=True),
    "home-key": taps(8, stop=HOME, mission=True, how="key"),
    # the autopilot's own address: its reads slow, nothing else
    # a search is watched and nothing is pressed: each poll asks for a frame and does not wait for the last
    "home-slow-reads": {"load": "none", "stop": HOME, "mission": True, "slow": {"GET": 3.0}, "late": 8.0},
    "bar-slow-reads": {"load": "none", "stop": BAR, "mission": True, "slow": {"GET": 3.0}, "late": 8.0},
    "home-slow-brain": {"load": "none", "stop": HOME, "mission": True, "slow_brain": {"GET": 3.0}, "late": 6.0},
    # Drive via brain: Close, and Record's own Stop by keyboard
    "close": {"load": "walk", "stop": CLOSE, "late": 3.0},
    "close-slow": {"load": "walk", "stop": CLOSE, "slow": {"GET": 3.0},
                   "slow_brain": {"GET": 3.0, "/recording/frame": 3.0}, "late": 8.0},
    "record-key": {"load": "walk", "stop": RECORD, "how": "key", "late": 3.0},
    # one address for both servers, a page of another origin
    "tunnel-h1": taps(8, stop=BAR, mission=True, over="h1"),
    "tunnel-h2": taps(8, stop=BAR, mission=True, over="h2"),
    "tunnel-h2-hold-slow3": {"load": "hold", "stop": DRIVE, "slow": {"GET": 3.0, "/wheels": 0}, "late": 4.0, "mission": True,
                             "over": "h2"},
}

SEE = """(() => { window.downs = [];
  const say = (e) => window.downs.push([e.type, e.timeStamp, (e.target.closest && e.target.closest('button') || {}).id || '']);
  for (const n of ['pointerdown', 'pointerup', 'keydown', 'click']) window.addEventListener(n, say, true);
  // a walk's search is the free one, whatever policy the page asks for: no model is called
  const real = window.fetch;
  window.fetch = (u, o) => { if (String(u).endsWith('/mission/start')) {
      const b = JSON.parse(o.body), kept = {};
      for (const k of ['stop_mark', 'own_stops']) if (k in b) kept[k] = b[k];
      o = {...o, body: JSON.stringify({target_object: 'unicorn', policy: 'frontier', ...kept})}; }
    return real(u, o); }; })()"""


class Bridge(fault.Bridge):
    """3.452's stub, with a person's twist answered."""

    def act(self, route, body):
        return {"ok": True} if route == "POST /cmd_vel" else super().act(route, body)


class Stack:
    def __init__(self, brain=False, over=None, phone=False, drive="direct", bridge=None):
        self.bridge, self.procs, self.rows = (bridge or Bridge)(), [], {"robot": [], "brain": []}
        self.shm, self.log, self.brain = f"p399ad_{uuid.uuid4().hex[:8]}", tempfile.TemporaryFile("w+"), None
        self.dir = tempfile.TemporaryDirectory()
        drop = ("PICAR_", "ROBOT_", "ROS_", "SIM_", "WORLD_", "APP_SHARED", "ANTHROPIC", "VISION_")
        base = {k: v for k, v in os.environ.items() if not k.startswith(drop)}
        # 3.448.B: the suite's `off` was dropped with the rest, and three or four servers run from one checkout.
        base.update(ROBOT_STOP_FILE="off", SIM_MAP="scaled_house", PYTHONPATH=str(REPO), APP_SHARED_SECRET=CODE, SIM_BODY_SHM=self.shm,
                    RECORDINGS_DIR=self.dir.name, VISION_URL="http://127.0.0.1:9", INTERVENTION_DIR=self.dir.name)
        try:
            body = self.body = self._start("sim.body_server:app", base)
            sensors = self._start("sim.sensor_server:app", base)
            # Drive via brain drives a phone on a rig: the page refuses it over any other robot
            self.robot = self._start("held:app", {**base, "AD_APP": "robot.server:app", "ROBOT_MODE": "teleop",
                                                  "WORLD_MODE": "none"} if phone else {
                **base, "AD_APP": "robot.server:app", "ROBOT_MODE": "hardware", "SIM_MOTOR_BOARD": "fake",
                "WORLD_MODE": "ros", "ROBOT_DRIVE": drive, "SIM_BODY_URL": body, "SIM_SENSORS_URL": sensors,
                "ROS_BRIDGE_URL": f"http://127.0.0.1:{self.bridge.server.server_port}"}, "robot")
            if brain:
                self.brain = self._start("held:app", {**base, "AD_APP": "control.brain_server:app",
                                                      "ROBOT_URL": self.robot, "ROUTE_PREFIX": "/brain" if over else ""},
                                         "brain", "/brain/health" if over else "/health")
            self.page_url, self.robot_url, self.brain_url = self.robot, self.robot, self.brain
            if over:
                self._tunnel(over, base)
        except BaseException:
            self.close()
            raise

    def _tunnel(self, kind, base):
        proxy = self._start("proxy:app", {**base, "PROXY_ROBOT_URL": self.robot, "PROXY_BRAIN_URL": self.brain},
                            app_dir=REPO / "service/tunnel")
        key, cert = (str(Path(self.dir.name, x)) for x in ("key.pem", "cert.pem"))
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert, "-days",
                        "2", "-subj", "/CN=127.0.0.1"], check=True, capture_output=True)
        port = fault.free_port()
        self.procs.append(subprocess.Popen(["node", str(HERE / "tunnel.mjs"), str(port), proxy.rsplit(":", 1)[1], key, cert,
                                            kind], stdout=subprocess.PIPE, stderr=self.log, text=True))
        assert self.procs[-1].stdout.readline().strip() == "up"
        self.robot_url = f"https://127.0.0.1:{port}"
        self.brain_url = self.robot_url + "/brain"
        # the deployed twin's shape: static files from an origin of their own
        site = fault.free_port()
        root = Path(self.dir.name, "site")
        root.mkdir()
        (root / "ui.css").symlink_to(REPO / "web-shared/ui.css")
        for f in (REPO / "web-twin").iterdir():
            (root / f.name).symlink_to(f)
        self.procs.append(subprocess.Popen([sys.executable, "-m", "http.server", str(site), "--bind", "127.0.0.1", "-d",
                                            str(root)], stdout=self.log, stderr=self.log))
        self.page_url = f"http://127.0.0.1:{site}"

    def _start(self, target, env, watched=None, health="/health", app_dir=HERE):
        port = fault.free_port()
        p = subprocess.Popen([sys.executable, "-m", "uvicorn", target, "--app-dir", str(app_dir), "--host", "127.0.0.1",
                              "--port", str(port), "--log-level", "warning"], cwd=self.dir.name if watched == "brain" else REPO,
                             env=env, stderr=self.log, text=True, stdout=subprocess.PIPE if watched else self.log)
        self.procs.append(p)
        if watched:
            threading.Thread(target=self._read, args=(p.stdout, self.rows[watched]), daemon=True).start()
        url, end = f"http://127.0.0.1:{port}", now() + 90
        while now() < end and p.poll() is None:
            try:
                if httpx.get(url + health, timeout=2).status_code < 500:
                    return url
            except httpx.HTTPError:
                time.sleep(0.05)
        self.log.seek(0)
        raise RuntimeError(f"{target} never answered: {self.log.read()[-900:]}")

    def _read(self, lines, rows):
        known = {}
        for x in lines:
            if x.startswith('{"id"'):
                got = json.loads(x)
                if got["id"] in known:
                    known[got["id"]].update(got)
                else:
                    known[got["id"]] = got
                    rows.append(got)

    def slow(self, robot=None, brain=None):
        httpx.put(self.robot + "/__slow", json=robot or {}, timeout=5)
        if self.brain:
            httpx.put(self.brain + "/__slow", json=brain or {}, timeout=5)

    def post(self, path, **body):
        url = self.brain + ("/brain" if self.brain_url.endswith("/brain") else "") if path.startswith("/mission") else self.robot
        return httpx.post(url + path, json=body, headers={"x-driver": "twin-dpad", "x-app-secret": CODE}, timeout=60)

    def well(self):
        self.bridge.faults = {}
        self.bridge.over.set()
        self.bridge.over = threading.Event()
        self.slow()

    def close(self):
        self.bridge.over.set()
        for p in self.procs:
            p.kill()
            p.wait()
        Path("/dev/shm", self.shm).unlink(missing_ok=True)
        self.bridge.server.shutdown()


class Net:
    """Every request of the page, by Chromium's own clock (seconds)."""

    def __init__(self, page):
        self.cdp, self.by = page.context.new_cdp_session(page), {}
        for name in ("requestWillBeSent", "responseReceived", "loadingFinished", "loadingFailed"):
            self.cdp.on("Network." + name, lambda e, name=name: self._on(name, e))
        self.cdp.send("Network.enable")
        self.cdp.send("Performance.enable")

    def _on(self, name, e):
        if name == "requestWillBeSent":
            url = e["request"]["url"]
            if url.startswith("http"):
                at, path = url.split("//", 1)[1].partition("/")[::2]
                self.by[e["requestId"]] = {"m": e["request"]["method"], "at": at, "p": "/" + path.split("?")[0],
                                           "asked": e["timestamp"], "left": None, "over": None, "kind": e.get("type")}
            return
        r = self.by.get(e["requestId"])
        if not r:
            return
        if name == "responseReceived":
            got = e["response"].get("timing")
            r["proto"] = e["response"].get("protocol")
            if got:
                r["left"] = got["requestTime"] + got["sendStart"] / 1000
        else:
            r["over"], r["failed"] = e["timestamp"], e.get("errorText")

    def origin(self):
        m = {x["name"]: x["value"] for x in self.cdp.send("Performance.getMetrics")["metrics"]}
        return m["NavigationStart"]

    def open_at(self, t):
        return [r for r in self.by.values() if r["asked"] <= t and (r["over"] is None or r["over"] > t)]


def at_most(rows, since, until):
    """The most requests open at once, by address, and by address and route."""
    marks = []
    for r in rows:
        if r["asked"] < until and (r["over"] is None or r["over"] > since):
            marks += [(r["asked"], 1, r), (r["over"] or until, -1, r)]
    most, cur = collections.Counter(), collections.Counter()
    for _, d, r in sorted(marks, key=lambda m: (m[0], m[1])):
        for k in (r["at"], f"{r['at']} {r['m']} {r['p']}"):
            cur[k] += d
            most[k] = max(most[k], cur[k])
    return most


class Run:
    def __init__(self, stack, browser, cell):
        self.s, self.c, self.cell = stack, CELLS[cell], cell
        walk = self.c["load"] == "walk"
        self.ctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, ignore_https_errors=True)
        seed = {"vp_server_url": stack.robot_url, "vp_active_tab": "record" if walk else "drive", "vp_debug_readouts": "1",
                "vp_drive_controls": "joystick" if self.c["load"] == "joystick" else "buttons", "vp_guide_onboarded": "1",
                "guidanceMode": "robot", "vp_record_walk": "1" if walk else "0", "vp_drive_via_brain": "1" if walk else "0"}
        seed["vp_cfg_server_secret"] = CODE
        if stack.brain:
            seed.update(vp_brain_url=stack.brain_url, vp_cfg_brain_secret=CODE)
        self.ctx.add_init_script("(() => { const s = %s; for (const k in s) localStorage.setItem(k, s[k]); })()" % json.dumps(seed))
        self.ctx.add_init_script(SEE)
        self.page = self.ctx.new_page()
        self.net = Net(self.page)
        self.page.goto(stack.page_url, wait_until="load")
        self.names = {stack.robot_url.split("//")[1]: "robot"}
        if stack.brain:
            self.names.setdefault(stack.brain_url.split("//")[1].split("/")[0], "brain")

    def ready(self, sel):
        self.page.wait_for_function("(s) => { const b = document.querySelector(s); return b && !b.disabled && b.checkVisibility(); }",
                                    arg=sel, timeout=30000)

    def middle(self, sel):
        b = self.page.locator(sel).bounding_box()
        return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2

    def click(self, sel):
        self.page.mouse.move(*self.middle(sel))
        self.page.mouse.down()
        self.page.wait_for_timeout(TAP_DOWN_S * 1000)
        self.page.mouse.up()

    def touch(self, kind, *at):
        self.net.cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": x, "y": y, "id": 9} for x, y in at]})

    def wait(self, until):
        if until > now():
            self.page.wait_for_timeout((until - now()) * 1000)

    def go(self):
        c, page = self.c, self.page
        if c.get("mission"):
            mark = httpx.get(self.s.robot + "/health", timeout=5).json()["stop_mark"]      # the last run's Stop is seen
            got = self.s.post("/mission/start", target_object="unicorn", policy="frontier", stop_mark=mark, own_stops=[]).json()
            assert got.get("status", got).get("running"), f"no search: {got}"
            page.wait_for_function("() => document.getElementById('btn-brain-mission').textContent === 'Stop'", timeout=15000)
        if c["load"] in ("taps", "hold"):
            self.ready("#btn-left")
            page.locator("#btn-stop").scroll_into_view_if_needed()
        if c["load"] == "joystick":
            page.wait_for_function("() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'", timeout=20000)
        page.wait_for_timeout(1500)
        if (c.get("slow") or c.get("slow_brain")) and c["load"] != "walk":
            self.s.slow(c.get("slow"), c.get("slow_brain"))
        t0 = now()
        if c.get("bridge") == "hang":
            self.s.bridge.faults["GET /goal"] = "hang"
        if c["load"] == "taps":
            for i in range(c["n"]):
                self.wait(t0 + i * GAP_S)
                self.click(c["then"] if c.get("then") and i > 1 else c["what"])
            self.wait(t0 + c["n"] * GAP_S)
        elif c["load"] in ("hold", "joystick"):
            x, y = self.middle("#btn-left" if c["load"] == "hold" else "#joystick")
            self.touch("touchStart", (x, y))
            if c["load"] == "joystick":
                self.touch("touchMove", (x - 40, y - 20))
        elif c["load"] == "walk":
            self.ready(RECORD)
            page.click(RECORD)
            page.wait_for_function("() => document.getElementById('btn-guidance').textContent === 'Stop'", timeout=15000)
            page.wait_for_timeout(1500)
            self.s.slow(c.get("slow"), c.get("slow_brain"))
        self.wait(now() + c.get("late", 0.0) + (1.0 if c["load"] == "hold" and "late" not in c else 0.0))
        if c["stop"] == PAD and c["load"] == "taps":
            page.click('[data-drive-mode="joystick"]')
        if c["stop"] == HOME:
            page.click("#tab-btn-home")
        if c["stop"]:
            page.locator(c["stop"]).scroll_into_view_if_needed()
        how, seen = c.get("how", "mouse"), page.evaluate("window.downs.length")
        if not c["stop"]:
            self.touch("touchEnd")
        elif how == "key":
            page.locator(c["stop"]).focus()
            page.keyboard.press("Enter")
        elif how == "touch":
            self.touch("touchStart", self.middle(c["stop"]))
            page.wait_for_timeout(80)
            self.touch("touchEnd")
        else:
            self.click(c["stop"])
        kind = "pointerup" if not c["stop"] else "keydown" if how == "key" else "pointerdown"
        down = page.evaluate("([n, k]) => window.downs.slice(n).find((d) => d[0] === k)", [seen, kind])
        tapped = self.net.origin() + down[1] / 1000
        end = now() + 25
        while now() < end:              # until every Stop this tap sent is answered
            page.wait_for_timeout(100)
            stops = [r for r in self.net.by.values() if self.stops(r) and r["m"] == "POST" and r["asked"] >= tapped]
            if stops and all(r["over"] for r in stops) and now() > tapped + 1.0:
                break
        if c["load"] in ("hold", "joystick") and c["stop"]:
            self.touch("touchEnd")
        page.wait_for_timeout(300)
        return self.facts(t0, tapped, down)

    def stops(self, r):
        return r["p"].endswith("/stop" if self.c["stop"] else "/wheels")

    def facts(self, t0, tapped, down):
        def ms(t):
            return None if t is None else round(1000 * (t - tapped), 1)

        def name(r):
            return f"{self.names.get(r['at'], r['at'])} {r['m']} {r['p']}"
        out = {"cell": self.cell, "control": down[2], "stops": [], "counted": False}
        # not the autopilot's own /stop, which follows its /mission/stop
        had = {k: [r for r in v if r["t"] >= tapped - 0.001 and r["m"] == "POST" and self.stops(r)
                   and (k == "brain" or r["driver"] == "twin-dpad")] for k, v in self.s.rows.items()}
        out["brains_stop_had"] = next((ms(r["t"]) for r in self.s.rows["robot"] if r["t"] >= tapped and r["p"].endswith("/stop")
                                       and r["driver"] != "twin-dpad"), None)
        for r in self.net.by.values():
            if self.stops(r) and r["asked"] >= tapped - 0.001:
                q = had["brain" if "/mission/" in r["p"] else "robot"]
                while q and r["left"] and q[0]["t"] < r["left"] - 0.002:
                    q.pop(0)                    # an earlier post of the same press
                got = q.pop(0) if q and r["m"] == "POST" else {}
                out["stops"].append({"to": name(r), "asked": ms(r["asked"]), "left": ms(r["left"]), "had": ms(got.get("t")),
                                     "answered": ms(r["over"]), "proto": r.get("proto"), "kind": r["kind"], "failed": r.get("failed")})
        there = self.net.open_at(tapped)
        out["open_at_the_stop"] = dict(collections.Counter(name(r) for r in there if r["at"] in self.names))
        out["at_the_server"] = {k: sum(r["t"] <= tapped and (r.get("end") or 9e9) > tapped for r in v) for k, v in self.s.rows.items()}
        names = {k: v for k, v in at_most(self.net.by.values(), t0, tapped).items() if k.split(" ")[0] in self.names}
        out["most_open"] = {" ".join([self.names[k.split(" ")[0]], *k.split(" ")[1:]]): v for k, v in sorted(names.items())}
        acts = [r for r in self.s.rows["robot"] if r["t"] >= t0 and r["p"] in ("/action", "/wheels") and r["m"] == "POST"]
        out["acts_ms"] = [[ms(r["t"]), ms(r.get("end"))] for r in acts][:40]
        out["served_after"] = sum(r["t"] > tapped for r in acts if r["p"] == "/action")
        return out

    def rest(self):
        """Every request over, the robot still, the search ended."""
        self.s.well()
        end = now() + 40
        while now() < end and any("end" not in r for r in self.s.rows["robot"] + self.s.rows["brain"] if "hung_up" not in r):
            self.page.wait_for_timeout(100)
        self.ctx.close()
        if self.s.brain:
            self.s.post("/mission/stop")
        self.s.post("/stop")


def lane(cell, runs, out, lock):
    from playwright import sync_api
    c, stack = CELLS[cell], None
    try:
        with sync_api.sync_playwright() as p:
            stack = Stack(bool(c.get("mission") or c["load"] == "walk"), c.get("over"), c["load"] == "walk")
            b = p.chromium.launch(args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])
            for i in range(runs):
                r = None
                try:
                    r = Run(stack, b, cell)
                    row = {**r.go(), "run": i}
                except Exception as e:  # noqa: BLE001 -- a trial that broke is a row that says so
                    row = {"cell": cell, "run": i, "counted": False, "broke": f"{type(e).__name__}: {e}"[:500]}
                with lock, open(out, "a") as f:
                    f.write(json.dumps(row) + "\n")
                print(cell, i, row.get("broke") or [(s["to"], s["asked"], s["left"], s["had"]) for s in row["stops"]], flush=True)
                if r:
                    r.rest()
    except Exception as e:  # noqa: BLE001
        print(cell, "the stack broke:", f"{type(e).__name__}: {e}"[:900], flush=True)
    finally:
        if stack:
            stack.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("rows")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--lanes", type=int, default=3)
    ap.add_argument("--only", default=",".join(CELLS))
    a = ap.parse_args()
    lock = threading.Lock()
    with concurrent.futures.ThreadPoolExecutor(a.lanes) as x:
        for f in [x.submit(lane, cell, a.runs, a.rows, lock) for cell in a.only.split(",")]:
            f.result()
