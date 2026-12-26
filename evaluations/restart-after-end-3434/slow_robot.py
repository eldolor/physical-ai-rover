# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The real robot server with `GET /world/map` held MAP_HOLD_S before it is
answered, and the time of every stop logged to STOP_LOG (3.434.B's harness).

    MAP_HOLD_S=1 uvicorn slow_robot:app   (run.py starts it)
"""
import asyncio
import os
import time

from robot.server import app as robot_app

HOLD_S = float(os.environ.get("MAP_HOLD_S", "0"))
STOP_LOG = os.environ["STOP_LOG"]


async def app(scope, receive, send):
    if scope["type"] == "http":
        path = scope["path"]
        if path == "/world/map" and HOLD_S:
            await asyncio.sleep(HOLD_S)
        if scope["method"] == "POST":
            with open(STOP_LOG, "a") as f:
                f.write(f"{time.time():.4f} {path}\n")
    await robot_app(scope, receive, send)
