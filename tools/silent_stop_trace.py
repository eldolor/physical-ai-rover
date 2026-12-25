# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tools/silent_stop_trace.py

3.396.E: a pytest plugin for the gate's timing pass, for one test that now and
then fails its setup and passes its retry
(tests/test_ros_silent_stop.py::test_a_standing_ros_command_stops_at_ros_silence).
It records each wheel tick (when, and the dt the simulated body was given),
each `/wheels` post and each pose the test reads. When that test fails it
writes one JSON file to PICAR_SILENT_STOP_DIR; a pass writes nothing.

It must never change a verdict: the real call always runs, outside the guard,
and everything of the trace's own runs inside `_safe`, which swallows errors.

REMOVE once the cause is known, or on 2027-01-31 if nothing was caught
(docs/plans/ros-alignment/3.396-push-gate-ui-nightly.md).
"""

import functools
import glob
import json
import os
import sys
import time

import pytest

TEST = "tests/test_ros_silent_stop.py::test_a_standing_ros_command_stops_at_ros_silence"
DIR, TRY, SHA = "PICAR_SILENT_STOP_DIR", "PICAR_SILENT_STOP_TRY", "PICAR_SILENT_STOP_SHA"
PREFIX = "silent-stop-trace-"
KEEP = 20
LOST_S = 0.02        # a gap this much longer than the next dt is time the body never got

_rows = {"tick": [], "post": [], "pose": []}
_real = {}


def _safe(fn, *args):
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001 -- never the test's problem
        try:
            print(f"silent_stop_trace: {fn.__name__}: {e!r}", file=sys.stderr)
        except Exception:  # noqa: BLE001
            pass
        return None


def _add(kind, *values):
    _rows[kind].append(values)


def _attach(stack):
    """Wrap this one stack's own objects, never a class or the server."""
    advance, post, pose = stack.inner.advance, stack.client.post, stack.pose

    @functools.wraps(advance)
    def traced_advance(dt, *a, **kw):
        _safe(_add, "tick", time.monotonic(), dt)
        return advance(dt, *a, **kw)

    @functools.wraps(post)
    def traced_post(url, *a, **kw):
        t0 = time.monotonic()
        try:
            return post(url, *a, **kw)
        finally:
            if url == "/wheels":
                _safe(_add, "post", t0, time.monotonic())

    @functools.wraps(pose)
    def traced_pose():
        p = pose()
        _safe(lambda: _add("pose", time.monotonic(), *p))
        return p

    stack.inner.advance, stack.client.post, stack.pose = traced_advance, traced_post, traced_pose


def _install(item):
    if item.nodeid != TEST or not os.environ.get(DIR):
        return
    for rows in _rows.values():
        rows.clear()
    cls = item.module.Stack
    init = cls.__init__

    @functools.wraps(init)
    def traced_init(self, *a, **kw):
        init(self, *a, **kw)
        _safe(_attach, self)

    _real["cls"], _real["init"] = cls, init
    cls.__init__ = traced_init


def _remove():
    if _real:
        _real["cls"].__init__ = _real["init"]
        _real.clear()


def lost_ticks(ticks) -> list:
    """[when, seconds] for each stretch the wheel loop let go by without giving it to the body."""
    return [[b[0], round(b[0] - a[0] - b[1], 4)] for a, b in zip(ticks, ticks[1:])
            if b[0] - a[0] - b[1] > LOST_S]


def _write(report):
    crash = getattr(report.longrepr, "reprcrash", None)
    sha, which = os.environ.get(SHA) or "unknown", os.environ.get(TRY) or "1st"
    # One reading for the second and its fraction: strftime() with no time reads
    # a coarser clock, up to 2 ms behind time_ns() (3.396.H).
    second, fraction = divmod(time.time_ns(), 10**9)
    at = time.localtime(second)
    row = {"commit": sha, "try": which, "load": os.getloadavg(), "when": report.when,
           "at": time.strftime("%Y-%m-%dT%H:%M:%S", at),
           "line": getattr(crash, "lineno", None), "said": getattr(crash, "message", str(report.longrepr))[:500],
           "lost": lost_ticks(_rows["tick"]), **_rows}
    folder = os.environ[DIR]
    name = f"{PREFIX}{time.strftime('%Y%m%dT%H%M%S', at)}-{fraction:09d}-{sha}-{which}.json"
    with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
        json.dump(row, f, default=repr)
    for old in sorted(glob.glob(os.path.join(glob.escape(folder), PREFIX + "*.json")))[:-KEEP]:
        os.unlink(old)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    _safe(_install, item)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    if item.nodeid != TEST or not os.environ.get(DIR):
        return

    def after():
        report = outcome.get_result()
        if report.failed:
            _write(report)
    _safe(after)
    if call.when == "teardown":
        _safe(_remove)
