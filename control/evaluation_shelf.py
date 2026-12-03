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
* `local`: an `evaluations/` directory beside `recording_dir`, so a laptop
  run shows whatever is put there and needs no bucket.

Nothing here writes or deletes: evaluations put their media in the bucket
themselves (3.329 K8), and this is only the way back to it.
"""

from __future__ import annotations

import os
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

PREFIX = "evaluations"
MAX_OBJECTS = 5000
MAX_KEY_CHARS = 512
MAX_DEPTH = 8            # segments, the prefix included
URL_EXPIRES_S = 900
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
KINDS = {"video/": "video", "image/": "image", "text/html": "page"}


class EvaluationShelfError(Exception):
    """A key outside the shelf, or a backend that cannot serve the request."""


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
        raise EvaluationShelfError("Bad key.")
    parts = key.split("/")
    if parts[0] != PREFIX or len(parts) < 2 or len(parts) > MAX_DEPTH:
        raise EvaluationShelfError("Bad key.")
    for p in parts[1:]:
        if not SEGMENT.match(p) or p in (".", ".."):
            raise EvaluationShelfError("Bad key.")
    return key


def _entry(key: str, size: int, modified: Optional[float]) -> dict:
    folder, _, name = key.rpartition("/")
    return {"key": key, "folder": folder, "name": name, "size": size,
            "modified": modified, "kind": kind(key)}


class EvaluationShelf(ABC):
    @abstractmethod
    def list(self) -> dict:
        """{"objects": [entry...], "truncated": bool, "location": str}, the
        objects in key order, at most MAX_OBJECTS."""

    @abstractmethod
    def url(self, key: str) -> str:
        """A link that fetches one listed object."""


class S3EvaluationShelf(EvaluationShelf):
    def __init__(self, bucket: str, client=None):
        if not bucket:
            raise EvaluationShelfError("S3EvaluationShelf needs a bucket name.")
        self.bucket = bucket
        self._client = client

    @property
    def client(self):
        if self._client is None:  # pragma: no cover - needs real creds
            import boto3

            self._client = boto3.client("s3")
        return self._client

    def list(self) -> dict:
        objects, token, truncated = [], None, False
        while True:
            kwargs = {"Bucket": self.bucket, "Prefix": PREFIX + "/"}
            if token:
                kwargs["ContinuationToken"] = token
            page = self.client.list_objects_v2(**kwargs)
            for o in page.get("Contents", []):
                key = o["Key"]
                try:
                    check_key(key)
                except EvaluationShelfError:
                    continue          # a "folder" marker or an odd name: not offered
                if len(objects) >= MAX_OBJECTS:
                    truncated = True
                    break
                lm = o.get("LastModified")
                objects.append(_entry(key, int(o.get("Size", 0)),
                                      lm.timestamp() if hasattr(lm, "timestamp") else None))
            token = page.get("NextContinuationToken")
            if truncated or not page.get("IsTruncated") or not token:
                break
        return {"objects": objects, "truncated": truncated,
                "location": f"s3://{self.bucket}/{PREFIX}/"}

    def url(self, key: str) -> str:
        check_key(key)
        params = {"Bucket": self.bucket, "Key": key}
        ct = content_type(key)
        if ct:
            params["ResponseContentType"] = ct
        else:
            name = key.rpartition("/")[2]
            params["ResponseContentDisposition"] = f'attachment; filename="{name}"'
        return self.client.generate_presigned_url(
            "get_object", Params=params, ExpiresIn=URL_EXPIRES_S)


class LocalEvaluationShelf(EvaluationShelf):
    """An `evaluations/` directory; links point at the walks service's own
    file route (`GET /recording/evaluations/file`)."""

    FILE_ROUTE = "/recording/evaluations/file"

    def __init__(self, root):
        # The directory that HOLDS `evaluations/`, so a key maps to root/key.
        self.root = Path(root)

    def path(self, key: str) -> Path:
        check_key(key)
        return self.root.joinpath(*key.split("/"))

    def list(self) -> dict:
        base = self.root / PREFIX
        objects, truncated = [], False
        if base.is_dir():
            for p in sorted(base.rglob("*")):
                if not p.is_file() or p.is_symlink():
                    continue
                key = p.relative_to(self.root).as_posix()
                try:
                    check_key(key)
                except EvaluationShelfError:
                    continue
                if len(objects) >= MAX_OBJECTS:
                    truncated = True
                    break
                st = p.stat()
                objects.append(_entry(key, st.st_size, st.st_mtime))
        return {"objects": objects, "truncated": truncated,
                "location": str(base)}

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
    return LocalEvaluationShelf(Path(config["recording_dir"]).parent)
