# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
remote_robot.py

Phase B0 (= Phase S3 of PLAN-sim-hardening.md) -- put the brain on the wire.

`RemoteRobot` implements `RobotInterface` by calling robot/server.py over
HTTP instead of driving a backend in-process. Nothing in brain/ changes:
an agent handed a RemoteRobot runs exactly the same loop it runs against
MockRobot, so where the robot lives stops being an architectural question
and becomes a base-URL one:

    on the Pi        RemoteRobot("http://localhost:8000")
    from the MacBook RemoteRobot("http://192.168.1.50:8000")

That equivalence is the whole point, and tests/test_remote_robot.py
asserts it directly: the same mission produces an identical action
sequence in-process and over HTTP.

Two details are load-bearing for that transparency:

1. **Safety vetoes have to look the same.** In-process, a blocked action
   raises SafetyViolation out of robot/safety.py. Over HTTP the server
   swallows it and answers 200 with {"executed": false}. RemoteRobot
   re-raises SafetyViolation so the agent's except-clause fires either
   way. (The brain keeps its own SafetyController too -- the server's
   check is authoritative, the brain's is just an early out. Both must be
   able to veto; neither may be the only one that can.)

2. **JSON has no tuples.** grid-world frames carry `position` as a tuple,
   and MissionAgent uses it as a set key. A round trip through JSON turns
   it into a list, which is unhashable -- so positions are coerced back on
   the way in. This is exactly the sort of return-shape detail Phase S1 is
   meant to pin down properly; until it does, the coercion lives here.
"""

import contextlib
import contextvars
import logging
import re
import threading
import time
import uuid
from typing import Optional

import httpx

from robot.interface import (AUTONOMY_LAPSED, BATTERY_CHECK, BATTERY_POWEROFF, BATTERY_RESERVE,
                             PERSON_STOP, AutonomyLapsed, BatteryReserve,
                             Preempted, RobotInterface, StoppedByPerson,
                             unusable_battery, unusable_grid, unusable_scan,
                             unusable_wheels, unusable_odometry)
from robot.motion import SafetyViolation
from robot.identity import mission_headers  # Y18 (3.309): x-mission-id

logger = logging.getLogger("remote_robot")

DEFAULT_TIMEOUT_S = 10.0
# 3.399.R: one try at voiding a start (`void_start`); the next one follows.
VOID_TIMEOUT_S = 3.0
# 3.252.J: a spoken line's request, and each poll of what plays, have short
# deadlines of their own: the start line waits on them before the first move.
# The say's is 2 s: the server may spend up to 1 s ending a chirp or an old
# line before the new one starts (two CLOSE_WAIT_S, Thermos).
SAY_TIMEOUT_S = 2.0
SOUND_POLL_TIMEOUT_S = 0.5
SAY_TARGET_MAX_CHARS = 40
# 3.171: under the robot server's 24 s (0.8 x `tick_timeout_s`) before a
# silence reads as a hang. That runs from the brain's last word, so a close
# that needs all 20 s can still land after it.
MISSION_CLOSE_RETRY_S = 20.0
MISSION_CLOSE_EVERY_S = 2.0
# 3.274: a failed read of /health's scan_expected is asked again after this, not
# on every blind vet (review); the answer meanwhile is True (refuse more).
SCAN_EXPECTED_RETRY_S = 5.0

# Phase M4. Every command names its driver so `robot/server.py` can apply a
# decided priority order rather than letting the last writer win. "brain" is
# the autonomous rank: a person tapping the twin's D-pad outranks it and
# takes the robot, which is the whole point -- see AGENT-HARNESS.md.
DEFAULT_DRIVER = "brain"


class MissionHalted(RuntimeError):
    """Raised when something tries to move a robot whose mission has already
    ended (`mission_runner._HaltGate`), or whose brain is shutting down
    (`MoveDoor`). Expected, not exceptional."""


class MoveDoor:
    """3.434.F: the last thing a motion command passes in this process, right
    before its request. Open until the brain shuts down; shut for good then.
    Refusing and counting share one lock, so once `shut()` returns, every move
    that can still reach the robot server is in its count."""

    def __init__(self):
        self._lock = threading.Lock()
        self._shut = False
        self._in_flight = 0
        self._quiet = threading.Event()
        self._quiet.set()

    @contextlib.contextmanager
    def passing(self, what: str):
        with self._lock:
            refused = self._shut
            if not refused:
                self._in_flight += 1
                self._quiet.clear()
        if refused:
            logger.info("%s refused at the door: the brain is shutting down", what)
            raise MissionHalted(f"the brain is shutting down -- refusing {what}")
        try:
            yield
        finally:
            with self._lock:
                self._in_flight -= 1
                if not self._in_flight:
                    self._quiet.set()

    def shut(self) -> int:
        """How many moves had passed and are not answered yet."""
        with self._lock:
            self._shut = True
            return self._in_flight

    def wait_quiet(self, timeout_s: float) -> bool:
        """Whether every move that passed has been answered (or given up)."""
        return self._quiet.wait(timeout_s)


class RobotTransportError(RuntimeError):
    """The robot server was unreachable, timed out, or answered with an
    error status. Distinct from SafetyViolation: that means the robot
    heard the command and refused it, this means nobody heard it."""


class RobotUnreachable(RobotTransportError):
    """3.208: the request got no HTTP answer at all -- the connection was
    refused or reset, a read or write failed, it timed out, or the reply
    broke the protocol (`httpx.TransportError`, but `UnsupportedProtocol`
    and `LocalProtocolError`, which are our own URL or code). A subclass, so
    every `except RobotTransportError` still catches it; MissionRunner
    counts it against the robot link's budget, on any route. Whether the
    robot executed a lost POST is unknown -- which is why nothing re-sends
    one. Every answer the server GAVE (any status) is not this."""

    def __init__(self, method: str, path: str, message: str):
        super().__init__(message)
        self.method = method
        self.path = path


class StartRefused(RobotTransportError):
    """3.399.R: the robot server refused a person's start and lifted nothing.
    `reason` is its word (`stopped_since`, `restarted`, `no_mark`, `voided`),
    `mark` its Stop mark as it is now."""

    def __init__(self, reason: str, mark: Optional[dict] = None):
        super().__init__(f"the robot server refused the start: {reason}")
        self.reason, self.mark = reason, mark


class StartUnanswered(RobotTransportError):
    """3.399.R: a start's `/autonomy/resume` got no answer to trust: whether
    it lifted a Stop is unknown until `void_start(start_id)` is answered."""

    def __init__(self, start_id: str, error: BaseException):
        super().__init__(str(error))
        self.start_id = start_id


def is_unanswered(error: BaseException) -> bool:
    """3.208: did this `httpx` error leave the request with no answer from
    the far end (the link), rather than come from our own URL or code?"""
    return (isinstance(error, httpx.TransportError)
            and not isinstance(error, (httpx.UnsupportedProtocol, httpx.LocalProtocolError)))


class LinkTally:
    """3.208: one step tick's unanswered requests (`LinkHealth.begin_tick`)."""

    __slots__ = ("unanswered", "last_error")

    def __init__(self):
        self.unanswered = 0
        self.last_error: Optional[str] = None


class LinkHealth:
    """3.208: the brain's record of its link to the robot server, shared by
    the clients that talk to it (`RemoteRobot`, and `RemoteWorld` when the
    world is served there). `answered` counts requests that got an HTTP
    answer (any status), from any thread: any answer means the link is up.
    Unanswered requests (`is_unanswered`) are counted globally AND in the
    tally of the step tick whose context made them (`begin_tick`, a context
    variable: the tick's thread and anything it runs under
    `contextvars.copy_context()`), so a request lost on another thread -- a
    brain-server route, a closing mission's retries -- never gates the
    mission's move. MissionRunner reads both. Reports only; it changes no
    request."""

    def __init__(self):
        self._lock = threading.Lock()
        self.answered = 0
        self.unanswered = 0
        self.last_error: Optional[str] = None
        self._tally: contextvars.ContextVar = contextvars.ContextVar("link_tally", default=None)

    def begin_tick(self) -> tuple:
        """A fresh tally for the current context: `(tally, token)`; hand the
        token to `end_tick`."""
        tally = LinkTally()
        return tally, self._tally.set(tally)

    def end_tick(self, token) -> None:
        self._tally.reset(token)

    def note_answer(self) -> None:
        with self._lock:
            self.answered += 1

    def note_lost(self, error: str) -> None:
        tally = self._tally.get()
        with self._lock:
            self.unanswered += 1
            self.last_error = error
            if tally is not None:
                tally.unanswered += 1
                tally.last_error = error

    def counts(self) -> tuple:
        with self._lock:
            return self.answered, self.unanswered


# A `_tupleize` helper used to live here, turning a JSON list back into the
# tuple `MissionAgent` keyed its visited set with. Gone with the grid cell it
# existed for (`PLAN-ros-alignment.md`): the agent buckets a world pose now,
# and no frame or action ack carries a `position` to restore.


class RemoteRobot(RobotInterface):
    """HTTP client of robot/server.py, implementing the same interface
    the in-process backends do."""

    def __init__(
        self,
        base_url: str,
        secret: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT_S,
        client: Optional[httpx.Client] = None,
        driver: str = DEFAULT_DRIVER,
    ):
        self.base_url = base_url.rstrip("/")
        self.driver = driver
        self.headers = {"x-driver": driver}
        if secret:
            # UTF-8 bytes: httpx refuses a non-ASCII str header, and every
            # gate admits a secret's UTF-8 form (3.267 open work 7).
            self.headers["x-app-secret"] = secret.encode("utf-8")
        # An injected client is how tests mount the robot app in-process
        # (httpx.ASGITransport) without a real socket; production passes
        # nothing and gets a plain pooled client.
        self._client = client or httpx.Client(base_url=self.base_url, timeout=timeout)
        self._owns_client = client is None
        self.door = MoveDoor()       # 3.434.F: shared with this robot's navigators
        self.mission_id: Optional[int] = None   # 3.171: the last Start's
        self.start_id: Optional[str] = None     # 3.399.R: its ID, set before it is sent
        # 3.208: what this client's requests got back; RemoteWorld shares it
        # when the world is served by the same robot server.
        self.link = LinkHealth()
        self._scan_expected: Optional[bool] = None    # 3.274: the server's, once read
        self._scan_expected_retry_at = 0.0
        self._body = None                             # Y7: GET /body, once read

    # ---------- driving ----------

    def drive_forward(self, speed: int = 50, duration: float = 0.5) -> dict:
        return self._action("FORWARD", speed=speed, duration=duration)

    def reverse(self, speed: int = 50, duration: float = 0.5) -> dict:
        return self._action("REVERSE", speed=speed, duration=duration)

    def turn_left(self, angle: int = 90) -> dict:
        return self._action("LEFT", angle=angle)

    def turn_right(self, angle: int = 90) -> dict:
        return self._action("RIGHT", angle=angle)

    def stop(self) -> dict:
        """Uses the server's dedicated /stop route rather than
        /action {"action": "STOP"} -- /stop is the one the robot server
        guarantees is always available."""
        body = self._request("POST", "/stop")
        return body.get("result", {})

    def close_mission(self, mission_id: int) -> None:
        """3.171: tell the robot server this mission is over, so a final
        `/stop` lost on the way reads as no hung brain. Blocks, so it runs on
        its own thread. Sent again while the link is down, inside the time
        the server waits before calling a silence a hang; a 4xx (an older
        server, a refused secret) is an answer. Reports only, so it logs and
        never raises."""
        deadline = time.monotonic() + MISSION_CLOSE_RETRY_S
        while True:
            try:
                self._request("POST", "/autonomy/mission-closed", json={"mission_id": mission_id})
                return
            except RobotTransportError as e:
                if re.search(r"HTTP 4\d\d", str(e)):
                    logger.info("mission close not taken: %s", e)
                    return
                if time.monotonic() + MISSION_CLOSE_EVERY_S > deadline:
                    logger.warning("mission close never reached the robot server: %s", e)
                    return
            except Exception as e:  # noqa: BLE001 -- a closed client, a malformed reply
                logger.warning("mission close failed: %s", e)
                return
            time.sleep(MISSION_CLOSE_EVERY_S)

    def _open(self, body: dict) -> dict:
        """3.399.R: one start's `/autonomy/resume`, under an ID of its own, so
        a start whose answer is lost can be undone by that ID."""
        self.mission_id = None
        self.start_id = start_id = uuid.uuid4().hex
        try:
            return self._request("POST", "/autonomy/resume", json={**body, "start_id": start_id})
        except Exception as e:  # noqa: BLE001 -- a 4xx was not run; anything else may have been
            if re.search(r"HTTP 4\d\d", str(e)):
                raise
            raise StartUnanswered(start_id, e) from e

    def resume_autonomy(self, mark: Optional[dict] = None,
                        stops: Optional[list] = None) -> Optional[str]:
        """3.84: lift a person's Stop's latch. The brain calls it when a
        mission STARTS, never otherwise. Who set the latch it lifted, else
        None; a robot server older than 3.84 has no such route and nothing
        to lift. 3.171: keeps this Start's `mission_id`. 3.399.R: `mark` and
        `stops` are the page's at its tap; `StartRefused` when the robot
        server says a person's Stop stands, `StartUnanswered` with no answer."""
        try:
            reply = self._open({} if mark is None else {"mark": mark, "stops": list(stops or [])})
        except StartUnanswered:
            raise
        except RobotTransportError as e:
            if "HTTP 404" in str(e):
                return None
            raise
        if reply.get("refused"):
            raise StartRefused(reply["refused"], reply.get("stop_mark"))
        self.mission_id = reply.get("mission_id")
        if not reply.get("resumed"):
            return None
        return reply.get("stopped_by") or "unknown"

    def open_mission(self) -> Optional[dict]:
        """3.163.B: a schedule's start. Opens the mission on the robot server
        and keeps its `mission_id`, but lifts NO latch: under one the server
        opens nothing and this answers who set it. None when it opened. A
        server older than the `lift` field raises, so a schedule never starts
        on one that would lift a Stop."""
        reply = self._open({"lift": False})
        if reply.get("refused"):
            return {"refused": reply["refused"], "by": reply.get("stopped_by")}
        if reply.get("mission_id") is None:
            # A shutdown under way, or a driver that opens no mission.
            raise RobotTransportError("POST /autonomy/resume: the robot server opened no mission")
        self.mission_id = reply.get("mission_id")
        return None

    def get_health(self) -> dict:
        """3.163.B: the robot server's `/health` (the latch, who holds the
        robot, its mode), for a schedule's checks."""
        return self._request("GET", "/health")

    def relatch_autonomy(self, by: str) -> bool:
        """3.76 K2: put back a latch `resume_autonomy()` lifted for a mission
        that never started. True if it latched (False: one was set since).
        3.399.R: names the start, so it puts back that start's lift alone."""
        body = {"by": by} if self.start_id is None else {"by": by, "start_id": self.start_id}
        return bool(self._request("POST", "/autonomy/relatch", json=body).get("latched"))

    def void_start(self, start_id: str) -> bool:
        """3.399.R: undo a start whose resume got no answer, met or not yet
        met. True once the robot server has answered. A server older than the
        route (its own 404) has nothing to undo by an ID. Never raises."""
        try:
            r = self._client.post(f"{self.base_url}/autonomy/void", json={"start_id": start_id},
                                  headers={**self.headers, **mission_headers()},
                                  timeout=VOID_TIMEOUT_S)
            body = r.json()
        except Exception as e:  # noqa: BLE001 -- no answer, or a proxy's page: asked again
            logger.warning("a start could not be voided yet: %s", e)
            return False
        if not isinstance(body, dict):
            return False
        # A proxy's 404 is no answer: the robot server's own says exactly this.
        old = r.status_code == 404 and body.get("detail") == "Not Found"
        if old:
            logger.warning("this robot server cannot undo a start (no /autonomy/void): a person's "
                           "Stop that start lifted stays lifted")
        return old or (r.status_code == 200 and "undone" in body)

    def sim_map(self) -> Optional[str]:
        """3.88 A: the simulated house behind this robot server (its
        /health's `sim_map`), for the record of a goal choice. None on the
        car, or when it cannot be read -- never an error."""
        try:
            name = self._request("GET", "/health").get("sim_map")
        except Exception:  # noqa: BLE001 -- a label, not a reason to refuse a start
            return None
        return name if isinstance(name, str) else None

    def say(self, event: str, target: Optional[str] = None) -> dict:
        """3.252.J: `POST /sound {"say": event, "target": ...}`. The target's
        words are cut to 40 characters here as well as on the server, and
        go nowhere else. Its own short deadline, and outside 3.208's link
        record: speech that fails never ends a mission. Never raises."""
        body: dict = {"say": event}
        if isinstance(target, str) and target.strip():
            body["target"] = target.strip()[:SAY_TARGET_MAX_CHARS]
        return self._sound_request("POST", body, SAY_TIMEOUT_S)

    def sound_playing(self, sound_id: int) -> bool:
        """3.252.J: `GET /sound`'s `id` is still `sound_id`. False on any
        failure, so a wait on it ends."""
        reply = self._sound_request("GET", None, SOUND_POLL_TIMEOUT_S)
        return reply.get("id") is not None and reply.get("id") == sound_id

    def _sound_request(self, method: str, body: Optional[dict], timeout_s: float) -> dict:
        try:
            response = self._client.request(
                method, f"{self.base_url}/sound", json=body, timeout=timeout_s,
                headers={**self.headers, **mission_headers()})
        except Exception as e:  # noqa: BLE001 -- speech never ends a mission
            return {"ok": False, "reason": "unreachable", "detail": f"{type(e).__name__}"}
        if response.status_code >= 400:
            # An older server (no `say`: 422) or a refused secret.
            return {"ok": False, "reason": "no_audio",
                    "detail": f"HTTP {response.status_code}"}
        try:
            reply = response.json()
        except ValueError:
            return {"ok": False, "reason": "no_audio", "detail": "not JSON"}
        return reply if isinstance(reply, dict) else {"ok": False, "reason": "no_audio"}

    def vets_moves_on_server(self) -> bool:
        """3.228.B: every move this body makes is a POST /action that the
        robot server vets again with its own controller (rule 4), so the
        brain's controller may pass it an `astern_occluded` REVERSE."""
        return True

    def lidar_self_box_cm(self):
        """3.218: the robot server's lidar self box (its /health's
        `lidar_self_box_cm`), so the brain's own controller judges the scan
        as the server does. None when there is none or it cannot be read:
        the brain's controller then refuses more, never less."""
        try:
            return self._request("GET", "/health").get("lidar_self_box_cm")
        except Exception as e:  # noqa: BLE001 -- no box is the conservative answer
            # 3.229 review: read once, as the mission's controller is built;
            # a failure here runs the whole mission with no box (on the
            # Rover, every escape refused at 0.0 cm), so it must not be silent.
            logger.warning("lidar self box unreadable (%s): the brain's safety check "
                           "runs without one this mission", e)
            return None

    def describe(self):
        """Y7 (3.277): the robot server's body description (`GET /body`), so
        the brain describes the body the server drives, never one it imports.
        Read once and kept (a body does not change while its server runs).
        A failure raises -- `RobotUnreachable`, `RobotTransportError` (a 404
        from a server older than Y7), or `robot.body.BodyError` -- and is
        asked again on the next call: a description is never guessed. Y8
        makes the brain's consumers read it."""
        if self._body is None:
            from robot.body import BodyDescription
            self._body = BodyDescription.from_dict(self._request("GET", "/body"))
        return self._body

    def scan_expected(self) -> bool:
        """3.274 (Y1C): the robot server's body's answer (its /health's
        `scan_expected`), so the brain's own controller refuses a blind turn
        exactly when the server would. True when it cannot be read or the
        server does not say (an older one): the brain's controller then
        refuses more, never less. An answer the server gave -- or did not
        give, from a server too old to know -- is kept (a body does not
        change while its server runs); a failed read is asked again only
        after `SCAN_EXPECTED_RETRY_S` (review: not on every blind vet)."""
        if self._scan_expected is not None:
            return self._scan_expected
        now = time.monotonic()
        if now < self._scan_expected_retry_at:
            return True
        try:
            said = self._request("GET", "/health").get("scan_expected")
        except Exception as e:  # noqa: BLE001 -- unreadable: expected, the conservative answer
            self._scan_expected_retry_at = now + SCAN_EXPECTED_RETRY_S
            logger.info("scan_expected unreadable (%s): the brain treats the body as having a lidar", e)
            return True
        self._scan_expected = said if isinstance(said, bool) else True
        if not isinstance(said, bool):
            logger.warning("the robot server does not say scan_expected (older than 3.274): "
                           "the brain treats the body as having a lidar, so blind turns are refused")
        return self._scan_expected

    # ---------- camera pan ----------

    def look_left(self) -> dict:
        return self._action("LOOK_LEFT")

    def look_right(self) -> dict:
        return self._action("LOOK_RIGHT")

    def look_center(self) -> dict:
        return self._action("LOOK_CENTER")

    # ---------- sensing ----------

    def get_camera_frame(self) -> dict:
        return self._request("GET", "/frame")

    def teleop_latest(self) -> dict:
        """3.90 E: the teleop body's newest seq and boot_id, no frames."""
        return self._request("GET", "/teleop/frames?latest_only=true")

    def teleop_frames(self, after: int) -> dict:
        """3.90 E: the teleop body's kept frames newer than `after`, for the
        brain's stream recorder. A body that keeps none answers 400, raised
        here as ValueError."""
        return self._request("GET", f"/teleop/frames?after={int(after)}")

    def get_distance(self) -> float:
        return float(self._request("GET", "/distance")["distance_cm"])

    def get_odometry(self) -> dict:
        """Phase B. Overrides the all-unusable default for the same reason
        `get_depth_grid()` does: the robot on the other end may well have
        encoders, and inheriting the default would report that it did not.

        A 404 means the server predates the route and is answered with the
        honest no-op. Every other status raises, so a *broken* encoder is
        never quietly reported as an absent one."""
        try:
            return self._request("GET", "/odometry")
        except RobotTransportError as e:
            if "HTTP 404" in str(e):
                logger.info(
                    "robot server has no /odometry route -- reporting no odometry")
                return unusable_odometry()
            raise

    def get_wheel_state(self) -> dict:
        """Phase R2. Same 404 rule as `get_odometry()`: a server that predates
        the route has no wheel state to give and says so; any other failure
        raises, so a broken encoder never reads as an absent one."""
        try:
            return self._request("GET", "/wheels")
        except RobotTransportError as e:
            if "HTTP 404" in str(e):
                logger.info("robot server has no /wheels route -- reporting no wheel state")
                return unusable_wheels()
            raise

    def get_battery(self) -> dict:
        """3.70 E4. Same 404 rule as `get_odometry()`: a server that
        predates the route has no battery to report."""
        try:
            return self._request("GET", "/battery")
        except RobotTransportError as e:
            if "HTTP 404" in str(e):
                logger.info("robot server has no /battery route -- reporting no battery")
                return unusable_battery()
            raise

    def get_scan(self, max_range_m: Optional[float] = None) -> dict:
        """Phase R2. Same 404 rule: an older server is honestly lidar-less.
        The range hint (3.18) travels as a query parameter, so the robot
        server's own sim casts only as far as the safety check needs."""
        path = "/scan" if max_range_m is None else f"/scan?max_range_m={max_range_m:g}"
        try:
            return self._request("GET", path)
        except RobotTransportError as e:
            if "HTTP 404" in str(e):
                logger.info("robot server has no /scan route -- reporting no scan")
                return unusable_scan()
            raise

    def get_depth_grid(self) -> dict:
        """Phase M2. Overrides `RobotInterface`'s all-unusable default,
        because the robot on the other end of this socket may well have a
        depth sensor and inheriting the default would report that it did
        not -- a silent lie in exactly the direction a safety consumer
        must not be lied to.

        A 404 is the one error not treated as a transport failure: it means
        this server predates the route, which is a real state (the deployed
        stacks are redeployed one at a time), and the honest answer for it
        is the same all-unusable grid any sensorless backend gives. Every
        other status still raises, so a broken sensor is not quietly
        reported as an absent one."""
        try:
            return self._request("GET", "/depth")
        except RobotTransportError as e:
            if "HTTP 404" in str(e):
                logger.info("robot server has no /depth route -- reporting no depth sensor")
                return unusable_grid()
            raise

    # ---------- internal ----------

    def _action(self, action: str, **kwargs) -> dict:
        with self.door.passing(action):
            body = self._request("POST", "/action", json={"action": action, **kwargs})
        if body.get("executed") is False:
            detail = body.get("detail", f"{action} blocked by robot server")
            # Phase M4: which refusal this is decides what the caller
            # should do, and the two answers are opposites. A safety veto
            # means *this move* was unsafe and the next one may be fine, so
            # it raises what the in-process path raises and the agent's
            # existing except-clause treats it as an implicit STOP. A
            # preemption means *this driver* is no longer in charge, and
            # retrying is exactly wrong -- MissionRunner ends the mission.
            #
            # Branching on `reason` rather than on the prose: a server
            # older than M4 sends no reason at all, and everything it
            # refuses is a safety veto, which is what the fallback below
            # preserves.
            if body.get("reason") == PERSON_STOP:
                # 3.84: a person's Stop latched autonomy off -- the end of
                # the mission, `cancelled` by that Stop.
                raise StoppedByPerson(detail)
            if body.get("reason") == AUTONOMY_LAPSED:
                # 3.145: this brain fell silent past its goal's lease (a
                # freeze); the robot server ended the goal -- the mission ends.
                raise AutonomyLapsed(f"{AUTONOMY_LAPSED}: {detail}")
            if body.get("reason") in (BATTERY_RESERVE, BATTERY_POWEROFF):
                # 3.137: the battery ladder took autonomy away -- the end of
                # the mission, `out_of_budget`, never a veto to retry.
                raise BatteryReserve(f"{body['reason']}: {detail}")
            if body.get("reason") == BATTERY_CHECK:
                # 3.137: a low reading is being read again at rest. A veto
                # for this move only, named so the runner does not count it
                # as the way ahead being blocked.
                raise SafetyViolation(f"{BATTERY_CHECK}: {detail}")
            if body.get("reason") == "preempted":
                raise Preempted(detail)
            if body.get("reason") == "ros_unavailable":
                # 3.24 G3: the drive chain itself is gone. Not a veto to
                # steer around -- the end of the mission (only a person
                # drives on the fallback), which MissionRunner makes of any
                # transport failure: `failed`, with this reason.
                raise RobotTransportError(f"ros_unavailable: {detail}")
            if body.get("reason") == "no_feedback":
                # 3.34: the robot cannot measure its wheels and will not move
                # them. Same answer as a dead drive chain: the end of the
                # mission, `failed`, naming why -- not a veto to turn from.
                raise RobotTransportError(f"no_feedback: {detail}")
            raise SafetyViolation(detail)
        return body.get("result", {})

    def _request(self, method: str, path: str, json: Optional[dict] = None) -> dict:
        try:
            response = self._client.request(
                method, f"{self.base_url}{path}", json=json,
                headers={**self.headers, **mission_headers()},  # Y18
            )
        except httpx.HTTPError as e:
            if is_unanswered(e):            # 3.208: the link, not our URL or code
                self.link.note_lost(f"{method} {path}: {e}")
                raise RobotUnreachable(method, path, f"{method} {path} failed: {e}") from e
            raise RobotTransportError(f"{method} {path} failed: {e}") from e
        self.link.note_answer()

        if response.status_code == 400:
            # Matches robot/safety.py's own dispatch error for an unknown verb.
            raise ValueError(response.json().get("detail", "bad request"))
        if response.status_code >= 400:
            raise RobotTransportError(
                f"{method} {path} -> HTTP {response.status_code}: {response.text[:200]}"
            )
        return response.json()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "RemoteRobot":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
