# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.445: a mission start whose robot server falls silent as one of the start's
own reads goes out, through a real uvicorn brain over a real robot server
(`mode: sim`), and what a person's Stop gets meanwhile.

    python evaluations/start-reads-3445/run.py OUT.json --cells stop,signal,same
        [--n 10] [--cases body] [--modes reads] [--lanes 3] [--repo TREE]

Cases (silent_brain.py): `body`, `dock`, `odometry`; for `through` also `both`, for
`same` `plain` and `second`. Modes: `reads`, every GET unanswered and every POST answered; `all`,
nothing answered.
`stop`: a person's Stop latched, a start, the silence, a Stop 50 ms into it, a
second start, then the server back, the first start's answer and a fresh start.
`signal`: SIGTERM 50 ms into the silence. `through`: nobody stops
the start and every read of it goes unanswered; the brain's `/mission/status` asked
every 0.1 s until the start is answered, then the server back and the first move.
`same`: no silence; what the runner knew
at its first tick, the start's answer and its first eight commands.
Every run has two processes of its own.
`--time DEV_TREE`: 3.443's timing (its `timed()`: pairs of starts, dev's brain and
this tree's in turn over one robot server), once a case; alone on the machine.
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
_spec = importlib.util.spec_from_file_location("run_3443", REPO / "evaluations/mission-start-gap-3443/run.py")
gap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gap)

CASES = ("body", "dock", "odometry")
MODES = ("reads", "all")
FIRST_MOVES = 8         # the three looks and what follows them
LIMIT_S = 90
# A pair of small rectangles for `body`'s saved map: one on the dock, one away from it.
FAR = {"id": "z1", "x0": 4.0, "y0": 4.0, "x1": 4.3, "y1": 4.3, "kind": "area", "set_at": 1.0}


class Stack(gap.Stack):
    def __init__(self, tree, case, mode=None, *more):
        self.case, self.mode = case, mode
        super().__init__(None, (tree, *more))

    def _serve(self, app, port, tree, env):
        if app == "gap_brain:app":
            app, env = "silent_brain:app", {**env, "CASE": self.case}
            if self.case == "body":
                self._zones()
        else:
            app = "silent_robot:app"
        self.procs.append(gap.subprocess.Popen(
            [sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port),
             "--log-level", "warning", *gap.old.run_sh_limit()], cwd=tree,
            env={**env, "PYTHONPATH": f"{tree}:{HERE}:{gap.OLD}"}, stdout=self.log,
            stderr=gap.subprocess.STDOUT))

    def _zones(self):
        gap.old.up(self.robot, self.procs[0])
        at = httpx.get(self.robot + "/world/pose").json()
        x, y = at["x_m"], at["y_m"]
        dock = {"id": "z2", "x0": x - 0.1, "y0": y - 0.1, "x1": x + 0.1, "y1": y + 0.1, "kind": "area",
                "set_at": 1.0}
        (self.root / "nogo").mkdir(exist_ok=True)
        (self.root / "nogo" / "a-saved-map.json").write_text(json.dumps(
            {"version": 1, "frame_id": "a-saved-map", "rev": 1, "zones": [FAR, dock]}))

    def arm(self):
        (self.root / "arm").write_text(self.mode)

    def fell_silent(self):
        """When the start's read met the silence."""
        gap.until((self.root / "silent").exists, 30, "the start asked nothing here")
        return time.time()

    def back(self):
        (self.root / "silent").unlink(missing_ok=True)

    def rows(self, name):
        return gap.old.json_rows(self.root / name)

    def stops(self, since):
        """When each of the brain's `/stop` reached the robot server, answered or not."""
        return sorted([p["t"] for p in self.posts() if p["path"] == "/stop" and p["t"] >= since]
                      + [p["t"] for p in self.rows("unanswered") if p["path"] == "/stop" and p["t"] >= since])


def code_of(tree):
    """The judged brain's code: git's hash of its `control/`, `+` if edited since."""
    git = lambda *a: gap.subprocess.run(["git", "-C", str(tree), *a], capture_output=True, text=True,  # noqa: E731
                                        check=True).stdout.strip()
    return git("rev-parse", "HEAD:control")[:12] + ("+" if git("status", "--porcelain", "control") else "")


def client(stack):
    """A connection for each request: a kept one can be closed under a long silence."""
    return httpx.Client(base_url=stack.brains[0], timeout=LIMIT_S,
                        limits=httpx.Limits(max_keepalive_connections=0))


def asked(stack, since, until):
    """The brain's requests from the event loop's thread, in that time."""
    return [f"{a['method']} {a['path']}" for a in stack.rows("asks")
            if a["loop"] and since <= a["t"] <= until]


def stop_run(tree, case, mode, pool):
    stack = Stack(tree, case, mode)
    try:
        with client(stack) as c, client(stack) as c2:
            stack.person_stop()
            t0 = time.time()
            stack.arm()
            first = pool.submit(stack.start, c)
            stack.fell_silent()
            time.sleep(0.05)
            hung = not first.done()
            t = time.time()
            out = {"hung": hung, "stop": c2.post("/mission/stop").status_code}
            answered = time.time()
            out["stop_answered_s"] = round(answered - t, 3)
            out["held_after_stop"] = not first.done()
            if out["held_after_stop"]:
                second = c2.post("/mission/start", json=gap.MISSION)
                out["second"], out["second_s"] = second.status_code, round(time.time() - answered, 3)
            stack.back()
            answer = first.result(LIMIT_S)
            out["first"] = answer.status_code
            if answer.status_code != 200:
                out["detail"] = answer.json()["detail"]
            sent = stack.stops(t)
            out["stop_sent_s"] = round(sent[0] - t, 3) if sent else None
            time.sleep(gap.QUIET_S)
            out["moves"] = len(stack.moves(t0))
            out["missions"] = gap.runs_of(stack.root / "log", 0)
            out["latch"], out["lifts"] = stack.latch(), stack.lifts(t0)
            out["on_loop"] = asked(stack, t0, time.time())
            out["running"] = c2.get("/mission/status").json()["running"]
            if out["running"]:
                stack.end(c2)
            out["next"], out["next_moved"] = stack.fresh_start(c2)
            return out
    finally:
        stack.close()


def signal_run(tree, case, mode, pool):
    stack = Stack(tree, case, mode)
    try:
        with client(stack) as c:
            stack.person_stop()
            t0 = time.time()
            stack.arm()
            first = pool.submit(stack.start, c)
            stack.fell_silent()
            time.sleep(0.05)
            t = time.time()
            brain = stack.procs[1]
            brain.send_signal(signal.SIGTERM)
            brain.wait(LIMIT_S)
            exit_s = round(time.time() - t, 2)
            try:
                answer = first.result(LIMIT_S).status_code
            except httpx.HTTPError as e:
                answer = type(e).__name__
            stack.back()
            time.sleep(gap.QUIET_S)
            sent = stack.stops(t)
            return {"first": answer, "moves": len(stack.moves(t0)), "latch": stack.latch(),
                    "missions": gap.runs_of(stack.root / "log", 0), "exit_s": exit_s,
                    "stop_sent_s": round(sent[0] - t, 3) if sent else None}
    finally:
        stack.close()


def through_run(tree, case, mode, pool):
    stack = Stack(tree, case, mode)
    try:
        with client(stack) as c, client(stack) as c2:
            t0 = time.time()
            stack.arm()
            first = pool.submit(stack.start, c)
            stack.fell_silent()
            worst = 0.0
            while not first.done():
                t = time.time()
                c2.get("/mission/status").raise_for_status()
                worst = max(worst, time.time() - t)
                time.sleep(0.1)
            until = time.time()
            stack.back()
            out = {"first": first.result().status_code, "start_s": round(until - t0, 2),
                   "worst_status_s": round(worst, 3), "on_loop": asked(stack, t0, until),
                   "unanswered": [p["path"] for p in stack.rows("unanswered") if p["t"] <= until]}
            gap.until(lambda: stack.moves(t0), gap.MOVES_S, "it never moved")
            out["moved"] = True
            stack.end(c2)
            return out
    finally:
        stack.close()


def same_run(tree, case, _mode, _pool):
    stack = Stack(tree, case)
    try:
        with client(stack) as c:
            t0 = time.time()
            r = stack.start(c)
            until = time.time()
            gap.until(lambda: len(stack.moves(t0)) >= FIRST_MOVES, gap.MOVES_S, "it never moved")
            stack.end(c)
            rows = stack.rows("asks")
            said = [json.loads(a["said"]) for a in rows if a["path"] == "/action" and a["t"] >= t0]
            sent = [json.loads(a["said"]) for a in rows if a["method"] == "PUT" and a["path"] == "/world/nogo"
                    and a["thread"] != "nogo-keeper"
                    and t0 <= a["t"] <= until]
            kept = stack.rows("kept")[0]
            return {"first": r.status_code, "answer": r.json()["status"], "kept": kept,
                    "moves": said[:FIRST_MOVES], "zones_sent": sent, "on_loop": asked(stack, t0, until)}
    finally:
        stack.close()


def time_row(dev_tree, tree, case, n):
    gap.Stack = lambda _at, trees: Stack(trees[0], case, None, *trees[1:])
    return {**gap.timed(dev_tree, tree, n), "case": case}


CELLS = {"stop": stop_run, "signal": signal_run, "through": through_run, "same": same_run}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--cells", default="stop")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--cases", default=",".join(CASES))
    ap.add_argument("--modes", default=",".join(MODES))
    ap.add_argument("--repo", default=str(REPO))
    ap.add_argument("--lanes", type=int, default=3)
    ap.add_argument("--time", metavar="DEV_TREE")
    a = ap.parse_args()
    code = code_of(a.repo)
    if a.time:
        timed = [{**time_row(a.time, a.repo, case, a.n), "code": code} for case in a.cases.split(",")]
        for row in timed:
            print(json.dumps({k: v for k, v in row.items() if not k.endswith("_ms")}), flush=True)
        Path(a.out).write_text("[\n" + ",\n".join(json.dumps(r) for r in timed) + "\n]\n")
        return
    jobs = [(cell, case, mode) for _ in range(a.n) for cell in a.cells.split(",")
            for case in a.cases.split(",") for mode in (a.modes.split(",") if cell != "same" else [None])]
    lock, got = threading.Lock(), []

    def one(job):
        cell, case, mode = job
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            try:
                row = CELLS[cell](a.repo, case, mode, pool)
            except Exception as e:  # noqa: BLE001 -- a run that broke is a row, not a hole
                row = {"error": repr(e)}
        row = {"cell": cell, "case": case, "mode": mode, "code": code, **row}
        with lock:
            got.append(row)
            print(json.dumps({k: v for k, v in row.items() if k not in ("answer", "kept")}), flush=True)

    with concurrent.futures.ThreadPoolExecutor(a.lanes) as lanes:
        list(lanes.map(one, jobs))
    Path(a.out).write_text("[\n" + ",\n".join(json.dumps(r) for r in got) + "\n]\n")


if __name__ == "__main__":
    main()
