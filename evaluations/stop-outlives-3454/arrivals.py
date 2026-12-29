# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.454: the real `robot.server:app` with its motion requests timed from outside the app.

    uvicorn arrivals:app --app-dir evaluations/stop-outlives-3454 --port N

It only watches. For each POST it prints a line when the server has the request (`t`), one when its
body is in and one when its answer is out (`end`, `status`) or its route raised, each with the
request's `id`: a request that is never answered has a row all the same. No route, limit or answer
is changed. Times are `time.monotonic()`, one clock for every process on the host, the fake board's
log included."""
import itertools
import json
import sys
import time

from robot.server import app as inner

now, ids = time.monotonic, itertools.count()


async def app(scope, receive, send):
    head = {k.decode(): v.decode("latin-1") for k, v in scope.get("headers", ())}
    if scope["type"] != "http" or scope["method"] != "POST" or head.get("x-driver") == "ros":
        return await inner(scope, receive, send)
    n, body, answer, status = next(ids), "", "", None

    def tell(**k):
        sys.stdout.write(json.dumps({"id": n, **k}) + "\n")
        sys.stdout.flush()
    tell(p=scope["path"], t=now(), driver=head.get("x-driver", ""), end=None, status=None, body="", answer="")

    async def heard():
        nonlocal body
        got = await receive()
        if got["type"] == "http.request":
            body += got.get("body", b"").decode("utf-8", "replace")
            if not got.get("more_body"):
                tell(body=body)
        return got

    async def said(msg):
        nonlocal answer, status
        await send(msg)
        if msg["type"] == "http.response.start":
            status = msg["status"]
        elif msg["type"] == "http.response.body":
            answer += msg.get("body", b"").decode("utf-8", "replace")
            if not msg.get("more_body"):
                tell(end=now(), status=status, answer=answer[:4000])
    try:
        await inner(scope, heard, said)
    except Exception as e:
        tell(raised=repr(e)[:200])
        raise
