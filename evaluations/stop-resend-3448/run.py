# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448: a Stop, or the put-back of one, whose robot server does not answer, through
a real uvicorn brain over a real robot server (`mode: sim`), and what a person sees.

    python evaluations/stop-resend-3448/run.py ROWS.jsonl --set after|alone --repo TREE --arm dev|branch
    python evaluations/stop-resend-3448/run.py ROWS.jsonl --set moment2 --lanes 1 --arm dev|branch --repo TREE --dev DEV
    python evaluations/stop-resend-3448/run.py ROWS.jsonl --cells relatch,idle --modes drop --back 3,13 --n 1
    python evaluations/stop-resend-3448/run.py ROWS.jsonl --cells time --dev DEV_TREE --n 100

Each run is appended to ROWS.jsonl as it ends. A run already there is not made again, so a
set that was stopped goes on where it was: the same line again. Every run has processes of its own
(`moment` and `time` have one pair for all of theirs).

Modes: `drop`, what arrives is never handled (3.445's silent_robot.py: a link that is
down); `frozen`, the robot server's process is stopped (SIGSTOP) and handles what is
queued when it goes on; `slow`, every request waits 2 s and is then handled.
`--back`: seconds from the silence to the end of it.

Side by side (`--lanes`):
`relatch`: a person's Stop is latched, a start lifts it and fails after its build.
`idle`: a Stop on a brain that has run no mission. `running`: a Stop 50 ms into the
silence, at a random moment of a mission that has moved; a second Stop once the robot server is back.
`zones`: `running` with a zone over the mission's start. `before`: the mission's own `/stop`
was answered, then the silence and another Stop.
`newer-stop`, `newer-dpad`, `newer-start`: a put-back is held, and as the server returns a
person's Stop, a D-pad verb (on the fake board, so it takes its time), a second brain's start.
`term-putback`, `term-stop`: SIGTERM to the brain with a put-back held (the server returns
2 s later), and with a Stop unanswered (it stays silent).
Alone on the machine:
`moment`: a healthy robot server and a Stop at a random moment.
`moment2`: bar 5's second count (M125): the same on servers of its own, then one more start, on record only.
`board`: `running` on the fake motor board (sim/fake_esp32.py), whose wheels keep real
time, watched until 10 s after the return.
`time`: `/mission/start`, the `/stop`'s arrival and the Stop's answer, the dev brain and this one in turn.
"""
import argparse
import collections
import concurrent.futures
import functools
import importlib.util
import json
import random
import signal
import statistics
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
# By its path: those two put their own folders ahead on sys.path, and 3.434 has a bars.py too.
_spec = importlib.util.spec_from_file_location("bars_3448", HERE / "bars.py")
bars = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bars)

AFTER_S = 3.0           # watched after the robot server is back
BOARD_AFTER_S = 10.0    # the same for `board` (M117, condition 3)
LATCH_S = 5.0           # how long after its return the latch is waited for
ZONES_S = 12.0          # and the stored zones: past the bar's 10 s, so a miss shows by how much
RANDOM_S = 10.0         # the random moment: up to this long after the first move, of a mission of some 20 s
COUNTED = {"seed": 3448001, "back": (6.0, 17.0), "modes": ("drop", "frozen", "slow")}
SLOW_S = "2"


class Stack(gap.Stack):
    def __init__(self, tree, at, mode, *more, zones=False):
        self.mode, self.zones, self.n = mode, zones, 0
        super().__init__(at, (tree, *more))

    def _serve(self, app, port, tree, env):
        if app == "slow_robot:app":
            app, env = "silent_robot:app", {**env, "SAMPLE": "1", "SLOW_S": SLOW_S if self.mode == "slow" else "0"}
        elif app == "gap_brain:app":
            app, env = "stamped_brain:app", {**env, "BRAIN": f"b{self.n}", **({"ZONES": "1"} if self.zones else {})}
            self.n += 1
            if self.zones:
                reads.Stack._zones(self)
        self.procs.append(gap.subprocess.Popen(
            [sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port),
             "--log-level", "warning", *gap.old.run_sh_limit()], cwd=tree,
            env={**env, "PYTHONPATH": f"{tree}:{HERE}:{reads.HERE}:{gap.HERE}:{gap.OLD}"}, stdout=self.log,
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

    def asks(self, path, since, brain="b0"):
        """The brain's own word on its requests, in the order they left: [left, ended, how,
        the thread], s after `since`; one still out has not ended."""
        ended = {(e["brain"], e["n"]): e for e in gap.old.json_rows(self.root / "ended")}
        out = []
        for a in gap.old.json_rows(self.root / "left"):
            if a["path"] == path and a["brain"] == brain and a["t"] >= since:
                e = ended.get((brain, a["n"]))
                out.append([round(a["t"] - since, 3), e and round(e["t"] - since, 3), e and e["end"], a["thread"]])
        return sorted(out, key=lambda a: a[0])

    def mark(self):
        return httpx.get(self.robot + "/health", timeout=5).json().get("stop_mark")

    def new_brain(self, tree):
        """One more brain over the same robot server, made as gap.Stack makes its own."""
        base = {k: v for k, v in gap.os.environ.items() if not k.startswith(("PICAR_", "ROBOT_", "ROS_"))}
        base.update(MAP_HOLD_S="0", RUN_DIR=str(self.root), NOGO_DIR=str(self.root / "nogo"))
        port = gap.free_port()
        env = gap.old.brain_env(base, self.root / f"b{len(self.brains)}", self.robot)
        self._serve("gap_brain:app", port, Path(tree), env)
        self.brains.append(f"http://127.0.0.1:{port}")
        gap.old.up(self.brains[-1], self.procs[-1])
        return self.brains[-1]

    def turned(self):
        return (gap.old.json_rows(self.root / "motion") or [{}])[-1].get("moving")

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
    """`/health` and `/mission/status` of the brain asked every 0.1 s: the longest answer,
    and every one that was no 200."""

    def __init__(self, url):
        self.worst, self.bad, self._over = {}, [], threading.Event()
        self._threads = [threading.Thread(target=self._ask, args=(url, p), daemon=True)
                         for p in ("/health", "/mission/status")]
        for t in self._threads:
            t.start()

    def _ask(self, url, path):
        with httpx.Client(base_url=url, timeout=60) as c:
            while not self._over.is_set():
                t = time.time()
                try:
                    got = c.get(path).status_code
                except httpx.HTTPError as e:
                    got = repr(e)
                if got != 200:
                    self.bad.append([path, got])
                self.worst[path] = max(self.worst.get(path, 0.0), round(time.time() - t, 3))
                time.sleep(0.1)

    def end(self):
        self._over.set()
        for t in self._threads:
            t.join(60)
        return {"worst": self.worst, "bad_polls": self.bad[:20]}


def answer_of(r):
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    s = body.get("status") or {}
    return {"code": r.status_code, "stopped": body.get("stopped"), "robot_answered": body.get("robot_answered"),
            "detail": body.get("detail") or (r.text[:120] if r.status_code != 200 else None),
            "outcome": s.get("outcome"), "tail": (s.get("log_tail") or [None])[-1]}


def rel(ts, t0):
    return [round(t - t0, 3) for t in ts]


def settle(stack, after_s=AFTER_S):
    stack.timer.join()
    time.sleep(after_s)


def when(what, limit_s):
    """Seconds until it is so, None if it is not within the limit."""
    t = time.monotonic()
    while not what():
        if time.monotonic() - t > limit_s:
            return None
        time.sleep(0.02)
    return round(time.monotonic() - t, 2)


def quiet(what):
    """A read of a server that may still be busy: False when it is not answered."""
    try:
        return what()
    except httpx.HTTPError:
        return False


def moving_mission(stack, c, rng):
    """A mission that has moved, at a random moment of it."""
    stack.start(c).raise_for_status()
    gap.until(stack.turned, gap.MOVES_S, "it never moved")
    delay = rng.uniform(0, RANDOM_S)
    time.sleep(delay)
    assert c.get("/mission/status").json()["running"], "the mission was over before the Stop"
    return round(delay, 3)


def relatch_run(tree, mode, back_s, pool, _rng):
    stack = Stack(tree, "record", mode)
    try:
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c, \
                httpx.Client(base_url=stack.brains[0], timeout=60) as c2:
            out, t = refused_start(stack, c, pool, back_s)
            stack.timer.join()
            # From the return, also when the refused start answered later than that.
            stands = when(lambda: quiet(stack.latch) == gap.PERSON, LATCH_S) is not None
            out["latch_s"] = round(max(0.0, time.time() - stack.t_back), 2) if stands else None
            time.sleep(max(0.0, stack.t_back + LATCH_S - time.time()))
            out["latch"], out["back_at"] = stack.latch(), round(stack.t_back - t, 2)
            out["voids"] = [rel(x, t) for x in stack.came("/autonomy/void", t)]
            out["relatch_asks"] = stack.asks("/autonomy/relatch", t)
            # A start with no mark, as a script or a schedule sends: a standing Stop refuses it.
            r = c2.post("/mission/start", json=gap.MISSION)
            out["unmarked_start"] = r.status_code
            if r.status_code == 200:
                stack.end(c2)
            stack.stop_mark = stack.mark()          # what a page holds now; no newer Stop
            out["next"], out["next_moved"] = stack.fresh_start(c2)
            return out
    finally:
        stack.close()


def refused_start(stack, c, pool, back_s):
    """A person's Stop lifted by a start that fails as the robot server falls silent."""
    stack.person_stop()
    stack.flag("fail")
    first = stack.held_start(c, pool)
    lifted = stack.latch() is None
    stack.silence(back_s)
    t = stack.t_silent
    stack.flag("hold", False)
    r = first.result(60)
    out = {"lifted": lifted, "start": r.status_code, "start_s": round(time.time() - t, 2)}
    stack.flag("fail", False)
    return out, t


def newer_run(kind, tree, mode, back_s, pool, _rng):
    """The decision reaches the robot server first, then the void. Else `counts` is false."""
    stack = (BoardStack(tree, "record", mode) if kind == "dpad"
             else Stack(tree, "record", mode, *([tree] if kind == "start" else [])))
    try:
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c, \
                httpx.Client(base_url=stack.brains[-1], timeout=60) as c2, \
                httpx.Client(base_url=stack.robot, timeout=60, headers={"x-driver": gap.PERSON}) as person:
            a = person.get("/odometry").json() if kind == "dpad" else None      # it stands until the verb
            out, t = refused_start(stack, c, pool, back_s)
            stack.timer.join()
            t_new = time.time()
            if kind == "stop":
                stack.person_stop()
                mark = stack.stop_mark
            elif kind == "dpad":
                verb = person.post("/action", json=VERB)
                verb_s = round(time.time() - t_new, 2)
                b = person.get("/odometry").json()
            else:
                stack.stop_mark = None
                r = c2.post("/mission/start", json=gap.MISSION)
                out["newer"] = r.status_code
            out["voids_lost"] = len(stack.came("/autonomy/void", t)[1])
            voided = lambda: stack.came("/autonomy/void", t_new)[0]  # noqa: E731
            out["void_after_s"] = None if when(voided, 6.0) is None else round(voided()[0] - t_new, 3)
            time.sleep(1.0)
            out["void_said"] = [json.loads(p["body"]) for p in gap.old.json_rows(stack.root / "posts")
                                if p["ev"] == "out" and p["path"] == "/autonomy/void"]
            out["latch"] = stack.latch()
            decided = [p["t"] for p in gap.old.json_rows(stack.root / "posts") if p["ev"] == "in" and p["t"] >= t_new
                       and p["path"] == {"stop": "/stop", "dpad": "/action", "start": "/autonomy/resume"}[kind]]
            voids = stack.came("/autonomy/void", stack.t_back)[0]
            out["counts"] = bool(decided and voids and decided[0] < voids[0]
                                 and (kind != "dpad" or voids[0] - t_new < verb_s))      # inside the verb
            out["void_first"] = bool(decided and voids and voids[0] <= decided[0])
            if kind == "stop":
                out["same_mark"] = stack.mark() == mark
                out["next"], out["next_moved"] = stack.fresh_start(c)
            elif kind == "dpad":
                out["verb"], out["verb_s"] = verb.json(), verb_s
                out["distance_m"] = round(b["distance_m"] - a["distance_m"], 4)
                # The same verb the other way, with nothing else going on: what the full distance is.
                a = person.get("/odometry").json()
                person.post("/action", json={**VERB, "action": "REVERSE"})
                out["full_m"] = round(person.get("/odometry").json()["distance_m"] - a["distance_m"], 4)
            else:
                t2 = time.time()
                out["moved_after"] = when(lambda: stack.moves(t2), gap.MOVES_S) is not None
                out["newer_running"] = c2.get("/mission/status").json()["running"]
                stack.end(c2)
            return out
    finally:
        stack.close()


VERB = {"action": "FORWARD", "speed": 50, "duration": 2.0}


def idle_run(tree, mode, back_s, _pool, _rng):
    stack = Stack(tree, None, mode)
    try:
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
            watch = Watch(stack.brains[0])
            stack.silence(back_s)
            time.sleep(0.05)
            t = time.time()
            r = c.post("/mission/stop")
            out = {"stop": answer_of(r), "stop_s": round(time.time() - t, 3)}
            settle(stack)
            out.update(watch.end())
            out["stop_asks"] = stack.asks("/stop", t)
            out["next"], out["next_moved"] = stack.fresh_start(c)
            return out
    finally:
        stack.close()


def running_run(tree, mode, back_s, _pool, rng, zones=False):
    stack = Stack(tree, None, mode, zones=zones)
    try:
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
            delay = moving_mission(stack, c, rng)
            held = lambda: sorted(z["id"] for z in httpx.get(  # noqa: E731
                stack.robot + "/world/nogo", timeout=5).json()["zones"])
            out = {"delay_s": delay, **({"zones_in": held()} if zones else {})}
            watch = Watch(stack.brains[0])
            time.sleep(0.15)
            stack.silence(back_s)
            time.sleep(0.05)
            t = time.time()
            r = c.post("/mission/stop")
            out.update(stop=answer_of(r), stop_s=round(time.time() - t, 3))
            if zones:
                stack.timer.join()
                out["zones_back_s"] = when(lambda: quiet(held) == ["z1", "z2"], ZONES_S)
                out["zones_sent"] = stack.asks("/world/nogo", t)        # whose: the Stop's thread, the keeper's
            settle(stack)
            out.update(watch.end())
            out["stop_asks"], out["back_at"] = stack.asks("/stop", t), round(stack.t_back - t, 2)
            out["moves_after"] = rel([m["t"] for m in stack.moves(t)], t)
            t2 = time.time()
            again = answer_of(c.post("/mission/stop"))
            time.sleep(0.5)                         # one sent beside the answer is counted too
            out["again"], out["again_sent"] = again["code"], len(stack.asks("/stop", t2))
            out["next"], out["next_moved"] = stack.fresh_start(c)
            return out
    finally:
        stack.close()


def before_run(tree, mode, back_s, _pool, rng):
    """The mission's own `/stop` was answered; the robot server falls silent; a Stop again."""
    stack = Stack(tree, None, mode)
    try:
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
            delay = moving_mission(stack, c, rng)
            first = answer_of(c.post("/mission/stop"))
            stack.silence(back_s)
            time.sleep(0.05)
            t = time.time()
            r = c.post("/mission/stop")
            out = {"delay_s": delay, "first": first, "stop": answer_of(r), "stop_s": round(time.time() - t, 3)}
            settle(stack)
            out["stop_asks"] = stack.asks("/stop", t)
            out["next"], out["next_moved"] = stack.fresh_start(c)
            return out
    finally:
        stack.close()


def wheels(rows):
    """What the board's wheel commands, s after the Stop, say of it. A run counts if the
    wheels turned at the Stop or at any time after it (M121): only one whose wheels stood
    at the Stop and never turned until the watch ended tests nothing."""
    before = [r for r in rows if r[0] < 0]
    turning = bool(before and (before[-1][1] or before[-1][2]))
    moved = any(r[1] or r[2] for r in rows if r[0] >= 0)
    turns = [i for i, r in enumerate(rows) if r[1] or r[2]]
    after = rows[turns[-1] + 1:] if turns else []
    # The last motion's end, whatever came between: 0 when they stood already.
    still_at, cause = (max(0.0, after[0][0]), after[0][3]) if after else (None, None)
    return {"turning_at_stop": turning, "moved_after": moved, "counts": turning or moved,
            "still_at": still_at, "cause": cause, "after": [r for r in rows if r[0] >= 0][:40]}


def board_run(tree, mode, back_s, _pool, rng):
    """When the wheels stand with the `/stop` lost: a mission on the fake board, a Stop
    50 ms into the silence, and the board's own wheel commands until 10 s after the return."""
    stack = BoardStack(tree, None, mode)
    try:
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
            stack.start(c).raise_for_status()
            time.sleep(3 + rng.uniform(0, 1))
            gap.until(stack.turning, gap.MOVES_S, "it never moved")
            stack.silence(back_s)
            time.sleep(0.05)
            t = time.time()
            out = {"stop": answer_of(c.post("/mission/stop")), "stop_s": round(time.time() - t, 3)}
            settle(stack, BOARD_AFTER_S)
            out["watched_s"] = round(time.time() - stack.t_back, 2)
            out.update(wheels(stack.setpoints(t)))
            out["back_at"], out["stop_asks"] = round(stack.t_back - t, 2), stack.asks("/stop", t)
            return out
    finally:
        stack.close()


def term_run(kind, tree, mode, back_s, pool, rng):
    stack = Stack(tree, "record" if kind == "putback" else None, mode)
    try:
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
            if kind == "putback":
                out, t = refused_start(stack, c, pool, 60)
                gap.until(lambda: stack.came("/autonomy/void", t)[1], 10, "no void was sent")
            else:
                out = {"delay_s": moving_mission(stack, c, rng)}
                stack.silence(60)
                time.sleep(0.05)
                out["stop"] = answer_of(c.post("/mission/stop"))
            stack.timer.cancel()
            brain, t_sig = stack.procs[1], time.time()
            brain.send_signal(signal.SIGTERM)
            if kind == "putback":
                time.sleep(back_s)
                stack.back()
            brain.wait(30)
            out["exit_s"], out["code_"] = round(time.time() - t_sig, 2), brain.returncode
            if kind == "stop":
                stack.back()
            time.sleep(1.0)
            out["latch"] = stack.latch()
            return out
    finally:
        stack.close()


def moment_stop(stack, c):
    """The Stop of a `moment` run, and what came after it within QUIET_S."""
    t = time.time()
    r = c.post("/mission/stop")
    out = {"stop": answer_of(r), "stop_s": round(time.time() - t, 3)}
    time.sleep(gap.QUIET_S)
    stops = [p["t"] for p in stack.posts() if p["path"] == "/stop" and p["t"] >= t]
    out["arrived_s"] = round(stops[0] - t, 4) if stops else None
    out["late_moves"] = rel([m["t"] for m in stack.moves(stops[0])], stops[0]) if stops else None
    return out


def moment2_run(tree, dev_tree, seed, note):
    """One `moment` run on servers of its own. Its row is written before the extra start, which has rows of its own."""
    stack = c = None
    note("moment2-began", {})                       # a kill from here on is a miss, never a run made again
    try:
        try:
            stack = Stack(tree, None, "drop")
            c = httpx.Client(base_url=stack.brains[0], timeout=60)
            row = {"delay_s": moving_mission(stack, c, random.Random(seed)), **moment_stop(stack, c)}
        except Exception as e:  # noqa: BLE001 -- a run that broke is a row, not a hole
            note("moment2", {"error": repr(e)})
            return
        note("moment2", row)
        extra_start(stack, c, dev_tree, note)
    finally:
        if c is not None:
            c.close()
        if stack is not None:
            stack.close()


def extra_start(stack, c, dev_tree, note):
    """One more start from where the Stop left the robot: the row `moment2-extra`. Its own Stop, not the
    first of its brain, is timed as the judged one: `moment2-extra-stop`. If the start turned no
    wheel, a new brain of dev's code starts from there: `moment2-dev`. No bar reads any (M125)."""
    cell = "moment2-extra"
    try:
        out = watched_start(stack, c)
        note(cell, out)
        cell = "moment2-extra-stop"
        try:
            note(cell, moment_stop(stack, c))
        except Exception as e:  # noqa: BLE001 -- a brain that hangs: dev's is tried all the same
            note(cell, {"broke": repr(e)})
        if out["first_turn_s"] is None:
            cell = "moment2-dev"
            with httpx.Client(base_url=stack.new_brain(dev_tree), timeout=60) as d:
                note(cell, watched_start(stack, d))
    except Exception as e:  # noqa: BLE001 -- said in the record, and the run stands
        note(cell, {"broke": repr(e)})


def watched_start(stack, c):
    """A start, and the wheels for MOVES_S after its answer, or until its mission is seen to end.
    A start or a status that gets no answer ends no watch: `error` holds the last."""
    p = httpx.get(stack.robot + "/world/pose", timeout=5).json()
    out = {"from": [round(p[k], 2) for k in ("x_m", "y_m", "heading_deg")], "start": None, "ended": None,
           "outcome": None}
    t = time.time()
    try:
        out["start"] = stack.start(c).status_code
    except httpx.HTTPError as e:
        out["error"] = repr(e)
    # A refused start's status is of the mission before.
    taken = out["start"] is not None and 200 <= out["start"] < 300
    until = time.time() + gap.MOVES_S
    while time.time() < until and not out["ended"]:
        if taken:
            try:
                said = c.get("/mission/status", timeout=5).json()
                out.update(ended=not said["running"], outcome=said["outcome"])
            except (httpx.HTTPError, ValueError, KeyError) as e:
                out["error"] = repr(e)
        time.sleep(0.05)
    out["watched_s"] = round(time.time() - t, 2)
    motion = [m for m in gap.old.json_rows(stack.root / "motion") if m["t"] >= t]
    turns = [m["t"] - t for m in motion if m["moving"]]
    # The wheels' last turn: when they stood after it, or the watch's end if they still turn.
    last = None if not turns else out["watched_s"] if motion[-1]["moving"] else round(motion[-1]["t"] - t, 3)
    return {**out, "first_turn_s": round(turns[0], 3) if turns else None, "last_turn_s": last}


def leftovers():
    """The pids of this harness's servers that still run: a kill leaves them, and they load the machine."""
    out = []
    for p in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            words = p.read_bytes().split(b"\0")
        except OSError:                             # it has ended since
            continue
        if b"uvicorn" in words and {b"silent_robot:app", b"stamped_brain:app"} & set(words):
            out.append(int(p.parent.name))
    return sorted(out)


def moment_runs(tree, seeds, note):
    """`moment` runs, one after the other over one pair of servers, until one breaks; how many were made."""
    stack, made = None, 0
    try:
        stack = Stack(tree, None, "drop")
        with httpx.Client(base_url=stack.brains[0], timeout=60) as c:
            for i, seed in seeds:
                made += 1
                delay = moving_mission(stack, c, random.Random(seed))
                note(i, seed, {"delay_s": delay, **moment_stop(stack, c)})
    except Exception as e:  # noqa: BLE001 -- a run that broke is a row, not a hole
        made = max(made, 1)                 # the servers themselves may not have come up
        note(*seeds[made - 1], {"error": repr(e)})
    finally:
        if stack is not None:
            stack.close()
    return made


def time_run(dev_tree, tree, n, warm=3):
    """n pairs over one robot server, the order within a pair alternating."""
    stack = Stack(dev_tree, None, "drop", tree)
    took = {k: ([], []) for k in ("start_ms", "stop_arrives_ms", "stop_ms")}
    try:
        with httpx.Client(base_url=stack.brains[0], timeout=60) as dev, \
                httpx.Client(base_url=stack.brains[1], timeout=60) as branch:
            for i in range(-warm, n):
                for which in ((0, 1) if i % 2 else (1, 0)):
                    c, t = (dev, branch)[which], time.time()
                    stack.start(c).raise_for_status()
                    started = time.time()
                    gap.until(lambda: stack.moves(t), gap.MOVES_S, "it never moved")
                    t_stop = time.time()
                    c.post("/mission/stop").raise_for_status()
                    answered = time.time()
                    came = next(p["t"] for p in stack.posts() if p["path"] == "/stop" and p["t"] >= t_stop)
                    gap.until(lambda: not c.get("/mission/status").json()["running"], 20, "it never ended")
                    if i >= 0:
                        for k, s in (("start_ms", started - t), ("stop_arrives_ms", came - t_stop),
                                     ("stop_ms", answered - t_stop)):
                            took[k][which].append(round(1000 * s, 2))
    finally:
        stack.close()
    return {"pairs": n, **{k: {"dev": d, "branch": b,
                               "median_diff": round(statistics.median(y - x for x, y in zip(d, b)), 2)}
                           for k, (d, b) in took.items()}}


CELLS = {"relatch": relatch_run, "idle": idle_run, "running": running_run,
         "zones": functools.partial(running_run, zones=True), "before": before_run,
         **{f"newer-{k}": functools.partial(newer_run, k) for k in ("stop", "dpad", "start")},
         **{f"term-{k}": functools.partial(term_run, k) for k in ("putback", "stop")}, "board": board_run}
# The cells of one mode, and which of the lengths they take: the put-back's own request waits 10 s.
ONCE = {"zones": max, "before": min, "newer-stop": max, "newer-start": max,
        # On the board the start reads a pose first, 10 s more: then the void lands inside the verb.
        "newer-dpad": lambda backs: max(backs) + 10,
        **{f"term-{k}": lambda _backs: 2.0 for k in ("putback", "stop")}}
# The counted set: cell -> runs of each mode and length. `after` side by side, `alone` one by one.
SETS = {"after": {"relatch": 10, "idle": 10, "running": 10},
        "branch-only": {"zones": 10, "before": 10, **{f"newer-{k}": 10 for k in ("stop", "dpad", "start")},
                        "term-putback": 10, "term-stop": 10},
        "alone": {"moment": 60, "board": 5},
        "moment2": {"moment2": 60}}
SECOND_SEED = 3449001   # bar 5's second count: 60 seeds from here


def jobs_of(cells, modes, backs, seed):
    """(cell, mode, back, i, seed) of every run: the seeds the same on both arms."""
    out, k = [], 0
    for cell, n in cells.items():
        ms, bs = (("drop",), (ONCE[cell](backs),)) if cell in ONCE else (modes, backs)
        if cell in ("moment", "moment2"):
            ms = bs = (None,)
        for i in range(n):
            for m in ms:
                for b in bs:
                    out.append((cell, m, b, i, seed + k))
                    k += 1
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--set", choices=SETS, help="a part of the counted set")
    ap.add_argument("--cells", default="")
    ap.add_argument("--modes", default="drop,frozen,slow")
    ap.add_argument("--back", default="3,13")
    ap.add_argument("--n", type=int, default=1)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--lanes", type=int, default=6)
    ap.add_argument("--arm", default="branch", choices=("dev", "branch"))
    ap.add_argument("--dev", help="`time`: the dev tree")
    ap.add_argument("--repo", default=str(REPO))
    ap.add_argument("--dry-run", action="store_true", help="say what would be made: no server, no row")
    a = ap.parse_args()
    out, code = Path(a.out), reads.code_of(a.repo)
    old = gap.old.json_rows(out)
    done, tried = {key(r) for r in old}, collections.Counter(key(r) for r in old)
    lock = threading.Lock()

    def note(cell, mode, back_s, i, seed, row):
        row = {"arm": a.arm, "cell": cell, "mode": mode, "back_s": back_s, "i": i, "seed": seed, "code": code, **row}
        with lock, open(out, "a") as f:
            f.write(json.dumps(row) + "\n")
            print(json.dumps({k: v for k, v in row.items() if not k.endswith("_ms")}), flush=True)

    timed = "time" in a.cells.split(",") and (code, a.arm, "time", None, None, 0) not in done
    if timed:
        # Before anything runs: a wrong tree is a mistake in the line, not a miss.
        assert a.dev, "`time` needs --dev"
        dev_code = reads.code_of(a.dev)
        if a.n >= TIME_PAIRS:
            assert (dev_code, code) == (bars.CODE["dev"], bars.CODE["branch"]), f"timed on {dev_code} and {code}"
    if a.set:
        assert a.set not in ("alone", "moment2") or a.lanes == 1, "bars 5 and 6 are timed: --lanes 1"
        assert code == bars.CODE[a.arm], f"the count is on {bars.CODE[a.arm]}, this is {code}"
        jobs = jobs_of(SETS[a.set], COUNTED["modes"], COUNTED["back"],
                       SECOND_SEED if a.set == "moment2" else COUNTED["seed"])
    else:
        cells = {c: a.n for c in a.cells.split(",") if c and c != "time"}
        jobs = jobs_of(cells, a.modes.split(","), [float(b) for b in a.back.split(",")], a.seed)
    if any(j[0] == "moment2" for j in jobs):
        assert a.dev and reads.code_of(a.dev) == bars.CODE["dev"], "`moment2` needs --dev, a tree of dev's code"
        assert a.set or not any(j[4] in bars.SECOND_SEEDS for j in jobs), "those seeds are the count's"
        assert all(r["cell"].startswith("moment2") and (r["seed"] in bars.SECOND_SEEDS) is bool(a.set)
                   for r in old), "the second count has files of its own"
    jobs = [j for j in jobs if not {(code, a.arm, cell, *j[1:4]) for cell in (j[0], f"{j[0]}-began")} & done]
    if a.dry_run:
        for (cell, mode, back_s), n in collections.Counter(j[:3] for j in jobs).items():
            print(f"{a.arm} {code} {cell} {mode} {back_s}: {n}")
        print(f"would make {len(jobs)} runs" + (f" and {a.n} timing pairs against {dev_code}" if timed else ""))
        return

    if a.set or (timed and a.n >= TIME_PAIRS):
        assert not leftovers(), f"servers of an earlier run still run, pids {leftovers()}: end them first"

    def one(job):
        cell, mode, back_s, i, seed = job
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            # Those of an earlier call too: a part gone on with gets no new tries.
            attempt = tried[code, a.arm, f"{cell}-uncounted", mode, back_s, i]
            while True:
                try:
                    row = CELLS[cell](a.repo, mode, back_s, pool, random.Random(seed))
                except Exception as e:  # noqa: BLE001 -- a run that broke is a row, not a hole
                    row = {"error": repr(e)}
                if row.get("counts", True) or attempt >= TRIES - 1:
                    break
                # A void before the decision (bar 2), wheels that never turned (bar 6): kept, and
                # run again. bars.py says what else such a run shows.
                note(cell + "-uncounted", mode, back_s, i, seed, {**row, "attempt": attempt})
                attempt += 1
        note(*job, row)

    moments = [(i, seed) for cell, _m, _b, i, seed in jobs if cell == "moment"]
    while moments:
        made = moment_runs(a.repo, moments, lambda i, seed, row: note("moment", None, None, i, seed, row))
        moments = moments[made:]
    for _cell, _m, _b, i, seed in [j for j in jobs if j[0] == "moment2"]:
        moment2_run(a.repo, a.dev, seed, lambda cell, row, i=i, seed=seed: note(cell, None, None, i, seed, row))
    with concurrent.futures.ThreadPoolExecutor(a.lanes) as lanes:
        list(lanes.map(one, [j for j in jobs if j[0] not in ("moment", "moment2")]))
    if timed:
        try:
            row = {"dev_code": dev_code, **time_run(a.dev, a.repo, a.n)}
        except Exception as e:  # noqa: BLE001 -- a miss, and never made again
            row = {"error": repr(e)}
        note("time", None, None, 0, 0, row)


TIME_PAIRS = 100        # bar 7's: so many, and the timing is the counted one
TRIES = 3               # of a run that tests nothing (`counts` false); a miss or an error is never made again


def key(row):
    """Its code too: a row of older code never stands in for a run."""
    return (row["code"], row["arm"], row["cell"], row["mode"], row["back_s"], row["i"])


if __name__ == "__main__":
    main()
