# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.452.A's bars (docs/plans/ros-alignment/3.452-goal-lease-outlives-mission.md).

    python evaluations/goal-lease-3452/count.py run ROWS.jsonl --dev DEV_TREE [--part side|alone] [--n N] [--only CELL,..]
    python evaluations/goal-lease-3452/count.py judge ROWS.jsonl

A run: a robot server (`robot.server:app`, `mode: sim`, `WORLD_MODE=ros`) and a brain
(`brain.py`, a real MissionRunner) as processes of their own on the arm's tree, the stub ROS
bridge of `fault.py`, and a relay between brain and robot server that logs, drops or holds
what a cell says. A thread plays nav2's plugin. Every process reads the same monotonic clock.
Part `side` runs side by side, `alone` (bars 4 and 7) one at a time. A run already in ROWS is
not made again. A run whose goal never drove, or that did not set up its cell's case, is void
and made again, at most twice. `judge_check.py` feeds the judge bad rows.
"""
import argparse
import concurrent.futures
import http.client
import importlib.util
import json
import os
import queue
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
_spec = importlib.util.spec_from_file_location("fault_3452", HERE / "fault.py")
fault = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fault)
ALL = fault.ALL

HELD_S, HELD_ANY_S = 0.5, 1.5
# cell: (the bridge's faults at the end, extras, seconds watched after the end)
CELLS = {
    # M146: the mission's first goal, taken by the bridge at once, its answer 1.8 s late.
    "first-late-answer": ({"POST /goal": "drip1.8"}, ("first",), 10),
    "a-hang": (dict.fromkeys(ALL, "hang"), (), 10),
    "a-hang-cancel": ({"DELETE /goal": "hang"}, (), 10),
    "a-hang-marks": (dict.fromkeys(ALL, "hang"), ("marks",), 10),
    "a-slow-marks": (dict.fromkeys(ALL, 1.8), ("marks",), 10),
    "c-spot-lock": (dict.fromkeys(ALL, "hang"), ("marks", "hazards"), 10),
    "c-goal-lock": (dict.fromkeys(ALL, 1.8), ("earlier", "inflight"), 20),
    "b-drip-all-marks": (dict.fromkeys(ALL, "drip"), ("marks",), 22),
    "e-late-accept": ({"POST /goal": 1.8}, ("inflight",), 10),
    "e-lost-answer": ({"POST /goal": "drip14"}, ("inflight",), 22),
    "lost-one": ({}, ("drop1",), 10),
    "lost-all": ({}, ("drop3",), 10),
    "normal": ({}, (), 3),
    "next-live": (dict.fromkeys(ALL, "hang"), ("next",), 0),
    "next-inflight": (dict.fromkeys(ALL, "hang"), ("next", "answer-held"), 0),
    "running": ({}, ("running",), 30),
    "killed": ({"POST /goal": 1.8}, ("killed",), 12),
}
FAULT_CELLS = tuple(list(CELLS)[:10])
PLANTS = {
    # The release put back last: what `end()` did before.
    "release-last": ("control/mission_runner.py", "        self._end_own()\n        with self._lock:\n            self._ending = True",
                     "        self.cancel_own()\n        with self._lock:\n            self._ending = True"),
    "no-retired-ids": ("robot/server.py", 'if retired and key not in lease["retired"]:', "if False:"),
    "cancel-as-before": ("control/mission_runner.py", "        if not retired:\n            self.cancel_own()\n            return\n",
                         "        self.cancel_own()\n        if not retired:\n            return\n"),
}


def plan(n=None):
    """(bar, arm, cell, run) of the count."""
    rows = [(1, "branch", c, i) for c in (*FAULT_CELLS, "lost-one", "lost-all") for i in range(n or 5)]
    rows += [(2, "dev", c, i) for c in FAULT_CELLS for i in range(n or 2)]
    rows += [(3, "release-last", "a-hang", i) for i in range(n or 2)]
    rows += [(3, "no-retired-ids", "e-lost-answer", i) for i in range(n or 2)]
    rows += [(5, "branch", c, i) for c in ("next-live", "next-inflight") for i in range(n or 5)]
    rows += [(5, "cancel-as-before", c, i) for c in ("next-live", "next-inflight") for i in range(n or 2)]
    rows += [(6, "branch", "running", i) for i in range(n or 5)]
    rows += [(10, "branch", "killed", i) for i in range(n or 5)]
    rows += [(10, "dev", "killed", i) for i in range(n or 2)]
    alone = [(4, arm, "normal", i) for i in range(n or 20) for arm in ("dev", "branch")]
    return rows, alone


class Bridge(fault.Bridge):
    """`fault.py`'s, with a log. What hung past `thaw` is dropped, never carried out."""

    def __init__(self):
        super().__init__()
        self.log = []

    def act(self, route, body):
        got = super().act(route, body)
        if route != "GET /slam/pose":
            self.log.append((time.monotonic(), route, (self.goal["x_m"], self.goal["y_m"])
                             if route == "POST /goal" else None))
        return got


class Relay:
    """Between brain and robot server. `log`: [in, out, method, path, lease id, status, answer]."""

    def __init__(self, upstream):
        self.log, self.drops, self.hold = [], 0, None       # hold: (a test, an event)
        self.dropped, self.let_go, self.timed_out = 0, [], 0    # let_go: when a held one went on
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version, disable_nagle_algorithm = "HTTP/1.1", True
            up = None

            def _any(self):
                body = self.rfile.read(int(self.headers.get("content-length") or 0))
                lid, path = self.headers.get("x-lease-id") or "", self.path.split("?")[0]
                row = [time.monotonic(), None, self.command, path, lid, None, None]
                outer.log.append(row)
                if self.command == "DELETE" and path == "/autonomy/heartbeat" and outer.drops > 0:
                    outer.drops -= 1                        # lost on its way there
                    outer.dropped += 1
                    time.sleep(1.0)
                    self.close_connection = True
                    return
                hold = outer.hold
                held = hold and hold[0](self.command, path, lid)

                def wait():
                    if hold[1].wait(9):
                        outer.let_go.append(time.monotonic())
                    else:
                        outer.timed_out += 1
                if held == "request":
                    wait()
                try:
                    if self.up is None:
                        self.up = http.client.HTTPConnection("127.0.0.1", upstream, timeout=60)
                    self.up.request(self.command, self.path, body, {k: v for k, v in self.headers.items()
                                                                    if k.lower() not in ("host", "connection")})
                    r = self.up.getresponse()
                    data = r.read()
                    row[1], row[5] = time.monotonic(), r.status
                    if path.startswith(("/autonomy", "/world/goal")):
                        row[6] = json.loads(data or b"null")
                    if held == "answer" and (row[6] or {}).get("accepted"):     # never a refusal
                        wait()
                    head = f"HTTP/1.1 {r.status} x\r\n" + "".join(
                        f"{k}: {v}\r\n" for k, v in r.getheaders()
                        if k.lower() not in ("transfer-encoding", "content-length", "connection"))
                    self.wfile.write(head.encode() + f"content-length: {len(data)}\r\n\r\n".encode() + data)
                except (OSError, http.client.HTTPException):
                    self.up, self.close_connection = None, True
            do_GET = do_POST = do_PUT = do_DELETE = _any

            def log_message(self, *_a):
                pass

        class S(ThreadingHTTPServer):
            daemon_threads, request_queue_size = True, 128
        self.server = S(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def rows(self, method, path):
        return [r for r in list(self.log) if r[2] == method and r[3] == path]


class Brain:
    def __init__(self, tree, url, log):
        self.p = subprocess.Popen([sys.executable, str(HERE / "brain.py"), str(tree), url], cwd=tree, text=True,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, env=clean_env())
        self.events, self.q = [], queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.wait("ready", 60)

    def _read(self):
        for line in self.p.stdout:
            if line.startswith("{"):
                self.q.put(json.loads(line))

    def say(self, line):
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()

    def wait(self, event, seconds):
        wanted = (event,) if isinstance(event, str) else event
        end = time.monotonic() + seconds
        while True:
            for e in self.events:
                if e["event"] in wanted:
                    self.events.remove(e)
                    return e
                if e["event"] == "error":
                    raise RuntimeError(e["what"])
            try:
                self.events.append(self.q.get(timeout=max(0.01, end - time.monotonic())))
            except queue.Empty:
                raise TimeoutError(f"the brain never said {event!r}") from None


def clean_env(**more):
    drop = ("PICAR_", "ROBOT_", "ROS_", "SIM_", "WORLD_", "BRAIN_", "APP_SHARED")
    return {**{k: v for k, v in os.environ.items() if not k.startswith(drop)}, **more}


def until(cond, seconds, what):
    end = time.monotonic() + seconds
    while not cond():
        if time.monotonic() > end:
            raise TimeoutError(what)
        time.sleep(0.005)


def out_at(rows, lid, end):
    """Was a goal post of `lid` on its way at `end`?"""
    return any(r[4] == lid and r[0] <= end and (r[1] is None or r[1] > end) for r in rows)


def one(tree, cell):
    faults, extras, watch = CELLS[cell]
    bridge, port, done = Bridge(), fault.free_port(), threading.Event()
    log, brain_log = tempfile.TemporaryFile("w+"), tempfile.TemporaryFile("w+")
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "robot.server:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=tree, stdout=log, stderr=log,
        env=clean_env(ROBOT_MODE="sim", WORLD_MODE="ros", SIM_MAP="scaled_house",
                      ROS_BRIDGE_URL=f"http://127.0.0.1:{bridge.server.server_port}"))
    relay = Relay(port)
    url, drives, asked, brain = f"http://127.0.0.1:{port}", [], [], None    # nav2's posts: applied, answered
    side = httpx.Client(base_url=url, timeout=30)
    try:
        def up():
            try:
                return side.get("/health").status_code == 200
            except httpx.HTTPError:
                return False
        until(up, 60, "the robot server never answered")
        brain = Brain(tree, f"http://127.0.0.1:{relay.server.server_port}", brain_log)

        def plugin():
            c = httpx.Client(base_url=url, timeout=5)
            while not done.wait(0.05 if bridge.goal else 0.005):    # 20 Hz, at once for a new goal
                if bridge.goal is None:
                    continue
                try:
                    got = c.post("/wheels", json={"left_rad_s": -1.0, "right_rad_s": 1.0},
                                 headers={"x-driver": "ros"}).json().get("applied") or {}
                except httpx.HTTPError:
                    continue
                asked.append(time.monotonic())
                if any(abs(v or 0) > 0 for v in got.values() if isinstance(v, (int, float))):
                    drives.append(time.monotonic())
        threading.Thread(target=plugin, daemon=True).start()

        first_in_flight = {"first", "answer-held", "killed"} & set(extras)
        thaw = threading.Event()
        if "answer-held" in extras:     # the robot server takes the goal; its answer is held
            relay.hold = (lambda m, p, lid: "answer" if (m, p) == ("POST", "/world/goal") else None, thaw)
        if {"first", "killed"} & set(extras):
            bridge.faults = dict(faults)
        brain.say("mission-on" if "running" in extras else "mission")
        old = brain.wait("started", 20)["lease"]
        if first_in_flight:
            until(lambda: bridge.posting is not None, 40, "VOID no goal was ever posted")
            if "answer-held" in extras:
                until(lambda: any(r[6] and r[6].get("accepted") for r in relay.rows("POST", "/world/goal")), 10,
                      "the robot server never took the goal")
            time.sleep(0.3)
            assert drives or "killed" in extras, "VOID the goal never drove"
        else:
            brain.wait("goal", 40)
            time.sleep(0.6)
            assert drives, "VOID the goal never drove"
        if "killed" in extras:
            brain.p.kill()
            end = time.monotonic()
            until(lambda: bridge.goal is not None, 10, "VOID the bridge never took the goal")
            taken = time.monotonic()
            time.sleep(watch)
            h = side.get("/health").json()
            after = len([d for d in asked if d >= taken])
            assert after, "VOID nav2 never asked to drive the goal"
            return {"asked_after_taken": after, "taken_after_kill_s": taken - end, "driven_after_taken_s": max([d - taken for d in drives], default=0.0),
                    "last_drive_after_kill_s": max(drives) - end if drives else None,
                    "goal_live": bridge.goal is not None, "lapses": h["goal_lease"]["lapses"], "latch": h["autonomy_latch"]}
        if "running" in extras:
            time.sleep(12)
            home, live = time.monotonic(), bridge.goal is not None
            driven = [d for d in drives if d <= home] + [home]
            brain.say("home")
            state = brain.wait("home", 10)["state"]
            n = len([r for r in relay.rows("POST", "/world/goal") if r[6] and r[6].get("accepted")])
            until(lambda: len([r for r in relay.rows("POST", "/world/goal") if r[6] and r[6].get("accepted")]) > n,
                  40, "the trip home sent no goal")
            time.sleep(max(3.0, watch - 12))
            heard = [r[1] for r in relay.rows("POST", "/autonomy/heartbeat") if r[5] == 200]
            goals = [r[6].get("leased") for r in relay.rows("POST", "/world/goal") if r[6] and r[6].get("accepted")]
            return {"live_at_home": live, "longest_drive_gap_s": max(b - a for a, b in zip(driven, driven[1:])),
                    "return": state, "watched_s": heard[-1] - heard[0],
                    "longest_gap_s": max(b - a for a, b in zip(heard, heard[1:])),
                    "releases": len(relay.rows("DELETE", "/autonomy/heartbeat")), "goals_leased": goals,
                    "lapses": side.get("/health").json()["goal_lease"]["lapses"]}

        if "marks" in extras:
            spots = [{"x_m": 3.0, "y_m": 3.0, "r_m": 0.1, "ttl_s": 300}]
            assert side.put("/world/hazards", json={"map_id": None, "spots": spots}).json()["accepted"]
        if "earlier" in extras:         # an earlier navigator's goal, whose ending loop has the lock
            who = {"x-driver": "brain", "x-lease-id": "earlier"}
            side.post("/autonomy/heartbeat", headers=who)
            assert side.post("/world/goal", json={"x_m": 1.5, "y_m": 1.5}, headers=who).json()["leased"]
        bridge.faults = dict(faults)
        if "hazards" in extras:
            threading.Thread(target=lambda: side.put("/world/hazards", json={"map_id": None, "spots": spots}),
                             daemon=True).start()
            time.sleep(0.2)
        if "earlier" in extras:
            side.delete("/autonomy/heartbeat", headers=who)
            time.sleep(0.3)
        if "inflight" in extras:
            brain.say("extra 2.0 1.0")
            time.sleep(0.3)
        relay.drops = next((int(x[4:]) for x in extras if x.startswith("drop")), 0)
        if cell == "next-live":
            relay.hold = (lambda m, p, lid: "request" if p == "/world/goal" and lid == old else None, thaw)
        brain.say("stop")
        end = brain.wait("ended", 30)["at_end"]

        if "next" in extras:
            threading.Timer(1.0, lambda: (bridge.over.set(), bridge.faults.clear())).start()
            refused = 0
            if "answer-held" in extras:
                relay.hold = None       # the old goal's answer waits on `thaw` all the same
            brain.say("mission")
            while True:                 # refused while the old goal is live: started again, as a person would
                new = brain.wait("started", 20)["lease"]
                got = brain.wait(("goal", "over"), 8)
                if got["event"] == "goal":
                    break
                refused += 1
                assert refused < 20, f"the next mission never drove: {got}"
                time.sleep(0.3)
                brain.say("mission")
            taken = time.monotonic()
            thaw.set()                  # now the old navigator's late traffic goes on
            time.sleep(5.0)
            assert not relay.timed_out, "VOID the relay let the held traffic go by its own limit"
            mine = [r for r in relay.rows("POST", "/world/goal") if r[4] == new and r[6] and r[6].get("accepted")]
            places = [xy for _t, r, xy in bridge.log if r == "POST /goal"]
            return {"same_place": max(abs(a - b) for a, b in zip(places[0], places[-1])) < 0.05,
                    "let_go": len(relay.let_go),
                    "let_go_after_taken_s": min(relay.let_go) - taken if relay.let_go else None,
                    "starts_refused": refused, "leased": mine[-1][6].get("leased"), "goal_live": bridge.goal is not None,
                    "cancels_after": len([r for r in bridge.log if r[1] == "DELETE /goal" and r[0] > taken - 0.05]),
                    "lapses": side.get("/health").json()["goal_lease"]["lapses"]}

        time.sleep(max(0.0, end + watch - time.monotonic()))
        live = bridge.goal is not None
        over = [r[0] for r in list(relay.log) if r[2:4] == ["DELETE", "/autonomy/heartbeat"] and r[5] == 200]
        h = side.get("/health").json()
        lapse = h["goal_lease"]["last_lapse"]
        ended = [r[1] - end for r in relay.rows("DELETE", "/autonomy/heartbeat") if r[1]]
        if not ended and lapse:
            ended = [lapse["at"] - end]
        goal_posts = [t for t, r, _ in bridge.log if r == "POST /goal"]
        clears = [t for t, r, _ in bridge.log if r == "POST /nav/keepout" and t > end]
        out = out_at(relay.rows("POST", "/world/goal"), old, end)
        assert out or not {"inflight", "first"} & set(extras), "VOID no goal post was out at the end"
        stops = [r[0] - end for r in relay.rows("POST", "/stop") if r[0] >= end]
        return {"lease_over_s": min(ended) if ended else None, "releases": len(over),
                "post_out_at_end": out, "dropped": relay.dropped,
                "last_drive_s": max(d - end for d in drives), "goal_live": live,
                "canceled": any(r == "DELETE /goal" and t > end - 0.5 for t, r, _ in bridge.log),
                "clear_last": bool(clears) and clears[-1] > goal_posts[-1], "stop_at_s": stops[0] if stops else None,
                "lapses": h["goal_lease"]["lapses"], "latch": h["autonomy_latch"], "watched_s": watch}
    except Exception:
        for f, name in ((log, "robot"), (brain_log, "brain")):
            f.seek(0)
            print(f"--- {cell} {name}\n" + f.read()[-1500:], file=sys.stderr)
        raise
    finally:
        done.set()
        bridge.over.set()
        for p in (server, brain and brain.p):
            if p:
                p.kill()
                p.wait()
        relay.server.shutdown()
        bridge.server.shutdown()


def made(trees, key):
    bar, arm, cell, i = key
    voids = 0
    while True:
        try:
            got = one(trees[arm], cell)
            break
        except Exception as e:  # noqa: BLE001 -- a run that broke is a row, never lost
            void = str(e).startswith("VOID")
            if void and voids < 2:
                voids += 1
                continue
            got = {"void" if void else "broken": f"{type(e).__name__}: {e}"}
            break
    got = {k: round(v, 3) if isinstance(v, float) else v for k, v in got.items()}
    return {"bar": bar, "arm": arm, "cell": cell, "run": i, "voids": voids, **got}


def trees_for(dev, scratch):
    """The plants: the branch's code copied, one fault in each; the rest of the tree linked."""
    trees = {"branch": REPO, "dev": Path(dev).resolve()}
    for name, (f, a, b) in PLANTS.items():
        at = trees[name] = Path(scratch) / name
        at.mkdir()
        for d in ("robot", "control"):
            shutil.copytree(REPO / d, at / d, ignore=shutil.ignore_patterns("__pycache__"))
        for other in REPO.iterdir():
            if other.name not in ("robot", "control", ".git", ".claude"):
                (at / other.name).symlink_to(other)
        text = (at / f).read_text()
        assert text.count(a) == 1, name
        (at / f).write_text(text.replace(a, b))
    return trees


def held(r):
    """Nav2's last wheel post applied as motion, or the end of the lease, whichever is later."""
    return None if r.get("lease_over_s") is None else max(r["lease_over_s"], r["last_drive_s"])


def case(r):
    """Did the run set up its cell's case? (`one` voids a run that did not; the judge asks again.)"""
    extras = CELLS[r["cell"]][1]
    if {"inflight", "first"} & set(extras) and not r["post_out_at_end"]:
        return False
    return r["dropped"] == {"lost-one": 1, "lost-all": 3}.get(r["cell"], 0)


def judge(rows, want):
    at = {(r["bar"], r["arm"], r["cell"], r["run"]): r for r in rows}
    missing = [k for k in want if k not in at]
    bad = [k for k, r in at.items() if "void" in r or "broken" in r]
    ok = {}

    def of(bar, *arms):
        return [r for r in rows if r["bar"] == bar and r["arm"] in arms and "void" not in r and "broken" not in r]
    b1 = of(1, "branch")
    quiet = lambda r: r["lapses"] == 0 and r["latch"] is None  # noqa: E731

    def bar1(r):
        return (case(r) and held(r) is not None and held(r) <= (HELD_ANY_S if r["cell"].startswith("lost") else HELD_S)
                and (r["cell"] == "lost-all" or quiet(r)))
    ok[1] = bool(b1) and all(map(bar1, b1))
    ok[2] = bool(of(2, "dev")) and all(case(r) and r["last_drive_s"] > HELD_S for r in of(2, "dev"))
    p = of(3, "release-last", "no-retired-ids")
    # Without its retired ids the robot server takes the late goal, and the next wake lapses it: nav2
    # may or may not post in those 50 ms, but a mission that ended well always leaves a lapse and a latch.
    ok[3] = bool(p) and all(case(r) and held(r) is not None and (held(r) > HELD_S or (
        r["arm"] == "no-retired-ids" and r["lapses"] == 1 and (r["latch"] or {}).get("lapsed") is True)) for r in p)
    dev, mine = of(4, "dev"), of(4, "branch")
    if dev and mine and all(held(r) is not None and r["stop_at_s"] is not None for r in dev + mine):
        ok[4] = (statistics.median(map(held, mine)) <= statistics.median(map(held, dev)) + 0.05
                 and max(map(held, mine)) <= HELD_S and all(r["canceled"] and not r["goal_live"] and quiet(r) for r in mine))
        ok[7] = (statistics.median(r["stop_at_s"] for r in mine)
                 <= statistics.median(r["stop_at_s"] for r in dev) + 0.02)
    b5, red = of(5, "branch"), of(5, "cancel-as-before")
    def late(r):    # the old navigator's traffic went on after the new goal; the branch's live half sends none
        return (r["let_go"] > 0 and r["let_go_after_taken_s"] >= 0
                or r["let_go"] == 0 and (r["arm"], r["cell"]) == ("branch", "next-live"))
    ok[5] = (bool(b5) and all(map(late, b5 + red)) and all(r["leased"] and r["goal_live"] and not r["cancels_after"] and r["same_place"] for r in b5)
             and bool(red) and all(not r["goal_live"] for r in red))
    b6 = of(6, "branch")
    ok[6] = bool(b6) and all(r["longest_gap_s"] <= 1.0 and r["lapses"] == 0 and r["releases"] == 0 and r["watched_s"] >= 29
                             and r["live_at_home"] and r["longest_drive_gap_s"] <= 1.0
                             and r["return"] == "returning" and all(r["goals_leased"]) for r in b6)
    b8 = [r for r in b1 if r["cell"] == "a-slow-marks"]
    ok[8] = bool(b8) and all(r["clear_last"] for r in b8)
    k, kd = of(10, "branch"), of(10, "dev")
    ok[10] = (bool(k) and all(r["asked_after_taken"] > 0 and r["driven_after_taken_s"] <= 0.5 and not r["goal_live"] and r["lapses"] == 1 for r in k)
              and bool(kd) and all(r["goal_live"] and r["driven_after_taken_s"] > 0.5 for r in kd))
    return ok, missing, bad


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=("run", "judge"))
    p.add_argument("rows", type=Path)
    p.add_argument("--dev")
    p.add_argument("--part", choices=("side", "alone"))
    p.add_argument("--lanes", type=int, default=6)
    p.add_argument("--n", type=int, help="trial: this many runs of each cell")
    p.add_argument("--only", help="trial: these cells, on the branch")
    a = p.parse_args()
    side_rows, alone_rows = plan(a.n)
    have = [json.loads(x) for x in a.rows.read_text().splitlines()] if a.rows.exists() else []
    if a.what == "judge":
        ok, missing, bad = judge(have, side_rows + alone_rows)
        for r in have:
            print(r["bar"], r["arm"], r["cell"], r["run"], "held", held(r) if "last_drive_s" in r else "-",
                  {k: v for k, v in r.items() if k not in ("bar", "arm", "cell", "run")})
        print("voids made again:", {f"{r['arm']} {r['cell']} {r['run']}": r["voids"] for r in have if r["voids"]} or "none")
        print("bars:", ok, "\nmissing:", len(missing), missing[:5], "\nvoid or broken:", bad)
        sys.exit(0 if all(ok.values()) and len(ok) == 9 and not missing and not bad else 1)
    if a.only:
        side_rows, alone_rows = [(0, "branch", c, i) for c in a.only.split(",") for i in range(a.n or 1)], []
    keys = {(r["bar"], r["arm"], r["cell"], r["run"]) for r in have}
    with tempfile.TemporaryDirectory() as scratch, a.rows.open("a") as out:
        trees = trees_for(a.dev, scratch)
        for part, rows, lanes in (("side", side_rows, a.lanes), ("alone", alone_rows, 1)):
            if a.part not in (None, part):
                continue
            todo = sorted((k for k in rows if k not in keys), key=lambda k: -CELLS[k[2]][2] if part == "side" else 0)
            with concurrent.futures.ThreadPoolExecutor(lanes) as pool:
                for f in concurrent.futures.as_completed([pool.submit(made, trees, k) for k in todo]):
                    out.write(json.dumps(f.result()) + "\n")
                    out.flush()
