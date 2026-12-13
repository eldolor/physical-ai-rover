# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380.B (docs/plans/ros-alignment/3.380-board-backup.md): the board's
store-and-forward backup to S3.

Store: nothing is copied. Every file stays where its writer put it, and a
ledger (`<state>/ledger.sqlite3`) records each one's size, mtime, SHA-256
and state. A scan every `--scan-every` seconds walks the roots; a new or
changed file becomes `pending`. A file written in the last `--settle`
seconds waits for the next scan, so a half-written file is never sent.

Forward: pending files go oldest first, one at a time, each through a
presigned PUT the walks API signs (`control/backup_routes.py`). The board
holds the walks secret and no AWS key. A file is `sent` only after S3
answers 200 to a PUT whose signed checksum matches it; anything else leaves
it `pending`. A transport failure (no network, a 5xx, a timeout) backs the
whole loop off, 5 s doubling to 10 min; a refusal of the file itself (422)
marks it `rejected` with the reason until it changes.

Never sent: symlinks, sockets and other non-regular files, anything under
a dot-directory, a dot-file (except in a root marked `dotfiles`, for the
rotated service logs), and any name that looks like a secret. The
uploader never deletes or changes a local file.

Standard library only, like `hw_metrics`: it runs under the system
python3 as its own unit (`picar-backup`), so it keeps forwarding while the
stack is down.

    python3 -m tools.jetson.backup --board jetson \\
        --root recordings=/home/picar/vision-picar-service/recordings \\
        --root hw-metrics=/home/picar/hw-metrics \\
        --root logs=/home/picar/log-archive:dotfiles \\
        --presign-url https://<walks>/metrics/board-backup/presign \\
        --secrets ~/.vision-picar-serverless-secrets
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import sqlite3
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Callable, Iterator, Optional

from tools.jetson.hw_metrics import read_secret

SETTLE_S = 30.0
SCAN_EVERY_S = 60.0
BACKOFF_S, MAX_BACKOFF_S = 5.0, 600.0
TIMEOUT_S = 30.0
CHUNK = 256 * 1024
# The route's rules (control/backup_routes.py), restated: the board does not
# import control/, and a name the route would refuse is better kept here.
SEGMENT_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._+=@-]{0,254}$")
SECRET_RE = re.compile(r"secret|\.env$|^\.env|\.pem$|\.key$|id_rsa|id_ed25519", re.IGNORECASE)
MAX_PATH = 512
MAX_TRIES = 5
# A rejected file is tried again this often, and at every start: a refusal
# that was the service's fault (a deploy, a permission) must not stick.
REQUEUE_S = 6 * 3600.0

PENDING, SENT, REJECTED, GONE = "pending", "sent", "rejected", "gone"


class Transport(Exception):
    """The network or the service, not the file: back the loop off."""


class Refused(Exception):
    """The route refused this file (422 and the like): mark it rejected."""


class PutRefused(Transport):
    """S3 answered the PUT with a 4xx (a changed file's checksum, an expired
    URL). Counted against the file: after MAX_TRIES it is rejected, so one
    file can never hold the queue for good."""


class Root:
    """A directory to back up, its label (the first segment of every remote
    path) and whether its dot-files are kept (`_` replaces the dot)."""

    def __init__(self, spec: str):
        label, _, rest = spec.partition("=")
        path, _, opts = rest.partition(":")
        if not SEGMENT_RE.fullmatch(label) or not path:
            raise ValueError(f"--root wants LABEL=PATH[:dotfiles], got {spec!r}")
        self.label = label
        self.path = os.path.abspath(os.path.expanduser(path))
        self.dotfiles = "dotfiles" in opts.split(",")


def remote_name(name: str, dotfiles: bool) -> Optional[str]:
    """The remote segment for a local file name, or None when it is never
    sent. A dot-file is sent only from a `dotfiles` root, as `_<rest>`."""
    if SECRET_RE.search(name):
        return None
    if name.startswith("."):
        if not dotfiles:
            return None
        name = "_" + name[1:]
    return name if SEGMENT_RE.fullmatch(name) and ".." not in name else None


def walk(root: Root) -> Iterator[tuple[str, str, os.stat_result]]:
    """(local path, remote path, lstat) for every file under `root` that
    may be sent. Symlinks are never followed or sent; dot-directories are
    never entered (staging and half-deleted directories live there)."""
    stack = [(root.path, root.label)]
    while stack:
        local, remote = stack.pop()
        try:
            entries = list(os.scandir(local))
        except OSError:
            continue
        for e in entries:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISDIR(st.st_mode):
                if e.name.startswith(".") or SECRET_RE.search(e.name) or not SEGMENT_RE.fullmatch(e.name):
                    continue
                stack.append((e.path, f"{remote}/{e.name}"))
            elif stat.S_ISREG(st.st_mode):
                name = remote_name(e.name, root.dotfiles)
                path = f"{remote}/{name}" if name else None
                if path and len(path) <= MAX_PATH:
                    yield e.path, path, st


def open_regular(path: str):
    """The file for reading, or OSError when it is not a regular file now: a
    swap to a symlink or a FIFO after the lstat must neither follow the link
    nor block on the pipe."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{path} is no longer a regular file")
        os.set_blocking(fd, True)
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open_regular(path) as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


class Ledger:
    """One row a file. sqlite in WAL mode: a crash leaves the last committed
    state, and `sent` is committed only after S3's 200."""

    def __init__(self, path: str):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS files (
            remote TEXT PRIMARY KEY, local TEXT NOT NULL, size INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL, sha256 TEXT, state TEXT NOT NULL,
            reason TEXT, tries INTEGER NOT NULL DEFAULT 0, sent_at REAL)""")
        self.db.commit()

    def get(self, remote: str):
        return self.db.execute("SELECT local, size, mtime_ns, sha256, state FROM files WHERE remote=?",
                               (remote,)).fetchone()

    def seen(self, remote: str, local: str, size: int, mtime_ns: int) -> bool:
        """Record a scanned file; True when it is new or changed (now pending)."""
        row = self.get(remote)
        if row and row[0] == local and row[1] == size and row[2] == mtime_ns and row[4] != GONE:
            return False
        self.db.execute("""INSERT INTO files (remote, local, size, mtime_ns, sha256, state, reason, tries)
            VALUES (?, ?, ?, ?, NULL, ?, NULL, 0)
            ON CONFLICT(remote) DO UPDATE SET local=excluded.local, size=excluded.size,
            mtime_ns=excluded.mtime_ns, sha256=NULL, state=excluded.state, reason=NULL, tries=0""",
                        (remote, local, size, mtime_ns, PENDING))
        return True

    def requeue_rejected(self) -> int:
        n = self.db.execute("UPDATE files SET state=?, tries=0 WHERE state=?", (PENDING, REJECTED)).rowcount
        self.db.commit()
        return n

    def next_pending(self):
        return self.db.execute("""SELECT remote, local, size, mtime_ns, tries FROM files WHERE state=?
            ORDER BY mtime_ns, remote LIMIT 1""", (PENDING,)).fetchone()

    def mark(self, remote: str, state: str, reason: Optional[str] = None,
             sha256: Optional[str] = None, size: Optional[int] = None,
             mtime_ns: Optional[int] = None) -> None:
        self.db.execute("""UPDATE files SET state=?, reason=?, sha256=COALESCE(?, sha256),
            size=COALESCE(?, size), mtime_ns=COALESCE(?, mtime_ns),
            sent_at=CASE WHEN ?='sent' THEN ? ELSE sent_at END,
            tries=CASE WHEN ?='pending' THEN tries+1 ELSE tries END WHERE remote=?""",
                        (state, reason, sha256, size, mtime_ns, state, time.time(), state, remote))
        self.db.commit()

    def commit(self) -> None:
        self.db.commit()

    def counts(self) -> dict:
        out = {s: {"files": 0, "bytes": 0} for s in (PENDING, SENT, REJECTED, GONE)}
        for state, n, b in self.db.execute("SELECT state, COUNT(*), COALESCE(SUM(size), 0) FROM files GROUP BY state"):
            out[state] = {"files": n, "bytes": b}
        return out


class Throttled:
    """A file object whose reads hold the PUT under `rate` bytes a second."""

    def __init__(self, f, rate: float, clock=time.monotonic, sleep=time.sleep):
        self.f, self.rate, self.clock, self.sleep = f, rate, clock, sleep
        self.start, self.sent = clock(), 0

    def read(self, n: int = -1) -> bytes:
        data = self.f.read(CHUNK if n is None or n < 0 else min(n, CHUNK))
        self.sent += len(data)
        if self.rate > 0:
            ahead = self.sent / self.rate - (self.clock() - self.start)
            if ahead > 0:
                self.sleep(ahead)
        return data


def http_presign(url: str, secret: str, body: dict, timeout: float = TIMEOUT_S) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
        "content-type": "application/json", "x-app-secret": secret})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        detail = e.read()[:300].decode(errors="replace")
        if e.code == 422:                      # the route's own check of this file
            raise Refused(f"{e.code} {detail}")
        raise Transport(f"presign {e.code} {detail}")   # 400, 401, 413: a gateway or config fault
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as e:
        raise Transport(f"presign {type(e).__name__}: {e}")


def http_put(url: str, headers: dict, path: str, rate: float, timeout: float = TIMEOUT_S) -> None:
    try:
        f = open_regular(path)
    except OSError as e:
        raise PutRefused(f"put: {e}")
    with f:
        req = urllib.request.Request(url, data=Throttled(f, rate), method="PUT", headers=dict(headers))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                if r.status != 200:
                    raise Transport(f"put {r.status}")
        except urllib.error.HTTPError as e:
            kind = PutRefused if 400 <= e.code < 500 else Transport
            raise kind(f"put {e.code} {e.read()[:300].decode(errors='replace')}")
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            raise Transport(f"put {type(e).__name__}: {e}")


def write_atomic(path: str, data: dict) -> None:
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


class Backup:
    def __init__(self, board: str, roots: list, state_dir: str, presign_url: str, secret: Optional[str],
                 settle_s: float = SETTLE_S, rate_bps: float = 0.5e6,
                 presign: Callable = http_presign, put: Callable = http_put,
                 clock: Callable = time.time):
        self.board, self.roots = board, roots
        self.state_dir = os.path.expanduser(state_dir)
        os.makedirs(self.state_dir, exist_ok=True)
        self.ledger = Ledger(os.path.join(self.state_dir, "ledger.sqlite3"))
        self.presign_url, self.secret = presign_url, secret
        self.settle_s, self.rate_bps = settle_s, rate_bps
        self.presign, self.put, self.clock = presign, put, clock
        self.ledger.requeue_rejected()
        self.requeued_at = clock()
        self.last_ok: Optional[float] = None
        self.last_error: Optional[str] = None

    def settling(self, mtime: float, now: float) -> bool:
        """Written in the last `settle_s`. A future mtime (the clock was set
        back, a board with no RTC) counts as settled, or the file would wait
        until the clock caught up."""
        return 0 <= now - mtime < self.settle_s

    def scan(self) -> int:
        """Walk every root; return how many files became pending."""
        now, n = self.clock(), 0
        if now - self.requeued_at >= REQUEUE_S:
            self.ledger.requeue_rejected()
            self.requeued_at = now
        for root in self.roots:
            for local, remote, st in walk(root):
                if self.settling(st.st_mtime, now):
                    continue                       # still being written: next scan
                n += self.ledger.seen(remote, local, st.st_size, st.st_mtime_ns)
        self.ledger.commit()
        return n

    def send_one(self) -> Optional[bool]:
        """Forward the oldest pending file. None: nothing pending. True: it
        was sent (or S3 already had it), rejected, or gone. Raises Transport."""
        row = self.ledger.next_pending()
        if row is None:
            return None
        remote, local, size, mtime_ns, tries = row
        try:
            st = os.lstat(local)
        except FileNotFoundError:
            self.ledger.mark(remote, GONE, "deleted on the board before it was sent")
            return True
        if not stat.S_ISREG(st.st_mode):
            self.ledger.mark(remote, GONE, "no longer a regular file")
            return True
        if st.st_size != size or st.st_mtime_ns != mtime_ns or self.settling(st.st_mtime, self.clock()):
            # Changed since the scan: hash what is there now once it settles.
            self.ledger.seen(remote, local, st.st_size, st.st_mtime_ns)
            self.ledger.commit()
            if self.settling(st.st_mtime, self.clock()):
                return None                        # the next scan picks it up
        try:
            digest = sha256_of(local)
            after = os.lstat(local)
        except FileNotFoundError:
            self.ledger.mark(remote, GONE, "deleted on the board before it was sent")
            return True
        except OSError as e:                       # unreadable (a root-owned map file)
            self.ledger.mark(remote, REJECTED, f"unreadable: {e}"[:300])
            return True
        if after.st_size != st.st_size or after.st_mtime_ns != st.st_mtime_ns:
            self.ledger.seen(remote, local, after.st_size, after.st_mtime_ns)
            self.ledger.commit()
            return None
        if not self.secret:
            raise Transport("no WALKS_SECRET")
        body = {"board": self.board, "path": remote, "size": st.st_size, "sha256": digest}
        try:
            out = self.presign(self.presign_url, self.secret, body)
        except Refused as e:
            self.ledger.mark(remote, REJECTED, str(e)[:300], sha256=digest,
                             size=st.st_size, mtime_ns=st.st_mtime_ns)
            return True
        if not isinstance(out, dict):
            raise Transport("presign answered with something other than an object")
        if not out.get("have"):
            if not out.get("url"):
                raise Transport("presign answered without a url")
            try:
                self.put(out["url"], out.get("headers") or {}, local, self.rate_bps)
            except PutRefused as e:
                if tries + 1 >= MAX_TRIES:
                    self.ledger.mark(remote, REJECTED, f"S3 refused {MAX_TRIES} PUTs: {e}"[:300])
                    return True
                self.ledger.mark(remote, PENDING, str(e)[:300])
                raise
        self.ledger.mark(remote, SENT, None, sha256=digest, size=st.st_size, mtime_ns=st.st_mtime_ns)
        self.last_ok = self.clock()
        return True

    def drain(self, budget_s: float) -> None:
        """Send until nothing is pending or `budget_s` is spent. Raises Transport."""
        end = time.monotonic() + budget_s
        while time.monotonic() < end:
            if self.send_one() is None:
                return

    def status(self) -> dict:
        return {"board": self.board, "at": self.clock(), "counts": self.ledger.counts(),
                "last_ok": self.last_ok, "last_error": self.last_error,
                "roots": {r.label: r.path for r in self.roots}}

    def write_status(self) -> None:
        write_atomic(os.path.join(self.state_dir, "status.json"), self.status())

    def run(self, scan_every_s: float = SCAN_EVERY_S, sleep=time.sleep, once: bool = False) -> None:
        backoff = BACKOFF_S
        while True:
            started = time.monotonic()
            try:
                self.scan()
                self.drain(scan_every_s)
                self.last_error = None
                backoff = BACKOFF_S
                wait = max(0.0, scan_every_s - (time.monotonic() - started))
            except Transport as e:
                self.last_error = str(e)[:300]
                print(f"backup: {self.last_error}; again in {backoff:.0f} s", file=sys.stderr, flush=True)
                wait, backoff = backoff, min(backoff * 2, MAX_BACKOFF_S)
            try:
                self.write_status()
            except OSError:
                pass
            if once:
                return
            sleep(wait)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--board", default="jetson")
    ap.add_argument("--root", action="append", default=[], help="LABEL=PATH[:dotfiles], repeatable")
    ap.add_argument("--state", default="~/board-backup")
    ap.add_argument("--presign-url", required=True)
    ap.add_argument("--secrets", help="a file holding WALKS_SECRET (mode 600)")
    ap.add_argument("--scan-every", type=float, default=SCAN_EVERY_S)
    ap.add_argument("--settle", type=float, default=SETTLE_S)
    ap.add_argument("--rate-mbps", type=float, default=4.0, help="megabits a second; 0 is unlimited")
    ap.add_argument("--once", action="store_true", help="one scan and drain, then exit")
    a = ap.parse_args(argv)
    # BACKUP_ROOTS: more LABEL=PATH specs, space-separated (the unit's
    # frame-log drop-in sets it).
    roots = [Root(s) for s in a.root + os.environ.get("BACKUP_ROOTS", "").split()]
    if not roots:
        ap.error("at least one --root")
    secret = read_secret(a.secrets, "WALKS_SECRET")
    if not secret:
        print("backup: no WALKS_SECRET: files are scanned and kept pending", file=sys.stderr, flush=True)
    b = Backup(a.board, roots, a.state, a.presign_url, secret, settle_s=a.settle,
               rate_bps=a.rate_mbps * 1e6 / 8)
    b.run(a.scan_every, once=a.once)
    return 0


if __name__ == "__main__":
    sys.exit(main())
