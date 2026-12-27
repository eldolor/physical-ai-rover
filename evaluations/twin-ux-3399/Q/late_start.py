# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.Q, "First, before any fix": what the robot does after a STOP when a
search's start, still out at the STOP, is accepted after it.

The page is the real one, in Chromium at 390 px, against this worktree's own
robot server (simulated body) and brain server. The search is the free
rule-based `frontier` one for a thing the house does not have, so it runs on.
No cloud call: VISION_URL is a closed port and no key reaches the servers.

What counts as "it moved again", written 2026-12-26 before any run:

* The reference is the robot's reading when the start is let go, 3 s or more
  after the STOP. The reading is the simulator's true pose (`/world/pose`)
  and its odometry (`/odometry`, path length and heading), 10 times a second.
* It moved again if, at any sample in the 20 s after that, the path length
  has grown by 2 cm or more, or the heading differs by 2 degrees or more.
* Why 2 and 2: this simulator runs a move in no time (`sim.realtime: false`),
  so it has no coast and its settle after a stop is 0; the smallest step the
  search takes is far above both. They are also the numbers
  tests/test_ui_twin_stuck_3399.py uses for "the robot moved".
* A run is void, not a pass, if the robot moved 0.5 cm or 0.5 degrees between
  1 s after the STOP and the let-go (it had not settled), or if the start was
  not accepted.
* A phone-camera body (`drive-phone`) has no wheels and no pose. There I count
  the moves the robot server accepted from the brain after the let-go, which
  is what the page tells the person to walk. It says nothing about wheels.

Cases. "request": the start is held before it leaves the page, so the brain
gets it after the STOP. "answer": the brain takes it at once and only its
answer is late, so the STOP lands on a running search (the control).

  home          Home's Start; STOP on the Drive tab; request
  drive         Drive via brain on the simulated wheeled body; request
  drive-moved   the same, and the autopilot's address changes after the STOP
  drive-phone   Drive via brain on the body the page really asks for; request
  home-answer   Home's Start; answer
  drive-answer  Drive via brain on the wheeled body; answer

The page refuses Drive via brain unless the robot server says `mode: teleop`,
and that body has no motor (sim/teleop_robot.py). For the wheeled cases I
change that one word in `/health` on the way to the page, and answer the
page's `/teleop/frame` here. So they show what the start does to a body with
wheels, not a set-up a person can reach today. The page can only ask for the
two model policies there, so the start's `policy` is changed to `frontier`.

The STOP bar shows only while someone holds the robot. For Drive via brain a
second person (this script, as `twin-dpad`) centers the camera until the bar
shows. That moves no wheel. Each row says if the bar showed before that.

    eval "$(python tools/plan_section.py env)"
    python evaluations/twin-ux-3399/Q/late_start.py --cases all --runs 5 --out <file.jsonl>
"""
import argparse
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx
from playwright import sync_api

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
MOVED_CM, MOVED_DEG = 2.0, 2.0
SETTLED_CM, SETTLED_DEG = 0.5, 0.5
STOP_TO_LET_GO_S, WATCH_S = 3.0, 20.0
CODE = "dummy-code-1234"
HDR = {"x-app-secret": CODE, "x-measure": "1"}
CASES = {
    "home": {"via": "home"},
    "drive": {"via": "drive"},
    "drive-moved": {"via": "drive", "moved": True},
    "drive-phone": {"via": "drive", "phone": True},
    "home-answer": {"via": "home", "late": "answer"},
    "drive-answer": {"via": "drive", "late": "answer"},
}
SEED = {"vp_active_tab": "home", "vp_debug_readouts": "0", "vp_drive_via_brain": "1",
        "vp_guide_onboarded": "1", "guidanceMode": "robot", "vp_record_walk": "0",
        "vp_drive_policy": "vision"}


@contextlib.contextmanager
def server(app, port, env, cwd, log):
    env = {**env, "LOGGED_APP": app, "REQUEST_LOG": str(log)}
    with open(log.with_suffix(".out"), "w") as out:
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "logged_app:app", "--app-dir", str(HERE), "--host",
             "127.0.0.1", "--port", str(port), "--log-level", "warning"],
            cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT)
        url = f"http://127.0.0.1:{port}"
        try:
            end = time.monotonic() + 60
            while True:
                if proc.poll() is not None or time.monotonic() > end:
                    raise RuntimeError(f"{app} did not start: {log.with_suffix('.out').read_text()[-1500:]}")
                with contextlib.suppress(httpx.HTTPError):
                    if httpx.get(url + "/health", timeout=1).status_code == 200:
                        break
                time.sleep(0.1)
            yield url
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


class Sampler(threading.Thread):
    """The robot's reading and the search's state, 10 times a second."""

    def __init__(self, robot, brain):
        super().__init__(daemon=True)
        self.robot, self.brain, self.rows, self.failed, self.over = robot, brain, [], 0, threading.Event()

    def run(self):
        with httpx.Client(headers=HDR, timeout=5) as http:
            while not self.over.wait(0.1):
                try:
                    odo = http.get(self.robot + "/odometry").json()
                    pose = http.get(self.robot + "/world/pose").json()
                    at = time.time()
                    search = http.get(self.brain + "/mission/status").json()
                except (httpx.HTTPError, ValueError):
                    self.failed += 1
                    continue
                self.rows.append({
                    "t": at, "path_cm": 100 * odo["distance_m"] if odo.get("usable") else None,
                    "heading": odo.get("heading_deg") if odo.get("usable") else None,
                    "x_m": pose.get("x_m"), "y_m": pose.get("y_m"),
                    "running": search.get("running"), "outcome": search.get("outcome")})


class Holder(threading.Thread):
    """A second person at the robot: centers the camera, moves no wheel."""

    def __init__(self, robot):
        super().__init__(daemon=True)
        self.robot, self.over = robot, threading.Event()

    def run(self):
        while not self.over.wait(0.4):
            with contextlib.suppress(httpx.HTTPError):
                httpx.post(self.robot + "/action", json={"action": "LOOK_CENTER"},
                           headers={**HDR, "x-driver": "twin-dpad"}, timeout=5)


def change(rows, ref):
    """The most the path has grown (cm) and the heading has turned (deg) since `ref`."""
    cm = max((r["path_cm"] - ref["path_cm"] for r in rows), default=0.0)
    deg = max((abs((r["heading"] - ref["heading"] + 180) % 360 - 180) for r in rows), default=0.0)
    return round(cm, 2), round(deg, 2)


def lines(path):
    return [json.loads(x) for x in path.read_text().splitlines()]


class Page:
    def __init__(self, browser, case, robot, brain):
        self.case, self.robot, self.brain = case, robot, brain
        self.sent, self.kept, self.errors = [], [], []
        ctx = self.ctx = browser.new_context(viewport={"width": 390, "height": 844}, permissions=["camera"])
        seed = {**SEED, "vp_server_url": robot, "vp_cfg_server_secret": CODE,
                "vp_brain_url": brain, "vp_cfg_brain_secret": CODE}
        ctx.add_init_script("(() => { const s = %s; for (const k in s) localStorage.setItem(k, s[k]); })()"
                            % json.dumps(seed))
        page = self.page = ctx.new_page()
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.on("request", self._note)
        page.route(brain + "/mission/start", self._start)
        if case["via"] == "drive" and not case.get("phone"):
            page.route(robot + "/health", self._says_phone)
            page.route(robot + "/teleop/frame", lambda r: r.fulfill(
                json={"received": True, "seq": 1}, headers={"access-control-allow-origin": "*"}))
        page.goto(robot, wait_until="load")
        page.wait_for_function("() => !!document.body.dataset.tab")
        if not case.get("phone"):       # a phone body has no wheels, so its D-pad stays off
            page.wait_for_function("() => !document.getElementById('btn-stop').disabled", timeout=15000)

    def _note(self, request):
        path = "/" + request.url.split("/", 3)[-1]
        if request.method == "POST" and path != "/teleop/frame":
            self.sent.append({"t": time.time(), "to": request.url[:-len(path)], "path": path,
                              "body": request.post_data})

    def _says_phone(self, route):
        with contextlib.suppress(sync_api.Error):
            r = route.fetch()
            route.fulfill(response=r, json={**r.json(), "mode": "teleop"})

    def _start(self, route):
        body = json.loads(route.request.post_data)
        if self.case["via"] == "drive":
            body["policy"] = "frontier"
        answer = None
        if self.case.get("late") == "answer":
            answer = route.fetch(post_data=json.dumps(body))
        self.kept.append((route, body, answer))

    def let_go(self):
        for route, body, answer in self.kept:
            if answer is None:
                route.continue_(post_data=json.dumps(body))
            else:
                route.fulfill(response=answer)

    def tap_start(self):
        p = self.page
        if self.case["via"] == "home":
            p.fill("#brain-target", "unicorn")
            p.wait_for_function("() => !document.getElementById('btn-brain-mission').disabled", timeout=15000)
            p.click("#btn-brain-mission")
        else:
            if self.case.get("phone"):      # Home's Start stays off there: wait out the two connects
                p.wait_for_timeout(4000)
            else:
                p.wait_for_function("() => !document.getElementById('btn-brain-mission').disabled", timeout=15000)
            p.click("#tab-btn-record")
            p.evaluate("() => { document.getElementById('guidance-target').value = 'unicorn'; }")
            p.click("#btn-guidance")
        end = time.monotonic() + 30
        while not self.kept:
            if time.monotonic() > end:
                raise RuntimeError("no start went out: " + p.locator("#guide-start-error").inner_text())
            p.wait_for_timeout(50)
        p.wait_for_timeout(1000)

    def tap_stop(self):
        """When STOP was tapped, and if the STOP bar showed with nobody else there."""
        p, bar = self.page, self.page.locator("#btn-stop-bar")
        shown = bar.is_visible()
        if self.case["via"] == "home":
            p.click("#tab-btn-drive")
            at = time.time()
            p.click("#btn-joystick-stop:visible, #btn-stop:visible")   # whichever the Drive tab shows
            return at, shown
        holder = None
        if not shown:
            holder = Holder(self.robot)
            holder.start()
        try:
            bar.wait_for(state="visible", timeout=15000)
        finally:
            if holder:
                holder.over.set()
                holder.join()
        at = time.time()
        bar.click()
        return at, shown

    def move_to(self, url):
        self.page.evaluate(
            "([u, c]) => { document.getElementById('cfg-brain-url').value = u;"
            " document.getElementById('cfg-brain-secret').value = c;"
            " document.getElementById('btn-brain-connect').click(); }", [url, CODE])

    def says(self):
        return self.page.evaluate(
            "() => ({home: document.getElementById('btn-brain-mission').textContent,"
            " record: document.getElementById('btn-guidance').textContent,"
            " stop_bar: document.getElementById('btn-stop-bar').checkVisibility(),"
            " toasts: [...document.querySelectorAll('.toast')].map(t => t.textContent)})")


def one(browser, name, ports):
    case = CASES[name]
    with tempfile.TemporaryDirectory(prefix="late-start-") as tmp:
        tmp = Path(tmp)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC", "AWS"))}
        env.update(PYTHONPATH=str(ROOT), APP_SHARED_SECRET=CODE, ROBOT_URL=f"http://127.0.0.1:{ports[0]}",
                   VISION_URL="http://127.0.0.1:9", VISION_SHARED_SECRET="",
                   AWS_EC2_METADATA_DISABLED="true", INTERVENTION_DIR=str(tmp / "interventions"),
                   MISSION_RECORD_DIR=str(tmp / "missions"), NOGO_DIR=str(tmp / "nogo"))
        if case.get("phone"):
            env.update(ROBOT_MODE="teleop", WORLD_MODE="none")
        with contextlib.ExitStack() as up:
            robot = up.enter_context(server("robot.server:app", ports[0], env, tmp, tmp / "robot.jsonl"))
            brain = up.enter_context(server("control.brain_server:app", ports[1], env, tmp, tmp / "brain.jsonl"))
            other = (up.enter_context(server("control.brain_server:app", ports[2], env, tmp, tmp / "other.jsonl"))
                     if case.get("moved") else None)
            page = Page(browser, case, robot, brain)
            up.callback(page.ctx.close)
            sampler = Sampler(robot, brain)
            sampler.start()
            up.callback(sampler.over.set)
            page.tap_start()
            stopped, bar = page.tap_stop()
            page.page.wait_for_timeout(1000 * STOP_TO_LET_GO_S / 2)
            if other:
                page.move_to(other)
            page.page.wait_for_timeout(1000 * STOP_TO_LET_GO_S / 2)
            let_go = time.time()
            page.let_go()
            page.page.wait_for_timeout(1500)
            soon = page.says()
            page.page.wait_for_timeout(1000 * WATCH_S)
            late, watched = page.says(), time.time()
            sampler.over.set()
            sampler.join()
            httpx.post(brain + "/mission/stop", headers=HDR, timeout=15)
        logs = {k: lines(tmp / f"{k}.jsonl") for k in ("robot", "brain", "other") if (tmp / f"{k}.jsonl").exists()}
    return judge(name, stopped, let_go, watched, bar, soon, late, page, sampler, logs)


def judge(name, stopped, let_go, watched, bar, soon, late, page, sampler, logs):
    rel = lambda t: round(t - stopped, 2)      # noqa: E731 -- seconds after the STOP
    rows = [r for r in sampler.rows if r["t"] <= watched]
    after = [r for r in rows if r["t"] >= let_go]
    acts = [a for a in logs["robot"] if a["path"] == "/action" and a["t"] >= let_go and a["driver"] == "brain"]
    took = [a for a in acts if a.get("reply", {}).get("executed")
            and a["body"].get("action") in ("FORWARD", "REVERSE", "LEFT", "RIGHT")]     # no camera pan
    refused = [a for a in acts if not a.get("reply", {}).get("executed")]
    starts = [s for s in logs["brain"] if s["path"] == "/mission/start"]
    out = {"case": name, "start_accepted": bool(starts and starts[0]["status"] == 200),
           "let_go_s": rel(let_go), "watched_s": rel(watched), "bar_showed_with_nobody_else": bar,
           "search_running_at_end": rows[-1]["running"], "outcome": rows[-1]["outcome"],
           "brain_moves_accepted": len(took), "brain_pans_accepted": len(acts) - len(took) - len(refused),
           "brain_verbs_refused": len(refused),
           "first_brain_move_s": rel(took[0]["t"]) if took else None,
           "samples": len(after), "samples_failed": sampler.failed}
    wheels = rows[0]["path_cm"] is not None
    if wheels:
        ref = [r for r in rows if r["t"] < let_go][-1]
        settled = change([r for r in rows if stopped + 1 <= r["t"] <= let_go],
                         next(r for r in rows if r["t"] >= stopped + 1))
        out["path_cm"], out["turned_deg"] = change(after, ref)
        first = next((r for r in after if change([r], ref)[0] >= MOVED_CM
                      or change([r], ref)[1] >= MOVED_DEG), None)
        out["moved_again"] = first is not None
        out["moved_again_s"] = rel(first["t"]) if first else None
        out["before_let_go"] = settled
        out["pose_at_let_go"] = [ref["x_m"], ref["y_m"], ref["heading"]]
        out["pose_at_end"] = [rows[-1]["x_m"], rows[-1]["y_m"], rows[-1]["heading"]]
    out["void"] = (not out["start_accepted"]
                   or wheels and (settled[0] >= SETTLED_CM or settled[1] >= SETTLED_DEG))
    out["page_soon"], out["page_at_end"], out["page_errors"] = soon, late, page.errors
    out["page_sent"] = [{**s, "t": rel(s["t"])} for s in page.sent]
    out["servers"] = {k: [{**r, "t": rel(r["t"]), "t_answered": rel(r["t_answered"])} for r in v
                          if r["path"] != "/teleop/frame"] for k, v in logs.items()}
    out["frames_after_let_go"] = sum(r["path"] == "/teleop/frame" and r["t"] >= let_go for r in logs["robot"])
    out["track"] = [{**r, "t": rel(r["t"])} for r in rows]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", default="all", help="all, or names with commas")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--out", required=True, help="one JSON line a run, with every request and sample")
    a = ap.parse_args()
    names = list(CASES) if a.cases == "all" else a.cases.split(",")
    ports = [int(os.environ[k]) for k in ("PICAR_ROBOT_PORT", "PICAR_BRAIN_PORT", "PICAR_BODY_PORT")]
    with sync_api.sync_playwright() as p, open(a.out, "a", buffering=1) as out:
        browser = p.chromium.launch(args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])
        for n in range(1, a.runs + 1):
            for name in names:
                row = {"run": n, "at": time.strftime("%Y-%m-%d %H:%M:%S"), **one(browser, name, ports)}
                out.write(json.dumps(row) + "\n")
                print(json.dumps({k: v for k, v in row.items()
                                  if k not in ("page_sent", "servers", "track", "page_soon", "page_at_end")}), flush=True)
        browser.close()


if __name__ == "__main__":
    main()
