# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.464.A: the real robot server, with faults put in from outside. `served:app` is `robot.server:app` and one route:
`PUT /__fault {"kind", "for_s"}` answers the time.monotonic() at which the fault began. No file of the robot's changes, and
nothing here commands the wheels. The kinds:

* `pre`: the wheel loop's tick raises before the vet (`TiltGuard.backoff_command()`, which only the loop calls);
* `vet`: the loop's own re-vet raises (`vet_wheel_velocity(revet=True)`); `vetall`: every vet of a wheel command raises;
* `often`: the same re-vet raises two times in three;
* `post`: the tick raises after the vet and its write, before `advance()` (`wheel_writer_of()`, which only the loop calls);
* `lock`: a thread takes `motion_lock` and keeps it;
* `hang`: the next clearance a verb's thread reads never comes back, so the verb keeps `motion_lock`;
* `block`: the event loop sleeps for `for_s`;
* `dead`: the wheel loop's task is cancelled;
* `dip`: the pitch the body answers goes down by 12 degrees (the tilt guard trips), alone; `deaddip`: with the task cancelled;
* `ok`: everything is healed. The wheel loop's task is started again if it ended.

`TRY=design` runs a trial of the design around the robot's code, for a first look at it, never for a count: a non-zero wheel
command on `/wheels` is vetted as today and then set to zero if the wheel loop has not woken for `LATE_S`, or `FAILS` of its
last ten ticks raised (`WheelFeedbackLost` left out: the body has zeroed the wheels and says so itself). A tick counts if it
raised or re-vetted turning wheels to its end; the count is cleared by a tick that ends well once nobody has asked for motion
for `QUIET_S`. No more than `WAITERS` requests, of any route, wait for `motion_lock`. In the trial both answer otherwise than the build would (a
clamp, a 500). `TRY=design1` is the first design, in which any tick that ended well cleared the count: the stop made the ticks
idle, so the robot set off again. `TRY=looser` plants a fault in it: a command it should stop goes through as asked. `GET /__vets` gives, for each vet of a `/wheels` post,
[asked, today's answer, the answer given], so that the two can be compared on the same frame, wheels and command.
"""
import asyncio
import collections
import itertools
import os
import sys
import json
import threading
import time

import robot.hardware_robot as body
import robot.server as server
from robot.hardware_robot import HardwareRobot
from robot.safety import SafetyController
from robot.tilt_guard import TiltGuard

now = time.monotonic
body.HEARTBEAT_MS = int(os.environ.get("HB_MS", body.HEARTBEAT_MS))      # a board whose heartbeat is slower than was asked
fault = {"kind": "ok"}
free = threading.Event()
loop_thread = {"id": None}


def raising(owner, name, when):
    real = getattr(owner, name)

    def call(*a, **k):
        if when(k):
            raise RuntimeError(f"3.464 planted: {fault['kind']}")
        return real(*a, **k)
    setattr(owner, name, call)


turn = itertools.count()
raising(TiltGuard, "backoff_command", lambda k: fault["kind"] == "pre")
raising(SafetyController, "vet_wheel_velocity", lambda k: fault["kind"] == "vetall" or k.get("revet") and (
    fault["kind"] == "vet" or fault["kind"] == "often" and next(turn) % 3))
raising(server, "wheel_writer_of", lambda k: fault["kind"] == "post")

_clear, _attitude = SafetyController.forward_clearance, HardwareRobot.get_attitude


def clearance(self, *a, **k):
    if fault["kind"] == "hang" and threading.get_ident() != loop_thread["id"] and inner_lock().locked():
        free.wait()
    return _clear(self, *a, **k)


def attitude(self):
    out = _attitude(self)
    return {**out, "pitch_deg": out["pitch_deg"] + DIP_DEG} if out.get("usable") and "dip" in fault["kind"] else out


DIP_DEG = -12.0
SafetyController.forward_clearance, HardwareRobot.get_attitude = clearance, attitude
inner = server.app


def cell_of(name):
    """The one closure cell of create_app() that holds `name` (3.459's)."""
    seen = set()
    todo = [r.endpoint for r in inner.routes if hasattr(r, "endpoint")] + [inner.router.lifespan_context]
    while todo:
        f = todo.pop()
        if id(f) in seen or not hasattr(f, "__code__"):
            continue
        seen.add(id(f))
        for n, c in zip(f.__code__.co_freevars, f.__closure__ or ()):
            if n == name:
                return c
            try:
                todo.append(c.cell_contents)
            except ValueError:
                pass
        todo.append(getattr(f, "__wrapped__", None))
    raise LookupError(name)


def inner_lock():
    return cell_lock.cell_contents


cell_lock, wheel_loop = cell_of("motion_lock"), cell_of("wheel_loop").cell_contents


def task():
    return next((t for t in asyncio.all_tasks() if t.get_coro().__name__ == "wheel_loop"), None)


kept = {}


def keep_lock():
    with inner_lock():
        kept["t"] = now()
        kept["got"].set()
        free.wait()


async def put(kind, for_s):
    t = now()
    if kind == "ok":
        fault["kind"] = "ok"
        free.set()
        if task() is None:
            kept["task"] = asyncio.get_running_loop().create_task(wheel_loop())
        return t
    free.clear()
    fault["kind"] = kind
    if kind == "lock":
        kept["got"] = threading.Event()
        threading.Thread(target=keep_lock, daemon=True).start()
        while not kept["got"].is_set():
            await asyncio.sleep(0.001)
        t = kept["t"]
    elif kind.startswith("dead"):
        task().cancel()
    elif kind == "block":
        asyncio.get_running_loop().call_later(0.01, time.sleep, for_s)
        t += 0.01
    return t


# ---- the trial of the design
TRY, LATE_S, FAILS, WAITERS, QUIET_S = os.environ.get("TRY", ""), 0.5, 3, 16, 2.0
seen, vets = {"woke": now(), "ticks": collections.deque(maxlen=10), "raised": False, "revetted": False, "waiting": 0, "asked": 0.0}, []


class Lock:
    def __init__(self, lock):
        self.lock = lock

    def locked(self):
        return self.lock.locked()

    def release(self):
        self.lock.release()

    def acquire(self, blocking=True, timeout=-1):
        if blocking or threading.get_ident() != loop_thread["id"]:
            return self.lock.acquire(blocking, timeout)
        seen["woke"] = now()                     # only the wheel loop asks without waiting
        got = self.lock.acquire(blocking=False)
        if got:                                  # a skipped tick says nothing of the ones before it
            if seen["raised"]:
                seen["ticks"].append(1)
            elif TRY == "design1" or now() - seen["asked"] > QUIET_S:
                seen["ticks"].clear()
            elif seen["revetted"]:
                seen["ticks"].append(0)
            seen["raised"] = seen["revetted"] = False
        return got

    def __enter__(self):
        if seen["waiting"] >= WAITERS:
            raise RuntimeError("3.464 trial: busy")
        seen["waiting"] += 1
        try:
            self.lock.acquire()
        finally:
            seen["waiting"] -= 1

    def __exit__(self, *_):
        self.lock.release()


if TRY:
    cell_lock.cell_contents = Lock(cell_lock.cell_contents)
    _exception, _vet = server.logger.exception, SafetyController.vet_wheel_velocity

    def exception(msg, *a, **k):
        if msg == "wheel loop tick failed" and not isinstance(sys.exc_info()[1], server.WheelFeedbackLost):
            seen["raised"] = True
        return _exception(msg, *a, **k)

    def vet(self, left, right, revet=False):
        today = _vet(self, left, right, revet=revet)
        if revet:
            seen["revetted"] = True
        if revet or not (left or right):
            return today
        given, seen["asked"] = today, now()
        # one failed tick is known at once (`raised`), before the next one counts it
        if now() - seen["woke"] > LATE_S or sum(seen["ticks"]) + seen["raised"] >= FAILS:
            given = (left, right, None) if TRY == "looser" else (0.0, 0.0, "the wheel loop is not vetting")
        vets.append([[left, right], today[:2], given[:2]])
        return given

    server.logger.exception, SafetyController.vet_wheel_velocity = exception, vet


async def app(scope, receive, send):
    loop_thread["id"] = threading.get_ident()
    if scope["type"] != "http" or scope.get("path") not in ("/__fault", "/__vets"):
        return await inner(scope, receive, send)
    body = json.loads((await receive()).get("body") or b"{}")
    if scope["path"] == "/__vets":
        out = json.dumps(vets).encode()
    else:
        out = json.dumps({"t": await put(body["kind"], body.get("for_s", 0.0))}).encode()
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": out})
