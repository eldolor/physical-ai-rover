# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448.B, stage 1: does a person's Stop hold when a process dies? A real uvicorn brain
over a real robot server (`mode: sim`), over HTTP. UNCOUNTED: it shows, it judges nothing.

    python evaluations/stop-resend-3448/dead_brain.py dead-brain-dev-uncounted.jsonl [--n 3]
        [--cells putback-kill/drop,both-kill] [--lanes 4]

Every run has servers of its own and is a row, a broken one too. A cell is `what/how`:
`resume-kill`, `void-kill`, `void-term`: a start lifts a person's Stop and its resume gets no
answer (`frozen`: SIGSTOP before it is handled; `lost`: handled, the answer lost). The brain is
killed before its first void, or killed or ended (SIGTERM) once one is out.
`build-kill`: the robot server is well, and the brain is killed as the start is being built.
`putback-kill`, `putback-term`: the start fails after its lift and the put-back gets no answer.
`brainstop-well`, `brainstop-kill`: a Stop sent to the brain alone (`/mission/stop`).
`hang-on`, `hang-kill`: the robot server is frozen, a person's `/stop` goes to it, and it goes
on, or is killed and restarted.
`robot-kill`, `robot-term`, `brain-kill`, `brain-term`, `both-kill`, `both-term`: a person's Stop
is latched, a schedule waits on it, and that process (or both, as in a power cycle) restarts.
`nostop-both-kill`: the same with no Stop.
`mission-brain-kill`, `mission-both-kill`: a person's Start has lifted the Stop and its search has
turned the wheels when the brain, or both, are killed: a later schedule may run.
Then, in order, on whatever is left: a schedule that is due (inside its 600 s grace), a start
with no mark, one with the mark a page held before, and one with the present mark.

    python evaluations/stop-resend-3448/dead_brain.py dead-brain-times-uncounted.jsonl --times
`--times`: what limits the bars may set, alone on the machine: `/stop`'s answer (200), and a small file
written and renamed in with its fsyncs, and removed from a thread of its own (300, in this folder).
"""
import argparse
import concurrent.futures
import importlib.util
import json
import os
import signal
import statistics
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import yaml

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("run_3448", HERE / "run.py")
run = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run)
gap, REPO = run.gap, run.REPO

CELLS = ("resume-kill/frozen", "void-kill/frozen", "void-kill/lost", "void-term/frozen", "void-term/lost",
         "build-kill", "putback-kill/drop", "putback-kill/frozen", "putback-term/drop", "putback-term/frozen",
         "brainstop-well", "brainstop-kill/drop", "brainstop-kill/frozen", "hang-on", "hang-kill",
         "robot-kill", "robot-term", "brain-kill", "brain-term", "both-kill", "both-term", "nostop-both-kill",
         "mission-brain-kill", "mission-both-kill")
WAITS_S = 5.0       # a schedule that is held is watched this long, at a look a second
SILENT_S = 120.0    # the silence's own end: never reached, each cell ends it


class Stack(run.Stack):
    def __init__(self, at, mode="drop"):
        self.made = {}
        super().__init__(REPO, at, mode)

    def _serve(self, app, port, tree, env):
        """As run.py's, with this step's two apps; what a server was made with is kept."""
        name = "robot" if app == "slow_robot:app" else "brain"
        self.made[name] = (app, port, tree, env)
        if name == "robot":
            app, env = "dead_brain_robot:app", {**env, "SAMPLE": "1"}
            limit = []                          # run.sh gives the robot server none
        else:
            config = yaml.safe_load((Path(tree) / "config/robot.yaml").read_text())
            config["brain"]["schedule_find_policy"] = "frontier"        # no model to load
            (self.root / "robot.yaml").write_text(yaml.safe_dump(config))
            app = "dead_brain_brain:app"
            env = {**env, "BRAIN": f"b{self.n}", "ROBOT_CONFIG_PATH": str(self.root / "robot.yaml")}
            self.n += 1
            limit = gap.old.run_sh_limit()
        self.procs.append(subprocess.Popen(
            [run.sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port),
             "--log-level", "warning", *limit], cwd=tree,
            env={**env, "PYTHONPATH": f"{tree}:{HERE}:{run.reads.HERE}:{gap.HERE}:{gap.OLD}"},
            stdout=self.log, stderr=subprocess.STDOUT))

    def proc(self, name):
        return self.procs[("robot", "brain").index(name)]

    def end_of(self, names, sig):
        """Those processes ended; how long the last took."""
        t = time.time()
        for name in names:
            self.proc(name).send_signal(sig)
        for name in names:
            self.proc(name).wait(40)
        return round(time.time() - t, 2)

    def again(self, names):
        """Those servers made again on their own ports, folders and settings, side by side."""
        for name in names:
            self._serve(*self.made[name])
            self.procs[("robot", "brain").index(name)] = self.procs.pop()
        for name in names:
            gap.old.up(self.robot if name == "robot" else self.brains[0], self.proc(name))

    # ---------- the schedule: its file, as the brain's own store reads it ----------

    @property
    def sched(self):
        return self.root / "b0" / "sched"

    def schedule(self, on=True):
        now = datetime.now()
        self.sched.mkdir(parents=True, exist_ok=True)
        tmp = self.sched / "tmp"
        tmp.write_text(json.dumps({"enabled": on, "schedules": [
            {"id": "due", "job": "find", "target": "red backpack", "days": list(range(7)),
             "at": now.strftime("%H:%M"), "enabled": True, "since": (now - timedelta(hours=1)).isoformat()}]}))
        tmp.replace(self.sched / "schedules.json")

    def ends(self):
        return [r for r in gap.old.json_rows(self.sched / "runs.jsonl") if r["outcome"] != "firing"]

    def waits_on(self):
        got = httpx.get(self.brains[0] + "/schedules", timeout=5).json()["waiting"]
        return got[0]["reason"] if got else None

    def turned_since(self, t):
        return any(m["moving"] and m["t"] >= t for m in gap.old.json_rows(self.root / "motion"))


def a_start(stack, c, mark):
    """One start with that mark and its end: (its code or why it was refused, whether the wheels turned)."""
    stack.stop_mark, t = mark, time.time()
    r = stack.start(c)
    turned = r.status_code == 200 and run.when(lambda: stack.turned_since(t), gap.MOVES_S) is not None
    if r.status_code == 200:
        stack.end(c)
    said = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    return said.get("refused") or r.status_code, turned


def after(stack, out):
    """What the restarted pair does: the latch, then the four starts."""
    held = stack.stop_mark                  # what a page that has read nothing since still holds
    out["latch"] = stack.latch()
    if not (stack.sched / "schedules.json").exists():
        stack.schedule()
    t = time.time()
    # A schedule waiting on a robot server still coming up is no answer yet.
    took = run.when(lambda: stack.ends(), WAITS_S)
    out["schedule"] = stack.ends()[0]["outcome"] if took is not None else "held"
    out["schedule_why"] = stack.ends()[0].get("reason") if took is not None else stack.waits_on()
    with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
        if out["schedule"] == "fired":
            out["schedule_turned"] = run.when(lambda: stack.turned_since(t - 2.0), gap.MOVES_S) is not None
            stack.schedule(on=False)
            stack.end(c)
        else:
            stack.schedule(on=False)
            time.sleep(1.5)                 # a look that had read it on is over
            out["schedule_turned"] = stack.turned_since(t - 2.0)
            tried = [r["outcome"] for r in gap.old.json_rows(stack.sched / "runs.jsonl")]
            assert not (out["schedule"] == "held" and tried), f"the schedule was tried after all: {tried}"
        out["latch_then"] = stack.latch()
        out["unmarked"], out["unmarked_turned"] = a_start(stack, c, None)
        if held:                            # none only with a server that has no marks
            out["old_mark"], out["old_mark_turned"] = a_start(stack, c, held)
        # As a page that has read /health since.
        out["person"], out["person_turned"] = a_start(stack, c, stack.mark())
    return out


def start_cell(what, how, pool):
    """A start that lifted a person's Stop, and a brain that ends before it is put back."""
    kind, end = what.split("-")
    stack = Stack("record" if kind in ("build", "putback") else None, how or "drop")
    try:
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
            if kind == "putback":
                out, t = run.refused_start(stack, c, pool, SILENT_S)
            elif kind == "build":
                stack.person_stop()
                t = time.time()
                stack.held_start(c, pool)
                out = {"lifted": stack.latch() is None}
            else:
                stack.person_stop()
                t = time.time()
                (stack.root / "at_resume").write_text(how)
                pool.submit(stack.start, c)
                gap.until(lambda: stack.asks("/autonomy/resume", t), 30, "no resume was sent")
                time.sleep(0.3)
                out = {}
            if kind in ("putback", "void"):
                gap.until(lambda: stack.asks("/autonomy/void", t), 30, "no void was sent")
                time.sleep(0.2)
            out["exit_s"] = stack.end_of(["brain"], signal.SIGTERM if end == "term" else signal.SIGKILL)
            t_dead = time.time()
            out["asked"] = {p: len(stack.asks(p, t)) for p in ("/autonomy/relatch", "/autonomy/void")}
        if getattr(stack, "timer", None) is not None:
            stack.timer.cancel()
        for name in ("hold", "held", "fail"):
            stack.flag(name, False)
        if how == "frozen":
            stack.proc("robot").send_signal(signal.SIGCONT)
        (stack.root / "silent").unlink(missing_ok=True)
        time.sleep(1.0)                     # what was queued is handled
        out["latch_alone"] = stack.latch()  # before the brain is back
        if kind in ("resume", "void"):      # did it lift the Stop, and before or after the brain's end
            done = [p for p in gap.old.json_rows(stack.root / "posts") if p["ev"] == "out" and p["t"] >= t
                    and p["path"] == "/autonomy/resume"]
            out["resumes"] = [[round(p["t"] - t_dead, 2), json.loads(p["body"]).get("resumed")] for p in done]
        stack.again(["brain"])
        return after(stack, out)
    finally:
        stack.close()


def brainstop_cell(what, how, pool):
    """`/mission/stop` alone: an older page, a script, a page with no robot address."""
    stack = Stack(None, how or "drop")
    try:
        stack.stop_mark = stack.mark()      # a page's, from before the Stop
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
            if what == "brainstop-well":
                return after(stack, {"stop": c.post("/mission/stop").status_code})
            stack.silence(SILENT_S)
            pool.submit(c.post, "/mission/stop")
            gap.until(lambda: stack.asks("/stop", stack.t_silent), 10, "no /stop was sent")
            time.sleep(0.2)
            out = {"exit_s": stack.end_of(["brain"], signal.SIGKILL)}
        stack.timer.cancel()
        stack.back()
        time.sleep(1.0)
        stack.again(["brain"])
        return after(stack, out)
    finally:
        stack.close()


def hang_cell(what, _how, _pool):
    stack = Stack(None)
    try:
        stack.stop_mark = stack.mark()      # a page's, from before the Stop
        robot = stack.proc("robot")
        robot.send_signal(signal.SIGSTOP)
        try:
            httpx.post(stack.robot + "/stop", headers={"x-driver": gap.PERSON}, timeout=3.0)
            out = {"stop": "answered"}
        except httpx.TimeoutException:
            out = {"stop": "no answer"}
        if what == "hang-on":
            robot.send_signal(signal.SIGCONT)
            time.sleep(1.0)
        else:
            stack.end_of(["robot"], signal.SIGKILL)
            stack.again(["robot"])
        return after(stack, out)
    finally:
        stack.close()


def restart_cell(what, _how, _pool):
    *first, who, end = what.split("-")
    stack = Stack(None)
    try:
        out = {}
        stack.stop_mark = stack.mark()      # a Stop below takes a newer one
        if first == ["mission"]:
            stack.person_stop()
            t = time.time()
            with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
                stack.start(c).raise_for_status()
            gap.until(lambda: stack.turned_since(t), gap.MOVES_S, "it never moved")
        elif not first:
            stack.person_stop()
            stack.schedule()
            gap.until(lambda: stack.waits_on(), 10, "the schedule waits on nothing")
            out = {"latch_before": stack.latch(), "waited_on": stack.waits_on()}
        names = ["robot", "brain"] if who == "both" else [who]
        out["exit_s"] = stack.end_of(names, signal.SIGTERM if end == "term" else signal.SIGKILL)
        if first:
            stack.schedule()
        stack.again(names)
        return after(stack, out)
    finally:
        stack.close()


def spread(ms):
    ms = sorted(ms)
    return {"n": len(ms), "median_ms": round(statistics.median(ms), 2), "p99_ms": round(ms[int(len(ms) * 0.99) - 1], 2),
            "max_ms": round(ms[-1], 2)}


def times():
    """Three rows: `/stop`'s answer; a file written whole; one gone after a thread was asked."""
    got = {"stop_answer": [], "file_written": [], "file_gone": []}
    stack = Stack(None)
    try:
        with httpx.Client(base_url=stack.robot, headers={"x-driver": gap.PERSON}) as c:
            for i in range(-10, 200):
                t = time.perf_counter()
                c.post("/stop", headers={"x-stop-tap": f"tap-{i + 10}"}).raise_for_status()
                if i >= 0:
                    got["stop_answer"].append(1000 * (time.perf_counter() - t))
    finally:
        stack.close()
    with tempfile.TemporaryDirectory(dir=HERE) as folder:
        path, fd = Path(folder) / "f", os.open(folder, os.O_RDONLY)

        def remove(asked):
            path.unlink()
            os.fsync(fd)
            got["file_gone"].append(1000 * (time.perf_counter() - asked))
        for _ in range(300):
            t = time.perf_counter()
            with open(path.with_suffix(".tmp"), "w") as f:
                f.write('{"clear": true}\n')
                f.flush()
                os.fsync(f.fileno())
            os.replace(path.with_suffix(".tmp"), path)
            os.fsync(fd)
            got["file_written"].append(1000 * (time.perf_counter() - t))
            thread = threading.Thread(target=remove, args=(time.perf_counter(),))
            thread.start()
            thread.join()
        os.close(fd)
    return [{"cell": name, **spread(ms)} for name, ms in got.items()]


def cell_of(what):
    kind = what.split("-")[0]
    return {"brainstop": brainstop_cell, "hang": hang_cell}.get(
        kind, start_cell if kind in ("resume", "void", "build", "putback") else restart_cell)


def code_of():
    """What the servers ran: git's hashes of their folders, `+` if edited since."""
    git = lambda *a: subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, text=True,  # noqa: E731
                                    check=True).stdout.strip()
    return {d: git("rev-parse", f"HEAD:{d}")[:12] + ("+" if git("status", "--porcelain", d) else "")
            for d in ("control", "robot", "brain", "sim", "world", "config")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--cells", default=",".join(CELLS))
    ap.add_argument("--lanes", type=int, default=4)
    ap.add_argument("--times", action="store_true")
    a = ap.parse_args()
    code, lock, out = code_of(), threading.Lock(), Path(a.out)
    if a.times:
        with open(out, "a") as f:
            for row in times():
                print(json.dumps(row))
                f.write(json.dumps({"counted": False, "code": code, **row}) + "\n")
        return
    cells = a.cells.split(",")
    assert set(cells) <= set(CELLS), f"no such cell: {set(cells) - set(CELLS)}"

    def one(job):
        i, cell = job
        what, _, how = cell.partition("/")
        t = time.time()
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            try:
                row = cell_of(what)(what, how, pool)
            except Exception as e:  # noqa: BLE001 -- a run that broke is a row, not a hole
                row = {"error": repr(e)}
        row = {"counted": False, "cell": cell, "i": i, "lanes": a.lanes, "code": code, **row,
               "run_s": round(time.time() - t, 1)}
        with lock, open(out, "a") as f:
            f.write(json.dumps(row) + "\n")
            print(json.dumps({k: v for k, v in row.items() if k not in ("counted", "lanes", "code")}), flush=True)

    with concurrent.futures.ThreadPoolExecutor(a.lanes) as lanes:
        list(lanes.map(one, [(i, cell) for i in range(a.n) for cell in cells]))


if __name__ == "__main__":
    main()
