# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
hw_rollup_routes.py

3.366.E (docs/plans/ros-alignment/3.366-hw-metrics.md): the backup of the
board's hardware and software metrics rollups, mounted by the walks service
(`control/admin_server.py`, and therefore the walks Lambda).

The board's logger (`tools/jetson/hw_metrics.py`) closes a rollup at the end
of each mission or survey and at each UTC midnight: for every named metric,
its low and high water marks with their times, the mean and the count. It
posts each one here from its outbox, and retries until this answers. Since
3.380.G the post carries the rover's token (`control/fleet_routes.py`), not
the walks secret, which no board holds; the stored row names the rover, and
a rover may not replace a rollup another rover stored (409). Until 3.380.E
the walks secret is still taken here (stored with `rover: null`), so a walks
deploy before the live board is enrolled keeps its rollups; E drops it. The
reads stay behind the walks secret: they are the owner's console.

Same argument as `control/metrics_routes.py`: the write path follows the
storage, and the board carries no AWS key (the user's choice, 2026-12-09).

One object per rollup, beside the mission metrics, in a container per kind
and, since 3.380.K, per rover:

    metrics-hw-mission.<rover>/<id>.json     a rover-token post
    metrics-hw-day.<rover>/<YYYYMMDD>.json
    metrics-hw-mission/<id>.json             before the fleet, and a walks-secret
    metrics-hw-day/<YYYYMMDD>.json           post before 3.380.E (no rover)

So 100 rovers each post their own day's rollup under the same name, and a
trends read lists one rover's names, not the fleet's. A rover id never
holds a `.`, so a container names one rover. The pre-fleet containers stay
where they are. A read that names no rover is `LEGACY_ROVER`'s with the
pre-fleet rows (review of K): the one board before the fleet is enrolled
as `jetson` (3.380.E), so the Board health tab and the summaries, which
name no rover, keep showing it across the enrol.

The `metrics-` prefix keeps them out of the walks listing (`walk_store.py`'s
filter) and no walk may take it. A rollup posted twice (a retry after a lost
answer) replaces itself: the board's copy is the same file.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Annotated, Callable, Literal, Optional

from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from control import hw_summary, hw_trends
from control.fleet_routes import check_rover, make_require_rover, registry_for
from control.walk_store import METRICS_PREFIX, WalkStoreError

MAX_BODY_BYTES = 64 * 1024
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,111}$")
FINITE = Field(allow_inf_nan=False)
CONTAINER = METRICS_PREFIX + "hw-"


class Mark(BaseModel):
    model_config = {"extra": "forbid"}
    unit: str
    lo: float = FINITE
    lo_at: Optional[float] = Field(default=None, allow_inf_nan=False)
    hi: float = FINITE
    hi_at: Optional[float] = Field(default=None, allow_inf_nan=False)
    mean: float = FINITE
    n: int


class Provenance(BaseModel):
    """3.367.E: where a rebuilt rollup came from (`tools/jetson/hw_backfill.py`)."""
    model_config = {"extra": "forbid"}
    report: Optional[str] = Field(default=None, max_length=300)
    frames: list[Annotated[str, Field(max_length=300)]] = Field(default=[], max_length=50)
    frame_coverage: Optional[float] = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    spot: list[Annotated[str, Field(max_length=300)]] = Field(default=[], max_length=50)
    tegrastats: Optional[str] = Field(default=None, max_length=300)
    tz: Optional[str] = Field(default=None, max_length=60)
    tool: Optional[str] = Field(default=None, max_length=120)


class HwRollup(BaseModel):
    """One closed rollup. Extra keys are refused, as `MetricsRun`'s are."""

    model_config = {"extra": "forbid", "populate_by_name": True}

    # `schema` would shadow BaseModel's own attribute: aliased.
    schema_version: Literal[1] = Field(alias="schema")
    kind: Literal["mission", "day"]
    id: str
    part: int = Field(default=1, ge=1, le=999)
    job: Optional[str] = None
    start_wall: Optional[float] = None
    end_wall: Optional[float] = None
    rows: int
    boot_ids: list[str] = []
    revisions: list[str] = []
    metrics: dict[str, Mark]
    # 3.367.E: a rollup rebuilt from older logs says so (`tools/jetson/
    # hw_backfill.py`); the logger leaves these out.
    source: Optional[Literal["logger", "reconstructed"]] = None
    outcome: Optional[str] = Field(default=None, max_length=40)
    provenance: Optional[Provenance] = None
    # 3.367.G: the logger's open day or mission so far. Stored under its own
    # name (`<name>.open.json`), so it never overwrites a closed copy; the
    # trends read prefers the closed one (review of G).
    open: Optional[bool] = None


def safe_id(rid: str) -> str:
    """The board's `safe_name` (tools/jetson/hw_rollup.py), restated: the
    walks Lambda's bundle does not carry tools/."""
    name = re.sub(r"[^A-Za-z0-9._-]", "_", rid).replace("..", "__")
    if not name[:1].isalnum():
        name = "x" + name
    return name[:112].rstrip(".") or "x"


def object_name(rid: str, part: int = 1) -> str:
    """The board's file name for a rollup, without the kind; always a name
    the store takes, so a store error later is the store's, not the name's."""
    name = safe_id(rid)
    if not ID_RE.match(name) or ".." in name:     # pragma: no cover -- safe_id makes it so
        raise HTTPException(400, "id must be a short safe name")
    return name + (f".p{part}" if part > 1 else "") + ".json"


READ_WORKERS = 16
OPEN_SUFFIX = ".open.json"      # 3.367.G
KINDS = ("day", "mission")
# The rover the pre-fleet rollups belong to: the one board, enrolled as
# `jetson` by 3.380.E. A read naming no rover is this rover's, with them.
LEGACY_ROVER = "jetson"


def container_for(kind: str, rover: Optional[str]) -> str:
    """3.380.K: a rover's own container for a kind, or the pre-fleet one."""
    return CONTAINER + kind + (f".{check_rover(rover)}" if rover else "")


def _first_day(now: float, days: int) -> str:
    import datetime as dt
    return (dt.datetime.fromtimestamp(now, tz=dt.timezone.utc).date()
            - dt.timedelta(days=days - 1)).strftime("%Y%m%d")


def read_window(store, now: float, days: int, rover: Optional[str] = None,
                legacy: bool = False) -> list:
    """Every stored rollup that may fall in the window. The day is read off
    the object's name where it has one (a day's id, a mission id's start),
    so older objects are never fetched; any other name is read and left to
    `hw_trends` to place.

    3.380.K: one rover's containers, plus the pre-fleet rows that name it,
    plus, with `legacy`, the pre-fleet rows that name no rover (the one
    board before the fleet). With no `rover`, LEGACY_ROVER with `legacy`.
    A name held in both is the rover's copy: `hw_trends` combines a day's
    parts, so a copy read twice would count twice."""
    if rover is None:
        rover, legacy = LEGACY_ROVER, True
    first = _first_day(now, days)
    wanted = []                                   # (container, name, rover filter or None)
    for kind in KINDS:
        sources = [(container_for(kind, rover), None),
                   (container_for(kind, None), {rover, None} if legacy else {rover})]
        own = set()
        for container, only in sources:
            try:
                names = store.list_names(container, suffix=".json")
            except FileNotFoundError:
                continue
            for name in names:
                m = re.match(r"^(\d{8})", name)
                if m and m.group(1) < first:
                    continue
                if only is None:
                    own.add(name)
                elif name in own:
                    continue                      # the rover's own copy wins
                wanted.append((container, name, only))

    def read(item):
        container, name, only = item
        try:
            row = store.read_json(container, name)
        except (FileNotFoundError, ValueError):
            return None
        if only is not None and (not isinstance(row, dict) or row.get("rover") not in only):
            return None
        return row
    with ThreadPoolExecutor(max_workers=READ_WORKERS) as pool:
        return [r for r in pool.map(read, wanted) if isinstance(r, dict)]


# 3.387: the board's newest row, trimmed, posted every 30 s and written over
# one object per rover. Its old versions expire after a day under the
# recordings bucket's `recordings/metrics-hw-now` rule
# (cloudformation/recordings-s3.yaml), so nothing builds up.
NOW_CONTAINER = METRICS_PREFIX + "hw-now"
NOW_NAME = "latest.json"
NOW_MAX_BYTES = 4 * 1024
# The metric families a snapshot may carry (`tools/jetson/hw_rollup.py`'s
# `metrics_of` names); any other is dropped, as is any unlisted top-level key.
NOW_FAMILIES = ("temp.", "power.", "cpu.", "gpu.", "mem.", "fan.", "throttle.", "load.", "proc.")
NOW_METRIC_RE = re.compile(r"[a-z]+\.[A-Za-z0-9_.-]{1,48}")     # fullmatch: no trailing newline


class HwNow(BaseModel):
    """One snapshot. Unlisted keys are dropped, not refused: the board's
    logger may grow a field before the walks Lambda is deployed."""
    model_config = {"extra": "ignore"}
    schema_version: Literal[1] = Field(alias="schema")
    wall: float = FINITE
    uptime_s: Optional[float] = Field(default=None, allow_inf_nan=False)
    boot_id: Optional[str] = Field(default=None, max_length=64)
    mission_id: Optional[str] = Field(default=None, max_length=160)
    metrics: dict[str, tuple[Annotated[float, FINITE], Annotated[str, Field(max_length=8)]]] = \
        Field(max_length=120)


def now_container(rover: Optional[str]) -> str:
    return NOW_CONTAINER + "." + check_rover(rover or LEGACY_ROVER)


SUMMARY_CONTAINER = METRICS_PREFIX + "hw-summary"
SUMMARY_DAYS = 90


class SummaryRequest(BaseModel):
    model_config = {"extra": "forbid"}
    scope: Literal["mission", "day", "week"]
    id: str = Field(min_length=1, max_length=160)
    again: bool = False


PENDING_S = 180                 # a marker older than this is a call that died


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def summary_name(scope: str, rid: str) -> str:
    """A readable name plus a hash of the whole id: `safe_id` alone maps
    "a b" and "a_b" (and two ids sharing 112 characters) to one file."""
    return f"{scope}-{safe_id(rid)[:80]}-{_sha(rid)[:12]}.json"


def register_hw_rollup_routes(app, store, require_secret,
                              summary_client: Optional[Callable] = None,
                              model_id: Optional[str] = None,
                              require_rover: Optional[Callable] = None) -> APIRouter:
    """Mount POST /metrics/hw-rollups, POST/GET /metrics/hw-now (3.387), GET /metrics/hw-trends and
    POST/GET /metrics/hw-summary on `app`. `summary_client()` makes the
    Bedrock client for a summary (a test passes a fake); `model_id` is the
    walks service's judge model. `store` is the walks'
    `control/walk_store.py` backend: a local directory in development, the
    recordings bucket in Lambda. `require_rover` is the rover-token
    dependency for the post (3.380.G); by default one on the registry beside
    `store`."""
    router = APIRouter()
    if require_rover is None:
        require_rover = make_require_rover(lambda: registry_for(store))

    @router.post("/metrics/hw-rollups")
    async def put_rollup(request: Request, rover: str = Depends(require_rover)):
        raw = await request.body()
        if len(raw) > MAX_BODY_BYTES:
            raise HTTPException(413, f"a rollup is at most {MAX_BODY_BYTES} bytes")
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise HTTPException(400, "not JSON")
        if not isinstance(body, dict):
            raise HTTPException(400, "not a rollup")
        try:
            rollup = HwRollup.model_validate(body)
        except ValidationError as e:
            raise HTTPException(422, f"not a rollup: {e.error_count()} error(s)")
        name = object_name(rollup.id, rollup.part)
        if rollup.open:
            name = name[:-len(".json")] + OPEN_SUFFIX
        row = rollup.model_dump(by_alias=True)
        if not rollup.open:
            row.pop("open", None)                 # a closed copy has no `open` key at all
        row["stored_at"] = time.time()
        row["rover"] = rover
        # 3.380.K: a rover's own container, so 100 rovers each keep their
        # own day. Since 3.380.E only a rover token posts; the pre-fleet
        # containers keep the rows the walks secret stored before it.
        container = container_for(rollup.kind, rover)
        try:
            # 3.380.G: one rover may not replace another's rollup. A row from
            # before the fleet names no rover and may be replaced. Since K
            # only the pre-fleet containers can hold another rover's row.
            try:
                held = store.read_json(container, name)
            except Exception as e:                # noqa: BLE001 -- review: an S3 read error is the store's
                raise HTTPException(503, f"rollup store unreadable: {type(e).__name__}")
            if isinstance(held, dict) and held.get("rover") not in (None, rover):
                raise HTTPException(409, "another rover stored this rollup")
            store.write_json(container, name, row)
        except (WalkStoreError, OSError) as e:    # review: the name was checked; this is the store
            raise HTTPException(503, f"rollup store unwritable: {type(e).__name__}")
        return {"stored": f"{container}/{name}"}

    @router.post("/metrics/hw-now")
    async def put_now(request: Request, rover: str = Depends(require_rover)):
        """3.387: the board's newest row, trimmed (`tools/jetson/hw_metrics.py`
        `snapshot`). Written over the rover's one object; a rover writes only
        its own, because the container comes from its token."""
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > NOW_MAX_BYTES:
            raise HTTPException(413, f"a snapshot is at most {NOW_MAX_BYTES} bytes")
        raw = await request.body()
        if len(raw) > NOW_MAX_BYTES:
            raise HTTPException(413, f"a snapshot is at most {NOW_MAX_BYTES} bytes")
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise HTTPException(400, "not JSON")
        if not isinstance(body, dict):
            raise HTTPException(400, "not a snapshot")
        try:
            snap = HwNow.model_validate(body)
        except ValidationError as e:
            raise HTTPException(422, f"not a snapshot: {e.error_count()} error(s)")
        row = snap.model_dump(by_alias=True)
        row["metrics"] = {k: list(v) for k, v in snap.metrics.items()
                          if k.startswith(NOW_FAMILIES) and NOW_METRIC_RE.fullmatch(k)}
        row["stored_at"] = time.time()
        row["rover"] = rover
        try:
            store.write_json(now_container(rover), NOW_NAME, row)
        except Exception as e:                    # noqa: BLE001 -- the store's, never a bare 500
            raise HTTPException(503, f"snapshot store unwritable: {type(e).__name__}")
        return {"stored": f"{now_container(rover)}/{NOW_NAME}"}

    @router.get("/metrics/hw-now", dependencies=[Depends(require_secret)])
    def get_now(rover: Optional[str] = Query(None, max_length=32)):
        """3.387: the rover's latest snapshot with `age_s`, the server's clock
        minus the time the server stored it (never the board's own clock,
        which a skewed or wrong board could set ahead: review of A); 404
        when none was ever stored. No rover is
        LEGACY_ROVER, as in the trends read."""
        container = now_container(rover)
        try:
            row = store.read_json(container, NOW_NAME)
        except FileNotFoundError:
            row = None
        except Exception as e:                    # noqa: BLE001
            raise HTTPException(503, f"snapshot store unreadable: {type(e).__name__}")
        if not isinstance(row, dict) or not isinstance(row.get("stored_at"), (int, float)):
            raise HTTPException(404, "no snapshot from that rover")
        metrics = row.get("metrics") if isinstance(row.get("metrics"), dict) else {}
        return JSONResponse({**row, "age_s": round(time.time() - row["stored_at"], 1),
                             "checks": hw_trends.now_checks(metrics)})

    @router.get("/metrics/hw-trends", dependencies=[Depends(require_secret)])
    def get_trends(days: int = Query(14, ge=1, le=90),
                   rover: Optional[str] = Query(None, max_length=32),
                   legacy: bool = False):
        """3.367: the window's days, missions, weeks, KPIs and flags
        (`control/hw_trends.py`), for the Lab console's Board health tab.
        3.380.K: `rover` picks one rover's rollups (`read_window`); none
        is LEGACY_ROVER's with the pre-fleet rows."""
        if rover is not None:
            check_rover(rover)
        now = time.time()
        rollups = _read_or_503(now, days, rover, legacy)
        return JSONResponse(hw_trends.trends(rollups, now, days))

    def _read_or_503(now, days, rover=None, legacy=False):
        # The baseline days too (hw_trends.BASELINE_DAYS). Any store failure,
        # botocore's included, is the store's: 503, never a bare 500.
        try:
            return read_window(store, now, days + hw_trends.BASELINE_DAYS, rover=rover, legacy=legacy)
        except Exception as e:                    # noqa: BLE001 -- named in the answer
            raise HTTPException(503, f"rollup store unreadable: {type(e).__name__}")

    def _saved(name, rid):
        """The saved object for this exact id, or None. A file whose `id` is
        another period's is not this one's (two ids sharing a safe name)."""
        try:
            saved = store.read_json(SUMMARY_CONTAINER, name)
        except Exception as e:                    # noqa: BLE001
            raise HTTPException(503, f"summary store unreadable: {type(e).__name__}")
        if not isinstance(saved, dict) or saved.get("id") != rid:
            return None
        return saved

    def _pending(saved, now):
        return bool(saved and saved.get("pending")
                    and isinstance(saved.get("started_at"), (int, float))
                    and now - saved["started_at"] < PENDING_S)

    def _period_input(scope, rid, now):
        """The model's input for a period as of now: (data, previous, flags)."""
        trends = hw_trends.trends(_read_or_503(now, SUMMARY_DAYS), now, SUMMARY_DAYS)
        rollup, previous, flags = hw_summary.pick(trends, scope, rid)
        if rollup is None:
            raise HTTPException(404, f"no {scope} {rid!r} in the last {SUMMARY_DAYS} days")
        return hw_summary.build_input(rollup, previous, flags), previous, flags

    @router.get("/metrics/hw-summary", dependencies=[Depends(require_secret)])
    def get_summary(scope: Literal["mission", "day", "week"], id: str = Query(min_length=1, max_length=160)):
        """The saved summary (200, with `stale` when the period's metrics
        have changed since it was written), one being written (202), or
        none (404). Never a model call."""
        now = time.time()
        saved = _saved(summary_name(scope, id), id)
        if _pending(saved, now):
            return JSONResponse({"pending": True, "started_at": saved["started_at"]}, status_code=202)
        if not saved or not saved.get("text"):
            raise HTTPException(404, "no summary saved for that period")
        try:
            data, _, _ = _period_input(scope, id, now)
            stale = _sha(data) != saved.get("input_sha")
        except HTTPException:
            stale = None                          # cannot tell; the text still stands
        return {**saved, "saved": True, "stale": stale}

    @router.post("/metrics/hw-summary", dependencies=[Depends(require_secret)])
    def post_summary(req: SummaryRequest):
        """3.367.C: one paid call for a period with no saved summary, or with
        `again` when the saved one is stale; never on its own. A marker is
        written before the call, so a second click or tab while it runs
        gets 202, not a second call; the answer is saved before it is
        returned, so a gateway timeout loses nothing a GET cannot read."""
        name = summary_name(req.scope, req.id)
        now = time.time()
        saved = _saved(name, req.id)
        if _pending(saved, now):
            return JSONResponse({"pending": True, "started_at": saved["started_at"]}, status_code=202)
        data, previous, flags = _period_input(req.scope, req.id, now)
        sha = _sha(data)
        if saved and saved.get("text") and (not req.again or saved.get("input_sha") == sha):
            return {**saved, "saved": True, "stale": saved.get("input_sha") != sha}
        size = len(data.encode("utf-8"))
        if size > hw_summary.MAX_INPUT_BYTES:
            raise HTTPException(413, "that period's metrics are too large to summarise")
        if summary_client is None or not model_id:
            raise HTTPException(503, "summaries are not configured here")
        try:
            store.write_json(SUMMARY_CONTAINER, name, {"pending": True, "started_at": now,
                                                       "scope": req.scope, "id": req.id})
        except Exception as e:                    # noqa: BLE001 -- no marker, no call
            raise HTTPException(503, f"summary store unwritable: {type(e).__name__}")
        try:
            out = hw_summary.summarise(summary_client(), model_id, data, time.time)
        except Exception as e:                    # noqa: BLE001 -- named in the answer, nothing saved
            _restore(name, saved, req)
            raise HTTPException(502, f"the model call failed: {type(e).__name__}")
        out.update({"scope": req.scope, "id": req.id, "input_bytes": size, "input_sha": sha,
                    "previous_id": previous.get("id") if previous else None,
                    "flags": len(flags)})
        try:
            store.write_json(SUMMARY_CONTAINER, name, out)
        except Exception as e:                    # noqa: BLE001 -- the call was paid: still shown
            out["save_error"] = f"not saved: {type(e).__name__}"
            _restore(name, saved, req)            # else the marker says "writing" for PENDING_S
        return {**out, "saved": False, "stale": False}

    def _restore(name, saved, req):
        """Put back what was there before the marker (an older summary, or a
        cleared marker), so a failed call neither blocks nor loses one."""
        try:
            store.write_json(SUMMARY_CONTAINER, name, saved or {"pending": False, "scope": req.scope,
                                                                "id": req.id})
        except Exception:                         # noqa: BLE001 -- the marker expires (PENDING_S)
            pass

    app.include_router(router)
    return router
