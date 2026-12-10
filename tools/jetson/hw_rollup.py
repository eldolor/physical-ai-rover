# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.366.C (docs/plans/ros-alignment/3.366-hw-metrics.md): the named
metrics of a `hw_metrics` row, their high and low water marks per mission
or survey and per UTC day, the `latest.json` the brain serves to the twin,
and the outbox that backs closed rollups up.

Standard library only, like `hw_metrics`. Everything here is driven by the
logger's loop (`Rollups.add(row)` once a row); nothing runs on its own.

A rollup keeps, for each metric, the lowest and highest value, the wall
time of each, the mean and the count. A cumulative counter (late wheel
ticks, failed commands) is rolled up the same way, so its rise inside a
rollup is `hi - lo` while the robot server did not restart.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from typing import Callable, Optional

SCHEMA = 1
STALE_S = 5.0                 # latest.json older than this is stale (the brain says so)


def _get(d, *path):
    for key in path:
        if not isinstance(d, dict):
            return None
        d = d.get(key)
    return d


def _f(v) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v)
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def _ms(v) -> Optional[float]:
    v = _f(v)
    return round(v * 1000.0, 1) if v is not None else None


def metrics_of(row: dict) -> dict:
    """{name: (value, unit)} for every named metric the row carries. The
    names are the rollups' and the twin's; a metric the row lacks is left
    out, never zero."""
    out = {}

    def put(name, value, unit):
        value = _f(value)
        if value is not None:
            out[name] = (value, unit)

    temps = row.get("temp_c") if isinstance(row.get("temp_c"), dict) else {}
    for zone, c in temps.items():
        if isinstance(zone, str) and zone.endswith("-thermal"):
            put(f"temp.{zone[:-len('-thermal')]}", c, "C")
    rails = row.get("rails") if isinstance(row.get("rails"), dict) else {}
    for label, r in rails.items():
        put(f"power.{label}", _get(r, "mw"), "mW")
    busy = [v for v in (_get(row, "cpu", "busy_pct") or {}).values() if _f(v) is not None] \
        if isinstance(_get(row, "cpu", "busy_pct"), dict) else []
    if busy:
        put("cpu.busy_avg", sum(busy) / len(busy), "%")
        put("cpu.busy_max", max(busy), "%")
    mhz = [v for v in (_get(row, "cpu", "mhz") or {}).values() if _f(v) is not None] \
        if isinstance(_get(row, "cpu", "mhz"), dict) else []
    if mhz:
        put("cpu.mhz_max", max(mhz), "MHz")
    put("gpu.load", row.get("gpu_load_pct"), "%")
    put("mem.available", _get(row, "mem_mb", "available"), "MB")
    put("mem.swap_used", _get(row, "mem_mb", "swap_used"), "MB")
    put("fan.rpm", _get(row, "fan", "rpm"), "rpm")
    throttle = row.get("throttle") if isinstance(row.get("throttle"), dict) else {}
    states = [_f(v) for k, v in throttle.items() if k != "pwm-fan" and _f(v) is not None]
    if states:
        put("throttle.max", max(states), "state")
    load = row.get("load")
    if isinstance(load, list) and load:
        put("load.1m", load[0], "")
    procs = row.get("procs") if isinstance(row.get("procs"), dict) else {}
    for svc, p in procs.items():
        put(f"proc.{svc}.cpu", _get(p, "cpu_pct"), "%")
        put(f"proc.{svc}.rss", _get(p, "rss_mb"), "MB")

    robot = row.get("robot") if isinstance(row.get("robot"), dict) else {}
    put("robot.wheel.late_ticks", _get(robot, "wheel_loop", "late_ticks"), "count")
    put("robot.wheel.max_dt", _ms(_get(robot, "wheel_loop", "max_dt_s")), "ms")
    put("robot.board.age", _ms(_get(robot, "motor_board", "age_s")), "ms")
    put("robot.board.cmd_failed", _get(robot, "motor_board", "command", "failed"), "count")
    put("robot.board.cmd_sent", _get(robot, "motor_board", "command", "sent"), "count")
    put("robot.lidar.age", _ms(_get(robot, "lidar", "last_packet_age_s")), "ms")
    put("robot.lidar.unusable", _get(robot, "lidar", "revolutions_unusable"), "count")
    put("robot.camera.age", _ms(_get(robot, "camera", "age_s")), "ms")
    put("robot.depth.age", _ms(_get(robot, "depth", "age_s")), "ms")
    put("robot.depth.compute", _get(robot, "depth", "compute_ms"), "ms")
    put("robot.battery", _get(robot, "battery", "v"), "V")
    put("brain.tick_age", _get(row, "brain", "seconds_since_last_tick"), "s")
    put("mission.elapsed", _get(row, "mission", "elapsed_s"), "s")
    put("mission.cloud_calls", _get(row, "mission", "cloud_calls"), "count")
    return out


class Rollup:
    def __init__(self, kind: str, rid: str, job: Optional[str] = None, part: int = 1):
        self.kind, self.id, self.job, self.part = kind, rid, job, part
        self.start_wall: Optional[float] = None
        self.end_wall: Optional[float] = None
        self.rows = 0
        self.boot_ids: list = []
        self.revisions: list = []
        self.m: dict = {}

    def add(self, row: dict, metrics: dict) -> None:
        wall = _f(row.get("wall"))
        if self.start_wall is None:
            self.start_wall = wall
        self.end_wall = wall
        self.rows += 1
        for key, seen in (("boot_id", self.boot_ids),
                          ("revision", self.revisions)):
            v = row.get(key) if key == "boot_id" else _get(row, "robot", "identity", "git_revision")
            if isinstance(v, str) and v not in seen:
                seen.append(v)
        for name, (v, unit) in metrics.items():
            s = self.m.get(name)
            if s is None:
                self.m[name] = {"unit": unit, "lo": v, "lo_at": wall, "hi": v, "hi_at": wall,
                                "sum": v, "n": 1}
                continue
            if v < s["lo"]:
                s["lo"], s["lo_at"] = v, wall
            if v > s["hi"]:
                s["hi"], s["hi_at"] = v, wall
            s["sum"] += v
            s["n"] += 1

    def to_dict(self) -> dict:
        return {"schema": SCHEMA, "kind": self.kind, "id": self.id, "part": self.part,
                "job": self.job,
                "start_wall": self.start_wall, "end_wall": self.end_wall, "rows": self.rows,
                "boot_ids": list(self.boot_ids), "revisions": list(self.revisions),
                "metrics": {name: {"unit": s["unit"], "lo": s["lo"], "lo_at": s["lo_at"],
                                   "hi": s["hi"], "hi_at": s["hi_at"],
                                   "mean": round(s["sum"] / s["n"], 3), "n": s["n"]}
                            for name, s in sorted(self.m.items())}}

    @classmethod
    def from_dict(cls, d: dict) -> "Rollup":
        r = cls(d["kind"], d["id"], d.get("job"), int(d.get("part") or 1))
        r.start_wall, r.end_wall, r.rows = d.get("start_wall"), d.get("end_wall"), d.get("rows", 0)
        r.boot_ids = list(d.get("boot_ids") or [])
        r.revisions = list(d.get("revisions") or [])
        for name, s in (d.get("metrics") or {}).items():
            r.m[name] = {"unit": s["unit"], "lo": s["lo"], "lo_at": s["lo_at"], "hi": s["hi"],
                         "hi_at": s["hi_at"], "sum": s["mean"] * s["n"], "n": s["n"]}
        return r


# The walk store takes a name of at most 128 characters (`SAFE_NAME`), and
# the object is `<safe id>[.pN].json`: 112 leaves room (review).
SAFE_ID_LEN = 112
# A mission whose state cannot be read (the brain did not answer, or its
# status could not be read) stays open this long before it is closed.
UNKNOWN_CLOSE_S = 120.0
# 3.367.G: the open day and mission are posted this often (`open: true`).
# Their outbox files are `open-<name>`, never the closed copy's name, so the
# outbox thread can never send, set aside or delete a closed copy in their
# place (review of G: both reviewers).
OPEN_EVERY_S = 600.0
OPEN_PREFIX = "open-"


def safe_name(rid: str) -> str:
    """Same rule as `control/hw_rollup_routes.py` `safe_id`."""
    name = re.sub(r"[^A-Za-z0-9._-]", "_", rid).replace("..", "__")
    if not name[:1].isalnum():
        name = "x" + name
    return name[:SAFE_ID_LEN].rstrip(".") or "x"   # never ".." before ".json"


def file_name(kind: str, rid: str, part: int) -> str:
    return f"{kind}-{safe_name(rid)}" + (f".p{part}" if part > 1 else "") + ".json"


def write_atomic(path: str, data: dict) -> None:
    """Replace `path` whole: a reader sees the old file or the new, never a
    part (criterion 4)."""
    directory = os.path.dirname(path) or "."
    # json.dumps, not json.dump: dump streams through the pure-Python
    # encoder, and these files are written every second (3.366.B profile).
    # Encoded before the file is made, so a value it refuses leaks nothing.
    text = json.dumps(data, separators=(",", ":"), allow_nan=False)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _day(wall: float) -> str:
    return time.strftime("%Y%m%d", time.gmtime(wall))


class Rollups:
    """The open mission and day rollups, fed one row at a time. Closed
    rollups go to `<dir>/rollups/` and a copy to `<dir>/outbox/`. The open
    ones are saved every `save_every` rows, so a logger restart carries on,
    and every `open_every_s` a snapshot goes to `<dir>/outbox/open-<name>`
    (3.367.G)."""

    def __init__(self, directory: str, save_every: int = 10,
                 open_every_s: float = OPEN_EVERY_S):
        self.directory = os.path.expanduser(directory)
        self.rollup_dir = os.path.join(self.directory, "rollups")
        self.outbox_dir = os.path.join(self.directory, "outbox")
        os.makedirs(self.rollup_dir, exist_ok=True)
        os.makedirs(self.outbox_dir, exist_ok=True)
        self.open_path = os.path.join(self.rollup_dir, "open.json")
        self.latest_path = os.path.join(self.directory, "latest.json")
        self.save_every = save_every
        self.mission: Optional[Rollup] = None
        self.day: Optional[Rollup] = None
        self._since_save = 0
        self._unknown_since: Optional[float] = None
        self.open_every_s = open_every_s
        self._open_sent_at: Optional[float] = None
        self._load()

    def _load(self) -> None:
        try:
            with open(self.open_path, encoding="utf-8") as f:
                saved = json.load(f)
            if saved.get("mission"):
                self.mission = Rollup.from_dict(saved["mission"])
            if saved.get("day"):
                self.day = Rollup.from_dict(saved["day"])
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def add(self, row: dict) -> list:
        """Feed one sample row; returns the rollups it closed (as dicts)."""
        closed = []
        wall = _f(row.get("wall"))
        if wall is None or row.get("kind") != "sample":
            return closed
        metrics = metrics_of(row)
        day = _day(wall)
        if self.day is not None and self.day.id != day:
            closed.append(self._close(self.day))
            self.day = None
        if self.day is None:
            self.day = Rollup("day", day)
        self.day.add(row, metrics)

        # Review (both): only a mission the brain said ended, or another
        # mission, closes the open one. A row where the brain did not answer,
        # or its status could not be read, is unknown: it stays in the open
        # mission, which closes only after UNKNOWN_CLOSE_S of nothing else.
        brain = row.get("brain") if isinstance(row.get("brain"), dict) else {"error": "none"}
        mission = row.get("mission")
        unknown = "error" in brain or (isinstance(mission, dict) and "error" in mission)
        mission = mission if isinstance(mission, dict) and not unknown else {}
        mid = mission.get("mission_id") if isinstance(mission.get("mission_id"), str) else None
        if mission.get("running") is False:
            mid = None
        if unknown:
            if self._unknown_since is None:
                self._unknown_since = wall
            if self.mission is not None and wall - self._unknown_since > UNKNOWN_CLOSE_S:
                closed.append(self._close(self.mission))
                self.mission = None
            if self.mission is not None:
                self.mission.add(row, metrics)
        else:
            self._unknown_since = None
            if self.mission is not None and self.mission.id != mid:
                closed.append(self._close(self.mission))
                self.mission = None
            if mid is not None:
                if self.mission is None:
                    part = 1
                    while os.path.exists(os.path.join(self.rollup_dir, file_name("mission", mid, part))):
                        part += 1                 # a reopened id never replaces its first part
                    self.mission = Rollup("mission", mid, mission.get("job"), part)
                self.mission.add(row, metrics)

        # 3.367.G: after the closing above, so a rollup that just closed is
        # never posted again as open. The first snapshot waits a full period.
        if self._open_sent_at is None or wall < self._open_sent_at:
            self._open_sent_at = wall
        elif wall - self._open_sent_at >= self.open_every_s:
            self._open_sent_at = wall
            for r in (self.day, self.mission):
                if r is not None:
                    self._snapshot(r)

        self._since_save += 1
        if closed or self._since_save >= self.save_every:
            self.save()
        self.write_latest(row, metrics)
        return closed

    def _close(self, r: Rollup) -> dict:
        d = r.to_dict()
        name = file_name(r.kind, r.id, r.part)
        write_atomic(os.path.join(self.rollup_dir, name), d)
        write_atomic(os.path.join(self.outbox_dir, name), d)
        try:                                      # its snapshot is moot now; the server
            os.remove(os.path.join(self.outbox_dir, OPEN_PREFIX + name))   # drops one anyway
        except OSError:
            pass
        return d

    def _snapshot(self, r: Rollup) -> None:
        d = r.to_dict()
        d["open"] = True
        # The outbox only: rollups/ keeps closed copies, which number parts.
        write_atomic(os.path.join(self.outbox_dir, OPEN_PREFIX + file_name(r.kind, r.id, r.part)), d)

    def save(self) -> None:
        write_atomic(self.open_path, {
            "mission": self.mission.to_dict() if self.mission else None,
            "day": self.day.to_dict() if self.day else None})
        self._since_save = 0

    def write_latest(self, row: dict, metrics: dict) -> None:
        def marks(r: Optional[Rollup]):
            if r is None:
                return None
            d = r.to_dict()
            return {"id": d["id"], "part": d["part"], "job": d["job"], "start_wall": d["start_wall"],
                    "rows": d["rows"],
                    "metrics": {n: {"lo": s["lo"], "hi": s["hi"], "lo_at": s["lo_at"],
                                    "hi_at": s["hi_at"]} for n, s in d["metrics"].items()}}

        write_atomic(self.latest_path, {
            "schema": SCHEMA, "wall": row.get("wall"),
            "now": {n: v for n, (v, _) in metrics.items()},
            "units": {n: u for n, (_, u) in metrics.items()},
            "robot_error": _get(row, "robot", "error"),
            "brain_error": _get(row, "brain", "error"),
            "mission": marks(self.mission), "day": marks(self.day)})


class Rejected(Exception):
    """The backup refused the rollup itself (400, 413, 422): sending it
    again cannot help, so it is set aside, not retried."""


class Outbox:
    """Rollups waiting to be backed up: closed ones, and the open
    snapshots (`open-<name>`, rewritten in place each period). `send(name, body) -> None`
    raises on failure (`Rejected` sets the file aside as `.rejected`); a
    file is removed only after its send returns. Tried
    at most every `backoff` seconds, the wait doubling on failure up to
    `max_backoff`."""

    def __init__(self, directory: str, send: Optional[Callable[[str, dict], None]],
                 backoff: float = 30.0, max_backoff: float = 1800.0,
                 clock: Callable[[], float] = time.monotonic):
        self.dir = os.path.join(os.path.expanduser(directory), "outbox")
        os.makedirs(self.dir, exist_ok=True)
        self.send = send
        self.base, self.max = backoff, max_backoff
        self.wait = 0.0
        self.next_try = 0.0
        self.clock = clock
        self.last_error: Optional[str] = None

    def pending(self) -> list:
        return sorted(n for n in os.listdir(self.dir) if n.endswith(".json")
                      and not n.startswith("."))

    def tick(self) -> int:
        """Send what is waiting, if it is time. Returns how many went."""
        if self.send is None or self.clock() < self.next_try:
            return 0
        sent = 0
        rejected = False
        for name in self.pending():
            path = os.path.join(self.dir, name)
            try:
                with open(path, encoding="utf-8") as f:
                    seen = os.fstat(f.fileno())
                    body = json.load(f)
            except (OSError, ValueError):
                try:
                    os.replace(path, path + ".bad")       # never retried, kept to look at
                except OSError:
                    pass
                continue
            try:
                self.send(name, body)
            except Rejected as e:
                rejected = True
                self.last_error = f"rejected: {e}"[:200]
                try:
                    os.replace(path, path + ".rejected")  # kept to look at, never resent
                except OSError:
                    pass
                continue
            except Exception as e:                        # noqa: BLE001 -- kept, retried later
                self.last_error = f"{type(e).__name__}: {e}"[:200]
                self.wait = min(self.max, max(self.base, self.wait * 2))
                self.next_try = self.clock() + self.wait
                return sent
            try:                                          # review: never a newer copy than was sent
                now = os.stat(path)
                if (now.st_ino, now.st_mtime_ns) == (seen.st_ino, seen.st_mtime_ns):
                    os.remove(path)
            except OSError:
                pass
            sent += 1
        self.wait = 0.0
        if not rejected:                                  # a rejection stays said
            self.last_error = None
        return sent
