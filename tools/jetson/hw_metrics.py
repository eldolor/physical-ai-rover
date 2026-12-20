# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.366 (docs/plans/ros-alignment/3.366-hw-metrics.md): the board's
hardware metrics, one JSON row a second, for diagnosis after the fact.

    python3 -m tools.jetson.hw_metrics [--dir ~/hw-metrics] [--interval 1]
        [--cap-mb 2048] [--robot-url http://127.0.0.1:8000]
        [--brain-url http://127.0.0.1:8001/brain] [--secrets FILE]

Runs as its own unit, `picar-metrics` (tools/jetson/systemd/), beside
`picar-stack` and never inside it: it keeps writing while the stack is down
or restarting, and it shares no event loop with the robot server.

Each row: the time, boot id, uptime and load; every thermal zone (°C,
`null` when the zone cannot be read); the INA3221 rails; CPU busy and
frequency per core; GPU load; memory and swap; the fan; the throttle-alert
cooling devices; the robot server's whole `/health`; the brain's `/health`
summary; and, with `--secrets`, the running mission's id from
`/brain/mission/status`. A server that does not answer is its error string,
and the row is written all the same.

Files are `<dir>/hw-<UTC date>.jsonl`, a new one at UTC midnight and at each
start, every row flushed. A closed file is gzipped, and the directory is held
under `--cap-mb` by deleting the oldest closed files; the open file is never
deleted. Standard library only. Reads files and two open `/health` routes
(plus the status route with the secret); never moves or changes the robot.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import gzip
import http.client
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Callable, Optional

try:                                              # run as a module (the unit) or a file
    from tools.jetson.hw_rollup import Outbox, Rejected, Rollups
except ImportError:                               # pragma: no cover
    from hw_rollup import Outbox, Rejected, Rollups

OUTBOX_EVERY_S = 5.0
SEND_TIMEOUT_S = 10.0


ROVER_TOKEN_FILE = "~/.vision-picar-rover-token"


def rollup_sender(url: str, token: str, timeout: float = SEND_TIMEOUT_S) -> Callable:
    """3.366.E: POST a closed rollup to the walks API's /metrics/hw-rollups
    (control/hw_rollup_routes.py). Since 3.380.G with the rover's token
    (`x-rover-token`), never the walks secret, which no board holds. Raises on
    any failure; `Rejected` when the service refused the rollup itself (409:
    another rover stored that name). A 401 is kept for later: a board enrolled
    afresh sends its outbox then."""
    def send(name: str, body: dict) -> None:
        data = json.dumps(body, separators=(",", ":"), allow_nan=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST", headers={
            "content-type": "application/json", "x-rover-token": token})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                resp.read()
        except urllib.error.HTTPError as e:
            if e.code in (400, 409, 413, 422):
                raise Rejected(f"HTTP {e.code} for {name}") from None
            raise
    return send

SCHEMA = 1
# Per socket operation (urllib's timeout), up to three calls a row: a hung server
# can stretch a row past its second, and the loop then skips, never bursts.
HTTP_TIMEOUT_S = 0.25
BRAIN_KEYS = ("status", "mission_running", "seconds_since_last_tick")
NOW_EVERY_S = 30.0
NOW_TIMEOUT_S = 10.0
# 3.387: the metric families a live snapshot carries; the walks API drops
# any other (`control/hw_rollup_routes.py` NOW_FAMILIES, pinned equal by a test).
NOW_FAMILIES = ("temp.", "power.", "cpu.", "gpu.", "mem.", "fan.", "throttle.", "load.", "proc.")


def snapshot(row: dict) -> dict:
    """3.387: the newest row trimmed for the Lab's Now button: its time,
    uptime, boot id, running mission and the hardware metrics, named as the
    rollups name them (`hw_rollup.metrics_of`)."""
    try:
        from tools.jetson.hw_rollup import metrics_of
    except ImportError:                           # pragma: no cover -- run as a file
        from hw_rollup import metrics_of
    mission = row.get("mission") if isinstance(row.get("mission"), dict) else {}
    mid = mission.get("mission_id")
    return {"schema": 1, "wall": row.get("wall"), "uptime_s": row.get("uptime_s"),
            "boot_id": row.get("boot_id") if isinstance(row.get("boot_id"), str) else None,
            # The route takes 160 characters; a longer id would cost the whole snapshot.
            "mission_id": mid if isinstance(mid, str) and len(mid) <= 160 else None,
            "metrics": {k: [v, u] for k, (v, u) in sorted(metrics_of(row).items())
                        if k.startswith(NOW_FAMILIES)}}


def now_sender(url: str, token: str, timeout: float = NOW_TIMEOUT_S) -> Callable:
    """3.387: POST one snapshot to the walks API's /metrics/hw-now. Raises on
    any failure; the caller drops it."""
    def send(body: dict) -> None:
        data = json.dumps(body, separators=(",", ":"), allow_nan=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST", headers={
            "content-type": "application/json", "x-rover-token": token})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read()
    return send


class NowPoster:
    """3.387: the newest row, every `every` seconds, one try each. `offer`
    is the row writer's only call and never blocks; `tick` runs on its own
    thread, so a slow or hung post delays only the next snapshot. The first
    post goes a full period after the first row, the next a full period
    after each attempt, sent or not: a failed snapshot is dropped, never
    queued, because a stale one is of no use."""

    def __init__(self, send: Callable, every: float = NOW_EVERY_S,
                 clock: Callable[[], float] = time.monotonic, log: Optional[Callable] = None):
        self.send, self.every, self.clock = send, every, clock
        self.log = log or (lambda msg: print(msg, file=sys.stderr, flush=True))
        self._row: Optional[dict] = None
        self._due: Optional[float] = None
        self.sent = self.failed = 0
        self._in_a_row = 0                        # failures since the last post that went

    def offer(self, row: dict) -> None:
        self._row = row                           # one reference: atomic under the GIL
        if self._due is None:
            self._due = self.clock() + self.every

    def tick(self) -> bool:
        """Post if due; True when a post was attempted."""
        row, due = self._row, self._due
        if row is None or due is None or self.clock() < due:
            return False
        self._due = self.clock() + self.every
        try:
            self.send(snapshot(row))
            self.sent += 1
            self._in_a_row = 0
        except Exception as e:                    # noqa: BLE001 -- dropped; said now and then
            self.failed += 1
            self._in_a_row += 1
            # The first of each outage, then every 120th (an hour at 30 s):
            # counted in a row, so a second outage is said too (review of B).
            if self._in_a_row == 1 or self._in_a_row % 120 == 0:
                self.log(f"hw_metrics: snapshot not sent ({self._in_a_row} in a row): "
                         f"{type(e).__name__}: {e}"[:300])
        return True


def now_url_for(rollup_url: str) -> str:
    """The snapshot route beside the rollup route (`.../metrics/hw-rollups`),
    so the installed unit needs no new flag."""
    base = rollup_url.rstrip("/")
    if not base.endswith("/hw-rollups"):
        raise ValueError(f"not a /metrics/hw-rollups URL: {rollup_url}")
    return base[:-len("/hw-rollups")] + "/hw-now"


FILE_RE = re.compile(r"^hw-(\d{8})(?:-(\d+))?\.jsonl(\.gz)?$")


def _read(path: str, limit: int = 1 << 20) -> Optional[str]:
    """A small file's text, or None. `os.read`, not a text-mode `open`: on
    this board the cv* thermal zones fail their read with EAGAIN, which a
    text-mode read turns into a TypeError (found on the board, 2026-12-09)."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return None
    try:
        chunks = []
        size = 0
        while size < limit:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        return b"".join(chunks).decode("utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    finally:
        os.close(fd)


def _num(text: Optional[str]) -> Optional[float]:
    try:
        return float(text) if text is not None else None
    except ValueError:
        return None


# 3.366.C: which service a process belongs to, by its command line. The ROS
# container's processes are found by their cgroup instead (one container on
# the board); dockerd's own `docker.service` cgroup does not match.
SERVICES = (("robot", "robot.server:app"), ("brain", "control.brain_server:app"),
            ("proxy", "service.tunnel.proxy:app"), ("local_vlm", "service.local_vlm"),
            ("ngrok", "ngrok start"))
CONTAINER_RE = re.compile(r"docker[-/][0-9a-f]{12,}")
CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096


class Board:
    """The board's files, under `root` so the tests can fake them."""

    def __init__(self, root: str = "/", self_pid: Optional[int] = None):
        self.root = root
        self._prev_cpu: Optional[dict] = None
        self.self_pid = os.getpid() if self_pid is None else self_pid
        self._prev_proc: dict = {}             # pid -> (starttime, cpu ticks, mono)
        self.clock = time.monotonic
        # pid -> service or None. Reading every process's command line each
        # second cost the logger 5% of a core on the board (3.366.C); the
        # cache is dropped every CLASSIFY_EVERY_S, so a reused pid is found.
        self._svc: dict = {}
        self._svc_at = None
        # 3.366.B: the files each source reads, found by glob and their
        # names read once, then again every LAYOUT_EVERY_S. Re-reading every
        # zone's type and rail's label each second was half the logger's
        # sysfs reads on the board (2.1% of a core, over the 2% bar).
        self._layout: dict = {}
        self._layout_at: dict = {}

    CLASSIFY_EVERY_S = 60.0
    LAYOUT_EVERY_S = 60.0

    def _paths(self, key: str, find: Callable[[], tuple]) -> list:
        """`find() -> (paths, whole)`: kept for LAYOUT_EVERY_S only when
        `whole` (every name read, review), else found again next row."""
        now = self.clock()
        at = self._layout_at.get(key)
        if at is None or now - at >= self.LAYOUT_EVERY_S:
            paths, whole = find()
            self._layout[key] = paths
            self._layout_at[key] = now if whole else None
        return self._layout[key]

    def _refind(self, key: str) -> None:
        """A value that could not be read: the next row finds the files
        again (a driver rebound, its hwmon renumbered; review)."""
        self._layout_at[key] = None

    def p(self, *parts: str) -> str:
        return os.path.join(self.root, *parts)

    def boot_id(self) -> Optional[str]:
        return _read(self.p("proc/sys/kernel/random/boot_id"))

    def uptime_s(self) -> Optional[float]:
        text = _read(self.p("proc/uptime"))
        return _num(text.split()[0]) if text else None

    def load(self) -> Optional[list]:
        text = _read(self.p("proc/loadavg"))
        if not text:
            return None
        return [_num(x) for x in text.split()[:3]]

    def temps_c(self) -> dict:
        """Every thermal zone by type. A zone that cannot be read is None:
        this board's cv* zones answer EAGAIN."""
        def find():
            found, whole = [], True
            for z in sorted(glob.glob(self.p("sys/class/thermal/thermal_zone*"))):
                kind = _read(os.path.join(z, "type"))
                whole = whole and bool(kind)
                found.append((kind or os.path.basename(z), os.path.join(z, "temp")))
            return found, whole
        out = {}
        for kind, path in self._paths("temps", find):
            milli = _num(_read(path))
            out[kind] = round(milli / 1000.0, 2) if milli is not None else None
        return out

    def rails(self) -> dict:
        """The INA3221 channels that carry a label (VDD_IN and friends):
        volts in mV, current in mA, power in mW."""
        def find():
            found, whole = [], True
            for hw in sorted(glob.glob(self.p("sys/bus/i2c/drivers/ina3221/*/hwmon/hwmon*"))):
                for label_path in sorted(glob.glob(os.path.join(hw, "in*_label"))):
                    m = re.search(r"in(\d+)_label$", label_path)
                    if not m:
                        continue
                    label = _read(label_path)
                    whole = whole and label is not None
                    if label and not label.startswith("sum of"):
                        found.append((label, os.path.join(hw, f"in{m.group(1)}_input"),
                                      os.path.join(hw, f"curr{m.group(1)}_input")))
            return found, whole and bool(found)
        out = {}
        for label, in_path, curr_path in self._paths("rails", find):
            mv = _num(_read(in_path))
            ma = _num(_read(curr_path))
            if mv is None or ma is None:
                self._refind("rails")
            mw = round(mv * ma / 1000.0, 1) if mv is not None and ma is not None else None
            out[label] = {"mv": mv, "ma": ma, "mw": mw}
        return out

    def cpu(self) -> dict:
        """Busy % per core since the last call (None on the first), and each
        core's frequency in MHz."""
        text = _read(self.p("proc/stat")) or ""
        now = {}
        for line in text.splitlines():
            m = re.match(r"^cpu(\d+)\s+(.*)$", line)
            if not m:
                continue
            vals = [int(x) for x in m.group(2).split()]
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)       # idle + iowait
            now[int(m.group(1))] = (sum(vals), idle)
        busy = {}
        for core, (total, idle) in now.items():
            prev = (self._prev_cpu or {}).get(core)
            if prev is None or total <= prev[0]:
                busy[core] = None
            else:
                busy[core] = round(100.0 * (1 - (idle - prev[1]) / (total - prev[0])), 1)
        self._prev_cpu = now
        freq = {}
        for core in sorted(now):
            khz = _num(_read(self.p(f"sys/devices/system/cpu/cpu{core}/cpufreq/scaling_cur_freq")))
            freq[core] = round(khz / 1000.0) if khz is not None else None
        # Keyed by core number (review): an offline core must not shift the rest.
        return {"busy_pct": {str(c): busy[c] for c in sorted(busy)},
                "mhz": {str(c): freq[c] for c in sorted(freq)}}

    def gpu_load_pct(self) -> Optional[float]:
        """The GPU's load file counts in tenths of a percent."""
        def find():
            found = (glob.glob(self.p("sys/devices/platform/*/17000000.gpu/load"))
                     + glob.glob(self.p("sys/devices/platform/17000000.gpu/load")))
            return found, bool(found)
        for path in self._paths("gpu", find):
            v = _num(_read(path))
            if v is not None:
                return round(v / 10.0, 1)
        self._refind("gpu")
        return None

    def memory_mb(self) -> dict:
        info = {}
        for line in (_read(self.p("proc/meminfo")) or "").splitlines():
            m = re.match(r"^(\w+):\s+(\d+)\s*kB", line)
            if m:
                info[m.group(1)] = int(m.group(2))

        def mb(key):
            return round(info[key] / 1024) if key in info else None

        swap_used = (round((info["SwapTotal"] - info["SwapFree"]) / 1024)
                     if "SwapTotal" in info and "SwapFree" in info else None)
        return {"total": mb("MemTotal"), "available": mb("MemAvailable"),
                "swap_total": mb("SwapTotal"), "swap_used": swap_used}

    def fan(self) -> dict:
        def find():
            found, whole = [], True
            for hw in sorted(glob.glob(self.p("sys/class/hwmon/hwmon*"))):
                name = _read(os.path.join(hw, "name"))
                whole = whole and name is not None
                if name == "pwmfan":
                    found.append(("pwm", os.path.join(hw, "pwm1")))
                elif name == "pwm_tach":
                    found.append(("rpm", os.path.join(hw, "rpm")))
            return found, whole
        out = {"pwm": None, "rpm": None}
        for key, path in self._paths("fan", find):
            out[key] = _num(_read(path))
            if out[key] is None:
                self._refind("fan")
        return out

    def _service(self, pid: int) -> Optional[str]:
        if pid == self.self_pid:
            return "metrics"
        cmd = _read(self.p(f"proc/{pid}/cmdline"))
        if cmd:
            cmd = cmd.replace("\0", " ")
            for name, needle in SERVICES:
                if needle in cmd:
                    return name
        if CONTAINER_RE.search(_read(self.p(f"proc/{pid}/cgroup")) or ""):
            return "ros"
        return None

    def procs(self) -> dict:
        """CPU % (of one core, since the last call) and RSS (MB) summed per
        service. A service's CPU is None until one of its processes has two
        readings; a service with no process is left out."""
        now = self.clock()
        if self._svc_at is None or now - self._svc_at >= self.CLASSIFY_EVERY_S:
            self._svc, self._svc_at = {}, now
        out: dict = {}
        seen = {}
        live = set()
        for entry in os.listdir(self.p("proc")):
            if not entry.isdigit():
                continue
            pid = int(entry)
            live.add(pid)
            if pid not in self._svc:
                self._svc[pid] = self._service(pid)
            svc = self._svc[pid]
            if svc is None:
                continue
            stat = _read(self.p(f"proc/{pid}/stat"))
            statm = _read(self.p(f"proc/{pid}/statm"))
            if not stat or not statm:
                continue                          # gone between the listing and the read
            try:
                fields = stat[stat.rindex(")") + 2:].split()
                ticks = int(fields[11]) + int(fields[12])          # utime + stime
                start = int(fields[19])
                rss_mb = int(statm.split()[1]) * PAGE / 1048576.0
            except (ValueError, IndexError):
                continue
            seen[pid] = (start, ticks, now)
            agg = out.setdefault(svc, {"cpu_pct": None, "rss_mb": 0.0, "pids": 0})
            agg["rss_mb"] += rss_mb
            agg["pids"] += 1
            prev = self._prev_proc.get(pid)
            if prev is not None and prev[0] == start and now > prev[2]:
                pct = 100.0 * (ticks - prev[1]) / CLK_TCK / (now - prev[2])
                agg["cpu_pct"] = (agg["cpu_pct"] or 0.0) + max(0.0, pct)
        self._prev_proc = seen
        for pid in [p for p in self._svc if p not in live]:
            del self._svc[pid]
        for agg in out.values():
            agg["rss_mb"] = round(agg["rss_mb"], 1)
            if agg["cpu_pct"] is not None:
                agg["cpu_pct"] = round(agg["cpu_pct"], 1)
        return out

    def throttle(self) -> dict:
        """Each throttle or alert cooling device's state, and the fan's."""
        def find():
            found, whole = [], True
            for dev in sorted(glob.glob(self.p("sys/class/thermal/cooling_device*"))):
                kind = _read(os.path.join(dev, "type"))
                whole = whole and bool(kind)
                if kind and ("throttle" in kind or "alert" in kind or kind == "pwm-fan"):
                    found.append((kind, os.path.join(dev, "cur_state")))
            return found, whole
        out = {}
        for kind, path in self._paths("throttle", find):
            out[kind] = _num(_read(path))
        return out


def _finite(text: str):
    """JSON's NaN and Infinity, which `json.loads` accepts, read as None:
    the brain's /health is not sanitised, and a row must stay writable."""
    return None


def http_json(url: str, headers: Optional[dict] = None,
              timeout: float = HTTP_TIMEOUT_S) -> tuple[Optional[dict], Optional[str]]:
    """(the answer, None) or (None, the error as a short string). Never
    raises: a cut-off reply, a bad status line or an answer that is not a
    JSON object is an error string (review)."""
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            answer = json.loads(resp.read().decode("utf-8"), parse_constant=_finite)
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}"
    except Exception as e:                        # noqa: BLE001 -- recorded, not raised
        reason = getattr(e, "reason", e)
        return None, f"{type(reason).__name__}: {reason}"[:200]
    if not isinstance(answer, dict):
        return None, f"not a JSON object: {type(answer).__name__}"
    return answer, None


def read_secret(path: Optional[str], key: str = "LOCAL_SECRET") -> Optional[str]:
    """`key` (LOCAL_SECRET by default) from a file `run.sh` sources
    (KEY=value lines, quotes and `export` allowed). None when the file or
    the key is missing, or the file is readable by anyone but its owner."""
    if not path:
        return None
    path = os.path.expanduser(path)
    try:
        if os.stat(path).st_mode & 0o077:
            # run.sh refuses a secrets file others can read (Y19 item 5); so does this.
            print(f"hw_metrics: {path} is readable by others: {key} not read",
                  file=sys.stderr, flush=True)
            return None
    except OSError:
        return None
    text = _read(path)
    if not text:
        return None
    found = None
    for line in text.splitlines():                # the last one wins, as in bash
        m = re.match(r"^\s*(?:export\s+)?" + re.escape(key) + r"=(.*)$", line)
        if m:
            value = m.group(1).strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            found = value or None
    return found


def mission_fields(status: dict) -> dict:
    budget = status.get("budget") if isinstance(status.get("budget"), dict) else {}
    return {"mission_id": status.get("mission_id"), "job": status.get("job"),
            "running": status.get("running"), "outcome": status.get("outcome"),
            "elapsed_s": budget.get("elapsed_s"), "cloud_calls": budget.get("cloud_calls")}


class Sampler:
    def __init__(self, board: Board, robot_url: str, brain_url: str,
                 secret: Optional[str] = None, fetch: Callable = http_json):
        self.board = board
        self.robot_url = robot_url.rstrip("/")
        self.brain_url = brain_url.rstrip("/")
        self.secret = secret
        self.fetch = fetch

    def row(self) -> dict:
        b = self.board
        row = {"kind": "sample", "schema": SCHEMA,
               "wall": round(time.time(), 3), "mono": round(time.monotonic(), 3)}
        # Each source on its own: one that fails is its error, never a lost row.
        for key, read in (("boot_id", b.boot_id), ("uptime_s", b.uptime_s), ("load", b.load),
                          ("temp_c", b.temps_c), ("rails", b.rails), ("cpu", b.cpu),
                          ("gpu_load_pct", b.gpu_load_pct), ("mem_mb", b.memory_mb),
                          ("fan", b.fan), ("throttle", b.throttle), ("procs", b.procs)):
            try:
                row[key] = read()
            except Exception as e:                # noqa: BLE001 -- recorded, not raised
                row[key] = {"error": f"{type(e).__name__}: {e}"[:200]}
        robot, err = self.fetch(self.robot_url + "/health")
        row["robot"] = robot if robot is not None else {"error": err}
        brain, err = self.fetch(self.brain_url + "/health")
        if brain is None:
            row["brain"] = {"error": err}
        else:
            identity = brain.get("identity")
            row["brain"] = {k: brain.get(k) for k in BRAIN_KEYS}
            row["brain"]["git_revision"] = (identity.get("git_revision")
                                            if isinstance(identity, dict) else None)
            if brain.get("mission_running"):
                if not self.secret:               # said, so it never reads as "no mission"
                    row["mission"] = {"error": "no secret: mission id not read"}
                else:
                    status, err = self.fetch(self.brain_url + "/mission/status",
                                             {"x-app-secret": self.secret})
                    row["mission"] = (mission_fields(status) if status is not None
                                      else {"error": err})
        return row


class Writer:
    """Daily JSONL files under `directory`, gzipped once closed, the whole
    directory held under `cap_bytes` (oldest closed files first)."""

    def __init__(self, directory: str, cap_bytes: int,
                 utcnow: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.timezone.utc)):
        self.directory = os.path.expanduser(directory)
        self.cap_bytes = int(cap_bytes)
        self.utcnow = utcnow
        os.makedirs(self.directory, exist_ok=True)
        self._f = None
        self._day = None
        self._rows = 0
        self._torn = False
        self._gz: Optional[threading.Thread] = None
        self._gz_lock = threading.Lock()
        self._gz_again = False
        self.path: Optional[str] = None
        for name in os.listdir(self.directory):   # a gzip a kill cut short (review)
            if name.endswith(".gz.tmp"):
                try:
                    os.remove(os.path.join(self.directory, name))
                except OSError:
                    pass

    PRUNE_EVERY = 600            # rows: the cap is checked as the open file grows too

    def _open(self, day: str) -> None:
        self.close()
        # A new file at every start, numbered past the day's highest (review:
        # never the lowest free number, which would sort a new file as old).
        taken = [int(m.group(2) or 1) for m in map(FILE_RE.match, self._files())
                 if m and m.group(1) == day]
        n = max(taken, default=0) + 1
        name = f"hw-{day}.jsonl" if n == 1 else f"hw-{day}-{n}.jsonl"
        path = os.path.join(self.directory, name)
        self.path = path                          # review: before it exists, so the gzip thread never takes it
        self._f = open(path, "a", encoding="utf-8")
        self._day = day
        self._rows = 0
        self._housekeep()

    def write(self, row: dict) -> None:
        day = self.utcnow().strftime("%Y%m%d")
        if self._f is None or day != self._day:
            self._open(day)
        line = json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n"
        if self._torn:
            line = "\n" + line                    # end the line a failed write cut short
        self._torn = True
        self._f.write(line)
        self._f.flush()
        self._torn = False
        self._rows += 1
        if self._rows % self.PRUNE_EVERY == 0:
            self._housekeep()

    def close(self) -> None:
        if self._f is not None:
            try:
                self._f.close()
            except OSError:
                pass
            self._f = None

    def _housekeep(self) -> None:
        """Prune now, then gzip the closed files on a thread (review: a big
        day's gzip inside the loop left a gap at every midnight), pruning
        again once it is done. Failures are said, never raised."""
        with self._gz_lock:
            if self._gz is not None and self._gz.is_alive():
                self._gz_again = True             # review: it goes round once more, then prunes
                return
        self._safe(self._prune)

        def job():
            while True:
                self._safe(self._compress_closed)
                self._safe(self._prune)
                with self._gz_lock:
                    if not self._gz_again:
                        self._gz = None
                        return
                    self._gz_again = False
        with self._gz_lock:
            self._gz = threading.Thread(target=job, name="hw-metrics-gzip", daemon=True)
            self._gz.start()

    def wait(self, timeout: Optional[float] = None) -> None:
        gz = self._gz
        if gz is not None:
            gz.join(timeout)

    @staticmethod
    def _safe(fn) -> None:
        try:
            fn()
        except Exception as e:                    # noqa: BLE001 -- housekeeping must not stop rows
            print(f"hw_metrics: {fn.__name__} failed: {e}", file=sys.stderr, flush=True)

    def _files(self) -> list:
        return sorted(n for n in os.listdir(self.directory) if FILE_RE.match(n))

    def _compress_closed(self) -> None:
        for name in self._files():
            path = os.path.join(self.directory, name)
            if name.endswith(".gz") or path == self.path or not os.path.exists(path):
                continue
            tmp = path + ".gz.tmp"
            with open(path, "rb") as src, gzip.open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst)
            os.replace(tmp, path + ".gz")
            os.remove(path)

    def _prune(self) -> None:
        def key(name):
            m = FILE_RE.match(name)
            return (m.group(1), int(m.group(2) or 1))

        sizes = {}
        names = set(self._files())
        for n in names:
            if n + ".gz" in names:                # a gzip mid-way: the day once, not twice
                continue
            try:
                sizes[n] = os.path.getsize(os.path.join(self.directory, n))
            except OSError:                       # the gzip thread moved it meanwhile
                pass
        closed = sorted((n for n in sizes if os.path.join(self.directory, n) != self.path),
                        key=key)
        total = sum(sizes.values())
        while total > self.cap_bytes and closed:
            oldest = closed.pop(0)
            try:
                os.remove(os.path.join(self.directory, oldest))
            except OSError:
                continue
            total -= sizes[oldest]


def start_row(board: Board, checkout: str) -> dict:
    def run(cmd):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None

    mode = run(["nvpmodel", "-q"])
    return {"kind": "start", "schema": SCHEMA, "wall": round(time.time(), 3),
            "mono": round(time.monotonic(), 3), "boot_id": board.boot_id(),
            "power_mode": mode.splitlines()[0] if mode else None,
            "revision": run(["git", "-C", checkout, "rev-parse", "--short=10", "HEAD"]) or None,
            "rails": sorted(board.rails()), "pid": os.getpid()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="3.366: the board's hardware metrics, a row a second")
    ap.add_argument("--dir", default="~/hw-metrics")
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--cap-mb", type=float, default=2048)
    ap.add_argument("--robot-url", default="http://127.0.0.1:8000")
    ap.add_argument("--brain-url", default="http://127.0.0.1:8001/brain")
    ap.add_argument("--secrets", default=None,
                    help="a file holding LOCAL_SECRET, for the running mission's id")
    ap.add_argument("--root", default="/", help=argparse.SUPPRESS)
    ap.add_argument("--no-rollups", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--rollup-url", default=None,
                    help="the walks API's /metrics/hw-rollups, where closed rollups are backed up")
    ap.add_argument("--rover-token", default=ROVER_TOKEN_FILE,
                    help="a file holding ROVER_TOKEN (mode 600) for --rollup-url (3.380.G)")
    # Before 3.380.G the rollups went with WALKS_SECRET from this file. Kept
    # so an older unit still starts; never read (3.380.H drops it from the unit).
    ap.add_argument("--rollup-secrets", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--count", type=int, default=0, help=argparse.SUPPRESS)
    # 3.387: the live snapshot beside the rollups, to /metrics/hw-now.
    ap.add_argument("--now-every", type=float, default=NOW_EVERY_S,
                    help="seconds between live snapshots (3.387); 0 turns them off")
    a = ap.parse_args(argv)
    if not a.interval > 0 or not a.cap_mb > 0:
        ap.error("--interval and --cap-mb must be positive")
    if not a.now_every >= 0:                      # NaN too
        ap.error("--now-every must be 0 or more")

    board = Board(a.root)
    sampler = Sampler(board, a.robot_url, a.brain_url, read_secret(a.secrets))
    writer = Writer(a.dir, int(a.cap_mb * 1024 * 1024))
    stop = {"now": False}

    def _stop(*_):
        stop["now"] = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    checkout = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    def write(make_row) -> None:
        try:
            writer.write(make_row())
        except Exception as e:                    # noqa: BLE001 -- a full disk, a bad value: say so, keep going
            print(f"hw_metrics: row lost: {type(e).__name__}: {e}", file=sys.stderr, flush=True)

    rollups = None
    if not a.no_rollups:
        try:
            rollups = Rollups(a.dir)
        except Exception as e:                    # noqa: BLE001 -- rows matter more than marks
            print(f"hw_metrics: rollups off: {e}", file=sys.stderr, flush=True)
    send = None
    poster = None
    if a.rollup_url:
        token = read_secret(a.rover_token, "ROVER_TOKEN")
        if token:
            send = rollup_sender(a.rollup_url, token)
            if a.now_every > 0:
                try:
                    poster = NowPoster(now_sender(now_url_for(a.rollup_url), token), a.now_every)
                except ValueError as e:           # an odd URL: rollups still go
                    print(f"hw_metrics: no live snapshot: {e}", file=sys.stderr, flush=True)
        else:
            print(f"hw_metrics: no ROVER_TOKEN in {a.rover_token}: rollups stay in the outbox"
                  " (tools/fleet/fleet.py enrol)", file=sys.stderr, flush=True)
    try:
        outbox = Outbox(a.dir, send=send)
    except Exception as e:                        # noqa: BLE001 -- rows matter more than the backup
        print(f"hw_metrics: no outbox: {e}", file=sys.stderr, flush=True)
        send = None

    def sample() -> dict:
        row = sampler.row()
        if poster is not None:
            poster.offer(row)
        if rollups is not None:
            try:
                rollups.add(row)
            except Exception as e:                # noqa: BLE001
                print(f"hw_metrics: rollup failed: {type(e).__name__}: {e}",
                      file=sys.stderr, flush=True)
        return row

    def ship() -> None:
        """The outbox on its own thread: a slow network never delays a row."""
        while not stop["now"]:
            try:
                outbox.tick()
            except Exception as e:                # noqa: BLE001
                print(f"hw_metrics: outbox failed: {e}", file=sys.stderr, flush=True)
            for _ in range(int(OUTBOX_EVERY_S * 10)):
                if stop["now"]:
                    return
                time.sleep(0.1)

    shipper = None
    if send is not None:
        shipper = threading.Thread(target=ship, name="hw-metrics-outbox", daemon=True)
        shipper.start()

    def post_now() -> None:
        """3.387: its own thread, apart from the outbox: a hung snapshot post
        never holds up a rollup, and a slow rollup never a snapshot."""
        while not stop["now"]:
            try:
                poster.tick()
            except Exception as e:                # noqa: BLE001 -- tick catches the send's own
                print(f"hw_metrics: snapshot tick failed: {e}", file=sys.stderr, flush=True)
            for _ in range(10):
                if stop["now"]:
                    return
                time.sleep(0.1)

    if poster is not None:
        threading.Thread(target=post_now, name="hw-metrics-now", daemon=True).start()

    write(lambda: start_row(board, checkout))
    for baseline in (board.cpu, board.procs):     # the first deltas' baselines
        try:
            baseline()
        except Exception:                         # noqa: BLE001
            pass
    n = 0
    next_t = time.monotonic()
    try:
        while not stop["now"]:
            next_t += a.interval
            delay = next_t - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                next_t = time.monotonic()          # behind: skip, never burst
            if stop["now"]:
                break
            write(sample)
            n += 1
            if a.count and n >= a.count:
                break
    finally:
        stop["now"] = True                        # the snapshot thread too (review of 3.387.B)
        writer.close()
        writer.wait(3)
        if rollups is not None:
            try:
                rollups.save()                    # carried on at the next start
            except Exception:                     # noqa: BLE001
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
