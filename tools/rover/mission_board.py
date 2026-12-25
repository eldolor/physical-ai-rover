# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tools/rover/mission_board.py

3.373.C: the half of the mission collector that runs where the records are.
`mission_collect.py` sends this file over ssh (`python3 -c`, one JSON
argument) or runs it here for the simulator's records, so it is standard
library only and imports nothing of ours: the board needs no new build.

    list    every record with its state, files and bytes, as JSON
    pull    one record as a tar on stdout: `record/...` (its files),
            `extra/...` (the process log's lines, the motor frame log's rows
            and the what-i-saw report) and, last, `manifest.json` with the
            bytes and SHA-256 of each. No manifest: the stream was cut.
    hashes  one record's files hashed, for the retention's check
    delete  one record, only while its files hash to the digest given

Only `delete` changes anything. A record that a brain may still be writing is
never pulled or deleted (`state_of`).
"""

import datetime
import glob
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zlib

QUIET_S = 120.0         # no brain writes a live record's files this rarely (a map every 30 s)
SETTLE_S = 60.0         # after a finished record's last write: the report and debrief land late
CLOCK_SLACK_S = 2.0
LATE_LOG_S = 900.0      # a mission's lines may follow its end this long (a late confirmation)
TAIL_BYTES = 1024 * 1024
REFUSED = 3
SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")     # control/walk_store.py SAFE_NAME
RESERVED = ("collected.json", "logs", "what-i-saw")             # the collector's own names
# The Lab's results (3.373.E's judges among them): written where the record is
# looked at, some of them paid for. Never sent over the store's own.
LAB = re.compile(r"^(eval|judge-.+|replay-.+)\.json$")
TEXT_LINE = re.compile(r"^(\d+\.\d+) [A-Z]+ \S+ mission=(\S+) ")
# What follows a tagged line and belongs to it: a traceback's lines.
MORE = re.compile(r"^(\s+\S|Traceback |During handling|The above exception|[\w.]+(Error|Exception|Interrupt|Exit)\b)")
STACK_LOG = "~/.vision-picar-tunnel.log"
LOG_ARCHIVE = "~/log-archive"


class Refused(Exception):
    """The record is not one to take now; the message says why."""


# ---------- where things are ----------

def stack_settings(unit="picar-stack"):
    """The board's stack as systemd starts it, drop-ins included: only the
    working directory and the three paths named here are read."""
    out = {}
    try:
        got = subprocess.run(["systemctl", "show", unit, "-p", "WorkingDirectory", "-p", "Environment"],
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        got = ""
    for line in got.splitlines():
        key, _, value = line.partition("=")
        if key == "WorkingDirectory" and value.startswith("/"):
            out["cwd"] = value
        elif key == "Environment":
            for name in ("MISSION_RECORD_DIR", "WHAT_I_SAW_DIR", "ROBOT_FRAME_LOG"):
                m = re.search(r'(?:^|[\s"])%s=([^\s"]+)' % name, value)
                if m:
                    out[name] = m.group(1)
    return out


def held_by(token, directory="~"):
    """Whether the board's lock is held under `token` now, by its owner line
    (tools/jetson/board_lock.py's `until` is on this clock)."""
    d = os.path.expanduser(os.environ.get("PICAR_BOARD_LOCK_DIR") or directory)
    try:
        with open(os.path.join(d, ".picar-board.owner")) as f:
            m = re.search(r"until (\S+), token (\S+)$", f.read().strip())
        return bool(m and token and m.group(2) == token
                    and datetime.datetime.fromisoformat(m.group(1)).timestamp() > time.time())
    except (OSError, ValueError):
        return False


def places(ask):
    """root, saw, frame_log, logs: as asked for, else as the stack has them,
    else as `config/robot.yaml` ships them."""
    stack = stack_settings() if ask.get("stack") else {}
    cwd = stack.get("cwd") or os.path.expanduser("~/vision-picar-service")
    root = ask.get("root") or stack.get("MISSION_RECORD_DIR") or "recordings/missions"
    root = os.path.abspath(os.path.join(cwd, os.path.expanduser(root)))
    saw = ask.get("saw") or stack.get("WHAT_I_SAW_DIR")
    saw = (os.path.abspath(os.path.join(cwd, os.path.expanduser(saw))) if saw
           else os.path.join(os.path.dirname(root), "what-i-saw"))
    flog = ask.get("frame_log") or stack.get("ROBOT_FRAME_LOG")
    logs = ask.get("logs")
    if logs is None:
        logs = [STACK_LOG] if ask.get("stack") else []
    return {"root": root, "saw": saw,
            "frame_log": os.path.join(cwd, os.path.expanduser(flog)) if flog else None,
            "logs": [os.path.expanduser(p) for p in logs],
            "archive": os.path.expanduser(ask.get("archive") or LOG_ARCHIVE)}


# ---------- reading a record ----------

def files_of(d, reserved=()):
    """({relative path: (size, mtime_ns)}, [names left out]). Left out: links,
    special files and names the bucket's layout would refuse; of a record
    (`reserved` given) the collector's own names and the Lab's results."""
    def not_ours(rel, name):
        return bool(reserved) and not rel and (name in reserved or LAB.match(name))
    out, skipped = {}, []

    def fail(e):
        raise e
    for base, dirs, names in os.walk(d, onerror=fail):
        rel = os.path.relpath(base, d)
        rel = "" if rel == "." else rel + "/"
        for name in sorted(dirs):
            if (not SEGMENT.match(name) or os.path.islink(os.path.join(base, name))
                    or not_ours(rel, name)):
                skipped.append(rel + name)
                dirs.remove(name)
        for name in sorted(names):
            p = os.path.join(base, name)
            st = os.lstat(p)
            if (not SEGMENT.match(name) or (st.st_mode & 0o170000) != 0o100000
                    or not_ours(rel, name)):
                skipped.append(rel + name)
            else:
                out[rel + name] = (st.st_size, st.st_mtime_ns)
    return out, sorted(skipped)


def read_meta(d):
    try:
        with open(os.path.join(d, "meta.json")) as f:
            meta = json.load(f)
        return meta if isinstance(meta, dict) else None
    except (OSError, ValueError):       # absent, or a kill cut its rewrite
        return None


def tail_rows(path):
    """The last rows of a jsonl file; a line a kill cut is left out."""
    try:
        with open(path, "rb") as f:
            size = f.seek(0, 2)
            f.seek(max(0, size - TAIL_BYTES))
            lines = f.read().split(b"\n")
    except OSError:
        return []
    if size > TAIL_BYTES:
        lines = lines[1:]
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def first_row(path):
    """trace.jsonl's `start` row, for a record whose meta.json a kill cut."""
    try:
        with open(path, "rb") as f:
            row = json.loads(f.readline(TAIL_BYTES))
    except (OSError, ValueError):
        return {}
    return row if isinstance(row, dict) and row.get("kind") == "start" else {}


def number(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def brains(root, proc="/proc", now=None):
    """The start times (wall) of the live brain processes that may write under
    `root`. One whose record directory cannot be told counts."""
    now = time.time() if now is None else now
    found = []
    try:
        with open(os.path.join(proc, "uptime")) as f:
            uptime = float(f.read().split()[0])
        pids = [p for p in os.listdir(proc) if p.isdigit()]
    except (OSError, ValueError):
        return [0.0]                    # unknown: as if one had always run
    for pid in pids:
        try:
            with open(os.path.join(proc, pid, "cmdline"), "rb") as f:
                argv = f.read().split(b"\0")
            if not any(a.startswith(b"control.brain_server") or a.endswith(b"control/brain_server.py")
                       for a in argv):
                continue
            with open(os.path.join(proc, pid, "stat")) as f:
                ticks = float(f.read().rsplit(")", 1)[1].split()[19])
        except (OSError, ValueError, IndexError):
            continue                    # it ended while we looked
        where = brain_root(proc, pid)
        if where is None or os.path.realpath(where) == os.path.realpath(root):
            found.append(now - (uptime - ticks / os.sysconf("SC_CLK_TCK")))
    return found


def brain_root(proc, pid):
    try:
        cwd = os.readlink(os.path.join(proc, pid, "cwd"))
        with open(os.path.join(proc, pid, "environ"), "rb") as f:
            env = f.read().split(b"\0")
    except OSError:
        return None
    for item in env:
        if item.startswith(b"MISSION_RECORD_DIR=") and len(item) > 19:
            return os.path.join(cwd, os.fsdecode(item[19:]))
    try:
        with open(os.path.join(cwd, "config", "robot.yaml")) as f:
            m = re.search(r"^\s+mission_record_dir:\s*[\"']?([^\"'#\s]+)", f.read(), re.M)
    except OSError:
        return None
    return os.path.join(cwd, m.group(1) if m else "recordings/missions")


def state_of(d, files, live, now=None):
    """What a record is, and whether it may be taken.

    `finished`: its meta.json is closed. `start_failed`: the brain closed it
    without a mission. `cut`: not closed, no live brain is old enough to have
    opened it, and no file changed for QUIET_S. `running`: not closed, and one
    of those two does not hold. `settling`: closed under SETTLE_S ago.
    `unfinished` is A's rule, no `end` row, whatever the state."""
    now = time.time() if now is None else now
    meta = read_meta(d)
    rows = tail_rows(os.path.join(d, "trace.jsonl"))
    end = next((r for r in reversed(rows) if r.get("kind") == "end"), None)
    m = meta
    if m is None:
        m = first_row(os.path.join(d, "trace.jsonl"))
        m = {**m, "kind": m.get("job"), "started_at": m.get("t")}
    started = number(m.get("started_at"))
    age = now - max((mt for _, mt in files.values()), default=0) / 1e9
    closed = m.get("unfinished") is False
    out = {"unfinished": not (closed and end is not None), "why": None,
           "mission_id": m.get("mission_id"), "report_id": m.get("report_id"),
           "kind": m.get("kind"), "body": m.get("body"), "outcome": m.get("outcome"),
           "started_at": started,
           "ended_at": number((end or {}).get("t"))}
    if out["ended_at"] is None and files:
        # Cut: up to the last thing any writer filed. The robot server's scans
        # go on after a brain that hung, and so do the motor's frames.
        out["ended_at"] = max(mt for _, mt in files.values()) / 1e9
    if not files:
        out.update(state="empty", why="it holds no file")
        return out
    if closed:
        failed = m.get("start_failed") is not None
        if failed:
            out["why"] = "the start failed"
        elif end is None:
            out["why"] = "closed with no end row"
        out["state"] = "settling" if age < SETTLE_S else "start_failed" if failed else "finished"
        return out
    out["why"] = ("no end row" if end is None else "meta.json was never closed")
    owners = [s for s in live if started is None or s <= started + CLOCK_SLACK_S]
    if owners:
        out.update(state="running", why=out["why"] + "; a brain that may own it runs")
    elif age < QUIET_S:
        out.update(state="running", why=out["why"] + "; written %.0f s ago" % max(0.0, age))
    else:
        out["state"] = "cut"
    return out


TAKEN = ("finished", "start_failed", "cut")


def look(place, name, live):
    d = os.path.join(place["root"], name)
    if not SEGMENT.match(name) or os.path.islink(d) or not os.path.isdir(d):
        raise Refused("no such record")
    files, skipped = files_of(d, RESERVED)
    return d, files, skipped, state_of(d, files, live)


def cmd_list(place, ask):
    root, rows = place["root"], []
    live = brains(root)
    for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        if not SEGMENT.match(name):
            continue                    # `_none`, and a delete's leftovers
        try:
            _, files, skipped, state = look(place, name, live)
        except Refused:
            continue                    # a link, or no directory
        except OSError as e:
            rows.append({"name": name, "state": "unreadable", "why": "%s on %s" % (
                e.strerror, os.path.basename(e.filename or name)), "unfinished": True, "files": 0,
                "bytes": 0, "skipped": [], "body": None, "newest_mtime_ns": 0, "ended_at": None,
                "parts": None})
            continue
        rows.append({"name": name, **state, "files": len(files), "skipped": skipped,
                     "parts": parts_of(place, name, state),
                     "bytes": sum(s for s, _ in files.values()),
                     "newest_mtime_ns": max((mt for _, mt in files.values()), default=0)})
    json.dump({"root_found": os.path.isdir(root), "records": rows}, sys.stdout)


# ---------- the parts filed beside the record ----------

def report_dir(place, name, state):
    """The mission's what-i-saw directory. Its name is the brain's `_slug` of
    the mission id (control/inventory_store.py), rebuilt when a kill cut the
    meta.json that says it."""
    mid = str(state["mission_id"] or name).lower()
    # The brain slugs the id as typed ("red backpack"); the record holds it
    # cleaned ("red_backpack"), so both spellings are tried.
    slugs = [re.sub(r"[^a-z0-9._-]+", "-", m).strip("-")[:60] for m in (re.sub(r"_+", "-", mid), mid)]
    for r in (state["report_id"], *slugs, name):
        if r and SEGMENT.match(r) and os.path.isdir(os.path.join(place["saw"], r)):
            return os.path.join(place["saw"], r)
    return None


def parts_of(place, name, state):
    """What stands beside the record now: a report that landed late, or a log
    an earlier run was not told of, makes this differ from what was filed."""
    report = report_dir(place, name, state)
    try:
        seen = files_of(report)[0] if report else {}
    except OSError:
        seen = {}
    return {"report": sorted([rel, size, mt] for rel, (size, mt) in seen.items()),
            "logs": sorted(os.path.basename(p) for p in place["logs"] if os.path.isfile(p)),
            "frame_log": bool(place["frame_log"])}


def log_files(place, since):
    """The rotated segments that can hold lines after `since`, oldest first,
    then the live file. logrotate keeps a segment's mtime: its last line's."""
    out = []
    for live in place["logs"]:
        old = []
        for p in glob.glob(os.path.join(glob.escape(place["archive"]),
                                        glob.escape(os.path.basename(live)) + "-*")):
            mt = os.path.getmtime(p)
            if since is None or mt >= since - 60:
                old.append((mt, p))
        out += [p for _, p in sorted(old)] + ([live] if os.path.isfile(live) else [])
    return out


def log_lines(paths, mission_id, until=None, broken=None):
    """Both servers' lines tagged with this mission, with each one's traceback.
    A segment a power cut left half compressed gives what it holds, and its
    name goes into `broken`. One that cannot be opened fails the pull: the
    next run may read it."""
    for path in paths:
        try:
            yield from segment_lines(path, mission_id, until)
        except (gzip.BadGzipFile, EOFError, zlib.error):
            if broken is not None:
                broken.append(os.path.basename(path))


def segment_lines(path, mission_id, until):
    mine, first = False, True
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            m = TEXT_LINE.match(line)
            t, mid = (float(m.group(1)), m.group(2)) if m else (None, None)
            if m is None and line.startswith("{"):
                try:
                    row = json.loads(line)
                    t, mid = number(row.get("t")), row.get("mission_id")
                except (ValueError, AttributeError):
                    pass
            if t is not None:
                if first and until is not None and t > until + LATE_LOG_S:
                    break           # a segment that starts after the mission
                first = False
            if mid is not None:
                mine = mid == mission_id
            elif not (mine and MORE.match(line)):
                continue
            if mine:
                yield line if line.endswith("\n") else line + "\n"


def motor_lines(directory, start, end):
    """The motor frame log's rows whose wall time is inside the mission."""
    paths = []
    for p in glob.glob(os.path.join(glob.escape(directory), "frames-*.jsonl")):
        if os.path.getmtime(p) >= start:
            paths.append((os.path.getmtime(p), p))
    for _, path in sorted(paths):
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    wall = number(json.loads(line).get("wall"))
                except (ValueError, AttributeError):
                    continue            # a kill cut it
                if wall is not None and start <= wall <= end:
                    yield line if line.endswith("\n") else line + "\n"


class Hashed:
    """A file read once for the tar, hashed on the way, never more or less
    than `size`: tar has already written the size down."""

    def __init__(self, f, size):
        self.f, self.left, self.short = f, size, False
        self.sha = hashlib.sha256()

    def read(self, n=-1):
        n = self.left if n is None or n < 0 else min(n, self.left)
        data = self.f.read(n) if n else b""
        if len(data) < n:
            self.short = True
            data += b"\0" * (n - len(data))
        self.left -= n
        self.sha.update(data)
        return data


def add(tar, arcname, f, size):
    info = tarfile.TarInfo(arcname)
    info.size = size
    h = Hashed(f, size)
    tar.addfile(info, h)
    return [size, h.sha.hexdigest()], h.short


def add_lines(tar, arcname, lines):
    """A generated file, or None when it would be empty."""
    with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as tmp:
        for line in lines:
            tmp.write(line.encode("utf-8", "replace"))
        size = tmp.tell()
        tmp.seek(0)
        return add(tar, arcname, tmp, size)[0] if size else None


def cmd_pull(place, ask, out=None):
    at = time.time()                    # before anything is read: later parts are later
    name = ask["name"]
    live = brains(place["root"])
    d, files, skipped, state = look(place, name, live)
    parts = parts_of(place, name, state)
    if state["state"] not in TAKEN:
        raise Refused("%s (%s)" % (state["state"], state["why"] or "closed under a minute ago"))
    record, extra, notes, changed = {}, {}, {}, False
    mid = state["mission_id"] or name
    since, until = state["started_at"], state["ended_at"]
    with tarfile.open(fileobj=out or sys.stdout.buffer, mode="w|") as tar:
        for rel, (size, _) in files.items():
            with open(os.path.join(d, rel), "rb") as f:
                record[rel], short = add(tar, "record/" + rel, f, size)
            changed |= short
        paths = log_files(place, since)
        broken = []
        got = add_lines(tar, "extra/logs/process.log", log_lines(paths, mid, until, broken))
        if broken:
            notes["log_segments_cut"] = broken
        if got:
            extra["logs/process.log"] = got
        else:
            notes["process_log"] = "no line for this mission in %d log files" % len(paths)
        if state["body"] is not None and str(state["body"]).startswith(("sim", "in-process")):
            notes["motor_log"] = "a simulated body"
        elif not place["frame_log"]:
            notes["motor_log"] = "no frame log directory (ROBOT_FRAME_LOG)"
        elif since is None or until is None:
            notes["motor_log"] = "the mission's start or end is unknown"
        else:
            got = add_lines(tar, "extra/logs/motor.jsonl",
                            motor_lines(place["frame_log"], since, until))
            if got:
                extra["logs/motor.jsonl"] = got
            else:
                notes["motor_log"] = "no row inside the mission"
        report = report_dir(place, name, state)
        if report is None:
            notes["what_i_saw"] = "no report"
        else:
            seen, left_out = files_of(report)
            for rel, (size, _) in seen.items():
                with open(os.path.join(report, rel), "rb") as f:
                    extra["what-i-saw/" + rel], short = add(tar, "extra/what-i-saw/" + rel, f, size)
                changed |= short
            changed |= files_of(report)[0] != seen
            if left_out:
                notes["what_i_saw_left_out"] = left_out
        changed |= files_of(d, RESERVED)[0] != files
        body = json.dumps({"name": name, **state, "record": record, "extra": extra,
                           "skipped": skipped, "notes": notes, "changed": changed,
                           "parts": parts, "pulled_at": int(at),
                           "newest_mtime_ns": max((mt for _, mt in files.values()), default=0)}).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(body)
        tar.addfile(info, io.BytesIO(body))


# ---------- the retention ----------

def hashed(d, files):
    out = {}
    for rel, (size, _) in files.items():
        h = hashlib.sha256()
        with open(os.path.join(d, rel), "rb") as f:
            for block in iter(lambda: f.read(1024 * 1024), b""):
                h.update(block)
        out[rel] = [size, h.hexdigest()]
    return out


def digest(record):
    return hashlib.sha256(json.dumps(sorted((r, v[0], v[1]) for r, v in record.items()),
                                     separators=(",", ":")).encode()).hexdigest()


def cmd_hashes(place, ask):
    d, files, skipped, state = look(place, ask["name"], brains(place["root"]))
    json.dump({"state": state["state"], "skipped": skipped, "record": hashed(d, files)}, sys.stdout)


def cmd_delete(place, ask):
    """Renamed aside first, so a cut leaves a hidden leftover and never half a
    record under its own name; the next delete clears leftovers."""
    root, name = place["root"], ask["name"]
    d, files, skipped, state = look(place, name, brains(root))
    if state["state"] not in TAKEN:
        raise Refused(state["state"])
    if state["unfinished"]:
        raise Refused("an unfinished record is never deleted")
    if skipped:
        raise Refused("it holds files the bucket does not: %s" % ", ".join(skipped[:5]))
    if digest(hashed(d, files)) != ask["digest"]:
        raise Refused("its files are not the ones the bucket holds")
    os.rename(d, os.path.join(root, ".deleting-" + name))
    for left in glob.glob(os.path.join(glob.escape(root), ".deleting-*")):
        shutil.rmtree(left)
    json.dump({"deleted": name, "files": len(files)}, sys.stdout)


def main(argv):
    ask = json.loads(argv[0])
    place = places(ask)
    try:
        # Asked again on every call: a hold can end while its session works on.
        if ask.get("stack") and ask["verb"] != "list" and not held_by(ask.get("token")):
            raise Refused("the board's lock is not held under this session's token")
        {"list": cmd_list, "pull": cmd_pull, "hashes": cmd_hashes,
         "delete": cmd_delete}[ask["verb"]](place, ask)
    except Refused as e:
        print(str(e), file=sys.stderr)
        return REFUSED
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
