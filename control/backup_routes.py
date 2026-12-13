# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
backup_routes.py

3.380.C (docs/plans/ros-alignment/3.380-board-backup.md): the walks
service's half of the board's store-and-forward backup.

The board's uploader (`tools/jetson/backup.py`) keeps every file where its
writer put it and asks here, one file at a time, for a presigned PUT. It
then sends the bytes straight to S3, so neither API Gateway nor Lambda
carries them and a 200 MB walk takes the same path as a 2 KB rollup. The
board holds no AWS key (the user, 2026-12-09) and, since 3.380.G, no walks
secret either: it proves who it is with its rover token
(`control/fleet_routes.py`), and the rover comes from that token alone.

    POST /metrics/board-backup/presign      x-rover-token: <token>
        {"path": "<root>/<relative path>", "size": <bytes>, "sha256": "<hex>"}
    -> {"have": true, "key": ...}                    already stored, same bytes
    -> {"url": ..., "headers": {...}, "key": ..., "expires_in": 900}

The object is `fleet/<rover>/files/<path>` in the recordings bucket, so a
token reaches only its own rover's prefix (3.380.H moves it to blobs by
content). The URL signs `x-amz-checksum-sha256` and `Content-Length`, so S3
refuses bytes or a length other than the ones declared here. Under
`/metrics/` so the existing `ANY /metrics/{proxy+}` gateway route and
`/metrics/*` CloudFront behaviour carry it (no template change), as
3.366.E's rollup route does.
"""

from __future__ import annotations

import base64
import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from control.fleet_routes import rover_prefix

FILES = "files"
EXPIRES_S = 900
MAX_SIZE = 5 * 1024 ** 3          # a single PUT's limit in S3
MAX_PATH = 512
SEGMENT_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._+=@-]{0,254}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
# The board never sends these (its own skip list); refused here as well, so
# one bug on the board cannot put a secret in the bucket.
SECRET_RE = re.compile(r"secret|\.env$|^\.env|\.pem$|\.key$|id_rsa|id_ed25519", re.IGNORECASE)


class PresignRequest(BaseModel):
    model_config = {"extra": "forbid"}         # a `board` or `rover` field is refused
    path: str = Field(max_length=MAX_PATH)
    size: int = Field(ge=0, le=MAX_SIZE)
    sha256: str


def check_path(path: str) -> str:
    """The relative path, or 422. Each segment is a plain name: no empty
    segment, no `.` or `..`, no leading dot, no backslash or control
    character, no secret-looking name."""
    if not path or path.startswith("/") or "\\" in path or "\x00" in path:
        raise HTTPException(422, "path must be relative")
    parts = path.split("/")
    if len(parts) < 2:
        raise HTTPException(422, "path must start with its root")
    for seg in parts:
        if not SEGMENT_RE.fullmatch(seg) or ".." in seg:
            raise HTTPException(422, "path has an unsafe segment")
        if SECRET_RE.search(seg):
            raise HTTPException(422, "path names a secret")
    return path


def object_key(rover: str, path: str) -> str:
    """`fleet/<rover>/files/<path>`; `rover` is the token's, already checked."""
    return f"{rover_prefix(rover)}{FILES}/{check_path(path)}"


def _b64(sha_hex: str) -> str:
    return base64.b64encode(bytes.fromhex(sha_hex)).decode("ascii")


def _stored(client, bucket: str, key: str, size: int, b64: str) -> bool:
    """True when the object is there with these bytes. Any error (not found,
    no checksum stored, denied) reads as not stored: the board sends again,
    and a second copy only adds a version."""
    try:
        head = client.head_object(Bucket=bucket, Key=key, ChecksumMode="ENABLED")
    except Exception:                                  # noqa: BLE001 -- see docstring
        return False
    return head.get("ContentLength") == size and head.get("ChecksumSHA256") == b64


def signing_client():  # pragma: no cover -- needs real creds
    """Its own client, SigV4 by name: only SigV4 signs `Content-Length` and
    `x-amz-checksum-sha256` as headers. A default client in us-east-1 signs
    SigV2, which puts the checksum in the query and drops the length (seen
    with botocore 1.44.23, 2026-12-13)."""
    import boto3
    from botocore.config import Config
    return boto3.client("s3", config=Config(signature_version="s3v4"))


def register_backup_routes(app, store, require_rover,
                           client=None, bucket: Optional[str] = None) -> APIRouter:
    """Mount POST /metrics/board-backup/presign. `require_rover` is the
    rover-token dependency (`fleet_routes.make_require_rover`), which answers
    the caller's rover id. `store` is the walks store;
    only the S3 one has a bucket to sign for (its bucket is used unless
    `bucket` is given). `client` is the S3 client (a test passes a fake);
    by default `signing_client()`. With a local store the route answers 503."""
    router = APIRouter()
    made = {}

    def _target():
        b = bucket if bucket is not None else getattr(store, "bucket", None)
        if not b:
            raise HTTPException(503, "the board backup needs the S3 walk store")
        if client is not None:
            return client, b
        if "c" not in made:                            # pragma: no cover -- needs real creds
            made["c"] = signing_client()
        return made["c"], b

    @router.post("/metrics/board-backup/presign")
    def presign(req: PresignRequest, rover: str = Depends(require_rover)):
        if not SHA_RE.fullmatch(req.sha256):
            raise HTTPException(422, "sha256 must be 64 lowercase hex characters")
        key = object_key(rover, req.path)
        c, b = _target()
        b64 = _b64(req.sha256)
        if _stored(c, b, key, req.size, b64):
            return {"have": True, "key": key}
        try:
            url = c.generate_presigned_url(
                "put_object",
                Params={"Bucket": b, "Key": key, "ContentLength": req.size,
                        "ChecksumSHA256": b64},
                ExpiresIn=EXPIRES_S,
            )
        except Exception as e:                         # noqa: BLE001 -- named in the answer
            raise HTTPException(503, f"could not sign: {type(e).__name__}")
        return {"url": url, "key": key, "expires_in": EXPIRES_S,
                "headers": {"x-amz-checksum-sha256": b64,
                            "Content-Length": str(req.size)}}

    app.include_router(router)
    return router
