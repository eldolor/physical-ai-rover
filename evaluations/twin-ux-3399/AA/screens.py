# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AA's new messages at 390 px, in standard words and in Engineer mode's.
The simulator only. Pictures go beside this file, as screens/<message>-<voice>.png.

    python -m pytest evaluations/twin-ux-3399/AA/screens.py -q -p no:cacheprovider
"""
import pathlib

import pytest

pytest.importorskip("playwright")

from tests.test_ui import browser, free_port, twin_server  # noqa: F401,E402
from tests.test_ui_second_tap_3399 import Page, Scene, end, fail_once, searching, waiting_gave_up  # noqa: E402
from tests.test_ui_stop_mark_3399 import models, servers  # noqa: F401,E402
from tests.test_ui_twin_status_3399 import START, home  # noqa: F401,E402

HERE = pathlib.Path(__file__).parent / "screens"
SAID = {   # standard, Engineer
    "taken-as-stop": ("STOP was here a moment ago", "Tap taken as STOP"),
    "start-had-ended": ("That start had already ended", "Tap ignored"),
    "robot-stopped": ("Couldn't stop the autopilot.*Tap STOP again", "/mission/stop failed.*STOP again"),
    "robot-stopped-search-ended": ("the search has ended", "Status since: running false"),
}


@pytest.mark.parametrize("voice", ["standard", "engineer"])
@pytest.mark.parametrize("case", ["taken-as-stop", "start-had-ended", "robot-stopped"])
def test_shoot(browser, home, servers, case, voice, monkeypatch):  # noqa: F811
    real = browser.new_context
    monkeypatch.setattr(browser, "new_context", lambda **k: real(**{**k, "device_scale_factor": 2}))

    def open_(stack, **k):
        return home(stack, **{**k, "engineer": voice == "engineer"})

    def shoot(p, name):
        p.page.wait_for_function("(rx) => [...document.querySelectorAll('.toast')].some((e) => new RegExp(rx).test(e.textContent))",
                                 arg=SAID[name][voice == "engineer"], timeout=6000)
        HERE.mkdir(exist_ok=True)
        p.page.wait_for_timeout(300)
        p.page.screenshot(path=HERE / f"{name}-{voice}.png")
        assert p.page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if case == "start-had-ended":
        p = Page(Scene(open_, servers, "find", hold=False))
        waiting_gave_up(p)
        p.tap(START)
        shoot(p, case)
        return
    p = searching(open_, servers)
    if case == "taken-as-stop":
        end(p, "elsewhere")
        p.tap(START)
        shoot(p, case)
        return
    status = []
    p.page.route(p.s.brain + "/mission/status", lambda r: status.append(r))      # held, so that the first words stay
    fail_once(p)
    p.tap(START)
    shoot(p, "robot-stopped")
    p.page.unroute(p.s.brain + "/mission/status")
    for r in status:
        r.continue_()
    shoot(p, "robot-stopped-search-ended")
