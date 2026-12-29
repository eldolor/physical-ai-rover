# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.453: the real `robot.server:app`, watched from inside its own process.

    uvicorn watched:app --app-dir evaluations/thread-pool-3453 --port N

It only watches. Every request, every job handed to the thread pool, the pool's own limiter
(50 Hz) and the simulated body's true pose (100 Hz) go to stdout as JSON lines, through a queue
and a thread of its own. No route, limit or answer is changed. `WATCH=0` serves the app with
nothing wrapped, for the check that watching costs nothing. Times are `time.monotonic()`.
"""
import asyncio
import contextvars
import json
import os
import queue
import sys
import threading
import time

ON = os.environ.get("WATCH", "1") != "0"
out, now = queue.SimpleQueue(), time.monotonic
rid = contextvars.ContextVar("rid", default=0)


def writer():
    while True:
        rows = [out.get()]
        while not out.empty() and len(rows) < 500:
            rows.append(out.get())
        sys.stdout.write("".join(json.dumps(r) + "\n" for r in rows))
        sys.stdout.flush()


threading.Thread(target=writer, daemon=True, name="watch-writer").start()

# The body the server drives, kept as the factory hands it over: its GridWorld is the truth.
import robot.factory as factory  # noqa: E402

body = []
_get_robot = factory.get_robot


def get_robot(*a, **k):
    body.append(_get_robot(*a, **k))
    return body[-1]


factory.get_robot = get_robot

if ON:
    import fastapi.dependencies.utils as deps
    import fastapi.routing as routing
    pooled = deps.run_in_threadpool

    async def watched_pool(fn, *a, **k):
        row = {"k": "job", "rid": rid.get(), "fn": getattr(fn, "__name__", "?"), "asked": now(), "began": None}

        def job():
            row["began"] = now()
            try:
                return fn(*a, **k)
            finally:
                row["ended"] = now()
                out.put(row)
        return await pooled(job)
    deps.run_in_threadpool = routing.run_in_threadpool = watched_pool

from robot.server import app as inner  # noqa: E402

numbers = iter(range(1, 1 << 60))


async def pool_loop():
    import anyio.to_thread
    limiter, due = anyio.to_thread.current_default_thread_limiter(), now()
    while True:
        s = limiter.statistics()
        t = now()
        out.put({"k": "pool", "t": t, "used": s.borrowed_tokens, "size": s.total_tokens,
                 "waiting": s.tasks_waiting, "late": round(t - due, 4)})
        due = t + 0.02
        await asyncio.sleep(0.02)


def body_loop():
    while not body:
        time.sleep(0.01)
    world = body[-1].world
    while True:
        out.put({"k": "body", "t": now(), "x": world.x, "y": world.y, "h": world.heading_deg,
                 "cmd": [body[-1]._cmd_left_rad_s, body[-1]._cmd_right_rad_s]})
        time.sleep(0.01)


threading.Thread(target=body_loop, daemon=True, name="watch-body").start()
tasks = []


async def app(scope, receive, send):
    if scope["type"] != "http" or not ON:
        if scope["type"] == "lifespan" and ON:
            tasks.append(asyncio.create_task(pool_loop()))
        return await inner(scope, receive, send)
    n = next(numbers)
    rid.set(n)
    head = {k.decode(): v.decode("latin-1") for k, v in scope["headers"]}
    ua = head.get("user-agent", "")
    who = head.get("x-harness") or ("page" if "Mozilla" in ua else "nav2" if head.get("x-driver") == "ros" else "brain")
    row = {"k": "req", "rid": n, "who": who, "m": scope["method"], "p": scope["path"], "t": now(), "end": None,
           "status": None, "gone": None}
    out.put({**row, "k": "arrive"})

    async def heard():
        got = await receive()
        if got["type"] == "http.disconnect" and row["end"] is None:
            row["gone"] = now()
        return got

    async def said(msg):
        if msg["type"] == "http.response.start":
            row["status"] = msg["status"]
        await send(msg)
        if msg["type"] == "http.response.body" and not msg.get("more_body"):
            row["end"] = now()
    try:
        await inner(scope, heard, said)
    finally:
        row["over"] = now()
        out.put(row)
