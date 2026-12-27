# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.434's logged robot server that can fall silent (run.py starts it). While
RUN_DIR/silent is there a request is accepted, logged to RUN_DIR/unanswered and
never answered: every one, or every GET when the file says `reads`. What came in
silence is dropped, not done late."""
import asyncio
import time

from slow_robot import RUN_DIR, _log
from slow_robot import app as real

SILENT = RUN_DIR / "silent"


async def app(scope, receive, send):
    if scope["type"] == "http" and SILENT.exists():
        if SILENT.read_text() != "reads" or scope["method"] == "GET":
            _log("unanswered", t=time.time(), method=scope["method"], path=scope["path"])
            while SILENT.exists():
                await asyncio.sleep(0.01)
            return
    await real(scope, receive, send)
