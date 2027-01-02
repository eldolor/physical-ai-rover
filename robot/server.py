# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
server.py

Phase 9 (the sim-testable portion) -- the real Wi-Fi control API from the
build plan, exercised entirely against the mock backend for now. Since
RobotInterface is identical for sim and hardware, this file doesn't
change at all when Phase 11 swaps in the real backend -- only
config/robot.yaml's `mode` does.

Endpoints:
    GET  /            serves web-twin/index.html (the digital twin UI)
    GET  /app.js                  the twin's client script (was inline)
    GET  /ui.css, /twin.css      the twin's stylesheets (3.132; were inline)
    GET  /strings.js              the twin's words, operator and Engineer voices (3.132)
    GET  /js/{name}               the twin's ES modules, web-twin/js/ (3.132 Stage 2B)
    GET  /manifest.json           PWA manifest, for "Add to Home Screen"
    GET  /icons/icon-192.png      referenced by manifest.json and
    GET  /icons/icon-512.png      index.html's <link rel="icon">
    GET  /icons/apple-touch-icon.png
                                   iOS home-screen icon -- manifest.json's
                                   icons are ignored by iOS Safari's "Add
                                   to Home Screen", which only reads this
                                   apple-touch-icon <link> tag
    POST /action   {"action": "FORWARD", "speed": 50, "duration": 0.5}
    POST /stop     always-available stop
    GET  /distance
    GET  /frame
    GET  /teleop/frames?after=<seq>   3.90 E: the kept pushed frames newer
                   than seq, for the brain's walk recorder (`lost` counts
                   any that fell out of the buffer)
    POST /teleop/frame   {"image_base64": "...", "media_type": "image/jpeg"}
                   only meaningful when config/robot.yaml's mode is
                   "teleop" (PLAN-teleop-robot.md) -- pushes a live phone
                   frame into sim/teleop_robot.py's TeleopRobot, which
                   GET /frame then hands back on the next pull. 400 on any
                   other mode, since a frame with nothing to read it would
                   silently vanish otherwise.
    GET  /health   watchdog status + last command age

Every /action call goes through robot/safety.py, same as the sim agent
loop -- a human driving over Wi-Fi gets the exact same collision
protection an AI decision does. This is a deliberate extension of "AI
sits at the bottom of the safety hierarchy": nothing that can move the
robot bypasses the safety layer, regardless of who's driving.

Auth: every route except /health, / and the page's static assets requires a
matching x-app-secret header when APP_SHARED_SECRET is set in the
environment (see require_secret() below) -- needed because the server is
reachable from the public internet through service/tunnel/. /health stays
open (a health check cannot always send custom headers) and / stays open
(the page has to load before a user can enter the secret in the UI).

Watchdog (build plan Phase 9; failsafe B3.1 in
PLAN-brain-relocation.md): if commands stop arriving for ~1 second, the
motors stop. `last_command_at` is updated by /action, /stop and non-zero
/wheels (under drive: ros, every actuator post) -- a sensing read is not a
command, and counting one would let a passive observer (the twin polling
/frame while it watches a mission) hold the watchdog off indefinitely. A background task polls it and calls
robot.stop() once it's stale.

ROUTE_PREFIX (env var, unset/empty by default): prepended to every route
below. Exists so a second instance of this exact file -- same image, same
code, different ECS task -- can share the twin's load balancer instead of
needing one of its own (cloudformation/teleop-robot.yaml, PLAN-teleop-robot.md).
The twin's own deployment leaves this unset, so its URLs are unaffected.

ROBOT_CONFIG_PATH (env var, unset by default): overrides which
config/robot.yaml the module-level `app` below loads, same pattern as
ROUTE_PREFIX/ROBOT_MODE. `create_app(config_path)` already took an
explicit path for tests that construct an app object directly; this is
what lets a *live* `uvicorn robot.server:app` subprocess do the same --
tests/test_watchdog_integration.py (Phase S4) is the one thing that needs
it, to point a live server at a temp config with a short
watchdog_timeout_s and sim.realtime: true without editing the real one.

Its original description -- "detects a dead MacBook" -- narrows once the
brain runs on the Pi and talks to this server over localhost, since a
dead link is no longer the likely cause. The job it keeps is the one that
actually matters on hardware: **if a movement call energises the motors
and then crashes before px.stop(), nothing else catches it.** It is also
the only guard that sees a command dispatched microseconds before a
mission was stopped. The brain's own failsafes (B3.2's vision-failure
budget, B3.3's hung-tick dead-man, both in control/) cover different
failures and cannot substitute for this one.

The go/no-go decision (watchdog_should_stop) is a pure function tested
directly in tests/test_server.py -- the async polling loop itself needs a
running event loop and is exercised by actually running the server (see
README), not in the automated unit suite.
"""

import contextvars
import gc
import hmac
import itertools
import json
import queue
import re
import os
import shutil
import signal
import subprocess
import threading
import math
import numbers
import time
import uuid

import httpx
import asyncio
import logging
from collections import OrderedDict, deque
from contextlib import asynccontextmanager, contextmanager, nullcontext
from pathlib import Path
from typing import Annotated, List, Literal, Optional

from fastapi import Body, Depends, FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field, StrictInt, StrictStr, model_validator

from config.schema import load as load_robot_config
from robot.body import description_of
from robot.factory import get_robot, robot_mode
from robot.identity import (
    MissionTraceMiddleware, clean_mission_id, clear_mission_id, configure_logging,
    current_mission_id, log_identity, request_mission_id, set_mission_id,
)
from robot import audio as audio_mod
from robot import demo_recorder
from robot.battery_ladder import CHECK, CLEAR, POWEROFF, RESERVE, BatteryLadder
from robot.interface import (
    BATTERY_CHECK, BATTERY_POWEROFF, BATTERY_RESERVE, DRIVER_AUTONOMOUS, DRIVER_MANUAL,
    AUTONOMY_LAPSED, DRIVER_UNKNOWN, PERSON_STOP, SHUTTING_DOWN, STOPPED, VERB_STOP_BASELINE,
    WheelFeedbackLost, driver_priority, scan_expected_of)

# The ROS container's driver name on POST /wheels (R2b, R4).
ROUTE_LOOK_S = 0.25     # 3.230.C: how often the hold run asks the board's route
DRIVER_ROS = "ros"
from robot.secret_gate import encodable as _encodable, refuse_unusable_secret
from robot.safety import SafetyController, SafetyViolation, path_zone_indices
from robot.hold_run import HoldRun, hold_line
from robot.veto_run import VetoRun
from robot.wedge_watch import (HOLD_S, HazardSpots, SpotBook, WedgeWatch,
                               hazard_spots_from, spot_ahead, spot_ahead_m,
                               spot_r_m)
from world.bridge_faults import classify as bridge_fault, headers_for, refusal_reason
from world.factory import get_world
from world import nogo as nogo_mod
from robot.stairs_guard import REFRESH_S as STAIRS_REFRESH_S, StairsGuard
from robot.tilt_guard import BACKING as TILT_BACKING, TiltGuard, \
    drop_guard_armed as tilt_drop_armed, record_at_start as tilt_record_at_start
from robot.stop_owed import StopOwed, default_file as stop_owed_file
from robot.speed_limit import SpeedLimit, cap_verb, parse as parse_speed_limit, MIN_CAP_M_S

logger = logging.getLogger("server")

_TWIN_INDEX_HTML = Path(__file__).resolve().parent.parent / "web-twin" / "index.html"
_TWIN_APP_JS = Path(__file__).resolve().parent.parent / "web-twin" / "app.js"
# 3.132 Stage 1: the twin's style, out of index.html. ui.css is the project's
# shared tokens and base rules (web-shared/), twin.css the twin's own.
_SHARED_UI_CSS = Path(__file__).resolve().parent.parent / "web-shared" / "ui.css"
_TWIN_STRINGS_JS = Path(__file__).resolve().parent.parent / "web-twin" / "strings.js"
_TWIN_CSS = Path(__file__).resolve().parent.parent / "web-twin" / "twin.css"
# 3.132 Stage 2B: the modules app.js imports, one ES module a file, and the
# only names /js/{name} answers: a plain file name ending .js.
_TWIN_JS_DIR = Path(__file__).resolve().parent.parent / "web-twin" / "js"
_TWIN_MODULE_NAME = re.compile(r"[A-Za-z0-9_-]+\.js")
_TWIN_MANIFEST_JSON = Path(__file__).resolve().parent.parent / "web-twin" / "manifest.json"
_TWIN_ICONS_DIR = Path(__file__).resolve().parent.parent / "web-twin" / "icons"


def _secret_matches(header: str, expected: str) -> bool:
    """Whether an `x-app-secret` header carries `expected`, in constant time
    (3.267 open work 6). Starlette decodes a header's bytes as latin-1, and a
    non-ASCII secret reaches it in either of two forms, both accepted:
    a browser's fetch sends each character as one latin-1 byte (so the decoded
    text IS the secret), and curl or an httpx client sends UTF-8 bytes (so the
    header's latin-1 bytes ARE the secret's UTF-8). Both compares always run.
    A str outside latin-1 (no header can carry one; only a direct caller's)
    has no wire form, so only its text form is compared."""
    want = expected.encode("utf-8")
    try:
        wire = header.encode("latin-1")
    except UnicodeEncodeError:
        wire = b""
    as_text = hmac.compare_digest(header.encode("utf-8"), want)
    as_wire = hmac.compare_digest(wire, want)
    return as_text | as_wire


def require_secret(x_app_secret: str = Header(default="")):
    """Gate for movement/sensing routes once this server is reachable from
    the public internet (today through `service/tunnel/`'s ngrok domain;
    the ECS Fargate deployment it was written for was deleted 2026-09-05),
    not just a home LAN. /health is deliberately excluded -- it was first
    left open for a load balancer's health check, which cannot send custom
    headers, and stays open on purpose. Inert (no-op) when
    APP_SHARED_SECRET is unset, which is how local dev and the test suite
    run. Compared in constant time (Y19 S1), as bytes so a non-ASCII
    header is a 401 rather than compare_digest's TypeError. A non-ASCII
    secret is matched in either form a client sends it, a browser's
    latin-1 bytes or curl's UTF-8 (`_secret_matches`, 3.267 open work 6).
    A blank secret, or one with no UTF-8 bytes (set after start; at start it
    is refused), admits no one: `_gate_closed` (3.267 open work 8)."""
    expected = os.environ.get("APP_SHARED_SECRET", "")
    if expected and (_gate_closed(expected) or not _secret_matches(x_app_secret, expected)):
        raise HTTPException(status_code=401, detail="Missing or invalid x-app-secret header.")


def _gate_closed(expected: str) -> bool:
    """3.267 open work 8, the other gates' rule (`robot/secret_gate.py`): a
    set secret that is blank (whitespace only) or has no UTF-8 bytes (a lone
    surrogate) admits no one -- never the same spaces, never a 500."""
    return not expected.strip() or not _encodable(expected)


def refuse_open_hardware(mode: str) -> None:
    """Y19 S2: a robot with motors is never served open by accident.
    `require_secret` is inert without APP_SHARED_SECRET -- right for the
    simulator, the suite and local dev, wrong for a car started by hand
    without service/tunnel/run.sh, which would take movement commands from
    anyone on the LAN. So `mode: hardware` refuses to start without one,
    before any backend (serial port, lidar) is opened, unless the person
    says so in exactly `PICAR_INSECURE=1`."""
    # A blank secret counts as none here: the car is refused, as before
    # (since 3.267 open work 8 the gate admits no one on one, not " ").
    secret = os.environ.get("APP_SHARED_SECRET", "")
    if mode != "hardware" or secret.strip():
        return
    if os.environ.get("PICAR_INSECURE") == "1":
        if not secret:                 # a blank one is closed, not open: said at start
            logger.warning("mode: hardware with no APP_SHARED_SECRET: every route is OPEN "
                           "(PICAR_INSECURE=1)")
        return
    raise RuntimeError(
        "mode: hardware refuses to start without APP_SHARED_SECRET: every movement "
        "route would be open to anyone who can reach this port. Set APP_SHARED_SECRET "
        "(service/tunnel/run.sh does, from ~/.vision-picar-local-secrets), or "
        "PICAR_INSECURE=1 to run open on purpose (with APP_SHARED_SECRET unset: a blank "
        "one admits no one).")


async def require_secret_on_loop(x_app_secret: str = Header(default="")):
    """`require_secret` for a route that must never wait on the threadpool
    (3.145's heartbeat): FastAPI runs a sync dependency there, behind every
    sync route blocked on the bridge."""
    require_secret(x_app_secret)


# JSON's NaN and Infinity are refused at the door (3.76 M1): on the car
# `NaN > 2.0` is false, so the board was sent NaN, dropped it and kept its
# previous setpoint.
Finite = Annotated[float, Field(allow_inf_nan=False)]

# 3.399.R: the ID a page gives one tap of a Stop, or a brain gives one start.
# `none` (too short to be one) is a stop no person tapped, such as the page's
# own when it goes to the background: it latches as ever and is not counted.
ID_PATTERN = r"^[A-Za-z0-9_-]{8,64}$"
TapId = Annotated[str, Field(pattern=ID_PATTERN)]
NO_TAP = "none"


class _ShutDownTap(str):
    """3.448.B: the Stop inside a person's Shut down, which only this server can
    say (a header is a plain `str`). Counted as a person's Stop as ever, but it
    is not one that schedules wait out after the next start."""


SHUT_DOWN_TAP = _ShutDownTap("")
# 3.448.B: who a refused schedule is told pressed Stop, when a restart forgot.
EARLIER_STOP = "an earlier Stop"
# How many Stops and starts are kept, and how many of its own Stops a start may
# list. A Stop no longer kept counts as one the start does not know.
STOPS_KEPT, STARTS_KEPT, OWN_STOPS_MAX = 1000, 200, 64
# Why `/autonomy/resume` refuses a start, beside `person_stop` (a schedule's).
STOPPED_SINCE, RESTARTED = "stopped_since", "restarted"
NO_MARK, VOIDED = "no_mark", "voided"


def clean_tap(header: str) -> str:
    """The tap ID in a header: `NO_TAP`, an ID, or "" for none or a bad one.
    A bad one never refuses the Stop, and counts as a person's."""
    tap = (header or "").strip()
    return tap if tap == NO_TAP or re.match(ID_PATTERN, tap) else ""


# The verbs that move the body (`robot/safety.py`'s), as against LOOK_* (the
# camera only) and STOP: a person's move ends a nav2 goal (3.97).
BODY_MOVES = frozenset({"FORWARD", "REVERSE", "LEFT", "RIGHT"})
CAMERA_ONLY = frozenset({"LOOK_LEFT", "LOOK_RIGHT", "LOOK_CENTER", "LOOK_STEP", "TILT_STEP"})


class ActionRequest(BaseModel):
    action: str
    speed: int = 50
    duration: Finite = 0.5
    angle: int = 90

    @model_validator(mode="after")
    def _step_names_its_angle(self):
        # 3.220.B: `angle` defaults to a turn's 90; a camera step sent without
        # one would swing the camera a full quarter turn (review).
        if self.action in ("LOOK_STEP", "TILT_STEP") and "angle" not in self.model_fields_set:
            raise ValueError(f"{self.action} needs an explicit `angle`, the signed step in degrees")
        return self


class WheelsRequest(BaseModel):
    """R2b: left/right wheel angular velocities, rad/s, positive forward."""
    left_rad_s: Finite
    right_rad_s: Finite


class RelatchRequest(BaseModel):
    """3.76 K2: who set the latch `/autonomy/resume` lifted. 3.399.R: and the
    start that lifted it (a brain older than that sends none)."""
    by: str
    start_id: Optional[TapId] = None


class StopMark(BaseModel):
    """3.399.R: the persons' Stops counted, and the run of this server that
    counted them, as a page held them when Start was tapped."""
    run: str = Field(max_length=64)
    count: int = Field(ge=0)


class ResumeRequest(BaseModel):
    """3.163.B: `lift: false` opens a mission only when no Stop is latched
    (a schedule never lifts a person's Stop). 3.399.R: `mark` and `stops` are
    the page's at its tap (its Stop mark, and the ids of its own Stops tapped
    before it); `start_id` names this start, so a void or a relatch can undo it."""
    lift: bool = True
    mark: Optional[StopMark] = None
    stops: list[TapId] = Field(default_factory=list, max_length=OWN_STOPS_MAX)
    start_id: Optional[TapId] = None


class VoidRequest(BaseModel):
    """3.399.R: a start whose resume got no answer."""
    start_id: TapId


class LightsRequest(BaseModel):
    """3.252.D: the front lights, 0-255 each. Strict integers: a float, a
    string or a bool is refused (422), and a value out of range too --
    never clamped silently (DL1)."""
    model_config = {"extra": "forbid"}
    base: StrictInt = Field(ge=0, le=255)
    head: StrictInt = Field(ge=0, le=255)


class SoundRequest(BaseModel):
    """3.252.D: one of robot/audio.py's bundled sounds, by name. 3.252.J:
    or `say`, one of its spoken events (`LINES`), with `target` for `found`
    (cut to 40 characters by the speaker; up to 200 accepted, so a long
    one is cut, not refused). Exactly one of `sound` and `say`."""
    model_config = {"extra": "forbid"}
    sound: Optional[Literal[tuple(audio_mod.SOUNDS)]] = None      # type: ignore[valid-type]
    say: Optional[Literal[tuple(audio_mod.LINES)]] = None         # type: ignore[valid-type]
    target: Optional[StrictStr] = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _one(self):
        if (self.sound is None) == (self.say is None):
            raise ValueError("give exactly one of sound and say")
        if self.target is not None and self.say is None:
            raise ValueError("target goes with say")
        return self


class SimBatteryRequest(BaseModel):
    """3.163.B: the simulated pack's volts (sim only)."""
    v: float = Field(ge=0.0, le=30.0)


class MissionClosedRequest(BaseModel):
    """3.171: which Start's mission is over (`/autonomy/resume`'s `mission_id`)."""
    mission_id: int


class TeleopFrameRequest(BaseModel):
    # 3.90 E: bounded, now that the body keeps 16 of them (review): the
    # recording routes' own 4 MB a frame, as base64.
    image_base64: str = Field(max_length=4 * 1024 * 1024 * 4 // 3 + 4)
    media_type: str = "image/jpeg"


class StopMarks:
    """3.399.R: which persons' Stops this run of the server has counted, and
    what each start lifted. No clock is read. It has no lock of its own: every
    call is made under `goal_gen_lock`, in the same hold as the latch's own
    read or write."""

    def __init__(self):
        self.run = uuid.uuid4().hex         # another run's marks mean nothing here
        self.count = 0
        self._stops = deque(maxlen=STOPS_KEPT)      # (its number, its tap's id or None)
        self._starts = OrderedDict()        # start id -> its record
        self.last = None                    # the record of the last start accepted

    def mark(self) -> dict:
        return {"run": self.run, "count": self.count}

    def count_stop(self, tap: str) -> None:
        """A person's Stop. One tap counts once, however many requests carry
        its id. With no id it counts, and no start can list it."""
        if tap == NO_TAP or (tap and any(i == tap for _, i in self._stops)):
            return
        self.count += 1
        self._stops.append((self.count, tap or None))

    def refusal(self, mark: StopMark, own: list) -> Optional[str]:
        """Why a start tapped at `mark`, after its page's `own` Stops, may not
        go: a Stop counted since that is not one of those. All of them are
        read, not the newest alone, and one no longer kept is not listed."""
        if mark.run != self.run or mark.count > self.count:
            return RESTARTED
        since = [i for n, i in self._stops if n > mark.count]
        if len(since) < self.count - mark.count or any(i is None or i not in own for i in since):
            return STOPPED_SINCE
        return None

    def record(self, start_id: Optional[str]) -> Optional[dict]:
        return self._starts.get(start_id) if start_id else None

    def keep(self, start_id: Optional[str], **fields) -> dict:
        rec = {"was": None, "mission": None, "count": self.count, "undone": False, "answer": None,
               **fields}
        if start_id:
            self._starts[start_id] = rec
            while len(self._starts) > STARTS_KEPT:
                self._starts.popitem(last=False)
        return rec


# How often the watchdog loop wakes. Named (phase M5) because /health now
# publishes it: a health check has to know what "fresh" means for this
# server's own poll, and hardcoding a second copy of 0.1 in control/health.py
# is how the two would drift apart.
WATCHDOG_POLL_INTERVAL_S = 0.1

# 3.147: the reason a verb was ended because its autonomous caller hung up.
DRIVER_GONE = "driver_gone"
# 3.147: set, per `POST /action`, by `CallerWatch` to an Event that is set
# when the caller's connection closes before the answer is sent. Read by the
# endpoint (a threadpool thread gets a copy of the request's context).
CALLER_GONE: contextvars.ContextVar = contextvars.ContextVar("caller_gone", default=None)

# 3.454: this request's place in the order in which the server had them, set by
# `ArrivalOrder`; None outside a request. A person's STOP writes its own number
# (`goal_stop["halted"]`), and a person's command with a lower one, wherever it
# waited, does not move the robot after it. One counter for the process.
REQUEST_NO: contextvars.ContextVar = contextvars.ContextVar("request_no", default=None)
_arrivals = itertools.count(1)


class ArrivalOrder:
    """3.454: pure ASGI middleware that numbers each HTTP request as uvicorn
    hands it over: headers in, no thread asked for, `require_secret` not run.
    Every request, so a motion route added later has its number already."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        token = REQUEST_NO.set(next(_arrivals))
        try:
            await self.app(scope, receive, send)
        finally:
            REQUEST_NO.reset(token)


class CallerWatch:
    """3.147: pure ASGI middleware that hears a `POST /action` caller hang up.

    A brain killed mid-verb (3.135.B F6) has its sockets closed by its
    kernel; the server, waiting on nothing from it, never noticed, and the
    watchdog skips a running verb. Once the app has read the whole body, a
    task waits on the server's next message, which is `http.disconnect` when
    the connection closes -- or when the answer has been sent, by which time
    the verb is over and no longer registered (see `do_action`). Any other
    route passes through untouched."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope["type"] != "http" or scope.get("method") != "POST"
                or not scope.get("path", "").endswith("/action")):
            await self.app(scope, receive, send)
            return
        gone = threading.Event()
        token = CALLER_GONE.set(gone)
        listener = None

        async def listen():
            try:
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        gone.set()
                        return
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 -- a torn-down cycle: nothing to hear
                return

        async def body_receive():
            nonlocal listener
            message = await receive()
            if (message["type"] == "http.request" and not message.get("more_body")
                    and listener is None):
                listener = asyncio.ensure_future(listen())
            elif message["type"] == "http.disconnect":
                gone.set()
            return message

        try:
            await self.app(scope, body_receive, send)
        finally:
            CALLER_GONE.reset(token)
            if listener is not None:
                listener.cancel()
# 3.164: the share of the brain's `tick_timeout_s` a mission must be silent
# for to read as hung: above every healthy wait (the longest, a cloud call, is
# 20 s of 30), and below B3.3's deadline by more than a tick's work before a
# hang. A record only: it moves nothing.
TRIP_FRACTION = 0.8
# R2b: how often a standing wheel-velocity command is vetted and, in the sim,
# integrated. 20Hz is the rate nav2's local controller emits cmd_vel at, so
# the loop never runs slower than the thing feeding it.
WHEEL_LOOP_INTERVAL_S = 0.05
# 3.24 G3: how long the actuator plugin may be silent before the ROS stack
# counts as DOWN. It posts /wheels at 20 Hz, so 0.5 s is ten missed posts --
# long past jitter, well inside the watchdog.
ROS_SILENCE_S = 0.5
# After a stop that ends a nav2 goal (spec review 3, V2): how often the
# server re-reads the goal and re-sends the cancel until nav2 reports it no
# longer pending or active. Non-zero `ros` wheel commands are held at zero
# meanwhile, and for GOAL_STOP_SETTLE_S after -- the same derivation as
# robot/ros_drive.py's STOP_HOLD_S (twist_mux's input timeout plus the
# controller's cmd_vel_timeout, which add, plus one plugin period).
GOAL_STOP_POLL_S = 0.25
GOAL_STOP_SETTLE_S = 0.6
# 3.452.B: a goal post that got no clear answer can still land. The bridge waits
# up to 1.0 s for nav2 (its NAV2_WAIT_S) before it takes a goal; the rest is slack.
GOAL_LANDS_S = 1.5
LEASES_RETIRED_KEPT = 16        # 3.452: released goal leases remembered, one a mission
# 3.230.C12 (review): a verb's last twist still reaches the wheels through
# ROS this long after the verb ends -- the same chain, so the same sum.
VERB_TAIL_S = GOAL_STOP_SETTLE_S


def wheel_writer_of(state: dict, by_velocity: bool, now: float, back) -> Optional[str]:
    """3.230.C12: who wrote the standing command the wheel loop vets, for its
    hold and refusal labels. No veto reads it and it decides no motion; a
    `ros` refusal feeds `ros_veto` (`GET /world/goal`'s `vetoed`), as the
    loop's refusals of nav2 already do under `drive: direct`. Under `drive:
    ros` the actuator's posts never stamp `state["driver"]` (they take no
    authority), so the slot names whoever last claimed it -- the brain's last
    verb -- while nav2 drives a goal. So: `ros` when this drive's actuator
    posted within ROS_SILENCE_S, no verb is running (a brain's or a person's
    verb reaches the wheels as those same posts, and stays its own), nor
    ended within VERB_TAIL_S (its last twist still on its way; a person's
    claim is restamped at each verb's end, so the gaps between D-pad presses
    stay theirs), and the tilt guard's back-off (`back`) is not the command;
    else the slot, as before (and always under `drive: direct`, where every
    writer stamps it). `verbs_running` is read without `verbs_lock`: one
    int, for a label."""
    last = state["last_ros_post_at"]
    if (by_velocity and back is None and not state["verbs_running"]
            and last is not None and now - last < ROS_SILENCE_S
            and (state["driver"] in (None, DRIVER_ROS)
                 or now - state["driver_at"] >= VERB_TAIL_S)):
        return DRIVER_ROS
    return state["driver"]
# 3.72: the "Random house" button picks among the first this-many usable
# ProcTHOR houses -- the set 3.66 and 3.69 measure explore on.
RANDOM_HOUSES = 100
# ...and refuses for this long after the brain or nav2 last drove: a mission
# between moves holds no authority (it lapses in watchdog_timeout_s) -- a
# cloud step, an 8 s arrival confirmation -- yet must not wake in another
# house (3.72 review).
MISSION_QUIET_S = 30.0
# 3.137: how often the battery ladder reads the pack (on the robot's clock:
# the simulator's in process), and how long the wheels must have been still
# for a reading to count as taken at rest.
BATTERY_POLL_S = 0.5
BATTERY_REST_S = 0.5
# Each shutdown step's limit, and how long the power-off waits for the wheels.
BATTERY_STEP_TIMEOUT_S = 60.0
BATTERY_WHEELS_WAIT_S = 2.0
# 3.170: how long the phone waits, after the robot goes quiet in its power-off,
# before calling the power button safe. A placeholder until 3.137.C measures a
# real power-off on the board.
SHUTDOWN_SETTLE_S = 30.0
# 3.137.C: how long `powering_off` is reported before the command runs. On the
# board `systemctl poweroff` killed this server ~20 ms after the request, so a
# phone polling each second never saw the phase and showed "can't tell". Three
# of its polls; a failed command is still reported after it (the server lives).
# A person's Shut down only: the ladder's own power-off on a spent pack does not wait.
POWEROFF_NOTICE_S = 3.0
# 3.268: the signals a graceful shutdown arrives by; the stop each commands
# at once comes as this driver (a person's rank: unnamed in DRIVER_PRIORITY);
# how long the lifespan waits for that stop before its own.
SHUTDOWN_SIGNALS = (signal.SIGTERM, signal.SIGINT)
DRIVER_SHUTDOWN = "server-shutdown"
SIGNAL_STOP_WAIT_S = 1.0
# ...and how long it waits for a running verb or battery poll before close().
SHUTDOWN_DRAIN_S = 1.0
# 3.324: how long the lifespan waits for a nav2 goal's end (the Stop's
# goal-ending loop seeing nav2 report it over) before going down. No longer
# than SIGNAL_STOP_WAIT_S: a hung bridge never holds the exit past it.
SHUTDOWN_GOAL_WAIT_S = 1.0
# The refusals a power-off level answers with (3.137): the brain ends its
# mission on the first two; the third holds it for a reading at rest. 3.170's
# never reaches the brain.
BATTERY_REASONS = (BATTERY_RESERVE, BATTERY_POWEROFF, BATTERY_CHECK, SHUTTING_DOWN)
# Refusals a verb gets before it moves at all: no motion to stamp. (A safety
# veto is a pre-check, or a guarded verb that covered under 1 cm.)
REFUSED_UNMOVED = (*BATTERY_REASONS, "safety_distance")


# 3.137.E: the ladder's levels from the environment, for a test day's drain.
BATTERY_LEVEL_ENV = {"low_v": "BATTERY_LOW_V", "reserve_v": "BATTERY_RESERVE_V",
                     "poweroff_v": "BATTERY_POWEROFF_V",
                     "reserve_max_s": "BATTERY_RESERVE_MAX_S"}
# An override may not set Power-off below this: 3x P26A with no protection
# board, and the Jetson's input floor is 9 V (HARDWARE-BOM.md 6).
BATTERY_POWEROFF_FLOOR_V = 9.5


def battery_settings(config: dict, mode: str) -> dict:
    """The `battery:` block (3.137), with its environment overrides.

    The power-off command defaults to the real `systemctl poweroff` only on
    the car (`mode: hardware` with a real motor board): the simulator, and
    `SIM_MOTOR_BOARD=fake` on a desktop, get the logged stub, so a drain
    test can never power off the machine it runs on."""
    b = dict(config.get("battery") or {})
    steps = b.get("shutdown_steps") or []
    raw = os.environ.get("BATTERY_SHUTDOWN_CMDS", "")
    if raw:
        steps = json.loads(raw)
    steps = [(str(name), str(cmd)) for name, cmd in steps]
    if "BATTERY_POWEROFF_CMD" in os.environ:
        cmd = os.environ["BATTERY_POWEROFF_CMD"].strip() or None
    elif b.get("poweroff_cmd"):
        cmd = str(b["poweroff_cmd"])
    elif mode == "hardware" and os.environ.get("SIM_MOTOR_BOARD") != "fake":
        cmd = "systemctl poweroff"
    else:
        cmd = None
    out = {"low_v": float(b.get("low_v", 10.5)),
           "reserve_v": float(b.get("reserve_v", 10.2)),
           "poweroff_v": float(b.get("poweroff_v", 10.0)),
           "reserve_max_s": float(b.get("reserve_max_s", 120.0)),
           "reserve_speed": int(b.get("reserve_speed", 30)),
           "shutdown_steps": steps,
           "poweroff_cmd": cmd}
    # 3.137.E: a test day's levels (`test_day.py --key`), so a measured drain
    # can move them without a config commit. The ladder checks their order.
    for key, env in BATTERY_LEVEL_ENV.items():
        raw = os.environ.get(env, "").strip()
        if not raw:
            continue
        try:
            value = float(raw)
        except ValueError:
            raise ValueError(f"{env}={raw!r} is not a number") from None
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{env}={raw!r} must be a positive number")
        out[key] = value
    if os.environ.get("BATTERY_POWEROFF_V", "").strip() and \
            out["poweroff_v"] < BATTERY_POWEROFF_FLOOR_V:
        raise ValueError(f"BATTERY_POWEROFF_V={out['poweroff_v']:g} is under "
                         f"{BATTERY_POWEROFF_FLOOR_V:g} V: the Rover's cells are unprotected")
    return out


@contextmanager
def _held(lock):
    """Release a lock already acquired with `acquire(blocking=False)`."""
    try:
        yield
    finally:
        lock.release()


def _real(v) -> bool:
    """A finite number, not a bool: a body method's answer that may be used."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def finite_for_json(obj, path: str = "", bad: Optional[list] = None):
    """3.251: a copy of `obj` (dicts, lists, tuples as lists) with every
    non-finite float as None, the path of each appended to `bad`. FastAPI
    encodes with `allow_nan=False`, so one `inf` in a description block made
    all of /health a 500 (the Rover, 2026-11-30: the twin went dark)."""
    if isinstance(obj, numbers.Real) and not isinstance(obj, int):
        # float, and numpy's float32/float16 (not float subclasses; review)
        if math.isfinite(float(obj)):
            return obj
        if bad is not None:
            bad.append(path or "$")
        return None
    if isinstance(obj, dict):
        return {k: finite_for_json(v, f"{path}.{k}" if path else str(k), bad)
                for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [finite_for_json(v, f"{path}[{i}]", bad) for i, v in enumerate(obj)]
    return obj


_NONFINITE_LOGGED: set = set()


def finite_answer(route: str, body: dict) -> dict:
    """`body` with non-finite numbers as null; each path warned once per
    process (the twin polls /health), so the source is still seen. List
    indices are folded to `[]`: one warning per field, not per element."""
    bad: list = []
    out = finite_for_json(body, "", bad)
    for p in dict.fromkeys(re.sub(r"\[\d+\]", "[]", b) for b in bad):
        if (route, p) not in _NONFINITE_LOGGED:
            _NONFINITE_LOGGED.add((route, p))
            logger.warning(f"{route}: non-finite value at {p} answered as null (3.251)")
    return out


def watchdog_should_stop(last_command_at: float, now: float, timeout_s: float) -> bool:
    """Pure decision logic -- see module docstring for why this is
    tested separately from the async polling loop that calls it."""
    return (now - last_command_at) > timeout_s


# A map id that can sit inside an ETag as it is (no quote, comma or space).
_TAG_SAFE = re.compile(r"[A-Za-z0-9._:-]+")


def map_etag(m: dict, boot: str = "") -> Optional[str]:
    """`/world/map`'s ETag for a usable map (3.123): this server's `boot`
    token, its `map_id` and `map_version`, which change whenever its cells
    do -- the token because a restarted server (the simulator's one reset)
    numbers its versions from 0 again under the same `map_id`. None for a
    map that is unusable or does not name both."""
    mid, ver = m.get("map_id"), m.get("map_version")
    if m.get("usable") is not True or not isinstance(mid, str) \
            or not _TAG_SAFE.fullmatch(mid) \
            or not isinstance(ver, int) or isinstance(ver, bool):
        return None
    return f'"{boot}:{mid}:{ver}"'


# 3.141.F1: elements per `json.dumps` call when a map's big list is encoded.
MAP_ENCODE_SLICE = 4096


def _dumps(obj) -> str:
    """`json.dumps` exactly as Starlette's `JSONResponse.render` calls it."""
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":"))


def map_json(m) -> bytes:
    """`JSONResponse(m).body`, byte for byte, built in slices (3.141.F1).
    One C `json.dumps` of a house's map held the GIL for its whole encode --
    18.7 ms on the desktop for a 400 x 400 grid, ~3x that on the board -- and
    with the wheel loop waiting on the GIL it ran late (3.141.F0). Here a
    dict's keys are written in order and a list over `MAP_ENCODE_SLICE`
    elements is dumped a slice at a time, so the interpreter can hand the GIL
    to the loop between slices; each piece is `json.dumps` of the same value
    with the same options, so the bytes are the same. A dict with a key that
    is not a str (which `json.dumps` converts) goes in one call, as before.
    Only a top-level list is sliced: every world's `cells` is one flat list
    (`world/interface.py`); a nested or tuple shape would be the same bytes in
    one call. Not one atomic call any more, so the map must not change while
    it is encoded: every world hands back its own copy (`MockWorld` a fresh
    list, `RosWorld` a dict built once per version and never written again)."""
    if not isinstance(m, dict) or not all(isinstance(k, str) for k in m):
        return _dumps(m).encode("utf-8")
    parts = ["{"]
    for i, (k, v) in enumerate(m.items()):
        if i:
            parts.append(",")
        parts.append(_dumps(k))
        parts.append(":")
        if isinstance(v, list) and len(v) > MAP_ENCODE_SLICE:
            parts.append("[")
            for j in range(0, len(v), MAP_ENCODE_SLICE):
                if j:
                    parts.append(",")
                parts.append(_dumps(v[j:j + MAP_ENCODE_SLICE])[1:-1])
            parts.append("]")
        else:
            parts.append(_dumps(v))
    parts.append("}")
    return "".join(parts).encode("utf-8")


def _not_modified(header: str, tag: str) -> bool:
    """Whether an `If-None-Match` header names `tag` (weak tags as strong: a
    map is the same bytes or a new version), or is `*`, which any current
    map matches (RFC 9110 13.1.2)."""
    tags = {t.strip().removeprefix("W/") for t in header.split(",")}
    return tag in tags or "*" in tags


# ---------------------------------------------------------------------------
# 3.373.B: what only this server sees, filed in the brain's mission record.
# ---------------------------------------------------------------------------

def mission_record_name(mission_id) -> str:
    """A record's directory name from a mission id. The same rule as
    `control.stream_recorder.record_name` (a test pins the two): robot/ never
    imports control/."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", str(mission_id or "")).strip("._-") or "mission"
    return name[:64]


def record_switch(value, default: bool = True) -> bool:
    """`mission_record` (or MISSION_RECORD) as a switch: on, off, true,
    false, 1, 0 (YAML's bare on/off arrives as a boolean); the brain's
    `brain_config` accepts the same words."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if isinstance(value, bool):
        return value
    word = str(value).strip().lower()
    if word in ("on", "true", "1"):
        return True
    if word in ("off", "false", "0"):
        return False
    raise ValueError(f"mission_record must be on or off; got {value!r}")


class MissionFiles:
    """3.373.A's `robot.jsonl` (every refusal, any driver; a person's tilt
    clear) and
    `sensors/scan.jsonl` (the 360-degree scan at 2 Hz), written into the
    mission's record by one daemon thread. Only into a record the brain has
    opened (its directory exists) and not yet finished (its meta.json still
    `unfinished`): a start's `record: false`, a brain with recording off and
    a brain on another machine leave none, and a mission whose close never
    came stops being written once the brain finished its record. The mission
    is this server's open one (`mission_fn`: its `/autonomy/resume`'s
    `x-mission-id`), never a request's header. Refusals outside any record
    go to `_none/robot.jsonl`, capped. Below the free-disk floor nothing is
    written. Never on the request's path: the directory is looked up on the
    writer, and a full queue drops and counts. `close()` ends the thread."""

    SCAN_EVERY_S = 0.5
    # With no open mission and nothing queued this long, the thread ends;
    # the next mission opened or refusal starts another.
    IDLE_EXIT_S = 1.0
    QUEUE = 512
    DIR_CHECK_S = 1.0
    NONE_CAP_BYTES = 5 * 1024 * 1024
    # One record's robot.jsonl or scan.jsonl stops growing past this: a
    # brain killed mid-mission leaves its record `unfinished` and the
    # mission open (review). At 2 Hz a scan row is ~3 KB: about 9 hours.
    RECORD_CAP_BYTES = 100 * 1024 * 1024
    # An open mission with no record directory this long is said once: the
    # two servers may not share a disk or a MISSION_RECORD_DIR (review).
    MISSING_WARN_S = 10.0

    def __init__(self, root, robot, mission_fn=lambda: None, enabled: bool = True,
                 floor_mb: float = 0.0):
        self.root = Path(root).resolve()
        self.robot = robot
        self._missing_since: Optional[tuple] = None    # (name, since)
        self._missing_said: set = set()
        self._mission_fn = mission_fn
        self.enabled = enabled
        self.floor_bytes = int(max(0.0, float(floor_mb or 0)) * 1024 * 1024)
        self._q: "queue.Queue" = queue.Queue(maxsize=self.QUEUE)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._dir_cache = (None, None, 0.0)     # (name, dir or None, checked at)
        self._finished: set = set()             # records the brain has finished
        self.dropped = 0
        self.failed = 0
        self.scans = 0
        self.refusals = 0

    def _start(self) -> None:
        with self._lock:
            if self._thread is None and self.enabled and not self._stop.is_set():
                self._thread = threading.Thread(target=self._run, name="mission-files",
                                                daemon=True)
                self._thread.start()

    def mission_opened(self) -> None:
        self._start()

    def close(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)

    def _mission(self) -> Optional[str]:
        try:
            return self._mission_fn()
        except Exception:  # noqa: BLE001
            return None

    def _record_dir(self, mid: Optional[str]):
        if not mid:
            return None
        name = mission_record_name(mid)
        if name in self._finished:
            return None
        cached, d, at = self._dir_cache
        now = time.monotonic()
        if cached == name and now - at < self.DIR_CHECK_S:
            return d
        d = self.root / name
        if not d.is_dir():
            d = None
            self._say_missing(name, now)
        else:
            try:
                meta = json.loads((d / "meta.json").read_text())
            except (OSError, ValueError):
                meta = {}
            if meta.get("unfinished") is False:
                self._finished.add(name)
                d = None
        self._dir_cache = (name, d, now)
        return d

    def _say_missing(self, name: str, now: float) -> None:
        if self._missing_since is None or self._missing_since[0] != name:
            self._missing_since = (name, now)
        elif (now - self._missing_since[1] >= self.MISSING_WARN_S
              and name not in self._missing_said):
            self._missing_said.add(name)
            logger.info("mission files: mission %s is open with no record under %s (recording "
                        "off for it, or the brain writes elsewhere): no robot rows kept",
                        name, self.root)

    def _room(self) -> bool:
        if self.floor_bytes <= 0:
            return True
        try:
            return shutil.disk_usage(self.root if self.root.is_dir() else ".").free >= self.floor_bytes
        except OSError:
            return True

    def refusal(self, reason: str, detail: str, driver: str, halted: bool = True) -> None:
        """`halted` False: a twist the vet only slowed, still moving (3.373.I)."""
        self._put(reason=reason, driver=driver, detail=str(detail)[:2000], halted=bool(halted))

    def tilt_clear(self, driver: str, held_s: Optional[float]) -> None:
        """3.373.I: a person cleared the tilt guard, `held_s` after its trip.
        The brain's record counts it as an intervention."""
        self._put(kind="tilt_clear", driver=driver, held_s=held_s)

    def _put(self, **fields) -> None:
        if not self.enabled:
            return
        try:
            self._start()
            mid = self._mission()
            row = {"t_mono_s": round(time.monotonic(), 3), "wall": round(time.time(), 3),
                   "mission": mid, **fields}
            if fields.get("kind") == "tilt_clear" and self._q.full():
                # A person's clear is one row and is counted: the oldest
                # refusal makes room for it (review).
                try:
                    self._q.get_nowait()
                    self.dropped += 1
                except queue.Empty:
                    pass
            self._q.put_nowait((mid, row))
        except queue.Full:
            self.dropped += 1
        except Exception:  # noqa: BLE001 -- a record never costs a refusal its answer
            self.dropped += 1

    def _append(self, path: Path, row: dict) -> None:
        if (row.get("kind") != "tilt_clear" and path.is_file()
                and path.stat().st_size > self.RECORD_CAP_BYTES):
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as f:
            f.write(json.dumps(row, default=str) + "\n")

    def _write_row(self, mid, row: dict) -> None:
        if not self._room():
            return
        d = self._record_dir(mid)
        if d is not None:
            self._append(d / "robot.jsonl", row)
            return
        if not self.root.is_dir():
            return
        path = self.root / "_none" / "robot.jsonl"
        if path.is_file() and path.stat().st_size > self.NONE_CAP_BYTES:
            return
        self._append(path, row)

    def _scan_row(self) -> Optional[dict]:
        got = self.robot.get_scan()
        if not isinstance(got, dict):
            return None
        row = {"mono": round(time.monotonic(), 3), "wall": round(time.time(), 3),
               "usable": bool(got.get("usable"))}
        if row["usable"]:
            row.update({"a0": got.get("angle_min_deg"), "da": got.get("angle_increment_deg"),
                        "r": [None if v is None else round(float(v), 3)
                              for v in got.get("ranges_m") or []]})
        stamp = got.get("capture_unix")
        if isinstance(stamp, (int, float)):
            row["capture_unix"] = round(float(stamp), 3)
        return row

    def _idle_exit(self) -> bool:
        """End the thread once idle; False when work arrived meanwhile."""
        with self._lock:
            if self._q.empty() and not self._mission():
                self._thread = None
                return True
        return False

    def _run(self) -> None:
        next_scan = time.monotonic()
        idle_since = None
        while not self._stop.is_set():
            try:
                if self._q.empty() and not self._mission():
                    now = time.monotonic()
                    idle_since = idle_since if idle_since is not None else now
                    if now - idle_since >= self.IDLE_EXIT_S and self._idle_exit():
                        return
                else:
                    idle_since = None
                timeout = max(0.0, next_scan - time.monotonic())
                try:
                    item = self._q.get(timeout=min(timeout, 0.5))
                except queue.Empty:
                    item = None
                if item is not None:
                    self._write_row(*item)
                    self.refusals += "reason" in item[1]
                    continue
                if time.monotonic() < next_scan:
                    continue
                next_scan = time.monotonic() + self.SCAN_EVERY_S
                d = self._record_dir(self._mission())
                if d is not None and self._room():
                    row = self._scan_row()
                    if row is not None:
                        self._append(d / "sensors" / "scan.jsonl", row)
                        self.scans += 1
            except Exception as e:  # noqa: BLE001 -- counted; never ends the server
                self.failed += 1
                if self.failed == 1:
                    logger.warning("mission files: a row was not written: %s", e)
                self._stop.wait(self.SCAN_EVERY_S)

    def status(self) -> dict:
        return {"enabled": self.enabled, "root": str(self.root), "scans": self.scans,
                "refusals": self.refusals, "dropped": self.dropped, "failed": self.failed}


def goal_never_taken(e: Optional[Exception]) -> bool:
    """3.452.B: did a failed `set_goal()` certainly leave no goal at the bridge?
    The pose is read first, so an error of any other request sent none (the same
    error type is raised for both). The bridge answers 401, 404 and every 503 of
    its own before it takes a goal. Anything else is open: a timeout, a dropped
    connection, a proxy's page (the table in 3.452's file)."""
    try:
        request = e.request
    except (AttributeError, RuntimeError):      # none, or an error with no request
        return False
    if request.method != "POST" or not request.url.path.endswith("/goal"):
        return True
    if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):
        return True                             # nothing was sent
    if not isinstance(e, httpx.HTTPStatusError):
        return False
    if e.response.status_code in (401, 404):
        return True
    if e.response.status_code != 503:
        return False
    try:
        body = e.response.json()
    except ValueError:
        return False
    return isinstance(body, dict) and bool(body.get("error"))


def create_app(config_path: Optional[str] = None) -> FastAPI:
    """Builds a fresh app + robot + safety controller. Tests call this
    directly to get an isolated instance per test; the module-level
    `app` below is what `uvicorn robot.server:app` actually serves."""
    # Phase M5. First line out of the process, before anything can fail in
    # a way that makes you wonder which build you are looking at.
    configure_logging()                # PLAN 3.45: PICAR_LOG_LEVEL, unset = unchanged
    ident = log_identity("vision-picar robot server", config_path)
    # Y2 (3.269): read once and checked by config/schema.py, which owns every
    # default read here; an unknown key or an out-of-range safety number
    # refuses the start. `config` stays the dict the battery ladder reads.
    cfg = load_robot_config(config_path)
    config = dict(cfg.raw)
    watchdog_timeout = cfg.safety.watchdog_timeout_s
    trip_after_s = TRIP_FRACTION * float(cfg.brain_tick_timeout_s)
    min_distance = cfg.safety.min_distance_cm
    sensor_to_bumper = cfg.safety.sensor_to_bumper_cm
    # 3.431: one memory of the floor band's blind strip, shared by this
    # server's controllers (the ROS fallback's too); off by default.
    from robot.blind_strip import BlindStripMemory, resolved as _blind_strip_on
    blind_strip = BlindStripMemory() if _blind_strip_on(cfg.safety.blind_strip_memory) else False
    # Same resolution get_robot() uses internally -- reported in /health so
    # a client can tell "wrong deployment" (e.g. Robot view's "drive via
    # brain" pointed at a mode: sim server) apart from "not reachable at
    # all", which a bare connectivity check can't distinguish.
    mode = robot_mode(cfg)
    refuse_unusable_secret()            # 3.267 open work 8: no UTF-8 bytes; warns on a blank one
    refuse_open_hardware(mode)          # Y19 S2: before any backend is built
    # 3.335.B: the demonstration recorder's settings, checked before any
    # backend is built (a bad DEMO_RECORD refuses the start).
    demo_cfg = demo_recorder.settings(config)
    # 3.252.G: the chirps' settings, checked before any backend is built (a
    # ROBOT_CHIRPS it cannot read refuses the start; unset is off).
    chirp_cfg = audio_mod.chirp_settings()
    # 3.252.J: speech's, the same way (ROBOT_SPEECH unset is off).
    speech_cfg = audio_mod.speech_settings()

    robot = get_robot(cfg)
    # 3.252.D: the speakers, off unless ROBOT_AUDIO names a device. Never
    # stops the server from starting.
    audio = audio_mod.Audio.from_env(speech=speech_cfg)
    # 3.252.G: chirps on but no speakers: said so, and no loop runs.
    chirper = audio_mod.Chirper(
        chirp_cfg["enabled"] and audio.enabled, chirp_cfg["gap_s"],
        reason=(chirp_cfg["reason"] if not chirp_cfg["enabled"] else
                None if audio.enabled else f"no audio: {audio.off_reason}"))
    # 3.373.B: refusals and the 2 Hz scan into the brain's mission record,
    # the same directory the brain writes (brain.mission_record_dir, or
    # MISSION_RECORD_DIR); MISSION_RECORD=off or the brain block's off: none.
    _brain_block = config.get("brain") or {}
    mission_files = MissionFiles(
        os.environ.get("MISSION_RECORD_DIR") or _brain_block.get("mission_record_dir")
        or "recordings/missions", robot,
        # This server's open mission (its Start's `x-mission-id`), read when
        # a row is written: never a request's header, which the brain keeps
        # sending after its mission ended (review).
        mission_fn=lambda: (state["mission"]["trace"]
                            if state.get("mission") and state["mission"].get("open") else None),
        enabled=record_switch(os.environ.get("MISSION_RECORD")
                              or _brain_block.get("mission_record"), default=True),
        floor_mb=_brain_block.get("mission_record_floor_mb", 1024))
    # The WORLD model -- the map and the robot's pose on it (N1). Its own
    # abstraction, because a map is world state and RobotInterface holds
    # body state only (CLAUDE.md section 2). `none` by default, in which
    # case both routes below answer "unusable" and nothing changes.
    #
    # The robot is handed over opaquely: only world/factory.py looks
    # inside it, and only in its sim branch, where the map and the body
    # have to be two views of ONE GridWorld.
    world_model = get_world(cfg, robot=robot)
    # 3.335.B: off by default. It only WATCHES: /action, /wheels and /stop
    # note what they answered after they answer, and its own thread samples
    # the streams (robot/demo_recorder.py). Never in the safety path or the
    # wheel loop. Off, `demo_watch` leaves the routes as they are.
    demo = (demo_recorder.DemoRecorder(
        demo_cfg, house=getattr(getattr(robot, "world", None), "map_name", None) or "rover",
        meta={"mode": mode, "identity": ident}) if demo_cfg["record"] else None)
    demo_watch = demo.watch if demo is not None else (lambda kind: (lambda fn: fn))
    # Y7 (3.277): the body this server drives, described once at start
    # (robot/body.py): `GET /body` serves it, and its calibration holds the
    # lidar self box (3.218: the part of the car its own lidar sees, the
    # Rover's mast), resolved env > the unit's calibration file > nominal
    # (none); `ROBOT_LIDAR_SELF_BOX_CM=""` switches a file's box off.
    # SafetyController validates the box at start.
    body = description_of(robot)
    body_response = body.to_dict()
    self_box_cm = body.calibration.lidar_self_box_cm
    if self_box_cm is not None:
        self_box_cm = list(self_box_cm)
    elif body.calibration.sources.get("lidar_self_box_cm") == "env":
        # ROBOT_LIDAR_SELF_BOX_CM="" switched a box OFF: "" (not None) keeps
        # the controller from asking the body for one (as before Y7, review).
        self_box_cm = ""
    safety = SafetyController(robot, min_distance_cm=min_distance,
                              sensor_to_bumper_cm=sensor_to_bumper, self_box_cm=self_box_cm,
                              body=body,        # Y8: its geometry; the box checked at start
                              blind_strip_memory=blind_strip)
    safety.track_name = "server"
    # R4: under `drive: ros` every verb is velocities through the ROS
    # container (robot/ros_drive.py), which is then the one wheel writer.
    by_velocity = bool(getattr(robot, "drives_by_velocity", False))
    # 3.24 G3, the FALLBACK (decided by the user: only a person drives on it).
    # When the ROS stack is down, a person's verbs run on the robot UNDER the
    # ROS wrapper through drive: direct's guarded path -- the same
    # SafetyController, re-vetted every period -- and autonomy is refused.
    fallback_safety = (SafetyController(robot.inner, min_distance_cm=min_distance,
                                        sensor_to_bumper_cm=sensor_to_bumper,
                                        self_box_cm=self_box_cm, body=body,
                                        blind_strip_memory=blind_strip)
                       if by_velocity else None)
    # 3.243: the stairs a person marked on the saved map -- a hard stop in
    # both controllers, judged on the world's pose carried forward by the
    # wheels, and kept on this server's own disk per saved map
    # (robot/stairs_guard.py). The refresh thread below feeds it the pose.
    # The aged pose where the world has one (RosWorld): placed when it was taken.
    # A world with no pose at all (a test's stand-in) places nothing.
    stairs_guard = StairsGuard(getattr(world_model, "get_pose_aged", None)
                               or getattr(world_model, "get_pose", None)
                               or (lambda: {"usable": False}),
                               getattr(robot, "get_wheel_state", None),
                               footprint=safety.body.footprint)
    safety.stairs = stairs_guard
    if fallback_safety is not None:
        fallback_safety.track_name = "fallback"
        fallback_safety.stairs = stairs_guard
    # 3.247: the chassis' attitude from the board's IMU -- a dip over an edge
    # stops every motion, the wheel loop below backs the robot away, and it
    # holds until a person clears it (robot/tilt_guard.py). Both controllers
    # share the one guard. A body with no IMU: the guard reads `no_imu`.
    # 3.331.G: record mode below a 2 cm hard limit, for the attended edge
    # runs: only `test_day board --tilt-record`'s one-shot start key, in
    # mode hardware with the OAK-D drop guard armed and the IMU's axes
    # measured; a restart ends it.
    tilt_record, tilt_record_refused = tilt_record_at_start(mode)
    # The orchestrator's review: record mode only while the drop guard is
    # armed and fresh, re-read on every update (a stale OAK-D suspends it).
    tilt_guard = (TiltGuard(robot, record=True, record_gate=lambda: tilt_drop_armed(robot))
                  if tilt_record else TiltGuard(robot))
    if tilt_record:
        logger.warning("tilt guard RECORDING (3.331.G, attended runs only): a dip under "
                       f"{100 * tilt_guard.hard_drop_m:.1f} cm is a would-be trip, logged and "
                       "not acted on; at or over it the guard trips as always")
    elif tilt_record_refused:
        tilt_guard.record_refused = tilt_record_refused
        logger.error(f"tilt guard NOT recording: {tilt_record_refused}; it trips as always")
    safety.tilt = tilt_guard
    if fallback_safety is not None:
        fallback_safety.tilt = tilt_guard
    # 3.250: the brain's speed cap (3.244, stairs), PUT /world/speed_limit.
    # Applied inside `safety` only -- the one speed path -- to autonomy's
    # moves; a person's are never slowed by it (the section's decision).
    # The fallback controller (drive: ros with ROS down) takes a verb's cap
    # as `cap_m_s`, for a local brain; it has no standing wheel commands.
    speed_limit = SpeedLimit()
    person_verbs = {"n": 0}
    person_verbs_lock = threading.Lock()

    def wheel_speed_cap():
        """3.250: the cap on the wheel command being vetted now, or None.
        Under `drive: ros` every wheel post is ROS's, a person's verb's
        twists included: uncapped while a person's verb is in flight. Under
        `drive: direct` the standing command's driver decides. The tilt
        guard's own back-off is never slowed."""
        cap = speed_limit.cap()
        if cap is None or tilt_guard.state == TILT_BACKING:
            return None
        if by_velocity:
            return None if person_verbs["n"] else cap
        holder = state["driver"] or DRIVER_UNKNOWN
        return cap if driver_priority(holder) < DRIVER_MANUAL else None

    safety.speed_cap = wheel_speed_cap
    state = {
        # True while a direct-mode verb is being carried out (3.22).
        "verb_active": False,
        "unnumbered_logged": False,     # 3.454: `overtaken()`'s one line
        # 3.76 A1: verbs being carried out on any path. While one runs, the
        # robot is held by whoever last won arbitration, however long the verb.
        "verbs_running": 0,
        # 3.147: the autonomous verbs being carried out, each as
        # [driver, caller-gone Event, recorded, verb_seq]; the watchdog loop ends one
        # whose caller hung up.
        "verb_callers": [],
        # 3.147: counts arbitrated verbs; an entry above ends only its own.
        "verb_seq": 0,
        "last_command_at": time.monotonic(),
        # 3.455: the robot's `stop_count` just before the watchdog's latest stop.
        "watchdog_stop_from": -1,
        "wheel_posts": 0,
        # 3.24 G3: when the actuator plugin last posted /wheels -- ROS's pulse.
        "last_ros_post_at": None,
        # 3.254: the `last_ros_post_at` a silent-ROS stop was made for.
        "ros_silent_stop_for": None,
        "refusal_counts": {},
        # Phase M4. Who last drove, when, and what was last refused. The
        # server has never had a notion of a driver at all: the D-pad and a
        # remote mission both posted to /action and the later one simply
        # won. That is last-writer-wins between two loops that each read
        # the other's moves as the world changing under them.
        # None until someone actually drives -- "nobody has touched this
        # robot yet" is a real state and should not read as an anonymous
        # driver who has since gone quiet.
        "driver": None,
        "driver_at": 0.0,
        # 3.72: when the brain or nav2 last drove (not lapsing like
        # `driver_at`), so a house swap can refuse a mission between moves.
        "autonomous_at": None,
        "last_refusal": None,
        # 3.164: the last refusal that was not the watchdog, or a person's
        # Stop. The watchdog's record replaces `last_refusal` about a second
        # after whatever really stopped the robot; it never replaces this.
        "last_stop_reason": None,
        # 3.164: the mission the brain opened at its Start (see
        # `mission_live`), the watchdog's last firing (once per silence) and
        # the last time it caught the brain hung. Guarded by `goal_gen_lock`.
        "mission": None,
        "mission_starts": 0,    # 3.171: each Start's `mission_id`
        "last_fired": None,
        "watchdog_trip": None,
        # 3.18 part 2: the wheel loop's own timing, while the wheels turn.
        # A vet covers the travel until the NEXT vet, so a late period is a
        # period the robot moved unvetted -- this is how a live run says
        # whether that happened, rather than leaving it to be inferred.
        "wheel_loop": {"moving_ticks": 0, "late_ticks": 0, "max_dt_s": 0.0},
        # Phase M5. When the watchdog's own loop last ran, which is a
        # different fact from `last_command_at` -- that measures the
        # CLIENT's silence, this measures whether the guard measuring it is
        # still alive. Nothing noticed before if the asyncio task died: the
        # server kept answering every request, /health kept reporting a
        # growing silence, and the thing that was supposed to act on that
        # silence was gone. Seeded at start-up so a server that has not yet
        # polled once does not read as stalled.
        "watchdog_polled_at": time.monotonic(),
    }

    def authority_holder(now: float):
        """Who currently holds the robot, or None if authority has lapsed.

        **Authority lapses on silence, on the same clock the watchdog
        already keeps.** A driver holds the robot only while it is
        actively driving it; `watchdog_timeout_s` after its last command
        the motors are stopped and the claim is released, so the next
        driver -- whoever it is -- starts clean. That reuses a deadman
        this server already has rather than inventing a second lifetime,
        and it means no explicit release call exists to be forgotten.
        """
        if state["verbs_running"]:
            # 3.76 A1: a verb in progress is its driver still driving. A 90
            # degree turn is 1.3 s on the car; stamped only at its start, the
            # claim lapsed mid-turn and the brain queued behind a person.
            return state["driver"]
        if now - state["driver_at"] > watchdog_timeout:
            return None
        return state["driver"]

    # 3.245: the current run of the safety refusing nav2's twists, which
    # `GET /world/goal` reports so explore gives a refused goal up in seconds.
    ros_veto = VetoRun()
    # 3.230.C: wheels driven and held (traction-stuck): the applied setpoint
    # against the measured travel, fed by the wheel loop, reported on
    # `GET /world/goal` beside `vetoed`. Read-only: it vetoes nothing.
    wheel_hold = HoldRun()

    route_seen = {"at": -math.inf, "ok": None, "zeroed": None}

    def route_delivering() -> Optional[bool]:
        """3.230.C (A's H2): whether the board's command route is delivering
        -- False while a setpoint over the web route is undelivered past its
        staleness, or when a stale-feedback zero landed since the last look
        (`stale_zeroed` rose); None when the body cannot say (no
        `feedback_status`, or no web route: the serial board, the simulator),
        read as delivered. Read at most every ROUTE_LOOK_S (review: the
        whole `feedback_status()` takes the board's lock), so a stretch's
        verdict lags it by at most that."""
        now_ = time.monotonic()
        if now_ - route_seen["at"] < ROUTE_LOOK_S:
            return route_seen["ok"]
        route_seen["at"] = now_
        ok = None
        fs = getattr(robot, "feedback_status", None)
        try:
            st = (fs() or {}) if fs is not None else {}
        except Exception:  # noqa: BLE001 -- unknown is not a fault
            st = {}
        zeroed = st.get("stale_zeroed")
        cmd = st.get("command")
        if isinstance(cmd, dict):
            age, stale = cmd.get("undelivered_age_s"), cmd.get("stale_after_s")
            try:
                ok = not (age is not None and stale is not None and float(age) > float(stale))
            except (TypeError, ValueError):
                ok = None
        if (isinstance(zeroed, int) and isinstance(route_seen["zeroed"], int)
                and zeroed > route_seen["zeroed"]):
            ok = False
        route_seen["zeroed"] = zeroed if isinstance(zeroed, int) else None
        route_seen["ok"] = ok
        return ok

    def hold_clearance(v: float):
        return safety.forward_clearance() if v > 0 else safety.reverse_clearance()

    def refuse(reason: str, detail: str, driver: str, halted: bool = True,
               stopped_it: bool = True):
        """Record a refusal and answer with it.

        Every refusal carries a machine-readable `reason` as well as
        prose, because a teleop UI showing the stick forward and the robot
        still is unusable (Microduck's `robotd-design` section 3.2). The
        prose is for a person; the reason is what the twin colours and
        what a client can branch on -- `RemoteRobot` has to tell a safety
        veto (retry later) from a preemption (stop, you are not driving)
        and cannot do that by reading a sentence.

        `stopped_it=False` (3.455): something else stopped the robot, and
        `last_stop_reason` is that stop's to write, not this answer's.
        """
        state["last_refusal"] = {
            "reason": reason,
            "detail": detail,
            "driver": driver,
            "at": time.monotonic(),
        }
        if stopped_it:
            state["last_stop_reason"] = state["last_refusal"]    # 3.164
        # R6's criterion 6: how often each collar acted, not only the last time.
        state["refusal_counts"][reason] = state["refusal_counts"].get(reason, 0) + 1
        if driver == DRIVER_ROS and reason == "safety_distance":
            # 3.245: only a twist the vet stopped outright; one it only slowed
            # or scaled (a pivot near a wall) is still moving (review). 3.260:
            # or one whose translation a confirmed drop edge zeroed, its turn
            # let through -- nav2 pressing a lip while it turns goes nowhere;
            # 3.260.D: or a wall did (`counts_as_halt`).
            ros_veto.refused(state["last_refusal"]["at"], detail, halted)
        logger.warning(f"refused ({reason}) for {driver}: {detail}")
        mission_files.refusal(reason, detail, driver, halted)      # 3.373.B, I
        return {"executed": False, "reason": reason, "detail": detail}

    def overtaken(driver: str) -> bool:
        """3.454: did the server have a person's STOP, one that has run, after
        this command? The request's own number against the STOP's, so it holds
        for a command that waited anywhere: the thread pool, a bridge read,
        `motion_lock`. Never the brain's (its latch, 3.84) or `ros`'s (nav2's
        hold). Asked after the stop baseline is read, it leaves no gap: a STOP
        writes `halted` before its `robot.stop()`."""
        if driver == DRIVER_ROS or is_autonomy(driver):
            return False
        number = REQUEST_NO.get()
        if number is None:
            if not state["unnumbered_logged"]:
                state["unnumbered_logged"] = True
                logger.warning(f"a command of {driver} has no arrival number: a STOP cannot "
                               "overtake it (3.454; logged once)")
            return False
        return number < goal_stop["halted"]

    def overtaken_refusal(driver: str, what: str) -> Optional[dict]:
        """The refusal of a command that a person's STOP overtook, else None."""
        if not overtaken(driver):
            return None
        return refuse(STOPPED, f"a stop was pressed after this {what} was sent; "
                      "it was not carried out", driver)

    def person_moved() -> None:
        """3.456, under goal_gen_lock: a person's move, in its own request,
        leaves its number, so that a goal still on its way to the bridge, which
        no read shows, does not outlive it. Written before the move's own read:
        a goal that lands is ended by the number or found by the read. No stop
        is counted, so a goal sent after the move is kept."""
        goal_stop["moved"] = max(goal_stop["moved"], REQUEST_NO.get() or 0)

    def move_overtook_goal() -> bool:
        """3.456, under goal_gen_lock, in a goal's own request: has a person
        moved since the server had it? Never of a request with no number."""
        number = REQUEST_NO.get()
        return number is not None and number < goal_stop["moved"]

    def mission_live() -> bool:
        """3.164, under goal_gen_lock: is the brain mid-mission? Opened by
        its Start (`/autonomy/resume`), and live once it has moved since its
        last `/stop`: a Start then refused never moves, and the brain's own
        stop is on every blind step as well as at a mission's end."""
        m = state["mission"]
        return bool(m and m["open"] and m["moved_at"] is not None
                    and (m["stopped_at"] is None or m["moved_at"] > m["stopped_at"]))

    def mission_moved(driver: str, now: float) -> None:
        """3.164, under goal_gen_lock: `driver`'s command was accepted."""
        m = state["mission"]
        if m and m["open"] and m["by"] == driver:
            m["moved_at"] = now
            m["heard_at"] = max(m["heard_at"], now)
            # 3.448.B: a search has begun since the last person's Stop. A Stop, a
            # void, a relatch and a close all shut the mission, so a start that was
            # undone never comes here; a schedule's opens only with nothing owed.
            stop_owed.clear()

    def mission_heard(driver: str, now: float) -> None:
        """3.164, under goal_gen_lock: `driver` is alive (a verb's end, a
        beat), which is not a move: it never makes a mission live."""
        m = state["mission"]
        if m and m["open"] and m["by"] == driver:
            m["heard_at"] = max(m["heard_at"], now)

    def note_watchdog_fired(now: float) -> None:
        """3.164: what was live when the watchdog fired. Once per silence."""
        with goal_gen_lock:
            fired = state["last_fired"]
            if fired and fired["at"] >= state["last_command_at"]:
                return
            during = "goal" if lease["owner"] is not None else "mission" if mission_live() else None
            state["last_fired"] = {"during": during, "driver": state["driver"], "at": now}

    def note_hang(now: float) -> None:
        """3.164: a mission whose brain has said nothing for `trip_after_s`
        is a hung brain. B3.1 fires in every cloud wait, so firing alone says
        nothing; this is a silence no healthy tick can make. Counted from the
        brain's own last word (a move, a verb's end, a navigator's beat),
        because under `drive: ros` the actuator's posts keep
        `last_command_at` fresh and B3.1 never fires. Reports only."""
        with goal_gen_lock:
            if state["watchdog_trip"] is not None or not mission_live():
                return
            quiet = now - state["mission"]["heard_at"]
            if quiet < trip_after_s:
                return
            by = state["mission"]["by"]
            state["watchdog_trip"] = {"how": "silence", "driver": by,
                                      "quiet_s": round(quiet, 3), "at": now}
        logger.warning(f"watchdog trip: {by} silent for {quiet:.1f}s mid-mission")

    def end_verbs_of_gone_callers(now: float) -> None:
        """3.147: an autonomous verb whose caller hung up (3.135.B F6: a brain
        killed mid-verb, or a client that gave up on its own call) is ended by
        a stop -- the stop `/stop` and the watchdog make, which ends the verb
        through its stop baseline (3.84). Only while that driver still holds
        the robot: a person's verb already arbitrated is never cut by it.

        **Every wake while the verb is registered**, not once (review): a
        verb still waiting for `motion_lock` reads its baseline after a first
        stop and would then drive its whole length. Recorded once per verb.
        `robot.stop()` runs outside `verbs_lock`, as `/stop`'s does."""
        with verbs_lock:
            ended, first = None, False
            for caller in state["verb_callers"]:
                driver, gone, recorded, seq = caller
                # Still the newest verb arbitrated (review): not a person's
                # verb, nor this driver's next one, waiting on the lock.
                if gone.is_set() and state["verb_seq"] == seq:
                    ended, first = driver, first or not recorded
                    caller[2] = True
        if ended is None:
            return
        robot.stop()
        if not first:
            return
        with goal_gen_lock:
            state["last_stop_reason"] = {
                "reason": DRIVER_GONE,
                "detail": (f"{ended}'s connection closed mid-verb (the brain died, or its "
                           "call gave up) -- the verb was ended"),
                "driver": ended, "at": now}
        logger.warning(f"{ended} hung up mid-verb: the verb was ended")

    async def watchdog_loop():
        while True:
            await asyncio.sleep(WATCHDOG_POLL_INTERVAL_S)
            now = time.monotonic()
            # 3.145: a wake far past its period means this event loop was
            # held up, and with it every beat waiting to be answered: judged
            # now, a living brain's queued beats would read as its silence.
            # The next wake, a period on, judges it with them heard -- only
            # one wake is ever skipped, so a loop that stays late still judges.
            held = (now - state["watchdog_polled_at"] > 3 * WATCHDOG_POLL_INTERVAL_S
                    and not state.get("lease_wake_skipped"))
            state["lease_wake_skipped"] = held
            state["watchdog_polled_at"] = now
            # 3.145: before the verb skip below -- a lapse is about the brain
            # that owns a nav2 goal, not about any verb.
            ended = None if held else lease_lapsed(now)
            if ended is not None:
                owner, gen, quiet_s, lapsed = ended
                # The hold (set under the lock) zeroes nav2's next wheel post;
                # the cancel runs on the goal-ending loop's own thread, never
                # here on the event loop.
                _start_goal_end(gen)
                if lapsed:
                    state["last_refusal"] = {"reason": AUTONOMY_LAPSED,
                                             "detail": lapse_detail(owner, quiet_s),
                                             "driver": owner, "at": now}
                    state["last_stop_reason"] = state["last_refusal"]    # 3.164
                    state["refusal_counts"][AUTONOMY_LAPSED] = (
                        state["refusal_counts"].get(AUTONOMY_LAPSED, 0) + 1)
                    logger.warning(f"goal lease lapsed: {lapse_detail(owner, quiet_s)}")
                else:
                    logger.info(f"goal lease of {owner} silent for {quiet_s:.1f}s, its mission "
                                f"replaced: its goal, if still driving, is ended")
            if not held:
                note_hang(now)      # 3.164
            end_verbs_of_gone_callers(now)      # 3.147: before the verb skip
            # A verb in progress is a busy brain, not a silent one: it is
            # bounded, re-vetted every period, and /stop still ends it (3.22).
            if state["verb_active"]:
                continue
            if watchdog_should_stop(state["last_command_at"], now, watchdog_timeout):
                state["watchdog_stop_from"] = getattr(robot, "stop_count", 0)    # 3.455
                robot.stop()
                # Phase M4: the watchdog is a stop, not a refusal of any
                # particular command -- but it is the reason the motors are
                # off, and "why is the robot not moving" is the question
                # /health has to be able to answer. Recorded once per
                # silence rather than ten times a second.
                last = state["last_refusal"]
                if not (last and last["reason"] == "watchdog"
                        and last["at"] >= state["last_command_at"]):
                    state["last_refusal"] = {
                        "reason": "watchdog",
                        "detail": (f"no command for over {watchdog_timeout}s -- "
                                   "motors stopped"),
                        "driver": state["driver"],
                        "at": now,
                    }
                note_watchdog_fired(now)    # 3.164

    def ros_up(now: float) -> bool:
        """Is the ROS stack alive? Its actuator plugin posts /wheels at
        20 Hz; ROS_SILENCE_S without one is a dead container (3.24 G3).

        **And the bridge must be answering** (handoff 2026-10-02 1d): a
        failed send to it marks ROS down until it answers again, because a
        dead bridge behind a live plugin otherwise refused every verb -- a
        person's included -- with no fallback at all."""
        last = state["last_ros_post_at"]
        if last is None or now - last >= ROS_SILENCE_S:
            return False
        bridge_up = getattr(robot, "bridge_up", None)
        return bridge_up() if bridge_up is not None else True

    def ros_silent_s(now: float) -> Optional[float]:
        """3.385.E G3: seconds ROS's actuator has been silent, once that is
        past ROS_SILENCE_S under `drive: ros` -- the container is dead, as
        ros_up() counts it -- else None. The pulse alone: the bridge's half
        of ros_up() is left out, because one failed send marks it and a lone
        failed goal call is a blip to ride out (3.76). Never before the
        first post: a ROS still starting is a wait, not an outage."""
        last = state["last_ros_post_at"]
        if not by_velocity or last is None or now - last < ROS_SILENCE_S:
            return None
        return round(now - last, 2)

    def outage_silence(e: Exception) -> Optional[float]:
        """3.385.E G3 review: ros_silent_s() beside a failed bridge call only
        when the call failed as an outage (`refusal_reason()` is
        `ros_unavailable`) and waiting could mend it, so a goal read and a
        refused goal carry it by one rule. A bridge answering a hold (a ROS
        booting again: nav2 starting, SLAM not ready) or `nav2_stuck`, or a
        setup fault, carries none: the stale pulse of a ROS that is coming
        back never reads as one that is down."""
        if refusal_reason(e) != "ros_unavailable" or not bridge_fault(e)["retryable"]:
            return None
        return ros_silent_s(time.monotonic())

    def ros_silent_stop(now: float) -> bool:
        """3.254: under `drive: ros`, the wheels turning on a command ROS's
        actuator left standing, and that actuator silent for `ROS_SILENCE_S`
        -- the point ROS counts as down -- stop now, not at the watchdog
        (B3.1, which stays the stop for every silence). The watchdog's own
        `robot.stop()`, earlier, ONCE per silence (keyed by the last post's
        stamp), so a person's fallback verb later in the outage is never cut
        by it. A verb running (a fallback verb also holds `motion_lock`, so
        the wheel loop skips its ticks) and the tilt guard's back-off are not
        ROS's command; the caller leaves those out. True if it stopped."""
        if not by_velocity or state["verb_active"]:
            return False
        last = state["last_ros_post_at"]
        if last is None or now - last < ROS_SILENCE_S or state["ros_silent_stop_for"] == last:
            return False
        state["ros_silent_stop_for"] = last
        robot.stop()
        refuse("ros_unavailable",
               f"the ROS actuator has been silent for over {ROS_SILENCE_S} s -- "
               "the command it left standing was stopped", DRIVER_ROS)
        return True

    def wheel_writer(now: float, back) -> Optional[str]:
        """3.230.C12: `wheel_writer_of()` on this server's state."""
        return wheel_writer_of(state, by_velocity, now, back)

    def arbitrate(driver: str, now: float):
        """Refusal dict if `driver` may not drive right now, else None.

        Phase M4's order, shared by `/action` and `/wheels`: a strictly
        lower-ranked driver is refused while a higher one is driving. **R2b
        adds one rule:** at the AUTONOMOUS rank the holder is exclusive until
        it lapses -- the brain and the ROS stack are equal rank, and letting
        equal ranks through (right for two taps of one person's D-pad) would
        let two autonomous writers interleave commands on one robot. One
        writer at a time is the industry convention `twist_mux` encodes.

        **3.23 adds a second:** a nav2 goal in progress is the ROS stack
        driving, so every OTHER autonomous driver is refused while one is
        pending or active. The goal is not a claim on the watchdog's clock --
        nav2 may pause for seconds while it plans -- so it is asked of the
        world itself, the same state the twin draws.
        """
        if driver != DRIVER_ROS and driver_priority(driver) == DRIVER_AUTONOMOUS:
            goal = goal_in_progress()
            if goal:
                return refuse(
                    "preempted",
                    f"a nav2 goal is {goal.get('state')} -- one autonomous driver "
                    f"at a time, so {driver} was refused until it ends or is cancelled",
                    driver,
                )
        holder = authority_holder(now)
        if not holder or holder == driver:
            return None
        mine, theirs = driver_priority(driver), driver_priority(holder)
        if mine < theirs:
            return refuse(
                "preempted",
                f"{holder} is driving -- {driver} is lower priority and was refused",
                driver,
            )
        if mine == theirs == DRIVER_AUTONOMOUS:
            return refuse(
                "preempted",
                f"{holder} is driving -- one autonomous driver at a time, "
                f"so {driver} was refused until it lapses",
                driver,
            )
        return None

    def goal_in_progress():
        """The world's nav2 goal while it is pending or active, else None.

        Only a world that can plan has goals (world/ros_world.py). If its
        bridge cannot be read, answer None: with the bridge down no goal can
        be sent or followed through it, and refusing every autonomous
        command on a read error would turn an outage into a lockout.
        """
        return read_goal()[1]

    def read_goal():
        """`goal_in_progress()` with whether the bridge answered:
        (readable, goal or None). 3.335.C: a person's `/wheels` stream asks
        again after a read that failed, never after one that said "none"."""
        if not hasattr(world_model, "get_goal"):
            return True, None
        try:
            goal = (world_model.get_goal() or {}).get("goal")
        except Exception:  # noqa: BLE001 -- an unreadable bridge, see goal_in_progress
            return False, None
        if goal and goal.get("state") in ("pending", "active"):
            return True, goal
        return True, None

    # Serialises everything that moves the robot: /action and /wheels run on
    # the threadpool, the wheel loop on the event loop, and MockRobot is not
    # thread-safe. Held for microseconds -- nothing inside it waits.
    motion_lock = threading.Lock()
    # A stop ending a nav2 goal (see _end_goal_after_stop): the generation,
    # and whether nav2's wheel commands are held at zero meanwhile.
    # `stops` counts the stops that end a goal -- every stop but the brain's
    # (3.82): a goal one overtook while it waited is never sent; `gen` also
    # moves on an accepted goal. `autonomy_stopped` is a person's Stop's
    # latch (3.84): who pressed it and when, until a mission starts.
    # `ending` is the generation of the stop loop still ending a goal, None
    # once it settled (3.84: a verb's hold lift lasts only as long as the verb).
    # `lifted` counts the verbs running with the hold lifted, per stop count:
    # a verb that lifted it before the newest stop does not hold its re-hold.
    # `over` is the newest generation whose loop saw nav2 report the goal
    # neither pending nor active (3.324: what a shutdown waits for).
    # `halted` is the arrival number of the newest person's Stop that ran
    # (3.454): it only rises, and a mission's start leaves it.
    goal_stop = {"gen": 0, "hold": False, "stops": 0, "autonomy_stopped": None, "halted": 0,
                 # The number of the newest goal request that the bridge took,
                 # or has now. Written under goal_stop_lock too.
                 "goal_no": 0,
                 # 3.456: the number of a person's newest move. It only rises.
                 "moved": 0,
                 "ending": None, "lifted": {"stops": 0, "count": 0}, "resumed_from": None,
                 "over": None, "counted": None,
                 # Why nav2 is held (one word) and since when, for /health.
                 "why": None, "held_at": None,
                 # 3.452.B: `known` is the bridge's id of the last goal this
                 # server took, until something ends that goal. `unclear`: an
                 # autonomous goal's post got no clear answer since, so a goal
                 # may still land.
                 "known": None, "unclear": False}
    stop_marks = StopMarks()            # 3.399.R: guarded by `goal_gen_lock`, as the latch is
    # 3.448.B: a person's Stop no person's search has followed yet, kept over a
    # restart. Read for a schedule's start alone. Same lock; never disk I/O under it.
    stop_owed = StopOwed(stop_owed_file())
    # 3.145: a goal the brain sent lives only while the brain does. `beats`
    # is each autonomous navigator's last `POST /autonomy/heartbeat`, keyed
    # by (driver, its `x-lease-id`): one per process, so a restarted brain
    # beating as `brain` never keeps a dead one's lease. `owner`/`id` name the
    # navigator whose goal holds a lease, armed at the goal generation it was
    # accepted under (`gen`) and only for one that beats (a brain older than
    # 3.145 never does, and keeps the behaviour from before). Silent for
    # `watchdog_timeout_s`, the watchdog loop ends the goal and latches
    # autonomy out; `released` (its mission ended) ends the goal, unlatched.
    # Guarded by `goal_gen_lock`.
    # 3.452: `retired` keeps the last released ids: their mission is over, so
    # a goal that names one is refused or ended, and a late beat of one is
    # not heard. `beats` is never pruned: an id that has beaten and is silent
    # must not read as one that never beat.
    lease = {"owner": None, "id": "", "gen": None, "since": 0.0,
             "beats": {}, "lapses": 0, "last_lapse": None,
             "retired": deque(maxlen=LEASES_RETIRED_KEPT),
             # The ids this server took a goal of, and whose last post had a
             # clear answer: only of those may a release say that no cancel is
             # needed (a restarted server knows none).
             "taken": set(),
             # The id whose goal post is out at the bridge, and the goal
             # generation its release set a hold under meanwhile (M146).
             "posting": None, "post_hold": None}
    # Serialises the bridge calls that start or end a goal: held ACROSS them.
    goal_stop_lock = threading.Lock()
    # Guards `goal_stop` itself and is never held across a bridge call, so
    # /stop takes only this one and never waits on the bridge (3.76 A8).
    goal_gen_lock = threading.Lock()
    verbs_lock = threading.Lock()       # guards state["verbs_running"] (3.76 A1)
    # 3.68: nav2 cannot hear a refusal, so when its forward moves keep being
    # refused (robot/wedge_watch.py), this server -- which owns the refusal
    # -- marks a keepout spot ahead of the robot and its planner routes
    # around it. Fed under motion_lock; the mark itself goes out on its own
    # thread so the plugin's 20 Hz post never waits on the bridge.
    wedge = WedgeWatch()
    # 3.316/3.325: the spot's centre and radius are the body's -- its centre
    # `spot_ahead_m` ahead (the Rover's 0.30 m), its radius `spot_r_m` there
    # (0.15 m for every body), so every body gets a spot.
    spot_ahead_at = spot_ahead_m(body.footprint)
    spot_book = SpotBook(r_m=spot_r_m(body.footprint, spot_ahead_at))
    # 3.239: the brain's floor hazards ride every keepout post beside the
    # wedge spots (PUT /world/hazards); under spot_lock, as the book is.
    hazard_book = HazardSpots()
    spot_lock = threading.Lock()

    def mark_wedge():
        if not hasattr(world_model, "set_keepout") or goal_in_progress() is None:
            return
        try:
            pose = world_model.get_pose()
            if not pose.get("usable") or pose.get("heading_deg") is None:
                return
            x, y = spot_ahead(pose["x_m"], pose["y_m"], pose["heading_deg"], spot_ahead_at)
            # The session this pose (so this spot) is on, as the pose itself
            # names it -- never re-read from the world, which another request
            # may have re-anchored since. The book is tagged with it and
            # set_keepout refuses if the bridge has moved on.
            map_id = pose.get("map_id") or getattr(world_model, "map_id", None)
            # Held across the send: the bridge replaces its whole set on each
            # post, so two marks sent out of order would drop the newer spot.
            with spot_lock:
                # K5.3: read again under the lock -- a mission that ended
                # while this pose was read has cleared its marks, and this
                # one, made under its finished goal, must not outlive them.
                if goal_in_progress() is None:
                    return
                spots = spot_book.add(time.monotonic(), x, y, session=map_id)
                if spots is None:
                    return          # 3.83: this spot is already marked
                # 3.239: the bridge replaces its whole set, so the brain's
                # live hazards on this session go with every mark.
                hazards = hazard_book.live(time.monotonic(), map_id,
                                           at=(pose["x_m"], pose["y_m"]))
                try:
                    reply = world_model.set_keepout(spots + hazards, map_id=map_id)
                except Exception:
                    spot_book.drop_last()
                    raise
                if reply.get("accepted"):
                    spot_book.accepted()
                else:
                    spot_book.drop_last()
        except Exception as e:  # noqa: BLE001 -- a lost mark costs a replan, not safety
            logger.warning(f"keepout: not marked ({e})")
            return
        if not reply.get("accepted"):
            logger.warning(f"keepout: not marked ({reply.get('reason')}"
                           f"{': ' + reply['detail'] if reply.get('detail') else ''})")
            return
        logger.warning(
            f"keepout: marked ({x:.2f}, {y:.2f}) r {spot_book.r_m:g} m after {HOLD_S:g} s of "
            f"refused forward moves; robot at ({pose['x_m']:.2f}, {pose['y_m']:.2f}) "
            f"heading {pose['heading_deg']:.0f}; {len(spots)} live")

    # 3.84: answers that name a fault of the robot itself, never renamed
    # `person_stop` (the mission ends `failed`, naming it).
    FAULTS = ("no_feedback", "ros_unavailable")
    # The refusals the autonomy latch answers with: a person's Stop (3.84)
    # and a lapsed goal lease (3.145).
    LATCH_REASONS = (PERSON_STOP, AUTONOMY_LAPSED)

    def is_autonomy(driver: str) -> bool:
        """The brain (or `teleop`): an autonomous driver other than ROS's
        actuator, whose wheel commands the Stop's hold governs instead."""
        return driver != DRIVER_ROS and driver_priority(driver) == DRIVER_AUTONOMOUS

    def autonomy_latch():
        with goal_gen_lock:
            return goal_stop["autonomy_stopped"]

    def _latch_view(latch):
        """3.163.B: the latch as `/health` shows it."""
        if latch is None:
            return None
        return {"by": latch["by"], "lapsed": bool(latch.get("lapsed"))}

    def lapse_detail(owner: str, quiet_s=None) -> str:
        """3.145: one wording for a lapse, on /health and in every refusal."""
        quiet = f"{quiet_s:.2f}s" if quiet_s is not None else f"over {watchdog_timeout}s"
        return (f"{owner} sent no heartbeat for {quiet} with a nav2 goal of its own -- "
                f"the goal was ended and autonomy stays stopped until a new mission starts")

    def person_stop_refusal(driver: str, latch, record: bool = True):
        """3.84: a person's Stop is the last word over autonomy. While its
        latch is set, every command from the brain is refused by name, so the
        mission ends `cancelled` by the Stop rather than driving on; a
        person's commands never are. `latch` is read by the caller, under
        `goal_gen_lock` or not, as its own order needs."""
        if latch is None or not is_autonomy(driver):
            return None
        reason = PERSON_STOP
        # 3.399.R: "on the search": that tap also ends the search at the brain,
        # whose runner reads this (control/mission_runner.py `_stopped_by`).
        on = " on the search" if latch.get("search") else ""
        detail = (f"{latch['by']} pressed Stop{on} -- autonomy stays stopped until a new "
                  f"mission starts, so {driver} was refused")
        if latch.get("lapsed"):
            # 3.145: no person -- the goal's owner fell silent past its lease.
            reason = AUTONOMY_LAPSED
            detail = f"{lapse_detail(latch['by'], latch.get('quiet_s'))}, so {driver} was refused"
        if not record:      # a verb's refusal re-read: that refusal was already recorded
            return {"executed": False, "reason": reason, "detail": detail}
        return refuse(reason, detail, driver)

    # ---------- 3.137: the battery ladder ----------
    #
    # The robot server decides (rule 4: it owns the board's reading and the
    # safety layer); the brain is told -- by `GET /battery`'s `level` and by
    # its commands' refusals -- and obeys. robot/battery_ladder.py holds the
    # rules; this is where they act.
    battery_cfg = battery_settings(config, mode)
    ladder = BatteryLadder(low_v=battery_cfg["low_v"], reserve_v=battery_cfg["reserve_v"],
                           poweroff_v=battery_cfg["poweroff_v"],
                           reserve_max_s=battery_cfg["reserve_max_s"])
    # The robot's own clock: the simulator's in process (a mission there
    # costs no wall time), the monotonic clock on the car and the fake board.
    # Never runs backwards: a house swap (3.72) restarts the simulator's
    # clock, which would freeze every timer here for as long as the old one ran.
    raw_clock = getattr(robot, "sim_clock", None) or time.monotonic
    clock_state = {"raw": raw_clock(), "t": 0.0}
    clock_lock = threading.Lock()

    def battery_clock() -> float:
        with clock_lock:
            raw = raw_clock()
            last = clock_state["raw"]
            # A clock that went back restarted from zero: what it has run
            # since is time that passed.
            clock_state["t"] += raw - last if raw >= last else max(0.0, raw)
            clock_state["raw"] = raw
            return clock_state["t"]

    battery_lock = threading.Lock()     # one poll at a time; never waited on
    # `moved_at`: the last time anything turned the wheels, stamped where it
    # happens (verbs, wheel commands, the wheel loop), so a short move between
    # two polls still keeps the next reading from counting as at rest.
    # `loop`: the background loop runs (a live server); routes then need not
    # poll on the actuator's 20 Hz path.
    # `body_verbs`: verbs that move the body, running now (a pan does not).
    batt = {"polled_at": None, "moved_at": None, "v": None, "reading": {}, "loop": False,
            "body_verbs": 0,
            # The power-off's steps as they ran: name, seconds from its
            # start, return code (3.137 criterion 1c's order).
            "shutdown": [], "poweroff_calls": 0, "shutdown_done": threading.Event(),
            # 3.170: a person's shutdown: who and when, and whether the
            # power-off command has been started (before it returns: the
            # server may be killed by it before anyone reads its result).
            "requested": None, "poweroff_begun": False}
    # 3.170: power_off() has more than one caller now; a run starts once.
    poweroff_lock = threading.Lock()

    def require_shutdown_secret(x_app_secret: str = Header(default="")):
        """3.170: stricter than `require_secret()`, which is inert with no
        secret. This route can power off the robot through a public tunnel, so
        with no secret it answers only where nothing can power off (the stub:
        local dev and the suite)."""
        expected = os.environ.get("APP_SHARED_SECRET", "")
        if expected:
            if _gate_closed(expected) or not _secret_matches(x_app_secret, expected):
                raise HTTPException(status_code=401, detail="Missing or invalid x-app-secret header.")
        elif battery_cfg["poweroff_cmd"]:
            raise HTTPException(status_code=403,
                                detail="shutdown_no_secret: set APP_SHARED_SECRET on this robot")

    def wheels_turning() -> bool:
        """Whether the wheels may be turning now. Unreadable or unusable
        wheel state may be turning: a reading then never counts as at rest,
        and a check fires only on its timeout (the safe side)."""
        if batt["body_verbs"]:
            return True
        try:
            w = robot.get_wheel_state()
        except Exception:  # noqa: BLE001
            return True
        if not w.get("usable"):
            return True
        return (w["left"]["velocity_rad_s"] != 0 or w["right"]["velocity_rad_s"] != 0)

    def mark_moving() -> None:
        batt["moved_at"] = battery_clock()

    def ros_battery_hold() -> bool:
        """Under `drive: ros`: whether ROS's wheel posts are held at zero by
        the ladder. At Power-off, always; during a check, unless the posts
        are a person's verb in progress (the brain's are refused, and nav2's
        goal is held still). At Reserve they carry only a person's verbs."""
        if ladder.level == POWEROFF or batt["requested"]:
            return True
        if ladder.check_level is None:
            return False
        holder = state["driver"]
        # A person's BODY verb (a pan or a goal awaiting the bridge drives
        # nothing through ROS, and must not let nav2's goal through).
        return not (batt["body_verbs"] and holder is not None
                    and driver_priority(holder) == DRIVER_MANUAL)

    def route_poll() -> None:
        """A moving route's poll: only when no background loop polls (in
        process), so a live actuator's 20 Hz posts pay nothing."""
        if not batt["loop"]:
            battery_poll()

    def battery_poll(force: bool = False) -> None:
        """Read the pack and move the ladder, at most every BATTERY_POLL_S of
        the robot's clock. Called by its own loop and at the top of every
        moving route, so the ladder also runs in process (no lifespan)."""
        if not battery_lock.acquire(blocking=False):
            return
        with _held(battery_lock):
            now = battery_clock()
            if (not force and batt["polled_at"] is not None
                    and now - batt["polled_at"] < BATTERY_POLL_S):
                return
            batt["polled_at"] = now
            try:
                reading = robot.get_battery() or {}
            except Exception:  # noqa: BLE001 -- no reading never moves a level
                reading = {}
            v = reading.get("v") if reading.get("usable") else None
            v = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
            if wheels_turning():
                batt["moved_at"] = now
            at_rest = batt["moved_at"] is None or now - batt["moved_at"] >= BATTERY_REST_S
            # 3.225: `at_rest` travels inside the reading it describes (one
            # dict, swapped whole: `GET /battery` never pairs a reading with
            # another poll's flag), so the brain's trip-home budget can tell
            # the pack from a sag.
            batt["v"], batt["reading"] = v, ({**reading, "at_rest": at_rest} if reading else {})
            event = ladder.observe(v, now, at_rest)
            if event is None:
                return
            if event == CHECK:
                # Read again at rest before acting: a motor's inrush sags the
                # pack. Autonomy is held (`battery_check`) until it decides.
                robot.stop()
                batt["moved_at"] = now
                logger.warning(f"battery: {v} V under the {ladder.check_level} level with "
                               "the wheels turning -- stopped, reading again at rest")
            elif event == CLEAR:
                logger.warning(f"battery: {v} V at rest -- the low reading was a sag")
            elif event == RESERVE:
                enter_reserve(v)
            elif event == POWEROFF:
                enter_reserve(v, poweroff=True)
                threading.Thread(target=power_off, daemon=True, name="battery-poweroff").start()

    def enter_reserve(v, poweroff: bool = False) -> None:
        """Reserve (or Power-off, which does all of this first): the wheels
        stop, a nav2 goal ends (a Stop's goal-ending loop, without a person's
        latch), and the brain lets go of the robot. The level is already
        latched, so every autonomous command checked after this is refused."""
        ends_goal = hasattr(world_model, "cancel_goal")
        gen = None
        with goal_gen_lock:
            with verbs_lock:
                holder = state["driver"]
                if (holder is not None and driver_priority(holder) != DRIVER_MANUAL
                        and not state["verbs_running"]):
                    state["driver_at"] = 0.0
            if ends_goal:
                gen = _count_goal_end("battery")
        try:
            robot.stop()
        finally:
            if gen is not None:
                _start_goal_end(gen)
        reason = BATTERY_POWEROFF if poweroff else BATTERY_RESERVE
        detail = (f"battery at {v} V: "
                  + (f"powering off ({ladder.poweroff_why})" if poweroff
                     else f"reserve -- autonomy refused; shutting down in "
                          f"{battery_cfg['reserve_max_s']:g} s (latched: charging does "
                          "not cancel it)"))
        refuse(reason, detail, "battery")

    def run_step(name: str, cmd: str, t0: float) -> None:
        try:
            done = subprocess.run(cmd, shell=True, timeout=BATTERY_STEP_TIMEOUT_S,
                                  capture_output=True, text=True)
            rc, out = done.returncode, (done.stdout + done.stderr).strip()[-200:]
        except subprocess.TimeoutExpired:
            rc, out = None, f"timed out after {BATTERY_STEP_TIMEOUT_S:g} s"
        except Exception as e:  # noqa: BLE001 -- a failed step never stops the power-off
            rc, out = None, str(e)
        batt["shutdown"].append({"step": name, "t_s": round(time.monotonic() - t0, 3),
                                 "rc": rc})
        logger.warning(f"battery power-off: {name} -> rc {rc}" + (f": {out}" if out else ""))

    def power_off() -> None:
        """The clean power-off, in order, once: the wheels at rest, each
        shutdown step (the brain's mission, ROS, the local VLM), a flush,
        then the power-off command. Nobody may override it: every command
        that moves the robot is refused from here on (`battery_poweroff`, or
        3.170's `shutting_down` when a person asked for it)."""
        with poweroff_lock:
            if batt["poweroff_calls"]:
                return
            batt["poweroff_calls"] += 1
        t0 = time.monotonic()
        deadline = t0 + BATTERY_WHEELS_WAIT_S

        def commanded():
            # The wheels' own state only: a board whose feedback goes stale as
            # the pack collapses is not a wheel that will not stop.
            try:
                w = robot.get_wheel_state()
            except Exception:  # noqa: BLE001
                return False
            return bool(w.get("usable")) and (w["left"]["velocity_rad_s"] != 0
                                              or w["right"]["velocity_rad_s"] != 0)
        while (commanded() or batt["body_verbs"]) and time.monotonic() < deadline:
            robot.stop()
            time.sleep(0.05)
        batt["shutdown"].append({"step": "wheels", "t_s": round(time.monotonic() - t0, 3),
                                 "rc": 0 if not (commanded() or batt["body_verbs"]) else 1})
        for name, cmd in battery_cfg["shutdown_steps"]:
            run_step(name, cmd, t0)
        try:
            os.sync()
            batt["shutdown"].append({"step": "sync", "t_s": round(time.monotonic() - t0, 3),
                                     "rc": 0})
        except Exception:  # noqa: BLE001
            batt["shutdown"].append({"step": "sync", "t_s": round(time.monotonic() - t0, 3),
                                     "rc": None})
        cmd = battery_cfg["poweroff_cmd"]
        if cmd:
            batt["poweroff_begun"] = True
            if batt["requested"]:      # a phone is waiting; a spent pack is not given 3 s more
                time.sleep(POWEROFF_NOTICE_S)
            run_step("poweroff", cmd, t0)
        else:
            batt["shutdown"].append({"step": "poweroff", "t_s": round(time.monotonic() - t0, 3),
                                     "rc": None, "stub": True})
            logger.warning("battery power-off: no power-off command in this mode -- "
                           "stopped here (the stub)")
        batt["shutdown_done"].set()

    def battery_refusal(driver: str, record: bool = True, action: Optional[str] = None):
        """3.137: what the ladder says to a command from `driver`. Power-off
        refuses everyone; Reserve and a check at rest refuse autonomy (the
        brain, teleop, ROS's own goals) only. None when it may go on."""
        level, checking = ladder.level, ladder.check_level
        # Every rank below a person's: the brain, teleop, ROS, a local brain.
        autonomous = driver_priority(driver) != DRIVER_MANUAL
        if level == POWEROFF:
            reason = BATTERY_POWEROFF
            detail = "the robot is powering off: the battery is spent -- nothing may drive"
        elif batt["requested"] and not is_autonomy(driver):
            # 3.170. The brain falls through to the Stop's latch, which ends
            # its mission `cancelled` as any person's Stop does.
            reason = SHUTTING_DOWN
            detail = ("the robot server is shutting down (a restart or stop) -- nothing may drive"
                      if batt["requested"]["by"] == DRIVER_SHUTDOWN else
                      "the robot is shutting down: a person asked for it -- nothing may drive")
        elif autonomous and level == RESERVE:
            reason = BATTERY_RESERVE
            detail = (f"the battery is at reserve -- autonomy is refused, so {driver} was "
                      "refused; a person may drive slowly to the charger")
        elif autonomous and checking is not None and action not in CAMERA_ONLY:
            # A pan moves the camera, not the body: it never sags the pack.
            reason = BATTERY_CHECK
            detail = "a low battery reading is being read again at rest -- autonomy waits"
        else:
            return None
        if not record:
            return {"executed": False, "reason": reason, "detail": detail}
        return refuse(reason, detail, driver)

    def battery_status() -> dict:
        now = battery_clock()
        return {**ladder.status(now), "v": batt["v"],
                "reserve_speed": battery_cfg["reserve_speed"],
                "shutdown": list(batt["shutdown"]),
                "poweroff_cmd": "set" if battery_cfg["poweroff_cmd"] else "stub",
                "request": shutdown_request()}

    def shutdown_request() -> Optional[dict]:
        """3.170: a person's shutdown as the phone reads it, or None. For the
        server's own shutdown signal (3.268) it is None: a restart is not a
        Shut down, and a phone must not show one."""
        asked = batt["requested"]
        if asked is None or asked["by"] == DRIVER_SHUTDOWN:
            return None
        ran = next((s for s in batt["shutdown"] if s["step"] == "poweroff"), None)
        if ran is None:
            phase = "powering_off" if batt["poweroff_begun"] else "stopping"
        elif ran.get("stub"):
            phase = "stub"
        else:
            phase = "powering_off" if ran["rc"] == 0 else "failed"
        return {"by": asked["by"], "seconds_ago": round(time.monotonic() - asked["at"], 1),
                "phase": phase, "settle_s": SHUTDOWN_SETTLE_S}

    async def wheel_loop():
        """Vet and (in the sim) integrate a standing wheel command -- R2b.

        Every period: if the wheels are commanded to turn, re-vet the command
        against CURRENT clearance -- a forward command that was safe when it
        was sent stops being safe as the wall approaches -- and let `dt`
        elapse. A clamp is recorded as a refusal once per command, so /health
        says why the robot stopped. The watchdog still owns silence: it calls
        `stop()`, which zeroes the standing command.
        """
        last = time.monotonic()
        while True:
            await asyncio.sleep(WHEEL_LOOP_INTERVAL_S)
            now = time.monotonic()
            dt, last = now - last, now
            # Never WAIT for the lock here: this runs on the event loop, and
            # a direct-mode verb holds the lock for as long as it drives --
            # a second or two on real motors. Waiting froze every route with
            # it, /stop included (3.22). A verb re-vets itself every period
            # (`SafetyController.run_verb()`), so a skipped tick loses nothing.
            if not motion_lock.acquire(blocking=False):
                continue
            try:
                with _held(motion_lock):
                    # 3.76 A2: before the command is read, so a stop landing
                    # anywhere after it is seen below.
                    stops0 = getattr(robot, "stop_count", 0)
                    w = robot.get_wheel_state()
                    if not w.get("usable"):
                        # 3.230.C: stale feedback ends a hold stretch (counted
                        # `no_feedback`), never extends one across the gap.
                        wheel_hold.sample(now, 0.0, w)
                        continue
                    back = tilt_guard.backoff_command(w)
                    if back is not None:
                        # 3.247: the guard's own back-off is the standing
                        # command while it lasts, vetted below like any. It
                        # is this server commanding, so it feeds the watchdog.
                        robot.set_wheel_velocity(*back)
                        if getattr(robot, "stop_count", 0) != stops0:
                            # A stop landed meanwhile (/stop takes no lock):
                            # it wins, as at the write below (3.76 A2).
                            robot.set_wheel_velocity(0.0, 0.0)
                            continue
                        state["last_command_at"] = now
                        w = robot.get_wheel_state()
                    left = w["left"]["velocity_rad_s"]
                    right = w["right"]["velocity_rad_s"]
                    if (left or right) and back is None and ros_silent_stop(now):
                        continue
                    if left == 0 and right == 0:
                        wheel_hold.idle()                # 3.230.C: no push, no hold
                        safety.forget_cap_bar()          # 3.250: the next move is new
                        # 3.247: standing, the tilt guard learns level.
                        tilt_guard.observe()
                        # 3.30: a person keeps walking while the robot waits.
                        # Sim bodies only; a real one has no clock to pass.
                        pass_time = getattr(robot, "pass_time", None)
                        if pass_time is not None:
                            pass_time(dt)
                        continue
                    wl = state["wheel_loop"]
                    wl["moving_ticks"] += 1
                    mark_moving()
                    wl["late_ticks"] += dt > 2 * WHEEL_LOOP_INTERVAL_S
                    wl["max_dt_s"] = round(max(wl["max_dt_s"], dt), 4)
                    new_left, new_right, reason = safety.vet_wheel_velocity(left, right,
                                                                            revet=True)
                    if getattr(robot, "stop_count", 0) != stops0:
                        # 3.76 A2: /stop does not take motion_lock, so one can
                        # land during the vet; writing the vetted command back
                        # would undo it (the race carry_out_verb guards, 2c).
                        continue
                    if (new_left, new_right) != (left, right):
                        # Clamped, or only SLOWED near the line (3.24 G2's look-
                        # ahead): either way the vetted speeds are what drive.
                        robot.set_wheel_velocity(new_left, new_right)
                        if getattr(robot, "stop_count", 0) != stops0:
                            # ...or between that check and this write.
                            robot.set_wheel_velocity(0.0, 0.0)
                            continue
                    writer = wheel_writer(now, back)
                    if reason:
                        last_ref = state["last_refusal"]
                        if not (last_ref and last_ref["reason"] == "safety_distance"
                                and last_ref["at"] >= state["last_command_at"]):
                            refuse("safety_distance", reason, writer or DRIVER_UNKNOWN,
                                   halted=not (new_left or new_right))
                    # 3.230.C: the vetted setpoint against this period's wheel
                    # reading (taken above, before the vet: the travel it shows
                    # is the last period's setpoint's). Never raises into the
                    # loop: a record, not a decision.
                    try:
                        found = wheel_hold.sample(
                            now, (new_left + new_right) / 2.0 * float(w["wheel_radius_m"]), w,
                            delivered=route_delivering(), driver=writer,
                            clearance=hold_clearance)
                        if found is not None:
                            logger.warning(hold_line(found))
                    except Exception:  # noqa: BLE001
                        logger.warning("hold: a period could not be judged", exc_info=True)
                    robot.advance(dt)
            except Exception:  # noqa: BLE001 -- the loop must outlive one bad tick
                logger.exception("wheel loop tick failed")

    async def battery_loop():
        """3.137: the ladder moves with nobody driving too (Reserve's timer,
        a pack draining while the robot waits). Off the event loop: a body's
        reading may be a request to another process."""
        batt["loop"] = True
        try:
            while True:
                await asyncio.sleep(BATTERY_POLL_S)
                try:
                    # Forced: the loop's own sleep is the cadence. The robot's
                    # clock may run a little slow of it (the sim's), and a
                    # rate limit on it would drop every other poll.
                    await asyncio.to_thread(battery_poll, True)
                except Exception:  # noqa: BLE001 -- the loop must outlive one bad read
                    logger.exception("battery poll failed")
        finally:
            batt["loop"] = False

    def chirp_tick() -> None:
        """3.252.G: one poll of the chirps, in a worker thread (a body's
        wheel state may be a request to another process). Reads the
        commanded speeds only; moves nothing and takes no lock the wheel
        loop or a verb holds. A pick is played through `audio.play()`, so it
        never starts over another sound."""
        now = time.monotonic()
        # 3.252.J: over a deadband, so a tiny setpoint at rest is parked.
        moving = audio_mod.wheels_moving(robot.get_wheel_state())
        pick = chirper.tick(now, moving)
        if pick is not None:
            chirper.played(audio.play(pick))

    async def chirp_loop():
        """3.252.G: every CHIRP_POLL_S, off the event loop. Runs only with
        chirps on: off, there is no task at all (G3)."""
        while True:
            await asyncio.sleep(audio_mod.CHIRP_POLL_S)
            try:
                await asyncio.to_thread(chirp_tick)
            except Exception:  # noqa: BLE001 -- the loop must outlive one bad poll
                logger.exception("chirp poll failed")

    def lights_off() -> None:
        """3.252.D (DL3): both lamps off as the server stops, AFTER the
        wheels' stop (on the web route a stop goes first anyway), and before
        close(), whose flush carries it to the board. Guarded: a light never
        keeps the body from closing."""
        try:
            out = robot.set_lights(0, 0)
            if out.get("ok"):
                logger.info("shutdown: the lights commanded off")
            elif out.get("reason") != "no_lights":
                logger.warning(f"shutdown: the lights' off was not sent: {out}")
        except Exception:  # noqa: BLE001 -- the close still runs
            logger.exception("shutdown: switching the lights off failed")

    def shutdown_stop(close_body: bool = True, after_stop=None) -> None:
        """3.268 Y4: the body stopped, then closed, as the server goes down.

        The stop is the backend's own `robot.stop()` -- the call `POST /stop`
        and the watchdog make -- so it is no new movement path. It takes no
        `motion_lock`, as /stop does not: a direct verb holding the lock for
        seconds cannot delay it, and ends on the `stop_count` change (3.22).
        Each step is guarded: a stop that raises still closes the body, and
        neither failing keeps the loops from being cancelled after it.
        `close()` is optional on the contract (only bodies with devices have
        one); under `drive: ros` it is the wrapped body's.

        Before `close()` (reviews): the writers that may still be running are
        waited for, within SHUTDOWN_DRAIN_S in all: a body verb counted in
        `body_verbs` (under `drive: ros` it holds no lock), then `motion_lock`
        (a direct verb or pan, which ends on the stop; a `/wheels` write; the
        wheel loop cannot run while this does) and `battery_lock` (a poll,
        whose CHECK writes a stop) on its own budget, both then kept. Under uvicorn
        the requests are drained before the lifespan's shutdown; a `/stop` in
        flight in an app stopped in process is not waited for. A power-off
        asked for or running (3.137/3.170) keeps the body open: it stops the
        wheels itself, and the process exit closes it.

        `after_stop` (3.324) runs right after the stop, whether or not it
        raised, and before the drain: the nav2 goal's end starts there, so
        the wheels never wait on the bridge."""
        try:
            robot.stop()
            logger.info("shutdown: the wheels commanded to stop")
        except Exception:  # noqa: BLE001 -- the board's heartbeat is what stops them now
            logger.exception("shutdown: robot.stop() failed -- the board's heartbeat "
                             "is the stop left")
        if after_stop is not None:
            try:
                after_stop()
            except Exception:  # noqa: BLE001 -- the close still runs
                logger.exception("shutdown: starting the nav2 goal's end failed")
        lights_off()
        body = robot if hasattr(robot, "close") else getattr(robot, "inner", None)
        close = getattr(body, "close", None)
        if close is None:
            return
        if not close_body:
            # The signal's stop is still running past its wait (review):
            # closing under it could write to a closed fd. Exit closes it.
            logger.warning("shutdown: the signal's stop still running -- the body is "
                           "left for the process exit to close")
            return
        asked = batt["requested"]
        poweroff_asked = (ladder.level == POWEROFF or batt["poweroff_calls"]
                          or (asked is not None and asked["by"] != DRIVER_SHUTDOWN))
        if poweroff_asked and not batt["shutdown_done"].is_set():
            # Asked for, begun or running: its thread may not have taken
            # `poweroff_calls` yet (review).
            logger.warning("shutdown: a power-off is running -- the body is left open")
            return
        deadline = time.monotonic() + SHUTDOWN_DRAIN_S
        # A body verb under `drive: ros` holds no motion_lock: counted instead.
        while batt["body_verbs"] and time.monotonic() < deadline:
            time.sleep(0.01)
        held_motion = motion_lock.acquire(timeout=max(0.0, deadline - time.monotonic()))
        # Its own budget: a verb that used the drain must not leave a poll
        # in flight under close() (review).
        held_battery = battery_lock.acquire(timeout=SHUTDOWN_DRAIN_S)
        if batt["body_verbs"] or not held_motion:
            logger.warning("shutdown: a verb still running at close")
        if not held_battery:
            logger.warning("shutdown: a battery poll still running at close")
        try:
            close()
        except Exception:  # noqa: BLE001 -- shutdown goes on
            logger.exception("shutdown: closing the body failed")
        # Both locks stay held: no poll or move starts again against a closed
        # body (a battery poll's thread outlives its cancelled loop). A closed
        # body is not reused; a body with no close() never gets here.
    def signal_stop(signum: int) -> None:
        """3.268: the stop a shutdown signal commands, AT the signal -- 3.170's
        `POST /power/shutdown` minus the power-off. `batt["requested"]` first
        (unless a person's shutdown set it), so every person's move after it
        answers `shutting_down` and ROS's wheel posts are held at zero; then
        the `/stop` route's own function as a person's Stop, which latches
        autonomy (the brain is refused by name), starts ending a nav2 goal
        (on its own thread, not waited for), ends the tilt back-off, and calls
        `robot.stop()`. A stop is never refused.
        Guarded: a stop that raises is logged, and the server goes down as
        uvicorn takes it (its handler was called already)."""
        try:
            with poweroff_lock:
                if batt["requested"] is None:
                    batt["requested"] = {"by": DRIVER_SHUTDOWN, "at": time.monotonic()}
            stop(x_driver=DRIVER_SHUTDOWN, x_stop_tap=NO_TAP, x_stop_ends="")
            # Why it stopped, as /health says it: the server, not a person's
            # press (the Stop's own record reads "... pressed Stop"; review).
            why = state["last_stop_reason"]
            if why and why.get("driver") == DRIVER_SHUTDOWN:
                state["last_stop_reason"] = {
                    **why, "detail": f"the robot server is shutting down (signal {signum})"}
            logger.warning(f"shutdown: signal {signum} -- the wheels commanded to stop; "
                           "every move is refused from here (shutting_down)")
        except Exception:  # noqa: BLE001 -- the lifespan's stop, then the heartbeat
            logger.exception("shutdown: the signal's stop failed -- the lifespan's stop "
                             "and the board's heartbeat are what is left")

    def start_shutdown_goal_end():
        """3.324: make sure a nav2 goal's end is running as the server goes
        down, after the body's stop. A goal-ending loop already running (the
        signal's Stop, a person's Stop just before) is the one waited for;
        else 3.97's `begin_goal_end()` -- the loop a person's move starts,
        only while a goal is pending or active -- on its own thread, since
        its goal read is a bridge request. Returns what
        `wait_shutdown_goal_end()` waits on, or None."""
        if not hasattr(world_model, "cancel_goal"):
            return None
        with goal_gen_lock:
            ending = goal_stop["ending"]
            goal_stop["known"] = None       # 3.452.B: nor is any goal spared now
        if ending is not None:
            return {"gen": ending, "thread": None}
        found = {"gen": None}

        def kick():
            try:
                found["gen"] = begin_goal_end(time.monotonic())
            except Exception:  # noqa: BLE001 -- an unreadable bridge: nothing to wait on
                logger.exception("shutdown: could not read the nav2 goal")
        thread = threading.Thread(target=kick, daemon=True, name="shutdown-goal-end")
        thread.start()
        return {"gen": found, "thread": thread}

    def wait_shutdown_goal_end(handle) -> bool:
        """3.324: wait, up to SHUTDOWN_GOAL_WAIT_S from the wait's own start
        (after close(): a drain that used its budget must not leave the
        cancel none -- review), until the loop saw nav2 report the goal over
        (or a newer loop superseded it). Whether it did; past the bound it is
        logged and the daemon threads die with the process. True also when
        no loop was started: no goal pending or active as the bridge read
        it, or an unreadable bridge (`goal_in_progress()`'s None), or ROS
        down under `drive: ros` (3.97's skip)."""
        if handle is None:
            return True
        deadline = time.monotonic() + SHUTDOWN_GOAL_WAIT_S
        gen = handle["gen"]
        if handle["thread"] is not None:
            handle["thread"].join(timeout=max(0.0, deadline - time.monotonic()))
            if handle["thread"].is_alive():
                logger.warning("shutdown: the bridge did not answer the goal read within "
                               f"{SHUTDOWN_GOAL_WAIT_S}s -- a nav2 goal may outlive the restart")
                return False
            gen = gen["gen"]
            if gen is None:
                return True                      # no goal pending or active
        while True:
            with goal_gen_lock:
                if goal_stop["over"] == gen or goal_stop["ending"] != gen:
                    logger.info("shutdown: the nav2 goal is ended")
                    return True
            if time.monotonic() >= deadline:
                logger.warning(f"shutdown: the nav2 goal not seen ended within "
                               f"{SHUTDOWN_GOAL_WAIT_S}s -- it may outlive the restart")
                return False
            time.sleep(0.01)

    def install_signal_stop():
        """3.268: chain a stop in front of the server's own SIGTERM/SIGINT
        handlers (uvicorn's `handle_exit`, which reaches the lifespan's
        shutdown only 100-200 ms later). Only from the main thread, and only
        over a Python handler: a signal left at its default (or ignored) is
        not a graceful shutdown this could chain onto.

        The handler does nothing but set an Event: it runs on the event-loop
        thread between two bytecodes, where that thread may hold
        `goal_gen_lock`, the body's write lock or threading's own (a
        `Thread.start()` there could deadlock). A thread started here, at
        start-up, waits on it and runs `signal_stop`. Returns what to undo."""
        if threading.current_thread() is not threading.main_thread():
            return None
        fired, done = threading.Event(), threading.Event()
        got = {"signum": None}

        def waiter():
            fired.wait()
            if got["signum"] is not None:
                signal_stop(got["signum"])
            done.set()

        replaced = {}
        for sig in SHUTDOWN_SIGNALS:
            prev = signal.getsignal(sig)
            if not callable(prev):
                continue

            def on_signal(signum, frame, prev=prev):
                try:
                    if got["signum"] is None:
                        got["signum"] = signum
                        fired.set()
                finally:
                    prev(signum, frame)          # SIGINT, a second SIGTERM: as before
            signal.signal(sig, on_signal)
            replaced[sig] = (prev, on_signal)
        if not replaced:
            return None
        threading.Thread(target=waiter, daemon=True, name="signal-stop").start()
        return {"replaced": replaced, "fired": fired, "done": done}

    def uninstall_signal_stop(installed) -> bool:
        """Undo `install_signal_stop()`; whether no signal stop is still running."""
        if installed is None:
            return True
        for sig, (prev, ours) in installed["replaced"].items():
            try:
                if signal.getsignal(sig) is ours:
                    signal.signal(sig, prev)
            except Exception:  # noqa: BLE001 -- shutdown goes on
                logger.exception("shutdown: restoring a signal handler failed")
        installed["fired"].set()                 # no signal came: the waiter just ends
        # A signal's stop in flight finishes before the lifespan's own (and close()).
        return installed["done"].wait(SIGNAL_STOP_WAIT_S)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(watchdog_loop())
        wheels_task = asyncio.create_task(wheel_loop())
        battery_task = asyncio.create_task(battery_loop())
        chirp_task = asyncio.create_task(chirp_loop()) if chirper.enabled else None
        stairs_stop = threading.Event()
        stairs_thread = threading.Thread(target=stairs_refresh_loop, args=(stairs_stop,),
                                         daemon=True, name="stairs-pose")
        stairs_thread.start()
        # 3.37: everything start-up built (the app, the backend, every module
        # imported) out of the collector's reach. On the Jetson a full
        # (generation-2) collection walked it all every ~75 s and paused the
        # wheel loop 55-92 ms -- the late ticks 3.33's headroom run counted.
        # Unfrozen at shutdown, so an app started and stopped in-process (the
        # test suite, hundreds of times) leaves nothing pinned behind it.
        gc.collect()
        gc.freeze()
        stop_owed.start()       # 3.448.B
        # 3.268: a shutdown signal stops the wheels at once, not 100-200 ms on.
        signals = install_signal_stop()
        try:
            if demo is not None:      # inside: a failed start still stops the wheels below
                try:
                    demo.start({"frame": frame, "scan": scan, "depth": depth,
                                "odometry": odometry, "pose": world_pose})
                except Exception:  # noqa: BLE001 -- the recorder never keeps the robot down
                    logger.exception("demo recorder did not start; the robot runs without it")
            yield
        finally:
            # 3.268 Y4: a graceful shutdown COMMANDS a stop, then closes the
            # body, before the loops go -- the watchdog among them, so silence
            # (the board's heartbeat) was the only stop left. Also when the
            # shutdown came some other way than a signal.
            if chirp_task is not None:
                # 3.252.G: first, so no new poll reads a body being closed. A
                # poll already in its thread may still play; audio.close()
                # below ends that sound and refuses any after it.
                chirp_task.cancel()
            settled = uninstall_signal_stop(signals)
            # Synchronous on purpose (review): while it runs no loop can touch
            # the body, so nothing races its close(). 3.324: a nav2 goal's end
            # starts after the stop and is waited for, bounded, after close().
            goal_end = {}
            shutdown_stop(close_body=settled,
                          after_stop=lambda: goal_end.update(h=start_shutdown_goal_end()))
            wait_shutdown_goal_end(goal_end.get("h"))
            if demo is not None:
                demo.close()        # after the stop: it only closes files
            audio.close()           # 3.252.D: a sound still playing ends
            task.cancel()
            wheels_task.cancel()
            battery_task.cancel()
            stairs_stop.set()
            stairs_thread.join(timeout=2.0)
            mission_files.close()       # 3.373.B
            stop_owed.close()           # 3.448.B: long after the wheels' stop
            gc.unfreeze()

    def stairs_refresh_loop(stop: threading.Event):
        """3.243: the pose for the stairs guard, every REFRESH_S, off the
        event loop (a world's pose may be a request to the ROS bridge). Read
        only while some saved map has stairs: otherwise there is nothing to
        place, and the bridge is not asked."""
        while not stop.wait(STAIRS_REFRESH_S):
            try:
                if stairs_guard.stored_frames() or stairs_guard.status()["zones"]:
                    stairs_guard.refresh()
            except Exception:  # noqa: BLE001 -- the thread must outlive one bad read
                logger.exception("stairs pose refresh failed")

    app = FastAPI(title="vision-picar robot server", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def refused_body(request, exc: RequestValidationError):
        # FastAPI's own 422 echoes the input, and a refused NaN or Infinity
        # (3.76 M1) cannot be written as JSON: the refusal read as a 500.
        errors = [{k: v for k, v in e.items() if k not in ("input", "ctx")}
                  for e in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    # See module docstring. "" (the default) reproduces every route exactly
    # as before this existed -- prefix + "/frame" == "/frame".
    prefix = os.environ.get("ROUTE_PREFIX", "").rstrip("/")
    env_label = os.environ.get("ENV_LABEL", "").strip()

    # This server is designed to be reached from a browser (the web twin --
    # locally on the same LAN for real-hardware use, or the public
    # service/twin/ ECS deployment). Same reasoning as
    # service/vision_analyze/app.py's CORS handling: permissive origins by
    # default, with require_secret() as the actual access control once this
    # is reachable from the public internet, not CORS.
    allowed_origins = list(cfg.server.allowed_origins)
    # Y18 (3.309): the brain's `x-mission-id` on every line a request logs.
    app.add_middleware(MissionTraceMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )
    app.add_middleware(CallerWatch)     # 3.147: sees the socket's end
    app.add_middleware(ArrivalOrder)    # 3.454: outermost, passes the socket's messages through

    @app.get(prefix + "/")
    def twin_ui():
        # 3.203: the page names itself a robot's. A static host serving the
        # same file has no such marker, so the twin knows its own origin is
        # not a robot and polls nothing until one is saved.
        html = re.sub(r"(<head(?:\s[^>]*)?>)", r'\1\n<meta name="picar-robot-origin" content="1">',
                      _TWIN_INDEX_HTML.read_text(encoding="utf-8"), count=1)
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.get(prefix + "/app.js")
    def twin_app_js():
        """The twin's client, extracted out of index.html.

        no-cache (not no-store): the browser still caches the file but must
        revalidate, and FileResponse already sends an ETag, so an unchanged
        script costs one 304 and a changed one is picked up immediately. This
        is what makes a redeploy safe without hashed filenames -- index.html
        and app.js can never end up a version apart, which for a page whose
        HTML and JS are deployed as a single image is the only failure mode
        worth designing against.
        """
        return FileResponse(
            _TWIN_APP_JS,
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache"},
        )

    # 3.132 Stage 1: the two stylesheets index.html links, revalidated like
    # app.js above (no-cache + ETag), for the same reason: the page and its
    # files must never be a version apart.
    @app.get(prefix + "/ui.css")
    def twin_ui_css():
        return FileResponse(_SHARED_UI_CSS, media_type="text/css",
                            headers={"Cache-Control": "no-cache"})

    @app.get(prefix + "/twin.css")
    def twin_css():
        return FileResponse(_TWIN_CSS, media_type="text/css",
                            headers={"Cache-Control": "no-cache"})

    # 3.132 Stage 2A: the page's words in two voices, loaded before app.js.
    @app.get(prefix + "/strings.js")
    def twin_strings_js():
        return FileResponse(_TWIN_STRINGS_JS, media_type="application/javascript",
                            headers={"Cache-Control": "no-cache"})

    # 3.132 Stage 2B: the twin's ES modules (web-twin/js/), imported by
    # app.js. One route for the folder: a name that is not a plain file name
    # ending .js, or not a file there, is a 404, so there is no path to
    # traverse. Looked up per request, like the other assets, so a module
    # added while the server runs is served without a restart (review).
    # Revalidated like app.js; a module must be served as JavaScript or the
    # browser refuses to run it.
    @app.get(prefix + "/js/{name}")
    def twin_module(name: str):
        path = _TWIN_JS_DIR / name
        # resolve(): a symlink in the folder must not serve a file outside it.
        if (not _TWIN_MODULE_NAME.fullmatch(name) or not path.is_file()
                or path.resolve().parent != _TWIN_JS_DIR.resolve()):
            raise HTTPException(status_code=404, detail="no such twin module")
        return FileResponse(path, media_type="application/javascript",
                            headers={"Cache-Control": "no-cache"})

    # Explicit routes rather than a generic /icons/{filename} + StaticFiles
    # mount -- there are exactly three icon files, and exact routes mean no
    # path-traversal surface to reason about at all, matching this file's
    # existing minimal-surface style elsewhere.
    @app.get(prefix + "/manifest.json")
    def twin_manifest():
        return FileResponse(_TWIN_MANIFEST_JSON, media_type="application/manifest+json")

    @app.get(prefix + "/icons/icon-192.png")
    def twin_icon_192():
        return FileResponse(_TWIN_ICONS_DIR / "icon-192.png")

    @app.get(prefix + "/icons/icon-512.png")
    def twin_icon_512():
        return FileResponse(_TWIN_ICONS_DIR / "icon-512.png")

    @app.get(prefix + "/icons/apple-touch-icon.png")
    def twin_icon_apple():
        return FileResponse(_TWIN_ICONS_DIR / "apple-touch-icon.png")

    @app.post(prefix + "/action", dependencies=[Depends(require_secret)])
    @demo_watch("verb")
    def do_action(req: ActionRequest, x_driver: str = Header(default="")):
        now = time.monotonic()
        driver = (x_driver or "").strip() or DRIVER_UNKNOWN
        if req.action == "STOP":
            # 3.76 K1: a STOP is one Stop, whichever route carries it (a
            # script, curl, an older client) and from whoever: never
            # arbitrated ("stop is everyone's right"); a person's latches
            # autonomy off and ends a nav2 goal; the brain's spares the goal --
            # all as POST /stop. Through the verb path a person's only zeroed
            # the wheels, and the brain's could be refused.
            return stop(x_driver=x_driver, x_stop_tap="", x_stop_ends="")
        # 3.137: the battery ladder, before anything else may move. Power-off
        # refuses everyone; at Reserve a person drives on, slowly.
        route_poll()
        if ladder.level == POWEROFF or (batt["requested"] and not is_autonomy(driver)):
            return battery_refusal(driver)
        # 3.454: before it reads the bridge, ends a goal or claims the robot.
        refused = overtaken_refusal(driver, req.action)
        if refused:
            return refused
        if ladder.level == RESERVE and driver_priority(driver) == DRIVER_MANUAL:
            asked = req.speed
            req = req.model_copy(update={"speed": min(req.speed, battery_cfg["reserve_speed"])})
            if req.speed != asked:
                demo_recorder.annotate(speed=req.speed, asked_speed=asked)   # 3.335.B
        # 3.97 (the user, 2026-10-24): a person's MOVE ends a nav2 goal under
        # every drive, as a Stop does, so the robot never sets off on its own
        # once they let go. (`drive: ros`'s bridge already cancelled on a
        # person's twist; `drive: direct` let nav2 drive on.) Unlike a Stop it
        # latches nothing and zeroes nothing: the move itself runs. Begun
        # before the stops are read, so this verb is not "overtaken" by its
        # own ending loop.
        if req.action in BODY_MOVES and driver_priority(driver) == DRIVER_MANUAL:
            begin_goal_end(now, driver)
        # The stops as the request ARRIVED (3.84, as the goal route since
        # 3.82): a stop pressed after this verb was arbitrated keeps its hold.
        with goal_gen_lock:
            stops = goal_stop["stops"]
            latch = goal_stop["autonomy_stopped"]
        stamp0 = state["driver_at"]
        # 3.84: after a person's Stop the brain is refused by name, before
        # arbitration could answer it anything else -- and lets go of the
        # robot, as one refused at execution does (3.76 K1: its claim from
        # before the Stop held the slot for the watchdog's timeout).
        refused = (person_stop_refusal(driver, latch)
                   or battery_refusal(driver, action=req.action))
        if refused:
            return lapse_refused_claim(driver, refused, stamp0)
        # 3.454: a STOP while it read the bridge. It takes the robot from nobody.
        refused = overtaken_refusal(driver, req.action)
        if refused:
            return refused

        # Phase M4 -- arbitration, before anything moves. A decided order,
        # not last-writer-wins: see robot/interface.py's DRIVER_PRIORITY and
        # AGENT-HARNESS.md 4.1. A strictly lower-ranked driver is refused
        # while a higher one is driving; equal MANUAL rank passes, so two
        # D-pad taps never fight; the AUTONOMOUS rank is exclusive (R2b).
        refused = arbitrate(driver, now)
        if refused:
            return refused

        # 3.455: `now` is the arrival, and the goal read may have taken 2 s since.
        # Under `drive: ros` the actuator's posts are newer, and putting the stamp
        # back made the watchdog end the verb before it moved. No lock: a post that
        # lands in between leaves a stamp one post old. `/wheels` keeps its arrival
        # stamp on purpose: a standing command gets no second it did not ask in time.
        state["last_command_at"] = max(state["last_command_at"], now) if by_velocity else now
        state["driver"] = driver
        state["driver_at"] = now
        with verbs_lock:
            state["verb_seq"] += 1          # 3.147
            seq = state["verb_seq"]
        demo_recorder.annotate(verb_seq=seq)    # 3.335.B: a no-op unless watched
        if driver_priority(driver) == DRIVER_AUTONOMOUS:
            state["autonomous_at"] = now
        with goal_gen_lock:
            mission_moved(driver, now)      # 3.164
        stamp = {}
        # 3.137: a verb that moves the body keeps every battery reading off
        # "at rest" while it runs, and for BATTERY_REST_S after (a pan never).
        body = req.action in BODY_MOVES
        outcome = None
        if body:
            with verbs_lock:
                batt["body_verbs"] += 1
        # 3.147: an autonomous verb whose caller hangs up is ended by the
        # watchdog loop (a killed brain's socket closes; a busy one's stays).
        gone = CALLER_GONE.get() if is_autonomy(driver) else None
        caller = [driver, gone, False, seq] if gone is not None else None
        if caller is not None:
            with verbs_lock:
                state["verb_callers"].append(caller)
        try:
            with verb_running(driver, stamped=stamp):
                outcome = _carry_out(req, driver, now, stops)
        finally:
            if caller is not None:
                with verbs_lock:
                    state["verb_callers"].remove(caller)
            if body and not (isinstance(outcome, dict) and not outcome.get("executed")
                             and outcome.get("reason") in REFUSED_UNMOVED):
                # Stamped whatever else the outcome: a verb cut short, or one
                # that raised, may still have moved. Only a refusal made before
                # any motion is not stamped (a person pressing into a wall
                # during a check would hold it off rest for its whole 15 s).
                mark_moving()
            if body:
                with verbs_lock:
                    batt["body_verbs"] -= 1
        if body and is_autonomy(driver):
            # 3.410: how long the caller waited, against its 10 s.
            logger.info(f"{req.action} for {driver} answered in {time.monotonic() - now:.2f}s")
        if is_autonomy(driver) and isinstance(outcome, dict):
            # 3.84: a person's Stop latched by the time the brain's verb
            # ended -- it cut the verb, ended it before its first motion, or
            # its zeroing made the verb read as vetoed or overtaken -- is the
            # answer: the brain hears the Stop and ends its mission. (One that
            # landed in the microseconds after a whole move reads the same;
            # the mission ends `cancelled` either way.) A fault keeps its own
            # name, never hidden behind the Stop. Either way, refused under
            # the latch, the brain lets go of the robot at once.
            latch = autonomy_latch()
            if latch is not None:
                fault = outcome.get("reason") in FAULTS
                if not fault and outcome.get("reason") not in LATCH_REASONS:
                    # A move that ran is recorded here; a refusal already was.
                    outcome = person_stop_refusal(driver, latch,
                                                  record=bool(outcome.get("executed")))
            if outcome.get("reason") in (*LATCH_REASONS, STOPPED, *BATTERY_REASONS) or (
                    latch is not None and not outcome.get("executed")):
                return lapse_refused_claim(driver, outcome, stamp.get("at", now))
        return outcome

    @contextmanager
    def verb_running(driver: str, restamp=lambda: True, stamped=None):
        """Hold the robot for `driver` while its verb runs (3.76 A1), and
        restart its lapse clock at the verb's END: the end is the driver's
        last word, not its start. A person's goal holds it the same way
        while it waits and the bridge answers, and restarts the clock only if
        the goal was accepted (`restamp`, 3.82). `stamped`, a dict, gets the
        stamp written (3.84: a lapse clears only its own command's claim)."""
        with verbs_lock:     # threadpool threads: a lost update would never lapse
            state["verbs_running"] += 1
        try:
            yield
        finally:
            with verbs_lock:
                # Re-stamped before the count drops (3.82), so the claim
                # never reads as lapsed in between.
                if state["driver"] == driver and restamp():
                    state["driver_at"] = time.monotonic()
                    if stamped is not None:
                        stamped["at"] = state["driver_at"]
                state["verbs_running"] -= 1
            with goal_gen_lock:     # 3.164: the end is the driver's last word here too
                mission_heard(driver, time.monotonic())

    def lapse_refused_claim(driver: str, refused: dict, stamped: float) -> dict:
        """3.84: a brain command refused at execution (`person_stop`,
        `stopped`: a Stop overtook it, or any answer that is not a move while
        a person's Stop is latched, a fault included) had already been given the robot by
        arbitration; its claim lapses at once rather than holding the slot
        against a script's goal for `watchdog_timeout_s` -- only if the
        claim is still this command's own stamp, never a newer command's.
        The house-swap clock (`autonomous_at`) keeps it: a refused brain
        command still counts as the brain at work, the safe side."""
        with verbs_lock:
            if state["driver"] == driver and state["driver_at"] == stamped:
                state["driver_at"] = 0.0
        return refused

    def lift_hold_for_verb(driver: str, stops: int):
        """3.84: a verb allowed to drive under `drive: ros` lifts the stop's
        goal hold -- its twists come back as `ros` wheel posts -- under
        `goal_gen_lock`, and only if no stop was counted since the verb
        arrived: a later Stop's hold is that Stop's. The person's Stop's
        latch is read again here, at execution: arbitration can wait on the
        bridge (`goal_in_progress`), and a Stop meanwhile ends the brain's
        verb before it moves. Returns `(why it may not run, the latch)`:
        (None, None) when it lifted the hold, "person_stop" or "stopped" (a
        verb a Stop overtook, as 3.82's goal) otherwise. Nothing is logged
        under the lock: /stop takes it and never waits."""
        with goal_gen_lock:
            latch = goal_stop["autonomy_stopped"]
            if latch is not None and is_autonomy(driver):
                return PERSON_STOP, latch
            # 3.454: `overtaken` also where no goal exists, so no stop is counted.
            if goal_stop["stops"] != stops or overtaken(driver):
                return STOPPED, None
            goal_stop["hold"] = False
            lifted = goal_stop["lifted"]
            if lifted["stops"] != stops:
                lifted.update(stops=stops, count=0)
            lifted["count"] += 1
            return None, None

    def rehold_after_verb(lifted_under: int):
        """3.84: the hold the verbs lifted comes back when the LAST of them
        lifted under the newest stop ends (a person's second press must not
        be muted by the first one's end; one lifted before a newer stop
        neither counts nor re-holds -- that stop set the hold itself) while a
        stop's loop is still ending a goal (that loop the current one), so
        nav2 never drives the stopped goal after a person's move."""
        with goal_gen_lock:
            lifted = goal_stop["lifted"]
            if lifted["stops"] != lifted_under:
                return
            lifted["count"] -= 1
            # 3.452: or while a release holds a goal post still at the bridge.
            if lifted["count"] == 0 and goal_stop["gen"] in (goal_stop["ending"], lease["post_hold"]):
                hold_nav2()

    def ended_unmoved(action: str, driver: str, result, stops0: int, drives0: int):
        """3.455: the refusal of a `drive: ros` verb that a stop ended before
        any wheel command but zero ran, else None: it did not run, so it does
        not say so. `stops0`, `drives0`: the robot's `stop_count` and
        `wheel_drives` as the verb began. `wheel_drives` is the server's, not
        this verb's: another writer's command leaves the answer as it was, and
        a verb that drove is never told that it did not (after a stop a twist
        still on its way is held at zero). A verb that a newer one replaced had
        no stop, and its twist may still land: answered as before."""
        if action not in BODY_MOVES or not isinstance(result, dict):
            return None
        if not (result.get("superseded") or result.get("stopped_short") == "stopped"):
            return None
        if robot.stop_count == stops0 or robot.wheel_drives != drives0:
            return None
        refused = (person_stop_refusal(driver, autonomy_latch())
                   or battery_refusal(driver, action=action))
        if refused:
            return refused
        # Not `refuse("watchdog")`: `last_stop_reason` is never the watchdog's
        # (3.164). It records no reason, so this answer is one. Any other stop
        # (a person's, `driver_gone`) keeps its own.
        watchdog = state["watchdog_stop_from"] >= stops0
        # 3.462: a person's STOP is asked first, so it is never called the
        # watchdog's. The twin reads how these sentences begin (`refusalWhy()`).
        who = ("a person's stop ended" if overtaken(driver)
               else "the watchdog stopped" if watchdog else "a stop ended")
        return refuse(STOPPED, f"{who} this {action} before it moved the robot", driver,
                      stopped_it=watchdog)

    def landed_on_wheels(driver: str, stops0: int) -> str:
        """3.462: who stopped a `/wheels` command between its stop count
        (`stops0`) and its write, as `ended_unmoved()` says it. Words only,
        made once the wheels have their zero. A shutdown's stop ranks as a
        person's (`signal_stop()`), and is not called one."""
        if overtaken(driver) and not batt["requested"]:
            return "a person's stop landed while this command was applied"
        if state["watchdog_stop_from"] >= stops0:
            return "the watchdog stopped this command as it was applied"
        return "a stop landed while this command was applied"

    def line_up_for(action: str, driver: str) -> bool:
        """3.248 (option A, the user's choice): a REVERSE short of room astern
        may first turn onto the floor the body covered. 3.256 (D1, the user,
        2026-11-30: "Let it line up first"): any driver's -- a person's D-pad
        REVERSE too, which before this never turned (the user's 2026-11-29
        rule, reversed). `driver` is kept for the signature `legs_for()`
        shares; the line-up no longer depends on it."""
        return action == "REVERSE"

    def legs_for(action: str, driver: str) -> int:
        """3.256 (D2, the user, 2026-11-30: "Back out in legs"): the brain's
        REVERSE may back out in up to `LINE_UP_LEGS` legs along the track; a
        person's REVERSE runs one leg (one line-up, one back-out)."""
        if action == "REVERSE" and driver == "brain":
            from robot.retrace import LINE_UP_LEGS
            return LINE_UP_LEGS
        return 1

    def _carry_out(req: ActionRequest, driver: str, now: float, stops: int):
        # 3.250: the speed cap binds autonomy's verbs, read as the verb starts
        # (a direct verb already running keeps the speed it began at).
        cap = speed_limit.cap() if driver_priority(driver) < DRIVER_MANUAL else None
        # 3.410: an autonomous client gives up on its own call (RemoteRobot, 10 s),
        # so everything its request does shares one verb's time from its arrival.
        arrived_at = now if is_autonomy(driver) else None
        try:
            if by_velocity and not ros_up(now):
                # 3.24 G3: the ROS stack is down. A PERSON drives on through
                # drive: direct's guarded verb on the robot underneath; the
                # autonomy is refused, and the brain ends its mission on it.
                if driver_priority(driver) == DRIVER_AUTONOMOUS:
                    robot.stop()
                    return refuse("ros_unavailable",
                                  "the ROS stack is down (no /wheels from the actuator for "
                                  f"over {ROS_SILENCE_S} s) -- only a person may drive on the "
                                  "fallback", driver)
                with motion_lock:
                    state["verb_active"] = True
                    # 3.454: as the direct verb below, of the body this drives.
                    baseline = VERB_STOP_BASELINE.set(getattr(robot.inner, "stop_count", 0))
                    try:
                        # 3.456: and as there, a level latched while this waited.
                        refused = (battery_refusal(driver, action=req.action)
                                   or overtaken_refusal(driver, req.action))
                        if refused:
                            return refused
                        result = fallback_safety.check_and_execute(
                            req.action, speed=req.speed, duration=req.duration, angle=req.angle,
                            cap_m_s=cap
                        )
                    finally:
                        VERB_STOP_BASELINE.reset(baseline)
                        state["verb_active"] = False
                        state["last_command_at"] = time.monotonic()
                result = {**result, "via": "direct-fallback"} if isinstance(result, dict) else result
            elif by_velocity:
                # R4, `drive: ros`: the verb is a stream of twists that the ROS
                # chain turns back into POST /wheels -- which needs
                # motion_lock, as does the wheel loop that moves the robot.
                # Holding it here would deadlock the verb against its own
                # motion, so it is not held; MockRobot's reads are safe
                # alongside the wheel loop, and M4 above already decided who
                # may drive.
                # A verb allowed to drive lifts the stop's goal hold, as it
                # lifts RosDriveRobot's own stop hold: under this drive its
                # twists come back as `ros` wheel posts. Under the lock and
                # only if no stop came since it arrived, and for the verb's
                # length only (3.84). The ending loop keeps cancelling.
                # The stop count first, as for a direct verb below (3.84).
                stops0, drives0 = getattr(robot, "stop_count", 0), robot.wheel_drives
                baseline = VERB_STOP_BASELINE.set(stops0)
                # 3.137: read again at execution, after the baseline: a level
                # latched after this stops the robot, which ends the verb.
                refused = battery_refusal(driver, action=req.action)
                if refused:
                    VERB_STOP_BASELINE.reset(baseline)
                    return refused
                # A verb a Stop overtook after arbitration would have its
                # twists held at zero: it is not run, and says so.
                why, latch = lift_hold_for_verb(driver, stops)
                if why is not None:
                    VERB_STOP_BASELINE.reset(baseline)
                    if why == PERSON_STOP:
                        return person_stop_refusal(driver, latch)
                    return refuse(STOPPED, f"a stop was pressed after this {req.action} "
                                  "was sent; it was not carried out", driver)
                person = driver_priority(driver) >= DRIVER_MANUAL
                if person:
                    with person_verbs_lock:
                        person_verbs["n"] += 1      # 3.250: its twists go uncapped
                try:
                    with robot.driving_as(driver):
                        result = safety.check_and_execute(
                            req.action, speed=req.speed, duration=req.duration, angle=req.angle,
                            line_up=line_up_for(req.action, driver),
                            legs=legs_for(req.action, driver), cap_m_s=cap,
                            arrived_at=arrived_at,
                        )
                    if (isinstance(result, dict) and result.get("superseded")
                            and state["driver"] != driver):
                        # 3.76 T1: cut off by another driver's verb -- the
                        # take-over drive: direct makes by queueing. Not a
                        # move the caller made. (Cut off by a stop, it reads
                        # as done, as drive: direct's "stopped" verb does.)
                        return refuse("preempted",
                                      f"{state['driver']} took over -- {driver}'s "
                                      f"{req.action} was cut off", driver)
                    unmoved = ended_unmoved(req.action, driver, result, stops0, drives0)
                    if unmoved:
                        return unmoved
                except WheelFeedbackLost:
                    # 3.76 A5: a RuntimeError too, but the wheels' fault, not
                    # the bridge's -- answered no_feedback below. Lost mid-
                    # verb, the last twist is still in ROS: stop directly.
                    robot.stop()
                    raise
                except (httpx.HTTPError, RuntimeError) as e:
                    # The ROS side is unreachable. Stop directly -- the stop
                    # does not go through ROS -- and say why, by name.
                    robot.stop()
                    return refuse("ros_unavailable", f"drive: ros, and the bridge failed: {e}", driver)
                finally:
                    if person:
                        with person_verbs_lock:
                            person_verbs["n"] -= 1
                    VERB_STOP_BASELINE.reset(baseline)
                    rehold_after_verb(stops)
            else:
                with motion_lock:
                    # 3.84: read again at execution (see lift_hold_for_verb),
                    # the robot's stop count first: a person's Stop latches
                    # before its robot.stop(), so a Stop after this read moves
                    # the count past the baseline the verb is given.
                    # verb_active first: the watchdog skips a busy verb, and
                    # its stop must not land between the baseline and the move.
                    state["verb_active"] = True
                    baseline = VERB_STOP_BASELINE.set(getattr(robot, "stop_count", 0))
                    try:
                        refused = (person_stop_refusal(driver, autonomy_latch())
                                   or battery_refusal(driver, action=req.action)
                                   or overtaken_refusal(driver, req.action))      # 3.454
                        if refused:
                            return refused
                        result = safety.check_and_execute(
                            req.action, speed=req.speed, duration=req.duration, angle=req.angle,
                            line_up=line_up_for(req.action, driver),
                            legs=legs_for(req.action, driver), cap_m_s=cap,
                            arrived_at=arrived_at,
                        )
                    finally:
                        VERB_STOP_BASELINE.reset(baseline)
                        state["verb_active"] = False
                        # The verb's end is the brain's last word, not its start.
                        state["last_command_at"] = time.monotonic()
            out = {"executed": True, "result": result, "driver": driver}
            if cap is not None and req.action in ("FORWARD", "REVERSE"):
                ran, ran_s = cap_verb(req.speed, req.duration, cap,
                                      2.0 * safety.geometry.step_m)
                if ran != req.speed:
                    out["speed_cap"] = {"cap_m_s": cap, "asked_speed": req.speed,
                                        "ran_speed": ran, "ran_duration_s": round(ran_s, 3),
                                        "shortened": ran * ran_s < req.speed * req.duration - 1e-9}
            return out
        except SafetyViolation as e:
            return refuse("safety_distance", str(e), driver)
        except WheelFeedbackLost as e:
            # 3.34: the body cannot measure its wheels, so it will not move
            # them. Not a veto to steer around: RemoteRobot ends the mission.
            return refuse("no_feedback", str(e), driver)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post(prefix + "/wheels", dependencies=[Depends(require_secret)])
    @demo_watch("wheels")
    def set_wheels(req: WheelsRequest, x_driver: str = Header(default="")):
        """A STANDING wheel-velocity command -- phase R2b, what
        `picar_sim_hardware.write()` sends at R4.

        Arbitrated exactly like `/action` (M4, plus one autonomous writer at a
        time), vetted by `SafetyController.vet_wheel_velocity()` -- forward
        against the path clearance, reverse against the lidar's rear beams,
        rotation never -- and then held: `wheel_loop()` re-vets it every
        period as the room changes, and the watchdog zeroes it on silence.
        A backend with no motors answers `unsupported`, never a silent no-op.
        """
        now = time.monotonic()
        driver = (x_driver or "").strip() or DRIVER_UNKNOWN
        route_poll()
        if tilt_guard.state == TILT_BACKING:
            # 3.247: the back-off owns the wheels while it runs (the wheel
            # loop drives it); another writer's command would cut it short.
            # ROS's actuator posts at 20 Hz: answered, not logged each time.
            detail = "the tilt guard is backing the robot away from an edge"
            if driver == DRIVER_ROS:
                if by_velocity:
                    # Still proof the plugin is alive (ros_up), as for a dead bridge.
                    state["last_command_at"] = now
                    state["wheel_posts"] += 1
                    state["last_ros_post_at"] = now
                return {"executed": False, "reason": "tilt", "detail": detail}
            return refuse("tilt", detail, driver)
        if by_velocity:
            # R4, `drive: ros`: this is the ACTUATOR's route, and the ROS
            # container is its only writer. The people and programs that
            # drive reach the wheels THROUGH it -- /action is where M4 decides
            # between them -- so it is not arbitrated against them, and it does
            # not take authority from them. It still feeds the watchdog: if
            # the container dies, these posts stop and the wheels stop.
            if driver != DRIVER_ROS:
                return refuse("not_the_actuator",
                              f"drive: ros -- only '{DRIVER_ROS}' writes the wheels; "
                              f"{driver} drives through /action", driver)
            state["last_command_at"] = now
            state["wheel_posts"] += 1
            state["last_ros_post_at"] = now
            bridge_up = getattr(robot, "bridge_up", None)
            if bridge_up is not None and not bridge_up():
                # The bridge is dead and the plugin is not (spec review 3,
                # V8): a person is driving the fallback, so ROS's actuator
                # must not stay a second writer. The post still proves the
                # plugin alive (stamped above); it moves nothing.
                # Answered directly, not through refuse(): the plugin posts at
                # 20 Hz, and logging each would bury the log.
                return {"executed": False, "reason": "ros_unavailable",
                        "detail": "the bridge is down -- ROS's wheel commands are not "
                                  "applied while a person drives the fallback"}
            if goal_stop["hold"] or ros_battery_hold():
                # 3.137: at Power-off nothing drives, and during a check at
                # rest nav2's goal is held still too (a person's verb with it,
                # for that moment). (At Reserve these posts carry only a
                # person's slow verbs: goals are ended and refused.)
                req = WheelsRequest(left_rad_s=0.0, right_rad_s=0.0)
        else:
            if driver == DRIVER_ROS and (goal_stop["hold"]
                                         or battery_refusal(driver, record=False)):
                # nav2 still driving a goal a stop is ending: a zero command.
                # 3.137: or the battery ladder refuses autonomy.
                req = WheelsRequest(left_rad_s=0.0, right_rad_s=0.0)
            elif not is_autonomy(driver) and (req.left_rad_s or req.right_rad_s):
                # 3.137, 3.170, 3.171: a person or a local brain; the brain's
                # own refusal is below, with its latch.
                refused = battery_refusal(driver) or overtaken_refusal(driver, "wheel command")
                if refused:
                    return refused
                newer = (driver_priority(driver) == DRIVER_MANUAL
                         and person_wheels_take_over(driver, now))   # 3.335.C: 3.97 for /wheels
                refused = overtaken_refusal(driver, "wheel command")    # 3.454: a STOP in that wait
                if refused:
                    return refused
                if newer:
                    return {"executed": True, "driver": driver, "ignored": True,
                            "detail": "a newer command from this driver arrived while "
                                      "this one waited on the bridge"}
                if driver_priority(driver) == DRIVER_MANUAL and ladder.level == RESERVE:
                    # A person drives on at Reserve, slowly (the user's call).
                    k = battery_cfg["reserve_speed"] / 100.0
                    req = WheelsRequest(left_rad_s=req.left_rad_s * k,
                                        right_rad_s=req.right_rad_s * k)
            if req.left_rad_s == 0 and req.right_rad_s == 0:
                # A ZERO command is not driving, so it never takes or refreshes
                # authority. Found live 2026-09-26: the ROS container, left
                # running beside a `drive: direct` server, posts zeros every
                # cycle as its heartbeat; each post claimed the autonomous slot
                # and a brain mission ended `preempted` on its first step. It
                # stops the wheels only for the driver that holds them; from
                # anyone else it is a no-op, so it cannot cut off their move.
                if driver_priority(driver) == DRIVER_MANUAL:
                    person_wheels_release(driver)          # 3.335.C: a release ends the stream
                if authority_holder(now) != driver:
                    return {"executed": True, "driver": driver, "ignored": True,
                            "detail": "zero command from a driver not holding the robot"}
                with motion_lock:
                    robot.set_wheel_velocity(0.0, 0.0)
                return {"executed": True, "driver": driver,
                        "applied": {"left_rad_s": 0.0, "right_rad_s": 0.0}, "clamped": None}
            stamp0 = state["driver_at"]
            refused = is_autonomy(driver) and (person_stop_refusal(driver, autonomy_latch())
                                               or battery_refusal(driver))
            if refused:
                return lapse_refused_claim(driver, refused, stamp0)   # 3.76 K1
            refused = arbitrate(driver, now)
            if refused:
                return refused
            state["last_command_at"] = now
            state["driver"] = driver
            state["driver_at"] = now
            if driver_priority(driver) == DRIVER_AUTONOMOUS:
                state["autonomous_at"] = now
            with goal_gen_lock:
                mission_moved(driver, now)      # 3.164
        brain = is_autonomy(driver)
        with motion_lock:
            # 3.84: the stop count before the latch, read at execution; a
            # stop after this (/stop never takes motion_lock) may land
            # between the vet and the write, and this command must not
            # overwrite its zero (the race wheel_loop guards, 3.76 A2).
            stops0 = getattr(robot, "stop_count", 0)
            refused = brain and (person_stop_refusal(driver, autonomy_latch())
                                 or battery_refusal(driver))
            if refused:
                return lapse_refused_claim(driver, refused, now)
            # 3.171: a level latched since the arrival check moves nothing.
            # 3.454: nor does one a person's STOP overtook, wherever it waited.
            refused = (not brain and driver != DRIVER_ROS and (req.left_rad_s or req.right_rad_s)
                       and (battery_refusal(driver) or overtaken_refusal(driver, "wheel command")))
            if refused:
                return refused
            if driver == DRIVER_ROS and (ros_battery_hold() if by_velocity
                                         else battery_refusal(driver, record=False)):
                req = WheelsRequest(left_rad_s=0.0, right_rad_s=0.0)   # 3.137, at execution
            def feedback_lost(e: WheelFeedbackLost) -> dict:
                if driver == DRIVER_ROS:
                    # The plugin posts at 20 Hz: answered, not logged each time
                    # (as for a dead bridge above).
                    return {"executed": False, "reason": "no_feedback", "detail": str(e)}
                return refuse("no_feedback", str(e), driver)

            try:
                left, right, reason = safety.vet_wheel_velocity(req.left_rad_s, req.right_rad_s)
            except WheelFeedbackLost as e:
                # 3.265: a body with no wheel state cannot be vetted -- refused,
                # and the wheels commanded to zero, which a body with no motors
                # refuses in turn (`unsupported`, as before). Only the vet's own
                # refusal is caught here: anything else it raises stays an error.
                try:
                    robot.set_wheel_velocity(0.0, 0.0)
                except NotImplementedError as missing:
                    return refuse("unsupported", str(missing), driver)
                return feedback_lost(e)
            if left or right:
                mark_moving()
            try:
                robot.set_wheel_velocity(left, right)
                if not by_velocity and getattr(robot, "stop_count", 0) != stops0:
                    robot.set_wheel_velocity(0.0, 0.0)
                    stopped = ((brain and person_stop_refusal(driver, autonomy_latch()))
                               or refuse(STOPPED, landed_on_wheels(driver, stops0), driver))
                    return lapse_refused_claim(driver, stopped, now) if brain else stopped
            except NotImplementedError as e:
                return refuse("unsupported", str(e), driver)
            except WheelFeedbackLost as e:
                return feedback_lost(e)
            # Fed only once the command was applied, so a wedge is never
            # counted on a post that then failed and marked nothing.
            wedged = driver == DRIVER_ROS and wedge.wheel(now, req.left_rad_s,
                                                          req.right_rad_s, reason)
        if reason:
            refuse("safety_distance", reason, driver, halted=not (left or right))
        if wedged:
            threading.Thread(target=mark_wedge, daemon=True, name="keepout").start()
        return {"executed": True, "driver": driver,
                "applied": {"left_rad_s": left, "right_rad_s": right},
                "clamped": reason}

    @app.post(prefix + "/stop", dependencies=[Depends(require_secret)])
    @demo_watch("stop")
    def stop(x_driver: str = Header(default=""), x_stop_tap: str = Header(default=""),
             x_stop_ends: str = Header(default="")):
        """Always allowed, from anyone, and it neither claims authority nor
        releases it -- phase M4.

        3.399.R: `x-stop-tap` is the id of the tap this Stop is (`none`: no
        person's tap), which decides how it is counted, and whether it holds
        schedules past the next start (3.448.B: `none` does not). `x-stop-ends:
        search`: the same tap also goes to the brain's `/mission/stop`.
        Neither ever changes the stop itself.

        Top of the order in AGENT-HARNESS.md, and the one command that must
        never be arbitrated: a stop that could be refused because someone
        else is driving is not a stop. It does not claim authority either,
        because stopping is not a bid to drive; the holder keeps its claim
        and keeps it only as long as it keeps commanding, exactly as
        before.

        **A stop also ENDS a nav2 goal** (handoff 2026-10-02 1b, decided by
        the user): otherwise nav2 keeps its goal and drives again the moment
        the stop hold ends. The cancel runs on a background thread AFTER
        `robot.stop()`, so the stop never waits on ROS; a person re-sends a
        goal to resume.

        **Except an autonomous stop** (spec review 3, V1; decided by the
        user 2026-10-03): a stop from an autonomous driver other than `ros`
        -- the brain -- zeroes the wheels and spares the goal. While a goal
        holds the robot the brain cannot drive (3.23), so its stop can only
        be a loser's teardown: `MissionRunner` stops the robot on its way
        out of a mission the goal preempted, and that stop used to cancel
        the very goal that won."""
        state["last_command_at"] = time.monotonic()
        driver = (x_driver or "").strip() or DRIVER_UNKNOWN
        ends_goal = hasattr(world_model, "cancel_goal") and not is_autonomy(driver)
        gen = None
        with goal_gen_lock:
            if driver_priority(driver) == DRIVER_MANUAL:
                # 3.84: a PERSON's Stop (the D-pad, teleop's operator, anyone
                # unnamed) is the last word over autonomy: latched before the
                # wheels stop, and read again as each brain command executes,
                # so one arbitrated before it does not move after it; lifted
                # only when a mission starts (POST /autonomy/resume).
                was = goal_stop["autonomy_stopped"]
                goal_stop["autonomy_stopped"] = {"by": driver, "at": time.monotonic(),
                                                 # The first Stop is the one that ended the search.
                                                 "search": (was["search"] if was and "search" in was
                                                            else x_stop_ends == "search")}
                stop_marks.count_stop(clean_tap(x_stop_tap))
                if clean_tap(x_stop_tap) != NO_TAP and not isinstance(x_stop_tap, _ShutDownTap):
                    stop_owed.set()         # 3.448.B: a flag; its thread does the disk
                # 3.164: why it stopped, and a mission a person ended is no hang.
                state["last_stop_reason"] = {"reason": PERSON_STOP,
                                             "detail": f"{driver} pressed Stop",
                                             "driver": driver, "at": time.monotonic()}
                if state["mission"]:
                    state["mission"]["open"] = False
                # 3.454: what the server had before this STOP moves nothing after
                # it. A STOP from no request (a shutdown signal's) is after all.
                number = REQUEST_NO.get()
                goal_stop["halted"] = max(goal_stop["halted"],
                                          next(_arrivals) if number is None else number)
            elif state["mission"] and state["mission"]["by"] == driver:
                state["mission"]["stopped_at"] = time.monotonic()   # 3.164
            if driver_priority(driver) == DRIVER_MANUAL:
                # ...and the brain lets go now (3.76 K1): a brain waiting on a
                # cloud call, or whose tick died, sends nothing that could
                # lapse its claim, which held the slot for the watchdog's
                # timeout. A verb still running keeps it until it ends.
                with verbs_lock:
                    if is_autonomy(state["driver"]) and not state["verbs_running"]:
                        state["driver_at"] = 0.0
            if ends_goal:
                # Counted with the latch, before the wheels stop (3.76 K1): a
                # goal taking the lock after this is stale, whoever sent it --
                # counted after robot.stop(), one in between was accepted (a
                # brain goal under the latch, a tap the Stop then cancelled).
                gen = _count_goal_end()
            mark = stop_marks.mark()
        if driver_priority(driver) == DRIVER_MANUAL:
            # 3.247: a person's Stop ends the tilt guard's back-off: it holds.
            tilt_guard.stop_backoff(f"{driver} pressed Stop during the back-off")
        try:
            result = robot.stop()
        finally:
            if gen is not None:
                # Even if robot.stop() raised (3.76 K1): the goal still ends.
                _start_goal_end(gen)
        return {"executed": True, "result": result, "driver": driver, "stop_mark": mark}

    @app.post(prefix + "/lights", dependencies=[Depends(require_secret)])
    def lights(req: LightsRequest):
        """3.252.D: the front lights (`base` IO4, `head` IO5; 0-255). From
        any driver, with no rank and no authority claimed: a light moves
        nothing. It does not count as a command for the watchdog either.
        On the motor board's web route a stop submitted after it still
        reaches the board first (board_http.py's order, DL2). A body with
        no lights answers `no_lights`, 200."""
        return robot.set_lights(req.base, req.head)

    @app.post(prefix + "/sound", dependencies=[Depends(require_secret)])
    def sound(req: SoundRequest):
        """3.252.D: play one bundled sound and return at once (the player
        is a subprocess). `busy` while one plays (dropped, never queued);
        `no_audio` with ROBOT_AUDIO unset or no player. 3.252.J: `say`
        speaks an event's line the same way (`no_audio` with ROBOT_SPEECH
        unset); a chirp playing is cut short for it. Any driver, no rank:
        a sound moves nothing, and it is no command for the watchdog."""
        if req.say is not None:
            return audio.say(req.say, req.target)
        return audio.play(req.sound)

    @app.get(prefix + "/sound", dependencies=[Depends(require_secret)])
    def sound_now():
        """3.252.J: what plays now (`id` as `POST /sound` answered it, or
        None), for the brain's wait on the start line. Cheap: no /health."""
        return audio.now_playing()

    @app.post(prefix + "/safety/tilt/clear", dependencies=[Depends(require_secret)])
    def tilt_clear(x_driver: str = Header(default="")):
        """3.247: a person clears the tilt guard after a trip (the twin's
        Clear). Only a person: autonomy cannot see the edge it stopped at."""
        driver = (x_driver or "").strip() or DRIVER_UNKNOWN
        if driver_priority(driver) != DRIVER_MANUAL:
            raise HTTPException(status_code=403,
                                detail="tilt_clear_not_a_person: only a person may clear it")
        trip = tilt_guard.last_trip
        out = tilt_guard.clear()
        if out["cleared"]:
            logger.warning(f"tilt guard cleared by {driver} (was {out['was']})")
            # 3.373.I: the clear took; its record can no longer fail it.
            try:
                held_s = tilt_guard._clock() - trip["at"]
                held_s = round(max(0.0, held_s), 1) if math.isfinite(held_s) else None
            except Exception:  # noqa: BLE001 -- no trip, or its time unknown
                held_s = None
            mission_files.tilt_clear(driver, held_s)
        return finite_answer("/safety/tilt/clear", {**out, "tilt": tilt_guard.status()})

    @app.post(prefix + "/power/shutdown", dependencies=[Depends(require_shutdown_secret)])
    def power_shutdown(x_driver: str = Header(default="")):
        """3.170: a person's clean shutdown, before the Rover's power button
        (which stays a hard cut). A person's Stop, then 3.137's `power_off()`.

        Exactly once: a second tap or a retry answers the same run's state,
        `started: false`. The phone reads the rest from `GET /battery`'s
        `ladder.request`."""
        driver = (x_driver or "").strip() or DRIVER_UNKNOWN
        if driver_priority(driver) != DRIVER_MANUAL:
            raise HTTPException(status_code=403, detail="shutdown_not_a_person: only a person may ask")
        with poweroff_lock:
            # 3.268: in a shutdown signal's window the server is exiting; a
            # power-off begun now would be cut off part-way. Refused by name
            # (the twin shows a 4xx and clears its banner; review).
            if batt["requested"] is not None and batt["requested"]["by"] == DRIVER_SHUTDOWN:
                raise HTTPException(status_code=409, detail=(
                    "server_restarting: the robot server is shutting down -- ask again "
                    "once it is back"))
            first = batt["requested"] is None
            if first:
                # Before the Stop: nothing a person sends may move after it.
                batt["requested"] = {"by": driver, "at": time.monotonic()}
        if first:
            try:
                stop(x_driver=driver, x_stop_tap=SHUT_DOWN_TAP, x_stop_ends="")
            except Exception as e:  # noqa: BLE001 -- as in power_off, which stops the wheels again
                logger.warning(f"shutdown: the Stop raised: {e}")
            threading.Thread(target=power_off, daemon=True, name="battery-poweroff").start()
        return {"started": first, "request": shutdown_request()}

    def hold_nav2(why: Optional[str] = None, verbs_too: bool = True) -> None:
        """Under goal_gen_lock: nav2's wheel posts held at zero. `why` is one
        word for /health; None keeps the last. Not `verbs_too`: a verb that
        lifted the hold for its own twists (3.84) runs on, and its end sets it."""
        goal_stop["why"] = why or goal_stop["why"]
        lifted = goal_stop["lifted"]
        if not verbs_too and lifted["count"] and lifted["stops"] == goal_stop["stops"]:
            return
        if not goal_stop["hold"]:
            goal_stop["held_at"] = time.monotonic()
        goal_stop["hold"] = True

    def nav2_hold_status() -> dict:
        """3.452.B (M152): is nav2 held for a goal that is being ended, why and
        for how long. The battery's own hold is in the battery block."""
        with goal_gen_lock:
            held = goal_stop["hold"]
            return {"held": held, "why": goal_stop["why"] if held else None,
                    "held_s": round(time.monotonic() - goal_stop["held_at"], 1) if held else None}

    def _count_goal_end(why: str = "stop") -> int:
        """Under goal_gen_lock: a stop counted, the hold set, and a new
        generation of the goal-ending loop (superseding any older one)."""
        goal_stop["stops"] += 1
        _end_goal_unstopped(why)
        goal_stop["counted"] = goal_stop["gen"]     # 3.335.C: this loop counted a stop
        return goal_stop["gen"]

    def _start_goal_end(gen: int) -> None:
        threading.Thread(target=_end_goal_after_stop, args=(gen,), daemon=True,
                         name="stop-end-goal").start()

    def _end_goal_unstopped(why: str, verbs_too: bool = True) -> int:
        """Under goal_gen_lock: the goal ended as a Stop ends it (the hold set,
        a new generation for the goal-ending loop), with no stop counted."""
        goal_stop["gen"] += 1
        hold_nav2(why, verbs_too)
        goal_stop["ending"] = goal_stop["gen"]
        goal_stop["known"] = None       # 3.452.B: that goal is over, never spared
        return goal_stop["gen"]

    def _count_lapse(owner: str, quiet: float, now: float) -> None:
        """Under goal_gen_lock: `owner` fell silent with a goal of its own.
        Counted, and autonomy latched out unless a person's Stop already has."""
        lease["lapses"] += 1
        lease["last_lapse"] = {"owner": owner, "at": now, "quiet_s": round(quiet, 3)}
        if goal_stop["autonomy_stopped"] is None:
            goal_stop["autonomy_stopped"] = {"by": owner, "at": now, "lapsed": True,
                                             "quiet_s": round(quiet, 3)}
        if state["watchdog_trip"] is None:     # 3.164
            state["watchdog_trip"] = {"how": "lease", "driver": owner,
                                      "quiet_s": round(quiet, 3), "at": now}

    def of_an_earlier_mission(beat: float) -> bool:
        """3.452, under goal_gen_lock: a mission has opened since this lease's
        last beat, so its silence is a dead brain's, not the new mission's:
        its goal is ended or refused, and autonomy is not latched out."""
        m = state["mission"]
        return bool(m and m["open"] and beat < m["opened_at"])

    def lease_lapsed(now: float):
        """3.145: end the leased goal if its navigator fell silent past
        `watchdog_timeout_s` (a release ends it in its own request, 3.452).
        Returns (owner, the generation for the goal-ending loop, seconds
        silent, whether it LAPSED), else None. A lapse latches autonomy out,
        unless a person's Stop already has, and is counted; the silence of an
        earlier mission's brain does neither.

        The goal is ended as a Stop ends it -- the hold set now, a new
        generation for the loop that cancels it -- but no stop is counted:
        a person's command in flight is not "overtaken" by a brain's death.
        A lease whose goal a stop, a person's move or another goal has since
        replaced is dropped: that generation is no longer the brain's goal."""
        with goal_gen_lock:
            owner = lease["owner"]
            if owner is None:
                return None
            if lease["gen"] != goal_stop["gen"]:
                lease["owner"] = None
                return None
            heard = max(lease["beats"].get((owner, lease["id"]), 0.0), lease["since"])
            quiet = now - heard
            if quiet <= watchdog_timeout:
                return None
            lapsed = not of_an_earlier_mission(lease["beats"].get((owner, lease["id"]), heard))
            lease["owner"] = None
            if lapsed:
                _count_lapse(owner, quiet, now)
            gen = _end_goal_unstopped("lapse")
        return owner, gen, quiet, lapsed

    def lease_status() -> dict:
        with goal_gen_lock:
            return {"owner": lease["owner"], "lapses": lease["lapses"],
                    "last_lapse": lease["last_lapse"], "lease_s": watchdog_timeout}

    def aged(record):
        """A record for /health: its age beside its monotonic `at`."""
        return {**record, "seconds_ago": round(time.monotonic() - record["at"], 2)} if record else None

    def watchdog_status() -> dict:
        """3.164: whether a mission is live, the watchdog's last firing, and
        the last hang it caught (kept until the next mission's Start)."""
        with goal_gen_lock:
            return {"mission_live": mission_live(), "last_fired": aged(state["last_fired"]),
                    "trip": aged(state["watchdog_trip"]), "trip_after_s": trip_after_s}

    def begin_goal_end(now: float, driver: Optional[str] = None) -> Optional[int]:
        """3.97: end a nav2 goal for a person's move -- a Stop's goal-ending
        loop (re-cancels until nav2 reports it over; `ros` wheel posts held
        at zero meanwhile and lifted for a verb's length, 3.84) without its
        latch or its `robot.stop()`. Only while a goal is pending or active:
        a move with no goal counts no stop, so it never refuses a goal or
        verb sent alongside it. That is one bridge read on a person's move
        (new with 3.97; arbitration reads the goal only for the brain), so
        it is skipped under `drive: ros` while the ROS stack is down, where
        a hung bridge would hold the person's fallback move for its timeout.
        Any move counts, even one the safety layer then refuses: a person's
        press is the take-over. Returns the loop's generation, None when no
        loop was started (3.324: a shutdown waits for it). 3.454: nor does a
        `driver`'s move that a STOP overtook during the read, or it would end
        a goal sent after that STOP. 3.456: a `driver`'s move leaves its number
        first, ROS up or down, for a goal that no read shows yet."""
        if driver is not None:
            with goal_gen_lock:
                person_moved()
        if not hasattr(world_model, "cancel_goal") or (by_velocity and not ros_up(now)):
            return None
        if goal_in_progress() is None:
            return None
        with goal_gen_lock:
            if driver is not None and overtaken(driver):
                return None
            gen = _count_goal_end("move")
        _start_goal_end(gen)
        return gen

    # 3.335.C: a person's `/wheels` streams (3.219's held press, the
    # joystick), keyed by driver: a count of their posts, their last non-zero
    # post, whether a zero ended the stream, the goal-ending stops and goal
    # generation the stream has seen, whether a goal read is out, and when a
    # failed read is next retried.
    person_wheels: dict = {}
    PERSON_WHEELS_FORGET_S = 60.0
    PERSON_WHEELS_RETRY_MAX_S = 30.0

    def person_wheels_release(driver: str) -> None:
        """3.335.C: a person's zero ends their stream. The entry is kept, not
        dropped, so a read still out stays the only one and the post that
        made it learns it was overtaken."""
        with goal_gen_lock:
            entry = person_wheels.get(driver)
            if entry is not None:
                entry["seq"] += 1
                entry["ended"] = True

    def person_wheels_take_over(driver: str, now: float) -> bool:
        """3.335.C: 3.97 for `/wheels`. A person's non-zero wheel command
        ends a nav2 goal, as their verb does, so nav2 never drives on once
        they let go. Called in the request, after the battery ladder's
        refusal and before arbitration, as `/action` calls `begin_goal_end()`:
        a press the safety layer then refuses still counts, and the count
        lands before the person's next command reads `stops` (3.97's ordering).

        Not on every post: the goal read is a bridge request, and a held
        press re-posts every 250 ms (the joystick up to 10 a second). A read
        is due once per press, as `/action` reads once per verb: on the first
        non-zero post of a stream (the driver's first, after a zero from
        them, or after a silence longer than `watchdog_timeout_s`). Within a
        stream it is due again after a goal-ending stop or an accepted goal
        (`stops`, `gen`: a goal sent mid-stream, the person's own tap too, is
        ended by their next non-zero post, as a verb after a tap ends the
        tap's goal), and after a read that FAILED (`read_goal()` tells it
        from "no goal"), at `retry_at`: the wait is counted from the read's
        end and doubles from `watchdog_timeout_s` to
        `PERSON_WHEELS_RETRY_MAX_S`, so a hung bridge stalls a held press
        rarely. One read per driver at a time (`reading`, set under the lock
        before it): the driver's posts meanwhile go on without one.

        One read: a goal found is counted and its loop started here, as
        `/stop` does and as `begin_goal_end()` does for a verb, unless the
        loop that owns the current generation already counted a stop (a
        Stop, or another person's press, while nav2 still reports the goal
        it is cancelling: counting again would make every person's stream
        read and count in turn). A lease's lapse counts no stop, so a press
        during its loop still counts (a person's press overtakes commands in
        flight, 3.97). With a goal found the stream's mark is the counters as
        they stand; with none it stays the one taken BEFORE the read, so a
        goal accepted during the read is read again by the next post. A world without
        `cancel_goal` is never read. Every post leaves its number (3.456), for
        a goal that has not landed and that no read shows. As with `/action`, under `drive: direct`
        a hung bridge holds the post that reads for the client's timeout
        (the watchdog stops the wheels meanwhile).

        Returns True when a newer post from the driver (a zero included)
        arrived while this one waited on the bridge: the caller drops this
        older command rather than drive on it after the newer one."""
        if not hasattr(world_model, "cancel_goal"):
            return False
        with goal_gen_lock:
            person_moved()
            mark = (goal_stop["stops"], goal_stop["gen"])
            entry = person_wheels.get(driver)
            fresh = (entry is None or entry["ended"]
                     or now - entry["post_at"] > watchdog_timeout)
            if entry is None:
                for d in [d for d, e in person_wheels.items()
                          if now - e["post_at"] > PERSON_WHEELS_FORGET_S and not e["reading"]]:
                    del person_wheels[d]
                entry = {"seq": 0, "post_at": now, "ended": False, "mark": None,
                         "reading": False, "newest": 0, "retry_at": None, "retry_s": watchdog_timeout}
                person_wheels[driver] = entry
            entry["seq"] += 1
            seq = entry["seq"]
            entry["post_at"] = now
            entry["ended"] = False
            entry["newest"] = max(entry["newest"], REQUEST_NO.get() or 0)    # 3.454
            if entry["reading"]:
                return False
            due = (fresh or entry["mark"] != mark
                   or (entry["retry_at"] is not None and now >= entry["retry_at"]))
            if not due:
                return False
            entry["reading"] = True
        readable, goal, gen = False, None, None
        try:
            readable, goal = read_goal()
        finally:
            with goal_gen_lock:
                # Owned while that loop still reads and cancels. Once it has
                # seen its goal over (`over`), even during this read, it only
                # settles and never cancels again, so the goal this read
                # found gets a loop of its own (the answer may be the older
                # goal; ending it twice is the safe side).
                owned = (goal_stop["ending"] == goal_stop["gen"]
                         and goal_stop["counted"] == goal_stop["gen"]
                         and goal_stop["over"] != goal_stop["gen"])
                # 3.454: a post that a STOP overtook during the read ends no
                # goal, which may be one sent since, and leaves the read due.
                # But the driver's posts meanwhile made no read: this one
                # speaks for the newest, if that is after the STOP and the goal.
                late = (overtaken(driver)
                        and entry["newest"] <= max(goal_stop["halted"], goal_stop["goal_no"]))
                if goal is not None and not owned and not late:
                    gen = _count_goal_end("move")
                if late:
                    entry["mark"] = None
                elif goal is not None:
                    entry["mark"] = (goal_stop["stops"], goal_stop["gen"])
                else:
                    entry["mark"] = mark
                entry["reading"] = False
                # A silence counts from when this post went on, not from
                # when its read began.
                entry["post_at"] = max(entry["post_at"], time.monotonic())
                if readable:
                    entry["retry_at"], entry["retry_s"] = None, watchdog_timeout
                else:
                    entry["retry_at"] = time.monotonic() + entry["retry_s"]
                    entry["retry_s"] = min(entry["retry_s"] * 2, PERSON_WHEELS_RETRY_MAX_S)
                superseded = entry["seq"] != seq
            if gen is not None:
                _start_goal_end(gen)
        return superseded

    @app.post(prefix + "/autonomy/resume", dependencies=[Depends(require_secret)])
    def autonomy_resume(req: Optional[ResumeRequest] = None, x_driver: str = Header(default="")):
        """Lift a person's Stop's latch (3.84). Called by the brain when a
        mission STARTS -- a person pressed Start -- and by nothing else: a
        person's own verbs and goals are never refused by the latch, and a
        mission the Stop interrupted must end, not resume when the person
        next drives. 3.163.B: `{"lift": false}` (a schedule's start) lifts
        nothing: under a latch it opens no mission and says so, in the same
        locked step as the read, so a Stop pressed just before is kept.
        3.448.B: nor with a person's Stop still owed (robot/stop_owed.py).

        3.399.R: a start's mark is checked in that same step. A Stop its page
        did not know of at the tap, a mark of an earlier run, a voided start,
        or no mark under a person's Stop: `refused` says which, with the mark
        as it is now, and nothing else changes."""
        driver = (x_driver or "").strip() or DRIVER_UNKNOWN
        if batt["requested"]:      # 3.170: a Start cannot undo a shutdown's Stop
            return {"resumed": False, "driver": driver, "stopped_by": None, "mission_id": None}
        req = req or ResumeRequest()
        mission_id = None
        with goal_gen_lock:
            was = goal_stop["autonomy_stopped"]
            seen = stop_marks.record(req.start_id)
            if seen and not seen["undone"]:
                return seen["answer"]           # the same request, delivered twice
            why = (VOIDED if seen
                   # 3.448.B: or a Stop that a dead brain's start had lifted, or
                   # from before this server's own start.
                   else PERSON_STOP if not req.lift and (was is not None or stop_owed.owed)
                   else stop_marks.refusal(req.mark, req.stops) if req.mark
                   else NO_MARK if was is not None and not was.get("lapsed")
                   else None)
            if why:
                answer = {"resumed": False, "driver": driver,
                          "stopped_by": (was["by"] if was is not None
                                         else EARLIER_STOP if why == PERSON_STOP else None),
                          "mission_id": None, "refused": why, "stop_mark": stop_marks.mark()}
            else:                           # the lift, in the check's own hold of the lock
                goal_stop["autonomy_stopped"] = None
                # 3.145: what a relatch for a start that then fails puts back,
                # a lapse as a lapse (not as a person's Stop by `brain`).
                goal_stop["resumed_from"] = was
                if is_autonomy(driver):     # 3.164: a Start: the last trip was the last mission's
                    state["mission_starts"] += 1
                    mission_id = state["mission_starts"]
                    # Y18 (3.309): this Start's counter joined to the brain's
                    # mission ID -- this request's own `x-mission-id`, never one
                    # heard earlier -- kept for the close, and stamped on the
                    # server's background lines until then (none sent: none).
                    trace = request_mission_id()
                    set_mission_id(trace)
                    mission_files.mission_opened()       # 3.373.B
                    state["mission"] = {"by": driver, "open": True, "moved_at": None,
                                        "opened_at": time.monotonic(), "stopped_at": None, "heard_at": 0.0, "id": mission_id,
                                        "trace": trace}
                    state["watchdog_trip"] = None
                answer = {"resumed": was is not None, "driver": driver,
                          "stopped_by": was["by"] if was is not None else None,
                          "mission_id": mission_id, "stop_mark": stop_marks.mark()}
                stop_marks.last = stop_marks.keep(req.start_id, was=was, mission=mission_id,
                                                  answer=answer)
        if why:
            logger.info(f"a start by {driver} was refused ({why}); it lifted nothing")
            return answer
        if mission_id is not None:
            logger.info("robot mission %d opened by %s is brain mission %s",
                        mission_id, driver, trace or "(none sent)")
        if was is not None:
            logger.info(f"autonomy resumed by {driver} (stopped by {was['by']})")
        return answer

    def undo_start(start_id: str) -> dict:
        """3.399.R: put back what this start lifted, and that alone. Its latch
        goes back only if no start was accepted since and no person's Stop was
        counted since; a lapse set since gives way to the person's Stop. An ID
        not known here is kept as undone, so its resume, if it comes late, is
        refused. A second undo changes nothing."""
        with goal_gen_lock:
            rec = stop_marks.record(start_id)
            if rec is None:
                stop_marks.keep(start_id, undone=True)
                return {"undone": False, "latched": False}
            if rec["undone"]:
                return {"undone": False, "latched": False}
            rec["undone"] = True
            m = state["mission"]
            trace = m.get("trace") if m and rec["mission"] and m["id"] == rec["mission"] else None
            if m and rec["mission"] and m["id"] == rec["mission"]:
                m["open"] = False           # it never became a mission
            now = goal_stop["autonomy_stopped"]
            latched = bool(rec["was"] and stop_marks.last is rec and rec["count"] == stop_marks.count
                           and (now is None or (now.get("lapsed") and not rec["was"].get("lapsed"))))
            if latched:
                goal_stop["autonomy_stopped"] = dict(rec["was"])
            by = rec["was"]["by"] if rec["was"] else None
        if trace:
            clear_mission_id(only=trace)
        if latched:
            logger.info(f"autonomy latched again (stopped by {by}): "
                        f"the mission that lifted it never started")
        return {"undone": True, "latched": latched}

    @app.post(prefix + "/autonomy/void", dependencies=[Depends(require_secret)])
    def autonomy_void(req: VoidRequest, x_driver: str = Header(default="")):
        """3.399.R: the brain got no answer to this start's resume, so the
        start failed there. Undo it, whether it was met, is still on its way,
        or was lost. Only ever latches or refuses; it lets nothing drive."""
        driver = (x_driver or "").strip() or DRIVER_UNKNOWN
        return {**undo_start(req.start_id), "driver": driver}

    @app.post(prefix + "/autonomy/mission-closed", dependencies=[Depends(require_secret_on_loop)])
    async def autonomy_mission_closed(req: MissionClosedRequest, x_driver: str = Header(default="")):
        """3.171: the brain says its mission is over, so a final `/stop` lost
        on the way is no hung brain. Reports only: no wheel, latch, lease,
        authority or watchdog clock, and a trip already recorded stays. Only
        the open mission's own driver, by that Start's id, so a late close
        never ends the next mission. On the event loop: nothing here waits."""
        driver = (x_driver or "").strip() or DRIVER_UNKNOWN
        with goal_gen_lock:
            m = state["mission"]
            ours = bool(m and m["by"] == driver and m["id"] == req.mission_id)
            closed = bool(ours and m["open"])
            if closed:
                m["open"] = False
        if ours:
            logger.info("robot mission %d %s by %s (brain mission %s)", req.mission_id,
                        "closed" if closed else "already closed, now ended", driver,
                        m.get("trace") or "(none sent)")
            # Y18 (3.309): background lines stop carrying its ID -- also for
            # a mission a person's Stop already closed -- and only while it
            # is still this mission's (a late close never clears the next's).
            if m.get("trace"):
                clear_mission_id(only=m["trace"])
        return {"closed": closed, "driver": driver}

    @app.post(prefix + "/autonomy/heartbeat", dependencies=[Depends(require_secret_on_loop)])
    async def autonomy_heartbeat(x_driver: str = Header(default=""),
                                 x_lease_id: str = Header(default="")):
        """3.145: a brain's navigator says it is alive (`x-lease-id` names
        that navigator). A nav2 goal it sends holds a lease that lapses
        `watchdog_timeout_s` after its last beat (see `lease_lapsed`). Not
        arbitrated and moves nothing; on the event loop (nothing here waits),
        so a busy threadpool never starves a beat. `lapsed` tells a brain
        thawed after a freeze that its goal was ended."""
        driver = (x_driver or "").strip() or DRIVER_UNKNOWN
        now = time.monotonic()
        with goal_gen_lock:
            if is_autonomy(driver) and (driver, x_lease_id.strip()) not in lease["retired"]:
                lease["beats"][(driver, x_lease_id.strip())] = now
                mission_heard(driver, now)      # 3.164
            latch = goal_stop["autonomy_stopped"]
        return {"driver": driver, "lease_s": watchdog_timeout,
                "lapsed": bool(latch and latch.get("lapsed"))}

    @app.delete(prefix + "/autonomy/heartbeat", dependencies=[Depends(require_secret_on_loop)])
    async def autonomy_heartbeat_end(x_driver: str = Header(default=""),
                                     x_lease_id: str = Header(default="")):
        """3.145: the navigator's mission ended: no more beats, and a lease it
        holds is RELEASED -- its goal is ended if still driving, without the
        latch or a lapse counted. 3.452: here and now, a live goal of that id
        taken without a lease too, and the id is retired, whether or not a
        goal was live: a goal of it still on its way is refused, or ended as
        it lands. `retired` in the answer, the same on every repeat, says this
        server took a goal of that id, so no cancel is needed. On the event
        loop: it takes `goal_gen_lock` only, never `goal_stop_lock`, which is
        held across the bridge."""
        driver = (x_driver or "").strip() or DRIVER_UNKNOWN
        lid = x_lease_id.strip()
        key, gen = (driver, lid), None
        with goal_gen_lock:
            mission_heard(driver, time.monotonic())     # 3.164
            released = lease["owner"] is not None and (lease["owner"], lease["id"]) == key
            retired = bool(lid) and is_autonomy(driver)
            if retired and key not in lease["retired"]:
                lease["retired"].append(key)
            if released or (retired and lease["owner"] is None and lease["id"] == lid):
                lease["owner"] = None
                if lease["gen"] == goal_stop["gen"]:    # no Stop, move or goal since
                    gen = _end_goal_unstopped("release")
                    if retired:
                        lease["taken"].add(key)     # whatever its last post's answer
            if gen is None and lease["posting"] == key:
                # The mission's first goal is out at the bridge, which may
                # have it already. The hold alone: `goal_post_over` does the
                # rest, and a loop could only wait for the post's lock. Noted
                # under an earlier loop's hold too, which ends with that loop.
                hold_nav2("release")
                lease["post_hold"] = goal_stop["gen"]
            known = key in lease["taken"]
        if gen is not None:
            _start_goal_end(gen)
            logger.info(f"goal lease released by {driver}: its goal, if still driving, is ended")
        return {"driver": driver, "released": released, "retired": known}

    @app.post(prefix + "/autonomy/relatch", dependencies=[Depends(require_secret)])
    def autonomy_relatch(req: RelatchRequest, x_driver: str = Header(default="")):
        """Put back a latch `/autonomy/resume` lifted for a mission that then
        never started (3.76 K2: a refused or stopped start). Only ever
        latches -- it can refuse autonomy, never let it drive -- and a latch
        set since (a Stop during the build) is kept as it is. 3.399.R: with
        `start_id` it undoes that start alone (`undo_start`)."""
        driver = (x_driver or "").strip() or DRIVER_UNKNOWN
        if req.start_id:
            return {"latched": undo_start(req.start_id)["latched"], "driver": driver}
        with goal_gen_lock:
            if state["mission"]:        # 3.164: that Start never became a mission
                state["mission"]["open"] = False
            latched = goal_stop["autonomy_stopped"] is None
            if latched:
                was = goal_stop.get("resumed_from")
                goal_stop["autonomy_stopped"] = (
                    dict(was) if was is not None and was.get("lapsed") and was["by"] == req.by
                    else {"by": req.by, "at": time.monotonic()})
        if latched:
            logger.info(f"autonomy latched again by {driver} (stopped by {req.by}): "
                        f"the mission that lifted it never started")
        return {"latched": latched, "driver": driver}

    def _end_goal_after_stop(gen: int):
        """Make the stop's "the goal is ended" true, not merely attempted
        (spec review 3, V2). The goal lives in nav2, not in the bridge, so a
        cancel that fails, or that reaches a goal nav2 has not yet accepted,
        leaves it able to drive. So: cancel, then re-read the goal and
        re-send the cancel every GOAL_STOP_POLL_S until nav2 reports it
        neither pending nor active, holding `ros` wheel commands at zero the
        whole time and for GOAL_STOP_SETTLE_S after. A newer stop or a new
        goal supersedes this loop (the generation), so there is one at a
        time and a person's next goal is never cancelled by it.

        3.452.B: `known` is set for the loop of a goal post that got no clear
        answer alone: the goal of that id is known to be another, so the hold is
        lifted at the first read that shows it, and it is never cancelled. And while a post
        with no clear answer may still land (`unclear`), any loop reads on for
        GOAL_LANDS_S, and cancels what turns up."""
        settled_at = None
        warned = False
        while True:
            try:
                with goal_stop_lock:
                    if goal_stop["gen"] != gen:
                        return
                    unclear = goal_stop["unclear"]
                    goal = ((world_model.get_goal() or {}).get("goal")
                            if settled_at is None or unclear else None)
                    live = bool(goal) and goal.get("state") in ("pending", "active")
                    with goal_gen_lock:
                        if goal_stop["gen"] != gen:
                            return           # a Stop or a goal's end while it was read
                        spared = live and goal_stop["known"] is not None and goal.get("goal_id") == goal_stop["known"]
                        if live and not spared and goal_stop["ending"] != gen:
                            # Landed after the hold was lifted for the spared
                            # goal. A verb's end gives the hold back (3.84).
                            goal_stop["ending"] = gen
                            hold_nav2("unclear", verbs_too=False)
                        elif spared and goal_stop["ending"] == gen:
                            goal_stop["hold"] = False
                            goal_stop["ending"] = None
                    if live and not spared:
                        settled_at = None
                        if goal_stop["over"] == gen:
                            goal_stop["over"] = None     # one landed: a shutdown waits again
                        world_model.cancel_goal()
                    elif settled_at is None:
                        settled_at = time.monotonic()
                        if not spared:
                            goal_stop["over"] = gen      # 3.324: a shutdown's wait ends
                    elif time.monotonic() - settled_at >= (GOAL_LANDS_S if unclear else GOAL_STOP_SETTLE_S):
                        with goal_gen_lock:
                            # A newer stop owns the hold now; never lift it.
                            if goal_stop["gen"] == gen:
                                goal_stop["unclear"] = False
                                if goal_stop["ending"] == gen:
                                    goal_stop["hold"] = False
                                    goal_stop["ending"] = None
                        return
            except Exception as e:  # noqa: BLE001 -- keep holding, keep trying
                settled_at = None
                if not warned:
                    logger.warning(f"stop: could not end the nav2 goal yet, retrying: {e}")
                    warned = True
            time.sleep(GOAL_STOP_POLL_S)

    @app.get(prefix + "/distance", dependencies=[Depends(require_secret)])
    def distance():
        return {"distance_cm": robot.get_distance()}

    @app.get(prefix + "/body", dependencies=[Depends(require_secret)])
    def body_description():
        """Y7 (3.277): what this body IS -- footprint, drive, sensors,
        gimbal, verbs and the unit's resolved calibration (with where each
        value came from) -- as `robot.body.BodyDescription.to_dict()`. The
        brain and the twin read the body here, never by import
        (`RemoteRobot.describe()`). Fixed for the server's life: built once
        at start, the same description the safety layer's self box came
        from."""
        return JSONResponse(body_response)

    @app.get(prefix + "/odometry", dependencies=[Depends(require_secret)])
    def odometry():
        """How far the robot has travelled and which way it faces -- phase B.

        Its own route for the same reason `/depth` is: a different sensor,
        and a wedged camera must not take it down with it. A backend that
        cannot measure motion answers `usable: False` here and still
        returns real pixels at `/frame`.

        `RemoteRobot` treats a 404 as "this server predates the route",
        not as a transport failure -- the deployed stacks are redeployed
        one at a time and a mixed fleet is a real state.
        """
        return robot.get_odometry()

    @app.get(prefix + "/wheels", dependencies=[Depends(require_secret)])
    def wheels():
        """Per-wheel position, velocity and encoder count -- phase R2.

        What `picar_sim_hardware`'s `read()` polls (R4). Its writing half is
        `POST /wheels` below (R2b). A backend with no encoders answers
        `usable: False`; one with wheels it cannot measure yet adds
        `awaiting_feedback: true` (handoff 2a).
        """
        return robot.get_wheel_state()

    @app.get(prefix + "/battery", dependencies=[Depends(require_secret)])
    def battery():
        """The battery's voltage, as the motor board reports it -- 3.70 E4.

        What the brain compares against a mission's battery floor. A
        backend with no board answers `usable: False`, never a number.

        3.137: plus the battery ladder's `level` (`ok`, `low`, `reserve`,
        `poweroff`), its countdown and the power-off's steps, as `ladder`.
        `level` is also at the top, where the brain reads it.
        """
        battery_poll(force=not batt["reading"])
        status = battery_status()
        reading = batt["reading"] or {"usable": False, "v": None, "at_rest": None}
        return {**reading, "level": status["level"], "ladder": status}

    @app.get(prefix + "/scan", dependencies=[Depends(require_secret)])
    def scan(max_range_m: Optional[float] = None):
        """A 360-degree range scan -- phase R2, what `sim_scan_node` will
        republish as `sensor_msgs/LaserScan` at R4. BODY state (the robot's
        own reading), so it lives beside `/depth`, not under `/world/`: see
        `RobotInterface.get_scan()`. A backend with no lidar answers
        `usable: False`.

        `stamp_unix` is when the scan was TAKEN (R5; 3.221): the scan's own
        `capture_unix`, from a body whose scan carries it (the real lidar,
        and the fake one on a pty: its revolution's midpoint, fixed when the
        revolution completed), with `stamp_source: "capture"`. A body whose
        scan does not (the simulator's instant scan) is stamped with this
        request's time, `"request"`, as every scan was before 3.221. The
        bridge stamps the ROS scan with it (3.40), so SLAM pairs the scan
        with the odometry of that moment -- see picar_bridge's _poll_scan().

        `lidar_self_box_cm` is the safety layer's self box (3.218) or None,
        so the bridge can keep the robot's own mast out of the scan it gives
        ROS (3.221). This scan itself is never masked: the veto reads it."""
        stamp = time.time()
        scan = dict(robot.get_scan(max_range_m=max_range_m))   # popped below: never the body's own
        capture = scan.pop("capture_unix", None)
        source = "request"
        if scan.get("usable") and _real(capture):
            stamp, source = float(capture), "capture"
        return {**scan, "stamp_unix": stamp, "stamp_source": source,
                "lidar_self_box_cm": (list(safety.self_box_cm)
                                      if safety.self_box_cm is not None else None)}

    @app.get(prefix + "/depth", dependencies=[Depends(require_secret)])
    def depth():
        """The depth grid, phase M2 -- its own route rather than a field on
        /frame, because it is a different sensor. A camera that has wedged
        must not take the clearance reading down with it (M9), and a
        backend with no depth sensor answers here with an all-unusable grid
        while still returning real pixels there.

        Unauthenticated backends and pre-M2 servers are the reason
        `RemoteRobot` treats a 404 here as "this server has no depth
        route", rather than as a transport failure.

        **`path` is the safety layer's own reduction, published rather than
        recomputed** (phase M3). The twin draws which zones the veto reads
        and what it read off them, and it must not work that out for
        itself: which zones are "the path" is robot-runtime safety logic,
        and CLAUDE.md section 6 allows the browser to duplicate the *brain*
        role only. Same reason `/health` publishes `min_distance_cm`
        instead of letting the page carry a second copy of the threshold.
        The grid itself is untouched -- `zones` is exactly what the backend
        returned."""
        grid = robot.get_depth_grid()
        clearance, source = safety.path_clearance(grid)
        veto_cm, veto_source = safety.forward_clearance(grid)
        grid["path"] = {
            "indices": path_zone_indices(
                int(grid.get("rows", 1)), int(grid.get("cols", 0)),
                grid.get("fov_deg"), grid.get("pan_deg"),
                safety.geometry.path_half_angle_deg,
            ),
            "clearance_cm": clearance,
            "source": source,
            # What the veto would say about a FORWARD issued right now --
            # the cone above AND the chassis' swept corridor (3.18) AND the
            # depth camera's floor band (3.74), so this can read blocked
            # while the cone's own clearance reads clear: something off a
            # front corner, or under the lidar. None is "nothing within range".
            "blocked": veto_cm is not None and veto_cm < min_distance,
            "veto_cm": veto_cm,
            "veto_source": veto_source,
            "min_distance_cm": min_distance,
            # Published for the same reason `clearance_cm` is: the strip
            # must draw what the veto reads. `clearance_cm` above is
            # already bumper-relative, so a page that re-added this would
            # subtract it twice -- it is here to be *shown* ("measured from
            # the bumper, sensor is Ncm back"), never to be applied.
            "sensor_to_bumper_cm": sensor_to_bumper,
        }
        return grid

    @app.get(prefix + "/world/truth", dependencies=[Depends(require_secret)])
    def world_truth():
        """Where the robot ACTUALLY is -- sim-only, phase R2.

        A pass-through like `/world/pose`. Every non-sim world answers
        `usable: False`, for ever: nothing in a real room knows the truth.
        Its only job is R5's error readout -- estimate against truth -- and
        no decision may read it.
        """
        return world_model.get_truth()

    # ---------- things that move, sim only (PLAN-ros-alignment.md 3.30) ----------

    def _sim_grid():
        """The simulated house under this robot, through any wrapper
        (`drive: ros`'s `inner`, the fake motor board's sim body). A robot
        with none answers 501: there is no furniture to move in a real room
        from here, and a silent no-op would read as done."""
        r = robot
        for _ in range(3):
            grid = getattr(r, "world", None)
            if grid is not None and hasattr(grid, "move_object"):
                return grid
            r = getattr(r, "inner", None)
            if r is None:
                break
        raise HTTPException(status_code=501, detail=(
            "this robot has no simulated house -- /sim/* routes are sim-only "
            "(PLAN-ros-alignment.md 3.30)"))

    @app.get(prefix + "/sim/objects", dependencies=[Depends(require_secret)])
    def sim_objects():
        """Every object in the simulated house, movers marked, and the sim
        clock. Ground truth, like `/world/truth`: no decision may read it."""
        return _sim_grid().describe_objects()

    @app.post(prefix + "/sim/battery", dependencies=[Depends(require_secret)])
    def sim_battery(req: SimBatteryRequest):
        """3.163.B: set the simulated pack's volts, as a drained or charged
        pack would read (a harness's injected Low). 404 on any robot with no
        simulated pack (amendment 6): to a real body the route does not exist,
        and a real battery is never set from here."""
        r = robot
        for _ in range(3):
            pack = getattr(r, "battery", None)
            if pack is not None and hasattr(pack, "set_v"):
                pack.set_v(req.v)
                return {"v": req.v}
            r = getattr(r, "inner", None)
            if r is None:
                break
        raise HTTPException(status_code=404, detail="Not Found")

    class MoveObjectRequest(BaseModel):
        src: List[int]
        dst: List[int]

    @app.post(prefix + "/sim/objects/move", dependencies=[Depends(require_secret)])
    def sim_objects_move(req: MoveObjectRequest):
        """Move a piece of furniture, as someone rearranging the room would.
        Seen at once by the scan, collision and the discovered map."""
        grid = _sim_grid()
        if len(req.src) != 2 or len(req.dst) != 2:
            raise HTTPException(status_code=422, detail="src and dst are [x, y] cells")
        with motion_lock:
            try:
                grid.move_object(req.src, req.dst)
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc))
        return sim_objects()

    class GoalRequest(BaseModel):
        x_m: Finite
        y_m: Finite

    def _goals():
        """R6: only a world that can plan takes goals (world/ros_world.py);
        every other answers `unsupported`, never a silent no-op."""
        if not hasattr(world_model, "set_goal"):
            raise HTTPException(status_code=501, detail=(
                "this world cannot take goals -- goals need nav2 (WORLD_MODE=ros, "
                "PLAN-ros-alignment.md R6)"))
        return world_model

    def goal_post_over(driver: str, reply, error: Optional[Exception]) -> None:
        """3.452 (M146, M152): the goal post at the bridge is over, `reply` None
        when it raised `error`. A goal taken is ended by the caller if its
        mission is over, the hold kept. Certainly not taken: what its id's
        release held meanwhile (`post_hold`) is let go, unless a Stop or a loop
        owns the hold by now.

        No clear answer to an autonomous driver: the bridge may have the goal,
        and its sender is told that it was refused, so it is ended now, not at a
        release that may never come. The loop spares the goal this server knows
        to be another (`known`). Not started while a lease or this navigator's
        own earlier goal is live, whose release or lapse ends whatever is; nor
        while a loop has not yet seen its goal over. A loop that has only reads
        on for `unclear`'s sake. A post whose release holds nav2 (`ours`) is
        never left to another's lease. The id is out of `taken`: the brain may cancel."""
        gen = spare = None
        unclear = reply is None and is_autonomy(driver) and not goal_never_taken(error)
        with goal_gen_lock:
            key, lease["posting"] = lease["posting"], None
            now_gen = goal_stop["gen"]
            ours = lease["post_hold"] == now_gen
            free = goal_stop["ending"] is None          # no loop owns the hold
            lease["post_hold"] = None
            if unclear:
                goal_stop["unclear"] = True
                if key not in lease["retired"]:
                    lease["taken"].discard(key)
            covered = lease["gen"] == now_gen and (
                lease["owner"] is not None or (key is not None and lease["id"] == key[1]))
            if unclear and (ours or not covered) and (free or goal_stop["over"] == now_gen):
                # Its mission over and another's lease live: that lease cannot
                # outlast this loop, so its goal is not spared either (M146).
                spare = None if covered else goal_stop["known"]
                gen = _end_goal_unstopped("unclear", verbs_too=False)   # a person may be turning by now
                goal_stop["known"] = spare              # this loop alone keeps it
            elif ours and free and not (isinstance(reply, dict) and reply.get("accepted") is True):
                goal_stop["hold"] = False
        if gen is not None:
            _start_goal_end(gen)
            logger.warning(f"nav2 goal from {driver}: the bridge gave no clear answer, so a live goal "
                           + ("other than the last one taken is ended" if spare else
                              "is ended, whoever sent it (none is known to be another's)"))

    def lease_over(driver: str, what: str) -> dict:
        """3.452: the answer to a goal whose navigator has released its lease,
        or fell silent before a newer mission began."""
        logger.warning(f"nav2 goal from {driver} {what}: its lease was released or replaced, its mission is over")
        return {"accepted": False, "reason": "mission_ended",
                "detail": "this navigator's mission has ended, so its goal was not kept"}

    @app.post(prefix + "/world/goal", dependencies=[Depends(require_secret)])
    def world_goal_set(req: GoalRequest, x_driver: str = Header(default=""),
                       x_lease_id: str = Header(default="")):
        """A place to go, in the house frame. nav2 plans and drives; its
        commands still pass collision_monitor and robot/safety.py (3.15).

        3.23: a goal is an AUTONOMOUS driver (`ros`), arbitrated like one --
        refused while the brain (or anyone who outranks it) holds the robot,
        so it never reaches nav2 to interleave with a mission.

        Handoff 3b (decided 2026-10-05): a goal that NAMES a person (the
        twin's tap sends `x-driver: twin-dpad`) is that person driving, ranked
        as one -- it takes the robot from the brain, whose next command is
        refused `preempted`, exactly as a D-pad press does. A goal naming no
        one keeps 3.23's rank: scripts and the nav suites post those."""
        # The stops as the request ARRIVED, before arbitration or any wait
        # (3.82): a stop pressed after the tap was sent overtakes it.
        with goal_gen_lock:
            stops = goal_stop["stops"]
            latch = goal_stop["autonomy_stopped"]
        world = _goals()
        now = time.monotonic()
        person = (x_driver or "").strip()
        # 3.454: or while it waited for a thread, before `stops` was read.
        late = overtaken(person or DRIVER_UNKNOWN)
        # 3.84: explore names itself (`brain`); after a person's Stop its
        # goals are refused by name. A goal naming no one keeps 3.23's rank
        # and today's behaviour: scripts and the nav suites post those.
        autonomy = is_autonomy(person)
        lid = (x_lease_id or "").strip()
        refused = person_stop_refusal(person, latch)
        if refused:
            return {"accepted": False, **refused}
        overtook = {"accepted": False, "reason": "stopped",
                    "detail": "a stop was pressed after this goal was sent; "
                              "the goal was not passed to nav2"}
        if late:
            return overtook
        drove = {"accepted": False, "reason": "stopped",     # 3.456
                 "detail": "a person drove after this goal was sent; it was not kept"}
        # 3.161 D5: a PERSON's goal inside a no-go zone (since 3.199, or within
        # nogo.GOAL_CLEAR_M of one) is refused, before it
        # takes the robot from anyone. Autonomy keeps out of zones by its own
        # choice (explore's check, nav2's mask), and the trip home must never
        # be refused for a zone drawn over the dock (Thermos review). Not a
        # safety veto: the D-pad is never refused (robot/safety.py does not
        # read zones).
        if person and driver_priority(person) == DRIVER_MANUAL:
            refused = nogo_refusal(world, req.x_m, req.y_m)
            if refused:
                return {"accepted": False, **refused}
        # 3.137: at Reserve (or during its check at rest) no goal is taken from
        # anyone -- nav2 drives a goal on its own, at full speed, and a person
        # drives slowly by D-pad: a goal is autonomy whoever asked (DRIVER_ROS).
        route_poll()
        refused = battery_refusal(DRIVER_ROS)
        if refused:
            return {"accepted": False, **refused}
        claim = None
        if person and driver_priority(person) == DRIVER_MANUAL:
            refused = arbitrate(person, now)
            if refused:
                return {"accepted": False, **refused}
            # Taken at once, as a D-pad press takes it, so no brain verb or
            # explore goal slips in while the bridge answers; given back if
            # the bridge refuses the goal (3.82: a refused one never existed).
            claim = (state["driver"], state["driver_at"])
            state["driver"], state["driver_at"] = person, now
        else:
            refused = arbitrate(DRIVER_ROS, now)
            if refused:
                return {"accepted": False, **refused}
        # A person re-sending a goal after a stop: it supersedes the stop's
        # ending loop, which must never cancel this new goal -- but only once
        # the bridge has taken it with no stop pressed since it arrived (3.82; nav2 may still reject it, and since
        # 3.154 the bridge supersedes the old goal, its cancel deferred, rather than cancelling it first). A refused goal
        # never existed, so the stop's loop keeps ending the goal the stop
        # was for, and keeps its hold.
        def give_back():
            # Only if nobody has driven since: a person's later press, or the
            # brain after the claim lapsed, keeps what it took.
            if claim is not None and state["driver"] == person and state["driver_at"] == now:
                state["driver"], state["driver_at"] = claim

        accepted = False
        try:
            # The person's claim is held for as long as this takes, however
            # long, as a verb in progress is (3.82; 3.76 A1).
            with (verb_running(person, restamp=lambda: accepted) if claim is not None
                  else nullcontext()):
                with goal_stop_lock:
                    with goal_gen_lock:
                        stale = goal_stop["stops"] != stops
                        moved = move_overtook_goal()
                        latch = goal_stop["autonomy_stopped"]
                    if autonomy and latch is not None:
                        # Stale or not (3.76 K1): a brain goal under a
                        # person's Stop is that Stop's, whatever the count.
                        return {"accepted": False, **person_stop_refusal(person, latch)}
                    refused = battery_refusal(DRIVER_ROS)
                    if refused:
                        # 3.137: a level latched while this waited.
                        return {"accepted": False, **refused}
                    if stale:
                        # A stop was pressed while this waited: never sent.
                        return overtook
                    if moved:
                        return drove        # 3.456: nor is this one
                    if autonomy:
                        with goal_gen_lock:
                            over = (person, lid) in lease["retired"]
                            # 3.452: a navigator that beat and is now silent
                            # past the lease is a dead brain's: a lapse, or
                            # just over if a new mission has begun. One whose
                            # earlier goal is live lapses by the watchdog's
                            # own wake, counted there. Not judged while the
                            # event loop is late, its beats waiting (as the
                            # watchdog's `held`): leased from its last beat,
                            # the goal is judged by the next wake.
                            beat, at = lease["beats"].get((person, lid)), time.monotonic()
                            late = (state.get("lease_wake_skipped")
                                    or at - state["watchdog_polled_at"] > 3 * WATCHDOG_POLL_INTERVAL_S)
                            if (not over and beat is not None and at - beat > watchdog_timeout
                                    and not late and (lease["owner"], lease["id"]) != (person, lid)):
                                over = lease["owner"] is not None or of_an_earlier_mission(beat)
                                if not over:
                                    _count_lapse(person, at - beat, at)
                                    latch = goal_stop["autonomy_stopped"]
                            if not over and latch is None and lid:
                                lease["posting"] = (person, lid)
                        if over:
                            return lease_over(person, "refused")
                        if latch is not None:
                            if latch.get("lapsed") and latch["at"] == at:
                                logger.warning(f"goal lease lapsed: {lapse_detail(person, at - beat)}")
                            return {"accepted": False, **person_stop_refusal(person, latch)}
                    with goal_gen_lock:     # 3.454: before nav2 can have it
                        goal_no = goal_stop["goal_no"]
                        goal_stop["goal_no"] = max(goal_no, REQUEST_NO.get() or 0)
                    reply = failed = None
                    try:
                        reply = world.set_goal(req.x_m, req.y_m)
                    except httpx.HTTPError as e:
                        failed = e
                        # Handoff 4d: refused by name, not a 500. 3.82: and
                        # whether waiting can help, as fields rather than
                        # prose -- a 401 from the bridge is no outage. 3.127:
                        # a goal the bridge HOLDS (nav2 starting, SLAM not
                        # ready) by that name -- a start-up wait, not ROS down.
                        # 3.105.B: and a nav2 the bridge calls stuck as
                        # `nav2_stuck`, which ends an explore mission.
                        # 3.385.E G3: and, beside an outage (never a hold,
                        # a stuck nav2 or a setup fault), whether ROS is down
                        # by this server's own pulse.
                        silent = outage_silence(e)
                        return {"accepted": False,
                                "reason": refusal_reason(e),
                                "detail": f"the ROS bridge did not take the goal: {e}",
                                **bridge_fault(e),
                                **({"ros_silent_s": silent} if silent is not None else {})}
                    finally:
                        goal_post_over(person, reply, failed)
                        taken = isinstance(reply, dict) and reply.get("accepted") is True
                        if not taken:       # 3.454: the goal before it is the newest again
                            with goal_gen_lock:
                                goal_stop["goal_no"] = goal_no
                    if taken:
                        with goal_gen_lock:
                            # A stop pressed while set_goal() was in flight
                            # owns a newer loop, which, waiting on
                            # goal_stop_lock, ends the goal just taken. Never
                            # supersede it. (Another goal accepted since this
                            # request arrived, before it got the lock, moved
                            # `gen` on; this one supersedes the loop all the
                            # same.) Nor does a brain goal a person's Stop
                            # latched over (3.76 K1): that Stop's loop ends it.
                            latch = goal_stop["autonomy_stopped"]
                            accepted = (goal_stop["stops"] == stops
                                        and not (autonomy and latch is not None))
                            # 3.452: its mission ended meanwhile, so it is
                            # ended here, unless a Stop's own loop does it.
                            over = (autonomy and goal_stop["stops"] == stops
                                    and (person, lid) in lease["retired"])
                            if over:
                                accepted = False
                                gen = _end_goal_unstopped("release")
                            # 3.456: a person moved while the bridge took it, and
                            # their read may have come before nav2 had it. Ended
                            # here unless a Stop's loop does it. A tap that is
                            # still turning turns on.
                            moved = not over and goal_stop["stops"] == stops and move_overtook_goal()
                            if moved:
                                accepted = False
                                gen = _end_goal_unstopped("move", verbs_too=False)
                            if accepted:
                                goal_stop["gen"] += 1
                                goal_stop["hold"] = False
                                goal_stop["ending"] = None     # that loop is superseded
                                goal_stop["known"] = reply.get("goal_id")   # 3.452.B
                                goal_stop["unclear"] = False
                                # 3.145: a brain navigator that beats leases
                                # its goal; any other goal replaces a lease.
                                # 3.452: one that beat and fell silent meanwhile
                                # too, from its last beat, so it lapses at once.
                                beat = lease["beats"].get((person, lid)) if autonomy else None
                                armed, at = beat is not None, time.monotonic()
                                if autonomy and lid:
                                    lease["taken"].add((person, lid))
                                lease.update(owner=person if armed else None, id=lid,
                                             gen=goal_stop["gen"],
                                             since=beat if armed and at - beat > watchdog_timeout else at)
                                # 3.164: as it arrived, so a goal in flight over the
                                # mission's last stop is not a move after it.
                                mission_moved(person, now)
                                mission_heard(person, time.monotonic())
                        if over or moved:
                            _start_goal_end(gen)
                        if over:
                            return lease_over(person, "ended as the bridge took it")
                        if autonomy and latch is not None:
                            return {"accepted": False, **person_stop_refusal(person, latch)}
                        if moved:
                            return drove
                        if not accepted:
                            # Said so, and the claim given back: the stop's
                            # loop ends this goal.
                            return {"accepted": False, "reason": "stopped",
                                    "detail": "a stop was pressed while the bridge took this "
                                              "goal; the stop ends it"}
                        if autonomy:
                            reply = {**reply, "leased": armed}     # 3.145
                        # 3.245: a new goal's refusals are its own; only once
                        # it is taken (a refused post leaves the live run be).
                        ros_veto.reset()
                        wheel_hold.reset()          # 3.230.C: and its holds
                    return reply
        finally:
            if not accepted:
                # After the claim's count dropped, so a stale claim given
                # back is never held up by it.
                give_back()

    def _bridge_call(fn):
        """A goal read or cancel against a bridge that is down answers 503
        `ros_unavailable`, not a 500 (handoff 4d)."""
        try:
            return fn()
        except httpx.HTTPError as e:
            # 3.82: whether waiting can help, as headers (the body stays the
            # detail the twin shows): a 401 from the bridge is no outage.
            # 3.385.E G3: and, beside an outage only (outage_silence()), how
            # long ROS's actuator has been silent; explore ends its mission on
            # two such failures of one unbroken outage of at least 1.0 s.
            raise HTTPException(status_code=503,
                                detail=f"ros_unavailable: {e}",
                                headers=headers_for({**bridge_fault(e),
                                                     "ros_silent_s": outage_silence(e)}))

    @app.get(prefix + "/world/goal", dependencies=[Depends(require_secret)])
    def world_goal_get():
        reply = _bridge_call(_goals().get_goal)
        # 3.245: while the safety is refusing nav2's twists, say for how long
        # (read-only: it vetoes nothing). Absent when it is not.
        vetoed = ros_veto.snapshot(time.monotonic())
        goal = reply.get("goal") if isinstance(reply, dict) else None
        if vetoed is not None and isinstance(goal, dict) and goal.get("state") == "active":
            reply = {**reply, "vetoed": vetoed}
        # 3.230.C: likewise while the wheels are driven and held.
        held = wheel_hold.snapshot(time.monotonic())
        # Only nav2's own wheel posts (bug pass): a person's D-pad or the tilt
        # guard's back-off pushing a lip is not the goal's hold.
        if (held is not None and held.get("driver") == DRIVER_ROS
                and isinstance(goal, dict) and goal.get("state") == "active"):
            reply = {**reply, "held": held}
        return reply

    @app.delete(prefix + "/world/goal", dependencies=[Depends(require_secret)])
    def world_goal_cancel():
        # 3.145: a cancel keeps the brain's lease -- one nav2 refused or that
        # failed must not free its goal; the navigator's close releases it.
        ros_veto.reset()        # 3.245: the next goal's refusals are its own
        wheel_hold.reset()      # 3.230.C: and its holds
        with goal_gen_lock:
            goal_stop["known"] = None       # 3.452.B: it is being ended
        return _bridge_call(_goals().cancel_goal)

    @app.post(prefix + "/world/remap", dependencies=[Depends(require_secret)])
    def world_remap(x_driver: str = Header(default="")):
        """3.50.D4 (the user, 2026-10-23): a person's "re-map now". A
        reloaded map that is being localised on is mapped again from the
        robot's pose, and the mission-end save keeps the result as its next
        version. Not arbitrated: the bridge holds goals while it re-maps and,
        with a goal still live or the robot moving after REMAP_DEFER_MAX_S,
        cancels that goal (a stop, never a move), whoever sent it; if the
        robot then does not come to rest, the re-map is called off
        ("deferred") and the goal stays cancelled. 409 when the bridge
        is not localising on a saved map; a world without SLAM cannot."""
        if not hasattr(world_model, "remap"):
            raise HTTPException(status_code=501, detail=(
                "this world keeps no saved map -- re-mapping needs SLAM "
                "(WORLD_MODE=ros, PLAN-ros-alignment.md 3.50)"))
        reply = _bridge_call(lambda: world_model.remap(by=x_driver or "unnamed"))
        if not reply.get("remapping"):
            raise HTTPException(status_code=409, detail=reply.get("reason") or "refused")
        logger.warning(f"re-map asked by {x_driver or 'unnamed'}")
        return reply

    @app.delete(prefix + "/world/keepout", dependencies=[Depends(require_secret)])
    def world_keepout_clear():
        """3.76 K5.3 (the user, 2026-10-21): a mission's keepout marks end
        with it -- the brain asks once its own goal is ended, so the next
        mission starts on a clean map. The book is emptied whatever the
        bridge answers: the bridge replaces its whole set on every post, so
        a send lost here is mended by the next mark, if there is one; if not,
        the bridge keeps the old set until its 300 s expiry, as before K5.3. A world with no keepout has nothing to clear."""
        # 3.250: the mission's speed cap ends with it, whatever is marked.
        if speed_limit.clear():
            logger.warning("speed limit: cleared at a mission's end")
        with spot_lock:
            live = spot_book.live(time.monotonic())
            session = spot_book.session
            spot_book.spots, spot_book._before = [], None
            # 3.239: the mission's floor hazards end with it too.
            hazards = hazard_book.live(time.monotonic(), hazard_book.session)
            if not live and hazards:
                session = hazard_book.session
            hazard_book.clear()
            live = live + hazards
            if not live or not hasattr(world_model, "set_keepout"):
                return {"cleared": 0, "sent": False}
            try:
                reply = world_model.set_keepout([], map_id=session)
            except Exception as e:  # noqa: BLE001 -- see the docstring
                logger.warning(f"keepout: clearing not sent ({e})")
                return {"cleared": len(live), "sent": False, "detail": str(e)}
        sent = bool(reply.get("accepted"))
        # WARNING, as a mark is: the live tours keep the robot server's log
        # at WARNING, and this line is how a tour shows the marks went.
        logger.warning(f"keepout: {len(live)} mark(s) cleared at a mission's end"
                    f"{'' if sent else ' (not sent: ' + str(reply.get('reason')) + ')'}")
        return {"cleared": len(live), "sent": sent}

    @app.put(prefix + "/world/speed_limit", dependencies=[Depends(require_secret)])
    def world_speed_limit(body: dict = Body(...)):
        """3.250 (3.244's interface): hold autonomy's chassis speed at or
        under `cap_m_s` for `ttl_s`. It moves nothing, so it is not
        arbitrated; it only slows moves, inside `robot/safety.py`, and never
        a person's. A re-send replaces it; it lapses on silence; the
        mission-end clear (`DELETE /world/keepout`) ends it."""
        try:
            cap, ttl, why = parse_speed_limit(body)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        if cap < MIN_CAP_M_S:
            return {"accepted": False, "reason": "below_min",
                    "detail": f"the motors and nav2 cannot follow a cap under "
                              f"{MIN_CAP_M_S:g} m/s"}
        renew = speed_limit.cap() is not None
        speed_limit.set(cap, ttl, why)
        if not renew:
            logger.warning(f"speed limit: {cap:g} m/s for {ttl:g} s ({why or 'no reason given'})")
        return {"accepted": True, "cap_m_s": cap, "ttl_s": ttl}

    @app.get(prefix + "/world/speed_limit", dependencies=[Depends(require_secret)])
    def world_speed_limit_read():
        """3.250: the live cap (`cap_m_s` null when none) and its time left."""
        return speed_limit.status()

    @app.put(prefix + "/world/hazards", dependencies=[Depends(require_secret)])
    def world_hazards(body: dict = Body(...)):
        """3.239: the brain's live floor hazards (things under the lidar's
        plane, brain/hazards.py), the whole set, as keepout discs nav2 plans
        around. Steering only: nothing here moves the robot or vetoes a move.
        Kept with the SLAM session they were placed on and sent with this
        server's own wedge spots in one post (the bridge replaces its whole
        set), less any disc over the robot. 501 for a world with no planner
        (the simulator's); refused when the session has changed."""
        try:
            spots, map_id = hazard_spots_from(body)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        if not hasattr(world_model, "set_keepout"):
            raise HTTPException(status_code=501, detail="this world has no planner to tell")
        pose = world_model.get_pose()
        now_map = pose.get("map_id") or getattr(world_model, "map_id", None)
        at = ((pose["x_m"], pose["y_m"]) if pose.get("usable") and pose.get("x_m") is not None
              else None)
        if map_id is not None and now_map is not None and map_id != now_map:
            return {"accepted": False, "reason": "the SLAM session changed",
                    "detail": f"the hazards are for {map_id}, the robot is on {now_map}"}
        session = map_id if map_id is not None else now_map
        with spot_lock:
            now = time.monotonic()
            hazard_book.replace(now, spots, session=session)
            wedges = spot_book.live(now) if spot_book.session == session else []
            discs = hazard_book.live(now, session, at=at)
            try:
                reply = world_model.set_keepout(wedges + discs, map_id=session)
            except Exception as e:  # noqa: BLE001 -- a lost post costs a replan, not safety
                logger.warning(f"hazards: not sent to the planner ({e})")
                return {"accepted": False, "reason": "ros_unavailable", "detail": str(e)[:200]}
        if not reply.get("accepted"):
            logger.warning(f"hazards: not marked ({reply.get('reason')})")
            return {"accepted": False, "reason": reply.get("reason"),
                    "detail": reply.get("detail")}
        logger.info(f"hazards: {len(discs)} disc(s) on the planner's map "
                    f"({len(spots) - len(discs)} over the robot held back), {len(wedges)} wedge")
        return {"accepted": True, "hazards": len(discs), "wedges": len(wedges)}

    # ---- 3.161: a person's no-go zones (D2, D4, D5) ----
    # The brain keeps them (one file per saved map) and sends the whole set
    # for the map the robot is on here, at a mission's start and on each
    # edit. This server keeps a copy (for D5's refusal and /health) and
    # passes it to a world that has a planner (RosWorld -> the bridge's
    # keepout mask). Zones live in the house frame of the saved map
    # `frame_id`; on any other map they are not applied.
    nogo_lock = threading.Lock()
    nogo_send_lock = threading.Lock()
    nogo_copy = {"frame_id": None, "zones": [], "sent": None, "detail": None}

    class NoGoRequest(BaseModel):
        frame_id: Optional[str] = Field(default=None, max_length=64)
        zones: list = Field(default_factory=list)

    def nogo_refusal(world, x_m: float, y_m: float) -> Optional[dict]:
        with nogo_lock:
            frame, zones = nogo_copy["frame_id"], list(nogo_copy["zones"])
        if not zones:
            return None
        try:
            pose = world.get_pose() or {}
        except Exception:  # noqa: BLE001 -- no pose: no frame to check against, no refusal
            return None
        if not pose.get("usable") or pose.get("frame_id") != frame:
            return None
        # 3.199: inside a zone or within GOAL_CLEAR_M of one, where the
        # bridge's grown mask (3.195) may have drawn the goal's cell
        z = nogo_mod.goal_zone(zones, x_m, y_m)
        if z is None:
            return None
        return {"reason": "no_go_zone", "zone": z["id"], "retryable": True,
                "detail": "that point is inside or beside a no-go zone a person drew or the robot saved"
                          f" (keep {nogo_mod.GOAL_CLEAR_M:g} m clear of it)"}

    @app.put(prefix + "/world/nogo", dependencies=[Depends(require_secret)])
    def world_nogo_set(req: NoGoRequest):
        """3.161 (D2): the whole set of zones for one saved map, replacing
        the last. 422 for a zone `world/nogo.py` refuses; an empty set
        clears them. Answers whether the planner took them (`sent`)."""
        try:
            zones = nogo_mod.clean_zones(req.zones)
        except nogo_mod.ZoneRefused as e:
            raise HTTPException(status_code=422, detail=str(e))
        if zones and not req.frame_id:
            raise HTTPException(status_code=422, detail="zones need the saved map's frame_id")
        sent, detail = None, None
        # Sends one at a time, so the bridge ends on the last set; the copy's
        # own lock is never held across the bridge call (a goal reads it).
        with nogo_send_lock:
            # 3.243 (D2): the stairs among them kept on this server's disk for
            # that saved map first. Not written: refused, so the person is
            # told -- a stairs zone is never held only in memory.
            try:
                stairs_guard.set_zones(req.frame_id, zones)
            except OSError as e:
                raise HTTPException(status_code=507,
                                    detail=f"the stairs zones could not be saved: {e}"[:200])
            except ValueError as e:
                raise HTTPException(status_code=422, detail=str(e)[:200])
            if req.frame_id:
                stairs_guard.refresh()   # this map may be the one the robot is on
            with nogo_lock:
                nogo_copy.update(frame_id=req.frame_id, zones=zones, sent=None, detail=None)
            if hasattr(world_model, "set_zones"):
                try:
                    reply = world_model.set_zones(zones, req.frame_id)
                    sent, detail = bool(reply.get("accepted")), reply.get("reason")
                except Exception as e:  # noqa: BLE001 -- kept here; the next send mends it
                    sent, detail = False, f"the ROS bridge did not take the zones: {e}"[:200]
            with nogo_lock:
                nogo_copy.update(sent=sent, detail=detail)
        logger.warning(f"nogo: {len(zones)} zone(s) for {req.frame_id}"
                       f"{'' if sent is not False else ' (not sent: ' + str(detail) + ')'}")
        return {"accepted": True, "frame_id": req.frame_id, "zones": len(zones),
                "sent": sent, "detail": detail}

    @app.get(prefix + "/world/nogo", dependencies=[Depends(require_secret)])
    def world_nogo_get():
        """3.161: the copy this server holds, and the bridge's own view of it
        (which zones it has left out while the robot is in one, D4)."""
        with nogo_lock:
            out = {k: (list(v) if isinstance(v, list) else v) for k, v in nogo_copy.items()}
        out["stairs"] = stairs_guard.status()      # 3.243 D4
        bridge = None
        if hasattr(world_model, "zone_status"):
            try:
                bridge = world_model.zone_status()
            except Exception as e:  # noqa: BLE001 -- the copy still answers
                bridge = {"error": str(e)[:200]}
        return JSONResponse(finite_answer("/world/nogo", {**out, "bridge": bridge}))

    @app.get(prefix + "/world/error", dependencies=[Depends(require_secret)])
    def world_error():
        """The estimate against the truth -- R5's readout, sim-only.

        `position_error_m` / `heading_error_deg` compare `get_pose()` (SLAM's
        estimate under `world: ros`) with the simulator's truth; `odom_*` do
        the same for dead reckoning alone, where the world can say, so the
        readout shows what SLAM corrects. `usable: false` wherever there is
        no truth -- on hardware, always. Never an input to a decision.
        """
        truth = world_model.get_truth()
        pose = world_model.get_pose()
        if not truth.get("usable") or not pose.get("usable"):
            return {"usable": False, "source": None, "position_error_m": None,
                    "heading_error_deg": None, "odom_position_error_m": None,
                    "odom_heading_error_deg": None}

        def err(p):
            if not p.get("usable"):
                return None, None
            d = math.hypot(p["x_m"] - truth["x_m"], p["y_m"] - truth["y_m"])
            h = (p["heading_deg"] - truth["heading_deg"] + 180.0) % 360.0 - 180.0
            return round(d, 4), round(h, 3)

        pos, head = err(pose)
        odom = getattr(world_model, "get_odom_pose", None)
        opos, ohead = err(odom()) if odom else (None, None)
        return {"usable": True, "source": pose.get("map_id"),
                "position_error_m": pos, "heading_error_deg": head,
                "odom_position_error_m": opos, "odom_heading_error_deg": ohead,
                "truth": truth}

    @app.get(prefix + "/world/pose", dependencies=[Depends(require_secret)])
    def world_pose():
        """Where the robot is on the map -- phase N1.

        A PASS-THROUGH. This server computes nothing here; it returns what
        the world backend said, exactly as `/distance` returns what the
        body said. The decision not to give world state its own service
        and its own Settings URL is in `PLAN-mapping.md` section 4: the
        usual argument for splitting a service (the admin console's "no
        reason to go down when the mission server restarts") does not
        apply, because the map's durability is a storage decision (1.5's
        DynamoDB plus a working copy) rather than a process-topology one.

        **Not `/pose`**, and the prefix is not decoration: it is the seam.
        Every other route here is a body route, and a reader who has to
        ask which kind a route is has already lost the distinction this
        phase exists to draw.

        `RemoteRobot`'s rule applies to `RemoteWorld` too -- a 404 here is
        "this server predates the route", never a transport failure.
        """
        return world_model.get_pose()

    map_body = [None]      # (ETag, encoded body) of the last usable map sent (3.123)
    map_boot = os.urandom(4).hex()       # this server's part of every map ETag
    map_untagged_logged = [False]        # a usable map with no tag: said once

    @app.get(prefix + "/world/map", dependencies=[Depends(require_secret)])
    def world_map(if_none_match: Optional[str] = Header(default=None)):
        """The house, as discovered so far -- phase N1.

        Also a pass-through. Note the payload is the big one on this
        server: ~10^5 cells on a real house against a handful of numbers
        everywhere else. `map_version` is what lets a client avoid asking
        for it -- poll `/world/pose` freely, re-read this only when the
        version moves.

        Returned ENCODED (3.87): FastAPI encodes a plain return value with
        `jsonable_encoder` on the event loop, which on the Jetson took
        131-218 ms for a house's map -- a late tick of the wheel loop (and
        the watchdog beside it) on every fetch. A `JSONResponse` built here
        is rendered in the threadpool and passed through as is: the same
        bytes FastAPI's default response would have sent. Since 3.141.F1 the
        body is `map_json(m)`, the same bytes built in slices, because one C
        `json.dumps` of the whole map held the GIL long enough on the board
        to make the wheel loop late.

        Sent only when it has changed (3.123): a usable map carries an ETag
        of its `map_id` and `map_version`, a request naming that tag in
        `If-None-Match` gets a bodiless 304 (a browser's HTTP cache, the
        twin's, sends it by itself), and the last body is kept for its tag
        so a client that sends none is not encoded again either. The tag
        starts with this server's own token: a restarted simulator numbers
        its versions from 0 again under the same `map_id`.
        The world is asked every time -- the simulator's map observes as it
        is read -- so the answer is always now; `map_version`'s contract
        (it bumps whenever `cells` changes) is what makes the tag honest.
        An unusable map has no tag and is never reused.
        """
        m = world_model.get_map()
        tag = map_etag(m, map_boot)
        if tag is None:
            if m.get("usable") is True and not map_untagged_logged[0]:
                map_untagged_logged[0] = True
                logger.warning("map %r version %r cannot be tagged: every /world/map "
                               "is sent in full (3.123)", m.get("map_id"), m.get("map_version"))
            return Response(content=map_json(m), media_type="application/json")
        headers = {"ETag": tag, "Cache-Control": "no-cache"}
        if if_none_match and _not_modified(if_none_match, tag):
            return Response(status_code=304, headers=headers)
        kept = map_body[0]
        if kept is None or kept[0] != tag:
            kept = (tag, map_json(m))
            map_body[0] = kept
        return Response(content=kept[1], media_type="application/json", headers=headers)

    @app.post(prefix + "/sim/house/random", dependencies=[Depends(require_secret)])
    def sim_house_random():
        """3.72: put the simulated robot in one of the 100 ProcTHOR houses the
        sweeps measure on, picked at random -- in place, no restart (the
        twin's "Random house" button). A reset, so kept narrow: the plain
        in-process simulator only, never while anyone drives, never a name
        from the caller. Every refusal changes nothing."""
        from robot.factory import NoOtherHouse, plain_sim_house_swapper
        swapper = plain_sim_house_swapper(robot, world_model)
        if swapper is None:
            raise HTTPException(status_code=409, detail={
                "reason": "not_sim",
                "detail": "only the plain in-process simulator can change house"})
        current = swapper.current
        try:
            name = swapper.pick(RANDOM_HOUSES)
        except NoOtherHouse:
            raise HTTPException(status_code=409, detail={
                "reason": "no_other_house",
                "detail": "no other usable house to change to"})
        # Built before the lock (it takes a while); the check and the swap
        # are under it, so no verb, wheel command or wheel-loop tick can
        # land between "nobody drives" and the new house (3.72 review).
        grid = swapper.build(name)
        # A short wait, not none: the idle wheel loop takes the lock every
        # 50 ms, and a click landing on its tick is not "moving" (review 3).
        if not motion_lock.acquire(timeout=0.5):
            raise HTTPException(status_code=409, detail={
                "reason": "driving", "detail": "the robot is moving; try again once it stops"})
        try:
            now = time.monotonic()
            holder = authority_holder(now)
            since = state["autonomous_at"]
            if holder is not None or state["verb_active"]:
                raise HTTPException(status_code=409, detail={
                    "reason": "driving",
                    "detail": f"{holder or 'a verb'} is driving; try again once it stops"})
            if since is not None and now - since < MISSION_QUIET_S:
                raise HTTPException(status_code=409, detail={
                    "reason": "mission",
                    "detail": (f"the brain drove {now - since:.0f} s ago -- a mission may be "
                               f"running; try again once it ends")})
            swapper.load(grid)
        finally:
            motion_lock.release()
        logger.info("sim house changed: %s -> %s", current, name)
        return {"sim_map": name, "previous": current}

    @app.get(prefix + "/frame", dependencies=[Depends(require_secret)])
    def frame():
        try:
            return robot.get_camera_frame()
        except Exception as e:
            # Backend-agnostic on purpose -- no import of a specific
            # backend's exception type here (e.g. sim/teleop_robot.py's
            # TeleopStall), so this file stays what its docstring promises:
            # unchanged regardless of which backend config/robot.yaml's
            # mode selects. 503 rather than the generic 500 an uncaught
            # exception would otherwise produce: the camera is what's
            # unavailable, not this route or the service around it. Found
            # via a real deployment -- a stalled TeleopRobot's real message
            # ("no frame has ever been pushed...") was getting swallowed
            # into an opaque "Internal Server Error" by the time it reached
            # a mission's log through RemoteRobot.
            raise HTTPException(status_code=503, detail=str(e))

    @app.post(prefix + "/teleop/frame", dependencies=[Depends(require_secret)])
    def teleop_frame(req: TeleopFrameRequest):
        # Duck-typed rather than an isinstance check against TeleopRobot,
        # so this file stays what its own docstring promises: unchanged
        # regardless of which backend config/robot.yaml's mode selects.
        push = getattr(robot, "push_frame", None)
        if push is None:
            raise HTTPException(
                status_code=400,
                detail="This robot is not in teleop mode -- set mode: teleop "
                "in config/robot.yaml (see PLAN-teleop-robot.md). A pushed "
                "frame would otherwise have nothing to read it.",
            )
        return {"received": True, **push(req.image_base64, req.media_type)}

    @app.get(prefix + "/teleop/frames", dependencies=[Depends(require_secret)])
    def teleop_frames(after: int = 0, latest_only: bool = False):
        """3.90 E: the pushed frames newer than `after`, for the brain's walk
        recorder -- every frame received, where `/frame` is only the newest.
        Duck-typed, as `/teleop/frame` is."""
        frames_after = getattr(robot, "frames_after", None)
        if frames_after is None:
            raise HTTPException(status_code=400,
                                detail="This robot is not in teleop mode: it keeps no pushed frames.")
        if latest_only:
            return robot.latest()      # the newest seq and boot_id, no frames
        return frames_after(after)

    @app.get(prefix + "/health")
    def health():
        # 3.251: never a 500 for a non-finite value in any block (null, logged).
        return finite_answer("/health", _health_body())

    def _health_body() -> dict:
        age = time.monotonic() - state["last_command_at"]
        with goal_gen_lock:
            latch, mark = goal_stop["autonomy_stopped"], stop_marks.mark()
            owed = stop_owed.status()
        return {
            "status": "ok",
            "seconds_since_last_command": round(age, 2),
            # R4: how verbs reach the wheels, and the evidence for "one
            # writer" -- under `ros`, verbs sent through the chain and the
            # actuator's posts; a verb executed on the robot directly would
            # not appear in either.
            "drive": {"mode": "ros" if by_velocity else "direct",
                      "verbs_through_ros": getattr(robot, "verbs_through_ros", None),
                      "wheel_posts_from_ros": state["wheel_posts"] if by_velocity else None,
                      # 3.24 G3: whether ROS is alive, and so whether a person's
                      # verbs are running on the direct fallback.
                      "ros_up": ros_up(time.monotonic()) if by_velocity else None,
                      # Which half of ROS is down (spec review 3, V9): the
                      # bridge, or the actuator plugin's posts.
                      "bridge_up": (robot.bridge_up() if by_velocity
                                    and hasattr(robot, "bridge_up") else None),
                      "ros_post_age_s": (round(time.monotonic() - state["last_ros_post_at"], 3)
                                         if by_velocity and state["last_ros_post_at"] is not None
                                         else None)},
            "watchdog_timeout_s": watchdog_timeout,
            # 3.145: the brain's goal lease -- who holds one now, how many
            # lapsed (a brain killed or frozen with a goal driving).
            "goal_lease": lease_status(),
            # 3.452.B: nav2 held at zero while a goal is ended. Description.
            "nav2_hold": nav2_hold_status(),
            "wheel_loop": {**state["wheel_loop"], "period_s": WHEEL_LOOP_INTERVAL_S},
            # 3.34: the motor board's link -- frame age, frames, reboots --
            # for a body that has one; None otherwise. Description only
            # (control/health.py): a quiet board is a fact about the car, not
            # about the release.
            "motor_board": (robot.feedback_status()
                            if callable(getattr(robot, "feedback_status", None)) else None),
            # 3.42: the lidar the robot server reads itself -- packets, CRC
            # failures, revolutions, age. Description only, like the board.
            "lidar": (robot.lidar_status()
                      if callable(getattr(robot, "lidar_status", None)) else None),
            # 3.90 A: the camera stream -- frames, age, reopens. Description
            # only, like the lidar: an unplugged camera is not the release's.
            "camera": (robot.camera_status()
                       if callable(getattr(robot, "camera_status", None)) else None),
            # 3.222: the depth camera -- frames, age, reconnects, the mount.
            # Description only, like the camera.
            "depth": (robot.depth_status()
                      if callable(getattr(robot, "depth_status", None)) else None),
            # 3.252.D: the lights as last sent and the speakers. Description
            # only: a body with no lamps or no speakers is not the release's.
            "lights": (robot.lights_status()
                       if callable(getattr(robot, "lights_status", None)) else None),
            "audio": audio.status(),
            "chirps": chirper.status(),            # 3.252.G: description, not verdict
            # 3.137: the battery ladder -- its level, the last reading, the
            # countdown under Reserve, the power-off's steps. Description only
            # (control/health.py): a flat pack is the car's, not the release's.
            "battery": battery_status(),
            # The single source of truth for the safety threshold this
            # server actually enforces -- see web-twin/index.html's
            # renderWatchdog(), which reads this into state.minDistanceCm
            # so the JS local-brain's own clearance checks and the map's
            # safety-collar drawing stay in sync with whatever
            # config/robot.yaml's safety.min_distance_cm actually is,
            # instead of a second hardcoded constant that can drift from
            # it (PLAN-sim-hardening.md definition of done, item 10).
            "min_distance_cm": min_distance,
            # 3.218: the lidar's self box, or None -- description only.
            "lidar_self_box_cm": (list(safety.self_box_cm)
                                  if safety.self_box_cm is not None else None),
            # 3.274: whether the body carries a lidar (an unusable scan then
            # refuses turns). Description only: a fact of the body, not a
            # fault; RemoteRobot reads it for the brain's own controller.
            "scan_expected": scan_expected_of(robot),
            "mode": mode,
            # Which house the simulator built, so a live test can ask the
            # SERVER what it is standing in rather than trusting its own
            # environment -- the SLAM lap once ran its starter-house route
            # inside the user's house. Read off the world the factory built
            # (sim/maps/__init__.py names it), so it is right for every body
            # standing in a sim house -- `mode: hardware` with the fake motor
            # board included. It used to re-read SIM_MAP only when
            # `mode == "sim"`, so under the fake board it was None and the
            # live suites SKIPPED: 3.33's G4 would have "passed" on five runs
            # of skips (docs-review/SPEC-REVIEW.md, finding 2). None when no
            # sim house stands behind the robot.
            "sim_map": getattr(getattr(robot, "world", None), "map_name", None),
            # Phase M5. Which build answered, for anyone reading a health
            # report rather than a log. Same content as the start-up line.
            "identity": ident,
            # Phase M5. How long since the watchdog loop itself ran. A
            # verdict input for `python -m control.health`, and the only
            # field here that says anything about whether this server's own
            # guard is alive rather than about the robot.
            "seconds_since_watchdog_poll": round(
                time.monotonic() - state["watchdog_polled_at"], 2),
            "watchdog_poll_interval_s": WATCHDOG_POLL_INTERVAL_S,
            # Phase M4. Who last drove, and whether they still hold the
            # robot -- `holder` is None once authority has lapsed on
            # silence, which is a different statement from "nobody has ever
            # driven". The twin shows both beside the watchdog readout.
            "driver": state["driver"],
            "authority_holder": authority_holder(time.monotonic()),
            # 3.163.B: who latched autonomy out (a person's Stop, a lapse),
            # or None. A schedule reads it to skip, and never lifts it.
            "autonomy_latch": _latch_view(latch),
            "stop_mark": mark,          # 3.399.R: read in one hold with the latch
            # 3.448.B: `stop_owed`, and `stop_file` (`ok`, `failed`, `off`: a
            # test's server). Descriptions, never a verdict.
            **owed,
            "refusal_counts": dict(state["refusal_counts"]),
            "wheel_hold": wheel_hold.status(),             # 3.230.C
            "last_refusal": aged(state["last_refusal"]),
            # 3.164: why it last stopped, kept beside the watchdog's record,
            # and whether the watchdog caught the brain hung mid-mission.
            "last_stop_reason": aged(state["last_stop_reason"]),
            "watchdog": watchdog_status(),
            # Which deployment this is, for the twin's environment banner.
            # Unset (production) means the banner never renders, so the
            # same image is safe everywhere -- an environment marks itself
            # rather than the page guessing from a hostname, which breaks
            # the moment a CloudFront domain changes. Empty string, not
            # null, so a client can treat it as a plain falsy string.
            "env_label": env_label,
            # 3.161: the no-go zones this server holds (description only).
            "nogo": _nogo_health(),
            # 3.243 (D4): the stairs guard's state -- never paused silently.
            "stairs": stairs_guard.status(),
            # 3.247 (D4): the tilt guard's -- a trip holds until a person clears it.
            "tilt": tilt_guard.status(),
        }

    def _nogo_health() -> dict:
        with nogo_lock:
            return {"frame_id": nogo_copy["frame_id"], "zones": len(nogo_copy["zones"]),
                    "sent": nogo_copy["sent"]}

    # 3.137: the ladder's internals, for tests to drive and read (no route).
    app.state.tilt_guard = tilt_guard          # 3.247, for tests and drills
    app.state.safety = safety                  # 3.278 (Y8), for tests: the body it judges by
    app.state.stairs_guard = stairs_guard      # 3.278 (Y8), for tests
    app.state.speed_limit = speed_limit        # 3.250, for tests
    app.state.audio = audio                    # 3.252.D, for tests
    app.state.chirper = chirper                # 3.252.G, for tests
    app.state.battery = {"ladder": ladder, "poll": battery_poll, "batt": batt,
                         "settings": battery_cfg, "robot": robot}
    return app


app = create_app(os.environ.get("ROBOT_CONFIG_PATH") or None)     # "" is unset (3.273)
