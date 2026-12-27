# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.Q criterion 4: with no change of address, what the page sends for a
start, its frames, Close and STOP. Run it on the old page and on the new one,
and compare the two files. Each case writes its POSTs in order (robot, brain;
path; body), but for the frames, which go out on a timer: only whether they did.

    REQUESTS_OUT=<file> python -m pytest evaluations/twin-ux-3399/Q/requests.py -q
"""
import json
import os

import pytest

from tests.test_ui import browser, twin_server  # noqa: F401
from tests.test_ui_twin_stuck_3399 import (  # noqa: F401
    Held, Record, _another, _connected_to, _settings_connect, _status, home, servers)

CASES = ["walk, Close", "walk, Record's Stop", "walk, STOP bar", "Close while out", "STOP while out, refused",
         "refused", "away and back while out", "Home, Stop", "Home, STOP bar"]


@pytest.mark.parametrize("case", CASES)
def test_requests(home, servers, case):  # noqa: F811
    robot, brain, _ = servers
    sent, frames = [], []

    def note(r):
        if r.method != "POST" or r.url.endswith("/mission/request/parse"):
            return
        if r.url.endswith("/teleop/frame"):
            frames.append(r.url.replace(robot, "robot"))
            return
        body = json.loads(r.post_data) if r.post_data else None
        if body and body.get("record_walk"):
            body["record_walk"] = "<name>"
        sent.append([r.url.replace(robot, "robot ").replace(brain, "brain "), body])
    if case.startswith("Home"):
        page = home((robot, brain))
        _connected_to(page, brain)
        page.on("request", note)
        page.fill("#brain-target", "unicorn")
        page.click("#btn-brain-mission")
        page.wait_for_function("() => document.getElementById('btn-brain-mission').textContent === 'Stop'",
                               timeout=30000)
        page.click("#btn-brain-mission" if case == "Home, Stop" else "#btn-stop-bar")
    else:
        rec = Record(home, servers)
        page = rec.page
        page.on("request", note)
        held = Held(page, brain + "/mission/start", ask=False)
        page.click("#btn-guidance")
        held.wait()
        close = "() => document.getElementById('btn-guidance-close').click()"
        if case == "Close while out":
            page.evaluate(close)
        if case.startswith("STOP") or case.endswith("STOP bar"):
            rec.holder = "twin-dpad"
            page.locator("#btn-stop-bar").wait_for(state="visible", timeout=10000)
        if case.startswith("STOP"):
            page.click("#btn-stop-bar")
        if case.startswith("away"):
            _settings_connect(page, "brain", _another(page, brain))
            _settings_connect(page, "brain", brain)
            _connected_to(page, brain)
        if case.endswith("refused"):
            held._end(lambda r: r.fulfill(status=409, json={"detail": "the robot is busy"}))
        else:
            # A search that runs, so the walk goes on and sends its frames.
            runs = {**_status(brain), "running": True, "outcome": "running"}
            page.route(brain + "/mission/status", lambda r: r.fulfill(json=runs))
            held._end(lambda r: r.fulfill(json={"started": True, "status": {"running": True}}))
        page.wait_for_timeout(3000)
        if case in ("walk, Close", "away and back while out"):
            page.evaluate(close)
        elif case == "walk, Record's Stop":
            page.evaluate("() => document.getElementById('btn-guidance').click()")
        elif case == "walk, STOP bar":
            page.click("#btn-stop-bar")
    page.wait_for_timeout(1500)
    with open(os.environ["REQUESTS_OUT"], "a") as out:
        out.write(json.dumps({"case": case, "sent": sent, "frames_to": sorted(set(frames)),
                              "walked": len(frames) > 2}) + "\n")
