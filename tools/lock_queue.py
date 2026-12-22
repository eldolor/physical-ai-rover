# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tools/lock_queue.py

3.403: the priority queue in front of the desktop lock
(`tools/desktop_lock.py`) and the board lock (`tools/jetson/board_lock.py`).

A waiter puts a ticket in the queue directory and holds an exclusive
`flock(2)` on it for as long as it waits, so a killed waiter's ticket is
found dead (its flock is free) and removed by the next reader. Only the
waiter at the head tries the lock itself. The head has the earliest
virtual arrival:

    arrival + level * AGE_S     level 0 high, 1 normal, 2 low

So a low job ranks with a normal job that arrives one AGE_S after it, and
with a high job two AGE_S after it: it moves up one level for each AGE_S it
waits and never starves. The order never flips as tickets age, and within
one level it is first come, first served. Arrival is read on
CLOCK_BOOTTIME, which wall-clock jumps (the board's NTP sync at boot) do not
move; every waiter on one queue runs on the machine that holds it. Each
ticket carries its own aging step, so all readers rank it the same.
Nothing is pre-empted: a holder keeps the lock until it ends.

Standard library only, with no imports from the repo: board_lock.py sends
this file's source to the board and runs it there.

There is no default level (the user, 2026-12-22): whoever asks for a lock
names one, with --priority or PICAR_LOCK_PRIORITY (a whole command tree).
Code that takes a lock itself (`ready`, the push gate, the nightly, live
runs) names its own level, and PICAR_LOCK_PRIORITY overrides it.
PICAR_LOCK_AGE_S changes the aging step (tests).
"""

import fcntl
import json
import os
import time

LEVELS = ("high", "normal", "low")
_CLOCK = getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC)


def now_ns() -> int:
    return time.clock_gettime_ns(_CLOCK)


DEFAULT_AGE_S = 60.0
# A ticket still being made is named ".<name>"; one left by a waiter killed
# in that moment is removed once it is this old and nobody holds it.
STALE_TMP_S = 60.0
PRIORITY_ENV = "PICAR_LOCK_PRIORITY"


def age_s() -> float:
    try:
        return float(os.environ.get("PICAR_LOCK_AGE_S", DEFAULT_AGE_S))
    except ValueError:
        return DEFAULT_AGE_S


# What a refusal prints: how to pick a level.
GUIDE = ("Pick one: high = the user is waiting on it now, or it must go ahead "
         "of everything queued; normal = ordinary work (tests, ready, "
         "evaluations, a planned live run or bench); low = long background "
         "work that can wait (training, sweeps, soaks, builds).")


class NoPriority(ValueError):
    """Nobody named a level."""


def level_of(priority, default=None) -> str:
    """`priority`, else PICAR_LOCK_PRIORITY, else `default` (a code
    caller's own level). NoPriority when none is given, ValueError for a
    name that is not a level."""
    name = priority or os.environ.get(PRIORITY_ENV) or default
    if not name:
        raise NoPriority(f"no priority given: pass --priority high|normal|low or set "
                         f"{PRIORITY_ENV}. {GUIDE}")
    if name not in LEVELS:
        raise ValueError(f"priority must be one of {', '.join(LEVELS)}, not {name!r}")
    return name


def rank(level: str, arrival_ns: int, step: float = None) -> tuple:
    """Lower goes first: the virtual arrival, `arrival_ns` (on `now_ns()`'s
    clock) plus one aging step per level below high."""
    step = age_s() if step is None else step
    return (arrival_ns + int(LEVELS.index(level) * max(0.0, step) * 1e9), arrival_ns)


def effective(level: str, arrival_ns: int, now: float = None, step: float = None) -> int:
    """The level index a ticket waits at now: one up per aging step waited."""
    now = now_ns() / 1e9 if now is None else now
    step = age_s() if step is None else step
    waited = max(0.0, now - arrival_ns / 1e9)
    up = int(waited // step) if step > 0 else 0
    return max(0, LEVELS.index(level) - up)


def _read(path: str):
    """A live ticket's fields, or None. A ticket whose flock is free belongs
    to a waiter that is gone: removed here."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            try:
                with open(path) as f:
                    t = json.loads(f.read() or "{}")
            except (OSError, ValueError):
                return None
            if t.get("level") not in LEVELS or not isinstance(t.get("arrival_ns"), int):
                return None
            if not isinstance(t.get("age_s"), (int, float)):
                t["age_s"] = age_s()
            t["name"] = os.path.basename(path)
            return t
        try:                         # nobody holds it: a dead waiter's
            os.unlink(path)
        except OSError:
            pass
        return None
    finally:
        os.close(fd)


def waiters(qdir: str, now: float = None) -> list:
    """Live tickets, in the order they will be served; each a dict with
    level, arrival_ns, mode, why, pid, name and rank."""
    now = now_ns() / 1e9 if now is None else now
    try:
        names = os.listdir(qdir)
    except OSError:
        return []
    out = []
    for name in names:
        # A ".<name>" file is a ticket still being made: never a reader's
        # to prune, or its maker's rename would fail, unless it is stale.
        if name.startswith("."):
            _prune_stale_tmp(os.path.join(qdir, name))
            continue
        if not name.endswith(".ticket"):
            continue
        t = _read(os.path.join(qdir, name))
        if t is not None:
            t["rank"] = rank(t["level"], t["arrival_ns"], t["age_s"])
            t["eff"] = effective(t["level"], t["arrival_ns"], now, t["age_s"])
            out.append(t)
    out.sort(key=lambda t: (t["rank"], t["name"]))
    return out


def _prune_stale_tmp(path: str) -> None:
    try:
        if time.time() - os.stat(path).st_mtime < STALE_TMP_S:
            return
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        os.unlink(path)
    except OSError:
        pass
    finally:
        os.close(fd)


def ahead_of(qdir: str, level: str, arrival_ns: int = None, name: str = "") -> list:
    """Live tickets that go before one of `level` that arrived at
    `arrival_ns` (now, if None: a job that has not queued)."""
    arrival_ns = now_ns() if arrival_ns is None else arrival_ns
    mine = (rank(level, arrival_ns), name or "~")
    return [t for t in waiters(qdir) if t["name"] != name and (t["rank"], t["name"]) < mine]


def describe(qdir: str) -> list:
    """One line per waiter, in serving order."""
    now = now_ns() / 1e9
    out = []
    for i, t in enumerate(waiters(qdir, now), 1):
        eff = LEVELS[t["eff"]]
        lvl = t["level"] if eff == t["level"] else f"{t['level']}, now {eff}"
        waited = max(0, int(now - t["arrival_ns"] / 1e9))
        mode = f"{t['mode']} " if t.get("mode") else ""
        out.append(f"{i}. {lvl}: {mode}pid {t.get('pid')} {t.get('why', '')}, "
                   f"waiting {waited} s")
    return out


class Ticket:
    """This process's place in the queue, until `close()`."""

    def __init__(self, qdir: str, level: str, mode: str = "", why: str = ""):
        if level not in LEVELS:
            raise ValueError(f"priority must be one of {', '.join(LEVELS)}, not {level!r}")
        os.makedirs(qdir, exist_ok=True)
        self.qdir, self.level, self.arrival_ns = qdir, level, now_ns()
        self.name = f"{self.arrival_ns:020d}.{os.getpid()}.{id(self):x}.ticket"
        self.path = os.path.join(qdir, self.name)
        tmp = os.path.join(qdir, "." + self.name)
        self._fd = os.open(tmp, os.O_CREAT | os.O_RDWR | os.O_TRUNC, 0o644)
        try:
            # Locked before it is visible under its name, so no reader can
            # find it free and take it for a dead waiter's.
            fcntl.flock(self._fd, fcntl.LOCK_EX)
            os.write(self._fd, json.dumps({"level": level, "arrival_ns": self.arrival_ns,
                                           "mode": mode, "why": why[:200], "age_s": age_s(),
                                           "pid": os.getpid()}).encode())
            os.rename(tmp, self.path)
        except BaseException:
            for p in (tmp, self.path):
                try:
                    os.unlink(p)
                except OSError:
                    pass
            os.close(self._fd)
            self._fd = None
            raise

    def is_head(self) -> bool:
        return not ahead_of(self.qdir, self.level, self.arrival_ns, self.name)

    def close(self) -> None:
        if self._fd is None:
            return
        try:
            os.unlink(self.path)
        except OSError:
            pass
        os.close(self._fd)
        self._fd = None
