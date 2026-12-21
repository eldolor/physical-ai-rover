# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.396.D, criterion 9: a pytest plugin that traces
tests/test_ros_silent_stop.py's standing-command test without changing it:
every wheel-loop advance of the simulated body (when, and the dt it was given),
every /wheels post (start, end) and every pose the test reads. One JSON line a
run goes to PICAR_TRACE_OUT."""
import json
import os
import time

import pytest

import tests.test_ros_fallback as rf

_now = {}
_init = rf.Stack.__init__


def traced(self, monkeypatch):
    _init(self, monkeypatch)
    t = _now.update(advance=[], post=[], pose=[]) or _now
    advance, post, pose = self.inner.advance, self.client.post, self.pose

    def adv(dt, *a, **kw):
        t["advance"].append((time.monotonic(), dt))
        return advance(dt, *a, **kw)

    def pst(path, *a, **kw):
        t0 = time.monotonic()
        try:
            return post(path, *a, **kw)
        finally:
            if path == "/wheels":
                t["post"].append((t0, time.monotonic()))

    def pse():
        p = pose()
        t["pose"].append((time.monotonic(), *p[:2]))
        return p

    self.inner.advance, self.client.post, self.pose = adv, pst, pse


rf.Stack.__init__ = traced


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    report = (yield).get_result()
    if report.when == "call":
        crash = getattr(report.longrepr, "reprcrash", None)
        with open(os.environ["PICAR_TRACE_OUT"], "a") as f:
            f.write(json.dumps({"outcome": report.outcome, "load": os.getloadavg()[0],
                                "line": getattr(crash, "lineno", None),
                                "said": getattr(crash, "message", "")[:300], **_now}) + "\n")
