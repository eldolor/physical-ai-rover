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

Objects, in the recordings bucket beside `recordings/`:

    fleet/tokens/<sha256>.json   {"rover", "enrolled_at"}: the lookup
    fleet/rovers/<rover>.json    {"rover", "token_sha256", "enrolled_at",
                                  "revoked_at"}: which token is current
    fleet/<rover>/...            the rover's own data (3.380.H on)

`tokens` and `rovers` are never a rover's id, so no rover's prefix holds
another's credential. Under `/metrics/` so the existing gateway route and
CloudFront behaviour carry the routes (a code deploy only).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, StrictStr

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


def make_rover_or_secret(require_rover, require_secret):
    """3.380.G, transitional until 3.380.E (the orchestrator, under the user's
    approval, 2026-12-13): a board's post with its rover token answers that
    rover; with no token, the walks secret answers None (the owner's, or a
    board on the pre-fleet `run.sh`). E drops the walks-secret half once the
    walks Lambda is deployed and the board enrolled."""

    def rover_or_secret(x_rover_token: str = Header(default=""),
                        x_app_secret: str = Header(default="")) -> Optional[str]:
        if x_rover_token:
            return require_rover(x_rover_token)
        require_secret(x_app_secret)
        return None

    return rover_or_secret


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


def register_fleet_routes(app, get_registry) -> APIRouter:
    """Mount the admin routes. `get_registry()` answers the registry (or None
    when the service has no store for one)."""
    router = APIRouter()

    def _reg():
        reg = get_registry()
        if reg is None:
            raise HTTPException(503, "the fleet registry needs a walks store")
        return reg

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

    app.include_router(router)
    return router
