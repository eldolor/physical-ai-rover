# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/arrival-3374/pair.py

3.374.C's fix, bars F2 and F3: the same missions on the commit before the
fix and on the fix. Each row carries `held_turns` (turns that ended
`stalled` under 0.5 deg, counted at the safety layer, so the fix cannot
change what is counted) and `path` (a hash over every tick's pose and what
explore did, to the first arrived frame).

    python evaluations/arrival-3374/pair.py run SET[,SET...] DIR [--minutes M] [--root TREE]
    python evaluations/arrival-3374/pair.py compare BASE_DIR FIX_DIR [--drop SET.FIELD ...]
    python evaluations/arrival-3374/pair.py control BASE_DIR AGAIN_DIR

`run` writes DIR/<set>.jsonl and goes on from the rows already there. It
starts no mission after M minutes and lets the running ones end, and exits 3
while missions are left. SIGTERM to the pid in DIR/run.pid drops the running
ones and keeps every finished row. A mission that errored has its row and is
not run again. `--root` runs another worktree's code with this harness; each
mission imports it from disk, so give each side a worktree nobody edits.
DIR/<set>.code names its commit, and rows from two commits never share a file.
A set gets none of the shell's `SIM_*` variables.
`control` names every field that differs between two runs of the same code,
in two folders. Both print the commit each side ran, in argument order.
`compare --drop SET.FIELD` (repeatable) leaves such a field out of F2 for
that set and lists it in the result; `path`, `outcome` and `held_turns` are
never dropped, and F3 reads its fields whatever is dropped.

SET: arms (five of `sweep.py`'s arms, 275 missions), one of them by name
(A3-graze ...), one of the arms C7 and G2 need (A3-tall, A3-graze-look,
A2-graze-look; not compared), houses (200 finds, 3.66's sweep) or surveys (18 surveys of
the named houses and 100 of ProcTHOR's, 3.70's sweep). The second hundred
houses and the ProcTHOR surveys have low things on the floor (3.237.A's
scatter): in a house with none, nothing can hold a turn unseen. Records only.
"""

import fcntl
import functools
import hashlib
import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(os.environ.get("PAIR_ROOT") or Path(__file__).resolve().parents[2]).resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
ARMS = {"A0-tall": ("A0", "tall"), "A2-graze": ("A2", "graze"), "A2-low": ("A2", "low"),
        "A3-graze": ("A3", "graze"), "A3-low": ("A3", "low")}
MORE_ARMS = {"A3-tall": ("A3", "tall"), "A3-graze-look": ("A3", "graze", True),
             "A2-graze-look": ("A2", "graze", True)}
CONTROL = ("houses", "surveys", "A2-low")       # the sets F2's control runs again
LOST_S = 1800                           # no row for this long: a worker died without one
HOUSES = ((0, 100, False), (200, 300, True))    # of `usable()`; True: low things scattered
ROOM_GOOD = 0.95                        # 3.70 S2's bar for a room labeled
COUNTS = {**dict.fromkeys(ARMS, 55), "houses": 200, "surveys": 118}
HELD_DEG = 0.5                          # robot/safety.py's VERB_MIN_TURN_DEG
# Not compared. `wall_s` is wall time; an arm's `sim_s` moves by up to 0.4 s
# from run to run on the same code, after the arrival (step C's diagnosis).
LOOSE = {"wall_s"}
LOOSE_ARM = LOOSE | {"sim_s"}
# Never dropped, and a control in which one moved is not readable: F2 compares
# `path` and `outcome`, and `held_turns` says which missions it compares.
KEPT = ("path", "outcome", "held_turns")


def _sweep():
    import importlib.util
    if "sweep3374" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "sweep3374", ROOT / "evaluations/arrival-3374/sweep.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["sweep3374"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["sweep3374"]


def world_of(robot):
    """The simulator's world under `robot`. Explore's robot is the mission
    runner's `_HaltGate`, which has none of its own. Raises with neither."""
    for body in (robot, getattr(robot, "_robot", None)):
        world = getattr(body, "world", None)
        if world is not None:
            return world
    raise AttributeError(f"no world on {type(robot).__name__} or under it")


class Watch:
    """Counts held turns and hashes the path, on the classes (one job a
    process). Reads the world's own heading: no sensor is read, so no seeded
    draw moves. What its own code raises is kept in `errors` for the row,
    whether or not a caller carries on past it."""

    def __init__(self):
        self.held, self.ticks, self.done, self.hash = 0, 0, False, hashlib.sha256()
        self.errors = []

    def own(self, fn):
        try:
            return fn()
        except Exception as e:
            self.errors.append(f"{type(e).__name__}: {e}")
            raise

    def count(self, action, out, turned_deg):
        if (action in ("LEFT", "RIGHT") and isinstance(out, dict)
                and out.get("stopped_short") == "stalled"
                and abs((turned_deg + 180.0) % 360.0 - 180.0) < HELD_DEG):
            self.held += 1

    def tick(self, pose, out, scene):
        if not self.done:
            self.ticks += 1
            self.hash.update(repr((pose, out[0], bool(out[1]))).encode())
            self.done = (scene.get("_arrival") or {}).get("state") == "arrived"

    def install(self):
        from brain.explore import ExploreAgent
        from robot.safety import SafetyController
        execute, choose, watch = SafetyController.check_and_execute, ExploreAgent._choose_tick, self

        def checked(safety, action, **kw):
            world, h0 = watch.own(lambda: (w := world_of(safety.robot), w.heading_deg))
            out = execute(safety, action, **kw)
            watch.own(lambda: watch.count(action, out, world.heading_deg - h0))
            return out

        def chosen(agent, frame, scene):
            def pose_now():
                world = world_of(agent.robot)
                return (round(world.x, 6), round(world.y, 6),
                        round(math.degrees(world.theta) % 360.0, 4))
            pose = watch.own(pose_now)
            out = choose(agent, frame, scene)
            watch.own(lambda: watch.tick(pose, out, scene))
            return out
        SafetyController.check_and_execute = checked
        ExploreAgent._choose_tick = chosen
        return self


def scatter(house, low):
    """Set `SIM_LOW_SCATTER` for this job: 8 low things, or as many of 8, 4
    or 2 as the house has room for; none when `low` is False."""
    from sim.maps import build_world
    for n in (8, 4, 2) if low else ():
        os.environ["SIM_LOW_SCATTER"] = f"{n}:0"
        try:
            build_world(house)
            return n
        except ValueError:          # not that many free cells
            continue
    os.environ.pop("SIM_LOW_SCATTER", None)
    return 0


def key_of(task):
    kind, args = task
    if kind == "houses":
        return f"house {args[0]}"
    if kind == "surveys":
        house, start, mode, _ = args
        return f"survey {house} {start[2] if start else ''} {mode}"
    return " ".join(map(str, args))


def job(task):
    kind, args = task
    if kind == "houses":
        from tests.procthor_sweep import run_house
        index, low = args
        watch, laid = Watch().install(), scatter(f"procthor:val:{index}", low)
        row = {"key": key_of(task), "scatter": laid, **run_house(index)}
    elif kind == "surveys":
        from tests import survey_sweep
        house, start, mode, low = args
        watch, laid = Watch().install(), scatter(house, low)
        row = {"key": key_of(task), "scatter": laid,
               **survey_sweep.run(house, start, mode=mode)}
    else:
        sweep = _sweep()
        watch = Watch().install()
        row = {"key": key_of(task), **sweep.run(args)}
    if watch.errors:
        said = [row.get("error"), *dict.fromkeys(watch.errors)]
        row["error"] = "; ".join(s for s in said if s)[:600]
    return {**row, "held_turns": watch.held, "path": watch.hash.hexdigest()[:16],
            "path_ticks": watch.ticks}


def tasks(name):
    if name in ARMS or name in MORE_ARMS:
        return [(name, t) for t in _sweep().tasks(*{**ARMS, **MORE_ARMS}[name])]
    from sim.maps.procthor import usable
    if name == "houses":
        return [("houses", (i, low)) for a, b, low in HOUSES for i in usable()[a:b]]
    from tests import survey_sweep as sw
    return ([("surveys", (h, st, mode, False)) for mode in ("rooms", "spacing")
             for h in sw.HOUSES for st in sw.starts(h)]
            + [("surveys", (f"procthor:val:{i}", None, "spacing", True)) for i in usable()[200:300]])


def code():
    """What a set's rows all come from: the commit under ROOT, with nothing
    in it edited, and this file."""
    def git(*args):
        return subprocess.run(["git", "-C", str(ROOT), *args], check=True,
                              capture_output=True, text=True).stdout.strip()
    if git("status", "--porcelain", "--untracked-files=no"):
        raise SystemExit(f"{ROOT} has uncommitted changes")
    return {"commit": git("rev-parse", "HEAD"),
            "pair": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:16]}


def kept(path):
    """The finished rows of a stopped set; a line cut short by a kill is dropped."""
    lines = path.read_text().splitlines(keepends=True) if path.exists() else []
    if lines and not lines[-1].endswith("\n"):
        lines.pop()
        whole = path.with_suffix(".tmp")
        whole.write_text("".join(lines))
        whole.replace(path)
    return [json.loads(line) for line in lines]


def still_the_same(now, path, mark):
    """Code edited while its rows were written, put back since or not: the
    mark is spoiled, so no later run goes on from them."""
    try:
        if code() == now:
            return
    except SystemExit:
        pass
    mark.write_text(json.dumps({"mixed": now}) + "\n")
    raise SystemExit(f"{ROOT} changed while {path} was written: its rows mix two codes; move it")


def next_row(rows_in):
    try:
        return rows_in.next(timeout=LOST_S)
    except StopIteration:
        return None


def run_set(name, base, until=math.inf):
    """One set, in its own process (`run`): its environment and imports are
    no other set's. True when every mission has its row."""
    base.mkdir(parents=True, exist_ok=True)
    path, mark = base / f"{name}.jsonl", base / f"{name}.code"
    now = code()
    if path.exists():
        if not mark.exists() or json.loads(mark.read_text()) != now:
            raise SystemExit(f"{path} holds rows of other code; move it first")
    else:
        mark.write_text(json.dumps(now) + "\n")
    done = {r["key"] for r in kept(path)}
    todo = [t for t in tasks(name) if key_of(t) not in done]
    workers = _sweep().WORKERS
    room, stop = threading.Semaphore(workers), threading.Event()

    def handed_out():
        """A mission only when a worker is free for it, and none after `until`."""
        for t in todo:
            while not room.acquire(timeout=0.5):
                if stop.is_set():
                    return
            if stop.is_set() or time.time() >= until:
                return
            yield t
    ran = 0
    if todo and time.time() < until:
        with Pool(workers, signal.signal, (signal.SIGTERM, signal.SIG_DFL), 1) as pool, path.open("a") as f:
            try:
                rows_in = pool.imap_unordered(job, handed_out())
                while (row := next_row(rows_in)) is not None:
                    room.release()
                    f.write(json.dumps(row) + "\n")
                    f.flush()
                    ran += 1
                    print(name, row["key"], row.get("outcome"), "held", row["held_turns"],
                          row.get("error") or "", file=sys.stderr, flush=True)
            finally:
                stop.set()              # else the pool waits for the hand-out
                still_the_same(now, path, mark)
    left = len(todo) - ran
    print(f"{name}: {len(done) + ran} rows, {left} left", file=sys.stderr, flush=True)
    return left == 0


def run(names, base, minutes=None, root=None):
    names = [n for one in names.split(",") for n in (ARMS if one == "arms" else [one])]
    if any(n not in COUNTS and n not in MORE_ARMS for n in names):
        raise SystemExit(f"SET must be arms or of {', '.join([*COUNTS, *MORE_ARMS])}")
    until = math.inf if minutes is None else time.time() + minutes * 60
    base.mkdir(parents=True, exist_ok=True)
    # Held by this process and by the set's own, which may outlive it.
    lock = (base / "run.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit(f"another run is writing to {base}") from None
    pid, left = base / "run.pid", False
    pid.write_text(f"{os.getpid()}\n")
    # No `SIM_*` of the shell's: it would be another world, and no mark says so.
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("SIM_")},
           "PAIR_ROOT": str(Path(root).resolve() if root else ROOT)}
    for n in names:
        child = subprocess.Popen([sys.executable, __file__, "run-set", n, str(base.resolve()), str(until)],
                                 env=env, pass_fds=(lock.fileno(),))
        try:
            code_ = child.wait()
        except BaseException:           # stopped: the set's own process ends its workers
            child.terminate()
            child.wait()
            pid.unlink()
            raise
        if code_ not in (0, 3):
            pid.unlink()
            raise SystemExit(code_)
        left |= code_ == 3
    pid.unlink()
    raise SystemExit(3 if left else 0)


def stopped(*_):
    """The first SIGTERM or Ctrl-C; a second must not cut the clean-up short."""
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, signal.SIG_IGN)
    raise KeyboardInterrupt


def listen():
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, stopped)


def errored(row):
    """A row no verdict may rest on. `failed` is the runner ending a mission on
    a fault, never a result of the search, and a `path` of no ticks is a
    mission that never ran."""
    return (bool(row.get("error")) or row.get("outcome") in ("exception", "failed")
            or row.get("path_ticks") == 0)


def differing(a, b, loose):
    return sorted(f for f in (a.keys() | b.keys()) - loose if a.get(f) != b.get(f))


def control(base, again):
    """Two runs of the same code: per set, which rows differ in a field.
    `readable`: all of CONTROL ran whole on both sides, nothing errored, and
    no field of KEPT moved."""
    out = {}
    for name in CONTROL:
        a, b = ({r["key"]: r for r in side.get(name) or []} for side in (base, again))
        fields = {}
        for k in sorted(a.keys() & b.keys()):
            for f in differing(a[k], b[k], LOOSE_ARM if name in ARMS else LOOSE):
                fields.setdefault(f, []).append(k)
        out[name] = {"n": [len(a), len(b)], "whole": len(a) == len(b) == COUNTS[name] and a.keys() == b.keys(),
                     "errors": sum(errored(r) for r in (*a.values(), *b.values())), "differ": fields}
    return {"sets": out, "readable": all(s["whole"] and not s["errors"] and not set(KEPT) & s["differ"].keys()
                                         for s in out.values())}


def dropping(named, base, fix):
    """The `--drop SET.FIELD`s as {set: [fields]}: what the control found to
    differ between two runs of the same code."""
    out = {}
    for one in named:
        name, _, field = one.partition(".")
        if name not in COUNTS:
            raise SystemExit(f"--drop {one}: no set {name!r}; SET is one of {', '.join(COUNTS)}")
        if field in KEPT:
            raise SystemExit(f"--drop {one}: {', '.join(KEPT)} are never dropped")
        if not any(field in r for side in (base, fix) for r in side.get(name) or []):
            raise SystemExit(f"--drop {one}: no row of {name} has a field {field!r}")
        out[name] = sorted({*out.get(name, []), field})
    return out


def compare(base, fix, drop=()):
    """F2 and F3 over the rows of both sides, by set. A set that is short, or
    a row that errored on either side, reads None: not met. `drop`: see
    `dropping`; the result names what was dropped."""
    drop = dropping(drop, base, fix)
    out, whole = {}, True
    clean_differ, finds_lost, rooms_lost, ends_lost, capped = [], [], [], [], []
    for name, n in COUNTS.items():
        a, b = ({r["key"]: r for r in side.get(name) or []} for side in (base, fix))
        whole &= len(a) == len(b) == n and a.keys() == b.keys() and not any(
            errored(r) for r in (*a.values(), *b.values()))
        both = sorted(a.keys() & b.keys())
        loose = (LOOSE_ARM if name in ARMS else LOOSE) | set(drop.get(name, ()))
        for k in both:
            # The class is read off the base run: no held turn there.
            if a[k]["held_turns"] == 0 and differing(a[k], b[k], loose):
                clean_differ.append(k)
            if a[k].get("outcome") == "found" != b[k].get("outcome"):
                finds_lost.append(k)
            if b[k].get("capped"):
                capped.append(k)
            if name == "surveys":
                if a[k].get("outcome") == "exhausted" != b[k].get("outcome"):
                    ends_lost.append(k)
                rooms_lost += [f"{k}: {room}" for room, share in (a[k].get("per_room") or {}).items()
                               if share >= ROOM_GOOD > (b[k].get("per_room") or {}).get(room, 0.0)]
                if (b[k].get("coverage") or 0.0) < (a[k].get("coverage") or 0.0):
                    rooms_lost.append(f"{k}: coverage")
        out[name] = {"n": [len(a), len(b)], "held_missions": sum(r["held_turns"] > 0 for r in a.values()),
                     "clean": sum(a[k]["held_turns"] == 0 for k in both),
                     "found": [sum(r.get("outcome") == "found" for r in s.values()) for s in (a, b)]}
    return {"dropped": drop, "sets": out, "whole": whole,
            "F2": (not clean_differ) if whole else None,
            "F3": (not (finds_lost or rooms_lost or ends_lost)) if whole else None,
            "clean_differ": clean_differ, "finds_lost": finds_lost, "rooms_lost": rooms_lost,
            "surveys_not_exhausted": ends_lost, "capped_after": capped}


def commit_of(base):
    """(the one commit all of a side's rows come from, this file's hash then)."""
    marks = [json.loads(path.with_suffix(".code").read_text()) for path in sorted(base.glob("*.jsonl"))]
    commits = {(m.get("commit"), m.get("pair")) for m in marks}
    if len(commits) != 1 or None in {c for c, _ in commits}:
        raise SystemExit(f"{base} holds rows of {len(commits)} codes, or mixed ones, or none")
    return commits.pop()


def rows(base):
    return {n: [json.loads(line) for line in (base / f"{n}.jsonl").open()]
            for n in COUNTS if (base / f"{n}.jsonl").exists()}


def main(argv):
    if len(argv) == 4 and argv[0] == "run-set":
        listen()
        raise SystemExit(0 if run_set(argv[1], Path(argv[2]), float(argv[3])) else 3)
    if len(argv) >= 3 and argv[0] == "run" and len(argv) % 2 == 1:
        left = dict(zip(argv[3::2], argv[4::2]))
        minutes, root = left.pop("--minutes", None), left.pop("--root", None)
        if not left:
            listen()
            return run(argv[1], Path(argv[2]), None if minutes is None else float(minutes), root)
    drop = argv[4::2]
    if (len(argv) >= 3 and len(argv) % 2 == 1 and argv[0] in ("compare", "control")
            and set(argv[3::2]) <= ({"--drop"} if argv[0] == "compare" else set())):
        read = (functools.partial(compare, drop=drop) if argv[0] == "compare" else control)
        if Path(argv[1]).resolve() == Path(argv[2]).resolve():
            raise SystemExit(f"{argv[0]}: both sides are {argv[1]}; one run is not two")
        (one, by), (two, by_too) = commit_of(Path(argv[1])), commit_of(Path(argv[2]))
        if by != by_too:
            raise SystemExit(f"{argv[0]}: two versions of pair.py counted the sides")
        if (one == two) != (argv[0] == "control"):
            raise SystemExit(f"{argv[0]}: the sides ran {one[:9]} and {two[:9]}")
        # The commits in the order given: swapped sides would pass F3.
        return print(json.dumps({"commits": [one, two], **read(rows(Path(argv[1])), rows(Path(argv[2])))},
                                indent=1))
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
