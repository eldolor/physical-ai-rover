# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.454: the real `robot.server:app` with its motion requests timed from outside the app.

    uvicorn arrivals:app --app-dir evaluations/stop-outlives-3454 --port N

It only watches. For each POST it prints when the server had the request (`t`), when its route
began and when the answer was out. No route, limit or answer is changed. Times are
`time.monotonic()`, one clock for every process on the host, the fake board's log included."""
import json
import sys
import time

from robot.server import app as inner

now = time.monotonic


async def app(scope, receive, send):
    if scope["type"] != "http" or scope["method"] != "POST":
        return await inner(scope, receive, send)
    row = {"p": scope["path"], "t": now(), "end": None, "body": "", "answer": ""}
    head = {k.decode(): v.decode("latin-1") for k, v in scope["headers"]}
    row["driver"] = head.get("x-driver", "")

    async def heard():
        got = await receive()
        if got["type"] == "http.request":
            row["body"] += got.get("body", b"").decode("utf-8", "replace")
        return got

    async def said(msg):
        await send(msg)
        if msg["type"] == "http.response.body":
            row["answer"] += msg.get("body", b"").decode("utf-8", "replace")
            if not msg.get("more_body"):
                row["end"] = now()
    try:
        await inner(scope, heard, said)
    finally:
        if row["driver"] != "ros":
            row["answer"] = row["answer"][:600]
            sys.stdout.write(json.dumps(row) + "\n")
            sys.stdout.flush()
