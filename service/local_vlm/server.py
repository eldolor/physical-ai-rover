# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
service/local_vlm/server.py

3.80.B (`docs/plans/ros-alignment/3.80-tiered-identity.md`): the local VLM
tier as its own process, so an OOM kill takes it and nothing else.

    LOCAL_VLM_ENGINES=~/bench-378/ws91/q25VE/engines \\
    LOCAL_VLM_EDGELLM=~/bench-378/ell91 \\
        python -m service.local_vlm.server

`POST /identity` answers 3.48's arrival question with the raw score; the
brain applies 3.80's thresholds. `POST /direction` (3.80.F) answers the
search question, one word of `left`, `right`, `forward`. A 503 means the VLM is absent. If the driver
dies, this process exits non-zero and systemd decides whether to start it
again (`tools/jetson/systemd/picar-local-vlm.service`).
"""

from __future__ import annotations

import base64
import contextlib
import binascii
import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from robot.identity import MissionTraceMiddleware, configure_logging
from robot.secret_gate import gate_admits, refuse_unusable_secret
from service.local_vlm.driver import DriverGone, EdgeDriver

logger = logging.getLogger("local_vlm")

DEFAULT_PORT = 8005
READY_TIMEOUT_S = 300.0  # VE loads in ~40 s idle; 3.78.F saw 70 s under load
MAX_DEADLINE_S = 30.0


# A 640x480 frame is ~60 KB; the cap keeps a bad caller from filling
# /dev/shm, which is RAM.
MAX_IMAGE_B64 = 4_000_000


class IdentityRequest(BaseModel):
    image_b64: str = Field(max_length=MAX_IMAGE_B64)
    target: str = Field(min_length=1, max_length=200)
    deadline_s: float = Field(default=3.0, gt=0, le=MAX_DEADLINE_S)
    # 3.80.D: a sighting also wants the box (a yes is read on until it closes).
    box: bool = False


def require_secret(x_app_secret: str = Header(default="")):
    """The gate's one rule (`robot/secret_gate.py`, 3.267 open work 7): inert
    when APP_SHARED_SECRET is unset or empty, closed when it is blank, and a
    non-ASCII secret in either form a client sends it. /health stays open."""
    if not gate_admits(x_app_secret, os.environ.get("APP_SHARED_SECRET", "")):
        raise HTTPException(status_code=401, detail="Missing or invalid x-app-secret header.")


def _exit_on_death() -> None:  # pragma: no cover -- ends the process
    logger.error("the driver is gone; exiting so systemd decides on a restart")
    logging.shutdown()
    os._exit(3)


# Between seeing the driver gone and ending the process: long enough for
# the request that found it to get its 503 out.
DEATH_DELAY_S = 0.5


def create_app(make_driver: Callable[[], EdgeDriver], *, info: Optional[dict] = None,
               on_death: Callable[[], None] = _exit_on_death,
               ready_timeout_s: float = READY_TIMEOUT_S,
               watch_interval_s: float = 1.0,
               death_delay_s: float = DEATH_DELAY_S) -> FastAPI:
    refuse_unusable_secret()           # 3.267 open work 7: before the driver starts
    state: dict = {"driver": None, "load_s": None, "dead": False}

    def died(why: str) -> None:
        if not state["dead"]:
            state["dead"] = True
            logger.error("local VLM absent: %s", why)
            threading.Timer(death_delay_s, on_death).start()

    def watch(drv: EdgeDriver) -> None:
        while not state["dead"]:
            if not drv.alive:
                died(f"driver exited ({drv.proc.poll()})")
                return
            time.sleep(watch_interval_s)

    def load() -> None:
        try:
            _load()
        except Exception as e:  # noqa: BLE001 -- a driver that cannot start is a death
            logger.exception("local VLM failed to start")
            died(f"failed to start: {e}")

    def _load() -> None:
        t0 = time.monotonic()
        drv = make_driver()
        state["driver"] = drv
        if state["dead"]:  # shut down while the process was starting
            drv.close()
            return
        try:
            drv.wait_ready(ready_timeout_s)
        except DriverGone as e:
            died(str(e))
            return
        state["load_s"] = time.monotonic() - t0
        logger.info("local VLM ready in %.1f s", state["load_s"])
        watch(drv)

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        # Loaded off the event loop, so /health answers `ready: false`
        # while the engines load instead of not answering at all.
        threading.Thread(target=load, daemon=True).start()
        yield
        state["dead"] = True  # an exit we asked for is not a death
        if state["driver"] is not None:
            state["driver"].close()

    app = FastAPI(title="vision-picar local VLM", lifespan=lifespan)
    # Y18 (3.309): the brain's `x-mission-id` on every line a question logs.
    app.add_middleware(MissionTraceMiddleware)

    @app.get("/health")
    def health() -> dict:
        drv = state["driver"]
        alive = drv is not None and drv.alive and not state["dead"]
        return {"service": "local_vlm", "ready": bool(alive and drv.ready),
                "alive": alive, "load_s": state["load_s"],
                "served": drv.served if drv else 0, **(info or {})}

    def answer(req: IdentityRequest, question: str) -> dict:
        drv = state["driver"]
        if drv is None or not drv.ready or state["dead"]:
            raise HTTPException(status_code=503, detail="local VLM not ready")
        try:
            jpeg = base64.b64decode(req.image_b64, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(status_code=400, detail="image_b64 is not base64")
        if not jpeg.startswith(b"\xff\xd8"):
            raise HTTPException(status_code=400, detail="image is not a JPEG")
        started = time.monotonic()
        try:
            if question == "direction":
                got = drv.ask(jpeg, req.target, req.deadline_s, question="direction")
            else:
                got = drv.ask(jpeg, req.target, req.deadline_s, box=req.box)
        except DriverGone as e:
            died(str(e))
            raise HTTPException(status_code=503, detail="local VLM absent")
        # Y18 (3.309): one line a question, carrying the asking mission's ID.
        logger.info("%s %r: %s in %.0f ms", question, req.target,
                    got.get("status") if isinstance(got, dict) else type(got).__name__,
                    1000.0 * (time.monotonic() - started))
        return got

    @app.post("/identity", dependencies=[Depends(require_secret)])
    def identity(req: IdentityRequest) -> dict:
        return answer(req, "identity")

    @app.post("/direction", dependencies=[Depends(require_secret)])
    def direction(req: IdentityRequest) -> dict:
        """3.80.F: the search question -- `left`, `right` or `forward` --
        with the same statuses as /identity; `box` is ignored."""
        return answer(req, "direction")

    return app


def _decoder(tokenizer_path: Path) -> Callable[[int], str]:  # pragma: no cover
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(str(tokenizer_path))
    cache: dict = {}

    def decode(i: int) -> str:
        if i not in cache:
            cache[i] = tok.decode([i], skip_special_tokens=False)
        return cache[i]
    return decode


REQUIRED_ENV = ("LOCAL_VLM_ENGINES", "LOCAL_VLM_EDGELLM")


def _required_env() -> list:
    """The two directories `main()` cannot run without, in REQUIRED_ENV's
    order. One missing (unset, or empty: `Path("")` is the working
    directory) ends the program with a line that names it, not a KeyError
    (3.209.E)."""
    missing = [name for name in REQUIRED_ENV if not os.environ.get(name)]
    if missing:
        raise SystemExit(f"local VLM server: {' and '.join(missing)} must be set "
                         f"(see service/local_vlm/README.md); nothing was started")
    return [Path(os.environ[name]).expanduser() for name in REQUIRED_ENV]


def main() -> None:
    engines, edgellm = _required_env()
    _serve(engines, edgellm)


def _serve(engines: Path, edgellm: Path) -> None:  # pragma: no cover -- needs the board
    import uvicorn

    configure_logging()     # Y18 (3.309): the servers' handler, mission ID on every line
    driver = edgellm / "build/examples/llm/edgellm_identity"
    plugin = edgellm / "build/libNvInfer_edgellm_plugin.so"
    tokenizer = engines / "llm/tokenizer.json"
    decode = _decoder(tokenizer)
    log = open(os.environ.get("LOCAL_VLM_DRIVER_LOG", os.devnull), "a")

    def make() -> EdgeDriver:
        return EdgeDriver([str(driver), str(engines / "llm"), str(engines / "visual")],
                          dict(os.environ, EDGELLM_PLUGIN_PATH=str(plugin)), decode, stderr=log)

    app = create_app(make, info={"engines": str(engines), "pid": os.getpid()})
    # log_config=None: uvicorn keeps its hands off logging, so its lines go
    # through the handler above (with the mission ID) rather than its own.
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("LOCAL_VLM_PORT", DEFAULT_PORT)),
                log_level="info", log_config=None)


if __name__ == "__main__":  # pragma: no cover
    main()
