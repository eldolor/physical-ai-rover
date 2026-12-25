# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.L: when a parked Drive tab asks for /frame: only as it connects.

    python tools/desktop_lock.py shared --priority normal --why "3.399.L" -- \
        python -m pytest evaluations/twin-ux-3399/L/test_parked_frames.py -q -s

connect() asks for one, and connectBrain()'s one status poll for another once
the robot is connected. A route planted after them counts none for 20 s (the
wait test_debug_info_has_no_code_map_or_picture gives it); one planted before
the page opens counts them. Passes when both hold.
"""
import time

import pytest

from tests.test_ui import browser, twin_server  # noqa: F401
from tests.test_ui_twin_engineer_3399 import LINK_CODE, servers, twin  # noqa: F401


@pytest.mark.parametrize("run", [1, 2, 3])
def test_a_parked_drive_tab_asks_for_frames_only_as_it_connects(twin, servers, run):  # noqa: F811
    robot, brain, _ = servers
    t0, seen, routed = time.monotonic(), [], {"before": 0, "after": 0}

    def count(which):
        def handler(route):
            routed[which] += 1
            route.fallback()
        return handler

    def before(page):
        page.on("request", lambda r: r.url == robot + "/frame"
                and seen.append(round(time.monotonic() - t0, 2)))
        page.route(robot + "/frame", count("before"))
    page = twin(robot, brain, tab="drive", query="?secret=" + LINK_CODE, before=before)
    opened = round(time.monotonic() - t0, 2)
    early = len(seen)
    end = time.monotonic() + 15
    while not seen and time.monotonic() < end:
        page.wait_for_timeout(20)
    page.wait_for_timeout(1000)
    page.route(robot + "/frame", count("after"))
    page.wait_for_timeout(20000)
    print(f"\nrun {run}: /frame asked at {seen} s, the page was open at {opened} s"
          f" ({early} asked by then); routed {routed}")
    assert routed["before"] >= 1 and routed["after"] == 0
