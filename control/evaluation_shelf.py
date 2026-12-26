# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluation_shelf.py

Read-only access to the evaluation media kept beside the recorded walks
(3.330): every object under the recordings bucket's `evaluations/` prefix,
listed for the Lab console's Evaluations tab and opened through a fresh,
short-lived link each time, so the bucket stays private.

## Why not a WalkStore method

`control/walk_store.py`'s store is container-shaped: walks are one level
under `recording_prefix`, and it refuses a slash in any name. Evaluation
media is a SIBLING prefix (`evaluations/`, as `exports/` is) with folders
inside folders (`evaluations/mujoco-3329/videos/drake/board.mp4`). Bending
the walk store to that would loosen the guard that keeps walk names flat.
This module checks its own keys instead (`check_key`).

## Backends

Picked by the same `recording_backend` as the walk store, with no config
key of its own:
* `s3`: `evaluations/` at the root of `recording_bucket`.
* `local`: the directory named by the `EVALUATIONS_DIR` environment
  variable (it holds `evaluations/`), and nothing when it is unset. Never a
  default path: beside `recording_dir` on a checkout is the repo's own
  `evaluations/` tree, which a dev server (no secret) would then serve to
  anyone who can reach it (the Thermos pass, 3.330).

Nothing here writes or deletes: evaluations put their media in the bucket
themselves (3.329 K8), and this is only the way back to it.
"""

from __future__ import annotations

import os
import re
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

PREFIX = "evaluations"
MAX_OBJECTS = 5000       # the newest this many are listed
MAX_SCAN = 100000        # keys read before a listing gives up on the rest
MAX_KEY_CHARS = 512
MAX_DEPTH = 8            # segments, the prefix included
URL_EXPIRES_S = 900
# 3.395: the whole S3 listing, across pages. The HTTP API in front of the walks
# Lambda cuts a request at 30 s; one stalled page alone can take 39 to 45 s.
LIST_DEADLINE_S = 20.0
SEGMENT = re.compile(r"^[A-Za-z0-9._-]+$")

# What a link is served as, by extension. A type not here is downloaded
# (`attachment`) rather than guessed at.
CONTENT_TYPES = {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp", ".svg": "image/svg+xml",
    ".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8",
    ".json": "application/json", ".jsonl": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8", ".txt": "text/plain; charset=utf-8",
    ".csv": "text/plain; charset=utf-8", ".log": "text/plain; charset=utf-8",
    ".pdf": "application/pdf",
}
KINDS = {"video/": "video", "image/": "image", "text/html": "page",
         "application/pdf": "page"}


class EvaluationShelfError(Exception):
    """A backend that cannot serve the request (the routes answer 503)."""


class BadKeyError(EvaluationShelfError):
    """A key that names nothing on the shelf (the routes answer 400)."""


def content_type(key: str) -> Optional[str]:
    return CONTENT_TYPES.get(os.path.splitext(key)[1].lower())


def kind(key: str) -> str:
    """`video`, `image`, `page` (HTML), `text` or `file`: how the tab offers it."""
    ct = content_type(key) or ""
    for start, name in KINDS.items():
        if ct.startswith(start):
            return name
    return "text" if ct.startswith(("text/", "application/json")) else "file"


def check_key(key: str) -> str:
    """The key, if it names an object on the shelf; else EvaluationShelfError.

    Checked before any backend is touched: inside `evaluations/`, every
    segment of `[A-Za-z0-9._-]` and not `.` or `..`, no empty segment (so no
    leading, trailing or doubled slash), at most MAX_DEPTH deep and
    MAX_KEY_CHARS long."""
    if not isinstance(key, str) or not key or len(key) > MAX_KEY_CHARS:
        raise BadKeyError("Bad key.")
    parts = key.split("/")
    if parts[0] != PREFIX or len(parts) < 2 or len(parts) > MAX_DEPTH:
        raise BadKeyError("Bad key.")
    for p in parts[1:]:
        if not SEGMENT.match(p) or p in (".", ".."):
            raise BadKeyError("Bad key.")
    return key


def _entry(key: str, size: int, modified: Optional[float]) -> dict:
    folder, _, name = key.rpartition("/")
    return {"key": key, "folder": folder, "name": name, "size": size,
            "modified": modified, "kind": kind(key)}


def _finish(found: list, skipped: int, scanned_all: bool, location: str) -> dict:
    """The newest MAX_OBJECTS of what was found (by modified time, then key),
    so a cap never hides the latest evaluation behind older ones that sort
    first; `skipped` counts keys check_key() refused, which the tab shows."""
    found.sort(key=lambda o: (-(o["modified"] or 0), o["key"]))
    truncated = len(found) > MAX_OBJECTS or not scanned_all
    return {"objects": found[:MAX_OBJECTS], "truncated": truncated,
            "skipped": skipped, "location": location}


class EvaluationShelf(ABC):
    @abstractmethod
    def list(self) -> dict:
        """{"objects": [entry...], "truncated": bool, "skipped": int,
        "location": str}: the newest MAX_OBJECTS objects, newest first."""

    @abstractmethod
    def url(self, key: str) -> str:
        """A link that fetches one listed object."""


class _Flight:
    """One S3 listing: what its worker has read, and the answer its callers
    share (3.407)."""

    def __init__(self, until: float):
        self.until = until                # monotonic: the listing's deadline
        self.stop, self.done = threading.Event(), threading.Event()
        self.found: list = []
        self.skipped, self.pages, self.scanned_all = 0, 0, False
        self.error: Optional[Exception] = None
        self.cut = False                  # the worker stopped at `until`, pages unread
        self.answer: Optional[tuple] = None


class S3EvaluationShelf(EvaluationShelf):
    def __init__(self, bucket: str, client=None, deadline_s: float = LIST_DEADLINE_S):
        if not bucket:
            raise EvaluationShelfError("S3EvaluationShelf needs a bucket name.")
        self.bucket = bucket
        self._client = client
        self.deadline_s = deadline_s
        self._lock = threading.Lock()     # guards the flight and the client
        self._flight: Optional[_Flight] = None

    @property
    def client(self):
        if self._client is None:
            with self._lock:              # two first callers build one client
                if self._client is None:
                    from control.walk_store import make_s3_client

                    # bounded: 3 s connect, 10 s read, 3 tries (3.389).
                    # s3v4 by name (3.407): a default client can presign SigV2.
                    self._client = make_s3_client({"signature_version": "s3v4"})
        return self._client

    def list(self) -> dict:
        """Pages are read on a worker thread and a caller waits at most
        `deadline_s` (3.395). A blocked boto call cannot be interrupted, so
        at the deadline the caller takes what whole pages were read
        (`truncated` and `deadline_hit` true), or raises EvaluationShelfError
        when there are none; the worker asks for no further page and ends
        after its current call.

        One worker at a time (3.407): a call made while a listing is in
        flight waits for it and shares its answer. One made after that
        listing's deadline, its worker still blocked, waits for the worker to
        end and then lists afresh. A listing has its own `deadline_s` from
        when it starts; a caller whose time ends sooner takes what has been
        read without stopping it. Nothing is kept once the worker has
        ended."""
        until = time.monotonic() + self.deadline_s
        while True:
            with self._lock:
                flight = self._flight
                if flight is None or flight.done.is_set():
                    flight = self._start()
                expired = not flight.done.is_set() and time.monotonic() >= flight.until
            if not expired:
                break
            if not flight.done.wait(max(0.0, until - time.monotonic())):
                break                     # still blocked: that listing's answer
        flight.done.wait(max(0.0, min(until, flight.until) - time.monotonic()))
        out, error = self._answer(flight)
        if error is not None:
            # A new instance per caller: threads must not share a traceback.
            raise EvaluationShelfError(str(error)) from error
        return dict(out)

    def _start(self) -> "_Flight":
        """A new listing and its worker. Called with the lock held."""
        flight = _Flight(time.monotonic() + self.deadline_s)
        threading.Thread(target=self._read_pages, args=(flight,), daemon=True,
                         name="evaluation-shelf-list").start()
        self._flight = flight             # only once a worker is there to end it
        return flight

    def _read_pages(self, flight: "_Flight") -> None:
        found, skipped, scanned, token = [], 0, 0, None
        try:
            while scanned < MAX_SCAN and not flight.stop.is_set():
                if time.monotonic() >= flight.until:
                    flight.cut = True     # 3.395, even with no caller left to say stop
                    break
                kwargs = {"Bucket": self.bucket, "Prefix": PREFIX + "/"}
                if token:
                    kwargs["ContinuationToken"] = token
                page = self.client.list_objects_v2(**kwargs)
                for o in page.get("Contents", []):
                    scanned += 1
                    key = o["Key"]
                    if key.endswith("/"):
                        continue          # a console-made "folder" marker
                    try:
                        check_key(key)
                    except EvaluationShelfError:
                        skipped += 1      # an odd name: counted, not offered
                        continue
                    lm = o.get("LastModified")
                    found.append(_entry(key, int(o.get("Size", 0)),
                                        lm.timestamp() if hasattr(lm, "timestamp") else None))
                token = page.get("NextContinuationToken")
                finished = not page.get("IsTruncated") or not token
                with self._lock:
                    flight.found, flight.skipped = list(found), skipped
                    flight.pages += 1
                    flight.scanned_all = finished
                if finished:
                    break
        except EvaluationShelfError as e:
            flight.error = e
        except Exception as e:            # botocore: AccessDenied, throttling, no bucket
            flight.error = EvaluationShelfError(f"S3 listing failed: {type(e).__name__}")
            flight.error.__cause__ = e
        finally:
            flight.done.set()

    def _answer(self, flight: "_Flight") -> tuple:
        """(listing, error) for one flight. Once the worker has ended or the
        flight's deadline has passed, it is worked out once, for every caller,
        and the worker is told to stop. A caller out of time before that gets
        a snapshot of its own and leaves the flight running."""
        with self._lock:
            if flight.answer is not None:
                return flight.answer
            # A worker that ended just after the wait still counts; one that
            # gave up at the deadline with pages unread does not.
            ended = flight.done.is_set()
            in_time = ended and not flight.cut
            final = ended or time.monotonic() >= flight.until
            if in_time and flight.error is not None:
                answer = (None, flight.error)
            elif not in_time and flight.pages == 0:
                answer = (None, EvaluationShelfError(
                    f"S3 listing timed out after {self.deadline_s:g} s"))
            else:
                out = _finish(list(flight.found), flight.skipped,
                              in_time and flight.scanned_all,
                              f"s3://{self.bucket}/{PREFIX}/")
                out["deadline_hit"] = not in_time
                answer = (out, None)
            if final:
                flight.stop.set()
                flight.answer = answer
            return answer

    def url(self, key: str) -> str:
        check_key(key)
        params = {"Bucket": self.bucket, "Key": key}
        ct = content_type(key)
        if ct:
            params["ResponseContentType"] = ct
        else:
            name = key.rpartition("/")[2]
            params["ResponseContentDisposition"] = f'attachment; filename="{name}"'
        try:
            return self.client.generate_presigned_url(
                "get_object", Params=params, ExpiresIn=URL_EXPIRES_S)
        except Exception as e:            # no credentials in this process
            raise EvaluationShelfError(f"Could not sign a link: {type(e).__name__}") from e


class LocalEvaluationShelf(EvaluationShelf):
    """An `evaluations/` directory; links point at the walks service's own
    file route (`GET /recording/evaluations/file`)."""

    FILE_ROUTE = "/recording/evaluations/file"

    def __init__(self, root):
        # The directory that HOLDS `evaluations/`, so a key maps to root/key;
        # None: not configured, so nothing is listed or served.
        self.root = Path(root) if root else None

    def path(self, key: str) -> Path:
        """The object's file, which must lie inside the shelf once every
        symlink on the way is resolved (a linked folder cannot reach out)."""
        check_key(key)
        if self.root is None:
            raise BadKeyError("Bad key.")
        p = self.root.joinpath(*key.split("/"))
        base = (self.root / PREFIX).resolve()
        resolved = p.resolve()
        if base not in resolved.parents:
            raise BadKeyError("Bad key.")
        return resolved

    def list(self) -> dict:
        if self.root is None:
            return _finish([], 0, True, "not configured: set EVALUATIONS_DIR")
        base = self.root / PREFIX
        found, skipped, scanned = [], 0, 0
        scanned_all = True
        if base.is_dir():
            real = base.resolve()
            for p in base.rglob("*"):
                if scanned >= MAX_SCAN:
                    scanned_all = False
                    break
                if not p.is_file():
                    continue
                scanned += 1
                key = p.relative_to(self.root).as_posix()
                try:
                    check_key(key)
                    if real not in p.resolve().parents:
                        raise EvaluationShelfError("outside")
                except EvaluationShelfError:
                    skipped += 1
                    continue
                st = p.stat()
                found.append(_entry(key, st.st_size, st.st_mtime))
        return _finish(found, skipped, scanned_all, str(base))

    def url(self, key: str) -> str:
        from urllib.parse import quote

        check_key(key)
        return f"{self.FILE_ROUTE}?key={quote(key, safe='/')}"


def shelf_from_config(config: dict) -> EvaluationShelf:
    """The backend the walk store uses (`control/walk_store.py`
    walk_store_from_config), for the sibling prefix."""
    backend = str(config.get("recording_backend", "local")).lower()
    if backend == "s3":
        return S3EvaluationShelf(config.get("recording_bucket", ""))
    return LocalEvaluationShelf(os.environ.get("EVALUATIONS_DIR") or None)
