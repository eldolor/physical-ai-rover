# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.459.A: the real robot server, watched from inside its own process. No file of the robot's is changed.

`served:app` is `robot.server:app` with three routes of the measurement's own:

* `PUT /__imu {"how", "at": "now"|"look"|"lock", "after_s", "for_s"}`: the IMU stops. `how` is `imu` (the board's frames
  lose `ax`..`gz`), `board` (no frame arrives) or `ok`. It happens in front of `HardwareRobot`, the class the Rover runs,
  so the body's own staleness rule is what speaks. `at`: now, or when the next camera step starts (`look`) or has ended
  and let `motion_lock` go (`lock`); `after_s` later than that. `for_s`: the IMU comes back after it.
* `PUT /__watch`: forget the rows. `GET /__watch`: the rows since.

Rows, all in seconds of time.monotonic(): `status`, [t, status() says unusable, get_attitude() is usable, what
`status()` would say with "and the body has no usable attitude now" added], read every 5 ms and kept at each change;
`hold`, each hold of `motion_lock` of 20 ms or more; `gap`, each pause of 0.1 s or more between two reads of the guard;
`look`, each camera step; `tilt`, each reason the veto gave with the tilt guard's name, whichever path asked, and for `tilt_unusable`
what `status()` says then: read in the same thread before the veto's answer goes on, with the good frames that landed since
the guard's own read; `last`, the last good IMU frame before each stop; `age`, the oldest good frame ever seen while
no stop was on; `read_ms`, the longest `get_attitude()`.

`TRY_ASKED=1`: `status()` is a trial of the section's design 1, patched in here alone, so that what is read is a real
`status()` and not a sum of two columns.
"""
import json
import os
import threading
import time

from robot.hardware_robot import HardwareRobot
from robot.tilt_guard import TiltGuard

now = time.monotonic
IMU = ("ax", "ay", "az", "gx", "gy", "gz")
NONE = {"how": "ok", "from": 0.0, "until": 0.0}
fault, armed = dict(NONE), {}
rows, good = {}, {"t": None, "stopped": False}


def forget():
    rows.clear()
    rows.update(status=[], hold=[], gap=[], look=[], last=[], tilt=[], age=0.0, read_ms=0.0, t0=now())


forget()


def fire(t):
    fault.update({"how": armed["how"], "from": t + armed["after_s"], "until": t + armed["after_s"] + armed["for_s"]})
    armed.clear()


_feedback, _look, _update = HardwareRobot._on_base_feedback, HardwareRobot._look, TiltGuard.update


def feedback(self, frame):
    t = now()
    how = fault["how"] if fault["from"] <= t < fault["until"] else "ok"
    if how != "ok" and not good["stopped"]:
        good["stopped"] = True
        rows["last"].append(good["t"])
    if how == "board":
        return None
    if how == "imu":
        frame = {k: v for k, v in frame.items() if k not in IMU}
    out = _feedback(self, frame)
    if how == "ok":
        if good["t"] is not None and not good["stopped"]:
            rows["age"] = max(rows["age"], t - good["t"])
        good["t"], good["stopped"] = now(), False
        good["n"] = good.get("n", 0) + 1
    return out


def look(self, *a, **k):
    t = now()
    if armed.get("at") == "look":
        fire(t)
    try:
        return _look(self, *a, **k)
    finally:
        rows["look"].append([t, now()])
        armed["ended"] = True


read_at, mine = {"t": None}, threading.local()


def update(self, direction):
    t, last = now(), read_at["t"]
    if last is not None and t - last >= 0.1:
        rows["gap"].append([last, t])
    read_at["t"] = t
    mine.n = good.get("n", 0)
    return _update(self, direction)


HardwareRobot._on_base_feedback, HardwareRobot._look, TiltGuard.update = feedback, look, update

# ---- the plain simulator's IMU, which ticks in this process on the simulator's clock
from sim.mock_robot import MockRobot  # noqa: E402

_tick = MockRobot._imu_tick


def tick(self, t):
    if fault["from"] <= now() < fault["until"]:
        if not good["stopped"]:
            good["stopped"] = True
            rows["last"].append(good["t"])
        self._imu_next = max(self._imu_next, t)
        return
    _tick(self, t)
    good["t"], good["stopped"] = now(), False


MockRobot._imu_tick = tick

_status = TiltGuard.status


def asked(self):
    out = _status(self)
    if out["unusable"]:
        try:
            out["unusable"] = self.robot.get_attitude().get("usable") is not True
        except Exception:  # noqa: BLE001 -- today's words stand
            pass
    return out


if os.environ.get("TRY_ASKED"):
    TiltGuard.status = asked

# ---- what the veto said, on every path (a clamp under `drive: ros` reaches no client)
from robot.safety import SafetyController  # noqa: E402

_limit, _refusal = SafetyController._tilt_limit, SafetyController.tilt_refusal


def note(self, why):
    quiet = "tilt_unusable" in why
    rows["tilt"].append([now(), why, self.tilt.status()["unusable"] if quiet else None, good.get("n", 0) - mine.n])


def limit(self, v, omega):
    out = _limit(self, v, omega)
    if out[2]:
        note(self, out[2])
    return out


def refusal(self, action):
    why = _refusal(self, action)
    if why:
        note(self, why)
    return why


SafetyController._tilt_limit, SafetyController.tilt_refusal = limit, refusal

from robot.server import app as inner  # noqa: E402  (it builds the robot, so after the lines above)


class Lock:
    """`motion_lock`, with its holds written down."""

    def __init__(self, lock):
        self.lock, self.since = lock, None

    def acquire(self, *a, **k):
        got = self.lock.acquire(*a, **k)
        if got:
            self.since = now()
        return got

    def release(self):
        t0, t = self.since, now()
        self.lock.release()
        if t - t0 >= 0.02:
            rows["hold"].append([t0, t])
        if armed.pop("ended", None) and armed.get("at") == "lock":
            fire(t)

    def __enter__(self):
        self.acquire()

    def __exit__(self, *_):
        self.release()


def cell_of(name):
    """The one closure cell of create_app() that holds `name`."""
    seen, todo = set(), [r.endpoint for r in inner.routes if hasattr(r, "endpoint")]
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


cell = cell_of("motion_lock")
cell.cell_contents = Lock(cell.cell_contents)
guard = inner.state.tilt_guard


def sample():
    while True:
        told, t = guard.status()["unusable"], now()
        att = guard.robot.get_attitude()["usable"]
        rows["read_ms"] = max(rows["read_ms"], 1000 * (now() - t))
        row = [told, att, told and not att]
        if not rows["status"] or rows["status"][-1][1:] != row:
            rows["status"].append([now(), *row])
        time.sleep(0.005)


threading.Thread(target=sample, daemon=True).start()


async def app(scope, receive, send):
    path = scope.get("path")
    if scope["type"] != "http" or path not in ("/__imu", "/__watch"):
        return await inner(scope, receive, send)
    body = json.loads((await receive()).get("body") or b"{}")
    if path == "/__imu":
        armed.clear()
        fault.update(NONE)
        if body["how"] != "ok":
            armed.update({"how": body["how"], "at": body.get("at", "now"), "after_s": body.get("after_s", 0.0), "for_s": body.get("for_s", 1e9)})
            if armed["at"] == "now":
                fire(now())
    elif scope["method"] == "PUT":
        forget()
    out = json.dumps({**rows, "now": now()}).encode()
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": out})
