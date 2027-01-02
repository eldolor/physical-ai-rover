# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.462: a move the watchdog ended is not called a Stop
(docs/plans/ros-alignment/3.462-stopped-says-who.md).

The page reads who ended the move from how the robot server's sentence begins. The sentences are the
real server's (`SAID`, held against it in `tests/test_stopped_says_who.py`); here they are planted on a
simulator's robot server."""

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect  # noqa: E402

from tests.test_stopped_says_who import SAID  # noqa: E402
from tests.test_ui import browser, twin_server  # noqa: F401,E402
from tests.test_ui_operator_words import jargon_hits  # noqa: E402
from tests.test_ui_twin_status_3399 import home  # noqa: F401,E402
from tests.test_ui_twin_stuck_3399 import NOTE, drive_page, press, servers  # noqa: F401,E402

STOP = "Can't turn left: a Stop came first."
WATCHDOG = "Can't turn left: it stopped after hearing nothing for a moment."
SOMEONE = "Can't turn left: the robot was stopped first."
WORDS = {"overtaken": STOP, "verb-person": STOP, "verb-watchdog": WATCHDOG, "verb-other": SOMEONE,
         "wheels-person": STOP, "wheels-watchdog": WATCHDOG, "wheels-other": SOMEONE}


def turned_down(home, servers, answer, engineer=False):  # noqa: F811
    """Turn left, answered `answer`. Returns the page and the POSTs the tap made."""
    robot, brain, _ = servers
    page = drive_page(home, (robot, brain), engineer=engineer)
    page.route(robot + "/action", lambda route: route.fulfill(json={"executed": False, **answer}))
    posts = []
    page.on("request", lambda r: posts.append(r.url[len(robot):]) if r.method == "POST" else None)
    press(page, "#btn-left")
    expect(page.locator(NOTE)).to_be_visible(timeout=5000)
    return page, posts


@pytest.mark.parametrize("detail,words", [
    *(pytest.param(SAID[k], w, id=k) for k, w in WORDS.items()),
    pytest.param("something a later server says of the watchdog", SOMEONE, id="unknown"),
    pytest.param(None, SOMEONE, id="none")])
def test_the_page_says_who_ended_the_move(home, servers, detail, words):  # noqa: F811
    page, posts = turned_down(home, servers, {"reason": "stopped", "detail": detail})
    note = page.locator(NOTE)
    assert note.inner_text() == words
    assert jargon_hits(words) == []
    assert note.get_attribute("data-kind") == "calm"        # whoever it was: no alarm
    line = page.locator("#log .entry", has_text="LEFT").last
    assert line.text_content().endswith("[STOPPED]") and line.get_attribute("class") == "entry"
    assert posts == ["/action"], posts


def test_a_person_stop_reads_as_before(home, servers):  # noqa: F811
    page, _ = turned_down(home, servers, {"reason": "person_stop", "detail": "twin-dpad pressed Stop"})
    assert page.locator(NOTE).inner_text() == STOP


@pytest.mark.parametrize("who", ["verb-person", "verb-watchdog", "verb-other"])
def test_engineer_mode_shows_the_servers_own_words(home, servers, who):  # noqa: F811
    page, _ = turned_down(home, servers, {"reason": "stopped", "detail": SAID[who]}, engineer=True)
    assert page.locator(NOTE).inner_text() == f"Can't turn left: {SAID[who]}."
