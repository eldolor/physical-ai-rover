# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380 (docs/plans/ros-alignment/3.380-board-backup.md): the board's
store-and-forward backup to S3.

Store: nothing is copied. Every file stays where its writer put it, and a
ledger (`<state>/ledger.sqlite3`) records each one's size, mtime, mode,
SHA-256 and state. A scan every `--scan-every` seconds walks the roots; a
new or changed file becomes `pending`, and a file no longer there `gone`. A
file written in the last `--settle` seconds waits for the next scan, so a
half-written file is never sent.

Forward (3.380.H): files are stored by content, once per rover, as
`fleet/<rover>/blobs/<sha256>`. The board hashes up to 100 pending files
and asks the walks API for their PUTs in one call
(`control/backup_routes.py`); the service answers `have` for a hash it
already holds, so a renamed or copied file, or a ledger lost and rebuilt,
sends nothing. The board proves who it is with its rover token
(`ROVER_TOKEN`, 3.380.G) and holds no AWS key and no walks secret. A file
is `sent` only after S3's 200 to a PUT whose signed checksum matches it, or
the service's `have`. A transport failure (no network, a 5xx, a timeout)
backs the whole loop off, 5 s doubling to 10 min; a refusal of the files
themselves (422) marks them `rejected` with the reason, and every rejected
file is tried again at start and every 6 h.

Snapshots: once a day the board stores a manifest (gzip, JSON lines: a
header with the worktree's git revision and the count of files not yet
sent, then `[path, sha256, size, mtime_ns, mode]` for every `sent` file,
with a sixth element `"archived"` for a freed one) as a blob, then asks the
service to record it as that day's snapshot. The service names it by its
own UTC date. A snapshot is taken every day, backlog or not.

Freeing (3.380.F): in a root marked `free` (or `free=GLOB`), a file is
deleted from the board 30 days after it was sent, by the board's clock and
by the service's dates between the first snapshot that named it and the
latest, and only while the latest recorded snapshot (from the last 6 h)
names it, after its bytes hash to the stored blob once more. Its row is
`archived`: a scan does not call it gone, and every later manifest names
it, so a recording outlives its local copy.

Never sent: symlinks, sockets and other non-regular files, anything under
a dot-directory, a dot-file (except in a root marked `dotfiles`, for the
rotated service logs), any name that looks like a secret, a file over 5 GB
(`rejected`, one PUT's limit), and in a root marked `nosecrets` (the
systemd drop-ins) any file that assigns a secret-looking variable. The
uploader never changes a local file, and deletes one only when freeing it.

Standard library only, like `hw_metrics`: it runs under the system
python3 as its own unit (`picar-backup`), so it keeps forwarding while the
stack is down.

Status (3.380.K): after every pass the board posts its status (files and
bytes in each state, the last good send, the last error, the last
snapshot) to the walks API, which keeps it as `fleet/<rover>/status.json`
for the owner's fleet list; an unchanged status goes again every 10 min.

    python3 -m tools.jetson.backup \\
        --root recordings=/home/picar/vision-picar-service/recordings \\
        --root hw-metrics=/home/picar/hw-metrics \\
        --root logs=/home/picar/log-archive:dotfiles \\
        --root 'config=/etc/systemd/system:only=picar-*,nosecrets' \\
        --api https://<walks>/metrics/board-backup \\
        --rover-token ~/.vision-picar-rover-token
"""

from __future__ import annotations

import argparse
import datetime
import fnmatch
import gzip
import hashlib
import http.client
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Callable, Iterator, Optional

from tools.jetson.hw_metrics import ROVER_TOKEN_FILE, read_secret

SETTLE_S = 30.0
SCAN_EVERY_S = 60.0
BACKOFF_S, MAX_BACKOFF_S = 5.0, 600.0
TIMEOUT_S = 30.0
CHUNK = 256 * 1024
# The route's rules (control/backup_routes.py), restated: the board does not
# import control/, and a name the route would refuse is better kept here.
SEGMENT_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._+=@-]{0,254}$")
SECRET_RE = re.compile(r"secret|\.env$|^\.env|\.pem$|\.key$|id_rsa|id_ed25519", re.IGNORECASE)
# In a `nosecrets` root: a line that assigns a variable named like a secret
# (`Environment=NGROK_AUTHTOKEN=...`, `sh -c 'cd /x; LOCAL_SECRET=y run'`), or
# passes a flag named like one a value that is not a path (`--authtoken abc`;
# `--rover-token /home/...` or `%h/...` names a file and passes). A name with
# any suffix counts (`TOKEN2=`, `SECRETKEY=`; `TOKENIZERS_...=` too, on the
# safe side). A flag's name is bounded (64) and every line is at most
# MAX_TEXT_LINE, so a crafted line cannot make the search slow. A line whose first
# character is `#` or `;` is a comment (systemd's rule) and skipped.
# install_services.sh's SECRET_ASSIGN_RE is the same rule in ERE.
SECRET_TEXT_RE = re.compile(
    rb"(?im)^[^\S\n]*(?:[^#;\s][^\n]*?)?(?:"
    rb"(?:SECRET|TOKEN|PASSWORD|PASSWD|PASSPHRASE|API_?KEY|PRIVATE_?KEY|ACCESS_?KEY|CREDENTIAL)"
    rb"[A-Z0-9_]*[^\S\n]*="
    rb"|--[A-Z0-9-]{0,64}(?:SECRET|TOKEN|PASSWORD|PASSWD|PASSPHRASE|API-?KEY|PRIVATE-?KEY|ACCESS-?KEY|CREDENTIAL)"
    rb"[A-Z0-9-]{0,64}(?:=|[^\S\n]+)(?!%[A-Z]/)[^/~\s])")
MAX_TEXT_LINE = 4096
TOKEN_RE = re.compile(r"rvr_[A-Za-z0-9_-]{43}")         # fleet_routes.TOKEN_RE
GIT_RE = re.compile(r"[0-9a-f]{7,64}")
MAX_PATH = 512
MAX_SIZE = 5 * 1024 ** 3                                # one PUT's limit in S3
MAX_TRIES = 5
BATCH = 100                                             # the route's MAX_BATCH
# A rejected file is tried again this often, and at every start: a refusal
# that was the service's fault (a deploy, a permission) must not stick.
REQUEUE_S = 6 * 3600.0
SNAPSHOT_EVERY_S = 24 * 3600.0
SNAPSHOT_RETRY_S = 15 * 60.0                            # after an outage on a snapshot
STATUS_EVERY_S = 600.0                                  # 3.380.K: an unchanged status, again
MAX_BOARD_LABEL = 64                                    # fleet_routes.BoardStatus
MANIFEST_FORMAT = 1
# Presigned URLs live 900 s and S3 checks the expiry when a PUT starts: no
# PUT is started past this much of a URL's life; the rest are asked again.
URL_MARGIN_S = 300.0
MIN_FRESH_S = 60.0

# 3.380.F: freeing. A file is deleted from the board FREE_AFTER_S after it
# was sent, and only once the latest recorded snapshot names it, so S3 holds
# it first (decision 3). Freeing runs after a snapshot is recorded, for at
# most FREE_WINDOW_S after it (a snapshot that old may not be kept), and
# hashes at most FREE_BUDGET_S a pass.
FREE_AFTER_S = 30 * 86400.0
FREE_AFTER_DAYS = 30
FREE_WINDOW_S = 6 * 3600.0
FREE_BUDGET_S = 60.0
# Never freed, whatever a root's `free` says: state the robot or the brain
# reads back (robot/stairs_guard.py, control/nogo_store.py, the inventory
# store, brain/room_names.py, brain/room_prior.py, control/scheduler.py).
# Top-level names under each root label (the orchestrator, 2026-12-13).
NEVER_FREE = {"recordings": frozenset({"stairs", "nogo", "inventory", "room-names", "room-prior.json",
                                       "schedules"})}
# Roots that may not be marked `free` at all: the saved SLAM maps and the
# systemd units the board runs on.
NEVER_FREE_ROOTS = ("maps", "config")

PENDING, SENT, REJECTED, GONE = "pending", "sent", "rejected", "gone"
# 3.380.F: freed from the board after it was stored; named in every later
# manifest, marked "archived", so a recording outlives its local copy.
ARCHIVED = "archived"
STATES = (PENDING, SENT, REJECTED, GONE, ARCHIVED)
LOST_BLOB = "archived, and the service no longer holds its blob"
RESENT = "the service did not hold its blob"
# The rows a manifest names (one parameter: GONE).
MANIFEST_WHERE = "state != ? AND sent_sha IS NOT NULL"
MIGRATED = ("mode INTEGER", "sent_sha TEXT", "sent_size INTEGER", "sent_mtime_ns INTEGER", "sent_mode INTEGER",
            "named_sha TEXT", "named_first TEXT", "archived_at REAL")


class Transport(Exception):
    """The network or the service, not the file: back the loop off."""


class Refused(Exception):
    """The route refused the request itself (422): mark its files rejected."""


class Missing(Transport):
    """The service does not hold blobs a manifest named (409). An outage
    anywhere but a snapshot, which handles it first."""

    def __init__(self, shas):
        super().__init__(f"{len(shas)} blobs missing")
        self.shas = shas


class PutRefused(Transport):
    """S3 answered the PUT with a 4xx (a changed file's checksum, an expired
    URL). Counted against the file: after MAX_TRIES it is rejected, so one
    file can never hold the queue for good."""


class Root:
    """A directory to back up, its label (the first segment of every remote
    path) and its options: `dotfiles` keeps dot-files (`_` replaces the dot),
    `only=GLOB` keeps only top-level names matching GLOB, `skip=GLOB`
    (repeatable) leaves out top-level names matching GLOB (3.380.E: a file
    appended all day, such as hw_metrics' open `hw-<date>.jsonl`, would be
    sent whole again after every 30 s pause), `nosecrets` refuses
    a file whose text assigns a secret-looking variable, and `free` (the
    whole root) or `free=GLOB` (top-level names matching GLOB, repeatable)
    lets the board delete a stored file after FREE_AFTER_S (3.380.F). A
    root frees nothing unless it says so."""

    def __init__(self, spec: str):
        label, _, rest = spec.partition("=")
        path, _, opts = rest.partition(":")
        if not SEGMENT_RE.fullmatch(label) or not path or ".." in label or SECRET_RE.search(label):
            raise ValueError(f"--root wants LABEL=PATH[:dotfiles,only=GLOB,skip=GLOB,nosecrets,free[=GLOB]], got {spec!r}")
        self.label = label
        self.path = os.path.abspath(os.path.expanduser(path))
        self.dotfiles = self.nosecrets = self.free = False
        self.only: Optional[str] = None
        self.free_globs: list = []
        self.skip_globs: list = []
        for opt in filter(None, opts.split(",")):
            if opt == "dotfiles":
                self.dotfiles = True
            elif opt == "nosecrets":
                self.nosecrets = True
            elif opt.startswith("only=") and len(opt) > 5:
                self.only = opt[5:]
            elif opt.startswith("skip=") and len(opt) > 5:
                if opt[5:].strip("*") == "":
                    raise ValueError(f"--root {label}: skip={opt[5:]} would leave out the whole root")
                self.skip_globs.append(opt[5:])
            elif opt == "free":
                self.free = True
            elif opt.startswith("free=") and len(opt) > 5:
                self.free_globs.append(opt[5:])
            else:
                raise ValueError(f"--root {label}: unknown option {opt!r}")
        if (self.free or self.free_globs) and (label in NEVER_FREE_ROOTS or self.nosecrets):
            raise ValueError(f"--root {label}: the maps, config and nosecrets roots are never freed")

    def frees(self, local: str) -> bool:
        """May the board delete `local` once it is stored? Only a path under
        this root's current path, and only when the root frees it."""
        if not (self.free or self.free_globs):
            return False
        rel = os.path.relpath(local, self.path)
        if rel.startswith(os.pardir) or os.path.isabs(rel) or rel == os.curdir:
            return False                           # moved roots: never outside the current one
        top = rel.split(os.sep, 1)[0]
        if self.never_frees(top):
            return False
        if self.free:
            return True
        return any(fnmatch.fnmatchcase(top, g) for g in self.free_globs)

    def skips(self, top: str) -> bool:
        """Is this top-level name left out (`skip=GLOB`)?"""
        return any(fnmatch.fnmatchcase(top, g) for g in self.skip_globs)

    def never_frees(self, top: str) -> bool:
        """A top-level name holding state the board reads back (NEVER_FREE)."""
        return top in NEVER_FREE.get(self.label, ())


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


def walk(root: Root, unreadable: Optional[set] = None) -> Iterator[tuple[str, str, os.stat_result]]:
    """(local path, remote path, lstat) for every file under `root` that
    may be sent. Symlinks are never followed or sent; dot-directories are
    never entered (staging and half-deleted directories live there). The
    remote path of a directory that could not be read goes in `unreadable`,
    so its files are not taken for deleted."""
    stack = [(root.path, root.label)]
    while stack:
        local, remote = stack.pop()
        try:
            entries = list(os.scandir(local))
        except OSError:
            if unreadable is not None:
                unreadable.add(remote)
            continue
        top = local == root.path
        for e in entries:
            if top and root.only and not fnmatch.fnmatchcase(e.name, root.only):
                continue
            if top and root.skips(e.name):
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                if unreadable is not None:         # not seen is not deleted
                    unreadable.add(f"{remote}/{remote_name(e.name, root.dotfiles) or e.name}")
                continue
            if stat.S_ISDIR(st.st_mode):
                # The route's segment rule in full (`..` included): a name it
                # refuses in a manifest would stop every snapshot (review of H).
                if (e.name.startswith(".") or ".." in e.name or SECRET_RE.search(e.name)
                        or not SEGMENT_RE.fullmatch(e.name)):
                    continue
                stack.append((e.path, f"{remote}/{e.name}"))
            elif stat.S_ISREG(st.st_mode):
                name = remote_name(e.name, root.dotfiles)
                path = f"{remote}/{name}" if name else None
                if path and len(path.encode("utf-8")) <= MAX_PATH:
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


def sha256_of(path: str, refuse_secrets: bool = False) -> str:
    """The file's SHA-256. With `refuse_secrets`, ValueError when a line of
    its text assigns a secret-looking variable, or is over MAX_TEXT_LINE
    bytes (the rule is searched a whole line at a time, never split across
    reads, and a long line would make the search slow: a unit file has
    none)."""
    h = hashlib.sha256()
    tail = b""
    with open_regular(path) as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
            if refuse_secrets:
                *lines, tail = (tail + block).split(b"\n")
                _refuse_secret_lines(lines + ([tail] if len(tail) > MAX_TEXT_LINE else []))
        if refuse_secrets:
            _refuse_secret_lines([tail])
    return h.hexdigest()


def _refuse_secret_lines(lines) -> None:
    for line in lines:
        if len(line) > MAX_TEXT_LINE:
            raise ValueError(f"a line over {MAX_TEXT_LINE} bytes in a nosecrets root")
        if SECRET_TEXT_RE.search(line):
            raise ValueError("holds what looks like a secret assignment")


class Ledger:
    """One row a file. sqlite in WAL mode: a crash leaves the last committed
    state, and `sent` is committed only after S3's 200 or the service's
    `have`."""

    def __init__(self, path: str, clock: Callable = time.time):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.clock = clock                         # sent_at: what FREE_AFTER_S counts from
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS files (
            remote TEXT PRIMARY KEY, local TEXT NOT NULL, size INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL, sha256 TEXT, state TEXT NOT NULL,
            reason TEXT, tries INTEGER NOT NULL DEFAULT 0, sent_at REAL)""")
        self.db.commit()
        # A ledger from before 3.380.H: its columns added in one transaction
        # (SQLite's DDL is transactional), so a crash part way leaves none.
        # sent_*: the version last stored, kept while a newer one waits, so
        # a changed file stays in the day's manifest as it was (review of H).
        if self._migration_due():                  # the write lock only when there is work
            self.db.execute("BEGIN IMMEDIATE")     # columns read again under the lock
            cols = {r[1] for r in self.db.execute("PRAGMA table_info(files)")}
            for col in MIGRATED:
                if col.split()[0] not in cols:
                    self.db.execute(f"ALTER TABLE files ADD COLUMN {col}")
            # A sent row always has its sent_* once migrated; these find only
            # rows a migration cut short left without them.
            self.db.execute("UPDATE files SET sent_sha=sha256, sent_size=size, sent_mtime_ns=mtime_ns, "
                            "sent_mode=mode WHERE state=? AND sha256 IS NOT NULL AND sent_sha IS NULL", (SENT,))
            # The same test as _migration_due's, so a row it cannot fill
            # never makes every open take the lock.
            self.db.execute("UPDATE files SET sent_mode=mode WHERE sent_mode IS NULL AND sent_sha IS NOT NULL "
                            "AND sent_sha=sha256 AND mode IS NOT NULL")
            # Rows freed before archived_at existed (review of F).
            self.db.execute("UPDATE files SET archived_at=COALESCE(sent_at, 0) WHERE state=? AND archived_at IS NULL",
                            (ARCHIVED,))
            self.db.commit()
        self.db.execute("CREATE INDEX IF NOT EXISTS files_sent_sha ON files (sent_sha)")
        self.db.execute("CREATE INDEX IF NOT EXISTS files_state ON files (state, mtime_ns)")
        self.db.execute("CREATE INDEX IF NOT EXISTS files_sha ON files (sha256)")
        self.db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        self.db.commit()

    def _migration_due(self) -> bool:
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(files)")}
        if any(c.split()[0] not in cols for c in MIGRATED):
            return True
        return self.db.execute("SELECT 1 FROM files WHERE (state=? AND sha256 IS NOT NULL AND sent_sha IS NULL) "
                               "OR (sent_mode IS NULL AND sent_sha IS NOT NULL AND sent_sha=sha256 AND mode IS NOT NULL) "
                               "OR (state=? AND archived_at IS NULL) "
                               "LIMIT 1", (SENT, ARCHIVED)).fetchone() is not None

    def get(self, remote: str):
        return self.db.execute("SELECT local, size, mtime_ns, sha256, state, mode FROM files WHERE remote=?",
                               (remote,)).fetchone()

    def seen(self, remote: str, local: str, size: int, mtime_ns: int, mode: int = 0o644) -> bool:
        """Record a scanned file; True when it is new, changed or back (now
        pending). A file back with the same size and mtime keeps its hash."""
        row = self.get(remote)
        if row and row[0] == local and row[1] == size and row[2] == mtime_ns:
            if row[4] == ARCHIVED:
                # Freed, and back with the size and mtime it was stored with
                # (a restore with --archived): sent again, and kept another
                # FREE_AFTER_S rather than freed at the next pass.
                # Both clocks start again (review of F): named_first too.
                self.db.execute("""UPDATE files SET state=?, reason=NULL, mode=?, sent_at=?, archived_at=NULL,
                    named_sha=NULL, named_first=NULL WHERE remote=?""", (SENT, mode, self.clock(), remote))
                return False
            if row[4] != GONE:
                if row[5] != mode:
                    self.db.execute("UPDATE files SET mode=? WHERE remote=?", (mode, remote))
                return False
            # Back after its blob was lost: no longer freed, and its old hash
            # dropped, so it is hashed before it goes up (review of F).
            self.db.execute("""UPDATE files SET state=?, reason=NULL, tries=0, mode=?,
                sha256=CASE WHEN reason=? THEN NULL ELSE sha256 END,
                archived_at=CASE WHEN reason=? THEN NULL ELSE archived_at END WHERE remote=?""",
                            (PENDING, mode, LOST_BLOB, LOST_BLOB, remote))
            return True
        self.db.execute("""INSERT INTO files (remote, local, size, mtime_ns, sha256, state, reason, tries, mode)
            VALUES (?, ?, ?, ?, NULL, ?, NULL, 0, ?)
            ON CONFLICT(remote) DO UPDATE SET local=excluded.local, size=excluded.size,
            mtime_ns=excluded.mtime_ns, sha256=NULL, state=excluded.state, reason=NULL, tries=0,
            mode=excluded.mode""",
                        (remote, local, size, mtime_ns, PENDING, mode))
        return True

    def known(self, label: str) -> set:
        """Remote paths under `label/` the ledger expects on the board: not
        gone, and not archived (freed on purpose, so its absence is no
        deletion). ('0' follows '/' in every collation sqlite uses for TEXT.)"""
        return {r[0] for r in self.db.execute(
            "SELECT remote FROM files WHERE remote >= ? AND remote < ? AND state NOT IN (?, ?)",
            (label + "/", label + "0", GONE, ARCHIVED))}

    def mark_gone(self, remotes, reason: str) -> None:
        """Gone from the board. A row whose stored version was freed
        (`archived_at`) and that held only a newer file never sent goes back
        to `archived` at that stored version, so the freed recording stays
        in later manifests (review of F)."""
        for r in remotes:
            self.db.execute("""UPDATE files SET state=?, reason='freed earlier; a newer file there went before it was sent',
                sha256=sent_sha, size=sent_size, mtime_ns=sent_mtime_ns, mode=COALESCE(sent_mode, mode), tries=0
                WHERE remote=? AND archived_at IS NOT NULL AND sent_sha IS NOT NULL""", (ARCHIVED, r))
            self.db.execute("UPDATE files SET state=?, reason=? WHERE remote=? AND state != ?",
                            (GONE, reason, r, ARCHIVED))

    def requeue_rejected(self) -> int:
        n = self.db.execute("UPDATE files SET state=?, tries=0 WHERE state=?", (PENDING, REJECTED)).rowcount
        self.db.commit()
        return n

    def pending(self, limit: int):
        return self.db.execute("""SELECT remote, local, size, mtime_ns, tries, sha256, reason FROM files
            WHERE state=? ORDER BY mtime_ns, remote LIMIT ?""", (PENDING, limit)).fetchall()

    def set_sha(self, remote: str, sha: str) -> None:
        """A pending file's hash, kept while its size and mtime hold, so an
        outage does not cost a re-hash of the batch. A fresh hash ends a
        RESENT mark (review of F)."""
        self.db.execute("UPDATE files SET sha256=?, reason=CASE WHEN reason=? THEN NULL ELSE reason END "
                        "WHERE remote=?", (sha, RESENT, remote))

    def mark(self, remote: str, state: str, reason: Optional[str] = None,
             sha256: Optional[str] = None, size: Optional[int] = None,
             mtime_ns: Optional[int] = None, commit: bool = True) -> None:
        self.db.execute("""UPDATE files SET state=?, reason=?, sha256=COALESCE(?, sha256),
            size=COALESCE(?, size), mtime_ns=COALESCE(?, mtime_ns),
            sent_at=CASE WHEN ?='sent' THEN ? ELSE sent_at END,
            tries=CASE WHEN ?='pending' THEN tries+1 ELSE tries END WHERE remote=?""",
                        (state, reason, sha256, size, mtime_ns, state, self.clock(), state, remote))
        if state == SENT:
            self.db.execute("UPDATE files SET sent_sha=sha256, sent_size=size, sent_mtime_ns=mtime_ns, "
                            "sent_mode=mode, archived_at=NULL WHERE remote=?", (remote,))
        if commit:
            self.db.commit()

    def resend(self, shas) -> tuple:
        """Files whose stored version the service no longer holds: pending
        again (if they were sent), and out of the manifest until they are
        stored again. Answers (how many left the manifest, how many rows the
        snapshot should hold for: the ones set pending, and the archived ones
        kept because a copy sends their blob again)."""
        out = waiting = 0
        for sha in shas:
            # Asked before anything changes (review of F): does a copy of
            # these bytes on the board send the blob again (sent now, or
            # pending with this hash)? A copy whose bytes turn out to differ
            # stores another blob; the next 409 then finds no copy.
            again = self.db.execute("SELECT 1 FROM files WHERE (state=? AND sent_sha=?) OR (state=? AND sha256=?) "
                                    "LIMIT 1", (SENT, sha, PENDING, sha)).fetchone() is not None
            # Pending again, marked RESENT: the hash stays (so a later resend
            # still sees this copy) but _hash_row does not trust it, so bytes
            # changed under the same size and mtime never go up under the old
            # checksum (review of F).
            n = self.db.execute("""UPDATE files SET state=?, tries=0, reason=?, sent_sha=NULL
                WHERE sent_sha=? AND state=?""", (PENDING, RESENT, sha, SENT)).rowcount
            out, waiting = out + n, waiting + n
            # A changed file waiting behind its next version: out of the
            # manifest too, and waited for like the rest; a rejected or gone
            # one only leaves the manifest.
            # A freed version behind it (archived_at) stays, like an archived
            # row, when a copy sends the blob again (Thermos pass on F).
            n = self.db.execute("""UPDATE files SET sent_sha=NULL WHERE sent_sha=? AND state=?
                AND NOT (archived_at IS NOT NULL AND ?)""", (sha, PENDING, again)).rowcount
            out, waiting = out + n, waiting + n

            # A freed file whose blob is gone. A copy sending it again: the
            # archived row keeps its place, and the snapshot holds until the
            # copy is stored. No copy (its owner forgot it, 3.380.J, or it is
            # lost): gone for good, or every later snapshot would be refused.
            if again:
                # Every freed version kept, whatever its row's state now.
                waiting += self.db.execute("SELECT COUNT(*) FROM files WHERE sent_sha=? AND state != ? "
                                           "AND archived_at IS NOT NULL", (sha, GONE)).fetchone()[0]
            else:
                out += self.db.execute("""UPDATE files SET state=?, reason=?, sent_sha=NULL,
                    named_sha=NULL, named_first=NULL WHERE sent_sha=? AND state=?""",
                                       (GONE, LOST_BLOB, sha, ARCHIVED)).rowcount
            out += self.db.execute("""UPDATE files SET sent_sha=NULL WHERE sent_sha=? AND state != ?
                AND NOT (archived_at IS NOT NULL AND ?)""", (sha, ARCHIVED, again)).rowcount
        self.db.commit()
        return out, waiting

    def pending_count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM files WHERE state=?", (PENDING,)).fetchone()[0]

    def sent_rows(self) -> Iterator[tuple]:
        """Every file's last stored version, the files still on the board and
        the ones freed from it (the last element True): a file changed since
        is named as it was until the change is stored. MANIFEST_WHERE is the
        set `named()` marks once the manifest is recorded."""
        # archived_at, not the state: a freed version stays marked while a
        # newer file at its path waits to be stored (review of F).
        return self.db.execute(f"""SELECT remote, sent_sha, sent_size, sent_mtime_ns, COALESCE(sent_mode, mode),
            archived_at IS NOT NULL FROM files WHERE {MANIFEST_WHERE} ORDER BY remote""", (GONE,))

    def named(self, date: str) -> None:
        """The manifest just recorded as the snapshot of service date `date`
        names every row in MANIFEST_WHERE, each at its sent_sha: record that,
        and the date it was first named at that version. A row out of it is
        named by no current snapshot. Nothing changes the ledger between the
        manifest's writing and this call (one thread; `snapshot()`)."""
        self.db.execute(f"""UPDATE files SET
            named_first = CASE WHEN named_sha IS sent_sha AND named_first IS NOT NULL THEN named_first ELSE ? END,
            named_sha = sent_sha WHERE {MANIFEST_WHERE}""", (date, GONE))
        self.db.execute(f"""UPDATE files SET named_sha=NULL, named_first=NULL
            WHERE named_sha IS NOT NULL AND NOT ({MANIFEST_WHERE})""", (GONE,))
        self.db.commit()

    def freeable(self, sent_before: float, named_by: str):
        """Rows that may be freed, oldest first: sent and unchanged since,
        stored before `sent_before` (board clock), named by the latest
        snapshot at that version since service date `named_by` or earlier."""
        return self.db.execute("""SELECT remote, local, sent_sha, sent_size, sent_mtime_ns FROM files
            WHERE state=? AND sha256 IS sent_sha AND named_sha IS sent_sha AND sent_sha IS NOT NULL
            AND size=sent_size AND mtime_ns=sent_mtime_ns
            AND sent_at IS NOT NULL AND sent_at <= ? AND named_first IS NOT NULL AND named_first <= ?
            ORDER BY sent_at, remote""", (SENT, sent_before, named_by)).fetchall()

    def unsent(self) -> dict:
        n, b = self.db.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM files WHERE state IN (?, ?)",
                               (PENDING, REJECTED)).fetchone()
        return {"files": n, "bytes": b}

    def meta(self, key: str) -> Optional[str]:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value) -> None:
        if value is None:
            self.db.execute("DELETE FROM meta WHERE key=?", (key,))
        else:
            self.db.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE "
                            "SET value=excluded.value", (key, str(value)))
        self.db.commit()

    def commit(self) -> None:
        self.db.commit()

    def counts(self) -> dict:
        out = {s: {"files": 0, "bytes": 0} for s in STATES}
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


def http_post(url: str, token: str, body: dict, timeout: float = TIMEOUT_S) -> dict:
    """POST to the walks API with the rover token. Refused on a 422 (the
    request itself), Missing on a 409 naming blobs, Transport otherwise."""
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
        "content-type": "application/json", "x-rover-token": token})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raw = e.read(65536 * 2 if e.code == 409 else 300)
        detail = raw[:300].decode(errors="replace")
        if e.code == 422:                      # the route's own check of this request
            raise Refused(f"{e.code} {detail}")
        if e.code == 409:
            try:
                shas = json.loads(raw.decode())["missing"]
            except (ValueError, KeyError, TypeError):
                shas = None
            if isinstance(shas, list) and all(isinstance(s, str) for s in shas):
                raise Missing(shas)
        raise Transport(f"{url.rsplit('/', 1)[-1]} {e.code} {detail}")   # 400, 401, 413: a gateway or config fault
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as e:
        raise Transport(f"{url.rsplit('/', 1)[-1]} {type(e).__name__}: {e}")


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


def git_revision(worktree: Optional[str]) -> Optional[str]:
    """The worktree's HEAD, or None when it has none or git cannot say."""
    if not worktree:
        return None
    try:
        out = subprocess.run(["git", "-C", worktree, "rev-parse", "HEAD"], capture_output=True, check=False,
                             text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return out if GIT_RE.fullmatch(out) else None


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
    def __init__(self, board: str, roots: list, state_dir: str, api_url: str, token: Optional[str],
                 settle_s: float = SETTLE_S, rate_bps: float = 0.5e6,
                 post: Callable = http_post, put: Callable = http_put,
                 clock: Callable = time.time, worktree: Optional[str] = None,
                 git: Callable = git_revision):
        self.board, self.roots = board, roots
        self.by_label = {r.label: r for r in roots}
        self.state_dir = os.path.expanduser(state_dir)
        os.makedirs(self.state_dir, exist_ok=True)
        self.ledger = Ledger(os.path.join(self.state_dir, "ledger.sqlite3"), clock=clock)
        self.api_url, self.token = api_url.rstrip("/"), token
        self.settle_s, self.rate_bps = settle_s, rate_bps
        self.post, self.put, self.clock = post, put, clock
        self.worktree, self.git = worktree, git
        self.ledger.requeue_rejected()
        self.requeued_at = clock()
        self.last_ok: Optional[float] = None
        self.last_error: Optional[str] = None
        self.snapshot_error: Optional[str] = None
        self.kept_never_free: set = set()
        # 3.380.K: the last status posted (all but `at`), when, and why not.
        self.status_posted: Optional[str] = None
        self.status_posted_at: Optional[float] = None
        self.status_error: Optional[str] = None
        self.status_tried_at: Optional[float] = None

    def url(self, verb: str) -> str:
        return f"{self.api_url}/{verb}"

    def settling(self, mtime: float, now: float) -> bool:
        """Written in the last `settle_s`. A future mtime (the clock was set
        back, a board with no RTC) counts as settled, or the file would wait
        until the clock caught up."""
        return 0 <= now - mtime < self.settle_s

    def scan(self) -> int:
        """Walk every root; return how many files became pending. A file the
        ledger knows that is no longer under its root is `gone`, so it drops
        out of later manifests; a root that is not there now (an unmounted
        volume) is not read as every file deleted."""
        now, n = self.clock(), 0
        if now - self.requeued_at >= REQUEUE_S:
            self.ledger.requeue_rejected()
            self.requeued_at = now
        for root in self.roots:
            present = os.path.isdir(root.path)
            found, unreadable = set(), set()
            for local, remote, st in walk(root, unreadable):
                found.add(remote)
                if self.settling(st.st_mtime, now):
                    continue                       # still being written: next scan
                n += self.ledger.seen(remote, local, st.st_size, st.st_mtime_ns,
                                      stat.S_IMODE(st.st_mode))
            if present and root.label not in unreadable:
                skip = tuple(u + "/" for u in unreadable)
                self.ledger.mark_gone([r for r in self.ledger.known(root.label) - found
                                       if r not in unreadable and not r.startswith(skip)],
                                      "no longer on the board")
        self.ledger.commit()
        return n

    def _hash_row(self, row, now: float):
        """The hash of one pending row, or None when it was marked gone,
        rejected or is waiting (and so is not in this batch)."""
        remote, local, size, mtime_ns, _tries, sha, reason = row
        if reason == RESENT:
            sha = None                             # its blob was lost: hashed again, never trusted
        try:
            st = os.lstat(local)
        except FileNotFoundError:
            self.ledger.mark_gone([remote], "deleted on the board before it was sent")
            return None
        except OSError as e:
            self.ledger.mark(remote, REJECTED, f"unreadable: {e}"[:300], commit=False)
            return None
        if not stat.S_ISREG(st.st_mode):
            self.ledger.mark_gone([remote], "no longer a regular file")
            return None
        if st.st_size != size or st.st_mtime_ns != mtime_ns:
            # Changed since the scan: hash what is there now once it settles.
            self.ledger.seen(remote, local, st.st_size, st.st_mtime_ns, stat.S_IMODE(st.st_mode))
            sha = None
            if self.settling(st.st_mtime, now):
                return None                        # the next scan picks it up
        if st.st_size > MAX_SIZE:
            self.ledger.mark(remote, REJECTED, "over 5 GB, one PUT's limit", commit=False)
            return None
        if sha:
            return sha, st                         # hashed before an outage; unchanged since
        root = self.by_label.get(remote.split("/", 1)[0])
        try:
            digest = sha256_of(local, refuse_secrets=bool(root and root.nosecrets))
            after = os.lstat(local)
        except FileNotFoundError:
            self.ledger.mark_gone([remote], "deleted on the board before it was sent")
            return None
        except ValueError as e:
            self.ledger.mark(remote, REJECTED, str(e), commit=False)
            return None
        except OSError as e:                       # unreadable (a root-owned map file)
            self.ledger.mark(remote, REJECTED, f"unreadable: {e}"[:300], commit=False)
            return None
        if after.st_size != st.st_size or after.st_mtime_ns != st.st_mtime_ns:
            self.ledger.seen(remote, local, after.st_size, after.st_mtime_ns, stat.S_IMODE(after.st_mode))
            return None
        self.ledger.set_sha(remote, digest)
        return digest, st

    def _presign(self, blobs: list) -> dict:
        """sha -> the service's answer for each of `blobs` [(sha, size)]."""
        if not self.token:
            raise Transport("no ROVER_TOKEN")
        out = self.post(self.url("presign"), self.token,
                        {"blobs": [{"sha256": s, "size": n} for s, n in blobs]})
        answers = out.get("blobs") if isinstance(out, dict) else None
        if not isinstance(answers, list):
            raise Transport("presign answered with something other than {blobs: [...]}")
        by_sha = {a.get("sha256"): a for a in answers if isinstance(a, dict)}
        for s, _ in blobs:
            a = by_sha.get(s)
            if a is None or not (a.get("have") is True or isinstance(a.get("url"), str)):
                raise Transport("presign left a blob without an answer")
        return by_sha

    def send_batch(self, deadline: Optional[float] = None) -> Optional[bool]:
        """Forward up to BATCH pending files in one presign call. None:
        nothing could be sent now. True: progress. Raises Transport."""
        rows = self.ledger.pending(BATCH)
        if not rows:
            return None
        now = self.clock()
        groups: dict = {}                          # sha -> [size, [(remote, st, local)]]
        progressed = False
        for row in rows:
            got = self._hash_row(row, now)
            if got is None:
                progressed = progressed or self.ledger.get(row[0])[4] != PENDING
                continue
            sha, st = got
            groups.setdefault(sha, [st.st_size, []])[1].append((row[0], st, row[1], row[4]))
        self.ledger.commit()
        if not groups:
            return True if progressed else None
        try:
            answers = self._presign([(s, g[0]) for s, g in groups.items()])
        except Refused as e:
            for sha, (_, members) in groups.items():
                for remote, st, _, _ in members:
                    self.ledger.mark(remote, REJECTED, str(e)[:300], sha256=sha, size=st.st_size,
                                     mtime_ns=st.st_mtime_ns, commit=False)
            self.ledger.commit()
            return True
        signed_at = time.monotonic()
        put_any = False
        for sha, (size, members) in groups.items():
            a = answers[sha]
            if a.get("have") is not True:
                fresh = max(MIN_FRESH_S, float(a.get("expires_in") or 900) - URL_MARGIN_S)
                late = time.monotonic() - signed_at > fresh or (
                    deadline is not None and time.monotonic() > deadline)
                if put_any and late:
                    break                          # the rest stay pending, asked again
                try:
                    self.put(a["url"], a.get("headers") or {}, members[0][2], self.rate_bps)
                except PutRefused as e:
                    # Charged to the copy that was sent: a churning copy must
                    # not reject its identical neighbours (review of H).
                    remote, _, _, tries = members[0]
                    if tries + 1 >= MAX_TRIES:
                        self.ledger.mark(remote, REJECTED, f"S3 refused {MAX_TRIES} PUTs: {e}"[:300])
                    else:
                        self.ledger.mark(remote, PENDING, str(e)[:300])
                    raise
                put_any = True
            for remote, st, _, _ in members:
                self.ledger.mark(remote, SENT, None, sha256=sha, size=st.st_size,
                                 mtime_ns=st.st_mtime_ns, commit=False)
            self.ledger.commit()
            self.last_ok = self.clock()
        return True

    def drain(self, budget_s: float) -> None:
        """Send until nothing is pending or `budget_s` is spent. Raises Transport."""
        end = time.monotonic() + budget_s
        while time.monotonic() < end:
            if self.send_batch(deadline=end) is None:
                return

    # ---------- snapshots ----------

    def snapshot_due(self) -> bool:
        now = self.clock()
        retry = self.ledger.meta("snapshot_retry_at")
        if retry is not None and now < float(retry) and now >= float(retry) - REQUEUE_S:
            return False                           # an outage (15 min) or a refusal (6 h)
        hold = self.ledger.meta("snapshot_wait_drain")
        if hold is not None:
            # After a 409: once what it queued again is stored, or REQUEUE_S.
            hold = float(hold)
            return self.ledger.pending_count() == 0 or now >= hold or now < hold - REQUEUE_S
        last = self.ledger.meta("snapshot_at")
        if last is None:
            return True
        last = float(last)
        # A clock set back (a board with no RTC) is due now, not in a year.
        return now - last >= SNAPSHOT_EVERY_S or now < last

    def write_manifest(self, path: str) -> dict:
        """The manifest of every `sent` file, gzipped with no timestamp, so
        an unchanged tree makes the same bytes (and the same blob)."""
        unsent = self.ledger.unsent()
        header = {"format": MANIFEST_FORMAT, "git": self.git(self.worktree), "unsent": unsent}
        files = 0
        with open(path, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz:
            gz.write(json.dumps(header, sort_keys=True, separators=(",", ":")).encode() + b"\n")
            for remote, sha, size, mtime_ns, mode, archived in self.ledger.sent_rows():
                row = [remote, sha, size, mtime_ns, 0o644 if mode is None else mode]
                if archived:
                    row.append(ARCHIVED)           # freed from the board (3.380.F)
                gz.write(json.dumps(row, separators=(",", ":")).encode() + b"\n")
                files += 1
        return {"files": files, "unsent": unsent}

    def snapshot(self) -> Optional[dict]:
        """Store today's manifest and record it. The service's answer, or
        None when it must be tried again. Raises Transport."""
        if not self.token:
            raise Transport("no ROVER_TOKEN")
        fd, tmp = tempfile.mkstemp(dir=self.state_dir, prefix=".manifest-")
        os.close(fd)
        try:
            self.write_manifest(tmp)
            sha, size = sha256_of(tmp), os.path.getsize(tmp)
            try:
                a = self._presign([(sha, size)])[sha]
                if a.get("have") is not True:
                    self.put(a["url"], a.get("headers") or {}, tmp, self.rate_bps)
                out = self.post(self.url("snapshot"), self.token, {"sha256": sha, "size": size})
                if not isinstance(out, dict) or not isinstance(out.get("date"), str):
                    raise Transport("snapshot answered without a date")
            except Missing as e:
                # The day's snapshot waits until what was queued again is
                # stored (or REQUEUE_S), so it never leaves those files out.
                n, waiting = self.ledger.resend([s for s in e.shas if s != sha])
                if waiting:
                    self.ledger.set_meta("snapshot_wait_drain", self.clock() + REQUEUE_S)
                else:                              # nothing to wait for: try again soon, not each pass
                    self.ledger.set_meta("snapshot_retry_at", self.clock() + SNAPSHOT_RETRY_S)
                    self.ledger.set_meta("snapshot_wait_drain", None)   # an older hold is spent
                self.snapshot_error = f"the service lacked {len(e.shas)} blobs; {n} files out until stored again"
                self.ledger.set_meta("free_due", None)   # nothing frees until a snapshot is kept again
                return None
            except Refused as e:
                self.ledger.set_meta("snapshot_retry_at", self.clock() + REQUEUE_S)
                self.ledger.set_meta("snapshot_wait_drain", None)
                self.snapshot_error = f"refused: {e}"[:300]
                self.ledger.set_meta("free_due", None)
                return None
            except Transport:
                # Not every pass: a snapshot that outruns the gateway would
                # start another long check each minute (review of H).
                # A 409's hold is kept: the files it queued stay waited for.
                self.ledger.set_meta("snapshot_retry_at", self.clock() + SNAPSHOT_RETRY_S)
                raise
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        self.ledger.named(out["date"])
        self.ledger.set_meta("snapshot_at", self.clock())
        self.ledger.set_meta("snapshot_date", out["date"])
        self.ledger.set_meta("free_due", 1)        # 3.380.F: a pass may free what it names
        self.ledger.set_meta("free_retry_at", None)
        self.ledger.set_meta("snapshot_retry_at", None)
        self.ledger.set_meta("snapshot_wait_drain", None)
        self.snapshot_error = None
        return out

    # ---------- freeing (3.380.F) ----------

    def free_due(self) -> bool:
        """After a recorded snapshot, until a pass finishes or FREE_WINDOW_S
        (board clock) runs out: a snapshot older than that may already be
        out of the kept set, so a file it names waits for the next one."""
        if self.ledger.meta("free_due") is None:
            return False
        retry = self.ledger.meta("free_retry_at")
        if retry is not None and float(retry) - SNAPSHOT_RETRY_S <= self.clock() < float(retry):
            return False                           # the blob check had no answer (a clock set back is due)
        at = self.ledger.meta("snapshot_at")
        if at is None or not 0 <= self.clock() - float(at) < FREE_WINDOW_S:
            self.ledger.set_meta("free_due", None)
            return False
        return True

    def free(self, budget_s: Optional[float] = None) -> int:
        """Delete from the board every file its root frees that was sent
        FREE_AFTER_S ago (board clock), first named at that version by a
        snapshot FREE_AFTER_DAYS before the latest (service dates), and
        named by the latest. A batch takes the cheap checks first, then
        one presign call that must answer `have` for each blob now, then
        a hash of each file against its blob: only bytes S3 holds are
        freed. The row is `archived` and committed before the
        unlink, so a crash between leaves the file on the board (scan sends
        it back to `sent`), never a freed file the ledger calls sent.
        Answers how many were freed; clears free_due unless the budget ran
        out first."""
        if not any(r.free or r.free_globs for r in self.roots):
            self.ledger.set_meta("free_due", None)  # no root frees: no rows to read (review of F)
            return 0
        date = self.ledger.meta("snapshot_date")
        try:
            latest = datetime.date.fromisoformat(date) if date else None
        except ValueError:
            latest = None
        if latest is None:
            self.ledger.set_meta("free_due", None)
            return 0
        named_by = (latest - datetime.timedelta(days=FREE_AFTER_DAYS)).isoformat()
        self.kept_never_free = set()
        try:
            return self._free(date, named_by, budget_s)
        finally:
            if self.kept_never_free:
                print("backup: kept, never freed (state the board reads back): "
                      + ", ".join(sorted(self.kept_never_free)), file=sys.stderr, flush=True)

    def _free(self, date: str, named_by: str, budget_s: Optional[float]) -> int:
        end, freed = time.monotonic() + (FREE_BUDGET_S if budget_s is None else budget_s), 0
        rows = self.ledger.freeable(self.clock() - FREE_AFTER_S, named_by)
        for at in range(0, len(rows), BATCH):
            if time.monotonic() >= end:
                return freed                       # the rest at the next pass (review of F)
            out_of_time = False
            candidates = [r for r in rows[at:at + BATCH] if self._may_free(*r)]
            # S3 holds each blob now, not only when a snapshot last named it:
            # the presign route HEADs it with its length and checksum and
            # answers `have` (Thermos pass on F). Asked before any hashing,
            # so an outage costs no reads; it waits SNAPSHOT_RETRY_S, and a
            # refusal ends the pass until the next snapshot (review of F).
            if candidates:
                try:
                    answers = self._presign(sorted({(sha, size) for _, _, sha, size, _ in candidates}))
                except Transport as e:
                    self.ledger.set_meta("free_retry_at", self.clock() + SNAPSHOT_RETRY_S)
                    print(f"backup: free: could not confirm the blobs are held: {e}"[:300],
                          file=sys.stderr, flush=True)
                    return freed
                except Refused as e:
                    self.ledger.set_meta("free_due", None)
                    print(f"backup: free: the service refused the check: {e}"[:300], file=sys.stderr, flush=True)
                    return freed
                lost = sorted({c[2] for c in candidates if answers[c[2]].get("have") is not True})
                if lost:
                    # Named, yet not held: sent again now, not at the weekly
                    # check (resend() marks each RESENT, so each is hashed first).
                    self.ledger.resend(lost)
                candidates = [c for c in candidates if answers[c[2]].get("have") is True]
            verified = []
            for remote, local, sha, size, mtime_ns in candidates:
                if time.monotonic() >= end:
                    out_of_time = True             # the rest at the next pass
                    break
                if self._hashes_to(remote, local, sha, size, mtime_ns):
                    verified.append((remote, local, size, mtime_ns, sha))
            # Archived and committed before any unlink: a crash between
            # leaves files on the board that the ledger calls archived, and
            # the next scan calls them sent again; never the reverse.
            self.ledger.db.executemany("UPDATE files SET state=?, reason=?, archived_at=? WHERE remote=? AND state=?",
                                       [(ARCHIVED, f"freed {date}, {FREE_AFTER_DAYS} days after it was stored",
                                         self.clock(), remote, SENT) for remote, *_ in verified])
            self.ledger.commit()
            # Only rows that update made archived: one the pass set pending
            # since it read `rows` keeps its file (Thermos pass on F).
            verified = [v for v in verified if (self.ledger.get(v[0]) or [None] * 5)[4] == ARCHIVED]
            for remote, local, size, mtime_ns, _sha in verified:
                try:
                    st = os.lstat(local)
                    if st.st_size != size or st.st_mtime_ns != mtime_ns:
                        # Written since it was hashed: kept; the next scan
                        # sees the change and sends it.
                        self.ledger.db.execute("UPDATE files SET state=?, reason=?, archived_at=NULL WHERE remote=?",
                                               (SENT, "changed while it was being freed", remote))
                        continue
                    os.unlink(local)
                except FileNotFoundError:
                    pass                           # gone already: archived is still the truth in S3
                except OSError as e:
                    self.ledger.db.execute("UPDATE files SET state=?, reason=?, archived_at=NULL WHERE remote=?",
                                           (SENT, f"could not free: {e}"[:300], remote))
                    continue
                freed += 1
            self.ledger.commit()
            if out_of_time:
                return freed
        self.ledger.set_meta("free_due", None)
        return freed

    def _may_free(self, remote: str, local: str, sha: str, size: int, mtime_ns: int) -> bool:
        """The cheap half: its root frees it, it is the regular file the
        ledger stored, and its directory lets us unlink."""
        root = self.by_label.get(remote.split("/", 1)[0])
        if root is None or not root.frees(local):
            if root is not None and (root.free or root.free_globs):
                top = os.path.relpath(local, root.path).split(os.sep, 1)[0]
                if root.never_frees(top):
                    self.kept_never_free.add(f"{root.label}/{top}")
            return False
        try:
            st = os.lstat(local)
        except OSError:
            return False                           # the next scan sorts it out
        if not stat.S_ISREG(st.st_mode) or st.st_size != size or st.st_mtime_ns != mtime_ns:
            return False
        return os.access(os.path.dirname(local), os.W_OK | os.X_OK)   # read-only or root's: never hashed

    def _hashes_to(self, remote: str, local: str, sha: str, size: int, mtime_ns: int) -> bool:
        """Its bytes hash to the stored blob, size and mtime unchanged. Other
        bytes behind the stored size and mtime: kept, and pending again as a
        new version."""
        try:
            digest = sha256_of(local)
            after = os.lstat(local)
        except OSError:
            return False
        if after.st_size != size or after.st_mtime_ns != mtime_ns:
            return False
        if digest != sha:
            self.ledger.db.execute("UPDATE files SET state=?, sha256=NULL, reason=?, tries=0 WHERE remote=?",
                                   (PENDING, "its bytes differ from the stored blob", remote))
            return False
        return True

    def status(self) -> dict:
        """What the board posts after a pass (3.380.K) and keeps in
        `<state>/status.json`: control/fleet_routes.BoardStatus's shape."""
        at = self.ledger.meta("snapshot_at")
        # The route's limit (fleet_routes.BoardStatus); a longer label would
        # have every post refused (review of K).
        return {"board": self.board[:MAX_BOARD_LABEL], "at": self.clock(), "counts": self.ledger.counts(),
                "last_ok": self.last_ok, "last_error": self.last_error,
                "snapshot": {"at": float(at) if at is not None else None,
                             "date": self.ledger.meta("snapshot_date"), "error": self.snapshot_error},
                "roots": {r.label: r.path for r in self.roots}}

    def post_status(self, status: dict) -> bool:
        """3.380.K: post the pass's status to `fleet/<rover>/status.json` for
        the owner's fleet list. Again only when something but `at` changed,
        or STATUS_EVERY_S after the last post. A failure is kept in
        `status_error` and tried on the next pass; it never stops a pass."""
        if not self.token:
            return False
        same = json.dumps({k: v for k, v in status.items() if k != "at"}, sort_keys=True)
        now = self.clock()
        if (same == self.status_posted and self.status_posted_at is not None
                and 0 <= now - self.status_posted_at < STATUS_EVERY_S):
            return False
        # In an outage (the pass failed too, and so did the last post) a post,
        # changed or not, waits STATUS_EVERY_S, so a dead link does not add a
        # timeout to every pass (review of K).
        if (self.last_error and self.status_error and self.status_tried_at is not None
                and 0 <= now - self.status_tried_at < STATUS_EVERY_S):
            return False
        self.status_tried_at = now
        try:
            # The roots' local paths stay on the board (review of K).
            self.post(self.url("status"), self.token, {k: v for k, v in status.items() if k != "roots"})
        except (Transport, Refused) as e:
            self.status_error = str(e)[:300]
            print(f"backup: status: {self.status_error}", file=sys.stderr, flush=True)
            return False
        self.status_posted, self.status_posted_at, self.status_error = same, now, None
        return True

    def write_status(self) -> None:
        st = self.status()
        self.post_status(st)
        write_atomic(os.path.join(self.state_dir, "status.json"),
                     dict(st, post={"at": self.status_posted_at, "error": self.status_error}))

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
            # Every day, backlog or not: a held queue never stops a snapshot.
            # A local failure (a full disk for the manifest) waits 15 min
            # like an outage; it never stops the uploader.
            try:
                if self.snapshot_due():
                    self.snapshot()
            except (Transport, OSError) as e:
                if isinstance(e, OSError):         # a full disk: not every pass either
                    try:
                        self.ledger.set_meta("snapshot_retry_at", self.clock() + SNAPSHOT_RETRY_S)
                    except sqlite3.Error:
                        pass
                self.snapshot_error = f"{type(e).__name__}: {e}"[:300]
                print(f"backup: snapshot: {self.snapshot_error}", file=sys.stderr, flush=True)
            # 3.380.F: after a recorded snapshot, free what it names that is
            # old enough. A local failure here never stops the uploader.
            try:
                if self.free_due():
                    n = self.free()
                    if n:
                        print(f"backup: freed {n} files stored {FREE_AFTER_DAYS}+ days ago",
                              file=sys.stderr, flush=True)
            except (OSError, sqlite3.Error) as e:
                print(f"backup: free: {type(e).__name__}: {e}"[:300], file=sys.stderr, flush=True)
            try:
                self.write_status()
            except OSError:
                pass
            if once:
                return
            sleep(wait)


def read_token(path: Optional[str]) -> Optional[str]:
    """ROVER_TOKEN from its file, or None (missing, readable by others, or
    not token-shaped: a cut copy must not go out and be refused forever)."""
    token = read_secret(path, "ROVER_TOKEN")
    if token and not TOKEN_RE.fullmatch(token):
        print(f"backup: ROVER_TOKEN in {path} is not a rover token: nothing is sent",
              file=sys.stderr, flush=True)
        return None
    return token


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--board", default="jetson", help="a label for status.json; the rover is the token's")
    ap.add_argument("--root", action="append", default=[],
                    help="LABEL=PATH[:dotfiles,only=GLOB,skip=GLOB,nosecrets,free,free=GLOB], repeatable")
    ap.add_argument("--state", default="~/board-backup")
    ap.add_argument("--api", help="the walks API's board-backup base URL")
    # A unit installed before 3.380.H still passes these: accepted, so a
    # `git pull` without re-running install_services.sh does not crash-loop.
    ap.add_argument("--presign-url", help=argparse.SUPPRESS)
    ap.add_argument("--secrets", help=argparse.SUPPRESS)
    ap.add_argument("--rover-token", default=ROVER_TOKEN_FILE, help="a file holding ROVER_TOKEN (mode 600)")
    ap.add_argument("--worktree", default=os.getcwd(), help="the service worktree whose revision a manifest names")
    ap.add_argument("--scan-every", type=float, default=SCAN_EVERY_S)
    ap.add_argument("--settle", type=float, default=SETTLE_S)
    ap.add_argument("--rate-mbps", type=float, default=4.0, help="megabits a second; 0 is unlimited")
    ap.add_argument("--once", action="store_true", help="one scan, drain and snapshot check, then exit")
    a = ap.parse_args(argv)
    if not a.api and a.presign_url and a.presign_url.endswith("/presign"):
        a.api = a.presign_url[:-len("/presign")]
        print("backup: --presign-url is from a unit before 3.380.H; re-run install_services.sh",
              file=sys.stderr, flush=True)
    if not a.api:
        ap.error("--api is required")
    # BACKUP_ROOTS: more LABEL=PATH specs, space-separated (the unit's
    # frame-log drop-in sets it).
    try:
        roots = [Root(s) for s in a.root + os.environ.get("BACKUP_ROOTS", "").split()]
    except ValueError as e:
        ap.error(str(e))                           # a clear refusal, not a traceback
    if not roots:
        ap.error("at least one --root")
    if len({r.label for r in roots}) != len(roots):
        ap.error("each --root label once")
    token = read_token(a.rover_token)
    if not token:
        print(f"backup: no ROVER_TOKEN in {a.rover_token}: files are scanned and kept pending"
              " (tools/fleet/fleet.py enrol)", file=sys.stderr, flush=True)
    b = Backup(a.board, roots, a.state, a.api, token, settle_s=a.settle,
               rate_bps=a.rate_mbps * 1e6 / 8, worktree=a.worktree)
    b.run(a.scan_every, once=a.once)
    return 0


if __name__ == "__main__":
    sys.exit(main())
