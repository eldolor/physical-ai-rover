# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The autopilot, dying half way through a status answer in a search: a test's
helper only.

`tests/test_ui_twin_stuck_3399.py` serves this app. A page's read is cut off
like this when the autopilot is killed, a few times in a hundred. Here the
first status read in a search always is."""
import asyncio
import os
import signal

from control.brain_server import app


class _DieInStatus:
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        runner = app.state.brain_state.get("runner") if scope["type"] == "http" else None
        if (runner is None or not runner.is_running() or scope["method"] != "GET"
                or scope["path"] != "/mission/status"):
            return await self.inner(scope, receive, send)

        async def cut(message):
            if message["type"] == "http.response.body":
                await send({**message, "body": message["body"][:20], "more_body": True})
                await asyncio.sleep(0.1)            # on the wire before it dies
                os.kill(os.getpid(), signal.SIGKILL)
            await send(message)
        await self.inner(scope, receive, cut)


app.add_middleware(_DieInStatus)
