# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
identity.py

One line, logged at start-up by every service here, at warning level --
phase M5 (PLAN-microduck-transplants.md).

Microduck's updater design keeps one because three of its documented
failures are unanswerable without it: a board that silently came back on a
release nobody asked for, an update killed before its health check ran,
and a journal that was empty after a power cut. The question all three
reduce to is "which build is actually running, from where", and a process
that never says so cannot be asked afterwards.

**The executable path is the load-bearing field**, and the least obvious
one. M11 installs releases into `releases/<git-rev>/` under a `current`
symlink; after a rollback the git revision may be exactly what you
expected while the symlink still points at the build you were trying to
leave. The path is what separates "the update worked" from "the symlink
moved" -- and it is free to log and impossible to reconstruct later.

Warning level on purpose. A service's first line has to survive whatever
log level someone left the deployment on, and this is the line you go
looking for when nothing else makes sense.

**Why this lives in `robot/` and not `control/`.** Both servers log it, and
`robot/server.py` must never import `control/` -- that is the layering
inversion the whole brain/robot split exists to prevent. `robot/` is
already the lower half that `control/` depends on (`interface.py`,
`safety.py`), so the shared thing goes here even though nothing about it is
robot-specific.
"""

import contextvars
import json
import logging
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional

logger = logging.getLogger("identity")

# Set at image build time -- there is no .git in a container, so the
# subprocess fallback below only ever answers on a developer's machine.
GIT_REVISION_ENV = "GIT_REVISION"


def git_revision() -> str:
    revision = os.environ.get(GIT_REVISION_ENV, "").strip()
    if revision:
        return revision
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=2,
            cwd=Path(__file__).resolve().parent.parent,
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except Exception:  # noqa: BLE001 -- no git, no repo, no shell: all fine
        pass
    return "unknown"


# Y20 part B (3.310): the release tag, one line at the repo root, CalVer
# YYYY.MM.N. The git revision says which commit; this says which release a
# person shipped. Description only (control/health.py): a release is never
# unhealthy by its own number.
VERSION_FILE = Path(__file__).resolve().parent.parent / "VERSION"
VERSION_PATTERN = re.compile(r"^\d{4}\.(?:[1-9]|1[0-2])\.\d+$")
UNKNOWN_VERSION = "unknown"


def release_version(path: Optional[Path] = None) -> str:
    """The tag in `VERSION`, or `unknown` when the file is absent, unreadable
    or malformed. Never raises: a bad file must not keep the robot server
    (and its watchdog) from starting."""
    try:
        text = (path or VERSION_FILE).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return UNKNOWN_VERSION
    return text if VERSION_PATTERN.match(text) else UNKNOWN_VERSION


def identity(service: str, config_path: Optional[str] = None) -> dict:
    return {
        "service": service,
        "version": release_version(),
        "git_revision": git_revision(),
        # sys.executable rather than argv[0]: under `python -m uvicorn` the
        # latter is uvicorn's own path, which says nothing about which
        # release directory this interpreter was started from.
        "executable": sys.executable,
        "config_path": str(config_path) if config_path else "(default)",
    }


# PLAN 3.45 made a handler opt-in (`PICAR_LOG_LEVEL`); Y18 (3.309, finding
# O2) makes it always on: unset is INFO, so a deployment that never set the
# variable still logs its decisions. A typo still never stops a server.
LOG_LEVEL_ENV = "PICAR_LOG_LEVEL"
# Y18: `json` gives one JSON object a line; anything else, the text line.
LOG_FORMAT_ENV = "LOG_FORMAT"
DEFAULT_LOG_LEVEL = logging.INFO
_HANDLER_MARK = "_picar_handler"
# The text line: 3.45's `<epoch> <LEVEL> <logger> <message>` with the mission
# ID as one token before the message, so a reader that takes a message's
# tail (`json.loads` of an `explore {...}` line, eleven evaluation scripts)
# reads it unchanged; the four that anchor on `<LEVEL> <logger> <message>`
# allow an optional `mission=\S+ ` (Y18 updated them).
TEXT_FORMAT = "%(created).3f %(levelname)s %(name)s mission=%(mission_id)s %(message)s"
# uvicorn's loggers keep their own handlers and do not propagate, so its
# access and error lines would carry no mission ID. Routed through ours.
UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


# ---------- Y18 (3.309, finding O1): one mission ID end to end ----------
#
# The brain names each mission (`control/brain_server.py`'s timestamp-and-
# target string). It sends that name as `x-mission-id` on every call it
# makes -- the robot server, the local VLM, the cloud -- and each of them
# logs it on every line. One process serves one mission at a time, so the
# brain's current ID is a process-wide value, set at a mission's start and
# kept until the next start: a late confirmation (3.53) or a report written
# after the end still belongs to the mission that asked for it. A server
# that receives the header holds it for that request only (a context
# variable). The robot server adopts it for its background lines (the wheel
# loop, the watchdog, a person's D-pad) only where a mission opens -- its
# authenticated `/autonomy/resume` -- and drops it at that mission's close:
# a request that merely carries a header (an unauthenticated `/health`, the
# brain's calls after its mission ended) never sets what the process stamps
# (3.309 review).

MISSION_HEADER = "x-mission-id"
NO_MISSION = "-"
# Long enough for `<UTC stamp>-<target>`; a header longer than this, or one
# with any other character, is cut and cleaned rather than refused: the ID
# is a log field, never an access decision.
MISSION_ID_MAX = 160
# Kept as they are; anything else becomes `_`. No space, brace, quote or `=`,
# so the token never splits a line's fields or is mistaken for the JSON an
# `explore {...}` reader looks for from the first `{` (3.309 review).
_MISSION_ID_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._:")

_current_lock = threading.Lock()
_current: Optional[str] = None
_request_mission: contextvars.ContextVar = contextvars.ContextVar(
    "picar_request_mission", default=None)


def clean_mission_id(value) -> Optional[str]:
    """A value as a header- and log-safe ID: letters, digits and `-._:`
    (anything else becomes `_`; "red backpack" -> "red_backpack"), no `_` at
    either end, at most MISSION_ID_MAX characters. None or blank: None."""
    if value is None:
        return None
    text = "".join(c if c in _MISSION_ID_CHARS else "_" for c in str(value))
    text = text.strip("_")[:MISSION_ID_MAX]
    return text or None


def set_mission_id(value) -> Optional[str]:
    """The process's current mission (the brain at a start; a server on a
    request that carries one). Returns the cleaned ID it holds now."""
    global _current
    cleaned = clean_mission_id(value)
    with _current_lock:
        _current = cleaned
    return cleaned


def clear_mission_id(only: Optional[str] = None) -> None:
    """No current mission. With `only`, cleared only if it is still that
    one, so a late close never clears the next mission's ID."""
    global _current
    with _current_lock:
        if only is None or _current == clean_mission_id(only):
            _current = None


def current_mission_id() -> Optional[str]:
    """This request's mission if it carried one, else the process's."""
    return _request_mission.get() or _current


def request_mission_id() -> Optional[str]:
    """Only the ID the current request carried (None outside a request, or
    for one sent with no header): what a mission's open may adopt."""
    return _request_mission.get()


def mission_headers() -> dict:
    """`{"x-mission-id": <id>}` while there is a mission, else `{}`: every
    outbound client of the brain merges this into its headers."""
    mid = current_mission_id()
    return {MISSION_HEADER: mid} if mid else {}


def bind_request_mission(value):
    """Holds a received header's ID for this request only (never for the
    process: see above). Returns the token `unbind_request_mission` takes,
    or None when the request carried none."""
    mid = clean_mission_id(value)
    if mid is None:
        return None
    return _request_mission.set(mid)


def unbind_request_mission(token) -> None:
    if token is not None:
        _request_mission.reset(token)


class MissionTraceMiddleware:
    """Pure ASGI (no `BaseHTTPMiddleware`: it would run the route in another
    task and lose the context variable): reads `x-mission-id` and holds it
    for every line the request logs, uvicorn's access line included."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        raw = None
        for name, value in scope.get("headers") or ():
            if name == MISSION_HEADER.encode():
                raw = value.decode("latin-1")
                break
        token = bind_request_mission(raw)
        try:
            await self.app(scope, receive, send)
        finally:
            unbind_request_mission(token)


class MissionFilter(logging.Filter):
    """Stamps every record that passes the handler with `mission_id`."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.mission_id = current_mission_id() or NO_MISSION
        return True


class JsonFormatter(logging.Formatter):
    """`LOG_FORMAT=json`: one object a line, the same fields as the text."""

    def format(self, record: logging.LogRecord) -> str:
        out = {"t": round(record.created, 3), "level": record.levelname,
               "logger": record.name, "msg": record.getMessage(),
               "mission_id": getattr(record, "mission_id", NO_MISSION)}
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


class _StderrHandler(logging.StreamHandler):
    """Writes to whatever `sys.stderr` is NOW: a handler holding the stream
    it was built with writes into a closed one after a test's capture (or a
    harness's redirect) replaced it."""

    def __init__(self):
        super().__init__(sys.stderr)

    @property
    def stream(self):
        return sys.stderr

    @stream.setter
    def stream(self, _value):
        pass


def _level_from_env() -> int:
    name = os.environ.get(LOG_LEVEL_ENV, "").strip().upper()
    if not name:
        return DEFAULT_LOG_LEVEL
    level = logging.getLevelName(name)
    if not isinstance(level, int):
        # Never fatal: a typo here must not keep the robot server (and its
        # watchdog) from starting (3.45 review).
        logger.warning("%s=%r is not a logging level; %s used",
                       LOG_LEVEL_ENV, name, logging.getLevelName(DEFAULT_LOG_LEVEL))
        return DEFAULT_LOG_LEVEL
    return level


def configure_logging() -> int:
    """One stderr handler on the root logger, always (Y18), at
    `PICAR_LOG_LEVEL` (INFO when unset or not a level), with epoch
    timestamps so a log lines up with a run's 1 Hz series and the mission
    ID on every line. `LOG_FORMAT=json` makes it one JSON object a line.
    Returns the level set. Idempotent: a test that builds many apps still
    gets one handler (its format follows the latest call)."""
    level = _level_from_env()
    as_json = os.environ.get(LOG_FORMAT_ENV, "").strip().lower() == "json"
    root = logging.getLogger()
    handler = next((h for h in root.handlers if getattr(h, _HANDLER_MARK, False)), None)
    if handler is None:
        handler = _StderrHandler()
        handler.addFilter(MissionFilter())
        setattr(handler, _HANDLER_MARK, True)
        root.addHandler(handler)
    handler.setFormatter(JsonFormatter() if as_json else logging.Formatter(TEXT_FORMAT))
    root.setLevel(level)
    for name in UVICORN_LOGGERS:
        lg = logging.getLogger(name)
        # Only a logger uvicorn gave handlers: `--no-access-log` leaves
        # `uvicorn.access` with none and not propagating, and stays off.
        if lg.handlers:
            lg.handlers[:] = []
            lg.propagate = True
    # Every HTTP call the brain makes is an httpx INFO line: 12 800 of a
    # run's 13 000 (3.45's baseline). Its warnings still come through.
    logging.getLogger("httpx").setLevel(max(level, logging.WARNING))
    return level


def log_identity(service: str, config_path: Optional[str] = None) -> dict:
    ident = identity(service, config_path)
    logger.warning(
        "%s starting -- version=%s git=%s executable=%s config=%s",
        ident["service"], ident["version"], ident["git_revision"], ident["executable"],
        ident["config_path"],
    )
    return ident
