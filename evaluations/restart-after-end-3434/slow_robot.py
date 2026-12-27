# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The real robot server with `GET /world/map` held MAP_HOLD_S before it is
answered (3.434.B's harness). 3.434.F: every POST and its answer logged to
RUN_DIR/posts; with SAMPLE, when the wheels began to turn and stood, to
RUN_DIR/motion; one wheel /action held WIRE_HOLD_S on its way in, once RUN_DIR/hold is
there; every request held SLOW_S once RUN_DIR/armed is.

    MAP_HOLD_S=1 RUN_DIR=/tmp/x uvicorn slow_robot:app   (run.py starts it)
"""
import asyncio
import itertools
import json
import os
import threading
import time
from pathlib import Path

from robot.server import app as robot_app

HOLD_S = float(os.environ.get("MAP_HOLD_S", "0"))
WIRE_HOLD_S = float(os.environ.get("WIRE_HOLD_S", "0"))
SLOW_S = float(os.environ.get("SLOW_S", "0"))
RUN_DIR = Path(os.environ["RUN_DIR"])
SAMPLE_S = 0.005
WHEELS = ("FORWARD", "REVERSE", "LEFT", "RIGHT")
_n = itertools.count()


def _log(name, **row):
    with open(RUN_DIR / name, "a") as f:
        f.write(json.dumps(row) + "\n")


def _sample():
    """The simulator's own wheels: a command set, or a wheel turned since."""
    body = robot_app.state.safety.robot
    was, last = False, None
    while True:
        w = body.get_wheel_state()
        if not w.get("usable"):             # one bad read, or the body closed: the last word stands
            time.sleep(SAMPLE_S)
            continue
        at = (w["left"]["position_rad"], w["right"]["position_rad"])
        moving = bool(w["left"]["velocity_rad_s"] or w["right"]["velocity_rad_s"]
                      or (last is not None and at != last))
        if moving != was:
            _log("motion", t=time.time(), moving=moving)
        was, last = moving, at
        time.sleep(SAMPLE_S)


if os.environ.get("SAMPLE"):
    threading.Thread(target=_sample, daemon=True).start()


async def _next(got, rest):
    return got.pop(0) if got else await rest()


async def app(scope, receive, send):
    if scope["type"] != "http":
        return await robot_app(scope, receive, send)
    path, post = scope["path"], scope["method"] == "POST"
    n, t_in, answer = next(_n), time.time(), []
    if SLOW_S and (RUN_DIR / "armed").exists():
        await asyncio.sleep(SLOW_S)
    if path == "/world/map" and HOLD_S:
        await asyncio.sleep(HOLD_S)
    if (WIRE_HOLD_S and path == "/action" and (RUN_DIR / "hold").exists()
            and not (RUN_DIR / "held").exists()):
        got = [await receive()]         # it reached this server whole; only its handling waits
        while got[-1].get("more_body"):
            got.append(await receive())
        rest, again = receive, list(got)
        receive = lambda: _next(again, rest)  # noqa: E731
        if json.loads(b"".join(m.get("body", b"") for m in got))["action"] in WHEELS:
            (RUN_DIR / "held").touch()
            await asyncio.sleep(WIRE_HOLD_S)
    if post:
        driver = dict(scope["headers"]).get(b"x-driver", b"").decode()
        _log("posts", ev="in", n=n, t=t_in, app=time.time(), path=path, driver=driver)

    async def noted(message):
        if post and message["type"] == "http.response.body":
            answer.append(message.get("body", b""))
        await send(message)

    await robot_app(scope, receive, noted)
    if post:
        _log("posts", ev="out", n=n, t=time.time(), path=path,
             body=b"".join(answer).decode(errors="replace")[:600])
