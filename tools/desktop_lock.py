# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tools/desktop_lock.py

3.128: who may load this machine, and how. One file, `.git/heavy-run.lock`
(rule 7's lock, the same file `tests/demo_explore.heavy_lock()` always
took), now held two ways with `flock(2)`:

* exclusive -- a run whose numbers depend on timing: live runs, `ready
  --full`, anything with a wall-clock bar. It waits for every holder, then
  has the machine alone.
* shared -- other heavy work: the fast tier (`ready`, the push gate),
  training, evaluations, docker builds. Any number together; none while an
  exclusive holder runs.

Linux `flock` lets new shared holders pass a waiting exclusive one, so every
acquirer first takes `.git/heavy-run.gate` exclusively, then the lock, then
lets the gate go; an exclusive acquirer holds the gate while it waits, and
shared ones queue behind it.

A holder's children see its mode in PICAR_DESKTOP_LOCK. Under an exclusive
holder any request passes through (`ready --full`'s live tests call
`stack()`); under a shared one a shared request passes and an exclusive one
raises `Nested` at once. On Linux a request also passes through when an
ANCESTOR process holds the file (a bash `flock ... ready`), read from
/proc/locks, so no one deadlocks on their own parent. A plain exclusive
`flock` on the file by code that predates this (unrebased worktrees) still
excludes and is excluded.

    python tools/desktop_lock.py status
    python tools/desktop_lock.py shared --why "3.125 sweep" -- <command...>
    python tools/desktop_lock.py exclusive --why "3.126 live run" -- <command...>

3.403: waiters are served by priority (`tools/lock_queue.py`). There is no
default (the user, 2026-12-22): `--priority high|normal|low`, or
PICAR_LOCK_PRIORITY for a whole command tree, or the request is refused with
`lock_queue.GUIDE`. Code that takes the lock itself names its own level
(`default=`), which PICAR_LOCK_PRIORITY overrides. Same level: first come, first
served. A waiter moves up one level for each minute it waits. Each waiter
holds a ticket in `.git/heavy-run.queue`, and only the head of the queue
goes for the gate and the lock, so the gate's order above is now the
queue's. `status` lists the queue in serving order.

3.326: the fast tier also takes the one suite slot (`suite_slot()`)
and waits for 6 GB of free memory; every command this tool runs, and every
pytest `plan_section.py` starts, runs in a systemd user scope of its own
(`own_scope()`) with `oom_score_adj` 1000, so when memory runs out the
kernel or systemd-oomd kills a test run, not the app the sessions run in.

`--no-wait` exits 75 when the lock is busy. The lock is held by this
wrapper, not inherited by the command (daemons the command starts would
keep it, as the nightly's once did), so a `kill -9` of the wrapper frees it
while the command runs on. PICAR_HEAVY_LOCK=0 skips it, as before.
PICAR_DESKTOP_LOCK_DIR moves the files (tests).
"""

import argparse
import atexit
import fcntl
import math
import os
import re
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
import importlib.util as _ilu

_spec = _ilu.spec_from_file_location(
    "lock_queue", os.path.join(os.path.dirname(os.path.abspath(__file__)), "lock_queue.py"))
lock_queue = sys.modules.get("lock_queue")
if lock_queue is None:
    lock_queue = _ilu.module_from_spec(_spec)
    sys.modules["lock_queue"] = lock_queue
    _spec.loader.exec_module(lock_queue)

BUSY = 75
ENV = "PICAR_DESKTOP_LOCK"
MODES = ("shared", "exclusive")
LOCK, GATE, NOTES = "heavy-run.lock", "heavy-run.gate", "heavy-run.d"
QUEUE = "heavy-run.queue"          # 3.403: one ticket per waiter
# How often a queued waiter checks whether it is the head of the queue.
POLL_S = 0.05
# A probe (`status`) or another acquirer passing the gate holds a lock for
# microseconds: --no-wait retries this long before it calls the lock busy.
GRACE_S = 1.5
# How often a shared holder probes the gate to tell a queued exclusive job
# from short holds: under the start-up gap between two quick attempts.
QUEUE_PROBE_S = 0.02
# Evaluations grep stderr for this line (3.79, 3.88, 3.96 harnesses).
WAIT_LINE = "waiting for the heavy-run lock"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Busy(Exception):
    """The lock is held and the caller asked not to wait."""


class Nested(Exception):
    """A shared holder's child asked for the exclusive lock."""


def lock_dir() -> str:
    d = os.environ.get("PICAR_DESKTOP_LOCK_DIR")
    if d:
        return d
    # Without the hook's GIT_DIR and friends, which may be relative to
    # another cwd; outside a checkout, /tmp, as heavy_lock() always did.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    common = subprocess.run(["git", "rev-parse", "--git-common-dir"], capture_output=True,
                            text=True, cwd=ROOT, env=env).stdout.strip() or "/tmp"
    return os.path.abspath(os.path.join(ROOT, common))


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _ancestors() -> set:
    out, pid = set(), os.getppid()
    while pid > 1 and pid not in out:
        out.add(pid)
        try:
            # The command name is in parentheses and may hold spaces.
            pid = int(open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
    return out


def _rows(path: str):
    """(pid, "exclusive"|"shared") for each granted flock on `path`, or
    None without /proc/locks (macOS). A waiter's row starts "->" and is
    skipped by the field check."""
    try:
        st = os.stat(path)
        rows = open("/proc/locks").read().splitlines()
    except OSError:
        return None
    out = []
    for row in rows:
        f = row.split()
        if len(f) < 6 or f[1] != "FLOCK":
            continue
        try:
            pid = int(f[4])
            major, minor, ino = f[5].split(":")
            if (int(ino), int(major, 16), int(minor, 16)) != (
                    st.st_ino, os.major(st.st_dev), os.minor(st.st_dev)):
                continue
        except ValueError:
            continue
        out.append((pid, "exclusive" if f[3] == "WRITE" else "shared"))
    return out


def ancestor_mode(path: str):
    """"exclusive" or "shared" when a parent process holds `path` with
    flock, else None (and always None without /proc/locks)."""
    rows = _rows(path)
    if not rows:
        return None
    st = os.stat(path)
    mine = _ancestors()
    # A descriptor inherited from the shell (`exec 9>lock; flock 9`): the
    # row names the flock(1) process, long gone, but the lock is on our fd.
    try:
        fds = os.listdir("/proc/self/fd")
    except OSError:
        fds = []
    for fd in fds:
        try:
            s = os.stat(f"/proc/self/fd/{fd}")
        except OSError:
            continue
        if (s.st_ino, s.st_dev) == (st.st_ino, st.st_dev):
            inherited_fd = True
            break
    else:
        inherited_fd = False
    held = None
    for pid, m in rows:
        # With such a descriptor, a row whose taker is gone is ours too;
        # a live stranger's row never is.
        if pid in mine or (inherited_fd and not _alive(pid)):
            held = "exclusive" if m == "exclusive" else held or "shared"
    return held


def token(mode: str) -> str:
    """PICAR_DESKTOP_LOCK's value for children: the mode and the holder's
    pid, so a value that outlived its hold (a daemon, a tmux started under
    it) is not trusted."""
    return f"{mode}:{os.getpid()}"


def env_mode(path: str):
    """The mode PICAR_DESKTOP_LOCK names, if its holder still holds `path`
    (alive, and on Linux holding a flock on it), else None."""
    mode, _, pid = os.environ.get(ENV, "").partition(":")
    if mode not in MODES or not pid.isdigit() or not _alive(int(pid)):
        return None
    rows = _rows(path)
    if rows is not None and not any(p == int(pid) and (m == mode or m == "exclusive")
                                    for p, m in rows):
        return None
    return mode


def inherited(mode: str, path: str):
    """The mode an ancestor already holds that covers `mode`, else None.
    Raises Nested when only a shared hold covers an exclusive request."""
    held = env_mode(path)
    if held != "exclusive":
        held = ancestor_mode(path) or held
    if held == "exclusive" or (held == "shared" and mode == "shared"):
        return held
    if held == "shared":
        raise Nested("an exclusive desktop lock was asked for under a shared one "
                     f"({ENV}=shared or a parent's flock): the parent must take "
                     "exclusive, or run this outside it")
    return None


def holders(d: str) -> list:
    """Live holders' lines; a dead pid's line is removed."""
    out = []
    nd = os.path.join(d, NOTES)
    for name in sorted(os.listdir(nd)) if os.path.isdir(nd) else []:
        p = os.path.join(nd, name)
        try:
            pid = int(name.split(".")[0])
        except ValueError:
            continue
        if not _alive(pid):
            try:
                os.unlink(p)
            except OSError:
                pass
            continue
        try:
            out.append(open(p).read().strip())
        except OSError:
            pass
    return out


def _describe(d: str) -> str:
    lines = holders(d)
    if lines:
        return "; ".join(lines)
    try:                       # a holder that predates 3.128 writes only here
        return open(os.path.join(d, LOCK)).read().strip() or "held"
    except OSError:
        return "held"


def _take(fd: int, op: int, d: str, wait: bool, out, until=None, stop=None) -> None:
    """Take one flock. `wait`: block; else retry for GRACE_S, then Busy.
    With `until` (a monotonic deadline) or `stop` (a callable), wait by
    polling instead, so a caller can give up at its deadline or on its own
    stop (the nightly), raising Busy; a blocking flock hears neither."""
    polled = until is not None or stop is not None
    end = time.monotonic() + GRACE_S
    told = False
    while True:
        try:
            fcntl.flock(fd, op | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if wait and not polled:
                break
            if not wait and time.monotonic() >= end:
                raise Busy(_describe(d))
            if polled:
                if stop is not None and stop():
                    raise Busy("stopped while waiting")
                if until is not None and time.monotonic() >= until:
                    raise Busy(_describe(d))
                if not told:
                    print(f"{WAIT_LINE} ({os.path.join(d, LOCK)}): {_describe(d)}",
                          file=out, flush=True)
                    told = True
                time.sleep(0.2)
            else:
                time.sleep(0.05)
    print(f"{WAIT_LINE} ({os.path.join(d, LOCK)}): {_describe(d)}", file=out, flush=True)
    fcntl.flock(fd, op)


def _queue_and_take(fd: int, mode: str, d: str, wait: bool, out, queue: bool = True,
                    until=None, stop=None, level: str = "normal", why: str = "") -> None:
    """The one protocol (3.403): wait in the priority queue, and only at its
    head go through the gate, then the lock. The head keeps the gate while
    it waits, so code that predates the queue still lines up behind it and
    `step_aside()` sees it; it lets the gate go if a higher waiter arrives.
    A shared job with `queue=False` skips both, as before. A `--no-wait`
    caller never queues: it is Busy while anyone ranked ahead of it waits."""
    op = fcntl.LOCK_EX if mode == "exclusive" else fcntl.LOCK_SH
    if not queue and mode == "shared":
        _take(fd, op, d, wait, out, until, stop)
        return
    qdir = os.path.join(d, QUEUE)
    gate = os.open(os.path.join(d, GATE), os.O_CREAT | os.O_RDWR, 0o644)
    ticket, have_gate, told = None, False, False
    end = time.monotonic() + GRACE_S
    try:
        while True:
            head = ticket.is_head() if ticket else not lock_queue.ahead_of(qdir, level)
            if head:
                if not have_gate:
                    try:
                        fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        have_gate = True
                    except BlockingIOError:
                        pass
                if have_gate:
                    try:
                        fcntl.flock(fd, op | fcntl.LOCK_NB)
                        return
                    except BlockingIOError:
                        pass
            elif have_gate:
                fcntl.flock(gate, fcntl.LOCK_UN)
                have_gate = False
            if not wait:
                if time.monotonic() >= end:
                    n = len(lock_queue.ahead_of(qdir, level))
                    raise Busy(f"{n} queued ahead of this {level} job; holding: {_describe(d)}"
                               if n else _describe(d))
            else:
                if stop is not None and stop():
                    raise Busy("stopped while waiting")
                if until is not None and time.monotonic() >= until:
                    raise Busy(_describe(d))
                if ticket is None:
                    ticket = lock_queue.Ticket(qdir, level, mode, why)
                if not told:
                    n = len(lock_queue.ahead_of(qdir, level, ticket.arrival_ns, ticket.name))
                    ahead = f"; {n} queued ahead of this {level} job" if n else ""
                    print(f"{WAIT_LINE} ({os.path.join(d, LOCK)}): {_describe(d)}{ahead}",
                          file=out, flush=True)
                    told = True
            time.sleep(POLL_S)
    finally:
        if ticket is not None:
            ticket.close()
        os.close(gate)                  # closing lets the gate go


class Hold:
    """One hold, released by `release()` or when the process exits."""

    def __init__(self, mode, fd, note, path, line="", level="normal", why=""):
        self.mode, self._fd, self._note, self._path = mode, fd, note, path
        self._line, self.level, self._why = line, level, why

    def step_aside(self, out=None) -> bool:
        """3.129: for a long shared job, between its steps. If an exclusive
        job is queued, let it run first: let go, wait for it to finish, take
        the lock back (through the gate, so behind it). True if it did.
        Call it only when no work of the job is running: forked workers
        share this hold's descriptor and lose the lock with it, but nothing
        stops them computing (between `ex.map` calls, never with jobs in
        flight)."""
        d = os.path.dirname(self._path)
        if self._fd is None or self.mode != "shared" or not exclusive_queued(d, self.level):
            return False
        out = out or sys.stderr
        print(f"desktop lock: an exclusive job is queued; stepping aside "
              f"({time.strftime('%H:%M:%S')})", file=out, flush=True)
        try:
            os.unlink(self._note)
        except OSError:
            pass
        fcntl.flock(self._fd, fcntl.LOCK_UN)
        try:
            _queue_and_take(self._fd, "shared", d, True, out, level=self.level,
                            why=self._why)
        except BaseException:           # holding nothing now: say so, never pretend
            os.close(self._fd)
            self._fd = None
            raise
        self._line = (f"{self.mode} pid {os.getpid()} {self._why} "
                      f"since {time.ctime()} (resumed)")
        with open(self._note, "w") as f:
            f.write(self._line + "\n")
        print(f"desktop lock: resumed ({time.strftime('%H:%M:%S')})", file=out, flush=True)
        return True

    def release(self) -> None:
        if self._fd is None:
            return
        try:
            os.unlink(self._note)
        except OSError:
            pass
        if self.mode == "exclusive":
            os.ftruncate(self._fd, 0)
        fcntl.flock(self._fd, fcntl.LOCK_UN)
        os.close(self._fd)
        self._fd = None


_seq = 0


def acquire(mode: str, why: str = "", wait: bool = True, out=None, queue: bool = True,
            until=None, stop=None, priority=None, default=None):
    """A Hold, or None when an ancestor's hold already covers `mode` (or
    PICAR_HEAVY_LOCK=0). Raises Busy (wait=False) or Nested.

    `queue=False` (shared only; 3.129) skips the gate: a short shared job --
    the push gate's fast tier -- does not line up behind a queued exclusive
    one, which would make it wait for whatever that one waits for (a long
    training run). Still never beside an exclusive holder; the queued job
    starts a few minutes later at most, and pushes are too rare to starve
    it. `until` / `stop`: wait in the queue by polling, giving up (Busy) at
    a monotonic deadline or when `stop()` says so. `priority` (3.403):
    high, normal or low, the caller's own word; else PICAR_LOCK_PRIORITY;
    else `default`, a code caller's level; else `lock_queue.NoPriority`."""
    global _seq
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, not {mode!r}")
    out = out or sys.stderr
    if os.environ.get("PICAR_HEAVY_LOCK") == "0":
        return None
    d = lock_dir()
    os.makedirs(os.path.join(d, NOTES), exist_ok=True)
    path = os.path.join(d, LOCK)
    open(path, "a").close()
    if inherited(mode, path):
        return None
    try:
        level = lock_queue.level_of(priority, default)
    except lock_queue.NoPriority:
        raise
    except ValueError:
        if priority or not default:     # nothing sound to fall back on
            raise
        level = lock_queue.level_of(default)
        print(f"desktop lock: {lock_queue.PRIORITY_ENV}="
              f"{os.environ.get(lock_queue.PRIORITY_ENV)!r} is not a level "
              f"({', '.join(lock_queue.LEVELS)}); using {level}", file=out, flush=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        what = why or ' '.join(sys.argv)[:200]
        _queue_and_take(fd, mode, d, wait, out, queue, until, stop, level, what)
        _seq += 1
        line = f"{mode} pid {os.getpid()} {what} since {time.ctime()}"
        note = os.path.join(d, NOTES, f"{os.getpid()}.{_seq}")
        h = Hold(mode, fd, note, path, line, level, what)
        with open(note, "w") as f:
            f.write(line + "\n")
        if mode == "exclusive":         # for readers that predate 3.128
            os.ftruncate(fd, 0)
            os.pwrite(fd, (line + "\n").encode(), 0)
        return h
    except BaseException:
        try:
            os.unlink(note)
        except (NameError, OSError):
            pass
        os.close(fd)                    # closing lets the lock go
        raise


@contextmanager
def held(mode: str, why: str = "", wait: bool = True, queue: bool = True, priority=None,
         default=None):
    """Hold the lock for a block; yields PICAR_DESKTOP_LOCK's value for
    children: this hold's token, the inherited value, or None when nothing
    is held (PICAR_HEAVY_LOCK=0)."""
    h = acquire(mode, why, wait, queue=queue, priority=priority, default=default)
    try:
        yield token(mode) if h is not None else os.environ.get(ENV)
    finally:
        if h is not None:
            h.release()


_LIFE = []


def hold_for_life(mode: str, why: str = "", priority=None, default=None) -> None:
    """Hold until this process exits, and tell its children (heavy_lock())."""
    if _LIFE and (_LIFE[0] == "exclusive" or mode == "shared"):
        return
    h = acquire(mode, why, priority=priority, default=default)
    _LIFE[:] = [mode, h]
    if h is not None:
        os.environ[ENV] = token(mode)
        # 3.403: a board lock its children take waits at this hold's level.
        os.environ[lock_queue.PRIORITY_ENV] = h.level
        atexit.register(h.release)     # its note, and the main file's line


def step_aside(out=None) -> bool:
    """`Hold.step_aside` for this process's `hold_for_life` hold; False when
    it holds none of its own (a parent's covers it, which this process
    cannot let go)."""
    h = _LIFE[1] if _LIFE else None
    return h.step_aside(out) if h is not None else False


# ---------- 3.326: suite slots, a free-memory gate, OOM order ----------
#
# On 2026-12-02 four fast tiers ran together (shared holds have no count),
# filled 15 GB of RAM and 4 GB of swap, and the kernel killed the Claude
# app the sessions run in. On 2026-12-16 two fast tiers beside several open
# sessions filled swap again, and systemd-oomd killed the GNOME session.
# A fast tier now takes one of SUITE_SLOTS slots
# and waits for SUITE_MIN_FREE_MB of free memory, and test runs start
# with the highest OOM score, so the kernel kills them first.

SUITE_SLOTS = 1                 # was 2 until 2026-12-17 (the user)
# A fast tier took 2.3-3.5 GB on 2026-12-02: room for one more, and margin.
SUITE_MIN_FREE_MB = 6144
SUITE_FLOOR_SHARE = 0.4         # of total RAM: 6.1 GB on the desktop, 3.1 GB on the Jetson
SUITE_MEM_WAIT_S = 1800         # then fail, saying so, rather than hold a slot for ever
# 3.391: missing swap headroom takes from the room. With swap full the kernel
# cannot page idle memory out, so MemAvailable alone overstated it on
# 2026-12-19 (6.4 GB "free", swap 92% used; oomd killed GNOME 16 min later).
SUITE_SWAP_SHARE = 0.5          # of the missing swap headroom, taken off MemAvailable
# The headroom counted: free swap short of this much (the desktop's whole
# swap at both kills). 4 GB swap: the share of all swap in use. 16 GB swap
# (since 2026-12-20): nothing until less than 4 GB of it is free.
SUITE_SWAP_RESERVE_MB = 4096
# 3.391: the fast tier's own cap. 157 fast tiers 2026-12-03..20 (the user
# journal's scope lines): memory peak median 4.3 GB, max 7.3 GB (page cache
# included); swap peak max 0.96 GB. Past it the kernel kills the suite's scope.
SUITE_MEMORY_MAX = "8G"
SUITE_MEMORY_SWAP_MAX = "1G"
# 3.391: systemd-oomd watches the suite's own scope at this memory pressure
# (20 s, oomd's default), below user@.service's 50%, so under a squeeze oomd
# takes the suite before GNOME Shell. A fast tier sampled every 2 s on
# 2026-12-20 never passed 0.8% (some, avg10).
SUITE_OOMD_LIMIT = "20%"
SLOT_ENV = "PICAR_SUITE_SLOT"
SLOT_WAIT_LINE = "waiting for a suite slot"
MEM_WAIT_LINE = "waiting for free memory"
SLOT_POLL_S = 1.0
OOM_SCORE = 1000


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def _meminfo_mb(key: str):
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith(key + ":"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def mem_available_mb():
    """MemAvailable in MB, or None without /proc/meminfo (macOS)."""
    return _meminfo_mb("MemAvailable")


def _env_float(name: str, default: float) -> float:
    try:
        v = float(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default
    return v if math.isfinite(v) else default


def mem_room_mb():
    """The room a fast tier may start into (3.391): MemAvailable less
    PICAR_SUITE_SWAP_SHARE (default SUITE_SWAP_SHARE; 0 = MemAvailable alone)
    of the swap headroom missing: free swap short of the lesser of
    PICAR_SUITE_SWAP_RESERVE_MB (default SUITE_SWAP_RESERVE_MB) and the swap
    there is. With swap full the kernel cannot page idle memory out, so
    MemAvailable alone overstates the room. None without /proc/meminfo."""
    free = mem_available_mb()
    if free is None:
        return None
    total, left = _meminfo_mb("SwapTotal"), _meminfo_mb("SwapFree")
    if total is None or left is None:
        return free
    reserve = min(total, max(0, _env_int("PICAR_SUITE_SWAP_RESERVE_MB", SUITE_SWAP_RESERVE_MB)))
    return int(free - swap_share() * max(0, reserve - left))


def swap_share() -> float:
    """PICAR_SUITE_SWAP_SHARE, else SUITE_SWAP_SHARE, held to 0..1."""
    return min(1.0, max(0.0, _env_float("PICAR_SUITE_SWAP_SHARE", SUITE_SWAP_SHARE)))


def suite_limits() -> list:
    """systemd properties for the fast tier's scope (3.391): MemoryMax and
    MemorySwapMax (PICAR_SUITE_MEMORY_MAX, PICAR_SUITE_MEMORY_SWAP_MAX; 0 or
    empty = none), and OOMPolicy=stop so one killed worker ends the run;
    then systemd-oomd's watch on the scope's own pressure
    (PICAR_SUITE_OOMD_LIMIT, default SUITE_OOMD_LIMIT; 0 or empty = none)."""
    props = []
    for key, env, default in (("MemoryMax", "PICAR_SUITE_MEMORY_MAX", SUITE_MEMORY_MAX),
                              ("MemorySwapMax", "PICAR_SUITE_MEMORY_SWAP_MAX",
                               SUITE_MEMORY_SWAP_MAX)):
        v = os.environ.get(env, default).strip()
        if v and v != "0":
            props.append(f"{key}={v}")
    limit = os.environ.get("PICAR_SUITE_OOMD_LIMIT", SUITE_OOMD_LIMIT).strip().rstrip("%")
    try:
        pct = float(limit or 0)
    except ValueError:
        pct = float(SUITE_OOMD_LIMIT.rstrip("%"))
    if math.isfinite(pct) and 0 < pct < 100:
        props += ["ManagedOOMMemoryPressure=kill", f"ManagedOOMMemoryPressureLimit={pct:g}%"]
    return [*props, "OOMPolicy=stop"] if props else []


def mem_floor_mb() -> int:
    """The free memory a fast tier waits for: PICAR_SUITE_MIN_FREE_MB if
    set, else SUITE_MIN_FREE_MB capped at SUITE_FLOOR_SHARE of total RAM,
    so a smaller host (the 8 GB Jetson, a cloud container) is not held to
    the 15 GB desktop's floor and refused every push (Thermos, 3.326)."""
    if os.environ.get("PICAR_SUITE_MIN_FREE_MB", "").strip():
        return _env_int("PICAR_SUITE_MIN_FREE_MB", SUITE_MIN_FREE_MB)
    total = _meminfo_mb("MemTotal")
    if total is None:
        return SUITE_MIN_FREE_MB
    return min(SUITE_MIN_FREE_MB, int(total * SUITE_FLOOR_SHARE))


_SCOPE = []
_PROPS_OK = {}      # 3.391: whether this systemd takes a set of scope properties


def own_scope(cmd: list, props=(), unit: str = "") -> list:
    """`cmd` run in a systemd user scope of its own, where one can be made,
    else `cmd`. Started from a Claude session, a test run otherwise sits in
    the app's cgroup, and systemd-oomd kills a whole cgroup, the app with
    it (2026-11-02, 2026-12-02). PICAR_OWN_SCOPE=0 turns it off. The scope
    runs the command in place: same pid, environment and working directory.
    `props` are `-p` properties for the scope (3.391's memory cap), `unit`
    its name (`<unit>.scope`), so the journal can say how it ended."""
    if os.environ.get("PICAR_OWN_SCOPE") == "0":
        return list(cmd)
    if not _SCOPE:
        import shutil
        ok = False
        if shutil.which("systemd-run"):
            try:
                ok = subprocess.run(["systemd-run", "--user", "--scope", "--quiet", "--collect",
                                     "--", "true"], capture_output=True,
                                    timeout=15).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                ok = False
        _SCOPE.append(ok)
    if not _SCOPE[0]:
        return list(cmd)
    props = _accepted(list(props))
    extra = [a for p in props for a in ("-p", p)] + (["--unit", unit] if unit else [])
    return ["systemd-run", "--user", "--scope", "--quiet", "--collect", *extra, "--", *cmd]


def _takes(props: list) -> bool:
    """Whether this systemd runs a user scope with `props` (probed once)."""
    if tuple(props) not in _PROPS_OK:
        try:
            ok = subprocess.run(["systemd-run", "--user", "--scope", "--quiet", "--collect",
                                 *[a for p in props for a in ("-p", p)], "--", "true"],
                                capture_output=True, timeout=15).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        _PROPS_OK[tuple(props)] = ok
    return _PROPS_OK[tuple(props)]


def _accepted(props: list) -> list:
    """`props`, or as much of it as this systemd takes (3.391): all, else
    all but oomd's (ManagedOOM*) properties, else none. A refusal is said
    once; the command still gets a scope of its own."""
    if not props:
        return []
    for cand in (props, [p for p in props if not p.startswith("ManagedOOM")]):
        if cand and _takes(cand):
            if cand is not props and (tuple(props), "told") not in _PROPS_OK:
                _PROPS_OK[(tuple(props), "told")] = True
                print(f"systemd-run refused oomd's properties; running with "
                      f"{' '.join(cand)} (3.391)", file=sys.stderr, flush=True)
            return cand
    if (tuple(props), "told") not in _PROPS_OK:
        _PROPS_OK[(tuple(props), "told")] = True
        print(f"systemd-run refused {' '.join(props)}; running without them (3.391)",
              file=sys.stderr, flush=True)
    return []


def scope_oom_kill(unit: str, wait_s: float = 5.0) -> tuple:
    """Who OOM-killed `<unit>.scope`, from the user journal (3.391):
    ("kernel", peak) for the kernel's OOM killer (the scope's MemoryMax, or
    the whole machine), ("systemd-oomd", peak) for oomd, ("", "") for
    neither. `peak` is the scope's "memory peak" from its last line, or "".
    The journal may lag the exit by a moment, so it is read for up to
    `wait_s`, until the scope's closing line is there."""
    end = time.monotonic() + wait_s
    who, found_at = "", 0.0
    while True:
        try:
            out = subprocess.run(["journalctl", "--user", "-u", f"{unit}.scope", "-o", "cat",
                                  "--no-pager"], capture_output=True, text=True,
                                 timeout=15).stdout
        except (OSError, subprocess.TimeoutExpired):
            return who, ""
        if "systemd-oomd killed" in out:
            who = "systemd-oomd"
        elif "OOM killer" in out or "oom-kill" in out:
            who = "kernel"
        m = re.search(r"([\d.]+[KMGT]?) memory peak", out)
        if who and not found_at:
            found_at = time.monotonic()
        # The peak line follows the kill line, if at all (a short scope
        # logs none): give it a second once the kill is seen.
        if (who and (m or time.monotonic() - found_at >= 1.0)) or time.monotonic() >= end:
            return who, m.group(1) if (who and m) else ""
        time.sleep(0.25)


def oom_first() -> None:
    """Make this process (and the children it starts) the kernel's first
    choice when memory runs out. An unprivileged process may raise its own
    score; a failure (no /proc) changes nothing. Used as a `preexec_fn`."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write(str(OOM_SCORE))
    except OSError:
        pass


def _slot_inherited() -> bool:
    """PICAR_SUITE_SLOT names this process or an ancestor (which holds a
    slot for as long as it lives): a reused pid or a value carried out of
    its holder's tree does not pass."""
    pid = os.environ.get(SLOT_ENV, "")
    return pid.isdigit() and (int(pid) == os.getpid() or int(pid) in _ancestors())


@contextmanager
def suite_slot(why: str = "", out=None, poll_s: float = SLOT_POLL_S):
    """Hold one of PICAR_SUITE_SLOTS (default SUITE_SLOTS) suite slots, then
    wait for `mem_floor_mb()` (PICAR_SUITE_MIN_FREE_MB, 0 = no gate; else
    the lesser of SUITE_MIN_FREE_MB and 40% of RAM) of room (`mem_room_mb()`:
    MemAvailable less a share of the missing swap headroom, 3.391), for at most PICAR_SUITE_MEM_WAIT_S (default
    SUITE_MEM_WAIT_S; then Busy, the slot let go). Yields PICAR_SUITE_SLOT's value for children (a
    child of a holder passes through), or None when nothing was taken
    (PICAR_HEAVY_LOCK=0, or a parent holds a slot)."""
    out = out or sys.stderr
    if os.environ.get("PICAR_HEAVY_LOCK") == "0":
        yield None
        return
    if _slot_inherited():
        yield os.environ[SLOT_ENV]
        return
    d = lock_dir()
    os.makedirs(d, exist_ok=True)
    n = max(1, _env_int("PICAR_SUITE_SLOTS", SUITE_SLOTS))
    fd, told = None, False
    try:
        while fd is None:
            for i in range(n):
                f = os.open(os.path.join(d, f"heavy-run.suite.{i}"), os.O_CREAT | os.O_RDWR, 0o644)
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    os.close(f)
                    continue
                fd = f
                os.ftruncate(fd, 0)
                os.pwrite(fd, f"pid {os.getpid()} {why} since {time.ctime()}\n".encode(), 0)
                break
            if fd is None:
                if not told:
                    print(f"{SLOT_WAIT_LINE} (at most {n} at once, 3.326)", file=out, flush=True)
                    told = True
                time.sleep(poll_s)
        floor = mem_floor_mb()
        end = time.monotonic() + _env_int("PICAR_SUITE_MEM_WAIT_S", SUITE_MEM_WAIT_S)
        next_line = 0.0
        while floor > 0:
            free = mem_room_mb()
            if free is None or free >= floor:
                break
            if time.monotonic() >= end:
                raise Busy(f"only {free} MB of memory available after waiting (MemAvailable "
                           f"less {swap_share():g} of the swap headroom missing, 3.391); a fast tier "
                           f"starts at {floor} MB (3.326). Swap stays used until its "
                           f"program reads it back or exits: close what holds memory or "
                           f"swap (sar -r -S; ps aux --sort=-rss; grep VmSwap "
                           f"/proc/*/status), or set PICAR_SUITE_SWAP_SHARE=0 (swap not "
                           f"counted) or PICAR_SUITE_MIN_FREE_MB=0 (no gate)")
            if time.monotonic() >= next_line:   # again every 5 minutes
                print(f"{MEM_WAIT_LINE}: {free} MB available (MemAvailable less "
                      f"{swap_share():g} of the swap headroom missing), a fast tier starts at "
                      f"{floor} MB (3.326, 3.391)",
                      file=out, flush=True)
                next_line = time.monotonic() + 300
            time.sleep(poll_s)
        yield str(os.getpid())
    finally:
        if fd is not None:
            os.close(fd)                # closing lets the slot go


def state(d: str) -> str:
    """FREE, SHARED or EXCLUSIVE, probed without waiting."""
    path = os.path.join(d, LOCK)
    if not os.path.exists(path):
        return "FREE"
    fd = os.open(path, os.O_RDONLY)
    try:
        for op, name in ((fcntl.LOCK_EX, "FREE"), (fcntl.LOCK_SH, "SHARED")):
            try:
                fcntl.flock(fd, op | fcntl.LOCK_NB)
                fcntl.flock(fd, fcntl.LOCK_UN)
                return name
            except BlockingIOError:
                continue
        return "EXCLUSIVE"
    finally:
        os.close(fd)


def exclusive_queued(d: str, level: str = "low") -> bool:
    """For a shared holder: an exclusive job is waiting. 3.403: when the
    queue holds an exclusive ticket, only one that ranks at `level` or above
    counts, so a high shared job never steps aside for a low exclusive one;
    with none there, the gate probe below finds a waiter that predates the
    queue. With a shared hold
    in place no shared acquirer waits at the gate; one passing through
    holds it for microseconds and a `--no-wait` one for at most GRACE_S. So
    a gate held at probes spanning longer than that is an exclusive job
    waiting in the queue. The probes are close (`QUEUE_PROBE_S`): two short
    holds back to back -- a second `--no-wait` attempt starting a moment
    after the first gave up -- leave the gate free only for a process's
    start-up, and probes 0.3 s apart missed that gap, so a shared job stepped
    aside for a job that was never queued (found 2026-10-31, 3.50.D5's gate)."""
    ex = [t for t in lock_queue.waiters(os.path.join(d, QUEUE)) if t.get("mode") == "exclusive"]
    if ex:
        return any(t["eff"] <= lock_queue.LEVELS.index(level) for t in ex)
    span, step = GRACE_S + 0.3, QUEUE_PROBE_S
    end = time.monotonic() + span
    while True:
        if not gate_waiting(d):
            return False
        if time.monotonic() >= end:
            return True
        time.sleep(step)


def gate_waiting(d: str) -> bool:
    """Whether a job is queued: an exclusive one waiting for holders, or a
    shared one waiting behind an exclusive holder (each holds the gate)."""
    path = os.path.join(d, GATE)
    if not os.path.exists(path):
        return False
    fd = os.open(path, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    except BlockingIOError:
        return True
    finally:
        os.close(fd)


def cmd_status() -> int:
    d = lock_dir()
    s = state(d)
    print(s)
    lines = holders(d)                  # prunes dead holders' notes either way
    if s != "FREE":
        for line in lines or [_describe(d)]:
            print(f"  {line}")
    queue = lock_queue.describe(os.path.join(d, QUEUE))
    if queue:
        print("queue, in serving order:")
        for line in queue:
            print(f"  {line}")
    elif gate_waiting(d):
        print("  a job is queued (holding the gate); new jobs wait behind it")
    return 0


def cmd_run(mode: str, why: str, cmd: list, wait: bool, priority=None) -> int:
    try:
        h = acquire(mode, why, wait, priority=priority)
    except ValueError as e:             # no level, or a bad one (3.403)
        print(f"desktop lock: {e}", file=sys.stderr)
        return 2
    except Busy as e:
        print(f"desktop lock busy: {e}", file=sys.stderr)
        return BUSY
    except Nested as e:
        print(f"desktop lock: {e}", file=sys.stderr)
        return 1
    env = dict(os.environ)
    if h is not None:
        env[ENV] = token(mode)
        # 3.403: a board lock the command takes waits at this hold's level,
        # so a high live run is not stuck behind normal board waiters
        # while it holds the desktop.
        env[lock_queue.PRIORITY_ENV] = h.level
    try:
        p = subprocess.Popen(own_scope(cmd), env=env, preexec_fn=oom_first)   # 3.326
        signal.signal(signal.SIGTERM, lambda *_: p.send_signal(signal.SIGTERM))
        while True:
            try:
                return p.wait()
            except KeyboardInterrupt:   # the child got the terminal's too
                continue
    finally:
        if h is not None:
            h.release()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    for m in MODES:
        p = sub.add_parser(m)
        p.add_argument("--why", default="")
        p.add_argument("--no-wait", action="store_true")
        p.add_argument("--priority", choices=lock_queue.LEVELS, default=None,
                       help="place in the queue (3.403), required unless "
                            "PICAR_LOCK_PRIORITY is set. " + lock_queue.GUIDE)
        p.add_argument("command", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    if a.cmd == "status":
        return cmd_status()
    cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
    if not cmd:
        ap.error("give a command after --")
    return cmd_run(a.cmd, a.why, cmd, not a.no_wait, a.priority)


if __name__ == "__main__":
    sys.exit(main())
