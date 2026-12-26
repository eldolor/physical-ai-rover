# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.375: the mission id through the ROS bridge. Pure Python, no rclpy, so the
suite tests it outside the container (as `auth.py` and `keepalive.py` are).

The robot server sends `x-mission-id` on its calls (`robot/identity.py`,
3.309). The bridge holds it for the request's own thread only, never for the
process: a request's id must not stamp the executor's lines after it. Lines
logged from any other thread read `-`. `tag()` is applied at each log call
site, not through a logger wrapper: rclpy keys a logger's severity check and
its throttle state by the call site, so a wrapper would give every line one
site and raise "severity cannot be changed between calls". A copy of the cleaning rule in
`robot/identity.py`: the ROS image ships no `robot/`.
"""

import collections
import functools
import threading
import time
from typing import Optional

MISSION_HEADER = "x-mission-id"
NO_MISSION = "-"
MISSION_ID_MAX = 160
_ID_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._:")
# One line per (id, method, route) this often: /cmd_vel is 20 Hz.
REQUEST_LOG_EVERY_S = 30.0

_local = threading.local()


def clean_mission_id(value) -> Optional[str]:
    """Letters, digits and `-._:` kept, anything else `_`, no `_` at either
    end, at most 160 characters; None or blank is None."""
    if value is None:
        return None
    text = "".join(c if c in _ID_CHARS else "_" for c in str(value))
    return text.strip("_")[:MISSION_ID_MAX] or None


def current() -> str:
    """This thread's request mission, or `-`."""
    return getattr(_local, "mission", None) or NO_MISSION


def tag(message: str) -> str:
    return f"mission={current()} {message}"


class RequestLog:
    """Decides which requests leave a line: each one that carries an id, once
    per (id, method, route) every `every_s`. Bounded: ids come from the wire,
    so past MAX_KEYS the least recently SEEN key goes (a live 20 Hz stream is
    seen every call and is never the one dropped)."""

    MAX_KEYS = 512

    def __init__(self, every_s: float = REQUEST_LOG_EVERY_S, clock=time.monotonic):
        self.every_s = every_s
        self._clock = clock
        self._last: "collections.OrderedDict" = collections.OrderedDict()
        self._lock = threading.Lock()

    def due(self, mission: Optional[str], method: str, path: str) -> bool:
        if mission is None:
            return False
        key = (mission, method, path)
        now = self._clock()
        with self._lock:
            last = self._last.get(key)
            if last is not None:
                self._last.move_to_end(key)
                if now - last < self.every_s:
                    return False
            self._last[key] = now
            self._last.move_to_end(key)
            while len(self._last) > self.MAX_KEYS:
                self._last.popitem(last=False)
            return True


def traced(log_line, admits, request_log: Optional[RequestLog] = None):
    """Decorates a handler's `do_*`: binds the request's `x-mission-id` to the
    thread for the call and unbinds it after, and sends `log_line("METHOD /path")` (untagged: the logger call tags it) for
    a request that passes `admits(headers)`, the bridge's secret check, and is
    due (3.412: a caller without the secret leaves no line and no key, on any
    route). The handler's replies are not touched."""
    rlog = request_log or RequestLog()

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(self, *args, **kwargs):
            prev = getattr(_local, "mission", None)
            mid = clean_mission_id(self.headers.get(MISSION_HEADER))
            _local.mission = mid
            try:
                if mid is not None:
                    try:
                        path = self.path.split("?", 1)[0]
                        if admits(self.headers) and rlog.due(mid, self.command, path):
                            log_line(f"{self.command} {path}")
                    except Exception:   # a log failure never stops a request
                        pass
                return fn(self, *args, **kwargs)
            finally:
                _local.mission = prev
        return wrapper
    return deco
