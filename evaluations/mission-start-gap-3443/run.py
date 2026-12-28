# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.443: a start held in each await between its build and its runner's being in,
through a real uvicorn brain over a real robot server (`mode: sim`).

    python evaluations/mission-start-gap-3443/run.py OUT.json --cells second,stop,fail,signal,race
        [--n 20] [--awaits pose] [--fresh] [--repo TREE]          (the tree whose brain is judged; this one by default)
    python evaluations/mission-start-gap-3443/run.py OUT.json --time DEV_TREE [--n 100]

`second`: a second start while the first is held. `stop`: a Stop while it is held,
with a person's Stop latched before the start; then a fresh start. `fail`: the start
raises at the await, the same latch; then a fresh start. `signal`: SIGTERM while it is held,
the same latch, two processes of its own a run. `race`: nothing held, a Stop at a
random moment after the start took its slot.
`--time`: the wall time of `POST /mission/start`, nothing held, two brains (the dev
tree's and this one's) in turn over one robot server; run it alone on the machine.
The robot server's own log of each POST (3.434's slow_robot.py) is what says "moved".
"""
import argparse
import concurrent.futures
import json
import os
import random
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
OLD = REPO / "evaluations" / "restart-after-end-3434"
sys.path[:0] = [str(REPO), str(OLD)]
from tests.ports import free_port  # noqa: E402

import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("run_3434", OLD / "run.py")
old = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(old)

AWAITS = ("pose", "zones", "record")
PERSON = "twin-dpad"
MISSION = {"target_object": "red backpack", "policy": "frontier", "max_steps": 100000,
           "mission_time_limit_s": 600}
QUIET_S = 1.0           # how long nothing may move after the start's answer
MOVES_S = 15.0          # a fresh start's first move, waited for


def until(what, limit_s, why):
    end = time.monotonic() + limit_s
    while not what():
        assert time.monotonic() < end, why
        time.sleep(0.003)


class Stack:
    """A robot server and one brain (or two) over it."""

    stop_mark = None        # 3.399.R: read just after `person_stop()`, sent with the starts that follow

    def __init__(self, at=None, trees=(REPO,)):
        self.root = Path(tempfile.mkdtemp(prefix="r3443-"))
        self.log = open(self.root / "log", "w")
        self.procs, self.brains = [], []
        base = {k: v for k, v in os.environ.items() if not k.startswith(("PICAR_", "ROBOT_", "ROS_"))}
        base.update(MAP_HOLD_S="0", RUN_DIR=str(self.root), NOGO_DIR=str(self.root / "nogo"))
        if at:
            base["HOLD_AT"] = at
        try:
            port = free_port()
            self.robot = f"http://127.0.0.1:{port}"
            self._serve("slow_robot:app", port, REPO, base)
            for i, tree in enumerate(trees):
                port = free_port()
                env = old.brain_env(base, self.root / f"b{i}", self.robot)
                self._serve("gap_brain:app", port, Path(tree), env)
                self.brains.append(f"http://127.0.0.1:{port}")
            for url, proc in zip([self.robot, *self.brains], self.procs):
                old.up(url, proc)
        except BaseException:
            self.close()
            raise

    def _serve(self, app, port, tree, env):
        self.procs.append(subprocess.Popen(
            [sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port),
             "--log-level", "warning"], cwd=tree,
            env={**env, "PYTHONPATH": f"{tree}:{HERE}:{OLD}"}, stdout=self.log,
            stderr=subprocess.STDOUT))

    def flag(self, name, on=True):
        (self.root / name).touch() if on else (self.root / name).unlink(missing_ok=True)

    def posts(self):
        return [p for p in old.json_rows(self.root / "posts")
                if p["ev"] == "in" and p["driver"] != PERSON]

    def moves(self, since=0.0):
        """Every command to the body, the camera's too, and every nav2 goal."""
        return [p for p in self.posts() if p["path"] in old.MOTION and p["t"] >= since]

    def lifts(self, since):
        """What the brain asked of the person's Stop, in order."""
        return [p["path"].rsplit("/", 1)[1] for p in self.posts()
                if p["t"] >= since and p["path"] in ("/autonomy/resume", "/autonomy/relatch")]

    def start(self, c):
        mark = {"stop_mark": self.stop_mark} if self.stop_mark else {}
        return c.post("/mission/start", json={**MISSION, **mark})

    def held_start(self, c, pool):
        for name in ("held", "taken"):
            self.flag(name, False)
        self.flag("hold")
        first = pool.submit(self.start, c)
        until((self.root / "held").exists, 30, "no start was held")
        return first

    def person_stop(self):
        r = httpx.post(self.robot + "/stop", headers={"x-driver": PERSON})
        r.raise_for_status()
        self.stop_mark = r.json().get("stop_mark")

    def latch(self):
        got = httpx.get(self.robot + "/health", timeout=5).json()["autonomy_latch"]
        return got and got.get("by")

    def end(self, c):
        """The mission stopped and closed, for the next run."""
        c.post("/mission/stop").raise_for_status()
        until(lambda: not c.get("/mission/status").json()["running"], 20, "it never ended")

    def fresh_start(self, c):
        """(its answer, whether it moved the robot)."""
        since = time.time()
        r = self.start(c)
        moved = False
        if r.status_code == 200:
            try:
                until(lambda: self.moves(since), MOVES_S, "")
                moved = True
            except AssertionError:
                pass
        self.end(c)
        return r.status_code, moved

    def close(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()
        self.log.close()


def runs_of(log_path, since):
    return log_path.read_text()[since:].count("mission started: ")


def one_run(stack, cell, pool):
    log = stack.root / "log"
    with httpx.Client(base_url=stack.brains[0], timeout=60) as c, \
            httpx.Client(base_url=stack.brains[0], timeout=60) as c2:
        mark, t0, out = log.stat().st_size, time.time(), {}
        if cell in ("stop", "race", "fail"):
            stack.person_stop()
        if cell == "fail":
            stack.flag("fail")
        if cell == "race":
            stack.flag("taken", False)
            first = pool.submit(stack.start, c)
            until((stack.root / "taken").exists, 30, "no start took the slot")
            delay = random.uniform(0, 0.08)
            time.sleep(delay)
            out["delay_s"] = round(delay, 3)
        else:
            first = stack.held_start(c, pool)
        if cell == "second":
            # Answered while the first is held; on dev it can wait behind it.
            second = pool.submit(stack.start, c2)
            concurrent.futures.wait([second], timeout=1.0)
            out["second_while_held"] = second.done()
        elif cell in ("stop", "race"):
            out["stop"] = c2.post("/mission/stop").status_code
        t_stop = time.time()
        stack.flag("hold", False)
        answer = first.result(60)
        out["first"] = answer.status_code
        if answer.status_code == 409:
            out["detail"] = answer.json()["detail"]
        out["answered_s"] = round(time.time() - t0, 3)
        if cell == "second":
            out["second"] = second.result(60).status_code
            until(lambda: stack.moves(t0), MOVES_S, "the winner never moved")
            time.sleep(0.3)
            out["missions"] = runs_of(log, mark)
        else:
            time.sleep(QUIET_S)
            out["moves"] = len(stack.moves(t_stop if cell == "race" else t0))
            out["missions"] = runs_of(log, mark)
            out["latch"] = stack.latch()
            out["lifts"] = stack.lifts(t0)
        out["running"] = c2.get("/mission/status").json()["running"]
        stack.flag("fail", False)
        if cell == "second" or out["running"]:
            stack.end(c2)
        if cell != "second":
            out["next"], out["next_moved"] = stack.fresh_start(c2)
        return out


def signal_run(tree, at, pool):
    stack = Stack(at, (tree,))
    try:
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
            stack.person_stop()
            first = stack.held_start(c, pool)
            t_sig = time.time()
            brain = stack.procs[1]
            brain.send_signal(signal.SIGTERM)
            time.sleep(0.2)
            stack.flag("hold", False)
            try:
                answer = first.result(60).status_code
            except httpx.HTTPError as e:
                answer = type(e).__name__
            brain.wait(20)
            exit_s = round(time.time() - t_sig, 2)
            time.sleep(QUIET_S)
            stops = [p["t"] - t_sig for p in stack.posts() if p["path"] == "/stop" and p["t"] >= t_sig]
            return {"first": answer, "moves": len(stack.moves()), "latch": stack.latch(),
                    "missions": runs_of(stack.root / "log", 0), "lifts": stack.lifts(0.0),
                    "stop_after_s": round(min(stops), 3) if stops else None, "exit_s": exit_s}
    finally:
        stack.close()


def lane(tree, at, cells, n, fresh, note):
    """One await's runs, in order, over one pair of servers (`signal`, and with
    `fresh` every run: its own; dev's second mission drives on into the next run)."""
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        stack = None
        try:
            for cell in cells:
                for _ in range(n):
                    try:
                        if cell == "signal":
                            got = signal_run(tree, at, pool)
                        else:
                            stack = stack or Stack(at, (tree,))
                            got = one_run(stack, cell, pool)
                    except Exception as e:  # noqa: BLE001 -- a run that broke is a row, not a hole
                        got = {"error": repr(e)}
                        if stack is not None:
                            stack.close()
                            stack = None
                    if fresh and stack is not None:
                        stack.close()
                        stack = None
                    note({"cell": cell, "at": at if cell != "race" else None, **got})
        finally:
            if stack is not None:
                stack.close()


def timed(dev_tree, tree, n):
    """n pairs, the order within a pair alternating."""
    stack = Stack(None, (dev_tree, tree))
    took = ([], [])
    try:
        with httpx.Client(base_url=stack.brains[0], timeout=60) as dev, \
                httpx.Client(base_url=stack.brains[1], timeout=60) as branch:
            both = (dev, branch)
            for i in range(-3, n):                      # three pairs to warm up, not kept
                for which in ((0, 1) if i % 2 else (1, 0)):
                    t0 = time.perf_counter()
                    r = stack.start(both[which])
                    ms = 1000 * (time.perf_counter() - t0)
                    r.raise_for_status()
                    stack.end(both[which])
                    if i >= 0:
                        took[which].append(round(ms, 2))
    finally:
        stack.close()
    diff = [b - a for a, b in zip(*took)]
    q = lambda xs, p: round(statistics.quantiles(xs, n=100)[p - 1], 2)  # noqa: E731
    return {"cell": "time", "n": n, "dev_ms": took[0], "branch_ms": took[1],
            "median_dev": q(took[0], 50), "median_branch": q(took[1], 50),
            "p90_dev": q(took[0], 90), "p90_branch": q(took[1], 90),
            "median_diff": round(statistics.median(diff), 2)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--cells", default="")
    ap.add_argument("--repo", default=str(REPO))
    ap.add_argument("--awaits", default=",".join(AWAITS), help="the lanes to run")
    ap.add_argument("--fresh", action="store_true", help="two processes of its own for every run")
    ap.add_argument("--time", metavar="DEV_TREE")
    a = ap.parse_args()
    lock, got = threading.Lock(), []

    def note(row):
        with lock:
            got.append(row)
            print(json.dumps({k: v for k, v in row.items() if not k.endswith("_ms")}), flush=True)

    if a.time:
        note(timed(a.time, a.repo, a.n))
    cells = [c for c in a.cells.split(",") if c]
    if cells:
        with concurrent.futures.ThreadPoolExecutor(len(AWAITS)) as pool:
            for f in [pool.submit(lane, a.repo, at, cells, a.n, a.fresh, note) for at in a.awaits.split(",")]:
                f.result()
    Path(a.out).write_text("[\n" + ",\n".join(json.dumps(r) for r in got) + "\n]\n")


if __name__ == "__main__":
    main()
