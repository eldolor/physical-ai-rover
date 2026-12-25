# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""A pytest plugin: every page gets its app.js from $PICAR_APP_JS, so a new
test can meet the page before a fix without touching the working tree.

    git show <commit>:web-twin/app.js > /tmp/app_old.js
    PYTHONPATH=evaluations/twin-ux-3399/L PICAR_APP_JS=/tmp/app_old.js \
        python -m pytest -p oldpage tests/test_ui_twin_stuck_3399.py -k "late_ or never_answers or lost_last"
"""
import os
import re
from pathlib import Path
from playwright import sync_api

_js = Path(os.environ["PICAR_APP_JS"]).read_text()
_orig = sync_api.Browser.new_context
served = []


def new_context(self, *a, **k):
    ctx = _orig(self, *a, **k)

    def swap(route):
        served.append(1)
        route.fulfill(body=_js, content_type="text/javascript")
    ctx.route(re.compile(r"/app\.js(\?.*)?$"), swap)
    return ctx


sync_api.Browser.new_context = new_context


def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_line(f"swapped app.js served {len(served)} times")
