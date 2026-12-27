# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.Q: a server's own app, unchanged, with each request that can start,
stop or move the robot written to REQUEST_LOG as one JSON line: the time it
came in, the time it was answered, who sent it and what was answered.

    LOGGED_APP=robot.server:app REQUEST_LOG=robot.jsonl uvicorn logged_app:app
"""
import importlib
import json
import os
import time

_module, _name = os.environ["LOGGED_APP"].split(":")
_app = getattr(importlib.import_module(_module), _name)
_log = open(os.environ["REQUEST_LOG"], "a", buffering=1)
_PATHS = ("/action", "/stop", "/wheels", "/mission/", "/autonomy/resume",
          "/autonomy/relatch", "/world/goal", "/teleop/frame")


def _json(raw):
    try:
        return json.loads(raw)
    except ValueError:
        return None


async def app(scope, receive, send):
    if (scope["type"] != "http" or scope["method"] != "POST"
            or not scope["path"].startswith(_PATHS)):
        await _app(scope, receive, send)
        return
    headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
    row = {"t": time.time(), "path": scope["path"], "driver": headers.get("x-driver"),
           "script": "x-measure" in headers}
    asked, answered = bytearray(), bytearray()

    async def hear(*a):
        message = await receive()
        asked.extend(message.get("body", b""))
        return message

    async def say(message):
        row["status"] = message.get("status", row.get("status"))
        answered.extend(message.get("body", b""))
        await send(message)

    try:
        await _app(scope, hear, say)
    finally:
        row["t_answered"] = time.time()
        body, reply = _json(asked) or {}, _json(answered) or {}
        if scope["path"] != "/teleop/frame":        # a picture: only that it came
            row["body"] = body
            row["reply"] = {k: reply[k] for k in ("executed", "reason", "detail", "started", "resumed",
                                                  "stopped_by") if k in reply}
        _log.write(json.dumps(row) + "\n")
