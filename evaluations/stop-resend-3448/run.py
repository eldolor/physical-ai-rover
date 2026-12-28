# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448: a Stop, or the put-back of one, whose robot server does not answer, through
a real uvicorn brain over a real robot server (`mode: sim`), and what a person sees.

    python evaluations/stop-resend-3448/run.py OUT.json --cells relatch,idle,running,board
        [--modes drop,frozen,slow] [--back 3,13] [--n 2] [--lanes 6] [--repo TREE]

Modes: `drop`, what arrives is never handled (3.445's silent_robot.py: a link that is
down); `frozen`, the robot server's process is stopped (SIGSTOP) and handles what is
queued when it goes on; `slow`, every request waits 2 s and is then handled.
`--back`: seconds from the silence to the end of it.
`relatch`: a person's Stop is latched, a start lifts it and fails after its build.
`idle`: a Stop on a brain that has run no mission. `running`: a Stop 50 ms into the
silence, on a mission whose wheels turn; a second Stop once the robot server is back.
`board`: `running` on the fake motor board (sim/fake_esp32.py), whose wheels keep real
time: when they stand, and what stopped them.
Every run has two processes of its own.
"""
import argparse
import concurrent.futures
import importlib.util
import json
import signal
import sys
import threading
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
_spec = importlib.util.spec_from_file_location("run_3445", REPO / "evaluations/start-reads-3445/run.py")
reads = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(reads)
gap = reads.gap

AFTER_S = 3.0           # watched after the robot server is back
SLOW_S = "2"


class Stack(gap.Stack):
    def __init__(self, tree, at, mode):
        self.mode = mode
        super().__init__(at, (tree,))

    def _serve(self, app, port, tree, env):
        if app == "slow_robot:app":
            app, env = "silent_robot:app", {**env, "SAMPLE": "1", "SLOW_S": SLOW_S if self.mode == "slow" else "0"}
        self.procs.append(gap.subprocess.Popen(
            [sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port),
             "--log-level", "warning", *gap.old.run_sh_limit()], cwd=tree,
            env={**env, "PYTHONPATH": f"{tree}:{reads.HERE}:{gap.HERE}:{gap.OLD}"}, stdout=self.log,
            stderr=gap.subprocess.STDOUT))

    def silence(self, back_s):
        """From now, for `back_s`; its end is on a timer, whatever the run waits for."""
        self.t_silent = time.time()
        if self.mode == "drop":
            (self.root / "silent").write_text("all")
        elif self.mode == "frozen":
            self.procs[0].send_signal(signal.SIGSTOP)
        else:
            self.flag("armed")
        self.timer = threading.Timer(back_s, self.back)
        self.timer.start()

    def back(self):
        self.t_back = time.time()
        if self.mode == "drop":
            (self.root / "silent").unlink(missing_ok=True)
        elif self.mode == "frozen":
            self.procs[0].send_signal(signal.SIGCONT)
        else:
            self.flag("armed", False)

    def came(self, path, since, until=None):
        """When the brain's requests of that path reached the robot server: handled, dropped."""
        ok = lambda p: p["path"] == path and p["t"] >= since and (until is None or p["t"] < until)  # noqa: E731
        return ([p["t"] for p in self.posts() if ok(p)],
                [p["t"] for p in gap.old.json_rows(self.root / "unanswered") if ok(p)])

    def close(self):
        if getattr(self, "timer", None) is not None:
            self.timer.cancel()
        super().close()


class BoardStack(Stack):
    """The same over the Rover's fake motor board (3.36): the body in programs of its
    own, in real time, so a frozen robot server leaves the wheels to the board."""

    def __init__(self, tree, at, mode):
        self.extra = []
        super().__init__(tree, at, mode)

    def _serve(self, app, port, tree, env):
        if app == "slow_robot:app":
            shm, ports = f"picar3448_{port}", [gap.free_port() for _ in range(3)]
            for name, p in zip(("body", "sensor", "sensor"), ports):
                self.extra.append(gap.subprocess.Popen(
                    [sys.executable, "-m", "uvicorn", f"sim.{name}_server:app", "--host", "127.0.0.1",
                     "--port", str(p), "--log-level", "warning"], cwd=tree,
                    env={**env, "SIM_BODY_SHM": shm, "SIM_MAP": "scaled_house"},
                    stdout=self.log, stderr=gap.subprocess.STDOUT))
            self.body, *sensors = [f"http://127.0.0.1:{p}" for p in ports]
            env = {**env, "ROBOT_MODE": "hardware", "WORLD_MODE": "none", "SIM_MOTOR_BOARD": "fake",
                   "PICAR_INSECURE": "1",      # a fake board on loopback, no real motors
                   "SIM_BODY_URL": self.body, "SIM_SENSORS_URL": ",".join(sensors)}
        super()._serve(app, port, tree, env)

    def setpoints(self, t):
        """The board's own wheel commands, s after `t` (wall clock)."""
        ahead = time.time() - time.monotonic()
        return [[round(r["t"] + ahead - t, 3), r["left"], r["right"], r["cause"]]
                for r in httpx.get(self.body + "/board/setpoints").json()]

    def turning(self):
        rows = httpx.get(self.body + "/board/setpoints").json()
        return bool(rows and (rows[-1]["left"] or rows[-1]["right"]))

    def close(self):
        super().close()
        for p in self.extra:
            p.kill()
            p.wait()


class Watch:
    """`/health` and `/mission/status` of the brain asked every 0.1 s: the longest answer."""

    def __init__(self, url):
        self.worst, self._over = {}, threading.Event()
        self._threads = [threading.Thread(target=self._ask, args=(url, p), daemon=True)
                         for p in ("/health", "/mission/status")]
        for t in self._threads:
            t.start()

    def _ask(self, url, path):
        with httpx.Client(base_url=url, timeout=60) as c:
            while not self._over.is_set():
                t = time.time()
                c.get(path)
                self.worst[path] = max(self.worst.get(path, 0.0), round(time.time() - t, 3))
                time.sleep(0.1)

    def end(self):
        self._over.set()
        for t in self._threads:
            t.join(60)
        return self.worst


def answer_of(r):
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    s = body.get("status") or {}
    return {"code": r.status_code, "stopped": body.get("stopped"), "robot_answered": body.get("robot_answered"),
            "detail": body.get("detail") or (r.text[:120] if r.status_code != 200 else None),
            "outcome": s.get("outcome"), "tail": (s.get("log_tail") or [None])[-1]}


def rel(ts, t0):
    return [round(t - t0, 3) for t in ts]


def settle(stack):
    stack.timer.join()
    time.sleep(AFTER_S)


def relatch_run(tree, mode, back_s, pool):
    stack = Stack(tree, "record", mode)
    try:
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c, \
                httpx.Client(base_url=stack.brains[0], timeout=60) as c2:
            stack.person_stop()
            stack.flag("fail")
            first = stack.held_start(c, pool)
            lifted = stack.latch() is None
            stack.silence(back_s)
            t = stack.t_silent
            stack.flag("hold", False)
            r = first.result(60)
            out = {"lifted": lifted, "start": r.status_code, "start_s": round(time.time() - t, 2)}
            settle(stack)
            out["latch"], out["back_at"] = stack.latch(), round(stack.t_back - t, 2)
            for path in ("/autonomy/relatch", "/autonomy/void"):
                out[path[10:]] = [rel(x, t) for x in stack.came(path, t)]
            stack.flag("fail", False)
            # A start with no mark, as a script or a schedule sends: a standing Stop refuses it.
            r = c2.post("/mission/start", json=gap.MISSION)
            out["unmarked_start"] = r.status_code
            stack.end(c2)
            stack.person_stop()
            out["next"], out["next_moved"] = stack.fresh_start(c2)
            return out
    finally:
        stack.close()


def idle_run(tree, mode, back_s, _pool):
    stack = Stack(tree, None, mode)
    try:
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
            watch = Watch(stack.brains[0])
            stack.silence(back_s)
            time.sleep(0.05)
            t = time.time()
            r = c.post("/mission/stop")
            out = {"stop": answer_of(r), "stop_s": round(time.time() - t, 2)}
            settle(stack)
            out["worst"] = watch.end()
            out["stops_handled"], out["stops_dropped"] = (rel(x, t) for x in stack.came("/stop", t))
            out["latch"] = stack.latch()
            out["next"], out["next_moved"] = stack.fresh_start(c)
            return out
    finally:
        stack.close()


def running_run(tree, mode, back_s, _pool):
    stack = Stack(tree, None, mode)
    try:
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
            moving = lambda: (gap.old.json_rows(stack.root / "motion") or [{}])[-1].get("moving")  # noqa: E731
            stack.start(c).raise_for_status()
            gap.until(moving, gap.MOVES_S, "it never moved")
            watch = Watch(stack.brains[0])
            time.sleep(0.15)
            gap.until(moving, gap.MOVES_S, "it never moved again")
            stack.silence(back_s)
            time.sleep(0.05)
            t = time.time()
            r = c.post("/mission/stop")
            answered = time.time()
            out = {"stop": answer_of(r), "stop_s": round(answered - t, 2)}
            settle(stack)
            out["worst"] = watch.end()
            handled, dropped = stack.came("/stop", t)
            out["stops_handled"], out["stops_dropped"] = rel(handled, t), rel(dropped, t)
            out["back_at"] = round(stack.t_back - t, 2)
            motion = [m for m in gap.old.json_rows(stack.root / "motion")]
            out["wheels"] = [[round(m["t"] - t, 2), m["moving"]] for m in motion if m["t"] >= t]
            before = [m["moving"] for m in motion if m["t"] < t]
            out["turning_at_stop"] = bool(before and before[-1])
            out["moves_after"] = rel([m["t"] for m in stack.moves(t)], t)
            out["latch"] = stack.latch()
            t2 = time.time()
            again = answer_of(c.post("/mission/stop"))
            out["again"], out["again_sent"] = again["code"], len(stack.came("/stop", t2)[0])
            out["next"], out["next_moved"] = stack.fresh_start(c)
            return out
    finally:
        stack.close()


def board_run(tree, mode, back_s, _pool):
    """When the wheels stand with the `/stop` lost: a mission on the fake board, a Stop
    50 ms into the silence, and the board's own wheel commands after it."""
    stack = BoardStack(tree, None, mode)
    try:
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
            stack.start(c).raise_for_status()
            time.sleep(3)
            gap.until(stack.turning, gap.MOVES_S, "it never moved")
            stack.silence(back_s)
            time.sleep(0.05)
            t = time.time()
            out = {"stop": answer_of(c.post("/mission/stop")), "stop_s": round(time.time() - t, 2)}
            settle(stack)
            rows = stack.setpoints(t)
            before = [r for r in rows if r[0] < 0]
            out["turning_at_stop"] = bool(before and (before[-1][1] or before[-1][2]))
            out["after"] = [r for r in rows if r[0] >= 0]
            turns = [r for r in rows if r[1] or r[2]]
            still = [r for r in rows if r[0] > turns[-1][0]]
            out["still_at"], out["cause"] = (still[0][0], still[0][3]) if still else (None, None)
            runs, on = [], None
            for r in rows:
                if r[1] or r[2]:
                    on = r[0] if on is None else on
                elif on is not None:
                    runs.append(round(r[0] - on, 2))
                    on = None
            out["wheel_runs"] = runs
            out["back_at"] = round(stack.t_back - t, 2)
            out["stops_handled"], out["stops_dropped"] = (rel(x, t) for x in stack.came("/stop", t))
            return out
    finally:
        stack.close()


CELLS = {"board": board_run, "relatch": relatch_run, "idle": idle_run, "running": running_run}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--cells", default=",".join(CELLS))
    ap.add_argument("--modes", default="drop,frozen,slow")
    ap.add_argument("--back", default="3,13")
    ap.add_argument("--n", type=int, default=1)
    ap.add_argument("--lanes", type=int, default=6)
    ap.add_argument("--repo", default=str(REPO))
    a = ap.parse_args()
    code = reads.code_of(a.repo)
    jobs = [(cell, mode, float(b)) for _ in range(a.n) for cell in a.cells.split(",")
            for mode in a.modes.split(",") for b in a.back.split(",")]
    lock, got = threading.Lock(), []

    def one(job):
        cell, mode, back_s = job
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            try:
                row = CELLS[cell](a.repo, mode, back_s, pool)
            except Exception as e:  # noqa: BLE001 -- a run that broke is a row, not a hole
                row = {"error": repr(e)}
        row = {"cell": cell, "mode": mode, "back_s": back_s, "code": code, **row}
        with lock:
            got.append(row)
            print(json.dumps(row), flush=True)

    with concurrent.futures.ThreadPoolExecutor(a.lanes) as lanes:
        list(lanes.map(one, jobs))
    Path(a.out).write_text("[\n" + ",\n".join(json.dumps(r) for r in got) + "\n]\n")


if __name__ == "__main__":
    main()
