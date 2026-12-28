# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The autopilot, answering a status asked for in a search only once the search
has ended: a test's helper only.

`tests/test_ui_twin_stuck_3399.py`'s `shut_down_in_a_read` fixture serves this
app. A page's read already being served as the autopilot is told to stop is
answered after the mission's end, a few times in a hundred. Here it always is.
The end and the answer are the autopilot's own. `status-held` in its working
directory says that a read is waiting."""
import asyncio
import pathlib

from control.brain_server import app


class _HoldStatus:
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "GET" and scope["path"] == "/mission/status":
            runner = app.state.brain_state.get("runner")
            if runner is not None and runner.is_running():
                pathlib.Path("status-held").touch()
                while runner.is_running():
                    await asyncio.sleep(0.005)
        await self.inner(scope, receive, send)


app.add_middleware(_HoldStatus)
