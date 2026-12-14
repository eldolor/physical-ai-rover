# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
backup_routes.py

3.380 (docs/plans/ros-alignment/3.380-board-backup.md): the walks
service's half of the board's store-and-forward backup.

The board's uploader (`tools/jetson/backup.py`) keeps every file where its
writer put it. It sends the bytes straight to S3 through presigned PUTs, so
neither API Gateway nor Lambda carries them and a 200 MB walk takes the
same path as a 2 KB rollup. The board holds no AWS key (the user,
2026-12-09) and no walks secret: it proves who it is with its rover token
(`control/fleet_routes.py`, 3.380.G), and the rover comes from that token
alone.

3.380.H: files are stored by content, once per rover, as
`fleet/<rover>/blobs/<sha256>`, immutable. A renamed or copied file, or a
ledger lost and rebuilt, sends nothing. Which path held which blob on which
day is the snapshot's job.

    POST /metrics/board-backup/presign      x-rover-token: <token>
        {"blobs": [{"sha256": "<hex>", "size": <bytes>}, ...]}   1 to 100
    -> {"blobs": [{"sha256", "key", "have": true}                already held
                  | {"sha256", "key", "url", "headers", "expires_in": 900}]}

    POST /metrics/board-backup/snapshot     x-rover-token: <token>
        {"sha256": "<hex>", "size": <bytes>}
    -> {"date", "key", "files", "bytes"}
    -> 409 {"detail", "missing": [<sha256>, ...], "count"}

A URL signs `x-amz-checksum-sha256` and `Content-Length`, so S3 refuses any
bytes or length other than the ones declared here. The snapshot names a
manifest the rover already stored as a blob (gzip, JSON lines: a header,
then one `[path, sha256, size, mtime_ns, mode]` a file, with a sixth
element `"archived"` for one the board freed, 3.380.F). The service checks
every line, refuses a manifest that names a blob the rover does not hold
(409, with the missing hashes, so the board sends them again), and writes
`fleet/<rover>/snapshots/<YYYY-MM-DD>.json` naming the manifest, dated by
the service's own UTC clock, never the board's. A second snapshot the same
day replaces that day's. 3.380.J: a manifest naming a file the owner
forgot (`control/fleet_retention.py`) is stored again without it, and the
snapshot names that copy. The hold check trusts the blobs the rover's latest
snapshot names (they were checked then, and retention frees only blobs no
kept snapshot names) and HEADs the rest, up to `HEAD_LIMIT`; past that,
with no readable previous snapshot, or when the last full check is
`FULL_CHECK_DAYS` old, it lists the rover's blobs, so a blob lost some
other way is found within a week and sent again.

Under `/metrics/` so the existing `ANY /metrics/{proxy+}` gateway route and
`/metrics/*` CloudFront behaviour carry it (no template change), as
3.366.E's rollup route does.
"""

from __future__ import annotations

import base64
import calendar
import gzip
import hashlib
import io
import json
import re
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictInt, StrictStr

from control.fleet_routes import rover_prefix
from control.walk_store import _is_not_found as _not_found

BLOBS = "blobs"
SNAPSHOTS = "snapshots"
EXPIRES_S = 900
MAX_SIZE = 5 * 1024 ** 3          # a single PUT's limit in S3
MAX_BATCH = 100
HEAD_WORKERS = 8                  # a batch's 100 HEADs in about a tenth of the time
MAX_PATH = 512
SEGMENT_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._+=@-]{0,254}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
GIT_RE = re.compile(r"^[0-9a-f]{7,64}$")
# The board never sends these (its own skip list); refused here as well, so
# one bug on the board cannot put a secret's name in a manifest.
SECRET_RE = re.compile(r"secret|\.env$|^\.env|\.pem$|\.key$|id_rsa|id_ed25519", re.IGNORECASE)
# A manifest: one line a file, about 150 bytes, so 64 MB of gzip holds far
# more than any board; the read caps keep a hostile one from filling Lambda.
MANIFEST_FORMAT = 1
ARCHIVED = "archived"                                 # backup.ARCHIVED
MAX_MANIFEST_GZ = 64 * 1024 ** 2
MAX_MANIFEST_RAW = 512 * 1024 ** 2
MAX_LINE = MAX_PATH + 256
MAX_ENTRIES = 1_000_000
MAX_MISSING_SHOWN = 1000
HEAD_LIMIT = 2000                 # new hashes HEADed one by one; more, and the prefix is listed
FULL_CHECK_DAYS = 7               # every hash checked against a listing at least this often
FULL_CHECK_BUDGET_S = 8.0         # a full listing past this gives way to the HEADs, tried again next day
MODE_BITS = 0o7777


def utc_now() -> float:
    """The service's clock, which names a snapshot (a test replaces it)."""
    return time.time()


class Blob(BaseModel):
    model_config = {"extra": "forbid"}
    sha256: StrictStr
    size: StrictInt = Field(ge=0, le=MAX_SIZE)


class PresignRequest(BaseModel):
    model_config = {"extra": "forbid"}         # a `board` or `rover` field is refused
    blobs: list[Blob] = Field(min_length=1, max_length=MAX_BATCH)


class SnapshotRequest(BaseModel):
    model_config = {"extra": "forbid"}
    sha256: StrictStr
    size: StrictInt = Field(ge=1, le=MAX_MANIFEST_GZ)


def check_sha(sha: str) -> str:
    if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
        raise HTTPException(422, "sha256 must be 64 lowercase hex characters")
    return sha


def check_path(path: str) -> str:
    """The relative path, or 422. Each segment is a plain name: no empty
    segment, no `.` or `..`, no leading dot, no backslash or control
    character, no secret-looking name."""
    if not isinstance(path, str) or not path or len(path.encode("utf-8")) > MAX_PATH:
        raise HTTPException(422, f"path must be 1 to {MAX_PATH} bytes")
    if path.startswith("/") or "\\" in path or "\x00" in path:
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


def blob_key(rover: str, sha: str) -> str:
    """`fleet/<rover>/blobs/<sha256>`; `rover` is the token's, already checked."""
    return f"{rover_prefix(rover)}{BLOBS}/{check_sha(sha)}"


def snapshot_key(rover: str, date: str) -> str:
    return f"{rover_prefix(rover)}{SNAPSHOTS}/{date}.json"


def _b64(sha_hex: str) -> str:
    return base64.b64encode(bytes.fromhex(sha_hex)).decode("ascii")


def _stored(client, bucket: str, key: str, size: int, b64: str) -> bool:
    """True when the blob is there with these bytes. Any error (not found,
    no checksum stored, denied) reads as not stored: the board sends again,
    and a second copy of an immutable blob only adds a version."""
    try:
        head = client.head_object(Bucket=bucket, Key=key, ChecksumMode="ENABLED")
    except Exception:                                  # noqa: BLE001 -- see docstring
        return False
    return head.get("ContentLength") == size and head.get("ChecksumSHA256") == b64


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def parse_manifest(gz: bytes) -> dict:
    """Check a manifest line by line, or 422. Answers its header, the
    hash->size of every blob it names, and the file count and bytes. Read
    as a stream with caps on every line and on the whole, so neither a long
    line nor a gzip bomb reaches memory."""
    def bad(why):
        return HTTPException(422, f"manifest: {why}")

    names: dict = {}
    paths: set = set()
    total = files = nbytes = archived = 0
    header = None
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(gz)) as f:
            while True:
                line = f.readline(MAX_LINE + 1)
                if not line:
                    break
                total += len(line)
                if total > MAX_MANIFEST_RAW:
                    raise bad(f"over {MAX_MANIFEST_RAW} bytes unpacked")
                if len(line) > MAX_LINE:
                    raise bad(f"a line over {MAX_LINE} bytes")
                if line.strip() == b"":
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    raise bad("a line is not JSON") from None
                if header is None:
                    if not isinstance(obj, dict) or set(obj) != {"format", "git", "unsent"}:
                        raise bad("the header is {format, git, unsent}")
                    if obj["format"] != MANIFEST_FORMAT or not _int(obj["format"]):
                        raise bad(f"format must be {MANIFEST_FORMAT}")
                    if obj["git"] is not None and not (isinstance(obj["git"], str)
                                                       and GIT_RE.fullmatch(obj["git"])):
                        raise bad("git must be null or 7-64 lowercase hex")
                    u = obj["unsent"]
                    if not (isinstance(u, dict) and set(u) == {"files", "bytes"}
                            and all(_int(u[k]) and u[k] >= 0 for k in u)):
                        raise bad("unsent is {files, bytes}, both counts")
                    header = obj
                    continue
                # 3.380.F: a sixth element, exactly "archived", marks a file
                # the board freed after it was stored.
                if not (isinstance(obj, list) and (len(obj) == 5 or (len(obj) == 6 and obj[5] == ARCHIVED))):
                    raise bad('a file is [path, sha256, size, mtime_ns, mode] or [..., "archived"]')
                path, sha, size, mtime_ns, mode = obj[:5]
                if len(obj) == 6:
                    archived += 1
                check_path(path)
                check_sha(sha)
                if not (_int(size) and 0 <= size <= MAX_SIZE):
                    raise bad("size must be 0 to 5 GB")
                if not (_int(mtime_ns) and -2 ** 63 <= mtime_ns < 2 ** 63):
                    raise bad("mtime_ns must be a 64-bit integer")
                if not (_int(mode) and 0 <= mode <= MODE_BITS):
                    raise bad("mode must be permission bits, 0 to 0o7777")
                if path in paths:
                    raise bad("a path is named twice")
                if names.get(sha, size) != size:
                    raise bad("one sha256 with two sizes")
                files += 1
                if files > MAX_ENTRIES:
                    raise bad(f"over {MAX_ENTRIES} files")
                paths.add(path)
                names[sha] = size
                nbytes += size
    except (OSError, EOFError, zlib.error):
        raise bad("not gzip, or cut short") from None
    if header is None:
        raise bad("no header")
    return {"header": header, "names": names, "files": files, "bytes": nbytes, "archived": archived}


class ListingTooLong(Exception):
    """A listing passed its deadline."""


def _held(client, bucket: str, prefix: str, deadline: Optional[float] = None) -> dict:
    """hash -> size of every blob under `prefix`, one list call a 1,000.
    ListingTooLong past `deadline` (time.monotonic)."""
    out, token = {}, None
    while True:
        if deadline is not None and time.monotonic() > deadline:
            raise ListingTooLong(len(out))
        kw = {"Bucket": bucket, "Prefix": prefix, "MaxKeys": 1000}
        if token:
            kw["ContinuationToken"] = token
        page = client.list_objects_v2(**kw)
        for o in page.get("Contents") or []:
            name = o["Key"][len(prefix):]
            if SHA_RE.fullmatch(name):
                out[name] = o.get("Size")
        if not page.get("IsTruncated"):
            return out
        token = page.get("NextContinuationToken")
        if not token:
            raise RuntimeError("a truncated listing without a continuation token")


def _blob_size(client, bucket: str, key: str) -> Optional[int]:
    """The blob's length, None when it is not there. Any other error raises."""
    try:
        return client.head_object(Bucket=bucket, Key=key).get("ContentLength")
    except Exception as e:                             # noqa: BLE001 -- sorted below
        if _not_found(e):
            return None
        raise


def _day(date: str) -> float:
    return calendar.timegm(time.strptime(date, "%Y-%m-%d"))


def previous_names(client, bucket: str, rover: str) -> tuple:
    """(hash -> size of every blob the rover's latest snapshot names, the
    date of its last full check), or ({}, None) when there is none or it
    cannot be read whole (the caller then lists every blob). The pointers
    are few (retention keeps 42), so one list call."""
    prefix = f"{rover_prefix(rover)}{SNAPSHOTS}/"
    try:
        page = client.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=1000)
        if page.get("IsTruncated"):
            return {}, None
        keys = sorted(o["Key"] for o in page.get("Contents") or [] if o["Key"].endswith(".json"))
        if not keys:
            return {}, None
        ptr = json.loads(client.get_object(Bucket=bucket, Key=keys[-1])["Body"].read(65536))
        full = ptr.get("full_check")
        _day(full)                                     # a date, or the except below
        sha = check_sha(ptr["manifest_sha256"])
        gz = client.get_object(Bucket=bucket, Key=blob_key(rover, sha))["Body"].read(MAX_MANIFEST_GZ + 1)
        if hashlib.sha256(gz).hexdigest() != sha:
            return {}, None
        return parse_manifest(gz)["names"], full
    except Exception:                                  # noqa: BLE001 -- see docstring
        return {}, None


def missing_blobs(client, bucket: str, rover: str, names: dict, today: str) -> tuple:
    """(the hashes of `names` (hash -> size) this rover does not hold with
    that size, sorted; the date of the last full check, today when this one
    listed every blob). Raises on a read that fails."""
    prev, full = previous_names(client, bucket, rover)
    new = {s: n for s, n in names.items() if prev.get(s) != n}
    if full is None or len(new) > HEAD_LIMIT:      # nothing to trust, or too many to HEAD
        held = _held(client, bucket, f"{rover_prefix(rover)}{BLOBS}/")
        return sorted(s for s, n in names.items() if held.get(s) != n), today
    age = _day(today) - _day(full)
    if age >= FULL_CHECK_DAYS * 86400 or age < 0:  # a week old, or dated ahead of today
        try:
            held = _held(client, bucket, f"{rover_prefix(rover)}{BLOBS}/",
                         deadline=time.monotonic() + FULL_CHECK_BUDGET_S)
            return sorted(s for s, n in names.items() if held.get(s) != n), today
        except ListingTooLong:
            pass                                   # the HEADs below; the full check waits a day
    order = list(new)
    with ThreadPoolExecutor(HEAD_WORKERS) as ex:
        sizes = list(ex.map(lambda s: _blob_size(client, bucket, blob_key(rover, s)), order))
    held = dict(zip(order, sizes))
    return sorted(s for s, n in new.items() if held.get(s) != n), full


def signing_client():
    """Its own client, SigV4 by name: only SigV4 signs `Content-Length` and
    `x-amz-checksum-sha256` as headers. A default client in us-east-1 signs
    SigV2, which puts the checksum in the query and drops the length (seen
    with botocore 1.44.23, 2026-12-13). The presign and snapshot routes
    also read and write with it, so it carries walk_store's timeouts and
    retries (3.380.M)."""
    from control.walk_store import make_s3_client
    return make_s3_client({"signature_version": "s3v4"})


def register_backup_routes(app, store, require_rover,
                           client=None, bucket: Optional[str] = None) -> APIRouter:
    """Mount the presign and snapshot routes. `require_rover` is the
    rover-token dependency (`fleet_routes.make_require_rover`), which answers
    the caller's rover id. `store` is the walks store; only the S3 one has a
    bucket to sign for (its bucket is used unless `bucket` is given).
    `client` is the S3 client (a test passes a fake); by default
    `signing_client()`. With a local store the routes answer 503."""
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
        shas = [check_sha(b.sha256) for b in req.blobs]
        if len(set(shas)) != len(shas):
            raise HTTPException(422, "each sha256 once a call")
        c, b = _target()
        keys = [blob_key(rover, s) for s in shas]
        b64s = [_b64(s) for s in shas]
        with ThreadPoolExecutor(HEAD_WORKERS) as ex:
            held = list(ex.map(lambda i: _stored(c, b, keys[i], req.blobs[i].size, b64s[i]),
                               range(len(shas))))
        out = []
        for blob, key, b64, have in zip(req.blobs, keys, b64s, held):
            if have:
                out.append({"sha256": blob.sha256, "key": key, "have": True})
                continue
            try:
                url = c.generate_presigned_url(
                    "put_object",
                    Params={"Bucket": b, "Key": key, "ContentLength": blob.size,
                            "ChecksumSHA256": b64},
                    ExpiresIn=EXPIRES_S,
                )
            except Exception as e:                     # noqa: BLE001 -- named in the answer
                raise HTTPException(503, f"could not sign: {type(e).__name__}")
            out.append({"sha256": blob.sha256, "key": key, "url": url, "expires_in": EXPIRES_S,
                        "headers": {"x-amz-checksum-sha256": b64,
                                    "Content-Length": str(blob.size)}})
        return JSONResponse({"blobs": out})

    @router.post("/metrics/board-backup/snapshot")
    def snapshot(req: SnapshotRequest, rover: str = Depends(require_rover)):
        sha = check_sha(req.sha256)
        c, b = _target()
        key = blob_key(rover, sha)
        try:
            obj = c.get_object(Bucket=b, Key=key)
            gz = obj["Body"].read(MAX_MANIFEST_GZ + 1)
        except Exception as e:                         # noqa: BLE001 -- sorted below
            if _not_found(e):
                return JSONResponse({"detail": "the manifest is not stored", "missing": [sha],
                                     "count": 1}, status_code=409)
            raise HTTPException(503, f"could not read the manifest: {type(e).__name__}")
        if len(gz) != req.size or hashlib.sha256(gz).hexdigest() != sha:
            raise HTTPException(422, "the stored manifest is not these bytes")
        m = parse_manifest(gz)
        # 3.380.J: the owner's forgets. A board may still name a forgotten
        # file (an archived row, or a live file with its bytes); the day's
        # snapshot names a copy of the manifest without it, and the board's
        # own is erased by the next retention pass.
        from control import fleet_retention as fret
        dropped = []
        try:
            pairs = fret.forgotten_pairs(c, b, rover)
            new, dropped = fret.filter_manifest(gz, pairs)
            if new is not None:
                fret.mark_erase(c, b, rover, sha)
                gz, sha = new, fret.store_manifest(c, b, rover, new)
                m = parse_manifest(gz)
        except Exception as e:                         # noqa: BLE001 -- never record a forgotten path
            raise HTTPException(503, f"could not apply the forgets: {type(e).__name__}")
        now = utc_now()
        date = time.strftime("%Y-%m-%d", time.gmtime(now))
        try:
            missing, full = missing_blobs(c, b, rover, m["names"], date)
        except Exception as e:                         # noqa: BLE001 -- named in the answer
            raise HTTPException(503, f"could not check the blobs: {type(e).__name__}")
        if missing:
            return JSONResponse({"detail": "the manifest names blobs this rover does not hold",
                                 "missing": missing[:MAX_MISSING_SHOWN], "count": len(missing)},
                                status_code=409)
        h = m["header"]
        pointer = {"format": MANIFEST_FORMAT, "date": date, "received_at": now,
                   "manifest_sha256": sha, "manifest_size": len(gz),
                   "files": m["files"], "bytes": m["bytes"], "archived": m["archived"],
                   "unsent": h["unsent"], "git": h["git"],
                   "full_check": full, "forgotten": len(dropped)}
        skey = snapshot_key(rover, date)
        try:
            c.put_object(Bucket=b, Key=skey, Body=json.dumps(pointer, sort_keys=True).encode("utf-8"),
                         ContentType="application/json")
        except Exception as e:                         # noqa: BLE001 -- named in the answer
            raise HTTPException(503, f"could not store the snapshot: {type(e).__name__}")
        return {"date": date, "key": skey, "files": m["files"], "bytes": m["bytes"]}

    app.include_router(router)
    return router
