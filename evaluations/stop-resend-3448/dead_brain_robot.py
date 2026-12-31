# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448.B: silent_robot.py, which can fall silent exactly at a start's resume
(dead_brain.py starts it). RUN_DIR/at_resume, used once:
`frozen`: the process stops itself (SIGSTOP) with the resume read and not handled yet.
`lost`: the resume is handled, its answer never leaves, and all after it is dropped."""
import asyncio
import os
import signal

from silent_robot import SILENT
from silent_robot import app as real
from slow_robot import RUN_DIR

AT_RESUME = RUN_DIR / "at_resume"


async def _no_send(_message):
    pass


async def app(scope, receive, send):
    if scope["type"] == "http" and scope["path"] == "/autonomy/resume" and AT_RESUME.exists():
        how = AT_RESUME.read_text()
        AT_RESUME.unlink()
        if how == "frozen":
            os.kill(os.getpid(), signal.SIGSTOP)
        else:
            await real(scope, receive, _no_send)
            SILENT.write_text("all")
            while SILENT.exists():
                await asyncio.sleep(0.01)
            return
    await real(scope, receive, send)
