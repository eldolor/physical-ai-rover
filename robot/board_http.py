# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/board_http.py

`PLAN-ros-alignment.md` 3.217 -- the motor board's commands over its web
route (`GET /js?json=<command>`), for a board whose serial receive is dead.
A stopgap behind `ROBOT_COMMAND_URL`; serial stays the default and the
shipped route. Feedback still arrives over serial: this is the
host-to-board direction only.

`robot/hardware_robot.py` hands every command to `submit()`, which never
waits on the network: one thread sends them, one at a time, in order.

* **Wheel commands (`T:1`) are one slot, newest wins.** A stop is never
  queued behind older speeds, and an older speed is never sent after it.
* **A light command (`T:132`, 3.252.D) is one slot too, newest wins**: it
  replaces a light still queued, in that one's place and with its age, so
  a person dragging a slider never fills the set-up queue (which drops its
  oldest, the heartbeat's set-up among them). A light that failed is put
  back only when no newer one waits, and a light never goes twice in a row
  ahead of a waiting speed, so it holds a speed back by one request at most.
  A light ages the route only while it is on the wire; a request nobody
  answered ages it from when it left until any request is answered
  (`_dead_since`), so a dead route reads stale under lights; a live one is
  held by a light only after two unanswered tries, until the probe that
  follows the drop is answered. A light tried `LIGHT_TRIES` times unanswered is
  dropped (`lights_dropped`, `last_error`, a WARNING): unbounded, it aged
  the route for good and every speed behind it was refused (review).
* **A stop goes first, then set-up commands in their order, then a speed.**
  A set-up command the board never answers therefore cannot hold a stop,
  and while it waits it ages the route, so no speed is sent past it for
  long: the heartbeat's set-up reaches the board before the board drives.
* **A speed is judged again when it is sent.** One that waited longer than
  `COMMAND_STALE_S` (the route was down) goes out as a zero.
* **A request that waits on a stop already issued is not cut short**: the
  stop follows it, at most one `COMMAND_TIMEOUT_S` later.
* **A request that does not answer in `COMMAND_TIMEOUT_S` is abandoned**,
  its connection closed, and the newest wheel command sent on a new one.
  The board may still act on the abandoned request late, so after any
  failure the newest wheel command is sent `REASSERT_SENDS` more times; a
  stale speed that still lands last runs until the board's heartbeat.
* **No delivery, no motion** (3.34's rule, in the other direction): with a
  command undelivered for `COMMAND_STALE_S`, `submit()` refuses a non-zero
  wheel command and queues a zero in its place. A zero is never refused.
* **The frame log** (3.331.B, behind `on_event`): every command submitted
  is a `tx` row (its queue time), every request a `dl` row (the queue time
  of the command it carries, when it left, when the board answered), every
  command that will never be sent a `gone` row. Rows are handed over under
  this sender's lock, so a command's `tx` always precedes its `dl`; the
  hook only queues (`robot/frame_log.py`), and its failure is ignored.
"""

import collections
import http.client
import ipaddress
import json
import threading
import time
import urllib.parse
from logging import getLogger
from typing import Optional

log = getLogger(__name__)

# One request's patience. Measured on the Rover's board from the Jetson,
# 2026-11-25: p50 24 ms, p99 73-116 ms; 6 of 2,600 never answered in 1 s.
# 0.10 s leaves one retry inside the board's 200 ms heartbeat.
COMMAND_TIMEOUT_S = 0.10
# A command undelivered this long and the route is taken as down: the same
# five 50 ms periods as hardware_robot.FEEDBACK_STALE_S.
COMMAND_STALE_S = 0.25
# After a failure, how many more times the newest wheel command is sent.
REASSERT_SENDS = 3
REASSERT_PERIOD_S = 0.05
# After a failure, before the next try: a refused connection fails at once,
# and a bare loop on it would spin a core beside the wheel loop.
RETRY_PAUSE_S = 0.02
SETUP_QUEUE_MAX = 32
# 3.252.D (review): unanswered tries before a light is dropped. Two is one
# retry, the same patience a speed gets inside the board's heartbeat.
LIGHT_TRIES = 2
ZERO = {"T": 1, "L": 0.0, "R": 0.0}


class _Tag:
    """3.331.B: one submitted command, for the frame log. `delivered`: a
    request carrying it was answered 200 (a repeat put back after that is
    never `gone`); `expired`: it went stale and is sent as a zero; `ended`:
    its `gone` row is written (never twice)."""
    __slots__ = ("id", "queued", "delivered", "expired", "ended")

    def __init__(self, cid: int, queued: float):
        self.id, self.queued = cid, queued
        self.delivered = self.expired = self.ended = False


def _is_wheel(obj: dict) -> bool:
    return obj.get("T") == 1


def _is_light(obj: dict) -> bool:
    return obj.get("T") == 132


def _is_zero(obj: dict) -> bool:
    return not obj.get("L") and not obj.get("R")


class HttpCommandSender:
    def __init__(self, base_url: str, timeout_s: float = COMMAND_TIMEOUT_S,
                 on_event=None):
        url = urllib.parse.urlsplit(base_url)
        if (url.scheme != "http" or not url.hostname or url.username or url.password
                or url.path not in ("", "/") or url.query or url.fragment):
            raise ValueError("the board's command URL must be http://<host>[:<port>] "
                             f"and nothing else, got {base_url!r}")
        try:
            # An address, never a name: resolving one is not bounded by the
            # timeout, and a stop would wait on it (review, 3.217).
            ipaddress.ip_address(url.hostname)
        except ValueError:
            raise ValueError("the board's command URL must name an IP address, "
                             f"not a host name, got {base_url!r}") from None
        self.host, self.port = url.hostname, url.port or 80
        self.timeout_s = float(timeout_s)
        self._on_event = on_event       # 3.331.B: the frame log's put, or None
        self._ids = 0
        self._cond = threading.Condition()
        # Each pending item is (when it first waited, command, its _Tag).
        self._setup = collections.deque()
        self._light_went = False        # 3.252.D: the last request carried a light
        self._light_fails = 0           # ...unanswered tries of the light in hand
        # ...when a request left that nothing has answered since (None: the
        # last request was answered). Ages the route after a light is dropped.
        self._dead_since: Optional[float] = None
        self.lights_dropped = 0         # ...lights given up after LIGHT_TRIES
        # ...the newest light's fate: None (none yet), "queued", "delivered"
        # or "dropped". An older light dropped behind a newer one is not it.
        self.newest_light: Optional[str] = None
        self._wheel = None
        self._inflight_at: Optional[float] = None
        self._last_wheel: Optional[dict] = None     # the newest one issued
        self._last_tag = None                       # ...and its _Tag
        self._reassert = 0
        self.sent = 0
        self.failed = 0
        self.coalesced = 0          # wheel commands replaced before they were sent
        self.refused = 0            # non-zero wheel commands refused on a stale route
        self.expired = 0            # ...and ones that went stale waiting, sent as a zero
        self.dropped = 0            # set-up commands lost to a full queue or a bad status
        self.last_error: Optional[str] = None
        # 3.353.F: when the board last answered any command 200, from the
        # sender's start (a route dead from the start ages too); and when a
        # request last failed (None: never).
        self._delivered_at: float = time.monotonic()
        self._failed_at: Optional[float] = None
        self._conn: Optional[http.client.HTTPConnection] = None
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    # ---------- the caller's side: never waits on the network ----------

    def _pending_since_locked(self) -> Optional[float]:
        """The oldest queue time still waiting. A queued light is left out
        (3.252.D): it moves nothing, and its wait says nothing about the
        route; on the wire it counts from when it left (`_take`)."""
        head = next((q[0] for q in self._setup if not _is_light(q[1])), None)
        waits = [t for t in (self._inflight_at, head,
                             self._wheel[0] if self._wheel else None) if t is not None]
        return min(waits) if waits else None

    def _age_locked(self, now: float) -> Optional[float]:
        waits = [t for t in (self._pending_since_locked(), self._dead_since)
                 if t is not None]
        return now - min(waits) if waits else None

    def stale(self) -> bool:
        with self._cond:
            age = self._age_locked(time.monotonic())
        return age is not None and age > COMMAND_STALE_S

    def _emit(self, row: dict) -> None:
        """3.331.B: one row to the frame log, under `_cond`. Never raises."""
        if self._on_event is None:
            return
        try:
            self._on_event(row)
        except Exception:  # noqa: BLE001 -- a log is never why a stop did not go out
            pass

    def _gone(self, tag, why: str, by=None) -> None:
        """Under `_cond`. A command delivered before (a failed repeat put
        back) never "will not be sent", and none ends twice (review)."""
        if self._on_event is None or tag is None or tag.delivered or tag.ended:
            return
        tag.ended = True
        self._emit({"dir": "gone", "mono": time.monotonic(), "wall": time.time(),
                    "id": tag.id, "why": why, "by": by})

    def submit(self, obj: dict) -> bool:
        """Queue one command. False if it was a non-zero wheel command and
        the route is stale: a zero was queued in its place."""
        now = time.monotonic()
        logging = self._on_event is not None     # off: a plain check, no row built
        wall = time.time() if logging else None
        with self._cond:
            ok = True
            self._ids += 1
            tag = _Tag(self._ids, now)
            if _is_wheel(obj):
                age = self._age_locked(now)
                asked = obj
                if age is not None and age > COMMAND_STALE_S and not _is_zero(obj):
                    obj, ok = dict(ZERO), False
                    self.refused += 1
                if logging:
                    # Copies: the writer serialises later (review).
                    self._emit({"dir": "tx", "route": "http", "mono": now, "wall": wall,
                                "id": tag.id, "cmd": dict(obj), "ok": ok, "refused": not ok,
                                **({} if ok else {"requested": dict(asked)})})
                since = now
                if self._wheel is not None:
                    since = self._wheel[0]
                    self.coalesced += 1
                    self._gone(self._wheel[2], "coalesced", by=tag.id)
                self._wheel = (since, obj, tag)
                self._last_wheel, self._last_tag = obj, tag
            else:
                if logging:
                    self._emit({"dir": "tx", "route": "http", "mono": now, "wall": wall,
                                "id": tag.id, "cmd": dict(obj), "ok": ok, "refused": False})
                light = None
                if _is_light(obj):
                    light = next((i for i, q in enumerate(self._setup) if _is_light(q[1])), None)
                if _is_light(obj):
                    self.newest_light = "queued"
                if light is not None:
                    since, _, old = self._setup[light]
                    self.coalesced += 1
                    self._gone(old, "coalesced", by=tag.id)
                    self._setup[light] = (since, obj, tag)
                else:
                    if len(self._setup) >= SETUP_QUEUE_MAX:
                        old = self._setup.popleft()
                        self.dropped += 1
                        self._gone(old[2], "queue_full")
                        if _is_light(old[1]):
                            # The only light queued (one slot) was the
                            # newest: it is lost too (Thermos).
                            self.lights_dropped += 1
                            self.newest_light = "dropped"
                    self._setup.append((now, obj, tag))
            if not self._running:
                # 3.331.B: after close() nothing more is sent (as before);
                # the log says so rather than leaving a tx with no end.
                self._gone(tag, "closed")
            self._cond.notify_all()
        return ok

    def flush(self, timeout_s: float, settled: bool = False) -> bool:
        """Wait until nothing is pending, or `timeout_s`. `settled` also
        waits out the repeats that follow a failure."""
        deadline = time.monotonic() + timeout_s
        with self._cond:
            while ((self._pending_since_locked() is not None
                    or any(_is_light(q[1]) for q in self._setup))
                   or (settled and self._reassert and self._last_wheel is not None)):
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._cond.wait(left)
        return True

    def status(self) -> dict:
        with self._cond:
            age = self._age_locked(time.monotonic())
            return {"url": f"http://{self.host}:{self.port}",
                    "undelivered_age_s": None if age is None else round(age, 3),
                    # 3.353.F: how long since the board answered ANY command (or
                    # since the sender started), and since a request last failed
                    # (None: never). The brain's route-health gate reads a route
                    # as down only when its latest attempt failed: an idle route
                    # under drive: direct sends nothing and ages without fault.
                    "last_delivered_age_s": round(time.monotonic() - self._delivered_at, 3),
                    "last_failed_age_s": (None if self._failed_at is None else
                                          round(time.monotonic() - self._failed_at, 3)),
                    "stale_after_s": COMMAND_STALE_S, "timeout_s": self.timeout_s,
                    "sent": self.sent, "failed": self.failed,
                    "coalesced": self.coalesced, "refused": self.refused,
                    "expired": self.expired,
                    "dropped": self.dropped, "lights_dropped": self.lights_dropped,
                    "newest_light": self.newest_light,
                    "last_error": self.last_error}

    def close(self) -> None:
        with self._cond:
            self._running = False
            self._cond.notify_all()
        self._thread.join(timeout=1.0)
        self._drop_connection()
        with self._cond:
            # 3.331.B: what is still queued will never be sent.
            for _, _, tag in self._setup:
                self._gone(tag, "closed")
            if self._wheel is not None:
                self._gone(self._wheel[2], "closed")

    # ---------- the sender thread ----------

    def _take(self):
        """The next (kind, command, tag), or None when closing."""
        with self._cond:
            while self._running:
                stop_waits = self._wheel is not None and _is_zero(self._wheel[1])
                # 3.252.D (Thermos): a light never goes twice in a row ahead
                # of a waiting speed, so a stream of lights cannot starve one.
                speed_waits = (self._wheel is not None and self._light_went
                               and self._setup and _is_light(self._setup[0][1]))
                if self._setup and not stop_waits and not speed_waits:
                    since, obj, tag = self._setup.popleft()
                    self._light_went = _is_light(obj)
                    self._inflight_at = time.monotonic() if self._light_went else since
                    return "setup", obj, tag
                if self._wheel is not None:
                    # The route's age, not only this command's: a speed put
                    # back after a failure carries its own send time, and
                    # `_dead_since` holds what nobody answered (Thermos).
                    age = self._age_locked(time.monotonic())
                    (since, obj, tag), self._wheel = self._wheel, None
                    if not _is_zero(obj) and age is not None and age > COMMAND_STALE_S:
                        # It waited out a dead route: nobody may still want it.
                        obj = dict(ZERO)
                        self._last_wheel, self._last_tag = obj, tag
                        self.expired += 1
                        tag.expired = True
                    self._inflight_at = since
                    self._light_went = False
                    return "wheel", obj, tag
                if self._reassert and self._last_wheel is not None:
                    if not self._cond.wait(REASSERT_PERIOD_S):
                        # Nothing newer in a period: say the newest again.
                        self._reassert -= 1
                        age = self._age_locked(time.monotonic())
                        if (not _is_zero(self._last_wheel) and age is not None
                                and age > COMMAND_STALE_S):
                            # 3.252.D (Thermos): after a dropped light these
                            # repeats probe a dead route; never with a speed.
                            self._last_wheel = dict(ZERO)
                            self.expired += 1
                            if self._last_tag is not None:
                                self._last_tag.expired = True
                        self._inflight_at = time.monotonic()
                        self._cond.notify_all()         # flush(settled=True) counts these
                        return "again", self._last_wheel, self._last_tag
                    continue
                self._cond.wait(0.5)
        return None

    def _drop_connection(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass

    def _request(self, obj: dict) -> int:
        path = "/js?json=" + urllib.parse.quote(json.dumps(obj, separators=(",", ":")))
        reused = self._conn is not None
        try:
            return self._exchange(path)
        except (http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError):
            # The board closed a connection that sat idle: not a lost
            # command. Once more on a new one; a second failure is real.
            self._drop_connection()
            if not reused:
                raise
            return self._exchange(path)

    def _exchange(self, path: str) -> int:
        conn = self._conn
        if conn is None:
            conn = self._conn = http.client.HTTPConnection(self.host, self.port,
                                                           timeout=self.timeout_s)
        conn.request("GET", path)
        reply = conn.getresponse()
        reply.read(65536)
        if not reply.isclosed():
            self._drop_connection()     # a body longer than we read: do not reuse
        return reply.status

    def _run(self) -> None:
        while True:
            taken = self._take()
            if taken is None:
                return
            kind, obj, tag = taken
            heard = False               # the board answered, whatever it said
            status = None
            sent_at = time.monotonic()  # 3.331.B: when the request left
            sent_wall = time.time()
            try:
                status = self._request(obj)
                heard = True
                error = None if status == 200 else f"the board answered HTTP {status}"
            except Exception as e:  # noqa: BLE001 -- a dead sender refuses motion with no reason given
                self._drop_connection()
                error = f"{type(e).__name__}: {e}"[:200]
            answered_at = time.monotonic()
            gave_up = None
            with self._cond:
                since, self._inflight_at = self._inflight_at, None
                if heard:
                    self._dead_since = None
                elif self._dead_since is None:
                    self._dead_since = sent_at
                if self._on_event is not None and tag is not None:
                    # `repeat`: this command was delivered before this request.
                    self._emit({"dir": "dl", "mono": sent_at, "wall": sent_wall,
                                "id": tag.id, "kind": kind, "cmd": dict(obj),
                                "expired": tag.expired,
                                "repeat": kind == "again" or tag.delivered,
                                "queued": tag.queued, "sent": sent_at, "answered": answered_at,
                                "status": status, "error": error})
                if error is None and tag is not None:
                    tag.delivered = True
                if error is None:
                    self.sent += 1
                    self._delivered_at = answered_at
                    if _is_light(obj):
                        self._light_fails = 0
                        if not any(_is_light(q[1]) for q in self._setup):
                            self.newest_light = "delivered"
                else:
                    self.failed += 1
                    self.last_error = error
                    self._failed_at = answered_at
                    self._reassert = REASSERT_SENDS
                    if kind == "setup" and _is_light(obj):
                        # Tries of the light in hand, speeds between or not;
                        # a coalesced newer light inherits the count (below).
                        # Two lost in a row at the board's measured rate (6
                        # in 2,600) is about 1 light in 190,000.
                        self._light_fails = 0 if heard else self._light_fails + 1
                    newest = kind == "setup" and _is_light(obj) and not any(
                        _is_light(q[1]) for q in self._setup)
                    if kind == "setup" and heard:
                        self.dropped += 1       # refused by the board: never block the wheels on it
                        self._gone(tag, "refused_by_board")
                        if newest:
                            self.newest_light = "dropped"
                    elif (kind == "setup" and _is_light(obj)
                          and self._light_fails >= LIGHT_TRIES):
                        # 3.252.D (review): a light the board never answers
                        # would age the route for good and refuse every speed.
                        self._light_fails = 0
                        self.dropped += 1
                        self.lights_dropped += 1
                        self.last_error = gave_up = (
                            f"a light got no answer in {LIGHT_TRIES} tries and was "
                            f"dropped ({error})")[:200]
                        self._gone(tag, "light_unanswered")
                        if newest:
                            self.newest_light = "dropped"
                        if self._last_wheel is None and self._wheel is None and self._running:
                            # Nothing left to probe the route (review): a
                            # zero goes until one is answered, which clears
                            # `_dead_since`. Never a speed: none was issued.
                            # (Under `_cond`, an RLock: submit() re-enters.)
                            self.submit(dict(ZERO))
                        # Otherwise the repeats of the newest wheel command
                        # (`_reassert`, set above) probe it.
                    elif kind == "setup" and _is_light(obj) and any(
                            _is_light(q[1]) for q in self._setup):
                        # 3.252.D (Thermos): a newer light is queued; this
                        # one put back in front would land after it.
                        i = next(j for j, q in enumerate(self._setup) if _is_light(q[1]))
                        newer = self._setup[i][2]
                        # A dead route still reads stale: `_dead_since`.
                        self.coalesced += 1
                        self._gone(tag, "coalesced", by=newer.id)
                    elif kind == "setup":
                        self._setup.appendleft((since, obj, tag))
                    elif self._wheel is None:
                        # Nothing newer was issued: this is still the newest.
                        self._wheel = (since, obj, tag)
                    else:
                        if kind == "wheel":     # a repeat's command was delivered before
                            self._gone(tag, "coalesced", by=self._wheel[2].id)
                        self._wheel = (min(since, self._wheel[0]), self._wheel[1], self._wheel[2])
                    if not self._running:
                        # close() has given up on us: what we put back will
                        # never be sent (3.331.B; once only, `_gone`).
                        self._gone(tag, "closed")
                self._cond.notify_all()
            if gave_up is not None:
                log.warning("board web route: %s", gave_up)
            if error is not None and self._running:
                time.sleep(RETRY_PAUSE_S)
