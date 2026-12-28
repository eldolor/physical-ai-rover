# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.R: every Stop control in every state: what a tap sends and what the page
says (the table in docs/plans/ros-alignment/3.399-twin-ux.md). Simulator, live
servers, a real page.

    STOPS_OUT=<file.jsonl> python -m pytest -q -n 4 evaluations/twin-ux-3399/R/stops.py

The robot's link: `up`; `down` (marked down by one failed connect, the robot still
answers); `hangs` (marked up, its /stop is never answered). The autopilot: `up`;
`lost` (nothing answers there; the page knows, except during a walk it drives). The search: `here` (this page's);
`elsewhere` (another page's; on Record beside a walk the autopilot does not drive);
`none` (on Record, a walk whose search has ended).

What must hold in each cell with a control to tap, unless it is a Close with no
search, or Record's Stop of a walk that the autopilot does not drive (the second
opinion's row 1): one tap is one /stop, it counts if the robot answers, and with no answer the
page says so within 4 s and never that the robot has stopped."""
import json
import os
import re

import pytest

from tests.test_ui_stop_mark_3399 import (  # noqa: F401
    BUTTONS, CONTROLS, RECORD, START, Scene, _connected_to, a_start, browser, ended_elsewhere, expect, home, link_down,
    mark, models, quiet, runs_on, search, servers, tap_control, toasts, watch)

RECORDS = ("drive screen", "record stop", "close")


def scene(home, servers, control, where):  # noqa: F811
    s = Scene(home, servers, "drive" if control in RECORDS else "find", hold=False)
    page = s.page
    if control == "buttons":
        page.route(s.robot + "/wheels", quiet(
            lambda r: r.fulfill(status=404, json={"detail": "Not Found"}) if r.request.method == "GET"
            else r.continue_()))
        page.reload(wait_until="load")
        _connected_to(page, s.brain)
    if control in RECORDS and where == "elsewhere":    # Robot view, not driven by the autopilot
        page.evaluate("() => { const b = document.getElementById('cfg-drive-via-brain'); if (b.checked) b.click(); }")
        page.route("http://127.0.0.1:8080/**", quiet(lambda r: r.fulfill(status=503, json={"detail": "busy"})))
        page.click(RECORD)
        expect(page.locator(RECORD)).to_have_text("Stop", timeout=10000)
    if where == "here" or (control in RECORDS and where == "none"):
        s.tap_start(wait=False)
        runs_on(page, s.brain, 0.5)
    if where == "elsewhere":
        a_start(s.brain, s.robot, mark(s.robot)).raise_for_status()
        search(page, s.brain, True)
    if where != "none" and control not in RECORDS:
        expect(page.locator(START)).to_have_text("Stop", timeout=15000)
    if control in RECORDS and where == "none":
        ended_elsewhere(s)
    if control in ("buttons", "joystick"):
        page.click("#tab-btn-drive")
    page.wait_for_timeout(2500)                        # the page's polls have read it
    return s


@pytest.mark.parametrize("where", ["here", "elsewhere", "none"])
@pytest.mark.parametrize("autopilot", ["up", "lost"])
@pytest.mark.parametrize("link", ["up", "down", "hangs"])
@pytest.mark.parametrize("control", CONTROLS)
def test_cell(home, servers, control, link, autopilot, where):  # noqa: F811
    s = scene(home, servers, control, where)
    page = s.page
    if link == "down":
        link_down(s)
    if link == "hangs":
        page.route(s.robot + "/stop", quiet(lambda route: None))
    if autopilot == "lost":
        page.route(s.brain + "/**", quiet(lambda route: route.abort()))
        if control in RECORDS and where != "elsewhere":
            page.wait_for_timeout(4000)                # a walk reads its search, and the page marks nothing lost
        else:
            expect(page.locator("#brain-connection-status")).not_to_contain_text("Connected", timeout=30000)
    page.wait_for_timeout(500)
    tab = {"stop bar": None, "home stop": "home"}.get(control)
    if tab:
        page.click(f"#tab-btn-{tab}")
    button = page.locator(BUTTONS[control])
    row = {"control": control, "link": link, "autopilot": autopilot, "search": where}
    there = button.is_enabled() and (control == "record stop" or button.is_visible())
    if there and control in ("home stop", "record stop"):
        there = button.inner_text() == "Stop"
    row["tap"] = there
    # Which cells have a control at all (review: one gone missing would pass).
    if control in ("buttons", "joystick"):
        due = link != "down"
    elif control == "home stop":
        due = autopilot == "up" and where != "none"
    elif control == "stop bar":
        due = where != "none"
    else:
        due = control != "drive screen" or where == "here"
    assert there == due, row
    if there:
        watch(s, BUTTONS[control])
        held, n = mark(s.robot), len(s.sent(s.brain + "/mission/stop"))
        tap_control(s, control)
        page.wait_for_timeout(5000)
        said = [[round(at), re.sub(r"\s+", " ", w)] for at, w in toasts(s) if "frames recorded" not in w]
        row.update(robot=len(s.stop_asked), autopilot_asked=len(s.sent(s.brain + "/mission/stop")) - n,
                   counted=mark(s.robot)["count"] - held["count"], said=said)
        lets_off = control == "close" and where != "here" or control == "record stop" and where == "elsewhere"
        row["ok"] = (row["robot"] == (0 if lets_off else 1)
                     and row["counted"] == (0 if lets_off or link == "hangs" else 1)
                     and (link != "hangs" or lets_off
                          or any(at < 4000 and "switch it off" in w for at, w in said))
                     and not (link == "hangs" and any("so is the robot" in w for _, w in said)))
    with open(os.environ["STOPS_OUT"], "a") as f:
        f.write(json.dumps(row) + "\n")
    assert row.get("ok", True), row
