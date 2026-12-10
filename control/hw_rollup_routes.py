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
posts each one here, behind the walks secret, from its outbox, and retries
until this answers. The full per-second logs never leave the board.

Same argument as `control/metrics_routes.py`: the write path follows the
storage, and the board carries no AWS key (the user's choice, 2026-12-09).

One object per rollup, beside the mission metrics, in a container per kind:

    metrics-hw-mission/<id>.json
    metrics-hw-day/<YYYYMMDD>.json

The `metrics-` prefix keeps them out of the walks listing (`walk_store.py`'s
filter) and no walk may take it. A rollup posted twice (a retry after a lost
answer) replaces itself: the board's copy is the same file.
"""

from __future__ import annotations

import json
import re
import time
from typing import Literal, Optional

from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from control import hw_trends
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


def _first_day(now: float, days: int) -> str:
    import datetime as dt
    return (dt.datetime.fromtimestamp(now, tz=dt.timezone.utc).date()
            - dt.timedelta(days=days - 1)).strftime("%Y%m%d")


def read_window(store, now: float, days: int) -> list:
    """Every stored rollup that may fall in the window. The day is read off
    the object's name where it has one (a day's id, a mission id's start),
    so older objects are never fetched; any other name is read and left to
    `hw_trends` to place."""
    first = _first_day(now, days)
    wanted = []
    for kind in ("day", "mission"):
        container = CONTAINER + kind
        try:
            names = store.list_names(container, suffix=".json")
        except FileNotFoundError:
            continue
        for name in names:
            m = re.match(r"^(\d{8})", name)
            if m and m.group(1) < first:
                continue
            wanted.append((container, name))

    def read(item):
        try:
            return store.read_json(*item)
        except (FileNotFoundError, ValueError):
            return None
    with ThreadPoolExecutor(max_workers=READ_WORKERS) as pool:
        return [r for r in pool.map(read, wanted) if isinstance(r, dict)]


def register_hw_rollup_routes(app, store, require_secret) -> APIRouter:
    """Mount POST /metrics/hw-rollups and GET /metrics/hw-trends on `app`. `store` is the walks'
    `control/walk_store.py` backend: a local directory in development, the
    recordings bucket in Lambda."""
    router = APIRouter()

    @router.post("/metrics/hw-rollups", dependencies=[Depends(require_secret)])
    async def put_rollup(request: Request):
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
        row = rollup.model_dump(by_alias=True)
        row["stored_at"] = time.time()
        container = CONTAINER + rollup.kind
        try:
            store.write_json(container, name, row)
        except (WalkStoreError, OSError) as e:    # review: the name was checked; this is the store
            raise HTTPException(503, f"rollup store unwritable: {type(e).__name__}")
        return {"stored": f"{container}/{name}"}

    @router.get("/metrics/hw-trends", dependencies=[Depends(require_secret)])
    def get_trends(days: int = Query(14, ge=1, le=90)):
        """3.367: the window's days, missions, weeks, KPIs and flags
        (`control/hw_trends.py`), for the Lab console's Board health tab."""
        now = time.time()
        try:
            rollups = read_window(store, now, days)
        except (WalkStoreError, OSError) as e:
            raise HTTPException(503, f"rollup store unreadable: {type(e).__name__}")
        return JSONResponse(hw_trends.trends(rollups, now, days))

    app.include_router(router)
    return router
