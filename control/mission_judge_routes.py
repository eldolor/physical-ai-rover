# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
mission_judge_routes.py

3.373.E (docs/plans/ros-alignment/3.373-mission-recording.md): a recorded
mission or survey judged by one or more cloud models a person picks, mounted
by the walks service (`control/admin_server.py`).

    GET  /recording/missions/{mission}/judges            the card, free
    GET  /recording/missions/{mission}/judges/estimate   what it would spend, free
    POST /recording/missions/{mission}/judges            asks the models, PAID

The opinions and how they are compared are `control/walk_eval.py`'s, pure.
This module reads the record, spends, and stores one `judge-<model>.json` per
model beside it. Nothing here averages two models, and a model's file is
written only by asking that model.

Spending: the POST carries the number of calls the person confirmed and is
refused when the server counts another. A call that Bedrock refused unbilled
(throttled, unavailable) is tried again; one that timed out may have been
billed and is not.
"""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional

from fastapi import Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from control import admin_prices, walk_eval
from control.walk_store import LocalWalkStore, S3WalkStore, WalkStore, WalkStoreError

logger = logging.getLogger("admin_server")

MISSIONS_PREFIX = "missions"         # beside recordings/ in the bucket (3.373.A)
JUDGE_PREFIX = "judge-"
FRAME = re.compile(r"^frame-\d+\.(jpg|png|webp)$")
MEDIA = {"jpg": "jpeg", "png": "png", "webp": "webp"}

WORKERS = 8                          # paid calls in flight, all models together
# No call starts later than this after the first; one in flight runs out in
# READ_TIMEOUT_S. Far inside the walks Lambda's 900 s.
DEADLINE_S = 240.0
READ_TIMEOUT_S = 90
UNBILLED = ("ThrottlingException", "ServiceUnavailableException", "ModelNotReadyException")
ATTEMPTS = 4


class JudgeRequest(BaseModel):
    model_ids: list[str]
    calls: int                       # what the person confirmed


def mission_store(store: WalkStore, config: dict) -> WalkStore:
    """Where mission records live, on the walks' own backend."""
    if isinstance(store, S3WalkStore):
        return S3WalkStore(store.bucket, prefix=MISSIONS_PREFIX, client=store._client)
    return LocalWalkStore(config["mission_record_dir"])


def _folder(missions: WalkStore, mission: str) -> WalkStore:
    """A record's own folders (sensors/, what-i-saw/) as containers: a store
    takes no path separator in a name."""
    if isinstance(missions, S3WalkStore):
        return S3WalkStore(missions.bucket, prefix=f"{missions.prefix}/{mission}", client=missions.client)
    return LocalWalkStore(missions.root / mission)


def judge_file(model_id: str) -> str:
    return JUDGE_PREFIX + re.sub(r"[^A-Za-z0-9._-]", "_", model_id) + ".json"


def bedrock_client(model_id: str):
    """botocore's own retries are off: it retries a read timeout, and that
    call may have been billed. `_ask` retries what is not."""
    import boto3
    from botocore.config import Config
    return boto3.client(
        "bedrock-runtime", region_name=admin_prices.MODELS["bedrock"]["regions"].get(model_id),
        config=Config(retries={"total_max_attempts": 1}, read_timeout=READ_TIMEOUT_S))


def _pause(seconds: float) -> None:
    time.sleep(seconds)              # its own name, so a test can skip the wait


def _ask(client, model_id: str, image: bytes, meta: dict, pick: dict, deadline: float) -> tuple:
    """`walk_eval.judge_step`, never raising. An error is named by its code
    only: AWS puts the account id in its messages."""
    error = "not sent: the deadline passed"
    for attempt in range(ATTEMPTS):
        if time.monotonic() >= deadline:
            break
        try:
            return walk_eval.judge_step(client, model_id, image,
                                        MEDIA[pick["file"].rsplit(".", 1)[-1]], meta, pick)
        except Exception as e:  # noqa: BLE001 -- one step's failure is that step's
            resp = getattr(e, "response", None)
            code = (resp.get("Error") or {}).get("Code") if isinstance(resp, dict) else None
            error = str(code or type(e).__name__)
            logger.warning("mission judge %s failed on %s: %s", model_id, pick["file"], error)
            if code not in UNBILLED:
                break
            if attempt < ATTEMPTS - 1:
                _pause(2 ** attempt + random.uniform(0, 0.5))
    return None, error, None


def register_mission_judge_routes(app, missions: WalkStore, require_secret: Callable, *,
                                  enabled: Callable[[], bool], sample: Callable[[], int],
                                  client: Callable = lambda model_id: bedrock_client(model_id)) -> None:
    asking: set = set()              # (mission, model) being asked by this process
    lock = threading.Lock()

    def read_lines(mission: str, name: str) -> Optional[list]:
        try:
            text = missions.read_text(mission, name)
        except FileNotFoundError:
            return None
        rows = []
        for line in text.splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue             # a kill cut the last line
        return [r for r in rows if isinstance(r, dict)]

    def load(mission: str) -> tuple:
        """(meta, trace, the sampled steps), or 400/404."""
        try:
            meta = missions.read_json(mission, "meta.json")
        except WalkStoreError:
            raise HTTPException(status_code=400, detail="Bad mission name.")
        if not walk_eval.is_mission(meta):
            raise HTTPException(status_code=404, detail="No such mission.")
        trace = read_lines(mission, "trace.jsonl") or []
        frames = {name for name, _ in missions.list_files(mission) if FRAME.match(name)}
        return meta, trace, walk_eval.judge_steps(trace, frames, sample())

    def card(mission: str, meta: dict, trace: list) -> dict:
        """`score_mission()` as 3.373.D left it: no model in it."""
        inside = _folder(missions, mission)
        robot = read_lines(mission, "robot.jsonl")
        if robot is None and inside.file_exists("sensors", "scan.jsonl"):
            robot = []               # that server was writing: no refusal, so no file
        return walk_eval.score_mission(meta, trace, robot,
                                       inside.read_json("what-i-saw", "report.json"),
                                       inside.read_json("what-i-saw", "debrief.json"))

    def stored(mission: str) -> dict:
        out = {}
        for name in missions.list_names(mission, JUDGE_PREFIX, ".json"):
            r = missions.read_json(mission, name)
            if isinstance(r, dict) and isinstance(r.get("steps"), list) and r.get("model_id"):
                out[r["model_id"]] = r
        return out

    def state(mission: str, scored: dict, picks: list, judges: dict) -> dict:
        now = (walk_eval.MISSION_JUDGE_VERSION, [p["seq"] for p in picks])
        ordered = [{**judges[m], "stale": (judges[m].get("version"), judges[m].get("sample")) != now}
                   for m in sorted(judges)]
        return {"mission": mission, "card": scored, "steps": len(picks),
                "judge_enabled": enabled(), "choices": admin_prices.judge_choices(),
                "judges": ordered, "agreement": walk_eval.judge_agreement(ordered)}

    def picked(model_ids: list) -> list:
        ids = list(dict.fromkeys(model_ids))
        known = {c["id"] for c in admin_prices.judge_choices()}
        if not ids or not set(ids) <= known:
            raise HTTPException(status_code=422, detail="Pick one or more of the listed models.")
        return ids

    def keep(mission: str, new: dict) -> dict:
        """Store one model's answers, and return what its file now holds. An
        incomplete answer never replaces a complete one, even one to older
        steps: it is noted on it. The calls are paid by now, so nothing here
        raises."""
        name = judge_file(new["model_id"])
        try:
            # A whole answer replaces the file whatever it held, so it is
            # stored even when the old one cannot be read.
            old = missions.read_json(mission, name) if new["score"] is None else None
            if isinstance(old, dict) and old.get("score") is not None:
                new = {**old, "last_incomplete": {k: new[k] for k in
                                                  ("judged_at", "asked", "answered", "usage")}}
            if not missions.file_exists(mission, "meta.json"):
                logger.warning("%s was deleted while it was judged; %s not stored", mission, name)
                return {**new, "not_stored": True}
            missions.write_json(mission, name, new)
        except Exception as e:  # noqa: BLE001
            logger.warning("could not store %s for %s: %s", name, mission, type(e).__name__)
            return {**new, "not_stored": True}
        return new

    @app.get("/recording/missions/{mission}/judges", dependencies=[Depends(require_secret)])
    def mission_judges(mission: str):
        meta, trace, picks = load(mission)
        return JSONResponse(state(mission, card(mission, meta, trace), picks, stored(mission)))

    @app.get("/recording/missions/{mission}/judges/estimate", dependencies=[Depends(require_secret)])
    def mission_judges_estimate(mission: str, model_id: list[str] = Query(default=[])):
        """One row per model, in the walk estimate's shape, so the console's
        one confirm names both."""
        ids = picked(model_id)
        _, _, picks = load(mission)
        calls = len(picks) if enabled() else 0
        tokens = {"input": admin_prices.MISSION_JUDGE_IN_TOKENS, "output": admin_prices.JUDGE_OUT_TOKENS}
        return {"mission": mission, "steps": len(picks), "calls": calls * len(ids), "estimates": [
            {"action": "judge", "calls": calls, "navigate_calls": 0, "judge_calls": calls,
             "judge_enabled": enabled(), "upper_bound": False, "model_id": None,
             "judge_model_id": m, "tokens_per_call": tokens,
             "usd": admin_prices.cost_usd(calls, m, tokens)} for m in ids]}

    @app.post("/recording/missions/{mission}/judges", dependencies=[Depends(require_secret)])
    def judge_mission(mission: str, req: JudgeRequest):
        ids = picked(req.model_ids)
        if not enabled():
            raise HTTPException(status_code=409, detail="The judge is off on this server.")
        try:
            meta, trace, picks = load(mission)
        except HTTPException:
            raise
        except Exception as e:  # noqa: BLE001 -- a store that cannot answer
            raise HTTPException(status_code=503, detail=f"The record could not be read ({type(e).__name__}). "
                                                        "No model was asked.")
        if not picks:
            raise HTTPException(status_code=409, detail="No step of this mission has a frame to judge.")
        if req.calls != len(picks) * len(ids):
            raise HTTPException(status_code=409, detail=(
                f"This would make {len(picks) * len(ids)} calls, not the {req.calls} confirmed. Ask again."))
        # Everything that can fail comes before anything is spent, and says so:
        # the card waits on any other 5xx, whose calls may have been made.
        # Every model gets the same bytes, read once.
        try:
            images = [missions.read_bytes(mission, p["file"]) for p in picks]
            scored = card(mission, meta, trace)
            clients = {m: client(m) for m in ids}
        except Exception as e:  # noqa: BLE001
            logger.warning("mission judge could not start on %s: %s", mission, type(e).__name__)
            raise HTTPException(status_code=503, detail=f"The judging could not start ({type(e).__name__}). "
                                                        "No model was asked.")
        with lock:
            if any((mission, m) in asking for m in ids):
                raise HTTPException(status_code=409, detail="This mission is being judged already.")
            asking.update((mission, m) for m in ids)
        try:
            deadline = time.monotonic() + DEADLINE_S
            done = {}
            with ThreadPoolExecutor(max_workers=WORKERS) as pool:
                futures = {m: [pool.submit(_ask, clients[m], m, image, meta, p, deadline)
                               for p, image in zip(picks, images, strict=True)] for m in ids}
                for m in ids:        # stored as each model finishes, not at the end
                    record = walk_eval.mission_judge_record(m, picks, [f.result() for f in futures[m]])
                    done[m] = keep(mission, {**record, "judged_at": round(time.time(), 3)})
        finally:
            with lock:
                asking.difference_update((mission, m) for m in ids)
        try:
            judges = stored(mission)
        except Exception as e:  # noqa: BLE001 -- the answers are paid for: return them
            logger.warning("could not list %s's judges: %s", mission, type(e).__name__)
            judges = {}
        return JSONResponse(state(mission, scored, picks, {**judges, **done}))
