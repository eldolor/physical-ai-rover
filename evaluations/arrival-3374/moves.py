# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/arrival-3374/moves.py

3.444.D: which moves make the extra contacts with low things that 3.444.C's
fix rows show. It runs held pairs of `wrong.py` again through `wrong.py`'s own
child, with a trace that reads the world and the agent and steers nothing, and
checks each row against its sealed one. The definitions, the three rules and
what each leads to are in
`docs/plans/ros-alignment/3.444-held-turn-unused.md`, "3.444.D".

    python evaluations/arrival-3374/moves.py starts
    python evaluations/arrival-3374/moves.py chances
    python evaluations/arrival-3374/moves.py trial --base BASE --fix FIX [--n N]
    python evaluations/arrival-3374/moves.py run --base BASE --fix FIX [--minutes M]
    python evaluations/arrival-3374/moves.py status
    python evaluations/arrival-3374/moves.py read

`run` goes on from its rows, starts no mission after M minutes and keeps every
finished row on SIGTERM to the pid in results/moves/run.pid. Exit codes: 0 done,
3 missions are left, 5 more than 5 pairs are out, 6 more than 5 missions errored a
first time, 1 a refusal or a crash. Neither `trial` nor `run` prints a contact.
Rows are packed (`wrong.seal`). `read` refuses until every row is in, committed
and pushed. Records only.
"""

import contextlib
import fcntl
import io
import json
import math
import os
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import pair
import unused
import wrong

Refused = wrong.Refused
OUT = HERE / "results/moves"
SIDES = ("base", "fix")
COMMITS = {"base": wrong.BASE, "fix": wrong.FIX}
TEN = 10
MANY_HELD = 6                   # held turns on the fix: the 152 have this many or more
DRAW_N = 60
SEEDS = {"many": "3444d-many", "few": "3444d-few"}
TRIAL_SEED, BOOT_SEED, CHANCE_SEED = "3444d-trial", 3444, 34441
LIST_SHA = "95e49e934e495c5f"
MAX_FIRST_ERRORS = MAX_OUT = 5
LEFT, TOO_MANY_OUT, TOO_MANY_ERRORS = 3, 5, 6
LOOSE = {"wall_s", "ran"}

# The rules (the section, "The three answers").
AWAY_CM = 60.0                  # an encounter ends once the chassis was this far from the thing
AWAY_BESIDE = (10.0, 30.0, 60.0, 100.0)     # printed; only AWAY_CM is in a rule
RETURNS_MIN = 2 / 3
NOT_PRESSED_MIN = 1 / 2
ONE_MIN = 1 / 2
AHEAD = 2.0                     # the largest kind is at least this many times the next
AGREE = 0.90                    # of the resamples
BOOTS = 2000

CLASSES = ("goal: approach", "goal: other", "close-in: forward", "close-in: turn", "face",
           "back-off: reverse", "back-off: turn", "back-off: forward", "escape", "other")


# ---------- the trace (in the mission's own process) ----------

def kind_of(part, item, rest, action):
    """(class, detail) of one of explore's verbs. `part`: "close-in", "pending"
    or None; `item`: what `_do_pending` took; `rest`: what is queued behind it.
    A bare REVERSE or FORWARD is told apart by what follows it."""
    if part == "close-in":
        return ("close-in: forward" if action == "FORWARD" else "close-in: turn"), action
    if part != "pending" or item is None:
        return "other", str(action)
    if isinstance(item, tuple):
        if item[0] != "FACE":
            return "escape", f"{item[0]} {action}"
        to = {True: "target", "glimpse": "glimpse", None: "look"}[item[4] if len(item) > 4 else None]
        backed = len(item) > 3 and item[3]
        return ("back-off: turn" if backed else "face"), f"{to} {action}"
    if item not in ("REVERSE", "FORWARD"):
        return "other", str(item)
    behind = rest[0] if rest else None
    if behind == ("CREEP",):
        return "escape", item
    if item == "FORWARD":
        return "back-off: forward", item
    after = isinstance(behind, tuple) and behind[0] == "FACE" and len(behind) > 3 and behind[3]
    return "back-off: reverse", "REVERSE for a refused turn" if after else "REVERSE on giving up"


class Trace:
    """Wraps the classes from outside; one mission a process. It reads the
    world's pose, the judge's `touching` and the agent's own fields, never a
    sensor, so it moves no seeded draw."""

    def __init__(self, log=False):
        self.agent = self.judge = None
        self.parts, self.movers = [], []
        self.contacts, self.touching, self.near = [], set(), False
        self.known = {}                 # low cell: how far since its last contact, and when
        self.by = {}
        self.at = 0.0
        self.stepped = (0.0, False, 0.0, 0.0)       # dt, blocked, metres, degrees
        self.driven = 0.0
        self.goal, self.goal_n, self.goal_counted = None, 0, -1      # the agent's, and its number
        self.log = [] if log else None

    def tally(self, cls):
        return self.by.setdefault(cls, {"contacts": 0, "moves": 0, "near_s": 0.0, "press_s": 0.0,
                                        "dist_m": 0.0, "turn_deg": 0.0})

    @contextlib.contextmanager
    def moving(self, cls, detail, **what):
        """Everything the body does inside is this move's. `what`: the verb and
        what it asked, or the goal's place and number. A goal drives in many
        polls of a second and is one move."""
        move = {"cls": cls, "detail": detail, "steps": 0, "dist": 0.0, "turn": 0.0, "press": 0.0,
                "what": what or None}
        world, t0 = (self.judge.world, self.judge.world.sim_time) if self.judge else (None, 0.0)
        self.movers.append(move)
        try:
            yield move
        finally:
            self.movers.pop()
            if move["steps"] and what.get("n") != self.goal_counted:
                self.tally(cls)["moves"] += 1
                self.goal_counted = what.get("n", self.goal_counted)
            if self.log is not None and world is not None and (move["steps"] or "action" in what):
                self.log.append([round(t0, 2), round(world.sim_time, 2), cls, detail, what or None,
                                 round(move["dist"], 3), round(move["turn"], 1), round(move["press"], 2),
                                 round(world.x, 3), round(world.y, 3), round(math.degrees(world.theta), 1),
                                 sorted(self.touching)])

    def after_step(self, s37, judge):
        """After the judge's own check of one integration step."""
        w = judge.world
        dt, blocked, metres, degrees = self.stepped
        self.stepped = (0.0, False, 0.0, 0.0)
        move = self.movers[-1] if self.movers else {"cls": "other", "detail": "no move", "steps": 0,
                                                    "dist": 0.0, "turn": 0.0, "press": 0.0, "what": None}
        now = {c for c, on in judge.touching.items() if on and c in judge.low}
        outline = s37.chassis(w.x, w.y, w.theta)

        def gap(c):
            return s37.gap(outline, s37.square(*c)) * s37.CELL_CM
        by = self.tally(move["cls"])
        # Standing still since the last step: as that step left it.
        idle = max(w.sim_time - self.at - dt, 0.0)
        if self.near:
            self.tally("other")["near_s"] += idle
        self.at = w.sim_time
        self.near = any(gap(c) <= s37.CONTACT_CM for c in now)
        if self.near:
            by["near_s"] += dt
            if blocked:
                by["press_s"] += dt
                move["press"] += dt
        by["dist_m"] += abs(metres)
        by["turn_deg"] += abs(degrees)
        move["steps"] += 1
        move["dist"] += abs(metres)
        move["turn"] += degrees
        self.driven += abs(metres)
        for c, seen in self.known.items():
            # The gap is never more than the centre's distance less the half-width.
            if s37._point_square(w.x, w.y, c) * s37.CELL_CM - 11.55 > seen["away"]:
                seen["away"] = max(seen["away"], gap(c))
        for c in sorted(now - self.touching):
            seen = self.known.get(c)
            by["contacts"] += 1
            self.contacts.append({
                "t": round(w.sim_time, 2), "cell": list(c), "name": w.objects.get(c),
                "cls": move["cls"], "detail": move["detail"], "motion": judge._motion(),
                "what": move["what"], "at": [round(w.x, 3), round(w.y, 3), round(math.degrees(w.theta), 1)],
                "same": bool(self.contacts) and self.contacts[-1]["cell"] == list(c),
                "away_cm": None if seen is None else round(seen["away"], 2),
                "since_s": None if seen is None else round(w.sim_time - seen["t"], 2),
                "driven_m": None if seen is None else round(self.driven - seen["driven"], 3)})
            self.known[c] = {"away": 0.0, "t": w.sim_time, "driven": self.driven}
        self.touching = now

    def install(self):
        from brain.explore import ExploreAgent
        from robot.safety import SafetyController
        from sim.mock_robot import MockRobot
        s37, trace = pair._sweep()._load_3237(), self
        step, check, lidar_nav = MockRobot.step, s37.Judge.check, s37.lidar_nav
        execute = SafetyController.check_and_execute
        choose, close_in, pending = (ExploreAgent._choose_tick, ExploreAgent._close_in,
                                     ExploreAgent._do_pending)

        def stepped(robot, dt):
            out = step(robot, dt)
            trace.stepped = (dt, bool(out.get("blocked")), out.get("moved_m", 0.0), out.get("turned_deg", 0.0))
            return out

        def checked(judge):
            trace.judge = judge
            out = check(judge)
            trace.after_step(s37, judge)
            return out

        def nav_of(*a, **kw):
            nav = lidar_nav(*a, **kw)
            drive = nav.get_goal

            def get_goal():
                goal = getattr(trace.agent, "_goal", None)
                kind = goal["kind"] if goal else "not the agent's"
                if goal is not None and goal is not trace.goal:
                    trace.goal, trace.goal_n = goal, trace.goal_n + 1
                place = {"n": 0} if goal is None else {
                    "n": trace.goal_n, "goal": [round(goal["x_m"], 2), round(goal["y_m"], 2)]}
                with trace.moving("goal: approach" if kind == "approach" else "goal: other", kind, **place):
                    return drive()
            nav.get_goal = get_goal
            return nav

        def vetted(safety, action, **kw):
            part, item, rest = trace.parts[-1] if trace.parts else (None, None, ())
            cls, detail = kind_of(part, item, rest, action)
            with trace.moving(cls, detail, action=action, **kw):
                return execute(safety, action, **kw)

        def chosen(agent, frame, scene):
            trace.agent = agent
            return choose(agent, frame, scene)

        def closing(agent, *a, **kw):
            with trace.part("close-in"):
                return close_in(agent, *a, **kw)

        def queued(agent):
            queue = list(agent._pending)
            with trace.part("pending", queue[0] if queue else None, queue[1:]):
                return pending(agent)
        MockRobot.step, s37.Judge.check, s37.lidar_nav = stepped, checked, nav_of
        SafetyController.check_and_execute = vetted
        ExploreAgent._choose_tick, ExploreAgent._close_in, ExploreAgent._do_pending = chosen, closing, queued
        return self

    @contextlib.contextmanager
    def part(self, name, item=None, rest=()):
        self.parts.append((name, item, rest))
        try:
            yield
        finally:
            self.parts.pop()

    def said(self, row):
        """The trace beside the row, or why it cannot stand for it."""
        w = self.judge.world
        if self.near:
            self.tally("other")["near_s"] += max(w.sim_time - self.at, 0.0)
        if len(self.contacts) != self.judge.low_events or self.judge.low_events != row["low_contacts"]:
            raise RuntimeError("the trace's contacts are not the judge's")
        by = {k: {f: round(v, 4) for f, v in t.items()} for k, t in self.by.items()}
        return {"contacts": self.contacts, "by": by, "log": self.log}


def child(start, log):
    """One traced mission through `wrong.py`'s own child. Prints one line, for
    the parent alone."""
    trace, said = Trace(log).install(), io.StringIO()
    with contextlib.redirect_stdout(said):
        wrong.child_one("A2", start)
    row = json.loads(said.getvalue().splitlines()[-1])
    if not pair.errored(row):
        row["moves"] = trace.said(row)
    print("\n" + json.dumps(row), flush=True)


# ---------- the starts ----------

def sealed(is_committed=unused.committed):
    """(the 400 held keys in the list's order, {key: (base row, fix row)}): the
    counted rows of 3.444.C, read through `wrong.py`."""
    for name in (("A2", "base"), ("A2", "fix")):
        path = wrong.OUT / f"{'-'.join(name)}.sealed"
        if not is_committed(path):
            raise Refused(f"{path} is not committed and pushed")
    keys = [wrong.key_of(s) for s in wrong.listed()]
    store = wrong.Store(wrong.OUT, wrong.repeat_pick(keys))
    held = wrong.first_held(keys, store)
    return held, {k: wrong.unit(store, "pairs", k) for k in held}


def rise(unit):
    return unit[1]["low_contacts"] - unit[0]["low_contacts"]


def draw(held, units, n=DRAW_N):
    """The ten largest rises, ties to the earlier in the list; the two strata by
    the fix's held turns; a random draw of each. The ten are not taken out of
    the strata: a draw that skipped them would not stand for the 400."""
    at = {k: i for i, k in enumerate(held)}
    ten = sorted(held, key=lambda k: (-rise(units[k]), at[k]))[:TEN]
    strata = {"many": [k for k in held if units[k][1]["held_turns"] >= MANY_HELD],
              "few": [k for k in held if units[k][1]["held_turns"] < MANY_HELD]}
    drawn = {s: sorted(random.Random(SEEDS[s]).sample(ks, min(n, len(ks))), key=at.get)
             for s, ks in strata.items()}
    return {"ten": ten, "drawn": drawn, "strata": strata}


def listed(out=OUT):
    path = Path(out) / "starts.json"
    if not path.exists() or unused.sha(path) != LIST_SHA:
        raise Refused(f"{path} is not the pinned list {LIST_SHA}")
    return json.loads(path.read_text())


def order(plan, size):
    """What runs, in order: the ten, the two draws, then, with `all`, the rest."""
    keys = [*plan["ten"], *plan["drawn"]["many"], *plan["drawn"]["few"]]
    if size == "all":
        rest = {k for ks in plan["strata"].values() for k in ks}
        keys += [k for k in plan["held"] if k in rest]
    return list(dict.fromkeys(keys))


# ---------- rows ----------

def harness():
    return {"moves": unused.sha(Path(__file__)), "moves_list": LIST_SHA, **wrong.harness()}


class Rows:
    """`base.sealed` and `fix.sealed`: every try of every mission, in order."""

    def __init__(self, out, now, repair=False):
        self.out, self.now, self.lock = Path(out), now, threading.RLock()
        self.tries = {side: {} for side in SIDES}
        for side in SIDES:
            for line in wrong.Store.lines(self.path(side), repair):
                self.keep(side, wrong.unseal(line))

    def path(self, side):
        return self.out / f"{side}.sealed"

    def keep(self, side, row):
        if row["ran"]["harness"] != self.now or row["ran"]["commit"] != COMMITS[side]:
            raise Refused(f"{self.path(side)} holds rows of other code; move it first")
        self.tries[side].setdefault(row["key"], []).append(row)

    def add(self, side, row):
        with self.lock:
            self.keep(side, row)
            with self.path(side).open("a") as f:
                f.write(wrong.seal(row) + "\n")
                f.flush()
                os.fsync(f.fileno())

    def row(self, side, key):
        """The standing row: a clean first one or the second. None while owed."""
        got = self.tries[side].get(key, [])
        return None if not got or (len(got) == 1 and pair.errored(got[0])) else got[-1]

    def first_errors(self):
        with self.lock:
            return sum(pair.errored(t[0]) for by in self.tries.values() for t in by.values())

    def out_of(self, keys):
        """{key: why} of the pairs left out: a side errored twice, or its row is
        not its sealed one in every field but the wall time."""
        with self.lock:
            out = {}
            for k in keys:
                for side in SIDES:
                    row = self.row(side, k)
                    if row is not None and (pair.errored(row) or row["differs"]):
                        why = "errored twice" if pair.errored(row) else f"not its sealed row in {row['differs']}"
                        out[k] = "; ".join([*([out[k]] if k in out else []), f"{side}: {why}"])
            return out


def differs(row, was):
    """The fields of a traced row that are not its sealed row's."""
    mine = {k: v for k, v in row.items() if k not in ("moves", "differs")}
    return pair.differing(mine, was, LOOSE)


def need_yes(out, now, is_committed=unused.committed):
    """The size session management said yes to. yes.json holds its message and
    the hashes of this harness, and all of it is in git and pushed."""
    path = Path(out) / "yes.json"
    said = json.loads(path.read_text()) if path.exists() else {}
    if not said.get("message") or said.get("harness") != now or said.get("size") not in ("all", "draws"):
        raise Refused(f"{path} holds no yes to this harness and list, or names no size")
    for p in (path, Path(out) / "starts.json",
              *(HERE / f"{n}.py" for n in ("moves", "wrong", "unused", "pair", "diagnose"))):
        if not is_committed(p):
            raise Refused(f"{p} is not committed and pushed")
    return said["size"]


# ---------- running ----------

def fly(root, start, running, stopping, *words, file=__file__):
    """One mission in its own process, with that tree's code (`wrong.mission`
    for this file's child). Its row, an errored one, or None when we stopped it."""
    key = wrong.key_of(start)
    proc = subprocess.Popen([sys.executable, str(Path(file).resolve()), *words],
                            env=wrong.env_for(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, errors="replace", start_new_session=True)
    running.add(proc)
    try:
        if stopping.is_set():
            wrong.end(proc)
        try:
            text, said = proc.communicate(timeout=wrong.LOST_S)
        except subprocess.TimeoutExpired:
            wrong.end(proc)
            _, said = proc.communicate()
            return {"key": key, "outcome": "exception", "error": f"no row in {wrong.LOST_S / 60:g} min",
                    "trace": said[-wrong.TRACE_CHARS:]}
    finally:
        running.discard(proc)
    if stopping.is_set() and proc.returncode:
        return None
    if proc.returncode == wrong.WRONG_TREE:
        raise Refused(f"a mission did not run {root}'s code")
    try:
        if proc.returncode:
            raise ValueError(f"exit code {proc.returncode}")
        return {**json.loads(text.splitlines()[-1]), "key": key}
    except (ValueError, IndexError) as e:
        return {"key": key, "outcome": "exception", "error": f"no row: {e}"[:300],
                "trace": said[-wrong.TRACE_CHARS:]}


def child_words(start, log):
    return "child", json.dumps(start), "log" if log else "-"


def workers(todo, do, stop, n=4):
    """`do` over `todo` in order, `n` at a time, none once `stop()`. The first
    fault stops the rest and is raised."""
    left, lock, faults = iter(todo), threading.Lock(), []

    def work():
        try:
            while True:
                with lock:
                    one = next(left, None)
                    if one is None or stop() or faults:
                        return
                do(one)
        except BaseException as e:  # noqa: BLE001 -- raised again below
            faults.append(e)
    threads = [threading.Thread(target=work, daemon=True) for _ in range(n)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            while t.is_alive():         # so that a signal reaches the main thread
                t.join(0.5)
    except KeyboardInterrupt:
        return threads, True
    if faults:
        raise faults[0]
    return threads, False


def run(roots, minutes=None, out=OUT, one=fly):
    out, now = Path(out), harness()
    if (out / "read.json").exists():
        raise Refused(f"{out / 'read.json'} exists: the rows are read, and none is added")
    plan = listed(out)
    size = need_yes(out, now)
    for side in SIDES:
        if wrong.commit_at(roots[side]) != COMMITS[side]:
            raise Refused(f"{roots[side]} is not at {COMMITS[side][:9]}")
    held, units = sealed()
    if {**draw(held, units), "held": held} != plan:
        raise Refused("the list is not what the sealed rows give")
    starts = {wrong.key_of(s): s for s in wrong.listed()}
    keys, ten = order(plan, size), set(plan["ten"])
    until = math.inf if minutes is None else time.time() + minutes * 60
    stopping, running, here = threading.Event(), set(), wrong.container()
    lock = (out / "run.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise Refused(f"another run is writing to {out}") from None
    rows = Rows(out, now, repair=True)

    def stop():
        return (stopping.is_set() or time.time() >= until or rows.first_errors() > MAX_FIRST_ERRORS
                or len(rows.out_of(keys)) > MAX_OUT)

    def do(task):
        key, side = task
        began = time.time()
        row = one(roots[side], starts[key], running, stopping, *child_words(starts[key], key in ten))
        if row is None:
            return
        if wrong.commit_at(roots[side]) != COMMITS[side] or harness() != now:
            raise Refused("the code changed while a mission ran; its row is not kept")
        if not pair.errored(row):
            row["differs"] = differs(row, units[key][SIDES.index(side)])
        row["ran"] = {"container": here, "commit": COMMITS[side], "harness": now, "at": round(began, 1),
                      "try": len(rows.tries[side].get(key, [])) + 1}
        rows.add(side, row)
        print(f"{side} {key}: {time.time() - began:.0f} s"
              + (f", ERRORED: {row.get('error') or row.get('outcome')}" if pair.errored(row)
                 else f", NOT ITS SEALED ROW in {row['differs']}" if row["differs"] else ""),
              file=sys.stderr, flush=True)

    def todo(owed):
        """`owed`: a first try that errored; its second runs alone."""
        return [(k, s) for k in keys for s in SIDES
                if rows.row(s, k) is None and bool(rows.tries[s].get(k)) == owed]
    pid, threads = out / "run.pid", []
    pid.write_text(f"{os.getpid()}\n")
    try:
        for owed, n in ((True, 1), (False, 4), (True, 1)):
            threads, stopped = workers(todo(owed), do, stop, n)
            if stopped:
                break
    except KeyboardInterrupt:           # SIGTERM or Ctrl-C (`pair.listen`)
        pass
    finally:
        stopping.set()
        for proc in list(running):
            wrong.end(proc)
        for t in threads:               # one may hold a finished mission's row
            if t.ident is not None:
                t.join(30)
        pid.unlink(missing_ok=True)
    print(json.dumps(progress(rows, keys)), file=sys.stderr, flush=True)
    if rows.first_errors() > MAX_FIRST_ERRORS:
        return TOO_MANY_ERRORS
    if len(rows.out_of(keys)) > MAX_OUT:
        return TOO_MANY_OUT
    return LEFT if todo(True) or todo(False) else 0


def progress(rows, keys):
    """How far it is. No contact."""
    return {"missions": 2 * len(keys), "in": sum(rows.row(s, k) is not None for k in keys for s in SIDES),
            "first_errors": rows.first_errors(), "out": rows.out_of(keys)}


def trial(roots, n=10):
    """Times the trace and shows that it changes nothing, on starts of
    3.444.B's hundred, none of them one of the 400. Each start runs four times:
    both sides, plain and traced. It prints seconds and yes or no, never a contact."""
    data = json.loads((unused.OUT / "pick.json").read_text())["first100"]
    ours = set(sealed()[0])
    starts = [[p[2], float(p[3]), float(p[4]), int(p[5])] for p in (k.split() for k in data)]
    starts = [s for s in starts if wrong.key_of(s) not in ours]
    picked = random.Random(TRIAL_SEED).sample(starts, n)
    got, running, stopping = {}, set(), threading.Event()

    def do(task):
        start, side, traced = task
        began = time.time()
        words = child_words(start, True) if traced else ("child-one", "A2", json.dumps(start))
        row = fly(roots[side], start, running, stopping, *words,
                  file=__file__ if traced else wrong.__file__)
        got[wrong.key_of(start), side, traced] = row, time.time() - began
    todo = [(s, side, traced) for s in picked for side in SIDES for traced in (False, True)]
    try:
        workers(todo, do, stopping.is_set)
    finally:
        stopping.set()
        for proc in list(running):
            wrong.end(proc)
    out = {"n": len(todo), "same": 0, "not_same": [], "errored": [], "largest_row_bytes": 0}
    seconds = {False: [], True: []}
    for (key, side, traced), (row, s) in sorted(got.items()):
        seconds[traced].append(s)
        if pair.errored(row):
            out["errored"].append([key, side, traced, row.get("error"), row.get("trace", "")[-600:]])
        elif traced:
            out["largest_row_bytes"] = max(out["largest_row_bytes"], len(wrong.seal(row)))
            fields = differs(row, got[key, side, False][0])
            out["same"] += not fields
            out["not_same"] += [[key, side, fields]] if fields else []
    for traced, s in seconds.items():
        out["traced_s" if traced else "plain_s"] = {"mean": round(sum(s) / len(s), 1), "max": round(max(s), 1)}
    return out


# ---------- reading ----------

def encounters(contacts, away=AWAY_CM):
    """The judge's count with `away` in place of its 3 cm: a contact is new when
    it is the thing's first, or the chassis has been `away` from it since."""
    return sum(c["away_cm"] is None or c["away_cm"] >= away for c in contacts)


def total(row, field):
    return sum(t[field] for t in row["moves"]["by"].values())


def numbers(units):
    """One line a pair: fix less base, of everything a rule reads."""
    import numpy as np

    def of(k, fn):
        return fn(units[k][1]) - fn(units[k][0])
    keys = list(units)
    return {"kinds": np.array([[of(k, lambda r, c=c: r["moves"]["by"].get(c, {}).get("contacts", 0))
                                for c in CLASSES] for k in keys], float).reshape(len(keys), len(CLASSES)),
            "enc": np.array([of(k, lambda r: encounters(r["moves"]["contacts"])) for k in keys], float),
            "press": np.array([round(of(k, lambda r: total(r, "press_s")), 3) for k in keys], float)}


def shares(d, weight):
    """(the rise, its returns, its part in missions that pressed no longer, the
    rise in seconds pressing, each kind's rise), weighted by `weight` (n, or
    resamples by n)."""
    x = d["kinds"].sum(1)
    rose = weight @ x
    with_ = weight @ (x - d["enc"]), weight @ (x * (d["press"] <= 0)), weight @ d["press"], weight @ d["kinds"]
    return rose, *with_


def answer(rose, returns, quiet, pressed, kinds):
    """The one rule, on totals. "count", a kind of move, None for neither, or
    "no rise"."""
    if rose <= 0:
        return "no rise"
    if (returns >= RETURNS_MIN * rose - 1e-9 and quiet >= NOT_PRESSED_MIN * rose - 1e-9
            and pressed <= 1e-6):
        return "count"
    first, second = sorted(range(len(kinds)), key=lambda i: -kinds[i])[:2]
    if kinds[first] >= ONE_MIN * rose - 1e-9 and kinds[first] >= AHEAD * kinds[second] - 1e-9:
        return CLASSES[first]
    return None


def resamples(strata, boots=BOOTS, seed=BOOT_SEED):
    """`boots` rows of how often each pair is drawn, drawn within its stratum."""
    import numpy as np
    rng, strata = np.random.default_rng(seed), np.asarray(strata)
    out = np.zeros((boots, len(strata)))
    for s in np.unique(strata):
        at = np.flatnonzero(strata == s)
        out[:, at] = rng.multinomial(len(at), [1 / len(at)] * len(at), size=boots)
    return out


def decide(d, weight, drawn):
    """The answer and how often the resamples give the same one."""
    point = answer(*shares(d, weight))
    rose, returns, quiet, pressed, kinds = shares(d, drawn * weight)
    said = [answer(rose[b], returns[b], quiet[b], pressed[b], kinds[b]) for b in range(len(drawn))]
    agree = sum(s == point for s in said) / len(said)
    names = {"count": "mostly the count", None: "no single cause"}
    settled = agree >= AGREE and point not in ("no rise", "other")     # "other" is no move
    return {"answer": names.get(point, f"one kind of move: {point}") if settled else "not settled",
            "point": "neither" if point is None else point, "agree": round(agree, 3)}


def carriers(units, cls, weights):
    """How few pairs, largest rise first, hold half of a kind's rise, and in how
    many houses. Weighted as the rule is."""
    rose = {k: weights[k] * (b["moves"]["by"].get(cls, {}).get("contacts", 0)
                             - a["moves"]["by"].get(cls, {}).get("contacts", 0))
            for k, (a, b) in units.items()}
    half, got, keys = sum(rose.values()) / 2, 0, []
    for k in sorted(rose, key=lambda k: -rose[k]):
        if got >= half:
            break
        got += rose[k]
        keys.append(k)
    return {"pairs": len(keys), "houses": len({str(k).split()[0] for k in keys})}


def details(units, weights):
    """{finer name: contacts, encounters}, both sides, from the contacts themselves.
    Weighted as the rule is."""
    out = {}
    for k, pair_ in units.items():
        for i, row in enumerate(pair_):
            for c in row["moves"]["contacts"]:
                got = out.setdefault(f"{c['cls']} | {c['detail']}", {"contacts": [0, 0], "encounters": [0, 0]})
                got["contacts"][i] += weights[k]
                got["encounters"][i] += weights[k] * (c["away_cm"] is None or c["away_cm"] >= AWAY_CM)
    return {k: {f: [round(v, 2) for v in by] for f, by in got.items()} for k, got in sorted(out.items())}


def beside(units, weights=None):
    """The numbers next to the rule, both sides, no bar."""
    keys = list(units)
    weights = weights or dict.fromkeys(keys, 1.0)

    def add(i, fn):
        return round(sum(weights[k] * fn(units[k][i]) for k in keys), 2)

    def both(fn):
        return [add(0, fn), add(1, fn)]
    out = {"n": len(keys), "contacts": both(lambda r: r["low_contacts"]),
           "near_s": both(lambda r: total(r, "near_s")), "press_s": both(lambda r: total(r, "press_s")),
           "dist_m": both(lambda r: total(r, "dist_m")), "held_turns": both(lambda r: r["held_turns"]),
           "sim_s": both(lambda r: r["sim_s"]),
           "same_thing": both(lambda r: sum(c["same"] for c in r["moves"]["contacts"])),
           "encounters": {f"{a:g}": both(lambda r, a=a: encounters(r["moves"]["contacts"], a))
                          for a in AWAY_BESIDE},
           "kinds": {c: {f: both(lambda r, c=c, f=f: r["moves"]["by"].get(c, {}).get(f, 0))
                         for f in ("contacts", "moves", "near_s", "press_s", "dist_m")} for c in CLASSES}}
    a, b = out["contacts"]
    metres = out["dist_m"]
    # What the base's contacts a metre would give over the fix's extra metres.
    out["rise_by_distance"] = round(a / metres[0] * (metres[1] - metres[0]), 1) if metres[0] else None
    return out


def verdict(plan, size, rows):
    left_out = rows.out_of(order(plan, size))
    of = {k: s for s, ks in plan["strata"].items() for k in ks}

    def units(keys):
        return {k: tuple(rows.row(s, k) for s in SIDES) for k in keys if k not in left_out}
    judged = plan["strata"] if size == "all" else plan["drawn"]
    got = {s: units(ks) for s, ks in judged.items()}
    every = {k: u for by in got.values() for k, u in by.items()}
    weights = {k: len(plan["strata"][of[k]]) / len(got[of[k]]) for k in every}
    if size == "all":
        weights = dict.fromkeys(every, 1.0)
    import numpy as np
    d, w = numbers(every), np.array([weights[k] for k in every])
    rose, returns, quiet, pressed, kinds = shares(d, w)
    said = decide(d, w, resamples([of[k] for k in every]))
    return {"size": size, **said, "left_out": left_out,
            "rise": round(float(rose), 2), "returns": round(float(returns), 2),
            "in_missions_that_pressed_no_longer": round(float(quiet), 2),
            "press_s": round(float(pressed), 2), "carriers": {c: carriers(every, c, weights) for c in CLASSES},
            "details": details(every, weights),
            "kinds": {c: round(float(v), 2) for c, v in zip(CLASSES, kinds)},
            "beside": beside(every, weights),
            "strata": {s: beside(u) for s, u in got.items()},
            "drawn": {s: beside(units(ks)) for s, ks in plan["drawn"].items()},
            "ten": {k: beside({k: u}) for k, u in units(plan["ten"]).items()}}


def read(out=OUT, is_committed=unused.committed):
    out, now = Path(out), harness()
    if (out / "read.json").exists():        # one reading, of the size the yes named
        raise Refused(f"{out / 'read.json'} exists")
    plan, size = listed(out), need_yes(out, now, is_committed)
    rows, keys = Rows(out, now), order(plan, size)
    said = progress(rows, keys)
    if said["in"] < said["missions"] or len(said["out"]) > MAX_OUT:
        raise Refused(f"not every run is in, or too many pairs are out, so nothing is read: {said}")
    for side in SIDES:
        if not is_committed(rows.path(side)):
            raise Refused(f"{rows.path(side)} is not committed and pushed")
    return verdict(plan, size, rows)


# ---------- what the rules can tell apart ----------

def chance(args):
    """One line of `chances`, with its own seed."""
    import numpy as np
    size, what, p, sims, boots = args
    held, units = sealed()
    plan = draw(held, units)
    rng = np.random.default_rng([CHANCE_SEED, size == "all", what == "kind", round(p * 10)])
    x = {k: rise(units[k]) for k in held}
    of = {k: s for s, ks in plan["strata"].items() for k in ks}
    tally = {}
    for _ in range(sims):
        if size == "all":
            keys, w = held, np.ones(len(held))
        else:                           # the draw is chance too
            keys = [k for ks in plan["strata"].values() for k in rng.choice(ks, DRAW_N, replace=False)]
            w = np.array([len(plan["strata"][of[k]]) / DRAW_N for k in keys])
        rose = np.array([x[k] for k in keys], float)
        mine = rng.random(len(keys)) < p
        if what == "kind":
            at, enc = np.where(mine, 0, rng.integers(1, 4, len(keys))), rose
        else:
            at, enc = rng.integers(0, 4, len(keys)), np.where(mine, 0.0, rose)
        kinds = np.zeros((len(keys), len(CLASSES)))
        kinds[np.arange(len(keys)), at] = rose
        said = decide({"kinds": kinds, "enc": enc, "press": np.zeros(len(keys))}, w,
                      resamples([of[k] for k in keys], boots, int(rng.integers(1 << 31))))["answer"]
        if said.startswith("one kind"):
            said = "that kind" if said.endswith(CLASSES[0]) and what == "kind" else "another kind"
        tally[said] = tally.get(said, 0) + 1
    return [size, what, p, {k: round(v / sims, 2) for k, v in sorted(tally.items())}]


def chances(sims=300, boots=300):
    """How often each size gives each answer when the truth is a known share.
    From the sealed rises alone, no move. Each mission's whole rise, up or down,
    is of one kind: the one asked about with chance `p`, else one of three others.
    That clumping is the worst case. With `count` the returns are clumped so, and
    no mission pressed longer."""
    from multiprocessing import Pool
    todo = [(size, what, p, sims, boots) for size in ("all", "draws") for what in ("kind", "count")
            for p in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0)]
    with Pool(4) as pool:
        return pool.map(chance, todo, 1)


def main(argv):
    if argv[:1] == ["child"] and len(argv) == 3:
        return child(json.loads(argv[1]), argv[2] == "log")
    words, flags = argv[:1], dict(zip(argv[1::2], argv[2::2]))
    if len(argv) % 2 != 1 or set(flags) - {"--base", "--fix", "--minutes", "--n"}:
        raise SystemExit(__doc__)
    cmd = words[0]
    if cmd == "starts" and not flags:
        path = OUT / "starts.json"
        if path.exists():
            raise Refused(f"{path} exists")
        held, units = sealed()
        OUT.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({**draw(held, units), "held": held}, separators=(",", ":")) + "\n")
        return print(path, unused.sha(path))
    if cmd == "chances" and not flags:
        return print("\n".join(map(json.dumps, chances())))
    if cmd == "status" and not flags:
        rows, plan = Rows(OUT, harness()), listed()
        said = json.loads((OUT / "yes.json").read_text()) if (OUT / "yes.json").exists() else {}
        return print(json.dumps(progress(rows, order(plan, said.get("size", "all"))), indent=1))
    if cmd == "read" and not flags:
        said = read()
        (OUT / "read.json").write_text(json.dumps(said, indent=1) + "\n")
        return print(json.dumps(said, indent=1))
    if cmd in ("run", "trial") and {"--base", "--fix"} <= set(flags):
        roots = {s: Path(flags[f"--{s}"]).resolve() for s in SIDES}
        pair.listen()
        if cmd == "trial" and "--minutes" not in flags:
            return print(json.dumps(trial(roots, int(flags.get("--n", 10))), indent=1))
        if cmd == "run" and "--n" not in flags:
            minutes = flags.get("--minutes")
            raise SystemExit(run(roots, None if minutes is None else float(minutes)))
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
