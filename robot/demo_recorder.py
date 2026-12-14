# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/demo_recorder.py

`PLAN-ros-alignment.md` 3.335.B -- teleop demonstrations: what a person
drives, kept as (observation, action) samples for imitation learning. Off
unless `demo.record` in config/robot.yaml or `DEMO_RECORD=1`; the robot server
owns it, because that is where every command is arbitrated and every sensor
is read.

**It only watches.** A route hands it the command and the answer the route
already gave (`watch()`, after the handler returns): one list append under a
lock, and nothing is read, encoded or written on a request's thread. One
thread of its own samples the streams at `rate_hz` (default 5) and writes.
It never takes `motion_lock`, never touches the wheel loop, and a fault in it
is logged and counted, never raised into a route.

**An episode** opens on a person's first move (a FORWARD, REVERSE, LEFT or
RIGHT verb, or a non-zero `/wheels`, from a driver of the MANUAL rank; a
camera step or a STOP does not) and ends after `pause_s` (default 10)
without a person's command or a person's verb still running, when the free
disk falls below `min_free_mb`, or at shutdown. Below the floor, or after a
write that failed, no episode opens for `LOW_DISK_RETRY_S` or
`ERROR_BACKOFF_S` (5 s each): a person's commands meanwhile are counted
(`commands_while_low_disk`, `commands_while_error`), and a sample whose
write failed has its commands counted (`commands_unwritten`), never queued
again. It is one directory,
`<dir>/<UTC start>-<house or "rover">/`:

* `meta.json`, written at the start and again at the end (atomically), with
  `ended` and its reason; a missing `ended` reads as `unfinished`.
* `samples.jsonl`, one sample a line, each flushed and fsynced: a power cut
  loses at most the line being written, and `read_episode()` skips it.
* `frame-NNNNNN.jpg`, the bytes `/frame` serves, fsynced before its line.

**A sample** holds each stream with its own stamp (`wall`, `mono`, and `src`:
`capture` when the body stamped the reading, `read` when only the read's
return can say), so lag is measured, never assumed. A stream that could not
be read is `{"missing": <why>}` and named in `missing`; it is never filled
from an older reading. `commands` lists every command noted since the
previous sample, each in exactly one sample; `command` is the one in force.
The scan keeps 3.373's row shape (`mono`, `wall`, `a0`, `da`, `r`, `usable`).

**The autonomous lead-in (step A1, DAgger's data).** While an autonomous
driver has MOVED the body within `lead_in_s` (ros's idle zero twists do not
count), samples are kept in memory; a
person's takeover writes them at the head of its episode, so the brain's
approach and the person's correction share one episode, labelled by driver.
"""

import base64
import collections
import functools
import json
import logging
import math
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from robot import identity
from robot.interface import DRIVER_MANUAL, DRIVER_UNKNOWN, driver_priority

log = logging.getLogger("robot.demo_recorder")

DEFAULTS = {
    "record": False,
    "dir": "recordings/demos",
    "rate_hz": 5.0,
    "pause_s": 10.0,
    "lead_in_s": 10.0,
    "min_free_mb": 2000,
}
FREE_CHECK_S = 1.0          # how often the disk floor is read during an episode
LOW_DISK_RETRY_S = 5.0      # below the floor, the next start is tried after this
ERROR_BACKOFF_S = 5.0       # after a failed write, no episode opens for this long
MOVES = frozenset({"FORWARD", "REVERSE", "LEFT", "RIGHT"})   # robot/server.py BODY_MOVES
MAX_NOTES = 20_000          # pending commands kept between samples (a burst far past any client)
SAMPLES = "samples.jsonl"
META = "meta.json"
STREAMS_REQUIRED = ("frame", "scan", "odometry", "command")   # criterion 7

_local = threading.local()


def settings(raw: Optional[dict] = None) -> dict:
    """The `demo:` block over DEFAULTS, then `DEMO_RECORD` ("1"/"0") and
    `DEMO_DIR` over it. "" leaves the yaml's value."""
    out = dict(DEFAULTS)
    out.update({k: v for k, v in ((raw or {}).get("demo") or {}).items() if v is not None})
    flag = os.environ.get("DEMO_RECORD", "")
    if flag:
        if flag not in ("0", "1"):
            raise ValueError(f"DEMO_RECORD must be 0 or 1, got {flag!r}")
        out["record"] = flag == "1"
    directory = os.environ.get("DEMO_DIR", "")
    if directory:
        out["dir"] = directory
    for key in ("rate_hz", "pause_s", "lead_in_s", "min_free_mb"):
        v = out[key]
        if not (isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)):
            raise ValueError(f"demo.{key} must be a finite number, got {v!r}")
    if out["rate_hz"] <= 0 or out["rate_hz"] > 30:
        raise ValueError(f"demo.rate_hz must be in (0, 30], got {out['rate_hz']}")
    if out["pause_s"] <= 0 or out["lead_in_s"] < 0 or out["min_free_mb"] < 0:
        raise ValueError("demo.pause_s must be positive; lead_in_s and min_free_mb not negative")
    return out


def annotate(**fields) -> None:
    """Add facts to the command being watched on this thread (`verb_seq`
    once arbitration gave one; the speed a battery cap left). A no-op when
    nothing is watched."""
    note = getattr(_local, "note", None)
    rec = getattr(_local, "rec", None)
    if note is not None and rec is not None:
        with rec._lock:          # the sampler copies the command in force under it
            note.update(fields)


# Names the robot server stops under itself, never a person's press.
SERVER_DRIVERS = frozenset({"server-shutdown"})


def is_person(driver: str) -> bool:
    return driver not in SERVER_DRIVERS and driver_priority(driver) >= DRIVER_MANUAL


def is_move(note: dict) -> bool:
    """A command that moves the body: a FORWARD, REVERSE, LEFT or RIGHT
    verb, or wheels not both zero. A camera step, a STOP or a zero wheel
    command is not."""
    if note["kind"] == "verb":
        return note.get("action") in MOVES
    if note["kind"] == "wheels":
        return bool(note.get("left_rad_s") or note.get("right_rad_s"))
    return False


def opens_episode(note: dict) -> bool:
    """A person's move."""
    return is_person(note["driver"]) and is_move(note)


def fate(outcome) -> str:
    """`executed`, `clamped` or `refused`, from what the route answered.
    `error` for a request the route rejected outright (a 4xx/5xx)."""
    if not isinstance(outcome, dict):
        return "error"
    if "http_status" in outcome:
        return "error"
    if not outcome.get("executed"):
        return "refused"
    if outcome.get("reserve_capped") or outcome.get("clamped") or outcome.get("speed_cap") or _ended_short(outcome.get("result")):
        return "clamped"
    return "executed"


def _ended_short(result, depth=0) -> bool:
    """A verb the veto cut short says `ended: clamped` (or `stopped`)
    somewhere in its result."""
    if depth > 4:
        return False
    if isinstance(result, dict):
        if result.get("ended") in ("clamped", "stopped"):
            return True
        return any(_ended_short(v, depth + 1) for v in result.values())
    if isinstance(result, list):
        return any(_ended_short(v, depth + 1) for v in result)
    return False


def _safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s or "rover").strip("_") or "rover"


def _fsync(fd: int) -> None:
    """`os.fsync`, named so a test can fail it for this module only."""
    os.fsync(fd)


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        _fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        _fsync(f.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def free_mb(path) -> float:
    return shutil.disk_usage(path).free / (1 << 20)


class LowDisk(OSError):
    """The free space is under the floor: no episode starts or goes on."""


class Episode:
    """One open episode's files."""

    def __init__(self, root: Path, house: str, meta: dict, wall: float):
        root.mkdir(parents=True, exist_ok=True)
        base = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(wall)) + "-" + _safe_name(house)
        for n in range(1000):
            path = root / (base + (f"-{n}" if n else ""))
            try:
                path.mkdir()
                break
            except FileExistsError:
                continue
        else:
            raise OSError(f"no free episode name under {root} for {base}")
        _fsync_dir(root)
        self.path = path
        self.name = path.name
        self.meta = {**meta, "episode": self.name, "started_wall": wall}
        self.samples = 0
        self.frames = 0
        self.bytes = 0
        self.drivers = collections.Counter()
        self.missing = collections.Counter()
        self.commands = 0
        _write_atomic(path / META, json.dumps(self.meta, sort_keys=True).encode())
        self._f = open(path / SAMPLES, "a")

    def write_frame(self, data: bytes) -> str:
        name = f"frame-{self.frames:06d}.jpg"
        with open(self.path / name, "wb") as f:
            f.write(data)
            f.flush()
            _fsync(f.fileno())
        self.frames += 1
        self.bytes += len(data)
        return name

    def append(self, sample: dict) -> None:
        line = json.dumps(_finite(sample), sort_keys=True, default=str, allow_nan=False) + "\n"
        self._f.write(line)
        self._f.flush()
        _fsync(self._f.fileno())
        if self.samples == 0:
            _fsync_dir(self.path)
        self.samples += 1
        self.bytes += len(line)
        self.commands += len(sample.get("commands", ()))
        for c in sample.get("commands", ()):
            self.drivers[c["driver"]] += 1
        for m in sample.get("missing", ()):
            self.missing[m] += 1

    def close(self, reason: str, wall: float) -> dict:
        try:
            self._f.close()
        except OSError:
            pass
        self.meta.update(ended=reason, ended_wall=wall, samples=self.samples,
                         frames=self.frames, bytes=self.bytes, commands=self.commands,
                         drivers=dict(self.drivers), missing=dict(self.missing))
        try:
            _write_atomic(self.path / META, json.dumps(self.meta, sort_keys=True).encode())
        except OSError:
            log.exception("demo: %s: the closing meta.json was not written", self.name)
        return self.meta


class DemoRecorder:
    """See the module docstring. `streams` maps a name to a no-argument
    callable answering as the route of that name does: `frame`, `scan`,
    `depth`, `odometry`, and optionally `pose`."""

    def __init__(self, cfg: dict, house: str = "rover", meta: Optional[dict] = None,
                 clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time):
        self.cfg = cfg
        self.root = Path(cfg["dir"])
        self.period = 1.0 / float(cfg["rate_hz"])
        self.house = house
        self.base_meta = {"rate_hz": cfg["rate_hz"], "pause_s": cfg["pause_s"],
                          "lead_in_s": cfg["lead_in_s"], "house": house,
                          "format": "3.335.B", **(meta or {})}
        self.clock, self.wall = clock, wall
        self.streams: dict = {}
        self._lock = threading.Lock()
        self._pending: list = []
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._episode: Optional[Episode] = None
        self._lead = collections.deque()
        self._in_force: Optional[dict] = None
        self._running: dict = {}      # seq -> a command whose route has not answered
        self._hold_until = -math.inf  # no episode opens before this (low disk, a failed write)
        self._hold_reason = ""
        self._closed = False          # set by close() or a failed start: routes pass straight through
        self._warned_low_disk = False
        self._last_person = -math.inf
        self._last_auto = -math.inf
        self._open_wanted = False
        self._end_wanted: Optional[str] = None
        self._seq = 0          # every command noted, so a gap is a drop
        self.counts = collections.Counter()
        self.last_episode: Optional[dict] = None
        self.episodes = 0
        self.low_disk = False

    # ---- the routes' side: never blocks, never raises ----
    def watch(self, kind: str):
        """A route decorator. On arrival the command is stamped and becomes
        the command in force (a sample taken while a verb runs shows that
        verb, `running`); when the route returns it is queued with the
        answer, for the next sample's `commands`. The outermost watched call
        on a thread is the one noted (`/action`'s STOP runs `/stop`'s
        handler inside it). Nothing here may raise into the route."""
        def wrap(fn):
            @functools.wraps(fn)
            def watched(*args, **kwargs):
                if self._closed or getattr(_local, "note", None) is not None:
                    return fn(*args, **kwargs)
                note = None
                try:
                    note = self._arrive(kind, kwargs)
                except Exception:  # noqa: BLE001 -- the recorder never breaks a route
                    log.exception("demo: a command was not noted")
                _local.note, _local.rec = note, self
                out = None
                try:
                    out = fn(*args, **kwargs)
                    return out
                except Exception as e:  # noqa: BLE001 -- noted, then raised as it was
                    out = {"http_status": getattr(e, "status_code", 500),
                           "detail": str(getattr(e, "detail", e))[:500]}
                    raise
                finally:
                    _local.note = _local.rec = None
                    if note is not None:
                        try:
                            self._finish(note, out)
                        except Exception:  # noqa: BLE001
                            log.exception("demo: a command's answer was not noted")
            return watched
        return wrap

    def _arrive(self, kind: str, kwargs: dict) -> dict:
        driver = (kwargs.get("x_driver") or "").strip() or DRIVER_UNKNOWN
        req = kwargs.get("req")
        body = req.model_dump() if hasattr(req, "model_dump") else {}
        note = {**body, "kind": kind, "driver": driver,
                "mono": self.clock(), "wall": self.wall()}
        if kind == "stop":
            note["action"] = "STOP"
        mission = identity.request_mission_id()
        if mission:
            note["mission"] = mission
        opens = opens_episode(note)
        with self._lock:
            self._seq += 1
            note["seq"] = self._seq
            if note["kind"] != "verb" or note.get("action") in MOVES or note.get("action") == "STOP":
                self._in_force = note      # a camera step never hides the wheels' command
            self._running[note["seq"]] = note
            if is_person(driver):
                self._last_person = note["mono"]
                if opens and self._episode is None:
                    self._open_wanted = True
                    self._wake.set()
            elif driver not in SERVER_DRIVERS and is_move(note):
                # Autonomy MOVING: ros's idle zero twists keep no lead-in.
                self._last_auto = note["mono"]
        return note

    def _hold(self, until: float, reason: str) -> None:
        """No episode opens before `until` (under the lock). A person's
        commands already queued, and those that end before it, belong to no
        episode: counted as `commands_while_<reason>`; autonomy's stay for
        the lead-in."""
        self._hold_until, self._hold_reason = until, reason
        people = [n for n in self._pending if is_person(n["driver"])]
        self.counts[f"commands_while_{reason}"] += len(people)
        self._pending = [n for n in self._pending if not is_person(n["driver"])]

    def _finish(self, note: dict, outcome) -> None:
        mono = self.clock()
        with self._lock:
            note["outcome"] = outcome
            note["ended_mono"] = mono
            self._running.pop(note["seq"], None)
            if is_person(note["driver"]):
                self._last_person = mono
                if mono < self._hold_until:     # it ended in a hold: no episode is its
                    self.counts[f"commands_while_{self._hold_reason}"] += 1
                    return
            if self._closed:                    # ended after the recorder closed
                self.counts["commands_outside"] += 1
                return
            if len(self._pending) >= MAX_NOTES:
                self.counts["notes_dropped"] += 1
                return
            self._pending.append(note)

    def end_episode(self, reason: str = "switch") -> None:
        """End the open episode at the next pass (the twin's Record switch)."""
        with self._lock:
            self._end_wanted = reason
        self._wake.set()

    # ---- life ----
    def start(self, streams: dict) -> None:
        self.streams = dict(streams)
        self._thread = threading.Thread(target=self._run, daemon=True, name="demo-recorder")
        try:
            self._thread.start()
        except BaseException:
            self._closed = True       # nothing samples: the routes stop noting
            self._thread = None       # never started: close() must not join it
            self.counts["start_failed"] += 1
            raise

    def close(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)
        with self._lock:
            self._closed = True
            self.counts["commands_outside"] += len(self._pending)
            self._pending.clear()

    def status(self) -> dict:
        with self._lock:
            ep = self._episode
            return {"recording": ep is not None, "episode": ep.name if ep else None,
                    "episodes": self.episodes, "low_disk": self.low_disk,
                    "counts": dict(self.counts), "last_episode": self.last_episode}

    # ---- the sampler thread ----
    def _run(self) -> None:
        next_due = self.clock()
        next_free = -math.inf
        while not self._stop.is_set():
            now = self.clock()
            with self._lock:
                ep = self._episode
                open_wanted, end_wanted = self._open_wanted, self._end_wanted
                self._open_wanted, self._end_wanted = False, None
                last_person, last_auto = self._last_person, self._last_auto
            try:
                if ep is None and open_wanted and now < self._hold_until:
                    open_wanted = False      # held: `_finish` counts a person's commands
                if ep is None and open_wanted:
                    ep = self._open(now)
                    next_due = now
                if ep is not None:
                    if end_wanted:
                        self._sample(now)
                        self._close(end_wanted)
                        continue
                    if now >= next_free:
                        next_free = now + FREE_CHECK_S
                        if free_mb(ep.path) < self.cfg["min_free_mb"]:
                            self.low_disk = True
                            self._sample(now)
                            self._close("low_disk")
                            continue
                    if now >= next_due:
                        self._sample(now)
                        next_due = max(next_due + self.period, now)
                    if now - last_person > self.cfg["pause_s"]:
                        with self._lock:     # a person's command since the read keeps it open,
                            paused = (self.clock() - self._last_person > self.cfg["pause_s"]
                                      # ...as does a person's verb still running
                                      and not any(is_person(n["driver"])
                                                  for n in self._running.values()))
                        if paused:
                            self._sample(self.clock())
                            self._close("pause")
                            continue
                elif now - last_auto <= self.cfg["lead_in_s"]:
                    if now >= next_due:
                        self._sample(now, lead=True)
                        next_due = max(next_due + self.period, now)
                else:
                    self._trim_lead(now)
                    with self._lock:
                        # Nothing open, no autonomy driving: a person's STOP
                        # or a zero wheel command belongs to no episode. Not
                        # when a person's move arrived since the read above:
                        # it opens the next pass's episode.
                        if not self._open_wanted:
                            self.counts["commands_outside"] += len(self._pending)
                            self._pending.clear()
                    next_due = now
                    self._wake.wait(1.0)
                    self._wake.clear()
                    continue
            except LowDisk as e:
                if not self._warned_low_disk:      # said once, not on every press
                    self._warned_low_disk = True
                    log.warning("demo: %s under %s, below the floor of %s MB: not recording",
                                e, self.root, self.cfg["min_free_mb"])
                self.low_disk = True
                with self._lock:
                    self.counts["refused_low_disk"] += 1
                    self._hold(now + LOW_DISK_RETRY_S, "low_disk")
            except Exception:  # noqa: BLE001 -- the thread outlives one bad pass
                with self._lock:
                    self.counts["errors"] += 1
                log.exception("demo: a sampling pass failed")
                # Backed off: a write that fails once (a full or read-only
                # disk) would fail again on the next pass's new episode.
                with self._lock:
                    self._hold(self.clock() + ERROR_BACKOFF_S, "error")
                if self._episode is not None:
                    self._close("error")
            wait = max(0.0, next_due - self.clock())
            self._wake.wait(min(wait, self.period))
            self._wake.clear()
        if self._episode is not None:
            try:
                self._sample(self.clock())
            except Exception:  # noqa: BLE001
                log.exception("demo: the last sample at shutdown failed")
            self._close("shutdown")
        with self._lock:       # what no episode will hold, counted
            self.counts["lead_commands_trimmed"] += sum(len(x.get("commands", ()))
                                                        for x, _ in self._lead)
            self._lead.clear()
            self.counts["commands_outside"] += len(self._pending)
            self._pending.clear()

    def _open(self, now: float) -> Episode:
        self.root.mkdir(parents=True, exist_ok=True)
        free = free_mb(self.root)
        if free < self.cfg["min_free_mb"]:
            raise LowDisk(f"{free:.0f} MB free")
        self.low_disk = self._warned_low_disk = False
        ep = Episode(self.root, self.house, self.base_meta, self.wall())
        with self._lock:
            # Before the lead-in is written: a write that fails closes it
            # ("error") rather than leaving an open file behind.
            self._episode = ep
            self.episodes += 1
        self._trim_lead(now)
        lead = list(self._lead)
        self._lead.clear()
        if any(c for s, _ in lead for c in s.get("commands", ())):
            for i, (sample, frame) in enumerate(lead):
                try:
                    self._commit(ep, sample, frame)
                except BaseException:
                    self.counts["commands_unwritten"] += sum(len(x.get("commands", ()))
                                                             for x, _ in lead[i:])
                    raise
        else:
            self.counts["lead_commands_trimmed"] += sum(len(s.get("commands", ()))
                                                        for s, _ in lead)
        log.info("demo: episode %s opened (%d lead-in samples)", ep.name, ep.samples)
        return ep

    def _close(self, reason: str) -> None:
        with self._lock:
            ep, self._episode = self._episode, None
            # A person's move that arrived while this episode was closing
            # saw it open and asked for none: it opens the next one.
            if reason not in ("low_disk", "error") and any(
                    opens_episode(n) for n in [*self._pending, *self._running.values()]):
                self._open_wanted = True
                self._wake.set()
        if ep is None:
            return
        meta = ep.close(reason, self.wall())
        self.last_episode = {k: meta.get(k) for k in ("episode", "ended", "samples", "commands")}
        log.info("demo: episode %s ended (%s): %d samples, %d commands, %d bytes",
                 ep.name, reason, ep.samples, ep.commands, ep.bytes)

    def _trim_lead(self, now: float) -> None:
        while self._lead and now - self._lead[0][0]["mono"] > self.cfg["lead_in_s"]:
            sample, _ = self._lead.popleft()
            self.counts["lead_commands_trimmed"] += len(sample.get("commands", ()))

    def _sample(self, now: float, lead: bool = False) -> None:
        mono, wall = self.clock(), self.wall()
        sample = {"mono": round(mono, 4), "wall": round(wall, 4), "missing": []}
        frame_bytes = None
        for name in ("frame", "scan", "depth", "odometry", "pose"):
            fn = self.streams.get(name)
            if fn is None:
                if name != "pose":
                    sample[name] = {"missing": "no_stream"}
                    sample["missing"].append(name)
                continue
            try:
                got = fn()
            except Exception as e:  # noqa: BLE001 -- a stream down is a stream missing
                got = e
            r_mono, r_wall = self.clock(), self.wall()
            row, data = _row(name, got, r_mono, r_wall)
            if name == "frame":
                frame_bytes = data
            sample[name] = row
            if "missing" in row and name != "pose":
                sample["missing"].append(name)
        with self._lock:
            cmds, self._pending = self._pending, []
            try:
                rows = [_command_row(c) for c in cmds]
                in_force = (_command_row(self._in_force) if self._in_force is not None
                            else None)
            except Exception:
                self.counts["commands_unwritten"] += len(cmds)
                raise
        sample["commands"] = rows
        if in_force is None:
            sample["command"] = {"missing": "no_command_yet"}
            sample["missing"].append("command")
        else:
            sample["command"] = {**in_force, "age_s": round(mono - in_force["mono"], 4)}
        if lead:
            self._lead.append((sample, frame_bytes))
            self._trim_lead(now)
            return
        try:
            self._commit(self._episode, sample, frame_bytes)
        except BaseException:
            # Counted, never queued again: a line whose fsync failed may be
            # on disk already, and a second copy would break "exactly once".
            self.counts["commands_unwritten"] += len(cmds)
            raise

    def _commit(self, ep: Episode, sample: dict, frame: Optional[bytes]) -> None:
        if frame is not None and "missing" not in sample["frame"]:
            sample["frame"]["file"] = ep.write_frame(frame)
        sample["seq"] = ep.samples
        ep.append(sample)


def _stamp(row: dict, src: str, wall: float, r_mono: float, r_wall: float) -> dict:
    row["wall"] = round(wall, 4)
    row["mono"] = round(r_mono - (r_wall - wall), 4)
    row["src"] = src
    return row


def _real(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _row(name: str, got, r_mono: float, r_wall: float):
    """One stream's reading as a sample row, and the frame's bytes."""
    if isinstance(got, Exception):
        detail = getattr(got, "detail", None) or str(got) or type(got).__name__
        return {"missing": f"error: {str(detail)[:200]}"}, None
    if not isinstance(got, dict):
        return {"missing": f"not a dict: {type(got).__name__}"}, None
    if name == "frame":
        b64 = got.get("image_base64")
        if not b64:
            return {"missing": "no_pixels"}, None
        try:
            data = base64.b64decode(b64, validate=True)
        except (ValueError, TypeError):
            return {"missing": "bad_base64"}, None
        cap = got.get("captured_at")
        row = {"media_type": got.get("media_type"), "bytes": len(data)}
        if _real(cap):
            return _stamp(row, "capture", float(cap), r_mono, r_wall), data
        return _stamp(row, "read", r_wall, r_mono, r_wall), data
    if name == "scan":
        if not got.get("usable"):
            return {"missing": "unusable"}, None
        r = [None if v is None else round(float(v), 3) for v in got.get("ranges_m") or []]
        row = {"a0": got.get("angle_min_deg"), "da": got.get("angle_increment_deg"),
               "r": r, "usable": True}
        src = "capture" if got.get("stamp_source") == "capture" else "read"
        st = got.get("stamp_unix") if src == "capture" and _real(got.get("stamp_unix")) else r_wall
        return _stamp(row, src, float(st), r_mono, r_wall), None
    if name == "odometry":
        if not got.get("usable"):
            return {"missing": "unusable"}, None
        row = {k: got.get(k) for k in ("distance_m", "heading_deg") if k in got}
        cap = got.get("captured_at")
        if _real(cap):
            return _stamp(row, "capture", float(cap), r_mono, r_wall), None
        return _stamp(row, "read", r_wall, r_mono, r_wall), None
    if name == "depth":
        row = {k: got.get(k) for k in ("rows", "cols", "fov_deg", "pan_deg", "zones", "path")
               if k in got}
        if "usable" in got:
            row["usable"] = got["usable"]
        return _stamp(row, "read", r_wall, r_mono, r_wall), None
    if name == "pose":
        if not got.get("usable", True):
            return {"missing": "unusable"}, None
        row = {k: v for k, v in got.items() if k not in ("usable",)}
        return _stamp(row, "read", r_wall, r_mono, r_wall), None
    return {"missing": "unknown_stream"}, None


def _command_row(c: dict) -> dict:
    """A command as a sample keeps it. `mono`/`wall`: when it arrived;
    `ended_mono`: when the route answered. Without an answer yet it is
    `running` (a verb under way)."""
    row = {k: c[k] for k in ("seq", "kind", "driver", "action", "speed", "asked_speed",
                             "duration", "angle", "left_rad_s", "right_rad_s", "verb_seq",
                             "mission")
           if c.get(k) is not None}
    row["mono"] = round(c["mono"], 4)
    row["wall"] = round(c["wall"], 4)
    if "ended_mono" not in c:
        row["running"] = True
        return row
    row["ended_mono"] = round(c["ended_mono"], 4)
    outcome = c.get("outcome")
    if c.get("asked_speed") is not None and isinstance(outcome, dict):
        outcome = {**outcome, "reserve_capped": True}
    row["fate"] = fate(outcome)
    row["outcome"] = _plain(outcome)
    return row


def _finite(o, depth=0):
    """A sample as JSON can hold it: a NaN or an infinity (a stream's own
    reading) becomes null, never a write that fails."""
    if depth > 12:
        return o
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _finite(v, depth + 1) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_finite(v, depth + 1) for v in o]
    return o


def _plain(o, depth=0):
    """The outcome as JSON can hold it: non-finite numbers as their text."""
    if depth > 8:
        return str(o)
    if isinstance(o, dict):
        return {str(k): _plain(v, depth + 1) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_plain(v, depth + 1) for v in o]
    if isinstance(o, float) and not math.isfinite(o):
        return str(o)
    if o is None or isinstance(o, (str, int, float, bool)):
        return o
    return str(o)


# ---- reading back (tests, tools/demo_export.py) ----
def read_episode(path) -> dict:
    """An episode as written: `meta`, `samples`, `skipped` (lines that did
    not parse) and `cut_last` (the last line was cut, by a power loss). Only
    the final line may be cut; a bad line before it is counted in
    `bad_inner`."""
    path = Path(path)
    meta = json.loads((path / META).read_text())
    raw = (path / SAMPLES).read_bytes() if (path / SAMPLES).exists() else b""
    lines = raw.split(b"\n")
    samples, bad_inner, cut_last = [], 0, False
    body = [ln for ln in lines if ln]
    for i, ln in enumerate(body):
        try:
            samples.append(json.loads(ln))
        except (json.JSONDecodeError, UnicodeDecodeError):
            if i == len(body) - 1:
                cut_last = True
            else:
                bad_inner += 1
    return {"meta": meta, "samples": samples, "skipped": int(cut_last) + bad_inner,
            "cut_last": cut_last, "bad_inner": bad_inner,
            "unfinished": "ended" not in meta, "path": str(path)}


def episodes(root) -> list:
    """Every episode directory under `root`, oldest first."""
    root = Path(root)
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir() and (p / META).exists())
