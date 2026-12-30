# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AD: a real server (`AD_APP`: `robot.server:app` or `control.brain_server:app`) with
every request timed from outside it, and its reads slowed on demand.

From `evaluations/stop-outlives-3454/arrivals.py` on `origin/plan/3.454-stop-outlives-person-verb`
at `c85e9e6e2`: that one prints the POSTs alone. This one prints a line as each request arrives, and one
as it is answered or its caller hangs up. `PUT /__slow {"GET": s, "/path": s}` keeps each later
request that long before the server has it, on the event loop, so no thread of the server's is
used: a slow link or a slow answer, not a used-up server. Times are `time.monotonic()`.
Reads that are held are let go once `/__slow` says that they are quick again.
A POST's line also gets its `body`. `AD_BEFORE_3454=1`: the robot server as it was before 3.454, where no
request has a number that a STOP can be newer than.
"""
import asyncio
import importlib
import itertools
import json
import os
import sys
import time

module, name = os.environ["AD_APP"].split(":")
inner = getattr(importlib.import_module(module), name)
if os.environ.get("AD_BEFORE_3454") and hasattr(sys.modules[module], "_arrivals"):
    sys.modules[module]._arrivals = itertools.repeat(1)
now, ids, slow = time.monotonic, itertools.count(), {}


def tell(**k):
    sys.stdout.write(json.dumps(k) + "\n")
    sys.stdout.flush()


async def app(scope, receive, send):
    if scope["type"] != "http":
        return await inner(scope, receive, send)
    path, method = scope["path"], scope["method"]
    if path == "/__slow":
        body = (await receive()).get("body", b"{}")
        slow.clear()
        slow.update(json.loads(body))
        await send({"type": "http.response.start", "status": 204, "headers": []})
        return await send({"type": "http.response.body", "body": b""})
    head = {k.decode(): v.decode("latin-1") for k, v in scope.get("headers", ())}
    if head.get("x-driver") == "ros":
        return await inner(scope, receive, send)
    n, answer, status, over = next(ids), "", None, False
    tell(id=n, t=now(), m=method, p=path, driver=head.get("x-driver", ""), conn=scope.get("client"))

    async def heard():
        got = await receive()
        if method == "POST" and got["type"] == "http.request" and got.get("body"):
            tell(id=n, body=got["body"][:300].decode("utf-8", "replace"))
        if got["type"] == "http.disconnect" and not over:
            tell(id=n, hung_up=now())
        return got

    async def said(msg):
        nonlocal answer, status, over
        await send(msg)
        if msg["type"] == "http.response.start":
            status = msg["status"]
        elif msg["type"] == "http.response.body":
            if method == "POST":
                answer += msg.get("body", b"").decode("utf-8", "replace")
            if not msg.get("more_body"):
                over = True
                tell(id=n, end=now(), status=status, answer=answer[:300])
    wait = slow.get(path, slow.get(method, 0))
    if wait and method != "OPTIONS":
        end = now() + wait
        # a read is let go as soon as the reads are quick again
        while now() < end and not (method == "GET" and not slow.get(path, slow.get(method, 0))):
            await asyncio.sleep(max(0, min(0.05, end - now())))
    await inner(scope, heard, said)
