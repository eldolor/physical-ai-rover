# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
fleet_routes.py

3.380.G (docs/plans/ros-alignment/3.380-board-backup.md): who a rover is,
and who the owner is, for the walks service.

Two credentials, never the same one:

* A rover token, minted per rover by the owner's enrol. The service keeps
  only its SHA-256, as `fleet/tokens/<sha256>.json` naming the rover, and
  the rover's record names its current hash; a lookup reads both, two
  objects at any fleet size. A request's rover always
  comes from its token, never from its body. The token is the only
  credential a board holds for the cloud (decision 6, criterion 14).
* The owner's admin secret (`FLEET_ADMIN_SECRET` on the walks service),
  which never goes on a board. It alone may enrol and revoke. Unset, the
  admin routes answer 503: closed, never open.

    POST /metrics/fleet/enrol   {"rover": "<id>"}   admin secret
        -> {"rover": ..., "token": ...}   the token, once; the old one revoked
    POST /metrics/fleet/revoke  {"rover": "<id>"}   admin secret
        -> {"rover": ..., "revoked": true}
    POST /metrics/fleet/forget  {"rover": "<id>", "paths": [...], "dry_run": false}
        -> {"rover", "files", "snapshots", "bytes", ...}   admin secret, 3.380.J:
        every file under those paths erased from every snapshot of the rover
        (control/fleet_retention.py); 202 with "pending" when the rest waits
        for the next scheduled pass
    GET  /metrics/fleet/rovers                      admin secret, 3.380.K
        -> {"at", "count", "unread", "rovers": [{"rover", "active", "last_backup",
            "pending", "rejected", "archived", "last_error", "status", "snapshot",
            "retention", "errors"}, ...]}   every rover ever enrolled
    POST /metrics/board-backup/status   the board's status   rover token, 3.380.K
        -> {"stored": "fleet/<rover>/status.json"}
    GET  /metrics/board-backup/snapshots            rover token, 3.380.I
    GET  /metrics/fleet/snapshots?rover=<id>        admin secret, 3.380.I
        -> {"rover", "snapshots": [{"date", "manifest_sha256", "manifest_size",
            "files", "bytes", "archived", "unsent", "git", "forgotten", "forgot_at",
            "received_at"}, ...], "unreadable": [<date>, ...]}   oldest first
    POST /metrics/board-backup/fetch  {"blobs": [<sha256>, ...]}             rover token
    POST /metrics/fleet/fetch  {"rover": "<id>", "blobs": [<sha256>, ...]}   admin secret
        -> {"rover", "blobs": [{"sha256", "key", "url", "expires_in": 900}]}   1 to 100:
        presigned GETs for exactly `fleet/<rover>/blobs/<sha256>`, the token's
        rover or the named one; `tools/jetson/restore.py` checks every byte
    GET  /metrics/fleet/snapshot-files?rover=<id>&date=<YYYY-MM-DD>[&prefix=<p>]
         [&archived=true][&offset=<n>][&limit=<1-500>]   admin secret, 3.380.L
        -> {"rover", "date", "manifest_sha256", "files", "archived", "offset",
            "entries": [{"path", "size", "mtime_ns", "mode", "archived"}, ...],
            "next": <offset> | null}   a day's manifest, in its own order, paged:
        the Lab console's Backups tab reads a day's contents with it

Objects, in the recordings bucket beside `recordings/`:

    fleet/tokens/<sha256>.json   {"rover", "enrolled_at"}: the lookup
    fleet/rovers/<rover>.json    {"rover", "token_sha256", "enrolled_at",
                                  "revoked_at"}: which token is current
    fleet/<rover>/...            the rover's own data (3.380.H on)
    fleet/<rover>/status.json    {"rover", "received_at", "status": {...}}: the
                                 board's last status post (3.380.K)

`tokens` and `rovers` are never a rover's id, so no rover's prefix holds
another's credential. Under `/metrics/` so the existing gateway route and
CloudFront behaviour carry the routes (a code deploy only).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import threading
import time
import queue
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt, StrictStr, ValidationError

from control.walk_store import _is_not_found as _not_found

PREFIX = "fleet"
TOKEN_PREFIX = "rvr_"
# secrets.token_urlsafe(32) is 43 characters of the URL-safe alphabet.
TOKEN_RE = re.compile(r"rvr_[A-Za-z0-9_-]{43}")
# Lower case, so an id is one S3 prefix and one directory on every disk.
ROVER_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
RESERVED = frozenset({"tokens", "rovers"})
ADMIN_ENV = "FLEET_ADMIN_SECRET"
ADMIN_MIN_LEN = 16       # as run.sh asks of LOCAL_SECRET: a short one is guessable on a public route
ROVER_HEADER = "x-rover-token"
ADMIN_HEADER = "x-fleet-admin-secret"
MAX_FORGET_PATHS = 100   # 3.380.J: paths a forget call names
# 3.380.K: the status post and the fleet list.
STATUS = "status.json"
RETENTION = "retention.json"   # control/fleet_retention.STATE, written by its pass
SNAPSHOTS = "snapshots"        # control/backup_routes.SNAPSHOTS
MAX_STATUS_BYTES = 16 * 1024
STATES = ("pending", "sent", "rejected", "gone", "archived")   # tools/jetson/backup.STATES
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
LIST_BUDGET_S = 10.0     # inside the HTTP API's 30 s; the rovers left list as `unread`
LIST_WORKERS = 16
LIST_GRACE_S = 2.0       # past the budget, for reads already running
MAX_ROVERS_LISTED = 1000


class FleetError(Exception):
    """The registry could not be read or written (not "no such token")."""


def check_rover(rover: str) -> str:
    """The rover's id, or 422."""
    if not isinstance(rover, str) or not ROVER_RE.fullmatch(rover) or rover in RESERVED:
        raise HTTPException(422, "rover must be 1-32 of a-z, 0-9 and -, starting with a letter "
                                 "or digit, and not 'tokens' or 'rovers'")
    return rover


def token_sha(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def rover_prefix(rover: str) -> str:
    """`fleet/<rover>/`: the only prefix a rover's token reaches."""
    return f"{PREFIX}/{check_rover(rover)}/"


def _token_key(sha: str) -> str:
    return f"{PREFIX}/tokens/{sha}.json"


def _rover_key(rover: str) -> str:
    return f"{PREFIX}/rovers/{check_rover(rover)}.json"


# ---------- the registry: three verbs on JSON objects, two backends ----------

class S3Registry:
    """The fleet's objects in the recordings bucket, at the bucket's root."""

    def __init__(self, client, bucket: str):
        self.client, self.bucket = client, bucket

    def get(self, key: str) -> Optional[dict]:
        try:
            resp = self.client.get_object(Bucket=self.bucket, Key=key)
        except Exception as e:                         # noqa: BLE001 -- sorted below
            if _not_found(e):
                return None
            raise FleetError(type(e).__name__) from None
        try:
            obj = json.loads(resp["Body"].read())
        except Exception as e:                         # noqa: BLE001 -- a damaged object
            raise FleetError(f"unreadable {key}: {type(e).__name__}") from None
        return _object(key, obj)

    def put(self, key: str, obj: dict) -> None:
        try:
            self.client.put_object(Bucket=self.bucket, Key=key,
                                   Body=json.dumps(obj, sort_keys=True).encode("utf-8"),
                                   ContentType="application/json")
        except Exception as e:                         # noqa: BLE001 -- named for the caller
            raise FleetError(type(e).__name__) from None

    def delete(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except Exception as e:                         # noqa: BLE001 -- named for the caller
            if not _not_found(e):
                raise FleetError(type(e).__name__) from None

    def keys(self, prefix: str, limit: int = MAX_ROVERS_LISTED) -> list:
        """Every key under `prefix`, sorted, at most `limit` (3.380.K)."""
        out, token = [], None
        try:
            while len(out) < limit:
                kw = {"Bucket": self.bucket, "Prefix": prefix, "MaxKeys": 1000}
                if token:
                    kw["ContinuationToken"] = token
                page = self.client.list_objects_v2(**kw)
                out.extend(o["Key"] for o in page.get("Contents", []))
                if not page.get("IsTruncated"):
                    break
                token = page.get("NextContinuationToken")
        except Exception as e:                         # noqa: BLE001 -- named for the caller
            raise FleetError(type(e).__name__) from None
        return sorted(out)[:limit]


class DirRegistry:
    """The same objects as files under one directory: local development
    and the suite. Writes go beside the target and are renamed into place."""

    def __init__(self, root):
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        return self.root.joinpath(*key.split("/"))

    def get(self, key: str) -> Optional[dict]:
        try:
            obj = json.loads(self._path(key).read_text())
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            raise FleetError(f"unreadable {key}: {type(e).__name__}") from None
        return _object(key, obj)

    def put(self, key: str, obj: dict) -> None:
        p = self._path(key)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text(json.dumps(obj, sort_keys=True))
            os.replace(tmp, p)
        except OSError as e:
            raise FleetError(type(e).__name__) from None

    def delete(self, key: str) -> None:
        try:
            self._path(key).unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            raise FleetError(type(e).__name__) from None

    def keys(self, prefix: str, limit: int = MAX_ROVERS_LISTED) -> list:
        """Every key under `prefix` (a directory's, ending in `/`), sorted."""
        base = self._path(prefix.rstrip("/"))
        try:
            found = [p for p in base.rglob("*") if p.is_file() and not p.name.endswith(".tmp")]
        except FileNotFoundError:
            return []
        except OSError as e:
            raise FleetError(type(e).__name__) from None
        keys = ["/".join(p.relative_to(self.root).parts) for p in found]
        return sorted(keys)[:limit]


def _object(key: str, obj) -> dict:
    """A stored object is a JSON object; anything else is damage, which
    stops enrol, revoke and the lookup (503) rather than reading as absent."""
    if not isinstance(obj, dict):
        raise FleetError(f"damaged {key}: not an object")
    return obj


def registry_for(store):
    """The registry beside a walks store: the bucket's root for the S3 store,
    `<root>/.fleet/` for a local one (a dot name is never a walk), else None."""
    bucket = getattr(store, "bucket", None)
    if bucket:
        return S3Registry(store.client, bucket)
    root = getattr(store, "root", None)
    if root is not None:
        return DirRegistry(Path(root) / ".fleet")
    return None


# ---------- enrol and revoke: the only writers ----------

def enrol(registry, rover: str, now: Optional[float] = None) -> str:
    """Mint rover's token and return it; the rover's previous token, if any,
    is revoked first. Order: delete the old token's object, write the rover's
    record naming the new hash, then the new token's object. A failure at
    any point leaves no working token the owner was not given: run it again.
    The lookup also checks the record, so a token object this left behind
    (two enrols at once) is never live."""
    check_rover(rover)
    now = time.time() if now is None else now
    old = registry.get(_rover_key(rover)) or {}
    if old.get("token_sha256"):
        registry.delete(_token_key(old["token_sha256"]))
    token = new_token()
    sha = token_sha(token)
    registry.put(_rover_key(rover), {"rover": rover, "token_sha256": sha,
                                     "enrolled_at": now, "revoked_at": None})
    registry.put(_token_key(sha), {"rover": rover, "enrolled_at": now})
    return token


def revoke(registry, rover: str, now: Optional[float] = None) -> bool:
    """Revoke rover's current token. False when the rover was never enrolled."""
    check_rover(rover)
    now = time.time() if now is None else now
    rec = registry.get(_rover_key(rover))
    if rec is None:
        return False
    if rec.get("token_sha256"):
        registry.delete(_token_key(rec["token_sha256"]))
    rec.update({"token_sha256": None, "revoked_at": now})
    registry.put(_rover_key(rover), rec)
    return True


def rover_for_token(registry, token: str) -> Optional[str]:
    """The rover a token names, or None. Two reads at any fleet size: the
    token's object names the rover, and the rover's record must name this
    token's hash. So a token is live only while it is the rover's current
    one, whatever two enrols at once, or an enrol cut part way, left behind
    (review of 3.380.G). A malformed token never reaches the store."""
    if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
        return None
    sha = token_sha(token)
    rover = (registry.get(_token_key(sha)) or {}).get("rover")
    try:
        rover = check_rover(rover) if rover is not None else None
    except HTTPException:
        return None
    if rover is None:
        return None
    current = (registry.get(_rover_key(rover)) or {}).get("token_sha256")
    if not isinstance(current, str) or not hmac.compare_digest(current, sha):
        return None
    return rover


# ---------- the two FastAPI dependencies ----------

def make_require_rover(get_registry):
    """A dependency that answers the calling rover's id, or 401 (no token, a
    malformed one, an unknown or revoked one) or 503 (the registry could not
    be read: the board keeps its data and asks again)."""

    def require_rover(x_rover_token: str = Header(default="")) -> str:
        reg = get_registry()
        if reg is None:
            raise HTTPException(503, "the fleet registry needs a walks store")
        try:
            rover = rover_for_token(reg, x_rover_token)
        except FleetError as e:
            raise HTTPException(503, f"fleet registry unreadable: {e}")
        if rover is None:
            raise HTTPException(401, f"Missing or invalid {ROVER_HEADER} header.")
        return rover

    return require_rover


def require_admin(x_fleet_admin_secret: str = Header(default="")) -> None:
    """The owner's admin secret. Unset, blank or short on the service: 503, closed.
    Equal to the walks secret: 503 as well, since a board once held that one."""
    expected = os.environ.get(ADMIN_ENV, "")
    if len(expected.strip()) < ADMIN_MIN_LEN:
        raise HTTPException(503, f"{ADMIN_ENV} is unset or shorter than {ADMIN_MIN_LEN} characters")
    walks = os.environ.get("APP_SHARED_SECRET", "")
    if walks and hmac.compare_digest(expected.encode("utf-8"), walks.encode("utf-8")):
        raise HTTPException(503, f"{ADMIN_ENV} must differ from the walks secret")
    if not hmac.compare_digest(x_fleet_admin_secret.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(401, f"Missing or invalid {ADMIN_HEADER} header.")


class RoverRequest(BaseModel):
    model_config = {"extra": "forbid"}
    rover: str


class ForgetRequest(BaseModel):
    model_config = {"extra": "forbid"}
    rover: StrictStr
    paths: list[StrictStr] = Field(min_length=1, max_length=MAX_FORGET_PATHS)
    dry_run: StrictBool = False


# ---------- 3.380.K: the board's status and the fleet list ----------

class StateCount(BaseModel):
    model_config = {"extra": "forbid"}
    files: StrictInt = Field(ge=0)
    bytes: StrictInt = Field(ge=0)


class SnapshotStatus(BaseModel):
    model_config = {"extra": "forbid"}
    at: Optional[float] = Field(default=None, allow_inf_nan=False)
    date: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    error: Optional[str] = Field(default=None, max_length=400)


class BoardStatus(BaseModel):
    """What `tools/jetson/backup.py`'s `Backup.status()` posts after a pass,
    without its local `roots` (paths on the board; review of K). Extra keys
    are refused: the rover is the token's, never the body's."""
    model_config = {"extra": "forbid"}
    board: str = Field(max_length=64)
    at: float = Field(allow_inf_nan=False)
    counts: dict[Literal[STATES], StateCount]
    last_ok: Optional[float] = Field(default=None, allow_inf_nan=False)
    last_error: Optional[str] = Field(default=None, max_length=400)
    snapshot: SnapshotStatus = SnapshotStatus()


def status_key(rover: str) -> str:
    return f"{rover_prefix(rover)}{STATUS}"


def _num(v) -> Optional[float]:
    """A finite number, else None: `json.loads` reads NaN and Infinity, which
    the answer cannot carry (review of K: one such object 500'd the list)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return v if math.isfinite(v) else None


def _count(counts: dict, state: str) -> dict:
    c = counts.get(state) if isinstance(counts, dict) else None
    if not isinstance(c, dict):
        return {"files": 0, "bytes": 0}
    return {"files": int(_num(c.get("files")) or 0), "bytes": int(_num(c.get("bytes")) or 0)}


def _str(v, n: int = 400) -> Optional[str]:
    return v[:n] if isinstance(v, str) else None


class _Late(Exception):
    def __init__(self, row: dict, done: list):
        super().__init__("past the budget")
        self.row, self.done = row, done


def _now() -> float:
    """The fleet list's clock (time.monotonic), its own name so a test can
    move it without moving every thread's."""
    return time.monotonic()


def fleet_row(registry, rover: str, deadline: Optional[float] = None) -> dict:
    """One rover's line in the fleet list, from five reads: its record, its
    status post, its retention state, its snapshot listing and the latest
    pointer. A read that fails names itself in `errors`; the rest still list.
    Past `deadline` (`_now`) no further read starts: the row keeps what it
    read, marked `unread`; what it did not read is null, never a zero that
    looks read, and `errors.budget` names the skipped reads (review of K)."""
    try:
        return _fleet_row(registry, rover, deadline)
    except _Late as e:
        row, done = e.row, e.done
        if not done:                                   # nothing read: nothing to show
            return {"rover": rover, "unread": True}
        if "status" not in done:
            row["pending"] = row["rejected"] = None
            row["archived"]["files"] = row["archived"]["bytes"] = None
        names = {"record": "record", "status": "status", "retention": "retention",
                 "snapshots": "snapshot list", "snapshot": "latest snapshot"}
        skipped = [n for w, n in names.items() if w not in done]
        row["unread"] = True
        row["errors"]["budget"] = "the list's time ran out before " + ", ".join(skipped)
        return row


def _fleet_row(registry, rover: str, deadline: Optional[float]) -> dict:
    row = {"rover": rover, "active": False, "enrolled_at": None, "revoked_at": None,
           "last_backup": {"snapshot_date": None, "snapshot_at": None, "sent_at": None},
           "pending": _count({}, "pending"), "rejected": _count({}, "rejected"),
           "archived": {"files": 0, "bytes": 0, "in_snapshot": None},
           "last_error": None, "status": None, "snapshot": None, "retention": None, "errors": {}}
    prefix = rover_prefix(rover)

    done = []                                          # the reads that ran

    def late(what):
        if deadline is not None and _now() > deadline:
            raise _Late(row, done)
        done.append(what)

    def read(what, key):
        late(what)
        try:
            return registry.get(key)
        except FleetError as e:
            row["errors"][what] = str(e)[:200]
            return None

    rec = read("record", _rover_key(rover))
    if rec is not None:
        row["active"] = bool(rec.get("token_sha256"))
        row["enrolled_at"], row["revoked_at"] = _num(rec.get("enrolled_at")), _num(rec.get("revoked_at"))

    held = read("status", f"{prefix}{STATUS}")
    if held is not None:
        st = held.get("status")
        if not isinstance(st, dict) or not isinstance(st.get("counts"), dict):
            row["errors"]["status"] = "damaged: no counts"
        else:
            counts = {s: _count(st["counts"], s) for s in STATES}
            snap = st.get("snapshot") if isinstance(st.get("snapshot"), dict) else {}
            row["status"] = {"received_at": _num(held.get("received_at")), "at": _num(st.get("at")),
                             "board": _str(st.get("board"), 64), "counts": counts,
                             "last_ok": _num(st.get("last_ok")), "last_error": _str(st.get("last_error")),
                             "snapshot": {"at": _num(snap.get("at")), "date": _str(snap.get("date"), 10),
                                          "error": _str(snap.get("error"))}}
            row["pending"], row["rejected"] = counts["pending"], counts["rejected"]
            row["archived"].update(counts["archived"])
            row["last_backup"]["sent_at"] = row["status"]["last_ok"]
            row["last_error"] = row["status"]["last_error"] or row["status"]["snapshot"]["error"]

    ret = read("retention", f"{prefix}{RETENTION}")
    if ret is not None:
        row["retention"] = {k: (_num(ret.get(k)) if k not in ("date", "error") else _str(ret.get(k)))
                            for k in ("date", "at", "snapshots", "kept", "deleted", "freed", "erased",
                                      "rewritten", "forgotten", "error")}
        row["retention"]["done"] = ret.get("done") is True

    late("snapshots")
    try:
        snaps = [k for k in registry.keys(f"{prefix}{SNAPSHOTS}/", limit=100_000)
                 if k.endswith(".json") and DATE_RE.fullmatch(k.rsplit("/", 1)[-1][:-5])]
    except FleetError as e:
        row["errors"]["snapshots"] = str(e)[:200]
        snaps = []
    if snaps:
        date = snaps[-1].rsplit("/", 1)[-1][:-5]
        row["last_backup"]["snapshot_date"] = date     # the listing says so, cut or not
        ptr = read("snapshot", snaps[-1])
        if ptr is not None:
            row["snapshot"] = {"date": date, "received_at": _num(ptr.get("received_at")),
                               "files": _num(ptr.get("files")), "bytes": _num(ptr.get("bytes")),
                               "archived": _num(ptr.get("archived")), "unsent": ptr.get("unsent")
                               if isinstance(ptr.get("unsent"), dict) else None,
                               "git": _str(ptr.get("git"), 64), "count": len(snaps)}
            row["last_backup"]["snapshot_at"] = row["snapshot"]["received_at"]
            row["archived"]["in_snapshot"] = row["snapshot"]["archived"]
    return row


MAX_LIVE_THREADS = 64   # fleet-list threads alive at once, hung ones included
_LIVE = threading.BoundedSemaphore(MAX_LIVE_THREADS)


def _run(fn, items: list, workers: int, until: float) -> tuple:
    """fn(item) for each item on up to `workers` daemon threads of this call
    alone; each result (an exception fn raised, as the value), or None for
    one not finished by `until` (`_now`), or not started because
    MAX_LIVE_THREADS are already alive.
    A thread hung in a read is left to finish (review of K): daemon, so it
    never holds the process at exit. One call's queued work never waits
    behind another's, as in one shared pool; only once MAX_LIVE_THREADS are
    hung (four calls' worth) does a later call find no thread, until the S3
    client's own timeouts end those reads. Returns (results, started)."""
    todo: "queue.SimpleQueue" = queue.SimpleQueue()
    for i, item in enumerate(items):
        todo.put((i, item))
    out: list = [None] * len(items)
    stop = threading.Event()
    live = _LIVE                                       # released on the one acquired from

    def work():
        try:
            while not stop.is_set():
                try:
                    i, item = todo.get_nowait()
                except queue.Empty:
                    return
                try:
                    out[i] = fn(item)
                except Exception as e:                 # noqa: BLE001 -- the caller names it
                    out[i] = e
        finally:
            live.release()

    threads = []
    for _ in range(min(workers, len(items))):
        # A cap on threads alive across calls (review of K): during a stall
        # each call would otherwise leave its hung reads behind, without end.
        if not live.acquire(blocking=False):
            break
        t = threading.Thread(target=work, daemon=True, name="fleet-list")
        try:
            t.start()
        except RuntimeError:
            live.release()
            break
        threads.append(t)
    for t in threads:
        t.join(max(0.0, until - _now()))
    stop.set()                                         # a queued item never starts late
    return list(out), len(threads)


def fleet_list(registry, budget_s: Optional[float] = None) -> dict:
    """Every rover ever enrolled (a revoked one's backups are kept too), read
    in parallel. Past `budget_s` no further read starts; a read already
    running gets LIST_GRACE_S more, then its row lists as `unread`. A
    listing of the rovers that runs past both is FleetError (503)."""
    budget_s = LIST_BUDGET_S if budget_s is None else budget_s
    start = _now()
    deadline = start + budget_s
    prefix = f"{PREFIX}/rovers/"

    (keys,), started = _run(lambda _: registry.keys(prefix, limit=MAX_ROVERS_LISTED + 1), [None], 1,
                            deadline + LIST_GRACE_S)
    if not started:
        raise FleetError(f"no thread to list the rovers: {MAX_LIVE_THREADS} reads are still hung")
    if keys is None:
        raise FleetError("the rover listing ran past the budget")
    if isinstance(keys, FleetError):
        raise keys
    if isinstance(keys, Exception):
        raise FleetError(f"the rover listing failed: {type(keys).__name__}")
    names = []
    for key in keys:
        name = key[len(prefix):]
        if name.endswith(".json") and ROVER_RE.fullmatch(name[:-5]) and name[:-5] not in RESERVED:
            names.append(name[:-5])
    truncated = len(names) > MAX_ROVERS_LISTED
    names = names[:MAX_ROVERS_LISTED]

    def one(rover):
        try:
            return fleet_row(registry, rover, deadline)
        except Exception as e:                         # noqa: BLE001 -- one rover never hides the rest
            return {"rover": rover, "unread": True, "errors": {"row": type(e).__name__}}

    got, _ = _run(one, names, LIST_WORKERS, deadline + LIST_GRACE_S)
    rows = [g if isinstance(g, dict) else {"rover": r, "unread": True} for g, r in zip(got, names)]
    return {"at": time.time(), "count": len(rows), "unread": sum(bool(r.get("unread")) for r in rows),
            "truncated": truncated, "rovers": rows}


# ---------- 3.380.I: a restore's reads ----------

RESTORE_EXPIRES_S = 900          # a presigned GET's life, as a PUT's (backup_routes.EXPIRES_S)
RESTORE_BATCH = 100              # hashes a fetch call, as a presign call (backup_routes.MAX_BATCH)
POINTER_LIMIT = 65536            # a pointer is a few hundred bytes
POINTER_WORKERS = 8
SNAPSHOT_FIELDS = ("date", "received_at", "manifest_sha256", "manifest_size", "files", "bytes",
                   "archived", "unsent", "git", "forgotten", "forgot_at")


class FetchRequest(BaseModel):
    """The rover's own blobs: the rover is the token's, never the body's."""
    model_config = {"extra": "forbid"}
    blobs: list[StrictStr] = Field(min_length=1, max_length=RESTORE_BATCH)


class AdminFetchRequest(BaseModel):
    model_config = {"extra": "forbid"}
    rover: StrictStr
    blobs: list[StrictStr] = Field(min_length=1, max_length=RESTORE_BATCH)


def _s3_of(registry):
    client, bucket = getattr(registry, "client", None), getattr(registry, "bucket", None)
    if client is None or not bucket:
        raise HTTPException(503, "a restore needs the S3 walk store")
    return client, bucket


def snapshot_list(registry, rover: str) -> dict:
    """Every snapshot pointer the rover has, oldest first, as the restore
    reads it: the date, the manifest's hash and size, the counts, the git
    revision and what a forget took out (3.380.J). A pointer that cannot be
    read, or that does not name a manifest, is listed in `unreadable` and
    never offered. Read with the registry's own client."""
    from control import backup_routes as br
    from control import fleet_retention as fret
    client, bucket = _s3_of(registry)
    odd: list = []
    try:
        keys = fret.pointers(client, bucket, rover, odd)
    except Exception as e:                             # noqa: BLE001 -- named in the answer
        raise HTTPException(503, f"could not list the snapshots: {type(e).__name__}")

    def one(date):
        try:
            ptr = fret._json(client, bucket, keys[date], POINTER_LIMIT)
            if not isinstance(ptr, dict) or ptr.get("date") != date:
                return date, None
            br.check_sha(ptr.get("manifest_sha256"))
            size = ptr.get("manifest_size")
            if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= br.MAX_MANIFEST_GZ:
                return date, None
            return date, {k: ptr.get(k) for k in SNAPSHOT_FIELDS}
        except Exception:                              # noqa: BLE001 -- listed as unreadable
            return date, None

    dates = sorted(keys)
    with ThreadPoolExecutor(POINTER_WORKERS) as ex:
        got = list(ex.map(one, dates))
    snaps = [p for _, p in got if p is not None]
    unreadable = [d for d, p in got if p is None] + sorted(k.rsplit("/", 1)[-1] for k in odd)
    return {"rover": rover, "snapshots": snaps, "unreadable": unreadable}


def fetch_urls(signer, bucket: str, rover: str, shas: list) -> dict:
    """Presigned GETs for `rover`'s own blobs, one a hash, each for exactly
    `fleet/<rover>/blobs/<sha256>`. Nothing is read: a blob that is not
    there answers 404 to the GET, and the board checks every byte it gets
    against the hash it asked for."""
    from control import backup_routes as br
    shas = [br.check_sha(s) for s in shas]
    if len(set(shas)) != len(shas):
        raise HTTPException(422, "each sha256 once a call")
    out = []
    for sha in shas:
        key = br.blob_key(rover, sha)
        try:
            url = signer.generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": key},
                                                ExpiresIn=RESTORE_EXPIRES_S)
        except Exception as e:                         # noqa: BLE001 -- named in the answer
            raise HTTPException(503, f"could not sign: {type(e).__name__}")
        out.append({"sha256": sha, "key": key, "url": url, "expires_in": RESTORE_EXPIRES_S})
    return {"rover": rover, "blobs": out}


# ---------- 3.380.L: a day's contents for the console ----------

FILES_PAGE_MAX = 500             # entries a page: 500 paths of 512 bytes stay under 1 MB
FILES_BUDGET_S = 20.0            # inside API Gateway's 29 s


def _manifest_rows(gz: bytes, until: float):
    """Each file row of a stored manifest, in its order: (path, sha, size,
    mtime_ns, mode, archived). The manifest was checked line by line when it
    was stored (backup_routes.parse_manifest); a row here that is not that
    shape is skipped, never trusted. FleetError past `until` (monotonic)."""
    import gzip
    import io
    with gzip.GzipFile(fileobj=io.BytesIO(gz)) as f:
        first = True
        for n, line in enumerate(f):
            if n % 4096 == 0 and time.monotonic() > until:
                raise FleetError("the manifest took too long to read")
            if not line.strip():
                continue
            if first:                                  # the header
                first = False
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not (isinstance(row, list) and len(row) in (5, 6) and isinstance(row[0], str)
                    and all(isinstance(v, int) and not isinstance(v, bool) for v in row[2:5])):
                continue
            yield row[0], row[1], row[2], row[3], row[4], len(row) == 6


def snapshot_files(registry, rover: str, date: str, prefix: str = "", archived: bool = False,
                   offset: int = 0, limit: int = FILES_PAGE_MAX) -> dict:
    """One page of a day's manifest: the entries whose path starts with
    `prefix` (and only `archived` ones when asked), from the `offset`-th
    such entry, at most `limit`. `next` is the next page's offset, or None.
    The manifest's hash rides on every page: a forget rewrites the day's
    manifest, and a page read after it is of another manifest."""
    from control import backup_routes as br
    from control import fleet_retention as fret
    client, bucket = _s3_of(registry)
    until = time.monotonic() + FILES_BUDGET_S
    key = f"{rover_prefix(rover)}{br.SNAPSHOTS}/{date}.json"
    try:
        ptr = fret._json(client, bucket, key, POINTER_LIMIT)
    except Exception as e:                             # noqa: BLE001 -- named in the answer
        raise HTTPException(503, f"could not read the snapshot: {type(e).__name__}")
    if ptr is None:
        raise HTTPException(404, "no such snapshot")
    try:
        sha = br.check_sha(ptr.get("manifest_sha256"))
    except HTTPException:
        raise HTTPException(503, "the snapshot names no manifest")
    if ptr.get("date") != date:
        raise HTTPException(503, "the snapshot's pointer names another day")
    try:
        gz = fret.read_manifest(client, bucket, rover, sha)
    except Exception as e:                             # noqa: BLE001 -- named in the answer
        raise HTTPException(503, f"could not read the manifest: {str(e)[:120] or type(e).__name__}")
    entries, seen, nxt = [], 0, None
    try:
        for path, _sha, size, mtime_ns, mode, arch in _manifest_rows(gz, until):
            if (prefix and not path.startswith(prefix)) or (archived and not arch):
                continue
            if seen >= offset + limit:
                nxt = seen
                break
            if seen >= offset:
                entries.append({"path": path, "size": size, "mtime_ns": mtime_ns, "mode": mode,
                                "archived": arch})
            seen += 1
    except FleetError as e:
        raise HTTPException(503, str(e))
    except (OSError, EOFError, zlib.error):
        raise HTTPException(503, "the manifest is not gzip, or is cut short")
    return {"rover": rover, "date": date, "manifest_sha256": sha,
            "files": _num(ptr.get("files")), "archived": _num(ptr.get("archived")),
            "forgotten": ptr.get("forgotten") if isinstance(ptr.get("forgotten"), int)
            and not isinstance(ptr.get("forgotten"), bool) else None,
            "offset": offset, "entries": entries, "next": nxt}


# ---------- 3.386: a rover's volume and storage, a day's totals by root ----------

SUMMARY_BASE = ("files", "bytes", "archived", "archived_bytes")
SUMMARY_CHANGE = ("bytes_before", "added", "added_bytes", "changed", "changed_bytes",
                  "removed", "removed_bytes")


def usage_of(registry, rover: str) -> dict:
    """The rover's `usage.json` as the retention pass wrote it
    (control/fleet_retention.write_usage), or `usage: None` before one."""
    from control import fleet_retention as fret
    client, bucket = _s3_of(registry)
    try:
        obj = fret._json(client, bucket, fret.usage_key(rover))
    except Exception as e:                             # noqa: BLE001 -- named in the answer
        raise HTTPException(503, f"could not read the usage: {str(e)[:120] or type(e).__name__}")
    return {"rover": rover, "usage": obj}


def _read_day(client, bucket: str, rover: str, key: str, date: str, until: float) -> tuple:
    """(manifest sha, its rows as _manifest_rows gives them) of a day's
    snapshot, or HTTPException."""
    from control import backup_routes as br
    from control import fleet_retention as fret
    try:
        ptr = fret._json(client, bucket, key, POINTER_LIMIT)
    except Exception as e:                             # noqa: BLE001 -- named in the answer
        raise HTTPException(503, f"could not read the snapshot {date}: {type(e).__name__}")
    if ptr is None:
        raise HTTPException(404, f"no snapshot {date}")
    try:
        sha = br.check_sha(ptr.get("manifest_sha256"))
    except HTTPException:
        raise HTTPException(503, f"the snapshot {date} names no manifest")
    if ptr.get("date") != date:
        raise HTTPException(503, f"the snapshot {date}'s pointer names another day")
    try:
        gz = fret.read_manifest(client, bucket, rover, sha)
    except Exception as e:                             # noqa: BLE001 -- named in the answer
        raise HTTPException(503, f"could not read the manifest of {date}: {str(e)[:120] or type(e).__name__}")
    return sha, _manifest_rows(gz, until)


def _root(path: str) -> str:
    return path.split("/", 1)[0]


def snapshot_summary(registry, rover: str, date: str) -> dict:
    """A day's totals by root (a path's first component, as the board names
    its roots), and its change from the kept day before it: files added,
    changed (same path, other bytes) and removed, and their bytes. The
    first kept day has no day before it: `previous` is None and the change
    fields are None. A day before that cannot be read is named in
    `previous_error` and the change fields are None."""
    from control import backup_routes as br
    from control import fleet_retention as fret
    client, bucket = _s3_of(registry)
    until = time.monotonic() + FILES_BUDGET_S
    try:
        keys = fret.pointers(client, bucket, rover)
    except Exception as e:                             # noqa: BLE001 -- named in the answer
        raise HTTPException(503, f"could not list the snapshots: {type(e).__name__}")
    if date not in keys:
        raise HTTPException(404, "no such snapshot")
    before = [d for d in keys if d < date]
    prev_date = max(before) if before else None
    sha, rows = _read_day(client, bucket, rover, keys[date], date, until)
    prev, prev_sha, prev_error = None, None, None
    try:
        if prev_date is not None:
            try:
                prev_sha, prev_rows = _read_day(client, bucket, rover, keys[prev_date], prev_date, until)
                prev = {}
                for path, psha, size, _m, _mode, _a in prev_rows:
                    prev[path] = (psha, size)
            except HTTPException as e:
                prev, prev_error = None, str(e.detail)
            except FleetError as e:                    # the rows are read lazily: a bad one fails here
                prev, prev_error = None, str(e)
            except (OSError, EOFError, zlib.error):
                prev, prev_error = None, f"the manifest of {prev_date} is not gzip, or is cut short"
        diff = prev is not None
        roots: dict = {}

        def root_of(name):
            r = roots.get(name)
            if r is None:
                r = roots[name] = dict({k: 0 for k in SUMMARY_BASE},
                                       **{k: 0 if diff else None for k in SUMMARY_CHANGE})
            return r

        for path, fsha, size, _m, _mode, arch in rows:
            r = root_of(_root(path))
            r["files"] += 1
            r["bytes"] += size
            if arch:
                r["archived"] += 1
                r["archived_bytes"] += size
            if diff:
                old = prev.pop(path, None)
                if old is None:
                    r["added"] += 1
                    r["added_bytes"] += size
                elif old[0] != fsha:
                    r["changed"] += 1
                    r["changed_bytes"] += size
                    r["bytes_before"] += old[1]
                else:
                    r["bytes_before"] += old[1]
        if diff:
            for path, (_s, size) in prev.items():      # what is left was removed
                r = root_of(_root(path))
                r["removed"] += 1
                r["removed_bytes"] += size
                r["bytes_before"] += size
    except FleetError as e:
        raise HTTPException(503, str(e))
    except (OSError, EOFError, zlib.error):
        raise HTTPException(503, "a manifest is not gzip, or is cut short")
    total = {k: sum(roots[n][k] for n in roots) for k in SUMMARY_BASE}
    total.update({k: sum(roots[n][k] for n in roots) if diff else None for k in SUMMARY_CHANGE})
    return {"rover": rover, "date": date, "manifest_sha256": sha,
            "previous": None if prev_date is None else {"date": prev_date, "manifest_sha256": prev_sha},
            "previous_error": prev_error,
            "roots": [dict(root=n, **roots[n]) for n in sorted(roots)], "total": total}


def register_fleet_routes(app, get_registry) -> APIRouter:
    """Mount the admin routes. `get_registry()` answers the registry (or None
    when the service has no store for one)."""
    router = APIRouter()
    require_rover = make_require_rover(get_registry)

    def _reg():
        reg = get_registry()
        if reg is None:
            raise HTTPException(503, "the fleet registry needs a walks store")
        return reg

    @router.post("/metrics/board-backup/status")
    async def post_status(request: Request, rover: str = Depends(require_rover)):
        """3.380.K: the board's status after a pass, stored under the token's
        rover only. Replaces the rover's last one; never read by a rover."""
        raw = await request.body()
        if len(raw) > MAX_STATUS_BYTES:
            raise HTTPException(413, f"a status is at most {MAX_STATUS_BYTES} bytes")
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise HTTPException(400, "not JSON")
        try:
            st = BoardStatus.model_validate(body)
        except ValidationError as e:
            raise HTTPException(422, f"not a status: {e.error_count()} error(s)")
        key = status_key(rover)
        reg = _reg()
        try:
            # The store is blocking I/O: off the event loop (review of K).
            await run_in_threadpool(reg.put, key, {"rover": rover, "received_at": time.time(),
                                                   "status": st.model_dump()})
        except FleetError as e:
            raise HTTPException(503, f"status store unwritable: {e}")
        return {"stored": key}

    @router.get("/metrics/fleet/rovers", dependencies=[Depends(require_admin)])
    def get_rovers():
        """3.380.K: the owner's fleet list (`fleet_list`)."""
        try:
            out = fleet_list(_reg())
        except FleetError as e:
            raise HTTPException(503, f"fleet registry unreadable: {e}")
        return JSONResponse(out, headers={"Cache-Control": "no-store"})

    @router.post("/metrics/fleet/enrol", dependencies=[Depends(require_admin)])
    def post_enrol(req: RoverRequest):
        rover = check_rover(req.rover)
        try:
            token = enrol(_reg(), rover)
        except FleetError as e:
            raise HTTPException(503, f"fleet registry unwritable: {e}")
        # The token is shown once and never stored here: no cache may keep it.
        return JSONResponse({"rover": rover, "token": token},
                            headers={"Cache-Control": "no-store"})

    @router.post("/metrics/fleet/revoke", dependencies=[Depends(require_admin)])
    def post_revoke(req: RoverRequest):
        rover = check_rover(req.rover)
        try:
            found = revoke(_reg(), rover)
        except FleetError as e:
            raise HTTPException(503, f"fleet registry unwritable: {e}")
        if not found:
            raise HTTPException(404, "no such rover")
        return {"rover": rover, "revoked": True}

    @router.post("/metrics/fleet/forget", dependencies=[Depends(require_admin)])
    def post_forget(req: ForgetRequest):
        from control import fleet_retention as fret
        rover = check_rover(req.rover)
        paths = sorted({fret.check_forget_path(p) for p in req.paths})
        reg = _reg()
        client, bucket = getattr(reg, "client", None), getattr(reg, "bucket", None)
        if client is None or not bucket:
            raise HTTPException(503, "forget needs the S3 walk store")
        start = time.monotonic()
        try:
            out = fret.forget(client, bucket, rover, paths, dry_run=req.dry_run,
                              deadline=start + fret.FORGET_BUDGET_S,
                              scan_deadline=start + fret.FORGET_SCAN_S)
        except fret.TooLong as e:
            raise HTTPException(503, f"could not forget in time: {e}")
        except Exception as e:                         # noqa: BLE001 -- named in the answer
            raise HTTPException(503, f"could not forget: {type(e).__name__}")
        return JSONResponse(out, status_code=202 if out.get("pending") else 200,
                            headers={"Cache-Control": "no-store"})

    # ---- 3.380.I: a restore's reads. The rover token reads its own rover's
    # snapshots (a restore onto itself, or onto a new board after a fresh
    # enrol); the admin secret reads any rover's.
    signer = {}

    def _signer():
        from control import backup_routes as br
        if "c" not in signer:
            signer["c"] = br.signing_client()
        return signer["c"]

    @router.get("/metrics/board-backup/snapshots")
    def get_own_snapshots(rover: str = Depends(require_rover)):
        return JSONResponse(snapshot_list(_reg(), rover), headers={"Cache-Control": "no-store"})

    @router.post("/metrics/board-backup/fetch")
    def post_own_fetch(req: FetchRequest, rover: str = Depends(require_rover)):
        _, bucket = _s3_of(_reg())
        return JSONResponse(fetch_urls(_signer(), bucket, rover, req.blobs),
                            headers={"Cache-Control": "no-store"})

    @router.get("/metrics/fleet/snapshots", dependencies=[Depends(require_admin)])
    def get_snapshots(rover: str = ""):
        return JSONResponse(snapshot_list(_reg(), check_rover(rover)), headers={"Cache-Control": "no-store"})

    @router.post("/metrics/fleet/fetch", dependencies=[Depends(require_admin)])
    def post_fetch(req: AdminFetchRequest):
        rover = check_rover(req.rover)
        _, bucket = _s3_of(_reg())
        return JSONResponse(fetch_urls(_signer(), bucket, rover, req.blobs),
                            headers={"Cache-Control": "no-store"})

    @router.get("/metrics/fleet/snapshot-files", dependencies=[Depends(require_admin)])
    def get_snapshot_files(rover: str = "", date: str = "", prefix: str = "", archived: bool = False,
                           offset: int = 0, limit: int = FILES_PAGE_MAX):
        """3.380.L: a day's contents, paged, for the Lab console."""
        rover = check_rover(rover)
        if not DATE_RE.fullmatch(date):
            raise HTTPException(422, "date must be YYYY-MM-DD")
        if len(prefix.encode("utf-8")) > 512 or "\x00" in prefix:
            raise HTTPException(422, "prefix must be at most 512 bytes")
        if not 0 <= offset <= 10_000_000:
            raise HTTPException(422, "offset must be 0 to 10,000,000")
        if not 1 <= limit <= FILES_PAGE_MAX:
            raise HTTPException(422, f"limit must be 1 to {FILES_PAGE_MAX}")
        return JSONResponse(snapshot_files(_reg(), rover, date, prefix, archived, offset, limit),
                            headers={"Cache-Control": "no-store"})

    @router.get("/metrics/fleet/usage", dependencies=[Depends(require_admin)])
    def get_usage(rover: str = ""):
        """3.386: the rover's daily volume and storage, as the retention pass wrote them."""
        return JSONResponse(usage_of(_reg(), check_rover(rover)), headers={"Cache-Control": "no-store"})

    @router.get("/metrics/fleet/snapshot-summary", dependencies=[Depends(require_admin)])
    def get_snapshot_summary(rover: str = "", date: str = ""):
        """3.386: a day's totals by root and its change from the kept day before."""
        rover = check_rover(rover)
        if not DATE_RE.fullmatch(date):
            raise HTTPException(422, "date must be YYYY-MM-DD")
        return JSONResponse(snapshot_summary(_reg(), rover, date), headers={"Cache-Control": "no-store"})

    app.include_router(router)
    return router
