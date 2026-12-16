# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380.I (docs/plans/ros-alignment/3.380-board-backup.md): restore a
rover's backup onto a board, from any kept day.

Run on the board as root, with `picar-stack`, `picar-backup` and the ROS
container stopped (it refuses otherwise, and when it cannot tell):

    sudo python3 -m tools.jetson.restore --list
    sudo python3 -m tools.jetson.restore                     # the latest snapshot, in place
    sudo python3 -m tools.jetson.restore --snapshot 2026-12-11 --archived
    python3 -m tools.jetson.restore --to /tmp/check           # into an empty directory

What it does, in order:

1. Reads the snapshot list and the chosen day's pointer from the walks API
   (`control/fleet_routes.py`): with the board's rover token, its own
   rover's; with `--admin --rover ID`, any rover's, the owner's admin secret
   read from `FLEET_ADMIN_SECRET` or a prompt, never from a file (criterion
   14: no board holds it).
2. Fetches the manifest blob and checks it against the pointer's SHA-256
   and size, then every line (the snapshot route's own rules).
3. For every file the snapshot names (an `archived` one only with
   `--archived`): a target that already holds those bytes keeps them (its
   mtime and mode set); any other is fetched through a presigned GET into
   `<root>/.restore-parts/` (a dot-directory the uploader never enters),
   checked against its SHA-256 and size, given its mode, mtime and owner,
   and renamed into place. A blob whose bytes miss is refused and its
   target left as it was. A local file the restore replaces with other
   bytes, and every local file under the roots the snapshot does not name,
   is moved to `<state>/restore-aside-<date>/`, never deleted.
4. Rebuilds the uploader's ledger from the manifest (in a temporary file,
   renamed into place, the old one moved aside), so the board sends nothing
   again: a restored file is `sent` from now (freed no sooner than 30 days
   on, 3.380.F), an archived one not fetched stays `archived`, and a file
   under a root this board does not have stays `archived` too, so the next
   snapshot still names it.

`--to DIR` restores into an empty directory instead, as `DIR/<label>/...`:
the check of a backup that disturbs nothing (no root, no ledger touched).

Killed at any point and run again, it ends as one unkilled run would: a
target is only ever renamed into place whole, and a file is only moved,
never deleted. The roots, state directory, API and token come from the
installed `picar-backup` unit (`--unit`), its bind mounts translated (the
map volume), unless given. In a `dotfiles` root a name the uploader sent as
`_rest` comes back as `.rest` (the rotated service logs).

Standard library only, like `backup.py`: the system python3.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import errno
import fnmatch
import getpass
import gzip
import hashlib
import http.client
import io
import json
import os
import pwd
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Callable, Optional

from tools.jetson import backup as bk
from tools.jetson.hw_metrics import ROVER_TOKEN_FILE

UNIT = "/etc/systemd/system/picar-backup.service"
PARTS = ".restore-parts"                 # a dot-directory: walk() never enters one
MARKER = ".restore-snapshot.json"        # in a --to directory while a restore runs
ASIDE_PREFIX = "restore-aside-"
LEDGER = "ledger.sqlite3"
SERVICES = ("picar-stack", "picar-backup")
ROS_CONTAINER = "picar-ros"              # service/slam/README.md; a branch's is picar-ros-<n>
ADMIN_ENV = "FLEET_ADMIN_SECRET"         # control/fleet_routes.ADMIN_ENV
TIMEOUT_S = 60.0
CHUNK = 256 * 1024
WORKERS = 4
BATCH = 100                              # fleet_routes.RESTORE_BATCH
URL_FRESH_S = 600.0                      # of a presigned GET's 900 s
URL_LIFE_S, URL_MARGIN_S = 900.0, 120.0  # fleet_routes.RESTORE_EXPIRES_S; a download's head start
URL_RETRY_S = 30.0                       # between refetches that fail, while the old URLs live
MAX_MANIFEST_GZ = 64 * 1024 ** 2         # backup_routes' caps
MAX_MANIFEST_RAW = 512 * 1024 ** 2
MAX_LINE = bk.MAX_PATH + 256
MODE_BITS = 0o7777
NO_SETID = ~0o6000 & MODE_BITS           # a restore never makes a setuid or setgid file
OK, FAILED, PARTIAL = 0, 1, 2
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


class RestoreError(Exception):
    """The restore cannot go on; nothing past what is reported was changed."""


class BadBlob(Exception):
    """A blob's bytes miss its SHA-256 or its size."""


class RulesSkip(Exception):
    """A file the root's own rules refuse (a secret in a `nosecrets` root):
    it is not written, and it is reported, never retried as a failure. Its
    ledger row stays `archived`, so later snapshots still name it and its
    cloud copy is never lost to a restore (review of I); the owner's forget
    removes it."""


def say(msg: str) -> None:
    print(f"restore: {msg}", flush=True)


def phase(name: str) -> None:
    say(f"phase {name}")


# ---------- the walks API ----------

class Api:
    """The restore routes: the rover token's own, or the admin secret's for
    any rover. `base` is the uploader's `--api` (`.../metrics/board-backup`)."""

    def __init__(self, base: str, token: Optional[str] = None, admin: Optional[str] = None,
                 rover: Optional[str] = None, timeout: float = TIMEOUT_S):
        self.base = base.rstrip("/")
        if not self.base.endswith("/board-backup"):
            raise RestoreError(f"--api must end in /board-backup, got {base!r}")
        self.fleet = self.base[:-len("/board-backup")] + "/fleet"
        if (token is None) == (admin is None):
            raise RestoreError("one of a rover token or the admin secret")
        if admin is not None and not rover:
            raise RestoreError("--admin needs --rover")
        self.token, self.admin, self.rover, self.timeout = token, admin, rover, timeout

    def _headers(self) -> dict:
        h = {"content-type": "application/json"}
        if self.token is not None:
            h["x-rover-token"] = self.token
        else:
            h["x-fleet-admin-secret"] = self.admin
        return h

    def _call(self, url: str, body: Optional[dict] = None) -> dict:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method="GET" if body is None else "POST",
                                     headers=self._headers())
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                out = json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            detail = e.read(300).decode(errors="replace")
            if e.code == 401:
                raise RestoreError(f"the service refused the {'token' if self.token else 'admin secret'}"
                                   f" (401): {detail}") from None
            raise RestoreError(f"{url.rsplit('/', 1)[-1]}: {e.code} {detail}") from None
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as e:
            raise RestoreError(f"{url.rsplit('/', 1)[-1]}: {type(e).__name__}: {e}") from None
        if not isinstance(out, dict):
            raise RestoreError(f"{url.rsplit('/', 1)[-1]}: answered without an object")
        return out

    def snapshots(self) -> dict:
        if self.token is not None:
            return self._call(f"{self.base}/snapshots")
        return self._call(f"{self.fleet}/snapshots?" + urllib.parse.urlencode({"rover": self.rover}))

    def fetch(self, shas: list) -> dict:
        """sha256 -> presigned GET URL, for up to BATCH hashes."""
        if self.token is not None:
            out = self._call(f"{self.base}/fetch", {"blobs": shas})
        else:
            out = self._call(f"{self.fleet}/fetch", {"rover": self.rover, "blobs": shas})
        urls = {}
        for b in out.get("blobs") or []:
            if isinstance(b, dict) and isinstance(b.get("sha256"), str) and isinstance(b.get("url"), str):
                urls[b["sha256"]] = b["url"]
        if set(urls) != set(shas):
            raise RestoreError("fetch answered without a URL for every blob")
        return urls


def download(url: str, sha: str, size: int, f, timeout: float = TIMEOUT_S) -> None:
    """Write the blob at `url` into the open file `f`, or BadBlob when its
    bytes are not `size` bytes hashing to `sha`. RestoreError on transport."""
    h, got = hashlib.sha256(), 0
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=timeout) as r:
            if r.status != 200:
                raise RestoreError(f"get {r.status}")
            while True:
                block = r.read(CHUNK)
                if not block:
                    break
                got += len(block)
                if got > size:
                    raise BadBlob(f"more than its {size} bytes")
                h.update(block)
                f.write(block)
    except urllib.error.HTTPError as e:
        raise RestoreError(f"get {e.code} {e.read(200).decode(errors='replace')}") from None
    except http.client.IncompleteRead:
        raise BadBlob("cut short") from None
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        raise RestoreError(f"get {type(e).__name__}: {e}") from None
    if got != size:
        raise BadBlob(f"{got} bytes, not {size}")
    if h.hexdigest() != sha:
        raise BadBlob("its bytes miss its SHA-256")


# ---------- the manifest ----------

class Entry:
    __slots__ = ("remote", "sha", "size", "mtime_ns", "mode", "archived")

    def __init__(self, remote, sha, size, mtime_ns, mode, archived):
        self.remote, self.sha, self.size = remote, sha, size
        self.mtime_ns, self.mode, self.archived = mtime_ns, mode, archived


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def check_remote(path) -> str:
    """The snapshot route's path rule (backup_routes.check_path), restated."""
    if not isinstance(path, str) or not path or len(path.encode("utf-8")) > bk.MAX_PATH:
        raise ValueError("a path of 1 to 512 bytes")
    parts = path.split("/")
    if len(parts) < 2:
        raise ValueError("a path starts with its root")
    for seg in parts:
        if not bk.SEGMENT_RE.fullmatch(seg) or ".." in seg or bk.SECRET_RE.search(seg):
            raise ValueError(f"an unsafe segment in {path!r}")
    return path


def parse_manifest(gz: bytes) -> tuple:
    """(header, [Entry]) of a manifest, or RestoreError: read as a stream
    with caps, every line checked as the snapshot route checks it."""
    header, entries, seen, total = None, [], set(), 0
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(gz)) as f:
            while True:
                line = f.readline(MAX_LINE + 1)
                if not line:
                    break
                total += len(line)
                if total > MAX_MANIFEST_RAW or len(line) > MAX_LINE:
                    raise ValueError("over the manifest's caps")
                if not line.strip():
                    continue
                obj = json.loads(line)
                if header is None:
                    if not isinstance(obj, dict) or obj.get("format") != bk.MANIFEST_FORMAT:
                        raise ValueError(f"the header names format {bk.MANIFEST_FORMAT}")
                    header = obj
                    continue
                if not (isinstance(obj, list) and (len(obj) == 5 or (len(obj) == 6 and obj[5] == bk.ARCHIVED))):
                    raise ValueError("a file is [path, sha256, size, mtime_ns, mode] or [..., \"archived\"]")
                path, sha, size, mtime_ns, mode = obj[:5]
                check_remote(path)
                if not (isinstance(sha, str) and len(sha) == 64 and all(c in "0123456789abcdef" for c in sha)):
                    raise ValueError("a sha256 is 64 lowercase hex characters")
                if not (_int(size) and 0 <= size <= bk.MAX_SIZE and _int(mtime_ns)
                        and -2 ** 63 <= mtime_ns < 2 ** 63 and _int(mode) and 0 <= mode <= MODE_BITS):
                    raise ValueError("a size, mtime_ns or mode out of range")
                if path in seen:
                    raise ValueError(f"{path} named twice")
                seen.add(path)
                entries.append(Entry(path, sha, size, mtime_ns, mode, len(obj) == 6))
    except (OSError, EOFError, zlib.error, ValueError) as e:
        raise RestoreError(f"the manifest is damaged: {e}") from None
    if header is None:
        raise RestoreError("the manifest is damaged: no header")
    return header, entries


# ---------- where a file goes ----------

def local_name(seg: str, dotfiles: bool) -> Optional[str]:
    """The local file name for a manifest's last segment: in a `dotfiles`
    root the uploader sent `.rest` as `_rest`, so `_rest` comes back as
    `.rest` (bk.remote_name, inverted); None for a name it could never have
    sent from that root."""
    name = "." + seg[1:] if dotfiles and seg.startswith("_") else seg
    if name in (".", "..") or bk.remote_name(name, dotfiles) != seg:
        return None
    return name


def under(path: str, top: str) -> bool:
    path, top = os.path.realpath(path), os.path.realpath(top)
    return path == top or path.startswith(top.rstrip(os.sep) + os.sep)


def owner_of(path: str) -> tuple:
    """(uid, gid) of `path`'s nearest existing directory: who a restored file
    and a created directory belong to when run as root (the picar user under
    /home/picar, root under /etc)."""
    p = os.path.abspath(path)
    while True:
        try:
            st = os.stat(p)
            return st.st_uid, st.st_gid
        except OSError:
            parent = os.path.dirname(p)
            if parent == p:
                return 0, 0
            p = parent


class Target:
    __slots__ = ("entry", "path", "base", "rel", "label")

    def __init__(self, entry, path, base, rel, label):
        self.entry, self.path, self.base, self.rel, self.label = entry, path, base, rel, label


class Urls:
    """One batch's presigned GETs. Once they are URL_FRESH_S old (they live
    900 s, and a batch can wait behind large files) the first caller asks
    for the whole batch again, once, for every thread (review of I)."""

    def __init__(self, api: Api, shas: list):
        self.api, self.shas, self.lock = api, list(shas), threading.Lock()
        self.urls, self.at = api.fetch(self.shas), time.monotonic()
        self.error: Optional[RestoreError] = None
        self.retry_at = 0.0                            # after a failed refetch, the old URLs until then

    def get(self, sha: str) -> str:
        with self.lock:
            if self.error is not None:
                raise self.error                       # one failed refetch fails the batch once, not each file
            now = time.monotonic()
            alive = now - self.at < URL_LIFE_S - URL_MARGIN_S
            if now - self.at > URL_FRESH_S and not (alive and now < self.retry_at):
                try:
                    self.urls, self.at = self.api.fetch(self.shas), time.monotonic()
                except RestoreError as e:
                    now = time.monotonic()             # a refetch can take its whole timeout
                    if now - self.at < URL_LIFE_S - URL_MARGIN_S:   # the old URLs still live: use them
                        self.retry_at = now + URL_RETRY_S
                        return self.urls[sha]
                    self.error = e
                    raise
            return self.urls[sha]


def uploader_ids(state_dir: str, user: Optional[str] = None) -> tuple:
    """(uid, groups) of the uploader's user: the unit's `User=`, else the
    state directory's owner."""
    uid, gid = owner_of(state_dir)
    if user == "":
        uid, gid = 0, 0                                # an empty User= resets the unit to root
    elif user:
        try:
            numeric = user.isascii() and user.isdecimal()
            pw = pwd.getpwuid(int(user)) if numeric else pwd.getpwnam(user)
            uid, gid = pw.pw_uid, pw.pw_gid
        except (KeyError, ValueError, OverflowError):
            if numeric and int(user) < 2 ** 32 - 1:
                uid = gid = int(user)                  # systemd runs a bare uid as it is
            else:
                say(f"the unit's User={user} is no user here: the state directory's owner is taken")
    groups = {gid}
    try:
        groups |= set(os.getgrouplist(pwd.getpwuid(uid).pw_name, gid))
    except (KeyError, OSError):
        pass
    return uid, groups


def _copy_flushed(src: str, dst: str) -> str:
    shutil.copy2(src, dst, follow_symlinks=False)
    if not os.path.islink(dst):
        try:
            with open(dst, "rb") as f:
                os.fsync(f.fileno())
        except PermissionError:                        # a mode this user cannot open: flush everything
            os.sync()
    return dst


def _fsync_dir(path: str) -> None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    except PermissionError:
        os.sync()
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


# ---------- the restore ----------

class Restore:
    def __init__(self, api: Api, roots: list, state_dir: Optional[str] = None, to: Optional[str] = None,
                 archived: bool = False, workers: int = WORKERS, clock: Callable = time.time,
                 worktree: Optional[str] = None, git: Callable = bk.git_revision,
                 scan: Optional[dict] = None, user: Optional[str] = None):
        self.api, self.roots, self.archived = api, roots, archived
        # label -> the root's path as the uploader sees it (a bind mount's
        # destination), which the rebuilt ledger records (review of I).
        self.scan = {r.label: os.path.abspath((scan or {}).get(r.label) or r.path) for r in roots}
        self.lock = threading.Lock()
        self.ruled: set = set()                        # remotes the roots' rules refuse (RulesSkip, only=, skip=)
        self.by_label = {r.label: r for r in roots}
        self.to = os.path.abspath(to) if to else None
        self.state_dir = os.path.abspath(os.path.expanduser(state_dir)) if state_dir else None
        self.workers, self.clock, self.worktree, self.git = max(1, workers), clock, worktree, git
        self.as_root = hasattr(os, "geteuid") and os.geteuid() == 0
        self.aside_dir: Optional[str] = None
        self.report = {"written": 0, "kept": 0, "archived_skipped": 0, "no_root": 0, "aside": 0,
                       "refused": [], "failed": []}
        self._owners: dict = {}
        self.uploader = (uploader_ids(self.state_dir, user) if self.state_dir
                         else (os.getuid(), set(os.getgroups())))
        self._reach: dict = {}
        if self.to is None:
            if not roots:
                raise RestoreError("an in-place restore needs the roots (--root or --unit)")
            if not self.state_dir:
                raise RestoreError("an in-place restore needs the state directory (--state)")
            for r in roots:
                if under(self.state_dir, r.path):
                    raise RestoreError(f"the state directory {self.state_dir} is under the root {r.label}: "
                                       "what is moved aside there would be sent")
        else:
            for r in roots:
                if under(self.to, r.path):
                    raise RestoreError(f"--to {self.to} is under the root {r.label}")

    # ---- choosing the snapshot ----

    def pick(self, date: str = "latest") -> dict:
        listing = self.api.snapshots()
        snaps = [s for s in listing.get("snapshots") or [] if isinstance(s, dict)]
        if not snaps:
            raise RestoreError("this rover has no readable snapshot")
        if date == "latest":
            latest = max(snaps, key=lambda s: str(s.get("date")))
            newer = [d for d in listing.get("unreadable") or []
                     if isinstance(d, str) and DATE_RE.fullmatch(d) and d > str(latest.get("date"))]
            if newer:
                # A pointer that could not be read now (a throttled read) may
                # be today's: never fall back to an older day unasked.
                raise RestoreError(f"the newest snapshot ({max(newer)}) could not be read; list again, "
                                   f"or pass --snapshot {latest.get('date')}")
            fuller = [s for s in snaps if _int(s.get("files")) and s["files"] > 0]
            if latest.get("files") == 0 and fuller:
                # A board that backed up empty (a new one started before its
                # restore, or one wiped while the uploader ran) made today's.
                best = max(fuller, key=lambda s: str(s.get("date")))
                raise RestoreError(f"the latest snapshot ({latest.get('date')}) names no files, while "
                                   f"{best.get('date')} names {best.get('files')}: pass --snapshot")
            return latest
        for s in snaps:
            if s.get("date") == date:
                return s
        raise RestoreError(f"no snapshot dated {date}; kept: {', '.join(str(s.get('date')) for s in snaps)}")

    def manifest(self, ptr: dict) -> tuple:
        sha, size = ptr.get("manifest_sha256"), ptr.get("manifest_size")
        if not isinstance(sha, str) or not _int(size) or not 0 < size <= MAX_MANIFEST_GZ:
            raise RestoreError("the snapshot names no manifest")
        url = self.api.fetch([sha])[sha]
        buf = io.BytesIO()
        try:
            download(url, sha, size, buf)
        except BadBlob as e:
            raise RestoreError(f"the manifest is not its bytes: {e}") from None
        except RestoreError as e:
            if " 404 " in f" {e} ":
                raise RestoreError("the snapshot's manifest is not stored (a forget may be rewriting it: "
                                   "list again in a few minutes)") from None
            raise
        return parse_manifest(buf.getvalue())

    # ---- mapping ----

    def target(self, e: Entry) -> Optional[Target]:
        label, rest = e.remote.split("/", 1)
        parts = rest.split("/")
        root = self.by_label.get(label)
        name = local_name(parts[-1], bool(root and root.dotfiles))
        if name is None:
            raise ValueError(f"{e.remote}: a name the uploader could not have sent from that root")
        if root is not None and root.only and not fnmatch.fnmatchcase(
                name if len(parts) == 1 else parts[0], root.only):
            raise ValueError(f"{e.remote}: outside the root's only={root.only}")
        if root is not None and root.skips(name if len(parts) == 1 else parts[0]):
            # 3.380.E: an older snapshot may name a file the uploader now
            # leaves out (the open hw-metrics day); never written over.
            raise ValueError(f"{e.remote}: a name the root skips")
        if self.to is not None:
            base = os.path.join(self.to, label)
        elif root is None:
            return None
        else:
            base = root.path
        rel = os.path.join(*parts[:-1], name) if len(parts) > 1 else name
        return Target(e, os.path.join(base, rel), base, rel, label)

    def owner(self, path: str) -> tuple:
        d = os.path.dirname(path)
        if d not in self._owners:
            self._owners[d] = owner_of(d)
        return self._owners[d]

    def _chown(self, path: str, ids: tuple, fd: Optional[int] = None) -> None:
        if not self.as_root:
            return
        if fd is not None:
            os.fchown(fd, *ids)
        else:
            os.chown(path, *ids, follow_symlinks=False)

    # ---- moving aside: the only way a local file leaves its place ----

    def aside(self) -> str:
        if self.aside_dir is None:
            day = datetime.datetime.fromtimestamp(self.clock(), datetime.timezone.utc).strftime("%Y-%m-%d")
            self.aside_dir = os.path.join(self.state_dir, ASIDE_PREFIX + day)
        return self.aside_dir

    def move_aside(self, path: str, rel: str, count: bool = True) -> str:
        """Move `path` (a file, a link, a directory) to the aside directory
        at `rel`, under a new name if one is there. Across file systems: a
        copy, flushed, then the original removed, so a crash between leaves
        two copies, never none."""
        top = self.aside()
        dst = os.path.join(top, rel)
        self._dirs(top, os.path.dirname(rel), owner=owner_of(self.state_dir), aside_ok=True)
        cand, n = dst, 0
        while os.path.lexists(cand):
            n += 1
            cand = f"{dst}.{n}"
        try:
            os.rename(path, cand)
        except OSError as e:
            if e.errno != errno.EXDEV:
                raise
            st = os.lstat(path)
            if stat.S_ISDIR(st.st_mode):
                shutil.copytree(path, cand, symlinks=True, copy_function=_copy_flushed)
                for dp, _, _ in os.walk(cand):
                    _fsync_dir(dp)
            elif stat.S_ISLNK(st.st_mode):
                os.symlink(os.readlink(path), cand)
            else:
                _copy_flushed(path, cand)
            _fsync_dir(os.path.dirname(cand))          # the copy on disk before the original goes
            if stat.S_ISDIR(st.st_mode):
                shutil.rmtree(path)
            else:
                os.unlink(path)
        if count:
            with self.lock:
                self.report["aside"] += 1
        return cand

    def ensure_dir(self, path: str, owner: Optional[tuple] = None) -> None:
        """`path` and any missing parent, each new one owned as its nearest
        existing directory (or `owner`), so a state directory or a root made
        by a restore run as root still belongs to the picar user."""
        missing, p = [], os.path.abspath(path)
        while not os.path.isdir(p):
            missing.append(p)
            parent = os.path.dirname(p)
            if parent == p:
                break
            p = parent
        for d in reversed(missing):
            ids = owner or owner_of(d)
            try:
                os.mkdir(d, 0o755)
            except FileExistsError:
                continue
            self._chown(d, ids)

    def in_the_way(self, path: str, t: Optional[Target] = None) -> None:
        """Something at `path` that is not the snapshot's: moved aside in
        place; in a --to directory nothing but this restore writes, so stop."""
        if self.to is not None:
            raise RestoreError(f"{path} is in the way in the --to directory")
        self.move_aside(path, self._aside_rel(path))

    def _dirs(self, base: str, rel_dir: str, owner: Optional[tuple] = None, aside_ok: bool = False) -> None:
        """Make `base/rel_dir` a real directory chain, never through a link: a
        component that is a file or a symlink is moved aside first (it is
        not the snapshot's). `base` itself may be a link (a root on another
        disk)."""
        self.ensure_dir(base, owner)
        p = base
        for comp in [c for c in rel_dir.split(os.sep) if c]:
            p = os.path.join(p, comp)
            try:
                st = os.lstat(p)
            except FileNotFoundError:
                ids = owner or owner_of(p)
                try:
                    os.mkdir(p, 0o755)
                except FileExistsError:
                    continue
                self._chown(p, ids)
                continue
            if stat.S_ISDIR(st.st_mode):
                continue
            if aside_ok:
                raise RestoreError(f"{p} is in the way in the aside directory")
            self.in_the_way(p)
            ids = owner or owner_of(p)
            os.mkdir(p, 0o755)
            self._chown(p, ids)

    def _aside_rel(self, path: str) -> str:
        for r in self.roots:
            if under(path, r.path) and os.path.realpath(path) != os.path.realpath(r.path):
                return os.path.join(r.label, os.path.relpath(path, r.path))
        return os.path.join("other", path.lstrip(os.sep))

    # ---- the files ----

    def holds(self, t: Target) -> bool:
        """The target already holds the snapshot's bytes (its mode and mtime
        then set). Only a regular file is read, never through a link."""
        try:
            st = os.lstat(t.path)
        except FileNotFoundError:
            return False
        if not stat.S_ISREG(st.st_mode) or st.st_size != t.entry.size:
            return False
        root = self.by_label.get(t.label)
        try:
            if bk.sha256_of(t.path) != t.entry.sha:
                return False
            if root is not None and root.nosecrets:
                bk.sha256_of(t.path, refuse_secrets=True)
        except OSError:
            return False
        except ValueError as err:
            raise RulesSkip(f"the {root.label} root refuses it: {err}") from None
        if self.as_root and (st.st_uid, st.st_gid) != self.owner(t.path):
            os.chown(t.path, *self.owner(t.path), follow_symlinks=False)
        if stat.S_IMODE(st.st_mode) != t.entry.mode & NO_SETID:
            os.chmod(t.path, t.entry.mode & NO_SETID)  # a regular file (lstat above), never a link
        if st.st_mtime_ns != t.entry.mtime_ns:
            os.utime(t.path, ns=(t.entry.mtime_ns, t.entry.mtime_ns))
        return True

    def sendable(self, root, local: str, st) -> bool:
        """Could a snapshot have named this file? A file the uploader refuses
        (over 5 GB, unreadable, or in a `nosecrets` root holding a secret: a
        unit with its token) is never in one, so it is no extra and stays."""
        if st.st_size > bk.MAX_SIZE or not self.uploader_reads(st) or not self.uploader_reaches(root, local):
            return False
        if root.nosecrets:                             # the only reason to read it
            try:
                bk.sha256_of(local, refuse_secrets=True)
            except (OSError, ValueError):
                return False
        return True

    def uploader_reaches(self, root, local: str) -> bool:
        """Can the uploader's user list and enter every directory from the
        root down to `local`'s? A file in a directory it cannot enter was
        never in a snapshot (review of I)."""
        d = os.path.dirname(local)
        chain = []
        while True:
            chain.append(d)
            if os.path.realpath(d) == os.path.realpath(root.path) or os.path.dirname(d) == d:
                break
            d = os.path.dirname(d)
        for d in chain:
            if d not in self._reach:
                try:
                    st = os.stat(d)
                    self._reach[d] = self._may(st, stat.S_IRUSR | stat.S_IXUSR, stat.S_IRGRP | stat.S_IXGRP,
                                               stat.S_IROTH | stat.S_IXOTH)
                except OSError:
                    self._reach[d] = False
            if not self._reach[d]:
                return False
        return True

    def _may(self, st, u: int, g: int, o: int) -> bool:
        uid, groups = self.uploader
        if uid == 0:
            return True
        if st.st_uid == uid:
            return st.st_mode & u == u
        if st.st_gid in groups:
            return st.st_mode & g == g
        return st.st_mode & o == o

    def uploader_reads(self, st) -> bool:
        """May the uploader's user (the state directory's owner: picar) read
        a file with this lstat? Judged by the mode bits, since the restore
        runs as root and reads everything (review of I)."""
        return self._may(st, stat.S_IRUSR, stat.S_IRGRP, stat.S_IROTH)

    def parts_dir(self, base: str) -> str:
        return os.path.join(self.to if self.to else base, PARTS)

    def make_parts(self, base: str) -> None:
        """The parts directory, a real one: a link or a file there is moved
        aside first, so no part is written through it."""
        d = self.parts_dir(base)
        if os.path.lexists(d) and (os.path.islink(d) or not os.path.isdir(d)):
            self.in_the_way(d)
        self.ensure_dir(d)

    def write(self, t: Target, urls: Optional["Urls"] = None, url: Optional[str] = None) -> None:
        """Fetch one file into the parts directory, check it, give it its
        mode, mtime and owner, then rename it into place (the old file, if
        any, moved aside first). BadBlob leaves the target as it was. A URL
        older than URL_FRESH_S (it lives 900 s, and a batch can wait behind
        large files) is asked for again first."""
        e = t.entry
        if urls is not None:
            url = urls.get(e.sha)
        fd, part = tempfile.mkstemp(dir=self.parts_dir(t.base), prefix="part-")
        try:
            with os.fdopen(fd, "wb") as f:
                download(url, e.sha, e.size, f)
                f.flush()
                self._chown(part, self.owner(t.path), fd=f.fileno())
                os.fchmod(f.fileno(), e.mode & NO_SETID)
                os.fsync(f.fileno())
            root = self.by_label.get(t.label)
            if root is not None and root.nosecrets:
                try:
                    bk.sha256_of(part, refuse_secrets=True)
                except ValueError as err:
                    raise RulesSkip(f"the {root.label} root refuses it: {err}") from None
            os.utime(part, ns=(e.mtime_ns, e.mtime_ns))
            try:
                st = os.lstat(t.path)
            except FileNotFoundError:
                st = None
            if st is not None:
                self.in_the_way(t.path)
            os.replace(part, t.path)
        except BaseException:
            try:
                os.unlink(part)
            except OSError:
                pass
            raise

    def clear_parts(self, bases) -> None:
        """Our own half-fetched parts from a run that was killed: deleted (they
        were never anyone's file), then the directory."""
        for base in bases:
            d = self.parts_dir(base)
            if os.path.islink(d) or (os.path.lexists(d) and not os.path.isdir(d)):
                continue                               # never followed or listed; make_parts moves it aside
            try:
                names = os.listdir(d)
            except FileNotFoundError:
                continue
            for n in names:
                p = os.path.join(d, n)
                if n.startswith("part-") and not os.path.islink(p) and os.path.isfile(p):
                    os.unlink(p)
            try:
                os.rmdir(d)
            except OSError:
                pass

    # ---- the whole run ----

    def run(self, date: str = "latest") -> int:
        phase("list")
        ptr = self.pick(date)
        unsent = ptr.get("unsent") if isinstance(ptr.get("unsent"), dict) else {}
        say(f"snapshot {ptr.get('date')}: {ptr.get('files')} files, {ptr.get('bytes')} bytes, "
            f"{ptr.get('archived') or 0} archived, {unsent.get('files', 0)} not yet sent then" +
            (f", {ptr.get('forgotten')} taken out by a forget" if ptr.get("forgotten") else ""))
        phase("manifest")
        header, entries = self.manifest(ptr)
        names = {e.remote for e in entries}
        if self.to is not None:
            self._claim_to(ptr)

        phase("plan")
        todo, skipped, no_root = [], [], []
        for e in entries:
            try:
                t = self.target(e)
            except ValueError as err:
                say(f"SKIPPED {err}")
                self.ruled.add(e.remote)
                continue
            if t is None:
                no_root.append(e)
                continue
            if e.archived and not self.archived:
                skipped.append((e, t))
                continue
            todo.append(t)
        self.report["archived_skipped"] = len(skipped)
        self.report["no_root"] = len(no_root)
        bases = sorted({t.base for t in todo} | ({r.path for r in self.roots} if self.to is None else set()))
        self.clear_parts(bases)
        for t in todo:
            self._dirs(t.base, os.path.dirname(t.rel))
            try:
                st = os.lstat(t.path)
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(st.st_mode):           # a directory or a link where a file goes
                self.in_the_way(t.path)
        for base in sorted({t.base for t in todo}):
            self.make_parts(base)

        phase("fetch")
        need = []
        for t in todo:
            try:
                kept = self.holds(t)
            except RulesSkip as err:
                say(f"SKIPPED {t.entry.remote}: {err}; the local file is kept")
                self.ruled.add(t.entry.remote)
                continue
            if kept:
                self.report["kept"] += 1
            else:
                need.append(t)
        by_sha: dict = {}
        for t in need:
            by_sha.setdefault(t.entry.sha, []).append(t)
        shas = list(by_sha)
        with concurrent.futures.ThreadPoolExecutor(self.workers) as ex:
            for i in range(0, len(shas), BATCH):
                urls = Urls(self.api, shas[i:i + BATCH])
                jobs = {ex.submit(self.write, t, urls): t for s in shas[i:i + BATCH] for t in by_sha[s]}
                for fut in concurrent.futures.as_completed(jobs):
                    t = jobs[fut]
                    try:
                        fut.result()
                        self.report["written"] += 1
                    except RulesSkip as err:
                        self.ruled.add(t.entry.remote)
                        say(f"SKIPPED {t.entry.remote}: {err}; its target is left as it was")
                    except BadBlob as err:
                        self.report["refused"].append((t.entry.remote, str(err)))
                        say(f"REFUSED {t.entry.remote}: {err}; its target is left as it was")
                    except (RestoreError, OSError) as err:
                        self.report["failed"].append((t.entry.remote, str(err)))
                        say(f"FAILED {t.entry.remote}: {err}")
        self.clear_parts(bases)
        if self.report["refused"] or self.report["failed"]:
            self._summary(header, ptr)
            say("not finished: run it again once the cause is fixed; nothing was deleted")
            return FAILED

        if self.to is None:
            phase("aside")
            for r in self.roots:
                if not os.path.isdir(r.path):
                    continue
                extras = [(local, remote) for local, remote, st in bk.walk(r)
                          if remote not in names and self.sendable(r, local, st)]
                for local, _ in extras:
                    self.move_aside(local, os.path.join(r.label, os.path.relpath(local, r.path)))
            phase("ledger")
            self.rebuild_ledger([t for t in todo if t.entry.remote not in self.ruled], skipped,
                                no_root + [e for e in entries if e.remote in self.ruled])
        else:
            os.unlink(os.path.join(self.to, MARKER))
        phase("done")
        self._summary(header, ptr)
        return PARTIAL if (no_root and self.to is None) or self.ruled else OK

    def _claim_to(self, ptr: dict) -> None:
        """A --to directory is empty, or holds a run of this same snapshot
        that was cut short (its marker)."""
        mark = {"date": ptr.get("date"), "manifest_sha256": ptr.get("manifest_sha256")}
        os.makedirs(self.to, exist_ok=True)
        names = set(os.listdir(self.to))
        mp = os.path.join(self.to, MARKER)
        if names:
            try:
                with open(mp) as f:
                    if json.load(f) == mark:
                        return
            except (OSError, ValueError):
                pass
            raise RestoreError(f"--to {self.to} is not empty, and not a cut-short restore of this snapshot")
        bk.write_atomic(mp, mark)

    def scan_path(self, t: Target) -> str:
        """The target as the uploader's scan names it (its root's path in the
        unit's namespace: `/srv/picar-maps/...`, not the volume's host path)."""
        return os.path.join(self.scan[t.label], t.rel)

    def rebuild_ledger(self, todo: list, skipped: list, no_root: list) -> None:
        """The uploader's ledger from the manifest: written in a temporary file,
        then the old ledger moved aside and the new one renamed into place."""
        ids = owner_of(self.state_dir)
        self.ensure_dir(self.state_dir, ids)
        final = os.path.join(self.state_dir, LEDGER)
        tmp = final + ".restore"
        for p in (tmp, tmp + "-wal", tmp + "-shm"):
            try:
                os.unlink(p)                           # our own, from a run that was killed
            except FileNotFoundError:
                pass
        now = self.clock()
        led = bk.Ledger(tmp, clock=self.clock)
        rows = []
        for t in todo:
            e = t.entry
            rows.append((e.remote, self.scan_path(t), e.size, e.mtime_ns, e.sha, bk.SENT, now,
                         e.mode & NO_SETID, None))
        for e, t in skipped:
            rows.append((e.remote, self.scan_path(t), e.size, e.mtime_ns, e.sha, bk.ARCHIVED, now,
                         e.mode & NO_SETID, now))
        for e in no_root:
            # No root for it on this board: kept `archived`, so the next
            # snapshot still names it and the cloud copy outlives this one.
            rows.append((e.remote, "", e.size, e.mtime_ns, e.sha, bk.ARCHIVED, now, e.mode & NO_SETID, now))
        led.db.executemany("""INSERT INTO files (remote, local, size, mtime_ns, sha256, state, reason, tries,
            sent_at, mode, sent_sha, sent_size, sent_mtime_ns, sent_mode, archived_at)
            VALUES (?1, ?2, ?3, ?4, ?5, ?6, NULL, 0, ?7, ?8, ?5, ?3, ?4, ?8, ?9)""", rows)
        led.db.commit()
        led.db.execute("PRAGMA journal_mode=DELETE")   # one file to rename; the uploader sets WAL again
        led.db.close()
        if self.as_root:
            os.chown(tmp, *ids)
        for suffix in ("", "-wal", "-shm"):
            if os.path.lexists(final + suffix):
                self.move_aside(final + suffix, os.path.join("board-backup", LEDGER + suffix), count=False)
        os.replace(tmp, final)

    def _summary(self, header: dict, ptr: dict) -> None:
        r = self.report
        say(f"{r['written']} written, {r['kept']} already in place, {r['aside']} moved aside"
            + (f" (to {self.aside_dir})" if self.aside_dir else "")
            + f", {r['archived_skipped']} archived and not fetched (--archived fetches them)"
            + (f", {len(r['refused'])} refused, {len(r['failed'])} failed" if r["refused"] or r["failed"] else ""))
        if self.ruled:
            say(f"{len(self.ruled)} files skipped by their root's rules (only=, skip=, nosecrets, a name it cannot hold)"
                + ("; kept archived in the ledger, so the next snapshot still names them" if self.to is None else ""))
        if r["no_root"]:
            say(f"{r['no_root']} files have no root on this board; "
                "kept archived in the ledger, so the next snapshot still names them")
        snap_git = header.get("git")
        here = self.git(self.worktree) if self.worktree else None
        verdict = "unknown" if not snap_git or not here else ("matches" if snap_git == here else "DIFFERS")
        say(f"git: snapshot {snap_git or '-'}, worktree {here or '-'}: {verdict} (this tool checks out nothing)")


# ---------- the installed unit and the services ----------

def unit_settings(path: str) -> dict:
    """What the installed `picar-backup` unit, and its drop-ins, pass the
    uploader: roots (bind mounts translated back to the host's paths),
    state, api, rover token and worktree. {} when there is no unit."""
    texts = []
    try:
        with open(path) as f:
            texts.append(f.read())
    except OSError:
        return {}
    d = path + ".d"
    try:
        for n in sorted(os.listdir(d)):
            if n.endswith(".conf"):
                with open(os.path.join(d, n)) as f:
                    texts.append(f.read())
    except OSError:
        pass
    binds, execs, extra, user = {}, [], [], None
    for text in texts:
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line[0] in "#;" or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().replace("%%", "%")
            if key in ("BindReadOnlyPaths", "BindPaths"):
                for item in value.split():
                    src, _, dst = item.lstrip("-").partition(":")
                    binds[dst.split(":", 1)[0] or src] = src
            elif key == "ExecStart" and value:
                execs.append(value)
            elif key == "User":
                user = value
            elif key == "Environment":
                for item in shlex.split(value):
                    if item.startswith("BACKUP_ROOTS="):
                        extra = item[len("BACKUP_ROOTS="):].split()
    if not execs:
        return {}
    ap = argparse.ArgumentParser(add_help=False)
    for flag in ("--state", "--api", "--rover-token", "--worktree"):
        ap.add_argument(flag)
    ap.add_argument("--root", action="append", default=[])
    a, _ = ap.parse_known_args(shlex.split(execs[-1]))
    roots, scan = [], {}
    for spec in a.root + extra:
        label, _, rest = spec.partition("=")
        p, sep, opts = rest.partition(":")
        scan[label] = p                                # the path the uploader scans, in its namespace
        for dst, src in binds.items():
            if p == dst or p.startswith(dst.rstrip("/") + "/"):
                p = src + p[len(dst):]
                break
        roots.append(f"{label}={p}{sep}{opts}")
    return {"roots": roots, "scan": scan, "user": user, "state": a.state, "api": a.api, "rover_token": a.rover_token,
            "worktree": a.worktree}


def scan_for(roots: list, u: dict) -> dict:
    """label -> the uploader's own path for each root whose path is the
    unit's (translated) one, so `--root` keeps the bind mount's mapping."""
    unit_paths = {}
    for spec in u.get("roots") or []:
        try:
            r = bk.Root(spec)
        except ValueError:
            continue
        if r.label in (u.get("scan") or {}):
            unit_paths[(r.label, r.path)] = u["scan"][r.label]
    return {r.label: unit_paths[(r.label, r.path)] for r in roots if (r.label, r.path) in unit_paths}


def services_stopped(run: Callable = subprocess.run) -> Optional[str]:
    """None when `picar-stack`, `picar-backup` and the ROS container are all
    stopped; else why the restore may not run (one running, or no way to tell)."""
    for unit in SERVICES:
        try:
            r = run(["systemctl", "is-active", "--quiet", unit], capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError) as e:
            return f"cannot tell whether {unit} is running ({type(e).__name__})"
        if r.returncode == 0:
            return f"{unit} is running: sudo systemctl stop {unit}"
    try:
        r = run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True, timeout=30)
    except FileNotFoundError:
        return None                                    # no docker: no ROS container
    except (OSError, subprocess.SubprocessError) as e:
        return f"cannot tell whether the ROS container is running ({type(e).__name__})"
    if r.returncode != 0:
        return f"cannot tell whether the ROS container is running: docker ps exited {r.returncode}"
    running = [n for n in (r.stdout or "").split() if n == ROS_CONTAINER or n.startswith(ROS_CONTAINER + "-")]
    if running:
        return f"the ROS container is running: docker stop {' '.join(running)}"
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--list", action="store_true", help="list the kept snapshots and exit")
    ap.add_argument("--snapshot", default="latest", help="YYYY-MM-DD, or latest")
    ap.add_argument("--to", help="restore into this empty directory instead of the roots")
    ap.add_argument("--archived", action="store_true", help="also fetch files the board freed (3.380.F)")
    ap.add_argument("--unit", default=UNIT, help="the installed picar-backup unit to read the settings from")
    ap.add_argument("--root", action="append", default=[], help="LABEL=PATH[:opts], as backup.py; replaces the unit's")
    ap.add_argument("--state", help="the uploader's state directory (the ledger, the aside directory)")
    ap.add_argument("--api", help="the walks API's board-backup base URL")
    ap.add_argument("--rover-token", help=f"a file holding ROVER_TOKEN (default the unit's, else {ROVER_TOKEN_FILE})")
    ap.add_argument("--admin", action="store_true",
                    help=f"read any rover's backup with the owner's admin secret ({ADMIN_ENV}, or a prompt)")
    ap.add_argument("--rover", help="with --admin: the rover whose backup to restore")
    ap.add_argument("--worktree", help="the service worktree whose git revision is compared")
    ap.add_argument("--workers", type=int, default=WORKERS)
    ap.add_argument("--no-service-check", action="store_true",
                    help="skip the check that picar-stack, picar-backup and the ROS container are stopped "
                         "(a tree no service writes: a spare disk, the tests)")
    a = ap.parse_args(argv)
    u = unit_settings(a.unit)
    api_url = a.api or u.get("api")
    if not api_url:
        ap.error("--api is required (no installed unit names it)")
    try:
        roots = [bk.Root(s) for s in (a.root or u.get("roots") or [])]
    except ValueError as e:
        ap.error(str(e))
    if len({r.label for r in roots}) != len(roots):
        ap.error("each --root label once")
    if a.admin:
        secret = os.environ.get(ADMIN_ENV) or (getpass.getpass("admin secret: ") if sys.stdin.isatty() else "")
        if not secret:
            ap.error(f"--admin needs {ADMIN_ENV} or a terminal to type it at")
        token, admin = None, secret
    else:
        path = a.rover_token or u.get("rover_token") or ROVER_TOKEN_FILE
        token, admin = bk.read_token(path), None
        if not token:
            ap.error(f"no ROVER_TOKEN in {path} (tools/fleet/fleet.py enrol, or --admin --rover ID)")
    try:
        api = Api(api_url, token=token, admin=admin, rover=a.rover)
        if a.list:
            listing = api.snapshots()
            for s in listing.get("snapshots") or []:
                print(f"{s.get('date')}  {s.get('files')} files  {s.get('bytes')} bytes  "
                      f"{s.get('archived') or 0} archived  git {s.get('git') or '-'}"
                      + (f"  {s.get('forgotten')} forgotten" if s.get("forgotten") else ""))
            for d in listing.get("unreadable") or []:
                print(f"{d}  unreadable")
            return OK
        if not a.to and not a.no_service_check:
            why = services_stopped()
            if why:
                say(f"not started: {why}")
                return FAILED
        if a.to and not roots:
            say("no roots known: a dot-file of a `dotfiles` root keeps the name it was sent as (_x, not .x)")
        r = Restore(api, roots, state_dir=a.state or u.get("state"), to=a.to, archived=a.archived,
                    workers=a.workers, worktree=a.worktree or u.get("worktree"),
                    scan=scan_for(roots, u), user=u.get("user"))
        return r.run(a.snapshot)
    except RestoreError as e:
        say(f"stopped: {e}")
        return FAILED


if __name__ == "__main__":
    sys.exit(main())
