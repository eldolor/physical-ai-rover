# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
fleet_retention.py

3.380.J (docs/plans/ros-alignment/3.380-board-backup.md): how long the
fleet's backups are kept, and the owner's forget.

Retention (decision 7). A rover keeps its snapshots of the last 30 service
dates, the earliest of each of the 12 calendar months ending with today's,
and its newest whatever its age: the snapshot route trusts the newest one's
names (3.380.H), and a rover that stopped backing up keeps its last restore
point. A pass over one rover:

1. deletes every snapshot pointer outside that set (pointers first, so no
   pointer ever names a blob already freed);
2. applies the owner's forgets to every pointer left (below);
3. frees every blob that no pointer left names, the pointers' own manifest
   blobs included, once it is `GRACE_DAYS` old and was stored before the
   newest snapshot: a blob sent since may be named by the next one. A
   collected blob gets a delete marker; the bucket's noncurrent rule keeps
   its bytes 90 days, so a mistaken collection can be undone. Before any
   delete the pass reads the pointers and the forgets again, and collects
   nothing if a snapshot, a rewrite or a forget landed meanwhile.

A manifest that cannot be read stops step 3 for that rover: what it named
is not known, so nothing is freed until it reads again.

Forget (decision 9). `POST /metrics/fleet/forget` (admin secret) takes a
rover and up to 100 paths; a path names that file, or every file under it.
The service finds every (path, blob) pair the rover's snapshots name under
those paths and stores them, as (SHA-256 of the path, SHA-256 of the bytes),
in `fleet/<rover>/forget/<id>-<part>.json`, 4,000 pairs a part: the path
itself is not kept. Then a
pass: each manifest naming a pair is rewritten without it and stored as a
new blob, its pointer moved to it, and every blob that only forgotten
entries named, and every manifest blob that named one, is erased, every
version of it. The snapshot route drops the same pairs from every later
manifest a board sends (`filter_manifest`), so a board whose ledger still
holds a forgotten file, as an archived row or as a live file with the same
bytes, never brings it back (3.380.F's note). A new file at a forgotten
path with other bytes is a new pair and is backed up as usual.

Objects, beside the snapshots (`control/backup_routes.py`):

    fleet/<rover>/forget/<id>-<n>.json  {"at", "pairs": [[path_sha, sha], ...]}
    fleet/<rover>/erase/<sha256>      empty: a manifest to erase once no pointer
                                      names it, written by the snapshot route
                                      (the board's, replaced), by a pass before
                                      it rewrites a pointer, and by a forget
                                      before its parts
    fleet/<rover>/retention.json      the last pass: date, counts, error
    fleet/<rover>/usage.json          3.386: bytes stored a UTC day (60 days, each
                                      day the most any listing showed), storage
                                      now, current and noncurrent, by class, and
                                      the last pass's named/unnamed split
    fleet/<rover>/usage.unreadable-<sha256 prefix>.json
                                      3.394: the exact bytes of a usage.json that
                                      was read and could not be used, kept before
                                      the usage is rebuilt; retention never reads it

The schedule (an EventBridge Scheduler schedule against the walks Lambda,
`cloudformation/serverless.yaml`) calls `run_scheduled()` every 6 hours; a
run passes each rover once a service date, oldest first, inside
`RUN_BUDGET_S`, so a run cut short resumes with the rovers it did not reach.
"""

from __future__ import annotations

import base64
import datetime as dt
import gzip
import hashlib
import io
import json
import logging
import re
import secrets
import time
from typing import Iterable, Optional

from control import backup_routes as br
from control.fleet_routes import PREFIX, RESERVED, ROVER_RE, rover_prefix
from control.walk_store import _is_not_found as _not_found

DAILY_DAYS = 30
MONTHS = 12
GRACE_DAYS = 7
FORGET = "forget"
ERASE = "erase"
STATE = "retention.json"
USAGE = "usage.json"           # 3.386: a rover's daily volume and storage, written by the pass
USAGE_DAYS = 60                # days of volume kept in it; the console shows 30
USAGE_READ_LIMIT = 1 << 20     # a usage is about 6 KB; a body over this is damaged (3.394)
USAGE_KEEP_LIMIT = 16 << 20    # the most a damaged usage is copied aside whole
UNREADABLE = "usage.unreadable-"   # 3.394: a damaged usage's bytes, kept beside it
PAIRS_PER_OBJECT = 4000         # about 560 KB of JSON a forget object (review of J)
FORGET_READ_LIMIT = 4 << 20     # a forget object read whole, with room to spare
RUN_BUDGET_S = 600.0            # of the walks Lambda's 900 s
FORGET_BUDGET_S = 20.0          # inside the HTTP API's 30 s; the rest waits for the schedule
FORGET_SCAN_S = 12.0            # the scan before anything is stored; past it, 503 and nothing kept
DELETE_BATCH = 1000             # S3's DeleteObjects limit
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SCHEDULE_EVENT = "fleet-retention"   # the schedule's input: {"picar": "fleet-retention"}


log = logging.getLogger("fleet_retention")
log.setLevel(logging.INFO)           # the run's INFO line logs whatever the root's level


class Unreadable(Exception):
    """An object retention must read could not be read."""


class TooLong(Exception):
    """A forget's scan ran past FORGET_SCAN_S; nothing was stored."""


def today_of(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(now))


def path_sha(path: str) -> str:
    return hashlib.sha256(path.encode("utf-8")).hexdigest()


# ---------- which snapshots are kept ----------

def kept_dates(dates: Iterable[str], today: str) -> set:
    """The dates kept out of `dates` on service date `today`: the last
    DAILY_DAYS dates, the earliest date of each of the MONTHS calendar months
    ending with today's, the newest, and any dated ahead of today (a service
    clock set back is never a reason to delete)."""
    dates = sorted(set(dates))
    if not dates:
        return set()
    t = dt.date.fromisoformat(today)
    lo = t - dt.timedelta(days=DAILY_DAYS - 1)
    keep = {d for d in dates if dt.date.fromisoformat(d) >= lo}
    months = set()
    y, m = t.year, t.month
    for _ in range(MONTHS):
        months.add(f"{y:04d}-{m:02d}")
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    first = {}
    for d in dates:                                    # sorted, so the first seen is the earliest
        first.setdefault(d[:7], d)
    keep |= {d for mo, d in first.items() if mo in months}
    keep.add(dates[-1])
    return keep


# ---------- reading the rover's objects ----------

def _list(client, bucket: str, prefix: str) -> list:
    """Every current object under `prefix`: [(key, size, last_modified)]."""
    out, token = [], None
    while True:
        kw = {"Bucket": bucket, "Prefix": prefix, "MaxKeys": 1000}
        if token:
            kw["ContinuationToken"] = token
        page = client.list_objects_v2(**kw)
        for o in page.get("Contents") or []:
            out.append((o["Key"], o.get("Size"), o.get("LastModified")))
        if not page.get("IsTruncated"):
            return out
        token = page.get("NextContinuationToken")
        if not token:
            raise Unreadable("a truncated listing without a continuation token")


def _get(client, bucket: str, key: str, limit: int) -> Optional[bytes]:
    """The object's bytes (at most `limit`), None when it is not there."""
    try:
        return client.get_object(Bucket=bucket, Key=key)["Body"].read(limit)
    except Exception as e:                             # noqa: BLE001 -- sorted below
        if _not_found(e):
            return None
        raise Unreadable(f"{key}: {type(e).__name__}") from None


def _json(client, bucket: str, key: str, limit: int = 1 << 20) -> Optional[dict]:
    return _json_tagged(client, bucket, key, limit)[0]


def _json_tagged(client, bucket: str, key: str, limit: int = 1 << 20) -> tuple:
    """(the object, its ETag), (None, None) when it is not there. The ETag
    is what a conditional rewrite of it names (3.380.M); None when the read
    carried none."""
    try:
        resp = client.get_object(Bucket=bucket, Key=key)
        raw = resp["Body"].read(limit + 1)
    except Exception as e:                             # noqa: BLE001 -- sorted below
        if _not_found(e):
            return None, None
        raise Unreadable(f"{key}: {type(e).__name__}") from None
    tag = resp.get("ETag")
    return _parse_json(key, raw, limit), tag if isinstance(tag, str) and tag else None


def _parse_json(key: str, raw: Optional[bytes], limit: int) -> Optional[dict]:
    if raw is not None and len(raw) > limit:
        raise Unreadable(f"{key}: over {limit} bytes")
    if raw is None:
        return None
    try:
        obj = json.loads(raw)
    except ValueError:
        raise Unreadable(f"{key}: not JSON") from None
    if not isinstance(obj, dict):
        raise Unreadable(f"{key}: not an object")
    return obj


def pointers(client, bucket: str, rover: str, odd: Optional[list] = None) -> dict:
    """date -> key of every snapshot pointer the rover has. A `.json` key
    there whose name is not a date is left out and, when `odd` is given,
    added to it: the snapshot route may still trust it (it sorts the keys),
    so a pass that finds one collects nothing (review of J)."""
    prefix = f"{rover_prefix(rover)}{br.SNAPSHOTS}/"
    out = {}
    for key, _, _ in _list(client, bucket, prefix):
        name = key[len(prefix):]
        if not name.endswith(".json"):
            continue
        try:
            if not DATE_RE.fullmatch(name[:-5]):
                raise ValueError(name)
            dt.date.fromisoformat(name[:-5])
        except ValueError:
            if odd is not None:
                odd.append(key)
            continue
        out[name[:-5]] = key
    return out


def read_manifest(client, bucket: str, rover: str, sha: str) -> bytes:
    """A manifest blob's bytes, checked against its hash, or Unreadable."""
    gz = _get(client, bucket, br.blob_key(rover, sha), br.MAX_MANIFEST_GZ + 1)
    if gz is None:
        raise Unreadable(f"manifest {sha[:12]} is not stored")
    if hashlib.sha256(gz).hexdigest() != sha:
        raise Unreadable(f"manifest {sha[:12]} is not its bytes")
    return gz


def _versions_of(client, bucket: str, prefix: str) -> list:
    """Every version under `prefix`, newest first per key, markers left out:
    [(key, version_id, is_latest)]."""
    out, km, vm = [], None, None
    while True:
        kw = {"Bucket": bucket, "Prefix": prefix, "MaxKeys": 1000}
        if km is not None:
            kw["KeyMarker"] = km
            if vm is not None:
                kw["VersionIdMarker"] = vm
        page = client.list_object_versions(**kw)
        for v in page.get("Versions") or []:
            out.append((v["Key"], v["VersionId"], bool(v.get("IsLatest"))))
        if not page.get("IsTruncated"):
            return out
        km, vm = page.get("NextKeyMarker"), page.get("NextVersionIdMarker")
        if km is None:
            raise Unreadable("a truncated version listing without a marker")


def _get_version(client, bucket: str, key: str, vid: str, limit: int) -> Optional[bytes]:
    try:
        return client.get_object(Bucket=bucket, Key=key, VersionId=vid)["Body"].read(limit)
    except Exception as e:                             # noqa: BLE001 -- sorted below
        if _not_found(e):
            return None
        raise Unreadable(f"{key}@{vid}: {type(e).__name__}") from None


def read_manifest_any(client, bucket: str, rover: str, sha: str) -> Optional[bytes]:
    """A manifest blob's bytes from its current version, or else its newest
    stored version (retention collected it, the bytes are still kept), or
    None when no version holds its bytes."""
    key = br.blob_key(rover, sha)
    gz = _get(client, bucket, key, br.MAX_MANIFEST_GZ + 1)
    if gz is not None and hashlib.sha256(gz).hexdigest() == sha:
        return gz
    for k, vid, _ in _versions_of(client, bucket, key):
        if k != key:
            continue
        gz = _get_version(client, bucket, key, vid, br.MAX_MANIFEST_GZ + 1)
        if gz is not None and hashlib.sha256(gz).hexdigest() == sha:
            return gz
    return None


def entries(gz: bytes) -> list:
    """A checked manifest's file rows, each [path, sha, size, mtime_ns, mode(, "archived")]."""
    rows = []
    with gzip.GzipFile(fileobj=io.BytesIO(gz)) as f:
        first = True
        for line in f:
            if not line.strip():
                continue
            if first:
                first = False
                continue
            rows.append(json.loads(line))
    return rows


def forgotten_pairs(client, bucket: str, rover: str) -> dict:
    """(path_sha, sha) -> the time of the latest forget naming it, for every
    pair the owner has forgotten for this rover, or Unreadable: a forget
    that cannot be read must never let a path back."""
    pairs = {}
    for key, _, _ in _list(client, bucket, f"{rover_prefix(rover)}{FORGET}/"):
        if not key.endswith(".json"):
            continue
        obj = _json(client, bucket, key, FORGET_READ_LIMIT)
        if obj is None:
            continue                                   # deleted between the list and the read
        at = obj.get("at")
        if not isinstance(at, (int, float)) or isinstance(at, bool):
            raise Unreadable(f"{key}: no time")
        for p in obj.get("pairs") or []:
            if not (isinstance(p, list) and len(p) == 2 and all(
                    isinstance(x, str) and br.SHA_RE.fullmatch(x) for x in p)):
                raise Unreadable(f"{key}: a damaged pair")
            pairs[(p[0], p[1])] = max(at, pairs.get((p[0], p[1]), at))
    return pairs


def filter_manifest(gz: bytes, pairs: set) -> tuple:
    """(the manifest without the rows whose (path_sha, sha) is in `pairs`,
    the rows dropped). The kept lines are copied byte for byte and the gzip
    carries no name or time, as the board writes it. (None, []) when no row
    is dropped."""
    if not pairs:
        return None, []
    out, dropped = io.BytesIO(), []
    with gzip.GzipFile(fileobj=io.BytesIO(gz)) as f, \
            gzip.GzipFile(filename="", mode="wb", fileobj=out, mtime=0) as w:
        first = True
        for line in f:
            if not line.strip():
                continue
            if not first:
                row = json.loads(line)
                if (path_sha(row[0]), row[1]) in pairs:
                    dropped.append(row)
                    continue
            first = False
            w.write(line if line.endswith(b"\n") else line + b"\n")
    if not dropped:
        return None, []
    return out.getvalue(), dropped


def store_manifest(client, bucket: str, rover: str, gz: bytes) -> str:
    """Store a manifest the service wrote as the rover's blob, with its
    checksum, as the board's own would be. Answers its hash."""
    d = hashlib.sha256(gz)
    sha = d.hexdigest()
    client.put_object(Bucket=bucket, Key=br.blob_key(rover, sha), Body=gz,
                      ContentType="application/gzip", ChecksumAlgorithm="SHA256",
                      ChecksumSHA256=base64.b64encode(d.digest()).decode("ascii"))
    return sha


def mark_erase(client, bucket: str, rover: str, sha: str) -> None:
    """Ask the next pass to erase blob `sha` once no pointer names it."""
    client.put_object(Bucket=bucket, Key=f"{rover_prefix(rover)}{ERASE}/{br.check_sha(sha)}", Body=b"")


# ---------- deleting ----------

def _delete(client, bucket: str, objects: list) -> int:
    """DeleteObjects in batches; `objects` are {"Key"[, "VersionId"]}.
    Answers how many went; an error on any raises Unreadable."""
    n = 0
    for i in range(0, len(objects), DELETE_BATCH):
        part = objects[i:i + DELETE_BATCH]
        resp = client.delete_objects(Bucket=bucket, Delete={"Objects": part, "Quiet": True})
        errs = resp.get("Errors") or []
        if errs:
            raise Unreadable(f"{len(errs)} deletes refused: {errs[0].get('Code')}")
        n += len(part)
    return n


def _blob_versions(client, bucket: str, rover: str, rows: Optional[list] = None) -> dict:
    """sha -> {"latest": (is_marker, last_modified) or None, "ids": [version
    ids], "stored": the newest stored version's time or None} for every blob
    key under the rover, every version and delete marker. When `rows` is a
    list, every stored version (markers left out) is appended to it as
    (sha, size, storage class, last_modified, is_latest): 3.386's usage
    reads the same listing."""
    prefix = f"{rover_prefix(rover)}{br.BLOBS}/"
    out, km, vm = {}, None, None
    while True:
        kw = {"Bucket": bucket, "Prefix": prefix, "MaxKeys": 1000}
        if km is not None:
            kw["KeyMarker"] = km
            if vm is not None:
                kw["VersionIdMarker"] = vm
        page = client.list_object_versions(**kw)
        for kind, marker in (("Versions", False), ("DeleteMarkers", True)):
            for v in page.get(kind) or []:
                name = v["Key"][len(prefix):]
                if not br.SHA_RE.fullmatch(name):
                    continue
                e = out.setdefault(name, {"latest": None, "ids": [], "stored": None})
                e["ids"].append(v["VersionId"])
                if v.get("IsLatest"):
                    e["latest"] = (marker, v.get("LastModified"))
                if not marker and v.get("LastModified") is not None:
                    t = _ts(v["LastModified"])
                    e["stored"] = t if e["stored"] is None else max(e["stored"], t)
                if not marker and rows is not None:
                    rows.append((name, v.get("Size"), v.get("StorageClass"), v.get("LastModified"),
                                 bool(v.get("IsLatest"))))
        if not page.get("IsTruncated"):
            return out
        km, vm = page.get("NextKeyMarker"), page.get("NextVersionIdMarker")
        if km is None:
            raise Unreadable("a truncated version listing without a marker")


def _ts(last_modified) -> float:
    if last_modified is None:
        return time.time()                             # unknown: as young as can be
    if isinstance(last_modified, (int, float)):
        return float(last_modified)
    return last_modified.timestamp()


def _age_s(last_modified, now: float) -> float:
    return 0.0 if last_modified is None else now - _ts(last_modified)


# ---------- one rover's pass ----------

def _filtered(client, bucket, rover, sha, pairs) -> tuple:
    """(the hash, bytes and names of manifest `sha` without `pairs`, rows
    dropped). A manifest naming a pair is stored again without it."""
    gz = read_manifest(client, bucket, rover, sha)
    names = br.parse_manifest(gz)["names"]
    new, dropped = filter_manifest(gz, pairs)
    if new is None:
        return sha, gz, names, 0
    return store_manifest(client, bucket, rover, new), new, br.parse_manifest(new)["names"], len(dropped)


def _s3_answer(e: Exception) -> tuple:
    """(error code, HTTP status) of a botocore-style error; ("", None) when
    it carries no readable response."""
    resp = getattr(e, "response", None)
    if not isinstance(resp, dict):
        return "", None
    err, meta = resp.get("Error"), resp.get("ResponseMetadata")
    code = str(err.get("Code", "")) if isinstance(err, dict) else ""
    return code, meta.get("HTTPStatusCode") if isinstance(meta, dict) else None


class Moved(Exception):
    """A conditional rewrite found the pointer replaced or deleted since the
    read it compared (3.380.M): the newer write stands."""


def _lost_race(e: Exception) -> bool:
    """True only for S3's answers to a conditional put whose object moved:
    412 PreconditionFailed (the ETag no longer matches), 409
    ConditionalRequestConflict (a concurrent conditional write) and 404
    NoSuchKey (the key is gone). Every other refusal, a 404 for a bucket or
    an access point, one with no code, a 409 for the bucket's state, is an
    error to report, not a race (review of M). The path has no HEAD, whose
    bare 404 would carry no code."""
    code, status = _s3_answer(e)
    return (code == "PreconditionFailed" or status == 412) \
        or code == "ConditionalRequestConflict" or code == "NoSuchKey"


def _read_back(client, bucket: str, key: str) -> Optional[dict]:
    """The pointer as stored now; None only for NoSuchKey. Any other
    failure (a missing bucket included) is Unreadable, never "gone"."""
    try:
        raw = client.get_object(Bucket=bucket, Key=key)["Body"].read((1 << 20) + 1)
    except Exception as e:                             # noqa: BLE001 -- sorted below
        if _s3_answer(e)[0] == "NoSuchKey":
            return None
        raise Unreadable(f"{key}: {type(e).__name__}") from None
    return _parse_json(key, raw, 1 << 20)


def _repoint(client, bucket, key, ptr, sha, gz, dropped, now, etag) -> dict:
    """Move a pointer to the manifest `sha` (`gz`), which dropped `dropped`
    rows, only if it is still the object whose ETag is `etag`: a snapshot
    recorded since that read is never written over (J's open race). Moved
    when it was."""
    m = br.parse_manifest(gz)
    ptr = dict(ptr, manifest_sha256=sha, manifest_size=len(gz), files=m["files"],
               bytes=m["bytes"], archived=m["archived"],
               forgotten=int(ptr.get("forgotten") or 0) + dropped, forgot_at=now)
    put = json.loads(json.dumps(ptr))                  # as a read gives it back
    try:
        client.put_object(Bucket=bucket, Key=key, Body=json.dumps(ptr, sort_keys=True).encode("utf-8"),
                          ContentType="application/json", IfMatch=etag)
    except Exception as e:                             # noqa: BLE001 -- sorted below
        if not _lost_race(e):
            raise
        # The client retries: a first try S3 stored, whose answer was lost,
        # makes the retry's IfMatch stale. Ours if it reads back as ours
        # (review of M).
        if _read_back(client, bucket, key) != put:
            raise Moved(key) from None
    return put


def pass_rover(client, bucket: str, rover: str, now: Optional[float] = None,
               deadline: Optional[float] = None, usage: Optional[dict] = None) -> dict:
    """One rover's retention pass (the module docstring). Answers a report;
    `done` is False when `deadline` (time.monotonic) cut it short or a
    manifest could not be read, and `error` says why. When `usage` is a
    dict, the pass leaves in it what 3.386's usage reads: `rows`, its blob
    listing, once it has one; the blobs it `erased` and `marked` once each
    delete is done; and, only when the pass is done, `referenced` (every
    blob a kept snapshot names) and `newest_at`."""
    now = br.utc_now() if now is None else now
    today = today_of(now)
    rep = {"rover": rover, "date": today, "snapshots": 0, "kept": 0, "deleted": 0,
           "rewritten": 0, "forgotten": 0, "freed": 0, "erased": 0, "done": False, "error": None}

    def late():
        return deadline is not None and time.monotonic() > deadline

    odd = []
    ptrs = pointers(client, bucket, rover, odd)
    rep["snapshots"] = len(ptrs)
    keep = kept_dates(ptrs, today)
    rep["kept"] = len(keep)
    gone = [{"Key": ptrs[d]} for d in sorted(ptrs) if d not in keep]
    rep["deleted"] = _delete(client, bucket, gone)       # 1: pointers before any blob
    try:
        pairs = forgotten_pairs(client, bucket, rover)
    except Unreadable as e:
        rep["error"] = f"forget list unreadable: {e}"
        return rep
    referenced, replaced, done_with, expect, newest_at = set(), set(), {}, {}, None
    for d in sorted(keep):                             # 2: the forgets, on every pointer left
        if late():
            rep["error"] = "out of time"
            return rep
        try:
            ptr = _json(client, bucket, ptrs[d])
            if ptr is None:
                continue                               # deleted since the listing
            sha = br.check_sha(ptr.get("manifest_sha256"))
            first = sha not in done_with
            if first:                                  # each manifest read once, however many name it
                done_with[sha] = _filtered(client, bucket, rover, sha, pairs)
            new_sha, gz, names, dropped = done_with[sha]
            got = ptr.get("received_at")
            if isinstance(got, (int, float)) and not isinstance(got, bool):
                newest_at = got if newest_at is None else max(newest_at, got)
            if new_sha != sha:
                again, tag = _json_tagged(client, bucket, ptrs[d])
                if again != ptr:
                    rep["error"] = "the snapshots or the forgets changed during the pass"
                    return rep                         # a snapshot replaced it: never write over it
                if tag is None:                        # S3 always sends one; without it no safe rewrite
                    rep["error"] = f"snapshot {d}: a pointer read without an ETag"
                    return rep
                # Marked first: whatever stops this pass, the next erases the old one.
                if sha not in replaced:
                    mark_erase(client, bucket, rover, sha)
                ptr = _repoint(client, bucket, ptrs[d], again, new_sha, gz, dropped, now, tag)
        except Moved:                                  # a snapshot or a delete won: it stands
            rep["error"] = "the snapshots or the forgets changed during the pass"
            return rep
        except Exception as e:                         # noqa: BLE001 -- unsure: free nothing
            rep["error"] = f"snapshot {d} unreadable: {type(e).__name__}: {e}"[:300]
            return rep
        if new_sha != sha:
            replaced.add(sha)
            rep["rewritten"] += 1
            if first:
                rep["forgotten"] += dropped            # rows, once a manifest
        expect[ptrs[d]] = ptr
        referenced.add(new_sha)
        referenced.update(names)
    if late():
        rep["error"] = "out of time"
        return rep
    if odd:                                            # forgets applied; nothing deleted
        rep["error"] = f"a snapshot pointer that is no date: {odd[0]}"[:300]
        return rep
    marks = [k for k, _, _ in _list(client, bucket, f"{rover_prefix(rover)}{ERASE}/")]
    erase = replaced | {k.rsplit("/", 1)[-1] for k in marks}
    forgot_at = {}
    for (_, sha), at in pairs.items():
        forgot_at[sha] = max(at, forgot_at.get(sha, at))
    if usage is None:                                  # 3: collect
        versions = _blob_versions(client, bucket, rover)
    else:
        usage["rows"] = []                             # the listing, read again for 3.386's usage
        versions = _blob_versions(client, bucket, rover, usage["rows"])
    kill, mark = [], []
    for sha, v in versions.items():
        if sha in referenced:
            continue
        key = br.blob_key(rover, sha)
        stored = v["stored"]
        # A forgotten blob is erased once the newest snapshot, recorded
        # after it was stored, does not name it: the bytes the forget saw,
        # or a forgotten file still on the board sent again. One stored
        # since the newest snapshot waits: it may be a copy under another
        # path that the next snapshot names (review of J). A rover with no
        # snapshot since the forget (revoked, offline) still loses what the
        # forget saw, once the forget is GRACE_DAYS old.
        if sha in erase or (sha in forgot_at and stored is not None and (
                (newest_at is not None and stored < newest_at)
                or (stored <= forgot_at[sha] and now - forgot_at[sha] >= GRACE_DAYS * 86400))):
            kill.extend({"Key": key, "VersionId": vid} for vid in v["ids"])
            rep["erased"] += 1
        elif v["latest"] is not None and not v["latest"][0] and newest_at is not None \
                and v["latest"][1] is not None \
                and _ts(v["latest"][1]) < newest_at \
                and _age_s(v["latest"][1], now) >= GRACE_DAYS * 86400:
            # Stored before the newest snapshot and not named by it: the
            # board left it out. A blob stored since may be in tomorrow's.
            mark.append({"Key": key})
            rep["freed"] += 1
    if late():
        rep["error"] = "out of time"
        rep["erased"] = rep["freed"] = 0
        return rep
    erased = {k["Key"].rsplit("/", 1)[-1] for k in kill}
    # A snapshot recorded, or another pass's rewrite, or a new forget since
    # this pass read them: collect nothing now; the next run passes again.
    try:
        odd2 = []
        moved = set(pointers(client, bucket, rover, odd2).values()) != set(expect) or bool(odd2) or any(
            _json(client, bucket, k) != p_ for k, p_ in expect.items()) \
            or forgotten_pairs(client, bucket, rover).keys() != pairs.keys()
    except Unreadable:
        moved = True
    if moved or late():
        rep["error"] = "the snapshots or the forgets changed during the pass" if moved else "out of time"
        rep["erased"] = rep["freed"] = 0
        return rep
    _delete(client, bucket, kill)
    if usage is not None:                              # what is gone, whatever stops the pass later
        usage["erased"] = erased
    _delete(client, bucket, mark)
    if usage is not None:
        usage["marked"] = {m["Key"].rsplit("/", 1)[-1] for m in mark}
    # A mark goes once a fresh read finds no version of its manifest: one
    # stored again mid-pass (the snapshot route) keeps its mark.
    done = [] if late() else [   # marks are harmless: out of time, the next pass clears them
        {"Key": k} for k in marks if (k.rsplit("/", 1)[-1] in erased or k.rsplit("/", 1)[-1] not in versions)
        and not _versions_of(client, bucket, br.blob_key(rover, k.rsplit("/", 1)[-1]))]
    _delete(client, bucket, done)
    if usage is not None:
        usage.update(referenced=referenced, newest_at=newest_at)
    rep["done"] = True
    return rep


def _save_state(client, bucket: str, rover: str, rep: dict, now: float) -> None:
    state = dict(rep, at=now, date=rep["date"] if rep["done"] else None)
    try:
        client.put_object(Bucket=bucket, Key=f"{rover_prefix(rover)}{STATE}",
                          Body=json.dumps(state, sort_keys=True).encode("utf-8"),
                          ContentType="application/json")
    except Exception:                                  # noqa: BLE001 -- the next run passes it again
        pass


# ---------- 3.386: what a rover stores, a day and in all ----------

def _size(v) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def _tally(d: dict, key: str, size: int) -> None:
    e = d.setdefault(key, {"bytes": 0, "blobs": 0})
    e["bytes"] += size
    e["blobs"] += 1


def usage_from(rows: list, referenced: Optional[set] = None, newest_at: Optional[float] = None,
               erased: Iterable = (), marked: Iterable = ()) -> tuple:
    """(days, storage, split) from a blob listing's `rows` (`_blob_versions`).

    days: UTC date of each stored version's LastModified -> {"bytes",
    "blobs"}: what reached S3 that day. A blob is immutable and named by its
    hash, so a stored version is one upload.

    storage: {"current", "noncurrent"} -> {"bytes", "blobs"} and "classes":
    storage class -> bytes, over every version the pass did not erase.
    `marked` blobs are under a delete marker now, so noncurrent.

    split: None without `referenced`; else {"named", "unnamed",
    "unnamed_new"} of the current blobs, where unnamed_new is the unnamed
    stored after the newest snapshot (the next one may name it)."""
    erased, marked = set(erased), set(marked)
    days, kinds, classes = {}, {}, {}
    split = None if referenced is None else {"named": {"bytes": 0, "blobs": 0},
                                             "unnamed": {"bytes": 0, "blobs": 0},
                                             "unnamed_new": {"bytes": 0, "blobs": 0}}
    for sha, size, cls, last_modified, latest in rows:
        size = _size(size)
        if last_modified is not None:
            _tally(days, today_of(_ts(last_modified)), size)
        if sha in erased:
            continue                                   # gone, every version: no longer stored
        cls = cls if isinstance(cls, str) and cls else "STANDARD"
        classes[cls] = classes.get(cls, 0) + size
        current = latest and sha not in marked
        _tally(kinds, "current" if current else "noncurrent", size)
        if current and split is not None:
            if sha in referenced:
                _tally(split, "named", size)
            else:
                _tally(split, "unnamed", size)
                if newest_at is None or last_modified is None or _ts(last_modified) >= newest_at:
                    _tally(split, "unnamed_new", size)
    storage = {k: kinds.get(k, {"bytes": 0, "blobs": 0}) for k in ("current", "noncurrent")}
    storage["classes"] = dict(sorted(classes.items()))
    return days, storage, split


def _day_row(v) -> Optional[dict]:
    if not isinstance(v, dict):
        return None
    return {"bytes": _size(v.get("bytes")), "blobs": _size(v.get("blobs"))}


def merge_usage(prev: Optional[dict], days: dict, storage: dict, split: Optional[dict],
                now: float) -> dict:
    """The usage object to store: each day the larger of what was stored
    and what the listing shows, so a day outlives the blobs freed, erased
    or expired since; the last `USAGE_DAYS` days kept; storage as listed;
    the split new when given, else the stored one with its time."""
    prev = prev if isinstance(prev, dict) else {}
    old = prev.get("days") if isinstance(prev.get("days"), dict) else {}
    today = dt.date.fromisoformat(today_of(now))
    out_days = {}
    for d in set(old) | set(days):
        try:
            age = (today - dt.date.fromisoformat(d)).days
        except (TypeError, ValueError):
            continue
        if not DATE_RE.fullmatch(d) or age >= USAGE_DAYS:
            continue
        a, b = _day_row(old.get(d)), days.get(d)
        rows = [r for r in (a, b) if r is not None]
        if not rows:
            continue                                   # a stored day that is no day (3.394)
        out_days[d] = {"bytes": max(r["bytes"] for r in rows), "blobs": max(r["blobs"] for r in rows)}
    if split is not None:
        split_obj = dict(split, at=now)
    else:
        split_obj = prev.get("split") if isinstance(prev.get("split"), dict) else None
    out = {"at": now, "date": today_of(now), "days": dict(sorted(out_days.items())),
           "storage": storage, "split": split_obj, "grace_days": GRACE_DAYS}
    rb = prev.get("rebuilt")
    if isinstance(rb, dict) and isinstance(rb.get("at"), (int, float)) \
            and now - rb["at"] < USAGE_DAYS * 86400:
        out["rebuilt"] = rb              # 3.394: the notice outlives later writes, for the 60 days it matters
    return out


def usage_key(rover: str) -> str:
    return f"{rover_prefix(rover)}{USAGE}"


def _damage(obj: dict) -> Optional[str]:
    """Why a parsed usage cannot be trusted, or None. `merge_usage` drops a
    bad day without a word; a usage with one is kept aside first (3.394)."""
    days = obj.get("days")
    if not isinstance(days, dict):
        return "damaged days"
    for d, row in days.items():
        if not (isinstance(d, str) and DATE_RE.fullmatch(d) and isinstance(row, dict)):
            return "damaged days"
        try:
            dt.date.fromisoformat(d)
        except ValueError:
            return "damaged days"                      # 2026-02-30: merge_usage would drop it unseen
        for f in ("bytes", "blobs"):
            v = row.get(f)
            if not (isinstance(v, int) and not isinstance(v, bool) and v >= 0):
                return "damaged days"
    for f in ("storage", "split"):
        if obj.get(f) is not None and not isinstance(obj.get(f), dict):
            return f"damaged {f}"
    return None


def _read_usage(client, bucket: str, key: str) -> tuple:
    """(usage or None, why it is damaged or None, the bytes read or None).
    A read that fails is Unreadable and nothing more happens; only a body
    that was read and could not be used counts as damaged (3.394)."""
    raw = _get(client, bucket, key, USAGE_KEEP_LIMIT + 1)
    if raw is None:
        return None, None, None
    if len(raw) > USAGE_KEEP_LIMIT:
        raise Unreadable(f"{key}: over {USAGE_KEEP_LIMIT} bytes")
    try:
        obj = _parse_json(key, raw, USAGE_READ_LIMIT)
    except Unreadable as e:
        return None, str(e).split(": ", 1)[-1], raw
    except RecursionError:                             # a body of nothing but [[[[
        return None, "not JSON", raw
    return obj, _damage(obj), raw


def write_usage(client, bucket: str, rover: str, now: float, rows: list,
                referenced: Optional[set] = None, newest_at: Optional[float] = None,
                erased: Iterable = (), marked: Iterable = ()) -> dict:
    """Merge a listing into the rover's `usage.json` and store it. A stored
    usage that cannot be read (a timeout, a refusal) is never written over:
    Unreadable. One that was read and is damaged is first copied aside
    byte for byte, then rebuilt from the listing, keeping any good days it
    holds, with `rebuilt` naming the copy (3.394)."""
    key = usage_key(rover)
    prev, why, raw = _read_usage(client, bucket, key)
    kept = None
    if why is not None:
        # Named by the bytes' hash: a rebuild that fails after the copy and is
        # tried again (every 6 h) rewrites this key instead of piling up copies.
        kept = f"{rover_prefix(rover)}{UNREADABLE}{hashlib.sha256(raw).hexdigest()[:16]}.json"
        client.put_object(Bucket=bucket, Key=kept, Body=raw, ContentType="application/json")
    days, storage, split = usage_from(rows, referenced, newest_at, erased, marked)
    obj = merge_usage(prev, days, storage, split, now)
    if kept is not None:
        obj["rebuilt"] = {"at": now, "kept": kept[len(rover_prefix(rover)):], "reason": why}
    client.put_object(Bucket=bucket, Key=key,
                      Body=json.dumps(obj, sort_keys=True).encode("utf-8"),
                      ContentType="application/json")
    if kept is not None:
        log.warning("fleet_usage_rebuilt rover=%s kept=%s reason=%s", rover, kept, why)
    return obj


def refresh_usage(client, bucket: str, rover: str, now: float) -> dict:
    """A listing of its own, for a rover the run did not pass: the days and
    storage new, the split kept from the last pass."""
    rows: list = []
    _blob_versions(client, bucket, rover, rows)
    return write_usage(client, bucket, rover, now, rows)


def _usage_at(client, bucket: str, rover: str) -> float:
    try:
        at = (_json(client, bucket, usage_key(rover)) or {}).get("at")
    except Unreadable:
        return 0.0
    return float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else 0.0


# ---------- the fleet: the scheduled run ----------

def rovers(client, bucket: str) -> list:
    """Every rover ever enrolled (a revoked rover's backups are kept too)."""
    prefix = f"{PREFIX}/rovers/"
    out = []
    for key, _, _ in _list(client, bucket, prefix):
        name = key[len(prefix):]
        if name.endswith(".json") and ROVER_RE.fullmatch(name[:-5]) and name[:-5] not in RESERVED:
            out.append(name[:-5])
    return sorted(out)


def run(client, bucket: str, now: Optional[float] = None,
        budget_s: float = RUN_BUDGET_S) -> dict:
    """Pass every rover not yet passed this service date, the longest
    unpassed first, until `budget_s` runs out. Each pass's blob listing
    writes the rover's usage (3.386); with time left, every rover the run
    did not pass gets its usage refreshed from a listing of its own, the
    longest unrefreshed first. A usage that fails never touches retention:
    it is named in `usage_errors`."""
    now = br.utc_now() if now is None else now
    today = today_of(now)
    deadline = time.monotonic() + budget_s
    every = rovers(client, bucket)
    todo = []
    for r in every:
        try:
            st = _json(client, bucket, f"{rover_prefix(r)}{STATE}") or {}
        except Unreadable:
            st = {}
        if st.get("date") != today:
            at = st.get("at")
            todo.append((at if isinstance(at, (int, float)) else 0.0, r))
    todo.sort()
    out = {"date": today, "passed": [], "errors": {}, "left": 0,
           "usage": [], "usage_errors": {}, "usage_left": 0, "usage_rebuilt": {}}

    def _usage(r, fn):
        try:
            obj = fn()
            out["usage"].append(r)
            if isinstance(obj, dict) and isinstance(obj.get("rebuilt"), dict) \
                    and obj["rebuilt"].get("at") == now:
                out["usage_rebuilt"][r] = rover_prefix(r) + obj["rebuilt"]["kept"]
        except Exception as e:                         # noqa: BLE001 -- usage never stops retention
            out["usage_errors"][r] = f"{type(e).__name__}: {e}"[:300]

    for i, (_, r) in enumerate(todo):
        if time.monotonic() > deadline:
            out["left"] = len(todo) - i
            break
        usage: dict = {}
        try:
            rep = pass_rover(client, bucket, r, now=now, deadline=deadline, usage=usage)
        except Exception as e:                         # noqa: BLE001 -- one rover never stops the rest
            rep = {"rover": r, "date": today, "done": False,
                   "error": f"{type(e).__name__}: {e}"[:300]}
        _save_state(client, bucket, r, rep, now)
        if rep.get("done"):
            out["passed"].append(r)
        else:
            out["errors"][r] = rep.get("error")
        if usage.get("rows") is not None:
            _usage(r, lambda: write_usage(client, bucket, r, now, usage["rows"], usage.get("referenced"),
                                          usage.get("newest_at"), usage.get("erased", ()),
                                          usage.get("marked", ())))
    done = set(out["usage"]) | set(out["usage_errors"])
    rest = [r for r in every if r not in done]
    if rest and time.monotonic() <= deadline:
        rest = sorted(rest, key=lambda r: (_usage_at(client, bucket, r), r))
    for i, r in enumerate(rest):
        if time.monotonic() > deadline:
            out["usage_left"] = len(rest) - i
            break
        _usage(r, lambda: refresh_usage(client, bucket, r, now))
    return out


def run_scheduled(bucket: str) -> dict:
    """The schedule's entry: service/lambda/walks_handler.py passes the
    walks bucket, where the fleet's objects live beside `recordings/`."""
    from control.walk_store import make_s3_client
    if not bucket:
        raise RuntimeError("no walks bucket to keep")
    out = run(make_s3_client(), bucket)       # bounded: a hung read never outlasts the run (3.380.M)
    (log.warning if out.get("errors") or out.get("usage_errors") else log.info)(
        json.dumps({"fleet_retention": out}, sort_keys=True))
    return out


# ---------- forget ----------

def _undo(client, bucket: str, keys: list) -> None:
    for key in keys:
        try:
            client.delete_object(Bucket=bucket, Key=key)
        except Exception:                              # noqa: BLE001 -- the first error is the one to report
            pass


def check_forget_path(path: str) -> str:
    """A path to forget: a file, or a directory (one trailing / allowed). 422 otherwise."""
    if isinstance(path, str) and path.endswith("/"):
        path = path[:-1]
    return br.check_path(path)


def _under(path: str, roots: list) -> bool:
    return any(path == r or path.startswith(r + "/") for r in roots)


def forget(client, bucket: str, rover: str, paths: list, dry_run: bool = False,
           now: Optional[float] = None, deadline: Optional[float] = None,
           scan_deadline: Optional[float] = None) -> dict:
    """Forget every file under `paths` from every snapshot of `rover`: the
    pointers there now and every older version of one the bucket still
    keeps (a snapshot retention collected keeps its manifest's and blobs'
    bytes for the noncurrent rule's 90 days, so those are erased too).
    Answers {"files", "snapshots", "older", "bytes"} found, and after a real
    forget the pass's counts and `pending` (True when the pass ran out of
    time: the pairs are stored and the next scheduled pass finishes it)."""
    now = br.utc_now() if now is None else now
    prefix = f"{rover_prefix(rover)}{br.SNAPSHOTS}/"
    found, named_in, older, dirty, nbytes, seen = {}, set(), 0, set(), 0, {}
    for key, vid, latest in _versions_of(client, bucket, prefix):
        if scan_deadline is not None and time.monotonic() > scan_deadline:
            raise TooLong(f"the scan passed {FORGET_SCAN_S} s; nothing was stored")
        raw = _get_version(client, bucket, key, vid, 1 << 20)
        try:
            ptr = json.loads(raw) if raw is not None else None
        except ValueError:
            ptr = None
        sha = ptr.get("manifest_sha256") if isinstance(ptr, dict) else None
        if not (isinstance(sha, str) and br.SHA_RE.fullmatch(sha)):
            continue                                   # gone, or a damaged pointer: nothing to read
        if sha not in seen:
            try:
                gz = read_manifest_any(client, bucket, rover, sha)
                seen[sha] = entries(gz) if gz is not None else []
            except Unreadable:
                raise
            except Exception:                          # noqa: BLE001 -- a stored blob that is no manifest
                seen[sha] = []
        hit = False
        for row in seen[sha]:
            if _under(row[0], paths):
                pair = (path_sha(row[0]), row[1])
                if pair not in found:
                    found[pair] = row[2]
                    nbytes += row[2]
                hit = True
        if hit:
            dirty.add(sha)
            if latest:
                named_in.add(key)
            else:
                older += 1
    out = {"rover": rover, "files": len(found), "snapshots": len(named_in), "older": older,
           "bytes": nbytes, "dry_run": bool(dry_run)}
    if dry_run or not found:
        return out
    fid = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now)) + "-" + secrets.token_hex(4)
    # The marks first: a failure here answers 503 with no forget stored. A
    # mark only erases a manifest no pointer names, so a mark left by a
    # forget that then fails costs at most a collected snapshot's manifest.
    had = {k.rsplit("/", 1)[-1] for k, _, _ in _list(client, bucket, f"{rover_prefix(rover)}{ERASE}/")}
    written = []
    try:
        for sha in sorted(dirty - had):  # every manifest that named a pair, current or collected
            written.append(f"{rover_prefix(rover)}{ERASE}/{sha}")
            mark_erase(client, bucket, rover, sha)
    except Exception:
        _undo(client, bucket, written)
        raise
    pairs = sorted([list(p) for p in found])
    try:
        for i in range(0, len(pairs), PAIRS_PER_OBJECT):   # each object well inside FORGET_READ_LIMIT
            key = f"{rover_prefix(rover)}{FORGET}/{fid}-{i // PAIRS_PER_OBJECT:04d}.json"
            written.append(key)                        # before the put: a put S3 kept but we saw fail
            client.put_object(Bucket=bucket, Key=key,
                              Body=json.dumps({"at": now, "pairs": pairs[i:i + PAIRS_PER_OBJECT]},
                                              sort_keys=True).encode("utf-8"),
                              ContentType="application/json")
    except Exception:
        # All or none: a part left behind would apply half a forget the
        # owner was told had failed, and a mark would erase a manifest's
        # noncurrent keep for a forget that never was (review of J).
        _undo(client, bucket, written)
        raise
    # The forget is stored: from here an error leaves it pending, never
    # "failed", since snapshots and the next pass already apply it.
    try:
        rep = pass_rover(client, bucket, rover, now=now, deadline=deadline)
    except Exception as e:                             # noqa: BLE001 -- reported, finished by the schedule
        rep = {"rover": rover, "date": today_of(now), "rewritten": 0, "forgotten": 0, "erased": 0,
               "freed": 0, "deleted": 0, "done": False, "error": f"{type(e).__name__}: {e}"[:300]}
    _save_state(client, bucket, rover, rep, now)
    out.update({k: rep[k] for k in ("rewritten", "forgotten", "erased", "freed", "deleted")})
    out["pending"] = not rep["done"]
    out["error"] = rep["error"]
    return out
