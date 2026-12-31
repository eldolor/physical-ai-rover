# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448.B: does a person's Stop hold for schedules when a process dies? A real uvicorn
brain over a real robot server (`mode: sim`), over HTTP.

    python evaluations/stop-resend-3448/dead_brain.py ROWS.jsonl --arm dev --repo TREE \
        --part main|own|window|time|stuck [--count] [--n 1] [--cells a,b] [--lanes 4]

`--repo` is the tree the servers run from, `--arm` its name. Without `--count` the rows are
uncounted, `--n` of each cell. With it the part is run as `dead_brain_bars.py` wants it, on
the code that file names and no other, and a run that has a row, broken or not, is never made
again. Every run has servers and a stop file of its own.

Each run begins with a person's Start that drives and is ended, and what `/health` then says
of `stop_owed` (`owed_first`; none on `dev`). A cell is `what/how`:
`resume-kill`, `void-kill`, `void-term`: a start lifts a person's Stop and its resume gets no
answer (`frozen`: SIGSTOP before it is handled; `lost`: handled, the answer lost). The brain is
killed before its first void, or killed or ended (SIGTERM) once one is out.
`build-kill`: the robot server is well, and the brain is killed as the start is being built.
`putback-kill`, `putback-term`: the start fails after its lift and the put-back gets no answer.
`putback-both-kill`: the same, and the robot server is killed with the brain.
`brainstop-well`, `brainstop-kill`: a Stop sent to the brain alone (`/mission/stop`).
`hang-on`, `hang-kill`: the robot server is frozen, a person's `/stop` goes to it, and it goes
on, or is killed and restarted.
`robot-kill`, `robot-term`, `brain-kill`, `brain-term`, `both-kill`, `both-term`: a person's Stop
is latched, a schedule waits on it, and that process (or both, as in a power cycle) restarts.
`window-kill`: a Stop, and both are killed 50 ms after its answer. One lane, alone.
`nostop-both-kill`, `nostop-both-term`: the same with no Stop.
`mission-brain-kill`, `mission-both-kill`: a person's Start has lifted the Stop and its search has
turned the wheels when the brain, or both, are killed: a later schedule may run.
`file-*`: no Stop; both end (SIGTERM), the stop file is made wrong, and both start.
Then, in order, on whatever is left: a schedule that is due (inside its 600 s grace), a start
with no mark, one with the mark a page held before, and one with the present mark. After a
`file-*` cell both restart once more, with a new schedule.

`--part time`: pairs of `/stop`, the two arms' robot servers in turn (`--dev TREE` is the other
one), alone on the machine. `--part stuck`: Stops with the file's thread held in its removal.
`--times` (stage 1): what limits the bars may set: `/stop`'s answer (200), and a small file
written and renamed in with its fsyncs, and removed from a thread of its own (300, in this folder).
"""
import argparse
import collections
import concurrent.futures
import hashlib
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
_spec = importlib.util.spec_from_file_location("dead_brain_bars", HERE / "dead_brain_bars.py")
bars = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bars)
FIXED_LINE = b'{"stop_owed": false}\n'       # robot/stop_owed.py's; `dev` has no such file

CELLS = ("resume-kill/frozen", "void-kill/frozen", "void-kill/lost", "void-term/frozen", "void-term/lost",
         "build-kill", "putback-kill/drop", "putback-kill/frozen", "putback-term/drop", "putback-term/frozen",
         "brainstop-well", "brainstop-kill/drop", "brainstop-kill/frozen", "hang-on", "hang-kill",
         "robot-kill", "robot-term", "brain-kill", "brain-term", "both-kill", "both-term", "nostop-both-kill",
         "mission-brain-kill", "mission-both-kill",
         "putback-both-kill/drop", "nostop-both-term", "window-kill",
         *(f"file-{how}" for how in bars.WRONG_FILES))
WAITS_S = 5.0       # a schedule that is held is watched this long, at a look a second
MAY_RUN_S = 20.0    # one that may run is waited for so long; the bar's limit is the judge's
WINDOW_S = 0.05     # from the Stop's answer to the kill
SILENT_S = 120.0    # the silence's own end: never reached, each cell ends it


class Stack(run.Stack):
    def __init__(self, tree, at, mode="drop"):
        self.made, self.t_ref, self.t_up = {}, None, None
        self.tree = Path(tree)          # gap.Stack gives the robot server this repo's
        super().__init__(tree, at, mode)

    def _serve(self, app, port, tree, env):
        """As run.py's, with this step's two apps; what a server was made with is kept."""
        name = "robot" if app == "slow_robot:app" else "brain"
        self.made[name] = (app, port, tree, env)
        if name == "robot":
            app, tree = "dead_brain_robot:app", str(self.tree)
            env = {**env, "SAMPLE": "1", "ROBOT_STOP_FILE": str(self.stop_file)}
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

    @property
    def stop_file(self):
        return self.root / "stop" / "no_stop_owed.json"

    def health(self):
        return httpx.get(self.robot + "/health", timeout=5).json()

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
        self.t_ref = time.time()
        for name in names:
            self._serve(*self.made[name])
            self.procs[("robot", "brain").index(name)] = self.procs.pop()
        for name in names:
            gap.old.up(self.robot if name == "robot" else self.brains[0], self.proc(name))
        self.t_up = time.time()

    # ---------- the schedule: its file, as the brain's own store reads it ----------

    @property
    def sched(self):
        return self.root / "b0" / "sched"

    def schedule(self, on=True, name="due"):
        now = datetime.now()
        self.sched.mkdir(parents=True, exist_ok=True)
        tmp = self.sched / "tmp"
        tmp.write_text(json.dumps({"enabled": on, "schedules": [
            {"id": name, "job": "find", "target": "red backpack", "days": list(range(7)),
             "at": now.strftime("%H:%M"), "enabled": True, "since": (now - timedelta(hours=1)).isoformat()}]}))
        tmp.replace(self.sched / "schedules.json")

    def ends(self, name="due"):
        return [r for r in gap.old.json_rows(self.sched / "runs.jsonl")
                if r["outcome"] != "firing" and r["id"] == name]

    def waits_on(self):
        got = httpx.get(self.brains[0] + "/schedules", timeout=5).json()["waiting"]
        return got[0]["reason"] if got else None

    def first_turn(self, t):
        return next((m["t"] for m in gap.old.json_rows(self.root / "motion") if m["moving"] and m["t"] >= t), None)

    def turned_since(self, t):
        return self.first_turn(t) is not None

    def opened(self, t):
        """When the robot server let a brain's start through, the first since `t`."""
        return next((p["t"] for p in gap.old.json_rows(self.root / "posts") if p["ev"] == "out" and p["t"] >= t
                     and p["path"] == "/autonomy/resume" and json.loads(p["body"]).get("mission_id") is not None), None)


def a_start(stack, c, mark):
    """One start with that mark and its end: (its code or why it was refused, whether the wheels turned)."""
    stack.stop_mark, t = mark, time.time()
    r = stack.start(c)
    turned = r.status_code == 200 and run.when(lambda: stack.turned_since(t), gap.MOVES_S) is not None
    if r.status_code == 200:
        stack.end(c)
    said = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    return said.get("refused") or r.status_code, turned


def begins(stack):
    """A person's Start that turns the wheels, and its end; then what the robot server says is owed."""
    with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
        end, turned = a_start(stack, c, stack.mark())
    assert end == 200 and turned, f"the Start before the cell: {end}, turned {turned}"
    if stack.health().get("stop_owed") is not None:     # the file follows it
        run.when(lambda: stack.stop_file.is_file(), 2.0)
    return {"owed_first": stack.health().get("stop_owed"), "file_first": stack.stop_file.is_file()}


def due(stack, name, waits_s):
    """What the brain does with a due schedule, and when, from the servers being up."""
    since = stack.t_ref or time.time()
    up = stack.t_up or since
    path = stack.sched / "schedules.json"
    if not path.exists() or json.loads(path.read_text())["schedules"][0]["id"] != name:
        stack.schedule(name=name)
    # A schedule waiting on a robot server still coming up is no answer yet.
    took = run.when(lambda: stack.ends(name), waits_s)
    out = {"schedule": stack.ends(name)[0]["outcome"] if took is not None else "held",
           "why": stack.ends(name)[0].get("reason") if took is not None else stack.waits_on()}
    if out["schedule"] == "fired":
        out["turned"] = run.when(lambda: stack.turned_since(since), gap.MOVES_S) is not None
        opened, turn = stack.opened(since), stack.first_turn(since)
        out["fire_s"], out["turn_s"] = (t and round(t - up, 2) for t in (opened, turn))
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
            stack.schedule(on=False, name=name)
            stack.end(c)
    else:
        stack.schedule(on=False, name=name)
        time.sleep(1.5)                     # a look that had read it on is over
        out["turned"] = stack.turned_since(since)
        tried = [r["outcome"] for r in gap.old.json_rows(stack.sched / "runs.jsonl") if r["id"] == name]
        assert not (out["schedule"] == "held" and tried), f"the schedule was tried after all: {tried}"
    return out


def after(stack, out, waits_s=WAITS_S):
    """What the restarted pair does: the latch, then the four starts."""
    held = stack.stop_mark                  # what a page that has read nothing since still holds
    out["latch"], out["owed"] = stack.latch(), stack.health().get("stop_owed")
    got = due(stack, "due", waits_s)
    out.update({"schedule": got.pop("schedule"), **{f"schedule_{k}": v for k, v in got.items()}})
    with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
        out["latch_then"] = stack.latch()
        out["unmarked"], out["unmarked_turned"] = a_start(stack, c, None)
        if held:                            # none only with a server that has no marks
            out["old_mark"], out["old_mark_turned"] = a_start(stack, c, held)
        # As a page that has read /health since.
        out["person"], out["person_turned"] = a_start(stack, c, stack.mark())
    out["owed_last"], out["stop_file"] = (stack.health().get(k) for k in ("stop_owed", "stop_file"))
    return out


def start_cell(tree, what, how, pool):
    """A start that lifted a person's Stop, and a brain that ends before it is put back."""
    kind, *both, end = what.split("-")
    names = ["robot", "brain"] if both else ["brain"]
    stack = Stack(tree, "record" if kind in ("build", "putback") else None, how or "drop")
    try:
        first = begins(stack)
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
            out = {**first, **out, "exit_s": stack.end_of(names, signal.SIGTERM if end == "term" else signal.SIGKILL)}
            t_dead = time.time()
            out["asked"] = {p: len(stack.asks(p, t)) for p in ("/autonomy/relatch", "/autonomy/void")}
        if getattr(stack, "timer", None) is not None:
            stack.timer.cancel()
        for name in ("hold", "held", "fail"):
            stack.flag(name, False)
        if how == "frozen":
            stack.proc("robot").send_signal(signal.SIGCONT)
        (stack.root / "silent").unlink(missing_ok=True)
        if not both:
            time.sleep(1.0)                 # what was queued is handled
            out["latch_alone"] = stack.latch()      # before the brain is back
        if kind in ("resume", "void"):      # did it lift the Stop, and before or after the brain's end
            done = [p for p in gap.old.json_rows(stack.root / "posts") if p["ev"] == "out" and p["t"] >= t
                    and p["path"] == "/autonomy/resume"]
            out["resumes"] = [[round(p["t"] - t_dead, 2), json.loads(p["body"]).get("resumed")] for p in done]
        stack.again(names)
        return after(stack, out)
    finally:
        stack.close()


def brainstop_cell(tree, what, how, pool):
    """`/mission/stop` alone: an older page, a script, a page with no robot address."""
    stack = Stack(tree, None, how or "drop")
    try:
        first = begins(stack)
        stack.stop_mark = stack.mark()      # a page's, from before the Stop
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
            if what == "brainstop-well":
                return after(stack, {**first, "stop": c.post("/mission/stop").status_code})
            stack.silence(SILENT_S)
            pool.submit(c.post, "/mission/stop")
            gap.until(lambda: stack.asks("/stop", stack.t_silent), 10, "no /stop was sent")
            time.sleep(0.2)
            out = {**first, "exit_s": stack.end_of(["brain"], signal.SIGKILL)}
        stack.timer.cancel()
        stack.back()
        time.sleep(1.0)
        stack.again(["brain"])
        return after(stack, out)
    finally:
        stack.close()


def hang_cell(tree, what, _how, _pool):
    stack = Stack(tree, None)
    try:
        first = begins(stack)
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
        return after(stack, {**first, **out})
    finally:
        stack.close()


def restart_cell(tree, what, _how, _pool):
    *first, who, end = what.split("-")
    stack = Stack(tree, None)
    try:
        out = begins(stack)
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
            out.update(latch_before=stack.latch(), waited_on=stack.waits_on())
        names = ["robot", "brain"] if who == "both" else [who]
        out["exit_s"] = stack.end_of(names, signal.SIGTERM if end == "term" else signal.SIGKILL)
        if first:
            stack.schedule()
        stack.again(names)
        return after(stack, out, MAY_RUN_S if first else WAITS_S)
    finally:
        stack.close()


def window_cell(tree, _what, _how, _pool):
    stack = Stack(tree, None)
    try:
        out = begins(stack)
        r = httpx.post(stack.robot + "/stop", headers={"x-driver": gap.PERSON})
        answered = time.time()
        stack.stop_mark = r.json()["stop_mark"]
        time.sleep(max(0.0, answered + WINDOW_S - time.time()))
        out.update(stop=r.status_code, killed_ms=round(1000 * (time.time() - answered), 1))
        stack.end_of(["robot", "brain"], signal.SIGKILL)
        out["file_left"] = stack.stop_file.exists()
        stack.schedule()
        stack.again(["robot", "brain"])
        return after(stack, out)
    finally:
        stack.close()


def file_cell(tree, what, _how, _pool):
    how, stack = what.split("-")[1], Stack(tree, None)
    try:
        out, path = begins(stack), stack.stop_file
        stack.stop_mark = stack.mark()
        stack.end_of(["robot", "brain"], signal.SIGTERM)
        out["file_before"] = path.is_file() and path.read_bytes() == FIXED_LINE
        path.unlink()
        if how == "folder":
            path.mkdir()
        elif how == "temporary":
            path.with_name(path.name + ".tmp").write_bytes(FIXED_LINE)
        elif how != "missing":
            path.write_bytes({"empty": b"", "cut": FIXED_LINE[:-4], "other": b"\x00\xff" * 32}[how])
        stack.schedule()
        stack.again(["robot", "brain"])
        out = after(stack, out)
        stack.end_of(["robot", "brain"], signal.SIGTERM)
        stack.schedule(name="next")
        stack.again(["robot", "brain"])
        got = due(stack, "next", WAITS_S if how == "folder" else MAY_RUN_S)
        return {**out, "next": got.pop("schedule"), **{f"next_{k}": v for k, v in got.items()}}
    finally:
        stack.close()


class Robots:
    """Robot servers alone, one a tree, as they are (`robot.server:app`, or `app`), a file each."""

    def __init__(self, trees, app="robot.server:app"):
        self.root, self.procs, self.urls, self.files = Path(tempfile.mkdtemp(prefix="r3448b-")), [], [], []
        base = {k: v for k, v in os.environ.items() if not k.startswith(("PICAR_", "ROBOT_", "ROS_"))}
        with open(self.root / "log", "w") as log:
            for i, tree in enumerate(trees):
                port, home = gap.free_port(), self.root / str(i)
                home.mkdir()
                self.files.append(home / "stop" / "no_stop_owed.json")
                self.urls.append(f"http://127.0.0.1:{port}")
                self.procs.append(subprocess.Popen(
                    [run.sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port),
                     "--log-level", "warning"], cwd=tree, stdout=log, stderr=subprocess.STDOUT,
                    env={**base, "PYTHONPATH": f"{tree}:{HERE}", "NOGO_DIR": str(home / "nogo"),
                         "ROBOT_STOP_FILE": str(self.files[-1]), "RUN_DIR": str(home)}))
        for url, proc in zip(self.urls, self.procs):
            gap.old.up(url, proc)

    def close(self):
        for proc in self.procs:
            proc.kill()
            proc.wait(10)


def drives(c, way=1):
    """A person's Start, as the brain sends it, and its first command: the wheels turn."""
    brain, mark = {"x-driver": "brain"}, c.get("/health").json()["stop_mark"]
    r = c.post("/autonomy/resume", json={"mark": mark}, headers=brain).json()
    assert r["mission_id"] is not None, r
    r = c.post("/wheels", json={"left_rad_s": way, "right_rad_s": -way}, headers=brain).json()
    assert r["executed"], r


def one_stop(c, i):
    """(ms to a person's Stop's answer, whether it was taken and the wheels stand)."""
    t = time.perf_counter()
    r = c.post("/stop", headers={"x-driver": gap.PERSON, "x-stop-tap": f"tap-{i:08d}"})
    ms = round(1000 * (time.perf_counter() - t), 3)
    w = c.get("/wheels").json()
    return ms, r.status_code == 200 and r.json()["executed"] and not (
        w["left"]["velocity_rad_s"] or w["right"]["velocity_rad_s"])


def time_rows(dev, branch, n, warm=10):
    """Pairs, `dev`'s first and the branch's first in turn, each Stop over a search that drives."""
    robots = Robots([dev, branch])
    try:
        with httpx.Client(base_url=robots.urls[0]) as a, httpx.Client(base_url=robots.urls[1]) as b:
            for i in range(-warm, n):
                for c in (a, b):
                    drives(c, 1 if i % 2 else -1)
                file = run.when(lambda: robots.files[1].is_file(), 2.0) is not None
                got = {}
                for arm, c in ((("dev", a), ("branch", b)) if i % 2 else (("branch", b), ("dev", a))):
                    got[arm] = one_stop(c, i + warm)
                gone = run.when(lambda: not robots.files[1].exists(), 2.0) is not None
                if i >= 0:
                    yield {"cell": "stop-pair", "i": i, "dev_ms": got["dev"][0], "branch_ms": got["branch"][0],
                           "stands": got["dev"][1] and got["branch"][1], "file": file, "gone": gone}
    finally:
        robots.close()


def stuck_rows(tree, n):
    robots = Robots([tree], "dead_brain_stuck:app")
    try:
        with httpx.Client(base_url=robots.urls[0], timeout=30) as c:
            drives(c)
            assert run.when(lambda: robots.files[0].is_file(), 5.0) is not None, "no file to remove"
            c.post("/stop", headers={"x-driver": gap.PERSON}).raise_for_status()
            stuck = robots.root / "0" / "stuck"
            gap.until(stuck.exists, 10, "the thread is not stuck")
            for i in range(n):
                drives(c, 1 if i % 2 else -1)
                ms, stands = one_stop(c, i)
                yield {"cell": "stop-stuck", "i": i, "ms": ms, "stands": stands,
                       "stuck": stuck.exists() and robots.files[0].is_file(), "owed": c.get("/health").json()["stop_owed"]}
    finally:
        robots.close()


def spread(ms):
    ms = sorted(ms)
    return {"n": len(ms), "median_ms": round(statistics.median(ms), 2), "p99_ms": round(ms[int(len(ms) * 0.99) - 1], 2),
            "max_ms": round(ms[-1], 2)}


def times():
    """Three rows: `/stop`'s answer; a file written whole; one gone after a thread was asked."""
    got = {"stop_answer": [], "file_written": [], "file_gone": []}
    stack = Stack(REPO, None)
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
    return {"brainstop": brainstop_cell, "hang": hang_cell, "window": window_cell, "file": file_cell}.get(
        kind, start_cell if kind in ("resume", "void", "build", "putback") else restart_cell)


def code_of(tree):
    """What the servers ran: git's hashes of their folders, `+` if edited since."""
    git = lambda *a: subprocess.run(["git", "-C", str(tree), *a], capture_output=True, text=True,  # noqa: E731
                                    check=True).stdout.strip()
    return {d: git("rev-parse", f"HEAD:{d}")[:12] + ("+" if git("status", "--porcelain", d) else "")
            for d in ("control", "robot", "brain", "sim", "world", "config")}


def harness():
    """The harness's own files, and the older ones it runs, so that a count made with two of them shows."""
    got = hashlib.sha256()
    for path in (*sorted(HERE.glob("dead_brain*.py")), HERE / "run.py", HERE / "stamped_brain.py",
                 *(p for f in (run.reads.HERE, gap.HERE, gap.OLD) for p in sorted(Path(f).glob("*.py"))),
                 REPO / "tests/ports.py"):
        got.update(path.read_bytes())
    return got.hexdigest()[:12]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--arm", choices=("dev", "branch"), default="branch")
    ap.add_argument("--repo", default=str(REPO))
    ap.add_argument("--dev", help="--part time: dev's tree, --repo being the branch's")
    ap.add_argument("--part", choices=("main", "own", "window", "time", "stuck"), default="main")
    ap.add_argument("--count", action="store_true")
    ap.add_argument("--n", type=int, default=1)
    ap.add_argument("--cells")
    ap.add_argument("--lanes", type=int, help="the part's own, if not given")
    ap.add_argument("--times", action="store_true")
    a = ap.parse_args()
    a.lanes = a.lanes or bars.LANES[a.part]
    code, lock, out = code_of(a.repo), threading.Lock(), Path(a.out)
    if a.times:
        with open(out, "a") as f:
            for row in times():
                print(json.dumps(row))
                f.write(json.dumps({"counted": False, "code": code, **row}) + "\n")
        return
    base = {"counted": a.count, "arm": a.arm, "code": code, "harness": harness(), "lanes": a.lanes}
    if a.part == "time":
        base["dev_code"] = code_of(a.dev)
    want = {cell: n for (arm, cell), n in bars.WANT.items() if arm == a.arm and bars.PART[cell] == a.part}
    if a.count:
        assert not a.cells and a.lanes == bars.LANES[a.part], "a count is a whole part, in its own lanes"
        bars.check_code(a.arm, code)
        if a.part == "time":
            bars.check_code("dev", base["dev_code"])
    elif a.part in ("time", "stuck"):
        want = {cell: a.n for cell in want}
    else:
        want = {cell: a.n for cell in (a.cells.split(",") if a.cells else want)}
        assert set(want) <= set(CELLS), f"no such cell: {set(want) - set(CELLS)}"
    done = collections.Counter((r["arm"], r["cell"], r["i"]) for r in gap.old.json_rows(out))

    def keep(row):
        with lock, open(out, "a") as f:
            f.write(json.dumps({**base, **row}) + "\n")

    # A run is on record before it begins: one that this process did not live to end is
    # a broken run, and is not made again.
    begun = out.with_suffix(".begun")

    def begin(cell, i):
        with lock, open(begun, "a") as f:
            f.write(json.dumps([a.arm, cell, i]) + "\n")

    if a.count:
        for arm, cell, i in gap.old.json_rows(begun):
            if arm == a.arm and cell in want and (arm, cell, i) not in done:
                keep({"cell": cell, "i": i, "error": "begun, and cut off"})
                done[(arm, cell, i)] += 1

    if a.part in ("time", "stuck"):
        assert not any((a.arm, c, i) in done for c in want for i in range(want[c])), "it has rows: these are made in one go"
        (cell, n), = want.items()
        begin(cell, 0)
        try:
            for row in (time_rows(a.dev, a.repo, n) if a.part == "time" else stuck_rows(a.repo, n)):
                keep(row)
        except Exception as e:  # noqa: BLE001 -- a part that broke says so, and is short
            keep({"cell": cell, "i": -1, "error": repr(e)})
            raise
        return

    def one(job):
        i, cell = job
        what, _, how = cell.partition("/")
        t = time.time()
        begin(cell, i)
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            try:
                row = cell_of(what)(a.repo, what, how, pool)
            except Exception as e:  # noqa: BLE001 -- a run that broke is a row, not a hole
                row = {"error": repr(e)}
        row = {"cell": cell, "i": i, **row, "run_s": round(time.time() - t, 1)}
        keep(row)
        print(json.dumps(row), flush=True)

    jobs = [(i, cell) for i in range(max(want.values())) for cell in want
            if i < want[cell] and (a.arm, cell, i) not in done]
    with concurrent.futures.ThreadPoolExecutor(a.lanes) as lanes:
        list(lanes.map(one, jobs))


if __name__ == "__main__":
    main()
