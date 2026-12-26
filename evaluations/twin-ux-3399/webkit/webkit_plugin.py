# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.N: run the twin's UI tests in Playwright's WebKit without editing them.

    PYTHONPATH=evaluations/twin-ux-3399/webkit PICAR_WEBKIT_OUT=<file.json> \
        python -m pytest -p webkit_plugin tests/test_ui_tilt.py

`Playwright.chromium` answers with WebKit, and the launch drops `args`: they
are Chromium switches (fake camera, host resolver rules) that WebKit does not
read. Each launch's browser name, version and user agent, and every test's
outcome, go to PICAR_WEBKIT_OUT. PICAR_ENGINE=chromium records the same run
in Chromium, untouched, for comparison."""
import json
import os
import pathlib
import time

from playwright.sync_api._generated import BrowserType, Playwright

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


def pytest_collection_finish(session):
    RESULT["collected"] = [item.nodeid for item in session.items]


def pytest_runtest_logreport(report):
    row = RESULT["tests"].setdefault(report.nodeid, {"outcome": "passed", "seconds": 0.0})
    row["seconds"] = round(row["seconds"] + report.duration, 2)
    if report.outcome != "passed":
        row["outcome"] = report.outcome if report.when == "call" or report.skipped else "error"
        text = report.longreprtext
        row["why"] = [line for line in text.splitlines() if line.startswith("E ")][:8] or text[-600:]


def pytest_sessionfinish(session, exitstatus):
    out = os.environ.get("PICAR_WEBKIT_OUT")
    if not out:
        return
    outcomes = [t["outcome"] for t in RESULT["tests"].values()]
    RESULT["counts"] = {k: outcomes.count(k) for k in ("passed", "failed", "error", "skipped")}
    RESULT["counts"]["collected"] = len(RESULT.get("collected", []))
    RESULT["seconds"] = round(time.time() - _STARTED, 1)
    RESULT["exit_status"] = int(exitstatus)
    pathlib.Path(out).write_text(json.dumps(RESULT, indent=1) + "\n")
