# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.N: run the twin's UI tests in Playwright's WebKit without editing them.

    PYTHONPATH=evaluations/twin-ux-3399/webkit PICAR_WEBKIT_OUT=<file.json> \
        python -m pytest -p webkit_plugin tests/test_ui_tilt.py

`Playwright.chromium` answers with WebKit, and the launch drops `args`: they
are Chromium switches (fake camera, host resolver rules) that WebKit does not
read. Each launch's browser name, version and user agent, and every test's
outcome, go to PICAR_WEBKIT_OUT. PICAR_ENGINE=chromium records the same run
in Chromium, untouched, for comparison. PICAR_HOSTMAP=1 also answers the
name vision-picar.test, which WebKit cannot resolve."""
import json
import os
import pathlib
import re
import time

from playwright.sync_api._generated import Browser, BrowserType, Playwright

ENGINE = os.environ.get("PICAR_ENGINE", "webkit")
RESULT = {"engine_asked": ENGINE, "launches": [], "tests": {}}
_STARTED = time.time()
_launch = BrowserType.launch


def launch(self, *args, **kwargs):
    dropped = kwargs.pop("args", None) if ENGINE == "webkit" else None
    browser = _launch(self, *args, **kwargs)
    page = browser.new_page()
    agent = page.evaluate("navigator.userAgent")
    page.close()
    got = {"browser": browser.browser_type.name, "version": browser.version,
           "user_agent": agent, "args_dropped": dropped}
    if got["browser"] != ENGINE:
        browser.close()
        raise RuntimeError(f"asked for {ENGINE}, launched {got['browser']}")
    RESULT["launches"].append(got)
    return browser


BrowserType.launch = launch
if ENGINE == "webkit":
    Playwright.chromium = property(lambda self: self.webkit)


if os.environ.get("PICAR_HOSTMAP") == "1":
    # WebKit has no --host-resolver-rules. Answer the name from 127.0.0.1 in
    # the context's network, so the page's hostname stays vision-picar.test.
    # Off unless asked: a run with it is labeled in the result.
    RESULT["hostmap"] = True
    _new_context = Browser.new_context

    def new_context(self, *args, **kwargs):
        ctx = _new_context(self, *args, **kwargs)
        ctx.route(re.compile(r"^http://vision-picar\.test[:/]"), lambda route: route.fulfill(
            response=route.fetch(url=route.request.url.replace("vision-picar.test", "127.0.0.1", 1))))
        return ctx

    Browser.new_context = new_context


def pytest_collection_finish(session):
    RESULT["collected"] = [item.nodeid for item in session.items]


def pytest_runtest_logreport(report):
    """The body's outcome and the teardown's, kept apart: a body that passed
    with a fixture's teardown failing is not the same as a failed test."""
    row = RESULT["tests"].setdefault(report.nodeid, {"body": "not run", "teardown": "passed", "seconds": 0.0})
    row["seconds"] = round(row["seconds"] + report.duration, 2)
    outcome = report.outcome
    if hasattr(report, "wasxfail"):
        outcome = "xfailed" if outcome == "skipped" else "xpassed"
    if report.when == "teardown":
        row["teardown"] = outcome
    elif report.when == "call" or outcome != "passed":
        row["body"] = outcome if report.when == "call" or outcome != "failed" else "setup error"
    if outcome != "passed":
        lines = [line for line in report.longreprtext.splitlines() if line.startswith("E ")]
        # A body and its teardown can both fail: keep the first reason too.
        row["why"] = row.get("why", []) + (lines[:8] or [report.longreprtext[-600:]])


def pytest_sessionfinish(session, exitstatus):
    out = os.environ.get("PICAR_WEBKIT_OUT")
    if not out:
        return
    rows = RESULT["tests"].values()
    bodies = [r["body"] for r in rows]
    RESULT["counts"] = {k: bodies.count(k) for k in ("passed", "failed", "setup error", "skipped",
                                                     "xfailed", "xpassed", "not run")}
    RESULT["counts"]["teardown failed"] = sum(r["teardown"] != "passed" for r in rows)
    RESULT["counts"]["collected"] = len(RESULT.get("collected", []))
    RESULT["seconds"] = round(time.time() - _STARTED, 1)
    RESULT["exit_status"] = int(exitstatus)
    pathlib.Path(out).write_text(json.dumps(RESULT, indent=1) + "\n")
