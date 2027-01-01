# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
brain_server.py

Phase B2 -- the brain as a service.

Runs on :8001 next to robot/server.py on :8000 (both on the Pi, in the
target topology) and owns exactly one thing: the autonomy loop. It drives
a MissionRunner as an asyncio background task, so a mission survives the
HTTP request that started it -- which is the point. Today the browser IS
the loop, so backgrounding the phone's tab halts autonomy.

    POST /mission/start   {"target_object": "red backpack",
                           "mission_time_limit_s": 600,   # optional (3.70)
                           "policy": "frontier" | "vision" | "tiered",
                           "fault": "none"}
    POST /mission/stop    always available, always stops the robot too
    GET  /mission/status  what the loop is doing right now
    GET  /mission/reading what the last analysed frame read, with its picture (3.275)
    POST /recording/frame save one frame of a Robot-view walk, for replay
    GET  /health

Viewing and deleting recorded walks after the fact (GET/DELETE
/recording/walks/...) is deliberately NOT here -- see
control/admin_server.py's docstring for why it is a separate process rather
than more routes on this one.

**Two processes, not one** (PLAN-brain-relocation.md, "Why not one
process"): a synchronous block in the agent loop would block the event
loop robot/server.py's watchdog polls on, and merging them would break
the brain/robot separation the project has kept since Phase 0. The cost
is a localhost round trip per call, against a loop that spends seconds
waiting on vision.

ROUTE_PREFIX (env var, unset/empty by default): prepended to every route
below, same mechanism and reason as robot/server.py's -- lets a second
instance of this file share the twin's load balancer with its own
non-colliding paths instead of needing a load balancer of its own
(cloudformation/teleop-brain.yaml, PLAN-teleop-robot.md).

This module pulls in nothing from sim/ -- no simulator, no backend, no
robot server -- and touches robot/ only for the interface and the
SafetyViolation type that is part of it. The robot is reachable only
through control/remote_robot.py. That is what makes "brain on the Pi" and
"brain on the MacBook" a config difference rather than a code difference,
and tests/test_brain_server.py asserts the import surface directly.

`policy: "vision"` hands each decision to the model via
brain/navigate.py, and needs both `brain.vision_url` and a backend whose
frames carry pixels (every backend since S2, 2026-08-31). `policy:
"tiered"` is the same call wrapped in brain/tiered.py's trigger discipline
(P2): a local detector + CLIP pipeline looks at every frame for free and
the paid call goes out only on a trigger (`mission_start`,
`candidate_sighting`, `cold_search`, `staleness`) and once at arrival to
confirm identity. **Those models
run in THIS process**, which is why the pipeline is built at mission
start rather than on the first tick: `ultralytics`/`torch` are optional
(requirements-perception.txt), and a missing one has to be a 400 naming
it, never a vision failure discovered three ticks into a mission that is
already driving a robot.

`fault` runs one of control/drills.py's failsafe drills instead of a
normal mission -- the only way to demonstrate B3.2 and B3.3 from the twin,
since neither can be provoked by pressing anything. See that module.

Failsafe B3.3 lives here: the loop's own dead-man. If a tick doesn't
return within `tick_timeout_s`, the robot is stopped and the mission ends
failed. This is distinct from robot/server.py's watchdog (B3.1), which
cannot see a loop that is alive but stuck, and from the runner's vision
budget (B3.2), which only sees calls that return or time out.
"""

import asyncio
import math
import base64
import binascii
import functools
import hmac
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import httpx
import yaml
from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field

from brain.goal_policy import rooms_prior_informative, shipped_rooms_prior
from brain import room_prior as room_prior_mod
from brain.request import check_hint, parse as parse_request
from brain.navigate import MAX_TARGET_CHARS, room_label_fn_for, vision_fn_for
from brain.perceive import (DEFAULT_CLIP, DEFAULT_DETECTOR,
                            DEFAULT_MATCH_PROBABILITY, PerceptionUnavailable)
from brain.tiered import parse_frame_vote, tiered_vision_fn_for
from brain.stairs import VLM_TARGET, settings_from_config as stairs_settings, vlm_confirmer
from brain.choice_log import ChoiceLog
from brain.floor_eye import floor_camera_of
from brain.intervention_log import FILE_NAME as INTERVENTION_FILE, InterventionLog
from brain import room_labels as room_labels_mod
from brain import room_names as room_names_mod
from brain import what_i_saw as what_i_saw_mod
from brain import last_seen as last_seen_mod
from brain.inventory import carry_seq_of
from control import drills
from control import nogo_store as nogo_store_mod
from world import nogo as nogo_mod
from control.brain_config import load_allowed_origins, load_brain_config
from control.inventory_store import _slug, inventory_store_from_config
from control import inventory_store as inventory_store_mod
from control import mission_policies
from control.mission_runner import CANCEL_REASONS, LOOP_CANCELLED_NOTE, MAX_REQUEST_CHARS, MissionRunner
from control.reconfirm import CloudWatch, Reconfirmer, health_probe
from control.recording_routes import (  # noqa: F401 -- re-exported, see above
    FRAME_SUFFIX,
    MAX_FRAME_BYTES,
    MAX_FRAMES_PER_WALK,
    WALK_NAME,
    FinishWalkRequest,
    RecordFrameRequest,
    mount_recording_routes,
)
from control.remote_robot import (DEFAULT_DRIVER, MoveDoor, RemoteRobot, RobotTransportError, StartRefused,
                                  StartUnanswered)
from control.scheduler import (AUTONOMY_LAPSED, BATTERY_NOT_NORMAL, DISABLED, MISSION_RUNNING, NOT_ALLOWED_HERE,
                               NOT_DOCKED, PERSON_HOLDING, PERSON_STOP_LATCHED, ROBOT_UNREACHABLE,
                               ROS_NOT_READY, START_REFUSED, Scheduler, ScheduleStore, SkipStart,
                               TICK_S, validate as validate_schedules)
from control.stream_recorder import MissionRecorder, StreamRecorder, record_name
from control.walk_store import METRICS_PREFIX
from control.remote_navigator import RemoteNavigator
from control.shutdown_stop import ShutdownStop
from control.stop_sent import GIVEN_UP_S, StopSent
from control.remote_world import RemoteWorld
from control.walk_store import LocalWalkStore, walk_store_from_config
from robot.identity import (
    configure_logging, current_mission_id, git_revision, log_identity, mission_headers,
    set_mission_id,
)
from brain import dock as docking
from robot.interface import DRIVER_MANUAL, RobotInterface, driver_priority
from world.interface import NullWorld, WorldInterface

logger = logging.getLogger("brain_server")
# 3.81.E: how long a start waits for the ended mission to finish closing.
PREVIOUS_CLOSE_WAIT_S = 10.0
# 3.448: how long a Stop's answer waits for the robot server's, under the page's
# own 3 s (STOP_SAY_MS); and how long a start waits for a `/stop` still out.
STOP_ANSWER_S = 2.5
STOP_OUT_WAIT_S = 10.0
CLAIM_WAIT_S = 5.0              # 3.53: a Stop's claim on the late check, for the end's last act
WAIT_STEP_S = 0.005
# 3.434.B: every wait in the shutdown hooks runs to one deadline, this long after
# the first begins: an ended mission's stop, saw, debrief (3.359) and record, and
# the no-go keeper. 3.434.F: a mission still running is ended first, and its end
# waited for the same way. It covers the hooks only. uvicorn takes 0.2 s and waits
# for open connections before them: 1 s under service/tunnel/run.sh, the only
# launcher that passes a limit, so 7.2 s in all under the 8 s it gives the brain.
END_SHUTDOWN_WAIT_S = 6.0
# Of that, the last part: kept for the saw writer's flush and the record's last
# writes, so no wait before them can use it all.
END_WRITE_S = 1.0
# How long the record waits for an end just begun to note its last rows.
END_SETTLE_S = 0.2
# 3.161.B K2: the no-go keeper's poll, its backoff after a failed send (the
# last step repeats for ever), and how often a repeated failure at the cap is
# logged again.
NOGO_KEEP_POLL_S = 2.0
NOGO_BACKOFF_S = (1.0, 2.0, 4.0, 8.0, 16.0, 30.0)
NOGO_REPEAT_LOG_S = 60.0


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


def _encodable(secret: str) -> bool:
    """False for a str with a lone surrogate (a stray non-UTF-8 byte in the
    secrets file, which POSIX decodes as `\\udcXX`): it has no UTF-8 bytes.
    The brain's copy of `robot/secret_gate.encodable` (the brain loads no
    robot module beyond its contracts, tests/test_brain_server.py)."""
    try:
        secret.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def refuse_unusable_secret(environ=None) -> None:
    """3.267 open work 7: refuse to start on an APP_SHARED_SECRET with no
    UTF-8 bytes; every gated request would be refused."""
    environ = os.environ if environ is None else environ
    value = environ.get("APP_SHARED_SECRET", "")
    if value and not _encodable(value):
        raise RuntimeError(
            "APP_SHARED_SECRET is not valid UTF-8 (a stray byte in the secrets file?): every "
            "gated request would be refused. Rewrite it as UTF-8 text.")
    if value and not value.strip():
        logger.warning("APP_SHARED_SECRET is blank: every gated route answers 401 until it is set")


# 3.366.D: the board metrics file is replaced each second; older than this
# and the twin is told it is stale (the logger is down or stuck).
METRICS_STALE_S = 5.0
METRICS_MAX_BYTES = 1 << 20


def _read_metrics(path: str):
    """(the latest metrics dict, None) or (None, why). Never raises."""
    try:
        with open(path, "rb") as f:
            raw = f.read(METRICS_MAX_BYTES + 1)
    except FileNotFoundError:
        return None, "no metrics file yet"
    except OSError as e:
        return None, f"{type(e).__name__}: {e}"[:200]
    if len(raw) > METRICS_MAX_BYTES:
        return None, "metrics file too large"
    try:
        latest = json.loads(raw.decode("utf-8"), parse_constant=lambda _: None)
    except (UnicodeDecodeError, ValueError) as e:
        return None, f"unreadable metrics file: {type(e).__name__}"
    if not isinstance(latest, dict):
        return None, "metrics file is not an object"
    # The answer's own keys win over the file's (configured/stale/age_s).
    for key in ("configured", "stale", "age_s", "error"):
        latest.pop(key, None)
    return latest, None


def require_secret(x_app_secret: str = Header(default="")):
    """Same gate, same env var as robot/server.py's (a blank secret admits
    no one at both, 3.267 open work 7 here, open work 8 there) --
    this process is reachable on the LAN too, and anyone who can start a
    mission can drive the robot. Inert when APP_SHARED_SECRET is unset,
    which is how local dev and the test suite run. /health stays open.
    Constant time, as bytes (Y19 S1), like the robot's, and a non-ASCII
    secret in either form a client sends it (`_secret_matches`, 3.267 open
    work 6)."""
    expected = os.environ.get("APP_SHARED_SECRET", "")
    if not expected:
        return
    # 3.267 open work 7: blank or with no UTF-8 bytes admits no one (the walks
    # gate's rule), never a 500; else either form (`_secret_matches`).
    if not expected.strip() or not _encodable(expected) or not _secret_matches(x_app_secret, expected):
        raise HTTPException(status_code=401, detail="Missing or invalid x-app-secret header.")


def _bind_host(argv, environ) -> str:
    """The host uvicorn was told to bind: `--host H` / `--host=H` on its
    command line, else UVICORN_HOST, else its default. The app cannot see
    its own socket, so the command line is what there is. Best effort: a
    programmatic `uvicorn.run(host=...)`, `--uds`/`--fd` or gunicorn is
    not seen and reads as loopback."""
    for i, arg in enumerate(argv):
        if arg == "--host" and i + 1 < len(argv):
            return argv[i + 1].strip()
        if arg.startswith("--host="):
            return arg[len("--host="):].strip()
    return (environ.get("UVICORN_HOST") or "127.0.0.1").strip()


def _is_loopback(host: str) -> bool:
    import ipaddress
    host = host.strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:             # a hostname (`127.example.com`) may resolve anywhere
        return False


def refuse_open_lan(argv=None, environ=None) -> None:
    """Y19 item 1 (3.285): the brain, like the robot's `refuse_open_hardware`,
    is never served open to the LAN by accident. Anyone who can start a
    mission here drives the robot through the robot's own gate, so a bind
    that is not loopback refuses to start without APP_SHARED_SECRET, unless
    the person says so in exactly `PICAR_INSECURE=1`. A loopback bind (the
    suite, local dev, service/tunnel/run.sh) is unchanged. Imports nothing
    from robot/ (CLAUDE.md rule 5)."""
    import sys
    argv = sys.argv if argv is None else argv
    environ = os.environ if environ is None else environ
    host = _bind_host(argv, environ)
    if _is_loopback(host) or environ.get("APP_SHARED_SECRET", "").strip():
        return
    if environ.get("PICAR_INSECURE") == "1":
        logger.warning("brain bound to %s with no APP_SHARED_SECRET: every route is OPEN "
                       "(PICAR_INSECURE=1)", host)
        return
    raise RuntimeError(
        f"the brain refuses to start on {host} without APP_SHARED_SECRET: anyone who can "
        "reach this port could start a mission and drive the robot. Set APP_SHARED_SECRET "
        "(service/tunnel/run.sh does, from ~/.vision-picar-local-secrets), bind to "
        "127.0.0.1, or set PICAR_INSECURE=1 to run open on purpose.")


# A Robot-view walk, arriving one frame at a time from the phone. The
# frames land in a directory sim/replay_robot.py can play back, and each
# one's live /navigate answer is appended to walk.jsonl beside them -- so a
# replay can be compared against what the service said at the time, on the
# same pixels.
# The walk naming contract, the frame models and the two write routes now
# live in control/recording_routes.py so the recordings Lambda can mount the
# same code -- see that module's docstring for why the write path follows
# the storage rather than the brain. Re-exported here because this module
# was their home and both tests and callers still import them from it.
# 3.399.R: why a person's start began nothing, for the page to say in its own
# words: the robot server's four, and this brain's two. Its `voided` can only
# mean that the answer was given up on, so it is told as `no_answer`.
NO_ANSWER, WAITING = "no_answer", "waiting"
START_REFUSALS = {
    "stopped_since": "A Stop came after this Start. Tap Start again.",
    "restarted": "The robot restarted after this page last heard from it. Tap Start again.",
    "no_mark": "A person's Stop holds, and this page cannot say it saw it. Reload the page, "
               "then tap Start again.",
    NO_ANSWER: "The robot did not answer the Start, so nothing was started. Tap Start again.",
    WAITING: "The robot has not answered about the last Start yet, so nothing was started. "
             "Try again in a moment.",
}


class StartNotMade(HTTPException):
    """3.399.R: a start refused with nothing begun and nothing lifted. An old
    page reads `detail`; a new one reads `refused` and `stop_mark`."""

    def __init__(self, refused: str, mark: Optional[dict] = None):
        super().__init__(status_code=503 if refused in (NO_ANSWER, WAITING) else 409,
                         detail=START_REFUSALS[refused])
        self.refused, self.mark = refused, mark


class StopStillOut(HTTPException):
    """3.448: a start refused because an earlier `/stop` has no answer yet: handled
    late, it would end the new mission's move."""

    def __init__(self):
        super().__init__(status_code=503, detail="The robot has not answered the last Stop yet, so "
                         "nothing was started. Tap Start again in a moment.")


async def _until_set(event, by: float) -> bool:
    """Whether `event` was set by `by` (monotonic). On the event loop: the thread
    pool can be full of requests to a robot server that does not answer (3.448)."""
    while not event.wait(0):
        left = by - time.monotonic()
        if left <= 0:
            return False
        await asyncio.sleep(min(WAIT_STEP_S, left))
    return True


class PageStopMark(BaseModel):
    """3.399.R: the robot server's count of persons' Stops, and its run, as
    the page held them when Start was tapped."""
    run: str = Field(max_length=64)
    count: int = Field(ge=0)


class MissionStartRequest(BaseModel):
    target_object: Optional[str] = None
    target_room: Optional[str] = None
    mission: Optional[str] = None
    # 3.70 E4: the step backstop is derived from the time limit; a value here
    # overrides it (a harness or a sweep), and still ends `out_of_budget`.
    max_steps: Optional[int] = None
    # 3.70 E4: this mission's time limit, in seconds, over the config's
    # `mission_time_limit_s` (a live demo or a sweep sets its own).
    mission_time_limit_s: Optional[float] = Field(default=None, gt=0, le=86400)
    policy: str = "frontier"
    # 3.70 Part A: "find" (a target or a room) or "survey" (no target: map
    # the house and label its rooms; explore only). Checked by MissionRunner.
    job: str = "find"
    # Which model answers /navigate for this mission (policy: "vision" only).
    # Omitted falls back to brain.navigate_model_id, then to the vision
    # service's own default. Validated against the service's published
    # allow-list at start -- see _validate_navigate_choices().
    model_id: Optional[str] = None
    # Which wording of the /navigate prompt this mission runs. Same three-step
    # fallback and the same start-time validation as model_id, for the same
    # reason: the 3x3 matrix in CLAUDE.md moved one model's FORWARD rate from
    # 0.000 to 1.000 by wording alone, so a mission that cannot name its
    # variant is a mission whose result cannot be attributed.
    #
    # This field is also why extra="forbid" is on this model. The twin has
    # been sending prompt_variant on "Drive via brain" since the picker
    # shipped, and pydantic's default is to DROP an unknown field silently:
    # the mission ran the service default while the UI said otherwise, which
    # is precisely the NavigateModelId trap the Stage 0 notes record. An
    # unknown field is now a 422 naming it.
    prompt_variant: Optional[str] = None
    # One of control/drills.FAULTS. Breaks exactly one thing so a failsafe
    # can be watched firing; "none" is an ordinary mission.
    fault: str = "none"
    # 3.88 A: ask mode for this mission (explore's search only), over the
    # config's `explore_ask`. Omitted follows the config.
    explore_ask: Optional[bool] = None
    # 3.399.R: the page's Stop mark at its tap, and the IDs of its own Stops
    # tapped before it. Passed to the robot server, which decides.
    stop_mark: Optional[PageStopMark] = None
    own_stops: list[str] = Field(default_factory=list, max_length=64)
    # 3.90 E: "combine frames" for this mission (policy: tiered only): "off",
    # "2of3" or "3of5", over the config's `tier_frame_vote`.
    frame_vote: Optional[str] = None
    # 3.90 E: record this mission's frame stream as a walk of this name (the
    # twin's "Record this walk" under Drive via brain). The brain drains the
    # teleop body's frames itself, so the phone uploads each frame once.
    record_walk: Optional[str] = None
    # 3.373.B: `false` keeps this mission out of the mission record
    # (brain.mission_record); omitted follows the config.
    record: Optional[bool] = None
    # 3.176: a find's room hint, {"type": <vocabulary type>} or {"name": <a
    # room named on the saved map>} (brain/request.py `check_hint`). It orders
    # explore's goals by the room policy's prior; it never ends a mission by itself,
    # and it is not `target_room` (a mission to reach a room).
    room_hint: Optional[dict] = None
    # 3.176: the sentence the find was asked in, kept in the status and the
    # report for the record; it changes nothing the mission does.
    request: Optional[str] = Field(default=None, max_length=MAX_REQUEST_CHARS)

    model_config = ConfigDict(extra="forbid")


class RequestParseRequest(BaseModel):
    """3.176: a sentence to read as a find (`POST /mission/request/parse`)."""
    text: str = Field(max_length=MAX_REQUEST_CHARS)

    model_config = ConfigDict(extra="forbid")


class NoGoRequest(BaseModel):
    """3.161: one person's edit of the no-go zones, on the saved map they saw."""
    frame_id: Optional[str] = None
    op: str                           # add | delete | clear
    rev: Optional[int] = None         # the zones' revision the person saw
    zone: Optional[dict] = None       # {x0, y0, x1, y1} (house frame, metres)
    line: Optional[list] = None       # [[x_m, y_m], [x_m, y_m]]: a wall
    zone_id: Optional[str] = None


class RoomNamesRequest(BaseModel):
    """3.160: one person's edit of the room names, against the map they saw."""
    frame_id: Optional[str] = None
    map_version: Optional[int] = None
    op: str
    room: Optional[str] = None       # "c<cut id>" or "s<stored index>"
    other: Optional[str] = None
    name: Optional[str] = None
    line: Optional[list] = None      # [[x_m, y_m], [x_m, y_m]]
    index: Optional[int] = None
    cut_hash: Optional[str] = None   # the cut the edit was drawn on (preferred to map_version)
    rev: Optional[int] = None        # the names' revision the person saw


class GoalPickRequest(BaseModel):
    """3.88 A: a person's pick of explore's next goal -- one candidate of
    the open choice, by the ids `/mission/status` publishes. Its own message:
    never the person's map goal (`/world/goal`)."""
    choice: int = Field(ge=1)
    candidate: str = Field(min_length=1, max_length=32)

    model_config = ConfigDict(extra="forbid")


def _validate_navigate_choices(model_id: Optional[str], prompt_variant: Optional[str],
                               vision_url: str, secret: Optional[str],
                               timeout_s: float) -> None:
    """Reject an unusable model or prompt variant at mission start rather
    than mid-tick.

    Without this, a bad value becomes a 400 from the vision service *inside*
    a tick, which counts against failsafe B3.2's vision-failure budget: the
    mission limps through three failures and then dies reporting "vision
    failed 3 times", which says nothing about the actual cause and costs
    three round trips to say it.

    Neither allow-list is duplicated here. Both live in the vision service
    (vision_core.NAVIGATE_MODEL_CHOICES and NAVIGATE_PROMPT_VARIANTS,
    published together at GET /navigate/models), and this asks that service
    what it accepts -- one HTTP call per mission start, covering both axes,
    against lists that keep changing as Bedrock's catalogue and this
    project's wording experiments do. A copy in control/ would be wrong the
    first time either grew and nobody thought to update two places.

    A service that cannot answer is NOT treated as a rejection: an unknown
    value is a caller error, but an unreachable models endpoint is an outage,
    and refusing to start a mission because a *validation* call failed would
    turn a soft problem into a hard one. The mission proceeds and the normal
    B3.2 budget covers whatever happens next. The same rule covers a service
    too old to publish `prompts` at all: an empty list is "could not ask",
    not "nothing is allowed".
    """
    if not model_id and not prompt_variant:
        return
    url = vision_url.rstrip("/") + "/navigate/models"
    headers = {**({"x-app-secret": secret.encode("utf-8")} if secret else {}),
               **mission_headers()}              # Y18 (3.309): x-mission-id
    try:
        with httpx.Client(timeout=timeout_s) as client:
            resp = client.get(url, headers=headers)
        resp.raise_for_status()
        body = resp.json()
        allowed = {m["id"] for m in body.get("models", []) if "id" in m}
        prompts = {p for p in body.get("prompts", []) if isinstance(p, str)}
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        logger.warning("Could not verify model_id %r / prompt_variant %r against %s: %s",
                       model_id, prompt_variant, url, e)
        return
    if model_id and allowed and model_id not in allowed:
        raise ValueError(
            f"model_id {model_id!r} is not offered by the vision service. "
            f"Available: {', '.join(sorted(allowed))}."
        )
    if prompt_variant and prompts and prompt_variant not in prompts:
        raise ValueError(
            f"prompt_variant {prompt_variant!r} is not offered by the vision "
            f"service. Available: {', '.join(sorted(prompts))}."
        )


# Which policies reach the cloud vision service, and therefore need a
# vision_url, a target object and a validated model/wording: those whose
# registered `MissionPolicy` says `needs_vision_fn` (control/mission_policies.py;
# 3.317 asks the live registry, so a policy registered later is served too).
# "tiered" reaches it far less often (that is the whole point of P2), but
# "less often" is not "never" -- mission_start alone guarantees one call.
def _policy_needs_cloud(name) -> bool:
    """Whether the policy registered under `name` hands its decisions to the
    vision service. An unknown name is not a cloud mission (it is refused at
    start; a runner a test hands in may name anything)."""
    try:
        return bool(mission_policies.policy_for(name).needs_vision_fn)
    except ValueError:
        return False


async def _tick_within(work, timeout_s: float):
    """`await asyncio.wait_for(work, timeout_s)`, except that a cancel is
    never lost. Python 3.10's wait_for (the Jetson's) returns the result when
    the work finished in the same loop turn as the cancel, swallowing it:
    a Stop that landed as a tick ended left the mission running (found on
    the board, 2026-11-01). asyncio.wait raises the cancel on every version.
    The tick's thread runs on either way, as it did under wait_for."""
    fut = asyncio.ensure_future(work)
    try:
        done, _ = await asyncio.wait({fut}, timeout=timeout_s)
    except asyncio.CancelledError:
        if fut.done() and not fut.cancelled() and fut.exception() is not None:
            # The tick failed in the same turn as the Stop: logged, not lost.
            logger.error("tick failed as the mission loop was cancelled",
                         exc_info=fut.exception())
        fut.cancel()
        raise
    if not done:
        fut.cancel()
        raise asyncio.TimeoutError
    return fut.result()


def _perception_available() -> bool:
    """Whether this process COULD build a tiered mission's pipeline.

    `find_spec`, not an import: importing torch costs seconds and this is
    answered inside a health check the twin polls. The question being
    answered is "is the package installed", which find_spec answers
    exactly; whether the weights then load is a mission-start question and
    stays one -- _tiered_vision_fn() is the thing that actually knows.

    Reported so the twin can say the policy is unavailable BEFORE the
    operator picks it, rather than only after a 400. It is a description,
    never a verdict: control/health.py owns what "unhealthy" means, and a
    brain with no perception extras installed is a perfectly healthy brain
    for the other two policies.
    """
    from importlib.util import find_spec

    try:
        return all(find_spec(m) is not None
                   for m in ("ultralytics", "open_clip", "torch"))
    except (ImportError, ValueError):
        # find_spec raises on a half-installed package rather than
        # returning None. Same answer either way: it cannot be used.
        return False


def _frames_are_simulated(robot: RobotInterface) -> bool:
    """Does this robot's camera show a raycaster render?

    Asked once, at mission start, because it decides which perception the
    tiered policy may use -- and 1.12 makes that a rule rather than a
    preference: no detector runs on a render. Read off the frame's own
    `metadata.source`, which is PROVENANCE: `MockRobot` stamps "sim" and
    nothing with a real camera does. Using provenance to pick a perception
    source is what the field is for; a policy deciding where to drive on it
    would not be.

    Any failure answers False -- "assume a real camera" -- because the cost
    of that mistake is loading models that then see nothing, and the cost of
    the opposite is steering a real robot on detections nobody measured.
    """
    try:
        frame = robot.get_camera_frame()
    except Exception:  # noqa: BLE001 -- see docstring
        return False
    return (frame.get("metadata") or {}).get("source") == "sim"


def _frame_source(robot: RobotInterface) -> Optional[str]:
    """3.227: the probe frame's `metadata.source` ("sim" for the simulator,
    "" for a camera that names none), or None when no frame could be read.
    `_frames_are_simulated` folds None into "a real camera" for the tiered
    policy; plain explore's find refuses its start on None instead."""
    try:
        frame = robot.get_camera_frame()
    except Exception:  # noqa: BLE001 -- answered None, see the docstring
        return None
    if not isinstance(frame, dict):
        return None
    meta = frame.get("metadata")
    return str((meta if isinstance(meta, dict) else {}).get("source") or "")


# sim/renderer.py's FPV_FOV, in degrees. Copied, not imported: control/ never
# imports the simulator (CLAUDE.md rule 5); tests/test_tiered_frames.py pins it.
SIM_HFOV_DEG = 60.0


def _local_vlm_secret(config: dict, secret: Optional[str]) -> Optional[str]:
    """`LOCAL_VLM_SECRET`, else the brain's own `APP_SHARED_SECRET` -- but
    that one only to a service on this machine: it gates the robot too, and
    the client sends it over plain HTTP (bug pass, 2026-10-14)."""
    if "LOCAL_VLM_SECRET" in os.environ:
        return os.environ["LOCAL_VLM_SECRET"]
    from urllib.parse import urlparse
    host = urlparse((config.get("tier_local_vlm_url") or "").strip()).hostname
    return secret if host in ("127.0.0.1", "localhost", "::1") else None


def _local_identity_fn(target: str, config: dict, secret: Optional[str]):
    """3.80.C: the client for the local VLM service, or None when no URL is
    configured. Built per mission (it holds the target) and closed with the
    policy. Never probed here: a VLM that is absent at arrival hands the
    question to the cloud, so a mission never waits on it to start."""
    url = (config.get("tier_local_vlm_url") or "").strip()
    if not url:
        return None
    from brain.local_vlm import LocalVLMClient
    return LocalVLMClient(url, target, secret=secret,
                          deadline_s=config["tier_local_timeout_s"],
                          frame_640=bool(config.get("tier_local_frame_640", False)))


def _frames_reader(robot):
    """3.90 E: the body's kept-frames read and its latest-seq probe --
    `RemoteRobot.teleop_frames` / `teleop_latest` over HTTP, or
    `TeleopRobot.frames_after` / `latest` in process. A body with neither
    keeps no frames to record."""
    fetch = getattr(robot, "teleop_frames", None) or getattr(robot, "frames_after", None)
    latest = getattr(robot, "teleop_latest", None) or getattr(robot, "latest", None)
    if fetch is None or latest is None:
        raise ValueError("record_walk records a teleop body's frame stream "
                         "(mode: teleop); this robot keeps no frames.")
    return fetch, latest


# 3.373.B: config keys whose value meta.json never holds.
_SECRET_KEY = ("secret", "password", "token", "api_key", "credential")


def _record_config(config: dict) -> dict:
    """The brain config as loaded, for a record's meta.json, without any
    secret's value."""
    return {k: ("(set)" if v and any(w in k.lower() for w in _SECRET_KEY) else v)
            for k, v in config.items()}


_DIRTY: dict = {}


def _git_dirty() -> Optional[bool]:
    """Whether this checkout has changes not committed; None when git cannot
    say. Read once a process (review: never seconds on every start), as the
    revision is."""
    if "v" not in _DIRTY:
        _DIRTY["v"] = _read_git_dirty()
    return _DIRTY["v"]


def _read_git_dirty() -> Optional[bool]:
    import subprocess
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"],
                             cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             capture_output=True, text=True, timeout=3)
    except Exception:  # noqa: BLE001 -- a description, never a refusal
        return None
    return bool(out.stdout.strip()) if out.returncode == 0 else None


def _record_meta(req, runner, config: dict, robot) -> dict:
    """3.373.A's meta.json fields known at a mission's start: what it is,
    the body, the build and the full config. Robot reads are descriptions:
    a failure leaves its field out, never refuses the start."""
    from robot.identity import identity
    try:
        health = robot.get_health()
    except Exception as e:  # noqa: BLE001
        health = {"unreadable": str(e)[:200]}
    mode = health.get("mode") if isinstance(health, dict) else None
    sim_map = health.get("sim_map") if isinstance(health, dict) else None
    # An in-process body (a harness, the suite) has no /health: its world says.
    sim_map = sim_map or getattr(getattr(robot, "world", None), "map_name", None)
    body = (f"sim:{sim_map}" if sim_map else mode) or f"in-process:{type(robot).__name__}"
    return {"kind": "survey" if req.job == "survey" else "find",
            "mission_id": current_mission_id(), "report_id": getattr(runner, "report_id", None),
            "job": req.job, "target_object": req.target_object,
            "target_room": req.target_room, "request": req.request,
            # 3.373.L: this mission's own, for a replay (not the config's).
            "room_hint": getattr(runner, "room_hint", None),
            "explore_ask": getattr(getattr(runner, "agent", None), "ask", None) is not None,
            "policy": req.policy, "model_id": req.model_id,
            "frame_vote": req.frame_vote, "fault": req.fault,
            "time_limit_s": getattr(runner, "mission_time_limit_s", None),
            "body": body, "identity": {**identity("brain"), "dirty": _git_dirty()},
            "brain_config": _record_config(config),
            "robot_health_at_start": health}


def _ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def _floor_camera_for(config: dict):
    """The camera's floor geometry for explore, arrival and (3.460.C) the
    inventory, or None (3.365's Thermos finding 4): built only when a switch
    that reads it is on, so a hand-built config without the camera keys still
    starts. Each reader goes by its own switch, never by being handed this."""
    if "on" in (config.get("explore_floor_range"), config.get("arrival_low_target"),
                config.get("inventory_sight")):
        return floor_camera_of(config)
    return None


def _tiered_vision_fn(target: str, cloud_vision_fn, config: dict,
                      simulated: bool = False, confirm_vision_fn=None,
                      local_secret: Optional[str] = None):
    """Wrap the cloud vision_fn in brain/tiered.py's trigger discipline.

    **This is where the optional heavy dependencies are actually loaded**,
    and it is deliberately on the mission-start path rather than the first
    tick. `ultralytics` and `torch` are kept out of requirements.txt on
    purpose (brain/perceive.py's own note: a multi-gigabyte install that
    no automated test may need), so a checkout that has never installed
    requirements-perception.txt is a normal state, not a broken one -- and
    the honest answer to it is a 400 naming the missing package before a
    single motor turns.

    Discovering it inside a tick would be much worse than merely late: a
    `PerceptionUnavailable` there is counted by failsafe B3.2 as a vision
    failure, so the mission would limp through three of them and die
    reporting "vision unavailable 3 times in a row" -- the same
    diagnose-the-wrong-thing failure `_validate_navigate_choices()` was
    written to prevent for model ids, with a robot standing in a room for
    the duration.
    """
    kwargs = {
        "consecutive_frames": config["tier_consecutive_frames"],
        "sighting_span_s": config["tier_sighting_span_s"],
        "frame_vote": parse_frame_vote(config["tier_frame_vote"]),
        "cold_search_after": config["tier_cold_search_after"],
        # 0 in config means "off"; the policy takes None for that, because
        # a 0cm bar would fire on every frame rather than never.
        "cold_search_after_cm": (config["tier_cold_search_after_cm"] or None),
        "async_cloud": bool(config["tier_async_cloud"]),
        "hold_goal": bool(config["tier_hold_goal"]),
        "steer_on_sight": bool(config["tier_steer_on_sight"]),
        "spin_guard_after": config["tier_spin_guard_after"],
        "hold_bearing": bool(config["tier_hold_bearing"]),
        "hold_bearing_max_m": config["tier_hold_bearing_max_m"],
        "stale_after": config["tier_stale_after"],
        "max_calls": config["tier_max_calls"] or None,
        # 1.11a, reported and not enforced -- see brain/tiered.py's
        # corroboration block. It changes no decision; it puts a number on
        # the panel and in the walk so the next walks measure it.
        "corroboration_bar": config["tier_corroboration_bar"],
        # 3.56: the arrival confirmation's own client (None: the triggers').
        "confirm_vision_fn": confirm_vision_fn,
        "local_no_below": config["tier_local_no_below"],
        "local_max_unable": config["tier_local_max_unable"],
        "local_band_low": config["tier_local_band_low"],
        # 3.94.D: the behavior tree's order and numbers (validated at load).
        "tree": config["tier_tree"],
        # 3.91.C: a no about a candidate, remembered (`tier_remember_no`).
        "remember_no": config["tier_remember_no"],
        "reject_hold_s": config["tier_reject_hold_s"],
        "reject_move_m": config["tier_reject_move_m"],
        "reject_turn_deg": config["tier_reject_turn_deg"],
        "no_box_range": tuple(config["tier_no_box_range"]),
    }
    # 3.80.C: the local VLM tier at arrival, when a URL is configured; 3.80.D:
    # the same client for every frame's question, asking where as well.
    local = _local_identity_fn(target, config, local_secret)
    if local is not None:
        # 3.80.P: a local tier's questions are free; the cloud-only pace stays.
        kwargs["local_cold_search_after"] = config["tier_local_cold_search_after"]
    try:
        kwargs["local_identity_fn"] = local
        # 3.152: an absent VLM is held down and probed back on its /health.
        if local is not None and hasattr(local, "healthy"):
            kwargs["local_health_fn"] = local.healthy
            kwargs["local_probe_s"] = config["tier_local_probe_s"]
        kwargs["local_sighting_fn"] = (functools.partial(local.ask, box=True)
                                       if local is not None else None)
        # 3.80.F: the local tier's direction, and YOLOE + CLIP's candidate steer.
        kwargs["local_direction_fn"] = (local.direction
                                        if local is not None and config["tier_local_direction"]
                                        else None)
        # The candidate's steer covers the band question to the local tier; with
        # no local tier there is no such question, and the policy stays as it was.
        # 3.80.G: under an explore search a cloud failure ends nothing.
        kwargs["cloud_errors_fatal"] = config["tier_search"] != "explore"
        kwargs["steer_on_candidate"] = (local is not None
                                        and bool(config["tier_steer_on_candidate"]))
        if simulated:
            # 1.12, built at last (PLAN-ros-alignment.md R1): the simulator
            # reports what its geometry says is visible, and nothing loads YOLO
            # or CLIP to look at a raycaster wall. Before this a tiered mission
            # on the Sim tab ran both models on renders -- forbidden, and blind,
            # so the tier could never steer there. The panel's Models line reads
            # "sim ground truth", and every tier frame carries `synthesised`.
            from brain.perceive import FrameReportedPipeline

            # 3.80.O's evaluation switch, off unless set: perception blind to
            # the target, so only the local tier can find it.
            pipeline = FrameReportedPipeline(
                target, blind=os.environ.get("SIM_PERCEPTION_BLIND", "") == "1")
            # 3.80.D: a local VLM's box is read in the render's field of view.
            pipeline.hfov_deg = SIM_HFOV_DEG
            if config["sim_arrival_confirm"] == "geometry":
                # 3.98: the arrival's identity from the sim's ground truth;
                # `cloud` keeps the paid call for a run that tests it.
                from brain.arrival import geometry_identity
                kwargs["sim_identity_fn"] = functools.partial(geometry_identity, target=target)
            return tiered_vision_fn_for(target, cloud_vision_fn, pipeline=pipeline, **kwargs)
        pipeline = _perception_pipeline(target, config, "tiered policy")
        return tiered_vision_fn_for(target, cloud_vision_fn, pipeline=pipeline, **kwargs)
    except BaseException:
        # A refused build (perception's models failed to load) keeps no
        # local client open (review of the 3.80 rebase, 2026-10-17).
        if local is not None:
            _close_quietly(local)
        raise


def _perception_pipeline(target: str, config: dict, who: str):
    """YOLOE + CLIP for one mission's target, from the `perception_*` keys --
    the tiered policy's pipeline, and since 3.227 plain explore's on a real
    camera. Loaded here, at the start, for the reasons `_tiered_vision_fn`
    gives; a missing install or a dead load is a ValueError (the start's 400)
    naming `who`."""
    pipeline_kwargs = {}
    if config["perception_detector"]:
        pipeline_kwargs["weights"] = config["perception_detector"]
    if config["perception_clip_model"]:
        pipeline_kwargs["clip_model"] = config["perception_clip_model"]
    if config["perception_match_probability"]:
        pipeline_kwargs["match_probability"] = float(config["perception_match_probability"])
    if config["perception_match_margin"]:
        pipeline_kwargs["match_margin"] = float(config["perception_match_margin"])
    if config["perception_crop_path"]:
        pipeline_kwargs["crop_path"] = config["perception_crop_path"]
    if config["perception_floor_mask"]:
        pipeline_kwargs["floor_mask"] = True
    try:
        from brain.perceive import pipeline_for

        return pipeline_for(target, **pipeline_kwargs)
    except PerceptionUnavailable as e:
        # Re-raised as ValueError because start_mission() maps that to a
        # 400 with the message intact, and the message is the useful part:
        # it names the pip command.
        raise ValueError(f"The {who} cannot start: {e}") from e
    except Exception as e:  # noqa: BLE001 -- a bad weights file, a dead download
        raise ValueError(
            f"The {who} could not load its perception models: {e}"
        ) from e


def _explore_sight_fn(target: str, config: dict, simulated: bool):
    """3.227: plain explore's eyes on frames with no detections
    (brain/explore_sight.py). On a real camera, the tiered policy's YOLOE +
    CLIP (one copy: a mission is tiered or explore, never both) and no
    identity tier -- an arrival ends `arrived_unconfirmed`. In the simulator
    (`explore_sight: perception` only), the frame's reported detections
    (1.12: no detector runs on a render) and, under
    `sim_arrival_confirm: geometry`, the geometry's identity (3.98)."""
    from brain.explore_sight import PerceptionSight

    if simulated:
        from brain.perceive import FrameReportedPipeline

        identity = None
        if config["sim_arrival_confirm"] == "geometry":
            from brain.arrival import geometry_identity
            identity = functools.partial(geometry_identity, target=target)
        return PerceptionSight(FrameReportedPipeline(target), identity_fn=identity)
    return PerceptionSight(_perception_pipeline(target, config, "explore policy"))


def _close_quietly(obj) -> None:
    """Close what a refused or replaced start built; a close that fails never
    replaces the start's own error (review of the 3.80 rebase, 2026-10-17)."""
    close = getattr(obj, "close", None)
    if callable(close):
        try:
            close()
        except Exception as e:  # noqa: BLE001
            logger.warning("could not close a policy the start let go: %s", e)


def _hazard_eye_for(robot, config: dict):
    """3.239: the camera's floor hazards on a real camera come from YOLOE on
    its frames (brain/floor_eye.py); a simulated camera's frames carry their
    own `detections` (rule 1.12: the sim tests the consumer), so None. A
    camera that cannot be read at start, or perception not installed,
    refuses the start (a 400 naming why) before any motor turns."""
    source = _frame_source(robot)
    if source is None:
        raise ValueError("explore_hazards includes the camera (or stairs_watch is on), but "
                         "the camera could not be read at start; try again, or set "
                         "explore_hazards to 'depth' and stairs_watch to 'off'.")
    if source == "sim":
        return None
    try:
        from brain.floor_eye import make_floor_eye

        return make_floor_eye(config)
    except PerceptionUnavailable as e:
        raise ValueError(f"explore_hazards includes the camera (or stairs_watch is on), "
                         f"which needs on-board perception: {e}") from e
    except Exception as e:  # noqa: BLE001 -- a bad weights file, a dead download
        raise ValueError(f"explore_hazards: the floor eye could not load YOLOE: {e}") from e


def _new_navigator(config: dict, robot, robot_secret: Optional[str]) -> RemoteNavigator:
    """nav2's goals through the robot server, named as the brain's verbs are
    (3.84) -- one construction for explore's search and the trip home."""
    return RemoteNavigator(
        config.get("world_url") or getattr(robot, "base_url", None) or config["robot_url"],
        secret=robot_secret, timeout=config["request_timeout_s"],
        driver=getattr(robot, "driver", DEFAULT_DRIVER),
        door=getattr(robot, "door", None))


def _return_navigator(config: dict, robot, robot_secret: Optional[str]):
    """3.156.E (D2): the trip home's navigator for a mission that does not
    explore, or None. Never refuses a start: a world that cannot take goals
    (the simulator's own, no nav2), a server that cannot be reached, or one
    that refuses the secret leaves the mission as it was, its return
    `skipped`, `no_nav2`. A refused secret is logged as a warning (review): it
    is a setup fault a person should see, not "no nav2".

    Only with a robot server to ask: a `world_url`, or a robot that is one
    (`base_url`). An in-process robot has no goal route of its own, and the
    config's `robot_url` would be some other server -- a dial out the offline
    mode forbids (`tests/test_offline_mode.py`)."""
    if not (config.get("world_url") or getattr(robot, "base_url", None)):
        return None
    navigator = None
    try:
        navigator = _new_navigator(config, robot, robot_secret)
        ok = navigator.available()
    except PermissionError as e:
        logger.warning("no return to the dock this mission: the robot server refused the "
                       "brain's secret on its goal route (%s)", e)
        ok = False
    except Exception as e:  # noqa: BLE001 -- unreachable: no return, never a refused start
        logger.info("no return to the dock this mission: the goal route was not reached "
                    "(%s)", e)
        ok = False
    if not ok:
        if navigator is not None:
            _close_quietly(navigator)
        return None
    return navigator


def _person_room(rooms: list, x_m: float, y_m: float) -> Optional[str]:
    """3.160's name for the place (x, y) on the saved map, or None: its cell,
    else the nearest named cell within 0.3 m (an object stands against a
    wall, and walls are in no room)."""
    cell = room_names_mod.STORE_RES_M
    for reach in range(4):
        for dx in range(-reach, reach + 1):
            for dy in range(-reach, reach + 1):
                if max(abs(dx), abs(dy)) == reach:
                    name = room_names_mod.named_at(rooms, x_m + dx * cell, y_m + dy * cell)
                    if name:
                        return name
    return None


def _write_saw(writer, mission_id: str, payload: dict) -> None:
    """3.162, on its own thread: the frames decoded, 3.160's room names put
    in, and the report handed to the writer. Logged, never a mission's fault."""
    def jpeg(b64):
        try:
            return base64.b64decode(b64, validate=True)
        except (binascii.Error, TypeError, ValueError):
            return None
    try:
        report, found = payload["report"], payload["found"]
        frame_id = report.get("frame_id")
        rooms = room_names_mod.default_store().rooms(frame_id) if frame_id else []
        looks = []
        for row in payload["looks"]:
            row = dict(row)
            row["jpeg"] = jpeg(row.pop("image_base64", None))
            if rooms:
                row["room"] = _person_room(rooms, row["x_m"], row["y_m"]) or row["room"]
            looks.append(row)
        if found:
            found = {**found, "jpeg": jpeg(found["image_base64"])}
        writer().submit(mission_id, report, found=found, looks=looks)
    except Exception as e:  # noqa: BLE001
        logger.warning("report %s not handed to the writer: %s", mission_id, e)


def _write_debrief(writer, saw: dict, mission_id: str, debrief: dict, frames) -> None:
    """3.359, on the runner's debrief thread: its frames decoded, the debrief
    handed to the writer (after the report: one queue). Logged, never a
    mission's fault."""
    try:
        decoded = []
        for name, b64 in frames or ():
            try:
                decoded.append((name, base64.b64decode(b64, validate=True)))
            except (binascii.Error, TypeError, ValueError):
                continue
        hand = saw.get("hand")
        if hand is not None and hand is not threading.current_thread():
            hand.join(5.0)            # the report queued first: one directory, report then debrief
        writer().submit_debrief(mission_id, debrief, decoded)
    except Exception as e:  # noqa: BLE001
        logger.warning("debrief %s not handed to the writer: %s", mission_id, e)


def remote_world_for(robot: RobotInterface, config: dict,
                     secret: Optional[str]) -> WorldInterface:
    """The brain's default world client (see `default_world_factory` in
    `create_app`). 3.208: a world served by the robot's own server shares
    the robot's link record, so a lost pose read counts against the same
    link budget; a world elsewhere (`brain.world_url`) keeps its own."""
    url = config.get("world_url") or getattr(robot, "base_url", None) or config["robot_url"]
    same = url.rstrip("/") == (getattr(robot, "base_url", None) or "").rstrip("/")
    return RemoteWorld(url, secret=secret, timeout=config["request_timeout_s"],
                       link=getattr(robot, "link", None) if same else None)


def new_mission_id(req) -> str:
    """A mission's name: its UTC start to the microsecond (3.55: two missions
    for one target started in the same second do not share a file name and
    S3 key), then its target. Y18 (3.309): the `x-mission-id` every hop logs."""
    return (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
            + "-" + (req.target_object or req.target_room
                     or ("survey" if req.job == "survey" else "mission")))


def _warn_without_brain_block(config_path) -> None:
    """3.267 item 3 (review): ROBOT_CONFIG_PATH now moves the brain too, and a
    robot-only file (`mode: teleop` and nothing else) has no `brain:` block, so
    every brain key runs at its code default. Legal, but said once, loudly."""
    try:
        with open(config_path) as f:
            data = yaml.safe_load(f) or {}
    except OSError:
        return                       # load_brain_config already read it
    if isinstance(data, dict) and not data.get("brain"):
        logger.warning("%s has no brain: block: every brain setting is its code "
                       "default, not config/robot.yaml's", config_path)


def create_app(
    config_path: Optional[str] = None,
    robot_factory: Optional[Callable[[], RobotInterface]] = None,
    runner_factory: Optional[Callable[..., MissionRunner]] = None,
    world_factory: Optional[Callable[[RobotInterface], WorldInterface]] = None,
    store=None,
) -> FastAPI:
    """Builds a brain app. Tests call this directly to inject a robot
    (an in-process RemoteRobot, or a recording stub) and a runner; the
    module-level `app` below is what `uvicorn control.brain_server:app`
    serves."""
    # Phase M5, same reason as robot/server.py's: first line out.
    configure_logging()                # PLAN 3.45: PICAR_LOG_LEVEL, unset = unchanged
    refuse_open_lan()                  # Y19 item 1: before anything is built
    refuse_unusable_secret()           # 3.267 open work 7: a secret with no UTF-8 bytes
    ident = log_identity("vision-picar brain server", config_path)
    # 3.267 item 3: read (and refused) first, before anything is built, as the
    # robot server refuses a malformed list in its first load. First also
    # gives a file that is not a mapping the robot server's ConfigError rather
    # than load_brain_config's AttributeError (review).
    allowed_origins = load_allowed_origins(config_path)
    config = load_brain_config(config_path)
    if config_path:
        _warn_without_brain_block(config_path)
    # 3.322: the schedules' policies, in the live registry, before anything is
    # built (brain_config checks only that each is a name: the walks Lambda
    # loads it without the agents). Whether a survey policy takes surveys is
    # asked where a survey schedule meets it (saved, firing).
    for key in ("schedule_find_policy", "schedule_survey_policy"):
        try:
            mission_policies.policy_for(config[key])
        except ValueError as e:
            raise ValueError(f"brain.{key}: {e}") from None
    # 3.162: beside the inventory unless named. Made at first use: an app that
    # never runs a mission starts no writer thread.
    saw = {}
    saw_lock = threading.Lock()

    def _saw_store() -> what_i_saw_mod.ReportStore:
        with saw_lock:
            if "store" not in saw:
                named = os.environ.get("WHAT_I_SAW_DIR", "")
                saw["store"] = what_i_saw_mod.ReportStore(
                    named or Path(config["inventory_dir"]).parent / "what-i-saw")
            return saw["store"]

    def _saw_writer() -> what_i_saw_mod.ReportWriter:
        store = _saw_store()
        with saw_lock:
            if "writer" not in saw:
                saw["writer"] = what_i_saw_mod.ReportWriter(store)
            return saw["writer"]

    def _hand_saw(report_id: str, payload: dict) -> None:
        """Off the event loop (a Stop ends a mission there); not a daemon, and
        the shutdown below waits, so a restart straight after an end keeps it."""
        thread = threading.Thread(target=_write_saw, args=(_saw_writer, report_id, payload),
                                  name="mission-saw")
        thread.start()
        saw["hand"] = thread                      # started: shutdown may join it
    # 3.99: built once, so every mission's writer shares its lock.
    intervention_log = InterventionLog(os.path.join(config["intervention_dir"],
                                                    INTERVENTION_FILE))
    secret = os.environ.get("APP_SHARED_SECRET") or None     # "" is unset (3.273)
    # Distinct from `secret` above, which gates callers OF this brain.
    # These gate the brain's OWN outbound calls to the robot and vision
    # services. On a Pi or a MacBook there is conventionally one shared
    # secret for the whole system, so both default to `secret` and nothing
    # changes there. They diverge once the robot and vision service are each
    # independently deployed with their own generated secret (e.g. the
    # interim ECS Fargate brain -- see PLAN-brain-relocation.md).
    robot_secret = os.environ.get("ROBOT_SHARED_SECRET", secret)
    vision_secret = os.environ.get("VISION_SHARED_SECRET", secret)

    # Where recorded walks go. Built even when allow_recording is false, so
    # that flipping the flag needs no restart-time reasoning about which
    # half of the config was read; a store is inert until something writes.
    store = store if store is not None else walk_store_from_config(config)
    walks = store   # 3.90 E: by another name, as the runner factory has a `store` of its own

    def default_robot_factory() -> RobotInterface:
        return RemoteRobot(
            config["robot_url"], secret=robot_secret, timeout=config["request_timeout_s"]
        )

    def default_world_factory(robot: RobotInterface) -> WorldInterface:
        """The WORLD half, and `control/`'s first consumer of it.

        **It takes the robot, and that is the whole point of this
        signature.** `robot/server.py` serves both halves today, so the
        world lives wherever the body does -- and reading the URL off the
        robot that was actually built is what stops the two pointing at
        different machines. Deriving it from `config["robot_url"]` instead
        looked identical and was wrong: any caller supplying its own
        `robot_factory` (which every integration test does, and which is how
        a second robot would ever be addressed) silently got a world on the
        default URL, answering 401s about a robot it was not watching.

        `brain.world_url` still wins when set, because R5 moves the pose and
        the map behind the SLAM bridge while the body stays on the robot
        runtime -- at which point these two genuinely are different hosts and
        one string says so. `RemoteWorld` reads JSON and contains no hint
        that ROS exists, which is the test of whether that wall was drawn in
        the right place.

        `robot_secret` rather than a third one: the world routes are gated by
        whichever server hosts them, and today that is the robot's.
        """
        return remote_world_for(robot, config, robot_secret)

    def _room_prior_at_start(req, explores: bool, find_labels: bool,
                             vision_secret: Optional[str]) -> dict:
        """3.190.C: this find's room prior, as `status.room_prior` reports it.
        A call is made only for a find whose explore search chooses goals
        with the `rooms` policy, whose target the shipped prior lacks, on a
        mission with a room-label layer -- and not when the cache has it.
        The layer is in practice rooms a person named on the loaded saved
        map: `find_labels` (the find's own asks) is never true for a target
        the shipped prior lacks (3.116 amendment 7), and is kept in the test
        so the gate follows that rule if it changes (open question 1).
        Waits at most `find_prior_timeout_s`; never refuses a start."""
        none = room_prior_mod.status
        target = " ".join((req.target_object or "").split())
        if req.job != "find":
            return none("none", "not a find")
        if not explores:
            return none("none", "no explore search")
        if config["explore_goal_policy"] != "rooms":
            return none("none", "explore_goal_policy is not 'rooms'")
        if not target:
            return none("none", "no target object")
        # The shipped prior is matched on the normalised target, as the
        # cloud would be asked: a known target typed with stray spaces is
        # never paid for (review round 2); the runner files the rates under
        # the key the policy reads.
        shipped = shipped_rooms_prior(target)
        if shipped is not None:
            return none("shipped", None, shipped)
        if len(target) > room_prior_mod.MAX_TARGET_CHARS:
            return none("none", "target too long to ask")
        if not find_labels and not _map_room_names():
            return none("none", "no room-label layer")
        return room_prior_mod.prior_at_start(
            target, config["vision_url"] or None, secret=vision_secret,
            deadline_s=float(config["find_prior_timeout_s"]))

    def default_runner_factory(robot: RobotInterface, req: MissionStartRequest) -> MissionRunner:
        # 3.317: what the policy means here is asked of its registered
        # MissionPolicy (control/mission_policies.py), never of its name; an
        # unknown name is refused before anything is built.
        spec = mission_policies.policy_for(req.policy)
        # 3.90 E: "combine frames" changes the tier's candidate rule; any
        # other policy has none, and an unknown name is refused, not ignored.
        parse_frame_vote(req.frame_vote)
        # 3.176: a room hint is a vocabulary type, or a room named on the
        # saved map the robot is on now; anything else is refused at start.
        room_hint = check_hint(req.room_hint)
        if room_hint is not None and "name" in room_hint:
            check_hint(room_hint, _map_room_names(strict=True))
        if req.frame_vote not in (None, "off") and not spec.takes_tier_search:
            raise ValueError("frame_vote combines the tiered policy's frames: it needs "
                             f"policy {mission_policies.quoted('takes_tier_search')}.")
        if req.record_walk is not None:
            if not WALK_NAME.match(req.record_walk) or req.record_walk.startswith(METRICS_PREFIX):
                raise ValueError("record_walk must be 1-64 letters, digits, dot, dash or "
                                 f"underscore, not starting with {METRICS_PREFIX!r}.")
            if not config["allow_recording"]:
                raise ValueError("record_walk needs a brain that stores walks "
                                 "(brain.allow_recording).")
            if walks.walk_exists(req.record_walk):
                raise ValueError(f"A walk named {req.record_walk!r} already exists.")
            # A body that keeps no frames (any mode but teleop) is a 400 here,
            # before any model is loaded (a RemoteRobot has the methods
            # whatever the server's mode, so it is asked, cheaply). Any
            # failure is the start's 400, never a bare 500 (review).
            latest = _frames_reader(robot)[1]      # its own ValueError: not a teleop body
            try:
                latest()
            except Exception as e:  # noqa: BLE001 -- a 200 that is not JSON is a ValueError too
                raise ValueError(f"record_walk: the robot's frames could not be read: {e}")
        # Checked before the tiered clients are built, so a refused start
        # leaves none open (review, 2026-10-16).
        navigator = None
        # 3.80.G: a tiered mission whose search is explore's needs nav2 too.
        tier_search = config["tier_search"] if spec.takes_tier_search else "cloud"
        if tier_search == "explore" and not config["tier_local_vlm_url"]:
            # Explore ignores the cloud's direction: with no local tier every
            # question would be a paid call that buys nothing (review,
            # 2026-10-16).
            raise ValueError("tier_search 'explore' needs the local tier "
                             "(brain.tier_local_vlm_url / LOCAL_VLM_URL): without it "
                             "every question is a cloud call whose direction is unused.")
        # Whether the mission runs explore's goal loop over nav2, and whether
        # it does so as its own policy ("plain", explore's) rather than as a
        # tiered mission's search. Asked as the runner asks it: `tier_search`
        # is None for a policy that does not take one (review).
        explores = spec.explores(tier_search if spec.takes_tier_search else None)
        plain = spec.explores(None)
        policy_name = f"{req.policy} policy" if plain else "explore search"
        # Not a tiered search: its questions (perception, the local VLM, a
        # paid cloud call on cold search) would keep running through a pause
        # on the same frame, and skipping them breaks its arrival (review).
        if req.explore_ask and not spec.asks_by_goal:
            raise ValueError("explore_ask pauses explore's goal choice: it needs policy "
                             f"{mission_policies.quoted('asks_by_goal')} (a find or a "
                             "survey); a tiered search does not ask.")
        asks = spec.asks_by_goal and (config["explore_ask"] if req.explore_ask is None
                                      else req.explore_ask)
        if config["explore_ask"] and req.explore_ask is None and not spec.asks_by_goal:
            logger.warning("explore_ask is on in the config, but a %s mission does not ask "
                           "(plain explore only): no choices are recorded", req.policy)
        if explores:
            # 3.31. Goals go to nav2 through the robot server; checked here so
            # a world with no planner refuses at start, not on the first tick.
            if not (req.target_object or "").strip() and req.job != "survey":
                raise ValueError(f"The {policy_name} searches for an object -- it "
                                 "needs a target_object (or job 'survey').")
            navigator = _new_navigator(config, robot, robot_secret)
            try:
                ok = navigator.available()
            except httpx.HTTPError as e:
                # 3.76: an unreachable robot server was a bare 500.
                navigator.close()
                raise ValueError(f"The {policy_name} could not reach the robot server's "
                                 f"goals at {navigator.base_url}: {e}") from e
            except PermissionError as e:
                navigator.close()
                raise ValueError(str(e)) from e
            if not ok:
                navigator.close()
                raise ValueError(
                    f"The {policy_name} needs nav2: this robot server's world cannot "
                    "take goals (run it with WORLD_MODE=ros and the ROS container up "
                    "-- service/slam/README.md).")
        elif config["return_to_dock"]:
            navigator = _return_navigator(config, robot, robot_secret)

        vision_fn = None
        hazard_eye = None          # 3.239: a real camera's floor eye, owned by the runner once built
        try:
            if spec.needs_vision_fn:
                # The policy exists (brain/vision_agent.py); what it needs is an
                # endpoint to ask and a target to look for. Both are checked here
                # rather than failing on the first tick, so a misconfigured brain
                # says so at start time instead of after a paid call.
                #
                # The tiered policy needs both for the same reasons and one
                # more of its own: the target string is what CLIP scores every
                # crop against, so a mission with no object has nothing to
                # perceive as well as nothing to ask about.
                if not config["vision_url"]:
                    raise ValueError(
                        f"The {req.policy} policy needs a vision service. Set "
                        "brain.vision_url in config/robot.yaml (or VISION_URL in the "
                        "environment)."
                    )
                # 3.76 round 3 (P4): blank and over-long targets are refused HERE,
                # for the cloud policies only, because the vision service answers
                # both 400 -- a mission that started would fail every call.
                # frontier/explore never ask the cloud and keep their old rules.
                if not req.target_object or not req.target_object.strip():
                    raise ValueError(
                        f"The {req.policy} policy searches for an object -- /navigate "
                        "takes a target_object. A target_room-only mission needs "
                        "policy='frontier'."
                    )
                if len(req.target_object) > MAX_TARGET_CHARS:
                    raise ValueError(
                        f"The {req.policy} policy's target_object is over "
                        f"{MAX_TARGET_CHARS} characters; the vision service refuses it."
                    )
                model_id = req.model_id or config["navigate_model_id"] or None
                prompt_variant = (
                    req.prompt_variant or config["navigate_prompt_variant"] or None
                )
                _validate_navigate_choices(
                    model_id, prompt_variant, config["vision_url"], vision_secret,
                    config["request_timeout_s"],
                )
                vision_fn = vision_fn_for(
                    req.target_object,
                    vision_url=config["vision_url"],
                    secret=vision_secret,
                    timeout_s=config["vision_timeout_s"],
                    model_id=model_id,
                    prompt_variant=prompt_variant,
                )
                if spec.takes_tier_search:
                    # 3.56: the arrival confirmation gets its own client, whose
                    # HTTP deadline is the confirmation's, so a hang ends in
                    # httpx (CloudUnavailable) rather than an abandoned thread.
                    confirm_fn = vision_fn_for(
                        req.target_object,
                        vision_url=config["vision_url"],
                        secret=vision_secret,
                        timeout_s=min(config["arrival_confirm_timeout_s"],
                                      config["vision_timeout_s"]),
                        model_id=model_id,
                        prompt_variant=prompt_variant,
                    )
                    vision_fn = _tiered_vision_fn(
                        req.target_object, vision_fn,
                        {**config, "tier_frame_vote": req.frame_vote or config["tier_frame_vote"]},
                        simulated=_frames_are_simulated(robot), confirm_vision_fn=confirm_fn,
                        local_secret=_local_vlm_secret(config, secret))

            # A policy that also asks the model keeps its client (review).
            if (plain and not spec.needs_vision_fn and req.job == "find"
                    and (req.target_object or "").strip()):
                # 3.227: a plain explore find sees with on-board perception
                # on a real camera (`auto`), or everywhere (`perception`); a
                # simulated camera under `auto` keeps the frame's detections.
                source = _frame_source(robot)
                if source is None:
                    # Review: a probe that failed says nothing about the
                    # camera. Loading models (a render's, 1.12) or running a
                    # find that can never see (a real camera's) are both
                    # wrong; the start is refused and can be tried again.
                    raise ValueError(f"The {req.policy} policy could not read the camera at "
                                     "start, so it cannot tell a simulated camera from a "
                                     "real one; try the start again.")
                if config["explore_sight"] == "perception" or source != "sim":
                    vision_fn = _explore_sight_fn(req.target_object, config,
                                                  simulated=source == "sim")

            if (explores
                    and (config["explore_hazards"] in ("camera", "both")
                         or config["stairs_watch"] == "on")):
                # 3.244: the stairs watch looks through the same eye.
                hazard_eye = _hazard_eye_for(robot, config)

            # 3.70 S2's car half: a survey's rooms named by the cloud's /room,
            # one paid call an ask, only when the config says so. Its timeout
            # is held to half the tick's, and the runner skips an ask that
            # would not end inside what the step left of the tick.
            # 3.116.B: a find mission's own asks, when find_room_labels says so
            # and explore chooses its goals (no other search reads them).
            # 3.116 amendment 7: and not for a target whose room prior is
            # flat (nothing built, no vision service needed, metrics "off").
            find_labels = (req.job == "find" and config["find_room_labels"] != "off"
                           and explores
                           and rooms_prior_informative(req.target_object))
            label_source = (config["find_room_labels"] if find_labels
                            else config["room_label_source"] if req.job == "survey" else None)
            room_label_fn = room_label_timeout_s = None
            if label_source == "cloud":
                if not config["vision_url"]:
                    key = "find_room_labels" if find_labels else "room_label_source"
                    raise ValueError(
                        f"brain.{key} 'cloud' needs a vision service. Set "
                        "brain.vision_url in config/robot.yaml (or VISION_URL in the "
                        "environment).")
                room_label_timeout_s = min(float(config["room_label_timeout_s"]),
                                           float(config["tick_timeout_s"]) / 2)
                room_label_fn = room_label_fn_for(
                    vision_url=config["vision_url"], secret=vision_secret,
                    timeout_s=room_label_timeout_s)

        except BaseException:
            if navigator is not None:
                navigator.close()      # a refused start keeps no client open
            _close_quietly(vision_fn)  # 3.227: nor perception's models
            _close_quietly(hazard_eye)  # 3.239
            raise

        # 3.190.C: one bounded cloud question at most, for a find's room
        # prior, only when it can act; after every refusal above, so a
        # refused start pays nothing. Off: None, and the mission is dev's.
        try:
            room_prior = (_room_prior_at_start(req, explores, find_labels, vision_secret)
                          if config["find_prior_source"] == "cloud" else None)
        except BaseException:
            if navigator is not None:
                navigator.close()      # a refused start keeps no client open
            _close_quietly(vision_fn)  # 3.227: nor perception's models
            _close_quietly(hazard_eye)  # 3.239
            raise

        # 3.244: the stairs watch's settings, and its local VLM confirmer
        # (never the cloud) when asked for and a local VLM is configured.
        # Built after every refusal above, so a refused start holds no client.
        stairs_vlm_fn = None
        # Plain explore only (review): under a tiered search the tier's own
        # local-VLM questions would meet a busy service and fall to the cloud.
        if (config["stairs_watch"] == "on" and config["stairs_vlm_confirm"]
                and plain and not spec.needs_vision_fn):
            client = _local_identity_fn(VLM_TARGET, config, _local_vlm_secret(config, secret))
            if client is not None:
                stairs_vlm_fn = vlm_confirmer(client, no_below=config["tier_local_no_below"])
        elif (config["stairs_watch"] == "on" and config["stairs_vlm_confirm"]
              and explores):
            logger.warning("stairs_vlm_confirm is for plain explore only; this %s "
                           "mission confirms stairs by a second look alone", req.policy)

        kwargs = dict(
            target_object=req.target_object,
            target_room=req.target_room,
            room_hint=room_hint,
            room_prior=room_prior,
            request=req.request,
            mission=req.mission,
            max_steps=req.max_steps,
            mission_time_limit_s=(req.mission_time_limit_s
                                  or (config["survey_time_limit_s"] if req.job == "survey"
                                      else config["mission_time_limit_s"]) or None),
            job=req.job,
            room_label_max_calls=(config["find_room_label_max_calls"] if find_labels
                                  else config["room_label_max_calls"]) or None,
            room_label_mode=config["room_label_mode"],
            room_label_doors=config["room_label_doors"],
            room_label_fn=room_label_fn,
            room_label_timeout_s=room_label_timeout_s,
            find_room_labels=find_labels,
            battery_floor_v=config["battery_floor_v"] or None,
            vision_max_calls=config["vision_max_calls"] or None,
            stuck_after=config["stuck_after"],
            boxed_in_s=config["boxed_in_s"] or None,
            min_distance_cm=config["min_distance_cm"],
            policy=req.policy,
            vision_fn=vision_fn,
            vision_timeout_s=config["vision_timeout_s"],
            arrival_confirm_timeout_s=config["arrival_confirm_timeout_s"],
            max_vision_failures=config["max_vision_failures"],
            explore_goal_policy=config["explore_goal_policy"],
            tier_search=tier_search,
            explore_ask_timeout_s=config["explore_ask_timeout_s"] if asks else None,
            # 3.156.B (D2): home to the dock after the end. 3.156.E: a mission
            # that does not explore gets a navigator for the trip home only;
            # a world that cannot take goals gives none: `skipped`, `no_nav2`.
            return_to_dock=config["return_to_dock"],
            return_wait_s=config["return_wait_s"],
            # 3.156.D: a battery end charges and resumes (off until the Rover).
            recharge_resume=config["recharge_resume"],
            resume_v=config["resume_v"],
            # 3.178: the report's `watch` block (not the car's perception yet).
            watch_list=config["watch_list"],
            # 3.204.B: the inventory's depth-edge gate, off unless set.
            inventory_edge_gate=config["inventory_edge_gate"],
            inventory_sight=config["inventory_sight"],   # 3.460.C: real sightings (off)
            mission_wall_limit_s=config["mission_wall_limit_s"],
            charge_stall_s=config["charge_stall_s"],
            # 3.239: floor hazards steer explore and nav2 (off: nothing built).
            explore_hazards=config["explore_hazards"],
            hazard_eye=hazard_eye,
            # 3.244: stairs seen by the local tier slow and mark (off: nothing built).
            stairs_watch=config["stairs_watch"],
            explore_drops=config["explore_drops"],
            explore_felt=config["explore_felt"],     # 3.263: felt obstacles (off: nothing built)
            explore_floor_range=config["explore_floor_range"],   # 3.365
            arrival_low_target=config["arrival_low_target"],     # 3.374.B
            # 3.365's Thermos finding 4: the camera's geometry only when a
            # switch that reads it is on (a hand-built config may lack it).
            floor_camera=_floor_camera_for(config),
            explore_held=config["explore_held"],     # 3.230.C: driven and held (off: nothing built)
            explore_climb=config["explore_climb"],   # 3.230.C: the bounded climb (off)
            explore_held_keep=config["explore_held_keep"],   # 3.230.D: a held mark kept with the map (off)
            planner=config["planner"],               # 3.307.B2: the planner (off: nothing built)
            stairs_settings=stairs_settings(config),
            stairs_vlm_fn=stairs_vlm_fn,
        )
        # 3.88 A, 3.99: which house each recorded choice and mission end was
        # in -- the simulator's, from the robot server; None on the car.
        sim_map = getattr(robot, "sim_map", None)
        kwargs["house"] = sim_map() if sim_map is not None else None
        if navigator is not None:
            kwargs["navigator"] = navigator
        try:
            runner_class, kwargs, tick_timeout_s = drills.apply(req.fault, kwargs, config)
            # The dead-man deadline is per mission, not per process, so a drill
            # can shorten its own without touching anything else.
            runner = runner_class(robot, world=world(), **kwargs)
        except BaseException:
            if navigator is not None:
                navigator.close()      # 3.76: a refused start keeps no client open
            # The tiered policy too: its local VLM client and perception
            # models (review of the 3.80 rebase, 2026-10-17).
            _close_quietly(vision_fn)
            _close_quietly(hazard_eye)  # 3.239
            _close_quietly(stairs_vlm_fn)  # 3.244
            raise
        if kwargs.get("vision_fn") is not vision_fn:
            # A vision drill swapped the policy for its own function: the one
            # built above has no other owner (review of the 3.80 rebase).
            _close_quietly(vision_fn)
        # Kept on the runner and applied once the start is committed (3.76):
        # set here, a drill whose start then failed left its deadline in
        # /health until the next start.
        runner.tick_timeout_s = tick_timeout_s
        # Metrics shipping, configured on the runner rather than passed
        # through its constructor: MissionRunner's signature is the
        # harness contract (AGENT-HARNESS.md) and a dashboard is not part
        # of it. Off entirely unless a URL is set.
        runner.metrics_url = config.get("metrics_url", "")
        # 3.380.E: the board's rover token only; the walks secret is refused
        # by the metrics post, so it is never a fallback here.
        runner.metrics_secret = config.get("metrics_secret", "")
        runner.git_revision = git_revision()
        # 3.46: the object inventory goes to a local file and, when a bucket
        # is configured, to S3 (decided by the user 2026-10-07) -- on a
        # daemon thread, so an upload never holds up the end of a mission.
        store = inventory_store_from_config(config)
        # Y18 (3.309): named by `launch` before the robot's mission opened,
        # so every call of this start carried it; a factory called on its
        # own (tests, harnesses) names its own.
        mission_id = state.get("naming") or new_mission_id(req)
        # 3.50.D5: save_async counts the save as pending until its local file
        # is written, so the next mission's lookup waits for it.
        # 3.175.H: the store says when the local file settled, and the runner
        # keeps it (`inventory_save_state`), so a reader never infers it. A
        # sink that never calls `inventory_saved` leaves the state `pending`,
        # and the last-seen route then reads the ended mission first.
        runner.inventory_sink = lambda report: store.save_async(
            mission_id, report, on_local=functools.partial(runner.inventory_saved, mission_id))
        # 3.70 S4: a survey hands a callable, built on the save's thread.
        runner.inventory_sink_lazy = True
        # 3.50.D5: a mission on a saved map starts from the last inventory
        # saved on it (local files only).
        runner.inventory_prior = store.latest_for
        runner.mission_id = mission_id
        # 3.162: the frames and the list go to this disk. The brain uploads
        # neither; what copies them off it: brain/what_i_saw.py's docstring.
        runner.report_id = _slug(mission_id)
        runner.saw_sink = functools.partial(_hand_saw, runner.report_id)
        # 3.359: the debrief, saved beside the report.
        runner.debrief_sink = functools.partial(_write_debrief, _saw_writer, saw, runner.report_id)
        # 3.99: one log, one file, for every mission's end line.
        runner.intervention_log = intervention_log
        if asks:
            # 3.88 A: one file a mission, created at its first choice.
            runner.choice_log = ChoiceLog(os.path.join(config["explore_choice_dir"],
                                                       f"{_slug(mission_id)}.jsonl"))
        # The knobs whose effect the dashboard exists to watch. A trend
        # line without the config that produced it is a set of numbers
        # with no cause attached.
        runner.metrics_config = {
            # 3.80.P: whether a local tier was configured -- which pace held --
            # never its URL, which leaves the machine with the row.
            "tier_local_vlm": bool((config.get("tier_local_vlm_url") or "").strip()),
            **{k: config.get(k) for k in (
                "tier_cold_search_after", "tier_local_cold_search_after",
                "tier_cold_search_after_cm",
                "tier_async_cloud", "tier_hold_goal", "tier_steer_on_sight",
                "tier_local_direction", "tier_steer_on_candidate", "tier_search",
                "sim_arrival_confirm",
                "tier_hold_bearing", "tier_hold_bearing_max_m",
                "tier_spin_guard_after", "tier_consecutive_frames", "tier_sighting_span_s", "tier_frame_vote",
                "perception_floor_mask", "perception_crop_path",
                "navigate_model_id", "navigate_prompt_variant",
                "explore_goal_policy", "explore_hazards", "stairs_watch", "explore_drops",
                "explore_felt", "explore_held", "explore_climb", "explore_held_keep",
                "explore_floor_range", "arrival_low_target",
                # 3.91.C (review): a no remembered, and the disagreement call.
                "tier_remember_no", "tier_reject_hold_s", "tier_reject_move_m",
                "tier_reject_turn_deg", "tier_no_box_range",
            ) if k in config},
            # 3.307.B2: the planner, only when on, so an off mission's row is dev's.
            **({"planner": config["planner"]} if config.get("planner", "off") != "off" else {}),
            # 3.94.D: the tree as one compact string -- the console prints each
            # config value as `k=v`, and a nested mapping read `[object Object]`.
            "tier_tree": json.dumps(config.get("tier_tree") or {}, sort_keys=True,
                                    separators=(",", ":")),
            "explore_ask": asks,
            # 3.116.B (review): whether THIS mission asked room names, from
            # where, and its cap -- not the config's setting.
            "find_room_labels": config["find_room_labels"] if find_labels else "off",
            "find_room_label_max_calls": (config["find_room_label_max_calls"]
                                          if find_labels else None),
        }
        if room_prior is not None:
            # 3.190.C (key on only, so an off mission's metrics are dev's):
            # where this mission's prior came from, as one string.
            runner.metrics_config["room_prior"] = (
                room_prior["source"] + (f" ({room_prior['why']})" if room_prior.get("why") else ""))
        if spec.takes_tier_search:
            # The mission's own vote, not only the config's (3.90 E).
            runner.metrics_config["tier_frame_vote"] = req.frame_vote or config["tier_frame_vote"]
        return runner

    make_robot = robot_factory or default_robot_factory
    make_world = world_factory or default_world_factory
    make_runner = runner_factory or default_runner_factory

    # One robot client for the process. It is built up front (construction
    # does no I/O) so that POST /mission/stop can stop the car even when no
    # mission has ever run.
    state: dict = {
        "robot": None, "world": None, "runner": None, "task": None, "building": None,
        "naming": None,     # Y18 (3.309): the ID of the mission being built
        "recorder": None,   # 3.90 E: the stream recorder of the last record_walk mission
        "mission_recorder": None,   # 3.373.B: the last mission's record
        "fault": drills.NONE, "tick_timeout_s": config["tick_timeout_s"],
        # 3.53: the late confirmation of the last mission, if one is waiting,
        # and a generation bumped by every start and stop, so a mission loop
        # that resumes after one of them cannot start a late check for a
        # mission that is no longer the current one.
        "reconfirm": None, "generation": 0,
        "nogo_starting": 0,     # 3.161.B K2: starts between their bump and their runner
    }

    # 3.56: `status.cloud`. Probes the vision service's free /health only
    # while a cloud-policy mission runs; 3.53's late check records into it
    # afterwards, so one thing probes at a time. Never the robot, never B3.2.
    def _runner_needs_cloud(r) -> bool:
        # The policy the runner resolved at start (review), not the name
        # looked up again: a re-registration cannot change a running mission.
        # A runner a test hands in may hold no resolved policy: its name, then.
        needs = getattr(getattr(r, "mission_policy", None), "needs_vision_fn", None)
        if isinstance(needs, bool):
            return needs
        return _policy_needs_cloud(getattr(r, "policy", None))

    def _cloud_mission_running() -> bool:
        r = state["runner"]
        return bool(r is not None and r.is_running() and _runner_needs_cloud(r))

    cloud_watch = (
        CloudWatch(health_probe(config["vision_url"], vision_secret,
                                timeout_s=min(3.0, config["cloud_probe_s"])),
                   interval_s=config["cloud_probe_s"], active=_cloud_mission_running)
        if config["vision_url"] and config["cloud_probe_s"] > 0 else None)

    def cloud_status() -> Optional[dict]:
        return cloud_watch.snapshot() if cloud_watch is not None else None

    # A Stop that will start the late check itself holds the slot with this
    # across its awaits, so a second Stop cannot start another beside it,
    # and a Start in between (which empties the slot) is seen afterwards.
    _CLAIMED = object()

    def start_reconfirm(runner: MissionRunner, generation: int) -> None:
        """3.53: after an `arrived_unconfirmed` ending, ask again once the
        cloud is back. Free /health probes, one paid call; never the robot."""
        if generation != state["generation"] or stopping.began:
            return  # a start or stop came in while this loop was finishing
        if state["reconfirm"] is not None:
            return  # one is running, or a Stop has claimed the slot
        pending = getattr(runner, "late_confirmation_pending", None)
        # Off unless BOTH are positive: a 0 probe interval would spin.
        if not (config["reconfirm_window_s"] > 0 and config["reconfirm_probe_s"] > 0
                and config["vision_url"] and pending is not None and pending()):
            return
        probe = health_probe(config["vision_url"], vision_secret,
                             timeout_s=min(3.0, config["reconfirm_probe_s"]))
        if cloud_watch is not None:
            # 3.56: status.cloud keeps moving, aged against this prober's pace
            probe = cloud_watch.recording(probe, config["reconfirm_probe_s"])
        state["reconfirm"] = Reconfirmer(
            runner, probe, interval_s=config["reconfirm_probe_s"],
            window_s=config["reconfirm_window_s"]).start()

    def cancel_reconfirm(reason: str) -> None:
        rc, state["reconfirm"] = state["reconfirm"], None
        if rc is not None and rc is not _CLAIMED:
            rc.cancel(reason)

    # 3.161.B review: robot() and world() are built once even when a thread
    # (the start-up send of the no-go zones) asks beside a request.
    build_lock = threading.RLock()

    def robot() -> RobotInterface:
        with build_lock:
            if state["robot"] is None:
                state["robot"] = make_robot()
            return state["robot"]

    def battery_too_low(r: RobotInterface) -> Optional[str]:
        """3.137: why a mission may not start on this battery, or None."""
        try:
            reading = r.get_battery() or {}
        except Exception as e:  # noqa: BLE001 -- see start_mission
            logger.warning("battery unreadable at mission start: %s", e)
            return None
        level = reading.get("level")
        if level in ("low", "reserve", "poweroff"):
            return (f"battery_low: the robot server reads the battery at {level} "
                    f"({reading.get('v')} V) -- charge it before a mission")
        v = reading.get("v") if reading.get("usable") else None
        floor = config["battery_floor_v"]
        low_v = ((reading.get("ladder") or {}).get("levels_v") or {}).get("low")
        ladder = reading.get("ladder") or {}
        if ladder.get("checking"):
            return ("battery_low: the robot server is reading a low battery again at rest "
                    "-- try again in a moment")
        settled = ladder.get("samples", 2) >= 2
        if level is not None and settled and (not floor or not isinstance(low_v, (int, float))
                                              or floor <= low_v):
            # The ladder's level is two distinct samples (M2.7); one reading
            # under the floor is no reason to refuse while this brain's floor
            # is the ladder's Low or under it.
            return None
        # A robot server older than 3.137 (no level), or this brain's floor set
        # above the ladder's Low: its one reading, at rest, against the floor.
        if floor and isinstance(v, (int, float)) and v < floor:
            return (f"battery_low: {v} V, under the {floor:g} V floor -- "
                    "charge it before a mission")
        return None

    def world() -> WorldInterface:
        """The world client, built once, and never able to stop a mission.

        Falls back to `NullWorld()` if construction fails at all. The world
        is ADVISORY to every policy that reads it -- the frontier explorer
        uses the pose to choose between directions the distance sensor has
        already called clear, so losing it costs exploration efficiency and
        nothing else. A misconfigured or unreachable mapper must therefore
        degrade, exactly as `MissionAgent._pose()` degrades when a read
        fails; letting it raise here would turn a soft problem into a
        refusal to start, which is the same trade this file already refuses
        to make for an unreachable /navigate/models endpoint.
        """
        with build_lock:
            if state["world"] is None:
                try:
                    state["world"] = make_world(robot())
                except Exception as exc:  # noqa: BLE001 -- see docstring
                    logger.warning(
                        "could not build a world client (%s) -- missions will "
                        "explore by the right-hand rule instead of the map", exc)
                    state["world"] = NullWorld()
            return state["world"]

    app = FastAPI(title="vision-picar brain server")
    # 3.61: the process's mission state, readable by tests and diagnostics
    # (which task is the live loop). Nothing outside this module writes it.
    app.state.brain_state = state
    # 3.434.F: a brain told to stop stops the robot at the signal, before
    # uvicorn waits for anything.
    stopping = app.state.stopping = ShutdownStop(state)

    @app.on_event("startup")
    async def _install_signal_stop():       # async: on the main thread, under uvicorn
        nonlocal stopping
        if stopping.began:                  # one app started again in process (a test)
            stopping = app.state.stopping = ShutdownStop(state)
            if getattr(state["robot"], "door", None) is not None:
                state["robot"].door = MoveDoor()    # the old one stays shut
        stopping.install()

    @app.on_event("shutdown")
    def _stop_cloud_watch():
        if cloud_watch is not None:
            cloud_watch.stop()

    @app.on_event("shutdown")
    def _finish_ended_mission():
        """3.162, 3.359, 3.434.B: what a mission ended just before a restart
        still has to write is waited for, to one deadline. The threads behind
        it do not outlive this: uvicorn raises the SIGTERM again after the
        shutdown and the process dies there, daemon thread or not. 3.434.F: a
        mission still running was ended at the signal, its `/stop` sent first;
        with no signal it is ended here. Not async, on purpose: the event loop
        is held, so no schedule starts a mission meanwhile."""
        try:
            _wait_for_the_end()
        finally:
            stopping.over.set()             # no repeated /stop from here on
            stopping.uninstall()

    def _wait_for_the_end():
        by = time.monotonic() + END_SHUTDOWN_WAIT_S

        def left(keep: float = 0.0) -> float:
            return max(0.0, by - keep - time.monotonic())

        state["shutdown_by"] = by
        if nogo_keeper["stop"] is not None:
            nogo_keeper["stop"].set()       # joined below, by the same deadline
        stopping.begin("the app is shutting down")      # nothing, after a signal's
        runner, rec = state.get("runner"), state.get("mission_recorder")
        stopping.end_late(runner)
        while runner is not None and runner.is_running() and left(END_WRITE_S):
            time.sleep(0.005)               # its own thread ends it: no I/O before that
        ended = runner is not None and not runner.is_running()
        if rec is not None and not (ended and rec.runner is runner):
            rec = None
        finished = getattr(runner, "finished", None) if ended else None
        if finished is not None:
            finished.wait(END_SETTLE_S)     # its last rows, noted as it ends (Thermos)
        if rec is not None:
            # The loop's own `rec.stop()` needs the event loop, held here.
            rec.finish_by(left(END_WRITE_S))
        lost = []
        if finished is not None and not finished.wait(left(END_WRITE_S)):
            # `is_running()` turns first: the end's own stop, and the saw and
            # the debrief it hands over, come after.
            lost.append("the end itself (its saw and debrief with it)")
        # 3.434.F: what may still move the robot. A move that never answers is
        # ended by the robot server when this process's socket closes (3.147).
        if not stopping.settle(left(END_WRITE_S)):
            lost.append("a /stop or a move still unanswered")
        goal = getattr(runner, "goal_done", None) if ended else None
        if goal is not None and not goal.wait(left(END_WRITE_S)):
            lost.append("the mission's nav2 goal (its lease ends it)")
        # Beside the waits below, not before them: it is asked again until this
        # deadline (3.448), and the reports need theirs.
        put_back = stopping.put_back_beside(left(END_WRITE_S))
        if "hand" in saw:
            saw["hand"].join(left(END_WRITE_S))
            if saw["hand"].is_alive():
                lost.append("the saw report")
        # 3.359: the debrief is built after the report (it waits on the map
        # read) and queued after it; the writer's thread is a daemon. The
        # report is stored nowhere else, so it is not waited for on its own.
        if finished is not None and finished.is_set():
            for name, what in (("debrief_done", "the debrief"),
                               ("intervention_done", "the intervention line")):    # 3.99
                done = getattr(runner, name, None)
                if done is not None and not done.wait(left(END_WRITE_S)):
                    lost.append(what)
        if not put_back():
            lost.append("a person's Stop that a start had lifted")
        work = getattr(runner, "stop_work", None) if ended else None
        if isinstance(work, threading.Event) and not work.wait(left(END_WRITE_S)):
            lost.append("a Stop still being carried out (the next brain sends its no-go zones)")
        if "writer" in saw and not saw["writer"].flush(left()):
            lost.append("a saw report or debrief still being written")
        if rec is not None and not rec.finished.wait(left()):
            lost.append(f"the record {rec.walk} (its meta.json still says unfinished)")
        if lost:
            logger.warning("the shutdown gave up on: %s", "; ".join(lost))

    # See module docstring. "" (the default) reproduces every route exactly
    # as before this existed.
    prefix = os.environ.get("ROUTE_PREFIX", "").rstrip("/")

    # The twin calls this from a browser. Y19 S3: the origins are the same
    # `server.allowed_origins` list robot/server.py reads ("*" as shipped),
    # with require_secret() still the actual access control.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    async def mission_loop(runner: MissionRunner, generation: int = 0):
        """Drives tick() off the event loop, with B3.3's dead-man on it."""
        handed = False
        try:
            while runner.is_running():
                try:
                    await _tick_within(asyncio.to_thread(runner.tick), state["tick_timeout_s"])
                except asyncio.TimeoutError:
                    # The tick thread is abandoned, still running, possibly
                    # forever. abort() stops the car on this thread rather
                    # than waiting for a loop that may never come back.
                    reason = f"brain loop hung: tick exceeded {state['tick_timeout_s']}s"
                    logger.error(reason)
                    await asyncio.to_thread(runner.abort, reason)
                    break
                if config["tick_interval_s"]:
                    await asyncio.sleep(config["tick_interval_s"])
            try:
                await asyncio.to_thread(_nogo_restore, runner, generation)
            except Exception as e:  # noqa: BLE001 -- the store keeps them; the next start sends
                logger.warning("no-go zones not restored to the robot server: %s", e)
            # Ended on its own (not cancelled): 3.53's late confirmation, if
            # the ending was `arrived_unconfirmed`. Its own thread; it never
            # holds this loop or touches the robot.
            start_reconfirm(runner, generation)
        except asyncio.CancelledError:
            # Nothing is awaited here: awaiting inside a cancellation handler
            # is how a stop gets silently skipped.
            if getattr(runner, "operator_stopped", False):
                # 3.448: a person's Stop. Its `/stop` is a request that a silent
                # robot server holds for 10 s, and the whole brain with it. A
                # thread once started cannot be cancelled.
                handed = True
                end_off_loop(runner)
            else:
                # 3.99: no person's Stop asked for this (the process shutting
                # down), so it is no intervention. On this thread (M117): one
                # started now can die with the process, its `/stop` unsent.
                runner.loop_cancelled = True
                runner.stop(LOOP_CANCELLED_NOTE)
            raise
        finally:
            # 3.373.B: the loop's last tick has returned (or was abandoned as
            # hung), so the record may finish: a step a tick in flight notes
            # after a Stop is not lost to an early finish (review).
            if not handed:          # 3.448: else once that thread has ended the mission
                finish_record(runner)

    def finish_record(runner) -> None:
        rec = state.get("mission_recorder")
        if rec is not None and rec.runner is runner:
            rec.stop()

    def stop_runner(runner, sent) -> None:
        """3.448: `runner.stop()` for a Stop. If it raises before its `/stop` (it
        starts threads first), the `/stop` goes out from here: never none."""
        try:
            runner.stop(LOOP_CANCELLED_NOTE)
        except Exception:  # noqa: BLE001 -- the car's stop comes first
            logger.exception("ending the mission for a Stop failed")
            if not isinstance(sent, StopSent) or sent.done.is_set():
                return
            try:
                robot().stop()
                sent.settle()
            except Exception as e:  # noqa: BLE001 -- the Stop's answer says so
                sent.settle(e)

    def end_off_loop(runner) -> threading.Event:
        """3.448: end this mission for a person's Stop on a thread of its own, in
        the order the event loop kept: the runner's end (no move passes from its
        first step on), its `/stop`, the record, then the no-go zones. Once a
        mission. The event is set when all of it is done."""
        done = getattr(runner, "stop_work", None)
        if isinstance(done, threading.Event):
            return done
        done = runner.stop_work = threading.Event()
        sent = getattr(runner, "end_stop", None)
        if isinstance(sent, StopSent):
            sent.begin()                    # out from here on: a start waits for it (M117)

        def end():
            try:
                stop_runner(runner, sent)
                if isinstance(sent, StopSent):
                    # Its own end may have begun first, on the tick's thread.
                    sent.done.wait(GIVEN_UP_S)
                finish_record(runner)
                generation = getattr(runner, "restore_generation", None)
                if generation is not None:
                    # 3.161.B (R-a): a loop this Stop cancelled never reaches its
                    # own restore. The Stop's generation: the loop's sends nothing.
                    _nogo_restore(runner, generation)
            except Exception as e:  # noqa: BLE001 -- the store keeps them; the keeper sends
                logger.warning("no-go zones not restored to the robot server: %s", e)
            finally:
                done.set()

        try:
            threading.Thread(target=end, daemon=True, name="mission-stop").start()
        except RuntimeError:
            # No thread to be had: the `/stop` goes out here, as before 3.448, and
            # nothing else that asks the robot server. The keeper sends the zones.
            logger.exception("no thread for a Stop: the event loop sends it")
            try:
                stop_runner(runner, sent)
                finish_record(runner)
            finally:
                done.set()
        return done

    stops_out: list = []        # 3.448: every `/stop` sent beside a mission's own end

    def a_stop_is_out() -> bool:
        stops_out[:] = [s for s in stops_out if s.out]
        ended = getattr(state["runner"], "end_stop", None)
        return bool(stops_out) or (isinstance(ended, StopSent) and ended.out)

    def send_stop() -> StopSent:
        """3.448: a `/stop` with no mission to end, on a thread of its own, once."""
        sent = StopSent().begin()
        stops_out.append(sent)              # before the thread, and before any 503 (M117)

        def send():
            error: Optional[BaseException] = RuntimeError("the /stop was cut short")
            try:
                robot().stop()
                error = None
            except Exception as e:  # noqa: BLE001 -- the answer says so
                error = e
                logger.warning("a Stop did not reach the robot: %s", e)
            finally:
                sent.settle(error)
        try:
            threading.Thread(target=send, daemon=True, name="brain-stop").start()
        except RuntimeError:
            # As in `end_off_loop()`: a Stop never sent is worse than a held loop.
            logger.exception("no thread for a Stop: the event loop sends it")
            send()
        return sent

    claims: set = set()         # 3.448: the event loop keeps no strong reference

    def claim_failed(task) -> None:
        if not task.cancelled() and task.exception() is not None:
            logger.error("the late confirmation's claim failed", exc_info=task.exception())

    def stop_unheard_words(sent: StopSent) -> str:
        what = ("the robot has not answered the Stop" if not sent.done.is_set()
                else f"the robot did not take the Stop ({sent.error})")
        return f"{what}, so it may not have stopped. Tap Stop again to send it again."

    async def settle_claim(runner, generation: int) -> None:
        """3.53: the late confirmation this Stop claimed, once the end's last act is
        done (the tick's thread may still be closing the policy)."""
        try:
            finished = getattr(runner, "finished", None)
            if finished is not None:
                await _until_set(finished, time.monotonic() + CLAIM_WAIT_S)
            if state["reconfirm"] is _CLAIMED:
                state["reconfirm"] = None
                start_reconfirm(runner, generation)  # a no-op if a Start came in
        finally:
            # Whatever raised above, a claim still held is released, or no check
            # could start until the next Start.
            if state["reconfirm"] is _CLAIMED:
                state["reconfirm"] = None

    async def close_opened(mission_id: Optional[int]) -> None:
        """3.163.B: a schedule's start that failed after it opened its mission
        on the robot server closes that one (3.171's close), so no mission stays
        open with nothing behind it. None: this start opened nothing."""
        close = getattr(robot(), "close_mission", None)
        if mission_id is None or close is None:
            return
        try:
            await asyncio.to_thread(close, mission_id)
        except Exception as e:  # noqa: BLE001 -- a report only
            logger.warning("could not close a scheduled start's mission: %s", e)

    async def _open_mission_record(req, runner) -> Optional[MissionRecorder]:
        """3.373.B: this mission's record, on by default. Off by the config,
        by the start (`record: false`), or under a teleop walk recording
        (`record_walk` files the frames already). A record that cannot open
        is no refusal: the mission runs unrecorded, and its status says why."""
        if config["mission_record"] != "on":
            runner.record_off = "brain.mission_record is off"
        elif req.record is False:
            runner.record_off = "turned off for this mission"
        elif req.record_walk is not None:
            runner.record_off = "recorded as the walk " + req.record_walk
        else:
            runner.record_off = None
        if runner.record_off is not None:
            return None
        # Absolute, and logged in meta.json: the robot server writes its rows
        # only where this is, so a cwd differing between the two is visible.
        root = os.path.abspath(config["mission_record_dir"])
        # The mission id every hop carries (`x-mission-id`, cleaned): the
        # robot server finds the record by it for its own files.
        name = record_name(current_mission_id() or getattr(runner, "report_id", None))
        recorder = None
        try:
            meta = await asyncio.to_thread(_record_meta, req, runner, config, robot())
            recorder = MissionRecorder(LocalWalkStore(root), name, runner, meta=meta,
                                       floor_mb=config["mission_record_floor_mb"], root=root,
                                       map_fn=_record_map,
                                       # The loop's end stops it; this is the
                                       # fallback for a loop that never says.
                                       grace_s=float(state["tick_timeout_s"]) + 1.0)
            await asyncio.to_thread(_ensure_dir, root)
            await asyncio.to_thread(recorder.open)
        except asyncio.CancelledError:
            # The start was cancelled mid-open: what was written says so (review).
            if recorder is not None:
                recorder.abandon("the start was cancelled")
            raise
        except Exception as e:  # noqa: BLE001 -- never refuses the start
            logger.warning("mission record not opened: %s", e)
            runner.record_off = f"could not open: {e}"
            if recorder is not None:
                recorder.abandon(f"could not open: {e}")
            return None
        runner.record_sink = recorder
        return recorder

    def _record_map() -> dict:
        """3.373.A: the world map and the pose, for a record's snapshot."""
        w = world()
        return {"map": w.get_map(), "pose": w.get_pose()}

    def _record_status(runner) -> Optional[dict]:
        rec = state["mission_recorder"]
        if rec is not None and rec.runner is runner:
            return {**rec.status(), "dir": os.path.join(config["mission_record_dir"], rec.walk)}
        off = getattr(runner, "record_off", None)
        return {"off": off} if off else None

    @app.exception_handler(StartNotMade)
    async def start_not_made(_request, exc: StartNotMade):
        return JSONResponse(status_code=exc.status_code, content={
            "detail": exc.detail, "refused": exc.refused, "stop_mark": exc.mark})

    async def put_back(lifted: Optional[str]) -> None:
        """3.76 K2: a start refused after `resume_autonomy()` began no
        mission, so the person's Stop it lifted still stands. Only ever
        re-latches (a Stop during the build already did)."""
        relatch = getattr(robot(), "relatch_autonomy", None)
        if not lifted or relatch is None:
            return
        start_id = getattr(robot(), "start_id", None)       # this start's: it holds the slot
        try:
            await asyncio.to_thread(relatch, lifted)
            stopping.lift_settled()
        except Exception as e:  # noqa: BLE001 -- the refusal stands either way
            # 3.448: any failure, a 4xx too (a tunnel's reads the same here).
            held = stopping.hold_put_back(start_id)
            logger.warning("could not put back a person's Stop after a refused start%s: %s",
                           " (asked again until it is answered)" if held else "", e)

    async def _discard_quietly(runner) -> None:
        """3.90 E: a runner refused after its build, discarded; a discard
        that fails must not replace the refusal's own answer (review)."""
        discard = getattr(runner, "discard", None)
        if discard is None:
            return
        try:
            await asyncio.to_thread(discard)
        except Exception:  # noqa: BLE001
            logger.exception("discarding a refused runner failed")

    @app.post(prefix + "/mission/start", dependencies=[Depends(require_secret)])
    async def start_mission(req: MissionStartRequest):
        return await launch(req)

    async def launch(req: MissionStartRequest, lift: bool = True,
                     started_by: Optional[str] = None) -> dict:
        """A mission's start: a person's (`POST /mission/start`) or, with
        `lift=False`, a schedule's (3.163.B), which lifts no Stop."""
        def refuse_if_stopping():
            """3.434.F: a brain shutting down begins no mission."""
            if stopping.began:
                raise HTTPException(status_code=503, detail="The brain is shutting down.")

        refuse_if_stopping()
        runner = state["runner"]
        if (runner is not None and runner.is_running()) or state["building"] is not None:
            # Reject rather than race -- two loops driving one robot is
            # exactly the failure this service exists to prevent. A mission
            # still being BUILT counts (3.76 C2): the build is awaited, and
            # a second start in that window used to pass this check too.
            raise HTTPException(status_code=409, detail="A mission is already running.")
        if stopping.waiting:
            # 3.399.R: the last start may have lifted a person's Stop, and the
            # robot server has not said yet. A person's start or a schedule's
            # would run over it.
            raise StartNotMade(WAITING)
        build = state["building"] = {"stopped": False}
        lifted = None
        opened = None       # 3.163.B: the mission this schedule's start opened, if it did
        # Y18 (3.309): named first, and the process's mission from here on,
        # so the robot server's `/autonomy/resume` below already carries it
        # and joins its own counter to it. Kept after the mission ends (a
        # late confirmation, a report) until the next start names another.
        # The runner keeps the name as it always was (its files and S3 keys);
        # the header carries it cleaned (`clean_mission_id`: ASCII, no spaces).
        # A start refused below puts the last mission's ID back (its late
        # confirmation may still be asking).
        previous_id = current_mission_id()
        built = False
        state["naming"] = new_mission_id(req)
        logger.info("mission %r starting as %s: policy=%s", state["naming"],
                    set_mission_id(state["naming"]), req.policy)
        try:
            # 3.448: no mission beside a `/stop` with no answer yet: the robot
            # server may handle it late. Before anything is asked or lifted.
            by = time.monotonic() + STOP_OUT_WAIT_S
            while a_stop_is_out():
                if time.monotonic() >= by:
                    raise StopStillOut()
                await asyncio.sleep(WAIT_STEP_S)
            refuse_if_stopping()
            if build["stopped"]:
                raise HTTPException(status_code=409,
                                    detail="Stopped while the mission was being set up.")
            # 3.137: no autonomous mission starts on a low battery -- the
            # robot server's ladder at Low or worse, or a reading under this
            # brain's own floor. Before a person's Stop is lifted, so a
            # refused start leaves it as it was. An unreadable battery is no
            # refusal: the floor guards a battery the brain can see (E4).
            why = await asyncio.to_thread(battery_too_low, robot())
            if why:
                raise HTTPException(status_code=409, detail=why)
            # 3.84: a person pressed Start, so a person's earlier Stop no
            # longer latches the brain out. Lifted FIRST, before the build: a
            # D-pad Stop pressed while the mission is set up latches it again,
            # and the mission's first command ends it `cancelled` by that Stop.
            # A start refused after this puts it back (3.76 K2, below).
            resume = getattr(robot(), "resume_autonomy", None)
            refuse_if_stopping()
            if not lift:
                # 3.163.B: a schedule opens the mission only if no Stop is
                # latched, read and opened in one step on the robot server.
                refused = await asyncio.to_thread(stopping.ask, robot().open_mission)
                if refused:
                    raise SkipStart(PERSON_STOP_LATCHED, f"latched by {refused.get('by')}")
                opened = getattr(robot(), "mission_id", None)
            elif resume is not None:
                if req.stop_mark is not None:
                    resume = functools.partial(resume, mark=req.stop_mark.model_dump(),
                                               stops=list(req.own_stops))
                try:
                    lifted = await asyncio.to_thread(stopping.lift, resume)
                except StartRefused as e:
                    # 3.399.R: a person's Stop stands, and this start with its
                    # mark does not cover it. Nothing was lifted.
                    raise StartNotMade(e.reason if e.reason in START_REFUSALS else NO_ANSWER, e.mark)
                except StartUnanswered as e:
                    # It may have lifted a Stop, or may do so when it lands
                    # late: `stopping` voids it, and nothing starts until then.
                    logger.warning("the robot server did not take the start: %s", e)
                    raise StartNotMade(NO_ANSWER)
                except RobotTransportError as e:
                    # A 4xx: it answered, and ran nothing. Its own words then
                    # (a wrong access code, say): a second tap changes nothing.
                    logger.warning("the robot server refused the start: %s", e)
                    raise HTTPException(status_code=503, detail=f"the robot refused the Start: {e}")
                except Exception as e:  # noqa: BLE001 -- 3.399.R: never a mission on an unknown latch
                    logger.warning("the start failed at the robot server: %s", e)
                    raise StartNotMade(NO_ANSWER)
            # 3.81.E: a runner reads as not running before `_finish` has
            # closed its policy (the car's stop comes first), and the close
            # is what frees its perception models. Building now would hold
            # two pipelines at once (3.81 C2: 377 MB free with the local
            # VLM resident). Bounded: a close that never lands costs a wait,
            # not the start.
            finished = getattr(runner, "finished", None)
            if finished is not None and not finished.is_set():
                if not await asyncio.to_thread(finished.wait, PREVIOUS_CLOSE_WAIT_S):
                    logger.warning("the previous mission had not finished closing "
                                   "after %.0f s; building anyway", PREVIOUS_CLOSE_WAIT_S)
                if build["stopped"]:
                    # Stopped while waiting: never load the models at all.
                    raise HTTPException(status_code=409,
                                        detail="Stopped while the mission was being set up.")
            # Off the event loop: building a vision runner now makes a
            # blocking GET to the vision service to validate model_id, and a
            # slow or dead service would otherwise stall the loop for the
            # whole request timeout -- hanging /mission/status and /health
            # for the twin that is polling them. Construction is pure
            # otherwise, so a thread is safe.
            runner = await asyncio.to_thread(make_runner, robot(), req)
            if build["stopped"]:
                # 3.76 C2: Stop was pressed while this mission was being set
                # up. It never starts, so nothing it would do ever moves the
                # car. Discarded while `building` still holds the slot (3.76
                # K2): a start in this await passed the 409 check, and its
                # wait for the last close read the OLD runner -- two
                # perception pipelines at once (3.81.E).
                await _discard_quietly(runner)
                raise HTTPException(status_code=409,
                                    detail="Stopped while the mission was being set up.")
            # 3.90 E: the stream's cursor, read while this start still holds
            # the build slot (review: read after it, a Stop in the await was
            # lost and a second start passed the 409) and before the mission
            # can move (a failure refuses the start, never a 500 over a
            # running mission). One before the newest, so the frame the
            # opening tick takes is filed too.
            record_from = None
            if req.record_walk is not None:
                try:
                    latest = await asyncio.to_thread(_frames_reader(robot())[1])
                    record_from = max(0, int(latest.get("latest_seq", 0)) - 1)
                except Exception as e:  # noqa: BLE001
                    await _discard_quietly(runner)
                    raise ValueError(f"record_walk: the robot's frames could not be read: {e}")
                if build["stopped"]:
                    await _discard_quietly(runner)
                    raise HTTPException(status_code=409,
                                        detail="Stopped while the mission was being set up.")
            built = True
        except drills.DrillNotAllowed as e:
            await put_back(lifted)
            await close_opened(opened)
            raise HTTPException(status_code=403, detail=str(e))
        except ValueError as e:
            await put_back(lifted)
            await close_opened(opened)
            raise HTTPException(status_code=400, detail=str(e))
        except Exception:
            await put_back(lifted)
            await close_opened(opened)
            raise
        finally:
            state["naming"] = None
            if not built:
                state["building"] = None
                logger.info("mission start refused; mission ID back to %s", previous_id or "-")
                set_mission_id(previous_id)

        # 3.443: built, and the slot is kept until the runner is in (the
        # `finally` below): a second start gets the 409, a Stop is seen, and
        # a shutdown signal finds a start in flight.
        # 3.53: the generation bump stops an old loop still finishing from
        # starting a late confirmation for itself.
        # 3.161.B K2: from here until the runner is installed the start sends
        # its own (possibly reduced) set; the keeper holds off. A count, not a
        # time (review: a slow start outlasted a timed hold), dropped in a
        # finally (review: a start that raises must not hold it).
        state["nogo_starting"] = state.get("nogo_starting", 0) + 1
        previous_rec = state["mission_recorder"]

        def refuse_the_built():
            """The brain is shutting down (3.434.F), or a Stop landed in an
            await since the build (3.443), as one during the build does."""
            refuse_if_stopping()
            if build["stopped"]:
                raise HTTPException(status_code=409,
                                    detail="Stopped while the mission was being set up.")

        try:
            state["generation"] += 1
            state["tick_timeout_s"] = getattr(runner, "tick_timeout_s", state["tick_timeout_s"])
            runner.started_by = started_by      # 3.163.B: None for a person's start
            # 3.161 (D2): the saved map's zones, to the mission and the robot
            # server, before it can move. No saved map: none (and none sent).
            # 3.161.B part 2 (E4): the mission's dock is read first, so a zone
            # over it is left out of both (and reported).
            try:
                pose, frame_id = await asyncio.to_thread(_pose_and_frame)
            except Exception as e:  # noqa: BLE001 -- no frame read: no zones, never a refusal
                logger.warning("no-go zones: the pose could not be read at start: %s", e)
                pose, frame_id = None, None
            if pose and hasattr(runner, "read_dock"):
                runner.read_dock(pose)          # the same read (review): it asks nothing
            if frame_id:
                # 3.445: the body, for the zones over the dock, asked off this
                # event loop (a silent robot server held a Stop with it), and
                # before the store is read: an edit meanwhile is in the set sent.
                await asyncio.to_thread(runner._dock_clear_m)
                refuse_the_built()
                zones = nogo_store_mod.default_store().zones(frame_id)
                runner.set_nogo(frame_id, zones, ask=False)
                state["nogo_sent"] = await asyncio.to_thread(_nogo_send, frame_id,
                                                             list(runner.nogo_zones))
            # Review: a pose not usable at the start (a SLAM restart's first
            # seconds) is not a mission without zones -- explore asks for the
            # saved map's zones once its pose names one.
            runner.nogo_source = nogo_store_mod.default_store().zones
            # Off the tick's thread (review 2): a slow robot server never holds a tick.
            runner.nogo_sink = functools.partial(_nogo_sink, runner)
            if getattr(runner, "explore_held_keep", "off") == "on":
                runner.agent.held_sink = functools.partial(_held_sink, pose)    # 3.230.D

            refuse_the_built()                  # before a record is opened for it
            if previous_rec is not None:
                previous_rec.stop()             # finishes once its runner has stopped
            state["mission_recorder"] = await _open_mission_record(req, runner)
            read_for_start = getattr(runner, "read_for_start", None)
            if read_for_start is not None:
                refuse_the_built()          # no reads for a start already refused
                await asyncio.to_thread(read_for_start)     # `start()` asks nothing (3.445)
            refuse_the_built()              # no await from here until the runner is in
            if frame_id:
                # A zone drawn in the awaits above went to the store, not to this
                # runner (3.445, review). `start()` sends the set in force if that
                # changed; the keeper mends the robot server's copy otherwise. A
                # file that cannot be read now never empties the set read before.
                doc = nogo_store_mod.default_store().load(frame_id)
                if not doc.get("unreadable"):
                    runner.set_nogo(frame_id, doc["zones"], ask=False)
            runner.start()
            # 3.53: a new mission drops the last one's late confirmation -- only
            # once it really exists (a refused start leaves the check alone,
            # 3.443) and before it can move (its loop is not begun yet).
            cancel_reconfirm("a new mission started")
            stopping.lift_settled()         # its mission runs: the Stop stays lifted
            if state["mission_recorder"] is not None:
                state["mission_recorder"].start()
            state["fault"] = req.fault or drills.NONE
            state["runner"] = runner
            if stopping.began:                  # between the check above and here (Thermos)
                stopping.end_late(runner)
        except BaseException as e:
            # Y18 (review): a start that fails here never ran either.
            set_mission_id(previous_id)
            rec = state.get("mission_recorder")
            # 3.434.F (Thermos): the mission before it may still be writing its
            # record, and only the one in `state` is waited for. After any
            # failed start (3.443), not only a shutdown's.
            state["mission_recorder"] = previous_rec
            if rec is not None and rec.runner is runner:
                # 3.373.B: its record says the start failed, or who refused
                # it (3.443, Thermos), never a kill.
                # Before the awaits below: a shutdown can cancel any of them
                # (3.443, review), and a thread begun still finishes.
                await asyncio.to_thread(rec.abandon, e.detail if isinstance(e, HTTPException)
                                        else "the start failed")
            # Refused or failed (3.443), as one in the build is: its runner let
            # go of, a person's Stop put back. A canceled start's is the
            # shutdown hook's to put back (3.434.F).
            if not isinstance(e, asyncio.CancelledError):
                await _discard_quietly(runner)
                await put_back(lifted)
                await close_opened(opened)
            if not stopping.began:
                stopping.lift_settled()     # 3.434.F: only a shutdown puts this one back
            raise
        finally:
            state["nogo_starting"] -= 1   # the runner is in (or the start failed)
            state["building"] = None
        state["task"] = asyncio.create_task(mission_loop(runner, state["generation"]))
        if state["recorder"] is not None:
            state["recorder"].stop()       # finishes when its runner has stopped
        state["recorder"] = None
        if record_from is not None:
            # 3.90 E: from the frame the opening tick takes; ends with the
            # mission. A frame waits up to the hung-tick deadline for its
            # decision, so no tick still running is outwaited.
            state["recorder"] = StreamRecorder(
                walks, req.record_walk, _frames_reader(robot())[0], runner,
                meta={"target_object": req.target_object, "model_id": req.model_id,
                      "policy": req.policy, "frame_vote": req.frame_vote},
                settle_s=float(state["tick_timeout_s"]) + 1.0,
            ).start(after=record_from)
        if cloud_watch is not None and _runner_needs_cloud(runner):
            cloud_watch.start()  # idempotent; probes only while such a mission runs
        return {"started": True, "status": {**runner.status(), "cloud": cloud_status()}}

    @app.post(prefix + "/mission/stop", dependencies=[Depends(require_secret)])
    async def stop_mission(reason: Optional[str] = None):
        """Always available. Stops the loop AND the car -- stopping the
        thinking is not stopping the robot.

        3.448: answered within STOP_ANSWER_S or so whatever the robot server
        does. `robot_answered`: whether it answered the `/stop` this Stop sent
        or waited for; null when there was none (a mission that ended before,
        its own `/stop` answered). A `/stop` with no answer is never sent again
        by itself, only by the next Stop.

        3.373.I: `?reason=` says why (`CANCEL_REASONS`), for the mission's
        record. In the query, not a body, so nothing about it can refuse a
        Stop: a word not on the list is dropped."""
        by = time.monotonic() + STOP_ANSWER_S
        runner = state["runner"]
        why = " ".join((reason or "").lower().split()) or None
        if why is not None and why not in CANCEL_REASONS:
            logger.warning("a cancel's reason is not one of %s: %.40r", CANCEL_REASONS, why)
            why = None
        task = state["task"]
        if state["building"] is not None:
            state["building"]["stopped"] = True    # 3.76 C2: a mission being set up never starts
        # 3.53: a Stop that ENDS a running mission means no late check for
        # it -- the bump stops its loop starting one. A Stop after the
        # mission had already ended leaves the check alone: the Guide tab
        # sends one on every close, and the check never moves the robot.
        # Decided on the RUNNER, not the task: a loop can still be in its
        # post-tick sleep after the mission ended, and cancelling it there
        # skips the loop's own start_reconfirm -- so it is started here.
        ended_already = runner is not None and not runner.is_running()
        if not ended_already:
            state["generation"] += 1
            # Remembered on the runner itself: a LATER Stop (the Guide tab
            # sends one on close) must not start a check this Stop forbade,
            # even if the in-flight tick ended the mission first.
            if runner is not None:
                runner.operator_stopped = True
                if why is not None:
                    runner.cancel_reason = why      # before the end that reads it
        # Decided BEFORE the first await, and the slot claimed: a second
        # Stop sees it taken, and a Start meanwhile (which bumps the
        # generation and empties the slot) is noticed below.
        generation = state["generation"]
        claimed = (ended_already and state["reconfirm"] is None
                   and not getattr(runner, "operator_stopped", False))
        if claimed:
            state["reconfirm"] = _CLAIMED
        # 3.161.B (R-a): a loop this Stop cancels never reaches its own
        # restore of the zones; the Stop sends them below.
        cancelled = task is not None and not task.done()
        if runner is not None and (cancelled or not ended_already):
            runner.restore_generation = generation      # 3.448: before the cancel that reads it
        claim = None
        try:
            if cancelled:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            # 3.61: only the task this Stop awaited. A Start that landed
            # during the await installed its own loop; erasing it would leave
            # that mission running with no task a later Stop could cancel.
            if state["task"] is task:
                state["task"] = None
            if claimed:
                claim = asyncio.create_task(settle_claim(runner, generation))
                claims.add(claim)           # it outlives this answer if it must
                claim.add_done_callback(claims.discard)
        finally:
            if claimed and claim is None and state["reconfirm"] is _CLAIMED:
                state["reconfirm"] = None

        # 3.56 follow-up: the Stop's answer is the last status the twin draws
        # (its poll stops), so it carries `cloud` like every other status.
        if runner is None:
            # No mission has ever run: stop the car anyway.
            sent = send_stop()
            if not await _until_set(sent.done, by) or not sent.heard:
                return JSONResponse(status_code=503, content={
                    "detail": stop_unheard_words(sent), "robot_answered": False})
            return {"stopped": True, "robot_answered": True,
                    "status": {**_idle_status(), "cloud": cloud_status()}}

        sent = getattr(runner, "end_stop", None)
        if not isinstance(sent, StopSent) or (ended_already and sent.heard):
            sent = None                         # answered before this Stop, or not known
        elif ended_already and not sent.out:
            # The mission's own `/stop` failed, and a person stops again.
            sent = runner.end_stop = send_stop()
        if cancelled or not ended_already:
            # Begun by the loop's cancel, or here when no loop ran it. In order:
            # the car's stop, then the zones (3.161.B R-a).
            await _until_set(end_off_loop(runner), by)
        answered = None
        if sent is not None:
            await _until_set(sent.done, by)
            answered = sent.heard is True
        if claim is not None:
            if (await asyncio.wait({claim}, timeout=max(0.0, by - time.monotonic())))[0]:
                claim.result()
            else:
                claim.add_done_callback(claim_failed)
        # 3.70: the report is built after the stop, off this loop; give
        # it a moment so the Stop's answer usually carries it. Not with the
        # robot server silent: it reads the map there (3.448).
        done = getattr(runner, "report_done", None)
        if done is not None and answered is not False:
            await _until_set(done, time.monotonic() + 2.0)
        return {"stopped": True, "robot_answered": answered,
                "status": {**runner.status(), "cloud": cloud_status()}}

    @app.post(prefix + "/mission/explore/pick", dependencies=[Depends(require_secret)])
    async def pick_goal(req: GoalPickRequest):
        """3.88 A: a person picks explore's next goal among the candidates of
        the open choice (`status.explore.ask`). 409, and nothing sent, for no
        mission, a mission that does not ask, or a stale or unknown id. It
        never drives: the mission's next tick sends the pick to nav2 as its
        own goal, through the same gate as every goal it sends."""
        runner = state["runner"]
        pick = getattr(runner, "pick_goal", None)
        if runner is None or pick is None:
            raise HTTPException(status_code=409, detail="no mission is running")
        ok, why = pick(req.choice, req.candidate)
        if not ok:
            raise HTTPException(status_code=409, detail=why)
        return {"accepted": True, "choice": req.choice, "candidate": req.candidate}

    # ---- 3.176: a find asked in plain words ----

    def _map_room_names(strict: bool = False) -> list:
        """The room names a person gave the saved map the robot is on now
        (3.160's store, the pose's `frame_id`). [] with no saved map or no
        names; a read that fails is [] too, or the start's ValueError when
        `strict` (a name hint cannot be checked)."""
        try:
            pose = world().get_pose() or {}
            # As the mission reads it (`_name_labels`): a pose not marked
            # usable names no saved map.
            frame_id = pose.get("frame_id") if pose.get("usable") else None
            names = ([r["name"] for r in room_names_mod.default_store().rooms(frame_id)
                      if r.get("name")] if frame_id else [])
        except Exception as e:  # noqa: BLE001 -- the parse reads no names; a start refuses
            if strict:
                raise ValueError(f"a room_hint name cannot be checked: {e}")
            logger.warning("request parse: room names unreadable: %s", e)
            return []
        if strict and not frame_id:
            raise ValueError("a room_hint name needs a saved map (none is loaded)")
        return names

    @app.post(prefix + "/mission/request/parse", dependencies=[Depends(require_secret)])
    def request_parse(req: RequestParseRequest):
        """3.176: what a sentence would start, read by rules (no model, no
        paid call, nothing moves), against the saved map's room names. The
        twin shows it before Start and starts with what it showed."""
        names = _map_room_names()
        return JSONResponse({**parse_request(req.text, names).to_dict(),
                             "names_read": len(names)})

    # ---- 3.161: no-go zones a person draws on the saved map ----

    # 3.161.B (R-d, R-e): every send to the robot server, one at a time, so a
    # check made under it (whose set is newest) still holds when it lands.
    nogo_push_lock = threading.RLock()

    def _nogo_send(frame_id, zones) -> dict:
        """D2: to the robot server, which keeps a copy and passes it to the
        bridge. Only with a robot server to ask (an in-process robot has no
        route, and the offline mode dials nothing)."""
        base = config.get("world_url") or getattr(robot(), "base_url", None)
        if not base:
            return {"accepted": False, "detail": "no robot server to send them to"}
        with nogo_push_lock:
            return nogo_store_mod.push(base, robot_secret, frame_id, zones,
                                       timeout=config["request_timeout_s"])

    def _nogo_sink(runner, frame_id, zones) -> None:
        """A running mission's own set (a lookup, a late dock read), off the
        tick's thread. R-e: sent only while that mission runs -- a tick still
        in flight after a Stop never puts its reduced set over the restored one."""
        def send():
            with nogo_push_lock:
                if runner.is_running():
                    state["nogo_sent"] = _nogo_send(frame_id, zones)
        threading.Thread(target=send, daemon=True, name="nogo-send").start()

    def _held_sink(pose, frame_id, add=(), drop=(), reach_m=nogo_store_mod.HELD_REACH_M) -> dict:
        """3.230.D: explore's held marks to the map's store (`keep_held()`),
        clear of the known dock by the body's clearance. `pose` is the one
        read at the mission's start: it carries a saved map's dock. The store
        only: the running mission, the robot server and the bridge keep the
        set they have. Raises when the store refuses or a dock is known and
        the body cannot be read (nothing saved over a dock on a guess);
        explore logs it and drives on."""
        dock = _known_dock(frame_id, pose) if add else None
        return nogo_store_mod.default_store().keep_held(
            frame_id, add=add, drop=drop, reach_m=reach_m, dock=dock,
            clear_m=_body_clear_m() if dock else None)

    def _nogo_running(runner, frame_id):
        """The running mission, if it is on `frame_id` (or on no saved map yet)."""
        if runner is not None and getattr(runner, "is_running", lambda: False)():
            if getattr(runner, "nogo_frame", None) in (None, frame_id):
                return runner
        return None

    def _body_clear_m() -> Optional[float]:
        """3.312: how far a zone keeps from the dock's last leg -- the body's
        (`nogo.dock_clear_m` of the footprint the robot server describes,
        `GET /body`; RemoteRobot keeps it once read). Read OUTSIDE the send
        lock (a first read is a network call). None when the body cannot be
        read: then no zone is left out for the dock (`_split_for_dock`), as
        when none is known, so every zone a person drew stays in force (the
        runner does the same, `MissionRunner._dock_clear_m`). Warned once a
        failing streak, not every keeper poll."""
        try:
            clear = nogo_mod.dock_clear_m(robot().describe().footprint)
        except Exception as e:  # noqa: BLE001 -- keep the zones in force, say so
            if not state.get("body_clear_warned"):
                state["body_clear_warned"] = True
                logger.warning("no-go zones: the body's description cannot be read (%s); "
                               "none is left out for the dock until it can be", e)
            return None
        state["body_clear_warned"] = False
        return clear

    def _split_for_dock(zones, dock, clear_m) -> tuple:
        return nogo_store_mod.split_for_dock(zones, dock if clear_m is not None else None,
                                             clear_m)

    def _known_dock(frame_id, pose=None):
        """3.161.B part 2 (E2): the dock for `frame_id` -- the saved map's (a
        matched reload's pose carries it), else the trip-home dock of the
        mission running on that map; None when none is known. Never a
        finished mission's (review: its start pose is no dock once ended)."""
        if pose and pose.get("usable") and pose.get("frame_id") == frame_id \
                and isinstance(pose.get("dock"), dict):
            d = docking.dock_from_pose(pose)
            if d is not None and d.get("source") == docking.SAVED_MAP:
                return d
        live = _nogo_running(state.get("runner"), frame_id)
        if live is not None and hasattr(live, "_nogo_dock"):
            return live._nogo_dock()
        return None

    def _nogo_restore(runner, generation=None) -> None:
        """Review 2: a mission that left zones out for its own (start-pose)
        dock has ended -- on its own, aborted, or stopped by a person (3.161.B
        R-a..R-c): the robot server gets the stored set again, as the editor
        now shows it (split for the saved map's dock only). R-d: never for a
        mission a later start superseded (its `generation`, checked under the
        send lock the start's own send takes)."""
        frame_id = getattr(runner, "nogo_frame", None)
        if not frame_id or not getattr(runner, "nogo_dock_refused", None) \
                or state.get("runner") is not runner:
            return
        pose, now = _pose_and_frame()
        if now != frame_id:
            return
        dock = _known_dock(frame_id, pose)
        clear_m = _body_clear_m() if dock else None
        with nogo_push_lock:
            if state.get("runner") is not runner or (
                    generation is not None and state["generation"] != generation):
                return
            # Read under the lock (review): an edit stored meanwhile is sent
            # by its own route under this lock, and never undone by this one.
            zones = nogo_store_mod.default_store().zones(frame_id)
            state["nogo_sent"] = _nogo_send(
                frame_id, _split_for_dock(zones, dock, clear_m)[0])

    nogo_keeper = {"stop": None, "thread": None}

    def _nogo_keep_once(last: dict) -> Optional[str]:
        """3.161.B K2 (replaces R-f's single start-up attempt): one pass of
        the keeper. Sends the set in force for the saved map the pose names
        when that (SLAM session, map) has not taken a send yet, or when the
        robot server's copy or the bridge behind it lacks the set; with
        nothing stored for the map, an empty set only to clear a copy still
        holding zones (review). Never anything else, never a move. Returns
        None when nothing needed sending or the send was taken, else why it
        failed. A pose read that fails is a failure only while zones are
        stored for the last map the pose named (or, before any, for any map).
        `last` carries the (map_id, frame_id) that last took a send, and the
        last frame named."""
        base = config.get("world_url") or getattr(robot(), "base_url", None)
        if not base:
            return None
        store = nogo_store_mod.default_store()
        try:
            pose, frame_id = _pose_and_frame()
        except Exception as e:  # noqa: BLE001 -- the robot server not up yet
            owed = store.zones(last["frame"]) if last.get("frame") else store.any_zones()
            return f"the pose could not be read: {e}"[:200] if owed else None
        if not frame_id:
            return None                     # no saved map named (yet): nothing to keep
        last["frame"] = frame_id
        key = (pose.get("map_id"), frame_id)
        if key == last.get("key"):
            want = _nogo_in_force(frame_id, pose)
            if want is None or not nogo_store_mod.lacking(
                    nogo_store_mod.held(base, robot_secret, timeout=config["request_timeout_s"]),
                    frame_id, want):
                return None
        elif not store.zones(frame_id):
            # R-f: nothing stored for a new map, nothing to give back -- unless
            # the copy still holds zones (another map's), which a clear ends.
            copy = nogo_store_mod.held(base, robot_secret, timeout=config["request_timeout_s"])
            if not (isinstance(copy, dict) and copy.get("zones")):
                last["key"] = key
                return None
        with nogo_push_lock:
            zones = _nogo_in_force(frame_id, pose)
            if zones is None:
                return None                 # a start or a mission's own send has it
            reply = _nogo_send(frame_id, zones)
            state["nogo_sent"] = reply
        if reply.get("accepted") and reply.get("sent") is not False:
            last["key"] = key
            logger.info("no-go zones: %d kept at the robot server (%s, %s)",
                        len(zones), frame_id, key[0])
            return None
        return str(reply.get("detail") or "refused")[:200]

    def _nogo_in_force(frame_id, pose) -> Optional[list]:
        """The set in force for `frame_id` now, decided under the send lock
        (the dock too: review, a mission ending between the reads): a running
        mission's own set when it runs on that map (E4: never the stored set
        over its reduced one), else the stored set split for the saved dock.
        None while a start is between its generation bump and its runner, or
        a mission runs that has no saved map yet."""
        clear_m = _body_clear_m()
        with nogo_push_lock:
            if state.get("nogo_starting"):
                return None
            live = _nogo_running(state.get("runner"), frame_id)
            if live is not None:
                if getattr(live, "nogo_frame", None) != frame_id:
                    return None
                return list(live.nogo_zones)
            return _split_for_dock(
                nogo_store_mod.default_store().zones(frame_id), _known_dock(frame_id, pose),
                clear_m)[0]

    def _nogo_keeper(stop: threading.Event) -> None:
        """3.161.B K2: a new stack must not run with an empty keepout mask
        while zones are stored. Polls every NOGO_KEEP_POLL_S; after a failed
        send backs off through NOGO_BACKOFF_S (the last step for ever), one
        warning a failed attempt, and at the cap a repeat of the same reason
        at most every NOGO_REPEAT_LOG_S. Never gives up. `stop` is this
        thread's own (review: a restart's clear never revives an old one)."""
        last: dict = {"key": None, "frame": None}
        failures, said, said_at = 0, None, 0.0
        while not stop.is_set():
            try:
                why = _nogo_keep_once(last)
            except Exception as e:  # noqa: BLE001 -- the loop must outlive any one pass
                why = f"{type(e).__name__}: {e}"[:200]
            if stop.is_set():
                return
            if why is None:
                if failures:
                    logger.info("no-go zones: kept after %d failed attempt(s)", failures)
                failures, said = 0, None
                stop.wait(NOGO_KEEP_POLL_S)
                continue
            step = NOGO_BACKOFF_S[min(failures, len(NOGO_BACKOFF_S) - 1)]
            at_cap = failures >= len(NOGO_BACKOFF_S)
            failures += 1
            now = time.monotonic()
            if not at_cap or why != said or now - said_at >= NOGO_REPEAT_LOG_S:
                logger.warning("no-go zones not taken (attempt %d, next in %.0f s): %s",
                               failures, step, why)
                said, said_at = why, now
            stop.wait(step)

    @app.on_event("startup")
    async def _nogo_startup():
        stop = threading.Event()
        thread = threading.Thread(target=_nogo_keeper, args=(stop,), daemon=True,
                                  name="nogo-keeper")
        nogo_keeper.update(stop=stop, thread=thread)
        thread.start()

    @app.on_event("shutdown")
    def _nogo_keeper_end():
        if nogo_keeper["stop"] is not None:
            nogo_keeper["stop"].set()
            by = state.get("shutdown_by")       # 3.434.B: the shutdown's one deadline
            left = 2.0 if by is None else min(2.0, by - time.monotonic())
            nogo_keeper["thread"].join(timeout=max(0.0, left))

    app.state.nogo_restore = _nogo_restore          # tests drive mission_loop's end with it

    def _nogo_apply(runner, frame_id, zones, dock=None) -> dict:
        """The zones for `frame_id` to the running mission (if it is on that
        map) and to the robot server -- those in force only (E4: not one
        covering the dock). Returns the robot server's answer."""
        # 3.161.B review: decided and sent under the send lock, so an edit
        # begun while a mission ran never lands that mission's reduced set
        # after the restore that followed its Stop.
        clear_m = _body_clear_m() if dock else None
        with nogo_push_lock:
            live = _nogo_running(runner, frame_id)
            if live is not None:
                live.set_nogo(frame_id, zones)
                zones = list(live.nogo_zones)
            else:
                zones = _split_for_dock(zones, dock, clear_m)[0]
            state["nogo_sent"] = _nogo_send(frame_id, zones)
            return state["nogo_sent"]

    def _dock_conflicts(frame_id, zones, dock) -> list:
        live = _nogo_running(state.get("runner"), frame_id)
        if live is not None and getattr(live, "nogo_frame", None) == frame_id:
            out = set(getattr(live, "nogo_dock_refused", ()))
            return [{"id": z["id"], "reason": nogo_store_mod.DOCK_CONFLICT}
                    for z in zones if z["id"] in out]
        clear_m = _body_clear_m() if dock else None
        return nogo_store_mod.dock_report(zones, dock if clear_m is not None else None, clear_m)

    def nogo_view(frame_id, doc=None, dock=None) -> dict:
        if not frame_id:
            return {"frame_id": None, "closed": nogo_store_mod.CLOSED_NO_FRAME,
                    "zones": [], "rev": 0}
        doc = doc or nogo_store_mod.default_store().load(frame_id)
        return {"frame_id": frame_id, "closed": None, "rev": doc["rev"], "zones": doc["zones"],
                "max": nogo_mod.MAX_ZONES, "unreadable": doc.get("unreadable"),
                "sent": state.get("nogo_sent"),
                # E4/E6: stored zones over the dock, not in force (a person deletes them):
                # the running mission's own list when one is on this map (review).
                "dock_conflicts": _dock_conflicts(frame_id, doc["zones"], dock),
                "dock_known": dock is not None}

    def _pose_and_frame():
        pose = world().get_pose() or {}
        return pose, (pose.get("frame_id") if pose.get("usable") else None)

    @app.get(prefix + "/mission/nogo", dependencies=[Depends(require_secret)])
    def nogo_get():
        """3.161: the zones on the saved map the robot is on, from the local file."""
        try:
            pose, frame_id = _pose_and_frame()
        except Exception as e:  # noqa: BLE001 -- the editor says so, never a 500
            return {"frame_id": None, "closed": f"The map can't be read now ({e}).",
                    "zones": [], "rev": 0}
        return nogo_view(frame_id, dock=_known_dock(frame_id, pose))

    @app.post(prefix + "/mission/nogo", dependencies=[Depends(require_secret)])
    def nogo_edit(req: NoGoRequest):
        """3.161: one edit on the saved map the person saw (409 for another
        map, or zones another edit changed meanwhile), stored, then sent to
        the robot server and the running mission."""
        try:
            pose, frame_id = _pose_and_frame()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=503, detail=f"the map can't be read now ({e})")
        if not frame_id or req.frame_id != frame_id:
            raise HTTPException(status_code=409, detail=nogo_store_mod.CLOSED_NO_FRAME
                                if not frame_id else "another saved map: reload")
        zone = req.zone
        if req.op == "add" and req.line is not None:
            try:
                (xa, ya), (xb, yb) = req.line
                zone = nogo_mod.wall_from_line(xa, ya, xb, yb)
            except (TypeError, ValueError, nogo_mod.ZoneRefused) as e:
                raise HTTPException(status_code=422, detail=f"a wall is two points: {e}")
        dock = _known_dock(frame_id, pose) if frame_id else None
        clear_m = _body_clear_m() if dock else None
        judge = dock if clear_m is not None else None
        if dock and judge is None and req.op == "add" \
                and (zone or {}).get("kind") != "stairs":
            # 3.312: a draw over the dock is refused by the body's clearance;
            # with the body unreadable it cannot be judged, so it is not taken.
            # A stairs zone is (a hard stop in the robot server, never left
            # out for the dock: 3.243 D1): stored and sent unjudged.
            raise HTTPException(status_code=503, detail="the robot's body can't be read now "
                                "(its size decides how near the dock a zone may go): try again")
        try:
            doc = nogo_store_mod.default_store().edit(frame_id, req.op, rev=req.rev, zone=zone,
                                                      zone_id=req.zone_id, dock=judge,
                                                      clear_m=clear_m)
        except nogo_store_mod.NoGoRefused as e:
            raise HTTPException(status_code=409, detail=str(e))
        _nogo_apply(state["runner"], frame_id, doc["zones"], dock)
        return nogo_view(frame_id, doc, dock)

    # ---- 3.160: rooms a person names on the saved map ----

    def _read_world():
        w = world()
        m, pose = w.get_map(), w.get_pose()
        return m, (pose or {}).get("frame_id")

    def rooms_view(names_store, m, frame_id, seg=None) -> dict:
        """The map's room cut with the person's names over it, the model's
        suggestions (the current or last mission's labels), and the stored
        rooms a re-map left unplaced. `closed` says why nothing can be named.
        `cut` and `owner` are run-length lists; `cut_hash` and `rev` are what
        an edit must name (the cut it was drawn on, the names it saw)."""
        if not m or not m.get("usable", True) or "cells" not in m:
            return {"frame_id": frame_id, "closed": "No map yet.", "rooms": []}
        if not frame_id:
            return {"frame_id": None, "rooms": [],
                    "closed": "Survey first: names are kept with the saved map."}
        seeds = []
        st = state["runner"].status() if state["runner"] is not None else {}
        for block in ("survey", "room_labels"):
            seeds += [x for x in ((st.get(block) or {}).get("seeds") or [])
                      if len(x) == 3 and x[2] and x[2] != room_labels_mod.UNCLEAR]
        return {"frame_id": frame_id, "closed": None,
                **room_names_mod.editor_view(names_store, m, frame_id, seg, seeds)}

    @app.get(prefix + "/mission/rooms", dependencies=[Depends(require_secret)])
    def rooms_get():
        """3.160: the rooms to name, answered to the twin. The board's backup copies the file (3.380)."""
        try:
            m, frame_id = _read_world()
        except Exception as e:  # noqa: BLE001 -- the editor says so, never a 500
            return {"frame_id": None, "closed": f"The map can't be read now ({e}).", "rooms": []}
        return rooms_view(room_names_mod.default_store(), m, frame_id)

    @app.post(prefix + "/mission/rooms/names", dependencies=[Depends(require_secret)])
    def rooms_names(req: RoomNamesRequest):
        """3.160: one edit, on the saved map, the room cut and the names the
        person saw (409 for another saved map, a cut that changed, or names
        another edit changed meanwhile: reload). The map's own version moves
        while the robot drives; only a change to the cut refuses. Nothing here
        reaches the robot server, the bridge or nav2."""
        store = room_names_mod.default_store()
        try:
            m, frame_id = _read_world()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=503, detail=f"the map can't be read now ({e})")
        if not frame_id or req.frame_id != frame_id:
            raise HTTPException(status_code=409, detail="Survey first: names are kept with the "
                                "saved map." if not frame_id else "another saved map: reload")
        if not m or "cells" not in m:
            raise HTTPException(status_code=409, detail="no map now: reload")
        seg, _ = room_labels_mod.segment(m)
        if req.cut_hash is not None:
            if req.cut_hash != room_names_mod.cut_hash(seg):
                raise HTTPException(status_code=409, detail="the rooms changed shape since they "
                                    "were drawn: reload")
        elif req.map_version != m.get("map_version"):
            raise HTTPException(status_code=409, detail="the map changed since it was drawn: reload")

        def target(t):
            if t is None:
                return None
            if isinstance(t, str) and re.fullmatch(r"c[0-9]{1,6}", t):
                return int(t[1:])
            if isinstance(t, str) and re.fullmatch(r"s[0-9]{1,4}", t):
                return t
            raise HTTPException(status_code=422, detail=f"a room is c<n> or s<n>, not {t!r}")
        kw = {k: v for k, v in (("room", target(req.room)), ("other", target(req.other)),
                                 ("name", req.name), ("line", req.line), ("index", req.index))
              if v is not None}
        try:
            store.edit(frame_id, m, seg, req.op, rev=req.rev, **kw)
        except room_names_mod.NamesRefused as e:
            raise HTTPException(status_code=409, detail=str(e))
        return rooms_view(store, m, frame_id, seg)

    def saw_call(fn, *args):
        """3.162: one read or delete of the report store; a refused id or file is a 404."""
        try:
            return fn(*args)
        except what_i_saw_mod.ReportRefused as e:
            raise HTTPException(status_code=404, detail=str(e))

    def saw_image(mission_id: str, name: str) -> Response:
        return Response(saw_call(_saw_store().image, mission_id, name), media_type="image/jpeg",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})

    @app.get(prefix + "/mission/reports", dependencies=[Depends(require_secret)])
    def mission_reports():
        """3.162: one line for each kept mission, the newest first (no images)."""
        return {"reports": _saw_store().list()}

    @app.get(prefix + "/mission/reports/{mission_id}", dependencies=[Depends(require_secret)])
    def mission_report(mission_id: str):
        return saw_call(_saw_store().get, mission_id)

    @app.get(prefix + "/mission/reports/{mission_id}/found.jpg", dependencies=[Depends(require_secret)])
    def mission_report_found(mission_id: str):
        return saw_image(mission_id, "found.jpg")

    @app.get(prefix + "/mission/reports/{mission_id}/thumbs/{name}", dependencies=[Depends(require_secret)])
    def mission_report_thumb(mission_id: str, name: str):
        return saw_image(mission_id, f"thumbs/{name}")

    @app.get(prefix + "/mission/reports/{mission_id}/debrief/{name}", dependencies=[Depends(require_secret)])
    def mission_report_debrief_frame(mission_id: str, name: str):
        """3.359: a frame the debrief cites (the peak sighting, a near miss)."""
        return saw_image(mission_id, f"debrief/{name}")

    @app.delete(prefix + "/mission/reports/{mission_id}", dependencies=[Depends(require_secret)])
    def mission_report_delete(mission_id: str):
        """3.162: every file of one report. One that cannot finish is an error, never a yes."""
        try:
            return {"deleted": saw_call(_saw_store().delete, mission_id)}
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"not deleted: {e}")

    def _save_settled(runner, live: dict) -> bool:
        """3.175.H: the runner says this mission's inventory save settled
        (`saved` or `failed`) for the live report's `mission_id`. A runner
        that does not say, or raises, has not settled."""
        try:
            got = getattr(runner, "inventory_save_state", None)
            st = got() if got is not None else None
        except Exception:  # noqa: BLE001 -- unknown reads as not settled
            return False
        return (isinstance(st, dict) and st.get("state") in ("saved", "failed")
                and bool(live.get("mission_id")) and st.get("mission_id") == live.get("mission_id"))

    @app.get(prefix + "/mission/last-seen", dependencies=[Depends(require_secret)])
    def mission_last_seen(name: str = ""):
        """3.175.C: where a named thing was last seen, from the chain head
        (the running mission's inventory, else the newest saved map's head)
        and 3.162's reports. Read-only and local: no pose, no map, no robot,
        no bridge; nothing moves (`brain/last_seen.py`)."""
        try:
            last_seen_mod.clean_name(name)        # a bad name reads nothing
        except last_seen_mod.NameRefused as e:
            raise HTTPException(status_code=422, detail=str(e))
        runner = state["runner"]
        live = None
        if runner is not None:
            report = getattr(runner, "inventory_report", None)
            got = report() if report is not None else None
            if isinstance(got, dict) and got.get("frame_id"):
                live = got
        try:
            running = bool(getattr(runner, "is_running", lambda: False)())
        except Exception:  # noqa: BLE001 -- a runner mid-teardown is not running
            running = False
        # 3.175.G/H: the heads to read, in order.
        # - A mission of this brain that carried the chain (`carry_seq` > 0)
        #   holds it and its own looks: it alone -- running, with no wait;
        #   ended, until its save settles.
        # - One that never carried (running or ended): its own inventory, then
        #   the saved chain on ITS map, until its save settles. Its doubtful
        #   yields to a place seen in the saved head (it never looked there).
        # - Settled -- the runner says its save for this `mission_id` was
        #   written or failed (3.175.H; never inferred from the store) -- or
        #   no mission: the newest saved map, as the next find would carry it.
        #   A failed save is in no chain, so a find would not recall it.
        try:
            if live is not None and running and carry_seq_of(live) > 0:
                heads = [(live, "mission")]
            else:
                inv = inventory_store_from_config(config)
                # A save still being written is waited for before the
                # directory is listed (3.175.C review), and before the
                # runner's save state is read (it settles before the count
                # drops: 3.175.H).
                key = str(inv.local_dir.resolve())
                with inventory_store_mod._PENDING_COND:
                    if not inventory_store_mod._PENDING_COND.wait_for(
                            lambda: not inventory_store_mod._PENDING.get(key),
                            inventory_store_mod.PENDING_WAIT_S):
                        raise TimeoutError(f"an inventory save still in flight after "
                                           f"{inventory_store_mod.PENDING_WAIT_S:.0f} s")
                heads = None
                if live is not None and (running or not _save_settled(runner, live)):
                    # A mission that carried holds the chain and its own
                    # looks: alone, so a row it dropped or doubted never
                    # comes back from the older saved head (review of
                    # fefd4bc7). One that never carried: then its map's.
                    heads = [(live, "mission")]
                    if carry_seq_of(live) == 0:
                        saved = inv.latest_for(live["frame_id"])
                        if saved is not None:
                            heads.append((saved, "saved"))
                if heads is None:
                    heads = [(last_seen_mod.saved_head(inv), "saved")]
        except TimeoutError as e:
            raise HTTPException(status_code=503, detail=f"a mission's memory is still being saved: {e}")
        except OSError as e:
            raise HTTPException(status_code=503, detail=f"the memory can't be read now ({e})")
        store = _saw_store()

        def reports():
            # Lazily, newest first: only as many as `when` needs.
            for line in store.list():
                try:
                    yield store.get(line["mission_id"])
                except what_i_saw_mod.ReportRefused:
                    continue                      # deleted since it was listed

        # 3.175.G: the words as given first (a label like "t-shirt" or "plant
        # in pot" is asked whole); not seen, a sentence's target by 3.176's
        # rules (no room names, so no world) -- a twin whose read failed sends
        # the words as typed -- only if it is whole words of the name (a
        # hyphen or dash joins words: the rules cut "t-shirt" to "t") and two
        # letters or more.
        names = [last_seen_mod.clean_name(name)]
        target = parse_request(name, []).target
        if target and target != names[0] and len(target) >= 2 and re.search(
                r"(?<![\w\-\u2010-\u2015])" + re.escape(target) + r"(?![\w\-\u2010-\u2015])",
                names[0]):
            names.append(target)
        first = None
        try:
            # The exact words before the target, across every head (review of
            # eff57ec7). Within a name, heads in order -- but a mission head
            # that never carried the chain (`carry_seq` 0) has not looked at
            # the saved places, so its weak row is no evidence against them:
            # then a place seen in a later head comes before its doubtful
            # (reviews of efdd037b). A head that carried did look: its
            # doubtful stands (review of f3f035e4).
            weak_first = live is not None and heads[0][0] is live and carry_seq_of(live) == 0
            for n in names:
                doubtful = None
                for head, source in heads:
                    got = last_seen_mod.answer(n, head, reports(), source=source)
                    first = first or got
                    if got["status"] == last_seen_mod.SEEN:
                        return JSONResponse(got)
                    if got["status"] == last_seen_mod.DOUBTFUL:
                        if not weak_first:
                            return JSONResponse(got)
                        doubtful = doubtful or got
                if doubtful is not None:
                    return JSONResponse(doubtful)
            return JSONResponse(first)
        except OSError as e:
            raise HTTPException(status_code=503, detail=f"the reports can't be read now ({e})")

    @app.get(prefix + "/mission/inventory", dependencies=[Depends(require_secret)])
    async def mission_inventory():
        """3.46: every object the current (or last) mission saw, and where.
        `inventory: null` before any mission, or for a runner without one."""
        runner = state["runner"]
        report = getattr(runner, "inventory_report", None)
        return {"inventory": report() if report is not None else None}

    # ---------- 3.163.B: schedules (control/scheduler.py) ----------

    schedule_store = ScheduleStore(config["schedule_dir"])
    # Where the robot is docked: the last mission's `status.dock`, else the
    # pose at the first check (amendment 9: every simulated run starts docked).
    dock_seen: dict = {"dock": None}

    def _note_dock() -> None:
        """At every tick until one is known: the pose, taken as the dock.
        Only in the simulator (every run there starts docked, amendment 9):
        on a real robot the dock is only ever a mission's own `status.dock`."""
        if dock_seen["dock"] is not None or dock_seen.get("not_sim"):
            return
        get_health = getattr(robot(), "get_health", None)
        if get_health is None:
            return
        try:
            mode = get_health().get("mode")
        except Exception:  # noqa: BLE001 -- unreachable now: asked again next tick
            return
        if mode != "sim":
            dock_seen["not_sim"] = True      # asked once: a robot's mode does not change
            return
        pose = world().get_pose() or {}
        if pose.get("usable"):
            dock_seen["dock"] = {"x_m": pose["x_m"], "y_m": pose["y_m"],
                                 "theta": pose["heading_deg"]}

    def _docked() -> Optional[str]:
        """None when the SLAM pose is on the known dock, else why not."""
        r = state["runner"]
        known = (r.status().get("dock") if r is not None else None) or dock_seen["dock"]
        pose = world().get_pose() or {}
        if not pose.get("usable"):
            raise LookupError("SLAM has no pose yet")
        if known is None:
            return "no dock is known yet"
        off_m = math.hypot(pose["x_m"] - known["x_m"], pose["y_m"] - known["y_m"])
        off_deg = abs((pose["heading_deg"] - known["theta"] + 180.0) % 360.0 - 180.0)
        if off_m > docking.DOCK_TOL_M or off_deg > docking.DOCK_TOL_DEG:
            return f"{off_m:.2f} m, {off_deg:.0f} deg from the dock"
        return None

    def _schedule_policy(s: dict) -> str:
        return config["schedule_find_policy" if s["job"] == "find" else "schedule_survey_policy"]

    def _check_schedule_policies(body: dict) -> None:
        """3.322: each schedule that can fire has a registered policy that
        fits its job (a survey's takes surveys), or ValueError naming the
        schedule. A disabled schedule, or all of them switched off, is not
        asked: that is how a person stops one this brain cannot run (the
        twin sends the whole list), and its due time is asked at start."""
        if not body["enabled"]:
            return
        for s in body["schedules"]:
            if not s["enabled"]:
                continue
            try:
                mission_policies.schedule_policy(s["job"], _schedule_policy(s))
            except ValueError as e:
                raise ValueError(f"schedule {s['id']}: {e}") from None

    def _check_sync(sched_state: dict, s: dict) -> Optional[tuple]:
        """D3's checks, in order: (reason, detail) or None. Blocking reads."""
        if not sched_state.get("enabled") or not s.get("enabled"):
            return DISABLED, ""
        get_health = getattr(robot(), "get_health", None)
        if get_health is None:
            return ROBOT_UNREACHABLE, "this robot client cannot read /health"
        if stopping.waiting:            # 3.399.R
            return ROBOT_UNREACHABLE, START_REFUSALS[WAITING]
        try:
            health = get_health()
        except Exception as e:  # noqa: BLE001
            return ROBOT_UNREACHABLE, str(e)[:200]
        if "autonomy_latch" not in health:
            # A robot server older than 3.163.B would lift a Stop on our start.
            return ROBOT_UNREACHABLE, "the robot server is too old to start a schedule safely"
        if health.get("mode") != "sim" and not config["schedules_on_robot"]:
            return NOT_ALLOWED_HERE, ""
        runner = state["runner"]
        if (runner is not None and runner.is_running()) or state["building"] is not None:
            return MISSION_RUNNING, ""
        latch = health.get("autonomy_latch")
        if latch:
            if latch.get("lapsed"):
                return AUTONOMY_LAPSED, f"the lease of {latch.get('by')} lapsed"
            return PERSON_STOP_LATCHED, f"latched by {latch.get('by')}"
        holder = health.get("authority_holder")
        if holder and driver_priority(holder) == DRIVER_MANUAL:
            return PERSON_HOLDING, f"{holder} holds the robot"
        try:
            off = _docked()
        except LookupError as e:
            # No pose: whether it is docked cannot be known, and nothing that
            # maps can run. Amendment 9: ros_not_ready, whatever the policy.
            return ROS_NOT_READY, str(e)
        except Exception as e:  # noqa: BLE001
            off = f"unreadable: {e}"
        if off:
            return NOT_DOCKED, off
        why = battery_too_low(robot())
        if why:
            return BATTERY_NOT_NORMAL, why
        return None

    schedule_detail: dict = {}

    async def schedule_check(sched_state: dict, s: dict) -> Optional[str]:
        got = await asyncio.to_thread(_check_sync, sched_state, s)
        if got is None:
            schedule_detail.pop(s["id"], None)
            return None
        schedule_detail[s["id"]] = got[1]
        return got[0]

    async def schedule_start(s: dict) -> Optional[str]:
        try:
            # 3.322: the runner's own rule, asked first, so the skip names it.
            mission_policies.schedule_policy(s["job"], _schedule_policy(s))
        except ValueError as e:
            raise SkipStart(START_REFUSED, str(e))
        req = MissionStartRequest(job=s["job"], target_object=s["target"],
                                  policy=_schedule_policy(s))
        try:
            reply = await launch(req, lift=False, started_by=f"schedule:{s['id']}")
        except HTTPException as e:
            detail = str(e.detail)
            if isinstance(e, StartNotMade) and e.refused == WAITING:
                raise SkipStart(ROBOT_UNREACHABLE, detail)
            if isinstance(e, StopStillOut):         # 3.448
                raise SkipStart(ROBOT_UNREACHABLE, detail)
            if e.status_code == 409 and detail.startswith("battery_low"):
                raise SkipStart(BATTERY_NOT_NORMAL, detail)
            if e.status_code == 409 and "already running" in detail:
                raise SkipStart(MISSION_RUNNING, detail)
            raise SkipStart(START_REFUSED, f"{e.status_code}: {detail}")
        return (reply.get("status") or {}).get("mission_id")

    async def note_dock() -> None:
        await asyncio.to_thread(_note_dock)

    scheduler = Scheduler(schedule_store, schedule_check, schedule_start, before=note_dock)
    app.state.scheduler = scheduler

    async def schedule_loop():
        while True:
            try:
                await scheduler.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 -- the loop outlives one bad pass
                logger.exception("schedule tick failed")
            await asyncio.sleep(TICK_S)

    @app.on_event("startup")
    async def _start_schedules():
        state["schedule_task"] = asyncio.create_task(schedule_loop())

    @app.on_event("shutdown")
    async def _stop_schedules():
        task = state.get("schedule_task")
        if task is not None:
            task.cancel()

    def schedules_view() -> dict:
        view = scheduler.view()
        for w in view["waiting"]:
            w["detail"] = schedule_detail.get(w["id"], "")
        # Whether this robot runs them at all (amendment 9); None: not known.
        try:
            mode = robot().get_health().get("mode")
            view["allowed"] = mode == "sim" or bool(config["schedules_on_robot"])
        except Exception:  # noqa: BLE001 -- an unreachable robot is not a refusal here
            view["allowed"] = None
        return view

    @app.get(prefix + "/schedules", dependencies=[Depends(require_secret)])
    async def get_schedules():
        return await asyncio.to_thread(schedules_view)

    @app.put(prefix + "/schedules", dependencies=[Depends(require_secret)])
    async def put_schedules(body: dict):
        try:
            clean = validate_schedules(body)
            _check_schedule_policies(clean)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        async with scheduler.lock:      # never in the middle of a tick's pass
            await asyncio.to_thread(schedule_store.save, clean, scheduler.clock())
        return await asyncio.to_thread(schedules_view)

    @app.get(prefix + "/mission/reading", dependencies=[Depends(require_secret)])
    def mission_reading(have: str = ""):
        """3.275: what the last analysed frame read (`brain/reading.py`): the
        frame's seq and time, the detector's candidates, which tier answered,
        the hazards marked and what the policy did. Read-only and local: no
        robot call, nothing moves. The frame's picture rides in the answer unless
        `have` names it already. A built JSONResponse (3.87)."""
        runner = state["runner"]
        holder = getattr(runner, "reading", None)
        if holder is None:
            return JSONResponse({"state": "none", "reading": None})
        try:
            running = bool(runner.is_running())
        except Exception:  # noqa: BLE001 -- a runner mid-teardown is not running
            running = False
        return JSONResponse(holder.view(running=running, ended=not running,
                                        now_wall=time.time(), have=have))

    @app.get(prefix + "/mission/status", dependencies=[Depends(require_secret)])
    async def mission_status():
        runner = state["runner"]
        if runner is None:
            return {**_idle_status(), "cloud": cloud_status()}
        # `fault` belongs to the request, not the mission -- the runner has
        # no idea it is a drill, which is the point of running the same
        # class either way.
        recorder = state["recorder"]
        return {**runner.status(), "fault": state["fault"], "cloud": cloud_status(),
                # 3.90 E: this mission's own recording of the frame stream
                # (never an earlier mission's, review).
                "recording": (recorder.status()
                              if recorder is not None and recorder.runner is runner else None),
                # 3.373.B: this mission's record, or why there is none.
                "record": _record_status(runner)}

    async def _proxy_recording(route: str, req: BaseModel) -> dict:
        # The routes this forwards touch no robot/runner state at all --
        # they're pure storage -- which is exactly why they're safe to
        # forward to a peer brain when *this* brain has no storage of its
        # own (e.g. teleop-brain, no EFS mount). Mission-control routes could
        # never do this: a brain's RemoteRobot is bound to one robot_url for
        # its whole process lifetime, so proxying /mission/* would tick the
        # WRONG robot. See PLAN-teleop-robot.md's "Recording proxy" section.
        # `route` is therefore restricted to /recording/* by construction --
        # both call sites pass a literal, never anything caller-supplied.
        url = config["recording_proxy_url"].rstrip("/") + route
        headers = {}
        if config["recording_proxy_secret"]:
            # UTF-8 bytes, like every other client (3.267 open work 8): httpx
            # raises UnicodeEncodeError on a non-ASCII str, uncaught here.
            headers["x-app-secret"] = config["recording_proxy_secret"].encode("utf-8")

        def _forward() -> httpx.Response:
            # Sync client run in a thread, not httpx.AsyncClient, matching
            # RemoteRobot/vision_fn_for's existing style elsewhere in
            # control/ and brain/ -- and specifically off the event loop
            # (asyncio.to_thread) since this fires once per recorded frame
            # (up to ~2/s during an active walk), not a one-off call like
            # the teleop-mode health check above.
            with httpx.Client(timeout=config["recording_proxy_timeout_s"]) as client:
                return client.post(url, json=req.model_dump(), headers=headers)

        try:
            resp = await asyncio.to_thread(_forward)
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"Recording proxy unreachable: {e}")
        if resp.status_code >= 400:
            # Surface the peer's own error (its own 403, a bad-walk-name
            # 400, ...) rather than inventing a new one -- the caller should
            # see exactly what the brain that actually owns storage said.
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        return resp.json()

    # Mounted, not defined here: the recordings Lambda mounts the same two
    # routes against the same store. `proxy` keeps this brain's
    # forward-to-a-peer behaviour (teleop-brain has no storage of its own),
    # and allow_recording is read per request so flipping it needs no
    # restart-time reasoning.
    mount_recording_routes(
        app, store,
        prefix=prefix,
        require_secret=require_secret,
        allow_recording=lambda: bool(config["allow_recording"]),
        proxy=_proxy_recording if config["recording_proxy_url"] else None,
    )

    @app.get(prefix + "/metrics", dependencies=[Depends(require_secret)])
    async def board_metrics():
        """3.366.D: the board's hardware and software metrics for the twin's
        Board health card -- now, and the high and low water marks of the
        mission or survey running and of the UTC day. Read from the
        `latest.json` that `tools/jetson/hw_metrics.py` (unit
        `picar-metrics`) replaces each second; this route only reads it.
        `HW_METRICS_LATEST` names the file; unset or "" means no logger here
        (`configured: false`). A file older than `METRICS_STALE_S` (or one
        whose clock is ahead) is answered `stale: true`, never as fresh."""
        path = os.environ.get("HW_METRICS_LATEST", "").strip()
        if not path:
            return JSONResponse({"configured": False, "stale": True, "age_s": None})
        latest, error = await asyncio.to_thread(_read_metrics, path)
        if latest is None:
            return JSONResponse({"configured": True, "stale": True, "age_s": None,
                                 "error": error})
        wall = latest.get("wall")
        age = (time.time() - wall) if isinstance(wall, (int, float)) and not isinstance(wall, bool) else None
        stale = age is None or not (-1.0 <= age <= METRICS_STALE_S)
        return JSONResponse({**latest, "configured": True, "stale": stale,
                             "age_s": round(age, 1) if age is not None else None})

    @app.get(prefix + "/health")
    async def health():
        runner = state["runner"]
        running = bool(runner is not None and runner.is_running())
        status = runner.status() if runner is not None else None
        return {
            "status": "ok",
            "identity": ident,
            "robot_url": config["robot_url"],
            "mission_running": running,
            # Phase M5. The verdict input for "the loop is alive but
            # stuck": if a mission is running and no tick has COMPLETED
            # within the mission's own tick deadline, the loop that was
            # supposed to notice that has itself stopped running. B3.3
            # aborts a hung tick from inside that loop -- which is exactly
            # why it cannot report a loop that is no longer there. The
            # deadline is reported alongside so the check does not carry a
            # second copy of it.
            "seconds_since_last_tick": (
                status["seconds_since_last_tick"] if running and status else None
            ),
            "tick_timeout_s": state["tick_timeout_s"],
            # Description, never verdict -- see MissionRunner._tick_rate_hz()
            # for why a rate has no knowable target here.
            "tick_rate_hz": status["tick_rate_hz"] if running and status else None,
            "drills_allowed": bool(config["allow_drills"]),
            # 3.399.R: `/mission/start` takes a page's Stop mark. A page sends
            # it only to a brain that says so (an older one refuses the field).
            "stop_mark": True,
            # Which model this brain pins for policy: "vision", or null for
            # "whatever the vision service defaults to". Reported so the twin
            # can SHOW the model a mission would run rather than leaving it
            # to be inferred -- the failure this project actually hit was a
            # week of walks attributed to a model that was never running.
            # Deliberately not resolved against the vision service here: that
            # would put an HTTP call in a health check that gets polled. The
            # twin already fetches GET /navigate/models and can resolve the
            # null case itself.
            "navigate_model_id": config["navigate_model_id"] or None,
            # The other lever, reported for exactly the same reason. A walk
            # attributed to the wrong wording is as wrong as one attributed to
            # the wrong model, and wording moved a FORWARD rate from 0.000 to
            # 1.000 in this project's own 3x3 matrix.
            "navigate_prompt_variant": config["navigate_prompt_variant"] or None,
            # 3.70 S5: the most paid room-name calls one survey may make
            # (null: no cap), so the phone can say it before a survey starts.
            "room_label_max_calls": config["room_label_max_calls"] or None,
            # 3.70 S2: "frame" (free, the simulator's) or "cloud" (paid).
            "room_label_source": config["room_label_source"],
            # Phase P2. Whether `policy: "tiered"` can run here at all, and
            # which models it would load if it did -- so the twin can name
            # the detector on screen before anything is spent, and grey the
            # policy out instead of offering one that will 400. Same reason
            # navigate_model_id is reported above: the failure this project
            # actually hit was a week of walks attributed to a model that
            # was never running.
            "perception_available": _perception_available(),
            "perception_detector": config["perception_detector"] or DEFAULT_DETECTOR,
            "perception_clip_model": config["perception_clip_model"] or DEFAULT_CLIP,
            "perception_match_probability": (config["perception_match_probability"]
                                             or DEFAULT_MATCH_PROBABILITY),
            "perception_match_margin": config["perception_match_margin"] or None,
            "perception_crop_path": config["perception_crop_path"],
            "perception_floor_mask": bool(config["perception_floor_mask"]),
            "tier_consecutive_frames": config["tier_consecutive_frames"],
            "tier_sighting_span_s": config["tier_sighting_span_s"],
            "tier_frame_vote": config["tier_frame_vote"],
            "tier_cold_search_after": config["tier_cold_search_after"],
            # 3.80.P: the pace a mission with a local tier asks it at (the
            # cloud keeps the bar above); the live bar is the policy's own
            # `frames_bar` in the mission's tier status.
            "tier_local_cold_search_after": config["tier_local_cold_search_after"],
            "tier_local_vlm": bool((config.get("tier_local_vlm_url") or "").strip()),
            "tier_cold_search_after_cm": config["tier_cold_search_after_cm"],
            "tier_async_cloud": bool(config["tier_async_cloud"]),
            "tier_hold_goal": bool(config["tier_hold_goal"]),
            "tier_steer_on_sight": bool(config["tier_steer_on_sight"]),
            "tier_local_direction": bool(config["tier_local_direction"]),
            "tier_steer_on_candidate": bool(config["tier_steer_on_candidate"]),
            "tier_spin_guard_after": config["tier_spin_guard_after"],
            # 3.91.C: whether a no is remembered (and the tiers' disagreement
            # asked of the cloud).
            "tier_remember_no": bool(config["tier_remember_no"]),
            # Published so the panel can name the bar it is reporting
            # against. A verdict shown without the number it was taken at
            # is not readable, and 1.11a's whole finding is that the bar
            # for corroborating is not the bar for detecting.
            "tier_corroboration_bar": config["tier_corroboration_bar"],
            # "Will a POST /recording/frame actually succeed here" -- true
            # either because this brain stores locally, or because it
            # forwards to one that does (recording_proxy_url). Before the
            # recording proxy existed these were the same thing; now a
            # brain can have allow_recording: false and still legitimately
            # accept recordings, so checking allow_recording alone here
            # would make web-twin/index.html's pre-flight check in
            # startGuidance() (Guide/Robot view) reject a walk that would
            # have actually worked.
            "recording_allowed": bool(config["allow_recording"]) or bool(config["recording_proxy_url"]),
            # 3.90 E: a Drive-via-brain walk is recorded by THIS brain from the
            # stream (record_walk), which a brain that only proxies cannot do.
            "records_streams": bool(config["allow_recording"]),
            "faults": list(drills.FAULTS),
        }

    return app


def _idle_status() -> dict:
    return {"running": False, "outcome": "idle", "step": 0, "log_tail": [], "fault": drills.NONE}


# 3.267 item 3: the same file the robot server loads, by the same rule. Both
# servers read config/robot.yaml (the brain its `brain:` and `server:` blocks),
# so a launch that points ROBOT_CONFIG_PATH at another file moves both, and
# their two CORS lists cannot come from two files. "" is unset (3.273).
app = create_app(os.environ.get("ROBOT_CONFIG_PATH") or None)
